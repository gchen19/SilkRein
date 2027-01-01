"""_run_once actor stages that place, move, convert or audit NET LABELS: the EXP-4 label slide and
its serialized guard, Scope D port labels, L3 trunk-to-label and L4 label-column bus, the SR-192
convert-label rescue, SR-985 interior-pin leaders and the SR-277 dangling-label gate. Each is
extracted verbatim from _run_once and reads its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

import os
from dataclasses import replace
from typing import Optional

from silkrein.core.authoring.pcb.spec_model import layout_group_of
from ..sch.geometry import body_world_bbox
from ..sch.power_symbols import power_symbol_for
from ..sch.pwr_flag_completeness import classify_pwr_flag_nets
from ._util import (
    _BBox,
    _bbox_overlap_area,
    _lib_id,
    anchor_inside_foreign_body,
    exterior_label_anchor,
    plain_label_bbox,
    seg_point_dist,
    segments_touch,
)
from .glue_divider import _pt_near
from .glue_occupancy import _apply_dangling_label_gate, _faithful_title_bboxes, _power_out_pads
from .glue_options import _RunOptions
from .glue_stages_ipll import _ipll_attempt, _ipll_outward_justify, _uuid2335
from .ir import LabelGlyph, WireSeg
from .layer1_geometry.wire_label import (
    _greedy_keep_slides,
    _horizontalize_net_labels,
    _slide_labels_off_annotations,
)
from .layer3_judgment.detectors import _coupled_pair_internal_nets
from .occupancy import Occupancy as _Occupancy
from .occupancy import rotation_for_label_outward as _rotation_for_label_outward
from .pwr_flag_naming import name_flag_only_nets
from .scoring import selection_lens_kwargs
from .trunk_pick import _accepted as _l3_accepted, glyph_on_label_count as _glyph_on_label
from .trunk_pick import drop_same_net_label_at, pick_trunk_target
from .layer1_geometry import crossing_wire_first as _wire_first
from .work_bound import within as _within


#: SR-2230 lever, OFF: the label slide sees every label on the sheet, not only the
#: ones it has already slid. Measured: rs485_node (arm-E replay) −1 HARD
#: (label_over_label RS485_A/RS485_B) −1 cosmetic; on the corpus it moves 7 of
#: 101 goldens — tps546c23 (0,0,4,35)→(0,0,3,26), tps546c25 −3 cosmetic,
#: tps56a37 −1 cosmetic, mosfet_gate_drive =, ltm4644 +7 cosmetic, tps65263 +1
#: soft −4 cosmetic, and **tps59124 (0,0,2,54)→(0,1,3,33)** (ship frame: a new
#: power_glyph_on_body LETHAL — a slid label pushes a glyph onto a body). A
#: lever that buys a HARD on a corpus sheet does not ship on; it stays here as
#: the measured starting point for a slide that prices the glyph it displaces.
SLIDE_SEES_LABELS = False


def _stage_dangling_label_gate(
    opts: _RunOptions,
    *,
    geometry,
    circuit,
    catalog,
    parts,
    spec,
    pin_tips,
    diag,
    ref_bboxes,
):
    """SR-277 dangling-label gate (default ON): after the fuse gate, drop any label the measured ERC
    model says binds nothing, guarded by the netlist partition. Zero danglers leaves the sheet
    byte-identical.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    dangling_label_gate = opts.dangling_label_gate
    wire_net_names = opts.wire_net_names
    # --- SR-277 DANGLING-LABEL GATE (the fuse gate's dual; LAST label actor) ---
    # Runs after the fuse gate (whose conversions ADD labels — placed at pin
    # tips, attached by construction) so it audits every label that will
    # serialize: drop any label the measured ERC model says binds nothing,
    # partition-guarded. Zero danglers ⇒ byte-identical by construction.
    if dangling_label_gate:
        _apply_dangling_label_gate(geometry, circuit, catalog, parts, spec,
                                   pin_tips, diag)

    # SR-1001: name the wire-rendered nets. SR-1474 moved this from right after
    # port_labels to HERE, the genuine LAST label actor, because the refusal it
    # makes is against the CLUSTER boxes and those are only final now:
    # `_expanded_subsystem_boxes` read at the old hook and the rectangle the
    # serializer draws differed by up to 3.82 mm per edge (glyph re-face, L3/L4
    # conversions, de-rake ... every actor between), measured over the 7
    # multi-subsystem corpus fixtures — while the end-of-_run_once boxes and the
    # drawn ones agreed to 0.00 mm on every edge (serialize's stub relocate and
    # centering never move them). Running after the fuse/dangling gates also
    # means a name only ever lands on a wire that survives to the sheet. Still
    # after port_labels, so the port tier has already claimed the boundary
    # anchors; still the caller's opt-in policy, default OFF ⇒ byte-identical.
    _wnn_report: dict = {}
    if wire_net_names:
        # SR-1419: the cluster extents. `_expanded_subsystem_boxes` is what the
        # serializer will use, so asking IT (rather than re-deriving a box here)
        # is what keeps the refusal aligned with `_detect_cluster_bbox_overlap`.
        # `_nearest_sub` mirrors that function's own assignment rule — nearest
        # part-body centre — passed as a callable so the placement module needs
        # no part geometry of its own.
        from .layer1_geometry import port_label, wire_net_name
        from .serialize import _expanded_subsystem_boxes
        _cluster_boxes = _expanded_subsystem_boxes(parts, catalog, geometry)
        _sub_centers = []
        for _r, _p in parts.items():
            _sub = layout_group_of(_p)
            if not _sub:
                continue
            _bb = ref_bboxes.get(_r)
            if _bb is None:
                continue
            _sub_centers.append((((_bb[0] + _bb[2]) / 2.0,
                                  (_bb[1] + _bb[3]) / 2.0), _sub))

        def _nearest_sub(pt):
            best, bd = None, 1e18
            for _c, _s in _sub_centers:
                d = (_c[0] - pt[0]) ** 2 + (_c[1] - pt[1]) ** 2
                if d < bd:
                    bd, best = d, _s
            return best

        n_named = wire_net_name.name_wired_nets(
            geometry, circuit, ref_bboxes=ref_bboxes,
            power_symbol_for=power_symbol_for,
            pin_text_zones=port_label.pin_text_zones_by_pad(parts, catalog),
            annotation_zones=port_label.annotation_zones_by_ref(parts, catalog),
            cluster_boxes=_cluster_boxes,
            nearest_subsystem=_nearest_sub if _sub_centers else None,
            diag=diag, report=_wnn_report)
        if n_named and diag is not None:
            diag.record(component="wire_net_name", subject="(sheet)",
                        decision="named_wired_nets", rule="spec_net_name",
                        rationale=f"{n_named} wire-rendered net(s) given a name "
                                  f"label so the netlist keeps the spec name")
    return _wnn_report


