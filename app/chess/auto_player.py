"""自动走子：把引擎推荐着法自动点击到游戏棋盘上。

坐标链路与识别完全对称（见 ``recognizer.map_grid_centers`` 与
``board_display.update_arrow``）::

    引擎着法（如 h2e2） --move_to_cells--> 棋盘数组坐标 (row, col)
    (row, col)        --cell_to_screen--> 物理屏幕像素（region + board_coords 线性映射）

安全约束（宁可漏点，不可错点）：
  * 默认关闭；只有用户显式开启「自动走子」且助手处于运行状态时才动作；
  * 只响应主推荐着法（``auto_execute=False`` 的变招消息会被忽略）；
  * 真正点击前再次确认「当前识别局面 == 推荐时局面」，否则判为过期并放弃；
  * 校验起点棋子属于我方、目标点不是己方棋子；
  * 校验两个点击点都落在游戏窗口上（被遮挡时先尝试把游戏窗口提到前台，
    仍不行则放弃）；
  * 点击后等待识别局面变化；若没变化可重试一次（重试前同样重新校验局面）；
  * 落子前先按「难度」随机等待：简单局面 0.9–1.8 秒，困难局面 2.0–3.5 秒
    （难度由 processor 按引擎探测结果传入）；等待期间持续采样当前画面局面，
    若与推荐局面持续不一致（超过 BOARD_CHANGE_CONFIRM_SEC）立即放弃；
  * 「提子（起点）→ 落子（终点）」两次点击的间隔随机 0.22–0.62 秒，
    鼠标停留/按压时长同样随机，整体落子节奏接近人手下棋。
"""
from __future__ import annotations

import os
import random
import threading
import time
from typing import Callable, Optional, Sequence, Tuple

from app.tools.log_config import get_logger

logger = get_logger(__name__)

BOARD_CANVAS_W = 800.0
BOARD_CANVAS_H = 900.0


def move_to_cells(move: str, is_red: bool) -> Optional[Tuple[int, int, int, int]]:
    """引擎着法字符串 → 棋盘数组坐标 ``(from_row, from_col, to_row, to_col)``。

    与 ``BoardCanvas.update_arrow`` 使用同一套翻面规则：
    - 红方在下（``is_red=True``）：列不变、行 = 9 - 路数；
    - 黑方在下（``is_red=False``）：行不变、列 = 8 - 列。
    """
    if not isinstance(move, str) or len(move) != 4:
        return None
    try:
        sc = ord(move[0].lower()) - ord("a")
        sr = int(move[1])
        ec = ord(move[2].lower()) - ord("a")
        er = int(move[3])
    except (TypeError, ValueError):
        return None
    if not (0 <= sc <= 8 and 0 <= ec <= 8 and 0 <= sr <= 9 and 0 <= er <= 9):
        return None
    if is_red:
        return (9 - sr, sc, 9 - er, ec)
    return (sr, 8 - sc, er, 8 - ec)


def cell_to_screen(row: int, col: int, region: dict, board_coords: dict):
    """棋盘格坐标 → 物理屏幕像素（格点中心）。

    ``region`` 是物理像素的棋盘截图区域（left/top/width/height），
    ``board_coords`` 是 800x900 画布上的格点坐标（x 9 个、y 10 个），
    映射公式与 ``recognizer.map_grid_centers`` 一致。
    """
    if not region:
        return None
    try:
        left = float(region["left"])
        top = float(region["top"])
        width = float(region["width"])
        height = float(region["height"])
    except (KeyError, TypeError, ValueError):
        return None
    xs = list((board_coords or {}).get("x") or [])
    ys = list((board_coords or {}).get("y") or [])
    if not (0 <= row < len(ys) and 0 <= col < len(xs)):
        return None
    x = left + float(xs[col]) / BOARD_CANVAS_W * width
    y = top + float(ys[row]) / BOARD_CANVAS_H * height
    return int(round(x)), int(round(y))


def board_signature(board) -> Optional[Tuple[str, ...]]:
    """把 10x9 棋盘数组转成可比较/可哈希的签名；无效返回 None。"""
    if not board:
        return None
    try:
        sig = tuple("".join(str(c) for c in row) for row in board)
    except TypeError:
        return None
    if len(sig) != 10 or any(len(row) != 9 for row in sig):
        return None
    return sig


