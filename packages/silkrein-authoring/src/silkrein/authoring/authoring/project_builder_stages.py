"""Stages 4-8 of ``build_project`` (SR-1668): the project rules, the sheet plan, the two
schematic emits, ONE board tail, the lethal scans and the two result shapes.

Order: :func:`_project_rules` → :func:`_plan_sheets` → :func:`_emit_schematic_multi` |
:func:`_emit_schematic_single` → :func:`_emit_board` (shared by both paths) →
:func:`_scan_and_grade` → :func:`_multi_sheet_result` | :func:`_single_sheet_result`.
The options value comes from :mod:`.project_builder_options`, the recipe plan from
:mod:`.project_builder_recipes`.
"""
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import TYPE_CHECKING

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.
# SR-604: these moved out of this module's own body into sibling modules; the
# call sites below are unchanged.
from silkrein.authoring.authoring import declared_clusters as _dc
from silkrein.authoring.authoring.build_warnings import (
    _backend_availability_warnings,
    _controlled_impedance_warnings,
    _pin_pad_agreement_warnings,
)
from silkrein.authoring.authoring.decoupling import pairs_used
from silkrein.authoring.authoring.emit_scans import (
    EmitBlockRefusal,
    _scan_lethal_other,
    _scan_lethal_wire_on_body,
    _scan_lethal_wire_on_pin,
    _scan_net_merge,
    _scan_netlist_partition,
    _scan_stacked_symbols,
    _scan_visual_shorts,
    _scan_wires_across_flags,
    stacked_symbol_warnings,
)
from silkrein.authoring.authoring.flattened_sheets import seat_root_parts
from silkrein.authoring.authoring.ground_pour_default import note_ground_pour
from silkrein.authoring.authoring.keepout_open_stage import note_open_keepouts
from silkrein.authoring.authoring.recipe_stamps import (
    _mark_hdi_report,
    _maybe_route_feedback,
    _maybe_silk_ladder,
    _note_unrealized_gnd_stitch,
    _stamp_recipe_gate_escapes,
    _stamp_recipe_hot_loop,
    _stamp_recipe_inner_links,
    _stamp_recipe_pin_escape_stubs,
    _stamp_recipe_return_vias,
    _stamp_recipe_sense_vias,
    _stamp_recipe_thermal_field,
    _stamp_recipe_via_in_pad_fanout,
    _stamp_recipe_wide_net_escapes,
    _stamp_recipe_wide_net_vias,
    _strip_orphan_gnd_vias,
    note_unplaced_copper,
)
from silkrein.authoring.authoring.stackup_decision import (
    note_stackup_decision,
    project_text_variables,
)
from silkrein.core.authoring.component_hole_rule import note_component_holes
from silkrein.core.authoring.dru_build_rules import rules_left, write_build_rules
from silkrein.core.authoring.netlist_partition import (
    names_not_checked,
    net_name_warnings,
    partition_warnings,
    with_net_names,
    with_nodes_without_pad,
)
from silkrein.core.authoring.pad_hole_rule import note_pad_holes
from silkrein.core.authoring.pcb.cluster_spec import board_subsystems_restored
from silkrein.core.authoring.via_hole_rule import via_hole_clearance_mm
from silkrein.core.netclass_patterns import exact_patterns
from silkrein.layout.authoring import pcb_writer
from silkrein.layout.authoring.declared_net_rules import declared_net_warnings, needs_dru
from silkrein.layout.authoring.net_settings import (
    _board_net_settings,
    _routing_dru_blocks,
    length_class_netclass_patch,
)
from silkrein.layout.authoring.netclass_fit import (
    hoist_netclass_reports,
    netclass_fit_report,
    note_netclass_fit,
)
from silkrein.layout.authoring.pcb.auto_net_follow import followed_rules
from silkrein.layout.authoring.pcb.bga_escape_build import hoist_bga_escape, note_bga_escape
from silkrein.layout.authoring.pcb_writer import (
    CircuitSpec,
    build_pcb,
)
from silkrein.schematic.authoring.sch import sheet_reuse
from silkrein.schematic.authoring.sch.hierarchy import (
    build_multi_sheet_project,
    sheet_local_nets_to_promote,
    sheet_local_promotion_mode,
)
from silkrein.schematic.authoring.sch.partition import (
    partition_subsystems_to_sheets,
)
from silkrein.schematic.authoring.sch.plain_crossing import set_plain_aside
from silkrein.schematic.authoring.sch.pwr_flag_pin_map import build_pro_with_flag_straps
from silkrein.schematic.authoring.sch_writer import build_sch

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass
from silkrein.authoring.authoring import reuse_pose
from silkrein.authoring.authoring.board_verdict_first import board_pcb_kwargs
from silkrein.authoring.authoring.project_builder_options import (
    _BuildOptions,
    _multi_sheet_multi_unit_gate,
)
from silkrein.authoring.authoring.project_builder_recipes import _RecipePlan
from silkrein.authoring.authoring.rf_antennas_block import (
    _AntennaGrade,
    _grade_antennas,  # noqa: F401 — stage 7b, re-exported with its siblings
)
from silkrein.authoring.authoring.sch_pins_note import note_schematic_pins
from silkrein.authoring.authoring.sheet_split_policy import apply_sheet_policies
from silkrein.authoring.authoring.spec_pose_note import (
    merged_lock_yield,
    note_lock_nudged,
    note_spec_pose_change,
)


def _hoist_outline_fit(result: dict, pcb_result: dict) -> None:
    """SR-1899 — carry ``build_pcb``'s requested-outline verdict to the top of the
    project result: ``outline_fit`` / ``outline_ok``, and ``ok: False`` + a
    ``reason`` when pads were emitted off the board. (The warnings already ride
    in ``pcb_result["warnings"]``.) No requested outline ⇒ nothing is added. #901:
    ``features_on_board`` too, on a board with fiducials or mounting holes, and
    ``silk_references`` unless the spec leaves them to the library (#1153)."""
    for key in ("features_on_board", "silk_references"):
        if key in pcb_result:
            result[key] = pcb_result[key]
    fit = pcb_result.get("outline_fit")
    if fit is None:
        return
    result["outline_fit"] = fit
    result["outline_ok"] = pcb_result.get("outline_ok", fit["ok"])
    if not pcb_result.get("ok", True):
        result["ok"] = False
        result["reason"] = pcb_result.get("reason", "")


def _hoist_stackup(result: dict, pcb_result: dict) -> None:
    """SR-2553 — carry ``build_pcb``'s board thickness and stackup provenance
    (``source: explicit | fab_catalog | generic``, the catalog entry's name
    and citation, ``order_note``) to the project result. They were only ever
    on the ``build_pcb`` result, so a ``build_project`` caller could not tell
    which stackup it had been given. No ``board`` block ⇒ nothing is added.
    SR-3112: ``layer_count`` too, when ``layers`` was unset and 2 cannot serve it."""
    for key in ("board_thickness_mm", "stackup", "layer_count", "ground_pour",
                "fab_profile_resolved"):    # #499
        if key in pcb_result:
            result[key] = pcb_result[key]


def _crosstalk_report_warnings(report: dict) -> list:
    """SR-590 — hoist the crosstalk spacing report's warnings into the one
    ``result["warnings"]`` list a caller reads.

    Empty on the default path by construction: the ``"ipc"`` model never
    degrades and has no measured envelope to leave, so its report carries no
    warnings at all. Anything here is a model fallback (calibrated on a
    stripline layer) or the SR-590 envelope refusal.
    """
    return list((report or {}).get("warnings") or ())


def _isolation_report(topology, ruleset, superseded, *, dru_path, pro_path,
                      strict_isolation: bool, standard: str,
                      board_names: dict | None = None) -> dict:
    """Assemble the ``build_project`` result's ``isolation`` block (SR-749/SR-750).

    Carries the Layer-2 verdict AND the Layer-3 derivation AND the proof that
    the derivation reached the emitted files. That last part is
    :func:`~.isolation_rules.verify_isolation_emitted`, which reads the
    ``.kicad_dru`` and ``.kicad_pro`` back OFF DISK: deriving spacing rules and
    then dropping them before emit is the SR-544 defect class this epic exists
    to prevent, and it is only catchable by checking the artifact, not the
    intent that produced it. It raises rather than reporting a warning —
    a bundle whose safety rules silently went missing must not ship.
    """
    from silkrein.layout.authoring.isolation_rules import verify_isolation_emitted

    report = {
        "checked": bool(topology.get("checked")),
        "ok": bool(topology.get("ok", True)),
        "strict": strict_isolation,
        "standard": standard,
        "topology": topology,
    }
    if not topology.get("checked"):
        report["derived"] = None
        report["emitted"] = {
            "verified": False,
            "reason": "no isolation domains declared in the spec"}
        return report
    report["derived"] = ruleset.as_dict()
    report["superseded_netclass_assignments"] = list(superseded)
    report["emitted"] = verify_isolation_emitted(
        ruleset, dru_path=dru_path, pro_path=pro_path, board_names=board_names)
    return report


def _reused_sch_result(sch_path: Path, circuit, project_name: str) -> dict:
    """SR-1231: the ``build_sch``-shaped result for a schematic left untouched on
    disk. The sheet uuid is read from the file (not re-derived), the lock is the
    one beside it, every part counts as preserved, nothing was placed."""
    import re as _re

    from silkrein.schematic.authoring.lockfile import lock_path_for as _lock_path_for
    head = sch_path.read_text()[:4096]
    m = _re.search(r'\(kicad_sch[\s\S]*?\(uuid "?([0-9a-fA-F-]{36})"?\)', head)
    from silkrein.schematic.authoring.sch_writer import _sheet_uuid_for
    sheet_uuid = m.group(1) if m else _sheet_uuid_for(project_name)
    return {
        "path": str(sch_path), "lock_path": str(_lock_path_for(sch_path)),
        "sheet_uuid": sheet_uuid,
        "part_count": len(circuit.parts), "net_count": len(circuit.nets),
        "preserved_refs": sorted(p.ref for p in circuit.parts), "placed_refs": [],
    }


@dataclass(frozen=True)
class _ProjectRules:
    """Where the bundle goes and the rules its ``.kicad_pro`` carries (SR-1668 stage 4):
    the three output paths, the Default net class (plus the isolation net classes, SR-750),
    the board config held for re-attachment after the sheet passes rebuild the circuit,
    and the DRC ``rules`` block (fab floors, SR-1256; HDI relaxations on top)."""
    out: Path
    sch_path: Path
    pcb_path: Path
    pro_path: Path
    board_net_settings: object
    iso_superseded: object
    netclass_clamps: list
    board_cfg: object
    design_rules: object
    # SR-2565: template classes scaled to the fab, and (class, part) pad conflicts
    netclass_fit: dict | None = None


