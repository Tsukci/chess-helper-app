from app.chess.recognizer import ChessRecognizer
from app.chess.message import Message, MessageType, MessageContent, TurnState
from app.chess.message_bus import message_bus
from app.chess.context import context
from app.chess.checker import BoardStatus
from app.tools import utils
from app.tools.log_config import get_logger
from pprint import pformat
from typing import Tuple, Optional, Dict, Any, List
from dataclasses import dataclass
import threading, queue, time

logger = get_logger(__name__)

# 时域锁存：深红皮肤下单帧识别会在两个变体间跳变（颜色翻/光环呼吸），
# 逐帧喂给 checker 会导致轮次判断反复翻转、界面不停刷新。
# 只有"同一新画面连续出现 2 帧"才切换锁存状态；单帧误判与交替抖动永远不被采纳，
# 真实走棋在连续 2 帧确认后一次性生效（延迟约 0.4-0.6 秒）。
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
        if _VOTE_COUNT >= 2:
            _VOTE_STATE = [row[:] for row in board]
            _VOTE_PEND = None
            _VOTE_COUNT = 0
        return [row[:] for row in _VOTE_STATE]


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
                return BoardAnalysisState(timestamp=capture_time, is_settlement_screen=True)
            if was_settlement and board is not None:
                # board reappeared after settlement: re-anchor to the live window
                try:
                    from app.chess.board_locator import BoardLocator
                    BoardLocator().handle_locating_board_tasks()
                except Exception as e:
                    logger.debug(f"re-locate after settlement failed: {e}")
            
            # 识别失败且不在结算状态，直接返回
            if board is None:
                return BoardAnalysisState(timestamp=capture_time)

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
                 self.context.discard_before_timestamp = time.time()  # 过滤旧帧
                 message_bus.publish(Message(MessageType.RETRY_CAPTURE, f"画面异常: {len(fatal_errors)}处错误"))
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
        if status is not None and not status.is_illegal_board:
            self._illegal_storm_start = None
        if status is not None:
            message = status.message
            logger.warning(f"转入非法状态处理，原因: {message}")
            if status.is_illegal_board and state.board_array:
                logger.debug("非法局面数组: " + " / ".join(
                    "".join(c if c != '-' else '.' for c in row) for row in state.board_array
                ) + f" | is_red={self.checker.is_red}")
            
            # --- 强制同步逻辑 ---
            # 只要是连续非法，无论原因是什么，都进行计数
            self.checker.consecutive_drops += 1
            logger.debug(f"连续丢帧计数: {self.checker.consecutive_drops}")

            if self.checker.consecutive_drops > 2:
                # 识别抖动会让数组在两个变体间跳变；优先等连续两帧相同再同步，
                # 长时间不稳定时放宽阈值，避免永久卡死
                arr = state.board_array
                prev = getattr(self, '_last_illegal_array', None)
                self._last_illegal_array = [r[:] for r in arr] if arr else None
                same_as_prev = prev is not None and arr is not None and prev == arr
                threshold = 2 if same_as_prev else 6
            else:
                threshold = 2
            if self.checker.consecutive_drops > threshold:
                # 非法局面（棋子数量/位置非法）不能强制同步
                if status.is_illegal_board:
                    now = time.time()
                    start = getattr(self, '_illegal_storm_start', None)
                    if start is None:
                        self._illegal_storm_start = now
                    elif now - start > 6.0:
                        # 增量缓存/锁存可能把一次误判锁死；超时后全量重识别自救
                        logger.warning("非法局面持续超过6秒，清空识别缓存与锁存重新识别")
                        try:
                            self.recognizer.reset_cache()
                        except Exception as e:
                            logger.debug(f"reset cache failed: {e}")
                        _temporal_vote(None, True)
                        self._illegal_storm_start = now
                    logger.debug(f"拒绝强制同步(非法局面)，继续重试。: {message}")
                    self.context.discard_before_timestamp = time.time()
                    message_bus.publish(Message(MessageType.RETRY_CAPTURE, message))
                    return BoardAnalysisState()
                
                # 非法移动可以强制同步
                logger.debug("触发强制同步(非法移动)! 强制接受当前局面.")
                self.checker.force_sync_board(state.board_array)
                self.checker.consecutive_drops = 0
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
                
                # 否则（对方走棋 或 无法判断的非法移动），默认触发引擎分析
                return self._get_engine_move(fen_str, "", state, callback, is_newgame_override=True)
            
            # --- 非强制同步的非法局面处理 ---
            self.context.discard_before_timestamp = time.time()  # 过滤旧帧
            message_bus.publish(Message(MessageType.RETRY_CAPTURE, message))
            logger.debug(f"非法局面: {message}")
        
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
    def _fen_plausible(fen):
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
        return True

    def _get_engine_move(self, fen_str, moves, state, callback, is_newgame_override=False) -> BoardAnalysisState:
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
        
        # 3. 准备参数
        # [Engine Correction] 
        # 必须严格区分"当前画面FEN"(用于验证)和"引擎起始FEN"(用于计算)
        # 如果提供了历史 moves，引擎必须从 Anchor (Startpos 或 BaseFEN) 开始计算，绝对不能从当前FEN开始加Moves
        verify_fen = fen_str if fen_str else (self.context.base_fen if self.context.base_fen else "startpos")
        
        engine_fen = None
        use_startpos = False
        
        if moves:
            # 模式A: 连续模式 (有历史) -> 忽略传入的当前FEN，强制从Anchor开始
            engine_fen = self.context.base_fen
            use_startpos = (engine_fen is None)
        else:
            # 模式B: 静态模式 (无历史/强制重置) -> 使用传入的当前FEN作为起点
            engine_fen = fen_str if fen_str else self.context.base_fen
            use_startpos = (engine_fen is None)

        # 局面不连续时（强制同步、历史重置等），必须发送 newgame 命令
        is_newgame = is_newgame_override or state.board_status.is_new_game
        is_red = self.checker.is_red
        
        # [DEBUG] 追踪关键状态
        logger.debug(f"Analysis Context: IsNewGame={is_newgame}, IsRed={is_red}")
        logger.debug(f"  EngineFEN: {engine_fen if engine_fen else 'startpos'}")
        logger.debug(f"  VerifyFEN: {verify_fen}")
        logger.debug(f"  Moves: {moves}")

        # 识别错误可能产出不合法 FEN（缺将帅/兵在底线/子数超限/白脸将），
        # 送给引擎会导致崩溃或 (none)；这里先校验，不合法就静默跳过本轮分析
        if engine_fen and not self._fen_plausible(engine_fen):
            logger.debug(f"跳过引擎分析: FEN 不合法 {engine_fen}")
            return BoardAnalysisState()
        
        # 4. 定义后台任务
        self._analysis_seq += 1
        analysis_seq = self._analysis_seq

        def is_stale():
            return analysis_seq != self._analysis_seq

        def run_analysis():
            try:
                # 已有更新的局面请求时直接放弃，避免旧线程白占引擎
                if is_stale():
                    logger.debug("跳过过期分析请求（已有更新局面）")
                    return

                # [Watchdog] 启动看门狗定时器，防止引擎计算超时卡死
                # 设定30秒超时（比引擎内部35秒超时提前5秒panic）
                watchdog_timer = threading.Timer(30.0, self.engine.stop_analysis)
                watchdog_timer.start()
                
                try:
                    # 执行阻塞式分析
                    move, fen, pvs = self.engine.get_bestmove(
                        engine_fen,
                        is_red,
                        callback, 
                        use_startpos=use_startpos,
                        is_newgame=is_newgame, 
                        moves=moves,
                        multipv=1,
                        abort_check=is_stale,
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
                chinese_move = utils.convert_move_to_chinese(move, self.checker.last_board_array_for_engine, is_red)
                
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
                message_bus.publish(Message(MessageType.MOVE_CODE, move, is_red=is_red))
                message_bus.publish(Message(MessageType.STATUS, "推荐走法："))
                
            except Exception as e:
                logger.error(f"引擎分析失败: {str(e)}")
                message_bus.publish(Message(MessageType.ERROR, f"引擎分析失败: {str(e)}"))
        
        # 5. 启动后台线程
        analysis_thread = threading.Thread(target=run_analysis, daemon=True)
        analysis_thread.start()
        
        return BoardAnalysisState()

    def request_alternative_move(self):
        """
        请求变招（获取第二好的着法）。
        必须在有最近的一步棋分析后调用。
        """
        if not hasattr(self.checker, 'last_fen_str') or not self.checker.last_fen_str:
             logger.error("无法变招：没有最近的棋盘状态")
             return

        logger.debug("用户请求变招 (MultiPV=2)...")
        
        try:
             # 复用上次的 history 和 FEN
             # MoveHistory 没有 get_all_moves 方法，需要手动提取
             move_records = self.history.all_moves()
             all_moves = " ".join([r.move for r in move_records if r.move])
             fen_str = self.checker.last_fen_str
             
             # 调用引擎获取前2名
             best_move, fen, pvs = self.engine.get_bestmove(
                fen_str, 
                self.checker.is_red, 
                None, 
                use_startpos=(self.context.base_fen is None), 
                moves=all_moves,
                multipv=2
             )
             
             # 获取第二好的着法
             alt_move = None
             # pvs 是按 rank 排序的 list
             # pvs[0] 是最佳, pvs[1] 是次佳
             if len(pvs) >= 2:
                 alt_move = pvs[1]  # get_bestmove 返回的是 move 字符串列表
             elif len(pvs) == 1:
                 # 只有一招？那也没办法变
                 logger.warning("只有唯一着法，无法变招")
                 return
             
             if alt_move:
                 logger.debug(f"变招成功: {alt_move}")
                 # 转换并推送
                 chinese_move = utils.convert_move_to_chinese(alt_move, self.checker.last_board_array_for_engine, self.checker.is_red)
                 
                 # 如果着法无效，跳过推送
                 if chinese_move is None:
                     return
                 
                 # 加上 "(变)" 前缀以示区别
                 message_bus.publish(Message(MessageType.MOVE_TEXT, f"🥈 {chinese_move}"))
                 message_bus.publish(Message(MessageType.MOVE_CODE, alt_move, is_red=self.checker.is_red))
             else:
                 logger.debug("未找到变招")

        except Exception as e:
            logger.error(f"变招失败: {e}")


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
                            logger.warning("空盘/结算持续超过20秒，重新锚定棋盘区域")
                            try:
                                from app.chess.board_locator import BoardLocator
                                BoardLocator().handle_locating_board_tasks()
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

