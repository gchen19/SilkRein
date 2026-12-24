"""#595 — what ``compare_solutions`` is asked, read and checked.

The spec, the same for every candidate::

    {"operating_point": {                                   # as in triage_parts (#590)
       "input_voltage":  {"min": 10.8, "max": 13.2, "unit": "V"},
       "output_voltage": {"value": 3.3, "unit": "V"},       # below zero for an inverting one
       "load_current":   {"min": 0, "max": 2, "unit": "A"},
       "frequency":      {"value": 500, "unit": "kHz"},     # optional: what it is set to
       "ambient":        {"min": -20, "max": 60, "unit": "C"}},          # optional
     "build": {"boards": 500, "attrition_pct": 2},
     "currency": {"base": "USD", "rates": {"EUR": 1.08}},   # optional
     "targets": {                                           # optional, see ASSUMED
       "inductor_ripple_pct": 30,                           # of the inductor's mean current
       "output_ripple": {"value": 20, "unit": "mV"},        # peak to peak
       "input_ripple":  {"value": 200, "unit": "mV"},
       "load_step": {"current": {"value": 1, "unit": "A"},
                     "deviation": {"value": 100, "unit": "mV"}},
       "bias_left_at_rated_pct": 20},                       # of an unknown class II capacitor
     "limits": {"height_mm": 2.5, "area_mm2": 150, "part_count": 12,
                "cost_per_board": {"value": 2.5, "currency": "USD"},
                "stock_boards": 500},                       # the build's boards if not given
     "priorities": ["cost_per_board", "area_mm2"]}

A candidate::

    {"part": <a part record>, "kind": "buck",               # one of KINDS
     "name": "...",                                         # its part number if not given
     # what its datasheet says and no listing does, every one optional:
     "switching_frequency": {"min": 430, "max": 570, "unit": "kHz"},
     "current_limit": {"min": 3.5, "max": 5.5, "unit": "A",
                       "senses": "peak"},                   # or "valley", as its text says
     "inductance_range": {"min": 2.2, "max": 4.7, "unit": "uH"},        # its own table's,
     "output_capacitance_range": {"min": 20, "max": 68, "unit": "uF"},  # as printed
     "feedback_voltage": {"value": 0.8, "unit": "V"},
     "synchronous": true, "efficiency_pct": 88,
     "min_output_capacitance": {"value": 1, "unit": "uF"},  # effective, not as printed
     "min_input_capacitance":  {"value": 1, "unit": "uF"},
     "bootstrap_capacitance":  {"value": 100, "unit": "nF"},
     "crossover_frequency": {"value": 40, "unit": "kHz"},
     "internal":   ["inductor", "compensation"],            # roles inside the part
     "not_needed": ["diode"],                               # roles its datasheet rules out
     "external_parts": [{"role": "inductor", "part": <a record>, "ref": "L1", "qty": 1,
                         "value": "4.7uH", "footprint": "Inductor_SMD:L_Bourns-SRN4018",
                         "height_mm": 1.8, "courtyard_mm2": 21.2}],
     "parts_complete": false,                               # true: the list above is all
     "application_circuit": {...}}                          # extract-circuit's saved output

A key that is not in these shapes is an error, and so is a number whose unit neither it nor
its name says.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any

from silkrein.parts.footprints.triage_board import measure
from silkrein.parts.footprints.triage_conditions import OperatingPoint
from silkrein.parts.footprints.triage_model import Build, Currency, _positive
from silkrein.parts.footprints.triage_units import refuse_unknown_keys

Span = tuple[float, float]

#: What a candidate is, with the part class whose fields its listing is read by.
KINDS = {"buck": "buck", "boost": "boost", "inverting": "buck_boost",
         "buck_boost": "buck_boost", "ldo": "ldo", "module": "power_module"}
SWITCHERS = ("buck", "boost", "inverting", "buck_boost")
#: The current that a switch current limit is on: the inductor's highest, or its lowest.
SENSES = ("peak", "valley")
#: What an external part is for.
ROLES = ("inductor", "input_capacitor", "output_capacitor", "feedback_top", "feedback_bottom",
         "bootstrap", "compensation", "diode", "bypass", "other")
#: Targets nobody stated, and what is then taken. Each is named in ``assumed``.
ASSUMED = {"inductor_ripple_pct": 30.0, "output_ripple_pct": 1.0, "input_ripple_pct": 2.0,
           "bias_left_at_rated_pct": 20.0, "efficiency_pct": 85.0, "divider_bottom": 10e3}
#: What a solution can be limited and ranked on; all of them "less is better" but the last.
METRICS = ("cost_per_board", "area_mm2", "height_mm", "part_count", "stock_boards")
_DEFAULT_PRIORITIES = METRICS[:4]


def refuse(msg: str) -> None:
    raise ValueError(msg)


def _dict(d: Any, what: str, keys: tuple[str, ...]) -> dict:
    if not isinstance(d, dict):
        refuse(f"{what} must be a dict of {', '.join(keys)}, not {d!r:.60}")
    refuse_unknown_keys(d, what, keys)
    return {k: v for k, v in d.items() if v is not None}


def span_of(d: Any, what: str, unit: str) -> Span:
    """``{"value"}``, with a ``tolerance_pct`` if there is one, or ``{"min", "max"}``."""
    d = _dict(d, what, ("value", "tolerance_pct", "min", "max", "unit"))
    ends = ("value",) if "value" in d else ("min", "max")
    if ("value" in d and ("min" in d or "max" in d)) or not all(k in d for k in ends):
        refuse(f'{what} must be {{"value", "unit", "tolerance_pct"}} or {{"min", "max", "unit"}}')
    lo, hi = (measure({"value": d[k], "unit": d.get("unit")}, what, unit)
              for k in (ends[0], ends[-1]))
    if lo > hi:
        refuse(f"{what}: min {lo:g} is above max {hi:g}")
    pct = d.get("tolerance_pct", 0)
    if "tolerance_pct" in d and ("value" not in d or _positive(
            pct, f"{what}.tolerance_pct", zero_ok=True) >= 100):
        refuse(f"{what}.tolerance_pct goes with a value, and is below 100")
    return lo * (1 - pct / 100), hi * (1 + pct / 100)


Limits = tuple[float | None, float | None]


def _limit_span(d: Any, what: str, unit: str) -> Limits:
    """``{"min", "max", "unit"}`` of which one end may be missing."""
    d = _dict(d, what, ("min", "max", "unit"))
    if "min" not in d and "max" not in d:
        refuse(f'{what} must be {{"min", "max", "unit"}} or one end of it: a typical value '
               f"alone is no limit")
    lo, hi = (measure({"value": d[k], "unit": d.get("unit")}, what, unit) if k in d else None
              for k in ("min", "max"))
    if lo is not None and hi is not None and lo > hi:
        refuse(f"{what}: min is above max")
    return lo, hi


# --- the spec ---------------------------------------------------------------

@dataclass(frozen=True)
class Targets:
    """What the sizing aims at. ``stated`` are the caller's; the rest are :data:`ASSUMED`."""

    inductor_ripple: float
    bias_left: float
    output_ripple: float | None = None
    input_ripple: float | None = None
    step: tuple[float, float] | None = None     # (A, V)
    stated: frozenset[str] = frozenset()

    @classmethod
    def from_dict(cls, d: Any) -> Targets:
        d = _dict(d or {}, "targets", ("inductor_ripple_pct", "output_ripple", "input_ripple",
                                       "load_step", "bias_left_at_rated_pct"))
        pct = {}
        for key in ("inductor_ripple_pct", "bias_left_at_rated_pct"):
            pct[key] = _positive(d.get(key, ASSUMED[key]), f"targets.{key}")
            if pct[key] > (200 if key == "inductor_ripple_pct" else 100):
                refuse(f"targets.{key}: {pct[key]:g}% is out of range")
        step = None
        if "load_step" in d:
            s = _dict(d["load_step"], "targets.load_step", ("current", "deviation"))
            step = (measure(s.get("current"), "targets.load_step.current", "A"),
                    measure(s.get("deviation"), "targets.load_step.deviation", "V"))
        return cls(pct["inductor_ripple_pct"] / 100, pct["bias_left_at_rated_pct"] / 100,
                   **{k: measure(d[k], f"targets.{k}", "V") for k in (
                       "output_ripple", "input_ripple") if k in d},
                   step=step, stated=frozenset(d))


