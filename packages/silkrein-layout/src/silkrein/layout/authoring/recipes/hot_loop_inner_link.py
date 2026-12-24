"""Phase 17 session 13: the inner link — rungs, planned pour outlines, local power pours.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.analysis.analysis.pdn import _parse_pads
from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.route.autorouter.dsn_si import FixedVia, FixedWire

from .hot_loop_drc import (
    _DRC_BLOCKING_KINDS,
    _probe_drc_report,
)
from .hot_loop_stitch import (
    _point_in_poly,
)
from .hot_loop_stubs import (
    _ic_pad_geometry,
)
from .hot_loop_thermal import (
    _ic_ground_net,
)
from .hot_loop_wide_vias import (
    _net_pad_positions,
)
from .schema import GROUND_ROLE_ALIASES

# --- Phase 17 session 13: the inner link -------------------------------------
#
# The invariant Freerouting refusals on the WQFN-HR are its inner-row power
# pads (0.2 × 1.0 mm at 0.4 mm pitch): no track fits the 0.2 mm neighbour
# corridor at any clearance, zone fill retreats off the pad (the flanking
# pads' clearance voids isolate its blob, which island removal then deletes),
# and a standard 0.6/0.3 via can NEVER sit beside the row (lateral gap is
# exactly 0 along the whole pad). The ONE geometrically-alive attach — what
# the datasheet itself does with pours on Inner Layer 3 — is to go DOWN:
# a via in/at the pad to inner copper. Where the pad centre is pinched by the
# corner necks, the pad's free end opens INTO the package interior (the
# VQFN-HR "high-routing" geometry), so a pad-width stub straight out the free
# end, terminating AT a via past the row (centre ≥ pad_end + clearance +
# via_r), lands DRC-legal. All measured; see
# design/phase17_freerouting_closure_plan_2026-06-10.md.
#
# ``generate_inner_links`` realises that as the **inner link** — three pieces
# of copper, NO zones (tracks dodge all four measured zone/fill mechanisms):
#   1. a via at the IC pad — ladder: pad centre → inner-end shift → the
#      stub+via composite, each probed ONE AT A TIME (joint stamping of
#      mutually-near candidates collides and drops everything — measured);
#   2. a via at the nearest companion pad on the net (0805/1206 pads host a
#      0.6/0.3 via trivially);
#   3. a stamped wide inner-layer track joining the two via centres.
# Every element terminates at a pad or a via (the fixed-copper rule), so the
# router treats the net as already served. For the IC's ground net the via
# alone suffices (it lands in the GND planes) — pieces 2-3 are skipped.


def _inner_link_rungs(pad, centroid, pads_all, *, clearance_mm, via_r_mm,
                      stub_w_cap):
    """The candidate ladder for one IC pad: ``(via_at, stub_or_None)`` tuples,
    cheapest first. Direction = the pad's long axis toward the package
    centroid (the WQFN-HR free end). Shifts past the pad end carry the
    pad-width escape stub (the composite); the via itself no longer overlaps
    the pad there, so the stub IS the attach.

    The WQFN-HR's inner rows come in OPPOSING PAIRS (~0.9 mm end-to-end on the
    BQ25622 — exactly via + 2×clearance): a fixed composite offset overshoots
    into the facing pad (measured: 0.10 actual vs 0.15 required). The
    principled inward rung is therefore the **corridor midpoint** between this
    pad's end and the nearest opposing copper in the stub's lateral window.
    Where inward is dead (the VBUS corner-neck pocket is 0.964 mm wide vs the
    1.0 a HighCurrent-class via needs), the ladder falls back OUTWARD past the
    perimeter row's far end into open space."""
    (px, py), (hx, hy) = pad["w"], pad["half"]
    ax = 0 if hx >= hy else 1                       # long axis
    lat = 1 - ax
    half = pad["half"][ax]
    d = centroid[ax] - pad["w"][ax]
    sgn = 1.0 if d >= 0 else -1.0
    u = (sgn, 0.0) if ax == 0 else (0.0, sgn)
    stub_w = min(stub_w_cap, 2 * pad["half"][lat])
    lat_win = via_r_mm + clearance_mm - 1e-3        # opposing/neighbour window

    def at(shift):                                  # shift > 0 ⇒ toward centroid
        return (px + u[0] * shift, py + u[1] * shift)

    rungs: list[tuple[tuple, float | None]] = [(at(0.0), None)]
    # inner-end shift: via still overlaps its own pad, body pushed off the row
    rungs.append((at(max(0.0, half - via_r_mm / 2)), None))
    own_end_s = pad["w"][ax] * sgn + half           # projected coordinate s
    # inward corridor midpoint vs the nearest opposing pad edge
    opp = [q["w"][ax] * sgn - q["half"][ax] for q in pads_all
           if q is not pad and q.get("net") != pad.get("net")
           and q["w"][ax] * sgn - q["half"][ax] > own_end_s + 1e-6
           and abs(q["w"][lat] - pad["w"][lat]) < q["half"][lat] + lat_win]
    if opp:
        mid_s = (own_end_s + min(opp)) / 2
        rungs.append((at(mid_s - pad["w"][ax] * sgn), stub_w))
    # fixed inward offsets (no opposing pad, or the midpoint probe fails)
    for extra in (0.05, 0.2):
        rungs.append((at(half + clearance_mm + via_r_mm + extra), stub_w))
    # outward: past the farthest neighbour pad end in the lateral corridor
    # (the pin-escape-stub geometry, but terminated AT a via)
    t_clear = own_end_s - 2 * half                  # own outer end, projected -s
    for q in pads_all:
        if q is pad:
            continue
        if abs(q["w"][lat] - pad["w"][lat]) > q["half"][lat] + lat_win:
            continue
        t_clear = min(t_clear, q["w"][ax] * sgn - q["half"][ax])
    for extra in (0.05, 0.2):
        out_s = t_clear - clearance_mm - via_r_mm - extra
        rungs.append((at(out_s - pad["w"][ax] * sgn), stub_w))
    # lateral side-steps (session-13 slot exhaustion, the BAT-8/SW-16 shared
    # corridor): every axial slot can be claimed by an earlier link's via —
    # jog the via sideways into the neighbouring inter-column channel, the
    # pad-width stub runs diagonally and the DRC oracle judges it. Only the
    # stub-carrying composites jog (a pad-overlap via can't move laterally).
    lat_u = (0.0, 1.0) if ax == 0 else (1.0, 0.0)
    for shift in (half + clearance_mm + via_r_mm + 0.05,
                  half + clearance_mm + via_r_mm + 0.2):
        base = at(shift)
        for lo in (0.45, -0.45, 0.85, -0.85):
            rungs.append(((base[0] + lat_u[0] * lo,
                           base[1] + lat_u[1] * lo), stub_w))
    return rungs


