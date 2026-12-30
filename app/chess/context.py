import copy
import json
import os
import logging
import time
from dataclasses import dataclass, field
from typing import Dict, Optional, List
from datetime import datetime
from threading import Lock
from app.tools import utils
from app.chess.history import MoveHistory 

# 引擎参数的出厂默认值（首次运行 / 配置缺省时使用）。
# 默认保持 depth 20（界面显示 20，符合使用习惯）；实际时间预算由 engine.resolve_go_command
# 换算（20 × 150 ms = 3 秒）。12-28 晚曾试过默认改 movetime，因界面直接显示毫秒
# 8000/2000 造成困惑而回退为 depth 默认。
DEFAULT_ENGINE_PARAMS = {"movetime": "8000", "depth": "20", "goParam": "depth"}

# 运行时配置（用户改动、本机标定）写到用户数据目录，仓库内的 game_config.json
# 仅作为只读的出厂默认值，避免本机像素标定污染 git diff。
RUNTIME_CONFIG_FILENAME = "game_config.json"


def merge_config(default_cfg: dict, runtime_cfg: dict) -> dict:
    """把运行时配置叠加到仓库默认配置上（返回新 dict，不修改入参）。

    - 顶层标量 / engine_params：运行时值整体覆盖默认值；
    - 平台块（JJ / TT）：按字段合并，运行时有哪个字段就覆盖哪个字段；
    - 运行时为 None 的字段忽略。
    """
    merged = copy.deepcopy(default_cfg or {})
    for key, value in (runtime_cfg or {}).items():
        if value is None:
            continue
        if key in ("JJ", "TT") and isinstance(value, dict) and isinstance(merged.get(key), dict):
            for sub_key, sub_value in value.items():
                if sub_value is not None:
                    merged[key][sub_key] = copy.deepcopy(sub_value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def setup_logging():
    """初始化日志系统"""
    # 检查是否已经初始化过
    if hasattr(setup_logging, '_initialized'):
        return logging.getLogger('chess')
    
    # 创建日志目录
    log_dir = os.path.expanduser("~/Library/Logs/chess-helper-app")
    os.makedirs(log_dir, exist_ok=True)
    
    # 读取日志配置
    log_config = {
        "log_level": "INFO",
        "log_to_file": True,
        "log_to_console": True,
        "max_log_size_mb": 10,
        "backup_count": 5,
        "log_format": "%(asctime)s - %(name)s - %(levelname)s - %(message)s",
        "date_format": "%Y-%m-%d %H:%M:%S"
    }
    
    try:
        log_config_path = utils.resource_path("json", "log_config.json")
        if os.path.exists(log_config_path):
            with open(log_config_path, "r", encoding="utf-8") as f:
                user_config = json.load(f)
                log_config.update(user_config)
    except Exception:
        pass  # 使用默认配置
    
    # 生成日志文件名
    log_file = os.path.join(log_dir, f"chess_helper_{datetime.now().strftime('%Y%m%d')}.log")
    
    # 创建chess模块的日志记录器
    chess_logger = logging.getLogger('chess')
    chess_logger.setLevel(getattr(logging, log_config["log_level"].upper(), logging.INFO))
    
    # 清除现有处理器
    chess_logger.handlers.clear()
    
    # 添加文件处理器
    if log_config["log_to_file"]:
        from logging.handlers import RotatingFileHandler
        max_bytes = log_config["max_log_size_mb"] * 1024 * 1024
        file_handler = RotatingFileHandler(
            log_file, 
            maxBytes=max_bytes, 
            backupCount=log_config["backup_count"],
            encoding='utf-8'
        )
        file_handler.setFormatter(logging.Formatter(log_config["log_format"], log_config["date_format"]))
        chess_logger.addHandler(file_handler)
    
    # 添加控制台处理器
    if log_config["log_to_console"]:
        console_handler = logging.StreamHandler()
        console_handler.setFormatter(logging.Formatter(log_config["log_format"], log_config["date_format"]))
        chess_logger.addHandler(console_handler)
    
    # 标记为已初始化
    setup_logging._initialized = True
    
    return chess_logger

# 初始化日志系统
logger = setup_logging()

@dataclass
class Platform:
    """平台配置类，包含平台相关的所有信息"""
    name: str                    # 平台名称，如 'TT'、'JJ'
    board_coords: Dict[str, List[int]]  # 棋盘坐标
    regions: Dict  # 区域配置
    _piece_recognizer: Optional[object] = None  # 棋子识别器

    
    def __post_init__(self):
        """初始化时设置动画等待时长"""
        pass
    
    @property
    def piece_recognizer(self) -> object:
        """获取棋子识别器"""
        if self._piece_recognizer is None:
            from app.chess.piece_recognizer import ChessPieceRecognizer
            self._piece_recognizer = ChessPieceRecognizer(platform=self.name)
        return self._piece_recognizer
    


@dataclass
class ChessContext:
    """象棋助手上下文对象，包含所有共享状态"""
    platform: str                    # 当前平台
    _engine_params: Dict[str, str] = field(default_factory=dict)
    _engine_params_lock: Lock = field(default_factory=Lock)
    _platforms: Dict[str, Platform] = field(default_factory=dict)
    engine: Optional[object] = None  # 当前引擎实例
    _engine_lock: Lock = field(default_factory=Lock)  # 引擎访问锁
    checker: Optional[object] = None  # 局面检查器
    _checker_lock: Lock = field(default_factory=Lock)  # 检查器访问锁
    recognizer: Optional[object] = None  # 棋盘识别器(High Level)
    _recognizer_lock: Lock = field(default_factory=Lock) # 识别器访问锁
    history: MoveHistory = field(default_factory=MoveHistory)
    screen_size: Optional[tuple] = None  # 屏幕尺寸
    _board_index: int = 0  # 棋盘皮肤索引（私有存储）
    _manual_coords: Optional[tuple] = None  # 手动定位坐标 (x, y, width, height)
    base_fen: Optional[str] = None # 用于历史中断时的锚点FEN (持久化存储)
    analysis_token: int = 0  # 引擎分析令牌，用于废弃过期的回调
    discard_before_timestamp: float = 0.0  # RETRY时设置，过滤在此时间之前截图的帧
    _theme: str = "light"  # 当前主题
    _side_lock: str = "auto"  # 己方颜色锁定: auto / red / black
    _auto_restart_minutes: float = 30.0  # 定时清理重启间隔（分钟，<=0 关闭）
    _auto_play: bool = False  # 自动走子（自动点击棋盘）开关
    _auto_patrol: bool = False  # 应用内巡查（卡住自愈）开关
    _patrol_interval_sec: float = 75.0  # 巡查间隔：棋子多久没变化开始排查（秒）
    
    
    def __post_init__(self):
        """初始化时加载配置"""
        self.load_config()
    
    def get_engine_params(self) -> Dict:
        """线程安全地获取引擎参数"""
        with self._engine_params_lock:
            return self._engine_params.copy()  # 返回副本避免外部修改

    def update_engine_params(self, new_params: Dict) -> None:
        """线程安全地更新引擎参数"""
        with self._engine_params_lock:
            self._engine_params = new_params.copy()  # 存储副本避免外部修改
        
        # 在锁外保存配置
        self.save_config()

    def _runtime_config_path(self) -> str:
        """运行时配置（用户数据目录）的完整路径"""
        return utils.app_data_path(RUNTIME_CONFIG_FILENAME)

    def _read_config_file(self) -> dict:
        """读取 仓库默认配置 + 用户数据目录运行时配置，并合并返回。"""
        default_cfg = {}
        try:
            with open(utils.resource_path("json", "game_config.json"), "r", encoding="utf-8") as f:
                loaded = json.load(f)
            if isinstance(loaded, dict):
                default_cfg = loaded
        except FileNotFoundError:
            logger.error("默认配置文件不存在: app/json/game_config.json")
        except (json.JSONDecodeError, OSError) as e:
            logger.error(f"Error loading default config: {e}")

        runtime_cfg = {}
        runtime_path = self._runtime_config_path()
        if os.path.exists(runtime_path):
            try:
                with open(runtime_path, "r", encoding="utf-8") as f:
                    loaded = json.load(f)
                if isinstance(loaded, dict):
                    runtime_cfg = loaded
            except (json.JSONDecodeError, OSError) as e:
                logger.warning(f"运行时配置读取失败，回退到默认配置: {e}")

        return merge_config(default_cfg, runtime_cfg)

    def load_config(self):
        """从配置文件加载所有设置（会保留已创建的 Platform/识别器实例，避免重复加载模型）"""
        try:
            logger.info("开始加载配置文件...")
            config = self._read_config_file()

            # 初始化平台：复用已有 Platform 对象（保留其 piece_recognizer，避免重复创建 ONNX 会话）
            old_platforms = self._platforms
            new_platforms = {}
            for platform_name, game_config in config.items():
                if platform_name not in ('TT', 'JJ') or not isinstance(game_config, dict):
                    continue
                if 'board_coords' not in game_config or 'regions' not in game_config:
                    continue
                existing = old_platforms.get(platform_name)
                if existing is not None:
                    existing.board_coords = game_config['board_coords']
                    existing.regions = game_config['regions']
                    new_platforms[platform_name] = existing
                else:
                    new_platforms[platform_name] = Platform(
                        name=platform_name,
                        board_coords=game_config['board_coords'],
                        regions=game_config['regions']
                    )
            self._platforms = new_platforms

            # 确保默认平台存在（配置缺块时给空结构兜底，避免后续 KeyError）
            for fallback_name in ('TT', 'JJ'):
                if fallback_name not in self._platforms:
                    self._platforms[fallback_name] = old_platforms.get(fallback_name) or Platform(
                        name=fallback_name,
                        board_coords={'x': [], 'y': []},
                        regions={}
                    )

            # 加载引擎参数
            with self._engine_params_lock:
                self._engine_params = dict(
                    config.get('engine_params', DEFAULT_ENGINE_PARAMS) or DEFAULT_ENGINE_PARAMS
                )

            # 设置当前平台
            self.platform = config.get('platform', 'TT')
            if self.platform not in self._platforms:
                self.platform = 'TT'
            logger.info(f"当前平台设置为: {self.platform}")

            # 读取棋盘底图索引（直接设置私有字段，避免加载时触发保存）
            self._board_index = config.get('board_index', 0)
            logger.info(f"棋盘皮肤索引设置为: {self._board_index}")

            # 读取主题
            self._theme = config.get('theme', 'light')
            logger.info(f"主题设置为: {self._theme}")

            # 读取己方颜色锁定
            self._side_lock = config.get('side_lock', 'auto')
            if self._side_lock not in ('auto', 'red', 'black'):
                self._side_lock = 'auto'

            # 定时清理重启间隔（分钟，<=0 表示关闭）
            try:
                self._auto_restart_minutes = float(config.get('auto_restart_minutes', 30))
            except (TypeError, ValueError):
                self._auto_restart_minutes = 30.0

            # 自动走子开关（默认关闭）
            self._auto_play = bool(config.get('auto_play', False))
            # 应用内巡查开关（默认关闭；开启后随「自动走子」一起工作）
            self._auto_patrol = bool(config.get('auto_patrol', False))
            # 巡查间隔（秒）：棋子多久没变化开始排查；其余阈值按它推算
            try:
                self._patrol_interval_sec = float(config.get('patrol_interval_sec', 75.0) or 75.0)
            except (TypeError, ValueError):
                self._patrol_interval_sec = 75.0
            if self._patrol_interval_sec <= 0:
                self._patrol_interval_sec = 75.0

            # 预加载当前平台的模型（若该平台已加载过则直接复用）
            _ = self.piece_recognizer

            logger.info("模型初始化完成")

        except Exception as e:
            logger.error(f"Error loading config: {e}")
            # 使用默认值初始化
            self._platforms = {
                'TT': Platform(
                    name='TT',
                    board_coords={'x': [], 'y': []},
                    regions={}
                ),
                'JJ': Platform(
                    name='JJ',
                    board_coords={'x': [], 'y': []},
                    regions={}
                )
            }
            with self._engine_params_lock:
                self._engine_params = dict(DEFAULT_ENGINE_PARAMS)
            self.platform = "TT"

            # 预加载默认平台的模型
            _ = self.piece_recognizer

            logger.info("模型初始化完成")

    def save_config(self):
        """保存所有配置到用户数据目录的运行时配置文件（原子写入；仓库默认配置不改动）"""
        try:
            logger.info("开始保存配置文件...")
            # 先创建平台配置
            config = {
                platform_name: {
                    'board_coords': platform.board_coords,
                    'regions': platform.regions
                }
                for platform_name, platform in self._platforms.items()
            }
            # 添加其他配置
            config['platform'] = self.platform

            # 保存棋盘底图索引
            config['board_index'] = self.board_index
            # 保存主题
            config['theme'] = self._theme
            # 保存己方颜色锁定
            config['side_lock'] = self._side_lock
            # 保存定时清理重启间隔
            config['auto_restart_minutes'] = self._auto_restart_minutes
            # 保存自动走子开关
            config['auto_play'] = self._auto_play
            # 保存应用内巡查开关
            config['auto_patrol'] = self._auto_patrol
            # 保存巡查间隔
            config['patrol_interval_sec'] = self._patrol_interval_sec
            
            # 获取引擎参数的副本
            with self._engine_params_lock:
                config['engine_params'] = self._engine_params.copy()
            
            # 递归转换所有numpy类型
            config = utils.convert_to_builtin_type(config)
            
            # 使用原子写入避免文件损坏
            path = self._runtime_config_path()
            tmp_path = path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(config, f, indent=4, ensure_ascii=False)
            os.replace(tmp_path, path)  # 原子覆盖
            logger.info(f"配置文件保存成功: {path}")
        except Exception as e:
            logger.error(f"Error saving config: {e}")
    
    def set_platform(self, platform_name: str) -> None:
        """设置当前平台"""
        if platform_name not in self._platforms:
            error_msg = f"未知的平台: {platform_name}"
            logger.error(error_msg)
            raise ValueError(error_msg)
        
        # 获取目标平台
        platform = self._platforms[platform_name]
        
        # 更新当前平台信息
        self.platform = platform_name
        
        # 保存配置
        self.save_config()
    
    def get_platform(self, platform_name: str) -> Platform:
        """获取指定平台"""
        if platform_name not in self._platforms:
            raise ValueError(f"未知的平台: {platform_name}")
        return self._platforms[platform_name]
    
    @property
    def board_coords(self) -> Dict[str, List[int]]:
        """获取当前平台的棋盘坐标"""
        return self._platforms[self.platform].board_coords
    
    @board_coords.setter
    def board_coords(self, coords: Dict[str, List[int]]) -> None:
        """设置当前平台的棋盘坐标"""
        self._platforms[self.platform].board_coords = coords
        self.save_config()
    
    @property
    def regions(self) -> Dict:
        """获取当前平台的区域配置"""
        return self._platforms[self.platform].regions
    
    @regions.setter
    def regions(self, regions: Dict) -> None:
        """设置当前平台的区域配置"""
        self._platforms[self.platform].regions = regions
        self.save_config()

    @property
    def piece_recognizer(self) -> object:
        """获取当前平台的棋子识别器"""
        return self._platforms[self.platform].piece_recognizer
    
    @property
    def auto_play(self) -> bool:
        """自动走子（自动点击棋盘）是否开启"""
        return self._auto_play

    @auto_play.setter
    def auto_play(self, value: bool) -> None:
        """设置自动走子开关并持久化"""
        self._auto_play = bool(value)
        self.save_config()

    @property
    def auto_patrol(self) -> bool:
        """应用内巡查（自动对局卡住自愈）是否开启"""
        return self._auto_patrol

    @auto_patrol.setter
    def auto_patrol(self, value: bool) -> None:
        """设置巡查开关并持久化"""
        self._auto_patrol = bool(value)
        self.save_config()

    @property
    def patrol_interval_sec(self) -> float:
        """巡查间隔（秒）：棋子多久没变化开始排查"""
        return self._patrol_interval_sec

    @patrol_interval_sec.setter
    def patrol_interval_sec(self, value) -> None:
        """设置巡查间隔并持久化（非法值忽略）"""
        try:
            sec = float(value)
        except (TypeError, ValueError):
            return
        if sec <= 0:
            return
        self._patrol_interval_sec = max(10.0, min(7200.0, sec))
        self.save_config()

    
    @property
    def board_index(self) -> int:
        """获取棋盘皮肤索引"""
        return self._board_index

    @board_index.setter
    def board_index(self, value: int) -> None:
        """设置棋盘皮肤索引并持久化"""
        self._board_index = int(value)
        self.save_config()

    @property
    def manual_coords(self) -> Optional[tuple]:
        """获取手动定位坐标"""
        return self._manual_coords

    @manual_coords.setter
    def manual_coords(self, coords: Optional[tuple]) -> None:
        """设置手动定位坐标"""
        self._manual_coords = coords

    def get_checker(self) -> Optional[object]:
        """线程安全地获取检查器"""
        with self._checker_lock:
            return self.checker

    def set_checker(self, checker: Optional[object]) -> None:
        """线程安全地设置检查器"""
        with self._checker_lock:
            self.checker = checker

    def reset_checker(self) -> None:
        """线程安全地重置检查器状态"""
        with self._checker_lock:
            if self.checker:
                self.checker.reset()

    def get_recognizer(self) -> Optional[object]:
        """线程安全地获取识别器"""
        with self._recognizer_lock:
            return self.recognizer

    def set_recognizer(self, recognizer: Optional[object]) -> None:
        """线程安全地设置识别器"""
        with self._recognizer_lock:
            self.recognizer = recognizer
    
    def reset_recognizer(self) -> None:
        """线程安全地重置识别器状态"""
        with self._recognizer_lock:
            if self.recognizer and hasattr(self.recognizer, 'reset'):
                self.recognizer.reset()

    def get_engine(self) -> Optional[object]:
        """线程安全地获取引擎"""
        with self._engine_lock:
            return self.engine

    def set_engine(self, engine: Optional[object]) -> None:
        """线程安全地设置引擎"""
        with self._engine_lock:
            self.engine = engine

    def quit_engine(self) -> None:
        """线程安全地完全退出引擎"""
        with self._engine_lock:
            if self.engine:
                self.engine.quit()
                self.engine = None
    
    @property
    def side_lock(self) -> str:
        """获取己方颜色锁定: auto / red / black"""
        return self._side_lock

    @side_lock.setter
    def side_lock(self, value: str) -> None:
        """设置己方颜色锁定并持久化"""
        if value in ('auto', 'red', 'black'):
            self._side_lock = value
            self.save_config()

    @property
    def theme(self) -> str:
        """获取当前主题"""
        return self._theme

    @theme.setter
    def theme(self, value: str) -> None:
        """设置当前主题"""
        self._theme = value
        self.save_config()

    @property
    def auto_restart_minutes(self) -> float:
        """定时清理重启间隔（分钟，<=0 表示关闭）"""
        return self._auto_restart_minutes

    @auto_restart_minutes.setter
    def auto_restart_minutes(self, value: float) -> None:
        """设置定时清理重启间隔并持久化"""
        try:
            self._auto_restart_minutes = float(value)
            self.save_config()
        except (TypeError, ValueError):
            pass


# 创建全局上下文实例
_context_instance = None

def get_context():
    """获取全局上下文实例（单例模式）"""
    global _context_instance
    if _context_instance is None:
        _context_instance = ChessContext(platform="TT")  # 默认使用TT平台
    return _context_instance

# 为了向后兼容，保留context变量
context = get_context()


# ---------- 引擎不可恢复时的助手自愈（重启进程） ----------
#
# 2026-12-28 实局现象：助手长时间运行（且经历过引擎崩溃 / 非法局面风暴）后，
# 本进程内再启动 pikafish 子进程会「秒退」（存活约 0.1 s、2–4MB、1 线程、
# exit code=5、无任何输出）；同一时间独立进程拉起引擎则一切正常，重启助手
# 后立刻恢复。说明这是长期运行进程内的存量状态问题，只靠单次重试救不回来。
# 策略：连续多次 start() 失败且本进程曾成功启动过引擎 → 请求界面线程自动重启
# 整个助手进程（复用 MainWindow._auto_restart），并用冷却时间防止重启风暴。

APP_RESTART_COOLDOWN_SEC = 60.0
_app_restart_lock = Lock()
_app_restart_state = {"requested": False, "reason": "", "last_ts": 0.0}


def _restart_marker_path() -> str:
    """记录上次自动重启的时间戳（跨进程冷却，防止新进程立刻再次重启造成循环）。"""
    try:
        return utils.app_data_path("last_app_restart.txt")
    except Exception:
        return ""


def _restart_cooldown_ok(now: float, cooldown: float = APP_RESTART_COOLDOWN_SEC) -> bool:
    last = float(_app_restart_state.get("last_ts") or 0.0)
    if last and now - last < cooldown:
        return False
    try:
        path = _restart_marker_path()
        if path and os.path.exists(path):
            with open(path, "r", encoding="utf-8") as fh:
                file_ts = float((fh.read() or "0").strip() or 0)
            if file_ts and now - file_ts < cooldown:
                return False
    except Exception:
        pass
    return True


def request_app_restart(reason: str, cooldown: float = APP_RESTART_COOLDOWN_SEC) -> bool:
    """登记一次「重启整个助手进程」的请求（线程安全）。返回是否被接受。"""
    now = time.time()
    with _app_restart_lock:
        if _app_restart_state["requested"]:
            return True
        if not _restart_cooldown_ok(now, cooldown):
            return False
        _app_restart_state["requested"] = True
        _app_restart_state["reason"] = reason
        _app_restart_state["last_ts"] = now
    try:
        path = _restart_marker_path()
        if path:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(f"{now:.0f}")
    except Exception:
        pass
    return True


def consume_app_restart_request() -> Optional[str]:
    """界面线程定时调用：取出重启请求原因并清空；没有请求返回 None。"""
    with _app_restart_lock:
        if not _app_restart_state["requested"]:
            return None
        reason = _app_restart_state["reason"] or "自动重启"
        _app_restart_state["requested"] = False
        _app_restart_state["reason"] = ""
        return reason


def reset_app_restart_state_for_tests() -> None:
    """测试用：清空请求状态与冷却计时。"""
    with _app_restart_lock:
        _app_restart_state["requested"] = False
        _app_restart_state["reason"] = ""
        _app_restart_state["last_ts"] = 0.0


# ---------- 与重启看门狗（app/tools/restart_watchdog.py）的握手文件 ----------
#
# 进程被"污染"后自己 spawn 子进程会秒退（exit 5），所以重启不能靠助手自己 Popen；
# 改为写一个信号文件，由助手启动时预先拉起的独立看门狗进程来拉起新助手。

RESTART_REQUEST_FILENAME = "restart_request.txt"


def restart_request_path() -> str:
    """重启信号文件路径（与 restart_watchdog.default_request_path 一致）。"""
    try:
        return utils.app_data_path(RESTART_REQUEST_FILENAME)
    except Exception:
        return ""


def write_restart_request(reason: str) -> bool:
    """写"请重启助手"信号文件。只做文件 I/O，不 spawn 子进程。"""
    path = restart_request_path()
    if not path:
        return False
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(str(reason or "自动重启"))
        return True
    except Exception:
        return False


def clear_restart_request() -> None:
    """启动时清掉上次遗留的信号文件，避免误判。"""
    path = restart_request_path()
    if not path:
        return
    try:
        if os.path.exists(path):
            os.remove(path)
    except Exception:
        pass