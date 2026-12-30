"""Annotation / property text layout — bbox estimation + collision shift.

Pure helpers; the catalog itself isn't a dependency, but
``property_offsets`` consumes a body-bbox tuple that callers extract
from a :class:`SymbolCatalog`.
"""
from __future__ import annotations

import textwrap
import warnings
from typing import Optional

from .geometry import bbox_overlap

# Clearance from the symbol body outline to the Reference/Value anchor. 3mm
# margin past the body edge keeps the text visibly separate from the body
# rectangle at screen-fit render DPI (body + text share the same horizontal
# band for vertical orientations, so we can't rely on vertical separation to
# distinguish them).
PROP_CLEARANCE = 3.0

# Minimum separation between Reference and Value anchors so their text boxes
# (1.27mm tall font) don't visually touch. 5.08mm (2 × wire grid) leaves ~3.8mm
# of clear space between text boxes — unmistakably two distinct captions at
# screen-fit render DPI.
PROP_SEPARATION = 5.08

# Phase 4c-keepout-4: max distance an annotation can detour from its
# proposed anchor while looking for a clear position. 10 mm is roughly
# 4× the placement grid — far enough to clear a typical SOIC-8 body
# (≈ 6 mm wide), close enough that the callout still visibly relates
# to whatever it was anchoring next to.
MAX_ANNOTATION_DETOUR_MM = 10.0


# Char-width ratio for KiCad's stroke font, used to estimate plain-text
# rendered width from char-count. Empirical: per-char ratios vary widely
# (0.49 for `I`, 1.15 for `M`/`W`); 0.85 matches the original
# "ROT0_LABEL_TEST" calibration and is what every downstream subsystem
# (trace solver, label/wire collision balance, body keepout) is tuned to.
#
# Sandbox measurements (/tmp/label_sandbox/plain_labels.kicad_sch):
# `TPS25810_CHG_EN` true 0.944, `TPS25810_CHG_HI_EN` true 0.914,
# `DISPLAY_SPI_DATA` true 0.846 — so 0.85 UNDER-estimates wider
# realistic strings by 1-2 mm on the text-extending edge, leaving the
# tail glyphs spilling past the bbox in the debug overlay. Raising the
# ratio without re-baselining the trace solver makes solver-on emit
# MORE labels than solver-off (-12% drop floor); see test
# ``test_trace_solver_labels.py``. A per-glyph width table would let
# the visible bbox wrap glyphs tightly without touching the collision
# calibration — deferred to a future slice.
CHAR_WIDTH_RATIO = 0.85


