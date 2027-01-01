"""MCP tools — placement.

Split out of ``server.py`` in SR-604; the bodies moved verbatim. Importing this
module REGISTERS its tools on the shared ``mcp`` instance.
"""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from silkrein.server import design_record_writers as records
from silkrein.server.mcp_app import (
    _build_pcb,
    _build_project,
    _considerations_score_dict,
    _datasheet_grade_dict,
    _placer_config,
    _resolve_recipe,
    mcp,
)


@mcp.tool()
def grade_layout_recipe(
    pcb_path: str,
    spec: dict,
    recipe: "str | dict",
    baseline_pcb_path: Optional[str] = None,
    require_proximity: bool = False,
    require_loop_area: bool = False,
) -> dict:
    """Grade a board against a datasheet layout recipe: cap distances, hot-loop inductance, pours.

    Electrical outcome, not likeness to the figure; needs no routing. For the written rules use
    ``grade_layout_considerations``.

    ``recipe``: a library name (``"bq25622"``), a JSON path or a dict. ``spec``: the circuit the
    board was built from.

    ``baseline_pcb_path``: the same circuit built WITHOUT the recipe. ``comparison`` then says
    ``beats_baseline``: a strictly lower hot-loop inductance and no fewer pours. Two stricter gates
    on it:

    * ``require_proximity``: at least 80 % of the budgeted companions within their ``max_dist_mm``.
      Without it a board whose caps are all out of budget can still pass. Always reported:
      ``proximity_fraction``, ``meets_datasheet_proximity``, and ``proximity_or_floor_fraction`` /
      ``meets_datasheet_proximity_or_floor``, which count a cap at its package's closest possible
      distance as met (``proximity_floor_mm``, ``floor_limited``).
    * ``require_loop_area``: the enclosed loop area must beat the baseline's too. Always reported:
      ``hot_loop_area_mm2``, ``loop_area_improved``, ``loop_area_reduction_pct``.

    Returns ``{ok, grades: [...], comparison?}``, one grade per matched IC. A recipe with copper
    islands adds ``pour_grades`` + ``pours_beat_unconstrained``: each island's DC resistance against
    the trace it replaces (an AC resonance caveat comes with it).
    """
    from silkrein.layout.authoring.pcb_writer import parse_spec
    from silkrein.layout.authoring.recipes import (
        bind_recipe,
        compare_grades,
        grade_pour_compliance,
        grade_recipe_compliance,
        library_recipe,
        load_recipe,
    )
    circuit = parse_spec(spec, strict=False)
    if isinstance(recipe, dict):
        rec = load_recipe(recipe)
    else:
        s = str(recipe)
        rec = (library_recipe(s) if "/" not in s and not s.endswith(".json")
               and not Path(s).exists() else load_recipe(s))
    bounds = bind_recipe(circuit, rec)
    if not bounds:
        return {"ok": False, "reason": "recipe matched no IC in spec"}
    grades = [grade_recipe_compliance(pcb_path, b, circuit) for b in bounds]
    out: dict = {"ok": True, "grades": [g.to_dict() for g in grades]}
    # Phase 17 T1: also grade any copper *islands* the recipe pours (VOUT/SW
    # power islands) by DC current spreading — route-free, on the same board.
    pour_grades = [grade_pour_compliance(pcb_path, b, circuit) for b in bounds]
    pour_grades = [pg for pg in pour_grades if pg.islands]
    if pour_grades:
        out["pour_grades"] = [pg.to_dict() for pg in pour_grades]
        out["pours_beat_unconstrained"] = all(
            pg.beats_unconstrained for pg in pour_grades)
    if baseline_pcb_path:
        base_grades = [grade_recipe_compliance(baseline_pcb_path, b, circuit)
                       for b in bounds]
        out["comparison"] = [
            compare_grades(g, gb, require_proximity=require_proximity,
                           require_loop_area=require_loop_area).to_dict()
            for g, gb in zip(grades, base_grades)]
        out["beats_baseline"] = all(c["beats_baseline"] for c in out["comparison"])
    return out


# Decisions behind it: SR-1011
@mcp.tool()
def grade_datasheet_placement(
    pcb_path: str,
    spec: dict,
    recipe: "str | dict",
    ref: "str | dict | None" = None,
) -> dict:
    """Measure how closely a placement copies a datasheet layout **figure**: a DIAGNOSTIC, not a
    quality bar.

    Each component's *angle* off the anchor IC (plus a secondary normalized
    radius) is compared to the figure's, and the weighted mean angular deviation
    is the headline number (0° = perfect).

    **Do not use this as the "is this layout good" metric.** Figure resemblance
    was the original Phase-19 target and was measured to be a Goodhart proxy: it
    "repeatedly rewarded matching the datasheet *figure* over the datasheet
    *rules*" (design/datasheet_considerations_scoring_scope_2026-06-23.md, which
    demoted it from target to sanity check), and the old single-angle oracle
    actually **inverted** — scoring a loose auto-placement 0.9° and the hand-built
    GOOD board 8.8°, ranking bad above good. The quality bar is **rule
    compliance**: the datasheet's *written* §-layout guidelines, scored by
    ``grade_layout_considerations``. Reach for this tool when you want to know
    *how far a placement drifted from a specific figure* — porting an EVM layout,
    validating a VLM extraction from :func:`extract_datasheet_layout`, or
    diagnosing which companion moved — not to decide whether a board is good.

    ``spec`` is the circuit dict you built ``pcb_path`` from (resolves the
    recipe's pin functions to this design's refs/nets). ``recipe`` is a
    bundled-library name (``"tps61235_2layer"``), JSON path, or dict. ``ref`` is
    a registered reference name (``"tps61235_fig39"``), an inline figure encoding
    (``{"slots": [{"net_role","role","angle_deg","radius_norm"}, ...]}`` — e.g. a
    VLM extraction from :func:`extract_datasheet_layout`), or ``None`` to use the
    recipe's declared ``datasheet_ref``.

    Returns ``{ok, ref, grades: [{mean_angle_err_deg, max_angle_err_deg,
    mean_radius_err, matched, worst, deviations}]}`` — one grade per matched IC.
    """
    from silkrein.layout.authoring.pcb_writer import parse_spec
    from silkrein.layout.authoring.recipes import bind_recipe
    from silkrein.layout.authoring.recipes.datasheet_placement import get_ref, resolve_ref
    from silkrein.layout.authoring.recipes.datasheet_placement import (
        grade_datasheet_placement as _grade,
    )

    circuit = parse_spec(spec, strict=False)
    rec = _resolve_recipe(recipe)
    bounds = bind_recipe(circuit, rec)
    if not bounds:
        return {"ok": False, "reason": "recipe matched no IC in spec"}
    ref_obj = resolve_ref(ref)
    if ref_obj is None and getattr(rec, "datasheet_ref", None):
        ref_obj = get_ref(rec.datasheet_ref)
    if ref_obj is None:
        return {"ok": False, "reason": "no datasheet ref (pass ref= or set the "
                "recipe's datasheet_ref)"}
    grades = [_grade(pcb_path, b, circuit, ref_obj) for b in bounds]
    return {"ok": True, "ref": ref_obj.name,
            "grades": [_datasheet_grade_dict(g) for g in grades]}


