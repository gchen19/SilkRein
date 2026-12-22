"""A phone-style antenna: the metal rim is the radiator, the chassis its ground.

In a metal-framed handset nothing on the PCB radiates. Plastic-filled cuts
divide the rim into segments; one segment is fed across the slot between rim and
chassis, grounded at one or more straps, and an *aperture tuner* (a switch with
inductors or capacitors on its throws) loads it somewhere else along its length.
Which cut position, feed point and tuner values cover the bands is the concept
question this module answers.

**One solve set, any number of tuner states.** The feed and each tuner position
are ports. N solves, one per port, give the N-port S-matrix of the metalwork.
A tuner state is then a known impedance on a port, so every state (and every
combination of states) is circuit arithmetic: :func:`terminate`. The far fields
superpose the same way, so the efficiency of a state needs no solve either:
:func:`state_efficiency`.

The first half is the geometry (:func:`parse_spec` -> :func:`build_layout` ->
bodies, ports and mesh lines for :func:`~.run_ports.simulate_ports`), the second
the reduction, which is pure numpy.

**Frame.** Millimetres, seen from the screen: x runs right along the top edge,
y runs DOWN from the top edge to the bottom (KiCad's own way round). A place on
the rim is ``{"side": "top"|"right"|"bottom"|"left", "at_mm": d}`` with ``d``
from the left end of a top/bottom side and from the top end of a left/right one.

**The chassis is one solid conductor** (PCB ground, mid-plate and shields are
bonded together in a handset at a pitch far below a wavelength). It is a metal
body and not board copper: the board file holds a small coupon buried in it,
because a full-size laminate between a battery and the ground copper would be a
patch resonator the phone does not have.
"""
from __future__ import annotations

import itertools
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

__all__ = [
    "FrameSpec",
    "Layout",
    "build_layout",
    "parse_spec",
    "parse_tuner_state",
    "read_bands",
    "state_efficiency",
    "state_impedance",
    "state_table",
    "terminate",
    "write_coupon",
    "write_touchstone",
]

C_MM = 299_792_458e3
SIDES = ("top", "right", "bottom", "left")
#: The chassis: PCB plus mid-plate, as one plate. The coupon is as thick.
CHASSIS_MM = 1.5
_FOIL_MM = 0.3              # not real foil: a 35 um z cell would set the timestep
_COUPON_MM = 10.0
_LINE_FLOOR_MM = 0.35       # forced mesh lines closer than this are one line
MAX_PORTS = 3
MAX_COMBINATIONS = 64
#: The narrowest cut, port or strap: under twice the line floor a line of
#: something on the opposite side can take both faces' lines, and a cut with no
#: free edge across it is solved shorted.
MIN_MARK_MM = 0.7
#: Below this accepted share the radiation efficiency is a ratio of two errors.
MIN_ACCEPTED = 0.05

#: Switch figures used when the caller gives none. Assumed, and named so.
SWITCH_DEFAULTS = {"r_on_ohm": 1.5, "c_off_pf": 0.15, "q_l": 40.0, "q_c": 200.0}
SWITCH_BASIS = ("assumed: of the order antenna-tuning switches and 0402 parts "
                "publish; pass the part's own r_on_ohm / c_off_pf / q_l / q_c")


# --- the spec ----------------------------------------------------------------

@dataclass(frozen=True)
class Mark:
    """One thing on the rim: its side, its centre along that side, its width."""

    side: str
    at: float
    width: float
    label: str

    @property
    def span(self) -> tuple[float, float]:
        return self.at - self.width / 2.0, self.at + self.width / 2.0


@dataclass(frozen=True)
class Tuner:
    mark: Mark
    states: tuple[dict, ...]
    switch: dict


@dataclass(frozen=True)
class FrameSpec:
    """The validated request, in mm."""

    length: float
    width: float
    thickness: float
    rim_h: float
    rim_w: float
    clearance: dict[str, float]
    fill: Any
    cuts: tuple[Mark, ...]
    grounds: tuple[Mark, ...]
    feed: Mark
    tuners: tuple[Tuner, ...]
    extras: dict

    def side_len(self, side: str) -> float:
        return self.width if side in ("top", "bottom") else self.length

    def inner(self) -> tuple[float, float, float, float]:
        """The chassis outline ``(x0, y0, x1, y1)``."""
        c, w = self.clearance, self.rim_w
        return (w + c["left"], w + c["top"],
                self.width - w - c["right"], self.length - w - c["bottom"])

    def perimeter(self) -> float:
        return 2.0 * (self.width + self.length)

    def s_of(self, side: str, at: float) -> float:
        """Distance along the outer rim, clockwise from the top-left corner."""
        w, ln = self.width, self.length
        return {"top": at, "right": w + at, "bottom": 2 * w + ln - at,
                "left": 2 * w + 2 * ln - at}[side]


def _fail(msg: str) -> None:
    raise ValueError(msg)


def _only(d: Any, known: set, what: str, need: set = frozenset()) -> dict:
    if not isinstance(d, dict):
        _fail(f"{what} must be a dict with {sorted(known)}, got {type(d).__name__}")
    extra, missing = set(d) - known, set(need) - set(d)
    if extra:
        _fail(f"{what}: unknown {sorted(extra)}; known keys are {sorted(known)}")
    if missing:
        _fail(f"{what}: missing {sorted(missing)}")
    return d


def _num(v: Any, what: str, lo: float, hi: float) -> float:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
        _fail(f"{what} must be a number, got {v!r}")
    if not lo <= v <= hi:
        _fail(f"{what} = {v:g} is outside {lo:g} .. {hi:g}")
    return float(v)


