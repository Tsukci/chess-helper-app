"""自动续局：结算画面自动点击「再来一局」，让助手可以无人值守连续对局。

判定以「画面里真的出现了『再来一局』按钮」为准，不依赖处理器是否已进入结算锁存：
实局中结算屏（小棋盘）常表现为 MARKER_MISSING 丢帧循环、并不一定触发结算消息，
所以直接每 ``SCAN_INTERVAL_SEC`` 秒在游戏窗口截图里模板匹配该按钮。

排位赛结算后会弹「快速升级（看视频可获得额外分数）」弹窗，整屏遮罩会吞掉所有点击，
「再来一局」仍能匹配到但点了没反应（2026-12-29 实局踩坑）。因此每轮同时匹配
``images/ranked_upgrade_popup.png``；识别到该弹窗时优先点它的右上角关闭按钮（X），
关掉后立刻允许点「再来一局」。弹窗模板缺失时只跳过这一步，不影响原有续局逻辑。

排位赛升段时结算屏会被「段位提升」整屏页面盖住（只有左下角一个返回箭头，没有任何
「再来一局」按钮；2026-12-29 实局两次卡住 4 分钟才发现）。因此每轮同时匹配
``images/ranked_promotion.png``（「段位提升」标题条），连续出现 ``PROMO_CONFIRM_SEC``
后点左下角返回箭头，回到普通结算屏后由「再来一局」逻辑继续。

点击条件（全部满足）：
  1. 自动走子已开启且助手处于运行状态（``enabled_check`` / ``active_check``）；
  2. 按钮连续出现超过 ``CONFIRM_SEC``（画面稳定，不是过渡帧）；
  3. 按钮位置没有被其它窗口遮挡：与自动走子相同的「前台/最上层窗口」校验，
     不通过时在 ``VISIBLE_RETRY_TIMEOUT_SEC`` 内重试把游戏窗口提到前台，
     仍失败则本次不点击（绝不向被遮挡的位置点击）；
  4. 距上次点击超过冷却时间：前 ``MAX_CLICKS_PER_SETTLEMENT`` 次冷却
     ``CLICK_COOLDOWN_SEC`` 秒，之后放慢到 ``SLOW_RETRY_SEC`` 秒一次。

按钮消失（进入新对局 / 画面切换）持续 ``RESET_AFTER_ABSENT_SEC`` 秒后，尝试计数清零。

并发注意（实局踩坑 2026-12-29）：窗口查询（win32gui EnumWindows + GetWindowText）会跨线程
给窗口消息（包括本助手自己的 Qt 窗口）。如果后台续局线程在持有锁时做窗口查询，而 Qt 主线程
处理消息时等这把锁，就会与 WM_GETTEXT 互等形成死锁（实测整个进程静止）。因此本类
**只在极短的纯内存状态更新时持锁**，窗口查询 / 截图 / 模板匹配 / 点击等 I/O 一律不持锁，
并用 ``_epoch`` 检测期间是否收到了重置信号。
"""
from __future__ import annotations

import random
import threading
import time
from typing import Callable, Optional, Sequence, Tuple

import cv2  # type: ignore
import numpy as np  # type: ignore

from app.chess.auto_player import PynputClicker, WindowsInputAPI
from app.tools.log_config import get_logger
from app.tools.utils import resource_path

logger = get_logger(__name__)

try:  # 截图用；测试环境可注入 shot_fn，不依赖真实屏幕
    import mss  # type: ignore
except Exception:  # pragma: no cover
    mss = None


