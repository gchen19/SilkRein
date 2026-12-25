"""Post-emit recipe stampers: vias (return / sense / wide-net / inner-link /
via-in-pad), thermal field, hot loop, pin-escape stubs, gate escapes, the
silk ladder, and the route-feedback refine hook.

Every function here mutates an already-emitted ``.kicad_pcb`` in place and
returns a count of what it stamped, so ``build_project`` can assemble the
recipe report. Split out of ``authoring/__init__.py`` in SR-604 — moved
verbatim.
"""
from typing import TYPE_CHECKING

from silkrein.core.run_report import NO_REPORT

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass


# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.



def _strip_orphan_gnd_vias(pcb_path) -> int:
    """BUG C — remove GND stitch-grid vias the in-build emitter laid down when the
    emitted board carries no GND zone (orphan copper that stalls the route).
    Delegates to :func:`_pour_gate.strip_orphan_gnd_vias`; no-op when a GND plane
    actually poured. Returns the via count removed."""
    from silkrein.authoring.authoring._pour_gate import strip_orphan_gnd_vias
    return strip_orphan_gnd_vias(pcb_path)


def _note_unrealized_gnd_stitch(pcb_result: dict, recipe_report, *,
                                return_vias: "bool | None") -> bool:
    """SR-1796 — a recipe's ``gnd_stitch`` is realised as the board-wide stitch grid
    unless ``return_vias`` is on. When the grid laid nothing because GND is poured
    on a single layer (a stitch via there joins one fill to nothing), the recipe's
    ask is left unrealised by the grid. The realisation that does work on such a
    board is a per-cap return via on the companion's ground pad, which joins that
    pad to the pour (measured on the 2-layer tps25810 build: 3 vias, 0
    ``via_dangling``, DRC-clean).

    SR-1902 — with ``return_vias=None`` (automatic, the default) that is what the
    build now does: returns ``True`` so the caller arms the return-via stamp, and
    records ``gnd_stitch_realized_as``. With ``return_vias=False`` nothing is
    stamped and ``gnd_stitch_unrealized`` says so, as before. No-op (``False``)
    when the grid was laid, when ``return_vias=True`` already realised the ask,
    or when no recipe asked."""
    stitching = pcb_result.get("stitching") or {}
    if (return_vias or stitching.get("vias") or not stitching.get("reason")
            or not isinstance(recipe_report, dict)
            or not (recipe_report.get("wants") or {}).get("stitch")):
        return False
    if return_vias is None:
        recipe_report["gnd_stitch_realized_as"] = "return_vias"
        recipe_report["gnd_stitch_realized_as_reason"] = (
            f"the recipe's gnd_stitch was not laid as a stitch grid "
            f"({stitching['reason']}); it is laid as a return via on each "
            f"companion's ground pad instead (return_vias=False to lay nothing)")
        return True
    recipe_report["gnd_stitch_unrealized"] = (
        f"the recipe's gnd_stitch was not laid as a stitch grid "
        f"({stitching['reason']}); pass return_vias=True to realise it as a "
        f"return via on each companion's ground pad instead")
    return False


