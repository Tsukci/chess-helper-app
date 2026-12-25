import os, json, cv2, numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REVIEW = os.path.join(ROOT, "retrain", "review")
m = json.load(open(os.path.join(REVIEW, "manifest.json"), encoding="utf-8"))
low = [x for x in m if x["pseudo"] not in ("-", ".")]
cols = 4
tile = 150
rows = (len(low) + cols - 1) // cols
sheet = np.full((rows * tile, cols * tile, 3), 255, np.uint8)
for k, x in enumerate(low):
    fp = os.path.join(REVIEW, f"{x['key']}_{x['hash']}.png")
    crop = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
    crop = cv2.resize(crop, (tile - 20, tile - 30))
    r, c = divmod(k, cols)
    sheet[r*tile+10:r*tile+10+crop.shape[0], c*tile+10:c*tile+10+crop.shape[1]] = crop
    cv2.putText(sheet, f"{x['key']} {x['pseudo']}", (c*tile+5, r*tile+tile-8),
                cv2.FONT_HERSHEY_SIMPLEX, 0.42, (0, 0, 255), 1)
cv2.imencode(".png", sheet)[1].tofile(os.path.join(REVIEW, "zoom_review.png"))
print("tiles", len(low), "size", sheet.shape)
