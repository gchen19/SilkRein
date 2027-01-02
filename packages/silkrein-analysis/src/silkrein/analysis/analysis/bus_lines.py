"""Do the pins that share a bus line name the same line of the bus (#868)?

SDA on the SCL net, D+ on D- and TXD on TXD are wired, driven and named like any other net, so
ERC and the boot checks pass them. Here each pin's function is compared with the functions of
the other pins on its line. The nets' own names never accuse anybody.

What a pin can say:

* **its name**, when the name is one line of a bus and the part has the other line too: ``SDA``
  beside ``SCL``, ``UD+`` beside ``UD-``, ``CANH`` beside ``CANL``. Two parts whose names
  disagree on one line are a finding.
* **what an MCU pin can carry** (``functions``, or a name such as ``PA11/USB_DM``). ``PA9`` of
  an STM32F0 can be SCL and not SDA. That alone proves little, as firmware can drive any pin;
  it is a finding when BOTH lines of the bus meet pins that can only be the other line.
* ``SDI`` / ``SCK`` belong to SPI as often as to I2C. They are read as SDA / SCL when both
  lines are pulled up, or meet a pin that is one by name.

A UART is crossed on purpose, so there only two outputs on one line are a finding: a pin named
``TXD`` that drives. The library's pin type decides that, because the ``TXD`` of a CAN
transceiver or of a modem is an input. Such a part is not crossed: its ``RXD`` drives the line
that the MCU, and as a rule the net, call RX too, so there the net's name settles it. At a part
with CAN's bus pins the MCU's pin has to be the RX of its CAN controller. RS-485's ``A`` and
``B`` are compared between two parts of one type only: makers do not agree which of the two is
the positive one.

``not_assessed`` lists the pins whose line has another chip on it that does not say its role. A
net name that agrees with the pin settles it; one that says the other line is told there. A line
that only leaves the board (a connector's numbered pin) has nothing to compare: ``bus_pins``
less ``compared`` shows how many.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

from silkrein.analysis.analysis.checks import _strip_pad_suffix
from silkrein.analysis.analysis.connector_protection import (
    _is_connector,
    _is_dnp,
    _is_test_point,
    _passive_kind,
    _protection,
)
from silkrein.analysis.analysis.graph import NetGraph
from silkrein.analysis.analysis.i2c_pullups import _far_net, _series_nets
from silkrein.core.authoring.sch.transceiver_pins import (
    CAN_SIDE,
    RS485_CONTROL,
    has_control,
    read_transceiver,
)
from silkrein.core.diff_pair_names import USB_DATA, find_diff_pairs

#: bus -> its two lines, as a message names them
LINES = {"i2c": ("SDA", "SCL"), "usb": ("D+", "D-"), "can": ("CANH", "CANL"),
         "rs485": ("A", "B")}

_I2C = re.compile(r"(?P<head>(?:I2C\d*_?)?)(?P<role>SDA|SCL)(?P<tail>\d*)", re.IGNORECASE)
_I2C_FUNCTION = re.compile(r"(?:FMP|LP)?I2C\d*_(SDA|SCL)", re.IGNORECASE)
_SPI_NAMES = {"SDI": "SDA", "SCK": "SCL"}
_USB = re.compile(rf"(?:{USB_DATA}_?[+P])", re.IGNORECASE)
_NOT_USB2 = re.compile(r"[RT]X|SS", re.IGNORECASE)
_CAN = re.compile(r"CAN\d*_?H", re.IGNORECASE)
#: One segment of a pin name that is a general-purpose pad: the rest of the name is a choice.
_PAD = re.compile(r"P[A-K]\d+|P\d+[._]\d+|(?:GP|GPIO|IO)[A-Z]*_?\d+|MIO.*", re.IGNORECASE)
_UART = re.compile(r"(?P<head>(?:U|(?:LP)?US?ART)?\d*_?)(?P<role>TX|RX)D?(?P<tail>\d*)",
                   re.IGNORECASE)
_UART_FUNCTION = re.compile(r"(?:LP)?US?ART\d*_(TX|RX)", re.IGNORECASE)
_CAN_FUNCTION = re.compile(r"(?:(?:FD)?CAN|TWAI)\d*_?(TX|RX)D?", re.IGNORECASE)
#: One word of a net's name that says whose turn it is: ``RX``, ``RXD1``, ``CANRX``.
_UART_WORD = re.compile(r"(?:(?:FD)?CAN|TWAI|LIN|IR|IRDA|U|(?:LP)?US?ART)?\d*(TX|RX)D?\d*")
#: An Ethernet PHY's ``TXD0`` is a data line of its MII, not a UART.
_MII = re.compile(r"MDIO|MDC|TX_?EN|REF_?CLK|CRS", re.IGNORECASE)
_DRIVEN = {"output", "tri_state"}
#: A part with no more pins than this is a switch, a jumper, a clamp or a transistor.
_FEW_PINS = 3


@dataclass(frozen=True)
class _Pin:
    ref: str
    pad: str
    name: str
    type: str
    net: str

    def __str__(self) -> str:
        return f"{self.ref}.{self.pad} ({self.name or 'unnamed'})"


@dataclass
class _Bus:
    """One bus of one part, by the names of its pins."""
    kind: str
    ref: str
    pins: dict[str, list[_Pin]]     # line -> its pins; a USB-C socket has two of each
    unsure: bool = False            # SDI / SCK: an I2C bus only if something else says so


@dataclass
class _Report:
    violations: list[dict] = field(default_factory=list)
    open: list[dict] = field(default_factory=list)
    seen: set[tuple[str, str]] = field(default_factory=set)
    compared: set[tuple[str, str]] = field(default_factory=set)

    def ask(self, bus: str, pin: _Pin, reason: str) -> None:
        self.open.append({"bus": bus, "ref": pin.ref, "pin": pin.pad, "name": pin.name,
                          "net": pin.net, "reason": reason})


def _other(bus: str, line: str) -> str:
    first, second = LINES[bus]
    return second if line == first else first


def _segments(name: str) -> list[str]:
    return [s.strip() for s in name.replace("~{", "").replace("}", "").split("/") if s.strip()]


class _Board:
    def __init__(self, graph: NetGraph, functions: Mapping[tuple[str, str], Iterable[str]]):
        self.graph, self.functions = graph, functions
        self.pins: dict[str, list[_Pin]] = {}
        self.on: dict[str, list[_Pin]] = {}
        for net, nodes in graph.nets.items():
            for n in nodes:
                ref, pad = n["ref"], str(n["pin"])
                if _is_dnp(graph.components.get(ref, {})):
                    continue
                pin = _Pin(ref, pad, _strip_pad_suffix(n.get("pinfunction") or "", pad),
                           (n.get("pintype") or "").partition("+")[0], net)
                self.pins.setdefault(ref, []).append(pin)
                self.on.setdefault(net, []).append(pin)
        self._lines: dict[str, frozenset[str]] = {}
        self.net_line = {n: (bus, line) for bus, pairs in _net_pairs(graph.nets).items()
                         for pair in pairs for n, line in zip(pair, LINES[bus], strict=True)}

    def rail(self, net: str) -> bool:
        return self.graph.net_kind(net) in ("power", "ground")

    def line(self, net: str) -> frozenset[str]:
        """``net`` with every net a small series resistor joins to it."""
        if net not in self._lines:
            nets = frozenset(_series_nets(self.graph, net))
            self._lines.update(dict.fromkeys(nets, nets))
        return self._lines[net]

    def unjoin(self, nets: Iterable[str]) -> None:
        """Take each of ``nets`` for a line of its own: the resistor between them is a
        termination."""
        for net in {n for start in nets for n in self.line(start)}:
            self._lines[net] = frozenset((net,))

    def peers(self, pin: _Pin) -> list[_Pin]:
        """The other parts' pins on the line of ``pin`` that could say what it is: no passive,
        no clamp, no test point."""
        return [p for net in sorted(self.line(pin.net)) for p in self.on.get(net, ())
                if p.ref != pin.ref and not self.silent(p.ref)]

    def silent(self, ref: str) -> bool:
        comp = self.graph.components.get(ref, {})
        return bool(_passive_kind(comp) or _is_test_point(comp)
                    or _protection(comp, len(self.pins.get(ref, ()))))

    def should_say(self, pin: _Pin) -> list[_Pin]:
        """The chips' pins among :meth:`peers`: a connector, a switch or a diode names no bus."""
        return [p for p in self.peers(pin) if len(self.pins[p.ref]) > _FEW_PINS
                and not _is_connector(self.graph.components.get(p.ref, {}))]

    def pulled_up(self, net: str) -> bool:
        return any(_passive_kind(self.graph.components.get(p.ref, {})) == "R"
                   and self.graph.net_kind(_far_net(self.graph, p.ref, n) or "") == "power"
                   for n in self.line(net) for p in self.on.get(n, ()))

    def can_carry(self, pin: _Pin, pattern: re.Pattern[str]) -> set[str]:
        """The roles of ``pattern`` a multi-function pin offers."""
        parts = _segments(pin.name)
        offered = [*self.functions.get((pin.ref, pin.pad), ()), *(parts if len(parts) > 1 else ())]
        return {m.group(1).upper() for f in offered if (m := pattern.fullmatch(f))}

    def lines_offered(self, pin: _Pin, bus: str) -> set[str]:
        if bus == "i2c":
            return self.can_carry(pin, _I2C_FUNCTION) | {
                m["role"].upper() for s in _segments(pin.name)
                if "/" in pin.name and (m := _I2C.fullmatch(s))}
        if bus == "usb":
            names = [*self.functions.get((pin.ref, pin.pad), ()),
                     *(_segments(pin.name) if "/" in pin.name else ())]
            return {line for n in names if (line := _usb_line(n))}
        return set()

    def has(self, ref: str, pattern: re.Pattern[str]) -> bool:
        return any(pattern.fullmatch(s) for p in self.pins[ref] for s in _segments(p.name))

    def transceiver(self, ref: str) -> bool | None:
        """A CAN, LIN, RS-485 or infrared part: its ``TXD`` listens and its ``RXD`` sends. One
        whose pin types do not settle that counts too: its bus pins are the best there is. None
        where those are only an ``A`` and a ``B``, which an encoder's inputs are called as well."""
        pins = [(p.name, p.type) for p in self.pins[ref]]
        found = read_transceiver(pins)
        if found and not found.settled and found.bus == "RS-485" and not has_control(pins):
            return None
        return found is not None

    def net_says(self, net: str, bus: str) -> str | None:
        """The line of ``bus`` the net's own name names. KiCad's automatic name repeats a pin."""
        said = set()
        for n in self.line(net):
            leaf = n.rsplit("/", 1)[-1]
            if leaf.startswith(("Net-(", "unconnected-(")):
                continue
            if bus == "i2c":
                said |= {m["role"].upper() for t in re.split(r"[^A-Za-z0-9]+", leaf)
                         if (m := _I2C.fullmatch(t))}
            elif self.net_line.get(n, ("", ""))[0] == bus:
                said.add(self.net_line[n][1])
        return said.pop() if len(said) == 1 else None