def _stamp_recipe_return_vias(pcb_path, bounds, circuit,
                              report: "dict | None" = None) -> int:
    """Phase 17 T3 — stamp each recipe's per-cap GND return vias onto the emitted
    (unrouted) board. Pre-route copper: the via sits on the companion's ground pad
    so it ties that cap straight down to the GND plane (the datasheet's low-loop-
    inductance return), and — being a real via, not ``(type fix)`` track copper —
    it survives the autoroute (SES import keeps the board's vias) and never blocks
    F.Cu pin entry. Returns the via count.

    Phase 17 E4 — when any companion asks for ``gnd_stitch_vias > 1`` the per-cap
    array needs the DRC oracle, so a ``KiCadCli`` is built and threaded through
    (the single-via default keeps the no-cli path → no DRC cost).

    SR-3424 — "no cli" is not "no guard". A via on the cap's own ground pad is not
    clean by construction: on a small package the ring reaches toward the cap's
    other pad (0.11 mm left on an 0201, contact on an 01005). The generator now
    runs the geometric pad guard on the default path too; a via it refuses is
    left off the board and listed in ``report["return_vias_declined"]`` (ref,
    net, position, reason, the pads in the way). Where every via has room the
    board is byte-identical to the unguarded one.

    BUG C — a return via only ties the cap's ground to a GND PLANE; if the emitted
    board poured no GND zone (the default 2-layer build with no GND pour), the via
    has nothing to land in and Freerouting leaves it dangling, stalling the route
    (tlv70033: 22→18 unconnected WITH the orphan vias, 22→0 without). So skip the
    stamp entirely when the emitted board carries no ground-role zone — GND then
    routes as ordinary traces."""
    if not bounds:
        return 0
    from silkrein.authoring.authoring._pour_gate import board_has_gnd_zone
    if not board_has_gnd_zone(pcb_path):
        return 0
    from silkrein.layout.authoring.recipes import generate_return_vias
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    wants_array = any(getattr(bc, "gnd_stitch_vias", 1) > 1
                      for b in bounds for bc in b.companions if bc.gnd_stitch)
    cli = None
    if wants_array:
        try:
            from silkrein.core.cli import KiCadCli
            cli = KiCadCli()
        except Exception:
            cli = None                     # no oracle → single-via fallback
    vias: list = []
    declined: list = []
    for b in bounds:
        vias += generate_return_vias(b, circuit, pcb_path, cli=cli, declined=declined)
    if vias:
        stamp_fixed_wiring_file(pcb_path, [], vias)
    if declined and report is not None:
        report["return_vias_declined"] = declined
    return len(vias)


def _stamp_recipe_sense_vias(pcb_path, bounds, circuit,
                             report: "dict | None" = None) -> int:
    """Stamp the deterministic OUT-SENSE Kelvin via at each recipe IC's output
    pad — the via drops the sense pin straight to the output plane AT the pin so
    the sense taps the quiet plane node, never the inductor→COUT power leg (the
    datasheet's "route the OUT trace away from the main power path"). DRC-filtered
    (KiCad as the obstacle oracle), so on a fine-pitch package that can't take a
    via beside the pad it degrades to the router's own connection.

    BUG C gate: a sense via only ties down to an OUTPUT PLANE; if the build poured
    no zone for that net (a 2-layer / no-power-plane build) the via has nothing to
    land in and would orphan, so skip the stamp unless the output net is actually
    poured. Returns the stamped via count."""
    if not bounds:
        return 0
    from silkrein.authoring.authoring._pour_gate import board_has_zone_for_net
    from silkrein.layout.authoring.recipes import generate_sense_vias
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    cli = None
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        cli = None                         # no oracle → geometric pad guard only
    vias: list = []
    declined: list = []
    for b in bounds:
        out_net = b.net_for_role.get("VOUT")
        if not out_net or not board_has_zone_for_net(pcb_path, out_net):
            continue
        vias += generate_sense_vias(b, circuit, pcb_path, cli=cli, declined=declined)
    if vias:
        stamp_fixed_wiring_file(pcb_path, [], vias)
    if declined and report is not None:
        report["sense_vias_declined"] = declined
    return len(vias)


def _poured_net_names(pcb_path) -> set:
    """Net names that have a copper pour (zone) on the emitted board."""
    import re
    from pathlib import Path
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return set()
    out = set()
    for m in re.finditer(r"\(zone\b", text):
        w = text[m.start():m.start() + 400]
        nm = re.search(r'\(net_name\s+"([^"]+)"\)', w)
        if nm and nm.group(1).strip():
            out.add(nm.group(1))
    return out


def _poured_layers(pcb_path) -> set:
    """Copper layers carrying a real (non-keepout) pour. Used to decide whether an
    inner layer is FREE for a microvia escape to drop onto: a F.Cu↔In1.Cu microvia
    only helps if In1.Cu isn't a poured plane (else the escaped net lands in foreign
    copper). A keepout ``(zone (keepout …))`` spans layers but pours no copper, so it
    doesn't count as occupied."""
    import re
    from pathlib import Path
    try:
        text = Path(pcb_path).read_text()
    except Exception:
        return set()
    out: set = set()
    for m in re.finditer(r"\(zone\b", text):
        w = text[m.start():m.start() + 600]
        if "(keepout" in w:
            continue
        ly = re.search(r'\(layers?\s+([^\)]+)\)', w)
        if ly:
            out.update(re.findall(r'"([^"]+)"', ly.group(1)))
    return out


