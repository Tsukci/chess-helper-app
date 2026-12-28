"""独立的看门狗进程：当助手需要自愈重启（或定时清理重启）时，由它来拉起新助手。

为什么需要它：2026-12-28 实局发现，助手进程运行一段时间后（尤其是引擎因非法着法
崩溃之后）本进程再启动**任何**子进程都会"秒退"（约 0.1 s 退出、exit code=5、
无任何输出），连自己 spawn 一个新的 python 也不行；而独立的干净进程拉起助手则
完全正常（详见 docs/AI_HANDOFF.md §6.3.1）。因此让助手在正常启动时预先拉起本
看门狗（独立进程），重启时由看门狗来 spawn 新助手。

协议（只依赖文件系统，不依赖助手进程还能 spawn 子进程）：
- 助手请求重启：先释放单实例锁，再写 ``%APPDATA%\\ChessHelper\\restart_request.txt``
  （内容为原因），随后自行退出；
- 看门狗每 POLL_INTERVAL_SEC 秒检查一次：
    * 请求文件出现 → 等待旧助手退出（超时则强杀）→ 删掉请求文件 → 拉起新助手 → 退出；
    * 旧助手在没有请求的情况下退出（用户主动关闭/崩溃）→ 看门狗直接退出，不重启。
"""
import argparse
import os
import signal
import subprocess
import sys
import time

POLL_INTERVAL_SEC = 0.4
WAIT_EXIT_SEC = 8.0
WATCHDOG_LOG_FILENAME = "watchdog.log"
# 新助手拉起后观察这么久：正常应一直存活；若很快退出就把退出码写入日志便于排障
SPAWN_VERIFY_SEC = 1.5
# 新助手自己的 stdout/stderr（pythonw 下默认全丢，崩溃堆栈会看不到）
SPAWN_OUTPUT_FILENAME = "app_spawn.log"
# 新助手"秒退"（偶发 exit=5，见 docs/AI_HANDOFF.md §6.3.1）时重试次数与间隔
SPAWN_ATTEMPTS = 4
SPAWN_RETRY_DELAY_SEC = 0.8


def default_root() -> str:
    """仓库根目录（本文件位于 <root>/app/tools/restart_watchdog.py）。"""
    return os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def default_request_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ChessHelper", "restart_request.txt")


def _log_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ChessHelper", "logs", WATCHDOG_LOG_FILENAME)


def log(message: str) -> None:
    """尽量写一行日志到 %APPDATA%\\ChessHelper\\logs\\watchdog.log，失败就丢弃。"""
    try:
        path = _log_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {message}\n")
    except Exception:
        pass


if sys.platform == "win32":
    import ctypes

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _k32.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    _k32.OpenProcess.restype = ctypes.c_void_p
    _k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _k32.WaitForSingleObject.restype = ctypes.c_uint32
    _k32.CloseHandle.argtypes = [ctypes.c_void_p]
    _k32.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    _WAIT_OBJECT_0 = 0x00000000
    _SYNCHRONIZE = 0x00100000
    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _PROCESS_TERMINATE = 0x0001

    def is_process_alive(pid: int) -> bool:
        h = _k32.OpenProcess(_SYNCHRONIZE | _PROCESS_QUERY_LIMITED_INFORMATION, 0, int(pid))
        if not h:
            return False
        try:
            return _k32.WaitForSingleObject(h, 0) != _WAIT_OBJECT_0
        finally:
            _k32.CloseHandle(h)

    def terminate_process(pid: int) -> None:
        h = _k32.OpenProcess(_PROCESS_TERMINATE, 0, int(pid))
        if not h:
            return
        try:
            _k32.TerminateProcess(h, 1)
        finally:
            _k32.CloseHandle(h)

else:  # 非 Windows：仅用于本地测试/开发，退化实现

    def is_process_alive(pid: int) -> bool:
        try:
            os.kill(int(pid), 0)
            return True
        except OSError:
            return False

    def terminate_process(pid: int) -> None:
        try:
            os.kill(int(pid), signal.SIGTERM)
        except OSError:
            pass


def _log_dir() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    return os.path.join(base, "ChessHelper", "logs")


def _python_candidates(root: str):
    """新助手解释器候选：venv 的 pythonw 优先，其次 venv 的 python（交替重试）。"""
    scripts_dir = os.path.join(root, ".venv", "Scripts")
    candidates = []
    for name in ("pythonw.exe", "python.exe"):
        p = os.path.join(scripts_dir, name)
        if os.path.exists(p):
            candidates.append(p)
    if not candidates:
        candidates.append(sys.executable)
    return candidates


