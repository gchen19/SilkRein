"""MCP tools — authoring.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.core.board_load_check import with_board_load
from silkrein.schematic import schematic_edit
from silkrein.server import design_record_writers as records
from silkrein.server.build_recording import recorded
from silkrein.server.build_recording import report as _status_report
from silkrein.server.design_record_hooks import indexes_build
from silkrein.server.mcp_app import (
    _build_pcb,
    _build_project,
    _cli,
    _placer_config,
    mcp,
    rendering,
    schematic_inspect,
    schematic_refine,
)
from silkrein.server.result_detail import finish_build, summarize_score
from silkrein.server.tool_descriptions import as_sent


# Decisions behind it: #244, #370
@mcp.tool()
@records.writes_rules("out_path")
def build_pcb(
    spec: dict,
    out_path: str,
    place_board: bool | None = None,
    placement: str = "auto",
    generate_pours: bool = False,
    pour_clearance_mm: float = 0.5,
    pour_copper_clearance_mm: float | None = None,
    pour_thermal: bool = True,
    pour_power_planes: bool = False,
    pour_thermal_gap_mm: float = 0.5,
    pour_thermal_bridge_mm: float = 0.5,
    pour_min_thickness_mm: float = 0.25,
    pour_fill: str = "solid",
    pour_hatch_thickness_mm: float = 1.0,
    pour_hatch_gap_mm: float = 1.5,
    pour_hatch_orientation_deg: float = 0.0,
    generate_stitching: bool = False,
    stitch_pitch_mm: float = 5.0,
    stitch_style: str = "grid",
    switcher_keepouts: bool = False,
    silk_label_pins: str = "",
    fiducials: bool = False,
    strict_footprints: bool = True,
    placement_plan: str = "",
) -> dict:
    """Emit a ``.kicad_pcb`` from a circuit spec: footprints with pad nets, no tracks.

    More: ``build_project``.

    **Where parts go.** ``at_mm`` / ``rotation_deg`` seed the place on a searched sheet; changing
    one can redraw the schematic, the slow part of a build. ``pcb_at_mm`` / ``pcb_rotation_deg``
    place the footprint and never change the schematic; where absent, the board uses ``at_mm`` /
    ``rotation_deg``. ``sch_at_mm`` / ``sch_rotation_deg`` pose only the symbol: pins the sheet
    holds exactly (``schematic_pins``), or the build refuses. ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint and leaves the sheet as it was.
    ``place_board=True`` holds a part at its ``pcb_at_mm`` / ``pcb_rotation_deg`` and places the
    others round it; a layout recipe or ``<name>.constraints.json`` entry wins, and a pose not kept
    is in the warnings. ``place_board=False`` emits the positions as given. Unset, a part with its
    own position stays there. Parts stacked on one point go to the placer.

    ``placement``: ``"auto"``, ``"cascade"`` or ``"global"``, as in ``build_project``.
    ``placement_plan``: a ``plan_placement`` file, placer off; judged unless ``place_board=False``.
    See ``placement["auto_placed"]``, ``["decouplers_far"]`` (caps > 3 mm off).

    With ``board.size_mm`` / ``outline_polygon`` a pad off the board, or placed parts that overlap
    because they do not fit, make ``ok`` False though the file is written: read ``outline_fit``;
    KiCad DRC does NOT flag it.

    ``strict_footprints=False`` leaves parts whose footprint is not in the catalog OFF the board
    (``skipped_parts``); ``True`` refuses them.

    Off by default: ``generate_pours`` (zone outlines until refilled; ``pour_clearance_mm`` is to
    the board EDGE, ``pour_copper_clearance_mm`` to copper; ``pour_power_planes`` from 4 layers),
    ``generate_stitching`` (``stitch_style="targeted"``: by ground pads), ``switcher_keepouts``
    (areas only), ``fiducials``, ``silk_label_pins`` (``"connectors"`` | ``"all"``; per part
    ``"label_pins": true``).
    """
    placer = _placer_config(placement)
    if placement_plan:      # #370: emit the planned poses, placer off
        from silkrein.server.tools.placement_plan import planned_spec
        spec, place_board = planned_spec(spec, placement_plan, place_board)
    from silkrein.layout.authoring.pcb_writer import PourStyle
    style = PourStyle(
        thermal_gap_mm=pour_thermal_gap_mm,
        thermal_bridge_mm=pour_thermal_bridge_mm,
        min_thickness_mm=pour_min_thickness_mm,
        fill_mode=pour_fill,
        hatch_thickness_mm=pour_hatch_thickness_mm,
        hatch_gap_mm=pour_hatch_gap_mm,
        hatch_orientation_deg=pour_hatch_orientation_deg,
    )
    from silkrein.authoring.authoring.decoupling import paired
    spec, unread = paired(spec) if place_board is not False else (spec, [])     # #1305
    result = _build_pcb(
        spec, out_path, place_board=place_board, placer=placer,
        generate_pours=generate_pours,
        pour_clearance_mm=pour_clearance_mm,
        pour_copper_clearance_mm=pour_copper_clearance_mm,
        pour_thermal=pour_thermal,
        pour_power_planes=pour_power_planes,
        pour_style=style,
        generate_stitching=generate_stitching,
        stitch_pitch_mm=stitch_pitch_mm,
        stitch_style=stitch_style,
        switcher_keepouts=switcher_keepouts,
        silk_label_pins=silk_label_pins or None,
        fiducials=fiducials,
        strict_footprints=strict_footprints,
    )
    if unread:
        result["warnings"] = [*(result.get("warnings") or ()), *unread]
    # SR-3518: as ``build_project`` does, ask KiCad to load the board that was written.
    return with_board_load(result, result.get("path"))


# Decisions behind it: SR-972
@mcp.tool()
def render_schematic(
    sch_path: str, out_png: Optional[str] = None, dpi: int = 150, crop: bool = False,
) -> dict:
    """Render a ``.kicad_sch`` to PNG via ``kicad-cli sch export pdf`` + pdftoppm.

    **Call this after every ``build_project`` and visually inspect the output.**
    ERC passing is necessary but not sufficient — only a rendered image catches
    upside-down placements, crossed wires, overlapping labels, or a GND symbol
    stuck on the wrong side of a resistor. If the render looks wrong, fix the
    spec/placer and rebuild.

    If ``out_png`` is omitted, writes ``<sch_stem>.sch.png`` next to the sch file.
    Higher ``dpi`` produces larger/cleaner images (useful for zooming in on
    dense circuits).

    ``crop=True`` renders without the drawing sheet and auto-trims to the
    circuit, so a small circuit is centered and fills the frame instead of
    occupying a corner of an empty A4 page — use it when the image itself is
    the deliverable. The title block is part of the drawing sheet and is
    excluded by construction; on-sheet annotations survive.

    A hierarchical design renders as MULTIPLE pages: the root page is only sheet boxes; the
    circuitry is on the sub-sheet pages. ``png_path`` is page 1 and ``pages`` lists every page
    (``<stem>_p<N>.png`` siblings for N≥2) — **inspect every entry in ``pages``, not just
    ``png_path``**. Returns ``{ok, png_path, pages, page_count, width_px, height_px, dpi}``.
    """
    return rendering.render_schematic(sch_path, out_png, dpi=dpi, crop=crop)


# Decisions behind it: SR-2146
@mcp.tool()
def render_pcb(
    pcb_path: str,
    out_png: Optional[str] = None,
    dpi: int = 150,
    crop: bool = False,
    per_layer: bool = False,
    pour_alpha: float | None = None,
    track_check: bool = False,
    layers: str | None = None,
) -> dict:
    """Render a ``.kicad_pcb`` to PNG for visual inspection.

    If ``out_png`` is omitted, writes ``<pcb_stem>.pcb.png`` next to the pcb file.

    ``crop=True`` trims to the board outline so the board is **centered and
    fills the frame** (no A4 sheet whitespace / corner placement). For
    small boards raise ``dpi`` for detail. ``per_layer=True`` additionally writes
    **one PNG per copper layer** (``F.Cu`` / ``In*.Cu`` / ``B.Cu``) next to
    ``out_png`` as ``<stem>_<Layer>.png`` — a net routed entirely on the top
    layer leaves the ``B.Cu`` image empty, which makes the via story obvious.
    Returns ``{ok, png_path, dpi}`` plus ``layers: {layer: path}`` with
    ``per_layer``. Both off ⇒ the historical composite render.

    ``pour_alpha`` (e.g. ``0.35``) draws filled zones translucent so tracks under a pour stay
    visible on every copper layer — a solid B.Cu ground pour otherwise paints over every F.Cu track
    and a routed board looks unrouted. ``track_check=True`` adds ``track_visibility: {visible_px,
    reference_px, fraction}`` — how much of the routing the composite shows relative to a plot with
    no pours (``fraction`` near 1 ⇒ nothing hidden).

    ``layers`` (comma-separated, a later one on top) picks the composite's layers. By default the
    ``F.Fab`` part values are drawn over the silkscreen references:
    ``"F.Cu,F.Mask,F.SilkS,Edge.Cuts"`` leaves them out.
    """
    return rendering.render_pcb(pcb_path, out_png, dpi=dpi, crop=crop,
                                per_layer=per_layer, pour_alpha=pour_alpha,
                                track_check=track_check, layers=layers)


@mcp.tool()
def export_board_layers_pdf(
    pcb_path: str,
    out_file: Optional[str] = None,
    layers: Optional[str] = None,
    mode: str = "multipage",
) -> dict:
    """Export a PDF of the board's layers for viewing — one page per copper layer.

    The default (``mode="multipage"``, ``layers=None``) emits a single PDF with
    **one page per copper layer** the board actually has — so a 4-/6-layer board
    shows its ``In*.Cu`` inner layers, each on its own page — with ``Edge.Cuts``
    repeated on every page for orientation. Modes:

    * ``"multipage"`` — one page per layer in one PDF (best for inspection).
    * ``"single"`` — all layers composited on one page (the board as built).
    * ``"separate"`` — one PDF file per layer.

    Pass ``layers`` (comma-separated KiCad layer names, e.g.
    ``"F.Cu,In1.Cu,In2.Cu,B.Cu"`` or ``"F.Cu,F.SilkS"``) for a custom set —
    including silk/mask/fab when you want a full fab drawing. ``out_file``
    defaults to ``<pcb_stem>-layers.pdf`` next to the board.
    """
    pcb = Path(pcb_path)
    out = Path(out_file) if out_file else pcb.with_name(f"{pcb.stem}-layers.pdf")
    copper = _cli.pcb_copper_layers(pcb)
    # "The board's layers" = the copper stack by default; the full fab stack is
    # available via the generic `export` tool's pcb_pdf kind.
    layer_list = layers or ",".join(copper)
    res = _cli.export_pcb_pdf(pcb, out, layers=layer_list, mode=mode)
    return {
        "ok": res.ok,
        "path": str(out) if res.ok else None,
        "mode": mode,
        "copper_layers": copper,
        "layers": layer_list,
        "stderr": res.stderr if not res.ok else "",
    }


@mcp.tool()
def score_schematic(
    sch_path: str, spec: Optional[dict] = None, lens: str = "production", max_rows: int = 0,
) -> dict:
    """Score an emitted ``.kicad_sch`` for legibility: what is hard to read, where, and how bad.

    ERC says the circuit is connected; this says whether it is *readable*. ``render_schematic``
    confirms it.

    **Two ``lens`` values, NOT comparable.** ``"eyeball"`` is what a person sees in the render: use
    it for "does this look right". ``"production"`` (default) is the frame the build's search and
    ``refine_region`` work in: use it with those.

    Returns ``summary`` / ``lex``, the counts ``(lethal, hard, soft, cosmetic)``, and ``violations``
    per tier: ``kind`` (``wire_over_pin_text``, ``label_inside_body`` …), ``location`` ``(x, y)``
    mm, ``overlap_area_mm2``, ``description``, ``items_named`` (refs). LETHAL = electrically wrong,
    HARD = visually catastrophic though ERC-clean, SOFT = harder to read, COSMETIC = below the
    threshold. On a sheet drawn by the drafting rules a plain crossing of two wires is SOFT
    (``refine_region`` still counts it LETHAL).

    A change is better only if its ``lex`` is lexicographically smaller **within one lens**.
    ``spec`` (the circuit) also scores how close decouplers and oscillators sit. An unknown ``lens``
    returns ``{ok: False, error}``.

    ``max_rows > 0`` keeps that many violations per tier: ``truncated`` gives
    each cut list's full count, ``rows_left_out`` what is missing (0, the default: everything).
    ``summary`` and ``lex`` count them all."""
    return summarize_score(
        schematic_inspect.score_schematic_report(sch_path, spec=spec, lens=lens), max_rows)


# Decisions behind it: SR-1439
@mcp.tool()
def describe_schematic_region(
    sch_path: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    spec: Optional[dict] = None,
    lens: str = "production",
) -> dict:
    """Describe one rectangle of an emitted ``.kicad_sch``: the elements in it and their defects.

    ``lens``: ``"production"`` (default) or ``"eyeball"`` — the same two frames as
    ``score_schematic``; the ``violations`` listed are scored in that frame and the result carries
    ``lens``. Use ``"eyeball"`` to see what the render shows in this region.

    Given a rect ``(x0, y0)``–``(x1, y1)`` in schematic mm (order-insensitive),
    returns the ``obstacles`` whose footprint intersects it (bodies, pin-text,
    labels, power symbols, wire segments — each with ``name``/ref, ``bbox``,
    ``anchor``, ``mutability``) and the ``violations`` located in it. Lets an
    operator (or an agent acting for them) name a region — "the charger block",
    "around U1's left pins" — and get exactly the elements and defects there, in
    the same boundary-box + score language the placer uses. Get a region's bounds
    from a part's ``bbox`` via ``score_schematic`` first, or from the render."""
    return schematic_inspect.describe_schematic_region(
        sch_path, x0, y0, x1, y1, spec=spec, lens=lens)


