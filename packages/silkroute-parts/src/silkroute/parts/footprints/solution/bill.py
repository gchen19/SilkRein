"""#595 — the parts list of one solution, each line with where it is from.

For every place around the regulator the first of these that has it counts, and the line says
which: the caller's list, the saved application circuit, sizing from the operating point. A
place that may be needed, and of which nothing says whether it is, stays on the list as
*not known*; it makes every total of the solution a lower bound.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from silkroute.parts.footprints.compare.words import digits, number
from silkroute.parts.footprints.triage_attributes import extract_fields

from .choose import (
    Coil,
    Prices,
    choose_capacitors,
    choose_inductor,
    choose_value,
    coil,
    e96,
    fits_need,
    fits_value,
    number_of,
)
from .circuit import Drawn, kind_of, read_circuit, read_value
from .derating import Effective, effective
from .inputs import ASSUMED, SWITCHERS, Candidate, External, Spec
from .needs import Findings, Needs

GIVEN, CALLER, CIRCUIT, SIZED = "the candidate", "your list", "application circuit", "sized"
NAMES = {"regulator": "Regulator", "inductor": "Inductor", "input_capacitor": "Input capacitor",
         "output_capacitor": "Output capacitor", "feedback_top": "Feedback resistor, top",
         "feedback_bottom": "Feedback resistor, bottom", "bootstrap": "Bootstrap capacitor",
         "compensation": "Compensation", "diode": "Rectifier diode", "bypass": "Bypass capacitor",
         "other": "Other part"}


@dataclass
class Line:
    """One entry. ``state`` is ``part`` (a real part), ``wanted`` (needed, and no part is
    chosen) or ``unsure`` (not known whether it is needed)."""

    role: str
    qty: int
    source: str
    state: str
    value: str = ""
    ref: str | None = None
    part: dict | None = None
    given: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    search: dict | None = None          # a triage_parts spec that finds the part
    counted: bool = True                # false where ``qty`` is only the least there can be

    @property
    def name(self) -> str:
        """How the line is called where a part is to be named."""
        what = NAMES[self.role].split(",")[0].lower() if self.role != "other" else "part"
        if self.part:
            return f"{what} {self.part['mpn']}"
        return f"{what} {self.ref}" if self.ref else what


class Builder:
    """Fills the places around one regulator."""

    def __init__(self, c: Candidate, spec: Spec, needs: Needs, passives: dict[str, list[dict]],
                 prices: Prices, out: Findings) -> None:
        self.c, self.spec, self.needs, self.out = c, spec, needs, out
        self.passives, self.prices = passives, prices
        self.lines = [Line("regulator", 1, GIVEN, "part", part=c.part, given=dict(c.given))]
        self.coil: Coil | None = None
        self.outside = c.internal | c.not_needed    # places with nothing on the board
        self.circuit = ""
        self.several = False
        self.volts = {"input_capacitor": spec.vin[1], "output_capacitor": spec.vout[1]}
        #: No node of the stage is above this, so a capacitor of any place holds it.
        self.highest = max(spec.vin[1], spec.vout[1]) if c.kind != "inverting" else \
            spec.vin[1] + spec.vout[1]

    # -- from the lists that were given --------------------------------------

    def build(self) -> list[Line]:
        self.lines += [self._listed(e) for e in self.c.externals]
        if self.c.complete:
            self._complete()
            return self.lines
        drawn: list[Drawn] = []
        if self.c.circuit is not None:
            drawn, self.circuit = read_circuit(self.c.circuit, str(self.c.part["mpn"]),
                                               self.c.name)
            self.out.notes.append(f"{self.circuit}: read from the datasheet by a language "
                                  f"model, not checked by a person")
        mine = {e.role for e in self.c.externals}
        # a part with several outputs: one operating point sizes none of its stages
        self.several = sum(d.qty for d in drawn if d.role == "inductor") > 1
        for d in drawn:
            if d.role not in mine | self.outside:
                self._drawn(d)
        self._inductor()
        self._check_coil()
        for role in ("input_capacitor", "output_capacitor"):
            self._capacitors(role)
        self._check_capacitors()
        self._diode()
        self._divider()
        self._small()
        return self.lines

    def _complete(self) -> None:
        """The caller says that nothing else is needed; what cannot be missing is asked for."""
        needed = ["output_capacitor", *(["inductor"] if self.c.kind in SWITCHERS else [])]
        for role in needed:
            if not self.has(role):
                self.out.open.append(f"your complete list has no {NAMES[role].lower()}")
        self._check_coil()
        self._check_capacitors()
        self._divider()

    def has(self, role: str) -> bool:
        return role in self.outside or any(x.role == role for x in self.lines)

    def _listed(self, e: External) -> Line:
        line = Line(e.role, e.qty, CALLER, "part" if e.part else "wanted", e.value or "", e.ref,
                    e.part, dict(e.given))
        if e.part is None:
            self._find(line)
        return line

    def _drawn(self, d: Drawn) -> None:
        kind = kind_of(d.role)
        value = read_value(d.value, kind)
        if d.depends:
            if not self.several and d.role in (
                    "inductor", "input_capacitor", "output_capacitor", "feedback_top",
                    "feedback_bottom"):
                return                  # sized below, for this project
            self.lines.append(Line(
                d.role, d.qty, CIRCUIT, "wanted", "depends on the design", d.ref, notes=[
                    f"the example has {d.value or 'no value'} for its own operating point"]))
            return
        line = Line(d.role, d.qty, CIRCUIT, "wanted", d.value or "", d.ref)
        if d.role == "other":
            line.notes.append(d.said.replace("_", " "))
        if value is None and kind:
            line.notes.append("its value could not be read")
        self._find(line)
        self.lines.append(line)

    def _find(self, line: Line) -> None:
        """A real part for a line that has only a value."""
        kind, why = kind_of(line.role), "no part was given for it"
        kinds = [kind] if kind else ["capacitor", "resistor"]
        kind = next((k for k in kinds if read_value(line.value, k) is not None), None)
        value = read_value(line.value, kind)
        if value is None:
            line.notes.append(why)
            return
        if kind == "inductor":
            if self.needs.stage is None:
                line.notes.append(f"no part is chosen: {self.needs.why}")
                return
            line.part, why = choose_inductor(
                self.passives.get("inductor", []), self.needs.stage, fits_value(value),
                self.c.current_limit[1], self.prices, self.spec.limits.get("height_mm"))
            line.search = self._search_coil(value, value, line.qty)
        else:
            volts = self.volts.get(line.role, self.highest)
            part_class = "mlcc" if kind == "capacitor" else "resistor"
            line.part, why = choose_value(self.passives.get(part_class, []), part_class, value,
                                          volts, line.qty, self.spec, self.prices)
            line.search = self._search_value(part_class, value, volts, line.qty)
        self._settle(line, why)

    def _settle(self, line: Line, why: str) -> None:
        if line.part:
            line.state, line.search = "part", None
        elif why:
            line.notes.append(why)

    # -- what to look for ----------------------------------------------------

    def _spec(self, part_class: str, qty: int, *constraints: tuple) -> dict:
        height = self.spec.limits.get("height_mm")
        rows = [*constraints, *([("height_mm", "<=", height, "mm")] if height else [])]
        return {"part_class": part_class, "constraints": [
            {"field": f, "op": op, "value": v, "unit": u} for f, op, v, u in rows],
            "build": {**self.spec.build.to_dict(), "qty_per_board": qty}}

    def _search_coil(self, low: float, high: float, qty: int = 1) -> dict:
        c = coil(self.needs.stage, low, None)
        size = ("inductance", "range", [_round(low), _round(high)], "H") if high > low else (
            "inductance", "==", _round(low), "H")
        return self._spec("inductor", qty, size,
                          ("saturation_current", ">=", _round(c.peak), "A"),
                          ("rms_current", ">=", _round(c.rms), "A"))

    def _search_value(self, part_class: str, value: float, volts: float, qty: int) -> dict:
        if part_class == "resistor":
            return self._spec("resistor", qty, ("resistance", "==", value, "ohm"))
        return self._spec("mlcc", qty, ("capacitance", "==", value, "F"),
                          ("voltage_rating", ">=", _round(volts), "V"))

    # -- the inductor --------------------------------------------------------

    def _inductor(self) -> None:
        if self.c.kind not in SWITCHERS or self.has("inductor"):
            return
        line = Line("inductor", 1, SIZED, "wanted")
        self.lines.append(line)
        if self.needs.stage is None:
            line.notes.append(f"not sized: {self.needs.why}")
            return
        need = self.needs.stage.inductance(self.needs.ripple)
        if "inductor_ripple_pct" not in self.spec.targets.stated:
            self.out.assumed.append(f"a ripple current of {self.spec.targets.inductor_ripple:.0%} "
                                    f"of the inductor's mean current")
        line.value = f"{number(need, 'H', 'higher')} or more"
        line.search = self._search_coil(need, 3 * need)
        line.part, why = choose_inductor(
            self.passives.get("inductor", []), self.needs.stage, fits_need(need),
            self.c.current_limit[1], self.prices, self.spec.limits.get("height_mm"))
        if line.part is None:
            c = coil(self.needs.stage, need, None)
            line.notes.append(f"saturation current {number(c.peak, 'A', 'higher')} or more, rms "
                              f"current {number(c.rms, 'A', 'higher')} or more")
        self._settle(line, why)

    def _check_coil(self) -> None:
        """Hold the inductor of the list, wherever it is from, to the stage."""
        lines = [x for x in self.lines if x.role == "inductor"]
        stage = self.needs.stage
        if stage is None or not lines or self.c.kind not in SWITCHERS:
            return
        if len(lines) > 1 or lines[0].qty > 1:
            self.out.open.append("it has several inductors, and only a stage with one is checked")
            return
        line, out = lines[0], self.out
        nominal = number_of(extract_fields("inductor", line.part), "inductance", "H") \
            if line.part else read_value(line.value, "inductor")
        if nominal is None and line.source == SIZED:
            nominal = stage.inductance(self.needs.ripple)
        if nominal is None:
            out.open.append("the inductance is not known, so the peak current is not either")
            return
        self.coil = c = coil(stage, nominal, line.part)
        out.assumed += c.assumed if line.part else ()
        if line.part:
            self._hold_coil(c, line)
        if "inductor_ripple_pct" in self.spec.targets.stated and line.source != SIZED \
                and nominal * (1 + 1e-6) < stage.inductance(self.needs.ripple):
            out.open.append(f"the ripple current is {c.ripple / stage.mean:.0%} of the mean, above "
                            f"the {self.spec.targets.inductor_ripple:.0%} asked for")
        least, most = self.c.current_limit
        if least is None:
            least = number_of(self.needs.fields, "switch_current_limit", "A")
            if least is not None:
                out.assumed.append(f"{number(least, 'A')} as the least switch current limit: the "
                                   f"listing gives one value")
        if least is not None and least < c.peak:
            out.fails.append(f"its switch current limit is {number(least, 'A')}, below the peak "
                             f"current of {number(c.peak, 'A')}")
        elif least is None:
            out.open.append(f"its switch current limit is not known; the peak current is "
                            f"{number(c.peak, 'A')}")
        if line.part and most is None:
            out.notes.append("the highest switch current limit is not given: the inductor is "
                             "held to the peak current alone, not to an overload")

    def _hold_coil(self, c: Coil, line: Line) -> None:
        out, name = self.out, line.name
        for have, need, what in ((c.saturation, c.peak, "saturation current"),
                                 (c.rated_rms, c.rms, "rms current")):
            if have is None:
                out.open.append(f"the {what} of {name} is not known; it needs "
                                f"{number(need, 'A')}")
            elif have < need:
                out.fails.append(f"the {what} of {name} is {number(have, 'A')}, below the "
                                 f"{number(need, 'A')} it carries")
        most = self.c.current_limit[1]
        if most is not None and c.saturation is not None and c.peak <= c.saturation < most:
            out.open.append(f"{name} saturates at {number(c.saturation, 'A')}, below the "
                            f"regulator's highest current limit of {number(most, 'A')}: an "
                            f"overload saturates it")

    # -- the capacitors ------------------------------------------------------

    def _target(self, role: str) -> tuple[float | None, str, bool]:
        """``(farads that must be effective, what sets it, did the caller state it?)``."""
        given = self.c.capacitance.get(role)
        sized, what, stated = self._sized(role)
        if given is not None and (sized is None or given >= sized):
            return given, "the datasheet's minimum", True
        return sized, what, stated

    def _sized(self, role: str) -> tuple[float | None, str, bool]:
        stage, targets, c = self.needs.stage, self.spec.targets, self.coil
        if stage is None:
            return None, ("the least that keeps it stable is only in its datasheet: give "
                          f"min_{role.replace('capacitor', 'capacitance')}"
                          if self.c.kind == "ldo" else self.needs.why), False
        if role == "input_capacitor":
            volts = targets.input_ripple or self.spec.vin[0] * ASSUMED["input_ripple_pct"] / 100
            farads = stage.input_capacitance(volts, c.low if c else None)
            if farads is None:
                return None, "the inductance is not known", False
            return farads, f"an input ripple of {number(volts, 'V')}", \
                targets.input_ripple is not None
        if c is None:
            return None, ("the inductor inside the module is not known, so its ripple current is "
                          "not either: give min_output_capacitance"
                          if self.c.kind == "module" else "the inductance is not known"), False
        volts = targets.output_ripple or self.spec.vout[0] * ASSUMED["output_ripple_pct"] / 100
        out = (stage.output_capacitance(volts, c.low), f"an output ripple of {number(volts, 'V')}",
               targets.output_ripple is not None)
        if targets.step:
            farads, why = stage.step_capacitance(targets.step, c.high, self._crossover(stage, c))
            if farads > out[0]:
                out = farads, f"the load step, by {why}", True
        return out

    def _crossover(self, stage: Any, c: Coil) -> float:
        if self.c.crossover:
            return self.c.crossover
        at, how = stage.f_low / 10, "a tenth of the switching frequency"
        zero = stage.zero(c.high)
        if zero is not None and zero / 4 < at:
            at, how = zero / 4, "a quarter of the right-half-plane zero"
        said = f"a loop crossover of {number(at, 'Hz')}, {how}"
        if said not in self.out.assumed:
            self.out.assumed.append(said)
        return at

    def _capacitors(self, role: str) -> None:
        if self.has(role):
            return
        need, what, stated = self._target(role)
        volts = self.volts[role]
        if need is None:
            # an LDO's datasheet may do without an input capacitor; none does without the other
            unsure = role == "input_capacitor" and self.c.kind == "ldo"
            self.lines.append(Line(role, 1, SIZED, "unsure" if unsure else "wanted",
                                   notes=[f"not sized: {what}"], counted=False))
            return
        self._assumed_target(role, stated)
        line = Line(role, 1, SIZED, "wanted", f"{number(need, 'F', 'higher')} effective at "
                                              f"{volts:g} V", notes=[f"set by {what}"])
        best, why = choose_capacitors(self.passives.get("mlcc", []), need, volts, self.spec,
                                      self.prices)
        if best:
            line.part, line.qty, _ = best
        else:
            line.search = self._spec("mlcc", 1, ("capacitance", ">=", _round(need), "F"),
                                     ("voltage_rating", ">=", _round(volts), "V"))
            line.counted = False
            line.notes.append("how many are needed depends on what each keeps under DC bias")
        self._settle(line, why)
        self.lines.append(line)

    def _assumed_target(self, role: str, stated: bool) -> None:
        if stated:
            return
        key = role.replace("_capacitor", "_ripple")
        base = "the output" if role == "output_capacitor" else "the lowest input"
        self.out.assumed.append(f"a target for the {key.replace('_', ' ')} of "
                                f"{ASSUMED[f'{key}_pct']:g}% of {base} voltage")

    def _check_capacitors(self) -> None:
        """Hold what is on the list to what must be effective, and say what each keeps."""
        for role in ("input_capacitor", "output_capacitor"):
            lines = [x for x in self.lines if x.role == role]
            if not lines or all(x.state == "unsure" for x in lines):
                continue
            total, printed, unknown = 0.0, 0.0, []
            for x in lines:
                e = self._effective(x)
                if e is None or e.farads is None:
                    unknown.append(x.name)
                    if e is not None:
                        x.notes.append(f"what it keeps in the circuit is not known: {e.why}")
                else:
                    total += x.qty * e.farads
                    x.notes.append(f"{number(e.farads, 'F')} effective each: {e.how}")
                    self.out.assumed += e.assumed
                printed = None if printed is None or e is None or e.nominal is None \
                    else printed + x.qty * e.nominal
                self._rated(x, e)
            self._hold_capacitors(role, lines, total, printed, unknown)

    def _effective(self, x: Line) -> Effective | None:
        volts, stated = self.volts[x.role], x.given.get("effective_capacitance")
        if x.part is None and stated is None:
            value = read_value(x.value, "capacitor")
            return None if value is None else Effective(
                None, value, "", why="no part is chosen for it")
        part = x.part or {"mpn": x.ref or x.value}
        return effective(part, volts, self.spec.ambient, self.spec.targets.bias_left, stated)

    def _rated(self, x: Line, e: Effective | None) -> None:
        if x.part and e is not None and e.why.startswith("it is rated"):
            self.out.fails.append(f"{x.name}: {e.why} across it")

    def _hold_capacitors(self, role: str, lines: list[Line], total: float,
                         printed: float | None, unknown: list[str]) -> None:
        need, what, stated = self._target(role)
        name = NAMES[role].lower()
        if need is None:
            if role == "output_capacitor" and all(x.source != SIZED for x in lines):
                self.out.open.append(f"how much {name} it needs is not known: {what}")
            return
        if all(x.source == SIZED for x in lines):
            return              # chosen for it
        if not stated:          # a target of this tool's own decides nothing
            if not unknown and total < need * (1 - 1e-6):
                self.out.notes.append(
                    f"the {name}s keep {number(total, 'F')} in the circuit, and {what}, which "
                    f"nobody asked for, would take {number(need, 'F')}")
            return
        asked = f"{number(need, 'F')} for {what}"
        if printed is not None and printed < need * (1 - 1e-6):
            self.out.fails.append(f"the {name}s are {number(printed, 'F')} as printed, below "
                                  f"{asked}")
        elif total < need * (1 - 1e-6):
            rest = f", and of {', '.join(unknown)} it is not known" if unknown else ""
            self.out.open.append(f"the {name}s keep {number(total, 'F')} in the circuit{rest}; "
                                 f"needed are {asked}")

    # -- the rest ------------------------------------------------------------

    def _diode(self) -> None:
        if self.c.kind not in SWITCHERS or self.has("diode"):
            return
        inside = self.c.synchronous
        if inside is None:
            inside = self.needs.fields.get("synchronous")
        if inside or (inside is None and self.circuit):
            return
        line = Line("diode", 1, SIZED, "unsure" if inside is None else "wanted")
        if inside is None:
            line.notes.append("whether it rectifies with a switch of its own is not known")
        if self.needs.stage:
            volts, amps = self.needs.stage.diode()
            line.value = (f"{number(volts, 'V', 'higher')} or more, "
                          f"{number(amps, 'A', 'higher')} mean")
        self.lines.append(line)

    def _divider(self) -> None:
        roles = ("feedback_top", "feedback_bottom")
        count = [sum(x.role == r for x in self.lines) for r in roles]
        if count == [1, 1]:
            self._check_divider()
        elif max(count) > 1:
            self.out.open.append("it has several feedback dividers, and none of them is checked")
            return
        if self.c.complete or self.needs.fixed or all(map(self.has, roles)) or any(
                r in self.outside for r in roles):
            return
        if self.needs.fixed is None:
            if not self.circuit:
                self.lines += [Line(r, 1, SIZED, "unsure", notes=[
                    "whether its output needs a divider is not known"])
                    for r in roles if not self.has(r)]
            return
        ratio = self.spec.vout_nominal / self.needs.reference - 1
        if ratio <= 0:
            return                      # set to its reference: a wire, or a certain failure
        ohms = {x.role: self._ohms(x) for x in self.lines if x.role in roles}
        if any(v is None for v in ohms.values()):
            why = "the other resistor's value is not known"
            self.lines += [Line(r, 1, SIZED, "wanted", notes=[why]) for r in roles if r not in ohms]
            return
        if not ohms:
            ohms["feedback_bottom"] = ASSUMED["divider_bottom"]
            self.out.assumed.append(f"{number(ASSUMED['divider_bottom'], 'ohm')} for the lower "
                                    f"feedback resistor")
        if "feedback_top" not in ohms:
            ohms["feedback_top"] = e96(ohms["feedback_bottom"] * ratio)
        if "feedback_bottom" not in ohms:
            ohms["feedback_bottom"] = e96(ohms["feedback_top"] / ratio)
        for role in roles:
            if not self.has(role):
                line = Line(role, 1, SIZED, "wanted", _ohm_text(ohms[role]))
                self._find(line)
                self.lines.append(line)
        got = self.needs.reference * (1 + ohms["feedback_top"] / ohms["feedback_bottom"])
        self.out.notes.append(f"the divider sets {got:.4g} V, before the resistors' tolerance")

    def _check_divider(self) -> None:
        """Does the divider of the list set the output that is asked for?"""
        lines = {x.role: x for x in self.lines if x.role.startswith("feedback")}
        top, bottom = (self._ohms(lines[r]) for r in ("feedback_top", "feedback_bottom"))
        if top is None or not bottom or self.needs.reference is None:
            self.out.open.append("which output its feedback divider sets is not known")
            return
        got = self.needs.reference * (1 + top / bottom)
        lo, hi = self.spec.vout[0] * 0.98, self.spec.vout[1] * 1.02
        text = f"the feedback divider sets {got:.4g} V, not {self.spec.vout_nominal:g} V"
        if not lo <= got <= hi:
            # a reference read off a listing may not be the reference
            (self.out.open if self.c.feedback_voltage is None else self.out.fails).append(text)

    def _ohms(self, line: Line) -> float | None:
        if line.part:
            return number_of(extract_fields("resistor", line.part), "resistance", "ohm")
        return read_value(line.value, "resistor")

    def _small(self) -> None:
        """What only the datasheet says: a capacitor for the high-side gate, a loop to
        compensate, a capacitor for the part's own supply."""
        if self.c.kind not in SWITCHERS:
            return
        for role, may in (("bootstrap", "a high-side N-channel switch needs one, and"),
                          ("compensation", "a part with an outside loop needs a few, and"),
                          ("bypass", "a part with an own supply pin needs one, and")):
            if self.has(role):
                continue
            value = self.c.capacitance.get(role)
            if value is not None:
                line = Line(role, 1, GIVEN, "wanted", number(value, "F"))
                self._find(line)
                self.lines.append(line)
            elif not self.circuit:      # the datasheet's own circuit would show it
                self.lines.append(Line(role, 1, SIZED, "unsure", notes=[
                    f"{may} nothing here says whether this one does"]))


def _round(x: float) -> float:
    """Four digits, the rest given to the safe side."""
    return float(digits(x, 4, "higher"))


def _ohm_text(ohms: float) -> str:
    return number(ohms, "ohm").replace(" ", "")


__all__ = ["CALLER", "CIRCUIT", "GIVEN", "NAMES", "SIZED", "Builder", "Line"]
