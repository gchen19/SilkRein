"""``build_project`` — the unified Phase 4 entry point: one JSON spec in, a
consistent ``.kicad_pro`` + ``.kicad_sch`` + ``.kicad_pcb`` bundle out.

Split out of ``authoring/__init__.py`` in SR-604 — moved verbatim; decomposed into
the stages of :mod:`.project_builder_options`, :mod:`.project_builder_recipes` and
:mod:`.project_builder_stages` in SR-1668.
"""
import copy
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING, Optional

from silkrein.authoring.authoring import build_budget as _build_budget
from silkrein.authoring.authoring.authored_split_gate import (
    authored_sheet_of,
    check_auto_split,
    gate_authored_splits,
)
from silkrein.authoring.authoring.board_keep import (
    guard_edited_board,
    note_dead_rules,
    settle_and_record,
)
from silkrein.authoring.authoring.board_verdict_first import (
    board_only_refusal,
    outline_error_first,
)
from silkrein.authoring.authoring.build_checks import BuildChecks, with_unread_sheets
from silkrein.authoring.authoring.caption_stage import settle_captions, with_captions
from silkrein.authoring.authoring.decoupling import paired
from silkrein.authoring.authoring.drawn_edits_report import reports_drawn_edits
from silkrein.authoring.authoring.flat_sheet_replaced import replaced_flat_sheet_warnings
from silkrein.authoring.authoring.flattened_sheets import mixed_sheet_warnings, seat_root_parts
from silkrein.authoring.authoring.ground_pour_default import resolve as resolve_ground_pour
from silkrein.authoring.authoring.ground_pour_default import with_default_pour_spec
from silkrein.authoring.authoring.length_class_note import length_class_warnings
from silkrein.authoring.authoring.project_builder_options import (
    _OPTION_NAMES,
    _BuildOptions,
    _parse_and_gate,
    _resolve_engine,
    _sheet_only_gate_warnings,
    _sheet_only_warnings_of,
)
from silkrein.authoring.authoring.project_builder_recipes import _compile_layout_recipes
from silkrein.authoring.authoring.project_builder_stages import (
    _board_only_result,
    _board_only_sheet_uuid,
    _emit_board,
    _emit_schematic_multi,
    _grade_antennas,
    _grade_board_only,
    _multi_sheet_result,
    _plan_sheets,
    _predict_identity,
    _project_rules,
    _renumber_package_pins,
    _scan_and_grade,
    _single_sheet_result,
    _unify_multi_unit_atoms,
    refusal_with_context,
    sheets_work_bound,
)
from silkrein.authoring.authoring.rule_sheet_stage import board_options, single_sheet
from silkrein.authoring.authoring.sch_pins_note import pins_refusal
from silkrein.authoring.authoring.schematic_overrides import with_schematic_overrides
from silkrein.authoring.authoring.sheet_layout import several_sheets, with_sheet_layout
from silkrein.authoring.authoring.support_pin_check import note_support_pins, with_support_pins
from silkrein.authoring.authoring.unread_sheets import noting_unread
from silkrein.core import build_status
from silkrein.core.authoring.board_record import board_writes
from silkrein.core.authoring.spec_keys import ignored_key_warnings
from silkrein.core.board_load_check import with_board_load
from silkrein.layout.authoring.pcb.default_placer import within_budget
from silkrein.layout.authoring.pcb_writer import CircuitSpec
from silkrein.parts.authoring.distributor_pn import number_warnings
from silkrein.parts.authoring.symbol_text import symbol_snapshot
from silkrein.schematic.authoring.sch.sheet_files import refuse_sheet_named_as_project
from silkrein.schematic.authoring.sch_gd.run_stats import unmeasured

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
    from silkrein.layout.authoring.pcb_writer import PourStyle


