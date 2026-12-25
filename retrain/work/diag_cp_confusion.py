# -*- coding: utf-8 -*-
"""炮(c/C) vs 卒(p/P) 混淆诊断：在 review 标注样本上跑原始模型与微调模型。"""
import json, os, glob
import numpy as np
import onnxruntime as ort
from PIL import Image

REVIEW = r"D:\Doubao\chess-helper-app\retrain\review"
ORIG = r"D:\Doubao\chess-helper-app\app\models\jj_piece_model.onnx"
FINE = r"D:\Doubao\chess-helper-app\retrain\work\finetuned.onnx"
MAP = r"D:\Doubao\chess-helper-app\app\models\jj_piece_map.json"

with open(MAP, "r", encoding="utf-8") as f:
    class_map = json.load(f)
idx2name = {int(k): v for k, v in class_map.items()}

with open(os.path.join(REVIEW, "labels.json"), "r", encoding="utf-8") as f:
    labels = json.load(f)

def preprocess(path):
    pil = Image.open(path).convert("RGB").resize((80, 80), Image.BILINEAR)
    arr = np.array(pil, dtype=np.float32) / 255.0
    arr = np.transpose(arr, (2, 0, 1))
    return np.ascontiguousarray(np.expand_dims(arr, 0))

def run(model_path, samples):
    sess = ort.InferenceSession(model_path, providers=["CPUExecutionProvider"])
    iname = sess.get_inputs()[0].name
    res = {}
    for key, info in samples:
        fname = f"{key}_{info['hash']}.png"
        p = os.path.join(REVIEW, fname)
        if not os.path.exists(p):
            continue
        out = sess.run(None, {iname: preprocess(p)})[0][0]
        logits = out
        e = np.exp(logits - np.max(logits))
        probs = e / np.sum(e)
        top = sorted(range(len(probs)), key=lambda k: -probs[k])[:3]
        res[key] = (info["true"], [(idx2name[k], float(probs[k])) for k in top])
    return res

samples = [(k, v) for k, v in labels.items() if not v.get("exclude", False)]
print(f"有效标注样本: {len(samples)}")

for tag, model in [("原始", ORIG), ("微调", FINE)]:
    print(f"\n===== {tag}模型 =====")
    res = run(model, samples)
    # 全类准确率
    from collections import Counter
    per = Counter()
    correct = Counter()
    confusion = Counter()
    for k, (true, tops) in res.items():
        pred = tops[0][0]
        per[true] += 1
        if pred == true:
            correct[true] += 1
        else:
            confusion[(true, pred)] += 1
    total = sum(per.values())
    right = sum(correct.values())
    print(f"  总体: {right}/{total} = {right/total*100:.1f}%")
    for cls in sorted(per):
        acc = correct[cls] / per[cls] * 100
        print(f"    {cls}: {correct[cls]}/{per[cls]} ({acc:.1f}%)")
    # 炮卒相关混淆
    print("  炮/卒相关混淆:")
    for (t, p), n in sorted(confusion.items(), key=lambda x: -x[1]):
        if t in ("c", "C", "p", "P") or p in ("c", "C", "p", "P"):
            print(f"    {t} -> {p}: {n}")
