"""Issue SR-2223 — the static stage of the chip-antenna check, the reduction of
a user's board to the surrogate rig, and a test-board emitter.

The static stage is what always runs: the catalog's copper-free rectangle
against the keepout the board draws, the mounting location against the
vendor's, the ground-plane extent against the EVB's, the feed line's
impedance by the stackup, and the matching slots the vendor says to leave.
It REFUSES — ``passed=False`` with reasons — on a clearance smaller than the
catalog's, an interior placement of a corner-mount part, no feed, or no
matching slot where the vendor requires one. It reuses the SR-583 C1/C3 rules
(:func:`~..analysis.antenna_rules.antenna_keepout_report`) for "a keepout
exists on every layer" and "nothing foreign sits inside it" rather than
re-deriving them; C2 and D1 skip on a chip (no ``Dwgs.User`` outline, no
reference substrate) and that is reported, not hidden.

:func:`evaluate_chip_antenna` composes the stage with
:mod:`.chip_antenna`'s solve: ``stage="solve"`` runs the calibrated surrogate
on the board's plane geometry and reports ``f_res`` / ``bw_10db`` / ``eta_rad``
as deltas against the same surrogate on the EVB. Comparative, by
construction (see :data:`FRAMING`).
"""
from __future__ import annotations

import math
import re
import time
import uuid as _uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.antenna_rules import antenna_keepout_report
from silkrein.analysis.analysis.antenna_substrate import board_substrate
from silkrein.analysis.analysis.impedance import (
    geometry_out_of_range,
    layer_geometry,
    microstrip_z0,
    parse_stackup,
    solve_width_for_z0,
)
from silkrein.analysis.analysis.pdn import _parse_pcb, _point_in_poly
from silkrein.core import sexpr
from silkrein.core.analysis.board_stackup import (
    STACKUP_SOURCE_BOARD,
    resolve_board_stackup,
)
from silkrein.core.analysis.mask_openings import (
    TOL_MM,
    mask_coverage,
    track_open_lengths,
)
from silkrein.core.analysis.pdn_parse import pad_rect_of
from silkrein.core.analysis.tline import (
    BASIS_BARE,
    BASIS_MASKED,
    geometry_mask,
    impedance_basis,
    mask_out_of_range,
    masked_z0_for,
    solve_width_for_geometry,
)
from silkrein.core.authoring.mask_default import board_bare_warnings
from silkrein.parts.footprints.antenna_catalog import ChipAntenna

from .antenna_gate import (
    _conductor_caveat,
    _declared_tan_delta,
    _loss_caveat,
    pcb_sha256,
)
from .chip_antenna import (
    COPPER_MM,
    LAND_LEN_MM,
    PAD_LEN_MM,
    _rect,
    _rect_area,
    _rects_subtract,
    evb_geometry,
    load_calibration,
    resolve_entry,
    simulate_chip_antenna,
)
from .rig_mask import left_out_of_chip_rig

__all__ = [
    "CHIP_RULES",
    "FRAMING",
    "board_geometry_from_pcb",
    "chip_antenna_keepout_rect",
    "chip_board_facts",
    "chip_land_mismatch",
    "chip_static_rules",
    "emit_chip_antenna_board",
    "evaluate_chip_antenna",
]

#: The sentence every solve result carries, and the MCP docstring repeats
#: inside its first 2048 characters (SR-2196).
FRAMING = (
    "COMPARATIVE, not absolute: the same calibrated surrogate on this board's "
    "plane geometry vs on the vendor EVB, same rig, same mesh, same loss "
    "model. The surrogate has no ceramic internals; its element is un-tuned and "
    "the vendor's EVB matching network is applied as IDEAL lumped elements at "
    "the port (`matching`), so its absolute |S11| is still not the shipped "
    "match on the client's board (the vendor says those values differ); the deltas "
    "are what the plane geometry does. Not a chamber, not a VNA.")

CHIP_RULES = (
    "chip_clearance_vs_catalog",
    "chip_mounting_location",
    "chip_ground_plane_vs_evb",
    "chip_feed_impedance",
    "chip_matching_slots",
)
#: Below this the drawn clearance is "smaller" (a rounding guard, not a tolerance).
_CLEARANCE_EPS_MM = 0.01
#: An area this full of its rectangle counts as the rectangle (rounded corners).
_SOLID_SHARE = 0.97
#: A chip whose land sits within this of a board edge is "on" that edge.
_EDGE_NEAR_MM = 2.5
#: A clearance ending within this of the outline reaches the board edge.
_EDGE_TOUCH_MM = 0.5
#: An ``edge_middle`` part is "in the middle" while its centre is within this
#: fraction of the edge length from the edge's midpoint (the middle third).
_EDGE_MIDDLE_FRAC = 1.0 / 6.0
#: Matching parts further from the FEED pad than this fraction of the guided
#: wavelength are no longer lumped at the antenna. Rule of thumb, not a vendor's.
_MATCH_LAMBDA_FRAC = 0.1
_MATCH_EPS_EFF = 3.3            # outer-layer microstrip on FR4
#: Feed impedance: inside ±10 % is pass, ±25 % warn, beyond fail.
_Z0_WARN_PCT = 10.0
_Z0_FAIL_PCT = 25.0
#: A board with fewer reference-net vias than this is modelled without the
#: stitching walls the EVB has (and the result says so).
_STITCH_VIA_MIN = 4
_NS = _uuid.UUID("3b2e1b9a-2223-4c0e-9d7c-7d1c0ffee123")


# ---------------------------------------------------------------------------
# reading the board
# ---------------------------------------------------------------------------

def _num(v: Any) -> float:
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def _edge_cuts_bbox(doc) -> list | None:
    xs: list[float] = []
    ys: list[float] = []
    for tag in ("gr_line", "gr_rect", "gr_arc", "gr_poly", "gr_circle"):
        for node in sexpr.find_all(doc, tag):
            if str(sexpr.value_of(node, "layer", "")) != "Edge.Cuts":
                continue
            pts: list[tuple[float, float]] = []
            for key in ("start", "end", "mid", "center"):
                sub = sexpr.first(node, key)
                if sub and len(sub) >= 3:
                    pts.append((_num(sub[1]), _num(sub[2])))
            poly = sexpr.first(node, "pts")
            if poly:
                pts.extend((_num(xy[1]), _num(xy[2]))
                           for xy in sexpr.find_all(poly, "xy") if len(xy) >= 3)
            if tag == "gr_circle" and len(pts) >= 2:
                (cx, cy), (ex, ey) = pts[0], pts[1]
                r = math.hypot(ex - cx, ey - cy)
                pts = [(cx - r, cy - r), (cx + r, cy + r)]
            xs.extend(p[0] for p in pts)
            ys.extend(p[1] for p in pts)
    return _rect(min(xs), min(ys), max(xs), max(ys)) if xs else None


def _footprint_node(doc, ref: str):
    for fp in sexpr.find_all(doc, "footprint"):
        for prop in sexpr.find_all(fp, "property"):
            if len(prop) >= 3 and str(prop[1]) == "Reference" and str(prop[2]) == ref:
                return fp
    return None


def _property(fp, key: str) -> str | None:
    for prop in sexpr.find_all(fp, "property"):
        if len(prop) >= 3 and str(prop[1]) == key:
            return str(prop[2])
    return None


def _bbox_of_points(pts) -> list | None:
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return _rect(min(xs), min(ys), max(xs), max(ys)) if xs else None


def _union(a, b):
    if a is None:
        return b
    if b is None:
        return a
    return _rect(min(a[0], b[0]), min(a[1], b[1]), max(a[2], b[2]), max(a[3], b[3]))


def _intersect(a, b):
    r = _rect(max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    if a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1]:
        return None
    return r


def _feed_terminal(entry: ChipAntenna) -> str:
    terms = (entry.feed or {}).get("terminals") or {}
    for num, fn in terms.items():
        if "feed" in str(fn).lower():
            return re.split(r"[^A-Za-z0-9]+", str(num).strip())[0]   # "1 / 7" -> "1"
    return "1"


def _evb_board_mm(entry: ChipAntenna) -> tuple[float, float] | None:
    """The EVB's ``(long, short)`` sides. The catalog writes ``board_mm`` as
    ``{length, width}`` on some entries and as a ``[length, width]`` pair on others."""
    bm = (entry.evb or {}).get("board_mm")
    if isinstance(bm, dict):
        bm = [bm.get("length"), bm.get("width")]
    if not bm or len(bm) != 2 or not all(bm):
        return None
    return max(float(v) for v in bm), min(float(v) for v in bm)


def _two_pad_footprints(pcb: dict, exclude_ref: str) -> dict:
    by_ref: dict[str, dict] = {}
    for (ref, num), pad in pcb["pads"].items():
        if ref == exclude_ref:
            continue
        by_ref.setdefault(ref, {})[num] = pad
    return {ref: pads for ref, pads in by_ref.items() if len(pads) == 2}


def _feed_chain(pcb: dict, feed_net: str | None, antenna_ref: str,
                reference_nets: tuple, hops: int = 3) -> dict:
    """Nets reachable from the feed pad through two-terminal parts, and the
    parts themselves classed series / shunt — the matching slots."""
    names = pcb["net_names"]
    chain = {feed_net} if feed_net else set()
    series: list[dict] = []
    shunt: list[dict] = []
    seen: set = set()
    two = _two_pad_footprints(pcb, antenna_ref)
    for _ in range(hops):
        grew = False
        for ref, pads in two.items():
            if ref in seen:
                continue
            nets = [names.get(p.net_id) for p in pads.values()]
            on = [n for n in nets if n in chain]
            if not on:
                continue
            other = [n for n in nets if n not in chain]
            seen.add(ref)
            at = [round(sum(p.world_at[0] for p in pads.values()) / 2.0, 3),
                  round(sum(p.world_at[1] for p in pads.values()) / 2.0, 3)]
            if other and other[0] in reference_nets:
                shunt.append({"ref": ref, "nets": nets, "at": at})
            elif other and other[0] is not None:
                series.append({"ref": ref, "nets": nets, "at": at})
                chain.add(other[0])
                grew = True
            else:
                series.append({"ref": ref, "nets": nets, "at": at})
        if not grew:
            break
    return {"nets": sorted(n for n in chain if n), "series": series, "shunt": shunt}