@symbol_snapshot()
@reports_drawn_edits                     # #494: the sheet edits a rebuild redrew
def build_project(
    spec: dict | CircuitSpec,
    out_dir: Path | str,
    *,
    project_name: str = "project",
    stock_library_root: Optional[Path | str] = None,
    preserve_edits: bool = True,
    extra_lib_symbols: Optional[dict[str, str]] = None,
    strict_footprints: bool = True,
    bare_sheet_local_net_names: bool = True,
    # ── SR-707: PER-ENGINE strictness. ``None`` = "caller did not choose" ───────
    # These four resolve AFTER the engine does (see resolve_strict_defaults):
    # sch_gd refuses by default on the families measured corpus-clean, legacy
    # stays report-only on all four. An explicit True/False from the caller
    # always wins, in BOTH directions. Passing False is still how you get the
    # old report-only behaviour on sch_gd.
    strict_wire_on_pin: bool | None = None,
    strict_visual_short: bool | None = None,
    strict_wire_on_body: bool | None = None,
    # SR-543: a net merge is the netlist being WRONG, not geometry being ugly.
    # It was report-only on BOTH engines because the guard's first run found the
    # legacy corpus not at zero: a 3-resistor divider whose VOUT and GND both
    # reach R3 emitted them bonded. That case was fixed in SR-581 (see
    # test_lock_incremental_power_drop_does_not_bond_nets, which now asserts 0),
    # and SR-707 re-measured the sch_gd corpus — see resolve_strict_defaults.
    # Legacy keeps the report-only default; its corpus is still not at zero.
    strict_net_merge: bool | None = None,
    strict_supply_pins: bool = True,    # #1187: a supply pin in no net, apart from the above
    # SR-749: unlike its strict_* siblings this defaults ON — see _isolation_gate.
    strict_isolation: bool = True,
    isolation_standard: str = "iec60601-1",
    place_board: bool | None = None,
    refine_board: bool = False,
    place_intent: bool = True,
    place_considerations: bool = False,
    refine_anneal: bool = False,
    refine_seed: int = 0,
    relocate_backside: bool = False,
    cluster_output_caps: bool = False,
    rank_wrap_overflow: bool = False,
    # SR-1404 — trial each hot-loop decoupler's orientation on the FINISHED board
    # and keep a rotation only when the enclosed commutation loop is strictly
    # better (area down, perimeter not up, pin->cap run within 1 %). Reachable
    # here and not only on BoardPlacerConfig because the recipe path builds its
    # own placer (the intent objective) and would otherwise discard a caller's:
    # a knob the recipe path cannot reach is not a feature (SR-1440). Costs
    # 1 + 3N placements for N eligible companions; default OFF is byte-identical.
    loop_orient_trial: bool = False,
    # SR-596 framing 1 — pick ONE rotation per CLUSTER (an IC-edge / side_hint
    # group) and re-place the board, keeping a rotation only when the board-wide
    # active-pad→pin gap strictly improves. Reachable here for the same reason
    # ``loop_orient_trial`` is: the recipe path builds its own placer and would
    # otherwise discard a caller's config (SR-1440). Costs 1 + 3C placements for C
    # clusters; default OFF is byte-identical.
    cluster_rotation: bool = False,
    strip_unreliable_side_hints: bool = False,
    route_feedback: bool = False,
    gate_escape: "bool | None" = None,
    placer: "BoardPlacerConfig | None" = None,
    placer_overrides: dict | None = None,
    infer_decouples: "bool | None" = None,
    infer_connectors: "bool | None" = None,
    center_on_page: bool = True,
    generate_pours: bool | None = None,
    pour_clearance_mm: float = 0.5,
    pour_copper_clearance_mm: float | None = None,
    pour_thermal: bool | None = None,
    pour_power_planes: bool = False,
    pour_style: "PourStyle | None" = None,
    generate_stitching: bool = False,
    stitch_pitch_mm: float = 5.0,
    stitch_style: str = "grid",
    crosstalk_rules: bool = False,
    crosstalk_k_target: float = 0.1,
    crosstalk_model: str = "ipc",
    crosstalk_extrapolate: bool = False,
    switcher_keepouts: bool = False,
    length_match: bool = False,
    bus_groups: Optional[dict] = None,
    layout_recipes: "Optional[list]" = None,
    layout_recipes_hard: bool = False,
    use_library_recipes: bool = False,
    wide_net_vias: bool = False,
    return_vias: bool | None = None,
    sense_vias: bool = False,
    via_in_pad_fanout: str = "",
    hdi_via_escape: bool = False,
    engine: str = "auto",
    auto_split: bool | str = True,
    thermal_via_field: bool = False,
    hot_loop_wiring: bool = False,
    pin_escape_stubs: bool = False,
    wide_net_escapes: bool = False,
    inner_links: bool = False,
    signal_taxonomy: bool = False,
    silk_ladder: bool = False,
    silk_label_pins: "str | None" = None,
    fiducials: bool = False,
    lever_budget_seconds: float | None = None,
    sch_gd_levers: dict | None = None,
    single_sheet_global_labels: bool | str = "one",
    reuse_schematic: bool | str = False,
    # SR-1728: False = BOARD-ONLY — the .kicad_pro + .kicad_pcb (+ .kicad_dru) on
    # the spec's rules, no schematic, no lock, no engine. See _BuildOptions.
    schematic: bool = True,
    # SR-1637: four-side IC symbols for strip-placeholder ICs; OPT-IN (None = spec key, else off).
    synth_ic_symbols: bool | None = None,
    # #251: an edited board is backed up and warned about, not silently replaced.
    on_board_edited: str = "backup",
    # #498: a wall-clock budget; None (the default) is no budget. See ``build_budget``.
    build_budget_seconds: float | None = None,
    # Move the finished sheet's Reference / Value texts to a tidy free place.
    place_captions: bool = True,
    # #498: a FIRST build writes the board and project files before the schematic search.
    board_first: bool = False,
    # #366: "auto" | "rule" | "search", the engine of a single sheet. See ``sheet_layout``.
    sheet_layout: str = "auto",
) -> dict:
    """Emit ``{out_dir}/{project_name}.kicad_pro`` + ``.kicad_sch`` + ``.kicad_pcb``
    (``schematic=False``: the project file and the board only, SR-1728).

    The Phase 4 entry point, as the pipeline it is (SR-1668): resolve the engine and the
    gates, parse, compile the layout recipes, settle the project rules, plan the sheets,
    emit the schematic (one sheet or a hierarchy), then the ONE board tail, the lethal
    scans, the isolation verdict and the antenna verdict (SR-1715), and assemble the result.
    The stages live in
    :mod:`.project_builder_options`, :mod:`.project_builder_recipes` and
    :mod:`.project_builder_stages`; every keyword — what it does, its default, the issue
    that added it — is documented on :class:`~.project_builder_options._BuildOptions`,
    which mirrors this signature exactly.
    """
    opts = _BuildOptions(**{k: v for k, v in locals().items() if k in _OPTION_NAMES})
    scope = _build_budget.BudgetScope(_build_budget.check(opts.build_budget_seconds))
    checks = BuildChecks(spec, opts.extra_lib_symbols)        # #366: the spec as given
    with unmeasured() as skipped, within_budget(scope.seconds):
        result = _build(opts, spec, out_dir, scope)
    return _build_budget.stamp(scope, checks.add(result, skipped))


