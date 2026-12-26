"""#689 — the tracks, arcs and vias of a written board against the fab's floors.

``validate_against_fab(routed_pcb=…)`` read ``segment`` widths and via drills
only, so a 0.32 mm via on a 0.3 mm drill and a 0.05 mm arc track passed. This
scan holds every board-level ``segment``, ``arc`` and ``via`` to the profile:

* **error** — what the fab does not make: every size is held to the published
  figure where the profile records one, else to the value a build emits.
* **warning** — what the fab makes and KiCad's DRC refuses under the rules a
  build on this profile emits, which are stricter for some sizes (JLC: 0.127 mm
  track, 0.30 mm drill, 0.13 mm ring).
* **not_checked** — distances between items, and pad rings. They need net-aware
  geometry over every pad shape and zone fill, which is KiCad's DRC; the entries
  name the tool.
"""
from __future__ import annotations

from .. import sexpr
from .board_spec_model import BoardSpec
from .board_spec_rules import board_design_rules, hdi_design_rules
from .board_spec_validate import _violation
from .fab_capabilities import fab_floor

_EPS = 1e-6          # KiCad stores nanometres
_WHY = ("this scan reads sizes, not distances; run KiCad's DRC with the project's {key} "
        "at {minimum:g} mm or more")


def _mm(node, tag: str) -> float | None:
    try:
        return float(sexpr.value_of(node, tag))
    except (TypeError, ValueError):
        return None


def _at(node, tag: str) -> list[float]:
    got = sexpr.first(node, tag) or []
    return [float(v) for v in got[1:3]]


def _item(rule: str, requested: float, minimum: float, node, tag: str) -> dict:
    """A ``_violation`` that also says where the item is."""
    v = _violation(rule, round(requested, 4), minimum, "error")
    v["at"] = _at(node, tag)
    if len(v["at"]) == 2:
        v["message"] += f" at ({v['at'][0]:g}, {v['at'][1]:g})"
    return v


def _narrowest(doc, tag: str, rule: str, profile) -> tuple[list[dict], list[dict], int]:
    """``(violations, warnings, how many state no width)`` of the board-level ``tag``
    items: the narrowest under what the fab makes, or, when there is none, the
    narrowest under the rule a build emits."""
    floor = fab_floor(profile, "min_track_width_mm")
    rows = [(_mm(n, "width"), n) for n in doc if sexpr.tag_of(n) == tag]
    known = [(w, n) for w, n in rows if w is not None]
    unread = len(rows) - len(known)
    low = [r for r in known if r[0] < floor - _EPS]
    if not low:
        thin = [w for w, _n in known if w < profile.min_track_width_mm - _EPS]
        return [], [_thin_track(rule, min(thin), len(thin), profile)] if thin else [], unread
    width, node = min(low, key=lambda r: r[0])
    v = _item(rule, width, floor, node, "start")
    v["count"] = len(low)
    if len(low) > 1:
        v["message"] += f", the narrowest of {len(low)}"
    return [v], [], unread


def _thin_track(rule: str, width: float, count: int, profile) -> dict:
    """The advisory for tracks the fab makes and the profile's emitted DRC refuses."""
    minimum = profile.min_track_width_mm
    return {
        "rule": f"{rule} under DRC rule", "severity": "warning",
        "requested": round(width, 4), "minimum": minimum, "count": count,
        "message": (
            f"{count} {rule.removeprefix('routed ')}(s) down to {width:g} mm meet "
            f"{profile.key}'s fab minimum but not the {minimum:g} mm min_track_width a "
            f"project built on that profile gets, so KiCad's DRC reports them there"),
    }


def _via_size(via) -> float | None:
    """The smallest copper diameter the via has on any layer (a padstack may
    state others than ``size``)."""
    sizes = [_mm(via, "size")]
    stack = sexpr.first(via, "padstack") or []
    sizes += [_mm(n, "size") for n in stack if sexpr.tag_of(n) == "layer"]
    return min((s for s in sizes if s is not None), default=None)


def via_floors(profile, *, micro: bool) -> dict[str, float]:
    """``{diameter, drill, ring}`` the fab makes. A microvia on a profile without
    them is held to the drilled-via floors."""
    dia = fab_floor(profile, "min_microvia_diameter_mm")
    drill = fab_floor(profile, "min_microvia_drill_mm")
    if micro and dia is not None and drill is not None:
        return {"diameter": dia, "drill": drill, "ring": (dia - drill) / 2.0}
    return {"diameter": fab_floor(profile, "min_via_diameter_mm"),
            "drill": fab_floor(profile, "min_via_drill_mm"),
            "ring": fab_floor(profile, "min_annular_ring_mm")}


