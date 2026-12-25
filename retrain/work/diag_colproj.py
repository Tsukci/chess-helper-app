import ctypes, sys, os
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

img = cv2.imread(r"D:\Doubao\chess-helper-app\retrain\work\col0_region.png")
H, W = img.shape[:2]
b, g, r = img[:, :, 0].astype(np.int16), img[:, :, 1].astype(np.int16), img[:, :, 2].astype(np.int16)
cream = ((r > 200) & (g > 185) & (b > 140) & (r - b > 40) & (g - b > 25)).astype(np.uint8)
cp = cream.sum(axis=0)

def segs(prof, thr, bridge):
    out = []
    i = 0
    n = len(prof)
    while i < n:
        if prof[i] > thr:
            j = i
            while j + 1 < n and (prof[j+1] > thr or (j+bridge < n and prof[j+1:j+bridge].max() > thr)):
                j += 1
            seg = prof[i:j+1]
            out.append(float(np.average(np.arange(i, j+1), weights=seg)))
            i = j + 1
        else:
            i += 1
    return out

for thr in (30, 50, 80):
    dc = segs(cp, thr, 22)
    print(f"thr={thr}: {len(dc)} cols -> {[round(x,1) for x in dc]}")
