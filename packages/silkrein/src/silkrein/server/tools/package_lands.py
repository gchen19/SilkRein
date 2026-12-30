"""MCP tools: a land from a package drawing, any generator by package, a search of
KiCad's stock libraries, and the check of a footprint file (#712)."""
from __future__ import annotations

from dataclasses import asdict
from typing import Any, Literal

from silkrein.parts.footprints.checked_land import refused
from silkrein.parts.footprints.drawing_land import Drawing, land_from_drawing
from silkrein.parts.footprints.package_land import generate_package
from silkrein.parts.footprints.stock_search import search_library
from silkrein.parts.footprints.validate import validate_footprint as _validate_file
from silkrein.server.mcp_app import mcp

Toleranced = list[float] | float


@mcp.tool()
def calculate_land_pattern(
    package: str,
    lead_span_mm: Toleranced,
    terminal_width_mm: Toleranced,
    terminal_length_mm: Toleranced | None = None,
    inner_span_mm: Toleranced | None = None,
    pincount: int | None = None,
    pitch_mm: float | None = None,
    body_mm: list[float] | float | None = None,
    lead_span_y_mm: Toleranced | None = None,
    ep_mm: list[float] | float | None = None,
    pins_x: int | None = None,
    pull_back_mm: Toleranced | None = None,
    lead_form: Literal["gull_wing", "no_lead", "chip", "j_lead"] | None = None,
    density: Literal["A", "B", "C"] = "B",
) -> dict:
    """Calculate IPC-7351B pads from a package drawing's min / max figures. Writes nothing: pass the
    returned ``package`` and ``dimensions`` to ``generate_footprint``.

    Use it when the datasheet prints no recommended land pattern; prefer that
    pattern, or a stock footprint (``search_kicad_library``), when there is one.

    ``package``: chip, sod, sot23, soic (every dual gull-wing), dfn, qfn, lqfp.
    Refused, no fillet goals here: BGA, through-hole, SMA / SMB / SMC, TO-252.
    A figure is ``[min, max]`` in mm; one number means no tolerance.

      - ``lead_span_mm``: toe to toe across the rows (E, or HE); the body length
        of a chip, the body size of a QFN or DFN. ``lead_span_y_mm``: the other
        direction of a rectangular qfn / lqfp.
      - ``terminal_width_mm``: b; for a chip its width.
      - ``terminal_length_mm``: the foot, L. Or ``inner_span_mm``, heel to heel.
      - ``pitch_mm``: e. For a SOT-23 the 0.95 mm, not the 1.9 mm.
      - ``body_mm``: ``[x, y]``, x across the pad rows. ``ep_mm``: exposed pad.
      - ``pins_x``: pads on the top edge when the four sides differ.
      - ``pull_back_mm``: no-lead terminals set back from the body edge.
      - ``density``: A largest lands, B nominal, C smallest.

    Returns ``pads`` ([number, x, y, size x, size y], KiCad's frame) and
    ``fillets`` per axis: toe, heel and side as the goal, as achieved, and the
    range over the part's tolerance. ``ok: false`` with ``error`` when a figure is
    missing or the lands would touch.
    """
    try:
        return land_from_drawing(Drawing(
            package=package, lead_span_mm=lead_span_mm, terminal_width_mm=terminal_width_mm,
            terminal_length_mm=terminal_length_mm, inner_span_mm=inner_span_mm,
            pincount=pincount, pitch_mm=pitch_mm, body_mm=body_mm,
            lead_span_y_mm=lead_span_y_mm, pull_back_mm=pull_back_mm, ep_mm=ep_mm,
            pins_x=pins_x, lead_form=lead_form), density=density)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}


