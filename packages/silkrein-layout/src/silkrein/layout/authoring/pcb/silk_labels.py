"""Silkscreen pin/net labels and ref-des silk de-overlap.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

import math
import re
from dataclasses import dataclass, field

from silkrein.core.authoring.pcb.spec_model import PartSpec
from silkrein.parts.authoring.pcb.footprint_registry import catalog_entry
from silkrein.parts.authoring.pcb.pad_offsets import copper_pads

from .emit_geom import (
    _effective_pose,
    _rotate2,
)
from .sexpr_emit import (
    _deterministic_uuid,
    _escape,
    _pad_uuid_seeds,
)

# --- Silkscreen pin/net labels (SR-336 v1) ------------------------------------

# Accepted values for ``build_pcb(silk_label_pins=…)``. ``"connectors"``
# labels every connector-class part (``J``-prefix ref or ``role ==
# "connector"``); ``"all"`` labels every part. Falsy (None / False / "")
# disables the pass — the byte-identical default.
SILK_LABEL_PINS_ENUM: frozenset[str] = frozenset({"connectors", "all"})


def is_connector_class(part) -> bool:
    """Is ``part`` a connector for placement/labelling purposes?

    A ``J``-prefixed ref or an explicit ``role == "connector"``. This lived here
    as the `silk_label_pins="connectors"` rule; SR-1327 made it shared, because
    the placer had only the `role` half and so treated an un-annotated
    ``J1``/``PinHeader_1x02`` as an ordinary part — and put it 9.15 mm inside a
    19 x 34 mm board, where nothing can be plugged into it.
    """
    return _ref_prefix(part.ref) == "J" or getattr(part, "role", None) == "connector"

# Text geometry. 0.8 mm is deliberately smaller than the 1.0 mm ref
# designators (labels read as annotations, not designators) while sitting
# exactly at KiCad's default silk minimum text height — smaller trips the
# ``text_height`` DRC warning on every label. 0.1 mm stroke clears the
# default 0.08 mm minimum. A fab whose own floor is taller gets that height (#832),
# and one that states a wider stroke gets that from ``core.authoring.silk_stroke``, which
# passes over the emitted text (#971).
_PIN_LABEL_TEXT_SIZE_MM = 0.8
_PIN_LABEL_TEXT_THICK_MM = 0.1
# Gap between the pad edge and the near edge of the label text.
_PIN_LABEL_GAP_MM = 0.3
# Per-glyph advance, scaled from the calibrated 1.0·size designator model
# (``_REF_TEXT_ADV_MM``) — deliberately generous so "clear in our geometry"
# stays conservative.
_PIN_LABEL_ADV_MM = _PIN_LABEL_TEXT_SIZE_MM


def pin_label_size_mm(board) -> float:
    """The height of the pin labels on ``board``: never under its fab's silk floor."""
    from silkrein.core.authoring.board_spec_fabs import get_fab_profile
    from silkrein.core.authoring.silk_stroke import min_text_height_mm
    profile = get_fab_profile(getattr(board, "fab_profile", None))
    return max(_PIN_LABEL_TEXT_SIZE_MM, min_text_height_mm(profile))


def _ref_prefix(ref: str) -> str:
    """Leading alpha designator prefix of ``ref`` (``"J12"`` → ``"J"``)."""
    m = re.match(r"([A-Za-z]+)", ref)
    return m.group(1).upper() if m else ""


def _silk_pin_label_selected(part: PartSpec, mode) -> bool:
    """Should ``part`` get per-pad net labels?

    The per-part ``label_pins`` flag always wins; otherwise the build-level
    ``mode`` decides: ``"all"`` labels everything, ``"connectors"`` labels
    J-prefix refs and ``role == "connector"`` parts.
    """
    if part.label_pins:
        return True
    if not mode:
        return False
    if mode == "all":
        return True
    return is_connector_class(part)


def _at_line(at: tuple[float, float], angle: float) -> str:
    x, y = at
    return f"(at {x:.4f} {y:.4f} {angle:g})" if angle else f"(at {x:.4f} {y:.4f})"


def readable_angle(wdx: float, wdy: float) -> float:
    """The text angle whose baseline runs along ``(wdx, wdy)`` on the board. The frame
    is y-down, KiCad's angle is CCW-positive with 0 = reading left-to-right, so
    angle = atan2(-wdy, wdx), normalised into the readable band (an upside-down /
    top-to-bottom baseline is flipped 180°; centered justification makes the flip
    position-preserving)."""
    ang = math.degrees(math.atan2(-wdy, wdx)) % 360.0
    if 90.0 < ang <= 270.0:
        ang = (ang + 180.0) % 360.0
    return round(ang, 2) + 0.0