def capture_region_bgr(region: dict):
    """截取屏幕矩形区域，返回 BGR 图像（失败返回 None）。"""
    if mss is None or not isinstance(region, dict):
        return None
    try:
        left = int(round(float(region["left"])))
        top = int(round(float(region["top"])))
        width = int(round(float(region["width"])))
        height = int(round(float(region["height"])))
    except (KeyError, TypeError, ValueError):
        return None
    if width <= 0 or height <= 0:
        return None
    try:
        with mss.mss() as sct:
            shot = sct.grab({"left": left, "top": top, "width": width, "height": height})
            img = np.frombuffer(shot.raw, dtype=np.uint8).reshape(shot.height, shot.width, 4)
            return img[:, :, :3].copy()
    except Exception as e:  # pragma: no cover - 真实截图失败
        logger.debug(f"自动续局: 截图失败: {e}")
        return None


def _to_gray(img):
    if img is None:
        return None
    try:
        if img.ndim == 2:
            return img
        if img.shape[2] == 4:
            img = img[:, :, :3]
        return cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    except Exception:
        return None


def locate_rematch_button(image_bgr, template_bgr, *, threshold: float = 0.80,
                          scales: Sequence[float] = (1.0,)):
    """在窗口截图中模板匹配「再来一局」按钮（灰度匹配，快且抗颜色微差）。

    返回 ``(center_x, center_y, score, scale)``（图像内局部坐标）；找不到返回 None。
    ``scales`` 用于窗口尺寸与模板采集时不一致的情况（按窗口宽度比例缩放模板）。
    """
    gray_img = _to_gray(image_bgr)
    gray_tpl0 = _to_gray(template_bgr)
    if gray_img is None or gray_tpl0 is None:
        return None
    try:
        ih, iw = gray_img.shape[:2]
        th0, tw0 = gray_tpl0.shape[:2]
    except Exception:
        return None
    if ih <= 0 or iw <= 0 or th0 <= 0 or tw0 <= 0:
        return None
    best = None
    for s in scales or (1.0,):
        try:
            s = float(s)
        except (TypeError, ValueError):
            continue
        if s <= 0.05:
            continue
        tw = max(8, int(round(tw0 * s)))
        th = max(8, int(round(th0 * s)))
        if th > ih or tw > iw:
            continue
        if (tw, th) == (tw0, th0):
            tpl = gray_tpl0
        else:
            interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_LINEAR
            tpl = cv2.resize(gray_tpl0, (tw, th), interpolation=interp)
        try:
            res = cv2.matchTemplate(gray_img, tpl, cv2.TM_CCOEFF_NORMED)
            _, max_val, _, max_loc = cv2.minMaxLoc(res)
        except Exception:
            continue
        score = float(max_val)
        if best is None or score > best[2]:
            best = (float(max_loc[0]) + tw / 2.0, float(max_loc[1]) + th / 2.0, score, s)
    if best is None or best[2] < float(threshold):
        return None
    return best


