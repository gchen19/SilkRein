"""Power-net detection, rail-name mapping, and power-symbol emission.

Stage 1 landed the helper half (``power_symbol_for`` + ``POWER_SYMBOLS``);
Stage 3 added the emit half (``emit_power_symbol``); Phase 4g step 2
added :func:`find_pwr_flag_position` — the keepout-aware candidate
search that picks where a PWR_FLAG should sit relative to its rail.
"""
from __future__ import annotations

from collections.abc import Sequence
from typing import Optional

from silkrein.core import sexpr

from ..trace_solver import perpendicular_crosses as _perpendicular_crosses
from .bbox_touch import overlap_area
from .emit import escape
from .label_geometry import power_value_text_anchor
from .uuids import deterministic_uuid

POWER_SYMBOLS: dict[str, str] = {
    "GND":   "power:GND",
    "VCC":   "power:VCC",
    "VDD":   "power:VDD",
    "+5V":   "power:+5V",
    "+3V3":  "power:+3V3",
    "+3.3V": "power:+3V3",
    "+12V":  "power:+12V",
    "-12V":  "power:-12V",
    "+1V8":  "power:+1V8",
    "+1V0":  "power:+1V0",
}


#: SR-2263 — every symbol KiCad 10.0's stock ``power`` library draws (``power.kicad_symdir``,
#: 101 symbols) that the shared rail vocabulary (:mod:`net_roles`) also calls a supply or
#: a return: 88 names. With :data:`STOCK_RAIL_GLYPHS` ON ``power_symbol_for`` maps each to
#: ``power:<name>``, after the aliases above. The table stops at the 10 above otherwise,
#: and ``glue`` draws a net as glyphs only when this answers, so ``+3V0`` (76 pins on
#: the three solar sheets), ``VBUS`` (27, seven fixtures), ``+VDC``, ``+BATT`` and
#: ``VDDA`` ship as a plain label on every pin — six of solar_charger_full's LETHALs and
#: 25 of its HARDs are ``+3V0`` labels written across the neighbouring cap or over the
#: other pin's label.
#: Not here: the 12 stock names the vocabulary declines (``AC``, ``LINE``, ``NEUT``,
#: ``HT``, ``PRI_*``, ``VAC``, ``VD``, ``Vdrive``, the ``Earth_*`` variants) and
#: ``PWR_FLAG``; a rail with no stock glyph (``+VSYS``, ``VBAT``, ``AVDD``) is still a
#: label (SR-468's visible-name PWR_FLAG is the other lane).
STOCK_POWER_NAMES: frozenset[str] = frozenset({
    "+10V", "+12C", "+12L", "+12LF", "+12P", "+12V", "+12VA", "+15V",
    "+1V0", "+1V1", "+1V2", "+1V35", "+1V5", "+1V8", "+24V", "+28V",
    "+2V5", "+2V8", "+3.3V", "+3.3VA", "+3.3VADC", "+3.3VDAC", "+3.3VP", "+36V",
    "+3V0", "+3V3", "+3V8", "+48V", "+4V", "+5C", "+5F", "+5P",
    "+5V", "+5VA", "+5VD", "+5VL", "+5VP", "+6V", "+7.5V", "+8V",
    "+9V", "+9VA", "+BATT", "+VDC", "+VSW", "-10V", "-12V", "-12VA",
    "-15V", "-24V", "-2V5", "-36V", "-3V3", "-48V", "-5V", "-5VA",
    "-6V", "-8V", "-9V", "-9VA", "-BATT", "-VDC", "-VSW", "Earth",
    "GND", "GND1", "GND2", "GND3", "GNDA", "GNDD", "GNDPWR", "GNDREF",
    "GNDS", "VAA", "VBUS", "VCC", "VCCQ", "VCOM", "VDC", "VDD",
    "VDDA", "VDDF", "VEE", "VMEM", "VPP", "VS", "VSS", "VSSA",
})
_STOCK_BY_UPPER: dict[str, str] = {n.upper(): n for n in STOCK_POWER_NAMES}

#: SR-2263 — consult :data:`STOCK_POWER_NAMES`. OFF: measured on the 104 hand-reference
#: specs against main 59aea4e9 (per-sheet ``lex_after``, eyeball + production frames),
#: ON was 97 identical, 2 better (solar_charger_pd LETHAL 20 → 6, usb_front_end_c HARD
#: 12 → 0) and 3 worse — solar_charger_full LETHAL 20 → 32, solar_mcu_display 6 → 10,
#: adp5052 HARD 7 → 9 — and the lane's pre-registered gate is no LETHAL/HARD rise on any
#: corpus sheet. The new LETHALs are the glyphs themselves: on the three solar sheets
#: (above the 30-part size gate, so no sweep or rescue ladder runs) a ``+3V0`` glyph is
#: drawn 6.35 mm under a GND glyph on the same cap, or straight into the ``+5V`` glyph
#: and PWR_FLAG on the pin above (``inter_net_power_symbol_overlap`` ×7,
#: ``power_glyph_on_body`` +3, ``wire_over_power_glyph`` +2). Turning this ON is SR-2263's
#: remaining work: the rail-glyph placer has to see the neighbouring glyph first.
STOCK_RAIL_GLYPHS: bool = False


