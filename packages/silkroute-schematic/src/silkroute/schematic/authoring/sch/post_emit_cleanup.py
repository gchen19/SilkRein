"""The post-emit cleanup pipeline (stage A + stage B).

Moved verbatim out of ``authoring/sch_writer.py`` by SR-604 (lines 1725-1848 of the
pre-split file). Behavior-preserving: no renames, no signature changes, no
logic edits. ``kicad_mcp.authoring.sch_writer`` re-exports every name here.
"""

from __future__ import annotations

from typing import Optional

from silkroute.parts.authoring.pcb.footprint_registry import default_symbol_for

from .annotation_collisions import (
    dedup_annotations_in_lines as _dedup_annotations_in_lines,
)
from .annotation_collisions import (
    split_all_wires_through_pin_tips as _split_all_wires_through_pin_tips,
)
from .body_crossing_repair import (
    _replace_body_crossing_wires_with_labels,
)
from .geometry import (
    pin_world_position as _pin_world_position,
)
from .multi_unit_instances import (
    _instance_pin_numbers,
)
from .net_label_reconcile import (
    _reconcile_net_labels,
)
from .pin_text_obstacles import (
    _pin_text_obstacles,
)


def _post_emit_cleanup_pipeline(
    lines: list[str],
    *,
    sheet_body_bboxes: dict,
    obstacle_bboxes: list,
    placed: dict,
    catalog,
    nets: list,
    project_name: str,
    drc_pinned_uuids: Optional[set[str]] = None,
    global_nets: frozenset[str] = frozenset(),
) -> None:
    """Three-stage post-emit cleanup. Only invoked when
    ``use_trace_solver=True``.

    Stage A — :func:`_replace_body_crossing_wires_with_labels` walks
    every emitted wire, drops anything whose segment crosses a body,
    emits a "repair" plain label at each pin endpoint of the dropped
    wire so KiCad's name-bond preserves connectivity, and (Phase 4e
    sub-slice 8) removes the orphan label at the wire's non-pin end
    so it doesn't render as a floating disconnected label.

    Stage B — :func:`_dedup_annotations_in_lines` is the annotation-
    collision resolver. It rotates / shifts labels (and rewrites the
    matching wire endpoint via the parser) to dodge bodies, other
    labels, and pin-name text. Sees the post-Stage-A obstacle pool so
    repair labels participate.

    Stage C — Re-run Stage A. The resolver's shifts can extend a 5mm
    stub into a 30+ mm wire that NOW crosses a body the initial pass
    didn't see. A second drop catches the residual; the orphan-removal
    logic in Stage A keeps the post-state clean.

    Stages run in order; each sees the cumulative result of prior
    stages. ``lines`` is mutated in place.
    """
    from .geometry import segment_crosses_bbox as _seg_crosses

    # Pre-Stage A — split any trace-solver-emitted wire whose
    # interior passes through a pin tip. KiCad bonds wires to pins
    # only at endpoints, so a wire running ALONG a chip's pin column
    # leaves every interior pin silently disconnected. The resolver
    # only ran this splitter on wires IT rewrote; trace-solver
    # wires were never checked. Visible failure on solar_charger:
    # a single vertical wire at x=304.8 spanned y=106.7..207.0 and
    # passed through U3 (BQ25622) pins 1-8 simultaneously.
    pin_tip_set_for_split: set[tuple[float, float]] = set()
    for _ref, part in placed.items():
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            pin_nums = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            continue
        for pad_num in pin_nums:
            try:
                px, py = _pin_world_position(part, pad_num, catalog)
            except Exception:
                continue
            pin_tip_set_for_split.add((round(px, 4), round(py, 4)))
    _split_all_wires_through_pin_tips(lines, pin_tip_set_for_split)

    # Stage A — drop body-crossing wires, emit repair labels at pins.
    stage_a_result = _replace_body_crossing_wires_with_labels(
        lines, sheet_body_bboxes, _seg_crosses,
        placed=placed, catalog=catalog, nets=nets,
        project_name=project_name, global_nets=global_nets,
    )
    # Repair labels (and their stub wires when the label had to shift
    # off the pin tip to dodge body / same-net peer overlap) must be
    # pinned for the resolver — otherwise it would shift them and
    # rewrite the stub endpoint into a 40+ mm wire that Stage C then
    # drops as body-crossing.
    stage_a_repair_uuids = stage_a_result.get("repair_uuids", set())

    # Stage B — annotation-collision resolver. Pin-name text is the
    # soft-obstacle pool; bodies are hard. Resolver rotates / shifts
    # labels to escape body overlap AND rewrites the wire endpoint
    # via the parser so connectivity follows the label.
    pin_text_obs = _pin_text_obstacles(placed, catalog)
    # Suite C follow-up — pass pin tip positions so the resolver's
    # wire-endpoint rewrite can split any wire that's been extended
    # past an intermediate pin tip. KiCad bonds pin tips to wires
    # only at endpoints; an interior pin sits silently disconnected.
    pin_tip_set: set[tuple[float, float]] = set()
    for _ref, part in placed.items():
        lib_id = part.symbol or default_symbol_for(part.ref, part.footprint)
        try:
            pin_nums = _instance_pin_numbers(catalog, lib_id, part)
        except Exception:
            continue
        for pad_num in pin_nums:
            try:
                px, py = _pin_world_position(part, pad_num, catalog)
            except Exception:
                continue
            pin_tip_set.add((round(px, 4), round(py, 4)))
    combined_pinned = set(drc_pinned_uuids or set()) | stage_a_repair_uuids
    _dedup_annotations_in_lines(
        lines, pin_text_obs, hard_body_bboxes=obstacle_bboxes,
        pin_tip_positions=pin_tip_set,
        pinned_uuids=combined_pinned,
    )

    # Stage C — re-run the drop. Stage B can extend wires across new
    # bodies; catch and repair those too.
    _replace_body_crossing_wires_with_labels(
        lines, sheet_body_bboxes, _seg_crosses,
        placed=placed, catalog=catalog, nets=nets,
        project_name=project_name, global_nets=global_nets,
    )

    # Stage D — reconciliation (issue SR-148). Stages A/C drop body-
    # crossing wires and re-spray repair labels; the drawn-net strategy
    # anchors a label mid-wire. When those wires are dropped the
    # interior / stub-orphaned labels float (attached to nothing) and
    # inflate the label count — the root cause of the solar_charger
    # trace-solver label sign-inversion. Remove the provably-floating
    # ones (netlist-preserving), keeping each net's last label.
    _reconcile_net_labels(
        lines, placed=placed, catalog=catalog, nets=nets,
        drc_pinned_uuids=drc_pinned_uuids,
    )
