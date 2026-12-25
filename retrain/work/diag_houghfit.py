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

def fit_positions(pos, n, lo, hi, tol=12):
    pos = cluster(pos)
    if len(pos) < n:
        return None
    best = None
    for s in range(int(lo), int(hi)+1):
        span = (n-1)*s
        for p0 in pos:
            if p0 + span > pos[-1]:
                break
            score = 0
            for k in range(n):
                t = p0 + k*s
                if any(abs(t-q) <= tol for q in pos):
                    score += 1
            if best is None or score > best[0]:
                best = (score, s, p0)
    if best and best[0] >= n-1:
        sc, s, p0 = best
        return [p0+k*s for k in range(n)], s
    return None

print("H:", H, "W:", W)
rh = fit_positions(hs, 10, H*0.035, H*0.085)
rv = fit_positions(vs, 9, W*0.07, W*0.16)
print("rows:", rh)
print("cols:", rv)
print("expected rows:", [378, 450, 524, 599, 676, 751, 824, 904, 980, 1057])
print("expected cols:", [71, 149, 227, 305, 383, 461, 539, 617, 695])