def _stage_interior_pin_leaders(
    opts: _RunOptions,
    *,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    pin_tips,
    ref_bboxes,
    convert_label_owner,
    pin_xy,
    pin_outward,
    diag,
):
    """SR-985 rung 1 interior-pin label leaders (lever-gated): re-anchor a pin label whose glyph
    lands on its own body outline at the outside end of a short same-net leader, gated on the
    serialized diagnosis.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    interior_pin_labels = opts.interior_pin_labels
    # --- SR-985 rung 1: interior-pin label leaders (lever-gated LAST actor) ----
    # A pin label whose glyph overlaps its OWN body outline is the
    # structural_pin_label demotion class (label_inside_body HARD when SR-984
    # revokes the demotion) — DB9s, transistor circles, valve envelopes place
    # pin anchors inside/on the outline, so the at-pin label cannot help
    # landing on it. Re-anchor each such label at the outside end of a leader
    # wire walked along the pin's outward axis (the scorer's single-stub
    # effective anchor keeps it pin-attached and, being at a pin's stub end,
    # never trades into a SR-954-class burial).
    #
    # Runs HERE — after routing, every convert loop, and the slide rescues,
    # immediately before the SR-271 terminal fuse gate — because two measured
    # creation-time versions of this lever (2026-08-23, pic_programmer) minted
    # collateral no creation-site check could see: the first was landing-zone
    # blind (+2 crossing LETHALs, +8 label_over_pin_text); the second priced
    # pins/wires/labels statically and STILL bought +2 crossings, because
    # moved labels reshaped the occupancy the later wire ROUTING flowed
    # around. As a last actor nothing reflows, the walk's accept prices the
    # COMPLETE geometry, and each move is final-frame gated (serialize →
    # diagnose) exactly like ``_stack_divider_floaters``: accept iff the
    # target count strictly drops AND neither the legibility tier nor the
    # full boundary lex rises. The SR-271 fuse gate downstream still guards the
    # netlist after every accepted leader. Default OFF ⇒ byte-identical.
    if interior_pin_labels:
        import tempfile
        from pathlib import Path

        from ..sch.pin_text_obstacles import _pin_text_obstacles as _ptx_985
        from .serialize import serialize_to_file
        from .verification import legibility_floor as _LF985
        from .verification.corpus_render import diagnose as _diag985

        _ipll_measure, _hex1293, _ipll_exit = _stage_ipll_tools(
            opts,
            tempfile=tempfile,
            Path=Path,
            serialize_to_file=serialize_to_file,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _diag985=_diag985,
            circuit=circuit,
            _LF985=_LF985,
            _ptx_985=_ptx_985,
            pin_tips=pin_tips,
            ref_bboxes=ref_bboxes,
        )

        _ipll_targets = _stage_ipll_targets(
            opts,
            geometry=geometry,
            convert_label_owner=convert_label_owner,
            pin_xy=pin_xy,
            ref_bboxes=ref_bboxes,
            _hex1293=_hex1293,
        )

        if _ipll_targets:
            _ipll_targets.sort(key=lambda t: (t[0].net, t[0].at))
            try:
                _base985 = _ipll_measure()
            except Exception:
                _base985 = None
            if _base985 is not None:
                for _lab, (_ro, _po) in _within("interior_pin_leaders", _ipll_targets):
                    _tip = pin_xy(_ro, _po)
                    _ow9 = pin_outward(_ro, _po)
                    _rot9 = getattr(_lab, "rotation", 0) or 0
                    _jst0 = getattr(_lab, "justify", "") or ""
                    # SR-2335: the label's own pose first; if that move is
                    # refused, the SAME leader with the text reading OUTWARD
                    # (away from it), then the outward pose's own exit — each
                    # kept only if it too is free.
                    _alt9 = _ipll_outward_justify(_lab.net, _tip, _ow9, _rot9,
                                                  _jst0, _hex1293)
                    _x0 = _ipll_exit(_ro, _po, _tip, _ow9, _lab.net, _rot9,
                                     _jst0 or "left")
                    _cands = [(_jst0, _x0)]
                    if _alt9 != _jst0:
                        _xa = _ipll_exit(_ro, _po, _tip, _ow9, _lab.net, _rot9,
                                         _alt9 or "left")
                        _cands += [(_alt9, _x0), (_alt9, _xa)]
                    _new = None
                    _tried = set()
                    for _jst9, _exit9 in _cands:
                        if _exit9 is None or (_jst9, _exit9) in _tried:
                            continue
                        _tried.add((_jst9, _exit9))
                        _new = _ipll_attempt(geometry, _lab, _tip, _exit9,
                                             _jst9, _ipll_measure, _base985,
                                             diag, f"{_ro}.{_po}",
                                             _uuid2335(geometry, _lab))
                        if _new is not None:
                            break
                    if _new is not None:
                        _base985 = _new
                    elif diag is not None and not _tried:
                        diag.record(component="interior_pin_labels",
                                    subject=f"{_ro}.{_po}",
                                    decision="declined",
                                    rule="no_clean_exit",
                                    rationale=f"label '{_lab.net}': no "
                                              "body-clear anchor with a "
                                              "clean landing zone")


def _stage_ipll_targets(
    opts: _RunOptions,
    *,
    geometry,
    convert_label_owner,
    pin_xy,
    ref_bboxes,
    _hex1293,
):
    """SR-985 rung 1 targets: every per-pin label whose glyph lands on its own part's body outline,
    with the exit its leader would take.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _ipll_targets = []
    for _lab in geometry.labels:
        _own = (getattr(_lab, "owner", None)
                or convert_label_owner.get(id(_lab)))
        if not _own:
            continue
        _tip = pin_xy(_own[0], _own[1])
        if _tip is None or abs(_lab.at[0] - _tip[0]) > 0.05 \
                or abs(_lab.at[1] - _tip[1]) > 0.05:
            continue
        _bb_o = ref_bboxes.get(_own[0])
        if _bb_o is None:
            continue
        _gb0 = plain_label_bbox(_lab.net, _lab.at,
                                getattr(_lab, "rotation", 0) or 0,
                                getattr(_lab, "justify", "") or "left",
                                _hex1293)
        if _bbox_overlap_area(_gb0, _bb_o) > 1e-3:
            _ipll_targets.append((_lab, _own))
    return _ipll_targets


