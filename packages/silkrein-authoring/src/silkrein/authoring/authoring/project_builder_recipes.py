"""Stage 3 of ``build_project`` (SR-1668): the datasheet layout recipes, compiled into the
anchors, emitter flags and stamp bounds the placement and board stages consume.

:func:`_compile_layout_recipes` orchestrates :func:`_recipe_placer` (the placer a bound
recipe builds), :func:`_recipe_flags_and_bounds` (the emitters it turns on and the ICs each
strategic stamp is armed for), :func:`_recipe_report` and :func:`_objective_report` (SR-1224).
The result rides in :class:`_RecipePlan`.
"""
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.
# SR-604: these moved out of this module's own body into sibling modules; the
# call sites below are unchanged.

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    pass
from silkrein.authoring.authoring.project_builder_options import _BuildOptions

# Default "wide" width when a wide_net gives no explicit ``width_mm`` — a modest
# multiple of the fab default track. Kept conservative (2×) so the fallback stays
# routable on dense fine-pitch escapes; a curated recipe should set ``width_mm``.



# Figure-anchor weight for the default datasheet-intent placement refine (cost
# per mm of drift from the figure-faithful cascade seed). The measured knee with
# the real-loop gate on: holds the datasheet figure (tps61235 fig39 ≤ 3°, DRC
# clean) while no-figure recipes still take the rubric gain.
_INTENT_ANCHOR_W = 0.2




@dataclass(frozen=True)
class _RecipePlan:
    """What the datasheet layout recipes ask of the rest of the build (SR-1668 stage 3):
    placement anchors, per-net pours, the ICs each strategic stamp is armed for, width
    overrides, keep-outs — all ``None`` when no recipe bound — plus the ``layout_recipes``
    report the stamps append to and the objective warnings."""
    constraints: object = None
    pour_specs: object = None
    wide_via_bounds: object = None
    return_bounds: object = None
    sense_bounds: object = None
    vip_fanout_bounds: object = None
    thermal_bounds: object = None
    inner_link_bounds: object = None
    hot_loop_bounds: object = None
    stub_bounds: object = None
    wide_escape_bounds: object = None
    width_overrides: object = None
    keepouts: object = None
    inner_escape_nets: object = None
    #: SR-1902 — the refs of the recipes' ``gnd_stitch`` companions, in recipe
    #: order: the pads a ``"targeted"`` stitch serves first.
    stitch_priority_refs: object = None
    #: SR-1902 — the bound recipes with a ``gnd_stitch`` companion, kept so the
    #: board tail can fall back to per-cap return vias when the stitch grid has
    #: a single GND pour to work with (``return_vias=None``, the default).
    gnd_stitch_bounds: object = None
    #: #163 — the ground-pour decision (``ground_pour_default``), for the board tail.
    ground_pour: object = None
    report: dict = field(default_factory=dict)
    objective_warnings: list = field(default_factory=list)


