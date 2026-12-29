"""Which net names are the two legs of a differential pair (#852).

The one recogniser of the product: length match, impedance, the annotator, the design
review, the net-class rules and the symbol banks all ask here.

A name is read for *markers*: places where it says which leg it is (``_P``, ``+``, the ``P``
of ``TXP``, the ``H`` of ``CANH``). The partner of a net is the name with that marker turned
over and **every other character the same**, and it has to be on the board. So two pairs of
one bus are never mixed up: ``LVDS_TX_P`` asks for ``LVDS_TX_N`` and for nothing else.

Some markers say "pair" by themselves (``DP`` / ``DM``). Others are used as often for
something else: ``+`` / ``-`` ends a battery and a charge pump's capacitor as well as a
data line, and ``_H`` / ``_L`` the gates of a half bridge. Those count only behind a word
that names a differential signal. :func:`unsure_pairs` lists the other ``+`` / ``-`` and
``POS`` / ``NEG`` names, so that a report can say what it passed over.

What a name cannot say, the spec can: a declared pair comes before any of this (#702).
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

#: A word starts after anything but a letter or a digit, or is TX, RX or CLK inside a word
#: (``SSTXP``); a marker is not followed by a letter (``USB_DP1``, ``USB_DP_CONN``).
_WORD = r"(?<![A-Za-z0-9])"
_AFTER = r"(?![A-Za-z])"
#: A word that names a differential signal, with its number: ``TX0``, ``MDI_1``, ``MDI[1]``.
_SIGNAL = (rf"(?:(?:{_WORD}(?:TXD|RXD|TD|RD|TRD|MDI|BI_?D[A-D]|HSI|HSO|PE[TR]|TXC|RXC|CK|DQS|"
           r"DATA|DAT|LANE|LVDS|TMDS|CML|HCSL|LVPECL|D))|TX|RX|CLK)_?(?:\d+|\[\d+\])?")
_CAN = r"(?<![A-Za-z])(?:FD|HS|LS)?CAN(?:FD)?\d*_?"
_RS485 = r"RS-?4(?:85|22)(?:_[A-Z0-9]+)??_?"
#: The D of a USB data line: a word of its own, or behind what USB parts write in front of it
#: (``UD+`` of a CH340, ``DD+``, ``HSD+``, ``HHSDPA``). Not the end of ``LED+`` or ``VREFSD+``.
USB_DATA = r"(?:(?<![A-Za-z])(?:U|D|OTG|H?[HFL]S)?|USB)D"

#: ``(pattern of the positive marker, its negative)``, the surest first. The marker is the
#: group ``m``.
_MARKERS = tuple((re.compile(pattern, re.IGNORECASE), negative) for pattern, negative in (
    (rf"{USB_DATA}(?P<m>\+)", "-"),                             # USB_D+, D+1, not LED+
    (rf"D(?P<m>P){_AFTER}", "M"),                               # USB_DP / USB_DM
    (rf"(?:[HFL]SD(?=P[A-D]{_AFTER})|{_WORD}D(?=PU{_AFTER}))(?P<m>P)", "M"),    # HHSDPA, DPU
    (r"USB\d?_?D(?P<m>P)(?=[A-Z])", "M"),                       # USB_DPR / USB_DMR
    (rf"(?:{_WORD}|USB)D(?P<m>P){_AFTER}", "N"),                # USB_DP / USB_DN, not VDDP / VDDN
    (rf"_(?P<m>P){_AFTER}", "N"),                               # RX_P, TX_P_C, D0_P
    (rf"{_SIGNAL}(?P<m>P){_AFTER}", "N"),                       # TXP, LVDS_CLKP, D0P
    (rf"{_SIGNAL}_?(?P<m>\+)", "-"),                            # TX0+, HDMI_D0+
    (rf"{_SIGNAL}_?(?P<m>POS){_AFTER}", "NEG"),                 # CLK_POS
    (rf"{_CAN}(?P<m>H){_AFTER}", "L"),                          # CANH, CAN1_H
    (rf"{_RS485}(?P<m>A){_AFTER}", "B"),                        # RS485_A, RS485_1_A
))
#: ``_P`` behind one of these is the polarity of a control line, not a leg.
_CONTROL = re.compile(r"(?:^|[^A-Za-z])(?:EN|ENABLE|RST|RESET)\d*_$", re.IGNORECASE)
#: ``IO1_P2`` is a pin in row P of a ball grid, and ``IO1_N2`` is its neighbour in row N.
_BALL = re.compile(r"(?:^|[^A-Za-z])IO\d*_[PN]\d", re.IGNORECASE)
#: Markers that are as often something else.
_UNSURE = ((re.compile(r"(?<=[A-Za-z0-9\]])(?P<m>\+)(?![A-Za-z])"), "-"),
           (re.compile(rf"(?<=[A-Za-z0-9_])(?P<m>POS){_AFTER}", re.IGNORECASE), "NEG"))
#: One leg by itself, of either polarity. A bare ``_P`` / ``_N`` is none: ``INT_N`` is an
#: active-low line.
_LEG = re.compile(rf"{_WORD}(?:USB_?)?D(?:[PMN]\d*{_AFTER}|[+-](?![A-Za-z0-9]))|"
                  rf"{_SIGNAL}(?:_?[PN]{_AFTER}|_?[+-](?![A-Za-z0-9])|_?(?:POS|NEG){_AFTER})|"
                  rf"{_CAN}[HL]{_AFTER}|{_RS485}[AB]{_AFTER}", re.IGNORECASE)


def _leaf(name: str) -> int:
    """Where the net's own name starts: the sheet path in front of it names no leg."""
    return name.rfind("/") + 1


