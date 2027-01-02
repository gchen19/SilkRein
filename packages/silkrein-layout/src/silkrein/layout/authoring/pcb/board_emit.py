"""``build_pcb`` — assembles every section into the final board file.

Moved verbatim out of :mod:`kicad_mcp.authoring.pcb_writer` (SR-604); the
original module re-exports every name defined here.
"""
from __future__ import annotations

from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, NamedTuple, Optional

from silkrein.core.authoring.board_record import write_text
from silkrein.core.authoring.board_spec import (
    assign_planes,
    resolve_stackup,
    solve_impedance_stackup,
    stackup_provenance,
)
from silkrein.core.authoring.board_spec_mask import resolve_mask
from silkrein.core.authoring.custom_stackup import stackup_warnings
from silkrein.core.authoring.pad_holes import declined_vias_text
from silkrein.core.authoring.pcb.spec_model import CircuitSpec
from silkrein.parts.authoring.pcb.footprint_registry import (
    FOOTPRINT_REGISTRATION_HINT,
    UnregisteredFootprintError,
    unregistered_footprint_parts,
)
from silkrein.parts.authoring.pcb.spec_parse import (
    footprint_parts,
    multi_unit_refs,
    parse_spec,
)
from silkrein.parts.authoring.symbol_text import symbol_snapshot

from .board_features import (
    _emit_board_keepout_zones,
    _emit_fiducials,
    _emit_hole_keepout_zones,
    _emit_layers,
    _emit_mounting_holes,
    _emit_setup_with_stackup,
    _keepout_allow_corridors,
    _keepout_orphaned_pad_warnings,
    _resolve_fiducials,
)
from .emit_geom import _copper_layer_names
from .outline import (
    _DEFAULT_OUTLINE_MARGIN_MM,
    _center_on_page,
    _fitted_bbox,
    emit_board_edges,
)
from .sexpr_emit import (
    _LAYER_BLOCK,
    _SETUP_BLOCK,
    GENERATOR_NAME,
    GENERATOR_VERSION,
    KICAD_FORMAT_VERSION,
    _emit_footprint,
    _escape,
)
from .silk_label_places import place_pin_labels
from .silk_labels import (
    SILK_LABEL_PINS_ENUM,
    _resolve_ref_silk_offsets,
    _silk_pin_label_selected,
    pin_label_size_mm,
    pin_labels,
)
from .silk_refs import raise_references, references_for
from .stitching import (
    _STITCH_VIA_DRILL_MM,
    _STITCH_VIA_SIZE_MM,
    _emit_wide_net_vias,
    _generate_stitch_vias,
    _generate_switcher_keepout_zones,
)
from .zones import (
    _DEFAULT_POUR_STYLE,
    PourStyle,
    _emit_pour_specs,
    _generate_pour_zones,
)

if TYPE_CHECKING:
    # SR-601: both are named in build_pcb's string annotations below. Runtime
    # imports would be circular (board_placer imports pcb_writer; constraints
    # is pulled in lazily by the callers that pass one).
    from silkrein.core.constraints import Constraints

    from .board_placer import BoardPlacerConfig


# SR-1202: the root-sheet UUID stamped into the ``.kicad_pro`` a bare board gets.
# A board emitted without a schematic has no sheet to point at, but KiCad wants
# the ``sheets`` array populated; a FIXED value keeps the emitted project
# byte-deterministic, which the goldens depend on.
_BARE_BOARD_SHEET_UUID = "00000000-0000-0000-0000-000000000001"


#: ``pour_clearance_mm`` unless a caller gives one: the pours' inset from the edge.
_DEFAULT_POUR_INSET_MM = 0.5