def _project_rules(opts: _BuildOptions, out_dir, circuit, iso_ruleset,
                   width_overrides) -> _ProjectRules:
    """Stage 4a — create the output directory and settle everything the project file
    needs. ``width_overrides`` is the recipe plan's; ``iso_ruleset`` the parse stage's."""
    hdi_via_escape = opts.hdi_via_escape
    project_name = opts.project_name
    signal_taxonomy = opts.signal_taxonomy
    _iso_ruleset = iso_ruleset
    recipe_width_overrides = width_overrides
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    sch_path = out / f"{project_name}.kicad_sch"
    pcb_path = out / f"{project_name}.kicad_pcb"
    pro_path = out / f"{project_name}.kicad_pro"

    # Phase 14a: a BoardSpec drives the Default net class (track/clearance/via)
    # in the emitted .kicad_pro. ``None`` when no board config and no declared net
    # current (#685) ⇒ no ``net_settings`` key ⇒ byte-identical .kicad_pro.
    _netclass_clamps: list = []      # SR-1895: what the fab-floor clamp raised
    _netclass_scaling: list = []     # SR-2565: what followed the fab's Default
    _diff_pairs: list = []           # SR-2641: differential classes solved to a target
    _pair_overrides: list = []       # #685: pair classes a declared current replaced
    board_net_settings = _board_net_settings(
        circuit, width_overrides=recipe_width_overrides,
        signal_taxonomy=signal_taxonomy, clamps_out=_netclass_clamps,
        scaling_out=_netclass_scaling, diff_pairs_out=_diff_pairs,
        pair_overrides_out=_pair_overrides)
    # SR-750: realize isolation-domain membership as NET CLASSES so the
    # ``.kicad_dru`` ``A.NetClass``/``B.NetClass`` conditions have something
    # stable to bind to. This is the half that makes the derived spacing
    # reach the DRC gate — rules without classes are inert text. A
    # domain-declaring spec with NO BoardSpec gets a net_settings block built
    # from scratch here; a spec with no domains is untouched (including
    # ``None`` in ⇒ ``None`` out ⇒ no ``net_settings`` key at all).
    from silkrein.layout.authoring.isolation_rules import isolation_netclass_patch
    board_net_settings, _iso_superseded = isolation_netclass_patch(
        board_net_settings, _iso_ruleset)
    # SR-1799: the schematic's netclass flags name these classes; ERC needs them declared.
    board_net_settings = length_class_netclass_patch(board_net_settings, circuit)
    _netclass_fit = netclass_fit_report(circuit, board_net_settings, _netclass_scaling,
                                        _diff_pairs, _pair_overrides)
    _netclass_fit["current_warnings"] += declared_net_warnings(circuit, board_net_settings)  # #702
    # The partition / sheet-planning passes below rebuild the CircuitSpec from
    # scratch and don't carry the board field; hold onto it for re-attachment
    # so build_pcb still sees the requested layers / stackup / outline.
    _board_cfg = circuit.board
    # HDI/microvia DRC constraints for the .kicad_pro: only when the caller opted
    # into the microvia via-in-pad escape AND the board's fab profile is HDI-capable.
    # Otherwise None ⇒ no ``rules`` block ⇒ standard board's .kicad_pro byte-identical.
    _hdi_design_rules = None
    if hdi_via_escape and _board_cfg is not None:
        try:
            from silkrein.core.authoring.board_spec import hdi_design_rules as _hdi_rules
            _hdi_design_rules = _hdi_rules(_board_cfg)
        except Exception:
            _hdi_design_rules = None
    # SR-1256: every board's .kicad_pro carries its fab floors as DRC ``rules``
    # (they used to be written only on the HDI path, so DRC judged a JLC board
    # against KiCad's built-ins — SR-1255's 0.118 mm hole-to-hole was a warning).
    # The HDI relaxations override the floors they name.
    if _board_cfg is not None:
        try:
            from silkrein.core.authoring.board_spec import board_design_rules as _base_rules
            _hdi_design_rules = {**_base_rules(_board_cfg), **(_hdi_design_rules or {})}
        except Exception:
            pass
    return _ProjectRules(out=out, sch_path=sch_path, pcb_path=pcb_path, pro_path=pro_path,
                         board_net_settings=board_net_settings, iso_superseded=_iso_superseded,
                         netclass_clamps=_netclass_clamps,
                         board_cfg=_board_cfg, design_rules=_hdi_design_rules,
                         netclass_fit=_netclass_fit)


def _auto_split_dry_run_warning(reason: str, orig: str, new_list: list) -> str:
    """The warning for a sheet the planner WOULD have split but did not (SR-338's dry run)."""
    return (
        f"auto-split skipped ({reason}) but sheet {orig!r} overflows its paper "
        f"budget — the shelf-pack fit test would split it into {new_list}; "
        f"emitting on the author's sheet anyway (expect a dense sheet; the "
        f"paper-size chooser may escalate where the placement path supports "
        f"cluster-dim-aware paper)."
    )


def _auto_split_pages(planned_circuit, split_report: dict) -> list[dict]:
    """SR-2407: one row per page the planner's result names — ``{sheet, from, part_count,
    refs}`` — so a 1-part page is visible without rendering, and ``from`` says which
    authored sheet a page was carved out of. On a dry run (``applied: False``) these are
    the pages the planner WOULD have emitted; the build's actual pages are the author's
    sheets. ``_flat`` is the unsplit flat sheet."""
    by_sheet: dict = {}
    for p in planned_circuit.parts:
        by_sheet.setdefault(p.sheet, []).append(p.ref)
    pages = []
    for orig, new_names in split_report.items():
        for name in new_names:
            refs = sorted(by_sheet.get(None if name == "_flat" else name, []))
            pages.append({"sheet": name, "from": orig, "part_count": len(refs), "refs": refs})
    return pages


def _auto_split_telemetry(split_report: dict, skip_reason: str | None) -> list[str]:
    """Telemetry for the auto-split decision: surface it on stderr so the operator
    sees when a sheet was split — or would have been split but wasn't (a dry run,
    SR-338 / SR-2407). Returns the dry-run warnings for ``auto_split["warnings"]``."""
    import sys as _sys
    warnings: list[str] = []
    for _orig, _new_list in split_report.items():
        if len(_new_list) > 1 or (len(_new_list) == 1 and _new_list[0] != _orig):
            if skip_reason is None:
                print(f"[auto-split] sheet {_orig!r} -> {_new_list}", file=_sys.stderr)
            else:
                _msg = _auto_split_dry_run_warning(skip_reason, _orig, _new_list)
                warnings.append(_msg)
                print(f"[auto-split] WARNING: {_msg}", file=_sys.stderr)
    return warnings


def _plan_sheets(opts: _BuildOptions, circuit, board_cfg) -> tuple[CircuitSpec, bool, dict]:
    """Stage 4b — the subsystem partitioner (4c-3a), the real-estate auto-split planner,
    and the hierarchy decision. Returns ``(circuit, hierarchical, auto_split_info)``; the
    circuit comes back with the board config re-attached. Raises ``NotImplementedError``
    for a multi-unit ref whose units span sheets on a multi-sheet design (SR-2433; the
    SR-229 v1 blanket refusal of every hierarchy with a multi-unit part is gone). An
    authored multi-sheet partition is split WITHIN each authored sheet here
    (``auto_split=False`` keeps it); ``authored_split_gate`` then decides per sheet
    whether those pages ship (SR-2460)."""
    auto_split = opts.auto_split
    extra_lib_symbols = opts.extra_lib_symbols
    stock_library_root = opts.stock_library_root
    _board_cfg = board_cfg
    # SR-229 / SR-2433 multi-unit instances: a ref placing several units must keep
    # all of them on ONE sheet (the alias placement model in build_sch is
    # single-sheet). The units are unified into one atom here — a unit with no
    # ``sheet`` inherits its siblings', every unit takes the ref's subsystem —
    # so the partitioner and the planner below move the ref whole; a ref whose
    # units DECLARE different sheets is the one shape refused (see the gate).
    _declared_clusters = circuit.clusters                      # #365
    _placement, _prefs, _pairs = circuit.placement, circuit.placement_prefs, circuit.decoupling
    circuit, _mu_conflicts = _unify_multi_unit_atoms(circuit)
    circuit = seat_root_parts(circuit, opts.project_name)      # #767: a mixed spec
    # Phase 4c-3a: if every part is missing ``sheet`` but ``subsystem`` is
    # populated, run the partitioner first — it groups by subsystem and
    # picks per-sheet assignments per pack-threshold rules. Specs that
    # already have ``sheet`` set on every part keep their author intent.
    distinct_subsystems = {p.subsystem for p in circuit.parts}
    distinct_subsystems.discard(None)
    parts_lack_sheet = all(p.sheet is None for p in circuit.parts)
    # SR-338: explicit author intent — every part declares the SAME non-None
    # ``sheet`` in the spec. ``parse_spec`` maps a missing / null ``"sheet"``
    # key to ``None``, so a non-None value here is always author-written;
    # {None} (flat spec) or mixed sheets do NOT count as explicit-single.
    # Such a spec is never auto-split ("author intent wins", matching
    # partition_subsystems_to_sheets' documented contract).
    _author_sheets = {p.sheet for p in circuit.parts}
    _author_explicit_single_sheet = bool(circuit.parts) and (
        len(_author_sheets) == 1 and None not in _author_sheets)
    if auto_split and parts_lack_sheet and len(distinct_subsystems) >= 2:
        circuit = partition_subsystems_to_sheets(circuit)

    # Auto-split: real-estate-aware sheet planner runs unconditionally
    # AFTER the part-count partitioner. For each existing sheet, compute
    # the total cluster real-estate budget against the chosen paper-size
    # capacity. Overflowing sheets get split into N sub-sheets at the
    # cluster boundary (whole clusters move, never half-clusters), with
    # the bond-weight greedy partitioner keeping highly-connected
    # cluster pairs together when possible. See
    # sch/cluster_sheet_planner.py docstring + the
    # project_2node_router_and_label_escape_20260519 memory.
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog as _SymbolCatalog
    from silkrein.schematic.authoring.sch.cluster_sheet_planner import plan_sheet_assignments
    from silkrein.schematic.authoring.sch.placement import _compute_half_extents
    _plan_catalog = _SymbolCatalog(
        stock_library_root=stock_library_root, preloaded=extra_lib_symbols,
    )
    _plan_parts_by_ref = {p.ref: p for p in circuit.parts}
    # SR-338 opt-out precedence: caller knob > explicit author intent. ``None``
    # ⇒ the planner's rewrite applies. (The SR-229 v1 multi-unit skip is gone,
    # SR-2433: the planner keys its rewrite by ref, and the units were unified
    # above, so a multi-unit ref moves as one atom.)
    _auto_split_skip_reason = None
    if not auto_split:
        _auto_split_skip_reason = "auto_split=False"
    elif _author_explicit_single_sheet:
        _auto_split_skip_reason = "author_explicit_single_sheet"
    _plan_half_extents = _compute_half_extents(
        sorted(_plan_parts_by_ref), _plan_parts_by_ref, _plan_catalog,
    )
    _planned_circuit, _split_report = plan_sheet_assignments(
        circuit, _plan_half_extents, catalog=_plan_catalog,
    )
    _authored_circuit = circuit
    if _auto_split_skip_reason is None:
        circuit = _planned_circuit
    # else: dry-run only — keep the author's sheet layout; the report is
    # used below to warn when the shelf-pack says the sheet overflows.
    # Re-attach the board config dropped by the rebuild passes above.
    if circuit.board is None and _board_cfg is not None:
        from dataclasses import replace as _dc_replace
        circuit = _dc_replace(circuit, board=_board_cfg)
    _auto_split_warnings = _auto_split_telemetry(_split_report, _auto_split_skip_reason)
    _auto_split_info = {
        "applied": _auto_split_skip_reason is None,
        "skipped_reason": _auto_split_skip_reason,
        "split_report": {k: list(v) for k, v in _split_report.items()},
        # SR-2407: per-page part counts (the would-be pages on a dry run).
        "pages": _auto_split_pages(_planned_circuit, _split_report),
        "warnings": _auto_split_warnings,
    }
    circuit, _auto_split_info = apply_sheet_policies(           # #364: per-sheet ``split``
        _authored_circuit, _planned_circuit, circuit, _auto_split_info, auto_split)

    # Phase 4b-3: if any part declares ``sheet=...``, route through the
    # hierarchical emitter. A spec where every part has ``sheet=None`` (or
    # where every part shares the same sheet) stays on the single-sheet path
    # so pre-4b-3 specs emit byte-identical output.
    distinct_sheets = {p.sheet for p in circuit.parts}
    hierarchical = len(distinct_sheets) > 1 and None not in distinct_sheets

    # SR-2433: judged on the AUTHOR's sheets, not the planned ones — the planner's
    # ref-keyed rewrite would quietly park a split ref's units on one sheet and
    # the design could even come out flat; the author still wrote a multi-sheet
    # spec that puts one part on two sheets. (A mixed one stays flat: ``flattened_sheets``.)
    if _mu_conflicts and None not in _author_sheets:
        _multi_sheet_multi_unit_gate(opts, _mu_conflicts, _auto_split_warnings)
    circuit = _dc.keep_declared_clusters(circuit, _declared_clusters)  # #365: planners drop it
    circuit = replace(circuit, decoupling=_pairs)                      # #1305: and the pairs
    if _placement is not None:             # #162: and the placement block, with what it reads
        circuit = replace(circuit, placement=_placement, placement_prefs=_prefs)
    return circuit, hierarchical, _auto_split_info


