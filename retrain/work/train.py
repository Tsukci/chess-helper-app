"""Fine-tune the converted chess-piece model on labeled offline crops.

Isolation contract:
- Reads original ONNX only through retrain/work/model_copy.onnx.
- Writes products under retrain/work and retrain/review; never touches
  app/models. Swap happens only after the separate eval comparison passes.
- Input preprocessing mirrors app/chess/piece_recognizer.py _preprocess.
"""
import os, sys, json, random, collections
import numpy as np
import cv2
import onnx
import torch
import torch.nn as nn
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from onnx2torch import convert

WORK = os.path.join(ROOT, "retrain", "work")
REVIEW = os.path.join(ROOT, "retrain", "review")
COPY_ONNX = os.path.join(WORK, "model_copy.onnx")
OUT_ONNX = os.path.join(WORK, "finetuned.onnx")

random.seed(7); np.random.seed(7); torch.manual_seed(7)

# class map (idx -> char), mirror app/models/jj_piece_map.json
IDX2CHAR = {0: "a", 1: "b", 2: "c", 3: "k", 4: "n", 5: "p", 6: "r",
            7: "-", 8: ".", 9: "A", 10: "B", 11: "C", 12: "K", 13: "N",
            14: "P", 15: "R"}
CHAR2IDX = {v: k for k, v in IDX2CHAR.items()}


def load_crops():
    """Return list of (bgr crop, char label)."""
    manifest = json.load(open(os.path.join(REVIEW, "manifest.json"), encoding="utf-8"))
    labels = json.load(open(os.path.join(REVIEW, "labels.json"), encoding="utf-8"))
    samples = []
    # labeled piece crops (skip explicit exclusions)
    for key, meta in labels.items():
        if meta.get("exclude"):
            continue
        fp = os.path.join(REVIEW, f"{key}_{meta['hash']}.png")
        crop = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
        if crop is None:
            continue
        samples.append((crop, meta["true"]))
    # empty/background negatives from pseudo '-' cells
    for x in manifest:
        if x["pseudo"] == "-":
            fp = os.path.join(REVIEW, f"{x['key']}_{x['hash']}.png")
            crop = cv2.imdecode(np.fromfile(fp, dtype=np.uint8), cv2.IMREAD_COLOR)
            if crop is None:
                continue
            samples.append((crop, "-"))
    return samples


def preprocess(crop):
    """Mirror piece_recognizer._preprocess -> torch CHW tensor (3,80,80)."""
    arr = crop[:, :, ::-1]  # BGR -> RGB
    pil = Image.fromarray(arr).resize((80, 80), Image.BILINEAR)
    t = np.asarray(pil, dtype=np.float32) / 255.0
    t = np.transpose(t, (2, 0, 1))
    return torch.from_numpy(np.ascontiguousarray(t))


def main():
    epochs = int(os.environ.get("FT_EPOCHS", "60"))
    stage = os.environ.get("FT_STAGE", "head")  # head | full

    samples = load_crops()
    by_cls = collections.defaultdict(list)
    for c, y in samples:
        by_cls[y].append((c, y))
    print("samples:", len(samples), "classes:", {k: len(v) for k, v in sorted(by_cls.items())})

    train, val = [], []
    for y, items in by_cls.items():
        random.shuffle(items)
        n_val = max(1, len(items) // 4) if len(items) >= 2 else 0
        val.extend(items[:n_val]); train.extend(items[n_val:])
    print("train", len(train), "val", len(val))

    def make_batch(items):
        x = torch.stack([preprocess(c) for c, _ in items])
        y = torch.tensor([CHAR2IDX[y] for _, y in items], dtype=torch.long)
        return x, y

    proto = onnx.load(COPY_ONNX)
    model = convert(proto)
    model.train()

    # freeze everything by default; head-only training stage
    for p in model.parameters():
        p.requires_grad = False
    head = None
    for n, m in model.named_modules():
        if n.startswith("classifier"):
            head = m
    if head is None:
        raise RuntimeError("classifier head not found")
    for p in head.parameters():
        p.requires_grad = True

    if stage == "full":
        for p in model.parameters():
            p.requires_grad = True
        lr = 1e-5
    else:
        lr = 3e-4

    counts = collections.Counter(y for _, y in train)
    weights = torch.tensor(
        [1.0 / max(counts[IDX2CHAR[i]], 1) for i in range(16)], dtype=torch.float32)
    weights = weights / weights.mean()
    crit = nn.CrossEntropyLoss(weight=weights)
    opt = torch.optim.AdamW([p for p in model.parameters() if p.requires_grad],
                            lr=lr, weight_decay=1e-4)

    vx, vy = make_batch(val)
    best_val = 1e9; best_state = None
    for ep in range(epochs):
        model.train()
        random.shuffle(train)
        tx, ty = make_batch(train)
        opt.zero_grad()
        logits = model(tx)
        loss = crit(logits, ty)
        loss.backward(); opt.step()

        model.eval()
        with torch.no_grad():
            vl = crit(model(vx), vy).item()
            acc = (model(vx).argmax(1) == vy).float().mean().item()
        if vl < best_val:
            best_val = vl
            best_state = {k: v.detach().clone() for k, v in model.state_dict().items()}
        if ep % 10 == 0 or ep == epochs - 1:
            print(f"ep {ep:02d} train {loss.item():.4f} val {vl:.4f} acc {acc:.3f}")

    if best_state:
        model.load_state_dict(best_state)

    # export ONNX (isolated output), then embed weights into a single file
    # (the original app model is single-file; external .data would be missed)
    model.eval()
    dummy = torch.zeros(1, 3, 80, 80)
    ext = os.path.join(WORK, "finetuned_ext.onnx")
    torch.onnx.export(model, dummy, ext,
                      input_names=["input"], output_names=["output"],
                      opset_version=18, dynamic_axes={"input": {0: "batch"}})
    proto = onnx.load(ext, load_external_data=True)
    onnx.save(proto, OUT_ONNX, save_as_external_data=False)
    print("exported", OUT_ONNX)

    # val report against original and finetuned
    import onnxruntime as ort
    orig = ort.InferenceSession(COPY_ONNX, providers=["CPUExecutionProvider"])
    new = ort.InferenceSession(OUT_ONNX, providers=["CPUExecutionProvider"])

    def run(sess, x):
        out = sess.run(None, {"input": x.numpy()})[0]
        return out.argmax(1)

    o_acc = (run(orig, vx) == vy.numpy()).mean()
    n_acc = (run(new, vx) == vy.numpy()).mean()
    report = {"train": len(train), "val": len(val),
              "orig_val_acc": float(o_acc), "finetuned_val_acc": float(n_acc),
              "stage": stage}
    json.dump(report, open(os.path.join(WORK, "eval_report.json"), "w"), indent=1)
    print("report:", report)


if __name__ == "__main__":
    main()
