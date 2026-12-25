import os, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import mss, numpy as np, cv2
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
with mss.mss() as sct:
    mon = sct.monitors[1]
    shot = sct.grab(mon)
img = np.asarray(shot)[:, :, :3]
print("desktop", img.shape, "mon", mon)
cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "desktop_now.png"))
