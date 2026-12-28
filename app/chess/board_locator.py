"""
棋盘定位器模块 (Board Locator)

作用：
    自动检测和定位象棋游戏窗口中的棋盘位置，支持跨平台窗口检测。
    主要用于天天象棋(TT)和JJ象棋(JJ)两个平台的棋盘自动定位。

处理流程：
    1. 窗口检测：检测游戏窗口位置
       - macOS: 使用 Quartz API 搜索窗口
       - Windows: 使用 win32gui API 搜索窗口
       - 其他平台: 降级到全屏检测模式
    
    2. 棋盘定位：在检测到的窗口区域内寻找棋盘
       - 使用霍夫圆检测算法识别棋子
       - 寻找("将"、"卒"、"卒")和("帅"、"兵"、"兵")组合
       - 根据兵卒组合计算棋盘坐标和尺寸
    
    3. 区域计算：根据棋盘位置计算各个功能区域
       - 棋盘区域：用于棋子识别
       - 上方头像区域：用于倒计时检测
       - 下方头像区域：用于倒计时检测
    
    4. 配置更新：将计算出的区域坐标保存到配置文件
       - 更新当前平台的区域配置
       - 保存头像检测区域
       - 保存棋盘截图区域
"""
import mss  # type: ignore
import cv2  # type: ignore
import numpy as np  # type: ignore
import threading
import time
import platform
import logging
import os
import ctypes
from app.tools.utils import app_cache_path
from app.chess.context import context as global_context
from app.chess.recognizer import ChessRecognizer
from app.chess.message import Message, MessageType
from app.chess.message_bus import message_bus
from app.chess.border_detector import reset_border_cache

def _int_region(region):
    """mss.grab 要求坐标为整数，把区域 dict 统一四舍五入转 int，避免 float 报错"""
    if not region:
        return region
    return {k: int(round(float(v))) for k, v in region.items()}


# ---- JJ 棋盘标定锁存（2026-12-29 实局修复） ----
# 实局教训：连续截图每 3 秒重跑 _detect_jj_grid 自标定；残局棋子稀少时格线检测会漂移
# （708x765 → 712x765@top+10 → 728x854@top-40），导致棋盘整体错位、将帅漏读、非法风暴。
# 现在首次得到「几何合理」的标定后锁存：同一窗口尺寸下只按窗口位移平移换算、不再重检；
# 窗口尺寸变化（缩放）才解锁重新标定。
_GRID_CALIBRATION = {"win": None, "reg": None, "pending_win": None, "pending_reg": None}


def reset_grid_calibration():
    """清空棋盘标定锁存（测试 / 手动重定位用）。"""
    _GRID_CALIBRATION.update(win=None, reg=None, pending_win=None, pending_reg=None)


def _note_grid_detection(w, reg):
    """记录一次新鲜自检结果；与上一次一致（同窗平移对齐后偏差 ≤6px）才锁存标定。

    单次检测可能出自过场/开局动画帧（实局 01:20 曾锁到 1704,439,739,765 的漂移值），
    所以要求连续两次不同时刻的自检互相印证，避免一次坏检测把整局锁死。
    返回 True 表示本次之后已锁存。
    """
    cal = _GRID_CALIBRATION
    try:
        pw, pr = cal.get("pending_win"), cal.get("pending_reg")
        if pw and pr and (pw["width"], pw["height"]) == (w["width"], w["height"]):
            dx = w["left"] - pw["left"]; dy = w["top"] - pw["top"]
            shifted = {"left": pr["left"] + dx, "top": pr["top"] + dy,
                       "width": pr["width"], "height": pr["height"]}
            if _regions_close(shifted, reg, tol=6.0):
                _lock_calibration(w, reg)
                cal["pending_win"] = None
                cal["pending_reg"] = None
                return True
        cal["pending_win"] = {k: int(w[k]) for k in ("left", "top", "width", "height")}
        cal["pending_reg"] = {k: int(reg[k]) for k in ("left", "top", "width", "height")}
    except Exception:
        pass
    return False


def _region_plausible(reg, w):
    """JJ 棋盘区域几何合理性：纵横比（约 765/708≈1.08）与窗口内相对位置/占比。"""
    try:
        if not reg or not w or w.get("width", 0) <= 0 or w.get("height", 0) <= 0:
            return False
        width = float(reg["width"]); height = float(reg["height"])
        if width <= 0 or height <= 0:
            return False
        ar = height / width
        if not (1.02 <= ar <= 1.16):
            return False
        fx = (reg["left"] - w["left"]) / float(w["width"])
        fy = (reg["top"] - w["top"]) / float(w["height"])
        fw = width / float(w["width"])
        fh = height / float(w["height"])
        return (-0.02 <= fx <= 0.12 and 0.15 <= fy <= 0.35
                and 0.80 <= fw <= 1.02 and 0.45 <= fh <= 0.66)
    except Exception:
        return False


def _calibrated_region_for(w):
    """已有标定在当前窗口上的区域（窗口尺寸一致时按位移平移）；无则 None。"""
    cal = _GRID_CALIBRATION
    cw, cr = cal.get("win"), cal.get("reg")
    if not cw or not cr or not w:
        return None
    try:
        if (cw["width"], cw["height"]) != (w["width"], w["height"]):
            return None
        dx = w["left"] - cw["left"]; dy = w["top"] - cw["top"]
        return {"left": cr["left"] + dx, "top": cr["top"] + dy,
                "width": cr["width"], "height": cr["height"]}
    except Exception:
        return None


def _lock_calibration(w, reg):
    """锁存一次通过合理性校验的棋盘标定（记录当时的窗口边界与棋盘区域）。"""
    try:
        _GRID_CALIBRATION["win"] = {k: int(w[k]) for k in ("left", "top", "width", "height")}
        _GRID_CALIBRATION["reg"] = {k: int(reg[k]) for k in ("left", "top", "width", "height")}
    except Exception:
        pass


def _regions_close(a, b, tol=10.0):
    try:
        return (abs(a["left"] - b["left"]) <= tol and abs(a["top"] - b["top"]) <= tol
                and abs(a["width"] - b["width"]) <= tol and abs(a["height"] - b["height"]) <= tol)
    except Exception:
        return False


# ---- 后台重定位（禁止在识别线程里同步跑自动定位） ----
# 自动定位（霍夫圆检测，2x 放大图）一次要数秒～二十多秒，期间占住 GIL/识别锁；
# 2026-12-29 实局：结算画面退出后同步重定位，整条流水线冻结 22 秒、日志全停，
# 新开的对局直接超时判负。这里统一改为后台线程执行并做并发/频率保护。
_RELOCATE_LOCK = threading.Lock()
_RELOCATE_STATE = {"running": False, "last_start": 0.0}


def schedule_board_relocate(reason: str = "", min_interval: float = 8.0) -> bool:
    """在后台线程重定位棋盘；已有可信标定（JJ）时直接跳过，避免无谓的霍夫检测。"""
    now = time.time()
    with _RELOCATE_LOCK:
        if _RELOCATE_STATE["running"] or now - _RELOCATE_STATE["last_start"] < min_interval:
            return False
        _RELOCATE_STATE["running"] = True
        _RELOCATE_STATE["last_start"] = now

    def _worker():
        try:
            locator = BoardLocator()
            # JJ 已有锁存标定 → 区域可直接换算，无需再跑慢速自动定位
            if getattr(locator.context, "platform", None) == "JJ":
                try:
                    info_w = (locator.find_game_window("JJ") or {}).get("region")
                except Exception:
                    info_w = None
                if info_w and _calibrated_region_for(info_w) is not None:
                    return
            locator.handle_locating_board_tasks()
        except Exception as e:
            print(f"[relocate] 后台重定位失败({reason}): {e}", flush=True)
        finally:
            with _RELOCATE_LOCK:
                _RELOCATE_STATE["running"] = False

    threading.Thread(target=_worker, name="board-relocate", daemon=True).start()
    return True


# 跨平台窗口检测
WIN32GUI_AVAILABLE = False
_win32gui_module = None

if platform.system() == "Darwin":  # macOS
    import Quartz  # type: ignore
elif platform.system() == "Windows":  # Windows
    try:
        import importlib
        _win32gui_module = importlib.import_module('win32gui')
        WIN32GUI_AVAILABLE = True
    except ImportError:
        print("警告: win32gui模块不可用，请安装: pip install pywin32")
else:  # Linux或其他系统
    print("警告: 当前系统不支持窗口检测，将使用全屏检测")

class LocationError(Exception):
    """棋盘定位器异常类"""
    pass

class WindowError(LocationError):
    """窗口检测错误"""
    pass

class PieceError(LocationError):
    """棋子检测错误"""
    pass

class CombsError(LocationError):
    """棋子组合错误"""
    pass