def _stage_ipll_tools(
    opts: _RunOptions,
    *,
    tempfile,
    Path,
    serialize_to_file,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _diag985,
    circuit,
    _LF985,
    _ptx_985,
    pin_tips,
    ref_bboxes,
) -> tuple:
    """SR-985 rung 1 tools: the serialized-diagnosis measure of the two label-on-own-body kinds, the
    live pin-tip map, and the closure that finds a leader's outside exit for a label (its end on
    grid, clear of the part's pin text and of hex label chevrons).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _IPLL_KINDS = ("label_inside_body", "structural_pin_label")
    _INK_KINDS_2335 = ("label_struck_by_own_wire", "power_glyph_on_label")
    from ..sch.boundary_score import score_schematic as _score2335

    def _ipll_measure():
        # Serialize a COPY: serialize_to_file's relocate_crossing_stubs
        # mutates power symbols in place (the _stack_divider_floaters
        # lesson) — measuring the live geometry would leak those moves
        # into the shipped frame even for all-reverted passes.
        #
        # SHIP-frame kwargs (SR-954's lesson, re-measured here): the first
        # A4-basic gate accepted ecc83 valve moves that IMPROVED the gate
        # frame while the shipped artifact took +3 wire_over_pin_text —
        # the sch_gd_two_emit_frames trap. Judge the frame the user gets.
        import copy as _cp985
        with tempfile.TemporaryDirectory() as _td:
            _out = Path(_td) / "ipll.kicad_sch"
            serialize_to_file(_cp985.deepcopy(geometry), dict(parts),
                              catalog, _out, paper="auto",
                              horizontal_fields=True,
                              hide_placeholder_pin_numbers=True,
                              pierce_clear=True,
                              driven_power_nets=driven_power_nets)
            # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
            _d = _diag985(_out, circuit, ink_overlaps=False)
            # SR-2335: and the two kinds that frame cannot see, in the frame the
            # ship-time passes judge (score_schematic's default, ink ON): a
            # label struck by its own (new) leader, and a rail glyph on the
            # moved text — SR-1944's guard reverts that label's justify on the
            # shipped sheet, which turns it back down the leader.
            _vs = [v for v in _score2335(
                _out, spec=circuit,
                detect_label_struck_by_own_wire=True).all()
                if v.kind.value in _INK_KINDS_2335]
            _ink = len(_vs)
            _struck = frozenset(v.items[0] for v in _vs if v.items
                                and v.kind.value == _INK_KINDS_2335[0])
        _c: dict = {}
        for v in _d.get("violations", []):
            if v["kind"] in _LF985.LEGIBILITY_KINDS:
                _c[v["kind"]] = _c.get(v["kind"], 0) + 1
        _tgt = sum(1 for v in _d["violations"] if v["kind"] in _IPLL_KINDS)
        return _LF985.tier_lex(_c), _tgt, tuple(_d["lex"]), _ink, _struck

    try:
        _ptx_bbs = _ptx_985(parts, catalog)
    except Exception:
        _ptx_bbs = []
    _live_tips = dict(pin_tips)
    # SR-1293: promoted labels are hex-wide; size them so here, or the
    # exterior-anchor search accepts a spot whose real ink overlaps.
    _hex1293 = getattr(geometry, "hex_label_nets", frozenset())

    def _ipll_exit(r, pad, xy, ow, net_name, rot, jst):
        _bb_own = ref_bboxes.get(r)
        if _bb_own is None:
            return None

        def _glyph(a):
            return plain_label_bbox(net_name, a, rot, jst, _hex1293)

        def _accept(cand, gb):
            if anchor_inside_foreign_body(cand, r, ref_bboxes):
                return False
            for key, txy in _live_tips.items():
                if key != (r, pad) and seg_point_dist(xy, cand, txy) <= 0.55:
                    return False       # leader through a pin tip = bond
            for _bbp in _ptx_bbs:
                if _bbox_overlap_area(gb, _bbp) > 1e-3:
                    return False       # glyph over pin number/name text
            # Past the pin itself, ANY wire contact disqualifies:
            # different-net = bond/lethal crossing, same-net = a
            # crossing-without-junction defect.
            _la = (xy[0] + (cand[0] - xy[0]) * 0.15,
                   xy[1] + (cand[1] - xy[1]) * 0.15)
            for w in geometry.wires:
                if segments_touch(_la, cand, w.a, w.b):
                    return False
            for l2 in geometry.labels:
                _lb2 = plain_label_bbox(
                    l2.net, l2.at, getattr(l2, "rotation", 0) or 0,
                    getattr(l2, "justify", "") or "left", _hex1293)
                if _bbox_overlap_area(gb, _lb2) > 1e-3:
                    return False       # label glyphs stacking
            return True

        return exterior_label_anchor(xy, ow, _bb_own, _glyph,
                                     accept=_accept)

    # Targets: labels still anchored at their own pin tip whose glyph
    # overlaps the OWN body. Labels a slide pass already moved off the
    # pin are rung 2's territory, not this actor's.
    return _ipll_measure, _hex1293, _ipll_exit


def _stage_convert_label_rescue(
    opts: _RunOptions,
    *,
    convert_label_owner,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    _build_label_slide_occ,
    pin_outward,
    diag,
):
    """SR-192 S0 convert-label slide rescue (lever-gated): re-run the EXP-4 slide for just the labels
    the trunk-to-label convert sites created, which ran after the slide and were never slidable.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    label_outward_justify = opts.label_outward_justify
    label_eclipse_slides = opts.label_eclipse_slides
    # --- SR-192 S0 enrollment: convert-label slide rescue (lever-gated) --------
    # The trunk→label convert sites run AFTER the EXP-4 slide pass, so a
    # convert-path label was never slidable — under the justify lever a flipped
    # (justify=right) label can land straight across a FOREIGN body with no
    # rescue (signal_chain_3block's SIG_AMP → label_inside_body HARD, render-
    # confirmed). Re-run the slide for JUST the accepted convert labels against
    # a freshly built occupancy (the EXP-4 one is stale by now: reroutes,
    # legibility nudges, hygiene, the conversions themselves), then keep the
    # moves only if the FULL-DIAGNOSE serialized-frame lex does not rise — the
    # EXP-4 cascade-proof guard shape, on the superset lens the floor consults
    # (invariant 1: score the true final frame). Lever-gated ⇒ the default
    # path never enters (committed goldens byte-identical).
    # SR-985 rung 2: label_eclipse_slides opens the same gate — tps546c23's
    # ADDR0/ADDR1 are convert-path labels (owner=None in the EXP-4 frame)
    # placed on the connector's interior pin axis with no clearance pass, so
    # the label×label eclipse + interior-pin stack the SR-984 lens prices is
    # unreachable by EXP-4 by construction. This rescue's guard already scores
    # the full-diagnose frame, which carries the SR-984 pricing — no new ruler
    # needed here.
    if ((label_outward_justify or label_eclipse_slides)
            and convert_label_owner and geometry.labels):
        _rescue_targets = [lab for lab in geometry.labels
                           if id(lab) in convert_label_owner]
        if _rescue_targets:
            import tempfile as _tf_r
            from pathlib import Path as _Path_r
            from .serialize import serialize_to_file as _ser_r
            from .verification.corpus_render import diagnose as _diag_r
            from .layer1_geometry.wire_label import (
                _label_bbox as _lb_r, _glyph_justify as _gj_r)

            def _lex_r():
                with _tf_r.TemporaryDirectory() as _td:
                    _out = _Path_r(_td) / "cand.kicad_sch"
                    _ser_r(geometry, parts, catalog, _out, paper="A4",
                           hide_placeholder_pin_numbers=True,
                           driven_power_nets=driven_power_nets)
                    # SR-1534-SR-1536 emit frame pinned
                    return tuple(_diag_r(_out, circuit, ink_overlaps=False)["lex"])

            _rocc = _build_label_slide_occ()
            # Non-target labels are obstacles too (the slide pass only
            # registers the labels it iterates, and here that's targets only).
            for _o in geometry.labels:
                if id(_o) not in convert_label_owner:
                    _rocc.add(_lb_r(_o.net, _o.at, int(_o.rotation), _gj_r(_o)),
                              net=_o.net, kind="label")
            _snap_resc = [(lab, lab.at, lab.rotation) for lab in _rescue_targets]
            _wire_n_resc = len(geometry.wires)
            try:
                _before_r = _lex_r()
            except Exception:
                _before_r = None
            _moved_r, _ = _slide_labels_off_annotations(
                _rescue_targets, convert_label_owner, _rocc, pin_outward,
                geometry, diag, horizontal_only=True,
                avoid_bodies=label_eclipse_slides)
            if _moved_r and _before_r is not None:
                try:
                    _after_r = _lex_r()
                except Exception:
                    _after_r = None
                # Revert iff the rescue RAISED the full lex tuple (any tier
                # worse, higher tiers dominating) — strict non-regression.
                if _after_r is None or _after_r > _before_r:
                    for _lab_s, _at_s, _rot_s in _snap_resc:
                        _lab_s.at, _lab_s.rotation = _at_s, _rot_s
                    del geometry.wires[_wire_n_resc:]
                    if diag is not None:
                        diag.record(component="label_slide", subject="(convert)",
                                    decision="reverted", rule="convert_slide_guard",
                                    rationale=f"convert-label rescue raised lex "
                                              f"{_before_r}→{_after_r}; reverted")
                elif diag is not None:
                    diag.record(component="label_slide", subject="(convert)",
                                decision="rescued", rule="convert_label_slide",
                                rationale=f"{_moved_r} convert label(s) slid; "
                                          f"lex {_before_r}→{_after_r}")


