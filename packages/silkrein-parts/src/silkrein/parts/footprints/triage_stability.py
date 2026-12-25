"""Is an op-amp stable at the gain the project runs it at (#713)?

A decompensated part has more bandwidth because it gives up stability at low gain, so on
bandwidth alone it comes first for a buffer in which it oscillates. Where the spec states
``operating_point.closed_loop_gain``, each part is checked against its ``min_stable_gain``.
No distributor lists that, so it is *marginal* until a datasheet table gives it. The gain
compared is the noise gain (:func:`.triage_conditions._noise_gain`): 2 for an inverting
stage of -1. A capacitive load or the feedback network can make a stage oscillate that
passes here.
"""
from __future__ import annotations

from silkrein.parts.footprints.triage_checks import CandidateEvaluation, Check
from silkrein.parts.footprints.triage_model import PartRequirement
from silkrein.parts.footprints.triage_units import Quantity, _le

_FIELD = "min_stable_gain"


def _gain(req: PartRequirement) -> float | None:
    return req.operating_point.noise_gain if req.operating_point else None


def hold_to_gain(req: PartRequirement, evaluation: CandidateEvaluation, fields: dict,
                 sources: dict) -> None:
    """Add the check to one op-amp's evaluation, where the spec states a gain."""
    gain = _gain(req)
    if gain is None or req.part_class != "opamp":
        return
    least, required = fields.get(_FIELD), f"<= {gain:g}"
    if not isinstance(least, Quantity):
        chk = Check(_FIELD, "<=", required, None, "marginal",
                    f"whether it is stable at a noise gain of {gain:g} is not known: look in "
                    f"its datasheet for \"unity-gain stable\" or a minimum stable gain and save "
                    f"it as {_FIELD}")
    else:
        source, ok = sources.get(_FIELD, {}), _le(least.value, gain)
        who = "reviewed" if source.get("reviewed") else "unreviewed extraction"
        chk = Check(_FIELD, "<=", required, least.display(), "meets" if ok else "fails",
                    ("" if ok else f"it is stable from a gain of {least.value:g}, the project's "
                                   f"noise gain is {gain:g}; ")
                    + f"datasheet {source.get('mpn')} ({who})")
    evaluation.checks.append(chk)
    evaluation.rejudge()


def gain_warnings(req: PartRequirement, entries: list[dict]) -> list[str]:
    """Name the parts known to need gain where the spec states none, and a stated gain that
    this class is not checked against."""
    if req.part_class != "opamp":
        text = (f"operating_point.closed_loop_gain is not compared: no field of the "
                f"{req.part_class} class depends on it")
        return [] if _gain(req) is None else [text]
    if _gain(req) is not None:
        return []
    needy = [f"{e['candidate'].get('mpn') or '?'} (from {v.value:g})" for e in entries
             if isinstance(v := e["fields"].get(_FIELD), Quantity) and v.value > 1]
    text = (f"not stable at every gain: {', '.join(needy)}; state "
            f"operating_point.closed_loop_gain")
    return [text] if needy else []


__all__ = ["gain_warnings", "hold_to_gain"]
