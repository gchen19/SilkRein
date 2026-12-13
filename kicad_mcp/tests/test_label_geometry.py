"""Seam 3 — label / power-symbol bbox geometry tests.

Atomic tests for :func:`bboxes_for_label_rotations` and
:func:`bboxes_for_power_symbol_rotations`. The two helpers compute
the rendered-footprint bbox of a label-class item or a power symbol
at each of the four legal rotations (0/90/180/270), parameterized
by anchor, kind, and per-kind extent constants.

Both helpers used to live as underscored private helpers inside
``annotation_collisions``, even though three separate modules
(``obstacle_pool_parser``, ``trace_solver.cluster_optimizer``,
``sch_writer``) imported them. They're pure functions over a small
parameter space — exactly the shape that benefits most from atomic
unit tests.

These tests pin:

- The asymmetric cap/descender ratio on plain labels (KiCad's text
  rendering puts the anchor at the baseline, not at the bbox center).
- The hex-glyph symmetric extent for global / hier labels.
- justify=left vs justify=right swapping the extent direction across
  the anchor.
- Rail-net dispatch (``+3V3`` vs ``GND``) flipping the body's Y axis
  at rot=0.
- PWR_FLAG's directional diamond geometry at each rotation.
"""
from __future__ import annotations

from kicad_mcp.authoring.sch.label_geometry import (
    GLOBAL_LABEL_ARROW_LENGTH_MM,
    GLOBAL_LABEL_LATERAL_MM,
    LABEL_CONNECTION_PAD_MM,
    PWR_FLAG_ALONG_MM,
    PWR_FLAG_LATERAL_MM,
    bboxes_for_label_rotations,
    bboxes_for_power_symbol_rotations,
    is_rail_net,
)


# --- 1. Rail-net dispatch ---------------------------------------------------


def test_plus_prefix_recognized_as_rail():
    """All ``+`` prefixed names are rails regardless of body."""
    for name in ("+3V3", "+5V", "+12V", "+VBAT_PROTECTED"):
        assert is_rail_net(name), name


def test_well_known_rail_names_recognized():
    """The canonical Vxx rail names register as rails even without
    the ``+`` prefix — solar_charger's ``VBUS`` is the canary."""
    for name in ("VCC", "VDD", "VEE", "VBUS", "VBAT", "VSYS"):
        assert is_rail_net(name), name


def test_gnd_and_arbitrary_nets_are_not_rails():
    """GND and signal nets fall back to GND-style geometry
    (body extends DOWN at rot=0)."""
    for name in ("GND", "AGND", "DGND", "SIG", "MCU_RST", "I2C_SCL"):
        assert not is_rail_net(name), name


def test_case_insensitive_rail_lookup():
    """Real specs sometimes use ``vcc`` lowercase — the dispatch
    must still pick up the rail style."""
    assert is_rail_net("vcc")
    assert is_rail_net("Vdd")


# --- 2. bboxes_for_label_rotations — plain label ---------------------------


def test_plain_label_returns_all_four_rotations():
    """The helper must return exactly the keys 0/90/180/270 — the
    resolver iterates them by index."""
    boxes = bboxes_for_label_rotations(
        "SIG", (10.0, 20.0), font_size_mm=1.27,
    )
    assert set(boxes) == {0, 90, 180, 270}


def test_plain_label_rot0_extends_right_when_justify_left():
    """``justify="left"`` at rot=0 extends text in +X. Anchor at the
    LEFT edge of the text bbox; x1 = ax + text_width."""
    boxes = bboxes_for_label_rotations(
        "ABCD", (10.0, 20.0), font_size_mm=1.27,
        connection_pad_mm=0.0,
    )
    x0, y0, x1, y1 = boxes[0]
    # Without connection pad, anchor sits at x=10.0 on the left edge.
    assert abs(x0 - 10.0) < 1e-9
    assert x1 > 10.0


def test_plain_label_rot0_with_justify_right_extends_left():
    """``justify="right"`` at rot=0 extends text in -X. Anchor sits
    at the RIGHT edge of the text bbox now."""
    boxes = bboxes_for_label_rotations(
        "ABCD", (10.0, 20.0), font_size_mm=1.27,
        justify="right", connection_pad_mm=0.0,
    )
    x0, y0, x1, y1 = boxes[0]
    assert abs(x1 - 10.0) < 1e-9
    assert x0 < 10.0


