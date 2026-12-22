"""#595 — the courtyards behind ``compare_solutions``' area.

The comparison lives in ``silkroute-parts``, which may not import the footprint geometry of
``silkroute-layout``. This module may import both and hands one to the other.
"""
from __future__ import annotations

from dataclasses import dataclass

from silkroute.layout.authoring.pcb.footprint_geom import (
    COURTYARD_CLEARANCE_MM,
    _drawn_courtyard_bbox,
    courtyard_size_half_extents,
)
from silkroute.parts.authoring.library_footprint import (
    FootprintResolutionError,
    is_library_footprint_id,
    register_library_footprint,
)
from silkroute.parts.authoring.pcb.footprint_catalog import FOOTPRINT_CATALOG
from silkroute.parts.footprints.solution.totals import Courtyard


@dataclass(frozen=True)
class _OnBoard:
    """What the geometry asks of a placed part."""

    footprint: str
    ref: str = "X1"
    rotation_deg: float = 0.0
    layer: str = "F.Cu"


def courtyard_of(name: str) -> Courtyard:
    """The courtyard box of a built-in footprint, or of a ``Library:Footprint`` of KiCad's:
    the one it draws, or else its pads with the clearance the placer uses. (The placer's own
    box also spans a through-hole part's silkscreen and text, which is no courtyard.)"""
    if is_library_footprint_id(name):
        try:
            register_library_footprint(name)
        except FootprintResolutionError:
            return Courtyard(None, f"KiCad's libraries here have no footprint {name}")
        except ValueError as exc:
            return Courtyard(None, f"footprint {name} could not be read: {exc}")
    elif name not in FOOTPRINT_CATALOG:
        return Courtyard(None, f"no built-in footprint is called {name}; KiCad's are named "
                               f"Library:Footprint")
    if (drawn := _drawn_courtyard_bbox(name)) is not None:
        return Courtyard((drawn[2] - drawn[0], drawn[3] - drawn[1]))
    half = courtyard_size_half_extents(_OnBoard(name), clearance_mm=COURTYARD_CLEARANCE_MM)
    return Courtyard((2 * half[0], 2 * half[1]))


__all__ = ["courtyard_of"]
