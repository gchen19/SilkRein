"""_run_once actor stages that repair WIRES: the R2-3 crossing-aware reroute and the EXP-D
wire-hygiene passes (dedup, dirty-hop reroute, uncross, pin-text and pin-stub escapes) with the
PWR_FLAG planning and placement that follow them. Each is extracted verbatim from _run_once and
reads its knobs off a _RunOptions.

Split out of :mod:`glue` (SR-1669); re-exported there.
"""
from __future__ import annotations

import os

from ._util import _GRID_MM, _XY, _net_refs, _segs_cross
from .finish_occupancy import build_finish_occupancy
from .finish_occupancy import glyph_anchor as _glyph_anchor
from .glue_occupancy import _title_bboxes
from .glue_options import _RunOptions
from .ir import PowerSym, WireSeg
from .layer1_geometry.flag_anchor import flag_meets_foreign_glyph, reanchor_off_foreign_glyph
from .layer1_geometry.maze_router import maze_hook
from .layer1_geometry.power_glyph_refine import _place_flags, _pwr_footprint
from .layer1_geometry.routing import (
    _hop_rakes,
    _repair_floating_pins,
    resolve_inter_net_crossings,
    resolve_pin_stub_rakes,
)


def _stage_wire_hygiene(
    opts: _RunOptions,
    *,
    spec,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    pin_tips,
    pin_outward,
    net_render,
    ref_bboxes,
    router,
    pwr_pin_owner,
    diag,
    pin_xy,
    small_2pin,
    pwr_flag_need,
):
    """EXP-D wire hygiene (default ON, score-gated): repair the emitted polylines in place
    (collinear same-net doubles, wires through bodies, foreign-pin grazes, crossings, pin-stub
    rakes), then repair floating pins and place the PWR_FLAGs against the live occupancy.
    Returns how many own-member-body runs (SR-2124) were left for the ship build to repair.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    wire_hygiene = opts.wire_hygiene
    avoid_foreign_pins = opts.avoid_foreign_pins
    _mbr_pending = 0  # SR-2124: own-member-body runs left for the ship build (returned)
    # SR-2434: every reroute below takes ``ref_bboxes`` as its body set; a single-pin
    # flag's predicted outline joins it under a pseudo-ref (no net's member, so it is
    # foreign to every run). Empty on every build without hex nets ⇒ unchanged.
    from .layer1_geometry.flag_keepout import with_flag_keepouts
    ref_bboxes = with_flag_keepouts(ref_bboxes, geometry)
    # --- EXP-D: wire-hygiene cleanup (LAST actor, score-gated) ---------------
    # The per-net hop router routes pin pairs independently and chains them,
    # which produces three VISUAL defects the production scorer's exemptions
    # hide: doubled (collinear-overlapping) same-net wires, wires drawn through a
    # body (incl. the net's own IC), and wires grazing a foreign pin. This pass
    # repairs the emitted polylines in place: (1) merge per-net collinear
    # overlaps into a minimal non-overlapping span set (always connectivity-
    # preserving), then (2) re-route any same-net run that still crosses a body
    # or grazes a foreign pin against the FULL obstacle set (every body incl.
    # own, every foreign pin), keeping endpoints (pin tips) fixed so ERC holds.
    # Guarded by a real serialize+score: revert if lethal/HARD rose. The exemption
    # -free detector (wire_hygiene) is what asserts these reach zero.
    if wire_hygiene:
        import tempfile
        from functools import partial as _partial_wh

        # SR-2434: a run leaving a pin beside a flag outline escapes past the flag's
        # far end before it turns (one grid step turns inside it). ``(1.27,)`` —
        # the escape it always tried — on a sheet without flags.
        from .layer1_geometry.flag_keepout import flag_escape_lengths
        from .layer1_geometry.power_restub import restub_dirty_power
        from .layer1_geometry.wire_cleanup import (
            dedup_collinear,
            reroute_dirty_hops,
            resolve_pin_stub_crossings,
            resolve_pin_text_grazes,
            resolve_wire_crossings,
        )
        from .occupancy import power_symbol_bbox as _psb_wh
        # SR-3416: no keep_own_pins here, on purpose. The end-to-end redraw drops a pin
        # the run passed through and _repair_floating_pins (below) joins it back, by
        # wire or else by label;
        # the stretch-by-stretch redraw lost a blind judge 0-1-3 on the 4 sheets it moved.
        reroute_dirty_hops = _partial_wh(
            reroute_dirty_hops, escape_lengths=flag_escape_lengths(geometry))

        # destack_annotations=False: every _ser_wh call here is an internal
        # score-gated serialization; keep annotation placement byte-stable so the
        # R4/R5 final-emit-only de-stack can't perturb these gates' lex comparison
        # (it was measured to flip an opamp_inverter wire elbow into a crossing).
        from .serialize import serialize as _ser_wh_raw
        # snap_wires=False: this is an internal score-gated serialization — it must
        # read the raw routed corners the cleanup gate reasons about, so grid
        # snapping (a final-emit-only quantization) can't perturb its lex compare.
        _ser_wh = _partial_wh(_ser_wh_raw, destack_annotations=False, snap_wires=False)
        from ..sch.boundary_score import score_schematic as _score_wh
        from .layer1_geometry.wire_hygiene import detect_wire_hygiene as _detect_wh

        _lex_of, _lex_rake_of, _hyg_of, _hyg_rose = _stage_hygiene_scorers(
            opts,
            tempfile=tempfile,
            _score_wh=_score_wh,
            spec=spec,
            _ser_wh=_ser_wh,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _detect_wh=_detect_wh,
        )

        _net_pins, _pin_outward_at, _power_nets = _stage_hygiene_first_pass(
            opts,
            circuit=circuit,
            pin_tips=pin_tips,
            pin_outward=pin_outward,
            _lex_of=_lex_of,
            _ser_wh=_ser_wh,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _hyg_of=_hyg_of,
            dedup_collinear=dedup_collinear,
            net_render=net_render,
            reroute_dirty_hops=reroute_dirty_hops,
            ref_bboxes=ref_bboxes,
            router=router,
            restub_dirty_power=restub_dirty_power,
            pwr_pin_owner=pwr_pin_owner,
            _psb_wh=_psb_wh,
            _hyg_rose=_hyg_rose,
            diag=diag,
        )

        _stage_hygiene_uncross_pass(
            opts,
            _lex_of=_lex_of,
            _ser_wh=_ser_wh,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _hyg_of=_hyg_of,
            resolve_wire_crossings=resolve_wire_crossings,
            ref_bboxes=ref_bboxes,
            _net_pins=_net_pins,
            pin_tips=pin_tips,
            _power_nets=_power_nets,
            _pin_outward_at=_pin_outward_at,
            router=router,
            dedup_collinear=dedup_collinear,
            _hyg_rose=_hyg_rose,
            diag=diag,
        )

        _stage_hygiene_pin_text_pass(
            opts,
            tempfile=tempfile,
            _ser_wh=_ser_wh,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            _lex_of=_lex_of,
            _hyg_of=_hyg_of,
            resolve_pin_text_grazes=resolve_pin_text_grazes,
            ref_bboxes=ref_bboxes,
            _net_pins=_net_pins,
            pin_tips=pin_tips,
            _power_nets=_power_nets,
            _pin_outward_at=_pin_outward_at,
            router=router,
            dedup_collinear=dedup_collinear,
            _hyg_rose=_hyg_rose,
            diag=diag,
        )

        _stage_hygiene_pin_stub_pass(
            opts,
            _lex_of=_lex_of,
            _ser_wh=_ser_wh,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            _hyg_of=_hyg_of,
            resolve_pin_stub_crossings=resolve_pin_stub_crossings,
            ref_bboxes=ref_bboxes,
            _net_pins=_net_pins,
            pin_tips=pin_tips,
            _power_nets=_power_nets,
            _pin_outward_at=_pin_outward_at,
            dedup_collinear=dedup_collinear,
            _hyg_rose=_hyg_rose,
            diag=diag,
        )

        # (b) pin-stub rake ESCAPE WITH CROSSING TRADE (L2 step-2). The crossing-
        # neutral pass (a) cannot undo a crossing→rake trade an upstream uncross
        # made (it removed one wire crossing by routing a run INTO a dense IC pin
        # column, raking the whole stub band — tps7h4012 net RT: 21 rakes). This
        # last rake actor reroutes such a run BEYOND the tips even when that re-adds
        # the one crossing (both LETHAL; clearing a raked column for one crossing is
        # a net-lethal win). Gated on the FAITHFUL rake count with the WIRE × PIN_STUB
        # kind ON (step-1 contract): accept iff wire_over_pin_stub STRICTLY drops AND
        # the (lethal, hard, soft) tier tuple does not rise. Byte-safe — a run with no
        # scorer rake to remove can't make the count drop, so the gate reverts every
        # change and a rake-free board (incl. every golden) is byte-identical.
        snap_wires5 = list(geometry.wires)
        pre_trade_lex, pre_trade_rake = _lex_rake_of(
            _ser_wh(geometry, parts, catalog))
        n_trade = resolve_pin_stub_crossings(
            geometry, ref_bboxes=ref_bboxes, net_pins=_net_pins,
            pin_tips=pin_tips, power_nets=_power_nets, pin_outward=_pin_outward_at,
            allow_crossing_trade=True)
        n_trade_dedup = dedup_collinear(geometry) if n_trade else 0
        if n_trade:
            post_trade_lex, post_trade_rake = _lex_rake_of(
                _ser_wh(geometry, parts, catalog))
            if (post_trade_rake < pre_trade_rake
                    and tuple(post_trade_lex[:3]) <= tuple(pre_trade_lex[:3])):
                if diag is not None:
                    diag.record(component="wire_hygiene", subject="(sheet)",
                                decision="cleaned", rule="pin_stub_rake_trade",
                                rationale=f"{n_trade} run(s) routed beyond pin tips "
                                          f"(crossing trade; +{n_trade_dedup} re-dedup); "
                                          f"rakes {pre_trade_rake}->{post_trade_rake} "
                                          f"lex {pre_trade_lex}->{post_trade_lex}")
            else:
                geometry.wires[:] = snap_wires5
                if diag is not None:
                    diag.record(component="wire_hygiene", subject="(sheet)",
                                decision="reverted", rule="pin_stub_rake_trade_guard",
                                rationale=f"rake-trade reroute did not drop rakes / "
                                          f"raised a tier {pre_trade_lex}({pre_trade_rake})"
                                          f"->{post_trade_lex}({post_trade_rake}); reverted")

        # (c) SR-2534: a run the two fan passes above could not get off a stub (every
        # shape of at most two bends crosses one) is routed round the stub bands by
        # the maze, one run at a time, on the same gate as (b). Not size-gated; a
        # sheet with no raking run is not serialized, scored or changed.
        from .layer1_geometry.pin_stub_maze import stage_maze_escape
        _paid: dict = {}   # SR-3003: rake-for-crossing shapes left for the shipped build
        stage_maze_escape(
            geometry, lex_rake_of=_lex_rake_of,
            serialize=lambda: _ser_wh(geometry, parts, catalog),
            ref_bboxes=ref_bboxes, net_pins=_net_pins, pin_tips=pin_tips,
            power_nets=_power_nets, pin_outward=_pin_outward_at, diag=diag,
            pay_crossings=not opts.derake_uncross,  # SR-3003: that lever labels the net instead
            defer_paid=not opts._ship_member_body_repair, report=_paid)

        # SR-2124: a run STILL cut through its own net's member body after every
        # pass above (the fan could not get round a tall IC) — detour, else label
        # just that run. SHIPPED build only: every other build (selector
        # candidates, rescue, scoring frames) just counts the runs, so selection
        # never sees the repair; the ship path rebuilds when the count is > 0.
        from .layer1_geometry.member_body_repair import repair_own_member_body_runs
        _mbr_pending = repair_own_member_body_runs(
            geometry, ref_bboxes=ref_bboxes,
            net_members={n.name: set(_net_refs(n)) for n in circuit.nets},
            pin_tips=pin_tips, net_pins=_net_pins, pin_outward=_pin_outward_at,
            skip_nets=_power_nets, diag=diag,
            dry_run=not opts._ship_member_body_repair,
            score=lambda: _lex_of(_ser_wh(geometry, parts, catalog,
                                          driven_power_nets=driven_power_nets)),
        )["pending"] + _paid.get("paid_pending", 0)

    # NOTE: power-glyph + label refine (opt-in) is the GENUINE LAST geometry actor
    # and now runs at the END of this function, AFTER every wire actor
    # (_repair_floating_pins / port_labels / wire_hygiene / glyph_pierce_refine /
    # collinear_label_runs / _nudge_pierced_hosts). It used to run here, but the
    # greenfield L2/L3/L4/SR-79 wire actors were inserted after it, so its per-move
    # gate (which scores the CURRENT geometry) was blind to the crossings/reroutes
    # those downstream actors induced from its relocated stubs (SR-183: forced-refine
    # raised dual_ldo SOFT 7→8 via a downstream inter_net_wire_crossing). Moving it
    # last restores the "scores the final frame" contract its docstring mandates.
    # Default OFF ⇒ byte-identical for every golden/selected build (nothing enrolls it).

    # Connectivity repair: guarantee no net-member pin floats (ERC
    # pin_not_connected). Runs after the wire-hygiene reroute passes (which can
    # drop an intermediate pin) and accounts for the oscillator template routing
    # around the crystal. Must precede the flag de-stack so its added wires are in
    # the geometry the flag placer + score/ERC gate see.
    _rfp: dict = {}
    _repair_floating_pins(circuit, geometry, pin_xy, router,
                          ref_bboxes=ref_bboxes, pin_tips=pin_tips,
                          avoid_foreign_pins=avoid_foreign_pins,
                          net_render=net_render, small_2pin=frozenset(small_2pin),
                          pin_outward=pin_outward, diag=diag,
                          stub_rule=opts._ship_member_body_repair, report=_rfp)
    # #191: a repair pick that rakes a foreign stub is fixed on the ship build only.
    _mbr_pending += _rfp.get("stub_pending", 0)

    # (glyph_pierce_refine runs LATER — as the final geometry actor, after the
    # flag de-stack + port labels — so its emit-faithful gate sees the placed
    # flags/annotations. See below.)

    # De-stack each net's PWR_FLAG off its power symbol — done LAST, after the
    # power-glyph refine above AND every wire-hygiene re-stub (both mutate sym_at
    # in place), so the flag's stub connects to the FINAL sym_at. Built against a
    # fresh occupancy of the final geometry (bodies, foreign pins, all power
    # glyphs + stubs, titles, wires) so the flag glyph + stub clear everything (no
    # pin-raking lethal); _place_flags falls back to coincident when nothing
    # clears. Removes the systematic full-glyph same_net_power_symbol_overlap —
    # the single largest term in the honest area-cost gap to the hand gold.
    focc, _busy_nodes, _flag_obstacle_segs = _stage_flag_occupancy(
        opts,
        ref_bboxes=ref_bboxes,
        pin_tips=pin_tips,
        parts=parts,
        catalog=catalog,
        geometry=geometry,
    )

    _stage_flag_need(
        opts,
        geometry=geometry,
        driven_power_nets=driven_power_nets,
        circuit=circuit,
        pwr_flag_need=pwr_flag_need,
        pin_xy=pin_xy,
        pin_outward=pin_outward,
        focc=focc,
        _flag_obstacle_segs=_flag_obstacle_segs,
        diag=diag,
    )

    _stage_flag_place(
        opts,
        geometry=geometry,
        focc=focc,
        driven_power_nets=driven_power_nets,
        pwr_pin_owner=pwr_pin_owner,
        _busy_nodes=_busy_nodes,
        _flag_obstacle_segs=_flag_obstacle_segs,
        parts=parts,
        catalog=catalog,
        diag=diag,
    )
    return _mbr_pending


def _stage_hygiene_scorers(
    opts: _RunOptions,
    *,
    tempfile,
    _score_wh,
    spec,
    _ser_wh,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _detect_wh,
) -> tuple:
    """Wire-hygiene scorers: the serialized lex of a sheet (and its rake-aware variant) and the
    hygiene counts of the live geometry, with the check that a pass raised none of them.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    def _lex_of(text: str) -> tuple:
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch",
                                         delete=False) as fh:
            fh.write(text); _p = fh.name
        try:
            # NOTE: the wire-hygiene cleanup gate does NOT opt into the
            # WIRE x PIN_STUB kind. Driving a rake to 0 by REROUTING (down the
            # cleanup gate) trades it for a wire CROSSING (opamp: rake 3→0 but
            # cross 0→1). The clean fix is PLACEMENT — the lever-selector opts in
            # (see _serialized_lex) and picks align_decaps, which clears the rake
            # AND the crossing. The detector-based per-pass guard still bars any
            # rake RISE here.
            # Phase 4 (2026-06-09): score_schematic now defaults wire_over_pin_stub
            # / wire_body_lethal ON, so this gate must pass them OFF explicitly to
            # PRESERVE the documented "does not opt into WIRE x PIN_STUB" behavior —
            # otherwise the rake would enter this gate's lex compare and change which
            # reroutes it accepts (perturbing emission). The per-pass `_hyg_rose`
            # guard still bars a rake rise via the exemption-free hygiene vector.
            # detect_net_merge_pins (SR-249): the hygiene reroutes can land an
            # elbow corner exactly on a foreign WIRE-rendered net's vertex —
            # a real netlister fuse the label/glyph coloring can't see
            # (tps56a37 PG/SS). Pin coloring makes this gate refuse it.
            return _score_wh(_p, spec=spec, detect_net_merge=True,
                             detect_net_merge_pins=True,
                             # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                             detect_overlay_short=False, detect_ink_overlaps=False,
                             detect_text_eclipse=False,  # SR-1559
                             detect_unconnected_wire_endpoints=False,  # SR-2156 emit frame
                             detect_wire_over_pin_stub=False,
                             detect_wire_body_lethal=False).lex_tuple()
        except Exception:
            return (9, 9, 9, 9)
        finally:
            try:
                os.unlink(_p)
            except OSError:
                pass

    def _lex_rake_of(text: str) -> tuple:
        """``(lex_tuple, faithful wire_over_pin_stub count)`` for ``text`` with the
        WIRE × PIN_STUB kind ON — the surface the legibility floor measures. The
        final rake-escape gate (below) uses this to CREDIT removing a LETHAL rake
        against the SOFT pin-text grazes a beyond-tip detour introduces: accept iff
        the faithful rake count strictly drops AND the (lethal, hard, soft) tier
        tuple does not rise. The other cleanup gates keep this kind OFF (see
        ``_lex_of``) so their accept set — and emission — stays byte-unchanged."""
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch",
                                         delete=False) as fh:
            fh.write(text); _p = fh.name
        try:
            sc = _score_wh(_p, spec=spec, detect_net_merge=True,
                           detect_net_merge_pins=True,
                           # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                           detect_overlay_short=False, detect_ink_overlaps=False,
                           detect_text_eclipse=False,  # SR-1559
                           detect_unconnected_wire_endpoints=False,  # SR-2156 emit frame
                           detect_wire_over_pin_stub=True,
                           detect_wire_body_lethal=False)
            rakes = sum(1 for v in sc.all()
                        if v.kind.value == "wire_over_pin_stub")
            return (sc.lex_tuple(), rakes)
        except Exception:
            return ((9, 9, 9, 9), 99)
        finally:
            try:
                os.unlink(_p)
            except OSError:
                pass

    def _hyg_of() -> tuple[int, ...]:
        """The full exemption-free wire-hygiene vector for the CURRENT
        geometry, used by the per-pass guard ``_hyg_rose``:

          (wire_through_body, wire_on_body, wire_over_foreign_pin,
           wire_over_pin_stub, wire_cross, collinear_wire_overlap)

        ``_hyg_rose`` reverts a pass only when it is a PURE regression on this
        vector (worsens a defect, improves none, and improves no scored lex
        tier either) — see its docstring. This enforces the user's never-occur
        directive — "wires on pins" (``wire_over_pin_stub``) and "wires
        crossing wires" (``wire_cross``) checked on every pass — without
        vetoing the passes that TRADE hygiene defects (lift a wire out of a
        chip body at the cost of a rake, remove a crossing at the cost of a
        rake). A serialize/detect error returns the sentinel so it
        conservatively trips the revert rather than letting a defect slip
        through unchecked.

        NOTE: this enforces the NEVER-RISE half of the directive now; the
        absolute hard-0 + scorer-LETHAL promotion (and the build_project emit
        block) is deferred until the bq25622/opamp baseline rakes are fixed by
        re-placement — see _WIRE_OVER_PIN_STUB_CEIL in test_sch_gd_scaffold.py
        and design/_archive/sch_gd_lethal_wire_invariants_kickoff_2026-06-01.md."""
        try:
            _t = _ser_wh(geometry, parts, catalog,
                         driven_power_nets=driven_power_nets)
            with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch",
                                             delete=False) as _fh:
                _fh.write(_t); _hp = _fh.name
            try:
                _rep = _detect_wh(_hp)
                return (_rep.wire_through_body, _rep.wire_on_body,
                        _rep.wire_over_foreign_pin, _rep.wire_over_pin_stub,
                        _rep.wire_cross, _rep.collinear_wire_overlap)
            finally:
                try:
                    os.unlink(_hp)
                except OSError:
                    pass
        except Exception:
            return (99, 99, 99, 99, 99, 99)

    def _hyg_rose(before_hyg: tuple[int, ...], after_hyg: tuple[int, ...],
                  before_lex: tuple, after_lex: tuple) -> bool:
        """Revert iff the pass is a PURE regression: it worsened the wire-
        hygiene vector, improved NO hygiene metric (Pareto-worse), AND did not
        improve the scored lex either.

        A pass that TRADES one hygiene defect for another — lifts a wire out of
        a chip BODY at the cost of a pin-stub rake, or removes a wire CROSSING
        at the cost of a rake — improves a hygiene metric, so it is KEPT. A pass
        whose benefit is a SCORED metric NOT in the hygiene vector (e.g. lowers
        a wire_over_pin_text SOFT) improves the lex, so it is KEPT. Only a pass
        that makes the drawing strictly worse for NO benefit reverts. This is
        the strongest never-occur enforcement compatible with the pipeline's
        internal hygiene trades — a strict per-metric never-rise CONFLICTS with
        those trades (bq25622's pin-stub<->crossing tension is placement-bound:
        the baseline picks crossing=0/rake=9, and reranking it just regresses
        the other side), which is the same reason the absolute hard-0
        lethal-flip is deferred to the re-placement fix."""
        if not any(a > b for a, b in zip(after_hyg, before_hyg)):
            return False  # nothing worsened
        hyg_better = any(a < b for a, b in zip(after_hyg, before_hyg))
        lex_better = tuple(after_lex) < tuple(before_lex)
        return not hyg_better and not lex_better
    return _lex_of, _lex_rake_of, _hyg_of, _hyg_rose