class RematchController:
    """按钮出现 → 确认稳定 → 校验可见性 → 点击「再来一局」的状态机（线程安全）。"""

    TEMPLATE_REF_WIDTH = 748.0        # 采集模板时的游戏窗口宽度（物理像素）
    POPUP_TEMPLATE_PATH = "images/ranked_upgrade_popup.png"  # 排位赛「快速升级」弹窗模板
    POPUP_CLOSE_OFFSET = (283.0, -12.5)  # 弹窗模板中心 → 右上角关闭按钮(X) 的偏移（748 宽窗口）
    POPUP_MATCH_THRESHOLD = 0.80      # 弹窗模板匹配阈值
    POPUP_CONFIRM_SEC = 0.8           # 弹窗连续出现这么久才点关闭（防止误点过渡帧）
    POPUP_CLICK_COOLDOWN_SEC = 4.0    # 关闭弹窗后冷却
    PROMO_TEMPLATE_PATH = "images/ranked_promotion.png"  # 排位赛「段位提升」整屏结算模板（标题条）
    PROMO_CLICK_OFFSET = (-308.0, 1152.0)  # 模板中心 → 左下角返回箭头中心（748 宽窗口）
    PROMO_MATCH_THRESHOLD = 0.80      # 段位提升模板匹配阈值
    PROMO_CONFIRM_SEC = 1.0           # 段位提升页连续出现这么久才点返回（防过渡帧）
    PROMO_CLICK_COOLDOWN_SEC = 5.0    # 点返回后的冷却
    CONFIRM_SEC = 2.0                 # 按钮需连续出现这么久才点击
    CLICK_COOLDOWN_SEC = 10.0         # 点击后冷却：等匹配/开局过渡
    MAX_CLICKS_PER_SETTLEMENT = 4     # 连续快速尝试次数上限
    SLOW_RETRY_SEC = 20.0             # 超过次数后的慢速重试间隔
    RESET_AFTER_ABSENT_SEC = 3.0      # 按钮消失这么久后认为已离开结算画面
    MATCH_THRESHOLD = 0.80            # 模板匹配阈值
    VISIBLE_RETRY_TIMEOUT_SEC = 2.6   # 被遮挡时尝试置前的总时长
    VISIBLE_RETRY_INTERVAL_SEC = 0.35
    ACTIVATE_WAIT_SEC = 0.25
    HOLD_MIN_SEC = 0.05
    HOLD_MAX_SEC = 0.12
    MOVE_SETTLE_SEC = 0.06
    RESTORE_DELAY_SEC = 0.08
    LOG_THROTTLE_SEC = 10.0

    def __init__(
        self,
        *,
        enabled_check: Optional[Callable[[], bool]] = None,
        active_check: Optional[Callable[[], bool]] = None,
        window_provider: Optional[Callable[[], Optional[dict]]] = None,
        game_titles_provider: Optional[Callable[[], Sequence[str]]] = None,
        shot_fn: Optional[Callable[[dict], object]] = None,
        template_path: Optional[str] = None,
        popup_template_path: Optional[str] = None,
        promo_template_path: Optional[str] = None,
        clicker_factory: Optional[Callable[[], object]] = None,
        input_api=None,
        notify: Optional[Callable[[str], None]] = None,
        rng: Optional[random.Random] = None,
        now_fn: Optional[Callable[[], float]] = None,
    ):
        self._enabled_check = enabled_check or (lambda: True)
        self._active_check = active_check or (lambda: True)
        self._window_provider = window_provider or (lambda: None)
        self._titles_provider = game_titles_provider or (lambda: [])
        self._shot_fn = shot_fn or capture_region_bgr
        self._template_path = template_path or resource_path("images", "rematch_button.png")
        self._popup_template_path = popup_template_path or resource_path(
            "images", "ranked_upgrade_popup.png"
        )
        self._promo_template_path = promo_template_path or resource_path(
            "images", "ranked_promotion.png"
        )
        self._clicker_factory = clicker_factory or PynputClicker
        self._api = input_api if input_api is not None else WindowsInputAPI()
        self._notify = notify
        self._rng = rng or random.Random()
        self._now = now_fn or time.monotonic

        self._lock = threading.RLock()
        self._template = None          # None=未加载；False=加载失败
        self._popup_template = None    # 同上（排位赛「快速升级」弹窗）
        self._promo_template = None    # 同上（排位赛「段位提升」页面）
        self._clicker = None
        self._seen_since = None        # 按钮连续出现起点（None=当前未看到按钮）
        self._absent_since = None      # 按钮开始消失的时间（None=当前看得到）
        self._clicks = 0               # 本轮续局已点击次数
        self._next_click_at = 0.0
        self._popup_seen_since = None  # 弹窗连续出现起点（None=当前无弹窗）
        self._popup_next_click_at = 0.0
        self._promo_seen_since = None  # 段位提升页连续出现起点（None=当前无）
        self._promo_next_click_at = 0.0
        self._epoch = 0                # 每次重置 +1；tick 用它识别 I/O 期间的重置
        self._reset_pending = False
        self._last_log_key = ""
        self._last_log_at = 0.0

    # ---------- 状态输入（主线程/定时器可调用，绝不长时间阻塞） ----------

    def note_game_active(self):
        """处理器通知看到了有效棋局画面（开局/对局中）：清空续局状态。"""
        if self._lock.acquire(blocking=False):
            try:
                if self._clicks:
                    logger.info(f"自动续局: 新对局已开始（此前共点击 {self._clicks} 次）")
                self._reset_locked()
            finally:
                self._lock.release()
        else:
            # tick 正在做 I/O（不持锁）不会走到这里；万一正巧在状态更新，留给下一轮处理
            self._reset_pending = True

    def reset(self):
        if self._lock.acquire(timeout=0.2):
            try:
                self._reset_locked()
            finally:
                self._lock.release()
        else:
            self._reset_pending = True

    def _reset_locked(self):
        self._seen_since = None
        self._absent_since = None
        self._clicks = 0
        self._next_click_at = 0.0
        self._popup_seen_since = None
        self._popup_next_click_at = 0.0
        self._promo_seen_since = None
        self._promo_next_click_at = 0.0
        self._epoch += 1

    # ---------- 查询（便于界面/测试；字段读取不加锁，Python 下原子） ----------

    @property
    def button_visible(self) -> bool:
        return self._seen_since is not None

    @property
    def clicks_in_settlement(self) -> int:
        return self._clicks

    # ---------- 主循环（后台线程每 ~1 秒调用一次） ----------

    def tick(self) -> Optional[Tuple[int, int]]:
        """检查一次并（满足条件时）点击「再来一局」。返回点击的屏幕坐标或 None。"""
        # 阶段 1：短锁检查状态
        with self._lock:
            if self._reset_pending:
                self._reset_pending = False
                self._reset_locked()
                return None
            try:
                enabled = bool(self._enabled_check())
                active = bool(self._active_check())
            except Exception:
                enabled = active = False
            if not enabled or not active:
                if self._seen_since is not None or self._clicks:
                    self._reset_locked()
                return None
            epoch = self._epoch

        # 阶段 2：I/O 不持锁（窗口查询/截图/模板匹配可能耗时数百毫秒）
        win = None
        try:
            win = self._window_provider()
        except Exception as e:
            logger.debug(f"自动续局: 获取游戏窗口异常: {e}")
        region = (win or {}).get("region") if isinstance(win, dict) else None
        if not region:
            with self._lock:
                if epoch != self._epoch or self._reset_pending:
                    return None
                self._mark_absent_locked(self._now())
                self._throttled_log_locked("no_window", "自动续局: 未找到游戏窗口，稍后重试", "debug")
            return None

        template = self._get_template()
        if template is None:
            with self._lock:
                if epoch != self._epoch or self._reset_pending:
                    return None
                self._mark_absent_locked(self._now())
                self._throttled_log_locked("no_template", "自动续局: 缺少「再来一局」按钮模板，无法自动续局", "warning")
            return None

        shot = None
        try:
            shot = self._shot_fn(region)
        except Exception as e:
            logger.debug(f"自动续局: 截图异常: {e}")
        if shot is None:
            with self._lock:
                if epoch != self._epoch or self._reset_pending:
                    return None
                self._mark_absent_locked(self._now())
                self._throttled_log_locked("no_shot", "自动续局: 截图失败，稍后重试", "debug")
            return None

        try:
            scale = float(region.get("width") or 0) / float(self.TEMPLATE_REF_WIDTH)
        except (TypeError, ValueError):
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        scales = (scale,)
        if abs(scale - 1.0) > 0.02:  # 窗口被缩放过才试邻近比例
            scales = (scale, scale * 0.95, scale * 1.05)
        found = locate_rematch_button(shot, template, threshold=self.MATCH_THRESHOLD, scales=scales)

        popup_found = None
        popup_template = self._get_popup_template()
        if popup_template is not None:
            popup_found = locate_rematch_button(
                shot, popup_template, threshold=self.POPUP_MATCH_THRESHOLD, scales=scales
            )

        promo_found = None
        promo_template = self._get_promo_template()
        if promo_template is not None:
            promo_found = locate_rematch_button(
                shot, promo_template, threshold=self.PROMO_MATCH_THRESHOLD, scales=scales
            )

        # 阶段 3：短锁更新"看到/没看到按钮/弹窗"的状态，判断是否进入点击阶段
        with self._lock:
            if self._reset_pending or epoch != self._epoch:
                return None
            now = self._now()
            if popup_found:
                if self._popup_seen_since is None:
                    self._popup_seen_since = now
                    logger.info("自动续局: 发现「快速升级」弹窗（看视频升级），准备点击右上角关闭")
                popup_ready = (
                    (now - self._popup_seen_since) >= max(0.0, float(self.POPUP_CONFIRM_SEC))
                    and now >= self._popup_next_click_at
                )
            else:
                self._popup_seen_since = None
                popup_ready = False
            if promo_found:
                if self._promo_seen_since is None:
                    self._promo_seen_since = now
                    logger.info("自动续局: 发现「段位提升」页面（升段结算），准备点击左下角返回")
                promo_ready = (
                    (now - self._promo_seen_since) >= max(0.0, float(self.PROMO_CONFIRM_SEC))
                    and now >= self._promo_next_click_at
                )
            else:
                self._promo_seen_since = None
                promo_ready = False
            if found:
                self._absent_since = None
                if self._seen_since is None:
                    self._seen_since = now
                    logger.info("自动续局: 发现「再来一局」按钮，画面稳定后自动点击")
            else:
                self._mark_absent_locked(now)

            if popup_ready:
                # 遮罩会吞掉「再来一局」的点击：先关弹窗
                pcx, pcy, pscore, pscale = popup_found
                off_x, off_y = self.POPUP_CLOSE_OFFSET
                px = int(round(float(region["left"]) + pcx + float(off_x) * pscale))
                py = int(round(float(region["top"]) + pcy + float(off_y) * pscale))
                score = pscore
                click_kind = "popup"
            elif promo_ready:
                # 「段位提升」整屏页只有左下角返回箭头：点它回到普通结算屏
                cx, cy, score, cscale = promo_found
                off_x, off_y = self.PROMO_CLICK_OFFSET
                px = int(round(float(region["left"]) + cx + float(off_x) * cscale))
                py = int(round(float(region["top"]) + cy + float(off_y) * cscale))
                click_kind = "promo"
            elif popup_found or promo_found:
                # 弹窗 / 段位提升页确认中或冷却中，先不动
                return None
            elif not found:
                self._throttled_log_locked(
                    "not_found",
                    "自动续局: 窗口内未发现「再来一局」按钮（对局中/匹配中/等待画面变化）",
                    "debug",
                )
                return None
            else:
                if (now - self._seen_since) < max(0.0, float(self.CONFIRM_SEC)):
                    return None
                if now < self._next_click_at:
                    return None
                bx, by, score, _used_scale = found
                px = int(round(float(region["left"]) + bx))
                py = int(round(float(region["top"]) + by))
                click_kind = "rematch"
            win_title = str((win or {}).get("title") or "")

        # 阶段 4：可见性校验 + 点击（不持锁）
        if not self._ensure_point_visible(px, py, win_title, epoch):
            with self._lock:
                if epoch == self._epoch and not self._reset_pending:
                    self._throttled_log_locked(
                        "blocked",
                        f"自动续局: 待点击位置({px},{py})被遮挡或游戏窗口无法置前，稍后重试",
                        "warning",
                    )
            return None
        with self._lock:
            if self._reset_pending or epoch != self._epoch:
                return None
        clicker = self._get_clicker()
        if clicker is None:
            with self._lock:
                self._throttled_log_locked("no_clicker", "自动续局: 无法创建鼠标控制器，跳过", "warning")
            return None
        try:
            self._click(clicker, px, py)
        except Exception as e:
            logger.warning(f"自动续局: 点击失败: {e}")
            with self._lock:
                self._throttled_log_locked("click_error", f"自动续局: 点击失败（{e}）", "warning")
            return None

        # 阶段 5：短锁记录点击
        with self._lock:
            if click_kind == "popup":
                self._popup_next_click_at = self._now() + max(0.0, float(self.POPUP_CLICK_COOLDOWN_SEC))
                self._next_click_at = 0.0  # 弹窗关掉后允许立即点「再来一局」
                clicks = 0
            elif click_kind == "promo":
                self._promo_next_click_at = self._now() + max(0.0, float(self.PROMO_CLICK_COOLDOWN_SEC))
                self._next_click_at = 0.0  # 返回普通结算屏后允许立即点「再来一局」
                clicks = 0
            else:
                self._clicks += 1
                if self._clicks < max(1, int(self.MAX_CLICKS_PER_SETTLEMENT)):
                    delay = max(0.0, float(self.CLICK_COOLDOWN_SEC))
                else:
                    delay = max(0.0, float(self.SLOW_RETRY_SEC))
                self._next_click_at = self._now() + delay
                clicks = self._clicks
        if click_kind == "popup":
            logger.info(
                f"自动续局: 已点击关闭「快速升级」弹窗 位置=({px},{py}) 匹配度={score:.2f}"
            )
            return (px, py)
        if click_kind == "promo":
            logger.info(
                f"自动续局: 已点击「段位提升」返回按钮 位置=({px},{py}) 匹配度={score:.2f}"
            )
            return (px, py)
        logger.info(
            f"自动续局: 已点击「再来一局」 位置=({px},{py}) 匹配度={score:.2f} (第 {clicks} 次)"
        )
        if self._notify:
            try:
                self._notify("自动续局: 已点击「再来一局」")
            except Exception:
                pass
        return (px, py)

    # ---------- 内部 ----------

    def _mark_absent_locked(self, now: float):
        self._seen_since = None
        if self._absent_since is None:
            self._absent_since = now
            return
        if self._clicks and (now - self._absent_since) >= max(0.0, float(self.RESET_AFTER_ABSENT_SEC)):
            logger.info(f"自动续局: 「再来一局」按钮已消失，重置续局尝试计数（此前 {self._clicks} 次）")
            self._clicks = 0
            self._absent_since = now

    def _get_template(self):
        if self._template is None:
            tpl = None
            try:
                data = np.fromfile(self._template_path, dtype=np.uint8)
                if data.size:
                    tpl = cv2.imdecode(data, cv2.IMREAD_COLOR)
            except Exception as e:
                logger.warning(f"自动续局: 读取按钮模板失败: {e}")
                tpl = None
            self._template = tpl if tpl is not None and getattr(tpl, "size", 0) else False
        return None if self._template is False else self._template

    def _get_popup_template(self):
        if self._popup_template is None:
            tpl = None
            try:
                data = np.fromfile(self._popup_template_path, dtype=np.uint8)
                if data.size:
                    tpl = cv2.imdecode(data, cv2.IMREAD_COLOR)
            except Exception as e:
                logger.warning(f"自动续局: 读取弹窗模板失败: {e}")
                tpl = None
            self._popup_template = tpl if tpl is not None and getattr(tpl, "size", 0) else False
        return None if self._popup_template is False else self._popup_template

    def _get_promo_template(self):
        if self._promo_template is None:
            tpl = None
            try:
                data = np.fromfile(self._promo_template_path, dtype=np.uint8)
                if data.size:
                    tpl = cv2.imdecode(data, cv2.IMREAD_COLOR)
            except Exception as e:
                logger.warning(f"自动续局: 读取段位提升模板失败: {e}")
                tpl = None
            self._promo_template = tpl if tpl is not None and getattr(tpl, "size", 0) else False
        return None if self._promo_template is False else self._promo_template

    def _get_clicker(self):
        if self._clicker is None:
            try:
                self._clicker = self._clicker_factory()
            except Exception as e:
                logger.debug(f"自动续局: 创建鼠标控制器失败: {e}")
                return None
        return self._clicker

    def _titles(self, fallback_title: str = "") -> list:
        titles = []
        try:
            titles = [str(t).strip() for t in (self._titles_provider() or []) if str(t).strip()]
        except Exception:
            titles = []
        if not titles and fallback_title:
            titles = [fallback_title.strip()]
        return titles

    def _block_reason(self, x: int, y: int, title: str = "") -> Optional[str]:
        """与自动走子相同的窗口校验：前台必须是游戏窗口，点位最上层也必须是游戏窗口。"""
        api = self._api
        if api is None or not getattr(api, "available", False):
            return None
        titles = self._titles(title)
        if not titles:
            return None
        wanted = {t.lower() for t in titles}
        fg_getter = getattr(api, "foreground_title", None)
        if callable(fg_getter):
            try:
                fg = str(fg_getter() or "").strip()
            except Exception:
                fg = "?"
            if fg.lower() not in wanted:
                return f"前台窗口为 {fg!r}"
        try:
            under = str(api.window_title_at(int(x), int(y)) or "").strip()
        except Exception:
            under = "?"
        if under.lower() not in wanted:
            return f"点位({int(x)},{int(y)})最上层窗口为 {under!r}"
        return None

    def _is_reset(self, epoch: int) -> bool:
        return self._reset_pending or epoch != self._epoch

    def _ensure_point_visible(self, x: int, y: int, title: str = "", epoch: Optional[int] = None) -> bool:
        api = self._api
        if api is None or not getattr(api, "available", False):
            return True
        titles = self._titles(title)
        if not titles:
            return True
        reason = self._block_reason(x, y, title)
        if reason is None:
            return True
        try:
            budget = max(0.0, float(self.VISIBLE_RETRY_TIMEOUT_SEC))
        except (TypeError, ValueError):
            budget = 0.0
        deadline = time.monotonic() + budget
        while True:
            try:
                if not self._enabled_check() or not self._active_check():
                    return False
            except Exception:
                return False
            if epoch is not None and self._is_reset(epoch):
                return False
            try:
                for hwnd in api.find_windows(titles):
                    if api.activate_window(hwnd):
                        break
            except Exception as e:
                logger.debug(f"自动续局: 激活游戏窗口异常: {e}")
            self._sleep(self.ACTIVATE_WAIT_SEC)
            reason = self._block_reason(x, y, title)
            if reason is None:
                logger.info("自动续局: 已把游戏窗口提到前台")
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            pause = max(0.0, float(self.VISIBLE_RETRY_INTERVAL_SEC)) or 0.05
            self._sleep(min(pause, remaining))
        return False

    def _click(self, clicker, x: int, y: int):
        original = None
        try:
            original = clicker.get_position()
        except Exception:
            original = None
        try:
            clicker.move_to(int(x), int(y))
            self._sleep(self.MOVE_SETTLE_SEC)
            clicker.press()
            try:
                self._sleep(self._random_between(self.HOLD_MIN_SEC, self.HOLD_MAX_SEC))
            finally:
                clicker.release()
            self._sleep(self.RESTORE_DELAY_SEC)
        finally:
            if original is not None:
                try:
                    clicker.move_to(*original)
                except Exception:
                    pass

    def _random_between(self, low: float, high: float) -> float:
        try:
            lo, hi = float(low), float(high)
        except (TypeError, ValueError):
            return 0.0
        if hi < lo:
            lo, hi = hi, lo
        if hi <= 0:
            return 0.0
        return self._rng.uniform(max(0.0, lo), hi)

    def _sleep(self, seconds: float):
        if seconds and seconds > 0:
            time.sleep(seconds)

    def _throttled_log_locked(self, key: str, message: str, level: str = "info"):
        now = self._now()
        if key == self._last_log_key and (now - self._last_log_at) < self.LOG_THROTTLE_SEC:
            return
        self._last_log_key = key
        self._last_log_at = now
        getattr(logger, level, logger.info)(message)
