import cv2, numpy as np, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
img = cv2.imread(os.path.join(ROOT, "retrain", "work", "shot_0020.png"))
x0, y0, x1, y1 = 900, 300, 1230, 870
crop = img[y0:y1, x0:x1].copy()
for x in range(0, crop.shape[1], 20):
    cv2.line(crop, (x, 0), (x, crop.shape[0]), (0, 255, 0), 1)
    cv2.putText(crop, str(x + x0), (x + 2, 16), cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 255, 0), 1)
for y in range(0, crop.shape[0], 40):
    cv2.line(crop, (0, y), (crop.shape[1], y), (255, 0, 0), 1)
cv2.imencode(".png", crop)[1].tofile(os.path.join(ROOT, "retrain", "work", "jj_ruler.png"))
print(crop.shape)
