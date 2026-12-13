"""SR-2657 — the nominal package BODY of every static catalog family.

A static family (:mod:`.footprint_catalog`) is a pad list; it carried no body,
so the courtyard the emitter writes and the placer keeps apart
(:func:`.footprint_geom.emitted_courtyard_local`) was the pad union + 0.25 mm.
On a leaded package whose leads stop short of the body ends that is smaller than
the part: a TSSOP-28's 9.7 mm body overhung its 9.35 mm courtyard, a DFN-14's
4.0 mm body its 3.8 mm courtyard, and the (mis-pitched) HTSSOP-44's 14 mm body
its 11.3 mm courtyard by 1.35 mm at each end — so the placer could seat a
neighbour on the package and KiCad's ``courtyards_overlap`` passed it.

:func:`.footprint_catalog._stamp_static_bodies` copies each body below into its
catalog entry as ``body_bbox`` — the same key an ingested ``.kicad_mod`` carries
(SR-2068) — so the envelope (:func:`.footprint_geom._drawn_extent_corner_points`)
becomes ``union(pads, body) + COURTYARD_CLEARANCE_MM``, which is how KiCad's KLC
generators draw a courtyard (KLC F5.3, at its default 0.25 mm excess; the stock
footprints of these packages match it — see the SR-2657 PR table). The ``F.Fab``
outline (SR-2608, :mod:`.fab_layer`) draws the same box, so the drawing and the
courtyard can no longer disagree.

Bodies are ``(x, y)`` mm in footprint-local orientation, centred on the origin
(:data:`STATIC_BODY_MM`), or an explicit ``(x0, y0, x1, y1)`` box for a body that
is not centred on its land (:data:`STATIC_BODY_BBOX_MM`, the TO-220's tab
side). Pure data: this module imports nothing from the package, so the
catalog, the geometry and the Fab writer can all read it.
"""
from __future__ import annotations

# Nominal chip bodies (EIA size codes), length along the pad axis (x) first.
PASSIVE_BODY_MM: dict[str, tuple[float, float]] = {
    "01005": (0.4, 0.2), "0201": (0.6, 0.3), "0402": (1.0, 0.5),
    "0603": (1.6, 0.8), "0805": (2.0, 1.25), "1206": (3.2, 1.6),
    "1210": (3.2, 2.5), "1812": (4.5, 3.2), "2220": (5.7, 5.0),
    "2512": (6.3, 3.2),
}

STATIC_BODY_MM: dict[str, tuple[float, float]] = {
    **PASSIVE_BODY_MM,
    # SOIC narrow body / TSSOP (pins along y): JEDEC MS-012 / MO-153 bodies.
    "SOIC-8": (3.9, 4.9), "SOIC-14": (3.9, 8.65), "SOIC-16": (3.9, 9.9),
    "SOIC-8-EP": (3.9, 4.9),
    "TSSOP-20": (4.4, 6.5), "TSSOP-28": (4.4, 9.7),
    # TI DDW0044G (SNVSCU9B p54): body 6.0-6.2 x 13.9-14.1 mm.
    "HTSSOP-44": (6.1, 14.0),
    # QFN, JEDEC MO-220 bodies (the size in each namespace).
    "QFN-16": (3.0, 3.0), "QFN-20": (4.0, 4.0), "QFN-24": (4.0, 4.0),
    "QFN-32": (5.0, 5.0), "QFN-48": (7.0, 7.0),
    "LFCSP-19_LT7826": (3.0, 3.0),     # ADI CP-19-1
    "LQFN-40_RVF": (5.0, 7.0),         # TI RVF0040A, SLUSCC7C p97
    # SOT-23 / SC-70 two-column bodies (KiCad Package_TO_SOT_SMD Fab).
    "SOT-23-5": (1.6, 2.9), "SOT-23-6": (1.6, 2.9),
    "SOT-353_SC-70-5": (1.25, 2.0), "SOT-363_SC-70-6": (1.25, 2.0),
    "SON-8": (2.0, 2.0),               # 2x2 mm SON (namespace)
    "DFN-14": (3.0, 4.0),              # VSON-14 3x4 (TPS63020)
    # SR-2715: SOT-223 on KiCad's SOT-223-3_TabPin2 land. The box is KiCad's
    # F.Fab outline (JEDEC TO-261AA maximum, 3.7 x 6.7), so the courtyard is the
    # stock one, 8.8 x 7.2.
    "SOT-223": (3.7, 6.7),
}

#: SR-2715: bodies NOT centred on the footprint origin, as a footprint-local
#: ``(x0, y0, x1, y1)`` box. TO-220 vertical: the origin is pad 2 (the lead row
#: is centred); the 10.0 x 4.4 body runs from the tab side (y = -3.15) to the
#: front face (y = +1.25), KiCad 10's ``TO-220-3_Vertical`` F.Fab rectangle
#: (-2.46, -3.15)-(7.54, 1.25) shifted by its pad-1-to-pad-2 pitch. Courtyard:
#: 10.5 x 4.9, the stock one.
STATIC_BODY_BBOX_MM: dict[str, tuple[float, float, float, float]] = {
    "TO-220": (-5.0, -3.15, 5.0, 1.25),
}

#: Static families whose body is deliberately NOT declared, because their land
#: is not the real package's and a real body placed against it would be a
#: guess. The Fab layer draws a DASHED estimate and the courtyard stays the pad
#: union + clearance (see :mod:`.fab_layer`). Empty since SR-2715 gave SOT-223
#: and TO-220 their real KiCad lands; kept as the opt-out for a future
#: simplified family.
ESTIMATED_STATIC_FAMILIES: frozenset[str] = frozenset()


def static_body_bbox(family: str) -> tuple[float, float, float, float] | None:
    """Footprint-local ``(x0, y0, x1, y1)`` of ``family``'s declared body, or
    ``None`` for an estimated / unknown family."""
    if family in ESTIMATED_STATIC_FAMILIES:
        return None
    box = STATIC_BODY_BBOX_MM.get(family)
    if box is not None:
        return box
    wh = STATIC_BODY_MM.get(family)
    if wh is None:
        return None
    w, h = wh
    return (-w / 2, -h / 2, w / 2, h / 2)


__all__ = [
    "ESTIMATED_STATIC_FAMILIES",
    "PASSIVE_BODY_MM",
    "STATIC_BODY_BBOX_MM",
    "STATIC_BODY_MM",
    "static_body_bbox",
]
