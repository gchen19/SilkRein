"""Per-rotation bbox geometry for label and power-symbol items.

The schematic emitter has three independent consumers of rendered-
footprint bboxes for label-class and power-symbol items:

1. :mod:`annotation_collisions` — the post-emit resolver tries
   rotation candidates to find a placement that clears its
   neighbors.
2. :mod:`obstacle_pool_parser` — round-trip parser that walks an
   emitted ``.kicad_sch`` and builds an :class:`ObstaclePool` from
   it; needs to know each item's footprint at the rotation it was
   emitted with.
3. :mod:`trace_solver.cluster_optimizer` — the within-cluster
   placement optimizer predicts label footprints at candidate
   part positions so label crowding factors into its score.

Before this module the three consumers all imported underscored
private helpers out of :mod:`annotation_collisions`. Pulling them
here turns the private API into a tested public one and slims the
resolver module by ~210 lines.

Pure functions — no I/O, no module-level mutable state.
"""
from __future__ import annotations

from typing import Optional

from .geometry import rotate_2d
from .text_layout import annotation_text_bbox

# ----------------------------------------------------------------
# Oriented text bbox — the ONE geometry the obstacle-pool parser uses
# for property (Reference/Value) and free ``(text …)`` blocks.
# ----------------------------------------------------------------


def oriented_text_bbox(
    anchor: tuple[float, float],
    *,
    text_w: float,
    perp_up: float,
    perp_down: float,
    rotation_deg: float,
    justify_h: str = "left",
    justify_v: str = "center",
    mirror: bool = False,
    pad: float = 0.0,
) -> tuple[float, float, float, float]:
    """Axis-aligned world bbox for a single-line text block KiCad renders.

    KiCad anchors ``(text …)`` / property text at ``anchor`` and keeps the
    glyphs *upright-readable*; the ``(at … rot)`` only chooses the reading
    direction (0/180 → horizontal, 90/270 → vertical reading bottom-to-top),
    and the ``justify`` field chooses which side of the anchor the glyphs
    occupy:

    Reading axis (the text-width ``text_w`` axis):
      * ``justify_h="left"``   → glyphs grow in the +reading direction
      * ``justify_h="right"``  → glyphs grow in the -reading direction
      * ``justify_h="center"`` → glyphs straddle the anchor

    where the +reading direction in WORLD coords is:
      * rot 0   → +X        rot 180 → -X
      * rot 90  → -Y (up)   rot 270 → +Y (down)

    ``mirror`` (KiCad ``(justify … mirror)`` on a mirrored symbol) flips the
    reading direction, swapping the left/right occupancy side.

    Perpendicular axis (cap/descender or center band) is given by
    ``perp_up`` (extent toward the glyph top) and ``perp_down`` (toward the
    bottom). The caller picks center (``perp_up==perp_down``) or baseline
    (``perp_up`` cap-height, ``perp_down`` descender). ``justify_v`` shifts
    which side of the anchor that band sits on:
      * ``"center"`` → band straddles the anchor (default)
      * ``"top"``    → anchor at glyph top, band extends toward bottom
      * ``"bottom"`` → anchor at glyph bottom, band extends toward top

    ``pad`` inflates every side uniformly (the small KiCad pixel-snap pad).

    Returns ``(x0, y0, x1, y1)`` sorted.
    """
    ax, ay = anchor
    # --- reading-axis occupancy in a local frame where +u is the reading
    # direction at rot 0 (i.e. world +X). lo/hi = extent toward -u / +u.
    if justify_h == "right":
        u_lo, u_hi = text_w, 0.0
    elif justify_h == "center":
        u_lo, u_hi = text_w / 2.0, text_w / 2.0
    else:  # left (default)
        u_lo, u_hi = 0.0, text_w
    if mirror:
        u_lo, u_hi = u_hi, u_lo
    # --- perpendicular-axis occupancy, measured in the rot-0 SCREEN frame
    # where ``perp_top`` is the extent toward the glyph TOP (-y) and
    # ``perp_bot`` toward the bottom (+y).
    if justify_v == "top":
        # anchor sits at the glyph TOP → whole band extends downward (+y)
        perp_top, perp_bot = 0.0, (perp_up + perp_down)
    elif justify_v == "bottom":
        # anchor sits at the glyph BOTTOM → whole band extends upward (-y)
        perp_top, perp_bot = (perp_up + perp_down), 0.0
    else:  # center
        perp_top, perp_bot = perp_up, perp_down
    # Corners in a rot-0 SCREEN-local frame: +x is the reading direction
    # (world +X at rot 0) and glyph-TOP is toward -y (KiCad world Y grows
    # DOWN). ``rotate_2d`` already maps a rot-0 screen vector to the world
    # vector at ``rotation_deg`` (it bakes in KiCad's Y-down CCW
    # convention), so we rotate these directly — no extra Y-flip.
    corners_local = [
        (-u_lo, -perp_top), (u_hi, -perp_top),
        (-u_lo, perp_bot),  (u_hi, perp_bot),
    ]
    xs: list[float] = []
    ys: list[float] = []
    for lx, ly in corners_local:
        rx, ry = rotate_2d(lx, ly, rotation_deg)
        xs.append(ax + rx)
        ys.append(ay + ry)
    x0, x1 = min(xs), max(xs)
    y0, y1 = min(ys), max(ys)
    return (x0 - pad, y0 - pad, x1 + pad, y1 + pad)


