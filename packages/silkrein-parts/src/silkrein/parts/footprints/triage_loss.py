"""#594 — what a part itself turns into heat at the project's operating point.

One loss model per class (:data:`LOSS_CLASSES`), each at the worst corner of the project's
input, output voltage and load, and again at its lightest load:

* **ldo**, **voltage_reference** (series): ``(VIN - VOUT) x I + VIN x IQ``.
* **buck**, **boost**, **buck_boost**, **power_module**: from an efficiency curve where one
  is given at this input, output and load (:mod:`.triage_curves`); else from an
  ``efficiency_pct`` a datasheet table prints at exactly that point; else an *estimate*:
  ``I² x RDS(on)`` of the integrated FETs by duty cycle, the voltage-current overlap where
  a transition time is known, and ``VIN x IQ``. What the estimate lacks is listed. A part
  that its listing calls a linear regulator (:mod:`.triage_linear`) has an **ldo**'s loss.
* **mosfet**: ``I² x RDS(on)`` at the stated gate drive, and at most ``VIN x I`` over the
  stated transition time of each edge; **load_switch** adds ``VIN x IQ``.
* **opamp**, **comparator**: supply x IQ of the whole part, and at most supply x load current
  in the output stage.

Every term has three figures. ``nominal`` is the best one there is. ``low`` is what is
certain: the inductor's or an external FET's share of an efficiency's loss is not the
part's own, so without the inductor's DCR such a loss has a ``low`` of 0. So has a figure
given at another condition than the project's, unless the part is known to do better
there: at less gate drive a FET loses more than it does in the project. A resistance
given for a hotter part than this one is only certain down to :data:`STEEPEST_RDS_DRIFT`.
``high`` is ``None`` where nothing bounds it: a typical value, a value given at another
condition, a term nobody published. A check passes only on ``high`` and fails only on
``low``, so an estimate never passes and an over-count never rejects a part.

A supply current with such a gap that makes up no more than 5 % of the loss is counted
double in ``high`` instead: were it twice as large, the loss would still be well inside
the board model's band.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field, replace
from typing import NamedTuple

from silkrein.parts.footprints.triage_board import PartThermal
from silkrein.parts.footprints.triage_conditions import Asked, Gap, span_text
from silkrein.parts.footprints.triage_curves import Curve

#: Silicon FETs reach about 1.5 times their 25 °C on-resistance at 125 °C.
ASSUMED_RDS_DRIFT = 0.005
#: No FET's resistance rises faster: a high-voltage one reaches 2.5 times its own at 150 °C.
STEEPEST_RDS_DRIFT = 0.012
_ROOM_C = 25.0
_SMALL_SHARE = 0.05
_NO_LOAD_IQ = ("the supply current is the one without load: a bipolar regulator's ground "
               "current rises with its load")
_ESTIMATED = "an estimate from RDS(on): give an efficiency curve for this input and output"
_SWITCHED = ("switching loss: the whole supply at the full load current over the stated "
             "transition_time, twice in each cycle, which is too high for one that switches at "
             "little voltage, as a synchronous rectifier does")
_UNCOUNTED = ("the charge of the output capacitance and a diode's recovery are not counted in the "
              "switching loss")
#: A part's own frequency is within this share of the one it is listed with.
_SAME_FREQUENCY = 0.2
_TYPICAL = "the efficiency is a typical part's, not a guaranteed one"


class Lack(NamedTuple):
    """Something that keeps a loss from being shown. ``elsewhere``: the figure is there,
    but was given at another condition than the project's."""

    text: str
    elsewhere: bool = False


class CannotWork(ValueError):
    """The part cannot do the conversion the project asks for, whatever its loss."""