@mcp.tool()
def place_to_match_datasheet(
    spec: dict,
    out_dir: str,
    project_name: str,
    recipe: "str | dict",
    ref: "str | dict | None" = None,
    hard: bool = False,
    extra_lib_symbols: Optional[dict] = None,
) -> dict:
    """Build a project, place it to match the recipe's layout figure, and grade the likeness, in one
    call.

    ⚠ **Read this before trusting the name.** The "precise angle from the
    datasheet figure" path engages ONLY when the bound recipe declares a
    ``datasheet_ref`` *and* no ``intent_ref`` (which takes precedence for
    placement). Across the bundled library that is currently **zero recipes** —
    one declares a ``datasheet_ref`` (``tps61235_2layer``) and it also declares an
    ``intent_ref``, so its figure-angle path is preempted by design. Everything
    else places by ``side_hint``. The call still returns a ``datasheet_grade``
    either way, so **check ``placement_mode`` in the result** rather than reading
    a grade as proof the figure drove the layout.

    Note also that angular fidelity to a figure is a *diagnostic*, not the quality
    bar — see :func:`grade_datasheet_placement`. To place against the
    manufacturer's **written** layout rules instead, use
    ``build_project(..., place_considerations=True)`` or ``place_by_rules``, and
    score with ``grade_layout_considerations``.

    ``ref`` overrides/supplies the reference to grade against (name | inline dict
    | ``None`` ⇒ the recipe's). ``hard=True`` hard-pins the anchors (tightest, but
    can collide — soft is the overlap-free default).

    Returns the ``build_project`` result (a refusal as it is, without the keys below) plus:

    * ``placement_mode`` — ``"intent_ref"`` | ``"datasheet_ref"`` | ``"side_hint"``:
      what actually drove the anchors for the primary bound IC
    * ``datasheet_ref_engaged`` — ``True`` only when the figure-angle path fired
    * ``placement_modes`` — the per-IC breakdown, with ``offset_anchored`` /
      ``side_hint_anchored`` companion counts and ``degraded_from`` (a reference
      that was declared but did not fire)
    * ``datasheet_grade`` — mean/max angular deviation + per-companion breakdown
    """
    from silkrein.layout.authoring.pcb_writer import parse_spec
    from silkrein.layout.authoring.recipes import bind_recipe
    from silkrein.layout.authoring.recipes.datasheet_placement import get_ref, resolve_ref
    from silkrein.layout.authoring.recipes.datasheet_placement import (
        grade_datasheet_placement as _grade,
    )

    kw = {"extra_lib_symbols": extra_lib_symbols} if extra_lib_symbols else {}
    from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
    from silkrein.authoring.authoring.sch_refusals import refusal_result
    from silkrein.core.sch_build_error import SchematicBuildError
    try:
        res = _build_project(spec, out_dir, project_name=project_name,
                             place_board=True, layout_recipes=[recipe],
                             layout_recipes_hard=hard, **kw)
    except (EmitBlockRefusal, SchematicBuildError) as exc:    # an answer, not a crash
        return refusal_result(exc)
    pcb = (res.get("files") or {}).get("pcb")
    if not pcb:
        return res
    rec = _resolve_recipe(recipe)
    circuit = parse_spec(spec, strict=False)
    bounds = bind_recipe(circuit, rec)
    ref_obj = resolve_ref(ref)
    if ref_obj is None and getattr(rec, "datasheet_ref", None):
        ref_obj = get_ref(rec.datasheet_ref)
    if ref_obj is not None and bounds:
        res["datasheet_grade"] = _datasheet_grade_dict(
            _grade(pcb, bounds[0], circuit, ref_obj))
        res["datasheet_ref"] = ref_obj.name
    # SR-1011: say which reference actually drove the anchors. Without this the
    # caller cannot distinguish "the datasheet figure placed this board" from
    # "the figure was ignored and I graded a side_hint placement against it" —
    # both return a datasheet_grade, and across the bundled library the latter
    # is what always happens.
    modes = (res.get("layout_recipes") or {}).get("placement_modes") or []
    res["placement_modes"] = modes
    primary = next((m for m in modes if m.get("ic_ref") == bounds[0].ic_ref),
                   modes[0] if modes else None)
    res["placement_mode"] = primary.get("mode") if primary else None
    res["datasheet_ref_engaged"] = bool(primary
                                        and primary.get("mode") == "datasheet_ref")
    if primary and primary.get("mode") == "side_hint" and getattr(
            rec, "datasheet_ref", None):
        res.setdefault("warnings", []).append(
            f"datasheet_ref {rec.datasheet_ref!r} did NOT drive placement "
            f"(mode=side_hint) — the datasheet_grade scores a side_hint layout")
    return res


