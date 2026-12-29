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
    """Grade an emitted board against a datasheet layout recipe (Phase 17 D6).

    Measures the *gradeable electrical* outcome of the recipe on ``pcb_path`` —
    NOT visual resemblance to the datasheet figure: per-companion pin→cap distance
    + closed-form **hot-loop mounting inductance**, and which of the recipe's
    per-net/per-layer pours landed. ``recipe`` is a bundled-library name
    (``"bq25622"``), a JSON path, or an inline recipe dict; ``spec`` is the same
    circuit dict you built the board from (used to resolve the recipe's pin
    functions to this design's refs/nets).

    Pass ``baseline_pcb_path`` (the same circuit built **without** the recipe) to
    get the anti-Goodhart verdict: ``beats_baseline`` is true only when the recipe
    board has a strictly lower hot-loop inductance and no fewer pours — i.e. it
    *improves the modeled electrical outcome*, the acceptance bar for a recipe.

    ``require_proximity`` (T2a) additionally gates ``beats_baseline`` on
    **absolute** datasheet proximity — at least 80 % of the recipe board's
    budgeted companions must land within their ``max_dist_mm``. This closes the
    loophole where a board whose caps all sit *out of budget* still passes on the
    relative loop/pour win alone. The ``comparison`` entries always report
    ``proximity_fraction`` + ``meets_datasheet_proximity`` regardless of the flag,
    plus the **floor-aware** ``proximity_or_floor_fraction`` /
    ``meets_datasheet_proximity_or_floor``: budgets physically below a cap's
    package floor (e.g. a 1.0 mm decap budget on a 2.5 mm package) that the placer
    nonetheless lands *at* the floor count as met, so geometry isn't read as a
    miss. Each companion grade carries ``proximity_floor_mm`` + ``floor_limited``.

    ``require_loop_area`` (T2b) additionally gates ``beats_baseline`` on the
    enclosed commutation-loop **area** (the recipe's Σ loop area must beat the
    baseline's) — the deeper anti-Goodhart metric, since the 1-D per-cap mounting
    loop *sum* can shrink while the enclosed loop stays large/ill-formed. The
    ``comparison`` entries always report ``hot_loop_area_mm2`` +
    ``loop_area_improved`` + ``loop_area_reduction_pct`` regardless of the flag.

    Returns ``{ok, grades: [...], comparison?: {...}}`` (one entry per matched IC).
    When the recipe pours copper *islands* (the datasheet VOUT/SW power islands),
    also returns ``pour_grades`` + ``pours_beat_unconstrained``: each island's DC
    current-spreading resistance vs the equivalent wide trace it replaces (the
    island's real job — IR drop / thermal), with the AC plane-cap anti-resonance
    flagged as a caveat. The grader is deterministic and needs no routing.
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


@mcp.tool()
def grade_datasheet_placement(
    pcb_path: str,
    spec: dict,
    recipe: "str | dict",
    ref: "str | dict | None" = None,
) -> dict:
    """Measure how closely a board's placement reproduces a datasheet layout
    **figure** — an angular-fidelity DIAGNOSTIC, not the quality bar (SR-1011).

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
    """Build a project, place it against the recipe's layout reference, and grade the
    result's angular fidelity — one call, place + score (Phase 19 D1).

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

    Returns the ``build_project`` result plus:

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
    res = _build_project(spec, out_dir, project_name=project_name,
                         place_board=True, layout_recipes=[recipe],
                         layout_recipes_hard=hard, **kw)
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
    """Derive a placement reference from a datasheet **layout figure** with a VLM
    (Phase 19 D2) — the "derive layout from a datasheet" half.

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
    """Grade a *routed* board against a datasheet layout recipe (Phase 17 E3/T6).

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

    Pass ``baseline_routed_pcb`` (the same circuit routed **without** the recipe)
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


@mcp.tool()
@records.writes_rules("out_path")
def place_board(
    spec: dict,
    out_path: str,
    refine: bool = False,
    placement: str = "cascade",
) -> dict:
    """Generate a sensible PCB floorplan from a circuit spec and emit a placed board.

    Runs the deterministic placement cascade — connectors anchored to board
    edges, parts clustered by ``subsystem``, decoupling caps snapped adjacent to
    the IC power pin named by ``decouples``, clusters ordered by signal flow
    (net ``direction``/``driver``), and courtyards legalized so nothing
    overlaps. Inter-part spacing reserves a routing channel sized from the
    board's design rules. Writes the placed ``.kicad_pcb`` to ``out_path``
    (which feeds straight into ``autoroute``) and returns the score delta.

    A spec with a ``placement`` block is placed by that and its netlist instead,
    whatever this says: ``docs/placement_brief.md``.

    ``placement`` selects the strategy: ``"cascade"``
    (default — the cascade above) or ``"global"``
    (force-directed global placement with self-tuning adaptive clearance —
    clean and 30–69 % shorter on small boards; ~39 % shorter with possibly one
    residual unrouted net on large boards).

    ``refine=True`` runs an additional hill-climb pass that lowers wirelength
    (HPWL) without trading up a hard tier or tightening the tightest cross-net
    routing channel — so the board stays routable. Off by default.
    ⚠ Don't pair ``refine=True`` with ``placement="global"`` on a large board —
    the refine re-compacts the spread seed and can undo the routability win.

    Returns ``{ok, path, board_score, legality, report}`` where ``board_score``
    is the tiered lexicographic score (constraint_violations / courtyard_overlaps /
    off_board_parts / keepout_violations + hpwl), ``legality`` is the physical
    verdict ``{legal, courtyard_overlaps, off_board_parts, locked_overlaps,
    locked_collisions}`` — two LOCKED parts whose drawn courtyards overlap or
    whose pads short are in ``locked_collisions`` and make ``legal`` false, even
    though the score files them under ``constraint_violations``; each
    ``locked_overlap`` note there carries ``kicad``: ``courtyards_overlap`` /
    ``pads_short`` / ``pads_clearance`` (KiCad DRC reports it — a short is
    pads of two nets overlapping or butted edge to edge; the last is an
    unconnected pad touching or on the other part's copper, or pads
    of two nets apart but closer than the board's net-class clearance rule
    — read from the ``.kicad_pro`` beside ``out_path`` — a ``clearance``
    error, with ``gap_mm`` / ``clearance_mm`` on the collision),
    ``pads_overlap`` (SR-2009: pads of both parts on the same lands on ONE net
    where a library footprint draws no courtyard (a catalog one always
    does) — a collision, not legal, and the one kind KiCad DRC does NOT report),
    ``spacing_only`` (only the placer's spacing envelopes overlap — no pads
    of two nets in contact or inside the clearance rule, none sharing lands,
    no drawn courtyards overlap; custom ``.kicad_dru`` rules are not
    modelled) or ``unjudged``. The
    notes say "spacing envelope" for the box they measure: pads + drawn
    courtyard, + silkscreen and Reference text for a through-hole part, grown
    0.25 mm a side — larger than ``F.CrtYd``. A LOCKED part with copper off a
    requested outline is not legal either (SR-1994): it counts in
    ``off_board_parts`` and is in ``legality.locked_off_board_parts`` with its
    ``finding`` (``pad_off_board`` / ``pad_over_edge``, as ``outline_fit`` has
    it); a locked part overhanging by its courtyard only (``courtyard_over_edge``
    — an edge connector) is listed there too but stays legal, and
    ``legality.locked_off_board`` counts each. For parts the placer may MOVE,
    ``legal`` is the stricter verdict (SR-1995): every overlap of their spacing
    envelope (pads + courtyard, grown 0.25 mm a side) counts in
    ``courtyard_overlaps`` and makes ``legal`` false, including pairs KiCad's
    ``courtyards_overlap`` DRC accepts. Each ``courtyard_overlaps`` note in
    ``board_score`` carries the same ``kicad`` label and
    ``legality.movable_overlaps`` gives the split ``{total, collisions,
    spacing_only, unjudged}`` — ``collisions`` is what KiCad DRC would report,
    plus any ``pads_overlap`` pair (above).
    ``report`` lists the cluster
    assignments, signal-flow order, edge-anchored connectors, snapped
    decouplers, any user-locked anchors, the resolved routing channel, and (when
    enabled) the refine summary.

    Reads a ``{out_path stem}.constraints.json`` sidecar if present (Phase 16).
    Each entry can pin a part to: an absolute pose (``x_mm``+``y_mm``
    [+``rotation_deg``]); a named board ``edge`` (``left``/``right``/``top``/
    ``bottom``, + ``edge_pos`` 0..1 along it — needs an explicit board outline);
    and/or a ``region`` ``[x0,y0,x1,y1]`` keep-in box. ``lock`` (default true)
    makes the point anchor hard (pinned exactly) vs soft (seeded, then arranged
    around); a region is always a hard keep-in. The rest of the board is laid out
    around the constrained parts. Infeasible constraints (two locked parts
    overlapping, a lock off the board, a keep-in escape) surface in the
    ``constraint_violations`` tier; the first two also in ``legality``.

    A clean floorplan has zero courtyard overlaps and zero off-board parts.
    With a requested outline (``board.size_mm`` / ``outline_polygon``) the result
    also carries ``outline_fit`` / ``outline_ok`` and any ``warnings`` (SR-1899): a
    pad left off the board makes ``ok`` False with a ``reason`` — the connectors
    are spread over the board's edges to fit (both strategies, SR-1914), and when
    they cannot, it says so. Parts that do not fit the outline are kept on the
    board and come back overlapping: that is ``ok`` False too (SR-1914), with the
    pairs in ``outline_fit.placement_overlap_refs``.
    Set the part metadata (``role``, ``subsystem``, ``decouples``, net
    ``direction``/``driver``) to steer the layout.
    """
    from silkrein.core.constraints import constraints_path_for, load_constraints
    from silkrein.layout.authoring.pcb.board_placer import place_board as _place
    from silkrein.layout.authoring.pcb_writer import parse_spec as _parse
    circuit = _parse(spec)
    cfg = _placer_config(placement, refine=refine)
    # Phase 16 A1: honour the ``{project}.constraints.json`` sidecar's
    # coordinate-bearing entries as hard placement anchors.
    constraints = load_constraints(constraints_path_for(out_path))
    result = _place(circuit, config=cfg, refine=refine if cfg is None else None,
                    constraints=constraints)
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
    from silkrein.layout.authoring.pcb import clearance_rules as _clr
    from silkrein.layout.authoring.pcb.outline_fit import (
        label_placement_notes,
        outline_verdict_for_placement,
    )
    _rules = _clr.for_board(res["path"], placed)
    _poly = placed.board.outline_polygon if placed.board is not None else None
    _holes = [c.polygon for c in placed.board.cutouts] if placed.board is not None else []
    out["legality"] = outline_verdict_for_placement(
        res, result.score, placed.parts, placed.nets, _poly,
        result.report.get("locked_anchors") or (), clearance=_rules, cutouts=_holes)
    if result.report.get("off_board"):       # #162: as build_pcb judges it
        out["legality"]["legal"] = False
    _fit = res.get("outline_fit")
    label_placement_notes(
        out["board_score"], result.score, placed.parts, placed.nets,
        None if _fit is None else (tuple(_fit["outline_mm"]), _poly, _holes), _rules)
    # SR-3528: a part left in a rule area that bars footprints is not legal.
    from silkrein.layout.authoring.pcb.placer_keepouts import placement_keepout_verdict
    _in_area = placement_keepout_verdict(out["legality"], placed)
    # #120: copper the placer could not bring in from the board's edge is said too.
    from silkrein.layout.authoring.pcb.floorplan.from_circuit import brief_warnings
    from silkrein.layout.authoring.pcb.placer_edge_guard import edge_warnings
    _said = [*brief_warnings(result.report), *(_in_area or ()),       # #162, SR-3528
             *edge_warnings(result.report)]
    if _said:
        res["warnings"] = [*res.get("warnings", []), *_said]
    for key in ("warnings", "outline_fit", "outline_ok", "reason"):
        if key in res:
            out[key] = res[key]
    out["ok"] = bool(res.get("ok", True))
    return out


@mcp.tool()
def grade_layout_considerations(
    pcb_path: str,
    spec: dict,
    recipe: str | dict,
    baseline_pcb_path: str | None = None,
) -> dict:
    """Score a board against the datasheet's **written layout considerations** —
    the manufacturer's stated rules.

    This is the **rule-primary placement gate**, and the one to reach for when the
    question is "does this layout follow what the manufacturer actually
    recommended". It is deliberately *not* a resemblance metric: rather than
    measuring how much the board looks like the datasheet **figure** (see
    :func:`grade_datasheet_placement` — a fidelity diagnostic, and a measured
    Goodhart proxy as a quality target), it enumerates the recipe's
    ``layout_considerations`` and grades each as a coordinate-free parametric
    predicate with its own budget.

    ⚠ **Read the provenance before you trust the score.** A rule is either
    *transcribed* — a numbered §-guideline read out of the datasheet text, with
    a ``cite`` — or *derived* (SR-1014): lifted mechanically from what the recipe
    already declares (``companions`` / ``keepout`` / ``hot_loop`` / ``pours``),
    with no datasheet text behind it. Both grade the same way, so the result
    reports ``n_transcribed`` / ``n_derived`` and each check carries ``derived``.
    A board that passes an all-derived grade satisfies **the recipe's own
    metadata**, which is a much weaker claim than datasheet compliance. The
    rules graded are:

    * ``loop_min``   — hot-loop mounting INDUCTANCE vs the overshoot budget
      ``L_max = ring·VIN·t_edge/I``
    * ``decouple``   — bypass-cap proximity to its pin + the device-pin loop
    * ``isolation``  — min pad↔pad clearance, the sensitive net ↔ the noisy node
    * ``path_short`` — the power path's MST length vs the courtyard-touch floor
    * ``node_min``   — switching-node copper span (small node ⇒ low radiated EMI)
    * ``plane`` / ``thermal`` — inner return plane present; via field under the
      dissipating pad

    Route-free for the placement tier (reads placed pads only). The copper-tier
    rules report ``applicable=False`` on a placement-only board with no vias or
    zones, so a floorplan is never failed for copper it was never meant to carry —
    and a consideration whose roles don't resolve on this circuit is likewise
    reported ``applicable=False`` **with a reason, never silently dropped**.

    ``spec`` is the circuit dict the board was built from (resolves the recipe's
    pin functions to this design's refs/nets). ``recipe`` is a bundled-library
    name (``"lmr33630"``), a JSON path, or an inline recipe dict. Pass
    ``baseline_pcb_path`` (the same circuit placed another way) for the per-rule
    delta.

    Returns ``{ok, part, grades: [...]}`` — one grade per matched IC, each with
    ``mean`` / ``placement_mean`` (weighted compliance in [0,1], 1 = meets the
    budget), ``rule_scores``, ``misses``, and the full per-rule ``checks`` list
    (``measured`` / ``unit`` / ``threshold`` / ``margin`` / ``weight`` /
    ``satisfied`` / ``cite`` / ``detail``). A recipe carrying **no**
    ``layout_considerations`` grades zero rules — check ``n_rules`` before reading
    a mean of ``None`` as a pass.

    To *place* against these rules rather than only score, use
    ``build_project(..., place_considerations=True)`` or :func:`place_by_rules`.
    """
    from silkrein.layout.authoring.recipes.considerations_report import grade_considerations

    return grade_considerations(pcb_path, spec, recipe, baseline_pcb_path)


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
    """Build the board ``n_seeds`` ways and keep the floorplan that best complies
    with the datasheet's written layout rules — **gold-free** selection.

    The placement refine is a stochastic annealer, so one seed is a *sample*, not
    a guarantee: on dense boards the same spec scores well on some seeds and fails
    the rules on others (and simply cranking restarts makes it worse — it enters
    the global-recompaction regime). The good basin is reliably reachable; it has
    to be **selected**. This builds across ``refine_seed`` 0…n-1 with the
    considerations objective on, scores each with
    :func:`grade_layout_considerations`'s scorer, and returns the winner. It reads
    **no hand reference** — selection is by the manufacturer's rules, not by
    resemblance to a gold. This is how a board would actually ship: try a few
    floorplans, keep the best by your quality metric.

    ``select_by_routability`` (OPT-IN, default off) makes selection LEXICOGRAPHIC —
    physical acceptability, then routability, then the rule score — so the rule
    score only arbitrates among equally-routable candidates. This matters: a score
    win can *cost* routability (a +0.22 intent lever regressed Freerouting
    unrouted 7→8 and 8→14, ×3 interleaved). The candidate set doubles to
    {seeds} × {side-hint strip off, on}. ``True``/``"fr"`` arbitrates with a real
    Freerouting probe (**~30–60 s per candidate** — budget for it);
    ``"occupancy"`` uses the router-free escape-corridor signal (~ms, research
    grade); ``"krt"`` is research-only and is measured *unable* to rank the known
    arms. An absent arbiter toolchain degrades to rule-score selection rather than
    raising. ``routability_kwargs`` passes through to the arbiter (e.g.
    ``{"route_nets": ["*", "!GND"]}`` on ground-poured boards).

    ``nuisance_k`` (OPT-IN, default 0; SR-1722) replaces the seed axis with one that
    actually varies the board. It builds ``nuisance_k`` near-equivalent spacing
    variants × both pack orders (``cluster_gap_mm`` / ``rel_anchor_gap_mm`` /
    ``grid_mm``, each within a designer-equivalent range, on top of the recipe's
    own refine). It drops any variant that is physically worse than the default
    or grades more than 0.02 below it, routes the rest with a **Freerouting**
    probe, and adopts the least-unrouted, but only if it beats the default
    outright. Measured on the four frontier boards (independent FR judge, DRC in
    place): unconnected 8→3, 8→3, 4→3 and 6→2, all with 0 DRC errors.
    **Budget 3–30 min per board**, since FR is one user per box. The result
    carries ``adopted``, ``chosen`` and the full ``candidates`` census; ``n_seeds``
    and ``select_by_routability`` are ignored on this path.

    Returns ``{ok, path, seed, placement_mean, grade, all_seed_means,
    strip_side_hints?, routability?}``. ``all_seed_means`` is the full spread over
    every candidate — read it before trusting the winner: a tight spread means the
    seed didn't matter, a wide one means single-seed builds of this board are a
    coin flip.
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
    """Close the place → route → adjust loop on an EMITTED board (SR-1452).

    **``strategy``** — ``"nudge"`` (default; everything below): one small part
    at a time, 0.5–2 mm, accepted iff KRT's ``placement_bound`` set shrinks.
    ``"quench"``: router-in-the-loop repair
    — route, take the FAILED and BLOCKER nets off the router's frontier
    analysis, micro-move the parts that own their pads (nudge / 90° / swap),
    re-route — under OUR constraints: every IC locked (by pad count, plus
    ``lock_refs``), and a round kept only if DRC in place against the board's
    ORIGINAL rules does not rise AND the recipe grade (``recipe`` = library name
    or dict; needed for the gate) does not fall below the input's. Measured
    2026-09-06 on bq25622: the loop without the gate closed SDA by moving L1 8 mm
    and the datasheet grade fell 1.000 → 0.968; the gate is what refuses that
    trade. ``max_rounds`` bounds it; the result carries ``rounds_run``,
    ``stopped_because``, per-round ``verdicts`` (floor, mean, why; ``kept``:
    the round stayed — ``accept`` also passes the input and rounds that did
    not beat the best, SR-2162), ``moved`` (ref → from/to) and ``baseline`` /
    ``final`` (floor + grade; ``zones_to_refill``: zones a move left unfilled).
    ``grade_tolerance`` is how much ``placement_mean`` a round may cost
    (default 0.005): on bq25622 every SDA-closing round cost 0.03–0.05, so at
    the default the loop returns the input unchanged; raise it to take the
    trade. The loop is SilkRein's own (#908): it needs KRT only to route;
    ``available: False`` without one. Out of time, it returns the best so far.
    ``no_movable_target``: no part on the open nets may move.

    ``diagnose_routability`` tells you a net is *placement-bound* — boxed in by
    static obstacles, so no router can ever close it and the **placer** must
    move something. This tool acts on that diagnosis: per round it takes the
    placement-bound set, nudges one offending small part to open a channel,
    re-probes with the real KRT router, and **keeps the move only if the probe
    strictly improves** ``(placement_bound_nets, unconnected_pads)``. The router
    is the accept gate, so there is no proxy to game.

    REGIME — this is a **local un-boxing repair**, not floorplan selection. It
    relocates small parts (< 8 pads) around fixed anchor ICs by 0.5-2 mm, one at
    a time. To choose among whole floorplans use ``place_board`` /
    ``grade_layout_recipe``.

    ⚠ SR-1456 re-read SR-308's "KRT is measured DEAD as a candidate-selection
    arbiter". Re-measured on the SR-1012 arms, that is a **router disagreement,
    not a KRT defect**: KRT routes every lmr33630 arm FR fails on, so its probe
    ties on exactly the pairs FR separates. The rule that survives is about
    MATCHING, not ranking — *the probe used as a placement oracle must be the
    production router*. A KRT probe is a bad oracle for an FR route and the
    right oracle for a KRT route.

    Run it on the board the router will actually see — the ``build_project``
    output with its recipe keepouts and stamped copper. A bare ``build_pcb``
    re-emit does not reproduce that copper and diagnoses a different board
    (measured: the genuine bq25622 shows 2 placement-bound nets in the
    ``build_project`` pcb and 0 when re-emitted bare).

    ``spec`` is the circuit dict you built ``pcb_path`` from — it resolves each
    ref's footprint geometry (pad count, courtyard) and net membership.
    ``pcb_path`` is never modified; an improved board is written to ``out_pcb``
    (default ``<stem>.route_refined.kicad_pcb``) only when a move is accepted.

    BOUNDED, and it tells you which bound bit. ``max_rounds`` caps accepted-move
    rounds, ``max_probes`` caps total KRT probes (~1-2 s each), ``time_budget_s``
    caps wall clock. ``stopped_because`` is the verdict to read first:

    * ``converged`` — zero placement-bound nets left.
    * ``local_optimum`` — no single move improves the probe: congestion,
      not boxing. Re-place or re-route, don't retry.
    * ``drc_unchecked`` — KiCad could not check it: see ``reason``.
    * ``round_cap`` / ``iter_cap`` / ``time_cap`` — a bound bit. The search was
      **truncated**: raise the bound and re-run before concluding the board
      is stuck.

    ``drc_guard`` (default on) runs ``kicad-cli pcb drc`` on each would-commit
    candidate and rejects any with a new non-cosmetic error
    (``drc_rejected``) or no check (``drc_unchecked``). ``route_nets`` defaults to
    ``["*", "!GND", "!PGND"]`` — poured grounds are not routed as tracks.

    Returns the structured before/after delta: ``{available, accepted, rounds,
    iterations, stopped_because, before, after, placement_bound_before,
    placement_bound_after, moves, drc_rejected, probe_rules, out_pcb}``. When
    KRT is missing it returns ``available=False`` with a reason rather than
    failing — the diagnosis is advisory. Check ``routability_diagnostics``
    first.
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

@mcp.tool()
def describe_placement_context(
    spec: dict,
    pour_power_planes: bool = False,
    generate_stitching: bool = False,
) -> dict:
    """What to know BEFORE placing a board yourself — from the spec, no board needed (SR-1892).

    Call this once, first. It answers what every agent in SR-1883 spent a build
    discovering: where each footprint's origin sits, where its pads are, how
    big its courtyard is, what the routing rules are, and which layers carry a
    pour.

    Returns ``{ok, frame, courtyard_clearance_mm, courtyard_box, footprints,
    parts, net_classes, net_classes_source, board, consequences}``:

    * ``courtyard_box`` — ``{includes_clearance: true, note}``.
      ``footprints[].courtyard`` ALREADY INCLUDES ``courtyard_clearance_mm`` on
      every side: do not add it again, two boxes that touch are legal.
    * ``footprints[name]`` — one entry per DISTINCT footprint: ``refs`` using
      it; ``mount`` (``smd``/``tht``); ``origin`` — ``center``, ``pad<N>`` (a
      pin header's origin is pin 1, so the body extends one way from the point
      you place) or ``offset``; ``body_center`` (footprint-local);
      ``courtyard`` ``[x0, y0, x1, y1]`` relative to the origin — the placer's
      keep-apart box: pads + ``courtyard_clearance_mm``, never inside the drawn
      courtyard (a THT part's box also covers its silk and text), so
      two boxes may touch; ``kicad_courtyard`` — the drawn outline itself, no
      clearance, which is what ``check_placement`` and KiCad DRC grade for
      overlap (absent when the footprint draws none); ``pad_rows`` for
      regular runs (``{pads: "1-14", at,
      step, size}``) and ``pads`` ``{number: [x, y, w, h]}`` for the rest;
      ``drill`` for through pads. All in ``frame``: footprint-local mm at
      rotation 0, y down; ``world = at + R(-rot)·local``.
    * ``parts[ref]`` — ``{pad: net}``.
    * ``net_classes[name]`` — ``track``, ``clearance``, ``via``
      ``[diameter, drill]`` and member ``nets`` as the build emits them (after
      the fab-floor clamp, reported in ``netclass_fab_clamps``).
    * ``board`` — ``layers``; ``size_mm`` ``[w, h]`` and ``outline``
      ``{source, rect_mm: [x0, y0, x1, y1]}`` in board coordinates when the
      spec fixes one (``source`` is ``size_mm`` or ``outline_polygon``; a
      polygon also returns its vertices and ``size_mm`` is its bounding box).
      ``size_mm: null`` with ``outline.source: "none"`` means the spec fixes
      NO outline — Edge.Cuts will follow the parts — not that it is unknown;
      ``fab_profile``, ``min`` (fab floors
      incl. ``edge_clearance``), ``pours`` — what ``generate_pours=True`` would
      pour, ``[{net, layers}]`` — and ``power_nets``.
    * ``consequences`` — what the pours imply, stated plainly. On a 2-layer
      board GND is poured on B.Cu ONLY: every SMD GND pad needs a via and room
      for one beside the pad.

    ``pour_power_planes`` / ``generate_stitching`` mirror the ``build_project``
    flags of the same name, so the pours described are the ones you will get.
    ``ok: False`` with ``reason`` when the spec does not parse.
    """
    from silkrein.layout.authoring.pcb.placement_context import (
        describe_placement_context as _describe,
    )
    return _describe(spec, pour_power_planes=pour_power_planes,
                     generate_stitching=generate_stitching)


@mcp.tool()
def check_placement(
    pcb_path: str,
    spec: dict | None = None,
    run_drc: bool = True,
) -> dict:
    """Is this placement LEGAL, and exactly where is it not (SR-1892)? No score.

    Run it after placing, before routing. Everything is reported with
    refs and board coordinates (mm), worst first:

    * ``courtyard_overlaps`` — ``{refs: [a, b], depth_mm, at, method}`` on the
      drawn outline (``bbox``: it does not close).
    * ``pad_conflicts`` — pads of different nets that overlap (``short``) or
      sit under the board's minimum clearance (``clearance``): ``{kind, pads,
      nets, gap_mm, at}``.
    * ``outside_outline`` — ``{ref, at, finding, sides: {left|top|right|bottom:
      mm past the edge}}``. ``pad_off_board`` / ``pad_over_edge`` are errors;
      ``courtyard_over_edge`` (every pad inside) is a warning — right for a
      connector that overhangs its edge, a body off the board otherwise. KiCad
      DRC does NOT report any of these.
    * ``pth_in_courtyard`` — a drilled pad inside another part's courtyard.
    * ``footprints_in_keepout`` — a courtyard in a rule area barring footprints
      (the board's or a part's own): ``{ref, keepout, keepout_of, side}``.
    * ``decouplers`` (with ``spec``) — cap-to-pin mm; ``far`` (> 3 mm) warns.
    * ``drc`` — ``kicad-cli pcb drc`` errors of the kinds a placement owns
      (``clearance``, ``hole_clearance``, …): ``{ran, rules, errors, by_kind,
      listed_above, items: [{kind, items, at, need_mm, actual_mm}]}``. One
      listed above is counted, not repeated. ``footprint_internal`` (+
      ``_count``, ``_refs``, ``_note``): errors whose items all belong to one
      footprint — no placement fixes them; one warning per ref, not an error.
    * ``ratsnest`` — ``{crossings, length_mm, excluded_nets, warn_above_crossings,
      warning}`` with poured nets excluded. ``warning`` is a gross-quality flag
      for a placement nobody has looked at, NOT a ranking signal: it does not
      predict the routed outcome. Do not optimise it.
      ``advisory`` — ``{name: "ratsnest_crossings_per_edge", value, norm:
      {capable_typical, capable_highest, automatic_lowest}, warn_above,
      far_above_norm, advisory: true, calibrated_on, extrapolated, note}`` —
      that flag per edge, on 48 routed placements: agent 0.3–1.7, automatic
      3.1–10. Below ``warn_above`` lower is not better.

    ``legal`` is true when ``errors == 0`` and nothing is in ``unchecked``.
    Pass ``spec`` (the circuit the board was built from) so the outline check
    uses the build's own footprint geometry. Reads KiCad 10-saved boards (no
    net table). ``ok: False`` with a
    ``reason`` when the board cannot be read — never an empty success.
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
    """Do the tracks fit where they have to go? Route-free, local, no score.

    The arithmetic an agent otherwise does by hand on a placed board:

    * ``sides`` — per side of every multi-pin SMD part: ``part``, ``side``
      in the BOARD frame (``left``/``top``/``right``/``bottom`` of the board
      as the part is placed — a rotated IC's footprint-left is not the
      board's left; ``footprint_side`` keeps the footprint's own name),
      ``faces`` (the same as a direction: ``+x``/``-x``/``+y``/``-y``, y
      down), ``pins`` ``[first, last]``, ``signals`` (pins that must leave),
      ``local`` (pins that end on a part right in front), ``poured``,
      ``unconnected``, ``edge_mm`` when the board edge is within ``depth_mm``,
      and ``gaps`` between the named obstacles within ``depth_mm`` of the pad
      row: ``{between: [a, b], at, width_mm, need, need_mm, fit, pins, fits}``
      — ``need`` tracks must pass, ``fit`` fit at the Default class,
      ``need_mm`` is their real widths plus clearances. ``"open"`` marks an
      unbounded end.
      ``gaps_state`` says what an empty ``gaps`` means: ``clear`` — analysed,
      no pad copper within ``depth_mm`` in front of the row (it says nothing
      about what stands further out: read ``fans``); ``no_signals`` — no pin
      on this side has to leave; ``walled`` — obstacles cover the whole row.
      ``listed`` when ``gaps`` has rows.
      ``fans`` — present when the side sends 3 or more signals to one other
      part (an MCU side to the header it feeds): ``{to, signals, pins,
      in_fan: [{ref, crosses}]}``. ``in_fan`` names every part with pad
      copper inside the region those connections span, and how many of them
      pass straight over it; ``[]`` means analysed and empty.
    * ``via_room`` — ``needs_via`` (SMD pads on a poured net with no pour on
      their own layer) and ``blocked`` (those with no legal via site within
      ``via_reach_mm``).
    * ``power_pins`` — each IC power pin: ``enclosed`` (both neighbours are
      signals that must fan out past it — a property of the pinout, the same
      on every placement; nothing to fix), ``via_room``, the ``nearest``
      same-net pad of another part (its capacitor) and ``dist_mm`` (the field
      a placement changes).
    * ``pin_order`` — an IC against each part sharing >= ``min_shared_nets``
      signal nets: ``crossings`` among those straight pin-to-pin connections
      now; ``by_rotation`` — the same count with the neighbour turned about
      its own centre by each angle (``"0"`` is now; a header is only offered
      180), so equal numbers mean the rotation does not matter;
      ``crossing_nets`` ``{net: crossings it is in}``; ``detour`` — the
      fewest nets that, taken round a part or to another layer, leave the
      rest crossing-free (seven crossings on one net are one detour);
      ``forced`` — the fewest crossings the two pinouts allow on one layer
      with tracks going round the parts: no rotation or move goes below it,
      so only ``crossings - forced`` is the placement's to remove
      (``forced_by`` names the nets); and ``rotate`` ``{ref, by_deg,
      crossings, d_length_mm}`` when a turn strictly reduces the count.

    It never suggests exchanging parts. A suggested rotation is not checked for
    legality — rebuild and run ``check_placement``. Obstacles are pad copper on
    one layer and nothing is routed, so ``fits: false`` means "count again
    here", not "unroutable". ``ok: False`` with ``reason`` when the board
    cannot be read.
    """
    from silkrein.layout.authoring.pcb.placement_channels import (
        report_placement_channels as _report,
    )
    return _report(pcb_path, depth_mm=depth_mm, via_reach_mm=via_reach_mm,
                   min_shared_nets=min_shared_nets)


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
    """What a layout reviewer looks at, MEASURED from the board file (SR-2545).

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


@mcp.tool()
def report_bga_escape(
    pcb_path: str | None = None,
    fab_profile: str | None = None,
    spec: dict | None = None,
    pitch_mm: float | None = None,
    pad_mm: float | None = None,
    max_rows: int = 0,
) -> dict:
    """Can each BGA / area array be escaped at the board's rules, and how (SR-2550)?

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

