"""Placer config, the agent-facing strategy seam, and the result type.

Split out of :mod:`board_placer` (SR-604); re-exported there.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Optional

from ..pcb_writer import CircuitSpec
from .board_score import BoardScore

# Per-side routing margin used when no board (hence no design rules) is given.
# Matches the generic_2layer rule: clearance 0.15 + track 0.2 / 2 = 0.25 mm,
# i.e. between two adjacent parts a full (clearance + track + clearance) = 0.5 mm
# routing channel opens up on top of each courtyard's own body clearance.
_DEFAULT_ROUTING_CHANNEL_MM = 0.25

# Manufacturability cross-net pad-gap floor for the considerations refine: a full
# (clearance + track + clearance) routing channel. The considerations objective
# may tighten BELOW the cascade seed's gap (the datasheet-tight hand golds do — and
# route clean), so the seed-relative floor is relaxed to this constant; the HARD
# body-overlap ceiling still forbids collisions, and the route suite is the real
# routability check.
_CONSIDERATIONS_GAP_FLOOR_MM = 0.5

# Relative-anchor budget relaxation for the considerations refine: the datasheet
# golds straddle a decap between its power and ground pins (nearest pad ~1.6× the
# tight recipe max_dist from the power pin), so the HARD anchor is loosened by this
# factor to let that gold arrangement be reached. The considerations objective +
# best-of-N keep the cap close, so this only widens the *legal* region.
_CONSIDERATIONS_ANCHOR_RELAX = 2.5

# Outline padding for the considerations refine so a re-sided companion can sit
# outboard of the seed footprint (the final outline is recomputed to fit all parts).
_CONSIDERATIONS_OUTLINE_PAD_MM = 5.0

# Annealing safety: a strict hill-climb stays near the safe seed, but Metropolis
# wanders and can exploit the loose center-to-center gap floor into edge-touching
# (shorting) pads, and trade the low-weight orient term into a broadside cap — both
# invisible to the selection metric (placement_mean). So the ANNEALING acceptance
# adds (a) a stricter cross-net pad-gap floor (center-to-center, sized so 0.5 mm
# pads keep real edge clearance) and (b) an orient-non-worsening guard (the count of
# pads facing their IC pin never drops below the seed's). Strict climb is untouched.
_CONSIDERATIONS_ANNEAL_GAP_MM = 1.0


#: SR-1917 — when the board is arranged around its main IC (``pin_order``).
PIN_ORDER_MODES = ("off", "requested", "always")


@dataclass
class BoardPlacerConfig:
    """Knobs for the deterministic cascade. Defaults target small designs."""
    board_margin_mm: float = 2.0          # inset of interior parts from edge
    # Phase 16 A2: inset an ``edge``-anchored part's courtyard from the board
    # edge so its copper keeps board-edge clearance (courtyard gives 0.25 mm; a
    # ~0.5 mm copper-to-edge rule needs a touch more) while staying within the
    # connector-on-edge tolerance (``edge_tolerance_mm``, 1.0) so an edge-pinned
    # connector still scores as "on the edge". 0.5 mm clears both.
    edge_anchor_inset_mm: float = 0.5
    cluster_gap_mm: float = 1.5           # gap between parts inside a cluster
    inter_cluster_gap_mm: float = 5.0     # gap between adjacent clusters
    decoupler_proximity_mm: float = 1.5   # cap near-pad → IC pad target gap
    # SR-2564: a ``decouples`` cap whose pad lands farther than this from its pin
    # is reported in ``decouplers_far`` (and warned), never as snapped.
    decoupler_far_mm: float = 3.0
    # SR-2564: put each cap declared for a ball of an AREA-ARRAY part on B.Cu
    # under that ball (``authoring.pcb.decap_underside``). The spec asks for it
    # with ``board.backside_decouplers`` or a cap's own ``layer: "B.Cu"``.
    backside_decouplers: bool = False
    # SR-2947: how those caps are planned. "ref_order" (default) places them one
    # at a time, each at its nearest pose; "pitch_first" plans them together
    # for the most supply pads within one pitch of their via site
    # (``decap_underside_assign``). The spec asks with
    # ``board.backside_decoupler_plan``.
    backside_decoupler_plan: str = "ref_order"
    # Phase 17 D2: relative-to-pin anchor — companion near courtyard edge → pad
    # gap. Smaller than the decoupler proximity (these hug the pin tighter than a
    # generic decap) and uses the *bare* courtyard, so the pair is pinned tight.
    rel_anchor_gap_mm: float = 0.5
    # Phase 17 §11 pt 6 (T1c): place a ``side="opposite"`` companion (the BTST boot
    # cap) on the BACK (B.Cu) — via'd to the BTST/SW pins — instead of the near-side
    # front fallback. Opt-in (default off ⇒ ``opposite`` stays near-side front, so
    # the shipped recipes are byte-identical); the golden / datasheet-fidelity path
    # turns it on. The companion is seated on the back near its pin, and front-side
    # parts do not push it away (#634).
    backside_opposite: bool = False
    # Density-driven back-side relocation (opt-in): the refs the eligibility
    # classifier (authoring.pcb.backside.select_backside_relocations) chose to move
    # to B.Cu to free top-side routing channels for the critical nets. Empty ⇒ no
    # relocation (byte-identical). They are packed on the back from the start
    # (SR-3513) and may lie under front-side parts (#634); the build path computes
    # the set from the bound recipe.
    backside_relocate_refs: frozenset = field(default_factory=frozenset)
    # #1169: move an IC and the parts its layout recipe holds to it, as one body, to where
    # they are on the board and clear of the parts that stay (``recipe_group``). The build
    # sets it for a second try when the first placement with a recipe is not legal.
    fit_recipe_groups: bool = False
    # #1261: with it, for a third try: the parts seated beside that body are kept clear of
    # the parts that stay as well, not only those nothing later moves.
    fit_seated_parts: bool = False
    # Cluster a buck/boost's VOUT output caps at the inductor's OUTPUT pad (a tight
    # SW→L→VOUT→Cout chain) instead of letting the orphan seeder column them on the
    # IC's far side — so the VOUT power node is local and doesn't cross the board
    # (the max38641 inductor-route fix). Opt-in; default OFF keeps the gold corpus
    # byte-identical. ``tight_decaps`` golds enable the same path via their anchors.
    cluster_output_caps: bool = False
    # Per-channel SPOKE placement (item #1). When a multi-rail QFN (tps65263) fans
    # a whole channel onto one IC edge, the 1-D side_hint row overflows the
    # courtyard corners; the default path relaxes the corner window and crams the
    # overflow PAST the corners (onto the adjacent octant). With this flag the
    # packer WRAPS the overflow into deeper radial RANKS — a real spoke — instead.
    # Opt-in; default OFF keeps every other board (golds + the tightly-tuned
    # single-rail bucks bq25622/tps59124/tps546c23) byte-identical. The rank-wrap
    # has non-local legalizer effects that regress side-fidelity / re-introduce
    # shorts on those boards, so it is scoped to the multi-rail recipe only.
    rank_wrap_overflow: bool = False
    # Drop an IC's side_hints when they don't reproduce the footprint pinout
    # (the scorer's synthetic-footprint guard, mirrored at placement time) so
    # companions fall back to their pin edges. Large intent-score win on the
    # hint-systematic boards (tps546c23 0.603→0.828, tps59124 0.802→0.835) —
    # but **FR-measured NEGATIVE for routability** (×3 interleaved, FANOUT=0:
    # tps546c23 7→8, tps59124 8→14 unrouted): the junk-hinted edges were
    # accidentally FR-friendly (spread companions = open escape corridors),
    # pin-tight fallback crowds the pin ring. Opt-in; default OFF keeps every
    # board byte-identical. Turn on for intent-score-tier placement work only;
    # default-ON needs routability-aware selection (SR-65) first. See
    # design/side_hint_reliability_gate_2026-07-17.md.
    strip_unreliable_side_hints: bool = False
    # SR-1404 — trial the hot-loop decouplers' ORIENTATION on the finished board.
    # ``_orient_toward`` aims ``face_pad`` (the pad on the POWER net) at the pin
    # along the escape normal, which for a collinear two-pad cap structurally
    # throws the GROUND pad ~180 degrees away from the IC's ground pin — the
    # reversed-decoupler geometry the grader's T2b quad exists to penalise. No
    # seed-time rule can fix it (three were built and measured on SR-1404; the best
    # made tps56a37 WORSE), because the packer, the legalizer and the intent
    # refine all move the cap after the angle is chosen. So: re-place the board
    # with the candidate rotation and keep it only if the finished hot loop is
    # strictly better. See :func:`_loop_orient_search`.
    loop_orient_trial: bool = False
    # ``{ref: rotation_deg}`` forced onto a ``side_hint`` companion, overriding
    # ``_orient_toward``. Set by :func:`_loop_orient_search` on its trial
    # placements; a caller may also set it to pin a known-good orientation.
    # ⚠ ``None`` vs ``{}`` is load-bearing: not-None is the trial's recursion
    # guard (see :func:`place_board`), so ``{}`` means "inside a trial, force
    # nothing" while ``None`` means "no trial has been entered".
    loop_orient_force: dict[str, float] | None = None
    # SR-596 framing 1 — PER-CLUSTER rotation. ``_orient_min_trace`` evaluates only
    # ``{base, base+180}`` (the authored axis), so a companion can never turn onto
    # the other axis even when that is the trace-length-optimal pose. Freeing every
    # companion independently was measured to break the column (LIMITATIONS: tps61235
    # M4 1.0 -> 0.5, M1 0.79 -> 1.40), because rotation, the AABB and the legalizer's
    # packing are coupled. This knob is the BOUNDED version: one rotation DELTA per
    # cluster (an IC edge / ``side_hint`` group), applied to every member, chosen on
    # the FINISHED board. Opt-in; default OFF ⇒ every board byte-identical. See
    # :func:`_cluster_rotation_search` and
    # ``design/rotation_per_cluster_m1m4_2026-09-19.md`` for the measurement.
    cluster_rotation: bool = False
    # ``{ref: rotation_deg}`` forced onto an ``orient`` companion, overriding both
    # ``_orient_min_trace`` (offset/intent anchors) and ``_orient_toward``
    # (side_hint anchors). Set by :func:`_cluster_rotation_search` on its trials.
    # ⚠ Same ``None`` vs ``{}`` contract as ``loop_orient_force``: not-None is the
    # search's recursion guard, so ``{}`` means "inside a trial, force nothing".
    cluster_rot_force: dict[str, float] | None = None
    # SR-1230: derive ``decouples`` for un-annotated two-terminal caps (one pad on
    # a ground net, the other on a net with exactly ONE IC pin and no inductor)
    # so a bare spec snaps its bypass caps instead of packing a grid. Only acts
    # when the spec carries no recipe/relative anchors (those own the caps) ⇒
    # every recipe build and every annotated spec is byte-identical.
    infer_decouples: bool = True
    #: SR-1327. Infer connector-class parts (a ``J``-prefixed ref) and anchor them
    #: to a board EDGE, the way ``infer_decouples`` infers bypass caps. An
    #: un-annotated ``J1``/``PinHeader_1x02`` was placed 9.15 mm inside a
    #: 19 x 34 mm board — nothing can be plugged into it there, and it dragged
    #: the power MST to 34.66 mm against a 28.64 mm floor.
    #:
    #: Explicit annotation always wins: ``part.edge`` picks the side, and
    #: ``role``/``placement_prefs.edge_connectors`` still qualify on their own.
    #: OFF by default while the corpus blast radius is measured — every board
    #: with a J part moves, so this is a placement change, not a report change.
    infer_connectors: bool = False
    # SR-1917: on a board whose connectors were moved to the edges (SR-1899 — the
    # one-column strip did not fit), arrange the board around its main IC's
    # pin order: rotate the hub, order / flip the connectors to match it, and
    # seat every other interior part by the pins it attaches to
    # (``pin_order.py``). One of :data:`PIN_ORDER_MODES`:
    #
    # - ``"requested"`` (default) — only against a REQUESTED outline, where the
    #   shelf pack is the problem: rp2040_min at 64 x 36 goes from 577 ratsnest
    #   crossings / 1627 mm to 83 / 984 mm (six agent placements: 50-70 /
    #   840-905) and, routed, from 26 open + 5 DRC errors to 10 + 0. No spec in
    #   the repo's corpus has such a plan, so nothing there moves.
    # - ``"always"`` — on a free outline too. Measured and NOT the default:
    #   rp2040_min's own-outline board gets smaller (64.7 x 65.9 → 57.7 x 67.9
    #   mm, crossings 416 → 135) but routes WORSE, 2 open → 9 — given room,
    #   the spread-out shelf pack is easier on the router than a tight ring.
    # - ``"off"`` — the shelf-packed interior exactly.
    pin_order: str = "requested"
    # SR-2072: the copper gap (mm) the SR-1917 seating keeps clear outside the
    # hub's pad rows, so its pins have somewhere to fan out to.
    #
    # - ``None`` (default) — on the board's OWN outline, derived from the
    #   hub's longest pin row and the board's via / clearance
    #   (``pin_order.escape_gap_mm``; 3.35 mm for a QFN-56 at JLC's rules);
    #   against a REQUESTED outline, none. rp2040_min, one route per board:
    #   own outline with ``pin_order="always"`` 6 open → 2 (the shelf pack: 2);
    #   at 64 x 36, gaps 0 / 2 / 2.5 / 3 / 3.5 / 4 / 4.5 mm routed
    #   4 / 4 / 4 / 7 / 3 / 4 / 3 — nothing to buy, so nothing moves there.
    # - a number — that gap on either outline. Against a requested outline a
    #   part with no room outside the ring is seated inside it
    #   (``report["pin_order"]["escape_yielded"]``), and a ring that leaves a
    #   part no slot on the board at all is dropped (``escape_mm`` 0 with
    #   ``escape_wanted_mm`` set).
    # - ``0`` — none: the SR-1917 seating exactly.
    pin_order_escape_mm: float | None = None
    pack_aspect: float = 1.4              # cluster shelf-wrap aspect target
    # SR-1013: the SEQUENCE parts are shelf-packed in. The literature varies only
    # this — holding the algorithm fixed — and reports ~30 % HPWL between the
    # best and worst key (PCBAgent, ASP-DAC '25, Table 4). Ours has always been
    # "height": tallest-first, the classic first-fit-decreasing-height packing
    # heuristic, chosen for PACKING density and never swept for wirelength.
    # "height" is the default and is byte-identical to the pre-SR-1013 path.
    #   height    — tallest first (control)
    #   area      — largest courtyard area first
    #   width     — widest first
    #   nets      — most-connected first (area breaks ties)
    #   area_nets — largest area x connectivity first
    # SR-1015 adds a sixth key that is NOT a geometry key:
    #   power_flow — upstream-first, by the power-flow rank derived from the
    #                circuit itself (``pcb/power_flow.py``): net-name rail roles
    #                + hop distance through the non-ground topology, 0 at the
    #                input rail and 1 at the output rail. This is the lane-F
    #                (SR-1015) "anchor global placement on the power flow" lever:
    #                the shelf pack fills left→right, so an ascending flow rank
    #                IS the global upstream→downstream arrangement. It also
    #                orders the force-directed grid seed (``force_directed.py``)
    #                when ``global_place`` is on, so one knob means one thing on
    #                both strategies. A circuit with no derivable flow (no
    #                source- or no sink-named rail) falls back to "height", i.e.
    #                byte-identical. Default OFF — the FR arm is unrun (SR-1015).
    pack_order: str = "height"
    grid_mm: float = 0.5                  # final position snap grid
    legalize_iters: int = 400             # push-apart sweep budget
    edge_tolerance_mm: float = 1.0        # connector-on-edge slack
    # Phase 14c: per-side routing-clearance margin grown onto each part's
    # *placement* courtyard so the packer + legalizer reserve room for a trace
    # to pass between adjacent parts. ``None`` ⇒ derive from the board's
    # resolved design rules (clearance + track/2); falls back to
    # ``_DEFAULT_ROUTING_CHANNEL_MM`` when the spec carries no ``board`` block.
    # The *scoring* courtyard stays at the manufacturability clearance, so the
    # overlap metric measures true body clearance, not this routing inflation.
    # Measured knee: 0.25 mm/side clears courtyard overlaps on dense fixtures
    # while keeping HPWL/area modest; 0.5 mm/side over-spaces and the chaotic
    # push-apart legalize re-introduces overlaps. (See phase14c kickoff.)
    routing_channel_mm: Optional[float] = None
    # Phase 14c Track 2: opt-in Pass G hill-climb refine after the deterministic
    # cascade. Scores in-process with BoardScore every iteration (the board
    # emitter is linear, so the score is faithful — no per-iteration real-emit
    # needed; a real DRC/route gates only the final artifact). Off by default —
    # the cascade alone is the V1 deliverable; refine is the deeper HPWL lever.
    refine: bool = False
    refine_iters: int = 600        # moves attempted per restart
    refine_stall: int = 150        # consecutive rejects before a restart gives up
    refine_step_mm: float = 0.5    # shift granularity (keep == grid_mm to stay on-grid)
    refine_seed: int = 0           # base RNG seed; restart i uses seed+i
    refine_restarts: int = 4       # multi-restart count (different basins; keep best)
    # Phase 15: which continuous objective the refine minimises under the HARD
    # lex tiers. ``"hpwl"`` (default) reproduces the 14c refine byte-for-byte —
    # the bare wirelength tie-break. ``"routability"`` swaps in the slice-1
    # *validated* routability_cost (continuous escape-deficit + demoted HPWL):
    # escape_deficit was the only family that predicted routed failure (ρ≈−0.56,
    # robust across fixtures); HPWL alone predicts length not failure (the 14c
    # trap, quantified). Default-off ⇒ byte-identical. See
    # ``design/phase15_slice1_proxy_validation.md``.
    refine_objective: str = "hpwl"   # "hpwl" | "routability" | "intent"
    # Phase 19 R4: the datasheet-intent objective. ``"intent"`` makes the refine
    # minimise ``1 − placement_score`` of the datasheet-compliance rubric
    # (loop area, proximity, side-of-IC, isolation) under the same HARD lex tiers
    # — so the hill-climb polishes the recipe-seeded placement toward the
    # manufacturer's written layout intent rather than bare wirelength. Needs
    # ``intent_plan`` (built by ``intent_objective.build_intent_plan`` from the
    # bound recipe); when absent the objective is a no-op (cost 0) and the refine
    # degrades to lex-only. Default-off ⇒ byte-identical. The courtyard-overlap
    # HARD tier enforces the physical proximity floor, so the objective need only
    # say "closer/smaller is better". See design/datasheet_rubric_*.
    intent_plan: Optional[object] = None
    # Phase 19 R4: optional routability term on the intent objective — adds
    # ``intent_w_route · escape_deficit`` so the refine seeks a board that is both
    # datasheet-faithful AND routable (escape_deficit saturates at
    # ``refine_target_mm`` of foreign-pad clearance, so it only spreads crowded
    # pads, never the whole board). 0 ⇒ pure intent (byte-identical). The
    # gap-floor + overlap-area refine guards already keep intent route-SAFE; this
    # term makes it route-SEEKING where that doesn't cost intent.
    intent_w_route: float = 0.0
    # Phase 19 (figure-reconcile): a seed-anchor regularizer on the intent
    # objective — penalize per-part drift (position + rotation) from the
    # figure-faithful cascade seed so the refine keeps the datasheet figure
    # (side_hint / datasheet_ref / intent_ref) and the DRC-clean pad↔stamped-
    # copper spacing, taking only gains that don't walk parts off it. 0 ⇒ off.
    intent_anchor_w: float = 0.0
    intent_anchor_rot_w: float = 0.02  # mm-equivalent per degree of rotation drift
    # Phase 19 (real-loop gate): hard non-worsening tier on the *real* hot-loop
    # mounting inductance (``intent_objective.hot_loop_inductance_nh`` — the
    # commutation loop the recipe grader measures, NOT the rubric's loop term,
    # which is anti-correlated with it in the refine's gain regime). When on, the
    # intent refine never accepts a move that raises the hot-loop inductance above
    # the cascade seed's, so the loop is protected independent of the rubric while
    # the refine still gains on non-loop parts. Off ⇒ no gate (legacy).
    intent_loop_gate: bool = False
    # Fine-arrangement (placer_fine_arrangement kickoff): the GATE's own placement
    # scorer as the refine objective. ``refine_objective="considerations"`` makes
    # the hill-climb minimise ``1 − placement_mean`` of the in-memory
    # considerations surrogate (``considerations_objective`` — loop_min / decouple /
    # isolation / path_short / node_min), so the placer optimises the SAME quantity
    # the gate grades it on (the intent rubric is anti-correlated on the decouple
    # GND-leg / node-span considerations the gate scores). Needs ``considerations_
    # plan`` (built by ``build_considerations_plan`` from the bound recipe); absent ⇒
    # the objective is a no-op (cost 0). Default-off ⇒ byte-identical. Pairs with
    # ``reside_move`` (the coarse move the local nudge lacks) + best-of-N selection
    # by the REAL file scorer (recipes.place_best), which is the judge.
    considerations_plan: Optional[object] = None
    # Coarse "re-side a companion to a different IC edge" move in the refine — the
    # move a 0.5 mm nudge can't make (migrate a companion across the IC body). Only
    # accepted when it lowers the objective under the HARD lex tiers, so it can never
    # regress. Off by default ⇒ the move set is byte-identical.
    reside_move: bool = False
    # Metropolis (simulated-annealing) acceptance for the considerations refine: a
    # move that RAISES the continuous considerations cost by Δ is still accepted with
    # probability exp(−Δ/T), T cooling geometrically from ``anneal_T0``. Lets the
    # search cross the intermediate-cost hump a strict hill-climb can't (the
    # lmr33630 coordinated node arrangement). The HARD lex tiers (overlap / anchor /
    # off-board) are NEVER traded — only the continuous objective anneals — and the
    # gap/overlap/loop guards still hold, so an annealed move is always legal. The
    # BEST-seen layout is returned (the walk wanders; the best is kept). Off by
    # default ⇒ strict hill-climb (byte-identical). Scoped to refine_objective=
    # "considerations".
    refine_anneal: bool = False
    anneal_T0: float = 0.05        # initial temperature (≈ the cost-gap scale)
    anneal_cooling: float = 0.99   # geometric T decay per iteration
    refine_target_mm: float = 2.0    # escape-deficit soft comfort target (mm)
    refine_w_route: float = 1.0      # weight on escape_deficit
    refine_w_len: float = 0.25       # weight on the demoted HPWL length term
    # Phase 15 slice 4 (P1): comfort gate on the demoted length term. The
    # routability objective's job is *routability*, not length. A comfortable
    # cascade (every pad ≥ refine_target_mm from a foreign pad ⇒ escape_deficit
    # ≈ 0) already routes — it's the 14c channel-packed baseline. The escape term
    # then has no gradient, so the only thing ``w_len·hpwl`` can do is compact for
    # length, eroding the cascade's routing-channel structure. On the 47-part mcu
    # subset that broke an otherwise-clean route (routed dirty 0→108), and slice 4
    # proved the damage is STRUCTURAL, not pad-congestion: a ceiling on
    # escape_deficit at a larger channel target (4 mm) — which separated the
    # cascade/compacted pair and passed the corpus ρ gate — STILL routed dirty 108
    # when used as a per-move guard (the proxy correlated but wasn't causal; like
    # RUDY before it). So no route-free proxy distinguishes a refine move that
    # erodes channels from one that doesn't. The safe, oracle-validated fix is to
    # not compact a comfortable board at all: when the seed's escape_deficit ≤
    # this eps, ``w_len`` is forced to 0, so the routability refine makes no length
    # moves and leaves the clean cascade untouched. Crowded seeds (escape_deficit
    # ≫ 0 — the slice-2 recovery regime, measured at 7…16) keep the demoted w_len,
    # so that proven path is byte-identical. Scoped to refine_objective=
    # "routability"; the "hpwl" objective is the raw 14c length lever, untouched.
    refine_comfort_eps: float = 1e-6
    # Phase 15 idea C: opt-in force-directed *global* placement replacing the
    # cascade's constructive B/C/D/E steps with a spring/repulsion relaxation,
    # then the same F legalize + G refine. Off by default ⇒ byte-identical
    # cascade. Springs = wirelength gradient; courtyard repulsion = density
    # spreading (the validated clearance signal, NOT RUDY). See
    # ``force_directed.py`` + ``design/phase15_slice3_global_placer.md``.
    global_place: bool = False
    fd_iters: int = 500          # max relaxation iterations
    fd_attract: float = 0.10     # net-spring strength
    fd_repel: float = 0.50       # courtyard-repulsion strength
    fd_init_temp_mm: float = 4.0 # initial per-step displacement cap (cooled down)
    fd_cooling: float = 0.985    # temperature decay per iteration
    fd_tol_mm: float = 0.01      # stop when the largest step falls below this
    fd_clearance_mm: float = 1.0 # extra repulsion band beyond courtyard contact
                                 # (stops springs over-compacting dense boards)
    # Phase 15 slice 4 P2: self-tuning clearance. A fixed fd_clearance_mm doesn't
    # scale — it spreads small boards fine but the 47-part mcu subset's
    # accumulated spring pull overwhelms it (gap_min 0.36, 4 courtyard overlaps,
    # routed dirty 118), and a flat *larger* band over-spreads small boards
    # (crossbar hpwl +160%). When ``fd_adaptive`` is on, the band is escalated by
    # ``fd_clearance_step_mm`` (up to ``fd_adaptive_tries`` relaxations) until the
    # relaxation reaches 0 inflated-courtyard overlaps: small boards stay at the
    # default band (unescalated, keep the tight slice-3 win), a crowded large
    # board escalates until its courtyards have routing room. Oracle (mcu): the
    # spread global routes dirty 1 at −30% length vs slice-3's 118. Default off ⇒
    # ``global_place`` behaves exactly as slice 3.
    fd_adaptive: bool = False
    fd_clearance_step_mm: float = 0.5  # clearance escalation step (mm)
    fd_adaptive_tries: int = 8         # max relaxations (clearance ladder length)
    # Phase 15 slice 5 (5c): keep escalating the adaptive clearance this many
    # bands *past* the first 0-overlap layout — but ONLY for a board that had to
    # escalate past the default band to become legal (crowded / large). The first
    # legal (0-overlap) band satisfies manufacturability, but the global placer's
    # lone residual on the 47-part mcu subset (routed dirty 1) is a *routing*-
    # margin shortfall, not a legality one: one more clearance band turns it clean
    # (oracle dirty 1→0 at −36% vs cascade; +2 bands over-spreads back to dirty 2,
    # so 1 is the validated sweet spot). A board legal at the default band is
    # already comfortably spread (slice-3's tight win) and is left untouched
    # (margin 0), so small boards stay byte-identical regardless of this value.
    # The "global" strategy (placer_config) sets this to 1; default 0 here keeps a
    # bare BoardPlacerConfig(fd_adaptive=True) byte-identical to the slice-4 P2
    # placer. Within the extra window only a *still*-0-overlap band is accepted
    # (the chaotic legalizer can re-introduce an overlap at a larger band).
    fd_adaptive_margin_bands: int = 0



# "power_flow" (SR-1015) is the one key that is not a geometry key — it reads the
# derived power-flow rank (``pcb/power_flow.py``) and is a NO-OP falling back to
# "height" on a circuit whose flow cannot be derived.
PACK_ORDERS = ("height", "area", "width", "nets", "area_nets", "power_flow")



# --- Phase 15 slice 5: agent-facing placement-strategy seam ----------------
# The validated knobs (force-directed global placement + self-tuning adaptive
# clearance + the routability refine objective) all live on BoardPlacerConfig,
# a Python dataclass. The MCP / build_project / build_pcb surface crosses a
# JSON boundary, so the public seam is a small *strategy name* that selects a
# vetted bundle of those knobs rather than a free-form dataclass.
PLACEMENT_STRATEGIES = ("auto", "cascade", "global")
#: The cascade as it comes, asked for by name: known by identity, not by its fields.
CASCADE = BoardPlacerConfig()


def placer_config(
    strategy: str = "auto",
    *,
    refine: bool = False,
    refine_objective: str = "hpwl",
    pack_order: str = "height",
) -> Optional[BoardPlacerConfig]:
    """Map an agent-facing placement *strategy* name to a ``BoardPlacerConfig``.

    Returns ``None`` for the plain default (``"auto"`` with no refine and the
    default objective). Otherwise returns a config with the strategy's vetted knobs:

    - ``"auto"`` — nobody chose: the floorplan, or the cascade where that is not the
      default (:mod:`.default_placer`, #162). A knob set beside it is the cascade's.
    - ``"cascade"`` — the deterministic constructive cascade (Phase 14b), whatever the
      default is. Without a knob this is :data:`CASCADE`, which a layout recipe may
      still replace by its own config, as it does the default.
    - ``"global"``  — force-directed global placement with the slice-4-P2
      self-tuning adaptive clearance plus the slice-5c +1 routing-margin band
      (``global_place=True, fd_adaptive=True, fd_adaptive_margin_bands=1``).
      The oracle showed it routes clean and 30–69 % shorter on small boards
      (≤~13 parts) and — with the +1 margin band — clean and −36 % shorter on
      the 47-part mcu subset: *strictly* better than the cascade on both scales
      tested. (The margin band is escalated-only, so small boards that clear at
      the default band are byte-identical to the bare adaptive placer.)

    ``pack_order`` (SR-1013 / SR-1015) selects the shelf-pack SEQUENCE — see
    :data:`PACK_ORDERS`. ``"power_flow"`` is the SR-1015 power-flow anchor lever:
    the arrangement runs input rail → IC → output rail, derived from the circuit
    with no recipe or datasheet figure. Measured −35.3 % HPWL over 24 corpus +
    gallery boards (21 wins, 3 no-flow ties, 0 losses, all hard tiers clean) —
    but **flat on the rule-compliance gate (+0.002)**, and the routing arm SR-1015
    left unrun has since been measured (SR-1154): routed by KRT on the four boards
    the issue named, ``power_flow`` is better on tps65263 (floor 20 → 15) and
    adp5052 (17 → 14), a tie on tps546c23, and **worse on tps59124** (20 → 32,
    adding a short and five hole-to-hole), reproducible ×3. Acceptance was
    "no-worse on all four", so the default stays ``"height"`` and this remains
    opt-in. FR ×3 on tps65263 agrees with KRT's sign there (12 → 11). Note
    tps59124 carried SR-1015's single largest HPWL win (−30.0 %) and is the board
    that routes worse — the objective and the router disagree on the same board.
    See ``design/power_flow_anchors_1015_2026-08-23.md`` and
    ``design/pack_order_routing_1154_2026-09-14.md``.

    ``refine`` runs the opt-in Pass G hill-climb after placement;
    ``refine_objective`` selects ``"hpwl"`` (length) or ``"routability"`` (the
    slice-1-validated escape-deficit objective). ⚠ Pairing ``refine=True`` with
    ``strategy="global"`` on a *large* board re-compacts the crowded spread seed
    (the comfort gate is inactive on a spread seed) and can undo the routability
    win — routed dirty 108 on mcu (slice-4 P2 finding). Prefer the adaptive
    *placement* alone there.
    """
    if strategy not in PLACEMENT_STRATEGIES:
        raise ValueError(
            f"unknown placement strategy {strategy!r}; "
            f"expected one of {PLACEMENT_STRATEGIES}")
    if pack_order not in PACK_ORDERS:
        raise ValueError(
            f"unknown pack_order {pack_order!r}; expected one of {PACK_ORDERS}")
    if (strategy != "global" and not refine
            and refine_objective == "hpwl" and pack_order == "height"):
        return None if strategy == "auto" else CASCADE
    is_global = strategy == "global"
    return BoardPlacerConfig(
        global_place=is_global,
        fd_adaptive=is_global,
        # +1 escalated-only routing-margin band (slice 5c): closes the large-board
        # residual (mcu dirty 1→0) while leaving small boards byte-identical.
        fd_adaptive_margin_bands=1 if is_global else 0,
        refine=refine,
        refine_objective=refine_objective,
        pack_order=pack_order,
    )


@dataclass
class BoardPlacement:
    """Result of :func:`place_board`.

    ``positions`` / ``rotations`` are keyed by part ref. ``outline_bbox`` is the
    board rectangle the placement was scored against. ``score`` is the
    :class:`BoardScore`; ``report`` carries cluster + decision diagnostics.
    """
    positions: dict[str, tuple[float, float]]
    rotations: dict[str, float]
    outline_bbox: tuple[float, float, float, float]
    score: BoardScore
    report: dict = field(default_factory=dict)
    backside_refs: frozenset = field(default_factory=frozenset)  # §11 pt 6: on B.Cu
    #: SR-3513 — the ``backside_refs`` the cascade moved to the back itself and
    #: already holds as back-side parts: their ``positions`` / ``rotations`` are
    #: the pose the board file stores, and their pads there are read with
    #: ``layer="B.Cu"`` (``back_side_settle.parts_as_placed``).
    back_posed_refs: frozenset = field(default_factory=frozenset)

    def apply_to(self, circuit: CircuitSpec) -> CircuitSpec:
        """Return a copy of ``circuit`` with each placed part's board pose set.

        A ``placement`` block is answered by these poses, so the copy has none (#162): building
        the copy must not place it again.
        """
        new_parts = []
        for p in circuit.parts:
            if p.ref in self.positions:
                at = self.positions[p.ref]
                rot = self.rotations.get(p.ref, p.rotation_deg)
                extra = {}
                if p.ref in self.backside_refs:
                    extra = {"layer": "B.Cu"}
                    if (not str(p.layer).startswith("B.")
                            and p.ref not in self.back_posed_refs):
                        # Held as a front-side part at its packed pose (a cap
                        # added under an array, a hand-built placement): the
                        # mirrored footprint goes where it fills the room the
                        # placer cleared (SR-3506). A chip passive: unchanged.
                        from .footprint_geom import back_pose_in_place
                        at, rot = back_pose_in_place(p, at=at, rot_deg=rot)
                new_parts.append(replace(
                    p,
                    pcb_at_mm=at,
                    pcb_rotation_deg=rot,
                    **extra,
                ))
            else:
                new_parts.append(p)
        return replace(circuit, parts=new_parts, placement=None,
                       by_shape=circuit.by_shape or circuit.placement is not None)

