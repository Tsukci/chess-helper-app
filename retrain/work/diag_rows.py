import os, sys, ctypes, cv2, numpy as np
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator
import mss

loc = BoardLocator()
win = loc.find_game_window(context.platform)
print("win:", win)
w = win['region']
with mss.mss() as sct:
    shot = sct.grab({'left': w['left'], 'top': w['top'], 'width': w['width'], 'height': w['height']})
img = np.asarray(shot)[:, :, :3]
cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "win_full.png"))
gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY).astype(np.int16)
bg = cv2.blur(gray, (51, 51))
dark = (gray < bg - 10).astype(np.int32)
rowprof = dark.sum(axis=1)
H, W = gray.shape
print("H,W", H, W)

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

bch, gch, rch = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = (rch > 200) & (gch > 185) & (bch > 140) & (rch - bch > 40) & (gch - bch > 25)
rp = cream.sum(axis=1)
disc_rows = []
i = 0
while i < H:
    if rp[i] > 80:
        j = i
        while j + 1 < H and (rp[j + 1] > 80 or (j + 25 < H and rp[j + 1:j + 25].max() > 80)):
            j += 1
        seg = rp[i:j + 1]
        disc_rows.append(float(np.average(np.arange(i, j + 1), weights=seg)))
        i = j + 1
    else:
        i += 1
print("disc_rows:", [round(d, 1) for d in disc_rows])
thr0 = 0.30 * int(rowprof.max())
rowclean = rowprof.copy()
i = 0
while i < H:
    if rowprof[i] > thr0:
        j = i
        while j + 1 < H and rowprof[j + 1] > thr0:
            j += 1
        if j - i + 1 > 8:
            rowclean[i:j + 1] = 0
        i = j + 1
    else:
        i += 1
print("rowclean groups:", [round(g, 1) for g in groups_of(rowclean, 0.30 * int(rowclean.max()))])
print("raw rowprof groups:", [round(g, 1) for g in groups_of(rowprof, 0.30 * int(rowprof.max()))])
