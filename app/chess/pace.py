"""人类化节奏：按局面难度给「思考时间」一个 0–1 刻度。

* 难度 ``d`` ∈ [0, 1]：0 = 一眼就能走的简单步（唯一应着 / 明显优势着），
  1 = 复杂难选的局面（多个候选着法评分接近）。
* 引擎侧：先做一次很短的 MultiPV 探测（``PROBE_MS``），看最佳与次佳候选的分差
  （厘兵）。分差越小越难；再按难度在 ``[THINK_EASY_FACTOR, THINK_HARD_FACTOR]``
  × 基础预算（由 depth / movetime 设置换算）之间取实际思考时间，并做上下限钳制。
  这样简单的步子很快出手、难的局面想得更久，接近人下棋的节奏。
* 自动走子侧（``app/chess/auto_player.py``）也拿同一个难度刻度来伸缩落子前的
  随机等待，保证「想得久 → 落子也稍慢」的观感一致。

本模块只做纯计算，不依赖 Qt / 引擎进程，方便单元测试。
"""
from __future__ import annotations

from typing import Optional

# ---- 引擎思考时间（毫秒） ----
PROBE_MS = 600                 # 快速探测用时
PROBE_MULTIPV = 3              # 探测候选着法数量
THINK_EASY_FACTOR = 0.55       # 难度 0（简单）→ 基础预算 × 0.55
THINK_HARD_FACTOR = 1.75       # 难度 1（困难）→ 基础预算 × 1.75
THINK_MIN_MS = 1200            # 再简单也得想 1.2 秒
THINK_MAX_MS = 9000            # 再难最多想 9 秒（避免拖到步时超时）

# ---- 难度换算 ----
GAP_FULL_CP = 260.0            # 最佳与次佳分差 ≥ 260 厘兵 → 难度 0（明显着法）
GAP_ZERO_CP = 8.0              # 分差 ≤ 8 厘兵 → 难度 1（几乎一样好，最难选）


def clamp01(value) -> float:
    try:
        v = float(value)
    except (TypeError, ValueError):
        return 0.0
    return max(0.0, min(1.0, v))


def count_pieces(board=None, fen: Optional[str] = None) -> int:
    """数棋盘上还剩多少个棋子（子力规模 ≈ 对局阶段）。"""
    if board:
        try:
            return sum(1 for row in board for c in row if c not in (None, "", "-", "."))
        except TypeError:
            pass
    if fen:
        try:
            head = str(fen).split()[0]
        except Exception:
            head = ""
        n = 0
        for ch in head:
            if ch == "/":
                continue
            if ch.isdigit():
                continue
            if ch.isalpha():
                n += 1
        return n
    return 0


def phase_factor(pieces: int) -> float:
    """对局阶段系数：开局（人多）明显更快，残局（子少）略快，中局最慢。"""
    if pieces >= 28:
        return 0.25   # 开局：着法套路化，出手快
    if pieces >= 23:
        return 0.70
    if pieces <= 0:
        return 1.0    # 不知道子数就当常规局面
    if pieces <= 9:
        return 0.8    # 残局：可选着法少
    return 1.0


def gap_to_difficulty(gap_cp, lines: Optional[int] = None) -> float:
    """候选分差（厘兵）→ 难度：分差大=简单（0），分差小=难（1）。"""
    if lines is not None and lines <= 1:
        return 0.03   # 唯一应着 / 只有一条候选 → 几乎不用想
    if gap_cp is None:
        return 0.5    # 没有探测数据时的中性值
    try:
        gap = abs(float(gap_cp))
    except (TypeError, ValueError):
        return 0.5
    span = max(1.0, GAP_FULL_CP - GAP_ZERO_CP)
    return clamp01((GAP_FULL_CP - gap) / span)


def estimate_difficulty(board=None, probe=None, is_red: bool = True,
                        fen: Optional[str] = None) -> float:
    """综合探测分差与对局阶段给出 0–1 难度（无探测时退化为按阶段估计）。"""
    pieces = count_pieces(board, fen)
    lines = None
    gap = None
    if isinstance(probe, dict):
        lines = probe.get("lines")
        gap = probe.get("gap")
    if lines is None and gap is None:
        base = 0.5
    else:
        base = gap_to_difficulty(gap, lines)
    d = base * phase_factor(pieces)
    return round(max(0.02, min(0.97, d)), 3)


def adaptive_think_ms(engine_params, difficulty) -> int:
    """按难度把基础预算伸缩成实际思考时间（毫秒，已钳制）。"""
    from app.chess.engine import resolve_go_command

    try:
        _param, value = resolve_go_command(engine_params)
        base = int(value)
    except Exception:
        base = 3000
    d = clamp01(difficulty)
    factor = THINK_EASY_FACTOR + (THINK_HARD_FACTOR - THINK_EASY_FACTOR) * d
    ms = int(round(base * factor))
    return max(THINK_MIN_MS, min(THINK_MAX_MS, ms))