def _recipe_placer(opts: _BuildOptions, compiled, circuit) -> tuple[object, dict | None]:
    """Stage 3a — the placer a bound recipe builds when the caller passed none: the
    considerations objective, the datasheet-intent objective, or a bare config carrying the
    back-side / cluster knobs. Returns ``(placer, intent_objective_report)``."""
    from silkrein.layout.authoring.pcb.placer_types import CASCADE
    # #162: the cascade asked for by name gives way to a recipe's own placer, as the default does
    placer = None if opts.placer is CASCADE else opts.placer
    place_considerations = opts.place_considerations
    place_intent = opts.place_intent
    relocate_backside = opts.relocate_backside
    refine_anneal = opts.refine_anneal
    refine_seed = opts.refine_seed
    cluster_output_caps = opts.cluster_output_caps
    rank_wrap_overflow = opts.rank_wrap_overflow
    strip_unreliable_side_hints = opts.strip_unreliable_side_hints
    loop_orient_trial = opts.loop_orient_trial
    cluster_rotation = opts.cluster_rotation
    # §11 pt 6: a recipe that declares a ``side="opposite"`` companion (the
    # BTST boot cap) wants it on the BACK — the datasheet move (the bq25622
    # gold places C8 on B.Cu, vias to BTST/SW). Honor that by DEFAULT for a
    # recipe-driven build; an explicit ``placer`` keeps the caller in control
    # (pass ``BoardPlacerConfig(backside_opposite=False)`` to force front).
    # Only the opposite companion's layer changes — ``placer=None`` and
    # ``BoardPlacerConfig()`` place every other part byte-identically (the
    # backside path is DRC-clean + routing-capstone-proven; was opt-in while
    # the mirror/via handling matured, now the default the recipe asks for).
    _wants_backside = any(
        getattr(bc, "side", "") == "opposite"
        for b in (compiled.bound or []) for bc in b.companions)
    # Density-driven back-side relocation (opt-in, ``relocate_backside``): the
    # eligibility classifier picks the non-critical parts (config/strap/pull-up
    # resistors, bulk caps) to move to B.Cu, freeing top-side channels for the
    # critical nets (the inductor's output trace on max38641). Default OFF ⇒
    # empty set ⇒ byte-identical. Computed from the bound recipe; ordered
    # least-critical-first (the placer keeps each part's 2-D pose, flips layer).
    _backside_relocate = frozenset()
    if relocate_backside and compiled.bound:
        from silkrein.layout.authoring.pcb.backside import select_backside_relocations
        _backside_relocate = frozenset(
            select_backside_relocations(compiled.bound, circuit))
    # Datasheet-intent placement (``place_intent``, DEFAULT ON for recipe
    # builds): optimize the floorplan against the recipe's intent rubric
    # (hot-loop area, companion proximity, side-of-IC, isolation) via the
    # placer's ``refine_objective="intent"`` pass, made SAFE TO DEFAULT by two
    # guards measured to be jointly necessary (design/place_intent_*):
    #   • figure-anchor regularizer (``intent_anchor_w``) — keeps parts on the
    #     recipe's datasheet figure (side_hint/datasheet_ref/intent_ref), so
    #     the refine doesn't degrade figure-angle fidelity or drift a pad into
    #     a locked pour-tie/force-path corridor (DRC);
    #   • real-loop gate (``intent_loop_gate``) — a hard non-worsening tier on
    #     the *real* commutation-loop inductance (the recipe-grader measure,
    #     not the rubric's loop term, which is anti-correlated with it), so the
    #     refine never trades the hot loop for rubric score.
    # Together: figure preserved, DRC clean, hot loop ≥ cascade seed, and the
    # placement score still improves (bq/adp). ``place_intent=False`` ⇒ the
    # plain HPWL cascade. An explicit ``placer`` keeps the caller in control.
    # ``_intent_objective_report`` rides into recipe_report below (phase19's
    # multi-IC reporting). The intent placer is built ONLY when the caller did
    # not pass an explicit ``placer`` — an explicit placer keeps the caller in
    # control. (The genuine ground-truth routes pre-stamp strategic copper
    # against their OWN placement and pass an explicit placer; an intent refine
    # forced on top moves the parts out from under that copper and breaks the
    # route — the phase19-merge regression this gate fixes.)
    _intent_objective_report = None
    if circuit.placement is not None:      # #162: its placer has no such objective
        place_considerations = place_intent = False
    if placer is None and place_considerations and compiled.bound:
        # Fine-arrangement path: optimise the GATE's placement scorer directly
        # (un-anchored) + the coarse re-side move. Built only for ICs whose
        # recipe carries layout_considerations; falls back to the intent path
        # for the rest. Selection by the real file scorer happens in place_best.
        from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
        from silkrein.layout.authoring.pcb.considerations_objective import (
            build_considerations_plan,
        )
        _cplans = [build_considerations_plan(b, circuit) for b in compiled.bound]
        _cplans = [p for p in _cplans if not p.is_empty()]
        if _cplans:
            placer = BoardPlacerConfig(
                refine=True, refine_objective="considerations",
                considerations_plan=_cplans, reside_move=True,
                refine_anneal=refine_anneal,
                backside_opposite=_wants_backside,
                backside_relocate_refs=_backside_relocate,
                cluster_output_caps=cluster_output_caps,
                rank_wrap_overflow=rank_wrap_overflow,
                strip_unreliable_side_hints=strip_unreliable_side_hints,
                refine_seed=refine_seed,
                loop_orient_trial=loop_orient_trial,
                cluster_rotation=cluster_rotation)
            _intent_objective_report = {
                "objective": "considerations", "plans": len(_cplans),
                "ics": [getattr(p, "ic_ref", None) for p in _cplans]}
    if placer is None and place_intent and compiled.bound:
        from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
        from silkrein.layout.authoring.pcb.intent_objective import build_intent_plan
        # One IntentPlan per bound IC (phase19 R4 multi-IC). board_placer treats
        # a single plan and a list-of-one identically, so single-IC corpus
        # boards stay byte-identical to the prior bound[0] behavior.
        _plans = [build_intent_plan(b, circuit) for b in compiled.bound]
        _plans = [p for p in _plans if not p.is_empty()]
        if _plans:
            placer = BoardPlacerConfig(
                refine=True, refine_objective="intent",
                intent_plan=_plans, backside_opposite=_wants_backside,
                backside_relocate_refs=_backside_relocate,
                cluster_output_caps=cluster_output_caps,
                rank_wrap_overflow=rank_wrap_overflow,
                strip_unreliable_side_hints=strip_unreliable_side_hints,
                intent_anchor_w=_INTENT_ANCHOR_W, intent_loop_gate=True,
                refine_seed=refine_seed,
                loop_orient_trial=loop_orient_trial,
                cluster_rotation=cluster_rotation)
            _intent_objective_report = {
                # SR-1010: name the objective so a caller can tell the
                # figure-anchored rubric from the rule-primary one (the
                # considerations branch above already sets this key).
                "objective": "intent",
                "plans": len(_plans),
                "ics": [getattr(p, "ic_ref", None) for p in _plans]}
        elif (_wants_backside or _backside_relocate or cluster_output_caps
              or rank_wrap_overflow or strip_unreliable_side_hints
              or cluster_rotation):
            placer = BoardPlacerConfig(
                backside_opposite=_wants_backside,
                backside_relocate_refs=_backside_relocate,
                cluster_output_caps=cluster_output_caps,
                rank_wrap_overflow=rank_wrap_overflow,
                loop_orient_trial=loop_orient_trial,
                cluster_rotation=cluster_rotation,
            strip_unreliable_side_hints=strip_unreliable_side_hints)
    elif placer is None and (_wants_backside or _backside_relocate
                             or cluster_output_caps or rank_wrap_overflow
                             or strip_unreliable_side_hints
                             or loop_orient_trial or cluster_rotation):
        from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
        placer = BoardPlacerConfig(
            backside_opposite=_wants_backside,
            backside_relocate_refs=_backside_relocate,
            cluster_output_caps=cluster_output_caps,
            rank_wrap_overflow=rank_wrap_overflow,
            loop_orient_trial=loop_orient_trial,
            cluster_rotation=cluster_rotation,
            strip_unreliable_side_hints=strip_unreliable_side_hints)
    return (opts.placer if placer is None else placer), _intent_objective_report


