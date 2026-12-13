"""Phase 17 A: island spines and per-pin escape stubs for fine-pitch attach.

Split out of :mod:`hot_loop` (SR-1685); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path

from silkroute.core.drc import stage_design_rules
from silkroute.core.pad_rect import PadRect, file_pad_rect, trapezoid_bound
from silkroute.route.autorouter.dsn_si import FixedWire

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

    from silkroute.analysis.analysis.pdn import _parse_pads as _pp
    from silkroute.core import sexpr as _sexpr
    from silkroute.core.cli import KiCadCli
    from silkroute.route.autorouter.fixed_wiring import stamp_fixed_wiring_file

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
    centre, world AABB half-extents, and net name, for every F.Cu SMD pad.
    Parses the footprint block directly (an L-shaped pad is two ``(pad "1" …)``
    entries with the same number — a dict keyed by number would drop one)."""
    import re

    txt = Path(pcb_path).read_text()
    block = None
    for m in re.finditer(r'\(footprint\s+"', txt):
        nxt = txt.find('(footprint "', m.start() + 10)
        b = txt[m.start(): nxt if nxt != -1 else len(txt)]
        if f'(property "Reference" "{ic_ref}"' in b:
            block = b
            break
    if block is None:
        return []
    fm = re.search(r"\(at ([-\d.]+) ([-\d.]+)((?: [-\d.]+)?)\)", block)
    fx, fy = float(fm.group(1)), float(fm.group(2))
    frot = float(fm.group(3) or 0.0)
    fr = math.radians(frot)
    out: list[dict] = []
    for pm in re.finditer(
            r'\(pad "([^"]*)" smd (\w+)\s*\(at ([-\d.]+) ([-\d.]+)((?: [-\d.]+)?)\)'
            r"\s*\(size ([-\d.]+) ([-\d.]+)\)[\s\S]{0,400}?"
            # SR-2085: the footprint's last pad is followed by its ``*.CrtYd``
            # rectangle now, not by ``(model`` — a graphic ends a pad's tail too.
            r'\(layers([^)]*)\)([\s\S]{0,200}?)(?=\(pad |\(model |\(fp_|\Z)', block):
        num, px, py = pm.group(1), float(pm.group(3)), float(pm.group(4))
        prot = float(pm.group(5) or 0.0)
        sx, sy = float(pm.group(6)), float(pm.group(7))
        if '"F.Cu"' not in pm.group(8):
            continue
        nm = re.search(r'\(net \d+ "([^"]*)"\)', pm.group(9))
        net = nm.group(1) if nm else ""
        if not net:
            continue
        # pcbnew world transform: R(-frot) in KiCad's y-down frame.
        wx = fx + px * math.cos(fr) + py * math.sin(fr)
        wy = fy - px * math.sin(fr) + py * math.cos(fr)
        # world AABB half-extents: the file's pad angle is absolute, the
        # footprint's rotation is already in it (SR-3442)
        # SR-3503: an SMD pad's ``(drill (offset dx dy))`` moves its copper off
        # the pad's position, in the pad's frame — the box, and the point a
        # stub starts from, are the copper's
        om = re.search(r"\(drill[^()]*\(offset ([-\d.]+) ([-\d.]+)\)", pm.group(0))
        if om:
            rect = file_pad_rect((wx, wy, 0.0), (0.0, 0.0, prot), (sx, sy),
                                 (float(om.group(1)), float(om.group(2))))
            wx, wy = rect.cx, rect.cy
        # SR-3531: a trapezoid's box is the rectangle that holds its wide side
        dm = (re.search(r"\(rect_delta ([-\d.]+) ([-\d.]+)\)", pm.group(0))
              if pm.group(2) == "trapezoid" else None)
        if dm:
            sx, sy = trapezoid_bound((sx, sy), (float(dm.group(1)), float(dm.group(2))))
        hx, hy = PadRect(wx, wy, sx, sy, prot).aabb_half()
        out.append({"num": num, "w": (wx, wy), "half": (hx, hy), "net": net})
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
    unchanged and the stub is KiCad-DRC-legal at standard (6/6 mil) rules.

    DRC-oracle-filtered like the hot-loop escapes: candidates that collide
    (e.g. with a companion pad placed hard against the pin) shrink by
    ``shrink_mm`` per pass and drop when they can no longer clear their own
    pad end. Returns the surviving wires for ``autoroute(fixed_wires=…,
    stamp_fixed=True)``; the board file is NOT mutated.
    """
    import shutil
    import tempfile

    from silkroute.core.cli import KiCadCli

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
        proj = p["w"][ax] * sgn
        own_end = proj + p["half"][ax]
        # neighbours: pads overlapping this stub's lateral corridor
        lat = 1 - ax
        t_clear = own_end
        for q in pads:
            if q is p:
                continue
            if abs(q["w"][lat] - p["w"][lat]) > p["half"][lat] + q["half"][lat] + clearance_mm + max_width_mm:
                continue
            t_clear = max(t_clear, q["w"][ax] * sgn + q["half"][ax])
        full = (t_clear + clearance_mm + margin_mm) - proj
        width = min(max_width_mm, 2 * p["half"][lat])
        u = (sgn if ax == 0 else 0.0, sgn if ax == 1 else 0.0)
        cands.append({"pad": p, "u": u, "len": full,
                      "min_len": p["half"][ax] + 0.05, "width": width})

    def _wires(active):
        out = []
        for c in active:
            if c["len"] <= 0:
                continue
            s = c["pad"]["w"]
            e = (s[0] + c["u"][0] * c["len"], s[1] + c["u"][1] * c["len"])
            out.append((c, FixedWire(net=c["pad"]["net"], layer=layer,
                                     width_mm=c["width"], points=[s, e],
                                     wire_type="fix")))
        return out

    bad_kinds = _DRC_BLOCKING_KINDS
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_stub_") as td:
        from silkroute.route.autorouter.fixed_wiring import stamp_fixed_wiring_file
        probe = Path(td) / "probe.kicad_pcb"
        for _ in range(max_iter):
            pairs = _wires(cands)
            shutil.copy(pcb_path, probe)
            # SR-1202: the rules travel with the probe.
            stage_design_rules(probe, rules_from=pcb_path)
            stamp_fixed_wiring_file(probe, [w for _c, w in pairs], [])
            rep = _probe_drc_report(probe, cli)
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