def _errors_near(rep, spots, tol=0.5):
    """Probe errors with an item positioned within ``tol`` of any spot."""
    bad_kinds = _DRC_BLOCKING_KINDS
    out = []
    for v in rep.get("violations", []):
        if v.get("severity") != "error" or v.get("type") not in bad_kinds:
            continue
        for itm in v.get("items", []):
            pos = itm.get("pos") or {}
            x, y = pos.get("x"), pos.get("y")
            if x is None:
                continue
            if any(abs(x - sx) <= tol and abs(y - sy) <= tol for sx, sy in spots):
                out.append(v.get("type"))
                break
    return out


def planned_pour_outline(
    circuit, pcb_path: "str | Path", net: str, margin_mm: float = 1.0,
    *, exclude_ref_prefixes: "tuple" = (),
) -> "list[tuple[float, float]] | None":
    """The MERGED rectangular outline for a post-route pour on ``net``: the
    bbox of every pad on the net, inflated by ``margin_mm``. One merged
    region (not per-cluster islands) is deliberate — rounds 9-11 measured
    that the pour must BRIDGE the net's pad clusters through their vias, or
    a via-only link bonds a floating island and closes nothing. Pass the
    result both to ``generate_inner_links(planned_pours={net: [outline]})``
    and (verbatim) to ``stamp_zone_pours_file`` after routing. ``None`` when
    the net has no resolvable pads. ``exclude_ref_prefixes`` (e.g. ``("R",)``)
    keeps high-impedance taps out of the hull (see :func:`_net_pad_positions`)."""
    from silkrein.analysis.analysis.pdn import _parse_pads
    from silkrein.core import sexpr as _sexpr
    pads = _parse_pads(_sexpr.load(Path(pcb_path)))
    pts = _net_pad_positions(circuit, pads, net,
                             exclude_ref_prefixes=exclude_ref_prefixes)
    if not pts:
        return None
    x0 = min(p[0] for p in pts) - margin_mm
    x1 = max(p[0] for p in pts) + margin_mm
    y0 = min(p[1] for p in pts) - margin_mm
    y1 = max(p[1] for p in pts) + margin_mm
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def local_power_pour_specs(
    circuit, pcb_path: "str | Path", nets: "list[str]", *,
    margin_mm: float = 0.5, layer: str = "F.Cu", priority: int = 5,
    min_thickness_mm: float = 0.25, exclude_ref_prefixes: "tuple" = ("R",),
) -> "list[dict]":
    """Phase 18 — local F.Cu power pours, the datasheet Fig 11-2 top-layer move.

    For each power net, a tight local pour (``planned_pour_outline`` at a small
    ``margin_mm``) over the cap+pin cluster, at ``priority`` ABOVE the GND flood
    so it carves its island out of the top ground fill (KiCad fills high
    priority first; the flood voids around it with clearance). Stamp the result
    AFTER routing, together with the GND flood + SW island, then ``refill_zones``
    — same "pour last" workflow as :func:`stamp_zone_pours_file`.

    ``exclude_ref_prefixes`` (default ``("R",)``, Phase 19 S2) keeps the island
    on the POWER cluster (IC pin + caps + inductor) by dropping high-impedance
    resistor taps — a feedback divider or enable pull-up on the rail would
    otherwise drag the hull across the IC and fragment the fill (measured on the
    tps61235 VOUT/VIN rails). No-op for nets whose only members are the IC pin +
    caps (BQ VBUS/SYS/BAT/REGN, tps25810 OUT/IN1).

    ``island_removal_mode`` is 0 (SR-612): KiCad removes fill fragments that hold
    no pad/via/track, so orphan slivers never reach the board — they were pure
    hull-vs-foreign-copper artifacts, yet each one landed in
    ``unconnected_items`` as a ``Zone[X] <-> Zone[X]`` pair AND in
    ``isolated_copper``, polluting every routing-residual number and the M5
    placement metric (tps65263: 2 of 9 "residual" were orphan slivers). The
    phase-18 fragmentation signal ("a pour that can't form one connected
    island is REPORTED, not silently dropped" — PMID's corridor split) is
    PRESERVED: a genuinely split pour's fragments each hold net items, so
    KiCad keeps them and still reports the pair; the island count is also
    surfaced explicitly via :func:`pour_fragmentation` (M5's detail dict + the
    gallery harness), a channel the routing residual doesn't share. Pass only
    nets whose cluster a single F.Cu island can bridge; PMID on the BQ WQFN-HR
    does not (its pin-17 patch is walled off the cap region by the VBUS/SW
    corridor vias — see the phase-18 ledger). Returns one pour dict per net
    with a resolvable outline; nets with no pads are skipped."""
    specs: list[dict] = []
    for net in nets:
        outline = planned_pour_outline(circuit, pcb_path, net, margin_mm=margin_mm,
                                       exclude_ref_prefixes=exclude_ref_prefixes)
        if outline is None:
            continue
        specs.append({"net": net, "layer": layer, "outline": outline,
                      "priority": priority, "island_removal_mode": 0,
                      "min_thickness_mm": min_thickness_mm})
    _dedistinct_overlap_priorities(specs, base=priority,
                                   existing=_existing_zone_boxes(pcb_path))
    return specs


