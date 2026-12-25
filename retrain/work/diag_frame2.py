import os, sys, ctypes, cv2, numpy as np
ctypes.windll.shcore.SetProcessDpiAwareness(2)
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
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
bg = cv2.blur(gray, (51, 51))
dark = (gray < bg - 10).astype(np.uint8)
vline = cv2.morphologyEx(dark, cv2.MORPH_OPEN, cv2.getStructuringElement(cv2.MORPH_RECT, (3, 25)))
colprof = vline.sum(axis=0)
H, W = gray.shape

def groups_of(prof, thr):
    out, i, n = [], 0, len(prof)
    while i < n:
        if prof[i] > thr:
            j = i
            while j + 1 < n and prof[j + 1] > thr:
                j += 1
            out.append((i + j) / 2.0)
            i = j + 1
        else:
            i += 1
    return out

cols = groups_of(colprof, 0.30 * int(colprof.max()))
tops, bottoms = [], []
for cc in cols:
    x = int(round(cc))
    col = vline[:, x - 1:x + 2].any(axis=1)
    ys = np.nonzero(col)[0]
    if len(ys) < 30:
        continue
    # runs longer than 12px
    runs = np.split(ys, np.where(np.diff(ys) > 1)[0] + 1)
    runs = [r for r in runs if len(r) >= 12]
    if not runs:
        continue
    t = min(r[0] for r in runs); b = max(r[-1] for r in runs)
    tops.append(t); bottoms.append(b)
    print(f"x={x} top={t} bottom={b} runs={len(runs)}")
if len(tops) >= 3:
    t, b = int(np.median(tops)), int(np.median(bottoms))
    sy = (b - t) / 9.0
    ys = [t + k * sy for k in range(10)]
    print(f"frame top={t} bottom={b} sy={sy:.1f}")
    print("ys:", [round(v, 1) for v in ys])
