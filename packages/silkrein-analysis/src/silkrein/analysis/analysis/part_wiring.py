"""LEDs with nothing to limit their current, and diodes that conduct the wrong way (#868).

**LED current.** Both pins of a single LED are followed, through series resistors, to what
drives them: a rail, a ground, a transistor switch or a push-pull pin of a logic part. With no
resistor anywhere in that loop the LED is a finding. With one, the current is
``(V - Vf) / R``, and a finding only where the whole forward-voltage range of the LED's colour
(1.6 V to 3.2 V when nobody says the colour) gives more than its limit or less than 0.05 mA. A
driver chip, a connector and a bipolar transistor may limit the current themselves, so an LED on
one of these is ``not_assessed``, never a finding.

A second LED in series takes an LED's voltage as well. Another diode there takes 0.2 V (a
Schottky at a fraction of a milliamp) to 1.0 V (a small silicon diode at 10 mA and more). That
is an LED or a diode the same way round as the LED, by the A and K pins of both. One in reverse
blocks the LED, or breaks down at a voltage that is not read (a Zener, a TVS, an LED at a few
volts), so the LED is ``not_assessed``, whatever the part number (#1100, #1113).
Only where a resistor alone keeps the LED dark is it a finding still:
a diode takes from the current and adds nothing. Without those pin names,
or with a two-way TVS, the text and the part number say what may break down: such a part may
take any part of the supply, so an LED behind it is never found to get too much.

**Diodes.** A diode across a relay coil, a solenoid or a motor blocks while the load is on: its
cathode is on the supply side. The other way round it shorts the switch when that turns on. A
diode from a rail to ground with its anode on the rail is a short as well. Anode and cathode are
read from the pin names; a diode without them in one of these two places is ``not_assessed``.

**The limits.** The upper one is the LED's own rated current where its part record has one
(#1286): ``ratings.current_a`` of a spec, or a field such as ``Forward Current`` of a symbol.
Otherwise it is the argument ``led_max_a``. Its default of 30 mA, and the 0.05 mA of
``led_min_a``, are for an indicator LED and from no datasheet, so a power or infrared LED with no
rated current is not held to the upper one.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field

from silkrein.analysis.analysis.checks import _strip_pad_suffix
from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _is_dnp,
    _is_test_point,
    _library,
    _passive_kind,
    _prefix,
    _symbol,
    _text,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.supply_domains import io_domains, pin_candidates
from silkrein.core.component_values import parse, parse_value

#: The defaults of ``check_part_wiring``, for an indicator LED.
LED_MAX_A, LED_MIN_A = 30e-3, 0.05e-3
#: A symbol field that holds an LED's rated continuous current. A peak or pulse figure is not it.
_RATED_FIELD = re.compile(
    r"I_?F(?:_?max)?|(?:max(?:imum)?[ _.]*)?(?:continuous[ _]*|DC[ _]*)?forward[ _]*current"
    r"(?:[ _]*\(?(?:I_?F|max)\)?)?|rated[ _]*current|current[ _]*rating", re.IGNORECASE)
#: A supply nobody states is taken to be no higher than this when a resistor looks too large.
_ANY_SUPPLY_V = 60.0
_LOWEST_IO_V = 1.6
_MAX_HOPS = 5

#: (word in the part's text, its forward voltage in V at a few mA)
_COLOURS = (
    (r"infra-?red|\bIR\b", (1.0, 1.6)), (r"red|orange|amber|yellow", (1.6, 2.4)),
    (r"blue|white|\bUV\b|pink|violet|purple", (2.6, 3.6)), (r"green", (1.8, 3.3)),
)
_UNKNOWN_COLOUR = (1.6, 3.2)
#: What a diode that is no LED takes in series with one, and one that may break down first.
_DIODE_V, _ZENER_V = (0.2, 1.0), (0.2, float("inf"))
_ZENER = re.compile(r"zener|TVS|\bBZ[A-Z]|\b1N(?:47|52|53|59)\d\d|\bMM[SB35]?Z|\bSM[ABCF]J"
                    r"|\bZMM|\bTZM|\bPDZ|\bP[46]KE|\b1\.5KE|\bPESD", re.IGNORECASE)
_POWER_LED = re.compile(r"infra-?red|\bIR\b|power|high.?current|\d ?W\b|\b[1-9]\d{2,} ?mA",
                        re.IGNORECASE)
_OWN_LIMIT = re.compile(r"resistor|\b\d+(?:\.\d+)? ?V\b", re.IGNORECASE)
_LED = re.compile(r"(?<![A-Za-z])LEDs?(?![A-Za-z])|LED_", re.IGNORECASE)
_LOGIC_LIBRARY = re.compile(r"MCU_|RF_Module|CPU|CPLD|FPGA|74|4xxx|Logic_Gate", re.IGNORECASE)
_LOGIC_VALUE = re.compile(r"STM32|ESP32|ESP8266|RP2[03]|ATMEGA|ATTINY|ATSAM|NRF5|\b74[A-Z]",
                          re.IGNORECASE)
_PUSH_PULL = {"output", "bidirectional", "tri_state"}
_COIL = re.compile(r"relay|coil(?!craft)|solenoid|valve|motor(?!ola)|electromagnet", re.IGNORECASE)
_CONTACT = re.compile(r"\d\d|NO\d*|NC\d*|COM\d*", re.IGNORECASE)
_TWO_WAY = re.compile(r"bi-?directional|^D_TVS(?![A-Za-z])", re.IGNORECASE)
#: The part number of a two-way TVS ends in CA, whatever symbol it is drawn with.
#: ``CA`` straight after the voltage; an ordering suffix may follow (``SMAJ5.0CA_R1``, ``CAHE3``).
_TWO_WAY_TVS = re.compile(r"\b(?:SM|P[46]KE|1\.5KE)[A-Z\d.]*\dCA", re.IGNORECASE)
_BELOW_GROUND = re.compile(r"VEE|NEG|MINUS|VBB|VGL|VNN|(?:^|/)-|V-$", re.IGNORECASE)


@dataclass(frozen=True)
class _End:
    """What one side of an LED reaches."""
    kind: str                       # rail | ground | pin | unknown
    where: str                      # for the message, or why it is unknown
    volts: float | None = None      # the rail's, or the high level of the pin
    ohms: float = 0.0
    resistors: tuple[str, ...] = ()
    unread: tuple[str, ...] = ()    # resistors whose value cannot be read
    leds: int = 0                   # further LEDs in series
    diodes: tuple[tuple[float, float], ...] = ()    # what each other diode in series takes
    reverse: tuple[str, ...] = ()   # those of them that are the other way round than the LED


@dataclass
class _Report:
    violations: list[dict] = field(default_factory=list)
    open: list[dict] = field(default_factory=list)
    leds: int = 0
    load_diodes: int = 0

    def ask(self, ref: str, reason: str) -> None:
        self.open.append({"ref": ref, "reason": reason})

    def find(self, kind: str, severity: str, ref: str, nets: Iterable[str], reason: str,
             fix: str) -> None:
        self.violations.append({"kind": kind, "severity": severity, "ref": ref,
                                "nets": sorted(set(nets)), "reason": reason, "suggested_fix": fix})


class _Circuit:
    def __init__(self, graph: NetGraph, led_min_a: float = LED_MIN_A,
                 led_max_a: float = LED_MAX_A):
        self.graph = graph
        self.led_min_a, self.led_max_a = led_min_a, led_max_a
        self.fitted = {r: c for r, c in graph.components.items() if not _is_dnp(c)}
        #: ref -> {pad: (bare pin name, pin type, net)}
        self.pins: dict[str, dict[str, tuple[str, str, str]]] = {}
        for net, nodes in graph.nets.items():
            for n in nodes:
                pad = str(n["pin"])
                self.pins.setdefault(n["ref"], {})[pad] = (
                    _strip_pad_suffix(n.get("pinfunction") or "", pad).strip("~{}"),
                    (n.get("pintype") or "").partition("+")[0], net)
        self.domains = io_domains(graph)
        #: the highest rail somebody states a voltage for: nothing on the board drives higher
        self.highest = max((t.voltage_nominal_v for t in graph.net_tags.values()
                            if t.voltage_nominal_v), default=None)

    def comp(self, ref: str) -> dict:
        return self.graph.components.get(ref, {})

    def high_level(self, ref: str, name: str) -> float | None:
        """The voltage a pin of ``ref`` drives high, when its supplies leave one answer. A core
        supply feeds no pin."""
        found = pin_candidates(self.domains[ref], name) if ref in self.domains else {}
        volts = [v for v in found if v >= _LOWEST_IO_V]
        return volts[0] if len(volts) == 1 else None

    def far(self, ref: str, pad: str) -> str | None:
        """The net past ``pad`` of a two-pin part, or of one resistor of a pack."""
        pins = self.pins[ref]
        if len(pins) == 2:
            return next(net for p, (_n, _t, net) in pins.items() if p != pad)
        if m := re.fullmatch(r"(R\d+)\.([12])", pins[pad][0]):
            other = f"{m.group(1)}.{'21'[int(m.group(2)) - 1]}"
            return next((net for n, _t, net in pins.values() if n == other), None)
        return None

    def on(self, net: str, *, but: set[str]) -> list[tuple[str, str]]:
        """``(ref, pad)`` on ``net`` that carry current: no capacitor, no test point."""
        return [(n["ref"], str(n["pin"])) for n in self.graph.nodes_on(net)
                if n["ref"] in self.fitted and n["ref"] not in but
                and _passive_kind(self.comp(n["ref"])) != "C"
                and not _is_test_point(self.comp(n["ref"]))
                and not n["ref"].startswith("#")]

    def anode_cathode(self, ref: str) -> tuple[str, str] | None:
        """``(anode's net, cathode's net)`` of a two-pin diode whose pins say it."""
        by = {name.upper(): net for name, _t, net in self.pins[ref].values()}
        if len(self.pins[ref]) != 2 or len(by) != 2:
            return None
        anode = by.get("A", by.get("ANODE"))
        cathode = by.get("K", by.get("C", by.get("CATHODE")))
        return None if anode is None or cathode is None else (anode, cathode)

    def anode_on(self, ref: str, net: str) -> bool | None:
        """Whether the anode of the diode ``ref`` is its pin on ``net``; None when nothing says."""
        ends = self.anode_cathode(ref)
        return None if ends is None or ends[0] == ends[1] else ends[0] == net


def _is_led(comp: dict) -> bool:
    if _passive_kind(comp) or _is_connector(comp):
        return False
    sym, lib = _symbol(comp), _library(comp)
    if lib == "LED" or _LED.search(sym):
        return True
    return bool(re.match(r"D(_|$)", sym)) and bool(
        _LED.search(f"{comp.get('value') or ''} {comp.get('footprint') or ''}"))


def _is_resistor(comp: dict) -> bool:
    return _passive_kind(comp) == "R" or bool(re.match(r"R_(Pack|Network)", _symbol(comp)))


def _ohms(value: str | None) -> float | None:
    """``330``, ``4k7``; also the value inside a house part name, ``R0402_300R_1%``, when just
    one word of it is a resistance."""
    if (read := parse_value(value)) is not None:
        return read
    words = {parse_value(w) for w in re.split(r"[_,/\s]+", value or "")
             if re.fullmatch(r"\d+(?:\.\d+)?[RkKM]\d*", w)}
    return words.pop() if len(words) == 1 else None


# --- what drives one side of an LED -------------------------------------------------

def _follow(c: _Circuit, start: str, led: str) -> _End:
    """From ``start`` through what is in series with ``led`` to what drives it."""
    net, seen = start, {led}
    ohms, resistors, unread, leds, diodes, reverse = 0.0, [], [], 0, [], []
    for _hop in range(_MAX_HOPS):
        end = _terminal(c, net, seen)
        if isinstance(end, _End):
            return _End(end.kind, end.where, end.volts, ohms + end.ohms,
                        (*resistors, *end.resistors), (*unread, *end.unread), leds, tuple(diodes),
                        tuple(reverse))
        ref, step = end[0], c.far(*end)
        comp = c.comp(ref)
        seen.add(ref)
        if step is None:
            return _End("unknown", f"where {ref} leads is not in its pin names", None, ohms,
                        (*resistors, ref), (*unread, ref), leds, tuple(diodes),
                        tuple(reverse))
        if _is_resistor(comp):
            resistors.append(f"{ref} ({comp.get('value') or 'no value'})")
            read = _ohms(comp.get("value"))
            if read is None:
                unread.append(ref)
            else:
                ohms += read
        elif _is_led(comp) or _is_diode(comp):
            forward = _is_forward(c, ref, net, led, start)
            if forward is False:        # an LED too: it takes no forward voltage (#1113)
                reverse.append(ref)
                diodes.append(_ZENER_V)
            elif _is_led(comp):
                leds += 1
            else:
                diodes.append(_DIODE_V if forward or not _may_break_down(comp) else _ZENER_V)
        net = step
    return _End("unknown", f"more than {_MAX_HOPS} parts are in series", None, ohms,
                tuple(resistors), tuple(unread), leds, tuple(diodes), tuple(reverse))


def _is_two_way(comp: dict) -> bool:
    said = f"{_symbol(comp)} {comp.get('description') or ''}"
    return bool(_TWO_WAY.search(said) or _TWO_WAY_TVS.search(str(comp.get("value") or "")))


def _may_break_down(comp: dict) -> bool:
    """A Zener or a TVS by its text or part number, for a diode whose direction is not known."""
    return _is_two_way(comp) or bool(_ZENER.search(_text(comp)))


def _is_forward(c: _Circuit, ref: str, net: str, led: str, start: str) -> bool | None:
    """Whether the diode or LED ``ref``, met at ``net`` on the way from the LED's net
    ``start``, is the same way round in the loop as the LED; None when the pins do not say."""
    if _is_two_way(c.comp(ref)):
        return None
    met_at_anode, from_anode = c.anode_on(ref, net), c.anode_on(led, start)
    return None if met_at_anode is None or from_anode is None else met_at_anode != from_anode


def _terminal(c: _Circuit, net: str, seen: set[str]) -> _End | tuple[str, str]:
    """What ends the path at ``net``, or the ``(ref, pad)`` of the one part it goes on by."""
    kind = c.graph.net_kind(net)
    if kind in ("power", "ground"):
        volts = 0.0 if kind == "ground" else c.graph.net_tags[net].voltage_nominal_v
        return _End("rail" if kind == "power" else "ground", net, volts)
    on = c.on(net, but=seen)
    others = [(r, p) for r, p in on if not _parallel(c, r, p, seen)]
    if not others and len(on) == 1 and c.anode_cathode(on[0][0]) and not (
            {n["ref"] for n in c.graph.nodes_on(net)} - seen - {on[0][0]}):
        # The two LEDs are all there is on the net, so they are in series, back to back
        # (#1113). A test point or any other part may feed it: then it stays unknown.
        others = on
    if len(others) != 1:
        what = ", ".join(r for r, _p in others)
        return _End("unknown", f"{what} are all on {net}" if others else f"nothing drives {net}")
    ((ref, pad),) = others
    comp, (name, ptype, _net) = c.comp(ref), c.pins[ref][pad]
    diode = (_is_led(comp) or _is_diode(comp)) and len(c.pins[ref]) == 2
    if diode or _is_resistor(comp) or _passive_kind(comp) in ("L", "FB", "F"):
        return ref, pad
    if switched := _through_fet(c, ref, name, seen):
        return switched
    if _is_push_pull(comp, name, ptype):
        return _End("pin", f"{ref}.{pad} ({name})", c.high_level(ref, name))
    said = f"{ref}.{pad}" + (f" ({name})" if name else "")
    return _End("unknown", f"whether {said} limits the current is not on the schematic")


def _parallel(c: _Circuit, ref: str, pad: str, seen: set[str]) -> bool:
    """A further LED fed from the same net the same way round as the one being followed."""
    names = {c.pins[r][p][0].upper() for r in seen if _is_led(c.comp(r)) for p in c.pins[r]
             if c.pins[r][p][2] == c.pins[ref][pad][2]}
    return _is_led(c.comp(ref)) and c.pins[ref][pad][0].upper() in names


def _through_fet(c: _Circuit, ref: str, name: str, seen: set[str]) -> _End | None:
    """The rail or ground a MOSFET's channel joins its drain to."""
    pins = c.pins[ref]
    if name.upper() not in ("D", "DRAIN") or len({n.upper()[:1] for n, _t, _x in pins.values()}
                                                 & {"G", "D", "S"}) != 3:
        return None
    sources = {net for n, _t, net in pins.values() if n.upper() in ("S", "SOURCE")}
    if len(sources) != 1:
        return None
    (net,) = sources
    end = _terminal(c, net, {*seen, ref})
    if not isinstance(end, _End):
        return _End("unknown", f"{end[0]} at the source of {ref} may set the current")
    if end.kind not in ("rail", "ground"):
        return None
    return _End(end.kind, f"{end.where} through {ref}", end.volts)