def test_plain_label_rot180_matches_rot0_geometry():
    """KiCad collapses rot=180 onto rot=0 for label TEXT rendering
    (text stays upright). Both rotations produce the same bbox at
    the same justify."""
    boxes = bboxes_for_label_rotations(
        "ABCD", (10.0, 20.0), font_size_mm=1.27,
    )
    assert boxes[0] == boxes[180]
    assert boxes[90] == boxes[270]


def test_plain_label_baseline_asymmetry_is_correct():
    """KiCad renders text with cap-height ~h above the baseline
    and descender ~0.2h below. The bbox must reflect that asymmetry
    so the resolver doesn't under-cover the visible top of the text."""
    boxes = bboxes_for_label_rotations(
        "ABCD", (10.0, 20.0), font_size_mm=1.27,
    )
    x0, y0, x1, y1 = boxes[0]
    cap = 20.0 - y0   # extent above the anchor
    desc = y1 - 20.0  # extent below the anchor
    # Anchor sits at the baseline → cap ≈ 5× descender.
    assert cap > desc * 3, (
        f"cap={cap}, desc={desc} — expected asymmetric baseline split"
    )


def test_plain_label_connection_pad_extends_wire_side():
    """``connection_pad_mm`` extends the bbox on the WIRE side of
    the anchor (opposite the text direction). At justify=left, the
    pad extends in -X."""
    no_pad = bboxes_for_label_rotations(
        "SIG", (10.0, 20.0), font_size_mm=1.27,
        connection_pad_mm=0.0,
    )
    with_pad = bboxes_for_label_rotations(
        "SIG", (10.0, 20.0), font_size_mm=1.27,
        connection_pad_mm=2.54,
    )
    # The wire-side (left, in -X for justify=left rot=0) gets the pad.
    assert with_pad[0][0] < no_pad[0][0], (
        f"connection_pad should extend bbox in -X; "
        f"no_pad[0][0]={no_pad[0][0]}, with_pad[0][0]={with_pad[0][0]}"
    )


# --- 3. bboxes_for_label_rotations — hex glyph (global / hier) -------------


def test_hex_glyph_uses_symmetric_lateral_extent():
    """``lateral_mm`` passed in switches the bbox to symmetric
    perpendicular extent (chevron extends equally above and below
    the wire connection). cap == desc."""
    boxes = bboxes_for_label_rotations(
        "+3V3", (10.0, 20.0), font_size_mm=1.27,
        arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM,
    )
    x0, y0, x1, y1 = boxes[0]
    above = 20.0 - y0
    below = y1 - 20.0
    assert abs(above - below) < 1e-9, (
        f"hex glyph should be symmetric around anchor: above={above}, below={below}"
    )
    # Lateral extent equals the constant.
    assert abs((y1 - y0) - GLOBAL_LABEL_LATERAL_MM) < 1e-9


def test_hex_glyph_extends_by_arrow_length():
    """The arrow length adds to the bbox extent in the rotation
    direction. Difference between hex and plain at the same text:
    along-axis bbox grows by exactly ``arrow_length_mm``."""
    plain = bboxes_for_label_rotations(
        "+3V3", (0.0, 0.0), font_size_mm=1.27,
    )
    hex_glyph = bboxes_for_label_rotations(
        "+3V3", (0.0, 0.0), font_size_mm=1.27,
        arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM,
    )
    plain_w = plain[0][2] - plain[0][0]
    hex_w = hex_glyph[0][2] - hex_glyph[0][0]
    assert abs((hex_w - plain_w) - GLOBAL_LABEL_ARROW_LENGTH_MM) < 1e-9


def test_hex_glyph_ignores_connection_pad():
    """``connection_pad`` is suppressed for hex glyphs — the anchor
    IS the leftmost chevron tip; a wire-side pad would extend over
    blank canvas. Verified by passing a non-zero pad and asserting
    no change in the bbox."""
    no_pad = bboxes_for_label_rotations(
        "+3V3", (10.0, 20.0), font_size_mm=1.27,
        arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM,
        connection_pad_mm=0.0,
    )
    with_pad = bboxes_for_label_rotations(
        "+3V3", (10.0, 20.0), font_size_mm=1.27,
        arrow_length_mm=GLOBAL_LABEL_ARROW_LENGTH_MM,
        lateral_mm=GLOBAL_LABEL_LATERAL_MM,
        connection_pad_mm=2.54,
    )
    assert no_pad == with_pad