def uart_word(net: str) -> str | None:
    """``TX`` or ``RX`` when the net's own name says one of the two."""
    leaf = net.rsplit("/", 1)[-1]
    if leaf.startswith(("Net-(", "unconnected-(")):
        return None
    said = {m.group(1) for t in re.split(r"[^A-Z0-9]+", leaf.upper())
            if (m := _UART_WORD.fullmatch(t))}
    return said.pop() if len(said) == 1 else None


def _usb_line(name: str) -> str | None:
    """``D+`` / ``D-`` of an MCU function such as ``USB_OTG_FS_DP``."""
    m = re.fullmatch(r"USB(?:_OTG)?(?:_[FH]S)?_?(DP|DM|D\+|D-)", name, re.IGNORECASE)
    return None if m is None else "D+" if m.group(1).upper() in ("DP", "D+") else "D-"


def _net_pairs(names: Iterable[str]) -> dict[str, list[tuple[str, str]]]:
    """The USB and CAN pairs among ``names``."""
    out: dict[str, list[tuple[str, str]]] = {"usb": [], "can": []}
    for pos, neg in find_diff_pairs(names):
        leaf = pos.rsplit("/", 1)[-1]
        if _CAN.search(leaf):
            out["can"].append((pos, neg))
        elif _USB.search(leaf) and not _NOT_USB2.search(leaf):
            out["usb"].append((pos, neg))
    return out