def _outline_bbox(outline):
    xs = [p[0] for p in outline]
    ys = [p[1] for p in outline]
    return (min(xs), min(ys), max(xs), max(ys))


def _boxes_overlap(a, b) -> bool:
    """Strict axis-aligned bbox intersection (a shared edge is NOT an overlap)."""
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1


def _existing_zone_boxes(pcb_path: "str | Path") -> "list[tuple]":
    """``(layers, bbox, priority)`` for every zone already on the board.

    A post-route local power pour lands on a board the recipe already floods
    (adp5052's build-time hot-loop pours put PVIN1/PVIN2/SW1/SW2 on F.Cu at
    priorities 1-8); if a new pour overlaps one of those at the SAME priority
    KiCad's DRC flags it (SR-116). We read each zone's OUTLINE polygon (the
    ``(polygon ...)`` child, not ``filled_polygon``) so the new pours can be
    given priorities that don't collide with what's there."""
    from silkrein.core import sexpr as _sexpr
    try:
        board = _sexpr.load(Path(pcb_path))
    except Exception:
        return []
    out: list[tuple] = []
    for zone in _sexpr.find_all(board, "zone"):
        layers: set = set()
        lyr = _sexpr.first(zone, "layer")
        if lyr and len(lyr) > 1:
            layers.add(str(lyr[1]))
        lyrs = _sexpr.first(zone, "layers")
        if lyrs:
            layers.update(str(x) for x in lyrs[1:])
        prio = 0
        pr = _sexpr.value_of(zone, "priority")
        if pr is not None:
            try:
                prio = int(pr)
            except (TypeError, ValueError):
                prio = 0
        poly = _sexpr.first(zone, "polygon")  # the OUTLINE (not filled_polygon)
        if poly is None or not layers:
            continue
        pts = _sexpr.first(poly, "pts")
        if pts is None:
            continue
        outline_pts = [(float(xy[1]), float(xy[2])) for xy in pts[1:]
                       if _sexpr.tag_of(xy) == "xy" and len(xy) >= 3]
        if not outline_pts:
            continue
        xs = [p[0] for p in outline_pts]
        ys = [p[1] for p in outline_pts]
        out.append((layers, (min(xs), min(ys), max(xs), max(ys)), prio))
    return out


