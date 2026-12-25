import os, sys, json, random, collections
import numpy as np, torch, onnxruntime as ort

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "retrain", "work"))
import train as T

random.seed(7); np.random.seed(7)

samples = T.load_crops()
by_cls = collections.defaultdict(list)
for c, y in samples:
    by_cls[y].append((c, y))
train, val = [], []
for y, items in by_cls.items():
    random.shuffle(items)
    n_val = max(1, len(items) // 4) if len(items) >= 2 else 0
    val.extend(items[:n_val]); train.extend(items[n_val:])

vx = torch.stack([T.preprocess(c) for c, _ in val])
vy = np.array([T.CHAR2IDX[y] for _, y in val])

orig = ort.InferenceSession(T.COPY_ONNX, providers=["CPUExecutionProvider"])
new = ort.InferenceSession(T.OUT_ONNX, providers=["CPUExecutionProvider"])

def preds(sess):
    out = sess.run(None, {"input": vx.numpy()})[0]
    return out.argmax(1), out

op, op_log = preds(orig)
np_, np_log = preds(new)

print(f"{'true':4} {'orig':4} {'new':4} {'origP':6} {'newP':6}")
for i in range(len(val)):
    t = T.IDX2CHAR[vy[i]]
    o = T.IDX2CHAR[op[i]]
    n = T.IDX2CHAR[np_[i]]
    flag = "" if n == t else "  <-- new wrong"
    if o != t and n == t:
        flag = "  <-- orig wrong, fixed"
    print(f"{t:4} {o:4} {n:4} {op_log[i].max():.3f}  {np_log[i].max():.3f}{flag}")

for name, p in [("orig", op), ("new", np_)]:
    acc = (p == vy).mean()
    print(name, "val acc", round(float(acc), 4))
    per = {}
    for c in set(vy):
        m = vy == c
        per[T.IDX2CHAR[c]] = round(float((p[m] == c).mean()), 3)
    print("  per-class", per)
