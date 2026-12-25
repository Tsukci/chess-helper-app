import os, sys, ctypes, cv2, numpy as np
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))) if False else None
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator
import mss

loc = BoardLocator()
win = loc.find_game_window(context.platform)
w = win['region']
with mss.mss() as sct:
    shot = sct.grab({'left': w['left'], 'top': w['top'], 'width': w['width'], 'height': w['height']})
img = np.asarray(shot)[:, :, :3]
b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = (r > 190) & (g > 165) & (b > 120) & (r - b > 30) & (g - b > 15)
cream = cv2.morphologyEx(cream.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
n, lab, stats, cents = cv2.connectedComponentsWithStats(cream, 8)
pts = []
for i in range(1, n):
    area = stats[i, cv2.CC_STAT_AREA]
    if area < 600:
        continue
    cx, cy = cents[i]
    pts.append((cx, cy, area))
pts.sort(key=lambda p: p[1])
for p in pts:
    print(f"x={p[0]:6.1f} y={p[1]:6.1f} area={p[2]}")
print("count", len(pts))
ys = sorted(p[1] for p in pts)
# cluster y within 30
clusters = []
for y in ys:
    if clusters and y - clusters[-1][-1] < 30:
        clusters[-1].append(y)
    else:
        clusters.append([y])
print("row centers:", [round(float(np.mean(c)), 1) for c in clusters])
