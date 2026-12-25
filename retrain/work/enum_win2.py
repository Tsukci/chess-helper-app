# -*- coding: utf-8 -*-
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
import win32gui

def main():
    rows = []
    def cb(h, _):
        if win32gui.IsWindowVisible(h):
            t = win32gui.GetWindowText(h)
            if t.strip():
                try:
                    l, tp, r, b = win32gui.GetWindowRect(h)
                    rows.append((t, h, l, tp, r, b))
                except Exception:
                    pass
        return True
    win32gui.EnumWindows(cb, None)
    print(f"{'Title':<40} {'hwnd':<12} {'L':>6} {'T':>6} {'R':>6} {'B':>6} {'W':>5} {'H':>5}")
    for t, h, l, tp, r, b in sorted(rows, key=lambda x: (x[3], x[2])):
        print(f"{t[:38]:<40} {hex(h):<12} {l:>6} {tp:>6} {r:>6} {b:>6} {r-l:>5} {b-tp:>5}")

if __name__ == "__main__":
    main()