def _unify_multi_unit_atoms(circuit) -> tuple[CircuitSpec, dict[str, list[str]]]:
    """SR-2433 — ``(circuit, conflicts)``: the circuit with every multi-unit ref's units
    on one ``sheet`` / ``subsystem`` (a unit that declared none inherits), and
    ``{ref: sheets}`` for the refs whose units DECLARE different sheets. The conflicts
    are read off the author's declaration, before the planners can paper over them;
    a flat or single-unit circuit comes back as the same object with ``{}``."""
    from silkrein.schematic.authoring.sch.multi_unit_sheets import (
        multi_unit_sheet_conflicts,
        unify_multi_unit_sheets,
    )
    if not pcb_writer.multi_unit_refs(circuit.parts):
        return circuit, {}
    return unify_multi_unit_sheets(circuit), multi_unit_sheet_conflicts(circuit.parts)


def _emit_schematic_multi(opts: _BuildOptions, circuit, spec_dict_for_gd, out: Path) -> dict:
    """Stage 5a — the hierarchical schematic: root sheet + one sub-sheet per ``sheet``,
    through ``build_multi_sheet_project`` (sch_gd routes THROUGH it since SR-706)."""
    project_name = opts.project_name
    engine = opts.engine
    stock_library_root = opts.stock_library_root
    preserve_edits = opts.preserve_edits
    extra_lib_symbols = opts.extra_lib_symbols
    bare_sheet_local_net_names = opts.bare_sheet_local_net_names
    lever_budget_seconds = opts.lever_budget_seconds
    sch_gd_levers = opts.sch_gd_levers
    with sheet_reuse.policy_of(opts):                                            # SR-3275
        multi_result = build_multi_sheet_project(
            circuit, out,
            project_name=project_name,
            # SR-706: sch_gd now routes THROUGH the hierarchy path, one sub-sheet at
            # a time, keeping the root sheet / port / flag-election machinery. The
            # dict spec goes along because run_on_spec reads _lib_symbols off it.
            engine=engine,
            spec_dict=spec_dict_for_gd,
            stock_library_root=stock_library_root,
            preserve_edits=preserve_edits,
            extra_lib_symbols=extra_lib_symbols,
            bare_sheet_local_net_names=bare_sheet_local_net_names,
            # SR-708: per-sheet budget (each sub-sheet is its own sch_gd run
            # with its own size gate). None ⇒ byte-identical.
            lever_budget_seconds=lever_budget_seconds,
            sch_gd_levers=sch_gd_levers,
            # SR-2434: the promotion mode is per sheet — the sub-sheets take the knob
            # the single sheet takes (default ``"one"``, SR-1797).
            single_sheet_global_labels=opts.single_sheet_global_labels,
        )
    # SR-3272: the root sheet now stands where a single-sheet build's schematic stood, and
    # that build's lock is still beside it. Re-stamp it, or ``reuse_schematic`` with the
    # earlier spec keeps this hierarchy as that spec's schematic. No-op with no lock.
    from silkrein.schematic.authoring import lockfile as _lf
    _lf.stamp_netlist_hash(_lf.lock_path_for(out / f"{project_name}.kicad_sch"),
                           _lf.netlist_hash_for(circuit))
    return multi_result


def _reuse_decision(opts: _BuildOptions, spec, circuit, sch_path: Path, *,
                    pinned=None) -> tuple[str, dict | None]:
    """Stage 5b-i — SR-1231: fingerprint the netlist and decide whether the schematic already
    on disk was built from it. Returns ``(netlist_hash, reuse)``; ``reuse`` is ``None`` unless
    ``reuse_schematic`` was asked for. ``pinned``: see :func:`.reuse_pose.verdict`."""
    reuse_schematic = opts.reuse_schematic
    from silkrein.schematic.authoring.lockfile import lock_path_for as _lock_path_for
    from silkrein.schematic.authoring.lockfile import netlist_hash_for as _netlist_hash_for
    from silkrein.schematic.authoring.lockfile import read_netlist_hash as _read_netlist_hash
    _net_hash = _netlist_hash_for(spec, circuit)
    _reuse: dict | None = None
    if reuse_schematic is True:              # "search" (SR-3275) is not a reuse
        _lp = _lock_path_for(sch_path)
        _have = _read_netlist_hash(_lp)
        if not sch_path.is_file():
            _reuse = {"schematic_reused": False, "reason": "no schematic in out_dir yet"}
        elif not _lp.is_file():                  # SR-3272: say which of the two it is
            _reuse = {"schematic_reused": False,
                      "reason": "no lock beside the schematic (preserve_edits=False writes "
                                "none), so nothing says which netlist it was built from"}
        elif _have is None:
            _reuse = {"schematic_reused": False,
                      "reason": "lock carries no netlist_hash (written by an older build)"}
        elif _have != _net_hash:
            _reuse = {"schematic_reused": False,
                      "reason": "netlist changed since the schematic was emitted"}
        else:
            _reuse = reuse_pose.verdict(_lp, spec, circuit, pinned=pinned,       # SR-3311
                                        asked=opts.sheet_layout)
    return _net_hash, _reuse