def _is_push_pull(comp: dict, name: str, ptype: str) -> bool:
    known = _LOGIC_LIBRARY.match(_library(comp)) or _LOGIC_VALUE.search(
        f"{comp.get('value') or ''} {_symbol(comp)}")
    return bool(known) and ptype in _PUSH_PULL and bool(name)


# --- LEDs ---------------------------------------------------------------------------

def _forward_voltage(comp: dict) -> tuple[float, float]:
    said = f"{comp.get('value') or ''} {comp.get('description') or ''} {_symbol(comp)}"
    return next((v for word, v in _COLOURS if re.search(word, said, re.IGNORECASE)),
                _UNKNOWN_COLOUR)


def _check_led(c: _Circuit, ref: str, report: _Report) -> None:
    pins, comp = c.pins[ref], c.comp(ref)
    if len(pins) != 2:
        if len(pins) > 2 and all(
                re.fullmatch(r"[A-Z]?\d?[AKC]\d?", n.upper()) for n, _t, _x in pins.values()):
            report.leds += 1
            report.ask(ref, "several LEDs in one symbol are not followed: check each resistor")
        return
    report.leds += 1
    nets = [net for _n, _t, net in pins.values()]
    if nets[0] == nets[1]:
        report.ask(ref, f"both pins are on {nets[0]}")
        return
    ends = [_follow(c, net, ref) for net in nets]
    loop = _Loop(ref, frozenset(nets), ends, _forward_voltage(comp))
    if loop.unread:
        report.ask(ref, f"the value of {', '.join(loop.unread)} cannot be read")
    elif loop.ohms:
        _check_current(c, loop, report)
    elif lost := next((e for e in ends if e.kind == "unknown"), None):
        report.ask(ref, f"no resistor found: {lost.where}")
    elif _OWN_LIMIT.search(str(comp.get("value") or "")):
        report.ask(ref, f"its value {comp.get('value')!r} suggests a resistor inside the LED")
    elif ends[0].kind == ends[1].kind == "ground" or ends[0].where == ends[1].where:
        report.ask(ref, f"both ends lead to {ends[0].where}: nothing lights it")
    elif loop.reverse:      # with or without a resistor: a sum of forward voltages means nothing
        _ask_reverse(loop, report)
    elif not loop.alone:
        report.ask(ref, "it is in series with other diodes and no resistor: compare the sum of "
                   "the forward voltages with the supply")
    elif loop.resistors and loop.across is not None and loop.across <= loop.high:
        report.ask(ref, f"only {', '.join(loop.resistors)} is in series with it, "
                   f"and {loop.across:g} V is within its forward voltage range")
    else:
        link = f" but {', '.join(loop.resistors)}" if loop.resistors else ""
        report.find("led_no_resistor", "error", ref, nets,
                    f"LED {ref} has no series resistor{link} between {ends[0].where} and "
                    f"{ends[1].where}", "Put a resistor of (V - Vf) / I in series with it.")


