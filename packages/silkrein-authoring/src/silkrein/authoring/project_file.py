"""Make the project file a detached board needs before DRC will grade it (SR-2410).

``kicad-cli pcb drc`` reads a board's design rules from the same-stem
``.kicad_pro`` (and ``.kicad_dru``) beside it, and with none falls back to
KiCad's built-in defaults. Since SR-2410 every DRC surface REFUSES such a board
(:class:`kicad_mcp.drc.DetachedBoardError`) instead of grading it against rules
nobody chose. This module is the way out the refusal names:
:func:`ensure_project_file` writes the project beside the board, from one of

* ``rules_from`` — the board / ``.kicad_pro`` / project directory the copy came
  from: its ``.kicad_pro`` and ``.kicad_dru`` are copied in (never overwriting);
* ``fab_profile`` — a ``list_fab_profiles`` key: a ``.kicad_pro`` generated the
  way ``build_project`` writes one for a board on that fab — the fab's floors as
  ``design_settings.rules`` and its default track / clearance / via as the
  ``Default`` net class — and, on a fab whose via-hole floor sits below the
  board-wide hole rule (the JLC profiles, SR-2987), the via-only
  ``via_hole_clearance`` rule ``build_project`` puts in the ``.kicad_dru``
  (:mod:`.authoring.via_hole_rule`). A ``.kicad_dru`` already there keeps every
  rule it has; ours is appended only when no rule of that name exists;
* neither — the same, for the generic default profile (``generic_2layer``).

and reports exactly what it wrote. An existing project is never overwritten, a damaged one
neither: it is ``error: "unreadable_project"`` (#1046), for the owner to restore or move away.
"""
from __future__ import annotations

from pathlib import Path

from silkrein.core.drc import (
    PathLike,
    RulesSource,
    UnreadableProjectError,
    board_project,
    rules_in_board,
    stage_design_rules,
)
from silkrein.core.kicad_files import KiCadFileError, project_error


def _unreadable(why: KiCadFileError, out: dict) -> dict:
    return {**out, "ok": False, "error": UnreadableProjectError.code,
            "reason": f"{why} It was not overwritten: move it away to have a new one made"}


def _generated_pro(pcb: Path, fab_profile: str | None) -> dict:
    """The ``build_pro`` arguments for ``pcb`` on ``fab_profile``."""
    from silkrein.core.authoring.board_spec_fabs import get_fab_profile
    from silkrein.core.authoring.board_spec_rules import board_design_rules, hdi_design_rules
    from silkrein.core.authoring.fab_profile_name import board_copper_layers
    from silkrein.layout.authoring.net_settings import _board_net_settings
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec

    layers = board_copper_layers(pcb)
    # ValueError on an unknown key; a fab's name resolves for these layers (#499)
    profile = get_fab_profile(fab_profile, layers=layers)
    board: dict = {"fab_profile": profile.key}
    if layers and layers in profile.supported_layers:
        board["layers"] = layers
    circuit = parse_spec({"parts": [], "nets": [], "board": board})
    rules = board_design_rules(circuit.board)
    rules.update(hdi_design_rules(circuit.board) or {})
    return {"net_settings": _board_net_settings(circuit), "design_rules": rules,
            "profile": profile.key, "layers": board.get("layers"),
            "board": circuit.board}


def _precheck(pcb: Path, rules_from, fab_profile, out: dict) -> dict | None:
    """The answer when nothing needs writing (or nothing may be), else ``None``."""
    if not pcb.is_file():
        return {**out, "ok": False, "error": "no_board", "reason": f"{pcb} does not exist"}
    if rules_from is not None and fab_profile is not None:
        return {**out, "ok": False, "error": "conflicting_sources",
                "reason": "pass rules_from OR fab_profile, not both"}
    existing = board_project(pcb)
    if existing is not None and (why := project_error(existing)):
        return _unreadable(why, out)
    if existing is not None:
        return {**out, "ok": True, "project": str(existing), "source": "existing"}
    if rules_from is None and fab_profile is None and rules_in_board(pcb):
        return {**out, "ok": True, "source": "rules_in_board",
                "note": "a KiCad 5 board carries its rules in the board file"}
    return None