def _recipe_flags_and_bounds(opts: _BuildOptions, compiled) -> tuple[_BuildOptions, _RecipePlan]:
    """Stage 3b — the emitters a recipe turns on (OR-ed into the caller's knobs and handed
    back through ``replace``) and the ICs each strategic stamp is armed for, gated on the
    caller's per-stamp knobs and on whether a GND plane is actually poured (BUG C)."""
    switcher_keepouts, crosstalk_rules, generate_pours = (
        opts.switcher_keepouts, opts.crosstalk_rules, opts.generate_pours)
    pour_power_planes, generate_stitching, return_vias = (
        opts.pour_power_planes, opts.generate_stitching, opts.return_vias)
    wide_net_vias, sense_vias, via_in_pad_fanout = (
        opts.wide_net_vias, opts.sense_vias, opts.via_in_pad_fanout)
    thermal_via_field, inner_links, hot_loop_wiring = (
        opts.thermal_via_field, opts.inner_links, opts.hot_loop_wiring)
    pin_escape_stubs, wide_net_escapes = (
        opts.pin_escape_stubs, opts.wide_net_escapes)
    recipe_pour_specs = recipe_wide_via_bounds = recipe_return_bounds = None
    recipe_sense_bounds = recipe_vip_fanout_bounds = recipe_thermal_bounds = None
    recipe_inner_link_bounds = recipe_hot_loop_bounds = recipe_stub_bounds = None
    recipe_wide_escape_bounds = recipe_keepouts = recipe_inner_escape_nets = None
    switcher_keepouts = switcher_keepouts or compiled.wants_keepout
    crosstalk_rules = crosstalk_rules or compiled.wants_keepout
    # session 7: the recipe's explicit keep-out victims (e.g. SDA/SCL away
    # from SW) — threaded into the keep-out zone so the datasheet rule is
    # honored (the generic detector's sensitive set omits a digital bus).
    recipe_keepouts = compiled.keepout_specs or None
    # D5: an explicit per-net/per-layer pour list (the datasheet plane stack)
    # supersedes the generic GND/power-plane flags; otherwise fall back to them.
    if compiled.pour_specs:
        recipe_pour_specs = compiled.pour_specs
    else:
        generate_pours = generate_pours or compiled.wants_pours
        pour_power_planes = pour_power_planes or compiled.wants_power_plane
    # BUG C — a ``gnd_stitch`` GND via only makes sense when there is a GND
    # PLANE to land it in. On a plane-less build (the default 2-layer board:
    # generate_pours off + no GND-role pour spec) the stitch/return vias have
    # nothing to tie down to — Freerouting leaves them dangling and the route
    # stalls (tlv70033: 22→18 unconnected WITH them, 22→0 without). So gate
    # the recipe's gnd_stitch realisation on whether a GND plane is actually
    # poured for THIS build; when none is, GND routes as ordinary traces and
    # no orphan vias are stamped. ``generate_pours`` / ``recipe_pour_specs``
    # are settled above, so this reads their final values.
    from silkrein.authoring.authoring._pour_gate import gnd_plane_poured
    _gnd_plane = gnd_plane_poured(
        generate_pours=generate_pours, pour_specs=recipe_pour_specs)
    # T3: with return_vias on, the recipe's gnd_stitch is realized as per-cap
    # return vias (datasheet-correct + DRC-clean under the route), so DON'T
    # also force the board-wide stitch grid (its vias collide with the switch
    # pad on a routed board). An explicit generate_stitching=True still wins.
    # The recipe-driven stitch grid only fires when a GND plane is poured.
    if not return_vias:
        generate_stitching = generate_stitching or (
            compiled.wants_stitch and _gnd_plane)
    # F2/E5: bridge inner-layer wide-net islands (opt-in). The bridging vias
    # are stamped AFTER emit through the DRC-filtered generate_wide_net_vias
    # (E5) — the pre-E5 inline emit was geometry-only and dropped a bridge via
    # on the IC's fine-pitch switch pad (the WQFN-HR-18 SW pad short). Off ⇒
    # the In2 island still needs the post-build generate_wide_net_vias step.
    if wide_net_vias and compiled.wide_via_specs and compiled.bound:
        recipe_wide_via_bounds = compiled.bound
    # T3: stamp per-cap GND return vias after the board is emitted (pre-route
    # copper — the force path's low-inductance return). BUG C: the stamp call
    # below additionally verifies the EMITTED board carries a GND zone — a
    # return via to a plane that never actually poured is an orphan that stalls
    # the route, so we never stamp one on a plane-less board.
    if return_vias and compiled.bound:
        recipe_return_bounds = compiled.bound
    # Deterministic OUT-sense Kelvin via at the IC's output pad (opt-in). Same
    # plane-poured gate as the return vias (stamped post-emit, BUG-C checked).
    if sense_vias and compiled.bound:
        recipe_sense_bounds = compiled.bound
    # Via-in-pad fanout (opt-in: "plane" | "full"). Stamped post-emit so the
    # planes (for "plane" mode) are present; DRC-filtered.
    if via_in_pad_fanout and compiled.bound:
        recipe_vip_fanout_bounds = compiled.bound
    # The switcher keep-out's trapped-pad corrective must NOT free an
    # inductor pad whose net vias straight down to an inner plane (the
    # ``inner_layer`` wide-nets — bq25622 / tps61235 SW): those pads reach
    # copper UNDER the keep-out (copperpour allowed), so the zone never walls
    # them and shrinking it would needlessly weaken the quiet zone. Pass the
    # bound net names so the emitter can tell a real trap (max38641 SW/VOUT,
    # no plane drop) from a plane-escaping pad.
    if compiled.bound:
        recipe_inner_escape_nets = {
            net for b in compiled.bound
            for w, net in getattr(b, "wide_nets", []) or []
            if getattr(w, "inner_layer", False)}
    # E2: stamp the under-IC PGND via field after emit (DRC-filtered).
    if thermal_via_field and compiled.bound:
        recipe_thermal_bounds = compiled.bound
    # session 13: stamp the inner links after return/thermal (their
    # fill-aware probes must see every earlier strategic via).
    if inner_links and compiled.bound:
        recipe_inner_link_bounds = compiled.bound
    # E3: stamp the hot-loop wiring as locked (type fix) ground truth after emit
    # (DRC-oracle escape variant — short cap→pin prefix the router routes around).
    if hot_loop_wiring and compiled.bound:
        recipe_hot_loop_bounds = compiled.bound
    # Session 12: stamp per-pin escape stubs on each recipe IC (the 0.4 mm
    # pass-1 refusal antidote). Stamped LAST so the stub DRC filter sees and
    # respects every other strategic stamp.
    if pin_escape_stubs and compiled.bound:
        recipe_stub_bounds = compiled.bound
    # Mode-B remediation: stamp a wide-net escape per recipe wide net so FR can
    # finish the wide power traces it leaves at 0 segments on a fine-pitch
    # package (the route_grader / wide_traces residual).
    if wide_net_escapes and compiled.bound:
        recipe_wide_escape_bounds = compiled.bound
    recipe_width_overrides = compiled.width_overrides or None
    resolved = replace(
        opts, switcher_keepouts=switcher_keepouts, crosstalk_rules=crosstalk_rules,
        generate_pours=generate_pours, pour_power_planes=pour_power_planes,
        generate_stitching=generate_stitching)
    plan = _RecipePlan(
        pour_specs=recipe_pour_specs,
        wide_via_bounds=recipe_wide_via_bounds,
        return_bounds=recipe_return_bounds,
        sense_bounds=recipe_sense_bounds,
        vip_fanout_bounds=recipe_vip_fanout_bounds,
        thermal_bounds=recipe_thermal_bounds,
        inner_link_bounds=recipe_inner_link_bounds,
        hot_loop_bounds=recipe_hot_loop_bounds,
        stub_bounds=recipe_stub_bounds,
        wide_escape_bounds=recipe_wide_escape_bounds,
        width_overrides=recipe_width_overrides,
        keepouts=recipe_keepouts,
        inner_escape_nets=recipe_inner_escape_nets,
        stitch_priority_refs=[bc.ref for b in (compiled.bound or [])
                              for bc in b.companions if bc.gnd_stitch] or None,
        gnd_stitch_bounds=[b for b in (compiled.bound or [])
                           if any(bc.gnd_stitch for bc in b.companions)] or None,
    )
    return resolved, plan


