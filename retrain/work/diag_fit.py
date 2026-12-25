import ctypes, sys, os
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

from app.chess.board_locator import BoardLocator

img = cv2.imread(r"D:\Doubao\chess-helper-app\retrain\work\fullwin3.png")
H, W = img.shape[:2]
print("full", W, H)
b, g, rr = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = ((rr > 200) & (g > 185) & (b > 140) & (rr - b > 40) & (g - b > 25))
kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
cream_c = cv2.morphologyEx(cream.astype(np.uint8), cv2.MORPH_CLOSE, kernel)
nlab, labels, stats, cents = cv2.connectedComponentsWithStats(cream_c, 8)
disc_xs = []
for k in range(1, nlab):
    area = int(stats[k, cv2.CC_STAT_AREA])
    bw = int(stats[k, cv2.CC_STAT_WIDTH])
    bh = int(stats[k, cv2.CC_STAT_HEIGHT])
    if area < 400 or bw < 25 or bh < 25 or bw > 120 or bh > 120:
        continue
    disc_xs.append(float(cents[k][0]))
print("disc_xs count", len(disc_xs))

col_disc = BoardLocator._fit_hough_positions(disc_xs, 9, W*0.05, W*0.15, tol=11)
print("col_disc", col_disc)

# also try wider tol and range
for tol in (11, 14, 18):
    r = BoardLocator._fit_hough_positions(disc_xs, 9, W*0.04, W*0.18, tol=tol)
    print(f"tol={tol}:", r)