def _mark(raw: Any, what: str, width_key: str, default_w: float | None,
          extra: set = frozenset()) -> Mark:
    need = {"side", "at_mm"} | ({width_key} if default_w is None else set())
    d = _only(raw, {"side", "at_mm", width_key} | extra, what, need)
    if d["side"] not in SIDES:
        _fail(f"{what}.side must be one of {SIDES}, got {d['side']!r}")
    return Mark(d["side"], _num(d["at_mm"], f"{what}.at_mm", 0.0, 400.0),
                _num(d.get(width_key, default_w), f"{what}.{width_key}", MIN_MARK_MM, 20.0), what)


def _clearance(raw: Any) -> dict[str, float]:
    if isinstance(raw, dict):
        d = _only(raw, set(SIDES), "frame.clearance_mm", set(SIDES))
        return {s: _num(d[s], f"frame.clearance_mm.{s}", 0.5, 20.0) for s in SIDES}
    return dict.fromkeys(SIDES, _num(raw, "frame.clearance_mm", 0.5, 20.0))


_STATE_RE = re.compile(r"^\s*(\d+(?:\.\d+)?|\.\d+)\s*(nH|pF)\s*$", re.IGNORECASE)


def parse_tuner_state(raw: Any, what: str = "state") -> dict:
    """``"open"``, ``"short"``, ``"8.2nH"``, ``"1.5pF"``, ``{"l_nh": 8.2}`` or
    ``{"c_pf": 1.5}`` (either with its own ``q``) as ``{name, kind, value, q}``."""
    if isinstance(raw, dict):
        d = _only(raw, {"l_nh", "c_pf", "q"}, what)
        if ("l_nh" in d) == ("c_pf" in d):
            _fail(f"{what}: give exactly one of l_nh, c_pf")
        kind = "l_nh" if "l_nh" in d else "c_pf"
        value = _num(d[kind], f"{what}.{kind}", 0.01, 1000.0)
        q = None if d.get("q") is None else _num(d["q"], f"{what}.q", 1.0, 1e5)
    elif isinstance(raw, str) and raw.strip().lower() in ("open", "short"):
        return {"name": raw.strip().lower(), "kind": raw.strip().lower(),
                "value": None, "q": None}
    elif isinstance(raw, str) and (m := _STATE_RE.match(raw)):
        kind = "l_nh" if m[2].lower() == "nh" else "c_pf"
        value, q = _num(float(m[1]), what, 0.01, 1000.0), None
    else:
        _fail(f"{what}: {raw!r} is not 'open', 'short', '8.2nH', '1.5pF', "
              "{'l_nh': ..} or {'c_pf': ..}")
    return {"name": f"{value:g}{'nH' if kind == 'l_nh' else 'pF'}",
            "kind": kind, "value": value, "q": q}


def parse_states(states: Any, what: str) -> tuple[dict, ...]:
    if not isinstance(states, (list, tuple)) or not states:
        _fail(f"{what}.states must be a non-empty list")
    out = tuple(parse_tuner_state(s, f"{what}.states[{j}]") for j, s in enumerate(states))
    names = [s["name"] for s in out]
    if len(set(names)) != len(names):
        _fail(f"{what}.states: {names} repeats a state")
    return out


def parse_switch(raw: Any, what: str) -> dict:
    d = _only({} if raw is None else raw, set(SWITCH_DEFAULTS), what)
    lim = {"r_on_ohm": (0.0, 50.0), "c_off_pf": (0.0, 10.0),
           "q_l": (1.0, 1e5), "q_c": (1.0, 1e5)}
    return {k: _num(d.get(k, v), f"{what}.{k}", *lim[k])
            for k, v in SWITCH_DEFAULTS.items()}


def _dielectric(raw: Any, what: str) -> Any:
    """A plastic or glass, unchanged. A metal is refused: in the cuts it would
    short the antenna, and as a back cover it is another product."""
    from .bodies import MATERIALS
    if isinstance(raw, str):
        known = sorted(k for k, v in MATERIALS.items() if v.get("kind") != "pec")
        if raw not in known:
            _fail(f"{what}: {raw!r} is not a dielectric this tool knows; one of {known} "
                  "or {'eps_r': .., 'tan_delta': ..}")
        return raw
    d = _only(raw, {"eps_r", "tan_delta", "sigma_s_per_m"}, what, {"eps_r"})
    if len(d) == 3:
        _fail(f"{what}: give tan_delta or sigma_s_per_m, not both")
    for k, (lo, hi) in {"eps_r": (1.0, 100.0), "tan_delta": (0.0, 1.0),
                        "sigma_s_per_m": (0.0, 100.0)}.items():
        if k in d:
            _num(d[k], f"{what}.{k}", lo, hi)
    return dict(d)


def _tuners(raw: Any) -> tuple[Tuner, ...]:
    if raw is None:
        return ()
    if not isinstance(raw, (list, tuple)):
        _fail("tuners must be a list")
    if len(raw) > MAX_PORTS - 1:
        _fail(f"at most {MAX_PORTS - 1} tuners: each adds one solve")
    out = []
    for i, t in enumerate(raw):
        what = f"tuners[{i}]"
        mark = _mark(t, what, "width_mm", 2.0, {"states", "switch"})
        out.append(Tuner(mark, parse_states(t.get("states"), what),
                         parse_switch(t.get("switch"), f"{what}.switch")))
    if math.prod(len(t.states) for t in out) > MAX_COMBINATIONS:
        _fail(f"more than {MAX_COMBINATIONS} tuner state combinations")
    return tuple(out)


