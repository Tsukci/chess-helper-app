import os
import queue
import threading
import sys
from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
                             QLabel, QPushButton, QApplication, QSizePolicy,
                             QMenu, QInputDialog, QSlider)
from PySide6.QtCore import Qt, QPoint, QTimer, QEvent, QObject, Signal, QByteArray
import json
import subprocess
from PySide6.QtGui import QFont, QCursor, QPixmap
from pynput import mouse
from app.tools.utils import resource_path
from app.chess.screenshot import ChessCaptureManager
from app.chess.board_locator import BoardLocator
from app.chess.engine import ChessEngine
from app.chess.checker import PositionChecker
from app.chess.history import MoveHistory
from app.chess.message import Message, MessageType
from app.chess.message_bus import message_bus
from app.chess.context import context, consume_app_restart_request, write_restart_request, clear_restart_request
from app.chess.auto_player import AutoPlayer
from app.chess.auto_rematch import RematchController
from app.chess.patrol import PatrolController
from app.chess.kimi import KimiClient, format_balance
from app.ui.board_display import BoardDisplay
from app.themes.theme_manager import ThemeManager

class MainWindow(QMainWindow):
    resume_polling_signal = Signal()  # 定义信号用于在主线程恢复轮询
    kimi_balance_signal = Signal(str, str)  # (按钮文案, 悬停说明)，来自后台余额查询线程


    def __init__(self):
        super().__init__()
        self.setWindowTitle("象棋助手")
        
        # 获取屏幕信息
        screen = QApplication.primaryScreen()
        screen_height = screen.size().height()
        screen_width = screen.size().width()
        
        # 将屏幕尺寸保存到上下文对象中，供其他模块使用
        context.screen_size = (screen_width, screen_height)
        
        # 可用工作区：扣掉顶部工具栏/任务栏之后真正能摆窗口的区域。
        # 用整块屏幕高度算尺寸会让窗口比能显示的地方还高：拖上去标题栏被顶栏挡住，拖下来底部出界。
        avail = screen.availableGeometry().intersected(screen.geometry())
        self._avail_geometry = avail
        avail_height = max(480, avail.height())
        
        # 加载棋盘图片并计算其宽高比
        # 使用存在的图片计算比例，避免因文件缺失导致窗口比例异常
        board_img = QPixmap(resource_path('images', 'media', 'chessboard3.png'))
        if board_img.isNull():
            board_ratio = 1.0
        else:
            board_ratio = board_img.width() / board_img.height()
        
        # 使用可用高度 x 80% x 0.56 作为窗口宽度, 看着更协调些,
        nice_height = int(avail_height * 0.8)
        width = int(nice_height * 0.56)
        
        # 计算棋盘图片在窗口中的实际高度
        board_height = int(width / board_ratio)
        
        # 计算其他UI元素的总高度
        other_heights = (
            100 +  # 顶部文本显示区域
            35 +   # 中间按钮行
            35 +   # 底部控制区域
            30 -   # 布局间距
            11     # 棋盘容器内边距
        )
        
        # 设置窗口高度为棋盘高度加上其他UI元素的高度
        height = board_height + other_heights
        
        # 留出标题栏和边框的高度，保证整个外框能完整放进可用区域
        frame_extra = 56
        max_client_height = max(300, avail_height - frame_extra)
        if height > max_client_height:
            height = max_client_height
            board_height = max(80, height - other_heights)
            width = int(board_height * board_ratio)
        
        print(f"Screen size: {screen_width}x{screen_height}")
        print(f"Work area: {avail.x()},{avail.y()} {avail.width()}x{avail.height()}")
        print(f"Window size: {width}x{height}")
        
        # 不再 setFixedSize：允许拖动窗口边缘自由缩放（之前锁死尺寸，太大时缩不回去）
        self.setMinimumSize(380, 460)
        self.resize(width, height)
        
        # 窗口位置/大小优先用上次保存的，没有就用默认位置（可用区域左上角内缩 20px）
        if not self._restore_window_state():
            self.move(avail.left() + 20, avail.top() + 20)
        
        # 创建中央部件
        central_widget = QWidget()
        central_widget.setObjectName("centralWidget")
        self.setCentralWidget(central_widget)
        
        # 创建主布局
        main_layout = QVBoxLayout(central_widget)
        
        # 计算动态间距 (约为窗口宽度的 1.5%)
        self.spacing_base = max(5, int(width * 0.015))
        self.spacing_tight = max(2, int(self.spacing_base * 0.4))
        
        main_layout.setSpacing(self.spacing_base * 2)  # 垂直间距稍大
        main_layout.setContentsMargins(self.spacing_base, self.spacing_base, self.spacing_base, self.spacing_base)
        
        # 初始化上下文
        context.load_config()
        self.engine_params = context.get_engine_params()
        # 界面只保留 depth 强度调整（不再是 movetime 毫秒模式），运行时配置同步一下
        if self.engine_params.get("goParam") != "depth":
            self.engine_params["goParam"] = "depth"
            context.update_engine_params(self.engine_params)
        
        # 定时清理重启：连轴跑久了内存/线程会涨，隔一段时间自动换一个新进程
        self._auto_restart_timer = QTimer(self)
        self._auto_restart_timer.setSingleShot(True)
        self._auto_restart_timer.timeout.connect(self._auto_restart)
        self._schedule_auto_restart()
        # 独立看门狗：自动重启时由它拉起新助手（本进程可能已无法 spawn 子进程，见 §6.3.1）
        self._watchdog_proc = self._start_watchdog()
        
        # 连接信号与槽
        self.resume_polling_signal.connect(lambda: self.check_platform_change(notify_always=False, schedule_next=True))
        self.kimi_balance_signal.connect(self._apply_kimi_balance)
        
        # 顶部文本显示区域
        self.text_display = QLabel()
        self.text_display.setAlignment(Qt.AlignCenter)
        self.text_display.setFont(QFont("Arial", 18, QFont.Bold))
        self.text_display.setFixedHeight(100)  # 设置固定高度
        self.text_display.setObjectName("textDisplay")
        # 移除内联样式，使用主题样式表
        self.text_display.setStyleSheet("")
        main_layout.addWidget(self.text_display)
        
        # 添加中间按钮行
        middle_buttons_layout = QHBoxLayout()
        middle_buttons_layout.setSpacing(5)
        middle_buttons_layout.setContentsMargins(0, 0, 0, 0)  # 移除底部边距，保持与主布局间距一致
        
        
        # 开始/停止
        self.start_btn = QPushButton("开始")
        self.start_btn.setFixedHeight(35)
        self.start_btn.setFont(QFont("Arial", 13))
        self.start_btn.setObjectName("primary")
        self.start_btn.clicked.connect(self.on_start)
        middle_buttons_layout.addWidget(self.start_btn, 2)

        # 自动走子开关：开启后由助手自动点击游戏棋盘（见 app/chess/auto_player.py）
        self.auto_play_btn = QPushButton("自动走子：关")
        self.auto_play_btn.setCheckable(True)
        self.auto_play_btn.setFixedHeight(35)
        self.auto_play_btn.setFont(QFont("Arial", 11))
        self.auto_play_btn.setObjectName("secondary")
        self.auto_play_btn.setToolTip("开启后，助手会用鼠标自动点击游戏棋盘走出推荐着法（需先开始分析）")
        self.auto_play_btn.clicked.connect(self.on_toggle_auto_play)
        middle_buttons_layout.addWidget(self.auto_play_btn, 1)

        # 巡查开关：棋子长时间无变化时自动排查并尝试自愈（见 app/chess/patrol.py）
        self.patrol_btn = QPushButton("巡查：关")
        self.patrol_btn.setCheckable(True)
        self.patrol_btn.setFixedHeight(35)
        self.patrol_btn.setFont(QFont("Arial", 10))
        self.patrol_btn.setObjectName("secondary")
        self.patrol_btn.setToolTip(
            "开启后：棋子长时间没变化时自动排查原因并自愈——置前被遮挡/最小化的游戏窗口、"
            "处理「比赛已结束」弹框并回大厅点「10分钟」、必要时用 Kimi 兜底、"
            "仍不行就生成 WorkBuddy 工单（需同时开启「自动走子」）"
        )
        self.patrol_btn.clicked.connect(self.on_toggle_patrol)
        self.patrol_btn.setContextMenuPolicy(Qt.CustomContextMenu)
        self.patrol_btn.customContextMenuRequested.connect(self._on_patrol_context_menu)
        middle_buttons_layout.addWidget(self.patrol_btn, 1)

        main_layout.addLayout(middle_buttons_layout)
        
        # 中间棋盘区域（stretch=1：窗口放大/缩小时由棋盘区吸收高度变化）
        self.board_display = BoardDisplay()
        self.board_display.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.board_display.setMinimumHeight(100)
        main_layout.addWidget(self.board_display, 1)
        
        # 底部控制区域
        control_layout = QHBoxLayout()
        control_layout.setSpacing(self.spacing_base)
        control_layout.setContentsMargins(0, 0, 0, 0)  # 移除内边距
        
        # 创建退出按钮
        self.exit_btn = QPushButton("退出")
        self.exit_btn.setFixedHeight(35)
        self.exit_btn.setFont(QFont("Arial", 11))
        self.exit_btn.setObjectName("exitBtn")
        # 移除内联样式，使用主题样式表
        self.exit_btn.setStyleSheet("")
        self.exit_btn.clicked.connect(self.on_exit)
        control_layout.addWidget(self.exit_btn, 1)  # Stretch factor 1
        
        # 手动重新定位（自动定位失败时的兜底）
        self.reposition_btn = QPushButton("定位")
        self.reposition_btn.setFixedHeight(35)
        self.reposition_btn.setFont(QFont("Arial", 11))
        self.reposition_btn.setObjectName("tertiary")
        self.reposition_btn.setToolTip("自动定位失败时，手动点击棋盘左上角与右下角重新定位")
        self.reposition_btn.clicked.connect(self.on_reposition)
        control_layout.addWidget(self.reposition_btn, 1)
        
        # 引擎强度滑条：越往左越快（弱），越往右越厉害，最右边为顶格（8 秒上限）
        # （只调 depth 并把 goParam 强制为 depth；实际耗时换算见悬停提示）
        from app.chess.engine import (SLIDER_MIN_DEPTH, SLIDER_MAX_DEPTH,
                                      clamp_slider_depth)
        param_layout = QHBoxLayout()
        param_layout.setSpacing(self.spacing_tight)

        self.param_fast_label = QLabel("快")
        self.param_fast_label.setFont(QFont("Arial", 9))
        self.param_fast_label.setFixedWidth(16)
        self.param_fast_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.param_fast_label.setObjectName("paramHint")
        param_layout.addWidget(self.param_fast_label)

        raw_depth = self.engine_params.get("depth", "20")
        depth_value = clamp_slider_depth(raw_depth)
        if str(depth_value) != str(raw_depth).strip():
            # 旧配置的 depth 可能在滑条范围外（<13 或 >53，实际都已是 2s/8s 封顶），归一化保存
            self.engine_params["depth"] = str(depth_value)
            self.engine_params["goParam"] = "depth"
            context.update_engine_params(self.engine_params)

        self.param_slider = QSlider(Qt.Horizontal)
        self.param_slider.setObjectName("paramSlider")
        self.param_slider.setRange(SLIDER_MIN_DEPTH, SLIDER_MAX_DEPTH)
        self.param_slider.setSingleStep(1)
        self.param_slider.setPageStep(5)
        self.param_slider.setFixedHeight(35)
        self.param_slider.setMinimumWidth(70)
        self.param_slider.setValue(depth_value)
        self.param_slider.valueChanged.connect(self.on_param_slider_changed)
        param_layout.addWidget(self.param_slider, 1)

        self.param_label = QLabel(str(depth_value))
        self.param_label.setAlignment(Qt.AlignCenter)
        self.param_label.setFixedHeight(35)
        self.param_label.setFixedWidth(30)
        self.param_label.setObjectName("paramLabel")
        # 移除内联样式，使用主题样式表
        self.param_label.setStyleSheet("")
        param_layout.addWidget(self.param_label)

        self.param_strong_label = QLabel("强")
        self.param_strong_label.setFont(QFont("Arial", 9))
        self.param_strong_label.setFixedWidth(16)
        self.param_strong_label.setAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.param_strong_label.setObjectName("paramHint")
        param_layout.addWidget(self.param_strong_label)

        self._update_param_hint()
        control_layout.addLayout(param_layout, 3)  # Stretch factor 3

        # Kimi 余额（后台异步查询，不阻塞界面；点击可手动刷新）
        self.kimi_balance_btn = QPushButton("Kimi --")
        self.kimi_balance_btn.setFixedHeight(35)
        self.kimi_balance_btn.setFont(QFont("Arial", 9))
        self.kimi_balance_btn.setObjectName("tertiary")
        self.kimi_balance_btn.setStyleSheet("")
        self.kimi_balance_btn.setToolTip("Kimi 账户余额（点击刷新）")
        self.kimi_balance_btn.clicked.connect(lambda: self._refresh_kimi_balance(manual=True))
        control_layout.addWidget(self.kimi_balance_btn, 2)
        self._kimi_balance_running = False
        main_layout.addLayout(control_layout)
        
        # 初始化UI消息队列和定时器（保持一直运行）
        self.ui_message_queue = queue.Queue()
        # 设置全局消息总线
        message_bus.set_ui_queue(self.ui_message_queue)
        self.check_timer = QTimer()
        self.check_timer.timeout.connect(self.check_queue)
        self.check_timer.start(100)  # 100ms间隔，性能开销极小

        # 初始化线程和队列
        self.capture_thread = None
        # 初始化截图管理器
        self.capture_manager = ChessCaptureManager()
        # 初始化手动定位器
        self.manual_positioner = ManualPositioner(self)

        # 初始化状态
        self.is_running = False
        self.is_stopping = False  # 添加停止标志，防止手动停止与自动停止冲突
        self.lines = ["", "", ""]
        # 最近一次识别到的棋盘局面（自动走子点击前校验推荐是否过期）
        self._latest_board_array = None
        self.update_text("等待获取棋局...", MessageType.STATUS)

        # 应用当前主题
        ThemeManager.apply_theme(context.theme)

        # 初始化状态
        self.last_detected_platform = None

        # 初始化平台检测器
        self.platform_detector = BoardLocator(context)

        # 自动走子模式（默认关闭；开关状态持久化到配置 auto_play）
        self.auto_player = AutoPlayer(
            enabled=bool(getattr(context, "auto_play", False)),
            active_check=lambda: self.is_running,
            board_provider=self._auto_play_latest_board,
            region_provider=self._auto_play_board_region,
            board_coords_provider=lambda: context.board_coords,
            game_titles_provider=self._auto_play_game_titles,
            notify=self._auto_play_notify,
        )
        self.auto_play_btn.setChecked(bool(getattr(context, "auto_play", False)))
        self._refresh_auto_play_btn()

        # 自动续局：结算画面自动点击「再来一局」，无需人工点击即可连续对局
        # （跟随「自动走子」开关：自动走子开 = 自动走子 + 自动续局）
        self.rematch = RematchController(
            enabled_check=lambda: self.is_running and bool(getattr(context, "auto_play", False)),
            active_check=lambda: self.is_running,
            window_provider=lambda: self.platform_detector.find_game_window(context.platform),
            game_titles_provider=self._auto_play_game_titles,
            notify=self._auto_play_notify,
        )
        # 应用内巡查：棋子长时间无变化时按 L1→L4 阶梯自愈（详见 app/chess/patrol.py）
        self.patrol = PatrolController(
            enabled_check=lambda: bool(getattr(context, "auto_patrol", False)),
            active_check=lambda: self.is_running,
            auto_play_check=lambda: bool(getattr(context, "auto_play", False)),
            window_provider=lambda: self.platform_detector.find_game_window(context.platform),
            game_titles_provider=self._auto_play_game_titles,
            kimi_usage_path=self._patrol_usage_path(),
            notify=self._patrol_notify,
            interval_provider=lambda: float(getattr(context, "patrol_interval_sec", 75.0) or 75.0),
        )
        try:
            self.patrol._on_kimi_call = self._refresh_kimi_balance
        except Exception:
            pass
        self.patrol_btn.setChecked(bool(getattr(context, "auto_patrol", False)))
        self._refresh_patrol_btn()
        self._update_patrol_tooltip()
        self._patrol_stop_event = threading.Event()
        self._patrol_thread = threading.Thread(
            target=self._patrol_loop, name="patrol", daemon=True
        )
        self._patrol_thread.start()

        self._rematch_stop_event = threading.Event()
        self._rematch_thread = threading.Thread(
            target=self._rematch_loop, name="auto-rematch", daemon=True
        )
        self._rematch_thread.start()

        # Kimi 余额：启动后异步查一次，之后每 15 分钟刷新；点击余额也可手动刷新
        self._kimi_balance_timer = QTimer(self)
        self._kimi_balance_timer.timeout.connect(lambda: self._refresh_kimi_balance())
        self._kimi_balance_timer.start(15 * 60 * 1000)
        QTimer.singleShot(1200, self._refresh_kimi_balance)

        # 启动时执行一次平台检测（延迟执行以确保窗口完全加载），并强制显示结果，未检测到则开启轮询
        QTimer.singleShot(100, lambda: self.check_platform_change(notify_always=True, schedule_next=True))
        # 检测到游戏窗口后自动开始分析，免去每次手动点开始
        QTimer.singleShot(1500, self._auto_start_if_game_present)

    def _auto_start_if_game_present(self):
        if self.is_running:
            return
        try:
            if self.platform_detector.find_game_window(context.platform):
                self.on_start()
        except Exception:
            pass

    def check_platform_change(self, notify_always=False, schedule_next=False):
        """
        检测当前运行的游戏平台并自动切换
        Args:
            notify_always: 是否即使平台未变化也显示通知
            schedule_next: 如果未检测到，是否调度下一次检测（2秒后）
        """
        print(f"DEBUG: check_platform_change is_running={self.is_running}, schedule_next={schedule_next}")
        try:
            # 1. 尝试查找当前平台窗口
            current_found = self.platform_detector.find_game_window(context.platform)
            
            result = current_found
            
            if result:
                detected_platform = result['platform']
                platform_display_name = result.get('platform_name', detected_platform)
                
                # 更新最后检测到的平台状态
                self.last_detected_platform = detected_platform

                # 如果检测到的平台与当前上下文不一致，则切换
                if detected_platform != context.platform:
                    print(f"Auto-switch platform: {context.platform} -> {detected_platform}")
                    context.set_platform(detected_platform)
                    self.update_text(f"自动切换到游戏: {platform_display_name}", MessageType.STATUS)
                else:
                     # 即使未变化，也显示当前检测到的平台（因为可能是启动时的确认，或者是轮询成功的通知）
                     self.update_text(f"检测到游戏: {platform_display_name}", MessageType.STATUS)
            else:
                # 情况1: 之前检测到了游戏，现在没了 -> 游戏被关闭
                if self.last_detected_platform is not None:
                     self.update_text("游戏窗口已关闭，等待重新启动...", MessageType.ERROR)
                     self.last_detected_platform = None
                
                # 情况2: 强制通知（如启动时或点击开始时）
                elif notify_always:
                    self.update_text("未检测到象棋游戏窗口", MessageType.ERROR)
                    if schedule_next:
                         print("未检测到象棋游戏窗口，2秒后重试...")
                
            # 只要不是正在运行状态，且要求调度，就继续轮询（允许用户先开一个游戏再换另一个）
            if schedule_next and not self.is_running:
                QTimer.singleShot(2000, lambda: self.check_platform_change(notify_always=False, schedule_next=True))
                    
        except Exception as e:
            print(f"自动检测平台失败: {e}")

    
    def _update_param_hint(self):
        """悬停提示：滑条方向语义 + 当前档位实际对应的思考时间。"""
        try:
            from app.chess.engine import describe_strength_slider
            hint = describe_strength_slider(context.get_engine_params())
            for w in (getattr(self, "param_slider", None),
                      getattr(self, "param_label", None),
                      getattr(self, "param_fast_label", None),
                      getattr(self, "param_strong_label", None)):
                if w is not None:
                    w.setToolTip(hint)
        except Exception:
            pass

    def on_param_slider_changed(self, value):
        """强度滑条：越往左越快（弱），越往右越厉害，最右为顶格（8 秒上限）。"""
        from app.chess.engine import clamp_slider_depth
        depth_value = clamp_slider_depth(value)
        if depth_value != value:
            self.param_slider.blockSignals(True)
            self.param_slider.setValue(depth_value)
            self.param_slider.blockSignals(False)
        self.param_label.setText(str(depth_value))
        engine_params = context.get_engine_params()
        if (engine_params.get("depth") != str(depth_value)
                or engine_params.get("goParam") != "depth"):
            engine_params["depth"] = str(depth_value)
            engine_params["goParam"] = "depth"
            context.update_engine_params(engine_params)
        self._update_param_hint()

    # ---------- 自动走子（自动点击棋盘） ----------

    def _refresh_auto_play_btn(self):
        on = bool(self.auto_play_btn.isChecked())
        self.auto_play_btn.setText("自动走子：开" if on else "自动走子：关")
        font = self.auto_play_btn.font()
        font.setBold(on)
        self.auto_play_btn.setFont(font)

    def on_toggle_auto_play(self):
        enabled = bool(self.auto_play_btn.isChecked())
        context.auto_play = enabled  # 持久化到运行时配置，下次启动保持
        self.auto_player.set_enabled(enabled)
        self._refresh_auto_play_btn()
        self.update_text("自动走子已开启" if enabled else "自动走子已关闭", MessageType.STATUS)
        print(f"自动走子: {'开启' if enabled else '关闭'}", flush=True)

    def _auto_play_latest_board(self):
        # 优先用处理器里的「原始识别稳定画面」（不受 checker 是否已接受该帧影响）：
        # 强制同步把误认局面锁进 checker 后，真实画面恢复也能被自动走子复核出来。
        try:
            from app.chess.processor import get_stable_board_state
            st = get_stable_board_state()
            if st.get("board") is not None and st.get("fresh"):
                return [row[:] for row in st["board"]]
        except Exception:
            pass
        b = self._latest_board_array
        return [row[:] for row in b] if b else None

    def _auto_play_board_region(self):
        """当前棋盘区域（与截图用同一个 locator，保证点击坐标和识别坐标一致）"""
        locator = getattr(self.capture_manager, "board_locator", None) or self.platform_detector
        return locator.resolve_current_board_region()

    def _auto_play_game_titles(self):
        titles = getattr(self.platform_detector, "game_titles", {}) or {}
        return list(titles.get(context.platform, []))

    def _auto_play_notify(self, text):
        try:
            self.patrol.note_event(text)
        except Exception:
            pass
        message_bus.publish(Message(MessageType.STATUS, text))

    # ---------- 应用内巡查 ----------

    def _patrol_usage_path(self):
        try:
            from app.tools.utils import app_data_path
            return app_data_path("patrol_kimi_usage.json")
        except Exception:
            return None

    def _refresh_patrol_btn(self):
        on = bool(self.patrol_btn.isChecked())
        self.patrol_btn.setText("巡查：开" if on else "巡查：关")
        font = self.patrol_btn.font()
        font.setBold(on)
        self.patrol_btn.setFont(font)

    def on_toggle_patrol(self):
        enabled = bool(self.patrol_btn.isChecked())
        context.auto_patrol = enabled  # 持久化到运行时配置，下次启动保持
        self._refresh_patrol_btn()
        if enabled and not bool(getattr(context, "auto_play", False)):
            self.update_text("巡查已开启（需同时开启「自动走子」才生效）", MessageType.STATUS)
        else:
            self.update_text("巡查已开启" if enabled else "巡查已关闭", MessageType.STATUS)
        print(f"巡查: {'开启' if enabled else '关闭'}", flush=True)

    def _update_patrol_tooltip(self):
        try:
            sec = int(round(float(getattr(context, "patrol_interval_sec", 75.0) or 75.0)))
        except Exception:
            sec = 75
        self.patrol_btn.setToolTip(
            f"开启后：棋子 {sec} 秒无变化即开始排查并自愈——置前被遮挡/最小化的游戏窗口、"
            "处理「比赛已结束」弹框并回大厅点「10分钟」、必要时 Kimi 兜底、仍不行生成 WorkBuddy 工单；"
            "需同时开启「自动走子」。右键可调整巡查间隔。"
        )

    def _on_patrol_context_menu(self, pos):
        menu = QMenu(self)
        try:
            cur = int(round(float(getattr(context, "patrol_interval_sec", 75.0) or 75.0)))
        except Exception:
            cur = 75
        for sec in (30, 60, 120, 300):
            act = menu.addAction(f"{sec} 秒" + ("（当前）" if cur == sec else ""))
            act.triggered.connect(lambda checked=False, s=sec: self._set_patrol_interval(s))
        menu.addSeparator()
        custom = menu.addAction("自定义…")
        custom.triggered.connect(self._ask_patrol_interval)
        menu.exec(self.patrol_btn.mapToGlobal(pos))

    def _ask_patrol_interval(self):
        try:
            cur = int(round(float(getattr(context, "patrol_interval_sec", 75.0) or 75.0)))
        except Exception:
            cur = 75
        val, ok = QInputDialog.getInt(
            self, "巡查间隔", "棋子多久没变化开始排查（秒）：", cur, 10, 3600, 5
        )
        if ok:
            self._set_patrol_interval(val)

    def _set_patrol_interval(self, seconds):
        try:
            sec = int(seconds)
        except (TypeError, ValueError):
            return
        context.patrol_interval_sec = sec
        try:
            self.patrol.set_interval(sec)
        except Exception:
            pass
        self._update_patrol_tooltip()
        p = self.patrol
        self.update_text(
            f"巡查间隔已设为 {sec} 秒（L2 {int(p.HARD_STALL_SEC)}s / Kimi {int(p.KIMI_MIN_STALL_SEC)}s / 工单 {int(p.TICKET_AFTER_SEC)}s）",
            MessageType.STATUS,
        )
        print(f"巡查间隔: {sec} 秒", flush=True)

    def _patrol_notify(self, text):
        try:
            message_bus.publish(Message(MessageType.STATUS, str(text)))
        except Exception:
            pass

    def _patrol_loop(self):
        """后台线程：每 2 秒让巡查状态机检查一次（平时只做一次内存比较）。"""
        while not self._patrol_stop_event.is_set():
            try:
                self.patrol.tick()
            except Exception as e:
                print(f"巡查检查失败: {e}", flush=True)
            self._patrol_stop_event.wait(2.0)

    # ---------- Kimi 余额显示 ----------

    def _refresh_kimi_balance(self, manual=False):
        """后台线程查询 Kimi 余额（余额接口免费），通过信号回主线程更新按钮文案。"""
        if getattr(self, "_kimi_balance_running", False):
            return
        self._kimi_balance_running = True
        win = self

        def worker():
            text, tip = "Kimi --", "Kimi 账户余额"
            try:
                client = KimiClient(timeout=8.0)
                if not client.configured:
                    text, tip = "Kimi 未配置", "未检测到环境变量 MOONSHOT_API_KEY，无法查询 Kimi 余额"
                else:
                    info = client.balance()
                    text = f"Kimi {format_balance(info)}"
                    tip = (
                        f"Kimi 可用余额 {format_balance(info)}"
                        f"（代金券 ¥{float(info.get('voucher', 0.0)):.2f} / 现金 ¥{float(info.get('cash', 0.0)):.2f}）"
                        "，点击刷新"
                    )
            except Exception as e:
                tip = f"Kimi 余额查询失败: {e}（点击重试）"
            finally:
                win._kimi_balance_running = False
            try:
                win.kimi_balance_signal.emit(text, tip)
            except Exception:
                pass

        threading.Thread(target=worker, name="kimi-balance", daemon=True).start()

    def _apply_kimi_balance(self, text, tip):
        try:
            self.kimi_balance_btn.setText(str(text))
            self.kimi_balance_btn.setToolTip(str(tip))
        except Exception:
            pass

    def _rematch_loop(self):
        """后台线程：每 1 秒检查一次是否出现「再来一局」按钮（模板匹配较重，不占 UI 线程）。"""
        while not self._rematch_stop_event.is_set():
            try:
                clicked = self.rematch.tick()
                if clicked:
                    # 续局/关弹窗/段位返回等点击都属于「有进展」，刷新巡查停滞计时
                    self.patrol.note_activity("自动续局点击")
            except Exception as e:
                print(f"自动续局检查失败: {e}", flush=True)
            self._rematch_stop_event.wait(1.0)

    def on_start(self):
        """开始/停止按钮事件"""
        if not self.is_running:
            # 点击开始时，再次确认一下平台并显示结果 (不需要轮询)
            self.check_platform_change(notify_always=True, schedule_next=False)
            
            self.is_running = True
            self.start_btn.setText("停止")
            self.create_queue()
        else:
            self.on_stop()
 
    def on_stop(self):
        """停止事件"""
        if self.is_stopping: 
            return
        self.is_stopping = True
        # 立即更新UI状态
        self.is_running = False
        self.start_btn.setText("开始")
        self.auto_player.cancel_pending()  # 停止后不再自动点击
        self.rematch.reset()  # 停止后不再自动续局
        
        # 清空界面状态
        self.board_display.clear_board()
        self.lines[2] = "" # 确保清除着法缓存
        self.update_text("点击开始，为你推荐最佳着法~", MessageType.STATUS)
        
        # 异步执行停止操作，避免阻塞UI
        def stop_worker():
            try:
                # 只停止非Qt对象
                if self.capture_manager is not None:
                    self.capture_manager.stop_capture()  # 停止截图和工作线程
                context.quit_engine()  # 线程安全地退出引擎
                context.reset_checker() # 线程安全地重置检查器
                context.history.clear()  # 停止时清空历史
            except Exception as e:
                print(f"停止操作失败: {e}")
            finally:
                self.is_stopping = False
                # 停止完成后，通过信号触发主线程恢复平台轮询检测
                print("停止完成，正在恢复平台轮询...")
                self.resume_polling_signal.emit()
        
        # 在后台线程中执行停止操作
        import threading
        stop_thread = threading.Thread(target=stop_worker, daemon=True)
        stop_thread.start() 
        
    def create_queue(self):
        """创建队列和启动分析线程"""
        # 异步执行所有耗时操作，避免阻塞UI
        def start_worker():
            try:
                # 强制停止旧实例，确保消息订阅被清理
                if self.capture_manager is not None:
                    self.capture_manager.stop_capture()  # 调用截图模块的方法停止
                    self.capture_manager = None

                # 关键：每次都new新的ChessCaptureManager，保证识别线程能重启
                self.capture_manager = ChessCaptureManager()
                self.capture_manager.start_capture()
                
                # 启动引擎
                context.set_engine(ChessEngine())
                if context.engine.start():
                    print("引擎已启动")
                else:
                    print("引擎启动失败")
                
                # 初始化局面检查器和历史记录
                context.set_checker(PositionChecker())
                context.history = MoveHistory()
                
                # 执行主处理流程（阻塞调用）
                self.capture_manager.main_process_flow()
            except Exception as e:
                print(f"开始操作发生错误: {e}")
        
        # 在后台线程中执行所有操作
        start_thread = threading.Thread(target=start_worker, daemon=True)
        start_thread.start()

    def check_queue(self):
        """检查结果队列"""
        # 引擎在本进程中持续启动失败（子进程秒退）时的自愈：重启整个助手进程
        try:
            restart_reason = consume_app_restart_request()
        except Exception:
            restart_reason = None
        if restart_reason:
            print(f"引擎无法恢复（{restart_reason}），自动重启助手", flush=True)
            self._auto_restart(restart_reason)
            return

        if not self.ui_message_queue.empty():
            result = self.ui_message_queue.get()

            if isinstance(result, Message):
                if result.type == MessageType.STOP:
                    if not self.is_stopping:  # 防止手动停止与自动停止冲突
                        self.on_stop()
                    return
                if result.type == MessageType.CHANGE:
                    self.rematch.note_game_active()
                    self.board_display.update_board(
                        result.kwargs['array'], 
                        step_info=result.kwargs.get('step_info')
                    )
                    arr = result.kwargs.get('array')
                    self._latest_board_array = [row[:] for row in arr] if arr else None
                    try:
                        self.patrol.note_board(arr)
                    except Exception:
                        pass
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.PIECES:
                    # 更新棋子位置
                    self.rematch.note_game_active()
                    arr = result.kwargs['array']
                    self.board_display.update_pieces(arr)
                    self._latest_board_array = [row[:] for row in arr] if arr else None
                    try:
                        self.patrol.note_board(arr)
                    except Exception:
                        pass
                elif result.type == MessageType.MOVE_CODE:
                    # 更新着法箭头
                    self.board_display.update_arrow(result.content, result.kwargs['is_red'])
                    # 自动走子：仅在开启时点击主推荐着法；处理器附带的局面快照用于过期校验
                    expected_board = result.kwargs.get('board_array')
                    if expected_board is not None:
                        self._latest_board_array = [row[:] for row in expected_board]
                    try:
                        self.auto_player.submit(
                            result.content,
                            result.kwargs.get('is_red', True),
                            expected_board or self._latest_board_array,
                            auto_execute=result.kwargs.get('auto_execute', True),
                            difficulty=result.kwargs.get('difficulty'),
                            confirm_sec=result.kwargs.get('confirm_sec', 0.0),
                        )
                    except Exception as e:
                        print(f"自动走子提交失败: {e}", flush=True)
                elif result.type == MessageType.MOVE_TEXT:
                    # 显示着法文本
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.STATUS:
                    # 显示状态消息
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.ERROR:
                    # 显示错误消息
                    self.update_text(result.content, result.type)
                elif result.type == MessageType.NON_GAME_SCREEN:
                    # 非棋局画面：清空棋盘并显示提示
                    self.board_display.clear_board()
                    self.update_text(result.content, MessageType.STATUS)
    
    def close_queue(self):
        """销毁截图线程"""
        if self.capture_manager is not None:
            self.capture_manager.stop_capture()  # 停止截图和工作线程

    def update_text(self, text, message_type=None):
        """
        更新显示文本
        Args:
            text: 要显示的文本内容
            message_type: 消息类型，用于确定显示颜色和样式
        """
        # 定义不同消息类型的颜色和样式
        message_styles = {
            MessageType.MOVE_TEXT: {
                'color': '#2C3E50',  # 深蓝灰色，更易读
                'font_size': '45pt',
                'is_move': True
            },
            MessageType.STATUS: {
                'color': '#3498DB',  # 明亮蓝色
                'font_size': '18pt',
                'is_move': False
            },
            MessageType.ERROR: {
                'color': '#E74C3C',  # 明亮红色
                'font_size': '18pt',
                'is_move': False
            },
            MessageType.CHANGE: {
                'color': '#27AE60',  # 明亮绿色
                'font_size': '18pt',
                'is_move': False
            }
        }
        
        # 默认样式
        default_style = {
            'color': '#3498DB',  # 明亮蓝色
            'font_size': '18pt',
            'is_move': False
        }
        
        # 获取样式配置
        style = message_styles.get(message_type, default_style)
        
        # 处理多行文本
        lines = text.split('\n') if '\n' in text else [text]
        
        # 限制最多显示2行
        if len(lines) > 2:
            lines = lines[:2]
        
        # 根据消息类型更新显示内容
        if style['is_move']:
            # 着法消息：显示在第3行（大字体）
            self.lines = ["", "", lines[0]]
        else:
            # 状态消息：显示在第1行和第2行
            if len(lines) == 1:
                self.lines = [lines[0], "", self.lines[2]]  # 保留第3行的着法
            else:
                self.lines = [lines[0], lines[1], ""] 
        
        # 生成HTML显示文本
        display_text = ""
        for i, line in enumerate(self.lines):
            if i == 0 and line:  # 第1行
                display_text += f'<span style="color: {style["color"]}; font-size: {style["font_size"]}; line-height: 1;">{line}</span><br>'
            elif i == 1 and line:  # 第2行
                display_text += f'<span style="color: {style["color"]}; font-size: {style["font_size"]}; line-height: 1;">{line}</span><br>'
            elif i == 2 and line:  # 第3行（着法）
                display_text += f'<span style="font-family: \'Songti SC\', \'SimSun\', \'STSong\', serif; font-weight: bold; font-size: 45pt; line-height: 1;">{line}</span>'
        
        self.text_display.setText(display_text)

    
    def create_position_dot(self, is_temp=False, x=None, y=None):
        """
        创建定位点
        Args:
            is_temp: 是否为临时定位点（跟随光标）
            x, y: 指定位置坐标（如果为None且is_temp=False，则从配置读取）
        """
        if self.position_dot:
            # 移除事件过滤器（如果存在）
            if hasattr(self.position_dot, 'removeEventFilter'):
                self.position_dot.removeEventFilter(self)
            self.position_dot.close()
            self.position_dot = None
        
        # 创建定位点
        self.position_dot = QLabel(None)
        
        # 设置窗口标志
        if is_temp:
            # 临时定位点：增强的窗口标志
            self.position_dot.setWindowFlags(
                Qt.FramelessWindowHint | 
                Qt.WindowStaysOnTopHint | 
                Qt.Tool |
                Qt.X11BypassWindowManagerHint |  # 绕过窗口管理器
                Qt.NoDropShadowWindowHint
            )
            self.position_dot.setAttribute(Qt.WA_ShowWithoutActivating)  # 显示但不激活
            # 标记为临时定位点
            self.position_dot.setProperty("is_temp", True)
            # 安装事件过滤器
            self.position_dot.installEventFilter(self)
        else:
            # 正常定位点：基本窗口标志
            self.position_dot.setWindowFlags(
                Qt.FramelessWindowHint | 
                Qt.WindowStaysOnTopHint | 
                Qt.Tool |
                Qt.NoDropShadowWindowHint
            )
        
        # 通用属性设置
        self.position_dot.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.position_dot.setAttribute(Qt.WA_TranslucentBackground)
        
        # 加载定位点图片
        pixmap = QPixmap(resource_path('images', 'dingwei.png'))
        scaled_pixmap = pixmap.scaledToHeight(25, Qt.SmoothTransformation)
        width = scaled_pixmap.width()
        height = scaled_pixmap.height()
        
        # 确定位置
        if is_temp:
            # 临时定位点：跟随光标
            cursor_pos = QCursor.pos()
            window_x = cursor_pos.x() - width/2
            window_y = cursor_pos.y() - height/2
        elif x is not None and y is not None:
            # 指定坐标
            window_x = x - width/2
            window_y = y - height/2
        else:
            # 从配置读取坐标
            try:
                platform = context.get_platform(context.platform)
                board_region = platform.regions.get("board")
                
                if not board_region or 'left' not in board_region or 'top' not in board_region:
                    print("棋盘区域配置无效，无法创建定位点")
                    return
                    
                x = board_region['left']
                y = board_region['top']
                window_x = x - width/2
                window_y = y - height/2
            except Exception as e:
                print(f"创建定位点失败: {e}")
                # 如果创建失败，尝试创建临时定位点
                self.create_position_dot(is_temp=True)
                return
        
        # 设置位置和显示
        self.position_dot.setGeometry(window_x, window_y, width, height)
        self.position_dot.setStyleSheet("background: transparent;")
        self.position_dot.setPixmap(scaled_pixmap)
        self.position_dot.show()
        self.position_dot.raise_()
        
        # 临时定位点的特殊处理
        if is_temp:
            # 强制保持在最前面
            self.position_dot.setWindowState(Qt.WindowActive)
        elif self.follow_cursor:
            # 正常定位点：如果启用了光标跟踪
            self.start_cursor_tracking()

    # 定位点相关方法已移至ManualPositioner类中
    
    def on_reposition(self):
        """处理重新定位选项"""
        # 手动定位前先停止当前运行的任务
        if self.is_running:
            self.on_stop()
            self.is_running = False
            self.start_btn.setText("开始")
        
        # 使用手动定位器开始定位
        self.manual_positioner.start_positioning()
    
    
    def event(self, event):
        """处理自定义事件"""
        if event.type() == CONFIRM_POSITION_EVENT and hasattr(self, 'cursor_pos_clicked'):
            # 从保存的属性获取光标位置
            cursor_pos = self.cursor_pos_clicked
            # 执行确认操作
            self.manual_positioner.confirm_position(cursor_pos)
            # 删除临时属性
            delattr(self, 'cursor_pos_clicked')
            return True
        elif event.type() == CANCEL_POSITION_EVENT:
            # 取消定位事件
            self.manual_positioner.cancel_positioning()
            return True
        return super().event(event)

    # ---------- 定时清理重启 ----------

    def _schedule_auto_restart(self):
        """按配置的间隔（分钟，<=0 关闭）安排下一次自动重启。"""
        minutes = getattr(context, 'auto_restart_minutes', 30) or 0
        try:
            minutes = float(minutes)
        except (TypeError, ValueError):
            minutes = 30.0
        if minutes > 0:
            self._auto_restart_timer.start(max(1000, int(minutes * 60 * 1000)))
            print(f"定时清理重启: {minutes:g} 分钟后自动重启", flush=True)

    def _start_watchdog(self):
        """拉起独立的看门狗进程（app/tools/restart_watchdog.py）。

        看门狗在助手正常启动时创建，重启时负责 spawn 新助手：当助手进程进入
        「子进程秒退（exit code=5）」状态后，自己 Popen 任何子进程都会立刻死掉，
        只有独立进程才能可靠地拉起新助手（见 docs/AI_HANDOFF.md §6.3.1）。
        """
        try:
            clear_restart_request()  # 清掉上次遗留的信号文件
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            script = os.path.join(root, "app", "tools", "restart_watchdog.py")
            if not os.path.exists(script):
                return None
            scripts_dir = os.path.join(root, ".venv", "Scripts")
            python_exe = os.path.join(scripts_dir, "pythonw.exe")
            if not os.path.exists(python_exe):
                python_exe = os.path.join(scripts_dir, "python.exe")
            if not os.path.exists(python_exe):
                python_exe = sys.executable
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            proc = subprocess.Popen(
                [python_exe, "-u", script, "--pid", str(os.getpid())],
                cwd=root, creationflags=flags, close_fds=True,
            )
            print(f"看门狗已启动 pid={proc.pid}", flush=True)
            return proc
        except Exception as e:
            print(f"看门狗启动失败: {e}", flush=True)
            return None

    def _auto_restart(self, reason: str = "定时清理"):
        """拉起一个新进程，再让当前进程正常退出（定时清理 / 引擎不可恢复自愈共用）。

        首选通过看门狗进程重启：当本进程进入「子进程秒退」状态后（见 §6.3.1），
        自己 Popen 的任何子进程都会瞬间死掉（exit code=5），只有独立的看门狗
        才能成功拉起新助手；看门狗不在时退回自己 Popen。
        """
        from app.tools.single_instance import release_instance_lock, acquire_instance_lock
        # 单实例锁：新进程启动时也会抢同一把锁，必须先释放；若拉起失败再抢回来
        release_instance_lock()

        # 1) 看门狗路径：只写信号文件，由独立进程拉起新助手（坏进程状态下也能用）
        try:
            watchdog = getattr(self, "_watchdog_proc", None)
            watchdog_alive = watchdog is not None and watchdog.poll() is None
        except Exception:
            watchdog_alive = False
        if watchdog_alive and write_restart_request(reason):
            print(f"自动重启({reason})：已通知看门狗拉起新进程，旧进程退出", flush=True)
            self.on_exit()
            return

        # 2) 兜底：自己 Popen（看门狗未运行或写信号失败时）
        try:
            script = os.path.abspath(sys.argv[0])
            root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            venv_python = os.path.join(root, ".venv", "Scripts", "python.exe")
            python_exe = venv_python if os.path.exists(venv_python) else sys.executable
            args = [python_exe, "-u", script] + sys.argv[1:]
            flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
            subprocess.Popen(args, cwd=root, creationflags=flags, close_fds=True)
            print(f"自动重启({reason})：已拉起新进程，旧进程退出", flush=True)
        except Exception as e:
            acquire_instance_lock()
            print(f"自动重启失败({reason}): {e}", flush=True)
            return
        self.on_exit()

    # ---------- 窗口几何：记忆上次位置/大小，并防止被顶部工具栏挡住 ----------

    def _window_state_path(self):
        from app.tools.utils import app_data_path
        return app_data_path("window_state.json")

    def _restore_window_state(self):
        """读取上次保存的位置和大小并恢复；没有记录或恢复失败返回 False。"""
        try:
            path = self._window_state_path()
            if not os.path.exists(path):
                return False
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f) or {}
            geom_b64 = data.get("geometry")
            if not geom_b64:
                return False
            if not self.restoreGeometry(QByteArray.fromBase64(str(geom_b64).encode("ascii"))):
                return False
            self._clamp_to_screen()
            return True
        except Exception as e:
            print(f"恢复窗口位置失败: {e}")
            return False

    def _save_window_state(self):
        """保存当前窗口的位置和大小，下次启动沿用。"""
        try:
            path = self._window_state_path()
            os.makedirs(os.path.dirname(path), exist_ok=True)
            data = {}
            if os.path.exists(path):
                try:
                    with open(path, "r", encoding="utf-8") as f:
                        data = json.load(f) or {}
                except Exception:
                    data = {}
            data["geometry"] = bytes(self.saveGeometry().toBase64()).decode("ascii")
            tmp_path = path + ".tmp"
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(data, f, ensure_ascii=False)
            os.replace(tmp_path, path)
        except Exception as e:
            print(f"保存窗口位置失败: {e}")

    def _clamp_to_screen(self):
        """把窗口拉回可用区域内：标题栏不能到顶部工具栏下面，窗口也不能整个跑出屏幕。"""
        avail = getattr(self, "_avail_geometry", None)
        if avail is None:
            return
        fg = self.frameGeometry()
        if fg.width() <= 0 or fg.height() <= 0:
            return
        keep = 100  # 至少留 100px 在屏幕可见范围内，保证还能抓到窗口
        x = fg.left()
        y = fg.top()
        y = max(y, avail.top())
        y = min(y, avail.bottom() - keep)
        x = max(x, avail.left() - fg.width() + keep)
        x = min(x, avail.right() - keep)
        if x != fg.left() or y != fg.top():
            self.move(self.x() + (x - fg.left()), self.y() + (y - fg.top()))

    def moveEvent(self, event):
        super().moveEvent(event)
        # 拖动时不允许标题栏钻到顶部工具栏下面（它置顶显示，盖住后标题栏就再也点不到了）
        if getattr(self, "_geom_snap_guard", False):
            return
        avail = getattr(self, "_avail_geometry", None)
        if avail is None:
            return
        if self.y() < avail.top():
            self._geom_snap_guard = True
            try:
                self.move(self.x(), avail.top())
            finally:
                self._geom_snap_guard = False

    def on_exit(self):
        """优雅安全规范地退出程序"""
        # 停止所有线程和监听器
        if hasattr(self, 'manual_positioner'):
            self.manual_positioner.cleanup()
        self.auto_player.shutdown()  # 停止自动走子后台线程，避免退出过程中再点击
        self._rematch_stop_event.set()  # 停止自动续局检查线程
        try:
            self._patrol_stop_event.set()  # 停止巡查线程
        except Exception:
            pass

        self.close_queue()
        
        # 完全退出引擎
        context.quit_engine()
        
        # 保存配置
        self._save_window_state()
        context.save_config()
        
        # 优雅退出
        QApplication.quit()

    def closeEvent(self, event):
        """窗口关闭时处理"""
        # 停止所有线程和监听器
        if hasattr(self, 'manual_positioner'):
            self.manual_positioner.cleanup()
        self.auto_player.shutdown()
        try:
            self._rematch_stop_event.set()
        except Exception:
            pass
        try:
            self._patrol_stop_event.set()
        except Exception:
            pass
        self.close_queue()
        
        # 完全退出引擎
        context.quit_engine()
        
        # 记住当前窗口位置和大小
        self._save_window_state()
        # 关闭窗口（右上角 X）也保存配置，保持与“退出”按钮一致
        try:
            context.save_config()
        except Exception as e:
            print(f"保存配置失败: {e}")
        
        super().closeEvent(event)

