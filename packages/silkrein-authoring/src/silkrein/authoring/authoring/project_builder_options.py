"""``build_project``'s keyword surface as one frozen value, and the two stages that run
before any file is touched (SR-1668).

:class:`_BuildOptions` mirrors the signature exactly (names, order, defaults — a test pins
it) and carries the knob documentation. :func:`_resolve_engine` settles the knobs that depend
on each other; :func:`_parse_and_gate` parses the spec and runs the two refusal gates. Every
later stage (:mod:`.project_builder_recipes`, :mod:`.project_builder_stages`) takes the
options value and returns what it made.
"""
from dataclasses import dataclass, fields, replace
from pathlib import Path
from typing import TYPE_CHECKING

# Phase 16 Thread C, slice 5 — opt-in post-route return-path stitch via. Not a
# build_pcb path (build_pcb emits unrouted boards); a standalone callable.
# SR-604: these moved out of this module's own body into sibling modules; the
# call sites below are unchanged.
from silkrein.authoring.authoring.declared_clusters import refuse_unknown_motifs
from silkrein.authoring.authoring.emit_scans import (
    resolve_strict_defaults,
)
from silkrein.authoring.authoring.sheet_layout import check_sheet_layout
from silkrein.layout.authoring import pcb_writer
from silkrein.layout.authoring.pcb_writer import (
    CircuitSpec,
)
from silkrein.parts.authoring.library_footprint import kicad_5_footprint_error

if TYPE_CHECKING:
    # SR-601: both are named in build_project's string annotations below.
    # TYPE_CHECKING-only to keep the runtime import graph unchanged.
    from silkrein.layout.authoring.pcb.board_placer import BoardPlacerConfig
    from silkrein.layout.authoring.pcb_writer import PourStyle


def _isolation_gate(circuit, strict_isolation: bool,
                    standard: str = "iec60601-1"):
    """SR-749 + SR-750 — the electrical-safety half of the authoring gate.

    Runs :func:`~.isolation_rules.check_isolation` on every build and, for
    a spec that declares isolation domains, derives the SR-750 spacing rule set
    from the same net→domain assignment the checker used.

    The SR-543 lesson drives the placement: a completeness check that is merely
    *available* does not exist. This runs BEFORE any file is written, so an
    accidental domain bridge — the one error in this family no creepage
    distance can fix — refuses the build instead of shipping a bundle whose
    DRC is clean and whose netlist is lethal.

    ``strict_isolation`` defaults True at the call site (unlike its
    ``strict_*`` siblings, which are opt-in because the corpus still trips
    them): no fixture in the corpus declares a domain, so nothing existing can
    be broken by refusing, and a spec that went to the trouble of declaring
    isolation intent is asking to be held to it.

    Returns ``(topology, ruleset)``. A spec with no isolation intent gets
    ``{"checked": False, "ok": True, …}`` and an empty rule set — nothing
    downstream changes, and the emit stays byte-identical.
    """
    from silkrein.layout.authoring.isolation_rules import (
        IsolationRuleSet,
        check_isolation,
        derive_isolation_rules,
    )

    topology = check_isolation(circuit, standard=standard)
    if not topology.get("checked"):
        return topology, IsolationRuleSet(standard="")
    errors = [v for v in topology.get("violations", [])
              if v.get("severity") == "error"]
    if errors and strict_isolation:
        detail = "\n  ".join(f"{v['type']}: {v['detail']}" for v in errors)
        msg = (f"build_project: {len(errors)} isolation-topology "
               f"violation(s) — refusing to emit (strict_isolation=True). No "
               f"board rule can fix a galvanic path across an isolation domain "
               f"boundary, or a barrier part rated for less than its pair.\n"
               f"  {detail}")
        raise ValueError(msg)
    # Derivation can itself refuse — an input outside the standard's sourced
    # rows raises SpacingTableError (a ValueError). Let it propagate: an
    # unsourced safety distance must never be approximated into a bundle.
    return topology, derive_isolation_rules(
        circuit, standard=standard, topology=topology)


