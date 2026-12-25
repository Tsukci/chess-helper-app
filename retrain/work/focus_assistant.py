import win32gui, win32con, pywintypes

target = None
def cb(h, _):
    global target
    if win32gui.GetWindowText(h) == "象棋助手":
        target = h
win32gui.EnumWindows(cb, None)
if not target:
    print("not found"); raise SystemExit
print("hwnd", hex(target), "visible", win32gui.IsWindowVisible(target),
      "iconic", win32gui.IsIconic(target), win32gui.GetWindowRect(target))
win32gui.ShowWindow(target, win32con.SW_RESTORE)
win32gui.ShowWindow(target, win32con.SW_SHOW)
try:
    win32gui.BringWindowToTop(target)
    print("bring to top ok")
except pywintypes.error as e:
    print("bring err", e)
