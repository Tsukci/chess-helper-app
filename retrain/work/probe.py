import sys, os, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, mss, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
print("platform:", context.platform)
print("titles:", loc.game_titles)
win = loc.find_game_window(context.platform)
print("win:", win)

reg = loc.resolve_current_board_region()
print("region:", reg)

if reg:
    with mss.mss() as sct:
        shot = sct.grab(reg)
    img = np.asarray(shot)[:, :, :3]
    print("img shape:", img.shape)
    p = context.get_platform(context.platform)
    xs, ys = p.board_coords["x"], p.board_coords["y"]
    print("xs:", xs)
    print("ys:", ys)
    H, W = img.shape[:2]
    ov = img.copy()
    for x in xs:
        cx = int(round(x / 800.0 * W))
        cv2.line(ov, (cx, 0), (cx, H), (0, 255, 0), 1)
    for y in ys:
        cy = int(round(y / 900.0 * H))
        cv2.line(ov, (0, cy), (W, cy), (255, 0, 0), 1)
    cv2.imencode(".png", ov)[1].tofile(os.path.join(ROOT, "retrain", "work", "probe_grid.png"))
    cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "probe_raw.png"))
    rec = context.get_recognizer()
    if rec is None:
        from app.chess.recognizer import ChessRecognizer
        rec = ChessRecognizer(context)
    board, markers, hashes, details = rec.recognize_piece_from_grid(shot, xs, ys)
    for row in board:
        print(" ".join(row))
    for d in details:
        print("DETAIL", d.type, d.message)