def _drc_rules(profile) -> dict[str, float]:
    """The ``.kicad_pro`` rules a build on ``profile`` emits."""
    board = BoardSpec(layers=profile.supported_layers[0], fab_profile=profile.key)
    return {**board_design_rules(board), **(hdi_design_rules(board) or {})}


def _drc_warning(size: float, drill: float, count: int, rules: dict, profile) -> dict | None:
    """The advisory for vias the fab makes and the profile's emitted DRC refuses."""
    ring = (size - drill) / 2.0
    under = [f"{key} {rules[key]:g}" for key, got in (
        ("min_via_diameter", size), ("min_through_hole_diameter", drill),
        ("min_via_annular_width", ring)) if got < rules[key] - _EPS]
    if not under:
        return None
    return {
        "rule": "via under DRC rule", "severity": "warning",
        "requested": f"{size:g}/{drill:g}", "minimum": under, "count": count,
        "message": (
            f"{count} via(s) of {size:g} mm on a {drill:g} mm drill (ring {ring:g} mm) "
            f"meet {profile.key}'s fab floors but not the rules a project built on that "
            f"profile gets ({', '.join(under)} mm), so KiCad's DRC reports them there"),
    }


def _scan_vias(doc, profile) -> tuple[list[dict], list[dict], int]:
    out: list[dict] = []
    accepted: dict[tuple[float, float], int] = {}
    unread = 0
    for via in (n for n in doc if sexpr.tag_of(n) == "via"):
        size, drill = _via_size(via), _mm(via, "drill")
        micro = any(str(t) == "micro" for t in via[1:] if not isinstance(t, list))
        floors = via_floors(profile, micro=micro)
        got = {"diameter": size, "drill": drill,
               "ring": None if size is None or drill is None else (size - drill) / 2.0}
        unread += got["ring"] is None
        bad = [_item(rule, got[k], round(floors[k], 4), via, "at") for k, rule in (
                   ("diameter", "routed via diameter"), ("drill", "routed via drill"),
                   ("ring", "routed via annular ring"))
               if got[k] is not None and got[k] < floors[k] - _EPS]
        out += bad
        if not bad and not micro and got["ring"] is not None:
            accepted[size, drill] = accepted.get((size, drill), 0) + 1
    rules = _drc_rules(profile)
    warnings = [_drc_warning(s, d, n, rules, profile) for (s, d), n in sorted(accepted.items())]
    return out, [w for w in warnings if w], unread


def _not_checked(profile, unread: int) -> list[dict]:
    rows = [{"rule": rule, "minimum": minimum, "tool": "verify",
             "why": _WHY.format(key=key, minimum=minimum)}
            for rule, key, minimum in (
                ("clearance", "min_clearance", profile.min_clearance_mm),
                ("hole to hole", "min_hole_to_hole", profile.board_hole_to_hole_mm),
                ("hole clearance", "min_hole_clearance", profile.min_hole_clearance_mm))]
    rows.append({"rule": "pad annular ring",
                 "minimum": profile.min_pth_annular_ring_mm or profile.min_annular_ring_mm,
                 "tool": "verify", "why": "only the rings of vias are read here"})
    if unread:
        rows.append({"rule": "track and via sizes", "count": unread, "tool": "verify",
                     "why": f"{unread} track(s) or via(s) state no width, size or drill"})
    return rows


def scan_copper(doc, profile) -> dict:
    """``{violations, warnings, not_checked}`` for a parsed ``.kicad_pcb``.

    A too-thin track is one item for the narrowest (``count`` says how many);
    a via gives one item per floor it misses."""
    tracks, thin, no_width = _narrowest(doc, "segment", "routed trace", profile)
    arcs, thin_arcs, arc_no_width = _narrowest(doc, "arc", "routed arc", profile)
    vias, warnings, via_unread = _scan_vias(doc, profile)
    return {"violations": tracks + arcs + vias, "warnings": thin + thin_arcs + warnings,
            "not_checked": _not_checked(profile, no_width + arc_no_width + via_unread)}
