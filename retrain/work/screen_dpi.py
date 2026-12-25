# -*- coding: utf-8 -*-
"""DPI-aware screenshot + screen/workarea metrics."""
import ctypes
from ctypes import wintypes

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass

u = ctypes.windll.user32
u.SetProcessDPIAware()

sm_x = u.GetSystemMetrics(0)
sm_y = u.GetSystemMetrics(1)

class RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long),
                ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

wa = RECT()
# SPI_GETWORKAREA = 0x0030
u.SystemParametersInfoW(0x0030, 0, ctypes.byref(wa), 0)
print(f"screen: {sm_x}x{sm_y}")
print(f"workarea: {wa.left},{wa.top} - {wa.right},{wa.bottom}  ({wa.right-wa.left}x{wa.bottom-wa.top})")

from PIL import ImageGrab
img = ImageGrab.grab(bbox=(0, 0, sm_x, sm_y))
out = r"D:\Doubao\chess-helper-app\retrain\work\screen_phys.png"
img.save(out)
print("saved:", out, img.size)