@mcp.tool()
def extract_datasheet_layout(
    figure: str,
    part: str,
    components: Optional[list] = None,
    payload: Optional[dict] = None,
    verify_against: "str | dict | None" = None,
    register: bool = True,
    model: Optional[str] = None,
) -> dict:
    """Extract a placement reference from a datasheet **layout figure** with a vision model.

    Reads ``figure`` (a PNG/JPG of the figure, or a PDF page) and returns each
    companion's angle + normalized radius off the IC as a ``DatasheetRef`` — the
    same object the placement driver (:func:`place_to_match_datasheet`) and the
    oracle (:func:`grade_datasheet_placement`) consume. The VLM **proposes**; the
    caller confirms with the oracle + a render-eyeball (the reference is opt-in).

    Modes:
    * ``payload`` given — parse that figure encoding directly (no API call); use
      this when the *calling agent* read the figure (it is itself a VLM).
    * otherwise — call the VLM on ``figure`` (needs ``ANTHROPIC_API_KEY``).

    ``verify_against`` (a registered ref name like ``"tps61235_fig39"`` or an
    inline ref dict) scores the extraction against a known-good reference **up to
    a global rotation** and includes the residual — small (≲15°) ⇒ faithful.
    ``register=True`` registers the extracted ref by name so a recipe's
    ``datasheet_ref`` can drive placement from it. Returns ``{ok, ref:{...},
    registered_as?, verification?}``.
    """
    from silkrein.layout.authoring.recipes.datasheet_extract import (
        extract_datasheet_ref,
        verify_extraction,
    )
    from silkrein.layout.authoring.recipes.datasheet_placement import register_ref, resolve_ref

    name = (payload or {}).get("name") if payload else None
    name = name or f"{part}_layout".lower().replace(" ", "_")
    kw = {"model": model} if model else {}
    try:
        ref = extract_datasheet_ref(figure, part, components or [],
                                    name=name, payload=payload, **kw)
    except Exception as e:  # noqa: BLE001 — surface API/IO errors to the agent
        return {"ok": False, "reason": f"{type(e).__name__}: {e}"}
    out: dict = {"ok": True, "ref": ref.to_dict()}
    if register:
        out["registered_as"] = register_ref(ref)
    if verify_against is not None:
        gold = resolve_ref(verify_against)
        if gold is not None:
            out["verification"] = verify_extraction(ref, gold)
    return out


@mcp.tool()
def grade_route_layout(
    routed_pcb: str,
    spec: dict,
    recipe: "str | dict",
    baseline_routed_pcb: Optional[str] = None,
) -> dict:
    """Grade a *routed* board against a datasheet layout recipe.

    The placement grader (``grade_layout_recipe``) is blind to two outcomes that
    only exist after a route: **reference-plane continuity** under the high-di/dt
    nets (does the hot-loop + wide-net return current ride a continuous ground
    plane on the physically adjacent layer, the C5 prescription) and the achieved
    **switch-node→victim clearance** the SW keep-out prescribes. This grades both
    on a routed ``.kicad_pcb`` — deterministic, no Freerouting, given the route.

    ``recipe`` is a bundled-library name (``"tps61235"``), a JSON path, or an
    inline recipe dict; ``spec`` is the same circuit dict you built the board from
    (resolves the recipe's pin functions to this design's refs/nets). One grade
    per matched IC.

    Pass ``baseline_pcb_path`` (the same circuit routed **without** the recipe)
    for the anti-Goodhart verdict: ``beats_baseline`` is true only when the recipe
    route has **strictly better** reference-plane continuity and SW→victim
    clearance **not regressed** — i.e. the recipe's adjacent-layer GND plane buys
    the high-di/dt nets a continuous return the unconstrained build lacks, without
    trading away switch-node isolation. Resemblance to the datasheet figure is
    never the test.

    Returns ``{ok, grades: [...], comparison?: [...], beats_baseline?}`` (one
    ``grades``/``comparison`` entry per matched IC).
    """
    from silkrein.layout.authoring.pcb_writer import parse_spec
    from silkrein.layout.authoring.recipes import (
        bind_recipe,
        compare_route_grades,
        grade_route_compliance,
        library_recipe,
        load_recipe,
    )
    circuit = parse_spec(spec, strict=False)
    if isinstance(recipe, dict):
        rec = load_recipe(recipe)
    else:
        s = str(recipe)
        rec = (library_recipe(s) if "/" not in s and not s.endswith(".json")
               and not Path(s).exists() else load_recipe(s))
    bounds = bind_recipe(circuit, rec)
    if not bounds:
        return {"ok": False, "reason": "recipe matched no IC in spec"}
    grades = [grade_route_compliance(routed_pcb, b, circuit=circuit) for b in bounds]
    out: dict = {"ok": True, "grades": [g.to_dict() for g in grades]}
    if baseline_routed_pcb:
        base_grades = [grade_route_compliance(baseline_routed_pcb, b, circuit=circuit)
                       for b in bounds]
        out["comparison"] = [compare_route_grades(g, gb).to_dict()
                             for g, gb in zip(grades, base_grades)]
        out["beats_baseline"] = all(c["beats_baseline"] for c in out["comparison"])
    return out