def _stamp_recipe_via_in_pad_fanout(pcb_path, bounds, circuit, mode: str,
                                    report: "dict | None" = None) -> int:
    """Via-IN-PAD fanout for the IC's fine-pitch pads (``mode`` = ``"plane"`` →
    only the IC pads on a poured plane, a deterministic plane escape; ``"wide"`` →
    only the IC pads on the recipe's *wide nets* (the high-current LX/VIN/VOUT
    rails), so each wide pad drops off the boxed top-side ring without disturbing
    the analog companion pins; ``"full"`` → every IC pad, so signal pins drop to
    B.Cu for the router). A through via centred in each pad escapes it off the
    boxed top-side ring — the fine-pitch escape a beside-the-pad via can't make.
    DRC-filtered (needs a kicad-cli oracle, else no-op). Returns the stamped via
    count.

    The ``"wide"`` mode is the multi-rail-QFN escape: on tps65263 the wide power
    nets route the trace almost to the IC pad but can't make the final fine-pitch
    attachment across the boxed pin ring (the residual the dogleg ``wide_net_escapes``
    only SHORTS — it has no DRC filter). A via-in-pad on the wide pads lets FR finish
    them on a free layer instead. Measured tps65263 (gallery 4-layer route, real
    Freerouting, ×3): 11 → 6 unrouted, DRC clean. Scoped to the wide nets ONLY —
    extending it to companions/all pads fragments the net and displaces FR (the
    same lesson ``generate_gate_escape_vias`` records for tps59124).

    ⚠ measured board-dependent for FR (helps the densest parts, can fragment a
    multi-pad net on others) — apply behind a best-of-route gate, never blindly.

    In1-free guard (``"wide"`` only): the wide microvia spans F.Cu↔In1.Cu, so it
    only helps where In1.Cu is a FREE routing layer (tps65263 pours GND on B.Cu →
    In1 free). On a standard 4-layer stack that pours a GND/power plane on In1.Cu
    (adp5052 et al.) the microvia would land in foreign plane copper (short / no-op).
    A top-side laser microvia can only reach In1.Cu — there is no other adjacent
    inner layer to retarget onto — so we SKIP the stamp and flag it (in ``report``)
    rather than stamp into the plane. This lets the lever self-gate per board (the
    old behaviour relied on hand-excluding such boards via ``_multi_rail_note``).
    Mirrors the In1-free guard on the gate-escape microvia (``_stamp_recipe_gate_escapes``)."""
    if not bounds or mode not in ("plane", "full", "wide"):
        return 0
    if mode == "wide" and "In1.Cu" in _poured_layers(pcb_path):
        if report is not None:
            report["via_in_pad_fanout_skipped"] = "in1_poured"
        return 0
    from silkrein.layout.authoring.recipes import generate_via_in_pad_fanout
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    poured = _poured_net_names(pcb_path) if mode == "plane" else None
    n = 0
    for b in bounds:
        if mode == "wide":
            # the recipe's wide-net names for THIS IC (per-bound); skip a bound
            # that declares none so the lever stays a no-op there.
            nets = {net for (_w, net) in getattr(b, "wide_nets", [])} or None
            if nets is None:
                continue
        else:
            nets = poured           # "plane" → poured set; "full" → None (all pads)
        vias, od, drill = generate_via_in_pad_fanout(
            b, circuit, pcb_path, cli=cli, nets=nets)
        if vias:
            # "wide" mode stamps a LASER MICROVIA (F.Cu↔In1.Cu) — the only
            # manufacturable form for the sub-mechanical-drill (0.15 mm) via-in-pad
            # (a 0.15 drill can't be mechanically drilled; a microvia spans one
            # adjacent layer pair). The multi-rail recipe (tps65263) pours only GND
            # on B.Cu so In1.Cu is a FREE routing layer the wide net drops onto.
            # "plane"/"full" keep the legacy through-via (F.Cu↔B.Cu). The HDI board
            # emits matching min_microvia design rules (see project_writer).
            micro_kw = (dict(via_micro=True, via_layers=("F.Cu", "In1.Cu"))
                        if mode == "wide" else {})
            stamp_fixed_wiring_file(pcb_path, [], vias,
                                    via_size_mm=od, via_drill_mm=drill, **micro_kw)
            n += len(vias)
    return n