# ----------------------------------------------------------------
# SR-1742 — a SYMBOL FIELD's justification is transformed by its symbol.
# ----------------------------------------------------------------


def symbol_field_justify_flipped(
    *, field_angle: float, symbol_rot: float, symbol_mirror: str | None = None,
) -> bool:
    """True when KiCad draws a symbol field's horizontal justification REVERSED.

    KiCad lays a Reference/Value field out in the symbol's LOCAL frame — at the
    field's own ``(at … angle)`` with its declared ``(justify left|right)`` —
    and then pushes that box through the symbol's transform. The glyphs are
    always drawn upright (reading left-to-right, or bottom-to-top), so whenever
    the transform maps the local reading direction onto the NEGATIVE of the
    upright one, the text runs the other way from its anchor: a field declared
    ``(justify left)`` ends at its anchor instead of starting there.

    MEASURED with ``kicad-cli sch export svg`` (the stroked glyph paths are the
    ink) over ``Device:R`` × symbol rot {0, 90, 180, 270} × mirror {none, x, y}
    × field angle {0, 90} × justify {left, right, none} — 72 fields, and the
    rule below reproduces all 72 (``tests/test_1742_symbol_field_justify.py``):

    * ``(field_angle + symbol_rot) % 360`` in {180, 270} flips it — this is the
      rotation term; 0/90 read as declared;
    * ``(mirror y)`` flips it again when the drawn text is horizontal,
      ``(mirror x)`` when it is vertical (the SR-1288 rule), XORed with the above.

    ``justify`` absent (centred) is unaffected by construction. Free
    ``(text …)`` does NOT follow this rule — it has no parent transform, and
    measured at 180/270 it reads exactly as at 0/90 with the declared justify.

    Non-orthogonal angles are treated by their rounded value; the emitter only
    writes multiples of 90.
    """
    eff = (round(field_angle) + round(symbol_rot)) % 360
    flipped = eff in (180, 270)
    horizontal = eff % 180 == 0
    if (symbol_mirror == "y" and horizontal) or (
            symbol_mirror == "x" and not horizontal):
        flipped = not flipped
    return flipped


def symbol_field_justify(
    justify: str, *, field_angle: float, symbol_rot: float,
    symbol_mirror: str | None = None,
) -> str:
    """The ``(justify …)`` tokens to WRITE so KiCad DRAWS ``justify``.

    ``justify`` is the caller's intent in the upright world frame — ``left``
    means the glyphs start at the anchor and run along the upright reading
    direction (+X, or up for vertical text). Where
    :func:`symbol_field_justify_flipped` holds, ``left`` and ``right`` swap;
    every other token (``top``/``bottom``/``mirror``) passes through. The swap
    is an involution, so the same call maps a token READ from a file back to
    the side KiCad draws it on.
    """
    if not justify or not symbol_field_justify_flipped(
            field_angle=field_angle, symbol_rot=symbol_rot,
            symbol_mirror=symbol_mirror):
        return justify
    swap = {"left": "right", "right": "left"}
    return " ".join(swap.get(t, t) for t in str(justify).split())


def emitted_field_justify(
    justify: str, *, field_angle: float, symbol_rot: float,
    symbol_mirror: str | None = None,
) -> str:
    """The token ``emit_part_symbol`` WRITES for a Reference/Value field.

    Every caller's ``justify`` is a HORIZONTAL-text intent: the sch_gd
    annotation placer, the SR-656 ship repair and ``property_offsets`` all model
    the caption as an unrotated box. So where the field is drawn horizontal —
    every field of the ship frame (``horizontal_fields``), and every 0°/180°
    part in any frame — the token is translated
    (:func:`symbol_field_justify`) so KiCad draws exactly that box.

    A field drawn VERTICAL (a 90°/270° part's field at angle 0: the sch_gd
    score frame, and the legacy emitter) has no horizontal intent to honour,
    and keeps its token verbatim. That keeps the score frame's vertical
    captions — a frame no user receives, which the ship frame counter-rotates
    to horizontal — exactly where they were before SR-1742, instead of trading
    one never-shipped phantom for another and moving every refine decision
    that reads it. Measured over the 101 corpus goldens: translating vertical
    fields as well changed PLACEMENT (not just field tokens) on 18 fixtures;
    horizontal-only changes it on 7, each one a 180° or mirrored part whose
    score-frame field is the shipped field.
    """
    if (round(field_angle) + round(symbol_rot)) % 180 != 0:
        return justify
    return symbol_field_justify(
        justify, field_angle=field_angle, symbol_rot=symbol_rot,
        symbol_mirror=symbol_mirror)