def power_symbol_for(net_name: str) -> Optional[str]:
    """Return a ``power:*`` lib_id if ``net_name`` matches a known rail, else None: the
    aliases in :data:`POWER_SYMBOLS` (exact, then case-insensitive), then — only with
    :data:`STOCK_RAIL_GLYPHS` ON — a stock symbol of the same name
    (:data:`STOCK_POWER_NAMES`, case-insensitive, SR-2263)."""
    if net_name in POWER_SYMBOLS:
        return POWER_SYMBOLS[net_name]
    upper = net_name.upper().strip()
    for key, lib_id in POWER_SYMBOLS.items():
        if upper == key.upper():
            return lib_id
    if not STOCK_RAIL_GLYPHS:
        return None
    stock = _STOCK_BY_UPPER.get(upper)
    return f"power:{stock}" if stock else None


def emit_power_symbol(
    lib_id: str, net_name: str, pos: tuple[float, float],
    rotation_deg: float, instance_uuid: str,
    sheet_uuid: str, seed: str,
    outward: tuple[float, float] = (0.0, 1.0),
    *, instance_path: Optional[str] = None,
    instance_project: str = "",
    show_value: Optional[bool] = None,
    value_at: tuple[float, float] | None = None,
    value_deg: int = 0,
) -> str:
    """Emit a power-symbol instance (``#PWR...``) anchored at ``pos``.

    Value text hidden for ``power:PWR_FLAG`` (plumbing primitive, carries no
    user-visible net name) and ``power:GND`` (the triangle is unambiguous;
    labeling it "GND" duplicates information and crowds adjacent symbols). Rail
    symbols (``VCC``, ``+3V3``, etc.) keep their Value visible since they all
    share the same up-arrow graphic and need the text to disambiguate.

    The Value text is placed along the glyph's extent for ``rotation_deg``
    (:func:`power_value_text_anchor`), so it lands past the arrow tip inside
    the box the placers and the scorer reserve for it. ``outward`` only
    positions the hidden Reference. ``value_deg`` is the text's own angle, which KiCad adds
    to the glyph's: 90 reads level at a lying glyph.
    """
    pwr_ref = f"#PWR_{seed}"
    is_flag = lib_id.endswith("PWR_FLAG")
    is_gnd = lib_id.endswith(":GND")
    # ``show_value`` overrides the per-glyph default: a fallback PWR_FLAG on an
    # unrecognised rail (SR-468) must KEEP its net name visible or the reader
    # loses the rail identity the glyph was standing in for.
    hide_value = (is_flag or is_gnd) if show_value is None else (not show_value)
    value_hide = " (hide yes)" if hide_value else ""
    # Rail-symbol Value anchor sits past the arrow tip ALONG THE GLYPH'S OWN
    # EXTENT for ``rotation_deg`` (SR-2230) — the one place every placer and the
    # scorer model the text (``bboxes_for_power_symbol_rotations``). It used to
    # follow ``outward``, which is the pin's direction, not the glyph's: the
    # two agree only when the rotation was picked to match, so a lateral pin
    # kept at rot 0 (or a glyph a later pass re-rotated) drew its net name
    # beside the arrow's base, on the anchor row, inside nobody's box.
    ox, oy = outward
    val_anchor = power_value_text_anchor(net_name, pos, int(rotation_deg), lib_id=lib_id)
    if value_at is not None:            # SR-2387: the emitter found the above slot taken
        val_anchor = value_at
    # Reference is always hidden (it's auto-generated #PWR_*) so position
    # doesn't matter for legibility — just put it adjacent but off the arrow.
    ref_anchor = (pos[0] - ox * 3.0, pos[1] - oy * 3.0)
    return (
        f"\t(symbol\n"
        f'\t\t(lib_id "{lib_id}")\n'
        f"\t\t(at {pos[0]:.4f} {pos[1]:.4f} {int(rotation_deg)})\n"
        f"\t\t(unit 1)\n"
        f"\t\t(exclude_from_sim no)\n"
        f"\t\t(in_bom yes)\n"
        f"\t\t(on_board yes)\n"
        f"\t\t(dnp no)\n"
        f"\t\t(fields_autoplaced yes)\n"
        f'\t\t(uuid "{instance_uuid}")\n'
        f'\t\t(property "Reference" "{sexpr.escape(pwr_ref)}"\n'
        f"\t\t\t(at {ref_anchor[0]:.4f} {ref_anchor[1]:.4f} 0)\n"
        f"\t\t\t(effects (font (size 1.27 1.27)) (hide yes))\n"
        f"\t\t)\n"
        f'\t\t(property "Value" "{escape(net_name)}"\n'
        f"\t\t\t(at {val_anchor[0]:.4f} {val_anchor[1]:.4f} {value_deg})\n"
        f"\t\t\t(effects (font (size 1.27 1.27)){value_hide})\n"
        f"\t\t)\n"
        f'\t\t(pin "1" (uuid "{deterministic_uuid(f"pwrpin/{seed}")}"))\n'
        f"\t\t(instances\n"
        f'\t\t\t(project "{escape(instance_project)}"\n'
        f'\t\t\t\t(path "{instance_path if instance_path is not None else f"/{sheet_uuid}"}"\n'
        f'\t\t\t\t\t(reference "{sexpr.escape(pwr_ref)}")\n'
        f"\t\t\t\t\t(unit 1)\n"
        f"\t\t\t\t)\n"
        f"\t\t\t)\n"
        f"\t\t)\n"
        f"\t)"
    )