@dataclass(frozen=True)
class Value:
    """One figure the loss is made of, at the worst of what is published."""

    amount: float
    display: str
    at_c: float | None              # the highest temperature it holds at, None: not said
    guaranteed: bool
    gaps: dict[str, Gap] = field(default_factory=dict)  # why it is not one at the
                                    # operating point, by condition
    basis: str = ""                 # a reading of it that the source does not confirm
    from_c: float | None = None     # the lowest temperature it holds at
    limit: bool = False             # a table's MIN or MAX: the part's own can be another

    @property
    def lacking(self) -> list[str]:
        """Why it may be too small for the operating point."""
        return [g.text for g in self.gaps.values() if g.level]

    @property
    def too_large(self) -> list[str]:
        """Why the part may lose less than it says: it was given where that is certain, or
        at a condition of which nobody knows which way it counts."""
        return [g.text for g in self.gaps.values() if g.level in (0, 2)]


@dataclass(frozen=True)
class Term:
    name: str
    nominal: float
    low: float
    high: float | None
    at_c: float = float("inf")      # above this temperature the term grows by ``drift``
    drift: float = 0.0
    hot: str | None = None          # why ``drift`` is a guess, so that ``high`` is unknown
    from_c: float = float("-inf")   # below this one ``low`` is less by up to ``fall``
    fall: float = 0.0

    def at(self, t_c: float) -> tuple[float, float, float | None]:
        over = max(0.0, t_c - self.at_c)
        grown = 1.0 + max(0.0, self.drift * over)
        unknown = self.high is None or (self.hot is not None and over > 0.5)
        shrunk = 1.0 + self.fall * (self.from_c - t_c) if t_c < self.from_c else 1.0
        return (self.low * (1.0 if self.hot else grown) / shrunk, self.nominal * grown,
                None if unknown else self.high * grown)


@dataclass(frozen=True)
class Loss:
    """The part's loss at one input and load, as a function of its temperature."""

    method: str                     # "computed" | "curve" | "efficiency" | "estimate"
    vin: float | None
    load: float
    terms: tuple[Term, ...]
    lacks: tuple[Lack, ...] = ()
    notes: tuple[str, ...] = ()
    unknown: bool = False           # ``nominal`` is not the part's: its main term is missing,
                                    # or another part's is in it
    vout: float | None = None       # the output voltage of this corner
    larger: tuple[str, ...] = ()    # why the part's own loss may be less than ``nominal``
    omits: str = ""                 # what a computed loss leaves out, for a part that passes
    partial: bool = False           # a term that the project brings is not in it

    def at(self, t_c: float) -> tuple[float, float, float | None]:
        rows = [t.at(t_c) for t in self.terms]
        highs = [h for *_, h in rows]
        high = None if self.lacks or None in highs else sum(highs)
        return sum(r[0] for r in rows), sum(r[1] for r in rows), high

    @property
    def over_counts(self) -> bool:
        """Is something in it that may not be the part's, or not lost at all?"""
        return any(t.low < t.nominal for t in self.terms)

    def lacks_at(self, t_c: float) -> list[Lack]:
        """Everything that leaves the loss without an upper end at ``t_c``."""
        return [*self.lacks, *(Lack(t.hot, elsewhere=True) for t in self.terms
                               if t.hot and t_c - t.at_c > 0.5)]


@dataclass(frozen=True)
class Case:
    """One candidate at the project's operating point."""

    part_class: str
    point: dict[str, Asked]
    values: dict[str, Value]
    flags: dict[str, object]
    vouts: tuple[float, ...]        # the ends of the project's output range, or its one
                                    # voltage; ``vout`` is the one of the corner tried
    channels: int = 1               # how many outputs, FETs or amplifiers are in the package
    vout: float | None = None
    chip: PartThermal = field(default_factory=PartThermal)
    ambient: Asked | None = None    # held against an efficiency; the rest follows the
                                    # temperature itself

    def span(self, word: str) -> tuple[float, float] | None:
        asked = self.point.get(word)
        return None if asked is None else asked.span


# =============================================================================
# Terms
# =============================================================================