# Faithful rendered-glyph metrics, in FONT-SIZE units, measured from kicad-cli
# output (DPI 400, stroke font) on 2026-06-19 for the FREE_TEXT overlay:
#   width    = n_chars * font * 0.914   (per-char advance)
#   side     = ~0.26 font of left/right bearing
#   perp band per vertical-justify (cap toward glyph-top = -, descender = +),
#     as the union of rot-0 and rot-90 measurements + a small margin:
#       default/center: [-0.89,+0.26] / [-0.69,+0.46]  -> [-0.95, +0.52]
#       bottom:         [-1.59,-0.44] / [-1.39,-0.24]  -> [-1.65, -0.18]
#       top:            [-0.19,+0.96] / [-0.04,+1.11]  -> [-0.25, +1.17]
_GLYPH_W_RATIO = 0.92          # >= measured 0.914 so the box covers
_GLYPH_SIDE = 0.6              # side bearing + reading-end margin (rot-90 side
                              # bearing runs ~0.6 font; covers both reading ends)
_GLYPH_PERP = {
    "top": (-0.25, 1.17),
    "bottom": (-1.65, -0.18),
}                              # default (center / unset) handled below
_GLYPH_PERP_DEFAULT = (-0.95, 0.52)


def faithful_text_bbox(
    anchor: tuple[float, float], *, n_chars: int, font_mm: float,
    rotation_deg: float, justify_h: str = "left", justify_v: str = "center",
    mirror: bool = False,
) -> tuple[float, float, float, float]:
    """Axis-aligned world bbox that wraps the glyphs KiCad ACTUALLY renders.

    Unlike :func:`oriented_text_bbox` (a perceptual keepout the scorer is
    calibrated on — deliberately narrower than the glyph and rotated by the
    literal angle), this reproduces the real rendered extent: true per-char
    width, cap/descender band, and the upright collapse KiCad applies (text at
    180 renders like 0, 270 like 90). For the debug OVERLAY only.
    """
    rot = 0 if int(round(rotation_deg)) % 180 == 0 else 90
    n = max(n_chars, 1)
    w = n * _GLYPH_W_RATIO
    if justify_h == "right":
        r_lo, r_hi = -(w + _GLYPH_SIDE), _GLYPH_SIDE
    elif justify_h == "center":
        r_lo, r_hi = -(w / 2 + _GLYPH_SIDE), (w / 2 + _GLYPH_SIDE)
    else:
        r_lo, r_hi = -_GLYPH_SIDE, w + _GLYPH_SIDE
    if mirror:
        r_lo, r_hi = -r_hi, -r_lo
    p_lo, p_hi = _GLYPH_PERP.get(justify_v, _GLYPH_PERP_DEFAULT)
    ax, ay = anchor
    xs: list[float] = []
    ys: list[float] = []
    # local frame: reading along +x, glyph-top toward -y; scale to mm, rotate.
    for lx, ly in ((r_lo, p_lo), (r_hi, p_lo), (r_lo, p_hi), (r_hi, p_hi)):
        dx, dy = rotate_2d(lx * font_mm, ly * font_mm, rot)
        xs.append(ax + dx)
        ys.append(ay + dy)
    return (min(xs), min(ys), max(xs), max(ys))


# Drawn-glyph INK metrics, in FONT-SIZE units. Same measurement family as
# ``faithful_text_bbox`` above, used for the opposite purpose: that box is an
# OVERLAY meant to wrap the glyphs from outside (so it carries deliberate
# coverage margins — 0.6 font of side bearing, a perp band unioned over both
# reading axes), this band is meant to sit INSIDE them, so a rule that asks
# "does this wire touch the text" reads ink instead of keepout (SR-1705, SR-1802).
#
# Re-confirmed on SR-1802's SVG-ink census — 48 wire × caption findings on the 101
# routine goldens, oracle ``kicad-cli sch export svg``, data in
# ``design/data/sch_gd_1802/`` — which measured, per finding, where the drawn
# ink sits inside the scored keepout box of a 1.27 mm symbol field:
#   leading side bearing 0.293-0.414 mm  = 0.231-0.326 font (the 0.26 above)
#   cap band above the field anchor      = 0.544-0.591 font
#   descender band below it              = 0.456 font
# The band is INTERSECTED with the keepout by every caller, so rounding these
# outward can never make it escape the box.
GLYPH_INK_ADVANCE = 0.914      # per-char advance (measured; 0.92 above rounds up)
GLYPH_INK_BEARING = 0.26       # blank margin at each reading end
GLYPH_INK_PERP_UP = 0.60       # toward the glyph top, from the anchor
GLYPH_INK_PERP_DOWN = 0.46     # toward the descender


