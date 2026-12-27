"""_run_once's frame stages: preparing the run's inputs (IC symbol synthesis, parse, catalog,
multi-unit expansion, place intents), the SR-1125 terminal-open and SR-271 terminal-fuse gates, the
SR-1125 pin-tip declash gate (which hands the driver a re-run seed), and assembling the RunResult.
Each is extracted verbatim from _run_once and reads its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

from silkrein.core.authoring.pcb.spec_model import PartSpec
from silkrein.parts.authoring.pcb.spec_parse import parse_spec

from ..sch.emit import net_intent_properties as _net_intent_properties
from ..sch.multi_unit_instances import _expand_multi_unit_instances
from . import build_memo, pinned_sheet, posed_wire_report, run_stats, work_bound
from . import pin_pose as _pin_pose
from ._util import _assign_extra_units, _catalog_for
from .glue_occupancy import (
    _DECLASH_MAX_ROUNDS,
    _apply_terminal_fuse_gate,
    _coincident_foreign_pin_tips,
    _declash_nudge,
    _pinned_report,
)
from .glue_options import _RunOptions
from .glue_result import RunResult
from .layer1_geometry.routing import split_wires_at_own_pin_tips


def _maybe_synth_ic_symbols(spec: dict, enabled: bool | None, diag) -> dict:
    """SR-1637 lever ``synth_ic_symbols``: give every strip-placeholder IC a
    synthesised four-side symbol. ``None`` defers to the spec's own key, else OFF
    (``resolve_synth_ic_symbols``). Off ⇒ ``spec`` is returned untouched (the
    default emit is byte-identical)."""
    from .ic_symbol_synth import resolve_synth_ic_symbols, strip_ic_refs, synthesize_ic_symbols
    # No strip IC ⇒ nothing to redraw: hand back the SAME spec, so an opted-in sheet
    # with real symbols (the SR-1814 sealed set, the SR-1852 bench) is byte-identical.
    if not resolve_synth_ic_symbols(spec, enabled) or not strip_ic_refs(spec):
        return spec
    return synthesize_ic_symbols(spec, diag=diag)


def _stage_pin_tip_declash(
    opts: _RunOptions,
    *,
    parts,
    circuit,
    catalog,
    handled_parts,
    _l2_engaged,
    diag,
    spec=None,
    _user_placed=None,
    geometry=None,
):
    """SR-1125 pin-tip declash gate (final-frame netlist invariant): if two foreign pin tips coincide
    in the final frame, nudge one owner (decoupler-template parts may move, other handled parts
    are frozen) and hand back the new placement seed for the driver to re-run with; record it as
    unrepaired when every owner is frozen. No clash leaves the seed None.

    SR-1821: when every owner is frozen but one of them was put there by a spec
    ``place`` entry, that entry is DECLINED instead (the latest one, stubbed with
    ``_declined`` exactly as the SR-1556 re-run does) and the second return value is
    the spec to re-run — a ``place`` that lands a pin tip on a foreign pin tip is
    a short, and a pose is never moved, so it must not ship. Returns
    ``(seed, rerun_spec)``; ``rerun_spec`` is None unless such a decline fired.

    SR-2517: a clash-free final frame is also where two boxed clusters a ``place``
    entry stacked too close are found; ``rerun_spec`` is then the spec with that
    entry's gap widened (``cluster_clearance``), re-entered through the same door.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    pin_tip_declash_gate = opts.pin_tip_declash_gate
    _declash_round = opts._declash_round
    _declash_seed = opts._declash_seed
    # --- SR-1125 PIN-TIP DECLASH GATE (final-frame netlist invariant) ---------
    # The fuse gate guarantees no emitted GEOMETRY bonds two spec nets; this
    # guarantees no two PIN TIPS do. It is the one net merge with nothing to
    # look at — the fuse model colours only anchors that touch a segment, and
    # its give-up-to-label repair cannot un-touch two pins — so the only repair
    # is to move a part, and the only honest frame to decide that on is the
    # final one (placement stacks pins transiently and later passes unstack
    # them). Re-enter the pipeline with the nudge folded into the placement
    # seed and re-measure; a clash-free frame ⇒ zero re-entries ⇒
    # byte-identical by construction.
    _declash_rerun_seed = None   # SR-1669: set when the final frame clashes (see below)
    if _declash_round >= _DECLASH_MAX_ROUNDS:                           # SR-3114
        _note_declash_out(opts, spec, parts, circuit, catalog, geometry)
    if pin_tip_declash_gate and _declash_round < _DECLASH_MAX_ROUNDS:
        _clashes = _coincident_foreign_pin_tips(parts, circuit, catalog)
        if _clashes:
            _dfrozen = (frozenset(handled_parts) - {
                r for e in _l2_engaged if e.get("template") == "decoupler"
                for r in e.get("owns_refs", [])}) | pinned_sheet.held(parts)     # #965
            _nudge = _declash_nudge(_clashes[0], parts, catalog, frozen=_dfrozen)
            _pt, _keys, _nets = _clashes[0]
            _placed_owner = sorted(
                (i for i, r in (_user_placed or {}).items()
                 if r in {k[0] for k in _keys}), reverse=True)
            if _nudge is None and _placed_owner and isinstance(spec, dict) \
                    and spec.get("draw"):
                _di = _placed_owner[0]
                _why = (f"lands pin tips {[f'{r}.{p}' for r, p in _keys]} on one "
                        f"point {_pt}, which would merge nets {_nets} — a short"
                        f"; move it at least one grid step")
                diag.record(
                    component="placement", subject=f"draw[{_di}]",
                    decision="re-run", rule="coincident_pin_tips",
                    rationale=f"every owner of the clash is frozen; declining "
                              f"draw[{_di}] ('place' {_user_placed[_di]}): {_why}",
                    margins={"coincident_pin_tips": (0.0, 1.0)},  # → anomalies()
                )
                _draw2 = list(spec["draw"])
                _draw2[_di] = {**_draw2[_di], "_declined": _why}
                return None, {**spec, "draw": _draw2}
            if _nudge is None:
                diag.record(
                    component="placement",
                    subject="+".join(sorted({k[0] for k in _keys})),
                    decision="unrepaired", rule="coincident_pin_tips",
                    rationale=f"pin tips {[f'{r}.{p}' for r, p in _keys]} coincide "
                              f"at {_pt} carrying nets {_nets}, and every owner "
                              f"is frozen — the emit MERGES those nets",
                    margins={"coincident_pin_tips": (0.0, 1.0)},  # → anomalies()
                )
            else:
                _mref, (_mdx, _mdy) = _nudge
                _seed = dict(_declash_seed or {})
                _px, _py = _seed.get(_mref, (0.0, 0.0))
                _seed[_mref] = (_px + _mdx, _py + _mdy)
                diag.record(
                    component="placement", subject=_mref, decision="re-run",
                    rule="coincident_pin_tips",
                    rationale=f"final frame merges {_nets} — pin tips "
                              f"{[f'{r}.{p}' for r, p in _keys]} coincide at "
                              f"{_pt}; re-running with {_mref} nudged "
                              f"({_mdx:+.2f},{_mdy:+.2f}) "
                              f"(round {_declash_round + 1})")
                _declash_rerun_seed = _seed
    if _declash_rerun_seed is None and geometry is not None \
            and _declash_round < _DECLASH_MAX_ROUNDS:
        from .cluster_clearance import widened_spec
        return None, widened_spec(spec, parts, catalog, geometry, diag)
    return _declash_rerun_seed, None


