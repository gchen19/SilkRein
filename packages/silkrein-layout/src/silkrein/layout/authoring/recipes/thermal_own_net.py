"""SR-3608 — an own-net via field plus a same-net landing pour on a DC-rail pad.

A SOT-223 / DPAK tab on VOUT is the regulator's main heat path. SR-3523 refused
the ground via field there (a ground via through VOUT is a short) and said
why. When :func:`.thermal_pad_net.classify_exposed_pad_net` reads the pad's
net as a DC rail, this lays the field on the pad's OWN net instead, and a pour
on the same net on the far outer layer for the vias to land in — without that
copper the vias reach nothing on a 2-layer board.

The landing pour is the smallest stamp that does the job: the exposed pad's
extent plus :data:`LANDING_MARGIN_MM`, in the pour-spec format
:func:`.hot_loop_inner_link.local_power_pour_specs` emits (same priority base,
``island_removal_mode`` 0, the same overlap de-duplication against the zones
already on the board), stamped by ``stamp_zone_pours_file``. It does NOT take
``local_power_pour_specs``' outline: that is the bbox of every pad on the net,
which before routing spans whatever the rail reaches (a connector, a load) and
would put a rail-sized plane on the far layer of an unrouted board.

Nothing is laid on faith. The pour is stamped and refilled on a probe copy and
only vias whose centre sits inside the pour's FILLED copper are kept; fewer
than the ``thermal`` consideration's via floor ⇒ the whole field is refused
(no vias, no pour) with the reason, so a build never carries dangling vias or
a token pour.
"""
from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from silkrein.analysis.analysis.thermal_geometry import exposed_pad_extent
from silkrein.core import sexpr
from silkrein.core.drc import stage_design_rules
from silkrein.core.drc_report import NO_REPORT

from .hot_loop_drc import _drc_filter_return_vias
from .hot_loop_inner_link import _dedistinct_overlap_priorities, _existing_zone_boxes

#: How far the landing pour reaches past the exposed pad's edge: a via's
#: radius (0.3 mm at the board-minimum 0.6 mm via) so an edge via's annulus is
#: inside it, plus 0.5 mm — the margin ``local_power_pour_specs`` gives its
#: islands.
LANDING_MARGIN_MM = 0.8
#: Priority base of the landing pour — the one ``local_power_pour_specs``
#: uses, so it carves its island out of a ground flood on the same layer.
LANDING_PRIORITY = 5


def _exposed_layers(pads, ic_ref: str, pad: str) -> set[str]:
    return {ly for p in pads.get((ic_ref, str(pad)), ()) for ly in p.layers}


def _copper_layers(doc) -> set[str]:
    lay = sexpr.first(doc, "layers")
    out: set[str] = set()
    for entry in (lay or [])[1:]:
        if isinstance(entry, list) and len(entry) >= 2:
            name = str(entry[1]).strip('"')
            if name.endswith(".Cu"):
                out.add(name)
    return out


def far_side_layer(doc, pads, ic_ref: str, pad: str) -> tuple[str | None, str]:
    """``(layer, why)`` — the outer copper layer opposite the exposed pad.

    ``None`` (with the reason) when the pad is not on exactly one outer layer
    or the board has no copper on the other side."""
    on = _exposed_layers(pads, ic_ref, pad)
    if on == {"F.Cu"}:
        far = "B.Cu"
    elif on == {"B.Cu"}:
        far = "F.Cu"
    else:
        return None, (f"the exposed pad is on {sorted(on) or 'no copper layer'}, "
                      f"not one outer layer, so it has no single far side")
    if far not in _copper_layers(doc):
        return None, f"the board has no {far} copper for a landing pour"
    return far, ""


def landing_pour_spec(pcb_path, net: str, extent, layer: str) -> dict:
    """The landing pour over ``extent`` (the exposed pad) on ``layer``."""
    x0, y0, x1, y1 = extent
    m = LANDING_MARGIN_MM
    outline = [(x0 - m, y0 - m), (x1 + m, y0 - m), (x1 + m, y1 + m), (x0 - m, y1 + m)]
    spec = {"net": net, "layer": layer, "outline": outline,
            "priority": LANDING_PRIORITY, "island_removal_mode": 0,
            "min_thickness_mm": 0.25}
    _dedistinct_overlap_priorities([spec], base=LANDING_PRIORITY,
                                   existing=_existing_zone_boxes(pcb_path))
    return spec


def _zone_net(zone) -> str | None:
    nn = sexpr.value_of(zone, "net_name")
    if nn:
        return str(nn)
    n = sexpr.first(zone, "net")
    if n and len(n) > 1 and not str(n[1]).lstrip("-").isdigit():
        return str(n[1])
    return None


