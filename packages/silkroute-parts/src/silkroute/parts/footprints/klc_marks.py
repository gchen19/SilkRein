"""SR-2658 — the KLC F5.2 fabrication-layer rules, and the F.SilkS pin-1 mark,
shared by both footprint writers.

Two paths draw a footprint's ``*.Fab`` art:

* the catalog emitter of a built board,
  :mod:`kicad_mcp.authoring.pcb.fab_layer` (SR-2608), which writes S-expr text;
* the parametric generators, :mod:`kicad_mcp.footprints.generators` and
  :mod:`kicad_mcp.connectors.generators`, which build a KicadModTree
  ``Footprint`` that becomes a ``.kicad_mod`` a user can open in KiCad.

Before SR-2658 only the first knew the rules, so a generated ``.kicad_mod`` had a
bare Fab rectangle, no pin-1 mark and no ``${REFERENCE}``. This module is the
one place the rules live; both writers call it.

The rules (KLC F5.2, sized the way KiCad's own footprint generators size them):

* **Pin-1 chamfer** — on a part of 3+ numbered pads (or a 2-pad part the
  caller declares ``polarized``, SR-2694 — a 2-pin connector), the body corner
  nearest pin 1 is cut by ``min(1 mm, 25 % of the short side)``.
* **Cathode bar** — on a two-pad diode, a Fab line across the body a quarter of
  the way in from the cathode (pin 1) end.
* **``${REFERENCE}``** — a ``user`` text at the body centre on the Fab layer,
  ``min(1.0, 0.25 * long side, 0.5 * short side)`` mm, floored at 0.25 mm,
  thickness 15 % of the size, turned along the body's long axis.

And one silkscreen rule the generators lacked (KLC F5.1 / F5.3): a part of 3+
numbered pads (or a declared-polarized 2-pad one) that draws no silk of its own
gets a filled silk triangle at pin 1, pointing at the pad, clear of every pad
by :data:`SILK_PAD_CLEARANCE_MM`.

Everything here is plain geometry on footprint-local mm boxes
``(x0, y0, x1, y1)``; the KicadModTree adapter is :func:`decorate_footprint`.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence

Box = tuple[float, float, float, float]
Pt = tuple[float, float]

FAB_STROKE_MM = 0.10
FAB_TEXT_MAX_MM = 1.0
FAB_TEXT_MIN_MM = 0.25
FAB_TEXT_THICKNESS_RATIO = 0.15
PIN1_CHAMFER_MAX_MM = 1.0
PIN1_CHAMFER_RATIO = 0.25

SILK_STROKE_MM = 0.12
#: Silk-to-pad copper clearance for the pin-1 mark (KLC F5.1 asks >= 0.2 mm).
SILK_PAD_CLEARANCE_MM = 0.2
#: The silk pin-1 triangle: base width and height (apex toward pin 1), mm.
SILK_PIN1_BASE_MM = 0.5
SILK_PIN1_HEIGHT_MM = 0.4

#: Pad numbers that are pin 1: ``"1"``, or a BGA / USB-C ball ``"A1"``.
PIN1_NUMBERS = ("1", "A1")


# --- reference text ----------------------------------------------------------


def fab_text_size(body: Box) -> float:
    """The ``${REFERENCE}`` text height for a Fab body box."""
    w, h = body[2] - body[0], body[3] - body[1]
    size = min(FAB_TEXT_MAX_MM, 0.25 * max(w, h), 0.5 * min(w, h))
    return round(max(FAB_TEXT_MIN_MM, size), 2)


def fab_text_thickness(size: float) -> float:
    return round(FAB_TEXT_THICKNESS_RATIO * size, 2)


def fab_text_local_angle(body: Box) -> float:
    """0 for a wide body, 90 for a tall one — the text runs along the long axis."""
    return 90.0 if (body[3] - body[1]) > (body[2] - body[0]) else 0.0


def body_centre(body: Box) -> Pt:
    return ((body[0] + body[2]) / 2, (body[1] + body[3]) / 2)


# --- pin-1 chamfer and cathode bar ------------------------------------------


def pin1_pad(pads: Sequence[tuple[str, Pt]],
             numbers: Sequence[str] = PIN1_NUMBERS) -> Pt | None:
    """Centre of the first pad numbered as pin 1 (see :data:`PIN1_NUMBERS`)."""
    by_num = {str(n): xy for n, xy in reversed(list(pads))}
    for num in numbers:
        if num in by_num:
            return by_num[num]
    return None


def pad1_corner(pad1_xy: Pt, body: Box) -> Pt:
    """The body corner nearest pin 1's pad centre."""
    px, py = pad1_xy
    x0, y0, x1, y1 = body
    return (x0 if px <= (x0 + x1) / 2 else x1,
            y0 if py <= (y0 + y1) / 2 else y1)


