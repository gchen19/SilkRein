"""Parametric connector footprint generators.

SMT and through-hole connector families that are hard to find correct
footprints for. Mirrors the design of ``kicad_mcp.footprints.generators``:
deterministic dimension-in / Footprint-out, no LLM, no fetching.

Coverage (V1):
  - :func:`pin_header` — through-hole pin headers (1×N / 2×N at 2.54 mm)
  - :func:`pin_header_smt` — surface-mount pin headers
  - :func:`jst` — JST PH / SH / GH / ZH top-entry SMT
  - :func:`screw_terminal` — through-hole 5.08 mm screw terminals
  - :func:`ffc_fpc` — SMT FFC / FPC ribbon connectors
  - :func:`usb_c_receptacle_usb2_16p` / :func:`usb_c_receptacle_usb3_24p`

Deferred (V2 — UL/SnapEDA backend covers most): USB-Micro / RJ45, barrel
jacks. These are vendor-specific enough that a parametric generator would miss
the long tail of mount-tab positions and shell layouts.
"""
from __future__ import annotations

from typing import Optional

from silkrein.parts.connectors.jst_series import JST_SERIES as _JST_SERIES
from silkrein.parts.connectors.jst_series import xh_refusal
from silkrein.parts.footprints.generators import (
    CRTYD_CLEARANCE,
    CRTYD_WIDTH,
    _add_text_fields,
)
from silkrein.parts.footprints.klc_marks import (
    Box,
    courtyard_box,
    decorate_footprint,
    grow_over_silk,
)
from silkrein.parts.footprints.library import with_mount_attr
from silkrein.parts.footprints.writer import Footprint, Pad, Text, pad_row, rect_lines

#: Connector generators mark pin 1 even on a 2-pin part (SR-2694). A connector's
#: pins are not interchangeable — a reversed 2-pin power / battery / JST plug
#: swaps the rail — and ``orientation_silk`` (SR-762) already holds every
#: ``J``/``P`` part to carrying a mark. Pass ``polarized=False`` for a part
#: that really is symmetric (a jumper, a shorting header).
CONNECTOR_POLARIZED_DEFAULT = True


def _finish(fp: Footprint, name: str, body: Box, *, polarized: bool,
            clearance: float = CRTYD_CLEARANCE) -> None:
    """Courtyard, text fields and KLC Fab art for a connector whose pads are
    already appended. The courtyard is union(every pad, the Fab body) +
    ``clearance`` (KLC F5.3, as ``land_pattern`` does) — a body
    wider than its pads, as on a pin header or screw terminal, no longer sticks
    out of it (SR-2694). The silk pin-1 triangle, which a connector body leaves
    no room for inside that box, sits beyond the body and the courtyard grows
    over it (SR-2750). Reference above it, value below — both clear of the mark."""
    crt = courtyard_box(fp, body, clearance)
    tri = decorate_footprint(fp, body, polarized=polarized, keep_in=crt)
    crt = grow_over_silk(crt, tri, clearance)
    _add_text_fields(fp, name, crt[1] - 0.5, crt[3] + 0.5)
    fp.extend(rect_lines(start=[crt[0], crt[1]], end=[crt[2], crt[3]],
                       layer="F.CrtYd", width=CRTYD_WIDTH))

# --- pin headers (THT and SMT) ---------------------------------------------