@dataclass(frozen=True)
class _Loop:
    """One LED with what drives it at both ends."""
    ref: str
    nets: frozenset[str]
    ends: list[_End]
    forward: tuple[float, float]

    @property
    def resistors(self) -> list[str]:
        return sorted({r for e in self.ends for r in e.resistors})

    @property
    def unread(self) -> list[str]:
        return sorted({r for e in self.ends for r in e.unread})

    @property
    def reverse(self) -> list[str]:
        return sorted({r for e in self.ends for r in e.reverse})

    @property
    def ohms(self) -> float:
        return sum(e.ohms for e in self.ends)

    @property
    def alone(self) -> bool:
        """No other LED and no diode is in series with this one."""
        return not any(e.leds or e.diodes for e in self.ends)

    def _takes(self, side: int) -> float:
        """The voltage of all the LEDs and diodes in series: the least (0) or the most (1)."""
        return (1 + sum(e.leds for e in self.ends)) * self.forward[side] + sum(
            volts[side] for e in self.ends for volts in e.diodes)

    @property
    def low(self) -> float:
        return self._takes(0)

    @property
    def high(self) -> float:
        return self._takes(1)

    @property
    def across(self) -> float | None:
        """The voltage across the loop; None when an end or its voltage is not known."""
        volts = [e.volts for e in self.ends if e.kind != "ground"]
        if None in volts or any(e.kind == "unknown" for e in self.ends):
            return None
        rails = [e.volts for e in self.ends if e.kind == "rail"]
        return abs(rails[0] - rails[1]) if len(rails) == 2 else max(volts, default=0.0)