def _chip_from_pads(pads: dict, feed_num: str, antenna_ref: str, fp_found: bool,
                    warnings: list) -> tuple:
    """``({centre, axis, feed_dir} or None, pads bbox)`` from the FEED/NC pad
    pair — the chip's axis is the pad vector, and it must be on-axis."""
    feed_pad = pads.get(feed_num)
    nc_pads = [p for n, p in pads.items() if n != feed_num]
    pads_bbox = None
    for p in pads.values():
        # the pad as it lies on the board, not (size w h) at 0° (SR-3460)
        pads_bbox = _union(pads_bbox, _rect(*pad_rect_of(p).aabb()))
    if not (feed_pad and nc_pads):
        if fp_found:
            warnings.append(f"footprint {antenna_ref!r} has {len(pads)} pad(s); the "
                            f"catalog terminal map needs FEED ({feed_num}) and NC")
        return None, pads_bbox
    if len(nc_pads) > 1:
        return _multi_pad_chip(feed_pad, nc_pads, pads_bbox, antenna_ref, warnings), pads_bbox
    nc = nc_pads[0]
    dx = feed_pad.world_at[0] - nc.world_at[0]
    dy = feed_pad.world_at[1] - nc.world_at[1]
    centre = [round((feed_pad.world_at[0] + nc.world_at[0]) / 2.0, 6),
              round((feed_pad.world_at[1] + nc.world_at[1]) / 2.0, 6)]
    if abs(dx) > 0.05 and abs(dy) > 0.05:
        warnings.append(f"footprint {antenna_ref!r} is not axis-aligned "
                        f"(pad vector {dx:.2f}, {dy:.2f}) — the rig needs 0/90°")
        return None, pads_bbox
    if abs(dx) >= abs(dy):
        return {"centre": centre, "axis": "x", "feed_dir": 1 if dx > 0 else -1}, pads_bbox
    return {"centre": centre, "axis": "y", "feed_dir": 1 if dy > 0 else -1}, pads_bbox


def _multi_pad_chip(feed_pad, others: list, pads_bbox, antenna_ref: str,
                    warnings: list) -> dict | None:
    """The chip pose of a part with more than two pads: the body runs along the
    longer side of the pad centres' box. The first non-feed pad may sit beside
    the FEED pad, so the FEED-to-pad vector says nothing about the body."""
    if min(feed_pad.rot_deg % 90.0, 90.0 - feed_pad.rot_deg % 90.0) > 0.5:
        warnings.append(f"footprint {antenna_ref!r} is not axis-aligned "
                        f"(pads at {feed_pad.rot_deg:g} deg) — the rig needs 0/90°")
        return None
    xs = [p.world_at[0] for p in (feed_pad, *others)]
    ys = [p.world_at[1] for p in (feed_pad, *others)]
    centre = [round((pads_bbox[0] + pads_bbox[2]) / 2.0, 6),
              round((pads_bbox[1] + pads_bbox[3]) / 2.0, 6)]
    i = 0 if max(xs) - min(xs) >= max(ys) - min(ys) else 1
    return {"centre": centre, "axis": "xy"[i],
            "feed_dir": 1 if feed_pad.world_at[i] >= centre[i] else -1}


def chip_land_mismatch(pads_bbox, entry: Any, antenna_ref: str) -> str | None:
    """Do the footprint's pads fit another part's body? The wrong MPN sizes the
    wrong clearance, and every rule then passes against it. A land runs from
    just inside the body's ends to about a millimetre past them."""
    if not pads_bbox:
        return None
    body = resolve_entry(entry).package_mm.length
    land = max(pads_bbox[2] - pads_bbox[0], pads_bbox[3] - pads_bbox[1])
    if 0.7 * body <= land <= 1.6 * body + 1.0:
        return None
    return (f"land mismatch: the pads of {antenna_ref} span {land:.2f} mm and the body of "
            f"{resolve_entry(entry).mpn} is {body:g} mm long: check that the MPN is the part "
            f"on the board")


def _copper_area(pcb_path: Path, bbox) -> tuple:
    """``(edge clearance, the board outline inset by it)`` — where KiCad's
    filler can put pour copper (issue #85, SR-3396's class in the analysis).

    A pour whose outline runs to Edge.Cuts is filled ``min_copper_edge_clearance``
    short of it (the sibling ``.kicad_pro``'s value, else KiCad's 0.5 mm), so
    the reduced plane is clipped here, not at the outline: a plane clipped at
    the outline is 0.5 mm per side wider than the copper the fab makes.
    ``(clearance, None)`` when the board has no outline."""
    from .ifa_geometry import board_edge_clearance_mm
    c = board_edge_clearance_mm(pcb_path)
    if bbox is None:
        return c, None
    inner = _rect(bbox[0] + c, bbox[1] + c, bbox[2] - c, bbox[3] - c)
    return c, (inner if inner[2] > inner[0] and inner[3] > inner[1] else None)


def chip_board_facts(pcb_path: Path | str, antenna_ref: str, entry: Any, *,
                     reference_nets: tuple = ("GND",)) -> dict:
    """Everything the static rules and the board reduction read off the file,
    in one pass. Unknowns are ``None`` with a warning — never a guess."""
    e = resolve_entry(entry)
    pcb_path = Path(pcb_path)
    doc = sexpr.load(pcb_path)
    pcb = _parse_pcb(pcb_path)
    warnings: list[str] = []
    bbox = _edge_cuts_bbox(doc)
    if bbox is None:
        warnings.append("no Edge.Cuts outline — the board extent is unknown")
    fp = _footprint_node(doc, antenna_ref)
    if fp is None:
        warnings.append(f"no footprint {antenna_ref!r} on this board")
    pads = {num: pad for (ref, num), pad in pcb["pads"].items() if ref == antenna_ref}
    feed_num = _feed_terminal(e)
    feed_pad = pads.get(feed_num)
    feed_net = pcb["net_names"].get(feed_pad.net_id) if feed_pad and feed_pad.net_id else None
    chip, pads_bbox = _chip_from_pads(pads, feed_num, antenna_ref, fp is not None, warnings)
    centre = chip["centre"] if chip else None
    keepouts = [k for k in pcb.get("keepouts", []) if k.blocks_copperpour]
    covering = [k for k in keepouts
                if centre and _point_in_poly(centre[0], centre[1], k.outline)]
    clearance = None
    clearance_layers: set = set()
    for k in covering:
        clearance = _union(clearance, _bbox_of_points(k.outline))
        clearance_layers.update(ly for ly in k.layers if ly in pcb["copper_layers"])
    gnd_zones = [z for z in pcb.get("zones", [])
                 if pcb["net_names"].get(z.net_id) in reference_nets]
    edge_c, copper_area = _copper_area(pcb_path, bbox)
    gnd_by_layer: dict[str, list] = {}
    for z in gnd_zones:
        zb = _bbox_of_points(z.outline)
        if zb is None:
            continue
        if copper_area is not None:
            zb = _intersect(zb, copper_area)
            if zb is None:          # all of it inside the edge band: no fill
                continue
        for ly in z.layers:
            if ly in pcb["copper_layers"]:
                gnd_by_layer.setdefault(ly, []).append(zb)
    gnd_vias = sum(1 for v in pcb["vias"]
                   if pcb["net_names"].get(v.net_id) in reference_nets)
    if (note := chip_land_mismatch(pads_bbox, e, antenna_ref)):
        warnings.append(note)
    chain = _feed_chain(pcb, feed_net, antenna_ref, reference_nets)
    stack = parse_stackup(pcb_path)
    return {
        "pcb": str(pcb_path), "antenna_ref": antenna_ref, "entry_id": e.id,
        "board_bbox": bbox,
        "footprint": {"lib_id": (str(fp[1]) if fp is not None and len(fp) > 1 else None),
                      "value": _property(fp, "Value") if fp is not None else None},
        "pads": {n: {"at": list(p.world_at), "size_mm": list(p.size_mm),
                     "net": pcb["net_names"].get(p.net_id), "layers": list(p.layers)}
                 for n, p in pads.items()},
        "pads_bbox": pads_bbox,
        "feed_terminal": feed_num, "feed_net": feed_net,
        "chip": chip,
        "clearance": clearance, "clearance_layers": sorted(clearance_layers),
        "clearance_areas": [{"outline": [list(q) for q in k.outline], "layers": list(k.layers)}
                            for k in covering],
        "keepouts_covering": len(covering),
        "copper_layers": list(pcb["copper_layers"]),
        "ground_by_layer": gnd_by_layer,
        "edge_clearance_mm": edge_c,
        "ground_vias": gnd_vias,
        "chain": chain,
        "tracks": [t for t in pcb["tracks"]
                   if pcb["net_names"].get(t.net_id) in set(chain["nets"])],
        "track_count": len(pcb["tracks"]),
        "stackup": stack,
        "substrate": board_substrate(pcb_path),
        "loss_tangent": _declared_tan_delta(pcb_path),
        "reference_nets": list(reference_nets),
        "warnings": warnings,
    }