def _emit_schematic_single(opts: _BuildOptions, circuit, spec, spec_dict_for_gd,
                           sch_path: Path, decided=None) -> tuple[dict, dict | None]:
    """Stage 5b — the single sheet: the SR-1231 reuse decision, the SR-1277 bare-name promotion,
    then ``build_sch`` (sch_gd, the one engine since SR-1732) or the schematic left on disk, and the
    netlist-hash stamp on the lock. Returns ``(sch_result, reuse)``; ``reuse`` is ``None``
    unless ``reuse_schematic`` was asked for. ``decided``: the reuse decision, when the caller
    took it already."""
    bare_sheet_local_net_names = opts.bare_sheet_local_net_names
    single_sheet_global_labels = opts.single_sheet_global_labels
    stock_library_root = opts.stock_library_root
    preserve_edits = opts.preserve_edits
    extra_lib_symbols = opts.extra_lib_symbols
    lever_budget_seconds = opts.lever_budget_seconds
    sch_gd_levers = opts.sch_gd_levers
    project_name = opts.project_name
    _net_hash, _reuse = decided or _reuse_decision(opts, spec, circuit, sch_path)
    # SR-1277 / SR-1797: bare net names on the SINGLE sheet. SR-545 promotes sheet-local nets
    # to ``global_label`` so KiCad names them bare and the schematic agrees with the PCB,
    # but it was gated on ``len(sheet_names) > 1``; a single-sheet build shipped a project
    # that disagreed with itself (``/VIN`` vs ``VIN``, ``Net-(U1-SW)`` vs ``SW``).
    #
    # ``"one"`` (default since SR-1797): ONE global label per net, picked by the scorer on
    # the emitted file — ``sch/one_global_label.py`` has the rule and the measurement.
    # ``True`` / ``"all"`` is SR-1277's original: EVERY label of the net, sized with its
    # chevron by the solver (SR-1293). It costs the sheet — on 21 builds it made the lex
    # worse on 17 and added LETHALs on 8 — and is kept for a sheet that wants every
    # label to look the same. ``False`` leaves the names disagreeing.
    # Same rule, same helper, same exclusions in both modes (power nets, explicit
    # ``net_style``, and the SR-588 one-pin no-connect carve-out).
    # #159: ``"follow"`` draws no flag (the board takes the sheet's names instead).
    _flags = sheet_local_promotion_mode(single_sheet_global_labels)
    _promote = None
    if bare_sheet_local_net_names and _flags:
        _promote = dict.fromkeys(
            sheet_local_nets_to_promote(circuit, use_trace_solver=False),
            "bidirectional") or None
    _one = _flags == "one"
    _single_sheet_globals = None if _one else _promote

    if _reuse and _reuse["schematic_reused"]:
        sch_result = _reused_sch_result(sch_path, circuit, project_name)
    else:
        # Emit the single sheet through the sch_gd judgment pipeline. Pass the
        # ORIGINAL dict spec (run_on_spec re-places from it; the partition / sheet-
        # planning passes above are single-sheet no-ops here). The .pro / .pcb sides
        # below are unchanged. stock_library_root must be None (preloaded-only).
        with sheet_reuse.policy_of(opts):                                        # SR-3275
            sch_result = build_sch(
                spec_dict_for_gd, sch_path,
                engine="sch_gd",
                stock_library_root=stock_library_root,
                preserve_edits=preserve_edits,
                extra_lib_symbols=extra_lib_symbols,
                # SR-708: the ONLY production route into budgeted lever selection.
                lever_budget_seconds=lever_budget_seconds,
                # SR-1155: and the route to PINNING one the search cannot afford.
                sch_gd_levers=sch_gd_levers,
                # SR-1277: bare net names on the single sheet, so the emitted
                # schematic and PCB agree about what each net is called.
                global_nets=_single_sheet_globals,
                one_global_nets=_promote if _one else None,
            )
    # SR-1231: fingerprint the netlist the schematic on disk was built from. SR-3272: on the
    # lock that is ON DISK, not only one this build wrote — ``preserve_edits=False``
    # writes none, and a lock left by an earlier build would go on naming the netlist
    # of the sheet just replaced, which ``reuse_schematic`` then takes at its word.
    from silkrein.schematic.authoring.lockfile import lock_path_for as _lock_path_for
    reuse_pose.stamp(_lock_path_for(sch_path), _net_hash, spec, circuit)  # no-op with no lock
    return sch_result, _reuse


def _renumber_package_pins(sheet_paths, circuit, *, reused: bool = False):
    """SR-2282 — after layout, before the board tail reads the sheet: give each
    letter-pin discrete (``Device:Q_NMOS`` G/S/D on a SOT-23) a ``lib_symbols`` copy
    numbered like its pads, by the rule ``build_pcb`` binds the board with (see
    :mod:`.sch.package_pin_numbers`). Returns ``(report | None, circuit the
    partition check compares with)``. A sheet REUSED from disk is the user's file
    and is never rewritten."""
    from silkrein.schematic.authoring.sch.package_pin_numbers import (
        partition_circuit,
        renumber_package_pins,
    )
    if reused:
        return None, circuit
    report = renumber_package_pins(sheet_paths, circuit)
    return report, partition_circuit(circuit, report)


@dataclass(frozen=True)
class _BoardResult:
    """What the board tail produced (SR-1668 stage 6): the ``.kicad_pro`` and ``.kicad_pcb``
    results, the routing DRU path (``None`` when no rule asked for one) and the SR-590
    crosstalk report the DRU emitter filled in. ``net_names`` (SR-1974) is the schematic's
    net names against the board's, pad by pad — the name half of ``netlist_partition``."""
    pro_result: dict
    pcb_result: dict
    dru_path: object
    xtalk_report: dict
    net_names: dict | None = None
    dru_rules: list[str] = field(default_factory=list)     # #798: ours, as the file has them


def _stamp_recipes(opts: _BuildOptions, circuit, pcb_path: Path, recipes: _RecipePlan,
                   pcb_result: dict) -> None:
    """Stage 6b — after the board exists: route feedback, then every strategic recipe stamp
    in its measured order (each DRC-filtered against everything stamped before it), the
    gate escape, the silk ladder LAST, and the HDI note. Appends to ``recipes.report``."""
    route_feedback = opts.route_feedback
    place_board = opts.place_board
    via_in_pad_fanout = opts.via_in_pad_fanout
    gate_escape = opts.gate_escape
    silk_ladder = opts.silk_ladder
    recipe_wide_via_bounds = recipes.wide_via_bounds
    recipe_return_bounds = recipes.return_bounds
    recipe_sense_bounds = recipes.sense_bounds
    recipe_vip_fanout_bounds = recipes.vip_fanout_bounds
    recipe_thermal_bounds = recipes.thermal_bounds
    recipe_inner_link_bounds = recipes.inner_link_bounds
    recipe_hot_loop_bounds = recipes.hot_loop_bounds
    recipe_stub_bounds = recipes.stub_bounds
    recipe_wide_escape_bounds = recipes.wide_escape_bounds
    recipe_report = recipes.report
    _maybe_route_feedback(pcb_path, circuit, enable=route_feedback,
                          place_board=place_board, report=recipe_report)
    if (recipe_report.get("route_feedback") or {}).get("accepted"):   # it moved parts (#1153)
        from silkrein.layout.authoring.pcb.silk_refs import references_again
        references_again(Path(pcb_path), circuit.board, pcb_result)
    if recipe_wide_via_bounds:
        recipe_report["wide_net_vias_stamped"] = _stamp_recipe_wide_net_vias(
            pcb_path, recipe_wide_via_bounds, circuit, recipe_report)
    if recipe_return_bounds:
        recipe_report["return_vias_stamped"] = _stamp_recipe_return_vias(
            pcb_path, recipe_return_bounds, circuit, recipe_report)
    if recipe_sense_bounds:
        recipe_report["sense_vias_stamped"] = _stamp_recipe_sense_vias(
            pcb_path, recipe_sense_bounds, circuit, recipe_report)
    if recipe_vip_fanout_bounds:
        recipe_report["via_in_pad_fanout_stamped"] = _stamp_recipe_via_in_pad_fanout(
            pcb_path, recipe_vip_fanout_bounds, circuit, via_in_pad_fanout,
            report=recipe_report)
    if recipe_thermal_bounds:
        recipe_report["thermal_via_field_stamped"] = _stamp_recipe_thermal_field(
            pcb_path, recipe_thermal_bounds, circuit, recipe_report)
    if recipe_inner_link_bounds:
        recipe_report["inner_links_stamped"] = _stamp_recipe_inner_links(
            pcb_path, recipe_inner_link_bounds, circuit)
    if recipe_hot_loop_bounds:
        recipe_report["hot_loop_wiring_stamped"] = _stamp_recipe_hot_loop(
            pcb_path, recipe_hot_loop_bounds, circuit)
    if recipe_stub_bounds:
        recipe_report["pin_escape_stubs_stamped"] = _stamp_recipe_pin_escape_stubs(
            pcb_path, recipe_stub_bounds, circuit)
    if recipe_wide_escape_bounds:
        recipe_report["wide_net_escapes_stamped"] = _stamp_recipe_wide_net_escapes(
            pcb_path, recipe_wide_escape_bounds, circuit, recipe_report)
    # Redirect #2 lever B: external-FET gate-net inner escape (after the other
    # strategic stamps so its DRC filter respects them; no-op off a half-bridge).
    _ge = _stamp_recipe_gate_escapes(pcb_path, circuit, enable=gate_escape,
                                     place_board=place_board)
    if _ge:
        recipe_report["gate_escape_vias_stamped"] = _ge
    # SR-67 silk ladder: LAST pcb mutation, so it judges (and fixes) the final
    # silkscreen geometry every other pass produced.
    _maybe_silk_ladder(pcb_path, circuit, enable=silk_ladder,
                       report=recipe_report)
    _mark_hdi_report(recipe_report)


def _stamp_recipes_reporting_skips(opts: _BuildOptions, circuit, pcb_path: Path,
                                   recipes: _RecipePlan, pcb_result: dict) -> None:
    """:func:`_stamp_recipes`, and SR-2066: a stamp whose net the board does not carry
    is skipped by ``stamp_fixed_wiring`` while its ``*_stamped`` count still says
    what was GENERATED. File what the shipped board did not get beside those counts,
    as ``layout_recipes["fixed_wiring_skipped"]``, plus one warning (hoisted into the
    list every result shape returns). Nothing is added when nothing was skipped."""
    from silkrein.route.autorouter.fixed_wiring import (
        collect_skipped_nets,
        skipped_on,
    )
    with collect_skipped_nets() as records:
        _stamp_recipes(opts, circuit, pcb_path, recipes, pcb_result)
    # the generators also stamp throwaway DRC probes; only this board's count.
    # SR-3419: a via a stamp refused to place is warned about in the same breath.
    note_unplaced_copper(pcb_result, recipes.report, skipped_on(records, pcb_path))
    # #162: no objective of a recipe ran, so the mode is the placer that did
    used = ((pcb_result.get("placement") or {}).get("placer") or {}).get("used")
    if used and recipes.report.get("placement_mode") == "cascade":
        recipes.report["placement_mode"] = used


def _note_netclass_clamps(pcb_result: dict, clamps: list) -> None:
    """SR-1895 — say when a net class was raised to the fab floor. The lines join
    ``pcb_result["warnings"]`` (hoisted into the ONE list every result shape
    returns) and the records ride along as ``netclass_fab_clamps``. Nothing is
    added when nothing was clamped, so an unaffected build's result is unchanged."""
    if not clamps:
        return
    from silkrein.analysis.analysis.layout_rules_classes import netclass_clamp_warnings
    pcb_result["netclass_fab_clamps"] = list(clamps)
    pcb_result["warnings"] = (list(pcb_result.get("warnings") or [])
                              + netclass_clamp_warnings(clamps))


def _predict_identity(opts: _BuildOptions, circuit, spec_dict) -> dict | Exception:
    """What the schematic of this spec will say (:mod:`.spec_schematic_identity`), or the
    exception that stopped the prediction — returned, never raised: the board needs no
    symbol library."""
    from silkrein.authoring.authoring.spec_schematic_identity import identity_from_spec
    # The symbols the writer would draw with: the spec's own, the caller's on top
    # (``sch.gd_bridge`` merges them in this order).
    lib = dict(spec_dict.get("_lib_symbols") or {}) if isinstance(spec_dict, dict) else {}
    lib.update(opts.extra_lib_symbols or {})
    try:
        return identity_from_spec(
            circuit, spec_dict, extra_lib_symbols=lib,
            stock_library_root=opts.stock_library_root)
    except Exception as e:   # see the docstring
        return e


