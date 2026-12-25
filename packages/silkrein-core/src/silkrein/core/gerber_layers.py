"""Which board layers a gerber export plots (#708).

With no ``--layers``, ``kicad-cli pcb export gerbers`` plots every layer the board
declares: courtyards, fab drawings, margin and the User layers too, each one a file
a fab has to recognise and ignore. The default here is what a board is made from:
copper, mask, paste, silkscreen and the outline. Any other layer is asked for by name.

kicad-cli skips a listed layer the board does not declare, so the list names every
inner layer KiCad has and the board is not read. It also skips a name that is not a
layer at all, says so on stderr only and exits 0: a caller that takes names from a
person compares them with the board (:mod:`silkrein.fab.fab_gerber_layers`).
"""
from __future__ import annotations

from collections.abc import Iterable

#: Inner copper layers KiCad 10 has: ``In1.Cu`` … ``In30.Cu``.
_INNER_LAYERS = 30

FAB_LAYERS: tuple[str, ...] = (
    "F.Cu", *(f"In{i}.Cu" for i in range(1, _INNER_LAYERS + 1)), "B.Cu",
    "F.Mask", "B.Mask", "F.Paste", "B.Paste", "F.SilkS", "B.SilkS", "Edge.Cuts")

#: In ``extra_layers``: every layer the board declares.
ALL_LAYERS = "all"


def layer_args(extra_layers: Iterable[str] = ()) -> list[str]:
    """The kicad-cli arguments that plot :data:`FAB_LAYERS` and ``extra_layers``;
    none (KiCad's every-layer default) when those have :data:`ALL_LAYERS`."""
    extra = list(extra_layers)
    if ALL_LAYERS in extra:
        return []
    return ["--layers", ",".join(dict.fromkeys((*FAB_LAYERS, *extra)))]


__all__ = ["ALL_LAYERS", "FAB_LAYERS", "layer_args"]
