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
from silkrein.server.result_detail import finish_build
from silkrein.server.tool_descriptions import as_sent


@mcp.tool()
@records.writes_rules("out_path")
def build_pcb(
    spec: dict,
    out_path: str,
    place_board: bool | None = None,
    placement: str = "cascade",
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
    """Emit a ``.kicad_pcb`` from ``spec``.

    No tracks or zones — footprints with pad nets; DRC on it reports the
    spec's unconnected nets, the signal for what to route next.

    **Where parts go.** ``at_mm`` and ``rotation_deg`` seed the place on a searched
    sheet. Changing either can redraw the schematic, which is the slow part of a build.
    ``pcb_at_mm`` and ``pcb_rotation_deg`` place the footprint on the board. They never
    change the schematic. Where a ``pcb_`` field is absent, the board uses ``at_mm`` /
    ``rotation_deg``. ``sch_at_mm`` / ``sch_rotation_deg`` pose only the symbol: pins
    the sheet holds exactly (``schematic_pins``), or the build refuses.
    To move or turn a footprint, set the ``pcb_`` fields. Example: ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint 90° on the board and leaves the sheet
    as it was.
    With ``place_board=True`` the board placer holds a part at its ``pcb_at_mm``, turned
    to ``pcb_rotation_deg``, and places the other parts around it; a part with only
    ``pcb_rotation_deg`` keeps that rotation at a point the placer picks. A layout recipe
    or ``<name>.constraints.json`` entry for the same part wins; a pose not kept is named
    in the warnings. ``place_board=False`` emits the spec's positions as given.
    With ``place_board`` unset, a part that has its own position is emitted where the spec
    put it, ``pcb_`` fields included. Parts stacked on one point go to the placer.

    **Floorplan.** Parts the placer placed because they were stacked are named in ``warnings`` /
    ``placement["auto_placed"]``; ``place_board=False`` leaves the stack and still warns. A
    ``decouples`` cap > 3 mm from its pin is in ``placement["decouplers_far"]`` +
    ``warnings``; ``board.backside_decouplers`` puts a BGA's caps on B.Cu under it.
    ``placement`` picks the strategy:

    * ``"cascade"`` — the deterministic constructive cascade (always clean;
      the conservative default).
    * ``"global"`` — force-directed global placement with adaptive clearance. On
      small boards (≤~13 parts) it routes clean and 30–69 % shorter than the
      cascade; on large boards ~39 % shorter but may leave one unrouted net.

    **Requested outline.** With ``board.size_mm`` / ``outline_polygon`` the result carries
    ``outline_fit`` and ``outline_ok``. A pad whose centre is off the board makes ``ok``
    False with a ``reason``
    — the file is still written, and KiCad DRC will NOT flag it. So do courtyard overlaps on
    a board this build PLACED (parts that do not fit are kept on the board, stacked — see
    ``outline_fit.placement_overlap_refs``). Read these before routing.

    **Copper pours + stitching + switcher keep-outs (all default off).**
    ``generate_pours`` emits zone outlines (a GND return plane always; a power plane
    too on ≥4-layer boards with ``pour_power_planes``) ``pour_clearance_mm`` from the
    board EDGE and ``pour_copper_clearance_mm`` from other copper, thermal
    spokes unless ``pour_thermal=False``. Zones ship as outlines; refill
    (``KiCadCli.refill_zones`` / ``export gerbers
    --check-zones``) to make copper. ``generate_stitching`` adds a grid of GND
    stitching vias at ``stitch_pitch_mm`` where a via joins two GND pours (a 2-layer
    VCC/GND pair gets none); ``result["stitching"]`` reports what was laid and why not.
    ``stitch_style="targeted"``: beside cap / IC ground pads, the pour perimeter, then a
    sparse fill. No style damps VCC/GND cavity modes (#244). ``switcher_keepouts`` emits keep-out rule areas
    around switching regulators (``build_project`` writes the companion ``.kicad_dru``
    rules).

    ``fiducials=True`` auto-places three asymmetric global fiducials plus a local one beside
    each fine-pitch part; the result carries the sites + pattern verdict.

    **Silkscreen pin labels (default off).** ``silk_label_pins="connectors"`` labels every
    connector-class part (``J``-prefix ref or ``role == "connector"``) with each netted
    pad's net name on ``F.SilkS``; ``"all"`` labels every part. A per-part ``"label_pins":
    true`` labels that part regardless, and its ``"pin_labels"`` (``{"1": "5V"}``)
    overrides the text per pad. The result carries
    ``silk_pin_labels`` (count).

    **Unregistered footprints.** ``strict_footprints=True`` (default) refuses a part whose
    footprint is not in the catalog, naming every offending part + footprint and how to
    register one (a ``Lib:Footprint`` id, ``fetch_footprint``, ``generate_footprint_qfn`` /
    ``_soic`` / ``_twopad``) — nothing is written. ``False`` drops those parts from the
    board and lists them in ``skipped_parts``; the board is then **missing those parts**, so
    read that key before shipping gerbers.

    **Pour fill style.** ``pour_thermal_gap_mm`` / ``pour_thermal_bridge_mm`` set the
    thermal-relief gap and spoke width; ``pour_min_thickness_mm`` the minimum fill web
    (0.25, the JLCPCB floor). ``pour_fill="hatched"`` emits ``pour_hatch_thickness_mm``
    lines at ``pour_hatch_gap_mm`` spacing, rotated ``pour_hatch_orientation_deg``;
    ``"solid"`` (default) is the standard plane.

    ``placement_plan`` (#370): a ``plan_placement`` file; its poses are emitted, placer off.
    """
    placer = _placer_config(placement)
    if placement_plan:      # #370: emit the planned poses, placer off
        from silkrein.server.tools.placement_plan import planned_spec
        spec, place_board = planned_spec(spec, placement_plan), False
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
    # SR-3518: as ``build_project`` does, ask KiCad to load the board that was written.
    return with_board_load(result, result.get("path"))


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

    If ``out_png`` is omitted, writes ``<sch_stem>.sch.png`` next to the sch file
    (``render_pcb`` defaults to ``<pcb_stem>.pcb.png`` so the two never collide).
    Higher ``dpi`` produces larger/cleaner images (useful for zooming in on
    dense circuits). Requires ``pdftoppm`` on PATH (``brew install poppler``).

    ``crop=True`` renders without the drawing sheet and auto-trims to the
    circuit, so a small circuit is centered and fills the frame instead of
    occupying a corner of an empty A4 page — use it when the image itself is
    the deliverable. The title block is part of the drawing sheet and is
    excluded by construction; on-sheet annotations survive.

    A hierarchical design renders as MULTIPLE pages: the root page is only
    sheet boxes; the circuitry is on the sub-sheet pages (SR-972). ``png_path``
    is page 1 and ``pages`` lists every page (``<stem>_p<N>.png`` siblings for
    N≥2) — **inspect every entry in ``pages``, not just ``png_path``**.
    Returns ``{ok, png_path, pages, page_count, width_px, height_px, dpi}``.
    """
    return rendering.render_schematic(sch_path, out_png, dpi=dpi, crop=crop)


@mcp.tool()
def render_pcb(
    pcb_path: str,
    out_png: Optional[str] = None,
    dpi: int = 150,
    crop: bool = False,
    per_layer: bool = False,
    pour_alpha: float | None = None,
    track_check: bool = False,
) -> dict:
    """Render a ``.kicad_pcb`` to PNG for visual inspection.

    If ``out_png`` is omitted, writes ``<pcb_stem>.pcb.png`` next to the PCB
    (``render_schematic`` defaults to ``<sch_stem>.sch.png``).

    ``crop=True`` trims to the board outline so the board is **centered and
    fills the frame** (no A4 sheet whitespace / corner placement). For small
    boards raise ``dpi`` for detail. ``per_layer=True`` additionally writes
    **one PNG per copper layer** (``F.Cu`` / ``In*.Cu`` / ``B.Cu``) next to
    ``out_png`` as ``<stem>_<Layer>.png`` — a net routed entirely on the top
    layer leaves the ``B.Cu`` image empty, which makes the via story obvious.
    Returns ``{ok, png_path, dpi}`` plus ``layers: {layer: path}`` with
    ``per_layer``. Both off ⇒ the historical composite render.

    ``pour_alpha`` (e.g. ``0.35``) draws filled zones translucent so tracks
    under a pour stay visible on every copper layer — a solid B.Cu ground pour
    otherwise paints over every F.Cu track and a routed board looks unrouted
    (SR-2146). ``track_check=True`` adds ``track_visibility: {visible_px,
    reference_px, fraction}`` — how much of the routing the composite shows
    relative to a plot with no pours (``fraction`` near 1 ⇒ nothing hidden).
    """
    return rendering.render_pcb(pcb_path, out_png, dpi=dpi, crop=crop,
                                per_layer=per_layer, pour_alpha=pour_alpha,
                                track_check=track_check)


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
    sch_path: str, spec: Optional[dict] = None, lens: str = "production",
) -> dict:
    """Score an emitted ``.kicad_sch`` for legibility — the reasoning surface for
    schematic refinement.

    **``lens`` picks which frame the numbers come from, and the two are
    NOT comparable.** ``"production"`` (default) is the SELECTION frame — the
    scorer's bare defaults, the frame the lever selector, ``refine_region``'s
    accept gate and the corpus floors measure on. ``"eyeball"`` is the
    ``corpus_render.diagnose`` frame — every opt-in detector ON plus the
    faithful pin-text model — the frame the demo-regen canary ratchets and the
    eval grader scores, i.e. what a human reviewer looking at the RENDER flags.
    Measured on pic_programmer for the SAME file: production (0, 1, 86, 28) vs
    eyeball (0, 9, 38, 42) — 77 of the 86 production SOFTs are pin-text
    keepouts with no glyph under them, and 8 of the 9 eyeball HARDs
    (``label_inside_body``, ``label_over_pin_text``, ``label_over_label``) are
    invisible to the production frame. **Use ``lens="eyeball"`` when the
    question is "does this look right"; use the default when driving
    ``refine_region`` or comparing against a recorded floor.** The report
    carries ``lens`` so a number can always be traced to its frame.

    ERC tells you the circuit is electrically connected; this tells you whether it
    is *readable*. Returns a tiered boundary report: a ``summary`` /\u200b ``lex`` count
    ``(lethal, hard, soft, cosmetic)`` plus per-tier ``violations``, each with a
    ``kind`` (e.g. ``wire_over_pin_text``, ``label_inside_body``,
    ``body_over_foreign_pin``), a ``location`` ``(x, y)`` in mm, ``overlap_area_mm2``,
    a human ``description``, and ``items_named`` resolving the colliding elements to
    their refs (``R1``, ``C2``, ``GND``). Tiers: LETHAL = electrically wrong,
    HARD = visually catastrophic but ERC-clean, SOFT = degraded readability,
    COSMETIC = sub-threshold.

    Use ``lex`` as a progress signal: a change improves legibility iff its ``lex``
    is lexicographically smaller **within one lens**. Pair with
    ``render_schematic`` — the score says *what* and *where*, the render confirms
    it. Pass ``spec`` (the circuit dict) to also score critical-net placement
    intent (decoupler / oscillator proximity). An unknown ``lens`` returns
    ``{ok: False, error}``."""
    return schematic_inspect.score_schematic_report(sch_path, spec=spec, lens=lens)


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
    """Inspect a rectangular region of an emitted ``.kicad_sch`` — the "zoom into
    this section" primitive for targeted refinement.

    ``lens`` (SR-1439): ``"production"`` (default) or ``"eyeball"`` — the same two
    frames as ``score_schematic``; the ``violations`` listed are scored in that
    frame and the result carries ``lens``. Use ``"eyeball"`` to see what the
    render shows in this region.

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
    """Steer the legibility of a named region of an emitted ``.kicad_sch`` — the
    write counterpart to ``describe_schematic_region``.

    Given a rect ``(x0, y0)``–``(x1, y1)`` in schematic mm (order-insensitive),
    re-orients the net labels and power glyphs whose anchors fall inside it to lower
    the honest legibility cost, holding the rest of the sheet fixed. Each rotation is
    gated on a real re-score: lethal/HARD never rise, the SOFT count never rises, and
    the area-weighted legibility cost strictly drops — so it strictly cleans the
    region or no-ops, and never regresses the floor. Rotation keeps every anchor on
    its wire/pin, so connectivity is preserved on any sheet (including hand-edited
    ones); glyph *position* moves are a future extension.

    With ``apply`` (default) the refined sheet is written to ``out_path`` (or back to
    ``sch_path``) only if at least one move was accepted; ``apply=False`` previews the
    delta without writing. Returns ``{before, after, delta_cost, n_moves, moves,
    targets_in_region, written}`` — pair with ``score_schematic`` /
    ``render_schematic`` to confirm. Typical loop: ``score_schematic`` to find a
    crowded region → ``refine_region`` to clean it → ``render_schematic`` to eyeball.

    **A rebuild does not keep it.** ``build_project``'s lock keeps part positions
    only; a rebuild that emits the sheet draws its labels and power glyphs again, so
    the rotations made here are undone. That build names each one in its
    ``drawn_edits`` (and warns): re-run ``refine_region`` after every rebuild."""
    return schematic_refine.refine_region(
        sch_path, x0, y0, x1, y1, apply=apply, out_path=out_path)


_SYMBOL_EDIT_CONTRACT = """
    **The delta** — the ``_run_with_drc`` shape, ERC as the signal:

    * ``before`` / ``after`` — per placed unit: ``at``, ``rotation``, ``mirror``
      and every pin's world position; ``power_symbol`` names the glyph edited
      (``None`` for a part).
    * ``erc_delta`` — ``kicad-cli sch erc`` on the project root before vs after:
      ``errors_before`` / ``errors_after`` (net merges promoted to errors),
      ``by_type``, the ``added`` / ``removed`` violations.
    * ``lex_delta`` — ``score_schematic`` in ``lens`` (``"production"``, or
      ``"eyeball"``): ``before`` / ``after`` lex, ``improved`` / ``regressed``,
      the non-cosmetic violations ``added`` / ``removed``.
    * ``netlist`` — ``kicad-cli sch export netlist`` before vs after. **The
      gate:** if any pin's partners change, or a declared net is renamed,
      nothing is written and ``ok`` is False — an edit may cost legibility,
      never connectivity.
    * How each moved pin was reconnected: ``carried`` (a label / glyph /
      no-connect on the bare tip, or a "pin → stub → label" stub, rides along),
      ``rerouted`` (its private wires dropped, the new tip maze-routed back on
      the 1.27 mm grid), and ``label_fallbacks`` (no clean route, so the pin was
      named onto its net with a label or glyph copy; ``reason`` says why). Read
      ``label_fallbacks`` before assuming the wiring is drawn.

    Refused with nothing written (``ok`` False, ``error``): an unknown or
    ambiguous ref, or a new pin tip on another net's wire / pin / label.
    ``apply=False`` previews; ``out_path`` writes elsewhere. **Edit
    preservation:** ``build_project``'s lock keeps a PART's new position /
    rotation / mirror on the next rebuild (not its re-routed wires; not a
    power glyph's edit — ``warnings`` says so). Then ``render_schematic`` and look."""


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

    Give a relative ``(dx_mm, dy_mm)`` OR an absolute origin ``(x_mm, y_mm)``
    (schematic mm, Y down), snapped so the pins land on the 1.27 mm grid
    (``grid_snap_mm``). ``unit`` restricts the edit to one unit of a multi-unit
    part; omitted, all its units move together.

    **Power symbols** are accepted: ``ref`` is the glyph's Reference as stored
    (``#PWR_0_GND``), the scorer's ``#PWR_<net>`` (``#PWR_VBUS``), or
    ``<ref>@<x>,<y>`` naming the glyph whose pin is at (x, y) — the only way to
    pick one of several glyphs that share a Reference (``#PWR``). A ref that
    fits more than one glyph is refused, listing every candidate in that form.
    A glyph's origin is its pin; the moved glyph is wired back to what it
    powered, or refused. A glyph drawn into its own pin: ``rotate_symbol`` 180.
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
    """Rotate one placed symbol about its origin by 90, 180 or 270 degrees
    counter-clockwise on screen (KiCad's sense), and reconnect its wires.

    Pins follow the instance transform exactly as KiCad draws them (library pin
    Y flipped, rotation then mirror — LIMITATIONS.md); Reference / Value fields
    turn with the part but stay horizontal if they were. A labelled pin stub
    turns with its pin. ``ref`` / ``unit``: as ``move_symbol`` (a power glyph
    turns about its own pin, so 180 flips one drawn into its pin).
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

    ``axis="y"`` flips it left↔right (KiCad's ``(mirror y)``, e.g. a connector
    whose pins should face the other way); ``axis="x"`` flips it top↔bottom
    (``(mirror x)``). An existing mirror composes: mirroring twice on one axis
    restores the part, and x then y is a 180° turn. ``ref`` / ``unit``: as
    ``move_symbol`` (power symbols accepted).
    """
    return schematic_edit.mirror_symbol(
        sch_path, ref, axis, unit=unit, apply=apply, out_path=out_path, lens=lens)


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
    strict_net_merge: bool | None = None,
    place_board: bool | None = None,
    placement: str = "cascade",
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
    """Emit a full KiCad project bundle (.kicad_pro + .kicad_sch + .kicad_pcb).
    ``max_rows > 0`` (#165): the summary result; all of it in ``full_report``.
    A build can take minutes: see ``build_status`` and ``stop_build``. A
    first build writes the board and project files before the sheet search. No time limit
    unless ``build_budget_seconds`` is set; ``lever_selection.stopped_early`` = not tried.
    ``place_captions``: Reference / Value texts move to free places.
    ``sheet_layout``: ``"auto"`` draws a sheet of up to 15 parts by drafting rules if the
    spec has no ``sch_`` pose, else by search; ``"rule"`` / ``"search"`` force it.

    **Where parts go.** ``at_mm`` and ``rotation_deg`` seed the place on a searched
    sheet. Changing either can redraw the schematic, which is the slow part of a build.
    ``pcb_at_mm`` and ``pcb_rotation_deg`` place the footprint on the board. They never
    change the schematic. Where a ``pcb_`` field is absent, the board uses ``at_mm`` /
    ``rotation_deg``. ``sch_at_mm`` / ``sch_rotation_deg`` pose only the symbol: pins
    the sheet holds exactly (``schematic_pins``), or the build refuses.
    To move or turn a footprint, set the ``pcb_`` fields. Example: ``{"ref": "U1", ...,
    "pcb_rotation_deg": 90}`` turns U1's footprint 90° on the board and leaves the sheet
    as it was.
    With ``place_board=True`` the board placer holds a part at its ``pcb_at_mm``, turned
    to ``pcb_rotation_deg``, and places the other parts around it; a part with only
    ``pcb_rotation_deg`` keeps that rotation at a point the placer picks. A layout recipe
    or ``<name>.constraints.json`` entry for the same part wins; a pose not kept is named
    in the warnings. ``place_board=False`` emits the spec's positions as given.
    With ``place_board`` unset, a part that has its own position is emitted where the spec
    put it, ``pcb_`` fields included. Parts stacked on one point go to the placer.
    ``placement_plan`` (#370): a ``plan_placement`` file; its poses are emitted, placer off.
    A 2-layer board gets GND poured on B.Cu, pads solid (#163);
    ``board.ground_pour: false`` or ``generate_pours=False`` opts out.

    ``fiducials`` (default off) auto-places the assembly fiducials: three asymmetric globals
    and a local beside each fine-pitch part. Pair with ``validate_against_fab(...,
    check_fiducials=True)``.

    ``silk_label_pins`` (default off) adds per-pad net-name silk labels: ``"connectors"``
    for connector-class parts (``J``-prefix ref or ``role == "connector"``), ``"all"`` for
    every part. A per-part ``"label_pins": true`` labels that part regardless;
    ``"pin_labels"`` overrides the text per pad. See ``build_pcb``.

    ``engine`` selects the schematic emitter: ``"auto"`` (default) and ``"sch_gd"`` are the
    same pipeline; ``"legacy"`` raises. The result's ``engine`` key reports it. Rebuilds of
    one spec are byte-stable. Still run ``render_schematic`` and eyeball it.
    ``schematic=False`` (SR-1728) builds the BOARD ONLY — .kicad_pro + .kicad_pcb (+
    .kicad_dru) of a full build, spec's net names; no schematic / lock / engine (``engine``
    is ``None``, schematic-side keys absent). The footprint fields and ``unconnected-(…)``
    pad nets a full build copies from its schematic are predicted from the spec (SR-1969:
    ``schematic_sync.source == "spec"``); ``schematic_sync.not_derived`` + a warning name
    any part that could not be. A sheet-only refusal (SR-968 multi-unit) becomes a
    ``warnings`` line (SR-1889).

    ``spec["draw"]`` (epic SR-1203, ``sch_gd`` only) — anchor-relative POSES: the
    spec says how a sub-circuit is drawn (``{"anchor": "U1.6", "chain":
    [{"gap_mm": 7.62}, {"shunt_down": "C2"}, {"series": "R11"}]}``; verbs
    ``gap_mm``/``series``/``shunt_down``/``shunt_up``/``label``/``branch``/
    ``to``, plus ``override`` to replace a fired recognizer's pose and
    ``captions`` to co-place the parts' Reference/Value). ``{"to":
    "REF.PIN", "corner": "hv"|"vh", "jog_mm": D}`` (SR-1237) ends a chain on a
    PIN rather than a name — the wire the ``label`` terminal could not say —
    and freezes the part it wires into; ``"mirror": "x"|"y"`` /
    ``"face": "left"|"right"`` on the entry flips the ANCHOR (reversing the
    frame's axis, which is how two halves of a cross-coupled pair are made
    to face each other), and ``"mirror"`` on a step flips that part.
    ``{"place": "U2", "relative_to": "U1"|"sheet", "side":
    "left"|"right"|"above"|"below", "gap_mm": G, "align": "pin:U1.3=U2.2",
    "rotation": 0|90|180|270, "mirror": "x"|"y", "carry": true}`` (SR-1556) poses a PART itself —
    an IC or connector the chains hang off — as a fixed obstacle the placer fills around; a
    chain anchored on it reads its placed frame. ``"carry": true`` (SR-1565, opt-in) takes the
    part's EXCLUSIVE satellites with it — the 2-pin parts whose signal nets touch only that host
    — in the arrangement the placer chose; without it a far placement can strand its own
    decoupling (measured: +125 mm). Contracts: absent ⇒ byte-identical; a pose can never short
    or open a net (it claims a net only when it wired every member pin); an entry that cannot
    resolve — or would collide with existing geometry — declines LOUDLY and emits nothing.
    Read ``result["draw"]`` after every build with ``draw`` (SR-1854): per-entry ``decision``
    and ``rationale``, ``retracted`` (with the causing entry), ``drift`` (posed parts moved on
    the EMITTED sheet); any decline or drift also adds a ``draw:`` warning. Grammar and
    guarantees: ``docs/draw_grammar.md``.

    ``synth_ic_symbols`` (SR-1637, ``sch_gd`` only, OPT-IN, default ``None`` = off): an IC
    with no real symbol (no ``symbol``, footprint-only, or an explicit
    ``Connector_Generic:Conn_01xNN`` placeholder) is drawn as a FOUR-SIDE box — ground
    bottom, rails top, inputs left, outputs right, pin names = net names, unconnected pads
    hidden — instead of a one-column connector strip. The spec may carry
    ``"synth_ic_symbols": true|false`` itself; this overrides it. Opt-in: labels
    round the box assume one-sided pins (SR-1638). Pins keep their pad numbers, so
    ``draw``/``place``/``to`` references resolve; a pad a chain ANCHORS on stays on the
    left/right side (a chain needs a horizontal pin).
    ``result["synth_ic_symbols"]`` lists the redrawn ICs.

    ``single_sheet_global_labels`` (SR-1797, default ``"one"``, per sheet)
    makes each sheet name its nets as the PCB does: KiCad names a local
    label ``/VIN`` and a bare wire ``Net-(U1-SW)`` while the pad carries
    ``VIN`` / ``SW``. ``"one"`` turns ONE label per net into a
    ``global_label``, reported in ``one_global_label`` (``sub_sheets[*]`` on a
    hierarchy). ``"all"`` / ``True`` promotes every label; ``False``
    leaves the names disagreeing. ``"follow"`` (#159; always so on
    a sheet drawn by rule) renames the BOARD (``/sheet/NAME`` or ``Net-(D1-A)``),
    listed in ``netlist_partition.auto_names_followed``.

    ``bare_sheet_local_net_names`` (SR-545, default on) keeps net names
    identical on both sides of a multi-sheet build: a net that lives on one
    sheet is emitted as a ``global_label`` so KiCad does not qualify it with
    the sheet path (``/buzzer/BUZZ_DRV``) while the PCB pad carries the bare
    spec name. Off, every such pad reports a ``net_conflict`` under
    ``kicad-cli pcb drc --schematic-parity`` and the parity check is
    unusable on any design with more than one sheet.

    ``lever_budget_seconds`` (SR-708 / SR-3277, ``engine="sch_gd"`` only, default
    ``None``) is how many seconds sch_gd may spend searching placement-lever
    combos. Without it a sheet over 30 parts or 100 connected pins gets ONE
    unselected pass and a smaller sheet is searched in full; with it the
    search runs on any sheet and stops when one more candidate would cross
    the budget. A candidate is priced from this build's own first pass (from
    the connected-pin count before that), so a search overruns by about one
    pass at most; the written build costs about two passes more. A budgeted
    result depends on the box's speed. **Budget for ~8 candidates or don't
    bother** (SR-708): a budget under two passes runs no search (``reason:
    "budget_too_small"``, a warning; ``stop_detail`` says what one costs).

    **The result always reports which mode it ran in.** ``lever_selection``
    carries ``{ran, reason, parts, max_parts, combo}`` — ``reason`` is
    ``"selected"`` (swept the pool, this combo won), ``"size_gate"`` (skipped:
    more parts than the ceiling, so the layout was never swept),
    ``"budget_exhausted"`` (searched, but the budget ran out — the pick is
    "best so far", not "best"), or ``"malformed_spec"``. Under a budget it also
    carries ``est_pass_seconds``, ``candidates_afforded``, ``candidates_run``,
    ``search_seconds`` and a plain ``stop_detail``.
    On a multi-sheet build each sub-sheet is gated separately, so the report is
    per sheet under ``sub_sheets[i]["lever_selection"]`` instead. A
    size-gated pass that ran levers anyway (``selection.ABOVE_GATE_LEVERS``,
    SR-2264; empty by default) names them in ``above_gate_levers``. With
    ``schematic=False`` there is no selector: the key is absent and a budget you
    passed is reported as ignored in ``warnings``.

    ``sch_gd_levers`` (SR-1155 / SR-1438, ``engine="sch_gd"`` only, default
    ``None``) PINS specific sch_gd placement levers, e.g.
    ``{"interior_pin_labels": True}``. A budget opens the SEARCH; this reaches
    a lever the search cannot afford or does not sweep — the only way to get
    one on a design above the 30-part size gate, where nothing is selected.
    Valid keys
    are the boolean flags of ``sch_gd.glue._run_once`` (``interior_pin_labels``,
    ``port_labels``, ``wire_net_names``, ``decap_anchor``, ``align_decaps``,
    ``joint_power_annotation``, ``power_avoid_wires``, ``pin_anchor``,
    ``label_outward_justify``, ``fb_divider``, ``comb_planner``, …); an
    unknown key returns ``{ok: False, reason}`` naming the valid set instead
    of a ``TypeError`` from inside the pipeline.

    ⚠ **Pinning BYPASSES the auto-selector below the size gate.** Any lever
    other than ``wire_net_names`` (which is CONTEXT, SR-1001) sets
    ``overriding`` in ``run_on_spec``, so a small design gets exactly the
    levers you name instead of the swept combo — a caller who pins one lever
    on a 5-part board throws away the sweep that was clearing its defects.
    Pass this per design, after reading ``lever_selection`` from a bare build
    (``reason == "size_gate"`` ⇒ nothing was being selected, pin freely;
    ``reason == "selected"`` ⇒ start from the reported ``combo`` and ADD to
    it). The result reports what ran: ``lever_selection.reason ==
    "explicit_levers"`` with the pinned ``combo``. On a multi-sheet build the
    same dict is pinned on EVERY sub-sheet (per sheet, like the budget).
    Score the outcome with ``score_schematic`` (eyeball lens) and look at the
    render — a pinned lever is a hypothesis, not a guarantee.

    ``strict_footprints`` (SR-791 / SR-1440, default ``True``) governs BOTH sides.
    ``True`` refuses a spec naming a footprint absent from the
    catalog with ``UnregisteredFootprintError`` — naming every offending
    ``(ref, footprint)`` and how to register a land pattern — before anything
    is written, **schematic included**. ``False`` keeps the schematic exactly
    as it would have been (the schematic emitter never needed the catalog),
    drops those parts from the BOARD, and reports them in ``skipped_parts``
    with one warning each — so a non-strict board is MISSING parts; read
    ``skipped_parts`` before routing it.
    Use ``False`` when the deliverable is the schematic, or while the
    footprint is still being sourced (``fetch_footprint`` /
    ``generate_footprint_*``).

    ``auto_split`` (SR-338) gates the automatic sheet planners (subsystem
    partitioner + real-estate auto-splitter). ``False`` forces the spec's own
    sheets (a flat spec stays one sheet). A spec where EVERY part declares the
    same ``"sheet"`` is never split. On a spec that authors >= 2 sheets (SR-2460)
    a sheet the planner would split is drawn whole first and split only at >= 6
    label collisions (``auto_split.density`` reports it); ``"force"`` skips
    that. A skipped split that overflows is noted in ``auto_split.warnings``.

    **Required follow-up:** after this call, invoke ``render_schematic`` on the
    emitted ``.kicad_sch`` and visually verify the layout. ERC-clean does not
    imply legible — the rendered PNG is the only way to catch upside-down
    dividers, wires crossing symbol bodies, or overlapping labels. Iterate on
    the spec until the picture reads well.
    Pair the render with ``score_schematic(sch, spec, lens="eyeball")`` (SR-1439):
    that lens prices what the render shows (the default lens is the selector's
    frame and reads a different, non-comparable number); a pinned
    ``sch_gd_levers`` (SR-1438) or a ``spec["draw"]`` pose is how you act on it.

    ERC treats matching labels as connected and
    inserts ``power:PWR_FLAG`` per power net to satisfy ``power_pin_not_driven``.
    Expect ``isolated_pin_label`` warnings on external interface pins.

    The result carries a ``warnings`` list. When ZERO part-sourcing/CAD
    backends are configured (DigiKey/Mouser creds unset, easyeda2kicad not
    installed, no JLCPCB snapshot on disk — see ``list_footprint_backends``),
    it warns loudly that parts fall back to generic manufacturer-less
    symbols/footprints, names the env vars / installs that would enable each
    backend, and lists the refs that shipped without Manufacturer/MPN/LCSC
    identity because of it.

    Edit-preservation (default on): ``<project_name>.kicad_mcp.lock.json`` records
    each part's last-emitted position, so hand moves on the sheet survive a
    rebuild; ``preserve_edits=False`` re-places every part. The board is
    re-emitted; one edited since the last build is kept as ``<file>.<stamp>.bak``
    (``board_preserved``; ``on_board_edited``=backup|refuse|overwrite).

    A rebuild into an existing ``out_dir`` is therefore a PRESERVING rebuild:
    a part nobody hand-moved keeps the previous build's position, even if the
    placer would now choose differently, until you move it or pass
    ``preserve_edits=False``. The current spec outranks that: a ``draw`` entry
    for the parts it holds (SR-2151, ``lock_yielded_to_draw``), and a changed
    ``at_mm`` / ``rotation_deg`` for every part not hand-moved, as those seed
    the whole solve (``lock_yielded_to_spec``, plus a warning naming the
    ``pcb_`` fields for parts whose board pose follows).

    All three files share a sheet UUID so ``kicad-cli sch erc`` and
    ``kicad-cli pcb drc`` both run cleanly on the bundle.

    **Strictness is PER-ENGINE (SR-707).** The four ``strict_*`` gates below
    default to ``None`` = "let the resolved engine decide". On the ``sch_gd``
    engine (the only one since SR-1732) the families measured corpus-clean REFUSE
    by default, so an emit that returns ``ok`` carries that guarantee. An explicit
    ``True``/``False`` always wins in both directions. The result reports
    ``strict_defaults`` — the four gates actually applied.

    ``netlist_partition`` (SR-1868/SR-1974): kicad-cli's netlist of the emitted schematic vs the
    spec's nets and the BOARD's net names: ``{checked, ok, merged, split, renamed, …}``.
    ``merged`` (short), ``split`` (open) REFUSE under ``strict_net_merge``; ``renamed`` warn.

    ``build_s`` / ``pipeline_runs`` / ``build_work`` (SR-1865): the call's wall seconds,
    schematic pipeline runs (1 is clean; a declined ``place`` re-runs it), and the
    re-runs, refine runs and full scores behind that.

    ``work_bound`` (SR-3114): ``{ok, hits: [{stage, count, limit, unit}], stages}`` (per
    sheet under ``sheets``). A hit warns: that stage stopped at its limit (counted in
    moves, never seconds) with the best state so far.

    The result includes ``lethal_wire_on_pin`` — a list of any wires raking a
    multi-pin IC's pin stub in the emitted sheets. It REFUSES by default;
    ``strict_wire_on_pin=False`` reports only. A refusal is a result (SR-2570):
    ``ok: False, refused: True``, every rake and the ``files`` left; a schematic
    refusal's ``error`` is ``SchematicBuildError.as_dict()``.
    ``schematic_overrides``: authored poses not kept.

    ``scans_unchecked`` lists the sheets a scan could not read (``[]``: all read);
    ``schematic_erc`` ``{checked, errors, warnings, by_type}`` is KiCad's ERC of the
    delivered schematic; ``spec_check`` ``{checked, counts, findings}`` is ``check_spec``
    on the spec. They never refuse, but a ``strict_*`` gate refuses an unread sheet.

    ``lethal_visual_short`` — ``{overlay, crossing, total, items}``: a power glyph /
    stub / wire over foreign-net geometry, or two different-net wires crossing without
    a junction (a human reads a connection ERC never makes). FLAGGED by default;
    ``strict_visual_short=True`` REFUSES.

    ``lethal_wire_on_body`` — ``{wire_through_body, wire_on_body, cross, total,
    items}``: a wire through / along a FOREIGN component body, or a different-net
    wire×wire crossing (own-connected-body and same-net cases EXEMPT, net-exact).
    FLAGGED by default; ``strict_wire_on_body=True`` REFUSES.

    ``lethal_other`` — ``{total, by_kind, items}`` (SR-2054) — is every LETHAL kind
    the four fields above do not report, e.g. ``power_glyph_on_label`` (a rail glyph
    over a foreign net's label) or ``label_over_label``. Report-only; non-zero is a
    defect on the sheet.

    With ``engine="sch_gd"`` the result also includes ``layer2`` — a diagnostic
    report of which Layer-2 motif recognizers engaged vs. which refs fell back to
    the generic Layer-1 router: ``{"engaged": [{"template", "anchor_ref",
    "owns_refs", "owns_nets"}, ...], "fell_back_to_generic": [refs...],
    "recognizers_tried": N, "recognizers_fired": N, "audit"}``
    (``audit`` flags wrong motif claims). Informational only.

    **Board configuration.** The spec's ``"board"`` key; without it a 2-layer
    board fitted round the parts. Shape::

        "board": {
            "layers": 4,                       # 2, 4 or 6
            "fab_profile": "jlcpcb_4layer",    # see list_fab_profiles
            "size_mm": [80, 60],               # explicit rect; omit for bbox-fit
            "outline_polygon": [[0,0],[80,0],[80,40],[40,60],[0,40]],  # or a poly
            "origin_mm": [0, 0],
            "corner_radius_mm": 3,
            "cutouts": [{"rect_mm": [30, 20, 40, 30], "corner_radius_mm": 1}],
            "mounting_holes": [{"at_mm": [5, 5], "diameter_mm": 3.2,
                                "keepout_diameter_mm": 7}],
            "design_rules": {"default_track_width_mm": 0.25},  # else fab defaults
            "controlled_impedance": True,      # solve the trace widths
            "impedance_targets": [{"net": "HS_CLK", "z0": 50}]
        }

    A 4-/6-layer board emits a real ``In*.Cu`` stack + ``(stackup …)`` and
    writes the Default net class into the ``.kicad_pro``. An ``outline_polygon``
    item may be an arc, ``{"mid": [x, y], "end": [x, y]}``; a cutout is a
    ``rect_mm``, ``polygon`` or ``at_mm`` + ``diameter_mm``. ``controlled_impedance``
    solves the widths that give ``impedance_targets`` nets their Z0
    (``"impedance_solve": "height"``: solves heights). Geometry under the fab's minimum
    is refused at parse; check with ``validate_against_fab``.

    **Board floorplan.** The placer (``place_board``, see "Where parts go") puts connectors
    on edges, decouplers at their IC pins, clusters subsystems and keeps courtyards apart.
    Parts it placed because they were STACKED on one point are named in ``warnings`` +
    ``placement["auto_placed"]``.
    ``size_mm`` adds ``outline_fit``; pads off it / placed parts colliding ⇒ not ``ok``.
    ``placement.legal`` is the placer's verdict, and for parts it may move it is the stricter
    one (SR-1995): any overlap of the spacing envelope (pads + courtyard, grown 0.25 mm a side)
    makes it false, including pairs KiCad's ``courtyards_overlap`` accepts.
    ``placement.movable_overlaps`` ``{total, collisions, spacing_only, unjudged}`` says how many
    KiCad DRC would report (``collisions``); each ``board_score`` overlap note carries ``kicad``.
    LOCKED parts are judged as KiCad would (SR-1968) and, off the outline, by their copper (SR-1994);
    pads of two parts on the same lands are a collision even where KiCad is silent (SR-2009), and
    pads of two nets inside the board's net-class clearance rule are one (SR-2031).

    ``placement`` selects the floorplanner strategy when ``place_board=True``:
    ``"cascade"`` (default, always clean) or ``"global"``
    (force-directed global placement with adaptive clearance — clean + shorter
    on small boards, ~39 % shorter / possibly 1 residual net on large boards).

    **Electrically-aware emission (opt-in; these need a ``"board"`` config).**

    * ``generate_pours=True`` — zone outlines (GND; power too on ≥4
      layers with ``pour_power_planes``). Zones ship as outlines; refill
      (``KiCadCli.refill_zones`` / ``export gerbers --check-zones``) to
      make copper. The fill knobs are ``build_pcb``'s
      (SR-495): ``pour_clearance_mm`` (board edge),
      ``pour_copper_clearance_mm``, ``pour_thermal``,
      ``pour_thermal_gap_mm`` / ``pour_thermal_bridge_mm``,
      ``pour_min_thickness_mm``, and ``pour_fill`` (``"solid"`` | ``"hatched"``)
      with its ``pour_hatch_*`` companions.
      **Set ``pour_thermal=False`` when the ground net lands on chip passives.**
      Thermal relief needs ≥2 spokes and a 0402/0603 land cannot fit them, so
      spokes (the default above 2 layers) are a ``starved_thermal`` there;
      solid also gives a lower-impedance return.
      Spokes are for hand-rework and large thermal pads.
    * ``generate_stitching=True`` — a grid of GND stitching vias at
      ``stitch_pitch_mm`` (default 5 mm), clear of courtyards and drills (SR-495).
      ``stitch_style="targeted"`` (SR-1902): by cap / IC ground pads, the pour
      edge, then sparse. A VCC/GND pair gets none; none damp cavity modes (#244).
    * ``crosstalk_rules=True`` — write aggressor↔victim clearance rules into a
      ``<project>.kicad_dru`` sidecar, with spacing derived from the emitted
      stackup to hold coupling under ``crosstalk_k_target`` (default 0.1).
    * ``switcher_keepouts=True`` — emit geometric keep-out rule areas around
      switching regulators plus their ``insideArea`` ``.kicad_dru`` rules.
    * ``length_match=True`` — write diff-pair / bus length-skew constraints into
      the ``.kicad_dru``. ``bus_groups`` (``{group_name: [net, ...]}``) names
      buses to match beyond the auto-derived diff pairs.

    All ``.kicad_dru`` rules share one project file; ``kicad-cli pcb drc`` loads
    and enforces it. The sidecar is only written when one of the SI flags is set
    and the spec has a ``"board"`` config.

    **Datasheet layout recipes (Phase 17 D3).** ``layout_recipes`` is a list of
    power-IC layout recipes — each a bundled-library name (``"bq25622"``), a JSON
    path, or an inline recipe dict (pin-function-keyed: ``part_match`` +
    ``pin_map`` + ``companions`` + ``keepout`` / ``pours`` / ``wide_nets``). Each
    is bound to the circuit and compiled to **relative placement anchors** (the
    IC's decaps pinned next to their power pins) plus emitter flags — a recipe
    that declares pours / a SW keep-out / ``gnd_stitch`` turns on the
    corresponding emitter above. Needs ``place_board=True``. Anchors are soft
    (overlap-free) unless ``layout_recipes_hard=True``. The result carries a
    ``layout_recipes`` report (``anchored_refs`` / ``matched_ics`` / ``wants`` /
    ``warnings``). ``None`` ⇒ byte-identical to the recipe-free path.

    ``use_library_recipes=True`` auto-applies the bundled recipe for **every** IC
    on the board (matched by part value/footprint; gold/variant siblings skipped,
    most-specific wins) — so you get datasheet-driven placement without listing
    recipes by hand. Explicit ``layout_recipes`` still win for the parts they name.
    **Which datasheet objective steers the floorplan (SR-1010).** A recipe build
    can optimize the placement refine against one of two objectives instead of
    bare wirelength; both need ``place_board=True`` and a recipe-matched IC, and
    both report ``layout_recipes.intent_objective`` (``objective`` / ``plans`` /
    ``ics``). Leave either at ``None`` to take the library default.

    * ``place_considerations`` — **the rule-primary objective, and the one to
      prefer.** Optimizes the datasheet's *written* layout considerations (the
      numbered §-layout guidelines compiled into the recipe's
      ``layout_considerations``): hot-loop inductance vs its overshoot budget,
      bypass-cap proximity, sensitive↔noisy clearance, power-path length,
      switch-node span. These are the manufacturer's stated *rules*, graded as
      coordinate-free predicates — score a board against them with
      :func:`grade_layout_considerations`. Library default **off**; a recipe
      with no ``layout_considerations`` falls back to the intent objective.
    * ``place_intent`` — the older figure-anchored rubric (loop area /
      proximity / side-of-IC / isolation / guard ring), anchored on the
      recipe's ``side_hint`` / ``datasheet_ref`` / ``intent_ref``. Library
      default **on** for recipe builds. It optimizes resemblance to the
      datasheet *figure*, which is a weaker target than the rules — see
      LIMITATIONS.md "Phase 19" for where it has been measured to help and
      where it trades routability away.

    The result's ``layout_recipes`` names what ran (SR-1224):
    ``objective_requested`` / ``objective_engaged`` / ``placement_mode``
    (``"considerations"`` | ``"intent"`` | ``"cascade"``). Asking for
    ``place_considerations=True`` on a part with no recipe does NOT fail — the
    board is placed by the plain HPWL cascade — but it is reported as
    ``placement_mode: "cascade"`` with a ``SR-1224`` warning, the same condition
    ``place_by_rules`` refuses outright.
    * ``thermal_via_field`` — stamp the recipe's under-EP ground via field
      (Phase 17 E2, DRC-filtered, needs ``kicad-cli``; default **off**).
      Left off, a recipe declaring ``_thermal_via_field`` reports
      ``layout_recipes.thermal_via_field_declared`` and
      ``thermal_via_field_stamped: false`` — why its ``thermal`` rule grades
      0 vias; pass ``True`` to stamp (SR-1228). A DC-rail exposed pad gets an
      own-net field + far-side landing (``thermal_via_field_own_net``,
      SR-3608); an SW or unclassified one, ``thermal_via_field_refused``.

    * ``reuse_schematic`` (SR-1231, SR-3275) — a sheet whose inputs are unchanged
      is kept, or redrawn from its recorded lever combo with no search, on
      every build: ``schematic_reuse`` says ``kept`` / ``pinned`` / ``searched``
      and why. ``"search"`` forces the full search. ``True`` also keeps the
      ``.kicad_sch`` when only the lock's ``netlist_hash`` (parts + nets)
      matches, and reports ``schematic_reused``; the board is always rebuilt.

    Typical use: ``build_project(spec, out_dir, place_board=True,
    use_library_recipes=True, place_considerations=True)`` for a fully automatic
    floorplan driven by the manufacturer's written layout rules. To try several
    floorplans and keep the one that complies best, use ``place_by_rules``.

    ``wide_net_vias`` (F2) bridges a recipe's inner-layer wide net (e.g. SW → In2)
    with its via array inline; ``return_vias`` (T3) realizes each ``gnd_stitch``
    cap as a GND return via at its ground pad instead of a stitch grid. Together
    they emit the datasheet hot loop as **pre-route copper** that survives the
    autoroute and leaves F.Cu clear. Both act only with ``layout_recipes``.
    ``return_vias`` is three-state (SR-1902): ``None`` (default) uses the grid where
    GND is poured on two layers and return vias where it is poured on one (SR-1796:
    a grid via would dangle); ``True`` forces them; ``False`` never stamps them.

    ``hdi_via_escape`` (default off) opts into the **microvia/HDI via-in-pad
    escapes** — the multi-rail wide-net escape and the external-FET gate escape
    that drop a fine-pitch via-in-pad off the IC's boxed pin ring to finish nets
    Freerouting otherwise leaves unrouted. Their geometry is sub-standard-via
    (microvia-class), so they assume an HDI/microvia-capable fab process; left off,
    the board uses standard vias (more unrouted, but standard-4-layer
    manufacturable). When on and the escape fires, the result's ``layout_recipes``
    report carries ``requires_hdi: true`` + ``microvias_stamped: N`` so you can tell
    the user "routes fully but needs HDI (extra cost), or rebuild without
    ``hdi_via_escape`` for standard vias." See
    design/tps65263_routing_residual_2026-06-29.md.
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
        spec, place_board = planned_spec(spec, placement_plan), False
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
                strict_net_merge=strict_net_merge,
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
    """What a running ``build_project`` is doing. Read-only; call it while the build runs.

    Pass the build's ``out_dir`` (``project_name`` picks one project in it), or nothing
    for the builds of this server. ``builds`` is newest first, running ones before ended
    ones. Each has:

    * ``state``: running | finished | refused | failed | dead. ``dead`` means the process
      that ran it is gone: nothing more will come. ``reason`` says why one ended early.
    * ``stage``, ``doing``, ``seconds_in_stage``, ``seconds_total``. Stages in order:
      reading_spec, board_first, schematic, schematic_search (nearly all of a long
      build), schematic_rescue, schematic_lanes, schematic_write, board, checks.
    * ``sheet``: on a hierarchy, the sheet now being drawn, ``number`` of ``of``;
      ``counts`` and ``best_so_far`` are that sheet's.
    * ``counts``: ``{count, limit}`` of the search's work bounds. The limit is where the
      search gives up, not how many it needs: most end far below it.
    * ``best_so_far``: the pick so far and its lethal / hard / soft / cosmetic defects in
      the search's own frame. Trust them only once ``ship_checked`` is true: the sheet as
      drawn then passed. Until then a pick at 0 / 0 may still be refused (a short as
      drawn). ``refused``: why it was. ``replaced``: the pick refused before this one.
    * ``files_on_disk``: each KiCad file and whether this build wrote it.
    * ``last_update_seconds_ago``: it reports between candidate builds, so a gap of one
      candidate (seconds to a few minutes on a large sheet) is normal.
    * ``client_cancelled``: the call was cancelled, but the build runs on to its end.

    * ``stop``: a stop was requested (``stop_build``), when, and what it cut short.

    Rising counts, or a new stage, mean it is working. ``stop_build`` ends the search and
    writes the best sheet it has.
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
