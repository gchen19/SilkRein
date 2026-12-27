"""_run_once stages 1-8, the placement half: layout plan, placement, block packing, pair motifs,
pin geometry, sheet centering, Layer-2 templates and post-template re-placement. Each is
extracted verbatim from _run_once and reads its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import replace
from functools import partial
from typing import Optional

from silkrein.core.authoring.pcb.spec_model import layout_group_of

from ..sch.geometry import pin_outward_unit, pin_world_position
from ..sch.keepout import label_aware_half_extents
from ..sch.placement.decoupler_snap import _looks_like_decoupler
from ..sch.placement.sheet import sheet_geometry_for
from . import pin_seed, pinned_sheet, work_bound
from ._util import _XY, _lib_id, _net_refs, _snap_grid
from .glue_options import _RunOptions
from .glue_result import _BLOCK_GAP_MM, _pack_block_offsets
from .ir import NetGraph, WireSeg
from .layer1_geometry.feeder_corridor import clear_feeder_corridors
from .layer1_geometry.feeder_order import order_feeders_by_pin
from .layer1_geometry.placement import (
    PlaceNode,
    _fanout_indicator_motif,
    _seed_by_block,
    _snap_signal_resistors,
    settle_snapped_nonoverlap,
    solve_layout,
)
from .layer2_templates import TemplateContext, apply_templates
from .layer2_templates.comb import _comb_replace_decaps
from .layer2_templates.coupled_mirror import _apply_coupled_mirror
from .layer2_templates.current_mirror import _apply_current_mirror
from .layer2_templates.decoupler import (
    _decoupler_outward_axes,
    _evict_decaps_from_pin_field,
    _spread_decoupler_caps_around,
    cap_rows,
    clear_rows,
    spread_caps_off_boxes,
)
from .layer3_judgment.grouping import build_layout_plan


def _posed_body_overlap(parts, ref, catalog, *, stub_half_mm: float = 0.75):
    """SR-1853: what a posed part's body lands on — ``"U2 body"`` / ``"U2.5"`` —
    or ``None``. The scorer's truth (``body_world_bbox``, pin tips grown by the
    pin-stub half), not the eviction's extreme-pin-line test, which flags every
    cap on the chip's inward side however far off it sits transversely."""
    from ..sch.geometry import body_world_bbox
    try:
        bx0, by0, bx1, by1 = body_world_bbox(parts[ref], _lib_id(parts[ref]), catalog)
    except Exception:
        return None
    for other in sorted(parts):
        if other == ref:
            continue
        try:
            ox0, oy0, ox1, oy1 = body_world_bbox(parts[other], _lib_id(parts[other]), catalog)
        except Exception:
            continue
        if min(bx1, ox1) > max(bx0, ox0) and min(by1, oy1) > max(by0, oy0):
            return f"{other} body"
        try:
            pads = catalog.pin_numbers(_lib_id(parts[other]))
        except Exception:
            continue
        for pad in pads:
            try:
                tx, ty = pin_world_position(parts[other], str(pad), catalog)
            except Exception:
                continue
            if (bx0 - stub_half_mm < tx < bx1 + stub_half_mm
                    and by0 - stub_half_mm < ty < by1 + stub_half_mm):
                return f"{other}.{pad}"
    return None


def _reconcile_flags(power_symbols, ctx, catalog, diag) -> list:
    """#191: one motif PWR_FLAG per net, and none on a net a part pin drives."""
    from .motif_flag_reconcile import circuit_pin_type, driven_nets, reconcile_motif_flags
    driven = driven_nets(ctx.circuit.nets, circuit_pin_type(ctx.circuit, catalog, _lib_id))
    kept, dropped = reconcile_motif_flags(list(power_symbols), driven)
    for d in dropped if diag is not None else ():
        diag.record(component="motif_flag_reconcile", subject=d["net"], decision="dropped",
                    rule=d["reason"],
                    rationale=(f"a motif PWR_FLAG on {d['net']} was dropped: "
                               + ("an output / power_out pin already drives the net"
                                  if d["reason"] == "driven_net"
                                  else "another motif already flagged the net")))
    return kept


def _hold_posed_caps(parts, cap_refs, _user_posed, _l2_engaged, catalog, diag):
    """``(free_caps, reference_caps)`` — the decap passes' movable set with every
    cap a spec ``draw`` holds taken out of it.

    SR-1853: a ``draw`` pose is the user's explicit placement — frozen against
    every downstream mover. The spread + pin-field eviction moved posed caps up
    to 192 mm (the eviction's extreme-pin-tip test reads a cap posed BESIDE a
    chip as inside its pin field and jumps it past the far edge). Hold them, and
    name each one so the hold is visible.

    SR-1976: a cap a pose only MEASURES FROM (a ``place``'s reference, a chain's
    anchor part) was put there by a recognizer, not by the user, and usually
    stands in the decoupler's own stack. It is held the same, but returned
    separately: the free caps are spread OFF it (it is an obstacle to them), and
    its record is written by ``_record_held_references`` once they have moved."""
    posed = sorted(r for r in cap_refs if r in _user_posed)
    if not posed:
        return cap_refs, frozenset()
    ref_caps = frozenset(posed) - {
        r for e in _l2_engaged if e.get("template") == "user_pose"
        for r in e.get("owns_refs", [])}
    for r in (c for c in posed if c not in ref_caps and diag is not None):
        _hit = _posed_body_overlap(parts, r, catalog)
        if _hit:
            diag.record(component="decoupler_decollide", subject=r,
                        decision="held_on_foreign", rule="user_pose_frozen",
                        rationale=f"{r} was placed by a draw pose ON {_hit}; "
                                  f"held (a pose is never moved), so the "
                                  f"overlap ships as drawn — fix the pose",
                        margins={"posed_body_clear": (0.0, 1.0)})
        else:
            diag.record(component="decoupler_decollide", subject=r,
                        decision="held", rule="user_pose_frozen",
                        rationale=f"{r} was placed by a draw pose; the decap "
                                  f"spread/eviction leaves it where the pose put it")
    return [r for r in cap_refs if r not in _user_posed], ref_caps


def _case_pad_oscillator(parts, _l2_engaged, catalog) -> frozenset:
    """The drawn oscillators the decap spread must keep off (SR-3000): those whose
    crystal has a grounded case pad.

    The pin-aware snap puts each decap in front of its own supply pin, and on an
    MCU whose supply pin is a row or two from OSC_IN that is on top of the
    crystal. A two-pin crystal's sheets keep the spread they were tuned on: on
    crystal_load_caps the refine clears that overlap by walking the load cap out
    (SR-395), and holding the group there trades one LETHAL layout for another."""
    held: set = set()
    for e in _l2_engaged:
        refs = e.get("owns_refs", []) if e.get("template") == "oscillator" else []
        if any(len(catalog.pin_numbers(parts[r].symbol)) > 2
               for r in refs if r in parts and parts[r].symbol):
            held.update(r for r in refs if r in parts)
    return frozenset(held)


def _spread_and_evict(parts, cap_refs, halves, _ref_caps, osc_held, osc_boxes, circuit, catalog,
                      align, diag) -> set:
    """The decap de-collision: the spread (the SR-3000 row spread on a sheet with a drawn group),
    then the eviction from the pin fields. Returns the row caps held from here on."""
    cap_outward = _decoupler_outward_axes(parts, cap_refs, circuit, catalog)
    spread = _spread_decoupler_caps_around
    rows: list = []
    if osc_held:     # SR-3000: and the bank above the chip stays a row from here on
        rows, solids, spread = _row_spread(parts, cap_refs, halves, osc_held, osc_boxes,
                                           catalog)
    n_moved = spread(
        parts, cap_refs, halves, _ref_caps | osc_held, outward=cap_outward,
        align_constraints=tuple(align), diag=diag)
    held = clear_rows(parts, rows, solids) if rows else set()
    if diag is not None and n_moved:
        diag.record(component="decoupler_decollide", subject="(sheet)",
                    decision="spread", rule="annotation_nonoverlap",
                    rationale=f"{n_moved} cap(s) spread so annotation bboxes clear")
    # Enforce the binary body_over_foreign_pin invariant: evict any decap whose
    # body intruded into its consumer chip's pin field (out, never onto pins).
    n_evict = _evict_decaps_from_pin_field(parts, cap_outward, catalog,
                                           align_constraints=tuple(align),
                                           diag=diag)
    if diag is not None and n_evict:
        diag.record(component="decoupler_decollide", subject="(sheet)",
                    decision="evicted", rule="pin_field_keepout",
                    rationale=f"{n_evict} cap(s) pushed clear of a chip pin column")
    return held


