"""Crystal load capacitors: are they there, and do they suit the crystal (#876)?

A crystal runs at its marked frequency only with its specified load ``CL`` across it::

    CL = C1 C2 / (C1 + C2) + Cs

Source: ST application note AN2867 rev 25, section 3.3; ``Cs`` is the stray capacitance of
pins and board. Nobody knows ``Cs`` from a schematic, so unless it is given it is taken as
anything from 0 to 10 pF (AN2867's example has 5 pF; the STM32F030 datasheet, section on the
HSE crystal, says "10 pF can be used as a rough estimate"). A finding holds over that whole
range: the capacitors alone exceed ``CL``, or do not reach it even with 10 pF.

``CL`` is in the crystal's datasheet. It is read from ``crystals`` or from a field of the
symbol (``CL``, ``Load Capacitance``). **Without it only the impossible is a finding**: more
than 100 pF on a pin (that datasheet gives 5 to 20 pF as typical; five times that is this
check's own limit, not a standard's), 1000 pF when the frequency is not known to be 1 MHz or
more or a watch crystal's. Everything else is ``not_assessed`` and gives the ``CL`` the
fitted capacitors would suit.

**No capacitors at all is right for a chip that has them inside** (nRF53, STM32WB / WL per
ST's AN5042, many radio modules). It is a finding only beside a part known to need them:
the STM32 families in ``_NEEDS_EXTERNAL``. A capacitor on one side only is always one.

Only a crystal whose two sides reach one chip is judged, through a series resistor of at most
1 kohm. A resonator has its capacitors inside and an oscillator needs none: both are left out.
"""
from __future__ import annotations

import math
import re

from silkrein.analysis.analysis.check_rows import (
    finding,
    fine,
    net_role,
    report,
    unknown,
)
from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _is_dnp,
    _is_test_point,
    _passive_kind,
    _prefix,
    _symbol,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import _far_net, _farads, _series_nets

STRAY_MAX_PF = 10.0
#: How far the load may be from CL when the stray capacitance is stated.
TOLERANCE = 0.20
#: Tolerance of the capacitors themselves, when it is not.
_CAP_TOLERANCE = 0.05
PLAUSIBLE_MAX_PF, PLAUSIBLE_MAX_ANY_PF = 100.0, 1000.0

_CRYSTAL = re.compile(r"crystal|xtal", re.IGNORECASE)
_NOT_A_CRYSTAL = re.compile(r"resonator|oscillator|(?:^|[^a-z])(?:osc|[tv]c?xo|xo)(?:[^a-z]|$)",
                            re.IGNORECASE)
#: STM32 with no load capacitors on the chip. The wireless ones (WB, WL, WBA) have them.
_NEEDS_EXTERNAL = re.compile(r"STM32(?:F[0-47]|G[04]|L[0145]|H7)", re.IGNORECASE)
_FREQUENCY = re.compile(r"(\d+(?:\.\d+)?)\s*([kKM])(?:Hz|HZ|hz)?")
_LOAD_FIELD = re.compile(r"cl|c_?load|load[ _]?cap(?:acitance)?", re.IGNORECASE)
_INPUTS = frozenset({"load_pf", "stray_pf"})


def _hertz(value) -> float | None:
    m = _FREQUENCY.search(str(value or ""))
    return float(m[1]) * (1e6 if m[2] == "M" else 1e3) if m else None


def _plausible_max(hz: float | None) -> float:
    tuning_fork = hz is not None and 30e3 <= hz <= 40e3
    return PLAUSIBLE_MAX_PF if tuning_fork or (hz or 0) >= 1e6 else PLAUSIBLE_MAX_ANY_PF


def _kind(comp: dict) -> str | None:
    """``crystal``, ``unknown`` for a Y / X part that does not say, or ``None``."""
    words = f"{_symbol(comp)} {comp.get('value') or ''} {comp.get('description') or ''}"
    if _NOT_A_CRYSTAL.search(f"{words} {comp.get('footprint') or ''}"):
        return None
    if _CRYSTAL.search(words):
        return "crystal"
    if _prefix(comp.get("ref", "")) not in ("Y", "X", "XTAL"):
        return None
    if _CRYSTAL.search(comp.get("footprint") or ""):
        return "crystal"
    return "unknown" if _hertz(comp.get("value")) else None


def _positive(name: str, value, *, zero: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) \
            or not math.isfinite(value) or value < 0 or (value == 0 and not zero):
        msg = f"{name} must be a number of pF above 0, not {value!r}"
        raise ValueError(msg)
    return float(value)