def _build(opts: _BuildOptions, spec, out_dir, scope: "_build_budget.BudgetScope") -> dict:
    """:func:`build_project`'s pipeline, under ``scope``'s budget (#498)."""
    synth_ic_symbols = opts.synth_ic_symbols
    if synth_ic_symbols is not None and isinstance(spec, dict):
        # SR-1637: the caller's choice travels IN the spec — every sheet reads it
        # there, and it is not a lever override (selection still runs).
        spec = {**spec, "synth_ic_symbols": bool(synth_ic_symbols)}
    # SR-1862: a netlist-style spec lists a multi-unit IC once. Rewrite it to the
    # per-unit form the gate below would otherwise only describe, before anything
    # reads the spec, so the schematic, the board and the reuse hash agree on it.
    from silkrein.authoring.authoring.multi_unit_gate import (
        expand_single_entry_multi_unit,
    )
    spec, multi_unit_warnings = expand_single_entry_multi_unit(spec, opts.extra_lib_symbols)
    spec, pair_warnings = paired(spec, opts.extra_lib_symbols)     # #1305: for sheet and board
    opts, strict_defaults, lever_budget_warnings, spec_dict_for_gd = _resolve_engine(opts, spec)
    lever_budget_warnings = multi_unit_warnings + pair_warnings + lever_budget_warnings
    opts, circuit, iso_topology, iso_ruleset = _parse_and_gate(opts, spec)
    lever_budget_warnings = (lever_budget_warnings + _sheet_only_gate_warnings(opts, circuit)
                             + number_warnings(spec, circuit.parts)    # #470
                             + ignored_key_warnings(spec)              # #684
                             + length_class_warnings(circuit, length_match=opts.length_match,
                                                     bus_groups=opts.bus_groups))   # #688
    opts, pour_decision = resolve_ground_pour(opts, circuit, iso_topology)   # #163
    opts, recipes = _compile_layout_recipes(opts, circuit)
    recipes = with_default_pour_spec(opts, recipes, pour_decision)
    rules = _project_rules(opts, out_dir, circuit, iso_ruleset, recipes.width_overrides)
    split_mode = check_auto_split(opts.auto_split)
    # SR-2460: the author's own partition, read before the planner rewrites it.
    unified = _unify_multi_unit_atoms(circuit)[0]
    authored = authored_sheet_of(seat_root_parts(unified, opts.project_name).parts)
    circuit, hierarchical, auto_split_info = _plan_sheets(opts, circuit, rules.board_cfg)
    if hierarchical and opts.schematic:                       # #1335: both before any file
        for sheets in (authored or {}, {p.ref: p.sheet for p in circuit.parts}):
            refuse_sheet_named_as_project(sheets, opts.project_name)
        if opts.preserve_edits:
            lever_budget_warnings = (lever_budget_warnings
                                     + replaced_flat_sheet_warnings(rules.sch_path))
    # #251: before ANY file of the bundle is written (the schematic included).
    kept = guard_edited_board(opts.on_board_edited, rules.pcb_path, rules.pro_path)

    if not opts.schematic:
        return _board_only_build(opts, spec, circuit, rules, recipes, iso_topology, iso_ruleset,
                                 auto_split_info, lever_budget_warnings, spec_dict_for_gd, kept)
    # SR-3447: an outline the placement cannot fit is said BEFORE the schematic search.
    if outline_error_first(opts, circuit, rules, recipes, _predict_identity) is not None:
        early = board_only_refusal(_board_only_build(
            replace(opts, schematic=False), spec, copy.deepcopy(circuit), rules,
            copy.deepcopy(recipes), iso_topology, iso_ruleset, copy.deepcopy(auto_split_info),
            lever_budget_warnings, spec_dict_for_gd, kept))
        if early is not None:
            return early
    # #498: the board and project files go to disk before the search (``board_first``).
    _build_budget.write_board_first(
        scope, _board_only_build, opts, spec, circuit, rules, recipes, iso_topology,
        iso_ruleset, auto_split_info, lever_budget_warnings, spec_dict_for_gd, kept)
    if opts.place_captions:
        scope.captions = _build_budget.caption_seconds(scope.seconds, len(circuit.parts))
    # #767: parts with no sheet beside named ones: say where they are drawn.
    lever_budget_warnings = lever_budget_warnings + mixed_sheet_warnings(
        unified.parts, opts.project_name)
    build_status.enter("schematic")
    with _build_budget.search_deadline(scope), _build_budget.naming_files_left(scope, rules):
        return _emit_all(scope, opts, spec, circuit, rules, recipes, iso_topology, iso_ruleset,
                         auto_split_info, lever_budget_warnings, spec_dict_for_gd, kept,
                         hierarchical, authored, split_mode, strict_defaults)


