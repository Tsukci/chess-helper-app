"""应用内巡查：自动对局卡住时的低成本自愈阶梯（详见 docs/AI_HANDOFF.md §6.14）。

「自动走子」保证能连续下棋，「巡查」保证出问题时能自己先救回来。巡查按钮与
「自动走子」并列，开关状态持久化在运行时配置 ``auto_patrol``。

后台线程每 ~2 秒调用一次 :meth:`PatrolController.tick`。正常对局时每次 tick 只做
一次内存比较（棋子画面有没有变化），**不截图、不联网、不点鼠标**——这是「经济」的
核心。只有棋子连续 ``SOFT_STALL_SEC`` 没变化才开始按阶梯升级：

L1 轻度停滞（默认 75s）
    只检查游戏窗口是否被最小化 / 在后台 / 被别的窗口盖住，是就把游戏窗口恢复到
    前台（不点击、不截图）。每 ``SOFT_RETRY_SEC`` 重试一次。
L2 深度停滞（默认 150s）
    截一次游戏窗口做模板匹配，处理「已知界面」：
      * ``images/match_ended_popup.png``：结算后 JJ 弹出的
        「比赛已经结束，点击“确定”返回大厅」弹框 → 点「确定」；
      * ``images/lobby_10min.png``：排位赛大厅（看到「10分钟」按钮）→ 点「10分钟」。
    每次点击有冷却与次数上限（``MAX_SCREEN_ACTIONS``），未知界面只记录不乱点。
L3 Kimi 兜底（默认 240s 且 L2 无计可施）
    仅当配置了 ``MOONSHOT_API_KEY``、余额 ≥ ``KIMI_MIN_BALANCE``、全局间隔
    ≥ ``KIMI_MIN_INTERVAL_SEC``、今日调用 < ``KIMI_DAILY_LIMIT``、本次停滞
    < ``KIMI_MAX_PER_INCIDENT`` 次时才调用 kimi-k3.2-flash 视觉模型：发一张缩小后的
    游戏窗口截图 + 现场摘要，只接受白名单动作（窗口内单击 / none）。
L4 WorkBuddy 工单（默认 600s 仍无起色）
    把现场写成工单目录（``ticket.json`` + ``game.png`` + ``full.png`` +
    ``log_tail.txt`` + ``README.md``）放到 ``D:\\WorkBuddyData\\chess-patrol\\tickets``
    （可用环境变量 ``CHESS_PATROL_TICKET_DIR`` 覆盖），交给 WorkBuddy 后续排查修复。

任意时刻棋子重新变化（或自动续局的点击发生）都视为恢复：全部计数清零、回到 L0。
并发：状态更新都在极短的锁内完成；截图 / 模板匹配 / 点击 / 网络 / 写文件一律不持锁，
并用 ``_progress_seq`` 检测 I/O 期间是否已经恢复。
"""
from __future__ import annotations

import json
import os
import random
import re
import threading
import time
from collections import deque
from typing import Callable, Optional, Sequence, Tuple

import cv2  # type: ignore
import numpy as np  # type: ignore

from app.chess.auto_player import PynputClicker, WindowsInputAPI
from app.chess.auto_rematch import capture_region_bgr, locate_rematch_button
from app.tools.log_config import get_logger
from app.tools.utils import resource_path

logger = get_logger(__name__)

try:  # 全屏截图仅用于工单取证
    import mss  # type: ignore
except Exception:  # pragma: no cover
    mss = None

CAPTURE_REF_WIDTH = 757.0               # 采集巡查模板时的游戏窗口宽度（物理像素）
MATCH_ENDED_TEMPLATE_PATH = "images/match_ended_popup.png"
MATCH_ENDED_CLICK_OFFSET = (-22.0, 115.0)  # 模板中心 → 「确定」按钮中心（757 宽窗口，2026-12-30 实测）
LOBBY_10MIN_TEMPLATE_PATH = "images/lobby_10min.png"
LOBBY_10MIN_CLICK_OFFSET = (0.0, 0.0)   # 模板中心即「10分钟」按钮中心
TICKET_ROOT_ENV = "CHESS_PATROL_TICKET_DIR"
DEFAULT_TICKET_DIR = r"D:\WorkBuddyData\chess-patrol"


def capture_full_screen_bgr():
    """截取主屏整屏（工单取证用；失败返回 None）。"""
    if mss is None:
        return None
    try:
        with mss.mss() as sct:
            mon = sct.monitors[1] if len(sct.monitors) > 1 else sct.monitors[0]
            shot = sct.grab(mon)
            img = np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)
            return img[:, :, :3].copy()
    except Exception as e:  # pragma: no cover
        logger.debug(f"巡查: 全屏截图失败: {e}")
        return None


def _write_png(path: str, img) -> bool:
    if img is None:
        return False
    try:
        ok, buf = cv2.imencode(".png", img)
        if not ok:
            return False
        with open(path, "wb") as f:
            f.write(buf.tobytes())
        return True
    except Exception as e:
        logger.debug(f"巡查: 写图片失败 {path}: {e}")
        return False


