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
hs = []
if lines is not None:
    for x1, y1, x2, y2 in lines[:, 0]:
        ang = abs(np.degrees(np.arctan2(y2-y1, x2-x1)))
        if ang < 8 or ang > 172:
            hs.append((y1+y2)/2.0)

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

rh = fit_positions(hs, 10, H*0.035, H*0.085)
rows, sy = rh
print("rows:", rows, "sy:", sy)

# Column projection restricted to the board band (between row0-sy and row9+sy).
bg = cv2.blur(gray, (51, 51))
dark = (gray.astype(np.int16) < bg - 10).astype(np.int32)
y0 = max(0, rows[0] - int(sy))
y1 = min(H, rows[-1] + int(sy))
band = dark[y0:y1, :]
colprof = band.sum(axis=0)

def interior_groups(prof, n, thr_frac=0.30):
    thr = thr_frac * int(prof.max())
    grp = []
    i = 0
    while i < len(prof):
        if prof[i] > thr:
            j = i
            while j + 1 < len(prof) and prof[j+1] > thr:
                j += 1
            grp.append((i+j)/2.0)
            i = j + 1
        else:
            i += 1
    # try dropping 0-2 outer groups
    for start in range(0, 3):
        sel = grp[start:start+n]
        if len(sel) < n:
            continue
        diffs = [sel[k+1]-sel[k] for k in range(n-1)]
        med = sorted(diffs)[len(diffs)//2]
        if med > 0 and max(abs(d-med) for d in diffs) <= 0.18*med:
            return [round(v) for v in sel], med
    return None

cv = interior_groups(colprof, 9)
print("cols from band:", cv)
print("expected cols:", [71, 149, 227, 305, 383, 461, 539, 617, 695])
print("colprof len:", len(colprof))
