import os, json, cv2, numpy as np
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
R = os.path.join(ROOT, "retrain", "review")
m = json.load(open(os.path.join(R, "manifest.json"), encoding="utf-8"))
x = [e for e in m if e["key"] == "live_6_4_3"][0]
print(x)
fp = os.path.join(R, f"{x['key']}_{x['hash']}.png")
c = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
cv2.imencode(".png", cv2.resize(c, (160, 160)))[1].tofile(os.path.join(R, "fp_check.png"))