def _drop_stranded_stubs(before, parts, _l2_engaged, template_wires, catalog) -> None:
    """SR-3000: drop each motif wire left ending on the old pin of a cap the spread moved.

    The motif's wires are emitted before the spread and end on the pins where it put the
    cap; moved, the cap leaves them behind (mcp25625's t_filter C6, stepped off a reserved
    box, shipped a dangling 2.54 mm SPLIT stub, ERC ``unconnected_wire_endpoint``). Only a
    run that ENDS there is dropped — a point two of the motif's runs meet at still joins
    them — and the moved pin is wired again with the floating pins, like any other.
    Holding the cap instead was measured and refused: daq_node's rc_lowpass caps are
    drawn stacked and need the spread (held, two of them fused ADC4 and GND)."""
    if not isinstance(template_wires, list) or not template_wires:
        return
    from collections import Counter

    from ..sch.geometry import pin_world_position

    def key(p):
        return (round(p[0], 2), round(p[1], 2))

    def pins(part):
        try:
            return {key(pin_world_position(part, str(pad), catalog))
                    for pad in catalog.pin_numbers(part.symbol)}
        except Exception:           # no resolvable symbol: nothing of it is drawn
            return set()
    owned = {r for e in _l2_engaged if e.get("template") != "decoupler"
             for r in e.get("owns_refs", ())}
    left = set()
    for ref, old in before.items():
        if ref in owned and parts[ref].at_mm != old.at_mm:
            left |= pins(old) - pins(parts[ref])
    if not left:
        return
    now = set().union(*(pins(p) for p in parts.values()))
    degree = Counter(key(e) for w in template_wires for e in (w.a, w.b))
    template_wires[:] = [w for w in template_wires
                         if not any(key(e) in left and degree[key(e)] == 1 and key(e) not in now
                                    for e in (w.a, w.b))]


def _reserved_to_chip(parts, _l2_engaged, halves, catalog) -> list:
    """The reserved boxes, each run on to the middle of the chip it stands beside (SR-3000):
    a part stepping off one may not step in between the group and the pins. Where that
    would take in a part standing over or under the chip (a supply cap), as it is."""
    from ..sch.geometry import body_world_bbox
    out = []
    for e in _l2_engaged:
        chip = parts.get(e.get("anchor_ref"))
        for x0, y0, x1, y1 in e.get("reserved", ()):
            box = (x0, y0, x1, y1)
            if chip is not None and chip.symbol:
                body, cx = body_world_bbox(chip, chip.symbol, catalog), chip.at_mm[0]
                wide = (min(x0, cx), y0, max(x1, cx), y1)

                def meets(r, b):
                    (x, y), (hx, hy) = parts[r].at_mm, halves.get(r, (2.5, 2.5))
                    return (x - hx < b[2] and b[0] < x + hx and y - hy < b[3] and b[1] < y + hy)
                if not any(meets(r, wide) and not meets(r, box)
                           and not body[1] < p.at_mm[1] < body[3] for r, p in parts.items()):
                    box = wide
            out.append(box)
    return out


def _row_spread(parts, cap_refs, halves, osc_held, osc_boxes, catalog) -> tuple:
    """``(rows, other parts' boxes, spread function)`` of a sheet with a drawn group (SR-3000)."""
    solids = _solid_boxes(parts, set(cap_refs) | osc_held, catalog)
    return (cap_rows(parts, cap_refs, halves), solids,
            partial(spread_caps_off_boxes, boxes=osc_boxes, solids=solids))


def _clear_reserved(parts, boxes, _l2_engaged, cap_refs, owned, catalog, diag) -> None:
    """SR-3000: a free R / L that stands in a drawn group's reserved box steps off it."""
    from .layer2_templates.reserved import step_off_reserved
    drawn = {r for e in _l2_engaged for k in ("owns_refs", "holds_refs") for r in e.get(k, ())}
    free = [r for r, p in parts.items()
            if r not in drawn and r not in owned and r not in cap_refs and p.symbol
            and len(catalog.pin_numbers(p.symbol)) <= 2]
    moved = step_off_reserved(parts, boxes, free, cap_refs, catalog)
    if moved and diag is not None:
        diag.record(component="reserved_room", subject="(sheet)", decision="stepped_off",
                    rule="reserved", rationale=f"{moved} stood in a reserved box")


def _solid_boxes(parts, skip, catalog) -> list:
    """Bodies of the parts not in ``skip``, with the room their side pins take (SR-3000)."""
    from ..sch.geometry import body_world_bbox
    out = []
    for ref in sorted(set(parts) - set(skip)):
        try:
            x0, y0, x1, y1 = body_world_bbox(parts[ref], parts[ref].symbol, catalog)
        except Exception:           # a part with no resolvable symbol covers nothing
            continue
        out.append((x0 - 2.54, y0, x1 + 2.54, y1))
    return out


def _record_held_references(parts, ref_caps, catalog, diag) -> None:
    """SR-1976: one ``decoupler_decollide`` record per cap held because a ``draw``
    entry is measured from it — ``held``, or ``held_on_foreign`` (an anomaly)
    when it still stands on another part after the free caps were moved off it."""
    for r in sorted(ref_caps) if diag is not None else ():
        _hit = _posed_body_overlap(parts, r, catalog)
        diag.record(
            component="decoupler_decollide", subject=r,
            decision="held_on_foreign" if _hit else "held",
            rule="user_pose_reference",
            rationale=(f"{r} is what a draw entry is measured from (a place's "
                       f"reference or a chain's anchor); held where it stood when "
                       f"that entry resolved, so the entry's offset and wires "
                       f"stay true"
                       + (f" — it stands ON {_hit}, which the decap "
                          f"spread/eviction would have cleared by moving {r}; "
                          f"give {r} a place of its own" if _hit else "")),
            **({"margins": {"posed_body_clear": (0.0, 1.0)}} if _hit else {}))


