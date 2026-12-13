"""Reading emitted ``.kicad_sch`` lines into ``AnnotationItem`` s: the text/label regexes, the wire
index and outward directions, ``collect_items_from_lines``.

Split out of :mod:`annotation_collisions` (SR-1815); re-exported there.
"""
from __future__ import annotations

import re
from typing import Optional

from silkroute.core import sexpr

from .annotation_model import (
    AnnotationItem,
    _bboxes_for_label_rotations,
    _bboxes_for_power_symbol_rotations,
)
from .label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
)
from .text_layout import annotation_text_bbox

# ----------------------------------------------------------------
# Post-emit string-walker.
#
# Operates on the assembled list of s-expr line strings produced by
# the various ``_emit_*`` helpers. Identifies text-bearing blocks
# (``(label …)``, ``(hierarchical_label …)``, ``(global_label …)``,
# free-text ``(text "LengthClass: …" …)`` / the opt-in ``(text "Purpose: …"
# …)`` legend (SR-1411: Driver/Consumers and the default-hidden Purpose no
# longer emit as text — they ride as hidden symbol properties, which draw
# nothing and so are not obstacles),
# ``(text_box "DNP" …)`` callouts, R3 annotations), parses each into
# an :class:`AnnotationItem`, runs ``resolve_annotation_collisions``,
# then rewrites the in-place ``(at x y rot)`` clauses.
#
# We deliberately do NOT touch ``(symbol …)`` blocks that contain
# power-symbol Value text. The power-symbol body sits at its pin tip;
# moving its anchor would also move the pin connection — that's an
# ERC-killing change. Power-symbol *positions* are listed as obstacles
# (their bbox blocks lower-priority labels) but never get shifted.
#
# Pinned cases (hier_label / global_label and DNP callouts whose
# part has criticality=high) get ``is_pinned=True`` and never shift.
# ----------------------------------------------------------------


# Regexes for the s-expr fragment shapes the emitter produces.
# Each capture group is named so we don't tangle indices across
# different formats.

_LABEL_RE = re.compile(
    r'\t\(label "(?P<text>(?:[^"\\]|\\.)*)"\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)\s*\n'
    r'\t\t\(effects(?P<effects>[^\n]*)\)\s*\n'
    r'\t\t\(uuid "(?P<uuid>[^"]+)"\)\s*\n'
    r'\t\)',
    re.DOTALL,
)

# (hierarchical_label "TEXT"
#   (shape input)
#   (at x y rot)
#   (effects ...)
#   (uuid "..")
# )
_HIER_RE = re.compile(
    r'\t\(hierarchical_label "(?P<text>(?:[^"\\]|\\.)*)"\s*\n'
    r'\t\t\(shape \S+\)\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)\s*\n'
    r'\t\t\(effects(?P<effects>[^\n]*)\)\s*\n'
    r'\t\t\(uuid "(?P<uuid>[^"]+)"\)\s*\n'
    r'\t\)',
    re.DOTALL,
)

# (symbol
#   (lib_id "power:+3V0")
#   (at x y rot)
#   ...
# )
# Capture lib_id + anchor so the resolver can compute a per-rotation
# bbox. Power symbols never have hier_label / global_label shape, so the
# regex is anchored on the ``power:`` prefix.
_POWER_SYM_RE = re.compile(
    r'\t\(symbol\s*\n'
    r'\t\t\(lib_id "(?P<lib_id>power:[^"]+)"\)\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)',
    re.DOTALL,
)

# (global_label "TEXT"
#   (shape bidirectional)
#   (at x y rot)
#   (fields_autoplaced yes)
#   (effects ...)
#   (uuid "..")
#   (property "Intersheetrefs" ...)
# )
_GLOBAL_RE = re.compile(
    r'\t\(global_label "(?P<text>(?:[^"\\]|\\.)*)"\s*\n'
    r'\t\t\(shape \S+\)\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)\s*\n'
    r'\t\t\(fields_autoplaced yes\)\s*\n'
    r'\t\t\(effects(?P<effects>[^\n]*)\)\s*\n'
    r'\t\t\(uuid "(?P<uuid>[^"]+)"\)',
    re.DOTALL,
)