def _extras(raw: Any, dev: dict, clearance: dict, rim_w: float) -> dict:
    """Battery, screen and back glass with their defaults filled in."""
    d = _only({} if raw is None else raw, {"battery", "screen", "back_glass"}, "extras")
    out: dict[str, Any] = {}
    if d.get("screen") not in (None, False):          # {} is all defaults
        s = {} if d["screen"] is True else _only(
            d["screen"], {"glass_mm", "metal_inset_mm"}, "extras.screen")
        out["screen"] = {
            "glass_mm": _num(s.get("glass_mm", 0.7), "extras.screen.glass_mm", 0.3, 3.0),
            "metal_inset_mm": None if s.get("metal_inset_mm") is None else _num(
                s["metal_inset_mm"], "extras.screen.metal_inset_mm", rim_w + 0.5, 50.0)}
    if d.get("back_glass") not in (None, False):
        g = {} if d["back_glass"] is True else _only(
            d["back_glass"], {"thickness_mm", "material"}, "extras.back_glass")
        out["back_glass"] = {
            "thickness_mm": _num(g.get("thickness_mm", 0.7),
                                 "extras.back_glass.thickness_mm", 0.3, 3.0),
            "material": _dielectric(g.get("material", "glass"), "extras.back_glass.material")}
    if d.get("battery") not in (None, False):
        b = {} if d["battery"] is True else _only(
            d["battery"], {"size_mm", "center_mm", "thickness_mm"}, "extras.battery")
        w, ln = dev["width_mm"], dev["length_mm"]
        size = b.get("size_mm", [0.6 * w, 0.55 * ln])
        centre = b.get("center_mm", [w / 2.0, ln / 2.0])
        for k, v in (("size_mm", size), ("center_mm", centre)):
            if not isinstance(v, (list, tuple)) or len(v) != 2:
                _fail(f"extras.battery.{k} must be [x, y]")
            for j, u in enumerate(v):
                _num(u, f"extras.battery.{k}[{j}]", 0.0, 300.0)
        x0, x1 = centre[0] - size[0] / 2.0, centre[0] + size[0] / 2.0
        y0, y1 = centre[1] - size[1] / 2.0, centre[1] + size[1] / 2.0
        if (min(size) <= 0 or x0 < rim_w + clearance["left"]
                or x1 > w - rim_w - clearance["right"] or y0 < rim_w + clearance["top"]
                or y1 > ln - rim_w - clearance["bottom"]):
            _fail(f"extras.battery x {[x0, x1]}, y {[y0, y1]} mm runs past the chassis")
        out["battery"] = {"x": (x0, x1), "y": (y0, y1), "thickness_mm": (
            None if b.get("thickness_mm") is None else
            _num(b["thickness_mm"], "extras.battery.thickness_mm", 0.5, 20.0))}
    return out


def parse_spec(device: dict, frame: dict, cuts: list | None, feed: dict,
               tuners: list | None = None, grounds: list | None = None,
               extras: dict | None = None) -> FrameSpec:
    """The request, checked. ``ValueError`` names the field that is wrong, and
    two things drawn on one another are refused with both names."""
    dev = _only(device, {"length_mm", "width_mm", "thickness_mm"}, "device",
                {"length_mm", "width_mm", "thickness_mm"})
    fr = _only(frame, {"height_mm", "width_mm", "clearance_mm", "fill"}, "frame",
               {"height_mm", "width_mm", "clearance_mm"})
    length = _num(dev["length_mm"], "device.length_mm", 25.0, 300.0)
    width = _num(dev["width_mm"], "device.width_mm", 25.0, 300.0)
    thick = _num(dev["thickness_mm"], "device.thickness_mm", 3.0, 30.0)
    rim_h = _num(fr["height_mm"], "frame.height_mm", CHASSIS_MM, thick)
    rim_w = _num(fr["width_mm"], "frame.width_mm", 0.5, 8.0)
    clear = _clearance(fr["clearance_mm"])
    for name in ("cuts", "grounds"):
        v = cuts if name == "cuts" else grounds
        if v is not None and not isinstance(v, (list, tuple)):
            _fail(f"{name} must be a list")
    fill = fr.get("fill", "nylon_gf30")
    spec = FrameSpec(
        length, width, thick, rim_h, rim_w, clear,
        None if fill is None else _dielectric(fill, "frame.fill"),
        tuple(_mark(c, f"cuts[{i}]", "gap_mm", 1.5) for i, c in enumerate(cuts or [])),
        tuple(_mark(g, f"grounds[{i}]", "width_mm", 3.0) for i, g in enumerate(grounds or [])),
        _mark(feed, "feed", "width_mm", 2.0), _tuners(tuners),
        _extras(extras, dev, clear, rim_w))
    _check_places(spec)
    return spec


def _check_places(spec: FrameSpec) -> None:
    x0, y0, x1, y1 = spec.inner()
    if x1 - x0 < _COUPON_MM + 4.0 or y1 - y0 < _COUPON_MM + 4.0:
        _fail(f"the rim and its clearance leave a {x1 - x0:g} x {y1 - y0:g} mm chassis; "
              f"{_COUPON_MM + 4.0:g} mm each way is the least this model draws")
    chassis = {"top": (x0, x1), "bottom": (x0, x1), "left": (y0, y1), "right": (y0, y1)}
    marks = [*spec.cuts, *spec.grounds, spec.feed, *(t.mark for t in spec.tuners)]
    for m in marks:
        lo, hi = ((spec.rim_w, spec.side_len(m.side) - spec.rim_w)
                  if m.label.startswith("cuts") else chassis[m.side])
        a, b = m.span
        if a < lo - 1e-9 or b > hi + 1e-9:
            _fail(f"{m.label} spans {a:g} .. {b:g} mm on the {m.side} side, which "
                  f"allows {lo:g} .. {hi:g} mm (clear of the corner)")
    for a, b in itertools.combinations(marks, 2):
        if a.side == b.side and min(a.span[1], b.span[1]) - max(a.span[0], b.span[0]) > -0.5:
            _fail(f"{a.label} {[round(v, 3) for v in a.span]} and {b.label} "
                  f"{[round(v, 3) for v in b.span]} mm overlap (or are under 0.5 mm "
                  f"apart) on the {a.side} side")


