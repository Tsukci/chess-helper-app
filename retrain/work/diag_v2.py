import ctypes, sys, os, time
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np, win32gui, mss

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

def find_win():
    wins = []
    def cb(h, _):
        if win32gui.GetWindowText(h) == "JJ象棋":
            wins.append(h)
    win32gui.EnumWindows(cb, None)
    return wins[0] if wins else None

hwnd = find_win()
print("hwnd", hex(hwnd) if hwnd else None)
if hwnd:
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception as e:
        print("fg err", e)
    time.sleep(1.0)
    # restore if minimized
    if win32gui.IsIconic(hwnd):
        win32gui.ShowWindow(hwnd, 9)
        time.sleep(0.5)
r = win32gui.GetWindowRect(hwnd)
print("rect", r, "W", r[2]-r[0], "H", r[3]-r[1])

from app.chess.board_locator import BoardLocator
from app.chess.context import context

loc = BoardLocator(context)
w = {'left': r[0], 'top': r[1], 'width': r[2]-r[0], 'height': r[3]-r[1]}
reg = loc._detect_jj_grid(w)
print("reg", reg)
plat = context.get_platform(context.platform)
print("board_coords", plat.board_coords)

with mss.mss() as sct:
    shot = sct.grab(reg)
img = np.asarray(shot)[:, :, :3]
cv2.imwrite(r"D:\Doubao\chess-helper-app\retrain\work\region_v2.png", img)
print("saved region_v2.png", img.shape)
