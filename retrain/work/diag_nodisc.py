import os, sys, ctypes, mss
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
import app.chess.recognizer as R
from app.chess.context import context
from app.chess.board_locator import BoardLocator

# Monkeypatch: disable cream-disc recenter/edge-snap for this A/B test.
R.ChessRecognizer._disc_center = lambda self, img, cx, cy, half: (cx, cy)
R.ChessRecognizer._snap_edge_center = staticmethod(lambda img, cx, cy, span=24, step=8, half=30: cx)

loc = BoardLocator()
win = loc.find_game_window(context.platform)
w = win['region']
top = int(round(w['top'] + 0.244 * w['height']))
left = int(round(w['left'] + 0.030 * w['width']))
height = int(round(0.553 * w['height']))
width = int(round(0.927 * w['width']))
with mss.mss() as sct:
    shot = sct.grab({'left': left, 'top': top, 'width': width, 'height': height})

cols = [71, 149, 227, 305, 383, 461, 539, 617, 695]
rows = [378, 450, 524, 599, 676, 751, 824, 904, 980, 1057]
xs = [int(round((c - 23) / width * 800)) for c in cols]
ys = [int(round((r - 334) / height * 900)) for r in rows]

rec = context.get_recognizer()
if rec is None:
    from app.chess.recognizer import ChessRecognizer
    rec = ChessRecognizer(context)
board, markers, hashes, details = rec.recognize_piece_from_grid(shot, xs, ys)
for row in board:
    print(" ".join(row))
for d in details:
    print("DETAIL", d.type, d.message)
