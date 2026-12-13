"""SR-2608 — the ``*.Fab`` layer of a footprint the catalog emitter writes.

KiCad's own library footprints draw the component body, a pin-1 mark and a
``${REFERENCE}`` text on ``F.Fab`` (KLC F5.2), and a library pass-through
(:func:`..library_footprint.emit_library_footprint`) keeps all of it verbatim.
The catalog emitter (:func:`.sexpr_emit._emit_footprint`) wrote pads, a
courtyard and a Value text only, so the assembly drawing (SR-2589,
:mod:`kicad_mcp.fab_drawings`) had to add references on a scratch copy and
could show no body at all. This module is what it now writes instead.

Where the Fab art comes from, per catalog entry — never from the pads:

``fab_source_text`` (an ingested ``.kicad_mod``, SR-2068 / 11d)
    the source's own ``*.Fab`` graphics and ``user`` texts, verbatim
    (:func:`..footprint_resolver.footprint_to_catalog_entry` keeps them). Only
    when the source has no ``${REFERENCE}`` on Fab is one added, at the centre of
    its drawn body.
:data:`STATIC_BODY_MM` / :data:`STATIC_BODY_BBOX_MM` (a static catalog family)
    the nominal package body the family is built for (the size in its name /
    its datasheet / the 3D body it maps to), centred on the origin unless the
    family declares an off-centre box (TO-220, SR-2715), with a
    pin-1 chamfer at the corner nearest pad ``"1"`` (or ``"A1"``, SR-2693) on any
    part of 3+ pads and a cathode bar on a ``D``-reference two-pad part (KiCad
    numbers the cathode 1).
anything else — body unknown
    an **estimate**, drawn with a DASHED stroke so nobody reads it as the
    package: the drawn courtyard pulled in by ``COURTYARD_CLEARANCE_MM`` when the
    entry carries one, else the emitted courtyard pulled in by the same margin
    (which is the pad union — the only thing such an entry knows). A static
    family in ``ESTIMATED_STATIC_FAMILIES`` lands here on purpose (none since
    SR-2715 gave SOT-223 and TO-220 their real KiCad lands).

The reference text is ``fp_text user "${REFERENCE}"`` on ``F.Fab`` (``B.Fab``,
mirrored, for a part on the back), sized the way KiCad's generators size it —
``min(1.0, 0.25 * long side, 0.5 * short side)`` mm, floored at 0.25, thickness
15 % of the size — and turned along the body's long axis. Fab text angles are
stored in board orientation (KiCad's convention, as for pads), so the
footprint's rotation is added and the result kept upright.

Nothing here touches copper, courtyard, silkscreen or the placer's envelope,
and the Fab layer is not a DRC layer. Since SR-2657 the static bodies are ALSO
stamped on their catalog entries as ``body_bbox``
(:mod:`.static_bodies`), so the courtyard covers the very box drawn here.
"""
from __future__ import annotations

from silkroute.parts.authoring.pcb.back_side import is_back, mirror_bbox
from silkroute.parts.authoring.pcb.footprint_catalog import _PASSIVE_FAMILIES
from silkroute.parts.authoring.pcb.footprint_registry import catalog_entry
from silkroute.parts.authoring.pcb.static_bodies import (
    ESTIMATED_STATIC_FAMILIES,
    PASSIVE_BODY_MM,
    STATIC_BODY_BBOX_MM,
    STATIC_BODY_MM,
    static_body_bbox,
)

# The KLC F5.2 rules themselves live in ``footprints.klc_marks`` (SR-2658), shared
# with the parametric ``.kicad_mod`` generators.
from silkroute.parts.footprints.klc_marks import (
    FAB_STROKE_MM,
    cathode_bar,
    chamfered_outline,
    fab_text_local_angle,
    fab_text_size,
    fab_text_thickness,
    pad1_corner,
    pin1_pad,
)

from .footprint_geom import COURTYARD_CLEARANCE_MM, emitted_courtyard_local

# The bodies live in :mod:`.static_bodies` (SR-2657) so the catalog can stamp
# them as ``body_bbox`` and the courtyard grows to cover them.
assert set(PASSIVE_BODY_MM) == set(_PASSIVE_FAMILIES)


def _g(v: float) -> str:
    s = f"{v:.4f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _uuid(seed: str) -> str:
    from .sexpr_emit import _deterministic_uuid
    return _deterministic_uuid(seed)


def fab_body(part) -> tuple[tuple[float, float, float, float], str]:
    """``((x0, y0, x1, y1), source)`` — the footprint-local body box this
    module draws for ``part`` and where it came from: ``"package"`` (a known
    body), ``"drawn_body"`` (an ingested footprint's own Fab), or an estimate,
    ``"drawn_courtyard"`` / ``"pad_courtyard"`` (courtyard minus margin)."""
    cat = catalog_entry(part)
    known = static_body_bbox(part.footprint)
    if known is not None:
        # SR-3506: footprint-local, so mirrored with the pads on the back.
        return (mirror_bbox(known) if is_back(part) else known), "package"
    if cat.get("body_bbox") is not None:
        return tuple(cat["body_bbox"]), "drawn_body"
    c = COURTYARD_CLEARANCE_MM
    if cat.get("courtyard_bbox") is not None:
        x0, y0, x1, y1 = cat["courtyard_bbox"]
        src = "drawn_courtyard"
    else:
        x0, y0, x1, y1 = emitted_courtyard_local(part)
        src = "pad_courtyard"
    if x1 - x0 > 2 * c and y1 - y0 > 2 * c:
        x0, y0, x1, y1 = x0 + c, y0 + c, x1 - c, y1 - c
    return (x0, y0, x1, y1), src


