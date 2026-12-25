import ctypes, sys, os, time
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import cv2, numpy as np, win32gui, mss

sys.path.insert(0, r"D:\Doubao\chess-helper-app")
os.chdir(r"D:\Doubao\chess-helper-app")

def find_win():
    def cb(h, _):
        if win32gui.GetWindowText(h) == "JJ象棋":
            wins.append(h)
    wins = []
    win32gui.EnumWindows(cb, None)
    return wins[0] if wins else None

hwnd = find_win()
print("hwnd", hex(hwnd) if hwnd else None)
r = win32gui.GetWindowRect(hwnd)
print("rect", r, "W", r[2]-r[0], "H", r[3]-r[1])

from app.chess.board_locator import BoardLocator
from app.chess.recognizer import ChessRecognizer
from app.chess.context import context

loc = BoardLocator(context)
w = {'left': r[0], 'top': r[1], 'width': r[2]-r[0], 'height': r[3]-r[1]}
reg = loc._detect_jj_grid(w)
print("reg", reg)
plat = context.get_platform(context.platform)
print("board_coords", plat.board_coords)

with mss.mss() as sct:
    shot = sct.grab(reg)
img = np.asarray(shot)[:, :, :3]
cv2.imwrite(r"D:\Doubao\chess-helper-app\retrain\work\col0_region.png", img)

# replicate recognizer crop for problem cells
x_arr = plat.board_coords['x']
y_arr = plat.board_coords['y']
# resize region to 800 wide
h0, w0 = img.shape[:2]
resized = cv2.resize(img, (800, int(h0*800/w0)), interpolation=cv2.INTER_LANCZOS4)
pad = 48
resized = cv2.copyMakeBorder(resized, pad, pad, pad, pad, cv2.BORDER_REPLICATE)
h_res = resized.shape[0] - 2*pad
w_res = resized.shape[1] - 2*pad
print("resized", resized.shape, "h_res", h_res, "w_res", w_res)

def xc(j): return int(round(x_arr[j]/800.0*w_res)) + pad
def yc(i): return int(round(y_arr[i]/900.0*h_res)) + pad

cells = [(0,0),(0,1),(0,2),(7,1),(7,2),(7,0),(9,0),(9,1),(1,0),(1,1)]
for (i,j) in cells:
    cx = xc(j); cy = yc(i)
    if j == 0: xr = (x_arr[1]-x_arr[0])//2
    elif j == 8: xr = (x_arr[8]-x_arr[7])//2
    else: xr = min((x_arr[j]-x_arr[j-1])//2,(x_arr[j+1]-x_arr[j])//2)
    if i == 0: yr = (y_arr[1]-y_arr[0])//2
    elif i == 9: yr = (y_arr[9]-y_arr[8])//2
    else: yr = min((y_arr[i]-y_arr[i-1])//2,(y_arr[i+1]-y_arr[i])//2)
    cr = int((xr+yr)//2*0.95)
    crop = resized[cy-cr:cy+cr, cx-cr:cx+cr]
    fn = rf"D:\Doubao\chess-helper-app\retrain\work\cell_{i}_{j}.png"
    cv2.imwrite(fn, crop)
    print(f"cell({i},{j}) cx={cx} cy={cy} cr={cr} -> {fn} shape={crop.shape}")