def _recipe_report(opts: _BuildOptions, compiled, intent_objective_report) -> dict:
    """Stage 3c — the ``layout_recipes`` report: what bound, what it wants, and the SR-1228 /
    SR-1011 notes."""
    thermal_via_field = opts.thermal_via_field
    _intent_objective_report = intent_objective_report
    recipe_report = {
        "anchored_refs": compiled.anchored_refs,
        "matched_ics": [b.ic_ref for b in compiled.bound],
        "wants": {"keepout": compiled.wants_keepout, "pours": compiled.wants_pours,
                  "power_plane": compiled.wants_power_plane,
                  "stitch": compiled.wants_stitch},
        "pour_specs": compiled.pour_specs,
        "width_overrides": compiled.width_overrides,
        "warnings": compiled.warnings,
        # SR-1011: which reference actually drove each IC's placement. The
        # headline precise-angle mode needs a ``datasheet_ref`` and exactly
        # one bundled recipe declares one — everything else degrades to
        # ``side_hint``, silently, while still returning a datasheet grade.
        "placement_modes": compiled.placement_modes,
    }
    # SR-1228: a recipe that DECLARES the field but a build that did not ask
    # for it — say so, because the ``thermal`` rule will grade 0 vias and
    # nothing else explains why (TPS62130 walkthrough).
    _declares_field = [b.ic_ref for b in (compiled.bound or [])
                       if getattr(getattr(b, "recipe", None), "thermal_via_field", False)]
    if _declares_field:
        recipe_report["thermal_via_field_declared"] = _declares_field
        if not thermal_via_field:
            recipe_report["thermal_via_field_stamped"] = False
    # Phase 19 R4: steer placement by the datasheet-INTENT objective — build an
    # IntentPlan per bound IC and point board_placer's refine hill-climb at the
    # datasheet-compliance rubric instead of bare wirelength. The placer was
    # built (and the report stashed) up in the placement block, which is gated
    # on ``placer is None`` so an explicit caller placer is never overridden.
    if _intent_objective_report is not None:
        recipe_report["intent_objective"] = _intent_objective_report
    return recipe_report


