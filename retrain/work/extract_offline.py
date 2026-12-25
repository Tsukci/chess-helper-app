"""Extract cell crops from saved full-board frames (offline seed dataset).

Reads existing root-level diagnostic frames, maps stored JJ board coords onto
the frame, runs the production model for pseudo labels, and writes a contact
sheet per frame for manual review. Writes only under retrain/review.
"""
import sys, os, json, hashlib
import ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, cv2

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context

# Each entry: file, optional window fractions (lx, ty, fw, fh) applied to the
# full-window screenshot before mapping board coords onto the cropped region.
FRAMES = [
    {"file": "live_now.png", "frac": None},
    {"file": "region_look.png", "frac": None},
    {"file": "win_now.png", "frac": (0.030, 0.244, 0.927, 0.553)},
]
REVIEW = os.path.join(ROOT, "retrain", "review")
os.makedirs(REVIEW, exist_ok=True)

p = context.get_platform("JJ")
xs, ys = p.board_coords["x"], p.board_coords["y"]

manifest = []
from app.chess.recognizer import ChessRecognizer
rec = ChessRecognizer(context)
pr = rec.context.piece_recognizer

for entry in FRAMES:
    fname = entry["file"]
    path = os.path.join(ROOT, fname)
    if not os.path.exists(path):
        continue
    img = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    H0, W0 = img.shape[:2]
    if entry["frac"]:
        lx, ty, fw, fh = entry["frac"]
        x1 = int(round(lx * W0)); y1 = int(round(ty * H0))
        x2 = int(round((lx + fw) * W0)); y2 = int(round((ty + fh) * H0))
        img = img[y1:y2, x1:x2]
    H, W = img.shape[:2]
    overlay = img.copy()
    crops, keys = [], []
    for i in range(len(ys)):
        for j in range(len(xs)):
            x = int(round(xs[j] / 800.0 * W))
            y = int(round(ys[i] / 900.0 * H))
            cv2.drawMarker(overlay, (x, y), (0, 255, 0), cv2.MARKER_CROSS, 14, 2)
            r = 38
            x1, y1 = max(0, x - r), max(0, y - r)
            x2, y2 = min(W, x + r), min(H, y + r)
            crop = img[y1:y2, x1:x2]
            crop = cv2.copyMakeBorder(crop, 0, 80 - crop.shape[0], 0, 80 - crop.shape[1],
                                      cv2.BORDER_CONSTANT, value=(0, 0, 0))
            crops.append(crop)
            keys.append((i, j))
    res = pr.recognize_batch(crops)
    sheet = np.full((10 * 80, 9 * 80, 3), 255, np.uint8)
    for (i, j), crop, r in zip(keys, crops, res):
        cls = r["class_name"] if r else "?"
        conf = round(r["confidence"], 2) if r else 0.0
        h = hashlib.md5(crop.tobytes()).hexdigest()[:10]
        cv2.imwrite(os.path.join(REVIEW, f"{fname[:-4]}_{i}_{j}_{h}.png"), crop)
        manifest.append({"key": f"{fname[:-4]}_{i}_{j}", "hash": h, "frame": fname,
                         "cell": [i, j], "pseudo": cls, "conf": conf})
        sheet[i * 80:(i + 1) * 80, j * 80:(j + 1) * 80] = crop
        cv2.putText(sheet, f"{cls} {conf}", (j * 80 + 3, i * 80 + 14),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
    cv2.imencode(".png", overlay)[1].tofile(os.path.join(REVIEW, f"overlay_{fname}"))
    cv2.imencode(".png", sheet)[1].tofile(os.path.join(REVIEW, f"contact_{fname}"))
    print(fname, "size", W, H, "crops", len(crops))

with open(os.path.join(REVIEW, "manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, ensure_ascii=False, indent=1)
print("total", len(manifest))
