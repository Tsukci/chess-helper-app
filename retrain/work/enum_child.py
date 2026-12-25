import win32gui, win32process

def walk(h, depth=0, out=None):
    out = out or []
    if depth > 4:
        return out
    def cb(ch, _):
        t = win32gui.GetWindowText(ch)
        r = win32gui.GetWindowRect(ch)
        pid = win32process.GetWindowThreadProcessId(ch)[1]
        out.append((depth, hex(ch), pid, r, t, win32gui.GetClassName(ch)))
        walk(ch, depth + 1, out)
    win32gui.EnumChildWindows(h, cb, None)
    return out

roots = [1837248, 198686]
for root in roots:
    if not win32gui.IsWindow(root):
        continue
    print("ROOT", hex(root), win32gui.GetWindowText(root))
    for d, h, pid, r, t, cls in walk(root):
        if t or (r[2]-r[0] > 60 and r[3]-r[1] > 60):
            print("  ", d, h, pid, r, repr(t), cls)
