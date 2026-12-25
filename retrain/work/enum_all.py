import win32gui, win32process

def cb(h, _):
    if not win32gui.IsWindowVisible(h):
        return
    t = win32gui.GetWindowText(h)
    r = win32gui.GetWindowRect(h)
    if r[2] - r[0] < 100 or r[3] - r[1] < 100:
        return
    pid = win32process.GetWindowThreadProcessId(h)[1]
    print(hex(h), pid, r, repr(t), win32gui.GetClassName(h))

win32gui.EnumWindows(cb, None)