def _emit_all(scope, opts, spec, circuit, rules, recipes, iso_topology, iso_ruleset,
              auto_split_info, lever_budget_warnings, spec_dict_for_gd, kept,
              hierarchical, authored, split_mode, strict_defaults) -> dict:
    """The schematic (one sheet or a hierarchy), the ONE board tail, the scans and the
    result — everything after the board-first write (#498 split this out of
    :func:`build_project`, unchanged)."""
    if hierarchical:
        # SR-2460: an authored sheet the planner split ships split only if sch_gd's own
        # drawing of it whole crowds its labels (``authored_split_gate``).
        circuit, auto_split_info = gate_authored_splits(
            circuit, auto_split_info, authored, mode=split_mode, records=rules.out,
            emit_whole=lambda c, d: _emit_schematic_multi(opts, c, spec_dict_for_gd, d))
        with board_writes(rules.pcb_path, kept):     # it writes the .kicad_pro too, for ERC
            multi_result = _emit_schematic_multi(opts, circuit, spec_dict_for_gd, rules.out)
        sheet_uuid = multi_result["root_uuid"]
        sub_sheets = [(sub["instance_uuid"], sub["name"]) for sub in multi_result["sub_sheets"]]
        sheets = [multi_result["root_path"], *(s["path"] for s in multi_result["sub_sheets"])]
        pkg_pins, partition_circ = _renumber_package_pins(sheets, circuit)        # SR-2282
        captions = settle_captions(opts, sheets, scope.caption_seconds_left)
        support = note_support_pins(opts, sheets, circuit)     # #743, clear of the captions
        board = _emit_kept_board(kept, opts, circuit, rules, recipes, iso_ruleset, sheet_uuid,
                                 sub_sheets)
        try:
            with noting_unread(sheets) as unread:
                lethal, iso_report = _scan_and_grade(
                    opts, rules.out, iso_topology, iso_ruleset, rules.iso_superseded,
                    board.dru_path, board.pro_result["path"],
                    circuit=partition_circ, root_sch=multi_result["root_path"],
                    net_names=board.net_names)
        except ValueError as exc:               # SR-2570: name what the build left
            raise refusal_with_context(
                pins_refusal(exc, circuit), sheets_work_bound(multi_result),
                _files_left(board, sch=multi_result["root_path"], sub_sheets=[
                    s["path"] for s in multi_result["sub_sheets"]])) from exc.__cause__
        antenna = _grade_antennas(spec, board.pcb_result["path"])
        return with_sheet_layout(with_schematic_overrides(spec_dict_for_gd, _finished(  # #403
            board, _with_scan_notes(unread, pkg_pins, with_captions(
                captions, with_support_pins(support, _multi_sheet_result(
            opts, circuit=circuit, out=rules.out, sheet_uuid=sheet_uuid,
            strict_defaults=strict_defaults, iso_report=iso_report, multi_result=multi_result,
            board=board, lethal=lethal, recipe_report=recipes.report,
            auto_split_info=auto_split_info, lever_budget_warnings=lever_budget_warnings,
            objective_warnings=recipes.objective_warnings, antenna=antenna)))))),
            several_sheets(opts, len(sub_sheets)))

    sheet = single_sheet(opts, circuit, spec, spec_dict_for_gd, rules.sch_path, scope)
    opts, sch_result, reuse = sheet.opts, sheet.sch_result, sheet.reuse       # #366
    sheet_uuid = sch_result["sheet_uuid"]
    reused = bool(reuse and reuse["schematic_reused"])
    support = note_support_pins(opts, [sch_result["path"]], circuit, reused=reused)     # #743
    board = _emit_kept_board(kept, opts, circuit, rules, recipes, iso_ruleset, sheet_uuid, None)
    try:
        with noting_unread([sch_result["path"]]) as unread:
            lethal, iso_report = _scan_and_grade(
                opts, rules.out, iso_topology, iso_ruleset, rules.iso_superseded,
                board.dru_path, board.pro_result["path"],
                circuit=sheet.partition_circuit, root_sch=sch_result["path"],
                sch_result=sch_result,
                schematic_reused=reused, net_names=board.net_names)
    except ValueError as exc:                   # SR-2570: name what the build left
        raise refusal_with_context(
            pins_refusal(exc, circuit), sch_result.get("work_bound"),
            _files_left(board, sch=sch_result["path"],
                        lock=sch_result["lock_path"])) from exc.__cause__
    antenna = _grade_antennas(spec, board.pcb_result["path"])   # SR-1715: on both paths now
    result = with_support_pins(support, _single_sheet_result(
        opts, circuit=circuit, out=rules.out, sheet_uuid=sheet_uuid,
        strict_defaults=strict_defaults, iso_report=iso_report, sch_result=sch_result,
        reuse=reuse, board=board, lethal=lethal, recipe_report=recipes.report,
        auto_split_info=auto_split_info, lever_budget_warnings=lever_budget_warnings,
        objective_warnings=recipes.objective_warnings, antenna=antenna))
    result = _with_scan_notes(unread, sheet.pkg_pins, with_captions(sheet.captions, result))
    return with_sheet_layout(with_schematic_overrides(               # #403
        spec_dict_for_gd, _finished(board, result)), sheet.block)