def _bboxes_overlap(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    *, margin: float = 0.01,
) -> bool:
    """True iff axis-aligned bboxes ``a`` and ``b`` overlap (with margin)."""
    return not (
        a[2] <= b[0] + margin
        or b[2] <= a[0] + margin
        or a[3] <= b[1] + margin
        or b[3] <= a[1] + margin
    )


def _segment_crosses_bbox(
    p1: tuple[float, float], p2: tuple[float, float],
    bbox: tuple[float, float, float, float], *, margin: float = 0.01,
) -> bool:
    """True iff the axis-aligned segment from ``p1`` to ``p2`` enters
    ``bbox``. Specialized for horizontal/vertical segments (which is
    all our flag-to-rail wires are) — diagonal handling would need a
    proper segment-bbox clip.
    """
    x0, y0, x1, y1 = bbox
    # Both endpoints inside → crossing (touches interior).
    def _inside(p: tuple[float, float]) -> bool:
        return (x0 + margin <= p[0] <= x1 - margin
                and y0 + margin <= p[1] <= y1 - margin)
    if _inside(p1) or _inside(p2):
        return True
    if abs(p1[1] - p2[1]) < 1e-6:
        # Horizontal segment at y = p1[1].
        y = p1[1]
        if y <= y0 + margin or y >= y1 - margin:
            return False
        sx, ex = sorted([p1[0], p2[0]])
        return sx < x1 - margin and ex > x0 + margin
    if abs(p1[0] - p2[0]) < 1e-6:
        # Vertical segment at x = p1[0].
        x = p1[0]
        if x <= x0 + margin or x >= x1 - margin:
            return False
        sy, ey = sorted([p1[1], p2[1]])
        return sy < y1 - margin and ey > y0 + margin
    # Diagonal — conservative reject; in practice rail-to-flag wires
    # are always axis-aligned (rail outward + perp candidates produce
    # cardinal segments).
    return False


