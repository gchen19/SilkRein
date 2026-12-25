"""SR-2565 — fit the derived net classes to the board's fab profile and its pads.

The name-classified templates (``Power`` / ``Ground`` / ``HighCurrent_Power`` /
``DiffPair_USB`` / ``DiffPair``, :mod:`..analysis.layout_rules_classes`) are
fixed numbers picked for JLCPCB's standard process, whose ``Default`` class is
0.15 mm clearance / 0.20 mm track / 0.60/0.30 mm via. Only ``Default`` followed
the board's fab profile, so on ``jlcpcb_hdi_6layer`` (Default 0.10 / 0.10 /
0.30/0.15) the supply classes kept 0.15 mm clearance, 0.30-0.40 mm tracks and
0.60 mm vias — wider than a 0.25 mm BGA ball, and a clearance a fanout legal in
Default broke against its neighbour.

Two halves:

* :func:`scale_classes_to_fab` — each template field is held at the ratio it
  has to the standard ``Default`` (``Power`` clearance = Default clearance,
  ``Ground`` track = 2 x Default track, ...) and the ratio is applied to the
  board's own resolved Default. Scaling only ever SHRINKS a class (ratio < 1):
  every standard profile has the template baseline as its Default, so those
  builds are byte-identical, and a board that overrides to a coarser Default
  keeps its templates. Diff-pair width / gap are impedance geometry (SR-2641) and
  ``HighCurrent_Power``'s track and via are a current proxy, so neither scales;
  a net with a declared ``current_a`` has its own ampacity class either way.
* :func:`netclass_pad_conflicts` — whatever the classes end up as, name every
  (class, part) where the class track is wider than a pad of that part on one
  of the class's nets, or the class clearance is more than half the gap from
  that pad to its nearest neighbour pad. Geometry is the footprint's own
  (``FOOTPRINT_CATALOG``, local coordinates), so it needs no placement.
"""
from __future__ import annotations

import math

# Template classes the scaling applies to, and which of their fields scale.
_SCALED_FIELDS: dict[str, tuple[str, ...]] = {
    "Power": ("clearance", "track_width", "via_diameter", "via_drill"),
    "Ground": ("clearance", "track_width", "via_diameter", "via_drill"),
    "DiffPair_USB": ("clearance", "via_diameter", "via_drill"),
    "DiffPair": ("clearance", "via_diameter", "via_drill"),
    "HighCurrent_Power": ("clearance",),
}

# class field -> the resolved-design-rules attribute it is scaled against.
_DR_ATTR = {
    "clearance": "default_clearance_mm",
    "track_width": "default_track_width_mm",
    "via_diameter": "default_via_diameter_mm",
    "via_drill": "default_via_drill_mm",
}

_EPS = 1e-9


def _fab_ratios(dr) -> dict[str, float]:
    """Per field, the board's Default over the template baseline Default, capped
    at 1 (never widen)."""
    from silkrein.analysis.analysis.layout_rules_classes import default_class_template
    base = default_class_template()
    out: dict[str, float] = {}
    for field, attr in _DR_ATTR.items():
        have = getattr(dr, attr, None)
        ref = getattr(base, field)
        if have is None or ref <= 0:
            continue
        out[field] = min(1.0, float(have) / float(ref))
    return out


def _scaled_fields(name: str) -> tuple[str, ...]:
    """The fields that scale; a declared pair's own class (#702, ``DiffPair_<P>_<N>``)
    is a copy of the pair template and scales as it does."""
    own = "DiffPair" if name.startswith("DiffPair_") else name
    return _SCALED_FIELDS.get(name) or _SCALED_FIELDS.get(own, ())


def scale_classes_to_fab(classes: list[dict], dr, *, source: str = "") -> list[dict]:
    """Scale the template classes in ``classes`` (``.kicad_pro`` dicts) IN PLACE
    to the board's resolved Default ``dr``, never below that Default; one
    record per changed field: ``{netclass, field, template, scaled_to, ratio,
    source}``. Runs BEFORE the SR-1895 floor clamp, which still guards the result."""
    ratios = _fab_ratios(dr)
    records: list[dict] = []
    for cls in classes:
        for field in _scaled_fields(str(cls.get("name"))):
            ratio = ratios.get(field, 1.0)
            have = cls.get(field)
            if have is None or ratio >= 1.0 - _EPS:
                continue
            # never below the board's own Default, which already sits on the
            # fab floors: a template smaller than the standard Default (the
            # 0.45/0.20 pair via) lands on the Default, not under a floor.
            to = round(max(float(have) * ratio, float(getattr(dr, _DR_ATTR[field]))), 4)
            if to >= float(have) - _EPS:
                continue
            cls[field] = to
            records.append({"netclass": cls.get("name"), "field": field,
                            "template": float(have), "scaled_to": to,
                            "ratio": round(ratio, 4), "source": source})
    return records