def pin_header(
    *,
    name: str,
    rows: int = 1,
    cols: int,
    pitch_mm: float = 2.54,
    pad_diameter_mm: float = 1.7,
    drill_diameter_mm: float = 1.0,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """Through-hole pin header (1×N or 2×N) on the standard 2.54 mm grid.

    Pin 1 sits at the upper-left (-X, -Y) with a rectangular pad as the
    orientation marker; subsequent pins are circular. Numbering runs:

      - 1xN: pin 1 at -X, pin N at +X
      - 2xN: pin 1 upper-left, pin 2 below it, pin 3 upper-(N+1)/2-1 to right
        — JEDEC down-then-across convention (matches KiCad PinSocket).

    Default pad/drill (1.7 mm pad, 1.0 mm drill) is IPC-7251 typical for
    0.6 mm header pin diameter; override for thicker pins (square-pin
    breakaway headers may want 1.2 mm drill).
    """
    if rows not in (1, 2):
        raise ValueError(f"pin_header rows must be 1 or 2, got {rows}")
    if cols < 1:
        raise ValueError(f"pin_header cols must be ≥1, got {cols}")
    if drill_diameter_mm >= pad_diameter_mm:
        raise ValueError(
            f"pin_header drill ({drill_diameter_mm} mm) must be smaller "
            f"than pad diameter ({pad_diameter_mm} mm) for annular ring"
        )

    fp = Footprint(name)
    fp.description = (
        description or
        f"Pin header {rows}x{cols}, {pitch_mm}mm pitch, "
        f"{pad_diameter_mm}mm pads / {drill_diameter_mm}mm drill"
    )
    fp.tags = tags or f"pin header THT {rows}x{cols} {pitch_mm}mm"

    half_row_extent = (cols - 1) * pitch_mm / 2
    half_row_span = (rows - 1) * pitch_mm / 2
    pin_index = 1
    # Numbering convention: pin 1 top-left; for 2-row headers, traverse
    # COLUMN-first (pin 1 top, pin 2 bottom, pin 3 next-column-top, etc.)
    # to match KiCad PinSocket / Sullins SBHxxx libraries. For 1-row, just
    # left-to-right.
    for c in range(cols):
        x = -half_row_extent + c * pitch_mm
        for r in range(rows):
            y = -half_row_span + r * pitch_mm
            shape = Pad.SHAPE_RECT if pin_index == 1 else Pad.SHAPE_CIRCLE
            fp.append(Pad(
                number=str(pin_index), type=Pad.TYPE_THT, shape=shape,
                at=[x, y], size=[pad_diameter_mm, pad_diameter_mm],
                drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
            ))
            pin_index += 1

    # Body outline: pin block extent ± half pitch on each axis (covers the
    # plastic shroud around the pins, approximately).
    half_body_x = half_row_extent + pitch_mm / 2
    half_body_y = half_row_span + pitch_mm / 2
    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


def pin_header_smt(
    *,
    name: str,
    rows: int = 1,
    cols: int,
    pitch_mm: float = 2.54,
    pad_length_mm: float = 3.5,
    pad_width_mm: float = 1.0,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """Surface-mount pin header (1×N or 2×N) at 2.54 mm pitch.

    Pads extend outward from the body — long axis on Y, width on X. For
    2-row variants the pads point outward on both ±Y rows. Defaults
    (3.5×1.0 mm pad) match Sullins SBH11-style SMT headers.
    """
    if rows not in (1, 2):
        raise ValueError(f"pin_header_smt rows must be 1 or 2, got {rows}")
    if cols < 1:
        raise ValueError(f"pin_header_smt cols must be ≥1, got {cols}")

    fp = Footprint(name)
    fp.description = (
        description or
        f"SMT pin header {rows}x{cols}, {pitch_mm}mm pitch, "
        f"{pad_length_mm}x{pad_width_mm}mm pads"
    )
    fp.tags = tags or f"pin header SMT {rows}x{cols} {pitch_mm}mm"

    half_row_extent = (cols - 1) * pitch_mm / 2
    half_row_span = (rows - 1) * pitch_mm / 2
    pin_index = 1
    for c in range(cols):
        x = -half_row_extent + c * pitch_mm
        for r in range(rows):
            y = -half_row_span + r * pitch_mm
            shape = Pad.SHAPE_RECT
            fp.append(Pad(
                number=str(pin_index), type=Pad.TYPE_SMT, shape=shape,
                at=[x, y], size=[pad_width_mm, pad_length_mm],
                layers=Pad.LAYERS_SMT,
            ))
            pin_index += 1

    half_body_x = half_row_extent + pitch_mm / 2
    half_body_y = max(half_row_span + pitch_mm / 2, pad_length_mm / 2)
    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


# --- JST connectors --------------------------------------------------------


def jst(
    *,
    name: str,
    series: str,
    pincount: int,
    include_mount_tabs: bool = True,
    pad_length_mm: Optional[float] = None,
    pad_width_mm: Optional[float] = None,
    pitch_mm: Optional[float] = None,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """JST top-entry SMT header (PH / SH / GH / ZH). XH has no such part and is refused.

    The land is the part's named in :data:`.jst_series.JST_SERIES`. An override
    of ``pitch_mm`` / ``pad_length_mm`` / ``pad_width_mm`` keeps every other
    dimension — the pads keep their centre line and the tabs their distance
    from the end pins — and fits no JST part;
    :func:`.jst_series.jst_land_warnings` says so.

    The solder tabs at both ends are numbered ``MP``, as in KiCad's stock
    footprints (one pad net). ``include_mount_tabs=False``
    drops them.

    Pin 1 is at -X with the pins at +Y.
    """
    if series == "XH":
        raise ValueError(xh_refusal(pincount))
    if series not in _JST_SERIES:
        raise ValueError(
            f"jst series must be one of {sorted(_JST_SERIES)}, got {series!r}"
        )
    if pincount < 2:
        raise ValueError(f"jst pincount must be ≥2, got {pincount}")
    land = _JST_SERIES[series]
    pitch = pitch_mm if pitch_mm is not None else land.pitch
    pad_L = pad_length_mm if pad_length_mm is not None else land.pad_size[1]
    pad_W = pad_width_mm if pad_width_mm is not None else land.pad_size[0]

    fp = Footprint(name)
    fp.description = (
        description or
        f"{land.title(series, pincount)} {pincount}-pin top-entry SMT, {pitch}mm pitch"
    )
    fp.tags = tags or f"JST {series} {pincount}pin SMT connector"

    half_row_extent = (pincount - 1) * pitch / 2
    for i in range(pincount):
        fp.append(Pad(
            number=str(i + 1), type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
            at=[-half_row_extent + i * pitch, land.pad_y], size=[pad_W, pad_L],
            layers=Pad.LAYERS_SMT,
        ))

    if include_mount_tabs:
        tab_x = land.tab_x(half_row_extent, pad_W)
        for x_sign in (-1, 1):
            fp.append(Pad(
                number=land.tab_number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                at=[x_sign * tab_x, land.tab_y], size=list(land.tab_size),
                layers=Pad.LAYERS_SMT,
            ))

    _finish(fp, name, land.body(half_row_extent, pad_W, pad_L),
            polarized=polarized, clearance=land.courtyard)
    return with_mount_attr(fp)


# --- screw terminals -------------------------------------------------------


def screw_terminal(
    *,
    name: str,
    pincount: int,
    pitch_mm: float = 5.08,
    pad_diameter_mm: float = 2.4,
    drill_diameter_mm: float = 1.3,
    body_y_extent_mm: float = 4.0,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """Through-hole screw terminal (Phoenix MKDS / Wago 256 style).

    Pin 1 at -X with rectangular pad marker. Standard 5.08 mm pitch (other
    pitches at 3.5 / 3.81 / 7.62 mm exist; pass ``pitch_mm`` for those).
    Defaults match the "1A power-input" class — pass larger pads/drill
    for higher-current blocks (e.g. 14 AWG drives 1.8 mm drill).
    """
    if pincount < 1:
        raise ValueError(f"screw_terminal pincount must be ≥1, got {pincount}")
    if drill_diameter_mm >= pad_diameter_mm:
        raise ValueError(
            f"screw_terminal drill ({drill_diameter_mm} mm) must be smaller "
            f"than pad diameter ({pad_diameter_mm} mm)"
        )

    fp = Footprint(name)
    fp.description = (
        description or
        f"Screw terminal {pincount}-pos, {pitch_mm}mm pitch, "
        f"{pad_diameter_mm}mm pads / {drill_diameter_mm}mm drill"
    )
    fp.tags = tags or f"screw terminal {pincount}-pos {pitch_mm}mm"

    half_row_extent = (pincount - 1) * pitch_mm / 2
    for i in range(pincount):
        x = -half_row_extent + i * pitch_mm
        shape = Pad.SHAPE_RECT if i == 0 else Pad.SHAPE_CIRCLE
        fp.append(Pad(
            number=str(i + 1), type=Pad.TYPE_THT, shape=shape,
            at=[x, 0.0], size=[pad_diameter_mm, pad_diameter_mm],
            drill=drill_diameter_mm, layers=Pad.LAYERS_THT,
        ))

    half_body_x = half_row_extent + pitch_mm / 2
    half_body_y = body_y_extent_mm / 2
    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


# --- FFC / FPC ribbon connectors -----------------------------------------


# Per-pitch sensible defaults sourced from JST / Hirose / Molex datasheets.
# Each entry: (pad_length, pad_width, body_width, mount_tab_size).
_FFC_PITCH_DEFAULTS: dict[float, tuple[float, float, float, float]] = {
    0.5:  (1.5, 0.3, 4.0, 1.6),
    0.8:  (1.8, 0.5, 4.5, 1.8),
    1.0:  (2.0, 0.6, 4.5, 2.0),
    1.25: (2.0, 0.7, 4.5, 2.0),
}
# Padding from the outermost contact pad center to the mount-tab center.
_FFC_MOUNT_TAB_OFFSET_MM = 1.5


def ffc_fpc(
    *,
    name: str,
    pincount: int,
    pitch_mm: float,
    contact_side: str = "top",
    pad_length_mm: Optional[float] = None,
    pad_width_mm: Optional[float] = None,
    body_width_mm: Optional[float] = None,
    mount_tab_size_mm: Optional[float] = None,
    mount_tab_offset_mm: float = _FFC_MOUNT_TAB_OFFSET_MM,
    include_mount_tabs: bool = True,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """Flat flex / flat printed circuit (FFC / FPC) ribbon connector.

    Single row of SMD contact pads on F.Cu (pitch + pincount per spec),
    flanked by two mechanical-only mount tabs that hold the connector
    body to the board. Pin 1 sits at -X with a rectangular pad (the
    orientation marker); pins 2..N are circular SMD.

    ``contact_side`` is metadata only ("top" / "bottom") — both
    variants share the same PCB footprint geometry; the difference is
    which side of the flex cable makes contact with the connector's
    metal blades. Pick to match your cable / connector pair.

    Per-pitch defaults are pulled from JST FH / Hirose FH series
    datasheets. Override any of ``pad_length_mm`` / ``pad_width_mm``
    / ``body_width_mm`` / ``mount_tab_size_mm`` when the chosen part
    differs from the family nominal.

    ``include_mount_tabs=False`` drops the mount tabs (a few low-cost
    parts don't have them).

    Common parts this generator covers:
      * **0.5 mm pitch** (display ribbons): Hirose FH12 / FH35C,
        JST 04FMN-BTK-A, Molex 52207 — 4-50 pin
      * **1.0 mm pitch** (printer / utility ribbons): JST PHB / FFC,
        Molex 51281 — 4-30 pin
      * **1.25 mm pitch** (older): Hirose FH26 — 4-20 pin
    """
    if pincount < 2:
        raise ValueError(f"ffc_fpc pincount must be ≥2, got {pincount}")
    if contact_side not in ("top", "bottom"):
        raise ValueError(
            f"ffc_fpc contact_side must be 'top' or 'bottom', got {contact_side!r}"
        )

    defaults = _FFC_PITCH_DEFAULTS.get(pitch_mm)
    if defaults is None:
        # No per-pitch default — caller must supply pad dims explicitly.
        if pad_length_mm is None or pad_width_mm is None:
            raise ValueError(
                f"ffc_fpc has no defaults for pitch {pitch_mm} mm — supply "
                f"pad_length_mm + pad_width_mm explicitly"
            )
        defaults_pad_l, defaults_pad_w, defaults_body, defaults_tab = (
            pad_length_mm, pad_width_mm, 4.5, 2.0,
        )
    else:
        defaults_pad_l, defaults_pad_w, defaults_body, defaults_tab = defaults

    pad_l = pad_length_mm if pad_length_mm is not None else defaults_pad_l
    pad_w = pad_width_mm if pad_width_mm is not None else defaults_pad_w
    body_y = body_width_mm if body_width_mm is not None else defaults_body
    tab = mount_tab_size_mm if mount_tab_size_mm is not None else defaults_tab

    if pad_w >= pitch_mm:
        raise ValueError(
            f"ffc_fpc pad_width_mm ({pad_w}) must be < pitch_mm ({pitch_mm}) "
            f"to avoid copper-to-copper overlap between adjacent contacts"
        )

    fp = Footprint(name)
    fp.description = (
        description or
        f"FFC/FPC ribbon connector {pincount}-pos, {pitch_mm}mm pitch, "
        f"{contact_side}-contact"
    )
    fp.tags = (
        tags or
        f"FFC FPC ribbon connector {pincount}-pos {pitch_mm}mm {contact_side}"
    )

    # Contact pad row: centered at origin, single row along Y=0.
    half_row_extent = (pincount - 1) * pitch_mm / 2
    contact_outermost_x = half_row_extent

    # The default mount_tab_offset works for small pitches (≤1.0 mm) but
    # gets too tight on larger pitches where the contact-pad width is
    # bigger. Compute the minimum offset needed to clear KiCad's default
    # 0.2 mm pad-to-pad clearance + a small safety margin, and lift the
    # user-supplied offset up to it.
    min_offset = (tab + pad_w) / 2 + 0.25
    tab_x = contact_outermost_x + max(mount_tab_offset_mm, min_offset)

    if include_mount_tabs:
        half_body_x = tab_x + tab / 2
    else:
        half_body_x = contact_outermost_x + pad_l / 2
    half_body_y = body_y / 2

    # Contact pads — pin 1 at -X (rectangular for orientation), 2..N circular.
    for i in range(pincount):
        x = -half_row_extent + i * pitch_mm
        shape = Pad.SHAPE_RECT if i == 0 else Pad.SHAPE_OVAL
        fp.append(Pad(
            number=str(i + 1), type=Pad.TYPE_SMT, shape=shape,
            at=[x, 0.0], size=[pad_w, pad_l],
            layers=Pad.LAYERS_SMT,
        ))

    # Mount tabs — mechanical-only (empty pin number, no F.Mask exposure).
    if include_mount_tabs:
        for x_sign in (-1, 1):
            fp.append(Pad(
                number="", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
                at=[x_sign * tab_x, 0.0],
                size=[tab, tab],
                layers=["F.Cu", "F.Paste", "F.Mask"],
            ))

    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


# --- USB-C receptacle (USB 2.0-only 16P) ---------------------------------


# Land pattern of the GCT USB4105 (16P, USB 2.0, top mount), from the
# "Recommended PCB Layout" of https://gct.co/files/drawings/usb4105.pdf. The
# stock Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
# agrees on every number. Drawing dimension -> value here:
#   * 8.64 between shell legs, 6.40 / 4.80 between the GND / VBUS lands
#   * 8 signal lands 0.30 wide at 0.50 pitch spanning 3.50, in the order
#     B8 A5 B7 A6 A7 B6 A8 B5; 4 power lands 0.60 wide; all 1.15 tall
#   * from the front-leg centre: 2.60 to the PCB edge, 3.68 back to the pegs,
#     4.18 back to the lands' near edge and the rear-leg centre
#   * component outline 8.94 x 7.35, its front on the PCB edge
# Only the power lands carry two contacts (A1/B12, A4/B9, B4/A9, B1/A12): those
# are GND or VBUS on both. No signal land is shared (SR-3051).
#
# Each entry: (pad_number, x_mm, width_mm).
_USB_C_16P_PADS: tuple[tuple[str, float, float], ...] = (
    ("A1",  -3.20, 0.6), ("B12", -3.20, 0.6),   # GND
    ("A4",  -2.40, 0.6), ("B9",  -2.40, 0.6),   # VBUS
    ("B8",  -1.75, 0.3),                        # SBU2
    ("A5",  -1.25, 0.3),                        # CC1
    ("B7",  -0.75, 0.3),                        # Dn2
    ("A6",  -0.25, 0.3),                        # Dp1
    ("A7",   0.25, 0.3),                        # Dn1
    ("B6",   0.75, 0.3),                        # Dp2
    ("A8",   1.25, 0.3),                        # SBU1
    ("B5",   1.75, 0.3),                        # CC2
    ("B4",   2.40, 0.6), ("A9",   2.40, 0.6),   # VBUS
    ("B1",   3.20, 0.6), ("A12",  3.20, 0.6),   # GND
)
_USB_C_16P_PAD_Y = -3.68
_USB_C_16P_PAD_H = 1.15
# Shield THT mount-tab positions (4 per the GCT drawing).
_USB_C_16P_SHIELD_POSITIONS: tuple[tuple[float, float, float], ...] = (
    # (x, y, oval_y_drill) — rear tabs are taller for housing retention
    (-4.32, -3.105, 1.7),
    ( 4.32, -3.105, 1.7),
    (-4.32,  1.075, 1.4),
    ( 4.32,  1.075, 1.4),
)
# Non-plated alignment pegs: 5.78 apart, 3.68 behind the front legs.
_USB_C_16P_NPTH_POSITIONS: tuple[tuple[float, float], ...] = (
    (-2.89, -2.605),
    ( 2.89, -2.605),
)


def _shell_leg(**kw) -> Pad:
    """A plated shell leg: numbered ``SH`` (one chassis net) and marked
    ``pad_prop_mechanical``, as the stock receptacles are — KiCad's
    ``footprint_type_mismatch`` then reads the part as SMD (SR-3051)."""
    pad = Pad(number="SH", type=Pad.TYPE_THT, shape=Pad.SHAPE_OVAL, **kw)
    pad.kicad_property = "pad_prop_mechanical"
    return pad


def usb_c_receptacle_usb2_16p(
    *,
    name: str,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """USB Type-C receptacle, USB 2.0-only 16-pin, top-mount horizontal.

    Pad layout matches the GCT USB4105-XX-A series — the canonical
    low-cost variant used in most USB 2.0 / power-only designs (also
    sold under Korean Hroparts, JAE DX07, Molex 217175 with compatible
    PCB landings). Same PCB land as the
    Connector_USB:USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal
    that ships in KiCad's stock library.

    Pad numbering follows the USB-C connector spec:
      - **A1 / A12 / B1 / B12** = GND (4 pads — share net externally)
      - **A4 / A9 / B4 / B9** = VBUS (4 pads — share net externally)
      - **A5** = CC1, **B5** = CC2 (configuration channels)
      - **A6 / B6** = Dp1 / Dp2 (USB 2.0 D+ — short to same net)
      - **A7 / B7** = Dn1 / Dn2 (USB 2.0 D- — short to same net)
      - **A8 / B8** = SBU1 / SBU2 (sideband — leave floating unless using DP/HDMI Alt Mode)

    :func:`usb_c_16p_pin_signals` returns the same map.

    Shield mount tabs (4× "SH"-numbered THT) hold the metal housing to
    the board and should connect to chassis GND. Two non-plated
    through-holes provide mechanical alignment with the connector's
    pegs.

    The 24-pin USB 3.x variant has different pad positions (it populates
    the SuperSpeed positions 2/3/10/11 as well) — see
    :func:`usb_c_receptacle_usb3_24p`.
    """
    fp = Footprint(name)
    fp.description = (
        description or
        "USB Type-C receptacle, USB 2.0-only 16P, top-mount horizontal "
        "(GCT USB4105 / equivalent)"
    )
    fp.tags = (
        tags or "USB Type-C receptacle USB2.0 16P top-mount horizontal"
    )

    # The drawing's component outline, 8.94 x 7.35, centred on the origin.
    half_body_x, half_body_y = 4.47, 3.675

    # Signal pads.
    for number, x, pad_w in _USB_C_16P_PADS:
        fp.append(Pad(
            number=number, type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
            at=[x, _USB_C_16P_PAD_Y], size=[pad_w, _USB_C_16P_PAD_H],
            layers=Pad.LAYERS_SMT,
        ))

    # Shield THT mount tabs (oval through-holes, all numbered "SH" so
    # KiCad treats them as one mechanical net).
    for sx, sy, oval_drill_y in _USB_C_16P_SHIELD_POSITIONS:
        size_y = 1.8 if oval_drill_y == 1.4 else 2.1
        fp.append(_shell_leg(
            at=[sx, sy], size=[1.0, size_y], drill=[0.6, oval_drill_y],
            # Paste in the hole, as stock: the legs reflow with the signals.
            layers=[*Pad.LAYERS_THT, "F.Paste"],
        ))

    # Non-plated alignment holes (mechanical only — no net, no copper).
    for npx, npy in _USB_C_16P_NPTH_POSITIONS:
        fp.append(Pad(
            number="", type=Pad.TYPE_NPTH, shape=Pad.SHAPE_CIRCLE,
            at=[npx, npy], size=[0.65, 0.65],
            drill=0.65,
            layers=["*.Cu", "*.Mask"],
        ))

    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


# --- USB-C receptacle (USB 3.x / SuperSpeed, full 24P) -------------------


# Full USB-C signal map (both rows, dual-orientation). Pad numbers follow the
# USB Type-C spec's A1..A12 / B1..B12 position labels; the value is the signal
# that position carries. The two rows are point-symmetric so the cable mates
# in either flip orientation (e.g. A1 GND ↔ B1 GND, A5 CC1 ↔ B5 CC2). Callers
# tie same-signal pads together on the net (all four GND, both VBUS pairs, the
# D± pairs, etc.); the two CC lines stay separate for orientation detection.
_USB_C_24P_PIN_SIGNALS: dict[str, str] = {
    # Row A (front) — A1..A12 left → right
    "A1":  "GND",    "A2":  "SSTXp1", "A3":  "SSTXn1", "A4":  "VBUS",
    "A5":  "CC1",    "A6":  "Dp1",    "A7":  "Dn1",    "A8":  "SBU1",
    "A9":  "VBUS",   "A10": "SSRXn2", "A11": "SSRXp2", "A12": "GND",
    # Row B (back) — B1..B12; physical order runs right → left, mirroring A
    "B1":  "GND",    "B2":  "SSTXp2", "B3":  "SSTXn2", "B4":  "VBUS",
    "B5":  "CC2",    "B6":  "Dp2",    "B7":  "Dn2",    "B8":  "SBU2",
    "B9":  "VBUS",   "B10": "SSRXn1", "B11": "SSRXp1", "B12": "GND",
}


# Land-pattern geometry for the full 24-pin SMD receptacle. Dimensions taken
# from the JAE DX07S024WJ1R350 — the canonical full-featured USB 3.x SMD
# receptacle whose PCB land is shared (compatible landings) by the widely
# cloned generic "USB-C 24P SMD" part (HRO/GCT/Korean equivalents). Same
# stock land as Connector_USB:USB_C_Receptacle_JAE_DX07S024WJ1R350.
#
#   * signal pads: 0.27 × 1.4 mm, 0.5 mm pitch, two rows at y = ±2.3 mm
#   * Row A at y = -2.3 (A1 at -X), Row B at y = +2.3 (B1 at +X, mirrored)
#   * 6 shield / mounting THT tabs on net "SH" (2 corner + 1 mid per side)
#   * 2 non-plated alignment holes
# ASSUMPTION: exact tab/hole coordinates below match the JAE drawing; generic
# clones vary by ≤0.1 mm and remain within the same courtyard.
_USB_C_24P_PITCH_MM = 0.5
_USB_C_24P_PAD_W = 0.27
_USB_C_24P_PAD_H = 1.4
_USB_C_24P_ROW_Y = 2.3           # |y| of each signal row
# Shield mount tabs: (x, y, size_x, size_y, drill_x, drill_y). All rotated 90°.
_USB_C_24P_SHIELD_POSITIONS: tuple[tuple[float, float, float, float, float, float], ...] = (
    (-4.1, -3.07, 1.2, 1.7, 0.8, 1.3),    # top-left corner tab
    (-4.1,  3.07, 1.2, 1.7, 0.8, 1.3),    # bottom-left corner tab
    (-3.775, 0.0, 0.95, 1.35, 0.55, 0.95),  # left mid tab
    ( 3.775, 0.0, 0.95, 1.35, 0.55, 0.95),  # right mid tab
    ( 4.1, -3.07, 1.2, 1.7, 0.8, 1.3),    # top-right corner tab
    ( 4.1,  3.07, 1.2, 1.7, 0.8, 1.3),    # bottom-right corner tab
)
# Non-plated alignment holes: (x, y, size_x, size_y). Second is a slot (oval).
# At the stock JAE X (±3.5). They sat at ±3.65 until SR-3051 to clear a 0.239 mm
# hole gap — the gap of a ROUND 0.85 mm hole; the slot's is 0.250 mm.
_USB_C_24P_NPTH_POSITIONS: tuple[tuple[float, float, float, float], ...] = (
    (-3.5, -1.35, 0.6, 0.6),
    ( 3.5, -1.35, 0.85, 0.6),
)


def usb_c_receptacle_usb3_24p(
    *,
    name: str,
    description: str = "",
    tags: str = "",
    polarized: bool = CONNECTOR_POLARIZED_DEFAULT,
) -> Footprint:
    """USB Type-C receptacle, full 24-pin USB 3.x / SuperSpeed SMD, dual-row.

    The complete USB-C pinout — unlike :func:`usb_c_receptacle_usb2_16p`
    this populates all 24 contacts, including the SuperSpeed differential
    pairs (SSTX / SSRX at positions 2/3/10/11), so it supports USB 3.2 /
    USB4 / DisplayPort Alt Mode as well as USB 2.0 + PD.

    Pad numbering follows the USB Type-C spec's A1..A12 / B1..B12 position
    labels; :data:`_USB_C_24P_PIN_SIGNALS` maps each position to its signal
    (also exposed via :func:`usb_c_24p_pin_signals`). The two rows are
    point-symmetric so the cable mates in either flip orientation:

      - **GND** — A1 / A12 / B1 / B12 (tie all four together)
      - **VBUS** — A4 / A9 / B4 / B9 (tie all four together)
      - **CC1** = A5, **CC2** = B5 (keep separate — orientation / PD)
      - **D+ / D-** — A6/A7 (Dp1/Dn1) and B6/B7 (Dp2/Dn2); each flip
        orientation routes one pair, so short A6↔B6 and A7↔B7
      - **SSTX pair 1** = A2/A3, **SSTX pair 2** = B2/B3
      - **SSRX pair 1** = B11/B10, **SSRX pair 2** = A11/A10
      - **SBU1** = A8, **SBU2** = B8 (sideband — DP Alt Mode / debug)

    Land pattern follows the JAE DX07S024WJ1R350 (0.5 mm signal pitch, two
    rows at y = ±2.3 mm). Six "SH"-numbered THT tabs anchor the metal
    housing to the board (tie to chassis GND); two non-plated holes provide
    mechanical alignment. Same PCB land as the bundled
    Connector_USB:USB_C_Receptacle_JAE_DX07S024WJ1R350.
    """
    fp = Footprint(name)
    fp.description = (
        description or
        "USB Type-C receptacle, full 24P USB 3.x / SuperSpeed SMD "
        "(JAE DX07S024WJ1R350 / equivalent)"
    )
    fp.tags = (
        tags or "USB Type-C receptacle USB3 SuperSpeed 24P SMD"
    )

    pad_w, pad_h = _USB_C_24P_PAD_W, _USB_C_24P_PAD_H
    pitch = _USB_C_24P_PITCH_MM
    row_y = _USB_C_24P_ROW_Y
    half_row_extent = 11 * pitch / 2   # 12 pads/row → (12-1)*pitch/2 = 2.75

    # Body / courtyard extents — cover the signal rows + shield tabs.
    half_body_x = 4.8
    half_body_y = 4.0

    # Row A (front, -Y): A1 at -X → A12 at +X.
    for i in range(12):
        x = -half_row_extent + i * pitch
        fp.append(Pad(
            number=f"A{i + 1}", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
            at=[x, -row_y], size=[pad_w, pad_h],
            layers=Pad.LAYERS_SMT,
        ))
    # Row B (back, +Y): B1 at +X → B12 at -X (mirrors row A for dual-orientation).
    for i in range(12):
        x = half_row_extent - i * pitch
        fp.append(Pad(
            number=f"B{i + 1}", type=Pad.TYPE_SMT, shape=Pad.SHAPE_RECT,
            at=[x, row_y], size=[pad_w, pad_h],
            layers=Pad.LAYERS_SMT,
        ))

    # Shield / mounting THT tabs — all numbered "SH" so KiCad ties them to a
    # single mechanical (chassis-GND) net. Oval holes, rotated 90°.
    for sx, sy, size_x, size_y, drill_x, drill_y in _USB_C_24P_SHIELD_POSITIONS:
        fp.append(_shell_leg(
            at=[sx, sy], rotation=90, size=[size_x, size_y],
            drill=[drill_x, drill_y], layers=Pad.LAYERS_THT,
        ))

    # Non-plated alignment holes (mechanical only — no net, no copper).
    for npx, npy, size_x, size_y in _USB_C_24P_NPTH_POSITIONS:
        shape = Pad.SHAPE_CIRCLE if size_x == size_y else Pad.SHAPE_OVAL
        fp.append(Pad(
            number="", type=Pad.TYPE_NPTH, shape=shape,
            at=[npx, npy], size=[size_x, size_y],
            drill=[size_x, size_y] if shape == Pad.SHAPE_OVAL else size_x,
            layers=["*.Cu", "*.Mask"],
        ))

    _finish(fp, name, (-half_body_x, -half_body_y, half_body_x, half_body_y),
            polarized=polarized)
    return with_mount_attr(fp)


def usb_c_24p_pin_signals() -> dict[str, str]:
    """Return the full 24-pin USB-C position→signal map (copy).

    Keys are the USB Type-C position labels (``A1``..``A12`` / ``B1``..
    ``B12``) used as pad numbers by :func:`usb_c_receptacle_usb3_24p`;
    values are the signal each position carries (``GND`` / ``VBUS`` /
    ``CC1`` / ``SSTXp1`` / ...).
    """
    return dict(_USB_C_24P_PIN_SIGNALS)


def usb_c_16p_pin_signals() -> dict[str, str]:
    """:func:`usb_c_24p_pin_signals` for the contacts the 16P receptacle has."""
    present = {number for number, _x, _w in _USB_C_16P_PADS}
    return {n: s for n, s in _USB_C_24P_PIN_SIGNALS.items() if n in present}


__all__ = [
    "ffc_fpc",
    "jst",
    "pin_header",
    "pin_header_smt",
    "screw_terminal",
    "usb_c_16p_pin_signals",
    "usb_c_24p_pin_signals",
    "usb_c_receptacle_usb2_16p",
    "usb_c_receptacle_usb3_24p",
]