@dataclass(frozen=True)
class Spec:
    """The project's side of the comparison."""

    vin: Span
    vout: Span                      # its size; ``negative`` has the sign
    vout_nominal: float
    negative: bool
    load: Span
    build: Build
    targets: Targets
    limits: dict[str, float]
    priorities: tuple[str, ...]
    currency: Currency | None
    frequency: Span | None
    ambient: Span | None
    stated: dict = field(default_factory=dict)      # as the caller wrote it

    @classmethod
    def from_dict(cls, d: Any) -> Spec:
        d = _dict(d, "spec", ("operating_point", "build", "currency", "targets", "limits",
                              "priorities"))
        if "build" not in d:
            refuse('the spec needs a build, such as {"boards": 500}: cost, leftovers and '
                   "stock are those of a build")
        if isinstance(d["build"], dict) and d["build"].get("qty_per_board") is not None:
            refuse("build takes no qty_per_board here: each part's own quantity counts")
        point = OperatingPoint.from_dict(d.get("operating_point"))
        asked = point.asked if point else {}
        missing = [k for k, w in (("input_voltage", "supply"), ("output_voltage", "output voltage"),
                                  ("load_current", "load")) if w not in asked]
        if missing:
            refuse(f"operating_point needs {', '.join(missing)}: the parts are sized for it")
        vin, out, load = (asked[w].span for w in ("supply", "output voltage", "load"))
        if vin[0] <= 0:
            refuse("operating_point.input_voltage must be above 0")
        if out[0] <= 0 <= out[1]:
            refuse("operating_point.output_voltage must not reach 0")
        if load[1] <= 0:
            refuse("operating_point.load_current must be above 0 at its maximum")
        size = sorted(abs(v) for v in out)
        nominal = asked["output voltage"].nominal
        currency = Currency.from_dict(d.get("currency"))
        build = Build.from_dict(d["build"])
        return cls(
            vin=vin, vout=(size[0], size[1]), negative=out[1] < 0,
            vout_nominal=abs(nominal) if nominal is not None else sum(size) / 2, load=load,
            build=build, targets=Targets.from_dict(d.get("targets")),
            limits=_limits(d.get("limits"), currency, build),
            priorities=_priorities(d.get("priorities")), currency=currency,
            frequency=asked["frequency"].span if "frequency" in asked else None,
            ambient=asked["ambient"].span if "ambient" in asked else None, stated=d)


