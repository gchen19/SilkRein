"""Typed routing intent (#142, epic #140): what a board needs, not how to route it.

An agent states routing intent as data — net classes, differential pairs,
length-match groups, corridor and keep-out polygons, a net-order hint,
objective weights and protected nets — and a compiler per router turns it into
what that router reads (:mod:`.intent_dsn` for Freerouting's Specctra DSN,
:mod:`.intent_kicad_pro` for the KiCad net classes Trouting, KRT and KiCad's
own DSN export read, :mod:`.intent_krt` for KRT soft-cost fields). The LLM
never emits geometry beyond the polygons it names here.

Every compiler returns ``(compiled, intent_ignored)``. ``intent_ignored`` names
each field the target cannot express, with the reason. A field is never
dropped silently.

Units are millimetres. Coordinates are board coordinates (KiCad's: y grows
down). Layer names are KiCad copper layer names (``F.Cu``, ``In1.Cu``,
``B.Cu``); ``"*"`` means every copper layer.

:func:`validate_intent` takes the JSON form (a dict, or a JSON string) and
returns ``(intent, errors)``: on any error ``intent`` is ``None`` and every
error is a dict ``{path, code, message}``. An unknown key is an error, never
ignored. :meth:`RoutingIntent.to_dict` / :func:`intent_from_dict` round-trip
through JSON: ``validate_intent(json.dumps(i.to_dict()))[0] == i``.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass
from typing import Any

from .dials import RunDials, parse_dials

SCHEMA_VERSION = 1

# A KiCad copper layer name, or "*" for every copper layer.
_LAYER_RE = re.compile(r"^(F\.Cu|B\.Cu|In\d{1,2}\.Cu|\*)$")


@dataclass(frozen=True)
class NetClassIntent:
    """Routing geometry for a set of nets.

    ``nets`` are exact net names; ``patterns`` are KiCad-style ``*`` / ``?``
    wildcards matched against the board's net names. ``priority`` is ROUTING
    priority: a higher number routes earlier (it feeds the net-order hint of a
    router that takes one). ``preferred_layers`` is a preference unless
    ``restrict_layers`` is true, which makes it the only layers the class may
    use."""

    name: str
    nets: tuple[str, ...] = ()
    patterns: tuple[str, ...] = ()
    track_width_mm: float | None = None
    clearance_mm: float | None = None
    via_diameter_mm: float | None = None
    via_drill_mm: float | None = None
    preferred_layers: tuple[str, ...] = ()
    restrict_layers: bool = False
    priority: int = 0


@dataclass(frozen=True)
class DiffPairIntent:
    """A differential pair: ``p`` / ``n`` net names, trace ``width_mm`` and
    edge-to-edge ``gap_mm``."""

    p: str
    n: str
    name: str | None = None
    width_mm: float | None = None
    gap_mm: float | None = None


@dataclass(frozen=True)
class LengthMatchGroup:
    """Nets whose routed lengths must agree: to ``target_mm`` (each net) within
    ``tolerance_mm``, or, with no target, with each other within
    ``tolerance_mm``."""

    name: str
    nets: tuple[str, ...]
    target_mm: float | None = None
    tolerance_mm: float | None = None


@dataclass(frozen=True)
class RegionIntent:
    """A corridor or keep-out polygon on one copper layer (``"*"`` = all).

    A **corridor** is where ``nets`` should run: soft, it makes the region
    cheap for them and costly for every other net (``cost`` is the
    mm-equivalent charge per mm of path for the others); hard, it is the only
    place they may run. A **keep-out** is where ``nets`` (empty = every net)
    must not run: hard, a wall; soft, a ``cost`` per mm of path inside it.
    ``cost`` belongs to a soft region only (default 1.0)."""

    name: str
    layer: str
    polygon_mm: tuple[tuple[float, float], ...]
    hard: bool = False
    cost: float | None = None
    nets: tuple[str, ...] = ()

    @property
    def soft_cost(self) -> float:
        """The soft region's cost, with its default."""
        return 1.0 if self.cost is None else float(self.cost)


