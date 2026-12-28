"""自动续局：结算画面自动点击「再来一局」，让助手可以无人值守连续对局。

触发条件（全部满足才会点击）：
  1. 自动走子已开启且助手处于运行状态（``enabled_check`` / ``active_check``）；
  2. 处理器已判定处于结算/非对局画面（``note_settlement``），且持续超过
     ``CONFIRM_SEC``（等结算动画稳定）；
  3. 在游戏窗口截图里用模板匹配找到「再来一局」按钮（``locate_rematch_button``，
     阈值 ``MATCH_THRESHOLD``，按窗口宽度缩放适配）；
  4. 按钮位置没有被其它窗口遮挡：与自动走子相同的「前台/最上层窗口」校验，
     不通过时在 ``VISIBLE_RETRY_TIMEOUT_SEC`` 内重试把游戏窗口提到前台，
     仍失败则本次不点击（绝不向被遮挡的位置点击）。

点击后会冷却 ``CLICK_COOLDOWN_SEC`` 秒（匹配/开局过渡）；同一结算画面最多连续点
``MAX_CLICKS_PER_SETTLEMENT`` 次，之后放慢到 ``SLOW_RETRY_SEC`` 秒一次，直到看到
游戏画面恢复（``note_game_active``）或助手停止。
"""
from __future__ import annotations

import random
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


