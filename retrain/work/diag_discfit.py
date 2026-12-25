import ctypes, sys, os
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

from app.chess.board_locator import BoardLocator

img = cv2.imread(r"D:\Doubao\chess-helper-app\retrain\work\col0_region.png")
H, W = img.shape[:2]
b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = ((r > 200) & (g > 185) & (b > 140) & (r - b > 40) & (g - b > 25)).astype(np.uint8)
kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (7, 7))
cream_c = cv2.morphologyEx(cream, cv2.MORPH_CLOSE, kernel)
nlab, labels, stats, cents = cv2.connectedComponentsWithStats(cream_c, 8)
disc_x, disc_y = [], []
for k in range(1, nlab):
    area = stats[k, cv2.CC_STAT_AREA]
    bw = stats[k, cv2.CC_STAT_WIDTH]
    bh = stats[k, cv2.CC_STAT_HEIGHT]
    if area < 300 or bw < 20 or bh < 20 or bw > 120 or bh > 120:
        continue
    cx, cy = cents[k]
    disc_x.append(cx); disc_y.append(cy)
print("discs:", len(disc_x))
print("x sorted:", sorted(round(x,0) for x in disc_x))

# fit columns
colfit = BoardLocator._fit_hough_positions(disc_x, 9, int(W*0.05), int(W*0.14), tol=10)
print("colfit:", colfit)

# fit rows
rowfit = BoardLocator._fit_hough_positions(disc_y, 10, int(H*0.03), int(H*0.12), tol=10)
print("rowfit:", rowfit)