# --- 4. bboxes_for_power_symbol_rotations — rail vs GND --------------------


def test_gnd_rot0_extends_down():
    """GND symbol at rot=0 has its triangle pointing DOWN, so the
    body bbox extends in +Y from the anchor (KiCad Y grows
    downward)."""
    boxes = bboxes_for_power_symbol_rotations(
        "GND", (10.0, 20.0),
    )
    x0, y0, x1, y1 = boxes[0]
    assert abs(y0 - 20.0) < 1e-9, f"GND rot=0 should start at anchor Y: {boxes[0]}"
    assert y1 > 20.0, f"GND rot=0 should extend DOWN (+Y): {boxes[0]}"


def test_rail_rot0_extends_up():
    """Rail symbol at rot=0 has its arrow pointing UP, so the body
    bbox extends in -Y from the anchor."""
    boxes = bboxes_for_power_symbol_rotations(
        "+3V3", (10.0, 20.0),
    )
    x0, y0, x1, y1 = boxes[0]
    assert y0 < 20.0, f"rail rot=0 should extend UP (-Y): {boxes[0]}"
    assert abs(y1 - 20.0) < 1e-9, f"rail rot=0 should END at anchor Y: {boxes[0]}"


def test_gnd_and_rail_rot0_are_mirror_images():
    """At rot=0, GND extends +Y and rail extends -Y by the same
    amount. The bbox heights (along-extent) should match exactly
    for identical-length net names."""
    gnd = bboxes_for_power_symbol_rotations("VBUS_GND_FAKE", (0.0, 0.0))
    rail = bboxes_for_power_symbol_rotations("+VBUS_FAKE", (0.0, 0.0))
    # Net-name lengths match → text contribution matches → along
    # extents match.
    gnd_along = gnd[0][3] - gnd[0][1]
    rail_along = rail[0][3] - rail[0][1]
    assert abs(gnd_along - rail_along) < 1e-9


def test_gnd_value_hidden_skips_text_contribution():
    """When ``lib_id`` ends with ``:GND``, the emit path hides the
    Value text. The bbox must not add the text height back in or
    same-column VCC/GND symbols on a SOIC-8 cosmetically overlap."""
    with_text = bboxes_for_power_symbol_rotations(
        "GND", (0.0, 0.0), lib_id="power:GND",
    )
    without_text = bboxes_for_power_symbol_rotations(
        "GND", (0.0, 0.0), lib_id="power:NotGND",
    )
    # text_hidden=True branch uses body_length_mm (4.0) directly.
    # text_hidden=False branch adds text_h (≈ 1.27) to body_length.
    with_along = with_text[0][3] - with_text[0][1]
    without_along = without_text[0][3] - without_text[0][1]
    assert with_along < without_along


# --- 5. bboxes_for_power_symbol_rotations — PWR_FLAG -----------------------


def test_pwr_flag_rot0_diamond_extends_up_from_anchor():
    """PWR_FLAG at rot=0 has its diamond shape ABOVE the anchor
    (lib coords flipped to world). Body bbox starts at y=anchor-along
    and ends at y=anchor."""
    boxes = bboxes_for_power_symbol_rotations(
        "PWR_FLAG_NET", (10.0, 20.0), lib_id="power:PWR_FLAG",
    )
    x0, y0, x1, y1 = boxes[0]
    assert abs(y1 - 20.0) < 1e-9
    assert abs((20.0 - y0) - PWR_FLAG_ALONG_MM) < 1e-9


def test_pwr_flag_all_four_rotations_have_same_along_extent():
    """Rotating PWR_FLAG by 90 just rotates the geometry — the
    diamond's ALONG-axis size doesn't change with rotation, only
    which axis it lies on."""
    boxes = bboxes_for_power_symbol_rotations(
        "PWR_FLAG_NET", (0.0, 0.0), lib_id="power:PWR_FLAG",
    )
    # rot=0: along = y, lateral = x → x1-x0 == lateral, y1-y0 == along
    # rot=90: along = x, lateral = y → x1-x0 == along, y1-y0 == lateral
    rot0_along = boxes[0][3] - boxes[0][1]
    rot90_along = boxes[90][2] - boxes[90][0]
    rot180_along = boxes[180][3] - boxes[180][1]
    rot270_along = boxes[270][2] - boxes[270][0]
    assert abs(rot0_along - PWR_FLAG_ALONG_MM) < 1e-9
    assert abs(rot90_along - PWR_FLAG_ALONG_MM) < 1e-9
    assert abs(rot180_along - PWR_FLAG_ALONG_MM) < 1e-9
    assert abs(rot270_along - PWR_FLAG_ALONG_MM) < 1e-9