# Decisions behind it: SR-2009, SR-1994, SR-1995, SR-1899, SR-1914
@mcp.tool()
@records.writes_rules("out_path")
def place_board(
    spec: dict,
    out_path: str,
    refine: bool = False,
    placement: str = "auto",
) -> dict:
    """Place a circuit spec's parts on a board, write the placed ``.kicad_pcb``, and score it.

    Connectors go to the edges, decouplers to the pin they serve (``decouples`` names it), parts of
    one function together, with room between them to route. Feeds ``autoroute``. A spec's
    ``placement`` block says what must hold: ``docs/placement_brief.md``.

    ``placement``: ``"auto"``: the floorplan (a minute or two) on a board with a size, else the
    cascade (``report.placer`` says why). ``"cascade"``: quick; clusters by ``subsystem``.
    ``"global"``: may leave a net open on a large board.
    ``refine=True``: the cascade, then shorter wirelength, channels kept.
    ⚠ Not ``refine=True`` with ``"global"`` on a large board: it can undo the routability.

    ``<out_pcb stem>.constraints.json``, if present, pins parts: ``x_mm`` + ``y_mm`` (+
    ``rotation_deg``); a board ``edge`` (``left`` / ``right`` / ``top`` / ``bottom``, + ``edge_pos``
    0..1; needs an outline); a keep-in ``region`` ``[x0,y0,x1,y1]``. ``lock`` (default true) =
    exact, false = a seed; a ``region`` is always hard.

    Returns ``{ok, path, board_score, legality, report}``. ``legality.legal`` is the verdict:
    * movable parts, stricter than KiCad: any overlap of the spacing envelope (pads +
      courtyard + 0.25 mm) is illegal: ``movable_overlaps`` ``{total, collisions, spacing_only,
      unjudged}``;
    * locked parts: only real collisions (``locked_collisions``), or a pad off the outline
      (``locked_off_board_parts``; a courtyard over the edge stays legal). Each overlap note's
      ``kicad``: ``courtyards_overlap``, ``pads_short``, ``pads_clearance`` (closer than the
    net-class rule), ``pads_overlap`` (same lands, one net: a collision DRC does NOT report),
    ``spacing_only`` or ``unjudged``. ``.kicad_dru`` rules: not
      modelled. Unmet constraints: ``constraint_violations``.

    With ``board.size_mm`` / ``outline_polygon``: ``outline_fit`` / ``outline_ok``. Pads off the
    board, or parts that overlap for want of room (``placement_overlap_refs``): ``ok`` False.
    """
    from silkrein.authoring.authoring.decoupling import paired
    from silkrein.core.constraints import constraints_path_for, load_constraints
    from silkrein.layout.authoring.pcb import clearance_rules as _clr
    from silkrein.layout.authoring.pcb.default_placer import place_default
    from silkrein.layout.authoring.pcb_writer import parse_spec as _parse
    spec, unread = paired(spec)                              # #1305
    circuit = _parse(spec)
    cfg = _placer_config(placement, refine=refine)
    # Phase 16 A1: honour the ``{project}.constraints.json`` sidecar's
    # coordinate-bearing entries as hard placement anchors.
    constraints = load_constraints(constraints_path_for(out_path))
    # and a pose the spec gives, as build_pcb does (SR-3279)
    from silkrein.layout.authoring.pcb.explicit_pose_hold import hold_explicit_poses
    constraints, _ = hold_explicit_poses(
        circuit, place_board=True, extra_constraints=constraints, out_path=out_path)
    circuit, result, _told = place_default(
        circuit, config=cfg, refine=refine if cfg is None else None, constraints=constraints,
        clearance=_clr.for_board(out_path, circuit))
    # a pose of the spec the placer did not keep, as build_pcb names it
    from silkrein.layout.authoring.pcb.pose_override import note_overridden_poses
    _unkept: list[str] = []
    note_overridden_poses(circuit.parts, result, result.report, _unkept)
    placed = result.apply_to(circuit)
    res = _build_pcb(placed, out_path)
    out = {
        "ok": True,
        "path": res["path"],
        "board_score": result.score.to_dict(),
        "report": result.report,
    }
    # SR-1899: the emitter's verdict on the placed board — warnings (a part left
    # off a requested outline is named there) and, when an outline was
    # requested, ``outline_fit`` / ``outline_ok`` and a not-ok ``reason``.
    # SR-1914: the emit above re-emits already-placed parts, so the emitter has
    # no placer verdict of its own — hand it this placement's.
    # SR-1968: ``legality`` is the verdict on the placed parts — a pair of locked
    # parts whose drawn courtyards overlap (SR-2009: or whose pads share lands)
    # is not legal, whatever tier the
    # score filed it under; each ``locked_overlap`` note says which it is.
    # SR-1994: so is a locked part off the requested outline (``locked_off_board``).
    # SR-2031: pads of two nets closer than the clearance rule are judged at the
    # rules ``kicad-cli pcb drc`` will use — the project file the emit wrote
    # (or found) beside the board.
    from silkrein.layout.authoring.pcb.floorplan.verdict import by_shape
    from silkrein.layout.authoring.pcb.outline_fit import (
        label_placement_notes,
        outline_verdict_for_placement,
    )
    _rules = _clr.for_board(res["path"], placed)
    _shapes = by_shape(placed, _rules)       # #162: placed by its real shapes
    _poly = placed.board.outline_polygon if placed.board is not None else None
    _holes = [c.polygon for c in placed.board.cutouts] if placed.board is not None else []
    out["legality"] = outline_verdict_for_placement(
        res, result.score, placed.parts, placed.nets, _poly,
        result.report.get("locked_anchors") or (), clearance=_rules, cutouts=_holes, shapes=_shapes)
    if result.report.get("off_board"):       # #162: as build_pcb judges it
        out["legality"]["legal"] = False
    _fit = res.get("outline_fit")
    label_placement_notes(
        out["board_score"], result.score, placed.parts, placed.nets,
        None if _fit is None else (tuple(_fit["outline_mm"]), _poly, _holes), _rules, _shapes)
    # SR-3528: a part left in a rule area that bars footprints is not legal.
    from silkrein.layout.authoring.pcb.placer_keepouts import placement_keepout_verdict
    _in_area = placement_keepout_verdict(out["legality"], placed, _shapes)
    # #120: copper the placer could not bring in from the board's edge is said too.
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
    from silkrein.layout.authoring.pcb.placer_edge_guard import edge_warnings
    from silkrein.layout.authoring.pcb.terminal_facing import edge_facing_warnings
    _said = [*unread, *_told, *_unkept, *brief_warnings(result.report),      # #162, SR-3528
             *(_in_area or ()), *edge_warnings(result.report),
             *edge_facing_warnings(circuit, constraints, result.report)]
    if _said:
        from silkrein.layout.authoring.pcb.stacked_guard import ON_HOLE
        had = [w for w in res.get("warnings", []) if ON_HOLE not in w]     # ``_in_area`` says it
        res["warnings"] = [*(had if _in_area else res.get("warnings", [])), *_said]
    for key in ("warnings", "outline_fit", "outline_ok", "reason"):
        if key in res:
            out[key] = res[key]
    out["ok"] = bool(res.get("ok", True))
    return out