@mcp.tool()
@records.keeps_schematic
def refine_region(
    sch_path: str,
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    apply: bool = True,
    out_path: Optional[str] = None,
) -> dict:
    """Refine the legibility of one rectangle of an emitted ``.kicad_sch`` by turning labels and
    glyphs.

    Given a rect ``(x0, y0)``–``(x1, y1)`` in schematic mm (order-insensitive),
    re-orients the net labels and power glyphs whose anchors fall inside it to lower
    the honest legibility cost, holding the rest of the sheet fixed. Each rotation is
    gated on a real re-score: LETHAL / HARD never rise, in the production lens nor in the
    eyeball lens; in the production lens the SOFT count never rises and the area-weighted
    legibility cost strictly drops. A supply or ground symbol is turned only when a finding
    goes away with it, and its name goes along, level. Rotation keeps every anchor on
    its wire/pin, so connectivity is preserved on any sheet (including hand-edited
    ones); glyph *position* moves are a future extension.

    With ``apply`` (default) the refined sheet is written to ``out_path`` (or back to
    ``sch_path``) only if at least one move was accepted; ``apply=False`` previews the
    delta without writing. Returns ``{before, after, delta_cost, n_moves, moves,
    targets_in_region, written}`` (``before`` / ``after``: ``lex``, ``cost``,
    ``eyeball_lex``) — pair with ``score_schematic`` /
    ``render_schematic`` to confirm. Typical loop: ``score_schematic`` to find a
    crowded region → ``refine_region`` to clean it → ``render_schematic`` to eyeball.

    **A rebuild does not keep it.** ``build_project``'s lock keeps part positions
    only; a rebuild that emits the sheet draws its labels and power glyphs again, so
    the rotations made here are undone. That build names each one in its
    ``drawn_edits`` (and warns): re-run ``refine_region`` after every rebuild."""
    return schematic_refine.refine_region(
        sch_path, x0, y0, x1, y1, apply=apply, out_path=out_path)


