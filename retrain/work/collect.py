"""Live collector: capture JJ board crops for the fine-tuning dataset.

Pipeline mirrors production geometry. Crops are written under retrain/review:
- high-confidence occupied crops and '-' background cells get a pseudo label
  in manifest.json; weak occupied crops are listed for manual labeling.
Does not touch app/models. Re-run while the board shows several skins.
"""
import sys, os, time, json, hashlib
import ctypes
ctypes.windll.shcore.SetProcessDpiAwareness(2)
import numpy as np, cv2, mss

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from app.chess.context import context
from app.chess.board_locator import BoardLocator
from app.chess.recognizer import ChessRecognizer

N_FRAMES = int(os.environ.get("COL_FRAMES", "40"))
INTERVAL = 1.2
STRONG = 0.88
EMPTY_OK = 0.70
REVIEW = os.path.join(ROOT, "retrain", "review")
os.makedirs(REVIEW, exist_ok=True)
MANIFEST = os.path.join(REVIEW, "manifest.json")

loc = BoardLocator()
rec = ChessRecognizer(context)
pr = rec.context.piece_recognizer

manifest = json.load(open(MANIFEST, encoding="utf-8")) if os.path.exists(MANIFEST) else []
seen = {x["hash"] for x in manifest}
counts = {}

with mss.mss() as sct:
    for fi in range(N_FRAMES):
        reg = loc.resolve_current_board_region()
        if not reg:
            print(f"frame {fi+1}: no board region")
            time.sleep(INTERVAL); continue
        shot = sct.grab(reg)
        img = np.asarray(shot)[:, :, :3]
        H, W = img.shape[:2]
        p = context.get_platform(context.platform)
        xs, ys = p.board_coords["x"], p.board_coords["y"]
        crops, keys = [], []
        for i in range(len(ys)):
            for j in range(len(xs)):
                x = int(round(xs[j] / 800.0 * W))
                y = int(round(ys[i] / 900.0 * H))
                r = 38
                x1, y1 = max(0, x - r), max(0, y - r)
                x2, y2 = min(W, x + r), min(H, y + r)
                crop = img[y1:y2, x1:x2]
                if crop.shape[0] < 30 or crop.shape[1] < 30:
                    continue
                crop = cv2.copyMakeBorder(crop, 0, 80 - crop.shape[0], 0, 80 - crop.shape[1],
                                          cv2.BORDER_CONSTANT, value=(0, 0, 0))
                crops.append(crop); keys.append((i, j))
        results = pr.recognize_batch(crops)
        added = 0
        for (i, j), crop, res in zip(keys, crops, results):
            if not res:
                continue
            cls, conf = res["class_name"], res["confidence"]
            if cls not in ("-", ".") and conf < EMPTY_OK:
                continue
            if cls == "-" and conf < EMPTY_OK:
                continue
            h = hashlib.md5(crop.tobytes()).hexdigest()[:10]
            if h in seen:
                continue
            seen.add(h)
            key = f"live_{fi}_{i}_{j}"
            cv2.imwrite(os.path.join(REVIEW, f"{key}_{h}.png"), crop)
            manifest.append({"key": key, "hash": h, "frame": "live",
                             "cell": [i, j], "pseudo": cls, "conf": round(conf, 3)})
            counts[cls] = counts.get(cls, 0) + 1
            added += 1
        print(f"frame {fi+1}/{N_FRAMES} added={added} total={len(manifest)}")
        time.sleep(INTERVAL)

json.dump(manifest, open(MANIFEST, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("counts:", counts)
