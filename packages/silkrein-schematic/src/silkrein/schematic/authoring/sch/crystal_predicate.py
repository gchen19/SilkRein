"""What counts as a crystal — ONE predicate for the scorer and the emitter (SR-2030).

``boundary_score_attach`` (what ``critical_attach_far`` prices) and
``oscillator_template`` (what the Layer-2 oscillator template draws) each
carried their own copy of this test. SR-2019 fixed the scorer's; the emitter's
still read ``"hz" in value``, so the two disagreed on what a crystal is and a
ferrite bead rated "600R@100MHz" could be DRAWN as one.
"""
from __future__ import annotations

import re

#: A frequency that is the part's VALUE ("16MHz", "32.768 kHz", an MPN's
#: "-16.000MHZ-") as opposed to one that qualifies another quantity: a ferrite
#: bead's "600R@100MHz" names the frequency its impedance was measured at.
_FREQ_VALUE_RE = re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s*[kmg]?hz\b")


def value_is_frequency(value: str | None) -> bool:
    """True when ``value`` states a frequency of its own (SR-2019).

    The crystal test used ``"hz" in value``, which also accepts any part rated
    AT a frequency: ``Device:FerriteBead`` "600R@100MHz" was scored as an
    oscillator, every cap on its two rails as a load cap (HARD, 12 mm), and
    those caps were dropped from the decoupler arm."""
    val = (value or "").lower()
    return any(not val[:m.start()].rstrip().endswith("@")
               for m in _FREQ_VALUE_RE.finditer(val))


def is_crystal(ref: str | None, symbol: str | None, value: str | None) -> bool:
    """True when the part is a crystal / resonator.

    The symbol decides when it says so; otherwise a value that states a
    frequency, or a ``Y``/``X`` reference. The reference clause cannot be
    vetoed by the symbol: an uncatalogued crystal is drawn with a placeholder
    ``Connector_Generic`` symbol (held_out/esp_prog Y1, valued
    "Q12MHz/20pF/…"), so "its symbol is a connector" does not mean it is
    one."""
    sym = (symbol or "").lower()
    return ("crystal" in sym or "resonator" in sym
            or value_is_frequency(value)
            or (bool(ref) and ref[:1] in ("Y", "X")))