def _faults(name: str, v: Value) -> list[Lack]:
    out = [Lack(f"{name} ({v.display}): {g}", elsewhere=True) for g in v.lacking]
    if not v.guaranteed:
        out.append(Lack(f"{name}: only a typical value is given ({v.display})"))
    if v.basis:
        out.append(Lack(f"{name}: {v.display} is {v.basis}"))
    return out


def _resistance(case: Case, key: str, name: str, amps2: float) -> tuple[Term | None, list[Lack]]:
    """``I² x R`` for a FET, with its rise over temperature."""
    v = case.values.get(key)
    if v is None:
        return None, [Lack(f"{name}: {key} is not given")]
    lacks = _faults(name, v)
    if v.at_c is None:
        lacks.append(Lack(f"{name}: {v.display} is given without a temperature, "
                          f"{_ROOM_C:g} °C is taken", elsewhere=True))
    stated = case.chip.on_resistance_drift
    at = _ROOM_C if v.at_c is None else v.at_c
    hot = None if stated is not None else (
        f"{name}: {v.display} holds up to {at:g} °C; above that a rise of "
        f"{ASSUMED_RDS_DRIFT:.1%}/K is assumed")
    watts = amps2 * v.amount
    return Term(name, watts, 0.0 if v.too_large else watts, watts, at,
                ASSUMED_RDS_DRIFT if stated is None else stated, hot,
                from_c=at, fall=STEEPEST_RDS_DRIFT if stated is None else stated), lacks


def _more_than(case: Case, terms: Iterable[Term], **named: str) -> tuple[str, ...]:
    """Why the terms that a figure from elsewhere gives may be more than the part loses."""
    there = {t.name for t in terms}
    return tuple(f"{name} ({v.display}) may be more than the part's: {g}"
                 for key, name in named.items() if name in there
                 and (v := case.values.get(key)) for g in v.too_large)


def _standing(case: Case, volts: float | None, others: Iterable[Term],
              ) -> tuple[list[Term], list[Lack]]:
    """``V x IQ``. One with a gap is doubled where that hardly matters, see the module."""
    v = case.values.get("quiescent_current")
    if v is None:
        return [], [Lack("supply current: quiescent_current is not given")]
    if volts is None:
        return [], [Lack("supply current: its voltage is not known (state "
                         "operating_point.input_voltage)")]
    stated = case.chip.quiescent_drift
    watts = volts * v.amount
    at = _ROOM_C if v.at_c is None else v.at_c
    lacks = _faults("supply current", v)
    hot = None if stated is not None else (
        f"supply current: {v.display} is not given above {at:g} °C")
    term = Term("supply current", watts, 0.0 if v.too_large else watts, watts, at,
                stated or 0.0, hot,     # one given for a hotter part says nothing of this one
                from_c=float("-inf") if v.from_c is None else v.from_c, fall=float("inf"))
    if watts <= _SMALL_SHARE * (watts + sum(t.nominal for t in others)):
        return [replace(term, high=2 * watts, hot=None)], []
    return [term], lacks


def _whole(name: str, watts: float) -> Term:
    return Term(name, watts, watts, watts)


# =============================================================================
# One model per class: the loss at one input voltage and load
# =============================================================================

def _signed(case: Case, vin: float) -> float:
    if case.vout is None:
        msg = "output voltage"
        raise KeyError(msg)
    return vin * case.vout