# ---------------------------------------------------------------------------
# the rules
# ---------------------------------------------------------------------------

def _thin_layers(facts: dict, e: ChipAntenna, chip: dict) -> dict:
    """``{layer: "NN %"}`` where the areas drawn on one layer do not hold the
    catalog rectangle. The bounding box over every area and layer hides an
    L-shaped area, and one layer's small area behind another's large one."""
    gc, areas = e.ground_clearance, facts.get("clearance_areas") or []
    along = 0 if chip["axis"] == "x" else 1
    out = {}
    for ly in facts.get("clearance_layers") or []:
        polys = [a["outline"] for a in areas if ly in a["layers"]]
        if not polys:
            continue
        box = _bbox_of_points([q for poly in polys for q in poly])
        big = (box[along + 2] - box[along] >= gc.length_mm - _CLEARANCE_EPS_MM
               and box[3 - along] - box[1 - along] >= gc.width_mm - _CLEARANCE_EPS_MM)
        if big and _clear_share(polys, box) >= _SOLID_SHARE:
            continue
        try:
            want = chip_antenna_keepout_rect(e, chip["centre"], 90.0 * along,
                                             facts.get("board_bbox"))
        except ValueError:
            want = box
        share = _clear_share(polys, want)
        if share < _SOLID_SHARE:
            out[ly] = f"{100 * share:.0f} %"
    return out


def _clear_share(polys: list, box, n: int = 40) -> float:
    """The part of ``box`` inside any of ``polys``, on an ``n`` x ``n`` grid."""
    pts = [(box[0] + (i + 0.5) * (box[2] - box[0]) / n,
            box[1] + (j + 0.5) * (box[3] - box[1]) / n) for i in range(n) for j in range(n)]
    return sum(any(_point_in_poly(x, y, p) for p in polys) for x, y in pts) / len(pts)


def _rule_clearance(facts: dict, e: ChipAntenna) -> dict:
    gc = e.ground_clearance
    cite = (f"{e.manufacturer} {e.mpn}: ground clearance "
            f"{gc.length_mm if gc else '?'} x {gc.width_mm if gc else '?'} mm "
            f"({(gc.note if gc else None) or e.ground_clearance_note or 'catalog'})")
    if gc is None:
        return {"status": "unverified", "cite": cite,
                "note": "the catalog records no clearance rectangle for this part"}
    chip = facts.get("chip")
    if chip is None:
        return {"status": "skipped", "cite": cite,
                "note": "antenna footprint / pads not found, nothing to compare"}
    drawn = facts.get("clearance")
    if drawn is None:
        return {"status": "fail", "cite": cite, "drawn_mm": None,
                "required_mm": {"length": gc.length_mm, "width": gc.width_mm},
                "note": ("no copperpour keepout rule area encloses the antenna — "
                         "the pour fills the clearance (a pour OUTLINE is not a "
                         "clearance)")}
    along = (drawn[2] - drawn[0]) if chip["axis"] == "x" else (drawn[3] - drawn[1])
    across = (drawn[3] - drawn[1]) if chip["axis"] == "x" else (drawn[2] - drawn[0])
    short = {"length": round(max(0.0, gc.length_mm - along), 3),
             "width": round(max(0.0, gc.width_mm - across), 3)}
    layers = facts.get("clearance_layers") or []
    copper = facts.get("copper_layers") or []
    missing_layers = [ly for ly in copper if ly not in layers]
    reasons = []
    if short["length"] > _CLEARANCE_EPS_MM or short["width"] > _CLEARANCE_EPS_MM:
        reasons.append(f"drawn {along:.2f} x {across:.2f} mm is smaller than the "
                       f"catalog's {gc.length_mm} x {gc.width_mm} mm (short by "
                       f"{short['length']} along the body, {short['width']} across)")
    pads = facts.get("pads_bbox")
    if pads and not (drawn[0] - _CLEARANCE_EPS_MM <= pads[0]
                     and pads[2] <= drawn[2] + _CLEARANCE_EPS_MM
                     and drawn[1] - _CLEARANCE_EPS_MM <= pads[1]
                     and pads[3] <= drawn[3] + _CLEARANCE_EPS_MM):
        reasons.append(f"the antenna's pads {pads} are not all inside the drawn "
                       f"clearance {drawn}")
    thin = {} if reasons else _thin_layers(facts, e, chip)
    if thin:
        reasons.append(f"the bounding box is large enough and the area is not: only {thin} of "
                       f"the catalog rectangle is clear on those layers")
    if gc.all_layers and missing_layers:
        reasons.append(f"catalog says the clearance is on ALL layers; the keepout "
                       f"leaves {missing_layers}")
    return {
        "status": "fail" if reasons else "pass", "cite": cite,
        "drawn_mm": {"along_body": round(along, 3), "across": round(across, 3),
                     "bbox": drawn},
        "required_mm": {"length": gc.length_mm, "width": gc.width_mm,
                        "all_layers": gc.all_layers},
        "shortfall_mm": short,
        "overreach_mm": {"length": round(max(0.0, along - gc.length_mm), 3),
                         "width": round(max(0.0, across - gc.width_mm), 3)},
        "layers": layers, "layers_without_keepout": missing_layers,
        "note": "; ".join(reasons) if reasons else (
            "drawn clearance covers the catalog rectangle"
            + ("" if not missing_layers else
               f" (layer scope not stated by the vendor; keepout misses {missing_layers})")),
    }


def _mount_token_status(token: str, where: str, *, on_end: bool, off_middle: float) -> str:
    """One catalog mounting token against where the antenna sits. ``end`` is a
    SHORT side of the board; ``edge_middle`` the middle third of any side."""
    if where == "interior":
        inside = ("center", "centre", "interior", "anywhere")
        return "pass" if token in inside else "fail"
    at_edge = where == "edge"
    end = "pass" if at_edge else "warn"
    middle = "pass" if off_middle <= _EDGE_MIDDLE_FRAC else "warn"
    return {"anywhere": "pass", "edge": "pass",
            "corner": "fail" if at_edge else "pass",
            "end": end if on_end else "fail",
            "edge_middle": middle if at_edge else "fail"}.get(token, "fail")


def _mount_note(status: str, where: str, locs: list, side: str | None, *,
                on_end: bool, off_middle: float) -> str:
    note = f"antenna sits at a board {where}; vendor allows {locs}"
    if status == "pass":
        return note
    if where == "edge" and "end" in locs and not on_end:
        note += f" — {side} is a long side, and an 'end' mount is on a short one"
    elif status == "warn" and where == "edge":
        note += (f" — its centre is {100 * off_middle:.0f} % of the side away from "
                 f"the middle, where the vendor's drawing puts it")
    elif status == "warn":
        note += " — the vendor's board has it along the end, not in its corner"
    return note + (" — the ground plane is half the radiator and "
                   "the vendor characterised it at that location only")


def _near_sides(facts: dict, e: ChipAntenna, dist: dict) -> list:
    """The board sides the antenna is mounted on, nearest first: within
    ``_EDGE_NEAR_MM``, or as far in as the vendor's own clearance puts it when
    the drawn clearance runs out to that side (a 9.5 mm column holds the 2 mm
    body 4 mm from the edge). A column across the whole board reaches two
    opposite sides and says nothing about either."""
    near = {s for s, d in dist.items() if d <= _EDGE_NEAR_MM}
    gc, cl, bb, chip = (e.ground_clearance, facts.get("clearance"),
                        facts["board_bbox"], facts.get("chip"))
    if gc is None or cl is None or chip is None:
        return sorted(near, key=dist.get)
    for i, ax in enumerate("xy"):
        lo, hi = cl[i] - bb[i] <= _EDGE_TOUCH_MM, bb[i + 2] - cl[i + 2] <= _EDGE_TOUCH_MM
        if lo == hi:
            continue
        spare = (gc.length_mm - e.package_mm.length if chip["axis"] == ax
                 else gc.width_mm - e.package_mm.width)
        side = ("-" if lo else "+") + ax
        if dist[side] <= spare:
            near.add(side)
    return sorted(near, key=dist.get)


def _rule_mounting(facts: dict, e: ChipAntenna) -> dict:
    locs = [str(x).lower() for x in ((e.mounting or {}).get("locations") or [])]
    cite = (f"{e.mpn}: recommended mounting {locs or 'unstated'} "
            f"({(e.mounting or {}).get('note') or 'catalog'})")
    if not locs:
        return {"status": "skipped", "cite": cite,
                "note": "the catalog states no mounting location"}
    bb, pb = facts.get("board_bbox"), facts.get("pads_bbox")
    if bb is None or pb is None:
        return {"status": "skipped", "cite": cite,
                "note": "board outline or antenna pads not found"}
    dist = {"-x": round(pb[0] - bb[0], 3), "+x": round(bb[2] - pb[2], 3),
            "-y": round(pb[1] - bb[1], 3), "+y": round(bb[3] - pb[3], 3)}
    near = _near_sides(facts, e, dist)
    near_x = any(s[1] == "x" for s in near)
    near_y = any(s[1] == "y" for s in near)
    where = "corner" if (near_x and near_y) else "edge" if near else "interior"
    size = {"x": bb[2] - bb[0], "y": bb[3] - bb[1]}
    # The -x side runs along y: it is an "end" when y is the shorter dimension.
    ends = [s for s in near if size["y" if s[1] == "x" else "x"]
            <= min(size.values()) * 1.02]
    side = near[0] if near else None
    off = 0.0
    if side is not None:
        i = 1 if side[1] == "x" else 0
        off = (abs((pb[i] + pb[i + 2]) - (bb[i] + bb[i + 2])) / 2.0
               / max(size["xy"[i]], 1e-9))
    got = {t: _mount_token_status(t, where, on_end=bool(ends), off_middle=off)
           for t in locs}
    status = min(got.values(), key=("pass", "warn", "fail").index)
    return {"status": status, "cite": cite,
            "location": where, "edge_distance_mm": dist, "allowed": locs,
            "near_mm": _EDGE_NEAR_MM, "on_short_side": bool(ends),
            "off_middle_frac": round(off, 3),
            "note": _mount_note(status, where, locs, side,
                                on_end=bool(ends), off_middle=off)}


