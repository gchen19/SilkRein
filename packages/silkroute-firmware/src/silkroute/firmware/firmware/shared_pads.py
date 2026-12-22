"""#505 — a package pin bonded to more than one GPIO pad.

Small STM32 packages bond two or more pads to one package pin, and KiCad's
ST-derived symbols name such a pin by every pad on it (``PA9/PA11``, pin 16
of an STM32G030F6Px). Their ``(alternate …)`` lists then qualify each
function with the pad that carries it: ``I2C1_SCL (PA9)``,
``I2C2_SCL (PA11)``.

Two rules follow, and every pin-map writer goes through this module for both:

* a function name is read WITHOUT its pad qualifier (:func:`split`,
  :func:`bare`) — ``I2C2_SCL (PA11)`` is I2C2's SCL, and a reader that sees
  ``PA11`` as the signal token reads no I2C at all;
* a shared pin's port/pin is the pad of the function the pin was settled
  to (:func:`coords`). When no settled function names one of its pads, no
  port/pin is derived: the row carries a TODO naming every candidate pad,
  never the first one in the pin name.
"""
from __future__ import annotations

import re

__all__ = ["bare", "coords", "pads", "shared_note", "split", "unshared"]

_QUALIFIER = re.compile(r"^(.*?)\s*\(\s*(P[A-Z]\d{1,2})\s*\)\s*$")


def split(function: str | None) -> tuple[str, str | None]:
    """``'I2C2_SCL (PA11)'`` → ``('I2C2_SCL', 'PA11')``; an unqualified name
    → ``(name, None)``."""
    text = function or ""
    m = _QUALIFIER.match(text)
    return (m.group(1), m.group(2).upper()) if m else (text, None)


def bare(function: str | None) -> str:
    """The function name without its pad qualifier."""
    return split(function)[0]


def pads(family: str, pin_name: str) -> list[str]:
    """Every GPIO pad the pin NAME carries, in name order (``PA9/PA11`` →
    ``['PA9', 'PA11']``), spelled ``P<port><pin>`` / ``Pn.nn``."""
    from silkroute.core.authoring.sch.pin_roles import normalize_pin_segments
    from silkroute.firmware.firmware.zephyr import gpio_of
    out: list[str] = []
    for seg in normalize_pin_segments(pin_name):
        g = gpio_of(family, seg)
        if g is None:
            continue
        pad = f"P{g[0]}.{g[1]:02d}" if family == "nrf" else f"P{g[0].upper()}{g[1]}"
        if pad not in out:
            out.append(pad)
    return out


def coords(family: str, pin_name: str,
           function: str | None = None) -> tuple[str | None, str | None]:
    """``(pad, None)`` — the one pad to write for this pin — or
    ``(None, reason)`` for a shared pin whose pad is not derived.

    A pin with one pad (or none) is its own answer. A shared pin is answered
    by ``function``'s pad qualifier when it names one of the pin's pads."""
    found = pads(family, pin_name)
    if len(found) <= 1:
        return (found[0] if found else None), None
    pad = split(function)[1]
    if pad in found:
        return pad, None
    return None, (
        f"package pin {pin_name} is bonded to {len(found)} pads "
        f"({' and '.join(found)}) and which one carries this net is not derived"
        + (f" ({function} names no pad)" if function else "")
        + f"; TODO: pick {' or '.join(found)} — no port/pin is written")


def unshared(family: str, pin_name: str) -> dict | None:
    """A TODO row's ``{gpio: None, reason}`` for a shared pin read with no
    function to name its pad, or ``None`` for a pin with one pad."""
    why = coords(family, pin_name)[1]
    return {"gpio": None, "reason": why} if why else None


def shared_note(family: str, pin_name: str, function: str | None) -> str | None:
    """For a check row settled on a shared pin: which pad that function is on."""
    found = pads(family, pin_name)
    pad = split(function)[1]
    if len(found) < 2 or pad not in found:
        return None
    rest = [p for p in found if p != pad]
    return (f"package pin {pin_name} is bonded to {' and '.join(found)}; "
            f"{bare(function)} is on {pad}, not {' / '.join(rest)}")