_SYMBOL_EDIT_CONTRACT = """
**The delta**, ERC being the signal:
* ``before`` / ``after``: ``at``, ``rotation``, ``mirror`` and pin positions; ``power_symbol``:
  the glyph edited, or ``None``.
* ``erc_delta``: ``errors_before`` / ``errors_after``, ``by_type``, ``added`` / ``removed``.
* ``lex_delta``: ``score_schematic`` in ``lens`` (``"production"`` or ``"eyeball"``):
  ``improved`` / ``regressed``, ``added`` / ``removed``.
* ``netlist``: **the gate.** If any pin's partners or a declared net's name would change,
  nothing is written and ``ok`` is False.
* ``carried`` (labels and stubs that moved along; ``placed_anew``: a supply symbol that collided),
  ``rerouted`` (wires redrawn),
  ``label_fallbacks`` (no clean route: the pin got a label instead of a wire; read it).
* ``warnings``: LETHAL / HARD findings the edit adds (always the eyeball lens), and whether the
  part's Reference / Value were placed anew because one landed on something.

Also refused, nothing written: an unknown or ambiguous ref; a pin landing on another net.
``apply=False`` previews; ``out_path`` writes elsewhere. ``build_project`` keeps a PART's new
pose on a rebuild, but not its wires, nor a power glyph's edit. Then ``render_schematic`` and
look.
"""


