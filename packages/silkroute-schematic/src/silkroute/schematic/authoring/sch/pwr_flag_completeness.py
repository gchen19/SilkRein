"""SR-319 — completeness-driven PWR_FLAG decision.

The auto-PWR_FLAG emitters (legacy ``sch_writer`` and the ``sch_gd`` pipeline)
historically decided "is this a power net that needs a driver flag?" from a
**fixed rail-name table** (``power_symbol_for``: GND / VCC / +3V3 / …). That
silently misses externally-supplied rails whose names aren't in the table —
USB **VBUS**, a **ferrite-isolated** analog supply (``+3V3A`` behind a
``FerriteBead``) — leaving ``power_pin_not_driven`` ERC errors with no
in-schematic driver.

This module makes the decision **completeness-driven** and keyed on the actual
KiCad pin electrical types instead of the net name:

    A net needs exactly one PWR_FLAG when it has ≥1 ``power_in`` pin and
    **zero** ``power_out`` pin — i.e. real power consumers but no in-schematic
    source. A ``power_out`` pin (a regulator ``VOUT``, an ADC reference ``OUT``)
    already drives the net, so a flag there would be a *second* driver → an ERC
    ``pin_to_pin`` (power-output × power-output) conflict; those nets are left
    alone.

``NetSpec.pwr_flag`` overrides the heuristic per net: ``True`` forces a flag,
``False`` suppresses one, ``None`` uses the heuristic above.

Pure decision logic — no geometry, no emission. Both emitters call
:func:`classify_pwr_flag_nets` and act on the returned sets.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Iterable, Optional

# KiCad electrical-type strings (as returned by SymbolCatalog.pin_type).
_POWER_IN = "power_in"
_POWER_OUT = "power_out"


@dataclass(frozen=True)
class PwrFlagDecision:
    """Result of :func:`classify_pwr_flag_nets`.

    ``need`` — nets that must get exactly one PWR_FLAG (heuristic hit or forced).
    ``suppress`` — nets on which any auto-flag must be withheld (``pwr_flag=False``).
    ``driven`` — nets already driven by a ``power_out`` pin (informational; these
    are never in ``need`` unless explicitly forced, and callers can reuse the set
    to skip the auto-flag on driven rails).
    """
    need: frozenset[str]
    suppress: frozenset[str]
    driven: frozenset[str]


def net_power_pin_counts(
    nodes: Iterable[tuple[str, str]],
    pin_type_of: Callable[[str, str], Optional[str]],
) -> tuple[int, int]:
    """Return ``(n_power_in, n_power_out)`` over ``nodes`` (``(ref, pad)`` pairs).

    ``pin_type_of(ref, pad)`` returns the KiCad electrical type string
    (``"power_in"`` / ``"power_out"`` / ``"passive"`` / …) or ``None`` when the
    pin can't be resolved (unknown symbol) — unresolved pins are ignored.
    """
    n_in = n_out = 0
    for ref, pad in nodes:
        try:
            t = pin_type_of(ref, pad)
        except Exception:
            t = None
        if t == _POWER_IN:
            n_in += 1
        elif t == _POWER_OUT:
            n_out += 1
    return n_in, n_out


#: KiCad pin electrical types that DRIVE a net for the ``pin_not_driven``
#: check (everything that is not a pure sink). ``passive`` counts: a resistor
#: feeding an input is a driver to ERC; ``power_in`` / ``input`` / ``free`` /
#: ``no_connect`` / ``unconnected`` are not.
_SIGNAL_DRIVER_TYPES = frozenset({
    "output", "bidirectional", "tri_state", "passive", "power_out",
    "open_collector", "open_emitter", "unspecified",
})


def net_signal_drive_counts(nodes, pin_type_of) -> tuple[int, int]:
    """``(n_input, n_driver)`` over ``nodes`` — how many plain ``input`` pins the
    net has and how many pins of a type ERC accepts as a driver."""
    n_input = n_driver = 0
    for node in nodes:
        try:
            ref, pad = node[0], str(node[1])
        except Exception:
            continue
        t = pin_type_of(ref, pad)
        if t == "input":
            n_input += 1
        elif t in _SIGNAL_DRIVER_TYPES:
            n_driver += 1
    return n_input, n_driver


def classify_pwr_flag_nets(
    nets: Iterable,
    pin_type_of: Callable[[str, str], Optional[str]],
) -> PwrFlagDecision:
    """Decide which nets need / must-not-have a driver PWR_FLAG.

    ``nets`` is any iterable of net-like objects exposing ``.name``, ``.nodes``
    and (optionally) ``.pwr_flag``. ``pin_type_of`` resolves a ``(ref, pad)`` to
    its KiCad electrical type.

    Heuristic: ``≥1 power_in and 0 power_out`` ⇒ need. ``NetSpec.pwr_flag``
    overrides: ``True`` forces need (even a driven net, at the author's risk),
    ``False`` suppresses. A driven net (has a ``power_out``) is never auto-added
    to ``need`` — only an explicit ``pwr_flag=True`` puts it there.
    """
    need: set[str] = set()
    suppress: set[str] = set()
    driven: set[str] = set()
    for net in nets:
        name = getattr(net, "name", None)
        if not name:
            continue
        nodes = getattr(net, "nodes", ()) or ()
        n_in, n_out = net_power_pin_counts(nodes, pin_type_of)
        n_sig_in, n_driver = net_signal_drive_counts(nodes, pin_type_of)
        if n_out > 0:
            driven.add(name)
        override = getattr(net, "pwr_flag", None)
        if override is True:
            need.add(name)
        elif override is False:
            suppress.add(name)
        elif n_in >= 1 and n_out == 0:
            need.add(name)
        elif n_sig_in >= 1 and n_driver == 0 and n_out == 0:
            # SR-1651: an INPUT-only net (two comparator inputs on VIN, two
            # transistor bases on DRIVE, an op-amp + pin alone on an interface
            # net) has no driver on the sheet; KiCad ERC reports
            # ``pin_not_driven`` (error by default). The driver is off-sheet —
            # the same situation as an externally-supplied rail, and the same
            # hand fix: a PWR_FLAG (+ the net's name at the pin).
            need.add(name)
    return PwrFlagDecision(
        need=frozenset(need),
        suppress=frozenset(suppress),
        driven=frozenset(driven),
    )