def _objective_report(opts: _BuildOptions, layout_recipes, caller_placer, intent_objective_report,
                      recipe_report: dict) -> list[str]:
    """Stage 3d — SR-1224: say which placement objective was asked for and which engaged;
    warn when ``place_considerations`` was asked for and nothing could run it."""
    place_considerations, place_intent, place_board = (
        opts.place_considerations, opts.place_intent, opts.place_board)
    _caller_placer, _intent_objective_report = caller_placer, intent_objective_report
    _objective_warnings: list[str] = []
    # SR-1224: ``place_considerations=True`` / ``place_intent=True`` on a board
    # where no recipe bound (a part with no library recipe) or no plan could be
    # built used to fall straight through to the bare HPWL cascade with
    # ``layout_recipes: {}`` and no word about it — the TPS62130 walkthrough
    # got a height-sorted grid at placement_mean 0.41 and nothing said the
    # rule objective never ran. ``place_by_rules`` refuses the same input
    # loudly; the two agent-facing doors now agree. Off (no keys, no warning)
    # when nothing was requested or the caller supplied their own placer.
    _objective_requested = ("considerations" if place_considerations
                            else "intent" if place_intent else None)
    # Report only when there is something to report: a recipe bound, or the
    # rule objective explicitly asked for. ``place_intent`` defaults on, so a
    # bare build with no recipe keeps its ``layout_recipes: {}`` shape.
    if (_objective_requested and _caller_placer is None and place_board
            and (layout_recipes or place_considerations)):
        _engaged = (_intent_objective_report or {}).get("objective")
        recipe_report["objective_requested"] = _objective_requested
        recipe_report["objective_engaged"] = _engaged
        recipe_report["placement_mode"] = (_engaged or "cascade")
        # ``place_intent`` defaults ON, so only ``place_considerations`` is an
        # explicit ask; the report keys above cover both, the warning is for
        # the one a caller had to opt into.
        if _engaged is None and place_considerations:
            if not layout_recipes:
                _why = ("no recipe matched any part — pass layout_recipes=[...] "
                        "or use_library_recipes=True with a library recipe for "
                        "this part")
            else:
                _why = ("the bound recipe(s) carry nothing this objective can "
                        "optimise (no layout_considerations / intent rubric)")
            _objective_warnings.append(
                f"place_{_objective_requested}=True requested but no plan was "
                f"built for any IC ({_why}); the board was placed without that "
                f"objective")
    return _objective_warnings