def _with_symbol_edit_contract(fn):
    """Append the shared delta contract to a symbol-edit tool's docstring BEFORE
    ``mcp.tool()`` reads it as the tool description."""
    # Both halves dedented: Python 3.13 strips the body's indentation at compile
    # time and not the appended constant's, so a raw join is uneven there.
    fn.__doc__ = as_sent(fn.__doc__) + "\n\n" + as_sent(_SYMBOL_EDIT_CONTRACT)
    return fn


@mcp.tool()
@_with_symbol_edit_contract
@records.keeps_schematic
def move_symbol(
    sch_path: str,
    ref: str,
    dx_mm: float | None = None,
    dy_mm: float | None = None,
    x_mm: float | None = None,
    y_mm: float | None = None,
    unit: int | None = None,
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Move one placed symbol in an emitted ``.kicad_sch`` and reconnect its wires.

    Give ``(dx_mm, dy_mm)`` OR an absolute origin ``(x_mm, y_mm)``, schematic mm, Y down, snapped to
    the 1.27 mm grid. ``unit``: one unit of a multi-unit part; omitted, all move.

    **Power symbols**: ``ref`` is the stored Reference (``#PWR_0_GND``), ``#PWR_<net>``
    (``#PWR_VBUS``), or ``<ref>@<x>,<y>``, the glyph whose pin is there: the only way when several
    share a Reference. An ambiguous ref is refused with the candidates in that form. Its origin is
    its pin. To flip a glyph drawn into its pin use ``rotate_symbol`` 180.
    """
    return schematic_edit.move_symbol(
        sch_path, ref, dx_mm, dy_mm, x_mm=x_mm, y_mm=y_mm, unit=unit, apply=apply,
        out_path=out_path, lens=lens)


@mcp.tool()
@_with_symbol_edit_contract
@records.keeps_schematic
def rotate_symbol(
    sch_path: str,
    ref: str,
    degrees: int,
    unit: int | None = None,
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Rotate one placed symbol about its origin by 90, 180 or 270 degrees and reconnect its wires.

    Counter-clockwise on screen, as in KiCad. Reference / Value stay horizontal if they were.
    ``ref`` / ``unit``: as ``move_symbol``; a power glyph turns about its pin, so 180 flips one
    drawn into its pin.
    """
    return schematic_edit.rotate_symbol(
        sch_path, ref, degrees, unit=unit, apply=apply, out_path=out_path, lens=lens)


@mcp.tool()
@_with_symbol_edit_contract
@records.keeps_schematic
def mirror_symbol(
    sch_path: str,
    ref: str,
    axis: str,
    unit: int | None = None,
    apply: bool = True,
    out_path: str | None = None,
    lens: str = "production",
) -> dict:
    """Mirror one placed symbol about its origin and reconnect its wires.

    ``axis="y"`` flips it left↔right, ``axis="x"`` top↔bottom; mirroring twice on one axis restores
    it. ``ref`` / ``unit``: as ``move_symbol`` (power symbols accepted).
    """
    return schematic_edit.mirror_symbol(
        sch_path, ref, axis, unit=unit, apply=apply, out_path=out_path, lens=lens)


# Decisions behind it: #165, #370, #163, SR-1728, SR-1969, SR-968, SR-1889, SR-1203,
# SR-1237, SR-1556, SR-1565, SR-1854, SR-1637, SR-1638, SR-1797, #159, SR-545, SR-708,
# SR-3277, SR-2264, SR-1155, SR-1438, SR-1001, SR-791, SR-1440, SR-338, SR-2460, SR-1439,
# SR-2151, SR-707, SR-1732, SR-1868, SR-1974, SR-1865, SR-3114, SR-2570, SR-2054, SR-1995,
# SR-1968, SR-1994, SR-2009, SR-2031, SR-495, SR-1902, #244, SR-1010, SR-1224, SR-1228,
# SR-3608, SR-1231, SR-3275, SR-1796
@mcp.tool()
@indexes_build      # #471: the records this build wrote, in the project's index
@recorded                 # #498: what it is doing, for ``build_status``
def build_project(
    spec: dict,
    out_dir: str,
    project_name: str = "project",
    preserve_edits: bool = True,
    # SR-707: None = "not chosen at this seam" — build_project resolves the
    # default from the RESOLVED engine. Must NOT default to False here, or the
    # MCP surface would forward an explicit False and defeat the per-engine
    # table for every agent caller.
    strict_wire_on_pin: bool | None = None,
    strict_visual_short: bool | None = None,
    strict_wire_on_body: bool | None = None,
    strict_net_merge: bool | None = None, strict_supply_pins: bool = True,
    place_board: bool | None = None,
    placement: str = "auto",
    generate_pours: bool | None = None,
    pour_clearance_mm: float = 0.5,
    pour_copper_clearance_mm: float | None = None,
    pour_thermal: bool | None = None,
    pour_power_planes: bool = False,
    pour_thermal_gap_mm: float = 0.5,
    pour_thermal_bridge_mm: float = 0.5,
    pour_min_thickness_mm: float = 0.25,
    pour_fill: str = "solid",
    pour_hatch_thickness_mm: float = 1.0,
    pour_hatch_gap_mm: float = 1.5,
    pour_hatch_orientation_deg: float = 0.0,
    generate_stitching: bool = False,
    stitch_pitch_mm: float = 5.0, stitch_style: str = "grid",
    crosstalk_rules: bool = False,
    crosstalk_k_target: float = 0.1,
    switcher_keepouts: bool = False,
    length_match: bool = False,
    bus_groups: Optional[dict] = None,
    layout_recipes: Optional[list] = None,
    layout_recipes_hard: bool = False,
    use_library_recipes: bool = False,
    # SR-1010 (same defect class as the SR-707 block above): the library defaults
    # ``place_intent=True`` / ``place_considerations=False`` for recipe builds.
    # A ``bool`` default here would forward an explicit value on EVERY agent
    # call and override the library — which is exactly what happened: an MCP
    # ``place_intent: bool = False`` silently dropped the datasheet placement
    # objective for every agent caller, leaving the plain HPWL cascade.
    # ``None`` = "not chosen at this seam" ⇒ the library default stands.
    place_intent: bool | None = None,
    place_considerations: bool | None = None,
    thermal_via_field: bool | None = None,
    wide_net_vias: bool = False,
    return_vias: bool | None = None,
    hdi_via_escape: bool = False,
    engine: str = "auto",
    silk_label_pins: str = "",
    fiducials: bool = False,
    auto_split: bool | str = True,
    bare_sheet_local_net_names: bool = True,
    single_sheet_global_labels: bool | str = "one",
    # SR-708 (same "built but unreachable" shape as the SR-1010 block above): the
    # sch_gd lever auto-selector is size-gated at 30 parts, and its budget
    # override — the documented way to open that gate — had NO production
    # caller. ``None`` = no budget = today's behaviour, byte-identical; a
    # positive value buys a candidate allowance from the static cost model.
    # Either way the result reports ``lever_selection``.
    lever_budget_seconds: float | None = None,
    # SR-1438 (same "built but unreachable" shape as SR-708 / SR-1010 above): SR-1155
    # added ``sch_gd_levers`` to build_project / build_sch /
    # build_multi_sheet_project / _build_sch_via_sch_gd and stopped one seam
    # short of this tool, so no agent could pin a lever the selector does not
    # sweep. ``None`` = the call shape is unchanged, byte-identical.
    sch_gd_levers: dict | None = None,
    reuse_schematic: bool | str = False,
    # SR-1440: the library has taken this since SR-791 and the ``build_pcb`` tool
    # exposes it; this tool did not, so ONE uncatalogued footprint refused the
    # whole build, schematic included. Default unchanged (byte-identical).
    strict_footprints: bool = True,
    schematic: bool = True,
    # SR-1637: four-side IC symbols for strip-placeholder ICs. OPT-IN (None = spec key, else off).
    synth_ic_symbols: bool | None = None, max_rows: int = 0, placement_plan: str = "",
    on_board_edited: str = "backup",
    # #498: no default limit; ``build_status`` says what a running build is doing.
    build_budget_seconds: float | None = None,
    place_captions: bool = True,
    sheet_layout: str = "auto",
) -> dict:
    """Build a KiCad project (.kicad_pro + .kicad_sch + .kicad_pcb) from a circuit spec.

    ⚠ Afterwards run ``render_schematic`` and look: ERC-clean is not legible. Score with
    ``score_schematic(sch, spec, lens="eyeball")``. Typical call: ``build_project(spec, out_dir,
    place_board=True, use_library_recipes=True, place_considerations=True)``.
    ⚠ ``sch_gd_levers`` below the size gate BYPASSES the lever search: see there.

    A build can take minutes: ``build_status(out_dir)`` watches it, ``stop_build`` ends it with the
    best sheet so far. No time limit unless ``build_budget_seconds``;
    ``lever_selection.stopped_early`` names what was not tried. ``max_rows > 0``: summary result,
    all of it in ``full_report``. ``ok: False, refused: True`` is a refusal: the reasons, and
    ``files`` for what was left.

    **Where parts go.** ``at_mm`` / ``rotation_deg`` seed the place on a searched sheet; changing
    one can redraw the schematic, the slow part of a build. ``pcb_at_mm`` / ``pcb_rotation_deg``
    place the footprint and never change the schematic; where absent, the board uses ``at_mm`` /
    ``rotation_deg``. ``sch_at_mm`` / ``sch_rotation_deg`` pose only the symbol: pins the sheet
    holds exactly (``schematic_pins``), or the build refuses. ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint and leaves the sheet as it was.
    ``place_board=True`` holds a part at its ``pcb_at_mm`` / ``pcb_rotation_deg`` and places the
    others round it; a layout recipe or ``<name>.constraints.json`` entry wins, and a pose not kept
    is in the warnings. ``place_board=False`` emits the positions as given. Unset, a part with its
    own position stays there. Parts stacked on one point go to the placer.

    **Board placement.**
    * ``place_board``: as above; a part with only ``pcb_rotation_deg`` keeps that rotation where the
      placer puts it. Stacks: ``placement["auto_placed"]``.
    * ``placement``: ``"auto"``: floorplan (1-2 min) if the board has a size, else
      ``"cascade"``: ``placement.placer``. ``"global"`` may leave a net open.
    * ``placement_plan``: ``plan_placement`` file, placer off, judged unless ``place_board=False``.
    * ``placement.legal`` is the verdict. For parts the placer may move it is stricter than KiCad:
      any overlap of their spacing envelope (pads + courtyard, grown 0.25 mm a side);
      ``placement.movable_overlaps`` ``{total, collisions, spacing_only, unjudged}`` says how many
      KiCad DRC reports (``collisions``).
    * ``board.backside_decouplers: true`` puts a BGA's caps on B.Cu under it.
    * With an outline, ``outline_fit``: pads off it or placed parts colliding make ``ok`` False.

    **Schematic.**
    * ``sheet_layout``: ``"auto"`` draws up to 25 parts by drafting rules, else by search;
      ``"search"`` forces it, ``"rule"`` lifts the limit. A ``sch_`` pose, ``net_style``, ``draw``,
      ``clusters``, ``synth_ic_symbols`` or ``sch_gd_levers`` overrules ``"rule"``; it warns.
    * ``engine``: ``"auto"`` = ``"sch_gd"``; ``"legacy"`` raises.
    * ``schematic=False``: board only (.kicad_pro, .kicad_pcb, .kicad_dru), spec's net names; parts
      whose pad nets could not be predicted are in ``schematic_sync.not_derived`` + a warning.
    * ``place_captions``: Reference / Value texts move to free places.
    * ``auto_split``: ``True`` splits a crowded design into sheets, never one whose parts all name
      one ``"sheet"``; ``False`` keeps the spec's own; ``"force"`` splits a sheet of a spec with >=
      2 sheets without first drawing it whole. Notes in ``auto_split.warnings``.
    * ``synth_ic_symbols=True`` (or in the spec): an IC with no real symbol is drawn as a box.
    * ``single_sheet_global_labels``: how sheet and board net names agree. ``"one"`` (default) makes
      one label per net global; ``"all"`` / ``True`` every label; ``"follow"`` renames the BOARD's
      nets (``netlist_partition.auto_names_followed``; always so on a rule-drawn sheet); ``False``
      leaves them disagreeing. ``bare_sheet_local_net_names`` (default on): the same for nets that
      live on one sheet of several; off, ``--schematic-parity`` reports a ``net_conflict`` per pad.
    * ``lever_budget_seconds``: seconds to search placement-lever combos. Unset, a sheet over 30
      parts or 100 connected pins gets ONE unselected pass and a smaller one is searched in full.
      Budget for ~8 passes; under 2 no search runs (``stop_detail`` gives the cost of one).
    * ``sch_gd_levers``: pins placement levers, e.g. ``{"interior_pin_labels": True}``; an unknown
      key returns the valid set. Pass it after reading ``lever_selection`` from a bare build:
      ``"size_gate"`` ⇒ pin freely; ``"selected"`` ⇒ start from its ``combo`` and ADD, since any pin
      except ``wire_net_names`` replaces the search. Applies to every sub-sheet.
    * ``reuse_schematic``: a sheet with unchanged inputs is always kept or redrawn without a search
      (``schematic_reuse``: ``kept`` / ``pinned`` / ``searched``); ``"search"`` forces the search;
      ``True`` also keeps it when only parts + nets match.
    * ``preserve_edits`` (default on): symbols moved by hand, and unmoved ones, keep their place on
      a rebuild; ``False`` re-places all. A ``draw`` entry or a changed ``at_mm`` / ``rotation_deg``
      outranks it (``lock_yielded_to_draw`` / ``lock_yielded_to_spec``).
    * ``on_board_edited``: the board is re-emitted; one edited since the last build is kept as
      ``<file>.<stamp>.bak`` (``"backup"``), refused (``"refuse"``) or overwritten
      (``"overwrite"``).

    ``spec["draw"]`` says how a sub-circuit is drawn, relative to an anchor pin: ``{"anchor":
    "U1.6", "chain": [{"gap_mm": 7.62}, {"shunt_down": "C2"}, {"series": "R11"}]}``. Verbs:
    ``gap_mm`` ``series`` ``shunt_down`` ``shunt_up`` ``label`` ``branch`` ``to``; ``override``
    replaces a recognizer's pose, ``captions`` places Reference / Value. ``{"to": "REF.PIN",
    "corner": "hv"|"vh", "jog_mm": D}`` ends on a pin. ``"mirror": "x"|"y"`` / ``"face":
    "left"|"right"`` on the entry flips the anchor, ``"mirror"`` on a step that part. ``{"place":
    "U2", "relative_to": "U1"|"sheet", "side": "left"|"right"|"above"|"below", "gap_mm": G, "align":
    "pin:U1.3=U2.2", "rotation": 0|90|180|270, "mirror": "x"|"y", "carry": true}`` poses a part;
    ``carry`` takes its own 2-pin parts along, else they can be stranded. A pose never shorts or
    opens a net; one that cannot resolve is declined. Read ``result["draw"]``: ``decision``,
    ``rationale``, ``retracted``, ``drift``.

    **Board configuration** (the spec's ``"board"``; without it 2 layers fitted round the parts)::

        "board": {
            "layers": 4,                       # 2, 4 or 6
            "fab_profile": "jlcpcb_4layer",    # see list_fab_profiles
            "size_mm": [80, 60],               # omit to fit the parts
            "outline_polygon": [[0,0],[80,0],[80,40],[40,60],[0,40]],  # or a poly
            "origin_mm": [0, 0],
            "corner_radius_mm": 3,
            "cutouts": [{"rect_mm": [30, 20, 40, 30], "corner_radius_mm": 1}],
            "mounting_holes": [{"at_mm": [5, 5], "diameter_mm": 3.2,
                                "keepout_diameter_mm": 7}],
            "design_rules": {"default_track_width_mm": 0.25},  # else fab defaults
            "controlled_impedance": True,
            "impedance_targets": [{"net": "HS_CLK", "z0": 50}]
        }

    An ``outline_polygon`` item may be an arc ``{"mid": [x, y], "end": [x, y]}``; a cutout is a
    ``rect_mm``, a ``polygon`` or ``at_mm`` + ``diameter_mm``. ``"impedance_solve": "height"``
    solves heights, not widths. Geometry under the fab's minimum is refused
    (``validate_against_fab``).

    **Copper and rules.** Those marked † need a ``"board"``.
    * ``generate_pours=True`` †: GND zones (power too on >= 4 layers with ``pour_power_planes``), as
      outlines: refill to make copper. A 2-layer board gets GND on B.Cu, pads solid, unless
        ``generate_pours=False`` or ``board.ground_pour: false``. ``pour_clearance_mm`` is to the
        board edge, ``pour_copper_clearance_mm`` to other copper. ``pour_thermal`` (spokes; default
        above 2 layers) with ``pour_thermal_gap_mm`` / ``pour_thermal_bridge_mm``: set ``False``
        when ground lands on 0402 / 0603 parts, whose pads cannot fit 2 spokes
        (``starved_thermal``). ``pour_min_thickness_mm``; ``pour_fill`` ``"solid"`` | ``"hatched"``
        + ``pour_hatch_*``.
    * ``generate_stitching=True`` †: GND vias every ``stitch_pitch_mm``;
      ``stitch_style="targeted"``: by ground pads, the pour edge, then sparse. A VCC/GND pair gets
      none.
    * ``crosstalk_rules`` †: ``.kicad_dru`` spacing that holds coupling under
      ``crosstalk_k_target``.
    * ``switcher_keepouts`` †: keep-outs round switching regulators, with their rules.
    * ``length_match`` †: skew rules for diff pairs, and buses in ``bus_groups`` ``{name: [net,
      ...]}``.
    * ``fiducials``: three globals + one beside each fine-pitch part.
    * ``silk_label_pins``: net names at pads of ``"connectors"`` or ``"all"``; per part
      ``"label_pins": true`` and ``"pin_labels"`` (text per pad).

    **Datasheet layout recipes** (need ``place_board=True``).
    * ``layout_recipes``: names (``"bq25622"``), JSON paths or dicts; they anchor the companion
      parts and turn on the pours / keep-out / stitching they declare. ``layout_recipes_hard=True``:
      anchors exact. ``use_library_recipes=True``: the bundled recipe for every matching IC;
      explicit ones win.
    * ``place_considerations`` (default off, preferred): optimise for the datasheet's written rules,
      as ``grade_layout_considerations`` scores them. ``place_intent`` (default on for recipes):
      resemble its figure. ``layout_recipes.placement_mode``: which ran, or the placer.
      ``place_by_rules`` tries several floorplans.
    * ``wide_net_vias``: joins a recipe's inner-layer net with vias. ``return_vias``: a GND via at
      each ``gnd_stitch`` cap; ``None`` = only where GND is poured on one layer.
    * ``thermal_via_field=True``: stamps the recipe's via field under the exposed pad; off, a
      declared field is only reported (``thermal_via_field_declared``). Refused under a switch-node
      or unclassified pad (``thermal_via_field_refused``).
    * ``hdi_via_escape``: microvia-in-pad escapes; ``requires_hdi: true`` = the fab must offer HDI.

    **Gates.** ``strict_net_merge`` and ``strict_wire_on_pin`` refuse by default;
    ``strict_visual_short`` and ``strict_wire_on_body`` only if ``True``. ``False`` only reports.
    ``strict_defaults``: what applied; a refusing gate also refuses a sheet it could not read
    (``scans_unchecked``).
    Refused before anything is written: a supply pin in no net (meant so: the part's ``no_connect:
    {pin: reason}``; ``strict_supply_pins=False`` only warns); a footprint not in the catalog
    (``strict_footprints=False`` leaves the part OFF the board, ``skipped_parts``).

    **Read in the result.**
    * ``warnings`` (also names parts shipped without an MPN because no parts source is set up:
      ``list_footprint_backends``); ``spec_check`` (``check_spec``); ``schematic_erc`` (KiCad's ERC
      of the sheet; expect ``isolated_pin_label`` on external interface pins).
    * ``netlist_partition`` ``{checked, ok, merged, split, renamed}``: KiCad's netlist against the
      spec. ``merged`` = short, ``split`` = open, ``renamed`` = net name differs on the board (only
      warns).
    * ``lethal_wire_on_pin``, ``lethal_visual_short`` (``plain_crossings`` is no defect),
      ``lethal_wire_on_body``, ``lethal_other``: drawing defects.
    * ``lever_selection`` ``{ran, reason, parts, max_parts, combo}``, per sheet under
      ``sub_sheets[i]``: ``"selected"``, ``"size_gate"`` (not searched), ``"budget_exhausted"``
      (best so far), ``"budget_too_small"``, ``"explicit_levers"``, ``"malformed_spec"``.
    * ``work_bound.hits``: stages that stopped at their limit. ``layer2``: motifs recognised.
      ``schematic_overrides``: authored poses not kept.
    """
    # Validate the spec at the boundary so a malformed payload returns a
    # structured error (naming the offending field) instead of silently
    # emitting an empty project and reporting success. strict=False mirrors the
    # schematic emitter's tolerance; the stricter footprint-catalog check still
    # runs downstream during PCB emission.
    from silkrein.layout.authoring.pcb_writer import parse_spec as _parse_spec
    try:
        _parse_spec(spec, strict=False)
    except (ValueError, TypeError) as exc:
        return {"ok": False, "reason": f"invalid spec: {exc}"}
    # SR-1438: a lever typo would otherwise surface as a TypeError four frames
    # down (``_run_once() got an unexpected keyword argument``). Validate at
    # the boundary, against the ONE list the pipeline itself accepts.
    if sch_gd_levers:
        from silkrein.schematic.authoring.sch.gd_bridge import known_lever_names
        bad = sorted(set(sch_gd_levers) - known_lever_names())
        if bad:
            return {"ok": False,
                    "reason": (f"unknown sch_gd_levers {bad}; valid: "
                               f"{sorted(known_lever_names())}")}
    from silkrein.layout.authoring.pcb_writer import PourStyle
    pour_style = PourStyle(
        thermal_gap_mm=pour_thermal_gap_mm, thermal_bridge_mm=pour_thermal_bridge_mm,
        min_thickness_mm=pour_min_thickness_mm, fill_mode=pour_fill,
        hatch_thickness_mm=pour_hatch_thickness_mm, hatch_gap_mm=pour_hatch_gap_mm,
        hatch_orientation_deg=pour_hatch_orientation_deg)
    # Forward the objective flags ONLY when the caller chose one, so the
    # library keeps ownership of the defaults (SR-1010).
    _obj_kw = {k: v for k, v in
               (("place_intent", place_intent),
                ("place_considerations", place_considerations),
                ("thermal_via_field", thermal_via_field))
               if v is not None}
    # SR-1865: say what the build cost — wall seconds and the pipeline work behind
    # them — so a slow build is visibly slow, and why, instead of only taking long.
    import time as _time

    from silkrein.schematic.authoring.sch_gd import run_stats as _run_stats
    if placement_plan:      # #370: emit the planned poses, placer off
        from silkrein.server.tools.placement_plan import planned_spec
        spec, place_board = planned_spec(spec, placement_plan, place_board)
    _t0 = _time.perf_counter()
    from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
    from silkrein.authoring.authoring.sch_refusals import refusal_result
    from silkrein.core.sch_build_error import SchematicBuildError
    with _run_stats.collecting() as _stats:
        try:
            result = _build_project(
                spec, out_dir, project_name=project_name, preserve_edits=preserve_edits,
                strict_wire_on_pin=strict_wire_on_pin,
                strict_visual_short=strict_visual_short,
                strict_wire_on_body=strict_wire_on_body,
                strict_net_merge=strict_net_merge, strict_supply_pins=strict_supply_pins,
                place_board=place_board,
                placer=_placer_config(placement),
                generate_pours=generate_pours,
                pour_clearance_mm=pour_clearance_mm,
                pour_copper_clearance_mm=pour_copper_clearance_mm,
                pour_thermal=pour_thermal,
                pour_power_planes=pour_power_planes,
                pour_style=pour_style,
                generate_stitching=generate_stitching,
                stitch_pitch_mm=stitch_pitch_mm, stitch_style=stitch_style,
                crosstalk_rules=crosstalk_rules,
                crosstalk_k_target=crosstalk_k_target,
                switcher_keepouts=switcher_keepouts,
                length_match=length_match,
                bus_groups=bus_groups,
                layout_recipes=layout_recipes,
                layout_recipes_hard=layout_recipes_hard,
                use_library_recipes=use_library_recipes,
                wide_net_vias=wide_net_vias,
                return_vias=return_vias,
                hdi_via_escape=hdi_via_escape,
                engine=engine,
                silk_label_pins=silk_label_pins or None,
                fiducials=fiducials,
                auto_split=auto_split,
                bare_sheet_local_net_names=bare_sheet_local_net_names,
                # SR-1277: opt-in; see the docstring for the measured legibility cost.
                single_sheet_global_labels=single_sheet_global_labels,
                # SR-708: forwarded unconditionally — unlike the SR-1010 objective flags,
                # ``None`` IS the library default here, so passing it through cannot
                # override anything.
                lever_budget_seconds=lever_budget_seconds,
                # SR-1438: forwarded verbatim; ``None`` is the library default, so
                # passing it through cannot change the emit (see the SR-708 note above).
                sch_gd_levers=sch_gd_levers,
                reuse_schematic=reuse_schematic,
                # SR-1440 / SR-1728: forwarded verbatim; True IS the library default of both.
                strict_footprints=strict_footprints,
                schematic=schematic,
                synth_ic_symbols=synth_ic_symbols,   # SR-1637: None IS the library default
                on_board_edited=on_board_edited,     # #251: "backup" IS the library default
                build_budget_seconds=build_budget_seconds, board_first=True,   # #498
                place_captions=place_captions,       # True IS the library default
                sheet_layout=sheet_layout,           # #366: "auto" IS the library default
                **_obj_kw,
            )
        except (EmitBlockRefusal, SchematicBuildError) as exc:   # SR-2570, #403: data
            result = refusal_result(exc)
    return finish_build(result, _time.perf_counter() - _t0, _stats, _build_cost, max_rows)


@mcp.tool()
def build_status(out_dir: str = "", project_name: str = "") -> dict:
    """Report what a running ``build_project`` is doing. Read-only; call it while the build runs.

    Pass the build's ``out_dir`` (+ ``project_name`` for one project in it), or nothing for this
    server's builds. ``builds``, running first, then newest:

    * ``state``: running | finished | refused | failed | dead. ``dead``: its process is gone,
      nothing more will come. ``reason``: why it ended early.
    * ``stage``, ``doing``, ``seconds_in_stage``, ``seconds_total``. In order: reading_spec,
      board_first, schematic, schematic_search (nearly all of a long build), schematic_rescue,
      schematic_lanes, schematic_write, board, checks.
    * ``sheet``: ``number`` of ``of`` on a hierarchy; ``counts`` and ``best_so_far`` are that
      sheet's.
    * ``counts``: ``{count, limit}``; the limit is where the search gives up, most end far below it.
    * ``best_so_far``: the pick and its lethal / hard / soft / cosmetic defects. Trust it only once
      ``ship_checked`` is true: before that even 0 / 0 may be refused (``refused``; ``replaced`` =
      the one refused before).
    * ``files_on_disk``: each KiCad file and whether this build wrote it.
    * ``last_update_seconds_ago``: a gap of seconds to a few minutes on a large sheet is normal.
    * ``client_cancelled``: the call was cancelled, but the build runs on.
    * ``stop``: a requested stop and what it cut short.

    Rising counts or a new stage mean that it works. ``stop_build`` ends it with the best sheet.
    """
    return _status_report(out_dir, project_name)


def _build_cost(seconds: float, stats: dict) -> dict:
    """SR-1865: what ``build_project`` reports about its own cost.

    ``build_s`` is the wall time of the call. ``pipeline_runs`` is how many times
    the sch_gd pipeline ran — 1 for a clean build; a declined ``place`` re-run, a
    pin-tip declash re-entry and the refine guard each add one. ``build_work``
    splits out the two re-entries and says how often the cap-nudge descent
    (``legibility_refine``) ran, how many full scores it paid for, and how many
    times it stopped on its score budget — the work that made the SR-1810 outliers
    slow. Counts are 0 on a ``schematic=False`` build."""
    work = ("place_reruns", "declash_reruns", "legibility_refine_runs",
            "legibility_refine_scores", "legibility_refine_budget_hits")
    return {"build_s": round(seconds, 2),
            "pipeline_runs": int(stats.get("pipeline_runs", 0)),
            "build_work": {k: int(stats.get(k, 0)) for k in work}}
