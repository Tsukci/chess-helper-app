import os, sys, ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import mss, numpy as np, cv2, win32gui
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

with mss.mss() as sct:
    shot = sct.grab(sct.monitors[1])
img = np.asarray(shot)[:, :, :3]
print("desktop:", img.shape)
cv2.imencode(".png", img)[1].tofile(os.path.join(ROOT, "retrain", "work", "desktop_now.png"))

def cb(h, _):
    t = win32gui.GetWindowText(h)
    if win32gui.IsWindowVisible(h) and t.strip():
        print(hex(h), win32gui.GetWindowRect(h), repr(t))
win32gui.EnumWindows(cb, None)