def _linear(case: Case, vin: float, load: float, *, external: bool = False) -> Loss:
    same_side = _signed(case, vin) >= 0
    size_in, size_out = abs(vin), abs(case.vout)
    if not same_side or size_in < size_out:
        msg = f"a linear regulator cannot make {case.vout:g} V from {vin:g} V"
        raise CannotWork(msg)
    if external or case.flags.get("external_pass"):
        watts = (size_in - size_out) * load
        return Loss("computed", vin, load, (), unknown=True, lacks=(
            Lack("a linear controller: its external pass transistor's loss is not the part's"
                 + (f": judge that transistor on its {watts:.3g} W" if watts else "")),))
    kind = str(case.flags.get("reference_type") or "")
    if kind.lower() == "shunt":
        return Loss("computed", vin, load, (), unknown=True, lacks=(
            Lack("a shunt reference's loss depends on its series resistor"),))
    terms = [_whole("pass element (VIN - VOUT) x I", (size_in - size_out) * load)]
    iq, lacks = _standing(case, size_in, terms)
    if case.part_class == "voltage_reference" and not kind:
        lacks.append(Lack("series or shunt is not said; a series reference is taken"))
    return Loss("computed", vin, load, (*terms, *iq), tuple(lacks),
                (_NO_LOAD_IQ,) if load else ())


def _duty(case: Case, vin: float, load: float) -> tuple[float, float, float]:
    """``(inductor current, high-side share, voltage switched)`` of an ideal converter."""
    up, down, out = _signed(case, vin), abs(vin), abs(case.vout)
    kind = case.part_class
    if kind == "power_module":                      # its topology is not said
        return load * max(1.0, out / down), 1.0, max(down, out)
    if up < 0:                                      # an inverting buck-boost
        if kind != "buck_boost":
            msg = f"a {kind} converter cannot make {case.vout:g} V from {vin:g} V"
            raise CannotWork(msg)
        return load * (down + out) / down, out / (down + out), down + out
    if kind == "boost":
        if out <= down:
            msg = f"a boost converter cannot make {out:g} V from {down:g} V"
            raise CannotWork(msg)
        return load * out / down, down / out, out   # its high side is the rectifier
    if kind == "buck_boost":
        return load * max(1.0, out / down), 1.0, max(down, out)
    if out > down:
        msg = f"a {kind} converter cannot make {out:g} V from {down:g} V"
        raise CannotWork(msg)
    return load, out / down, down


def _from_total(case: Case, method: str, vin: float, load: float,
                etas: tuple[float, float, float], notes: tuple[str, ...]) -> Loss:
    """The loss an efficiency means, and how much of it is certainly the part's.
    ``etas`` are the worst, the read and the best efficiency, in percent."""
    out_w = abs(case.vout) * load
    high, total, low = (out_w * (100.0 / e - 1.0) for e in etas)
    outside, notes = 0.0, list(notes)
    alone = case.part_class == "power_module"
    external = not alone and case.flags.get("fet_integrated") is False
    if external:
        notes.append("the loss includes the external FETs' and the inductor's: the part's "
                     "own is less")
    elif case.chip.inductor_dcr is not None:
        amps = _duty(case, vin, load)[0]
        outside, alone = amps * amps * case.chip.inductor_dcr, True
        notes.append(f"{outside:.3g} W of the inductor's DCR is taken off; its core loss "
                     f"is still in")
        if outside >= total:
            outside, alone = 0.0, False
            notes[-1] = ("the inductor's DCR would lose more than the efficiency says is "
                         "lost: nothing is taken off")
    elif not alone:
        notes.append("the loss includes the inductor's: the part's own is less (state "
                     "inductor_dcr)")
    return Loss(method, vin, load, (Term(
        "conversion loss", total - outside, max(0.0, low - outside) if alone else 0.0,
        high - outside),), notes=tuple(notes), unknown=external)


_OPEN = ("ambient", "frequency")


def _held(gaps: dict[str, Gap]) -> tuple[dict[str, str], list[str]]:
    """``(why an efficiency does not apply, by condition, what it leaves open)``. It applies at the
    input, output and load it is given for. Another ambient leaves its loss without an upper
    end, as does a switching frequency it does not say; one it gives elsewhere is another
    converter's."""
    no = {word: g.text for word, g in gaps.items()
          if word not in _OPEN or (word == "frequency" and g.level >= 2)}
    return no, [g.text for word, g in gaps.items() if word in _OPEN and word not in no]


