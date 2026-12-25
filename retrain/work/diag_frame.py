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
dark = (gray < bg - 10).astype(np.int32)
colprof = dark.sum(axis=0)
rowprof = dark.sum(axis=1)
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
print("col groups:", [round(c, 1) for c in cols])
# For central vertical lines, measure continuous dark vertical extent
for cc in cols[2:7]:
    x = int(round(cc))
    strip = dark[:, x - 1:x + 2].all(axis=1)
    ys = np.nonzero(strip)[0]
    if len(ys):
        print(f"col x={x}: top={ys[0]} bottom={ys[-1]} n={len(ys)}")
# horizontal line profile groups (frame + ranks)
print("row groups:", [round(g, 1) for g in groups_of(rowprof, 0.30 * int(rowprof.max()))])
