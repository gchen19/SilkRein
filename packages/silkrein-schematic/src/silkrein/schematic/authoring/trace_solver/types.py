"""Shared dataclasses for the Phase 4d trace-solver pipeline.

Each solver in the pipeline (mst_pair_solver → trace_lines_emitter →
overlap_shift → label_placement → cleanup) is pure: takes its input,
returns its output, no shared mutable state. These dataclasses are the
contracts that flow between the stages.
"""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass(frozen=True)
class PinAnchor:
    """A pin's world position + outward direction.

    ``ref`` and ``pin_number`` identify the pin uniquely within a sheet
    so downstream stages can look up the owning ``PartSpec`` (e.g. for
    self-body keepout in elbow scoring). ``pos`` is the world-coord pin
    tip; ``outward`` is the unit vector pointing away from the symbol
    body — same convention as ``sch_writer._pin_outward_unit``.

    Synthetic anchors (the per-pin power-symbol Steiner points the MST
    can route through, see Decision #2) carry ``ref`` like
    ``"#PWR_<seed>"``; downstream stages treat the leading ``#`` as a
    "no body bbox to avoid" marker.
    """
    ref: str
    pin_number: str
    pos: tuple[float, float]
    outward: tuple[float, float] = (1.0, 0.0)


@dataclass(frozen=True)
class TraceEdge:
    """One MST edge — the connection to draw between two pins.

    Output of :func:`solve_mst_pairs`. The edge is undirected for
    routing purposes but ``a`` always sorts before ``b`` (by
    ``(ref, pin_number)``) for stable output.
    """
    a: PinAnchor
    b: PinAnchor
    net_name: str


@dataclass(frozen=True)
class MstSolution:
    """Per-net minimum-spanning-tree edges plus the skipped-net list.

    ``edges_per_net`` contains every net that produced ≥1 edge; nets in
    ``skipped_nets`` are ones that hit a stop-condition (cross-sheet,
    fewer than 2 endpoints, etc.) and continue to use the existing
    label-and-stub emission path.

    ``coincident_only_nets`` (Phase 4d-trace-tighten-1) lists nets where
    every candidate pin pair was within ``DEGENERATE_EPS_MM`` of each
    other — i.e. the net is electrically a single point (USB-C SHIELD
    pads, multi-pad lib_symbols that expose multiple pads at one
    geometric point). No MST edges are produced for those nets AND no
    label is needed: the connection is achieved internally by the
    lib_symbol. The label solver consumes this list to know to skip
    the SINGLE_LABEL fallback for such nets.
    """
    edges_per_net: dict[str, list[TraceEdge]] = field(default_factory=dict)
    skipped_nets: list[str] = field(default_factory=list)
    coincident_only_nets: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class WireSegment:
    """One drawn orthogonal wire segment between two world coords.

    ``is_crossing`` is reserved for 4d-trace-3 (parallel-shift /
    crossing markers). Phase 4d-trace-2 always emits ``False`` since
    crossings haven't been computed yet.
    """
    a: tuple[float, float]
    b: tuple[float, float]
    net_name: str
    is_crossing: bool = False