def _out_of_use(why: list[tuple[str, dict[str, str]]]) -> list[str]:
    """Why no curve applies, from ``(curve, why not, by condition)`` of each. With more than
    two, only the one that comes nearest, by how much keeps it out, and of the others how
    many each condition keeps out (#756)."""
    near = sorted(why, key=lambda w: (len(w[1]), w[0]))[:1] if len(why) > 2 else why
    out = [f"{name} does not apply: {'; '.join(no.values())}" for name, no in near]
    if len(near) < len(why):
        rest = [w for w in why if w is not near[0]]
        counts = Counter(word for _, no in rest for word in no)
        out.append(f"{len(rest)} more efficiency curves do not apply: " + ", ".join(
            f"{n} for the {word}" for word, n in counts.most_common()))
    return out


def _at(case: Case, vin: float | Asked, load: float) -> dict[str, Asked]:
    """The project's point at one input and load, for comparing a curve with it."""
    return {**case.point, **({"ambient": case.ambient} if case.ambient else {}),
            "output voltage": Asked((case.vout,) * 2),
            "supply": vin if isinstance(vin, Asked) else Asked((vin,) * 2),
            "load": Asked((load,) * 2)}


def _curve_loss(case: Case, vin: float, load: float) -> tuple[Loss | None, list[str]]:
    """The loss from the curves given at this input, output and load: of several the worst
    efficiency. Those at the project's switching frequency come first, or where it states
    none those that say no other than the part is listed with. Else why each does not
    apply."""
    asked = case.point["supply"]
    here = asked if asked.nominal == vin else Asked((vin,) * 2)
    found, why = [], []
    for c in case.chip.curves:
        gaps = c.gaps(_at(case, here, load))
        far, left_open = _held(gaps)
        read = c.read(load)
        if far or read.value is None:
            why.append((c.label, far or {"value at this load": read.why}))
        else:
            other = [] if "frequency" in case.point else _not_as_listed(case, c)
            found.append((read.value - c.uncertainty, read.value, c, left_open + other,
                          bool(other) or "frequency" in gaps))
    if not found:
        return None, _out_of_use(why)
    worst, eta, c, left_open, _ = min(found, key=lambda x: (x[4], x[0], x[1], x[2].label))
    if worst <= 0:
        return None, [f"{c.label} does not apply: it is as uncertain as it is large"]
    read = "" if c.reviewed else ", not reviewed"
    loss = _from_total(case, "curve", vin, load,
                       (worst, eta, min(eta + c.uncertainty, 100.0)),
                       (f"efficiency {eta:.4g} % from {c.label}{read}", _TYPICAL,
                        *_frequency_note(case, c)))
    return replace(loss, lacks=tuple(
        Lack(f"efficiency curve: {text}", elsewhere=True) for text in left_open)), []


def _not_as_listed(case: Case, c: Curve) -> list[str]:
    """That a curve was measured at another switching frequency than the part is listed
    with, if it was (#721). One limit of a range, which a resistor may set, tells nothing."""
    span, own = c.series.given().spans.get("freq"), case.values.get("switching_frequency")
    if span is None or own is None or own.limit:
        return []
    if span[0] * (1 - _SAME_FREQUENCY) <= own.amount <= span[1] * (1 + _SAME_FREQUENCY):
        return []
    at = span_text(span, "Hz")
    return [f"frequency: given at {at}, the part is listed with {own.display}"]


def _frequency_note(case: Case, c: Curve) -> list[str]:
    """At what switching frequency a curve was measured, where the project states none."""
    if "frequency" in case.point:
        return _not_as_listed(case, c)
    span = c.series.given().spans.get("freq")
    return [] if span is None else [
        f"it was measured at {span_text(span, 'Hz')}: state operating_point.frequency"]


