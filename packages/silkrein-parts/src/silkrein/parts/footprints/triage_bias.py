"""A ceramic capacitor's capacitance at the voltage across it (#713).

A listing gives the capacitance at no bias. A class-II ceramic (X5R, X7R, Y5V) loses part
of it under a DC voltage, a small 10 uF / 6.3 V part more than half at 5 V, and how much
depends on the part, not on its code. So where the spec states the voltage across the
capacitor (``operating_point.supply``, ``input_voltage`` or ``output_voltage``, whichever rail
it is on; of several the highest), a pass on ``capacitance`` is *marginal* until the part's
record says what is left there, in one of the two forms ``compare_solutions`` takes too
(:mod:`.solution.derating`):

* ``dc_bias_curve`` ``{"unit": "V", "points": [[0, 1.0], [5, 0.42], ...]}``, or
* ``effective_capacitance`` ``{"value": 4.2, "unit": "uF", "at": {"value": 5, "unit": "V"}}``,
  which also holds below its voltage.

The constraint is then judged, and the part ranked, on that value. ``compare_solutions``
assumes a loss where neither is given, to size with; a check here does not, and neither
does it take anything off for tolerance or temperature.

* A class-I ceramic (C0G, NP0, U2J) keeps its capacitance: its check stands. A listing with
  no dielectric could be either, and is marginal.
* ``<=`` stands too: bias only takes capacitance away.
* ``==`` names the nominal part to buy. It passes where the value under bias passes as well,
  and is marginal, not a miss, where that one is off the target.
"""
from __future__ import annotations

from silkrein.parts.footprints.solution.derating import (
    _curve,
    _dielectric,
    _on_curve,
    _stated,
)
from silkrein.parts.footprints.triage_checks import (
    _STATUS_ORDER,
    CandidateEvaluation,
    Check,
    _check_constraint,
)
from silkrein.parts.footprints.triage_model import (
    Constraint,
    PartRequirement,
    _ranking_constraint,
)
from silkrein.parts.footprints.triage_units import Quantity, tidy

_FIELD = "capacitance"
_ON_RAIL = ("supply", "output voltage")
_GIVE = "effective_capacitance or dc_bias_curve"


def _volts(req: PartRequirement) -> float | None:
    """The highest voltage across the capacitor, ``None`` where the spec states none."""
    point = req.point() if req.part_class == "mlcc" else {}
    return max((abs(v) for w in _ON_RAIL if w in point for v in point[w].span), default=None)


def keeps_capacitance(dielectric: object) -> bool | None:
    """Is it a class-I ceramic? ``None`` where the text names no dielectric this knows."""
    kind = _dielectric(str(dielectric or ""), None)
    return None if isinstance(kind, str) else not kind[0]


def _under_bias(candidate: dict, nominal: Quantity, volts: float) -> Quantity | str:
    """What the record says is left at ``volts``, or why that is not known."""
    mpn, why = str(candidate.get("mpn") or "?"), f"its record has no {_GIVE}"
    try:
        if (raw := candidate.get("effective_capacitance")) is not None:
            got = _stated(raw, volts, mpn)
            if not isinstance(got, str):
                return Quantity(tidy(got), "F")
            why = got
        if (raw := candidate.get("dc_bias_curve")) is not None:
            share = _on_curve(_curve(raw, mpn), volts)
            if share is not None:
                return Quantity(tidy(nominal.value * share), "F")
            why = f"its DC bias curve ends below {volts:g} V"
    except ValueError as exc:
        why = str(exc)
    return why


def _why_open(fields: dict, volts: float, why: str) -> str:
    said, rated = fields.get("dielectric"), fields.get("voltage_rating")
    head = (f"whether {said} loses capacitance under a DC voltage is not known" if said else
            "no dielectric is given, and most ceramics lose capacitance under a DC voltage"
            ) if keeps_capacitance(said) is None else \
        f"{said} loses capacitance under a DC voltage"
    share = (f", {volts / rated.value:.0%} of its {rated.display()} rating"
             if isinstance(rated, Quantity) and rated.unit == "V" and rated.value > 0 else "")
    return (f"{head}: the listed value holds at 0 V, the project has {volts:g} V across it"
            f"{share}, and {why}")


def _add(chk: Check, note: str) -> None:
    chk.note = "; ".join(t for t in (chk.note, note) if t)


def _judge_biased(chk: Check, con: Constraint, value: Quantity, note: str) -> None:
    """The check on what the part has under bias."""
    judged = _check_constraint(con, {_FIELD: value})
    if con.op == "==":
        if chk.status == "meets" and judged.status != "meets":
            chk.status = "marginal"
    else:
        chk.actual = judged.actual
        if _STATUS_ORDER[judged.status] > _STATUS_ORDER[chk.status]:
            chk.status, chk.note = judged.status, judged.note
    _add(chk, note)


def hold_to_bias(req: PartRequirement, evaluation: CandidateEvaluation, candidate: dict,
                 fields: dict, sources: dict) -> None:
    """Hold one part's ``capacitance`` to the voltage across it, and rank it on the value it
    has there. Changes the evaluation, ``fields`` and ``sources`` in place."""
    volts, nominal = _volts(req), fields.get(_FIELD)
    held = [(con, chk) for con, chk in zip(req.constraints, evaluation.checks, strict=False)
            if con.field == _FIELD and con.op != "<="]
    if not volts or not held or not isinstance(nominal, Quantity) \
            or keeps_capacitance(fields.get("dielectric")):
        return
    left, source = _under_bias(candidate, nominal, volts), sources.get(_FIELD, {})
    if isinstance(left, Quantity):
        note = (f"{left.display()} at the project's {volts:g} V by the record's own figures, "
                f"{nominal.display()} at 0 V")
        for con, chk in held:
            _judge_biased(chk, con, left, note)
        ranked = _ranking_constraint(req, _FIELD)
        if ranked is not None and ranked.op in (">=", "range"):
            fields[_FIELD] = left
        sources[_FIELD] = {**source, "operating_point": {"shown": True}, "basis": note}
    else:
        why = _why_open(fields, volts, left)
        for _, chk in held:
            if chk.status == "meets":
                chk.status = "marginal"
                chk.elsewhere = keeps_capacitance(fields.get("dielectric")) is False
                _add(chk, why)
        sources[_FIELD] = {**source, "operating_point": {
            "shown": False, "why": [f"DC bias: given at 0 V, project is {volts:g} V"],
            "optimistic": ["DC bias"]}}
    evaluation.rejudge()


def bias_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name the parts whose capacitance at the working voltage is not known, and what gives
    it; or, where no voltage is stated, those it matters for."""
    if req.part_class != "mlcc" or not any(
            c.field == _FIELD and c.op != "<=" for c in req.constraints):
        return []
    volts = _volts(req)
    if volts is None:
        lossy = [str(e["candidate"].get("mpn") or "?") for e in entries
                 if keeps_capacitance(e["fields"].get("dielectric")) is False]
        return [(f"capacitance was judged at 0 V for {', '.join(lossy)}: a class-II ceramic has "
                 f"less under a DC voltage; state the one across the capacitor as "
                 f"operating_point.supply")] if lossy else []
    unknown = [str(e["candidate"].get("mpn") or "?") for e in entries if not e["field_sources"].get(
        _FIELD, {}).get("operating_point", {}).get("shown", True)]
    return [(f"the capacitance at {volts:g} V is not known for {', '.join(unknown)}: read it from "
             f"the maker's DC bias curve and put it into the part's record as {_GIVE}")
            ] if unknown else []


__all__ = ["bias_warnings", "hold_to_bias", "keeps_capacitance"]