def _stage_post_template_placement(
    opts: _RunOptions,
    *,
    _l2_tried,
    parts,
    circuit,
    catalog,
    halves,
    diag,
    _l2_fired,
    _l2_engaged,
    connector_ic_owned,
    bypass_owned,
    coupled_decaps,
    mcr_owned,
    align,
    _snapped_rs,
    handled_parts,
    nodes,
    _user_posed=frozenset(),
    template_wires=(),
    _places=(),
) -> tuple:
    """Post-template re-placement, each pass seeing the final template layout: stat_fanout (Scope
    B: an indicator branch fanned down beside its driving pin), the lane arbiter (slice 5, one
    late actor owning its bands), decoupler-cap de-collision against the annotation-aware
    extents (oscillator load caps excluded), and comb_planner (re-placing a single-column decap
    bank). Returns the owner sets and caption hints downstream passes must honour.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    stat_fanout = opts.stat_fanout
    lane_arbiter = opts.lane_arbiter
    # stat_fanout (opt-in, Scope B): re-place a status-INDICATOR branch (series R +
    # LED off an IC status pin) flush beside its driving pin, fanning R → LED down
    # the pin column past whatever the bypass-rail template already placed on that
    # edge. Runs AFTER templates so it sees the FINAL right-edge layout (the bypass
    # caps + pull-ups) and drops the chain clear of them. The branch is OWNED here
    # so the downstream de-collision / power pass leaves its placement (its caps
    # aren't decouplers; its supply glyph is emitted at the chain top).
    fanned_indicator: set = set()
    fanned_indicator_hints: dict = {}
    if stat_fanout:
        _l2_tried += 1
        fanned_indicator = _fanout_indicator_motif(
            parts, circuit, catalog, halves, held=pinned_sheet.held(parts),   # #965
            hints_out=fanned_indicator_hints, diag=diag)
        if fanned_indicator:
            _l2_fired += 1
            _l2_engaged.append({
                "template": "stat_fanout",
                "anchor_ref": None,
                "owns_refs": sorted(fanned_indicator),
                "owns_nets": [],
            })

    # lane_owned (Phase 3 slice-4 seam → slice-5 producer): the part-set the
    # lane arbiter places as one coherent unit — the fourth owner-set alongside
    # coupled_decaps / bypass_owned / comb_caps. Downstream de-collision +
    # legibility refine must not disturb it. Populated below (after the
    # oscillator-cap detection, whose caps the arbiter's cap banks exclude);
    # empty whenever the lever is off or the strict trigger doesn't fire.
    lane_owned: set[str] = set(connector_ic_owned)   # connector_ic_compact places
    # its cluster deterministically; join lane_owned so de-collision + legibility
    # refine leave it intact (same contract as the lane arbiter's owned set).

    # De-collide decoupler caps the snap stacked tighter than their annotation
    # envelopes (the dual_ldo/bq25622 HARD gap). Annotation-aware ``halves`` are
    # the same per-ref extents the placement stage spaced by, so this spreads
    # caps just enough that their Reference/Value text + GND symbols clear.
    # Oscillator LOAD caps are placed in a tight, intentional motif by the
    # oscillator template (parallel to the crystal legs) — exclude them so the
    # de-collision doesn't break that motif.
    osc_caps: set[str] = set()
    try:
        from ..sch.oscillator_template import detect_oscillator_motifs
        for m in detect_oscillator_motifs(circuit, catalog):
            osc_caps |= {m.cap_in_ref, m.cap_out_ref}
    except Exception:
        pass
    # lane arbiter (slice 5): single late actor — AFTER stat_fanout/templates
    # (it re-places anything they put on the multi-group IC's edge) and BEFORE
    # the decap de-collision + routing (the owned set excludes its parts from
    # every downstream re-placement; the router wires the bands).
    lane_hints: dict = {}
    if lane_arbiter:
        from .layer2_templates.lane_arbiter import arbitrate_lanes
        _l2_tried += 1
        lane_owned |= arbitrate_lanes(
            parts, circuit, catalog, halves,
            exclude=frozenset(osc_caps) | frozenset(bypass_owned)
                    | frozenset(coupled_decaps) | frozenset(mcr_owned),
            held=pinned_sheet.held(parts),            # #965: a pinned part stays
            hints_out=lane_hints, diag=diag)
        if lane_owned:
            _l2_fired += 1
            _l2_engaged.append({
                "template": "lane_arbiter",
                "anchor_ref": None,
                "owns_refs": sorted(lane_owned),
                "owns_nets": [],
            })

    # SR-3000: and so does a four-pad oscillator, whose captions are planned with it.
    osc_held = _case_pad_oscillator(parts, _l2_engaged, catalog)
    osc_boxes = _reserved_to_chip(parts, _l2_engaged, halves, catalog)
    lane_owned |= osc_held
    # #557: and an op-amp network, bypass capacitors at its supply pins included.
    lane_owned |= {r for e in _l2_engaged if e.get("template") == "opamp_network"
                   for r in e.get("owns_refs", ())}
    # #131: a ferrite_bead_pi cap hangs straight off a bead pin on the motif's own leg.
    # The eviction moved the SR-319 fixture's C2 23 mm off it, stranding the leg and
    # splitting +3V3 (U1.VOUT + C2 | FB1).
    pi_caps = {r for e in _l2_engaged if e.get("template") == "ferrite_bead_pi"
               for r in e.get("owns_refs", ())}
    cap_refs = [
        r for r, p in parts.items()
        if r not in osc_caps and r not in bypass_owned   # BypassCapRail owns its caps
        and r not in coupled_decaps                      # Scope E placed these cleanly
        and r not in lane_owned                          # lane arbiter owns these (slice 5)
        and r not in mcr_owned                           # channel blocks own these (SR-402)
        and r not in pi_caps                             # the π hangs them off its bead (#131)
        and (getattr(p, "role", None) == "decoupling"
             or (getattr(p, "role", None) is None and _looks_like_decoupler(r, circuit.nets)))
    ]
    # SR-3138: a cap fb_divider seated in its lane is wired to its pin; hold it.
    from .layer2_templates.fb_lane import hold_seated_caps
    cap_refs = hold_seated_caps(cap_refs, _l2_engaged, lane_owned)
    # SR-1853 / SR-1976: caps a spec ``draw`` pose placed, or is measured from, are
    # held against the spread + eviction below. No golden carries ``draw`` ⇒
    # nothing held ⇒ byte-identical.
    cap_refs, _ref_caps = _hold_posed_caps(parts, cap_refs, _user_posed, _l2_engaged,
                                           catalog, diag)
    if osc_boxes:
        _clear_reserved(parts, osc_boxes, _l2_engaged, cap_refs,
                        lane_owned | mcr_owned | bypass_owned | coupled_decaps
                        | frozenset(_user_posed), catalog, diag)
    if len(cap_refs) > 1 or (cap_refs and (_ref_caps or osc_held)):
        before = {r: parts[r] for r in cap_refs}
        lane_owned |= _spread_and_evict(parts, cap_refs, halves, _ref_caps, osc_held, osc_boxes,
                                        circuit, catalog, align, diag)
        if osc_held:     # SR-3000: a motif's wire to a cap the spread moved is not left behind
            _drop_stranded_stubs(before, parts, _l2_engaged, template_wires, catalog)
    _record_held_references(parts, _ref_caps, catalog, diag)

    comb_caps, comb_plan, _l2_tried, _l2_fired = _stage_comb_orient_settle(
        opts,
        _l2_tried=_l2_tried,
        parts=parts,
        circuit=circuit,
        catalog=catalog,
        cap_refs=cap_refs,
        diag=diag,
        _l2_fired=_l2_fired,
        _l2_engaged=_l2_engaged,
        _snapped_rs=_snapped_rs,
        handled_parts=handled_parts,
        osc_caps=osc_caps,
        bypass_owned=bypass_owned,
        coupled_decaps=coupled_decaps,
        lane_owned=lane_owned,
        mcr_owned=mcr_owned,
        fanned_indicator=fanned_indicator,
        nodes=nodes,
        _user_posed=_user_posed,
    )

    # SR-2849: a small free part standing on a feeder's one-corner way to its host
    # steps off it, now that every placement pass has run. A ``place``d or
    # ``draw``n sheet is left as it is, like ``order_feeders_by_pin``.
    if not _places and not _user_posed:
        _decoupler_caps = {
            r for e in _l2_engaged if e.get("template") == "decoupler"
            for r in e.get("owns_refs", [])}
        _held = ({r for r, n in nodes.items() if n.fixed}
                 | {r for c in align for r in c.refs})
        clear_feeder_corridors(
            parts, circuit, catalog, halves, diag=diag,
            locked=frozenset(connector_ic_owned) | _held,
            frozen=frozenset(
                (set(handled_parts) - _decoupler_caps) | osc_caps | set(bypass_owned)
                | set(coupled_decaps) | lane_owned | set(mcr_owned) | comb_caps
                | set(fanned_indicator) | _held),
            wires=[(w.a, w.b) for w in template_wires])

    return (
        fanned_indicator_hints,
        _l2_tried,
        _l2_fired,
        lane_owned,
        lane_hints,
        comb_caps,
        comb_plan,
    )


def _shift_rail_up_cap(parts, ref, cap_refs, catalog, circuit, diag, *,
                       hop: bool) -> None:
    """SR-2352: a decap the orient gate stood rail-up above its consumer's
    top-edge pin moves one step beside the pin's column
    (``orient.rail_up_side_shift``), so its supply wire is an L, not a loop."""
    if ref not in cap_refs:
        return
    from .layer1_geometry.orient import rail_up_side_shift
    at = rail_up_side_shift(ref, parts, catalog, circuit, hop=hop)
    if at is None:
        return
    parts[ref] = replace(parts[ref], at_mm=(_snap_grid(at[0]), _snap_grid(at[1])))
    if diag is not None:
        diag.record(component="orient", subject=ref, decision="shifted",
                    rule="rail_up_side_shift",
                    rationale=f"{ref} → {parts[ref].at_mm} beside its consumer pin")


def _stage_comb_orient_settle(
    opts: _RunOptions,
    *,
    _l2_tried,
    parts,
    circuit,
    catalog,
    cap_refs,
    diag,
    _l2_fired,
    _l2_engaged,
    _snapped_rs,
    handled_parts,
    osc_caps,
    bypass_owned,
    coupled_decaps,
    lane_owned,
    mcr_owned,
    fanned_indicator,
    nodes,
    _user_posed=frozenset(),
) -> tuple:
    """The last placement passes before pin geometry is taken: comb_planner (re-place a
    single-column decap bank into pin-adjacent lanes), the connection-aware-orient gate's pinned
    rotations, and the SR-951 true-body-overlap repair around the pin-anchored signal resistors.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    comb_planner = opts.comb_planner
    _orient_overrides = opts._orient_overrides
    # comb_planner (opt-in): RE-PLACE a single-column decap-bank IC's bank decaps
    # into pin-adjacent spread lanes (gold's mcu layout) so the lane_pairing rail
    # path below draws clean 2-rail comb teeth in their own corridors. Runs BEFORE
    # ref_bboxes / pin_tips / routing so all downstream geometry uses the new
    # positions. No-op (byte-identical) on non-single-column ICs.
    comb_caps: set = set()
    comb_plan: list = []
    if comb_planner:
        _l2_tried += 1
        comb_caps, comb_plan = _comb_replace_decaps(
            parts, circuit, catalog, set(cap_refs), diag=diag)
        if comb_caps:
            _l2_fired += 1
            _l2_engaged.append({
                "template": "comb",
                "anchor_ref": None,
                "owns_refs": sorted(comb_caps),
                "owns_nets": [],
            })
        if diag is not None and comb_caps:
            diag.record(component="comb", subject="(sheet)", decision="laned",
                        rule="comb_planner",
                        rationale=f"{len(comb_caps)} decap(s) re-placed into comb lanes")

    # connection_aware_orient: apply the gate-pinned per-part rotations BEFORE
    # routing (so the router sees pins facing their partners). The chooser/gate
    # decided _orient_overrides; here we only re-orient the named parts.
    if _orient_overrides:
        from .layer2_templates.fb_lane import posed_refs as _fb_posed
        _wired = set(bypass_owned) | _fb_posed(_l2_engaged)   # SR-3138: lane seats too
        for ref, rot in _orient_overrides.items():
            # SR-2142: BypassCapRail drew its own wires to its caps' pins at their
            # posed rotation; turning one strands that wire (bq25622_charger's C2
            # shipped an unconnected_wire_endpoint under this lever).
            if ref in parts and ref not in _wired | pin_seed.rotation_pinned(parts):
                parts[ref] = replace(parts[ref], rotation_deg=float(rot))
                if diag is not None:
                    diag.record(component="orient", subject=ref, decision="reoriented",
                                rule="connection_aware_orient",
                                rationale=f"{ref} → rot {rot} (supply pad faces consumer pin)")
                _shift_rail_up_cap(parts, ref, cap_refs, catalog, circuit, diag,
                                   hop=opts.decap_power_hop)

    # SR-951: passes ABOVE can place a body ON a pin_anchor'ed resistor — the
    # decoupler template put i2c_bidir_ports' Cdec on R2's anchor row, and the
    # bodies shipped fused (a 1.16 mm² body_overlap HARD the solver's own
    # settle could never see: the snap AND the template both run after it).
    # Repair TRUE body overlaps against the snapped anchors now that every
    # placement pass has run. Every deliberately-posed owner set is frozen —
    # only generically-placed bodies (plain decoupler-template caps,
    # solver-placed parts) may yield, mirroring the decap-spread convention.
    if _snapped_rs:
        _decoupler_caps = {
            r for e in _l2_engaged if e.get("template") == "decoupler"
            for r in e.get("owns_refs", [])}
        _frozen_951 = frozenset(
            (handled_parts - _decoupler_caps)
            | osc_caps | bypass_owned | coupled_decaps
            | lane_owned | mcr_owned | comb_caps | fanned_indicator
            | _user_posed)   # SR-1853: a draw pose outranks this repair too
        settle_snapped_nonoverlap(parts, nodes, _snapped_rs, catalog,
                                  frozen=_frozen_951, diag=diag)
    return comb_caps, comb_plan, _l2_tried, _l2_fired


