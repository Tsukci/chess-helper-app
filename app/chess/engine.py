import time
import os
import sys
import queue
import subprocess
import threading
from typing import Optional, Tuple, List, Callable
from app.chess.message import Message, MessageType, MessageContent
from app.chess.context import context
from app.chess.pace import (
    THINK_EASY_FACTOR,
    THINK_HARD_FACTOR,
    THINK_MAX_MS,
    THINK_MIN_MS,
    PROBE_MS,
    PROBE_MULTIPV,
)
from app.tools.utils import resource_path
from app.tools.log_config import get_logger

logger = get_logger(__name__)

# depth 模式换算成有界时间预算（毫秒）的参数：
# Pikafish 同时收到 depth 与 movetime 时会忽略 movetime，而不设上限的深搜在复杂
# 局面可能超过 35 秒读超时，表现为"引擎未返回有效着法"，因此统一换算成限时搜索。
# 实测 1.5 s 可达 depth 24、3 s 可达 depth 27，默认 depth 20 换算为 3 s，
# 既足够强又让推荐箭头更快出现（原 400 ms/单位、20 → 8 s 明显偏慢）。
DEPTH_MS_PER_UNIT = 150
DEPTH_MIN_MOVETIME_MS = 2000
DEPTH_MAX_MOVETIME_MS = 8000
# 界面强度滑条的 depth 范围：只覆盖实际有效区间（再低也是 2 秒下限，再高也是 8 秒上限）。
# 最左 = 最快（2 秒基础预算），最右 = 顶格（8 秒基础预算）。
SLIDER_MIN_DEPTH = max(1, DEPTH_MIN_MOVETIME_MS // DEPTH_MS_PER_UNIT)   # 13 -> 1950ms 钳到 2000ms
# 向上取整：53*150=7950 还差 50ms 到顶，54*150=8100 才会被钳成正好 8000（顶格）
SLIDER_MAX_DEPTH = max(SLIDER_MIN_DEPTH, -(-DEPTH_MAX_MOVETIME_MS // DEPTH_MS_PER_UNIT))  # 54 -> 8000ms
MOVETIME_MIN_MS = 1000
MOVETIME_MAX_MS = 60000
DEFAULT_MOVETIME_MS = 3000
ENGINE_START_ATTEMPTS = 3
ENGINE_START_RETRY_DELAY = 0.3
# 连续多少次 start() 完整失败（每次含 ENGINE_START_ATTEMPTS 次尝试）后请求重启整个助手。
RESTART_AFTER_START_FAILURES = 2


def resolve_go_command(engine_params=None) -> Tuple[str, str]:
    """把界面/配置里的引擎参数解析成实际发送给 Pikafish 的 (go 参数, 值)。

    - ``goParam == "movetime"``：直接使用毫秒数（限制在 1–60 秒）；
    - ``goParam == "depth"``（或未知/缺省）：把深度意图换算成有界时间预算
      ``clamp(depth * 150, 2000, 8000)`` 毫秒，例如 depth=20 → movetime 3000；
    - 非法数值回退到安全默认值，绝不把坏字符串发给引擎。
    """
    params = engine_params or {}
    go_param = params.get('goParam') or 'depth'
    if go_param not in ('depth', 'movetime'):
        go_param = 'depth'

    if go_param == 'depth':
        try:
            depth = int(params.get('depth', 20) or 20)
        except (TypeError, ValueError):
            return 'movetime', str(DEFAULT_MOVETIME_MS)
        budget = max(DEPTH_MIN_MOVETIME_MS, min(DEPTH_MAX_MOVETIME_MS, depth * DEPTH_MS_PER_UNIT))
        return 'movetime', str(budget)

    try:
        ms = int(params.get('movetime', DEFAULT_MOVETIME_MS) or DEFAULT_MOVETIME_MS)
    except (TypeError, ValueError):
        ms = DEFAULT_MOVETIME_MS
    ms = max(MOVETIME_MIN_MS, min(MOVETIME_MAX_MS, ms))
    return 'movetime', str(ms)


def think_range_ms(engine_params=None) -> Tuple[int, int]:
    """按当前 depth/movetime 设置算出的「简单 / 困难」思考时间上下限（毫秒）。"""
    _param, value = resolve_go_command(engine_params)
    try:
        base = int(value)
    except (TypeError, ValueError):
        base = DEFAULT_MOVETIME_MS

    def _clamp(ms: float) -> int:
        return int(max(THINK_MIN_MS, min(THINK_MAX_MS, round(ms))))

    return _clamp(base * THINK_EASY_FACTOR), _clamp(base * THINK_HARD_FACTOR)


def clamp_slider_depth(value) -> int:
    """把任意配置里的 depth 规整到界面强度滑条的取值范围（最左=最快，最右=顶格）。"""
    try:
        depth = int(float(value))
    except (TypeError, ValueError):
        depth = 20
    return max(SLIDER_MIN_DEPTH, min(SLIDER_MAX_DEPTH, depth))


def describe_strength_slider(engine_params=None) -> str:
    """强度滑条的悬停说明：方向语义 + 当前档位对应的思考时间。"""
    params = engine_params or {}
    depth = clamp_slider_depth(params.get("depth", 20))
    at_cap = "（已到顶格）" if depth >= SLIDER_MAX_DEPTH else ""
    return (
        f"强度滑条：往左越快、往右越强，最右为顶格{at_cap}｜"
        f"{describe_engine_budget({**params, 'goParam': 'depth', 'depth': str(depth)})}"
    )


def describe_engine_budget(engine_params=None) -> str:
    """给界面用的可读说明，例如 ``depth 20（引擎搜索深度 20 层/半步）→ 思考 1.6–5.2 秒``。"""
    params = engine_params or {}
    easy, hard = think_range_ms(params)
    raw_go = params.get('goParam') or 'depth'
    if raw_go == 'depth':
        depth_raw = params.get('depth', '20')
        try:
            depth_val = int(depth_raw)
        except (TypeError, ValueError):
            depth_val = int(DEFAULT_ENGINE_PARAMS.get('depth', 20))
        max_depth = DEPTH_MAX_MOVETIME_MS // DEPTH_MS_PER_UNIT  # 53：再大也是 8 秒预算
        cap_note = "，已到时间上限（再调大基本不再变强）" if depth_val >= max_depth else ""
        return (
            f"depth {depth_raw}（引擎搜索深度约 {depth_raw} 层/半步，越大越强）→ "
            f"思考 {easy / 1000:.1f}–{hard / 1000:.1f} 秒"
            f"（简单快、困难慢）{cap_note}"
        )
    return f"思考 {easy / 1000:.1f}–{hard / 1000:.1f} 秒（简单快、困难慢）"


def _score_from_info_line(line: str):
    """从一行引擎 info 解析 ``(multipv, score)``；score 为行棋方视角的厘兵值，
    将杀换算成大分（正=行棋方胜，负=行棋方负）。无法解析返回 None。"""
    if not isinstance(line, str) or not line.startswith("info ") or line.startswith("info string"):
        return None
    if " multipv " not in line or " score " not in line:
        return None
    parts = line.split()
    try:
        mpv = int(parts[parts.index("multipv") + 1])
        idx = parts.index("score")
        kind = parts[idx + 1]
        raw = parts[idx + 2]
    except (ValueError, IndexError):
        return None
    try:
        val = int(raw)
    except ValueError:
        return None
    if kind == "cp":
        score = val
    elif kind == "mate":
        if val == 0:
            score = -20000
        else:
            score = (20000 - abs(val) * 10) * (1 if val > 0 else -1)
    else:
        return None
    return mpv, score


def parse_multipv_scores(lines, multipv: int = PROBE_MULTIPV) -> dict:
    """解析探测输出里的各候选评分：返回 ``{'lines': 候选数, 'scores': [...], 'gap': 分差}``。"""
    scores = {}
    for line in lines or []:
        parsed = _score_from_info_line(line)
        if not parsed:
            continue
        mpv, score = parsed
        if 1 <= mpv <= max(1, int(multipv)):
            scores[mpv] = score
    ordered = [scores[k] for k in sorted(scores)]
    gap = None
    if len(ordered) >= 2:
        gap = abs(ordered[0] - ordered[1])
    return {"lines": len(ordered), "scores": ordered, "gap": gap}


class ChessEngine:
    """中国象棋引擎类，封装了与Pikafish引擎的交互"""
    
    def __init__(self, engine_path: str = None, threads: int = 4, hash_size: int = 256):
        """
        初始化象棋引擎
        
        Args:
            engine_path: 引擎可执行文件路径，如果为None则使用默认路径
            threads: 引擎使用的线程数
            hash_size: 引擎哈希表大小(MB)
        """
        self.engine_path = engine_path or self._get_default_engine_path()
        self.threads = threads
        self.hash_size = hash_size
        self.process: Optional[subprocess.Popen] = None
        self.lock = threading.Lock()
        self.analysis_lock = threading.Lock()
        self.is_initialized = False
        self._line_queue: Optional[queue.Queue] = None
        self._reader_thread: Optional[threading.Thread] = None
        self._stderr_handle = None
        self._eof_event = threading.Event()  # 引擎 stdout 已 EOF（进程退出或正在退出）
        # 自愈用计数：本进程是否成功启动过引擎 / 连续完整失败次数
        self._ever_started = False
        self._consecutive_start_failures = 0
        # 被 Pikafish 以 "CRITICAL ERROR: ... Unsupported position" 拒绝的局面（如白脸将/
        # 非行棋方可吃将等非法 FEN）。引擎遇到这种局面会直接退出(exit code 1)，
        # 若每次识别到同一垃圾局面都重发就会陷入「启动→崩溃→重启」死循环。
        self._rejected_fens = set()
        
    @staticmethod
    def _resolve_engine_path(p: str) -> str:
        """Windows 下引擎可执行文件带 .exe 后缀，做一次兼容解析"""
        if sys.platform == "win32" and not os.path.exists(p) and os.path.exists(p + ".exe"):
            return p + ".exe"
        return p

    def _get_default_engine_path(self) -> str:
        """获取默认引擎路径"""
        from app.tools.utils import app_data_path

        # 优先使用用户数据目录中的引擎文件
        user_engine_path = self._resolve_engine_path(app_data_path("Pikafish/pikafish"))
        if os.path.exists(user_engine_path) and os.access(user_engine_path, os.X_OK):
            return user_engine_path

        # 备用：使用打包后的资源
        fallback_path = self._resolve_engine_path(resource_path("Pikafish", "src", "pikafish"))
        if os.path.exists(fallback_path):
            return fallback_path

        # 如果都不存在，返回用户数据目录路径（用于首次复制）
        return user_engine_path
    
    def _stderr_log_path(self) -> str:
        """引擎 stderr 落盘路径（用于排查引擎崩溃原因）。"""
        try:
            from app.tools.utils import app_data_path
            path = app_data_path(os.path.join("logs", "pikafish_stderr.log"))
            os.makedirs(os.path.dirname(path), exist_ok=True)
            return path
        except Exception:
            return os.path.join(os.getcwd(), "pikafish_stderr.log")

    def _cleanup_process_locked(self):
        """关闭进程句柄/管道/读线程，调用方需持有 self.lock（或独占该引擎实例）。"""
        proc = self.process
        if proc is not None:
            try:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait(timeout=1)
            except Exception:
                pass
            for stream_name in ("stdin", "stdout", "stderr"):
                stream = getattr(proc, stream_name, None)
                if stream is not None:
                    try:
                        stream.close()
                    except Exception:
                        pass
        handle = getattr(self, "_stderr_handle", None)
        if handle is not None:
            try:
                handle.close()
            except Exception:
                pass
            self._stderr_handle = None
        self._line_queue = None
        self._reader_thread = None

    def _start_reader(self, proc):
        """后台线程把引擎 stdout 行写入队列，读端带超时、不忙等、不阻塞。"""
        q: "queue.Queue" = queue.Queue()
        self._line_queue = q
        # 每次启动独立的 EOF 事件：旧进程的读线程退出时只置旧事件，不会误伤新进程
        eof_event = threading.Event()
        self._eof_event = eof_event

        def _pump():
            try:
                for raw in iter(proc.stdout.readline, ''):
                    if not raw:
                        break
                    q.put(raw.strip())
            except Exception:
                pass
            finally:
                eof_event.set()
                q.put(None)  # EOF：引擎进程已退出

        t = threading.Thread(target=_pump, name="pikafish-reader", daemon=True)
        t.start()
        self._reader_thread = t

    def _read_stderr_tail(self, max_chars: int = 300) -> str:
        """读取引擎 stderr 日志尾部，用于启动失败诊断（不抛异常）。"""
        try:
            path = self._stderr_log_path()
            if os.path.exists(path):
                with open(path, "r", encoding="utf-8", errors="replace") as fh:
                    return fh.read()[-max_chars:].strip()
        except Exception:
            pass
        return ""

    def _drain_line_queue(self):
        """丢弃队列中上一次搜索残留的输出（例如 stop 触发的 bestmove (none)）。"""
        q = self._line_queue
        if q is None:
            return
        while True:
            try:
                q.get_nowait()
            except queue.Empty:
                return

    def _start_once(self, attempt: int = 1) -> None:
        """单次启动尝试（调用方需持有 self.lock）；失败抛异常，由 start() 重试。"""
        self._cleanup_process_locked()
        self.process = None
        self.is_initialized = False

        # 确保可执行权限
        try:
            if os.path.exists(self.engine_path) and not os.access(self.engine_path, os.X_OK):
                os.chmod(self.engine_path, 0o755)
        except Exception:
            pass

        # 引擎 stderr 追加写入文件：既避免管道写满阻塞，也保留历次崩溃现场
        stderr_target = subprocess.DEVNULL
        try:
            self._stderr_handle = open(self._stderr_log_path(), "a", encoding="utf-8", errors="replace")
            self._stderr_handle.write(
                f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} start attempt {attempt} =====\n"
            )
            self._stderr_handle.flush()
            stderr_target = self._stderr_handle
        except Exception:
            self._stderr_handle = None

        popen_kwargs = dict(
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=stderr_target,
            text=True,
            bufsize=1,
        )
        if sys.platform == "win32":
            # 不分配控制台窗口：pythonw/无控制台启动时也能运行，且不会被误关
            popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

        self.process = subprocess.Popen(self.engine_path, **popen_kwargs)
        logger.debug(f"引擎进程已拉起 pid={self.process.pid} path={self.engine_path}")
        self._start_reader(self.process)
        self._initialize_engine()

        if self.process is None or self.process.poll() is not None:
            code = self.process.returncode if self.process is not None else None
            raise RuntimeError(f"引擎启动后立即退出 (exit code={code})")

        self.is_initialized = True

    def start(self) -> bool:
        """启动引擎；对偶发启动失败（如 exit code=5）在内部重试，不把失败甩给下一帧。"""
        with self.lock:
            if self.process is not None and self.process.poll() is None:
                print("引擎已经在运行")
                return True

            # 检查引擎文件是否存在
            if not os.path.exists(self.engine_path):
                logger.error(f"引擎文件不存在: {self.engine_path}")
                return False

            for attempt in range(1, ENGINE_START_ATTEMPTS + 1):
                try:
                    self._start_once(attempt)
                    self._ever_started = True
                    self._consecutive_start_failures = 0
                    if attempt > 1:
                        logger.info(f"引擎启动成功（第 {attempt} 次尝试，前次失败已自动恢复）")
                    else:
                        logger.info("引擎启动成功")
                    return True
                except Exception as e:
                    tail = self._read_stderr_tail()
                    self._cleanup_process_locked()
                    self.process = None
                    self.is_initialized = False
                    if attempt < ENGINE_START_ATTEMPTS:
                        logger.warning(
                            f"引擎启动失败（第 {attempt}/{ENGINE_START_ATTEMPTS} 次尝试）: {e}; "
                            f"stderr 尾部: {tail or '空'}；{ENGINE_START_RETRY_DELAY}s 后重试"
                        )
                        time.sleep(ENGINE_START_RETRY_DELAY)
                    else:
                        logger.error(
                            f"启动引擎时出错（已尝试 {ENGINE_START_ATTEMPTS} 次）: {e}; "
                            f"stderr 日志: {self._stderr_log_path()}，尾部: {tail or '空'}"
                        )
            self._consecutive_start_failures += 1
            self._maybe_request_app_restart()
            return False

    def _maybe_request_app_restart(self) -> bool:
        """连续多次完整失败 + 本进程曾成功启动过引擎 → 当前进程状态已坏（子进程秒退），
        仅靠重试救不回来，请求界面线程自动重启整个助手（重启后实测可恢复）。
        若引擎文件本身缺失/从未成功启动过，则不请求，避免无意义的重启循环。"""
        if self._consecutive_start_failures < RESTART_AFTER_START_FAILURES:
            return False
        if not self._ever_started or not os.path.exists(self.engine_path):
            return False
        try:
            from app.chess.context import request_app_restart
            accepted = request_app_restart(
                f"引擎连续 {self._consecutive_start_failures} 次启动失败"
            )
            if accepted:
                logger.warning(
                    f"引擎在当前进程中持续无法启动（已连续 {self._consecutive_start_failures} 次），"
                    "请求自动重启助手进程"
                )
            else:
                logger.warning("引擎持续无法启动，但处于重启冷却期，暂不重复重启")
            return accepted
        except Exception as e:
            logger.debug(f"请求自动重启失败: {e}")
            return False

    @staticmethod
    def _is_unsupported_position_error(lines) -> bool:
        """引擎输出里是否包含「局面非法/不受支持」的致命错误（Pikafish 会随即退出）。"""
        for ln in lines or []:
            s = str(ln)
            if "CRITICAL ERROR" in s or "Unsupported position" in s:
                return True
        return False

    def _remember_rejected_fen(self, fen_string: str):
        if not fen_string:
            return
        try:
            if len(self._rejected_fens) >= 128:
                self._rejected_fens.clear()
            self._rejected_fens.add(fen_string)
        except Exception:
            pass

    def _ensure_alive(self) -> bool:
        """引擎进程意外退出时自动重启，避免后续分析全部空等超时"""
        if self.process is not None and self.process.poll() is None and not self._eof_event.is_set():
            return True
        if self.process is not None:
            code = self.process.poll()
            logger.warning(f"引擎进程已退出 (exit code={code})，尝试自动重启")
        elif self.is_initialized:
            logger.warning("引擎进程不存在，尝试自动重启")
        self._cleanup_process_locked()
        self.process = None
        self.is_initialized = False
        return self.start()

    def _initialize_engine(self):
        """初始化引擎设置"""
        if not self._send_command('uci'):
            time.sleep(0.15)
            code = self.process.poll() if self.process is not None else None
            raise RuntimeError(f"无法向引擎写入 uci（exit code={code}）")
        lines = self._wait_for_response('uciok', timeout=3)
        if not any('uciok' in ln for ln in lines):
            # 给进程一点点时间让退出码落定，便于日志看到真实原因
            time.sleep(0.15)
            code = self.process.poll() if self.process is not None else None
            raise RuntimeError(
                f"引擎未响应 uci（exit code={code}，最后一次输出: {lines[-3:] if lines else '无输出'}）"
            )

        self._send_command(f'setoption name Threads value {self.threads}')
        self._send_command(f'setoption name Hash value {self.hash_size}')
        # isready 会等引擎把队列里的命令全部处理完才回 readyok，无需额外 sleep
        self._send_command('isready')
        lines = self._wait_for_response('readyok', timeout=5)
        if not any('readyok' in ln for ln in lines):
            raise RuntimeError(f"引擎未响应 isready（最后一次输出: {lines[-3:] if lines else '无输出'}）")

    def quit(self):
        """停止引擎"""
        with self.lock:
            proc = self.process
            stopped = False
            if proc and proc.poll() is None:
                try:
                    # 先尝试发送quit命令让引擎优雅退出
                    self._send_command('quit')
                    # 等待引擎进程自然结束
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    try:
                        proc.terminate()
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                except Exception:
                    try:
                        proc.terminate()
                        proc.wait(timeout=2)
                    except Exception:
                        pass
                stopped = True
            self._cleanup_process_locked()
            self.process = None
            self.is_initialized = False
            if stopped:
                logger.info("引擎已停止")
    
    def _send_command(self, command: str) -> bool:
        """发送命令到引擎；返回是否成功写入（失败时不抛异常）。"""
        if not self.process:
            return False
        try:
            self.process.stdin.write(f'{command}\n')
            self.process.stdin.flush()
            return True
        except (BrokenPipeError, OSError, ValueError) as e:
            # 如果进程已经退出，无法写入（记 debug 便于排查启动即退）
            logger.debug(f"发送命令失败（引擎可能已退出）: {command!r} -> {e}")
            return False

    def stop_analysis(self):
        """发送停止分析命令(用于超时强制停止)"""
        try:
            self._send_command('stop')
            logger.info("Sent 'stop' command to engine")
        except Exception as e:
            logger.error(f"Failed to send stop command: {e}")
    
    def _wait_for_response(self, keyword: str, timeout: float = 1.0) -> List[str]:
        """等待引擎响应，直到包含指定关键字（基于读线程队列，带真实超时）。"""
        q = self._line_queue
        if q is None:
            return []

        lines = []
        deadline = time.time() + max(0.0, timeout)
        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                raw = q.get(timeout=remaining)
            except queue.Empty:
                break
            if raw is None:  # EOF：引擎进程已退出
                break
            lines.append(raw)
            if keyword in raw:
                break
        return lines
    
    def new_game(self):
        """开始新游戏"""
        if not self.is_initialized:
            raise RuntimeError("引擎未初始化")
        
        self._send_command('ucinewgame')
        self._send_command('isready')
        self._wait_for_response('readyok', timeout=3)
    
    def _position(self, fen_string: str, use_startpos: bool = True, moves: Optional[str] = None):
        """发送 position 命令。

        注意：**故意忽略 moves 参数，永远只发送裸局面**。
        Pikafish 对「与 FEN 不匹配的非法着法序列」会打印 CRITICAL ERROR: Illegal move
        并直接退出（exit code 1）；识别抖动时历史着法常含非法着法，曾反复触发崩溃，
        而崩溃又会触发本进程"子进程秒退"的异常状态（见 docs/AI_HANDOFF.md §6.3.1 / §6.3.2）。
        引擎仅凭 FEN + 行棋方就能给出正确的推荐着法，丢失重复局面/50 步等历史信息可忽略。
        """
        if use_startpos:
            cmd = "position startpos"
        else:
            cmd = f"position fen {fen_string}"
        self._send_command(cmd)

    def _go(self, param: str, value: str) -> Tuple[List[str], str, List[dict]]:
        """
        发送go命令和读取结果
        """
        # 清掉上一次分析残留的输出（stop 触发的 bestmove (none) 等）
        self._drain_line_queue()
        self._send_command(f"go {param} {value}")
        return self._read_output_with_timeout(35)

    def get_bestmove(self, fen: str, side: bool, display_callback: Optional[Callable] = None, *, use_startpos: bool = True, is_newgame: bool = False, moves: Optional[str] = None, multipv: int = 1, abort_check: Optional[Callable[[], bool]] = None, movetime_ms: Optional[int] = None) -> Tuple[str, str, List[str]]:
        """获取最佳走法
        Args:
            abort_check: 可选回调；拿到分析锁后发现本次分析已过期（有更新的局面请求）时返回 True，
                         直接放弃本轮，避免排队堆积的旧请求逐个再耗一次思考时间。
            movetime_ms: 可选的本轮显式思考时间（毫秒，按难度换算好的值）；不传则按配置换算。
        Returns:
            (best_move, fen_string, pvs_list)
        """
        # 尝试获取分析锁
        # 如果获取失败，说明有其他线程正在分析，发送stop尝试中断它
        if not self.analysis_lock.acquire(blocking=False):
            # print("Debug - 引擎正忙，尝试通过发送 stop 中断...")
            self._send_command('stop')
            # 阻塞等待，直到上一个任务释放锁
            self.analysis_lock.acquire()

        try:
            # 排队期间可能已有更新的局面请求，过期任务直接放弃，不再白跑一轮
            if abort_check is not None and abort_check():
                logger.debug("分析请求已过期（已有更新局面），跳过本轮引擎搜索")
                return '', '', []

            # 此时我们拥有独占锁 且 （如果有前任务）前任务已结束
            # 引擎未初始化或已退出时在这里自动重启（必须在锁内，避免并发 start/read 竞态）
            if not self._ensure_alive():
                raise RuntimeError("引擎未初始化或启动失败")

            # 再次发送 stop 确保引擎状态 (对于某些情况可能多余，但比较稳妥)
            self._send_command('stop')
            
            # 设置 MultiPV
            if multipv > 1:
                self._send_command(f'setoption name MultiPV value {multipv}')
            
            fen_string = ''
            if fen:
                fen_string = fen + ' ' + ('w' if side else 'b')
            if fen_string and fen_string in self._rejected_fens:
                logger.warning(f"跳过已知被引擎拒绝的非法局面: {fen_string}")
                return '', fen_string, []
            if movetime_ms is not None:
                try:
                    ms = int(movetime_ms)
                except (TypeError, ValueError):
                    ms = DEFAULT_MOVETIME_MS
                ms = max(MOVETIME_MIN_MS, min(MOVETIME_MAX_MS, ms))
                param, value = 'movetime', str(ms)
            else:
                engine_params = context.get_engine_params()
                param, value = resolve_go_command(engine_params)

            if display_callback:
                display_callback(Message(MessageType.STATUS, MessageContent.ENGINE_THINKING))

            if is_newgame:
                self.new_game()

            # 只发裸 FEN（_position 已忽略 moves），避免非法历史着法让 Pikafish 崩溃
            self._position(fen_string, use_startpos=use_startpos, moves=None)
            lines, best_move, pvs = self._go(param, value)

            # 引擎输出 "CRITICAL ERROR: ... Unsupported position"（例如非行棋方可以吃将）
            # 后会直接退出；这种局面重试多少次都会崩，记住它并直接放弃，避免启动风暴。
            if self._is_unsupported_position_error(lines):
                self._remember_rejected_fen(fen_string)
                logger.warning(
                    f"引擎拒绝该局面（非法/不受支持，如非行棋方可吃将），跳过分析: {fen_string}"
                )
                self._ensure_alive()
                return '', fen_string, []

            # 引擎在分析中意外退出（极端局面/内部错误等）：重启后重试一次
            engine_died = self._eof_event.is_set() or self.process is None or self.process.poll() is not None
            if engine_died and not best_move:
                logger.warning("引擎在分析中意外退出，重启后重试一次")
                if self._ensure_alive():
                    if is_newgame:
                        self.new_game()
                    self._position(fen_string, use_startpos=use_startpos, moves=None)
                    lines, best_move, pvs = self._go(param, value)
                    if self._is_unsupported_position_error(lines):
                        self._remember_rejected_fen(fen_string)
                        logger.warning(f"引擎重试后仍拒绝该局面，跳过分析: {fen_string}")
                        self._ensure_alive()
                        return '', fen_string, []

            # 恢复 MultiPV 为 1 (以免影响后续正常思考)
            if multipv > 1:
                self._send_command('setoption name MultiPV value 1')

            if not lines:
                best_move = None
                # logger.warning("No output received from engine (timeout)")
            else:
                if not best_move:
                     # [FIX] Fallback removal
                     logger.error(f"Engine timeout without bestmove! Raw output len: {len(lines)}")
                     best_move = None
                else:
                    # 调试：打印原始 bestmove 响应
                    print(f"Debug - Engine raw response: {best_move}")
                    start_index = best_move.find('bestmove') + len('bestmove') + 1
                    best_move = best_move[start_index:start_index + 4]
                    
                    # 检查是否为无效着法（如 "(none)" 或 "0000"）
                    if best_move.startswith('(') or best_move == '0000' or not best_move[0].isalpha():
                        print(f"Debug - Engine returned invalid move: {best_move}")
                        best_move = ""  # 返回空，让调用者处理
            
            # 提取 PV 中的第一个着法
            pv_moves = []
            for pv_info in pvs:
                # pv_info is a dict like {'multipv': 1, 'pv_str': 'h2e2 ...', 'score': ...}
                if 'pv_str' in pv_info:
                    moves_list = pv_info['pv_str'].split()
                    if moves_list:
                        pv_moves.append(moves_list[0])

            return best_move, fen_string, pv_moves
            
        finally:
            # 确保释放锁
            self.analysis_lock.release()

    def analyze_with_pace(self, fen: str, side: bool, *, use_startpos: bool = True,
                          is_newgame: bool = False, display_callback: Optional[Callable] = None,
                          abort_check: Optional[Callable[[], bool]] = None,
                          probe_ms: int = PROBE_MS, multipv: int = PROBE_MULTIPV,
                          max_ms: int = DEFAULT_MOVETIME_MS,
                          plan: Optional[Callable[[dict], int]] = None) -> dict:
        """一次搜索同时完成「难度探测 + 正式思考」，替代 probe_position + get_bestmove 两段串行。

        引擎一上来就以 MultiPV 起步搜索（最长预算 max_ms）；到 probe_ms 时用当前 MultiPV
        评分调用 plan(probe) 得到本轮目标思考时间（从开始计时的总毫秒），到点发 stop 取回
        bestmove。这样探测不再额外占用一段独立搜索时间，总耗时 = 目标思考时间而不是
        「探测 0.6s + 正式思考」。

        返回 dict：move / fen / pvs / probe / think_ms / elapsed_ms / aborted /
        unsupported / engine_died / lines。
        """
        try:
            max_ms = int(max(300, min(MOVETIME_MAX_MS, int(max_ms))))
        except (TypeError, ValueError):
            max_ms = DEFAULT_MOVETIME_MS
        res = self._analyze_with_pace_once(
            fen, side, use_startpos=use_startpos, is_newgame=is_newgame,
            display_callback=display_callback, abort_check=abort_check,
            probe_ms=probe_ms, multipv=multipv, max_ms=max_ms, plan=plan,
        )
        # 引擎在搜索中意外退出（极端局面/内部错误等）：重启后重试一次（与 get_bestmove 一致）
        if (res.get("engine_died") and not res.get("move")
                and not res.get("unsupported") and not res.get("aborted")):
            logger.warning("引擎在分析中意外退出，重启后重试一次")
            if self._ensure_alive():
                retry = self._analyze_with_pace_once(
                    fen, side, use_startpos=use_startpos, is_newgame=is_newgame,
                    display_callback=display_callback, abort_check=abort_check,
                    probe_ms=probe_ms, multipv=multipv, max_ms=max_ms, plan=plan,
                )
                if retry.get("unsupported"):
                    self._remember_rejected_fen(retry.get("fen", ""))
                    logger.warning(f"引擎重试后仍拒绝该局面，跳过分析: {retry.get('fen', '')}")
                    retry["move"] = ""
                    return retry
                return retry
        return res

    def _analyze_with_pace_once(self, fen: str, side: bool, *, use_startpos: bool,
                                is_newgame: bool, display_callback: Optional[Callable],
                                abort_check: Optional[Callable[[], bool]],
                                probe_ms: int, multipv: int, max_ms: int,
                                plan: Optional[Callable[[dict], int]]) -> dict:
        result = {"move": "", "fen": "", "pvs": [], "probe": None, "think_ms": 0,
                  "elapsed_ms": 0, "aborted": False, "unsupported": False,
                  "engine_died": False, "lines": []}
        mpv = max(2, int(multipv or PROBE_MULTIPV))
        fen_string = ''
        if fen:
            fen_string = fen + ' ' + ('w' if side else 'b')
        result["fen"] = fen_string

        if not self.analysis_lock.acquire(blocking=False):
            self._send_command('stop')
            self.analysis_lock.acquire()
        try:
            if abort_check is not None and abort_check():
                result["aborted"] = True
                return result
            if not self._ensure_alive():
                raise RuntimeError("引擎未初始化或启动失败")
            if fen_string and fen_string in self._rejected_fens:
                logger.warning(f"跳过已知被引擎拒绝的非法局面: {fen_string}")
                return result

            self._send_command('stop')
            if display_callback:
                display_callback(Message(MessageType.STATUS, MessageContent.ENGINE_THINKING))
            if is_newgame:
                self.new_game()

            self._send_command(f'setoption name MultiPV value {mpv}')
            self._position(fen_string, use_startpos=use_startpos, moves=None)
            self._drain_line_queue()
            q = self._line_queue
            if q is None:
                return result

            t0 = time.monotonic()
            probe_at = max(0.0, float(probe_ms)) / 1000.0
            max_sec = max_ms / 1000.0
            deadline = t0 + max_sec + 1.5      # 兜底硬截止（正常引擎会自己按 movetime 返回）
            self._send_command(f'go movetime {max_ms}')

            lines: List[str] = []
            pvs: dict = {}
            best_move = ''
            probe_info = None
            think_sec: Optional[float] = None
            stop_sent = False
            stop_deadline = 0.0

            while True:
                now = time.monotonic()
                elapsed = now - t0
                if abort_check is not None and abort_check():
                    result["aborted"] = True
                    if self.process is not None and self.process.poll() is None:
                        self._send_command('stop')
                    break
                if think_sec is None and elapsed >= probe_at:
                    # 探测点：用当前 MultiPV 评分估算难度 → 本轮目标思考时间
                    probe_info = parse_multipv_scores(lines, mpv)
                    try:
                        planned_ms = int(plan(probe_info)) if callable(plan) else max_ms
                    except Exception as e:
                        logger.debug(f"节奏计划计算失败（按最大预算处理）: {e}")
                        planned_ms = max_ms
                    think_sec = max(probe_at, min(max_sec, max(0, planned_ms) / 1000.0))
                if think_sec is not None and not stop_sent and elapsed >= think_sec:
                    self._send_command('stop')
                    stop_sent = True
                    stop_deadline = now + 1.5
                if stop_sent and now >= stop_deadline:
                    break
                if now >= deadline:
                    break
                try:
                    output = q.get(timeout=0.02)
                except queue.Empty:
                    if self._eof_event.is_set():
                        result["engine_died"] = True
                        break
                    continue
                if output is None:
                    result["engine_died"] = True
                    break
                if not output:
                    continue
                lines.append(output)
                if output.startswith('info') and ' multipv ' in output and ' pv ' in output:
                    try:
                        parts = output.split()
                        if 'multipv' in parts:
                            mid = int(parts[parts.index('multipv') + 1])
                        else:
                            mid = 1
                        pv_start = parts.index('pv') + 1
                        pv_str = " ".join(parts[pv_start:])
                        if mid != -1:
                            pvs[mid] = {'multipv': mid, 'pv_str': pv_str}
                    except Exception:
                        pass
                if "bestmove" in output:
                    best_move = output
                    break

            # 恢复 MultiPV=1（进程在的话），免得影响后续分析
            try:
                if self.process is not None and self.process.poll() is None:
                    self._send_command('setoption name MultiPV value 1')
            except Exception:
                pass

            result["lines"] = lines
            result["probe"] = probe_info
            result["elapsed_ms"] = int((time.monotonic() - t0) * 1000)
            if not lines and (self._eof_event.is_set() or self.process is None
                              or self.process.poll() is not None):
                result["engine_died"] = True
            if self._is_unsupported_position_error(lines):
                result["unsupported"] = True
                self._remember_rejected_fen(fen_string)
                self._ensure_alive()
                result["move"] = ""
            if best_move and not result["unsupported"]:
                idx = best_move.find('bestmove')
                tokens = best_move[idx + len('bestmove'):].strip().split()
                mv = tokens[0] if tokens else ''
                if mv.startswith('(') or mv == '0000' or not mv or not mv[0].isalpha():
                    mv = ''
                result["move"] = mv
            result["pvs"] = [
                pvs[k]['pv_str'].split()[0]
                for k in sorted(pvs) if pvs[k].get('pv_str')
            ]
            result["think_ms"] = int(think_sec * 1000) if think_sec is not None else result["elapsed_ms"]
            return result
        finally:
            self.analysis_lock.release()

    def probe_position(self, fen: str, side: bool, *, use_startpos: bool = True,
                       probe_ms: int = PROBE_MS, multipv: int = PROBE_MULTIPV,
                       abort_check: Optional[Callable[[], bool]] = None) -> dict:
        """快速 MultiPV 探测：用很短的思考时间取前几名候选着法的评分，供难度估计。

        返回 ``{'lines': 候选数, 'scores': [...], 'gap': 最佳与次佳分差(厘兵)}``；
        无输出/异常返回 ``{}``（调用方按默认难度处理）。任何情况下都不抛异常。
        """
        if not self.analysis_lock.acquire(blocking=False):
            self._send_command('stop')
            self.analysis_lock.acquire()
        try:
            if abort_check is not None and abort_check():
                return {}
            if not self._ensure_alive():
                return {}
            fen_string = ''
            if fen:
                fen_string = fen + ' ' + ('w' if side else 'b')
            if fen_string and fen_string in self._rejected_fens:
                return {}
            self._send_command('stop')
            try:
                self._send_command(f'setoption name MultiPV value {max(2, int(multipv))}')
                self._position(fen_string, use_startpos=use_startpos, moves=None)
                self._drain_line_queue()
                self._send_command(f'go movetime {max(150, int(probe_ms))}')
                lines, _best, _pvs = self._read_output_with_timeout(
                    max(6.0, probe_ms / 1000.0 + 5.0)
                )
                if not lines:
                    return {}
                if self._is_unsupported_position_error(lines):
                    # 非法局面（如非行棋方可吃将）：Pikafish 直接退出，记住该局面避免反复崩
                    self._remember_rejected_fen(fen_string)
                    logger.warning(f"引擎难度探测: 局面被引擎拒绝（非法/不受支持）: {fen_string}")
                    return {}
                return parse_multipv_scores(lines, multipv)
            finally:
                # 探测用 MultiPV，用完立刻恢复，免得影响正式分析（进程已退出就不必写管道）
                if self.process is not None and self.process.poll() is None:
                    self._send_command('setoption name MultiPV value 1')
        except Exception as e:
            logger.debug(f"引擎难度探测失败: {e}")
            return {}
        finally:
            self.analysis_lock.release()


    def _read_output_with_timeout(self, timeout: float = 1.0) -> Tuple[List[str], str, List[dict]]:
        """读取引擎输出，带超时控制（基于读线程队列）：
        - 引擎进程退出（EOF）时立刻返回，不会空转；
        - 引擎沉默到超时也准时返回，由上层决定重启/退化重试。
        Returns:
            lines: 所有输出行
            best_move: bestmove 行
            pvs: 解析出的 pv 信息列表 [{'multipv': 1, 'score': ..., 'pv_str': ...}, ...]
        """
        lines = []
        best_move = ''
        pvs = {}  # Key: multipv_id, Value: info_dict

        q = self._line_queue
        if q is None:
            return lines, best_move, []

        deadline = time.time() + max(0.0, timeout)

        while True:
            remaining = deadline - time.time()
            if remaining <= 0:
                break
            try:
                output = q.get(timeout=min(remaining, 0.25))
            except queue.Empty:
                if self._eof_event.is_set():
                    break
                continue
            if output is None:  # EOF：引擎进程已退出
                logger.warning("读取引擎输出时遇到 EOF（引擎进程已退出）")
                break
            if not output:
                continue
            lines.append(output)
            if output.startswith('info') and ' multipv ' in output and ' pv ' in output:
                # 解析 info 行
                try:
                    parts = output.split()

                    # 提取 multipv ID
                    multipv_idx = -1
                    if 'multipv' in parts:
                        multipv_idx = int(parts[parts.index('multipv') + 1])

                    # 提取 pv 字符串 (从 pv 之后所有内容)
                    pv_str = ""
                    if 'pv' in parts:
                        pv_start = parts.index('pv') + 1
                        pv_str = " ".join(parts[pv_start:])

                    # 存入字典 (后续的更新会覆盖前面的，保证保留同一 depth 最新的)
                    if multipv_idx != -1:
                        pvs[multipv_idx] = {'multipv': multipv_idx, 'pv_str': pv_str}

                except Exception:
                    pass

            if "bestmove" in output:
                best_move = output
                break

        # 将 pvs 字典转为按 multipv 排序的列表
        sorted_pvs = [pvs[k] for k in sorted(pvs.keys())]

        return lines, best_move, sorted_pvs

    def __enter__(self):
        """上下文管理器入口"""
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        """上下文管理器出口"""
        self.quit()

    def __del__(self):
        """析构函数，确保资源被正确释放"""
        try:
            self.quit()
        except Exception:
            pass