def annotation_text_bbox(
    text: str, anchor: tuple[float, float],
    *, font_size_mm: float,
    explicit_size_mm: Optional[tuple[float, float]] = None,
    justify: str = "left",
    rotation_deg: int = 0,
    connection_pad_mm: float = 0.0,
    arrow_length_mm: float = 0.0,
    lateral_mm: Optional[float] = None,
) -> tuple[float, float, float, float]:
    """Estimate the rendered axis-aligned bbox of an annotation block.

    For a ``(text_box …)`` block the caller passes ``explicit_size_mm``
    (the block's ``(size w h)`` clause) — those dimensions are exact.
    For a plain ``(text …)`` block we estimate width as
    ``len(text) * font_size_mm * 0.6`` (KiCad's default font is ~0.6:1
    aspect; close enough for collision-detection purposes — we don't
    need pixel-perfect, we need "is this clearly inside a body?").

    The bbox is anchored at ``(anchor_x, anchor_y)`` with the text
    growing rightward when ``justify="left"`` and leftward when
    ``justify="right"``. Y grows downward (KiCad text Y in world coords).
    Newlines are accounted for by the longest line × line count.

    ``justify`` matters for placement collision detection: a label
    anchored just LEFT of a body and emitted with ``justify="right"``
    extends AWAY from the body (leftward), while the same anchor with
    ``justify="left"`` extends INTO the body. The picker must score
    both options to discover the escape direction.
    """
    if explicit_size_mm is not None:
        w, h = explicit_size_mm
    else:
        # Multi-line text: width = max line length, height = line count × font.
        # Char ratio: see ``CHAR_WIDTH_RATIO`` module constant above.
        lines = text.split("\n") if "\n" in text else [text]
        max_chars = max((len(line) for line in lines), default=len(text))
        w = max_chars * font_size_mm * CHAR_WIDTH_RATIO
        h = font_size_mm * max(len(lines), 1)
    # Global/hier labels render as a hex chevron + text glyph. The
    # chevron adds ``arrow_length_mm`` to the width along the text
    # direction, and the chevron's vertical span is ~``lateral_mm``
    # symmetric around the anchor (not the asymmetric cap+descender of
    # plain text). Without this DRC under-models globals — the bbox
    # check passes positions the audit and visible render still flag.
    w += arrow_length_mm
    x, y = anchor
    # KiCad ``(text … justify left bottom)`` and the default-justify of
    # property/reference/value blocks all anchor the text at the BASELINE,
    # with cap-height extending UP (-Y in world) and a small descender
    # below. The earlier ``(x, y, x+w, y+h)`` placed the bbox entirely
    # BELOW the anchor — exactly the visible "bbox below the text"
    # artifact for the FREE_TEXT_* in the sandbox. Use the same
    # asymmetric extent as label bboxes (cap=1.0×h above, descender=
    # 0.2×h below) so collision predicates wrap the real rendered glyphs.
    if lateral_mm is not None:
        # Hex-glyph mode: chevron is symmetric around the wire anchor;
        # the connection pad is irrelevant (chevron tip IS the anchor).
        cap = lateral_mm / 2.0
        desc = lateral_mm / 2.0
        connection_pad_mm = 0.0
    else:
        cap = h * 1.0
        desc = h * 0.2
    # Rotation: KiCad labels at rotation_deg=90 read upward, so the
    # text width extends along -Y from the anchor (justify=left) or
    # +Y (justify=right). The orthogonal extent (cap/desc) becomes the
    # bbox's x-axis. rotation 270 / -90 mirrors vertically. 0 / 180
    # are horizontal: justify=left → text extends +X (default),
    # justify=right → -X. 180 isn't emitted by our pipeline.
    #
    # `connection_pad_mm` extends the bbox PAST the anchor on the
    # side opposite the text direction — the "connection side" the
    # bonded wire enters from. Without this pad, a label whose
    # opposite-side body sits 1-2 mm past the anchor goes undetected.
    rot = rotation_deg % 360
    p = connection_pad_mm
    if rot == 90:
        if justify == "right":
            return (x - desc, y - p, x + cap, y + w)
        return (x - desc, y - w, x + cap, y + p)
    if rot == 270:
        if justify == "right":
            return (x - cap, y - w, x + desc, y + p)
        return (x - cap, y - p, x + desc, y + w)
    # rot 0 (and 180 collapses to 0 visually for our purposes)
    if justify == "right":
        return (x - w, y - cap, x + p, y + desc)
    return (x - p, y - cap, x + w, y + desc)


def wrapped(text: str, width: int) -> list[str]:
    """The lines of ``text``, each broken between words to at most ``width`` characters."""
    return [t for part in text.split("\n") for t in textwrap.wrap(part, width) or [" "]]


def collision_shift_annotation(
    text: str, anchor: tuple[float, float, float],
    obstacle_bboxes: list[tuple[float, float, float, float]],
    *, font_size_mm: float = 1.27,
    explicit_size_mm: Optional[tuple[float, float]] = None,
    max_detour_mm: float = MAX_ANNOTATION_DETOUR_MM,
) -> tuple[float, float]:
    """Phase 4c-keepout-4 K25: shift an annotation anchor off body bboxes.

    Pure function. Given a proposed annotation anchor and a list of
    part-body bboxes, returns either the original (x, y) (when the
    annotation's rendered extent doesn't overlap any obstacle) or a
    shifted (x, y) within ``max_detour_mm`` of the original that
    clears every obstacle.

    On non-convergence (every cardinal shift up to ``max_detour_mm``
    still collides), emits a ``warnings.warn`` and returns the
    original anchor — Decision #6 says annotation collision is a
    warning, not a hard error. Best-effort beats no annotation.

    The third element of ``anchor`` (``rotation_deg``) is accepted for
    API symmetry with KiCad ``(at x y rot)`` clauses but isn't used —
    the bbox estimate doesn't currently account for rotated text. Keeping
    rotation in the signature lets callers pass ``(at_x, at_y, rot)``
    tuples directly without slicing.

    Args:
        text: annotation body string. Used only for the rendered-extent
            estimate when ``explicit_size_mm`` is not set.
        anchor: ``(x, y, rotation_deg)`` of the proposed anchor.
        obstacle_bboxes: world-coord ``(x0, y0, x1, y1)`` body bboxes
            to avoid.
        font_size_mm: KiCad text size in mm. R21/R24/R25 use 1.0;
            R3/R15/R18 default to 1.27. R11 DNP callout uses 1.5.
        explicit_size_mm: ``(w, h)`` for ``(text_box …)`` blocks whose
            extent is fixed by the ``(size …)`` clause. None for plain
            ``(text …)`` blocks where the extent is derived from the
            string length.
        max_detour_mm: maximum cardinal shift distance to try.
    """
    x, y, _rot = anchor

    def _bbox_at(px: float, py: float) -> tuple[float, float, float, float]:
        return annotation_text_bbox(
            text, (px, py),
            font_size_mm=font_size_mm,
            explicit_size_mm=explicit_size_mm,
        )

    def _collides(px: float, py: float) -> bool:
        bb = _bbox_at(px, py)
        for ob in obstacle_bboxes:
            if bbox_overlap(bb, ob, margin=0.01):
                return True
        return False

    # Fast path: original anchor is already clear.
    if not _collides(x, y):
        return (x, y)

    # Iterate cardinal shifts at increasing distance. Inner loop tries
    # each direction at the current step before stepping further out so
    # the helper prefers small detours over big ones (visually closer
    # to the original anchor).
    step = 2.0
    while step <= max_detour_mm + 1e-6:
        for dx, dy in ((0.0, -step), (0.0, step), (step, 0.0), (-step, 0.0)):
            cx, cy = x + dx, y + dy
            if not _collides(cx, cy):
                return (cx, cy)
        step += 2.0

    # Fall through: every shift collides. Decision #6 — warn + emit at
    # original anchor. The agent / human reviewer can iterate.
    snippet = text[:40] + ("..." if len(text) > 40 else "")
    warnings.warn(
        f"annotation '{snippet}' could not detour clear of body bboxes; "
        f"emitting at original position ({x:.2f}, {y:.2f})",
        stacklevel=2,
    )
    return (x, y)