def _dedistinct_overlap_priorities(
    specs: "list[dict]", *, base: int, existing: "list[tuple] | None" = None,
) -> None:
    """Give overlapping same-layer zones DISTINCT priorities (in place).

    KiCad's DRC flags two copper zones whose outlines overlap AND share a
    priority ("intersecting zones must have distinct priorities"): with equal
    priority KiCad can't decide which voids around which. ``local_power_pour_specs``
    stamps every island at the same ``base`` priority, so a new pour can collide
    both with another new pour (adp5052 PVIN1-5/VOUT5 hulls) and with a
    build-time zone already on the board (adp5052's hot-loop PVIN2 F.Cu island,
    SR-116). We bump priorities ONLY when there is an ACTUAL overlap — an island
    that overlaps nothing keeps ``base``, so a board whose local pours don't
    collide stays fill- (and byte-) identical.

    Greedy in net-list order: each spec takes the lowest priority ``>= base``
    not used by any zone it overlaps (existing board zones + earlier-assigned
    specs on the same layer). Outlines from :func:`planned_pour_outline` are
    axis-aligned rectangles, so overlap is exact strict bbox intersection."""
    existing = existing or []
    for i, s in enumerate(specs):
        layer = s.get("layer")
        box = _outline_bbox(s["outline"])
        used: set = set()
        for (e_layers, e_box, e_prio) in existing:
            if layer in e_layers and _boxes_overlap(box, e_box):
                used.add(e_prio)
        for j in range(i):
            o = specs[j]
            if o.get("layer") == layer and _boxes_overlap(box, _outline_bbox(o["outline"])):
                used.add(o["priority"])
        prio = base
        while prio in used:
            prio += 1
        s["priority"] = prio


