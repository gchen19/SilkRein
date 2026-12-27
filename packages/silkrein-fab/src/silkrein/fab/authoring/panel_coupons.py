"""Impedance coupons on a panel rail (SR-2640) — the ``coupons`` key of a panel spec.

:mod:`.impedance_coupon` (SR-2631) draws a TDR coupon as a standalone board. This module
puts the same coupon — the same lanes, pads, reference pours and no-pour rule areas,
drawn by the same :func:`~.impedance_coupon.render_coupon` — into one rail of a panel
:func:`.panelize.panelize` is writing, so the fab measures a coupon cut from the very
panel the boards came on.

The rules, all stated in the result:

* **Which rail.** ``rail`` is ``"bottom"`` (default), ``"top"``, ``"left"`` or
  ``"right"`` (SR-2711; the default is ``"left"`` on a ``left_right`` panel). On a top or
  bottom rail the lanes run along x; on a side rail the whole coupon — lanes, probe
  footprints (their ``(at x y rot)``, never their local pad offsets), reference pours,
  no-pour areas and labels — is rotated 90° so the lanes run along y, and every
  x-rule below reads as the same rule along y. A rail the panel does not have is
  refused at parse.
* **Rail width.** The coupon is ``frame + lanes + frame`` tall (wide, on a side rail) (7.8 mm per
  single-ended lane, 12.9 mm per differential lane, 3 mm frame each side at the default
  probe geometry); the rail needs that plus ``_FEATURE_CLEAR_MM`` above and below, so
  the pours stop short of the rail's cut edges and the break tabs joining it. Only the
  coupon's rail changes: it is the panel's ``rail_mm`` widened to that, unless
  ``coupons.rail_mm`` declares it — then a rail too narrow for the lanes is refused,
  naming the width required. The other rails, and every tooling/fiducial rule, keep
  ``rail_mm``.
* **Where in the rail.** The coupon outline stays inside the rail band and clear — by
  ``_FEATURE_CLEAR_MM`` — of every tooling hole, fiducial mask opening and V-score line
  in that band, and ``min_panel_edge_clearance_mm`` in from the panel's own ends. Streets,
  break tabs and mouse bites live outside the rail bands by construction, so a coupon
  inside the band cannot touch them; :func:`place_on_rail` still checks it.
* **When the line does not fit.** The requested length (default 150 mm) is drawn when
  the widest clear run of the rail holds it. Otherwise ``fit="shorten"`` (default) draws
  the longest whole-millimetre line that fits, provided it is at least ``min_length_mm``
  (default 50 mm), and warns; ``fit="refuse"`` — or a run too short even for
  ``min_length_mm`` — refuses, naming how much more panel width the requested line needs.

The coupon's nets are prefixed ``CPN_`` so they share no identity with any board copy's
nets, and the panel is given a ``.kicad_pro`` (the source board's rules plus one net
class per lane, as the standalone coupon gets) so a 0.15 mm pair gap is graded under its
class and not under KiCad's 0.2 mm built-in. The lanes are re-analysed on the WRITTEN
panel file with ``analyze_impedance``.
"""
from __future__ import annotations

import copy as _copy
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from silkrein.analysis.analysis.impedance import DEFAULT_TOLERANCE_PCT, parse_stackup
from silkrein.core import sexpr
from silkrein.core.inputs import as_number, number
from silkrein.fab.authoring.impedance_coupon import (
    _FRAME_MM,
    _LANE_MARGIN_MM,
    DEFAULT_DRILL_MM,
    DEFAULT_LENGTH_MM,
    DEFAULT_PAD_MM,
    DEFAULT_PROBE_PITCH_MM,
    _lane_geometry,
    _verify,
    coupon_project,
    default_clearance,
    render_coupon,
    resolve_classes,
)
from silkrein.fab.authoring.panel_project import carry_board_classes, copy_rules_file

COUPON_RAILS = ("bottom", "top", "left", "right")
SIDE_RAILS = ("left", "right")
#: rail → its index in ``PanelLayout.rails`` / ``_rail_widths`` (left, top, right, bottom)
RAIL_INDEX = {"left": 0, "top": 1, "right": 2, "bottom": 3}
FIT_RULES = ("shorten", "refuse")
DEFAULT_MIN_LENGTH_MM = 50.0
NET_PREFIX = "CPN_"