def _sync_board_from_spec(opts: _BuildOptions, circuit, spec_dict, pcb_path,
                          identity=None) -> dict:
    """SR-1969 — the SR-1797 sync of a board-only build: symbol fields and no-connect pad names
    predicted from the spec (:mod:`.spec_schematic_identity`). A prediction that cannot be
    made is reported, never raised — the board needs no symbol library. ``identity`` is a
    :func:`_predict_identity` already made for this build (SR-2448), else one is made here."""
    from silkrein.layout.authoring.pcb.schematic_parity_sync import sync_board_to_spec
    if identity is None:
        identity = _predict_identity(opts, circuit, spec_dict)
    if isinstance(identity, Exception):
        e = identity
        return {"synced": False,
                "reason": f"no schematic beside the board, and what one would say could "
                          f"not be derived from the spec ({type(e).__name__}: {e})"}
    return sync_board_to_spec(pcb_path, identity)


def _parity_sync(opts: _BuildOptions, circuit, sch_path: Path, pcb_path, pcb_result: dict,
                 spec_dict, identity=None) -> dict:
    """The SR-1797 sync, LAST in the board tail so no stamp re-reads a board whose footprints
    it did not write: symbol fields onto the footprints, KiCad's ``unconnected-(…)`` name
    onto each no-connect pad — read from the schematic when there is one, predicted from
    the spec when the build is board-only and there is none (SR-1969), so the board is the
    one a full build writes either way. Files ``schematic_sync`` (and a warning for a
    shortfall) on ``pcb_result``; returns the SR-1974 net-name comparison, which rides out of
    the sync beside its report, not inside it — ``schematic_sync`` says what the pass
    CHANGED and keeps its shape.

    SR-2943: a net the spec names with a KiCad auto-name (``Net-(J8-Pad5)``) takes the
    auto-name the schematic gives it (``pcb.auto_net_follow``). ``schematic_sync`` and
    the returned comparison both name those nets under ``auto_names_followed``."""
    from silkrein.layout.authoring.pcb.schematic_parity_sync import sync_board_to_schematic
    if opts.schematic or sch_path.exists():
        sync = sync_board_to_schematic(
            sch_path, pcb_path, follow_auto_names=True,
            follow_sheet_names=opts.single_sheet_global_labels == "follow")      # #159
    else:
        sync = _sync_board_from_spec(opts, circuit, spec_dict, pcb_path, identity)
    pcb_result["schematic_sync"] = sync
    why = _sync_shortfall(sync)
    if why:
        pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), why]
    names = sync.pop("net_names", None) or names_not_checked(
        sync.get("reason") or "no schematic beside the board")
    followed = sync.get("auto_names_followed")
    return {**names, "auto_names_followed": followed} if followed else names


def _sync_shortfall(sync: dict) -> str | None:
    """The one warning for a board that is NOT what its schematic would make it: the sync
    did not run (SR-1797), or ran from the spec and could not name some parts' pads (SR-1969)."""
    if not sync["synced"]:
        return (f"schematic/board parity sync NOT run: {sync['reason']} — footprints carry "
                "no symbol fields and no-connect pads no net name")
    if sync.get("not_derived"):
        return ("schematic=False: the symbol of " + ", ".join(sync["not_derived"]) + " could "
                "not be loaded, so its no-connect pads carry no net name — a full build's "
                "board names them `unconnected-(…)`, and this board will show a "
                "schematic-parity item per pad against that build's schematic")
    return None


def _emit_board(opts: _BuildOptions, circuit, rules: _ProjectRules, recipes: _RecipePlan,
                iso_ruleset, sheet_uuid: str, sub_sheets, spec_dict=None) -> _BoardResult:
    """Stage 6 — the ONE board tail both schematic paths share: the project file, the
    board, the orphan-GND-via strip (BUG C), the routing DRU (E8, before the stamps so
    their DRC filters respect the keep-outs), route feedback, every strategic recipe stamp
    in its measured order, the gate escape, the silk ladder LAST, and the HDI report.
    ``sub_sheets`` is the multi-sheet path's ``[(instance_uuid, name)]``, ``None`` otherwise
    (``build_pro`` treats ``None`` as omitted). #365: board groups by a member's own subsystem."""
    circuit = board_subsystems_restored(circuit)
    project_name = opts.project_name
    switcher_keepouts = opts.switcher_keepouts
    crosstalk_rules = opts.crosstalk_rules
    crosstalk_k_target = opts.crosstalk_k_target
    crosstalk_model = opts.crosstalk_model
    crosstalk_extrapolate = opts.crosstalk_extrapolate
    length_match = opts.length_match
    bus_groups = opts.bus_groups
    pcb_path, pro_path = rules.pcb_path, rules.pro_path
    board_net_settings = exact_patterns(      # #1309: VBAT+ as a pattern holds VBAT too
        rules.board_net_settings, (n.name for n in circuit.nets))
    _hdi_design_rules = rules.design_rules
    _board_cfg, _iso_ruleset = rules.board_cfg, iso_ruleset
    recipe_report = recipes.report
    pro_result = build_pro_with_flag_straps(      # SR-3262: the ERC pin matrix for a strap
        circuit, pro_path, stock_library_root=opts.stock_library_root,
        extra_lib_symbols=opts.extra_lib_symbols, sheet_uuid=sheet_uuid,
        project_name=project_name, sub_sheets=sub_sheets, net_settings=board_net_settings,
        design_rules=_hdi_design_rules, text_variables=project_text_variables(circuit))
    # SR-2448: the sync below names every no-connect pad ``unconnected-(…)`` AFTER the
    # placement verdict is taken; give the verdict those names now, so a no-connect pad
    # touching another pad is the short KiCad will report on this board.
    identity = _predict_identity(opts, circuit, spec_dict)
    no_connect = None if isinstance(identity, Exception) else identity["single_pin_nets"]
    pcb_result = build_pcb(circuit, pcb_path, **board_pcb_kwargs(opts, recipes, no_connect))
    # BUG C — drop GND stitch-grid vias the in-build emitter laid down when the
    # board has no GND zone (no-op when a GND plane DID pour). See the multi-sheet
    # path above for rationale.
    pcb_result["decoupling"] = pairs_used(circuit, pcb_result.get("placement"))        # #1305
    _stripped = _strip_orphan_gnd_vias(pcb_path)
    if _stripped and isinstance(recipe_report, dict):
        recipe_report["orphan_gnd_vias_stripped"] = _stripped
    if (_note_unrealized_gnd_stitch(pcb_result, recipe_report, return_vias=opts.return_vias)
            and recipes.gnd_stitch_bounds):
        # SR-1902: one GND pour ⇒ the stitch grid cannot be laid; the recipe's
        # gnd_stitch becomes per-cap return vias (stamped with the others below).
        recipes = replace(recipes, return_bounds=recipes.gnd_stitch_bounds)
    _note_netclass_clamps(pcb_result, rules.netclass_clamps)
    note_netclass_fit(pcb_result, rules.netclass_fit)      # SR-2565
    # E8: emit the routing DRU (recipe switcher keep-outs) BEFORE the strategic-copper
    # stamps so their DRC-oracle filters see + respect the keep-outs (e.g. the
    # TPS61235 ko_L1_VOUT bars VOUT tracks in the SW quiet zone → the hot-loop escape
    # trace truncates out of it instead of shipping an items_not_allowed violation).
    # SR-590: filled in place with the crosstalk spacing report + the
    # envelope verdict that sized (or refused to size) the clearances.
    _xtalk_report: dict = {}
    _dru_blocks = (
        _routing_dru_blocks(
            circuit, pcb_path, crosstalk=crosstalk_rules,
            crosstalk_k_target=crosstalk_k_target,
            crosstalk_model=crosstalk_model,
            crosstalk_extrapolate=crosstalk_extrapolate,
            crosstalk_report_out=_xtalk_report,
            keepout_areas=pcb_result.get("switcher_keepout_areas", []),
            board_keepout_areas=pcb_result.get("board_keepout_areas", []),
            length_match=length_match, bus_groups=bus_groups,
            isolation_rules=_iso_ruleset)
        if (((crosstalk_rules or switcher_keepouts or length_match
              or (circuit.board is not None and circuit.board.keepouts)
              # SR-544: an impedance target is a routing constraint too, and
              # it needs the DRU even when no SI/keep-out rule asked for one.
              or (_board_cfg is not None
                  and getattr(_board_cfg, 'controlled_impedance', False)
                  and getattr(_board_cfg, 'impedance_targets', None)))
             and circuit.board is not None)
            # SR-750: a derived safety-spacing rule set is on its own enough to
            # write the file, and deliberately does NOT require a BoardSpec.
            # Gating it on ``board`` would silently drop the isolation gate
            # for every board-less spec — the SR-544 shape this epic fights.
            or bool(_iso_ruleset.rules)
            or needs_dru(circuit)                      # #702: a net's own length / pair
            # SR-2956: the fab's via-hole floor (JLC 0.20) is a DRU rule too.
            or via_hole_clearance_mm(circuit.board) is not None) else [])
    # #798: in place of the last build's rules, beside the user's
    dru_path = write_build_rules(pcb_path, _dru_blocks, pcb_result)
    # #832: before the stamps below, whose DRC filters read the file
    dru_path = note_component_holes(pcb_path, circuit.board, pcb_result) or dru_path
    _stamp_recipes_reporting_skips(opts, circuit, pcb_path, recipes, pcb_result)
    _names = with_nodes_without_pad(
        _parity_sync(opts, circuit, rules.sch_path, pcb_path, pcb_result, spec_dict, identity),
        (pcb_result.get("pin_pad_map") or {}).get("unresolved"))      # #693
    note_bga_escape(pcb_result, pcb_path, circuit)        # SR-2550: reads the final board
    note_stackup_decision(pcb_result, pcb_path, circuit)  # SR-3112: reads it too
    note_ground_pour(pcb_result, pcb_path, circuit, recipes.ground_pour)   # #163
    dru_path = _merge_own_npth_rules(pcb_path, pcb_result, dru_path)  # #100
    dru_path = note_pad_holes(pcb_path, circuit.board, pcb_result) or dru_path  # #548
    _followed = (pcb_result.get("schematic_sync") or {}).get("auto_names_followed") or []
    _dru_blocks = rules_left(dru_path, followed_rules(_dru_blocks, _followed))
    note_open_keepouts(pcb_path, pcb_result)              # after all that lays copper
    return _BoardResult(pro_result=pro_result, pcb_result=pcb_result, dru_path=dru_path,
                        xtalk_report=_xtalk_report, net_names=_names, dru_rules=_dru_blocks)