def _stage_hygiene_first_pass(
    opts: _RunOptions,
    *,
    circuit,
    pin_tips,
    pin_outward,
    _lex_of,
    _ser_wh,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _hyg_of,
    dedup_collinear,
    net_render,
    reroute_dirty_hops,
    ref_bboxes,
    router,
    restub_dirty_power,
    pwr_pin_owner,
    _psb_wh,
    _hyg_rose,
    diag,
) -> tuple:
    """Wire-hygiene pass 1: the per-net member / pin maps and the pin-outward lookup the later
    passes share, then collinear dedup, rerouting of dirty hops (through bodies, grazing foreign
    pins) and re-stubbing of dirty power glyphs, kept only when the serialized lex and the
    hygiene counts do not rise.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _net_members = {n.name: set(_net_refs(n)) for n in circuit.nets}
    _net_pins = {n.name: {(r, pad) for r, pad in n.nodes} for n in circuit.nets}
    # Coord-keyed pin-outward map so the reroute can force a pin-escape leg.
    _pin_outward_at: dict[tuple[float, float], _XY] = {}
    for (r, pad), xy in pin_tips.items():
        _pin_outward_at[(round(xy[0], 3), round(xy[1], 3))] = pin_outward(r, pad)
    try:
        before_lex = _lex_of(_ser_wh(geometry, parts, catalog,
                                     driven_power_nets=driven_power_nets))
    except Exception:
        before_lex = None
    # Snapshot BOTH the wires AND the power-symbol stub state — restub mutates
    # ps.sym_at/ps.stub in place, so a revert must restore them too (else a
    # bad re-stub's LETHAL persists while only the wires roll back).
    snap_wires = list(geometry.wires)
    snap_pwr = [(ps, ps.sym_at, list(ps.stub) if ps.stub else [])
                for ps in geometry.power_symbols]
    before_hyg = _hyg_of()
    n_dedup = dedup_collinear(geometry)
    _power_nets = frozenset(n for n, r in net_render.items() if r == "power")
    n_reroute = reroute_dirty_hops(
        geometry, ref_bboxes=ref_bboxes, net_members=_net_members,
        pin_tips=pin_tips, net_pins=_net_pins, pin_outward=_pin_outward_at,
        power_nets=_power_nets, maze_router=maze_hook(router))
    # Re-stub power symbols whose glyph/stub sits on a wire or clusters with
    # another power glyph (the residual same-net power-symbol clustering the
    # detector flags: two GND symbols with crossing stubs, a VDD glyph on a
    # foreign signal wire). Endpoints stay at the part pin → ERC preserved.
    n_restub = restub_dirty_power(
        geometry, pin_tips=pin_tips, pwr_pin_owner=pwr_pin_owner,
        glyph_bbox=lambda net, xy: _psb_wh(net, xy),
        bodies={r: bb for r, bb in ref_bboxes.items() if r in parts},
        net_refs=_net_members)
    # Reroute can re-introduce a same-net collinear overlap (two rerouted
    # runs sharing an escape leg) — dedup again so the final geometry is clean.
    n_dedup += dedup_collinear(geometry)
    if (n_dedup or n_reroute or n_restub) and before_lex is not None:
        try:
            after_lex = _lex_of(_ser_wh(geometry, parts, catalog,
                                        driven_power_nets=driven_power_nets))
        except Exception:
            after_lex = None
        after_hyg = _hyg_of()
        # Revert iff lethal/HARD rose (the protected floor) OR a LETHAL wire-
        # invariant rose (a wire raking an IC pin column / crossing another
        # wire — never-occur, checked every pass). Soft/cosmetic may shift.
        if after_lex is None or after_lex[0] > before_lex[0] \
                or after_lex[1] > before_lex[1] \
                or _hyg_rose(before_hyg, after_hyg, before_lex, after_lex):
            geometry.wires[:] = snap_wires
            for ps, sym_at, stub in snap_pwr:
                ps.sym_at, ps.stub = sym_at, stub
            if diag is not None:
                diag.record(component="wire_hygiene", subject="(sheet)",
                            decision="reverted", rule="cleanup_guard",
                            rationale=f"cleanup raised lethal/HARD/wire-invariant "
                                      f"{before_lex}{before_hyg}->{after_lex}"
                                      f"{after_hyg}; reverted")
        elif diag is not None:
            diag.record(component="wire_hygiene", subject="(sheet)",
                        decision="cleaned", rule="dedup+reroute",
                        rationale=f"{n_dedup} collinear seg(s) merged, "
                                  f"{n_reroute} run(s) rerouted, "
                                  f"{n_restub} power sym(s) re-stubbed; "
                                  f"lex {before_lex}->{after_lex}")

    # EXP-F: power-rail-AWARE wire-over-wire crossing resolution, gated
    # INDEPENDENTLY of the EXP-D dedup/reroute/restub above so a bad uncross
    # can't revert their good work (crystal_load_caps regression). The hop
    # resolver (resolve_inter_net_crossings) is hop-LOCAL and can't fix a hop
    # crossing a power rail / power stub (the partner it doesn't own). This
    # last-actor pass reroutes signal runs AROUND the FULL emitted segment set
    # (every wire + every power stub), so the residual cluster crossings the
    # user sees collapse toward the gold bar (0). Endpoints stay at pin tips →
    # ERC. Score-gated: revert if lethal/HARD rose.
    return _net_pins, _pin_outward_at, _power_nets


def _stage_hygiene_uncross_pass(
    opts: _RunOptions,
    *,
    _lex_of,
    _ser_wh,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _hyg_of,
    resolve_wire_crossings,
    ref_bboxes,
    _net_pins,
    pin_tips,
    _power_nets,
    _pin_outward_at,
    router,
    dedup_collinear,
    _hyg_rose,
    diag,
):
    """Wire-hygiene pass 2: resolve different-net wire crossings (plus a re-dedup), kept only when
    the serialized lex and the hygiene counts do not rise.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    try:
        pre_uncross_lex = _lex_of(_ser_wh(geometry, parts, catalog,
                                          driven_power_nets=driven_power_nets))
    except Exception:
        pre_uncross_lex = None
    snap_wires2 = list(geometry.wires)
    before_hyg2 = _hyg_of()
    n_uncross = resolve_wire_crossings(
        geometry, ref_bboxes=ref_bboxes, net_pins=_net_pins,
        pin_tips=pin_tips, power_nets=_power_nets,
        pin_outward=_pin_outward_at, maze_router=maze_hook(router))
    n_uncross_dedup = dedup_collinear(geometry) if n_uncross else 0
    if n_uncross and pre_uncross_lex is not None:
        try:
            post_uncross_lex = _lex_of(_ser_wh(geometry, parts, catalog,
                                               driven_power_nets=driven_power_nets))
        except Exception:
            post_uncross_lex = None
        post_uncross_hyg = _hyg_of()
        if post_uncross_lex is None or post_uncross_lex[0] > pre_uncross_lex[0] \
                or post_uncross_lex[1] > pre_uncross_lex[1] \
                or _hyg_rose(before_hyg2, post_uncross_hyg,
                             pre_uncross_lex, post_uncross_lex):
            geometry.wires[:] = snap_wires2
            if diag is not None:
                diag.record(component="wire_hygiene", subject="(sheet)",
                            decision="reverted", rule="uncross_guard",
                            rationale=f"uncross raised lethal/HARD/wire-invariant "
                                      f"{pre_uncross_lex}{before_hyg2}->"
                                      f"{post_uncross_lex}{post_uncross_hyg}; reverted")
        elif diag is not None:
            diag.record(component="wire_hygiene", subject="(sheet)",
                        decision="uncrossed", rule="wire_crossing",
                        rationale=f"{n_uncross} run(s) rerouted around "
                                  f"rails/stubs (+{n_uncross_dedup} re-dedup); "
                                  f"lex {pre_uncross_lex}->{post_uncross_lex}")



