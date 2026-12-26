"""#595 — what one regulator needs around it, and whether it can do the job at all.

:func:`judge_regulator` holds the regulator's own figures to the operating point: only what
decides whether there is a solution. :func:`needs_of` finds the frequency, the efficiency and
the waveforms the sizing goes by, and names everything it had to assume.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

from silkrein.parts.footprints.compare.words import number
from silkrein.parts.footprints.triage_attributes import extract_fields
from silkrein.parts.footprints.triage_units import Quantity

from .choose import number_of
from .inputs import ASSUMED, KINDS, SWITCHERS, Candidate, Span, Spec
from .stage import Stage, cannot, stage_of

#: From here on a linear regulator is not shown to work without a look at its heat: at 30 to
#: 50 K/W, usual for a small package with copper, it is 60 to 100 K above its board's air.
HOT_LDO_W = 2.0


@dataclass
class Findings:
    """What was found out about a solution beside its totals."""

    fails: list[str] = field(default_factory=list)      # certain
    open: list[str] = field(default_factory=list)       # not shown
    assumed: list[str] = field(default_factory=list)    # taken because nobody stated it
    unasked: list[str] = field(default_factory=list)    # short of a target nobody stated
    left_out: list[str] = field(default_factory=list)   # smaller parts without a price or stock
    notes: list[str] = field(default_factory=list)


@dataclass
class Needs:
    """The stage, or why there is none; and the output setting."""

    stage: Stage | None
    why: str
    fields: dict
    ripple: float | None = None         # A, the target for the inductor
    fixed: bool | None = None           # is the output voltage fixed inside the part?
    reference: float | None = None      # V, where a divider sets the output
    frequency_from: str = ""


def _hertz(span: Span) -> str:
    return number(span[0], "Hz") + ("" if span[0] == span[1] else f" to {number(span[1], 'Hz')}")


def _frequency(c: Candidate, spec: Spec, fields: dict, out: Findings,
               ) -> tuple[Span | None, str]:
    """``(the switching frequency, where it is from)``."""
    listed = fields.get("switching_frequency")
    span = (listed.value, listed.value) if isinstance(listed, Quantity) and listed.unit == "Hz" \
        else (listed[0].value, listed[1].value) if isinstance(listed, tuple) else None
    has, how = (c.frequency, "given") if c.frequency else (span, "listed")
    if spec.frequency and has and not (
            has[0] <= spec.frequency[1] and spec.frequency[0] <= has[1]):
        out.open.append(f"it is {how} at {_hertz(has)}, and the operating point asks for "
                        f"{_hertz(spec.frequency)}")
    if c.frequency:
        return c.frequency, "as given for this part"
    if spec.frequency:
        return spec.frequency, "the operating point's"
    if span is None:
        return None, "its switching frequency is not known"
    if span[0] != span[1]:
        return None, (f"it can be set from {number(span[0], 'Hz')} to {number(span[1], 'Hz')}, "
                      f"and no frequency is given")
    out.assumed.append(f"{number(span[0], 'Hz')} as the lowest switching frequency: the listing "
                       f"gives one value and no tolerance")
    return span, "the listing's"


def needs_of(c: Candidate, spec: Spec, out: Findings) -> Needs:
    fields = extract_fields(KINDS[c.kind], c.part)
    needs = Needs(None, "", fields)
    _output(c, spec, fields, needs, out)
    if c.kind == "ldo":
        needs.why = "a linear regulator has no switching stage"
        return needs
    if reason := cannot(c.kind, spec.vin, spec.vout):
        needs.why = reason
        return needs
    hertz, needs.frequency_from = _frequency(c, spec, fields, out)
    if hertz is None:
        needs.why = needs.frequency_from
        return needs
    efficiency = c.efficiency
    if efficiency is None and c.kind in ("boost", "inverting", "buck_boost"):
        efficiency = ASSUMED["efficiency_pct"] / 100
        out.assumed.append(f"an efficiency of {efficiency:.0%} for the inductor's mean current")
    stage = stage_of(c.kind, spec.vin, spec.vout, spec.load[1], hertz[0], efficiency or 1.0,
                     hertz[1])
    if max(p.volt_hz for p in stage.points) <= 0:
        needs.why = "input and output are the same voltage, so the ripple gives no size"
        return needs
    needs.stage, needs.ripple = stage, spec.targets.inductor_ripple * stage.mean
    return needs


def _output(c: Candidate, spec: Spec, fields: dict, needs: Needs, out: Findings) -> None:
    """Is the output fixed, and if not, what does a divider go by?"""
    listed = fields.get("output_voltage")
    if c.feedback_voltage is not None:
        needs.fixed, needs.reference = False, c.feedback_voltage
    elif isinstance(listed, Quantity):
        needs.fixed = True
    elif isinstance(listed, tuple):
        # by size: a negative output's range runs from -15 V to -1.2 V
        needs.fixed, needs.reference = False, min(abs(q.value) for q in listed)
        out.assumed.append(f"a feedback voltage of {needs.reference:g} V, the lowest output "
                           f"that its listing gives")


# --- the regulator itself ---------------------------------------------------

def _hold(out: Findings, have: float | None, need: float, what: str, unit: str) -> None:
    """A figure of the part that must reach ``need``."""
    if have is None:
        out.open.append(f"its {what} is not known; the project needs {number(need, unit)}")
    elif have < need * (1 - 1e-9):
        out.fails.append(f"its {what} is {number(have, unit)}, below the {number(need, unit)} "
                         f"that the project needs")


def judge_regulator(c: Candidate, spec: Spec, needs: Needs, out: Findings) -> None:
    fields = needs.fields
    if spec.negative != (c.kind == "inverting"):
        out.fails.append("it makes a negative output, and a positive one is asked for"
                         if c.kind == "inverting" else
                         "the output asked for is negative, which only an inverting stage makes")
    if reason := cannot(c.kind, spec.vin, spec.vout):
        out.fails.append(reason)
    most = spec.vin[1] + (spec.vout[1] if c.kind == "inverting" else 0)
    _hold(out, _size(number_of(fields, "input_voltage_max", "V")), most,
          "highest input voltage" + (" (input and output add up)" if c.kind == "inverting" else ""),
          "V")
    least = _size(number_of(fields, "input_voltage_min", "V"))
    if least is not None and least > spec.vin[0] * (1 + 1e-9):
        out.fails.append(f"it needs {least:g} V of input, and has {spec.vin[0]:g} V at the lowest")
    if c.kind in ("buck", "ldo", "module"):
        _hold(out, number_of(fields, "output_current", "A"), spec.load[1], "output current", "A")
    if c.kind == "ldo":
        _judge_ldo(spec, needs, out)
    _judge_output(spec, needs, out)


def _judge_ldo(spec: Spec, needs: Needs, out: Findings) -> None:
    """The headroom, and the heat that comes instead of a switching stage."""
    room = spec.vin[0] - spec.vout[1]
    drop = number_of(needs.fields, "dropout_voltage", "V")
    if room > 0 and (drop is None or drop > room):
        said = "is not known" if drop is None else f"is up to {number(drop, 'V')} by its listing"
        out.open.append(f"its dropout voltage {said}, and the input is only {number(room, 'V')} "
                        f"above the output at the lowest")
    watts = (spec.vin[1] - spec.vout[0]) * spec.load[1]
    if watts > 0:
        # a lot of heat is a reason against it, and no remark
        (out.open if watts >= HOT_LDO_W else out.notes).append(
            f"it turns {number(watts, 'W')} into heat at the most; whether the board carries "
            f"that off is for triage_parts with a board")


def _size(v: float | None) -> float | None:
    return None if v is None else abs(v)


def _judge_output(spec: Spec, needs: Needs, out: Findings) -> None:
    fields = needs.fields
    if needs.fixed:
        at = abs(fields["output_voltage"].value)
        # within the range asked for, or within 1 % of a single value
        if not spec.vout[0] * 0.99 <= at <= spec.vout[1] * 1.01:
            out.fails.append(f"its output is fixed at {at:g} V, not {spec.vout_nominal:g} V")
        elif fields.get("output_kind") == "assumed fixed":
            out.open.append(f"whether its output is fixed at {at:g} V or set from there is not "
                            f"said")
        return
    if needs.fixed is None:
        out.open.append("whether its output is fixed or adjustable is not known")
        return
    if needs.reference > spec.vout[1]:
        out.fails.append(f"it cannot be set below its reference of {needs.reference:g} V")
    listed = fields.get("output_voltage")
    top = max(abs(q.value) for q in listed) if isinstance(listed, tuple) else math.inf
    if math.isinf(top):
        out.open.append(f"how far up its output can be set is not known; the project needs "
                        f"{spec.vout[1]:g} V")
    elif top < spec.vout[1] * (1 - 1e-9):
        out.fails.append(f"it can be set up to {top:g} V, not to {spec.vout[1]:g} V")


__all__ = ["SWITCHERS", "Findings", "Needs", "judge_regulator", "needs_of"]