def _merge_own_npth_rules(pcb_path, pcb_result: dict, dru_path):
    """#100: relax ``hole_clearance`` between a footprint's copper and its own NPTH
    pegs (see :mod:`silkrein.core.authoring.own_npth_rule`). Records the merge in
    ``pcb_result["own_npth_rules"]``; returns the ``.kicad_dru`` path, which this
    may have created."""
    from silkrein.core.authoring.own_npth_rule import merge_own_npth_rules
    merged = merge_own_npth_rules(Path(pcb_path))
    if merged is None:
        return dru_path
    pcb_result["own_npth_rules"] = merged
    return dru_path or Path(merged["dru"])


def _scan_and_grade(opts: _BuildOptions, out: Path, iso_topology, iso_ruleset, iso_superseded,
                    dru_path, pro_path, *, circuit, root_sch,
                    sch_result: dict | None = None,
                    schematic_reused: bool = False,
                    net_names: dict | None = None) -> tuple[dict, dict]:
    """Stage 7 — the emit-block scans (LETHAL wire-on-pin / net merge / visual short /
    wire-on-body, refusing under the engine's ``strict_*`` gates), the SR-1868 kicad-cli
    netlist-partition check of ``root_sch`` against ``circuit``, and the SR-749/SR-750
    isolation verdict. Returns ``({"wire_on_pin", "net_merge", "visual_short",
    "wire_on_body", "netlist_partition"}, iso_report)``.

    ``sch_result`` is the single-sheet ``build_sch`` result, whose own partition report
    is reused. A schematic REUSED from disk (SR-1231) is the user's file, so its partition
    is reported and never refused.

    ``net_names`` is the board tail's schematic-vs-board net-NAME comparison (SR-1974),
    folded into the partition report: a ``renamed`` pin makes it not ``ok``. Reported and
    warned, never refused — ``single_sheet_global_labels=False`` renames by request."""
    strict_wire_on_pin = opts.strict_wire_on_pin
    strict_net_merge = opts.strict_net_merge
    strict_visual_short = opts.strict_visual_short
    strict_wire_on_body = opts.strict_wire_on_body
    strict_isolation = opts.strict_isolation
    isolation_standard = opts.isolation_standard
    _iso_topology, _iso_ruleset, _iso_superseded = iso_topology, iso_ruleset, iso_superseded
    pro_result = {"path": pro_path}
    # Emit-block: surface (and optionally REFUSE) LETHAL "wires on pins" + visual shorts
    # + wire-on-body / different-net crossings (Scope A).
    lethal_wire_on_pin = _scan_lethal_wire_on_pin(out, strict_wire_on_pin)
    lethal_net_merge = _scan_net_merge(out, strict_net_merge)
    lethal_visual_short = _scan_visual_shorts(out, strict_visual_short)
    lethal_wire_on_body = _scan_lethal_wire_on_body(out, strict_wire_on_body)
    # #966: after the strict gates, which count every crossing as before
    set_plain_aside(out, (lethal_visual_short, "crossing"), (lethal_wire_on_body, "cross"))
    lethal_other = _scan_lethal_other(out)                     # SR-2054
    wires_across_flags = _scan_wires_across_flags(out)         # SR-2434
    stacked = _scan_stacked_symbols(out)                       # SR-2563
    netlist_partition = with_net_names(_scan_netlist_partition(
        root_sch, circuit, strict_net_merge and not schematic_reused,
        precomputed=(sch_result or {}).get("netlist_partition")), net_names)
    # SR-749/SR-750: the safety verdict + the proof the derived spacing rules
    # reached the emitted .kicad_dru / .kicad_pro. Raises if they did not.
    _iso_report = _isolation_report(
        _iso_topology, _iso_ruleset, _iso_superseded,
        dru_path=dru_path, pro_path=pro_result["path"],
        strict_isolation=strict_isolation, standard=isolation_standard,
        # SR-2943: an auto-named net is in the project file under the board's name.
        board_names={f["spec_net"]: f["board_net"]
                     for f in (net_names or {}).get("auto_names_followed") or ()})
    return ({"wire_on_pin": lethal_wire_on_pin, "net_merge": lethal_net_merge,
             "visual_short": lethal_visual_short, "wire_on_body": lethal_wire_on_body,
             "other": lethal_other, "netlist_partition": netlist_partition,
             "wires_across_flags": wires_across_flags, "stacked_symbols": stacked},
            _iso_report)


def _multi_sheet_result(opts: _BuildOptions, *, circuit, out: Path, sheet_uuid,
                        strict_defaults, iso_report, multi_result, board: _BoardResult,
                        lethal: dict, recipe_report, auto_split_info, lever_budget_warnings,
                        objective_warnings, antenna: "_AntennaGrade | None") -> dict:
    """Stage 8a — the result dict of a hierarchical build, key for key as it always was.
    ``antenna`` is :func:`_grade_antennas`'s (SR-1715; it used to be computed here)."""
    from silkrein.schematic.authoring.sch_gd.draw_report import draw_report_warnings
    engine, reuse_schematic = opts.engine, opts.reuse_schematic
    _iso_report, _auto_split_info = iso_report, auto_split_info
    _lever_budget_warnings, _objective_warnings = lever_budget_warnings, objective_warnings
    pro_result, pcb_result = board.pro_result, board.pcb_result
    dru_path, _xtalk_report = board.dru_path, board.xtalk_report
    lethal_wire_on_pin, lethal_net_merge = lethal["wire_on_pin"], lethal["net_merge"]
    lethal_visual_short, lethal_wire_on_body = lethal["visual_short"], lethal["wire_on_body"]
    preserved = sorted({
        r for sub in multi_result["sub_sheets"] for r in sub["preserved_refs"]
    })
    placed = sorted({
        r for sub in multi_result["sub_sheets"] for r in sub["placed_refs"]
    })
    result = {
        "ok": True,
        # SR-710: which schematic engine actually ran (the "auto" default
        # resolves before this point) — callers can assert it.
        "engine": engine,
        # SR-707: the per-ENGINE strictness gates actually applied to this
        # build (after resolution: engine default, or the caller's explicit
        # override). Reported so a caller can see what it was held to.
        "strict_defaults": strict_defaults,
        # SR-749: the isolation topology check is part of the authoring
        # completeness gate now, so its verdict rides in the delta beside
        # the ERC/DRC signals rather than living in an opt-in tool.
        "isolation_ok": _iso_report["ok"],
        "isolation": _iso_report,
        "out_dir": str(out),
        "sheet_uuid": sheet_uuid,
        # SR-323: loud when zero sourcing/CAD backends are configured —
        # otherwise generic manufacturer-less parts ship silently.
        # SR-337: also bubble up build_pcb placement warnings (silent-density
        # default, etc.) so both sources land in one list.
        # SR-415: pin/pad agreement — a symbol whose pin count disagrees
        # with its footprint's pad count is warned, never failed.
        # SR-493: a controlled-impedance back-solve that produced an
        # unmanufacturable stackup warns from build_pcb's CI report, which
        # is nested. Hoist those into the ONE list a caller reads.
        "warnings": (_backend_availability_warnings(circuit)
                     + _pin_pad_agreement_warnings(circuit)
                     + pcb_result.get("warnings", [])
                     + _controlled_impedance_warnings(pcb_result)
                     # SR-590: an envelope refusal / model fallback is not a
                     # detail buried in a .kicad_dru comment.
                     + _crosstalk_report_warnings(_xtalk_report)
                     + _lever_budget_warnings
                     + _objective_warnings
                     # SR-1854 / SR-2432: an un-honoured / drifted ``draw`` entry is
                     # loud on a hierarchical build too (merged over the sheets).
                     + draw_report_warnings(multi_result.get("draw"))
                     + partition_warnings(lethal["netlist_partition"])
                     + stacked_symbol_warnings(lethal.get("stacked_symbols"))),
        # SR-590: which coupling model actually sized the clearances, and
        # whether the geometry was ever measured. Absent when no crosstalk
        # rule was asked for, so every existing result shape is unchanged.
        **({"crosstalk": _xtalk_report} if _xtalk_report else {}),
        "lethal_wire_on_pin": lethal_wire_on_pin,
        "lethal_net_merge": lethal_net_merge,
        "lethal_visual_short": lethal_visual_short,
        "lethal_wire_on_body": lethal_wire_on_body,
        # SR-2054: a LETHAL whose kind none of the four fields above reports.
        "lethal_other": lethal["other"],
        # SR-1868: kicad-cli's netlist of the emitted schematic vs the spec's nets.
        "netlist_partition": lethal["netlist_partition"],
        # SR-2434: a flag drawn across another net's wire, per sheet (SOFT in the
        # eyeball lens; absent when there is none, so every result shape holds).
        **({"wire_across_flags": lethal["wires_across_flags"]}
           if lethal["wires_across_flags"]["total"] else {}),
        # SR-2563: different-ref symbols drawn on one point (absent when none).
        **({"stacked_symbols": lethal["stacked_symbols"]}
           if lethal.get("stacked_symbols", {}).get("total") else {}),
        "files": {
            "pro": pro_result["path"],
            "sch": multi_result["root_path"],
            "dru": str(dru_path) if dru_path else None,
            # ``root`` aliases ``sch`` for the multi-sheet path —
            # makes tests that need to read the root .kicad_sch
            # explicit about which file they want (vs the per-sub-
            # sheet files under ``sub_sheets``).
            "root": multi_result["root_path"],
            "pcb": pcb_result["path"],
            "lock": None,
            "sub_sheets": [
                {"name": sub["name"], "path": sub["path"],
                 "lock": sub["lock_path"],
                 "instance_uuid": sub["instance_uuid"],
                 "file_uuid": sub["file_uuid"]}
                for sub in multi_result["sub_sheets"]
            ],
        },
        "part_count": len(circuit.parts),
        "net_count": len(circuit.nets),
        "preserved_refs": preserved,
        "placed_refs": placed,
        "layout_recipes": recipe_report,
        # SR-336: count of per-pad net-name silk labels emitted (0 when off).
        "silk_pin_labels": pcb_result.get("silk_pin_labels", 0),
        # SR-760: full site list + pattern verdict, not just a count —
        # the agent has to be able to see WHERE the dots landed.
        **({"fiducials": pcb_result["fiducials"]}
           if pcb_result.get("fiducials") else {}),
        "auto_split": _auto_split_info,
        "cross_sheet_nets": multi_result["cross_sheet_nets"],
        # Phase 4d-trace-tighten-4: surface per-rail root-sheet
        # label policy decisions when use_trace_solver=True.
        # Empty list under default-off.
        "root_rail_decisions": multi_result.get("root_rail_decisions", []),
        "root_sheet": multi_result.get("root_sheet", {}),      # #153
        # Re-surface the full sub_sheets info dict (with role
        # metadata + lock paths) at the top level — convenient for
        # callers walking sub-sheet outputs without dropping into
        # ``files["sub_sheets"]``.
        "sub_sheets": multi_result["sub_sheets"],
    }
    # SR-2432: the merged per-sheet ``draw`` report — same conditional shape as the
    # single-sheet path (SR-1854): present exactly when the spec has ``draw``.
    if multi_result.get("draw") is not None:
        result["draw"] = multi_result["draw"]
    # SR-496: see below — surface the declared keep-out areas.
    if "board_keepout_areas" in pcb_result:
        result["board_keepout_areas"] = pcb_result["board_keepout_areas"]
    # SR-1796: what the GND stitch grid did (vias laid, vias not laid and why) —
    # present exactly when stitching was asked for, by the caller or a recipe.
    if "stitching" in pcb_result:
        result["stitching"] = pcb_result["stitching"]
    # SR-493: the controlled-impedance back-solve report
    # (achieved thickness, per-target achieved Z0,
    # manufacturability) was computed and then dropped.
    # NOTE (SR-601): this block used to sit after a bare ``return {...}``,
    # so it was unreachable dead code referencing an undefined ``result``
    # — the multi-sheet path silently dropped the report the comment says
    # it surfaces. Caught by ruff F821. The dict is now bound and returned
    # below, matching the single-sheet path at the end of build_project.
    if "controlled_impedance" in pcb_result:
        result["controlled_impedance"] = pcb_result["controlled_impedance"]
    # SR-791: parts the board had to leave out (unregistered footprint under
    # strict_footprints=False). The warning list already says so in prose;
    # this is the structured form a caller can act on.
    if pcb_result.get("skipped_parts"):
        result["skipped_parts"] = pcb_result["skipped_parts"]
    hoist_netclass_reports(result, pcb_result)      # SR-1895, SR-2565
    # SR-1326: the board placer's own report — what it clustered, which
    # decouplers it snapped, what the netlist pre-pass inferred, HPWL
    # before/after. The recipe arm has always carried its equivalent under
    # ``layout_recipes``; the bare ``place_board=True`` arm reported only
    # ``placed_refs``, a list of NAMES, so "did decouple inference fire?"
    # was unanswerable from the prescribed one-call loop.
    if pcb_result.get("placement"):
        result["placement"] = pcb_result["placement"]
    # SR-767 / SR-1715 — the static antenna verdict, graded by ``_grade_antennas``.
    _hoist_outline_fit(result, pcb_result)
    _hoist_stackup(result, pcb_result)
    hoist_bga_escape(result, pcb_result)
    result["schematic_sync"] = pcb_result["schematic_sync"]      # SR-1797
    if antenna is not None:
        result["antenna"] = antenna.block
        result["warnings"] += antenna.warnings
    _hoist_work_bound(result, sheets_work_bound(multi_result))       # SR-3114
    sheet_reuse.stamp(result, sub_sheets=multi_result.get("sub_sheets"))        # SR-3275
    _dc.stamp_declared_motifs(result, sub_sheets=multi_result.get("sub_sheets"))    # #365
    note_spec_pose_change(result, merged_lock_yield(multi_result["sub_sheets"]), circuit.parts)
    note_lock_nudged(result, [r for sub in multi_result["sub_sheets"]          # SR-3663
                              for r in sub.get("lock_nudged", ())])
    note_schematic_pins(result, multi_result["sub_sheets"])                       # #405
    if reuse_schematic is True:
        result["schematic_reused"] = {
            "schematic_reused": False,
            "reason": "multi-sheet spec — reuse is single-sheet only"}
    return result


