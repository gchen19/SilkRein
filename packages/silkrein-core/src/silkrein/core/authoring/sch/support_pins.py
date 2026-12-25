"""Why a pin is ``passive`` (#743).

KiCad's ``passive`` is the right type for a pin that only takes an external part: the
bootstrap capacitor, the compensation network, the soft-start capacitor. It is also what
a pin of unknown purpose becomes, and ERC is silent on both. This module names the
reason. A generated symbol carries it in the hidden :data:`FIELD`
(``"1=bootstrap;4=soft_start"``); a stock symbol has only its pin names, which
:func:`roles_by_name` reads.

Pin names alone mislead: ``BOOT`` is a boot strap on an MCU, ``SS`` a chip select, ``COMP``
the output of a comparator. A name counts only on a part that also has a switch node or
a feedback pin. A name that carries a second function (``SS/TR``, ``COMP/EN``) does not
count: such a pin may be driven.
"""
from __future__ import annotations

import re
from collections.abc import Iterable, Mapping

from silkrein.core.authoring.sch.pin_roles import normalize_pin_segments

BOOTSTRAP, COMPENSATION, SOFT_START, UNKNOWN = (
    "bootstrap", "compensation", "soft_start", "unknown")
ROLES = (BOOTSTRAP, COMPENSATION, SOFT_START, UNKNOWN)

#: The hidden symbol field that carries the roles of a part's pins.
FIELD = "MCP_PinRoles"

_NAMES = (
    (BOOTSTRAP, re.compile(r"C?BOOT|BOOST|V?BST|(?:BST|BOOT)_?[A-D]")),
    (COMPENSATION, re.compile(r"COMP\d?|ITH\d?")),
    (SOFT_START, re.compile(r"SS\d?|CSS|SSTIMER|SOFT_?START")),
)
_SWITCH = re.compile(r"V?SW\d?|SW_?[A-D]|LX\d?|LX_?[A-D]|PH|PHASE\d?|OUT_?[A-D]")
_FEEDBACK = re.compile(r"V?FB\d?|VSENSE|V?ADJ")
_SPI = re.compile(r"MOSI|MISO|SDI|SDO|SCK")


def _only_segment(name: str | None) -> str:
    segments = normalize_pin_segments(name)
    return segments[0].replace(" ", "_") if len(segments) == 1 else ""


def is_switch_node(name: str | None) -> bool:
    return bool(_SWITCH.fullmatch(_only_segment(name)))


def channel_of(name: str | None) -> str:
    """``BST_A`` and ``OUT_A`` belong together: the letter, or ``""``."""
    m = re.fullmatch(r"[A-Z]{2,5}_?([A-D])", _only_segment(name))
    return m.group(1) if m else ""


def roles_by_name(names: Mapping[str, str | None]) -> dict[str, str]:
    """``{pad: role}`` for one part's ``{pad: pin name}``."""
    segments = {pad: _only_segment(n) for pad, n in names.items()}
    switch = any(_SWITCH.fullmatch(s) for s in segments.values())
    if not switch and not any(_FEEDBACK.fullmatch(s) for s in segments.values()):
        return {}
    spi = any(_SPI.fullmatch(s) for s in segments.values())
    out = {}
    for pad, s in segments.items():
        role = next((r for r, rx in _NAMES if s and rx.fullmatch(s)), None)
        if role is None or (role == BOOTSTRAP and not switch) or (s == "SS" and spi):
            continue
        out[pad] = role
    return out


def write_roles(roles: Mapping[str, str]) -> str:
    return ";".join(f"{pad}={role}" for pad, role in roles.items())


def read_roles(value: str | None) -> dict[str, str]:
    """The roles in a :data:`FIELD` value; an entry with an unknown word is left out."""
    pairs = (p.partition("=") for p in (value or "").split(";"))
    return {pad.strip(): role.strip() for pad, _, role in pairs
            if pad.strip() and role.strip() in ROLES}


def roles_to_record(pins: Iterable[tuple[str, str, str, str]]) -> dict[str, str]:
    """The roles a generated symbol keeps, from ``(pad, name, function, KiCad type)``:
    what a ``passive`` pin is for, or that nobody could say."""
    pins = list(pins)
    named = roles_by_name({pad: name for pad, name, _, _ in pins})
    out = {}
    for pad, _name, function, kind in pins:
        if kind != "passive":
            continue
        if pad in named:
            out[pad] = named[pad]
        elif function == "unclassified":
            out[pad] = UNKNOWN
    return out


# --- the note on the sheet ----------------------------------------------------------

_MARKER = re.compile(r"\$\{ERC_WARNING (?P<text>[^{}]*)\}")


def erc_marker(text: str) -> str:
    """Sheet text that KiCad's ERC reports as a warning and draws as nothing. A brace
    ends the message, so ``text`` must have none."""
    return "${ERC_WARNING " + text + "}"


def is_erc_marker(text: str) -> bool:
    return bool(_MARKER.fullmatch(text))


def marked_texts(texts: Iterable[str]) -> set[str]:
    """Every sheet text that is one of our notes: a marker and the visible text it
    repeats. A marker the user wrote has no such twin and is not ours."""
    texts = set(texts)
    out = set()
    for t in texts:
        m = _MARKER.fullmatch(t)
        if m and m.group("text") in texts:
            out |= {t, m.group("text")}
    return out


__all__ = [
    "BOOTSTRAP", "COMPENSATION", "FIELD", "ROLES", "SOFT_START", "UNKNOWN", "channel_of",
    "erc_marker", "is_erc_marker", "is_switch_node", "marked_texts", "read_roles", "roles_by_name",
    "roles_to_record", "write_roles",
]
