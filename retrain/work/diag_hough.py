import sys, os, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, mss, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
win = loc.find_game_window("JJ")
w = win["region"]
print("win region:", w)
with mss.mss() as sct:
    shot = sct.grab(w)
img = np.asarray(shot)[:, :, :3]
H, W = img.shape[:2]
print("img:", img.shape)
cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "fullwin.png"))

gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
# Strong dark-line map
bg = cv2.blur(gray, (51, 51))
dark = (gray.astype(np.int16) < bg - 15).astype(np.uint8)
edges = cv2.Canny(gray, 60, 180)
lines = cv2.HoughLinesP(edges, 1, np.pi / 180, threshold=80, minLineLength=int(W * 0.25), maxLineGap=15)
hlines, vlines = [], []
if lines is not None:
    for x1, y1, x2, y2 in lines[:, 0]:
        ang = abs(np.degrees(np.arctan2(y2 - y1, x2 - x1)))
        ln = (y1 + y2) / 2.0
        if ang < 8 or ang > 172:
            hlines.append(ln)
        elif 82 < ang < 98:
            vlines.append((x1 + x2) / 2.0)
print("hlines count:", len(hlines), "vlines count:", len(vlines))
print("hlines:", sorted(round(v) for v in hlines))
print("vlines:", sorted(round(v) for v in vlines))
