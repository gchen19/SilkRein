"""``_RunOptions`` — the frozen value of every ``glue._run_once`` keyword (SR-1669).

``_run_once`` builds one at entry (after its three ``locals()`` passthru captures, which must see
only the parameters) and hands it to each extracted stage, which reads the knobs it needs off it.
A stage never reads a knob the body has REASSIGNED (``power_glyph_refine``, ``spec``…): those
travel as ordinary arguments, because this value holds the ARGUMENT.

First generated from the signature (``scratchpad/make_options_1669.py``: same names, order,
annotation and default); since SR-1669 part 3 it is also where every knob is DOCUMENTED — each
field carries the comment block that used to sit on ``_run_once``'s signature
(``scratchpad/move_knob_docs_1669.py`` moved them, comments only). The signature stays the API;
``tests/test_glue_options_1669.py`` pins the mirror both ways.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class _RunOptions:
    """Every ``_run_once`` keyword except ``diag``, each documented on its field."""

    router_strategy: str = "bendmin"
    wire_mst_order: bool = False  # SR-1636: route a net as a Manhattan MST of its pins
    synth_ic_symbols: bool | None = None  # SR-1637 OPT-IN: four-side symbol per strip-placeholder IC.
    # None ⇒ the spec's ``synth_ic_symbols`` key, else OFF (posed or not; AUTO-on waits
    # for SR-1638 — see ic_symbol_synth's docstring for the A/B). True/False wins.
    do_score: bool = True
    pinned_refs: dict | None = None  # SR-720: {ref: ((x, y), rot_deg)} — parts the
    # SR-705 lock contract says a human placed. Carried as pipeline CONTEXT so the
    # end-of-pipeline ``_pinned_report`` can say whether the pipeline left them
    # alone. OBSERVATIONAL ONLY: it does not steer placement (see _pinned_report for
    # why the obvious "seat + PlaceNode.fixed" version was measured and rejected).
    # ``None``/empty ⇒ byte-identical, and the corpus emit never carries a lock.
    # SR-1927: NON-empty is byte-identical too — the serialized sheet does not move
    # with the pin set (measured on 4 fixtures; pinned by
    # test_pinned_refs_does_not_change_the_emitted_sheet), only ``pinned_report``
    # does. That is what lets the pin-free SR-1596 rescue floor judge a pinned build.
    hex_label_nets: object = ()  # SR-1293: nets this emit will serialize as
    # ``global_label``/``hierarchical_label`` (the caller's ``global_nets`` ∪
    # ``hierarchical_nets``). Pipeline CONTEXT, like ``pinned_refs`` — it does not
    # steer WHAT is placed, it tells the geometry passes how WIDE those labels
    # actually draw. KiCad puts a hex chevron on a promoted label (measured
    # +3.353 mm off kicad-cli's own SVG), and every "scorer-faithful" bbox helper
    # hardcoded ``arrow_length_mm=0.0``, so a promoted label was placed as if
    # plain and its real ink landed on the neighbour. Empty ⇒ byte-identical.
    use_plan: bool = True
    use_templates: bool = True
    align_rail_banks: bool = False  # SR-831 OPT-IN: same-net-signature 2-pin
    # passives (a decap bank) get an AlignConstraint row. Default OFF: the hand
    # corpus draws quad-decoupled ICs pin-local on four sides, so bank⇒row is a
    # per-design judgment for the lever machinery (now that regularity is
    # measured), not a universal truth. False ⇒ byte-identical.
    avoid_foreign_pins: bool = True
    power_avoid_wires: bool = False
    joint_power_annotation: bool = False
    legibility_refine: bool = True
    legibility_refine_guard: bool = False  # OPT-IN (SR-217): wholesale FINAL-FRAME
    # guard for the legibility_refine pass (the SR-183 treatment power_glyph_refine
    # got, adapted). The descent's per-candidate gate scores its own pre-hygiene
    # frame honestly, but at held-out scale the post-refine actors (wire_hygiene +
    # glyph_pierce_refine) trade ~+230 area-cost for lethal/HARD/SOFT drops and
    # swamp the descent's win — sonde_u ships a +26 aw_cost WORSE artifact than
    # refine-OFF while the descent claims −116 (issue SR-217 / design/sch_gd_197_
    # vlm_proxy_and_s5_2026-07-11.md §5b). When ON, _run_once dispatches to
    # _gate_legibility_refine_final_frame: run the pipeline with refine, run it
    # without, score both SHIP-frame artifacts with the honest instruments, and
    # keep the refine pass only if the shipped artifact actually improved
    # (lethal/HARD held + honest aw_cost strictly drops — the pass's own accept
    # contract applied wholesale to the final frame). Per-candidate final-frame
    # scoring is NOT viable (it would re-add the serialize round-trip ×~800 that
    # SR-197 S3-c removed). False ⇒ byte-identical (dispatch skipped).
    #
    # Default-ON enrollment ATTEMPTED AND DECLINED 2026-08-05 (main@e89eb16f):
    # at the RECORDED-COMBO frame the flip is safe — with the spec-aware lens
    # (see _ship_frame_lex_cost) the guard is byte-neutral on the whole
    # 33-fixture floor set, sonde_u (the held-out SR-217 regression case) still
    # reverts, esp_prog keeps a real 623.4→586.6 win, wall ≤ +21%. But a
    # default flip also wraps every SELECTION-sweep candidate emit, and that
    # frame was never measured: empirically it changes registry picks
    # (ams1117 drops connector_ic_compact; crystal_load_caps / same_net_
    # doubled_wire likewise, all attributed by a guard-OFF re-probe matching
    # the recorded combos exactly) and churns recorded-combo emit goldens on
    # non-floor fixtures (four_sided_chip, opamp_difference, ...). Flipping
    # would mean a corpus-wide combo+emit golden re-record (11 h registry
    # class) blessed by no measurement lane — see
    # feedback_sch_gd_two_emit_frames. Enrollment needs its own
    # selection-frame lane first (issue SR-217 carries the full table).
    power_glyph_refine: bool = False  # OPT-IN: serializer-stage power-glyph stub
    # relocation (legibility_refine Phase 3). Re-places each power symbol on its own
    # _pwr_stub_candidates grid to clear same_net_power_symbol_overlap / structural_
    # pin_label / raw:power×label residue the blind upstream placer leaves, gated on
    # the honest cost (lethal/HARD-held, SOFT-never-rises). Step-0-validated (bq
    # 81→24, dual_ldo 62→19; mcu placement-saturated no-op). Default OFF: every
    # candidate is a full serialize+score, too slow for the default build path until
    # an in-memory honest pool lands. See design/sch_gd_step0_verdict_2026-05-30.md
    # (NOT IN THE REPO, SR-1405).
    power_glyph_avoid_pierce: bool = False  # OPT-IN (S1): extend the power_glyph_refine
    # last-actor descent to also minimise wire_through_own_power_body — PREFER the
    # _pwr_stub_candidates relocation / rotation that puts a glyph body OFF its OWN stub.
    # Attacks the residual own-pierces the DEFAULT-ON glyph_pierce_refine (rotation-in-
    # place re-face) can't clear, adding the lateral-fan relocate DOF. Runs refine_power_
    # glyphs(avoid_own_pierce=True) at end-of-pipeline (implies that pass). Guard uses the
    # fuller safety detector set (no overlay_short/annotation trade). Default OFF +
    # not enrolled in the registry ⇒ byte-identical for goldens / the selector.
    power_glyph_destack: bool = False  # OPT-IN (SR-280): extend the same last-actor
    # descent to also minimise inter_net_power_symbol_overlap — a GND glyph drawn on a
    # foreign rail's glyph reads as the rails bonded (ERC-silent visual rail short; the
    # top held-out LETHAL class in the 07-14 re-measure). Runs refine_power_glyphs(
    # avoid_inter_net_stack=True): full objective ((stack, pierce), honest_cost), stack
    # counted KIND-HONESTLY off the fuller safety score (detect_overlay_short; the
    # objective's own kind is excluded from the lethal gate so a stack can never be
    # traded for a different lethal). Shares the final-serialized-frame guard below
    # (revert wholesale unless the EMITTED objective strictly drops with no
    # (lethal, hard, soft) tier rise). Default OFF ⇒ byte-identical for goldens /
    # the selector.
    power_glyph_avoid_body_overlap: bool = False  # OPT-IN (SR-325): extend the SAME
    # last-actor descent to also minimise power_glyph_on_body — a power glyph drawn ON a
    # FOREIGN part body, which reads as the rail bonded to that part (a genuinely
    # misleading short-like glyph; the common fallback artifact around indicator LEDs /
    # single-pin-to-GND parts). Runs refine_power_glyphs(avoid_body_overlap=True): the
    # kind is LETHAL under detect_overlay_short (POWER_GLYPH_ON_BODY ∈ OVERLAY_SHORT_KINDS)
    # so it is counted + gated KIND-HONESTLY exactly like the destack (objective's own
    # instances excluded from the lethal gate so a body-overlap can never be traded for a
    # different lethal). Shares the final-serialized-frame guard below (revert wholesale
    # unless the EMITTED body count strictly drops with no (lethal, hard, soft) tier
    # rise). Default OFF ⇒ byte-identical for goldens / the selector.
    wire_hygiene: bool = True
    terminal_fuse_gate: bool = True  # DEFAULT-ON construction-level guarantee
    # (SR-271): after every geometry actor, model the emitted file's connectivity
    # with the MEASURED netlister fuse semantics and convert any net that would
    # FUSE with another to per-pin labels (give-up-to-label; re-checked in a
    # loop). A fused artifact can never ship. Fuse-free boards ⇒ zero groups ⇒
    # byte-identical by construction. SELECTION-NEUTRAL: candidate scoring
    # passes False (see selection.py, the glyph_pierce_refine pattern) so picks
    # never drift; the FINAL emit always gates.
    dangling_label_gate: bool = True  # DEFAULT-ON (SR-277): the fuse gate's DUAL —
    # drop any emitted label whose anchor binds nothing under the measured ERC
    # label_dangling semantics (component reaches no pin), partition-guarded.
    # Zero danglers ⇒ byte-identical by construction. SELECTION-NEUTRAL like
    # terminal_fuse_gate; the FINAL emit always gates.
    pin_tip_declash_gate: bool = True  # DEFAULT-ON (SR-1125): the fuse gate's
    # other dual. While the FINAL frame lands two DIFFERENT nets' pin tips on
    # one coordinate — an electrical contact KiCad honours, with no wire, label
    # or glyph anywhere to betray it — re-enter the pipeline with the offending
    # part nudged one grid cell, so the merge is repaired as a PLACEMENT fact
    # that routing and every refiner see. Measured on the FINAL frame on
    # purpose: placement stacks pins transiently all the time and later passes
    # unstack them (see legibility_refine's _translate_cap notes), so a
    # placement-time check would move parts that were never going to clash and
    # churn four corpus goldens for nothing. A clash-free frame ⇒ zero rounds ⇒
    # byte-identical by construction. SELECTION-NEUTRAL: candidate scoring
    # passes False (selection.py, the terminal_fuse_gate pattern); the FINAL
    # emit always gates.
    _declash_seed: dict | None = None  # {ref: (dx, dy)} accumulated by the
    # gate's re-entry; applied at the end of placement. Private.
    _declash_round: int = 0  # re-entry depth for that gate.
    glyph_pierce_refine: bool = True  # DEFAULT-ON cosmetic last actor (item ①):
    # re-face each lateral-pin power glyph toward its pin so its own stub stops
    # cutting the triangle body (wire_through_own_power_body), score-gated on the
    # full in-memory pool (no new lethal/HARD, pierce↓). SELECTION-NEUTRAL: the
    # selector's candidate scoring (_build_candidate) passes this OFF so the pick
    # is unperturbed (the pass is cosmetic — pierce is not in the production
    # objective — and re-facing shifts SOFT/cosmetic tiebreaks; leaving it on
    # during candidate scoring drifted 4 fixtures' picks). The FINAL emit build
    # runs it ON, so the shipped artifact is cleaned without moving selection.
    host_nudge: bool = False  # OPT-IN (SR-79, combo-gated, golden-safe): nudge a small
    # passive HOST part to slide its pierced power glyph off a routed FOREIGN wire
    # (wire_through_own_power_body). Final-frame-scored, accept iff pierce↓ + tier
    # no-rise; kept OUT of the selection candidate tuples + default OFF so committed
    # goldens (which never enroll it) are byte-identical. See _nudge_pierced_hosts.
    group_same_net_pin_labels: bool = False  # OPT-IN: collapse same-net collinear
    # pin-stub labels (VIN×3 / VOUT×2 / GND×2 on connector-as-IC placeholders) to ONE
    # label + a connecting wire — cuts label_over_pin_text (69% of the honest floor),
    # netlist-preserving + ERC-clean. Default OFF ⇒ byte-identical for goldens that
    # don't enroll it; the selector gates it on the final serialized frame.
    label_outward_justify: bool | None = None  # AUTO (SR-1866, see lever_on).
    # Was OPT-IN (SR-192 S0): per-side justify for
    # pin-anchored plain net labels. KiCad renders a horizontal label's text
    # direction from JUSTIFY, not rotation (180 collapses to 0), so the rot-180
    # seed never flipped a LEFT-side pin's label — its text draws INWARD across
    # its own pin text/body (the held-out label_over_pin_text c0 class, 47
    # defects with outward room already sufficient). ON: a horizontal-outward
    # ox<0 pin's label gets justify=right (text extends −X, outward — the
    # port-label Scope-D rule); the justify-aware bbox models then steer the
    # slide/refine/power passes off the truthful footprint. Default OFF ⇒
    # byte-identical: measured 2026-07-12, the truthful upstream cascade
    # regresses 2 of 17 goldens' HARD by +1 (dual_ldo_power_tree
    # wire_through_own_power_body 1→2; signal_chain_3block label_inside_body
    # +1 — a convert-path label with no slide owner flips into a foreign cap
    # body), so it gates behind the corpus re-baseline (SR-192 S1 gutter +
    # slide-owner coverage are the enrollment path). Held-out (lever ON):
    # sonde_u/interf_u/esp_prog L-side LoPT — see
    # design/sch_gd_192_s0_justify_2026-07-11.md.
    label_eclipse_slides: bool = False  # OPT-IN (SR-985 rung 2): make the EXP-4
    # label-slide guard price TEXT ECLIPSES and its own COLLATERAL. The guard's
    # default before/after ruler is SR-984-blind (a different-net label×label
    # eclipse scores SOFT, an interior-pin label stack demotes to cosmetic) and
    # crossing-blind (detect_wire_body_lethal=False ⇒ a slide stub crossing a
    # foreign wire scores SOFT — the SR-897 "accept gate could not see its own
    # collateral" class), so on tps546c23 the fixer correctly declines the
    # slides that would clear the ADDR0/ADDR1/PMB_DATA stack, and a universal
    # flag-on probe (2026-08-18) cleared the stack while minting 2 crossing
    # LETHALs the guard never saw. ON: the guard's before/after score adds
    # detect_text_eclipse + detect_wire_body_lethal + detect_wire_over_pin_stub
    # (symmetric — both sides of the compare), and the SR-992 greedy salvage
    # runs under _SLIDE_GREEDY_CAP_ECLIPSE (tps546c25's 31-move pass exceeded
    # the default cap, so its one bad slide reverted all 31 and the salvage
    # never ran). Default OFF ⇒ byte-identical; enrolled per-fixture through
    # the legibility-rescue ladder (keyed on label_over_label presence), per
    # the SR-217 lesson that a universal final-frame lens is measured-harmful.
    interior_pin_labels: bool = False  # OPT-IN (SR-985 rung 1): when a pin
    # label's anchor (the pin tip) sits INSIDE its own body bbox — interior-pin
    # symbols: DB9s, transistor circles, valve envelopes — place the label at
    # the OUTSIDE end of a leader wire walked along the pin's outward axis past
    # the bbox, instead of at the tip. Kills the structural_pin_label cosmetic
    # (and its SR-984-revoked label_inside_body HARD form) AT CREATION rather
    # than demoting or sliding after the fact. Applies at BOTH creation sites
    # (the per-pin label/port site and the SR-192 trunk→label convert site —
    # rung 2's measured lesson: the convert path is where tps546c23's stacks
    # came from). A move is declined when the walk can't exit the bbox or the
    # exit anchor lands inside a FOREIGN body (the SR-954 burial class); declined
    # pins keep the exact pre-lever output. Default OFF ⇒ byte-identical.
    stack_divider_floaters: bool = False  # OPT-IN (S2, SR-182): restack a 2-R series
    # divider drawn as two SEPARATED floaters (each leg label-connected) into a visible
    # vertical R-over-R column, wiring the tap as copper + dropping the redundant tap
    # labels (``divider_as_floaters``). Genuine LAST geometry actor; each restack is
    # FINAL-FRAME gated (serialize→diagnose, accept iff divider_as_floaters strictly
    # drops AND neither the legibility tier nor the full boundary lex rises), so the
    # placement-bound crowded-big-IC case reverts to a no-op. Default OFF ⇒ byte-
    # identical for non-enrolling goldens. See _stack_divider_floaters.
    derake_uncross: bool = False  # OPT-IN (S3): the two LETHAL wire kinds. A wire
    # net whose trunk RAKES a foreign IC pin stub (wire_over_pin_stub — tps546c25
    # EN raking U1.21/22/23) OR CROSSES a different net's wire the default L3 pass
    # left (inter_net_wire_crossing — tps7h4012 COMP×GND) is converted to per-pin
    # net-name LABELS (connect-by-name → the trunk is dropped → its rake/crossing
    # vanishes). GENUINE last actor (runs after every geometry+label actor). GATED
    # on the FULL diagnose lex (invariant 1): accept iff the targeted LETHAL count
    # strictly drops AND the (lethal,hard,soft) tier tuple does not rise AND the
    # in-process netlist partition is unchanged; else revert. lethal-strict-drop
    # also rejects a conversion that merely swaps a rake/crossing for a net_merge.
    # Distinct from the default L3 crossing_trunk pass (which gates on the
    # production scorer, so the tps7h4012 COMP conversion — a legit net-positive
    # trade the diagnose floor accepts — reverts there). Default OFF ⇒ block
    # skipped ⇒ every committed golden byte-identical. See design/
    # sch_gd_legibility_remaining_slices_2026-07-07.md S3.
    derake_body_ride: bool = False  # OPT-IN (SR-325): the SAME derake/reroute machinery
    # applied to wire_on_body — a wire net whose trunk RIDES a foreign component BODY
    # edge for >1mm (the detect_wire_hygiene edge-ride the boundary scorer's 0.3mm-inset
    # interior test misses; reads as a cut through the part). Converted to per-pin
    # net-name LABELS (connect-by-name → the trunk is dropped → its body-ride vanishes),
    # exactly like derake_uncross's rake/crossing conversions. Shares that block's
    # convert/rescore machinery + guard: accept iff the wire_on_body count strictly
    # drops AND the (lethal,hard,soft) tier tuple does not rise AND the netlist partition
    # is unchanged; else revert. Default OFF ⇒ its greedy pass is skipped ⇒ every
    # committed golden byte-identical.
    decap_anchor: bool = False  # opt-in: helps some boards (mcu wwx 3->0) but is
    # cascade-prone (perturbs every fixture's routing) and doesn't fix the
    # specific-pin case (bq25622 C2) — that needs PIN-level anchoring. Kept as a
    # documented lever, like EXP-7's pool-into-placement mechanism.
    pin_anchor: bool = False  # OPT-IN: PIN-level anchor for a 2-pin resistor whose
    # one pin connects to a >=3-pin IC SIGNAL pin (I2C pull-up / series R). The
    # cluster placer leaves these drifting (bq25622 R1/R2 above U1 → the SCL/SDA
    # bus then rakes U1's right pin column, 9 wire_over_pin_stub). This post-solve
    # snap places each such R flush OUTSIDE its IC signal pin (gold layout: R beside
    # SCL/SDA, rail pin facing away), so the connecting wire stays right of the pin
    # tips and never rakes. The pin-level fix decap_anchor's center-spring can't do.
    port_label_annotation_zones: bool = False  # OPT-IN (SR-1025): let the
    # port-label slide treat part Reference/Value boxes as graze zones, the way
    # it already treats pin-name text. Without it the slide can park a relocated
    # label exactly where a neighbour's captions go (bq25622_charger: C3's
    # Reference lands on its own Value). ⚠ The boxes are NOMINAL — the
    # serialize-time occupancy pass overrides 14 of 25 parts' annotations on the
    # 4 fixtures measured, so the nominal box is the shipped box only ~44 % of
    # the time. Default OFF until a corpus sweep says the reservation pays.
    net_hyperedge_star: bool = False  # OPT-IN (SR-827): model a net as a STAR
    # through its highest-pin-count member instead of a CHAIN in node order. A net
    # is a hyperedge with no inherent linear order, but the chain makes the spring
    # graph a PATH whose shape is the node list's order. Measured on the raw solver
    # (1 IC + 4 decaps + 1 R, 720 permutations): chain -> 360 distinct layouts,
    # worst delta 26.00 mm; star -> 1 layout, 0.00 mm. Exactly order-invariant.
    #
    # ⚠ The production emit is ALREADY order-invariant, via canonicalize_spec_order
    # at entry (measured: 8 fixtures, shuffled node/net/part order, byte-identical).
    # So this is a MODELLING fix, not a determinism fix -- it removes the
    # compensating heuristic's reason to exist (see decap_anchor above, whose
    # docstring names the chain as the cause), it does not close a shipping bug.
    # Default OFF: it changes every net's spring topology, so enrollment needs a
    # gate train and a per-fixture lex sweep (SR-827 acceptance).
    coupled_mirror: bool = False  # OPT-IN (Scope E): when two >=3-pin ICs are one
    # coupled system (joined ONLY by a point-to-point parallel bus — >=2 nets, each a
    # single pin of one IC to a single pin of the other, optionally through one 2-pin
    # series R, no third consumer, consecutive pins both ends), FACE them: MIRROR the
    # upstream IC so its bus pins point at the downstream IC, drop the R column in the
    # gap (pin order), and slide the upstream cluster adjacent. The bus nets then hop
    # a short clean gap, so classify_net wires them directly — no exposed labels (E3
    # falls out of E2). The default would place them ~100 mm apart with a labeled bus.
    # STRICT trigger (_coupled_pair_for_mirror): only signal_bus_crossing qualifies on
    # the corpus. Default OFF + byte-identical when off (no pair → no-op). Composes
    # with pin_anchor (which aligns the R column) — E makes that column SHORT.
    current_mirror: bool = False  # OPT-IN (Tier-B, research #6): a matched transistor
    # pair whose control pads (base/gate) are TIED and whose reference leg is DIODE-
    # CONNECTED (_current_mirror_pair) is placed as the idiomatic symmetric mirrored
    # twin — same Y, reference flipped (base faces the gap), output facing back, each
    # feed resistor tucked above its collector. STRICT trigger: only bjt_current_mirror
    # qualifies on the corpus. Default OFF + byte-identical when off (no pair → no-op).
    stat_fanout: bool = False  # OPT-IN (Scope B): re-place a status-INDICATOR motif
    # (series R + LED off ONE >=3-pin IC status pin — the case pin_anchor rejects,
    # since its IC-side net fans to the LED) flush beside its driving pin, fanning
    # R → indicator down the pin column (gold's bq25622 STAT layout: R below
    # U1.STAT, D1 below R, on the right edge). The cluster placer strands the whole
    # branch in its own subsystem (~88 mm from the pin). Self-gates to a real
    # indicator (LED/diode on the shared net), so the only corpus fixture it fires
    # on is bq25622; the rest are no-ops. Default OFF, byte-identical when off.
    legibility_weights: object = None
    refine_cap_clearance_mm: float = 3.81
    refine_spread_mm: float = 3.81
    cap_caption_decrowd: bool = False  # OPT-IN (Scope C): make caption-box overlap
    # the PRIMARY legibility-refine descent objective, so the pass actively spreads a
    # close-packed small-IC cap bank until its Reference/Value labels stop colliding
    # (dual_ldo C1/C2/C3 + C4/C5/C6 — the area-blind cost demotes each sub-0.5 mm²
    # label collision to a free COSMETIC). Self-gates inside the refine pass to a
    # layout that STARTS with a caption overlap, so it's a no-op (byte-identical) on
    # any already-clean fixture. Default OFF.
    align_decaps: bool = False  # OPT-IN: slide each left/right decap so its signal
    # pin lines up with the bypassed pin (bq25622 left-column rake SOFT 23->8) —
    # but cascades to HARD on mcu/four_sided (a shifted cap's GND glyph lands on a
    # subsystem title via the downstream de-collision + power placer; no align-time
    # local guard foresees it). Default OFF; a clean default needs joint placement.
    use_bypass_rail: bool = True  # Slice 3: DEFAULT-ON. Lay bypass-cap banks as cap
    # rows off a supply rail offset from the IC pin band (gold pattern) instead of
    # fanning them along the band. Self-gates to a right-edge ≥2-cap cluster, so the
    # only corpus fixture it fires on is bq25622 (gold-clean); the rest are no-ops.
    # solar_charger is on the cluster path (build_sch), which never reaches here.
    bypass_rail_all_edges: bool = False  # OPT-IN lever: extend the rail-row motif
    # to LEFT-edge cap banks (dual_ldo's input-side decaps), mirrored in x. Selector-
    # gated, so it only applies where it emit-scores better.
    bypass_bank_multi_pin: bool = False  # OPT-IN lever (SR-838 case A): admit banks
    # whose supply rail taps SEVERAL pins of ONE consumer (lmr33630 VIN on U1.2+U1.3,
    # an MCU's VDD on four pins, ltm4644's four channels) — V1 required EXACTLY ONE
    # multi-pin consumer pin, so the corpus's most textbook decoupling shape was
    # invisible. 17 fixtures move; lever-only until a train measures them.
    bootstrap_cap: bool = False  # FORCED-ONLY (SR-404; retired from the registry by
    # SR-2842): pose a buck's bootstrap cap tight against its BST/BOOT pin.
    # Cascade-prone (repositioning a part in an already-solved dense buck perturbs
    # the whole downstream power/route solve). No automatic path turns it on.
    fb_divider: bool = False  # OPT-IN lever (SR-401): pose the regulator feedback
    # divider as a column attached to the FB pin. Targets `divider_as_floaters`
    # (12 corpus occurrences, all on regulator fixtures). Selector-gated:
    # cascade-prone, like bootstrap_cap.
    compensation_network: bool = False  # OPT-IN lever (SR-405): pose the type-II
    # loop compensation R+C off the regulator's COMP/ITH/VC pin as a column under
    # the pin. Selector-gated for the same cascade reason as bootstrap_cap. Owns
    # COMP so rc_lowpass cannot claim it once SR-407 step 4 widens the seam.
    multi_channel_repeat: bool = False  # OPT-IN lever (SR-402): on a multi-channel
    # PMIC, own the per-channel FB dividers fb_divider declines and pose them
    # sequentially against one shared occupancy pool. Selector-gated; most
    # cascade-prone motif in the switching-regulator family.
    timer_555: bool = True  # DEFAULT ON (SR-467): pose the 555's charge/
    # discharge loop (Ra + the DISCH chain + timing cap) as the canonical
    # ladder/diamond beside the IC. Same cascade class as fb_divider, but NOT
    # registry-enrolled: its carrier's baseline is (0,0,19,8) — the loop scatter
    # is entirely SOFT-tier, so the lethal/HARD-gated rungs could never trigger
    # or accept it (SR-467 gating analysis). Measured opt-in only.
    quad_ic_carrier: bool = False  # OPT-IN lever (SR-396): for an IC with
    # connected pins on >=3 axis-quantized sides, pose every 2-pin non-cap
    # companion in its OWN anchor pin's outward corridor. Caps stay
    # decoupler's/comb's and the IC itself is never moved; single-edge ICs
    # are lane_arbiter's. Selector-gated — it repositions parts inside an
    # already-solved layout, the bootstrap_cap/fb_divider cascade class.
    decap_power_hop: bool = False  # OPT-IN (Phase C, Finding C): wire each
    # decoupling cap's supply pad to the NEAREST same-net multi-pin IC power pin in
    # its rail group with a short clean wire (+ keep the IC pins' feeder glyphs)
    # instead of leaving the cap on its own floating "VCC" glyph — so the cap reads
    # as decoupling THAT pin (gold's four_sided layout). Route-gated: only hops when
    # a clean route exists, so a cap that can't be cleanly wired keeps its glyph (no
    # rake / no regression). Default OFF until proven on the corpus + ERC-gated.
    lane_pairing: bool = False  # OPT-IN (comb S1+S3-WIP): pair each decap-bank IC
    # power pin with a bank decap by LANE-ORDERED (axis-sorted, planar) rank (S1), and
    # route each power net's rails AROUND the other net's rails + keep the IC body a
    # keepout (S3 channel separation). Drops mcu overlay 6->5 clean; four_sided
    # regresses (radial needs per-SIDE lanes — the deterministic planner, not yet
    # built). WIP foundation: default OFF, byte-identical when off, NOT a candidate.
    # See design/sch_gd_channel_aware_rail_router_scope_2026-06-06.md (S3 WIP).
    comb_planner: bool = False  # OPT-IN (comb S3-core): the deterministic per-
    # cluster lane PLANNER. RE-PLACES a single-column decap-bank IC's bank decaps
    # into pin-adjacent, vertically-spread lanes (gold's mcu mechanism — the decap
    # re-spacing the lane_pairing WIP lacked), so each cap gets its own whitespace
    # corridor for a clean 2-rail comb tooth. JOINT placement+routing: implies the
    # lane_pairing rail path. Single-column only (mcu); radial/multi-side ICs are a
    # no-op (deferred). Default OFF, byte-identical when off.
    lane_arbiter: bool = False  # OPT-IN (Phase 3 slice 5): GLOBAL lane assignment
    # for THE multi-group single-edge IC (a Conn_01x0N hosting >=2 pin-anchored part
    # groups of which >=1 is an UNOWNED functional chain — an FB divider or a
    # gate-drive). Re-places every group into a contiguous band along the pin column
    # ON THE PIN SIDE, in pin order (cap banks as outboard rows, chains down the
    # column, a transistor's load chain co-relocated), so no group's net ever spans
    # both sides of the IC body — the wtb/wob class wire_cleanup can't fix (the net
    # legitimately needed both sides; see design/sch_gd_lane_arbiter_handoff_
    # 2026-06-09.md, four failed in-loop attempts). Parts placed join ``lane_owned``
    # so de-collision / legibility refine leave the arrangement intact. STRICT
    # trigger: fires on exactly regulator_with_fb_and_indicator + mosfet_gate_drive
    # across the corpus; default OFF + byte-identical when off (no IC → no-op).
    pullup_column: bool = False  # OPT-IN (⑦): PIN the pull-up FAN cluster (a
    # >=3-pin IC + its >=2 common-rail pull-ups + the IC's decap) to its seed
    # arrangement BEFORE the force-directed solve, so the solver can't scatter the
    # clean seed. Root-cause fix for i2c_bidir_ports' 2 LETHAL inter_net_wire_
    # crossing (the corpus floor's one carrier): the scattered pull-ups force a
    # signal pin below the +3V3/GND escapes to route UP past them. Pinning the
    # WHOLE cluster reaches (0,0) (pinning only the pull-ups regresses — the IC
    # drifts). STRICT trigger (detect_pullup_fan): the common-rail exactly-{IC,R}
    # signature fires only on i2c across the corpus; default OFF + byte-identical
    # when off (no fan → no-op). See design/sch_gd_item7_i2c_crossing_findings_
    # 2026-06-13.md.
    open_lanes: str | None = None  # SR-3166: a lane-opening seed — two-pin parts
    # shifted by whole lanes after placement, before routing, so a wire has a
    # free lane and is not converted to labels ("C3:0,2.54;R5:2.54,0"; "0" =
    # searched, nothing kept). Written by the selector (``open_lanes.rescue``),
    # replayed here in one build. None => byte-identical.
    pin_pose: str | None = None  # SR-3382: two-pin companions hung on the IC pin
    # they serve, each by a generated spec ``draw`` chain
    # ("C5@U1.7=series;R2@U1.6=down5"); see ``pin_pose``. Written by the
    # selector's lane search, replayed here in one build. None => byte-identical.
    slide_salvage: bool = False  # SR-3535: the per-label salvage of a reverted
    # label-slide pass runs past the 12-move cap. Written by the selector
    # (``slide_salvage.last_word``) when the shipped sheet gains. False =>
    # byte-identical.
    connector_ic_compact: bool = False  # OPT-IN: a small IC with no library
    # symbol renders as a generic Conn_01xNN PLACEHOLDER; seeded from coincident
    # points the solver scatters its passive companions (tlv70033's EN pull-up
    # flung ~40mm, dragging pin-1/pin-3 into long edge runs + the NC→GND stub
    # piercing its own GND glyph). This lever compact-places the companions flush
    # on the pin side and PINs the cluster (like pullup_column). STRICT trigger
    # (detect_connector_ic): U-ref Conn_01x, 3..6 single-edge pins, only 2-pin R/C
    # companions → fires on tlv70033 only; default OFF + byte-identical when off.
    connection_aware_orient: bool = False  # OPT-IN (EXPERIMENTAL): re-orient each
    # 2-pin decoupling cap from net topology so its SUPPLY pad faces the consumer's
    # bypassed power pin (GND pad away), applied BEFORE routing so the router benefits.
    # Each per-cap orientation is emit-and-score GATED (snapshot→apply→serialize→
    # score→revert-if-worse): a cap's new rotation is kept only if the production
    # score's lethal/HARD does not regress and crossings/pin-rakes/honest-cost
    # don't get worse. Default OFF + byte-identical when off (the hook is skipped
    # entirely). See layer1_geometry/orient.py + design/sch_gd_connection_aware_
    # orient_2026-06-02.md. Pairs with decap_power_hop (orientation positions the
    # cap; the hop wires it).
    port_labels: bool = False  # OPT-IN (Scope D): emit a boundary PORT label for
    # every external-interface (isolated_pin_label) net — never DROP one (the opamp
    # OUT bug: OUT was a 2-pin wire so the classifier drew it without a label, so a
    # reviewer couldn't tell it's the output to another system) and relocate the
    # single-pin interface labels (V_IN/PINV) OFF the IC pin to the cluster edge,
    # justified OUTWARD so they read as ports (gold convention). LAST-ACTOR over the
    # finished geometry (after routing/power/label-slide), so it can't cascade into
    # routing. Default OFF + byte-identical when off; auto-selected only where the
    # serialized lex strictly improves (opamp). See layer1_geometry/port_label.py +
    # design/sch_gd_scope_D_port_intent_labels_2026-06-08.md.
    wire_net_names: bool = False  # OPT-IN (SR-1001): place ONE net label on every
    # spec net that renders as a WIRE and carries no label/power symbol, so the
    # exported netlist keeps the caller's net name. A wire has no name, so KiCad
    # derives the node from topology and `VOUT` exports as `Net-_C1-Pad1_`;
    # measured corpus-wide, 156 of 654 declared names (23.9 %) never reach the
    # shipped sheet. Refusal-first: a candidate anchor that collides with a body,
    # an existing label or pin text is rejected and the net is left unnamed, so
    # this can add a name or add nothing — never an overlap. LAST-ACTOR over the
    # finished geometry, default OFF + byte-identical when off (the hook is
    # skipped entirely). See layer1_geometry/wire_net_name.py.
    _orient_overrides: dict | None = None  # PRIVATE: pre-chosen {ref: rot} the
    # connection_aware_orient gate pins (applied at placement; chooser skipped). Set
    # ONLY by _gate_connection_aware_orient — not a public lever.
    _decap_fan_out: bool = False  # PRIVATE (#427): lay each IC edge's decoupling caps as
    # one row running OUT from the edge, past the pins' net-name column, instead of each
    # cap 6 mm off its own pin (where its caption and glyphs land among the IC's pin
    # names). Set ONLY by the declared-motif re-lay (declared_motif_steer) when no plain
    # candidate is clear of the pin-label strips; never by selection, so no golden moves.
    _ship_member_body_repair: bool = False  # PRIVATE (SR-2124): run the own-member-body
    # repair (layer1_geometry/member_body_repair.py) in wire hygiene. Set ONLY by the
    # ship paths (selection.ship_build) on the build that is actually shipped, AFTER
    # lever selection, so no candidate build, selector frame or rescue sees it. Off,
    # the pass only COUNTS the runs it would repair (RunResult.member_body_repair_pending).
    # SR-3003: the maze step's rake-for-crossing shape (pin_stub_maze) rides the same flag.
    # #191: so does the connectivity repair's pin-stub rule (repair_route.choose_repair_route).
