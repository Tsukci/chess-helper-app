from app.chess.recognizer import ChessRecognizer
from app.chess.message import Message, MessageType, MessageContent, TurnState
from app.chess.message_bus import message_bus
from app.chess.context import context
from app.chess.checker import BoardStatus
from app.chess.auto_player import boards_equal
from app.chess.pace import (
    PROBE_MS,
    PROBE_MULTIPV,
    adaptive_think_ms,
    estimate_difficulty,
)
from app.chess.engine import think_range_ms
from app.tools import utils
from app.tools.log_config import get_logger
from pprint import pformat
from typing import Tuple, Optional, Dict, Any, List
from dataclasses import dataclass
import threading, queue, time

logger = get_logger(__name__)

# 时域锁存：深红皮肤下单帧识别会在两个变体间跳变（颜色翻/光环呼吸/走子动画），
# 逐帧喂给 checker 会导致轮次判断反复翻转、界面不停刷新。
# 只有"同一新画面连续出现 3 帧"才切换锁存状态（约 0.5 秒 @5.5fps）：
# 1 帧抖动和 2 帧动画过渡都不会被采纳；真实走棋在确认后一次性生效。
VOTE_CONFIRM_FRAMES = 3
_VOTE_LOCK = threading.Lock()
_VOTE_STATE = None
_VOTE_PEND = None
_VOTE_COUNT = 0


def _temporal_vote(board, massive):
    global _VOTE_STATE, _VOTE_PEND, _VOTE_COUNT
    if board is None or massive:
        with _VOTE_LOCK:
            _VOTE_STATE = None
            _VOTE_PEND = None
            _VOTE_COUNT = 0
        return board
    with _VOTE_LOCK:
        if _VOTE_STATE is None:
            _VOTE_STATE = [row[:] for row in board]
            return board
        if board == _VOTE_STATE:
            _VOTE_PEND = None
            _VOTE_COUNT = 0
            return [row[:] for row in _VOTE_STATE]
        if _VOTE_PEND is not None and board == _VOTE_PEND:
            _VOTE_COUNT += 1
        else:
            _VOTE_PEND = [row[:] for row in board]
            _VOTE_COUNT = 1
        if _VOTE_COUNT >= VOTE_CONFIRM_FRAMES:
            _VOTE_STATE = [row[:] for row in board]
            _VOTE_PEND = None
            _VOTE_COUNT = 0
        return [row[:] for row in _VOTE_STATE]


# ---- 画面稳定度跟踪（原始识别帧，独立于 checker 是否接受） ----
# 用途：
#   1. 引擎分析前要求「推荐所依据的局面」连续稳定若干帧/若干秒（过滤动画/抖动帧）；
#   2. 自动走子点击前用这里的当前画面局面（而非 checker 认可状态）复核推荐未过期；
#   3. 强制同步前后要求局面已稳定一段时间，避免把动画过渡帧锁存成新棋盘。
_STABILITY_LOCK = threading.Lock()
_STABILITY = {"board": None, "since": 0.0, "frames": 0, "updated": 0.0}

STABLE_MIN_FRAMES = 3            # 普通分析前：同一局面至少连续 3 帧
STABLE_MIN_SEC = 0.25            # 普通分析前：至少稳定 0.25 秒（10fps/8fps 采集下 3 帧≈0.25s；原 0.42s 偏保守）
FORCE_SYNC_STABLE_SEC = 1.0      # 强制同步前 / 强制同步后分析前：至少稳定 1 秒
FORCE_SYNC_MIN_FRAMES = 5
STABILITY_FRESH_SEC = 1.5        # 超过这么久没有新帧就认为跟踪数据过期
STABILITY_WAIT_TIMEOUT = 2.5     # 等局面稳定的最长时间
# 非法局面（将帅缺失/数量非法等）连续持续这么久 → 判定为结算/非对局画面（如胜利画面
# 仍显示终局棋盘但棋盘被重绘导致将帅漏读），进入结算锁存、停止分析，等待合法棋局恢复。
ILLEGAL_BOARD_SETTLEMENT_SEC = 3.0


def reset_stability():
    """清空稳定度跟踪（结算画面/重新开始识别时调用）。"""
    with _STABILITY_LOCK:
        _STABILITY.update(board=None, since=0.0, frames=0, updated=0.0)


def update_stability(board, ts=None):
    """每识别出一帧棋盘就调用：记录同一局面连续出现的帧数与起始时间。"""
    if board is None:
        return
    now = time.time() if ts is None else float(ts)
    # 截图时间戳来自 time.time_ns()（纳秒）；统一换算成秒，否则 since/updated 与
    # time.time() 比较时 seconds 为巨大负数，稳定闸门永远超时。
    if now > 1e12:
        now /= 1e9
    with _STABILITY_LOCK:
        prev = _STABILITY["board"]
        if prev is not None and board == prev:
            _STABILITY["frames"] += 1
            _STABILITY["updated"] = now
        else:
            _STABILITY["board"] = [row[:] for row in board]
            _STABILITY["since"] = now
            _STABILITY["frames"] = 1
            _STABILITY["updated"] = now


def get_stable_board_state() -> dict:
    """当前稳定度快照：board / frames / seconds（已稳定时长）/ fresh（是否新鲜）。"""
    with _STABILITY_LOCK:
        snap = {
            "board": [row[:] for row in _STABILITY["board"]] if _STABILITY["board"] else None,
            "since": _STABILITY["since"],
            "frames": _STABILITY["frames"],
            "updated": _STABILITY["updated"],
        }
    now = time.time()
    snap["seconds"] = (now - snap["since"]) if snap["since"] else 0.0
    snap["fresh"] = bool(snap["updated"]) and (now - snap["updated"]) <= STABILITY_FRESH_SEC
    return snap


def wait_for_board_stable(snapshot, *, min_frames: int = STABLE_MIN_FRAMES,
                          min_sec: float = STABLE_MIN_SEC,
                          timeout: float = STABILITY_WAIT_TIMEOUT,
                          abort=None) -> bool:
    """等待 ``snapshot`` 成为「连续稳定的当前画面」。

    返回 True = 已确认稳定（跟踪器从未收到帧时也直接放行，便于离线/测试）；
    False = 超时或 abort() 为真。调用方自行决定超时后是否继续。
    """
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        if abort is not None and abort():
            return False
        st = get_stable_board_state()
        if not st["updated"] or not st["fresh"]:
            # 没有任何帧数据（离线测试/未启动识别）或帧已过期（刚重启/画面丢失）：
            # 没有可核对的新鲜画面，直接放行，避免卡住首次推荐
            return True
        if st["board"] is not None and \
                st["frames"] >= min_frames and st["seconds"] >= min_sec:
            if snapshot is None or boards_equal(st["board"], snapshot):
                return True
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.05)