def main():
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec()) 


# 定义一个自定义覆盖层类，直接处理鼠标事件
class OverlayWidget(QWidget):
    def __init__(self, parent=None, callback=None):
        super().__init__(parent)
        self.setAttribute(Qt.WA_TranslucentBackground)  # 背景透明
        self.setWindowFlags(
            Qt.FramelessWindowHint | 
            Qt.WindowStaysOnTopHint | 
            Qt.Tool |
            Qt.X11BypassWindowManagerHint  # 绕过窗口管理器
        )
        self.callback = callback
        self.setCursor(Qt.CrossCursor)  # 设置十字光标，让用户知道这是可点击区域
        
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.callback:
            self.callback(QCursor.pos())
        super().mousePressEvent(event)
    
    def showEvent(self, event):
        """窗口显示时调用，确保窗口在最前方"""
        super().showEvent(event)
        self.raise_()  # 保持在最前方
        self.activateWindow()  # 激活窗口
        
    def focusOutEvent(self, event):
        """处理失去焦点的情况，保持窗口在最前方"""
        super().focusOutEvent(event)
        self.raise_()  # 保持在最前方
        self.activateWindow()  # 重新激活窗口

# 定义自定义事件类型
CONFIRM_POSITION_EVENT = QEvent.Type(QEvent.User)
CANCEL_POSITION_EVENT = QEvent.Type(QEvent.User + 1)