def pin1_chamfer_mm(body: Box) -> float:
    return min(PIN1_CHAMFER_MAX_MM,
               PIN1_CHAMFER_RATIO * min(body[2] - body[0], body[3] - body[1]))


def chamfered_outline(body: Box, corner: Pt) -> list[Pt]:
    """The five vertices of the body box with ``corner`` chamfered (open ring:
    the polygon closes from the last point back to the first)."""
    x0, y0, x1, y1 = body
    ch = pin1_chamfer_mm(body)
    cx, cy = corner
    sx = 1.0 if cx == x0 else -1.0     # direction from the corner inward
    sy = 1.0 if cy == y0 else -1.0
    ring = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    i = ring.index((cx, cy))
    ring = ring[i:] + ring[:i]         # start at the pin-1 corner
    a, b = ring[1], ring[-1]

    def toward(p: Pt) -> Pt:
        return (cx + sx * ch if p[0] != cx else cx,
                cy + sy * ch if p[1] != cy else cy)
    return [toward(a), *ring[1:], toward(b)]


def cathode_bar(body: Box, cathode_xy: Pt) -> tuple[Pt, Pt]:
    """Cathode (pad 1) bar across the body, a quarter in from the cathode end."""
    x0, y0, x1, y1 = body
    px, py = cathode_xy
    if x1 - x0 >= y1 - y0:
        bx = x0 + 0.25 * (x1 - x0) if px <= (x0 + x1) / 2 else x1 - 0.25 * (x1 - x0)
        return (bx, y0), (bx, y1)
    by = y0 + 0.25 * (y1 - y0) if py <= (y0 + y1) / 2 else y1 - 0.25 * (y1 - y0)
    return (x0, by), (x1, by)


# --- silk pin-1 triangle ----------------------------------------------------


def _gap(a: Box, b: Box) -> float:
    """Separation between two boxes (0 when they touch or overlap)."""
    dx = max(b[0] - a[2], a[0] - b[2], 0.0)
    dy = max(b[1] - a[3], a[1] - b[3], 0.0)
    return (dx * dx + dy * dy) ** 0.5 if dx and dy else max(dx, dy)


def _triangle(centre: Pt, toward: Pt) -> list[Pt]:
    """An isosceles triangle centred on ``centre`` with its apex pointing along
    the unit axis ``toward`` (one of +-x / +-y)."""
    cx, cy = centre
    tx, ty = toward
    hb, hh = SILK_PIN1_BASE_MM / 2, SILK_PIN1_HEIGHT_MM / 2
    apex = (cx + tx * hh, cy + ty * hh)
    # base corners: back along -toward, spread perpendicular
    bx, by = cx - tx * hh, cy - ty * hh
    px, py = -ty, tx
    return [apex, (bx + px * hb, by + py * hb), (bx - px * hb, by - py * hb)]


def _pts_box(pts: Iterable[Pt], grow: float = 0.0) -> Box:
    xs, ys = zip(*pts, strict=True)
    return (min(xs) - grow, min(ys) - grow, max(xs) + grow, max(ys) + grow)


