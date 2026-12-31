"""``board.silk_references``: what a build does with the references on the silkscreen (#1153).

* ``"library"``: each stays where its footprint has it.
* ``"arrange"``: each is moved to where it can be read beside its own part. One that fits nowhere is
  left off and named in the build's ``warnings``.
* ``"auto"``, or no key: as ``"arrange"``, but where fewer than half of them fit, all are left off:
  a board that full has no room for them, and a third of the references helps little.
* ``"none"``: no references on the silkscreen. Outlines, polarity marks and pin labels stay.

A reference left off stays on ``F.Fab`` / ``B.Fab``, which the assembly drawing is made from. The
few footprints that have none there are named in the build's result.
"""
from __future__ import annotations

LIBRARY, ARRANGE, AUTO, NONE = MODES = ("library", "arrange", "auto", "none")
DEFAULT = AUTO


def parse(raw) -> str:
    """The spec's value; absent is :data:`DEFAULT`."""
    if raw is None:
        return DEFAULT
    if raw in MODES:
        return raw
    msg = f"board.silk_references must be one of {', '.join(MODES)}, got {raw!r}"
    raise ValueError(msg)
