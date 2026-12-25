import cv2, numpy as np, os
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
img = cv2.imread(os.path.join(ROOT, "retrain", "work", "shot_0020.png"))
# JJ window outer rect candidates
for (x0, y0, x1, y1) in [(895, 90, 1238, 1075)]:
    crop = img[y0:y1, x0:x1]
    gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY).astype(np.int16)
    bg = cv2.blur(gray, (51, 51))
    dark = (gray < bg - 10).astype(np.int32)
    colprof = dark.sum(axis=0)
    rowprof = dark.sum(axis=1)
    H, W = gray.shape

    def groups_of(prof, thr):
        out, i, n = [], 0, len(prof)
        while i < n:
            if prof[i] > thr:
                j = i
                while j + 1 < n and prof[j + 1] > thr:
                    j += 1
                out.append((i + j) / 2.0)
                i = j + 1
            else:
                i += 1
        return out

    def interior(centers, n):
        if len(centers) < n:
            return None
        start = 1 if len(centers) in (n + 1, n + 2) else 0
        sel = centers[start:start + n]
        if len(sel) < n:
            return None
        diffs = [sel[k + 1] - sel[k] for k in range(n - 1)]
        med = sorted(diffs)[len(diffs) // 2]
        if med <= 0 or max(abs(d - med) for d in diffs) > 0.18 * med:
            return None
        return sel, med

    def fit(prof, n, lo, hi):
        best = None
        for s in range(int(lo), int(hi)):
            span = (n - 1) * s
            if span >= len(prof):
                continue
            L = len(prof) - span
            acc = np.zeros(L, dtype=np.int64)
            for k in range(n):
                acc += prof[k * s:k * s + L]
            p = int(np.argmax(acc))
            score = int(acc[p])
            if best is None or score > best[0]:
                best = (score, s, p)
        if not best:
            return None
        score, s, p = best
        centers = [p + k * s for k in range(n)]
        return centers, s

    thr = 0.30 * int(colprof.max())
    grp = groups_of(colprof, thr)
    print("window", crop.shape, "col groups:", [round(g, 1) for g in grp])
    cx = interior(grp, 9)
    print("interior x:", cx)
    fx = fit(colprof, 9, W * 0.07, W * 0.16)
    print("fit x:", fx)
    thrr = 0.30 * int(rowprof.max())
    grpr = groups_of(rowprof, thrr)
    print("row groups:", [round(g, 1) for g in grpr])
    ry = interior(grpr, 10)
    print("interior y:", ry)
    fy = fit(rowprof, 10, H * 0.035, H * 0.085)
    print("fit y:", fy)