def _note_declash_out(opts, spec, parts, circuit, catalog, geometry) -> None:
    """SR-3114: the last declash round has run. Say so if it left something to repair:
    pin tips of two nets on one point, or a cluster frame across another's."""
    from .cluster_clearance import widened_spec
    for name, left in (
            ("pin_tip_declash", lambda: opts.pin_tip_declash_gate
             and _coincident_foreign_pin_tips(parts, circuit, catalog)),
            ("cluster_clearance", lambda: geometry is not None
             and widened_spec(spec, parts, catalog, geometry))):
        work_bound.note_rounds(name, opts._declash_round, _DECLASH_MAX_ROUNDS,
                               bool(left()))


def _stage_result(
    opts: _RunOptions,
    *,
    _user_placed,
    _user_place,
    parts,
    circuit,
    diag,
    ref_bboxes,
    net_render,
    counts,
    geometry,
    whitespace_global,
    whitespace_netaware,
    score,
    legibility,
    catalog,
    spec,
    driven_power_nets,
    coupled_decaps,
    lane_owned,
    layer2,
    pinned_poses,
    _wnn_report,
    member_body_repair_pending=0,
    _diag_mark=0,
):
    """Assemble the RunResult: record the SR-1556 span report for each posed part, then gather the
    positions, boxes, render decisions, counts, geometry, scores, reports and ownership sets the
    run produced.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # SR-1855: any posed wire a pass still had to redraw is said, on the final frame.
    posed_wire_report.report(geometry, diag)
    for _sp in (_user_place.span_report(parts, circuit, _user_placed.values())
                if _user_placed else ()):
        diag.record(component="user_pose", subject=_sp["ref"], decision="stretched",
                    rule="spec_draw_place_span",
                    rationale=f"placing {_sp['ref']} leaves net {_sp['net']} spanning "
                              f"{_sp['mm']:.1f} mm to {_sp['furthest']} — it ships as "
                              f"labels across the sheet, not a readable wire",
                    features=dict(_sp))

    res = RunResult(
        positions={r: (p.at_mm, p.rotation_deg) for r, p in parts.items()},
        ref_bboxes=ref_bboxes,
        net_render=net_render,
        counts=counts,
        geometry=geometry,
        whitespace_global=whitespace_global,
        whitespace_netaware=whitespace_netaware,
        score=score,
        legibility=legibility,
        diag=diag,
        parts=parts,
        catalog=catalog,
        net_intent=_net_intent_properties(spec.get("nets", []), parts.keys()),
        driven_power_nets=driven_power_nets,
        coupled_decaps=frozenset(coupled_decaps),
        lane_owned=frozenset(lane_owned),
        layer2=layer2,
        pinned_report=_pinned_report(parts, pinned_poses),
        wire_net_name_report=_wnn_report,
        member_body_repair_pending=member_body_repair_pending,  # SR-2124
        work=work_bound.end_pass(),  # SR-3114
    )
    # SR-1062: a PLAIN build is remembered pristine, keyed by (spec, every keyword),
    # so the orient gate can serve its baseline instead of rebuilding it.
    build_memo.store(spec, opts, res, diag, _diag_mark)
    return res



def _stage_terminal_fuse_gate(
    opts: _RunOptions,
    *,
    geometry,
    circuit,
    net_render,
    pin_xy,
    pin_outward,
    pin_tips,
    diag,
):
    """SR-271 terminal fuse gate (default ON): the construction-level netlist guarantee, converting a
    participating net to labels wherever two nets' wires fuse.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    terminal_fuse_gate = opts.terminal_fuse_gate
    # --- SR-271 TERMINAL FUSE GATE (construction-level netlist guarantee) ------
    # Three producer fixes deep (hop router SR-249, repair pass, bypass_rail
    # crystal misclassification), kit-scale congestion still found new weave
    # paths — per-producer discipline cannot guarantee the invariant. This gate
    # does: model the EMITTED file's connectivity in memory with the MEASURED
    # kicad-cli fuse semantics (net_fuse.predicted_fused_groups — shared vertex
    # / collinear containment / predicted junction bonds / connect-by-coord
    # coloring); while any component carries ≥2 spec nets, convert the
    # fewest-pin SIGNAL net of the first group to per-pin net labels (a label
    # cannot short; the netlist partition is preserved BY NAME) and re-check.
    # Wire removal is identity-aware (template wires carry qualified internal
    # names — WireNetResolver). Power-rendered nets are never converted (their
    # geometry is rails/stubs with their own idioms); a power-only fused group
    # is surfaced as a diag anomaly instead. Fuse-free geometry ⇒ zero groups ⇒
    # byte-identical by construction. SELECTION-NEUTRAL: candidate scoring
    # passes this OFF (selection.py, the glyph_pierce_refine pattern); the
    # FINAL emit always runs it. Runs AFTER stack_divider_floaters /
    # derake_uncross — it must model the geometry that actually serializes.
    if terminal_fuse_gate:
        _apply_terminal_fuse_gate(geometry, circuit, net_render, pin_xy,
                                  pin_outward, pin_tips, diag)