def _stage_trunk_and_column_labels(
    opts: _RunOptions,
    *,
    circuit,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    pin_xy,
    pin_outward,
    _lab_justify,
    net_render,
    convert_label_owner,
    _convert_label_refs,
    diag,
    spec,
    pin_tips,
    wire_first=None,
):
    """L3 and L4 (under wire hygiene): convert a long trunk pierced by several foreign pin escapes
    into net-name labels, then consolidate a same-net label column (and a same-net power-glyph
    column) on an IC edge into one bus with one glyph, each change netlist- and score-gated. One
    stage because L4's revert message can read names L3 last bound.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    wire_hygiene = opts.wire_hygiene
    # --- L3 crossing-TRUNK → LABEL conversion (the GENUINE last geometry actor) --
    # A long net trunk pierced by ≥K foreign horizontal pin-escapes (tps65263
    # COMP2/LX2, tps59124 DRVL1, lmr33630 FB, tps546c23 ADDR*) is a real
    # inter_net_wire_crossing the uncross pass can't undo (the trunk x is pinned;
    # routing the escape around re-adds the crossing). Convert such a net from a
    # wired trunk to NET-NAME LABELS at its pin tips (connect-by-name → netlist-
    # equivalent → trunk dropped → its crossings vanish), replicating the per-pin
    # label emission the wire-vs-label classifier uses for LABEL nets.
    #
    # CRUCIALLY runs HERE, after _repair_floating_pins / port_labels /
    # glyph_pierce_refine: those add the connectivity-repair + glyph wires that
    # CREATE the pierced-trunk crossings — at the wire_hygiene stage the geometry
    # has none (bisected; the L2 "the named cause is wrong, verify the pipeline
    # stage" lesson). Gated on the FAITHFUL inter_net_wire_crossing count: accept
    # iff crossings STRICTLY drop AND no short (net_merge / inter_net_wire_overlap)
    # is introduced AND the (lethal,hard,soft) tier tuple does not rise (labels may
    # add label_over_* — the user's net-positive trade); else revert. Byte-safe — a
    # fixture with no pierced trunk yields no candidate, so the geometry (every
    # golden) is untouched.
    _stage_trunk_to_label(
        opts,
        circuit=circuit,
        geometry=geometry,
        parts=parts,
        catalog=catalog,
        driven_power_nets=driven_power_nets,
        pin_xy=pin_xy,
        pin_outward=pin_outward,
        _lab_justify=_lab_justify,
        net_render=net_render,
        convert_label_owner=convert_label_owner,
        _convert_label_refs=_convert_label_refs,
        diag=diag,
        wire_first=wire_first,
    )

    # --- L4 same-net LABEL COLUMN → BUS consolidation (final geometry actor) --
    # A wide multi-pin net (SW/VIN/PVIN/VOUT on a switcher's pin bank) rendered
    # as per-pin LABELS stacks one identical net-name glyph at EVERY pin tip on
    # an IC edge. Because consecutive same-net pins sit at 2.54 mm pitch, those
    # glyphs overlap into an unreadable "SW SW SW …" smear — the dominant
    # `dense_anchor_cluster` HARD on the multi-rail bucks (tps7h4012 SW ×12,
    # tps546c25/tps546c23/lt8640s SW ×5, tps65263 VIN ×4, tps61088 SW/VOUT).
    #
    # Consolidate a COLLINEAR run of ≥3 same-net labels into ONE bus WireSeg
    # spanning the run plus a SINGLE label: the pins connect by coincidence to
    # the bus (every label anchor IS a pin tip, so the span passes through all of
    # them) and the one label names it — connect-by-name → connect-by-wire, same
    # partition. This is the REVERSE of the L3 crossing_trunk actor (wire→labels);
    # they target disjoint cases — L3 fires when a trunk CROSSES, this fires when
    # a same-net column does NOT (the gate reverts any bus that re-adds a crossing,
    # so no oscillation). Runs HERE, last, after L3 has settled its conversions.
    #
    # Gated on the FAITHFUL dense_anchor_cluster count under the §3 universal
    # contract: accept iff dense_anchor STRICTLY drops AND no short (net_merge /
    # inter_net_wire_overlap) or new inter_net_wire_crossing is introduced AND the
    # (lethal,hard,soft) tier tuple does not rise AND the in-process netlist
    # partition is unchanged (a stranded pin — a bus that misses a tip — shows as
    # a partition split); else revert. Byte-safe: a fixture with no ≥3 collinear
    # same-net label column yields no candidate, and any candidate that does not
    # drop dense_anchor (every committed golden carries none) reverts → the
    # geometry is untouched.
    if wire_hygiene:
        import tempfile as _tf_b
        from ..sch.boundary_score import score_schematic as _score_b
        from .serialize import serialize as _ser_b_raw
        from .layer1_geometry.wire_cleanup import collinear_label_runs
        from .verification.netlist import (
            emitted_netlist_inprocess as _emit_nl, _partition as _nl_part,
            _drop_pseudo as _nl_drop)

        _partition_now, _column_score, _consolidate = _stage_label_column_tools(
            opts,
            geometry=geometry,
            catalog=catalog,
            parts=parts,
            _nl_part=_nl_part,
            _nl_drop=_nl_drop,
            _emit_nl=_emit_nl,
            spec=spec,
            _ser_b_raw=_ser_b_raw,
            driven_power_nets=driven_power_nets,
            _tf_b=_tf_b,
            _score_b=_score_b,
            circuit=circuit,
        )

        _base_part = _partition_now()
        for net, axis, labs in _within("label_column_bus", collinear_label_runs(geometry.labels)):
            _snap_w = list(geometry.wires)
            _snap_l = list(geometry.labels)
            _pre_lex, _pre_d, _pre_s, _pre_x = _column_score()
            _removed, _added = _consolidate(net, axis, labs)
            _post_lex, _post_d, _post_s, _post_x = _column_score()
            if (_post_d < _pre_d and _post_s <= _pre_s and _post_x <= _pre_x
                    and tuple(_post_lex[:3]) <= tuple(_pre_lex[:3])
                    and _partition_now() == _base_part):
                if diag is not None:
                    diag.record(component="label_column_bus", subject=net,
                                decision="cleaned", rule="collinear_labels_to_bus",
                                rationale=f"net {net} {axis}-column ({len(labs)} labels) "
                                          f"-> 1 bus + 1 label; dense_anchor "
                                          f"{_pre_d}->{_post_d} lex {_pre_lex}->{_post_lex}")
            else:
                geometry.wires[:] = _snap_w
                geometry.labels[:] = _snap_l
                if diag is not None:
                    diag.record(component="label_column_bus", subject=net,
                                decision="reverted", rule="collinear_labels_to_bus_guard",
                                rationale=f"net {net} bus did not drop dense_anchor / added "
                                          f"short|crossing|tier|netlist-split "
                                          f"d{_pre_d}->{_post_d} s{_pre_s}->{_post_s} "
                                          f"x{_pre_x}->{_post_x} {_pre_lex}->{_post_lex}; reverted")

        # --- SR-443 same-net POWER-GLYPH COLUMN → BUS consolidation ------------
        # The label actor above covers per-pin LABEL smears; a connector with
        # the standard multi-GND pinout (Cortex 10-pin: pads 3/5 tied to GND at
        # 2.54 mm pitch) carries the SAME dense_anchor_cluster HARD as per-pin
        # POWER GLYPHS: one GND glyph per pad down the pin column, chained with
        # the net's coincident PWR_FLAG into a zero-width anchor stack
        # (debug_header_cortex10, tps25810's GND column). The SR-280 destack lever
        # is cross-net (inter_net_power_symbol_overlap) and never fires on a
        # same-net run — this is the SR-443 same-net connector-column decrowd.
        #
        # Treatment mirrors the label actor: bond STRICTLY ADJACENT (≤2.6 mm =
        # one 2.54 pad pitch + tolerance, so the bus can never lie across an
        # intervening foreign/NC pin tip) same-net pins with segmented bus
        # WireSegs — every pin tip a segment ENDPOINT so the in-process netlist
        # unions all of them — and keep ONE glyph: the flag-carrier if any
        # (dropping a ``flag_at`` host would strand the de-stacked PWR_FLAG),
        # else the span's last (bottom of a vertical GND run — the GND-down
        # convention). Removing a PowerSym removes its keepout-resolved stub
        # with it, so the merged pins' old glyph stubs vanish rather than
        # dangle. Same §3 gate as the label actor: accept iff dense_anchor
        # STRICTLY drops AND no short / new crossing AND the (lethal,hard,soft)
        # tier does not rise AND the in-process netlist partition is unchanged
        # (a bus that misses a tip shows as a partition split); else revert.
        # Byte-safe: no adjacent same-net glyph run ⇒ no candidate and no
        # scoring pass; every committed golden outside the SR-443 carriers
        # scores dense_anchor == 0, so the pre-gate below skips them after a
        # single score ⇒ geometry untouched.
        from .layer1_geometry.wire_cleanup import collinear_power_runs

        # SR-717: the strict 2.54 mm-pitch bound is a PROXY for "nothing lies
        # between these two pins". It holds for a connector's contiguous GND pads
        # but not for a separated multi-unit part: ltm4644's two GND columns have
        # gaps alternating 2.54 / 5.08 mm, so the proxy shreds each 11-glyph
        # column into four fragments and the dense_anchor_cluster HARD survives.
        # Supply the REAL emptiness test instead of widening the proxy — a 5.08 mm
        # gap skips a pad position, and the bus would be drawn straight across
        # whatever sits there.
        #
        # ⚠The accept gate below CANNOT be leaned on for this: it compares the
        # in-process netlist partition, which unions wire ENDPOINTS only and is
        # blind to a foreign pin/wire met by a segment's INTERIOR — the SR-715 blind
        # spot exactly. Hence an interior test here, over both obstacle kinds.
        _bus_span_is_clear = _stage_bus_span_check(
            opts,
            pin_tips=pin_tips,
            geometry=geometry,
            circuit=circuit,
        )

        _power_runs = collinear_power_runs(geometry.power_symbols,
                                           span_is_clear=_bus_span_is_clear)
        if _power_runs and _column_score()[1] > 0:
            for net, axis, run in _within("power_column_bus", _power_runs):
                _snap_w = list(geometry.wires)
                _snap_p = list(geometry.power_symbols)
                _pre_lex, _pre_d, _pre_s, _pre_x = _column_score()
                # Keep-glyph candidates, first gate-pass wins: the flag-carrier
                # if any (dropping a ``flag_at`` host would strand the
                # de-stacked PWR_FLAG), else span-last then span-first — WHICH
                # end survives moves the serializer's occupancy-placed captions,
                # so one end can trade the anchor stack for a fresh
                # label_over_annotation HARD while the other is clean (measured
                # on debug_header_cortex10: keep-last re-lands the connector's
                # Value caption on the kept glyph, keep-first is clean).
                _flag_host = next((p for p in run if p.flag_at is not None), None)
                _keeps = [_flag_host] if _flag_host is not None else [run[-1], run[0]]
                _accepted = False
                for _keep in _keeps:
                    _rm_ids = {id(p) for p in run if p is not _keep}
                    geometry.power_symbols[:] = [
                        p for p in geometry.power_symbols if id(p) not in _rm_ids]
                    for i in range(len(run) - 1):
                        geometry.wires.append(
                            WireSeg(a=run[i].at, b=run[i + 1].at, net=net))
                    _post_lex, _post_d, _post_s, _post_x = _column_score()
                    if (_post_d < _pre_d and _post_s <= _pre_s and _post_x <= _pre_x
                            and tuple(_post_lex[:3]) <= tuple(_pre_lex[:3])
                            and _partition_now() == _base_part):
                        _accepted = True
                        if diag is not None:
                            diag.record(component="power_glyph_column_bus", subject=net,
                                        decision="cleaned", rule="glyph_column_to_bus",
                                        rationale=f"net {net} {axis}-column ({len(run)} "
                                                  f"glyphs) -> 1 bus + 1 glyph; "
                                                  f"dense_anchor {_pre_d}->{_post_d} "
                                                  f"lex {_pre_lex}->{_post_lex}")
                        break
                    geometry.wires[:] = _snap_w
                    geometry.power_symbols[:] = _snap_p
                if not _accepted and diag is not None:
                    diag.record(component="power_glyph_column_bus", subject=net,
                                decision="reverted", rule="glyph_column_to_bus_guard",
                                rationale=f"net {net} glyph bus did not drop dense_anchor "
                                          f"/ added short|crossing|tier|netlist-split "
                                          f"(last try d{_pre_d}->{_post_d} s{_pre_s}->{_post_s} "
                                          f"x{_pre_x}->{_post_x} {_pre_lex}->{_post_lex}); "
                                          f"reverted")


def _stage_bus_span_check(
    opts: _RunOptions,
    *,
    pin_tips,
    geometry,
    circuit,
):
    """L4 power-glyph columns: the check that a candidate bus segment between two glyph positions
    runs clear of every pin tip, body and other net's wire.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _pin_tip_list = list(pin_tips.values())

    def _bus_span_is_clear(a, b) -> bool:
        """True iff the straight pin→pin span ``a→b`` is empty: no pin tip of
        ANY part strictly inside it, and no contact with a foreign net's wire.
        Endpoints are the two glyph host pins themselves, so they are exempt."""
        from .layer1_geometry.foreign_wire import (
            WireNetResolver,
            _on_seg_interior_or_corner,
        )
        from .serialize import _seg_foreign_contact
        for xy in _pin_tip_list:
            if _pt_near(xy, a, 0.05) or _pt_near(xy, b, 0.05):
                continue
            if _on_seg_interior_or_corner(xy, a, b, 0.05):
                return False
        try:
            res = WireNetResolver(
                geometry,
                pin_net={(r, str(pad)): n.name
                         for n in circuit.nets for r, pad in n.nodes},
                pin_tips=pin_tips)
            own = res.net_of_point(a)
            for w in geometry.wires:
                if res.net_of_wire(w) == own:
                    continue
                if _seg_foreign_contact((a, b), (w.a, w.b)):
                    return False
        except Exception:
            return False
        return True
    return _bus_span_is_clear


