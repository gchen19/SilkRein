"""The pin-escape candidate fan of the wire-hygiene reroutes (``wire_cleanup``).

Moved out of ``wire_cleanup.py`` in SR-2434, which gave the fan its escape lengths; that
module sits at the SR-1663 size ratchet.
"""
from __future__ import annotations

import itertools
from typing import Optional

from .routing import _candidates

_XY = tuple[float, float]
_EPS = 1e-3
_GRID_MM = 1.27


def _escape_candidates(a: _XY, b: _XY, esc_a: Optional[_XY], esc_b: Optional[_XY],
                       lengths: tuple = (_GRID_MM,)):
    """Orthogonal candidates between ``a`` and ``b`` that FIRST leave each pin
    along its outward direction for one grid step (the pin-escape corridor), so a
    wire can't re-enter its own body or rake the pin column. ``esc_a``/``esc_b``
    are the outward unit vectors at ``a``/``b`` (None → no forced escape).

    Yields plain ``_candidates(a, b)`` first (cheapest, when no escape is needed),
    then escape-prefixed/suffixed variants: a→a' (escape) → … → b'(escape)→b.
    ``lengths`` (SR-2434) are the escape legs tried, each end in turn, shortest
    first; the default is the one grid step and yields what it always did."""
    yield from _candidates(a, b)
    if esc_a is None and esc_b is None:
        return
    for la, lb in itertools.product(lengths, repeat=2):
        a2 = (a if esc_a is None
              else (round(a[0] + esc_a[0] * la, 3), round(a[1] + esc_a[1] * la, 3)))
        b2 = (b if esc_b is None
              else (round(b[0] + esc_b[0] * lb, 3), round(b[1] + esc_b[1] * lb, 3)))
        yield from _escaped(a, a2, b2, b)


def _escaped(a, a2, b2, b):
    for mid in _candidates(a2, b2):
        pts = [a] + [p for p in mid] + [b]
        # Drop consecutive duplicates (when an escape coincides with a bend).
        dedup = [pts[0]]
        for p in pts[1:]:
            if abs(p[0] - dedup[-1][0]) > _EPS or abs(p[1] - dedup[-1][1]) > _EPS:
                dedup.append(p)
        yield dedup