@dataclass(frozen=True)
class PinLabel:
    """One pin label as emitted, and what :mod:`.silk_label_places` needs to move it.
    ``pad_at``, ``pad_half`` and ``out`` (the side it is set on) are in the footprint's
    frame; ``pin``, ``pins`` (every pad's middle with the text beside it), ``at`` and
    ``angle`` on the board."""
    ref: str
    pad: str
    text: str
    side: str                              # "F" / "B"
    size_mm: float
    uuid: str
    pad_at: tuple[float, float]
    pad_half: tuple[float, float]
    out: tuple[float, float]
    pin: tuple[float, float]
    at: tuple[float, float]
    angle: float
    gap_mm: float = _PIN_LABEL_GAP_MM
    pins: list = field(default_factory=list, repr=False)

    def block(self) -> str:
        justify = "\n\t\t\t(justify mirror)" if self.side == "B" else ""
        return f"""\
	(gr_text "{_escape(self.text)}"
		{_at_line(self.at, self.angle)}
		(layer "{self.side}.SilkS")
		(uuid "{self.uuid}")
		(effects
			(font
				(size {self.size_mm:g} {self.size_mm:g})
				(thickness {_PIN_LABEL_TEXT_THICK_MM:g})
			){justify}
		)
	)"""

    def moved(self, block: str, at: tuple[float, float], angle: float) -> str:
        """``block``, which is this label as emitted, at another place."""
        return block.replace(f"\n\t\t{_at_line(self.at, self.angle)}\n",
                             f"\n\t\t{_at_line(at, angle)}\n", 1)


def _emit_pin_silk_labels(
    part: PartSpec, pad_nets: dict[str, tuple[int, str]],
    size_mm: float = _PIN_LABEL_TEXT_SIZE_MM,
) -> list[str]:
    """The ``(gr_text …)`` blocks of :func:`pin_labels`."""
    return [label.block() for label in pin_labels(part, pad_nets, size_mm)]


def pin_labels(
    part: PartSpec, pad_nets: dict[str, tuple[int, str]],
    size_mm: float = _PIN_LABEL_TEXT_SIZE_MM,
) -> list[PinLabel]:
    """Per-pad net-name silk labels for one footprint (SR-336 v1), ``size_mm`` tall.

    One label on the part's silk layer per NETTED pad, carrying the
    pad's net name (or the ``pin_labels`` override). Placement: just outside
    the pad, on the side pointing away from the footprint's pad centroid,
    snapped to the nearest footprint-local cardinal so labels line up along a
    pad row. Single-row footprints (a 1xN header — the SR-336 motivating case)
    degenerate to a zero direction vector, so they get a fixed side instead:
    a vertical column labels to the right, a horizontal row labels BELOW —
    the ref designator's default slot is above (local ``(0, -1.5)``), so
    below is the side that cannot collide with it.
    The text baseline runs ALONG the outward direction (so fine-pitch
    top/bottom rows fan outward instead of stacking), and the final world
    angle is normalised to the readable band. Centered pads (thermal EPs)
    are skipped — a label under the body is unreadable.

    The side is chosen from the pads' POSITIONS (a row is a row of holes); the
    label is then set off the pad's COPPER, which a drill ``(offset …)`` moves
    off its position (SR-3561 — at the position a label sat up to the whole
    offset into the copper, or that much further out).

    This looks at the pads alone, so the place may lie on the part's outline (a stock
    pin header's does), under its body or off the board. ``build_pcb`` passes every
    label on to :func:`.silk_label_places.place_pin_labels`, which moves those (#1155).
    """
    cat = catalog_entry(part)
    pads = cat["pads"]
    if not pads:
        return []
    bx, by, brot = _effective_pose(part)
    cx = sum(pos[0] for (_n, pos, _s) in pads) / len(pads)
    cy = sum(pos[1] for (_n, pos, _s) in pads) / len(pads)
    eps = 1e-3
    is_column = all(abs(pos[0] - cx) < eps for (_n, pos, _s) in pads)
    is_row = not is_column and all(abs(pos[1] - cy) < eps for (_n, pos, _s) in pads)
    back = part.layer.startswith("B.")

    labels: list[PinLabel] = []
    pins: list = []
    # SR-3502: two pads of one number are two labels, so two uuids.
    seeds = _pad_uuid_seeds(f"{part.ref}:pinlabel", [p[0] for p in pads])
    # #192: the copper row's size too — a custom pad's is its land's box
    for (pad_num, (px, py), _size), (_n, (sx, sy), (pw, ph)), seed in zip(
            pads, copper_pads(cat), seeds, strict=True):
        _net_id, net_name = pad_nets.get(pad_num, (0, ""))
        text = part.pin_labels.get(pad_num, net_name)
        mx, my = _rotate2(sx, sy, brot)
        pins.append(((bx + mx, by + my), text if net_name else ""))
        if not net_name or not text:
            continue  # un-netted pad — nothing meaningful to say
        if is_column:
            dx, dy = 1.0, 0.0     # 1xN vertical header → labels to the right
        elif is_row:
            dx, dy = 0.0, 1.0     # 1xN horizontal header → labels below
            #                       (the ref designator's default slot is above)
        else:
            ox, oy = px - cx, py - cy
            if abs(ox) < eps and abs(oy) < eps:
                continue  # centered pad (thermal EP) — label would be under the body
            if abs(ox) >= abs(oy):
                dx, dy = (1.0 if ox > 0 else -1.0), 0.0
            else:
                dx, dy = 0.0, (1.0 if oy > 0 else -1.0)
        pad_half = pw / 2 if dx else ph / 2
        text_len = max(1, len(text)) * (_PIN_LABEL_ADV_MM / _PIN_LABEL_TEXT_SIZE_MM * size_mm)
        dist = pad_half + _PIN_LABEL_GAP_MM + text_len / 2
        lx, ly = sx + dx * dist, sy + dy * dist
        rx, ry = _rotate2(lx, ly, brot)
        wx, wy = bx + rx, by + ry
        labels.append(PinLabel(
            ref=part.ref, pad=pad_num, text=text, side="B" if back else "F", size_mm=size_mm,
            uuid=_deterministic_uuid(seed), pad_at=(sx, sy), pad_half=(pw / 2, ph / 2),
            out=(dx, dy), pin=pins[-1][0], at=(wx, wy),
            angle=readable_angle(*_rotate2(dx, dy, brot)), pins=pins))
    return labels