def _rated_current(comp: dict) -> tuple[float | None, str]:
    """``(amps, where it is from)`` of the LED's own record; ``(None, "")`` when it has none and
    ``(None, the field)`` when that cannot be read."""
    if (declared := (comp.get("ratings") or {}).get("current_a")) is not None:
        return float(declared), "ratings.current_a"
    for key, text in (comp.get("properties") or {}).items():
        if _RATED_FIELD.fullmatch(str(key).strip()) and str(text or "").strip() not in ("", "~"):
            read = parse(str(text).strip())
            # an "M" is a slip for "m": no LED takes megaamperes
            if read and read.unit == "a" and read.prefix in ("", "m", "u") and read.value > 0:
                return read.value, f"field {key}"
            return None, f"field {key} ({text!r})"
    return None, ""


def _too_little(loop: _Loop, volts: float, report: _Report) -> None:
    amps = max(volts - loop.low, 0.0) / loop.ohms
    report.find("led_current_low", "warning", loop.ref, loop.nets,
                f"LED {loop.ref} gets {amps * 1e3:.2g} mA at most through "
                f"{', '.join(loop.resistors)} from {volts:g} V: it stays dark",
                "Check the resistor's value and its unit letter.")


def _ask_reverse(loop: _Loop, report: _Report) -> None:
    report.ask(loop.ref, f"{', '.join(loop.reverse)} in reverse in series with it blocks it, or "
               "breaks down at a voltage that is not read: check which is meant")


