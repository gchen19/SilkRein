"""The RunResult value every sch_gd run returns, and the subsystem-block packer that sizes the
sheet it describes.

Split out of :mod:`glue` (SR-604); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from ..sch.boundary_score import BoundaryScore
from ._util import _XY, _BBox
from .diagnostics import Diagnostics
from .ir import Geometry

# Gap (mm) between packed subsystem blocks — exceeds 2× the subsystem-box margin
# so the drawn rectangles (and their title strips) don't touch.
_BLOCK_GAP_MM = 20.0


def _pack_block_offsets(
    bboxes: list[tuple[float, float, float, float]],
    gap: float,
    target_w: float,
) -> list[tuple[float, float]]:
    """Shelf-pack offsets for subsystem blocks (SR-279 row-wrap).

    ``bboxes`` is one ``(x0, x1, y0, y1)`` per block in plan order. Returns a
    ``(dx, dy)`` per block: the legacy left-to-right tiling, except a block
    that would push the running row width past ``target_w`` starts a new row
    below the deepest bottom placed so far. Row-0 blocks keep ``dy == 0`` and
    the same ``dx`` sequence as the legacy single-row loop, so any board whose
    blocks fit one row is byte-identical by construction — wrapping is the
    only new behavior.
    """
    out: list[tuple[float, float]] = []
    run_x = 0.0
    row = 0
    row_top = 0.0        # y-origin of the current row (meaningful for rows > 0)
    max_y1: Optional[float] = None   # deepest SHIFTED bottom across all rows
    for x0, x1, y0, y1 in bboxes:
        w = x1 - x0
        if run_x > 0.0 and run_x + w > target_w:
            row += 1
            row_top = (max_y1 if max_y1 is not None else 0.0) + gap
            run_x = 0.0
        dx = run_x - x0
        dy = 0.0 if row == 0 else row_top - y0
        out.append((dx, dy))
        shifted_y1 = y1 + dy
        max_y1 = shifted_y1 if max_y1 is None else max(max_y1, shifted_y1)
        run_x += w + gap
    return out


@dataclass
class RunResult:
    positions: dict[str, tuple[_XY, float]]
    ref_bboxes: dict[str, _BBox]
    net_render: dict[str, str]
    counts: dict[str, int]
    geometry: Geometry
    whitespace_global: float
    whitespace_netaware: float
    score: Optional[BoundaryScore]
    legibility: object  # LegibilityScore
    diag: Diagnostics = field(default_factory=Diagnostics)
    # Carried for the serializer (sch_gd.serialize): the placed parts + the
    # catalog (lib_symbols / pin geometry) the emitted .kicad_sch needs.
    parts: dict = field(default_factory=dict)        # ref → PartSpec @ final placement
    catalog: object = None                            # SymbolCatalog
    # SR-1102/SR-1411: R25 net intent (driver / consumers / purpose) as HIDDEN
    # symbol properties — ``{carrier_ref: {property_name: value}}`` computed by
    # ``sch.emit.net_intent_properties`` from the CANONICALISED spec against the
    # final ``parts``. The serializer hangs each entry on that ref's symbol
    # instance; nothing drawn changes (a hidden property has no ink), so every
    # scoring frame is lex-invariant. Empty for a spec with no R25 intent.
    net_intent: dict = field(default_factory=dict)
    driven_power_nets: set = field(default_factory=set)  # power nets with a power_out pin
    # Scope E: caps the coupled-mirror pass placed itself (below the mirrored power
    # band, rot 270). connection_aware_orient must NOT re-orient these — flipping one
    # to rot 90 breaks its Reference/Value de-stack (a same-part annotation_over_
    # annotation graze). Empty unless coupled_mirror fired.
    coupled_decaps: frozenset = field(default_factory=frozenset)
    # Phase 3 slice-4 seam: parts placed by a grouped placement pass (the lane
    # arbiter) as one coherent unit; downstream passes leave them. Empty until
    # the arbiter lands (slice 5).
    lane_owned: frozenset = field(default_factory=frozenset)
    # SR-720 report-only: for a build carrying edit-preserved pins, whether the
    # pipeline actually LEFT them where the lock says. Shape:
    # {"pinned": [refs], "moved": [{ref, pinned_at, ended_at, drift_mm, …}],
    #  "honoured": bool}; {} when nothing was pinned. See _pinned_report for why
    # this is one end-of-pipeline check rather than an invariant threaded through
    # the ~118 sites that mutate a part's at_mm.
    pinned_report: dict = field(default_factory=dict)
    # SR-1474 report-only: what the ``wire_net_names`` pass believed about the
    # cluster boxes when it placed/refused each name, so a measurement can hold
    # the hook-time frame against the rectangles the serializer draws. Shape:
    # {"cluster_boxes_hook": {sub: bbox}, "cluster_boxes_after": {sub: bbox},
    #  "placed": [{net, at, rotation, justify, bbox, cluster}], "refused": [net]};
    # {} when the pass did not run. Not serialized ⇒ byte-identical.
    wire_net_name_report: dict = field(default_factory=dict)
    # SR-324 diagnostic-only Layer-2 engagement report: which motif recognizers
    # engaged vs. which refs fell back to the generic Layer-1 router. Shape:
    # {"engaged": [{"template", "anchor_ref", "owns_refs", "owns_nets"}, ...],
    #  "fell_back_to_generic": [refs...],
    #  "recognizers_tried": int, "recognizers_fired": int}.
    # Purely additive metadata — nothing reads it back for placement/routing.
    layer2: dict = field(default_factory=dict)
    # SR-708 report-only: did the bare ``run_on_spec`` auto-select the lever combo,
    # or was it skipped? Skipping is currently SILENT, so a large design gets one
    # unselected deterministic pass and nothing in the result says so — the agent
    # cannot tell "this layout won the sweep" from "this layout was never swept".
    # Shape: {"ran": bool, "reason": str, "parts": int, "max_parts": int|None,
    #         "combo": dict|None}. ``reason`` is one of:
    #   "selected"    — the sweep ran; ``combo`` is the pick ({} = the default pass won)
    #   "size_gate"   — parts > _AUTO_LEVER_MAX_PARTS (a COST bound, not a
    #                   correctness one, so the designs most in need of de-crowding
    #                   are exactly the ones opted out)
    #   "pin_gate"    — SR-2573: connected pins > _AUTO_LEVER_MAX_PINS (the same
    #                   cost bound on its other axis); adds "pins" / "max_pins"
    #   "explicit_levers" — the caller passed levers/mechanism flags, which
    #                   deliberately bypasses selection (mechanism A/B stays
    #                   single-candidate)
    #   "malformed_spec"  — _design_is_small's defensive path
    #   "work_bound"  — SR-3114: the sweep ran until ``work_bound``'s candidate or work
    #                   limit; ``combo`` is the best of what was built
    # Purely additive metadata — nothing reads it back, and it is not serialized,
    # so the emitted .kicad_sch is byte-identical either way.
    lever_selection: dict = field(default_factory=dict)
    # SR-2124: own-member-body runs this build's wire hygiene COUNTED but did not
    # repair (only the ship build, ``_ship_member_body_repair``, repairs). > 0 ⇒
    # ``selection.ship_build`` rebuilds this combo with the repair on. Not serialized.
    # SR-3003: also counts the rake-for-crossing shapes (pin_stub_maze) the same flag draws.
    member_body_repair_pending: int = 0
    # SR-3114 report-only: this build's ``work_bound.Ledger`` (bounded stages, counts,
    # hits). Not serialized.
    work: object = None