#: Coupon outline ↔ tooling-hole copper/drill, fiducial mask opening, V-score line,
#: and the rail's cut edges / break tabs above and below.
_FEATURE_CLEAR_MM = 1.0
_KEYS = frozenset({"classes", "rail", "rail_mm", "length_mm", "fit", "min_length_mm",
                   "probe_pitch_mm", "pad_mm", "drill_mm", "tolerance_pct"})
_EPS = 1e-6


@dataclass
class CouponRailSpec:
    """The validated ``panel["coupons"]`` declaration."""
    classes: list[dict] | None = None
    rail: str = "bottom"
    rail_mm: float | None = None          # declared width of the coupon's rail
    rail_width_mm: float | None = None    # resolved by :func:`prepare`
    length_mm: float = DEFAULT_LENGTH_MM
    fit: str = "shorten"
    min_length_mm: float = DEFAULT_MIN_LENGTH_MM
    probe_pitch_mm: float = DEFAULT_PROBE_PITCH_MM
    pad_mm: float = DEFAULT_PAD_MM
    drill_mm: float = DEFAULT_DRILL_MM
    tolerance_pct: float = DEFAULT_TOLERANCE_PCT

    def to_dict(self) -> dict:
        return {"classes": self.classes, "rail": self.rail, "rail_mm": self.rail_mm,
                "rail_width_mm": self.rail_width_mm, "length_mm": self.length_mm,
                "fit": self.fit, "min_length_mm": self.min_length_mm,
                "probe_pitch_mm": self.probe_pitch_mm, "pad_mm": self.pad_mm,
                "drill_mm": self.drill_mm, "tolerance_pct": self.tolerance_pct}


def _num(raw: dict, key: str, default: float) -> float:
    v = number(as_number(raw.get(key, default)), f"panel.coupons.{key}")
    if v <= 0:
        msg = f"panel.coupons.{key} must be > 0, got {v}"
        raise ValueError(msg)
    return v


def parse_coupon_spec(raw: Any, rail_sides: str) -> CouponRailSpec | None:
    """``panel["coupons"]`` → :class:`CouponRailSpec` (``None`` when absent/false).

    ``True`` means "the classes the project declares, on the bottom rail" — the left
    rail on a ``left_right`` panel, which has no bottom one (SR-2711)."""
    if raw is None or raw is False:
        return None
    if raw is True:
        raw = {}
    if not isinstance(raw, dict):
        msg = f"panel.coupons must be a dict or true, got {type(raw).__name__}"
        raise TypeError(msg)
    unknown = sorted(set(raw) - _KEYS)
    if unknown:
        msg = f"panel.coupons: unknown key(s) {unknown}; known: {sorted(_KEYS)}"
        raise ValueError(msg)
    classes = raw.get("classes")
    if classes is not None and not (isinstance(classes, list)
                                    and all(isinstance(c, dict) for c in classes)):
        msg = "panel.coupons.classes must be a list of class dicts"
        raise ValueError(msg)
    spec = CouponRailSpec(
        classes=[dict(c) for c in classes] if classes else None,
        rail=str(raw.get("rail", "left" if rail_sides == "left_right" else "bottom")),
        rail_mm=_num(raw, "rail_mm", 1.0) if raw.get("rail_mm") is not None else None,
        length_mm=_num(raw, "length_mm", DEFAULT_LENGTH_MM),
        fit=str(raw.get("fit", "shorten")),
        min_length_mm=_num(raw, "min_length_mm", DEFAULT_MIN_LENGTH_MM),
        probe_pitch_mm=_num(raw, "probe_pitch_mm", DEFAULT_PROBE_PITCH_MM),
        pad_mm=_num(raw, "pad_mm", DEFAULT_PAD_MM),
        drill_mm=_num(raw, "drill_mm", DEFAULT_DRILL_MM),
        tolerance_pct=_num(raw, "tolerance_pct", DEFAULT_TOLERANCE_PCT))
    _check(spec, rail_sides)
    return spec


