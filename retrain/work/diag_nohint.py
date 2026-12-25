import os, sys, ctypes, mss
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import app.chess.recognizer as R
from app.chess.context import context
from app.chess.board_locator import BoardLocator

# A/B: disable hint-overlay masking only.
R.ChessRecognizer._mask_hint_overlay = lambda self, img: img

loc = BoardLocator()
reg = loc.resolve_current_board_region()
print("region:", reg)
with mss.mss() as sct:
    shot = sct.grab(reg)
p = context.get_platform(context.platform)
xs, ys = p.board_coords["x"], p.board_coords["y"]
print("xs:", xs, "ys:", ys)
rec = context.get_recognizer()
if rec is None:
    rec = R.ChessRecognizer(context)
board, markers, hashes, details = rec.recognize_piece_from_grid(shot, xs, ys)
for row in board:
    print(" ".join(row))
for d in details:
    print("DETAIL", d.type, d.message)