def _rule_ground_plane(facts: dict, e: ChipAntenna) -> dict:
    evb = _evb_board_mm(e)
    size = f"{evb[0]:g} x {evb[1]:g} mm" if evb else "size unstated"
    cite = (f"{e.mpn}: EVB {(e.evb or {}).get('part') or ''} "
            f"{size} — every gain / efficiency "
            f"figure is quoted on that plane")
    bb = facts.get("board_bbox")
    if evb is None or bb is None:
        return {"status": "skipped", "cite": cite,
                "note": "no EVB size in the catalog or no board outline"}
    board = sorted([bb[2] - bb[0], bb[3] - bb[1]], reverse=True)
    ratio = [round(b / v, 3) for b, v in zip(board, evb, strict=True)]
    smaller = any(b < v - _CLEARANCE_EPS_MM for b, v in zip(board, evb, strict=True))
    return {"status": "warn" if smaller else "pass", "cite": cite,
            "board_mm": [round(v, 3) for v in board], "evb_mm": list(evb),
            "ratio": ratio,
            "note": ("board is smaller than the EVB in at least one dimension: "
                     "expect the resonance to move and bandwidth / efficiency to "
                     "fall relative to the catalog numbers — stage='solve' "
                     "measures the delta" if smaller else
                     "board is at least the EVB's size in both dimensions; the "
                     "catalog numbers are the nearest published reference")}


def _feed_under_mask(facts: dict, geo: dict, layer: str, width: float) -> dict:
    """What the dominant feed track is read on (SR-3305): ``impedance_basis``
    ``"masked"`` when the stackup declares a solder mask over ``layer`` that
    the mask model can read and the board does not open it over the whole
    feed, else ``"bare_copper"`` (with ``mask_status`` / ``mask_reason`` when a
    declared mask is the reason it is not masked). ``mask_open_mm`` is the
    feed length under a full-width opening (:mod:`..mask_openings`, SR-3150)."""
    out: dict = {"impedance_basis": impedance_basis(geo)}
    if geometry_mask(geo) is None:
        return out
    if out["impedance_basis"] != BASIS_MASKED:
        out.update(mask_status="outside_model_range",
                   mask_reason="; ".join(mask_out_of_range(geo)))
        return out
    run = [t for t in facts.get("tracks") or []
           if t.layer == layer and round(t.width_mm, 4) == width]
    total = sum(math.hypot(t.end[0] - t.start[0], t.end[1] - t.start[1]) for t in run)
    cov = mask_coverage(facts["pcb"], run, facts["stackup"]) if facts.get("pcb") else None
    open_mm = (sum(track_open_lengths(t, cov.openings)[0] for t in run)
               if cov is not None and layer in cov.masked_layers else 0.0)
    if open_mm > TOL_MM:
        out["mask_open_mm"] = round(open_mm, 3)
        if open_mm >= total - TOL_MM:
            out.update(impedance_basis=BASIS_BARE,
                       mask_reason="the board opens the solder mask over the feed")
    return out


def _length_outside(t, rect) -> float:
    """Length of a feed track outside the antenna's clearance. Inside it there
    is no reference plane, so that stub is not a microstrip to grade."""
    total = math.hypot(t.end[0] - t.start[0], t.end[1] - t.start[1])
    if rect is None or total == 0:
        return total
    n = 64
    out = 0
    for i in range(n):
        k = (i + 0.5) / n
        x = t.start[0] + (t.end[0] - t.start[0]) * k
        y = t.start[1] + (t.end[1] - t.start[1]) * k
        out += not (rect[0] <= x <= rect[2] and rect[1] <= y <= rect[3])
    return total * out / n


def _rule_feed(facts: dict, e: ChipAntenna) -> dict:
    z_target = float(e.impedance_ohm or 50.0)
    line = (e.feed or {}).get("line") or "50 ohm"
    cite = f"{e.mpn}: feed {line}, {z_target:g} ohm"
    if not facts.get("feed_net"):
        return {"status": "fail", "cite": cite,
                "note": (f"FEED pad {facts.get('feed_terminal')} carries no net — "
                         f"nothing drives the antenna")}
    tracks = facts.get("tracks") or []
    if not tracks:
        # A board nobody has routed yet has no feed to grade; one that is
        # routed everywhere else has forgotten it.
        unrouted = facts.get("track_count") == 0
        return {"status": "unverified" if unrouted else "fail", "cite": cite,
                "net": facts["feed_net"], "routed": False,
                "note": ("the board has no tracks yet: route the feed, then check again"
                         if unrouted else
                         f"no track on net {facts['feed_net']!r} or its matching chain")}
    by_lw: dict = {}
    for t in tracks:
        key = (t.layer, round(t.width_mm, 4))
        by_lw[key] = by_lw.get(key, 0.0) + _length_outside(t, facts.get("clearance"))
    if not any(by_lw.values()):
        return {"status": "unverified", "cite": cite, "net": facts["feed_net"],
                "note": ("every feed track lies inside the antenna's clearance, where "
                         "there is no plane to read an impedance against")}
    (layer, width), _len = max(by_lw.items(), key=lambda kv: kv[1])
    geo = layer_geometry(facts["stackup"], layer) if facts.get("stackup") else None
    if geo is None or geo["kind"] != "microstrip":
        return {"status": "unverified", "cite": cite, "net": facts["feed_net"],
                "layer": layer, "width_mm": width,
                "note": ("the stackup does not resolve a microstrip geometry for "
                         f"{layer!r} — impedance not checked")}
    bad = geometry_out_of_range(geo, width)
    if bad:
        return {"status": "unverified", "cite": cite, "net": facts["feed_net"],
                "layer": layer, "width_mm": width,
                "note": (f"a {width} mm track on {layer!r} is outside the microstrip "
                         f"model's validated range ({'; '.join(bad)}) — impedance "
                         "not checked")}
    z_bare = microstrip_z0(width, geo["height_mm"], geo["copper_thickness_mm"], geo["eps_r"])
    # SR-3305: the feed's figure is the LINE's — under the solder mask the
    # stackup declares, unless the board opens the mask over the whole feed.
    under = _feed_under_mask(facts, geo, layer, width)
    if under["impedance_basis"] == BASIS_MASKED:
        z0 = masked_z0_for(geo, width)
        w50 = solve_width_for_geometry(geo, z_target)
        under["z0_bare_ohm"] = round(z_bare, 1)
        how = "microstrip under the declared solder mask"
    else:
        z0 = z_bare
        w50 = solve_width_for_z0(z_target, geo["height_mm"], geo["copper_thickness_mm"],
                                 geo["eps_r"])
        how = "microstrip"
    dev = 100.0 * (z0 - z_target) / z_target
    status = ("pass" if abs(dev) <= _Z0_WARN_PCT else
              "warn" if abs(dev) <= _Z0_FAIL_PCT else "fail")
    return {"status": status, "cite": cite, "net": facts["feed_net"],
            "layer": layer, "width_mm": width, "z0_ohm": round(z0, 1),
            "deviation_pct": round(dev, 1), "model": "microstrip (Hammerstad-Jensen)",
            "width_for_target_mm": round(w50, 3),
            "geometry": geo, **under,
            "note": (f"dominant feed track {width} mm on {layer}: {z0:.0f} ohm as "
                     f"{how} ({dev:+.0f} %); {w50:.2f} mm would be {z_target:g} ohm. "
                     f"A coplanar ground beside the track lowers Z0 below this "
                     f"estimate (the vendor's line is {line})")}


def _rule_matching(facts: dict, e: ChipAntenna) -> dict:
    m = e.matching
    cite = (f"{e.mpn}: matching {'required' if m and m.required else 'optional'}"
            f" — {(m.topology if m else None) or 'topology unstated'}; "
            f"{(m.note if m else None) or ''}".rstrip("; "))
    chain = facts.get("chain") or {"series": [], "shunt": []}
    n_series, n_shunt = len(chain["series"]), len(chain["shunt"])
    found = {"series": [s["ref"] for s in chain["series"]],
             "shunt": [s["ref"] for s in chain["shunt"]]}
    if m is None or not m.required:
        return {"status": "pass" if (n_series or n_shunt) else "skipped",
                "cite": cite, "found": found,
                "note": ("matching parts present" if (n_series or n_shunt) else
                         "the catalog does not require matching for this part")}
    topo = (m.topology or "").lower()
    want = 3 if ("tee" in topo or "pi" in topo or "series-shunt-series" in topo) else 1
    n = n_series + n_shunt
    far = _matching_reach(facts, e, [*chain["series"], *chain["shunt"]], want)
    status = "fail" if n == 0 else "warn" if n < want or far.get("too_far") else "pass"
    return {"status": status, "cite": cite, "found": found,
            "slots_found": n, "slots_expected": want, **far,
            "note": (f"{n_series} series + {n_shunt} shunt two-terminal part(s) on "
                     f"the feed chain; vendor wants {want} slot(s) ({m.topology}). "
                     + ("Nothing to retune with — the EVB values will not be "
                        "the product's" if n == 0 else
                        "leave the full topology populated or stuffed with 0 ohm"
                        if n < want else "slots present")
                     + (f". {far['farthest_ref']} is {far['farthest_mm']} mm from the FEED "
                        f"pad; past {far['reach_limit_mm']} mm (a tenth of a guided "
                        f"wavelength, rule of thumb) the network no longer sits at the "
                        f"antenna" if far.get("too_far") else ""))}


