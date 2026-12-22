"""Parametric footprint generators, built on KicadModTree.

Each function takes explicit dimensions (mm) and returns a
``KicadModTree.Footprint`` ready to serialize or inspect.

Conventions followed:
  - Pin 1 is upper-left in KiCad coordinates (-x, -y).
  - Numbering runs counter-clockwise (IPC standard).
  - Courtyard extends 0.25 mm beyond the pads (IPC-7351 density B nominal).
  - Units are mm throughout.
  - F.Fab body per KLC F5.2 (pin-1 chamfer on 3+ pads, ``${REFERENCE}``
    text), the body on silk cut clear of the pads (#573) and a silk pin-1
    triangle where a generator draws no mark of its own — the rules shared with
    a built board's Fab layer (SR-2658, :mod:`.klc_marks`).
  - An exposed pad's paste is split into windows covering about 65 % of it
    (#573, :mod:`.exposed_pad_paste`).

For non-standard geometries, drop to KicadModTree primitives directly —
this module intentionally doesn't try to cover everything.

MCP exposure (audited 2026-07-25, SR-530)
---------------------------------------
Not every generator here is a direct MCP tool, and that is deliberate. Three
tiers:

1. **Directly exposed** as parametric MCP tools in ``server.py`` — the
   families an agent plausibly needs to hand-dimension:
   :func:`twopad` (``generate_footprint_twopad``), :func:`soic`
   (``generate_footprint_soic``), :func:`qfn` (``generate_footprint_qfn``),
   :func:`dip` (``generate_footprint_dip``, the only through-hole one),
   :func:`bga` (``generate_footprint_bga``, SR-2549).

2. **Library functions** for one family each: :func:`sod`, :func:`do214`,
   :func:`to92`, :func:`sot23`, :func:`to220`, :func:`to252`, :func:`lqfp`.
   ``generate_part`` places a complete set of extracted pads as it is
   (``extraction/explicit_land.py``, #573) and calls :func:`sot23` and
   :func:`lqfp` only for calculated lands and continued rows.

3. **Deliberately internal**: :func:`land_pattern` / :class:`PadSite` (the
   low-level primitive the others build on) and the hard-coded one-off
   footprints :func:`vqfn_hr10_rpa`, :func:`wqfn_fcrlf33`,
   :func:`qfn18_udcf`, :func:`vqfn_rhl0020a` — those are specific real parts
   with irregular pad maps, not families; they take no meaningful parameters.
   ``land_patterns_ti.py`` holds more of them, read off TI's drawings (#445).
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional, Sequence

from KicadModTree import Circle, Footprint, Pad, PadArray, Polygon, RectLine, Text
from silkroute.parts.footprints.exposed_pad_paste import add_exposed_pad
from silkroute.parts.footprints.klc_marks import courtyard_box, decorate_footprint
from silkroute.parts.footprints.library import with_mount_attr
from silkroute.parts.footprints.silk_art import cathode_bracket, draw_silk

SILK_WIDTH = 0.12
FAB_WIDTH = 0.10
CRTYD_WIDTH = 0.05
CRTYD_CLEARANCE = 0.25
BGA_CRTYD_CLEARANCE = 1.0   # KLC F5.3; 229 of 234 stock Package_BGA lands


def _add_text_fields(fp: Footprint, name: str, y_top: float, y_bottom: float) -> None:
    fp.append(Text(type="reference", text="REF**", at=[0, y_top], layer="F.SilkS"))
    fp.append(Text(type="value", text=name, at=[0, y_bottom], layer="F.Fab"))


def _add_courtyard(fp: Footprint, half_x: float, half_y: float) -> None:
    fp.append(RectLine(
        start=[-half_x, -half_y], end=[half_x, half_y],
        layer="F.CrtYd", width=CRTYD_WIDTH,
    ))


def _add_fab_outline(fp: Footprint, half_x: float, half_y: float, *,
                     silk_outline: bool = True, **kw) -> None:
    """The F.Fab body, centred on the origin, drawn per KLC F5.2 by the rules
    shared with a built board's Fab layer (SR-2658, :mod:`.klc_marks`): pin-1
    chamfer, ``${REFERENCE}`` text, silk body lines and pin-1 triangle. Call
    after the pads."""
    decorate_footprint(fp, (-half_x, -half_y, half_x, half_y), silk_outline=silk_outline, **kw)


def twopad(
    *,
    name: str,
    body_length_mm: float,
    body_width_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_pitch_mm: float,
    courtyard_clearance_mm: float = CRTYD_CLEARANCE,
    pad_shape: str = Pad.SHAPE_RECT,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Two-terminal SMT passive (0201, 0402, 0603, 0805, 1206, 1210, etc.).

    ``pad_pitch_mm`` is the center-to-center distance between the two pads.
    """
    fp = Footprint(name)
    fp.setDescription(description or f"Two-terminal SMT passive {name}")
    fp.setTags(tags or "SMT passive")

    half_pitch = pad_pitch_mm / 2
    half_body_x = body_length_mm / 2
    half_body_y = body_width_mm / 2
    half_crtyd_x = max(half_pitch + pad_length_mm / 2, half_body_x) + courtyard_clearance_mm
    half_crtyd_y = max(pad_width_mm / 2, half_body_y) + courtyard_clearance_mm

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    for pin_num, x_sign in ((1, -1), (2, 1)):
        fp.append(Pad(
            number=pin_num, type=Pad.TYPE_SMT, shape=pad_shape,
            at=[x_sign * half_pitch, 0], size=[pad_length_mm, pad_width_mm],
            layers=Pad.LAYERS_SMT,
        ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def sod(
    *,
    name: str,
    body_length_mm: float,
    body_width_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_pitch_mm: float,
    cathode_pin_number: str = "1",
    cathode_bar: bool = True,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Surface-mount small-signal diode (SOD-123, SOD-323, SOD-523, SOD-882).

    Geometrically a polarized :func:`twopad` — two rectangular SMD pads on
    the X axis at ``±pad_pitch_mm/2``. The differentiator vs ``twopad``:

      * **Pin 1 is the cathode by convention.** The datasheet's cathode
        marker (a band on the body) lines up with pin 1. The
        ``cathode_pin_number`` argument lets you override (some
        manufacturers number anode = 1; pass ``"2"`` to flip).
      * **Cathode bracket on silkscreen.** When ``cathode_bar=True`` (default),
        F.SilkS lines run around the outside of the cathode pad, as KiCad's
        stock diodes do. A bar drawn inside the body is under the part and
        between the pads (#573).

    ``pad_pitch_mm`` is the center-to-center distance between the two pads
    (NOT the lead-to-lead gap). For SOD-123 the JEDEC nominal is 2.62 mm;
    for SOD-323 it's 1.80 mm. The generator doesn't bake in defaults —
    pass the values the datasheet specifies.

    Dispatched to from the Phase 10b extractor when ``package_family``
    starts with ``SOD-`` — see :func:`kicad_mcp.extraction.generate.build_footprint_from_extraction`.
    """
    fp = Footprint(name)
    fp.setDescription(description or f"SOD small-signal diode {name}")
    fp.setTags(tags or "SOD diode SMT polarized")

    half_pitch = pad_pitch_mm / 2
    half_body_x = body_length_mm / 2
    half_body_y = body_width_mm / 2
    half_crtyd_x = max(half_pitch + pad_length_mm / 2, half_body_x) + CRTYD_CLEARANCE
    half_crtyd_y = max(pad_width_mm / 2, half_body_y) + CRTYD_CLEARANCE

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Pin layout: cathode (pin 1 by default) sits on -X, anode on +X. Naming
    # follows the cathode_pin_number override so manufacturers that flip
    # the convention still get a valid footprint.
    anode_pin_number = "2" if cathode_pin_number == "1" else "1"
    fp.append(Pad(
        number=cathode_pin_number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
        at=[-half_pitch, 0], size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))
    fp.append(Pad(
        number=anode_pin_number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
        at=[half_pitch, 0], size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)

    if cathode_bar:
        inner, outer = half_pitch - pad_length_mm / 2, half_pitch + pad_length_mm / 2
        draw_silk(fp, cathode_bracket(
            (-half_body_x, -half_body_y, half_body_x, half_body_y),
            (-outer, -pad_width_mm / 2, -inner, pad_width_mm / 2),
            (inner, -pad_width_mm / 2, outer, pad_width_mm / 2)))
    # Fab body + a Fab cathode bar on the cathode (-X) side (KLC F5.2).
    _add_fab_outline(fp, half_body_x, half_body_y, cathode_xy=(-half_pitch, 0.0),
                     silk_outline=False)
    return with_mount_attr(fp)


def do214(
    *,
    name: str,
    body_length_mm: float,
    body_width_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_pitch_mm: float,
    cathode_pin_number: str = "1",
    cathode_bar: bool = True,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Medium / high-current SMT diode (DO-214 family: SMA / SMB / SMC).

    Geometrically identical to :func:`sod` — two polarized SMD pads on the
    X axis with a cathode bar on F.SilkS — but sized for the DO-214 land
    patterns (1–15 A continuous current). Nominal IPC dims per JEDEC:

      * **DO-214AC / SMA**: body 2.6×4.2mm, pad 2.5×1.8mm, pitch 4.0mm
        (typical for ~1–3 A rectifiers like S1A, SS14, 1N4001-SMD)
      * **DO-214AA / SMB**: body 3.6×4.6mm, pad 2.4×2.5mm, pitch 4.6mm
        (typical for ~3–5 A rectifiers like SS34, S2A)
      * **DO-214AB / SMC**: body 6.0×4.6mm, pad 2.4×3.2mm, pitch 6.6mm
        (typical for ~5–15 A rectifiers like SS54, MBRS340)
      * **DO-214AD**: variant of SMA used by a few vendors; same generator
        works — pass the datasheet's exact numbers.

    JEDEC convention: pin 1 = cathode (matches the band on the body).
    Override via ``cathode_pin_number="2"`` when a manufacturer flips
    the numbering. The silkscreen bracket around the cathode pad makes
    orientation verifiable without consulting the datasheet.

    Dispatched to from the Phase 10b extractor when ``package_family``
    is one of ``DO-214 / DO-214AA / DO-214AB / DO-214AC / DO-214AD / SMA
    / SMB / SMC``.
    """
    # DO-214 shares the polarized-twopad-with-cathode-bar geometry exactly;
    # delegate to sod() so any future bar-style polish (roundrect pads,
    # multi-segment silk band) lands in one place.
    return sod(
        name=name,
        body_length_mm=body_length_mm,
        body_width_mm=body_width_mm,
        pad_length_mm=pad_length_mm,
        pad_width_mm=pad_width_mm,
        pad_pitch_mm=pad_pitch_mm,
        cathode_pin_number=cathode_pin_number,
        cathode_bar=cathode_bar,
        description=description or f"DO-214 / SMA-SMB-SMC diode {name}",
        tags=tags or "DO-214 SMA SMB SMC diode SMT polarized",
    )


def soic(
    *,
    name: str,
    pincount: int,
    pitch_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_span_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    ep_size_mm: Optional[float] = None,
    ep_size_y_mm: Optional[float] = None,
    ep_offset_mm: tuple[float, float] = (0.0, 0.0),
    ep_number: str | None = None,
    thermal_vias: bool = False,
    courtyard_clearance_mm: float = CRTYD_CLEARANCE,
    pad_shape: str = Pad.SHAPE_RECT,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Dual-row SMT package (SOIC, SOP, MSOP, SSOP, TSSOP, HSOP, HTSSOP).

    ``pad_span_mm`` is the center-to-center distance between the two pad rows
    (X direction). ``pincount`` must be even.

    For power-SOIC variants with an exposed thermal pad (HSOP / HSOIC / HTSSOP
    / PowerSO), pass ``ep_size_mm`` for a square thermal slug or both
    ``ep_size_mm`` (X extent) and ``ep_size_y_mm`` (Y extent) for a
    rectangular one. The pad sits at ``ep_offset_mm`` (the origin by default),
    numbered ``ep_number`` or ``pincount + 1``, with windowed paste;
    ``thermal_vias`` adds plated holes and a land on the back.
    """
    if pincount % 2 != 0 or pincount < 2:
        raise ValueError(f"SOIC pincount must be a positive even number, got {pincount}")

    fp = Footprint(name)
    fp.setDescription(description or f"SOIC-{pincount}, {pitch_mm}mm pitch, {body_length_mm}x{body_width_mm}mm body")
    fp.setTags(tags or f"SOIC SOP HSOP HTSSOP {pincount}")

    n_per_side = pincount // 2
    half_row_extent = (n_per_side - 1) * pitch_mm / 2
    half_pad_span = pad_span_mm / 2
    half_crtyd_x = half_pad_span + pad_length_mm / 2 + courtyard_clearance_mm
    half_crtyd_y = max(2 * half_row_extent + pad_width_mm, body_width_mm) / 2 + courtyard_clearance_mm

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Left column: pin 1 at upper-left, going down.
    fp.append(PadArray(
        pincount=n_per_side, initial=1,
        start=[-half_pad_span, -half_row_extent],
        spacing=[0, pitch_mm], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))
    # Right column: pin (n/2 + 1) at bottom-right, going up (counter-clockwise).
    fp.append(PadArray(
        pincount=n_per_side, initial=n_per_side + 1,
        start=[half_pad_span, half_row_extent],
        spacing=[0, -pitch_mm], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))

    if ep_size_mm is not None:
        ep_y = ep_size_y_mm if ep_size_y_mm is not None else ep_size_mm
        add_exposed_pad(fp, ep_number or pincount + 1, *ep_offset_mm, ep_size_mm, ep_y,
                        thermal_vias=thermal_vias)

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, body_length_mm / 2, body_width_mm / 2)
    return with_mount_attr(fp)


def to92(
    *,
    name: str,
    pitch_mm: float,
    pad_diameter_mm: float,
    drill_diameter_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    overlap_clearance_mm: float = 0.2,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Three-lead through-hole transistor (TO-92, TO-92S, TO-92L variants).

    Three through-hole pads in a single row along X, pin 2 centered. Pin 1
    = -X, pin 2 = origin, pin 3 = +X. ``pitch_mm`` is the pin-to-pin
    spacing (1.27 mm for standard JEDEC TO-92, 2.54 mm for the spread-lead
    formed variant used on breadboards).

    When ``pad_diameter_mm`` would produce overlapping copper at the given
    pitch (the canonical TO-92 trap — datasheet annular-ring math wants
    ≥1.6 mm pads but JEDEC pitch is 1.27 mm), the generator auto-switches
    to oval pads with X = pitch - ``overlap_clearance_mm`` and Y =
    pad_diameter_mm. The default 0.2 mm matches KiCad's stock pad-to-pad
    clearance DRC rule, so the resulting footprint passes ``kicad-cli pcb
    drc`` without manual rule loosening.

    The body is rendered as a rectangle on F.Fab matching the bounding box
    of the actual D-shaped TO-92 package — true outline drawing is left
    to a footnote since CAM and assembly tools all read the bbox anyway.
    """
    if drill_diameter_mm >= pad_diameter_mm:
        raise ValueError(
            f"TO-92 drill ({drill_diameter_mm} mm) must be smaller than pad "
            f"diameter ({pad_diameter_mm} mm) to leave annular ring"
        )

    # Decide pad shape: round when there's headroom, oval-narrow-X when not.
    if pad_diameter_mm + overlap_clearance_mm > pitch_mm:
        # Would overlap — switch to oval narrower in X than the pitch.
        pad_x = pitch_mm - overlap_clearance_mm
        pad_y = pad_diameter_mm
        round_shape = Pad.SHAPE_OVAL
        if pad_x <= drill_diameter_mm:
            raise ValueError(
                f"TO-92 cannot fit drill {drill_diameter_mm} mm into oval pad "
                f"X={pad_x:.3f} mm at pitch {pitch_mm} mm — pads would lose "
                f"their annular ring after the auto-narrow"
            )
    else:
        pad_x = pad_y = pad_diameter_mm
        round_shape = Pad.SHAPE_CIRCLE

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"TO-92, {pitch_mm}mm pitch, {body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or "TO-92 through-hole transistor")

    half_body_x = body_length_mm / 2
    half_body_y = body_width_mm / 2
    pad_extents_x = pitch_mm + pad_x / 2
    half_crtyd_x = max(pad_extents_x, half_body_x) + CRTYD_CLEARANCE
    half_crtyd_y = max(pad_y / 2, half_body_y) + CRTYD_CLEARANCE

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Pin 1: rectangular orientation marker (same size as pins 2/3, so the
    # row still fits within the auto-narrowed X budget).
    fp.append(Pad(
        number=1, type=Pad.TYPE_THT, shape=Pad.SHAPE_RECT,
        at=[-pitch_mm, 0.0], size=[pad_x, pad_y],
        drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
    ))
    for pin_num, x in ((2, 0.0), (3, pitch_mm)):
        fp.append(Pad(
            number=pin_num, type=Pad.TYPE_THT, shape=round_shape,
            at=[x, 0.0], size=[pad_x, pad_y],
            drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
        ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def sot23(
    *,
    name: str,
    pin12_span_mm: float,
    row_span_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    courtyard_clearance_mm: float = CRTYD_CLEARANCE,
    pad_shape: str = Pad.SHAPE_RECT,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Three-lead SMD transistor (SOT-23, also covers SOT-23-3, TO-236).

    KiCad's frame, as in the stock SOT-23: pins 1 (top) and 2 (bottom) in the
    left column, pin 3 centred in the right one, counter-clockwise from the
    top. (Before #573 the row ran along X the other way round, which is the
    mirror image: base and emitter exchanged.)

    ``pin12_span_mm`` is the center-to-center distance between pins 1 and 2
    (typically 1.90 mm, twice the 0.95 mm lead pitch) and ``row_span_mm`` the one
    between the two columns. ``pad_length_mm`` runs in the lead direction (X),
    ``pad_width_mm`` along the column (Y); ``body_length_mm`` is the long body
    side (Y, 2.9 mm), ``body_width_mm`` the short one (X, 1.3 mm).
    """
    fp = Footprint(name)
    fp.setDescription(
        description or
        f"SOT-23, {pin12_span_mm}mm pin1-pin2 span, "
        f"{body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or "SOT-23 TO-236 SMT transistor")

    half_pin12 = pin12_span_mm / 2
    half_row = row_span_mm / 2
    half_body_x = body_width_mm / 2
    half_body_y = body_length_mm / 2
    half_crtyd_x = max(half_row + pad_length_mm / 2, half_body_x) + courtyard_clearance_mm
    half_crtyd_y = max(half_pin12 + pad_width_mm / 2, half_body_y) + courtyard_clearance_mm

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    for pin_num, x, y in (
        (1, -half_row, -half_pin12),
        (2, -half_row, half_pin12),
        (3, half_row, 0.0),
    ):
        fp.append(Pad(
            number=pin_num, type=Pad.TYPE_SMT, shape=pad_shape,
            at=[x, y], size=[pad_length_mm, pad_width_mm],
            layers=Pad.LAYERS_SMT,
        ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def to220(
    *,
    name: str,
    pitch_mm: float,
    pad_diameter_mm: float,
    drill_diameter_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    pincount: int = 3,
    mounting_hole_drill_mm: Optional[float] = None,
    mounting_hole_offset_y_mm: Optional[float] = None,
    overlap_clearance_mm: float = 0.2,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Power / regulator through-hole package (TO-220, TO-220-3, TO-220-5, TO-247).

    ``pincount`` leads in a single row along X at ``pitch_mm`` (2.54 mm for
    canonical JEDEC TO-220, 1.27 mm for some 5-lead variants). Pin numbering
    runs left-to-right: pin 1 at the leftmost (-x), pin N at +x; pin 1 gets a
    rectangular pad as the orientation marker.

    ``body_length_mm`` is the X extent of the molded plastic body (~10 mm for
    TO-220), ``body_width_mm`` is the Y extent (~9 mm including the heat tab
    that extends upward from the lead row). Origin is at the row's midpoint.

    When ``mounting_hole_drill_mm`` is given, an NPTH mounting hole of that
    diameter is placed at ``(0, -mounting_hole_offset_y_mm)`` — the heat-tab
    end. For canonical vertical TO-220 the offset is ~7.5-8.7 mm.

    Same auto-narrow logic as :func:`to92`: if circular pads at
    ``pad_diameter_mm`` would short at ``pitch_mm`` minus the standard pad-
    to-pad clearance, they auto-switch to oval narrower in X.
    """
    if pincount < 2:
        raise ValueError(f"TO-220 pincount must be ≥2, got {pincount}")
    if drill_diameter_mm >= pad_diameter_mm:
        raise ValueError(
            f"TO-220 drill ({drill_diameter_mm} mm) must be smaller than pad "
            f"diameter ({pad_diameter_mm} mm) to leave annular ring"
        )

    if pad_diameter_mm + overlap_clearance_mm > pitch_mm:
        pad_x = pitch_mm - overlap_clearance_mm
        pad_y = pad_diameter_mm
        round_shape = Pad.SHAPE_OVAL
        if pad_x <= drill_diameter_mm:
            raise ValueError(
                f"TO-220 cannot fit drill {drill_diameter_mm} mm into oval pad "
                f"X={pad_x:.3f} mm at pitch {pitch_mm} mm — pads would lose "
                f"their annular ring after the auto-narrow"
            )
    else:
        pad_x = pad_y = pad_diameter_mm
        round_shape = Pad.SHAPE_CIRCLE

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"TO-220, {pincount} leads, {pitch_mm}mm pitch, "
        f"{body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or f"TO-220 TO-247 through-hole regulator {pincount}")

    half_row_extent = (pincount - 1) * pitch_mm / 2
    half_body_x = body_length_mm / 2
    half_body_y = body_width_mm / 2

    # The outline is the body's bbox centred on the lead row; the mounting hole
    # is centred on X and offset on Y to land in the tab.

    pad_extents_x = half_row_extent + pad_x / 2
    crtyd_y_low = -max(pad_y / 2, half_body_y)
    crtyd_y_high = max(pad_y / 2, half_body_y)
    if mounting_hole_drill_mm is not None and mounting_hole_offset_y_mm is not None:
        # Mounting hole lives at -offset_y (upward in screen coords).
        crtyd_y_low = min(
            crtyd_y_low,
            -mounting_hole_offset_y_mm - mounting_hole_drill_mm / 2,
        )
    half_crtyd_x = max(pad_extents_x, half_body_x) + CRTYD_CLEARANCE
    half_crtyd_y = max(abs(crtyd_y_low), abs(crtyd_y_high)) + CRTYD_CLEARANCE

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Pin 1 gets a rectangular marker pad; remaining pins use the
    # auto-shape (circle when there's room, oval when packed tight).
    for i in range(pincount):
        pin_num = i + 1
        x = -half_row_extent + i * pitch_mm
        shape = Pad.SHAPE_RECT if pin_num == 1 else round_shape
        fp.append(Pad(
            number=pin_num, type=Pad.TYPE_THT, shape=shape,
            at=[x, 0.0], size=[pad_x, pad_y],
            drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
        ))

    if mounting_hole_drill_mm is not None and mounting_hole_offset_y_mm is not None:
        # NPTH mounting hole: pad_size == drill_size, no copper layers.
        # KicadModTree exposes this as a TYPE_NPTH pad.
        fp.append(Pad(
            number="", type=Pad.TYPE_NPTH, shape=Pad.SHAPE_CIRCLE,
            at=[0.0, -mounting_hole_offset_y_mm],
            size=[mounting_hole_drill_mm, mounting_hole_drill_mm],
            drill=mounting_hole_drill_mm,
            layers=["*.Cu", "*.Mask"],
        ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def to252(
    *,
    name: str,
    lead_pincount: int,
    lead_pitch_mm: float,
    lead_pad_length_mm: float,
    lead_pad_width_mm: float,
    tab_pad_length_mm: float,
    tab_pad_width_mm: float,
    tab_to_lead_span_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    tab_pin_number: str = "2",
    lead_numbers: Sequence[str] | None = None,
    lead_y_mm: float | None = None,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Surface-mount power package (TO-252 / DPAK, TO-263 / D2PAK).

    ``lead_pincount`` small SMD lead pads in a row along X (typically 3 for
    DPAK, 5 or 7 for wider D2PAK variants) plus one large drain-tab SMD pad
    on the opposite Y side. ``lead_pitch_mm`` is the center-to-center
    spacing between adjacent leads (2.286 mm for DPAK, 2.54 mm for D2PAK
    canonical). ``tab_to_lead_span_mm`` is the center-to-center Y distance
    between the lead row and the tab pad.

    Pin numbering: leads numbered 1..N left-to-right (pin 1 at -X). The tab
    pad is given ``tab_pin_number`` (default ``"2"``, matching the datasheet
    convention that the tab is electrically the drain = pin 2 for a 3-pin
    DPAK). Sharing the pin number causes KiCad to net the tab and the
    middle-lead stub automatically; pass ``"4"`` to expose the tab as a
    separate net (some library styles do this for routing flexibility).
    ``lead_numbers`` names each of the ``lead_pincount`` positions instead;
    ``None`` leaves a position empty, so a TO-252-2 whose middle lead is cut
    is ``("1", None, "3")`` (#573).

    ``lead_y_mm`` puts the lead row at that Y, for a datasheet that measures from
    the body centre; by default lead row and tab are equally far from the origin.

    Leads sit at +Y (bottom of footprint, screen coords), tab at -Y (top) —
    matching how datasheets typically draw DPAK land patterns with the
    leads pointing toward the viewer.
    """
    if lead_pincount < 1:
        raise ValueError(f"TO-252 lead_pincount must be ≥1, got {lead_pincount}")
    if lead_numbers is None:
        lead_numbers = [str(i + 1) for i in range(lead_pincount)]
    elif len(lead_numbers) != lead_pincount:
        msg = f"TO-252 has {lead_pincount} lead positions but {len(lead_numbers)} lead_numbers"
        raise ValueError(msg)

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"TO-252/TO-263, {lead_pincount} leads, {lead_pitch_mm}mm pitch, "
        f"{body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or f"TO-252 TO-263 DPAK D2PAK SMT power {lead_pincount}")

    half_row_extent = (lead_pincount - 1) * lead_pitch_mm / 2
    lead_y = tab_to_lead_span_mm / 2 if lead_y_mm is None else lead_y_mm
    half_body_x = body_length_mm / 2
    half_body_y = body_width_mm / 2

    # Leads at +Y (visually "bottom" in datasheets), left-to-right. Pin 1 gets no
    # special shape: the tab marks the orientation.
    for i, pin_num in enumerate(lead_numbers):
        if pin_num is None:
            continue
        fp.append(Pad(
            number=pin_num, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
            at=[-half_row_extent + i * lead_pitch_mm, lead_y],
            size=[lead_pad_length_mm, lead_pad_width_mm], layers=Pad.LAYERS_SMT,
        ))
    add_exposed_pad(fp, tab_pin_number, 0.0, lead_y - tab_to_lead_span_mm,
                    tab_pad_length_mm, tab_pad_width_mm)

    x0, y0, x1, y1 = courtyard_box(
        fp, (-half_body_x, -half_body_y, half_body_x, half_body_y), CRTYD_CLEARANCE)
    _add_text_fields(fp, name, y0 - 0.5, y1 + 0.5)
    fp.append(RectLine(start=[x0, y0], end=[x1, y1], layer="F.CrtYd", width=CRTYD_WIDTH))
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def lqfp(
    *,
    name: str,
    pincount: int,
    pitch_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_span_mm: float,
    body_size_mm: float,
    description: str = "",
    tags: str = "",
    **quad,
) -> Footprint:
    """Quad flat package with gull-wing leads (LQFP / TQFP / PQFP / HTQFP).

    Pads as :func:`qfn` draws them: four sides, counter-clockwise from pin 1 at
    the upper left. The leads stick OUT past the body, so ``pad_span_mm`` is
    larger than ``body_size_mm``.

    ``quad`` takes the rest of :func:`qfn`'s arguments: ``body_width_mm`` and
    ``pad_span_y_mm`` for a rectangular body, ``ep_size_mm`` and its companions
    for the exposed pad of an HTQFP, TQFP-EP or LQFP-EP (#573).
    """
    size = f"{body_size_mm}x{quad.get('body_width_mm') or body_size_mm}mm"
    return qfn(
        name=name, pincount=pincount, pitch_mm=pitch_mm,
        pad_length_mm=pad_length_mm, pad_width_mm=pad_width_mm,
        pad_span_mm=pad_span_mm, body_size_mm=body_size_mm,
        description=description or f"LQFP-{pincount}, {pitch_mm}mm pitch, {size} body",
        tags=tags or f"LQFP TQFP PQFP {pincount} gull-wing",
        **quad,
    )


def dip(
    *,
    name: str,
    pincount: int,
    pitch_mm: float,
    row_spacing_mm: float,
    pad_diameter_mm: float,
    drill_diameter_mm: float,
    body_length_mm: float,
    body_width_mm: float,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Through-hole dual in-line package (PDIP / CDIP / SDIP).

    Two rows of round through-hole pads, pin pitch along the body's long
    axis. ``pincount`` must be even; standard DIP families have 6/8/14/16/
    18/20/24/28/40 pins. ``pitch_mm`` is the center-to-center distance
    between adjacent pins on the same row (2.54 mm for industry-standard
    0.1" DIP). ``row_spacing_mm`` is the center-to-center distance between
    the two pin rows (7.62 mm for narrow / "300 mil" DIP, 15.24 mm for
    wide / "600 mil" DIP).

    Pin numbering: pin 1 at upper-left (-x, -y), continuing down the left
    side, then pin (N/2 + 1) at the bottom-right corner continuing up the
    right side. Matches the JEDEC counter-clockwise convention.

    Pads are TYPE_THT / SHAPE_CIRCLE with the standard ``*.Cu`` + ``*.Mask``
    layer stack. Pin 1 gets SHAPE_RECT to give the layout a visual anchor
    (matches KiCad's own PDIP library style).
    """
    if pincount % 2 != 0 or pincount < 2:
        raise ValueError(f"DIP pincount must be a positive even number, got {pincount}")
    if drill_diameter_mm >= pad_diameter_mm:
        raise ValueError(
            f"DIP drill ({drill_diameter_mm} mm) must be smaller than pad "
            f"diameter ({pad_diameter_mm} mm) to leave annular ring"
        )

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"DIP-{pincount}, {pitch_mm}mm pitch, {row_spacing_mm}mm row spacing, "
        f"{body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or f"DIP PDIP CDIP {pincount} through-hole")

    n_per_side = pincount // 2
    half_row_extent = (n_per_side - 1) * pitch_mm / 2
    half_row_spacing = row_spacing_mm / 2
    half_body_x = body_width_mm / 2
    half_body_y = body_length_mm / 2
    half_crtyd_x = max(half_row_spacing + pad_diameter_mm / 2, half_body_x) + CRTYD_CLEARANCE
    half_crtyd_y = max(half_row_extent + pad_diameter_mm / 2, half_body_y) + CRTYD_CLEARANCE

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Pin 1: rectangular pad as a visual orientation marker (KiCad library
    # convention). Subsequent pads in the left column are circular.
    fp.append(Pad(
        number=1, type=Pad.TYPE_THT, shape=Pad.SHAPE_RECT,
        at=[-half_row_spacing, -half_row_extent],
        size=[pad_diameter_mm, pad_diameter_mm],
        drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
    ))
    # Left column pins 2..N_per_side, going down.
    if n_per_side > 1:
        fp.append(PadArray(
            pincount=n_per_side - 1, initial=2,
            start=[-half_row_spacing, -half_row_extent + pitch_mm],
            spacing=[0, pitch_mm], increment=1,
            type=Pad.TYPE_THT, shape=Pad.SHAPE_CIRCLE,
            size=[pad_diameter_mm, pad_diameter_mm],
            drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
        ))
    # Right column pins (N_per_side + 1)..pincount, going up.
    fp.append(PadArray(
        pincount=n_per_side, initial=n_per_side + 1,
        start=[half_row_spacing, half_row_extent],
        spacing=[0, -pitch_mm], increment=1,
        type=Pad.TYPE_THT, shape=Pad.SHAPE_CIRCLE,
        size=[pad_diameter_mm, pad_diameter_mm],
        drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
    ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


def qfn(
    *,
    name: str,
    pincount: int,
    pitch_mm: float,
    pad_length_mm: float,
    pad_width_mm: float,
    pad_span_mm: float,
    body_size_mm: float,
    body_width_mm: Optional[float] = None,
    pad_span_y_mm: Optional[float] = None,
    ep_size_mm: Optional[float] = None,
    ep_size_y_mm: float | None = None,
    ep_offset_mm: tuple[float, float] = (0.0, 0.0),
    ep_number: str | None = None,
    thermal_vias: bool = False,
    courtyard_clearance_mm: float = CRTYD_CLEARANCE,
    pad_shape: str = Pad.SHAPE_ROUNDRECT,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Quad flat no-lead (QFN / DFN / LGA / VQFN / TQFN / WQFN / HVQFN / MLF).

    ``pincount`` must be divisible by 4. Pad ``length`` extends outward from
    the body, ``width`` is parallel to the body edge. ``pad_span_mm`` is the
    center-to-center distance between opposite-side pad rows (X axis).

    For RECTANGULAR-bodied QFNs (e.g. QFN-56 8×7 mm), pass ``body_width_mm``
    for the Y extent and ``pad_span_y_mm`` for the top/bottom pad-row span;
    they default to the corresponding X values when omitted, giving a square
    package. Pincount is still split evenly across the 4 sides — for genuinely
    asymmetric per-side counts the generator would need explicit per-side
    counts, which isn't supported yet (drop to KicadModTree primitives for
    that case).

    ``ep_size_mm`` adds an exposed pad of that width and ``ep_size_y_mm`` height
    (square when omitted) at ``ep_offset_mm``, numbered ``ep_number`` or
    ``pincount + 1``. Its paste is windowed; ``thermal_vias`` adds plated holes
    and a land on the back.
    """
    if pincount % 4 != 0 or pincount < 4:
        raise ValueError(f"QFN pincount must be a positive multiple of 4, got {pincount}")

    # Default rectangular extras to the symmetric values for back-compat.
    body_y = body_width_mm if body_width_mm is not None else body_size_mm
    pad_span_y = pad_span_y_mm if pad_span_y_mm is not None else pad_span_mm

    fp = Footprint(name)
    desc_body = (
        f"{body_size_mm}x{body_y}mm body"
        if body_y != body_size_mm else f"{body_size_mm}x{body_size_mm}mm body"
    )
    fp.setDescription(description or f"QFN-{pincount}, {pitch_mm}mm pitch, {desc_body}")
    fp.setTags(tags or f"QFN DFN VQFN TQFN MLF {pincount}")

    n_per_side = pincount // 4
    row_extent_x = (n_per_side - 1) * pitch_mm / 2  # extent of top/bottom rows (along X)
    row_extent_y = (n_per_side - 1) * pitch_mm / 2  # extent of left/right rows (along Y)
    half_pad_span_x = pad_span_mm / 2     # half-distance between L and R columns
    half_pad_span_y = pad_span_y / 2      # half-distance between top and bottom rows
    half_body_x = body_size_mm / 2
    half_body_y = body_y / 2
    # The body can reach past the lands (pulled-back terminals).
    half_crtyd_x = max(half_pad_span_x + pad_length_mm / 2, half_body_x) + courtyard_clearance_mm
    half_crtyd_y = max(half_pad_span_y + pad_length_mm / 2, half_body_y) + courtyard_clearance_mm

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    # Left side: pins 1..N, top-to-bottom.
    fp.append(PadArray(
        pincount=n_per_side, initial=1,
        start=[-half_pad_span_x, -row_extent_y],
        spacing=[0, pitch_mm], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))
    # Bottom side: pins N+1..2N, left-to-right; orientation rotated 90°.
    fp.append(PadArray(
        pincount=n_per_side, initial=n_per_side + 1,
        start=[-row_extent_x, half_pad_span_y],
        spacing=[pitch_mm, 0], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_width_mm, pad_length_mm],
        layers=Pad.LAYERS_SMT,
    ))
    # Right side: pins 2N+1..3N, bottom-to-top.
    fp.append(PadArray(
        pincount=n_per_side, initial=2 * n_per_side + 1,
        start=[half_pad_span_x, row_extent_y],
        spacing=[0, -pitch_mm], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_length_mm, pad_width_mm],
        layers=Pad.LAYERS_SMT,
    ))
    # Top side: pins 3N+1..4N, right-to-left; rotated 90°.
    fp.append(PadArray(
        pincount=n_per_side, initial=3 * n_per_side + 1,
        start=[row_extent_x, -half_pad_span_y],
        spacing=[-pitch_mm, 0], increment=1,
        type=Pad.TYPE_SMT, shape=pad_shape,
        size=[pad_width_mm, pad_length_mm],
        layers=Pad.LAYERS_SMT,
    ))

    if ep_size_mm is not None:
        ep_y = ep_size_y_mm if ep_size_y_mm is not None else ep_size_mm
        add_exposed_pad(fp, ep_number or pincount + 1, *ep_offset_mm, ep_size_mm, ep_y,
                        thermal_vias=thermal_vias)

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    _add_fab_outline(fp, half_body_x, half_body_y)
    return with_mount_attr(fp)


# JEDEC standard row letters for BGA designators. Skips I, O, Q, S, X, Z to
# avoid confusion with similar-looking numerals / each other. After "Y" the
# convention is to double up (AA, AB, ...) with the same skip rules applied to
# BOTH letter positions — see :func:`_jedec_bga_rows`, which extends this same
# 20-letter alphabet into double letters for arbitrarily tall grids.
_JEDEC_ROW_LETTERS = "ABCDEFGHJKLMNPRTUVWY"


def _jedec_bga_rows(n: int) -> list[str]:
    """Return the first ``n`` JEDEC BGA row labels.

    Rows 1..20 are the single letters in :data:`_JEDEC_ROW_LETTERS`
    (``A B C D E F G H J K L M N P R T U V W Y`` — skipping I, O, Q, S, X, Z).
    Row 21 onward double up: ``AA AB AC ... AY BA BB ...``, drawing BOTH
    positions from the same excluded-letter alphabet per JEDEC. No excluded
    letter ever appears in either position.
    """
    if n < 0:
        raise ValueError(f"row count must be non-negative, got {n}")
    letters = _JEDEC_ROW_LETTERS
    base = len(letters)
    if n > base * (base + 1):
        msg = f"row count {n} exceeds the {base * (base + 1)} one- and two-letter JEDEC row labels"
        raise ValueError(msg)
    rows: list[str] = []
    for i in range(n):
        if i < base:
            rows.append(letters[i])
        else:
            first = i // base - 1
            second = i % base
            rows.append(letters[first] + letters[second])
    return rows


def _jedec_row_index(label: str) -> int:
    """0-based index of a JEDEC row ``label`` in the sequence produced by
    :func:`_jedec_bga_rows`. Returns -1 for labels containing an excluded
    letter or otherwise malformed (length other than 1 or 2)."""
    label = label.strip().upper()
    base = len(_JEDEC_ROW_LETTERS)
    if len(label) == 1:
        return _JEDEC_ROW_LETTERS.find(label)
    if len(label) == 2:
        first = _JEDEC_ROW_LETTERS.find(label[0])
        second = _JEDEC_ROW_LETTERS.find(label[1])
        if first < 0 or second < 0:
            return -1
        return base + first * base + second
    return -1


def bga(
    *,
    name: str,
    rows: int,
    cols: int,
    pitch_mm: float,
    ball_diameter_mm: float,
    pad_diameter_mm: Optional[float] = None,
    body_length_mm: Optional[float] = None,
    body_width_mm: Optional[float] = None,
    depopulated_balls: Optional[list[str]] = None,
    signal_map: Optional[dict[str, str]] = None,
    first_row: str = "A",
    first_col: int = 1,
    pin1_indicator: bool = True,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Ball grid array (BGA / FBGA / LFBGA / WLCSP / CSP).

    Geometry-only emitter for fully-populated or sparsely-depopulated ball
    grids. ``rows`` × ``cols`` ball positions on a regular grid at
    ``pitch_mm``; pin 1 sits at the upper-left (-X, -Y), with row letter
    increasing toward +Y and column number increasing toward +X.

    ``ball_diameter_mm`` is the physical solder ball diameter (from the
    datasheet's mechanical drawing). ``pad_diameter_mm`` defaults to
    0.75 × ball_diameter per the IPC-7095 SMD-pad convention; pass
    explicitly for NSMD pads (~0.85 × ball) or vendor-specific recipes.

    Body outline defaults to the ball grid extent + 1 mm margin per axis;
    pass ``body_length_mm`` (along the columns, X) / ``body_width_mm`` (along
    the rows, Y) to override. Pads are F.Cu + F.Mask + F.Paste and the
    courtyard is the body + 1 mm, as in KiCad's stock ``Package_BGA`` (SR-2549).

    ``depopulated_balls`` lists grid positions that have no ball; a label
    outside the grid is refused (e.g. ``["A1", "A16", "P1", "P16"]`` for corner
    depopulation). Designators follow the JEDEC scheme (rows A-H, J-N,
    P, R, T, U, V, W, Y — skipping I, O, Q, S, X, Z), doubling up past 20
    rows (``AA``, ``AB``, ...) with the same skip rules on both letters —
    so arbitrarily tall grids are supported (see :func:`_jedec_bga_rows`).
    ``first_row`` / ``first_col`` name the top left ball when the grid does not
    start at A1 (rows "B-R" of a part whose row A is empty, #573).

    Pad numbers match the JEDEC designator (``"A1"``, ``"B3"``) — that's
    the key KiCad uses to bind footprint pads to schematic-symbol pins, so
    it always stays the ball designator. ``signal_map`` optionally attaches
    the datasheet's ball → signal-name mapping (e.g. ``{"A1": "VCCIO_3"}``)
    onto the emitted pads as a ``pinfunction`` so the footprint carries the
    real signal names alongside the designators. Unmapped balls just carry
    their designator; a ``signal_map`` key with no matching grid position is
    ignored.
    """
    if rows < 1 or cols < 1:
        raise ValueError(f"BGA rows/cols must be positive, got {rows}×{cols}")
    for label, value in (
        ("pitch_mm", pitch_mm), ("ball_diameter_mm", ball_diameter_mm),
        ("pad_diameter_mm", pad_diameter_mm), ("body_length_mm", body_length_mm),
        ("body_width_mm", body_width_mm),
    ):
        if value is not None and not (math.isfinite(value) and value > 0):
            msg = f"BGA {label} must be positive, got {value}"
            raise ValueError(msg)

    pad_dia = pad_diameter_mm if pad_diameter_mm is not None else 0.75 * ball_diameter_mm
    if pad_dia >= pitch_mm:
        raise ValueError(
            f"BGA pad diameter {pad_dia} mm ≥ pitch {pitch_mm} mm — "
            f"adjacent pads would short. Override pad_diameter_mm with a "
            f"smaller value or check the ball-diameter input."
        )

    grid_extent_x = (cols - 1) * pitch_mm
    grid_extent_y = (rows - 1) * pitch_mm
    body_x = body_length_mm if body_length_mm is not None else grid_extent_x + 1.0
    body_y = body_width_mm if body_width_mm is not None else grid_extent_y + 1.0
    half_body_x = body_x / 2
    half_body_y = body_y / 2

    # The land envelope: whichever of the body and the pads reaches further.
    half_x = max(grid_extent_x / 2 + pad_dia / 2, half_body_x)
    half_y = max(grid_extent_y / 2 + pad_dia / 2, half_body_y)
    half_crtyd_x = half_x + BGA_CRTYD_CLEARANCE
    half_crtyd_y = half_y + BGA_CRTYD_CLEARANCE

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"BGA {rows}×{cols}, {pitch_mm}mm pitch, {ball_diameter_mm}mm balls, "
        f"{body_x:g}×{body_y:g}mm body"
    )
    fp.setTags(tags or f"BGA WLCSP FBGA LFBGA {rows}x{cols} {pitch_mm}mm")

    _add_text_fields(fp, name, -half_crtyd_y - 0.5, half_crtyd_y + 0.5)

    depop_set = {d.strip().upper() for d in (depopulated_balls or [])}
    # Normalize the ball → signal map so lookups are case-insensitive on the
    # designator (datasheets are inconsistent about "a1" vs "A1").
    sig_map = {k.upper(): v for k, v in (signal_map or {}).items() if v}
    skip = _jedec_row_index(first_row)
    if skip < 0 or first_col < 1:
        msg = f"BGA grid cannot start at {first_row}{first_col}"
        raise ValueError(msg)
    row_names = _jedec_bga_rows(skip + rows)[skip:]
    grid = {f"{letter}{first_col + c}" for letter in row_names for c in range(cols)}
    if depop_set - grid:
        msg = (f"BGA depopulated_balls not on the {rows}x{cols} grid "
               f"({row_names[0]}{first_col}..{row_names[-1]}{first_col + cols - 1}): "
               f"{sorted(depop_set - grid)}")
        raise ValueError(msg)
    if depop_set == grid:
        msg = "BGA depopulated_balls leaves no balls"
        raise ValueError(msg)

    # Place balls. Geometric origin is the grid centroid; pad (r, c) lives at:
    #   x = (c - (cols-1)/2) * pitch
    #   y = (r - (rows-1)/2) * pitch
    # Row index 0 is letter "A" (top, -Y); col index 0 is "1" (left, -X).
    for r in range(rows):
        row_letter = row_names[r]
        y = (r - (rows - 1) / 2) * pitch_mm
        for c in range(cols):
            designator = f"{row_letter}{first_col + c}"
            if designator in depop_set:
                continue
            x = (c - (cols - 1) / 2) * pitch_mm
            pad = Pad(
                number=designator, type=Pad.TYPE_SMT, shape=Pad.SHAPE_CIRCLE,
                at=[x, y], size=[pad_dia, pad_dia],
                # 232 of 234 stock Package_BGA footprints carry paste (SR-2549).
                layers=Pad.LAYERS_SMT,
            )
            # Attach the datasheet signal name (if any) as a pin function so
            # the emitted pad carries the real net name alongside its ball
            # designator. The pad NUMBER stays the designator — that's the
            # symbol↔footprint binding key.
            signal = sig_map.get(designator)
            if signal:
                pad.pinfunction = signal
            fp.append(pad)

    # A1 marker: the stock filled triangle just outside the A1 corner of the
    # body, so the placed part does not cover it.
    if pin1_indicator:
        tip_x, tip_y = -half_x - 0.11, -half_y - 0.11
        fp.append(Polygon(
            nodes=[[tip_x, tip_y], [tip_x - 0.5, tip_y], [tip_x, tip_y - 0.5]],
            layer="F.SilkS", width=SILK_WIDTH,
        ))

    _add_courtyard(fp, half_crtyd_x, half_crtyd_y)
    # A1 keeps its Fab chamfer when that ball is depopulated.
    _add_fab_outline(fp, half_body_x, half_body_y,
                     pin1_xy=(-grid_extent_x / 2, -grid_extent_y / 2))
    return with_mount_attr(fp)


def parse_jedec_row_range(rng: str) -> int:
    """Count JEDEC row designators in a range string like ``"A-P"`` or ``"A-H"``.

    Returns the integer number of rows the range spans, honoring the JEDEC
    convention that skips I, O, Q, S, X, Z. ``"A-P"`` → 14 rows (A through
    P, skipping I and O). Double-letter designators are supported for tall
    grids (``"A-AC"`` spans past the 20 single letters into AA, AB, AC).
    Raises ``ValueError`` for malformed inputs or ranges that include
    skipped letters.
    """
    rng = rng.strip().upper()
    if "-" not in rng:
        # Single designator, e.g. "A" → 1 row, "AA" → 21 rows.
        idx = _jedec_row_index(rng)
        if idx >= 0:
            return idx + 1
        raise ValueError(f"unrecognized JEDEC row designator: {rng!r}")
    start, _, end = rng.partition("-")
    start, end = start.strip(), end.strip()
    start_idx, end_idx = _jedec_row_index(start), _jedec_row_index(end)
    if start_idx < 0 or end_idx < 0:
        raise ValueError(
            f"row range {rng!r} contains a non-JEDEC letter "
            f"(skipped: I, O, Q, S, X, Z); valid: {_JEDEC_ROW_LETTERS}"
        )
    return end_idx - start_idx + 1


# --- explicit-pad-site land patterns (issue SR-86) -----------------------------
#
# The generators above assume REGULAR structure: an even quad split, a uniform
# dual row, a full grid. Power packages break it: heat-relief combs, asymmetric
# per-side counts, depopulated numbers, split thermal pads. `land_pattern` takes
# an explicit table of pad sites instead; each irregular package below is a
# thin, named parameterization of it.


@dataclass(frozen=True)
class PadSite:
    """One explicit pad site for :func:`land_pattern`.

    ``size_x_mm`` / ``size_y_mm`` are the pad's AS-PLACED extents (X and Y on
    the board) — there is no rotation parameter; a "rotated" side pad is just
    a site with swapped extents.

    ``poly_pts_mm`` turns the site into a KiCad custom pad: a polygon outline
    in pad-local coordinates (relative to ``x_mm, y_mm``), with
    ``size_x_mm``/``size_y_mm`` as the small anchor-pad size. This is how
    heat-relief comb pads (TI HotRod VQFN-HR) are expressed.

    Duplicate numbers are allowed on purpose: split thermal pads and
    paste-subdivided lands share one pin number across several sites.
    """

    number: str
    x_mm: float
    y_mm: float
    size_x_mm: float
    size_y_mm: float
    shape: str = Pad.SHAPE_RECT
    layers: tuple[str, ...] = ("F.Cu", "F.Paste", "F.Mask")
    poly_pts_mm: Optional[tuple[tuple[float, float], ...]] = None

    def bbox(self) -> tuple[float, float, float, float]:
        """(x_min, y_min, x_max, y_max) of the copper this site places —
        the polygon outline for custom pads, the pad rect otherwise."""
        if self.poly_pts_mm:
            xs = [self.x_mm + px for px, _ in self.poly_pts_mm]
            ys = [self.y_mm + py for _, py in self.poly_pts_mm]
            return (min(xs), min(ys), max(xs), max(ys))
        return (
            self.x_mm - self.size_x_mm / 2, self.y_mm - self.size_y_mm / 2,
            self.x_mm + self.size_x_mm / 2, self.y_mm + self.size_y_mm / 2,
        )


def land_pattern(
    *,
    name: str,
    pad_sites: Sequence[PadSite],
    body_length_mm: float,
    body_width_mm: float,
    courtyard_clearance_mm: float = CRTYD_CLEARANCE,
    pin1_marker_xy_mm: Optional[tuple[float, float]] = None,
    description: str = "",
    tags: str = "",
) -> Footprint:
    """Emit a footprint from an explicit table of pad sites.

    The generality/safety trade: this builder trusts the caller's geometry
    (that's the point — irregular packages), but still owns the boilerplate
    that every footprint needs and that the compliance verdict checks for:

    * **Courtyard** (F.CrtYd): the bbox of all pad copper (custom-pad
      polygons included) unioned with the body outline, expanded by
      ``courtyard_clearance_mm`` (IPC-7351 density B nominal 0.25 mm).
      Always encloses the copper — even where a vendor reference draws a
      tighter box.
    * **Fab outline** (F.Fab): ``body_length_mm`` × ``body_width_mm``
      centered on the origin.
    * **Reference / value text** placed clear of the courtyard.
    * Optional **pin-1 marker**: a small silk circle at the given position
      (caller-supplied because pin 1 isn't at a predictable corner on
      irregular packages; must be clear of pad copper).
    """
    if not pad_sites:
        raise ValueError("land_pattern needs at least one pad site")
    for s in pad_sites:
        if s.size_x_mm <= 0 or s.size_y_mm <= 0:
            raise ValueError(
                f"pad site {s.number!r} has non-positive size "
                f"{s.size_x_mm}×{s.size_y_mm} mm"
            )
        if not s.number:
            raise ValueError("pad sites must carry a non-empty pad number")

    fp = Footprint(name)
    fp.setDescription(
        description or
        f"{name}: explicit land pattern, {len(pad_sites)} pad sites, "
        f"{body_length_mm}x{body_width_mm}mm body"
    )
    fp.setTags(tags or f"land-pattern {len(pad_sites)}")

    # Courtyard = union(copper bbox, body bbox) + clearance. Kept asymmetric
    # when the pads are (e.g. WQFN top row deeper than the bottom row).
    x_min = min(s.bbox()[0] for s in pad_sites)
    y_min = min(s.bbox()[1] for s in pad_sites)
    x_max = max(s.bbox()[2] for s in pad_sites)
    y_max = max(s.bbox()[3] for s in pad_sites)
    x_min = min(x_min, -body_length_mm / 2) - courtyard_clearance_mm
    y_min = min(y_min, -body_width_mm / 2) - courtyard_clearance_mm
    x_max = max(x_max, body_length_mm / 2) + courtyard_clearance_mm
    y_max = max(y_max, body_width_mm / 2) + courtyard_clearance_mm

    _add_text_fields(fp, name, y_min - 0.5, y_max + 0.5)

    for s in pad_sites:
        if s.poly_pts_mm:
            fp.append(Pad(
                number=s.number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_CUSTOM,
                at=[s.x_mm, s.y_mm], size=[s.size_x_mm, s.size_y_mm],
                layers=list(s.layers),
                primitives=[Polygon(nodes=list(s.poly_pts_mm))],
            ))
        else:
            fp.append(Pad(
                number=s.number, type=Pad.TYPE_SMT, shape=s.shape,
                at=[s.x_mm, s.y_mm], size=[s.size_x_mm, s.size_y_mm],
                layers=list(s.layers),
            ))

    if pin1_marker_xy_mm is not None:
        fp.append(Circle(
            center=list(pin1_marker_xy_mm), radius=0.1,
            layer="F.SilkS", width=SILK_WIDTH,
        ))

    fp.append(RectLine(
        start=[x_min, y_min], end=[x_max, y_max],
        layer="F.CrtYd", width=CRTYD_WIDTH,
    ))
    _add_fab_outline(fp, body_length_mm / 2, body_width_mm / 2)
    return with_mount_attr(fp)


def _row(
    numbers: Sequence[object], *, x0: float, y0: float,
    dx: float = 0.0, dy: float = 0.0,
    size_x: float, size_y: float,
) -> list[PadSite]:
    """Pad sites for a straight row: pin ``numbers[i]`` at
    ``(x0 + i*dx, y0 + i*dy)``. A ``None`` entry skips that position —
    that's how depopulated pin numbers (LT8640 UDCF pins 5/12) keep the
    remaining pins on-grid."""
    return [
        PadSite(
            number=str(n), x_mm=x0 + i * dx, y_mm=y0 + i * dy,
            size_x_mm=size_x, size_y_mm=size_y,
        )
        for i, n in enumerate(numbers) if n is not None
    ]


# The four irregular-package builders below are parameterized from their
# golden reference `.kicad_mod` files under
# tests/datasets/hand_authored_references/ (measured off the goldens — the
# honest source for a "generator reproduces golden" bar; the goldens
# themselves trace to the TI/ADI datasheet land patterns or the LCSC
# vendor conversion, see each docstring). All coordinates in mm, KiCad
# screen coords (+y down).


def vqfn_hr10_rpa(*, name: str = "VQFN-HR-10_RPA") -> Footprint:
    """TI VQFN-HR-10 "HotRod" (RPA0010A) — TPS56A37 and friends.

    Irregular per-pad sites: a 4-pin 0.5 mm-pitch control row on the bottom
    edge, three small corner pads, two large power bars (SW pin 6, VIN pin
    9) that run INTO the package interior, and a comb-shaped heat-relief
    PGND pad (pin 8, emitted as a KiCad custom pad with the polygon outline).
    Not a quad ring — ``qfn()`` rejects pincount=10 and couldn't place these
    sites anyway.

    Dimensions measured from the golden
    ``tps56a37/footprints/VQFN-HR-10_TPS56A37.kicad_mod`` (LCSC C22392669,
    easyeda2kicad conversion of the TI RPA package): 3.0×3.0 mm body,
    0.25×0.6 mm control pads at y=1.32, power-bar extents 1.7×0.25 (SW) and
    2.1×0.4 (VIN), pin-8 comb polygon vertices copied verbatim.
    """
    # Pin-8 heat-relief comb, pad-local coords (anchor at -0.65, -1.32):
    # a full-width bar at the +y side with five teeth reaching -y on the
    # right-hand 1.3 mm. Vertices verbatim from the golden's gr_poly.
    pin8_comb = (
        (1.025195, 0.084988), (1.025195, -0.485089),
        (0.775183, -0.485089), (0.775183, 0.084988),
        (0.525069, 0.084988), (0.525069, -0.485089),
        (0.275031, -0.485089), (0.275031, 0.084988),
        (0.025197, 0.084988), (0.025197, -0.485089),
        (-0.224815, -0.485089), (-0.224815, 0.084988),
        (-1.049985, 0.084988), (-1.049985, 0.484988),
        (1.049985, 0.484988), (1.049985, 0.084988),
    )
    sites = _row([1, 2, 3, 4], x0=-0.75, y0=1.32, dx=0.5, size_x=0.25, size_y=0.6)
    sites += [
        PadSite("5", 1.40, 0.85, 0.6, 0.25),
        PadSite("6", 0.85, -0.45, 1.7, 0.25),     # SW power bar
        PadSite("7", 1.40, -0.95, 0.6, 0.25),
        PadSite(
            "8", -0.65, -1.32, 0.005, 0.005,      # PGND heat-relief comb
            poly_pts_mm=pin8_comb,
        ),
        PadSite("9", -0.65, 0.13, 2.1, 0.4),      # VIN power bar
        PadSite("10", -1.40, 0.85, 0.6, 0.25),
    ]
    return land_pattern(
        name=name, pad_sites=sites,
        body_length_mm=3.0, body_width_mm=3.0,
        pin1_marker_xy_mm=(-1.05, 1.76),          # golden's silk dot position
        description=(
            "TI VQFN-HR-10 (RPA0010A) HotRod land pattern — TPS56A37. "
            "Explicit pad sites incl. SW/VIN power bars and PGND "
            "heat-relief comb (custom pad)."
        ),
        tags="VQFN-HR HotRod 10 TI RPA",
    )


def wqfn_fcrlf33(*, name: str = "WQFN-FCRLF-33") -> Footprint:
    """TI WQFN-FCRLF-33 (VBD0033A) — TPS546C25.

    Asymmetric per-side pin counts (9 left / 6 bottom / 9 right / 6 top,
    with DIFFERENT pitches: 0.45 mm columns, 0.4 mm bottom row, 0.5 mm top
    row) plus a thermal pad split into three 2.2×0.6 mm power lands
    (pins 31/32/33) under the package. ``qfn()`` can only split a pincount
    evenly across 4 sides and emits a single square EP.

    Dimensions measured from the golden
    ``tps546c25/footprints/WQFN-FCRLF-33.kicad_mod`` (hand-authored from
    the TI datasheet recommended land pattern): 4.0×5.0 mm body.
    """
    sites = (
        # Left column: pins 1-9 top→bottom, 0.45 mm pitch.
        _row(range(1, 10), x0=-1.85, y0=-1.8, dy=0.45, size_x=0.5, size_y=0.25)
        # Bottom row: pins 10-15 left→right, 0.4 mm pitch.
        + _row(range(10, 16), x0=-1.0, y0=1.95, dx=0.4, size_x=0.3, size_y=0.7)
        # Right column: pins 16-24 bottom→top, 0.45 mm pitch.
        + _row(range(16, 25), x0=1.85, y0=1.8, dy=-0.45, size_x=0.5, size_y=0.25)
        # Top row: pins 25-30 right→left, 0.5 mm pitch.
        + _row(range(25, 31), x0=1.25, y0=-2.3, dx=-0.5, size_x=0.25, size_y=0.5)
        # Split thermal EP: three power bars under the body.
        + _row([31, 32, 33], x0=0.0, y0=-1.0, dy=1.0, size_x=2.2, size_y=0.6)
    )
    return land_pattern(
        name=name, pad_sites=sites,
        body_length_mm=4.0, body_width_mm=5.0,
        pin1_marker_xy_mm=(-1.85, -2.3),          # golden's silk dot position
        description=(
            "TI WQFN-FCRLF-33 (VBD0033A) land pattern — TPS546C25. "
            "Asymmetric 9/6/9/6 per-side pin counts, per-side pitches, "
            "3-pad split thermal EP (31/32/33)."
        ),
        tags="WQFN FCRLF 33 TI VBD0033A split-EP",
    )


def qfn18_udcf(*, name: str = "QFN18_UDCF") -> Footprint:
    """ADI/LTC UDC-package QFN-18 (4×3 mm, 0.5 mm pitch) — LT8640 (UDCF).

    Irregular in two ways: pin numbers 5 and 12 are DEPOPULATED (numbering
    runs 1-20 over 18 perimeter pads, keeping the remaining pins on-grid)
    and there are two odd interior EP-style pads (21/22) that are neither a
    centered thermal slug nor perimeter pins. No regular generator models
    either trait.

    Dimensions measured from the golden
    ``lt8640/footprints/LT8640_UDCF.kicad_mod`` (LCSC C580326,
    easyeda2kicad conversion of the LTC DWG): 4.0×3.0 mm body, perimeter
    pads 0.3×0.75 (top/bottom rows) and 0.75×0.28 (side columns).
    """
    sites = (
        # Bottom row: pins 1-6 left→right with pin 5's position depopulated.
        _row([1, 2, 3, 4, None, 6], x0=-1.25, y0=1.50, dx=0.5,
             size_x=0.3, size_y=0.75)
        # Right column: pins 7-10 bottom→top.
        + _row([7, 8, 9, 10], x0=2.00, y0=0.75, dy=-0.5,
               size_x=0.75, size_y=0.28)
        # Top row: pins 11-16 right→left with pin 12's position depopulated.
        + _row([11, None, 13, 14, 15, 16], x0=1.25, y0=-1.50, dx=-0.5,
               size_x=0.3, size_y=0.75)
        # Left column: pins 17-20 top→bottom.
        + _row([17, 18, 19, 20], x0=-2.00, y0=-0.75, dy=0.5,
               size_x=0.75, size_y=0.28)
        # Interior EP-style pads (GND lands under the body, off-center).
        + [
            PadSite("21", 1.07, 0.0, 0.5, 0.25),
            PadSite("22", 0.30, 0.0, 0.5, 0.25),
        ]
    )
    return land_pattern(
        name=name, pad_sites=sites,
        body_length_mm=4.0, body_width_mm=3.0,
        pin1_marker_xy_mm=(-1.75, 2.0),           # golden's silk dot position
        description=(
            "ADI/LTC QFN-18 UDC land pattern — LT8640 (UDCF suffix). "
            "Depopulated pin numbers 5/12, two interior EP-style pads "
            "(21/22)."
        ),
        tags="QFN UDC 18 LT8640 ADI LTC depopulated",
    )


def vqfn_rhl0020a(*, name: str = "RHL0020A") -> Footprint:
    """TI VQFN RHL0020A (3.5×4.5 mm) — TPS61088.

    A dual-row body whose corner pins are offset onto the top/bottom edges:
    pins 2-9 and 12-19 form regular 0.5 mm-pitch side columns, but pins
    1/10/11/20 sit rotated on the short edges at y=±2.05, x=±0.75 (1 and 20 at
    the top, numbers counter-clockwise from the top view, as in KiCad's own
    ``Texas_VQFN-RHL-20``; before #573 this was its mirror image), plus a
    large 1.9×3.05 mm center thermal pad (21). Neither a clean dual row
    (``soic()``) nor a quad (``qfn()``) fits.

    Dimensions measured from the golden
    ``tps61088/footprints/RHL0020A.kicad_mod`` (hand-authored from the TI
    datasheet outline + land pattern): 3.5×4.5 mm body, column pads
    0.6×0.24, edge pads 0.24×0.6.
    """
    sites = (
        [PadSite("1", -0.75, -2.05, 0.24, 0.6)]    # top edge, left
        # Left column: pins 2-9 top→bottom.
        + _row(range(2, 10), x0=-1.5, y0=-1.75, dy=0.5, size_x=0.6, size_y=0.24)
        + [
            PadSite("10", -0.75, 2.05, 0.24, 0.6),   # bottom edge, left
            PadSite("11", 0.75, 2.05, 0.24, 0.6),    # bottom edge, right
        ]
        # Right column: pins 12-19 bottom→top.
        + _row(range(12, 20), x0=1.5, y0=1.75, dy=-0.5, size_x=0.6, size_y=0.24)
        + [
            PadSite("20", 0.75, -2.05, 0.24, 0.6),   # top edge, right
            PadSite("21", 0.0, 0.0, 1.9, 3.05),      # center thermal pad
        ]
    )
    return land_pattern(
        name=name, pad_sites=sites,
        body_length_mm=3.5, body_width_mm=4.5,
        pin1_marker_xy_mm=(-0.75, -2.45),          # golden's silk dot position
        description=(
            "TI VQFN RHL0020A land pattern — TPS61088. Dual-row columns "
            "with corner pins offset onto the top/bottom edges "
            "(1/10/11/20), center thermal pad (21)."
        ),
        tags="VQFN RHL0020A 20 TI TPS61088 dual-row corner-pins",
    )