def _board_only_build(opts, spec, circuit, rules, recipes, iso_topology, iso_ruleset,
                      auto_split_info, lever_budget_warnings, spec_dict_for_gd,
                      kept=()) -> dict:
    """SR-1728: board-only. The sheet planner still ran — it is what re-attaches the board
    config and rebuilds the circuit the board tail sees, so the board is byte-identical to
    a full build's. The project file's root sheet UUID is the one a schematic would have
    carried (derived from the project name), so it is byte-identical too; a hierarchy is
    not written, so the project file lists only the root. SR-3447: also the build an
    outline that cannot fit gets, before any schematic is drawn."""
    sheet_uuid = _board_only_sheet_uuid(opts)
    opts = board_options(opts, rules.sch_path)                                # #366
    board = _emit_kept_board(kept, opts, circuit, rules, recipes, iso_ruleset, sheet_uuid, None,
                             spec_dict=spec_dict_for_gd)
    iso_report = _grade_board_only(
        opts, iso_topology, iso_ruleset, rules.iso_superseded,
        board.dru_path, board.pro_result["path"])
    antenna = _grade_antennas(spec, board.pcb_result["path"])   # SR-1715: reads the board
    return _finished(board, _board_only_result(
        opts, circuit=circuit, out=rules.out, sheet_uuid=sheet_uuid,
        iso_report=iso_report, board=board, recipe_report=recipes.report,
        auto_split_info=auto_split_info,
        lever_budget_warnings=lever_budget_warnings + _sheet_only_warnings_of(auto_split_info),
        objective_warnings=recipes.objective_warnings, antenna=antenna))