# ---- 引擎分析代次（跨实例共享：handler 每条结果都新建 ChessProcess，放实例属性会导致 is_stale 永远为假） ----
_ANALYSIS_SEQ_LOCK = threading.Lock()
_ANALYSIS_SEQ = [0]


def next_analysis_seq() -> int:
    with _ANALYSIS_SEQ_LOCK:
        _ANALYSIS_SEQ[0] += 1
        return _ANALYSIS_SEQ[0]


def current_analysis_seq() -> int:
    with _ANALYSIS_SEQ_LOCK:
        return _ANALYSIS_SEQ[0]


# ---- 非法局面风暴雨计数（跨帧共享；ChessProcess 每帧新建实例，不能放实例属性） ----
_ILLEGAL_LOCK = threading.Lock()
_ILLEGAL_STATE = {"prev": None, "same_since": 0.0, "storm_start": 0.0, "last_log": 0.0,
                  "last_seen": 0.0}
# 两帧非法之间隔了这么久（中间全是丢帧/结算画面/新局加载），旧的「风暴起点」就不再作数。
# 实局教训（2026-12-29 01:44）：结算屏的 MARKER_MISSING 丢帧期间 storm_start 残留，
# 新开局第一帧残缺盘面一来就被当成「非法已持续 >3 秒」，误判结算白白卡掉 4 秒。
ILLEGAL_STORM_GAP_SEC = 1.5

# 连续截图模式（5.5 fps）下每帧都请求「重试截图」会让重试线程(0.6s/次)积压并反过来
# 灌入更多帧，形成非法帧 → 重试 → 非法帧 的风暴死循环。这里把重试请求节流到低频。
RETRY_PUBLISH_GAP_SEC = 1.5
_RETRY_STATE = {"last": 0.0}
ILLEGAL_LOG_GAP_SEC = 1.0


def request_retry_capture(reason: str) -> bool:
    """节流地发布 RETRY_CAPTURE（间隔内重复请求直接丢弃），返回是否真的发布。"""
    now = time.monotonic()
    with _ILLEGAL_LOCK:
        if now - _RETRY_STATE["last"] < RETRY_PUBLISH_GAP_SEC:
            return False
        _RETRY_STATE["last"] = now
    message_bus.publish(Message(MessageType.RETRY_CAPTURE, reason))
    return True


def reset_illegal_storm():
    with _ILLEGAL_LOCK:
        _ILLEGAL_STATE.update(prev=None, same_since=0.0, storm_start=0.0, last_seen=0.0)


def opponent_king_attacked(board, by_red: bool) -> bool:
    """棋盘上 ``by_red`` 一方是否正攻击对方将/帅（即下一步可以直接吃将）。

    正常对局里「行棋方可以吃对方将帅」不可能出现（对手刚走完不可能把将留给人吃），
    一旦识别出这种盘面说明识别残缺/错位或画面被遮挡。Pikafish 遇到这种 FEN 会打印
    "CRITICAL ERROR: Unsupported position. King can be captured." 后直接退出（exit 1），
    因此必须在送引擎之前拦掉（2026-12-29 实局：残缺盘面把引擎打崩，陷入重启风暴）。
    """
    if not board or len(board) != 10:
        return False
    target = 'k' if by_red else 'K'
    kr = kc = None
    for i, row in enumerate(board):
        for j, ch in enumerate(row):
            if ch == target:
                kr, kc = i, j
                break
        if kr is not None:
            break
    if kr is None:
        return False

    rook = 'R' if by_red else 'r'
    cannon = 'C' if by_red else 'c'
    knight = 'N' if by_red else 'n'
    pawn = 'P' if by_red else 'p'
    king = 'K' if by_red else 'k'

    # 车 / 炮 / 将帅照面：沿四条直线向外扫（第 1 个子是车或同列将帅 → 攻击；第 2 个子是炮 → 攻击）
    for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
        r, c = kr + dr, kc + dc
        seen = 0
        while 0 <= r < 10 and 0 <= c < 9:
            ch = board[r][c]
            if ch != '-':
                if seen == 0:
                    if ch == rook:
                        return True
                    if ch == king and dc == 0:
                        return True
                elif seen == 1:
                    if ch == cannon:
                        return True
                seen += 1
                if seen >= 2:
                    break
            r += dr
            c += dc

    # 马（考虑蹩马腿：马腿在紧邻「马」的那一格——沿移动方向的第一步；
    # 对 (±2,±1) 马腿在 (±1, dc)，对 (±1,±2) 马腿在 (dr, ±1)）
    for dr, dc, lr, lc in ((-2, -1, -1, -1), (-2, 1, -1, 1), (2, -1, 1, -1), (2, 1, 1, 1),
                           (-1, -2, -1, -1), (1, -2, 1, -1), (-1, 2, -1, 1), (1, 2, 1, 1)):
        r, c = kr + dr, kc + dc
        if 0 <= r < 10 and 0 <= c < 9 and board[r][c] == knight:
            lrr, lcc = kr + lr, kc + lc
            if 0 <= lrr < 10 and 0 <= lcc < 9 and board[lrr][lcc] == '-':
                return True

    # 兵/卒：正前方；过河后可以横吃
    if by_red:
        if kr + 1 < 10 and board[kr + 1][kc] == pawn:
            return True
        if kr <= 4:
            for dc in (-1, 1):
                c = kc + dc
                if 0 <= c < 9 and board[kr][c] == pawn:
                    return True
    else:
        if kr - 1 >= 0 and board[kr - 1][kc] == pawn:
            return True
        if kr >= 5:
            for dc in (-1, 1):
                c = kc + dc
                if 0 <= c < 9 and board[kr][c] == pawn:
                    return True
    return False


def pawn_positions_valid(board) -> bool:
    """兵/卒位置是否符合规则（防止识别抖动产出引擎拒绝的 FEN）。

    Pikafish 对「未过河兵/卒在奇数列」直接报 ``BLACK/RED pawn(s) on invalid positions``
    并退出（2026-12-29 实局新开局过渡帧复现）。规则：
      * 黑卒（p，向下走）：行 3–9；行 3–4 未过河只能在偶数列（0,2,4,6,8），行 >=5 任意列；
      * 红兵（P，向上走）：行 0–6；行 5–6 未过河只能在偶数列，行 <=4 任意列。
    """
    try:
        for i, row in enumerate(board):
            for j, c in enumerate(row):
                if c == 'p':
                    if i < 3 or (i <= 4 and j % 2 == 1):
                        return False
                elif c == 'P':
                    if i > 6 or (i >= 5 and j % 2 == 1):
                        return False
    except Exception:
        return False
    return True


