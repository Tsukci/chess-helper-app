import os, sys, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import mss, numpy as np, cv2, json
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
win = loc.find_game_window(context.platform)
print("win", win)
w = win["region"]
with mss.mss() as sct:
    shot = sct.grab(w)
img = np.asarray(shot)[:, :, :3]
print("win img", img.shape)
cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "win_full.png"))
