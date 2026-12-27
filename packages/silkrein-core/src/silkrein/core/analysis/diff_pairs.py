"""Which nets (or pins) are the two legs of a differential pair, by their names (#852).

The one recogniser of the product: the length and impedance checks, the net graph, the
net classes, the DRC rules and the symbol generator all ask it. It works on ONE name at a
time (:func:`read_leg`): the polarity mark is taken out and everything else stays in the
leg's ``base``, so two nets are a pair only when they differ in the mark and in nothing
else. ``LVDS_TX_P`` and ``LVDS_RX_N`` are no pair, and ``USB_DP`` is not the partner of
``USB_DM_CONN``.

A mark alone says little (``BAT+``, ``EN_N``, ``GATE_H``, ``VIP`` / ``VIN``), so the word
in front of it decides:

==============  ===================  ================================================
mark            spelling             the word in front
==============  ===================  ================================================
``_P _N``       ``CLK_P LANE0_N``    any, but a supply's or a control line's (``EN_N``)
``+ -``         ``USB_D+ TX0- D+1``  one that carries a pair: TX, RX, CLK, D, USB ...
``_POS _NEG``   ``CLK_POS``          the same
``P N``         ``TXP CLKN USB_DP``  the same
``P M``         ``USB_DP D0_M``      the same
``H L``         ``CANH CAN1_L``      a CAN name
``A B``         ``RS485_A``          an RS-485 / RS-422 name
==============  ===================  ================================================

A digit or a further word may follow the mark (``RX_P1``, ``USB_DP_CONN``). A name whose
mark is there but whose word does not settle it (``IN+``, ``EXC-``) is never paired:
:func:`half_pairs` lists it, so that a reader can name the pair.

KiCad's own rule, which its DRC follows, is another question:
:func:`silkrein.core.authoring.diff_pair_coupling.kicad_pairs`.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

#: Words that name a supply: its + and - are two poles, not two legs.
_SUPPLY = re.compile(
    r"A?V|[AD]?V(?:CC|DD|EE|SS|BUS|BAT\w*|SYS|S|M|DC|PP)|BATT?|BATTERY|CELL|PACK"
    r"|PWR|POWER|SUPPLY|SUP|DC|DCIN|HV|LV|SOLAR|PV|PANEL|\d+V\d*|V\d+V?")
#: Loads, whose ``+`` and ``-`` are poles too; ``MOTOR_P`` / ``MOTOR_N`` of a bridge run together.
_LOAD = re.compile(r"MOTOR|MOT|M|COIL|LED|LAMP|HEATER|FAN")
#: Words that name a control line: its ``_N`` says "active low", its ``_P`` another part.
_CONTROL = re.compile(
    r"N?(?:EN|ENA|ENABLE|RST|RESET|CE|OE|WE|INT|IRQ|GATE|G|SEL|SHDN|STBY|FAULT|FLT|ALERT|PG"
    r"|PGOOD|WP|HOLD|WAKE|BTN|BUSY|RDY|READY)")
#: Words that carry a pair.
_PAIR_WORD = re.compile(
    r"\w*(?:TX|RX|CLK|DQS|LVDS|USB|DATA|LANE)|[B-Z]?CK|(?:USB\d?|HS|FS|OTG|[A-Z]|TX|RX)?D"
    r"(?<!LED)(?<!GND)(?<!VDD)|DAT|DA|DQ|AUX|CML|LVPECL|MDI|TRD|HDMI\d?|PCIE|SATA|MIPI|DPHY\d?")
#: Of those, the ones whose lone negative leg is no active-low strobe (``RD_N``, ``CLK_N``).
_NEGATIVE_LEG_WORD = re.compile(r"\w*(?:TX|RX|USB|LVDS)|(?:USB\d?)?D")
#: Ports of an amplifier or a converter, whose ``INP`` / ``INN`` may or may not be a pair.
_PORT = re.compile(r"[AV]?IN|[AV]?OUT")
_CAN_WORD = re.compile(r"\w*CAN(?:FD)?|\w*CANBUS")
_RS485_WORD = re.compile(r"\w*(?:RS)?4(?:22|85)")

_END = r"\d*(?![A-Za-z0-9])"


class Leg(NamedTuple):
    """A name read as one leg. ``base`` is the name without its mark (the mark's place
    kept); ``rank`` is 0 for the positive leg; ``style`` is what the two marks of the
    pair are; ``sure`` is False where the mark is there and the word in front leaves it open.
    ``word`` is that word without its number."""
    base: str
    rank: int
    style: str
    sure: bool
    word: str
    bare_tail: bool


def _word_before(stem: str) -> tuple[list[str], str]:
    """``(all words of stem, the last one without its channel number)``; the last is ``""``
    when a bracket or a hyphen stands before the mark (``Net-(BT1-+)``)."""
    if not re.search(r"[A-Za-z0-9]_?$", stem):
        return [], ""
    words = [w for w in re.split(r"[^A-Za-z0-9]+", stem.upper()) if w]
    return words, _bare_word(words[-1]) if words else ""


def _bare_word(word: str) -> str:
    return word.rstrip("0123456789") or word


def _verdict(style: str, words: list[str], word: str, *, spaced: bool) -> bool | None:
    """Is a mark of ``style`` behind ``word`` a polarity? ``None`` when it may be one."""
    if not word:
        return False
    if style == "HL":       # the word that says CAN may stand further left: CAN_BUS_H
        return any(_CAN_WORD.fullmatch(_bare_word(w)) for w in words)
    if style == "AB":
        return any(_RS485_WORD.fullmatch(w) for w in words)
    if _SUPPLY.fullmatch(word) or _SUPPLY.fullmatch(words[-1]) or _CONTROL.fullmatch(word):
        return False
    if style == "PN" and spaced:
        return True
    if _LOAD.fullmatch(word):
        return False
    if style in ("SIGN", "POSNEG"):     # TX3_C+, a pair word further left will do
        return True if any(_PAIR_WORD.fullmatch(_bare_word(w)) for w in words) else None
    if _PAIR_WORD.fullmatch(word):
        return True
    return None if _PORT.fullmatch(word) and style == "PN" else False


#: ``(style, positive mark, regex of either mark)``. ``DM`` before ``PN``: a
#: board that has ``DP``, ``DM`` and ``DN`` means the USB pair.
_STYLES: tuple[tuple[str, str, re.Pattern[str]], ...] = (
    ("SIGN", "+", re.compile(rf"\+(?={_END})|-(?=\d*(?![A-Za-z0-9(]))")),
    ("DM", "P", re.compile(rf"[PM](?={_END})", re.IGNORECASE)),
    ("PN", "P", re.compile(rf"[PN](?={_END})", re.IGNORECASE)),
    ("POSNEG", "POS", re.compile(rf"(?<=_)(?:POS|NEG)(?={_END})", re.IGNORECASE)),
    ("HL", "H", re.compile(rf"[HL](?={_END})", re.IGNORECASE)),
    ("AB", "A", re.compile(rf"(?<=_)[AB](?={_END})", re.IGNORECASE)),
)


def _readings(name: str) -> list[Leg]:
    """Every way ``name`` can be read as a leg, the mark nearest its end first. The sheet
    path is no part of the reading, but it stays in ``base``."""
    cut = name.rfind("/") + 1
    path, leaf = name[:cut], name[cut:]
    found: list[tuple[int, Leg]] = []
    for style, pos, marks in _STYLES:
        for m in marks.finditer(leaf):
            stem = leaf[:m.start()]
            words, word = _word_before(stem)
            # D+1 / D-1 are legs, PC-13 and SWD-2 are not
            tail = leaf[m.end():]
            if style == "SIGN" and tail[:1].isdigit() and word != "D":
                continue
            sure = _verdict(style, words, word, spaced=stem.endswith("_"))
            if sure is False:
                continue
            leg = Leg(f"{path}{stem}\0{tail}", int(m.group().upper() != pos),
                      style, bool(sure), word, len(words) > 1 or not re.search("[A-Za-z]", tail))
            found.append((m.start(), leg))
    found.sort(key=lambda at_leg: -at_leg[0])
    return [leg for _at, leg in found]


_POLE = re.compile(r"(?P<base>.+)(?P<mark>[+-]|_[PN])", re.IGNORECASE | re.DOTALL)


def read_leg(name: str, *, poles: bool = False) -> tuple[str, int] | None:
    """``(base, rank)`` of a name that is one leg of a pair whatever else is on the board
    (rank 0 = positive), else ``None``. ``base`` is the name without its mark, in upper
    case (``RXD_P`` -> ``RXD``).

    ``poles`` takes the two poles of a supply or a port as well (``VREF+``, ``BAT-``): they
    are no differential pair, but a symbol keeps the two pins together."""
    if leg := next((leg for leg in _readings(name) if leg.sure), None):
        return leg.base.replace("_\0", "").replace("\0", "").upper(), leg.rank
    if poles and (m := _POLE.fullmatch(name)):
        return m["base"].upper(), int(m["mark"].upper() in ("-", "_N"))
    return None


def _order(style: str, positive: str) -> tuple[int, str]:
    """The order pairs are listed in: D+/D-, DP/DM, _P/_N as before #852, then the rest.
    The rules of a net class are numbered by it, so a board's file does not change."""
    if style == "SIGN":
        return (0 if "D+" in positive.upper() else 3), positive
    return {"DM": 1, "PN": 2 if "_P" in positive.upper() else 3}.get(style, 3), positive