@mcp.tool()
def generate_footprint(
    package: str,
    name: str,
    dimensions: dict[str, Any],
    out_dir: str,
    description: str = "",
    tags: str = "",
) -> dict:
    """Generate a package's footprint from ``dimensions`` in mm, checked before it is written.

    For BGA and DIP use ``generate_footprint_bga`` / ``_dip``. X runs left to right,
    Y down; every package needs ``body_x_mm``, ``body_y_mm`` and:

      - chip, sod, do214 (SMA / SMB / SMC): PADS; diodes may have ``cathode_pin``
        ("1", on the left).
      - sot23: PADS, ``pin12_span_mm`` (1.9).
      - soic (SOP, TSSOP, HTSSOP), dfn, qfn, lqfp: ``pincount``, ``pitch_mm``, PADS;
        may have EP. qfn and lqfp may have ``pad_span_y_mm``, ``pad_length_y_mm``,
        and ``pins_x``, the pads on the top edge when the sides differ.
      - to92, to220: ``pitch_mm``, ``pad_diameter_mm``, ``drill_mm``; to220 may have
        ``pincount``, ``mounting_hole_drill_mm``, ``mounting_hole_offset_y_mm``.
      - to252 (DPAK, D2PAK; leads at the bottom): ``pincount`` lead positions,
        ``pitch_mm``, ``pad_length_mm``, ``pad_width_mm``, ``tab_x_mm``, ``tab_y_mm``,
        ``tab_to_lead_mm``; may have ``tab_number`` ("2"), ``lead_y_mm``,
        ``lead_numbers`` (["1", null, "3"]: middle lead cut).
      - land_pattern: ``pads``, a list of {number, x_mm, y_mm, size_x_mm, size_y_mm,
        shape}: any SMD package.

    PADS: ``pad_length_mm`` along the lead, ``pad_width_mm`` across it,
    ``pad_span_mm`` between row centres. EP: ``ep_x_mm``, ``ep_y_mm``, ``ep_number``
    (default pincount + 1), ``ep_offset_mm`` [x, y], ``thermal_vias`` (bool).

    ``ok: false`` with ``error`` and no file for a missing or unknown dimension, or
    pads that overlap or touch; else ``path``, ``pad_count`` and ``warnings``.
    """
    try:
        return generate_package(package, name, dimensions, out_dir,
                                description=description, tags=tags)
    except (ValueError, OSError) as exc:
        return refused(exc)


@mcp.tool()
def search_kicad_library(
    kind: Literal["footprint", "symbol"],
    query: str = "",
    pins: int | None = None,
    pitch: float | None = None,
    body: list[float] | float | None = None,
    ep: list[float] | float | None = None,
    limit: int = 8,
) -> dict:
    """Find a stock KiCad footprint or symbol by what it is; offline.

    ``kind="footprint"``: ``query`` is a package in words, "QFN-32 5x5 P0.5 EP3.45"
    or "JST PH vertical"; ``read_as`` shows how it was read. ``pins`` (an exposed
    pad not counted), ``pitch``, ``body`` ([x, y]) and ``ep`` (exposed pad, 0 for
    none), in mm, say the same and win over the text. Results are ranked nearest
    first; ``differs`` names what is not as asked.

    ``kind="symbol"``: ``query`` is a part number ("74HC595") or words from the
    description. Each result has ``footprints``: the stock ones its footprint
    filters allow that have a pad for every pin number, the symbol's own default
    first; ``pitch``, ``body`` and ``ep`` narrow them.

    Each result has the ``lib_id`` (``Lib:Name``) a spec takes as ``footprint`` or
    ``symbol``, and its pad or pin count; ``count`` is the total found.

    Does not check which signal is on which pad, or that the package is the one the
    order code means: compare with the datasheet. The first call reads the whole
    library, some seconds.
    """
    try:
        return search_library(kind, query, pins=pins, pitch=pitch, body=body, ep=ep, limit=limit)
    except ValueError as exc:
        return {"ok": False, "error": str(exc), "count": 0, "results": []}


@mcp.tool()
def validate_footprint(
    kicad_mod_path: str,
    expected_pad_count: int | None = None,
    include_graphics_checks: bool = False,
    include_mask_paste_checks: bool = False,
) -> dict:
    """Check one existing ``.kicad_mod`` file for faults that make it unusable. Writes nothing.

    For a footprint from a vendor, a converter or a hand edit; ``generate_footprint``
    already checks what it writes.

    Errors (``ok: false``): no pads, pads of different numbers that touch, an SMD pad
    without copper, a land the solder mask covers. Warnings leave ``ok`` true: pads piled
    at the origin, pads without a number, and a count other than ``expected_pad_count``
    (the datasheet's; all pads, or distinct pad numbers, may match it).

      - ``include_graphics_checks``: also warns of a missing courtyard and of
        silkscreen over a pad or an unplated hole.
      - ``include_mask_paste_checks``: also checks the solder mask and paste margins
        the file sets; a mask margin that closes the opening is an error.

    Returns ``ok``, ``path``, ``pad_count``, ``issues`` ({severity, kind, description,
    pad_a, pad_b}) and ``parse_error``, set when the file could not be read.

    Does not compare the pads with a datasheet: sizes, positions and pin order can be
    wrong in a file that passes.
    """
    report = _validate_file(
        kicad_mod_path, expected_pad_count=expected_pad_count,
        include_graphics_checks=include_graphics_checks,
        include_mask_paste_checks=include_mask_paste_checks)
    return {**asdict(report), "issues": [asdict(i) for i in report.issues]}