def _matching_reach(facts: dict, e: ChipAntenna, parts: list, want: int) -> dict:
    """How far the ``want`` parts nearest to the FEED pad sit from it, against a
    tenth of the guided wavelength at the first band's centre. The chain also
    reaches the radio's own network, whose place is at the radio."""
    feed = (facts.get("pads") or {}).get(facts.get("feed_terminal"))
    if not feed or not parts:
        return {}
    band = e.bands[0]
    f_mhz = band.center_mhz or (band.f_low_mhz + band.f_high_mhz) / 2.0
    limit = _MATCH_LAMBDA_FRAC * 299_792.458 / f_mhz / math.sqrt(_MATCH_EPS_EFF)
    near = sorted((math.dist(p["at"], feed["at"]), p["ref"]) for p in parts)
    d, ref = near[min(want, len(near)) - 1]
    return {"farthest_ref": ref, "farthest_mm": round(d, 2),
            "reach_limit_mm": round(limit, 1), "too_far": d > limit}


def chip_antenna_keepout_rect(entry: Any, at_mm: tuple, rot_deg: float,
                              board_bbox: tuple | None) -> list:
    """The catalog clearance as a board rectangle ``[x0, y0, x1, y1]``, mm.

    ``at_mm`` is the centre of the body; ``rot_deg`` the board angle of its
    LONG axis (0 = along x, 90 = along y; a multiple of 90). The vendor draws
    the clearance on the board, so a rectangle centred on the chip is slid
    inward when it would run off ``board_bbox``, and stretched to a side the
    body lies within 2.5 mm of: a sliver of pour between antenna and board edge
    is copper the vendor's drawing does not have. It is never smaller than the
    catalog's ``length_mm`` x ``width_mm``. Raises ``ValueError`` when the
    catalog records no rectangle, or the board cannot hold it."""
    e = resolve_entry(entry)
    gc = e.ground_clearance
    if gc is None:
        msg = (f"{e.mpn}: the catalog records no clearance rectangle "
               f"({e.ground_clearance_note or 'none stated'})")
        raise ValueError(msg)
    if not math.isfinite(rot_deg) or abs(rot_deg - 90.0 * round(rot_deg / 90.0)) > 0.5:
        msg = f"rot_deg must be a multiple of 90, got {rot_deg:g}"
        raise ValueError(msg)
    if not all(math.isfinite(float(v)) for v in at_mm) or len(at_mm) != 2:
        msg = f"at_mm must be two finite numbers of mm, got {list(at_mm)}"
        raise ValueError(msg)
    along = round(rot_deg / 90.0) % 2           # index of the body's long axis
    out = [0.0] * 4
    for i in (0, 1):
        need, body = ((gc.length_mm, e.package_mm.length) if i == along
                      else (gc.width_mm, e.package_mm.width))
        c = float(at_mm[i])
        lo, hi = c - need / 2.0, c + need / 2.0
        if board_bbox is not None:
            lo, hi = _fit_to_board(e, "xy"[i], (lo, hi), (c - body / 2.0, c + body / 2.0),
                                   (float(board_bbox[i]), float(board_bbox[i + 2])))
        out[i], out[i + 2] = lo, hi
    return [round(v, 4) for v in out]


def _fit_to_board(e: ChipAntenna, axis: str, span: tuple, body: tuple, board: tuple) -> tuple:
    (lo, hi), (b0, b1) = span, board
    if not b0 <= (lo + hi) / 2.0 <= b1:
        msg = f"the antenna centre is outside the board in {axis} ({b0:g} to {b1:g} mm)"
        raise ValueError(msg)
    if hi - lo > b1 - b0 + _CLEARANCE_EPS_MM:
        msg = (f"{e.mpn} needs {hi - lo:g} mm of clearance along {axis} and the board is "
               f"{b1 - b0:g} mm: the vendor's rectangle does not fit. Choose a smaller "
               f"part, or pass rect_mm to draw less at your own risk")
        raise ValueError(msg)
    shift = max(b0 - lo, 0.0) - max(hi - b1, 0.0)
    lo, hi = max(lo + shift, b0), min(hi + shift, b1)
    return (b0 if body[0] - b0 <= _EDGE_NEAR_MM else lo,
            b1 if b1 - body[1] <= _EDGE_NEAR_MM else hi)


def chip_static_rules(facts: dict, entry: Any) -> dict:
    """The five chip rules over :func:`chip_board_facts`. Statuses: ``pass`` /
    ``fail`` / ``warn`` / ``skipped`` / ``unverified``; only ``fail`` refuses."""
    e = resolve_entry(entry)
    return {
        "chip_clearance_vs_catalog": _rule_clearance(facts, e),
        "chip_mounting_location": _rule_mounting(facts, e),
        "chip_ground_plane_vs_evb": _rule_ground_plane(facts, e),
        "chip_feed_impedance": _rule_feed(facts, e),
        "chip_matching_slots": _rule_matching(facts, e),
    }


# ---------------------------------------------------------------------------
# the board, reduced to the rig
# ---------------------------------------------------------------------------

def _assumed_substrate(pcb_path: Path | str, h: float | None, eps: float | None,
                       assumptions: list) -> tuple[float, float, str]:
    """The rig's dielectric height and εr where the board declares neither
    (SR-2886 item 5): the stackup accessor's assumed default
    (:func:`~kicad_mcp.analysis.board_stackup.resolve_board_stackup`), the
    stack the openEMS export already solves such a board on. This used to be
    a rig-only 1.6 mm / εr 4.4, so the static plan and the solve modelled two
    different boards. A value the board does declare is kept. The loss
    tangent is not taken from the assumption (SR-1182: declared-only)."""
    rs = resolve_board_stackup(pcb_path)
    diel = [ly for ly in rs.layers if ly.kind == "dielectric"]
    d_total = sum(ly.thickness_mm for ly in diel)
    weighted = [(ly.thickness_mm, ly.eps_r) for ly in diel if ly.eps_r]
    w_sum = sum(t for t, _ in weighted)
    if not h:
        h = round(d_total, 6)
    if not eps:
        eps = round(sum(t * e for t, e in weighted) / w_sum, 4)
    assumptions.append(rs.note or (f"stackup incomplete: dielectric {h:g} mm, "
                                   f"εr {eps:g} from the assumed default stack"))
    return h, eps, rs.source


def board_geometry_from_pcb(pcb_path: Path | str, antenna_ref: str, entry: Any,
                            *, reference_nets: tuple = ("GND",),
                            facts: dict | None = None) -> dict:
    """The user's board as :func:`~.chip_antenna.evb_geometry`'s shape.

    Reduction, stated plainly: the two OUTER copper layers' reference-net pour
    outlines (clipped to the board outline inset by its copper-to-edge
    clearance, issue #85 — where KiCad's filler stops) minus every copperpour keepout
    become axis-aligned rectangles; the chip is where its pads are; the
    substrate is the stackup's total dielectric (a 4-layer board is modelled
    as its outer planes at full thickness — inner planes are not drawn);
    stitching walls are drawn when the board has ≥ 4 reference-net vias.
    Other copper, components, non-rectangular outlines and the real feed
    routing are NOT in the model. ``assumptions`` lists each substitution.
    """
    e = resolve_entry(entry)
    f = facts or chip_board_facts(pcb_path, antenna_ref, e, reference_nets=reference_nets)
    if f.get("board_bbox") is None:
        msg = "no Edge.Cuts outline — cannot reduce the board to the rig"
        raise ValueError(msg)
    if f.get("chip") is None:
        msg = (f"antenna {antenna_ref!r}: no axis-aligned FEED/NC pad pair found — "
               f"cannot place the surrogate")
        raise ValueError(msg)
    copper = f["copper_layers"]
    top_layer, bot_layer = copper[0], copper[-1]
    keepouts = [f["clearance"]] if f.get("clearance") else []
    assumptions: list[str] = []
    sub = f.get("substrate") or {}
    h = sub.get("dielectric_mm")
    eps = sub.get("eps_r")
    stackup_source = STACKUP_SOURCE_BOARD
    if not h or not eps:
        h, eps, stackup_source = _assumed_substrate(pcb_path, h, eps, assumptions)
    tan_d = f.get("loss_tangent")
    if not tan_d:
        assumptions.append("board declares no loss tangent: LOSSLESS substrate")

    def plane(layer: str) -> list:
        rects = list(f["ground_by_layer"].get(layer) or [])
        for k in keepouts:
            rects = _rects_subtract(rects, k)
        return [r for r in rects if _rect_area(r) > 1e-6]

    top, bot = plane(top_layer), plane(bot_layer)
    if not bot and top:
        bot, top = top, []
        assumptions.append(f"no reference pour on {bot_layer!r}; the {top_layer!r} "
                           f"pour is used as the far-side reference")
    if not bot:
        msg = (f"no reference-net ({reference_nets}) pour on the outer layers — "
               f"the rig needs a ground plane to reference the feed against")
        raise ValueError(msg)
    if len(copper) > 2:
        assumptions.append(f"{len(copper)}-layer board modelled as its outer planes "
                           f"at the full {h:g} mm dielectric; inner planes not drawn")
    stitch = (f.get("ground_vias") or 0) >= _STITCH_VIA_MIN
    if not stitch:
        assumptions.append(f"{f.get('ground_vias')} reference vias (< {_STITCH_VIA_MIN}): "
                           f"no stitching walls; the EVB has a via fence")
    assumptions.append("pour outlines (not fills) minus copperpour keepouts, as "
                       "axis-aligned rectangles; other copper and components not drawn")
    if f.get("edge_clearance_mm") is not None:
        assumptions.append(
            f"pours clipped {f['edge_clearance_mm']:g} mm inside the board outline "
            f"(the copper-to-edge clearance KiCad's filler keeps), not at Edge.Cuts")
    return {
        "label": f"{Path(str(f['pcb'])).name}:{antenna_ref}",
        "source": "pcb",
        "board": f["board_bbox"],
        "plane_len_mm": None,
        "h_mm": float(h), "eps_r": float(eps), "stackup_source": stackup_source,
        "loss_tangent": float(tan_d) if tan_d else None,
        "copper_mm": COPPER_MM,
        "ground_top": top, "ground_bottom": bot,
        "ground_inset_mm": f.get("edge_clearance_mm"),
        "stitch_walls": stitch,
        "chip": dict(f["chip"]),
        "clearance": f.get("clearance"),
        "feed_in_plane_mm": 4.0,
        "assumptions": assumptions,
    }