@dataclass(frozen=True)
class _BuildOptions:
    """Every keyword ``build_project`` accepts — same names, order and defaults.

    What follows is ``build_project``'s knob documentation, moved here verbatim in
    SR-1668 (the signature's own comments cover the SR-709 legacy-writer flags).

    ``strict_footprints`` (SR-791) governs BOTH sides, not just the schematic's
    footprint-string check. ``True`` (default) refuses a spec naming a footprint
    absent from ``FOOTPRINT_CATALOG`` with
    :class:`~kicad_mcp.authoring.pcb_writer.UnregisteredFootprintError` — naming
    every offending part + footprint and how to register a land pattern — before
    anything is written. ``False`` lets the schematic keep the arbitrary
    footprint string (external-library round-trips need that) and drops those
    parts from the *board*, reporting them in the PCB result's
    ``skipped_parts``. Before SR-791 the non-strict path reached PCB emission and
    died with a bare ``KeyError('<footprint>')`` after the schematic had already
    been written.

    ``silk_label_pins`` (SR-336 v1) opts the PCB side into per-pad net-name silk
    labels: ``"connectors"`` labels connector-class parts (``J``-prefix ref or
    ``role == "connector"``), ``"all"`` labels every part; falsy default emits
    none. A per-part ``label_pins: true`` spec flag labels that part regardless.
    See :func:`kicad_mcp.authoring.pcb_writer.build_pcb`.

    ``fiducials`` (SR-760, default off) auto-places the optical registration
    targets the pick-and-place line needs: three asymmetric global fiducials
    inside the board outline, plus one beside each fine-pitch part. The
    result's ``pcb.fiducials`` carries the sites and the pattern verdict.

    ``lever_budget_seconds`` (SR-708, ``engine='sch_gd'`` only, default ``None``)
    is the one seam that reaches sch_gd's placement-lever auto-selector on a
    design the 30-part size gate would otherwise skip. Until now the knob existed
    in ``sch_gd/selection.py`` and NO production caller could pass it, so every
    >30-part design shipped an unselected layout with nothing in the result
    saying so. ``None`` keeps the emit byte-identical and reads no clock. A value
    is a budget in measured seconds (SR-3277, ``sch_gd/lever_budget.py``): a
    candidate is priced from the build's own first pass, the search stops when one
    more would cross the budget, and a budget under two passes runs no search —
    so a budgeted emit depends on the box's speed. Regardless of the budget, the
    result now carries ``lever_selection`` —
    ``{ran, reason, parts, max_parts, combo}`` on the
    single-sheet sch_gd path, and per sub-sheet under ``sub_sheets`` on the
    multi-sheet path — so a caller can always tell a SELECTED layout from an
    unselected one and see WHY. ``reason`` is ``selected`` / ``size_gate`` /
    ``pin_gate`` (SR-2573: over 100 connected pins; ``pins`` / ``max_pins`` added) /
    ``budget_exhausted`` / ``budget_too_small`` / ``malformed_spec``
    (``explicit_levers`` is reachable
    only from a direct ``run_on_spec`` call — this seam never passes a lever).
    Measurement
    behind the ``None`` default: ``design/sch_gd_708_enrollment_2026-08-23.md``.

    ``generate_pours`` (#163) is ``None`` by default: a 2-layer board then gets its
    ground net poured on B.Cu, a board with more layers gets no pour. ``True`` pours
    the ground plane(s) on any layer count, ``False`` pours nothing; the spec's
    ``board.ground_pour`` says the same from inside the spec and loses to the
    keyword. The result's ``ground_pour`` block reports what the written board
    carries: ``added``, ``net``, ``layer``, ``source``, ``reason`` and, for a
    default pour, ``opt_out``. A spec with no ground net, or with isolation domains,
    is left alone and says so; of several ground nets only the one with the most
    pads is poured and the rest are named in a warning
    (:mod:`.ground_pour_default`). A 2-layer board's ground pour — default or
    asked for (#324) — connects pads with SOLID copper
    (``ground_pour.pad_connection``): the layer it shares with the router is
    cut into fragments, and a routed pad whose spokes only reach fragments
    touching nothing else is KiCad's ``starved_thermal``.

    ``pour_clearance_mm`` is the pours' inset from the board edge, and
    ``pour_copper_clearance_mm`` (#267) the gap they keep from other nets' copper
    (``None``: the board's default clearance).

    ``pour_clearance_mm`` / ``pour_thermal`` / ``pour_style`` (SR-495) are the
    remaining :func:`~kicad_mcp.authoring.pcb_writer.build_pcb` pour knobs, now
    reachable from the one-call path (they default to ``build_pcb``'s own
    defaults, so an existing spec stays byte-identical). ``pour_thermal`` is
    ``None`` by default: solid on a 2-layer board's ground pour (the #163
    default pour and, since #324, one that was asked for), thermal spokes on a
    board with more layers; ``True`` / ``False`` say it for both. ``False``
    connects pads to the zone with SOLID copper instead of thermal spokes —
    which is what a board whose ground pads are 0402/0603 needs: KiCad wants a
    minimum of 2 thermal spokes and a chip land cannot fit them, so the thermal
    default is a guaranteed ``starved_thermal`` DRC error on such a board.

    ``engine`` names the SCHEMATIC emitter: ``"auto"`` (default since SR-710) or
    ``"sch_gd"`` — the same thing, the judgment pipeline (comb / port_labels /
    coupled_mirror / de-crowd levers). ``"legacy"`` (the MST-pair spring placer)
    was removed in SR-1732 and now raises — decision
    ``design/legacy_engine_decision_2026-09-23.md``; the SR-710 evidence was
    netlist-equivalence on all 100 corpus fixtures + the 3 large ones and
    lethal/HARD-better than legacy on 99/100. A CircuitSpec input refuses (SR-1729:
    sch_gd needs the dict it was parsed from) — pass the dict, or
    ``schematic=False`` for the board only.
    The resolved engine is reported in the
    result's ``engine`` key; the .pro / .pcb sides are engine-independent
    (measured byte-identical modulo UUIDs). Explicit ``engine=`` callers are
    byte-identical to before. Edit-preservation IS honoured (SR-705): a
    hand-moved part keeps its position across a rebuild, on the same lock contract
    the legacy engine uses. The pipeline does not yet PLAN around a preserved part
    (it places freely, then the part is re-posed back), so a pin far from the
    placer's own choice can cost legibility — SR-720 makes pins first-class.

    Strictness follows the RESOLVED engine (SR-707). The four ``strict_*`` emit
    gates default to ``None`` = "the engine decides". On ``sch_gd`` the families
    measured clean on the ship frame REFUSE by default
    (``strict_wire_on_pin``, ``strict_net_merge``), so an ``ok`` result carries a
    guarantee legacy cannot make: no wire-on-pin rake, no net merge silently
    dropping one of two declared nets, and (SR-3656) no spec net left open in
    KiCad's netlist. ``strict_visual_short`` and
    ``strict_wire_on_body`` stay REPORT-ONLY because the sch_gd corpus is not at
    zero for them. On ``legacy`` all four stay report-only, unchanged — and that
    includes an ``"auto"`` build that FELL BACK to legacy, which is held to
    legacy's defaults rather than sch_gd's. An explicit ``True``/``False`` always
    wins in both directions; the applied set is reported as ``strict_defaults``.

    ``strict_supply_pins`` (#1187, default on) refuses a supply or ground pin in no net
    before the search (#854, :mod:`.supply_pin_gate`). ``False`` builds with a warning and
    touches no other gate. A pin meant to be open belongs in the part's ``no_connect``.

    Rebuild byte-stability: re-emitting the SAME spec on the SAME platform IS
    byte-stable, and is gated — ``tests/test_sch_gd_determinism.py`` compares two
    ``PYTHONHASHSEED=random`` SUBPROCESS emits for byte-identity plus wire-count
    and UUID-set stability (Phase 0a fixed the sole id()-ordered iteration,
    ``wire_cleanup._build_runs``), and SR-624 removed the emitter's ERC consult, the
    last nondeterminism source. This paragraph used to cite "the C1/SR-41
    determinism item" as an open instability; SR-41 is CLOSED and covered the LEGACY
    ``build_sch`` path, so that citation was doubly stale (SR-710). Two genuinely
    open — and narrower — residuals remain, neither of them same-input instability:
    cross-PLATFORM divergence (the macOS runner emits different wire/junction
    geometry, SR-626) and spec INPUT-ORDER independence (routing chains pins in
    ``net.nodes`` order with no canonical pin sort, so reordering a spec's nets can
    change the wire count — see that test module's own NOTE).

    ``auto_split`` (SR-338) gates the AUTOMATIC sheet planners — the subsystem
    part-count partitioner and the real-estate auto-splitter
    (``plan_sheet_assignments``). Default ``True`` keeps the historical
    behavior. Pass ``auto_split=False`` to force the spec's own sheet layout
    (a flat spec stays one sheet). Independent of the knob, **explicit author
    intent always wins**: a spec where every part declares the SAME ``sheet``
    is never auto-split (matching ``partition_subsystems_to_sheets``'
    documented behavior). When auto-split is skipped but the shelf-pack fit
    test says the sheet overflows its paper budget, the build proceeds and the
    result carries the overflow note in ``auto_split["warnings"]`` (the
    cluster-dim-aware paper chooser can still escalate paper size where the
    active placement path supports it). The result's ``auto_split`` key
    reports ``{applied, skipped_reason, split_report, pages, warnings}``.

    SR-2407: every result's ``auto_split["pages"]`` lists ``{sheet, from,
    part_count, refs}`` per page (the would-be pages on a dry run), so a 1-part
    page is visible without a render. An authored MULTI-sheet partition is
    still split within each authored sheet by default: the blind judge
    preferred the planner's pages to sch_gd's unsplit 10–11-part page
    (``RESULTS_MULTISHEET_2389.md``, set B) and the unsplit build ran 15 h on
    that spec; ``auto_split=False`` keeps the authored sheets whole.

    SR-2460: on such a spec the planner now only PROPOSES the pages. Each authored
    sheet it would split is laid out whole by sch_gd first (one extra multi-sheet
    emit into a scratch directory) and scored in the eyeball lens; the pages
    replace the sheet only when that drawing carries at least
    ``authored_split_gate.LABEL_COLLISION_THRESHOLD`` label collisions, otherwise
    the author's sheet ships whole. ``auto_split["density"]`` reports ``{signal,
    lens, threshold, probe_seconds, schematic_reuse, sheets: {name:
    {label_collisions, kinds, decision, planner_pages}}}``
    (absent when the gate had nothing to rule on: a
    flat or single-sheet spec, or no proposed split). ``auto_split="force"``
    applies the planner's pages without the measurement. Measurements and the
    judge tally: :mod:`.authored_split_gate`.

    #364: a spec's ``sheets`` block may state ``split`` (``auto`` | ``never`` |
    ``force``) per authored sheet; the sheet's own value wins over this knob, which
    stays the default for a sheet that states none (:mod:`.sheet_split_policy`).
    ``auto_split["split_policy"]`` then names each sheet's policy.

    The three files are cross-linked via a shared sheet UUID so ``kicad-cli
    sch erc`` and ``kicad-cli pcb drc`` both run cleanly. PCB currently uses
    a separate set of coordinates from the schematic — ``preserve_edits``
    applies only to the schematic side for Phase 4b-4.

    The result carries a ``warnings`` list (issue SR-323): when ZERO
    part-sourcing/CAD backends are configured (DigiKey/Mouser creds unset,
    ``easyeda2kicad`` not installed, no JLCPCB snapshot on disk) it warns
    loudly — naming the env vars / installs that would enable each backend —
    plus one aggregated warning listing the refs that shipped with no
    Manufacturer/MPN/LCSC identity *because* no backend was available
    (distinct from searched-but-not-found). Empty when any backend is usable.
    The same list carries pin/pad agreement warnings (issue SR-415): a part
    whose symbol pin count disagrees with its footprint's pad count — e.g. a
    3-pin header on an 8-pad SOIC-8 land — is reported per ref via Phase 11e's
    ``check_pin_pad_agreement``. Warning-only; an unresolvable side is silent
    (unknown is not wrong).

    Schematic regeneration is edit-preserving by default: a sidecar
    ``reuse_schematic`` (SR-1231): skip the schematic emit — and the sch_gd
    lever selection that is ~99 % of a small board's wall — when
    ``<project_name>.kicad_sch`` already exists in ``out_dir`` and the lock's
    ``netlist_hash`` matches this spec's parts + nets. The PCB, project file,
    DRU and every recipe stamp are emitted exactly as on a full build. Falls
    through to a normal build (and says why) when the schematic is missing,
    the lock is missing (only ``preserve_edits=False`` builds so far) or carries
    no hash (built before SR-1231), the netlist changed, a part's ``at_mm`` /
    ``rotation_deg`` changed (a redraw: ``schematic_reused["changed"]`` names
    the parts, SR-3311; a lock stamped before SR-3311 is redrawn once; on a sheet the rule
    layout drew they move the board alone and the sheet is kept, #366), the rule layout drew
    the sheet and the spec now has ``sch_at_mm`` / ``sch_rotation_deg`` or the caller names the
    search engine (``sheet_layout="search"``, ``engine="sch_gd"``), or the spec
    is multi-sheet. Reported as ``schematic_reused`` / ``reason``. The hash is
    re-stamped on the lock on disk by every build that writes the schematic,
    whether or not that build wrote the lock (SR-3272).

    SR-3275: by default (``False``) every sheet is already reused when NOTHING it is a
    function of has changed — ``sch.sheet_reuse``: the sheet is ``kept``, or its
    recorded lever combo is rebuilt with no selection (``pinned``), byte-identical
    to the full search either way, per sheet on a hierarchy and after
    ``preserve_edits=False``; the result's ``schematic_reuse`` says which and why.
    ``reuse_schematic="search"`` forces the full search. ``True`` is the SR-1231
    behaviour above, which compares parts + nets only.

    ``<project_name>.kicad_mcp.lock.json`` is read / written each run, and
    human-moved parts keep their positions across rebuilds. Pass
    ``preserve_edits=False`` to force a clean placer run and overwrite the
    lock. The lock holds the previous build's layout only while the spec's
    schematic poses are the ones it was built from: a rebuild that changes a
    part's ``at_mm`` or ``rotation_deg`` is laid out again from the new spec,
    keeping only hand-moved parts whose own pose did not change, and reports
    it as ``lock_yielded_to_spec`` (SR-3278; multi-sheet builds merge their sheets'
    reports, SR-3276). A changed part with no ``pcb_at_mm`` or no ``pcb_rotation_deg``
    is also named in a warning that says those are the board's fields.

    ``place_board`` runs the board floorplanner before emitting the
    ``.kicad_pcb``; ``placer`` (Phase 15 slice 5) selects its strategy — pass a
    ``BoardPlacerConfig`` (e.g. ``board_placer.placer_config("global")``) for
    force-directed global placement with adaptive clearance. ``placer=None`` is the
    floorplan (#162), or the cascade where that is not the default
    (``pcb/default_placer.py``; ``placement["placer"]`` says which and why);
    ``board_placer.placer_config("cascade")`` always asks for the cascade.
    The placer holds a part at its ``pcb_at_mm`` (turned to ``pcb_rotation_deg``)
    and keeps a lone ``pcb_rotation_deg`` (SR-3279, ``placement["held_explicit_pose"]``);
    a pose it did not keep is named (``placement["pcb_pose_overridden"]``).
    ``place_board=False`` emits the spec's positions as given.

    ``placer_overrides`` (SR-1722): ``{field: value}`` applied with
    ``dataclasses.replace`` ON TOP of whatever placer config the build resolves —
    the caller's ``placer``, the recipe flow's intent / considerations config, or
    the default. ``placer=`` cannot do this: an explicit ``placer`` REPLACES the
    recipe's intent refine (see ``_recipe_placer``), so a caller that only wanted
    a different ``cluster_gap_mm`` silently lost the refine (SR-1720 / SR-1154
    measured that plain cascade). ``None`` / ``{}`` is byte-identical to before.

    ``layout_recipes`` (Phase 17 D3) is a list of datasheet **layout recipes** —
    each a ``LayoutRecipe`` / dict / bundled-library name (``"bq25622"``) / JSON
    path. Each is bound to the circuit and compiled to relative placement anchors
    (decaps pinned near their IC power pins) plus emitter flags: a recipe that
    declares pours / a SW keep-out / ``gnd_stitch`` turns on
    ``generate_pours`` / ``switcher_keepouts`` + ``crosstalk_rules`` /
    ``generate_stitching`` (OR-ed with the explicit args). Anchors are *soft* by
    default (overlap-free); pass ``layout_recipes_hard=True`` to hard-pin them.
    The result carries a ``layout_recipes`` report (``anchored_refs``,
    ``matched_ics``, ``wants``, ``warnings``). Requires ``place_board=True`` for
    the anchors to take effect. ``None`` ⇒ byte-identical to the recipe-free path.

    ``crosstalk_model`` (SR-702) picks which measured coupling model sizes the
    ``crosstalk_rules`` clearances written into ``<project>.kicad_dru``:

    * ``"ipc"`` (default, byte-identical to before) — the IPC-2141A terms.
      MEASURED ~72 % pessimistic on microstrip and 163.6 % on stripline, so it
      *over*-spaces. Wasteful but conservative, which is the right default for a
      clearance rule; an under-spacing rule would give false assurance.
    * ``"calibrated"`` — the width-blind FDTD-fitted microstrip terms (16.0 %
      held out). Stripline layers fall back to ``"ipc"``, since no width-blind
      stripline calibration was ever fitted.
    * ``"width_aware"`` — the SR-590 width-aware surfaces (4.6 % microstrip /
      2.2 % stripline held out), the most accurate models available. Sized from
      the board's resolved default track width.

    Whichever is used is recorded in each rule's rationale inside the
    ``.kicad_dru``, along with any envelope-extrapolation warning, so a board
    says which model it was routed against. Changing the default is a separate
    enrollment decision gated on the full floor set (SR-701 supplies the gate).

    ``crosstalk_extrapolate`` (SR-590) governs what happens when a non-default
    model is asked to size a geometry it was never measured on. The calibrated
    and width-aware surfaces are fitted over a bounded (s/h, w/h) grid
    (``openems.xtalk.CALIBRATED_ENVELOPES``); outside it they extrapolate. That
    verdict used to be a warning string nothing branched on, so an unvalidated
    model still wrote an enforceable ``.kicad_dru`` clearance. The clearance is
    now sized from ``"ipc"`` instead — pessimistic by design, and the model
    with no envelope to leave — and the refusal is named in the rule rationale
    and in ``result["crosstalk"]["envelope_gate"]``. ``True`` restores the
    pre-SR-590 extrapolation (still warned). The ``"ipc"`` default never reaches
    the gate, so the default path is untouched.

    ``use_library_recipes`` auto-selects the bundled recipes for the ICs on this
    board (``select_library_recipes``: every library recipe whose ``part_match``
    matches a part, gold/variant siblings skipped, most-specific wins) and applies
    them through the same path — so a real board picks up its datasheet recipes
    without the caller hand-listing them. Explicit ``layout_recipes`` win (an
    auto-picked recipe for a part the caller already passed is dropped, never
    doubled). Off ⇒ byte-identical.
    A recipe whose parts do not fit where it seats them (#1169): the regulator and those
    parts are moved as one body (``placement["recipe_groups"]``), and when that is not
    legal either the board is placed without the recipe's seats of the regulator at fault
    (the others keep theirs, #1261), with a warning and ``placement["recipe_dropped"]``:
    ``refs``, ``why``, ``ics`` and ``kept``. Never with ``layout_recipes_hard``. The board is
    placed at most four times for each regulator with a recipe.

    ``place_intent`` (Phase 19 R4) steers the placement refine by the datasheet-
    **intent objective**: it builds an ``IntentPlan`` per bound IC and makes
    board_placer's hill-climb minimise ``1 − placement_score`` of the datasheet
    rubric (loop area, proximity, side-of-IC, isolation, guard ring) instead of
    bare wirelength — so the floorplan is *optimised* toward the manufacturer's
    written layout intent, not merely constrained by the anchors. Composes with
    ``use_library_recipes`` / ``layout_recipes`` (which supply the bound recipes):
    auto-discover → constrain → optimise-to-intent. It enables the placer refine
    on its config (authoritative over ``refine_board`` once a ``placer`` is set);
    the per-IC plans ride into the report as ``layout_recipes.intent_objective``.
    Off / no bound IC ⇒ byte-identical.

    ``wide_net_vias`` (Phase 17 F2 + E5) completes the recipe's inner-layer wide
    nets in this one call: when a recipe drops a wide net to a second inner layer
    (the datasheet "wide trace + multiple vias", e.g. SW on the TPS61235), the
    islands are poured on F.Cu + the inner layer *and* bridged with a via array —
    so the In2 island ships already stitched, no separate ``generate_wide_net_vias``
    + ``stamp_fixed_wiring`` step. **E5** routes the bridge vias through the
    DRC-filtered :func:`...recipes.generate_wide_net_vias` (KiCad as the obstacle
    oracle) so a bridge via that would land on the IC's fine-pitch switch pad and
    short it is dropped — the pre-E5 inline emit was geometry-only and tripped 3
    DRC errors on the genuine BQ25622 WQFN-HR-18 SW pad. A clean part keeps every
    via; only the actual offenders are filtered. Off by default (byte-identical);
    only acts when ``layout_recipes`` realizes an inner-layer wide net (and needs
    ``kicad-cli`` for the filter — without it, it degrades to the old unfiltered
    geometry). Reported as ``layout_recipes.wide_net_vias_stamped``.

    ``return_vias`` (Phase 17 T3) realizes each ``gnd_stitch`` companion's intent
    as a **per-cap GND return via** at its ground pad (the datasheet's "via the
    cap ground straight down to the plane") — the low-inductance return that makes
    the hot loop short — instead of the board-wide GND stitch grid the recipe
    would otherwise force on. This is the *force path done as pre-route copper*:
    the loop is realized as poured islands + return vias + (with ``wide_net_vias``)
    the inner-layer via array, **not** ``(type fix)`` F.Cu tracks — so it leaves
    F.Cu clear for the autorouter's pin entry and survives the route (no post-SES
    re-stamp). On the TPS61235 boost it routes **DRC-clean and the routed hot-loop
    inductance beats the free route ~55 %**. Off by default (byte-identical); only
    acts with ``layout_recipes``. The board-wide stitch grid stays available via an
    explicit ``generate_stitching=True``. BUG C: both the recipe stitch grid and
    the per-cap return vias only land when a GND plane is actually poured for this
    build — on a plane-less board (no GND pour) GND routes as ordinary traces and
    no orphan vias are stamped (an orphan via stalls the autoroute).

    ``return_vias`` is three-state since SR-1902. ``None`` (the default) is
    *automatic*: the recipe's ``gnd_stitch`` is laid as the stitch grid where
    that grid has two GND pours to join, and as these per-cap return vias where
    it has not — a recipe that pours GND on one layer (every 2-layer recipe:
    ``B.Cu`` only), where a grid via would join one fill to nothing (SR-1796) and
    nothing was laid at all. Measured unrouted on lmr33630 (2-layer), tps25810,
    ams1117, lm2662 and lt3045: 0 DRC errors and 0 ``via_dangling`` on all five,
    and the graded hot loop drops on the two with one (71.8 → 37.6 nH,
    103.9 → 31.2 nH). ``True`` forces the return vias (no grid) on any board;
    ``False`` never stamps them, and a single-pour recipe then reports
    ``layout_recipes["gnd_stitch_unrealized"]`` as before. The automatic case is
    reported as ``layout_recipes["gnd_stitch_realized_as"] == "return_vias"``.

    ``stitch_style`` (SR-1902) is where the GND stitch vias go, whoever asked for
    them (``generate_stitching`` or a recipe's ``gnd_stitch``). ``"grid"`` (the
    default, byte-identical) is the uniform ``stitch_pitch_mm`` grid.
    ``"targeted"`` puts a via beside each capacitor ground pad (a bound recipe's
    ``gnd_stitch`` companions — the hot loop — first) and each IC ground pad,
    then along the pour perimeter at the pitch, then a sparse fill grid at twice
    the pitch. Either way a via is laid only inside the net's pour on two copper
    layers (SR-1796), and ``result["stitching"]`` says what was laid —
    ``by_category`` for ``"targeted"``. Opt-in. Measured unrouted on the eight
    4-layer hand-reference recipe boards with two GND pours: 0 ``via_dangling``
    and no new DRC error on any, and the graded hot-loop inductance drops on all
    seven that have a graded loop (e.g. lmr33630 3.23 → 2.43 nH, adp5052
    14.42 → 4.65 nH) for 1.0–2.4× the grid's via count. It is not the default
    because its effect on the autoroute was not measured.

    ``signal_taxonomy`` (BUG B) extends the net-class assignment past the binary
    "power/wide vs Default" split: the residual named SIGNAL nets (control,
    pull-up, high-impedance) join an explicit thin ``Signal`` class instead of the
    anonymous ``Default`` catch-all. Width is unchanged (thin is correct — signals
    carry no bulk current), so power/ground/wide/current widths stay byte-identical;
    only would-be-Default signal nets are re-labelled. Off by default
    (byte-identical). The finer control/pull-up/sensitive split needs a per-net
    role the spec/recipe does not carry today (see ``_net_taxonomy``).

    ``thermal_via_field`` (Phase 17 E2) stamps the datasheet's **under-IC PGND via
    field** — a DRC-filtered GND-net via grid under each recipe IC's courtyard that
    stitches the inner PGND planes together right under the IC (Fig 11-2's via
    cluster, the primary return + thermal path). DRC-filtered against the package's
    own pads, so the count is honestly package-limited on a fine-pitch no-exposed-
    pad part. Reported as ``layout_recipes.thermal_via_field_stamped``. Off by
    default (byte-identical); only acts with ``layout_recipes`` and needs ``kicad-cli``.
    An IC whose exposed pad is not on its ground net (a VOUT tab, an SW bar)
    gets no ground field (SR-3523): ``layout_recipes.thermal_via_field_refused``
    and a line in ``warnings`` name the pad and its net. When the recipe reads
    that net as a DC rail (``local_power_pours``, no switching-node signal) the
    IC gets an own-net field plus a same-net landing pour on the far layer
    instead (SR-3608), reported as ``layout_recipes.thermal_via_field_own_net``.

    ``hot_loop_wiring`` (Phase 17 E3) stamps the datasheet's **hot-loop commutation
    trace** (input cap → IC power pin) onto the emitted board as locked ``(type
    fix)`` ground-truth copper — the D4 force path wired into the default flow, so
    the high-di/dt loop is *deterministic strategic copper* the autorouter routes
    around, not a router accident. Uses the DRC-oracle escape variant: the raw
    straight trace shorts on a dense fine-pitch package (the WQFN-HR-18 gives 8 DRC
    errors), so each trace is truncated to the longest DRC-clean prefix and the
    router completes the short pin-entry stub. The GND return-via-down is left to
    ``return_vias`` (they compose). Reported as
    ``layout_recipes.hot_loop_wiring_stamped``. Off by default (byte-identical);
    only acts with ``layout_recipes`` and needs ``kicad-cli``.

    ``pin_escape_stubs`` (session 12) stamps a ``(type fix)`` **escape stub** on
    every netted F.Cu pad of each recipe IC (a stub rooted on the pad extends
    the attachment region past the neighbours). DRC-oracle filtered, stamped
    LAST so the filter respects every other strategic stamp. Reported as
    ``layout_recipes.pin_escape_stubs_stamped``. Off by default
    (byte-identical); only acts with ``layout_recipes`` and needs ``kicad-cli``.
    ⚠ Measured NEGATIVE for closing Freerouting unconnected items (it crowds
    the pin corridors — bq 7→8, t6 2→3); see the closure plan doc before using.

    ``wide_net_escapes`` (mode-B routing remediation) stamps a TARGETED
    ``(type fix)`` escape per recipe **wide net** — from the wide net's IC pad to
    its nearest companion, at the net's recipe width — so Freerouting can finish
    the wide power traces (VOUT/SW) it otherwise leaves at 0 segments on a
    fine-pitch package. Unlike ``pin_escape_stubs`` (full-perimeter, measured
    negative), this is the proven targeted-dogleg shape generalized from the SW
    escape. Reported as ``layout_recipes.wide_net_escapes_stamped``. A net with
    no run clear of the other nets' pads and the no-track rule areas gets no
    escape and is named in ``layout_recipes.wide_net_escapes_refused`` with what
    blocks it (#617): the router or a pour has to carry it. Off by
    default (byte-identical); only acts with ``layout_recipes`` + ``wide_nets``
    and needs ``kicad-cli``.

    ``inner_links`` (session 13) stamps each recipe's deterministic **inner
    links** — via at the IC pad (stub+via composite where the WQFN-HR inner row
    pinches) + via at the nearest companion pad + a wide inner-layer track
    joining them — for every ``inner_link`` wide-net and the IC's ground pads.
    The only mechanism that lands copper on a 0.4 mm inner-row power pad; NO
    zones involved. Stamped after ``return_vias``/``thermal_via_field`` (its
    fill-aware sequential probes see them). Reported as
    ``layout_recipes.inner_links_stamped``. Off by default (byte-identical);
    only acts with ``layout_recipes`` and needs ``kicad-cli``.

    ``gate_escape`` (redirect #2 lever B) stamps a DRC-filtered **via-in-pad inner
    escape** at both terminals of each recognized external half-bridge's 2-node
    gate / PGND-return net (controller DRVH/DRVL/PGND ↔ FET), so the autorouter
    dives the connection onto a free inner/back layer instead of crossing the dense
    F.Cu companion ring the commutation cluster sits beyond (tps59124 13 → 11
    unrouted on real Freerouting). **Tri-state:** ``None`` (default) auto-enables on
    a recognized external half-bridge — the exact board class it helps — so every
    integrated / no-FET board is byte-identical; ``True``/``False`` force it on/off.
    Stamped after the other strategic copper; needs ``kicad-cli``. Reported as
    ``layout_recipes.gate_escape_vias_stamped``. See
    design/powerstage_routability_scoping_2026-06-27.md (Status — lever B).

    ``strict_isolation`` (SR-749, default **True**) puts the electrical-safety
    isolation-topology checker on the authoring completeness gate. For a spec
    that declares isolation domains (SR-748) the checker runs before any file is
    written and an error-severity violation — a galvanic path across a domain
    boundary, a net claimed by two domains, an under-rated barrier — REFUSES
    the build. It defaults on where its ``strict_*`` siblings default off
    because no corpus fixture declares a domain (nothing existing can break)
    and because no amount of creepage fixes a bridge. The verdict always ships
    in ``result["isolation"]`` + ``result["isolation_ok"]``, refusal or not; a
    spec with no domains reports ``checked: False`` and changes nothing.

    ``isolation_standard`` (SR-750, default ``"iec60601-1"``) selects the
    spacing-table standard the domain-pair table is read through. The derived
    creepage + clearance per domain pair are emitted as netclass-conditioned
    ``.kicad_dru`` constraints (so stock ``kicad-cli pcb drc`` is the gate) and
    the domains are realized as ``ISO_<DOMAIN>`` net classes in the
    ``.kicad_pro``. An input the standard has no sourced row for raises rather
    than being approximated. See ``authoring/isolation_rules.py``.

    ``schematic`` (SR-1728, default ``True``) — ``False`` is the BOARD-ONLY build
    mode: parse → recipes → rules → ``.kicad_pro`` + ``.kicad_pcb`` (+
    ``.kicad_dru``), no schematic, no lock, no schematic engine. The board side
    is what it always was — the two files are byte-identical to a full build's
    (gated on the SR-1668 corpus) because the project file's root sheet UUID is
    derived from ``project_name`` either way, and (SR-1969) because the two things the
    board takes FROM the schematic — each symbol's fields and KiCad's
    ``unconnected-(…)`` name on a no-connect pad, SR-1797 — are predicted from the spec
    when there is no schematic to read (``schematic_sync.source == "spec"``;
    ``authoring/spec_schematic_identity.py``). Two stated exceptions: a part whose
    symbol cannot be loaded is listed in ``schematic_sync.not_derived`` and warned
    about, its no-connect pads left netless; and a HAND-EDITED schematic's fields are
    in no spec, so a board meant for one is rebuilt beside it (the sync then reads
    that file). The result is the single-sheet
    result minus what a schematic supplies: ``files.sch`` / ``files.lock`` are
    ``None``, ``engine`` is ``None``, ``schematic`` is ``False``, and the
    schematic-side keys (``strict_defaults``, ``preserved_refs``, ``placed_refs``,
    the four ``lethal_*`` scans, ``layer2``, ``lever_selection``) are absent
    rather than reported empty — "nothing was scanned" is not "nothing found".
    This is what the board-scoring sweeps (``recipes/place_best.py``,
    ``pcb/toys.py``) want: they used to pin ``engine="legacy"`` only to get a
    board on the spec's rules fast. ``reuse_schematic=True`` with
    ``schematic=False`` is a contradiction and refuses.

    **Removed with the legacy engine (SR-1732).** ``engine="legacy"`` (deprecated in
    SR-1731) now raises, naming the replacement — decision
    ``design/legacy_engine_decision_2026-09-23.md``. The twelve keywords only the legacy
    writer read went with it: the nine SR-709 flags (``use_trace_solver``,
    ``direction_aware_labels``, ``relocate_labels_off_foreign_wires``,
    ``use_bus_recognition``, ``use_keepout_aware_power_placement``,
    ``use_cluster_local_routing``, ``use_iterative_emit_refinement``,
    ``use_trace_optimizer``, ``use_cluster_architecture``), ``honor_spec_positions``,
    ``global_nets`` and ``hierarchical_nets``.

    Returns ``{ok, out_dir, files: {pro, sch, pcb, lock}, sheet_uuid,
    preserved_refs, placed_refs, layout_recipes, isolation_ok, isolation}``.
    """
    project_name: str = "project"
    stock_library_root: Path | str | None = None
    preserve_edits: bool = True
    extra_lib_symbols: dict[str, str] | None = None
    strict_footprints: bool = True
    bare_sheet_local_net_names: bool = True
    strict_wire_on_pin: bool | None = None
    strict_visual_short: bool | None = None
    strict_wire_on_body: bool | None = None
    strict_net_merge: bool | None = None
    strict_supply_pins: bool = True
    strict_isolation: bool = True
    isolation_standard: str = "iec60601-1"
    place_board: bool | None = None  # None = not chosen (SR-1794 stacked guard)
    refine_board: bool = False
    place_intent: bool = True
    place_considerations: bool = False
    refine_anneal: bool = False
    refine_seed: int = 0
    relocate_backside: bool = False
    cluster_output_caps: bool = False
    rank_wrap_overflow: bool = False
    loop_orient_trial: bool = False
    cluster_rotation: bool = False
    strip_unreliable_side_hints: bool = False
    route_feedback: bool = False
    gate_escape: "bool | None" = None
    placer: "BoardPlacerConfig | None" = None
    placer_overrides: dict | None = None
    infer_decouples: "bool | None" = None
    infer_connectors: "bool | None" = None
    center_on_page: bool = True
    generate_pours: bool | None = None
    pour_clearance_mm: float = 0.5
    pour_copper_clearance_mm: float | None = None
    pour_thermal: bool | None = None
    pour_power_planes: bool = False
    pour_style: "PourStyle | None" = None
    generate_stitching: bool = False
    stitch_pitch_mm: float = 5.0
    stitch_style: str = "grid"
    crosstalk_rules: bool = False
    crosstalk_k_target: float = 0.1
    crosstalk_model: str = "ipc"
    crosstalk_extrapolate: bool = False
    switcher_keepouts: bool = False
    length_match: bool = False
    bus_groups: dict | None = None
    layout_recipes: "list | None" = None
    layout_recipes_hard: bool = False
    use_library_recipes: bool = False
    wide_net_vias: bool = False
    return_vias: bool | None = None
    sense_vias: bool = False
    via_in_pad_fanout: str = ""
    hdi_via_escape: bool = False
    engine: str = "auto"
    auto_split: bool | str = True
    thermal_via_field: bool = False
    hot_loop_wiring: bool = False
    pin_escape_stubs: bool = False
    wide_net_escapes: bool = False
    inner_links: bool = False
    signal_taxonomy: bool = False
    silk_ladder: bool = False
    silk_label_pins: "str | None" = None
    fiducials: bool = False
    lever_budget_seconds: float | None = None
    sch_gd_levers: dict | None = None
    # SR-1277/SR-1797: how a sheet's LOCAL nets are promoted to bare names — "one" |
    # "all" | False. SR-2434: per sheet, on the single sheet and on every sub-sheet
    # of a hierarchy alike (the name predates that). #159: "follow" draws no flag and
    # renames the board to the sheet's names (``pcb/sheet_name_follow``).
    single_sheet_global_labels: bool | str = "one"
    reuse_schematic: bool | str = False
    schematic: bool = True
    # SR-1637: four-side IC symbols for the ``Connector_Generic`` strip placeholders
    # (``sch_gd/ic_symbol_synth``). OPT-IN: ``None`` = the spec's own
    # ``synth_ic_symbols`` key, else OFF, posed or not — the posed A/B gained
    # lethals on 8 of 41 strip-IC fixtures; AUTO-on waits for SR-1638. True/False
    # is written into the spec as that key, so it reaches every sub-sheet and does
    # not count as an explicit lever (lever selection still runs).
    synth_ic_symbols: bool | None = None
    # #251: what a rebuild does to a board file edited since the last build —
    # "backup" (copy it to ``<file>.<stamp>.bak``, warn) | "refuse" | "overwrite".
    on_board_edited: str = "backup"
    # #498: a wall-clock budget for the whole build, in seconds (``build_budget``):
    # the board and project files are written first, and the schematic search stops
    # between candidate builds at 60 % of it. ``None`` = no budget, nothing changes.
    build_budget_seconds: float | None = None
    # The last step on every sheet the build draws: move the visible Reference / Value
    # texts of its parts, and nothing else, to a tidy free place measured on KiCad's own
    # plot (``sch/caption_place``). Reported under ``captions``; a sheet the pass cannot
    # do keeps its bytes. ``False`` ships the sheet as it was laid out. A schematic kept
    # by ``reuse_schematic=True`` is the user's file and is never touched.
    place_captions: bool = True
    # #498: write the board and project files before the schematic search when the
    # project has no board on disk yet, so a build that is killed leaves something.
    # The MCP tool passes True. A rebuild keeps the last good bundle until the end.
    board_first: bool = False
    # #366: which engine draws a single sheet (:mod:`.sheet_layout`). "auto": the rule layout
    # for up to 25 parts when nothing the user fixed would be lost, else the search engine.
    # "rule": the rule layout on a sheet of any size and over legacy ``at_mm`` seeds.
    # "search": always the search engine, as does ``engine="sch_gd"`` under "auto". A
    # rule-drawn sheet that misses one check is dropped for the search engine's;
    # ``result["sheet_layout"]`` says who drew it and why.
    sheet_layout: str = "auto"