def _check(spec: CouponRailSpec, rail_sides: str) -> None:
    if spec.rail not in COUPON_RAILS:
        msg = f"panel.coupons.rail {spec.rail!r} not in {list(COUPON_RAILS)}"
        raise ValueError(msg)
    pair = "left_right" if spec.rail in SIDE_RAILS else "top_bottom"
    if rail_sides not in (pair, "all"):
        msg = (f"panel.coupons needs a {spec.rail} rail, and rail_sides={rail_sides!r} "
               f"has none; use rail_sides={pair!r} or 'all'")
        raise ValueError(msg)
    if spec.fit not in FIT_RULES:
        msg = f"panel.coupons.fit {spec.fit!r} not in {list(FIT_RULES)}"
        raise ValueError(msg)
    if spec.min_length_mm > spec.length_mm + _EPS:
        msg = (f"panel.coupons.min_length_mm {spec.min_length_mm} exceeds length_mm "
               f"{spec.length_mm}")
        raise ValueError(msg)
    if spec.pad_mm <= spec.drill_mm or spec.probe_pitch_mm < spec.pad_mm + 0.2:
        msg = "panel.coupons: need pad_mm > drill_mm and probe_pitch_mm >= pad_mm + 0.2"
        raise ValueError(msg)


# --- the band: what the lanes need, before the panel is laid out ---------------------
@dataclass
class CouponBand:
    """The resolved classes and the space their lanes need on a rail."""
    classes: list
    notes: list[str]
    height_mm: float          # coupon outline height (frame + lanes + frame)
    overhead_mm: float        # coupon outline width minus the line length


def coupon_band(source: Path, spec: CouponRailSpec) -> CouponBand:
    """Resolve the classes against ``source``'s stackup and size the coupon."""
    stack = parse_stackup(source)
    copper = [layer.name for layer in stack if layer.kind == "copper"]
    if len(copper) < 2:
        msg = (f"panel.coupons: {source.name} has no (stackup) block with two copper "
               f"layers, so there is no substrate to draw a coupon on")
        raise ValueError(msg)
    classes, notes, _src = resolve_classes(source, spec.classes, stack, copper)
    if not classes:
        msg = (f"panel.coupons: {source.name} declares no controlled-impedance class; "
               f"pass coupons.classes=[{{'z0_ohm': 50, 'layer': 'F.Cu'}}, …]")
        raise ValueError(msg)
    ref = 100.0
    geos = [_lane_geometry(c, ref, spec.probe_pitch_mm, spec.pad_mm,
                           default_clearance(source)) for c in classes]
    height = sum(g["height"] for g in geos) + 2 * _FRAME_MM
    overhead = (max(g["span"] for g in geos) - ref + spec.pad_mm
                + 2 * _LANE_MARGIN_MM + 2 * _FRAME_MM)
    return CouponBand(classes=classes, notes=notes, height_mm=round(height, 4),
                      overhead_mm=round(overhead, 4))


def required_rail_mm(band: CouponBand) -> float:
    """The coupon's height plus ``_FEATURE_CLEAR_MM`` above and below, so its pours
    stop short of the rail's cut edges — and of the break tabs that join it."""
    return math.ceil((band.height_mm + 2 * _FEATURE_CLEAR_MM) * 10 - 1e-6) / 10


def fit_rail(panel_rail_mm: float, declared: float | None, band: CouponBand
             ) -> tuple[float, str]:
    """``(width of the coupon's rail, source)``.

    A declared ``coupons.rail_mm`` is used as stated, or refused — naming the width
    required — when the lanes do not fit it. Undeclared, the coupon's rail is the
    panel's ``rail_mm`` widened to what the lanes need; the other rails keep
    ``rail_mm``."""
    need = required_rail_mm(band)
    if declared is not None:
        if declared + _EPS < max(need, panel_rail_mm):
            lanes = ", ".join(f"{c.name} ({c.kind})" for c in band.classes)
            msg = (f"panel.coupons.rail_mm {declared:g} is too narrow: the coupon's "
                   f"lanes [{lanes}] need a {need:g} mm rail (frame {_FRAME_MM:g} mm "
                   f"each side), and the panel's rails are {panel_rail_mm:g} mm. "
                   f"Declare coupons.rail_mm >= {max(need, panel_rail_mm):g}, or omit "
                   f"it to have the rail derived from the lanes.")
            raise ValueError(msg)
        return declared, "declared (coupons.rail_mm)"
    if panel_rail_mm + _EPS >= need:
        return panel_rail_mm, "panel rail_mm (wide enough for the lanes)"
    return need, "derived from the coupon lanes"


