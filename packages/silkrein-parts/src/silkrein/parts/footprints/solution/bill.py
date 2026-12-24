"""#595 — the parts list of one solution, each line with where it is from.

For every place around the regulator the first of these that has it counts, and the line says
which: the caller's list, the saved application circuit, sizing from the operating point. A
place that may be needed, and of which nothing says whether it is, stays on the list as
*not known*; it makes every total of the solution a lower bound.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, NamedTuple

from silkrein.parts.footprints.compare.words import digits, number
from silkrein.parts.footprints.triage_attributes import extract_fields
from silkrein.parts.footprints.triage_units import _same

from .choose import (
    Coil,
    Picker,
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
from .diode import hold_diodes
from .inputs import ASSUMED, SWITCHERS, Candidate, External, Limits, Spec
from .needs import Findings, Needs
from .stage import Stage

GIVEN, CALLER, CIRCUIT, SIZED = "the candidate", "your list", "application circuit", "sized"
NAMES = {"regulator": "Regulator", "inductor": "Inductor", "input_capacitor": "Input capacitor",
         "output_capacitor": "Output capacitor", "feedback_top": "Feedback resistor, top",
         "feedback_bottom": "Feedback resistor, bottom", "bootstrap": "Bootstrap capacitor",
         "compensation": "Compensation", "diode": "Rectifier diode", "bypass": "Bypass capacitor",
         "other": "Other part"}


class Demand(NamedTuple):
    """Farads that must be effective in one place, and what asks for them."""

    farads: float
    what: str
    stated: bool                        # by the caller, and not a target of this tool's own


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
    chosen: bool = False                # this tool took the part from those offered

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
                 picker: Picker, out: Findings) -> None:
        self.c, self.spec, self.needs, self.out = c, spec, needs, out
        self.passives, self.picker = passives, picker
        self.lines = [Line("regulator", 1, GIVEN, "part", part=c.part, given=dict(c.given))]
        self.coil: Coil | None = None
        self.outside = c.internal | c.not_needed    # places with nothing on the board
        self.circuit = ""
        self.several = False
        #: Parts of the circuit whose value is that of the example, by role: sized below for
        #: this project, whatever else of that role is on the list.
        self.again: dict[str, list[str]] = {}
        self.volts = {"input_capacitor": spec.vin[1], "output_capacitor": spec.vout[1]}
        #: Farads that the parts chosen here must keep in a place for what is stated of it,
        #: beside those of the lines that are fixed.
        self.wants: dict[str, float] = {}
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
                self._drawn(d, sum(x.qty for x in drawn if x.role == d.role))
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
        needed = ["output_capacitor", *(["inductor"] if self.c.kind in SWITCHERS else []),
                  *(["diode"] if self.c.kind in SWITCHERS and self.rectifies is False else [])]
        for role in needed:
            if not self.has(role):
                self.out.open.append(f"your complete list has no {NAMES[role].lower()}")
        self._check_coil()
        self._check_capacitors()
        self._diode()
        self._divider()

    def has(self, role: str) -> bool:
        return role in self.outside or any(x.role == role for x in self.lines)

    def _listed(self, e: External) -> Line:
        line = Line(e.role, e.qty, CALLER, "part" if e.part else "wanted", e.value or "", e.ref,
                    e.part, dict(e.given))
        if e.part is None:
            self._find(line)
            return line
        said, has = read_value(e.value, kind_of(e.role)), _in_record(line)
        if said is not None and has is not None and not fits_value(said)(has):
            self.out.open.append(f"{line.name} is said to be {e.value}, and its listing has "
                                 f"another value, which is the one used here")
        return line

    def _sized_later(self, d: Drawn, alike: int) -> bool:
        """Is this one of the parts that :meth:`build` sizes? ``alike`` are the parts of its
        role in the circuit: which of several inductors or resistors is which is not known."""
        if self.several:
            return False
        if d.role in ("input_capacitor", "output_capacitor"):
            return True
        return alike == 1 and (d.role in ("feedback_top", "feedback_bottom")
                               or (d.role == "inductor" and self.c.kind in SWITCHERS))

    def _drawn(self, d: Drawn, alike: int) -> None:
        kind = kind_of(d.role)
        value = read_value(d.value, kind)
        if d.depends:
            if self._sized_later(d, alike):
                self.again.setdefault(d.role, []).append(d.ref)
                return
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
                self._overload, self.picker, line.qty, line.given,
                alone=not self.several and line.qty == 1 and sum(
                    e.role == "inductor" for e in self.c.externals) < 2)
            line.search = self._search_coil(value, value, line.qty)
        else:
            volts = self.volts.get(line.role, self.highest)
            part_class = "mlcc" if kind == "capacitor" else "resistor"
            line.part, why = choose_value(self.passives.get(part_class, []), part_class, value,
                                          volts, line.qty, self.spec, self.picker, line.role,
                                          line.given)
            line.search = self._search_value(part_class, value, volts, line.qty)
        self._settle(line, why)

    def _settle(self, line: Line, why: str) -> None:
        if line.part:
            line.state, line.search, line.chosen = "part", None, True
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

    def _overload(self, c: Coil) -> float | None:
        """The most the regulator lets through the inductor. Above a valley limit the current
        still rises by the ripple."""
        most = self.c.current_limit[1]
        return most if most is None or self.c.senses != "valley" else most + c.ripple

    def _aim(self) -> tuple[float, float | None, str]:
        """``(the least inductance to take, the most the datasheet allows, what to say)``. The
        datasheet's range goes before a ripple current: the loop inside is made for it."""
        need, (least, most) = self.needs.stage.inductance(self.needs.ripple), self.c.inductance
        ripple = f"{self.spec.targets.inductor_ripple:.0%}"
        if (least, most) == (None, None):
            return need, None, (f"worked out for a ripple current of {ripple}; the datasheet's own "
                                f"range comes first: give it as inductance_range")
        if most is not None and need > most * (1 + 1e-9):
            aim = most if least is None else least
            return aim, most, (f"by the datasheet's range: a ripple current of {ripple} would take "
                               f"{number(need, 'H')}, which it does not allow")
        if least is not None and need < least:
            return least, most, "the least that the datasheet allows"
        return need, most, "within the datasheet's range"

    def _inductor(self) -> None:
        if self.c.kind not in SWITCHERS or self.has("inductor"):
            return
        line = Line("inductor", 1, SIZED, "wanted")
        self.lines.append(line)
        if self.needs.stage is None:
            line.notes.append(f"not sized: {self.needs.why}")
            return
        need, most, how = self._aim()
        stated = "inductor_ripple_pct" in self.spec.targets.stated
        if not stated and _same(need, self.needs.stage.inductance(self.needs.ripple)):
            self.out.assumed.append(f"a ripple current of {self.spec.targets.inductor_ripple:.0%} "
                                    f"of the inductor's mean current")
        line.value = (f"{number(need, 'H', 'higher')} or more" if most is None else
                      number(need, "H") if _same(need, most) else
                      f"{number(need, 'H')} to {number(most, 'H')}")
        line.search = self._search_coil(need, 3 * need if most is None else most)
        line.part, why = choose_inductor(
            self.passives.get("inductor", []), self.needs.stage, fits_need(need, most),
            self._overload, self.picker, 1, line.given, alone=True)
        if line.part is None:
            c = coil(self.needs.stage, need, None)
            line.notes.append(f"saturation current {number(c.peak, 'A', 'higher')} or more, rms "
                              f"current {number(c.rms, 'A', 'higher')} or more")
        self._settle(line, why)
        line.notes.append(how)

    def _check_coil(self) -> None:
        """Hold the inductor of the list, wherever it is from, to the stage."""
        lines = [x for x in self.lines if x.role == "inductor"]
        stage = self.needs.stage
        if not lines or self.c.kind not in SWITCHERS:
            return
        if stage is None:
            if lines[0].source != SIZED:
                self.out.open.append(f"the currents of its switching stage are not known: "
                                     f"{self.needs.why}")
            return
        if len(lines) > 1 or lines[0].qty > 1:
            self.out.open.append("it has several inductors, and only a stage with one is checked")
            return
        line, out = lines[0], self.out
        nominal = _nominal(line)
        if nominal is None and line.source == SIZED:
            nominal = self._aim()[0]
        if nominal is None:
            out.open.append("the inductance is not known, so the peak current is not either")
            return
        self.coil = c = coil(stage, nominal, line.part)
        out.assumed += c.assumed if line.part else ()
        if line.part:
            self._hold_coil(c, line)
        self._in_range(line, nominal)
        if "inductor_ripple_pct" in self.spec.targets.stated \
                and nominal * (1 + 1e-6) < stage.inductance(self.needs.ripple):
            out.open.append(f"the ripple current is {c.ripple / stage.mean:.0%} of the mean, above "
                            f"the {self.spec.targets.inductor_ripple:.0%} asked for")
        self._hold_limit(c, stage)
        if line.part and self.c.current_limit[1] is None:
            out.notes.append("the highest switch current limit is not given: the inductor is "
                             "held to the peak current alone, not to an overload")

    def _in_range(self, line: Line, nominal: float) -> None:
        least, most = self.c.inductance
        if (least is not None and nominal < least * 0.99) or (
                most is not None and nominal > most * 1.01):
            self.out.open.append(f"the {line.name} has {number(nominal, 'H')}, outside of the "
                                 f"{_range(least, most, 'H')} that the datasheet allows")

    def _hold_limit(self, c: Coil, stage: Stage) -> None:
        """The switch current limit against the current it is on. One that is on the valley
        lets a part carry the load though the peak is above it."""
        out, least, senses = self.out, self.c.current_limit[0], self.c.senses
        if least is None:
            least = number_of(self.needs.fields, "switch_current_limit", "A")
            if least is not None:
                out.assumed.append(f"{number(least, 'A')} as the least switch current limit: the "
                                   f"listing gives one value")
        if least is None:
            out.open.append(f"its switch current limit is not known; the peak current is "
                            f"{number(c.peak, 'A')}")
            return
        valley = stage.valley(c.high)
        said = f"its switch current limit is {number(least, 'A')}, below the"
        high, low = (f"{k} current of {number(v, 'A')}" for k, v in (
            ("peak", c.peak), ("valley", valley)))
        if senses == "peak" and least < c.peak:
            out.fails.append(f"{said} {high}")
        elif least < valley:
            out.fails.append(f"{said} {low}" if senses else f"{said} {high} and the {low}")
        elif senses is None and least < c.peak:
            out.open.append(f"{said} {high} and not below the {low}: which of them "
                            f"it limits is not said. The datasheet's text on current protection "
                            f"has it; give it as current_limit.senses")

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
        most = self._overload(c)
        if most is not None and c.saturation is not None and c.peak <= c.saturation < most:
            what = "highest current limit" + (
                " and the ripple above it, together" if self.c.senses == "valley" else "")
            out.open.append(f"{name} saturates at {number(c.saturation, 'A')}, below the "
                            f"regulator's {what} of {number(most, 'A')}: an overload saturates it")

    # -- the capacitors ------------------------------------------------------

    def _demands(self, role: str) -> tuple[list[Demand], str]:
        """``(everything that asks for farads in this place, why the sizing gives none)``.
        A place is sized for the largest; what is on a list is held to those that are stated."""
        given, (sized, why) = self.c.capacitance.get(role), self._sized(role)
        return [*([Demand(given, "the datasheet's minimum", True)] if given is not None else []),
                *sized], why

    def _sized(self, role: str) -> tuple[list[Demand], str]:
        stage, targets, c = self.needs.stage, self.spec.targets, self.coil
        if stage is None:
            return [], ("the least that keeps it stable is only in its datasheet: give "
                        f"min_{role.replace('capacitor', 'capacitance')}"
                        if self.c.kind == "ldo" else self.needs.why)
        if role == "input_capacitor":
            volts = targets.input_ripple or self.spec.vin[0] * ASSUMED["input_ripple_pct"] / 100
            farads = stage.input_capacitance(volts, c.low if c else None)
            if farads is None:
                return [], "the inductance is not known"
            return [Demand(farads, f"an input ripple of {number(volts, 'V')}",
                           targets.input_ripple is not None)], ""
        if c is None:
            return [], ("the inductor inside the module is not known, so its ripple current is "
                        "not either: give min_output_capacitance"
                        if self.c.kind == "module" else "the inductance is not known")
        volts = targets.output_ripple or self.spec.vout[0] * ASSUMED["output_ripple_pct"] / 100
        out = [Demand(stage.output_capacitance(volts, c.low),
                      f"an output ripple of {number(volts, 'V')}",
                      targets.output_ripple is not None)]
        if targets.step:
            farads, why = stage.step_capacitance(targets.step, c.high, self._crossover(stage, c))
            out.append(Demand(farads, f"the load step, by {why}", True))
        return out, ""

    def _asked_and_not_worked_out(self, role: str) -> None:
        """A target of the caller's that nothing here was held to."""
        needs, why = self._demands(role)
        targets, ldo = self.spec.targets, self.c.kind == "ldo"
        asked = [t for t, there in (
            ("input ripple", role == "input_capacitor" and targets.input_ripple and not ldo),
            ("output ripple", role == "output_capacitor" and targets.output_ripple and not ldo),
            ("load step", role == "output_capacitor" and targets.step)) if there]
        # with no amount at all, that itself is open already
        if why and needs and asked:
            how = "the loop of a linear regulator is not worked out here" if ldo else why
            self.out.open.append(f"whether it keeps to the {' and the '.join(asked)} asked for "
                                 f"is not known: {how}")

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
        shown = self.again.get(role, [])
        if self.has(role) and not shown:
            return
        needs, why = self._demands(role)
        volts, ref = self.volts[role], shown[0] if len(shown) == 1 else None
        if not needs:
            # an LDO's datasheet may do without an input capacitor; none does without the other
            unsure = role == "input_capacitor" and self.c.kind == "ldo" and not shown
            self.lines.append(Line(role, 1, SIZED, "unsure" if unsure else "wanted", ref=ref,
                                   notes=[f"not sized: {why}"], counted=False))
            return
        need, what, stated = max(needs)
        self._assumed_target(role, stated)
        line = Line(role, 1, SIZED, "wanted", f"{number(need, 'F', 'higher')} effective at "
                                              f"{volts:g} V", ref, notes=[f"set by {what}"])
        allowed = self._allowed(role)
        if allowed != (None, None):
            line.notes.append(f"{_range(*allowed, 'F')} as printed, by the datasheet")
        best, why = choose_capacitors(self.passives.get("mlcc", []), need, volts, self.spec,
                                      self.picker, role, allowed, stated)
        if best:
            line.part, line.qty = best
        else:
            line.search = self._spec("mlcc", 1, ("capacitance", ">=", _round(need), "F"),
                                     ("voltage_rating", ">=", _round(volts), "V"))
            line.counted = False
            line.notes.append("how many are needed depends on what each keeps under DC bias")
        self._settle(line, why)
        self.lines.append(line)

    def _allowed(self, role: str) -> Limits:
        return self.c.printed_output if role == "output_capacitor" else (None, None)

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
            self._asked_and_not_worked_out(role)
            if not lines or all(x.state == "unsure" for x in lines):
                continue
            total, printed, unknown, fixed = 0.0, 0.0, [], 0.0
            for x in lines:
                e = self._effective(x)
                if e is None or e.farads is None:
                    unknown.append(x.name)
                    if e is not None:
                        x.notes.append(f"what it keeps in the circuit is not known: {e.why}")
                else:
                    total += x.qty * e.farads
                    fixed += 0.0 if x.chosen else x.qty * e.farads
                    x.notes.append(f"{number(e.farads, 'F')} effective each: {e.how}")
                    self.out.assumed += e.assumed
                printed = None if printed is None or e is None or e.nominal is None \
                    else printed + x.qty * e.nominal
                self._rated(x, e)
            self._printed(role, printed)
            held = self._hold_capacitors(role, lines, total, printed, unknown)
            if held is not None and held.farads > fixed:
                self.wants[role] = held.farads - fixed

    def _printed(self, role: str, printed: float | None) -> None:
        """What is on the list against what the datasheet allows there."""
        least, most = allowed = self._allowed(role)
        if printed is None or allowed == (None, None):
            return
        if (least is not None and printed < least * 0.99) or (
                most is not None and printed > most * 1.01):
            self.out.open.append(f"the {NAMES[role].lower()}s are {number(printed, 'F')} as "
                                 f"printed, outside of the {_range(least, most, 'F')} that the "
                                 f"datasheet allows")

    def _effective(self, x: Line) -> Effective | None:
        volts, stated = self.volts[x.role], x.given.get("effective_capacitance")
        if x.part is None and stated is None:
            value = read_value(x.value, "capacitor")
            return None if value is None else Effective(
                None, value, "", why="no part is chosen for it")
        part = x.part or {"mpn": x.ref or x.value}
        e = effective(part, volts, self.spec.ambient, self.spec.targets.bias_left, stated)
        return e if e.nominal is not None else e._replace(nominal=_nominal(x))

    def _rated(self, x: Line, e: Effective | None) -> None:
        if x.part and e is not None and e.why.startswith("it is rated"):
            self.out.fails.append(f"{x.name}: {e.why} across it")

    def _hold_capacitors(self, role: str, lines: list[Line], total: float,
                         printed: float | None, unknown: list[str]) -> Demand | None:
        """What was stated of the place, and the list was held to."""
        needs, why = self._demands(role)
        name = NAMES[role].lower()
        if not needs:
            if role == "output_capacitor" and all(x.source != SIZED for x in lines):
                self.out.open.append(f"how much {name} it needs is not known: {why}")
            return None
        if all(x.source == SIZED for x in lines) and self._allowed(role)[1] is None:
            return None         # chosen for it
        most = max(needs)
        if not most.stated and not unknown and total < most.farads * (1 - 1e-6):
            # a target of this tool's own decides nothing, and is said where it is seen
            self.out.unasked.append(
                f"the {name}s keep {number(total, 'F')} in the circuit, and {most.what}, which "
                f"nobody asked for, would take {number(most.farads, 'F')}")
            self.out.notes.append(self.out.unasked[-1])
        held = max((n for n in needs if n.stated), default=None)
        if held is None:
            return None
        need, asked = held.farads, f"{number(held.farads, 'F')} for {held.what}"
        if printed is not None and printed < need * (1 - 1e-6):
            self.out.fails.append(f"the {name}s are {number(printed, 'F')} as printed, below "
                                  f"{asked}")
        elif total < need * (1 - 1e-6):
            rest = f", and of {', '.join(unknown)} it is not known" if unknown else ""
            self.out.open.append(f"the {name}s keep {number(total, 'F')} in the circuit{rest}; "
                                 f"needed are {asked}")
        return held

    # -- the rest ------------------------------------------------------------

    @property
    def rectifies(self) -> bool | None:
        """Does the part rectify with a switch of its own?"""
        return self.needs.fields.get("synchronous") if self.c.synchronous is None \
            else self.c.synchronous

    def _diode(self) -> None:
        if self.c.kind not in SWITCHERS:
            return
        inside, lines = self.rectifies, [x for x in self.lines if x.role == "diode"]
        if lines and self.needs.stage:
            hold_diodes([(x.name, x.part, x.qty) for x in lines], self.needs.stage, inside,
                        self.out)
        if self.c.complete or self.has("diode") or inside or (inside is None and self.circuit):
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
        again = [r for r in roles if r in self.again]
        if self.needs.fixed and again:
            self.out.notes.append("the feedback resistors of the application circuit are left "
                                  "out: its listing gives a fixed output")
        if self.c.complete or self.needs.fixed or all(map(self.has, roles)) or any(
                r in self.outside for r in roles):
            return
        shown = again or any(count)
        if self.needs.fixed is None or (
                self.circuit and not shown and self.c.feedback_voltage is None):
            if shown:
                state, why = "wanted", "not sized: its feedback voltage is not known"
            elif not self.circuit:
                state, why = "unsure", "whether its output needs a divider is not known"
            elif self.needs.fixed is None:
                return
            else:
                state, why = "unsure", ("its application circuit shows none, so something else "
                                        "may set its output")
            self.lines += [Line(r, 1, SIZED, state, notes=[why]) for r in roles
                           if not self.has(r)]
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
        return _nominal(line)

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


_FIGURE = {"inductor": ("inductor", "inductance", "H"),
           "resistor": ("resistor", "resistance", "ohm"),
           "capacitor": ("mlcc", "capacitance", "F")}


def _in_record(line: Line) -> float | None:
    """The value of a passive by its record."""
    kind = kind_of(line.role)
    if kind is None or not line.part:
        return None
    part_class, name, unit = _FIGURE[kind]
    return number_of(extract_fields(part_class, line.part), name, unit)


def _nominal(line: Line) -> float | None:
    """The value of a passive: its record's, else the one written beside it."""
    has = _in_record(line)
    return has if has is not None else read_value(line.value, kind_of(line.role))


def _range(least: float | None, most: float | None, unit: str) -> str:
    if least is None or most is None:
        return (f"{number(most, unit)} or less" if least is None else
                f"{number(least, unit)} or more")
    return f"{number(least, unit)} to {number(most, unit)}"


def _round(x: float) -> float:
    """Four digits, the rest given to the safe side."""
    return float(digits(x, 4, "higher"))


def _ohm_text(ohms: float) -> str:
    return number(ohms, "ohm").replace(" ", "")


__all__ = ["CALLER", "CIRCUIT", "GIVEN", "NAMES", "SIZED", "Builder", "Line"]