# --- 6. SR-412 — extent direction follows the glyph actually drawn -----------

from kicad_mcp.authoring.sch.label_geometry import (  # noqa: E402
    RAIL_NET_NAMES,
    is_rail_glyph,
)
from kicad_mcp.authoring.sch.power_symbols import power_symbol_for  # noqa: E402

# The 11 latent names from SR-412: is_rail_net() says "rail" but POWER_SYMBOLS
# has no glyph, so the emit/model paths fall back to a GND-style triangle.
_412_FALLBACK_RAILS = sorted(
    n for n in RAIL_NET_NAMES if power_symbol_for(n) is None
)


def test_412_fallback_names_exist():
    """The latent set is non-empty and contains the issue's examples — if a
    future POWER_SYMBOLS extension maps them all, the fallback tests below
    become vacuous and should be revisited."""
    assert "VBAT" in _412_FALLBACK_RAILS
    assert "VBUS" in _412_FALLBACK_RAILS
    assert "AVDD" in _412_FALLBACK_RAILS


def test_412_gnd_fallback_reserves_below_anchor():
    """SR-412 regression: a rail-NAMED net whose chosen glyph is the power:GND
    fallback must reserve keepout where the triangle actually renders — BELOW
    the anchor (+Y at rot 0) — not rail-style above it. Before the fix the
    bbox modelled -Y while the glyph drew +Y (wrong-side keepout)."""
    for net in _412_FALLBACK_RAILS:
        lib = power_symbol_for(net) or "power:GND"
        assert lib == "power:GND"
        bb = bboxes_for_power_symbol_rotations(net, (100.0, 100.0), lib_id=lib)[0]
        assert abs(bb[1] - 100.0) < 1e-9 and bb[3] > 100.0, (
            f"{net}: GND-fallback glyph renders below the anchor but the "
            f"rot-0 bbox is {bb} — keepout on the wrong side (SR-412)")


def test_412_recognized_glyph_directions_unchanged():
    """Live behaviour is untouched: recognised rails keep their up-arrow
    (-Y) box and GND keeps its triangle (+Y) box. The NEGATIVE rail is an
    up-arrow too (SR-2450: KiCad's stock ``-12V`` draws its head toward lib +Y,
    like ``+12V``), so its rot-0 box sits ABOVE the anchor."""
    for net in ("VCC", "+3V3", "VDD"):
        lib = power_symbol_for(net)
        bb = bboxes_for_power_symbol_rotations(net, (100.0, 100.0), lib_id=lib)[0]
        assert bb[1] < 100.0 and abs(bb[3] - 100.0) < 1e-9, (net, bb)
    bb = bboxes_for_power_symbol_rotations(
        "GND", (100.0, 100.0), lib_id="power:GND")[0]
    assert abs(bb[1] - 100.0) < 1e-9 and bb[3] > 100.0
    bb = bboxes_for_power_symbol_rotations(
        "-12V", (100.0, 100.0), lib_id="power:-12V")[0]
    assert bb[1] < 100.0 and abs(bb[3] - 100.0) < 1e-9, (
        f"-12V is drawn UP at rot 0 (SR-2450): {bb}")


def test_412_no_lib_id_keeps_name_fallback():
    """Callers that cannot name the glyph keep the legacy net-name dispatch
    (VBAT reads rail-style with no lib_id) — SR-412 changes only the callers
    that DO know what they draw."""
    bb = bboxes_for_power_symbol_rotations("VBAT", (100.0, 100.0))[0]
    assert bb[1] < 100.0 and abs(bb[3] - 100.0) < 1e-9


def test_412_is_rail_glyph_table():
    assert is_rail_glyph("power:VCC")
    assert is_rail_glyph("power:+3V3")
    assert not is_rail_glyph("power:GND")
    assert not is_rail_glyph("power:AGND")
    assert not is_rail_glyph("power:GNDREF")
    assert is_rail_glyph("power:-12V")      # SR-2450: drawn as an up-arrow
    assert not is_rail_glyph("power:Earth")