# --- the layout --------------------------------------------------------------

@dataclass
class Layout:
    """What the solver is given, and what a reader is told of it."""

    bodies: list[dict]
    ports: list[dict]
    keep: dict[str, list[float]]
    segments: list[dict]
    antenna: dict
    warnings: list[str] = field(default_factory=list)


def _segments(spec: FrameSpec) -> list[dict]:
    """The rim between consecutive cuts, clockwise. ``span`` is ``(s0, s1)`` with
    ``s1`` past the perimeter where the segment runs through the top-left corner."""
    per = spec.perimeter()
    cuts = sorted((spec.s_of(c.side, c.at), c.width / 2.0, c.label) for c in spec.cuts)
    if not cuts:
        return [{"span": (0.0, per), "ends": None}]
    out = []
    for i, (s, h, name) in enumerate(cuts):
        s2, h2, name2 = cuts[(i + 1) % len(cuts)]
        end = s2 - h2 + (per if i + 1 == len(cuts) else 0.0)
        out.append({"span": (s + h, end), "ends": (name, name2)})
    return out


def _inside(seg: dict, s: float, per: float) -> float | None:
    """``s`` unrolled into the segment's own run, or ``None``."""
    lo, hi = seg["span"]
    for v in (s, s + per):
        if lo <= v <= hi:
            return v
    return None


def _bonded(seg: dict, ports: list[float], grounds: list[tuple[float, str]]
            ) -> list[tuple[float, float]]:
    """The runs of a segment that are metal to the chassis over their length: a
    segment nothing was placed on, and any run between two straps with no port."""
    lo, hi = seg["span"]
    if not ports and not grounds:
        return [(lo, hi)]
    marks = sorted(g[0] for g in grounds)
    runs = list(itertools.pairwise(marks))
    if seg["ends"] is None and marks:           # an uncut rim closes on itself
        runs.append((marks[-1], marks[0] + (hi - lo)))
    period = hi - lo
    return [(a, b) for a, b in runs
            if not any(a < p < b or a < p + period < b for p in ports)]


def _side_runs(spec: FrameSpec, s0: float, s1: float) -> list[tuple[str, float, float]]:
    """A run along the perimeter as ``(side, from, to)`` pieces."""
    w, ln, per = spec.width, spec.length, spec.perimeter()
    starts = {"top": (0.0, w), "right": (w, w + ln),
              "bottom": (w + ln, 2 * w + ln), "left": (2 * w + ln, per)}
    out = []
    for shift in (0.0, per):
        for side, (a, b) in starts.items():
            lo, hi = max(s0 - shift, a), min(s1 - shift, b)
            if hi - lo > 1e-9:
                u, v = lo - a, hi - a
                if side in ("bottom", "left"):
                    n = spec.side_len(side)
                    u, v = n - v, n - u
                out.append((side, u, v))
    return out


def _slab(spec: FrameSpec, side: str, a: float, b: float, d0: float, d1: float) -> dict:
    """The box at depth ``d0 .. d1`` in from ``side``, from ``a`` to ``b`` along it."""
    w, ln = spec.width, spec.length
    along, depth = [a, b], {"top": [d0, d1], "left": [d0, d1],
                            "bottom": [ln - d1, ln - d0], "right": [w - d1, w - d0]}[side]
    return ({"x_mm": along, "y_mm": depth} if side in ("top", "bottom")
            else {"x_mm": depth, "y_mm": along})


def _z(spec: FrameSpec) -> dict[str, float]:
    """Heights over the chassis' top face, which is where bodies measure from."""
    mid = -CHASSIS_MM / 2.0
    return {"mid": mid, "top": mid + spec.thickness / 2.0,
            "bottom": mid - spec.thickness / 2.0,
            "rim": (mid - spec.rim_h / 2.0, mid + spec.rim_h / 2.0)}


def _metal(name: str, xy: dict, z: tuple[float, float], bonded: bool = False) -> dict:
    return {"name": name, "shape": "box", "material": "metal", **xy,
            "z_mm": list(z), **({"touches_board": True} if bonded else {})}


def _rim_bodies(spec: FrameSpec, segs: list[dict]) -> list[dict]:
    rim_z, chassis_z = _z(spec)["rim"], (-CHASSIS_MM, 0.0)
    x0, y0, x1, y1 = spec.inner()
    # a bond stops at the chassis corner: run on across the corner of the slot, it
    # would touch the next side's rim, which a cut there may have made the antenna
    beside = {"top": (x0, x1), "bottom": (x0, x1), "left": (y0, y1), "right": (y0, y1)}
    out = []
    for i, seg in enumerate(segs):
        out += [_metal(f"rim{i}.{side}", _slab(spec, side, a, b, 0.0, spec.rim_w), rim_z)
                for side, a, b in _side_runs(spec, *seg["span"])]
        for run in seg["bonded"]:
            for side, a, b in _side_runs(spec, *run):
                lo, hi = max(a, beside[side][0]), min(b, beside[side][1])
                if hi > lo:
                    out.append(_metal(f"bond{i}.{side}", _slab(
                        spec, side, lo, hi, spec.rim_w,
                        spec.rim_w + spec.clearance[side]), chassis_z))
    out += [_metal(g.label, _slab(spec, g.side, *g.span, spec.rim_w,
                                  spec.rim_w + spec.clearance[g.side]), chassis_z)
            for g in spec.grounds]
    return out