# Decisions behind it: SR-1014
@mcp.tool()
def grade_layout_considerations(
    pcb_path: str,
    spec: dict,
    recipe: str | dict,
    baseline_pcb_path: str | None = None,
) -> dict:
    """Score a board against the datasheet's written layout rules, one check per rule.

    Use it for "does this follow what the manufacturer recommended"; ``grade_datasheet_placement``
    only measures likeness to the figure. To place by these rules: ``place_by_rules`` or
    ``build_project(..., place_considerations=True)``.

    ⚠ **Read the provenance before the score.** A rule is *transcribed* from the datasheet (it has a
    ``cite``) or *derived* from the recipe's own metadata; see ``n_transcribed`` / ``n_derived`` and
    each check's ``derived``. Passing only derived rules is a much weaker claim. Check ``n_rules``:
    a recipe with no rules grades none, and a mean of ``None`` is not a pass.

    * ``loop_min``: hot-loop inductance against the overshoot budget
    * ``decouple``: bypass-cap distance to its pin + the loop
    * ``isolation``: clearance, sensitive net to noisy node
    * ``path_short``: power-path length
    * ``node_min``: switch-node copper span
    * ``plane`` / ``thermal``: inner return plane; vias under the hot pad

    Copper rules are ``applicable=False`` on a board with only placement; a rule whose roles do not
    resolve here says so with a reason.

    ``spec``: the circuit the board was built from. ``recipe``: a library name (``"lmr33630"``), a
    JSON path or a dict. ``baseline_pcb_path``: the same circuit placed another way, for a per-rule
    delta.

    Returns ``{ok, part, grades: [...]}``, one grade per matched IC: ``mean`` / ``placement_mean``
    (0..1, 1 = meets the budget), ``rule_scores``, ``misses``, ``checks`` (``measured``, ``unit``,
    ``threshold``, ``margin``, ``weight``, ``satisfied``, ``cite``, ``detail``).
    """
    from silkrein.layout.authoring.recipes.considerations_report import grade_considerations

    return grade_considerations(pcb_path, spec, recipe, baseline_pcb_path)


# Decisions behind it: SR-1722
@mcp.tool()
def place_by_rules(
    spec: dict,
    out_dir: str,
    project_name: str,
    recipe: str | dict,
    n_seeds: int = 6,
    select_by_routability: bool | str = False,
    routability_kwargs: dict | None = None,
    extra_lib_symbols: dict | None = None,
    nuisance_k: int = 0,
) -> dict:
    """Build a board several ways and keep the placement that best follows the datasheet's rules.

    Placement is random per seed: one seed is a sample. This builds seeds 0…``n_seeds``-1, scores
    each as ``grade_layout_considerations`` does, and returns the winner. ``recipe``: the layout
    recipe (name, path or dict); without one for the part it refuses.

    ``select_by_routability`` (default off): ranks by physically acceptable, then routable, then the
    rule score, because a better score can cost open nets. ``True`` / ``"fr"`` routes each candidate
    with Freerouting (**~30–60 s each**, and twice as many candidates); ``"occupancy"`` is a
    router-free estimate (ms); ``"krt"`` cannot rank reliably. Without the router it falls back to
    the rule score. ``routability_kwargs``: e.g. ``{"route_nets": ["*", "!GND"]}`` when ground is
    poured.

    ``nuisance_k`` (default 0): instead of seeds, builds that many spacing variants in both pack
    orders, drops any worse than the default physically or by more than 0.02 in grade, routes the
    rest with Freerouting and adopts the one with fewest open nets if it beats the default. **3–30
    min per board.** ``n_seeds`` and ``select_by_routability`` are then ignored; the result has
    ``adopted``, ``chosen``, ``candidates``, not ``seed`` / ``grade`` / ``all_seed_means``.

    Returns ``{ok, path, seed, placement_mean, grade, all_seed_means, strip_side_hints?,
    routability?}``. Read ``all_seed_means``: a wide spread means that a single build of this board
    is a coin flip.
    """
    from silkrein.authoring.authoring.recipes.place_best import place_best_by_rules
    from silkrein.layout.authoring.pcb_writer import parse_spec
    from silkrein.layout.authoring.recipes import bind_recipe

    circuit = parse_spec(spec, strict=False)
    rec = _resolve_recipe(recipe)
    bounds = bind_recipe(circuit, rec)
    if not bounds:
        return {"ok": False, "reason": "recipe matched no IC in spec"}
    part = getattr(rec, "name", "") or ""
    if not list(getattr(rec, "layout_considerations", []) or []):
        return {"ok": False, "reason": (
            f"recipe {part!r} declares no layout_considerations — there are no "
            "rules to select on. Use build_project(..., "
            "place_board=True, layout_recipes=[...]) instead.")}
    if nuisance_k > 0 and spec.get("placement") is not None:
        return {"ok": False, "reason": (
            "nuisance_k varies the default placer's spacing, which a spec with a placement "
            "block does not use; leave it out and n_seeds tries that many variants")}
    if nuisance_k > 0:
        return _place_by_nuisance(spec, recipe, bounds[0], out_dir=out_dir,
                                  project_name=project_name, part=part, k=nuisance_k,
                                  extra_lib_symbols=extra_lib_symbols,
                                  routability_kwargs=routability_kwargs)
    best = place_best_by_rules(
        spec, [recipe], bounds[0], out_dir=Path(out_dir),
        project_name=project_name, part=part,
        extra_lib_symbols=extra_lib_symbols, n_seeds=n_seeds,
        select_by_routability=select_by_routability,
        routability_kwargs=routability_kwargs)
    if best is None:
        return {"ok": False, "reason": "no seed produced a scorable placement"}
    from silkrein.authoring.authoring.recipes.place_best import _has_pad_short
    pad_short = _has_pad_short(Path(best.pcb), circuit)
    out = {"ok": True, "path": str(best.pcb), "seed": best.seed,
           "placement_mean": best.placement_mean,
           "grade": _considerations_score_dict(best.score),
           "all_seed_means": best.all_seed_means,
           # SR-1222: a cross-net pad overlap is a DRC short a rule score cannot see;
           # every candidate carried one when this flag was added, so the winner
           # is reported honestly rather than silently as "placement_mean 0.79".
           "pad_short": pad_short}
    if pad_short:
        out["warnings"] = [
            ("every candidate carries a cross-net pad overlap (a DRC short) — "
             "run kicad-cli pcb drc before trusting placement_mean"),
        ]
    if best.placement is not None:        # #162: the block's own rows, met or not
        from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
        out["constraints"] = best.placement["constraints"]
        out["warnings"] = [*out.get("warnings", ()), *brief_warnings(best.placement)]
    if best.strip_side_hints is not None:
        out["strip_side_hints"] = best.strip_side_hints
    if best.routability is not None:
        out["routability"] = best.routability
    return out