def test_412_rotation_table_agrees_with_reserved_bbox():
    """The unification claim itself: for every corpus-plausible power net the
    rotation search's extent table and the reserved keepout bbox must sit on
    the SAME side of the anchor at every rotation. Before SR-412 they disagreed
    for the 11 fallback names (search said -Y, bbox modelled -Y, glyph drew
    +Y); now both derive from the chosen lib."""
    from kicad_mcp.authoring.sch_gd.occupancy import (
        glyph_extent_table,
        power_symbol_bbox,
    )
    ax, ay = 100.0, 100.0
    nets = ["GND", "VCC", "+3V3", "VDD", "-12V", *_412_FALLBACK_RAILS]
    for net in nets:
        table = glyph_extent_table(net)
        for rot, (ex, ey) in table.items():
            bb = power_symbol_bbox(net, (ax, ay), rotation=rot)
            # Which side of the anchor does the box occupy?
            cx, cy = (bb[0] + bb[2]) / 2.0 - ax, (bb[1] + bb[3]) / 2.0 - ay
            dot = cx * ex + cy * ey
            assert dot > 0, (
                f"{net} rot={rot}: extent table says ({ex},{ey}) but the "
                f"reserved bbox {bb} sits on the other side of the anchor")


# --- SR-1802: the DRAWN-GLYPH band inside a symbol field's keepout -------------


#: One row per caption: the field's own parameters, the KEEPOUT box the parser
#: builds from them (``oriented_text_bbox``, ``n·0.85·font`` + 0.15 mm pad), and
#: the bbox of the ink KiCad ACTUALLY draws, measured from ``kicad-cli sch export
#: svg``'s stroked glyph polylines. Six of the 48 SR-1802 findings, chosen to cover
#: both reading directions and both justifications; the full table, the oracle and
#: its positive control are in ``design/data/sch_gd_1802/``.
_MEASURED_FIELD_INK = [
    # (fixture, text, anchor, rot, justify_h, keepout, drawn_ink_bbox)
    ("adp5052 [Reference] R2", "R2", (99.06, 142.7), 0, "left",
     (98.91, 141.8515, 101.369, 143.5485),
     (99.4735, 142.0095, 101.4088, 143.2795)),
    ("back_to_back_fet [Value] 50", "50", (160.02, 123.65), 0, "left",
     (159.87, 122.8015, 162.329, 124.4985),
     (160.3731, 122.9595, 162.3083, 124.2295)),
    ("bjt_current_mirror [Value] MMBT3904", "MMBT3904", (159.5247, 121.3894), 0,
     "left", (159.3747, 120.5409, 168.3107, 122.2379),
     (159.9382, 120.6385, 169.4328, 121.9689)),
    ("instrumentation_amp [Value] 10k", "10k", (151.94, 123.19), 180, "left",
     (148.5515, 122.3415, 152.09, 124.0385),
     (148.6236, 122.4994, 151.5868, 123.7694)),
    ("lm2662 [Value] 10uF", "10uF", (114.3, 119.332), 0, "left",
     (114.15, 118.4835, 118.768, 120.1805),
     (114.6531, 118.6415, 118.8863, 119.9115)),
    ("mcu_dec_bank [Value] 100nF", "100nF", (127.048, 118.11), 0, "right",
     (121.5005, 117.2615, 127.198, 118.9585),
     (121.3126, 117.4195, 126.7553, 118.6895)),
]