def glyph_ink_bbox(
    anchor: tuple[float, float], *, n_chars: int, font_mm: float,
    rotation_deg: float, justify_h: str = "left", justify_v: str = "center",
    mirror: bool = False,
) -> tuple[float, float, float, float]:
    """Axis-aligned world band the GLYPHS of a single-line field actually ink.

    Built through :func:`oriented_text_bbox` — the very function that produces
    the keepout box this band must sit inside — so justification and mirroring
    are resolved in exactly one place and the two boxes cannot drift into
    different frames. (``faithful_text_bbox`` is not reusable for this: it wraps
    the glyphs from OUTSIDE, 0.6 font of margin at each reading end where the
    real bearing is 0.26, so a wire in the side bearing stays inside it.) The
    advance box ``n·0.914·font`` is then inset by one side bearing at each
    reading end.

    Calibrated on SYMBOL FIELDS (Reference/Value), whose band KiCad centres on
    the anchor; a plain ``(text …)`` block baselines instead and is deliberately
    not claimed here.

    The rotation is collapsed to 0/90 and the mirror term flipped at 180/270 —
    SR-1742's upright collapse. The keepout box can rotate its literal angle
    because its perpendicular band is SYMMETRIC; an ink band is not (cap 0.60
    font, descender 0.46), and rotating 180 would put the descender above the
    cap line. Measured on instrumentation_amp's ``(at … 180)`` Value: the
    collapsed band contains the drawn ink, the literal one misses its top by
    0.11 mm.
    """
    n = max(n_chars, 1)
    side = GLYPH_INK_BEARING * font_mm
    rot = 0 if round(rotation_deg) % 180 == 0 else 90
    if round(rotation_deg) % 360 in (180, 270):
        mirror = not mirror
    x0, y0, x1, y1 = oriented_text_bbox(
        anchor,
        text_w=n * GLYPH_INK_ADVANCE * font_mm,
        perp_up=GLYPH_INK_PERP_UP * font_mm,
        perp_down=GLYPH_INK_PERP_DOWN * font_mm,
        rotation_deg=rot,
        justify_h=justify_h, justify_v=justify_v, mirror=mirror,
    )
    # The reading axis in WORLD coords: X at 0/180, Y at 90/270 — the same
    # mapping ``oriented_text_bbox`` applied via ``rotate_2d``.
    if rot == 0:
        x0, x1 = x0 + side, x1 - side
    else:
        y0, y1 = y0 + side, y1 - side
    # A 1-char field at a large bearing can invert; collapse to its midline
    # rather than returning a negative box (which would read as "no ink").
    if x1 < x0:
        x0 = x1 = (x0 + x1) / 2.0
    if y1 < y0:
        y0 = y1 = (y0 + y1) / 2.0
    return (x0, y0, x1, y1)


def field_glyph_band(
    keepout: tuple[float, float, float, float],
    anchor: tuple[float, float], **kw,
) -> tuple[float, float, float, float] | None:
    """SR-1802: the drawn-glyph band of a symbol field, clipped to its keepout.

    The field's scored ``bbox`` is a padded KEEPOUT — the glyphs KiCad draws sit
    a side bearing inside its leading edge and inside the cap/descender band, so
    a rule asking "does this wire touch the text" must read the band and not the
    box (SR-1705). Clipping makes it a SUBSET by construction whatever the field's
    char widths do (the box models a char as 0.85 font, the real advance is
    0.914, so a long field's raw band overhangs the trailing end), which is what
    lets an ink-reading containment test only ever drop a finding.

    ``None`` when the clip degenerates, meaning "no tighter band known" — the
    consumer falls back to the bbox.
    """
    band = glyph_ink_bbox(anchor, **kw)
    clipped = (max(band[0], keepout[0]), max(band[1], keepout[1]),
               min(band[2], keepout[2]), min(band[3], keepout[3]))
    if clipped[2] <= clipped[0] or clipped[3] <= clipped[1]:
        return None
    return clipped


# ----------------------------------------------------------------
# Module constants — geometry tuned against KiCad-cli rendered output.
# ----------------------------------------------------------------


# PWR_FLAG glyph from the stock KiCad ``power:PWR_FLAG`` lib_symbol:
# pin at (0, 0), short stem up to (0, 1.27), diamond corners at
# (0, 1.27), (-1.016, 1.905), (0, 2.54), (1.016, 1.905). The glyph is
# DIRECTIONAL — at rot=0 the diamond is OFFSET above the anchor by
# 1.27 to 2.54 mm (lib coords; Y-flip puts it UP in screen). Adds
# +0.5 mm clearance on each side so the bbox enforces a small
# keep-out margin against neighbouring symbols (the bare diamond
# extent would be 2.54/2.03; the bbox is 3.04/3.03).
PWR_FLAG_ALONG_MM = 3.04
PWR_FLAG_LATERAL_MM = 3.03

# Hexagonal-arrow tag length for global_label / hier_label graphics
# along the rotation direction. Sandbox-measured on solar_charger
# +3V0 (4 chars at font=1.27): total rendered width 9.82 mm, so
# chevron overhead = 9.82 - 4*1.27*0.85 = 5.5 mm. Use 5.0 as a slight
# under-approximation; longer labels (11+ chars) slightly overshoot
# but the safety side is correct.
GLOBAL_LABEL_ARROW_LENGTH_MM = 5.0

# Hex-arrow lateral extent (perpendicular to rotation direction).
# KiCad's hex shape is ~2.5 mm tall regardless of font size. Wider
# than the text height (1.27 mm) so adjacent vertical labels at 5.08
# mm spacing register as touching — matching what the eye sees.
GLOBAL_LABEL_LATERAL_MM = 2.54

# Buffer past the anchor on the connection side (opposite the text
# rotation direction). Stops labels from sitting visually adjacent to
# a body's pin_text without registering an overlap; the resolver
# shifts further until pin_text fully clears. One grid unit so the
# resolver's 1.27/2.54/3.81 ... shift candidates always have a
# meaningful step to chase.
LABEL_CONNECTION_PAD_MM = 2.54