def _stage_label_column_tools(
    opts: _RunOptions,
    *,
    geometry,
    catalog,
    parts,
    _nl_part,
    _nl_drop,
    _emit_nl,
    spec,
    _ser_b_raw,
    driven_power_nets,
    _tf_b,
    _score_b,
    circuit,
) -> tuple:
    """L4 tools: the in-process netlist partition of the current geometry, the ship-frame
    serializer, the column score (lex, dense-anchor count, shorts, crossings) every
    consolidation is gated on, and the closure that turns one same-net label column into a bus
    with one label.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    class _NLShim:
        __slots__ = ("geometry", "catalog", "parts")

    def _partition_now() -> frozenset:
        sh = _NLShim(); sh.geometry = geometry; sh.catalog = catalog
        sh.parts = parts
        return _nl_part(_nl_drop(_emit_nl(sh, spec)))

    def _ser_b() -> str:
        return _ser_b_raw(geometry, parts, catalog, destack_annotations=False,
                          snap_wires=False, driven_power_nets=driven_power_nets)

    def _column_score() -> tuple:
        """(lex_tuple, dense_anchor_cluster count, short count, crossing count)
        on the raw geometry. short = net_merge + inter_net_wire_overlap so a
        bus landing on a foreign tip / wire can never trade a stack for a real
        bond; crossing guards the L3 tension."""
        with _tf_b.NamedTemporaryFile("w", suffix=".kicad_sch",
                                      delete=False) as fh:
            fh.write(_ser_b()); _p = fh.name
        try:
            # overlay_short ON: this actor ADDS wires (unlike L3, which removes
            # them), so a bus can overlay a foreign power glyph / wire — score it
            # so any such short lands in the tier tuple and the gate reverts.
            sc = _score_b(_p, spec=circuit, detect_net_merge=True,
                          detect_wire_over_pin_stub=True,
                          detect_wire_body_lethal=True,
                          detect_overlay_short=True,
                          # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                          detect_ink_overlaps=False,
                          detect_text_eclipse=False,  # SR-1559
                          detect_unconnected_wire_endpoints=False)  # SR-2156 emit frame
            d = sum(1 for v in sc.all()
                    if v.kind.value == "dense_anchor_cluster")
            s = sum(1 for v in sc.all() if v.kind.value
                    in ("net_merge", "inter_net_wire_overlap",
                        "wire_over_power_glyph", "power_glyph_on_body"))
            x = sum(1 for v in sc.all()
                    if v.kind.value == "inter_net_wire_crossing")
            return (sc.lex_tuple(), d, s, x)
        except Exception:
            return ((9, 9, 9, 9), 99, 99, 99)
        finally:
            try:
                os.unlink(_p)
            except OSError:
                pass

    def _consolidate(net: str, axis: str, labs: list):
        """Drop labs[1:], add a bus of CONSECUTIVE WireSegs between adjacent
        pin tips (labs sorted along the span axis). Segmenting — vs one long
        span — makes every pin tip a shared segment ENDPOINT so the in-process
        netlist (which unions pins only at wire endpoints, not interiors)
        connects all of them; a single span would strand the middle pins (the
        U5 input-cap-bank lesson). Returns (removed_labels, added_wires) for
        revert."""
        removed = labs[1:]
        rm_ids = {id(l) for l in removed}
        geometry.labels[:] = [l for l in geometry.labels if id(l) not in rm_ids]
        added = []
        for i in range(len(labs) - 1):
            w = WireSeg(a=labs[i].at, b=labs[i + 1].at, net=net)
            geometry.wires.append(w)
            added.append(w)
        return removed, added
    return _partition_now, _column_score, _consolidate


def _stage_trunk_to_label(
    opts: _RunOptions,
    *,
    circuit,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    pin_xy,
    pin_outward,
    _lab_justify,
    net_render,
    convert_label_owner,
    _convert_label_refs,
    diag,
    wire_first=None,
):
    """L3 crossing-trunk to label (under wire hygiene): greedily convert a long net trunk pierced
    by several foreign pin escapes into net-name labels at its pins, each conversion kept only
    when the crossing score strictly drops and nothing HARD rises. With ``wire_first`` (SR-3245)
    the wire repairs of ``crossing_wire_first`` are tried on the net before it is converted.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    wire_hygiene = opts.wire_hygiene
    if wire_hygiene:
        import tempfile as _tf_c
        from ..sch.boundary_score import score_schematic as _score_c
        from .serialize import serialize as _ser_c_raw
        from .layer1_geometry.wire_cleanup import pierced_trunk_nets as _pierced_nets

        _cross_score, _convert_net_to_labels = _stage_trunk_label_tools(
            opts,
            circuit=circuit,
            _ser_c_raw=_ser_c_raw,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _tf_c=_tf_c,
            _score_c=_score_c,
            pin_xy=pin_xy,
            pin_outward=pin_outward,
            _lab_justify=_lab_justify,
        )

        _xtrunk_eligible = {n for n, r in net_render.items() if r == "wire"}
        _xtrunk_tried: set = set()
        for _ in range(12):  # bounded greedy convert-rescore loop
            # K=1: even a trunk crossing ONE foreign net is a real lethal crossing;
            # the gate (crossings strictly drop, no short added, tier-no-rise)
            # reverts any net-negative single-crossing conversion, so lowering the
            # threshold only picks up the wins. Byte-safe still holds — the committed
            # goldens carry no inter_net_wire_crossing, so none is ever a candidate.
            _pierced = _pierced_nets(
                geometry, eligible=_xtrunk_eligible - _xtrunk_tried,
                min_crossings=1)
            if not _pierced:
                break
            # DETERMINISTIC selection: most-pierced first, ties broken by net NAME.
            # `_pierced` is built from a SET, so a plain max() would pick a hash-seed-
            # dependent winner among ties → nondeterministic emission (test_sch_gd_
            # determinism). Sort the key first so the tie-break is stable.
            # SR-2384: a tie on pierce count goes to the conversion that leaves the
            # fewest crossings (name only as the last key) — see trunk_pick.
            _target = pick_trunk_target(_pierced, geometry, _cross_score,
                                        _convert_net_to_labels)
            _xtrunk_tried.add(_target)
            _wf, _snap_w = _wire_first.before_conversion(
                geometry, _target, wire_first, _cross_score, _l3_accepted, diag)
            if _snap_w is None:      # SR-3245: a wire repair cleared the net's crossings
                continue
            _snap_l = list(geometry.labels)
            _pre = _cross_score()
            _removed, _added = _convert_net_to_labels(_target)
            if not _removed:
                continue
            _post = _cross_score()
            if _l3_accepted(_pre, _post):   # SR-2839: + no glyph-on-label rise
                # SR-192: accepted conversion — enroll the labels in the owner
                # ledger so the convert-label slide rescue can move them.
                for _lab_c, _r_c, _pad_c in _added:
                    convert_label_owner[id(_lab_c)] = (_r_c, _pad_c)
                    _convert_label_refs.append(_lab_c)
                _wire_first.record_last_resort(geometry, _wf, pins=len(_added), diag=diag)
                _wire_first.record_conversion(diag, _target, _pre, _post,
                                              segs=len(_removed), pins=len(_added))
            else:
                geometry.wires[:] = _wire_first.wires_without_conversion(_wf, _snap_w, diag)
                geometry.labels[:] = _snap_l
                _wire_first.record_conversion(diag, _target, _pre, _post)


