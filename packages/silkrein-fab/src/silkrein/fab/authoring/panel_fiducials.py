"""#832 — where a panel's fiducials and their names sit across the rail."""
from __future__ import annotations

from collections.abc import Callable

from silkrein.core.authoring.fab_capabilities import published


def fiducial_offset(profile, mask_mm: float) -> Callable[[float], float]:
    """How far from the panel's edge a fiducial sits in a rail of a given width: the
    distance the fab publishes (JLCPCB: 3.85 mm), less where the ``mask_mm`` opening
    would leave the rail; the middle of the rail for a fab that publishes none."""
    want = published(profile, "fiducial_edge_clearance_mm")
    if want is None:
        return lambda rail: rail / 2
    return lambda rail: min(want, max(rail / 2, rail - mask_mm / 2))


def fiducial_label_at(dot: tuple[float, float], middle: tuple[float, float]) -> str:
    """Where the name of a fiducial goes from its dot, on the side of the rail's middle:
    a dot near the rail's inner edge has no room for it on that side."""
    dx, dy = round(middle[0] - dot[0], 4), middle[1] - dot[1]
    return f"{dx:g} {1.5 if dy > 1e-6 else -1.5:g}"
