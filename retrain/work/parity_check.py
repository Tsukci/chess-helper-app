"""Parity gate: convert the original JJ ONNX to torch and compare outputs.

Only prints a report; does not touch app/models. Exit 0 only if argmax and
probability agreement are within tolerance (conversion is trustworthy to train).
"""
import sys, os, json
import numpy as np
import onnxruntime as ort
import torch

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
ONNX_SRC = os.path.join(ROOT, "app", "models", "jj_piece_model.onnx")
ONNX = os.path.join(ROOT, "retrain", "work", "model_copy.onnx")
import shutil
shutil.copyfile(ONNX_SRC, ONNX)
MAP = os.path.join(ROOT, "app", "models", "jj_piece_map.json")

rng = np.random.default_rng(0)
batch = rng.random((24, 3, 80, 80), dtype=np.float32)

# Original ONNX
sess = ort.InferenceSession(ONNX, providers=["CPUExecutionProvider"])
in_name = sess.get_inputs()[0].name
ort_out = sess.run(None, {in_name: batch})[0]
ort_prob = np.exp(ort_out - ort_out.max(axis=1, keepdims=True))
ort_prob /= ort_prob.sum(axis=1, keepdims=True)

# Converted torch (pass ModelProto to avoid the Windows temp-file bug in onnx2torch)
import onnx
from onnx2torch import convert
tmodel = convert(onnx.load(ONNX))
tmodel.eval()
with torch.no_grad():
    th_out = tmodel(torch.from_numpy(batch)).numpy()
th_prob = np.exp(th_out - th_out.max(axis=1, keepdims=True))
th_prob /= th_prob.sum(axis=1, keepdims=True)

arg_eq = (ort_prob.argmax(1) == th_prob.argmax(1)).mean()
mae = float(np.abs(ort_prob - th_prob).mean())
max_diff = float(np.abs(ort_prob - th_prob).max())
print(f"argmax agreement: {arg_eq:.3f}")
print(f"prob MAE: {mae:.5f}  max abs diff: {max_diff:.5f}")

with open(MAP, encoding="utf-8") as f:
    cmap = json.load(f)
for i in range(6):
    print(i, cmap[str(ort_prob[i].argmax())], round(float(ort_prob[i].max()), 3),
          "|", cmap[str(th_prob[i].argmax())], round(float(th_prob[i].max()), 3))

ok = arg_eq >= 0.95 and mae < 0.02
print("PARITY_OK" if ok else "PARITY_FAIL")
sys.exit(0 if ok else 1)
