"""_run_once actor stages that REFINE the finished sheet: EXP-B legibility refinement, the
pierce-aware power-glyph rotation, the power-glyph and label refine, the S3 de-rake / un-cross
conversion, and the final legibility score. Each is extracted verbatim from _run_once and reads
its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

from ..sch.boundary_score import score_pool
from ..sch.geometry import body_world_bbox
from ._util import _lib_id
from .declared_motif_check import note_declared_motifs
from .glue_occupancy import _to_pool
from .glue_options import _RunOptions
from .ir import LabelGlyph
from .layer0_invariants import legibility_score
from .layer0_invariants.legibility import whitespace_penalty
from .occupancy import rotation_for_label_outward as _rotation_for_label_outward

#: SR-3516 A/B switch. ``True``: the de-rake conversion adds no pin label where the
#: net's name already stands on that pin. ``port_labels`` runs before the
#: conversion and may have put the net's port name on a wire end that is a pin;
#: the conversion then drew the same name a second time on top of it
#: (tps61088 BOOT at C4, tps546c25 PHASE at C12). ``False``: the behaviour before.
ONE_NAME_PER_PIN = True


def _named_at(labels, net: str, xy) -> bool:
    """True when a label of ``net`` is already written at ``xy`` (the serializer's
    ``%.4f``)."""
    key = (f"{xy[0]:.4f}", f"{xy[1]:.4f}")
    return any(lab.net == net and (f"{lab.at[0]:.4f}", f"{lab.at[1]:.4f}") == key
               for lab in labels)


def _stage_legibility_score(
    opts: _RunOptions,
    *,
    ref_bboxes,
    ref_nets,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    part_sub,
    pin_tips,
    _l2_engaged,
    _l2_tried,
    _l2_fired,
    circuit=None,
) -> tuple:
    """Step 2 legibility: the whitespace penalties (global and net-aware), the Layer-0 legibility
    score and the production boundary score of the final geometry, and the pinned-pose report.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    do_score = opts.do_score
    # --- Step 2: legibility (net-aware whitespace now works — ref-tagged) ----
    bodies = list(ref_bboxes.items())
    whitespace_global = whitespace_penalty(bodies, None)
    whitespace_netaware = whitespace_penalty(bodies, ref_nets)

    score = None
    legibility = None
    if do_score:
        # Report the HONEST score. The light `_to_pool` omits net labels, power
        # glyphs and pin-NAME text, so the reported res.score / res.legibility read
        # ~(0,0,0,0) soft/cosmetic — blind to exactly the kinds that make up the gap
        # to gold (res.legibility reported 0.0). Any agent, MCP tool, or scorecard
        # reading the RunResult trusts those. The pipeline's internal decision gates
        # were already honest (legibility_refine + the wire-hygiene gates score the
        # serialized pool); this makes the REPORTED signal match the artifact that
        # ships. Built in memory via build_pool_from_geometry — byte-identical to
        # serialize->build_pool_from_sch (test_pool_from_geometry), no serialize
        # round-trip. Snapshot/restore power syms because build_pool_from_geometry
        # runs _joint_relocate_boxed_ics (mutates sym_at/stub) — keep res.geometry
        # pristine (serialize re-applies the relocation). Falls back to the light
        # pool only if the in-memory build throws, so the run never crashes.
        try:
            from ..sch.obstacle_pool_from_geometry import (
                build_pool_from_geometry as _bpfg)
            from .layer1_geometry.flag_riders import restore_glyphs, snap_glyphs
            _snap = snap_glyphs(geometry)
            try:
                pool = _bpfg(geometry, parts, catalog,
                             driven_power_nets=driven_power_nets)
            finally:
                restore_glyphs(_snap)
            score = score_pool(pool, detect_net_merge=True)
        except Exception:    # never crash the run on a pool-build hiccup
            pool = _to_pool(ref_bboxes, geometry, part_sub, pin_tips)
            score = score_pool(pool)
        legibility = legibility_score(score, pool, ref_nets)

    # SR-324: assemble the Layer-2 engagement report (diagnostic-only). A ref is
    # "generic fallback" when NO engaged motif claimed it — the one-net-label-
    # per-pin signature an MCP consumer previously had to infer from the render.
    _l2_owned: set[str] = set()
    for _e in _l2_engaged:
        _l2_owned |= set(_e["owns_refs"])
    layer2 = {
        "engaged": _l2_engaged,
        "fell_back_to_generic": sorted(r for r in parts if r not in _l2_owned),
        "recognizers_tried": _l2_tried,
        "recognizers_fired": _l2_fired,
    }
    if circuit is not None:
        # Report-only motif audit (#191/#197/#198): wrong, partial or opaque claims.
        from .motif_audit import audit_layer2
        try:
            layer2["audit"] = audit_layer2(circuit, catalog, _l2_engaged)
        except Exception as exc:   # never crash the run on a diagnostic
            layer2["audit"] = {"ok": None, "error": f"{type(exc).__name__}: {exc}"}
        note_declared_motifs(layer2, circuit, _l2_engaged)           # #365 Stage 1
    return (
        whitespace_global,
        whitespace_netaware,
        score,
        legibility,
        layer2,
    )


