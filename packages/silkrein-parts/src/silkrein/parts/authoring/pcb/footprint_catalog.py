"""Parametric footprint catalog (passives, small packages, multi-pin ICs).

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

from typing import Optional

# The land table is plain data and lives in core (SR-3087); re-exported here.
from silkrein.core.authoring.passive_lands import PASSIVE_FAMILIES as _PASSIVE_FAMILIES

# --- footprint catalog ---
# Each entry describes the pads for a footprint family. ``pads`` is a list of
# (pad_number, (x_mm, y_mm), (w_mm, h_mm)) entries. Keep these aligned with
# Phase 10a's parametric generators (IPC-7351 density B).


def _build_passive_catalog() -> dict[str, dict]:
    catalog: dict[str, dict] = {}
    for name, (pw, ph, pitch) in _PASSIVE_FAMILIES.items():
        half = pitch / 2
        catalog[name] = {
            "pads": [
                ("1", (-half, 0.0), (pw, ph)),
                ("2", (half, 0.0), (pw, ph)),
            ],
            "attr": "smd",
            "namespace": f"kicad_mcp:R_{name}",
        }
    return catalog


def supported_passive_packages() -> list[dict]:
    """Enumerate the two-pad passive footprint families the emitter can build.

    Returns one entry per family in ascending physical size, each carrying the
    catalog ``key`` (usable directly as ``PartSpec.footprint``), imperial +
    metric size codes, pad geometry (``pad_w_mm``/``pad_h_mm``/``pitch_mm``),
    the nominal occupied ``area_mm2`` (borrowed from the part-triage size table
    so sourcing constraints and emission share one scale), and
    ``min_pad_gap_mm`` — the copper gap between the two lands, which the
    board's clearance rule must not exceed. Geometry follows KiCad's stock
    land patterns. The tightest packages fall under KiCad's default 0.2 mm
    clearance: 0201 (0.18 mm gap) needs a finer ``BoardSpec.design_rules``
    clearance, and 01005 (0.10 mm gap) sits below every current fab profile's
    clearance floor (JLCPCB 0.127 mm, generic 0.15 mm) — it emits and passes
    ERC but is not DRC-clean-manufacturable without a pad-to-pad exception or
    a finer fab. This is the machine-readable menu an agent consults before
    choosing a package density — see issue SR-352.
    """
    try:  # triage owns the canonical size ordering; reuse it, don't fork it.
        from silkrein.parts.footprints.triage import _PACKAGE_AREA  # local: avoid import cycle
    except Exception:  # pragma: no cover - triage always importable in practice
        _PACKAGE_AREA = {}
    # 01005 = 0402 metric, 0201 = 0603 metric, then imperial → metric shift.
    _METRIC = {
        "01005": "0402M", "0201": "0603M", "0402": "1005M",
        "0603": "1608M", "0805": "2012M", "1206": "3216M",
    }
    out: list[dict] = []
    for name, (pw, ph, pitch) in _PASSIVE_FAMILIES.items():
        out.append({
            "key": name,
            "code": name,
            "metric": _METRIC.get(name),
            "pad_w_mm": pw,
            "pad_h_mm": ph,
            "pitch_mm": round(pitch, 4),
            "min_pad_gap_mm": round(pitch - pw, 4),
            "area_mm2": _PACKAGE_AREA.get(name),
        })
    out.sort(key=lambda e: (e["area_mm2"] is None, e["area_mm2"] or 0.0))
    return out


# --- multi-pin IC catalog entries ------------------------------------------
# Pad geometries computed from IPC-7351 density-B conventions; match the
# parametric generators in :mod:`kicad_mcp.footprints.generators`. Pin
# numbering is counter-clockwise per IPC, matching KiCad convention. Add
# new packages by calling ``_soic_pads`` / ``_qfn_pads`` with manufacturer
# land-pattern dimensions.


def _soic_pads(
    pincount: int, pitch: float,
    pad_len: float, pad_w: float, pad_span: float,
) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """Two-row SMT pad layout (SOIC, SOP, MSOP, TSSOP, SSOP).

    ``pad_span`` = center-to-center distance between the two pad rows.
    Pin 1 is upper-left; numbering runs down the left column, then up the
    right column (counter-clockwise looking at the top of the package).
    """
    if pincount % 2 != 0 or pincount < 2:
        raise ValueError(f"SOIC pincount must be a positive even number, got {pincount}")
    n = pincount // 2
    half_span = pad_span / 2
    half_row = (n - 1) * pitch / 2
    pads = []
    # Left column: pins 1..n, top-to-bottom.
    for i in range(n):
        pads.append((str(i + 1), (-half_span, -half_row + i * pitch), (pad_len, pad_w)))
    # Right column: pins n+1..2n, bottom-to-top (CCW continuation).
    for i in range(n):
        pads.append((str(n + i + 1), (half_span, half_row - i * pitch), (pad_len, pad_w)))
    return pads


def _qfn_pads(
    pincount: int, pitch: float,
    pad_len: float, pad_w: float, pad_span: float,
    ep_size: Optional[float] = None,
) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """Four-sided SMT pad layout (QFN, DFN, LGA). Optional exposed pad.

    Pad ``length`` extends outward from the body; ``width`` is parallel to
    the body edge. Left/right rows share ``(pad_len, pad_w)``; top/bottom
    rows are the same pad rotated 90° so the size tuple swaps. Pin 1
    upper-left, numbering CCW. ``ep_size`` adds a centered thermal pad
    numbered ``pincount + 1``.
    """
    if pincount % 4 != 0 or pincount < 4:
        raise ValueError(f"QFN pincount must be a positive multiple of 4, got {pincount}")
    n = pincount // 4
    half_span = pad_span / 2
    row_ext = (n - 1) * pitch / 2
    pads = []
    # Left: pins 1..n (top-to-bottom).
    for i in range(n):
        pads.append((str(i + 1), (-half_span, -row_ext + i * pitch), (pad_len, pad_w)))
    # Bottom: pins n+1..2n (left-to-right). Pad rotated 90°.
    for i in range(n):
        pads.append((str(n + i + 1), (-row_ext + i * pitch, half_span), (pad_w, pad_len)))
    # Right: pins 2n+1..3n (bottom-to-top).
    for i in range(n):
        pads.append((str(2 * n + i + 1), (half_span, row_ext - i * pitch), (pad_len, pad_w)))
    # Top: pins 3n+1..4n (right-to-left). Rotated 90°.
    for i in range(n):
        pads.append((str(3 * n + i + 1), (row_ext - i * pitch, -half_span), (pad_w, pad_len)))
    if ep_size is not None:
        pads.append((str(pincount + 1), (0.0, 0.0), (ep_size, ep_size)))
    return pads


def _sot_dual_col_pads(
    pincount: int, *, pitch: float, col_dx: float, pad_len: float, pad_w: float,
) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """Real two-COLUMN SOT-23 / SC-70 land pattern for the 5- and 6-lead bodies,
    matching KiCad's ``Package_TO_SOT_SMD`` family. Pin numbering wraps
    counter-clockwise — DOWN the left column (1..k, top→bottom in board y), then
    UP the right column (k+1..N, bottom→top) — so on a 5-lead part pin 1 and pin
    N land at the two TOP corners on OPPOSITE sides. The 5-lead right column has
    one fewer pad than the left, and the MISSING pad is the middle row (KiCad
    SOT-23-5/SC-70-5), not the top — so the right column takes the extreme rows.
    Pads are landscape: ``pad_len`` along the lead (x), ``pad_w`` across (y).

    This replaces the earlier generic 3+2 two-ROW layout, which numbered the
    right-column pins on the wrong physical sides (an LDO's OUT pin ended up
    beside its NC pin instead of opposite its IN pin) and oversized the courtyard.
    """
    left = (pincount + 1) // 2            # 3 for both 5 and 6
    right = pincount - left               # 2 / 3
    rows = [(-(left - 1) * pitch / 2) + i * pitch for i in range(left)]
    pads = [(str(1 + i), (-col_dx, rows[i]), (pad_len, pad_w)) for i in range(left)]
    # right column rows, bottom→top; the 5-lead case drops the MIDDLE row.
    rrows = (list(reversed(rows)) if right == left else [rows[-1], rows[0]])
    pads += [(str(left + 1 + i), (col_dx, rrows[i]), (pad_len, pad_w))
             for i in range(right)]
    return pads


def _sot23_pads(
    pincount: int,
) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """SOT-23 land pattern (3, 5, or 6 leads), matching KiCad
    ``Package_TO_SOT_SMD:SOT-23[-5/-6]`` — 0.95 mm pitch, landscape pads.

    The 3-lead body is its own geometry (two leads left at 1.9 mm pitch, one lead
    centred on the right); the 5/6-lead bodies are the two-column
    :func:`_sot_dual_col_pads` form. Pad NUMBERS are what the netlist maps to, and
    now the physical positions match the real package so placement + routing see
    IN/OUT on opposite sides.
    """
    if pincount == 3:
        return [("1", (-0.9375, -0.95), (1.475, 0.6)),
                ("2", (-0.9375, 0.95), (1.475, 0.6)),
                ("3", (0.9375, 0.0), (1.475, 0.6))]
    if pincount in (5, 6):
        return _sot_dual_col_pads(pincount, pitch=0.95, col_dx=1.1375,
                                  pad_len=1.325, pad_w=0.6)
    raise ValueError(f"SOT-23 pincount must be 3, 5, or 6, got {pincount}")


def _dual_row_ep_pads(
    pincount: int, *, pitch: float, pad_len: float, pad_w: float,
    pad_span: float, ep_w: float, ep_h: float,
) -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """:func:`_soic_pads` plus a centered rectangular exposed pad.

    The EP is numbered ``pincount + 1`` (matching the QFN convention and the
    ``Conn_01x(N+1)`` default symbol). ``ep_w`` (x, across the rows) must
    leave >= 0.2 mm to the pad inner edge at ``pad_span/2 - pad_len/2``.
    """
    pads = _soic_pads(pincount, pitch=pitch, pad_len=pad_len,
                      pad_w=pad_w, pad_span=pad_span)
    pads.append((str(pincount + 1), (0.0, 0.0), (ep_w, ep_h)))
    return pads


def _lfcsp19_lt7826_pads() -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """ADI LT7826 19(16)-lead LFCSP (CP-19-1), 3x3 mm, 0.50 mm pitch.

    16 perimeter leads (4/side, CCW from upper-left) PLUS three large stacked
    center exposed pads — 17=SWH, 18=VLOW, 19=SWL — internally bonded to the
    switch/voltage nodes (datasheet p7-8, Outline Dimensions p17). This is NOT a
    plain QFN-16+EP: the thermal area is three separate signal lands, so we can't
    use :func:`_qfn_pads`. Dimensions from the Recommended Solder Pad Layout:
    body 3.00 SQ, pitch 0.50 BSC, perimeter pad 0.65 (radial) x 0.25, center
    pads 1.29 x 0.42 stacked with 0.20 gaps.

    Perimeter pin order matches the datasheet Pin Configuration (top view):
    1-4 left (RUN/MODE/FAULT/INTVCC), 5-8 bottom (SGND/BSTL/PGND/PGND),
    9-12 right (SWL/VLOW/VLOW/SWH), 13-16 top (VHIGH/VHIGH/BSTH/FLV).
    """
    pitch = 0.50
    pad_len, pad_w = 0.65, 0.25      # radial length, edge-parallel width
    half_span = 1.425                # pad center; outer tip at 3.50/2 = 1.75
    row_ext = (4 - 1) * pitch / 2    # 0.75 — 4 pads/side
    pads: list[tuple[str, tuple[float, float], tuple[float, float]]] = []
    # Left: 1-4 (top-to-bottom).
    for i in range(4):
        pads.append((str(1 + i), (-half_span, -row_ext + i * pitch), (pad_len, pad_w)))
    # Bottom: 5-8 (left-to-right), pad rotated 90°.
    for i in range(4):
        pads.append((str(5 + i), (-row_ext + i * pitch, half_span), (pad_w, pad_len)))
    # Right: 9-12 (bottom-to-top).
    for i in range(4):
        pads.append((str(9 + i), (half_span, row_ext - i * pitch), (pad_len, pad_w)))
    # Top: 13-16 (right-to-left), rotated 90°.
    for i in range(4):
        pads.append((str(13 + i), (row_ext - i * pitch, -half_span), (pad_w, pad_len)))
    # Three stacked center exposed pads: 17=SWH (top), 18=VLOW (mid), 19=SWL
    # (bottom). 1.29 wide x 0.42 tall, 0.20 vertical gap -> pitch 0.62.
    ep_w, ep_h, ep_pitch = 1.29, 0.42, 0.62
    pads.append(("17", (0.0, -ep_pitch), (ep_w, ep_h)))
    pads.append(("18", (0.0, 0.0), (ep_w, ep_h)))
    pads.append(("19", (0.0, ep_pitch), (ep_w, ep_h)))
    return pads


def _lqfn40_rvf_pads() -> list[tuple[str, tuple[float, float], tuple[float, float]]]:
    """TI TPS546C23 RVF / RVF0040A — 40-pin LQFN-CLIP (QFN, no lead) with an
    exposed thermal pad, 5.0 x 7.0 mm body, 0.50 mm pitch (Package Outline p97,
    Land Pattern Example p98 of the SLUSCC7C datasheet).

    Asymmetric pad distribution — 12 / 8 / 12 / 8 (left/bottom/right/top) — so
    :func:`_qfn_pads` (equal sides) does not apply. Pin order matches the
    datasheet Pin Configuration (top view, p3):
    1-12 left (RT..SW), 13-20 bottom (PGND x8), 21-32 right (PVIN..VSHARE),
    33-40 top (RSP..CNTL). Pad 41 = thermal pad (PGND/DRGND).

    Every number below is MEASURED off the drawn vector art of p98's LAND
    PATTERN EXAMPLE, not read off its callouts — see
    ``kicad_mcp/scripts/extract_land_pattern.py``, which reconstructs each pad
    from the closed loop of 4 edges + 4 ``R0.05`` corner arcs the sheet draws
    and reports it in mm at the sheet's declared ``SCALE:12X``:

        perimeter pad   0.6000 x 0.2500     (callout ``40X (0.6)`` / ``(0.25)``)
        pitch           0.5000              (callout ``36X (0.5)``)
        L/R column centre  +-2.40           row centre  +-3.40
        thermal pad     3.2999 x 5.3000     (callout ``(3.3)`` x ``(5.3)``)

    ⚠ SR-1463/SR-1275 — ``(4.8)`` and ``(6.8)`` on p98 are the column/row
    CENTRE-TO-CENTRE spans (2 x 2.40 and 2 x 3.40), **not** the outer envelope
    of the land, which measures 6.0 x 7.4. Reading them as the envelope puts the
    columns at +-2.10 and the rows at +-3.10 — 0.30 mm too far in on every side
    — and then the corner pairs (1/40, 12/13, 20/21, 32/33) OVERLAP by
    0.075 x 0.075 mm, which is the short that SR-1275 declared unfixable and that
    SR-1463 measured as four pad-to-pad shorts on every tps546c23 board. The
    drawing admits no such overlap: at the measured centres the corner pairs
    clear by 0.225 mm on each axis.

    Two independent checks agree with the measurement, and both fail at +-2.10 /
    +-3.10. The Package Outline (p97) puts the terminals ``40X 0.5/0.3`` long
    inside a 5.0 x 7.0 body, so a terminal's inner edge sits at 2.5 - 0.4 = 2.10
    in x and 3.5 - 0.4 = 3.10 in y — exactly the land pad's INNER EDGE here
    (2.40 - 0.30, 3.40 - 0.30). That is what 2.10 and 3.10 really are, and
    mistaking an inner edge for a centre is the whole defect. The land then
    extends 0.20 mm past the body edge on all four sides, the usual toe fillet.
    The lead spans ``2X 3.5`` / ``2X 5.5`` (p97) match the drawn pad centres
    (+-1.75 across the 8-pad rows, +-2.75 down the 12-pad columns) either way.

    ``6X (1.4)`` / ``2X (1.12)`` / ``6X (1.28)`` are the thermal-pad via
    spacings (``(0.2) TYP VIA``), not pad geometry.
    """
    pitch = 0.50
    pad_len, pad_w = 0.60, 0.25
    half_x = 2.40                    # L/R column centre = (4.8)/2, measured
    half_y = 3.40                    # T/B row centre    = (6.8)/2, measured
    pads: list[tuple[str, tuple[float, float], tuple[float, float]]] = []

    def _col(count: int, x: float, start: int, top_to_bottom: bool):
        ext = (count - 1) * pitch / 2
        for i in range(count):
            y = -ext + i * pitch if top_to_bottom else ext - i * pitch
            pads.append((str(start + i), (x, y), (pad_len, pad_w)))

    def _row(count: int, y: float, start: int, left_to_right: bool):
        ext = (count - 1) * pitch / 2
        for i in range(count):
            x = -ext + i * pitch if left_to_right else ext - i * pitch
            pads.append((str(start + i), (x, y), (pad_w, pad_len)))

    _col(12, -half_x, 1, top_to_bottom=True)     # left  1-12
    _row(8, half_y, 13, left_to_right=True)       # bottom 13-20
    _col(12, half_x, 21, top_to_bottom=False)     # right 21-32
    _row(8, -half_y, 33, left_to_right=False)     # top   33-40
    pads.append(("41", (0.0, 0.0), (3.3, 5.3)))   # exposed thermal pad
    return pads


def _build_small_package_catalog() -> dict[str, dict]:
    """SOT-23 / SOT-223 / TO-220 / SON / DFN(+EP) / SOIC-EP entries.

    Closes the Phase 11 footprint-coverage gap (power parts in SOT/TO/SON/
    VSON packages + thermal-pad SOIC). Geometries are simplified land
    patterns chosen to be DRC-clean (>= 0.2 mm pad-to-pad and EP-to-pad
    clearance) with correct pad counts; they are agent-draft templates, not
    fab-exact land patterns. SOT-223 and TO-220 are KiCad's stock lands
    (SR-2715); TO-220 is through-hole via ``pad_meta``.
    """
    out: dict[str, dict] = {}

    # SOT-23-5 / -6 — 0.95 mm pitch small-signal / power-control packages.
    for n in (5, 6):
        out[f"SOT-23-{n}"] = {
            "pads": _sot23_pads(n),
            "attr": "smd",
            "namespace": f"kicad_mcp:SOT-23-{n}",
        }

    # SC-70-5 / -6 (SOT-353 / SOT-363) — 0.65 mm pitch tiny-signal packages, the
    # same two-column pinout as SOT-23-5/-6 but a smaller body (TI DCK package =
    # the TLV700 in solar_charger). Real KiCad Package_TO_SOT_SMD geometry.
    for n, key in ((5, "SOT-353_SC-70-5"), (6, "SOT-363_SC-70-6")):
        out[key] = {
            "pads": _sot_dual_col_pads(n, pitch=0.65, col_dx=0.8375,
                                       pad_len=1.025, pad_w=0.35),
            "attr": "smd",
            # own namespace (not Package_TO_SOT_SMD): our simplified land pattern
            # won't byte-match the real KiCad footprint, and pointing at it trips
            # a lib_footprint_mismatch DRC — same convention as SOT-23-5/-6.
            "namespace": f"kicad_mcp:{key}",
        }

    # SOT-223 — KiCad 10's stock ``Package_TO_SOT_SMD:SOT-223-3_TabPin2``
    # land, pad for pad (SR-2715): leads 1-2-3 in a column at x = -3.15 on a
    # 2.3 mm pitch (2.0 x 1.5 pads), and the 2.0 x 3.8 tab on the opposite side
    # at x = +3.15, numbered "2" as KiCad numbers it (the tab is the centre
    # lead's metal — the AMS1117 / LM1117 output). Two pads share number "2":
    # one electrical pad, two apertures, so the 3-pin symbol and pin map are
    # unchanged. Before SR-2715 this was a centred 3-pad strip with the tab merged
    # into pad 2, too small a land and too small a courtyard for the package.
    #
    # The tab is listed FIRST on purpose. Every per-number pad lookup the placer
    # makes (``footprint_geom.pad_world_positions`` and friends) builds a dict, so
    # the LAST aperture of a number is "where pin 2 is". That must be the lead,
    # beside GND pin 1, so a VOUT decoupler bridges lead 2 to lead 1 (a ~5 mm
    # loop). With the tab last the placer seats C2 by the tab and returns GND
    # across the package (M7 11.5 mm on ams1117). Pad order means nothing to
    # KiCad.
    out["SOT-223"] = {
        "pads": [
            ("2", (3.15, 0.0), (2.0, 3.8)),   # tab = pin 2 (TabPin2)
            ("1", (-3.15, -2.3), (2.0, 1.5)),
            ("2", (-3.15, 0.0), (2.0, 1.5)),
            ("3", (-3.15, 2.3), (2.0, 1.5)),
        ],
        "attr": "smd",
        # Name kept from before SR-2715 on purpose: the schematic's Footprint
        # field carries it, so renaming would move every LDO schematic (and the
        # sch_gd emit goldens) for no electrical change.
        "namespace": "kicad_mcp:SOT-223-3",
    }

    # TO-220 — KiCad 10's stock ``Package_TO_SOT_THT:TO-220-3_Vertical`` land
    # (SR-2715): three plated through-holes on 2.54 mm, 1.905 x 2.0 pads with a
    # 1.1 mm drill, pad 1 rectangular and pads 2-3 oval. The origin sits on
    # pad 2 (KiCad's sits on pad 1), so the lead row stays centred as before;
    # ``FOOTPRINT_3D_OFFSET`` already shifts the pin-1-anchored model by one
    # pitch. The body is off-centre in y (the tab side), declared in
    # ``static_bodies.STATIC_BODY_BBOX_MM``. Before SR-2715 this was a 3-pad SMD
    # stand-in with a 7.08 x 2.90 mm courtyard on a 10 x 4.4 mm package.
    out["TO-220"] = {
        "pads": [
            ("1", (-2.54, 0.0), (1.905, 2.0)),
            ("2", (0.0, 0.0), (1.905, 2.0)),
            ("3", (2.54, 0.0), (1.905, 2.0)),
        ],
        "pad_meta": {
            "1": {"pad_type": "thru_hole", "shape": "rect", "drill_mm": 1.1},
            "2": {"pad_type": "thru_hole", "shape": "oval", "drill_mm": 1.1},
            "3": {"pad_type": "thru_hole", "shape": "oval", "drill_mm": 1.1},
        },
        "attr": "through_hole",
        "namespace": "kicad_mcp:TO-220-3_Vertical",
    }

    # SON-8 / DFN-8 — 0.5 mm pitch, no EP (matches TPS62840 DLC pinout).
    out["SON-8"] = {
        "pads": _soic_pads(8, pitch=0.5, pad_len=0.65, pad_w=0.30, pad_span=1.9),
        "attr": "smd",
        "namespace": "kicad_mcp:SON-8_2x2mm_P0.5mm",
    }

    # DFN-14 / VSON-14 — 0.5 mm pitch, 7 per row + EP pad 15. EP x-extent 1.4
    # vs pad inner edge at 2.7/2 - 0.65/2 = 1.025 -> 0.7 half-extent -> 0.32mm
    # gap. (TPS63020 PGND = the exposed pad.)
    out["DFN-14"] = {
        "pads": _dual_row_ep_pads(
            14, pitch=0.5, pad_len=0.65, pad_w=0.30, pad_span=2.7,
            ep_w=1.4, ep_h=3.0),
        "attr": "smd",
        "namespace": "kicad_mcp:DFN-14-1EP_3x4mm_P0.5mm",
    }

    # SOIC-8 with exposed pad (HSOIC-8 / SOIC-8-EP) — pad 9 = EP. EP x-extent
    # 3.0 vs pad inner edge at 5.4/2 - 1.55/2 = 1.925 -> 1.5 half -> 0.425mm
    # gap. (LMR33630 AGND = pin 9, the thermal pad.)
    out["SOIC-8-EP"] = {
        "pads": _dual_row_ep_pads(
            8, pitch=1.27, pad_len=1.55, pad_w=0.60, pad_span=5.4,
            ep_w=3.0, ep_h=3.0),
        "attr": "smd",
        "namespace": "kicad_mcp:SOIC-8-1EP_3.9x4.9mm_P1.27mm",
    }

    # HTSSOP-44 (PowerPAD TSSOP, TI DDW0044G) — 22/row at 0.635 mm, pad 45 =
    # exposed thermal pad. TI SNVSCU9B p54-55 (TPS7H4012, the part this family
    # serves): ``42X 0.635`` pitch, ``2X 13.335`` pin span, ``44X (1.45)`` x
    # ``44X (0.4)`` lands on a ``(7.5)`` row-to-row centre span, exposed thermal
    # pad ``(3.54)`` x ``(9.24)`` (the solder-mask opening of a 5.2 x 14 mask-
    # defined metal pad, which this SMD-only emitter cannot express). KiCad's
    # stock HTSSOP-44-1EP_6.1x14mm_P0.635mm (DDW0044B) has the same pitch and
    # span. SR-2657: this was laid out at 0.5 mm (a 10.5 mm pin span on a 14 mm
    # body), so no lead met its land. EP-to-pad: 3.75 - 0.725 - 1.77 = 1.255 mm;
    # pad-to-pad 0.635 - 0.4 = 0.235 mm.
    out["HTSSOP-44"] = {
        "pads": _dual_row_ep_pads(
            44, pitch=0.635, pad_len=1.45, pad_w=0.40, pad_span=7.5,
            ep_w=3.54, ep_h=9.24),
        "attr": "smd",
        "namespace": "kicad_mcp:HTSSOP-44-1EP_6.1x14mm_P0.635mm",
    }

    return out


def _build_multipin_catalog() -> dict[str, dict]:
    """IC package catalog — SOIC, TSSOP, QFN (with exposed pad).

    Dimensions are IPC-7351 density-B defaults for each family. Values
    match manufacturer standard recommended land patterns for the common
    pin counts (see KiCad's own ``Package_SO.pretty`` and
    ``Package_DFN_QFN.pretty`` for reference).
    """
    out: dict[str, dict] = {}

    # SOIC 1.27mm pitch — NB (narrow body 3.9mm) for SOIC-8/14/16.
    for n in (8, 14, 16):
        out[f"SOIC-{n}"] = {
            "pads": _soic_pads(n, pitch=1.27, pad_len=1.55, pad_w=0.60, pad_span=5.4),
            "attr": "smd",
            "namespace": f"kicad_mcp:SOIC-{n}_3.9x{1.27 * (n // 2):.2f}mm_P1.27mm",
        }

    # TSSOP 0.65mm pitch.
    for n in (20, 28):
        out[f"TSSOP-{n}"] = {
            "pads": _soic_pads(n, pitch=0.65, pad_len=1.50, pad_w=0.40, pad_span=6.4),
            "attr": "smd",
            "namespace": f"kicad_mcp:TSSOP-{n}_4.4x{0.65 * (n // 2):.2f}mm_P0.65mm",
        }

    # QFN with exposed pad. 0.5mm pitch, body sizes per JEDEC MO-220.
    qfn_specs = [
        # (pincount, body_mm, pad_span, pad_len, pad_w, ep_size)
        # EP must leave >= 0.2mm (DRC clearance) to the perimeter pads' inner
        # edge at (pad_span/2 - pad_len/2). For QFN-16 that inner edge is at
        # 1.00mm, so EP half-extent must be <= 0.80mm -> EP <= 1.60mm. The
        # JEDEC MO-220 EP for a 3x3 QFN-16 is ~1.45-1.7mm; 1.50 gives a clean
        # 0.25mm gap. (1.70 left only 0.15mm and tripped DRC clearance.)
        (16, 3.0, 2.70, 0.70, 0.25, 1.50),
        (20, 4.0, 3.70, 0.70, 0.25, 2.60),
        (24, 4.0, 3.70, 0.70, 0.25, 2.40),   # VQFN-24 (RGE) — 6/side, e.g. TPS59124
        (32, 5.0, 4.70, 0.70, 0.25, 3.10),
        (48, 7.0, 6.70, 0.70, 0.25, 5.15),
    ]
    for pincount, body, pad_span, pad_len, pad_w, ep in qfn_specs:
        out[f"QFN-{pincount}"] = {
            "pads": _qfn_pads(pincount, pitch=0.5, pad_len=pad_len, pad_w=pad_w,
                              pad_span=pad_span, ep_size=ep),
            "attr": "smd",
            "namespace": f"kicad_mcp:QFN-{pincount}-1EP_{body}x{body}mm_P0.5mm_EP{ep}x{ep}mm",
        }

    # ADI LT7826 — 19(16)-lead LFCSP (CP-19-1), 3x3 mm. 16 perimeter leads +
    # 3 stacked center exposed pads (17/18/19). Real device land pattern in
    # place of the generic QFN-16 placeholder.
    # ⚠ TEMPLATE / EXERCISE — VLM-derived from the datasheet drawing, NOT
    # DRC-verified against a real land pattern: pad pitch/size/positions are
    # approximate and the rendered package does not yet match the device exactly.
    # Treat as a starting point — refine pad geometry (or drop in the vendor/KiCad
    # library footprint) and pass DRC before fab. See design notes on VLM-footprint
    # provenance.
    out["LFCSP-19_LT7826"] = {
        "pads": _lfcsp19_lt7826_pads(),
        "attr": "smd",
        "namespace": "kicad_mcp:LFCSP-19-3EP_3x3mm_P0.5mm_LT7826",
    }

    # TI TPS546C23 — 40-pin LQFN-CLIP (RVF / RVF0040A), 5x7 mm, 0.5 mm pitch,
    # 12/8/12/8 pad sides + exposed thermal pad (41). Real device land pattern
    # in place of the generic QFN-48 placeholder.
    # Pad geometry is MEASURED off the drawn vector art of the datasheet's LAND
    # PATTERN EXAMPLE (SR-1463) — see `_lqfn40_rvf_pads` and
    # `scripts/extract_land_pattern.py`. It supersedes the VLM-derived reading
    # that put the columns/rows 0.30 mm too far in and shorted all four corners.
    out["LQFN-40_RVF"] = {
        "pads": _lqfn40_rvf_pads(),
        "attr": "smd",
        "namespace": "kicad_mcp:LQFN-40-1EP_5x7mm_P0.5mm_RVF",
    }

    return out


def _stamp_static_bodies(catalog: dict[str, dict]) -> dict[str, dict]:
    """SR-2657: give every static family with a declared package body that body
    as ``body_bbox`` — the key an ingested footprint's ``*.Fab`` outline fills
    (SR-2068) — so the courtyard the emitter writes and the placer's envelope are
    ``union(pads, body) + COURTYARD_CLEARANCE_MM`` instead of the pad union.
    A family in ``ESTIMATED_STATIC_FAMILIES`` (none since SR-2715) stays
    pad-only; see :mod:`.static_bodies`."""
    from silkrein.parts.authoring.pcb.static_bodies import static_body_bbox
    for key, entry in catalog.items():
        body = static_body_bbox(key)
        if body is not None:
            entry["body_bbox"] = body
    return catalog


FOOTPRINT_CATALOG: dict[str, dict] = _stamp_static_bodies({
    **_build_passive_catalog(),
    **_build_multipin_catalog(),
    **_build_small_package_catalog(),
})

# The families this module SHIPS, frozen before any runtime registration.
#
# ``FOOTPRINT_CATALOG`` is process-global and mutable: :func:`register_footprint`
# adds entries as they are resolved — Phase 11d content-keyed vendor footprints,
# and (since SR-320) KiCad library footprints pulled in by the pass-through path,
# e.g. ``Inductor_SMD:L_0603_1608Metric`` from a fixture spec. Those additions
# persist for the life of the interpreter, so under ``pytest -n 8
# --dist=loadfile`` the live catalog a given test observes depends on what ran
# before it in the same worker.
#
# A KiCad library footprint among them is a cache, not a caller's state (#621):
# its entry is a function of the ``.kicad_mod`` alone, and ``parse_spec`` reads a
# changed file again, so a parsed spec gets the same entry whoever cached it
# first. Only a reader handed a library id nobody has parsed can tell: it finds
# the footprint or does not (``placement_suite._courtyard_area_and_rect`` answers
# 0 without it). An entry a caller registers under its own key is state: a test
# restores it, and ``tests/conftest.py`` fails a module that does not.
#
# Any assertion about "every family we support" means THIS set, not whatever a
# neighbouring test happened to register. Iterate the live catalog only when you
# genuinely want runtime-registered entries too — they are resolved from an
# external library and carry their own symbol, so blanket invariants like
# "must have a default symbol" legitimately do not apply to them.
STATIC_FOOTPRINT_FAMILIES: frozenset[str] = frozenset(FOOTPRINT_CATALOG)

#: ``{emitted footprint name: key}`` of those families, frozen with them. A
#: reader that turns a drawn footprint name back into a key looks here, not in
#: the live catalog, so its answer cannot depend on what was registered since
#: (#668).
STATIC_KEY_FOR_NAMESPACE: dict[str, str] = {
    entry["namespace"]: key for key, entry in FOOTPRINT_CATALOG.items()}


