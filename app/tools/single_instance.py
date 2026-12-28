"""单实例保护：防止重复双击导致多个助手实例同时截图、抢引擎。

Windows 下使用命名内核互斥体（kernel mutex），进程退出（包括崩溃）时由系统
自动释放，不会留下僵尸锁；其它平台退化为临时目录锁文件。
"""
import os
import sys

DEFAULT_LOCK_NAME = "ChessHelper.SingleInstance"

if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.CreateMutexW.argtypes = [wintypes.LPVOID, wintypes.BOOL, wintypes.LPCWSTR]
    _kernel32.CreateMutexW.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL
    _ERROR_ALREADY_EXISTS = 183

    def _message_box(title, text):
        try:
            ctypes.windll.user32.MessageBoxW(0, text, title, 0x40)  # MB_ICONINFORMATION
            return True
        except Exception:
            return False

else:
    import tempfile

    def _message_box(title, text):
        return False


class SingleInstanceLock:
    """A process-wide lock identified by ``name``.

    Usage::

        lock = SingleInstanceLock("MyApp")
        if not lock.acquire():
            ... # already running
        ...
        lock.release()
    """

    def __init__(self, name: str = DEFAULT_LOCK_NAME):
        self.name = name
        self._handle = None
        self._lock_file = None

    @property
    def is_acquired(self) -> bool:
        return self._handle is not None or self._lock_file is not None

    def acquire(self) -> bool:
        """Return True when this process now owns the lock.

        Returns True (fail-open) when the OS lock cannot be created at all, so
        a permission/quirk issue can never prevent the app from starting.
        """
        if self.is_acquired:
            return True
        if sys.platform == "win32":
            ctypes.set_last_error(0)
            handle = _kernel32.CreateMutexW(None, False, self.name)
            err = ctypes.get_last_error()
            if not handle:
                return True  # fail-open
            if err == _ERROR_ALREADY_EXISTS:
                _kernel32.CloseHandle(handle)
                return False
            self._handle = handle
            return True

        path = os.path.join(tempfile.gettempdir(), self.name + ".lock")
        try:
            fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            try:
                os.write(fd, str(os.getpid()).encode("ascii"))
            finally:
                os.close(fd)
            self._lock_file = path
            return True
        except FileExistsError:
            return False
        except OSError:
            return True  # fail-open

    def release(self) -> None:
        if self._handle is not None and sys.platform == "win32":
            try:
                _kernel32.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None
        if self._lock_file is not None:
            try:
                os.remove(self._lock_file)
            except OSError:
                pass
            self._lock_file = None

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb):
        self.release()


_default_lock = SingleInstanceLock()


def acquire_instance_lock() -> bool:
    """Acquire the process-wide app lock (used by ``app/main.py``)."""
    return _default_lock.acquire()


def release_instance_lock() -> None:
    """Release the process-wide app lock (needed before an auto-restart spawns a new process)."""
    _default_lock.release()


def show_already_running_message(title: str = "象棋助手",
                                 text: str = "象棋助手已经在运行了。\n"
                                             "请先关闭已有窗口后再启动，避免多个实例同时截图抢占引擎。") -> None:
    """Tell the user why this second launch is exiting."""
    if sys.platform == "win32":
        _message_box(title, text)
    else:
        print(text)