# ---------------------------------------------------------------------------
# the check
# ---------------------------------------------------------------------------

def _deltas(user: dict, evb: dict, e: ChipAntenna) -> dict:
    def g(d, *ks):
        v = d
        for k in ks:
            v = (v or {}).get(k) if isinstance(v, dict) else None
        return v

    fu, fe = user.get("f_res_hz"), evb.get("f_res_hz")
    bu, be = user.get("bw_10db_hz"), evb.get("bw_10db_hz")
    pu, pe = user.get("bw_potential_10db_hz"), evb.get("bw_potential_10db_hz")
    nu, ne = user.get("eta_rad"), evb.get("eta_rad")
    su, se = g(user, "in_band", "max_db"), g(evb, "in_band", "max_db")
    out: dict = {
        "f_res_mhz": (round((fu - fe) / 1e6, 1) if fu and fe else None),
        "f_res_pct": (round(100.0 * (fu / fe - 1.0), 2) if fu and fe else None),
        "bw_10db_mhz": (round((bu - be) / 1e6, 1) if bu is not None and be is not None else None),
        "bw_10db_ratio": (round(bu / be, 3) if bu and be else None),
        # Match-independent (the un-tuned surrogate's measured bw is 0): the
        # Q-derived bandwidth the element could have once matched.
        "bw_potential_10db_mhz": (round((pu - pe) / 1e6, 1)
                                  if pu is not None and pe is not None else None),
        "bw_potential_10db_ratio": (round(pu / pe, 3) if pu and pe else None),
        "eta_rad_points": (round(100.0 * (nu - ne), 1)
                           if nu is not None and ne is not None else None),
        "eta_rad_ratio": (round(nu / ne, 3) if nu and ne else None),
        "s11_in_band_max_db": (round(su - se, 2) if su is not None and se is not None else None),
    }
    band = e.bands[0]
    if out["eta_rad_ratio"] is not None and band.efficiency_pct:
        out["catalog_efficiency_pct_scaled"] = round(band.efficiency_pct * out["eta_rad_ratio"], 1)
        out["catalog_efficiency_pct"] = band.efficiency_pct
    return out


def _warn_what_differs(report: dict, cal: dict, matching, stackup: list) -> None:
    """What this solve does not share with the board or with the EVB record.

    #102: the board's solder mask, which the rig does not draw. SR-2251: a delta is
    only a delta when both sides are graded behind the same network. The EVB record
    says what it was graded behind; say so when this solve will not be."""
    from .chip_matching import network_summary
    report["solder_mask"], bare = left_out_of_chip_rig(stackup)
    report["warnings"] += bare
    rec = network_summary((cal.get("measured") or {}).get("matching"))
    rec_applied = bool(rec and rec.get("applied"))
    want_none = matching is None or matching is False or (
        isinstance(matching, str) and matching.strip().lower() in ("", "none", "off"))
    if rec_applied and want_none:
        report["warnings"].append(
            f"the EVB record is graded behind its matching network "
            f"({', '.join(rec.get('elements') or [])}) and this solve is not "
            f"(matching={matching!r}): f_res / bw / |S11| deltas compare two "
            f"reference planes — use `unmatched` on the record side, or matching='catalog'")
    elif not rec_applied and not want_none:
        report["warnings"].append(
            "the EVB record was graded on the raw port (no matching network) and "
            "this solve behind one: f_res / bw / |S11| deltas compare two reference "
            "planes — re-record the calibration or pass matching=None")


def evaluate_chip_antenna(
    pcb_path: Path | str,
    mpn: str,
    antenna_ref: str,
    *,
    stage: str = "rules",
    reference_nets: tuple = ("GND",),
    reference: str = "record",
    calibration_path: Path | str | None = None,
    simulate: Callable | None = None,
    sim_dir: str | None = None,
    **solve_kw,
) -> dict:
    """Evaluate catalog part ``mpn`` placed as ``antenna_ref`` on ``pcb_path``.

    ``stage="rules"`` (default) runs the static stage only — always, no
    solver. ``stage="solve"`` adds the surrogate solve, which is REFUSED
    without solving when a static rule fails. ``reference`` is where the EVB
    side of the comparison comes from: ``"record"`` (the calibration's own
    EVB solve, same rig) or ``"solve"`` (re-solve the EVB now). ``simulate``
    is the test seam. Extra keywords go to
    :func:`~.chip_antenna.simulate_chip_antenna` — ``matching`` among them
    (SR-2251: ``"catalog"`` by default, so both sides of the delta are graded
    behind the vendor's EVB network; the record side says what it was
    graded behind and a mismatch is a warning).
    """
    if stage not in ("rules", "solve"):
        msg = f"stage must be 'rules' or 'solve', got {stage!r}"
        raise ValueError(msg)
    e = resolve_entry(mpn)
    pcb_path = Path(pcb_path)
    facts = chip_board_facts(pcb_path, antenna_ref, e, reference_nets=reference_nets)
    rules = chip_static_rules(facts, e)
    keep = antenna_keepout_report(
        pcb_path, antenna_ref=antenna_ref,
        rules=("antenna_keepout_declared", "antenna_keepout_clear"),
        reference_nets=reference_nets)
    for name, r in (keep.get("rules") or {}).items():
        rules[name] = {k: r.get(k) for k in ("status", "cite", "note", "coverage",
                                             "intruders", "uncovered_by_layer")
                       if k in r}
    reasons = [f"static rule {n} FAILED — {r.get('note') or r.get('cite')}"
               for n, r in rules.items() if r.get("status") == "fail"]
    warns = [f"static rule {n}: {r.get('note')}"
             for n, r in rules.items() if r.get("status") == "warn"]
    band = e.bands[0]
    report: dict = {
        "ok": True,
        "pcb": str(pcb_path), "pcb_sha256": pcb_sha256(pcb_path),
        "antenna_ref": antenna_ref, "mpn": e.mpn, "entry_id": e.id,
        "catalog": {"band": band.name, "center_mhz": band.center_mhz,
                    "f_low_mhz": band.f_low_mhz, "f_high_mhz": band.f_high_mhz,
                    "return_loss_db_min": band.return_loss_db_min,
                    "efficiency_pct": band.efficiency_pct,
                    "peak_gain_dbi": band.peak_gain_dbi,
                    "evb": e.evb, "ground_clearance_mm": e.raw.get("ground_clearance_mm"),
                    "mounting": e.mounting, "matching": e.raw.get("matching"),
                    "verified_on": e.verified_on, "datasheet": e.datasheet.url},
        "footprint": facts["footprint"], "chip": facts["chip"],
        "rules": rules,
        "rule_findings": keep.get("findings", []),
        "counts": {s: sum(1 for r in rules.values() if r.get("status") == s)
                   for s in ("pass", "fail", "warn", "skipped", "unverified")},
        # SR-3500: on a board that declares no mask the feed rule reads, and the
        # comparison stands for, bare copper — said.
        "warnings": [*facts["warnings"], *keep.get("warnings", []), *warns,
                     *board_bare_warnings(pcb_path)],
        "framing": FRAMING,
    }
    if stage == "rules" or reasons:
        report.update({
            "stage": "rules", "passed": not reasons, "reasons": reasons,
            "note": ("static rules only — no solve" if stage == "rules" else
                     "static refusal — the solve was not run"),
        })
        return report

    cal = load_calibration(e, path=calibration_path)
    if cal is None:
        return {**report, "ok": False, "stage": "solve", "passed": None,
                "reasons": reasons,
                "error": (f"{e.mpn} has no recorded surrogate calibration — run "
                          f"calibrate_chip_surrogate (needs the solver, ~1 h) and "
                          f"record it; there are no fallback parameters")}
    if cal.get("stale"):
        report["warnings"].append(f"calibration is stale: {cal['stale']}")
    rec_end = (cal.get("rig") or {}).get("end_criteria")
    if rec_end and solve_kw.get("end_criteria", 1e-5) != rec_end:
        report["warnings"].append(
            f"the EVB record was solved to end_criteria {rec_end:g}, this solve "
            f"to {solve_kw.get('end_criteria', 1e-5):g}: f_res is robust to that, "
            f"the dip depth and eta_rad at f0 are not")
    if not (cal.get("meets") or {}).get("f_res"):
        report["warnings"].append(
            f"calibration did NOT reach the EVB centre within "
            f"{cal.get('f_tol_pct')} % (residual {cal.get('residual_pct')} %); "
            f"the deltas below are still same-rig comparisons")
    solve_kw.setdefault("matching", "catalog")      # explicit: the sim and the warning agree
    _warn_what_differs(report, cal, solve_kw["matching"], facts["stackup"])
    try:
        geo = board_geometry_from_pcb(pcb_path, antenna_ref, e,
                                      reference_nets=reference_nets, facts=facts)
    except ValueError as exc:
        return {**report, "ok": False, "stage": "solve", "passed": None,
                "reasons": reasons, "error": str(exc)}
    sim = simulate or simulate_chip_antenna
    params = dict(cal["params"])
    user = sim(e, geo, params, sim_dir=sim_dir, **solve_kw)
    if not user.get("ok"):
        from .workdir import refusal_of
        return {**report, "ok": False, "stage": "solve", "passed": None,
                "reasons": reasons, "error": user.get("error"),
                **refusal_of(user), "geometry": geo}
    if reference == "solve":
        evb = sim(e, evb_geometry(e), params, **solve_kw)
        if not evb.get("ok"):
            from .workdir import refusal_of
            return {**report, "ok": False, "stage": "solve", "passed": None,
                    "reasons": reasons, **refusal_of(evb),
                    "error": f"EVB reference solve failed: {evb.get('error')}"}
        evb_src = "solved now"
    else:
        evb = dict(cal["measured"])
        evb_src = f"calibration record ({cal.get('calibrated_at')})"
    health = user.get("engine_health") or {}
    from .run_health import engine_misses  # #257: the whole rule
    reasons += [f"engine health '{health.get('verdict')}' — {m}"
                for m in engine_misses(health, refuse_no_evidence=True)]
    if user.get("dropped_primitives"):
        reasons.append(f"openEMS dropped {user['dropped_primitives']} — the surrogate "
                       f"was not fully simulated")
    loss_model = user.get("loss_model") or {}
    report.update({
        "stage": "solve", "passed": not reasons, "reasons": reasons,
        "params": params, "calibration": {k: cal.get(k) for k in
                                          ("residual_pct", "meets", "rig", "calibrated_at")},
        "geometry": geo,
        "user": {k: user.get(k) for k in
                 ("f_res_hz", "detuning_pct", "f_res_from", "r_at_res_ohm", "bw_10db_hz",
                  "q_series", "bw_potential_10db_hz",
                  "eta_rad", "eta_rad_at_res", "in_band", "s11", "metrics", "setup",
                  "engine_health", "timestep_budget", "sim_path", "matching", "unmatched")},
        "evb": {"source": evb_src,
                **{k: evb.get(k) for k in ("f_res_hz", "detuning_pct", "bw_10db_hz",
                                           "q_series", "bw_potential_10db_hz",
                                           "eta_rad", "eta_rad_at_res", "in_band",
                                           "matching", "unmatched")}},
        "delta_vs_evb": _deltas(user, evb, e),
        "loss_model": loss_model,
        "caveats": [FRAMING, _loss_caveat(loss_model), _conductor_caveat(loss_model),
                    *geo.get("assumptions", [])],
        "recorded_at": time.time(),
    })
    return report