def boards_equal(a, b) -> bool:
    if a is None or b is None:
        return False
    sig_a = board_signature(a)
    return sig_a is not None and sig_a == board_signature(b)


def validate_move_on_board(move: str, is_red: bool, board):
    """校验推荐着法在当前局面上是否合理，返回 ``(cells, error)``。"""
    cells = move_to_cells(move, is_red)
    if cells is None:
        return None, f"着法格式无效: {move!r}"
    if board is None:
        return None, "没有棋盘局面"
    fr, fc, tr, tc = cells
    try:
        src = board[fr][fc]
        dst = board[tr][tc]
    except (IndexError, TypeError):
        return None, "棋盘坐标越界"
    if src in (None, "", "-"):
        return None, f"起点 ({fr},{fc}) 没有棋子"
    if bool(str(src).isupper()) != bool(is_red):
        return None, f"起点棋子 {src} 不属于我方"
    if dst not in (None, "", "-") and bool(str(dst).isupper()) == bool(str(src).isupper()):
        return None, f"目标点 ({tr},{tc}) 是己方棋子 {dst}"
    return cells, ""


class WindowsInputAPI:
    """Windows 窗口查询 / 前台切换（纯 ctypes，非 Windows 自动降级为不可用）。"""

    def __init__(self):
        self.available = False
        if os.name != "nt":
            return
        try:
            import ctypes
            from ctypes import wintypes

            self._ctypes = ctypes
            self._wintypes = wintypes
            u = ctypes.windll.user32
            self._u = u
            u.WindowFromPoint.argtypes = [wintypes.POINT]
            u.WindowFromPoint.restype = wintypes.HWND
            u.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
            u.GetAncestor.restype = wintypes.HWND
            u.GetWindowTextLengthW.argtypes = [wintypes.HWND]
            u.GetWindowTextLengthW.restype = ctypes.c_int
            u.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
            u.GetWindowTextW.restype = ctypes.c_int
            u.IsWindowVisible.argtypes = [wintypes.HWND]
            u.IsWindowVisible.restype = wintypes.BOOL
            u.IsIconic.argtypes = [wintypes.HWND]
            u.IsIconic.restype = wintypes.BOOL
            u.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            u.ShowWindow.restype = wintypes.BOOL
            u.SetForegroundWindow.argtypes = [wintypes.HWND]
            u.SetForegroundWindow.restype = wintypes.BOOL
            u.GetForegroundWindow.argtypes = []
            u.GetForegroundWindow.restype = wintypes.HWND
            u.BringWindowToTop.argtypes = [wintypes.HWND]
            u.BringWindowToTop.restype = wintypes.BOOL
            u.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            u.GetWindowThreadProcessId.restype = wintypes.DWORD
            u.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
            u.AttachThreadInput.restype = wintypes.BOOL
            u.keybd_event.argtypes = [wintypes.BYTE, wintypes.BYTE, wintypes.DWORD, ctypes.c_size_t]
            u.keybd_event.restype = None
            ctypes.windll.kernel32.GetCurrentThreadId.restype = wintypes.DWORD
            self._enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
            u.EnumWindows.argtypes = [self._enum_proc, wintypes.LPARAM]
            u.EnumWindows.restype = wintypes.BOOL
            self.available = True
        except Exception as e:  # pragma: no cover - 仅异常环境
            logger.warning(f"Windows 窗口 API 不可用: {e}")
            self.available = False

    def _title(self, hwnd) -> str:
        n = self._u.GetWindowTextLengthW(hwnd)
        if n <= 0:
            return ""
        buf = self._ctypes.create_unicode_buffer(n + 1)
        self._u.GetWindowTextW(hwnd, buf, n + 1)
        return buf.value

    def root_window_at(self, x, y) -> int:
        if not self.available:
            return 0
        hwnd = self._u.WindowFromPoint(self._wintypes.POINT(int(x), int(y)))
        if not hwnd:
            return 0
        root = self._u.GetAncestor(hwnd, 2)  # GA_ROOT
        return int(root or hwnd)

    def window_title_at(self, x, y) -> str:
        return self._title(self.root_window_at(x, y)).strip()

    def find_windows(self, titles: Sequence[str]):
        if not self.available:
            return []
        wanted = {str(t).strip().lower() for t in titles if t}
        if not wanted:
            return []
        out = []

        def _cb(hwnd, _lparam):
            try:
                if self._u.IsWindowVisible(hwnd) and self._title(hwnd).strip().lower() in wanted:
                    out.append(int(hwnd))
            except Exception:
                pass
            return True

        try:
            self._u.EnumWindows(self._enum_proc(_cb), 0)
        except Exception:
            return []
        return out

    def foreground_title(self) -> str:
        if not self.available:
            return ""
        try:
            return self._title(self._u.GetForegroundWindow()).strip()
        except Exception:
            return ""

    def is_minimized(self, hwnd) -> bool:
        """窗口是否处于最小化（iconic）状态。"""
        if not self.available or not hwnd:
            return False
        try:
            return bool(self._u.IsIconic(int(hwnd)))
        except Exception:
            return False

    def _alt_tap(self) -> bool:
        """轻敲一次 Alt：让本进程获得「最近收到输入」的资格，绕过 Windows 前台锁定。"""
        try:
            VK_MENU, KEYEVENTF_KEYUP = 0x12, 0x0002
            self._u.keybd_event(VK_MENU, 0, 0, 0)
            self._u.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
            return True
        except Exception:
            return False

    def activate_window(self, hwnd) -> bool:
        """把游戏窗口提到前台（最小化先还原）；返回是否成功设置前台。

        依次尝试：直接 SetForegroundWindow → 轻敲 Alt 后再试 → 借用前台线程输入队列。
        （旧实现在第三级里引用了未导入的 ``ctypes``，NameError 被吞掉后直接返回 False，
        导致前台被别的窗口占用时永远无法把游戏窗口置前。）
        """
        if not self.available or not hwnd:
            return False
        try:
            hwnd = int(hwnd)
            u = self._u
            if u.IsIconic(hwnd):
                u.ShowWindow(hwnd, 9)  # SW_RESTORE
            else:
                u.ShowWindow(hwnd, 5)  # SW_SHOW
            u.SetForegroundWindow(hwnd)
            if int(u.GetForegroundWindow() or 0) == hwnd:
                return True
            self._alt_tap()
            time.sleep(0.03)
            u.SetForegroundWindow(hwnd)
            if int(u.GetForegroundWindow() or 0) == hwnd:
                return True
            # 前台锁定时（用户刚点过助手窗口等）借前台线程输入队列再试一次
            fg = int(u.GetForegroundWindow() or 0)
            if fg:
                try:
                    fg_tid = u.GetWindowThreadProcessId(fg, None)
                    cur_tid = self._ctypes.windll.kernel32.GetCurrentThreadId()
                    u.AttachThreadInput(cur_tid, fg_tid, True)
                    try:
                        u.BringWindowToTop(hwnd)
                        u.SetForegroundWindow(hwnd)
                    finally:
                        u.AttachThreadInput(cur_tid, fg_tid, False)
                except Exception as e:
                    logger.debug(f"activate_window: AttachThreadInput 重试失败: {e}")
            return int(u.GetForegroundWindow() or 0) == hwnd
        except Exception as e:
            logger.debug(f"activate_window 失败: {e}")
            return False