# --- what each part says ------------------------------------------------------------

def _i2c_buses(ref: str, named: dict[str, list[_Pin]]) -> list[_Bus]:
    found: dict[tuple, dict[str, list[_Pin]]] = {}
    for name, pins in named.items():
        if m := _I2C.fullmatch(name):
            at = found.setdefault((m["head"].upper(), m["tail"]), {})
            at.setdefault(m["role"].upper(), []).extend(pins)
    buses = [_Bus("i2c", ref, p) for p in found.values() if len(p) == 2]
    if not buses and set(_SPI_NAMES) <= set(named):
        buses = [_Bus("i2c", ref, {line: named[n] for n, line in _SPI_NAMES.items()},
                      unsure=True)]
    return buses


def _buses(board: _Board) -> list[_Bus]:
    out: list[_Bus] = []
    for ref, pins in board.pins.items():
        if board.silent(ref):
            continue
        named: dict[str, list[_Pin]] = {}
        for p in pins:
            parts = _segments(p.name)
            if parts and not board.rail(p.net) and not (
                    len(parts) > 1 and any(map(_PAD.fullmatch, parts))) and len(parts) < 3:
                named.setdefault(parts[0] if len(parts) > 1 else p.name.strip(), []).append(p)
        out += _i2c_buses(ref, named)
        for bus, pairs in _net_pairs(named).items():
            out += [_Bus(bus, ref, dict(zip(LINES[bus], (named[a], named[b]), strict=True)))
                    for a, b in pairs]
        if {"A", "B"} <= set(named) and any(RS485_CONTROL.fullmatch(p.name) for p in pins):
            out.append(_Bus("rs485", ref, {"A": named["A"], "B": named["B"]}))
    return [b for b in out if not b.unsure or _is_i2c(board, b, out)]