def find_diff_pairs(net_names: Iterable[str]) -> list[tuple[str, str]]:
    """``[(positive, negative)]`` of the nets that pair by name; a net is in one pair."""
    legs: dict[tuple[str, str], dict[int, str]] = {}
    for name in sorted(set(net_names)):
        for leg in _readings(name):
            if leg.sure:
                legs.setdefault((leg.style, leg.base), {}).setdefault(leg.rank, name)
    out: list[tuple[str, str]] = []
    paired: set[str] = set()
    both = [(_order(style, ends[0]), ends[0], ends[1])
            for (style, _base), ends in legs.items() if len(ends) == 2]
    for _key, pos, neg in sorted(both):
        if not paired & {pos, neg}:
            out.append((pos, neg))
            paired |= {pos, neg}
    return out


def half_pairs(net_names: Iterable[str]) -> list[str]:
    """The nets that look like one half of a pair and are in none: a leg whose partner is
    not there (``USB_DP`` alone), and both nets of a pair whose names do not settle it
    (``IN+`` / ``IN-``). A lone ``_N`` or ``-`` is an active-low signal, not half a pair,
    unless its word carries nothing else, and so is a pole of a supply. A net KiCad named
    itself (``Net-(U1-IN+)``) is listed only on a sure reading."""
    names = sorted(set(net_names))
    paired = {n for pair in find_diff_pairs(names) for n in pair}
    left = {n: legs for n in names if n not in paired and not n.startswith("unconnected-")
            and (legs := _readings(n))}
    ends: dict[tuple[str, str], set[int]] = {}
    for legs in left.values():
        for leg in legs:
            ends.setdefault((leg.style, leg.base), set()).add(leg.rank)

    def looks_like_one(name: str, leg: Leg) -> bool:
        if len(ends[leg.style, leg.base]) == 2:
            return leg.sure or "Net-(" not in name
        if not leg.sure or not leg.bare_tail:
            return False
        if leg.style in ("HL", "AB"):
            return True
        if leg.rank == 0:
            return bool(_PAIR_WORD.fullmatch(leg.word))
        # DM0 is the data mask of a memory
        return bool(_NEGATIVE_LEG_WORD.fullmatch(leg.word)) and not (
            leg.style == "DM" and leg.base[-1:].isdigit())

    return [n for n, legs in left.items() if any(looks_like_one(n, leg) for leg in legs)]


def board_diff_pairs(pcb_path, net_names: Iterable[str]) -> list[tuple[str, str]]:
    """The pairs of a board: those the spec declared (recorded in the project file), then
    those of a net class with a recorded differential target, then those found by name
    among the nets left over."""
    from ..authoring.diff_pair_coupling import (
        class_pairs,
        nets_by_pair_class,
        recorded_diff_classes,
    )
    from ..authoring.net_constraints import for_graph_nets, project_net_constraints
    names = [n for n in net_names if n]
    said = for_graph_nets(project_net_constraints(pcb_path), names)
    out: list[tuple[str, str]] = []
    paired: set[str] = set()

    def take(pairs: Iterable[tuple[str, str]]) -> None:
        for pair in pairs:
            if set(pair) <= set(names) and not paired & set(pair):
                out.append(pair)
                paired.update(pair)

    take((net, row["diff_pair_with"]) for net, row in said.items() if row.get("diff_pair_with"))
    if recorded := recorded_diff_classes(pcb_path):
        for cls, got in nets_by_pair_class(pcb_path, names).items():
            if cls in recorded:
                take(class_pairs(got["nets"])[0])
    take(find_diff_pairs(n for n in names if n not in paired))
    return out