def _table_loss(case: Case, vin: float, load: float) -> Loss | None:
    """The loss from an ``efficiency_pct`` that is given at the project's point as it
    stands, of which this is the full load."""
    v = case.values.get("efficiency_pct")
    stated = all(w in case.point and not case.point[w].implied
                 for w in ("supply", "output voltage", "load"))
    if v is None or not stated or load != case.point["load"].span[1] or not 0 < v.amount < 100:
        return None
    far, left_open = _held(v.gaps)
    if far:
        return None
    loss = _from_total(case, "efficiency", vin, load, (v.amount,) * 3,
                       (f"efficiency {v.display} from the datasheet's table",
                        *(() if v.guaranteed else (_TYPICAL,))))
    if case.ambient is not None and (v.at_c is None or v.at_c < case.ambient.span[1]):
        at = "without an ambient" if v.at_c is None else f"up to {v.at_c:g} °C"
        left_open.append(f"{v.display} is given {at}, project is "
                         f"{span_text(case.ambient.span, '°C')}")
    return replace(loss, lacks=tuple(
        Lack(f"efficiency: {text}", elsewhere=True) for text in left_open))


def _estimate(case: Case, vin: float, load: float, why: list[str]) -> Loss:
    amps, high_share, swing = _duty(case, vin, load)
    lacks = [Lack(w, elsewhere=True) for w in why]
    if case.flags.get("fet_integrated") is False:
        iq, more = _standing(case, abs(vin), [])
        return Loss("estimate", vin, load, tuple(iq), (*lacks, *more, Lack(
            "a controller with external FETs: their loss is not the part's, and its gate "
            "drive loss needs their gate charge")), unknown=True, partial=True)
    terms: list[Term] = []
    four = case.part_class == "power_module" or (case.part_class == "buck_boost"
                                                 and _signed(case, vin) > 0)
    low_share = 1.0 if four else 1.0 - high_share
    rectifier = "high_side_rds_on" if case.part_class == "boost" else "low_side_rds_on"
    for key, name, share in (("high_side_rds_on", "high-side FET", high_share),
                             ("low_side_rds_on", "low-side FET", low_share)):
        if key == rectifier and case.flags.get("synchronous") is False:
            lacks.append(Lack("the rectifier diode's loss, which is the part's if the diode "
                              "is inside"))
            continue
        term, more = _resistance(case, key, name, amps * amps * share)
        lacks += more
        terms += [term] if term else []
    if four and terms:      # two FETs conduct at any time, which of the four is not said
        least = min(t.nominal for t in terms) if len(terms) == 2 else 0.0
        terms = [replace(t, low=min(t.low, least)) for t in terms]
    main = {"boost": "low-side FET"}.get(case.part_class, "high-side FET")
    unknown = all(t.name != main for t in terms)
    overlap, freq = case.chip.transition_s, _switching(case)
    if overlap is None or freq is None:
        lacks.append(Lack("switching loss: " + " and ".join(
            ([] if overlap else ["no transition_time is given"])
            + ([] if freq else ["no single switching_frequency is given"]))))
    else:
        # half the product of voltage and current, over both edges of each cycle
        each = swing * amps * overlap
        terms.append(Term("switching loss", each * freq[1], each * freq[0], each * freq[1]))
    iq, more = _standing(case, abs(vin), terms)
    lacks += [*more, Lack("gate drive, dead time, inductor ripple and the current that "
                          "rises with the loss itself")]
    return Loss("estimate", vin, load, (*terms, *iq), tuple(lacks), unknown=unknown,
                notes=(_ESTIMATED,), partial=True, larger=_more_than(
                    case, (*terms, *iq), high_side_rds_on="high-side FET",
                    low_side_rds_on="low-side FET", quiescent_current="supply current"))


def _switching(case: Case) -> tuple[float, float] | None:
    """The lowest and the highest frequency the part may switch at: the project's, and the
    one the part is listed with."""
    own, asked = case.values.get("switching_frequency"), case.span("frequency")
    known = [*(asked or ()), *([own.amount] if own else [])]
    return (min(known), max(known)) if known else None


