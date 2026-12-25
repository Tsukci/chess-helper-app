import os, sys, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator

loc = BoardLocator()
reg = loc.resolve_current_board_region()
print("reg", reg)
p = context.get_platform(context.platform)
print("xs", p.board_coords["x"])
print("ys", p.board_coords["y"])