def _stage_trunk_label_tools(
    opts: _RunOptions,
    *,
    circuit,
    _ser_c_raw,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _tf_c,
    _score_c,
    pin_xy,
    pin_outward,
    _lab_justify,
) -> tuple:
    """L3 tools: each net's pins, the serializer bound to the ship frame, the crossing score of the
    current geometry, and the closure that converts one net's wired trunk into net-name labels
    at its pins.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _net_pins_c = {n.name: {(r, pad) for r, pad in n.nodes}
                   for n in circuit.nets}

    def _ser_c() -> str:
        return _ser_c_raw(geometry, parts, catalog, destack_annotations=False,
                          snap_wires=False, driven_power_nets=driven_power_nets)

    def _cross_score() -> tuple:
        """(lex, inter_net_wire_crossing, short, glyph-on-label SR-2839) on the raw
        geometry. short = net_merge + inter_net_wire_overlap (both LETHAL) so a
        converted label landing on foreign geometry can never trade a crossing
        for a real net bond (netlist-safe)."""
        with _tf_c.NamedTemporaryFile("w", suffix=".kicad_sch",
                                      delete=False) as fh:
            fh.write(_ser_c()); _p = fh.name
        try:
            sc = _score_c(_p, spec=circuit, detect_net_merge=True,
                          # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                          detect_overlay_short=False, detect_ink_overlaps=False,
                          detect_text_eclipse=False,  # SR-1559
                          detect_unconnected_wire_endpoints=False,  # SR-2156 emit frame
                          detect_wire_over_pin_stub=True,
                          detect_wire_body_lethal=False)
            x = sum(1 for v in sc.all()
                    if v.kind.value == "inter_net_wire_crossing")
            s = sum(1 for v in sc.all() if v.kind.value
                    in ("net_merge", "inter_net_wire_overlap"))
            return (sc.lex_tuple(), x, s, _glyph_on_label(_p))
        except Exception:
            return ((9, 9, 9, 9), 99, 99, 99)
        finally:
            try:
                os.unlink(_p)
            except OSError:
                pass

    def _convert_net_to_labels(net_name: str):
        removed = [w for w in geometry.wires if w.net == net_name]
        if not removed:
            return [], []
        geometry.wires[:] = [w for w in geometry.wires if w.net != net_name]
        added = []
        # sorted(): _net_pins_c values are SETS — emit labels in a stable pin
        # order so the serialized text is byte-deterministic across hash seeds
        # (test_sch_gd_determinism), not just count-stable.
        for (r, pad) in sorted(_net_pins_c.get(net_name, ())):
            xy = pin_xy(r, pad)
            if xy is None:
                continue
            # SR-2426: a same-net label already ON this tip (a stub-less port
            # label) is superseded by the per-pin one — see trunk_pick.
            drop_same_net_label_at(geometry.labels, net_name, xy)
            _ow_c = pin_outward(r, pad)
            lab = LabelGlyph(at=xy, net=net_name,
                             rotation=float(_rotation_for_label_outward(_ow_c)),
                             justify=_lab_justify(_ow_c))
            geometry.labels.append(lab)
            added.append((lab, r, pad))
        return removed, added
    return _cross_score, _convert_net_to_labels


def _stage_port_labels(
    opts: _RunOptions,
    *,
    catalog,
    circuit,
    parts,
    pin_xy,
    pin_outward,
    pin_count,
    geometry,
    ref_bboxes,
    pin_tips,
    diag,
):
    """Scope D boundary port labels (opt-in): label every external-interface net the classifier
    left unlabelled, and move single-pin interface labels off the IC pin to the cluster edge,
    justified outward.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    port_labels = opts.port_labels
    port_label_annotation_zones = opts.port_label_annotation_zones
    # --- Scope D: boundary port labels (opt-in, last-actor) ------------------
    # Emit a label for every external-interface (isolated_pin_label) net that the
    # wire-vs-label classifier would otherwise leave UNLABELED (the dropped opamp
    # OUT), and relocate the single-pin interface labels off the IC pin to the
    # cluster edge, justified outward (the gold port convention). Runs here — after
    # routing / power / label-slide / crossing-reroute — so the new stubs + anchors
    # can't perturb the routed wires. The downstream horizontalize/ortho/score
    # passes see the boundary labels; horizontalize is a no-op on them (already
    # rot 0/180). Default OFF ⇒ byte-identical.
    from .layer1_geometry.foreign_pin_touch import live_pin_net_at
    _live_pins = live_pin_net_at(circuit, pin_xy)
    if port_labels:
        from .layer1_geometry.port_label import (
            annotation_zones_by_ref, detect_port_nets, pin_text_zones_by_pad,
            place_port_labels)

        def _pin_type(symbol: str, pad: str) -> str:
            try:
                return catalog.pin_type(symbol, pad)
            except Exception:
                return "passive"

        ports = detect_port_nets(
            circuit, parts, catalog,
            pin_xy=pin_xy, pin_outward=pin_outward, pin_count=pin_count,
            power_symbol_for=power_symbol_for, pin_type=_pin_type,
            internal_nets=_coupled_pair_internal_nets(circuit, parts))
        _existing_label_nets = {lab.net for lab in geometry.labels}
        _pin_net = {(r, pad): net.name
                    for net in circuit.nets for r, pad in net.nodes}
        n_ports = place_port_labels(
            geometry, ports, ref_bboxes=ref_bboxes,
            existing_label_nets=_existing_label_nets, pin_tips=pin_tips,
            pin_net=_pin_net,
            # REAL per-pad pin-text boxes: the slide's keep-out must match the
            # scorer's text geometry, or a 'clear' anchor still scores a
            # label_over_pin_text graze that de-selects the lever (opamp OUT).
            pin_text_zones=pin_text_zones_by_pad(parts, catalog),
            annotation_zones=(annotation_zones_by_ref(parts, catalog)
                              if port_label_annotation_zones else None),
            live_tips=_live_pins)
        if n_ports and diag is not None:
            diag.record(component="port_label", subject="(sheet)",
                        decision="boundary_ports", rule="external_interface_net",
                        rationale=f"{n_ports} port label(s) placed at boundary "
                                  f"(nets: {sorted(p.name for p in ports)})")

    # Orthogonality is a HARD schematic convention: wires are Manhattan, never
    # diagonal. A few upstream actors can leave a diagonal segment (a power node
    # connected straight to an off-axis label drop) that the boundary score is
    # blind to. Rewrite any such segment as an orthogonal L-dogleg between the SAME
    # endpoints (router's own candidate set, body-aware) as the LAST wire actor —
    # connectivity-preserving (the elbow is a corner on the same net).
    from .layer1_geometry.pin_retrace import live_pin_outward_at
    from .layer1_geometry.wire_cleanup import orthogonalize_wires, dedup_collinear
    # SR-1543: net-tagged, so a dogleg may ride its OWN net's stub (a same-net
    # collinear the dedup below merges) instead of detouring around it.
    _pwr_stub_segs = [(_a, _b, _ps.net) for _ps in geometry.power_symbols
                      for _a, _b in zip(_ps.stub, _ps.stub[1:], strict=False)]
    n_ortho = orthogonalize_wires(geometry, obstacles=list(ref_bboxes.values()),
                                  avoid_segs=_pwr_stub_segs,
                                  pin_outward_at=live_pin_outward_at(circuit, pin_xy, pin_outward),
                                  pin_net_at=_live_pins)  # #202
    if n_ortho:
        dedup_collinear(geometry)        # merge any same-net collinear retrace the dogleg made
        if diag is not None:
            diag.record(component="wire_hygiene", subject="(sheet)",
                        decision="orthogonalized", rule="no_diagonal_wire",
                        rationale=f"{n_ortho} diagonal segment(s) rewritten as L-doglegs")

    # R3 (gold-validated): net labels are always horizontal. Rotation-only,
    # last-actor (after the reroute) so it never cascades into routing — see
    # _horizontalize_net_labels for why upstream horizontalization is unsafe.
    # Fix 1b (SR-107): the keep-vertical guard's ledger also sees the scorer-
    # faithful pin-name text boxes, so a vertical that dodges a body by landing
    # on pin text (instrumentation_amp's V+, 2.27 mm² label_over_pin_text) no
    # longer reads as cost-free. Guard-only: the 0-vs-180 choice cost is
    # untouched (see the pass docstring).
    from .layer1_geometry.label_side import part_leads
    from .layer1_geometry.port_label import pin_text_zones_by_pad as _ptz_by_pad
    try:
        _horiz_pin_text_zones = list(_ptz_by_pad(parts, catalog).values())
    except Exception:
        _horiz_pin_text_zones = []
    n_horiz = _horizontalize_net_labels(geometry, ref_bboxes, diag=diag,
                                        pin_text_zones=_horiz_pin_text_zones,
                                        leads=part_leads(parts, catalog))
    if n_horiz and diag is not None:
        diag.record(component="wire_hygiene", subject="(sheet)",
                    decision="horizontalized", rule="net_label_horizontal",
                    rationale=f"{n_horiz} vertical net label(s) rotated to horizontal")
    name_flag_only_nets(geometry, circuit, pin_xy, pin_outward, diag, parts, catalog, ref_bboxes)