@dataclass
class BoardAnalysisState:
    board_array: Optional[list] = None
    board_status: Optional[BoardStatus] = None
    img: Any = None
    marker_coords: Optional[list] = None
    timestamp: float = 0.0
    is_settlement_screen: bool = False  # 结算画面标记

class ChessProcess:

    @classmethod
    def from_context(cls, context): 
        """从全局上下文创建实例"""
        return cls(
            checker=context.get_checker(),
            engine=context.get_engine(),
            history=context.history,
            context=context
        )
   
    def __init__(self, checker, engine, history, context):
        """
        初始化处理器
        Args:
            checker: 局面检查器
            engine: 象棋引擎
            history: 历史记录管理器
            context: 上下文配置
        """
        self.checker = checker
        self.engine  = engine
        self.history = history
        self.context = context
        self.use_startpos = False
        # 分析代次：每次请求递增，只有最新一次请求的搜索结果允许发布
        self._analysis_seq = 0
        
        # 使用单例 Recognizer 以保持内部缓存
        self.recognizer = self.context.get_recognizer()
        if not self.recognizer:
            self.recognizer = ChessRecognizer(self.context)
            self.context.set_recognizer(self.recognizer)
        
    def _process_image(self, img, capture_time=0.0):
        """主流程入口，处理图像并返回相应消息"""
        # 1. 识别棋盘和棋子 (同时获取标记)
        board, marker_coords, grid_hashes, is_massive_change = self._recognize_pieces(img)
        
        # 2. 结算画面检测 + 棋盘状态检查（都需要加锁保护 checker 状态）
        history_moves = self.history.get_moves_str() if self.history else ""
        with self.context._checker_lock:
            # 2.1 结算画面检测（包括 board=None 的情况）
            was_settlement = self.checker.in_settlement_screen
            if self.checker.check_settlement(board, is_massive_change):
                reset_stability()
                return BoardAnalysisState(timestamp=capture_time, is_settlement_screen=True)
            if was_settlement and board is not None:
                # 结算退出后重新锚定：必须放到后台线程（自动定位耗时数秒～二十多秒，
                # 同步执行会占住识别锁并冻结整条流水线，实局因此耗光对局时间判负）；
                # JJ 已有锁存标定时直接跳过。
                try:
                    from app.chess.board_locator import schedule_board_relocate
                    schedule_board_relocate("settlement_exit")
                except Exception as e:
                    logger.debug(f"re-locate after settlement failed: {e}")
            
            # 识别失败且不在结算状态，直接返回
            if board is None:
                return BoardAnalysisState(timestamp=capture_time)

            # 记录画面稳定度（原始识别帧；供引擎分析前确认 / 自动走子点击前复核）
            update_stability(board, capture_time if capture_time else None)

            # 2.2 检查棋盘状态
            status = self.checker.check_board(
                board, 
                marker_coords, 
                base_fen=self.context.base_fen,
                history_moves=history_moves
            )
                    
        return BoardAnalysisState(
            board_array=board, 
            board_status=status, 
            img=img, 
            marker_coords=marker_coords,
            timestamp=capture_time
        )
    
    def _recognize_pieces(self, img) -> Optional[list]:
        # 识别棋盘和棋子
        platform = self.context.get_platform(self.context.platform)
        coords = getattr(platform, 'board_coords', {}) or {}
        x_array = list(coords.get("x", []))
        y_array = coords.get("y", [])

        board_array, marker_coords, grid_hashes, details = self.recognizer.recognize_piece_from_grid(
            img, x_array, y_array
        )

        # 时域投票稳定化（巨大变化/结算帧 bypass 并清空窗口）
        from app.chess.recognizer import RecognitionErrorType
        _massive = bool(details) and any(
            d.type == RecognitionErrorType.MASSIVE_CHANGE for d in details
        )
        board_array = _temporal_vote(board_array, _massive)

        # 全空识别但画面明显有棋盘/棋子颜色 = 坏帧（区域错/遮挡），丢帧而非判结算，
        # 避免错误帧把结算锁存锁死导致"过段时间就不行了"
        if board_array is not None and not _massive and \
                all(c == '-' for row in board_array for c in row) and \
                self.recognizer.scene_has_pieces(img):
            logger.debug("全空识别但画面有棋子颜色，判为坏帧丢弃")
            return None, marker_coords, grid_hashes, False

        # 处理识别过程中的详情/警告
        is_massive_change = False
        if details:
            from app.chess.recognizer import RecognitionErrorType
            
            # 先检查是否是巨大变化（可能是结算画面）
            is_massive_change = any(d.type == RecognitionErrorType.MASSIVE_CHANGE for d in details)
            
            # 如果是，直接返回，跳过所有错误检查
            if is_massive_change:
                logger.debug("检测到巨大变化，跳过错误检查")
                return board_array, marker_coords, grid_hashes, is_massive_change
            
            # 如果已知处于结算状态，同样跳过所有检查，避免循环重试
            if self.checker.in_settlement_screen:
                logger.debug("处于结算画面中，忽略识别错误")
                return board_array, marker_coords, grid_hashes, is_massive_change

            # 处理其他识别错误 （排除错误中的允许情况，然后集中安排重试）
            fatal_errors = []
            for d in details:
                # 无标记情形，允许新开局帧通过
                if d.type == RecognitionErrorType.MARKER_MISSING:
                     is_start_red = (board_array == self.checker.START_RED)
                     is_start_black = (board_array == self.checker.START_BLACK)
                     # 标记只是辅助验证：将帅齐全的局面即使无标记也放行，
                     # 否则 JJ 中局不显示 '.' 标记时会无限丢帧
                     kings_ok = (sum(r.count('k') for r in board_array) == 1
                                 and sum(r.count('K') for r in board_array) == 1)
                     board_empty = all(p == '-' for row in board_array for p in row)
                     logger.debug(f"MARKER_MISSING check: k={sum(r.count('k') for r in board_array)} K={sum(r.count('K') for r in board_array)} kings_ok={kings_ok} empty={board_empty}")
                     if is_start_red or is_start_black or kings_ok or board_empty:
                         logger.debug("忽视无标记警告(开局或局面完整)")
                         continue  
                
                # 低置信度情形，已经填充最佳猜测，允许通过，让后续的校验来判断
                if d.type == RecognitionErrorType.LOW_CONFIDENCE:
                    logger.debug(f"低置信度警告(已填充最佳猜测): {d.message}")
                    continue
                
                # 其他所有类型错误 (如 COVERED, UNKNOWN, MARKER_MISSING) ，默认丢帧重试
                fatal_errors.append(d)

            if fatal_errors:
                 logger.warning(f"识别结果不可用，丢弃当前帧: {fatal_errors}")
                 # 丢帧时清空增量缓存，避免坏帧的缓存锁死后续所有相同画面
                 self.recognizer.last_grid_hashes = None
                 self.recognizer.last_board_array = None
                 self.recognizer.last_marker_coords = []
                 # 只要有任何不可忽略的错误，就丢弃帧
                 # 截图时间戳是 time.time_ns()，必须用同一单位（纳秒）设置过滤阈值
                 self.context.discard_before_timestamp = time.time_ns()  # 过滤旧帧
                 request_retry_capture(f"画面异常: {len(fatal_errors)}处错误")
                 return None, [], None, False

        return board_array, marker_coords, grid_hashes, is_massive_change

    def _handle_status(self, state: BoardAnalysisState):
        def callback(msg):
            message_bus.publish(msg)

        # 处理各种不同状态

        # 1. 结算状态
        if state.is_settlement_screen:
            message_bus.publish(Message(MessageType.MOVE_TEXT, ""))  # 清空着法文本
            message_bus.publish(Message(MessageType.NON_GAME_SCREEN, MessageContent.NON_GAME_SCREEN))
            return BoardAnalysisState()
        
        status = state.board_status
        if status is None:
            return BoardAnalysisState()
        
        # 2. 当检测到明确有效可接受的变化时，重置连续丢帧计数
        if (status.is_new_game or status.is_red_start or status.is_black_start or \
           status.is_my_step or status.is_opponent_step) and \
           not status.is_history_mismatch:
            if self.checker.consecutive_drops > 0:
                 logger.debug("重置丢帧计数 (原因: ValidStatus)")
            self.checker.consecutive_drops = 0

        # 有效状态（含局面重复）说明非法风暴结束：清掉跨帧的非法候选跟踪
        if not (status.is_illegal_board or status.is_illegal_change
                or status.is_history_mismatch or status.is_multi_step):
            reset_illegal_storm()

        # 3. 局面重复 (高频状态，优先检查)
        if status.is_same_board:
            return self._handle_same_board(state)

        # 4. 非法状态（非法局面或非法变化 或 历史不一致 或 多步变化）
             # 将所有异常状态统一视为"非法状态"（Drop Frame），复用统一的防抖重置机制
        if status.is_illegal_board or status.is_illegal_change or status.is_history_mismatch or status.is_multi_step:
            return self._handle_illegal_board(state)
        # 5. 我方走棋
        elif status.is_my_step:
            return self._handle_my_move(state)
        # 6. 对手走棋
        elif status.is_opponent_step:
            return self._handle_opponent_move(state, callback)

        # 7. 新对局(注意: 新对局不是指初始局面)
        if status.is_new_game:
            self._handle_new_game()
        # 8. 红方开局
        if status.is_red_start:
            return self._handle_red_start(state, callback)            
        # 9. 黑方开局
        if status.is_black_start:
            return self._handle_black_start(state)

        return BoardAnalysisState()

    def _handle_red_start(self, state, callback):
        # 处理红方开局
        self.history.clear()
        self.context.base_fen = None # 清除锚点，回归startpos
        message_bus.publish(Message(
            MessageType.CHANGE,
            "红方开局",
            array=state.board_array,
            step_info=state.board_status.step_info
        ))

        return self._get_engine_move(
            '', None, state, callback
        )

    def _handle_black_start(self, state):
        # 处理黑方开局
        self.history.clear()
        self.context.base_fen = None # 清除锚点，回归startpos
        message_bus.publish(Message(
            MessageType.CHANGE,
            "黑方开局",
            array=state.board_array,
            step_info=state.board_status.step_info
        ))
        

        return BoardAnalysisState()

    def _handle_new_game(self):
        # 处理新对局
        self.history.clear()
        self.context.base_fen = None
        logger.debug("新对局或多步移动, 清空历史记录.")

    def _handle_same_board(self, state):
        # 处理局面重复
        return BoardAnalysisState()

    def _handle_illegal_board(self, state):
        status = state.board_status
        if status is not None:
            message = status.message
            # --- 强制同步逻辑 ---
            # 只要是连续非法，无论原因是什么，都进行计数
            self.checker.consecutive_drops += 1
            drops = self.checker.consecutive_drops
            now = time.time()
            # 日志节流：连续非法风暴（如结算/结果画面）时每帧打 4~5 行会淹没日志并拖慢处理，
            # 首 2 帧和之后每 ILLEGAL_LOG_GAP_SEC 秒才完整输出一次，其余降为一行 DEBUG。
            with _ILLEGAL_LOCK:
                verbose = drops <= 2 or (now - _ILLEGAL_STATE.get("last_log", 0.0) >= ILLEGAL_LOG_GAP_SEC)
                if verbose:
                    _ILLEGAL_STATE["last_log"] = now
            if verbose:
                logger.warning(f"转入非法状态处理，原因: {message}（连续丢帧 {drops}）")
                if status.is_illegal_board and state.board_array:
                    logger.debug("非法局面数组: " + " / ".join(
                        "".join(c if c != '-' else '.' for c in row) for row in state.board_array
                    ) + f" | is_red={self.checker.is_red}")
            else:
                logger.debug(f"非法状态(节流): {message}（连续丢帧 {drops}）")

            arr = state.board_array
            with _ILLEGAL_LOCK:
                last_seen = _ILLEGAL_STATE.get("last_seen", 0.0)
                if last_seen and now - last_seen > ILLEGAL_STORM_GAP_SEC:
                    # 中间隔了很久没有非法帧（丢帧/结算/新局过渡）：这是一场新的非法，不是连续风暴
                    _ILLEGAL_STATE.update(prev=None, same_since=0.0, storm_start=0.0)
                _ILLEGAL_STATE["last_seen"] = now
                prev = _ILLEGAL_STATE["prev"]
                same_as_prev = prev is not None and arr is not None and prev == arr
                if arr is None:
                    _ILLEGAL_STATE["same_since"] = 0.0
                elif same_as_prev:
                    if not _ILLEGAL_STATE["same_since"]:
                        _ILLEGAL_STATE["same_since"] = now
                else:
                    _ILLEGAL_STATE["same_since"] = now
                _ILLEGAL_STATE["prev"] = [r[:] for r in arr] if arr else None
                same_since = _ILLEGAL_STATE["same_since"]
            same_seconds = (now - same_since) if same_since else 0.0

            # 同一候选局面连续出现才考虑同步（过滤动画过渡帧）：
            #   * 连续相同的候选：丢帧 > 2 且该候选已稳定 FORCE_SYNC_STABLE_SEC 秒；
            #   * 一直来回跳变不稳定：放宽到 > 6 帧（或 > 12 帧强制兜底），避免永久卡死。
            threshold = 2 if (drops > 2 and same_as_prev) else 6
            stable_enough = (not same_as_prev) or same_seconds >= FORCE_SYNC_STABLE_SEC or drops > 12
            # 非「非法局面」类的非法变化（多步变化/历史不一致等）本可强制同步，但若盘面本身
            # 不可能成立（非行棋方可吃将等，说明识别残缺/错位或画面被遮挡），同样禁止强制同步；
            # 否则会把残缺盘面当真实局面送去分析，引擎拒绝后退出并陷入重启风暴（2026-12-29 实局）。
            board_impossible = (not status.is_illegal_board) and not self._board_plausible_for_side(state.board_array)
            if drops > threshold and stable_enough:
                # 非法局面（棋子数量/位置非法）或不成立的盘面不能强制同步
                if status.is_illegal_board or board_impossible:
                    if board_impossible:
                        message = f"{message}（盘面不成立: 行棋方可直接吃将，疑似识别残缺/遮挡）"
                    with _ILLEGAL_LOCK:
                        start = _ILLEGAL_STATE["storm_start"]
                        if not start:
                            _ILLEGAL_STATE["storm_start"] = now
                            start = now
                    if now - start > ILLEGAL_BOARD_SETTLEMENT_SEC:
                        # 实局教训（2026-12-29）：JJ 胜利结算屏的终局棋盘会被重绘（缩放/高亮），
                        # 识别出缺将/移位数组且永远不合法；此前只能等空盘帧或无限风暴。
                        # 连续非法这么久几乎不可能是活局 → 按结算画面锁存，停止分析/重试。
                        logger.warning(
                            f"非法局面持续超过{ILLEGAL_BOARD_SETTLEMENT_SEC:.0f}秒（{message}），"
                            "判定为结算/非对局画面，暂停识别直到出现合法棋局"
                        )
                        self.checker.in_settlement_screen = True
                        self.checker.consecutive_drops = 0
                        reset_illegal_storm()
                        reset_stability()
                        message_bus.publish(Message(MessageType.MOVE_TEXT, ""))
                        message_bus.publish(
                            Message(MessageType.NON_GAME_SCREEN, MessageContent.NON_GAME_SCREEN)
                        )
                        return BoardAnalysisState()
                    logger.debug(f"拒绝强制同步(非法局面)，继续重试。: {message}")
                    self.context.discard_before_timestamp = time.time_ns()
                    request_retry_capture(message)
                    return BoardAnalysisState()
                
                # 非法移动可以强制同步
                logger.debug(
                    f"触发强制同步(非法移动)! 强制接受当前局面（已稳定 {same_seconds:.2f}s，丢帧 {drops}）."
                )
                self.checker.force_sync_board(state.board_array)
                self.checker.consecutive_drops = 0
                reset_illegal_storm()
                message = "触发强制同步，重置Checker状态"
                

                # 关键修复：强制同步后，立即发送变更消息更新UI
                # 否则下一帧会被判定为"相同局面"而被忽略，导致界面卡在这一帧
                message_bus.publish(Message(
                    MessageType.CHANGE,
                    "强制同步更新",
                    array=state.board_array,
                    step_info={} 
                ))

                # 关键修复2：重置后立即触发引擎分析
                # 因为丢失了历史，我们当作"残局/中局"处理
                # 使用当前FEN作为新的base_fen
                fen_str, _ = utils.convert_array_to_fen(state.board_array, self.checker.is_red)
                self.history.clear()
                self.context.base_fen = fen_str # 设置锚点
                
                # 定义回调方便Engine回传消息
                def callback(msg):
                    message_bus.publish(msg)

                logger.debug("强制同步后触发引擎分析...")
                
                # 智能判断：如果触发强制同步的是"我方走棋"（例如历史不一致），则不应触发引擎分析
                if status.is_my_step:
                    logger.debug("触发源为我方走棋，转为对方思考，跳过引擎分析")
                    message_bus.publish(Message(
                        MessageType.CHANGE,
                        MessageContent.OPPONENT_TURN,
                        array=state.board_array,
                        step_info=state.board_status.step_info
                    ))
                    return BoardAnalysisState()
                
                # 否则（对方走棋 或 无法判断的非法移动），默认触发引擎分析。
                # forced_sync=True：引擎侧会要求该局面再稳定一段时间才出招，
                # 自动走子点击前也会额外复核（防止把误认的过渡局面当成真实棋局）。
                return self._get_engine_move(
                    fen_str, "", state, callback, is_newgame_override=True, forced_sync=True
                )
            
            # --- 非强制同步的非法局面处理 ---
            self.context.discard_before_timestamp = time.time_ns()  # 过滤旧帧（纳秒）
            request_retry_capture(message)
            return BoardAnalysisState()



    def _handle_my_move(self, state):
        # 处理己方走棋
        
        # print("Debug - 我方走棋")

        message_bus.publish(Message(
            MessageType.CHANGE,
            MessageContent.OPPONENT_TURN,
            array=state.board_array,
            step_info=state.board_status.step_info
        ))
        
        # 记录我方走棋历史
        move_str = utils.convert_coords_to_move(
            state.board_status.step_info.get('from_pos'),
            state.board_status.step_info.get('to_pos'),
            self.checker.is_red
        )
        # print(f"Debug - 我方走棋记录: {move_str}")
        
        # 更新历史记录
        all_moves = self.history.add_and_get_all("", move_str, "", self.checker.is_red)
        # print(f"Debug - 我方走棋后完整历史记录: {all_moves}")
        
        return BoardAnalysisState()

    def _handle_opponent_move(self, state, callback):
        # 处理对方走棋
        message_bus.publish(Message(
            MessageType.CHANGE,
            MessageContent.MY_TURN,
            array=state.board_array,
            step_info=state.board_status.step_info
        ))

        fen_str, board = utils.convert_array_to_fen(state.board_array, self.checker.is_red)
        move_str = utils.convert_coords_to_move(
            state.board_status.step_info.get('from_pos'),
            state.board_status.step_info.get('to_pos'),
            self.checker.is_red
        )
        
        # 更新历史记录
        all_moves = self.history.add_and_get_all("", move_str, "", self.checker.is_red)
        moves_count = len(all_moves.split()) if all_moves else 0
        
        # 获取引擎着法
        logger.debug("开始引擎分析...")
        return self._get_engine_move(
            fen_str, all_moves, state, callback
        )

    @staticmethod
    def _fen_plausible(fen, side_red=None):
        rows = fen.split()[0].split('/')
        if len(rows) != 10:
            return False
        board = []
        for r in rows:
            row = []
            for ch in r:
                if ch.isdigit():
                    row.extend(['-'] * int(ch))
                else:
                    row.append(ch)
            if len(row) != 9:
                return False
            board.append(row)
        if not pawn_positions_valid(board):
            return False
        counts = {}
        for i, row in enumerate(board):
            for c in row:
                if c == '-':
                    continue
                counts[c] = counts.get(c, 0) + 1
                if c in 'pP' and i in (0, 9):
                    return False
        maxc = {'r': 2, 'n': 2, 'b': 2, 'a': 2, 'k': 1, 'c': 2, 'p': 5,
                'R': 2, 'N': 2, 'B': 2, 'A': 2, 'K': 1, 'C': 2, 'P': 5}
        for c, n in counts.items():
            if n > maxc.get(c, 0):
                return False
        if counts.get('k') != 1 or counts.get('K') != 1:
            return False
        rk = bk = None
        for i, row in enumerate(board):
            for j, c in enumerate(row):
                if c == 'K':
                    rk = (i, j)
                elif c == 'k':
                    bk = (i, j)
        if rk and bk and rk[1] == bk[1]:
            lo, hi = sorted((rk[0], bk[0]))
            if all(board[i][rk[1]] == '-' for i in range(lo + 1, hi)):
                return False
        # 已知行棋方时再查：行棋方不能直接吃到对方将帅（否则是非法盘面，引擎会退出）
        if side_red is not None and opponent_king_attacked(board, bool(side_red)):
            return False
        return True

    def _board_plausible_for_side(self, board_array) -> bool:
        """强制同步前的底线校验：盘面必须像真实棋局（将帅各一，且行棋方不能直接吃对方将帅）。"""
        try:
            if not board_array or len(board_array) != 10:
                return False
            board = [list(r) for r in board_array]
            k = sum(r.count('k') for r in board)
            K = sum(r.count('K') for r in board)
            if k != 1 or K != 1:
                return False
            return not opponent_king_attacked(board, bool(self.checker.is_red))
        except Exception:
            return False

    def _get_engine_move(self, fen_str, moves, state, callback, is_newgame_override=False, forced_sync=False) -> BoardAnalysisState:
        # 获取引擎着法 (异步多线程版)

        # 红黑翻面后旧历史坐标系作废：清空历史并按新局面送引擎
        if getattr(self.checker, 'side_flipped', False):
            self.checker.side_flipped = False
            logger.info("Side flipped: clearing move history and re-anchoring engine")
            self.history.clear()
            self.context.base_fen = None
            moves = ""
            is_newgame_override = True
        
        # 2. 保存当前状态供"变招"使用
        self.checker.last_fen_str = fen_str
        self.checker.last_board_array_for_engine = state.board_array
        
        # 局面不连续时（强制同步、历史重置等），必须发送 newgame 命令
        is_newgame = is_newgame_override or state.board_status.is_new_game
        is_red = self.checker.is_red
        # 本次分析对应的局面快照：自动走子靠它校验「点击时局面是否仍是推荐时的局面」
        analysis_board = [row[:] for row in state.board_array] if state.board_array else None

        # 3. 准备参数
        # 引擎只拿「当前局面」的完整裸 FEN：engine._position 固定忽略 moves
        # （Pikafish 遇到非法历史着法会直接退出，2026-12-28 起只发裸局面）。
        # 若这里还按旧逻辑送 anchor（base_fen）+ 历史 moves，引擎每步都在分析锚点/开局局面，
        # 走一步后推荐着法在真实棋盘上全部非法 → 自动走子失效、对局超时（2026-12-29 实局复现）。
        verify_fen = fen_str if fen_str else (self.context.base_fen if self.context.base_fen else "startpos")

        current_fen = (fen_str or "").strip()
        if (not current_fen or current_fen == "startpos") and analysis_board:
            try:
                current_fen = (utils.convert_array_to_fen(analysis_board, is_red)[0] or "").strip()
            except Exception:
                current_fen = ""
        if not current_fen:
            bf = getattr(self.context, "base_fen", None)
            current_fen = str(bf).strip() if bf else ""

        if current_fen and current_fen != "startpos" and not self._fen_plausible(current_fen, side_red=is_red):
            # 识别错误可能产出不合法 FEN（缺将帅/兵在底线/子数超限/白脸将/非行棋方可吃将），
            # 送给引擎会导致崩溃或 (none)；这里先校验，不合法就静默跳过本轮分析
            logger.debug(f"跳过引擎分析: FEN 不合法 {current_fen}")
            return BoardAnalysisState()

        engine_fen = None
        use_startpos = False
        if current_fen and current_fen != "startpos":
            engine_fen = current_fen
        else:
            # 初始局面：送完整开局 FEN（get_bestmove 会按 is_red 追加行棋方 w/b）；
            # 不能只发 "position startpos"，否则轮到黑方行棋时引擎仍按红方算。
            try:
                engine_fen = utils.convert_array_to_fen(self.checker.START_RED, True)[0]
            except Exception:
                engine_fen = None
            use_startpos = engine_fen is None

        # [DEBUG] 追踪关键状态
        logger.debug(f"Analysis Context: IsNewGame={is_newgame}, IsRed={is_red}")
        logger.debug(f"  EngineFEN: {engine_fen if engine_fen else 'startpos'}")
        logger.debug(f"  VerifyFEN: {verify_fen}")
        logger.debug(f"  Moves: {moves}")
        
        # 4. 定义后台任务（代次存模块级共享变量：ChessProcess 每条结果新建实例，实例属性无法跨请求作废旧分析）
        analysis_seq = next_analysis_seq()
        self._analysis_seq = analysis_seq  # 仅保留作调试观察；is_stale 一律读模块级计数

        def is_stale():
            return analysis_seq != current_analysis_seq()

        def run_analysis():
            try:
                # 已有更新的局面请求时直接放弃，避免旧线程白占引擎
                if is_stale():
                    logger.debug("跳过过期分析请求（已有更新局面）")
                    return

                # ① 局面稳定闸门：推荐所依据的局面必须已连续稳定若干帧/秒
                #    （普通：3 帧且 ≥0.25s；强制同步后：5 帧且 ≥1.0s），过滤动画/抖动帧
                if forced_sync:
                    gate_frames, gate_sec = FORCE_SYNC_MIN_FRAMES, FORCE_SYNC_STABLE_SEC
                else:
                    gate_frames, gate_sec = STABLE_MIN_FRAMES, STABLE_MIN_SEC
                confirmed = wait_for_board_stable(
                    analysis_board, min_frames=gate_frames, min_sec=gate_sec, abort=is_stale
                )
                if is_stale():
                    logger.debug("局面稳定等待期间已有更新局面，跳过过期分析")
                    return
                if not confirmed:
                    logger.warning(
                        f"局面稳定确认超时（{gate_frames} 帧 / {gate_sec:.2f}s），继续分析但自动走子会复核: "
                        f"{verify_fen}"
                    )
                elif gate_sec >= FORCE_SYNC_STABLE_SEC:
                    logger.info(f"强制同步后局面稳定复核通过（≥{gate_sec:.1f}s），按该局面分析")

                # ② 节奏与引擎搜索（简单局面快、难局面慢；总强度由界面强度参数决定）
                #    优先用 analyze_with_pace：一次搜索里先探测难度、到点再决定总思考时长，
                #    不再先单独探测 0.6s 再重新开始正式思考（每步省掉一段串行等待）。
                engine_params = {}
                param_getter = getattr(self.context, "get_engine_params", None)
                if callable(param_getter):
                    try:
                        engine_params = param_getter() or {}
                    except Exception:
                        engine_params = {}
                pace_state = {"difficulty": None, "think_ms": None}

                def _plan_from_probe(probe_info):
                    diff = estimate_difficulty(
                        analysis_board,
                        probe_info if isinstance(probe_info, dict) else None,
                        is_red,
                        fen=engine_fen if not use_startpos else None,
                    )
                    th = adaptive_think_ms(engine_params, diff)
                    pace_state["difficulty"] = diff
                    pace_state["think_ms"] = th
                    return th

                # [Watchdog] 看门狗定时器，防止引擎计算超时卡死（30 秒，早于引擎内部 35 秒兜底）
                watchdog_timer = threading.Timer(30.0, self.engine.stop_analysis)
                watchdog_timer.start()
                try:
                    analyze_pace = getattr(self.engine, "analyze_with_pace", None)
                    if callable(analyze_pace):
                        try:
                            max_think_ms = int(think_range_ms(engine_params)[1])
                        except Exception:
                            max_think_ms = 9000
                        res = analyze_pace(
                            engine_fen,
                            is_red,
                            use_startpos=use_startpos,
                            is_newgame=is_newgame,
                            display_callback=callback,
                            abort_check=is_stale,
                            probe_ms=PROBE_MS,
                            multipv=PROBE_MULTIPV,
                            max_ms=max_think_ms,
                            plan=_plan_from_probe,
                        ) or {}
                        move = res.get("move", "") or ""
                        fen = res.get("fen", "") or ""
                        pvs = res.get("pvs") or []
                        probe = res.get("probe")
                        probe = probe if isinstance(probe, dict) else None
                        difficulty = pace_state["difficulty"]
                        if difficulty is None:
                            difficulty = estimate_difficulty(
                                analysis_board,
                                probe,
                                is_red,
                                fen=engine_fen if not use_startpos else None,
                            )
                        think_ms = pace_state["think_ms"] or res.get("think_ms") or 0
                        if not think_ms:
                            think_ms = adaptive_think_ms(engine_params, difficulty)
                        logger.info(
                            f"节奏: 难度 {difficulty:.2f} → 思考 {think_ms / 1000:.1f}s "
                            f"(probe lines={probe.get('lines') if probe else '?'}, "
                            f"gap={probe.get('gap') if probe else '?'}, forced_sync={forced_sync}, "
                            f"引擎实耗 {res.get('elapsed_ms', 0)}ms)"
                        )
                        if res.get("aborted"):
                            logger.debug(f"丢弃过期分析结果: {move}")
                            return
                        if res.get("unsupported"):
                            logger.warning(
                                f"引擎拒绝该局面（非法/不受支持，如非行棋方可吃将），跳过分析: {verify_fen}"
                            )
                            return
                    else:
                        # 兼容没有 analyze_with_pace 的引擎/测试替身：老的「探测 + 正式思考」两段式
                        probe = None
                        probe_fn = getattr(self.engine, "probe_position", None)
                        if callable(probe_fn):
                            try:
                                probe = probe_fn(
                                    engine_fen,
                                    is_red,
                                    use_startpos=use_startpos,
                                    probe_ms=PROBE_MS,
                                    multipv=PROBE_MULTIPV,
                                    abort_check=is_stale,
                                )
                            except Exception as e:
                                logger.debug(f"难度探测异常（按默认难度处理）: {e}")
                                probe = None
                        if is_stale():
                            return
                        probe = probe if isinstance(probe, dict) else None
                        difficulty = estimate_difficulty(
                            analysis_board,
                            probe,
                            is_red,
                            fen=engine_fen if not use_startpos else None,
                        )
                        think_ms = adaptive_think_ms(engine_params, difficulty)
                        logger.info(
                            f"节奏: 难度 {difficulty:.2f} → 思考 {think_ms / 1000:.1f}s "
                            f"(probe lines={probe.get('lines') if probe else '?'}, "
                            f"gap={probe.get('gap') if probe else '?'}, forced_sync={forced_sync})"
                        )
                        # 执行阻塞式分析（引擎只吃当前局面的裸 FEN，movetime_ms 为按难度换算的思考时间）
                        move, fen, pvs = self.engine.get_bestmove(
                            engine_fen,
                            is_red,
                            callback,
                            use_startpos=use_startpos,
                            is_newgame=is_newgame,
                            moves=None,
                            multipv=1,
                            abort_check=is_stale,
                            movetime_ms=think_ms,
                        )
                finally:
                    # 无论成功或异常，必须取消定时器
                    watchdog_timer.cancel()

                # 搜索期间又来了更新的局面请求：丢弃这次过期结果
                if is_stale():
                    logger.debug(f"丢弃过期分析结果: {move}")
                    return
                
                # 存储备选着法
                self.checker.last_pvs = pvs
                
                # 检查着法有效性
                if not move or len(move) != 4:
                    logger.warning(f"Engine returned invalid move: '{move}', fen={verify_fen}, moves={moves}")
                    message_bus.publish(Message(MessageType.ERROR, f"引擎未返回有效着法"))
                    return
                
                # 转换并推送结果
                chinese_move = utils.convert_move_to_chinese(
                    move, analysis_board or self.checker.last_board_array_for_engine, is_red
                )
                
                # 如果着法无效（起点无棋子或是对方棋子），跳过推送
                if chinese_move is None:
                    logger.warning(f"着法转换失败(无效/非法): {move} on board_fen={verify_fen}")
                    return
                
                logger.debug(f"Engine Analysis Done: {move}")
                
                # 检查是否已在结算画面
                if self.checker.in_settlement_screen:
                    logger.info(f"检测到结算画面，忽略着法推送: {move}")
                    return

                message_bus.publish(Message(MessageType.MOVE_TEXT, chinese_move))
                # board_array / auto_execute 供「自动走子」使用：
                # 只对主推荐着法自动点击；局面快照用于点击前校验推荐未过期；
                # difficulty 决定落子前随机等待的伸缩；confirm_sec 为点击前要求
                # 局面保持稳定一致的最短时间（强制同步后的额外复核）。
                message_bus.publish(Message(
                    MessageType.MOVE_CODE, move,
                    is_red=is_red,
                    auto_execute=True,
                    board_array=[row[:] for row in analysis_board] if analysis_board else None,
                    difficulty=difficulty,
                    think_ms=think_ms,
                    confirm_sec=FORCE_SYNC_STABLE_SEC if forced_sync else 0.0,
                ))
                message_bus.publish(Message(MessageType.STATUS, "推荐走法："))
                
            except Exception as e:
                logger.error(f"引擎分析失败: {str(e)}")
                message_bus.publish(Message(MessageType.ERROR, f"引擎分析失败: {str(e)}"))
        
        # 5. 启动后台线程
        analysis_thread = threading.Thread(target=run_analysis, daemon=True)
        analysis_thread.start()
        
        return BoardAnalysisState()