class BoardLocator:
    def __init__(self, context=None):
        self.stop_event = threading.Event()
        self.context = context or global_context
        self.recognizer = ChessRecognizer()
        
        # 设置日志记录器
        self.logger = logging.getLogger(__name__)
        
        # 游戏窗口标题关键词
        self.game_titles = {
            "JJ": ["JJ象棋"],
            "TT": ["天天象棋"]
        }
        self.window_size = None
        
        # 定位状态管理
        self._relocating = False
        self._relocate_lock = threading.Lock()
        self._located_event = threading.Event()

        # 棋盘和头像区域的基本参数
        # 这些值需要根据实际测量调整 (默认值在1440x900分辨率/窗口尺寸400x753下测得)
        self.piece_mean_r = 17.5    # 棋子平均半径
        self.board_width = 388      # 棋盘宽度
        self.board_height = 416     # 棋盘高度
        self.square_size = 84       # 头像尺寸

        # 动态跟随：记录上次成功定位时的游戏窗口边界，以及棋盘区域相对该窗口的比例
        # 窗口被拖动/缩放后，按实时窗口边界重新换算，而不是复用写死的绝对坐标
        self.base_window_bounds = None
        self.board_fractions = None
    
    def stop(self):
        """停止检测"""
        self.stop_event.set()
    
    def reset(self):
        """重置状态，允许重新开始检测"""
        self.stop_event.clear()

    def find_window_by_title_macos(self, keyword):
        """使用Quartz查找窗口（macOS）"""
        try:
            options = Quartz.kCGWindowListOptionOnScreenOnly
            window_list = Quartz.CGWindowListCopyWindowInfo(options, Quartz.kCGNullWindowID)
            matches = []

            for win in window_list:
                title = win.get('kCGWindowName', '')
                owner = win.get('kCGWindowOwnerName', '')
                
                # Check match in Title OR Owner
                if (title and keyword.lower() in title.lower()) or \
                   (owner and keyword.lower() in owner.lower()):
                    bounds = win.get('kCGWindowBounds', {})
                    matches.append({
                        "title": title,
                        "bounds": (
                            bounds.get('X'),
                            bounds.get('Y'),
                            bounds.get('Width'),
                            bounds.get('Height')
                        )
                    })
            return matches
        except Exception as e:
            print(f"Quartz窗口检测失败: {e}")
            return []

    def _process_dpi_aware(self):
        cached = getattr(self, "_dpi_aware_cache", None)
        if cached is not None:
            return cached
        aware = False
        # Qt/PySide6 通过 SetProcessDpiAwarenessContext 设置感知，
        # 旧的 GetProcessDpiAwareness 会返回 E_INVALIDARG，需查线程上下文
        try:
            ctx = ctypes.windll.user32.GetThreadDpiAwarenessContext()
            if ctx:
                val = ctypes.windll.user32.GetAwarenessFromDpiAwarenessContext(ctx)
                if val in (1, 2):
                    aware = True
        except Exception:
            pass
        if not aware:
            try:
                awareness = ctypes.c_int()
                hr = ctypes.windll.shcore.GetProcessDpiAwareness(
                    ctypes.windll.kernel32.GetCurrentProcess(), ctypes.byref(awareness))
                if hr == 0:
                    aware = awareness.value in (1, 2)
            except Exception:
                aware = False
        self._dpi_aware_cache = aware
        return aware

    def _window_dpi_scale(self, hwnd):
        """获取窗口的 DPI 缩放系数（物理像素 / 逻辑点），失败时回退 1.0"""
        # DPI-aware 进程（Qt/PySide6 会设置）GetWindowRect 已返回物理像素，
        # 再乘缩放系数会把坐标放大两倍，导致截图区域飞出屏幕
        if self._process_dpi_aware():
            return 1.0
        try:
            dpi = ctypes.windll.user32.GetDpiForWindow(hwnd)
            if dpi:
                return dpi / 96.0
        except Exception:
            pass
        try:
            return ctypes.windll.user32.GetDpiForSystem() / 96.0
        except Exception:
            return 1.0

    def find_window_by_title_windows(self, keyword):
        """使用win32gui查找窗口（Windows）

        - 跳过最小化/不可见/离屏/过小的窗口，避免误选聊天等附带标题关键字的窗口
        - GetWindowRect 返回逻辑点，这里按 DPI 换算成物理像素，与 mss 截图坐标一致
        """
        if not WIN32GUI_AVAILABLE:
            return []

        matches = []

        def callback(hwnd, extra):
            if not _win32gui_module.IsWindowVisible(hwnd):
                return
            if _win32gui_module.IsIconic(hwnd):
                return
            title = _win32gui_module.GetWindowText(hwnd)
            if not title:
                return
            # 只接受标题完全一致的窗口，排除聊天/浏览器等标题附带关键字的子串匹配
            if title.strip().lower() != keyword.lower():
                return
            rect = _win32gui_module.GetWindowRect(hwnd)
            x, y, right, bottom = rect
            width = right - x
            height = bottom - y
            # 离屏（最小化还原前的负坐标）或尺寸过小，直接排除
            if x < -100 or y < -100 or width < 100 or height < 100:
                return
            scale = self._window_dpi_scale(hwnd)
            matches.append({
                "title": title,
                "exact": title.strip() == keyword,
                "bounds": (
                    int(round(x * scale)),
                    int(round(y * scale)),
                    int(round(width * scale)),
                    int(round(height * scale))
                )
            })

        _win32gui_module.EnumWindows(callback, None)
        return matches

    def find_window_by_title(self, keyword):
        """跨平台窗口查找"""
        system = platform.system()
        
        if system == "Darwin":  # macOS
            return self.find_window_by_title_macos(keyword)
        elif system == "Windows":  # Windows
            return self.find_window_by_title_windows(keyword)
        else:
            print(f"不支持的操作系统: {system}")
            return []

    def find_game_window(self, platform_name):
        """查找游戏窗口 (Refined Logic)"""
        system = platform.system()
        
        if system not in ["Darwin", "Windows"]:
            print(f"当前系统 {system} 不支持窗口检测，跳过窗口检测")
            return None
        
        # 收集所有匹配的窗口
        # candidates: List of (score, platform, match_info)
        # Score rules:
        # 100: Specific Title (not "微信") + Matches Requested Platform
        # 90:  Specific Title (not "微信") + Matches Other Platform
        # 50:  Generic Title ("微信") + Matches Requested Platform
        # 40:  Generic Title ("微信") + Matches Other Platform
        
        candidates = []
        
        # 遍历所有支持的平台
        for p, titles in self.game_titles.items():
            for title in titles:
                matches = self.find_window_by_title(title)

                if matches:
                    # 精确标题匹配优先；子串匹配（聊天/浏览器附带关键字）分值较低
                    score = 110 if matches[0].get('exact') else 60

                    if p == platform_name:
                        score += 10  # 优先匹配当前请求的平台

                    # 只取第一个匹配项（通常是最上层的）
                    match = matches[0]
                    candidates.append({
                        'score': score,
                        'platform': p,
                        'title': match['title'],
                        'match_info': match
                    })

        if not candidates:
            return None
            
        # 按分数降序排序
        candidates.sort(key=lambda x: x['score'], reverse=True)
        
        # 选择最佳匹配
        best_candidate = candidates[0]
        p = best_candidate['platform']
        match = best_candidate['match_info']
        
        # 构建返回信息
        x, y, width, height = match['bounds']
        self.window_size = (int(width), int(height))
        
        window_info = {
            'platform': p,
            'platform_name': self.game_titles[p][0], # 使用配置的第一个标题作为显示名称
            'title': match['title'],
            'region': {
                'left': int(x),
                'top': int(y),
                'width': int(width),
                'height': int(height)
            },
            'confidence': 1.0 if best_candidate['score'] >= 50 else 0.5
        }

        # 更新上下文中的平台为检测到的平台（只在平台真正变化时）
        if self.context and self.context.platform != p:
            self.context.set_platform(p)
            
        return window_info

    def _find_pieces_in_window(self):
        """在指定游戏窗口内检测将帅"""
        
        # 1. 首先尝试检测游戏窗口
        window_info = self.find_game_window(self.context.platform)
        search_region = None
        
        if window_info:
            # 2. 获取棋盘搜索区域
            region = window_info['region']
            search_region = {
                'left': region['left'],
                'top': region['top'],
                'width': region['width'],
                'height': region['height']
            }
            # 对TT平台：搜索区域左右各收缩25%，更聚焦棋盘区域
            if window_info['platform'] == "TT":
                quarter_w = int(search_region['width'] * 0.25)
                search_region['left'] = int(search_region['left'] + quarter_w)
                search_region['width'] = int(search_region['width'] - 2 * quarter_w)
            # 对JJ平台：搜索区域上下各收缩15%
            elif window_info['platform'] == "JJ":
                shrink_h = int(search_region['height'] * 0.15)
                search_region['top'] = int(search_region['top'] + shrink_h)
                search_region['height'] = int(search_region['height'] - 2 * shrink_h)
        else:
            print("未检测到游戏窗口")
            raise WindowError("未检测到游戏窗口")

        # 1. 截取搜索区域
        with mss.mss() as sct:
            screenshot = sct.grab(_int_region(search_region))
        
        # 2. 转为OpenCV格式
        img_np = np.frombuffer(screenshot.bgra, np.uint8).reshape(screenshot.height, screenshot.width, 4)
        img_np = img_np[:, :, :3].copy()
        
        # 保存搜索区域截图
        search_path = app_cache_path(f"search_region_{window_info['title'].replace(' ', '_')}.jpg")
        cv2.imwrite(search_path, img_np)
        print(f"已保存搜索区域截图: {search_path}")
        
        # 3. 根据平台选择不同的预处理策略
        gray = cv2.cvtColor(img_np, cv2.COLOR_BGR2GRAY)
        
        platform = window_info['platform']
        
        # 3. 图像放大策略
        # 统一放大2倍（TT平台已在截取前收缩区域，这里无需再次裁剪）
        scale_factor = 2.0
        base_h, base_w = img_np.shape[0], img_np.shape[1]
        target_width = int(base_w * scale_factor)
        target_height = int(base_h * scale_factor)
        
        # 放大图像
        scaled_img = cv2.resize(img_np, (target_width, target_height), interpolation=cv2.INTER_CUBIC)
        scaled_gray = cv2.resize(gray, (target_width, target_height), interpolation=cv2.INTER_CUBIC)
        
        print(f"图像放大: {base_w}x{base_h} -> {target_width}x{target_height}, 缩放比例: {scale_factor:.2f}")
        
        # 动态计算棋子半径范围
        # 假设：标准棋盘通常占满搜索区域宽度（TT稍微收缩过，JJ占大部分）
        # 标准棋盘宽度大约是9个格子的宽度，加上两边边距，大约相当于10-11个棋子直径
        # 估算：一个棋子直径约占 搜索区域宽度 的 1/10 ~ 1/12
        # 我们设定一个较宽的估算范围：
        estimated_diameter = target_width / 10.0
        estimated_radius = estimated_diameter / 2.0
        
        # 设定动态阈值 (基于估算半径的 60% ~ 140%)
        minRadius = int(estimated_radius * 0.6)
        maxRadius = int(estimated_radius * 1.4)
        
        # 确保最小半径至少为8（避免噪点）
        minRadius = max(8, minRadius)
        
        print(f"动态半径计算: 估算半径r={estimated_radius:.1f}px, 搜索范围=[{minRadius}, {maxRadius}]")
        
        # 统一的预处理参数
        # 无论平台，先尝试高斯模糊减少噪点
        blurred = cv2.GaussianBlur(scaled_gray, (5, 5), 0)
        
        if platform == "JJ":
             # JJ平台特定优化
             kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (3, 3))
             processed = cv2.morphologyEx(blurred, cv2.MORPH_CLOSE, kernel)
             param1 = 70
             param2 = 30
             minDist = int(estimated_diameter * 0.8) # 两个棋子圆心最小距离略小于直径
        else:
            # TT平台或其他
             processed = blurred
             param1 = 50
             param2 = 25
             minDist = int(estimated_diameter * 0.8)

        # 5. 霍夫圆检测
        circles = cv2.HoughCircles(processed, cv2.HOUGH_GRADIENT, 1, minDist,
                                  param1=param1, param2=param2,
                                  minRadius=minRadius, maxRadius=maxRadius)
        
        if circles is None:
            # 如果第一次检测失败，尝试放宽范围重试 (0.5 ~ 1.6)
            print("首次检测未发现圆形，尝试放宽范围重试...")
            minRadius_retry = int(estimated_radius * 0.5)
            maxRadius_retry = int(estimated_radius * 1.6)
            circles = cv2.HoughCircles(processed, cv2.HOUGH_GRADIENT, 1, minDist,
                                      param1=param1, param2=int(param2 * 0.8), # 稍微降低阈值
                                      minRadius=minRadius_retry, maxRadius=maxRadius_retry)

        if circles is None:
            print("在游戏窗口内未检测到任何圆形 (重试后)")
            self.logger.warning("霍夫圆检测未发现任何圆形")
            detected_circles_path = app_cache_path("detected_circles.jpg")
            cv2.imwrite(detected_circles_path, img_np)
            print(f"已保存检测结果图片: {detected_circles_path}")
            raise PieceError("未检测到象棋棋子")
            
        circles = np.round(circles[0, :]).astype("int")
        print(f"游戏窗口内霍夫圆检测到 {len(circles)} 个圆形")
        self.logger.info(f"霍夫圆检测结果: 检测到{len(circles)}个圆形")
        
        # 6. 计算Retina缩放因子 (物理像素 / 逻辑像素)
        # search_region['width'] 是逻辑点(Points)，img_np.shape[1] 是物理像素(Pixels)
        retina_scale = img_np.shape[1] / search_region['width']
        print(f"Retina缩放检测: 逻辑宽度={search_region['width']}, 物理像素={img_np.shape[1]}, 缩放因子={retina_scale:.2f}")

        # 7. 将检测到的圆坐标转换回原始图像尺寸 (Physical Pixels)
        # 注意：这里我们得到的 circles 是在 2x 放大后的图像上的
        original_circles = []
        for x, y, r in circles:
            orig_x = int(x / scale_factor)
            orig_y = int(y / scale_factor)
            orig_r = int(r / scale_factor)
            original_circles.append((orig_x, orig_y, orig_r))
        
        # 8. 处理圆检测（使用原始尺寸的坐标 - Physical Pixels）
        piece_centers = self._process_circles(original_circles, img_np)
        
        # 9. 将相对坐标(Pixels)转换为绝对坐标(Points)
        # 必须除以 retina_scale 才能变回逻辑点
        absolute_piece_centers = []
        for x, y, r, piece_type in piece_centers:
            # 先转回逻辑点偏移量
            offset_x_points = x / retina_scale
            offset_y_points = y / retina_scale
            r_points = r / retina_scale
            
            # 再加上窗口得逻辑点原点
            abs_x = offset_x_points + search_region['left']
            abs_y = offset_y_points + search_region['top']
            
            absolute_piece_centers.append((abs_x, abs_y, r_points, piece_type))

        
        # 9. 筛选关键点位置的棋子组合(卒, 将, 卒)/(兵, 帅, 兵)
        filtered_pieces = self._filter_keypoint_pieces(absolute_piece_centers)
        
        # 10. 检测是否为缩小棋盘（JJ的游戏结算界面）
        if filtered_pieces and platform == "JJ":
            self._eliminate_mini_board(absolute_piece_centers, search_region)
        
        # 10. 保存可视化结果（在开发环境和打包环境都保存）
        # 在全屏图像上绘制检测结果
        with mss.mss() as sct:
            full_screenshot = sct.grab(sct.monitors[1])
            full_img = np.frombuffer(full_screenshot.bgra, np.uint8).reshape(full_screenshot.height, full_screenshot.width, 4)
            full_img = full_img[:, :, :3].copy()
        
        # 绘制搜索区域
        cv2.rectangle(full_img, 
                    (search_region['left'], search_region['top']), 
                    (search_region['left'] + search_region['width'], search_region['top'] + search_region['height']), 
                    (0, 255, 0), 2)
        
        # 绘制检测到的所有棋子组合
        for combination in filtered_pieces:
            # 绘制将/帅
            king_x, king_y, king_r, king_type = combination['king']
            # 将逻辑坐标(Float)转回物理像素(Int)用于绘图
            draw_x = int(king_x * retina_scale)
            draw_y = int(king_y * retina_scale)
            draw_r = int(king_r * retina_scale)
            
            cv2.circle(full_img, (draw_x, draw_y), draw_r, (0, 255, 0), 2)
            cv2.circle(full_img, (draw_x, draw_y), 2, (0, 0, 255), 3)
            
            # 绘制兵/卒（如果存在）
            if combination['pawns'] and len(combination['pawns']) >= 2:
                # 绘制左兵/卒
                left_x, left_y, left_r, left_type = combination['pawns'][0]
                lx, ly, lr = int(left_x*retina_scale), int(left_y*retina_scale), int(left_r*retina_scale)
                cv2.circle(full_img, (lx, ly), lr, (0, 255, 255), 2)
                cv2.circle(full_img, (lx, ly), 2, (255, 255, 0), 3)
                
                # 绘制右兵/卒
                right_x, right_y, right_r, right_type = combination['pawns'][1]
                rx, ry, rr = int(right_x*retina_scale), int(right_y*retina_scale), int(right_r*retina_scale)
                cv2.circle(full_img, (rx, ry), rr, (0, 255, 255), 2)
                cv2.circle(full_img, (rx, ry), 2, (255, 255, 0), 3)
                
            # 绘制车（如果存在）
            if combination['rooks'] and len(combination['rooks']) >= 2:
                # 绘制左车
                left_x, left_y, left_r, left_type = combination['rooks'][0]
                lx, ly, lr = int(left_x*retina_scale), int(left_y*retina_scale), int(left_r*retina_scale)
                cv2.circle(full_img, (lx, ly), lr, (255, 0, 255), 2)
                cv2.circle(full_img, (lx, ly), 2, (255, 0, 255), 3)
                
                # 绘制右车
                right_x, right_y, right_r, right_type = combination['rooks'][1]
                rx, ry, rr = int(right_x*retina_scale), int(right_y*retina_scale), int(right_r*retina_scale)
                cv2.circle(full_img, (rx, ry), rr, (255, 0, 255), 2)
                cv2.circle(full_img, (rx, ry), 2, (255, 0, 255), 3)
        
        detected_circles_path = app_cache_path("detected_circles.jpg")
        cv2.imwrite(detected_circles_path, full_img)
        print(f"已保存区域检测结果图片: {detected_circles_path}")
        
        return filtered_pieces
    
    def _filter_keypoint_pieces(self, piece_centers):
        """
        筛选出位置关系正确的将/帅和兵卒组合
        
        Args:
            piece_centers: List[Tuple[int, int, int, str]] 检测到的所有棋子 (x, y, r, piece_type)
        
        Returns:
            List[Dict]: 筛选后的棋子组合列表，每个组合为:
                {
                    'king': (x, y, r, 'k' or 'K'),
                    'rooks': [(左车), (右车)],
                    'pawns': [(左兵/卒), (右兵/卒)]
                }
        """
        # 分类棋子
        kings_black = []   # 黑将 k
        kings_red = []     # 红帅 K
        black_pawns = []   # 黑卒 p
        red_pawns = []     # 红兵 P
        black_rooks = []   # 黑车 r
        red_rooks = []     # 红车 R
        
        for x, y, r, piece_type in piece_centers:
            if piece_type == 'k':
                kings_black.append((x, y, r, piece_type))
            elif piece_type == 'K':
                kings_red.append((x, y, r, piece_type))
            elif piece_type == 'p':
                black_pawns.append((x, y, r, piece_type))
            elif piece_type == 'P':
                red_pawns.append((x, y, r, piece_type))
            elif piece_type == 'r':
                black_rooks.append((x, y, r, piece_type))
            elif piece_type == 'R':
                red_rooks.append((x, y, r, piece_type))
            
        print(f"检测到的棋子统计:")
        print(f"  黑将: {len(kings_black)} 个, 红帅: {len(kings_red)} 个")
        print(f"  黑卒: {len(black_pawns)} 个, 红兵: {len(red_pawns)} 个")
        print(f"  黑车: {len(black_rooks)} 个, 红车: {len(red_rooks)} 个")
        
        # 记录到日志
        self.logger.info(f"棋子检测统计: 黑将={len(kings_black)}, 红帅={len(kings_red)}, 黑卒={len(black_pawns)}, 红兵={len(red_pawns)}, 黑车={len(black_rooks)}, 红车={len(red_rooks)}")
        
        # 1.将帅组合
        king_ok = len(kings_black) == 1 and len(kings_red) == 1
        if not king_ok:
            error_msg = f"将帅数量错误"
            raise PieceError(error_msg)
        king_x_diff = abs(kings_black[0][0] - kings_red[0][0])
        king_y_diff = abs(kings_black[0][1] - kings_red[0][1])
        mean_diameter = kings_black[0][2] + kings_red[0][2]
        if king_x_diff > 3 * mean_diameter or king_y_diff < 5 * mean_diameter:
            error_msg = f"将帅位置错误"
            raise PieceError(error_msg)


        black_king = kings_black[0]
        red_king = kings_red[0]
        
        filtered_combinations = []
        
        # 2.黑方组合
        black_combination = self._filter_combination(
            king=black_king,
            pawns=black_pawns,
            rooks=black_rooks
        )
        if black_combination:
            filtered_combinations.append(black_combination)
            self.logger.info(f"黑方组合筛选成功: 将={black_combination['king'][3]}, 兵/卒={len(black_combination.get('pawns', []))}, 车={len(black_combination.get('rooks', []))}")
        else:
            print("黑方组合筛选失败")
            self.logger.warning("黑方组合筛选失败")
        
        # 3.红方组合
        red_combination = self._filter_combination(
            king=red_king,
            pawns=red_pawns,
            rooks=red_rooks
        )
        if red_combination:
            filtered_combinations.append(red_combination)
            self.logger.info(f"红方组合筛选成功: 将={red_combination['king'][3]}, 兵/卒={len(red_combination.get('pawns', []))}, 车={len(red_combination.get('rooks', []))}")
        else:
            print("红方组合筛选失败")
            self.logger.warning("红方组合筛选失败")
        
        return filtered_combinations
    
    def _eliminate_mini_board(self, piece_centers, search_region):
        """
        排除缩小的棋盘（游戏结算界面）
        """
        if not piece_centers:
            return
            
        # 找出x坐标最小的棋子
        leftmost_piece = min(piece_centers, key=lambda piece: piece[0])
        leftmost_x, leftmost_y, leftmost_r, leftmost_type = leftmost_piece
        
        # 计算该棋子与搜索区域左边界的距离
        distance_to_left = leftmost_x - search_region['left']
        
        # 判断：如果距离超过3倍棋子半径，说明是缩小棋盘
        if distance_to_left > 3 * leftmost_r:
            error_msg = f"检测到缩小棋盘（游戏结算界面），最左棋子距离边界: {distance_to_left:.1f}px，棋子半径: {leftmost_r:.1f}px"
            print(error_msg)
            raise PieceError("检测到游戏结算界面，等待开始对局")
    
    def _filter_combination(self, king, pawns, rooks):
        """
        筛选王与可用兵/卒、车组合（中局放宽对称性要求）
        """
        king_x, king_y, king_r, king_type = king

        radii = [king_r]
        if pawns:
            radii.extend([p[2] for p in pawns])
        if rooks:
            radii.extend([r[2] for r in rooks])
        mean_r = sum(radii) / max(1, len(radii))
        self.piece_mean_r = mean_r

        selected_pawns = []
        selected_rooks = []

        if pawns and len(pawns) >= 2:
            sorted_pawns = sorted(pawns, key=lambda p: p[0])
            left_pawn = sorted_pawns[0]
            right_pawn = sorted_pawns[-1]
            if left_pawn != right_pawn and abs(left_pawn[1] - right_pawn[1]) <= 3 * mean_r:
                selected_pawns = [left_pawn, right_pawn]

        if rooks and len(rooks) >= 2:
            sorted_rooks = sorted(rooks, key=lambda r: r[0])
            left_rook = sorted_rooks[0]
            right_rook = sorted_rooks[-1]
            if abs(left_rook[1] - king_y) <= 3 * mean_r or abs(right_rook[1] - king_y) <= 3 * mean_r:
                selected_rooks = [left_rook, right_rook]
        elif rooks:
            selected_rooks = [rooks[0]]

        return {
            'king': king,
            'rooks': selected_rooks,
            'pawns': selected_pawns
        }

    def _locate_board_from_combs(self):
        """
        根据兵卒组合计算棋盘坐标和尺寸
        Returns:
            (x_board, y_board, board_width, board_height) or None
        """
        combinations = self._find_pieces_in_window()

        # 分离黑将组合和红帅组合
        black_combination = None  
        red_combination = None    
        for combination in combinations:
            if combination['king'][3] == 'k':
                black_combination = combination
            elif combination['king'][3] == 'K':
                red_combination = combination
    
        if not black_combination or not red_combination:
            error_msg = "缺少定位棋子组合"
            self.logger.error(f"棋盘定位失败: {error_msg}")
            raise CombsError(error_msg)
    
        # 提取棋子信息
        black_king = black_combination.get('king', [])
        red_king = red_combination.get('king', [])
        black_pawns = black_combination.get('pawns', [])
        red_pawns = red_combination.get('pawns', [])
        black_rooks = black_combination.get('rooks', [])
        red_rooks = red_combination.get('rooks', [])

        # 1. 计算平均半径r（优先使用_filter_combination计算的通用半径）
        if hasattr(self, 'piece_mean_r'):
            mean_r = self.piece_mean_r
        else:
            # 回退：计算所有可用棋子的平均半径
            all_radii = [black_king[2], red_king[2]]
            if black_pawns:
                all_radii.extend([p[2] for p in black_pawns])
            if red_pawns:
                all_radii.extend([p[2] for p in red_pawns])
            if black_rooks:
                all_radii.extend([r[2] for r in black_rooks])
            if red_rooks:
                all_radii.extend([r[2] for r in red_rooks])
            mean_r = sum(all_radii) / max(1, len(all_radii))

        # 2. 将帅位于各自底线九宫中路（第4列）；中局车可能已移动，
        #    不能用车的纵坐标参与底线平均，直接以将帅坐标为准
        black_ky = black_king[1]
        red_ky = red_king[1]
        king_vertical_distance = abs(black_ky - red_ky)
        cell = king_vertical_distance / 9.0 if king_vertical_distance > 0 else mean_r * 2

        # 棋盘几何：9 路纵线、10 路横线，格子按正方形估算。
        # 将帅居中于第4列/各自底线，外框到边线再留半格余量。
        king_cx = (black_king[0] + red_king[0]) / 2.0
        board_x = round(king_cx - 4.5 * cell, 1)
        board_y = round(min(black_ky, red_ky) - cell / 2, 1)
        board_width = round(9 * cell, 1)
        board_height = round(10 * cell, 1)

        # 兵/车水平跨度仅作头像位置参考，不再用于推算棋盘外边界
        spans = []
        if black_pawns and len(black_pawns) >= 2:
            spans.append(abs(black_pawns[1][0] - black_pawns[0][0]))
        if red_pawns and len(red_pawns) >= 2:
            spans.append(abs(red_pawns[1][0] - red_pawns[0][0]))
        if black_rooks and len(black_rooks) >= 2:
            spans.append(abs(black_rooks[1][0] - black_rooks[0][0]))
        if red_rooks and len(red_rooks) >= 2:
            spans.append(abs(red_rooks[1][0] - red_rooks[0][0]))
        avg_span = sum(spans) / max(1, len(spans))

        # 保存参考距离，供后续计算头像位置使用
        self.base_height = king_vertical_distance
        self.base_width = board_width if not spans else avg_span
        self.base_radius = mean_r
        print(f"已保存参考距离 - 将帅垂直距离: {king_vertical_distance:.1f}, 平均跨度: {self.base_width:.1f}")

        # 输出调试信息
        print(f"棋盘定位计算结果:")
        print(f"  平均半径: {mean_r:.1f}")
        print(f"  黑将位置: ({black_king[0]}, {black_king[1]})")
        print(f"  红帅位置: ({red_king[0]}, {red_king[1]})")
        print(f"  单格尺寸: {cell:.1f}")
        print(f"  将帅垂直距离: {king_vertical_distance:.1f}")
        print(f"  平均跨度: {avg_span if spans else 8 * mean_r:.1f}")
        print(f"  棋盘坐标: ({board_x:.1f}, {board_y:.1f})")
        print(f"  棋盘尺寸: {board_width:.1f} x {board_height:.1f}")

        # 添加可视化：在detected_circles.jpg上画出棋盘矩形和网格线
        try:
            # 读取现有的detected_circles.jpg图片
            detected_circles_path = app_cache_path("detected_circles.jpg")
            detected_img = cv2.imread(detected_circles_path)
            if detected_img is not None:
                # 绘制棋盘矩形
                board_left = int(board_x)
                board_top = int(board_y)
                board_right = int(board_x + board_width)
                board_bottom = int(board_y + board_height)
                
                # 用红色矩形框画出棋盘区域
                cv2.rectangle(detected_img, 
                             (board_left, board_top), 
                             (board_right, board_bottom), 
                             (0, 0, 255), 1)
                # 保存更新后的图片
                cv2.imwrite(detected_circles_path, detected_img)
                print(f"已更新检测结果图片（添加棋盘矩形）: {detected_circles_path}")
        except Exception as e:
            print(f"可视化过程中出错: {e}")

        return (board_x, board_y, board_width, board_height)

    def _process_circles(self, circles, img_np):
        """处理圆检测（单线程版本，避免模型访问冲突）"""
        piece_centers = []
        
        # 单线程处理，避免PyTorch模型在多线程环境中的访问冲突
        for x, y, r in circles:
            if self.stop_event.is_set():
                break
                
            # 截取圆形区域
            x1, y1, x2, y2 = x - r, y - r, x + r, y + r
            x1 = max(0, x1)
            y1 = max(0, y1)
            x2 = min(img_np.shape[1] - 1, x2)
            y2 = min(img_np.shape[0] - 1, y2)
            piece_img = img_np[y1:y2+1, x1:x2+1]
            
            # 识别棋子类型
            result = self.recognizer.recognize_piece_type(piece_img)
            if result is None:
                # 识别失败，跳过这个圆
                self.logger.debug(f"棋子识别失败: 位置({x}, {y}), 半径{r}")
                continue
            
            piece_type, confidence = result
            self.logger.debug(f"棋子识别: 位置({x}, {y}), 类型={piece_type}, 置信度={confidence:.3f}")
            
            # 先画所有检测到的圆（用蓝色）
            cv2.circle(img_np, (x, y), r, (255, 0, 0), 2)  # 蓝色圆圈
            cv2.circle(img_np, (x, y), 2, (255, 0, 0), 3)  # 蓝色圆心
            
            # 如果是将帅或兵卒且置信度高，添加到结果中
            if piece_type in ('k', 'K', 'p', 'P', 'r', 'R') and confidence > 0.9:
                piece_centers.append((x, y, r, piece_type))
                # 将帅用绿色重新标记，兵卒用黄色标记
                if piece_type in ('k', 'K'):
                    cv2.circle(img_np, (x, y), r, (0, 255, 0), 1)  # 绿色圆圈
                    cv2.circle(img_np, (x, y), 2, (0, 0, 255), 3)  # 红色圆心
                elif piece_type in ('p', 'P'):
                    cv2.circle(img_np, (x, y), r, (0, 255, 255), 1)  # 黄色圆圈（兵卒）
                    cv2.circle(img_np, (x, y), 2, (255, 255, 0), 3)  # 青色圆心
                else:  # 车R/r
                    cv2.circle(img_np, (x, y), r, (255, 0, 255), 1)  # 品红色圆圈（车）
                    cv2.circle(img_np, (x, y), 2, (255, 0, 255), 3)  # 品红色圆心
        
        return piece_centers

    def update_board_and_avatars_regions(self, coords=None):   
        """
        根据棋盘左上角坐标，自动计算棋盘区域和上下头像区域。
        
        Args:
            coords: 可选的手动坐标 (x, y, width, height)，如果提供则使用手动坐标，否则自动检测
        Returns:
            dict: 包含 board, avatar_upper, avatar_lower
        """
        if coords is not None:
            # 手动定位模式：使用提供的坐标
            x, y, width, height = coords
            print(f"使用手动坐标: ({x}, {y}, {width}, {height})")
        else:
            # 自动定位模式：检测棋盘位置
            # JJ 已有可信标定（窗口尺寸一致）时直接复用，跳过慢速霍夫圆检测
            locked = None
            info_w = None
            if self.context.platform == 'JJ':
                try:
                    info_w = (self.find_game_window(self.context.platform) or {}).get('region')
                except Exception:
                    info_w = None
                if info_w:
                    locked = _calibrated_region_for(info_w)
            if locked is not None:
                x, y, width, height = locked['left'], locked['top'], locked['width'], locked['height']
                print(f"复用已锁存的棋盘标定: ({x}, {y}, {width}, {height})")
            else:
                board_pos = self._locate_board_from_combs()
                x, y, width, height = board_pos
                print(f"自动检测到棋盘坐标: ({x}, {y}, {width}, {height})")
                if self.context.platform == 'JJ' and info_w:
                    # 残局/结算屏棋子稀少时，基于兵卒/将帅组合的自动定位会漂移（实局出现过
                    # 728x854）；几何不合理的结果一律拒绝，可信结果需两次一致才锁存。
                    cand = {'left': int(round(x)), 'top': int(round(y)),
                            'width': int(round(width)), 'height': int(round(height))}
                    if not _region_plausible(cand, info_w):
                        raise LocationError(f"自动定位结果几何不合理: {cand}")
                    _note_grid_detection(info_w, cand)
        
        # 棋盘区域（坐标统一转 int，供 mss 截图与配置保存）
        board_region = {
            'left': int(round(x)),
            'top': int(round(y)),
            'width': int(round(width)),
            'height': int(round(height)),
        }
        print(f"棋盘区域: left={x}, top={y}, width={width}, height={height}")

        # 截取棋盘区域的图片
        with mss.mss() as sct:
            # 棋盘
            board_screenshot = sct.grab(_int_region(board_region))
            board_img = np.frombuffer(board_screenshot.bgra, np.uint8).reshape(board_screenshot.height, board_screenshot.width, 4)
            board_img = board_img[:, :, :3]
            cv2.imwrite(app_cache_path('board/board.png'), board_img)
            
            # 将棋盘图片按宽度800缩放
            target_width = 800
            scale_factor = target_width / width
            target_height = int(height * scale_factor)
            scaled_board_img = cv2.resize(board_img, (target_width, target_height))
            
            # 在缩放后的棋盘图片上绘制网格线
            self._draw_grid_on_board_image(scaled_board_img)
            # 保存带网格线的缩放棋盘图片
            cv2.imwrite(app_cache_path('board/board_with_grid.png'), scaled_board_img)

        # 平台判断
        platform_type = self.context.platform

        # 检测头像区域
        avatar_regions = {}
        avatar_rects = {}
        
        # 如果参考基准还未初始化
        has_reference = hasattr(self, 'base_width') and hasattr(self, 'base_height')
        if not has_reference:
            # 获取窗口尺寸作为
            ref_w, ref_h = None, None
            if getattr(self, 'window_size', None):
                ref_w, ref_h = self.window_size
            else:
                info = self.find_game_window(self.context.platform)
                if info and 'region' in info:
                    ref_w, ref_h = info['region']['width'], info['region']['height']
                    self.window_size = (ref_w, ref_h)
            if not ref_w or not ref_h:
                raise LocationError("棋盘定位失败: 无法获取窗口尺寸")
            # 使用窗口尺寸作为参考
            if platform_type == "JJ":
                ref_width, ref_height = 0.86 * ref_w, 0.497 * ref_h
            elif platform_type == "TT":
                ref_width, ref_height = 0.398 * ref_w, 0.739 * ref_h
        else:
            # 使用棋盘检测的参考距离
            ref_width, ref_height = self.base_width, self.base_height
        
        # 根据平台设置头像位置计算逻辑（统一使用 ref_width, ref_height）
        # 防止除零错误
        if ref_width <= 0 or ref_height <= 0:
            raise LocationError(f"无效的参考尺寸: ref_width={ref_width}, ref_height={ref_height}")
            
        if platform_type == "JJ":
            # JJ平台：基于参考尺寸计算头像位置
            square_size = int(max(1, ref_width // 4))  # 防止除零，坐标取整
            upper_x = round(x, 1)
            upper_y = round(y - (0.36 * ref_height), 1)
            lower_x = round(x + (0.90 * ref_width), 1)
            lower_y = round(y + (1.25 * ref_height), 1)
               
        elif platform_type == "TT":  # TT平台
            # TT平台：基于参考尺寸计算头像位置
            square_size = int(max(1, ref_width // 5))  # 防止除零，坐标取整
            upper_x = round(x - (0.30 * ref_width), 1)
            upper_y = round(y + (0.03 * ref_width), 1)
            lower_x = round(x + (1.22 * ref_width), 1)
            lower_y = round(y + (0.88 * ref_width), 1)
            print(f"TT平台 - 使用参考距离计算头像位置:")
            print(f"  参考距离: base_width={ref_width:.1f}, base_height={ref_height:.1f}")
            print(f"  头像尺寸: {square_size}")
                
        
        # 计算头像区域
        avatar_regions['upper'] = {
            'left': int(round(upper_x)),
            'top': int(round(upper_y)),
            'width': square_size,
            'height': square_size
        }
        print(f"上头像区域: left={upper_x}, top={upper_y}, width={square_size}, height={square_size}")

        avatar_regions['lower'] = {
            'left': int(round(lower_x)),
            'top': int(round(lower_y)),
            'width': square_size,
            'height': square_size
        }
        print(f"下头像区域: left={lower_x}, top={lower_y}, width={square_size}, height={square_size}")
        
        avatar_rects['upper'] = avatar_regions['upper']
        avatar_rects['lower'] = avatar_regions['lower']

        # 统一保存同心矩形区域图片
        with mss.mss() as sct:
            for pos in ["upper", "lower"]:
                rect = avatar_rects.get(pos)
                if rect:
                    rect_img = sct.grab(_int_region(rect))
                    rect_img_np = np.frombuffer(rect_img.bgra, np.uint8).reshape(rect_img.height, rect_img.width, 4)
                    rect_img_np = rect_img_np[:, :, :3]
                    cv2.imwrite(app_cache_path(f'board/avatar_{pos}_rect.png'), rect_img_np)

            # 统一更新当前平台的区域配置（绝对坐标）
            platform = self.context.get_platform(self.context.platform)
            platform.regions = {
                "board": board_region,
                "avatar_upper": avatar_regions.get("upper"),
                "avatar_lower": avatar_regions.get("lower")
            }
            self._record_window_relative_bounds(board_region)
            self.context.save_config()
            return board_region

    def _record_window_relative_bounds(self, board_region):
        """记录棋盘区域相对当前游戏窗口的比例，供后续窗口移动/缩放时动态换算"""
        info = self.find_game_window(self.context.platform)
        if not info or not board_region:
            return
        w = info['region']
        if w['width'] <= 0 or w['height'] <= 0:
            return
        fx = (board_region['left'] - w['left']) / w['width']
        fy = (board_region['top'] - w['top']) / w['height']
        fw = board_region['width'] / w['width']
        fh = board_region['height'] / w['height']
        # reject stale absolute regions reused after the window moved:
        # valid fractions must place the board inside the current window
        if not (-0.02 <= fx <= 0.5 and -0.02 <= fy <= 0.6):
            return
        if not (0.3 <= fw <= 1.05 and 0.3 <= fh <= 1.05):
            return
        if fx + fw > 1.05 or fy + fh > 1.05:
            return
        self.base_window_bounds = dict(w)
        self.board_fractions = {'fx': fx, 'fy': fy, 'fw': fw, 'fh': fh}

    def resolve_current_board_region(self):
        """按实时游戏窗口边界换算当前棋盘区域；窗口移动/缩放后自动跟随。

        - 有上次定位的相对比例：按比例映射到当前窗口；
        - 无基准（首次/手动前）：回退到 JJ 窗口内的经验比例区域。
        """
        win = self.find_game_window(self.context.platform)
        if not win:
            return None
        w = win['region']

        # 皮肤/窗口尺寸变化会使历史比例失效：优先用实时格线检测自标定。
        if self.context.platform == 'JJ':
            # 已有锁存标定且窗口尺寸未变：直接沿用（只随窗口位移平移），不再重跑格线检测
            locked = _calibrated_region_for(w)
            if locked is not None:
                return locked
            detected = self._detect_jj_grid(w)
            if detected:
                # 新鲜检测结果会在 _detect_jj_grid 内登记，连续两次一致后自动锁存
                return detected

        if self.board_fractions and self.base_window_bounds:
            f = self.board_fractions
            reg = {
                'left': int(round(w['left'] + f['fx'] * w['width'])),
                'top': int(round(w['top'] + f['fy'] * w['height'])),
                'width': int(round(f['fw'] * w['width'])),
                'height': int(round(f['fh'] * w['height'])),
            }
            # self-heal: poisoned fractions (stale fallback) map outside the
            # live window; drop them and use the empirical window ratios
            if (reg['left'] >= w['left'] - 0.05 * w['width']
                    and reg['top'] >= w['top'] - 0.05 * w['height']
                    and reg['left'] + reg['width'] <= w['left'] + 1.05 * w['width']
                    and reg['top'] + reg['height'] <= w['top'] + 1.05 * w['height']):
                return reg
            self.board_fractions = None
            self.base_window_bounds = None

        if self.context.platform == 'JJ':
            # 经验比例（格线检测失败时的兜底）：棋盘约占窗口宽 92.7%、高 55.3%，左留 3.0%、上留 24.4%。
            # 左边距必须小于最左列棋子半径占比，否则第 0 列圆盘被区域边界裁掉半个，
            # 填充也补不回真实像素，导致最左兵/卒/车长期漏识别。
            return {
                'left': int(round(w['left'] + 0.030 * w['width'])),
                'top': int(round(w['top'] + 0.244 * w['height'])),
                'width': int(round(0.927 * w['width'])),
                'height': int(round(0.553 * w['height'])),
            }

    def _detect_jj_grid(self, w):
        """Auto-calibrate the 9x10 grid from the live window image.

        Skins place the board at different offsets/scales inside the window, so
        fixed empirical fractions miss edge columns/rows after a skin change.
        Grid lines are dark strokes on a lighter board: their column/row
        projections form two evenly spaced peak trains; recover spacing+phase
        by exhaustive score search, then derive region and canvas coordinates.
        """
        now = time.time()
        cache = getattr(self, '_grid_cache', None)
        if cache and now - cache['t'] < 3.0 and cache['w'] == (w['left'], w['top'], w['width'], w['height']):
            return cache['reg']
        cached_long = cache if (cache and cache['w'] == (w['left'], w['top'], w['width'], w['height'])
                                and now - cache['t'] < 30.0) else None
        try:
            with mss.mss() as sct:
                shot = sct.grab({'left': w['left'], 'top': w['top'], 'width': w['width'], 'height': w['height']})
            img = np.asarray(shot)[:, :, :3]
        except Exception:
            return None
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
        bg = cv2.blur(gray, (51, 51))
        dark = (gray < bg - 10).astype(np.int32)
        colprof = dark.sum(axis=0)
        rowprof = dark.sum(axis=1)
        H, W = gray.shape

        def fit(prof, n, lo, hi):
            best = None
            for s in range(int(lo), int(hi)):
                span = (n - 1) * s
                if span >= len(prof):
                    continue
                L = len(prof) - span
                acc = np.zeros(L, dtype=np.int64)
                for k in range(n):
                    acc += prof[k * s:k * s + L]
                p = int(np.argmax(acc))
                score = int(acc[p])
                if best is None or score > best[0]:
                    best = (score, s, p)
            if not best:
                return None
            score, s, p = best
            centers = [p + k * s for k in range(n)]
            peak = max(prof) if len(prof) else 0
            good = sum(1 for c in centers if prof[c] > 0.30 * peak)
            if good < n - 2 or score < 0.25 * peak * n:
                return None
            return centers, s

        def groups_of(prof, thr):
            out = []
            i = 0
            n = len(prof)
            while i < n:
                if prof[i] > thr:
                    j = i
                    while j + 1 < n and prof[j + 1] > thr:
                        j += 1
                    out.append((i + j) / 2.0)
                    i = j + 1
                else:
                    i += 1
            return out

        def interior(centers, n):
            # 外框线比网格多 1~2 条且位于两端：11/12 条时去掉首尾取中间 n 条。
            if len(centers) < n:
                return None
            start = 1 if len(centers) in (n + 1, n + 2) else 0
            sel = centers[start:start + n]
            if len(sel) < n:
                return None
            diffs = [sel[k + 1] - sel[k] for k in range(n - 1)]
            med = sorted(diffs)[len(diffs) // 2]
            if med <= 0 or max(abs(d - med) for d in diffs) > 0.18 * med:
                return None
            return sel, med

        rowclean = rowprof.copy()
        thr0 = 0.30 * int(rowprof.max())
        i = 0
        while i < H:
            if rowprof[i] > thr0:
                j = i
                while j + 1 < H and rowprof[j + 1] > thr0:
                    j += 1
                if j - i + 1 > 8:
                    rowclean[i:j + 1] = 0
                i = j + 1
            else:
                i += 1
        cx = interior(groups_of(colprof, 0.30 * int(colprof.max())), 9)
        # 圆盘行中心（奶油色像素行投影峰）是天然真值锚点：任何皮肤/任何局面只要有子
        # 就能用来仲裁多种行定标候选，避免外框延长线/浅横线把行坐标带偏。
        bch, gch, rch = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
        cream = (rch > 200) & (gch > 185) & (bch > 140) & (rch - bch > 40) & (gch - bch > 25)
        rp = cream.sum(axis=1)
        disc_rows = []
        i = 0
        while i < H:
            if rp[i] > 80:
                j = i
                while j + 1 < H and (rp[j + 1] > 80 or (j + 25 < H and rp[j + 1:j + 25].max() > 80)):
                    j += 1
                seg = rp[i:j + 1]
                disc_rows.append(float(np.average(np.arange(i, j + 1), weights=seg)))
                i = j + 1
            else:
                i += 1
        # 圆盘连通域质心是棋子中心的真值锚点：列投影/外框直线在装饰皮肤上会把
        # 最左列整体右偏十余像素（左列棋子被裁成幻影/错一列），且逐帧抖动。
        # 用连通域质心直接拟合 9 列，得到稳定且贴合的列中心。
        _kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
        _cream_c = cv2.morphologyEx(cream.astype(np.uint8), cv2.MORPH_CLOSE, _kernel)
        _nlab, _labels, _stats, _cents = cv2.connectedComponentsWithStats(_cream_c, 8)
        disc_xs = []
        disc_ys = []
        # 只保留棋子大小的近方形圆盘：UI 徽标/坐标数字/顶部横条的尺寸与棋子
        # 明显不同，混入后会让等间距拟合锁到半间距伪解（列距读成一半）。
        _lo = 0.055 * W
        _hi = 0.12 * W
        for _k in range(1, _nlab):
            _area = int(_stats[_k, cv2.CC_STAT_AREA])
            _bw = int(_stats[_k, cv2.CC_STAT_WIDTH])
            _bh = int(_stats[_k, cv2.CC_STAT_HEIGHT])
            if _area < 600 or _bw < _lo or _bh < _lo or _bw > _hi or _bh > _hi:
                continue
            if abs(_bw - _bh) > 0.6 * _bw:
                continue
            disc_xs.append(float(_cents[_k][0]))
            disc_ys.append(float(_cents[_k][1]))
        col_disc = None
        if len(disc_xs) >= 6:
            col_disc = self._fit_hough_positions(disc_xs, 9, W * 0.07, W * 0.14, tol=11)
        # 圆盘行中心同理：用棋子圆盘 y 质心拟合 10 行。开局只有 6 行有子，
        # 故放宽到匹配 6 行即可；配合经验带校验拒绝伪间距。
        row_disc = None
        if len(disc_ys) >= 6:
            row_disc = self._fit_hough_positions(disc_ys, 10, H * 0.03, H * 0.09, tol=11, min_score=6)
        if os.environ.get('DEBUG_GRID') and col_disc:
            print(f"[DEBUG_GRID] disc_cols={[round(v,1) for v in disc_xs]} col_disc={[round(v,1) for v in col_disc[0]]} sx={col_disc[1]:.1f}")
        if os.environ.get('DEBUG_GRID') and row_disc:
            print(f"[DEBUG_GRID] disc_rows_fit={[round(v,1) for v in disc_ys]} row_disc={[round(v,1) for v in row_disc[0]]} sy={row_disc[1]:.1f}")

        cands = []
        gi = interior(groups_of(rowclean, 0.30 * int(rowclean.max())), 10)
        if gi:
            cands.append(gi)
        tops, bottoms = [], []
        colcenters = cx[0] if cx else groups_of(colprof, 0.30 * int(colprof.max()))
        for cc in colcenters[2:7]:
            x = int(round(cc))
            if x < 16 or x > W - 16:
                continue
            thin = dark[:, x - 1:x + 2].all(axis=1)
            wide_l = dark[:, x - 14:x - 9].any(axis=1)
            wide_r = dark[:, x + 9:x + 14].any(axis=1)
            strip = thin & ~wide_l & ~wide_r
            ys_idx = np.nonzero(strip[int(0.15 * H):])[0] + int(0.15 * H)
            if len(ys_idx) < 20:
                continue
            tops.append(int(ys_idx[0]))
            bottoms.append(int(ys_idx[-1]))
        if len(tops) >= 3:
            top = int(np.median(tops))
            bottom = int(np.median(bottoms))
            span = bottom - top
            if 0.40 * H <= span <= 0.80 * H:
                sy_e = span / 9.0
                cands.append(([top + k * sy_e for k in range(10)], sy_e))
        gf = fit(rowclean, 10, H * 0.035, H * 0.085)
        if gf:
            cands.append(gf)
        ry = None
        new_score = 0
        if cands:
            def align_score(cand):
                cs, s = cand
                return sum(1 for d in disc_rows if min(abs(d - c) for c in cs) < 0.30 * s)
            if len(disc_rows) >= 3:
                ry = max(cands, key=align_score)
                new_score = align_score(ry)
                if new_score < 2:
                    ry = cands[0]
                    new_score = align_score(ry)
            else:
                ry = cands[0]
        if os.environ.get('DEBUG_GRID'):
            for k, c in enumerate(cands):
                cs, s = c
                print(f"[DEBUG_GRID] cand {k} score={align_score(c)} sy={s:.1f} ys={[round(v,1) for v in cs]}")
            print(f"[DEBUG_GRID] disc_rows={[round(d,1) for d in disc_rows]} chosen_score={new_score}")
        # 滞回：30s 内若旧标定的圆盘对齐度不低于新候选，沿用旧标定，
        # 避免逐帧仲裁抖动导致格点跳变、局面反复被判非法而卡死。
        if cached_long and disc_rows and cached_long.get('disc'):
            match = sum(1 for d in disc_rows
                        if min(abs(d - c) for c in cached_long['disc']) < 12)
            if match < max(1, len(disc_rows) // 2):
                cached_long = None
        if cached_long and cached_long.get('score', 0) >= 2 and new_score < cached_long['score']:
            return cached_long['reg']
        proj_ok = False
        # 圆盘拟合行优先：投影行在装饰皮肤会锁到伪间距；圆盘 y 质心是行中心真值。
        # 用列距做近方形校验，拒绝明显不符的行距。
        if row_disc and col_disc:
            if abs(row_disc[1] - col_disc[1]) > 0.30 * col_disc[1]:
                row_disc = None
        if row_disc:
            ry = row_disc
        if ry and (cx or col_disc):
            ys, sy = ry
            # 圆盘列拟合是棋子中心真值，优先于投影（装饰皮肤投影会把最左列右偏）。
            if col_disc:
                xs, sx = col_disc
            else:
                xs, sx = cx
            span_x = xs[-1] - xs[0]
            span_y = ys[-1] - ys[0]
            # 棋盘须占窗口的合理比例；投影在装饰皮肤上会锁到更小的伪网格
            # （宫殿内线/背景花纹），跨度明显偏小时判为无效，改走 Hough。
            proj_ok = (0.70 * W <= span_x <= 0.98 * W
                       and 0.35 * H <= span_y <= 0.80 * H)
        if not proj_ok:
            # 装饰皮肤下投影噪声大，改用 Hough 直线兜底：行由等间距拟合、
            # 列由棋盘左右边框反推。
            hough = self._detect_grid_hough(img)
            if hough:
                xs, sx, ys, sy = hough
            else:
                fx = fit(colprof, 9, W * 0.07, W * 0.16)
                fy = fit(rowclean, 10, H * 0.035, H * 0.085)
                if not fx or not fy:
                    return None
                xs, sx = fx
                ys, sy = fy

        # Empirical board band inside the JJ window (proven fallback anchor).
        etop = 0.244 * H
        ebot = (0.244 + 0.553) * H
        sy_e = (ebot - etop) / 9.0
        ys_e = [etop + k * sy_e for k in range(10)]

        # Validate the detected row lattice: cells must stay near-square, and the
        # first/last rank must land inside a generous band around the empirical
        # board position. On some skins the line projection locks onto decorative
        # rails and over/under-spreads, pushing a back rank outside the crop;
        # such candidates are rejected in favor of the empirical anchor.
        sy = max(0.85 * sx, min(1.15 * sx, sy))
        band_ok = (
            etop - 0.07 * H <= ys[0] <= etop + 0.07 * H
            and ebot - 0.07 * H <= ys[-1] <= ebot + 0.07 * H
        )
        if band_ok:
            ys = [ys[0] + k * sy for k in range(10)]
        else:
            ys = ys_e
            sy = sy_e
        ys = [int(round(v)) for v in ys]
        xs = [int(round(v)) for v in xs]

        left = int(round(xs[0] - 0.55 * sx)) + w['left']
        top = int(round(ys[0] - 0.60 * sy)) + w['top']
        width = int(round((xs[-1] - xs[0]) + 1.20 * sx))
        height = int(round((ys[-1] - ys[0]) + 1.20 * sy))
        if os.environ.get('DEBUG_GRID'):
            print(f"[DEBUG_GRID] xs={xs} sx={sx:.1f} band_ok={band_ok} ys={ys} sy={sy:.1f} region=({left},{top},{width},{height})")
        reg = {'left': left, 'top': top, 'width': width, 'height': height}
        # 几何不合理（如结算屏缩小棋盘 561x854、残局漂移 728x854）直接拒绝，不覆盖既有标定
        if not _region_plausible(reg, w):
            if os.environ.get('DEBUG_GRID'):
                print(f"[DEBUG_GRID] reject implausible region=({left},{top},{width},{height})")
            return None
        cal = _calibrated_region_for(w)
        if cal is not None and not _regions_close(cal, reg):
            if os.environ.get('DEBUG_GRID'):
                print(f"[DEBUG_GRID] reject drifted region=({left},{top},{width},{height}) vs cal={cal}")
            return None
        plat = self.context.get_platform(self.context.platform)
        plat.board_coords = {
            'x': [int(round((c - (left - w['left'])) / width * 800)) for c in xs],
            'y': [int(round((c - (top - w['top'])) / height * 900)) for c in ys],
        }
        self.board_fractions = {
            'fx': (left - w['left']) / w['width'], 'fy': (top - w['top']) / w['height'],
            'fw': width / w['width'], 'fh': height / w['height'],
        }
        self.base_window_bounds = dict(w)
        self._grid_cache = {'t': now, 'w': (w['left'], w['top'], w['width'], w['height']),
                            'reg': reg, 'score': new_score, 'disc': disc_rows}
        # 新鲜成功的自检：连续两次一致才锁存标定（单次过场帧结果不会锁死整局）
        _note_grid_detection(w, reg)
        return reg

    def _detect_grid_hough(self, img):
        """Hough-line fallback for decorated skins whose projections are noisy.

        The board is a flat 9x10 grid of near-straight lines. Row lines are the
        most reliable: fit 10 evenly spaced near-horizontal lines by spacing
        search. Column lines are often split/occluded by pieces, so instead
        derive the board's left/right border from the longest horizontal
        segments (the top/bottom frame spans the full board width), then place
        the 9 columns as left + sx*(k+0.5) with sx = (right-left)/9.

        Returns (xs, sx, ys, sy) in window-local pixels, or None.
        """
        H, W = img.shape[:2]
        gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
        edges = cv2.Canny(gray, 60, 180)
        lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=80,
                                minLineLength=int(W * 0.25), maxLineGap=15)
        if lines is None:
            return None
        hsegs = []  # (y_center, x1, x2)
        for x1, y1, x2, y2 in lines[:, 0]:
            ang = abs(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
            if ang < 8 or ang > 172:
                hsegs.append(((y1 + y2) / 2.0, min(x1, x2), max(x1, x2)))
        if len(hsegs) < 10:
            return None

        ycents = [s[0] for s in hsegs]
        ry = self._fit_hough_positions(ycents, 10, H * 0.035, H * 0.085)
        if not ry:
            return None
        ys, sy = ry

        # Board vertical extent (top/bottom row lines) bounds the horizontal
        # segments we trust for the left/right frame edges.
        y0, y9 = ys[0], ys[-1]
        band = [s for s in hsegs if y0 - sy <= s[0] <= y9 + sy]
        if not band:
            return None
        max_len = max(s[2] - s[1] for s in band)
        if max_len < W * 0.6:
            return None
        full = [s for s in band if (s[2] - s[1]) > 0.72 * max_len]
        if not full:
            return None
        left = int(round(min(s[1] for s in full)))
        right = int(round(max(s[2] for s in full)))
        if right - left < W * 0.5:
            return None
        sx = (right - left) / 9.0
        # Cells are roughly square; reject obviously wrong scale.
        if not (0.75 * sy <= sx <= 1.30 * sy):
            return None
        xs = [left + sx * (k + 0.5) for k in range(9)]
        return xs, sx, ys, sy

    @staticmethod
    def _fit_hough_positions(pos, n, lo, hi, tol=12, min_score=None):
        """Fit n evenly spaced positions to a set of noisy line centers.

        min_score defaults to n-1 (require all but one position matched). For
        row lattices fitted from piece discs, only the ranks that hold pieces
        are visible (6 rows in the opening), so pass a lower min_score there.
        """
        pos = sorted(round(p) for p in pos)
        if len(pos) < n:
            return None
        # collapse near-duplicates
        uniq = []
        for p in pos:
            if uniq and abs(p - uniq[-1]) <= 10:
                uniq[-1] = (uniq[-1] + p) / 2.0
            else:
                uniq.append(p)
        pos = uniq
        best = None
        for s in range(int(lo), int(hi) + 1):
            span = (n - 1) * s
            for p0 in pos:
                if p0 + span > pos[-1]:
                    break
                score = sum(1 for k in range(n)
                            if any(abs(p0 + k * s - q) <= tol for q in pos))
                if best is None or score > best[0]:
                    best = (score, s, p0)
        need = (n - 1) if min_score is None else min_score
        if best and best[0] >= need:
            sc, s, p0 = best
            return [p0 + k * s for k in range(n)], s
        return None

    def handle_locating_board_tasks(self, message_type=None, data=None, moved_coords=None, fallback_coords=None):
        """
        尝试定位棋盘
        Args:
            message_type: 消息类型（回调时使用）
            data: 消息数据（回调时使用）
            moved_coords: 窗口移动时按移动距离计算的新坐标
            fallback_coords: 自动定位失败时的备用坐标
        Returns:
            bool: 是否成功定位棋盘
        """
        # 检查是否正在定位中
        with self._relocate_lock:
            if self._relocating:
                print("定位正在进行中，跳过重复请求")
                raise LocationError("定位正在进行中，跳过重复请求")
            self._relocating = True

        try:
            # 如果是作为回调函数被调用，打印消息信息
            if message_type is not None:
                print(f"收到重新定位请求: {message_type} = {data}")
            
            # 优先级：自动定位 > 窗口移动坐标 > 自动检测失败后的Fallback > 保存的手动坐标
            if moved_coords is not None:
                # 使用本次窗口移动坐标，清除手动坐标记录
                # self.context.manual_coords = None
                self.update_board_and_avatars_regions(coords=moved_coords)
                print("棋盘定位成功(窗口移动)")
                msg = "已重新计算棋盘位置"
            else:
                # 优先尝试自动定位
                try:
                    self.update_board_and_avatars_regions(coords=None)
                    print("棋盘定位成功(自动)")
                    msg = "棋盘定位完成"
                except LocationError:
                    # 自动定位失败
                    # 1. 尝试使用本次计算的Fallback坐标（通常是基于窗口缩放推算的）
                    if fallback_coords is not None:
                         self.update_board_and_avatars_regions(coords=fallback_coords)
                         print("棋盘定位成功(使用推算的Fallback坐标)")
                         msg = "棋盘定位成功"
                    else:
                        # 2. 检查是否有保存的手动坐标（注意：如果窗口已移动，这可能失效）
                        saved_manual_coords = self.context.manual_coords
                        if saved_manual_coords is not None:
                            # 使用保存的手动坐标
                            self.update_board_and_avatars_regions(coords=saved_manual_coords)
                            print("棋盘定位成功(使用保存的手动坐标)")
                            msg = "棋盘定位成功"
                        else:
                            # 3. 兜底：复用配置中已保存的棋盘区域（中局棋子组合不对称时，自动定位可能失败）
                            saved_region = None
                            try:
                                plat = self.context.get_platform(self.context.platform)
                                saved_region = plat.regions.get("board") if plat else None
                            except Exception:
                                saved_region = None
                            if saved_region and all(k in saved_region for k in ("left", "top", "width", "height")):
                                fallback = (
                                    saved_region["left"], saved_region["top"],
                                    saved_region["width"], saved_region["height"]
                                )
                                self.update_board_and_avatars_regions(coords=fallback)
                                print("棋盘定位成功(复用已保存的棋盘区域)")
                                msg = "棋盘定位成功"
                            else:
                                # 没有可用坐标，重新抛出异常
                                raise
            
            # 发送成功消息
            message_bus.publish_status(msg)
            # 设置定位成功事件（唤醒等待）
            self._located_event.set()
            return True
        finally:
            # 重置定位状态
            with self._relocate_lock:
                self._relocating = False

    def monitor_window_movement(self, stop_event):
        """
        监控窗口移动，检测到移动时调用回调
        Args:
            stop_event: 停止事件
        """
        # 初始化：记录基准窗口边界（最近一次成功定位时的窗口边界）
        first_info = self.find_game_window(self.context.platform)
        baseline_bounds = first_info['region'] if first_info else None
        last_seen_bounds = baseline_bounds
        # 以定位时的棋盘区域为位移参考基准，避免累计漂移
        # 用实时换算区域而非配置绝对坐标，窗口已移动时配置可能过期
        baseline_board_region = None
        resolved = self.resolve_current_board_region()
        if resolved:
            baseline_board_region = {
                'left': int(resolved['left']),
                'top': int(resolved['top']),
                'width': int(resolved['width']),
                'height': int(resolved['height'])
            }

        # 阈值与去抖动设置
        move_threshold = 2   # 像素阈值：位移
        size_threshold = 3   # 像素阈值：尺寸
        check_interval = 1   # 检查间隔（秒）
        stable_wait    = 1.0 # 稳定时间（秒）
        
        next_check_time = time.monotonic() 
        last_change_time = None
        pending_move = False
        pending_resize = False
        
        while not stop_event.is_set():
            now = time.monotonic()
            if now >= next_check_time:
                next_check_time = now + check_interval
                win_info = self.find_game_window(self.context.platform)
                if win_info and 'region' in win_info:
                    current_bounds = win_info['region']
                    if last_seen_bounds is None:
                        last_seen_bounds = current_bounds
                    # 与最近一次看到的边界比较，更新"是否变化"和最近变化时间
                    dx_seen = int(current_bounds['left']) - int(last_seen_bounds['left'])
                    dy_seen = int(current_bounds['top']) - int(last_seen_bounds['top'])
                    dw_seen = int(current_bounds['width']) - int(last_seen_bounds['width'])
                    dh_seen = int(current_bounds['height']) - int(last_seen_bounds['height'])
                    win_moved = abs(dx_seen) >= move_threshold or abs(dy_seen) >= move_threshold
                    size_changed = abs(dw_seen) >= size_threshold or abs(dh_seen) >= size_threshold

                    if win_moved or size_changed:
                        pending_move = pending_move or win_moved
                        pending_resize = pending_resize or size_changed
                        last_change_time = now
                        last_seen_bounds = current_bounds
                        
                    else:
                        # 没有新变化，检查是否已稳定超过阈值，若是则执行重定位
                        if last_change_time is not None and (now - last_change_time) >= stable_wait and (pending_move or pending_resize):
                            # 以基准边界为参考计算总位移
                            dx_total = int(last_seen_bounds['left']) - int(baseline_bounds['left']) if baseline_bounds else 0
                            dy_total = int(last_seen_bounds['top']) - int(baseline_bounds['top']) if baseline_bounds else 0
                            
                            # 获取最新基准区域（可能会在手动定位后变化）
                            curr_platform = self.context.get_platform(self.context.platform)
                            curr_board = curr_platform.regions.get('board') if curr_platform else None
                            ref_board_region = baseline_board_region or curr_board

                            try:
                                if pending_resize:
                                    # 尺寸变化：执行完整自动定位
                                    # 计算预测Fallback坐标：基于窗口缩放比例
                                    fallback = None
                                    if baseline_bounds and ref_board_region and int(baseline_bounds['width']) > 0 and int(baseline_bounds['height']) > 0:
                                        scale_w = int(last_seen_bounds['width']) / int(baseline_bounds['width'])
                                        scale_h = int(last_seen_bounds['height']) / int(baseline_bounds['height'])
                                        
                                        # 计算相对于旧窗口左上角的偏移
                                        rel_x = (int(ref_board_region['left']) - int(baseline_bounds['left'])) * scale_w
                                        rel_y = (int(ref_board_region['top']) - int(baseline_bounds['top'])) * scale_h
                                        
                                        new_w = int(ref_board_region['width']) * scale_w
                                        new_h = int(ref_board_region['height']) * scale_h
                                        
                                        new_l = int(last_seen_bounds['left']) + rel_x
                                        new_t = int(last_seen_bounds['top']) + rel_y
                                        
                                        fallback = (int(new_l), int(new_t), int(new_w), int(new_h))
                                        print(f"窗口缩放，计算Fallback坐标: {fallback}")
                                    
                                    self.handle_locating_board_tasks(fallback_coords=fallback)
                                else:
                                    # 仅移动：根据总位移平移棋盘左上角，复用原宽高，传入4元组
                                    if ref_board_region is not None:
                                        new_left = int(ref_board_region['left']) + dx_total
                                        new_top = int(ref_board_region['top']) + dy_total
                                        new_width = int(ref_board_region['width'])
                                        new_height = int(ref_board_region['height'])
                                        move_region = (new_left, new_top, new_width, new_height)
                                        self.handle_locating_board_tasks(moved_coords=move_region)

                                reset_border_cache(self.context.platform)
                                # 重置检查器状态，确保重新定位后能正常分析新局面
                                self.context.reset_checker()
                                # 成功后更新基准为当前稳定的窗口边界，并清空待处理标志
                                baseline_bounds = last_seen_bounds
                                # 成功后刷新基准棋盘区域
                                platform_conf2 = self.context.get_platform(self.context.platform)
                                if platform_conf2 and platform_conf2.regions.get('board'):
                                    br2 = platform_conf2.regions.get('board')
                                    baseline_board_region = {
                                        'left': int(br2['left']),
                                        'top': int(br2['top']),
                                        'width': int(br2['width']),
                                        'height': int(br2['height'])
                                    }
                                    
                                pending_move = False
                                pending_resize = False
                                last_change_time = None
                            except (WindowError, PieceError, CombsError, LocationError) as e:
                                print(f"窗口移动后重新定位失败: {e}")
                                # 立即设置停止事件，避免时间差问题
                                stop_event.set()
                                # 重新抛出异常，让截图模块处理
                                raise
                            except Exception as e:
                                print(f"窗口移动监控异常: {e}")
                                # 其他异常继续监控，不中断循环
                # 若未找到窗口，跳过
            time.sleep(0.1)

    def _draw_grid_on_board_image(self, board_img):
        """
        在棋盘图片上绘制网格线（包含两种y坐标计算方法对比）
        
        Args:
            board_img: 棋盘图片的OpenCV图像（已缩放为800宽度）
        """
        try:
            # 检查context中是否有board_coords
            if not hasattr(self.context, 'board_coords') or not self.context.board_coords:
                print("警告：context中没有board_coords，无法绘制网格线")
                return
            
            board_coords = self.context.board_coords
            # my_x_coords = [45, 134, 223, 311, 400, 489, 578, 667, 756]
            # my_y_coords = [44, 130, 216, 302, 388, 474, 560, 646, 732, 818]
            # x_coords = my_x_coords
            # y_coords_original = my_y_coords

            x_coords = board_coords['x']
            y_coords_original = board_coords['y']
            y_coords_equal = board_coords.get('y_equal', [])
            
            # 保存的坐标已经是标准化为800宽度的，可以直接使用
            # 绘制垂直线（9列）- 绿色
            for i, x in enumerate(x_coords):
                pixel_x = int(x)
                start_y = 0
                end_y = board_img.shape[0] - 1
                
                # 确保x坐标在图片范围内
                if 0 <= pixel_x < board_img.shape[1]:
                    cv2.line(board_img, (pixel_x, start_y), (pixel_x, end_y), (0, 255, 0), 1)  # 绿色线
            
            # 绘制原始方法的水平线（10行）- 绿色
            for i, y in enumerate(y_coords_original):
                pixel_y = int(y)
                start_x = 0
                end_x = board_img.shape[1] - 1
                
                # 确保y坐标在图片范围内
                if 0 <= pixel_y < board_img.shape[0]:
                    cv2.line(board_img, (start_x, pixel_y), (end_x, pixel_y), (0, 255, 0), 1)  # 绿色线
            
            # 绘制等分方法的水平线（10行）- 蓝色
            if y_coords_equal:
                for i, y in enumerate(y_coords_equal):
                    pixel_y = int(y)
                    start_x = 0
                    end_x = board_img.shape[1] - 1
                    
                    # 确保y坐标在图片范围内
                    if 0 <= pixel_y < board_img.shape[0]:
                        cv2.line(board_img, (start_x, pixel_y), (end_x, pixel_y), (255, 0, 0), 1)  # 蓝色线
            
            # 在原始方法交叉点绘制小圆点 - 红色
            for x in x_coords:
                for y in y_coords_original:
                    pixel_x = int(x)
                    pixel_y = int(y)
                    
                    # 确保坐标在图片范围内
                    if (0 <= pixel_x < board_img.shape[1] and 
                        0 <= pixel_y < board_img.shape[0]):
                        cv2.circle(board_img, (pixel_x, pixel_y), 3, (0, 0, 255), -1)  # 红色圆点
            
            # 在等分方法交叉点绘制小圆点 - 黄色
            if y_coords_equal:
                for x in x_coords:
                    for y in y_coords_equal:
                        pixel_x = int(x)
                        pixel_y = int(y)
                        
                        # 确保坐标在图片范围内
                        if (0 <= pixel_x < board_img.shape[1] and 
                            0 <= pixel_y < board_img.shape[0]):
                            cv2.circle(board_img, (pixel_x, pixel_y), 2, (0, 255, 255), -1)  # 黄色圆点
            
            print(f"已在缩放后的棋盘图片上绘制网格线，保存为 board_with_grid.png")
            print(f"  缩放后图片尺寸: {board_img.shape[1]} x {board_img.shape[0]}")
            print(f"  绿色线/红点: 原始方法（基于棋子位置）")
            print(f"  蓝色线/黄点: 等分方法（black_y_avg到red_y_avg等分）")
            
        except Exception as e:
            print(f"在棋盘图片上绘制网格线时出错: {e}")

if __name__ == "__main__":
    # 测试代码
    print("开始检测棋盘位置...")
    start_time = time.time()
    locator = BoardLocator()
    try:
        board_pos = locator._locate_board_from_combs()
    finally:
        locator.stop()
    end_time = time.time()
    print(f"检测完成，耗时: {end_time - start_time:.2f}秒")
    print("棋盘坐标：", board_pos)


