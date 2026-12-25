import os, sys, ctypes, mss
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import app.chess.recognizer as R
from app.chess.context import context
from app.chess.board_locator import BoardLocator

# Disable all crop-shifting / post-processing heuristics to isolate the model.
R.ChessRecognizer._mask_hint_overlay = lambda self, img: img
R.ChessRecognizer._disc_center = staticmethod(lambda img, cx, cy, half, max_shift=12: (cx, cy))
R.ChessRecognizer._snap_edge_center = staticmethod(lambda img, cx, cy, span=24, step=8, half=30: cx)
R.ChessRecognizer._apply_color_prior = lambda self, arr, img, boxes: arr
R.ChessRecognizer._sanitize_positions = lambda self, arr, probs, details: arr
R.ChessRecognizer._sanitize_kings = lambda self, arr, conf, probs, details: arr
R.ChessRecognizer._sanitize_counts = lambda self, arr, conf, probs, details: arr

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