def _check_current(c: _Circuit, loop: _Loop, report: _Report) -> None:
    ref, across = loop.ref, loop.across
    if across is None:
        if loop.ohms * c.led_min_a > _ANY_SUPPLY_V:
            _too_little(loop, _ANY_SUPPLY_V, report)
        else:       # whatever the board's own rails would give: a connector may bring more
            report.ask(ref, f"it has {', '.join(loop.resistors)} in series, but "
                       "the voltage that drives it is not known, so neither is its current")
        return
    most, least = ((across - v) / loop.ohms for v in (loop.low, loop.high))
    if most <= 0:
        report.ask(ref, f"{across:g} V is less than its forward voltage, {loop.low:g} V or more: "
                   "check that it can light")
    elif most < c.led_min_a:
        _too_little(loop, across, report)
    elif loop.reverse:
        _ask_reverse(loop, report)
    else:
        _check_too_much(c, loop, (max(least, 0.0), most), report)


def _check_too_much(c: _Circuit, loop: _Loop, amps: tuple[float, float], report: _Report) -> None:
    """``amps``, the least and the most the LED can get, against the most it may."""
    ref, (least, most) = loop.ref, amps
    rated, source = _rated_current(c.comp(ref))
    if source and rated is None:
        report.ask(ref, f"its rated current, {source}, cannot be read: write it as 20mA")
        return
    limit = c.led_max_a if rated is None else rated
    if most <= limit or (rated is None and _POWER_LED.search(_text(c.comp(ref)))):
        return
    said = (f"{least * 1e3:.3g} to {most * 1e3:.3g} mA through "
            f"{', '.join(loop.resistors)} from {loop.across:g} V")
    than = (f"the {limit * 1e3:g} mA taken for an indicator LED" if rated is None
            else f"its rated {limit * 1e3:g} mA ({source})")
    if least > limit:
        report.find("led_current_high", "warning", ref, loop.nets,
                    f"LED {ref} gets {said}, more than {than}",
                    "Check the resistor's value and its unit letter.")
    else:
        report.ask(ref, f"its forward voltage decides whether it gets more than {than}: {said}")


