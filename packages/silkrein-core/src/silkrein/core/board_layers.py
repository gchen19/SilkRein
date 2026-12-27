"""KiCad's API layer names and ids, for a reader with no ``kipy`` installed (#873).

The live board names a layer ``BL_F_Cu`` with the id 3; a ``.kicad_pcb`` calls the same
layer ``F.Cu`` and numbers it 0. A tool that answers from either gives the live board's
name and id, so a caller sees one vocabulary. ``tests/test_file_queries_873.py`` holds
this table against ``kipy``'s own ``BoardLayer``.
"""
from __future__ import annotations

from collections.abc import Iterable

#: What the API calls "no layer": every dielectric of a stackup has it.
UNDEFINED_ID = 1

_NAMES = (
    "F.Cu", *(f"In{i}.Cu" for i in range(1, 31)), "B.Cu",
    "B.Adhes", "F.Adhes", "B.Paste", "F.Paste", "B.SilkS", "F.SilkS", "B.Mask", "F.Mask",
    "Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User", "Edge.Cuts", "Margin",
    "B.CrtYd", "F.CrtYd", "B.Fab", "F.Fab",
    *(f"User.{i}" for i in range(1, 10)), "Rescue", *(f"User.{i}" for i in range(10, 46)),
)


def api_name(name: str) -> str:
    """``BL_F_Cu`` for ``F.Cu``; a name that is already the API's comes back as it is."""
    return name if name.startswith("BL_") else "BL_" + name.replace(".", "_")


#: API name -> API id. ``F.Cu`` is 3: the ids below it name no layer.
LAYER_IDS = {api_name(name): i for i, name in enumerate(_NAMES, start=3)}


#: The order the API lists a zone's layers in, which is that of KiCad's own layer numbers:
#: copper has the even ones (front, back, then the inner layers), the rest the odd ones.
_ORDER = {api_name(name): 2 * i for i, name in enumerate(
    ("F.Cu", "B.Cu", *(f"In{i}.Cu" for i in range(1, 31))))}
_ORDER |= {api_name(name): 2 * i + 1 for i, name in enumerate((
    "F.Mask", "B.Mask", "F.SilkS", "B.SilkS", "F.Adhes", "B.Adhes", "F.Paste", "B.Paste",
    "Dwgs.User", "Cmts.User", "Eco1.User", "Eco2.User", "Edge.Cuts", "Margin",
    "B.CrtYd", "F.CrtYd", "B.Fab", "F.Fab", *(f"User.{i}" for i in range(1, 46))))}


def in_kicads_order(api_names: Iterable[str]) -> list[str]:
    """The names once each, as the API lists them."""
    return sorted(set(api_names), key=lambda name: (_ORDER.get(name, len(_NAMES) * 2), name))


def resolve_layer(name: str) -> int:
    """The API id of ``"F.Cu"`` or ``"BL_F_Cu"``; ``ValueError`` for no layer of KiCad's."""
    found = LAYER_IDS.get(api_name(name))
    if found is None:
        msg = f"unknown board layer {name!r}"
        raise ValueError(msg)
    return found


__all__ = ["LAYER_IDS", "UNDEFINED_ID", "api_name", "in_kicads_order", "resolve_layer"]