def netclass_scaling_warnings(records: list[dict]) -> list[str]:
    """One line naming every class the fab scaling moved (the per-field detail
    is in the records)."""
    if not records:
        return []
    names = sorted({str(r["netclass"]) for r in records})
    src = records[0].get("source")
    where = f" ({src})" if src else ""
    return [(f"net classes {', '.join(names)} were scaled to the board's Default "
             f"geometry{where}: see netclass_fab_scaling")]


# --- (class, part) pairs whose class cannot leave the part's pads ----------

def _pad_rects(entry: dict) -> list[tuple[str, float, float, float, float]]:
    """``(num, x0, y0, x1, y1)`` per pad of a catalog entry, footprint-local; a
    pad rotated 90/270 inside the footprint has its size swapped. A pad with a
    drill offset is boxed on its copper (SR-3531); a custom pad is the box of
    its anchor and primitives (#192)."""
    from silkrein.parts.authoring.pcb.pad_offsets import copper_pads, pad_angle
    out = []
    for num, (px, py), (w0, h0) in copper_pads(entry):
        ang = pad_angle(entry, num)
        pw, ph = w0, h0
        try:
            if round(float(ang or 0.0)) % 180 == 90:
                pw, ph = h0, w0
        except (TypeError, ValueError):
            pass
        out.append((str(num), px - pw / 2, py - ph / 2, px + pw / 2, py + ph / 2))
    return out


def _pad_fit(rects, num: str, same_net: set) -> tuple[float, float] | None:
    """(narrowest dimension of pad ``num``, edge gap to the nearest pad on a
    DIFFERENT net), the smallest over same-numbered pads; ``None`` for an
    unknown pad. A pad sharing the net (a USB-C GND pair drawn as two
    overlapping numbers) is not a neighbour; an overlap of two nets is a short,
    not a clearance, and is left to DRC."""
    dim = gap = math.inf
    for n, x0, y0, x1, y1 in rects:
        if n != num:
            continue
        dim = min(dim, x1 - x0, y1 - y0)
        for onum, a0, b0, a1, b1 in rects:
            if onum == num or onum in same_net:
                continue
            d = math.hypot(max(0.0, a0 - x1, x0 - a1), max(0.0, b0 - y1, y0 - b1))
            if d > _EPS:
                gap = min(gap, d)
    return None if not math.isfinite(dim) else (dim, gap)


def _net_pads(circuit) -> dict[tuple[str, str], set]:
    """(ref, net name) -> that part's pad numbers on the net."""
    out: dict[tuple[str, str], set] = {}
    for net in getattr(circuit, "nets", ()) or ():
        for ref, pad in getattr(net, "nodes", ()) or ():
            out.setdefault((ref, net.name), set()).add(str(pad))
    return out


def _record_conflict(hits: dict, cname, part, pad: str, track: float,
                     clear: float, dim: float, gap: float) -> None:
    wide = track > dim + _EPS
    tight = math.isfinite(gap) and clear > gap / 2.0 + _EPS
    if not (wide or tight):
        return
    rec = hits.setdefault((str(cname), part.ref), {
        "netclass": cname, "ref": part.ref, "footprint": part.footprint,
        "pads": [], "track_width": track, "clearance": clear,
        "pad_min_mm": math.inf, "pad_gap_mm": None,
        "track_wider_than_pad": False, "clearance_over_half_gap": False})
    rec["pads"].append(pad)
    rec["pad_min_mm"] = round(min(rec["pad_min_mm"], dim), 4)
    if math.isfinite(gap):
        rec["pad_gap_mm"] = round(gap if rec["pad_gap_mm"] is None
                                  else min(rec["pad_gap_mm"], gap), 4)
    rec["track_wider_than_pad"] |= wide
    rec["clearance_over_half_gap"] |= tight