def _copy_from(pcb: Path, rules_from: RulesSource, out: dict) -> dict:
    written = stage_design_rules(pcb, rules_from=rules_from)
    project = board_project(pcb)
    why = project_error(project) if project else None
    if project is None or why:
        for path in written:            # a lone .kicad_dru is no project
            path.unlink(missing_ok=True)
    if why:
        return {**out, "ok": False, "error": UnreadableProjectError.code,
                "reason": f"the project at {rules_from} cannot be read: {why}"}
    if project is None:
        return {**out, "ok": False, "error": "rules_from_has_no_project",
                "reason": f"no .kicad_pro found at {rules_from}"}
    return {**out, "ok": True, "project": str(project), "source": "rules_from",
            "written": [str(p) for p in written]}


def ensure_project_file(
    pcb: PathLike,
    *,
    rules_from: RulesSource | None = None,
    fab_profile: str | None = None,
) -> dict:
    """Write the ``.kicad_pro`` (+ ``.kicad_dru``) ``pcb`` needs for DRC.

    Returns ``{ok, pcb, project, source, written}`` — ``written`` lists every
    file this call created (empty when the project was already there). ``source``
    is ``"existing"``, ``"rules_from"``, ``"fab_profile"`` or ``"rules_in_board"``
    (a KiCad 5 board, whose rules live in the board file; nothing is written).
    ``ok`` is False, with ``error`` and ``reason``, when ``rules_from`` supplies
    no project, the project cannot be read, the board does not exist, or ``fab_profile`` is unknown.
    ``rules_from`` and ``fab_profile`` are exclusive.

    A ``fab_profile`` result also carries ``via_hole_rule``: ``None`` when the
    fab has no via-only floor (generic, PCBWay), else ``{clearance_mm, dru,
    action}`` with ``action`` ``"created"`` (the ``.kicad_dru`` is then in
    ``written``), ``"appended"`` (to the user's own ``.kicad_dru``, whose rules
    are untouched) or ``"kept_existing"`` (a rule of that name was there already).
    ``pad_hole_rule`` is the same for small holes in the footprints' own pads
    (``{min_mm, refs, dru, action}``); ``warnings``, when present, names the parts
    whose pad holes the fab does not drill or whose copper rings it calls too thin.
    ``component_hole_rules`` is ``None``, or ``{dru, rules: {name: {min_mm, action}}}``
    for a fab that asks more of a component hole than of a via.
    """
    pcb = Path(pcb)
    out = {"pcb": str(pcb), "project": None, "source": None, "written": []}
    done = _precheck(pcb, rules_from, fab_profile, out)
    if done is not None:
        return done
    if rules_from is not None:
        return _copy_from(pcb, rules_from, out)

    from silkrein.core.authoring.project_writer import _BARE_BOARD_SHEET_UUID, build_pro
    try:
        gen = _generated_pro(pcb, fab_profile)
    except ValueError as exc:
        return {**out, "ok": False, "error": "unknown_fab_profile", "reason": str(exc)}
    project = pcb.with_suffix(".kicad_pro")
    build_pro(project, sheet_uuid=_BARE_BOARD_SHEET_UUID, project_name=pcb.stem,
              net_settings=gen["net_settings"], design_rules=gen["design_rules"])
    from silkrein.core.authoring.via_hole_rule import merge_via_hole_rule
    via = merge_via_hole_rule(pcb.with_suffix(".kicad_dru"), gen["board"])
    written = [str(project)]
    if via is not None and via["action"] == "created":
        written.append(via["dru"])
    # #100: a footprint's copper against its own NPTH pegs (own_npth_rule)
    from silkrein.core.authoring.own_npth_rule import merge_own_npth_rules
    own = merge_own_npth_rules(pcb)
    if own is not None and own["action"] == "created":
        written.append(own["dru"])
    # #548: holes in the footprints' own pads (pad_hole_rule)
    from silkrein.core.authoring.pad_hole_rule import apply_pad_hole_rule
    pads, warnings = apply_pad_hole_rule(pcb, gen["board"])
    if pads is not None and pads["action"] == "created":
        written.append(pads["dru"])
    # #832: a component hole's ring and distance to copper (component_hole_rule)
    from silkrein.core.authoring.component_hole_rule import (
        merge_component_hole_rules,
        thin_ring_warnings,
    )
    component = merge_component_hole_rules(pcb.with_suffix(".kicad_dru"), gen["board"])
    if component is not None and "created" in [r["action"] for r in component["rules"].values()]:
        written.append(component["dru"])
    warnings += thin_ring_warnings(pcb, gen["board"])
    if warnings:
        out["warnings"] = warnings
    return {**out, "ok": True, "project": str(project), "source": "fab_profile",
            "fab_profile": gen["profile"], "layers": gen["layers"],
            "written": written, "via_hole_rule": via, "own_npth_rules": own,
            "pad_hole_rule": pads, "component_hole_rules": component}