def _emit_kept_board(kept, opts, circuit, rules, *args, **kwargs):
    """The board tail (``_emit_board``), then #251's record of what it left: the hashes
    of the board files, and the backups of the hand-edited ones ``kept`` named — run
    here, before the scans, so a refused build records the bundle it left on disk too."""
    build_status.enter("board")
    with board_writes(rules.pcb_path, kept):    # a build that stops in here is known by it
        board = _emit_board(opts, circuit, rules, *args, **kwargs)
        build_status.enter("checks")
        settle_and_record(list(kept), board.pcb_result, rules.pcb_path, rules.pro_path,
                          board.dru_path, names=opts.engine == "rule",          # #366
                          dru_rules=board.dru_rules)
        note_dead_rules(board.pcb_result, rules.pcb_path)                      # #1246
    return board


def _finished(board, result: dict) -> dict:
    """Where every build ends: the SR-3262 strap report, then KiCad's own verdict on
    whether it can load the board that was written (SR-3512, ``board_load``). #251: the
    hand-edited board files this build backed up (or overwrote), as ``board_preserved``."""
    if board.pcb_result.get("board_preserved"):
        result["board_preserved"] = board.pcb_result["board_preserved"]
    if board.pcb_result.get("decoupling"):       # #1305: to copy into the spec as ``decouples``
        result["decoupling"] = board.pcb_result["decoupling"]
    return with_board_load(_with_flag_straps(board, result), board.pcb_result.get("path"))


def _with_flag_straps(board, result: dict) -> dict:
    """SR-3262: name the ``bidirectional`` pins tied to a net the emitter flags (absent
    when none). ``downgraded`` says the project's ``erc.pin_map`` clears their
    ``pin_to_pin`` warning against the PWR_FLAG; false means a pin in ``part_driven``
    sits on a net a part drives, and KiCad's default matrix was kept."""
    straps = board.pro_result.get("erc_flag_straps")
    if straps:
        result["erc_flag_straps"] = straps
    return result


def _with_scan_notes(unread: list, report: dict | None, result: dict) -> dict:
    """The sheets the scans could not read (``scans_unchecked``), and SR-2282's
    :func:`_with_package_pins` ``report``."""
    return _with_package_pins(report, with_unread_sheets(result, unread))


def _with_package_pins(report: dict | None, result: dict) -> dict:
    """SR-2282: name the symbols the sheet renumbered onto their pads (absent when none)."""
    if report:
        result["package_pin_numbers"] = report
    return result


def _files_left(board, *, sch, lock=None, sub_sheets=()) -> dict:
    """SR-2570: the files a refused build left on disk, keyed as ``result["files"]`` is.

    The emit-block scans run after the whole bundle is written, so a refusal leaves a
    project file, a sheet (or a hierarchy) and a board behind. A path that is not on
    disk (no lock under ``preserve_edits=False``, no ``.kicad_dru``) is ``None``."""
    def _on_disk(path):
        return str(path) if path and Path(path).is_file() else None
    files = {"pro": _on_disk(board.pro_result["path"]), "sch": _on_disk(sch),
             "pcb": _on_disk(board.pcb_result["path"]), "lock": _on_disk(lock),
             "dru": _on_disk(board.dru_path)}
    if sub_sheets:
        files["sub_sheets"] = [p for p in map(_on_disk, sub_sheets) if p]
    return files