# Plain free-text annotation block as emitted by the LengthClass / opt-in
# Purpose net legends + R3 "note" annotation style (and, on pre-SR-1411
# legacy references, the Driver/Consumers texts that engine used to emit).
#
#   (text "BODY"
#       (at x y rot)
#       (effects ...)
#       (uuid "..")
#   )
_TEXT_RE = re.compile(
    r'\t\(text "(?P<text>(?:[^"\\]|\\.)*)"\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)\s*\n'
    r'\t\t\(effects[^\n]*\)\s*\n'
    r'\t\t\(uuid "(?P<uuid>[^"]+)"\)\s*\n'
    r'\t\)',
    re.DOTALL,
)

# (text_box "DNP" or other) — DNP callouts + R3 warning/callout style.
#   (text_box "BODY"
#       (at x y rot)
#       (size w h)
#       ...
#   )
_TEXTBOX_RE = re.compile(
    r'\t\(text_box "(?P<text>(?:[^"\\]|\\.)*)"\s*\n'
    r'\t\t\(at (?P<x>-?\d+\.\d+) (?P<y>-?\d+\.\d+) (?P<rot>\d+)\)\s*\n'
    r'\t\t\(size (?P<w>-?\d+\.\d+) (?P<h>-?\d+\.\d+)\)',
    re.DOTALL,
)


# Heuristic font sizes for bbox estimation when parsing back the
# emitted s-expr. The emitter uses (size 1.27 1.27) for hier/global
# labels and plain labels, 1.0 for the Purpose/LengthClass net legends
# (and the pre-SR-1411 Driver/Consumers texts) free-text. We default to 1.27 if
# we can't tell — over-estimating the bbox slightly is the safe direction
# (more shifting, not less).
_DEFAULT_LABEL_FONT_MM = 1.27
_DEFAULT_FREE_TEXT_FONT_MM = 1.0


def _classify_text(text: str) -> str:
    """Identify which class of free-text annotation a (text …) block is.

    Looks at the body prefix the emitter inserts. Returns ``"free_text"``
    for the Purpose/LengthClass net legends (and pre-SR-1411 Driver/Consumers
    texts); ``"free_text"`` for R3 user annotations too.
    """
    return "free_text"


def _classify_textbox(text: str) -> str:
    """``(text_box "DNP" …)`` → ``"dnp_callout"``; everything else →
    ``"free_text"`` (R3 warning/callout style annotation)."""
    if text == "DNP":
        return "dnp_callout"
    return "free_text"


# Match a top-level (wire (pts (xy x1 y1) (xy x2 y2))) — used to build
# the wire-endpoint index that lets us recover each label's outward
# direction (the pin tip is the wire's *other* endpoint).
_WIRE_BLOCK_RE = re.compile(
    r"\t\(wire\s*\n"
    r"\t\t\(pts \(xy (?P<x1>-?\d+\.\d+) (?P<y1>-?\d+\.\d+)\) "
    r"\(xy (?P<x2>-?\d+\.\d+) (?P<y2>-?\d+\.\d+)\)\)",
)


def _build_wire_endpoint_index(
    line_blocks: list[tuple[int, str]],
) -> dict[tuple[int, int], tuple[int, tuple[float, float]]]:
    """``round(coord*100) -> (wire_line_idx, other_endpoint)``.

    For each ``(wire …)`` block, both endpoints appear in the map so
    a label at either end can look up the wire and recover the
    direction toward the pin (the other endpoint). The integer key
    absorbs the ~0.0001 mm float-print noise the emitter produces.
    """
    out: dict[tuple[int, int], tuple[int, tuple[float, float]]] = {}
    for idx, block in line_blocks:
        m = _WIRE_BLOCK_RE.match(block)
        if m is None:
            continue
        a = (float(m.group("x1")), float(m.group("y1")))
        b = (float(m.group("x2")), float(m.group("y2")))
        out[(round(a[0] * 100), round(a[1] * 100))] = (idx, b)
        out[(round(b[0] * 100), round(b[1] * 100))] = (idx, a)
    return out