# --- diodes -------------------------------------------------------------------------

def _is_diode(comp: dict) -> bool:
    if _passive_kind(comp) or _is_led(comp):
        return False
    return (_library(comp).startswith(("Diode", "D_")) or bool(re.match(r"D(_|$|IODE)", _symbol(
        comp)))) and _library(comp) != "Diode_Bridge"


def _loads_across(c: _Circuit, ref: str) -> list[str]:
    """The coils and motors that have both nets of the two-pin part ``ref``."""
    nets = {net for _n, _t, net in c.pins[ref].values()}
    out = []
    for other in sorted({r for r, _p in c.on(next(iter(nets)), but={ref})}):
        comp = c.comp(other)
        coil = {net for pad, (n, _t, net) in c.pins[other].items()
                if not (_CONTACT.fullmatch(n or pad) and len(c.pins[other]) > 2)}
        if nets <= coil and _is_load(comp, other):
            out.append(other)
    return out


def _is_load(comp: dict, ref: str) -> bool:
    if _is_connector(comp) or _is_diode(comp) or _is_led(comp) or _is_resistor(comp):
        return False
    if _library(comp).startswith(("Relay", "Motor")):
        return True
    said = f"{comp.get('value') or ''} {_symbol(comp)} {comp.get('description') or ''}"
    return _prefix(ref) in ("K", "M", "L", "RL", "RLY") and bool(_COIL.search(said))


