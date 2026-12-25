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
img = np.asarray(shot)[:, :, :3]
H, W = img.shape[:2]
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
edges = cv2.Canny(gray, 60, 180)
lines = cv2.HoughLinesP(edges, 1, np.pi/180, threshold=80, minLineLength=int(W*0.25), maxLineGap=15)
hsegs = []
vs = []
if lines is not None:
    for x1, y1, x2, y2 in lines[:, 0]:
        ang = abs(np.degrees(np.arctan2(y2-y1, x2-x1)))
        if ang < 8 or ang > 172:
            hsegs.append((min(x1,x2), max(x1,x2), (y1+y2)/2.0))
        elif 82 < ang < 98:
            vs.append((x1+x2)/2.0)

# board vertical extent from row fit
def cluster(vals, tol=10):
    vals = sorted(vals)
    out = []
    for v in vals:
        if out and abs(v - out[-1]) <= tol:
            out[-1] = (out[-1] + v) / 2.0
        else:
            out.append(v)
    return [round(v) for v in out]

def fit_rows(pos, n, lo, hi, tol=12):
    pos = cluster(pos)
    best = None
    for s in range(int(lo), int(hi)+1):
        span = (n-1)*s
        for p0 in pos:
            if p0 + span > pos[-1]:
                break
            score = sum(1 for k in range(n) if any(abs(p0+k*s-q) <= tol for q in pos))
            if best is None or score > best[0]:
                best = (score, s, p0)
    if best and best[0] >= n-1:
        sc, s, p0 = best
        return [p0+k*s for k in range(n)], s
    return None

rh = fit_rows([s[2] for s in hsegs], 10, H*0.035, H*0.085)
rows, sy = rh
print("rows:", rows, "sy:", sy)
# keep only hsegs near a fitted row
rowset = set(rows)
kept = [s for s in hsegs if any(abs(s[2]-r) <= 8 for r in rows)]
xs = []
for x1, x2, y in kept:
    xs.append(x1); xs.append(x2)
xs = sorted(xs)
# robust board left/right: use 20th percentile of lefts and 80th of rights
lefts = sorted(min(s[0], s[1]) for s in kept)
rights = sorted(max(s[0], s[1]) for s in kept)
left = int(np.percentile(lefts, 5))
right = int(np.percentile(rights, 95))
print("board x extent:", left, right, "width:", right-left)
sx = (right - left) / 9.0
cols = [int(round(left + sx*(k+0.5))) for k in range(9)]
print("cols:", cols)
print("expected:", [72, 150, 228, 306, 383, 461, 539, 617, 695])
print("kept hsegs:", kept)