def _spawn_once(root: str, exe: str):
    """拉起一次新助手并观察 SPAWN_VERIFY_SEC。

    返回 ``(pid, exit_code)``：观察窗内一直存活则 exit_code 为 None；
    若提前退出则 exit_code 为其退出码。子进程的 stdout/stderr 追加写入
    ``logs/app_spawn.log``，避免 pythonw 下启动期 traceback 被静默吞掉。
    """
    app_main = os.path.join(root, "app", "main.py")
    flags = getattr(subprocess, "DETACHED_PROCESS", 0) | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)

    out_path = os.path.join(_log_dir(), SPAWN_OUTPUT_FILENAME)
    out_fh = None
    try:
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        out_fh = open(out_path, "ab", buffering=0)
        out_fh.write(
            ("\n===== %s spawn app: exe=%s cwd=%s =====\n"
             % (time.strftime("%Y-%m-%d %H:%M:%S"), exe, root)).encode("utf-8", "replace")
        )
    except OSError:
        out_fh = None
    try:
        proc = subprocess.Popen(
            [exe, "-u", app_main], cwd=root, creationflags=flags, close_fds=True,
            stdin=subprocess.DEVNULL,
            stdout=out_fh if out_fh is not None else None,
            stderr=subprocess.STDOUT if out_fh is not None else None,
        )
    finally:
        if out_fh is not None:
            try:
                out_fh.close()
            except OSError:
                pass

    deadline = time.time() + SPAWN_VERIFY_SEC
    while time.time() < deadline:
        rc = proc.poll()
        if rc is not None:
            return proc.pid, rc
        time.sleep(0.1)
    return proc.pid, None


def spawn_new_app(root: str, attempts: int = SPAWN_ATTEMPTS,
                  retry_delay: float = SPAWN_RETRY_DELAY_SEC,
                  spawn_once=None) -> int:
    """拉起一个新的助手进程（独立于旧进程），返回子进程 pid。

    偶发「子进程秒退（exit=5）」——2026-12-28 实测约 1/5 概率、重试即好——因此
    若子进程在观察窗内退出就换个解释器候选重试，最多 attempts 次。
    """
    candidates = _python_candidates(root)
    spawn_once = spawn_once or (lambda exe: _spawn_once(root, exe))
    attempts = max(1, int(attempts))
    last_pid = 0
    for i in range(1, attempts + 1):
        exe = candidates[(i - 1) % len(candidates)]
        pid, rc = spawn_once(exe)
        last_pid = pid
        if rc is None:
            log("spawned app alive: pid=%s exe=%s attempt=%d" % (pid, os.path.basename(exe), i))
            return pid
        log("spawned app exited early: pid=%s exe=%s exit=%s attempt=%d/%d"
            % (pid, os.path.basename(exe), rc, i, attempts))
        if i < attempts:
            time.sleep(max(0.0, retry_delay))
    log("spawn failed after %d attempts (last pid=%s)" % (attempts, last_pid))
    return last_pid


def run_watchdog(pid: int, root: str, request_path: str = None, *,
                 is_alive=None, terminate=None, spawn=None,
                 wait_exit_sec: float = WAIT_EXIT_SEC,
                 poll_interval: float = POLL_INTERVAL_SEC,
                 max_loops: int = None) -> str:
    """看门狗主循环（依赖可注入，便于单元测试）。

    返回: ``"restarted"``（收到请求并已拉起新进程）/ ``"idle_exit"``（助手自行退出）/
          ``"timeout"``（仅测试用 max_loops 到期）。
    """
    is_alive = is_alive or is_process_alive
    terminate = terminate or terminate_process
    spawn = spawn or (lambda: spawn_new_app(root))
    request_path = request_path or default_request_path()

    loops = 0
    while True:
        loops += 1
        if max_loops is not None and loops > max_loops:
            return "timeout"

        if request_path and os.path.exists(request_path):
            deadline = time.time() + max(0.0, wait_exit_sec)
            while time.time() < deadline and is_alive(pid):
                time.sleep(0.05)
            if is_alive(pid):
                # 旧助手没能及时自己退出（可能卡在清理流程），强杀后继续
                terminate(pid)
                for _ in range(40):
                    if not is_alive(pid):
                        break
                    time.sleep(0.05)
            try:
                os.remove(request_path)
            except OSError:
                pass
            spawn()
            return "restarted"

        if not is_alive(pid):
            return "idle_exit"

        time.sleep(max(0.0, poll_interval))


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="chess-helper-app restart watchdog")
    parser.add_argument("--pid", type=int, required=True, help="old app process id")
    parser.add_argument("--root", default=None, help="project root (defaults to repo root)")
    parser.add_argument("--request", default=None, help="restart request file path")
    args = parser.parse_args(argv)

    root = args.root or default_root()
    try:
        outcome = run_watchdog(args.pid, root, request_path=args.request)
        log(f"watchdog exit: {outcome} (pid={args.pid})")
    except Exception as e:  # 看门狗自身任何异常都不能拖垮用户
        log(f"watchdog error: {e!r} (pid={args.pid})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