def find_pwr_flag_position(
    rail_anchor: tuple[float, float],
    rail_outward: tuple[float, float],
    *,
    obstacles: list[tuple[float, float, float, float]],
    body_bboxes: list[tuple[float, float, float, float]],
    power_symbol_bboxes: Optional[list[tuple[float, float, float, float]]] = None,
    soft_obstacles: Optional[list[tuple[float, float, float, float]]] = None,
    stub_length: float,
) -> tuple[tuple[float, float], int, bool]:
    """Pick the PWR_FLAG anchor that clears bodies, pin_text, and peer
    power_symbols — AND whose connecting wire doesn't cut through any
    body or power-symbol glyph.

    Phase 4g step 2 — the legacy emitter always placed the flag at
    ``rail_anchor + (stub_length, 0)``. For any chip whose pins point
    LEFT (body on the right of the pin column — connectors, SOIC
    stand-ins) that lands the flag INSIDE the body's pin_text zone.

    Candidates, in order (perpendicular first — the rail's own glyph
    extends ALONG ``rail_outward``, so placing the flag past the
    arrow tip puts the connecting wire ALONG the rail's bbox axis,
    bisecting the glyph visually. Perpendicular placement makes the
    wire orthogonal to the rail's glyph, so it doesn't overlap):

    1. ``rail_anchor + perp_CW(rail_outward) * stub_length`` — 90°
       clockwise of outward. Wire from rail anchor goes perpendicular
       to the rail's glyph axis; no visual bisection.
    2. ``rail_anchor + perp_CCW(rail_outward) * stub_length`` — same
       direction, opposite side.
    3. ``rail_anchor + rail_outward * 2 * stub_length`` — past the
       rail arrow tip. The connecting wire runs through the rail's
       own glyph bbox and through the PWR_FLAG glyph bbox; works
       electrically but looks like the wire bisects both. Reserved
       for when perpendiculars are blocked.
    4. ``rail_anchor + (stub_length, 0)`` — legacy +X fallback.

    Returns ``(flag_pos, cleared)``. ``cleared=True`` means the chosen
    candidate didn't overlap any obstacle AND its connecting wire
    didn't cut a body or power-symbol glyph; ``False`` means we fell
    back to (4) without finding a clear slot — caller should warn.

    ``obstacles`` is the combined HARD pool: bodies + pin_text +
    already-emitted power_symbol bboxes. ``body_bboxes`` is the
    body-only subset used for wire-crossing. ``power_symbol_bboxes``
    is the power-symbol-only subset; the connecting wire must not
    cross any of these glyph interiors EXCEPT the rail's own bbox
    (which the wire necessarily touches at the anchor edge).
    """
    ox, oy = rail_outward
    # PWR_FLAG glyph bbox at rot=0 (the emitter's fixed Tier-1 rotation
    # for PWR_FLAG). The diamond extends ~3.04 mm "along" the anchor's
    # outward axis and ~3.03 mm "lateral" — asymmetric. A symmetric
    # square keepout (the earlier 1.5 mm version) missed cases where
    # the asymmetric tail of the rendered glyph poked into a neighbour
    # pin's pin_text bbox (mixed_orientations GND PWR_FLAG touching
    # pin 9 was the smoking gun). Use the actual rendered extent plus
    # a 0.5 mm visual margin.
    _FLAG_ALONG_MM = 3.04
    _FLAG_LATERAL_HALF_MM = 3.03 / 2.0
    _FLAG_MARGIN_MM = 0.5

    def _bbox_at(pos: tuple[float, float],
                 rot: int = 0) -> tuple[float, float, float, float]:
        """PWR_FLAG glyph bbox at ``rot`` ∈ {0, 90, 180, 270}.

        The diamond extends ALONG the rotation axis from the anchor:
        rot=0 → UP (-Y), rot=180 → DOWN (+Y), rot=90 → LEFT (-X),
        rot=270 → RIGHT (+X). Pin-1 (the wire connection) is at
        the anchor regardless of rotation. We add a 0.5 mm visual
        margin around the rendered extent.
        """
        a = _FLAG_ALONG_MM + _FLAG_MARGIN_MM
        hl = _FLAG_LATERAL_HALF_MM + _FLAG_MARGIN_MM
        if rot == 0:
            return (pos[0] - hl, pos[1] - a,  pos[0] + hl, pos[1])
        if rot == 90:
            return (pos[0] - a,  pos[1] - hl, pos[0],       pos[1] + hl)
        if rot == 180:
            return (pos[0] - hl, pos[1],      pos[0] + hl, pos[1] + a)
        # rot == 270
        return (pos[0],       pos[1] - hl, pos[0] + a,  pos[1] + hl)

    def _flag_bbox_clear(pos: tuple[float, float], rot: int = 0) -> bool:
        bb = _bbox_at(pos, rot)
        return not any(_bboxes_overlap(bb, ob) for ob in obstacles)

    def _flag_soft_overlap_count(pos: tuple[float, float],
                                  rot: int = 0) -> int:
        """Count soft (pin_text) obstacle overlaps. Cosmetic — used as
        a tiebreak when no hard-clear candidate exists. Pin_text is
        the rendered pin name INSIDE the chip body; a flag diamond
        grazing it looks crowded but doesn't cause an electrical or
        topology bug. The alternative — past-arrow-tip on Y-axis
        outward — draws the wire THROUGH the rail's own glyph,
        which is far worse visually."""
        if not soft_obstacles:
            return 0
        bb = _bbox_at(pos, rot)
        return sum(1 for ob in soft_obstacles if _bboxes_overlap(bb, ob))

    # Rail's OWN body bbox (the GND triangle / VCC arrow connected at
    # rail_anchor) extends 4 mm along rail_outward when |oy|>=0.5 (the
    # L-detour case — sym_outward in sch_writer is set to (0, conv_oy)
    # which IS the body extension direction). For |oy|<0.5 (straight
    # path), the body extends perpendicular to rail_outward, so a
    # wire along rail_outward doesn't enter it.
    _OWN_BODY_ALONG_MM = 4.0
    _OWN_BODY_LATERAL_HALF_MM = 1.3
    own_body_bbox: Optional[tuple[float, float, float, float]] = None
    if abs(oy) >= 0.5:
        bx0 = rail_anchor[0] - _OWN_BODY_LATERAL_HALF_MM
        bx1 = rail_anchor[0] + _OWN_BODY_LATERAL_HALF_MM
        if oy > 0:  # GND-style, body extends +Y from anchor
            by0 = rail_anchor[1]
            by1 = rail_anchor[1] + _OWN_BODY_ALONG_MM
        else:       # rail-style (VCC, +3V3, …), body extends -Y
            by0 = rail_anchor[1] - _OWN_BODY_ALONG_MM
            by1 = rail_anchor[1]
        own_body_bbox = (bx0, by0, bx1, by1)

    def _wire_clear(pos: tuple[float, float]) -> bool:
        """Connecting wire from rail_anchor to pos must not cut any
        chip body bbox, nor the RAIL'S OWN body bbox (the glyph of
        the GND triangle / rail arrow extending from the anchor).
        The own-body check is the one that distinguishes a clean
        perpendicular candidate from a past-arrow-tip wire that
        bisects its own glyph — the prior version only checked
        chip bodies and let the wire pass freely through its own
        rail symbol."""
        for bb in body_bboxes:
            if _segment_crosses_bbox(rail_anchor, pos, bb):
                return False
        if own_body_bbox is not None and _segment_crosses_bbox(
            rail_anchor, pos, own_body_bbox,
        ):
            return False
        return True

    def _candidate_bisects_own_glyph(pos: tuple[float, float]) -> bool:
        """True if the wire from rail_anchor to ``pos`` runs ALONG
        the rail's glyph extent axis, which would draw the wire
        through the rail's own body. Rails (VCC, +3V3, etc.) and GND
        symbols always emit at rot=0 — their glyphs extend along ±Y
        from the anchor. A wire from the anchor in the ±Y direction
        therefore travels INTO the glyph; a wire in the ±X direction
        travels ALONG the glyph's bbox edge (at the anchor's y)
        which is visually clean.

        Detects the bad case: ``pos`` shares the rail's x AND lies
        at a different y. Used to skip past-arrow-tip candidates on
        rotated chips (where rail_outward is ±Y) while leaving
        unrotated chips alone (rail_outward is ±X, past-arrow-tip
        wire grazes the bbox edge harmlessly).
        """
        return abs(pos[0] - rail_anchor[0]) < 0.01 and abs(pos[1] - rail_anchor[1]) > 0.01

    def _wire_clear_of_own_flag(pos: tuple[float, float], rot: int) -> bool:
        """The connecting wire (rail_anchor → ``pos``) must not enter
        the flag's OWN body bbox at ``rot``. The flag diamond is
        offset FROM the anchor along the rotation axis: at rot=0
        the body extends -Y, at rot=180 +Y, etc. When the wire
        approaches the anchor from the SAME side the body extends
        toward, the wire bisects the diamond visually — exactly
        the regression that surfaced on decoupler_chain
        (+3V3 PWR_FLAG at rot=0 with the wire coming from above)."""
        return not _segment_crosses_bbox(rail_anchor, pos, _bbox_at(pos, rot))

    def _candidate_clear(pos: tuple[float, float], rot: int = 0) -> bool:
        return (_flag_bbox_clear(pos, rot)
                and _wire_clear(pos)
                and _wire_clear_of_own_flag(pos, rot))

    # Perpendiculars (CW = -90° in screen, CCW = +90°). Right-hand
    # rotation in screen coords (Y-down): CW = (oy, -ox), CCW = (-oy, ox).
    cw  = (oy, -ox)
    ccw = (-oy, ox)

    past_arrow_tip = (
        rail_anchor[0] + ox * 2 * stub_length,
        rail_anchor[1] + oy * 2 * stub_length,
    )
    # Past-arrow-tip places the wire ALONG the rail's outward axis.
    # When ``rail_outward`` is Y-axis aligned (rotated chip case),
    # this is the SAME axis the rail's glyph extends at rot=0 (rail
    # arrow points UP at rot=0 → -Y axis; GND triangle points DOWN
    # at rot=0 → +Y axis). In both sub-cases the past-arrow-tip wire
    # bisects the rail's own glyph visually. Skip the past-arrow-tip
    # candidate in that case so perpendicular wins. For X-axis
    # ``rail_outward`` (unrotated chip), past-arrow-tip wire is X-
    # axis — perpendicular to the rail's glyph axis (Y), grazes the
    # bbox edge at the anchor's y, visually fine.
    perp_cw = (rail_anchor[0] + cw[0] * stub_length,
               rail_anchor[1] + cw[1] * stub_length)
    perp_ccw = (rail_anchor[0] + ccw[0] * stub_length,
                rail_anchor[1] + ccw[1] * stub_length)
    candidates: list[tuple[float, float]] = []
    if abs(oy) < 0.5:  # X-axis outward — past-arrow-tip is safe
        candidates.append(past_arrow_tip)
    candidates.append(perp_cw)
    candidates.append(perp_ccw)
    if abs(oy) >= 0.5:
        # Y-axis outward: keep past-arrow-tip as a LAST resort after
        # both perpendiculars are blocked. Visually it bisects, but
        # an unconnected PWR_FLAG fails ERC; better an ugly glyph
        # than no flag.
        candidates.append(past_arrow_tip)
    fallback = (rail_anchor[0] + stub_length, rail_anchor[1])

    # Phase 4g-followup: each candidate is tried at rot=0 AND rot=180.
    # The PWR_FLAG diamond is asymmetric — at rot=0 it extends UP
    # from anchor, at rot=180 it extends DOWN. When a perp anchor's
    # rot=0 bbox grazes pin_text above, rot=180 (diamond pointing
    # DOWN) lands in the open space below the chip and clears.
    # rot=90/270 (diamond pointing LATERALLY) is reserved for future
    # work — would conflict with the rail's own body along ±X.
    flag_rotations = (0, 180)
    for cand in candidates:
        for rot in flag_rotations:
            if _candidate_clear(cand, rot):
                return cand, rot, True

    # No hard-clear (pos, rot) combo. Pick the candidate with the
    # FEWEST soft (pin_text) overlaps among those that still pass
    # the HARD checks (no body crossing, no body/peer-power-symbol
    # bbox overlap). Soft overlaps are cosmetic — a flag diamond
    # grazing a pin name is tractable; a wire visibly through a
    # power glyph (own-body wire crossing) reads as broken topology.
    #
    # Crucially, this branch must run for X-axis outward too — the
    # legacy +X fallback (when even past-arrow-tip is blocked, e.g.
    # by an adjacent cap body) used to land the PWR_FLAG INSIDE the
    # chip's own body, which is worse than any pin_text overlap.
    if soft_obstacles is not None:
        all_candidates = candidates  # past-arrow-tip + perp_cw + perp_ccw
        scored: list[tuple[int, tuple[float, float], int]] = []
        for cand in all_candidates:
            for rot in flag_rotations:
                bb = _bbox_at(cand, rot)
                hard_obstacles_hit = sum(
                    1 for ob in obstacles if _bboxes_overlap(bb, ob)
                    and ob not in (soft_obstacles or [])
                )
                if hard_obstacles_hit > 0:
                    continue
                if not _wire_clear(cand):
                    continue
                if not _wire_clear_of_own_flag(cand, rot):
                    continue
                scored.append(
                    (_flag_soft_overlap_count(cand, rot), cand, rot)
                )
        if scored:
            scored.sort(key=lambda t: t[0])
            _score, chosen, chosen_rot = scored[0]
            return chosen, chosen_rot, _score == 0

    for rot in flag_rotations:
        if _candidate_clear(fallback, rot):
            return fallback, rot, True
    return fallback, 0, False