def _limits(d: Any, currency: Currency | None, build: Build) -> dict[str, float]:
    d = _dict(d or {}, "limits", METRICS)
    out: dict[str, float] = {"stock_boards": build.boards}
    for key, value in d.items():
        if key != "cost_per_board":
            out[key] = _positive(value, f"limits.{key}", zero_ok=key == "stock_boards")
            continue
        cost = _dict(value, "limits.cost_per_board", ("value", "currency"))
        base = currency.base if currency else None
        code = str(cost.get("currency") or "").strip().upper()
        if not code:
            refuse('limits.cost_per_board needs its currency: {"value": 2.5, "currency": "USD"}')
        if base and code != base:
            refuse(f"limits.cost_per_board is in {code}, and the comparison in {base}")
        out[key] = _positive(cost.get("value"), "limits.cost_per_board.value")
    return out


def _priorities(names: Any) -> tuple[str, ...]:
    if names is None:
        return _DEFAULT_PRIORITIES
    if not isinstance(names, (list, tuple)) or not names:
        refuse(f"priorities must be a list of {', '.join(METRICS)}")
    unknown = [str(n) for n in names if n not in METRICS]
    if unknown:
        refuse(f"priorities: unknown {', '.join(unknown)} (known: {', '.join(METRICS)})")
    return tuple(dict.fromkeys([*names, *_DEFAULT_PRIORITIES]))


# --- the candidates ---------------------------------------------------------

_EXTERNAL = ("role", "part", "ref", "qty", "value", "footprint", "height_mm", "courtyard_mm2",
             "effective_capacitance")
_CANDIDATE = ("part", "kind", "name", "switching_frequency", "current_limit", "feedback_voltage",
              "inductance_range", "output_capacitance_range",
              "synchronous", "efficiency_pct", "min_output_capacitance", "min_input_capacitance",
              "bootstrap_capacitance", "crossover_frequency", "internal", "not_needed",
              "external_parts", "parts_complete", "application_circuit", "footprint",
              "height_mm", "courtyard_mm2")