def _stage_layer2_templates(
    opts: _RunOptions,
    *,
    circuit,
    catalog,
    parts,
    pin_xy,
    coupled_decaps,
    connector_ic_owned,
    mcr_owned,
    align,
    diag,
    spec,
    _user_placed,
    _l2_engaged,
    _l2_tried,
    _l2_fired,
    _diag_mark,
) -> tuple:
    """Step 5: Layer-2 template motifs, run after placement is final: build the TemplateContext and
    apply every enabled recognizer / pose (decoupler, bypass rail and banks, bootstrap cap, FB
    divider, compensation network, 555, quad-IC carrier, comb, spec draw poses, ...), collecting
    the wires, glyphs, labels, caption hints and ownership sets they claim. A SR-1556 place the
    SR-1205 gate declined comes back as _l2_rerun_spec for the driver to re-run.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    use_templates = opts.use_templates
    align_decaps = opts.align_decaps
    use_bypass_rail = opts.use_bypass_rail
    bypass_rail_all_edges = opts.bypass_rail_all_edges
    bypass_bank_multi_pin = opts.bypass_bank_multi_pin
    bootstrap_cap = opts.bootstrap_cap
    fb_divider = opts.fb_divider
    compensation_network = opts.compensation_network
    multi_channel_repeat = opts.multi_channel_repeat
    timer_555 = opts.timer_555
    quad_ic_carrier = opts.quad_ic_carrier
    # --- Step 5: Layer-2 template motifs (run AFTER placement is finalized) ---
    # The generic placer/router can't reconstruct motif geometry (esp. the
    # oscillator). Motifs re-place their parts in canonical arrangement relative
    # to the now-final chip and draw their own nets (coincident with the chip's
    # snapped OSC pins). Those nets are skipped by classify/route.
    template_wires: list[WireSeg] = []
    template_power_symbols: list = []
    template_labels: list = []
    template_label_nets: frozenset = frozenset()   # SR-1207: draw 'label' endings
    template_annotation_hints: dict = {}   # SR-586 — motif-co-planned captions
    handled_nets: set[str] = set()
    handled_parts: set[str] = set()
    bypass_owned: set[str] = set()   # caps owned by the BypassCapRail motif (opt-in)
    _user_posed: frozenset = frozenset()   # SR-1204: refs placed by a spec draw pose
    _l2_rerun_spec = None   # SR-1669: set by a SR-1556 declined ``place`` (see below)
    if use_templates:
        ctx = TemplateContext(
            circuit=circuit, catalog=catalog, part_at=parts,
            pin_world=pin_xy, symbol_of=lambda r: parts[r].symbol if r in parts else None,
            align_decap_pins=align_decaps,
            fan_out_decaps=opts._decap_fan_out,
            use_bypass_rail=use_bypass_rail,
            bypass_rail_all_edges=bypass_rail_all_edges,
            bypass_bank_multi_pin=bypass_bank_multi_pin,
            use_bootstrap_cap=bootstrap_cap,
            use_fb_divider=fb_divider,
            use_compensation_network=compensation_network,
            use_multi_channel_repeat=multi_channel_repeat,
            use_timer_555=timer_555,
            use_quad_ic_carrier=quad_ic_carrier,
            exclude_decaps=frozenset(coupled_decaps)     # Scope E owns these
                    | frozenset(connector_ic_owned)      # connector_ic_compact owns these
                    | frozenset(mcr_owned)               # channel blocks own these (SR-402)
                    | frozenset(pin_seed.position_pins(parts)),   # #405: a pinned cap stays
            # SR-864: the plan's alignment groups, so the decoupler snap keeps a
            # solver-projected rail row instead of scattering it pin-locally.
            # Empty unless ``align_rail_banks`` is on ⇒ byte-identical.
            align_constraints=tuple(align),
            diag=diag,
            # SR-693: spec-level ``draw`` poses; absent ⇒ () ⇒ byte-identical.
            user_poses=tuple(spec.get("draw") or ()) if isinstance(spec, dict) else (),
            # SR-1556: ``draw[i]`` → the ref a ``place`` entry already posed.
            user_placed=_user_placed,
        )
        from .layer2_templates.bypass_rail import bypass_rail_caps
        bypass_owned |= bypass_rail_caps(ctx)   # empty unless use_bypass_rail
        app = apply_templates(ctx, diag=diag)
        for ref, (xy, rot) in app.position_overrides.items():
            if ref in parts:
                parts[ref] = replace(parts[ref], at_mm=xy, rotation_deg=rot)
        # Motif vertical-mirror (op-amp gate) — already applied to ctx.part_at
        # incrementally inside apply_templates; mirror this to ``parts`` for the
        # serializer/geometry. Empty for every existing motif ⇒ byte-identical.
        for ref, mir in app.placed_mirror.items():
            if ref in parts:
                parts[ref] = replace(parts[ref], mirror=mir)
        template_wires = list(app.wires)
        template_power_symbols = _reconcile_flags(app.power_symbols, ctx, catalog, diag)
        template_labels = list(app.labels)
        template_label_nets = frozenset(app.label_nets)
        template_annotation_hints = dict(app.annotation_hints)
        handled_nets = set(app.handled_nets)
        handled_parts = set(app.handled_parts)
        _l2_engaged.extend(app.engaged)
        # SR-1204: refs a spec ``draw`` pose placed. A pose is the user's explicit
        # intent, so the caption-driven legibility_refine descent (spread_x /
        # clearance_x / drop_y nudges — measured moving posed decaps 1.27-3.81 mm)
        # must not move them; the declash gate already freezes handled parts.
        # SR-1976: and the refs a pose is MEASURED FROM (``holds_refs`` — a
        # ``place``'s reference, a chain's anchor part). legibility_refine moved
        # a decoupler-posed cap up to 19 mm after a ``place`` had followed it,
        # and the decap eviction walked a chain's anchor cap off the chain's wire.
        _user_posed = frozenset(r for e in app.engaged
                                if e.get("template") == "user_pose"
                                for k in ("owns_refs", "holds_refs")
                                for r in e.get(k, [])) | frozenset(
                                    pin_seed.position_pins(parts))   # #405: pins are posed
        _l2_tried += app.recognizers_tried
        _l2_fired += app.recognizers_fired

        # SR-1556: a ``place`` the SR-1205 gate declined (a recognizer re-placed
        # the part and the entry did not override) was nonetheless APPLIED
        # before the solve — its neighbours were placed around it. A decline
        # must emit nothing, so re-run with that entry stubbed out: the parser
        # records the same decline and the emit is the no-``place`` emit.
        # Only reachable with a gated ``place`` entry ⇒ byte-identical.
        _gated = {int(r.subject[5:-1]): r.rationale
                  for r in diag.records[_diag_mark:]
                  if r.component == "user_pose" and r.decision == "declined"
                  and r.subject.startswith("draw[")
                  and int(r.subject[5:-1]) in _user_placed}
        if _gated:
            _draw2 = list(spec["draw"])
            if not work_bound.rerun_allowed("place_reruns"):     # SR-3114: the last re-run
                _gated = {**dict.fromkeys(_user_placed, work_bound.PLACE_BOUND), **_gated}
            for _gi, _why in _gated.items():
                _draw2[_gi] = {**_draw2[_gi], "_declined": _why}
            _l2_rerun_spec = {**spec, "draw": _draw2}
    return (
        template_wires,
        template_power_symbols,
        template_labels,
        template_label_nets,
        template_annotation_hints,
        handled_nets,
        handled_parts,
        bypass_owned,
        _user_posed,
        _l2_rerun_spec,
        _l2_tried,
        _l2_fired,
    )


def _stage_center_on_sheet(
    opts: _RunOptions,
    *,
    parts,
    halves,
    _places,
    _user_place,
    catalog,
    circuit,
    nodes,
    connector_ic_owned,
    mcr_owned,
    merged_coupled,
    coupled_decaps,
    cm_moved,
    diag,
):
    """Sheet-centering and grid-snap of the generic placement (the design's bbox centred on the
    usable page, every part snapped to the 1.27 mm connection grid), then the SR-1556 re-assert of
    the spec's place poses with the SR-951 overlap repair. Returns the placed index -> ref map.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- Sheet-centering + grid-snap of the GENERIC placement ----------------
    # Recenter onto the usable page (the band-seeder origins near (0,0), which
    # clipped layouts off-page), then snap to the 1.27 mm connection grid so pins
    # land on-grid (ERC endpoint_off_grid). Done BEFORE templates so the template
    # computes its wiring against the chip's FINAL pin positions — otherwise a
    # later recenter/snap would move the chip and disconnect the template wires.
    (ox, oy), (sw, sh) = sheet_geometry_for(len(parts))
    xs: list[float] = []
    ys: list[float] = []
    for ref, p in parts.items():
        hw, hh = halves.get(ref, (5.0, 5.0))
        x, y = p.at_mm
        xs += [x - hw, x + hw]
        ys += [y - hh, y + hh]
    if xs and ys:
        cx = (min(xs) + max(xs)) / 2.0
        cy = (min(ys) + max(ys)) / 2.0
        dx = (ox + sw / 2.0) - cx
        dy = (oy + sh / 2.0) - cy
        for ref, p in list(parts.items()):
            x, y = p.at_mm
            parts[ref] = replace(p, at_mm=(_snap_grid(x + dx), _snap_grid(y + dy)))

    # SR-1556: the ``place`` poses, exact and on the grid, from each reference's
    # FINAL position (block packing and the per-part snap are not rigid-aware),
    # then the SR-951 repair for any true body overlap left — the placed part is
    # authoritative, the other body yields; deliberately posed owner sets never
    # do. Runs before Layer-2 so recognizers and chain poses see the placed frame.
    _user_placed: dict[int, str] = {}
    pin_seed.restore_rotations(parts, exclude={it.ref for it in _places})    # #965
    _pinned = pin_seed.reassert(parts, exclude={it.ref for it in _places})   # #405
    if _pinned:
        settle_snapped_nonoverlap(parts, nodes, _pinned, catalog, frozen=frozenset(_pinned),
                                  diag=diag)
    if _places:
        _place_poses = _user_place.reassert(parts, _places, catalog, circuit)
        settle_snapped_nonoverlap(
            parts, nodes, set(_place_poses), catalog,
            frozen=frozenset(connector_ic_owned | mcr_owned | merged_coupled
                             | coupled_decaps | cm_moved),
            diag=diag)
        _user_placed = {it.index: it.ref for it in _places}
    return _user_placed