# --- SR-1550: a driver flag anchored on a PIN goes past the net's label ---------

# PWR_FLAG glyph extent (the same numbers ``find_pwr_flag_position`` uses):
# the diamond reaches ~3.04 mm along its rotation axis from the pin and
# ~3.03 mm across it; 0.5 mm of visual margin on top.
_PWR_FLAG_ALONG_MM = 3.04
_PWR_FLAG_LATERAL_HALF_MM = 3.03 / 2.0
_PWR_FLAG_MARGIN_MM = 0.5


def pwr_flag_glyph_bbox(
    pos: tuple[float, float], rot: int,
) -> tuple[float, float, float, float]:
    """Rendered bbox (+ margin) of a ``power:PWR_FLAG`` whose pin sits at
    ``pos`` at ``rot`` ∈ {0, 90, 180, 270}. The diamond extends UP (-Y) at 0,
    LEFT (-X) at 90, DOWN (+Y) at 180, RIGHT (+X) at 270; the pin is at the
    anchor regardless."""
    a = _PWR_FLAG_ALONG_MM + _PWR_FLAG_MARGIN_MM
    hl = _PWR_FLAG_LATERAL_HALF_MM + _PWR_FLAG_MARGIN_MM
    x, y = pos
    if rot == 0:
        return (x - hl, y - a, x + hl, y)
    if rot == 90:
        return (x - a, y - hl, x, y + hl)
    if rot == 180:
        return (x - hl, y, x + hl, y + a)
    return (x, y - hl, x + a, y + hl)