@dataclass(frozen=True)
class External:
    """One entry of the caller's own list."""

    role: str
    part: dict | None
    ref: str | None
    qty: int
    value: str | None
    given: dict                     # footprint, height_mm, courtyard_mm2, effective_capacitance


@dataclass(frozen=True)
class Candidate:
    name: str
    kind: str
    part: dict
    given: dict                     # the regulator's own footprint, height_mm, courtyard_mm2
    frequency: Span | None
    current_limit: Limits
    senses: str | None              # which current the limit is on: SENSES; None: not said
    inductance: Limits              # what its datasheet allows
    printed_output: Limits          # farads as printed, all the output capacitors together
    feedback_voltage: float | None
    synchronous: bool | None
    efficiency: float | None
    capacitance: dict[str, float]   # by role: the least that must be effective, or the value
    crossover: float | None
    internal: frozenset[str]
    not_needed: frozenset[str]
    externals: tuple[External, ...]
    complete: bool
    circuit: Any


def as_record(raw: Any, what: str) -> dict:
    """A part record with a part number, or a bare part number."""
    if isinstance(raw, str) and raw.strip():
        return {"mpn": raw.strip()}
    if hasattr(raw, "to_dict"):
        raw = raw.to_dict()
    if not isinstance(raw, dict) or not str(raw.get("mpn") or "").strip():
        refuse(f"{what} must be a part record with an mpn, or a part number, not {raw!r:.60}")
    _shape(raw, what)
    return raw


#: What a record's own fields and those of its offers may be, where they are there.
_SHAPES = {"mpn": str, "source": str, "currency": str, "product_status": str,
           "parameters": dict, "price_breaks": (list, tuple), "vendor_offers": (list, tuple),
           "packagings": (list, tuple), "sources": (list, tuple)}


def _shape(record: dict, what: str) -> None:
    """Refuse a record that no search returns, by the field that is wrong."""
    for key, kind in _SHAPES.items():
        if record.get(key) is not None and not isinstance(record[key], kind):
            name = (kind[0] if isinstance(kind, tuple) else kind).__name__
            refuse(f"{what}: {key} is no {name}")
    for name, value in (record.get("parameters") or {}).items():
        if isinstance(value, (dict, list, tuple)):
            refuse(f"{what}: parameter {name!s:.40} is no text")
    for key in ("vendor_offers", "packagings"):
        for offer in record.get(key) or ():
            if not isinstance(offer, dict):
                refuse(f"{what}: {key} has an entry that is no dict")
            _shape(offer, what)


_FAR = 1e30


def refuse_non_finite(x: Any, what: str) -> None:
    """NaN and infinity compare as nothing does, and JSON has neither. What is far outside
    of any real figure becomes one of them in a product."""
    if isinstance(x, (int, float)) and not abs(x) < _FAR:
        refuse(f"{what}: {x} is no number to work with")
    if isinstance(x, dict):
        for k, v in x.items():
            refuse_non_finite(v, f"{what}.{k}")
    elif isinstance(x, (list, tuple)):
        for i, v in enumerate(x):
            refuse_non_finite(v, f"{what}[{i}]")


def _sizes(d: dict, what: str) -> dict:
    """The caller's figures for one part; a size is in the unit its name says."""
    out = {k: _positive(d[k], f"{what}.{k}") for k in ("height_mm", "courtyard_mm2") if k in d}
    if "footprint" in d:
        if not isinstance(d["footprint"], str) or not d["footprint"].strip():
            refuse(f"{what}.footprint must be a footprint's name")
        out["footprint"] = d["footprint"].strip()
    if "effective_capacitance" in d:
        out["effective_capacitance"] = d["effective_capacitance"]
    return out


def _roles(names: Any, what: str) -> frozenset[str]:
    if names is None:
        return frozenset()
    if not isinstance(names, (list, tuple)) or any(str(n) not in ROLES for n in names):
        refuse(f"{what} must be a list of {', '.join(ROLES)}, not {names!r:.80}")
    return frozenset(names)