def _given(graph: NetGraph, crystals: dict | None) -> dict[str, dict[str, float]]:
    out = {}
    for ref, row in (crystals or {}).items():
        if ref not in graph.components:
            msg = f"crystals names no part: {ref}"
            raise ValueError(msg)
        if not isinstance(row, dict) or not row or set(row) - _INPUTS:
            msg = f"crystals[{ref!r}] must be a dict of {sorted(_INPUTS)}, not {row!r}"
            raise ValueError(msg)
        out[ref] = {k: _positive(f"crystals[{ref!r}].{k}", v, zero=k == "stray_pf")
                    for k, v in row.items()}
    return out


def _field_load(comp: dict) -> float | None:
    """CL in pF from a field of the symbol; a bare number is pF."""
    for key, value in (comp.get("properties") or {}).items():
        if _LOAD_FIELD.fullmatch(str(key).strip()):
            if farads := _farads(value):
                return farads * 1e12
            if re.fullmatch(r"\s*\d+(\.\d+)?\s*", str(value)):
                return float(value) or None
    return None


class _Leg:
    """One side of the crystal: its nets, its chips and its capacitors."""

    def __init__(self, graph: NetGraph, ref: str, net: str):
        self.nets = _series_nets(graph, net)
        self.chips: set[str] = set()
        self.caps: list[tuple[str, str | None]] = []      # (ref, far net)
        for member in self.nets:
            for other in sorted({n["ref"] for n in graph.nodes_on(member)} - {ref}):
                comp = graph.components.get(other, {})
                kind = _passive_kind(comp)
                if _is_dnp(comp) or _is_test_point(comp):
                    continue
                if kind == "C":
                    self.caps.append((other, _far_net(graph, other, member)))
                elif kind is None and not _is_connector(comp):
                    self.chips.add(other)


def _legs(graph: NetGraph, ref: str) -> list[_Leg]:
    """The two sides, without ground and without pins that go nowhere (the case)."""
    nets = sorted({net for _pin, net in graph.pins_of(ref)
                   if net_role(graph, net) not in ("ground", "power")
                   and {n["ref"] for n in graph.nodes_on(net)} != {ref}})
    legs = [_Leg(graph, ref, net) for net in nets]
    # a case on a ground nobody named: only capacitors and other parts' returns, no
    # series path; it is the far side of the load capacitors, never a leg
    returns = {far for leg in legs for _c, far in leg.caps}
    return [leg for leg in legs if not returns & set(leg.nets)] if len(legs) > 2 else legs


def _load_caps(graph: NetGraph, legs: list[_Leg]) -> tuple[list[list[str]], str | None]:
    """The load capacitors of each side, and why one could not be read as such."""
    own = {n for leg in legs for n in leg.nets}
    far = [{f for _c, f in leg.caps if f not in own} for leg in legs]
    shared = far[0] & far[1]
    sides = []
    for leg in legs:
        side = []
        for cap, to in leg.caps:
            if to in own:
                continue                    # across the crystal: part of the stray
            if to is None or (net_role(graph, to) != "ground" and to not in shared):
                return [], f"{cap} goes to {to}, which is not known to be ground"
            side.append(cap)
        sides.append(side)
    return sides, None


def _missing(graph: NetGraph, chip: str, sides: list[list[str]], legs: list[_Leg]) -> dict:
    value = graph.components.get(chip, {}).get("value")
    if any(sides):
        have, lack = (0, 1) if sides[0] else (1, 0)
        return finding(f"only one side has a load capacitor ({', '.join(sides[have])}); the "
                       f"side on {legs[lack].nets[0]} has none")
    if _NEEDS_EXTERNAL.search(f"{value} {graph.components.get(chip, {}).get('lib_id')}"):
        return finding(f"no load capacitor on either side, and {chip} ({value}) has none "
                       "inside. Fit two, each about 2 x (CL - stray)")
    return unknown(f"no load capacitors: right only if {chip} ({value}) has them inside",
                   f"whether {chip} has load capacitors on the chip, from its datasheet")


def _against_cl(series: float, load: float, stray: float | None, *, inside: bool) -> dict:
    """The fitted capacitors against CL, all in pF."""
    low = series * (1 - _CAP_TOLERANCE)
    high = series * (1 + _CAP_TOLERANCE) + STRAY_MAX_PF
    want = f"fit about {max(2 * (load - (5.0 if stray is None else stray)), 0):.3g} pF each"
    if stray is not None:
        total = series + stray
        if abs(total / load - 1) <= TOLERANCE:
            return fine(load_seen_pf=round(total, 2))
        too_low, said = total < load, f"{total:.3g} pF with {stray:g} pF of stray"
    elif low <= load <= high:
        return fine(right_at_stray_pf=round(max(load - series, 0.0), 2))
    else:
        too_low = high < load
        said = (f"at most {high:.3g} pF, stray included" if too_low
                else f"{series:.3g} pF before any stray")
    if too_low and not inside:
        return unknown(f"the load is {said}, below the crystal's {load:g} pF; the chip may add "
                       "the rest inside", "whether the chip has load capacitors inside")
    return finding(f"the load is {said}, and the crystal is specified for {load:g} pF: it runs "
                   f"off frequency and may not start. If the stray is about 5 pF, {want}"
                   if stray is None else
                   f"the load is {said}, and the crystal is specified for {load:g} pF: it runs "
                   f"off frequency and may not start. {want.capitalize()}", severity="warning")