def label_glyph_metrics(net: str, hex_nets=()) -> tuple:
    """``(arrow_length_mm, lateral_mm)`` for ``net``'s label glyph.

    SR-1293. One rule, one place: three separate "scorer-faithful" bbox helpers
    (``sch_gd._util.plain_label_bbox``, ``layer1_geometry.wire_label._label_bbox``,
    ``layer1_geometry.port_label._port_label_bbox``) each hardcoded
    ``arrow_length_mm=0.0``, so every label was sized as a PLAIN label — while
    ``serialize`` went on to emit some of them as ``global_label``. The extra
    width then landed on whatever was next to it.

    ``hex_nets`` is the set of nets this emit will promote (``global_nets`` ∪
    ``hierarchical_nets``, carried as ``Geometry.hex_label_nets``). A net in it
    is drawn with KiCad's hex chevron and must be sized with one; everything
    else keeps the plain geometry, so an empty set is byte-identical.

    The two constants stay as they are, deliberately. Measured off ``kicad-cli
    sch export svg`` the real chevron is 3.353 mm flat, not the 5.0 the constant
    names — but the constant is paired with a text-width model
    (``0.85 * n * font``) that UNDER-measures KiCad's ink, and the pair is
    conservative in all ten sampled net names (model total exceeds the rendered
    glyph by 0.255-1.658 mm). For a keepout, wide is the safe side; "correcting"
    the arrow to 3.353 alone would make the box narrower than the ink it is
    meant to defend. See SR-1293 for the per-net table.
    """
    if net in hex_nets:
        return GLOBAL_LABEL_ARROW_LENGTH_MM, GLOBAL_LABEL_LATERAL_MM
    return 0.0, None


# Rail-net dispatch: net names that render as up-arrow rail glyphs
# (body extends -Y at rot=0). Everything else falls back to GND-style
# (body extends +Y at rot=0). Exposed for tests and the parser.
RAIL_NET_NAMES: frozenset[str] = frozenset({
    "VCC", "VDD", "VEE", "VSS_RAIL", "VBAT", "VBUS", "VSYS",
    "AVDD", "DVDD", "IOVDD", "VDDA", "VDDIO", "VAA",
})


def is_rail_net(net_name: str) -> bool:
    """Return True iff this power-net name renders as a rail glyph
    (up-arrow at rot=0, body extending UP). Rail names start with
    ``+`` or appear in :data:`RAIL_NET_NAMES`. Everything else uses
    GND-style geometry (triangle pointing DOWN at rot=0).

    ⚠ NAME-based heuristic — only a fallback. When the actual ``power:*``
    lib_id is known, use :func:`is_rail_glyph` instead: for the 11
    :data:`RAIL_NET_NAMES` members that ``power_symbols.POWER_SYMBOLS``
    does not know (``VBAT``/``VBUS``/``AVDD``/…), this says "rail" while
    the emitter's fallback draws a GND-style glyph on the OPPOSITE side
    of the anchor (SR-412)."""
    if net_name.startswith("+"):
        return True
    return net_name.upper() in RAIL_NET_NAMES


def is_rail_glyph(lib_id: str) -> bool:
    """Extent direction of the power glyph ACTUALLY drawn (SR-412): True iff
    ``lib_id`` renders as an arrow (body extends −Y at rot 0); False for the
    GND-triangle / earth family (body extends +Y at rot 0).

    This is the single source the geometry path must use whenever the chosen
    lib_id is known — deciding direction from :func:`is_rail_net` while the
    glyph comes from ``power_symbol_for`` reserved keepout on the WRONG side
    of the anchor for every net name the two tables disagree on (SR-412: the
    ``RAIL_NET_NAMES`` ∖ ``POWER_SYMBOLS`` set, which falls back to a
    ``power:GND`` triangle).

    GND-style = the symbol name contains ``GND`` (``GND``, ``AGND``,
    ``GNDA``, ``GNDREF``, ``GNDPWR``, …) or is an earth variant.
    ``power:PWR_FLAG`` is not dispatched here — the bbox function handles it
    in its own branch before direction matters.

    A NEGATIVE rail is an arrow too (SR-2450). KiCad 10's stock ``-5V`` /
    ``-12V`` / ``-BATT`` / … draw their (closed) arrowhead toward lib +Y,
    exactly like ``+5V`` — UP at rot 0 — and ``VSS`` / ``VEE`` / ``VSSA``
    are the same open up-arrow as ``VCC``. This used to class a
    ``-``-prefixed name GND-side, so a ``-12V`` glyph reserved its keep-out
    and its Value text BELOW the anchor while KiCad drew the arrow ABOVE it;
    the rotation pick, reading the same table, emitted rot 0 on a pin facing
    down and the arrow was drawn back up the pin's own wire. A negative rail
    that should hang below its pin is now emitted at rot 180, which is where
    ``rotation_for_outward`` puts any arrow on a down-facing pin.
    ``tests/test_negative_rail_glyph_side_2450.py`` holds every stock glyph's
    drawn ink to this table at all four rotations."""
    name = lib_id.rsplit(":", 1)[-1].upper()
    return not ("GND" in name or "EARTH" in name)