def _is_i2c(board: _Board, bus: _Bus, others: list[_Bus]) -> bool:
    """An ``SDI`` / ``SCK`` pair whose two lines are pulled up, or reach a pin named SDA or SCL."""
    nets = [p.net for pins in bus.pins.values() for p in pins]
    named = {p.net for b in others if b.kind == "i2c" and not b.unsure
             for pins in b.pins.values() for p in pins}
    return all(map(board.pulled_up, nets)) or any(board.line(n) & named for n in nets)


# --- one name against another -------------------------------------------------------

def _joined(bus: _Bus, board: _Board) -> bool:
    """Both lines of the bus are on one line: a charger port, or a short that is not ours."""
    first, second = (frozenset().union(*(board.line(p.net) for p in pins))
                     for pins in bus.pins.values())
    return bool(first & second)


def _by_line(board: _Board, buses: list[_Bus]
             ) -> dict[tuple[str, frozenset[str]], list[tuple[str, _Pin]]]:
    out: dict[tuple[str, frozenset[str]], list[tuple[str, _Pin]]] = {}
    for b in buses:
        for line, pins in b.pins.items():
            for p in pins:
                out.setdefault((b.kind, board.line(p.net)), []).append((line, p))
    return out


def _compare_names(board: _Board, buses: list[_Bus], report: _Report) -> None:
    wrong: dict[tuple[str, frozenset[str]], list[list[tuple[str, _Pin]]]] = {}
    for (kind, _nets), said in _by_line(board, buses).items():
        refs = {p.ref for _line, p in said}
        if len(refs) < 2:
            continue
        lines = {line for line, _p in said}
        if len(lines) > 1 and kind == "rs485" and len(
                {board.graph.components.get(r, {}).get("lib_id") or r for r in refs}) > 1:
            for _line, p in said:
                report.ask(kind, p, "A and B of two different parts share this line, and makers "
                           "do not agree which is the positive one: compare the datasheets")
            continue
        report.compared |= {(p.ref, p.pad) for _line, p in said}
        if len(lines) > 1:
            wrong.setdefault((kind, frozenset(refs)), []).append(said)
    for (kind, refs), rows in wrong.items():
        report.violations.append(_named_finding(kind, refs, rows))