def _build_wire_segments_list(
    line_blocks: list[tuple[int, str]],
) -> list[tuple[int, tuple[float, float], tuple[float, float]]]:
    """Extract every ``(wire …)`` block's segment as ``(line_idx, p1, p2)``.

    Used for interior-point lookup — a label at a coord that doesn't
    coincide with any wire endpoint may still lie strictly between
    two endpoints (the "MCU bus" pattern, where one long wire bus
    carries multiple labels at fan-out points along its interior).
    """
    out: list[tuple[int, tuple[float, float], tuple[float, float]]] = []
    for idx, block in line_blocks:
        m = _WIRE_BLOCK_RE.match(block)
        if m is None:
            continue
        a = (float(m.group("x1")), float(m.group("y1")))
        b = (float(m.group("x2")), float(m.group("y2")))
        out.append((idx, a, b))
    return out


def _segment_contains_interior_point(
    p1: tuple[float, float],
    p2: tuple[float, float],
    point: tuple[float, float],
    *,
    tol_mm: float = 0.05,
) -> bool:
    """True iff ``point`` lies strictly between ``p1`` and ``p2`` on the
    segment they define. Endpoint coincidences return False — those are
    handled by the endpoint index.

    Tolerance defaults to 0.05 mm — enough to absorb the emitter's
    ~0.0001 mm float-print noise without catching coincidental
    near-misses on diagonal wires.
    """
    import math
    px, py = point
    x1, y1 = p1
    x2, y2 = p2
    # Reject endpoints (handled by the endpoint-coincidence path).
    if math.hypot(px - x1, py - y1) < tol_mm:
        return False
    if math.hypot(px - x2, py - y2) < tol_mm:
        return False
    seg_dx = x2 - x1
    seg_dy = y2 - y1
    seg_len2 = seg_dx * seg_dx + seg_dy * seg_dy
    if seg_len2 < tol_mm * tol_mm:
        return False
    # Project (point - p1) onto the segment direction.
    rel_dx = px - x1
    rel_dy = py - y1
    t = (rel_dx * seg_dx + rel_dy * seg_dy) / seg_len2
    if not (0.0 < t < 1.0):
        return False
    # Perpendicular distance from point to the segment line.
    proj_x = x1 + t * seg_dx
    proj_y = y1 + t * seg_dy
    return math.hypot(px - proj_x, py - proj_y) < tol_mm


def _outward_from_wire_interior(
    anchor: tuple[float, float],
    wire_segments: list[tuple[int, tuple[float, float], tuple[float, float]]],
) -> tuple[Optional[tuple[float, float]], Optional[int]]:
    """Find the first wire whose interior contains ``anchor`` and
    return ``(perpendicular_unit, wire_line_idx)``.

    The perpendicular is the rotation of the wire's axis by +90°.
    Caller pairs this with ``bidirectional_outward=True`` so the
    resolver also tries the -90° direction.
    """
    import math
    for wire_idx, p1, p2 in wire_segments:
        if not _segment_contains_interior_point(p1, p2, anchor):
            continue
        dx = p2[0] - p1[0]
        dy = p2[1] - p1[1]
        mag = math.hypot(dx, dy)
        if mag < 0.1:
            continue
        ax = dx / mag
        ay = dy / mag
        # Perpendicular (rotated +90°): (-ay, ax).
        return ((-ay, ax), wire_idx)
    return (None, None)


def _outward_from_wire(
    anchor: tuple[float, float],
    wire_endpoint_idx: dict[tuple[int, int], tuple[int, tuple[float, float]]],
) -> tuple[Optional[tuple[float, float]], Optional[int], float, Optional[tuple[float, float]]]:
    """Resolve ``(outward, wire_line_idx, wire_length_mm, pin_tip)`` for a label.

    Outward = unit vector from the pin-tip side of the wire to the
    label-anchor side, i.e. (anchor - pin_tip) normalised. Returns
    ``(None, None, 0.0, None)`` if no wire endpoint matches the anchor coord.

    ``wire_length_mm`` is the distance from the label's anchor to
    the wire's OTHER endpoint — caps how far the resolver can shift
    the label INWARD (toward the wire's other end) before the wire
    becomes degenerate.

    ``pin_tip`` is the WORLD coord of the wire's OTHER endpoint —
    the fixed end the resolver keeps put when shifting the label.
    ``_try_outward_shifts`` uses this to reject shifts whose extended
    wire would cross a body.
    """
    import math
    hit = wire_endpoint_idx.get((round(anchor[0] * 100), round(anchor[1] * 100)))
    if hit is None:
        return None, None, 0.0, None
    wire_idx, pin_tip = hit
    dx = anchor[0] - pin_tip[0]
    dy = anchor[1] - pin_tip[1]
    mag = math.hypot(dx, dy)
    if mag < 0.1:
        return None, wire_idx, mag, pin_tip
    return (dx / mag, dy / mag), wire_idx, mag, pin_tip