# ----------------------------------------------------------------
# Glyph extent direction + Value text anchor (SR-2230: ONE geometry)
# ----------------------------------------------------------------
# Screen-space (Y down) unit vector the glyph BODY extends along from its
# anchor, per emit rotation — the direction :func:`bboxes_for_power_symbol_rotations`
# grows its box in. Rail (up-arrow) and PWR_FLAG: rot 0 extends UP (−Y).
# GND-triangle family: rot 0 extends DOWN (+Y). Derived from that function's
# tables; the two must never disagree, so they live side by side here.
_RAIL_EXTENT_UNIT: dict[int, tuple[float, float]] = {
    0: (0.0, -1.0), 90: (-1.0, 0.0), 180: (0.0, 1.0), 270: (1.0, 0.0)}
_GND_EXTENT_UNIT: dict[int, tuple[float, float]] = {
    0: (0.0, 1.0), 90: (1.0, 0.0), 180: (0.0, -1.0), 270: (-1.0, 0.0)}

#: Distance from the glyph anchor to the Value text anchor, along the extent.
#: KiCad's own power library puts the Value at 3.556 mm, past the 2.54 mm
#: arrow tip by half the 1.27 mm text height plus ~0.4 mm. The text is drawn
#: CENTRED on this point and turns with the glyph, so the clearance along the
#: extent is offset − text_h/2 at every rotation; at the 3.0 SR-2230 shipped,
#: the arrowhead ran through the name (SR-2310, blind judges 13–5 against it).
#: The text box (3.556 ± 0.64 mm) lies inside the modelled ``along`` extent
#: (body 4.0 + text 1.27).
POWER_VALUE_OFFSET_MM = 3.556


def power_glyph_extent_unit(net_name: str, rotation_deg: int, *, lib_id: str = "",
                            ) -> tuple[float, float]:
    """Unit vector the power glyph drawn for ``net_name`` extends along from
    its anchor at ``rotation_deg`` — screen coords, Y down. Dispatches on the
    lib ACTUALLY drawn when the caller names it (SR-412), else the net name."""
    if lib_id.endswith("PWR_FLAG"):
        table = _RAIL_EXTENT_UNIT
    else:
        rail = is_rail_glyph(lib_id) if lib_id else is_rail_net(net_name)
        table = _RAIL_EXTENT_UNIT if rail else _GND_EXTENT_UNIT
    return table[int(rotation_deg) % 360]


def power_value_text_anchor(net_name: str, anchor: tuple[float, float], rotation_deg: int,
                            *, lib_id: str = "", offset_mm: float = POWER_VALUE_OFFSET_MM,
                            ) -> tuple[float, float]:
    """Where the emitter anchors a power symbol's Value text: ``offset_mm``
    past the anchor ALONG THE GLYPH'S EXTENT for the emitted rotation, so the
    drawn text lies inside the box :func:`bboxes_for_power_symbol_rotations`
    reserves for it. Before SR-2230 the emitter used the PIN's outward vector
    instead, which agrees with the extent only when the rotation was chosen
    to match it: on a lateral pin kept at rot 0, or after any pass re-rotated
    the glyph, the net name was drawn 3 mm to the side of the arrow, at the
    anchor's row, where no placer and neither scorer lens modelled any ink —
    43 of the 149 visible rail names across the 101 goldens (SR-2046, SR-2052,
    SR-2036 item 2 are that text under a GND triangle, over a cap, under a
    regulator's value)."""
    ex, ey = power_glyph_extent_unit(net_name, rotation_deg, lib_id=lib_id)
    return (anchor[0] + ex * offset_mm, anchor[1] + ey * offset_mm)


# ----------------------------------------------------------------
# Bbox functions
# ----------------------------------------------------------------