def _fill_bodies(spec: FrameSpec) -> list[dict]:
    """Moulded plastic in the cuts and round the whole slot; metal wins where a
    bond or a strap crosses it."""
    if spec.fill is None:
        return []
    rim_z = list(_z(spec)["rim"])
    base = {"shape": "box", "material": spec.fill, "z_mm": rim_z}
    out = [{**base, "name": f"{c.label}.fill", **_slab(spec, c.side, *c.span, 0.0, spec.rim_w)}
           for c in spec.cuts]
    w = spec.rim_w
    for side in SIDES:
        n = spec.side_len(side)
        # the top and bottom strips own the corners, so no two boxes overlap
        lo, hi = ((w, n - w) if side in ("top", "bottom") else
                  (w + spec.clearance["top"], n - w - spec.clearance["bottom"]))
        out.append({**base, "name": f"slot_fill.{side}",
                    **_slab(spec, side, lo, hi, w, w + spec.clearance[side])})
    return out


def _extra_bodies(spec: FrameSpec) -> list[dict]:
    """Screen, battery, back glass. The screen's metal back and the battery are
    solid down to the chassis: both are grounded to it in a handset."""
    z, (x0, y0, x1, y1), out = _z(spec), spec.inner(), []
    full = {"x_mm": [0.0, spec.width], "y_mm": [0.0, spec.length]}
    if scr := spec.extras.get("screen"):
        glass0 = z["top"] - scr["glass_mm"]
        if glass0 < 0.5:
            _fail("extras.screen: no room between the chassis and the cover glass")
        out.append(_metal("screen_back", {"x_mm": [x0, x1], "y_mm": [y0, y1]},
                          (0.0, glass0), bonded=True))
        ins = scr["metal_inset_mm"]
        if ins is not None:                 # overhangs the slot as a thin plate
            edge = {"x_mm": [ins, spec.width - ins], "y_mm": [ins, spec.length - ins]}
            if glass0 - 0.5 < 0.5:
                _fail("extras.screen.metal_inset_mm: the display's metal edge would "
                      "touch the feed; use a thicker device")
            out.append(_metal("screen_edge", edge, (glass0 - 0.5, glass0)))
        out.append({"name": "cover_glass", "shape": "box", "material": "glass", **full,
                    "z_mm": [glass0, z["top"]]})
    back1 = z["bottom"]
    if bg := spec.extras.get("back_glass"):
        back1 = z["bottom"] + bg["thickness_mm"]
        out.append({"name": "back_glass", "shape": "box", "material": bg["material"],
                    **full, "z_mm": [z["bottom"], back1]})
    if bat := spec.extras.get("battery"):
        room = -CHASSIS_MM - back1
        t = room if bat["thickness_mm"] is None else bat["thickness_mm"]
        if t > room + 1e-9 or t < 0.3:
            _fail(f"extras.battery is {t:g} mm thick and there is {room:g} mm "
                  "under the chassis")
        out.append(_metal("battery", {"x_mm": list(bat["x"]), "y_mm": list(bat["y"])},
                          (-CHASSIS_MM - t, -CHASSIS_MM)))
    return out


def _port(spec: FrameSpec, m: Mark) -> dict:
    cl = spec.clearance[m.side]
    box = _slab(spec, m.side, *m.span, spec.rim_w, spec.rim_w + cl)
    return {"at": [sum(box["x_mm"]) / 2.0, sum(box["y_mm"]) / 2.0], "width_mm": m.width,
            "gap_mm": cl, "direction": "y" if m.side in ("top", "bottom") else "x",
            "z_mm": [0.0, CHASSIS_MM], "z0": 50.0}


def _keep_lines(spec: FrameSpec, bodies: list[dict]) -> dict[str, list[float]]:
    """A mesh line on every metal face, the ports' and cuts' first; a face within
    ``_LINE_FLOOR_MM`` of one already there shares its line."""
    x0, y0, x1, y1 = spec.inner()
    w = spec.rim_w
    want: dict[str, list[float]] = {
        "x": [0.0, w, x0, x1, spec.width - w, spec.width],
        "y": [0.0, w, y0, y1, spec.length - w, spec.length], "z": []}
    for m in (spec.feed, *(t.mark for t in spec.tuners), *spec.cuts, *spec.grounds):
        want["x" if m.side in ("top", "bottom") else "y"] += [*m.span, m.at]
    for b in bodies:
        want["z"] += [v + CHASSIS_MM for v in b["z_mm"]]
        if b["material"] == "metal":
            want["x"] += b["x_mm"]
            want["y"] += b["y_mm"]
    out: dict[str, list[float]] = {}
    for ax, vals in want.items():
        kept: list[float] = []
        for v in vals:
            if all(abs(v - k) >= _LINE_FLOOR_MM for k in kept):
                kept.append(round(v, 6))
        out[ax] = sorted(kept)
    return out