def _named_finding(kind: str, refs: frozenset[str], rows: list[list[tuple[str, _Pin]]]) -> dict:
    first, second = LINES[kind]
    odd: set[str] = set()
    if len(refs) > 2:
        # The part that disagrees with the rest: alone with its answer on its line.
        for said in rows:
            by = {line: {p.ref for at, p in said if at == line} for line in (first, second)}
            if 1 in map(len, by.values()):
                odd |= min(by.values(), key=len)
    where = f"at {odd.pop()}" if len(odd) == 1 else f"between {' and '.join(sorted(refs))}"
    joined = "; ".join(
        f"net {said[0][1].net} joins " + ", ".join(f"{p} = {line}" for line, p in said)
        for said in rows)
    return {"kind": f"{kind}_lines_exchanged", "severity": "error", "bus": kind,
            "refs": sorted(refs), "nets": sorted({p.net for said in rows for _l, p in said}),
            "basis": "pin_names",
            "reason": f"{first} and {second} are exchanged {where}: {joined}",
            "suggested_fix": f"Join {first} to {first} and {second} to {second}."}


# --- a name against what an MCU pin can carry ---------------------------------------

def _compare_functions(board: _Board, buses: list[_Bus], report: _Report) -> None:
    for bus in buses:
        if bus.kind not in ("i2c", "usb"):
            continue
        offers: dict[str, dict[str, list[tuple[_Pin, set[str]]]]] = {}
        for line, pins in bus.pins.items():
            for pin in pins:
                for q in board.peers(pin):
                    if roles := board.lines_offered(q, bus.kind):
                        offers.setdefault(q.ref, {}).setdefault(line, []).append((q, roles))
                        if line in roles:
                            report.compared.add((pin.ref, pin.pad))
        for ref, by in offers.items():
            crossed = {line: q for line, rows in by.items() for q, roles in rows
                       if roles == {_other(bus.kind, line)}}
            if len(crossed) == 2:
                report.compared |= {(p.ref, p.pad) for pins in bus.pins.values() for p in pins}
                report.violations.append(_function_finding(bus, ref, crossed))


def _function_finding(bus: _Bus, ref: str, crossed: dict[str, _Pin]) -> dict:
    first, second = LINES[bus.kind]
    said = "; ".join(
        f"net {bus.pins[line][0].net} joins {bus.pins[line][0]} = {line} to {q}, which can carry "
        f"{_other(bus.kind, line)} and not {line}" for line, q in sorted(crossed.items()))
    return {"kind": f"{bus.kind}_lines_exchanged", "severity": "warning", "bus": bus.kind,
            "refs": sorted((bus.ref, ref)),
            "nets": sorted({p.net for pins in bus.pins.values() for p in pins}),
            "basis": "pin_functions",
            "reason": f"{first} and {second} are exchanged between {bus.ref} and {ref}: {said}",
            "suggested_fix": f"Exchange the two nets at {bus.ref} or at {ref}. Only a bus that "
                             "firmware drives by hand can stay as it is."}


