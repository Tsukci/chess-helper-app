import time
import win32gui
import win32con

hwnd = 0x2D09D0  # JJ象棋
if not win32gui.IsWindow(hwnd):
    print("window not found")
else:
    # restore if minimized, then bring to front
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception as e:
        print("SetForegroundWindow err:", e)
    time.sleep(0.8)
    fg = win32gui.GetForegroundWindow()
    print("fg handle:", hex(fg), "title:", repr(win32gui.GetWindowText(fg)))
    r = win32gui.GetWindowRect(hwnd)
    print("JJ rect:", r)