# ---------------------------------------------------------------------------
# a board to test against (and to start from)
# ---------------------------------------------------------------------------

def emit_chip_antenna_board(
    entry: Any, out_path: Path | str, *,
    board_mm: tuple = (50.0, 30.0),
    clearance_mm: tuple | None = None,
    position: str = "corner",
    matching: bool = True,
    h_mm: float = 1.0, eps_r: float = 4.4, loss_tangent: float | None = 0.02,
    gnd_vias: int = 6,
    solder_mask: dict | bool | str | None = None,
    fab_profile: str | None = None,
) -> dict:
    """Write a 2-layer ``.kicad_pcb`` with the chip in the EVB's arrangement:
    body along y in a copperpour keepout of the catalog clearance (or
    ``clearance_mm = (length, width)`` to draw a different one), FEED pad
    toward the plane, a feed track, a tee matching chain (``matching``) and
    a GND pour on both layers with a few stitching vias. The tee carries the
    part's own catalog EVB values (``matching.evb_values``, #352); a part whose
    catalog network is not a series-shunt-series tee, or records none, is
    refused with ``matching=True`` rather than drawn with another part's values. ``position`` is
    ``"corner"`` (bottom-right), ``"edge"`` (bottom edge, centred), ``"end"``
    (the same with the board's SHORT side at the bottom) or ``"centre"``.
    Acceptance 2 of SR-2223 is run on this board.

    ``land`` says where the pads come from: the catalog holds no land pattern,
    so only the 2450AT18 body has a drawn one; any other body gets two end
    pads sized from its package, with a warning.

    Solder mask (SR-3500, :func:`~silkrein.core.authoring.mask_default.choose_mask`):
    ``solder_mask`` (``{thickness_mm, epsilon_r[, over_laminate_mm]}``), else
    the published coat of ``fab_profile``, is declared in the stackup and the
    feed is the width that reads its impedance under it; with neither the
    board declares no mask, the feed is the bare-copper width and ``warnings``
    says so. ``solder_mask=False`` states bare copper."""
    from silkrein.analysis.analysis.impedance import dielectric_layer_sexpr
    from silkrein.core.analysis.mask_declared import stackup_mask_layers, stackup_mask_lines
    from silkrein.core.authoring.mask_default import choose_mask

    from .ifa_geometry import _feed_width_mm
    choice = choose_mask(solder_mask, fab_profile)
    mask_front, mask_back = stackup_mask_lines(choice.mask)
    mask_rows = [r for r in stackup_mask_layers(choice.mask) if "B.Mask" in r]
    e = resolve_entry(entry)
    cl, cw = _emit_clearance(e, clearance_mm)
    L, W = float(board_mm[0]), float(board_mm[1])
    if position == "end":
        L, W = min(L, W), max(L, W)
    pkg = e.package_mm
    land = _emit_land(e, cl)
    cx, cy, keep = _emit_pose(position, (L, W), (cl, cw), land["length_mm"])
    if cl >= W or cw > L:
        land["warnings"].append(
            f"the {cl:g} x {cw:g} mm clearance does not fit a {L:g} x {W:g} mm board with "
            "a plane left to feed against: give a larger board_mm")
    z_target = float(e.impedance_ohm or 50.0)
    w50 = round(_feed_width_mm(z_target, h_mm, eps_r, COPPER_MM, mask=choice.mask), 3)
    pad_dy = (land["length_mm"] - PAD_LEN_MM) / 2.0
    feed_num, other_num = land["feed_pad"], land["other_pad"]
    y_m = round(keep[1] - 1.5, 4)          # matching row, just outside the keepout

    def u(tag: str) -> str:
        return str(_uuid.uuid5(_NS, f"{out_path}:{tag}"))

    nets = {"": 0, "GND": 1, "ANT": 2, "N1": 3, "RF": 4}

    def pad(num, x, y, sx, sy, net):
        net_s = f'(net {nets[net]} "{sexpr.escape(net)}") ' if net else ""
        return (f'\t\t(pad "{sexpr.escape(num)}" smd rect (at {x} {y}) (size {sx} {sy}) '
                f'(layers "F.Cu" "F.Paste" "F.Mask") {net_s}'
                f'(uuid "{u(f"pad-{num}-{x}-{y}")}"))')

    def fp(ref, lib, x, y, rot, pads, value):
        return "\n".join([
            f'\t(footprint {sexpr.quote(lib)} (layer "F.Cu") (uuid "{u(ref)}") (at {x} {y} {rot})',
            (f'\t\t(property "Reference" "{sexpr.escape(ref)}" (at 0 -2 0) (layer "F.SilkS") '
             f'(uuid "{u(ref + "-r")}")'),
            '\t\t\t(effects (font (size 1 1) (thickness 0.15))))',
            (f'\t\t(property "Value" "{sexpr.escape(value)}" (at 0 2 0) (layer "F.Fab") '
             f'(uuid "{u(ref + "-v")}")'),
            '\t\t\t(effects (font (size 1 1) (thickness 0.15))))',
            *pads, "\t)"])

    def track(x0, y0, x1, y1, net, wmm=None):
        return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width {wmm or w50}) '
                f'(layer "F.Cu") (net {nets[net]}) '
                f'(uuid "{u(f"t-{x0}-{y0}-{x1}-{y1}")}"))')

    items = [fp("AE1", f"Antenna:{e.manufacturer.split()[0]}_{e.mpn}", cx, cy, 0, [
        pad(feed_num, 0, round(-pad_dy, 4), pkg.width, PAD_LEN_MM, "ANT"),
        pad(other_num, 0, round(pad_dy, 4), pkg.width, PAD_LEN_MM,
            land["other_net"])], e.mpn)]
    feed_y = round(cy - pad_dy, 4)
    if matching:
        items += [
            track(cx, feed_y, cx, y_m, "ANT", 0.5),
            track(cx, y_m, round(cx - 1.0, 4), y_m, "ANT", 0.5),
            *_tee_footprints(_catalog_tee(e), fp, pad, cx, y_m),
            track(round(cx - 2.0, 4), y_m, round(cx - 2.5, 4), y_m, "N1", 0.5),
            track(round(cx - 2.0, 4), y_m, round(cx - 2.0, 4), round(y_m - 0.7, 4), "N1", 0.5),
            track(round(cx - 3.5, 4), y_m, round(cx - 16.0, 4), y_m, "RF"),
        ]
    else:
        items += [track(cx, feed_y, cx, y_m, "ANT", 0.5),
                  track(cx, y_m, round(cx - 16.0, 4), y_m, "ANT")]
    for i in range(int(gnd_vias)):
        vx = round(keep[0] - 2.0 - 2.5 * i, 4)
        items.append(f'\t(via (at {vx} {round(keep[1] - 4.0, 4)}) (size 0.6) '
                     f'(drill 0.3) (layers "F.Cu" "B.Cu") (net 1) '
                     f'(uuid "{u(f"via{i}")}"))')
    rect_pts = f"(xy 0 0) (xy {L} 0) (xy {L} {W}) (xy 0 {W})"
    kx0, ky0, kx1, ky1 = keep
    keep_pts = f"(xy {kx0} {ky0}) (xy {kx1} {ky0}) (xy {kx1} {ky1}) (xy {kx0} {ky1})"
    lines = [
        "(kicad_pcb", "\t(version 20241229)", '\t(generator "kicad_mcp_chip_antenna")',
        f"\t(general (thickness {round(h_mm + 0.07, 3)}))", '\t(paper "A4")',
        "\t(layers", '\t\t(0 "F.Cu" signal)', '\t\t(31 "B.Cu" signal)',
        '\t\t(36 "F.Paste" user)', '\t\t(39 "F.Mask" user)', *mask_rows,
        '\t\t(37 "F.SilkS" user)', '\t\t(35 "F.Fab" user)', '\t\t(44 "Edge.Cuts" user)', "\t)",
        "\t(setup", "\t\t(stackup", *mask_front,
        '\t\t\t(layer "F.Cu" (type "copper") (thickness 0.035))',
        dielectric_layer_sexpr("dielectric 1", thickness_mm=h_mm, epsilon_r=eps_r,
                               loss_tangent=loss_tangent, material="FR4"),
        '\t\t\t(layer "B.Cu" (type "copper") (thickness 0.035))', *mask_back,
        "\t\t)", "\t)",
        *[f'\t(net {i} "{sexpr.escape(n)}")' for n, i in nets.items()],
        *items,
        f'\t(zone (net 1) (net_name "GND") (layers "F.Cu" "B.Cu") (uuid "{u("gnd")}")',
        "\t\t(hatch edge 0.5)", "\t\t(connect_pads (clearance 0.25))",
        f"\t\t(polygon (pts {rect_pts})))",
        (f'\t(zone (net 0) (net_name "") (layers "F.Cu" "B.Cu") (name "ANT_CLEARANCE") '
         f'(uuid "{u("keep")}")'),
        "\t\t(hatch edge 0.5)",
        ("\t\t(keepout (tracks allowed) (vias not_allowed) (pads allowed) "
         "(copperpour not_allowed) (footprints allowed))"),
        f"\t\t(polygon (pts {keep_pts})))",
    ]
    for tag, (ax, ay, bx, by) in (("eb", (0, 0, L, 0)), ("er", (L, 0, L, W)),
                                  ("et", (L, W, 0, W)), ("el", (0, W, 0, 0))):
        lines.append(f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                     f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") (uuid "{u(tag)}"))')
    lines.append(")")
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    result = choice.label({
        "path": str(out), "antenna_ref": "AE1", "board_mm": [L, W],
        "clearance": keep, "chip": {"centre": [cx, cy], "axis": "y", "feed_dir": -1},
        "feed_width_mm": w50, "matching": matching, "position": position,
        "matching_drawn": ([{"role": el["role"], "value": el["label"], "mpn": el["mpn"]}
                            for el in _catalog_tee(e)] if matching else None),
        "land": {k: v for k, v in land.items() if k != "warnings"}})
    if land["warnings"]:
        result["warnings"] = [*(result.get("warnings") or []), *land["warnings"]]
    return result


def _emit_clearance(e: ChipAntenna, clearance_mm: tuple | None) -> tuple[float, float]:
    """``(length, width)`` of the keepout to draw; refuses a part with none."""
    if e.antenna_type != "chip":
        msg = f"{e.mpn} is a cabled {e.antenna_type} antenna: it is not mounted on the board"
        raise ValueError(msg)
    if clearance_mm:
        cl, cw = (float(v) for v in clearance_mm)
        if not (cl > 0 and cw > 0):
            msg = f"clearance_mm must be two positive numbers, got {list(clearance_mm)}"
            raise ValueError(msg)
        return cl, cw
    gc = e.ground_clearance
    if gc is None:
        msg = (f"{e.mpn}: the catalog records no clearance rectangle "
               f"({e.ground_clearance_note or 'none stated'}). Pass clearance_mm = "
               "[length, width] read off the vendor's drawing")
        raise ValueError(msg)
    return gc.length_mm, gc.width_mm


def _emit_land(e: ChipAntenna, clearance_len: float) -> dict:
    """The two end pads to draw. Only the 2450AT18 family's land was read off a
    vendor drawing; the catalog has no land pattern for any other part."""
    pkg = e.package_mm
    feed = _feed_terminal(e)
    terms = {str(k): str(v) for k, v in ((e.feed or {}).get("terminals") or {}).items()}
    other = next((n for n in terms if n != feed and n.isalnum()),
                 "2" if feed != "2" else "1")
    land = {"length_mm": LAND_LEN_MM, "pad_len_mm": PAD_LEN_MM, "pad_width_mm": pkg.width,
            "feed_pad": feed, "other_pad": other, "basis": "vendor_drawing",
            "other_net": "GND" if terms.get(other, "").upper() == "GND" else None,
            "warnings": []}
    if (pkg.length, pkg.width) == (3.2, 1.6):
        if not re.match(r"\d{4}AT18", e.mpn):
            land["basis"] = "same_body_as_2450AT18"
            land["warnings"].append(
                f"land pattern: {e.mpn} has the 2450AT18's 3.2 x 1.6 mm body and is drawn "
                "on that part's land; the catalog holds no land of its own. Check the pads "
                "against its datasheet before fab")
    else:
        # Never past the clearance: 0.5 mm of it is the margin to the board edge.
        land["length_mm"] = round(min(pkg.length + LAND_LEN_MM - 3.2, clearance_len - 0.5), 4)
        land["basis"] = "stand_in_from_body"
        land["warnings"].append(
            f"land pattern: STAND-IN. The catalog holds no land for {e.mpn}; two end pads "
            f"are drawn from its {pkg.length:g} x {pkg.width:g} mm body so the clearance "
            "and mounting can be graded. Do not fab it: use the vendor's footprint")
    if len(terms) > 2:
        land["warnings"].append(f"{e.mpn} has terminals {sorted(terms)}; only "
                                f"{feed!r} and {other!r} are drawn")
    if land["other_net"]:
        land["warnings"].append(f"{e.mpn} terminal {other!r} is GND and is left unrouted: "
                                "connect it to the plane as the vendor draws it")
    return land


def _emit_pose(position: str, board: tuple, clearance: tuple, land_len: float) -> tuple:
    """``(cx, cy, keepout rect)`` of the chip, body along y, NC end down."""
    (L, W), (cl, cw) = board, clearance
    where = {"corner": (L - cw / 2.0, W - cl / 2.0), "edge": (L / 2.0, W - cl / 2.0),
             "end": (L / 2.0, W - cl / 2.0), "centre": (L / 2.0, W / 2.0)}
    if position not in where:
        msg = f"position must be one of {list(where)}, got {position!r}"
        raise ValueError(msg)
    kx, ky = where[position]
    cy = ky if position == "centre" else W - 0.5 - land_len / 2.0
    return (round(kx, 4), round(cy, 4),
            _rect(kx - cw / 2.0, ky - cl / 2.0, kx + cw / 2.0, ky + cl / 2.0))


_TEE_LIB = {"L": "Inductor_SMD:L_0402_1005Metric", "C": "Capacitor_SMD:C_0402_1005Metric"}


def _tee_footprints(tee: list[dict], fp: Callable, pad: Callable,
                    cx: float, y_m: float) -> list[str]:
    """The tee's three parts, source → antenna as the catalog lists them, drawn
    antenna side first. Refs keep the 2450AT18A EVB's (L2, L1, C1) where the
    kinds match it, so that part's board is unchanged."""
    src, shunt, ant = tee

    def part(el: dict, ref_l: str, ref_c: str, x: float, y: float, rot: int, pads: list) -> str:
        ref = ref_l if el["kind"] == "L" else ref_c
        return fp(ref, _TEE_LIB[el["kind"]], x, y, rot, pads, el["label"].replace(" ", ""))

    return [
        part(ant, "L2", "C2", round(cx - 1.5, 4), y_m, 0, [
            pad("1", 0.5, 0, 0.6, 0.6, "ANT"), pad("2", -0.5, 0, 0.6, 0.6, "N1")]),
        part(shunt, "L1", "C3", round(cx - 2.0, 4), round(y_m - 1.2, 4), 90, [
            pad("1", 0.5, 0, 0.6, 0.6, "N1"), pad("2", -0.5, 0, 0.6, 0.6, "GND")]),
        part(src, "L3", "C1", round(cx - 3.0, 4), y_m, 0, [
            pad("1", 0.5, 0, 0.6, 0.6, "N1"), pad("2", -0.5, 0, 0.6, 0.6, "RF")]),
    ]


def _catalog_tee(e: ChipAntenna) -> list[dict]:
    """The part's catalog EVB network, source → antenna, when it is the tee
    :func:`emit_chip_antenna_board` draws; a ``ValueError`` naming what the
    catalog records otherwise."""
    from .chip_matching import network_from_catalog
    net = network_from_catalog(e)
    if net is None or net["topology"] != "tee":
        got = "no parseable matching values" if net is None else f"a {net['topology']} network"
        msg = (f"{e.mpn}: the catalog records {got}; only a series-shunt-series tee is "
               "drawn. Pass matching=False for the bare feed")
        raise ValueError(msg)
    return net["elements"]