def property_offsets(
    rotation_deg: float,
    body_bbox: tuple[float, float, float, float],
) -> tuple[
    tuple[tuple[float, float], str],
    tuple[tuple[float, float], str],
]:
    """Return ``((ref_offset, ref_justify), (val_offset, val_justify))``.

    For vertical orientations (rot 0/180) the body is taller than wide, so we
    mirror Reference and Value across the body: Ref on the right (justify
    left, text extends rightward), Value on the left (justify right, text
    extends leftward). This eliminates the cramped stacked-caption look that
    same-side placement produced at screen-fit DPI.

    For horizontal orientations (rot 90/270) the body is wider than tall, so
    Ref sits above body top (left-justified) and Value below body bottom
    (left-justified), since the vertical pin-stub lanes along the left/right
    edges are reserved for label stubs.

    The bbox comes from the library-local symbol geometry. We derive
    world-coord body extents by Y-flipping (library is Y-up, sch is Y-down)
    and applying the instance rotation. Offsets clear the body by
    ``PROP_CLEARANCE`` mm.
    """
    bmin_x, bmin_y, bmax_x, bmax_y = body_bbox
    # Y-flip to pre-rotate world: y → -y. min/max swap roles.
    fmin_y, fmax_y = -bmax_y, -bmin_y
    # Rotate the flipped bbox corners; the axis-aligned extent of a rotated
    # rectangle at 0/90/180/270 is just the same bbox with coord swaps.
    rot = int(round(rotation_deg)) % 360
    if rot == 0:
        wmin_x, wmax_x, wmin_y, wmax_y = bmin_x, bmax_x, fmin_y, fmax_y
    elif rot == 180:
        wmin_x, wmax_x, wmin_y, wmax_y = -bmax_x, -bmin_x, -fmax_y, -fmin_y
    elif rot == 90:
        wmin_x, wmax_x, wmin_y, wmax_y = -fmax_y, -fmin_y, bmin_x, bmax_x
    elif rot == 270:
        wmin_x, wmax_x, wmin_y, wmax_y = fmin_y, fmax_y, -bmax_x, -bmin_x
    else:
        # Off-axis rotations fall back to the rot-0 layout.
        wmin_x, wmax_x, wmin_y, wmax_y = bmin_x, bmax_x, fmin_y, fmax_y

    body_h = wmax_y - wmin_y
    body_w = wmax_x - wmin_x

    if body_h >= body_w:
        # Vertical body: stack Reference above / Value below along the right
        # edge, symmetric around mid-body. We tried mirroring them across the
        # body (Ref right, Value left); at render DPI the body is tiny enough
        # that a left-side Value read as continuous with the body rectangle
        # ("10kR1" visually with no gap). Back to same-side stacked, but with
        # PROP_CLEARANCE widened to 3mm so the text isn't rammed against the
        # body outline and PROP_SEPARATION at 5.08 mm for unmistakable
        # two-line captions.
        anchor_x = wmax_x + PROP_CLEARANCE
        return (((anchor_x, -PROP_SEPARATION / 2.0), "left"),
                ((anchor_x, +PROP_SEPARATION / 2.0), "left"))
    else:
        # Horizontal body: Ref above body top, Value below body bottom.
        return (((0.0, wmin_y - PROP_CLEARANCE - 0.3), "left"),
                ((0.0, wmax_y + PROP_CLEARANCE + 0.3), "left"))