class ManualPositioner(QObject):
    """手动定位器 - 封装所有手动定位相关的功能"""
    
    def __init__(self, main_window):
        super().__init__()  # 调用QObject的初始化方法
        self.main_window = main_window
        self.context = context  # 直接使用全局的context
        
        # 定位状态
        self.is_positioning = False
        self.position_dot = None
        self.follow_cursor = False
        self.cursor_timer = None
        self.raise_timer = None
        self.mouse_listener = None
        
        # 手动定位相关状态
        self.positioning_step = 0  # 定位步骤：0-未开始，1-左上角，2-右下角
        self.positioning_coords = []  # 存储2个角的坐标
    
    def start_positioning(self):
        """开始手动定位"""
        print("开始手动定位")
        self.cancel_positioning()
        
        # 重置定位状态
        self.positioning_step = 1
        self.positioning_coords = []
        self.is_positioning = True
        self.follow_cursor = True
        
        # 创建临时定位点，跟随光标移动
        self.create_position_dot(is_temp=True)
        self.start_cursor_tracking()
        
        # 显示第一步提示
        self.main_window.text_display.setText('<span style="color: red;">第1步：点击棋盘左上角顶点<br>右键点击可取消定位</span>')
        
        # 启动鼠标监听
        self.start_mouse_listener()
        print("手动定位已启动")
    
    def cancel_positioning(self):
        """取消定位过程"""
        self.positioning_step = 0
        self.positioning_coords = []
        self.is_positioning = False
        self.follow_cursor = False
        self.stop_cursor_tracking()
        self.stop_mouse_listener()
        
        # 清理临时定位点
        self.cleanup_position_dot()
        
        self.main_window.text_display.setText('<span style="color: blue;">定位已取消</span>')
        print("手动定位已取消")
    
    def create_position_dot(self, is_temp=False, x=None, y=None):
        """创建定位点"""
        if self.position_dot:
            self.cleanup_position_dot()
        
        # 创建定位点
        self.position_dot = QLabel(None)
        
        # 设置窗口标志
        if is_temp:
            # 临时定位点：增强的窗口标志
            self.position_dot.setWindowFlags(
                Qt.FramelessWindowHint | 
                Qt.WindowStaysOnTopHint | 
                Qt.Tool |
                Qt.X11BypassWindowManagerHint |
                Qt.NoDropShadowWindowHint
            )
            self.position_dot.setAttribute(Qt.WA_ShowWithoutActivating)
            self.position_dot.setProperty("is_temp", True)
            self.position_dot.installEventFilter(self)
        else:
            # 正常定位点：基本窗口标志
            self.position_dot.setWindowFlags(
                Qt.FramelessWindowHint | 
                Qt.WindowStaysOnTopHint | 
                Qt.Tool |
                Qt.NoDropShadowWindowHint
            )
        
        # 通用属性设置
        self.position_dot.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.position_dot.setAttribute(Qt.WA_TranslucentBackground)
        
        # 加载定位点图片
        pixmap = QPixmap(resource_path('images', 'dingwei.png'))
        scaled_pixmap = pixmap.scaledToHeight(25, Qt.SmoothTransformation)
        width = scaled_pixmap.width()
        height = scaled_pixmap.height()
        
        # 确定位置
        if is_temp:
            # 临时定位点：跟随光标
            cursor_pos = QCursor.pos()
            window_x = cursor_pos.x() - width/2
            window_y = cursor_pos.y() - height/2
        elif x is not None and y is not None:
            # 指定坐标
            window_x = x - width/2
            window_y = y - height/2
        else:
            # 从配置读取坐标
            try:
                platform = self.context.get_platform(self.context.platform)
                board_region = platform.regions.get("board")
                
                if not board_region or 'x' not in board_region or 'y' not in board_region:
                    print("棋盘区域配置无效，无法创建定位点")
                    return
                    
                x = board_region['x']
                y = board_region['y']
                window_x = x - width/2
                window_y = y - height/2
            except Exception as e:
                print(f"创建定位点失败: {e}")
                return
        
        # 设置位置和显示
        self.position_dot.setGeometry(window_x, window_y, width, height)
        self.position_dot.setStyleSheet("background: transparent;")
        self.position_dot.setPixmap(scaled_pixmap)
        self.position_dot.show()
        self.position_dot.raise_()
        
        # 临时定位点的特殊处理
        if is_temp:
            self.position_dot.setWindowState(Qt.WindowActive)
    
    def cleanup_position_dot(self):
        """清理定位点"""
        if self.position_dot:
            try:
                if hasattr(self.position_dot, 'removeEventFilter'):
                    self.position_dot.removeEventFilter(self)
                self.position_dot.hide()
                self.position_dot.deleteLater()
                self.position_dot = None
            except Exception as e:
                print(f"清理定位点时出错: {e}")
    
    def is_temp_position_dot(self):
        """检查当前定位点是否为临时定位点"""
        return (self.position_dot and 
                hasattr(self.position_dot, 'property') and 
                self.position_dot.property("is_temp") == True)
    
    def start_cursor_tracking(self):
        """启动光标跟踪"""
        if self.cursor_timer is None:
            self.cursor_timer = QTimer()
            self.cursor_timer.timeout.connect(self.update_dot_position)
            self.cursor_timer.start(10)
            
        if not hasattr(self, 'raise_timer') or self.raise_timer is None:
            self.raise_timer = QTimer()
            self.raise_timer.timeout.connect(self.ensure_dot_on_top)
            self.raise_timer.start(100)
    
    def stop_cursor_tracking(self):
        """停止光标跟踪"""
        if self.cursor_timer:
            self.cursor_timer.stop()
            self.cursor_timer = None
        
        if hasattr(self, 'raise_timer') and self.raise_timer:
            self.raise_timer.stop()
            self.raise_timer = None
    
    def ensure_dot_on_top(self):
        """确保定位点保持在最前面"""
        if self.position_dot and self.is_temp_position_dot() and self.is_positioning:
            self.position_dot.raise_()
            self.position_dot.setWindowState(Qt.WindowActive)
    
    def eventFilter(self, obj, event):
        """事件过滤器，处理定位点的事件"""
        if obj == self.position_dot and self.is_temp_position_dot():
            if event.type() == QEvent.WindowActivate:
                self.position_dot.raise_()
                self.position_dot.setWindowState(Qt.WindowActive)
                return True
            elif event.type() == QEvent.WindowDeactivate:
                self.position_dot.raise_()
                self.position_dot.setWindowState(Qt.WindowActive)
                return True
            elif event.type() == QEvent.Show:
                self.position_dot.raise_()
                self.position_dot.setWindowState(Qt.WindowActive)
                return True
        return False
    
    def update_dot_position(self):
        """更新定位点位置，使图片中心与光标重合"""
        if self.position_dot and self.follow_cursor and self.is_temp_position_dot():
            cursor_pos = QCursor.pos()
            width = self.position_dot.width()
            height = self.position_dot.height()
            window_x = cursor_pos.x() - width/2
            window_y = cursor_pos.y() - height/2
            self.position_dot.move(window_x, window_y)
            self.position_dot.raise_()
            self.position_dot.setWindowState(Qt.WindowActive)
    
    def start_mouse_listener(self):
        """启动全局鼠标监听"""
        if self.mouse_listener:
            self.stop_mouse_listener()
        
        try:
            self.mouse_listener = mouse.Listener(on_click=self.on_mouse_click)
            self.mouse_listener.start()
            
            # 检查监听器线程是否存活 (如果因权限问题立即退出)
            if not self.mouse_listener.is_alive():
                 raise Exception("监听器启动失败(可能未获得辅助功能权限)")
                 
        except Exception as e:
            print(f"启动鼠标监听失败: {e}")
            self.main_window.update_text("无法启动鼠标监听，请检查 系统设置->隐私与安全性->辅助功能", MessageType.ERROR)
            
            # 尝试打开系统设置辅助功能页面 (仅尝试，不保证成功)
            import subprocess
            try:
                subprocess.Popen(["open", "x-apple.systempreferences:com.apple.preference.security?Privacy_Accessibility"])
            except:
                pass
                
            self.cancel_positioning()
    
    def stop_mouse_listener(self):
        """停止全局鼠标监听"""
        if self.mouse_listener and self.mouse_listener.is_alive():
            self.mouse_listener.stop()
            self.mouse_listener = None
    
    def on_mouse_click(self, x, y, button, pressed):
        """处理全局鼠标点击事件"""
        if not self.is_positioning:
            return True
            
        # 只处理按下事件
        if not pressed:
            return True

        print(f"Mouse click detected: {button} at {x}, {y}")
            
        if button == mouse.Button.left:
            # 左键点击：确认位置
            cursor_pos = QPoint(int(x), int(y)) # 确保坐标是整数
            # 将该操作切换到主线程执行
            self.main_window.cursor_pos_clicked = cursor_pos
            QApplication.instance().postEvent(self.main_window, QEvent(CONFIRM_POSITION_EVENT))
            return True # 继续监听，直到逻辑决定停止
        elif button == mouse.Button.right:
            # 右键点击：取消定位
            print("Right click detected, posting cancel event")
            QApplication.instance().postEvent(self.main_window, QEvent(CANCEL_POSITION_EVENT))
            return False # 停止监听
        return True
    
    def confirm_position(self, cursor_pos):
        """确认位置，处理2角定位逻辑"""
        x = cursor_pos.x()
        y = cursor_pos.y()
        
        if self.positioning_step == 1:
            # 第1步：左上角
            self.positioning_coords.append((x, y))
            self.positioning_step = 2
            self.main_window.text_display.setText('<span style="color: orange;">第2步：点击棋盘右下角顶点<br>右键点击可取消定位</span>')
            
            # 确保定位点继续跟随光标
            if self.position_dot and self.follow_cursor:
                self.start_cursor_tracking()
            
        elif self.positioning_step == 2:
            # 第2步：右下角
            self.positioning_coords.append((x, y))
            
            # 完成2角定位，计算棋盘区域
            try:
                success = self.process_two_corner_positioning()
            except Exception as e:
                print(f'2角定位处理失败: {e}')
                success = False
            
            # 重置定位状态
            self.is_positioning = False
            self.follow_cursor = False
            self.stop_cursor_tracking()
            self.stop_mouse_listener()
            
            if success:
                # 创建并显示定位点（使用左上角坐标）
                left_top = self.positioning_coords[0]
                self.create_position_dot(is_temp=False, x=left_top[0], y=left_top[1])
                self.main_window.text_display.setText('<span style="color: green;">2角定位完成!</span>')
            else:
                # 定位失败，显示错误信息
                self.main_window.text_display.setText('<span style="color: red;">2角定位失败，请重试</span>')
                # 重置定位状态，允许重新开始
                self.positioning_step = 0
                self.positioning_coords = []
    
    def process_two_corner_positioning(self):
        """处理2角定位，计算棋盘区域并更新配置"""
        if len(self.positioning_coords) != 2:
            print("2角定位坐标不足")
            return False
        
        # 解包2个角的坐标
        left_top = self.positioning_coords[0]
        right_bottom = self.positioning_coords[1]
        
        # 计算棋盘区域
        x = left_top[0]  # 左上角x坐标
        y = left_top[1]  # 左上角y坐标
        width = right_bottom[0] - left_top[0]  # 宽度
        height = right_bottom[1] - left_top[1]  # 高度
        
        # 验证棋盘尺寸的合理性
        if width < 200 or height < 200:
            print(f"棋盘尺寸过小: {width}x{height}")
            return False
        
        # 创建棋盘区域配置（与自动定位一致，使用 left/top/width/height 键，供 mss 截图与后续定位复用）
        board_region = {
            'left': int(x),
            'top': int(y),
            'width': int(width),
            'height': int(height)
        }
        
        try:
            # 更新当前平台的棋盘区域配置
            platform = self.context.get_platform(self.context.platform)
            platform.regions["board"] = board_region
            
            manual_coords = (x, y, width, height)
            self.context.manual_coords = manual_coords
            # 保存配置
            self.context.save_config()
            
            print(f"2角定位成功，棋盘区域: {board_region}")
            return True
            
        except Exception as e:
            print(f"更新棋盘区域配置失败: {e}")
            return False
    
    def cleanup(self):
        """清理资源"""
        self.cancel_positioning()