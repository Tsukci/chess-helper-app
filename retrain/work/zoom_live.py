import os, json, cv2, numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REV = os.path.join(ROOT, "retrain", "review")
m = json.load(open(os.path.join(REV, "manifest.json"), encoding="utf-8"))
frame = os.environ.get("LIVE_FRAME", "0")
items = [{"key": x["key"], **x} for x in m
         if x["key"].startswith(f"live_{frame}_") and x["pseudo"] not in ("-", ".")]
items.sort(key=lambda v: v["cell"])
cols = 5; tile = 150
rows = (len(items) + cols - 1) // cols
sheet = np.full((rows * tile, cols * tile, 3), 255, np.uint8)
for k, x in enumerate(items):
    fp = os.path.join(REV, f"{x['key']}_{x['hash']}.png")
    crop = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.resize(crop, (tile - 20, tile - 30))
    r, c = divmod(k, cols)
    sheet[r*tile+10:r*tile+10+crop.shape[0], c*tile+10:c*tile+10+crop.shape[1]] = crop
    cv2.putText(sheet, f"{x['cell']} {x['pseudo']} {x['conf']}", (c*tile+5, r*tile+tile-8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.4, (0, 0, 255), 1)
out = os.path.join(REV, f"zoom_live_{frame}.png")
cv2.imencode(".png", sheet)[1].tofile(out)
print("tiles", len(items), sheet.shape)