def prepare(source: Path, spec):
    """Size the coupon for ``spec.coupons`` and fit the panel's rail to it.

    Returns ``(spec, band, rail_source)``; ``spec`` is a copy whose
    ``coupons.rail_width_mm`` is the coupon rail's width. Raises ``ValueError``
    (nothing written) when a declared ``coupons.rail_mm`` is too narrow."""
    from dataclasses import replace

    band = coupon_band(source, spec.coupons)
    rail, rail_source = fit_rail(spec.rail_mm, spec.coupons.rail_mm, band)
    return replace(spec, coupons=replace(spec.coupons, rail_width_mm=rail)), band, rail_source


# --- placement on the laid-out panel ---------------------------------------------------
def _rail_band(layout, rail: str) -> tuple[float, float]:
    """The rail's extent ACROSS the lanes: y on a top/bottom rail, x on a side rail."""
    rail_l, rail_t, rail_r, rail_b = layout.rails
    pw, ph = layout.panel_size_mm
    return {"top": (0.0, rail_t), "bottom": (ph - rail_b, ph),
            "left": (0.0, rail_l), "right": (pw - rail_r, pw)}[rail]


def _exclusions(layout, band: tuple[float, float], tooling: list[dict],
                fids: list[dict], side: bool = False) -> list[tuple[float, float, str]]:
    """Intervals ALONG the rail (x, or y on a side rail) the coupon must stay out of."""
    a, b = (1, 0) if side else (0, 1)       # (along, across) coordinate index
    y0, y1 = band
    out: list[tuple[float, float, str]] = []
    feats = [(t["at_mm"], t["diameter_mm"] / 2, t["ref"]) for t in tooling]
    feats += [(f["at_mm"], f["mask_mm"] / 2, f["ref"]) for f in fids]
    for p, r, ref in feats:
        x, y = p[a], p[b]
        if y0 - r - _EPS <= y <= y1 + r + _EPS:
            out.append((x - r - _FEATURE_CLEAR_MM, x + r + _FEATURE_CLEAR_MM, ref))
    out += [(x - _FEATURE_CLEAR_MM, x + _FEATURE_CLEAR_MM, "v-score")
            for x in (layout.vscore_y if side else layout.vscore_x)]
    return sorted(out)


def _widest_run(lo: float, hi: float, excl: list[tuple[float, float, str]]
                ) -> tuple[float, float]:
    best, cur = (lo, lo), lo
    for a, b, _ in [*excl, (hi, hi, "end")]:
        if a > cur and min(a, hi) - cur > best[1] - best[0]:
            best = (cur, min(a, hi))
        cur = max(cur, b)
    return best


def choose_length(spec: CouponRailSpec, run_mm: float, overhead: float
                  ) -> tuple[float, str]:
    """The line length the rail takes, and the rule that chose it."""
    fits = run_mm - overhead
    if spec.length_mm <= fits + _EPS:
        return spec.length_mm, "requested length fits the rail"
    short = math.floor(fits + _EPS)
    if spec.fit == "shorten" and short + _EPS >= spec.min_length_mm:
        return float(short), (f"shortened from {spec.length_mm:g} mm: the longest "
                              f"whole-mm line the rail's clear run holds")
    more = math.ceil(spec.length_mm - fits)
    dim, add = (("height", "rows") if spec.rail in SIDE_RAILS else ("width", "columns"))
    why = ("fit='refuse'" if spec.fit == "refuse" else
           f"even the {spec.min_length_mm:g} mm min_length_mm does not fit")
    msg = (f"panel.coupons: the {spec.rail} rail's widest clear run is {run_mm:.1f} mm "
           f"(between tooling holes / fiducials / V-score lines), which holds a "
           f"{max(fits, 0):.1f} mm line; a {spec.length_mm:g} mm line needs {more} mm "
           f"more panel {dim} ({why}). Add {add}, shorten length_mm, or set "
           f"fit='shorten' with a lower min_length_mm.")
    raise ValueError(msg)


