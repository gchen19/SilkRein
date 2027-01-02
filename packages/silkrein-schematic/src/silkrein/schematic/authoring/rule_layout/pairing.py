"""Which chip each capacitor of a circuit is drawn at, without drawing it (#1305).

The board placer seats a capacitor where the sheet shows it, so both need one answer, and it has to
be there before either is made. It is the rule the layout itself goes by (:mod:`.serves`).
"""

from __future__ import annotations

import copy

from .reading import Reading
from .serves import KEY, dealt
from .sheet import Drawing


def drawn_pairs(spec, home=None) -> dict[str, str]:
    """``{capacitor: reference of the part}`` for a spec as :func:`.entry.draw` takes it. A
    capacitor that no part can be named for is left out. ``home``: ``{part: its block}`` where the
    circuit is drawn in blocks. Raises what :class:`.reading.Reading` raises."""
    reading = Reading({k: v for k, v in spec.items() if k != KEY})
    d = Drawing(copy.deepcopy(reading.spec), kinds=reading.kinds)
    return {c: d.parts[r].ref for c, r in dealt(d, reading.source, reading, home).items()}
