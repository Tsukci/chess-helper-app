import os, sys, onnx
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, ROOT)
from onnx2torch import convert
proto = onnx.load(os.path.join(ROOT, "retrain", "work", "model_copy.onnx"))
m = convert(proto)
for name, mod in m.named_modules():
    print(name, type(mod).__name__)
print("--- params ---")
for n, p in m.named_parameters():
    print(n, tuple(p.shape))