def silk_pin1_triangle(pads: Sequence[tuple[str, Box]],
                       keep_in: Box | None = None,
                       body: Box | None = None,
                       obstacles: Sequence[Box] = ()) -> list[Pt] | None:
    """A filled silk triangle marking pin 1, or None when no pin-1 pad exists
    or no candidate clears every pad.

    ``pads`` is ``[(number, copper bbox), ...]``. The triangle sits just beyond
    pin 1's pad at the END of its row (above a pin 1 whose row runs along y —
    SOIC, QFN, DIP — beside one whose row runs along x — SOT-23, TO-92, a 1xN
    header), apex toward the pad; then the other axis; then the outward
    diagonal; each also slid up to 0.5 mm inward along the row. A candidate
    must keep :data:`SILK_PAD_CLEARANCE_MM` from every pad's copper (stroke
    included), and from each ``obstacles`` box — the unnumbered mount tabs and
    holes, which are no pin but still copper / a hole (SR-2694). Among those,
    a mark clear of the ``body`` box (still readable once the part is placed,
    KLC F5.3) wins, then one inside ``keep_in`` (the courtyard, so it cannot
    collide with the reference text outside it), then candidate order.
    """
    boxes = {str(n): b for n, b in reversed(list(pads))}
    num1 = next((n for n in PIN1_NUMBERS if n in boxes), None)
    if num1 is None:
        return None
    b1 = boxes[num1]
    p1 = body_centre(b1)
    sx = -1.0 if p1[0] < 1e-9 else 1.0      # outward from the origin
    sy = -1.0 if p1[1] < 1e-9 else 1.0
    # Row direction: the nearest other pad.
    others = [body_centre(b) for n, b in pads if str(n) != num1]
    row_along_y = True
    if others:
        nx, ny = min(others, key=lambda q: (q[0] - p1[0]) ** 2 + (q[1] - p1[1]) ** 2)
        row_along_y = abs(ny - p1[1]) >= abs(nx - p1[0])
    stroke = SILK_STROKE_MM / 2
    reach = SILK_PAD_CLEARANCE_MM + SILK_PIN1_HEIGHT_MM / 2 + stroke + 0.01
    edge_x = b1[0] if sx < 0 else b1[2]
    edge_y = b1[1] if sy < 0 else b1[3]
    beyond_y = ((p1[0], edge_y + sy * reach), (0.0, -sy), (-sx, 0.0))
    beyond_x = ((edge_x + sx * reach, p1[1]), (-sx, 0.0), (0.0, -sy))
    diag = ((edge_x + sx * reach, edge_y + sy * reach),
            (-sx, 0.0) if row_along_y else (0.0, -sy), (0.0, 0.0))
    order = (beyond_y, beyond_x) if row_along_y else (beyond_x, beyond_y)
    cands = [_triangle((cx + slide[0] * k, cy + slide[1] * k), toward)
             for (cx, cy), toward, slide in (*order, diag)
             for k in (0.0, 0.25, 0.5)]
    keep_off = [b for _, b in pads] + list(obstacles)
    clear = [t for t in cands
             if all(_gap(_pts_box(t, stroke), b) >= SILK_PAD_CLEARANCE_MM - 1e-9
                    for b in keep_off)]
    if not clear:
        return None

    def rank(t: list[Pt]) -> tuple[bool, bool]:
        tb = _pts_box(t, stroke)
        under_body = body is not None and _gap(tb, body) <= 0.0
        outside = keep_in is not None and not (
            tb[0] >= keep_in[0] and tb[1] >= keep_in[1]
            and tb[2] <= keep_in[2] and tb[3] <= keep_in[3])
        return (under_body, outside)
    return min(clear, key=rank)      # stable: candidate order breaks ties


# --- KicadModTree adapter (the parametric generators) -----------------------


def _kmt_pads(fp, *, numbered_only: bool = True) -> list[tuple[str, Box]]:
    """``[(number, copper bbox)]`` of every numbered pad in a KicadModTree
    footprint (an NPTH / unnumbered hole is no pin). ``numbered_only=False``
    keeps the unnumbered ones too — mount tabs and holes still need courtyard."""
    from KicadModTree import Pad
    out: list[tuple[str, Box]] = []
    for node in fp.serialize():
        if not isinstance(node, Pad) or (numbered_only and str(node.number) == ""):
            continue
        at = node.getRealPosition(node.at)
        hx, hy = node.size.x / 2, node.size.y / 2
        rot = float(getattr(node, "rotation", 0) or 0) % 180
        if abs(rot - 90) < 1e-6:
            hx, hy = hy, hx
        box = [at.x - hx, at.y - hy, at.x + hx, at.y + hy]
        for prim in getattr(node, "primitives", None) or ():
            for p in getattr(prim, "nodes", ()):
                box[0] = min(box[0], at.x + p.x)
                box[1] = min(box[1], at.y + p.y)
                box[2] = max(box[2], at.x + p.x)
                box[3] = max(box[3], at.y + p.y)
        out.append((str(node.number), tuple(box)))
    return out


def _crtyd_box(fp) -> Box | None:
    """The F.CrtYd extent already drawn on ``fp``, if any."""
    from KicadModTree import Line
    pts = [(q.x, q.y) for n in fp.serialize()
           if isinstance(n, Line) and getattr(n, "layer", None) == "F.CrtYd"
           for q in (n.getRealPosition(n.start_pos), n.getRealPosition(n.end_pos))]
    return _pts_box(pts) if pts else None


def _has_silk_art(fp) -> bool:
    from KicadModTree import Text
    return any(getattr(n, "layer", None) == "F.SilkS" and not isinstance(n, Text)
               for n in fp.serialize())


def courtyard_box(fp, body: Box, clearance: float) -> Box:
    """KLC F5.3: the courtyard encloses every pad (numbered or not) and the
    Fab body, plus ``clearance`` — union(pad copper, body) grown (SR-2694)."""
    boxes = [b for _, b in _kmt_pads(fp, numbered_only=False)] + [body]
    return (min(b[0] for b in boxes) - clearance, min(b[1] for b in boxes) - clearance,
            max(b[2] for b in boxes) + clearance, max(b[3] for b in boxes) + clearance)


