"""MCP tools — routing.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.route.autorouter.routability import krt_pin_status, krt_pin_warning
from silkrein.route.autorouter.routability_diagnose import PROBE_TIMEOUT_S
from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    FreeroutingJarBackend,
    KiCadRoutingToolsBackend,
    _add_teardrops,
    _autoroute,
    _cooperative_route,
    _delete_tracks,
    _diagnose_routability,
    _list_router_backends,
    _list_unrouted_nets,
    _repair_planes,
    _route_diff_pairs,
    _route_length_matched,
    _route_planes,
    _stitch_planes,
    _strip_tracks_and_vias,
    mcp,
)
from silkrein.server.result_detail import summarize_autoroute


def _stamp_absent_route_nets(res, pcb_path, route_nets):
    """SR-3170: name each literal ``route_nets`` entry that is no net on the board in
    ``route_nets_absent`` (+ a warning), and return ``res``. A spec's auto-named net
    can be on the board under KiCad's name (SR-2943); a name that matches nothing would
    otherwise pass silently."""
    if not route_nets or not isinstance(res, dict):
        return res
    from silkrein.layout.authoring.pcb.board_net_names import absent_net_names
    try:
        absent = absent_net_names(pcb_path, route_nets)
    except OSError:
        return res
    if absent:
        res["route_nets_absent"] = absent
        res["warnings"] = [*(res.get("warnings") or []),
                           (f"route_nets names {absent} — no such net on this board, "
                            "so those entries matched nothing")]
    return res


def _board_route_constraints(pcb_path):
    """The routing constraints read off the board's own project (#335, #338).

    Returns ``(imp_rules, board_keepouts, iso_rules)``: the SR-544 impedance
    widths, the SR-547 ``allow_nets`` keep-out corridors and the SR-751
    isolation rules, read by :mod:`silkrein.route.autorouter.board_constraints`
    (the router reads the same when a caller passes none). Raises
    ``NetsNotReadable`` (SR-1931) when the corridors cannot be rebuilt.
    """
    from silkrein.route.autorouter.board_constraints import read_board_constraints
    got = read_board_constraints(pcb_path)
    return got["si_impedance_widths"], got["board_keepouts"], got["isolation_rules"]


def _stamp_route_constraints(result, imp_rules, board_keepouts, routed):
    """Carry the corridors and the post-route impedance audit on ``result``."""
    if not isinstance(result, dict):
        return result
    if board_keepouts:
        result["board_keepout_corridors"] = board_keepouts
    if imp_rules and routed:
        from silkrein.analysis.analysis.layout_rules import check_impedance_widths
        result["impedance_widths"] = check_impedance_widths(routed, imp_rules)
    return result


def _record_origin(res, pcb_in):
    """#194: a board written under a name the stem rule cannot follow back (a
    custom ``out_pcb``) gets an origin record naming ``pcb_in``'s schematic, so
    every tool that reads the routed board finds it. The default
    ``<stem>.routed.kicad_pcb`` needs none and gets none. ``res["origin_record"]``
    names a record written. Also says (``zone_ids``) that the routed board's zones
    carry new ids, when its refill had to give them some."""
    out = (res.get("pcb_out") or res.get("out_pcb")) if isinstance(res, dict) else None
    if out and Path(out).is_file():
        from silkrein.core.schematic import record_origin_schematic
        rec = record_origin_schematic(out, pcb_in)
        if rec is not None:
            res["origin_record"] = str(rec)
        from silkrein.core.zone_ids import note_output
        note_output(res, pcb_in, out)
    return res


def _stamp_krt_pin_warning(res):
    """Attach the SR-1315 KRT-pin warning to a result dict, if one applies.

    A routing verdict read off the wrong KRT is not a weaker verdict, it is a
    DIFFERENT one — SR-1074 reproduced as 2 FAILED on the pinned v0.18.2 and 11
    passed on the legacy v0.15.11 (SR-1111). So the substitution has to travel
    with the result rather than only being discoverable by asking.

    Non-fatal and never raises: an unresolvable checkout is `available()`'s
    story to tell, and a diagnostic must not fail because its self-check did.
    """
    if not isinstance(res, dict):
        return res
    try:
        warn = krt_pin_warning()
    except Exception:                      # self-check must never raise
        return res
    if warn:
        res["krt_pin_warning"] = warn
        res.setdefault("warnings", []).append(warn)
    return res


@mcp.tool()
def autorouter_diagnostics() -> dict:
    """Report whether the Freerouting backend is available + what JAR/JRE it found.

    Use before calling ``autoroute`` to surface missing dependencies up front.
    """
    backend = FreeroutingJarBackend()
    ok, reason = backend.available()
    return {
        "backend": backend.name,
        "version": backend.version,
        "available": ok,
        "reason": reason,
    }


@mcp.tool()
def list_unrouted_nets(pcb_path: str, sample_pads_per_net: int = 3) -> dict:
    """Summarize nets with missing pad-to-pad connections on ``pcb_path``.

    Driven by ``kicad-cli pcb drc``'s ``unconnected_items``, grouped by net
    name. Great for "what's left to route?" questions without reading raw
    DRC JSON. Works offline — doesn't need KiCad's editor open.
    """
    return _list_unrouted_nets(pcb_path, sample_pads_per_net=sample_pads_per_net)


@mcp.tool()
@records.routes()
def cooperative_route(
    pcb_path: str,
    out_pcb: Optional[str] = None,
    route_nets: Optional[list[str]] = None,
    timeout_s: float = 600.0,
    allow_plane_layer_routing: bool = False,
) -> dict:
    """Route a board with Freerouting, then have KiCadRoutingTools finish the
    residual nets it can — dispatched by the routability diagnosis.

    Both stages keep signal tracks off the board's plane layers (SR-1824; see
    ``autoroute`` for the rule) unless ``allow_plane_layer_routing=True``;
    ``plane_layers`` in the result reports what was treated as a plane.

    Freerouting routes the whole board; the KRT diagnosis classifies each
    leftover net as *congestion* (blocked by routed copper) or *placement-bound*
    (boxed in by neighbours). KRT then finishes the congestion-class nets via
    native per-net routing while Freerouting's copper is locked immovable;
    placement-bound nets are reported as ``needs_placement`` — no router can
    close them (use the placement loop). On ground-poured boards pass
    ``route_nets=["*", "!GND"]``. Returns the per-stage result incl. ``closed``,
    ``final_residual``, and ``needs_placement``.

    **The finish is adopted on the fab-legal verdict (SR-1864; this tool since
    SR-1903)** — the same gate ``autoroute(cooperative=True)`` applies. The
    Freerouting board and the finished board are each refilled and DRC'd
    against the INPUT board's rules files; the finish is kept iff it leaves
    fewer unconnected items AND adds no DRC error the Freerouting board lacks.
    A finish that routes more but adds errors has the offending closures taken
    out (SR-1933: the track or via each added error names, and the run of finish
    copper hanging off it — the net's clean closures stay), then any net that
    still offends rolled back whole to its Freerouting copper, graded again at
    each step; if it still adds errors, ``pcb_out`` is the Freerouting board
    (``stage: "krt_finish_rejected"``). ``adoption`` reports it: ``adopted``,
    ``fr_unrouted`` / ``finished_unrouted``, ``errors_added_by_type``,
    ``rolled_back_closures`` (``net``, ``tracks``, ``vias``, ``errors``,
    ``at``), ``rolled_back_nets``, ``rejected_reason``. The rules files beside the
    returned board are the input's, byte for byte.

    **Read ``drc_clean``, not ``ok``.** ``ok`` means a board was produced.
    ``drc_clean`` is the verdict — zero unconnected items AND zero DRC errors
    on the board in ``pcb_out``, graded against the input board's rules —
    and ``not_clean_reasons`` says why it is False. ``drc_errors_by_type``,
    ``drc_errors_added_by_type`` and ``unconnected_after`` carry the counts.
    ``netclass_floor_check`` / ``warnings`` name any net class in the board's
    ``.kicad_pro`` that is below the project's own design-rule minimums (the
    router would lay it sub-fab; the project file is not changed).

    **The board's own rules are what grade it.** KRT ends a run by
    rewriting the output board's sibling ``.kicad_pro`` down to the floors it
    actually laid — net classes lowered, eight DRC categories demoted to
    ``ignore`` — which would make the routed board grade clean against a floor
    the route itself moved. That is suppressed, so any copper KRT's per-net
    rescue laid below the run's geometry shows up honestly in DRC. When that
    happens the result names it: ``sub_rule_rescued`` (which nets) and
    ``min_clearance_used`` (the tightest clearance any step laid). Treat a
    non-empty ``sub_rule_rescued`` as a decision — accept the tighter copper or
    re-place — not as noise.
    """
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    opts = {"allow_plane_layer_routing": True} if allow_plane_layer_routing else None
    return stamp_clean_verdict(_cooperative_route(
        pcb_path, out_pcb=out_pcb, route_nets=route_nets, timeout_s=timeout_s,
        fr_options=opts, krt_options=opts))


@mcp.tool()
def router_backends() -> list[dict]:
    """The routers: availability, capabilities, and the dials each one honours.

    Each entry: ``{name, engine, version, available, reason, capabilities,
    dials}``. ``engine`` is the ``engine=`` value.

    **``dials``** (#143): what an agent may change on that router. ``set`` is
    the field of ``route_with_intent``'s intent, with ``values``, ``default``,
    the router's own setting (``native``), the measured ``effect`` and the
    ``explain_route`` causes it ``treats``. Changing the engine moves the
    result far more than any price.

    **External routers (SR-3283)** carry ``router.external``: ``topola``
    (DSN/SES), ``gridless`` and ``trouting`` (``.kicad_pcb``), plus any in the
    JSON file named by ``$SILKREIN_ROUTERS``. Each is a valid
    ``best_arms`` value, found via its env var or default path; absent →
    ``available: false`` with where it looked. Graded like KRT.
    ``trouting`` is a default ``best`` arm (won 3/10 bench boards with 0 DRC
    errors; slowest arm, minutes on 30+ parts; install:
    ``.github/provision_trouting.py``). GridLess adds clearance errors on dense
    boards; Topola is not yet usable.

    **Two-stage engines (SR-3389):** ``trouting_then_krt`` (a default ``best``
    arm), ``trouting_then_fr``, ``fr_then_trouting``, ``krt_then_trouting``,
    ``gridless_then_fr``, ``gridless_then_trouting``: A routes, B finishes
    around A's locked copper (A's error nets ripped first).

    **Trouting's budget (SR-3324):** it writes its board only at the end and
    nothing when killed, so it is told ``--max-minutes`` at least 180 s
    short of ``timeout_s`` (``backend_result.stats.deadline``). Each ``best``
    arm gets the whole ``timeout_s``. On solar_charger (115 parts) 600 s
    gives a routed board; 1800 s a fab-clean one.
    """
    return _list_router_backends()


@mcp.tool()
def routability_diagnostics() -> dict:
    """Report whether the KiCadRoutingTools diagnostic backend is available.

    Use before ``diagnose_routability`` to surface a missing/unbuilt checkout
    up front. KRT is a diagnostic probe AND a production arm since SR-1451
    (``autoroute(engine="krt"|"best")``);
    install via github.com/drandyhaas/KiCadRoutingTools + ``build_router.py``
    and point ``KICAD_ROUTING_TOOLS_DIR`` at it.
    """
    backend = KiCadRoutingToolsBackend()
    ok, reason = backend.available()
    # SR-1315: available-and-wrong is the dangerous state. A worktree checkout
    # leaves the submodule empty, discovery falls back to ~/.local/opt, and the
    # run reports a version nobody chose — so say which KRT this is.
    pin = krt_pin_status(backend.dir)
    out = {
        "backend": backend.name,
        "version": backend.version,
        "dir": str(backend.dir) if backend.dir else None,
        "available": ok,
        "reason": reason,
        "pinned": pin["pinned"],
        "resolved": pin["resolved"],
        "matches_pin": pin["matches"],
    }
    warn = krt_pin_warning(backend.dir)
    if warn:
        out["warning"] = warn
        out["remedy"] = pin["remedy"]
    return out


@mcp.tool()
def diagnose_routability(
    pcb_path: str,
    route_nets: Optional[list[str]] = None,
    grid_step: Optional[float] = 0.05,
    clearance: Optional[float] = None,
    track_width: Optional[float] = None,
    max_ripup: int = 8,
    timeout_s: float = PROBE_TIMEOUT_S,
    check_stability: bool = False,
    confirm_pour: str | None = None,
    confirm_width_mm: float | None = None,
) -> dict:
    """Explain WHY nets can't route on ``pcb_path`` — placement vs congestion —
    and WHERE: which pad, hemmed by which pad or track, in board millimetres.

    READ-ONLY probe via KiCadRoutingTools (the input board is never modified;
    the routed output is discarded). Unlike ``list_unrouted_nets`` (which only
    lists what's *currently* disconnected), this attempts to route and reports
    each failed net in ``failed``:

    * ``failed_pads`` — ``[{component, pad, pos_mm}]``, the pads left
      unconnected.
    * ``stuck_at`` — where the search died: ``{side: source|target, pos_mm,
      layer, component, pad, iterations, neighbors_blocked: [n, 8]}``.
    * ``blocking_objects`` — what the router named in the way, resolved on the
      board: ``{kind: pad|track|via|keepout_zone, net, ref, pad, pos_mm, layer,
      origin, distance_mm, evidence}``. ``origin`` is ``footprint`` (a part's
      pad), ``probe_laid`` (a track THIS PROBE routed a moment earlier — the
      input board did not have it) or ``pre_existing`` (copper already on the
      board). A track also carries ``segment_mm``; a pad carries
      ``same_footprint`` (it is a neighbouring pin of the stuck pad's own
      part); an entry the board could not resolve carries ``unresolved`` and
      ``pos_mm: null`` rather than a guessed position. ``evidence`` is
      ``adjacent_to_stuck_cell`` / ``static_blockers`` (named objects) or
      ``committed_copper`` (a candidate list — any one of them may be the
      decisive blocker). ``blockers`` is the flat list of the nets involved.
    * ``placement_bound`` — ``true`` only when a static blocker is named (a
      footprint pad, pre-existing copper, a keep-out): no router can fix it
      with that copper held — ``boxed_by`` says whether the *placer* can.
      ``false`` when the blocker is congestion, including
      the probe's own track (a different net order could close it — do not
      move parts for it). ``null`` when the probe cannot say;
      ``placement_bound_reason`` says why. **Never ``true`` with nothing
      named** — those nets are listed under top-level ``undetermined``, not
      ``placement_bound``. ``krt_verdict`` is the router's own word.
    * ``boxed_by`` — whose copper boxes the pad, i.e. who can change it:
      ``other_parts`` (another part's pad or a keep-out is named: move a
      part), ``own_footprint_pins`` (every static blocker is a neighbouring
      pin of the stuck pad's own part, or pre-existing copper that reaches
      such a pin — its escape, ``of_pin`` on the object: a pin-pitch /
      design-rule limit, moving parts will not change it),
      ``pre_existing_copper`` (no other part's pad; copper the board already
      carried, not traced to the stuck part's pins: re-route that copper, do
      not move a part), ``probe_tracks`` (the router's), or ``null``. All
      three static values are ``placement_bound: true`` — "no router can fix
      it with the board's copper held", which is what the cooperative finish
      does; ``boxed_by``, not ``placement_bound``, says whether the placer is
      the one who can.
    * ``stable`` — ``null`` unless ``check_stability=True``.

    **``check_stability=True``** runs a second probe concurrently under a
    different net order and marks each failure ``stable: true`` (failed under
    both orders) or ``false`` (only under this one — an order effect). The
    ``stability`` block lists both orders, the nets that failed only under the
    alternate order, and both runtimes. It costs a second router process: use
    it before acting on a failure.

    The probe does NOT know which obstacle closes a corridor away from the
    stuck pad (the router inspects only the stuck cell's neighbours), nor
    whether a board edge or keep-out rather than copper blocked it.

    Runtime: seconds on a small board, minutes on a dense fine-pitch one
    (150 s on a 56-pin QFN board, mostly terminal escalation). On boards
    where ground is poured, pass ``route_nets=["*", "!GND"]``
    to suppress GND-as-tracks noise. Keep the ``.kicad_pro`` beside the board:
    without it the probe falls back to generic rules (``rules_source`` says
    which it used). NOT a router — use ``autoroute`` to actually route.

    **Plane layers (SR-1824/SR-1903).** This probe leaves the board's plane layers
    ROUTABLE (placement scoring is calibrated on that), while ``autoroute``
    keeps signal tracks off them. ``plane_layers`` in the result names the
    layers detected as planes (``layers``, per-layer ``detail``),
    ``restricted: false``, and a ``note`` saying they were left routable — so
    on a board with inner planes, a net reported routable here may close only
    across a plane.

    **``confirm_pour``** (SR-2802/SR-2888, off): ``"report"`` routes a thin trace
    (``confirm_width_mm``) through each routed pour net and reports it under
    ``pour_confirm``; ``"require"`` also fails a net no trace joins.

    ⚠ SR-1456: "KRT routes worse on dense fine-pitch boards" is retired (KRT
    0.15.11); on 0.22.0 KRT is at parity on 6 of 7 golds
    (``design/routing_placement_strategy_2026-09-06.md``).
    """
    res = _diagnose_routability(
        pcb_path, route_nets=route_nets, grid_step=grid_step,
        clearance=clearance, track_width=track_width, max_ripup=max_ripup,
        timeout_s=timeout_s, check_stability=check_stability,
        confirm_pour=confirm_pour, confirm_width_mm=confirm_width_mm)
    return _stamp_krt_pin_warning(res)


@mcp.tool()
@records.routes()
def route_diff_pairs(
    pcb_path: str,
    nets: Optional[list[str]] = None,
    out_pcb: Optional[str] = None,
    gap_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    clearance_mm: Optional[float] = None,
    impedance_ohms: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    grid_step_mm: float = 0.1,
    intra_pair_match: bool = False,
    fix_polarity: bool = True,
    polarity_swap_nets: Optional[list[str]] = None,
    gnd_vias: bool = True,
    add_teardrops: bool = False,
    board_edge_clearance_mm: Optional[float] = None,
    schematic_dir: Optional[str] = None,
    followup_single_ended: bool = True,
    verify: bool = True,
    timeout_s: float = 600.0,
    allow_plane_layer_routing: bool = False,
) -> dict:
    """Route differential pairs with KiCadRoutingTools and return a DRC delta.

    **Plane layers (this tool since SR-1903).** Signal tracks stay off the
    board's plane layers (see ``autoroute`` for the rule). The coupled pass
    routes on F.Cu/B.Cu only; the single-ended follow-up is the pass the rule
    restricts, and ``allow_plane_layer_routing=True`` lets it use plane layers
    again. ``result["plane_layers"]`` reports ``layers``, ``detail``,
    ``restricted``, ``segments_added`` and ``signal_segments_on_plane_layers``
    (0 unless something cut a pour — a warning then names it).

    Pair-aware routing (KRT ``route_diff.py``): nets matching ``nets``
    (fnmatch patterns; None ⇒ all pairable nets) are grouped into P/N pairs by
    suffix convention (``_P``/``_N``, ``P``/``N``, ``+``/``-``) and routed as
    **coupled pairs** — side-by-side copper at ``gap_mm`` edge-to-edge, with
    GND return vias dropped at layer changes (``gnd_vias``).

    Omit ``gap_mm`` to get the DRC-consistent auto gap: the board's netclass
    ``diff_pair_gap`` (else KiCad's built-in 0.25 mm), floored at the
    clearance, +10 µm quantization headroom — measured DRC-clean. An explicit
    ``gap_mm`` is honoured exactly; note KiCad applies the board-minimum
    clearance BETWEEN P and N, so a tighter-than-clearance gap will show up in
    the ``drc_delta`` unless the project's rules allow it.
    ``impedance_ohms`` uses the width and gap the build solved for it, else
    KRT's model (``impedance_model``); ``track_width_mm``/``clearance_mm``
    default to the board's own netclass rules (pairs prefer the netclass
    ``diff_pair_width``). ``intra_pair_match`` meanders the shorter of P/N to
    close intra-pair skew.

    **``fix_polarity`` (default on) may swap P/N pad-net assignments** to
    uncross a pair — a mutation beyond copper, reported per pair in
    ``diff_pairs.polarity_swapped``. Pass ``schematic_dir`` (the directory of
    the ``.kicad_sch`` sources) to apply the same swaps to the schematic;
    otherwise reconcile it yourself or pass ``fix_polarity=False``. The
    schematic edit is **in place on the saved sources** and is verified: the
    result carries an ``erc_delta`` (before/after violation counts on the
    root sheet) alongside the DRC delta. ``polarity_swap_nets`` (net patterns)
    narrows which pairs may swap (KRT ≥0.18 only; ignored on older KRT, which
    swaps all eligible pairs). ``via_size_mm``/``via_drill_mm`` set the
    geometry of pair layer-change and GND-return vias (default: KRT's).

    ``add_teardrops`` (default off) adds KiCad teardrop settings to every pad
    on the routed board (KRT ≥0.18.2). ``board_edge_clearance_mm`` sets the
    minimum copper-to-board-edge clearance for the routed copper; omit it to
    honour the board's own ``min_copper_edge_clearance`` constraint.

    Electrically-short / far-apart terminals get peeled off the coupled chain;
    ``followup_single_ended`` (default on) routes them with KRT's single-ended
    pass afterwards, so the returned board is fully attempted. The input board
    is never modified — the routed board lands at ``out_pcb`` (default sibling
    ``<stem>.diff_routed.kicad_pcb``) and ``drc_delta`` carries the
    before/after verification signal. Use ``router_backends`` /
    ``routability_diagnostics`` to check KRT availability first; use
    ``autoroute`` (Freerouting) for whole-board single-ended work.
    """
    return _route_diff_pairs(
        pcb_path, out_pcb=out_pcb, nets=nets, gap_mm=gap_mm,
        track_width_mm=track_width_mm, clearance_mm=clearance_mm,
        impedance_ohms=impedance_ohms, via_size_mm=via_size_mm,
        via_drill_mm=via_drill_mm, grid_step_mm=grid_step_mm,
        intra_pair_match=intra_pair_match, fix_polarity=fix_polarity,
        polarity_swap_nets=polarity_swap_nets,
        gnd_vias=gnd_vias, add_teardrops=add_teardrops,
        board_edge_clearance_mm=board_edge_clearance_mm,
        schematic_dir=schematic_dir,
        followup_single_ended=followup_single_ended, verify=verify,
        timeout_s=timeout_s,
        allow_plane_layer_routing=allow_plane_layer_routing)


@mcp.tool()
@records.routes()
def route_length_matched(
    pcb_path: str,
    nets: Optional[list[str]] = None,
    length_match_groups: Optional[list[list[str]]] = None,
    out_pcb: Optional[str] = None,
    length_match_tolerance_mm: float = 0.1,
    meander_amplitude_mm: float = 1.0,
    time_matching: bool = False,
    time_match_tolerance_ps: float = 1.0,
    impedance_ohms: Optional[float] = None,
    power_nets: Optional[list[str]] = None,
    power_net_widths: Optional[list[float]] = None,
    neckdown_length_mm: Optional[float] = None,
    neckdown_taper_length_mm: Optional[float] = None,
    power_tap_neckdown: bool = True,
    track_width_mm: Optional[float] = None,
    clearance_mm: Optional[float] = None,
    add_teardrops: bool = False,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: float = 0.05,
    max_ripup: int = 8,
    amplitude_fallback: bool = True,
    verify: bool = True,
    timeout_s: float = 600.0,
) -> dict:
    """Route nets with KRT under SI constraints — length/time matching,
    impedance-controlled widths, power neck-down — and return a DRC delta
    plus an independently measured skew report.

    KRT meanders in whole trombone bumps, so a large ``meander_amplitude_mm``
    can overshoot a small deficit while KRT still reports success. When the
    independent measurement catches a miss, ``amplitude_fallback`` (default
    on) walks a short retry ladder — half amplitude, then a sub-bump
    amplitude derived from the measured miss — adopting only a retry that
    verifies matched; ``meander_amplitude_used`` /
    ``amplitude_fallback_used`` in the result record what happened.

    ``length_match_groups`` — pattern groups (e.g. ``[["DQ0","DQ1","DQ2"]]``)
    meander-matched (trombone) to within ``length_match_tolerance_mm``;
    ``time_matching`` grades propagation time (per-layer εeff) against
    ``time_match_tolerance_ps`` instead. ``[["auto"]]`` invokes KRT's DDR4
    byte-lane auto-grouping (routed but not independently verifiable — name
    the groups when you want the verdict). ``meander_amplitude_mm`` bounds
    the trombone height.

    ``impedance_ohms`` — target single-ended Z0: the width the build solved for
    it, else KRT's own per layer; ``impedance_model`` says which and what each
    layer reads. ``power_nets`` glob patterns +
    ``power_net_widths`` (one width per pattern, mm) route power wide with
    automatic pad-entry **neck-down**: taps that can't fit at width re-enter
    at the layer default for ``neckdown_length_mm`` (2.5) with a stepped
    taper over ``neckdown_taper_length_mm`` (0.5).

    ``add_teardrops`` (default off) adds KiCad teardrop settings to every pad
    on the routed board (KRT ≥0.18.2). ``board_edge_clearance_mm`` sets the
    minimum copper-to-board-edge clearance for the routed copper; omit it to
    honour the board's own ``min_copper_edge_clearance`` constraint.

    KRT's own summary reports routing only — the returned ``match_report``
    re-measures each named group's routed lengths **off the output board**
    (converted to delay via εeff) and grades them against the same tolerance;
    ``match_report.all_matched`` is the honest verdict. ``drc_delta`` carries
    the standard before/after verification. The input board is never
    modified; output lands at ``out_pcb`` (default sibling
    ``<stem>.matched.kicad_pcb``). Single-ended only — pairs go through
    ``route_diff_pairs``; whole-board unconstrained work through
    ``autoroute`` (Freerouting routes better on dense boards).
    """
    return _route_length_matched(
        pcb_path, out_pcb=out_pcb, nets=nets,
        length_match_groups=length_match_groups,
        length_match_tolerance_mm=length_match_tolerance_mm,
        meander_amplitude_mm=meander_amplitude_mm,
        time_matching=time_matching,
        time_match_tolerance_ps=time_match_tolerance_ps,
        impedance_ohms=impedance_ohms, power_nets=power_nets,
        power_net_widths=power_net_widths,
        neckdown_length_mm=neckdown_length_mm,
        neckdown_taper_length_mm=neckdown_taper_length_mm,
        power_tap_neckdown=power_tap_neckdown,
        track_width_mm=track_width_mm, clearance_mm=clearance_mm,
        add_teardrops=add_teardrops,
        board_edge_clearance_mm=board_edge_clearance_mm,
        grid_step_mm=grid_step_mm, max_ripup=max_ripup,
        amplitude_fallback=amplitude_fallback,
        verify=verify, timeout_s=timeout_s)


@mcp.tool()
@records.routes()
def route_planes(
    pcb_path: str,
    nets: list[str],
    plane_layers: list[str],
    out_pcb: Optional[str] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    zone_clearance_mm: Optional[float] = None,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    skip_existing_zones: bool = False,
    rip_blocker_nets: Optional[list[str]] = None,
    max_rip_nets: Optional[int] = None,
    reroute_ripped_nets: bool = False,
    power_nets: Optional[list[str]] = None,
    power_net_widths: Optional[list[float]] = None,
    add_gnd_vias: bool = False,
    gnd_via_net: Optional[str] = None,
    gnd_via_distance_mm: Optional[float] = None,
    add_teardrops: bool = False,
    verify: bool = True,
    timeout_s: float = 600.0,
) -> dict:
    """CREATE copper pour planes for nets, with a DRC delta (KRT
    ``route_planes.py``, SR-411 lane 2). It does NOT connect SMD pads on other
    layers to the plane: run ``repair_planes`` on the result for that.

    ``nets`` and ``plane_layers`` pair positionally — one net per layer:
    ``nets=["GND"], plane_layers=["In1.Cu"]`` pours GND on In1. A ``|``-joined
    entry (``nets=["VA19|VA11"]``) shares one layer between several nets as
    Voronoi-partitioned planes. The pour itself joins through-hole pads and
    pads on its own layer, and an exposed / thermal pad gets a via array. Every
    other pad of the net stays open, and ``ok: true`` does not say otherwise:
    read ``drc_after["unconnected_items"]``.

    ``clearance_mm``/``track_width_mm`` default to the board's own netclass
    rules (an explicit clearance additionally acts as a ceiling over every
    netclass). ``board_edge_clearance_mm`` is the zone's board-edge inset
    (default: the board's ``min_copper_edge_clearance``). The tool rips
    no routed nets: ``rip_blocker_nets`` is refused with ``ok: false`` and a
    ``reason``, because KRT takes no names of nets to rip, and
    ``max_rip_nets`` / ``reroute_ripped_nets`` do nothing. ``power_nets`` +
    ``power_net_widths`` (one width per pattern) do nothing either: the pour
    lays no tracks. Leave all five out. ``add_gnd_vias`` drops a GND return via (``gnd_via_net``,
    default GND) next to each signal via lacking one within
    ``gnd_via_distance_mm`` (2.0). ``skip_existing_zones`` keeps an existing
    same-net zone instead of replacing it — for a pure post-route finish prefer
    ``stitch_planes``; to repair a broken pour use ``repair_planes``.

    The input board is never modified — output lands at ``out_pcb`` (default
    sibling ``<stem>.planes.kicad_pcb``) with both rule sidecars, and
    ``drc_delta`` carries the before/after verification (zones are refilled
    first; kicad-cli DRC is zone-blind on unfilled pours).
    """
    return _route_planes(
        pcb_path, nets=nets, plane_layers=plane_layers, out_pcb=out_pcb,
        clearance_mm=clearance_mm, track_width_mm=track_width_mm,
        via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        zone_clearance_mm=zone_clearance_mm,
        board_edge_clearance_mm=board_edge_clearance_mm,
        grid_step_mm=grid_step_mm, skip_existing_zones=skip_existing_zones,
        rip_blocker_nets=rip_blocker_nets, max_rip_nets=max_rip_nets,
        reroute_ripped_nets=reroute_ripped_nets, power_nets=power_nets,
        power_net_widths=power_net_widths, add_gnd_vias=add_gnd_vias,
        gnd_via_net=gnd_via_net, gnd_via_distance_mm=gnd_via_distance_mm,
        add_teardrops=add_teardrops, verify=verify, timeout_s=timeout_s)


@mcp.tool()
@records.routes()
def repair_planes(
    pcb_path: str,
    out_pcb: Optional[str] = None,
    nets: Optional[list[str]] = None,
    plane_layers: Optional[list[str]] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    max_track_width_mm: Optional[float] = None,
    min_track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    zone_clearance_mm: Optional[float] = None,
    board_edge_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    repair_pads: bool = True,
    verify: bool = True,
    timeout_s: float = 600.0,
) -> dict:
    """REPAIR a board's existing copper pours, with a DRC delta (KRT
    ``route_disconnected_planes.py``, SR-411 lane 2).

    Detects pour regions that vias and foreign traces have electrically split
    and bridges them with short wide tracks (width ladder
    ``max_track_width_mm`` 2.0 → ``min_track_width_mm`` 0.2), and — with
    ``repair_pads`` (default on) — taps plane-net pads that have no connection
    to their pour, escalating to fine-pitch parameters where needed.

    Omit ``nets``/``plane_layers`` to auto-detect every net and layer that has
    zones (the usual call); pass them to restrict the repair.
    ``clearance_mm``/``track_width_mm`` default to the board's netclass rules.

    The input board is never modified — output lands at ``out_pcb`` (default
    sibling ``<stem>.plane_repair.kicad_pcb``) with both rule sidecars;
    ``drc_delta`` verifies (zones refilled first). ``plane_repair`` in the
    result reports ``total_regions`` found / ``total_routes`` bridged.
    """
    return _repair_planes(
        pcb_path, out_pcb=out_pcb, nets=nets, plane_layers=plane_layers,
        clearance_mm=clearance_mm, track_width_mm=track_width_mm,
        max_track_width_mm=max_track_width_mm,
        min_track_width_mm=min_track_width_mm,
        via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
        zone_clearance_mm=zone_clearance_mm,
        board_edge_clearance_mm=board_edge_clearance_mm,
        grid_step_mm=grid_step_mm, repair_pads=repair_pads,
        verify=verify, timeout_s=timeout_s)


@mcp.tool()
@records.routes()
def stitch_planes(
    pcb_path: str,
    out_pcb: Optional[str] = None,
    clearance_mm: Optional[float] = None,
    track_width_mm: Optional[float] = None,
    via_size_mm: Optional[float] = None,
    via_drill_mm: Optional[float] = None,
    hole_to_hole_clearance_mm: Optional[float] = None,
    grid_step_mm: Optional[float] = None,
    verify: bool = True,
    timeout_s: float = 600.0,
) -> dict:
    """FINISH a routed board against its existing pours: via-stitch stranded
    plane-net pads down to the fill, with a DRC delta (on
    KRT's engine, SR-411 lane 2).

    The plane-aware finish pass Freerouting does natively: reads the pours
    already on the board, and for each pour-net pad with no connection to it
    drops a stitching via (``via_size_mm``, KRT default 0.45) plus a short
    tap, escalating to a fine-pitch escape via for pads that can't take a
    full-size via; both are raised to the board's min via diameter, drill and
    annular ring (SR-1913). Creates NO new pours — use ``route_planes`` for
    that — and a board without pours is a clean no-op, so it's safe to run
    unconditionally after a route.

    ``clearance_mm``/``track_width_mm`` default to the board's netclass
    rules. The input board is never modified — output lands at ``out_pcb``
    (default sibling ``<stem>.stitched.kicad_pcb``) with both rule sidecars;
    ``drc_delta`` verifies (zones refilled first), and ``via_net_check`` that
    KiCad keeps every new via on its net: ``ok`` is false (``via_net_changed``)
    when it does not, which DRC never reports. The ``stitch`` result block
    reports ``pours``/``plane_nets`` seen and ``vias``/``traces``/
    ``escaped_pads`` added.
    """
    return _stitch_planes(
        pcb_path, out_pcb=out_pcb, clearance_mm=clearance_mm,
        track_width_mm=track_width_mm, via_size_mm=via_size_mm,
        via_drill_mm=via_drill_mm,
        hole_to_hole_clearance_mm=hole_to_hole_clearance_mm,
        grid_step_mm=grid_step_mm, verify=verify, timeout_s=timeout_s)


@mcp.tool()
@records.routes()
def add_teardrops(
    pcb_path: str,
    out_pcb: str | None = None,
    vias: bool = True,
    skip_nets: list[str] | None = None,
) -> dict:
    """Give a ROUTED board teardrops, whichever router drew it, with a DRC delta.

    The last step after ``autoroute`` (which adds none itself). Needs no router:
    it switches KiCad's own teardrop settings on for every pad on a net, and for
    every via unless ``vias=False``, and KiCad draws the copper when it refills
    the zones. Run it again after any re-route.

    ``skip_nets`` are net names or patterns (``["RF_*", "USB_D?"]``) to leave as
    they are: a teardrop widens the line at the pad, which an RF feed or a
    controlled-impedance pair may not want.

    The input board is not modified: the output lands at ``out_pcb`` (default
    sibling ``<stem>.teardrops.kicad_pcb``) with both rule sidecars, its zones
    refilled. ``teardrops.drawn`` counts what KiCad drew. ``drc_delta`` is
    against the input refilled the same way. ``ok`` is false, with a ``reason``,
    when none was drawn (no board is written then), when DRC gave no report, or
    when the board has more unconnected items or errors than before.
    """
    return _add_teardrops(pcb_path, out_pcb=out_pcb, vias=vias, skip_nets=skip_nets)


@mcp.tool()
@records.routes("pcb_in", "pcb_out")
def strip_tracks_and_vias(pcb_in: str, pcb_out: str) -> dict:
    """Rewrite a PCB with every track segment / arc / via removed.

    Preserves footprints, zones, outline, layer stack, netclasses. Used to
    build "unrouted" fixtures for autoroute testing, or to let the agent
    start fresh from a placed-but-unrouted board.
    """
    return _strip_tracks_and_vias(pcb_in, pcb_out)


@mcp.tool()
@records.routes("pcb_in", "pcb_out")
def delete_tracks(
    pcb_in: str,
    pcb_out: str | None = None,
    nets: list[str] | None = None,
    uuids: list[str] | None = None,
    region_mm: list[float] | None = None,
    layers: list[str] | None = None,
    include_vias: bool = True,
    verify: bool = True,
) -> dict:
    """Selectively delete tracks / arcs / vias from a ``.kicad_pcb`` file —
    targeted board repair WITHOUT an open editor (SR-570).

    The headless counterpart of ``ipc_delete_track`` / ``ipc_delete_via``:
    rip up one shorting segment, or a handful of nets, and re-route just
    those with ``autoroute(route_nets=[…])`` / ``cooperative_route`` —
    instead of ``strip_tracks_and_vias`` + full re-route, which discards
    every routing decision on the board.

    At least one filter is required; an item is removed iff it matches ALL
    provided filters (AND semantics):

    - ``nets``: net names (per-net rip-up — the ergonomic form).
    - ``uuids``: exact item uuids (the precise form; ``describe_region`` /
      ``describe_net`` surface them).
    - ``region_mm``: ``[x1, y1, x2, y2]`` bbox — items with any point inside.
    - ``layers``: e.g. ``["F.Cu"]``; a via matches if any span layer is listed.

    ``include_vias=False`` limits deletion to segments/arcs. The input board
    is never modified; output lands at ``pcb_out`` (default sibling
    ``<stem>.repaired.kicad_pcb``). ``verify=True`` returns an honest
    ``drc_delta`` (design-rule sidecars staged, pours refilled). The result
    lists ``removed_uuids`` + ``removed_by_net`` so the repair is auditable.
    """
    return _delete_tracks(
        pcb_in, pcb_out, nets=nets, uuids=uuids, region_mm=region_mm,
        layers=layers, include_vias=include_vias, verify=verify,
    )


def _escape_planner():
    """Layout's BGA escape plan, handed to the router's fanout (SR-3089): the
    router reads it through core's ``escape_plan`` interface, not layout."""
    from silkrein.layout.authoring.pcb.bga_escape import LayoutEscapePlanner
    return LayoutEscapePlanner()


def _route_derived(pcb_path: str, out_pcb: str | None, max_rows: int, pre, **kw) -> dict | None:
    """#446: route a staged copy carrying the board's derived rules (per-pad
    clearance out to the solder-mask opening, net-class vias at the minimum
    ring), restore the board and re-grade it under its own rules. ``None`` when
    the board derives nothing: the caller routes it exactly as before."""
    from silkrein.route.autorouter.derived_rules_stage import route_with_derived_rules
    from silkrein.route.autorouter.orchestrator import default_routed_path
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    result = route_with_derived_rules(
        lambda src, dst: autoroute(src, out_pcb=dst, **kw),
        pcb_path, out_pcb or str(default_routed_path(pcb_path)), verify=kw["verify"],
        engine=kw["engine"], best_arms=kw["best_arms"])
    if result is None:
        return None
    if pre:
        result["placement_preflight"] = pre
    return summarize_autoroute(stamp_clean_verdict(result), max_rows)


@mcp.tool()
@records.routes()
def autoroute(
    pcb_path: str,
    out_pcb: Optional[str] = None,
    passes: Optional[int] = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cooperative: bool = True,
    route_nets: Optional[list[str]] = None,
    board_edge_clearance_mm: float | None = None,
    engine: str = "freerouting",
    best_arms: list[str] | None = None,
    allow_plane_layer_routing: bool = False,
    rules_from: str | None = None,
    allow_builtin_rules: bool = False,
    fanout: str | None = None,
    fanout_options: dict | None = None,
    confirm_pour: bool = False,
    confirm_width_mm: float | None = None,
    max_rows: int = 0,
    placement_preflight: str = "auto",
    derived_rules: bool = True,
) -> dict:
    """Route ``pcb_path`` and return a DRC delta — Freerouting by default (needs
    Java 25+; ``autorouter_diagnostics`` checks it), KiCadRoutingTools or a
    best-of-both by ``engine``.

    **``placement_preflight``** (#370): the placement is checked first (~0.2 s),
    overlaps / shorts / parts off the board in ``result["placement_preflight"]``.
    ``"auto"`` (default, #380) does not route a short / clearance /
    hole-in-courtyard / pad off the board (``error: "illegal_placement"``);
    ``"refuse"`` any error; ``"warn"`` reports and routes; ``"off"`` skips it.
    **``derived_rules``** (#446, on): pads keep other nets out of their solder-mask
    opening and class vias get the minimum ring; ``result["derived_rules"]`` says what.

    **``max_rows``** (#165, default 0 = complete): ``> 0`` cuts ``drc_before`` /
    ``drc_after`` to ``counts`` + that many rows and writes the complete result
    to ``<routed stem>.autoroute.json`` (``full_report``).

    **``fanout``** (SR-2551, default off): ``"bga"`` escapes BGA balls first
    (the ``fanout`` tool; ``fanout_options`` = its options), then routes
    with that copper locked. Report: ``result["fanout"]``.

    **``confirm_pour``** (SR-2888, off): every engine lays a thin trace
    (``confirm_width_mm``, default board min track, if ≥ 0.075) through each
    pour-served net before grading. Report: ``result["pour_confirm"]``.

    **No project, no route:** with no ``<stem>.kicad_pro`` beside
    ``pcb_path`` the result is ``error: "detached_board"``. Pass
    ``rules_from=`` (origin board/project; sidecars staged beside it) or
    ``allow_builtin_rules=True``.

    **Plane layers.** Signal tracks stay OFF the board's plane layers,
    for every engine and for the cooperative finish. An inner layer (never
    F.Cu/B.Cu) is a plane layer when the board's layer table declares it
    ``power`` or when net-carrying zones on it outline at least 50 % of the
    Edge.Cuts bounding box. ``result["plane_layers"]``
    reports ``layers``, per-layer ``detail`` (reason, nets, coverage),
    ``restricted``, ``segments_added`` and ``signal_segments_on_plane_layers``.
    Pass ``allow_plane_layer_routing=True`` to let routers use those layers
    again (a warning then names any tracks added on them). A board with no
    plane layer routes exactly as before.

    **``engine``** — ``"freerouting"`` (default; everything below), ``"krt"``
    (KiCadRoutingTools routes the whole board natively, held to the board's own
    rules with ``--escalation board``, zones refilled, same DRC verdict),
    ``"krt_guarded"`` (``krt`` with the SR-1455 copper-to-hole guard: a per-net
    clearance map that keeps KRT's via-in-pad vias from grazing a foreign
    drill — bench 2026-09-13: a fab-key win on tps65263 only; an arm for
    ``best`` (via ``best_arms``), not a default; needs KRT 0.22+),
    ``"krt_then_fr"`` (KRT first, then Freerouting finishes the residual around
    KRT's copper locked immovable — the inverse of the cooperative finish;
    the FR finish is capped at 180 s, and it needs Freerouting **2.3.0+**: the
    2.2.4 jar KiCad's PCM ships recurses forever on a DSN with fixed wiring
    (freerouting#759), so on that jar the arm refuses at once with
    stage ``fr_unfit_for_locked_copper`` — set ``FREEROUTING_JAR`` to a newer
    jar to enable it, SR-1527), or ``"best"`` (``freerouting``, ``krt``,
    ``krt_then_fr``, ``trouting``, ``trouting_then_krt`` on one board. A board with ZERO DRC
    errors always beats one with errors (SR-1721: a veto tier, because an open net is on the
    result and a copper-to-hole graze fails at the fab), then the lowest ``(unconnected, DRC
    errors, vias, track mm)`` is kept. The result carries ``engine_chosen`` plus an
    ``engines`` census with every arm's key, ``fab_veto``, ``skipped``, stage and
    reason). No single engine wins every board (``design/router_bench/``):
    ``best`` gets each board the router that wins *it*, one run per arm.
    ``cooperative`` applies to the FR arm.

    Any ``router_backends`` name is also an ``engine``.

    **Budgets and timeouts.** Under ``best`` a KRT arm that runs after
    a graded Freerouting arm does not get the whole ``timeout_s``: it gets
    ``min(timeout_s, max(240, min(3 x FR's wall, timeout_s / 2)))`` (rp2040_min:
    the ``krt`` arm ground the full 600 s in KRT's per-net rescue and was
    discarded beside FR's 2-open board). ``krt_then_fr`` is skipped (stage
    ``skipped_krt_timed_out``) when the ``krt`` arm timed out, since its first
    stage is that same run. ``arm_budgets`` and each census row carry
    ``budget_s``, the rule, ``wall_s``, ``timed_out`` and ``partial``. Inside
    any KRT run, 30 % of its budget (if >= 60 s) is held back: a cut run hands
    back the board it last wrote, or, with none, a second run (rescue and
    escalation off) gets the reserve. Each run is told to stop and save before
    the kill, the second at its main pass's end (``checkpoint_stop``). The
    board is DRC-graded as is, with ``timed_out`` / ``partial`` /
    ``timeout_fallback`` / ``krt_progress`` (the cut run's phase and net).
    No board is ``ok: false``, ``stage: "krt_timed_out"``.

    **``best_arms``** (``engine="best"`` only; default ``None`` = the five
    above) names the arms ``best`` runs, e.g.
    ``["freerouting", "krt", "krt_guarded"]`` to let the guard compete. Each
    extra arm is one more route of the same board; an unknown name is a census
    row with its reason, never a crash.

    Exports DSN via KiCad's bundled pcbnew, spawns Freerouting headlessly,
    imports the resulting SES onto a copy of the PCB, and re-runs DRC.

    **Where the board lands.** The input board is never modified. The
    routed board is written to ``out_pcb``, default the sibling
    ``<stem>.routed.kicad_pcb`` next to ``pcb_path`` (overwritten on a re-run),
    for every ``engine``; the input's ``.kicad_pro`` is copied beside it.
    ``pcb_out`` in the result is that file and it exists when the call returns.
    A Freerouting route also keeps the DSN it routed and the SES it produced
    beside that board as ``<routed-stem>.dsn`` / ``<routed-stem>.ses``
    (``dsn_path`` and ``backend_result.ses_path``, SR-2203); each exists when the
    call returns, or is ``null`` when the router produced no such file.

    ``passes`` caps Freerouting's optimization passes (``-mp N``). Omit for
    the Freerouting default. ``timeout_s`` is the whole route's budget;
    ``budget_spent`` names a stage it cut (``partial`` true).

    **Verdict (SR-1229, SR-1903) — read ``drc_clean``, not ``ok``.** ``ok`` means
    only that the router ran and produced a board: it is ``true`` on a board
    with 18 unconnected items and 14 DRC errors, and ``false`` only
    when a stage failed or the SR-751 isolation gate refused the board.
    ``drc_clean`` is the one field that says the board is done: zero
    unconnected items AND zero DRC errors on the refilled routed board, graded
    by ``kicad-cli pcb drc`` with the input board's project rules. It is on
    every result of every ``engine``: ``true`` / ``false`` when graded,
    ``false`` when no board was produced, ``null`` when not graded
    (``verify=False``, or no DRC report). ``not_clean_reasons`` lists why it is not
    ``true`` (``"18 unconnected item(s)"``, ``"14 DRC error(s): clearance x9,
    …"``). Beside it: ``drc_errors_by_type`` (errors on the routed board),
    ``drc_errors_added_by_type`` (what THIS route added) and
    ``unconnected_after``; under ``engine="best"`` each ``engines`` census row
    carries its arm's ``drc_clean``. A cooperative finish that would ADD
    errors is not adopted at all (SR-1864), so errors in
    ``drc_errors_added_by_type`` are the router's own and come back as a
    warning.

    **Sub-fab net classes (SR-1895, SR-1903).** A net class in the board's
    ``.kicad_pro`` below its ``design_settings.rules`` minimums is named in
    ``warnings`` and ``netclass_floor_check.below_floor`` (class, field, value,
    floor); both routers lay it as written, so the board routes sub-fab. The
    file is NOT rewritten (``apply_layout_rules_tool`` clamps it). A track the
    router laid narrower than its net's class (#246; DRC is silent) is listed
    there too: ``field: "routed_track_width"``, with ``length_mm``.

    ``cooperative`` (default on) adds a **KiCadRoutingTools finish pass** after
    Freerouting: KRT routes FR's congestion-class residual with FR's copper locked
    immovable (tps59124 11→2, tps546c23 12→4). **The finish is adopted on the same
    fab-legal verdict ``best`` uses, not on the unconnected count alone (SR-1864)**:
    both boards are refilled and DRC'd against the input board's own rules files,
    and the finish is kept iff it leaves fewer unconnected items AND adds no DRC
    error the Freerouting board lacks. A finish that routes more but adds errors
    (the sub-fab via, the thin annulus) has the offending closures taken out (SR-1933:
    the track or via each added error names plus the finish copper hanging off it;
    the net's clean closures stay), then any net that still offends rolled back
    whole to its Freerouting copper, graded again at each step; if it still adds
    errors the Freerouting board ships. ``cooperative`` reports it: ``adopted``,
    ``fr_unrouted`` / ``finished_unrouted``, ``fr_drc_errors_by_type`` /
    ``finished_drc_errors_by_type``, ``errors_added_by_type``,
    ``rolled_back_closures`` (``net``, ``tracks``, ``vias``, ``errors``, ``at``),
    ``rolled_back_nets``, ``rejected_reason``. The finish never changes the rules
    files — the ``.kicad_pro`` that ships is the input board's, byte for byte, and
    a route written back over its own input does not write it at all.
    Poured planes are auto-excluded from
    the KRT diagnosis; override the exclusion with ``route_nets`` (e.g.
    ``["*", "!GND"]``). Degrades to Freerouting-only when the KRT submodule isn't
    built. Pass ``cooperative=False`` for a pure-FR route. The ``cooperative`` key
    in the result carries the finish summary.

    **Controlled impedance (SR-544).** Any ``track_width`` rule the board's
    sibling ``.kicad_dru`` records is injected into the DSN as a per-net
    Specctra class width, so a net declared 50 Ω is routed at its declared
    width instead of ``default_track_width_mm``. The result's
    ``impedance_widths`` then reports what actually landed: before this, a
    0.90 mm RF feed came back at 0.25 mm — roughly 116 Ω into a 50 Ω antenna —
    and the board still passed DRC because nothing compared the two. Check
    ``impedance_widths.ok`` on any board with an impedance target.

    **Keep-out ``allow_nets`` (SR-547).** A declared ``board.keepouts`` region
    exports to DSN as a net-blind ``(keepout …)`` polygon — Freerouting 2.2.4 has
    no net-scoped obstacle — so an antenna feed invited into its own clearance
    region was walled out and came back ``needs_placement`` even though a
    hand-drawn track there is DRC-clean. The named zone (geometry) plus the
    sibling ``.kicad_dru`` (``A.NetName != '…'``) are enough to rebuild the
    intent, so the exported keep-out is rewritten as the region **minus** a
    corridor per invited net that has a pad inside it. Enforcement is unchanged —
    the DRU rule still bars every other net from the whole region. The
    ``board_keepout_corridors`` key reports what was carved.

    **Isolation spacing (SR-751).** Any ``iso_clearance_*`` / ``iso_creepage_*``
    rule the board's sibling ``.kicad_dru`` records (written by
    ``build_project`` for a spec that declares isolation domains) is turned
    into a Specctra class per DOMAIN plus a ``class_class`` clearance per
    domain PAIR, so Freerouting keeps the derived IEC 60601-1 spacing while it
    routes — it never reads a ``.kicad_dru``, so without this the safety
    distance is only a post-hoc complaint. The augmented DSN is read back and
    verified before the route starts (a per-pair rule that collapsed into one
    global clearance, SR-702, refuses), and the ROUTED board is gated against
    those same rules afterwards: an isolation violation returns ``ok: False``
    with ``stage: "isolation_gate"`` (``isolation_unchecked`` when KiCad
    gave no answer). ``result["isolation"]`` carries both verdicts.
    ⚠ The 60601-1 distances behind those rules are vendor-app-note sourced,
    not hand-read from the paywalled IEC standard — see
    ``authoring/isolation_rules.py``.

    **Board-edge clearance (SR-1051; conditional by default since SR-1981).** The DSN
    Freerouting routes from carries no ``copper_edge_clearance``: the outline is
    an obstacle at the ordinary net clearance, so Freerouting lays copper
    0.15 mm from Edge.Cuts and the routed board fails the rule it is graded by
    (SR-1981: 8 ``copper_edge_clearance`` errors over 3 of 6 agent-placed rp2040
    boards, two of them otherwise fully routed).

    * Default (``board_edge_clearance_mm`` omitted): the board is routed as it
      always was. If — and only if — that route ADDS ``copper_edge_clearance``
      errors, the offending vias / track ends are first nudged off the edge
      (SR-2071; kept only when DRC then shows fewer edge errors and nothing
      worse), and a board that is clean after that is returned without a
      second route. Otherwise it is routed a second time with the board's own
      rule (the
      project's ``min_copper_edge_clearance``, else KiCad's 0.5 mm) walled off
      inside a rectangular outline, and the walled board is returned only when
      it is strictly better on unconnected + DRC errors and has no
      ``shorting_items`` / ``tracks_crossing``. Otherwise you get the first
      route (nudged, if the nudge was kept). A board without edge errors pays
      no second route and is routed exactly as before; one whose edge errors
      the nudge cannot fully clean takes about twice as long.
    * ``board_edge_clearance_mm=<n>``: one route, walled at ``n``.
    * ``board_edge_clearance_mm=0``: one route, never walled.

    ``result["edge_keepout"]`` says which happened: ``path`` (``unwalled`` |
    ``unwalled+nudged`` | ``walled`` | either unwalled form + `` (walled
    re-route not better)`` | ``forced`` | ``off``), ``reason``,
    ``unwalled_score`` / ``nudged_score`` / ``walled_score``
    (``{unconnected, drc_errors, total, by_type}``), ``nudge`` (what moved),
    plus ``clearance_mm``, ``source``, ``band_mm``, ``spared_pads``. A
    non-rectangular outline gets neither wall nor nudge (reported, not guessed).

    **A short the router itself wrote (SR-2071).** Freerouting can lay two nets
    across each other (seen with a 0.5 mm edge band). When a route ADDS
    ``shorting_items`` / ``tracks_crossing`` and ``cooperative`` is on, the
    shorted nets are ripped up and re-routed by KRT, kept only when the short
    is gone and the board strictly better — see ``result["short_repair"]``. If
    a short still ships, ``result["router_self_short"]`` names the nets and
    the FIRST warning says so: do not fabricate that board.

    The wall is ``rule − router clearance`` wide (Freerouting adds its own
    clearance to a keep-out; SR-1051's full-rule band cost ``tps65263`` 3 → 7
    unconnected, SR-1082). A pad already inside the band keeps a window.

    ⚠ Why not always walled: the wall changes Freerouting's search, so a board
    that never needed it routes differently (measured: one rp2040 board 0 → 1
    open, a toy gained a via). And a walled route can come back with
    ``shorting_items`` that are Freerouting's own (SR-1981: with the old 0.5 mm
    band one board had CC1 crossing USB_CONN_DM in Freerouting's SES, 9 mm from
    the nearest band, no pad within 0.8 mm of an edge, and the same shorts with
    the band beside that connector removed) — which is why such a result is
    never adopted in default mode.

    **The KRT finish cannot move the grading floor (SR-1108).** KRT rewrites the
    board's ``.kicad_pro`` down to the floors it routed to; that is suppressed,
    so ``drc_delta`` is always measured against the board's own rules. If the
    finish pass closed a net only by dropping below the run's geometry,
    ``result["cooperative"]["sub_rule_rescued"]`` names it — that copper is
    real and the DRC delta will (correctly) flag it.

    **Unreadable nets (SR-1931).** A board with ``allow_nets`` keep-outs whose
    pads name no net at all is refused before anything is routed or written:
    ``ok: False``, ``stage: "read_board_nets"``, ``error:
    "board_nets_not_readable"`` and the reader's message in ``reason``.
    """
    from silkrein.core.analysis.pdn_parse import NetsNotReadable as _NetsNotReadable
    from silkrein.core.drc import DesignRulesError, require_design_rules
    from silkrein.route.autorouter.orchestrator import default_routed_path as _default_routed_path
    from silkrein.route.autorouter.route_verdict import (
        netclass_floor_check,
        stamp_clean_verdict,
        stamp_netclass_floor_check,
        stamp_routed_track_widths,
    )
    try:
        staged = require_design_rules(pcb_path, rules_from=rules_from,
                                      allow_builtin_rules=allow_builtin_rules)
    except DesignRulesError as exc:
        return stamp_clean_verdict({
            "ok": False, "stage": "design_rules", "pcb_in": str(pcb_path),
            "reason": str(exc), "error": exc.code})
    from silkrein.server import placement_preflight as _pf
    pre = _pf.placement_preflight(pcb_path, placement_preflight)
    if pre and pre["refused"]:
        return stamp_clean_verdict(_pf.refusal(pcb_path, pre))
    backend = FreeroutingJarBackend()
    kw = {"placement_preflight": "off", "derived_rules": False,
          "passes": passes, "timeout_s": timeout_s, "verify": verify,
          "cooperative": cooperative, "route_nets": route_nets,
          "board_edge_clearance_mm": board_edge_clearance_mm, "engine": engine,
          "best_arms": best_arms, "allow_builtin_rules": allow_builtin_rules,
          "allow_plane_layer_routing": allow_plane_layer_routing,
          "confirm_pour": confirm_pour, "confirm_width_mm": confirm_width_mm}
    if derived_rules and (derived := _route_derived(  # #446: mask openings, via ring
            pcb_path, out_pcb, max_rows, pre, fanout=fanout, fanout_options=fanout_options, **kw)):
        return derived
    if fanout:
        from silkrein.route.autorouter.fanout_stage import route_fanned
        fanned = route_fanned(
            lambda src, dst: autoroute(src, out_pcb=dst, **kw), pcb_path,
            out_pcb or str(_default_routed_path(pcb_path)), fanout=fanout,
            fanout_options=fanout_options, verify=verify, engine=engine,
            fr_version=getattr(backend, "version", None), planner=_escape_planner())
        if staged and isinstance(fanned, dict):
            fanned["design_rules_staged"] = [str(p) for p in staged]
        if pre and isinstance(fanned, dict):
            fanned["placement_preflight"] = pre
        return summarize_autoroute(_record_origin(fanned, pcb_path), max_rows)
    # SR-1903: read BEFORE routing, off the user's own project file (never written).
    floor_check = netclass_floor_check(pcb_path)
    options: dict = {}
    if passes is not None:
        options["passes"] = passes
    try:
        imp_rules, board_keepouts, iso_rules = _board_route_constraints(pcb_path)
    except _NetsNotReadable as exc:
        # SR-1931: the board has allow_nets keep-outs and pads, and no pad names
        # a net, so the corridors cannot be rebuilt. That is a refusal the
        # caller has to read, not an exception out of the tool — and nothing
        # has been routed or written at this point.
        refused = {
            "ok": False, "stage": "read_board_nets", "pcb_in": str(pcb_path),
            "reason": str(exc), "error": "board_nets_not_readable",
        }
        stamp_netclass_floor_check(refused, floor_check)
        return stamp_clean_verdict(refused)
    # SR-751: iso_rules come from the board's OWN .kicad_dru + .kicad_pro, so a
    # board handed to this tool without its spec still routes under its safety
    # spacing. Boards with no isolation domains get [] and are byte-identical.

    def _fr_route(pcb_in, pcb_target, fr_timeout_s=timeout_s, confirm_pour_traces=None):
        return _autoroute(
            pcb_in, backend,
            options=options,
            out_pcb=pcb_target,
            timeout_s=fr_timeout_s,
            verify=verify,
            cooperative=cooperative,
            route_nets=route_nets,
            allow_plane_layer_routing=allow_plane_layer_routing,
            board_edge_clearance_mm=board_edge_clearance_mm,
            si_impedance_widths=imp_rules,     # [] = none: read once, here
            isolation_rules=iso_rules,
            board_keepouts=board_keepouts,
            confirm_pour_traces=confirm_pour_traces,
        )

    # SR-2168: one default for every engine — the sibling ``<stem>.routed.kicad_pcb``.
    # The Freerouting arm used to default into its own temp dir, deleted before
    # the caller read ``pcb_out``.
    # SR-2888: SR-2802's confirming trace, every engine, before the grade (off).
    target, confirm = (out_pcb or str(_default_routed_path(pcb_path)),
                       (confirm_width_mm or True) if confirm_pour else None)
    if engine == "freerouting":
        result = _fr_route(pcb_path, target, confirm_pour_traces=confirm)
    else:
        from silkrein.route.autorouter.engines import DEFAULT_BEST_ARMS, route_with_engine
        result = route_with_engine(
            pcb_path, engine, out_pcb=target, fr_route=_fr_route,
            route_nets=route_nets, timeout_s=timeout_s, verify=verify,
            fr_version=backend.version, board_edge_clearance_mm=board_edge_clearance_mm,
            allow_plane_layer_routing=allow_plane_layer_routing, confirm_pour=confirm,
            best_arms=tuple(best_arms) if best_arms else DEFAULT_BEST_ARMS)
        if engine in ("krt", "krt_guarded", "best") or (
                engine == "krt_then_fr" and result.get("stage") == "krt"):
            result = _stamp_krt_pin_warning(result)
    # Post-route width-vs-intent audit on whatever board the run produced.
    if isinstance(result, dict):
        _stamp_route_constraints(
            result, imp_rules, board_keepouts,
            result.get("pcb_out") or result.get("out_pcb") or out_pcb)
    # SR-1315: the cooperative finish runs on whatever KRT discovery resolved. If
    # that is not the pinned submodule, say so ON the result — an unpinned
    # `krt_finish_failed` is a different claim from a pinned one.
    if cooperative:
        result = _stamp_krt_pin_warning(result)
    # SR-1903: every engine's result answers "is the board done" in ``drc_clean``
    # and names a net class that is below the project's own minimums.
    stamp_netclass_floor_check(result, floor_check)
    stamp_routed_track_widths(result, pcb_path)      # #246: what the router LAID
    if staged and isinstance(result, dict):
        result["design_rules_staged"] = [str(p) for p in staged]
    if pre and isinstance(result, dict):
        result["placement_preflight"] = pre
    _record_origin(result, pcb_path)
    return summarize_autoroute(
        stamp_clean_verdict(_stamp_absent_route_nets(result, pcb_path, route_nets)), max_rows)


@mcp.tool()
@records.routes()
def route_with_intent(
    pcb_path: str,
    intent: dict | str,
    engine: str = "freerouting",
    out_pcb: str | None = None,
    timeout_s: float = 600.0,
    verify: bool = True,
    cooperative: bool = True,
    route_nets: list[str] | None = None,
    best_arms: list[str] | None = None,
    allow_plane_layer_routing: bool = False,
    placement_preflight: str = "auto",
) -> dict:
    """``autoroute`` under a typed routing intent (#142): net classes (width,
    clearance, via, layers, priority), diff pairs, length-match groups,
    corridor / keep-out polygons (hard, or soft with a cost), a net-order hint,
    objective weights (via and corner price), protected nets, and ``dials``
    (engine, best_arms, timeout_s, tries, allow_plane_layer_routing,
    confirm_pour, pad_spokes, fanout, via_in_pad), which win over the arguments here.
    Schema: ``silkrein.route.intent``; ``router_backends`` lists every dial.

    Returns ``autoroute``'s result for ``engine`` (DRC delta, ``drc_clean``)
    plus ``intent_applied`` (per target, read back), ``intent_ignored`` (every
    field an arm cannot express, with the reason — never dropped silently),
    ``dials_used`` (each dial per router run: sent, and confirmed by the router) and
    ``intent_compiled`` (the KRT soft costs, order, via and turn cost each krt run gets).
    The input board is untouched; it is staged with the intent's net classes
    beside the routed board. An invalid intent returns ``error:
    "invalid_intent"`` with structured ``errors`` and routes nothing."""
    from silkrein.route.autorouter.orchestrator import default_routed_path
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    from silkrein.route.intent_route import route_with_intent as _route_with_intent
    return stamp_clean_verdict(_route_with_intent(
        pcb_path, intent, route_fn=autoroute, engine=engine, out_pcb=out_pcb,
        best_arms=best_arms, default_out=default_routed_path, timeout_s=timeout_s,
        verify=verify, cooperative=cooperative, route_nets=route_nets,
        allow_plane_layer_routing=allow_plane_layer_routing,
        placement_preflight=placement_preflight))


@mcp.tool()
@records.routes()
def fanout(
    pcb_path: str,
    out_pcb: str | None = None,
    mode: str = "bga",
    parts: list[str] | None = None,
    allow_via_in_pad: bool = False,
    fab_profile: str | None = None,
    escape_method: str = "auto",
    timeout_s: float = 180.0,
    verify: bool = True,
) -> dict:
    """Escape the balls of every area-array part (BGA) with locked copper
    before a router runs (SR-2551). Board in, board out; the input is never
    written. Default output: the sibling ``<stem>.fanned.kicad_pcb``.

    ``mode="bga"``: each area array goes to KiCadRoutingTools' ``bga_fanout``
    at the board's ``Default`` class track / clearance / via; inner
    layers poured or declared ``power`` carry no escape copper, and the poured
    ones are the plane plan supply balls drop to.
    ``"perimeter"``: the dogbone pre-pass for fine-pitch QFP/QFN parts.
    ``"all"``: both.

    **Legality is ``report_bga_escape``'s, not the fanout tool's.** Every via
    in a ball field and every escape track is checked with that report's
    arithmetic at the size laid; what does not fit is not stamped and the
    ball's row names the binding rule.

    **Via-in-pad needs consent.** A via on a ball means a filled, capped via
    at the fab. None is stamped unless ``allow_via_in_pad=True``, and never
    when ``fab_profile`` (e.g. ``"jlcpcb_4layer"``) rules it out.
    ``via_in_pad`` reports ``stamped``, ``only_escape_for`` and ``cost``.

    Returns ``{ok, pcb_out, mode, area_arrays, parts[], via_in_pad, copper,
    warnings}`` and, with ``verify``, ``drc_delta`` / ``drc_errors_by_type`` /
    ``drc_errors_added_by_type`` / ``unconnected_after`` (KiCad DRC, refilled;
    nothing is routed yet). ``parts[].rows[]``, one per ball that must escape:
    ``pad``, ``net``, ``ring``, ``at``, ``planned`` (the report's method),
    ``escaped``, ``method`` (``top_layer`` | ``dogbone`` | ``via_in_pad``),
    ``layers``, ``via``, ``refused``, ``why`` (``does_not_fit`` + binding |
    ``via_in_pad_not_consented`` | ``via_in_pad_not_supported_by_fab`` |
    ``fanout_tool_dropped`` | ``blocked`` | ``left_to_router``).

    ``autoroute(fanout="bga")`` runs this, then routes. Needs the pinned
    KiCadRoutingTools checkout (``autorouter_diagnostics``).
    """
    from silkrein.route.autorouter.fanout_stage import fanout_board, public
    target = out_pcb or str(Path(pcb_path).with_suffix("").with_suffix(".fanned.kicad_pcb"))
    return _record_origin(public(fanout_board(
        pcb_path, target, mode=mode, parts=parts, allow_via_in_pad=allow_via_in_pad,
        fab_profile=fab_profile, escape_method=escape_method, timeout_s=timeout_s,
        verify=verify, planner=_escape_planner())), pcb_path)


@mcp.tool()
@records.routes()
def route_through_waypoints(
    pcb_path: str,
    waypoints: list,
    out_pcb: Optional[str] = None,
    passes: int = 25,
    timeout_s: float = 600.0,
    route_other_nets: bool = False,
) -> dict:
    """Steer Freerouting to route nets **through chosen points** with removable
    waypoint testpads.

    Freerouting ignores guidance *copper* but **routes to pads**: a tiny pad is
    dropped on each net at its waypoint, the nets are routed, and the testpads
    are removed (see the ``freerouting`` skill). Use it to force a net through a
    pin-escape corridor or to hold it in a lane away from an aggressor.

    ``waypoints``: ``[{"net": str, "x": mm, "y": mm, "layer"?: "F.Cu"|"B.Cu",
    "size_mm"?: 0.3}]``. ``out_pcb`` may be ``pcb_path`` (in place).

    **Only the waypoint nets are routed (SR-3259).** Every other net's copper is
    locked and comes back as the input had it (``other_nets_touched`` is
    ``{}``); a net that was already open stays open and is named in
    ``warnings``. ``route_other_nets=True`` (default False) lets the router
    finish other open nets too — use it to steer during a whole-board route.

    The board's own isolation, ``allow_nets`` keep-out and impedance rules
    constrain the route as on ``autoroute`` (#335): ``isolation``,
    ``board_keepout_corridors`` and ``impedance_widths`` report them.

    **Read the verdict, not ``ok``** (``ok`` = the router ran, as on
    ``autoroute``):
    * ``drc_clean`` / ``not_clean_reasons`` / ``drc_delta`` — KiCad's DRC after
      a refill, against the input board's own DRC.
    * ``regressed: true`` + a ``REGRESSION`` line in ``warnings`` — the route
      left a net MORE unconnected than the input (``unconnected_added_by_net``;
      new copper can wall a stitching via off its pour), added dangling
      tracks/vias (``dangling_added``), or changed another net's copper.
    * ``waypoints[].steered`` — FR routes *through* a waypoint only when that
      beats straight + a spur. ``steered=false`` ⇒ move the waypoint onto the
      natural corridor; ``spur=true`` = a dead-end stub to the point, removed
      from the output.

    Also returns ``pcb_out``, ``skipped``, ``routed_nets``, ``unconnected``,
    ``drc_errors``, ``unconnected_before`` / ``_after``, ``partial``.
    Requires Java 25+ (Freerouting).
    """
    from silkrein.core.analysis.pdn_parse import NetsNotReadable
    from silkrein.core.drc import DesignRulesError
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    from silkrein.route.autorouter.waypoint_steer import Waypoint
    from silkrein.route.autorouter.waypoint_steer import route_through_waypoints as _rtw
    wps = [Waypoint(**w) if isinstance(w, dict) else w for w in waypoints]
    try:   # #335: the same isolation / keep-out / impedance rules as autoroute
        imp_rules, board_keepouts, iso_rules = _board_route_constraints(pcb_path)
    except NetsNotReadable as exc:
        return stamp_clean_verdict({
            "ok": False, "stage": "read_board_nets", "pcb_in": str(pcb_path),
            "reason": str(exc), "error": "board_nets_not_readable"})
    try:
        res = _rtw(pcb_path, FreeroutingJarBackend(), wps, out_pcb=out_pcb, passes=passes,
                   timeout_s=timeout_s, route_other_nets=route_other_nets,
                   isolation_rules=iso_rules, board_keepouts=board_keepouts,
                   si_impedance_widths=imp_rules)
        return stamp_clean_verdict(_stamp_route_constraints(
            res, imp_rules, board_keepouts, res.get("pcb_out") if res.get("ok") else None))
    except DesignRulesError as exc:
        return stamp_clean_verdict({
            "ok": False, "stage": "design_rules", "pcb_in": str(pcb_path),
            "reason": str(exc), "error": exc.code})