def _mark_hdi_report(recipe_report: dict) -> None:
    """Flag the bundle as requiring an HDI/microvia fab process when a via-in-pad
    escape stamped vias.

    The wide-net (``via_in_pad_fanout``) and gate (``gate_escape``) escapes stamp
    fine-pitch via-in-pad copper at sub-standard-via geometry (0.30/0.15 mm) — it
    is microvia-class and fires annular/drill/via_diameter against a standard-via
    fab profile. Rather than leave the MCP consumer to decode those raw DRC
    violations, surface the requirement explicitly: ``requires_hdi`` + a
    ``microvias_stamped`` count, so the agent can tell the user "routes with HDI
    microvias (extra cost), or rebuild without ``hdi_via_escape`` for standard
    vias." No-op (byte-identical report) when no escape stamped."""
    n = (recipe_report.get("via_in_pad_fanout_stamped") or 0) + \
        (recipe_report.get("gate_escape_vias_stamped") or 0)
    if n:
        recipe_report["microvias_stamped"] = n
        recipe_report["requires_hdi"] = True


def _stamp_recipe_thermal_field(pcb_path, bounds, circuit,
                                report: "dict | None" = None) -> int:
    """Phase 17 E2 — stamp each recipe IC's under-IC PGND via field onto the
    emitted (unrouted) board. DRC-filtered (KiCad as the obstacle oracle), so it
    degrades to as many clean vias as the package allows. Returns the via count
    (0 when no ``kicad-cli`` is available — the field needs the oracle to be safe).

    SR-3523: an IC whose exposed pad is not on its ground net gets no ground
    field; the record naming the pad and its net goes to
    ``report["thermal_via_field_refused"]`` (and from there into ``warnings``,
    :func:`refused_field_warnings`). SR-3608: when that net is a DC rail the IC
    gets an own-net field plus its same-net landing pour on the far layer
    instead, recorded in ``report["thermal_via_field_own_net"]``."""
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_thermal_via_field
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    vias: list = []
    refused: list = []
    landing: list = []
    own_net: list = []
    for b in bounds:
        field = generate_thermal_via_field(b, circuit, pcb_path, cli=cli)
        vias += field
        refused += getattr(field, "refused", ())
        landing += getattr(field, "landing", ())
        own_net += getattr(field, "own_net", ())
    if vias:
        stamp_fixed_wiring_file(pcb_path, [], vias)
    if landing:
        from silkrein.route.autorouter.fixed_wiring import stamp_zone_pours_file
        stamp_zone_pours_file(pcb_path, landing)
    if report is not None:
        if refused:
            report["thermal_via_field_refused"] = refused
        if own_net:
            report["thermal_via_field_own_net"] = own_net
    return len(vias)


def refused_field_warnings(report) -> list:
    """SR-3523 — one warning per IC whose thermal via field was refused because
    its exposed pad is not ground, naming the pad and its net. The records stay
    in ``layout_recipes["thermal_via_field_refused"]``."""
    recs = (report or {}).get("thermal_via_field_refused") if isinstance(report, dict) else None
    return [f"thermal via field: none placed — {r['reason']}" for r in recs or ()]


def _maybe_silk_ladder(pcb_path, circuit, *, enable, report):
    """Issue SR-67 silk ladder (opt-in, ``silk_ladder=True``): after every other
    PCB post-pass has run, resolve remaining ``kicad-cli`` ``silk_overlap``
    violations by shrink → reposition → omit under the board's fab-profile silk
    floors (``authoring/silk_ladder.py``). Detection is kicad-cli DRC itself,
    so a board KiCad already calls silk-clean is left byte-identical. Records
    the structured report (per-text action + before/after counts + omissions)
    in ``report['silk_ladder']``; a failure (e.g. no kicad-cli) is recorded,
    not raised — matching the ``route_feedback`` opt-in precedent."""
    if not enable:
        return
    from silkrein.authoring.authoring.silk_ladder import resolve_silk_overlaps
    key = circuit.board.fab_profile if circuit.board is not None else None
    try:
        report["silk_ladder"] = resolve_silk_overlaps(
            pcb_path, fab_profile=key).to_dict()
    except Exception as exc:
        report["silk_ladder"] = {"ok": False, "error": repr(exc)}