_OPTION_NAMES = frozenset(f.name for f in fields(_BuildOptions))


def _resolve_engine(opts: _BuildOptions,
                    spec) -> tuple[_BuildOptions, dict, list[str], dict | None]:
    """Stage 1 — settle the knobs that depend on each other, before any file is touched.

    Returns ``(opts, strict_defaults, lever_budget_warnings, spec_dict_for_gd)`` where
    ``opts`` carries the RESOLVED ``engine``, the four ``strict_*`` gates, and the HDI-gated
    ``via_in_pad_fanout`` / ``gate_escape``. Raises ``ValueError`` for an unknown engine, or
    ``engine="sch_gd"`` / ``engine="auto"`` (SR-1729) on a CircuitSpec input (sch_gd reads
    ``_lib_symbols`` off the dict) — ``schematic=False`` excepted, it runs no engine.
    """
    # Accept spec dicts that carry ``_lib_symbols`` (extractor output) —
    # forwarding them to the emitter lets project-local UL / SnapEDA parts
    # round-trip without a disk-backed library path.
    # sch_gd schematic engine needs the original dict spec (run_on_spec reads its
    # _lib_symbols + re-parses non-strict); capture it before parse. A CircuitSpec
    # input carries no _lib_symbols to forward, so engine='sch_gd' rejects it.
    engine = opts.engine
    from silkrein.schematic.authoring.sch.entry import check_engine
    check_engine(engine, "build_project")                  # SR-1732: "legacy" is gone
    check_sheet_layout(opts.sheet_layout)                                        # #366
    if engine == "sch_gd" and opts.sheet_layout == "auto":     # the caller named the engine
        opts = replace(opts, sheet_layout="search")
    # SR-1728: a board-only build writes no schematic, so there is nothing to reuse.
    if not opts.schematic and opts.reuse_schematic is True:
        msg = ("build_project: reuse_schematic=True with schematic=False — a board-only "
               "build emits no schematic, so there is none to reuse")
        raise ValueError(msg)
    if engine == "auto":
        # SR-710: sch_gd is the DEFAULT schematic engine. "auto" resolves to it for
        # every dict spec. It used to fall back to legacy for a multi-unit design
        # (duplicate refs — the SR-229 per-unit form), citing SR-968: "the sch_gd
        # net_merge oracle is blind on multi-unit netlists". That was measured
        # stale in SR-1730: sch_gd has placed the per-unit form as independent
        # bodies since SR-1038, and tests/test_demo_regen_canary.py holds it to
        # EXACT netlist partitions and zero ERC errors on ecc83 / pic_programmer
        # (legacy's own emit of the same specs is the one that is ratcheted, not
        # exact). The one multi-unit shape sch_gd still cannot emit — a single
        # entry whose extra units have congruent pin positions — is refused by
        # check_multi_unit_emission, which keys on that geometry, not on
        # duplicate refs. Explicit engine= callers are untouched.
        #
        # SR-1729: a CircuitSpec input used to fall back too, SILENTLY — a different
        # writer, held to different strictness, for the caller who parsed the dict
        # one call earlier. sch_gd reads _lib_symbols and the placement / motif
        # hints off the dict, none of which survive the CircuitSpec round-trip, so
        # a dict cannot be recovered without loss. Refuse with the remedy instead.
        # A board-only build (SR-1728) runs no schematic engine, so it is exempt.
        if not isinstance(spec, dict) and opts.schematic:
            msg = ("build_project(engine='auto') got a CircuitSpec; the schematic engine "
                   "(sch_gd) needs the JSON dict it was parsed from — it reads _lib_symbols "
                   "and the placement / motif hints off the dict, none of which a "
                   "CircuitSpec carries. Pass the dict, or schematic=False for the board "
                   "only (the legacy writer that took a CircuitSpec is gone)")
            raise ValueError(msg)
    # SR-1732: one schematic engine. A board-only build (schematic=False) resolves to it
    # nominally and runs nothing.
    engine = "sch_gd"
    # SR-707 — the strictness defaults measured corpus-clean on sch_gd; explicit args win.
    # (The legacy writer's report-only table went with it, SR-1732.)
    strict_defaults = resolve_strict_defaults(
        engine,
        strict_wire_on_pin=opts.strict_wire_on_pin,
        strict_visual_short=opts.strict_visual_short,
        strict_wire_on_body=opts.strict_wire_on_body,
        strict_net_merge=opts.strict_net_merge)
    # HDI gate: the via-in-pad escapes (the multi-rail wide-net ``via_in_pad_fanout``
    # and the external-FET ``gate_escape``) stamp fine-pitch via-in-pad copper at
    # sub-standard-via geometry — i.e. they assume a microvia/HDI-capable fab
    # process (design/tps65263_routing_residual_2026-06-29.md). Standard vias are
    # the default: unless the caller opts into ``hdi_via_escape``, suppress BOTH
    # microvia levers so an MCP consumer gets a standard-via-manufacturable board.
    # ``hdi_via_escape=True`` re-enables them (gate_escape then auto-recognizes a
    # half-bridge via its ``None`` default; via_in_pad_fanout honors the caller's
    # mode). This is a master switch — it overrides an explicit lever value so
    # microvias never appear without an HDI opt-in.
    via_in_pad_fanout, gate_escape = opts.via_in_pad_fanout, opts.gate_escape
    if not opts.hdi_via_escape:
        via_in_pad_fanout = ""
        gate_escape = False
    # SR-708: a lever budget only means anything to the sch_gd selector; one that
    # cannot reach it (a board-only build, below) is said so in the ONE list a
    # caller reads rather than silently dropped.
    lever_budget_warnings: list[str] = []
    # SR-1728: on a board-only build the budget is inert whatever the engine — no
    # schematic, no selector. Same rule as above: say so in the one list a caller
    # reads, rather than swallowing the knob.
    if not opts.schematic and opts.lever_budget_seconds is not None:
        lever_budget_warnings = [
            (f"lever_budget_seconds={opts.lever_budget_seconds} ignored: schematic=False "
             f"builds no schematic, so no lever selector runs")]
    spec_dict_for_gd = spec if isinstance(spec, dict) else None
    if spec_dict_for_gd is None and opts.schematic:
        raise ValueError(
            "build_project(engine='sch_gd') requires a dict spec (the sch_gd pipeline "
            "reads _lib_symbols from it); pass the JSON spec, not a CircuitSpec")
    opts = replace(
        opts, engine=engine,
        strict_wire_on_pin=strict_defaults["strict_wire_on_pin"],
        strict_visual_short=strict_defaults["strict_visual_short"],
        strict_wire_on_body=strict_defaults["strict_wire_on_body"],
        strict_net_merge=strict_defaults["strict_net_merge"],
        via_in_pad_fanout=via_in_pad_fanout, gate_escape=gate_escape)
    return opts, strict_defaults, lever_budget_warnings, spec_dict_for_gd


