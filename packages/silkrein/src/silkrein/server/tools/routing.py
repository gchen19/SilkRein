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


# Decisions behind it: SR-1824, SR-1864, SR-1903, SR-1933
@mcp.tool()
@records.routes()
def cooperative_route(
    pcb_path: str,
    out_pcb: Optional[str] = None,
    route_nets: Optional[list[str]] = None,
    timeout_s: float = 600.0,
    allow_plane_layer_routing: bool = False,
) -> dict:
    """Route a board with Freerouting, then let KiCadRoutingTools finish the nets left open.

    The two stages of ``autoroute(cooperative=True)`` with a report per stage. **Read ``drc_clean``,
    not ``ok``:** ``ok`` = a board was produced; ``drc_clean`` = zero unconnected items AND zero DRC
    errors on ``pcb_out`` under the input's own rules; ``not_clean_reasons`` says why not. Counts:
    ``drc_errors_by_type``, ``drc_errors_added_by_type``, ``unconnected_after``.

    KRT finishes nets blocked by routed copper, round Freerouting's locked copper.
    ``needs_placement`` lists nets boxed in by parts: no router can close them, move something. Also
    ``closed``, ``final_residual``. With a poured ground pass ``route_nets=["*", "!GND"]``.

    The finish is kept only if fewer items are open and no DRC error is added. Pads it only starves
    get a short track into their pour (``adoption.pad_spokes``); closures that add another error
    are taken out. Else ``pcb_out`` is the Freerouting board (``stage:
    "krt_finish_rejected"``). ``adoption``: ``adopted``, ``fr_unrouted`` / ``finished_unrouted``,
    ``errors_added_by_type``, ``rolled_back_closures``, ``rolled_back_nets``, ``rejected_reason``.

    ``sub_rule_rescued`` names nets closed only below the rules (``min_clearance_used``), which DRC
    flags: accept the tighter copper or re-place. ``netclass_floor_check`` / ``warnings`` name a net
    class below the project's own minimums: it is routed as written, so sub-fab.

    Signal tracks stay off plane layers unless ``allow_plane_layer_routing=True``
    (``plane_layers``). The rules files beside ``pcb_out`` are the input's.
    """
    from silkrein.route.autorouter.route_verdict import stamp_clean_verdict
    opts = {"allow_plane_layer_routing": True} if allow_plane_layer_routing else None
    result = _cooperative_route(
        pcb_path, out_pcb=out_pcb, route_nets=route_nets, timeout_s=timeout_s,
        fr_options=opts, krt_options=opts)
    return stamp_clean_verdict(_stamp_absent_route_nets(result, pcb_path, route_nets))


# Decisions behind it: #143, SR-3283, SR-3389, SR-3324
@mcp.tool()
def router_backends() -> list[dict]:
    """List the routers: availability, capabilities, and the dials each one honours.

    Each entry: ``{name, engine, version, available, reason, capabilities,
    dials}``. ``engine`` is the ``engine=`` value.

    **``dials``**: what an agent may change on that router. ``set`` is the field of
    ``route_with_intent``'s intent, with ``values``, ``default``, the router's own setting
    (``native``), the measured ``effect`` and the ``explain_route`` causes it ``treats``. Changing
    the engine moves the result far more than any price.

    **External routers** carry ``router.external``: ``topola`` (DSN/SES), ``gridless`` and
    ``trouting`` (``.kicad_pcb``), plus any in the JSON file named by ``$SILKREIN_ROUTERS``. Each is
    a valid ``best_arms`` value, found via its env var or default path; absent → ``available:
    false`` with where it looked. Graded like KRT. ``trouting`` is a default ``best`` arm (won 3/10
    bench boards with 0 DRC errors; slowest arm, minutes on 30+ parts; install:
    ``.github/provision_trouting.py``). GridLess adds clearance errors on dense boards; Topola is
    not yet usable.

    **Two-stage engines:** ``trouting_then_krt`` (a default ``best`` arm), ``trouting_then_fr``,
    ``fr_then_trouting``, ``krt_then_trouting``, ``gridless_then_fr``, ``gridless_then_trouting``: A
    routes, B finishes around A's locked copper (A's error nets ripped first).

    **Trouting's budget:** it writes its board only at the end and nothing when killed, so it is
    told ``--max-minutes`` at least 180 s short of ``timeout_s``
    (``backend_result.stats.deadline``). Each ``best`` arm gets the whole ``timeout_s``. On
    solar_charger (115 parts) 600 s gives a routed board; 1800 s a fab-clean one.
    """
    return _list_router_backends()


