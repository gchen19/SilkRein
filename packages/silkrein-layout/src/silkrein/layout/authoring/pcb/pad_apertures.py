"""One aperture per pad number, chosen on purpose rather than by file order (SR-2826).

A footprint may give one pad number several apertures. KiCad's
``SOT-223-3_TabPin2`` has two pads numbered "2": the centre lead and the tab.
An L-shaped corner pad (``WQFN-HR18``) or a bar with a stub (``RWL0009A`` pin
2) is drawn as two touching rectangles. Every lookup that asks "where is pin N"
builds a ``{number: ...}`` dict, and a plain dict comprehension keeps whichever
aperture the file lists last. On SOT-223 that is the tab when the tab is listed
last (KiCad's own file), so the placer seated a pin-2 decoupler by the tab and
returned its ground across the package. ``pad_local_size`` meanwhile kept the
FIRST aperture, so a pad's position and its size could come from two different
apertures.

The rule here: a number with more than one aperture resolves to the
**smallest** one. That is the lead, not the tab or the exposed pad: a pin's
lead sits beside its neighbouring pins, so a decoupler bridged to it closes its
loop through the device. For touching apertures it is still a point on the
pin's own copper. Equal areas go to the lowest ``(x, y)``. The choice never
depends on the order of the list, and position and size always come from the
same aperture.
"""
from __future__ import annotations

from collections.abc import Iterable


def _rank(pos, size) -> tuple:
    w, h = size
    return (round(abs(float(w) * float(h)), 6), round(float(pos[0]), 6), round(float(pos[1]), 6))


def lead_apertures(pads: Iterable) -> dict[str, tuple]:
    """``{str(number): ((x, y), (w, h))}`` with one aperture per pad number.

    ``pads`` is a catalog ``pads`` list of ``(number, (x, y), (w, h))``. A
    number listed more than once keeps its smallest aperture (see the module
    docstring), so the result is the same for every ordering of ``pads``."""
    out: dict[str, tuple] = {}
    for num, pos, size in pads:
        key = str(num)
        have = out.get(key)
        if have is None or _rank(pos, size) < _rank(*have):
            out[key] = (pos, size)
    return out


def lead_positions(pads: Iterable) -> dict[str, tuple[float, float]]:
    """``{str(number): (x, y)}``: :func:`lead_apertures` without the sizes."""
    return {k: pos for k, (pos, _size) in lead_apertures(pads).items()}