class PatrolController:
    """巡查状态机（线程安全的极简实现，I/O 不持锁）。"""

    # ---------- L1 阈值 ----------
    SOFT_STALL_SEC = 75.0            # 棋子多久没变化开始查窗口
    SOFT_RETRY_SEC = 30.0            # L1 窗口检查间隔
    # ---------- L2 阈值 ----------
    HARD_STALL_SEC = 150.0           # 多久没变化开始界面识别与已知界面处理
    HARD_RETRY_SEC = 15.0            # L2 未知界面 / 点击失败后的重试间隔
    SCREEN_AFTER_ENDED_SEC = 4.0     # 点掉「比赛已结束」后给大厅出现的时间
    SCREEN_AFTER_LOBBY_SEC = 25.0    # 点「10分钟」后给匹配 + 开局的时间
    MAX_SCREEN_ACTIONS = 6           # 每次停滞最多做几次确定性点击
    UNKNOWN_SCREEN_ESCALATE = 2      # 连续几次未知界面后允许升级 Kimi
    MATCH_THRESHOLD = 0.80           # 「比赛已结束」弹框模板阈值
    LOBBY_MATCH_THRESHOLD = 0.85     # 大厅「10分钟」按钮模板阈值
    MATCH_ENDED_OFFSET = MATCH_ENDED_CLICK_OFFSET   # 模板中心 → 「确定」按钮中心
    LOBBY_10MIN_OFFSET = LOBBY_10MIN_CLICK_OFFSET   # 模板中心即「10分钟」按钮中心
    # ---------- L3 Kimi ----------
    KIMI_MIN_STALL_SEC = 240.0       # 停滞至少这么久才考虑 Kimi
    KIMI_FORCE_AFTER_SEC = 330.0     # 即便没有明显未知界面，停滞这么久也允许 Kimi
    KIMI_MAX_PER_INCIDENT = 2        # 每次停滞最多调用 Kimi 次数
    KIMI_MIN_INTERVAL_SEC = 120.0    # 两次 Kimi 调用之间的全局最小间隔
    KIMI_ERROR_RETRY_SEC = 120.0     # Kimi 调用失败后的重试间隔
    KIMI_DAILY_LIMIT = 10            # 每日 Kimi 调用次数上限
    KIMI_MIN_BALANCE = 3.0           # 余额低于此值（元）不再调用 Kimi
    KIMI_BALANCE_CACHE_SEC = 600.0   # 余额缓存时间（余额接口免费但没必要每次查）
    KIMI_IMAGE_WIDTH = 420           # 发给 Kimi 的截图宽度（越小越省 token）
    KIMI_JPEG_QUALITY = 60
    KIMI_MAX_TOKENS = 320
    KIMI_REASONING_EFFORT = "low"
    # ---------- L4 工单 ----------
    TICKET_AFTER_SEC = 600.0         # 停滞这么久仍无起色 → 生成 WorkBuddy 工单
    TICKET_RETRY_SEC = 1800.0        # 同一停滞事件不重复刷工单
    # ---------- 其他 ----------
    ACTION_GRACE_SEC = 25.0          # Kimi 点击后的观察期
    VISIBLE_RETRY_TIMEOUT_SEC = 2.2  # 被遮挡时把游戏窗口置前的重试总时长
    VISIBLE_RETRY_INTERVAL_SEC = 0.35
    ACTIVATE_WAIT_SEC = 0.25
    MOVE_SETTLE_SEC = 0.08
    CLICK_HOLD_SEC = 0.08
    RESTORE_DELAY_SEC = 0.12
    STATUS_LOG_INTERVAL_SEC = 60.0

    def __init__(
        self,
        *,
        enabled_check: Optional[Callable[[], bool]] = None,
        active_check: Optional[Callable[[], bool]] = None,
        auto_play_check: Optional[Callable[[], bool]] = None,
        window_provider: Optional[Callable[[], Optional[dict]]] = None,
        game_titles_provider: Optional[Callable[[], Sequence[str]]] = None,
        shot_fn: Optional[Callable[[dict], object]] = None,
        full_shot_fn: Optional[Callable[[], object]] = None,
        ended_template_path: Optional[str] = None,
        lobby_template_path: Optional[str] = None,
        classifier: Optional[Callable[[object, dict], dict]] = None,
        clicker_factory: Optional[Callable[[], object]] = None,
        input_api=None,
        kimi_client_factory: Optional[Callable[[], object]] = None,
        kimi_enabled: bool = True,
        kimi_usage_path: Optional[str] = None,
        ticket_dir: Optional[str] = None,
        notify: Optional[Callable[[str], None]] = None,
        now_fn: Optional[Callable[[], float]] = None,
        date_fn: Optional[Callable[[], str]] = None,
        interval_provider: Optional[Callable[[], float]] = None,
    ):
        self._enabled_check = enabled_check or (lambda: True)
        self._active_check = active_check or (lambda: True)
        self._auto_play_check = auto_play_check or (lambda: True)
        self._window_provider = window_provider or (lambda: None)
        self._titles_provider = game_titles_provider or (lambda: [])
        self._shot_fn = shot_fn or capture_region_bgr
        self._full_shot_fn = full_shot_fn or capture_full_screen_bgr
        self._ended_template_path = ended_template_path or resource_path(
            "images", "match_ended_popup.png"
        )
        self._lobby_template_path = lobby_template_path or resource_path(
            "images", "lobby_10min.png"
        )
        self._classifier = classifier
        self._clicker_factory = clicker_factory or PynputClicker
        self._api = input_api if input_api is not None else WindowsInputAPI()
        self._kimi_client_factory = kimi_client_factory
        self._kimi_client = None
        self._kimi_enabled = bool(kimi_enabled)
        self._kimi_usage_path = kimi_usage_path
        self._ticket_dir = ticket_dir
        self._notify = notify
        self._now = now_fn or time.monotonic
        self._today_fn = date_fn or (lambda: time.strftime("%Y-%m-%d"))
        self._rng = random.Random()
        # 可调「巡查间隔」：棋子多久没变化开始排查（秒，运行时配置 patrol_interval_sec）。
        # 其余阈值按它成比例推导（见 _apply_interval），用户只面对一个旋钮。
        self._interval_provider = interval_provider

        self._lock = threading.RLock()
        self._templates = {}            # kind -> 模板数组或 None
        self._clicker = None
        self._events = deque(maxlen=120)  # 最近事件（工单 log_tail 用）

        # ---- 进度 ----
        self._board_sig = None
        self._last_progress = None      # monotonic（now_fn）；None=未武装/暂停
        self._progress_seq = 0

        # ---- 当前停滞事件的状态 ----
        self._stage = 0                 # 0 正常 / 1 L1 / 2 L2 / 3 L3 / 4 L4
        self._next_action_at = 0.0
        self._incident_started_at = None
        self._soft_attempts = 0
        self._screen_checks = 0
        self._screen_actions = 0
        self._unknown_screen_seen = 0
        self._kimi_calls_incident = 0
        self._last_screen_action = ""
        self._kimi_last_result = None
        self._ticket_written = False
        self._last_ticket_dir = None
        self._last_status_log_at = 0.0

        # ---- Kimi 全局预算 ----
        self._usage_date = self._today_fn()
        self._kimi_daily_count = 0
        self._kimi_next_allowed_at = 0.0
        self._kimi_balance_cache = (None, 0.0)  # (available or None, fetched_at)
        self._load_kimi_usage()

    # ---------- 外部进度输入（主线程 / 续局线程调用） ----------

    @staticmethod
    def _board_signature(board):
        if board is None:
            return None
        try:
            return tuple(tuple(row) for row in board)
        except TypeError:
            return None

    def note_board(self, board):
        """界面每次收到新棋盘时调用：只有棋盘内容真的变了才算进度。"""
        sig = self._board_signature(board)
        if sig is None:
            return
        now = self._now()
        with self._lock:
            if sig == self._board_sig:
                return
            self._board_sig = sig
            self._mark_progress_locked(now, "棋子变化")

    def note_activity(self, kind: str = "活动"):
        """确认对局有真实进展时调用（如已确认落子）。

        注意：普通按钮点击（尤其可能点在被弹窗遮挡处的「再来一局」）绝不能调它，
        否则盲点一次就刷新停滞计时，L2 永远轮不到处理弹窗。改用 note_event / note_rematch_click。
        """
        now = self._now()
        with self._lock:
            self._mark_progress_locked(now, str(kind or "活动"))

    def note_rematch_click(self):
        """自动续局做了一次按钮点击：只记录到取证事件环，不重置棋子停滞计时。"""
        self.note_event("自动续局: 已执行按钮点击（不重置停滞计时）")

    def note_event(self, text: str):
        """把外部关键事件（如自动走子失败文案）记入巡查事件环，供工单取证。"""
        text = str(text or "").strip()
        if not text:
            return
        with self._lock:
            self._events.append(f"{time.strftime('%H:%M:%S')} {text}")

    def _mark_progress_locked(self, now: float, reason: str):
        prev = self._last_progress
        stalled = (now - prev) if prev is not None else 0.0
        self._last_progress = now
        self._progress_seq += 1
        if self._stage > 0:
            stage = self._stage
            self._reset_incident_locked()
            if stage >= 2:
                msg = f"巡查: 已恢复（{reason}），此前停滞 {stalled:.0f}s（阶段 L{stage}）"
                logger.info(msg)
                self._events.append(f"{time.strftime('%H:%M:%S')} {msg}")
                if self._notify:
                    try:
                        self._notify("巡查: 对局已恢复")
                    except Exception:
                        pass

    def _reset_incident_locked(self):
        self._stage = 0
        self._next_action_at = 0.0
        self._incident_started_at = None
        self._soft_attempts = 0
        self._screen_checks = 0
        self._screen_actions = 0
        self._unknown_screen_seen = 0
        self._kimi_calls_incident = 0
        self._last_screen_action = ""
        self._kimi_last_result = None
        self._ticket_written = False

    # ---------- 可调间隔 ----------

    def set_interval(self, seconds: float):
        """设置「巡查间隔」（棋子多久没变化开始排查，秒）；其余阈值按比例推导。"""
        try:
            soft = float(seconds)
        except (TypeError, ValueError):
            return
        if soft <= 0:
            return
        soft = max(10.0, min(7200.0, soft))
        self.SOFT_STALL_SEC = soft
        self.HARD_STALL_SEC = max(soft + 10.0, soft * 2.0)
        self.KIMI_MIN_STALL_SEC = max(soft + 30.0, soft * 3.2)
        self.KIMI_FORCE_AFTER_SEC = self.KIMI_MIN_STALL_SEC + max(30.0, soft)
        self.TICKET_AFTER_SEC = max(soft + 60.0, soft * 8.0)
        self.SOFT_RETRY_SEC = max(5.0, min(30.0, soft * 0.4))

    def _refresh_interval(self):
        if self._interval_provider is None:
            return
        try:
            raw = self._interval_provider()
        except Exception:
            return
        try:
            sec = float(raw)
        except (TypeError, ValueError):
            return
        if sec > 0:
            self.set_interval(sec)

    def current_interval(self) -> float:
        return float(self.SOFT_STALL_SEC)

    # ---------- 主循环入口 ----------

    def tick(self):
        """检查一次并至多执行一个恢复动作（由后台线程每 ~2 秒调用）。"""
        self._refresh_interval()
        now = self._now()
        try:
            enabled = bool(self._enabled_check())
        except Exception:
            enabled = False
        if not enabled:
            with self._lock:
                if self._stage:
                    self._reset_incident_locked()
                self._last_progress = None
            return
        try:
            active = bool(self._active_check())
        except Exception:
            active = False
        try:
            auto_play = bool(self._auto_play_check())
        except Exception:
            auto_play = False
        if not active or not auto_play:
            # 助手没在分析 / 没开自动走子：暂停计时，恢复后重新开始算停滞
            with self._lock:
                if self._stage:
                    self._reset_incident_locked()
                self._last_progress = None
            return

        with self._lock:
            if self._last_progress is None:
                self._last_progress = now
            stall = max(0.0, now - self._last_progress)
            self._advance_stage_locked(now, stall)
            stage = self._stage
            next_at = self._next_action_at
            seq = self._progress_seq

        if stage == 0:
            return
        if now < next_at:
            return
        if stage == 1:
            self._do_soft(now, stall, seq)
        elif stage == 2:
            self._do_screen(now, stall, seq)
        elif stage == 3:
            self._do_kimi(now, stall, seq)
        elif stage == 4:
            self._do_ticket(now, stall, seq)

    def _advance_stage_locked(self, now: float, stall: float):
        if self._stage == 0:
            if stall < self.SOFT_STALL_SEC:
                return
            self._stage = 1
            self._incident_started_at = now
            self._next_action_at = now
            self._log_event_locked(f"巡查: 棋子已 {stall:.0f}s 无变化，开始排查（L1 检查窗口）")
        if self._stage == 1 and stall >= self.HARD_STALL_SEC:
            self._stage = 2
            self._next_action_at = min(self._next_action_at, now)
            self._log_event_locked(f"巡查: 停滞 {stall:.0f}s，进入 L2 界面识别与自动处理")
        if self._stage == 2 and stall >= self.HARD_STALL_SEC:
            if self._screen_checks >= 1 and (
                self._screen_actions >= self.MAX_SCREEN_ACTIONS
                or self._unknown_screen_seen >= self.UNKNOWN_SCREEN_ESCALATE
                or stall >= self.KIMI_FORCE_AFTER_SEC
            ) and stall >= self.KIMI_MIN_STALL_SEC:
                self._stage = 3
                self._next_action_at = now
                self._log_event_locked(
                    "巡查: L2 未能恢复（已知界面点击 "
                    f"{self._screen_actions} 次 / 未知界面 {self._unknown_screen_seen} 次），"
                    "升级 L3 Kimi 兜底"
                )
        if self._stage in (1, 2, 3) and stall >= self.TICKET_AFTER_SEC and not self._ticket_written:
            self._stage = 4
            self._next_action_at = now
            self._log_event_locked(f"巡查: 停滞已达 {stall:.0f}s 仍未恢复，转 L4 生成 WorkBuddy 工单")
            return
        if self._stage == 4 and self._ticket_written and now >= self._next_action_at:
            # 已交过工单仍无起色：30 分钟后再来看一次（不重复写工单）
            self._next_action_at = now + self.TICKET_RETRY_SEC

    # ---------- L1：窗口检查 ----------

    def _do_soft(self, now: float, stall: float, seq: int):
        outcome = self._soft_window_check()
        now = self._now()
        with self._lock:
            if seq != self._progress_seq:
                return
            self._soft_attempts += 1
            self._next_action_at = now + self.SOFT_RETRY_SEC
            msg = None
            if outcome == "activated":
                msg = f"巡查: 棋子 {stall:.0f}s 无变化，游戏窗口被遮挡/不在前台，已置前"
            elif outcome == "restored":
                msg = f"巡查: 棋子 {stall:.0f}s 无变化，游戏窗口被最小化，已恢复"
            if msg:
                self._log_event_locked(msg)
        if msg:
            self._notify_text(msg)

    def _soft_window_check(self) -> str:
        """检查游戏窗口是否最小化 / 在后台 / 被遮挡，必要时置前。返回结果标识。"""
        api = self._api
        if api is None or not getattr(api, "available", False):
            return "no_api"
        win = self._safe_window()
        title = str((win or {}).get("title") or "")
        titles = self._titles(title)
        if not titles:
            return "no_titles"
        wanted = {t.lower() for t in titles}
        try:
            hwnds = list(api.find_windows(titles) or [])
        except Exception:
            hwnds = []
        if not hwnds:
            return "no_window"
        hwnd = hwnds[0]
        is_minimized = getattr(api, "is_minimized", None)
        try:
            minimized = bool(is_minimized(hwnd)) if callable(is_minimized) else False
        except Exception:
            minimized = False
        if minimized:
            ok = self._activate(hwnd)
            return "restored" if ok else "activate_failed"
        try:
            fg = str(api.foreground_title() or "").strip()
        except Exception:
            fg = "?"
        if fg.lower() not in wanted:
            ok = self._activate(hwnd)
            return "activated" if ok else "activate_failed"
        # 前台是游戏窗口，但棋盘中心被置顶窗口盖住也算被遮挡
        region = (win or {}).get("region") or {}
        under = ""
        try:
            cx = int(float(region.get("left", 0)) + float(region.get("width", 0)) / 2.0)
            cy = int(float(region.get("top", 0)) + float(region.get("height", 0)) / 2.0)
            under = str(api.window_title_at(cx, cy) or "").strip()
        except Exception:
            under = ""
        if under and under.lower() not in wanted:
            ok = self._activate(hwnd)
            return "activated" if ok else "activate_failed"
        return "ok"

    def _activate(self, hwnd) -> bool:
        try:
            return bool(self._api.activate_window(hwnd))
        except Exception:
            return False

    # ---------- L2：已知界面模板处理 ----------

    def _do_screen(self, now: float, stall: float, seq: int):
        with self._lock:
            if self._screen_actions >= self.MAX_SCREEN_ACTIONS:
                # 动作额度用完：不再点击，等 L3 / L4 接手
                self._next_action_at = now + self.SOFT_RETRY_SEC
                return
        win = self._safe_window()
        region = (win or {}).get("region") if isinstance(win, dict) else None
        title = str((win or {}).get("title") or "") if isinstance(win, dict) else ""
        if not region:
            with self._lock:
                if seq != self._progress_seq:
                    return
                self._screen_checks += 1
                self._unknown_screen_seen += 1
                self._next_action_at = now + self.HARD_RETRY_SEC
                self._log_event_locked("巡查: L2 未找到游戏窗口，稍后重试")
            return
        shot = None
        try:
            shot = self._shot_fn(region)
        except Exception as e:
            logger.debug(f"巡查: L2 截图失败: {e}")
        if shot is None:
            with self._lock:
                if seq != self._progress_seq:
                    return
                self._screen_checks += 1
                self._next_action_at = now + self.HARD_RETRY_SEC
                self._log_event_locked("巡查: L2 游戏窗口截图失败，稍后重试")
            return

        dets = {}
        try:
            dets = self._classify(shot, region) or {}
        except Exception as e:
            logger.debug(f"巡查: L2 模板匹配异常: {e}")

        chosen = None
        if dets.get("match_ended"):
            chosen = ("match_ended", dets["match_ended"], self.MATCH_ENDED_OFFSET)
        elif dets.get("lobby_10min"):
            chosen = ("lobby_10min", dets["lobby_10min"], self.LOBBY_10MIN_OFFSET)

        if chosen is None:
            with self._lock:
                if seq != self._progress_seq:
                    return
                self._screen_checks += 1
                self._unknown_screen_seen += 1
                self._next_action_at = now + self.HARD_RETRY_SEC
                if self._unknown_screen_seen == 1:
                    self._log_event_locked("巡查: L2 界面未匹配到已知画面（大厅/比赛结束弹框），等待或升级")
            return

        kind, (cx, cy, score, sc), (off_x, off_y) = chosen
        px = int(round(float(region.get("left", 0)) + float(cx) + float(off_x) * float(sc)))
        py = int(round(float(region.get("top", 0)) + float(cy) + float(off_y) * float(sc)))
        clicked = False
        if self._ensure_point_visible(px, py, title):
            clicked = self._click_at(px, py)

        now = self._now()
        msg = ""
        with self._lock:
            if seq != self._progress_seq:
                return
            self._screen_checks += 1
            if clicked:
                self._screen_actions += 1
                self._last_screen_action = kind
                if kind == "match_ended":
                    delay = self.SCREEN_AFTER_ENDED_SEC
                    msg = (
                        f"巡查: 发现「比赛已经结束」弹框，已点击「确定」返回大厅"
                        f"（匹配度 {score:.2f}）"
                    )
                else:
                    delay = self.SCREEN_AFTER_LOBBY_SEC
                    msg = f"巡查: 发现排位赛大厅，已点击「10分钟」进入匹配（匹配度 {score:.2f}）"
                self._next_action_at = now + delay
                self._log_event_locked(msg)
            else:
                self._next_action_at = now + self.HARD_RETRY_SEC
                self._log_event_locked(f"巡查: 界面动作 {kind} 点击未成功（被遮挡或窗口无法置前）")
        if msg:
            self._notify_text(msg)

    def _classify(self, shot, region) -> dict:
        if self._classifier is not None:
            return self._classifier(shot, region) or {}
        try:
            scale = float(region.get("width") or 0) / float(CAPTURE_REF_WIDTH)
        except (TypeError, ValueError):
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        scales = (scale,)
        if abs(scale - 1.0) > 0.02:
            scales = (scale, scale * 0.95, scale * 1.05)
        out = {}
        ended = self._get_template("match_ended")
        if ended is not None:
            found = locate_rematch_button(shot, ended, threshold=self.MATCH_THRESHOLD, scales=scales)
            if found:
                out["match_ended"] = found
        if "match_ended" not in out:
            lobby = self._get_template("lobby_10min")
            if lobby is not None:
                found = locate_rematch_button(
                    shot, lobby, threshold=self.LOBBY_MATCH_THRESHOLD, scales=scales
                )
                if found:
                    out["lobby_10min"] = found
        return out

    def _get_template(self, kind: str):
        if kind in self._templates:
            return self._templates[kind]
        path = self._ended_template_path if kind == "match_ended" else self._lobby_template_path
        img = None
        try:
            img = cv2.imread(path, cv2.IMREAD_COLOR)
        except Exception as e:
            logger.warning(f"巡查: 读取模板失败 {path}: {e}")
            img = None
        if img is None or getattr(img, "size", 0) == 0:
            img = None
        self._templates[kind] = img
        return img

    # ---------- L3：Kimi 兜底 ----------

    def _do_kimi(self, now: float, stall: float, seq: int):
        allowed, code, wait = self._kimi_policy_check(now)
        if not allowed:
            if code == "cooldown":
                with self._lock:
                    if seq == self._progress_seq:
                        self._next_action_at = now + max(5.0, float(wait or self.KIMI_ERROR_RETRY_SEC))
                return
            if code == "incident_limit":
                with self._lock:
                    if seq == self._progress_seq:
                        self._next_action_at = now + self.SOFT_RETRY_SEC
                return
            # 未配置 / 每日上限 / 余额不足：放弃 Kimi，等 L4 工单
            with self._lock:
                if seq == self._progress_seq:
                    self._next_action_at = now + self.SOFT_RETRY_SEC
                    self._log_event_locked(f"巡查: Kimi 不可用（{code}），不调用")
            return

        win = self._safe_window()
        region = (win or {}).get("region") if isinstance(win, dict) else None
        title = str((win or {}).get("title") or "") if isinstance(win, dict) else ""
        if not region:
            with self._lock:
                if seq == self._progress_seq:
                    self._next_action_at = now + self.HARD_RETRY_SEC
            return

        shot = None
        try:
            shot = self._shot_fn(region)
        except Exception as e:
            logger.debug(f"巡查: Kimi 前截图失败: {e}")
        if shot is None:
            with self._lock:
                if seq == self._progress_seq:
                    self._next_action_at = now + self.HARD_RETRY_SEC
                    self._log_event_locked("巡查: Kimi 兜底截图失败，稍后重试")
            return

        sent = shot
        orig_h, orig_w = shot.shape[:2]
        try:
            if orig_w > self.KIMI_IMAGE_WIDTH:
                ratio = self.KIMI_IMAGE_WIDTH / float(orig_w)
                sent = cv2.resize(
                    shot,
                    (self.KIMI_IMAGE_WIDTH, max(1, int(round(orig_h * ratio)))),
                    interpolation=cv2.INTER_AREA,
                )
            ok, enc = cv2.imencode(".jpg", sent, [int(cv2.IMWRITE_JPEG_QUALITY), self.KIMI_JPEG_QUALITY])
            image_bytes = enc.tobytes() if ok else None
        except Exception as e:
            logger.debug(f"巡查: Kimi 截图编码失败: {e}")
            image_bytes = None
        if not image_bytes:
            with self._lock:
                if seq == self._progress_seq:
                    self._next_action_at = now + self.HARD_RETRY_SEC
            return

        sent_h, sent_w = sent.shape[:2]
        prompt = self._build_kimi_prompt(stall, region, sent_w, sent_h)
        client = self._get_kimi_client()
        parsed = None
        error_text = ""
        try:
            reply = client.analyze_image(
                prompt,
                image_bytes,
                mime="image/jpeg",
                max_tokens=self.KIMI_MAX_TOKENS,
                reasoning_effort=self.KIMI_REASONING_EFFORT,
            )
            parsed = self._parse_kimi_reply(reply)
            if parsed is None:
                error_text = f"回复无法解析: {str(reply)[:80]!r}"
        except Exception as e:
            error_text = f"{e}"
        now = self._now()

        clicked = False
        px = py = None
        if parsed and parsed.get("action_type") == "click":
            kx, ky = parsed.get("x"), parsed.get("y")
            if (
                isinstance(kx, (int, float)) and isinstance(ky, (int, float))
                and 0 <= kx < sent_w and 0 <= ky < sent_h
            ):
                factor = float(orig_w) / float(sent_w or 1)
                px = int(round(float(region.get("left", 0)) + float(kx) * factor))
                py = int(round(float(region.get("top", 0)) + float(ky) * factor))
                if self._ensure_point_visible(px, py, title):
                    clicked = self._click_at(px, py)

        msg = ""
        with self._lock:
            if self._today_fn() != self._usage_date:
                self._usage_date = self._today_fn()
                self._kimi_daily_count = 0
            self._kimi_daily_count += 1
            self._save_kimi_usage()
            if parsed is not None and not error_text:
                self._kimi_next_allowed_at = now + self.KIMI_MIN_INTERVAL_SEC
            else:
                self._kimi_next_allowed_at = now + self.KIMI_ERROR_RETRY_SEC
            self._kimi_last_result = {
                "at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "cause": (parsed or {}).get("cause", ""),
                "action": (parsed or {}).get("action_type", "none"),
                "clicked": bool(clicked),
                "click": [px, py] if clicked else None,
                "confidence": (parsed or {}).get("confidence"),
                "error": error_text or None,
            }
            if seq == self._progress_seq:
                self._kimi_calls_incident += 1
                if error_text:
                    msg = f"巡查: Kimi 兜底失败（{error_text[:60]}），稍后重试"
                    self._next_action_at = now + self.KIMI_ERROR_RETRY_SEC
                elif parsed is None:
                    msg = "巡查: Kimi 回复无法解析，稍后重试"
                    self._next_action_at = now + self.KIMI_ERROR_RETRY_SEC
                elif clicked:
                    msg = (
                        f"巡查: Kimi 诊断「{parsed.get('cause') or '未知'}」，"
                        f"已点击 ({px},{py})"
                    )
                    self._next_action_at = now + self.ACTION_GRACE_SEC
                else:
                    cause = parsed.get("cause") or "未给出可执行动作"
                    msg = f"巡查: Kimi 诊断「{cause}」，未点击"
                    self._next_action_at = now + self.KIMI_ERROR_RETRY_SEC
                if msg:
                    self._log_event_locked(msg)
        if msg:
            self._notify_text(msg)
        if not error_text:
            try:
                hook = getattr(self, "_on_kimi_call", None)
                if callable(hook):
                    hook()
            except Exception:
                pass

    def _kimi_policy_check(self, now: float) -> Tuple[bool, str, float]:
        if not self._kimi_enabled:
            return False, "未启用", 0.0
        try:
            client = self._get_kimi_client()
        except Exception as e:
            return False, f"客户端初始化失败: {e}", 0.0
        if client is None or not getattr(client, "configured", False):
            return False, "未配置 MOONSHOT_API_KEY", 0.0
        with self._lock:
            if self._today_fn() != self._usage_date:
                self._usage_date = self._today_fn()
                self._kimi_daily_count = 0
                self._save_kimi_usage()
            if self._kimi_calls_incident >= self.KIMI_MAX_PER_INCIDENT:
                return False, "incident_limit", 0.0
            if now < self._kimi_next_allowed_at:
                return False, "cooldown", self._kimi_next_allowed_at - now
            if self._kimi_daily_count >= self.KIMI_DAILY_LIMIT:
                return False, f"今日已达上限 {self.KIMI_DAILY_LIMIT} 次", 0.0
        bal = self._get_kimi_balance(client, now)
        if bal is not None and float(bal) < float(self.KIMI_MIN_BALANCE):
            return False, f"余额不足 ¥{float(bal):.2f}", 0.0
        return True, "ok", 0.0

    def _get_kimi_client(self):
        if self._kimi_client is None:
            if self._kimi_client_factory is not None:
                self._kimi_client = self._kimi_client_factory()
            else:
                from app.chess.kimi import KimiClient

                self._kimi_client = KimiClient(timeout=15.0)
        return self._kimi_client

    def _get_kimi_balance(self, client, now: float) -> Optional[float]:
        cached_val, cached_at = self._kimi_balance_cache
        if cached_at and (now - cached_at) < self.KIMI_BALANCE_CACHE_SEC:
            return cached_val
        value = None
        try:
            info = client.balance()
            if isinstance(info, dict):
                value = float(info.get("available", 0.0) or 0.0)
        except Exception as e:
            logger.debug(f"巡查: 查询 Kimi 余额失败: {e}")
            value = None
        self._kimi_balance_cache = (value, now if value is not None else now - self.KIMI_BALANCE_CACHE_SEC + 60.0)
        return value

    def _build_kimi_prompt(self, stall: float, region: dict, sent_w: int, sent_h: int) -> str:
        info = {
            "场景": "中国象棋自动助手（自动识别棋盘 + 引擎 + 自动鼠标走子）的巡检",
            "棋子停滞秒数": int(round(stall)),
            "已尝试的自动恢复": {
                "L1置前窗口次数": self._soft_attempts,
                "L2界面识别次数": self._screen_checks,
                "L2已点击次数": self._screen_actions,
                "L2未知界面次数": self._unknown_screen_seen,
                "Kimi已调用次数": self._kimi_calls_incident,
            },
            "游戏窗口_屏幕物理像素": {
                k: int(round(float(region.get(k, 0)))) for k in ("left", "top", "width", "height")
            },
            "所附截图尺寸_像素": {"宽": int(sent_w), "高": int(sent_h)},
        }
        return (
            "你是中国象棋自动助手的巡检诊断器。助手靠识别棋盘、引擎算招、鼠标点击自动对局，"
            "现在棋子已经长时间没有变化、自动恢复也无效。下面附上当前游戏窗口的截图"
            "（网页/小程序风格，可能是棋盘、结算、弹窗、大厅、广告等画面）。\n"
            "请判断卡住的直接原因，并只给一个最小恢复动作。\n"
            f"现场信息：{json.dumps(info, ensure_ascii=False)}\n"
            "只输出一行 JSON，不要 markdown、不要多余解释：\n"
            '{"cause":"不超过25字的中文原因","action":{"type":"click","x":整数,"y":整数},"confidence":0.0到1.0}\n'
            "规则：x/y 是相对于所附截图像素的整数坐标；只有截图里明确存在需要点的按钮/弹窗"
            "（确定、关闭、X、再来一局、取消、返回等）才返回 click，并尽量点按钮中心；"
            "画面是正常对局、等待对方思考、匹配中等，或你无法确定，就返回 "
            '{"cause":"...","action":{"type":"none"},"confidence":0.0}。不要猜坐标。'
        )

    @staticmethod
    def _parse_kimi_reply(text):
        if not text:
            return None
        s = str(text).strip()
        s = re.sub(r"^```(?:json)?\s*|\s*```$", "", s, flags=re.IGNORECASE).strip()
        start = s.find("{")
        end = s.rfind("}")
        if start < 0 or end <= start:
            return None
        try:
            data = json.loads(s[start:end + 1])
        except Exception:
            return None
        if not isinstance(data, dict):
            return None
        cause = str(data.get("cause") or "").strip()[:80]
        action = data.get("action") if isinstance(data.get("action"), dict) else {}
        atype = str(action.get("type") or "none").strip().lower()
        out = {"cause": cause, "action_type": atype}
        if atype == "click":
            try:
                out["x"] = int(round(float(action.get("x"))))
                out["y"] = int(round(float(action.get("y"))))
            except (TypeError, ValueError):
                out["action_type"] = "none"
        try:
            out["confidence"] = float(data.get("confidence"))
        except (TypeError, ValueError):
            pass
        return out

    # ---------- L4：WorkBuddy 工单 ----------

    def _do_ticket(self, now: float, stall: float, seq: int):
        with self._lock:
            if self._ticket_written:
                self._next_action_at = now + self.TICKET_RETRY_SEC
                return
        win = self._safe_window()
        region = (win or {}).get("region") if isinstance(win, dict) else None
        title = str((win or {}).get("title") or "") if isinstance(win, dict) else ""
        root = self._ticket_dir or os.environ.get(TICKET_ROOT_ENV) or DEFAULT_TICKET_DIR
        stamp = time.strftime("%Y%m%d-%H%M%S")
        tdir = os.path.join(root, "tickets", f"ticket-{stamp}")
        suffix = 2
        while os.path.exists(tdir):
            tdir = os.path.join(root, "tickets", f"ticket-{stamp}-{suffix}")
            suffix += 1

        game_img = None
        full_img = None
        if region:
            try:
                game_img = self._shot_fn(region)
            except Exception:
                game_img = None
        try:
            full_img = self._full_shot_fn()
        except Exception:
            full_img = None

        with self._lock:
            events_snapshot = list(self._events)
            attempts = {
                "L1_window_checks": self._soft_attempts,
                "L2_screen_checks": self._screen_checks,
                "L2_actions": self._screen_actions,
                "L2_unknown_screens": self._unknown_screen_seen,
                "kimi_calls": self._kimi_calls_incident,
            }
            kimi_last = dict(self._kimi_last_result) if self._kimi_last_result else None
            stage = self._stage
            incident_started = self._incident_started_at

        ticket = {
            "schema": "chess-patrol-ticket/1",
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "app": "chess-helper-app",
            "window_title": title,
            "window_region": region,
            "stall_seconds": int(round(stall)),
            "stage": stage,
            "attempts": attempts,
            "kimi": kimi_last,
            "recent_events": events_snapshot[-60:],
            "files": {
                "game": "game.png" if game_img is not None else None,
                "full": "full.png" if full_img is not None else None,
                "log_tail": "log_tail.txt",
            },
            "hint": "WorkBuddy：请读 ticket.json + 截图，判断卡住原因；能程序修复就改代码/加模板，"
                    "否则按 README.md 处理并告知用户。",
        }

        ok = False
        err = ""
        try:
            os.makedirs(tdir, exist_ok=True)
            game_ok = _write_png(os.path.join(tdir, "game.png"), game_img)
            full_ok = _write_png(os.path.join(tdir, "full.png"), full_img)
            ticket["files"]["game"] = "game.png" if game_ok else None
            ticket["files"]["full"] = "full.png" if full_ok else None
            with open(os.path.join(tdir, "ticket.json"), "w", encoding="utf-8") as f:
                json.dump(ticket, f, ensure_ascii=False, indent=2)
            with open(os.path.join(tdir, "log_tail.txt"), "w", encoding="utf-8") as f:
                f.write("\n".join(events_snapshot[-80:]) + "\n")
            readme = [
                "# 象棋助手巡查工单",
                "",
                f"- 生成时间：{ticket['created_at']}",
                f"- 停滞时长：约 {ticket['stall_seconds']} 秒（棋子画面无变化）",
                f"- 游戏窗口：{title!r} {region}",
                f"- 已尝试：{json.dumps(attempts, ensure_ascii=False)}",
                f"- Kimi 结果：{json.dumps(kimi_last, ensure_ascii=False)}",
                "",
                "## 现场文件",
                "- `game.png`：游戏窗口截图（若有）",
                "- `full.png`：整屏截图（若有）",
                "- `ticket.json`：完整现场与最近事件",
                "- `log_tail.txt`：巡查最近事件摘要",
                "",
                "## 交给 WorkBuddy",
                "请查看截图与事件，判断卡住原因：能通过改代码/补模板/补恢复逻辑解决就修复并补测试；",
                "若是运行环境问题（窗口被挡、需要登录等），按现场把该做的操作做完后告知用户。",
            ]
            with open(os.path.join(tdir, "README.md"), "w", encoding="utf-8") as f:
                f.write("\n".join(readme) + "\n")
            ok = True
        except Exception as e:
            err = str(e)

        now = self._now()
        msg = ""
        with self._lock:
            if seq != self._progress_seq:
                return
            if ok:
                self._ticket_written = True
                self._last_ticket_dir = tdir
                self._next_action_at = now + self.TICKET_RETRY_SEC
                msg = f"巡查: 已生成 WorkBuddy 工单 → {tdir}"
                self._log_event_locked(msg)
            else:
                self._next_action_at = now + self.HARD_RETRY_SEC
                self._log_event_locked(f"巡查: 生成 WorkBuddy 工单失败: {err}")
        if msg:
            self._notify_text("巡查: 已生成 WorkBuddy 工单，等待处理")

    # ---------- Kimi 用量持久化 ----------

    def _load_kimi_usage(self):
        p = self._kimi_usage_path
        if not p:
            return
        try:
            with open(p, "r", encoding="utf-8") as f:
                data = json.load(f)
            if str(data.get("date")) == self._today_fn():
                self._kimi_daily_count = int(data.get("count", 0) or 0)
        except Exception:
            pass

    def _save_kimi_usage(self):
        p = self._kimi_usage_path
        if not p:
            return
        try:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            with open(p, "w", encoding="utf-8") as f:
                json.dump(
                    {"date": self._usage_date, "count": int(self._kimi_daily_count)},
                    f,
                    ensure_ascii=False,
                )
        except Exception as e:
            logger.debug(f"巡查: 保存 Kimi 用量失败: {e}")

    # ---------- 窗口 / 点击 / 可见性 ----------

    def _safe_window(self):
        try:
            return self._window_provider()
        except Exception as e:
            logger.debug(f"巡查: 获取游戏窗口异常: {e}")
            return None

    def _titles(self, fallback_title: str = "") -> list:
        titles = []
        try:
            titles = [str(t).strip() for t in (self._titles_provider() or []) if str(t).strip()]
        except Exception:
            titles = []
        if not titles and fallback_title:
            titles = [fallback_title.strip()]
        return titles

    def _blocked_at(self, x: int, y: int, title: str = "") -> bool:
        api = self._api
        if api is None or not getattr(api, "available", False):
            return False
        titles = self._titles(title)
        if not titles:
            return False
        wanted = {t.lower() for t in titles}
        try:
            fg = str(api.foreground_title() or "").strip()
        except Exception:
            fg = "?"
        if fg.lower() not in wanted:
            return True
        try:
            under = str(api.window_title_at(int(x), int(y)) or "").strip()
        except Exception:
            under = "?"
        return under.lower() not in wanted

    def _ensure_point_visible(self, x: int, y: int, title: str = "") -> bool:
        """与自动走子一致的可见性校验：必要时把游戏窗口提到前台再重点一次。"""
        if not self._blocked_at(x, y, title):
            return True
        titles = self._titles(title)
        if not titles:
            return True
        deadline = time.monotonic() + float(self.VISIBLE_RETRY_TIMEOUT_SEC)
        while True:
            try:
                for hwnd in self._api.find_windows(titles):
                    if self._activate(hwnd):
                        break
            except Exception:
                pass
            time.sleep(self.ACTIVATE_WAIT_SEC)
            if not self._blocked_at(x, y, title):
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(self.VISIBLE_RETRY_INTERVAL_SEC)

    def _click_at(self, x: int, y: int) -> bool:
        clicker = self._get_clicker()
        if clicker is None:
            return False
        original = None
        try:
            original = clicker.get_position()
        except Exception:
            original = None
        try:
            clicker.move_to(int(x), int(y))
            time.sleep(self.MOVE_SETTLE_SEC)
            clicker.press()
            try:
                time.sleep(self.CLICK_HOLD_SEC)
            finally:
                clicker.release()
            time.sleep(self.RESTORE_DELAY_SEC)
            return True
        except Exception as e:
            logger.warning(f"巡查: 点击失败: {e}")
            return False
        finally:
            if original is not None:
                try:
                    clicker.move_to(*original)
                except Exception:
                    pass

    def _get_clicker(self):
        if self._clicker is None:
            try:
                self._clicker = self._clicker_factory()
            except Exception as e:
                logger.debug(f"巡查: 创建鼠标控制器失败: {e}")
                return None
        return self._clicker

    # ---------- 事件 / 通知 / 状态 ----------

    def _log_event_locked(self, text: str):
        logger.info(text)
        self._events.append(f"{time.strftime('%H:%M:%S')} {text}")

    def _notify_text(self, text: str):
        if not self._notify:
            return
        try:
            self._notify(str(text))
        except Exception:
            pass

    def status(self) -> dict:
        """当前巡查状态快照（界面/测试用）。"""
        with self._lock:
            now = self._now()
            stall = max(0.0, now - self._last_progress) if self._last_progress is not None else 0.0
            return {
                "stage": self._stage,
                "stall_seconds": stall,
                "soft_attempts": self._soft_attempts,
                "screen_checks": self._screen_checks,
                "screen_actions": self._screen_actions,
                "unknown_screen_seen": self._unknown_screen_seen,
                "kimi_calls_incident": self._kimi_calls_incident,
                "kimi_daily": self._kimi_daily_count,
                "ticket_written": self._ticket_written,
                "last_ticket_dir": self._last_ticket_dir,
                "kimi_last_result": dict(self._kimi_last_result) if self._kimi_last_result else None,
            }
