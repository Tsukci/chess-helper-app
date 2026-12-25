import os, sys, ctypes, json
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, mss, cv2
import onnxruntime as ort
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.board_locator import BoardLocator
from app.chess.context import context

loc = BoardLocator()
win = loc.find_game_window(context.platform)
w = win['region']
top = int(round(w['top'] + 0.244 * w['height']))
left = int(round(w['left'] + 0.030 * w['width']))
height = int(round(0.553 * w['height']))
width = int(round(0.927 * w['width']))
with mss.mss() as sct:
    shot = sct.grab({'left': left, 'top': top, 'width': width, 'height': height})
img = np.asarray(shot)[:, :, :3]

cols = [71, 149, 227, 305, 383, 461, 539, 617, 695]
rows = [378, 450, 524, 599, 676, 751, 824, 904, 980, 1057]
wdx, wdy = 23, 334
xs = [(c - wdx) / width * 800 for c in cols]
ys = [(r - wdy) / height * 900 for r in rows]

with open(os.path.join(ROOT, "app", "models", "jj_piece_map.json"), encoding="utf-8") as f:
    class_map = json.load(f)

def run(model_path, tag):
    sess = ort.InferenceSession(model_path, providers=['CPUExecutionProvider'])
    iname = sess.get_inputs()[0].name
    crops = []
    H, W = img.shape[:2]
    radius = int(round(min((xs[1]-xs[0])/800*W, (ys[1]-ys[0])/900*H) / 2 * 0.95))
    for i in range(10):
        for j in range(9):
            cx = int(round(xs[j]/800*W))
            cy = int(round(ys[i]/900*H))
            c = img[max(0,cy-radius):cy+radius, max(0,cx-radius):cx+radius]
            c = cv2.resize(c, (80, 80))
            crops.append(c[:, :, ::-1].astype(np.float32)/255.0)
    arr = np.transpose(np.stack(crops), (0, 3, 1, 2)).astype(np.float32)
    out = sess.run(None, {iname: arr})[0]
    pred = np.argmax(out, axis=1)
    print(f"--- {tag} ---")
    for i in range(10):
        print(" ".join(class_map[str(pred[i*9+j])] for j in range(9)))

run(os.path.join(ROOT, "app", "models", "jj_piece_model.onnx"), "original")
run(os.path.join(ROOT, "retrain", "work", "finetuned.onnx"), "finetuned")