def _antenna_report(spec: FrameSpec, seg: dict, grounds: list[tuple[float, str]],
                    feed_s: float) -> dict:
    """The fed segment, and its arms: strap (or feed, with none) to each open
    end. A quarter wave along an arm in air is an upper bound on its resonance."""
    lo, hi = seg["span"]
    out: dict[str, Any] = {"length_mm": round(hi - lo, 2), "ends": seg["ends"],
                           "straps": [g[1] for g in grounds], "arms": []}
    if seg["ends"] is None:
        out["kind"] = "closed slot between straps (no cut)"
        return out
    out["kind"] = "grounded arm" if grounds else "ungrounded segment, fed as a monopole"
    anchors = [g[0] for g in grounds] or [feed_s]
    for end, length in ((seg["ends"][0], min(anchors) - lo), (seg["ends"][1], hi - max(anchors))):
        if length > 1.0:
            out["arms"].append({
                "from": "strap" if grounds else "feed", "to": end,
                "length_mm": round(length, 2),
                "quarter_wave_in_air_hz": round(C_MM / 4.0 / length, -6)})
    return out


def build_layout(spec: FrameSpec) -> Layout:
    """Bodies, ports, forced mesh lines and the plain-words summary."""
    per, warnings = spec.perimeter(), []
    segs = _segments(spec)
    marks = [spec.feed, *(t.mark for t in spec.tuners)]
    antenna: dict = {}
    for seg in segs:
        inside = {m.label: _inside(seg, spec.s_of(m.side, m.at), per) for m in marks}
        ports = {k: v for k, v in inside.items() if v is not None}
        grounds = [(v, g.label) for g in spec.grounds
                   if (v := _inside(seg, spec.s_of(g.side, g.at), per)) is not None]
        seg["bonded"] = _bonded(seg, list(ports.values()), grounds)
        seg["ports"] = sorted(ports)
        if seg["ends"] is None and len(grounds) < 2:
            _fail("a rim with no cut needs at least two grounds, one each side of the "
                  "feed: they are what sets the length of its slot")
        if "feed" in ports:
            antenna = _antenna_report(spec, seg, grounds, ports["feed"])
            if not grounds:
                warnings.append("the fed segment has no ground strap: it is a "
                                "capacitively loaded monopole, usually hard to match")
    fed = next(s for s in segs if "feed" in s["ports"])
    names = {t.mark.label: f"t{i + 1}" for i, t in enumerate(spec.tuners)}
    warnings += [f"{k} ({v}) is not on the fed segment: it loads a coupled one"
                 for k, v in names.items() if k not in fed["ports"]]
    warnings += [f"{g.label} is not on the fed segment: it does not ground the antenna"
                 for g in spec.grounds
                 if _inside(fed, spec.s_of(g.side, g.at), per) is None]
    if spec.width > spec.length:
        warnings.append(f"the device is {spec.width:g} mm wide and {spec.length:g} mm long: "
                        "length_mm is the left and right sides")
    x0, y0, x1, y1 = spec.inner()
    bodies = [_metal("chassis", {"x_mm": [x0, x1], "y_mm": [y0, y1]},
                     (-CHASSIS_MM, 0.0), bonded=True),
              *_rim_bodies(spec, segs), *_fill_bodies(spec), *_extra_bodies(spec)]
    return Layout(
        bodies=bodies, ports=[_port(spec, m) for m in marks],
        keep=_keep_lines(spec, bodies), antenna=antenna, warnings=warnings,
        segments=[{"length_mm": round(s["span"][1] - s["span"][0], 2), "ends": s["ends"],
                   "ports": [names.get(p, p) for p in s["ports"]], "bonded_mm": round(sum(
                       b - a for a, b in s["bonded"]), 2)} for s in segs])