@dataclass(frozen=True)
class ObjectiveWeights:
    """Relative weights of the routing objective's terms (1.0 = the router's
    own default balance). ``bends`` left out says nothing about bends: the router
    keeps its own price of a corner whatever the other two are (#655)."""

    vias: float = 1.0
    length: float = 1.0
    bends: float | None = None


@dataclass(frozen=True)
class RoutingIntent:
    """The whole intent. Every field is optional; an empty intent is valid and
    compiles to nothing."""

    version: int = SCHEMA_VERSION
    net_classes: tuple[NetClassIntent, ...] = ()
    diff_pairs: tuple[DiffPairIntent, ...] = ()
    length_match: tuple[LengthMatchGroup, ...] = ()
    corridors: tuple[RegionIntent, ...] = ()
    keepouts: tuple[RegionIntent, ...] = ()
    net_order: tuple[str, ...] = ()
    objective: ObjectiveWeights | None = None
    protected_nets: tuple[str, ...] = ()
    dials: RunDials | None = None

    def to_dict(self) -> dict:
        """The JSON form (tuples become lists)."""
        return json.loads(json.dumps(asdict(self)))

    def to_json(self, **kw) -> str:
        """``json.dumps`` of :meth:`to_dict`."""
        return json.dumps(self.to_dict(), **kw)

    def is_empty(self) -> bool:
        """True when nothing would be compiled."""
        return not (self.net_classes or self.diff_pairs or self.length_match
                    or self.corridors or self.keepouts or self.net_order
                    or self.objective is not None or self.protected_nets
                    or self.dials is not None)


def ignored(field_path: str, target: str, reason: str) -> dict:
    """One ``intent_ignored`` entry: the field, the target that could not
    express it, and why."""
    return {"field": field_path, "target": target, "reason": reason}


# --- validation ---------------------------------------------------------------

_TOP_KEYS = {"version", "net_classes", "diff_pairs", "length_match", "corridors",
             "keepouts", "net_order", "objective", "protected_nets", "dials"}
_CLASS_KEYS = {"name", "nets", "patterns", "track_width_mm", "clearance_mm",
               "via_diameter_mm", "via_drill_mm", "preferred_layers",
               "restrict_layers", "priority"}
_PAIR_KEYS = {"p", "n", "name", "width_mm", "gap_mm"}
_GROUP_KEYS = {"name", "nets", "target_mm", "tolerance_mm"}
_REGION_KEYS = {"name", "layer", "polygon_mm", "hard", "cost", "nets"}
_OBJECTIVE_KEYS = {"vias", "length", "bends"}


