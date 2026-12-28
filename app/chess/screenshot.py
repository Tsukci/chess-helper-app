import mss
import time
import queue
import threading  
import app.chess.processor as processor
from app.chess.message import Message, MessageType, TurnState
from app.chess.message_bus import message_bus
from app.chess.context import context
from app.tools.utils import app_cache_path
from app.tools.log_config import get_logger
from app.chess.board_locator import BoardLocator, LocationError, WindowError, PieceError, CombsError
from app.chess.hash_checker import filter_stable_frame

logger = get_logger(__name__)


# 识别队列上限：处理速度跟不上 5.5 帧/秒的截图速度时，丢弃最旧未处理帧，
# 避免队列无限积压（每帧约 2 MB）造成内存上涨和推荐延迟越来越大。
MAX_PENDING_FRAMES = 4


def _int_region(region):
    """mss.grab 要求坐标为整数，把区域 dict 统一四舍五入转 int，避免 float 报错"""
    if not region:
        return region
    return {k: int(round(float(v))) for k, v in region.items()}


class ChessCaptureManager:
    """象棋捕获管理器类，负责截图、发送识别"""
    
    def __init__(self):
        self.context = context
        self.manual_trigger = False  # 手动触发标志
        self.stop_event = threading.Event() # 整个截图流程的停止事件
        self.process_queue = queue.Queue(maxsize=MAX_PENDING_FRAMES)  # 存放识别任务的队列（有界）
        self.result_queue = queue.Queue()   # 存放识别和检查结果的队列
        self.worker_threads = processor.start_process_worker(
            self.process_queue, self.result_queue, self.stop_event
        )
        # 初始化棋盘定位器
        self.board_locator = BoardLocator(self.context)
        
        # 连续模式截图线程
        self.continuous_thread = None
        
        # 订阅重试截图消息
        message_bus.subscribe(MessageType.RETRY_CAPTURE, self._on_retry_capture)
        
        # 初始定位完成事件，用于通知截图主循环
        self._located_event = threading.Event()
        
        # 监控截图线程空闲时长
        self.last_capture_time = time.time()
        self.capture_timeout = 120  # 120秒无截图自动停止
        
        # 初始化重试队列 
        self.retry_queue = queue.Queue()

    def main_process_flow(self): 
        # 首先进行初始定位,循环尝试,直到成功
        while not self.stop_event.is_set(): 
            # 如果已有定位成功的事件（可能来自手动定位），直接跳出
            if self._located_event.is_set():
                break
            try:
                success = self.board_locator.handle_locating_board_tasks()
                if success:
                    print("初始定位成功")
                    break
            except WindowError as e:
                message_bus.publish_error(f"未检测到游戏窗口\n请确保游戏已打开")
                message_bus.publish(Message(MessageType.STOP))
            except PieceError as e:
                message_bus.publish_error(f"您似乎还没有开始对局~")
                self._located_event.wait(timeout=1.5)
            except CombsError as e:
                message_bus.publish_error(f"无法自动定位棋盘\n请确保已进入对局")
                self._located_event.wait(timeout=1.5)
            except LocationError as e:
                message_bus.publish_error(f"{e}")
                message_bus.publish(Message(MessageType.STOP))
            except Exception as e:
                message_bus.publish_error(f"{e}")   
                message_bus.publish(Message(MessageType.STOP))
        
        if self.stop_event.is_set():
            return
        
        # 重置事件，避免影响后续逻辑
        self._located_event.clear()
        
        # 定位成功后，加载配置并开始截图
        # 定位成功后，加载配置并开始截图
        self.context.load_config()

        # 默认使用连续截图模式
        print("Debug - 启动连续截图模式")
        # 启动连续截图线程
        if self.continuous_thread is None or not self.continuous_thread.is_alive():
            self.continuous_thread = threading.Thread(
                target=self._continuous_capture_worker,
                daemon=True
            )
            self.continuous_thread.start()
        
        # 启动重试截图线程
        self.retry_queue = queue.Queue()
        self.retry_thread = threading.Thread(
            target=self._retry_capture_worker,
            daemon=True
        )
        self.retry_thread.start()
            
        # 启动窗口移动监控
        try:
            self.board_locator.monitor_window_movement(self.stop_event)
        except WindowError as e:
            message_bus.publish_error(f"未检测到游戏窗口\n请确保游戏已打开")
            message_bus.publish(Message(MessageType.STOP))
        except PieceError as e:
            message_bus.publish_error(f"未检测到象棋棋局\n请确保已开始对局")
            message_bus.publish(Message(MessageType.STOP))
        except CombsError as e:
            message_bus.publish_error(f"无法自动定位棋盘位置\n请使用手动定位")
            message_bus.publish(Message(MessageType.STOP))
        except LocationError as e:
            message_bus.publish_error(f"{e}")
            message_bus.publish(Message(MessageType.STOP))
        except Exception as e:
            message_bus.publish_error(f"{e}")   
            message_bus.publish(Message(MessageType.STOP))

    def start_capture(self):
        """开始截图任务"""
        self.stop_event.clear()  # 重置停止事件
        self.last_capture_time = time.time()  # 重置截图时间
    
    def _drain_process_queue(self):
        """丢弃队列中尚未处理的旧帧（停止/入队拥塞时使用）。"""
        while True:
            try:
                self.process_queue.get_nowait()
            except queue.Empty:
                return
            try:
                self.process_queue.task_done()
            except ValueError:
                pass

    def _enqueue_board_frame(self, capture_time, board_screenshot):
        """把一帧送入识别队列；队列满时丢弃最旧未处理帧，保证低延迟、内存有界。"""
        dropped = 0
        while True:
            try:
                self.process_queue.put_nowait((capture_time, board_screenshot))
                break
            except queue.Full:
                try:
                    self.process_queue.get_nowait()
                    self.process_queue.task_done()
                    dropped += 1
                except queue.Empty:
                    continue
        if dropped:
            self._frames_dropped = getattr(self, '_frames_dropped', 0) + dropped
            if self._frames_dropped <= 3 or self._frames_dropped % 50 == 0:
                print(f"[capture] 处理跟不上，已丢弃 {self._frames_dropped} 帧旧画面", flush=True)

    def stop_capture(self):
        """停止截图任务"""
        self.stop_event.set()
        # 先清掉积压旧帧，再给工作线程发退出哨兵（队列有界，避免 put 阻塞）
        try:
            self._drain_process_queue()
        except Exception:
            pass
        for _ in range(3):
            try:
                self.process_queue.put_nowait("STOP")
            except queue.Full:
                break
        for _ in range(3):
            try:
                self.result_queue.put_nowait("STOP")
            except queue.Full:
                break
        for t in list(self.worker_threads or []):
            t.join(timeout=2)

        # 停止重试线程
        if hasattr(self, 'retry_queue'):
            self.retry_queue.put("STOP")
        if hasattr(self, 'retry_thread'):
            self.retry_thread.join(timeout=2)

        # 停止棋盘定位器
        if hasattr(self, 'board_locator'):
            self.board_locator.stop()
        # 停止连续截图线程
        if self.continuous_thread is not None:
            self.continuous_thread.join(timeout=2)
            self.continuous_thread = None
        
        # 取消消息订阅
        message_bus.unsubscribe(MessageType.RETRY_CAPTURE, self._on_retry_capture)

    def _capture_and_enqueue(self, region, force_output=False):
        """
        截取棋盘区域，使用纳秒级时间戳作为排序依据
        Returns:
            bool: 是否成功入队
        """
        capture_time = time.time_ns()
        with mss.mss() as sct:
            board_screenshot = sct.grab(_int_region(region))
        
        # 使用全局函数处理截图
        stable_frame, curr_hash = filter_stable_frame(board_screenshot, "[capture]", force_output=force_output)
        
        # 如果检测到稳定帧，则入队
        if stable_frame is not None:
            self._enqueue_board_frame(capture_time, board_screenshot)
            # 更新最后截图时间
            self.last_capture_time = time.time()
            return True
        
        return False

    def _continuous_capture_worker(self, interval=0.18):
        """连续截图线程：每0.18秒截取一次棋盘送入识别队列（复用 mss 实例减少每帧开销）"""
        sct = None
        try:
            sct = mss.mss()
        except Exception as e:
            print(f"[continuous] mss 初始化失败: {e}", flush=True)
        try:
            while not self.stop_event.is_set():
                try:
                    # 按实时游戏窗口边界换算棋盘区域，窗口移动/缩放后自动跟随
                    board_region = self.board_locator.resolve_current_board_region()
                    if board_region is None:
                        print("警告：连续截图模式下棋盘区域未配置，跳过本次截图")
                        self.stop_event.wait(interval)
                        continue
                    if sct is None:
                        try:
                            sct = mss.mss()
                        except Exception as e:
                            print(f"[continuous] mss 初始化失败: {e}", flush=True)
                            self.stop_event.wait(interval)
                            continue

                    capture_time = time.time_ns()
                    board_screenshot = sct.grab(_int_region(board_region))

                    # 连续模式每帧入队：皮肤光环/标记呼吸动画会让整图哈希持续波动，
                    # 稳定门会饿死识别线程；增量识别缓存保证静止画面开销极低
                    self._dbg_n = getattr(self, '_dbg_n', 0) + 1
                    if self._dbg_n % 30 == 1:
                        print(f"[continuous] region={board_region}", flush=True)
                    self._enqueue_board_frame(capture_time, board_screenshot)
                    self.last_capture_time = time.time()

                    self.stop_event.wait(interval)
                except Exception as e:
                    print(f"[continuous] 捕获异常: {e}")
                    self.stop_event.wait(interval)
        finally:
            if sct is not None:
                try:
                    sct.close()
                except Exception:
                    pass

    def _on_retry_capture(self, message):
        """
        处理重试截图消息
        Args:
            message: 重试截图消息
        """
        if message.type == MessageType.RETRY_CAPTURE:
            # 将重试任务放入队列
            if hasattr(self, 'retry_queue'):
                # print("Debug - 收到重试截图请求，安排重新截图")
                self.retry_queue.put(message)
            else:
                print("警告：重试队列不存在，无法处理重试截图")
                
    def _retry_capture_worker(self):
        """专门的重试截图线程"""
        while True:
            if self.stop_event.is_set():
                break
            try:
                retry_data = self.retry_queue.get(timeout=0.1)
                if retry_data == "STOP":
                    break
                elif retry_data.type == MessageType.RETRY_CAPTURE:
                    # 延时0.3秒，等待棋盘画面稳定
                    time.sleep(0.6)
                    # 执行重试截图
                    self._execute_retry_capture(retry_data.content)
                self.retry_queue.task_done()
            except queue.Empty:
                continue
            except Exception as e:
                print(f"重试线程出错: {e}")

    def _execute_retry_capture(self, reason):
        """执行重试截图"""
        # 按实时窗口换算当前棋盘区域
        board_region = self.board_locator.resolve_current_board_region()

        if board_region is None:
            print("警告：未检测到游戏窗口，无法重试截图")
            return False
        
        # 不再依赖头像状态，直接截图，由Processor根据标记判断轮次
        print(f"执行重试截图任务,理由:--- ({reason})")
        return self._capture_and_enqueue(board_region, force_output=True)
    
    def manually_capture_once(self):
        """
        执行一次完整的监控与截图流程，模拟重试逻辑
        """
        try:
            # 1. 停止引擎当前活动
            self.context.get_engine()._send_command('stop')
            
            # 2. 彻底重置所有状态
            self.context.reset_checker()
            self.context.history.clear()
            self.context.base_fen = None # 显式清除锚点
            print("Debug - 手动刷新 (Hard Reset): History, BaseFen, Checker Cleared.")
            
            # 3. 复用重试截图逻辑（自动检测头像状态并强制截图）
            if self._execute_retry_capture('手动刷新重置'):
                 return True
            return False
                
        except Exception as e:
            print(f"执行单次截图流程失败: {e}")
            return False
    