def _turned(name: str, at: re.Match[str], new: str) -> str:
    said = at["m"]
    if said.islower():
        new = new.lower()
    elif said.istitle():
        new = new.capitalize()
    return name[:at.start("m")] + new + name[at.end("m"):]


def _partners(name: str, pattern: re.Pattern[str], negative: str) -> Iterator[str]:
    """What the negative leg of ``name`` would be called."""
    start = _leaf(name)
    found = [m for m in pattern.finditer(name, start)
             if not _CONTROL.search(name[start:m.start("m")]) and not _BALL.search(name[start:])]
    if len(found) > 1:                              # USB_DP_R_DP: it may say it twice
        both = name
        for m in reversed(found):
            both = _turned(both, m, negative)
        yield both
    for m in reversed(found):
        yield _turned(name, m, negative)


def find_diff_pairs(net_names: Iterable[str]) -> list[tuple[str, str]]:
    """``[(positive, negative), …]``: the differential pairs among ``net_names``, sorted.

    Both legs are in ``net_names``, and no net is in two pairs."""
    names = sorted(set(net_names))
    free = set(names)
    pairs: list[tuple[str, str]] = []
    for pattern, negative in _MARKERS:
        for name in names:
            if name not in free:
                continue
            partner = next((p for p in _partners(name, pattern, negative) if p in free), None)
            if partner is not None:
                pairs.append((name, partner))
                free -= {name, partner}
    return sorted(pairs)


def unsure_pairs(net_names: Iterable[str]) -> list[tuple[str, str]]:
    """Two names that differ in ``+`` / ``-`` or ``POS`` / ``NEG`` alone, and that nothing
    calls a signal: ``BAT+`` / ``BAT-``, ``C1+`` / ``C1-``. They are not taken for a pair."""
    names = set(net_names)
    left = names - {n for pair in find_diff_pairs(names) for n in pair}
    return sorted({(name, other) for name in left for pattern, negative in _UNSURE
                   for other in _partners(name, pattern, negative) if other in left})


def half_pairs(net_names: Iterable[str]) -> list[str]:
    """The names that say they are one leg, and whose other leg is not in ``net_names``."""
    names = set(net_names)
    left = names - {n for pair in find_diff_pairs(names) for n in pair}
    return sorted(n for n in left if _LEG.search(n, _leaf(n))
                  and not n.startswith("unconnected-("))      # KiCad's name for an open pin


def no_pair_reason(net_names: Iterable[str], why: str = "no differential pair recognised") -> str:
    """``why``, and the nets of which a reader may have expected a pair."""
    names = set(net_names)
    legs = half_pairs(names)
    unsure = unsure_reason(names)
    if not legs and not unsure:
        return why
    said = [why]
    if legs:
        said.append(f"Nets that look like one half: {_some(legs)}")
    if unsure:
        said.append(unsure)
    return ". ".join([*said, "Pass groups=[...]"])


def unsure_reason(net_names: Iterable[str]) -> str:
    """The names :func:`unsure_pairs` passed over, for a report; ``""`` when there are none."""
    unsure = [f"{p} / {n}" for p, n in unsure_pairs(net_names)]
    return f"Not taken for a pair: {_some(unsure)}" if unsure else ""


def _some(items: list[str], most: int = 6) -> str:
    more = f" and {len(items) - most} more" if len(items) > most else ""
    return ", ".join(items[:most]) + more


__all__ = ["USB_DATA", "find_diff_pairs", "half_pairs", "no_pair_reason", "unsure_pairs",
           "unsure_reason"]