def start_process_worker(process_queue, result_queue, stop_event=None):
    result_dict = {}
    result_lock = threading.Lock()
    result_ready = threading.Condition(result_lock)
    NUM_WORKERS = 2

    def process_worker():
        # 处理棋盘截图,转为局面数组, 并检查局面状态
        while True:
            if stop_event and stop_event.is_set():
                break
            item = process_queue.get()  # 阻塞等待任务
            if item == "STOP":
                break
            try:
                capture_time, screenshot = item

                # 过滤在 RETRY 之前截图的帧
                if capture_time < context.discard_before_timestamp:
                    logger.debug(f"丢弃过期帧 (截图时间 {capture_time:.3f} < RETRY时间 {context.discard_before_timestamp:.3f})")
                    continue

                result = ChessProcess.from_context(context)._process_image(screenshot, capture_time)
                with result_lock:
                    result_dict[capture_time] = result
                    result_ready.notify_all()
            except Exception as e:
                # 单帧异常不能杀死工作线程，否则整条流水线永久停摆
                logger.error(f"识别工作线程单帧异常(已跳过): {e}")
            finally:
                process_queue.task_done()

    def result_sort_worker():
        # 按时间戳给结果排序
        # 等待用带超时的 wait：停止时能及时退出，避免每次"停止/再开始"残留一条
        # 永久阻塞在 Condition.wait() 上的旧线程。
        while not (stop_event and stop_event.is_set()):
            try:
                with result_lock:
                    if not result_dict:
                        result_ready.wait(timeout=0.5)
                    if not result_dict:
                        continue
                    # 按时间戳排序，最早的最先处理
                    earliest_time = min(result_dict.keys())
                    process_result = result_dict.pop(earliest_time)
                result_queue.put(process_result)
            except Exception as e:
                logger.error(f"排序工作线程异常(已恢复): {e}")
                time.sleep(0.2)

    def result_handler_worker():
        # 对不同局面状态分发处理
        last_result_time = time.time()
        last_valid_activity_time = time.time() # [Auto-Stop] 最后一次有效活动时间
        settle_start = None
        
        while True:
            if stop_event and stop_event.is_set():
                break
            try:
                # 使用超时获取结果，避免无限等待
                process_result = result_queue.get(timeout=1.0)
                if process_result == "STOP":
                    break
                
                if process_result:
                    # 1. 处理状态分发
                    if process_result.board_status is not None or process_result.is_settlement_screen:
                        proc = ChessProcess.from_context(context)
                        proc._handle_status(process_result)
                    
                    # 2. [Auto-Stop] 更新有效活动时间
                    # 只要不是结算画面，且 BoardStatus 存在且为 Active 状态，就视为"活跃"
                    if not process_result.is_settlement_screen and \
                       process_result.board_status is not None and \
                       process_result.board_status.is_active:
                        last_valid_activity_time = time.time()
                    # 结算画面说明对局仍在（局间等待/匹配），不应触发自动停止，
                    # 否则下一局开始后助手已停摆，需要用户手动点开始。
                    if process_result.is_settlement_screen:
                        last_valid_activity_time = time.time()
                    # 窗口在但帧被丢弃（坏帧/识别失败）也算对局仍在，避免局间误自动停止
                    if process_result.board_array is None and not process_result.is_settlement_screen:
                        last_valid_activity_time = time.time()
                        # 结算/空盘持续过久可能是窗口移动后区域失效：定期重新锚定
                        now = time.time()
                        if settle_start is None:
                            settle_start = now
                        elif now - settle_start > 20.0:
                            logger.warning("空盘/结算持续超过20秒，后台重新锚定棋盘区域")
                            try:
                                from app.chess.board_locator import schedule_board_relocate
                                schedule_board_relocate("empty_20s")
                            except Exception as e:
                                logger.debug(f"re-locate failed: {e}")
                            settle_start = now
                    else:
                        settle_start = None
                
                result_queue.task_done()
                last_result_time = time.time()  # 更新最后获取结果的时间
            except queue.Empty:
                # 检查是否超过30秒没有获取到结果 (Keep Alive)
                current_time = time.time()
                if current_time - last_result_time > 30.0:
                    message_bus.publish(Message(MessageType.RETRY_CAPTURE, "Keep-Alive"))
                    last_result_time = current_time  # 重置 Keep Alive 计时器
                    # 监督：任何工作线程静默死亡都会让流水线永久停摆，这里自动复活
                    for name, target in worker_specs:
                        th = workers.get(name)
                        if th is None or not th.is_alive():
                            logger.warning(f"工作线程 {name} 已死亡，自动重启")
                            spawn(name, target)

                # [Smart Auto-Stop] 智能自动停止
                # 如果连续 180秒 没有处理过任何"正常有效"的局面 (Valid Activity)，则停止
                if current_time - last_valid_activity_time > 180.0:
                    logger.info("智能自动停止触发: 超过180秒无有效对局活动") 
                    # 直接 break 退出循环，停止线程
                    message_bus.publish(Message(MessageType.STOP))
                    break

            except Exception as e:
                logger.error(f"结果处理线程出错: {e}")

    threads = []
    worker_specs = []
    workers = {}

    def spawn(name, target):
        t = threading.Thread(target=target, daemon=True, name=name)
        t.start()
        workers[name] = t
        threads.append(t)
        return t

    for idx in range(NUM_WORKERS):
        worker_specs.append((f"proc-{idx}", process_worker))
        spawn(f"proc-{idx}", process_worker)
    worker_specs.append(("sort", result_sort_worker))
    spawn("sort", result_sort_worker)
    spawn("handler", result_handler_worker)

    return threads