def sheets_work_bound(multi_result: dict) -> dict:
    """SR-3114: the ``work_bound`` block of a hierarchy — every sheet's, hits named."""
    from silkrein.schematic.authoring.sch_gd import work_bound
    return work_bound.merged({s["name"]: s.get("work_bound") or {}
                              for s in multi_result["sub_sheets"]})


def refusal_with_context(exc: ValueError, block: dict | None, files: dict) -> ValueError:
    """The refusal ``exc`` with what the build left (SR-2570) and its ``work_bound`` (SR-3114).

    A net merge is refused with a ``SchematicBuildError`` (#403). When the declash ran out
    of rounds with pin tips of two nets still on one point, that merge is the bound's
    doing — there is no valid sheet to fall back to — so it comes back as a structured
    refusal naming the stage, its count and its limit. Any other error is unchanged."""
    if not isinstance(exc, EmitBlockRefusal):
        hits = [h for h in (block or {}).get("hits", ()) if h["stage"] == "pin_tip_declash"]
        if not hits:
            exc.files, exc.work_bound = files, block     # #403: the tool reports them
            return exc
        from silkrein.authoring.authoring.sch_refusals import declash_refusal
        refusal = declash_refusal(exc, hits)       # #403: keeps a SchematicBuildError's code
        refusal.__cause__ = exc
        exc = refusal
    exc.files, exc.work_bound = files, block
    return exc


def _hoist_work_bound(result: dict, block: dict | None, *, reused: bool = False) -> None:
    """SR-3114: the schematic's work bound on the build result, and a warning per hit. A
    build whose schematic stage did not run says so instead of reading clean."""
    from silkrein.schematic.authoring.sch_gd import work_bound
    result["work_bound"] = block or work_bound.not_run(
        "the schematic on disk was reused, not emitted" if reused
        else "schematic=False: no schematic was emitted")
    result["warnings"] += work_bound.warnings(result["work_bound"])


def _single_sheet_result(opts: _BuildOptions, *, circuit, out: Path, sheet_uuid, strict_defaults,
                         iso_report, sch_result, reuse, board: _BoardResult, lethal: dict,
                         recipe_report, auto_split_info, lever_budget_warnings,
                         objective_warnings, antenna: "_AntennaGrade | None" = None) -> dict:
    """Stage 8b — the result dict of a single-sheet build, key for key as it always was —
    plus, since SR-1715, the ``antenna`` verdict the multi-sheet result always carried."""
    from silkrein.schematic.authoring.sch_gd.draw_report import draw_report_warnings
    engine = opts.engine
    _iso_report, _auto_split_info, _reuse = iso_report, auto_split_info, reuse
    _lever_budget_warnings, _objective_warnings = lever_budget_warnings, objective_warnings
    pro_result, pcb_result = board.pro_result, board.pcb_result
    dru_path, _xtalk_report = board.dru_path, board.xtalk_report
    lethal_wire_on_pin, lethal_net_merge = lethal["wire_on_pin"], lethal["net_merge"]
    lethal_visual_short, lethal_wire_on_body = lethal["visual_short"], lethal["wire_on_body"]
    result = {
        "ok": True,
        # SR-710: which schematic engine actually ran (the "auto" default
        # resolves before this point) — callers can assert it.
        "engine": engine,
        # SR-707: the per-ENGINE strictness gates actually applied to this
        # build (after resolution: engine default, or the caller's explicit
        # override). Reported so a caller can see what it was held to.
        "strict_defaults": strict_defaults,
        # SR-749: the isolation topology check is part of the authoring
        # completeness gate now, so its verdict rides in the delta beside the
        # ERC/DRC signals rather than living in an opt-in tool.
        "isolation_ok": _iso_report["ok"],
        "isolation": _iso_report,
        "out_dir": str(out),
        "sheet_uuid": sheet_uuid,
        "files": {
            "pro": pro_result["path"],
            "sch": sch_result["path"],
            "pcb": pcb_result["path"],
            "lock": sch_result["lock_path"],
            "dru": str(dru_path) if dru_path else None,
        },
        "part_count": sch_result["part_count"],
        "net_count": sch_result["net_count"],
        "preserved_refs": sch_result["preserved_refs"],
        "placed_refs": sch_result["placed_refs"],
        "lethal_wire_on_pin": lethal_wire_on_pin,
        "lethal_net_merge": lethal_net_merge,
        "lethal_visual_short": lethal_visual_short,
        "lethal_wire_on_body": lethal_wire_on_body,
        # SR-2054: a LETHAL whose kind none of the four fields above reports.
        "lethal_other": lethal["other"],
        # SR-1868: kicad-cli's netlist of the emitted schematic vs the spec's nets.
        "netlist_partition": lethal["netlist_partition"],
        # SR-2434: a flag drawn across another net's wire (SOFT in the eyeball lens;
        # absent when there is none, so every result shape holds).
        **({"wire_across_flags": lethal["wires_across_flags"]}
           if lethal["wires_across_flags"]["total"] else {}),
        # SR-2563: different-ref symbols drawn on one point (absent when none).
        **({"stacked_symbols": lethal["stacked_symbols"]}
           if lethal.get("stacked_symbols", {}).get("total") else {}),
        "layout_recipes": recipe_report,
        # SR-336: count of per-pad net-name silk labels emitted (0 when off).
        "silk_pin_labels": pcb_result.get("silk_pin_labels", 0),
        # SR-760: full site list + pattern verdict, not just a count — the agent
        # has to be able to see WHERE the dots landed.
        **({"fiducials": pcb_result["fiducials"]}
           if pcb_result.get("fiducials") else {}),
        "auto_split": _auto_split_info,
        # SR-323: loud when zero sourcing/CAD backends are configured —
        # otherwise generic manufacturer-less parts ship silently.
        # SR-337: also bubble up build_pcb placement warnings (e.g. the
        # silent-density-default notice) so both sources land in one list
        # instead of one clobbering the other.
        # SR-415: pin/pad agreement — a symbol whose pin count disagrees with
        # its footprint's pad count is warned, never failed.
        # SR-493: hoist the nested controlled-impedance warnings (see above).
        # SR-590: see the multi-sheet path — an envelope refusal / model
        # fallback rides in the one list a caller reads.
        "warnings": (_backend_availability_warnings(circuit)
                     + _pin_pad_agreement_warnings(circuit)
                     + pcb_result.get("warnings", [])
                     + _controlled_impedance_warnings(pcb_result)
                     + _crosstalk_report_warnings(_xtalk_report)
                     + _lever_budget_warnings
                     + _objective_warnings
                     # SR-1854: an un-honoured / drifted ``draw`` entry is loud.
                     + draw_report_warnings(sch_result.get("draw"))
                     # SR-1868: a netlist partition mismatch on the emitted file.
                     + partition_warnings(lethal["netlist_partition"])
                     + stacked_symbol_warnings(lethal.get("stacked_symbols"))),
        # SR-590: which coupling model actually sized the clearances, and whether
        # the geometry was ever measured. Absent when no crosstalk rule was
        # asked for, so every existing result shape is unchanged.
        **({"crosstalk": _xtalk_report} if _xtalk_report else {}),
    }
    # SR-1854: engine='sch_gd' + a spec with ``draw`` only — what became of each
    # entry. Same conditional shape as ``layer2`` below.
    if sch_result.get("draw") is not None:
        result["draw"] = sch_result["draw"]
    note_spec_pose_change(result, sch_result.get("lock_yielded_to_spec"), circuit.parts)  # SR-3278
    note_lock_nudged(result, sch_result.get("lock_nudged"))  # SR-3663
    if sch_result.get("synth_ic_symbols"):          # SR-1637: absent when none
        result["synth_ic_symbols"] = sch_result["synth_ic_symbols"]
    # SR-324: engine='sch_gd' only — surface the Layer-2 motif engagement report
    # (which motifs engaged vs. which refs fell back to the generic router).
    # Diagnostic-only: absent elsewhere, so existing consumers see no new key.
    for _key in ("layer2", "one_global_label", "flag_body_clear", "bus_runs", "schematic_pins"):
        if _key in sch_result:
            result[_key] = sch_result[_key]
    # SR-708: engine='sch_gd' only — surface the lever-selection verdict. Same
    # conditional shape as ``layer2`` above, so a legacy build's result is
    # unchanged. This is the reporting half of SR-708: before it, a >30-part
    # design shipped an UNSELECTED layout and the result said nothing.
    if sch_result.get("lever_selection"):
        from silkrein.schematic.authoring.sch_gd.selection import pin_gate_warnings  # SR-2573
        result["lever_selection"] = sch_result["lever_selection"]
        result["warnings"] += pin_gate_warnings(result["lever_selection"])
    _hoist_work_bound(result, sch_result.get("work_bound"), reused=_reuse is not None)
    sheet_reuse.stamp(result, single=sch_result.get("schematic_reuse"))         # SR-3275
    _dc.stamp_declared_motifs(result, single=sch_result)                            # #365
    # SR-1231: only when the caller asked, so every existing result shape holds.
    if _reuse is not None:
        result["schematic_reused"] = _reuse
    # SR-496: surface the declared keep-out areas so a caller can see what
    # was emitted (and which nets were let through) without re-parsing.
    if "board_keepout_areas" in pcb_result:
        result["board_keepout_areas"] = pcb_result["board_keepout_areas"]
    # SR-1796: what the GND stitch grid did (vias laid, vias not laid and why) —
    # present exactly when stitching was asked for, by the caller or a recipe.
    if "stitching" in pcb_result:
        result["stitching"] = pcb_result["stitching"]
    # SR-493: see above — surface the back-solve report.
    if "controlled_impedance" in pcb_result:
        result["controlled_impedance"] = pcb_result["controlled_impedance"]
    # SR-791: see above — parts left off the board for want of a land pattern.
    if pcb_result.get("skipped_parts"):
        result["skipped_parts"] = pcb_result["skipped_parts"]
    hoist_netclass_reports(result, pcb_result)      # SR-1895, SR-2565
    # SR-1326: the board placer's own report — what it clustered, which
    # decouplers it snapped, what the netlist pre-pass inferred, HPWL
    # before/after. The recipe arm has always carried its equivalent under
    # ``layout_recipes``; the bare ``place_board=True`` arm reported only
    # ``placed_refs``, a list of NAMES, so "did decouple inference fire?"
    # was unanswerable from the prescribed one-call loop.
    if pcb_result.get("placement"):
        result["placement"] = pcb_result["placement"]
    # SR-767 / SR-1715 — the static antenna verdict, graded by ``_grade_antennas``. Absent
    # unless the spec declares ``rf.antennas``, so every existing result shape holds.
    _hoist_outline_fit(result, pcb_result)
    _hoist_stackup(result, pcb_result)
    hoist_bga_escape(result, pcb_result)
    result["schematic_sync"] = pcb_result["schematic_sync"]      # SR-1797
    if antenna is not None:
        result["antenna"] = antenna.block
        result["warnings"] += antenna.warnings
    return result