def _stage_derake_uncross(
    opts: _RunOptions,
    *,
    circuit,
    pin_tips,
    ref_bboxes,
    geometry,
    catalog,
    parts,
    spec,
    driven_power_nets,
    pin_xy,
    pin_outward,
    _lab_justify,
    net_render,
    convert_label_owner,
    _convert_label_refs,
    diag,
):
    """S3 de-rake / un-cross (opt-in): convert a wire net whose trunk rakes a foreign pin stub, or
    crosses another net's wire, into per-pin net-name labels, greedily and gated on the
    serialized diagnosis and the netlist partition.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    derake_uncross = opts.derake_uncross
    derake_body_ride = opts.derake_body_ride
    # --- OPT-IN (S3): de-rake / un-cross the two LETHAL wire kinds (LAST actor) --
    # A wire net whose trunk RAKES a foreign IC pin stub (wire_over_pin_stub) or
    # CROSSES a different net's wire that the default L3 pass left
    # (inter_net_wire_crossing) is converted to per-pin net-name LABELS
    # (connect-by-name → the trunk is dropped → its rake/crossing vanishes). Runs
    # HERE, after EVERY geometry+label actor, so the gate scores the TRUE final
    # frame (invariant 1). Gate (diagnose lens, tier_lex semantics): accept iff the
    # targeted LETHAL count strictly drops AND the (lethal,hard,soft) tier tuple
    # does not rise AND the in-process netlist partition is unchanged; else revert.
    # Byte-safe: default OFF ⇒ block skipped ⇒ committed goldens byte-identical.
    if derake_uncross or derake_body_ride:
        import tempfile
        from pathlib import Path
        from .serialize import serialize_to_file as _ser_du
        from .verification.corpus_render import diagnose as _diag_du
        from .layer1_geometry.wire_cleanup import (
            raking_wire_nets as _raking, pierced_trunk_nets as _pierced,
            body_riding_nets as _body_ride, _pin_stub_seg as _stub_seg)
        from .layer1_geometry.crossing_wire_first import last_resort_entry as _last_resort_entry
        from .layer1_geometry.wire_hygiene import detect_wire_hygiene as _hyg_du
        from .verification.netlist import (
            emitted_netlist_inprocess as _emit_nl_du, _partition as _part_du,
            _drop_pseudo as _drop_du)

        _net_pins_du, _foreign_stubs_du, _partition_du, _score_du = _stage_derake_diagnosis(
            opts,
            circuit=circuit,
            pin_tips=pin_tips,
            ref_bboxes=ref_bboxes,
            _stub_seg=_stub_seg,
            geometry=geometry,
            catalog=catalog,
            parts=parts,
            _part_du=_part_du,
            _drop_du=_drop_du,
            _emit_nl_du=_emit_nl_du,
            spec=spec,
            tempfile=tempfile,
            Path=Path,
            _ser_du=_ser_du,
            driven_power_nets=driven_power_nets,
            _diag_du=_diag_du,
            _hyg_du=_hyg_du,
        )

        _du_added, _convert_du, _eligible_du = _stage_derake_convert(
            opts,
            geometry=geometry,
            _net_pins_du=_net_pins_du,
            pin_xy=pin_xy,
            pin_outward=pin_outward,
            _lab_justify=_lab_justify,
            net_render=net_render,
        )

        def _greedy_du(rule: str, cand_fn, idx: int, *,
                       component: str = "derake_uncross",
                       lethal_strict: bool = True) -> None:
            """idx: position of the targeted count in _score_du (1=rake, 2=cross,
            3=wire_on_body). ``lethal_strict`` (rake/cross): the conversion must ALSO
            strictly drop the diagnose lethal count — rejects swapping a rake/crossing
            for a net_merge (also a lethal). For ``wire_on_body`` (SR-325) that check is
            OFF: the kind is invisible to the diagnose lex (it lives at idx 3, measured
            off detect_wire_hygiene), so a genuine body-ride clear never moves the
            diagnose lethal count; the tier-no-rise + netlist guards below still reject
            trading a body-ride for a net_merge (a lethal rise) or any other tier."""
            _tried: set = set()
            _base = _partition_du()
            for _ in range(12):    # bounded greedy convert-rescore
                _cands = {n: c for n, c in cand_fn().items()
                          if n in _eligible_du and n not in _tried}
                if not _cands:
                    break
                _target = max(sorted(_cands), key=_cands.get)  # most-affecting; NAME tie-break
                _tried.add(_target)
                _snap_w = list(geometry.wires)
                _snap_l = list(geometry.labels)
                _pre = _score_du()
                if not _convert_du(_target):
                    continue
                _post = _score_du()
                # targeted count strictly drops + tier tuple no-rise + netlist whole.
                _accept = (_post[idx] < _pre[idx]
                           and tuple(_post[0][:3]) <= tuple(_pre[0][:3])
                           and _partition_du() == _base)
                if lethal_strict:
                    _accept = _accept and _post[0][0] < _pre[0][0]
                if _accept:
                    # SR-192: accepted conversion — enroll the labels in the
                    # owner ledger so the convert-label slide rescue can move them.
                    for _lab_a, _r_a, _pad_a in _du_added:
                        convert_label_owner[id(_lab_a)] = (_r_a, _pad_a)
                        _convert_label_refs.append(_lab_a)
                    # SR-3166: this conversion is a label standing in for a wire too.
                    geometry.label_last_resort[_target] = _last_resort_entry(
                        (), (), opts.open_lanes is not None, stage="derake", cause=rule,
                        pins=len(_du_added))
                    if diag is not None:
                        diag.record(component=component, subject=_target,
                                    decision="cleaned", rule=rule,
                                    rationale=f"net {_target} trunk -> pin labels; "
                                              f"{rule} {_pre[idx]}->{_post[idx]} "
                                              f"lex {_pre[0]}->{_post[0]}")
                else:
                    geometry.wires[:] = _snap_w
                    geometry.labels[:] = _snap_l
                    if diag is not None:
                        diag.record(component=component, subject=_target,
                                    decision="reverted", rule=f"{rule}_guard",
                                    rationale=f"net {_target} conversion did not drop "
                                              f"{rule} / raised a tier / split the netlist "
                                              f"({_pre[0]}->{_post[0]}); reverted")

        if derake_uncross:
            _greedy_du("wire_over_pin_stub",
                       lambda: _raking(geometry, _foreign_stubs_du), 1)
            _greedy_du("inter_net_wire_crossing",
                       lambda: _pierced(geometry, eligible=_eligible_du, min_crossings=1), 2)
        if derake_body_ride:
            # SR-325 — the SAME convert/rescore machinery targeting wire_on_body (a wire
            # trunk riding a foreign body edge). All bodies (ref_bboxes) are the same set
            # the detect_wire_hygiene gate sees. lethal_strict OFF (wire_on_body is not
            # in the diagnose lex); the tier-no-rise + netlist guards still apply.
            _bodies_du = [(ref, bb) for ref, bb in ref_bboxes.items() if bb is not None]
            _greedy_du("wire_on_body",
                       lambda: _body_ride(geometry, _bodies_du), 3,
                       component="derake_body_ride", lethal_strict=False)


def _stage_derake_convert(
    opts: _RunOptions,
    *,
    geometry,
    _net_pins_du,
    pin_xy,
    pin_outward,
    _lab_justify,
    net_render,
) -> tuple:
    """S3 conversion: the closure that turns one wire net into per-pin net-name labels (recording
    what it added, for the SR-192 stretch), and the set of nets eligible for it (every net still
    rendered as a wire).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _du_added: list = []   # (lab, ref, pad) of the LAST conversion (SR-192 ledger)

    def _convert_du(net: str) -> bool:
        _removed = [w for w in geometry.wires if w.net == net]
        _du_added.clear()
        if not _removed:
            return False
        geometry.wires[:] = [w for w in geometry.wires if w.net != net]
        for (_r, _pad) in _net_pins_du.get(net, ()):   # sorted → byte-deterministic
            _xy = pin_xy(_r, _pad)
            if _xy is None:
                continue
            if ONE_NAME_PER_PIN and _named_at(geometry.labels, net, _xy):
                continue   # SR-3516: the name is on this pin already
            _ow_du = pin_outward(_r, _pad)
            _lab_du = LabelGlyph(
                at=_xy, net=net,
                rotation=float(_rotation_for_label_outward(_ow_du)),
                justify=_lab_justify(_ow_du))
            geometry.labels.append(_lab_du)
            _du_added.append((_lab_du, _r, _pad))
        return True

    _eligible_du = {n for n, r in net_render.items() if r == "wire"}
    return _du_added, _convert_du, _eligible_du