def _maybe_route_feedback(pcb_path, circuit, *, enable, place_board, report):
    """P0 placement↔routing loop (opt-in, ``route_feedback=True``): close
    placement-bound nets by nudging parts, with the **real KRT probe** as the
    accept gate (``authoring/pcb/route_feedback.py``). Runs on the *placed*
    emitted board (keepout context present) but **before** the strategic-copper
    via stamps, so any moved part still gets its vias on the new pads. The IC
    anchor never moves, so derived keepouts stay valid.

    AUTO-ENABLED for dense external-FET controllers: when ``circuit`` carries a
    recognized discrete half-bridge (a synchronous-buck controller's external power
    stage), the loop runs even without ``route_feedback=True`` — it is validated to
    cut the commutation cluster's placement-bound nets there (tps59124 20→16 unrouted
    on real Freerouting; design/powerstage_routability_scoping_2026-06-27.md). The
    recognizer returns ``[]`` on integrated converters / no-FET boards, so every other
    board stays byte-identical and ``route_feedback`` stays opt-in there. An explicit
    ``route_feedback=True`` still forces it on any board.

    Self-skips when the board wasn't placed or when KRT is unavailable (diagnosis is
    advisory — never a hard failure). Overwrites ``pcb_path`` in place only when a move
    is accepted; records the delta in ``report['route_feedback']``."""
    if not place_board:
        return
    if not enable:
        # gate the default-on behaviour on a recognized external half-bridge — the
        # exact board class the loop is validated to help; everywhere else byte-id.
        try:
            from silkrein.layout.authoring.pcb import footprint_geom as _g
            from silkrein.layout.authoring.pcb.half_bridge import recognize_half_bridges
            from silkrein.layout.authoring.pcb.route_feedback import _ANCHOR_PAD_COUNT
            ic_refs = {p.ref for p in circuit.parts
                       if len(_g.pad_world_positions(
                           p, at=(0.0, 0.0), rot_deg=p.rotation_deg))
                       >= _ANCHOR_PAD_COUNT}
            enable = bool(recognize_half_bridges(circuit.nets, ic_refs))
        except Exception:
            enable = False
    if not enable:
        return
    try:
        from silkrein.layout.authoring.pcb.route_feedback import refine_pcb_by_routability
        res = refine_pcb_by_routability(pcb_path, circuit, out_pcb=pcb_path)
    except Exception as exc:  # advisory: a loop failure must not sink the build
        report["route_feedback"] = {"accepted": False, "error": repr(exc)}
        return
    report["route_feedback"] = res.to_dict()


def _resolve_half_bridge_enable(circuit, enable) -> bool:
    """Resolve a tri-state ``enable`` (True/False/None) for an external-FET
    half-bridge lever: explicit ``True``/``False`` wins; ``None`` ⇒ auto-enable
    iff the circuit carries a recognized discrete half-bridge (the exact board
    class these levers help). Integrated converters / no-FET boards recognize
    ``[]`` ⇒ False ⇒ byte-identical. Never raises (auto degrades to off)."""
    if enable is not None:
        return bool(enable)
    try:
        from silkrein.layout.authoring.pcb import footprint_geom as _g
        from silkrein.layout.authoring.pcb.half_bridge import recognize_half_bridges
        from silkrein.layout.authoring.pcb.route_feedback import _ANCHOR_PAD_COUNT
        ic_refs = {p.ref for p in circuit.parts
                   if len(_g.pad_world_positions(
                       p, at=(0.0, 0.0), rot_deg=p.rotation_deg)) >= _ANCHOR_PAD_COUNT}
        return bool(recognize_half_bridges(circuit.nets, ic_refs))
    except Exception:
        return False