def wants_pin1_mark(n_pads: int, polarized: bool | None) -> bool:
    """Whether a part of ``n_pads`` numbered pads gets the pin-1 chamfer and
    silk mark. ``polarized=None`` decides by pad count (3+); ``True`` marks a
    2-pad part too — pad count cannot tell a 2-pin connector from a resistor,
    so the caller says so (SR-2694); ``False`` never marks."""
    if polarized is None:
        return n_pads >= 3
    return polarized and n_pads >= 2


def decorate_footprint(fp, body: Box, *, cathode_xy: Pt | None = None,
                       silk_mark: bool = True,
                       polarized: bool | None = None,
                       keep_in: Box | None = None,
                       pin1_xy: Pt | None = None,
                       silk_outline: bool = False) -> list[Pt] | None:
    """Draw the Fab body of a generated footprint per KLC F5.2 — a pin-1
    chamfered outline on a marked part (:func:`wants_pin1_mark`), a plain box
    otherwise, a cathode bar when ``cathode_xy`` is given, and a
    ``${REFERENCE}`` text — plus a silk pin-1 triangle on a marked part that
    has no silk art of its own.

    ``keep_in`` is the courtyard the triangle should prefer to stay inside;
    by default the F.CrtYd already drawn on ``fp``. A caller that draws its
    courtyard afterwards passes it, and grows it over the returned triangle
    (SR-2750). Returns the triangle's points, or None when none was drawn.

    ``pin1_xy`` is where pin 1 sits when no pad carries that number (a BGA
    with ball A1 depopulated).

    ``silk_outline`` also draws the body on silk, cut clear of the pads and of the
    triangle (#573). Off by default: a connector draws its own.

    Call it after the pads are appended (it reads them)."""
    from KicadModTree import Line, Polygon, PolygoneLine, RectLine, Text
    pads = _kmt_pads(fp)
    p1 = pin1_pad([(n, body_centre(b)) for n, b in pads]) or pin1_xy
    marked = p1 is not None and wants_pin1_mark(len(pads), polarized)
    x0, y0, x1, y1 = body
    if marked:
        pts = chamfered_outline(body, pad1_corner(p1, body))
        fp.append(PolygoneLine(polygone=[list(p) for p in (*pts, pts[0])],
                               layer="F.Fab", width=FAB_STROKE_MM))
    else:
        fp.append(RectLine(start=[x0, y0], end=[x1, y1],
                           layer="F.Fab", width=FAB_STROKE_MM))
    if cathode_xy is not None:
        s, e = cathode_bar(body, cathode_xy)
        fp.append(Line(start=list(s), end=list(e), layer="F.Fab",
                       width=FAB_STROKE_MM))
    size = fab_text_size(body)
    fp.append(Text(type="user", text="${REFERENCE}", at=list(body_centre(body)),
                   rotation=fab_text_local_angle(body), layer="F.Fab",
                   size=[size, size], thickness=fab_text_thickness(size)))
    holes = [b for n, b in _kmt_pads(fp, numbered_only=False) if n == ""]
    tri = None
    if silk_mark and marked and not _has_silk_art(fp):
        tri = silk_pin1_triangle(pads, keep_in or _crtyd_box(fp), body, holes)
    if silk_outline:
        from silkroute.parts.footprints.silk_art import body_outline, draw_silk
        mark = [_pts_box(tri)] if tri else []
        draw_silk(fp, body_outline(body, [*(b for _, b in pads), *holes, *mark]))
    if tri is not None:
        fp.append(Polygon(nodes=[list(p) for p in tri], layer="F.SilkS",
                          width=SILK_STROKE_MM))
    return tri


def grow_over_silk(crt: Box, silk: Sequence[Pt] | None, clearance: float) -> Box:
    """``crt`` grown to enclose the ``silk`` mark (stroke included) by
    ``clearance`` — KLC F5.3 lets the courtyard enclose silk. A connector body
    leaves the pin-1 triangle no room inside a pad/body courtyard, so it sits
    beyond the body and the courtyard grows over it rather than leaving it
    outside, under the value text (SR-2750)."""
    if not silk:
        return crt
    tb = _pts_box(silk, SILK_STROKE_MM / 2)
    return (min(crt[0], tb[0] - clearance), min(crt[1], tb[1] - clearance),
            max(crt[2], tb[2] + clearance), max(crt[3], tb[3] + clearance))


__all__ = [
    "FAB_STROKE_MM", "FAB_TEXT_MAX_MM", "FAB_TEXT_MIN_MM",
    "FAB_TEXT_THICKNESS_RATIO", "PIN1_NUMBERS", "SILK_PAD_CLEARANCE_MM",
    "body_centre", "cathode_bar", "chamfered_outline", "courtyard_box",
    "decorate_footprint",
    "fab_text_local_angle", "fab_text_size", "fab_text_thickness",
    "grow_over_silk", "pad1_corner", "pin1_chamfer_mm", "pin1_pad",
    "silk_pin1_triangle",
    "wants_pin1_mark",
]
