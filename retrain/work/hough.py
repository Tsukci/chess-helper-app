import cv2, numpy as np, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
img = cv2.imread(os.path.join(ROOT, "retrain", "work", "shot_0020.png"))
x0, y0, x1, y1 = 895, 300, 1245, 870
crop = img[y0:y1, x0:x1]
g = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
g = cv2.medianBlur(g, 5)
circles = cv2.HoughCircles(g, cv2.HOUGH_GRADIENT, dp=1.2, minDist=38,
                           param1=80, param2=30, minRadius=18, maxRadius=30)
out = crop.copy()
pts = []
if circles is not None:
    for c in np.round(circles[0]).astype(int):
        cx, cy, rad = c
        pts.append((cx + x0, cy + y0, rad))
        cv2.circle(out, (cx, cy), rad, (0, 255, 0), 2)
pts.sort(key=lambda p: (p[1], p[0]))
for p in pts:
    print(f"x={p[0]:6.1f} y={p[1]:6.1f} r={p[2]}")
print("count", len(pts))
cv2.imencode(".png", out)[1].tofile(os.path.join(ROOT, "retrain", "work", "hough.png"))
