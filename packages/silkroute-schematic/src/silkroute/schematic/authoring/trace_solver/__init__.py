"""Phase 4d-trace-solver — drawn-trace + smart-label routing pipeline.

Stage 1 (4d-trace-1): :func:`solve_mst_pairs` decides which pin pairs
to draw as wires for each net.

Stage 2 (4d-trace-2): :func:`emit_wire_segments` turns those MST edges
into concrete orthogonal ``WireSegment``s.

Stage 3 (4d-trace-3): :func:`shift_parallel_overlaps` nudges segments
apart when two would render on top of each other (same axis + coord
+ overlapping range).

Stage 4 (4d-trace-4): :func:`decide_labels` picks the per-net label
policy — ``NO_LABEL`` / ``SINGLE_LABEL`` / ``POWER_SYMBOLS_ONLY`` /
``PER_PIN_LABEL`` — replacing the coarse "suppress all per-pin labels
for drawn nets" Round-1 convention.

Stage 5 (4d-trace-5): :func:`cleanup_segments` polishes the segment
list — dedupe + co-linear merge + Z-shape balancing — and
:func:`count_turns` reports per-net bend counts for QA.

See ``design/phase_4d_trace_solver_strategy.md`` for the locked
decisions and pipeline shape.
"""
from .astar_router import (
    A_STAR_BBOX_PAD_MM,
    A_STAR_GRID_MM,
    MAX_A_STAR_NODES,
    astar_route,
)
from .cleanup import (
    MAX_CLEANUP_ITERS,
    cleanup_segments,
    count_turns,
)
from .label_placement import (
    LabelDecision,
    LabelPolicy,
    decide_labels,
)
from .mst_pair_solver import DEGENERATE_EPS_MM, solve_mst_pairs
from .overlap_shift import (
    MAX_OVERLAP_SHIFT_ITERS,
    PARALLEL_SHIFT_MM,
    PARALLEL_SHIFT_TOLERANCE_MM,
    SHIFT_CROSSING_PENALTY_MM,
    shift_parallel_overlaps,
)
from .trace_lines_emitter import (
    DEFAULT_BEND_PENALTY_MM,
    DETOUR_CLEARANCE_MM,
    WIRE_CROSSING_PENALTY_MM,
    emit_wire_segments,
)
from .trace_lines_emitter import (
    _perpendicular_crosses as perpendicular_crosses,
)
from .types import MstSolution, PinAnchor, TraceEdge, WireSegment

__all__ = [
    "A_STAR_BBOX_PAD_MM",
    "A_STAR_GRID_MM",
    "DEFAULT_BEND_PENALTY_MM",
    "DEGENERATE_EPS_MM",
    "DETOUR_CLEARANCE_MM",
    "LabelDecision",
    "LabelPolicy",
    "MAX_A_STAR_NODES",
    "MAX_CLEANUP_ITERS",
    "MAX_OVERLAP_SHIFT_ITERS",
    "MstSolution",
    "PARALLEL_SHIFT_MM",
    "PARALLEL_SHIFT_TOLERANCE_MM",
    "PinAnchor",
    "SHIFT_CROSSING_PENALTY_MM",
    "TraceEdge",
    "WIRE_CROSSING_PENALTY_MM",
    "WireSegment",
    "astar_route",
    "cleanup_segments",
    "count_turns",
    "decide_labels",
    "emit_wire_segments",
    "perpendicular_crosses",
    "shift_parallel_overlaps",
    "solve_mst_pairs",
]