# --- Ref-des silk de-overlap (manufacturability floor) ----------------------

# Silk Reference designators are emitted at a fixed footprint-local offset
# (0, -1.5) above the body (see ``_emit_footprint``). On a tightly-packed
# multi-rail / multi-cluster board the recipe fans a whole channel's companions
# onto one IC edge; their courtyards clear (the pad-short + cluster-clearance
# guards see to that) but the designator TEXT boxes — wider than the 0402/0603
# bodies they label — collide, tripping KiCad's ``silk_overlap`` DRC (measured:
# tps65263 = 15 ref-vs-ref overlaps, all "Reference field of X || Reference
# field of Y"). This pass nudges only the colliding designators to a clear
# nearby slot. It is the silk analogue of the placer's manufacturability guards:
# a no-op when no designator overlaps (a clean board keeps the literal default ⇒
# byte-identical across runs), and honest about an unresolvable residual (a
# boxed-in designator stays at its default rather than wedging). Where designators
# DO collide it improves the board, including the golds (ams1117 / lmr33630 each
# carried one real silk_overlap this clears) — it moves only silk TEXT offsets,
# never part positions, so the placement-score gold validation is unaffected.
_REF_TEXT_SIZE_MM = 1.0
_REF_TEXT_THICK_MM = 0.15
# Per-glyph advance. KiCad's Newstroke advance plus inter-glyph gap runs a touch
# wider than one text size; we model the designator box deliberately LARGER than
# KiCad's actual stroke extent so "clears in our geometry" implies "clears in
# KiCad's silk DRC" — the de-overlap then over-separates rather than leaving a
# hairline residual KiCad still flags (calibrated against the tps65263 ground
# truth: KiCad's 15 ref-vs-ref overlaps are all caught, and a nudge that clears
# our box clears the real DRC).
_REF_TEXT_ADV_MM = 1.0
_REF_DEFAULT_OFFSET = (0.0, -1.5)
# Clearance folded into the overlap test so a nudged designator clears in KiCad's
# own silk DRC. Sized to catch every KiCad ref-vs-ref overlap on the calibration
# board (tps65263) while leaving every gold at zero overlaps (so still byte-id).
_REF_CLEAR_MARGIN_MM = 0.4
# Candidate footprint-local offsets, tried in order — default FIRST (above, then
# below the body) so a board with no collision keeps the literal default and is
# byte-identical. Then expanding radial rings, each ring vertical-biased (a
# designator reads best directly above/below its part), so a nudged designator
# stays as near and legible as the crowding allows. The far rings exist for the
# genuinely boxed-in case (tps65263's S-edge R5/R9/C10 cluster needs ~3.7 mm);
# without them a designator with no near slot stays overlapped. ``y`` is negative
# upward (KiCad's y-down board frame), matching the (0, -1.5) default.
def _ref_candidate_offsets() -> tuple[tuple[float, float], ...]:
    out: list[tuple[float, float]] = [(0.0, -1.5), (0.0, 1.5)]
    seen = set(out)
    for r in (2.6, 3.7, 4.8, 5.9, 7.0):
        for ang in (90, 270, 60, 120, 240, 300, 30, 150, 210, 330, 0, 180):
            a = math.radians(ang)
            # ``+ 0.0`` collapses IEEE negative zero (cos/sin of 90/270° rounds to
            # -0.0) so the emitted offset reads ``0`` not ``-0``.
            off = (round(r * math.cos(a), 2) + 0.0, round(-r * math.sin(a), 2) + 0.0)
            if off not in seen:
                seen.add(off)
                out.append(off)
    return tuple(out)