@symbol_snapshot()
def build_pcb(
    spec: dict | CircuitSpec,
    out_path: Path | str,
    *,
    outline_margin_mm: float = _DEFAULT_OUTLINE_MARGIN_MM,
    emit_outline: bool = True,
    place_board: bool | None = None,
    refine: bool = False,
    placer: "BoardPlacerConfig | None" = None,
    infer_decouples: bool | None = None,
    infer_connectors: bool | None = None,
    center_on_page: bool = True,
    generate_pours: bool = False,
    pour_clearance_mm: float = _DEFAULT_POUR_INSET_MM,
    pour_copper_clearance_mm: float | None = None,
    pour_thermal: bool = True,
    pour_power_planes: bool = False,
    pour_style: "PourStyle | None" = None,
    generate_stitching: bool = False,
    stitch_pitch_mm: float = 5.0,
    stitch_style: str = "grid",
    stitch_priority_refs: list | None = None,
    switcher_keepouts: bool = False,
    extra_constraints: "Constraints | None" = None,
    pour_specs: "list | None" = None,
    wide_via_specs: "list | None" = None,
    recipe_keepouts: "list | None" = None,
    inner_escape_nets: "set | None" = None,
    silk_label_pins: "str | None" = None,
    fiducials: bool = False,
    strict_footprints: bool = True,
    emit_project: bool = True,
    no_connect_nets: dict | None = None,
    symbol_catalog=None,
) -> dict:
    """Emit a ``.kicad_pcb`` file from ``spec``.

    ``symbol_catalog`` (a ``SymbolCatalog``) is where the parts' symbols are read, to
    net the pads of pins stacked on a wired pin (#693); ``None`` reads the stock
    libraries and a dict spec's own ``_lib_symbols``.

    ``no_connect_nets`` (SR-2448) is ``{(ref, pad): "unconnected-(…)"}``, the names
    a later schematic parity sync will give the no-connect pads
    (``build_project`` passes them). The placement verdict is then taken against
    the nets the board will carry, so a no-connect pad touching another pad is a
    ``pads_short`` — KiCad's ``shorting_items`` — instead of ``pads_clearance``.
    ``None`` (default): those pads stay on net 0, as this function emits them.

    ``emit_project`` (SR-1202) also writes a matching ``.kicad_pro`` beside the
    board, so the board carries the spec's design rules and ``kicad-cli pcb
    drc`` measures those instead of silently falling back to KiCad's built-in
    0.2 mm clearance. An existing project file is left alone. Pass ``False``
    when the caller emits its own — ``build_project`` does.

    ``strict_footprints`` (SR-791) is the policy for a part naming a footprint
    absent from :data:`FOOTPRINT_CATALOG`. ``True`` (default) raises
    :class:`UnregisteredFootprintError` listing every offending
    ``(ref, footprint)`` and how to register a land pattern — up front, before
    any geometry pass runs, so no partial board is written. ``False`` drops
    those parts from the board (their net nodes go with them), appends one
    warning each, and reports them in ``result["skipped_parts"]``; the emit
    then completes. Either way the historical bare
    ``KeyError('<footprint>')`` from a catalog subscript mid-emit is gone.
    A spec with every footprint registered is unaffected in both modes.

    ``pour_clearance_mm`` insets a pour's OUTLINE from the board edge.
    ``pour_copper_clearance_mm`` (#267) is the gap the pour keeps from other nets'
    copper, written as the zone's own clearance; ``None`` (default) is the board's
    default clearance, as before. KiCad uses the larger of it and the netclass's,
    so it widens the gap and cannot narrow it.

    Returns ``{ok, path, part_count, net_count, bytes, outline_bbox_mm}``.
    The resulting PCB has no tracks; it has no zones either unless
    ``generate_pours`` is set (Phase 16 B′.2 — a ground return plane always, plus
    a power plane on ≥4-layer when ``pour_power_planes``; pours are emitted as
    outlines and need a refill — ``KiCadCli.refill_zones`` /
    ``export gerbers --check-zones`` — to materialise their copper). Running
    ``kicad-cli pcb drc`` reports exactly the unconnected nets implied by
    ``spec.nets``.
    Parts with missing pad-net assignments land on net 0.

    An ``Edge.Cuts`` rectangle is emitted by default around the part pad
    bbox + ``outline_margin_mm`` (round a courtyard that reaches further,
    #121). This removes the ``invalid_outline`` DRC
    warning and unblocks downstream operations that need a board outline
    (STEP / GLB export, Phase 5 fab package). Pass ``emit_outline=False``
    to skip it when composing a spec into a larger existing board.

    The file uses UUIDv5 seeded from part/pad references + the outline bbox
    so two runs of the same spec produce identical output — ideal for
    ``diff_boards`` roundtrips.

    ``place_board=None`` (default) emits each part at its ``pcb_at_mm`` /
    ``at_mm`` — unless that would stack ≥2 parts on one point (SR-1794: ``at_mm``
    defaults to (100, 50), so a spec with no positions was one pile of shorts).
    Stacked parts are run through the placer, parts with a distinct position
    held as hard anchors; a warning names the refs and
    ``result["placement"]["auto_placed"]`` records it. With every part stacked
    the board is byte-identical to ``place_board=True``. An explicit ``False``
    always emits the raw coordinates, and still warns about a stack. See
    :mod:`.stacked_guard`.

    When the placer runs, a part whose spec gives ``pcb_at_mm`` is held there
    (turned to ``pcb_rotation_deg``, else ``rotation_deg``) and a part giving
    only ``pcb_rotation_deg`` keeps that rotation; ``result["placement"]
    ["held_explicit_pose"]`` lists them. See :mod:`.explicit_pose_hold`.

    ``placer`` (Phase 15 slice 5) selects the placement strategy when
    ``place_board`` is on: pass a ``BoardPlacerConfig`` (e.g. from
    ``board_placer.placer_config("global")``) to use force-directed global
    placement with adaptive clearance instead of the deterministic cascade.
    When set it is authoritative — the standalone ``refine`` flag is ignored
    (set ``refine`` on the config). ``placer=None`` (default) is the floorplan on
    a board with a size, else the cascade (:mod:`.default_placer`, #162);
    :data:`~.placer_types.CASCADE` is always the cascade.

    ``silk_label_pins`` (SR-336 v1) opts into per-pad net-name silk labels:
    ``"connectors"`` labels every connector-class part (``J``-prefix ref or
    ``role == "connector"``), ``"all"`` labels every part. Falsy (default)
    emits none — but a per-part ``label_pins: true`` spec flag still labels
    that part. One small ``(gr_text …)`` per netted pad lands just outside the
    pad on the side away from the footprint centroid, or, where it could not be
    read there, beside the part (#1155; one that fits nowhere is named in
    ``warnings``); ``pin_labels`` overrides the text per pad. The result carries
    ``silk_pin_labels`` (count emitted).
    """
    plan = _pcb_plan(
        spec, out_path, outline_margin_mm=outline_margin_mm, emit_outline=emit_outline,
        place_board=place_board, refine=refine, placer=placer,
        infer_decouples=infer_decouples, infer_connectors=infer_connectors,
        center_on_page=center_on_page, extra_constraints=extra_constraints,
        silk_label_pins=silk_label_pins, strict_footprints=strict_footprints,
        emit_project=emit_project, no_connect_nets=no_connect_nets,
        symbol_catalog=symbol_catalog)
    (circuit, warnings_out, skipped_parts, pin_pad_report, place_board, placement_report,
     net_entries, per_part_pad_nets, board, outline_bbox, outline_polygon, eff_margin,
     board_edge_rect, outline_fit) = plan

    (fiducial_sites, fiducial_report, ci_report, resolved_stackup,
     layer_block, setup_block, thickness_str) = _pcb_fiducials_and_stackup(
        board=board, fiducials=fiducials, circuit=circuit, board_edge_rect=board_edge_rect,
        warnings_out=warnings_out
    )

    lines = _pcb_header_lines(
        thickness_str=thickness_str, layer_block=layer_block, setup_block=setup_block,
        net_entries=net_entries, outline_polygon=outline_polygon, outline_bbox=outline_bbox,
        eff_margin=eff_margin, board=board
    )

    wide_via_declined: list = []
    pour_skipped, stitch_report = _pcb_pours(
        generate_pours=generate_pours, generate_stitching=generate_stitching,
        pour_specs=pour_specs, outline_bbox=outline_bbox, net_entries=net_entries,
        eff_margin=eff_margin, board=board, pour_clearance_mm=pour_clearance_mm, circuit=circuit,
        pour_copper_clearance_mm=pour_copper_clearance_mm, warnings_out=warnings_out, lines=lines,
        pour_thermal=pour_thermal, pour_power_planes=pour_power_planes,
        pour_style=pour_style, stitch_pitch_mm=stitch_pitch_mm, wide_via_specs=wide_via_specs,
        stitch_style=stitch_style, stitch_priority_refs=stitch_priority_refs,
        wide_via_declined=wide_via_declined, fiducial_sites=fiducial_sites,
    )
    if wide_via_declined:
        warnings_out.append(_wide_via_declined_warning(wide_via_declined))
    if stitch_report.get("reason"):
        # SR-1796: a stitch grid that was asked for and (partly) not laid is said out
        # loud, in the one list a caller reads — not left to a via count.
        warnings_out.append(f"GND stitching: {stitch_report['reason']}")
    warnings_out.extend(
        f"{s['net']} necktie slot poured as a notched slot: {s['detail']}"
        for s in pour_skipped if s.get("reason") == "slot-tie-not-isolated")
    warnings_out.extend(
        f"{s['net']} split tie runs over the main region, so the regions meet at its "
        f"edge, not the tie pad: "
        f"{s['detail']}" for s in pour_skipped if s.get("reason") == "split-tie-not-isolated")

    (silk_pin_labels, board_keepout_areas, switcher_keepout_areas) = _pcb_footprint_lines(
        place_board=place_board, circuit=circuit, lines=lines, per_part_pad_nets=per_part_pad_nets,
        silk_label_pins=silk_label_pins, board=board, fiducial_sites=fiducial_sites,
        warnings_out=warnings_out, switcher_keepouts=switcher_keepouts,
        recipe_keepouts=recipe_keepouts, inner_escape_nets=inner_escape_nets
    )

    from silkrein.core.authoring.silk_stroke import hold_board_lines
    raise_references(lines, board)      # before the hold hides those too small for its stroke
    hold_board_lines(lines, board, warnings_out)      # #971
    place_pin_labels(lines, silk_pin_labels, board, warnings_out)      # #1155

    lines.append(")")

    out = Path(out_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    text, silk_references = references_for(board, "\n".join(lines) + "\n", warnings_out)
    write_text(out, text)
    features = {**silk_references, **_features_report(out, board, fiducial_sites, warnings_out)}

    result = _pcb_result(
        out=out, circuit=circuit, emit_project=emit_project, pour_skipped=pour_skipped,
        stitch_report=stitch_report,
        silk_pin_label_count=len(silk_pin_labels), fiducial_sites=fiducial_sites,
        fiducials=fiducials, fiducial_report=fiducial_report, outline_bbox=outline_bbox,
        eff_margin=eff_margin, board=board, pour_power_planes=pour_power_planes,
        resolved_stackup=resolved_stackup, ci_report=ci_report,
        switcher_keepout_areas=switcher_keepout_areas, board_keepout_areas=board_keepout_areas,
        warnings_out=warnings_out, skipped_parts=skipped_parts, placement_report=placement_report,
        outline_fit=outline_fit
    )
    result.update(features)
    if pin_pad_report:
        result["pin_pad_map"] = pin_pad_report    # SR-1922
    if wide_via_declined:
        result["wide_net_vias_declined"] = wide_via_declined    # SR-3419
    return result



def _features_report(out, board, fiducial_sites, warnings_out: list) -> dict:
    """#901: ``{"features_on_board": …}`` of the written board, for one with fiducials or
    mounting holes. DRC reports none that is off the board."""
    from .feature_outline import report_features
    got: dict = {}
    if fiducial_sites or (board is not None and board.mounting_holes):
        report_features(got, out, warnings_out)
    return got


class _BoardPlan(NamedTuple):
    """SR-3447 — the first half of :func:`build_pcb`: the parsed, pin-bound, PLACED
    circuit and the requested-outline verdict, before a line of the board is
    written. :func:`build_pcb` unpacks it; :func:`board_outline_verdict` returns
    only ``outline_fit``."""
    circuit: CircuitSpec
    warnings_out: list
    skipped_parts: list
    pin_pad_report: dict | None
    place_board: bool | None
    placement_report: dict | None
    net_entries: list
    per_part_pad_nets: dict
    board: object
    outline_bbox: tuple | None
    outline_polygon: list | None
    eff_margin: float
    board_edge_rect: tuple | None
    outline_fit: dict | None


def _spec_symbols(spec):
    """The catalog a board built straight from ``spec`` reads its symbols from."""
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    return SymbolCatalog(
        preloaded=spec.get("_lib_symbols") if isinstance(spec, dict) else None)


def _pcb_plan(spec, out_path, *, outline_margin_mm, emit_outline, place_board, refine,
              placer, infer_decouples, infer_connectors, center_on_page, extra_constraints,
              silk_label_pins, strict_footprints, emit_project, no_connect_nets,
              symbol_catalog=None, clearance=None) -> _BoardPlan:
    """Parse, bind pins to pads, place, take the outline and judge the fit — every
    step of :func:`build_pcb` up to (not including) the first emitted line, moved
    verbatim (SR-3447). ``clearance`` (a :class:`~.clearance_rules.ClearanceRules`)
    replaces the rules :func:`_pcb_place` would otherwise read from the
    ``.kicad_pro`` beside ``out_path``; ``None`` (what :func:`build_pcb` passes)
    reads them there, as before."""
    circuit = _pcb_load_circuit(
        silk_label_pins=silk_label_pins, spec=spec, strict_footprints=strict_footprints
    )

    warnings_out, skipped_parts, circuit = _pcb_drop_unregistered(
        circuit=circuit, strict_footprints=strict_footprints
    )
    # SR-1922: bind each node's SYMBOL pin to a pad its footprint has (pin_map, then
    # the SOT-23 transistor pinout); a node that reaches no pad is warned, never
    # dropped silently. The schematic keeps its own copy of the circuit.
    from silkrein.parts.authoring.pcb.pin_pad_map import resolve_pin_pads
    circuit, pin_pad_report = resolve_pin_pads(
        circuit, warnings_out, symbol_catalog or _spec_symbols(spec))

    # SR-1794: parts with no position all default to one point. Never ship that
    # stack silently — run the placer for them and say so. No stack (or
    # ``place_board`` already on) ⇒ nothing changes, byte-identical.
    from .stacked_guard import place_stacked, resolve_stacked_default
    as_given = place_board is False
    place_board, extra_constraints, auto_placed = resolve_stacked_default(
        circuit, place_board=place_board, extra_constraints=extra_constraints,
        out_path=out_path, warnings_out=warnings_out)
    # SR-3279: a part whose spec gives pcb_at_mm / pcb_rotation_deg is held there.
    from .explicit_pose_hold import check_held_poses, hold_explicit_poses
    extra_constraints, pose_hold = hold_explicit_poses(
        circuit, place_board=place_board, extra_constraints=extra_constraints,
        out_path=out_path, skip_position_refs=(auto_placed or {}).get("stacked_refs", ()))

    place_kw = {
        "circuit": circuit, "warnings_out": warnings_out, "out_path": out_path,
        "infer_decouples": infer_decouples, "infer_connectors": infer_connectors,
        "placer": placer, "refine": refine, "center_on_page": center_on_page,
        "emit_project": emit_project, "no_connect_nets": no_connect_nets,
        "clearance": clearance}
    if auto_placed is None:
        placement_report, circuit = _pcb_place(
            place_board=place_board, extra_constraints=extra_constraints, **place_kw)
    else:
        placement_report, circuit, place_board = place_stacked(
            _pcb_place, auto_placed, extra_constraints=extra_constraints, **place_kw)
    if pose_hold is not None and place_board and placement_report is not None:
        placement_report["held_explicit_pose"] = check_held_poses(
            pose_hold, circuit)

    net_entries, per_part_pad_nets = _pcb_net_tables(
        circuit=circuit
    )

    (board, outline_bbox, outline_polygon, eff_margin, board_edge_rect) = _pcb_outline(
        circuit=circuit, outline_margin_mm=outline_margin_mm, emit_outline=emit_outline
    )

    # SR-1899: a REQUESTED outline is emitted verbatim whatever the footprints do,
    # and KiCad DRC has no footprint-outside-the-board check — so compare them
    # here, on the poses about to be written, and say so in the result.
    outline_fit = None
    if board is not None and (board.size_mm is not None
                              or board.outline_polygon is not None):
        from .floorplan.verdict import by_shape
        from .outline_fit import (
            apply_placement_verdict,
            check_outline_fit,
            outline_fit_warnings,
            with_no_connect_nets,
        )
        from .stacked_guard import fail_plan
        shapes = by_shape(circuit)
        nets = with_no_connect_nets(circuit.nets, no_connect_nets)
        outline_fit = check_outline_fit(circuit.parts, outline_bbox, outline_polygon,
                                        [c.polygon for c in board.cutouts], shapes)
        if placement_report is not None:
            # The legalizer keeps every movable part inside a requested outline,
            # so parts that do not fit come back stacked, not off the board.
            # SR-1914: on a board THIS build placed, that is not ``ok``.
            apply_placement_verdict(outline_fit, placement_report.get("board_score"),
                                    circuit.parts, nets, shapes)
        if not as_given:
            fail_plan(outline_fit, circuit, nets, shapes, warnings_out, placement_report)
        warnings_out.extend(outline_fit_warnings(outline_fit))
    return _BoardPlan(circuit, warnings_out, skipped_parts, pin_pad_report, place_board,
                      placement_report, net_entries, per_part_pad_nets, board, outline_bbox,
                      outline_polygon, eff_margin, board_edge_rect, outline_fit)


# The ``build_pcb`` keywords :func:`_pcb_plan` reads; every other one (pours,
# stitching, fiducials, keep-outs, …) acts after the outline verdict is taken.
_PLAN_KEYWORDS = ("outline_margin_mm", "emit_outline", "place_board", "refine", "placer",
                  "infer_decouples", "infer_connectors", "center_on_page",
                  "extra_constraints", "silk_label_pins", "strict_footprints",
                  "emit_project", "no_connect_nets", "symbol_catalog")


@symbol_snapshot()
def plan_board(spec, out_path, *, clearance=None, **build_pcb_kwargs) -> _BoardPlan:
    """The :class:`_BoardPlan` :func:`build_pcb` would emit for these arguments,
    without writing anything (SR-3447, #370): the same parse, pin binding,
    placement and fit check (:func:`_pcb_plan`), stopped before the first
    emitted line. ``build_pcb_kwargs`` are :func:`build_pcb`'s own keywords —
    the ones that act after the plan are accepted and ignored, so a caller can
    pass the very dict it will emit the board with. ``clearance`` stands in for
    the ``.kicad_pro`` the board will be judged against when that file is not
    written yet."""
    plan_kw = {k: v for k, v in build_pcb_kwargs.items() if k in _PLAN_KEYWORDS}
    defaults = {"outline_margin_mm": _DEFAULT_OUTLINE_MARGIN_MM, "emit_outline": True,
                "place_board": None, "refine": False, "placer": None,
                "infer_decouples": None, "infer_connectors": None, "center_on_page": True,
                "extra_constraints": None, "silk_label_pins": None,
                "strict_footprints": True, "emit_project": True, "no_connect_nets": None,
                "symbol_catalog": None}
    return _pcb_plan(spec, out_path, clearance=clearance, **{**defaults, **plan_kw})


def board_outline_verdict(spec, out_path, *, clearance=None, **build_pcb_kwargs) -> dict | None:
    """SR-3447 — the ``outline_fit`` :func:`build_pcb` would return for these
    arguments, without writing anything (:func:`plan_board`). ``None`` when no
    outline was requested (nothing to judge)."""
    return plan_board(spec, out_path, clearance=clearance, **build_pcb_kwargs).outline_fit


def _wide_via_declined_warning(declined: list) -> str:
    """SR-3419 — name the wide-net vias ``build_pcb`` refused to place."""
    return f"wide-net vias: {len(declined)} via(s) not placed — {declined_vias_text(declined)}"


def _emit_bare_project(out, pro_path, circuit, result: dict, warnings_out: list) -> None:
    """Write the bare board's ``.kicad_pro`` (SR-1202) and file the net-class
    records on ``result``: SR-1895 floor clamps, SR-2565 fab scaling and pad
    conflicts, SR-2641 solved differential classes. Extracted from
    :func:`_pcb_result` (SR-2565)."""
    from silkrein.core.authoring import antenna_corners
    from silkrein.core.authoring.project_writer import build_pro
    from silkrein.core.netclass_patterns import exact_patterns

    from ..net_settings import _board_net_settings
    _clamps: list = []     # SR-1895: classes raised to the fab floor
    _scaling: list = []    # SR-2565: template classes scaled to the fab
    _diff: list = []       # SR-2641: differential classes solved to a target
    _overrides: list = []  # #685: pair classes a declared current replaced
    _ns = _board_net_settings(circuit, clamps_out=_clamps, scaling_out=_scaling,
                              diff_pairs_out=_diff, pair_overrides_out=_overrides)
    build_pro(
        pro_path,
        sheet_uuid=_BARE_BOARD_SHEET_UUID,
        project_name=out.stem,
        net_settings=exact_patterns(_ns, (n.name for n in circuit.nets)),
        text_variables=antenna_corners.text_variables(circuit.board),
    )
    result["project_path"] = str(pro_path)
    if _clamps:
        from silkrein.analysis.analysis.layout_rules_classes import netclass_clamp_warnings
        result["netclass_fab_clamps"] = _clamps
        warnings_out.extend(netclass_clamp_warnings(_clamps))
    from ..netclass_fit import netclass_fit_report, note_netclass_fit
    _fit: dict = {"warnings": []}
    note_netclass_fit(_fit, netclass_fit_report(circuit, _ns, _scaling, _diff, _overrides))
    warnings_out.extend(_fit.pop("warnings"))
    result.update(_fit)


def _pcb_result(
    *,
    out,
    circuit,
    emit_project,
    pour_skipped,
    stitch_report,
    silk_pin_label_count,
    fiducial_sites,
    fiducials,
    fiducial_report,
    outline_bbox,
    eff_margin,
    board,
    pour_power_planes,
    resolved_stackup,
    ci_report,
    switcher_keepout_areas,
    board_keepout_areas,
    warnings_out,
    skipped_parts,
    placement_report,
    outline_fit=None,
):
    """Assemble build_pcb's result dict: the paths and counts, then (only when non-empty) the pours
    skipped, silk labels, fiducials, outline, board, controlled-impedance report, keep-outs,
    warnings, skipped parts and placement report; emit the .kicad_pro when asked.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    result: dict = {
        "ok": True,
        "path": str(out),
        "part_count": len(circuit.parts),
        "net_count": len(circuit.nets),
        "bytes": out.stat().st_size,
    }

    # SR-1202: a bare ``.kicad_pcb`` carries no design rules of its own —
    # ``kicad-cli pcb drc`` resolves them from the same-stem ``.kicad_pro`` and
    # falls back SILENTLY to KiCad's built-in 0.2 mm clearance when there isn't
    # one, inventing violations against rules the board never declared. So the
    # emitter ships the project beside the board: a spec-built board is
    # self-describing, and DRC measures the spec's own rules.
    #
    # An existing ``.kicad_pro`` is never overwritten. ``build_project`` writes
    # its own schematic-aware one (and passes ``emit_project=False``), and a
    # user's hand edits to a project file are theirs to keep.
    pro_path = out.with_suffix(".kicad_pro")
    if emit_project and not pro_path.exists():
        _emit_bare_project(out, pro_path, circuit, result, warnings_out)
    if emit_project:
        # #100: a footprint's copper against its own NPTH pegs (own_npth_rule)
        from silkrein.core.authoring.own_npth_rule import merge_own_npth_rules
        own = merge_own_npth_rules(out)
        if own is not None:
            result["own_npth_rules"] = own
    if pour_skipped:
        result["pour_skipped"] = pour_skipped
    # SR-1796: what the stitch grid did — present exactly when stitching was asked
    # for, so a build that never requested it keeps the historical result shape.
    if stitch_report:
        result["stitching"] = stitch_report
    if silk_pin_label_count:
        result["silk_pin_labels"] = silk_pin_label_count
    if fiducial_sites or fiducials:
        # Reported whenever fiducials were ASKED for, even when none could be
        # placed — "you requested registration targets and got zero" has to be
        # visible in the result, not inferred from a missing key.
        # Full list, not just a count (SR-760 is young): the agent needs the
        # coordinates to reason about, and the pattern verdict is the whole
        # point of placing them.
        from silkrein.core.authoring.pcb import fiducials as _fid  # lazy: keeps the emitter flat
        globals_ = [f for f in fiducial_sites if f.kind == "global"]
        result["fiducials"] = {
            **fiducial_report,
            "count": len(fiducial_sites),
            "sites": [
                {"ref": f.ref, "at_mm": list(f.at_mm), "kind": f.kind,
                 "owner": f.owner, "copper_dia_mm": f.copper_dia_mm,
                 "mask_dia_mm": f.mask_dia_mm}
                for f in fiducial_sites
            ],
            "pattern": _fid.pattern_report([f.at_mm for f in globals_]),
        }
    if outline_bbox is not None:
        x1, y1, x2, y2 = outline_bbox
        result["outline_bbox_mm"] = {
            "min_x": round(x1 - eff_margin, 4),
            "min_y": round(y1 - eff_margin, 4),
            "max_x": round(x2 + eff_margin, 4),
            "max_y": round(y2 + eff_margin, 4),
        }
    if board is not None:
        # SR-92 session 2: the derived plane-assignment policy, inspectable by
        # the caller (which layers pours treat as GND / power / signal).
        # ``power_layers`` is the *designated slot* when ``pour_power_planes``
        # was requested; the emitted zones are still gated on a power net
        # actually existing in the circuit.
        result["plane_assignment"] = assign_planes(
            board.layers, want_power=pour_power_planes).to_dict()
        result["board_thickness_mm"] = round(
            sum(l.thickness_mm for l in resolved_stackup), 4)
        # SR-2553: which stackup that is — the fab's published entry by name
        # (with its source), the spec's own list, or the generic table.
        result["stackup"] = stackup_provenance(board)
        warnings_out.extend(stackup_warnings(result["stackup"]))     # #704
    if ci_report is not None:
        # Drop the StackupLayer objects (not JSON-friendly); keep the report.
        result["controlled_impedance"] = {
            k: v for k, v in ci_report.items() if k != "stackup"
        }
    if switcher_keepout_areas:
        result["switcher_keepout_areas"] = switcher_keepout_areas
    if board_keepout_areas:
        result["board_keepout_areas"] = board_keepout_areas
    # SR-337: surface placement warnings (silent-default density, etc.). Only when
    # present, so a warning-free build keeps the historical result shape.
    if warnings_out:
        result["warnings"] = warnings_out
    if emit_project:
        from silkrein.core.authoring.component_hole_rule import note_footprint_holes
        note_footprint_holes(out, board, result)     # #548, #832
    # SR-791: parts left off the board because their footprint isn't registered.
    # Only when non-empty ⇒ a catalog-complete build keeps the historical shape.
    if skipped_parts:
        result["skipped_parts"] = skipped_parts
    # SR-1326: the placer's own report, present exactly when the placer ran ⇒ a
    # hand-emission build keeps the historical result shape.
    if placement_report is not None:
        result["placement"] = placement_report
    # SR-1899: the requested-outline verdict. Present exactly when an outline was
    # requested; pads with no board under them make the build not-ok — and so
    # (SR-1914) do courtyard overlaps on a board this build placed.
    if outline_fit is not None:
        from .outline_fit import outline_fit_reason
        result["outline_fit"] = outline_fit
        result["outline_ok"] = outline_fit["ok"]
        if outline_fit["severity"] == "error":
            result["ok"] = False
            result["reason"] = outline_fit_reason(outline_fit)
    return result



def _pcb_footprint_lines(
    *,
    place_board,
    circuit,
    lines,
    per_part_pad_nets,
    silk_label_pins,
    board,
    fiducial_sites,
    warnings_out,
    switcher_keepouts,
    recipe_keepouts,
    inner_escape_nets,
) -> tuple:
    """The footprints (with the placed path's ref-des silk de-overlap), SR-336 per-pad net-name silk
    labels, mounting holes, SR-760 fiducials, and the board and switcher keep-out zones.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Ref-des silk de-overlap: a placement-derived manufacturability pass, so it
    # runs only on the placed path (``place_board``) — the hand-emission path is
    # byte-identical by construction. No-op when no designator collides (the
    # returned dict is empty), keeping every clean board — incl. every gold —
    # byte-identical.
    ref_offsets = _resolve_ref_silk_offsets(circuit.parts) if place_board else {}
    for part in circuit.parts:
        lines.append(_emit_footprint(part, per_part_pad_nets[part.ref],
                                     ref_at=ref_offsets.get(part.ref)))
    # SR-336 v1: per-pad net-name silk labels (opt-in via the build-level
    # ``silk_label_pins`` mode and/or a part's ``label_pins`` flag). Emitted as
    # board-level ``gr_text`` so the footprint blocks stay byte-identical; no
    # selected part ⇒ no blocks ⇒ byte-identical default output.
    silk_pin_labels: list = []      # each with the index of its block in ``lines``
    label_size = pin_label_size_mm(board)
    for part in circuit.parts:
        if not _silk_pin_label_selected(part, silk_label_pins):
            continue
        for label in pin_labels(part, per_part_pad_nets[part.ref], label_size):
            silk_pin_labels.append((len(lines), label))
            lines.append(label.block())
    if board is not None and board.mounting_holes:
        lines.extend(_emit_mounting_holes(board.mounting_holes))
        lines.extend(_emit_hole_keepout_zones(board.mounting_holes, board.layers))
    # SR-760: fiducials, after the mounting holes — both are synthetic
    # ``kicad_mcp:`` footprints that carry no net. No sites ⇒ no block ⇒ every
    # board that did not ask for fiducials stays byte-identical.
    if fiducial_sites:
        lines.extend(_emit_fiducials(fiducial_sites))
    # SR-496: declared copper keep-outs (antenna clearance and friends). The
    # matching .kicad_dru insideArea rules — which is what kicad-cli DRC
    # actually enforces — are written by the caller from ``board_keepout_areas``.
    board_keepout_areas: list[dict] = []
    if board is not None and board.keepouts:
        lines.extend(_emit_board_keepout_zones(board.keepouts, board.layers))
        warnings_out.extend(
            _keepout_orphaned_pad_warnings(circuit, board.keepouts))
        # SR-547 ask 1c: the corridors an ``allow_nets`` net may use to reach its
        # own pad inside the region. Needs pad geometry, so it is computed here
        # and carried on the area dict; the DSN export subtracts them from the
        # keep-out polygon it hands Freerouting. Absent key ⇒ nothing to allow.
        corridors = _keepout_allow_corridors(circuit, board.keepouts)
        board_keepout_areas = [
            {"name": ko.name, "rect_mm": list(ko.rect_mm),
             "allow_nets": list(ko.allow_nets),
             "tracks": ko.tracks, "vias": ko.vias, "pads": ko.pads,
             "copperpour": ko.copperpour, "footprints": ko.footprints,
             **({"allow_windows_mm": corridors[ko.name]}
                if corridors.get(ko.name) else {})}
            for ko in board.keepouts
        ]
    # Phase 16 Thread C: geometric switcher keep-out rule areas (opt-in). Needs
    # the placed positions (so pair with ``place_board``). Default-off ⇒ no zones.
    switcher_keepout_areas: list[dict] = []
    if switcher_keepouts:
        ko_zones, switcher_keepout_areas = _generate_switcher_keepout_zones(
            circuit, layers=tuple(_copper_layer_names(
                board.layers if board is not None else 2)),
            recipe_keepouts=recipe_keepouts, inner_escape_nets=inner_escape_nets)
        lines.extend(ko_zones)
    return (
        silk_pin_labels,
        board_keepout_areas,
        switcher_keepout_areas,
    )


def _stitch_style_kwargs(stitch_style, priority_refs, board) -> dict:
    """SR-1902 — the extra arguments a non-default stitch style needs. Empty for
    ``"grid"``, so that call is the one it always was."""
    if stitch_style == "grid":
        return {}
    from ..recipes.hot_loop_thermal import thermal_via_pitch_mm
    return {"style": stitch_style, "priority_refs": priority_refs,
            "via_pitch_mm": thermal_via_pitch_mm(
                board, via_size_mm=_STITCH_VIA_SIZE_MM,
                via_drill_mm=_STITCH_VIA_DRILL_MM)}


def _pour_copper_clearance(asked: float | None, board_mm: float, inset_mm: float,
                           warnings_out: list | None) -> float:
    """The clearance every pour zone is written with (#267): what was asked for, else
    the board's default. Says so in ``warnings_out`` where a caller could take the
    edge inset for it, or asked for less than KiCad will keep."""
    note = None
    if asked is None:
        if inset_mm != _DEFAULT_POUR_INSET_MM and inset_mm > board_mm:
            note = (f"pour_clearance_mm={inset_mm:g} insets the pours from the board edge "
                    f"only; they keep {board_mm:g} mm from other copper "
                    "(pour_copper_clearance_mm sets that gap)")
    elif asked < 0:
        msg = f"pour_copper_clearance_mm must be >= 0, got {asked:g}"
        raise ValueError(msg)
    elif asked < board_mm:
        note = (f"pour_copper_clearance_mm={asked:g} is below the board's {board_mm:g} mm "
                "default clearance; KiCad keeps the larger of the two")
    if note and warnings_out is not None:
        warnings_out.append(note)
    return board_mm if asked is None else float(asked)


def _pcb_pours(
    *,
    generate_pours,
    generate_stitching,
    pour_specs,
    outline_bbox,
    net_entries,
    eff_margin,
    board,
    pour_clearance_mm,
    circuit,
    lines,
    pour_thermal,
    pour_power_planes,
    pour_style,
    stitch_pitch_mm,
    wide_via_specs,
    stitch_style="grid",
    stitch_priority_refs=None,
    wide_via_declined=None,
    pour_copper_clearance_mm=None,
    warnings_out=None,
    fiducial_sites=None,
):
    """Phase 16 copper pours and via stitching (opt-in): the ground return plane, an inner power
    plane on four or more layers, recipe pour specs and the GND stitch-via grid, recording pours
    skipped for want of room.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Phase 16 B′.2/B′.3: copper pours + via stitching (opt-in; default-off ⇒
    # byte-identical "no zones"). Ground gets a return plane; a dominant power
    # rail gets an inner plane on ≥4-layer stacks. ``generate_stitching`` adds a
    # GND stitch-via grid and pours GND on every (non-power) copper layer so the
    # grid ties one multi-layer ground node. Inset from the (margin) outline.
    pour_skipped: list[dict] = []
    stitch_report: dict = {}
    if generate_stitching and outline_bbox is None:
        stitch_report.update(requested=True, vias=0,
                             reason="no board outline to lay a stitch grid in")
    if (generate_pours or generate_stitching or pour_specs) and outline_bbox is not None:
        name_to_id = {name: nid for nid, name in net_entries if name}
        edge_rect = (outline_bbox[0] - eff_margin, outline_bbox[1] - eff_margin,
                     outline_bbox[2] + eff_margin, outline_bbox[3] + eff_margin)
        pad_clr = 0.3
        if board is not None:
            from silkrein.core.authoring.board_spec import resolve_design_rules
            pad_clr = resolve_design_rules(board).default_clearance_mm or 0.3
        pour_clr = _pour_copper_clearance(pour_copper_clearance_mm, pad_clr, pour_clearance_mm,
                                          warnings_out)
        board_layers = board.layers if board is not None else 2
        # Phase 17 D5: an explicit per-net/per-layer pour list takes precedence
        # over the GND-plane + optional-power-plane strategy. Stitching (if on)
        # still emits its via grid alongside the explicit pours.
        if pour_specs:
            zlines, pour_skipped = _emit_pour_specs(
                name_to_id, edge_rect, pour_specs, layers=board_layers,
                clearance_mm=pour_clearance_mm, pad_clearance_mm=pour_clr,
                circuit=circuit)
            lines.extend(zlines)
        elif generate_pours or generate_stitching:
            lines.extend(_generate_pour_zones(
                circuit, name_to_id, edge_rect, layers=board_layers,
                clearance_mm=pour_clearance_mm, pad_clearance_mm=pour_clr,
                thermal=pour_thermal, power_planes=pour_power_planes,
                ground_all_layers=generate_stitching,
                style=pour_style or _DEFAULT_POUR_STYLE))
        # #264: no via-net check here. KiCad re-nets a via that touches another net's
        # STORED fill, and this board has outlines only, no fill and no track yet.
        if generate_stitching:
            # SR-1796: stitch only where a via joins two fills of the stitched net.
            # The pours are read back from what this build emitted (``lines``), not
            # from what was requested — a recipe plane stack loses the layers a
            # thinner board doesn't have, and the grid must follow what survived.
            stitch_report["requested"] = True
            lines.extend(_generate_stitch_vias(
                circuit, name_to_id, edge_rect, pitch_mm=stitch_pitch_mm,
                clearance_mm=pour_clearance_mm, keepout_mm=pad_clr,
                via_size_mm=_STITCH_VIA_SIZE_MM, via_drill_mm=_STITCH_VIA_DRILL_MM,
                keepouts=(board.keepouts if board is not None else None),
                mounting_holes=(board.mounting_holes if board is not None else None),
                emitted=lines, report_out=stitch_report, board=board,
                fiducials=fiducial_sites,
                **_stitch_style_kwargs(stitch_style, stitch_priority_refs, board)))
            dropped_layers = sorted({
                s["layer"] for s in pour_skipped
                if s.get("reason") == "layer-not-on-board" and s.get("layer")
                and s.get("net") == stitch_report.get("net")})
            if dropped_layers:
                stitch_report["pour_layers_not_on_board"] = dropped_layers
        # Phase 17 F2: bridge each inner-layer wide net's F.Cu + inner islands
        # with a via array in this same pass (default-off ⇒ no specs ⇒ no vias).
        if wide_via_specs:
            lines.extend(_emit_wide_net_vias(
                circuit, name_to_id, wide_via_specs, clearance_mm=pad_clr,
                declined=wide_via_declined, board=board))
    return pour_skipped, stitch_report


def _pcb_header_lines(
    *,
    thickness_str,
    layer_block,
    setup_block,
    net_entries,
    outline_polygon,
    outline_bbox,
    eff_margin,
    board=None,
):
    """Start the .kicad_pcb text: the header, general and paper blocks, the layer and setup blocks,
    the net table and the Edge.Cuts outline.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Emit the sections
    lines: list[str] = []
    lines.append("(kicad_pcb")
    lines.append(f"\t(version {KICAD_FORMAT_VERSION})")
    lines.append(f'\t(generator "{GENERATOR_NAME}")')
    lines.append(f'\t(generator_version "{GENERATOR_VERSION}")')
    lines.append(f"\t(general\n\t\t(thickness {thickness_str})\n\t\t(legacy_teardrops no)\n\t)")
    lines.append('\t(paper "A4")')
    lines.append(layer_block)
    lines.append(setup_block)
    for net_id, net_name in net_entries:
        lines.append(f'\t(net {net_id} "{_escape(net_name)}")')
    lines.extend(emit_board_edges(board, outline_polygon, outline_bbox, eff_margin))
    return lines


def _pcb_fiducials_and_stackup(
    *,
    board,
    fiducials,
    circuit,
    board_edge_rect,
    warnings_out,
) -> tuple:
    """SR-760 fiducial sites (declared, plus the auto-placed set when asked), then the layer table,
    setup block and board thickness from the stackup, solving trace widths (or, on request,
    dielectric heights) for controlled impedance.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # SR-760: fiducials. Declared ones ride on the BoardSpec; ``fiducials=True``
    # auto-places three asymmetric globals plus a local beside each fine-pitch
    # part. Resolved here — after centring — so no coordinate needs re-shifting.
    fiducial_sites: list = list(board.fiducials) if board is not None else []
    fiducial_report: dict = {}
    if fiducials:
        fiducial_sites, _fid_warn, fiducial_report = _resolve_fiducials(
            circuit, board, board_edge_rect)
        warnings_out.extend(_fid_warn)

    # Layer table / setup-with-stackup / board thickness from the config.
    # When controlled_impedance is set, each impedance_target's width (or, with
    # impedance_solve "height", the dielectric) is solved; the report rides on the result.
    ci_report: Optional[dict] = None
    if board is not None:
        if board.controlled_impedance and board.impedance_targets:
            ci_report = solve_impedance_stackup(board)
            resolved_stackup = ci_report["stackup"]
        else:
            resolved_stackup = resolve_stackup(board)
        layer_block = _emit_layers(board.layers)
        setup_block = _emit_setup_with_stackup(
            resolved_stackup,
            copper_finish=board.surface_finish,
            mask_thickness_mm=board.mask_thickness_mm,
            mask=resolve_mask(board),
        )
        thickness_str = f"{sum(l.thickness_mm for l in resolved_stackup):g}"
    else:
        # SR-1812: bound on this branch too so a stage can hand it back; every read is
        # under ``board is not None`` (asserted when this was added), so None is never seen.
        resolved_stackup = None
        layer_block = _LAYER_BLOCK
        setup_block = _SETUP_BLOCK
        thickness_str = "1.6"
    return (
        fiducial_sites,
        fiducial_report,
        ci_report,
        resolved_stackup,
        layer_block,
        setup_block,
        thickness_str,
    )


def _pcb_outline(
    *,
    circuit,
    outline_margin_mm,
    emit_outline,
) -> tuple:
    """The Edge.Cuts outline: an explicit polygon, then an explicit size, else the bbox around the
    parts plus the margin, or their courtyards where those reach further; and the real board-edge
    rectangle the zone code uses.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Phase 14a board config. When ``board`` is None every choice below
    # collapses to the historical 2-layer / bbox-outline / 1.6mm emission
    # (the references are arranged there too, #1153).
    board = circuit.board

    # Edge.Cuts outline. An explicit BoardSpec.outline_polygon wins, then
    # size_mm; otherwise the historical bbox-around-parts (+margin) path.
    # ``eff_margin`` is 0 for an explicit shape so the emitted outline matches
    # the requested geometry exactly. For a polygon the bbox is its AABB — the
    # coarse containment gate the placer / scorer use.
    outline_bbox: Optional[tuple[float, float, float, float]] = None
    outline_polygon: Optional[list[tuple[float, float]]] = None
    eff_margin = outline_margin_mm
    if board is not None and board.outline_polygon is not None:
        outline_polygon = [(float(x), float(y)) for x, y in board.outline_polygon]
        xs = [p[0] for p in outline_polygon]
        ys = [p[1] for p in outline_polygon]
        outline_bbox = (min(xs), min(ys), max(xs), max(ys))
        eff_margin = 0.0
    elif board is not None and board.size_mm is not None:
        ox, oy = board.origin_mm
        bw, bh = board.size_mm
        outline_bbox = (ox, oy, ox + bw, oy + bh)
        eff_margin = 0.0
    elif emit_outline and circuit.parts:
        outline_bbox = _fitted_bbox(circuit.parts, outline_margin_mm)

    # The real board edge (the pad-bbox path puts the cut ``eff_margin`` out
    # from the pads). Same arithmetic the zone code and ``outline_bbox_mm`` use.
    board_edge_rect: tuple[float, float, float, float] | None = None
    if outline_bbox is not None:
        board_edge_rect = (outline_bbox[0] - eff_margin, outline_bbox[1] - eff_margin,
                           outline_bbox[2] + eff_margin, outline_bbox[3] + eff_margin)
    return (
        board,
        outline_bbox,
        outline_polygon,
        eff_margin,
        board_edge_rect,
    )


def _pcb_net_tables(
    *,
    circuit,
) -> tuple:
    """The net tables: (ref, pad) to (net id, name) in spec order with net 0 the no-net sentinel,
    the net entries, and each footprint's own pad-to-net map.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Build (ref, pad) → (net_id, net_name) map. Net 0 is the "no net" sentinel.
    # Assign net IDs starting at 1 in spec order for determinism.
    pad_net: dict[tuple[str, str], tuple[int, str]] = {}
    net_entries: list[tuple[int, str]] = [(0, "")]
    for i, n in enumerate(circuit.nets, start=1):
        net_entries.append((i, n.name))
        for (ref, pad) in n.nodes:
            pad_net[(ref, pad)] = (i, n.name)

    # Group pads by part so each footprint gets its own dict
    parts_by_ref = {p.ref: p for p in circuit.parts}
    per_part_pad_nets: dict[str, dict[str, tuple[int, str]]] = {
        ref: {} for ref in parts_by_ref
    }
    for (ref, pad), entry in pad_net.items():
        per_part_pad_nets[ref][pad] = entry
    return net_entries, per_part_pad_nets


def placer_warnings(placement_report: dict) -> list[str]:
    """What the placer says of its own board: a far decoupler (SR-2564) and copper it
    could not bring in from the board's edge (#120), an edge too full for the
    connectors pinned to it (#1170) and a layout recipe it did without (#1169)."""
    from .placer_edge_guard import edge_warnings
    from .recipe_fallback import dropped_warnings
    full = (placement_report.get("edge_seats") or {}).get("message")
    return [*dropped_warnings(placement_report), *([full] if full else []),
            *far_warnings(placement_report), *edge_warnings(placement_report)]


def _facing_warnings(circuit, constraints, placement_report: dict) -> list[str]:
    """#1150, #1234: the terminal blocks on an edge whose wire side is not known."""
    from .terminal_facing import edge_facing_warnings
    return edge_facing_warnings(circuit, constraints, placement_report)


def far_warnings(placement_report: dict) -> list[str]:
    """The build warnings about capacitors: ``decouplers_far`` (SR-2564) and which chip
    one was given to when that was a guess, or could not be (#1011); and what a
    ``placement`` block asked for and did not get (#162)."""
    from .decap_distance import far_warning
    from .decap_supply import supply_warnings
    from .floorplan.from_circuit import brief_warnings
    msg = far_warning(placement_report.get("decouplers_far") or {},
                      placement_report.get("decoupler_far_bound_mm", 3.0))
    return [*([msg] if msg else []), *supply_warnings(placement_report),
            *brief_warnings(placement_report)]


def _hpwl_before_after(placement_report: dict, score) -> dict:
    """HPWL before/after. ``refine.seed_hpwl`` is the pre-refine length and
    ``score.hpwl`` the final one; with refine off there is no "before", and
    reporting the same number twice would read as "0 % improvement" rather
    than "not attempted". SR-2926: the refine ran without the caps placed under
    an array, so the improvement compares it with the final length over the
    same parts (``decouplers_under.hpwl_without_underside``)."""
    seed = placement_report.get("refine", {}).get("seed_hpwl")
    final = round(score.hpwl, 3)
    out = {"before": seed, "after": final}
    same = (placement_report.get("decouplers_under") or {}).get(
        "hpwl_without_underside", final)
    if seed:
        out["improvement_pct"] = round(100.0 * (seed - same) / seed, 1)
    return out


def _requested_outline(placement, board) -> tuple | None:
    """SR-1994: the outline the score was taken against, for the locked parts it found off the
    board: ``(rect, polygon, cutouts)``. ``None`` when the spec asks for none: only a requested
    one can be left."""
    if board is None or (board.size_mm is None and board.outline_polygon is None):
        return None
    return placement.outline_bbox, board.outline_polygon, [c.polygon for c in board.cutouts]


def _pcb_place(
    *,
    place_board,
    circuit,
    warnings_out,
    out_path,
    extra_constraints,
    infer_decouples,
    infer_connectors,
    placer,
    refine,
    center_on_page,
    emit_project=True,
    no_connect_nets=None,
    clearance=None,
) -> tuple:
    """Phase 14b placement (place_board): run the board placer with the density default, the saved
    and extra constraints and the placer config, report what it did (HPWL before and after),
    then centre the placed board on the page unless the outline or a locked part pins it.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # Phase 14b: generate a board floorplan (writes each part's pcb pose), so
    # the emitter places footprints sensibly instead of at schematic coords.
    # Default off ⇒ pcb poses stay None ⇒ byte-identical with pre-14b output.
    placement_report: dict | None = None
    if place_board:
        # SR-337 M2: don't place silently. When placement runs but no density
        # preference was given, say which default was chosen and how to set it.
        _prefs = getattr(circuit, "placement_prefs", None)
        _density_said = len(warnings_out)
        if circuit.placement is None and (_prefs is None or _prefs.density is None):
            warnings_out.append(
                "placement density not specified; using compact — set "
                "placement_prefs.density ('compact' or 'spaced') to choose "
                "(compact = smallest board; spaced = silkscreen room)")
        # Phase 16 A1: read the same ``{project}.constraints.json`` sidecar the
        # IPC mutation guard honours; coordinate-bearing entries become hard
        # placement anchors. Absent / empty ⇒ byte-identical to the
        # unconstrained placer.
        from silkrein.core.constraints import Constraints, constraints_path_for, load_constraints

        from . import clearance_rules as _clr
        from .default_placer import place_default
        from .stacked_guard import with_sidecar
        constraints = load_constraints(constraints_path_for(out_path))
        # Phase 17 D3: merge recipe-compiled placement anchors (relative-to-pin)
        # under the on-disk sidecar — a user-authored ``.constraints.json`` entry
        # wins over a recipe-derived one for the same ref. Absent ⇒ unchanged.
        if extra_constraints is not None and extra_constraints.fixed:
            merged = with_sidecar(circuit, extra_constraints.fixed, constraints.fixed)
            constraints = Constraints(version=constraints.version,
                                      path=constraints.path, fixed=merged)
        _has_locks = any(c.x_mm is not None and c.y_mm is not None
                         for c in constraints.fixed.values())
        # ``placer`` (Phase 15 slice 5) is the validated placement-strategy seam:
        # a full BoardPlacerConfig that governs global vs cascade, the adaptive
        # clearance, and the refine objective. When present it is authoritative
        # (the standalone ``refine`` shorthand is ignored — set it on the config).
        # ``placer=None`` is the default (#162); ``refine`` counts beside it and beside
        # the plain cascade asked for by name, which has no knob of its own set.
        # SR-1230: ``infer_decouples`` pins the netlist-derived decoupler pre-pass
        # on/off without the caller owning a full config (a "plain cascade"
        # baseline build passes False). ``None`` ⇒ the config's own default.
        # SR-1327: ``infer_connectors`` rides the same seam — a J-prefixed header
        # is arranged as a connector rather than packed into the interior. It is
        # a per-build arm (see ``place_best_by_rules(select_infer_connectors=)``)
        # because the corpus measurement is split: boards whose connector was
        # genuinely buried win (pwm555 12.42 -> 2.04 mm from the edge), while
        # boards whose connector was ALREADY edge-adjacent pay wirelength for an
        # unchanged gap (debug_header_updi3 +33 % HPWL, usb_c_breakout +36 %).
        # So the right arm is per board, not a global default.
        _overrides = {k: v for k, v in
                      (("infer_decouples", infer_decouples),
                       ("infer_connectors", infer_connectors))
                      if v is not None}
        if _overrides:
            from dataclasses import replace as _replace

            from .placer_types import CASCADE
            _cfg = placer if placer is not None else CASCADE
            if (placer is None or placer is CASCADE) and refine is not None:
                _cfg = _replace(_cfg, refine=refine)
            placer = _replace(_cfg, **_overrides)
        # SR-1326: keep the BoardPlacement, don't chain straight into apply_to.
        # Its ``report`` is the only record of what the placer actually DID —
        # which clusters it formed, which decouplers it snapped, what the
        # netlist-derived decouple pre-pass (SR-1230) inferred — and chaining
        # dropped it on the floor, so a caller of ``build_project`` could not
        # tell whether inference had fired at all.
        # SR-2031: pads of two nets closer than the board's clearance rule are a
        # KiCad ``clearance`` error; judge them at the rules DRC will use.
        _rules = (clearance if clearance is not None   # SR-3447: the pre-check's rules
                  else _clr.for_board(out_path, circuit, will_emit_project=emit_project))
        # #162: the floorplan by default, the cascade where that one is not for this board
        circuit, _placement, _told = place_default(
            circuit, config=placer, constraints=constraints, clearance=_rules,
            no_connect_nets=no_connect_nets, refine=refine, recipe=extra_constraints)
        placement_report = dict(_placement.report)
        if placement_report["placer"]["used"] == "floorplan":
            del warnings_out[_density_said:]      # it has no density to choose
        # SR-2564: a decoupler that landed far from its pin is a warning.
        warnings_out.extend([*_told, *placer_warnings(placement_report),
                             *_facing_warnings(circuit, constraints, placement_report)])
        # SR-1899: the placer's own tiered verdict (courtyard overlaps, off-board
        # parts, connector-off-edge) was computed and then dropped here.
        placement_report["board_score"] = _placement.score.to_dict()
        placement_report["hpwl"] = _hpwl_before_after(placement_report, _placement.score)
        # SR-3276: a pcb_at_mm / pcb_rotation_deg the placer did not keep is said.
        from .pose_override import note_overridden_poses
        note_overridden_poses(circuit.parts, _placement, placement_report, warnings_out)
        circuit = _placement.apply_to(circuit)
        # SR-1968: judged on the PLACED parts, so a ``locked_overlap`` the score
        # hoisted into its constraint tier is split into what KiCad reports
        # (drawn courtyards overlapping, pads shorting) and spacing margins.
        from .outline_fit import (
            label_placement_notes,
            placement_legality,
            with_no_connect_nets,
        )
        # SR-2448: judged against the nets the board will carry — a no-connect pad
        # a later parity sync names ``unconnected-(…)`` is a net to KiCad.
        _nets = with_no_connect_nets(circuit.nets, no_connect_nets)
        _outline = _requested_outline(_placement, getattr(circuit, "board", None))
        from .floorplan.verdict import by_shape
        from .placer_keepouts import emit_keepout_verdict
        _shapes = by_shape(circuit, _rules)
        _legal, _legal_warn = placement_legality(
            _placement.score, outline_requested=_outline is not None,
            parts=circuit.parts, nets=_nets, outline=_outline,
            locked_refs=_placement.report.get("locked_anchors") or (),
            clearance=_rules, shapes=_shapes)
        # #162: nor is it legal with a part the floorplan left off the board
        placement_report.update(
            _legal, legal=_legal["legal"] and not placement_report.get("off_board"))
        warnings_out.extend(_legal_warn)
        # SR-3528: a part left in a rule area that bars footprints is not legal,
        # whichever path placed it; the placer's refusal is a warning here. A
        # board-level such area is emitted where the spec put it and the placer
        # kept parts out of it there: a recentre (below) would move the parts and
        # not the area, so it pins the coordinates like an explicit outline.
        _area_pinned = emit_keepout_verdict(placement_report, circuit, warnings_out, _shapes)
        label_placement_notes(placement_report["board_score"], _placement.score,
                              circuit.parts, _nets, _outline, _rules, _shapes)
        # Centre the placer's floorplan on the sheet (default on) — the cascade
        # lands the board near the top-left origin, which plots badly. A rigid
        # translation preserves all relative geometry. Skip when the board
        # carries an explicit outline OR there are absolute placement locks: in
        # both cases the user pinned coordinates that a recentre would move.
        _b = circuit.board
        _explicit = _area_pinned or (_b is not None and (
            _b.size_mm is not None or _b.outline_polygon is not None))
        if center_on_page and not _explicit and not _has_locks:
            circuit = _center_on_page(circuit)
    return placement_report, circuit


def _pcb_drop_unregistered(
    *,
    circuit,
    strict_footprints,
) -> tuple:
    """SR-791: refuse (strict) or drop and report (non-strict) every part whose footprint is not
    registered, so every later pass sees a catalog-complete circuit; opens the user-facing
    warnings list.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    # SR-337: collect user-facing placement warnings so the tool's silent
    # choices become visible. Surfaced as ``result["warnings"]`` (only when
    # non-empty ⇒ byte-identical result shape when there's nothing to say).
    warnings_out: list[str] = []

    # SR-791: PCB emission is catalog-only, so a part whose footprint was never
    # registered has NO pads to emit. Decide that up front — before the placer,
    # the outline bbox or any other geometry pass touches the catalog — instead
    # of letting whichever subscript happens to run first die with a bare
    # ``KeyError('RVC0020A')`` halfway through the bundle. ``strict_footprints``
    # picks the policy, and (unlike the pre-SR-791 code) the non-strict caller is
    # actually honoured on this path rather than only on the schematic side.
    skipped_parts: list[dict] = []
    _unregistered = unregistered_footprint_parts(circuit.parts)
    if _unregistered:
        if strict_footprints:
            raise UnregisteredFootprintError(
                _unregistered, context="PCB emission",
                remedy=("Or pass strict_footprints=False to emit the board "
                        "without them — those parts are dropped from the PCB "
                        "and reported in the result's 'skipped_parts'."))
        # Non-strict: drop the parts (and their net nodes) so every downstream
        # pass sees a catalog-complete circuit. Loud, not silent — one warning
        # per part plus a structured ``skipped_parts`` entry, because a board
        # missing a part is a fact the caller must see.
        _drop = {ref for ref, _fp in _unregistered}
        for ref, fp in _unregistered:
            warnings_out.append(
                f"part {ref}: footprint {fp!r} is not registered — DROPPED from "
                f"the PCB (strict_footprints=False). The schematic still carries "
                f"it; the board does not. To place it, "
                f"{FOOTPRINT_REGISTRATION_HINT}")
            skipped_parts.append(
                {"ref": ref, "footprint": fp, "reason": "unregistered_footprint"})
        circuit = replace(
            circuit,
            parts=[p for p in circuit.parts if p.ref not in _drop],
            nets=[replace(n, nodes=[(r, pad) for (r, pad) in n.nodes
                                    if r not in _drop])
                  for n in circuit.nets],
        )
    return warnings_out, skipped_parts, circuit


def _pcb_load_circuit(
    *,
    silk_label_pins,
    spec,
    strict_footprints,
):
    """Check the silk-label mode, parse a dict spec into a CircuitSpec (honouring
    strict_footprints), and collapse SR-229 multi-unit groups to one footprint per ref.

    Extracted verbatim from ``build_pcb`` (SR-1812).
    """
    if silk_label_pins and silk_label_pins not in SILK_LABEL_PINS_ENUM:
        raise ValueError(
            f"silk_label_pins {silk_label_pins!r} not in "
            f"{sorted(SILK_LABEL_PINS_ENUM)} (or falsy to disable)"
        )
    if isinstance(spec, dict):
        circuit = parse_spec(spec, strict=strict_footprints)
    else:
        circuit = spec

    # SR-229 multi-unit instances: the schematic places one entry per unit, the
    # BOARD carries exactly one footprint per ref. Collapse each multi-unit
    # group to its canonical (lowest-unit) entry BEFORE any pcb-side pass runs
    # (placer, outline bbox, silk de-overlap, footprint emission), so all of
    # them see the one-footprint view. The per-pad net map below is keyed by
    # (ref, pad) and therefore already aggregates every unit's pins onto that
    # single footprint. No multi-unit refs ⇒ identity (byte-identical).
    if multi_unit_refs(circuit.parts):
        circuit = replace(circuit, parts=footprint_parts(circuit.parts))
    return circuit
