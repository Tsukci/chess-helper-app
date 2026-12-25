import ctypes, sys, os
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

img = cv2.imread(r"D:\Doubao\chess-helper-app\retrain\work\col0_region.png")
H, W = img.shape[:2]
print("region", W, H)
b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = ((r > 200) & (g > 185) & (b > 140) & (r - b > 40) & (g - b > 25)).astype(np.uint8)
# 棋子圆盘是奶油色；用形态学去掉细线
kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (9, 9))
cream_c = cv2.morphologyEx(cream, cv2.MORPH_CLOSE, kernel)
n, labels, stats, centroids = cv2.connectedComponentsWithStats(cream_c, 8)
pieces = []
for i in range(1, n):
    area = stats[i, cv2.CC_STAT_AREA]
    w = stats[i, cv2.CC_STAT_WIDTH]
    h = stats[i, cv2.CC_STAT_HEIGHT]
    if area < 400 or w < 15 or h < 15:
        continue
    cx, cy = centroids[i]
    # 圆盘直径约 2*sx=~156px (物理), 这里区域约 78px/格 -> 直径约 75px
    pieces.append((cx, cy, area, w, h))
pieces.sort(key=lambda p: (round(p[1]/50), p[0]))
print(f"detected {len(pieces)} discs")
for cx, cy, area, w, h in pieces:
    print(f"  center=({cx:.0f},{cy:.0f}) area={area} w={w} h={h}")

# 聚类到列/行
xs = sorted(set(round(cx/8) for cx,_,_,_,_ in pieces))
print("x clusters (8px buckets):", [k*8 for k in xs])
