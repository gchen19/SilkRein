"""#594 — the board a part is judged on, and what is known of the part's own heat path.

``board`` in the spec is the project's side, the same for every candidate::

    "board": {
      "area":         {"value": 2500, "unit": "mm2"},   # one side of the board
      "layers":       4,
      "outer_copper": {"value": 35, "unit": "um"},      # or {"value": 1, "unit": "oz"}
      "inner_copper": {"value": 17.5, "unit": "um"},    # with more than two layers
      "vias":         {"count": 9, "drill": {"value": 0.3, "unit": "mm"}, "filled": false},
      "thickness":    {"value": 1.6, "unit": "mm"},     # optional, 1.6 mm assumed
      "plane_coverage_pct": 85}                          # optional, 85 assumed

``transition_time`` is how long one edge of the switching node takes: a converter's, or a
MOSFET's with your driver, from its gate charge between threshold and plateau (#818).
``on_resistance_drift`` is a part's only here, not in a candidate's own keys.

``vias`` are the ones under the part's exposed pad; ``{"count": 0}`` says there are none.
The ambient is ``operating_point.ambient``, and the hot end of its range is used.

``part_thermal`` is the candidates' side, by MPN, every key optional::

    {"TPS7A": {
      "exposed_pad":      {"size": [1.6, 2.4], "unit": "mm"},   # or "none"
      "theta_jc_bottom":  {"value": 6.5, "unit": "K/W"},
      "junction_max":     {"value": 125, "unit": "C"},
      "efficiency":       [curve, ...],                 # triage_curves
      "on_resistance_drift":     {"value": 0.4, "unit": "%/K"},
      "quiescent_current_drift": {"value": 0.3, "unit": "%/K"},
      "inductor_dcr":     {"value": 25, "unit": "mohm"},
      "transition_time":  {"value": 8, "unit": "ns"}}}

Nothing here is assumed for a part. A part without a stated pad has an unknown junction
temperature. A θJA is no key: it is that of a JEDEC board and cannot be moved to this one.
"""
from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from silkrein.core.pin_limits import normalize_mpn
from silkrein.parts.footprints.triage_conditions import to_unit
from silkrein.parts.footprints.triage_curves import Curve, curves_from
from silkrein.parts.footprints.triage_units import refuse_unknown_keys

#: Units of an area, a copper weight and a drift, which the shared parser does not read.
_EXTRA_UNITS: dict[str, dict[str, float]] = {
    "mm2": {"mm2": 1.0, "mm²": 1.0, "cm2": 100.0, "cm²": 100.0, "in2": 645.16, "in²": 645.16},
    "mm": {"oz": 0.0348, "mil": 0.0254},
    "1/K": {"%/K": 0.01, "%/°C": 0.01, "%/C": 0.01},
}
_THICKNESS_MM = 1.6
_COVERAGE_PCT = 85.0


def measure(d: Any, what: str, want: str, *, zero_ok: bool = False,
            signed: bool = False) -> float:
    """``{"value", "unit"}`` in the unit ``want``. A number without a unit is refused."""
    shape = f'{what} must be {{"value": number, "unit": "{want}"}}'
    if not isinstance(d, dict):
        msg = f"{shape}, not {d!r}"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    refuse_unknown_keys(d, what, ("value", "unit"))
    value, unit = d.get("value"), d.get("unit")
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        msg = f"{shape}, not {d!r}"
        raise ValueError(msg)
    if not isinstance(unit, str) or not unit.strip():
        msg = f"{what}: {value!r} has no unit"
        raise ValueError(msg)
    scale = _EXTRA_UNITS.get(want, {}).get(unit.strip())
    out = value * scale if scale else to_unit(value, unit, want)
    if out is None:
        msg = f"{what}: unit {unit!r} does not convert to {want}"
        raise ValueError(msg)
    if not signed and (out < 0 or (out == 0 and not zero_ok)):
        msg = f"{what} must be above 0, got {value!r}"
        raise ValueError(msg)
    return float(out)