def locate_rematch_button(image_bgr, template_bgr, *, threshold: float = 0.80,
                          scales: Sequence[float] = (1.0,)):
    """在窗口截图中模板匹配「再来一局」按钮。

    返回 ``(center_x, center_y, score, scale)``（图像内局部坐标）；找不到返回 None。
    ``scales`` 用于窗口尺寸与模板采集时不一致的情况（按窗口宽度比例缩放模板）。
    """
    if image_bgr is None or template_bgr is None:
        return None
    try:
        ih, iw = image_bgr.shape[:2]
        th0, tw0 = template_bgr.shape[:2]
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
            tpl = template_bgr
        else:
            interp = cv2.INTER_AREA if s < 1.0 else cv2.INTER_LINEAR
            tpl = cv2.resize(template_bgr, (tw, th), interpolation=interp)
        try:
            res = cv2.matchTemplate(image_bgr, tpl, cv2.TM_CCOEFF_NORMED)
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
    """结算画面自动点「再来一局」的状态机（线程安全由调用方保证：主线程定时调用）。"""

    TEMPLATE_REF_WIDTH = 748.0        # 采集模板时的游戏窗口宽度（物理像素）
    CONFIRM_SEC = 2.0                 # 结算画面持续这么久才点（等动画稳定）
    CLICK_COOLDOWN_SEC = 10.0         # 点击后冷却：等匹配/开局过渡
    MAX_CLICKS_PER_SETTLEMENT = 4     # 同一结算画面最多连续点几次
    SLOW_RETRY_SEC = 20.0             # 超过次数后的慢速重试间隔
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
        self._clicker_factory = clicker_factory or PynputClicker
        self._api = input_api if input_api is not None else WindowsInputAPI()
        self._notify = notify
        self._rng = rng or random.Random()
        self._now = now_fn or time.monotonic

        self._template = None          # None=未加载；False=加载失败
        self._clicker = None
        self._settlement_active = False
        self._clicks = 0
        self._next_click_at = 0.0
        self._last_log_key = ""
        self._last_log_at = 0.0

    # ---------- 状态输入 ----------

    def note_settlement(self):
        """处理器通知进入/保持在结算（非对局）画面。"""
        if self._settlement_active:
            return
        self._settlement_active = True
        self._clicks = 0
        now = self._now()
        self._next_click_at = now + max(0.0, float(self.CONFIRM_SEC))
        logger.info(f"自动续局: 检测到结算画面，{self.CONFIRM_SEC:.1f}s 后尝试点击「再来一局」")

    def note_game_active(self):
        """处理器通知看到了有效棋局画面（开局/对局中）。"""
        if not self._settlement_active and not self._clicks:
            return
        if self._clicks:
            logger.info(f"自动续局: 新对局已开始（结算期间共点击 {self._clicks} 次）")
        self.reset()

    def reset(self):
        self._settlement_active = False
        self._clicks = 0
        self._next_click_at = 0.0

    # ---------- 查询（便于界面/测试） ----------

    @property
    def settlement_active(self) -> bool:
        return self._settlement_active

    @property
    def clicks_in_settlement(self) -> int:
        return self._clicks

    # ---------- 主循环（主线程定时调用） ----------

    def tick(self) -> Optional[Tuple[int, int]]:
        """检查一次并（满足条件时）点击「再来一局」。返回点击的屏幕坐标或 None。"""
        try:
            enabled = bool(self._enabled_check())
            active = bool(self._active_check())
        except Exception:
            enabled = active = False
        if not enabled or not active:
            if self._settlement_active:
                self.reset()
            return None
        if not self._settlement_active:
            return None
        now = self._now()
        if now < self._next_click_at:
            return None

        win = None
        try:
            win = self._window_provider()
        except Exception as e:
            logger.debug(f"自动续局: 获取游戏窗口异常: {e}")
        region = (win or {}).get("region") if isinstance(win, dict) else None
        if not region:
            self._throttled_log("no_window", "自动续局: 未找到游戏窗口，稍后重试", "debug")
            return None

        template = self._get_template()
        if template is None:
            self._throttled_log("no_template", "自动续局: 缺少「再来一局」按钮模板，无法自动续局", "warning")
            return None

        try:
            shot = self._shot_fn(region)
        except Exception as e:
            logger.debug(f"自动续局: 截图异常: {e}")
            shot = None
        if shot is None:
            self._throttled_log("no_shot", "自动续局: 截图失败，稍后重试", "debug")
            return None

        try:
            scale = float(region.get("width") or 0) / float(self.TEMPLATE_REF_WIDTH)
        except (TypeError, ValueError):
            scale = 1.0
        if scale <= 0:
            scale = 1.0
        scales = (scale * 0.95, scale, scale * 1.05)
        found = locate_rematch_button(shot, template, threshold=self.MATCH_THRESHOLD, scales=scales)
        if not found:
            self._throttled_log(
                "not_found",
                "自动续局: 结算画面中未找到「再来一局」按钮（等待画面变化）",
                "debug",
            )
            return None
        bx, by, score, _used_scale = found
        px = int(round(float(region["left"]) + bx))
        py = int(round(float(region["top"]) + by))

        win_title = str((win or {}).get("title") or "")
        if not self._ensure_point_visible(px, py, win_title):
            self._throttled_log(
                "blocked",
                f"自动续局: 按钮位置({px},{py})被遮挡或游戏窗口无法置前，稍后重试",
                "warning",
            )
            return None

        clicker = self._get_clicker()
        if clicker is None:
            self._throttled_log("no_clicker", "自动续局: 无法创建鼠标控制器，跳过", "warning")
            return None
        try:
            self._click(clicker, px, py)
        except Exception as e:
            logger.warning(f"自动续局: 点击失败: {e}")
            self._throttled_log("click_error", f"自动续局: 点击失败（{e}）", "warning")
            return None

        self._clicks += 1
        if self._clicks < max(1, int(self.MAX_CLICKS_PER_SETTLEMENT)):
            delay = max(0.0, float(self.CLICK_COOLDOWN_SEC))
        else:
            delay = max(0.0, float(self.SLOW_RETRY_SEC))
        self._next_click_at = self._now() + delay
        logger.info(
            f"自动续局: 已点击「再来一局」 位置=({px},{py}) 匹配度={score:.2f} (第 {self._clicks} 次)"
        )
        if self._notify:
            try:
                self._notify("自动续局: 已点击「再来一局」")
            except Exception:
                pass
        return (px, py)

    # ---------- 内部 ----------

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

    def _ensure_point_visible(self, x: int, y: int, title: str = "") -> bool:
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

    def _throttled_log(self, key: str, message: str, level: str = "info"):
        now = self._now()
        if key == self._last_log_key and (now - self._last_log_at) < self.LOG_THROTTLE_SEC:
            return
        self._last_log_key = key
        self._last_log_at = now
        getattr(logger, level, logger.info)(message)