class _Errors:
    """Collects ``{path, code, message}`` errors."""

    def __init__(self) -> None:
        self.items: list[dict] = []

    def add(self, path: str, code: str, message: str) -> None:
        self.items.append({"path": path, "code": code, "message": message})

    def keys(self, obj: Any, allowed: set[str], path: str) -> bool:
        if not isinstance(obj, dict):
            self.add(path, "not_an_object", "expected a JSON object")
            return False
        for k in sorted(set(obj) - allowed):
            self.add(f"{path}.{k}" if path else k, "unknown_field",
                     f"unknown field {k!r}; allowed: {sorted(allowed)}")
        return True

    def string(self, obj: dict, key: str, path: str, *, required: bool) -> str | None:
        v = obj.get(key)
        if v is None:
            if required:
                self.add(f"{path}.{key}", "required", f"{key!r} is required")
            return None
        if not isinstance(v, str) or not v.strip():
            self.add(f"{path}.{key}", "not_a_string", "expected a non-empty string")
            return None
        return v

    def strings(self, obj: dict, key: str, path: str) -> tuple[str, ...]:
        v = obj.get(key)
        if v is None:
            return ()
        if not isinstance(v, list):
            self.add(f"{path}.{key}" if path else key, "not_a_list",
                     "expected a list of strings")
            return ()
        out: list[str] = []
        for i, s in enumerate(v):
            if not isinstance(s, str) or not s.strip():
                self.add(f"{path}.{key}[{i}]" if path else f"{key}[{i}]",
                         "not_a_string", "expected a non-empty string")
            else:
                out.append(s)
        return tuple(out)

    def number(self, obj: dict, key: str, path: str, *, positive: bool = True,
               allow_zero: bool = False) -> float | None:
        v = obj.get(key)
        if v is None:
            return None
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
            self.add(f"{path}.{key}", "not_a_number", "expected a finite number")
            return None
        if positive and (v < 0 or (v == 0 and not allow_zero)):
            self.add(f"{path}.{key}", "not_positive",
                     f"expected a {'non-negative' if allow_zero else 'positive'} number")
            return None
        return float(v)

    def boolean(self, obj: dict, key: str, path: str) -> bool:
        v = obj.get(key, False)
        if not isinstance(v, bool):
            self.add(f"{path}.{key}", "not_a_bool", "expected true or false")
            return False
        return v

    def layers(self, names: tuple[str, ...], path: str) -> None:
        for i, lay in enumerate(names):
            if not _LAYER_RE.match(lay):
                self.add(f"{path}[{i}]", "bad_layer",
                         f"{lay!r} is not a copper layer (F.Cu, In<n>.Cu, B.Cu or '*')")


def _check_unique(errs: _Errors, names: list[str | None], path: str, what: str) -> None:
    seen: set[str] = set()
    for i, n in enumerate(names):
        if n is None:
            continue
        if n in seen:
            errs.add(f"{path}[{i}]", "duplicate", f"duplicate {what} {n!r}")
        seen.add(n)


def _net_class(errs: _Errors, obj: Any, path: str) -> NetClassIntent | None:
    if not errs.keys(obj, _CLASS_KEYS, path):
        return None
    name = errs.string(obj, "name", path, required=True)
    nets = errs.strings(obj, "nets", path)
    patterns = errs.strings(obj, "patterns", path)
    if not nets and not patterns:
        errs.add(f"{path}.nets", "empty_class", "a net class needs nets or patterns")
    width = errs.number(obj, "track_width_mm", path)
    clearance = errs.number(obj, "clearance_mm", path)
    via_d = errs.number(obj, "via_diameter_mm", path)
    via_h = errs.number(obj, "via_drill_mm", path)
    if (via_d is None) != (via_h is None):
        errs.add(f"{path}.via_diameter_mm", "via_incomplete",
                 "give via_diameter_mm and via_drill_mm together")
    elif via_d is not None and via_h is not None and via_h >= via_d:
        errs.add(f"{path}.via_drill_mm", "via_drill_too_big",
                 "via_drill_mm must be smaller than via_diameter_mm")
    layers = errs.strings(obj, "preferred_layers", path)
    errs.layers(layers, f"{path}.preferred_layers")
    restrict = errs.boolean(obj, "restrict_layers", path)
    if restrict and not layers:
        errs.add(f"{path}.restrict_layers", "restrict_without_layers",
                 "restrict_layers needs preferred_layers")
    prio = obj.get("priority", 0)
    if isinstance(prio, bool) or not isinstance(prio, int):
        errs.add(f"{path}.priority", "not_an_int", "expected an integer")
        prio = 0
    if name is None:
        return None
    return NetClassIntent(name=name, nets=nets, patterns=patterns, track_width_mm=width,
                          clearance_mm=clearance, via_diameter_mm=via_d,
                          via_drill_mm=via_h, preferred_layers=layers,
                          restrict_layers=restrict, priority=prio)


