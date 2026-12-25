# Fine-tuning workspace (isolated, local only)

## Isolation contract
- Original models backed up in `retrain/backup/` (4 files + RESTORE.md).
- Everything here writes under `retrain/`; `app/models/` is never overwritten
  until the A/B comparison passes.
- `retrain/` is gitignored; runtime `app/json/game_config.json` must not be committed.

## Layout
- `work/parity_check.py`  ONNX -> torch consistency check (PARITY_OK, 100% argmax).
- `work/extract_offline.py`  cut 9x10 crops from saved full-board frames, build
  manifest + contact sheets.
- `work/make_labels.py`  write `review/labels.json` (manual ground truth).
- `work/zoom_win.py` / `zoom_sheet.py`  zoom contact sheets for review.
- `work/train.py`  head-only fine-tune, export `work/finetuned.onnx`, eval report.
- `work/eval_detail.py`  per-sample / per-class original vs finetuned comparison.
- `work/check_markers.py`  verify '.' marker cells do not regress.
- `review/manifest.json`  all crops + pseudo labels; `review/labels.json`  manual truth.

## Reproduce
```
.venv\Scripts\python.exe retrain\work\extract_offline.py
.venv\Scripts\python.exe retrain\work\make_labels.py
.venv\Scripts\python.exe retrain\work\train.py
.venv\Scripts\python.exe retrain\work\eval_detail.py
```

## Current dataset (offline seed)
- 81 labeled pieces, 13 classes (A B C K N P R / a b c k n p r), ~120 '-' negatives.
- Frames: live_now, region_look (blue-grey stone), win_now (green landscape).
- Head-only stage: val acc 1.000 vs original 0.969 on held-out offline crops.
- NOT yet validated on unseen skins; do not swap `app/models` before live A/B.

## Live run (2026-12-10 20:30)
- Live collection: 156 reviewed crops added; final 237 labeled pieces + 783 negatives.
- Retrained head-only; embedded single-file ONNX (weights inline, no external .data).
  Export pitfall: torch.onnx.export writes external `*.onnx.data`; reload with
  `onnx.load(..., load_external_data=True)` and re-save `save_as_external_data=False`.
- Offline held-out: finetuned 0.996 vs original 0.980; one clipped edge negative
  called `n` (the crop itself partly shows a horse, not a clean empty cell).
- `app/models/jj_piece_model.onnx` now holds the finetuned single-file model;
  pristine original remains in `retrain/backup/` for rollback.
- Remaining live issue (locator geometry, not model): captured region clips one
  rank on this skin, so a back-rank 帅/将 is unseen and the board loops as illegal.
  Recognized visible pieces match the ground truth; next fix belongs to
  board_locator region/row anchoring (outer-border span, not disc-row centers).

## 2026-12-11 00:20 left-column phantom + half-column shift
- Screenshot `work/shot_0020.png` (warm wood / dark-red skin, unseen in training).
- Assistant col0 shows phantom discs 砲/砲/卒/卒; left half pieces land one column
  right of the JJ source (bottom rank 車象士将士象馬車 maps assistant col1..8).
- Two candidate roots, not yet separated:
  1. Geometry: `_detect_jj_grid` x is anchored by dark line projection only
     (`interior` on colprof); when line groups fail on this skin the fallback
     `fit(colprof,9,...)` can phase-bias xs[0] left of true file 0, so crop0
     clips a half disc and file 0 disc bleeds into crop1. Rows already use
     cream-disc-row arbitration; columns do not.
  2. Model: unseen-skin edge crops misfire; recognizer has no piece->empty
     downgrade based on disc presence (only empty->piece upgrade on cream).
- Live window was closed when diagnosed; 00:20 session DEBUG board array was
  not persisted (root gui_err.log stopped at 20:39; Library log is INFO only).
- `work/probe.py` upgraded to dump xs/ys + grid overlay (probe_grid.png) and
  raw region (probe_raw.png); rerun once the JJ board is visible to get the
  actual detected xs/ys and per-cell evidence.

## 2026-12-11 11:39 green skin: uniform one-row down shift, bottom rank clipped
- Screenshot `shot_0020.png` reused; live board in `win_full.png`, `probe_raw.png`.
- Symptom: overlay empty grid. Recognized board is shifted one row down:
  truth row0 -> recognized row1 ... truth row8 (black back rank) -> row9, clipped.
  Black king unseen -> illegal -> overlay clears, engine no move.
- Probe array cross-check confirms uniform one-row shift, bottom rank lost.
- Root: `_detect_jj_grid` row calibration uses line projection; on this green skin
  decorative horizontal rails inflate the vertical spacing (sy 75 vs true ~71)
  and phase biases top, so the last rank falls outside the crop. Disc-row
  arbitration is weak here because cream mask misses many green-skin discs.
- Diagnostic scripts: `diag_rows.py`, `diag_frame.py`, `diag_vframe.py`,
  `diag_disc.py`, `diag_vframe.py`; `probe.py` dumps xs/ys + grid overlay.
- Planned fix: anchor the 10-row lattice to the outer-frame span (constrain sy
  near sx, equal cells) instead of free row-projection fit; verify on stone +
  green skins. Do not regress x alignment.

## 2026-12-11 11:48 rollback + live observation
- Local JJ model restored to backup original (8,950,257); finetuned model still on origin/main (7b2ca21).
- Live check: probe array still one row down; black/red back rank clipped; checker dropped 852 frames,
  overlay frozen on cached opening board, engine never re-analyzes. Matches task #15 root.
- sx=78, sy=75 (near square, spacing fine); defect is lattice phase/start, unstable between frames
  (ys[0] jumps 295 -> 446). Line/frame projection on green skin is too noisy for a clean anchor.
- Empirical fraction crop (top 0.244H, h 0.553H) also clips a little; opening target moved mid-game.
- Geometry fix still pending: anchor 10-row lattice to frame span with sy constrained near sx,
  verify stone + green; do not regress x alignment.

## Next steps
1. Bring the JJ board up, play/observe several skins; run `work/collect.py`
   (COL_FRAMES env) to grow the live dataset.
2. Label weak/ambiguous live crops, extend `review/labels.json`.
3. Re-run train + eval; only replace `app/models/jj_piece_model.onnx` if the
   finetuned model is not worse on the manual validation set and live check.
4. Rollback if needed: follow `retrain/backup/RESTORE.md`.

## Known env notes
- onnx2torch: pass a loaded ModelProto (not file path) to avoid the Windows
  temp-file PermissionError; use a copy in `work/`.
- torch.onnx.export needs `onnxscript` installed; exported graph stays opset 18
  (onnxruntime 1.23 loads it fine).
- numpy was upgraded to 2.2.6; cv2 / onnxruntime / torch imports verified OK.