def _stamp_recipe_gate_escapes(pcb_path, circuit, *, enable, place_board) -> int:
    """Redirect #2 lever B — the external-FET gate-net inner escape.

    On a recognized discrete half-bridge the commutation cluster is frozen at a
    standoff past the analog companion ring, so each 2-node gate / PGND-return net
    (controller DRVH/DRVL/PGND ↔ FET) must cross that dense F.Cu ring to reach its
    controller pin — the structural unrouted residual
    (design/powerstage_routability_scoping_2026-06-27.md). This stamps a small
    via-in-pad at both terminals of each such net so the router dives it onto a
    free inner/back layer instead of fighting the ring (no stamped inner track —
    the all-layer switcher keep-out drops one; FR routes around it). Measured
    tps59124: 13 → 11 unrouted on real Freerouting.

    AUTO-ENABLED on a recognized external half-bridge (``enable=None``); explicit
    ``True``/``False`` overrides. Integrated / no-FET boards ⇒ no-op (byte-identical).
    No-op without ``place_board`` or ``kicad-cli`` (the DRC oracle the via-in-pad
    filter needs). Returns the stamped via count."""
    if not place_board or not _resolve_half_bridge_enable(circuit, enable):
        return 0
    from silkrein.layout.authoring.recipes import generate_gate_escape_vias
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    vias = generate_gate_escape_vias(circuit, pcb_path, cli=cli)
    if vias:
        # 0.3 mm OD matches the generator's filtered size (NOT 0.25 — see its
        # docstring: the smaller via half-routes a marginal pin and regresses).
        # The 0.15 mm drill is below the mechanical minimum, so this is a LASER
        # MICROVIA (F.Cu↔In1.Cu) — the only manufacturable form. KiCad checks it
        # against min_microvia_* (the HDI board emits those rules) instead of the
        # through-hole minimum, so the 12 drill_out_of_range errors clear. Guard:
        # only when In1.Cu is a FREE layer (the gate net drops onto it); if a future
        # half-bridge recipe pours In1 as a plane, keep the legacy through-via so the
        # escape still reaches a non-plane layer (B.Cu).
        in1_free = "In1.Cu" not in _poured_layers(pcb_path)
        micro_kw = (dict(via_micro=True, via_layers=("F.Cu", "In1.Cu"))
                    if in1_free else {})
        stamp_fixed_wiring_file(pcb_path, [], vias,
                                via_size_mm=0.3, via_drill_mm=0.15, **micro_kw)
    return len(vias)


def declined_via_warnings(report) -> list:
    """SR-3419, SR-3424 — one warning per recipe stamp that refused a via, so a caller who
    reads only ``warnings`` still learns the array came up short. The records
    themselves stay in ``layout_recipes["<stamp>_declined"]``."""
    out = []
    for key in ("wide_net_vias_declined", "return_vias_declined", "sense_vias_declined"):
        recs = (report or {}).get(key) if isinstance(report, dict) else None
        unchecked = [r for r in recs or () if NO_REPORT in (r.get("drc_types") or ())]
        recs = [r for r in recs or () if r not in unchecked]
        what = key.removesuffix("_declined").replace("_", " ")
        if unchecked:
            out.append(f"{what}: {len(unchecked)} via(s) not placed — KiCad gave no DRC report "
                       "on them, so nobody knows whether they are legal; build again")
        if not recs:
            continue
        where = ", ".join(
            f"{r['net']} at ({r['at_mm'][0]}, {r['at_mm'][1]})"
            + (f" [{'/'.join(c['pad'] for c in r['conflicts'])}]"
               if r.get("conflicts") else f" [{'/'.join(r.get('drc_types') or ())}]")
            for r in recs)
        out.append(f"{what}: {len(recs)} "
                   f"via(s) not placed — the ring would touch or crowd another "
                   f"net's copper: {where}")
    return out


def note_unplaced_copper(pcb_result: dict, report, skipped) -> None:
    """File what the recipe stamps asked for and the board did not get: SR-2066's
    ``layout_recipes["fixed_wiring_skipped"]`` + its warning (a net the board
    does not carry), SR-3419's warning per stamp that refused a via, and SR-3523's
    per thermal via field refused on a pad that is not ground."""
    from silkrein.route.autorouter.fixed_wiring import skipped_warning
    notes = []
    if skipped:
        if isinstance(report, dict):
            report["fixed_wiring_skipped"] = skipped
        notes.append(skipped_warning(skipped, "recipe stamp"))
    notes += declined_via_warnings(report)
    notes += refused_field_warnings(report)
    if notes:
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), *notes]