def collect_items_from_lines(
    line_blocks: list[tuple[int, str]],
    *,
    pin_tip_positions: Optional[set[tuple[float, float]]] = None,
    pinned_uuids: Optional[set[str]] = None,
) -> list[tuple[int, AnnotationItem]]:
    """Parse a list of ``(line_index, s_expr_block)`` pairs into
    ``(line_index, AnnotationItem)`` pairs.

    Each block string is one element from the assembled ``lines`` list
    (a complete s-expr fragment terminated by a closing ``)``). The
    function inspects which top-level form the block represents and
    returns the corresponding ``AnnotationItem``. Blocks that don't
    bear text (wires, junctions, no_connects, lib_symbols entries,
    part symbols other than power) yield no item.

    ``hierarchical_label`` and ``global_label`` items get
    ``is_pinned=True`` — their position is contractual to the parent
    sheet's ``(pin …)`` clauses / the project-wide global namespace
    binding. They appear as obstacles but never shift.
    """
    out: list[tuple[int, AnnotationItem]] = []
    wire_endpoint_idx = _build_wire_endpoint_index(line_blocks)
    wire_segments = _build_wire_segments_list(line_blocks)

    def _wire_attachment(
        anchor: tuple[float, float],
    ) -> tuple[
        Optional[tuple[float, float]], Optional[int], str, bool, float, bool,
        Optional[tuple[float, float]],
    ]:
        """Endpoint-first; fall back to interior. Returns
        ``(outward, wire_idx, attachment, bidirectional, inward_cap_mm, dangling, pin_tip)``.

        ``inward_cap_mm`` is the maximum distance the resolver can
        shift the label TOWARD the wire's other endpoint (capped at
        wire_length - 1.27 mm so the wire stays at least one grid
        unit long). Only meaningful for endpoint attachments.

        ``dangling`` is True when no wire was found (label is
        already disconnected per ERC) — signals to the resolver that
        the anchor lock can be loosened for free-shift rescue.

        ``pin_tip`` is the wire's OTHER endpoint (the fixed end the
        resolver doesn't move) for endpoint attachments. ``None`` for
        interior attachments (no canonical "other end") and dangling.
        """
        outward, wire_idx, wire_len, pin_tip = _outward_from_wire(
            anchor, wire_endpoint_idx,
        )
        if outward is not None:
            inward_cap = max(0.0, wire_len - 1.27)
            return outward, wire_idx, "endpoint", False, inward_cap, False, pin_tip
        outward, wire_idx = _outward_from_wire_interior(anchor, wire_segments)
        if outward is not None:
            return outward, wire_idx, "interior", True, 0.0, False, None
        return None, None, "endpoint", False, 0.0, True, None

    for idx, block in line_blocks:
        # hier_label
        m = _HIER_RE.search(block)
        if m:
            text = _unescape(m.group("text"))
            x = float(m.group("x")); y = float(m.group("y"))
            uuid = m.group("uuid")
            bb = annotation_text_bbox(
                text, (x, y), font_size_mm=_DEFAULT_LABEL_FONT_MM,
            )
            out.append((idx, AnnotationItem(
                kind="hier_label", name=text, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=bb, is_pinned=True,
            )))
            continue
        # global_label. Like plain labels, its anchor is the wire
        # endpoint (electrical bond), but rotation is *visual only* —
        # KiCad routes the hex tag to point back at the anchor
        # regardless of rotation, so rot 0/90/180/270 only changes
        # which direction the text extends. Same lock pattern as
        # plain labels: anchor_locked, rotation free. Add
        # ``GLOBAL_LABEL_ARROW_LENGTH_MM`` to the per-rotation bboxes
        # because the hex tag itself occupies ~3 mm beyond the anchor
        # before the text begins.
        m = _GLOBAL_RE.search(block)
        if m:
            text = _unescape(m.group("text"))
            x = float(m.group("x")); y = float(m.group("y"))
            rot = int(m.group("rot"))
            uuid = m.group("uuid")
            justify = "right" if "justify right" in (m.group("effects") or "") else "left"
            rot_bboxes = _bboxes_for_label_rotations(
                text, (x, y),
                font_size_mm=_DEFAULT_LABEL_FONT_MM,
                arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
                lateral_mm=GLOBAL_LABEL_LATERAL_MM,
                connection_pad_mm=LABEL_CONNECTION_PAD_MM,
                justify=justify,
            )
            outward, wire_idx, attachment, bidir, inward_cap, dangling, pin_tip = _wire_attachment((x, y))
            # DRC-pinning: global_label parsing previously ignored
            # ``pinned_uuids`` entirely, so globals emitted by DRC at
            # body-clean positions could be re-shifted by the
            # resolver (e.g. TPS25810_FAULT_N from (203.20, 147.32)
            # to (233.68, 147.32), landing it inside the TPS2514A
            # body). Same gate as the plain-label branch below.
            is_drc_pinned = bool(pinned_uuids and uuid in pinned_uuids)
            out.append((idx, AnnotationItem(
                kind="global_label", name=text, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=rot_bboxes.get(rot, rot_bboxes[0]),
                anchor_locked=True, rotation_locked=False,
                rotation_deg=rot,
                text_bbox_at_rotation=rot_bboxes,
                outward=outward, wire_line_idx=wire_idx,
                wire_attachment=attachment,
                bidirectional_outward=bidir,
                inward_shift_cap_mm=inward_cap,
                dangling_label=dangling,
                wire_other_endpoint=pin_tip,
                is_pinned=is_drc_pinned,
            )))
            continue
        # power symbol. Same lock pattern as global_label — anchor is
        # the pin connection (electrical bond) but rotation just
        # changes which direction the symbol body + Value text
        # extend. We don't try to lengthen the wire stub here (that
        # would also need to update the wire's (pts)); only rotation
        # is exercised. The bbox uses a fixed body-size approximation;
        # the Value text length depends on the rail name (``+3V0``,
        # ``GND``, etc.).
        m = _POWER_SYM_RE.search(block)
        if m:
            lib_id = m.group("lib_id")
            x = float(m.group("x")); y = float(m.group("y"))
            rot = int(m.group("rot"))
            # Recover the net name from the Value property text (handle
            # the multi-line nested block format the emitter writes).
            net_match = re.search(
                r'\(property "Value" "([^"]+)"', block,
            )
            net_name = net_match.group(1) if net_match else lib_id.split(":", 1)[-1]
            # Use the symbol's UUID for stable dedup keying.
            uuid_match = re.search(r'\(uuid "([^"]+)"\)', block)
            uuid = uuid_match.group(1) if uuid_match else f"pwr/{idx}"
            rot_bboxes = _bboxes_for_power_symbol_rotations(
                net_name, (x, y), lib_id=lib_id,
            )
            out.append((idx, AnnotationItem(
                kind="power_symbol", name=net_name, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=rot_bboxes.get(rot, rot_bboxes[0]),
                # Phase 4g-followup: rotation_locked=True. The emitter
                # chooses rot=0 (body perpendicular to the connecting
                # rail wire — see sch_writer.py:1981's Tier-1 rule). A
                # rotation swap to 90/270 puts the body PARALLEL to
                # the wire, so any wire segment terminating at the
                # anchor extends INTO the body bbox — visually the
                # trace bisects the power-symbol glyph. The resolver
                # has no wire-orientation context to reject 90/270,
                # so freeze rotation here and let the resolver shift
                # the anchor laterally instead. (anchor_locked=True
                # already prevents net-breaking position swaps; with
                # rotation_locked, the resolver can only re-roll
                # symmetric tie-breakers at the same anchor.)
                anchor_locked=True, rotation_locked=True,
                rotation_deg=rot,
                text_bbox_at_rotation=rot_bboxes,
            )))
            continue
        # plain label. The anchor is contractual — it sits at the
        # wire endpoint and ERC's connectivity-by-position bond breaks
        # if we move it (label_dangling / pin_not_connected). But
        # KiCad's ``(label)`` form has a rotation slot, and rotating
        # 0→90/180/270 simply flips the text direction *around the
        # same anchor*, leaving connectivity intact. So we mark
        # plain labels ``anchor_locked=True`` but
        # ``rotation_locked=False``: the resolver may rotate them out
        # of a body / out of another label's bbox without disturbing
        # ERC.
        m = _LABEL_RE.search(block)
        if m:
            text = _unescape(m.group("text"))
            x = float(m.group("x")); y = float(m.group("y"))
            rot = int(m.group("rot"))
            uuid = m.group("uuid")
            justify = "right" if "justify right" in (m.group("effects") or "") else "left"
            rot_bboxes = _bboxes_for_label_rotations(
                text, (x, y), font_size_mm=_DEFAULT_LABEL_FONT_MM,
                connection_pad_mm=LABEL_CONNECTION_PAD_MM,
                justify=justify,
            )
            outward, wire_idx, attachment, bidir, inward_cap, dangling, pin_tip = _wire_attachment((x, y))
            # Solar_charger comeback: when a "dangling" label (no wire
            # bond detected) sits at a pin tip, it's actually
            # pin-bonded via KiCad's connect-by-coord rule. Earlier
            # this was pinned (`is_pinned=True`) to prevent shift-
            # induced ERC dangling — that worked but blocked the
            # resolver from escaping body / pin_text overlaps the
            # label was emitted into (body × label rose ~30 per sheet
            # on solar_charger).
            #
            # Refinement: record the pin coord in `pin_tip_bond` and
            # leave the label SHIFTABLE. The resolver's outer loop
            # emits a wire stub from this pin to the new anchor
            # after the shift, preserving the bond AND allowing the
            # visual escape.
            pin_tip_bond_coord: Optional[tuple[float, float]] = None
            if dangling and pin_tip_positions is not None:
                key = (round(x, 4), round(y, 4))
                if key in pin_tip_positions:
                    pin_tip_bond_coord = (x, y)
            # DRC-pinning: labels emitted by `_drc_place_labels` have
            # already been placed at a hard-rule-satisfying position;
            # the resolver's 40+ mm shifts cascade into broken
            # connectivity. Mark them is_pinned so the resolver treats
            # them as obstacles but never moves them.
            is_drc_pinned = bool(pinned_uuids and uuid in pinned_uuids)
            out.append((idx, AnnotationItem(
                kind="label", name=text, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=rot_bboxes.get(rot, rot_bboxes[0]),
                anchor_locked=True, rotation_locked=False,
                rotation_deg=rot,
                text_bbox_at_rotation=rot_bboxes,
                outward=outward, wire_line_idx=wire_idx,
                wire_attachment=attachment,
                bidirectional_outward=bidir,
                inward_shift_cap_mm=inward_cap,
                dangling_label=dangling and pin_tip_bond_coord is None,
                wire_other_endpoint=pin_tip,
                pin_tip_bond=pin_tip_bond_coord,
                is_pinned=is_drc_pinned,
            )))
            continue
        # text_box (DNP callout or R3 warning/callout)
        m = _TEXTBOX_RE.search(block)
        if m:
            text = _unescape(m.group("text"))
            x = float(m.group("x")); y = float(m.group("y"))
            w = float(m.group("w")); h = float(m.group("h"))
            kind = _classify_textbox(text)
            bb = (x, y, x + w, y + h)
            # Use the body as the dedup key — text_box blocks don't
            # always carry an inline UUID in the same indented shape.
            uuid_match = re.search(r'\(uuid "([^"]+)"\)', block)
            uuid = uuid_match.group(1) if uuid_match else f"tb/{idx}"
            out.append((idx, AnnotationItem(
                kind=kind, name=text, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=bb,
            )))
            continue
        # plain text
        m = _TEXT_RE.search(block)
        if m:
            text = _unescape(m.group("text"))
            x = float(m.group("x")); y = float(m.group("y"))
            uuid = m.group("uuid")
            kind = _classify_text(text)
            bb = annotation_text_bbox(
                text, (x, y), font_size_mm=_DEFAULT_FREE_TEXT_FONT_MM,
            )
            out.append((idx, AnnotationItem(
                kind=kind, name=text, uuid=uuid,
                anchor=(x, y), direction="x+",
                text_bbox=bb,
            )))
            continue
    return out


# Inverse of emit.escape() — recovers the original strings for
# AnnotationItem.name. KiCad's own reader (SR-3585): the hand-written one it
# replaces left ``\r`` as ``r`` and read ``\\n`` (a backslash, then n) as a line feed.
_unescape = sexpr.unescape