# Decisions behind it: SR-1451
@mcp.tool()
def routability_diagnostics() -> dict:
    """Report whether the KiCadRoutingTools diagnostic backend is available.

    Use before ``diagnose_routability`` to surface a missing/unbuilt checkout up front. KRT is a
    diagnostic probe AND a production arm (``autoroute(engine="krt"|"best")``); install via
    github.com/drandyhaas/KiCadRoutingTools + ``build_router.py`` and point
    ``KICAD_ROUTING_TOOLS_DIR`` at it.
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


# Decisions behind it: SR-1824, SR-1903, SR-2802, SR-2888, SR-1456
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
    """Explain WHY nets cannot route on a board, placement or congestion, and where.

    ⚠ An open net may need a part moved or only another net order: read ``boxed_by`` before moving.

    Read-only: KiCadRoutingTools attempts a route and it is thrown away (``autoroute`` keeps one).
    Per net in ``failed``:
    * ``failed_pads``; ``stuck_at`` (where the search died).
    * ``blocking_objects``: ``{kind: pad|track|via|keepout_zone, net, ref, pad, pos_mm, layer,
      origin, distance_mm, evidence}``. ``origin``: ``footprint``, ``pre_existing`` copper, or
      ``probe_laid`` (by this probe). ``evidence: committed_copper`` = candidates only.
    * ``placement_bound``: ``true`` = static copper blocks it, no router can close it as is;
      ``false`` = congestion, do not move parts; ``null`` = cannot say (``undetermined``;
      ``placement_bound_reason``).
    * ``boxed_by``, who can fix it: ``other_parts`` (move a part), ``own_footprint_pins`` (pin pitch
      / design rules; moving does not help), ``pre_existing_copper`` (re-route it), ``probe_tracks``
      or ``null``.

    It sees only the stuck pad's neighbours, not an obstacle further down the corridor.

    ``check_stability=True`` probes again under another net order (twice the work): ``stable:
    false`` = an order effect. Use it before acting on a failure. ``stability`` has the orders,
    runtimes and nets that failed under one only; ``checked: false``: no second verdict, or the same
    net order twice. ``route_nets``: with a poured ground pass ``["*", "!GND"]``.
    ``confirm_pour="report"`` tries a thin trace (``confirm_width_mm``) through each pour net;
    ``"require"`` fails a net none joins. ``clearance`` / ``track_width`` default to the
    ``.kicad_pro`` beside the board, else generic rules (``rules_source``).

    Plane layers are left ROUTABLE here but not in ``autoroute``, so a net reported routable may
    cross a plane (``plane_layers``), or put a via's hole nearer a track than the board allows.
    Seconds on a small board, minutes on a dense one.
    """
    res = _diagnose_routability(
        pcb_path, route_nets=route_nets, grid_step=grid_step,
        clearance=clearance, track_width=track_width, max_ripup=max_ripup,
        timeout_s=timeout_s, check_stability=check_stability,
        confirm_pour=confirm_pour, confirm_width_mm=confirm_width_mm)
    return _stamp_krt_pin_warning(res)


# Decisions behind it: SR-1903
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
    """Route differential pairs as coupled pairs with KiCadRoutingTools and return a DRC delta.

    **``fix_polarity`` (default on) may swap P/N pad nets** to uncross a pair
    (``diff_pairs.polarity_swapped``). Pass ``schematic_dir`` to make the same swaps in the
    ``.kicad_sch`` files, IN PLACE (``erc_delta`` verifies them); else update the schematic yourself
    or pass ``fix_polarity=False``. ``polarity_swap_nets``: patterns of the pairs that may swap.

    ``nets``: fnmatch patterns (none = all pairable), paired by suffix ``_P``/``_N``, ``P``/``N``,
    ``+``/``-``. The input is never modified: output is ``out_pcb`` (default
    ``<stem>.diff_routed.kicad_pcb``); ``drc_delta`` is the verdict.

    * ``gap_mm``: omit for a DRC-clean gap from the netclass. KiCad applies the minimum clearance
      BETWEEN P and N, so a tighter gap shows in ``drc_delta`` unless the project allows it.
    * ``impedance_ohms``: the width and gap the build solved for it, else KRT's model
      (``impedance_model``). ``track_width_mm`` / ``clearance_mm`` default to the netclass.
    * ``intra_pair_match``: lengthens the shorter of P/N. ``gnd_vias``: GND return vias at layer
      changes. ``via_size_mm`` / ``via_drill_mm``: for both kinds of via.
    * ``followup_single_ended`` (on): short or far-apart ends are routed single-ended afterwards.
    * ``board_edge_clearance_mm``: default the board's own rule. ``add_teardrops``: off.
    * ``allow_plane_layer_routing=True``: that follow-up may use plane layers (pairs use F.Cu / B.Cu
      only); see ``plane_layers.signal_segments_on_plane_layers``.

    ``routability_diagnostics`` says whether KRT is here; ``autoroute`` routes a whole board.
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
    pin_delay_ps: Optional[dict] = None,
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
    """Route nets with length or time matching, target impedance or wide power, and measure the
    skew.

    ``match_report.all_matched`` is the verdict: lengths measured on the output board, not the
    router's word. ``drc_delta`` as usual. The input is never modified: output is ``out_pcb``
    (default ``<stem>.matched.kicad_pcb``). Uses KiCadRoutingTools. Single-ended only: pairs go to
    ``route_diff_pairs``, a whole board to ``autoroute``.

    * ``length_match_groups``: ``[["DQ0","DQ1","DQ2"]]``, matched to ``length_match_tolerance_mm``;
      ``[["auto"]]`` groups DDR4 byte lanes but cannot be verified, so name them for a verdict.
      ``time_matching``: matches delay to ``time_match_tolerance_ps`` instead.
      ``pin_delay_ps`` (net → package/pin delay in ps, driver and receiver summed)
      is staged as KiCad's ``(die_delay ps)`` on that net's pads for KRT's time
      matching and added to ``match_report``'s delay basis before skew, then removed
      from the output board (the result lists only the nets that were staged; ignored
      unless ``time_matching=True``; unknown or non-finite values are warned).
    * ``meander_amplitude_mm``: meander height; a large one can overshoot a small gap.
      ``amplitude_fallback`` (on) retries smaller; ``meander_amplitude_used`` says what ran.
    * ``impedance_ohms``: single-ended Z0; the width the build solved for it, else KRT's per layer
      (``impedance_model``).
    * ``power_nets`` patterns + ``power_net_widths`` (one mm width each): wide power that narrows at
      pads it cannot fit, for ``neckdown_length_mm`` (2.5), tapering over
      ``neckdown_taper_length_mm`` (0.5).
    * ``board_edge_clearance_mm``: default the board's own rule. ``add_teardrops``: off.
    """
    return _route_length_matched(
        pcb_path, out_pcb=out_pcb, nets=nets,
        length_match_groups=length_match_groups,
        length_match_tolerance_mm=length_match_tolerance_mm,
        meander_amplitude_mm=meander_amplitude_mm,
        time_matching=time_matching,
        time_match_tolerance_ps=time_match_tolerance_ps,
        pin_delay_ps=pin_delay_ps,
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


# Decisions behind it: SR-411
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
    """Create copper pour planes for nets, with a DRC delta.

    SMD pads on other layers stay OPEN, and ``ok: true`` does not say so (read
    ``drc_after["unconnected_items"]``): run ``repair_planes`` on the result to
    connect them. The pour joins through-hole pads and pads on its own layer;
    an exposed / thermal pad gets a via array.

    ``nets`` and ``plane_layers`` pair positionally, one net per layer:
    ``nets=["GND"], plane_layers=["In1.Cu"]`` pours GND on In1. A ``|``-joined
    entry (``nets=["VA19|VA11"]``) shares one layer between several nets as
    Voronoi-partitioned planes.

    ``clearance_mm``/``track_width_mm`` default to the board's own netclass
    rules (an explicit clearance also caps every netclass).
    ``board_edge_clearance_mm`` is the zone's board-edge inset (default: the
    board's ``min_copper_edge_clearance``). ``add_gnd_vias`` drops a GND return
    via (``gnd_via_net``, default GND) next to each signal via lacking one
    within ``gnd_via_distance_mm`` (2.0). ``skip_existing_zones`` keeps an
    existing same-net zone instead of replacing it.

    Leave these out: ``rip_blocker_nets`` is refused with a ``reason`` (KRT
    takes no names of nets to rip); ``max_rip_nets``, ``reroute_ripped_nets``,
    ``power_nets`` and ``power_net_widths`` change nothing, as the pour rips
    nothing and lays no tracks (``options_not_used`` names each one you set,
    unless the call is refused before the pour starts).

    The input board is never modified: output lands at ``out_pcb`` (default
    sibling ``<stem>.planes.kicad_pcb``) with both rule sidecars, and
    ``drc_delta`` is measured with the zones refilled.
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


# Decisions behind it: SR-411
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
    """Repair a board's existing copper pours, with a DRC delta.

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


# Decisions behind it: SR-411, SR-1913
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
    """Finish a routed board against its existing pours: via-stitch stranded plane-net pads down to
    the fill, with a DRC delta (on KRT's engine).

    The plane-aware finish pass Freerouting does natively: reads the pours already on the board, and
    for each pour-net pad with no connection to it drops a stitching via (``via_size_mm``, KRT
    default 0.45) plus a short tap, escalating to a fine-pitch escape via for pads that can't take a
    full-size via; both are raised to the board's min via diameter, drill and annular ring. Creates
    NO new pours — use ``route_planes`` for that — and a board without pours is a clean no-op, so
    it's safe to run unconditionally after a route.

    ``clearance_mm``/``track_width_mm`` default to the board's netclass
    rules. The input board is never modified — output lands at ``out_pcb``
    (default sibling ``<stem>.stitched.kicad_pcb``) with both rule sidecars;
    ``drc_delta`` verifies (zones refilled first), and ``via_net_check`` that
    KiCad keeps every new via on its net: ``ok`` is false (``via_net_changed``)
    when it does not, which DRC never reports. The ``stitch`` result block
    reports ``pours``/``plane_nets`` seen, ``vias``/``traces``/
    ``escaped_pads`` added, and in ``pads_off_pour`` the pads still not tied to
    their pour, by net.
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


# Decisions behind it: SR-570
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
    """Delete chosen tracks / arcs / vias from a ``.kicad_pcb`` file, without an open editor.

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
    is never modified; output lands at ``out_pcb`` (default sibling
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
        engine=kw["engine"], best_arms=kw["best_arms"],
        allow_builtin_rules=kw["allow_builtin_rules"])
    if result is None:
        return None
    if pre:
        result["placement_preflight"] = pre
    return summarize_autoroute(stamp_clean_verdict(result), max_rows)


# Decisions behind it: #370, #380, #446, #165, SR-2551, SR-2888, SR-1455, #759, SR-1527,
# SR-1721, SR-2203, SR-1229, SR-1903, SR-751, SR-1864, SR-1895, #246, SR-1933, SR-544,
# SR-547, SR-702, SR-1051, SR-1981, SR-2071, SR-1082, SR-1108, SR-1931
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
    """Route a board and return a DRC delta; ``engine`` picks the router (default Freerouting).

    ⚠ **Read ``drc_clean``, not ``ok``.** ``ok`` only means that a router ran and wrote a board.
    ``drc_clean`` is true at zero unconnected items AND zero DRC errors on the refilled board under
    the input's rules, ``null`` when not graded (``verify=False``); ``not_clean_reasons`` says why
    not. Beside it: ``drc_errors_by_type``, ``drc_errors_added_by_type`` (by this route),
    ``unconnected_after``. ⚠ If ``router_self_short`` is in the result, two nets are shorted: do not
    fabricate that board.

    The input is never modified: the board goes to ``out_pcb`` (default ``<stem>.routed.kicad_pcb``,
    overwritten), its ``.kicad_pro`` beside it; the path is ``pcb_out``. Freerouting needs Java 25+
    (``autorouter_diagnostics``). With no ``<stem>.kicad_pro`` beside ``pcb_path`` it answers
    ``error: "detached_board"``: pass ``rules_from=`` (the origin board / project) or
    ``allow_builtin_rules=True``. ``max_rows > 0`` cuts ``drc_before`` / ``drc_after`` to that many
    rows; all of it goes to ``<routed stem>.autoroute.json`` (``full_report``).

    **``engine``** (any ``router_backends`` name too):
    * ``"freerouting"``; ``"krt"`` (KiCadRoutingTools, whole board); ``"krt_guarded"`` (``krt``
      with wider clearances in place of its hole rule; KRT 0.22+); ``"krt_then_fr"``
      (Freerouting finishes round KRT's locked copper; jar 2.3.0+, else stage
      ``fr_unfit_for_locked_copper``).
    * ``"best"``: runs ``freerouting``, ``krt``, ``krt_then_fr``, ``trouting``,
      ``trouting_then_krt`` (or ``best_arms``) and keeps one: zero DRC errors beats any errors, then
      the lowest ``(unconnected, DRC errors, vias, track mm)``. One route per arm.
      ``engine_chosen``; ``engines`` has a row per arm.

    **Limits.** ``timeout_s`` is the whole route's budget, per arm under ``best``; ``budget_spent``
    names a stage it cut (``partial``). Under ``best`` a KRT arm after a graded Freerouting arm may
    get less (``arm_budgets``). A KRT run cut short hands back its last board (``timed_out``,
    ``partial``), or ``ok: false``, ``stage: "krt_timed_out"``. ``passes`` caps Freerouting's
    passes.

    **Before the route.**
    * ``placement_preflight``: ``"auto"`` refuses a short, clearance, hole-in-courtyard or
      pad-off-board fault (``error: "illegal_placement"``); ``"refuse"`` any placement error;
      ``"warn"`` only reports; ``"off"``.
    * ``derived_rules`` (on): pads keep other nets out of their solder-mask opening, class vias get
      the minimum ring.
    * ``fanout="bga"``: escapes BGA balls first with locked copper (``fanout_options``: that
      tool's).
    * ``allow_plane_layer_routing=True``: signal tracks may use plane layers. By default they stay
      off inner layers declared ``power`` or at least 50 % covered by zones; see ``plane_layers``.
    * ``board_edge_clearance_mm``: omitted, the board is routed, edge errors are nudged away, and
      only if some remain is it routed again with the edge walled off by the board's own rule (about
      twice the time). ``<n>``: one route walled at ``n`` mm. ``0``: never walled. ``edge_keepout``
      reports it.

    **After the route.**
    * ``cooperative`` (on; Freerouting arm only, skipped if KRT is not built): KRT routes what
      Freerouting left, kept only if fewer items are open and no DRC error is added; shorts are
      ripped up and re-routed (``short_repair``). ``result["cooperative"]``: ``adopted``,
      ``rejected_reason``, ``rolled_back_nets``, ``pad_spokes`` (tracks added), ``sub_rule_rescued``
      (nets closed only below the rules: DRC flags them). ``route_nets`` picks its nets (default:
      all but poured planes), e.g. ``["*", "!GND"]``. ``False``: Freerouting alone.
    * ``confirm_pour`` (off): lays a thin trace (``confirm_width_mm``, default the minimum track)
      through each pour-served net; ``pour_confirm``.


    **Rules it carries to the router** (from the board's ``.kicad_dru`` / ``.kicad_pro``):
    * Impedance widths: check ``impedance_widths.ok`` on a board with an impedance target.
    * Isolation spacing: a violation on the routed board is ``ok: False``, ``stage:
      "isolation_gate"`` (``isolation_unchecked``: KiCad gave no answer). The 60601-1 distances come
      from vendor notes, not the standard.
    * Keep-outs with ``allow_nets``: a corridor is opened for the invited nets
      (``board_keepout_corridors``). Such a board whose pads name no net is refused:
      ``error: "board_nets_not_readable"``.
    * A net class below the project's own minimums is routed as written, so sub-fab, and is named in
      ``netclass_floor_check.below_floor`` + ``warnings``, as is a track narrower than its class;
      ``apply_layout_rules_tool`` clamps the class.

    ``dsn_path`` and ``backend_result.ses_path``: Freerouting's files, or ``null``.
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


# Decisions behind it: #142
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
    """Route as ``autoroute`` does, under a typed routing intent: net classes (width, clearance,
    via, layers, priority), diff pairs, length-match groups, corridor / keep-out polygons (hard, or
    soft with a cost), a net-order hint, objective weights (via and corner price), protected nets,
    and ``dials`` (engine, best_arms, timeout_s, tries, allow_plane_layer_routing, confirm_pour,
    pad_spokes, hole_clearance_rule, fanout, via_in_pad), which win over the arguments here. Schema:
    ``silkrein.route.intent``; ``router_backends`` lists every dial.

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
    result = _route_with_intent(
        pcb_path, intent, route_fn=autoroute, engine=engine, out_pcb=out_pcb,
        best_arms=best_arms, default_out=default_routed_path, timeout_s=timeout_s,
        verify=verify, cooperative=cooperative, route_nets=route_nets,
        allow_plane_layer_routing=allow_plane_layer_routing,
        placement_preflight=placement_preflight)
    if "route_nets_absent" not in result:      # the autoroute tool it routes through says it
        result = _stamp_absent_route_nets(result, pcb_path, route_nets)
    return stamp_clean_verdict(result)


# Decisions behind it: SR-2551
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
    """Escape the balls of every area-array part (BGA) with locked copper before a router runs.
    Board in, board out; the input is never written. Default output: the sibling
    ``<stem>.fanned.kicad_pcb``.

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


# Decisions behind it: SR-3259, #335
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

    **Only the waypoint nets are routed.** Every other net's copper is locked and comes back as the
    input had it (``other_nets_touched`` is ``{}``); a net that was already open stays open and is
    named in ``warnings``. ``route_other_nets=True`` (default False) lets the router finish other
    open nets too — use it to steer during a whole-board route.

    The board's own isolation, ``allow_nets`` keep-out and impedance rules constrain the route as on
    ``autoroute``: ``isolation``, ``board_keepout_corridors`` and ``impedance_widths`` report them.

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