def _stage_guarded_label_slide(
    opts: _RunOptions,
    *,
    locc,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    label_pin_owner,
    pin_outward,
    diag,
    label_own_body,
):
    """EXP-4 label slide, second half: apply the slide, then score the SERIALIZED artifact both
    ways and keep the slide only when the serialized HARD count does not rise (the serializer
    re-places annotations after the slide, which the placement-time occupancy cannot see).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    label_outward_justify = opts.label_outward_justify
    label_eclipse_slides = opts.label_eclipse_slides
    # --- EXP-4: guarded net-label slide (cascade-proof) ----------------------
    # Apply the label slide, then REAL-score the serialized artifact both ways.
    # The serializer re-places Reference/Value annotations AFTER the slide, so a
    # slid label can land where a moved annotation goes (a HARD the placement-time
    # occupancy can't see). Keeping the slide only when the serialized HARD count
    # does NOT rise makes the pass strictly non-regressing on HARD — the contract
    # the protected targets (bq25622 / dual_ldo / four_sided) require. Only the
    # SERIALIZED score is authoritative (CLAUDE.md: lex tuple is judged on the
    # emitted .kicad_sch), so the guard scores that, not the lossy in-mem pool.
    if locc is not None and geometry.labels:
        import tempfile
        from . import slide_salvage as _slide_salvage
        from .serialize import serialize
        from ..sch.boundary_score import score_schematic

        def _hard_of(text: str):
            with tempfile.NamedTemporaryFile(
                "w", suffix=".kicad_sch", delete=False) as fh:
                fh.write(text)
                path = fh.name
            try:
                # FULL lex tuple (lethal, hard, soft, cosmetic). The slide
                # trades a structural_pin_label cosmetic for a body-clear
                # anchor, but on short-pin parts (resistors) the outward slide
                # can push the label/stub into the pin-text zone — turning a
                # cosmetic into label_over_pin_text / wire_over_pin_text SOFTs
                # plus extra grazes (opamp_inverter: 5→7 cosmetic, 10→13 soft).
                # Guarding on the full tuple keeps the slide ONLY when the
                # overall lex strictly improves, so a bad cosmetic-for-soft
                # trade reverts. (Was HARD-only [:2], which missed this.)
                # Phase 4 (2026-06-09): score_schematic now defaults the
                # net_merge / wire_over_pin_stub / wire_body_lethal detectors
                # ON (the canonical artifact-lethal surface). This intra-pipeline
                # label-slide cleanup gate keeps the PRE-Phase-4 surface explicitly
                # (all three OFF) so its before/after lex compare — and thus which
                # slides it accepts, i.e. EMISSION — is byte-unchanged.
                # SR-245 (2026-07-13): LATENT BLIND SPOT — the outward-justify flip
                # slides more labels, and a slid label's connectivity stub CAN rake
                # a foreign IC pin stub (wire_over_pin_stub LETHAL) that this guard,
                # scoring with the detector OFF, would ACCEPT unseen. Opt the
                # detector IN when — and ONLY when — the lever is active so the
                # before/after lex compare SEES such a rake and reverts the pass
                # (fall back to the pre-slide state). Defensive: the vendor-floor
                # regressions SR-245 tracked actually originate in the SERIALIZER
                # relocate pass (fixed in serialize._relocate_crossing_stubs /
                # _joint_relocate_boxed_ics) — no current corpus/floor fixture
                # exercises THIS guard's rake path — but the default-ON enrollment
                # makes hardening the label-slide guard the correct posture.
                # Lever-gated ⇒ the default path keeps the PRE-Phase-4 surface and
                # stays byte-exact (proven: emit-golden default hashes unchanged).
                # SR-692: score against the ink the sheet ACTUALLY draws. The
                # default pin-text model posits a pin-name label for every pin,
                # including symbols that render none (Device:R, Device:Q_NPN),
                # so this guard was judging its own slide against phantom text.
                # On bjt_current_mirror that inverted the verdict: phantom frame
                # (0,0,6,6)->(0,0,8,3) reads as a soft regression and REVERTS,
                # while the truthful frame is (0,0,0,6)->(0,0,0,3), a strict
                # improvement — and the committed canon.sch already holds the
                # improved sheet, so the emitter was wrong, not the golden.
                # ONLY drop_hidden_pin_names is taken here. The other three
                # faithful behaviours are MEASUREMENT-only by contract; taking
                # them inside this gate moved five fixtures' picks where this
                # one moves TWO (timer_555_pwm, usb_front_end_c), both reviewed
                # and re-recorded — paired corpus test_selection_golden_slow
                # sweeps, clean 4 failed / 96 passed vs patch 5 failed / 95.
                # SR-985 rung 2 (label_eclipse_slides, lever-gated like SR-245's
                # justify opt-in): price what the slides exist to fix
                # (detect_text_eclipse — the SR-984 label×label / interior-pin
                # kinds) AND the collateral a slide stub can mint
                # (detect_wire_body_lethal promotes a stub×foreign-wire
                # crossing to LETHAL; detect_wire_over_pin_stub sees a stub
                # raking a foreign pin). Symmetric — before and after both
                # carry the flags — so the compare stays relative. Default
                # path: all three OFF exactly as before, byte-identical.
                return score_schematic(
                    path, detect_net_merge=False,
                    detect_wire_over_pin_stub=bool(label_outward_justify
                                                   or label_eclipse_slides),
                    detect_wire_body_lethal=bool(label_eclipse_slides),
                    detect_text_eclipse=bool(label_eclipse_slides),
                    detect_unconnected_wire_endpoints=False,  # SR-2156 emit frame
                    # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost;
                    # SR-1548 routes it through the one switch
                    **{k: v for k, v in selection_lens_kwargs().items()
                       if k != "detect_text_eclipse"},
                    drop_hidden_pin_names=True).lex_tuple()
            finally:
                try:
                    os.unlink(path)
                except OSError:
                    pass

        snap = [(lab, lab.at, lab.rotation) for lab in geometry.labels]
        base_wire_n = len(geometry.wires)
        try:
            before = _hard_of(serialize(
                geometry, parts, catalog, driven_power_nets=driven_power_nets,
                destack_annotations=False, snap_wires=False))
        except Exception:
            before = None
        slide_moves: list = []
        moved, _stubs = _slide_labels_off_annotations(
            geometry.labels, label_pin_owner, locc, pin_outward, geometry, diag,
            own_body_bbox=label_own_body,
            # SR-192 S0: under the justify lever, only horizontal anchors — the
            # R3 horizontalize pass would flatten a rot-90/270 pick anyway
            # (signal_chain_3block's SIG_AMP → label_inside_body).
            horizontal_only=label_outward_justify,
            moves_out=slide_moves,
            avoid_bodies=label_eclipse_slides)
        if moved and before is not None:
            try:
                after = _hard_of(serialize(
                    geometry, parts, catalog, driven_power_nets=driven_power_nets,
                    destack_annotations=False, snap_wires=False))
            except Exception:
                after = None
            # Revert iff the slide RAISED the full lex tuple (any tier worse,
            # higher tiers dominating). Keeps only strict-improvement slides.
            if after is None or after > before:
                for lab, at, rot in snap:
                    lab.at, lab.rotation = at, rot
                del geometry.wires[base_wire_n:]
                if diag is not None:
                    diag.record(component="label_slide", subject="(sheet)",
                                decision="reverted", rule="slide_guard",
                                rationale=f"slide raised HARD {before}→{after}; reverted")
                # SR-985: the global revert threw the GOOD slides away with the
                # bad one (ecc83 shipped its 3-label heater stack because one
                # of nine stubs minted a lethal). Re-apply per label, keeping
                # each move only while the serialized tuple stays at-or-below
                # the pre-slide baseline — same keep-on-equal semantics as the
                # global guard, so a sheet where every slide is bad ends up
                # exactly reverted as before.
                if after is not None:
                    _kept = _greedy_keep_slides(
                        slide_moves, geometry,
                        lambda: _hard_of(serialize(
                            geometry, parts, catalog,
                            driven_power_nets=driven_power_nets,
                            destack_annotations=False, snap_wires=False)),
                        before, cap=_slide_salvage.cap(opts))  # SR-985 rung 2, SR-3535
                    _slide_salvage.note(diag, len(slide_moves), _slide_salvage.cap(opts))
                    if diag is not None and _kept:
                        diag.record(
                            component="label_slide", subject="(sheet)",
                            decision="salvaged", rule="slide_guard_greedy",
                            rationale=f"kept {_kept}/{len(slide_moves)} slides "
                                      f"after per-label re-score")
        if slide_moves and before is not None:   # SR-2461: off a foreign wire's path
            from .layer1_geometry.label_wire_crossing import repose_after_slide
            repose_after_slide(slide_moves, geometry, locc, label_pin_owner, pin_outward,
                               _hard_of, parts, catalog, driven_power_nets,
                               horizontal_only=label_outward_justify, diag=diag)


def _stage_label_slide(
    opts: _RunOptions,
    *,
    ref_bboxes,
    pin_tips,
    parts,
    catalog,
    geometry,
    circuit,
    net_render,
) -> tuple:
    """EXP-4 label slide, first half: build the placement-time occupancy (bodies, pin tips,
    annotations, power glyphs, other nets' wires and labels) that a per-pin net label may slide
    within, so a label emitted at its pin can move outward, with a same-net stub, off a
    neighbour's Reference/Value text.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- EXP-4: slide net labels off annotations -----------------------------
    # The dominant residual HARD on label-heavy fixtures (signal_bus_crossing)
    # is label_over_annotation: a per-pin net label emitted AT the pin lands on a
    # neighbour's Reference/Value text. A LOCAL label binds anywhere its anchor is
    # on a wire of its net, so slide the anchor outward (with a same-net stub) to a
    # pool-clear spot. Build a fresh occupancy that, unlike the power placer's,
    # INCLUDES the parts' default Reference/Value annotation boxes + the placed
    # power-symbol footprints + the wires, so the label dodges exactly what the
    # scorer flags. Run LAST (after power), and only MOVE a label that currently
    # collides — clear labels stay put, so passing fixtures don't churn.
    def _build_label_slide_occ() -> _Occupancy:
        """The EXP-4 label-slide occupancy, built fresh from the CURRENT
        geometry: bodies, pin tips, faithful titles, parts' default
        Reference/Value boxes, placed power glyphs, routed wires. Factored so
        the SR-192 convert-label slide rescue (which runs after the trunk→label
        convert sites, when this occupancy is stale) can rebuild it."""
        # SR-2230: the shared finish map — faithful titles, the parts' DEFAULT
        # Reference/Value boxes ("ann"), net-tagged rot-0 glyph boxes (same-net
        # glyphs exempt), no stubs. Historically the slide saw NO label it had
        # not already slid (it adds each as it places it), so a label sitting on
        # a not-yet-slid neighbour did not count as colliding and stayed put —
        # the rs485_node ``RS485_A``/``RS485_B`` label_over_label HARD. With
        # ``SLIDE_SEES_LABELS`` every label on the sheet is in the map from the
        # start (its own net exempt, so a label never dodges itself or a
        # same-net twin).
        from .finish_occupancy import (
            ALL_KINDS, build_finish_occupancy, default_annotation_boxes, rot0_glyph_box)
        return build_finish_occupancy(
            geometry, bodies=ref_bboxes, pin_tips=pin_tips,
            titles=_faithful_title_bboxes(parts, catalog, geometry),
            glyph_box=rot0_glyph_box, glyph_net=True, stubs=False,
            include=ALL_KINDS if SLIDE_SEES_LABELS else ALL_KINDS - {"label"},
            ann=[(None, bb) for _ref, bb in default_annotation_boxes(parts, catalog)])

    locc = _build_label_slide_occ() if geometry.labels else None

    # SR-107 fix 2: SCORER-faithful own-body bboxes for MIRRORED parts only.
    # The obstacle-pool parser deliberately ignores ``(mirror …)`` on
    # single-unit symbols (issue-SR-125 scoping comment in
    # obstacle_pool_parser), so a mirrored part's at-pin label — correctly
    # outward per the mirror-aware pin_outward_unit — can over-graze the
    # parser's UNMIRRORED body bbox while merely touching the true
    # (mirror-correct) one, and the parser's mis-located pins defeat the
    # structural_pin_label demotion → a scored label_inside_body HARD
    # (bjt_current_mirror Qref.B IREF, 2.83 mm²). Model the parser's bbox
    # (mirror stripped) so the slide trigger sees what the scorer scores.
    # Unmirrored parts are excluded on purpose: their at-pin over-grazes
    # are demoted to structural cosmetics (pin axis known to the parser),
    # so sliding them would be pure churn.
    label_own_body: dict[str, _BBox] = {}
    if geometry.labels:
        for ref, part in parts.items():
            if not getattr(part, "mirror", None):
                continue
            try:
                label_own_body[ref] = body_world_bbox(
                    replace(part, mirror=None), _lib_id(part), catalog)
            except Exception:
                continue

    # Power nets already driven by a power_out pin must NOT get a PWR_FLAG
    # (two power-outputs → ERC pin_to_pin conflict). Detect them from lib_symbols.
    po_by_ref: dict[str, set[str]] = {}
    for ref, part in parts.items():
        try:
            po_by_ref[ref] = _power_out_pads(catalog.block(_lib_id(part)))
        except Exception:
            po_by_ref[ref] = set()
    # #131: a drawn net's rail glyph is driven too — the floating-pin repair now
    # joins every member to the glyph, power_out pin included.
    driven_power_nets: set[str] = set()
    for net in circuit.nets:
        if net_render.get(net.name) in ("power", "template", "wire") and any(
            pad in po_by_ref.get(r, ()) for r, pad in net.nodes
        ):
            driven_power_nets.add(net.name)

    # SR-319: completeness-driven flag decision, keyed on the actual KiCad pin
    # electrical types (not the fixed rail-name table that ``net_render`` uses).
    # ``pwr_flag_need`` = nets with ≥1 power_in and 0 power_out (or forced via
    # NetSpec.pwr_flag) — externally-supplied rails (USB VBUS, a ferrite-isolated
    # analog supply) that ``power_symbol_for`` doesn't recognise as a rail, so they
    # never entered the power-render path and got no driver flag. We inject a
    # standalone PWR_FLAG for each (below, once geometry + occupancy exist).
    # ``pwr_flag_suppress`` (NetSpec.pwr_flag=False) must never get an auto-flag;
    # fold it into ``driven_power_nets`` (both mean "withhold the auto-flag") so
    # every serialize / _place_flags call already threading that set honours it.
    def _pin_type_of(_ref: str, _pad: str) -> Optional[str]:
        _p = parts.get(_ref)
        if _p is None:
            return None
        try:
            return catalog.pin_type(_lib_id(_p), _pad)
        except Exception:
            return None
    _pwr_flag_decision = classify_pwr_flag_nets(circuit.nets, _pin_type_of)
    pwr_flag_need: frozenset[str] = _pwr_flag_decision.need
    driven_power_nets |= set(_pwr_flag_decision.suppress)
    return (
        _build_label_slide_occ,
        locc,
        label_own_body,
        driven_power_nets,
        pwr_flag_need,
    )
