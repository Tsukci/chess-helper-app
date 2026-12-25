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
try:
    win32gui.SetForegroundWindow(hwnd)
except Exception as e:
    print("fg err", e)
time.sleep(1.0)
r = win32gui.GetWindowRect(hwnd)
with mss.mss() as sct:
    shot = sct.grab({'left': r[0], 'top': r[1], 'width': r[2]-r[0], 'height': r[3]-r[1]})
img = np.asarray(shot)[:, :, :3]
cv2.imwrite(r"D:\Doubao\chess-helper-app\retrain\work\fullwin3.png", img)
H, W = img.shape[:2]
print("full", W, H)
b, g, rr = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = ((rr > 200) & (g > 185) & (b > 140) & (rr - b > 40) & (g - b > 25))
print("cream px total", int(cream.sum()))

kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
cream_c = cv2.morphologyEx(cream.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
nlab, labels, stats, cents = cv2.connectedComponentsWithStats(cream_c, 8)
print("components (raw)", nlab - 1)
kept = []
for k in range(1, nlab):
    area = int(stats[k, cv2.CC_STAT_AREA])
    bw = int(stats[k, cv2.CC_STAT_WIDTH])
    bh = int(stats[k, cv2.CC_STAT_HEIGHT])
    if area >= 400 and 25 <= bw <= 120 and 25 <= bh <= 120:
        kept.append((round(float(cents[k][0]),1), round(float(cents[k][1]),1), area, bw, bh))
print("kept discs", len(kept))
kept.sort(key=lambda p: (round(p[1]/60), p[0]))
for d in kept:
    print("  ", d)