def bboxes_for_label_rotations(
    text: str,
    anchor: tuple[float, float],
    font_size_mm: float,
    *,
    arrow_length_mm: float = 0.0,
    lateral_mm: Optional[float] = None,
    connection_pad_mm: float = 0.0,
    justify: str = "left",
) -> dict[int, tuple[float, float, float, float]]:
    """Render-footprint bboxes for a label-class item at each of 0/90/180/270.

    Every label-class item (plain ``label``, ``global_label``,
    ``hier_label``) anchors its arrow tip at ``anchor`` — the wire
    endpoint — and extends text *away* from the anchor in the
    rotation's direction:

    - 0°    — text extends +X (right)
    - 90°   — text extends -Y (up in world coords; KiCad Y grows downward)
    - 180°  — text extends -X (left)
    - 270°  — text extends +Y (down)

    For global_label / hier_label the visible shape includes a
    hexagonal arrow tag in front of the text, which adds
    ``arrow_length_mm`` to the extent along the rotation direction.
    Plain labels use ``arrow_length_mm=0``.

    ``lateral_mm`` overrides the perpendicular-to-rotation extent
    (the bbox dimension orthogonal to the text-extending direction).
    Defaults to the text height. KiCad's rendered hex-arrow tag is
    ~2.54 mm tall regardless of font, so global/hier labels should
    pass ``lateral_mm=2.54`` — at vertical orientations (rot=90/270)
    the under-approximated text-height value lets adjacent labels at
    5.08 mm spacing slip past the overlap check despite visually
    touching.

    ``connection_pad_mm`` extends the bbox past the anchor on the
    side OPPOSITE the text direction (the "connection side" —
    the side the label's bonded wire enters from). Without this pad,
    a label at rot=180 next to a body whose pin_text bbox sits
    1-2 mm past the anchor goes undetected as a collision; the
    resolver thinks the placement is fine because the strict text
    bbox doesn't quite touch. The pad creates a "no-go" zone in the
    connection direction so the resolver shifts the label further
    away until pin_text actually clears.

    All four return rectangles anchored at the same ``(anchor_x,
    anchor_y)`` corner — only the direction of extent changes. This
    is what lets the resolver swap rotations without moving the
    electrical-bond anchor.
    """
    base = annotation_text_bbox(text, (0.0, 0.0), font_size_mm=font_size_mm)
    w = base[2] - base[0] + arrow_length_mm
    text_h = base[3] - base[1]
    # Global/hier labels render as a hex+text glyph that is SYMMETRIC
    # around the anchor's perpendicular axis (hex chevron tips above and
    # below the wire by the same amount). Plain labels are just text and
    # use the asymmetric baseline split (cap above, descender below).
    # Caller passes ``lateral_mm`` when the perpendicular axis should be
    # treated symmetric; otherwise we fall back to the text baseline.
    is_hex_glyph = lateral_mm is not None
    h = lateral_mm if lateral_mm is not None else text_h
    # connection_pad is a safety zone on the WIRE side of the anchor.
    # For plain labels the anchor sits at the wire-to-text junction and
    # a small wire-side pad helps catch pin_text obstacles within ~1-2mm
    # of the anchor. For global/hier labels the anchor IS the leftmost
    # glyph point (chevron tip), so a wire-side pad just extends the
    # bbox over blank canvas — sandbox-measured on +3V0: bbox extending
    # 2.54mm into the wire area covered a neighboring capacitor body
    # with no actual hex glyph there.
    p = 0.0 if is_hex_glyph else connection_pad_mm
    ax, ay = anchor
    # KiCad collapses rot=180→rot=0 and rot=270→rot=90 for label TEXT
    # rendering (text stays upright; rotation only chooses horizontal
    # vs vertical orientation). The TEXT DIRECTION (which side of the
    # anchor the glyphs occupy) is controlled by the ``justify`` field:
    #
    #     justify=left, rot ∈ {0,180}:  text extends +X
    #     justify=right, rot ∈ {0,180}: text extends -X
    #     justify=left, rot ∈ {90,270}: text extends -Y (up in world)
    #     justify=right, rot ∈ {90,270}:text extends +Y (down in world)
    #
    # Each entry in the returned dict is what KiCad will RENDER for
    # that ``rot``-with-justify pair — sandbox-verified at all 8
    # combinations (rot × justify).
    #
    # Perpendicular axis is ASYMMETRIC around the anchor. KiCad places
    # the anchor at the baseline, with the cap-height extending ~h × 1.0
    # ABOVE the baseline and the descender ~h × 0.2 BELOW. Sandbox
    # pixel-measurement at font 1.27 mm: text Y in (ay - 1.28, ay + 0.24).
    # Using a symmetric ±h/2 bbox under-covers the top of the text by
    # ~h/2 — the visible "bbox sits below the text" artifact at all
    # rotations.
    if is_hex_glyph:
        # Hex+text body is centered on the anchor — chevron extends
        # equally above and below the wire connection. Use ±h/2.
        cap = h / 2.0
        desc = h / 2.0
    else:
        cap = h * 1.0   # cap-height side: text extends UP/LEFT
        desc = h * 0.2  # descender side: text extends DOWN/RIGHT
    if justify == "right":
        # horizontal (0, 180): text extends -X
        # vertical   (90, 270): text extends +Y
        h_box = (ax - w,   ay - cap, ax + p,    ay + desc)
        v_box = (ax - cap, ay - p,   ax + desc, ay + w)
    else:
        # horizontal (0, 180): text extends +X
        # vertical   (90, 270): text extends -Y
        h_box = (ax - p,   ay - cap, ax + w,    ay + desc)
        v_box = (ax - cap, ay - w,   ax + desc, ay + p)
    return {0: h_box, 180: h_box, 90: v_box, 270: v_box}


