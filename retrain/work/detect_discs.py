import cv2, numpy as np, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
img = cv2.imread(os.path.join(ROOT, "retrain", "work", "shot_0020.png"))
print("img", img.shape)
# JJ window approximate crop (physical pixels in screenshot)
x0, y0, x1, y1 = 895, 130, 1240, 980
crop = img[y0:y1, x0:x1]
b, g, r = crop[:, :, 0].astype(np.int16), crop[:, :, 1].astype(np.int16), crop[:, :, 2].astype(np.int16)
cream = (r > 195) & (g > 170) & (b > 120) & (r - b > 35) & (g - b > 20)
cream = cv2.morphologyEx(cream.astype(np.uint8), cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
n, lab, stats, cents = cv2.connectedComponentsWithStats(cream, 8)
pts = []
for i in range(1, n):
    area = stats[i, cv2.CC_STAT_AREA]
    if area < 250:
        continue
    cx, cy = cents[i]
    pts.append((cx + x0, cy + y0, area))
pts.sort(key=lambda p: (p[1], p[0]))
for p in pts:
    print(f"x={p[0]:6.1f} y={p[1]:6.1f} area={p[2]}")
print("count", len(pts))