def _supply_side(c: _Circuit, nets: tuple[str, str]) -> str | None:
    """Which of the two nets of a switched load is the positive one."""
    if any(_BELOW_GROUND.search(n) for n in nets):
        return None
    kinds = [c.graph.net_kind(n) for n in nets]
    for this, that in ((0, 1), (1, 0)):
        if kinds[this] == "power" and kinds[that] != "power":
            return nets[this]
        if kinds[this] == "ground" and kinds[that] != "ground":
            return nets[that]
    low = [n for n in nets if _switched_to(c, n) == "ground"]
    high = [n for n in nets if _switched_to(c, n) == "power"]
    if len(low) + len(high) != 1:
        return None                     # a bridge drives it both ways, or nothing says
    return high[0] if high else next(n for n in nets if n != low[0])


def _switched_to(c: _Circuit, net: str) -> str | None:
    """``ground`` or ``power``: where a transistor's channel takes ``net``."""
    for ref, pad in c.on(net, but=set()):
        names = {n.upper(): x for n, _t, x in c.pins[ref].values()}
        if c.pins[ref][pad][0].upper() in ("D", "C") and ({"G", "S"} <= set(names)
                                                          or {"B", "E"} <= set(names)):
            return c.graph.net_kind(names.get("S", names.get("E", "")))
    return None