def _switcher(case: Case, vin: float, load: float) -> Loss:
    if sign := case.flags.get("linear"):        # by its listing it is none (#725)
        return _linear(case, vin, load, external=sign.external)
    _duty(case, vin, load)              # can the topology do it at all?
    loss, why = _curve_loss(case, vin, load)
    return loss or _table_loss(case, vin, load) or _estimate(case, vin, load, why)


def _switched(case: Case, vin: float, load: float) -> tuple[Term | None, Lack | None]:
    """What a MOSFET loses by switching the supply at the load current at the stated
    frequency (#818): half the product of the two over both edges of each cycle. It needs
    how long an edge takes, which depends on the driver and which no listing gives. None of
    it is certain: a synchronous rectifier switches at almost no voltage."""
    if "frequency" not in case.point:
        return None, None
    needs = [*(["part_thermal.transition_time"] if case.chip.transition_s is None else []),
             *(["operating_point.input_voltage"] if "supply" not in case.point else [])]
    if needs:
        return None, Lack(f"switching loss, which the stated frequency brings: give "
                          f"{' and '.join(needs)}")
    most = abs(vin) * load * case.chip.transition_s * case.span("frequency")[1]
    return Term("switching loss", most, 0.0, most), None


def _mosfet(case: Case, vin: float, load: float) -> Loss:
    if "gate drive" not in case.point:
        return Loss("computed", None, load, (), unknown=True, lacks=(
            Lack("on-resistance: state operating_point.gate_voltage"),))
    term, lacks = _resistance(case, "rds_on", "on-resistance", load * load)
    switching, lack = _switched(case, vin, load)
    notes = (_SWITCHED, _UNCOUNTED) if switching else (
        "conduction only: a FET that switches also has switching loss",)
    terms = tuple(t for t in (term, switching) if t)
    return Loss("computed", vin if switching else None, load, terms,
                (*lacks, *([lack] if lack else [])), notes, unknown=term is None,
                larger=_more_than(case, terms, rds_on="on-resistance"),
                partial=lack is not None, omits=_UNCOUNTED if switching else "")


def _load_switch(case: Case, vin: float, load: float) -> Loss:
    term, lacks = _resistance(case, "on_resistance", "on-resistance", load * load)
    iq, more = _standing(case, abs(vin), [term] if term else [])
    terms = (*([term] if term else []), *iq)
    return Loss("computed", vin, load, terms, (*lacks, *more), unknown=term is None,
                larger=_more_than(case, terms, on_resistance="on-resistance",
                                  quiescent_current="supply current"))


def _amplifier(case: Case, supply: float, load: float) -> Loss:
    iq, lacks = _standing(case, supply, [])
    out = [Term("output stage, at most supply x load", supply * load, 0.0, supply * load)] \
        if load else []
    if "load" not in case.point:
        lacks.append(Lack("output stage: state operating_point.load_current, 0 if there is "
                          "none"))
    return Loss("computed", supply, load, (*iq, *out), tuple(lacks), unknown=not iq)


_Model = Callable[[Case, float, float], Loss]
_MODELS: dict[str, _Model] = {
    "ldo": _linear, "voltage_reference": _linear,
    **dict.fromkeys(("buck", "boost", "buck_boost", "power_module"), _switcher),
    "mosfet": _mosfet, "load_switch": _load_switch,
    "opamp": _amplifier, "comparator": _amplifier}
#: The classes whose loss is modelled, and those where an efficiency curve gives it.
LOSS_CLASSES = frozenset(_MODELS)
CURVE_CLASSES = frozenset(k for k, model in _MODELS.items() if model is _switcher)
#: The fields read for a loss.
LOSS_INPUTS = ("quiescent_current", "high_side_rds_on", "low_side_rds_on", "rds_on",
               "on_resistance", "switching_frequency")
_AMPLIFIERS = ("opamp", "comparator")


# =============================================================================
# The corners
# =============================================================================

