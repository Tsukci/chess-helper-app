import os, sys, ctypes, mss, numpy as np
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
# empirical fraction region
top = int(round(w['top'] + 0.244 * w['height']))
left = int(round(w['left'] + 0.030 * w['width']))
height = int(round(0.553 * w['height']))
width = int(round(0.927 * w['width']))
emp = {'left': left, 'top': top, 'width': width, 'height': height}
with mss.mss() as sct:
    shot = sct.grab(emp)
p = context.get_platform(context.platform)
xs, ys = p.board_coords['x'], p.board_coords['y']
rec = context.get_recognizer()
if rec is None:
    from app.chess.recognizer import ChessRecognizer
    rec = ChessRecognizer(context)
board, markers, hashes, details = rec.recognize_piece_from_grid(shot, xs, ys)
for row in board:
    print(" ".join(row))
for d in details:
    print("DETAIL", d.type, d.message)
