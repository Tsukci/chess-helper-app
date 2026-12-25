import os, sys, ctypes, mss
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
win = loc.find_game_window(context.platform)
w = win['region']
top = int(round(w['top'] + 0.244 * w['height']))
left = int(round(w['left'] + 0.030 * w['width']))
height = int(round(0.553 * w['height']))
width = int(round(0.927 * w['width']))
emp = {'left': left, 'top': top, 'width': width, 'height': height}
with mss.mss() as sct:
    shot = sct.grab(emp)

# Measured flat grid on the decorative skin (window-local physical px).
cols = [71, 149, 227, 305, 383, 461, 539, 617, 695]
rows = [378, 450, 524, 599, 676, 751, 824, 904, 980, 1057]
wdx = 23  # left - w.left
wdy = 334  # top - w.top
xs = [int(round((c - wdx) / width * 800)) for c in cols]
ys = [int(round((r - wdy) / height * 900)) for r in rows]
print("xs:", xs)
print("ys:", ys)

rec = context.get_recognizer()
if rec is None:
    from app.chess.recognizer import ChessRecognizer
    rec = ChessRecognizer(context)
board, markers, hashes, details = rec.recognize_piece_from_grid(shot, xs, ys)
for row in board:
    print(" ".join(row))
for d in details:
    print("DETAIL", d.type, d.message)