def _overlaps(a: tuple[float, float, float, float], b: tuple[float, float, float, float]
              ) -> bool:
    return a[0] < b[2] - _EPS and b[0] < a[2] - _EPS and a[1] < b[3] - _EPS \
        and b[1] < a[3] - _EPS


def _check_clear(rect, layout) -> None:
    """A coupon on a rail must stay ``_FEATURE_CLEAR_MM`` off every street, break
    tab and mouse-bite row (the bites sit inside the tabs)."""
    c = _FEATURE_CLEAR_MM - 1e-3
    rect = (rect[0] - c, rect[1] - c, rect[2] + c, rect[3] + c)
    for s in layout.streets:
        if _overlaps(rect, s.rect):
            msg = f"internal: coupon outline {rect} overlaps street {s.rect}"
            raise AssertionError(msg)
    for t in layout.tabs:
        if _overlaps(rect, t.rect):
            msg = f"internal: coupon outline {rect} overlaps break tab {t.rect}"
            raise AssertionError(msg)


@dataclass
class RailCoupon:
    """A coupon placed on a rail: the blocks to splice in, and its record."""
    blocks: list[str]
    net_lines: list[str]
    lanes: list[dict]
    record: dict


def _rename(node: Any, names: dict[str, str], ids: dict[int, int],
            table: bool, id_name: dict[int, str]) -> None:
    """Coupon nets → panel nets, in the panel's dialect (SR-1931)."""
    if not isinstance(node, list):
        return
    tag = sexpr.tag_of(node)
    if tag == "net" and len(node) >= 2 and isinstance(node[1], int):
        old = node[1]
        if table:
            node[1] = ids[old]
            if len(node) >= 3:
                node[2] = names[str(node[2])]
        else:
            node[:] = [node[0], names[id_name[old]]]
    elif tag == "net_name" and len(node) >= 2:
        node[1] = names.get(str(node[1]), node[1])
    elif tag == "property" and len(node) >= 3 and node[1] == "Reference":
        node[2] = f"{NET_PREFIX}{node[2]}"
    for child in node:
        if isinstance(child, list):
            _rename(child, names, ids, table, id_name)
    if not table:
        node[:] = [c for c in node
                   if not (isinstance(c, list) and sexpr.tag_of(c) == "net_name")]


#: Tags whose first two values are an absolute point (``at`` also carries an angle).
_POINT_TAGS = frozenset({"xy", "start", "end", "mid", "center"})


def _rot(x: float, y: float) -> tuple[float, float]:
    """KiCad's +90° rotation about the origin (y points down): (x, y) → (y, −x).

    It is the transform a footprint's ``(at x y 90)`` applies to its local
    geometry, so a lane running +x ends up running −y (bottom to top)."""
    return y, -x


def _rotate90(node: Any) -> None:
    """Rotate an item's absolute geometry by +90° about the origin, in place (SR-2711).

    A footprint turns by its own ``(at x y rot)`` only — everything inside it is
    footprint-local, and KiCad applies the outer rotation to its pads at load (the
    CLAUDE.md pad-rotation rule: never pre-rotate pad offsets). Points of tracks,
    zone outlines and text anchors are rotated; a text's angle gains 90°."""
    if not isinstance(node, list):
        return
    tag = sexpr.tag_of(node)
    if tag in ("footprint", "gr_text"):
        at = sexpr.first(node, "at")
        x, y = _rot(float(at[1]), float(at[2]))
        rot = (float(at[3]) if len(at) >= 4 else 0.0) + 90.0
        at[1:] = [round(x, 6), round(y, 6), round(rot % 360.0, 6)]
        if tag == "footprint":
            return
    elif tag in _POINT_TAGS and len(node) >= 3:
        node[1], node[2] = (round(v, 6) for v in _rot(float(node[1]), float(node[2])))
    for child in node:
        if isinstance(child, list) and sexpr.tag_of(child) != "at":
            _rotate90(child)