def _stage_pin_geometry(
    opts: _RunOptions,
    *,
    parts,
    catalog,
) -> tuple:
    """Pin world coordinates at the current placement: the pin_xy / pin_outward closures every
    later stage reads pins through, bound over the placed parts and the catalog.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- pin world-coords at the current placement ---------------------------
    def pin_xy(ref: str, pad: str) -> Optional[_XY]:
        part = parts.get(ref)
        if part is None:
            return None
        try:
            return pin_world_position(part, pad, catalog)
        except Exception:
            return None

    def pin_outward(ref: str, pad: str) -> _XY:
        """Axis-quantized unit vector pointing away from the pin's body."""
        part = parts.get(ref)
        try:
            ox, oy = pin_outward_unit(part, pad, catalog)
        except Exception:
            return (0.0, 1.0)
        if abs(ox) >= abs(oy):
            return (1.0 if ox >= 0 else -1.0, 0.0)
        return (0.0, 1.0 if oy >= 0 else -1.0)
    return pin_xy, pin_outward


def _stage_pair_motifs(
    opts: _RunOptions,
    *,
    parts,
    circuit,
    catalog,
    diag,
    halves,
    power_glyph_refine,
) -> tuple:
    """Placement-mutating pair motifs, run after block packing and before centering, templates and
    routing: open the SR-324 Layer-2 engagement report, then the opt-in coupled_mirror (Scope E),
    current_mirror and multi_channel_repeat (SR-402) passes, each recomputing the moved parts'
    half-extents.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    coupled_mirror = opts.coupled_mirror
    current_mirror = opts.current_mirror
    multi_channel_repeat = opts.multi_channel_repeat
    # SR-324 Layer-2 engagement report (diagnostic-only; surfaced as RunResult.layer2).
    # Every motif-recognizer pass below records itself: tried when it ran, fired +
    # an ``engaged`` entry when it claimed parts/nets. Nothing reads these back —
    # placement/routing behavior is unchanged.
    _l2_engaged: list[dict] = []
    _l2_tried = 0
    _l2_fired = 0

    # coupled_mirror (Scope E, opt-in): face a detected coupled IC pair — mirror the
    # upstream IC, drop the R column in the gap, slide its cluster adjacent. Runs
    # AFTER block-pack (so it overrides the cluster separation) and BEFORE centering /
    # templates / routing (so the short bus is what the router + classifier see → the
    # bus wires directly, no exposed labels). half[] is recomputed for the moved parts
    # against their NEW placement (mirror flips the pin SIDE — recompute, never trust
    # stale per-side extents, or the centering bbox would be wrong).
    merged_coupled: set = set()
    coupled_decaps: set = set()
    if coupled_mirror:
        _l2_tried += 1
        merged_coupled, coupled_decaps, coupled_dn_decaps = _apply_coupled_mirror(
            parts, circuit, catalog, diag=diag)
        if merged_coupled or coupled_decaps:
            _l2_fired += 1
            _l2_engaged.append({
                "template": "coupled_mirror",
                "anchor_ref": None,
                "owns_refs": sorted(set(merged_coupled) | set(coupled_decaps)),
                "owns_nets": [],
            })
        if merged_coupled:
            for ref in list(parts):
                try:
                    halves[ref] = label_aware_half_extents(
                        parts[ref], _lib_id(parts[ref]), catalog)
                except Exception:
                    pass
        # Step 3b (downstream decap row) leaves the cap's rail glyph emitted
        # VERTICAL on the cluster's top row (rotation_for_outward keeps lateral
        # pins conventional), where its upward text lands under the subsystem
        # title (label_over_annotation HARD). Auto-enable the power-glyph
        # relocation pass to re-pose it — same only-when-the-lever-actually-fired
        # pattern as connector_ic_compact, so a build where 3b never fired
        # (signal_bus: power band below the bus) is byte-unperturbed.
        if coupled_dn_decaps:
            power_glyph_refine = True

    # current_mirror (Tier-B, opt-in): place a detected matched pair as a symmetric
    # mirrored twin. Mutates placement (like coupled_mirror) BEFORE routing, so the
    # router sees the clean base rail. Recompute the moved parts' half-extents (the
    # mirror flips the pin SIDE) so the centering bbox is right.
    cm_moved: set = set()
    if current_mirror:
        cm_moved = _apply_current_mirror(parts, circuit, catalog, diag=diag)
        for ref in cm_moved:
            try:
                halves[ref] = label_aware_half_extents(
                    parts[ref], _lib_id(parts[ref]), catalog)
            except Exception:
                pass

    # multi_channel_repeat (SR-402, opt-in): relocate each congruent channel's
    # whole core into a tidy block beside that channel's IC pin band. Mutates
    # placement BEFORE centering/templates/routing (the coupled_mirror shape) so
    # the router wires the short intra-block nets directly — the WIRED FB tap is
    # what clears divider_as_floaters. mcr_owned is threaded through the decap
    # de-collision + lane-arbiter + legibility-refine exclusions below so no
    # downstream pass re-spreads the blocks.
    mcr_owned: set = set()
    mcr_merged: set = set()
    if multi_channel_repeat:
        from .layer2_templates.multi_channel_repeat import _apply_multi_channel_repeat, _pmic_ref
        _l2_tried += 1
        mcr_owned = _apply_multi_channel_repeat(parts, circuit, catalog,
                                                diag=diag)
        if mcr_owned:
            # For net classification only: a channel-internal net (FB divider
            # tap, LX, per-channel VOUT…) runs between the PMIC and its block —
            # wire it directly, never label it as cross-cluster. A label-
            # connected divider stays a divider_as_floaters SOFT (>=2 labels on
            # the tap net), which is the defect this pose exists to clear.
            mcr_merged = mcr_owned | {_pmic_ref(circuit)}
        if mcr_owned:
            _l2_fired += 1
            _l2_engaged.append({
                "template": "multi_channel_repeat",
                "anchor_ref": None,
                "owns_refs": sorted(mcr_owned),
                "owns_nets": [],
            })
            for ref in mcr_owned:
                try:
                    halves[ref] = label_aware_half_extents(
                        parts[ref], _lib_id(parts[ref]), catalog)
                except Exception:
                    pass
    return (
        _l2_engaged,
        _l2_tried,
        _l2_fired,
        merged_coupled,
        coupled_decaps,
        power_glyph_refine,
        cm_moved,
        mcr_owned,
        mcr_merged,
    )


def _stage_pack_blocks(
    opts: _RunOptions,
    *,
    plan,
    parts,
    halves,
    diag,
):
    """Block packing: tile the subsystem blocks left to right with a gap (row-wrapping past the
    target width) so their bounding boxes and drawn rectangles cannot overlap; each block keeps
    its intra-block layout and only its origin shifts.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- Block packing: tile subsystem blocks left-to-right with a gap so their
    #     bounding boxes (and the drawn subsystem rectangles) can't overlap.
    #     Band-seeding separates blocks at SEED time, but springs pull them back;
    #     this enforces separation on the final layout (cluster-as-opaque-rect).
    #     Each block keeps its intra-block layout — only its x-origin shifts.
    if plan is not None and len(plan.blocks) > 1 and not pin_seed.spans_blocks(parts, plan):
        _measured: list[tuple[list, tuple[float, float, float, float]]] = []
        for blk in plan.blocks:
            refs = [r for r in blk.member_refs if r in parts]
            if not refs:
                continue
            bx0 = min(parts[r].at_mm[0] - halves[r][0] for r in refs)
            bx1 = max(parts[r].at_mm[0] + halves[r][0] for r in refs)
            by0 = min(parts[r].at_mm[1] - halves[r][1] for r in refs)
            by1 = max(parts[r].at_mm[1] + halves[r][1] for r in refs)
            _measured.append((refs, (bx0, bx1, by0, by1)))
        # Row-wrap target (SR-279): a single row may not exceed the wider of the
        # A4 usable width and the aspect-balanced width √(area · 297/210) —
        # the extent that lets paper="auto" pick a sane sheet instead of the
        # 5:1 ribbon a pure left-to-right tiling produces at 90+ parts. A lone
        # oversized block never wraps (target is floored at the widest block).
        from .serialize import _PAGE_DIMS as _pd
        from .serialize import _PAGE_MARGIN_MM as _pm
        _a4w, _a4h = _pd["A4"]
        if _measured:
            _target_w = max(
                max(b[1] - b[0] for _, b in _measured),
                _a4w - 2 * _pm,
                math.sqrt(sum((b[1] - b[0]) * (b[3] - b[2])
                              for _, b in _measured) * (_a4w / _a4h)),
            )
            _offs = _pack_block_offsets(
                [b for _, b in _measured], _BLOCK_GAP_MM, _target_w)
            for (refs, _), (dx, dy) in zip(_measured, _offs):
                for r in refs:
                    px, py = parts[r].at_mm
                    parts[r] = replace(parts[r], at_mm=(px + dx, py + dy))
        _wrapped = _measured and any(dy for _, dy in _offs)
        if diag is not None:
            diag.record(component="grouping", subject="(sheet)", decision="packed",
                        rule="block_pack",
                        rationale=(f"{len(plan.blocks)} blocks tiled with {_BLOCK_GAP_MM}mm gap"
                                   + (f", row-wrapped at {_target_w:.0f}mm"
                                      if _wrapped else "")))