def _place_by_nuisance(spec: dict, recipe, bound, *, out_dir: str, project_name: str,
                       part: str, k: int, extra_lib_symbols, routability_kwargs) -> dict:
    """``place_by_rules(nuisance_k=)``: the SR-1722 selector, as a tool result."""
    from silkrein.authoring.authoring.recipes.place_nuisance import place_best_by_nuisance
    sel = place_best_by_nuisance(spec, [recipe], bound, out_dir=Path(out_dir),
                                 project_name=project_name, part=part, k=k,
                                 extra_lib_symbols=extra_lib_symbols,
                                 routability_kwargs=routability_kwargs)
    if sel.pcb is None:
        return {"ok": False, "reason": sel.reason, "candidates": sel.census()}
    chosen = sel.candidates[sel.chosen] if sel.chosen is not None else None
    out = {"ok": True, "path": str(sel.pcb), "adopted": sel.adopted, "chosen": sel.chosen,
           "placement_mean": chosen.placement_mean if chosen else None,
           "unrouted": chosen.unrouted if chosen else None,
           "default_unrouted": sel.candidates[0].unrouted,
           "candidates": sel.census()}
    if sel.reason:
        out["reason"] = sel.reason
    if chosen is not None:
        out["member"] = {**chosen.member, "pack_order": chosen.pack_order}
    return out


# Decisions behind it: SR-1452, SR-2162, #908, SR-1456, SR-308, SR-1012
@mcp.tool()
@records.routes()
def route_feedback(
    pcb_path: str,
    spec: dict,
    out_pcb: str | None = None,
    max_rounds: int = 8,
    max_probes: int = 16,
    time_budget_s: float = 120.0,
    route_nets: list[str] | None = None,
    drc_guard: bool = True,
    strategy: str = "nudge",
    recipe: str | dict | None = None,
    lock_refs: list[str] | None = None,
    grade_tolerance: float = 0.005,
) -> dict:
    """Move the parts that box in an unroutable net, re-probe, and keep a move only if it helps.

    ⚠ The probe is KRT: it is the right judge only for a board that KRT will route.

    For small parts (< 8 pads) round fixed ICs, after ``diagnose_routability`` says
    ``placement_bound``; to choose a floorplan use ``place_board``. Run it on the ``build_project``
    board, not a bare ``build_pcb`` one: recipe copper matters. ``spec`` is the circuit the board
    was built from. ``pcb_path`` is never modified; ``out_pcb`` (default
    ``<stem>.route_refined.kicad_pcb``) is written only when a move is accepted.

    ``strategy``:
    * ``"nudge"`` (default): one part, 0.5–2 mm, per round, kept if fewer nets are placement-bound,
      or as many with fewer open pads.
    * ``"quench"``: route, move / turn / swap the parts on failed and blocking nets, re-route. ICs
      and ``lock_refs`` stay. A round is kept only if DRC does not rise and the grade against
      ``recipe`` (name or dict; needed for that gate) falls by at most ``grade_tolerance``: raise
      that to trade grade for a closed net. See ``verdicts``, ``moved``, ``baseline`` / ``final``,
      ``zones_to_refill``.

    ``max_rounds``, ``max_probes`` (~1-2 s each), ``time_budget_s`` bound it. Read
    ``stopped_because`` first: ``converged`` (no placement-bound net left, not a routed board);
    ``local_optimum`` (congestion: re-place or re-route, do not retry); ``round_cap`` / ``iter_cap``
    / ``time_cap`` (cut short: raise it before concluding); ``no_movable_target``; ``drc_unchecked``
    (see ``reason``).

    ``drc_guard`` (on) rejects a move that adds a DRC error (``drc_rejected``). ``route_nets``
    defaults to ``["*", "!GND", "!PGND"]``.

    Returns ``{available, accepted, rounds, iterations, stopped_because, before, after,
    placement_bound_before, placement_bound_after, moves, drc_rejected, probe_rules, out_pcb}``;
    ``available: False`` with a reason without KRT.
    """
    if strategy not in ("nudge", "quench"):
        return {"ok": False, "reason": f"strategy must be 'nudge' or 'quench', got {strategy!r}"}
    if strategy == "quench":
        from silkrein.layout.authoring.pcb.route_feedback_quench import repair_placement_quench
        if recipe is None:
            return {"ok": False, "reason": "strategy='quench' needs `recipe` (library name or "
                                           "dict) — the accept gate grades every round with it"}
        q = repair_placement_quench(
            Path(pcb_path), spec, recipe, out_pcb=out_pcb, rounds=max_rounds,
            lock_refs=lock_refs, grade_tolerance=grade_tolerance,
            time_budget_s=max(time_budget_s, 600.0))
        from silkrein.server.tools.routing import _stamp_krt_pin_warning
        return _stamp_krt_pin_warning(q.to_dict())
    from silkrein.layout.authoring.pcb.route_feedback import refine_pcb_by_routability
    from silkrein.layout.authoring.pcb_writer import parse_spec as _parse
    circuit = _parse(spec, strict=True)
    res = refine_pcb_by_routability(
        Path(pcb_path), circuit,
        max_iters=max_probes, max_rounds=max_rounds,
        time_budget_s=time_budget_s, route_nets=route_nets,
        drc_guard=drc_guard, out_pcb=out_pcb)
    return res.to_dict()


# --- SR-1892: the surface for an agent that places the board itself ------------
#
# SR-1883 measured that a capable agent's placement beats ``place_board`` by a
# wide margin, that scalar routability scores did not help it, and that what
# changed its decisions was specific and local. These three tools are that:
# the facts before the first placement, legality with coordinates after each
# one, and the channel arithmetic the agents did by hand. None returns a score
# to optimise.