_REF_CANDIDATE_OFFSETS = _ref_candidate_offsets()


def _ref_text_box(ref: str, bx: float, by: float, brot: float,
                  off: tuple[float, float]) -> tuple[float, float, float, float]:
    """World AABB of ``ref``'s silk designator at footprint-local offset ``off``.

    The designator rides the footprint frame: its local offset rotates with the
    body (``_rotate2``), and at a 90/270° body rotation the text reads sideways
    so width/height swap. Width tracks the string length (a ~1.0·size advance per
    glyph plus the stroke thickness); height is one text size plus thickness.
    """
    adv = _REF_TEXT_ADV_MM
    w = max(len(ref), 1) * adv + 2 * _REF_TEXT_THICK_MM
    h = _REF_TEXT_SIZE_MM + 2 * _REF_TEXT_THICK_MM
    if round(brot) % 180 == 90:
        w, h = h, w
    dx, dy = _rotate2(off[0], off[1], brot)
    cx, cy = bx + dx, by + dy
    m = _REF_CLEAR_MARGIN_MM
    return (cx - w / 2 - m, cy - h / 2 - m, cx + w / 2 + m, cy + h / 2 + m)


def _aabb_overlap(a, b) -> bool:
    return not (a[2] <= b[0] or b[2] <= a[0] or a[3] <= b[1] or b[3] <= a[1])


def _resolve_ref_silk_offsets(parts: list[PartSpec]) -> dict[str, tuple[float, float]]:
    """Per-ref silk-designator offsets that de-overlap colliding designators.

    Greedy, default-first: walk the parts in spec order; for each, keep the
    default ``(0, -1.5)`` if its designator box clears every already-committed
    box, else take the first candidate offset that does. A board whose
    designators already clear gets every part at the default ⇒ the dict is empty
    ⇒ ``_emit_footprint`` writes the byte-identical literal. Returns only the
    NON-default offsets (refs absent from the dict keep the literal default).
    """
    # Designators only collide with others on the SAME silk side (KiCad's
    # silk_overlap DRC is per-layer), so commit boxes per side — a back-side
    # component's designator never nudges off a front one. An all-front board
    # (every gold + the corpus) uses one bucket ⇒ unchanged.
    committed: dict[str, list[tuple[float, float, float, float]]] = {}
    offsets: dict[str, tuple[float, float]] = {}
    for part in parts:
        side = "B" if part.layer.startswith("B.") else "F"
        seen = committed.setdefault(side, [])
        bx, by, brot = _effective_pose(part)
        chosen = None
        for off in _REF_CANDIDATE_OFFSETS:
            box = _ref_text_box(part.ref, bx, by, brot, off)
            if not any(_aabb_overlap(box, c) for c in seen):
                chosen = (off, box)
                break
        if chosen is None:                       # boxed-in: keep default, honest
            off = _REF_DEFAULT_OFFSET
            chosen = (off, _ref_text_box(part.ref, bx, by, brot, off))
        seen.append(chosen[1])
        if chosen[0] != _REF_DEFAULT_OFFSET:
            offsets[part.ref] = chosen[0]
    return offsets


