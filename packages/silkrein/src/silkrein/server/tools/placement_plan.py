"""MCP tools — the placement plan (#370).

Importing this module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import _placer_config, mcp


def planned_spec(spec: dict, placement_plan: str, place_board: bool | None = None
                 ) -> tuple[dict, bool | None]:
    """``spec`` with the poses of the plan file ``placement_plan`` written into
    it, and the ``place_board`` to build it with — what ``build_pcb`` /
    ``build_project`` build when given one. The placer is off. For a plan of a
    ``placement`` block that is ``None``: its poses stay as they are and the build
    judges them (#1207), which an explicit ``False`` of the caller turns off. Parts
    the plan does not name and that are on one point are then placed round the others."""
    from silkrein.layout.authoring.pcb.placement_plan import (
        apply_placement_plan,
        load_placement_plan,
    )
    posed = apply_placement_plan(spec, load_placement_plan(placement_plan))[0]
    judged = posed.get("_by_shape") and place_board is not False
    return posed, None if judged else False


# Decisions behind it: #370, #381
@mcp.tool()
@records.keeps_placement_plan
def plan_placement(
    spec: dict,
    out_path: str,
    place_board: bool | None = True,
    placement: str = "auto",
    refine: bool = False,
    write: bool = True,
    build_project_options: dict | None = None,
) -> dict:
    """Plan a board's placement WITHOUT emitting it, and check it.

    Runs the first half of ``build_pcb`` — parse, pin binding, the board placer,
    the outline fit — and returns where every part would go, who decided it, and
    what the placement rules say. ``out_path`` is the ``.kicad_pcb`` the build
    WOULD write: its ``.constraints.json`` sidecar is read, and ``write`` puts
    the plan in ``<stem>.placement.json`` beside it.

    ``place_board`` / ``placement`` / ``refine`` are ``build_pcb``'s; ``place_board=False`` plans
    the spec's own poses. Planning a ``build_project`` build? Pass its other keywords as
    ``build_project_options`` (``{}`` for none): layout recipes, placer overrides and the project's
    rules then shape the plan as they will the board; a recipe build's plan is wrong without.

    Returns ``{ok, errors, warnings, placed, outline, parts: {ref: {x_mm, y_mm,
    rotation_deg, layer, footprint, source}}, sources, placement, rules,
    measured, build_warnings, path}``:

    * ``source`` — ``constraints`` (sidecar anchor), ``spec`` (``pcb_at_mm``
      held, or all with the placer off), ``anchor`` (recipe), ``placer``.
    * ``rules[name]`` — ``{severity, count, rows}``. Errors: ``stacked``,
      ``collisions`` (KiCad DRC would report it), ``off_outline``,
      ``constraints`` (a sidecar pose missed), ``keepouts``,
      ``mounting_holes`` (``placement`` only). Warnings: ``spacing``,
      ``courtyard_over_edge``, ``decoupler_far`` (declared, > 3 mm),
      ``crystal_far`` (> 12 mm), ``companion_far`` (> 5 mm),
      ``edge_connector``, ``keep_together``.
    * ``measured`` — every decoupler, crystal, companion and connector
      distance, passing too. ``placement`` — the placer's verdict.
    Refusals: as ``build_project``.

    ``ok`` is ``errors == 0``. The verdict is the placer's (pads + courtyard +
    0.25 mm), stricter than KiCad; ``check_placement`` on the emitted board
    stays the legality authority. Edit the plan and re-check with
    ``check_placement_plan``; build it with ``placement_plan=<path>`` on
    ``build_pcb`` / ``build_project``.
    """
    if build_project_options is not None:
        from pathlib import Path

        from silkrein.authoring.authoring.placement_plan_project import plan_project_placement
        from silkrein.core.path_policy import guard_kwargs
        out = Path(out_path)
        # the keywords are build_project's: confine the paths among them as its
        # own call would (the policy sees this argument as one opaque dict)
        build_project_options = dict(build_project_options)
        guard_kwargs(build_project_options, "build_project")
        from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
        from silkrein.authoring.authoring.sch_refusals import refusal_result
        from silkrein.core.sch_build_error import SchematicBuildError
        try:
            return plan_project_placement(
                spec, out.parent, write=write, **{
                    "project_name": out.stem, "place_board": place_board,
                    "placer": _placer_config(placement, refine=refine),
                    **build_project_options})
        except (EmitBlockRefusal, SchematicBuildError) as exc:    # an answer, not a crash
            return refusal_result(exc)
    from silkrein.authoring.authoring.decoupling import paired
    from silkrein.layout.authoring.pcb.placement_plan import plan_placement as _plan
    spec, unread = paired(spec) if place_board is not False else (spec, [])     # #1305
    # as ``place_board`` (the tool) does: a named strategy carries ``refine`` in
    # its config; the default cascade (``None``) takes the ``refine`` shorthand
    return _plan(spec, out_path, write=write, place_board=place_board, said=unread,
                 placer=_placer_config(placement, refine=refine), refine=refine)


# Decisions behind it: #370
@mcp.tool()
@records.keeps_placement_plan
def check_placement_plan(spec: dict, plan_path: str, write: bool = True) -> dict:
    """Re-check an edited ``<stem>.placement.json`` against its spec.

    Applies the plan's poses (``x_mm`` / ``y_mm`` / ``rotation_deg`` /
    ``layer`` per ref) to ``spec`` and runs the ``plan_placement`` rules on
    them with the placer OFF — the board ``build_pcb(spec, ...,
    placement_plan=plan_path)`` would emit, without emitting it. A few hundred
    milliseconds: move parts in the file, call this, repeat, then build once.

    Returns the ``plan_placement`` shape plus ``applied`` ``{applied,
    not_in_plan, not_in_spec}`` (a part the plan does not name keeps the
    spec's pose and is listed). With ``write`` the checked plan — verdict
    refreshed, each part's ``source`` kept — replaces the file.
    """
    import json
    from pathlib import Path

    from silkrein.layout.authoring.pcb.placement_plan import PLAN_SUFFIX, load_placement_plan
    from silkrein.layout.authoring.pcb.placement_plan import check_placement_plan as _check
    path = Path(plan_path)
    stem = path.name[:-len(PLAN_SUFFIX)] if path.name.endswith(PLAN_SUFFIX) else path.stem
    out = _check(spec, load_placement_plan(path), path.with_name(stem + ".kicad_pcb"))
    if write:
        path.write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
        out["path"] = str(path)
    return out