def _stage_derake_diagnosis(
    opts: _RunOptions,
    *,
    circuit,
    pin_tips,
    ref_bboxes,
    _stub_seg,
    geometry,
    catalog,
    parts,
    _part_du,
    _drop_du,
    _emit_nl_du,
    spec,
    tempfile,
    Path,
    _ser_du,
    driven_power_nets,
    _diag_du,
    _hyg_du,
) -> tuple:
    """S3 setup: each net's pins, the pin count per part, the foreign pin stubs a trunk may rake,
    and the two measurements every conversion is gated on: the emitted netlist partition and the
    serialized diagnosis score.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _net_pins_du = {n.name: sorted({(r, pad) for r, pad in n.nodes})
                    for n in circuit.nets}
    _pin_ct_du: dict[str, int] = {}
    for (_r, _p) in pin_tips:
        _pin_ct_du[_r] = _pin_ct_du.get(_r, 0) + 1
    _foreign_stubs_du: list = []
    for (_r, _p), _tip in pin_tips.items():
        if _pin_ct_du.get(_r, 0) < 3:      # scorer registers PIN_STUB only for ≥3-pin parts
            continue
        _bb = ref_bboxes.get(_r)
        if _bb is None:
            continue
        _st = _stub_seg(_tip, _bb)
        if _st is not None:
            _foreign_stubs_du.append((_tip, _st))

    class _NLShimDU:
        __slots__ = ("geometry", "catalog", "parts")

    def _partition_du() -> frozenset:
        _sh = _NLShimDU()
        _sh.geometry = geometry; _sh.catalog = catalog; _sh.parts = parts
        return _part_du(_drop_du(_emit_nl_du(_sh, spec)))

    def _score_du() -> tuple:
        """(lex4, rake, cross, wire_on_body) on the FINAL serialized frame. The
        first three are the diagnose lens (the full superset detector set the floor
        consults; invariant 1). ``wire_on_body`` (SR-325, idx 3) is NEVER emitted by
        the boundary scorer (its 0.3 mm-inset interior test misses the edge-ride), so
        it is measured off the SAME serialized file via ``detect_wire_hygiene`` — the
        faithful edge-ride detector the ``derake_body_ride`` gate targets."""
        with tempfile.TemporaryDirectory() as _td:
            _out = Path(_td) / "cand.kicad_sch"
            _ser_du(geometry, parts, catalog, _out, paper="A4",
                    hide_placeholder_pin_numbers=True,
                    driven_power_nets=driven_power_nets)
            _d = _diag_du(_out, circuit, ink_overlaps=False)  # SR-1534-SR-1536 emit frame pinned
            _won = 0
            try:
                _won = getattr(_hyg_du(_out), "wire_on_body", 0)
            except Exception:
                _won = 0
        _lex = tuple(_d["lex"])
        _rk = sum(1 for v in _d["violations"] if v["kind"] == "wire_over_pin_stub")
        _cx = sum(1 for v in _d["violations"] if v["kind"] == "inter_net_wire_crossing")
        return (_lex, _rk, _cx, _won)
    return _net_pins_du, _foreign_stubs_du, _partition_du, _score_du


# SR-2871: the most SOFT a pierce clear may spend per HARD it drops (see _s1_tiers_hold).
# Measured on the 101-fixture corpus selection sweep (every candidate build that reaches
# this guard, 17 fixtures): the only HARD-for-SOFT trades are +1 SOFT for -1 HARD
# (tps61235 under the forced {label_outward_justify, power_glyph_avoid_pierce} pair) and
# +1 SOFT for -4 HARD (a tps546c23 candidate). 1 admits both and refuses an unmeasured
# clear that spends several SOFTs on one pierce.
_S1_SOFT_PER_HARD = 1


def _s1_tiers_hold(base_lex, new_lex) -> bool:
    """The S1 (pierce, non-LETHAL objective) emit guard's tier test on the emitted
    (lethal, hard, soft) diagnose lex.

    It used to forbid any HARD or SOFT rise. On tps61235 under
    ``{label_outward_justify, power_glyph_avoid_pierce}`` that turned down a clear
    of the HARD ``wire_through_own_power_body`` on SW because it cost one SOFT:
    (0,1,2,…) -> (0,0,3,…) reverted, while the same move on a build whose base
    SOFT was already 3 passed. The verdict hung on an unrelated count (SR-2871).
    Lexicographic now, as the LETHAL-objective branch is: LETHAL may not rise; a
    HARD drop may buy SOFT, at most ``_S1_SOFT_PER_HARD`` per HARD dropped; with HARD
    held SOFT may not rise.
    """
    if len(new_lex) < 3 or len(base_lex) < 3:
        return False
    if tuple(new_lex[:3]) > tuple(base_lex[:3]):
        return False
    if new_lex[0] < base_lex[0]:
        return True
    return new_lex[2] - base_lex[2] <= _S1_SOFT_PER_HARD * (base_lex[1] - new_lex[1])


def _stage_glyph_label_refine(
    opts: _RunOptions,
    *,
    power_glyph_refine,
    power_glyph_avoid_pierce,
    connector_ic_owned,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    diag,
    ref_bboxes,
    pin_tips,
    pin_xy,
):
    """Power-glyph and label refine (opt-in, honest-cost-gated), after every wire actor so each
    move is scored on the true final geometry: relocate power glyphs on their own stub-candidate
    grid and re-orient net labels and glyphs to clear same-net overlaps and structural pin
    labels.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    power_glyph_destack = opts.power_glyph_destack
    power_glyph_avoid_body_overlap = opts.power_glyph_avoid_body_overlap
    legibility_weights = opts.legibility_weights
    # --- GENUINE LAST actor: power-glyph + label refine (opt-in, honest-cost-gated) ---
    # Runs AFTER every wire actor above so its per-move gate scores the TRUE final
    # geometry (nothing downstream can perturb its relocated stubs → the SR-183 fix).
    # Relocates power glyphs on their own _pwr_stub_candidates grid + re-orients net
    # labels / power glyphs to clear same_net_power_symbol_overlap / structural_pin_
    # label / raw:power×label, gated lethal/HARD-held + SOFT-not-rising + honest-cost
    # strictly drops. Default OFF — too slow for the default path (full score per
    # candidate) AND not enrolled by any golden/selector ⇒ byte-identical there.
    if (power_glyph_refine or power_glyph_avoid_pierce or power_glyph_destack
            or power_glyph_avoid_body_overlap):
        from .layer1_geometry.power_glyph_refine import refine_power_glyphs
        # connector_ic_compact auto-enables this pass to spread the bunched GND
        # glyphs its compaction creates (dense_anchor_cluster). On the merged tree
        # the cost-descent's per-candidate gate is BLIND to own-pierce unless the
        # S1 objective is active, so after glyph_pierce_refine already cleaned the
        # pierces a cost-optimal rotation can spin a glyph body back onto its own
        # stub (measured on the motif-library reconciliation: ams1117 ON-floor
        # (0,0)→(0,2), same_net_doubled_wire →(0,5), tlv70033 →(0,4)). Give this
        # path the per-candidate pierce guard (avoid_own_pierce) — but NOT the S1
        # wholesale emit-frame revert (_emit_guard below), which requires the
        # pierce to STRICTLY drop and would throw away the beneficial stack-spread
        # (pierce is already ~0 here). The per-candidate guard alone keeps
        # own-pierce from rising while the descent still clears the stack HARD.
        _refine_avoid_pierce = power_glyph_avoid_pierce or bool(connector_ic_owned)
        # S1/SR-280 final-serialized-frame guard (invariant #1): refine_power_glyphs'
        # per-move gate scores the IN-MEMORY pool, but serialize_to_file then applies
        # relocate_crossing_stubs + centering, which can perturb the glyphs it moved so
        # the EMITTED frame diverges (measured: tps546c23 traded the pierce for a lethal,
        # max38641's pierce rose). So for the safety levers, gate on the TRUE emitted
        # frame: snapshot the mutated fields, run the descent, re-emit; REVERT wholesale
        # unless the serialized objective vector (stack, pierce) — each slot active only
        # under its flag — strictly drops with no slot rising and no (lethal, hard,
        # soft) tier rise. Worst case it no-ops — never regresses the artifact.
        _emit_guard = (power_glyph_avoid_pierce or power_glyph_destack
                       or power_glyph_avoid_body_overlap)
        # Both destack (inter_net_power_symbol_overlap) and body-overlap
        # (power_glyph_on_body, SR-325) are LETHAL-tier objectives; they share the
        # kind-honest lethal-subtraction + per-tier-lexicographic acceptance.
        _lethal_obj = power_glyph_destack or power_glyph_avoid_body_overlap

        _emit_obj_lex = _stage_emit_obj_lex_scorer(
            opts,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            circuit=circuit,
            power_glyph_avoid_pierce=power_glyph_avoid_pierce,
            _lethal_obj=_lethal_obj,
        )

        if _emit_guard:
            _snap_ps = [(ps, ps.sym_at, list(ps.stub), ps.rotation,
                         ps.flag_at, list(ps.flag_stub))    # SR-2815: a carried flag too
                        for ps in geometry.power_symbols]
            _snap_lb = [(lb, lb.rotation) for lb in geometry.labels]
            try:
                _base_o, _base_lex, _base_vis, _base_raw = _emit_obj_lex()
            except Exception:
                _base_o, _base_lex, _base_vis, _base_raw = None, None, None, None
        rep_pg = refine_power_glyphs(
            geometry, parts, catalog, driven_power_nets=driven_power_nets,
            weights=legibility_weights, avoid_own_pierce=_refine_avoid_pierce,
            avoid_inter_net_stack=power_glyph_destack,
            avoid_body_overlap=power_glyph_avoid_body_overlap,
            diag=diag)
        if _emit_guard and _base_o is not None:
            try:
                _new_o, _new_lex, _new_vis, _new_raw = _emit_obj_lex()
            except Exception:
                # measurement failed → treat as no-win
                _new_o, _new_lex, _new_vis, _new_raw = (
                    _base_o, _base_lex, _base_vis, _base_raw)
            _common = (
                all(n <= b for n, b in zip(_new_o, _base_o))  # no active counter rises
                and _new_o != _base_o                # ≥1 active counter strictly drops
                and len(_new_lex) >= 3 and len(_base_lex) >= 3
                and _new_lex[0] <= _base_lex[0]      # (non-objective) lethal not risen
                and all(nv <= bv                     # faithful visual short not risen
                        for nv, bv in zip(_new_vis, _base_vis)))
            if _lethal_obj:
                # A LETHAL-tier objective (destack / SR-325 body-overlap), so the
                # per-tier lexicographic philosophy applies (user decision 2026-06-29:
                # a lower-tier rise bought by a higher-tier drop is ALLOWED): require
                # the RAW emitted (lethal, hard, soft) tuple to be lexicographically
                # no worse. MEASURED on tigard (A1, 92 parts): the destack descent
                # clears all 4 lethal stacks for +3 HARD — (4,26,80)→(0,29,71) — a
                # clear win the flat "hard never rises" rule wrongly reverted. The
                # kind-honest slot above still blocks lethal-for-lethal identity swaps,
                # and the rescue's own _override_holds remains the outer adoption gate.
                _improved = _common and _new_raw[:3] <= _base_raw[:3]
            else:
                _improved = _common and _s1_tiers_hold(_base_lex, _new_lex)
            if not _improved:
                for ps, sa, st, rot, fa, fs in _snap_ps:
                    ps.sym_at, ps.stub, ps.rotation = sa, st, rot
                    ps.flag_at, ps.flag_stub = fa, fs
                for lb, rot in _snap_lb:
                    lb.rotation = rot
                if diag is not None:
                    diag.record(
                        component="power_glyph_refine", subject="(sheet)",
                        decision="glyph_guard_reverted", rule="final_frame_no_win",
                        rationale=(f"emitted (stack,pierce,body) {_base_o}->{_new_o} lex "
                                   f"{_base_lex}->{_new_lex}; reverted"))
            elif diag is not None:
                diag.record(
                    component="power_glyph_refine", subject="(sheet)",
                    decision="glyph_guard_cleared", rule="final_frame_gated",
                    rationale=(f"emitted (stack,pierce,body) {_base_o}->{_new_o} lex "
                               f"{_base_lex}->{_new_lex}"))
        if rep_pg.get("n_accepted") and diag is not None:
            diag.record(component="power_glyph_refine", subject="(sheet)",
                        decision="refined", rule="honest_cost_descent",
                        rationale=(f"{rep_pg['n_accepted']} move(s); cost "
                                   f"{rep_pg['cost_before']:.2f}->{rep_pg['cost_after']:.2f} "
                                   f"lex {rep_pg['lex_before']}->{rep_pg['lex_after']}"))
        # Power glyphs / labels moved; refresh body bboxes + pin tips so the final
        # score pool (below) is built from the post-refine geometry.
        for ref, part in parts.items():
            try:
                ref_bboxes[ref] = body_world_bbox(part, _lib_id(part), catalog)
            except Exception:
                pass
        for (ref, pad) in list(pin_tips.keys()):
            p = pin_xy(ref, pad)
            if p is not None:
                pin_tips[(ref, pad)] = p


