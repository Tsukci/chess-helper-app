import win32gui

def cb(h, _):
    t = win32gui.GetWindowText(h)
    v = win32gui.IsWindowVisible(h)
    if v and t.strip():
        r = win32gui.GetWindowRect(h)
        print(hex(h), r, repr(t))

win32gui.EnumWindows(cb, None)