#: How a board-only build's "the schematic would have been refused" warnings open.
_SHEET_ONLY_PREFIX = ("schematic=False: the board was built, but a schematic of this spec "
                      "would be REFUSED — ")


def _sheet_only_warnings_of(auto_split_info: dict) -> list[str]:
    """The sheet planner's own "would be refused" warnings (SR-1889), so a board-only
    result carries them in the one ``warnings`` list a caller reads."""
    return [w for w in auto_split_info.get("warnings", []) if w.startswith(_SHEET_ONLY_PREFIX)]


def _multi_sheet_multi_unit_gate(opts: _BuildOptions, conflicts: dict, warnings: list[str]) -> None:
    """SR-2433 (was SR-229 v1) — a multi-unit part cannot be drawn ACROSS sheets: the
    sub-sheet emitter is one single-sheet ``build_sch`` per sheet, so every unit of a
    ref must sit on one of them. ``conflicts`` is ``{ref: sheets}`` for the refs whose
    units declare different sheets — a ref whose units all share a sheet is fine and
    never reaches here. A sheet-only limit: a full build refuses; a board-only build
    (SR-1889) writes no hierarchy, does not care which sheet a unit would have been drawn
    on, and gets the refusal as a warning."""
    from silkrein.schematic.authoring.sch.multi_unit_sheets import format_sheet_conflicts
    msg = ("build_project: multi-unit parts whose units span sheets cannot be drawn on "
           "a multi-sheet design — every unit of a ref must sit on ONE sheet: "
           f"{format_sheet_conflicts(conflicts)}. Give all of the ref's units the same "
           "'sheet' (a unit with no 'sheet' inherits its siblings').")
    if opts.schematic:
        from silkrein.authoring.authoring.sch_refusals import SheetPlanRefusal
        raise SheetPlanRefusal(          # #403: still a NotImplementedError
            "sheet_plan", msg, parts=sorted(conflicts),
            detail={"unit_sheets": {r: list(s) for r, s in sorted(conflicts.items())}},
            hint="give every unit of each named ref the same 'sheet'")
    warnings.append(f"{_SHEET_ONLY_PREFIX}{msg}")