def _whole(value: Any, what: str, least: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < least:
        msg = f"{what} must be a whole number >= {least}, got {value!r}"
        raise ValueError(msg)
    return value


@dataclass(frozen=True)
class Board:
    """The board context of a spec, in millimetres."""

    area_mm2: float
    layers: int
    outer_copper_mm: float
    inner_copper_mm: float
    vias: int
    drill_mm: float
    filled: bool
    thickness_mm: float
    coverage: float
    assumed: tuple[str, ...]        # what the model takes that the spec does not say
    stated: tuple[tuple[str, Any], ...]

    def to_dict(self) -> dict:
        return dict(self.stated)

    @classmethod
    def from_dict(cls, d: Any) -> Board | None:
        if d is None:
            return None
        if not isinstance(d, dict):
            msg = "board must be a dict of area, layers, outer_copper, vias"
            raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
        if "ambient" in d:
            msg = "board takes no ambient: state it as operating_point.ambient"
            raise ValueError(msg)
        refuse_unknown_keys(d, "board", (
            "area", "layers", "outer_copper", "inner_copper", "vias", "thickness",
            "plane_coverage_pct"))
        layers = _whole(d.get("layers"), "board.layers", 2)
        need = ["area", "outer_copper", "vias", *(["inner_copper"] if layers > 2 else [])]
        missing = [k for k in need if d.get(k) is None]
        if missing:
            msg = f"board needs {', '.join(missing)}: the junction temperature depends on it"
            raise ValueError(msg)
        count, drill, filled = _vias(d["vias"])
        return cls(
            area_mm2=measure(d["area"], "board.area", "mm2"), layers=layers,
            outer_copper_mm=measure(d["outer_copper"], "board.outer_copper", "mm"),
            inner_copper_mm=(measure(d["inner_copper"], "board.inner_copper", "mm")
                             if layers > 2 else 0.0),
            vias=count, drill_mm=drill, filled=filled,
            thickness_mm=(_THICKNESS_MM if d.get("thickness") is None
                          else measure(d["thickness"], "board.thickness", "mm")),
            coverage=_coverage(d.get("plane_coverage_pct")),
            assumed=_assumed(d), stated=tuple(d.items()))


def _vias(d: Any) -> tuple[int, float, bool]:
    if not isinstance(d, dict):
        msg = f'board.vias must be {{"count", "drill", "filled"}}, not {d!r}'
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    refuse_unknown_keys(d, "board.vias", ("count", "drill", "filled"))
    count = _whole(d.get("count"), "board.vias.count", 0)
    if not isinstance(d.get("filled", False), bool):
        msg = f"board.vias.filled must be true or false, got {d['filled']!r}"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    if not count:
        return 0, 0.3, False
    return count, measure(d.get("drill"), "board.vias.drill", "mm"), d.get("filled", False)


def _coverage(pct: Any) -> float:
    if pct is None:
        return _COVERAGE_PCT / 100
    if isinstance(pct, bool) or not isinstance(pct, (int, float)) or not 0 < pct <= 100:
        msg = f"board.plane_coverage_pct must be above 0 and at most 100, got {pct!r}"
        raise ValueError(msg)
    return pct / 100


def _assumed(d: dict) -> tuple[str, ...]:
    return (
        *([f"board {_THICKNESS_MM} mm thick"] if d.get("thickness") is None else []),
        *([f"copper on {_COVERAGE_PCT:g} % of every layer"]
          if d.get("plane_coverage_pct") is None else []),
        "still air on both faces", "the part in the middle of a square board",
        "no heat from other parts")


@dataclass(frozen=True)
class BoardSolver:
    """The board model, passed in: this package may not import the solver (#594).

    ``theta(board, pad_mm, power_w, ambient_c)`` is the resistance in K/W from an exposed
    pad of ``pad_mm = (width, length)`` through this board to the air; it raises
    ``ValueError`` for a board or pad it cannot solve. ``band_pct`` is how far off it can
    be."""

    theta: Callable[[Board, tuple[float, float], float, float], float]
    band_pct: float


@dataclass(frozen=True)
class PartThermal:
    """What the caller knows of one part's heat path and loss."""

    pad_mm: tuple[float, float] | None = None
    no_pad: bool = False
    theta_jc: float | None = None
    junction_max: float | None = None
    curves: tuple[Curve, ...] = ()
    on_resistance_drift: float | None = None
    quiescent_drift: float | None = None
    inductor_dcr: float | None = None
    transition_s: float | None = None
    notes: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, d: Any, what: str) -> PartThermal:
        if not isinstance(d, dict):
            msg = f"{what} must be a dict, not {d!r}"
            raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
        refuse_unknown_keys(d, what, (
            "exposed_pad", "theta_jc_bottom", "junction_max", "efficiency",
            "on_resistance_drift", "quiescent_current_drift", "inductor_dcr",
            "transition_time", "notes"))

        def get(key: str, want: str, **how: bool) -> float | None:
            return None if d.get(key) is None else measure(d[key], f"{what}.{key}", want, **how)

        return cls(
            pad_mm=_pad(d.get("exposed_pad"), f"{what}.exposed_pad"),
            no_pad=d.get("exposed_pad") == "none",
            theta_jc=get("theta_jc_bottom", "degC/W", zero_ok=True),
            junction_max=get("junction_max", "degC"),
            curves=curves_from(d.get("efficiency"), f"{what}.efficiency"),
            on_resistance_drift=get("on_resistance_drift", "1/K", signed=True),
            quiescent_drift=get("quiescent_current_drift", "1/K", signed=True),
            inductor_dcr=get("inductor_dcr", "ohm", zero_ok=True),
            transition_s=get("transition_time", "s"),
            notes=tuple(str(n) for n in d.get("notes") or ()))


def _pad(d: Any, what: str) -> tuple[float, float] | None:
    if d is None or d == "none":
        return None
    size = d.get("size") if isinstance(d, dict) else None
    if not isinstance(size, (list, tuple)) or len(size) != 2:
        msg = f'{what} must be {{"size": [width, length], "unit": "mm"}} or "none", not {d!r}'
        raise ValueError(msg)
    refuse_unknown_keys(d, what, ("size", "unit"))
    width, length = (measure({"value": v, "unit": d.get("unit")}, what, "mm") for v in size)
    return width, length


def read_part_thermal(data: Any) -> dict[str, tuple[str, PartThermal]]:
    """``{normalised MPN: (MPN as given, PartThermal)}``. An MPN is matched as a whole:
    another package of the same base part has another pad."""
    if data is None:
        return {}
    if not isinstance(data, dict):
        msg = "part_thermal must be {mpn: {...}}"
        raise ValueError(msg)  # noqa: TRY004 — every spec error is a ValueError
    out: dict[str, tuple[str, PartThermal]] = {}
    for mpn, d in data.items():
        key = normalize_mpn(str(mpn))
        if key in out:
            msg = f"part_thermal names {mpn} twice"
            raise ValueError(msg)
        out[key] = (str(mpn), PartThermal.from_dict(d, f"part_thermal[{str(mpn)!r}]"))
    return out