def _stage_emit_obj_lex_scorer(
    opts: _RunOptions,
    *,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    power_glyph_avoid_pierce,
    _lethal_obj,
):
    """Build the refine's emit-faithful objective: a closure that serializes the current geometry
    the way the ship path does and returns its lex (lethal-first when the de-stack /
    body-overlap levers ask for it), so each glyph move is judged on what will actually be
    emitted.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    power_glyph_destack = opts.power_glyph_destack
    power_glyph_avoid_body_overlap = opts.power_glyph_avoid_body_overlap
    def _emit_obj_lex():
        """((stack, pierce, body) counts, full (lethal,hard,soft,cosmetic) lex) of
        the TRUE emitted frame — serialize a DEEPCOPY (serialize mutates geometry
        via relocate_crossing_stubs/centering) then diagnose (all detectors ON).
        Slots gated off their flags so an inactive objective can never block
        (or excuse) a revert. KIND-HONEST lethal slot (mirrors the descent
        gate): the stack / body kinds are themselves LETHAL in diagnose, so when
        their lever is on they are excluded from the lethal count — the tier guard
        then rejects trading one for any OTHER lethal instead of calling the swap
        a wash. Pierce keeps the shipped S1 semantics (HARD slot compared
        inclusive) — unchanged behavior for the existing rescue rung."""
        import copy as _copy
        import tempfile as _tf
        from pathlib import Path as _P
        from .serialize import serialize_to_file as _ser
        from .verification.corpus_render import diagnose as _diag
        with _tf.TemporaryDirectory() as _td:
            _out = _P(_td) / "g.kicad_sch"
            # paper="auto" (measured on tigard, an A1 board): the guard's job is
            # the TRUE emitted frame, and production emits at auto paper (SR-287).
            # A hardcoded A4 lens crops any board bigger than A4, so the diagnose
            # tiers drown in *_outside_sheet churn — tigard's descent cleared all
            # 4 stacks in-memory yet the guard read "hard 238->248" (off-sheet
            # noise) and reverted the win. auto resolves to A4 whenever the
            # content fits ⇒ byte-identical guard verdicts on every fits-A4 board.
            _ser(_copy.deepcopy(geometry), dict(parts), catalog, _out,
                 paper="auto", hide_placeholder_pin_numbers=True,
                 driven_power_nets=driven_power_nets)
            _d = _diag(_out, circuit, ink_overlaps=False)  # SR-1534-SR-1536 emit frame pinned
        _kinds = [v.get("kind") for v in _d.get("violations", [])]
        _s = (sum(1 for k in _kinds if k == "inter_net_power_symbol_overlap")
              if power_glyph_destack else 0)
        _p = (sum(1 for k in _kinds if k == "wire_through_own_power_body")
              if power_glyph_avoid_pierce else 0)
        _b = (sum(1 for k in _kinds if k == "power_glyph_on_body")
              if power_glyph_avoid_body_overlap else 0)
        _raw = tuple(_d.get("lex", ()))
        _lex = _raw
        _vis = (0, 0)
        if _lethal_obj and len(_lex) >= 1:
            _lex = (_lex[0] - _s - _b,) + _lex[1:]
            # FAITHFUL visual-short counts (the _serialized_visual /
            # _override_holds lens — detect_overlay_short WITHOUT
            # detect_glyph_pierce). MEASURED gap on four_sided_chip: with
            # detect_glyph_pierce ON, the classifier files a FOREIGN wire
            # through a glyph body as HARD wire_through_own_power_body, so the
            # diagnose lex above cannot see the LETHAL wire_over_power_glyph
            # the selector's monotone guard vetoes. Measure it here so a
            # descent result that clears the stack by parking a glyph under a
            # foreign wire is REVERTED, not shipped-and-vetoed downstream.
            from ..sch.boundary_score import (
                score_schematic as _ss, visual_short_counts as _vsc)
            with _tf.TemporaryDirectory() as _td2:
                _out2 = _P(_td2) / "v.kicad_sch"
                _ser(_copy.deepcopy(geometry), dict(parts), catalog, _out2,
                     driven_power_nets=driven_power_nets)
                _vis = _vsc(_ss(_out2, spec=circuit, detect_net_merge=True,
                                detect_overlay_short=True,
                                # SR-1534-SR-1536 emit frame pinned, see
                                # _ship_frame_lex_cost (+ SR-1559 text eclipse)
                                detect_ink_overlaps=False,
                                detect_text_eclipse=False,
                                detect_unconnected_wire_endpoints=False))  # SR-2156 emit frame
        return (_s, _p, _b), _lex, _vis, _raw
    return _emit_obj_lex


def _stage_power_glyph_pierce(
    opts: _RunOptions,
    *,
    geometry,
    parts,
    catalog,
    circuit,
    diag,
    driven_power_nets,
    pin_xy=None,
    pin_outward=None,
    _lab_justify=None,
    net_render=None,
    wire_first=None,
) -> tuple:
    """Emit-faithful, pierce-aware power-glyph rotation (default ON): re-face each lateral-pin
    power glyph toward its pin so its own stub stops cutting the glyph body, gated on the fully
    serialized emit. The four pin/label arguments are the next stage's (L3), which the gate
    dry-runs to count the crossings the sheet ships with (SR-2857).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    glyph_pierce_refine = opts.glyph_pierce_refine
    # --- LAST geometry actor (default-on): emit-faithful pierce-aware power-glyph
    # rotation (item ①). Re-face each lateral-pin power glyph toward its pin so its
    # own stub stops cutting the triangle body (wire_through_own_power_body — "a
    # power/ground flag on a wire"). GATED on the FULLY-SERIALIZED emit, so a
    # re-face that cascades into the serializer's flag/annotation re-placement (the
    # four_sided wire_on_body + annotation_over_annotation) is rejected — a
    # mid-pipeline pool can't see those. Runs HERE, after the flag de-stack + port
    # labels, so the gate scores the final artifact. SKIPPED during selection
    # candidate scoring (glyph_pierce_refine=False) → the pick never drifts.
    if glyph_pierce_refine:
        from .layer1_geometry.power_glyph_refine import refine_glyph_pierce

        def _settle() -> None:
            """SR-2857: the L3 crossing-trunk conversion the next stage runs, on the
            geometry as it stands (the pass's gate restores it) — no ledger, no
            diagnostics."""
            from .glue_stages_labels import _stage_trunk_to_label
            _kept = dict(geometry.label_last_resort)   # SR-3245: a dry run records nothing
            _stage_trunk_to_label(
                opts, circuit=circuit, geometry=geometry, parts=parts, catalog=catalog,
                driven_power_nets=driven_power_nets, pin_xy=pin_xy,
                pin_outward=pin_outward, _lab_justify=_lab_justify,
                net_render=net_render, convert_label_owner={},
                _convert_label_refs=[], diag=None, wire_first=wire_first)
            geometry.label_last_resort = _kept

        rep_gp = refine_glyph_pierce(
            geometry, parts, catalog, spec=circuit, diag=diag,
            driven_power_nets=driven_power_nets,
            settle=_settle if net_render is not None else None)
        if rep_gp.get("n_cleared") and diag is not None:
            diag.record(component="glyph_pierce_refine", subject="(sheet)",
                        decision="refined", rule="face_pin_emit_gated",
                        rationale=f"{rep_gp['n_cleared']} glyph(s) re-faced (pierce↓)")
        # SR-1991: a glyph still drawn on another net's label here is one the label
        # slide could not get out from under — move the glyph. Same gate, same
        # switch: no such glyph ⇒ nothing is scored and nothing moves.
        from .layer1_geometry.glyph_off_label import refine_glyph_off_label
        refine_glyph_off_label(geometry, parts, catalog, spec=circuit, diag=diag,
                               driven_power_nets=driven_power_nets)

    # SR-192 S0 enrollment: owner ledger for CONVERT-PATH labels (L3 crossing-
    # trunk + S3 derake/uncross below). Those sites create pin-anchored labels
    # AFTER the EXP-4 slide pass has run, so without an owner entry nothing can
    # slide one off a foreign body (signal_chain_3block's SIG_AMP: the justify
    # flip pushes the convert label into the Cadc cap body — label_inside_body
    # HARD). Registered on ACCEPTED conversions only; the ref list keeps strong
    # references so a reverted glyph's recycled id() can never alias a live
    # ledger entry. Consumed by the lever-gated slide rescue after the convert
    # sites; pure bookkeeping on the default path (no geometry effect).
    convert_label_owner: dict[int, tuple[str, str]] = {}
    _convert_label_refs: list = []
    return convert_label_owner, _convert_label_refs