# Decisions behind it: SR-1892, SR-1883
@mcp.tool()
def describe_placement_context(
    spec: dict,
    pour_power_planes: bool = False,
    generate_stitching: bool = False,
) -> dict:
    """Describe what to know BEFORE placing a board yourself: footprint boxes, rules, pours.

    From the spec; no board needed. Call it once, first. ``pour_power_planes`` /
    ``generate_stitching`` as you will pass them to ``build_project``.

    * ``frame``: footprint-local mm at rotation 0, y down; ``world = at + R(-rot)·local``.
    * ``courtyard_box``: ``footprints[].courtyard`` ALREADY INCLUDES ``courtyard_clearance_mm`` on
      every side; do not add it again. Two boxes that touch are legal.
    * ``footprints[name]``, one per distinct footprint: ``refs``; ``mount``; ``origin`` (``center``,
      ``pad<N>``: the body extends one way from the point you place, as a pin header does, or
      ``offset``); ``body_center``; ``courtyard`` ``[x0, y0, x1, y1]`` from the origin, the placer's
      keep-apart box; ``kicad_courtyard``, the drawn outline that ``check_placement`` and DRC grade
      (absent if none); ``pad_rows`` ``{pads: "1-14", at, step, size}`` for regular runs; ``pads``
      ``{number: [x, y, w, h]}`` for the REST; ``drill``.
    * ``parts[ref]``: ``{pad: net}``.
    * ``net_classes[name]``: ``track``, ``clearance``, ``via`` ``[diameter, drill]``, ``nets``,
      after the fab-floor clamp (``netclass_fab_clamps``).
    * ``board``: ``layers``; ``size_mm``; ``outline`` ``{source, rect_mm: [x0, y0, x1, y1]}``
      (``outline_polygon`` adds its vertices; ``"none"`` = the spec fixes no outline, it will follow
      the parts); ``fab_profile``; ``min`` (fab floors, ``edge_clearance``); ``pours`` ``[{net,
      layers}]``, what ``generate_pours=True`` would pour; ``power_nets``.
    * ``consequences``: what the pours imply. On 2 layers GND is on B.Cu ONLY: every SMD GND pad
      needs a via and room beside it.

    ``ok: False`` with ``reason`` when the spec does not parse.
    """
    from silkrein.layout.authoring.pcb.placement_context import (
        describe_placement_context as _describe,
    )
    return _describe(spec, pour_power_planes=pour_power_planes,
                     generate_stitching=generate_stitching)


# Decisions behind it: SR-1892
@mcp.tool()
def check_placement(
    pcb_path: str,
    spec: dict | None = None,
    run_drc: bool = True,
) -> dict:
    """Check whether a placement is LEGAL, and exactly where it is not. No score.

    Run it after placing, before routing. ``legal`` is true when ``errors == 0`` and nothing is in
    ``unchecked``. Pass ``spec``, the circuit the board was built from. Refs and board mm, worst
    first:

    * ``courtyard_overlaps``: ``{refs, depth_mm, at, method}`` on the drawn outline (``bbox``: it is
      not closed).
    * ``pad_conflicts``: pads of two nets that overlap (``short``) or are too close (``clearance``):
      ``{kind, pads, nets, gap_mm, at}``.
    * ``outside_outline``: ``{ref, at, finding, sides}`` (mm past each edge). ``pad_off_board`` /
      ``pad_over_edge`` are errors; ``courtyard_over_edge`` a warning, right for an edge connector.
      KiCad DRC does NOT report any of these.
    * ``pth_in_courtyard``: a drilled pad inside another part's courtyard.
    * ``footprints_in_keepout``: ``{ref, keepout, keepout_of, side}``.
    * ``decouplers`` (with ``spec``): cap-to-pin mm; ``far`` (> 3 mm) warns.
    * ``drc``: KiCad's errors a placement can cause, ``{ran, rules, errors, by_kind, listed_above,
      items: [{kind, items, at, need_mm, actual_mm}]}``. ``footprint_internal``: inside one
        footprint, no placement fixes them; a warning. ``run_drc=False`` skips it, and ``legal`` is
        then false: read ``errors``.
    * ``ratsnest``: ``{crossings, length_mm, excluded_nets, warn_above_crossings, warning,
      advisory}``. Only a flag for a gross mess: it does NOT predict the routed result, so do not
      optimise it. ``advisory``,
      ``ratsnest_crossings_per_edge``: below its ``warn_above`` lower is not better.

    Reads emitted boards and boards saved by KiCad 10. ``ok: False`` with a ``reason`` when it
    cannot be read.
    """
    from silkrein.layout.authoring.pcb.placement_check import check_placement as _check
    return _check(pcb_path, spec=spec, run_drc=run_drc)


@mcp.tool()
def report_placement_channels(
    pcb_path: str,
    depth_mm: float = 2.5,
    via_reach_mm: float = 1.0,
    min_shared_nets: int = 3,
) -> dict:
    """Count whether the tracks fit where they have to go on a placed board, before any routing.

    No score. ``fits: false`` means count again here, not "unroutable": obstacles are pad copper on
    one layer.

    * ``sides``: per side of each multi-pin SMD part. ``side`` / ``faces`` are in the BOARD frame,
      ``footprint_side`` is the footprint's own name. ``signals`` must leave, ``local`` end right in
      front. ``gaps`` within ``depth_mm``: ``{between, at, width_mm, need, need_mm, fit, pins,
      fits}``, ``open`` = no obstacle at that end;
      ``need`` tracks must pass, ``fit`` fit. ``gaps_state`` explains an empty list:
      ``clear`` (no copper within ``depth_mm``; see ``fans`` for further out), ``no_signals``,
      ``walled`` (all blocked). ``fans``: 3+ signals to one part; ``in_fan`` names parts standing in
      the way, ``crosses`` how many connections pass over each.
    * ``via_room``: pads on a poured net with no pour on their layer; ``blocked`` have no legal via
      site within ``via_reach_mm``.
    * ``power_pins``: ``nearest`` / ``dist_mm`` is the capacitor distance a placement changes;
      ``enclosed`` is the pinout's, nothing to fix.
    * ``pin_order``: per IC and part sharing >= ``min_shared_nets`` nets. ``crossings`` now;
      ``by_rotation`` with the neighbour turned; ``crossing_nets``; ``detour``: fewest nets to take
      another way so that the rest do not cross; ``forced``: crossings no placement removes, so only
      ``crossings - forced`` is yours; ``rotate``: a turn that helps, not checked for legality:
      rebuild and run ``check_placement``.

    ``ok: False`` with ``reason`` when the board cannot be read.
    """
    from silkrein.layout.authoring.pcb.placement_channels import (
        report_placement_channels as _report,
    )
    return _report(pcb_path, depth_mm=depth_mm, via_reach_mm=via_reach_mm,
                   min_shared_nets=min_shared_nets)


