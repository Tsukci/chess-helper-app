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
hs, vs = [], []
if lines is not None:
    for x1, y1, x2, y2 in lines[:, 0]:
        ang = abs(np.degrees(np.arctan2(y2-y1, x2-x1)))
        if ang < 8 or ang > 172:
            hs.append((y1+y2)/2.0)
        elif 82 < ang < 98:
            vs.append((x1+x2)/2.0)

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

rh = fit_rows(hs, 10, H*0.035, H*0.085)
rows, sy = rh
print("rows:", rows, "sy:", sy)

# filter vlines to the empirical board x-band (exclude window-edge/decor noise)
xlo = 0.030 * W
xhi = 0.030 * W + 0.927 * W
vs_c = cluster([v for v in vs if xlo <= v <= xhi])
print("vlines filtered:", vs_c)

# square-cell assumption: sx = sy; find best phase (col0) matching interior vlines
sx = sy
best_p0, best_score = None, -1
for p0 in range(int(xlo), int(xhi - 8*sx) + 1):
    score = sum(1 for k in range(9) if any(abs(p0+k*sx - q) <= 14 for q in vs_c))
    if score > best_score:
        best_score, best_p0 = score, p0
cols = [best_p0 + k*int(round(sx)) for k in range(9)]
print("col0:", best_p0, "score:", best_score)
print("cols:", cols)
print("expected:", [72, 150, 228, 306, 383, 461, 539, 617, 695])
