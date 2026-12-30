"""The supply pin of a chip that calls it ``IN``.

On a regulator the name is enough. A chip that nobody recognises as one may have a signal input of
that name, also one that is tied to a supply, so there more has to say it: the type of the pin, or
that nothing else on the chip can feed it.
"""

from __future__ import annotations

import re

_IN = re.compile(r"V?IN\d*|VI\d*")
_OUT = re.compile(r"V?OUT\d*|VO\d*")
_UNFED = re.compile(r"(?:RF|RF_Filter|Power_Protection|Filter):")  # may have no supply pin at all
#: Pins of these types are signals, whatever else is not known of them.
_SIGNALS = frozenset({
    "input", "output", "bidirectional", "tri_state", "open_collector", "open_emitter", "no_connect",
})  # fmt: skip


def _bare(pin):
    return re.sub(r"[~{}\s]", "", pin.name).upper()


def _called_in(pin):
    return pin.role == "input" and bool(_IN.fullmatch(_bare(pin)))


def _may_feed(pin, is_supply):
    """Can the chip draw its power from the pin? Yes too where nobody knows what the pin does."""
    if pin.role in ("supply", "negative_supply") or pin.type == "power_in":
        return pin.role != "ground"
    return pin.net is not None and pin.role in ("unknown", "signal") and (
        is_supply(pin.net) or pin.type not in _SIGNALS)  # fmt: skip


def feeds_the_chip(part, pin, is_supply):
    """Is ``pin``, read as an input, the one that ``part`` is fed by? ``part`` has to be the whole
    package, ``is_supply`` says of a net whether it is a supply. A pin typed as a power input is.
    Of the others all that are called ``IN`` have to be on supplies, the chip has to have a ground,
    and no other pin that may feed it; a filter has none and is not fed either."""
    if not _called_in(pin) or not is_supply(pin.net or ""):
        return False
    if pin.type == "power_in":
        return True
    pins = part.pins.values()
    return (
        not _UNFED.match(part.symbol)
        and any(p.role == "ground" for p in pins)
        and all(is_supply(p.net or "") for p in pins if _called_in(p))
        and not any(_may_feed(p, is_supply) for p in pins if not _called_in(p))
    )


def passes_on(part, pin, is_supply, whole=True):
    """Does ``part`` turn a supply into the rail at its output ``pin``? It does with an input on a
    supply when the net is called ``VOUT``. Whatever the net is called it does when the pin is typed
    as a power output and an input feeds the chip; a signal that is only tied to a supply does not.
    The ``VIN`` of a load switch reads as a supply pin, as the ``VDD`` of any chip does, so there
    the names of both pins have to say it: a chip may bring out an inner supply for no more than its
    own capacitor. ``whole``: are these all the pins of the package?"""
    fed = [p for p in part.pins.values() if is_supply(p.net or "")]
    inputs = [p for p in fed if p.role == "input"]
    if inputs and re.match(r"V_?OUT", (pin.net or "").upper()):
        return True
    if pin.type != "power_out":
        return False
    if any(p.type == "power_in" or (whole and feeds_the_chip(part, p, is_supply)) for p in inputs):
        return True
    return bool(_OUT.fullmatch(_bare(pin))) and any(
        p.role == "supply" and p.type == "power_in" and p.net != pin.net
        and _IN.fullmatch(_bare(p)) for p in fed
    )  # fmt: skip