def _external(d: Any, what: str) -> External:
    d = _dict(d, what, _EXTERNAL)
    if not isinstance(d.get("role"), str) or d["role"] not in ROLES:
        refuse(f"{what}.role must be one of {', '.join(ROLES)}, not {d.get('role')!r}")
    qty = d.get("qty", 1)
    if isinstance(qty, bool) or not isinstance(qty, int) or qty < 1:
        refuse(f"{what}.qty must be a whole number of 1 or more, not {qty!r}")
    if "part" not in d and "value" not in d:
        refuse(f"{what} needs a part or a value")
    return External(
        role=d["role"], part=as_record(d["part"], f"{what}.part") if "part" in d else None,
        ref=str(d["ref"]) if "ref" in d else None, qty=qty,
        value=str(d["value"]) if "value" in d else None, given=_sizes(d, what))


def _flag(d: dict, key: str, what: str) -> bool | None:
    if key in d and not isinstance(d[key], bool):
        refuse(f"{what}.{key} must be true or false, not {d[key]!r}")
    return d.get(key)


def _current_limit(d: Any, what: str) -> tuple[Limits, str | None]:
    d = _dict(d, what, ("min", "max", "unit", "senses"))
    senses = d.pop("senses", None)
    if senses not in (None, *SENSES):
        refuse(f"{what}.senses must be one of {', '.join(SENSES)}, not {senses!r:.60}")
    return _limit_span(d, what, "A"), senses


def read_candidate(raw: Any, nth: int) -> Candidate:
    what = f"candidates[{nth}]"
    d = _dict(raw, what, _CANDIDATE)
    part = as_record(d.get("part"), f"{what}.part")
    name = str(d.get("name") or part["mpn"]).strip()
    what = name
    if not isinstance(d.get("kind"), str) or d["kind"] not in KINDS:
        refuse(f"{what}: kind must be one of {', '.join(KINDS)}, not {d.get('kind')!r}")
    efficiency = d.get("efficiency_pct")
    if efficiency is not None and not 10 <= _positive(efficiency, f"{what}.efficiency_pct") <= 100:
        refuse(f"{what}.efficiency_pct: {efficiency:g} % is no efficiency")
    listed = d.get("external_parts") or []
    if not isinstance(listed, (list, tuple)):
        refuse(f"{what}.external_parts must be a list")
    internal, spare = _roles(d.get("internal"), f"{what}.internal"), _roles(
        d.get("not_needed"), f"{what}.not_needed")
    externals = tuple(_external(e, f"{what}.external_parts[{i}]") for i, e in enumerate(listed))
    if both := sorted({e.role for e in externals} & (internal | spare)):
        refuse(f"{what}: {', '.join(both)} is in external_parts, and said not to be outside")
    limit, senses = _current_limit(d["current_limit"], f"{what}.current_limit") \
        if "current_limit" in d else ((None, None), None)
    ranges = [_limit_span(d[key], f"{what}.{key}", unit) if key in d else (None, None)
              for key, unit in (("inductance_range", "H"), ("output_capacitance_range", "F"))]
    return Candidate(
        name=name, kind=d["kind"], part=part, given=_sizes(d, what),
        frequency=span_of(d["switching_frequency"], f"{what}.switching_frequency", "Hz")
        if "switching_frequency" in d else None,
        current_limit=limit, senses=senses, inductance=ranges[0], printed_output=ranges[1],
        feedback_voltage=measure(d["feedback_voltage"], f"{what}.feedback_voltage", "V")
        if "feedback_voltage" in d else None,
        synchronous=_flag(d, "synchronous", what),
        efficiency=None if efficiency is None else efficiency / 100,
        capacitance={role: measure(d[key], f"{what}.{key}", "F") for role, key in (
            ("output_capacitor", "min_output_capacitance"),
            ("input_capacitor", "min_input_capacitance"),
            ("bootstrap", "bootstrap_capacitance")) if key in d},
        crossover=measure(d["crossover_frequency"], f"{what}.crossover_frequency", "Hz")
        if "crossover_frequency" in d else None,
        internal=internal | ({"inductor"} if d["kind"] == "module" else set()),
        not_needed=spare, externals=externals,
        complete=bool(_flag(d, "parts_complete", what)), circuit=d.get("application_circuit"))


def finite(x: Any) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


__all__ = ["ASSUMED", "KINDS", "METRICS", "ROLES", "SENSES", "SWITCHERS", "Candidate", "External",
           "Limits", "Span", "Spec", "Targets", "as_record", "finite", "read_candidate", "refuse",
           "refuse_non_finite", "span_of"]
