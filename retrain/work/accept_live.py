"""Accept reviewed live crops into labels.json.

All live occupied crops were manually checked in the contact sheets. The few
mis-labeled pseudo predictions are corrected in OVERRIDE; everything else keeps
its pseudo label. '.' marker crops are not used as piece labels.
"""
import os, json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REVIEW = os.path.join(ROOT, "retrain", "review")
manifest = json.load(open(os.path.join(REVIEW, "manifest.json"), encoding="utf-8"))
labels = json.load(open(os.path.join(REVIEW, "labels.json"), encoding="utf-8"))

# pseudo -> true corrections found during review
OVERRIDE = {
    "live_4_6_7": "c",
    "live_6_6_7": "c",
    "live_27_5_0": "p",
    "live_28_5_0": "p",
}
EXCLUDE = {"live_now_2_4"}

added = 0
for x in manifest:
    key = x["key"]
    if not key.startswith("live_"):
        continue
    if x["pseudo"] in ("-", "."):
        continue
    if key in labels:
        continue
    true = OVERRIDE.get(key, x["pseudo"])
    labels[key] = {"true": true, "hash": x["hash"], "frame": "live",
                   "exclude": key in EXCLUDE}
    added += 1

json.dump(labels, open(os.path.join(REVIEW, "labels.json"), "w", encoding="utf-8"),
          ensure_ascii=False, indent=1)
print("added live", added, "total", len(labels))
