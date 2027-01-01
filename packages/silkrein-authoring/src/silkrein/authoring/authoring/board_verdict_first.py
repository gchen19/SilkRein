"""SR-3447 — say that the board does not fit BEFORE drawing the schematic.

A requested outline (``board.size_mm`` / ``board.outline_polygon``) that cannot
hold the placement makes ``build_project`` return ``ok: False`` with "placement
does not fit the requested W x H mm outline" (``pcb/outline_fit.py``). That
verdict is taken inside ``build_pcb``, which runs in the board tail, after the
schematic stage — so on ``soc_bringup_straps`` (SR-3260) it was reported after
about 180 s of lever selection, twice, for a fact that takes about a second.

The verdict does not read the schematic. ``build_pcb`` judges the poses it is
about to write: the spec's own, or the board placer's, which places from the
circuit, the constraints and the project's clearance rules — never from the
sheet (the sheet is read later, by the SR-1797 parity sync, for symbol fields and
no-connect pad NAMES; the names the placement verdict uses are predicted from the
spec, SR-2448). So :func:`outline_error_first` runs the same parse, pin binding,
placement and fit check that the board tail will run — :func:`board_outline_verdict`
is the first half of ``build_pcb``, moved, not copied — with the same keywords
(:func:`board_pcb_kwargs` builds them for both), the same predicted no-connect
names and the same clearance rules (the ``.kicad_pro`` the tail is about to write,
written to a scratch directory and read the way ``clearance_rules.for_board``
reads it). It works on a deep copy of the circuit, so the build's own circuit is
untouched whatever the placer does.

It is the late verdict, taken early — not a bound. When it says ``error``,
``build_project`` runs its ``schematic=False`` tail (SR-1728): the project file and
the board are written and judged exactly as a board-only build judges them, and
that result is returned — the same ``ok: False``, ``outline_fit``,
``outline_ok`` and ``reason`` text — with ``board_verdict_first`` and one
warning saying the schematic was not drawn. Should that board-only verdict not
be an error after all (it predicts the no-connect names with the spec's own
``_lib_symbols``, which the full build's board tail does not pass), the full
build runs as before: a build is never refused here that the late path accepts.
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

# The warning an early refusal carries, and the key that marks it.
BOARD_VERDICT_FIRST_WARNING = (
    "BOARD VERDICT FIRST: the placement does not fit the requested outline or is not legal, so "
    "the schematic was NOT drawn — the project file and the board were written and "
    "judged as a schematic=False build judges them. Fix the outline or the placement "
    "(see outline_fit) and build again; that build draws the schematic.")


def _with_placer_overrides(placer, overrides: dict | None):
    """SR-1722: ``placer_overrides`` on top of the RESOLVED placer config (the recipe
    flow's intent / considerations config, the caller's, or the default one).
    Unknown fields raise, as ``dataclasses.replace`` does; empty is a no-op."""
    if not overrides:
        return placer
    from dataclasses import replace as _replace

    from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
    return _replace(placer if placer is not None else BoardPlacerConfig(), **overrides)


def board_pcb_kwargs(opts, recipes, no_connect) -> dict:
    """The keywords the board tail (``_emit_board``) passes to ``build_pcb`` — one
    place, so the pre-check below judges the board the tail will write."""
    from silkrein.parts.authoring.sch.symbol_catalog import SymbolCatalog
    return {
        "symbol_catalog": SymbolCatalog(opts.stock_library_root, opts.extra_lib_symbols),
        "no_connect_nets": no_connect, "place_board": opts.place_board,
        "refine": opts.refine_board,
        "placer": _with_placer_overrides(opts.placer, opts.placer_overrides),
        "infer_decouples": opts.infer_decouples, "infer_connectors": opts.infer_connectors,
        "center_on_page": opts.center_on_page, "generate_pours": bool(opts.generate_pours),
        "pour_copper_clearance_mm": opts.pour_copper_clearance_mm,
        "pour_clearance_mm": opts.pour_clearance_mm, "pour_thermal": opts.pour_thermal is not False,
        "pour_power_planes": opts.pour_power_planes, "pour_style": opts.pour_style,
        "generate_stitching": opts.generate_stitching,
        "stitch_pitch_mm": opts.stitch_pitch_mm, "stitch_style": opts.stitch_style,
        "stitch_priority_refs": recipes.stitch_priority_refs,
        "switcher_keepouts": opts.switcher_keepouts,
        "extra_constraints": recipes.constraints, "pour_specs": recipes.pour_specs,
        "recipe_keepouts": recipes.keepouts,
        "inner_escape_nets": recipes.inner_escape_nets,
        "silk_label_pins": opts.silk_label_pins, "fiducials": opts.fiducials,
        "strict_footprints": opts.strict_footprints, "emit_project": False,
    }


def outline_requested(circuit) -> bool:
    """Only a REQUESTED outline can be failed (``outline_fit`` is ``None`` otherwise)."""
    board = getattr(circuit, "board", None)
    return board is not None and (board.size_mm is not None
                                  or board.outline_polygon is not None)


def _tail_clearance(circuit, rules):
    """The clearance rules the board tail will judge the placement at: it writes the
    ``.kicad_pro`` first and ``clearance_rules.for_board`` reads it back. Same write,
    same read — into a scratch directory, so nothing in ``out`` changes."""
    from silkrein.authoring.authoring.stackup_decision import project_text_variables
    from silkrein.core.authoring.project_writer import build_pro
    from silkrein.core.netclass_patterns import exact_patterns
    from silkrein.layout.authoring.pcb import clearance_rules
    with tempfile.TemporaryDirectory(prefix="bvf3447_") as tmp:
        pro = Path(tmp) / "verdict.kicad_pro"
        build_pro(pro, sheet_uuid="00000000-0000-0000-0000-000000003447",
                  project_name="verdict",
                  net_settings=exact_patterns(rules.board_net_settings,
                                              (n.name for n in circuit.nets)),
                  design_rules=rules.design_rules,
                  text_variables=project_text_variables(circuit))
        return clearance_rules.from_project(pro)


def outline_error_first(opts, circuit, rules, recipes, predict_identity) -> dict | None:
    """The board tail's ``outline_fit`` for this build when it is an ERROR, else
    ``None`` (no outline requested, the board fits, or the pre-check itself could
    not run — the build then goes on exactly as before and the tail says what it
    says). ``predict_identity(opts, circuit, spec_dict)`` is the stage's own
    ``_predict_identity``; the full build's tail calls it with ``spec_dict=None``."""
    if not (opts.schematic and outline_requested(circuit)):
        return None
    from silkrein.layout.authoring.pcb.board_emit import board_outline_verdict
    try:
        mine = copy.deepcopy(circuit)
        identity = predict_identity(opts, mine, None)
        no_connect = None if isinstance(identity, Exception) else identity["single_pin_nets"]
        fit = board_outline_verdict(
            mine, rules.pcb_path, clearance=_tail_clearance(mine, rules),
            **board_pcb_kwargs(opts, recipes, no_connect))
    except Exception:   # the tail will raise it again, in its place
        return None
    return fit if fit is not None and fit["severity"] == "error" else None


def board_only_refusal(result: dict) -> dict | None:
    """``result`` — the board-only build run after :func:`outline_error_first` said
    error — marked as an early refusal, or ``None`` when that build's own verdict is
    not an outline error (the caller then runs the full build)."""
    fit = result.get("outline_fit")
    if not (fit and fit["severity"] == "error" and result.get("ok") is False):
        return None
    result["board_verdict_first"] = True
    result["warnings"] = [*result.get("warnings", []), BOARD_VERDICT_FIRST_WARNING]
    return result