def _stage_hygiene_pin_text_pass(
    opts: _RunOptions,
    *,
    tempfile,
    _ser_wh,
    geometry,
    parts,
    catalog,
    _lex_of,
    _hyg_of,
    resolve_pin_text_grazes,
    ref_bboxes,
    _net_pins,
    pin_tips,
    _power_nets,
    _pin_outward_at,
    router,
    dedup_collinear,
    _hyg_rose,
    diag,
):
    """Wire-hygiene pass 3: reroute a wire run that crosses a foreign pin's number/name text,
    against the pin-text boxes, kept only when the serialized lex and the hygiene counts do not
    rise.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # EXP-G: pin-text-aware escape routing. The dominant residual SOFT term
    # on dense boards (bq25622, crystal_load_caps) is wire_over_pin_text — a
    # signal wire grazing a foreign pin's number/name text en route along a
    # dense IC pin field. Reroute signal runs to dodge pin-text. Pin-text
    # geometry depends only on (fixed) part positions, so harvest it ONCE
    # from a serialized snapshot via the EXP-E-correct parser. Gated
    # INDEPENDENTLY and HARDER than EXP-D/F: revert if lethal/HARD/SOFT rose
    # (this pass's job is to lower SOFT, so it may only close the gap).
    # NB: the EXP-G gate scores WITHOUT driven_power_nets, to match the
    # authoritative floor measure (scorecard ``_serialize_and_score`` /
    # ``_GD_FLOOR`` ratchet serialize without it). The EXP-D/F gates above
    # pass driven_power_nets and normally agree, but EXP-G's reroutes can
    # reach a geometry where the PWR_FLAG presence flips a HARD — so the gate
    # MUST score the same artifact the ratchet does or it would accept a
    # change the ratchet then flags as a regression.
    try:
        from ..sch.obstacle_pool import Kind as _Kind_g
        from ..sch.obstacle_pool_parser import build_pool_from_sch as _bpfs_g
        with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch",
                                         delete=False) as _fhg:
            _fhg.write(_ser_wh(geometry, parts, catalog))
            _pg = _fhg.name
        try:
            _pool_g = _bpfs_g(_pg)
            _pin_text_bboxes = [ob.bbox for ob in _pool_g.iter_kind(_Kind_g.PIN_TEXT)]
        finally:
            try:
                os.unlink(_pg)
            except OSError:
                pass
    except Exception:
        _pin_text_bboxes = []

    if _pin_text_bboxes:
        try:
            pre_graze_lex = _lex_of(_ser_wh(geometry, parts, catalog))
        except Exception:
            pre_graze_lex = None
        snap_wires3 = list(geometry.wires)
        before_hyg3 = _hyg_of()
        n_graze = resolve_pin_text_grazes(
            geometry, ref_bboxes=ref_bboxes, net_pins=_net_pins,
            pin_tips=pin_tips, pin_text_bboxes=_pin_text_bboxes,
            power_nets=_power_nets, pin_outward=_pin_outward_at, maze_router=maze_hook(router))
        n_graze_dedup = dedup_collinear(geometry) if n_graze else 0
        if n_graze and pre_graze_lex is not None:
            try:
                post_graze_lex = _lex_of(_ser_wh(geometry, parts, catalog))
            except Exception:
                post_graze_lex = None
            post_graze_hyg = _hyg_of()
            # Revert if lethal/HARD/SOFT rose (EXP-G may only reduce SOFT) OR a
            # LETHAL wire-invariant rose (a reroute off pin-TEXT must not start
            # raking a pin-STUB or cross another wire — never-occur).
            if (post_graze_lex is None
                    or post_graze_lex[0] > pre_graze_lex[0]
                    or post_graze_lex[1] > pre_graze_lex[1]
                    or post_graze_lex[2] > pre_graze_lex[2]
                    or _hyg_rose(before_hyg3, post_graze_hyg,
                                 pre_graze_lex, post_graze_lex)):
                geometry.wires[:] = snap_wires3
                if diag is not None:
                    diag.record(component="wire_hygiene", subject="(sheet)",
                                decision="reverted", rule="pin_text_guard",
                                rationale=f"pin-text reroute raised lethal/HARD/"
                                          f"SOFT/wire-invariant {pre_graze_lex}"
                                          f"{before_hyg3}->{post_graze_lex}"
                                          f"{post_graze_hyg}; reverted")
            elif diag is not None:
                diag.record(component="wire_hygiene", subject="(sheet)",
                            decision="cleaned", rule="pin_text_escape",
                            rationale=f"{n_graze} run(s) rerouted off "
                                      f"pin-text (+{n_graze_dedup} re-dedup); "
                                      f"lex {pre_graze_lex}->{post_graze_lex}")



def _stage_hygiene_pin_stub_pass(
    opts: _RunOptions,
    *,
    _lex_of,
    _ser_wh,
    geometry,
    parts,
    catalog,
    _hyg_of,
    resolve_pin_stub_crossings,
    ref_bboxes,
    _net_pins,
    pin_tips,
    _power_nets,
    _pin_outward_at,
    dedup_collinear,
    _hyg_rose,
    diag,
):
    """Wire-hygiene pass 4: resolve pin-stub crossings (a wire cutting a foreign pin's stub), kept
    only when the serialized lex and the hygiene counts do not rise; otherwise the wires are
    restored.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # (a) pin-stub escape: a signal collector bus routed in the pin-stub band
    # (between body edge and pin tips) RAKES the foreign pins it passes (the
    # SCL bus over bq25622 pins 18-14). Reroute such runs BEYOND the pin tips.
    # Score-gated (revert if lethal/HARD rose); stub-crossing is not a scored
    # kind, so the internal pass minimises it while the gate guards the floor.
    try:
        pre_stub_lex = _lex_of(_ser_wh(geometry, parts, catalog))
    except Exception:
        pre_stub_lex = None
    snap_wires4 = list(geometry.wires)
    before_hyg4 = _hyg_of()
    n_stub = resolve_pin_stub_crossings(
        geometry, ref_bboxes=ref_bboxes, net_pins=_net_pins,
        pin_tips=pin_tips, power_nets=_power_nets, pin_outward=_pin_outward_at)
    n_stub_dedup = dedup_collinear(geometry) if n_stub else 0
    if n_stub and pre_stub_lex is not None:
        try:
            post_stub_lex = _lex_of(_ser_wh(geometry, parts, catalog))
        except Exception:
            post_stub_lex = None
        # Gate on lethal/HARD/SOFT: stub-crossing is UNSCORED, so reducing it
        # must not raise any scored tier (esp. SOFT — a reroute beyond the
        # tips can trade a stub-rake for wire_over_pin_text, a bad trade).
        post_stub_hyg = _hyg_of()
        if (post_stub_lex is None or post_stub_lex[0] > pre_stub_lex[0]
                or post_stub_lex[1] > pre_stub_lex[1]
                or post_stub_lex[2] > pre_stub_lex[2]
                or _hyg_rose(before_hyg4, post_stub_hyg,
                             pre_stub_lex, post_stub_lex)):
            geometry.wires[:] = snap_wires4
            if diag is not None:
                diag.record(component="wire_hygiene", subject="(sheet)",
                            decision="reverted", rule="pin_stub_guard",
                            rationale=f"pin-stub reroute raised lethal/HARD/SOFT/"
                                      f"wire-invariant {pre_stub_lex}{before_hyg4}->"
                                      f"{post_stub_lex}{post_stub_hyg}; reverted")
        elif diag is not None:
            diag.record(component="wire_hygiene", subject="(sheet)",
                        decision="cleaned", rule="pin_stub_escape",
                        rationale=f"{n_stub} run(s) routed beyond pin tips "
                                  f"(+{n_stub_dedup} re-dedup); "
                                  f"lex {pre_stub_lex}->{post_stub_lex}")



def _stage_flag_occupancy(
    opts: _RunOptions,
    *,
    ref_bboxes,
    pin_tips,
    parts,
    catalog,
    geometry,
) -> tuple:
    """PWR_FLAG occupancy: bodies, pin tips, subsystem titles, power glyphs and wires as obstacles,
    plus the busy wire nodes and the segment list a flag must not land on.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # SR-2230: the shared finish map, with this stage's legacy glyph footprint
    # (``_pwr_footprint``, text fanning along the pin's outward — what the flag
    # candidates are tuned against) and the legacy narrow titles.
    focc = build_finish_occupancy(
        geometry, bodies=ref_bboxes, pin_tips=pin_tips,
        titles=_title_bboxes(parts, catalog),
        glyph_box=lambda _ps: _pwr_footprint(_glyph_anchor(_ps), _ps.outward, _ps.net))
    # A power node is "busy" if a routed wire OR a component pin already lands on
    # it — branching a flag stub there risks a multi-way-junction disconnect
    # (dual_ldo C1 / crystal_rotated Y1, where a same-net neighbour pin sits at the
    # power node). De-stack only at clean, single-stub power nodes.
    _busy_nodes = {(round(_p[0], 2), round(_p[1], 2))
                   for _w in geometry.wires for _p in (_w.a, _w.b)}
    _busy_nodes |= {(round(_xy[0], 2), round(_xy[1], 2)) for _xy in pin_tips.values()}
    _flag_obstacle_segs = [(w.a, w.b) for w in geometry.wires]
    for _ps in geometry.power_symbols:                 # power stubs aren't in .wires
        _flag_obstacle_segs += list(zip(_ps.stub, _ps.stub[1:]))

    # SR-319: inject a standalone PWR_FLAG for every completeness-need net that the
    # rail-name-gated power-render path never gave a driver. These nets carry
    # net-name LABELS (or a short wire) on their pins but no ``power_out`` — a USB
    # VBUS input, a ferrite-isolated analog rail. A human hand-drops a PWR_FLAG +
    # coincident local label; we do the same: anchor the flag on one member pin,
    # de-stacked onto a short clear stub (a real ``geometry.wire`` so the junction
    # pass bonds it) when a slot clears, else coincident (pin length 0). Skip nets
    # that already have a flag (an explicit PWR_FLAG glyph, or a power-rendered
    # undriven rail the serializer auto-flags). Never double-flags.
    return focc, _busy_nodes, _flag_obstacle_segs


def _stage_flag_need(
    opts: _RunOptions,
    *,
    geometry,
    driven_power_nets,
    circuit,
    pwr_flag_need,
    pin_xy,
    pin_outward,
    focc,
    _flag_obstacle_segs,
    diag=None,
):
    """PWR_FLAG planning: which power nets already carry a flag (explicit or auto), and for every
    other power net whether it still needs one and on which pin, with the power stubs it must
    avoid.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    _has_explicit_flag = {ps.net for ps in geometry.power_symbols
                          if getattr(ps, "lib", None) == "power:PWR_FLAG"}
    _auto_flagged = {ps.net for ps in geometry.power_symbols
                     if ps.net not in driven_power_nets}
    _already_flagged = _has_explicit_flag | _auto_flagged
    for _net in circuit.nets:
        _nm = _net.name
        if _nm not in pwr_flag_need or _nm in _already_flagged:
            continue
        _anchor = None
        for _r, _pad in _net.nodes:
            _xy = pin_xy(_r, _pad)
            if _xy is not None:
                _anchor = (_r, _pad, _xy)
                break
        if _anchor is None:
            continue
        _r, _pad, _pin = _anchor
        _ow = pin_outward(_r, _pad)

        def _stub_spot(_pin, _ow, _nm=_nm):
            # Search outward first (flag beyond the pin, away from the body), then the
            # two perpendiculars, at grid multiples — the same clearance discipline
            # _place_flags uses so the flag glyph + its stub clear bodies / foreign
            # pins / other power glyphs and never rake a pin column.
            _perp = (-_ow[1], _ow[0])
            for _dx, _dy in (_ow, _perp, (-_perp[0], -_perp[1])):
                for _mag in (5.08, 7.62, 10.16):
                    _cand = (round((_pin[0] + _dx * _mag) / _GRID_MM) * _GRID_MM,
                             round((_pin[1] + _dy * _mag) / _GRID_MM) * _GRID_MM)
                    _fp = _pwr_footprint(_cand, _ow, _nm)
                    if focc.collides(_fp, net=_nm,
                                     kinds=frozenset({"body", "power", "title"})):
                        continue
                    if focc.segment_collides(_pin, _cand, net=_nm,
                                             kinds=frozenset({"body", "pin", "pwrstub"})):
                        continue
                    if any(_segs_cross(_pin, _cand, _a, _b)
                           for _a, _b in _flag_obstacle_segs):
                        continue
                    return _cand
            return None

        _fa = _stub_spot(_pin, _ow)
        if _fa is None:
            # SR-2017: the coincident fallback below is taken unchecked. When it would
            # draw the flag into a FOREIGN rail's glyph, anchor on another pin of the
            # net instead. No such overlap ⇒ this branch does nothing.
            _met = flag_meets_foreign_glyph(geometry.power_symbols, _nm, _pin)
            _alt = _met and reanchor_off_foreign_glyph(
                geometry.power_symbols, _nm,
                [(_r2, _p2, pin_xy(_r2, _p2), pin_outward(_r2, _p2))
                 for _r2, _p2 in _net.nodes
                 if (_r2, _p2) != (_r, _pad) and pin_xy(_r2, _p2) is not None],
                _stub_spot)
            if diag is not None and _met:
                diag.record(
                    component="pwr_flag", subject=_nm,
                    decision="reanchored" if _alt else "held_on_foreign_glyph",
                    rule="flag_off_foreign_glyph",
                    rationale=(f"PWR_FLAG coincident with {_r}.{_pad} would overlap the "
                               f"{_met!r} glyph; "
                               + (f"anchored on {_alt[0]}.{_alt[1]} instead" if _alt else
                                  "no other pin of the net is clear, left there")))
            if _alt:
                _r, _pad, _pin, _ow, _fa = _alt
        if _fa is not None:
            geometry.wires.append(WireSeg(a=_pin, b=_fa, net=_nm))
            geometry.power_symbols.append(PowerSym(
                at=_fa, net=_nm, outward=_ow, sym_at=_fa, stub=[],
                lib="power:PWR_FLAG"))
            focc.add(_pwr_footprint(_fa, _ow, _nm), kind="power")
            focc.add_segment(_pin, _fa, net=_nm, kind="wire")
            _flag_obstacle_segs.append((_pin, _fa))
        else:
            # Nothing cleared — coincident fallback (pin length 0). The flag pin
            # sits on the member pin, directly bonded; no stub, no junction.
            geometry.power_symbols.append(PowerSym(
                at=_pin, net=_nm, outward=_ow, sym_at=_pin, stub=[],
                lib="power:PWR_FLAG"))
            focc.add(_pwr_footprint(_pin, _ow, _nm), kind="power")
        _already_flagged.add(_nm)


def _stage_flag_place(
    opts: _RunOptions,
    *,
    geometry,
    focc,
    driven_power_nets,
    pwr_pin_owner,
    _busy_nodes,
    _flag_obstacle_segs,
    parts,
    catalog,
    diag,
):
    """PWR_FLAG placement, last: place the planned flags against the flag occupancy, then (when any
    flag was placed) the de-stack and re-check pass that keeps a flag off another glyph, a wire
    or a busy node.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    power_avoid_wires = opts.power_avoid_wires
    _place_flags(geometry.power_symbols, focc, driven_power_nets, pwr_pin_owner,
                 _busy_nodes, _flag_obstacle_segs, avoid_wires_hard=power_avoid_wires)
    # Score-gate: a de-stacked flag must never introduce a lethal/HARD (e.g. the
    # glyph landing on a foreign annotation, which the placement occupancy can't
    # foresee because the serializer re-places annotations). Score the artifact
    # WITH the flags; if any lethal/HARD appears, revert ALL flags to coincident
    # (the corpus floor is lethal=HARD=0, so absolute >0 is a regression). This is
    # the same cascade-proof revert the wire-hygiene passes use.
    if any(ps.flag_at is not None for ps in geometry.power_symbols):
        import tempfile as _tf
        from functools import partial as _partial_flag

        # destack_annotations=False / snap_wires=False — internal score-gated pass
        # (see _ser_wh note): reads raw routed geometry, byte-stable vs final emit.
        from .serialize import serialize as _ser_flag_raw
        _ser_flag = _partial_flag(_ser_flag_raw, destack_annotations=False,
                                  snap_wires=False)
        from ..sch.boundary_score import score_schematic as _score_flag
        _saved = [(ps, ps.flag_at, ps.flag_stub) for ps in geometry.power_symbols
                  if ps.flag_at is not None]
        _revert, _reason = False, ""
        _fpath = None
        try:
            _txt = _ser_flag(geometry, parts, catalog, paper="A4",
                             driven_power_nets=driven_power_nets)
            with _tf.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as _fh:
                _fh.write(_txt)
                _fpath = _fh.name
            # Phase 4 (2026-06-09): keep the PRE-Phase-4 detector surface explicit
            # (net_merge / wire_over_pin_stub / wire_body_lethal OFF) so this PWR_FLAG
            # de-stack gate's lethal/HARD revert test is byte-unchanged — a pre-existing
            # rake or crossing must not newly trip the revert and perturb flag emission.
            _flex = _score_flag(_fpath, detect_net_merge=False,
                                # SR-1534-SR-1536 emit frame pinned, see _ship_frame_lex_cost
                                detect_overlay_short=False, detect_ink_overlaps=False,
                                detect_text_eclipse=False,  # SR-1559
                                detect_unconnected_wire_endpoints=False,  # SR-2156 emit frame
                                detect_wire_over_pin_stub=False,
                                detect_wire_body_lethal=False).lex_tuple()
            if _flex[0] > 0 or _flex[1] > 0:
                _revert, _reason = True, f"lethal/HARD {_flex}"
            # SR-624: this gate used to ALSO compare `kicad-cli sch erc` error counts
            # between the de-stacked and coincident emits, reverting when the
            # de-stack "increased" them. That made the emitted .kicad_sch a function
            # of an external binary's run-to-run behaviour, breaking the
            # `_run_once` purity contract the whole golden harness rests on (see
            # verification/emit_cache.py). MEASURED 2026-07-27 on the macOS runner:
            # kicad-cli 10.0.1 returns a DIFFERENT pin_not_connected count for the
            # SAME file across runs — 22 of 600 invocations reported 0 where the
            # rest reported 1, every one with returncode 0 and a complete JSON
            # report, so `_erc_errcount` could not tell a bad measurement from a
            # good one. When the coincident baseline drew the 0, `1 > 0` reverted
            # every flag on the sheet and test_emit_golden_fast[opamp_noninverting]
            # went red — 4/150 emits at 8e557475, 7/150 at 61134369 (SR-615's head),
            # i.e. a pre-existing flake, not that PR's regression.
            #
            # Dropping it is byte-identical on a reproducible kicad-cli: all 93
            # committed canon goldens were re-emitted with the ERC comparison
            # neutered and NOT ONE changed — including dual_ldo_power_tree and
            # crystal_rotated, the two fixtures its comment cited as its reason to
            # exist. `_place_flags`'s later `busy_nodes` guard (de-stack only at
            # clean, single-stub power nodes) had already subsumed it.
            #
            # If the floating-pin case ever needs a guard again it must be a
            # deterministic in-process check in boundary_score, NOT another
            # shell-out: an emitter that consults kicad-cli can never satisfy the
            # byte-identity gates. The verification tier is where kicad-cli belongs.
        except Exception:
            _revert, _reason = True, "serialize/score failed"
        finally:
            if _fpath is not None:            # clean the score-gate temp sch (no unlink before)
                try:
                    os.unlink(_fpath)
                except OSError:
                    pass
        if _revert:
            for ps in geometry.power_symbols:
                ps.flag_at = None
                ps.flag_stub = []
            if diag is not None:
                diag.record(component="power_flag", subject="(sheet)",
                            decision="reverted", rule="flag_destack_guard",
                            rationale=f"de-stack reverted ({_reason}) → coincident")


def _stage_crossing_reroute(
    opts: _RunOptions,
    *,
    routed_hops,
    spec,
    geometry,
    _hop_wires_end,
    _pre_hop_wires,
    parts,
    catalog,
    driven_power_nets,
    circuit,
    pin_tips,
    router,
    diag,
):
    """R2-3 crossing-aware reroute: with the full geometry in place, flip routed-hop elbows to
    remove different-net wire crossings, accepting a flip only when the production boundary
    score of the whole serialized artifact strictly improves.

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    # --- R2-3: crossing-aware reroute pass (score-gated) ---------------------
    # Now that the FULL schematic geometry exists (wires + labels + power +
    # no-connects), flip routed-hop elbows to remove different-net wire crossings
    # — but gate each flip on the PRODUCTION boundary_score of the whole
    # serialized artifact. A flip is accepted iff it strictly lowers the lex
    # tuple, so it can never raise lethal/HARD and never trades a crossing for an
    # equal-or-worse soft/cosmetic (wire_over_pin_text, sub-threshold graze).
    if routed_hops and (any(len(h.points) >= 3 for h in routed_hops)
                        or any(_hop_rakes(h) for h in routed_hops)):
        from ..sch.boundary_score import build_critical_attach_plan as _build_ca_plan

        # S5.3 (SR-197): spec half of the critical-attach derivation, built ONCE
        # for the whole hop-reroute candidate loop (spec is fixed). None → the
        # per-call derive rebuilds it — byte-identical either way.
        try:
            _ca_plan = (_build_ca_plan(spec.get("parts") or [],
                                       spec.get("nets") or [])
                        if spec is not None else None)
        except Exception:
            _ca_plan = None

        # Capture the wires AFTER the hop block ONCE (power rails + label stubs,
        # appended downstream). Rebuilding from a live ``geometry.wires`` slice
        # is a bug: a trial candidate with a different segment count shifts the
        # suffix indices, corrupting later rebuilds.
        _post_hop_wires = list(geometry.wires[_hop_wires_end:])

        def _rebuild_hop_wires() -> None:
            rebuilt = list(_pre_hop_wires)
            for hop in routed_hops:
                for j in range(len(hop.points) - 1):
                    rebuilt.append(
                        WireSeg(a=hop.points[j], b=hop.points[j + 1], net=hop.net))
            geometry.wires[:] = rebuilt + _post_hop_wires

        # S5.4 (SR-197): these gates used to serialize to a TEMP FILE and re-parse
        # per candidate (score_schematic). build_pool_from_geometry(destack=False)
        # is byte-identical to that exact frame's pool — the serialize call here
        # was destack_annotations=False + snap_wires=False, which is the S3-c
        # contract frame (validated 17/17 corpus + held-out sonde_u/esp_prog) —
        # so scoring in memory preserves every accept/reject decision while
        # skipping serialize + disk round-trip. The score_pool call mirrors
        # score_schematic's exactly (same ca/pin_nets/dcdc + detector flags);
        # pin_nets/dcdc are pure functions of the fixed spec → hoisted.
        _score_fn, _score_fn_rake = _stage_reroute_scorers(
            opts,
            spec=spec,
            geometry=geometry,
            parts=parts,
            catalog=catalog,
            driven_power_nets=driven_power_nets,
            _ca_plan=_ca_plan,
            circuit=circuit,
            _pre_hop_wires=_pre_hop_wires,
            _post_hop_wires=_post_hop_wires,
            pin_tips=pin_tips,
            _rebuild_hop_wires=_rebuild_hop_wires,
        )

        routed_hops, _rb, _ra = resolve_pin_stub_rakes(
            routed_hops, router=router, diag=diag, score_fn=_score_fn_rake)
        _rebuild_hop_wires()
        if _rb != _ra:
            diag.record(
                component="routing", subject="(sheet)", decision="unrake_pass",
                rule="wire_over_pin_stub",
                rationale=f"pin-stub rakes {_rb}->{_ra}",
                features={"before": _rb, "after": _ra})

        routed_hops, _xb, _xa = resolve_inter_net_crossings(
            routed_hops, diag=diag, score_fn=_score_fn)
        _rebuild_hop_wires()  # leave geometry holding the accepted hop set
        if _xb != _xa:
            diag.record(
                component="routing", subject="(sheet)", decision="uncross_pass",
                rule="inter_net_crossing",
                rationale=f"inter-net wire crossings {_xb}->{_xa}",
                features={"before": _xb, "after": _xa})


def _stage_reroute_scorers(
    opts: _RunOptions,
    *,
    spec,
    geometry,
    parts,
    catalog,
    driven_power_nets,
    _ca_plan,
    circuit,
    _pre_hop_wires,
    _post_hop_wires,
    pin_tips,
    _rebuild_hop_wires,
) -> tuple:
    """The R2-3 scorers: the in-memory gate score over the geometry's obstacle pool, the
    foreign-contact count, and the hop scorers the rake and crossing resolvers call (production
    lex, with the rake-aware variant).

    Extracted verbatim from ``_run_once`` (SR-1669).
    """
    from ..sch.boundary_score import _dcdc_loop_nets_from_spec as _dcdc_of
    from ..sch.boundary_score import _pin_nets_from_spec as _pn_of
    from ..sch.boundary_score import _spec_get as _sget
    from ..sch.boundary_score import derive_critical_attachments as _derive_ca
    from ..sch.boundary_score import pin_xy_from_pool as _pin_xy
    from ..sch.boundary_score import score_pool as _score_pool
    from ..sch.obstacle_pool_from_geometry import (
        build_pool_from_geometry as _pool_from_geom,
    )
    _sfn_pin_nets = _pn_of(spec)
    _sfn_dcdc = _dcdc_of(spec)

    def _inmem_gate_score(detect_wire_over_pin_stub: bool):
        pool = _pool_from_geom(geometry, parts, catalog,
                               driven_power_nets=driven_power_nets,
                               destack=False)
        ca = (_derive_ca(_sget(spec, "parts", []) or [],
                         _sget(spec, "nets", []) or [],
                         _pin_xy(pool), plan=_ca_plan)
              if spec is not None else None)
        return _score_pool(pool, critical_attachments=ca,
                           pin_nets=_sfn_pin_nets, dcdc_loop_nets=_sfn_dcdc,
                           detect_net_merge=True,
                           detect_wire_over_pin_stub=detect_wire_over_pin_stub,
                           detect_wire_body_lethal=False)

    # SR-715: the net-FUSING contact class both gate detectors are blind to.
    # ``detect_net_merge`` (like the in-process netlist tier) reasons about
    # wire ENDPOINTS meeting endpoints; neither tests an endpoint against
    # another segment's INTERIOR. KiCad bonds exactly that, so a rerouted
    # trunk that comes to rest ON a foreign net's label-stub tip silently
    # fuses the nets — ERC-clean, in-process-netlist-clean, caught only by
    # kicad-cli. tps56a37: the FB trunk settled at y=109.22 across the VIN
    # and VOUT stub tips (placed earlier, on then-clear space), fusing
    # FB+VIN+VOUT into one 12-pin net.
    #
    # Deliberately the CONTACT bar (endpoint/corner coincidence + collinear
    # overlap), NOT ``segment_is_foreign_wire_contact`` — that one also
    # counts a proper X-crossing, which KiCad does NOT bond without a
    # junction. Folding crossings in here would fight the very pass this
    # gates (``resolve_inter_net_crossings``) and churn the corpus; only the
    # bonding class belongs in the lethal tier.
    _gate_pin_net = {(r, str(pad)): n.name
                     for n in circuit.nets for r, pad in n.nodes}

    def _foreign_contacts() -> int:
        """Number of (hop segment, foreign wire) BONDING pairs in the current
        candidate geometry.

        Scoped to the hop slice — the only geometry a candidate varies, so
        contacts among the fixed pre/post wires are constant and cancel in the
        lex compare — which also keeps this O(hops x wires) rather than O(W^2)
        inside a per-candidate reroute loop. Counted per PAIR, not per wire: a
        trunk resting on two foreign stubs must score strictly worse than one
        resting on one, or the gate cannot rank the partial fixes.

        Net identity comes from :class:`WireNetResolver`, never
        ``WireSeg.net`` (template wires carry qualified internal names for the
        same physical net). The resolver iterates in a stable order, so this
        cannot reintroduce cross-process drift."""
        from .layer1_geometry.foreign_wire import WireNetResolver
        from .serialize import _seg_foreign_contact
        try:
            ws = list(geometry.wires)
            lo, hi = len(_pre_hop_wires), len(ws) - len(_post_hop_wires)
            if hi <= lo:
                return 0
            res = WireNetResolver(geometry, pin_net=_gate_pin_net,
                                  pin_tips=pin_tips)
            n = 0
            for w in ws[lo:hi]:
                wnet = res.net_of_wire(w)
                for o in ws:
                    if o is w or res.net_of_wire(o) == wnet:
                        continue
                    if _seg_foreign_contact((w.a, w.b), (o.a, o.b)):
                        n += 1
        except Exception:
            return 0
        else:
            return n

    def _with_contacts(lex: tuple) -> tuple:
        """Fold the bonding-contact count into ``lex``'s LETHAL position, so
        it composes with the existing compare instead of adding a second
        accept rule: a candidate that ADDS a contact scores strictly worse and
        is rejected; one that REMOVES a pre-existing contact is rewarded.
        Contact-free geometry leaves the tuple untouched ⇒ byte-identical."""
        n = _foreign_contacts()
        return (lex[0] + n, *lex[1:]) if n else lex

    def _score_fn(_hops) -> tuple:
        _rebuild_hop_wires()
        try:
            # Phase 4 (2026-06-09): keep the PRE-Phase-4 detector surface
            # explicit (wire_over_pin_stub / wire_body_lethal OFF) for this
            # intra-pipeline hop-reroute gate, so its accept/reject lex compare
            # — and the emitted hop wires — are byte-unchanged. The canonical
            # default-ON surface is for the FINAL artifact (selector/scorecard/
            # emit-block), not the in-flight cleanup gates.
            return _with_contacts(_inmem_gate_score(False).lex_tuple())
        except Exception:
            return (9, 9, 9, 9)  # build/score failure → never accept

    def _score_fn_rake(_hops) -> tuple:
        # Same in-memory serialize+score as _score_fn, but with
        # wire_over_pin_stub ON — the rake pass must SEE the rakes it targets
        # (and balance them lexicographically against any crossing/pierce a
        # beyond-tip reroute introduces). detect_wire_body_lethal stays OFF to
        # match the final-artifact surface used by the floor. Returns
        # ``(lex_tuple, rake_count)``: the pass accepts only when the FAITHFUL
        # rake count strictly drops AND the lex tuple does not rise, so a coarse
        # strict-obstacle over-flag on a rake-free hop can never cause byte churn.
        _rebuild_hop_wires()
        try:
            sc = _inmem_gate_score(True)
            rakes = sum(1 for v in sc.all() if v.kind.value == "wire_over_pin_stub")
            return (_with_contacts(sc.lex_tuple()), rakes)
        except Exception:
            return ((9, 9, 9, 9), 99)

    # Rake pass FIRST (push raking trunks beyond the pin tips), then the
    # crossing pass mops up any inter-net crossing a beyond-tip reroute left.
    return _score_fn, _score_fn_rake