def _judge(graph: NetGraph, ref: str, given: dict[str, float]) -> dict:
    if _kind(graph.components[ref]) == "unknown":
        return unknown("neither symbol nor footprint says whether this is a crystal, a "
                       "resonator or an oscillator", "a crystal symbol or footprint")
    legs = _legs(graph, ref)
    if len(legs) != 2:
        return unknown(f"{len(legs)} of its nets lead to another part and are no ground; a "
                       "crystal has two", "both sides of the crystal wired to its chip")
    chips = legs[0].chips & legs[1].chips
    if len(chips) != 1:
        return unknown("its two sides do not lead to one and the same chip, so the circuit is "
                       "not one this check knows", "the oscillator's circuit")
    chip = chips.pop()
    sides, why = _load_caps(graph, legs)
    if why:
        return unknown(why, "what the far side of that capacitor is", chip=chip)
    return {"chip": chip, "capacitors": sides,
            **(_values(graph, ref, chip, sides, given) if all(sides)
               else _missing(graph, chip, sides, legs))}


def _values(graph: NetGraph, ref: str, chip: str, sides: list[list[str]],
            given: dict[str, float]) -> dict:
    """The verdict on the capacitors' values, with one or more on each side."""
    comp = graph.components[ref]
    values = {c: _farads(graph.components[c].get("value")) for side in sides for c in side}
    if lost := [c for c, v in values.items() if not v]:
        text = graph.components[lost[0]].get("value")
        return unknown(f"the value of {lost[0]} ({text}) could not be read",
                       f"a value in pF for {lost[0]}")
    c1, c2 = (sum(values[c] for c in side) * 1e12 for side in sides)
    row = {"c1_pf": round(c1, 3), "c2_pf": round(c2, 3)}
    limit = _plausible_max(_hertz(comp.get("value")))
    if max(c1, c2) > limit:
        big = ", ".join(f"{c} ({graph.components[c].get('value')})"
                        for c in sides[0 if c1 > limit else 1])
        return {**row, **finding(
            f"{big} is over the {limit:g} pF this check takes as possible: "
            "load capacitors are 5 to 20 pF as a rule. Check the unit of the value")}
    series = c1 * c2 / (c1 + c2)
    load = given.get("load_pf") or _field_load(comp)
    if load is None:
        return {**row, **unknown(
            "the crystal's load capacitance CL is not stated; these capacitors suit a CL of "
            f"{series:.3g} to {series + STRAY_MAX_PF:.3g} pF, for 0 to {STRAY_MAX_PF:g} pF of "
            "stray", f"crystals.{ref}.load_pf")}
    known = bool(_NEEDS_EXTERNAL.search(
        f"{graph.components[chip].get('value')} {graph.components[chip].get('lib_id')}"))
    return {**row, "load_pf": load,
            **_against_cl(series, load, given.get("stray_pf"), inside=known)}


def check_crystal_load(graph: NetGraph, *, crystals: dict[str, dict] | None = None) -> dict:
    """Judge the load capacitors of every crystal of an annotated ``graph``.

    ``crystals`` is ``{"Y1": {"load_pf": 12.5, "stray_pf": 4}}``, either key optional: the CL
    of the crystal's datasheet and the stray capacitance per crystal. ``{status, crystals,
    findings, not_assessed}``; a ``not_assessed`` row has a ``reason`` and what it ``needs``.
    Raises ``ValueError`` on a part that is not there or a figure that is no number of pF."""
    given = _given(graph, crystals)
    rows = [{"ref": ref, "value": comp.get("value"), **_judge(graph, ref, given.get(ref, {}))}
            for ref, comp in sorted(graph.components.items())
            if not _is_dnp(comp) and _kind(comp) and graph.pins_of(ref)]
    return report("crystals", rows, "no crystal recognised by its symbol or footprint")


__all__ = ["PLAUSIBLE_MAX_PF", "STRAY_MAX_PF", "TOLERANCE", "check_crystal_load"]