def test_glyph_ink_bbox_perp_band_contains_the_ink_kicad_draws():
    """SR-1802. The band's CAP/DESCENDER extent must cover the drawn glyphs.

    This is the direction that must never be wrong: the caption ruler's ACROSS
    test asks whether a wire's centreline lies inside the band, so a band that
    fell short of the ink would silently stop reporting real strike-throughs.
    Measured margin over the 47 corpus captions: +0.005 to +0.072 mm on each
    side — tight enough to have thrown out 5 parallel-wire phantoms, never
    negative.

    ``instrumentation_amp``'s ``(at … 180)`` field is why the band collapses the
    rotation to 0/90 instead of rotating the literal angle (SR-1742): the keepout
    can rotate its literal angle because its perpendicular band is symmetric,
    an ink band cannot — rotating 180 puts the descender above the cap line and
    misses this field's ink by 0.11 mm.
    """
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    for name, text, anchor, rot, jh, keepout, ink in _MEASURED_FIELD_INK:
        band = glyph_ink_bbox(anchor, n_chars=len(text), font_mm=1.27,
                              rotation_deg=rot, justify_h=jh)
        perp = 1 if rot % 180 == 0 else 0     # the axis the glyphs do NOT run along
        assert band[perp] <= ink[perp], (
            f"{name}: band starts {ink[perp] - band[perp]:+.4f} mm inside the "
            f"drawn ink on the perpendicular axis (band={band} ink={ink})")
        assert band[perp + 2] >= ink[perp + 2], (
            f"{name}: band ends {band[perp + 2] - ink[perp + 2]:+.4f} mm inside "
            f"the drawn ink on the perpendicular axis (band={band} ink={ink})")
        # ...and it must still be TIGHTER than the keepout, or nothing is fixed.
        assert band[perp] > keepout[perp] and band[perp + 2] < keepout[perp + 2], (
            f"{name}: the band is no tighter than the keepout "
            f"(band={band} keepout={keepout})")


def test_glyph_ink_bbox_leading_edge_clears_the_side_bearing():
    """The other half: the band must START where KiCad starts inking.

    A symbol field's keepout begins one 0.15 mm pad before its anchor, and the
    stroke font's first glyph begins ~0.26 font (0.33 mm at 1.27) after it — so
    0.44-0.56 mm of the scored box, measured, is blank margin. A vertical wire
    hugging a resistor's pin lands in exactly that margin, which is where 21 of
    the 30 SR-1802 phantoms came from.

    Asserted as a range rather than a value because the bearing is per-glyph
    (the font is proportional: 0.231 font before a '2', 0.326 before an 'M'),
    and the constant is the measured mean.
    """
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    for name, text, anchor, rot, jh, keepout, _ink in _MEASURED_FIELD_INK:
        band = glyph_ink_bbox(anchor, n_chars=len(text), font_mm=1.27,
                              rotation_deg=rot, justify_h=jh)
        read = 0 if rot % 180 == 0 else 1
        # The LEADING end in world coords is whichever end the keepout pads by
        # only the 0.15 mm pad; take the inset on both and require the larger to
        # be the side-bearing one, so this reads the same at either justify.
        insets = (band[read] - keepout[read], keepout[read + 2] - band[read + 2])
        assert max(insets) >= 0.40, (
            f"{name}: the band clears the keepout by at most {max(insets):.4f} mm "
            f"— the measured side bearing plus pad is 0.44-0.56 (band={band})")
        # The TRAILING end may overhang the keepout: it models a char as 0.85 font
        # while the real advance is 0.914, so for a long field (MMBT3904 here, by
        # 0.17 mm) the band runs past the scored box — and the DRAWN ink runs
        # 1.12 mm past it. That is the keepout under-modelling the text width, not
        # the band escaping, and it is why every caller INTERSECTS the two. What
        # must survive that clip is the leading bearing, since that is the gap the
        # 21 phantoms sat in:
        clipped = (max(band[0], keepout[0]), max(band[1], keepout[1]),
                   min(band[2], keepout[2]), min(band[3], keepout[3]))
        assert clipped[2] > clipped[0] and clipped[3] > clipped[1], (name, clipped)
        clipped_insets = (clipped[read] - keepout[read],
                          keepout[read + 2] - clipped[read + 2])
        assert max(clipped_insets) >= 0.40, (
            f"{name}: clipping to the keepout ate the side bearing "
            f"({clipped_insets}, clipped={clipped})")


def test_glyph_ink_bbox_is_degenerate_safe_on_a_single_character():
    """A 1-char field is the shortest the advance box gets (0.914 font) against
    two 0.26-font bearings, so the reading extent nearly closes. The band must
    stay a well-ordered rectangle rather than invert — an inverted box reads as
    "no ink anywhere" to every consumer."""
    from kicad_mcp.authoring.sch.label_geometry import glyph_ink_bbox

    for n in (1, 2, 3):
        for rot in (0, 90, 180, 270):
            band = glyph_ink_bbox((50.0, 50.0), n_chars=n, font_mm=1.27,
                                  rotation_deg=rot)
            assert band[2] >= band[0] and band[3] >= band[1], (n, rot, band)