def _stage_legibility_refine(
    opts: _RunOptions,
    *,
    geometry,
    parts,
    catalog,
    circuit,
    driven_power_nets,
    bypass_owned,
    comb_caps,
    lane_owned,
    _user_posed,
    mcr_owned,
    align,
    diag,
    ref_bboxes,
    pin_tips,
    pin_xy,
):
    """EXP-B legibility refinement (opt-in, score-gated): nudge decoupling caps to lower the
    area-weighted legibility cost, enforcing clearance from the IC body and spreading crowded
    cap fans, each nudge gated.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    legibility_refine = opts.legibility_refine
    legibility_weights = opts.legibility_weights
    refine_cap_clearance_mm = opts.refine_cap_clearance_mm
    refine_spread_mm = opts.refine_spread_mm
    cap_caption_decrowd = opts.cap_caption_decrowd
    # --- EXP-B: legibility-refinement pass (opt-in, score-gated) -------------
    # The LAST actor (after placement/pack/templates/decoupler-spread/power/
    # label-slide/crossing-reroute), so it can't cascade. It nudges decoupling
    # caps to lower area_weighted_legibility_cost, trading HPWL for legibility:
    # enforce min-clearance from the IC body (stop flush caps + straddling
    # wires) and spread crowded cap fans. Each nudge is gated on a REAL
    # serialize+score: accept iff cost strictly drops AND lethal/HARD do not
    # rise (flat-lex SOFT/COSMETIC may rise — the whole point). Default OFF so
    # the production defaults (and the ratchet test) are byte-unchanged.
    if legibility_refine:
        from .layer1_geometry.legibility_refine import refine_for_legibility
        rep = refine_for_legibility(
            geometry, parts, catalog, circuit,
            lib_id_of=_lib_id, driven_power_nets=driven_power_nets,
            weights=legibility_weights,
            cap_clearance_mm=refine_cap_clearance_mm,
            spread_mm=refine_spread_mm,
            caption_decrowd=cap_caption_decrowd,
            # comb_planner owns its caps' lane positions (the rails/glyphs are
            # planned against them) — exclude them so the legibility nudge can't
            # spread them back out and break the comb (same contract as bypass_rail).
            # lane_owned: the lane arbiter's part-set (slice-4 seam, empty today).
            # ⚠ osc_caps are deliberately NOT excluded (measured 2026-07-21,
            # SR-395): the de-collision above protects them, but here the refine's
            # Cl1 clearance_x walk is LOAD-BEARING on crystal_load_caps — the
            # canonical osc frame's XTAL_IN corridor collides with the
            # decoupler-snapped Cvcc (wire through Cvcc.1 + a collinear
            # different-net overlap, 2 lethals), and walking Cl1 out is what
            # clears them (at the cost of the standing wire-through-GND-glyph
            # HARD, SR-104). Excluding osc_caps flips load_caps (0,1,0,1) →
            # (2,1,0,5). The real fix is the osc-corridor vs decoupler-snap
            # interplay, not a refine freeze.
            exclude_refs=frozenset(bypass_owned) | comb_caps | lane_owned | _user_posed
                    | frozenset(mcr_owned),
            # SR-864: the descent is the LAST cap-owning actor, and the measured
            # one that undid the row after the snap and the de-collision had
            # already been taught to keep it. Same contract: free-axis nudges
            # only for a grouped cap. Empty ⇒ byte-identical.
            align_constraints=tuple(align), diag=diag,
        )
        if rep.get("n_accepted") and diag is not None:
            diag.record(component="legibility_refine", subject="(sheet)",
                        decision="refined", rule="legibility_cost_descent",
                        rationale=(f"{rep['n_accepted']} nudge(s); cost "
                                   f"{rep['cost_before']:.2f}->{rep['cost_after']:.2f}"))
        # Caps may have moved; refresh body bboxes AND pin tips so the final
        # light pool (_to_pool below) is built from the SAME post-refinement
        # geometry the refine gate serialized + scored. Stale pin_tips were the
        # internal-vs-serialized score divergence: a moved cap's wire follows the
        # cap, but its pre-move pin tip stayed put, so the scorer's body-stub
        # exemption failed and the moved wire was mis-counted as
        # WIRE_THROUGH_FOREIGN_PIN (phantom LETHAL in res.score, absent from the
        # serialized artifact). Recompute both from the live `parts` so res.score
        # reflects reality. (ONE geometry — see CLAUDE.md.)
        for ref, part in parts.items():
            try:
                ref_bboxes[ref] = body_world_bbox(part, _lib_id(part), catalog)
            except Exception:
                pass
        for (ref, pad) in list(pin_tips.keys()):
            p = pin_xy(ref, pad)
            if p is not None:
                pin_tips[(ref, pad)] = p