def _ask_the_rest(board: _Board, buses: list[_Bus], report: _Report) -> None:
    """The pins nothing was compared with, where something on the board should say more."""
    told = {(row["ref"], row["pin"]) for row in report.open}
    accused = {(ref, net) for v in report.violations for ref in v["refs"] for net in v["nets"]}
    for bus in buses:
        for line, pins in bus.pins.items():
            for pin in pins:
                key = (pin.ref, pin.pad)
                if key in report.compared or key in told or (pin.ref, pin.net) in accused:
                    continue
                named = board.net_says(pin.net, bus.kind)
                peers = board.should_say(pin)
                if named == _other(bus.kind, line):
                    report.ask(bus.kind, pin, f"no other pin says which line this is, and the "
                               f"net's name says {named}: check it against the other end")
                elif named is None and peers:
                    report.ask(bus.kind, pin, f"{peers[0]} does not say whether it is {line}: "
                               "a net name that does would settle it")


# --- UART ---------------------------------------------------------------------------

def _uart_pins(board: _Board) -> dict[str, dict[str, list[_Pin]]]:
    """``{ref: {"TX": pins, "RX": pins}}`` of the parts that have both by name."""
    out: dict[str, dict[str, list[_Pin]]] = {}
    for ref, pins in board.pins.items():
        if board.silent(ref) or any(_MII.match(s) for p in pins for s in _segments(p.name)):
            continue
        found: dict[tuple, dict[str, list[_Pin]]] = {}
        for p in pins:
            if (m := _UART.fullmatch(p.name)) and not board.rail(p.net):
                found.setdefault((m["head"].upper(), m["tail"]), {}).setdefault(
                    m["role"].upper(), []).append(p)
        for by in found.values():
            if len(by) == 2:
                for role, of in by.items():
                    out.setdefault(ref, {}).setdefault(role, []).extend(of)
    return out


def _sends(board: _Board, role: str, pin: _Pin) -> bool | None:
    """Does the pin drive its line? None when its type does not say."""
    if pin.type in _DRIVEN:
        return True
    if pin.type == "input":
        return False
    far = board.transceiver(pin.ref)
    if pin.type == "open_collector" and far and role == "RX":
        return True     # a LIN part pulls its RXD down
    if pin.type != "bidirectional" or far is None:
        return None
    return role == ("RX" if far else "TX")


def _check_uart(board: _Board, report: _Report) -> None:
    named = _uart_pins(board)
    sends = {(p.ref, p.pad): _sends(board, role, p) for by in named.values()
             for role, pins in by.items() for p in pins}
    report.seen |= set(sends)
    clash: dict[frozenset[str], list[tuple[_Pin, _Pin]]] = {}
    both_listen: set[frozenset[str]] = set()
    for by in named.values():
        for role, p in ((role, p) for role, pins in by.items() for p in pins):
            mine = sends[p.ref, p.pad]
            if mine is None:
                continue
            known = [q for q in board.peers(p) if sends.get((q.ref, q.pad)) is not None]
            for q in known:
                if sends[q.ref, q.pad] != mine:
                    report.compared.add((p.ref, p.pad))
                elif mine and (p.ref, p.pad) < (q.ref, q.pad):
                    clash.setdefault(frozenset((p.ref, q.ref)), []).append((p, q))
                elif not mine:
                    both_listen.add(frozenset((p.ref, q.ref)))
            if not known:
                _ask_far_end(board, p, report, sends=mine, role=role)
    for refs, rows in clash.items():
        for p, q in rows:
            report.compared |= {(p.ref, p.pad), (q.ref, q.pad)}
            # A pin that can do both is an output by its name alone: the pair has to agree.
            if refs in both_listen or {p.type, q.type} <= _DRIVEN:
                report.violations.append(_uart_finding(p, q))
            else:
                report.ask("uart", p, f"{q} is a TX by its name too, and one of the two can also "
                           "be an input: check that they do not drive against each other")