def generate_inner_links(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    track_width_mm: float = 0.5,
    inner_layer: "str | None" = None,
    clearance_mm: float = 0.15,
    stub_width_cap_mm: float = 0.2,
    include_ground: bool = True,
    wire_type: str = "fix",
    dogleg_z: bool = False,
    planned_pours: "dict[str, list[list[tuple[float, float]]]] | None" = None,
    trace=None,
) -> "tuple[list[FixedWire], list[FixedVia]]":
    """Deterministic inner links for every ``inner_link`` wide-net of ``bound``
    (+ the IC's ground pads when ``include_ground`` — the same pad class, via-only
    since the via lands in the GND planes). See the module note above.

    ``inner_layer=None`` derives the track layer from the recipe: the inner
    layer its non-ground (SW) pour lives on — the datasheet's "Inner Layer 3"
    routing copper (``In2.Cu`` on the golden 4-layer stack, ``In3.Cu`` on the
    6-layer recipe) — falling back to ``In2.Cu``. Never a ground-plane layer.

    Returns ``(wires, vias)`` for ``stamp_fixed_wiring_file`` — stamp BEFORE
    routing/DSN export (pre-stamped board copper is the reliable path). Probes
    are sequential and fill-aware (:func:`_probe_drc_report`): each candidate is
    judged against the board + every previously accepted element, one at a time.
    A net whose every ladder rung probes dirty is skipped and reported by count —
    never forced. Without ``cli`` returns ``([], [])`` (the ladder NEEDS the
    oracle; unvetted geometry against a 0.4 mm row would short it)."""
    import shutil
    import tempfile

    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

    if cli is None:
        return [], []
    pcb_path = Path(pcb_path)
    nets = [net for w, net in getattr(bound, "wide_nets", []) or []
            if getattr(w, "inner_link", False)]
    if not nets:
        return [], []
    track_w = {net: (w.width_mm or track_width_mm)
               for w, net in getattr(bound, "wide_nets", []) or []}
    gnet = _ic_ground_net(circuit, bound.ic_ref) if include_ground else None
    if gnet and gnet not in nets:
        # Ground probes FIRST (round 12, 2026-06-12): a ground rung is the
        # cheapest slot claim there is — one via, no exit track, accepted at
        # ANY clean spot (it bonds the planes) — so it should never be the
        # starvation victim of the wide nets' corridor shuffle (round 11
        # starved GND pad 15 purely because ground used to probe last).
        nets.insert(0, gnet)
    if inner_layer is None:
        ground_bare = {a.upper() for a in GROUND_ROLE_ALIASES}
        for pour_spec, pnet in getattr(bound, "pours", []) or []:
            if pnet.rsplit("/", 1)[-1].upper() in ground_bare:
                continue
            inner = [ly for ly in (getattr(pour_spec, "layers", []) or [])
                     if ly.startswith("In")]
            if inner:
                inner_layer = inner[0]
                break
        inner_layer = inner_layer or "In2.Cu"

    geo = _ic_pad_geometry(pcb_path, bound.ic_ref)
    if not geo:
        return [], []
    cx = sum(p["w"][0] for p in geo) / len(geo)
    cy = sum(p["w"][1] for p in geo) / len(geo)
    doc = sexpr.load(pcb_path)
    all_pads = _parse_pads(doc)
    via_r = via_size_mm / 2
    # vias already on the board (e.g. a wide-net bridge via on the companion
    # pad): a duplicate barrel at the same spot is a hole-clearance error, so
    # the link REUSES an existing via instead of stamping its own.
    board_vias: list[tuple[float, float]] = []
    for v in sexpr.find_all(doc, "via"):
        for el in v:
            if isinstance(el, list) and el and str(el[0]) == "at":
                board_vias.append((float(el[1]), float(el[2])))
    # same-net pour outlines per (net, layer) — a via landing INSIDE its own
    # net's inner island needs no track: the island IS the link (the
    # datasheet's Fig 11-3 mechanism; same-net fill bonds to the via barrel)
    pour_polys: dict = {}
    for z in sexpr.find_all(doc, "zone"):
        zname, zlayers, zpts, zko = None, [], [], False
        for el in z:
            if not isinstance(el, list) or not el:
                continue
            t = str(el[0])
            if t == "net_name" or (t == "net"
                                   and not isinstance(el[1], (int, float))):
                zname = str(el[1])
            elif t in ("layer", "layers"):
                zlayers = [str(x) for x in el[1:]]
            elif t == "keepout":
                zko = True
            elif t == "polygon":
                for sub in el:
                    if isinstance(sub, list) and sub and str(sub[0]) == "pts":
                        zpts = [(float(xy[1]), float(xy[2])) for xy in sub[1:]
                                if isinstance(xy, list) and str(xy[0]) == "xy"]
        if not zko and zname and zpts:
            for ly in zlayers:
                pour_polys.setdefault((zname, ly), []).append(zpts)

    acc_wires: list[FixedWire] = []
    acc_vias: list[FixedVia] = []

    with tempfile.TemporaryDirectory(prefix="kicad_mcp_il_") as td:
        probe = Path(td) / "probe.kicad_pcb"

        # Unconnected-delta guard (measured 2026-06-12): a candidate can probe
        # error-clean while its through-barrels void the In1/B GND fill enough
        # to STRAND a neighbouring plane via — KiCad reports that as a new
        # top-level unconnected item, which an errors-only probe never sees
        # (the PMID Z-thread closed its own link and orphaned a GND field via
        # from U1 pad 15). Track the board's unconnected count: an ACCEPTING
        # probe must strictly reduce it (it closes >= 1 connection and
        # fragments nothing); the via-rung pre-gate must not raise it.
        # ``planned_pours`` (round 7-8, 2026-06-12): a via-only rung landing
        # inside a pour outline that the CALLER will stamp POST-ROUTE (the
        # "pour last" workflow — post-route pours are measured DRC-safe and
        # FR-invisible) is accepted like an own-pour rung, but with a
        # NO-INCREASE gate instead of strict-decrease: the bare via closes
        # nothing at stamp time — the closure materialises when the island
        # is poured over it. Without this, the unconnected-delta guard
        # rightly rejects the via and the pad stays walled (SW pad 16).
        unc_baseline: list[int | None] = [None]

        def _ok(cand_wires, cand_vias, spots, label, accept=True, strict=True):
            shutil.copy(pcb_path, probe)
            # SR-1202: the rules travel with the probe.
            stage_design_rules(probe, rules_from=pcb_path)
            stamp_fixed_wiring_file(probe, acc_wires + cand_wires,
                                    acc_vias + cand_vias,
                                    via_size_mm=via_size_mm,
                                    via_drill_mm=via_drill_mm)
            rep = _probe_drc_report(probe, cli)
            if rep is None:
                return False
            bad = _errors_near(rep, spots)
            cnt = len(rep.get("unconnected_items", []) or [])
            if not bad and unc_baseline[0] is not None:
                if accept and strict and cnt >= unc_baseline[0]:
                    bad = [f"unconnected {unc_baseline[0]}->{cnt}"]
                elif cnt > unc_baseline[0]:
                    bad = [f"unconnected {unc_baseline[0]}->{cnt}"]
            if trace:
                trace(f"{label}: {'OK' if not bad else bad}")
            if not bad and accept:
                unc_baseline[0] = cnt
            return not bad

        # the bare-board count the first candidate is judged against
        shutil.copy(pcb_path, probe)
        # SR-1202: the rules travel with the probe.
        stage_design_rules(probe, rules_from=pcb_path)
        base_rep = _probe_drc_report(probe, cli)
        if base_rep is None:                 # no count to hold a candidate to
            return [], []
        unc_baseline[0] = len(base_rep.get("unconnected_items", []) or [])

        def _existing_via_near(pt, tol=0.2):
            return any(abs(pt[0] - vx) <= tol and abs(pt[1] - vy) <= tol
                       for vx, vy in board_vias)

        for net in nets:
            is_ground = (net == gnet)
            ic_pads = [p for p in geo if p["net"] == net]
            comp_pts = [pt for pt in _net_pad_positions(circuit, all_pads, net)
                        if all(math.dist(pt, p["w"]) > 1e-3 for p in geo)]
            for pad in ic_pads:
                w_mm = track_w.get(net) or track_width_mm

                def _link_pieces(start, targets, first_leg_corner=None):
                    """Greedy nearest-neighbour chain from ``start`` through
                    ``targets``: a via per pad (reused when one already sits
                    there) + an inner track per leg. The chain serves pads FR
                    refuses on its own (a net pad inside a foreign island's
                    outline is walled in the DSN — measured on SYS).

                    ``first_leg_corner`` doglegs the FIRST leg (the via's
                    package-interior exit) through intermediate bend(s) — a
                    point or a sequence of points: session-13 measured that
                    a rung's via can probe clean while every STRAIGHT inner
                    exit crosses the return/thermal barrel forest (PMID pad
                    17); the barrel rows leave channels only a lateral
                    offset + parallel run (a Z) can thread. All segments
                    stay one continuous via-to-via path, so the fixed-copper
                    rule (terminate at pad/via) still holds."""
                    vias_, wires_ = [], []
                    chain = [start]
                    rest = list(targets)
                    while rest:
                        nxt = min(rest, key=lambda q: math.dist(q, chain[-1]))
                        rest.remove(nxt)
                        if not _existing_via_near(nxt):
                            vias_.append(FixedVia(net=net, at_mm=nxt,
                                                  wire_type=wire_type))
                        pts = [chain[-1], nxt]
                        if len(chain) == 1 and first_leg_corner is not None:
                            corners = (list(first_leg_corner)
                                       if isinstance(first_leg_corner[0],
                                                     (tuple, list))
                                       else [first_leg_corner])
                            mids = [c for c in corners
                                    if math.dist(c, chain[-1]) > 1e-6
                                    and math.dist(c, nxt) > 1e-6]
                            pts = [chain[-1]] + mids + [nxt]
                        for a, b in zip(pts, pts[1:]):
                            if math.dist(a, b) > 1e-6:
                                wires_.append(FixedWire(
                                    net=net, layer=inner_layer, width_mm=w_mm,
                                    points=[a, b], wire_type=wire_type))
                        chain.append(nxt)
                    return wires_, vias_

                # Ladder CONTINUATION (measured): a via rung can probe clean
                # while no clean inner-track exit exists from it (the package
                # interior is a forest of return/thermal barrels and earlier
                # links' tracks). On a track failure keep DESCENDING the
                # ladder — a different via position often has the clean
                # diagonal (PMID: corridor via had no exit, the outward via
                # did). Accept the first rung whose FULL composite probes
                # clean; never force.
                done = False
                for ri, (via_at, stub_w) in enumerate(_inner_link_rungs(
                        pad, (cx, cy), geo, clearance_mm=clearance_mm,
                        via_r_mm=via_r, stub_w_cap=stub_width_cap_mm)):
                    if done:
                        break
                    ic_via = FixedVia(net=net, at_mm=via_at, wire_type=wire_type)
                    stub = (FixedWire(net=net, layer="F.Cu", width_mm=stub_w,
                                      points=[pad["w"], via_at],
                                      wire_type=wire_type)
                            if stub_w is not None else None)
                    in_own_pour = any(
                        _point_in_poly(via_at, poly)
                        for poly in pour_polys.get((net, inner_layer), []))
                    in_planned = any(
                        _point_in_poly(via_at, poly)
                        for poly in (planned_pours or {}).get(net, []))
                    # ground / own-pour / planned-pour rungs ARE the
                    # acceptance (via-only); otherwise this probe only gates
                    # the composite attempts. Planned-pour acceptance is
                    # non-strict — see the planned_pours note above.
                    via_only = is_ground or in_own_pour or in_planned
                    if not _ok([stub] if stub else [], [ic_via],
                               [via_at, pad["w"]],
                               f"{net} pad{pad['num']} rung{ri}",
                               accept=via_only,
                               strict=is_ground or in_own_pour):
                        continue
                    if via_only:
                        # the via lands in the GND planes / its own net's
                        # inner island / a pour the caller stamps post-route
                        # — the plane/island IS (or will be) the link
                        acc_vias.append(ic_via)
                        if stub is not None:
                            acc_wires.append(stub)
                        if trace:
                            kind = ("ground plane" if is_ground
                                    else "own pour" if in_own_pour
                                    else "planned pour")
                            trace(f"{net} pad{pad['num']} rung{ri}: "
                                  f"via-only ({kind})")
                        done = True
                        break
                    if not comp_pts:
                        break                      # nothing to link to — don't strand a via
                    # full chain first; fall back to the single nearest pad,
                    # then dogleg exit legs — straight exits can all cross
                    # the barrel forest while a bent one threads it (session
                    # 13's PMID 17). Two L corners, then Z channel-threads:
                    # the under-IC barrel rows leave inter-column channels
                    # offset laterally from the direct line (measured: the
                    # y≈103.6 row's 1.2 mm gap can't pass a 0.5 mm track at
                    # 0.15 clearance — the open channels sit ~1 mm to either
                    # side), so jog perpendicular to the leg's dominant
                    # axis, run parallel, rejoin at the target.
                    near = min(comp_pts, key=lambda q: math.dist(q, via_at))
                    variants = [(comp_pts, "near", None)] if len(
                        comp_pts) == 1 else [(comp_pts, "chain", None),
                                             ([near], "near", None)]
                    variants += [
                        ([near], "dogleg-v", (via_at[0], near[1])),
                        ([near], "dogleg-h", (near[0], via_at[1]))]
                    # Z channel-threads are OPT-IN (measured 2026-06-12, BQ
                    # golden): dogleg-z+0.8 closed PMID pad 17's link probe-
                    # clean, but the extra In2 copper DISPLACED Freerouting
                    # into two NEW post-route strands (a GND fill fragment +
                    # a dangling SW partial route) — net floor 2→3. The
                    # stamp-time oracle structurally can't see router
                    # displacement, so the default stays conservative; see
                    # design/phase17_session14_inner_link_dogleg_2026-06-12.md.
                    if dogleg_z:
                        dx, dy = near[0] - via_at[0], near[1] - via_at[1]
                        lat_u = ((1.0, 0.0) if abs(dy) >= abs(dx)
                                 else (0.0, 1.0))
                        for lo in (0.8, -0.8, 1.6, -1.6):
                            c1 = (via_at[0] + lat_u[0] * lo,
                                  via_at[1] + lat_u[1] * lo)
                            c2 = (c1[0] + (0.0 if lat_u[0] else dx),
                                  c1[1] + (0.0 if lat_u[1] else dy))
                            variants.append(
                                ([near], f"dogleg-z{lo:+g}", (c1, c2)))
                    for targets, tag, corner in variants:
                        wires_c, vias_c = _link_pieces(
                            via_at, targets, first_leg_corner=corner)
                        cand_w = ([stub] if stub is not None else []) + wires_c
                        cand_v = [ic_via] + vias_c
                        # watch every candidate segment along its length
                        # (endpoints + midpoint), not just the named anchor
                        # points — a Z-leg can short mid-run > tol from any
                        # corner and a spot-blind probe would false-pass
                        spots = [via_at, pad["w"]] + list(targets)
                        for wseg in cand_w:
                            (sa, sb) = wseg.points[0], wseg.points[-1]
                            spots += [sa, sb,
                                      ((sa[0] + sb[0]) / 2,
                                       (sa[1] + sb[1]) / 2)]
                        if _ok(cand_w, cand_v, spots,
                               f"{net} pad{pad['num']} rung{ri} {tag}"):
                            acc_vias += cand_v
                            acc_wires += cand_w
                            done = True
                            break
    return acc_wires, acc_vias