def _diff_pair(errs: _Errors, obj: Any, path: str) -> DiffPairIntent | None:
    if not errs.keys(obj, _PAIR_KEYS, path):
        return None
    p = errs.string(obj, "p", path, required=True)
    n = errs.string(obj, "n", path, required=True)
    name = errs.string(obj, "name", path, required=False)
    width = errs.number(obj, "width_mm", path)
    gap = errs.number(obj, "gap_mm", path)
    if p is not None and p == n:
        errs.add(f"{path}.n", "same_net", "p and n must be different nets")
    if p is None or n is None:
        return None
    return DiffPairIntent(p=p, n=n, name=name, width_mm=width, gap_mm=gap)


def _group(errs: _Errors, obj: Any, path: str) -> LengthMatchGroup | None:
    if not errs.keys(obj, _GROUP_KEYS, path):
        return None
    name = errs.string(obj, "name", path, required=True)
    nets = errs.strings(obj, "nets", path)
    target = errs.number(obj, "target_mm", path)
    tol = errs.number(obj, "tolerance_mm", path, allow_zero=True)
    if target is None and len(nets) < 2:
        errs.add(f"{path}.nets", "too_few_nets",
                 "a group with no target_mm needs at least two nets")
    if not nets:
        errs.add(f"{path}.nets", "required", "'nets' is required")
    if target is None and tol is None:
        errs.add(f"{path}.tolerance_mm", "no_constraint",
                 "give target_mm, tolerance_mm, or both")
    if name is None:
        return None
    return LengthMatchGroup(name=name, nets=nets, target_mm=target, tolerance_mm=tol)


def _polygon(errs: _Errors, v: Any, path: str) -> tuple[tuple[float, float], ...]:
    if not isinstance(v, list) or len(v) < 3:
        errs.add(path, "bad_polygon", "expected a list of at least three [x, y] points")
        return ()
    pts: list[tuple[float, float]] = []
    for i, pt in enumerate(v):
        ok = (isinstance(pt, (list, tuple)) and len(pt) == 2
              and all(isinstance(c, (int, float)) and not isinstance(c, bool)
                      and math.isfinite(c) for c in pt))
        if not ok:
            errs.add(f"{path}[{i}]", "bad_point", "expected [x, y] in mm")
            continue
        pts.append((float(pt[0]), float(pt[1])))
    if len(pts) == len(v):
        area2 = sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(pts, pts[1:] + pts[:1], strict=True))
        if abs(area2) < 1e-12:
            errs.add(path, "zero_area", "the polygon has no area")
    return tuple(pts)


def _region(errs: _Errors, obj: Any, path: str, *, corridor: bool) -> RegionIntent | None:
    if not errs.keys(obj, _REGION_KEYS, path):
        return None
    name = errs.string(obj, "name", path, required=True)
    layer = errs.string(obj, "layer", path, required=True)
    if layer is not None:
        errs.layers((layer,), f"{path}.layer")
    poly = _polygon(errs, obj.get("polygon_mm"), f"{path}.polygon_mm")
    hard = errs.boolean(obj, "hard", path)
    cost = errs.number(obj, "cost", path)
    if hard and cost is not None:
        errs.add(f"{path}.cost", "cost_on_hard", "cost belongs to a soft region only")
    nets = errs.strings(obj, "nets", path)
    if corridor and not nets:
        errs.add(f"{path}.nets", "required", "a corridor needs the nets it is for")
    if name is None or layer is None:
        return None
    return RegionIntent(name=name, layer=layer, polygon_mm=poly, hard=hard, cost=cost,
                        nets=nets)


def _objective(errs: _Errors, obj: Any) -> ObjectiveWeights | None:
    if obj is None:
        return None
    if not errs.keys(obj, _OBJECTIVE_KEYS, "objective"):
        return None
    vals = {k: errs.number(obj, k, "objective", allow_zero=True) for k in _OBJECTIVE_KEYS}
    return ObjectiveWeights(**{k: v for k, v in vals.items() if v is not None})


def _list(errs: _Errors, data: dict, key: str) -> list:
    v = data.get(key)
    if v is None:
        return []
    if not isinstance(v, list):
        errs.add(key, "not_a_list", "expected a list")
        return []
    return v