# ── SR-1728: the board-only build (``schematic=False``) ─────────────────────────────────


def _board_only_sheet_uuid(opts: _BuildOptions) -> str:
    """Stage 5' — the root sheet UUID a board-only build writes into its ``.kicad_pro``:
    the SAME one a schematic build derives from ``project_name`` (``sch/uuids.py``), so the
    project file is byte-identical to a full build's and a schematic added later — by a
    full rebuild into the same directory — binds to it."""
    from silkrein.schematic.authoring.sch.uuids import sheet_uuid_for
    return sheet_uuid_for(opts.project_name)


def _grade_board_only(opts: _BuildOptions, iso_topology, iso_ruleset, iso_superseded,
                      dru_path, pro_path) -> dict:
    """Stage 7' — the board-only half of :func:`_scan_and_grade`: no schematic was written,
    so the four emit-block scans have nothing of THIS build's to read (and a stale
    ``.kicad_sch`` left in ``out`` by an earlier build must not be scanned — or refused on —
    as if it were), leaving the SR-749/SR-750 isolation verdict, which grades the ``.kicad_dru``
    and ``.kicad_pro``. Returns ``iso_report``."""
    return _isolation_report(
        iso_topology, iso_ruleset, iso_superseded,
        dru_path=dru_path, pro_path=pro_path,
        strict_isolation=opts.strict_isolation, standard=opts.isolation_standard)


def _board_only_result(opts: _BuildOptions, *, circuit, out: Path, sheet_uuid, iso_report,
                       board: _BoardResult, recipe_report, auto_split_info,
                       lever_budget_warnings, objective_warnings,
                       antenna: "_AntennaGrade | None" = None) -> dict:
    """Stage 8' — the result of a board-only build: :func:`_single_sheet_result` minus what a
    schematic supplies. ``engine`` is ``None`` (no schematic engine ran), ``schematic`` is
    ``False``, ``files.sch`` / ``files.lock`` are ``None``; ``strict_defaults``, the two
    ref lists, the four ``lethal_*`` scans and the sch_gd-only keys are ABSENT, not empty —
    nothing was scanned, which is not the same as nothing found. ``netlist_partition`` is
    PRESENT and says so (SR-1974): ``checked: False`` with the reason, never ``ok`` — plus the
    net-NAME comparison when an earlier build's schematic sits beside the board (the SR-1797
    sync read it anyway), since that board is what the schematic will be held against.
    Every board-side key is
    built exactly as the single-sheet result builds it, so a caller reading the board
    (``layout_recipes``, ``placement``, ``warnings``, …) sees the same thing either way —
    including the SR-767 / SR-1715 ``antenna`` verdict, which reads only the board.
    ``schematic_sync`` is the one board-side key that says where it came from (SR-1969):
    ``source: "spec"`` — the fields and no-connect pad names a schematic of this spec will
    carry, predicted, so the ``.kicad_pcb`` is the full build's byte for byte — with
    ``not_derived`` (and a warning) naming any part whose pads could not be predicted."""
    _iso_report, _auto_split_info = iso_report, auto_split_info
    _lever_budget_warnings, _objective_warnings = lever_budget_warnings, objective_warnings
    pro_result, pcb_result = board.pro_result, board.pcb_result
    dru_path, _xtalk_report = board.dru_path, board.xtalk_report
    _names = with_net_names(
        {"checked": False, "reason": "schematic=False — no schematic was emitted, so there "
                                     "was no netlist to compare with the spec"},
        board.net_names)
    result = {
        "ok": True,
        "engine": None,
        "schematic": False,
        "isolation_ok": _iso_report["ok"],
        "isolation": _iso_report,
        "out_dir": str(out),
        "sheet_uuid": sheet_uuid,
        "files": {
            "pro": pro_result["path"],
            "sch": None,
            "pcb": pcb_result["path"],
            "lock": None,
            "dru": str(dru_path) if dru_path else None,
        },
        # What the schematic writer would have counted (``len`` of the planned circuit's
        # parts and nets — the same circuit the board was emitted from).
        "part_count": len(circuit.parts),
        "net_count": len(circuit.nets),
        "layout_recipes": recipe_report,
        "silk_pin_labels": pcb_result.get("silk_pin_labels", 0),
        **({"fiducials": pcb_result["fiducials"]}
           if pcb_result.get("fiducials") else {}),
        "auto_split": _auto_split_info,
        # SR-1974: no schematic was written, so nothing was compared with the spec; say it.
        "netlist_partition": _names,
        # The same seven sources the single-sheet result concatenates, in the same order.
        "warnings": (_backend_availability_warnings(circuit)
                     + _pin_pad_agreement_warnings(circuit)
                     + pcb_result.get("warnings", [])
                     + _controlled_impedance_warnings(pcb_result)
                     + _crosstalk_report_warnings(_xtalk_report)
                     + _lever_budget_warnings
                     + _objective_warnings
                     + net_name_warnings(_names)),
        **({"crosstalk": _xtalk_report} if _xtalk_report else {}),
    }
    if "board_keepout_areas" in pcb_result:
        result["board_keepout_areas"] = pcb_result["board_keepout_areas"]
    # SR-1796: what the GND stitch grid did (vias laid, vias not laid and why) —
    # present exactly when stitching was asked for, by the caller or a recipe.
    if "stitching" in pcb_result:
        result["stitching"] = pcb_result["stitching"]
    if "controlled_impedance" in pcb_result:
        result["controlled_impedance"] = pcb_result["controlled_impedance"]
    if pcb_result.get("skipped_parts"):
        result["skipped_parts"] = pcb_result["skipped_parts"]
    hoist_netclass_reports(result, pcb_result)      # SR-1895, SR-2565
    if pcb_result.get("placement"):
        result["placement"] = pcb_result["placement"]
    _hoist_outline_fit(result, pcb_result)
    _hoist_stackup(result, pcb_result)
    hoist_bga_escape(result, pcb_result)
    result["schematic_sync"] = pcb_result["schematic_sync"]      # SR-1797
    _hoist_work_bound(result, None)                                  # SR-3114
    if antenna is not None:
        result["antenna"] = antenna.block
        result["warnings"] += antenna.warnings
    return result