def _stage_place_parts(
    opts: _RunOptions,
    *,
    parts,
    catalog,
    plan,
    block_of,
    circuit,
    diag,
    _user_place,
    _places,
    power_glyph_avoid_pierce,
    power_glyph_refine,
) -> tuple:
    """Step 6: placement. Seed and solve the part positions on pin- and label-aware keepout
    extents, with the placement levers (pinned refs, pull-up column, connector-as-IC compaction,
    net hyperedge star, decap / pin anchors) and the user's place poses re-asserted after the
    solve.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    pinned_refs = opts.pinned_refs
    pullup_column = opts.pullup_column
    connector_ic_compact = opts.connector_ic_compact
    # --- Step 6: placement ---------------------------------------------------
    # Space parts by their PIN + LABEL-aware keepout extents (not the raw body
    # bbox): the first renders over-compacted because bodies didn't overlap but
    # pins/labels — which extend well beyond the body — did. keepout-aware
    # half-extents make the non-overlap projection reserve readable room for the
    # glyphs each part actually draws. (ref_bboxes below stays the real body for
    # scoring.) This is the whitespace fix.
    halves: dict[str, tuple[float, float]] = {}
    for ref, part in parts.items():
        try:
            halves[ref] = label_aware_half_extents(part, _lib_id(part), catalog)
        except Exception:
            halves[ref] = (5.0, 5.0)

    if plan is not None and (len(plan.blocks) > 1 or getattr(plan, "merged_support", False)):
        # Band-seed when there are multiple blocks to separate. With a single
        # block there's normally nothing to pull apart, and re-seeding would just
        # discard good spec positions (and can't reconstruct motif geometry like
        # an oscillator — that's Step 5's job), so keep the spec seeds — EXCEPT
        # when ``merged_support`` collapsed a multi-subsystem design to one block
        # (bq25622's led→charger): those spec seeds were laid out for the OLD
        # multi-block split, so band-seed the merged block instead (measured: this
        # clears the lethal short + collinear + foreign-pin the stale seeds caused).
        members_by_block: dict[str, list[str]] = defaultdict(list)
        for r in parts:
            members_by_block[block_of.get(r, "misc")].append(r)
        order = plan.block_order or sorted(members_by_block)
        seeds = _seed_by_block(members_by_block, order)
    else:
        seeds = {r: tuple(parts[r].at_mm) for r in parts}
    seeds = pin_seed.seed(seeds, parts)        # #405: the pins start at their pins

    nodes: dict[str, PlaceNode] = {
        r: PlaceNode(pos=seeds.get(r, tuple(parts[r].at_mm)), half=halves[r], fixed=False)
        for r in parts
    }

    # SR-720: the pin set, recorded for the end-of-pipeline check below. NOT seated
    # into the solver here — see _pinned_report for the measurement that ruled that
    # out. Purely observational, so placement is unchanged.
    pinned_poses: dict[str, tuple] = {}
    for _pr, _pose in (pinned_refs or {}).items():
        if _pr not in parts:
            continue                      # ref left the spec; the lock is stale
        (_px, _py), _prot = _pose
        pinned_poses[_pr] = ((float(_px), float(_py)), float(_prot))

    # pullup_column (⑦): PIN the pull-up fan cluster (IC + its common-rail
    # pull-ups + the IC's decap) at its clean seed BEFORE the force-directed solve
    # — the solver scatters the pull-ups off a clean seed, forcing a signal pin
    # below the +3V3/GND escapes to route up past them (i2c's 2 LETHAL crossing,
    # the corpus floor's one carrier). Pinning the whole cluster reaches (0,0).
    # STRICT trigger (only i2c fires on the corpus); no-op + byte-identical off.
    if pullup_column:
        from .layer2_templates.lane_arbiter import detect_pullup_fan
        fan = detect_pullup_fan(parts, circuit, catalog)
        if fan is not None:
            fan_ic, cluster = fan
            for r in cluster:
                if r in nodes:
                    nodes[r].fixed = True
            if diag is not None:
                diag.record(component="placement", subject=fan_ic,
                            decision="pinned", rule="pullup_column",
                            rationale=f"pull-up fan {sorted(cluster)} pinned to "
                                      f"seed (force-directed scatter guard)")

    # connector_ic_compact: a small connector-as-IC PLACEHOLDER gets its passive
    # companions deterministically placed flush on the pin side, then the cluster
    # PINNED so the force-directed solver can't scatter them (root-cause fix for
    # tlv70033's flung EN pull-up + pin-1/pin-3 long runs + NC→GND glyph pierce).
    # The owned set joins lane_owned + exclude_decaps below so no downstream
    # re-placement (decoupler snap / de-collision / refine) disturbs the layout.
    connector_ic_owned: set[str] = set()
    connector_ic_poses: dict = {}
    if connector_ic_compact:
        from .layer2_templates.connector_ic import place_connector_ic
        connector_ic_owned = place_connector_ic(parts, circuit, catalog, diag=diag)
        for r in connector_ic_owned:
            if r in nodes:
                nodes[r].pos = tuple(parts[r].at_mm)
                nodes[r].fixed = True
        # Snapshot the EXACT pose to re-assert after solve_layout: the solver's
        # non-overlap projection nudges even fixed nodes ~1 grid, which knocks the
        # companion pins off the pin rows (the pull-up bottom pad drifts below EN,
        # forcing a jog that grazes the resistor body). Re-applying the deterministic
        # pose keeps every stub a straight, pin-aligned segment.
        connector_ic_poses = {r: (parts[r].at_mm, parts[r].rotation_deg)
                              for r in connector_ic_owned}
        # Compacting the companions bunches the IC's own interspersed GND pins, so
        # the power placer stacks their glyphs (dense_anchor_cluster). Auto-enable
        # the power-glyph relocation pass — it spreads them back to the OFF HARD
        # level (matching the hand-drawn target's residual). Only when the lever
        # actually fired, so it can't perturb a build the trigger didn't touch.
        if connector_ic_owned:
            power_glyph_refine = True
            # SR-399: and opt that descent into the PIERCE objective. Without this
            # the pass enabled here runs AFTER the default-on glyph_pierce_refine
            # (glue.py ~3550 vs ~3257) with avoid_own_pierce=False, so its
            # objective vector is pinned to (0,0,0) (power_glyph_refine.py:158) —
            # blind to pierce — and its honest-cost descent rotates the glyphs
            # straight back, re-creating the own-body pierces the earlier pass had
            # just cleared. Measured: ams1117 (0,2,0)->(0,0,0), tlv70033
            # (0,4,0)->(0,0,0) (matching the recorded floor baseline's total 0).
            power_glyph_avoid_pierce = True

    align, _snapped_rs = _stage_place_solve(
        opts,
        circuit=circuit,
        nodes=nodes,
        plan=plan,
        block_of=block_of,
        diag=diag,
        _user_place=_user_place,
        _places=_places,
        parts=parts,
        catalog=catalog,
        connector_ic_poses=connector_ic_poses,
        halves=halves,
    )

    return (
        halves,
        nodes,
        pinned_poses,
        connector_ic_owned,
        power_glyph_refine,
        power_glyph_avoid_pierce,
        align,
        _snapped_rs,
    )


def _stage_place_solve(
    opts: _RunOptions,
    *,
    circuit,
    nodes,
    plan,
    block_of,
    diag,
    _user_place,
    _places,
    parts,
    catalog,
    connector_ic_poses,
    halves,
) -> tuple:
    """The placement solve (second half of Step 6): the spring edges (with the optional
    net-hyperedge star), the decap anchors, the rigid-aware solve with the user's ``place``
    intents, writing the solved positions back onto the parts, the connector-as-IC re-assert,
    and the optional pin-anchored signal-resistor snap.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    net_hyperedge_star = opts.net_hyperedge_star
    decap_anchor = opts.decap_anchor
    pin_anchor = opts.pin_anchor
    edges: list = []
    # SR-827: pin counts for the star hub, built once. Cheap, and only consulted
    # when the lever is on -- an empty dict when off keeps the chain path exact.
    if net_hyperedge_star:
        from .layer1_geometry.placement import hyperedge_star_pairs
        _star_pin_counts: dict = {}
        for _n in circuit.nets:
            for _r in _net_refs(_n):
                _star_pin_counts[_r] = _star_pin_counts.get(_r, 0) + 1
    for net in circuit.nets:
        refs = [r for r in _net_refs(net) if r in nodes]
        # SR-827: a net is a HYPEREDGE. The chain below makes it a path graph whose
        # shape is the node list's order; the star makes the pull isotropic and
        # order-invariant (720-permutation probe: 360 layouts -> 1). The hub is the
        # highest-pin-count member -- deterministic, and for a supply/GND net it is
        # the consumer IC, which is what decap_anchor hand-rolls for one case.
        pairs = (hyperedge_star_pairs(refs, _star_pin_counts)
                 if net_hyperedge_star else
                 [(refs[i], refs[i + 1]) for i in range(len(refs) - 1)])
        for a, b in pairs:
            # Down-weight springs that cross block boundaries so grouping holds.
            same_block = plan is None or block_of.get(a) == block_of.get(b)
            edges.append((a, b, 1.0 if same_block else 0.25))

    # (b) Decoupling-cap → consumer-IC ANCHOR. The chain springs above pull each
    # decap toward the global 25.4 mm ideal, and the high-fan-out GND net spreads
    # decaps along the IC side — stranding a bypass cap far from its power pin
    # (bq25622 C2 drifts to the bottom, then its VBUS collector rakes the pin
    # stubs). Add a STRONG, SHORT-ideal star spring from each decoupling cap to
    # its consumer IC so it clusters flush against the chip (non-overlap keeps it
    # just outside the body); the finer power-pin side is left to orientation.
    _decap_anchored: set = set()      # SR-864: refs this anchor actually pulls
    if decap_anchor:
        from ..sch.placement.decoupler_snap import _pin_count_per_ref, _resolve_consumer
        _pin_counts = _pin_count_per_ref(circuit.nets)
        _parts_by_ref = {p.ref: p for p in circuit.parts}
        for r in list(nodes):
            part = _parts_by_ref.get(r)
            if part is None or not _looks_like_decoupler(r, circuit.nets):
                continue
            consumer = _resolve_consumer(
                r, layout_group_of(part), circuit.nets,
                _pin_counts, _parts_by_ref, prefer_ic=True, stable_order=True,
                catalog=catalog)
            if consumer and consumer in nodes and consumer != r:
                edges.append((r, consumer, 2.0, 5.08))  # (a, b, weight, short ideal)
                _decap_anchored.add(r)
        # SR-864: this anchor is the one cap-owning actor that CANNOT break an
        # alignment group, and it is worth saying why rather than leaving it to
        # be re-derived. It contributes a SPRING, not a placement, and every
        # spring is followed by ``_project_alignment`` inside the same
        # ``solve_layout`` iteration — the projection re-asserts the shared
        # coordinate after the springs have had their say, so the anchor only
        # ever moves a grouped cap ALONG its row. (Measured: with
        # ``align_rail_banks`` on, ``solve_layout`` ships every member of
        # mcu_quad_decoupling's bank at one y whether or not the anchor fires.)
        # The pass therefore neither declines nor group-moves; it records that
        # its pull on these refs is projection-subordinate.
        if diag is not None and plan is not None and plan.align_constraints:
            for _con in plan.align_constraints:
                _mem = sorted(set(_con.refs) & _decap_anchored)
                if _mem:
                    diag.record(
                        component="decap_anchor", subject=",".join(_con.refs),
                        decision="subordinate", rule="align_group_anchor",
                        rationale=(f"anchor springs on {_mem} are applied "
                                   f"INSIDE the solve, where _project_alignment "
                                   f"re-asserts {_con.axis.value} after every "
                                   f"iteration; the pull cannot leave the group's "
                                   f"row ({_con.reason or 'align'})"))

    flow = plan.flow_constraints if plan is not None else []
    align = plan.align_constraints if plan is not None else []
    # SR-1556: a ``place``d part rides RIGIDLY on its reference (or the sheet
    # edge) inside the solve — an obstacle the placer fills around, not a
    # post-solve shove. NOT ``fixed``: a pinned follower discards its spring
    # reaction and the pushes it takes, and the sheet drifts (measured ~850 mm
    # on sonde_u); the rigid body moves by the forces on all of it instead.
    # (`"carry": true`, SR-1565, adds the host's satellites — see solve_placed.)
    placed = _user_place.solve_placed(
        solve_layout, _places, parts, catalog, circuit, nodes, edges, flow, align=align,
        diag=diag, extra_rigid=pin_seed.rigid_rules(          # #405: the pins, one body
            parts, exclude={it.ref for it in _places}))
    # Write new positions back onto the parts so pin/body geometry uses them.
    for ref, xy in placed.items():
        parts[ref] = replace(parts[ref], at_mm=xy)

    # SR-2793: feeders of one host take the solver's slots in the order of the pins
    # they feed. A ``place``d sheet is left as the solver drew it.
    if not _places:
        order_feeders_by_pin(
            parts, circuit, catalog, halves, diag=diag,
            locked=frozenset(connector_ic_poses) | frozenset(pin_seed.position_pins(parts))
            | {r for r, n in nodes.items() if n.fixed}
            | {r for c in align for r in c.refs})

    # Re-assert the connector_ic_compact poses the solver's non-overlap projection
    # nudged off-grid — restores exact pin-row alignment for the deterministic
    # cluster (see the snapshot above).
    for ref, (xy, rot) in connector_ic_poses.items():
        if ref in parts:
            parts[ref] = replace(parts[ref], at_mm=xy, rotation_deg=rot)

    # pin_anchor (opt-in): snap signal-pin resistors (I2C pull-ups / series R)
    # flush OUTSIDE their consumer IC's signal pin so the SCL/SDA bus routes right
    # of the pin tips and can't rake the pin column. See _snap_signal_resistors.
    _snapped_rs: set = set()
    if pin_anchor:
        _snapped_rs = _snap_signal_resistors(parts, circuit, catalog, halves, diag=diag)
    return align, _snapped_rs


def _stage_layout_plan(
    opts: _RunOptions,
    *,
    circuit,
    diag,
) -> tuple:
    """Step 8: judgment -> LayoutPlan. Group the parts into blocks with flow intent (``use_plan``),
    optionally add the rail-bank alignment rows (``align_rail_banks``), and map each ref to its
    block id.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    use_plan = opts.use_plan
    align_rail_banks = opts.align_rail_banks
    # --- Step 8: judgment → LayoutPlan (grouping + flow intent) --------------
    plan = build_layout_plan(NetGraph(spec=circuit), diag=diag) if use_plan else None
    if align_rail_banks and plan is not None:
        from .layer3_judgment.grouping import derive_rail_bank_alignment
        plan.align_constraints = derive_rail_bank_alignment(circuit, diag)
    block_of: dict[str, str] = {}
    if plan is not None:
        for blk in plan.blocks:
            for r in blk.member_refs:
                block_of[r] = blk.id
    return plan, block_of