def _sheet_only_gate_warnings(opts: _BuildOptions, circuit) -> list[str]:
    """SR-1889 — the gates whose ONLY subject is the emitted schematic, run as warnings on
    a board-only build (``schematic=False``, SR-1728); ``[]`` on a full build, where
    :func:`_parse_and_gate` runs them as refusals.

    Today that is the net-name check (SR-3554: KiCad drops a line break from the net name
    a label gives) and the multi-unit emission check (SR-968): stacked congruent units fuse
    nets on the SHEET; the board carries one footprint per ref whichever way the units
    are listed. Refusing a board for it made a caller who supplies only a floorplan
    restructure the spec for a schematic it did not ask for.
    """
    if opts.schematic:
        return []
    from silkrein.authoring.authoring.multi_unit_gate import (
        MultiUnitEmissionError,
        check_multi_unit_emission,
    )
    from silkrein.authoring.authoring.net_name_gate import schematic_net_name_warning
    names = schematic_net_name_warning(circuit)         # SR-3554
    warnings = [f"{_SHEET_ONLY_PREFIX}{names}"] if names else []
    from silkrein.authoring.authoring.no_connect_gate import no_connect_pin_warning
    nc_pins = no_connect_pin_warning(opts, circuit)     # #620
    if nc_pins:
        warnings.append(f"{_SHEET_ONLY_PREFIX}{nc_pins}")
    try:
        check_multi_unit_emission(circuit, opts.extra_lib_symbols, opts.engine)
    except MultiUnitEmissionError as exc:
        warnings.append(f"{_SHEET_ONLY_PREFIX}{exc} The board has one footprint per ref and "
                        "is unaffected.")
    return warnings


