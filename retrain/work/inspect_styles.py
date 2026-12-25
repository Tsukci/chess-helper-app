# -*- coding: utf-8 -*-
"""Inspect extended styles (topmost etc.) of the desktop bars and the app window."""
import ctypes
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass
import win32gui
import win32con

GWLEX_TOPMOST = 0x00000008

def desc(h):
    ex = win32gui.GetWindowLong(h, win32con.GWL_EXSTYLE)
    st = win32gui.GetWindowLong(h, win32con.GWL_STYLE)
    l, t, r, b = win32gui.GetWindowRect(h)
    flags = []
    if ex & GWLEX_TOPMOST:
        flags.append("TOPMOST")
    if ex & 0x00000080:
        flags.append("TOOLWINDOW")
    if ex & 0x00080000:
        flags.append("LAYERED")
    if ex & 0x00000020:
        flags.append("TRANSPARENT")
    return f"ex={ex:#010x} style={st:#010x} rect=({l},{t},{r},{b}) [{', '.join(flags)}]"

targets = ["停靠栏/任务栏", "精美工具栏", "象棋助手", "JJ象棋", "Orbit Widgets", "Windows 输入体验"]
found = {}
def cb(h, _):
    t = win32gui.GetWindowText(h)
    if t in targets and win32gui.IsWindowVisible(h):
        found.setdefault(t, []).append(h)
    return True
win32gui.EnumWindows(cb, None)
for t in targets:
    for h in found.get(t, []):
        print(f"{t!r} {hex(h)}: {desc(h)}")

# Z-order of top-level windows (topmost first)
print("\nZ-order (first 15 visible):")
order = []
def cb2(h, _):
    if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h).strip():
        order.append((h, win32gui.GetWindowText(h)))
    return True
win32gui.EnumWindows(cb2, None)
for h, t in order[:15]:
    print(f"  {hex(h)} {t[:40]!r} topmost={bool(win32gui.GetWindowLong(h, win32con.GWL_EXSTYLE) & GWLEX_TOPMOST)}")