def write_coupon(spec: FrameSpec, path: Path | str) -> Path:
    """The ``.kicad_pcb`` the exporter needs: a copper-clad coupon the thickness
    of the chassis and buried in it, electrically part of it."""
    x0, y0, x1, y1 = spec.inner()
    cx, cy, h = (x0 + x1) / 2.0, (y0 + y1) / 2.0, _COUPON_MM / 2.0
    c = [(cx - h, cy - h), (cx + h, cy - h), (cx + h, cy + h), (cx - h, cy + h)]
    pts = " ".join(f"(xy {x:g} {y:g})" for x, y in c)
    polys = "\n".join(
        f'  (gr_poly (pts {pts}) (stroke (width 0) (type solid)) (fill yes) (layer "{ly}"))'
        for ly in ("F.Cu", "B.Cu"))
    edges = "\n".join(
        f"  (gr_line (start {a[0]:g} {a[1]:g}) (end {b[0]:g} {b[1]:g}) "
        '(stroke (width 0.05) (type solid)) (layer "Edge.Cuts"))'
        for a, b in zip(c, c[1:] + c[:1], strict=True))
    core = CHASSIS_MM - 2 * _FOIL_MM
    foil = f'(type "copper") (thickness {_FOIL_MM})'
    Path(path).write_text(
        '(kicad_pcb (version 20241229) (generator "silkroute")\n'
        f'  (general (thickness {CHASSIS_MM})) (paper "A4")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        f'  (setup (stackup (layer "F.Cu" {foil})\n'
        f'    (layer "dielectric 1" (type "core") (thickness {core:g}) (epsilon_r 4.4) '
        f'(loss_tangent 0))\n    (layer "B.Cu" {foil})))\n'
        f'  (net 0 "")\n{polys}\n{edges}\n)\n', encoding="utf-8")
    return Path(path)


# --- the reduction -----------------------------------------------------------

def state_impedance(state: dict, switch: dict, freq_hz: Any) -> np.ndarray:
    """The impedance a tuner state puts on its port, switch included.

    ``open`` is the switch's own off capacitance; ``short`` its on resistance;
    an L or C throw is the part with its Q in series with the on resistance.
    The off capacitance of a multi-throw switch's *other* throws is not added."""
    w = 2 * np.pi * np.asarray(freq_hz, float)
    kind, r_on = state["kind"], switch["r_on_ohm"]
    if kind == "short":
        return np.full(w.shape, max(r_on, 1e-6), complex)
    if kind == "open" or kind == "c_pf":
        c = (switch["c_off_pf"] if kind == "open" else state["value"]) * 1e-12
        x = 1.0 / (w * max(c, 1e-18))
        return (0.0 if kind == "open" else r_on + x / (state["q"] or switch["q_c"])) - 1j * x
    x = w * state["value"] * 1e-9
    return r_on + x / (state["q"] or switch["q_l"]) + 1j * x


def terminate(s: np.ndarray, loads: list, z0: float = 50.0) -> tuple[np.ndarray, np.ndarray]:
    """Port 1's reflection with ``loads[k]`` (ohm, per frequency) on port ``k+2``.

    ``s`` is ``(n_freq, N, N)``. Returns ``(gamma, a)``: ``a`` is the wave
    incident on every port for a unit wave into port 1, which is what weights
    the ports' far fields. ``b = S a`` and ``a_k = gamma_k b_k`` on the loads.

    What is left of the port itself is small against any real switch: measured on
    the same metal with the port replaced, an ideal open is 0.04 pF short of an
    empty slot (1.1 % high in resonance) and an ideal short 0.25 nH over a drawn
    strap (0.6 % low)."""
    s = np.asarray(s, complex)
    n = s.shape[1]
    if len(loads) != n - 1:
        _fail(f"{n}-port matrix needs {n - 1} loads, got {len(loads)}")
    a = np.zeros(s.shape[:2], complex)
    a[:, 0] = 1.0
    if n > 1:
        zl = np.stack([np.broadcast_to(np.asarray(z, complex), s.shape[:1]) for z in loads], 1)
        gl = (zl - z0) / (zl + z0)
        lhs = np.eye(n - 1) - gl[:, :, None] * s[:, 1:, 1:]
        a[:, 1:] = np.linalg.solve(lhs, (gl * s[:, 1:, 0])[:, :, None])[:, :, 0]
    return np.einsum("fk,fk->f", s[:, 0, :], a), a


def tuner_loss(s: np.ndarray, a: np.ndarray) -> np.ndarray:
    """The share of the power offered to the feed that the loads burn, per
    frequency, from :func:`terminate`'s waves."""
    b = np.einsum("fij,fj->fi", np.asarray(s, complex), a)
    return np.sum(np.abs(b[:, 1:]) ** 2 - np.abs(a[:, 1:]) ** 2, axis=1)


def matrix_health(s: np.ndarray) -> dict:
    """How far the solved matrix is from reciprocal, and from passive (the
    largest singular value of S, which no passive structure takes above 1)."""
    s = np.asarray(s, complex)
    return {"reciprocity_error": round(float(np.max(np.abs(s - np.swapaxes(s, 1, 2)))), 4),
            "max_singular_value": round(float(np.max(np.linalg.svd(s, compute_uv=False))), 4)}


_ETA0 = 376.730313668


def radiated_power(e_theta: np.ndarray, e_phi: np.ndarray, theta: np.ndarray,
                   phi: np.ndarray) -> float:
    """Watts through a 1 m sphere, from the peak-phasor far field on it."""
    u = (np.abs(e_theta) ** 2 + np.abs(e_phi) ** 2) * np.sin(theta)[:, None]
    return float(np.trapezoid(np.trapezoid(u, phi, axis=1), theta) / (2 * _ETA0))


def radiated_excess(fields: dict, s_ff: np.ndarray, z0: float = 50.0) -> float:
    """The most radiated power any excitation of the ports shows beyond what the
    ports absorb, as a share of the power offered: the largest eigenvalue of
    ``R - (I - S^H S)``. Physics puts it at or under zero; what it reads above is
    the solve's own error on an efficiency."""
    n, sin_t, worst = s_ff.shape[1], np.sin(fields["theta"])[:, None], 0.0
    for i, s in enumerate(np.asarray(s_ff, complex)):
        et, ep = fields["e_theta"][:, i], fields["e_phi"][:, i]
        rad = np.array([[np.trapezoid(np.trapezoid(
            (np.conj(et[a]) * et[b] + np.conj(ep[a]) * ep[b]) * sin_t,
            fields["phi"], axis=1), fields["theta"]) for b in range(n)] for a in range(n)])
        over = rad * z0 / _ETA0 - (np.eye(n) - s.conj().T @ s)
        worst = max(worst, float(np.linalg.eigvalsh(over)[-1]))
    return round(worst, 4)


def interp_matrix(freq_hz: np.ndarray, s: np.ndarray, at_hz: Any) -> np.ndarray:
    """``s`` of shape ``(n_freq, N, N)`` read at ``at_hz``."""
    at, n = np.atleast_1d(np.asarray(at_hz, float)), s.shape[1]
    out = np.empty((len(at), n, n), complex)
    for i, j in itertools.product(range(n), repeat=2):
        v = s[:, i, j]
        out[:, i, j] = np.interp(at, freq_hz, v.real) + 1j * np.interp(at, freq_hz, v.imag)
    return out


def state_efficiency(fields: dict, s: np.ndarray, loads: list, index: int,
                     z0: float = 50.0) -> dict:
    """Efficiency of one state at far-field frequency ``index``.

    ``fields`` holds ``freq_hz``, ``theta``, ``phi`` and ``e_theta`` / ``e_phi``
    of shape ``(n_port, n_freq, n_theta, n_phi)`` per volt of incident wave;
    ``s`` and ``loads`` are at those frequencies. ``tuner_loss`` is the share of
    the offered power the switches and their parts burn."""
    gamma, a = terminate(s, loads, z0)
    w = a[index]
    et = np.tensordot(w, fields["e_theta"][:, index], axes=1)
    ep = np.tensordot(w, fields["e_phi"][:, index], axes=1)
    offered = 1.0 / (2.0 * z0)
    total = radiated_power(et, ep, fields["theta"], fields["phi"]) / offered
    accepted = max(0.0, 1.0 - float(abs(gamma[index])) ** 2)
    burnt = float(tuner_loss(s, a)[index])
    return {"total_efficiency": round(total, 4),
            "radiation_efficiency": (round(total / accepted, 4)
                                     if accepted >= MIN_ACCEPTED else None),
            "mismatch_efficiency": round(accepted, 4), "tuner_loss": round(burnt, 4)}


def _dips(freq_hz: np.ndarray, s11_db: np.ndarray, floor_db: float = -3.0) -> list[dict]:
    """Interior minima of |S11| below ``floor_db``, deepest five, by frequency."""
    mid = s11_db[1:-1]
    idx = np.nonzero((mid <= s11_db[:-2]) & (mid < s11_db[2:]) & (mid < floor_db))[0] + 1
    deepest = sorted(sorted(idx, key=lambda i: s11_db[i])[:5])
    return [{"f_hz": round(float(freq_hz[i]), -5), "s11_db": round(float(s11_db[i]), 2)}
            for i in deepest]


def read_bands(freq_hz: np.ndarray, gamma: np.ndarray, bands: dict, bar_db: float,
               burnt: np.ndarray | None = None) -> dict:
    """Per band: the worst |S11|, the covered fraction at ``bar_db`` and
    ``mean_to_antenna``, the mean share of the offered power that neither the
    mismatch nor the tuner (``burnt``, per frequency) keeps from the antenna.

    |S11| alone cannot rank tuner states: one that burns the power in a switch
    reads as well matched as one that radiates it."""
    from .ifa_coverage import band_coverage

    # the edges themselves are read too, or a band narrower than the sweep's step
    # (GNSS L1 is 2 MHz) holds no sample at all
    edges = np.array([e for b in bands.values() for e in b], float)
    grid = np.union1d(freq_hz, edges)
    db = 20 * np.log10(np.maximum(np.abs(
        np.interp(grid, freq_hz, gamma.real) + 1j * np.interp(grid, freq_hz, gamma.imag)), 1e-6))
    share = 1.0 - np.abs(gamma) ** 2 - (0.0 if burnt is None else burnt)
    out = {}
    for name, (lo, hi) in bands.items():
        cov = band_coverage(grid, db, bar_db=bar_db, band_hz=[lo, hi])
        mean = float(np.mean(np.interp(np.linspace(lo, hi, 41), freq_hz, share)))
        out[name] = {"worst_s11_db": round(float(cov["worst_db"]), 2),
                     "covered_frac": round(float(cov["covered_frac"]), 3),
                     "covered": bool(cov["covered"]),
                     "mean_to_antenna": round(max(0.0, mean), 3)}
    return out


def state_table(freq_hz: np.ndarray, s: np.ndarray, tuners: list[dict], bands: dict,
                *, bar_db: float = -6.0, fields: dict | None = None,
                z0: float = 50.0) -> list[dict]:
    """Every combination of tuner states, reduced. ``tuners`` is a list of
    ``{"label", "states", "switch"}`` in port order; ``gamma`` in each row is the
    complex reflection for the caller to turn into Z(f)."""
    freq_hz = np.asarray(freq_hz, float)
    s_ff = None
    if fields:
        ff = np.asarray(fields["freq_hz"], float)
        s_ff = interp_matrix(freq_hz, s, ff)
    rows = []
    for combo in itertools.product(*(t["states"] for t in tuners)):
        loads = [state_impedance(st, t["switch"], freq_hz)
                 for st, t in zip(combo, tuners, strict=True)]
        gamma, a = terminate(s, loads, z0)
        db = 20 * np.log10(np.maximum(np.abs(gamma), 1e-6))
        row = {"state": ", ".join(f"{t['label']}={st['name']}" for st, t in
                                  zip(combo, tuners, strict=True)) or "as drawn",
               "resonances": _dips(freq_hz, db),
               "bands": read_bands(freq_hz, gamma, bands, bar_db, tuner_loss(s, a)),
               "gamma": gamma}
        if fields:
            at_ff = [state_impedance(st, t["switch"], ff)
                     for st, t in zip(combo, tuners, strict=True)]
            for k, name in enumerate(fields["bands"]):
                if name in row["bands"]:
                    row["bands"][name]["at_centre"] = state_efficiency(
                        fields, s_ff, at_ff, k, z0)
        rows.append(row)
    return rows


def write_touchstone(path: Path | str, freq_hz: np.ndarray, s: np.ndarray,
                     z0: float = 50.0) -> Path:
    """The N-port as Touchstone v1, real/imaginary. A 2-port is written in the
    format's own order, S11 S21 S12 S22; 3 ports and up row by row."""
    n = s.shape[1]
    lines = ["! port 1 = feed, ports 2.. = tuner positions, no tuner fitted",
             f"# Hz S RI R {z0:g}"]
    for f, m in zip(freq_hz, s, strict=True):
        cells = [f"{v.real:.6e} {v.imag:.6e}" for v in (m.T if n == 2 else m).ravel()]
        if n <= 2:
            lines.append(f"{f:.6e} " + " ".join(cells))
            continue
        rows = [" ".join(cells[k * n:(k + 1) * n]) for k in range(n)]
        lines.append(f"{f:.6e} " + "\n  ".join(rows))
    Path(path).write_text("\n".join(lines) + "\n", encoding="utf-8")
    return Path(path)
