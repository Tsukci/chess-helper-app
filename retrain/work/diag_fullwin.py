import ctypes, sys, os, json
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
r = win32gui.GetWindowRect(hwnd)
w = {'left': r[0], 'top': r[1], 'width': r[2]-r[0], 'height': r[3]-r[1]}
print("rect", r, "W", w['width'], "H", w['height'])

with mss.mss() as sct:
    shot = sct.grab({'left': r[0], 'top': r[1], 'width': w['width'], 'height': w['height']})
full = np.asarray(shot)[:, :, :3]
cv2.imwrite(r"D:\Doubao\chess-helper-app\retrain\work\fullwin2.png", full)
print("saved fullwin2.png", full.shape)

# disc detection on full window (connected components)
b, g, rr = full[:, :, 0].astype(np.int16), full[:, :, 1].astype(np.int16), full[:, :, 2].astype(np.int16)
cream = ((rr > 200) & (g > 185) & (b > 140) & (rr - b > 40) & (g - b > 25)).astype(np.uint8)
kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
cream_c = cv2.morphologyEx(cream, cv2.MORPH_CLOSE, kernel)
nlab, labels, stats, cents = cv2.connectedComponentsWithStats(cream_c, 8)
discs = []
for k in range(1, nlab):
    area = stats[k, cv2.CC_STAT_AREA]
    bw = stats[k, cv2.CC_STAT_WIDTH]
    bh = stats[k, cv2.CC_STAT_HEIGHT]
    if area < 400 or bw < 20 or bh < 20 or bw > 90 or bh > 90:
        continue
    cx, cy = cents[k]
    discs.append((round(cx,1), round(cy,1), area, bw, bh))
discs.sort(key=lambda p: (round(p[1]/60), p[0]))
print(f"{len(discs)} discs:")
for d in discs:
    print("  ", d)

xs = sorted(set(round(d[0]/6) for d in discs))
ys = sorted(set(round(d[1]/6) for d in discs))
print("x buckets:", [k*6 for k in xs])
print("y buckets:", [k*6 for k in ys])
