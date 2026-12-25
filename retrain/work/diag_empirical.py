import os, sys, ctypes, mss, numpy as np, cv2
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
win = loc.find_game_window(context.platform)
w = win['region']
with mss.mss() as sct:
    shot = sct.grab({'left': w['left'], 'top': w['top'], 'width': w['width'], 'height': w['height']})
img = np.asarray(shot)[:, :, :3]
H, W = img.shape[:2]
top = int(round(w['top'] + 0.244 * w['height']))
left = int(round(w['left'] + 0.030 * w['width']))
height = int(round(0.553 * w['height']))
width = int(round(0.927 * w['width']))
crop = img[top - w['top']:top - w['top'] + height, left - w['left']:left - w['left'] + width]
print("empirical region:", left, top, width, height, "crop", crop.shape)
cv2.imencode(".png", crop)[1].tofile(os.path.join(ROOT, "retrain", "work", "emp_raw.png"))
