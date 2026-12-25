import os, json, cv2, numpy as np, sys
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REVIEW = os.path.join(ROOT, "retrain", "review")
L = json.load(open(os.path.join(REVIEW, "labels.json"), encoding="utf-8"))
items = [{"key": k, **v} for k, v in L.items() if k.startswith("win_now") and not v["exclude"]]
items.sort(key=lambda v: v["key"])
cols = 4; tile = 150
rows = (len(items) + cols - 1) // cols
sheet = np.full((rows * tile, cols * tile, 3), 255, np.uint8)
for k, x in enumerate(items):
    fp = os.path.join(REVIEW, f"{x['key']}_{x['hash']}.png")
    crop = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.resize(crop, (tile - 20, tile - 30))
    r, c = divmod(k, cols)
    sheet[r*tile+10:r*tile+10+crop.shape[0], c*tile+10:c*tile+10+crop.shape[1]] = crop
    cv2.putText(sheet, f"{x['key']}->{x['true']}", (c*tile+5, r*tile+tile-8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 255), 1)
cv2.imencode(".png", sheet)[1].tofile(os.path.join(REVIEW, "zoom_win.png"))
print("tiles", len(items), sheet.shape)