def _stamp_recipe_wide_net_vias(pcb_path, bounds, circuit,
                                report: "dict | None" = None) -> int:
    """Phase 17 E5 — stamp each recipe's inner-layer wide-net bridging vias onto
    the emitted board, **DRC-filtered** (KiCad as the obstacle oracle).

    The pre-E5 inline emit (``pcb_writer._emit_wide_net_vias``) was geometry-only,
    so on a fine-pitch no-exposed-pad package a bridge via could land right on the
    IC's switch pad and short it: the genuine BQ25622 WQFN-HR-18 dropped an SW
    wide-net via on pad 16 → 3 DRC errors (1 ``shorting_items`` GND↔SW + 2
    ``hole_clearance`` against pads 15/17). Routing the build flag through
    :func:`...recipes.generate_wide_net_vias` with the DRC oracle drops the
    offending via (the same filter the return-via / thermal-field paths use), so
    the one-call board is DRC-clean. A clean part (the TPS61235 RWL0009A) keeps
    both SW vias — the filter only removes the ones that actually violate. Without
    a ``kicad-cli`` only the DRC half is lost: the geometric pad guard still
    refuses a via whose ring would touch or crowd another net's pad (SR-3419 — the
    old no-oracle path was the unfiltered inline result, the pad-16 via included).
    Every via refused is listed in ``report["wide_net_vias_declined"]`` (net,
    position, reason, the pads in the way). Returns the stamped via count."""
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_wide_net_vias
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        cli = None                         # no oracle → geometric pad guard only
    vias: list = []
    declined: list = []
    for b in bounds:
        vias += generate_wide_net_vias(b, circuit, pcb_path, cli=cli, declined=declined)
    if vias:
        stamp_fixed_wiring_file(pcb_path, [], vias)
    if declined and report is not None:
        report["wide_net_vias_declined"] = declined
    return len(vias)


def _stamp_recipe_inner_links(pcb_path, bounds, circuit) -> int:
    """Phase 17 session 13 — stamp each recipe's deterministic **inner links**
    onto the emitted (unrouted) board: for every ``inner_link`` wide-net (+ the
    IC's ground pads), a via at the IC pad (stub+via composite where the
    WQFN-HR inner row pinches), a via at the nearest companion pad, and a wide
    inner-layer track joining them. The ONLY mechanism that lands copper on a
    0.4 mm inner-row power pad (track / zone-fill / beside-the-row via all
    measured dead — see design/phase17_freerouting_closure_plan_2026-06-10.md);
    NO zones involved. Fill-aware sequential DRC probes (KiCad as the obstacle
    oracle); stamped per-bound so each recipe's probe sees the previous one.
    Returns the stamped element count (0 without ``kicad-cli`` — the ladder
    needs the oracle).

    **WQFN-HR SW multi-via stitch (2026-06-17, R3 gap).** An ``inner_layer``
    wide-net (the bq25622 SW node, §11.1 pt5 "via'd down with MULTIPLE vias to a
    second internal layer") also wants its ``min_vias`` array. The ladder reaches
    the IC pad, but on the WQFN-HR the SW IC pad (pad 16, 0.4 mm-pitch inner row)
    takes no via beside it — every ladder rung shorts the neighbouring GND copper —
    so the ladder skips SW and 0 SW vias land. The datasheet vias the SW node down
    AT the inductor / boot-cap pads (which DO take a via, same-net via-in-pad) with
    a wide trace back to the SW pin; ``generate_wide_net_vias`` realises exactly
    that array (DRC-filtered, every net pad offered), so it is composed into the
    inner-link stamp for ``inner_layer`` nets. Reuses any via the ladder already
    dropped on the net (``generate_wide_net_vias`` lands on the pads, the ladder on
    its escape rungs — distinct spots; a same-net duplicate barrel would be a
    hole-clearance error the DRC filter drops anyway)."""
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_inner_links, generate_wide_net_vias
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    n = 0
    for b in bounds:
        wires, vias = generate_inner_links(b, circuit, pcb_path, cli=cli)
        if wires or vias:
            stamp_fixed_wiring_file(pcb_path, wires, vias)
            n += len(wires) + len(vias)
        # The inner-layer wide-net via array (the SW §pt5 multi-via stitch) is
        # stamped AFTER the ladder so its DRC filter sees the ladder's copper and
        # drops any via that would now collide. No-op unless the recipe declares
        # an ``inner_layer`` wide net.
        if any(getattr(w, "inner_layer", False)
               for w, _net in getattr(b, "wide_nets", []) or []):
            wn_vias = generate_wide_net_vias(b, circuit, pcb_path, cli=cli)
            if wn_vias:
                stamp_fixed_wiring_file(pcb_path, [], wn_vias)
                n += len(wn_vias)
    return n