def netclass_pad_conflicts(circuit, net_settings: dict | None, *,
                           skip_classes: set | frozenset = frozenset()) -> list[dict]:
    """Every (class, part) where a net of the class lands on a pad the class
    cannot legally leave: ``track_width`` wider than the pad's narrow side, or
    ``clearance`` more than half the gap to the nearest other-net pad.

    Records: ``{netclass, ref, footprint, pads, track_width, clearance,
    pad_min_mm, pad_gap_mm, track_wider_than_pad, clearance_over_half_gap}``.
    Nets assigned by literal pattern only (that is how the emitter assigns
    them); a footprint absent from the catalog is skipped.
    """
    if not net_settings:
        return []
    from .pcb_writer import FOOTPRINT_CATALOG
    classes = {c.get("name"): c for c in net_settings.get("classes") or ()}
    net_class = {p.get("pattern"): p.get("netclass")
                 for p in net_settings.get("netclass_patterns") or ()}
    parts = {p.ref: p for p in getattr(circuit, "parts", ()) or ()}
    net_pads = _net_pads(circuit)
    rects: dict[str, list] = {}
    hits: dict[tuple[str, str], dict] = {}
    for (ref, net_name), pads in net_pads.items():
        cname = net_class.get(net_name)
        cls = classes.get(cname)
        part = parts.get(ref)
        if cls is None or cname in skip_classes or part is None:
            continue
        entry = FOOTPRINT_CATALOG.get(part.footprint)
        if not entry:
            continue
        if part.footprint not in rects:
            rects[part.footprint] = _pad_rects(entry)
        for pad in sorted(pads):
            fit = _pad_fit(rects[part.footprint], pad, pads)
            if fit is not None:
                _record_conflict(hits, cname, part, pad,
                                 float(cls.get("track_width") or 0.0),
                                 float(cls.get("clearance") or 0.0), *fit)
    return list(hits.values())


def pad_conflict_warnings(conflicts: list[dict]) -> list[str]:
    """One line per (class, part) conflict."""
    lines = []
    for c in conflicts:
        why = []
        if c["track_wider_than_pad"]:
            why.append(f"track {c['track_width']:g} mm > pad {c['pad_min_mm']:g} mm")
        if c["clearance_over_half_gap"]:
            why.append(f"clearance {c['clearance']:g} mm > half the "
                       f"{c['pad_gap_mm']:g} mm pad gap")
        lines.append(
            f"net class {c['netclass']!r} cannot leave {c['ref']}'s pads "
            f"{', '.join(c['pads'])} at class geometry ({'; '.join(why)}); "
            f"route a neck-down there or tighten the class")
    return lines


# --- result plumbing --------------------------------------------------------

def netclass_fit_report(circuit, net_settings: dict | None,
                        scaling: list[dict], diff_pairs: list[dict] = (),
                        pair_overrides: list[dict] = ()) -> dict:
    """``{"scaling", "pad_conflicts", "diff_pairs", "current_warnings"}`` for one
    build (``diff_pairs`` is SR-2641's solved differential classes, passed through;
    the last is :func:`.declared_current.declared_current_warnings`, #685). Impedance
    classes (``Z<ohm>_<net>``) are left out of the pad check: their width is a
    solved Z0 and the SR-546 neck in the ``.kicad_dru`` already narrows them at
    the pad."""
    import re

    from .declared_current import declared_current_warnings
    imp = {c.get("name") for c in (net_settings or {}).get("classes") or ()
           if re.match(r"Z\d", str(c.get("name", "")))}
    return {"scaling": list(scaling), "diff_pairs": list(diff_pairs),
            "current_warnings": declared_current_warnings(
                circuit, net_settings, pair_overrides),
            "pad_conflicts": netclass_pad_conflicts(circuit, net_settings,
                                                    skip_classes=imp)}


def note_netclass_fit(pcb_result: dict, fit: dict | None) -> None:
    """File ``fit`` on ``pcb_result`` as ``netclass_fab_scaling`` /
    ``netclass_pad_conflicts`` / ``diff_pair_impedance`` plus their warnings.
    An empty part adds nothing, so an unaffected build's result is unchanged."""
    if not fit:
        return
    lines: list[str] = []
    if fit.get("scaling"):
        pcb_result["netclass_fab_scaling"] = list(fit["scaling"])
        lines += netclass_scaling_warnings(fit["scaling"])
    if fit.get("pad_conflicts"):
        pcb_result["netclass_pad_conflicts"] = list(fit["pad_conflicts"])
        lines += pad_conflict_warnings(fit["pad_conflicts"])
    if fit.get("diff_pairs"):
        from silkrein.core.authoring.diff_pair_impedance import diff_pair_warnings
        pcb_result["diff_pair_impedance"] = list(fit["diff_pairs"])
        lines += diff_pair_warnings(fit["diff_pairs"])
    lines += fit.get("current_warnings") or []
    if lines:
        pcb_result["warnings"] = list(pcb_result.get("warnings") or []) + lines


def hoist_netclass_reports(result: dict, pcb_result: dict) -> None:
    """Carry the net-class records (SR-1895 clamps, SR-2565 fab scaling and pad
    conflicts) from ``build_pcb``'s result to the project result, when present."""
    for key in ("netclass_fab_clamps", "netclass_fab_scaling", "netclass_pad_conflicts",
                "diff_pair_impedance"):
        if key in pcb_result:
            result[key] = pcb_result[key]