def _parse_and_gate(opts: _BuildOptions, spec) -> tuple[_BuildOptions, CircuitSpec, object, object]:
    """Stage 2 — parse the spec and run the refusal gates that must fire BEFORE any
    file is written: the net-name checks (SR-3586 on every build, SR-3554 on a schematic
    build), the multi-unit emission
    check (SR-968) and the electrical-safety isolation topology check (SR-749 / SR-750).

    The SR-3554 and multi-unit checks have the emitted SHEET as their only subject, so a
    board-only build (``schematic=False``) does not run them here —
    :func:`_sheet_only_gate_warnings` reports what the schematic would have been refused
    for (SR-1889). The footprint parse, the SR-3586 net-name check and the isolation gate
    protect the board and run on every build.

    Returns ``(opts, circuit, iso_topology, iso_ruleset)``; ``opts.extra_lib_symbols`` is
    filled from the dict spec's ``_lib_symbols`` when the caller passed none.
    """
    extra_lib_symbols = opts.extra_lib_symbols
    if isinstance(spec, dict):
        if extra_lib_symbols is None:
            extra_lib_symbols = spec.get("_lib_symbols")
        circuit = pcb_writer.parse_spec(spec, strict=opts.strict_footprints)
    else:
        circuit = spec
    refuse_unknown_motifs(circuit)        # #365: a declared motif must be registered
    if (old := kicad_5_footprint_error(circuit.parts)) is not None:   # #1250: no board of it
        raise old

    # SR-968 — multi-unit symbol refusal gate. Runs BEFORE any file is written:
    # a spec that wires units the chosen engine cannot emit without bonding
    # distinct nets refuses with a structured reason instead of shipping a
    # silently-wrong netlist. Sound specs (single-unit symbols, legacy SR-229
    # per-unit entries, sch_gd supply-bank extra units) pass untouched.
    # SR-3586 — an empty name, or a character no XML file can hold: refused on EVERY build.
    from silkrein.authoring.authoring.net_name_gate import check_net_names
    check_net_names(circuit)
    if opts.schematic:
        # SR-3554 — a net name KiCad's schematic netlist cannot carry (a line break).
        from silkrein.authoring.authoring.net_name_gate import check_schematic_net_names
        check_schematic_net_names(circuit)
        from silkrein.authoring.authoring.multi_unit_gate import check_multi_unit_emission
        check_multi_unit_emission(circuit, extra_lib_symbols, opts.engine)
        from silkrein.authoring.authoring.no_connect_gate import check_no_connect_pins
        check_no_connect_pins(opts, circuit, extra_lib_symbols)     # #620
        from silkrein.authoring.authoring.pad_binding_gate import check_nodes_have_pads
        check_nodes_have_pads(opts, circuit, extra_lib_symbols)     # #693
        from silkrein.authoring.authoring.supply_pin_gate import check_supply_pins
        check_supply_pins(opts, circuit, extra_lib_symbols)         # #854

    # SR-749 / SR-750 — electrical-safety isolation. Runs on EVERY build (it is
    # inert on a spec with no domain tags) and BEFORE any file is written, so
    # a domain bridge refuses instead of emitting a bundle that DRC would
    # call clean. Also derives the SR-750 spacing rule set from the SAME
    # net→domain assignment the checker used.
    iso_topology, iso_ruleset = _isolation_gate(
        circuit, opts.strict_isolation, standard=opts.isolation_standard)
    return replace(opts, extra_lib_symbols=extra_lib_symbols), circuit, iso_topology, iso_ruleset