def _upright(angle: float) -> float:
    a = angle % 360.0
    if 90.0 < a <= 270.0:
        a -= 180.0
    return a % 360.0


def _pad1_corner(cat: dict, body) -> tuple[float, float] | None:
    """The body corner nearest pin 1 — pad ``"1"``, else a BGA / USB-C ``"A1"``
    (``klc_marks.PIN1_NUMBERS``, the generators' rule; SR-2693) — or None when
    the entry has neither."""
    p1 = pin1_pad([(num, xy) for num, xy, _size in cat.get("pads", ())])
    return None if p1 is None else pad1_corner(p1, body)


def _outline_nodes(part, cat, body, side: str, stroke: str, seed: str) -> list[str]:
    x0, y0, x1, y1 = body
    lay = f"{side}.Fab"
    pads = cat.get("pads", ())
    corner = _pad1_corner(cat, body) if len(pads) >= 3 else None
    out: list[str] = []
    stroke_s = f"(stroke (width {_g(FAB_STROKE_MM)}) (type {stroke}))"
    if corner is None:
        out.append(f"""
		(fp_rect
			(start {_g(x0)} {_g(y0)})
			(end {_g(x1)} {_g(y1)})
			{stroke_s}
			(fill no)
			(layer "{lay}")
			(uuid "{_uuid(seed + ':body')}")
		)""")
    else:
        # KLC F5.2: chamfer the pin-1 corner by min(1 mm, 25 % of the short side).
        pts = chamfered_outline(body, corner)
        xy = " ".join(f"(xy {_g(px)} {_g(py)})" for px, py in pts)
        out.append(f"""
		(fp_poly
			(pts {xy})
			{stroke_s}
			(fill no)
			(layer "{lay}")
			(uuid "{_uuid(seed + ':body')}")
		)""")
    if len(pads) == 2 and str(part.ref or "").upper().startswith("D"):
        p1 = next((p for p in pads if str(p[0]) == "1"), None)
        if p1 is not None:
            # Cathode (pad 1) bar across the body, a quarter in from pad 1's end.
            s, e = cathode_bar(body, p1[1])
            out.append(f"""
		(fp_line
			(start {_g(s[0])} {_g(s[1])})
			(end {_g(e[0])} {_g(e[1])})
			{stroke_s}
			(layer "{lay}")
			(uuid "{_uuid(seed + ':cathode')}")
		)""")
    return out


def _reference_node(part, body, side: str, brot: float, seed: str) -> str:
    x0, y0, x1, y1 = body
    size = fab_text_size(body)
    thick = fab_text_thickness(size)
    local = fab_text_local_angle(body)
    ang = _upright(local + float(brot or 0.0))
    justify = " (justify mirror)" if side == "B" else ""
    return f"""
		(fp_text user "${{REFERENCE}}"
			(at {_g((x0 + x1) / 2)} {_g((y0 + y1) / 2)} {_g(ang)})
			(layer "{side}.Fab")
			(uuid "{_uuid(seed + ':reference')}")
			(effects (font (size {_g(size)} {_g(size)}) (thickness {_g(thick)})){justify})
		)"""


def _source_nodes(cat: dict, side: str, brot: float) -> tuple[list[str], bool, bool]:
    """An ingested footprint's own Fab nodes, re-serialised (flipped to the
    back when needed, a text turned to the absolute angle the board stores for
    a part at ``brot`` — SR-3556); whether one of them is a drawn graphic, and
    whether one already shows the reference."""
    from silkroute.core import sexpr
    from silkroute.parts.authoring import library_footprint as _lf
    from silkroute.parts.authoring.pcb.text_angle import store_text_angle
    out: list[str] = []
    has_gfx = has_ref = False
    for text in cat.get("fab_source_text") or ():
        node = sexpr.loads(text)
        if sexpr.tag_of(node) == "fp_text":
            has_ref |= len(node) > 2 and "${REFERENCE}" in str(node[2])
        else:
            has_gfx = True
        if side == "B":
            _lf._flip_to_back(node)
        store_text_angle(node, brot, back=side == "B")
        out.append("\n" + _lf._dump_node(node, 2))
    return out, has_gfx, has_ref


def fab_block(part, brot: float) -> str:
    """The ``*.Fab`` children of a catalog-emitted footprint (see module doc)."""
    cat = catalog_entry(part)
    side = "B" if str(part.layer).startswith("B.") else "F"
    seed = f"{part.ref}:fab"
    nodes, has_gfx, has_ref = _source_nodes(cat, side, float(brot or 0.0))
    body, src = fab_body(part)
    if not has_gfx:
        stroke = "solid" if src in ("package", "drawn_body") else "dash"
        nodes = _outline_nodes(part, cat, body, side, stroke, seed) + nodes
    if not has_ref:
        nodes.append(_reference_node(part, body, side, brot, seed))
    return "".join(nodes)


__all__ = [
    "ESTIMATED_STATIC_FAMILIES",
    "STATIC_BODY_BBOX_MM",
    "STATIC_BODY_MM",
    "fab_block",
    "fab_body",
    "fab_text_size",
]