def bboxes_for_power_symbol_rotations(
    net_name: str,
    anchor: tuple[float, float],
    *,
    font_size_mm: float = 1.27,
    body_length_mm: float = 4.0,
    body_width_mm: float = 2.6,
    lib_id: str = "",
    with_name: bool = True,
) -> dict[int, tuple[float, float, float, float]]:
    """Render-footprint bboxes for a ``(symbol (lib_id "power:…"))`` block.

    The name is taken to turn with the glyph, as ``emit_power_symbol`` writes it by
    default. ``with_name=False`` leaves it out, for a caller that knows where it is drawn.

    Power symbols come in two visual flavors with OPPOSITE extent
    directions at the same nominal rotation:

    - **GND-style** (``GND``, ``AGND``, ``DGND``, ``GNDA``, etc.):
      triangle/chevron points DOWN at rot=0; body extends +Y (down)
      from the anchor.
    - **Rail-style** (``+3V3``, ``+5V``, ``+12V``, ``VCC``, ``VDD``,
      ``VBAT``, etc.): up-arrow points UP at rot=0; body extends -Y
      (up) from the anchor.

    Sandbox-verified by rendering both at rot=0/180 in KiCad-cli and
    overlaying the computed bbox. Earlier code uniformly placed the
    body on the +Y side of the anchor, which was correct for GND but
    placed the rail bbox over blank canvas while the actual rail
    glyph rendered on the *opposite* side.

    The defaults — 4 mm body length, 2.6 mm body width — match the
    stock KiCad rail-symbol graphics within ~0.3 mm.
    """
    ax, ay = anchor
    # PWR_FLAG glyph is offset FROM the anchor along the rotation
    # axis (rot=0 extends UP in screen, same as rail). Half-lateral
    # is the diamond's max half-width.
    if lib_id.endswith("PWR_FLAG"):
        a = PWR_FLAG_ALONG_MM
        hl = PWR_FLAG_LATERAL_MM / 2.0
        return {
            0:   (ax - hl, ay - a,  ax + hl, ay),
            90:  (ax - a,  ay - hl, ax,      ay + hl),
            180: (ax - hl, ay,      ax + hl, ay + a),
            270: (ax,      ay - hl, ax + a,  ay + hl),
        }

    text_base = annotation_text_bbox(net_name, (0.0, 0.0), font_size_mm=font_size_mm)
    text_w = text_base[2] - text_base[0]
    text_h = text_base[3] - text_base[1]
    # At rot=0 the Value text is rendered HORIZONTALLY, so its width
    # contributes to the LATERAL extent (perpendicular to the arrow
    # axis) and its height contributes to the ALONG extent (extending
    # the arrow by ~1.27 mm). The previous swap was caught when text
    # like "+3V3" / "VBUS" / "VCC" overflowed the lateral bbox into a
    # neighbouring body (two_ics_one_passive U1.8 grazing).
    #
    # Phase 4g-followup: ``:GND`` symbols emit with Value hidden (see
    # :func:`emit_power_symbol` — ``hide_value = is_flag or is_gnd``).
    # When the text doesn't render, it shouldn't claim bbox extent.
    # The previous over-padding stacked GND's hidden-text bbox against
    # the visible VCC text bbox on same-column power pins (typical
    # SOIC-8 with VCC at pin 8 / GND at pin 4 → bodies 10.16 mm apart,
    # each claiming 5.524 mm = 0.89 mm cosmetic overlap that surfaced
    # the moment rotation was locked to {0, 180}).
    text_hidden = lib_id.endswith(":GND")
    if text_hidden or not with_name:
        along = body_length_mm
        lateral = body_width_mm
    else:
        along = body_length_mm + text_h
        lateral = max(body_width_mm, text_w)
    half_lat = lateral / 2.0
    # KiCad's ``(at x y rot)`` rotates CCW in lib (Y-up) coords; the
    # Y-flip into world (Y-down) inverts that to CW-in-screen. So a
    # lib body extent ``(0, +2.54)`` (UP in lib = rail symbol up-arrow)
    # at rot=90 lands at world ``(-2.54, 0)`` (LEFT). The GND body's
    # lib extent ``(0, -2.54)`` (DOWN in lib) at rot=90 lands at world
    # ``(+2.54, 0)`` (RIGHT). Earlier dict had the 90/270 entries
    # swapped — sandbox-measured GND at rot=90 renders +X but the
    # bbox claimed -X. Confirmed by pixel-scan of the rendered .png.
    # SR-412: direction comes from the glyph ACTUALLY chosen whenever the caller
    # names it (every production caller does — occupancy/serialize derive it
    # via ``power_symbol_for(net) or "power:GND"``, the parser reads it from
    # the file). The net-name heuristic is only the no-lib_id fallback; using
    # it unconditionally reserved keepout on the wrong side of the anchor for
    # the 11 names where ``is_rail_net`` says rail but the emitted fallback
    # glyph is a GND triangle (VBAT/VBUS/AVDD/…).
    rail = is_rail_glyph(lib_id) if lib_id else is_rail_net(net_name)
    if rail:
        # rot=0 extends -Y (up); rot=180 extends +Y (down).
        return {
            0:   (ax - half_lat, ay - along,    ax + half_lat, ay),
            90:  (ax - along,    ay - half_lat, ax,            ay + half_lat),
            180: (ax - half_lat, ay,            ax + half_lat, ay + along),
            270: (ax,            ay - half_lat, ax + along,    ay + half_lat),
        }
    # GND-style: rot=0 extends +Y (down); rot=180 extends -Y (up).
    return {
        0:   (ax - half_lat, ay,            ax + half_lat, ay + along),
        90:  (ax,            ay - half_lat, ax + along,    ay + half_lat),
        180: (ax - half_lat, ay - along,    ax + half_lat, ay),
        270: (ax - along,    ay - half_lat, ax,            ay + half_lat),
    }