def _flag_rot_along(u: tuple[float, float]) -> int:
    """The PWR_FLAG rotation whose diamond extends along the unit ``u``."""
    if abs(u[0]) > 0.5:
        return 90 if u[0] < 0 else 270
    return 0 if u[1] < 0 else 180


def find_pwr_flag_position_past_label(
    net_name: str,
    pin_tip: tuple[float, float],
    outward: tuple[float, float],
    *,
    labels: Sequence[tuple[str, tuple[float, float], int]],
    hard_bboxes: Sequence[tuple[float, float, float, float]],
    wire_segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
    point_obstacles: Sequence[tuple[float, float]],
    grid: float,
    font_size_mm: float = 1.27,
    char_width_ratio: float = 0.85,
    max_stub_mm: float = 25.0,
    pos_blocked=None,
) -> tuple[tuple[float, float], int, tuple[float, float]] | None:
    """Place a driver PWR_FLAG for a net whose only anchor is a chip PIN.

    SR-1550: the SR-1092 completeness pass anchors such a flag on the pin tip and
    the legacy stub then goes +X blind — on a left-facing pin that is the pin
    trunk at the body edge (``power_glyph_on_body`` LETHAL on every one of
    solar_charger's injected flags), and on a right-facing pin it is the
    label's own anchor, where any wire threading the pin column runs through
    the diamond (``wire_over_power_glyph``).

    The net already carries a label on a stub leaving ``pin_tip`` along
    ``outward``; the flag belongs PAST that label's text, on the same row,
    with the stub extended to reach it::

        body ]──pin──────+3V0──────◇

    Candidates: the first few ``grid`` steps beyond the label's text extent
    along ``outward``; at each, the diamond first continues ALONG the row
    (it is narrower than one pin pitch, so it never enters a neighbouring
    row's wire) and then the two perpendiculars. A candidate is accepted
    when its glyph bbox clears every ``hard_bboxes`` entry, no wire in
    ``wire_segments`` crosses the glyph (the net's own colinear stub is
    exempt — same net, no short), the extension wire threads no
    ``point_obstacles`` pin, and ``pos_blocked(pos)`` (if given) is False.

    A net that is WIRED at this pin (no label on the stub — the 2-node
    ``wire`` strategy, the drawn nets) gets the same treatment from the pin
    tip: two grid units outward, then the same search.

    Returns ``(flag_pos, flag_rot, wire_from)`` — the extension wire runs
    ``wire_from`` (the label anchor, or the pin tip) → ``flag_pos`` — or
    ``None`` when no candidate is legal (caller keeps its previous
    behaviour).
    """
    ux, uy = outward
    if abs(ux) < 0.5 and abs(uy) < 0.5:
        return None
    ux, uy = (1.0 if ux > 0.5 else -1.0 if ux < -0.5 else 0.0,
              1.0 if uy > 0.5 else -1.0 if uy < -0.5 else 0.0)
    if ux and uy:
        return None
    # The net's label on the ray from the pin tip along ``outward``.
    best: tuple[float, tuple[float, float]] | None = None
    for lbl_net, (lx, ly), _rot in labels:
        if lbl_net != net_name:
            continue
        dx, dy = lx - pin_tip[0], ly - pin_tip[1]
        along = dx * ux + dy * uy
        perp = abs(dx * uy) + abs(dy * ux)
        if perp > 0.05 or along < -0.05 or along > max_stub_mm:
            continue
        if best is None or along < best[0]:
            best = (along, (lx, ly))
    if best is not None:
        # Past the label's text (plus a grid of air), on the same stub.
        label_anchor = best[1]
        text_len = len(net_name) * font_size_mm * char_width_ratio
        steps0 = int(-(-(text_len + 1.0) // grid))  # ceil
    else:
        # A wired net (no label on this stub): extend the pin outward and
        # hang the flag two grid units out, clear of the tip's own stub.
        label_anchor = pin_tip
        steps0 = 2
    rot_along = _flag_rot_along((ux, uy))
    rot_perp = (0, 180) if ux else (90, 270)

    def _on_ray(seg) -> bool:
        (ax, ay), (bx, by) = seg
        for (px, py) in ((ax, ay), (bx, by)):
            dx, dy = px - pin_tip[0], py - pin_tip[1]
            if abs(dx * uy) + abs(dy * ux) > 0.05:
                return False
        return True

    for k in range(steps0, steps0 + 7):
        # ``label_anchor`` is already a grid point (the stub end); stepping
        # whole ``grid`` units along the ray keeps the flag pin on-grid and on
        # the row, so no re-snap (an absolute snap would drift the row).
        pos = (round(label_anchor[0] + ux * k * grid, 4),
               round(label_anchor[1] + uy * k * grid, 4))
        if pos_blocked is not None and pos_blocked(pos):
            continue
        # The extension wire must not thread a pin tip (net merge).
        hit = False
        for (px, py) in point_obstacles:
            dx, dy = px - label_anchor[0], py - label_anchor[1]
            along = dx * ux + dy * uy
            perp = abs(dx * uy) + abs(dy * ux)
            if perp < 0.1 and 0.1 < along < k * grid - 0.1:
                hit = True
                break
        if hit:
            continue
        for rot in (rot_along, *rot_perp):
            bb = pwr_flag_glyph_bbox(pos, rot)
            if any(_bboxes_overlap(bb, ob) for ob in hard_bboxes):
                continue
            if any(not _on_ray(seg) and _segment_crosses_bbox(seg[0], seg[1], bb)
                   for seg in wire_segments):
                continue
            return pos, rot, label_anchor
    return None


# --- SR-1101: keep a power glyph off a FOREIGN body (the LETHAL repair) --------

_overlap_area = overlap_area  # SR-2400: the shared, touch-tolerant overlap


def owning_body_ref(
    pin_pos: tuple[float, float],
    body_bboxes: dict[str, tuple[float, float, float, float]],
) -> str | None:
    """The ref of the body a pin at ``pin_pos`` reads as belonging to.

    Emitter-side mirror of ``boundary_score._build_pin_owning_body``: the
    CHEBYSHEV-closest body bbox, or ``None`` when every body is farther than
    that function's ``_BODY_NEAR_PIN_TOL_MM``. Ties break on iteration order in
    both places (``dist < best``, so the first body wins), and ``body_bboxes``
    is built in ``placed`` order, so the two agree on the sheets that matter.

    This is NOT "the part the pin belongs to" — on a crowded sheet a
    NEIGHBOUR's body can be closer to a pin than its own part's, which is
    exactly the case the caller needs to know about (see
    :func:`glyph_on_foreign_body`).
    """
    from .boundary_score import _BODY_NEAR_PIN_TOL_MM

    best_ref: str | None = None
    best_dist: float | None = None
    px, py = pin_pos
    for ref, (bx0, by0, bx1, by1) in body_bboxes.items():
        dist = max(0.0, bx0 - px, px - bx1, by0 - py, py - by1)
        if best_dist is None or dist < best_dist:
            best_dist, best_ref = dist, ref
    if best_dist is None or best_dist > _BODY_NEAR_PIN_TOL_MM:
        return None
    return best_ref


def glyph_on_foreign_body(
    net_name: str,
    lib_id: str,
    pos: tuple[float, float],
    body_bboxes: dict[str, tuple[float, float, float, float]],
    net_refs: frozenset[str] | set[str],
    net_pin_positions: Sequence[tuple[float, float]] = (),
    *,
    rotation_deg: int = 0,
) -> str | None:
    """The ref of a FOREIGN body the glyph at ``pos`` would sit on, else ``None``.

    Emitter-side mirror of the scorer's LETHAL ``POWER_GLYPH_ON_BODY``
    (``boundary_score``: a rail glyph on a compact foreign body "reads as the
    rail bonded to the part" — a visual short). It reproduces all of that
    detector's exemptions, so the emitter never relocates a glyph the scorer
    would not have flagged — a pointless relocation is not free, it lengthens
    the connecting wire and can rake something else.

    * **own-net bodies** — a glyph on a part that has a pin on the glyph's own
      net is the intended bond, not a short. The scorer's index
      (``_build_body_net_index``) is **geometric**, not by ref: a body carries
      whatever nets sit on the pins it OWNS by :func:`owning_body_ref`. So a
      neighbour whose body happens to be the closest thing to one of this
      net's pins is exempt too — pass those pins as ``net_pin_positions``.
      (Measured: pic_programmer's R10 body is closer to U2.14 than U2's own
      gate triangle is, so the scorer scores the VCC glyph there
      ``structural_pin_label``/cosmetic, not lethal.)
    * **connector-style bodies** — long-thin outlines (aspect >= the scorer's
      ``_CONNECTOR_BODY_ASPECT_THRESHOLD``) whose symbols draw pin labels
      inside the outline;
    * **sub-cosmetic grazes** — below ``DEFAULT_COSMETIC_AREA_THRESHOLD_MM2``.

    Thresholds are imported from ``boundary_score`` rather than restated, so
    emitter and scorer cannot drift apart.
    """
    from .boundary_score import (
        _CONNECTOR_BODY_ASPECT_THRESHOLD,
        DEFAULT_COSMETIC_AREA_THRESHOLD_MM2,
    )
    from .label_geometry import bboxes_for_power_symbol_rotations

    glyph = bboxes_for_power_symbol_rotations(
        net_name, pos, lib_id=lib_id,
    ).get(rotation_deg)
    if glyph is None:
        return None
    exempt = set(net_refs)
    for pin_pos in net_pin_positions:
        owner = owning_body_ref(pin_pos, body_bboxes)
        if owner is not None:
            exempt.add(owner)
    for ref, bb in body_bboxes.items():
        if ref in exempt:
            continue
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        if w <= 0.0 or h <= 0.0:
            continue
        if max(w, h) / min(w, h) >= _CONNECTOR_BODY_ASPECT_THRESHOLD:
            continue
        if _overlap_area(glyph, bb) >= DEFAULT_COSMETIC_AREA_THRESHOLD_MM2:
            return ref
    return None


def repair_glyph_cell(
    net_name: str,
    lib_id: str,
    pin_pos: tuple[float, float],
    outward: tuple[float, float],
    grid_mm: float,
    candidate_ks: Sequence[int],
    chosen_k: int,
    body_bboxes: dict[str, tuple[float, float, float, float]],
    net_refs: frozenset[str] | set[str],
    net_pin_positions: Sequence[tuple[float, float]],
    foreign_segments: Sequence[tuple[tuple[float, float], tuple[float, float]]],
) -> int:
    """Which outward cell the power glyph for this pin should actually take.

    The legacy placement searches outward from the pin for a cell clear of PINS
    and LABEL STUBS and never looks at BODIES, so on a crowded auto-placed
    sheet ``chosen_k`` can put the glyph squarely on a neighbour's body — the
    scorer's LETHAL ``POWER_GLYPH_ON_BODY`` visual short.

    Returns the SMALLEST ``k`` in ``candidate_ks`` (cells the legacy search
    already cleared) that both clears every foreign body and whose longer
    ``pin -> glyph`` wire crosses neither a body nor one of
    ``foreign_segments`` (other nets' already-known wires). When ``chosen_k``
    is already body-clean, or when no candidate satisfies both, ``chosen_k`` is
    returned UNCHANGED — this is a repair, not a placement policy, and a repair
    that cannot improve the sheet must not touch it.

    Both halves are load-bearing, measured on the legacy engine:

    * without the repair, pic_programmer carries SR-1042's extra
      ``power_glyph_on_body`` (lex lethal 24 -> 25);
    * without the wire test, the repair clears rc_lowpass's
      ``power_glyph_on_body`` but buys a second ``wire_through_body`` plus an
      ``inter_net_wire_crossing`` — lethal 2 -> 3, a net LOSS.
    """
    from .geometry import segment_crosses_bbox

    def _pos(k: int) -> tuple[float, float]:
        return (pin_pos[0] + outward[0] * grid_mm * k,
                pin_pos[1] + outward[1] * grid_mm * k)

    if glyph_on_foreign_body(net_name, lib_id, _pos(chosen_k), body_bboxes,
                             net_refs, net_pin_positions) is None:
        return chosen_k
    for k in candidate_ks:
        tip = _pos(k)
        if glyph_on_foreign_body(net_name, lib_id, tip, body_bboxes,
                                 net_refs, net_pin_positions) is not None:
            continue
        if any(segment_crosses_bbox(pin_pos, tip, bb)
               for bb in body_bboxes.values()):
            continue
        if any(_perpendicular_crosses((pin_pos, tip), seg)
               for seg in foreign_segments):
            continue
        return k
    return chosen_k