def _cross_checks(errs: _Errors, intent: RoutingIntent) -> None:
    _check_unique(errs, [c.name for c in intent.net_classes], "net_classes", "class name")
    _check_unique(errs, [g.name for g in intent.length_match], "length_match", "group name")
    _check_unique(errs, [r.name for r in intent.corridors], "corridors", "corridor name")
    _check_unique(errs, [r.name for r in intent.keepouts], "keepouts", "keep-out name")
    _check_unique(errs, list(intent.net_order), "net_order", "net")
    owner: dict[str, str] = {}
    for i, c in enumerate(intent.net_classes):
        for j, net in enumerate(c.nets):
            if net in owner and owner[net] != c.name:
                errs.add(f"net_classes[{i}].nets[{j}]", "net_in_two_classes",
                         f"{net!r} is already in class {owner[net]!r}")
            owner.setdefault(net, c.name)
    paired: dict[str, int] = {}
    for i, dp in enumerate(intent.diff_pairs):
        for side, net in (("p", dp.p), ("n", dp.n)):
            if net in paired:
                errs.add(f"diff_pairs[{i}].{side}", "net_in_two_pairs",
                         f"{net!r} is already in diff_pairs[{paired[net]}]")
            paired.setdefault(net, i)


def validate_intent(data: Any) -> tuple[RoutingIntent | None, list[dict]]:
    """Validate the JSON form of an intent (a dict, or a JSON string).

    Returns ``(intent, [])`` when valid and ``(None, errors)`` otherwise; each
    error is ``{path, code, message}``. Never raises."""
    errs = _Errors()
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except json.JSONDecodeError as exc:
            errs.add("", "bad_json", f"intent is not valid JSON: {exc}")
            return None, errs.items
    if isinstance(data, RoutingIntent):
        data = data.to_dict()
    if not errs.keys(data, _TOP_KEYS, ""):
        return None, errs.items
    version = data.get("version", SCHEMA_VERSION)
    if version != SCHEMA_VERSION:
        errs.add("version", "bad_version", f"supported version is {SCHEMA_VERSION}")
    classes = [_net_class(errs, o, f"net_classes[{i}]")
               for i, o in enumerate(_list(errs, data, "net_classes"))]
    pairs = [_diff_pair(errs, o, f"diff_pairs[{i}]")
             for i, o in enumerate(_list(errs, data, "diff_pairs"))]
    groups = [_group(errs, o, f"length_match[{i}]")
              for i, o in enumerate(_list(errs, data, "length_match"))]
    corridors = [_region(errs, o, f"corridors[{i}]", corridor=True)
                 for i, o in enumerate(_list(errs, data, "corridors"))]
    keepouts = [_region(errs, o, f"keepouts[{i}]", corridor=False)
                for i, o in enumerate(_list(errs, data, "keepouts"))]
    order = errs.strings(data, "net_order", "")
    protected = errs.strings(data, "protected_nets", "")
    objective = _objective(errs, data.get("objective"))
    dials = parse_dials(errs, data.get("dials"))
    if errs.items:
        return None, errs.items
    intent = RoutingIntent(
        version=SCHEMA_VERSION,
        net_classes=tuple(c for c in classes if c is not None),
        diff_pairs=tuple(p for p in pairs if p is not None),
        length_match=tuple(g for g in groups if g is not None),
        corridors=tuple(r for r in corridors if r is not None),
        keepouts=tuple(r for r in keepouts if r is not None),
        net_order=order, objective=objective, protected_nets=protected, dials=dials)
    _cross_checks(errs, intent)
    if errs.items:
        return None, errs.items
    return intent, []


def intent_from_dict(data: Any) -> RoutingIntent:
    """Like :func:`validate_intent` but raises ``ValueError`` listing the
    errors. For callers that already trust their input."""
    intent, errors = validate_intent(data)
    if intent is None:
        raise ValueError(json.dumps(errors))
    return intent