def missing_point(case: Case) -> list[str]:
    """What the spec has to state before a loss can be computed."""
    kind, out = case.part_class, []
    if kind != "mosfet" and "supply" not in case.point:
        out.append("operating_point.supply" if kind in _AMPLIFIERS
                   else "operating_point.input_voltage")
    if kind not in _AMPLIFIERS and "load" not in case.point:
        out.append("operating_point.load_current")
    if kind not in (*_AMPLIFIERS, "mosfet", "load_switch") and not case.vouts:
        out.append("operating_point.output_voltage")
    return out


def _inputs(case: Case) -> list[float]:
    span = case.span("supply")
    if span is None:
        return [0.0]
    nominal = case.point["supply"].nominal
    # a curve is read at the nominal input of a rail with a tolerance, the rest at its ends
    middle = [nominal] if nominal is not None and case.chip.curves else []
    return sorted({*span, *middle})


def _attempt(case: Case, vin: float, load: float) -> Loss | str:
    """The loss at one corner, or why the part cannot work there."""
    try:
        loss = _MODELS[case.part_class](case, vin, load)
    except CannotWork as e:
        return str(e)
    if case.channels > 1 and load:
        loss = replace(loss, lacks=(*loss.lacks, Lack(
            f"{case.channels} channels in one package: the load is taken as one channel's, "
            f"and the others' loss is not in it")))
    return replace(loss, vout=case.vout)


def _tried(case: Case, loads: list[float]) -> tuple[list[Loss], list[str]]:
    """The losses at one output voltage that count, and why the part cannot do the rest."""
    tried = [_attempt(case, vin, load) for load in loads for vin in _inputs(case)]
    found = [x for x in tried if isinstance(x, Loss)]
    asked = case.point.get("supply")
    curves = {x.load for x in found if x.method == "curve"}
    if curves:      # below the first load a curve covers the part loses less than there
        found = [x for x in found if x.load >= min(curves)]
        if asked and asked.nominal is not None:
            # the curve of the rail's nominal voltage stands for the rail (as in #590)
            found = [x for x in found if x.method == "curve" or x.load not in curves]
    return found, [x for x in tried if isinstance(x, str)]


def _worst(case: Case, loads: list[float], t_c: float) -> Loss:
    """The input, output and load at which the part gets hottest: the loss that is not even
    known first, then the largest."""
    tried = [_tried(replace(case, vout=v), loads) for v in case.vouts or (None,)]
    found = [x for losses, _ in tried for x in losses]
    cannot = [x for _, texts in tried for x in texts]
    if not found:
        raise CannotWork(cannot[0])
    worst = max(found, key=lambda x: (x.unknown, x.at(t_c)[1], x.load, x.vin or 0.0,
                                      abs(x.vout or 0.0)))
    shaky = next((x for x in found if x.method == "estimate" and worst.method == "curve"), None)
    if shaky:
        worst = replace(worst, lacks=(*worst.lacks, Lack(
            f"no curve covers {_corner(shaky)}, where only an estimate can be made")))
    if cannot:
        worst = replace(worst, lacks=(*worst.lacks, Lack(cannot[0])))
    return worst


def _corner(x: Loss) -> str:
    volts = [span_text((v, v), "V") for v in (x.vin, x.vout) if v is not None]
    at = f"{' to '.join(volts)} and " if volts else ""
    return f"{at}{span_text((x.load, x.load), 'A')}"


def full_load(case: Case, t_c: float) -> Loss:
    """The loss for heat: the worst over the project's input and load ranges."""
    low, high = case.span("load") or (0.0, 0.0)
    between = [x for c in case.chip.curves for x in c.loads_within(low, high)]
    return _worst(case, sorted({low, high, *between}), t_c)


def light_load(case: Case, t_c: float) -> Loss:
    """The loss at the lightest load: the low end of the project's range, or no load at all
    where it states one load."""
    low, high = case.span("load") or (0.0, 0.0)
    return _worst(case, [low if low < high else 0.0], t_c)