def _ask_far_end(board: _Board, pin: _Pin, report: _Report, *, sends: bool, role: str) -> None:
    """A UART pin whose far end is a chip pin with no UART name: an MCU's, that may say what it
    can carry. Only the sending side is asked about, so one line gives one row."""
    want, can = "RX" if sends else "TX", board.has(pin.ref, CAN_SIDE)
    for q in board.should_say(pin):
        table = board.functions.get((q.ref, q.pad), ())
        # a pin with CAN's TX and a UART's RX is the wrong one for a CAN transceiver's RXD
        bus, roles = "CAN", board.can_carry(q, _CAN_FUNCTION) if can else set()
        # what was settled from the far pin alone is a UART's; a list with more is the pin's own
        if not roles and not (can and any(not _UART_FUNCTION.fullmatch(f) for f in table)):
            bus, roles = "a UART", board.can_carry(q, _UART_FUNCTION)
        if want in roles or (sends and q.type == "input"):
            report.compared.add((pin.ref, pin.pad))
        elif sends:
            # An RXD that sends is named from the MCU's side, as the net is.
            said = {w for n in board.line(pin.net) if role == want and (w := uart_word(n))}
            if roles:
                why = f"can carry {bus}'s TX and not its RX"
            elif table:
                why = f"has no RX of {bus} among its functions"
            elif said == {want}:
                return
            else:
                why = "does not say whether it is an RX" + (
                    ", and the net's name says TX" if said == {"TX"} else "")
            report.ask("uart", pin, f"this pin sends, and {q} {why}: check the far end")
        return


def _uart_finding(p: _Pin, q: _Pin) -> dict:
    return {"kind": "uart_tx_on_tx", "severity": "error", "bus": "uart",
            "refs": sorted((p.ref, q.ref)), "nets": sorted({p.net, q.net}), "basis": "pin_names",
            "reason": f"net {p.net} joins two outputs, {p} and {q}: TX is wired to TX",
            "suggested_fix": "Cross the two lines: the TX of each part goes to the RX of the "
                             "other."}


# --- the check ----------------------------------------------------------------------

def check_bus_lines(graph: NetGraph,
                    functions: Mapping[tuple[str, str], Iterable[str]] | None = None) -> dict:
    """Compare the bus pins on each line of an annotated ``graph``.

    ``functions`` is ``{(ref, pad): the functions the pin can carry}``, for the MCUs somebody
    has a table of; a netlist does not carry them. ``bus_pins`` counts the pins recognised and
    ``compared`` those that met a pin whose role is known: 0 is no pass."""
    board, report = _Board(graph, functions or {}), _Report()
    buses, found = [], _buses(board)
    for bus in found:
        first, second = ({p.net for p in pins} for pins in bus.pins.values())
        if _joined(bus, board) and not first & second:
            board.unjoin(first | second)
    for bus in found:
        report.seen |= {(p.ref, p.pad) for pins in bus.pins.values() for p in pins}
        if _joined(bus, board):
            pin = next(iter(bus.pins.values()))[0]
            report.ask(bus.kind, pin, f"both lines of this bus are joined at {bus.ref}")
        else:
            buses.append(bus)
    _compare_names(board, buses, report)
    _compare_functions(board, buses, report)
    _ask_the_rest(board, buses, report)
    _check_uart(board, report)
    return {"violation_count": len(report.violations), "violations": report.violations,
            "not_assessed": report.open, "bus_pins": len(report.seen),
            "compared": len(report.compared)}


__all__ = ["LINES", "check_bus_lines", "uart_word"]