def _compile_layout_recipes(opts: _BuildOptions, circuit) -> tuple[_BuildOptions, _RecipePlan]:
    """Stage 3 — compile the datasheet layout recipes (explicit and library-selected) into
    the anchors, emitter flags and stamp bounds the placement and board stages consume.

    The seven knobs a recipe can turn ON (``placer``, ``switcher_keepouts``,
    ``crosstalk_rules``, ``generate_pours``, ``pour_power_planes``, ``generate_stitching``,
    ``layout_recipes``) come back resolved in the returned ``opts``; everything else the
    recipes produce rides in the ``_RecipePlan``. No recipe ⇒ ``opts`` unchanged, an empty
    plan — byte-identical to a bare build.
    """
    layout_recipes = opts.layout_recipes
    use_library_recipes, layout_recipes_hard = opts.use_library_recipes, opts.layout_recipes_hard
    # Auto-select the bundled datasheet recipes for the ICs on this board (opt-in,
    # byte-identical when off). Explicit ``layout_recipes`` take precedence — an
    # auto-picked recipe is dropped when the caller already passed one for the
    # same part (matched by part value), so a hand-tuned recipe is never doubled.
    if use_library_recipes:
        from silkrein.layout.authoring.recipes import select_library_recipes
        auto = select_library_recipes(circuit)
        explicit = list(layout_recipes or [])
        taken = [r.part_match.value_regex for r in explicit
                 if getattr(r, "part_match", None) is not None]
        layout_recipes = explicit + [
            r for r in auto if r.part_match.value_regex not in taken]
    recipe_constraints = None
    recipe_report: dict = {}
    _intent_objective_report = None
    from silkrein.layout.authoring.pcb.placer_types import CASCADE
    _caller_placer = None if opts.placer is CASCADE else opts.placer
    plan = _RecipePlan()
    if layout_recipes:
        from silkrein.layout.authoring.recipes.compiler import compile_recipes
        compiled = compile_recipes(circuit, layout_recipes, hard_anchors=layout_recipes_hard)
        recipe_constraints = compiled.constraints if compiled.constraints.fixed else None
        placer, _intent_objective_report = _recipe_placer(opts, compiled, circuit)
        opts, plan = _recipe_flags_and_bounds(replace(opts, placer=placer), compiled)
        recipe_report = _recipe_report(opts, compiled, _intent_objective_report)
    _objective_warnings = _objective_report(
        opts, layout_recipes, _caller_placer, _intent_objective_report, recipe_report)
    return (replace(opts, layout_recipes=layout_recipes),
            replace(plan, constraints=recipe_constraints, report=recipe_report,
                    objective_warnings=_objective_warnings))