class PynputClicker:
    """真实鼠标点击（pynput 已是项目依赖）。坐标为物理像素（进程 DPI 感知）。"""

    def __init__(self):
        from pynput.mouse import Button, Controller

        self._controller = Controller()
        self._button = Button.left

    def get_position(self):
        try:
            return tuple(int(v) for v in self._controller.position)
        except Exception:
            return None

    def move_to(self, x, y):
        self._controller.position = (int(x), int(y))

    def press(self):
        self._controller.press(self._button)

    def release(self):
        self._controller.release(self._button)


class AutoPlayer:
    """在后台线程里执行「校验 → 点击起点、终点 → 等待棋盘变化」。"""

    # 以下 *_MIN_SEC / *_MAX_SEC 为随机区间（含端点），每次动作独立取值，
    # 让落子频率/点击节奏不固定；测试里把区间两端都设为 0 即可完全确定。
    # 落子前等待按难度在「简单区间 ↔ 困难区间」之间线性插值（见 _click_delay_range）
    CLICK_DELAY_MIN_SEC = 0.90       # 简单局面：落子前随机等待下限
    CLICK_DELAY_MAX_SEC = 1.80       # 简单局面：上限
    CLICK_DELAY_HARD_MIN_SEC = 2.00  # 困难局面：下限
    CLICK_DELAY_HARD_MAX_SEC = 3.50  # 困难局面：上限
    MOVE_SETTLE_MIN_SEC = 0.06       # 鼠标移到目标点后停留
    MOVE_SETTLE_MAX_SEC = 0.14
    CLICK_HOLD_MIN_SEC = 0.04        # 按下到抬起
    CLICK_HOLD_MAX_SEC = 0.09
    BETWEEN_CLICKS_MIN_SEC = 0.22    # 起点（提子）与终点（落子）两次点击间隔，同样随机
    BETWEEN_CLICKS_MAX_SEC = 0.62
    RESTORE_DELAY_SEC = 0.25         # 点完后等游戏接收，再把光标移回原位
    VERIFY_TIMEOUT_SEC = 3.0         # 等待识别到棋盘变化的最长时间
    VERIFY_INTERVAL_SEC = 0.1        # 等待期间采样间隔
    BOARD_CHANGE_CONFIRM_SEC = 0.35  # 等待期间局面持续不一致多久才判定失效
    MAX_ATTEMPTS = 2                 # 点击后棋盘没变化时最多再试一次
    ACTIVATE_WAIT_SEC = 0.25         # 把游戏窗口提到前台后的等待
    VISIBLE_RETRY_TIMEOUT_SEC = 2.6  # 被外部弹窗抢焦点/遮挡时，持续尝试置前的总时长
    VISIBLE_RETRY_INTERVAL_SEC = 0.35  # 两次置前尝试之间的间隔

    def __init__(
        self,
        *,
        enabled: bool = False,
        active_check: Optional[Callable[[], bool]] = None,
        board_provider: Optional[Callable[[], object]] = None,
        region_provider: Optional[Callable[[], Optional[dict]]] = None,
        board_coords_provider: Optional[Callable[[], dict]] = None,
        game_titles_provider: Optional[Callable[[], Sequence[str]]] = None,
        clicker_factory: Optional[Callable[[], object]] = None,
        input_api=None,
        notify: Optional[Callable[[str], None]] = None,
        rng: Optional[random.Random] = None,
    ):
        self._enabled = bool(enabled)
        self._rng = rng or random.Random()
        self._active_check = active_check or (lambda: True)
        self._board_provider = board_provider or (lambda: None)
        self._region_provider = region_provider or (lambda: None)
        self._board_coords_provider = board_coords_provider or (lambda: {})
        self._game_titles_provider = game_titles_provider or (lambda: [])
        self._clicker_factory = clicker_factory or PynputClicker
        self._api = input_api if input_api is not None else WindowsInputAPI()
        self._notify = notify

        self._clicker = None
        self._cv = threading.Condition()
        self._pending = None
        self._busy = False
        self._shutdown = False
        self._last_sig = None
        self._worker = threading.Thread(target=self._run, name="auto-player", daemon=True)
        self._worker.start()

    # ---------- 对外接口 ----------

    @property
    def enabled(self) -> bool:
        return self._enabled

    def set_enabled(self, enabled: bool):
        self._enabled = bool(enabled)
        if not self._enabled:
            self.cancel_pending()
        logger.info(f"自动走子: {'开启' if self._enabled else '关闭'}")

    def cancel_pending(self):
        with self._cv:
            self._pending = None
            self._cv.notify_all()

    def submit(self, move: str, is_red: bool, board, auto_execute: bool = True,
               difficulty: Optional[float] = None, confirm_sec: float = 0.0) -> bool:
        """主推荐消息到达时调用（线程安全）。返回是否受理。

        ``difficulty``（0–1）决定落子前随机等待的长短；``confirm_sec`` > 0 时
        要求点击前局面保持与推荐一致至少这么久（强制同步后的额外复核）。
        """
        if not auto_execute or not self._enabled or not self._is_active():
            return False
        cells, err = validate_move_on_board(move, is_red, board)
        if err:
            logger.warning(f"自动走子忽略推荐: {err} (move={move}, is_red={is_red})")
            return False
        sig = (board_signature(board), move, bool(is_red))
        if sig == self._last_sig:
            return False
        try:
            diff = max(0.0, min(1.0, float(difficulty))) if difficulty is not None else 0.0
        except (TypeError, ValueError):
            diff = 0.0
        try:
            confirm = max(0.0, float(confirm_sec or 0.0))
        except (TypeError, ValueError):
            confirm = 0.0
        with self._cv:
            if self._pending is not None and self._pending.get("signature") == sig:
                return False
            self._pending = {
                "move": move,
                "is_red": bool(is_red),
                "board": [row[:] for row in board],
                "signature": sig,
                "cells": cells,
                "difficulty": diff,
                "confirm_sec": confirm,
            }
            self._cv.notify_all()
        return True

    def wait_idle(self, timeout: float = 3.0) -> bool:
        """等待当前任务处理完（主要给测试/诊断用）。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            with self._cv:
                if self._pending is None and not self._busy:
                    return True
            time.sleep(0.01)
        return False

    def shutdown(self):
        with self._cv:
            self._shutdown = True
            self._pending = None
            self._cv.notify_all()
        try:
            if self._worker.is_alive() and threading.current_thread() is not self._worker:
                self._worker.join(timeout=1.5)
        except Exception:
            pass

    # ---------- 内部实现 ----------

    def _is_active(self) -> bool:
        if not self._enabled:
            return False
        try:
            return bool(self._active_check())
        except Exception:
            return False

    def _sleep(self, seconds: float):
        if seconds and seconds > 0:
            time.sleep(seconds)

    def _random_between(self, low: float, high: float) -> float:
        """在 [low, high] 内取一个随机值（low == high 时退化为固定值）。"""
        try:
            low = max(0.0, float(low))
            high = max(0.0, float(high))
            if high < low:
                low, high = high, low
            return self._rng.uniform(low, high) if high > low else low
        except Exception:
            return 0.0

    def _pause(self, low: float, high: float, label: str = "") -> float:
        """在 [low, high] 内随机等一小段（low == high 时退化为固定值）。"""
        seconds = self._random_between(low, high)
        if seconds > 0:
            self._sleep(seconds)
        if label and seconds > 0:
            logger.debug(f"自动走子: {label} {seconds:.2f}s")
        return seconds

    def _click_delay_range(self, difficulty: float):
        """难度 0→简单区间，难度 1→困难区间，中间线性插值。"""
        try:
            d = max(0.0, min(1.0, float(difficulty or 0.0)))
        except (TypeError, ValueError):
            d = 0.0
        low = self.CLICK_DELAY_MIN_SEC + (self.CLICK_DELAY_HARD_MIN_SEC - self.CLICK_DELAY_MIN_SEC) * d
        high = self.CLICK_DELAY_MAX_SEC + (self.CLICK_DELAY_HARD_MAX_SEC - self.CLICK_DELAY_MAX_SEC) * d
        low, high = max(0.0, low), max(0.0, high)
        if high < low:
            low, high = high, low
        return low, high

    def _wait_before_click(self, board, low: float, high: float, confirm_sec: float = 0.0):
        """落子前等待：按难度随机时长内持续采样画面，确认局面仍与推荐一致。

        返回 ``(随机等待值, 是否可以继续点击)``；等待期间若发现当前画面局面与推荐
        不一致且持续 ``BOARD_CHANGE_CONFIRM_SEC`` 秒，或助手被关闭，则返回 False。
        """
        delay = self._random_between(low, high)
        try:
            target = max(delay, max(0.0, float(confirm_sec or 0.0)))
        except (TypeError, ValueError):
            target = delay
        if target <= 0:
            return delay, True
        deadline = time.monotonic() + target
        diff_since = None
        while True:
            if not self._is_active():
                return delay, False
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            self._sleep(min(self.VERIFY_INTERVAL_SEC, remaining))
            cur = self._safe_board()
            if cur is not None and not boards_equal(cur, board):
                now = time.monotonic()
                if diff_since is None:
                    diff_since = now
                elif now - diff_since >= self.BOARD_CHANGE_CONFIRM_SEC:
                    return delay, False
            else:
                diff_since = None
        return delay, True

    def _emit(self, text: str):
        logger.info(text)
        print(text, flush=True)
        if self._notify is not None:
            try:
                self._notify(text)
            except Exception:
                pass

    def _fail(self, text: str, ui_text: str = ""):
        """写日志并用简短文案通知界面（界面顶部大字号放不下长句）。"""
        logger.info(text)
        print(text, flush=True)
        if self._notify is not None:
            try:
                self._notify(ui_text or text)
            except Exception:
                pass

    def _run(self):
        while True:
            with self._cv:
                while self._pending is None and not self._shutdown:
                    self._cv.wait(0.5)
                if self._shutdown:
                    return
                job = self._pending
                self._pending = None
                self._busy = True
            try:
                self._handle_job(job)
            except Exception as e:  # 后台线程不能因单次异常退出
                logger.error(f"自动走子异常: {e}")
                self._fail(f"自动走子异常: {e}")
            finally:
                with self._cv:
                    self._busy = False

    def _safe_board(self):
        try:
            board = self._board_provider()
        except Exception:
            return None
        if board is None:
            return None
        try:
            return [row[:] for row in board]
        except Exception:
            return None

    def _safe_region(self):
        try:
            return self._region_provider()
        except Exception:
            return None

    def _safe_board_coords(self):
        try:
            return self._board_coords_provider() or {}
        except Exception:
            return {}

    def _game_titles(self):
        try:
            return [str(t) for t in (self._game_titles_provider() or []) if t]
        except Exception:
            return []

    def _get_clicker(self):
        if self._clicker is None:
            try:
                self._clicker = self._clicker_factory()
            except Exception as e:
                logger.error(f"无法创建鼠标控制器: {e}")
                return None
        return self._clicker

    def _block_reason(self, points):
        """当前挡住自动点击的原因；None 表示校验通过（前台是游戏窗口且两点击点都在其上）。"""
        api = self._api
        titles = self._game_titles()
        if api is None or not getattr(api, "available", False) or not titles:
            return None
        wanted = {t.strip().lower() for t in titles}
        fg_getter = getattr(api, "foreground_title", None)
        if callable(fg_getter):
            try:
                fg = str(fg_getter()).strip()
            except Exception:
                fg = "?"
            if fg.lower() not in wanted:
                return f"前台窗口为 {fg!r}"
        for x, y in points:
            try:
                title = str(api.window_title_at(int(x), int(y))).strip()
            except Exception:
                title = "?"
            if title.lower() not in wanted:
                return f"点位({int(x)},{int(y)})最上层窗口为 {title!r}"
        return None

    def _ensure_target_visible(self, points) -> bool:
        """两个点击点都必须落在游戏窗口上；被遮挡/被抢焦点时在限定时间内反复尝试置前。

        外部程序（如常驻的远程工具弹窗）可能瞬时抢走前台或盖住棋盘一两秒，
        单次置前失败并不代表棋盘真的不可用：在 ``VISIBLE_RETRY_TIMEOUT_SEC`` 内
        每隔 ``VISIBLE_RETRY_INTERVAL_SEC`` 重试一次。只有校验真正通过才返回
        True；返回 False 时调用方必须放弃本次点击，绝不向被遮挡的位置点击。
        """
        api = self._api
        if api is None or not getattr(api, "available", False):
            return True
        titles = self._game_titles()
        if not titles:
            return True
        reason = self._block_reason(points)
        if reason is None:
            return True
        try:
            budget = max(0.0, float(getattr(self, "VISIBLE_RETRY_TIMEOUT_SEC", 0.0) or 0.0))
        except (TypeError, ValueError):
            budget = 0.0
        try:
            interval = max(0.0, float(getattr(self, "VISIBLE_RETRY_INTERVAL_SEC", 0.0) or 0.0))
        except (TypeError, ValueError):
            interval = 0.0
        deadline = time.monotonic() + budget
        attempt = 0
        logged_first = False
        while True:
            attempt += 1
            if not self._is_active():
                logger.info(f"自动走子: 窗口校验未通过（{reason}），自动走子已关闭/不活跃，放弃置前")
                return False
            if not logged_first:
                logger.info(f"自动走子: 窗口校验未通过（{reason}），尝试把游戏窗口提到前台")
                logged_first = True
            try:
                for hwnd in api.find_windows(titles):
                    if api.activate_window(hwnd):
                        break
            except Exception as e:
                logger.debug(f"自动走子: 激活游戏窗口异常: {e}")
            self._sleep(self.ACTIVATE_WAIT_SEC)
            try:
                reason = self._block_reason(points)
            except Exception as e:
                logger.debug(f"自动走子: 窗口校验异常: {e}")
                reason = "窗口校验异常"
            if reason is None:
                if attempt == 1:
                    logger.info("自动走子: 已把游戏窗口提到前台")
                else:
                    logger.info(f"自动走子: 已把游戏窗口提到前台（重试 {attempt} 次后恢复）")
                return True
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            pause = interval if interval > 0 else 0.05
            self._sleep(min(pause, remaining))
        try:
            fg_after = api.foreground_title()
        except Exception:
            fg_after = "?"
        logger.warning(
            f"自动走子: 仍无法把游戏窗口置前（{reason}，置前后前台={fg_after!r}，已尝试 {attempt} 次）"
        )
        return False

    def _handle_job(self, job: dict):
        move = job["move"]
        board = job["board"]
        difficulty = float(job.get("difficulty") or 0.0)
        confirm_sec = float(job.get("confirm_sec") or 0.0)
        if not self._is_active():
            return
        low, high = self._click_delay_range(difficulty)
        delay, still_valid = self._wait_before_click(board, low, high, confirm_sec)
        if not still_valid:
            if self._is_active():
                logger.info(f"自动走子放弃: 推荐 {move} 等待期间局面变化或识别不稳定")
            return
        logger.info(
            f"自动走子: {move} 难度 {difficulty:.2f} 随机等待 {delay:.2f}s 后落子"
            + (f"（局面复核 {confirm_sec:.1f}s）" if confirm_sec > 0 else "")
        )

        for attempt in range(1, self.MAX_ATTEMPTS + 1):
            if not self._is_active():
                return
            # 1) 局面校验：推荐之后局面变了（手动走子/对手继续/识别抖动）→ 过期放弃
            current = self._safe_board()
            if current is not None and not boards_equal(current, board):
                logger.info(f"自动走子放弃: 推荐 {move} 已过期（局面已变化）")
                return
            # 2) 坐标校验
            region = self._safe_region()
            coords = self._safe_board_coords()
            xs = list(coords.get("x") or [])
            ys = list(coords.get("y") or [])
            if not region or len(xs) < 9 or len(ys) < 10:
                self._fail("自动走子无法定位棋盘区域，已跳过", "自动走子: 无法定位棋盘")
                return
            fr, fc, tr, tc = job["cells"]
            src = cell_to_screen(fr, fc, region, coords)
            dst = cell_to_screen(tr, tc, region, coords)
            if src is None or dst is None:
                self._fail("自动走子坐标换算失败，已跳过", "自动走子: 坐标换算失败")
                return
            # 3) 窗口校验
            if not self._ensure_target_visible((src, dst)):
                self._fail("自动走子跳过：棋盘被遮挡或游戏窗口无法置于前台", "自动走子: 游戏窗口不可用")
                return
            clicker = self._get_clicker()
            if clicker is None:
                self._fail("自动走子不可用：无法创建鼠标控制器", "自动走子: 鼠标控制器不可用")
                return

            original = None
            try:
                original = clicker.get_position()
            except Exception:
                original = None
            try:
                self._click(clicker, src)
                gap = self._pause(self.BETWEEN_CLICKS_MIN_SEC, self.BETWEEN_CLICKS_MAX_SEC)
                if gap > 0:
                    logger.info(f"自动走子: {move} 起点→落点随机间隔 {gap:.2f}s")
                self._click(clicker, dst)
                self._sleep(self.RESTORE_DELAY_SEC)
                if original is not None:
                    try:
                        clicker.move_to(*original)
                    except Exception:
                        pass
                changed = self._wait_for_board_change(board)
            except Exception as e:
                logger.warning(f"自动走子点击失败: {e}")
                changed = False
            finally:
                if original is not None:
                    try:
                        clicker.move_to(*original)
                    except Exception:
                        pass

            if changed:
                self._last_sig = job["signature"]
                logger.info(f"自动走子: {move} 已点击执行（第 {attempt} 次尝试）")
                return
            logger.info(f"自动走子: 点击 {move} 后棋盘未变化（第 {attempt} 次尝试）")

        self._fail(f"自动走子未生效：点击 {move} 后棋盘没有变化，请检查游戏窗口状态", "自动走子未生效,请检查窗口")

    def _click(self, clicker, point):
        clicker.move_to(int(point[0]), int(point[1]))
        self._pause(self.MOVE_SETTLE_MIN_SEC, self.MOVE_SETTLE_MAX_SEC)
        clicker.press()
        self._pause(self.CLICK_HOLD_MIN_SEC, self.CLICK_HOLD_MAX_SEC)
        clicker.release()

    def _wait_for_board_change(self, old_board) -> bool:
        deadline = time.monotonic() + self.VERIFY_TIMEOUT_SEC
        while time.monotonic() < deadline:
            if not self._is_active():
                return False
            current = self._safe_board()
            if current is not None and not boards_equal(current, old_board):
                return True
            self._sleep(self.VERIFY_INTERVAL_SEC)
        return False
