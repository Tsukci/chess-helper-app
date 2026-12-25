import os, json, numpy as np, cv2, onnxruntime as ort
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REV = os.path.join(ROOT, "retrain", "review")
m = json.load(open(os.path.join(REV, "manifest.json"), encoding="utf-8"))
cm = {0: "a", 1: "b", 2: "c", 3: "k", 4: "n", 5: "p", 6: "r", 7: "-",
      8: ".", 9: "A", 10: "B", 11: "C", 12: "K", 13: "N", 14: "P", 15: "R"}

def prep(fp):
    c = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)[:, :, ::-1]
    p = Image.fromarray(c).resize((80, 80), Image.BILINEAR)
    t = np.asarray(p, dtype=np.float32) / 255.0
    return np.transpose(t, (2, 0, 1))[None]

o = ort.InferenceSession(os.path.join(ROOT, "app", "models", "jj_piece_model.onnx"),
                        providers=["CPUExecutionProvider"])
n = ort.InferenceSession(os.path.join(ROOT, "retrain", "work", "finetuned.onnx"),
                        providers=["CPUExecutionProvider"])

for kind in ["-", "."]:
    items = [x for x in m if x["pseudo"] == kind]
    fo = fn = 0
    wrong_new = []
    for x in items:
        fp = os.path.join(REV, f"{x['key']}_{x['hash']}.png")
        t = prep(fp)
        po = o.run(None, {"input": t})[0][0].argmax()
        pn = n.run(None, {"input": t})[0][0].argmax()
        if cm[po] != kind: fo += 1
        if cm[pn] != kind:
            fn += 1
            wrong_new.append((x["key"], cm[pn], x["conf"]))
    print(kind, "n=", len(items), "orig FP=", fo, "new FP=", fn)
    for w in wrong_new[:10]:
        print("   ", w)