def _inside(pt, poly) -> bool:
    x, y = pt
    hit = False
    j = len(poly) - 1
    for i in range(len(poly)):
        xi, yi = poly[i]
        xj, yj = poly[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            hit = not hit
        j = i
    return hit


def filled_polygons(doc, net: str, layer: str) -> list:
    """Every FILLED polygon of a zone on ``net`` on ``layer`` (a refilled board)."""
    out = []
    for zone in sexpr.find_all(doc, "zone"):
        if _zone_net(zone) != net:
            continue
        for fp in sexpr.find_all(zone, "filled_polygon"):
            ly = sexpr.first(fp, "layer")
            if not ly or str(ly[1]).strip('"') != layer:
                continue
            pts = sexpr.first(fp, "pts")
            poly = [(float(xy[1]), float(xy[2])) for xy in (pts or [])[1:]
                    if sexpr.tag_of(xy) == "xy" and len(xy) >= 3]
            if len(poly) >= 3:
                out.append(poly)
    return out


def polygon_area(poly) -> float:
    return abs(sum(poly[i - 1][0] * poly[i][1] - poly[i][0] * poly[i - 1][1]
                   for i in range(len(poly)))) / 2.0


def _landed(pcb_path, vias, spec, cli, *, via_size_mm, via_drill_mm):
    """Stamp ``vias`` + the pour on a probe copy, refill, and return
    ``(vias inside the pour's fill, filled area mm²)``."""
    from silkrein.route.autorouter.fixed_wiring import (
        stamp_fixed_wiring_file,
        stamp_zone_pours_file,
    )
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_landing_") as td:
        probe = Path(td) / "probe.kicad_pcb"
        shutil.copy(pcb_path, probe)
        stage_design_rules(probe, rules_from=pcb_path)
        stamp_fixed_wiring_file(probe, [], vias,
                                via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)
        stamp_zone_pours_file(probe, [spec])
        cli.refill_zones(probe, rules_from=pcb_path)
        polys = filled_polygons(sexpr.load(probe), spec["net"], spec["layer"])
    kept = [v for v in vias if any(_inside(v.at_mm, p) for p in polys)]
    return kept, round(sum(polygon_area(p) for p in polys), 3)


def own_net_via_field(rec: dict, circuit, pcb_path, pads, window, *, cli, floor: int,
                      grid, via_size_mm: float, via_drill_mm: float):
    """Lay the own-net field + landing pour for the DC-rail pad ``rec``.

    ``rec`` is the classified off-ground record (``ic``, ``pad``, ``net``…);
    ``grid(window, net)`` makes the candidate vias. Returns ``(vias, landing
    spec, record)`` on success, or ``([], None, record)`` with ``record
    ["reason"]`` saying why nothing was laid."""
    ic, pad, net = rec["ic"], rec["pad"], rec["net"]
    out = {**rec, "own_net": True}

    def _refuse(why: str):
        out.update(own_net=False, reason=f"{rec['reason']} — {why}")
        return [], None, out
    doc = sexpr.load(pcb_path)
    layer, why = far_side_layer(doc, pads, ic, pad)
    if layer is None:
        return _refuse(why)
    extent = exposed_pad_extent(pads, ic)
    # copper_only: a DPAK's F.Paste windowpane over the tab is not copper and
    # cannot short a via; read as a pad on no net it took all 64 tlv1117 vias.
    declined: list[dict] = []
    vias = _drc_filter_return_vias(pcb_path, grid(window, net), cli,
                                   via_size_mm=via_size_mm, via_drill_mm=via_drill_mm,
                                   copper_only=True, declined=declined)
    if any(NO_REPORT in (d.get("drc_types") or ()) for d in declined):
        return _refuse("KiCad gave no DRC report on the vias, so none is placed; build again")
    if len(vias) < floor:
        return _refuse(f"only {len(vias)} {net} via(s) clear the pad guard and DRC, "
                       f"under the floor of {floor}")
    spec = landing_pour_spec(pcb_path, net, extent, layer)
    kept, area = _landed(pcb_path, vias, spec, cli,
                         via_size_mm=via_size_mm, via_drill_mm=via_drill_mm)
    if len(kept) < floor:
        return _refuse(f"a {net} landing pour on {layer} reaches {len(kept)} of "
                       f"{len(vias)} vias (filled {area} mm²), under the floor of "
                       f"{floor}: no room for the landing copper")
    out.update(vias=len(kept), landing_layer=layer, landing_filled_mm2=area,
               landing_outline=[list(p) for p in spec["outline"]],
               reason=(f"{ic}'s exposed pad {pad} is on {net}, a DC rail: "
                       f"{len(kept)} {net} vias land in a {net} pour on {layer}"))
    return kept, spec, out




def zone_copper_by_net(doc) -> dict:
    """``{board net: [(layer, [polygon, …]), …]}`` for every copper zone.

    The polygons are the zone's FILLED copper on that layer when the board
    carries a fill, else its outline (an unrefilled build board, where the
    outline is the copper KiCad will fill) — what the ``thermal`` grader reads
    to ask whether an own-net via lands in copper on another layer."""
    out: dict = {}
    for zone in sexpr.find_all(doc, "zone"):
        net = _zone_net(zone)
        if not net:
            continue
        layers = [str(x).strip('"') for x in (sexpr.first(zone, "layers") or [])[1:]]
        ly = sexpr.first(zone, "layer")
        if ly and len(ly) > 1:
            layers.append(str(ly[1]).strip('"'))
        pts = sexpr.first(sexpr.first(zone, "polygon") or [], "pts")
        outline = [(float(xy[1]), float(xy[2])) for xy in (pts or [])[1:]
                   if sexpr.tag_of(xy) == "xy" and len(xy) >= 3]
        for layer in (lyr for lyr in layers if lyr.endswith(".Cu")):
            filled = filled_polygons([zone], net, layer)
            polys = filled or ([outline] if len(outline) >= 3 else [])
            if polys:
                out.setdefault(net, []).append((layer, polys))
    return out


def landed(xy, copper, pad_layers) -> str | None:
    """The layer of the first same-net copper in ``copper`` (one net's
    :func:`zone_copper_by_net` entry) that holds point ``xy`` on a layer the
    pad is not on — or ``None``."""
    for layer, polys in copper or ():
        if layer in pad_layers or "*.Cu" in pad_layers:
            continue
        if any(_inside(xy, p) for p in polys):
            return layer
    return None


__all__ = ["LANDING_MARGIN_MM", "far_side_layer", "filled_polygons", "landed",
           "landing_pour_spec", "own_net_via_field", "polygon_area",
           "zone_copper_by_net"]
