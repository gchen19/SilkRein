"""Phase 17 A: island spines and per-pin escape stubs for fine-pitch attach.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.core.pad_copper import file_pad_box, is_custom_pad, pad_node_copper
from silkrein.core.pad_rect import parse_at
from silkrein.route.autorouter.dsn_si import FixedWire

from .comb_escape import escape_root
from .hot_loop_drc import (
    _DRC_BLOCKING_KINDS,
    _probe_drc_report,
)
from .hot_loop_wide_vias import (
    _net_pad_positions,
)
from .hot_loop_wiring import (
    _ref_pad_on_net,
)

# --- Phase 17 A: per-pin escape stubs (fine-pitch attach, 2026-06-09) -------
#
# The BQ route-stall bisect proved that a middle-of-row pin on a 0.4 mm
# (15.75 mil) pitch package cannot be track-attached under a standard
# 0.15 mm (6 mil) clearance — the corridor between neighbouring pads is only
# ~0.2 mm (7.9 mil), so ``width + 2*clearance`` never fits and Freerouting
# refuses the connection in pass #1. The datasheet attaches these pads with
# POURS. Deterministic equivalent: a short ``(type fix)`` stub straight out
# the pad's free end — a track no wider than the pad stays inside the pad's
# own corridor (edge-to-neighbour gap unchanged), which KiCad DRC accepts at
# standard rules; the stub end clears the neighbours' pad ends so the router
# can attach there with its normal clearance.


def generate_island_spines(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    width_mm: float = 0.3,
    wire_type: str = "fix",
    max_iter: int = 3,
) -> "list[FixedWire]":
    """Same-net **spine tracks** chaining each island pour's pads — session 12.

    An island pour exports to the DSN as a Specctra ``(plane …)``, which
    Freerouting NEVER routes; and foreign pads inside the island rectangle can
    pinch the zone *fill* into disconnected per-pad fragments (the t6 VOUT
    ``Zone + Zone`` unconnected item). Nothing will ever join those fragments
    at route time — so join them deterministically: a straight track between
    consecutive pads of the net (nearest-neighbour chain from the bound IC's
    pin), each leg DRC-vetted and dropped if it collides (KiCad as the
    obstacle oracle, like the hot-loop escapes). Every leg terminates at two
    pads of the net — the fixed-copper rule — and rides *inside* the island
    fill, guaranteeing the island is one electrical region regardless of how
    the fill fragments. Only island-shaped pours on outer layers are spined
    (a board-wide plane doesn't fragment this way).

    ⚠ Measured boundary (2026-06-10, the t6 VOUT capstone): a spine leg that
    must cross a recipe **keep-out** is dropped by the DRC filter
    (``items_not_allowed`` — the switcher quiet zone bars victim-net tracks),
    so a fill split whose pinch lies *inside* a keep-out persists — the t6
    VOUT ``Zone + Zone`` item is exactly that and stays at 2 unconnected.
    The spine closes fill fragmentation only where the gap is legally
    bridgeable; see design/phase17_freerouting_closure_plan_2026-06-10.md.
    """
    import shutil
    import tempfile

    from silkrein.analysis.analysis.pdn import _parse_pads as _pp
    from silkrein.core import sexpr as _sexpr
    from silkrein.core.cli import KiCadCli
    from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

    pcb_path = Path(pcb_path)
    cli = cli or KiCadCli()
    pads = _pp(_sexpr.load(pcb_path))

    nets: list[str] = []
    for pour_spec, net in getattr(bound, "pours", []) or []:
        if getattr(pour_spec, "shape", "plane") != "island":
            continue
        if not any(ly in ("F.Cu", "B.Cu")
                   for ly in getattr(pour_spec, "layers", []) or []):
            continue
        if net not in nets:
            nets.append(net)

    legs: list[FixedWire] = []
    for net in nets:
        pts = _net_pad_positions(circuit, pads, net)
        if len(pts) < 2:
            continue
        ic_pin = _ref_pad_on_net(circuit, net, bound.ic_ref)
        ic_pad = pads.get((bound.ic_ref, ic_pin)) if ic_pin else None
        start = ic_pad.world_at if ic_pad is not None else min(pts)
        chain = [min(pts, key=lambda p: math.dist(p, start))]
        rest = [p for p in pts if p != chain[0]]
        while rest:
            nxt = min(rest, key=lambda p: math.dist(p, chain[-1]))
            chain.append(nxt)
            rest.remove(nxt)
        for a, b in zip(chain, chain[1:]):
            legs.append(FixedWire(net=net, layer="F.Cu", width_mm=width_mm,
                                  points=[a, b], wire_type=wire_type))
    if not legs:
        return []

    bad_kinds = _DRC_BLOCKING_KINDS
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_spine_") as td:
        probe = Path(td) / "probe.kicad_pcb"
        active = list(legs)
        for _ in range(max_iter):
            if not active:
                return []
            shutil.copy(pcb_path, probe)
            # SR-1202: the rules travel with the probe.
            stage_design_rules(probe, rules_from=pcb_path)
            stamp_fixed_wiring_file(probe, active, [])
            rep = _probe_drc_report(probe, cli)
            if rep is None:
                return []
            errs = [v for v in rep.get("violations", [])
                    if v.get("severity") == "error" and v.get("type") in bad_kinds]
            if not errs:
                return active
            drop: set[int] = set()
            for v in errs:
                for itm in v.get("items", []):
                    if not itm.get("description", "").startswith("Track"):
                        continue
                    pos = itm.get("pos") or {}
                    x, y = pos.get("x"), pos.get("y")
                    if x is None:
                        continue
                    for w in active:
                        (sx, sy), (ex, ey) = w.points
                        if (min(sx, ex) - 0.15 <= x <= max(sx, ex) + 0.15
                                and min(sy, ey) - 0.15 <= y <= max(sy, ey) + 0.15
                                and f"[{w.net}]" in itm.get("description", "")):
                            drop.add(id(w))
            if not drop:
                return []                  # can't attribute → don't ship dirty
            active = [w for w in active if id(w) not in drop]
    return []


def _ic_pad_geometry(pcb_path, ic_ref: str) -> list[dict]:
    """Per-pad geometry of ``ic_ref``'s footprint from the saved board: world
    centre, world AABB half-extents, and net name, for every F.Cu SMD pad with
    a ``(net N "name")``. Every pad node is read (an L-shaped pad is two
    ``(pad "1" …)`` entries with the same number — a dict keyed by number would
    drop one).

    The box is :func:`silkrein.core.pad_copper.file_pad_box`: the pad's
    rectangle on its copper — a drill ``(offset …)`` moves it (SR-3503), a
    trapezoid is the rectangle that holds its wide side (SR-3531), and a
    ``custom`` pad is the box round its anchor and every primitive (#311). A
    comb's notches are inside that box, so such a pad also carries its
    ``copper`` (``None`` for any other) and a pin stub is laid on that (#383).
    The inner-link ladder takes the box: it only proposes places, and keeps one
    when KiCad's DRC finds it clean and joined (the box's centre it starts at is on
    copper on the VQFN-HR-10 comb, at any angle). This used to be a
    regex over the pad's text, which matched a custom pad's few-µm anchor — or,
    when its ``(primitives …)`` ran past the regex's reach, not the pad at all."""
    doc = sexpr.load(pcb_path)
    fp = next((f for f in sexpr.find_all(doc, "footprint")
               if any(len(p) >= 3 and str(p[1]) == "Reference" and str(p[2]) == ic_ref
                      for p in sexpr.find_all(f, "property"))), None)
    if fp is None:
        return []
    fp_at = parse_at(fp)
    out: list[dict] = []
    for pad in fp:
        if not (isinstance(pad, list) and sexpr.tag_of(pad) == "pad" and len(pad) > 3):
            continue
        if sexpr._sym(pad[2]) != "smd":
            continue
        layers = sexpr.first(pad, "layers")
        if layers is None or "F.Cu" not in [str(x) for x in layers[1:]]:
            continue
        net = sexpr.first(pad, "net")
        # the numbered dialect only, as the regex this replaces read it
        if net is None or len(net) < 3 or not isinstance(net[1], int) or not str(net[2]):
            continue
        box = file_pad_box(fp_at, pad)
        out.append({"num": str(pad[1]), "w": (box.cx, box.cy), "half": box.aabb_half(),
                    "net": str(net[2]),
                    "copper": pad_node_copper(fp_at, pad) if is_custom_pad(pad) else None})
    return out


def generate_pin_escape_stubs(
    bound,
    circuit,
    pcb_path: "str | Path",
    *,
    cli=None,
    layer: str = "F.Cu",
    clearance_mm: float = 0.155,
    margin_mm: float = 0.15,
    max_width_mm: float = 0.25,
    shrink_mm: float = 0.1,
    max_iter: int = 6,
) -> "list[FixedWire]":
    """``(type fix)`` escape stub for every netted F.Cu pad of the recipe IC.

    Each stub runs from the pad centre straight outward (away from the package
    centre, axis-snapped), ending ``clearance_mm + margin_mm`` past the
    furthest neighbouring pad end so the router can attach to the stub end at
    its normal clearance. Width = the pad's cross dimension (capped at
    ``max_width_mm``) — never wider than the pad, so the neighbour gap is
    unchanged and the stub is KiCad-DRC-legal at standard (6/6 mil) rules. On a
    ``custom`` pad both are read from the copper (:func:`.comb_escape.escape_root`).

    DRC-oracle-filtered like the hot-loop escapes: candidates that collide
    (e.g. with a companion pad placed hard against the pin) shrink by
    ``shrink_mm`` per pass and drop when they can no longer clear their own
    pad end. Returns the surviving wires for ``autoroute(fixed_wires=…,
    stamp_fixed=True)``; the board file is NOT mutated.
    """
    import shutil
    import tempfile

    from silkrein.core.cli import KiCadCli

    pcb_path = Path(pcb_path)
    cli = cli or KiCadCli()
    pads = _ic_pad_geometry(pcb_path, bound.ic_ref)
    if not pads:
        return []
    cx = sum(p["w"][0] for p in pads) / len(pads)
    cy = sum(p["w"][1] for p in pads) / len(pads)

    cands: list[dict] = []
    for p in pads:
        dx, dy = p["w"][0] - cx, p["w"][1] - cy
        if abs(dx) < 1e-9 and abs(dy) < 1e-9:
            continue                                    # centre pad: no escape axis
        # escape along the pad's LONG axis (elongated perimeter pads point
        # outward); near-square pads fall back to the centroid-dominant axis.
        hx_, hy_ = p["half"]
        if max(hx_, hy_) >= 1.3 * min(hx_, hy_):
            ax = 0 if hx_ >= hy_ else 1
        else:
            ax = 0 if abs(dx) >= abs(dy) else 1
        d_ax = dx if ax == 0 else dy
        sgn = 1.0 if d_ax >= 0 else -1.0
        own_end = p["w"][ax] * sgn + p["half"][ax]
        # neighbours: pads overlapping this stub's lateral corridor
        lat = 1 - ax
        t_clear = own_end
        for q in pads:
            if q is p:
                continue
            if abs(q["w"][lat] - p["w"][lat]) > p["half"][lat] + q["half"][lat] + clearance_mm + max_width_mm:
                continue
            t_clear = max(t_clear, q["w"][ax] * sgn + q["half"][ax])
        root, width = p["w"], min(max_width_mm, 2 * p["half"][lat])
        if p["copper"] is not None:
            root, width = escape_root(p["copper"], root, ax, sgn, width)
        proj = root[ax] * sgn
        full = (t_clear + clearance_mm + margin_mm) - proj
        u = (sgn if ax == 0 else 0.0, sgn if ax == 1 else 0.0)
        cands.append({"pad": p, "root": root, "u": u, "len": full, "width": width,
                      "min_len": p["half"][ax] + 0.05 + (p["w"][ax] * sgn - proj)})

    def _wires(active):
        out = []
        for c in active:
            if c["len"] <= 0:
                continue
            s = c["root"]
            e = (s[0] + c["u"][0] * c["len"], s[1] + c["u"][1] * c["len"])
            out.append((c, FixedWire(net=c["pad"]["net"], layer=layer,
                                     width_mm=c["width"], points=[s, e],
                                     wire_type="fix")))
        return out

    bad_kinds = _DRC_BLOCKING_KINDS
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_stub_") as td:
        from silkrein.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
        probe = Path(td) / "probe.kicad_pcb"
        for _ in range(max_iter):
            pairs = _wires(cands)
            shutil.copy(pcb_path, probe)
            # SR-1202: the rules travel with the probe.
            stage_design_rules(probe, rules_from=pcb_path)
            stamp_fixed_wiring_file(probe, [w for _c, w in pairs], [])
            rep = _probe_drc_report(probe, cli)
            if rep is None:
                return []
            errs = [v for v in rep.get("violations", [])
                    if v.get("severity") == "error" and v.get("type") in bad_kinds]
            if not errs:
                return [w for _c, w in pairs]
            hit: set[int] = set()
            for v in errs:
                for itm in v.get("items", []):
                    desc = itm.get("description", "")
                    if not desc.startswith("Track"):
                        continue                  # the track item names the stub
                    pos = itm.get("pos") or {}
                    x, y = pos.get("x"), pos.get("y")
                    if x is None:
                        continue
                    for c, w in pairs:
                        if f"[{w.net}]" not in desc:
                            continue
                        (sx_, sy_), (ex_, ey_) = w.points
                        if (min(sx_, ex_) - 0.15 <= x <= max(sx_, ex_) + 0.15
                                and min(sy_, ey_) - 0.15 <= y <= max(sy_, ey_) + 0.15):
                            hit.add(id(c))
            if not hit:
                hit = {id(c) for c, _w in pairs}
            for c in cands:
                if id(c) in hit:
                    c["len"] -= shrink_mm
                    if c["len"] < c["min_len"]:
                        c["len"] = 0.0
    return []
