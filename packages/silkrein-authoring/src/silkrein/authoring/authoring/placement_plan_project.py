"""#381 — the placement plan of a ``build_project`` build.

:func:`silkrein.layout.authoring.pcb.placement_plan.plan_placement` plans what
``build_pcb`` would place from the spec alone. ``build_project`` hands
``build_pcb`` more: layout-recipe anchors and keep-outs, the resolved placer
config and its overrides, the no-connect names its parity sync will write, and
the clearance rules of the project file it is about to write. This runs
``build_project``'s own front half — the same stages, in the same order — and
then :func:`board_emit.plan_board` with the keywords the board tail uses
(:func:`board_verdict_first.board_pcb_kwargs`) and the tail's clearance rules,
the way :func:`board_verdict_first.outline_error_first` does for the outline
verdict (SR-3447).

No schematic is drawn and no board is written. ``out_dir`` is created (the
project-rules stage does), and with ``write`` the plan file goes in it.
"""
from __future__ import annotations

import copy
import json
from pathlib import Path


def plan_project_placement(spec, out_dir: Path | str, *, rules: bool = True,
                           write: bool = False, **build_project_kwargs) -> dict:
    """The placement plan of ``build_project(spec, out_dir, **build_project_kwargs)``.

    ``build_project_kwargs`` are ``build_project``'s own keywords (an unknown one
    raises ``TypeError``, as it would there). The plan has the
    :func:`~silkrein.layout.authoring.pcb.placement_plan.plan_placement` shape;
    a part a layout recipe anchored reads ``source: "anchor"``, and
    ``layout_recipes`` names the recipes that were compiled.
    """
    from silkrein.authoring.authoring.board_verdict_first import (
        _tail_clearance,
        board_pcb_kwargs,
    )
    from silkrein.authoring.authoring.decoupling import paired
    from silkrein.authoring.authoring.ground_pour_default import resolve as resolve_ground_pour
    from silkrein.authoring.authoring.ground_pour_default import with_default_pour_spec
    from silkrein.authoring.authoring.multi_unit_gate import expand_single_entry_multi_unit
    from silkrein.authoring.authoring.project_builder_options import (
        _OPTION_NAMES,
        _BuildOptions,
        _parse_and_gate,
        _resolve_engine,
    )
    from silkrein.authoring.authoring.project_builder_recipes import _compile_layout_recipes
    from silkrein.authoring.authoring.project_builder_stages import (
        _plan_sheets,
        _predict_identity,
        _project_rules,
    )
    from silkrein.layout.authoring.pcb.board_emit import plan_board
    from silkrein.layout.authoring.pcb.default_placer import within_budget
    from silkrein.layout.authoring.pcb.placement_plan import plan_from_board_plan, plan_path_for
    from silkrein.parts.authoring.symbol_text import symbol_snapshot

    unknown = sorted(set(build_project_kwargs) - _OPTION_NAMES)
    if unknown:
        msg = f"plan_project_placement() got unexpected keyword(s): {', '.join(unknown)}"
        raise TypeError(msg)
    with symbol_snapshot():
        # build_project's front half, stage for stage (project_builder.build_project)
        opts = _BuildOptions(**build_project_kwargs)
        spec, multi_unit = expand_single_entry_multi_unit(spec, opts.extra_lib_symbols)
        spec, unread = paired(spec, opts.extra_lib_symbols)
        opts, _strict, _budget, _gd = _resolve_engine(opts, spec)
        opts, circuit, iso_topology, iso_ruleset = _parse_and_gate(opts, spec)
        opts, pour_decision = resolve_ground_pour(opts, circuit, iso_topology)
        opts, recipes = _compile_layout_recipes(opts, circuit)
        recipes = with_default_pour_spec(opts, recipes, pour_decision)
        proj = _project_rules(opts, out_dir, circuit, iso_ruleset, recipes.width_overrides)
        circuit, _hier, _split = _plan_sheets(opts, circuit, proj.board_cfg)
        mine = copy.deepcopy(circuit)
        identity = _predict_identity(opts, mine, None)
        no_connect = None if isinstance(identity, Exception) else identity["single_pin_nets"]
        clearance = _tail_clearance(mine, proj)
        with within_budget(opts.build_budget_seconds):       # as the build chooses its placer
            bp = plan_board(mine, proj.pcb_path, clearance=clearance,
                            **board_pcb_kwargs(opts, copy.deepcopy(recipes), no_connect))
    anchors = getattr(recipes.constraints, "fixed", None) or {}
    plan = plan_from_board_plan(bp, proj.pcb_path, rules=rules, clearance=clearance,
                                anchor_refs=frozenset(anchors))
    plan["build_warnings"] += multi_unit + unread
    plan["level"] = "build_project"
    report = recipes.report if isinstance(recipes.report, dict) else {}
    plan["layout_recipes"] = {k: report[k] for k in ("matched_ics", "anchored_refs")
                              if k in report}
    if write:
        path = plan_path_for(proj.pcb_path)
        path.write_text(json.dumps(plan, indent=1, default=str) + "\n", encoding="utf-8")
        plan["path"] = str(path)
    return plan