def _check_diode(c: _Circuit, ref: str, report: _Report) -> None:
    pins, comp = c.pins[ref], c.comp(ref)
    if len(pins) != 2 or _TWO_WAY.search(f"{_symbol(comp)} {comp.get('description') or ''}"):
        return
    nets = tuple(net for _n, _t, net in pins.values())
    if nets[0] == nets[1]:
        return
    loads = _loads_across(c, ref)
    ends = c.anode_cathode(ref)
    if loads:
        report.load_diodes += 1
        _check_flyback(c, ref, loads[0], ends, nets, report)
        return
    kinds = [c.graph.net_kind(net) for net in nets]
    if sorted(map(str, kinds)) != ["ground", "power"] or any(map(_BELOW_GROUND.search, nets)):
        return
    report.load_diodes += 1
    rail, ground = nets if kinds[0] == "power" else nets[::-1]
    if ends is None:
        report.ask(ref, f"it is from {rail} to {ground}, and its pins are not named A and K: check "
                   f"that the cathode is on {rail}")
    elif ends[0] == rail:
        report.find("diode_shorts_rail", "error", ref, set(nets),
                    f"{ref} conducts from {ends[0]} to {ends[1]}: its anode is on the rail and "
                    "its cathode on ground", "Turn the diode round.")


def _check_flyback(c: _Circuit, ref: str, load: str, ends: tuple[str, str] | None,
                   nets: tuple[str, str], report: _Report) -> None:
    if ends is None:
        report.ask(ref, f"it is across {load}, and its pins are not named A and K: check that the "
                   "cathode is on the supply side")
        return
    supply = _supply_side(c, nets)
    if supply is None:
        report.ask(ref, f"it is across {load}, and which side of that is the supply is not known: "
                   f"its cathode is on {ends[1]}")
    elif ends[0] == supply:
        report.find("flyback_diode_reversed", "error", ref, set(nets),
                    f"{ref} across {load} is the wrong way round: its anode is on {supply}, the "
                    f"supply side, so it shorts {supply} to {ends[1]} when {load} is switched on",
                    f"Put the cathode of {ref} on {supply} and its anode on {ends[1]}.")


def check_part_wiring(graph: NetGraph, *, led_min_a: float = LED_MIN_A,
                      led_max_a: float = LED_MAX_A) -> dict:
    """The LEDs and load diodes of an annotated ``graph``. ``leds`` and ``load_diodes`` count
    what was looked at: with neither, the check says nothing of the board.

    ``led_min_a`` is the current below which an LED is dark. ``led_max_a`` is the most one may
    get; a rated current on the LED's own part record is used instead of it."""
    if not 0 < led_min_a < led_max_a < float("inf"):
        msg = f"LED current limits must be 0 < min < max, got {led_min_a!r} A and {led_max_a!r} A"
        raise ValueError(msg)
    c, report = _Circuit(graph, led_min_a, led_max_a), _Report()
    for ref in sorted(c.pins):
        comp = c.fitted.get(ref)
        if comp is None:
            continue
        if _is_led(comp):
            _check_led(c, ref, report)
        elif _is_diode(comp):
            _check_diode(c, ref, report)
    return {"violation_count": len(report.violations), "violations": report.violations,
            "not_assessed": report.open, "leds": report.leds,
            "load_diodes": report.load_diodes, "checked": report.leds + report.load_diodes}


__all__ = ["check_part_wiring"]
