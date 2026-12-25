import os, json

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REVIEW = os.path.join(ROOT, "retrain", "review")
m = json.load(open(os.path.join(REVIEW, "manifest.json"), encoding="utf-8"))

TRUE = {
    # live_now frame
    "live_now_0_2": "B", "live_now_0_4": "K", "live_now_0_6": "B", "live_now_0_7": "R",
    "live_now_1_4": "A",
    "live_now_2_0": "R", "live_now_2_3": "C", "live_now_2_4": "C", "live_now_2_5": "A",
    "live_now_2_6": "N",
    "live_now_3_0": "P", "live_now_3_4": "r", "live_now_3_5": "n",
    "live_now_4_2": "P", "live_now_5_6": "p",
    "live_now_6_0": "p", "live_now_6_2": "p", "live_now_6_4": "p", "live_now_6_8": "p",
    "live_now_7_2": "n", "live_now_7_4": "c",
    "live_now_9_2": "b", "live_now_9_3": "a", "live_now_9_4": "k", "live_now_9_5": "a",
    "live_now_9_6": "b", "live_now_9_8": "r",
    # region_look frame
    "region_look_1_0": "R", "region_look_1_1": "N", "region_look_1_2": "B",
    "region_look_1_3": "A", "region_look_1_4": "K", "region_look_1_5": "A",
    "region_look_1_6": "B", "region_look_1_7": "R",
    "region_look_3_2": "C", "region_look_3_4": "C", "region_look_3_6": "N",
    "region_look_4_0": "P", "region_look_4_2": "P", "region_look_4_4": "P",
    "region_look_4_6": "P", "region_look_4_8": "P",
    "region_look_6_6": "p",
    "region_look_7_0": "p", "region_look_7_2": "p", "region_look_7_4": "p", "region_look_7_8": "p",
    "region_look_8_1": "c", "region_look_8_2": "n", "region_look_8_4": "c", "region_look_8_6": "n",
    # win_now frame (green landscape skin, black on top)
    "win_now_0_0": "r", "win_now_0_2": "b", "win_now_0_3": "c", "win_now_0_4": "k",
    "win_now_0_5": "a", "win_now_0_7": "n",
    "win_now_1_1": "C", "win_now_1_4": "a",
    "win_now_2_0": "n", "win_now_2_1": "R", "win_now_2_4": "b",
    "win_now_3_2": "p", "win_now_3_4": "p", "win_now_3_6": "p", "win_now_3_8": "p",
    "win_now_4_0": "p", "win_now_4_3": "c",
    "win_now_5_2": "P", "win_now_5_3": "N", "win_now_5_6": "P",
    "win_now_6_0": "P", "win_now_6_4": "P", "win_now_6_8": "P",
    "win_now_7_4": "C", "win_now_7_6": "N",
    "win_now_9_2": "B", "win_now_9_3": "A", "win_now_9_4": "K", "win_now_9_5": "A",
    "win_now_9_6": "B",
}

# Crops with a second disc intruding at the edge: exclude from training to avoid noise.
EXCLUDE = {"live_now_2_4"}

labels = {}
for x in m:
    if x["key"] in TRUE:
        labels[x["key"]] = {"true": TRUE[x["key"]], "hash": x["hash"],
                            "frame": x["frame"], "exclude": x["key"] in EXCLUDE}

with open(os.path.join(REVIEW, "labels.json"), "w", encoding="utf-8") as f:
    json.dump(labels, f, ensure_ascii=False, indent=1)
print("labeled", len(labels), "excluded", len(EXCLUDE))