# Decisions behind it: SR-2545
@mcp.tool()
def report_board_craft(
    pcb_path: str,
    sections: list[str] | None = None,
    ic_min_pads: int = 5,
    fine_pitch_mm: float = 0.65,
    escape_min_pads: int = 8,
    angle_tol_deg: float = 1.0,
    plane_min_cover: float = 0.5,
    plane_layers: list[str] | None = None,
    include_outer_pours: bool = False,
    max_rows: int = 0,
) -> dict:
    """Report what a layout reviewer looks at, MEASURED from the board file.

    Read-only, no score, no weights: five rulers returning rows with ref,
    pad/net, mm coordinates and layer. For a routed board (decoupling also
    works unrouted). ``sections`` picks rulers:

    * ``decoupling`` - ``rows``: per IC power pin the nearest capacitor from
      its net to ground: ``cap``, ``dist_mm`` (pad centres), ``gap_mm``,
      ``same_side``, ``path {kind: tracks|pour|none, length_mm, vias}``;
      ``cap: null`` + ``finding`` when there is none. ``why_power``:
      ``pintype|poured_net|net_class|net_name``.
    * ``track_angles`` - ``board`` / ``per_net``: segments ``by_class``
      (``0|45|90|other``), ``corners_90``, ``corners_acute``,
      ``junctions_acute``, ``bends_45``, ``arcs``; ``corners`` rows ``{net,
      layer, at, angle_deg, kind, joint, covered_by}``; ``off_angle_segments``.
    * ``vias`` - ``per_net``; ``per_footprint`` (inside a courtyard:
      ``own_net_in_pad``, ``own_net_not_in_pad``, ``foreign``); ``rows``.
    * ``escape`` - ``parts`` with pitch <= ``fine_pitch_mm`` or an area array:
      ``pads_to_escape``, ``escaped``, ``not_escaped``; per pad ``how``
      (``track|via_in_pad|pour``) and ``exits {layer, heading_deg,
      straight_mm, ends, to_via_mm}``. Area arrays add ``rings`` and
      ``via_pattern`` (one repeated via offset = regular dogbones).
    * ``plane_signal`` - ``planes`` (inner layers whose zones cover >=
      ``plane_min_cover`` of the board, or ``plane_layers``) and ``rows``:
      tracks of a foreign net on one.

    ``counts`` covers the whole board. Read each section's ``heuristic`` and
    the result's ``blind_spots``: IC, power pin and plane are INFERRED from
    names, pin types and zones. These are report columns, not targets - do
    not optimise a count. Lists are complete; ``max_rows > 0`` cuts each and
    records ``truncated``. ``ok: False`` + ``reason`` on an unreadable board.
    """
    from silkrein.layout.authoring.pcb.board_craft import report_board_craft as _report
    return _report(pcb_path, sections=sections, ic_min_pads=ic_min_pads,
                   fine_pitch_mm=fine_pitch_mm, escape_min_pads=escape_min_pads,
                   angle_tol_deg=angle_tol_deg, plane_min_cover=plane_min_cover,
                   plane_layers=plane_layers, include_outer_pours=include_outer_pours,
                   max_rows=max_rows)


# Decisions behind it: SR-2550
@mcp.tool()
def report_bga_escape(
    pcb_path: str | None = None,
    fab_profile: str | None = None,
    spec: dict | None = None,
    pitch_mm: float | None = None,
    pad_mm: float | None = None,
    max_rows: int = 0,
) -> dict:
    """Report whether each BGA / area array can be escaped at the board's rules, and how.

    Arithmetic before any router runs, tested against KiCad DRC on stamped
    coupons. Read-only, no score. Per area-array part and per NET CLASS a
    ball of it is in (``parts[].nominal[class]``), every number shown
    (``checks``: ``need_mm``, ``actual_mm``, ``margin_mm``, ``formula``):

    * ``dogbone`` - a through via at the centre of four balls:
      ``pitch/sqrt2 - pad/2 - via/2 >= clearance`` and
      ``pitch/sqrt2 - pad/2 - drill/2 >= min_hole_clearance``.
    * ``via_in_pad`` - the via on the ball; ``permitted`` is the fab
      profile's ``supports_via_in_pad`` (``null`` = profile not given). An
      extra process: see ``via_in_pad_cost``.
    * ``channel`` - ``tracks`` passing between two balls
      (``track + 2 x clearance <= pitch - pad``).

    Each has ``fits``, ``binding`` (the rule that blocks it) and, when it
    does not fit, ``fix``: the smallest change that would - a via inside the
    board's floors, the profile's published floor, or another fab profile.
    ``parts[].rows`` is per ball from its ACTUAL neighbours: ``method``
    (``top_layer|dogbone|via_in_pad|blocked``), the via ``site`` in board mm,
    ``ring``, ``plane_net``. ``parts[].layers`` estimates the signal layers
    needed against the board's (an inner layer poured or declared
    ``power`` is not one). ``warnings`` are located messages;
    ``verdict`` is ``escapes|needs_via_in_pad|blocked``.

    Pass ``fab_profile`` or the ``spec`` the board was built from: a board
    file does not record its fab. Without ``pcb_path``, ``pitch_mm`` +
    ``pad_mm`` give the three verdicts for every fab profile at its default
    class and at its floors - a what-if table, no board.

    Read ``heuristic`` and ``blind_spots`` (through vias only; another part's
    pads as a box). ``ok: False`` + ``reason`` on an unreadable board or unknown
    profile.
    """
    from silkrein.layout.authoring.pcb import bga_escape
    if pcb_path is None:
        if pitch_mm is None or pad_mm is None:
            return {"ok": False, "reason": "pass pcb_path, or pitch_mm and pad_mm"}
        return bga_escape.escape_table([(pitch_mm, pad_mm)],
                                       [fab_profile] if fab_profile else None)
    return bga_escape.report_bga_escape(pcb_path, fab_profile=fab_profile, spec=spec,
                                        max_rows=max_rows)