def _stamp_recipe_hot_loop(pcb_path, bounds, circuit) -> int:
    """Phase 17 E3 — stamp each recipe's hot-loop wiring onto the emitted board as
    locked ``(type fix)`` ground-truth copper (the D4 force path, wired into the
    default build flow).

    The datasheet's high-di/dt commutation loop (VBUS → input cap → IC power pin →
    … → PGND) is the trace whose length most inflates loop inductance; pinning it
    deterministically makes it *ground truth* the autorouter routes around, instead
    of a router accident. Uses the **DRC-oracle escape variant**
    (:func:`...recipes.generate_hot_loop_escape_wiring`): the raw straight cap→pin
    trace shorts on a dense fine-pitch package (the WQFN-HR-18 gives 8 DRC errors),
    so each trace is truncated to the longest prefix that stamps DRC-clean and the
    router completes the short pin-entry stub. The result is correct-by-construction
    (KiCad is the obstacle oracle) and deterministic run-to-run. Returns the stamped
    trace count (0 when no ``kicad-cli`` is available — the escape filter needs the
    oracle). The GND return-via-down is left to ``return_vias`` (kept separate so
    the F.Cu hot loop + the vias compose)."""
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_hot_loop_escape_wiring
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    wires: list = []
    for b in bounds:
        w, _v = generate_hot_loop_escape_wiring(b, circuit, pcb_path, cli=cli)
        wires += w
    if wires:
        stamp_fixed_wiring_file(pcb_path, wires, [])
    return len(wires)


def _stamp_recipe_pin_escape_stubs(pcb_path, bounds, circuit) -> int:
    """Phase 17 session 12 — stamp a ``(type fix)`` escape stub for every netted
    F.Cu pad of each recipe IC onto the emitted (unrouted) board.

    A stub rooted ON the pad extends the attachment region past the
    neighbouring pads so the router can connect at normal clearance. DRC-oracle
    filtered (stubs shrink/drop when a companion sits hard against the pin), so
    it degrades gracefully on cramped placements. Stamped PRE-route — the
    reliable path: pre-stamped board copper survives the SES round trip, whereas
    ``autoroute(fixed_wires=…)`` copper exists only inside the DSN. Returns the
    stamped stub count (0 without ``kicad-cli`` — the filter needs the oracle).

    ⚠ **Measured NEGATIVE for Freerouting refusal-closure** (2026-06-10, see
    design/phase17_freerouting_closure_plan_2026-06-10.md): on the BQ25622 /
    TPS61235 capstones, full-perimeter stubs made the unconnected count WORSE
    (bq 7→8, t6 2→3 + a DRC error) and even pin-targeted stubs didn't get the
    router to attach to the stub ends (7→8). Do not reach for this flag to fix
    unconnected items; it remains available as deterministic escape geometry
    for boards where pre-drawn pad exits are wanted for their own sake.
    """
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_pin_escape_stubs
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    wires: list = []
    for b in bounds:
        wires += generate_pin_escape_stubs(b, circuit, pcb_path, cli=cli)
    if wires:
        stamp_fixed_wiring_file(pcb_path, wires, [])
    return len(wires)


def _stamp_recipe_wide_net_escapes(pcb_path, bounds, circuit, report=None) -> int:
    """Mode-B routing remediation — stamp a fixed escape from each recipe wide
    net's IC pad to its nearest companion onto the emitted (unrouted) board.

    Generalizes the proven SW escape to every ``wide_nets`` role: a full-width
    power trace can't exit between the wide pad's neighbours, so Freerouting
    leaves it at 0 segments (the route_grader / wide_traces residual). The
    pre-stamped dogleg gives FR an anchor off the congested pin row; FR routes the
    rest at the recipe width. A net with no run clear of the other nets' pads and
    the rule areas gets none (#617), and ``report["wide_net_escapes_refused"]``
    names it and what is in the way. Returns the stamped escape count (0 without
    ``kicad-cli``, like the other recipe stampers)."""
    if not bounds:
        return 0
    from silkrein.layout.authoring.recipes import generate_wide_net_escapes
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
    try:
        from silkrein.core.cli import KiCadCli
        cli = KiCadCli()
    except Exception:
        return 0
    wires: list = []
    refused: list = []
    for b in bounds:
        wires += generate_wide_net_escapes(b, circuit, pcb_path, cli=cli, refused=refused)
    if refused and report is not None:
        report["wide_net_escapes_refused"] = refused
    if wires:
        stamp_fixed_wiring_file(pcb_path, wires, [])
    return len(wires)