def _rot_rect(rect: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    x0, y0, x1, y1 = rect
    return y0, -x1, y1, -x0


def _splice(text: str, dx: float, dy: float, next_id: int, table: bool,
            rotate: bool = False) -> tuple[list[str], list[str], dict[str, str]]:
    from silkrein.fab.authoring.panelize import _remap_uuids, _translate, dumps

    doc = sexpr.loads(text)
    id_name = {int(n[1]): str(n[2]) for n in doc[1:] if sexpr.tag_of(n) == "net"}
    names = {"": ""} | {nm: f"{NET_PREFIX}{nm}" for nm in id_name.values() if nm}
    ids = {0: 0} | {i: next_id + k for k, i in enumerate(sorted(i for i in id_name if i))}
    net_lines = ([f'\t(net {ids[i]} "{sexpr.escape(names[id_name[i]])}")' for i in sorted(ids) if i]
                 if table else [])
    blocks = []
    for node in doc[1:]:
        tag = sexpr.tag_of(node) if isinstance(node, list) else None
        if tag not in ("footprint", "segment", "zone", "gr_text"):
            continue                       # header, net table, and its own Edge.Cuts
        item = _copy.deepcopy(node)
        _remap_uuids(item, "coupon")
        _rename(item, names, ids, table, id_name)
        if rotate:
            _rotate90(item)
        _translate(item, dx, dy)
        blocks.append(dumps(item, 1))
    return blocks, net_lines, names


def place_on_rail(source: Path, layout, spec: CouponRailSpec, band: CouponBand, *,
                  tooling: list[dict], fids: list[dict], next_net_id: int,
                  net_table: bool, edge_clearance_mm: float, rail_source: str
                  ) -> RailCoupon:
    """Draw the coupon into the chosen rail of ``layout``.

    On a side rail (SR-2711) the run is measured along y and the rendered coupon is
    rotated 90° before it is moved into the rail, so its lanes run along y."""
    side = spec.rail in SIDE_RAILS
    pw, ph = layout.panel_size_mm
    along = ph if side else pw
    band_c = _rail_band(layout, spec.rail)
    excl = _exclusions(layout, band_c, tooling, fids, side)
    lo, hi = _widest_run(edge_clearance_mm, along - edge_clearance_mm, excl)
    length, rule = choose_length(spec, hi - lo, band.overhead_mm)
    text, lanes, board = render_coupon(
        source, band.classes, length_mm=length, probe_pitch_mm=spec.probe_pitch_mm,
        pad_mm=spec.pad_mm, drill_mm=spec.drill_mm, clearance_mm=default_clearance(source))
    w, h = board["size_mm"]                 # w along the lanes, h across them
    a0 = round(lo + (hi - lo - w) / 2, 4)
    c0 = round(band_c[0] + (band_c[1] - band_c[0] - h) / 2, 4)
    x0, y0, rw, rh = (c0, a0, h, w) if side else (a0, c0, w, h)
    rect = (x0, y0, round(x0 + rw, 4), round(y0 + rh, 4))
    _check_clear(rect, layout)
    ox, oy = _coupon_origin(text)
    if side:                                # the rotated outline's top-left corner
        ox, oy = _rot_rect((ox, oy, ox + w, oy + h))[:2]
    blocks, net_lines, names = _splice(text, x0 - ox, y0 - oy, next_net_id, net_table,
                                       rotate=side)
    for lane in lanes:
        lane["nets"] = [names[n] for n in lane["nets"]]
        a, b, c, d = _rot_rect(lane["rect"]) if side else lane["rect"]
        lane["rect"] = (a + x0 - ox, b + y0 - oy, c + x0 - ox, d + y0 - oy)
    axis = "y" if side else "x"
    record = {
        "placed_on_panel_rail": True, "rail": spec.rail,
        "rail_mm": layout.rails[RAIL_INDEX[spec.rail]],
        "rail_mm_source": rail_source, "required_rail_mm": required_rail_mm(band),
        "outline_mm": list(rect), f"rail_band_{'x' if side else 'y'}_mm": list(band_c),
        "clear_run_mm": [round(lo, 4), round(hi, 4)],
        "kept_clear_of": [{"ref": ref, f"{axis}_mm": [round(a, 3), round(b, 3)]}
                          for a, b, ref in excl],
        "requested_length_mm": spec.length_mm, "length_mm": length, "length_rule": rule,
        "spec": spec.to_dict(), "board": board, "nets": sorted(n for n in names.values()
                                                               if n),
    }
    if side:
        record["lane_axis"] = "y"
        record["rotation_deg"] = 90.0
    return RailCoupon(blocks=blocks, net_lines=net_lines, lanes=lanes, record=record)


def _coupon_origin(text: str) -> tuple[float, float]:
    doc = sexpr.loads(text)
    for node in doc[1:]:
        if sexpr.tag_of(node) == "gr_rect" and sexpr.value_of(node, "layer") == "Edge.Cuts":
            start = sexpr.first(node, "start")
            return float(start[1]), float(start[2])
    msg = "internal: the rendered coupon has no Edge.Cuts outline"
    raise AssertionError(msg)


# --- after the panel is written --------------------------------------------------------
def finish(panel: Path, source: Path, coupon: RailCoupon, spec: CouponRailSpec,
           band: CouponBand, board_count: int = 1) -> dict:
    """Write the panel's project and re-analyse the lanes on the panel file.

    The project holds the lanes' classes AND the ``board_count`` copies' own
    (SR-2712): the source's patterns re-keyed to each copy's ``<net>_<k>`` names.
    """
    project, pnotes = coupon_project(source, coupon.lanes, panel.stem)
    carry_board_classes(project, source, board_count)
    panel.with_suffix(".kicad_pro").write_text(json.dumps(project, indent=2) + "\n")
    copy_rules_file(source, panel)
    rows, warns = [], [*band.notes, *pnotes]
    for lane, ver in zip(coupon.lanes, _verify(panel, coupon.lanes, spec.tolerance_pct),
                         strict=True):
        cls = lane["cls"]
        if cls.target_ohm is not None and not ver["within_tolerance"]:
            warns.append(f"coupon {cls.name}: analyses at {ver['analyzed_ohm']} ohm on "
                         f"the panel, {ver['deviation_pct']:+.1f} % from its "
                         f"{cls.target_ohm:g} ohm target")
        warns += [f"coupon {cls.name}: {n}" for n in cls.notes]
        rows.append({"name": cls.name, "kind": cls.kind, "layer": cls.layer,
                     "target_ohm": cls.target_ohm, "target_declared": cls.target_declared,
                     "width_mm": cls.width_mm, "gap_mm": cls.gap_mm,
                     "reference_layers": lane["reference_layers"],
                     "panel_nets": lane["nets"],
                     "lane_rect_mm": [round(v, 3) for v in lane["rect"]], **ver})
    rec = coupon.record
    if rec["length_mm"] < spec.length_mm - _EPS:
        warns.append(f"coupon line drawn {rec['length_mm']:g} mm, not the requested "
                     f"{spec.length_mm:g} mm: {rec['length_rule']}")
    return {**rec, "classes": rows,
            "all_within_tolerance": all(bool(r["within_tolerance"]) for r in rows
                                        if r["target_declared"]),
            "panel_project": str(panel.with_suffix(".kicad_pro")),
            "planes_filled": False,
            "planes_note": "the coupon's reference planes are written unfilled; DRC with "
                           "refill (or export_fab_package) fills them",
            "warnings": warns}


__all__ = ["COUPON_RAILS", "DEFAULT_MIN_LENGTH_MM", "FIT_RULES", "NET_PREFIX", "RAIL_INDEX",
           "SIDE_RAILS", "CouponBand", "CouponRailSpec", "RailCoupon", "choose_length",
           "coupon_band", "finish", "fit_rail", "parse_coupon_spec", "place_on_rail",
           "prepare", "required_rail_mm"]