def _stage_terminal_open_gate(
    opts: _RunOptions,
    *,
    geometry,
    circuit,
    pin_tips,
    net_render,
    diag,
    parts=None,
    catalog=None,
    ref_bboxes=None,
):
    """SR-1125 terminal open gate (the fuse gate's other dual): split every wire at a pin tip of its
    own net that lands on its interior, so KiCad's connect-by-endpoint sees the pin as
    connected.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # #965: every mover has run. A pinned part one of them still took off its pin goes
    # back here, before the gates below and before any score is taken.
    if parts:
        pinned_sheet.settle(geometry, parts, catalog, circuit, pin_tips=pin_tips,
                            ref_bboxes=ref_bboxes, diag=diag)
    # --- SR-1125 TERMINAL OPEN GATE (the fuse gate's other dual) ---------------
    # The fuse gate guarantees no geometry BONDS two spec nets; the dangling
    # gate guarantees no label binds nothing. Neither sees the third way an
    # emit can miss the spec partition: a net's own wire drawn straight ACROSS
    # one of its members' pin tips, which KiCad does NOT connect (only a wire
    # ENDPOINT or a junction bonds a pin). Split the wire at the tip — the
    # smallest repair that exists, and byte-identical wherever no tip taps a
    # wire mid-span. Runs before the fuse gate so the gate models the geometry
    # that actually serializes.
    _n_split = split_wires_at_own_pin_tips(
        geometry, circuit, pin_tips=pin_tips, net_render=net_render, diag=diag)
    if diag is not None and _n_split:
        diag.record(component="connectivity", subject="(sheet)", decision="split",
                    rule="interior_pin_tap",
                    rationale=f"{_n_split} wire(s) split at an own-net pin tip "
                              f"the wire ran over without connecting")


def _stage_prepare(
    opts: _RunOptions,
    *,
    spec,
    diag,
) -> tuple:
    """Prepare the run's inputs: the optional four-side IC symbol synthesis, the parsed circuit and
    its symbol catalog, the SR-1038 multi-unit expansion (per-unit placement aliases), the part
    table with extra units tagged, and the spec's SR-1556 ``place`` entries parsed (declines
    recorded) and oriented.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # SR-1865: every real pass of the pipeline starts here (the guard and CAO gate
    # dispatches in ``_run_once`` return before it, so they are not counted).
    run_stats.bump("pipeline_runs")
    work_bound.begin_pass()                     # SR-3114: this pass's work ledger
    synth_ic_symbols = opts.synth_ic_symbols
    spec = _pin_pose.inject(spec, opts.pin_pose)    # SR-3382; no pose => the same spec
    spec = _maybe_synth_ic_symbols(spec, synth_ic_symbols, diag)   # SR-1637; off ⇒ same spec
    circuit = parse_spec(spec, strict=False)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    # SR-1038: rewrite SR-229 per-unit sibling entries (same ref, distinct units) to
    # unique placement aliases (``U1#u2``) and re-point net nodes at the owning
    # unit's alias — the same expansion legacy runs. Every stage below then
    # treats each used unit as an ordinary independent part (its own placement,
    # own body, own wiring); the serializer restores the real shared Reference
    # via ``real_ref_of`` and stamps ``(unit N)``. Specs without multi-unit
    # sibling groups return unchanged — byte-identical for the whole corpus.
    circuit, _mu_alias = _expand_multi_unit_instances(circuit, catalog)
    parts: dict[str, PartSpec] = {p.ref: p for p in circuit.parts}
    # Multi-unit symbols (dual op-amp gate + shared V± supply): tag each part with
    # the extra units its nets reference so the serializer emits them coincident.
    # No-op + byte-identical for single-unit parts.
    _assign_extra_units(parts, circuit, catalog)

    # SR-1862: ``draw`` may name a multi-unit part by its real ref (``U1.7``); the
    # pipeline keys each unit's body by alias. Rewrite once, here, so every
    # reader of ``spec["draw"]`` below sees the alias. No multi-unit group, or
    # aliases already ⇒ the same list ⇒ byte-identical.
    if _mu_alias and isinstance(spec.get("draw"), list):
        from .draw_unit_refs import resolve_draw_unit_refs
        _draw = resolve_draw_unit_refs(spec["draw"], _mu_alias, parts, catalog)
        if _draw is not spec["draw"]:
            spec = {**spec, "draw": _draw}

    # SR-1556: spec ``draw`` ``place`` entries — pose a (multi-pin) part relative
    # to another part or the sheet. Validated and ORIENTED here, before the
    # placer reads any extent; held rigid inside the solve and re-asserted
    # before Layer-2 below. No ``place`` entry ⇒ empty ⇒ byte-identical.
    from . import user_place as _user_place
    _places, _place_declines = _user_place.parse_places(
        spec.get("draw") if isinstance(spec.get("draw"), list) else (), parts, catalog)
    for _pi, _why in _place_declines:
        diag.record(component="user_pose", subject=f"draw[{_pi}]",
                    decision="declined", rule="spec_draw_place", rationale=_why)
    _user_place.orient(parts, _places)
    return (
        spec,
        circuit,
        catalog,
        _mu_alias,
        parts,
        _user_place,
        _places,
    )
