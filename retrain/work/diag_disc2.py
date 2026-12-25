import sys, os, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, mss, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
win = loc.find_game_window("JJ")
w = win["region"]
with mss.mss() as sct:
    shot = sct.grab(w)
img = np.asarray(shot)[:, :, :3].astype(np.int16)
H, W = img.shape[:2]
b, g, r = img[:, :, 0], img[:, :, 1], img[:, :, 2]

# Red pieces: strong red channel, low green/blue.
red = (r > 150) & (g < 100) & (b < 100) & (r - g > 60)
# Dark (black) pieces: all channels low, on light board.
dark = (r < 90) & (g < 80) & (b < 80)
mask = (red | dark).astype(np.uint8)
mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8))
mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))
n, labels, stats, cents = cv2.connectedComponentsWithStats(mask)
print("components:", n-1)
pts = []
for i in range(1, n):
    if stats[i, cv2.CC_STAT_AREA] > 200:
        pts.append((cents[i][0], cents[i][1]))
print("disc centers:", sorted((round(x), round(y)) for x, y in pts))

xs = sorted(round(x) for x, y in pts)
ys = sorted(round(y) for x, y in pts)
def cluster(vals, tol=15):
    out = []
    for v in vals:
        if out and abs(v - out[-1]) <= tol:
            out[-1] = (out[-1] + v) / 2.0
        else:
            out.append(v)
    return [round(v) for v in out]
print("x clusters:", cluster(xs))
print("y clusters:", cluster(ys))
