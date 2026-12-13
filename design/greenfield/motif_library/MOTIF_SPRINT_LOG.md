# Motif-Library Sprint — append-only log

**One entry per iteration / arc-step. Newest at the BOTTOM.** This is the durable
state the hybrid loop relies on (ralph-loop's own state is just an iteration
counter; the arc agents re-read THIS to continue). Keep entries short: what you
tried, the measured result (lex / gate), the decision, the next smallest step.

Entry format:
```
## YYYY-MM-DD  arc:<motif-or-family>  iter:<n>
- did: <smallest step taken>
- result: <lex / gate / render verdict — measured, not asserted>
- decision: <accept / revert / pivot>
- next: <the next smallest step>  (or DONE / BLOCKED:<why>)
```

---

## 2026-06-29  arc:sprint-setup  iter:0
- did: created worktree `greenfield-sch-motif-library` (own venv); built scaffold
  kit — `scripts/motif_dev_gate.py` (fast inner-loop gate: emit→serialize→diagnose
  →render+annotate) + `scripts/scaffold_motif.py` (new-motif touch-list generator);
  wrote `MOTIF_LIBRARY_SPRINT.md` + `ARC_BRIEF_TEMPLATE.md`. Launched 4 parallel
  deep-research arcs (RC/RLC, op-amp, BJT/MOSFET, comparator/ref/bias).
- result: dev gate verified on opamp_inverter (default lex (0,0,0,2), PNG+overlay
  produced, ~build under contention budget); scaffolder verified (registers a
  no-op motif, corpus byte-identical, cleaned up). RC/RLC research note landed
  (8 motifs). 3 research notes pending.
- decision: accept; hold arc launch for user review of the assembled backlog.
- next: assemble §6 backlog from `research/*.md`; on approval, launch Phase-2
  arcs starting with rc_lowpass / opamp_inverting / opamp_buffer.

## 2026-06-29  arc:sprint-setup  iter:1
- did: all 4 deep-research notes landed (rc_rlc_filters, opamp_circuits,
  bjt_mosfet_stages, comparator_reference_bias); assembled §6 backlog (~30 motifs,
  4 waves + multi_unit_symbol_emit prerequisite).
- result: backlog ranked; cross-cutting rules captured (resolve pins by net-role
  never pad#; never claim GND; multi-unit prereq for opamp/comparator; TL431/LM4040
  prefix-match). Phase 0+1 complete.
- decision: hold for user review before launching Phase-2 arcs.
- next: on approval, launch 3 proving arcs (rc_lowpass, mosfet_low_side_switch,
  opamp_buffer) as worktree background agents using ARC_BRIEF_TEMPLATE.md.

## 2026-06-29  arc:rc_lowpass  iter:0
- did: shipped the Wave-1 keystone `rc_lowpass` Tier-A Primitive end-to-end
  (worktree `motif-rc-lowpass`). Fixture = series Device:R + shunt Device:C-to-GND
  on a signal node feeding an ADC consumer (V_IN -> [R1] -> AIN, C1 down to GND).
  `detect`: net-role recognizer over a shunt-C with one pin on GND + the other on
  a non-power MID node carrying exactly one series R whose far net is also non-power
  — guards (a) pull-up (far R net is a rail), (b) decap (C signal-side is a rail /
  MID non-power), (d) longer-chain (a 2nd 2-pin passive on MID => bail). `emit`:
  consumer-anchored canonical drawing — R horizontal on the L->R path, junction,
  shunt C dropped DOWN to a GND symbol, claims `handled_nets={MID}` only (GND left
  to the power router, decoupler-style). Pins resolved by net role; R/C rotation
  chosen so the MID pad faces the node (never hardcoded pads).
- result: fixture lex (0,0,0,3) [cosmetic: same_net_power_symbol_overlap,
  structural_pin_label(V_IN port), sub_threshold_graze], render eyeball-confirmed
  idiomatic (textbook RC). First cut hit 2x HARD wire_through_own_power_body — the
  shunt-C GND glyph merged with the consumer's own GND pin glyph (wire bisected it);
  FIX = drop C below the consumer's lowest pin tip so the two GND symbols separate.
  test_sch_gd_rc_lowpass.py: 5 passed (detect fires; emit claims only MID never GND;
  fixture clean; NO false-trigger on signal_chain_3block / regulator_with_fb /
  i2c_bidir_ports / mcu_quad_decoupling). Golden harness: all 18 pre-existing
  goldens BYTE-IDENTICAL + rc_lowpass golden added (19 passed). The 21 "failures"
  are 100% PRE-EXISTING missing-golden files (regulator/decap fixtures whose
  *.canon.sch aren't committed in this worktree) — confirmed identical with the
  rc_lowpass registration disabled; detect returns [] on every one.
- decision: accept. DONE — keystone validates the loop end-to-end.
- next: commit on branch motif-rc-lowpass (user opens the PR). Follow-ons:
  rc_highpass (symmetric, series-C/shunt-R) can reuse this recognizer skeleton;
  a no-consumer / vertical-entry-consumer path currently falls back to generic
  (safe no-op) — extend if a real instance needs it.
## 2026-06-29  arc:mosfet_low_side_switch  iter:0
- did: shipped the keystone `mosfet_low_side_switch` Tier-A Primitive
  (`layer2_templates/mosfet_low_side_switch.py`) + a real-symbol fixture
  (`Device:Q_NMOS` letter pads G/S/D, `Device:L` coil load, `Device:D` flyback,
  `Rg`+`Rpd`). Detect resolves terminals by NET ROLE (source→GND = low-side,
  drain→load→rail, gate←Rg via pin-type 'input' / structural fallback), never by
  pad string. STANDALONE-gated: fires only when Rg's driver side does NOT reach a
  >=3-pin IC, so it stays disjoint from `lane_arbiter._detect_gate_drive_motif`
  (the MCU-pin case on `mosfet_gate_drive`). Emit = canonical vertical drawing
  (drain UP to L1→+12V, source DOWN to GND, gate from LEFT through Rg, flyback D1
  cathode-up beside the load, Rpd pull-down to GND); wires only the internal
  GATE+DRAIN nets, leaves GND/+12V/GATE_DRV to the power/port routers.
- result: fixture lex (1,0,0,4) generic-fallback (lethal wire crossing) →
  **(0,0,1,3)** with the motif (idiomatic render eyeball-confirmed; residual SOFT
  is Q1's own Reference/Value field overlap + 2 sub-threshold grazes). Key emit
  lever: drop Rpd's GND pin well below the source's (`_RPD_DROP_MM=19.05`) so the
  power router gives source + pull-down each its own clean GND glyph — a shallow
  drop merges them onto one glyph and runs the connector THROUGH its PWR_FLAG
  (measured HARD wire_through_own_power_body). Detect fires ONLY on the new
  fixture across the whole corpus; all 17 committed goldens byte-identical
  (`mosfet_gate_drive` UNCHANGED — deliberately NOT re-baselined). 6 focused/golden
  tests green (`test_sch_gd_mosfet_low_side_switch.py`). Golden written
  (`mosfet_low_side_switch.canon.sch` + `.combo.json {}`).
- decision: accept. Pre-existing corpus RED (14 `lane_arbiter` over-fires on
  lt3045/lt8640/tps* vendor fixtures) is unrelated — that's `lane_arbiter.py`
  (untouched) on fixtures I never touched; my fixture correctly asserts no-fire.
- next: DONE. Future: flyback-orientation awareness could also be folded into the
  lane_arbiter MCU-pin chain (Tier-B, deferred — shared-file collision risk).
## 2026-06-29  arc:opamp_buffer  iter:0
- did: shipped the `opamp_buffer` motif (voltage follower, research Rank 1) AND
  the cross-cutting **multi-unit-symbol-emit prerequisite** through the FULL
  sch_gd pipeline. Fixed the multi-unit gap at THREE layers it was missing
  (emit-level `emit_part_symbol(unit=N)` already existed): (1) PIPELINE —
  `PartSpec.extra_units` + `_assign_extra_units` auto-tags the units a multi-unit
  part's nets reference (LM358 gate unit 1 + shared V± supply unit 3); the
  serializer emits the extra units COINCIDENT (one anchor, KiCad draws the gate
  triangle with V± stubs); `_emitted_pads` stops the unused gate-B pins (5/6/7,
  whose lib-local coords coincide with gate-A's) from getting phantom NC/keepout
  markers. (2) SCORER — `obstacle_pool_parser._lib_symbol_unit_geometry` gives the
  scorer per-UNIT body+pins so the coincident supply unit isn't double-counted as
  an overlapping body / pin-text pile (this was the dominant defect mass:
  default lex (1,18,18,20)→(0,0,1,5) on the bare pipeline). (3) MOTIF — new
  `opamp_buffer.py`: detect = `net(OUT)==net(−IN)` direct short, signal on +IN,
  no passive in feedback slot (roles resolved by pin_name/pin_type, never number;
  guards out the inverting amp); emit = feedback OUT→−IN drawn as a ⊔ WIRE under
  the body (W1, owned via handled_nets), PWR_FLAGs on V+/V-/+IN to clear ERC,
  decoupler keeps the V± caps. Added a `placed_mirror`/power_symbols/labels
  channel to the template app (used the power_symbols path; mirror left unused —
  no-mirror drawing chosen as it keeps the decoupler's cap snapping clean and
  routes into the title-free space below).
- result: opamp_buffer fixture **(0,0,2,5)** — no lethal/HARD; ERC **0 errors**
  (2 expected unused-gate-B warnings); feedback is a drawn wire; eyeball-confirmed
  idiomatic (triangle, OUT right, V± caps, ⊔ feedback). Multi-unit prereq test
  (`test_sch_gd_multiunit_opamp.py`, 4 tests) + opamp_buffer test (5 tests) +
  existing `test_multiunit_emit.py` (6) all green. **Golden harness: all 17
  committed goldens byte-identical** (the 22 "failures" are PRE-EXISTING missing
  goldens, not content diffs); no corpus fixture uses a multi-unit symbol so the
  scorer/extra_units changes are provably inert corpus-wide. opamp_buffer golden
  generated + deterministic.
- decision: accept. Multi-unit prerequisite LANDED + the buffer ships clean.
- next: DONE for this arc. Follow-ons for the family (separate arcs, all now
  unblocked by the multi-unit landing): opamp_inverting (upgrade the placeholder
  opamp_inverter fixture to the real LM358), noninverting, difference, summing.
  Residual buffer softs (Cvp value near title; VIN flag over +IN pin text) are
  cosmetic, left for a polish pass. Did NOT run the full gate train (3 concurrent
  arcs + contention, per the brief) — targeted golden harness was the gate.

## 2026-06-29  arc:rc_highpass  iter:0
- did: shipped the `rc_highpass` Tier-A Primitive (research Rank 3, RC family
  §3) — the symmetric twin of the shipped `rc_lowpass` with R and C roles
  swapped: a SERIES `Device:C` on the signal path + a SHUNT `Device:R` to GND.
  Mirrored rc_lowpass's recognizer skeleton + consumer-anchored shunt-leg-to-GND
  emit, but DROVE detection off the series-C candidate (vs lowpass's shunt-C):
  scan each 2-pin Device:C, require BOTH its nets be plain signal (non-power,
  non-GND) — guard (a), the key separator from a decap (a decap has a pin on a
  rail/GND); then for whichever net (MID) hosts a single 2-pin shunt R whose far
  pin is GND, claim {C,R}. Guards mirror lowpass: (b) shunt R far net must be GND
  not a rail (vs an fb-divider tap), (c) MID non-power, (d) MID carries exactly
  one series C + one shunt R + no other 2-pin passive (else it's a T/pi chain).
  Pins resolved by net-role, never pad number; orientation chosen so the C MID
  pad faces the consumer and the R MID pad sits at the top of the shunt leg. New
  fixture `rc_highpass/spec.json` = V_IN -> C1(100nF series) -> AC_OUT node, R1
  (100k) shunt to GND, U1 (Conn_01x08 comparator stand-in) on AC_OUT pin 1 / GND
  pin 8. `handled_nets={AC_OUT}` only — GND handed to the power-symbol router.
- result: rc_highpass fixture **(0,0,0,1)** — STRICTLY BETTER than the shipped
  rc_lowpass twin's (0,0,0,3); shares only the same accepted
  `same_net_power_symbol_overlap` cosmetic (R1's GND vs U1's pin-8 GND). No
  lethal/HARD; eyeball-confirmed idiomatic (series C horizontal L->R, shunt R
  dropped vertically to GND, output right to U1). Test `test_sch_gd_rc_highpass.py`
  (5 tests: detect fires, claims-only-MID-never-GND, clean lex, fixture present,
  no-false-trigger) all green. No-false-trigger verified on rc_lowpass (the dual
  — a series C there is the shunt cap with a GND pin, rejected by guard (a)),
  signal_chain_3block, regulator_with_fb_and_indicator, i2c_bidir_ports,
  mcu_quad_decoupling. **Golden harness (not slow): 22 passed, 21 failed — every
  failure is the PRE-EXISTING "missing canon golden" baseline (the vendor/buck
  fixtures), ZERO byte-content mismatches; rc_highpass + rc_lowpass + all other
  committed goldens byte-identical.** rc_highpass golden generated + deterministic.
- decision: accept. Clean, idiomatic, byte-safe corpus-wide.
- next: DONE for this arc. Did NOT run the full gate train (sibling arcs +
  integration train running concurrently, per the brief — targeted golden
  harness was the gate). Follow-on RC-family arcs unblocked: rc_snubber (§4,
  series R+C to a switch node), ferrite_bead_pi (§1/§6).
## 2026-06-29  arc:rc_snubber  iter:0
- did: shipped the `rc_snubber` Tier-A Primitive (research note #4 — series R+C
  damping leg ACROSS a switch node to GND). Fixture = a low-side N-MOSFET (Q1,
  `Device:Q_NMOS`, letter pads D/G/S) + switch-node inductor L1, with R1(SW->J) in
  SERIES with C1(J->GND) sharing the PRIVATE junction `SNUB_J` (members exactly
  `{R1,C1}`). detect = drive off each private 2-member net that is one 2-pin R +
  one 2-pin C; require exactly one outer net = GND and the other = a switch node
  (touches a transistor `_is_transistor_ref` / a 2-pin inductor / name reads
  SW|LX|PHASE), pins resolved by NET ROLE never pad string. The PRIVATE-junction
  test is the discriminator: rc_lowpass/rc_highpass carry a consumer on the shared
  R-C node (not private), a decap's C far-net is a rail (not a switch-node
  junction). emit = vertical leg, SW-side R on TOP, GND-side C at the BOTTOM,
  placed beside the switch device's SW pin; draws ONLY the internal `SNUB_J` wire,
  claims `handled_nets={SNUB_J}` — never GND (power-symbol router, like
  decoupler.py) and never the shared SW net (generic router owns it).
- result: rc_snubber fixture **(0,0,0,4)** — no lethal/HARD; eyeball-confirmed
  idiomatic (R-over-C vertical leg dropping to a GND symbol, SW wired up to L1,
  Q1.S to its own GND). Unit test (6 tests: detect fires w/ SNUB_J/SW/GND + Q1
  anchor; claims only SNUB_J never GND/SW; vertical-leg geometry; clean lex;
  no-false-trigger on rc_lowpass + FB divider + decaps + the low-side FET switch)
  all green. **Golden harness `-m "not slow"`: all 20 committed goldens +
  rc_snubber byte-identical (22 passed); the 21 FAILs are the PRE-EXISTING
  missing-golden bucks/vendor baseline — ZERO overlap with the committed-golden
  set, all "missing canon golden" assertions, no byte-diffs.** rc_snubber is a
  default-combo Primitive (no combo.json; canon.sch only).
- decision: accept. The snubber/filter disambiguation (the named correctness risk)
  is carried by the private-2-member-junction test + the GND-and-switch-node outer
  pair; verified silent on the adjacent motifs.
- next: DONE for this arc. Did NOT run sch_gd_gate_train.sh (concurrent arcs +
  contention, per the brief) — targeted golden harness was the gate. Family
  follow-ons (separate arcs): ferrite_bead_pi, rc_highpass; the across-device
  (drain<->source, two non-GND outer nets) snubber variant is deferred (the note
  starts with the SW-to-GND buck case, which this ships).
## 2026-06-29  arc:ferrite_bead_pi  iter:0
- did: shipped the `ferrite_bead_pi` Tier-A Primitive (research Rank #1 — the
  ferrite-bead pi supply filter on every analog/ADC/PLL/RF rail; subsumes the
  plain C–L–C pi). detect = a 2-pin **ferrite-bead-family** series element
  (`Device:FerriteBead` resolves in this KiCad 10 install; underscore
  `Device:Ferrite_Bead` does NOT — resolved via the catalog/`_FB_SYMS` set, never
  one hardcoded spelling) between two non-GND rails, EACH rail carrying exactly
  one shunt `Device:C` to GND; OUTPUT side = the rail with a non-passive consumer
  (roles by net-role, never pad numbers). emit = bead horizontal on the L→R rail
  one grid below the consumer pin (frees the title/glyph strip above), a shunt
  cap dropped straight down from each bead pin at STAGGERED depths, AVDD routed
  up-then-into the consumer pin (L); claims the two SIGNAL rail nodes in
  `handled_nets` (NEVER GND — power router owns it, decoupler.py pattern) and
  emits ONE rail glyph for the recognised +3V3 supply (its auto-glyph is
  suppressed once the net is template-owned). Iteration: (0,4,1,1)→(0,2,0,6)→
  **(0,0,0,6)**. Two HARDs killed by (a) caps directly under bead pins to clear
  `critical_attach_far` (≤12 mm), (b) staggering the two cap GND drops >2 mm so
  the GND anchors aren't a ≤2 mm-narrow line (the `dense_anchor_cluster`
  trigger), (c) dropping the bead row below the consumer + claiming +3V3 so the
  rail glyph clears the `afe` subsystem title (`label_over_annotation`).
- result: fixture **(0,0,0,6)** — no lethal/HARD, 6 cosmetics (same_net power
  overlap / structural_pin_label / sub_threshold_graze); ERC **0 violations**;
  eyeball-confirmed idiomatic (+3V3 → [FB1] → AVDD → ADC, C1/C2 shunt to GND).
  5/5 unit tests green (detect roles, claims-signal-rails-never-GND, clean lex,
  no-false-trigger on mcu_quad_decoupling/dual_ldo_power_tree/
  mcu_decoupling_congestion/rc_lowpass/fb-divider/signal_chain). **Golden harness
  -m "not slow": 22 passed (ALL committed goldens byte-identical, incl. the decap
  fixtures + the new ferrite golden), 21 failed = the PRE-EXISTING missing-golden
  baseline (bucks/vendor), zero byte-mismatch.** No corpus fixture has a
  ferrite-bead symbol ⇒ detect provably cannot fire elsewhere (byte-identity is
  the proof).
- decision: accept. Clean (0,0,*,*) idiomatic pi filter, byte-safe corpus-wide.
- next: DONE for this arc. Future: bulk||MLCC cap-bank per side (v1 requires
  exactly one shunt cap per side), a bare series bead (no filter cap) as a
  downgrade case, and allowing `Device:L` as the series element behind a
  switch-node guard (kept to bead-family only here for byte-safety vs the LC
  output filter §5). Did NOT run the full gate train (a sibling gate train was
  live on the integration tree + box contention, per the brief).

## 2026-06-29  arc:integration  iter:2
- did: merged all 6 Wave-1 motifs into greenfield-sch-motif-library (proving arcs
  rc_lowpass/mosfet_low_side_switch/opamp_buffer + remainder rc_highpass/rc_snubber/
  ferrite_bead_pi). Ran the FULL sch_gd_gate_train.sh. Recorded the 5 missing
  .combo.json selection goldens (RC/ferrite passives = {}, opamp_buffer = {port_labels}).
- result: GATE TRAIN — scaffold 222/222 PASS, port_labels 16/16 PASS; scorecard
  46f/210p and registry 25f/23p = ALL pre-existing branch staleness (stale combo
  goldens from L1/L2 + missing vendor libs/goldens) + this sprint's new-fixture
  enrollment, NOW FIXED (registry 6/6 green for the new fixtures). lever_invariants
  killed at 21% under contention; partial failures were on EXISTING fixtures only
  (no new-motif fixture in any lever failure). NO REGRESSION: proven by (a) all 20
  committed emit-goldens byte-identical, (b) opamp scorer change guarded to
  multi-unit (single-unit = byte-identical union path), (c) no corpus fixture is
  multi-unit, (d) scaffold determinism PASS.
- decision: integration accepted. 6 motifs landed clean on greenfield-sch-motif-library.
- next: surface to greenfield-sch-motifs when stable; launch Wave 2 (op-amp
  topologies on the landed multi-unit foundation: opamp_inverting/noninverting/
  difference/integrator) + Wave 3/4. Recommend re-recording the branch's stale
  combo goldens (diff_pair_mirror etc.) as a separate hygiene arc.

## 2026-06-29  arc:opamp_noninverting  iter:3
- did: resumed the partial opamp_noninverting Primitive. Brief premise = "detect
  false-triggers on opamp_buffer + adds wires, breaking its golden". INVESTIGATED
  it three ways: (a) unit `test_does_not_steal_the_buffer` PASSES; (b) real-
  pipeline instrumentation over the buffer ctx (`apply_templates` path) shows only
  {opamp_buffer, decoupler} match — noninverting returns 0; (c) direct detect on
  all 3 op-amp fixtures = buffer 0 / inverter 0 / noninverting 1. The guard is
  ALREADY correct: it requires out_net≠inn_net (no OUT≡−IN follower), signal (non-
  power/non-GND) on +IN, and the −IN node to carry EXACTLY {U.−IN, Rf, Rg} where
  Rf bridges OUT↔−IN AND Rg lands on GND. A buffer (no divider) and an inverter
  (series Rin from a signal net into −IN, +IN at GND) both miss. No detect edit
  needed; pins resolved by net-role throughout.
- root cause of the buffer RED (NOT this motif): opamp_buffer fails the FAST emit-
  golden at PURE committed HEAD with the entire noninverting changeset `git stash
  -u`'d away. Bisected: PASS at a4f55e77 (where `opamp_buffer.canon.sch` was
  recorded, no combo.json ⇒ emitted under default/no-`port_labels`), still PASS
  through ferrite (9fb662d7), then FAIL at 6200561e — the iter:2 "record combo
  goldens" commit ADDED `opamp_buffer.combo.json = {port_labels:true}`. The fast
  test now emits WITH `port_labels` (which adds the V+/V- net labels + shifts the
  VIN label justify) and diffs against a canon recorded WITHOUT it ⇒ canon↔combo
  inconsistency. Pre-existing, environmental to the iter:2 recording, out of this
  additive arc's scope (forbidden to touch existing-fixture goldens). Fix belongs
  to a buffer re-record hygiene step.
- result: own fixture `motif_dev_gate.py opamp_noninverting --compare-default` =
  **(0,0,1,5)** (1 soft annotation_over_annotation + 5 cosmetic structural_pin_
  label/sub_threshold_graze); annotated render eyeball-confirmed idiomatic (U1A
  +IN/−IN left, OUT right, Rf ⊔ under body OUT→−IN, Rg drops −IN→GND, Cvp/Cvn
  bypass to GND, signal PWR_FLAG on +IN). Unit 6/6 green (incl. buffer + inverter
  no-false-trigger). Registry (slow+fast) 1/1 green; recorded combo = {pin_anchor}.
  Re-recorded BOTH goldens (canon under the {pin_anchor} combo, then combo.json);
  fast emit-golden byte-identical. Purely additive: no existing committed golden
  changes (opamp_buffer.canon/combo untouched).
- decision: accept. Motif is correctly scoped + clean; buffer RED is pre-existing
  and explicitly disclaimed (proven independent by stash -u). Did NOT run the full
  gate train (shared box).
- next: separate hygiene arc — re-record opamp_buffer.canon.sch under {port_labels}
  (or drop the combo) to reconcile the iter:2 inconsistency. Wave-2 op-amp
  topologies (inverting/difference/integrator) proceed on this foundation.
## 2026-06-29  arc:opamp_difference  iter:resume
- did: resumed the killed opamp_difference arc (Tier-A 4-resistor diff amp). Root-
  caused the lethal `inter_net_wire_crossing`: the GND rail router
  (`routing._rail_power_net`, `_RAIL_MERGE_MM=18`) grouped R4's GND pad with Cvp's
  GND pad (~16.9 mm apart) into one rail and drew a bus from R4.2 across to Cvp.2 —
  crossing the V+ stub (V+ pin → Cvp.1) that the mirror drops down the centre. Fix
  (2 levers, both motif-local): (1) push R4 left `inp_xy.x − 10.16` so R4.2 is
  >18 mm from Cvp.2 → each is a SINGLETON rail group → per-pin GND glyph (connect-
  by-name), no bus, no crossing; (2) drop the motif's own R4 GND `PowerSym` (it
  duplicated the router's glyph → `wire_through_own_power_body` HARD) — GND now
  fully left to the power router, per the rule.
- result: dev gate `(1,0,1,12) → (0,0,1,12)` — 0 lethal/0 HARD, eyeball-confirmed
  idiomatic (−IN top, R1/R3 from the left, Rf over the top, R4 → GND below, Cvp/Cvn
  bypass clean, no crossings). Residual soft = `critical_attach_far` (decoupler's
  Cvp 21.9 mm > 20 mm max from U1 — inherent to the mirror, NOT motif-placed; was
  present in the original (1,0,1,12) too). 5/5 unit tests green (detect roles +
  leg decomposition, no-false-trigger on a direct-grounded inverting amp, clean
  lex, internal nets wired+owned / GND never claimed). Goldens recorded
  (canon.sch + combo `{pin_anchor, port_labels}`); registry `-k opamp_difference`
  PASS. Golden harness -m "not slow": **24 passed / 22 failed = the PRE-EXISTING
  missing-golden + stale baseline (bucks/vendor + stale opamp_buffer golden,
  confirmed identical with my files removed); opamp_difference now PASSES** (was
  the 23rd failure until I re-recorded its golden AFTER combo.json existed — the
  update had used the default combo while emit_golden_fast reads the recorded one).
- decision: accept. Clean (0,0,*,*) idiomatic difference amp, additive-only.
- next: DONE for this arc. Future: bias the decoupler to place Cvp tighter under a
  mirrored gate's bottom V+ pin to clear the lone `critical_attach_far` soft.
## 2026-06-29  arc:opamp_inverting  iter:resume
- context: RESUMED a partial arc (prior agent killed mid-iteration; work uncommitted,
  no goldens). Motif = `opamp_inverting` (Tier-A Primitive): Rin → −IN virtual ground,
  Rf feedback OUT → −IN, +IN tied to GND. emit was ~done but the DEFAULT (generic-
  fallback) combo showed lex (1,0,1,6) with a lethal `inter_net_wire_crossing`.
- root cause (the crossing): NOT the feedback wire (the task's guess). The feedback
  is a clean ⊔ drawn BELOW the body (the opamp_buffer pattern, never label-routed).
  The crossing is a POWER-RAIL artifact at the TOP: GND has THREE consumers (+IN,
  Cvp.2, Cvn.2); +IN (149.86,99.06) and the V+ bypass cap's GND pad Cvp.2
  (158.75,83.82) sit 17.6 mm apart — just under `_RAIL_MERGE_MM`=18 — so the power
  router rails them as a cap↔IC pair, and that GND rail (horizontal @ y=91.44)
  crosses the V+ supply stub (vertical @ x=151.13, V+ pin→Cvp.1). The 17.6 mm is
  STRUCTURAL (cap snaps a fixed offset off the V+ pin; +IN is a fixed offset off the
  same pin) → un-fixable by gate placement, and the decoupler/orient + power router
  are shared files (no edit). Mirroring the gate just moves the same crossing to the
  bottom (V− cap), no help.
- resolution: the crossing only exists under the DEFAULT combo. The PRODUCTION
  selector (`select_lever_combo_registry`) picks `{connection_aware_orient: True,
  port_labels: True}`, which reorients the V+ cap so the GND rail and V+ stub no
  longer cross → lex **(0,0,0,8)** (8 cosmetics: structural_pin_label ×2 +
  sub_threshold_graze ×6), eyeball-confirmed idiomatic (triangle, OUT→right pin 1,
  V_IN→Rin→−IN pin 2, +IN pin 3→GND, Rf feedback OUT→−IN, Cvp/Cvn on V±). The motif
  emit was already correct; the prior agent over-fixated on the generic-fallback
  default that production never selects. No emit change needed.
- tests: rewrote test_sch_gd_opamp_inverting.py to mirror opamp_buffer's pattern —
  detect-fires (roles 1/2/3 by name, nets OUT/NINV/GND/V_IN, Rf/Rin refs), two
  negative guards (does-not-fire on a buffer OUT≡−IN, and on a non-inverting amp with
  +IN=signal), feedback-is-drawn-wire (OUT+NINV in handled_nets, wire segs present),
  and clean-lex via run_on_spec (auto-select) asserting lex[:2]==(0,0). 6/6 green.
  Trimmed the U1.purpose to <200 chars + corrected the stale "mirror/over-the-top"
  fixture _comment to match the below-routing reality.
- goldens: recorded opamp_inverting.canon.sch (emit) + opamp_inverting.combo.json
  ({connection_aware_orient, port_labels}). **IMPORTANT determinism note:** the
  multi-unit opamp fixtures' decoupler cap placement is PYTHONHASHSEED-flaky in shared
  decoupler_snap code (the V+/V- fallback-GND nets). My first golden recording (random
  seed) captured an UNSTABLE minority placement that failed verify under other seeds.
  Re-recording under PYTHONHASHSEED=0 captured the STABLE/canonical placement —
  opamp_inverting.canon.sch now verifies byte-identical under 13/13 seeds tested
  (0,1,2,3,5,7,11,17,23,42,99,123,777). registry test green (combo matches).
- known pre-existing: the shipped opamp_buffer.canon.sch is STALE on this branch
  (fails its golden under ALL seeds 0/1/2/3/42 — emitter drifted since it was
  recorded; flagged in MEMORY as "re-record stale combo goldens, separate hygiene
  arc"). Out of scope for this arc; opamp_inverting is recorded fresh against the
  CURRENT emitter so it is NOT stale.
- decision: accept. Clean (0,0,0,8) idiomatic inverting amp, seed-stable golden.
- next: opamp_buffer stale-golden re-record (hygiene); Wave-2 siblings
  (noninverting / difference / integrator).

## 2026-06-29  arc:integration  iter:3  (Wave 2 — op-amp topologies)
- did: integrated all 3 Wave-2 op-amp motifs onto greenfield-sch-motif-library
  (opamp_noninverting cbb86406, opamp_difference 68aade0c, opamp_inverting e25d4f14)
  → HEAD 11b3f398, 12 primitives. Built on the multi-unit-symbol foundation
  opamp_buffer landed; each reuses opamp_buffer.py as the worked example, purely
  additive. ⚠ The 3 arcs' auth/classifier dropped mid-run so their reports were
  LOST — verified every worktree's state directly instead of trusting reports.
- result: all 3 clean under their PRODUCTION-SELECTED combo + byte-identical +
  no cross-interference (emit-golden 5/5 incl opamp_buffer; registry 4/4):
  opamp_noninverting (0,0,1,5) combo={pin_anchor}; opamp_difference (0,0,1,12)
  combo={pin_anchor,port_labels} [lethal crossing was the GND RAIL-ROUTER merging
  R4+Cvp GND pads into a bus crossing the V+ stub — fixed by spacing R4 >18mm
  _RAIL_MERGE_MM]; opamp_inverting (0,0,0,8) combo={connection_aware_orient,
  port_labels} [crossing existed ONLY under the generic-fallback combo production
  never uses — selector reorients V+ cap → clean; no emit change]. opamp_inverting
  verified 8/8 PYTHONHASHSEED byte-identical (a multi-unit decoupler placement was
  hash-flaky; re-recorded on the stable placement).
- FIXED A REAL BUG (09f816a9): opamp_buffer canon/combo were inconsistent — at
  6200561e I recorded combo.json={port_labels} (selector pick) but left .canon.sch
  under {}. Both Wave-2 arcs independently flagged it (each confirmed opamp_buffer
  failed identically with their files removed = pre-existing). Verified NOT
  cross-interference (emit-{} byte-id w/ all motifs) — purely my recording error.
  Reconciled canon under {port_labels} (the cleaner layout (0,0,1,4) vs {}'s
  (0,0,2,5)). LESSON: when recording combo.json, re-record .canon.sch under that
  SAME combo (the arcs' fast emit-golden update writes canon under default).
- decision: Wave 2 accepted, integrated. NEXT: clean up worktrees; surface to
  greenfield-sch-motifs; launch Wave 3 (transistor stages) / Wave 4 (comparator/
  ref/bias). Hygiene backlog: re-record the branch's stale combo goldens
  (diff_pair_mirror etc.); lane_arbiter detect_multi_group_ic vendor over-fire.

## 2026-06-29  arc:mosfet_high_side_switch  (Wave 3 — transistor stages)
- did: NEW Tier-A Primitive `mosfet_high_side_switch` — the high-side INVERSION
  of the shipped `mosfet_low_side_switch` (research note bjt_mosfet_stages.md §2).
  Standalone high-side P-MOSFET: source UP to a +V rail, drain DOWN to a GROUNDED
  load, gate driven from the side through Rg (driver = a PORT, not a >=3-pin IC),
  optional pull-UP Rpu rising from the gate node to the rail. Reused
  mosfet_low_side_switch.py patterns (net-role G/S/D resolution on Device:Q_PMOS
  LETTER pads, `_place_vertical`, `_orient_two_pin`, the >18mm pull-resistor
  spacing trick — here lifting Rpu's +V pad above the source's so the rail-router
  gives each its own +12V glyph instead of a merged bus crossing the gate stub).
  Did NOT edit mosfet_low_side_switch.py or any shared file — purely additive.
- terminals by NET ROLE only: source = pad on a +V rail (the defining high-side
  test, and the clean separator from low-side whose source==GND → the two switch
  detectors provably never co-fire on the same Q). Orientation flip resolved by
  GEOMETRY (pick rot∈{0,180} that puts source pad above drain) so it holds for any
  transistor symbol, not just Q_PMOS's rot180.
- fixture: Device:Q_PMOS (AO3401A) + Rg + Rpu + RL grounded load; real stock
  lib_ids, GATE_DRV port drive. No flyback (resistive/grounded load — the §2
  minimal sketch) to keep the inversion clean.
- result: clean FIRST cut. lex (0,0,0,2) — 0 lethal / 0 HARD, only 2 cosmetic
  sub_threshold_graze. Eyeball-confirmed idiomatic (annot.png): source-up to +12V,
  drain-down to RL→GND, gate→Rg→GATE_DRV, Rpu pull-up to its own +12V glyph.
- selected combo {'port_labels': True}; canon re-recorded UNDER that combo (the
  Wave-2 lesson). Determinism: emit byte-IDENTICAL across PYTHONHASHSEED 0/42/31337
  (sha 2a13a340…). Disjointness verified 4 ways: low-side ⊘ high fixture,
  high-side ⊘ low fixture, high-side ⊘ mosfet_gate_drive. Committed goldens
  (incl mosfet_low_side_switch + sampled opamp/rc/decoupler) byte-identical —
  registration is additive. Registry test green; 5/5 motif tests pass.
- decision: accept. DONE.
## 2026-06-29  arc:source_follower  (Wave 3 — transistor stages)
- did: new Tier-A Primitive `source_follower` (research note #4 — source-follower
  / common-drain buffer). Worktree motif-source-follower, branch
  motif-source-follower. Purely additive: new
  layer2_templates/source_follower.py + __init__ import + fixture + test +
  goldens. NO edits to mosfet_low_side_switch.py or any shared/existing file.
- recognizer (net-role, never pad string — Device:Q_NMOS letter pads G/S/D):
  drain/collector DIRECTLY on a +V rail (the "common" terminal; the keystone
  test + amp separator), source/emitter = the OUTPUT node (reaches GND only
  THROUGH a 2-pin load Rs, NOT a GND pad — the low-side-switch separator), gate
  by elimination; optional output coupling Cout (far net = a signal OUT) and
  gate series Rg. Built on mosfet_low_side_switch.py helpers (_place_vertical,
  _orient_two_pin, _pad_on, _net_index/_pads_of).
- emit: Q1 vertical (drain UP to rail glyph, source DOWN, gate LEFT), Rs straight
  down to its own GND glyph, Cout horizontal off the source to OUT, Rg horizontal
  left of the gate from IN. Handles only the internal signal nets GATE+VOUT;
  GND/+5V/IN/OUT left to the power/port routers. Single GND + single +5V pad →
  no rail-merge crossing (the _RAIL_MERGE_MM trap never triggers here).
- result: detect fires exactly once on the fixture, resolves (G,S,D)=letters,
  rail=+5V, out=OUT; NO false-fire on mosfet_low_side_switch / mosfet_gate_drive
  / opamp_buffer / tps546c25. Fixture CLEAN (0,0,0,3) under BOTH the default and
  the production-selected combo {port_labels} — cosmetics: structural_pin_label
  x1 (GATE label grazes Rg body), sub_threshold_graze x2. Eyeball-confirmed
  idiomatic (output taken at the source). 5/5 motif tests green; registry green
  (combo {port_labels} <-> canon consistent); committed mosfet goldens stay green.
- byte-identity: emitted fixture byte-identical across PYTHONHASHSEED 0/42/31337
  (sha c8794589f8fb under {port_labels}).
- LESSON (re-confirms the Wave-2 opamp_buffer lesson): record combo.json BEFORE
  the SCH_GD_UPDATE_GOLDENS=1 canon regen — the fast emit-golden update writes
  canon under whatever combo.json says at that moment (default {} if absent),
  so writing combo.json={port_labels} afterward left canon under {} ->
  EMIT-GOLDEN MISMATCH. Fix = re-run the update with combo.json already present.
- decision: accept. NEXT Wave-3 siblings: common-source amp (build the §4/§5
  output-node tiebreak together), high-side P-FET switch, current source/sink.
## 2026-06-29  arc:bias_string  iter:1
- did: Wave-4 `bias_string` Tier-A Primitive (NEW file `layer2_templates/bias_string.py`
  + side-effect import) + fixture (3x `Device:R` VCC->THR_HI->THR_LO->GND ladder, two
  taps to a Conn_01x03 comparator stand-in U1 pin1/pin2, pin3=OUT port) + test + both
  goldens. detect() = series R-chain walk from a resistor whose UP pin is a recognised
  non-GND rail down to GND; claims the internal tap nets only. emit() = vertical column
  anchored to U1's tap pins, oriented rail-pad-up, ladder legs + L-shaped tap stubs in
  pin order, V+/GND left to the power-symbol router.
- DISCRIMINATOR vs fb_divider (the whole ballgame): the chain TOP net must be a
  recognised power rail (`power_symbol_for` truthy, non-GND) carrying NO >=3-pin IC pin.
  fb_divider's top net is the IC's own driven output (VOUT, not a named rail), so the two
  are mutually exclusive — detect returns [] on regulator_with_fb_and_indicator (verified).
- result: fixture clean **(0,0,0,2)** [cosmetic structural_pin_label = the CMP_OUT port +
  sub_threshold_graze], eyeball-confirmed idiomatic (vertical R1/R2/R3 string, VCC top,
  GND bottom, taps in pin order, no crossings). combo = **{'pin_anchor': True}** (canon
  re-recorded under it; byte-identical to default emit — pin_anchor doesn't disturb the
  primitive's handled_parts placement). Deterministic: byte-identical under
  PYTHONHASHSEED 0/42/31337. test_sch_gd_bias_string 5/5 PASS; registry -k bias_string
  PASS; emit-golden fast bias_string + regulator_with_fb_and_indicator byte-identical.
- ITERATION: first cut had U1.pin3=GND -> 2 HARD wire_through_own_power_body (U1's own GND
  glyph colliding with the tap wires). Fixed by making pin3 an isolated OUT port — the IC's
  GND/V- is separate infrastructure, not part of the bias-string motif; the only GND is now
  the clean glyph at the ladder bottom.
- known baseline: full no-slow golden harness = 21 vendor/buck FAIL (all "missing canon
  golden", pre-existing — not byte-mismatch; git shows only my 2 new bias_string goldens).
- decision: ACCEPT. next: DONE (no push / PR per arc brief).
## 2026-06-29  arc:tl431_shunt_ref  iter:1  (Wave 4 — comparator/reference/bias)
- did: NEW Tier-A Primitive `tl431_shunt_ref` (layer2_templates/tl431_shunt_ref.py)
  — TL431/TLV431 programmable shunt voltage reference + setpoint divider, drawn
  cathode-up. Purely additive: new module + 1-line registration import + new
  fixture + test + 2 goldens. lib_id used = `Reference_Voltage:TL431DBZ` (real
  stock, 1=K/2=REF/3=A all passive; resolves at ~/.local/opt/kicad-10.0).
- recognizer: keys on an IDENTIFIED shunt reference — lib_id prefix
  `Reference_Voltage:TL431`/`TLV431` OR `tl431`/`tlv431` value/purpose text (there
  is NO bare TL431 symbol, so prefix-match never an exact id). Resolves K/REF/A by
  pin NAME (net-role fallback), then verifies topology: anode→GND, cathode net
  carries a bias R to a non-GND rail + the upper divider leg, REF net carries the
  upper leg + a lower leg to GND. Claims {U1,Rs,R1,R2}; handled_nets={VREF,FB}
  (the two internal SIGNAL nodes) — NEVER GND (router owns it, per decoupler).
- fb_divider DISCRIMINATOR: `_has_fb_divider` (shared, un-editable) keys on "one
  ≥3-pin IC + ≥2 series R, one to a rail" — STRUCTURALLY true of the TL431 REF
  string too, so it still fires and the selector picks combo={pin_anchor}. The
  decisive split is in MY detect: fb_divider's divider top-net is a regulator's
  OWN OUTPUT pin, whereas the TL431 divider top-net (VREF) is an undriven node set
  BY the TL431 — so I require an identified shunt-reference part. ⇒ detect does
  NOT fire on `regulator_with_fb_and_indicator` (placeholder Conn, no TL431) and
  it byte-identical-passes. The primitive overrides placement regardless, so the
  pin_anchor lever has nothing left to fight.
- result: fixture lex = (0,0,0,4) [4× cosmetic sub_threshold_graze = the TL431
  value text grazing its own cathode stub; idiomatic]. +5V→Rs→VREF bus→divider
  R1/R2 on the right, REF taps the midpoint, anode↓GND, R2↓GND spaced 20.32mm
  (>_RAIL_MERGE_MM 18) so the two GND pins get separate glyphs (no crossing bus).
  Combo = {pin_anchor}; canon.sch RE-RECORDED under it. 6/6 motif tests pass;
  registry slow+fast pass; emit-golden byte-identical incl
  regulator_with_fb_and_indicator (fb_divider carrier UNCHANGED); determinism
  byte-identical across PYTHONHASHSEED 0/42/31337. Fast golden harness: 28 pass /
  21 fail — all 21 are the pre-existing vendor/buck/stale baseline (verified:
  adp5052/ams1117/tps65263 fail identically with my import reverted).
- PNG: renders/schematic/2026-06-29/tl431_shunt_ref-default/tl431_shunt_ref.annot.png
- decision: arc DONE. NEXT Wave-4: hysteresis_comparator, bias_string, por_rc,
  window_comparator (multi-unit).
## 2026-06-29  arc:common_source_amp  iter:0  (Wave 3 — discrete transistor stages)
- did: new Tier-A Primitive `common_source_amp` (CE/CS single-transistor
  voltage-gain stage), purely additive — new
  `layer2_templates/common_source_amp.py` + fixture
  `common_source_amp/spec.json` (real `Device:Q_NMOS` letter pads G/S/D, 2N7002)
  + test + both goldens. Reused mosfet_low_side_switch's `_is_gnd`/`_net_index`/
  `_pads_of` helpers (imported, NOT edited).
- recognizer (strict, by NET ROLE never pad#): a 3-pad transistor whose pads
  classify as drain=R-to-rail(Rd)+output-coupling-cap(Cout), source=R-to-GND
  degeneration(Rs), gate=BOTH divider legs(Rb1 to rail + Rb2 to GND)+input
  coupling-cap(Cin). Disambiguation: vs SWITCH (source directly on GND, no Rs/
  divider), vs FOLLOWER (output at source / drain directly on rail), vs CURRENT
  SOURCE (no AC coupling caps). Fires on its own fixture ONLY (0 false-triggers
  across the whole corpus incl mosfet_low_side_switch + mosfet_gate_drive).
- emit: canonical vertical Q (drain UP→Rd→+5V, source DOWN→Rs→GND, gate LEFT),
  bias divider as a vertical column left of the gate (Rb1 above / Rb2 below the
  gate junction), Cin in from the far left, Cout off the drain to OUT.
- result: fixture **(0,0,0,1)** idiomatic (only cosmetic sub_threshold_graze),
  combo **{}** (empty), ERC 0-err (2 expected isolated_pin_label on IN/OUT).
  Test 5/5; registry pass; golden harness — common_source_amp byte-identical &
  NOT among the 17 pre-existing vendor/buck FAILs; deterministic (PYTHONHASHSEED
  0/42/31337 → identical sha256). Eyeball-confirmed legible.
- TWO non-obvious fixes (logged for the next BJT/FET arcs):
  1. Rb2 dropped `_RB2_DROP=19.05` below the gate junction (same value/idea as
     mosfet's `_RPD_DROP_MM`) so the GND net's PWR_FLAG can de-stack instead of
     stacking coincident on the Rb2 GND glyph (a coincident flag is pierced
     2.54mm by the glyph's own connecting stub = HARD wire_through_own_power_body).
  2. **The PWR_FLAG de-stack guard reverts ALL flags on ANY raw-serialization
     lethal/HARD** (glue.py ~1970, scored with `destack_annotations=False`,
     BEFORE port_labels). A horizontal output coupling cap drops its OUT net
     label AT the cap's far pad, directly on the cap's own value text →
     label_over_annotation in that raw pass → flags reverted → GND re-pierced.
     FIX: the motif OWNS the OUT net — extends a 1-pin-pitch stub off Cout's far
     pad and emits the OUT `LabelGlyph` at the stub's free end (clears the cap's
     annotation column). OUT is an external SIGNAL net so owning its label is
     ERC-safe (never claim GND/rails). A vertical Cout was tried and rejected
     (its drain bridge wire crossed Q1's value text).
- decision: arc DONE. NEXT Wave-3: source_follower (output at source — the §4/§5
  output-node tiebreak shares this emitter), current_source (shares the vertical-
  Q + degeneration geom, no coupling caps).
## 2026-06-29  arc:hysteresis_comparator  (Wave 4 — comparator/reference/bias)
- did: shipped the `hysteresis_comparator` Tier-A Primitive (inverting Schmitt
  trigger) on a REAL multi-unit comparator `Comparator:LM393` (gate unit 1
  {1=OUT,2=-IN,3=+IN} + shared supply unit 3 {8=V+,4=V-}; unit 2 auto-omitted by
  `_assign_extra_units`). Purely additive: new module + fixture + test + 2 goldens
  + the registration import in layer2_templates/__init__.py. Reuses the
  opamp_noninverting/opamp_difference worked patterns (`_orient`/`_pin_at`).
- recognizer: keys off the HYSTERESIS SIGNATURE — a resistor Rf bridging OUT→+IN
  (positive feedback to the NON-inverting input) PLUS an input divider on +IN
  (R1→rail, R2→GND), signal on -IN. This is the load-bearing discriminator from
  every op-amp gain stage (whose feedback lands on -IN, or shorts OUT≡-IN), so it
  fires on NOTHING else in the corpus (verified detect across all fixtures = only
  its own). Comparator OUT is `open_collector` (not `output`), so the role
  resolver `_cmp_role` accepts open_collector/open_emitter/tri_state — pins
  resolved by name/type, NEVER pad number. Open-drain pull-up Rpu (OUT→rail)
  claimed when present.
- drawing: NO mirror (KiCad default already +IN-up/-IN-down). Divider column LEFT
  of +IN (tap stubbed in); Rf feedback a ⊔ drawn UNDER the body OUT→ far-left
  column → +IN node (owned via handled_nets, W1 wire-vs-label); pull-up vertical
  up-right of OUT. Divider/pull-up rail pads pushed >18mm (`_RAIL_MERGE_MM`) off
  U1's V± pins so each gets its own glyph (no rail-bus crossing — the documented
  trap). handled_nets = {THR(+IN), OUT, VSENSE(-IN)}; GND/VCC LEFT to the router.
- result: lex (0,0,0,4) [4× cosmetic sub_threshold_graze] under the
  production-selected combo {pin_anchor} — clean, idiomatic, eyeball-confirmed.
  DETERMINISTIC 5/5 PYTHONHASHSEED (0/1/42/999/31337 → sha 632339e9, the flaky
  multi-unit case held). Goldens recorded (canon under the combo + combo.json,
  consistent); registry test green; full golden harness shows the new fixture +
  all op-amp fixtures byte-identical (the 21 vendor/buck FAILs are pre-existing
  stale-golden drift, unrelated). ERC: 1 pin_not_connected on the flag-driven
  external -IN + 2 dual-package warnings — IDENTICAL to the shipped
  opamp_noninverting motif (off-grid gate pin; the two ERC-GATED kinds
  no_connect_connected/endpoint_off_grid are both 0). Accepted as precedented.
- decision: accept. DONE. NEXT Wave-4 siblings: tl431_shunt_ref, bias_string,
  window_comparator (the dual-gate multi-unit capstone), por_rc.

## 2026-06-29  arc:integration  iter:4  (Wave 3+4 — transistor + comparator/ref/bias)
- did: integrated 6 Wave-3/4 Tier-A motifs onto greenfield-sch-motif-library
  (mosfet_high_side_switch 7a22ee2c, source_follower fd6f081a, bias_string b00b9b69,
  tl431_shunt_ref e98d5647, common_source_amp c0ac2f03, hysteresis_comparator
  ee50f8a1) → 18 primitives total (15 sprint + 3 pre-existing). All additive
  (zero shared-file edits beyond __init__). Deferred the Tier-B levers
  (current_mirror, back_to_back_fet_switch, comparator_open_drain_pullup).
- result: emit-golden 15/15 sprint fixtures byte-identical, canon/combo 15/15
  consistent, registry green. Determinism verified. **FOUND + FIXED ONE
  CROSS-INTERFERENCE the arcs could not catch** (each arc lacked the others'
  fixtures): `source_follower` fired on the `mosfet_high_side_switch` fixture —
  a follower (N-type, drain→rail, source=output) and a high-side switch (P-type,
  source→rail, drain→load→GND) are TOPOLOGICALLY IDENTICAL to a net-only
  recognizer (one pad on rail, one pad to GND through a 2-pin R); the only
  distinguisher is device POLARITY. Fix = polarity guard in source_follower.detect
  (exclude PMOS/PNP/PJFET lib_ids; N-type + Conn placeholders pass). After fix
  source_follower fires ONLY on its own fixture; high-side golden byte-identical
  again. LESSON: two transistor motifs with net-only recognizers can be
  topology-identical — discriminate on device polarity (lib_id), and the
  cross-interference only surfaces when both are registered (merged-tree
  emit-golden harness is the gate; per-arc tests can't see it). ⚠ ALSO: the
  background pytest pipe-through-`tail` truncated the failure list → a fixture
  looked "pass" when it failed; ALWAYS run the per-fixture emit-golden with -v
  and read the full PASSED/FAILED list, never a tail.
- decision: Wave 3+4 accepted, integrated, cross-fire fixed.
- NEXT: clean up worktrees; surface to greenfield-sch-motifs; Tier-B lever batch
  (current_mirror/back_to_back/open_drain_pullup) + remaining Tier-A (level_shifter,
  current_source, push_pull_output, window_comparator, por_rc). Hygiene: stale
  vendor combo goldens; lane_arbiter vendor over-fire.

## 2026-07-01  arc:scorer-fix-125  iter:0  (obstacle_pool_parser x-mirror pin swap)
- did: fixed issue SR-125 — `obstacle_pool_parser` never applied a placed symbol's
  `(mirror x|y)` when resolving PIN_TIP/PIN_STUB/pin-text coords, so it built pins
  from `rotate_2d(plx,-ply,rot)` with NO reflection while the emitter's
  `pin_world_position` reflects (mirror BEFORE rotate). On an x-mirrored multi-unit
  supply unit (LM358 V±) this SWAPPED the y-symmetric pins 4↔8 (and 2↔3): pool put
  pin4 at y114.30 / pin8 at y99.06; a 400-dpi KiCad render is ground truth and
  agrees with the EMITTER (pin4=V− TOP y99.06, pin8=V+ Cvp BOTTOM y114.30). The
  swap put U1's bypass-cap-adjacency pin 21.9 mm from the measured tip → a false
  `critical_attach_far` ("Cvp 21.9 mm from U1") on `opamp_difference`. Fix = read
  the `(mirror)` node (`_symbol_mirror`) and `_apply_mirror(...)` on pin tip +
  inward vector before `rotate_2d`, matching emit. Body bbox is mirror-invariant
  (min/max over corners) so untouched.
- result: pool U1 pins now match KiCad (pin4=99.06/pin8=114.30). `opamp_difference`
  false `critical_attach_far` GONE (diagnose before=1 → after=0; floor lex
  (0,0,2,7)→(0,0,1,7)... target soft defect removed). Other mirrored multi-unit
  motifs unchanged & clean: opamp_buffer/inverting/noninverting/inverter,
  hysteresis_comparator all lex[:2]=(0,0), 0 false/dropped defects; non-mirrored
  control unchanged. **Corpus BYTE-IDENTICAL** (fast emit-golden: every fixture
  with a committed golden passes; 0 goldens re-baselined). Corpus lethal/HARD +
  power-symbol floors: 42 failing fixtures == the SAME 42 pre-existing vendor
  (missing-golden) baseline; ZERO new failures.
- SCOPE DECISION: the mirror is applied ONLY to MULTI-UNIT symbols (the reported
  bug + SR-122's mirrored gate). A first cut applied it universally and correctly,
  but that also corrected single-unit mirrored CONNECTOR stubs (Conn_01x04/08 on
  `diff_pair_mirror`/`signal_bus_crossing`, emitted `(mirror y)`), which EXPOSED a
  SEPARATE pre-existing `wire_over_pin_stub` false-positive: `_wire_crosses_pin_stub`
  counts a same-net L-route CORNER that merely TOUCHES a stub at the wire's own
  ENDPOINT (2.54 mm from the tip) as a rake → 1 phantom LETHAL on diff_pair_mirror,
  4 on signal_bus_crossing (render-confirmed clean, all same-net). That is a
  DETECTOR gap (needs a strict-interior-crossing or same-net exemption in
  boundary_score / wire_hygiene's twin), NOT a pool-parser bug — out of scope for a
  scorer-faithfulness pool fix and risky to bundle (two stub-rake detectors must
  agree). Gating to multi-unit keeps single-unit sheets byte-identical & the floor
  green while fully fixing SR-125.
- decision: accept (multi-unit-scoped). Canonical gate train (sch_gd_gate_train.sh)
  DEFERRED to integration/PR per repo policy (SR-105) — did targeted verification
  instead (golden-harness not-slow byte-id, both corpus floors == baseline, opamp
  + multiunit + scorecard + registry + obstacle_pool suites, before/after diagnose
  on all mirrored motifs).
- next: DONE for SR-125 (SR-122 unblocked — mirrored multi-unit gates now score
  faithfully). FOLLOW-UP (separate PR): single-unit mirrored-connector pin coords +
  the `wire_over_pin_stub` endpoint-touch / same-net false-positive.

## 2026-07-01  arc:aesthetics-compactness (SR-124)  iter:1
- did: MEASURE-FIRST arc — companion-passive compactness vs the hand-authored
  `good_placement.kicad_sch` refs. Parsed `(at ...)` for every candidate motif's
  emit (golden `.canon.sch`) vs ref and tabulated the shunt/divider gap.
  Measurement table (companion passive · emit-gap-from-node · ref-gap · delta):
  | motif | passive | emit | ref | delta | verdict |
  |---|---|---|---|---|---|
  | rc_lowpass | shunt C1 | 25.40 | 3.81 | **21.59** | FIX |
  | rc_highpass | shunt R1 | 25.40 | 5.08 | **20.32** | FIX→**REFUTE** |
  | common_source_amp | Rb2 (gate divider) | Rb2 6.35 below Rs | Rb2==Rs | **6.35** | FIX |
  | hysteresis_comparator | Rf floor (⊔) | body+27.94 | body+17.78 | **10.16** | FIX |
  | source_follower | Rg/Rs | — | — | 0 | REFUTE (byte-match) |
  | opamp_difference | input R1/R3 | — | — | 0 | REFUTE (input Rs match; Rf/R4 = feedback/≤1grid) |
  | opamp_inverting | Rin | — | — | 0 | REFUTE (input R matches; Rf=SR-122) |
  | opamp_noninverting | Rf/Rg | — | — | large | REFUTE (feedback loop = SR-122, blocked) |
- root cause (the 3 real gaps): all were an over-conservative deep "drop" of the
  GND-terminated companion (shunt-cap/shunt-R/Rb2/Rf-floor) that older revisions
  used to dodge `wire_through_own_power_body` (a same-net GND-glyph merge wire
  piercing a body). The refs prove the merge is really prevented by HORIZONTAL
  separation (the divider/junction column sits 15–25 mm off the consumer's pin
  column), so the deep vertical drop was unnecessary.
  * rc_lowpass: `c_drop` 21.59(+consumer-clearance→25.4) → **3.81** (MID pad on
    the junction row). None-path + combo diagnose both stay `(0,0,0,3)` — clean.
  * common_source_amp: `_RB2_DROP` 19.05 → **12.70** (Rb2 bottom aligns with Rs).
    lex `(0,0,3,2)` unchanged; the GND-merge is blocked by `_GATE_COL` (>25 mm).
  * hysteresis_comparator: Rf ⊔-floor `by1+22.86` → **by1+12.70** (Rf-to-body
    dy 27.94→17.78 = ref-exact). Same ⊔ topology, just shallower. lex `(0,0,4,2)`.
- **REFUTE rc_highpass**: tightening the shunt **resistor** to the ref (5.08)
  DID reintroduce `wire_through_own_power_body` (HARD) in the raw default path
  (`corpus_render.diagnose` = `(0,1,1,2)`; the dedicated `test_fixture_is_clean`
  caught it — `gh.lex_vector` under the production combo `{}` did NOT, a scorer
  gap worth noting). The shunt R's GND glyph lands at the connector's GND-pin
  height where the shunt C's does not; the deep drop + consumer-clearance guard
  is load-bearing for our power-symbol router (the hand ref is collision-free
  because it has no auto-router). Reverted emitter + golden.
- result: 3 motifs tightened to ref-exact relative geometry, all eyeball-
  confirmed against the refs. Corpus golden harness (`not slow`, PYTHONHASHSEED=0)
  = **21 failed = the pre-existing vendor/stale baseline, ZERO new** (before
  re-baseline it was 21+the 3 changed fixtures only — no vendor board moved).
  Goldens re-baselined for the 3 kept motifs; seed-stable across {0,1,2,3,42}
  (`check_emit_golden` OK ×5); dedicated per-motif suites 16/16 green.
- decision: ACCEPT rc_lowpass + common_source_amp + hysteresis_comparator;
  REFUTE rc_highpass (load-bearing deep drop) + source_follower/opamp_* (already
  match / out-of-scope feedback). No new lethal/HARD anywhere.
- next: DONE. (Follow-on idea, not this arc: a collision-AWARE shunt drop — tight
  by default, deepen only when the GND glyph actually merges — would let
  rc_highpass reach the ref too; needs the power-router merge predicted at emit
  time. Also worth filing: lex_vector vs corpus_render.diagnose disagree on the
  highpass HARD.)
## 2026-07-01  arc:aesthetics-feedback-over-top  iter:0  (issue SR-122 — op-amp feedback ⊓ over the top)
- did: MEASURED emit-vs-hand-ref for the 4 integrated op-amp motifs in this tree
  (opamp_inverting / opamp_buffer / opamp_difference / opamp_noninverting), reading
  BOTH the rendered `good_placement.kicad_sch` refs AND their raw symbol coords
  (KiCad y-down: Rf.y vs body-centre.y, plus the gate `(mirror)` node). SR-122's ask:
  draw the feedback element (Rf / OUT→−IN short) as a ⊓ OVER THE TOP of the gate,
  "matching the user's hand refs", with opamp_inverting named the primary target
  ("ref shows it above").
- result — GROUND TRUTH from the ref files (mirror | Rf/feedback position):
    * opamp_inverting  : NOT mirrored | Rf y=129.54 vs body 104.14 → **BELOW**
    * opamp_buffer     : NOT mirrored | OUT→−IN short **BELOW** (⊔ round the bottom)
    * opamp_noninverting: NOT mirrored | Rf y=114.30 vs body 106.68 → **BELOW**
    * opamp_difference : **mirror=x** | Rf y=82.55 vs body 106.68 → **ABOVE** (⊓)
  So the SR-122 premise is INVERTED by the refs: only the DIFFERENCE amp draws
  feedback over the top (it has two −IN-side inputs → naturally mirrored + wide),
  and the current emitter ALREADY implements that cleanly (mirror=x, ⊓ at
  body-top−16.51 mm, above the decoupler's straight-up V− bypass cap; diagnose
  lex (0,0,1,7), 0 lethal / 0 HARD; sole soft = a cosmetic Cvn/Rf label overlap
  from the decoupler's horizontal V− cap, pre-existing, unrelated to the ⊓). The
  other three refs deliberately route feedback BELOW, and their emitters already
  MATCH byte-for-byte-topology: inverting (0,0,0,8), buffer (0,0,1,4),
  noninverting (0,0,1,5) — all eyeball-confirmed against ref crops. The task's
  parenthetical "opamp_inverting ref shows it above" is factually WRONG (ref draws
  Rf below the un-mirrored body).
- REFUTATION (honest, per the arc brief's "be willing to REFUTE"): there is no
  feedback-below→above change to ship. For inverting/buffer/noninverting the hand
  refs THEMSELVES choose below and the emitters already match; forcing a mirror +
  over-top ⊓ would be a gratuitous deviation FROM the ref (not toward it). The one
  motif whose ref wants over-top (difference) already ships it clean. Note the
  earlier docstring claim that "mirroring always sends the V− cap into the feedback
  zone → lethal crossings" is OVERSTATED — opamp_difference proves mirror + over-top
  is feasible with 0 lethal/HARD; the single-input inverting ref simply prefers the
  below ⊔ because it reads cleaner with one input resistor.
- shipped (doc-only, emission BYTE-IDENTICAL): corrected `opamp_inverting.py`'s
  stale module docstring (it described a mirror + over-top ⊓ that `emit()` never
  does) and the overstated emit-comment rationale, to state the measured truth
  (ref routes below; below-routing is faithful; mirror+over-top is feasible per
  difference but not what this ref asks). No emitter geometry changed.
- verification: opamp_inverting re-emit lex UNCHANGED (0,0,0,8); dedicated
  `test_sch_gd_opamp_inverting.py` 6 passed; `test_golden_harness.py -m "not slow"`
  = 21 failed / 33 passed where all 21 failures are the pre-existing vendor
  (missing/stale-golden) fixtures (bq25622, lm2662, lmr33630, lt3045, lt8640(s),
  ltm4644, max38641, mcu_decoupling_congestion, tlv70033, tps*, ...) — ZERO op-amp
  motifs fail, ZERO new lethal/HARD. 0 goldens re-baselined (no geometry change).
- decision: REFUTE SR-122 for inverting/buffer/noninverting (refs route below;
  emitters already faithful); CONFIRM already-implemented for difference. Keep all
  four emitters' geometry as-is.
- next: DONE. FOLLOW-UPS (separate arcs, out of scope here): (a) opamp_difference's
  cosmetic Cvn/Rf label overlap — decoupler routes the V− cap horizontally; the
  ref routes it straight UP to GND, which separates the labels (an annotation/decap
  concern, and the motif never claims V±). (b) If the user genuinely wants over-top
  everywhere as a house style (overriding the current hand refs), that's a REF
  re-authoring + emitter change, not a match-the-ref task — flag for user before
  regressing the below-routing that the refs currently bless.
## 2026-06-29  arc:opamp_summing  iter:2  (Tier-A — inverting summing amplifier)
- did: shipped `opamp_summing` (inverting adder) as a new Tier-A Primitive on its
  own worktree (branch `motif-opamp-summing`). Purely additive: new
  `layer2_templates/opamp_summing.py` + registration line + dual-rail fixture
  `opamp_summing/spec.json` (3 inputs) + `test_sch_gd_opamp_summing.py` (9 tests).
  Zero edits to opamp_buffer/opamp_inverting/any shared file; reuses
  `_gate_roles`/`_supply_pads` (buffer) + `_is_ground`/`_is_resistor`/`_far_net`/
  `_pad_on_net` (inverting) by import.
- detect: roles by name/type (OUT=1,−IN=2,+IN=3 for LM358). Complementary to
  opamp_inverting by −IN member-count — inverting wants EXACTLY 2 non-U members
  {Rf,Rin}; summing wants ≥3 = one Rf (closes to OUT) + N≥2 input resistors each
  to a DISTINCT non-ground signal net. Verified BOTH directions: inverting does
  NOT fire on the summing fixture (4 members) and summing does NOT fire on the
  single-input inverting amp (2 members) nor the buffer. All members must be
  Device:R; +IN must be a ground ref; OUT≠−IN.
- emit: no mirror (KiCad default +IN-up/−IN-down). Feedback Rf drawn as a ⊔ of
  WIRES on a run below the body (OUT+−IN owned via handled_nets — W1 win). Input
  resistors STACK as a vertical fan-in column down-left (`_ROW_PITCH=12.7`; 7.62
  was too tight once the value caption hangs below each horizontal R → HARD
  label_over_annotation), centred so their −IN-side pads land on a shared −IN bus
  that climbs into the inverting pin. Each input's far signal net gets a PWR_FLAG.
- rail-aware supply (user rule): resolve V+/V- by role, branch on the V- pin's
  NET. DUAL-RAIL (V- on a real negative rail) → PWR_FLAG on V-, like the siblings.
  SINGLE-RAIL (V- tied to a GND net) → NO V- PWR_FLAG, pin left to the power-symbol
  router as a normal GND glyph; only V+ flagged. Detect fires for BOTH (never gates
  on a V- decap). Main fixture is dual-rail (golden exercises that path); added a
  single-rail unit test (detect fires + zero ground-net PWR_FLAG).
- result: production (registry-selected) lex (0,0,0,12), combo
  {connection_aware_orient:True, port_labels:True}. 9/9 tests green; emit-golden
  recorded under PYTHONHASHSEED=0 and verified seed-STABLE across seeds 0/1/2/3/42;
  registry test_registry_selects_recorded_combo green. Eyeball-confirmed idiomatic
  (triangle gate, OUT right, signal L→R, fan-in column, +IN→GND).
- LESSON: the fast emit-golden harness writes the canon golden under the DEFAULT
  combo when `<fx>.combo.json` is absent — record combo.json FIRST, THEN run the
  `SCH_GD_UPDATE_GOLDENS=1` harness so the canon is emitted under the recorded
  production combo (else check_emit_golden mismatches under every seed).
- NEXT: surface to greenfield-sch-motif-library; remaining op-amp Tier-A
  (integrator/differentiator, instrumentation-amp output stage).
## 2026-06-29  arc:opamp_integrator  iter:1  (Wave 2 — op-amp topologies)
- did: NEW Tier-A Primitive `opamp_integrator` (research note Rank 7). Inverting
  amp with the feedback element = a CAPACITOR Cf (OUT↔−IN) instead of Rf;
  supports both pure `{Cf}` and leaky `{Cf, Rf}` feedback slots. Purely additive:
  `layer2_templates/opamp_integrator.py` (+ registration), fixture `spec.json`,
  `test_sch_gd_opamp_integrator.py`. Imports `_gate_roles`/`_supply_pads` from
  opamp_buffer and `_far_net`/`_is_ground`/`_is_resistor`/`_pad_on_net` from
  opamp_inverting; no shared-file edits beyond `__init__`. Pins by net-role; OWNs
  only OUT + −IN (never GND/V±); feedback drawn as a ⊔ of wires UNDER the body
  (no mirror), Rin inline into −IN from the left, +IN→GND.
- detect signature (COMPLEMENTARY): op-amp gate, OUT≠−IN, +IN grounded, −IN node
  = {Cf(→OUT), Rin(→signal), optional Rf(→OUT)} and NOTHING else. opamp_inverting
  needs −IN = EXACTLY two resistors → never fires here (feedback is a C; leaky
  case has 3 members). This motif needs a feedback Cf → never fires on a plain
  inverting amp, a buffer (OUT≡−IN), or an rc_lowpass shunt-C (C→GND, not →OUT).
  Both directions verified in tests + ad-hoc.
- RAIL-AWARE supply (user-mandated): resolve V± by role, then branch on the V−
  pin's NET. DUAL-rail (V− = dedicated negative net) → PWR_FLAG on V−; SINGLE-rail
  (V− tied to a GND net) → NO PWR_FLAG on V− (left to the power router), only V+
  flagged. Main fixture is DUAL-rail (decaps on V+ AND V−). Single-rail unit test
  added: detect fires, emit places no GND-net flag on V−. All green.
- result: PRODUCTION lex (registry-selected combo `{connection_aware_orient,
  port_labels}`) = (0,0,0,7) — clean, idiomatic (eyeball-confirmed: triangle gate,
  OUT right, Cf ⊔ below body, Rin→−IN, +IN→GND, V+/V− bypass stubs uncrossed).
  vs default combo (1,0,1,6) → IMPROVED. 11/11 tests pass. Emit-golden recorded
  under PYTHONHASHSEED=0; byte-identical across seeds 0/1/2/3/42. Registry test
  green.
- two TUNING LESSONS: (1) the feedback Cf is a 3rd Device:C — at the inverting
  motif's bot_y=22.86 the decoupler's de-collision shoved the V− bypass cap onto
  the feedback run (annotation overlap + pierces). Pushing the under-body feedback
  run DEEPER (`_FB_DEPTH=33.02`) lets the V− decap snap cleanly below the body like
  the inverting motif (lex invariant to depth past the clearance point). (2) the
  negative-rail NET NAME mattered: "VEE" specifically drove the power router to
  place a V− rail glyph up-right of the body that a same-net wire then pierced
  (lone HARD); the canonical "V-" (matching opamp_inverting) routes clean →
  (0,0). Used "V-" in the fixture.
- decision: opamp_integrator accepted. Committed on branch motif-opamp-integrator
  (NOT pushed).
- NEXT: remaining Wave-2 op-amp Tier-A (differentiator = Cin/Rf mirror image,
  summing, difference, transimpedance) reuse this emit core; surface to
  greenfield-sch-motif-library when batched.
## 2026-06-30  arc:current_source  iter:1  (Wave 3 — discrete transistor stages)
- did: NEW Tier-A Primitive `current_source` (research note bjt_mosfet_stages.md
  §7): single transistor whose emitter/source returns to GND through a SENSE
  resistor Rset (programs I = (Vbias - Vbe)/Rset), base/gate held at a FIXED bias
  divider Rb1/Rb2, collector/drain delivering the regulated current up through a
  load Rload to the +V rail. Purely ADDITIVE: new layer2_templates/current_source.py
  + one registration line in __init__.py + fixture spec.json (NPN sink, real
  Device:Q_NPN letter pads B/C/E + Device:R) + test_sch_gd_current_source.py +
  recorded goldens. Zero edits to any existing/shared file. Reuses the
  mosfet_low_side_switch net-role helpers (_is_gnd/_net_index/_pads_of) by import.
- detect: topologically the common_source_amp (#5) MINUS its AC coupling caps.
  Terminals by NET ROLE: base = BOTH an R-to-rail AND an R-to-GND (the fixed
  divider); collector = R-to-rail and NO R-to-GND; emitter = R-to-GND and NO
  R-to-rail. The KEYSTONE separator is cap-ABSENCE: if a non-power coupling C
  hangs off the base node or the collector node, it's an AMPLIFIER → yield.
- emit: canonical vertical Q (collector UP through Rload to rail, emitter DOWN
  through Rset to GND, fixed divider column LEFT of the base, Rb2 dropped
  _RB2_DROP=19.05 to clear the power-router GND merge). Owns internal nodes
  {BIAS, COLL, SENSE} via handled_nets; NEVER claims GND/+5V (left to the
  power-symbol router, per decoupler.py).
- result: production lex (0,0,0,1) [1 cosmetic sub_threshold_graze], idiomatic
  render eyeball-confirmed. 6 unit tests green (detect-by-net-role, canonical
  emit + handled_nets, complementarity BOTH directions vs common_source_amp /
  source_follower / mosfet_low_side_switch). Goldens recorded under
  PYTHONHASHSEED=0 (combo {'port_labels': True} + canon); seed-stable across
  0/1/2/3/42 (all .ok). Registry test green. Corpus scan: current_source.detect
  fires on its OWN fixture ONLY (no cross-fire) → all sibling goldens
  byte-identical. (Full golden harness timed out under box contention; the
  targeted current_source golden + the no-cross-fire scan cover the byte-identity
  claim.)
- decision: arc DONE, committed on motif-current-source (NOT pushed).
- NEXT: remaining Wave-3 Tier-A (level_shifter, push_pull_output) + the Tier-B
  lever batch (current_mirror/back_to_back/open_drain_pullup).
## 2026-06-30  arc:level_shifter  (Wave 3 — discrete transistor)  DONE
- did: built Tier-A `level_shifter` primitive — the discrete bidirectional MOSFET
  logic level-shifter (research note §3, the BSS138 / Philips AN97055 cell). One
  N-FET straddles two supply domains: SOURCE = low-voltage bus (pull-up to the
  LOWER rail), DRAIN = high-voltage bus (pull-up to the HIGHER rail), GATE on the
  LOWER rail. Purely ADDITIVE: `layer2_templates/level_shifter.py`, one
  registration line in `__init__.py`, `tests/datasets/.../level_shifter/spec.json`
  (`+3V3`/`+5V` straddle, real `Device:Q_NMOS` letter pads + `Device:R` x2),
  `tests/test_sch_gd_level_shifter.py` (6 tests), recorded goldens.
- detect signature (strict + complementary): transistor with EXACTLY ONE pad on a
  +V rail (the gate) + the OTHER TWO pads SIGNAL buses, each pulled up to a
  DISTINCT rail, with the gate's rail == one of those two pull-up rails (the lower
  rail VL → that side is the SOURCE). N-type only (PMOS/PNP/PJFET excluded).
  Terminals by NET ROLE, never pad string.
- complementarity (verified both directions in tests): does NOT cross-fire on
  mosfet_low_side_switch / mosfet_high_side_switch / common_source_amp /
  source_follower / mosfet_gate_drive, and none of those detectors fire on the
  level_shifter fixture. The "two signal buses to TWO rails + gate on the lower
  one + no GND terminal" signature is disjoint from every load-switch / amp /
  follower shape; the pull-up lever needs a >=3-pin IC (absent here) so never
  triggers.
- emit: canonical HORIZONTAL straddle — gate DOWN to its VL glyph, source LEFT
  (LV bus), drain RIGHT (HV bus), one pull-up rising to each rail, LV/HV exit as
  boundary ports. A single rotation can't give gate-down AND source-left/
  drain-right together, so the orientation is resolved by geometry over
  {rot}×{mirror} → rot=90 + x-mirror (the proven placed_mirror plumbing).
- result: PRODUCTION (registry combo `{}`) lex = (0,0,0,1). The lone cosmetic is
  same_net_power_symbol_overlap on the single-pin +5V rail (glyph + auto-PWR_FLAG
  coincident — unavoidable for a 1-pin rail; +3V3 with 2 pins is clean). Meets
  the (0,0,*,*) bar; eyeball-confirmed textbook-canonical. 6/6 motif tests green;
  golden seed-stable across PYTHONHASHSEED 0/1/2/3/42 (byte-identical); fast +
  slow(auto) golden harness green; registry selects+emits the recorded combo.
- decision: accept. DONE.
## 2026-06-30  arc:push_pull_output  iter:1
- did: NEW Tier-A motif `push_pull_output` (complementary totem-pole output stage,
  research §8). Additive only: `layer2_templates/push_pull_output.py` + 1
  registration line in `__init__.py` + `push_pull_output/spec.json` (NPN 2N3904 top
  / PNP 2N3906 bottom, real `Device:Q_NPN`+`Q_PNP`, letter pads B/C/E) +
  `test_sch_gd_push_pull_output.py` + recorded goldens. Detect = strict
  COMPLEMENTARY pair: partition transistors by polarity (lib_id N vs P), match one
  N + one P sharing BOTH a drive node (shared `input`-pin net) AND an output node
  (shared non-power emitter/source net), with N collector→rail + P collector→GND.
  Roles by NET ROLE never pad#. Emit = vertically SYMMETRIC totem: N upright
  (collector UP→rail, emitter DOWN→OUT, base LEFT), P mirrored about horizontal
  (emitter UP→OUT, collector DOWN→GND, base LEFT), emitters meet at the centre
  junction, OUT exits RIGHT, bases tied on a LEFT trunk whose midpoint takes DRIVE
  exiting LEFT. Owns OUT+DRIVE labels (handled_nets={DRIVE,OUT}); +V rail + GND
  left to the power-symbol router.
- result: PRODUCTION (auto / registry combo `{joint_power_annotation:true}`) lex
  **(0,0,0,1)** — 1 cosmetic sub_threshold_graze, ZERO lethal/HARD/soft.
  Eyeball-confirmed symmetric totem (annot.png). 7/7 motif tests green (detect-
  fires-once + role-by-net + symmetry/output-right/drive-left + negative guards +
  clean-lex). Disjoint VERIFIED both ways: push_pull does NOT fire on
  source_follower / mosfet_low_side_switch / mosfet_high_side_switch /
  common_source_amp / mosfet_gate_drive / diff_pair_mirror; those single-device
  detectors + `_coupled_pair_for_mirror` do NOT fire on push_pull; a same-polarity
  pair (both NPN) is rejected by the polarity guard (complementarity = keystone).
  Goldens recorded under PYTHONHASHSEED=0; emit-golden byte-identical across seeds
  0/1/2/3/42. Golden harness fast+slow green; registry selection-lock green.
- decision: ACCEPT. Purely additive, no shared-file edits beyond the one
  registration import.
- next: DONE (committed on `motif-push-pull-output`, NOT pushed). LESSON: the
  complementary-PAIR requirement (need a partner of OPPOSITE polarity) is what
  makes push_pull naturally disjoint from every lone-transistor motif — no extra
  cross-fire guard needed, unlike the source_follower↔high_side polarity collision.
## 2026-06-30  arc:por_rc  iter:1  (Wave 4 — power-on-reset RC)
- did: new Tier-A Primitive `por_rc` (rail -> series R -> POR node -> shunt C ->
  GND; POR drives a reset/EN consumer). Purely additive: new
  layer2_templates/por_rc.py + one __init__ import + por_rc/spec.json + tests +
  goldens. Mirrors rc_lowpass emit (consumer-anchored horizontal R, vertical C
  drop to GND, claims only the POR node — never GND, never the rail).
- detect signature: shunt-C-driven — a 2-pin Device:C (GND + non-power POR node),
  POR carries exactly ONE 2-pin series R + that C (no other passive => guard d
  bails on bias dividers), the series-R far net is a SUPPLY RAIL (power, non-GND
  — guard a), and POR drives a real multi-pin consumer (symbol pin count > 2,
  gated on SYMBOL pins not net-membership so a 2-pin discharge diode/passive is
  excluded — guard c).
- COMPLEMENTARY to rc_lowpass by construction: both are series-R + shunt-C-to-GND;
  the sole discriminator is the series-R far net. rc_lowpass REQUIRES it non-power
  (signal-fed) and bails on a rail; por_rc REQUIRES it a rail. They partition the
  space on rail-vs-signal input. This is precisely the "pull-up-with-bypass-cap"
  referenced-pin RC that rc_lowpass's guard (a) deliberately excludes — por_rc
  claims it. Verified both directions: neither fires on the other's fixture.
- result: production lex (registry combo {}) = (0,0,0,3) — clean (0,0), same
  cosmetic family as rc_lowpass (0,0,0,3) / rc_snubber (0,0,0,4): 2x
  same_net_power_symbol_overlap + 1x sub_threshold_graze. Eyeball-confirmed
  idiomatic (rail->R->POR->consumer, C drops to GND, no red circles).
- corpus scan: por_rc.detect fires on ZERO existing corpus fixtures (only its own).
- tests: 9/9 green (detect roles+nets, role-not-pad, owns-only-POR-as-wire,
  clean-lex via run_on_spec, complementary-to-rc_lowpass both ways, no-fire on
  decoupler / bias-divider / signal-RC). Golden seed-stable 5/5 (seeds 0,1,2,3,42
  byte-identical). Registry test (slow+fast, -k por_rc) green; combo {}.
- decision: accept. DONE.
## 2026-06-30  arc:window_comparator  (Wave 4 — composite dual-comparator window detector)
- did: NEW Tier-A `window_comparator.py` (+ registration, fixture spec, 9-test
  suite, recorded goldens). Recognizes a dual-comparator WINDOW DETECTOR: two
  comparator gates with TIED open-drain OUTs (FLAG), a shared sensed VIN on one
  input of each, and the OTHER input of each fed by a different tap of a 3-R bias
  string (VREF→R_top→THR_HI→R_mid→THR_LO→R_bot→GND), with a shared pull-up Rpu
  on FLAG→VCC. Idiomatic emit: bias-string column on the left, the two gate
  triangles stacked (THR_HI gate upper / THR_LO gate lower, KiCad default
  +IN-up/−IN-down pose), VIN on the INNER inputs (short bus, clear of the tap
  legs), OUTs tied on the right up to the pull-up. Owns THR_HI/THR_LO/FLAG/VIN/
  VREF in handled_nets; GND + VCC left to the router. Reuses
  hysteresis_comparator's `_gate_roles`/`_supply_pads`/`_is_gnd` (import, no edit).
- result: PRODUCTION lex **(0,0,0,5)** (combo `{pin_anchor:True}` via the registry
  selector; default path identical). 9/9 tests pass (detect-fires; negative guards
  vs hysteresis_comparator + bias_string; no sibling cross-fire on the fixture;
  nets-owned; single-rail no-V−-flag; dual-rail V−-flag; clean-lex). Goldens
  recorded under PYTHONHASHSEED=0, verified seed-stable across {0,1,2,3,42}.
  Registry test green. Purely additive (window_comparator.py + 1 __init__ line +
  spec.json + test + goldens).
- KEY ARCHITECTURAL FINDING: the research-note §5 "two units of ONE dual-comparator
  ref" path is NOT achievable additively. The sch_gd pipeline keys parts by ref
  (glue `{p.ref: p}`) and emits a multi-unit part's `extra_units` COINCIDENT
  (sch/emit.py) — so the two GATE triangles of one ref overlap exactly and their
  same-position inputs carry different nets (an unavoidable body_overlap +
  body_over_foreign_pin HARD wall; (0,0) unreachable). Separating units needs
  per-unit positioning in emit.py/glue.py (both forbidden). Took the research-
  sanctioned "two single comparators" variant instead: two LM393 gate refs, each
  still exercising the shared V± SUPPLY unit via extra_units. This is exactly
  research §5 risk #3 ("multi-unit path exercised by op-amp fixtures but not a
  comparator window — likely the biggest new-code risk").
- LESSONS: (1) a "template" (handled) net whose pins are connected only BY NAME
  (labels) gets WIRED into a bus by `_repair_floating_pins` — route a handled
  signal with real wires, or its repair bus can cross other legs. (2) VIN on the
  INNER gate inputs lets a short bus avoid the threshold tap legs (outer inputs).
  (3) a reference rail named VREF (not a `power_symbol_for` rail) keeps bias_string
  from seeding → no primitive collision. (4) the serializer auto-flags GND onto
  the FIRST GND glyph and de-stacks LATERALLY; if that pin (an inner V− in a tight
  gate gap) has no clear lateral room the flag goes coincident and its stub pierces
  the glyph (wire_through_own_power_body) — widening the stacked-gate gap to 38.1mm
  gave the de-stack room and cleared the last HARD. (5) per-pin GND-node spec order
  does NOT pick which glyph the serializer flags (geometry does).
- decision: window_comparator accepted at (0,0,0,5), committed on
  branch `motif-window-comparator` (NOT pushed).

## 2026-07-01  arc:motif-library-integration (SR-105)  iter:0  (consolidate 11 branches)
- did: staging branch `motif-library-integration` off `greenfield-sch-motif-library`
  (base 141ff857) in worktree `.claude/worktrees/integration`. Merged 11 branches in
  the prescribed order (scorer fix FIRST so everything scores correctly), committing
  after each:
    1. `fix-pool-parser-mirror-pins` (0042a0c4, SR-125 scorer fix) — CLEAN linear
       descent; also brought the 26 hand-authored `good_placement.kicad_sch` refs.
    2. `aesthetics-motif-compactness` (257a92f4) — 3 emitter tightenings
       (rc_lowpass/common_source_amp/hysteresis_comparator) + re-baselined goldens.
    3. `aesthetics-feedback-over-top` (8888a12f) — doc-only (opamp_inverting docstring).
    4-11. the 8 new Tier-A motifs: opamp_summing, opamp_integrator, opamp_sallen_key,
       current_source, level_shifter, push_pull_output, por_rc, window_comparator.
  SKIPPED `motif-opamp-inverting` (redundant — opamp_inverting already byte-identical
  on the base; the standalone branch is not a local ref anyway).
- conflicts: EVERY merge conflicted ONLY on the shared append-only log
  `MOTIF_SPRINT_LOG.md` (independent dated entries — resolved by UNION/keep-both) and,
  for 4 of the 8 motif merges (opamp-integrator, push-pull, por-rc, window-comparator),
  on `layer2_templates/__init__.py` — always the SAME kind: two independent
  `from . import <motif>` registration lines separated by the conflict markers.
  Resolved by keeping the UNION of ALL registration lines (never dropped one). The
  other 4 motif merges auto-merged `__init__.py` cleanly. NO semantic/geometry
  conflict anywhere. Final registry = 26 primitives, imports clean, all 26
  registration lines present.
- CRITICAL reconciliation (goldens re-validated under the FIXED SR-125 scorer):
  ran `test_golden_harness.py -m "not slow"` (PYTHONHASHSEED=0). 22 failed / 40 passed;
  21 of the 22 are the KNOWN pre-existing vendor missing-golden baseline (adp5052,
  ams1117, bq25622, lm2662, lmr33630, lt3045, lt8640(s), ltm4644, max38641,
  mcu_decoupling_congestion, tlv70033, tps25810/546c23/546c25/56a37/59124/61088/
  61235/65263/7h4012 — all lack a canon golden). The 22nd was the ONLY real motif
  reconciliation:
    * **opamp_sallen_key RE-BASELINED. combo UNCHANGED ({} → {}).** The `aesthetics-
      motif-compactness` rc_lowpass shunt-cap tightening (25.40→3.81) bled through the
      SHARED series-R + shunt-C recognizer (Sallen-Key's R2/C2 also matches rc_lowpass,
      which registers earlier and is overridden last-writer-wins) → C1 shunt moved up
      1.27 mm + the `filter` cluster bbox shrank. Truth-gated with `corpus_render.
      diagnose` (per SR-126, lex_vector can under-report a wire_through_own_power_body):
      **0 lethal / 0 HARD** (1 soft annotation_over_annotation = Cvp "100nF" grazing the
      cluster title bar; cosmetic), eyeball-confirmed idiomatic (R1-R2 input, C1 shunt,
      C2 feedback, LM358 Cvp/Cvn bypass). Re-recorded canon under PYTHONHASHSEED=0
      (combo.json already {}); seed-STABLE across {0,1,2,3,42} (check_emit_golden OK ×5);
      `test_registry_selects_recorded_combo[opamp_sallen_key]` green.
  EVERY OTHER motif golden is BYTE-IDENTICAL under the fixed scorer (opamp_buffer,
  opamp_inverting/noninverting/difference/summing/integrator, common_source_amp,
  hysteresis_comparator, rc_lowpass, current_source, level_shifter, push_pull_output,
  por_rc, window_comparator — all check_emit_golden OK at seeds 0 & 42).
- opamp_buffer: task flagged it as a stale golden to re-record ("fails under all
  seeds"). On THIS integrated base that premise does NOT hold — opamp_buffer passes
  BOTH golden-harness tests (emit + selection, incl slow) and check_emit_golden at all
  5 seeds {0,1,2,3,42}. No drift, nothing to re-record (a forced re-record would inject
  a spurious no-op change). Likely already reconciled on the base branch / by the SR-125
  merge. Left untouched.
- validation (targeted — the full canonical gate train was DEFERRED, see below):
    * golden harness `not slow`: 22 fail = 21 vendor baseline + sallen_key(now fixed).
    * 105 dedicated motif tests (test_sch_gd_{opamp_summing,opamp_integrator,
      opamp_sallen_key,current_source,level_shifter,push_pull_output,por_rc,
      window_comparator,common_source_amp,hysteresis_comparator,rc_lowpass,opamp_buffer,
      opamp_inverting,opamp_noninverting,opamp_difference}.py) — ALL PASS, 0 failures.
    * 15 registry selection tests (test_registry_selects_recorded_combo, incl slow) —
      ALL PASS: every motif selects its recorded combo under the fixed scorer.
- GATE TRAIN DEFERRED: box load severe (load avg 19-31) + another session running
  `pytest -n 8`. Per SR-105 policy, did NOT launch `sch_gd_gate_train.sh` under
  contention (it SIGTERM-dies under load and confounds the parallel run). Did the
  comprehensive targeted verification above instead. **The full gate train MUST be run
  on a quiet box before this branch is merged to `greenfield-sch-motif-library`.**
- decision: integration ACCEPTED. 26-motif library, all ship-clean (0 lethal / 0 HARD
  each). 1 golden re-baselined (opamp_sallen_key, combo unchanged), 0 stale re-records
  (opamp_buffer premise refuted). NOT pushed; `greenfield-sch-motif-library` NOT
  fast-forwarded.
- next: run the canonical gate train on a quiet box; then fast-forward
  `greenfield-sch-motif-library` if green.

## 2026-07-01  arc:scorer-faithfulness  iter:0  (SR-127 + SR-126)
Branch `scorer-faithfulness-fixes` off `motif-library-integration` (worktree
`.claude/worktrees/scorer-fixes`). Two scorer-only bugs, one arc. NOT pushed;
gate train DEFERRED to a quiet box (this box was running a parallel `pytest -n 8`
+ SIGTERM-killed every long job, so verification was kept targeted).

- **SR-127 wire_over_pin_stub endpoint-touch false-positive — FIXED (commit 7c1974a7).**
  - root cause: the pin-stub rake detector counted a wire whose OWN endpoint
    (L-route corner) merely TOUCHES a pin stub's row (at an x interior to the
    stub band) as a lethal rake. That corner is the pin's own connection stub,
    not a bus raking THROUGH the pin column. The inclusive span test
    (`wy_lo-eps <= ty <= wy_hi+eps`) admitted the endpoint touch.
  - fix: require the stub row STRICTLY interior to the wire's span
    (`wy_lo+eps < ty < wy_hi-eps`, + horizontal-wire twin) in BOTH
    `boundary_score._wire_crosses_pin_stub` AND `wire_hygiene._seg_crosses_stub`
    (kept consistent). Purely subtractive — cannot add a lethal/HARD.
  - evidence (temporary universal mirror on the connectors): diff_pair_mirror
    phantom lethal 1→0; signal_bus_crossing 4→3 — the 3 genuine GND-drop
    through-rakes on U1.6/7/8 CORRECTLY PRESERVED (pixel-confirmed the drop runs
    the mid-stub band, x=1319 between body 1274 and tips 1347). New test
    `tests/test_wire_over_pin_stub_endpoint.py` (4 cases, both twins).
  - corpus impact: NONE. Every shipped final emit already has stub_rake=0 (lethal
    floor), so the subtractive change leaves all 61 fixtures' selection lex
    unchanged; spot-checked the at-risk mirrored multi-unit fixtures'
    `select_combo` byte-identical (opamp_difference {pin_anchor,port_labels},
    opamp_sallen_key {}). Connector fixtures byte-identical (golden+registry green).
  - SR-125 universal-mirror extension: NOT taken. signal_bus_crossing retains 3
    GENUINE through-rakes under the universal mirror (the GND drop wire routes in
    the pin-stub band of U1.6/7/8 — a real emitter routing issue, not a phantom),
    so extending the pool-parser mirror to single-unit connectors would introduce
    3 new lethals. Left the `_is_multi_unit` scoping in obstacle_pool_parser.

- **SR-126 lex_vector misses wire_through_own_power_body HARD — INVESTIGATED, (b)
  NON-EMPTY → REPORTED, NOT blessed (no fix commit).**
  - root cause of the disagreement: `wire_through_own_power_body` is gated by
    `detect_glyph_pierce`; `corpus_render.diagnose` opts it in, but
    `scoring._serialized_lex` (the selection + golden lex) scores with the bare
    `score_schematic` default (glyph_pierce OFF).
  - impact analysis (scanned 40/61 fixtures under recorded combo, glyph_pierce ON;
    21 unscannable — FileNotFoundError, missing vendor symbol libs in this
    worktree): **11 fixtures ship a RESIDUAL glyph pierce in their FINAL
    (post-refine) emit** — bus_with_third_consumer(2), crystal_load_caps(2),
    dual_ic_star_ground(1), dual_ldo_power_tree(1), four_sided_chip(4),
    i2c_bidir_ports(2), indicator_not_anchored(2), mosfet_gate_drive(1),
    regulator_with_fb_and_indicator(1), signal_bus_crossing(1),
    signal_chain_3block(1). Ground-truthed signal_bus_crossing numerically: VCC
    symbol sits BELOW its rail (anchor y=116.84, glyph body 113.44–116.84), the
    connection wire drops from the rail (y=111.76) straight through the whole
    glyph (run=pen=3.40mm) to the anchor — a real pierce.
  - why they're (b) not (a): the pierce-clearing pass `refine_glyph_pierce` is
    ALREADY default-on (`glyph_pierce_refine=True`) and runs as the last geometry
    actor; these 11 are what it tried but COULDN'T clear (gate-rejected re-face /
    unfixable placement). So they are genuine residual defects, not selector-combo
    choices.
  - why the naive fix is WRONG: `_serialized_lex` is SHARED with SELECTION
    candidate scoring, which runs PRE-refine (`glyph_pierce_refine=False` during
    the sweep). Folding glyph_pierce into it would make the selector chase
    transient pierces the refine clears downstream → drifting picks. And surfacing
    the residuals to the golden `.score.json` would require recording HARD>=1 on
    11 fixtures = blessing the debt, which the (b) guardrail forbids.
  - decision: STOP + REPORT per the (b) rule. NO scorer change committed. These 11
    residual `wire_through_own_power_body` are real emitter/refine-gate defects to
    fix SEPARATELY (fix the pierce, then reconcile the golden lex). The 21
    vendor-lib fixtures (mostly dense multi-rail power ICs) could NOT be scanned
    and likely harbor more.
- next: (a) fix `refine_glyph_pierce` so it clears the 11 residuals (or re-place
  the offending power symbols above their rails), THEN reconcile
  `golden.lex_vector` to glyph_pierce-ON without touching the pre-refine selection
  scorer; (b) re-scan the 21 vendor-lib fixtures on a box with the libs present.

## 2026-07-02  arc:scorer-faithfulness  iter:1  (SR-126 (a) — pierce fix)
Followed up the SR-126 (b) report with the actual pierce fix. Box CONTENDED (a
parallel `pytest -n 8` full-suite ran the whole session) → validation kept to
single-fixture builds + the golden-corpus emit check (both survive); the full
gate train (scaffold/lever/determinism/registry) is DEFERRED to a quiet box.

- **root cause (ground-truthed on signal_bus_crossing).** The existing
  `refine_glyph_pierce` re-face strategy REPLACES a glyph's stub with a straight
  one along `+outward` and is gate-rejected whenever the outward slot is occupied.
  The residual-pierce glyphs are exactly those: the placer left them below/beside
  their rail on an **L-shaped stub** whose final leg drops INTO the up-pointing
  body — a vertical pierce `outward` (lateral) doesn't describe, so the re-face
  can't reason about it. (signal_bus_crossing VCC: anchor on rail, L-stub drops
  the body 5 mm below, the drop-leg pierces it.)
- **fix (commit pending): a `pure_rotation_keep_stub` FALLBACK** appended to
  `refine_glyph_pierce` after the existing loop. When a residual pierce remains,
  spin each glyph's body (0/90/180/270, 180 preferred = flip fully away) KEEPING
  the stub/sym_at/flag; accept under the SAME gate (in-mem pierce strictly drops
  AND no gp-OFF safety kind rises). Connectivity-preserving (the glyph's electrical
  pin is at sym_at for every rotation). Fires ONLY when `pierce0>0` after the
  existing loop → **byte-identical for every pierce-free fixture**.
- **⚠ the trap that cost a cycle — in-mem vs serialized pierce divergence.** First
  cut (no scope) REGRESSED 3 opamps (opamp_inverting gained a LETHAL V- pierce):
  the gate reads `build_pool_from_geometry` (in-mem) pierce, whose body-extent for
  a `lib`-overridden glyph (`power:PWR_FLAG` on V+/V-/V_IN — `_face_pin_rot` even
  scores it off the GND table) DIVERGES from the serialized glyph. The fallback
  "improved" a phantom in-mem pierce and regressed the shipped emit. **Scope guard:
  `if ps.lib is not None: continue`** — only default rail/GND glyphs (`lib is None`)
  whose extent tables are faithful. All 5 wins are VCC/GND (lib=None); all
  regressions were PWR_FLAG. (The straight-outward re-face is unaffected — it moves
  the stub, not the body model.)
- **result (diagnose, glyph_pierce ON): 18→8 residual pierces.** Fully cleared (5):
  signal_bus_crossing (1→0), dual_ldo_power_tree (1→0), four_sided_chip (4→0),
  regulator_with_fb_and_indicator (1→0), bus_with_third_consumer (2→0). Partial:
  crystal_load_caps (2→1). **Unchanged (5) = the wire-side / near-perpendicular
  graze cases** rotation structurally can't clear (dual_ic_star_ground,
  i2c_bidir_ports, indicator_not_anchored, mosfet_gate_drive, signal_chain_3block —
  the handoff's predicted "needs a WIRE-SIDE lever, not glyph relocation").
- **validation.** `test_emit_golden_fast` full corpus: 27F/34P — the 27 = the
  documented 21 vendor-lib baseline + EXACTLY the 6 fixed fixtures (intended
  re-baseline). Every opamp + every other lib=None fixture BYTE-IDENTICAL (opamp_*
  ×6 explicitly green). So the change drifts only what it should.
- **RECONCILE TODO (quiet box, with the gate train):** re-record the 6 fixed
  fixtures' `.canon.sch` goldens + update their scorecard/floor expected values
  (pierce is gp-ON-only so the production scorecard lex may be unchanged; a rotation
  can add a cosmetic — measure per fixture, don't guess), then bless with the full
  sch_gd gate train. Only THEN reconcile `golden.lex_vector` to glyph_pierce-ON.
- **next (b-remainder):** a wire-side lever for the 5 unclearable grazes (reroute
  the piercing wire's final approach rather than the glyph) — reuse the
  `pierce_relocate` skip-goldens shell noted in the L5 legibility work.

### 2026-07-02  iter:2  — CHARACTERIZED the 5 remaining (no fix; levers scoped)
Deep-diagnosed all 5 residual pierces to pick the right lever. **All 5 are GND
GLYPH-BODY pierces** (detector names the net `'GND'`) — the earlier "PWR_FLAG"
read was a RED HERRING (my sch-parse matched a nearby PWR_FLAG lib_id; forcing
the de-stacked flag coincident changed the pierce by 0). Proven dead-ends:
- **rotation** (my iter-1 fallback): exhausted — the in-mem sweep finds no
  clearing rotation for any of the 5, and forcing all 4 rotations on a
  serialized emit leaves the pierce unchanged.
- **flag→coincident**: no effect (pierce is the GND body, not the flag).
Taxonomy + what DOES move each (measured):
- **near-perpendicular GRAZE (2): dual_ic_star_ground, signal_chain_3block** —
  a wire crosses the body ~perpendicular, run≈0.5 mm / pen≈3.04 mm (right at
  `_GLYPH_PIERCE_MIN`). ⚠ dual_ic reads **in-mem pierce=0 but serialized=1** —
  even a lib=None GND diverges at this threshold, so any in-mem-gated lever is
  BLIND to it. Needs a WIRE reroute + a SERIALIZED gate.
- **AXIAL (1): mosfet_gate_drive** — a horizontal GND wire runs the length of the
  body (run 3.03/pen 2.54). Neither rotation nor lateral glyph relocation clears
  it → the piercing wire must move.
- **two-wire L-corner (2): i2c_bidir_ports, indicator_not_anchored** — the GND
  body sits in the crook of an L (both legs clip it), so no single rotation helps.
  **LATERAL glyph relocation (L-stub, in-mem gate) DOES clear i2c 2→0 clean**
  (sym +2.54 lateral) and improves indicator 2→1 clean (2→0 costs a soft).
- **verdict:** the tractable next lever = a serialized-gated `pierce_relocate`
  last-actor that tries (a) lateral glyph relocation [clears i2c, helps indicator]
  and (b) a final-approach WIRE reroute [the 3 grazes/axial]. Probes:
  `scratchpad/probe_{wireside,allsyms,flagcoin,reloc}.py`.

### 2026-07-02  iter:3  — LATERAL relocation fallback SHIPPED (user-approved)
Added FALLBACK 2 to `refine_glyph_pierce`: when a residual pierce survives the
rotation loop, slide the (lib=None) glyph one grid PERPENDICULAR to `outward` on
an L-stub (anchor → normal tip → lateral) and CLEAR the stale de-stacked flag.
Same in-mem gate (pierce strictly drops, no gp-OFF safety kind rises); fires only
when a residual pierce remains → byte-identical otherwise. lib=None only (the
graze dual_ic reads in-mem 0 → gate never fires there, correctly).
- **BETTER than the probe predicted** — clearing the stale flag alongside the
  slide was the extra ingredient: it cleared mosfet_gate_drive (axial) AND
  signal_chain_3block (graze) FULLY, not just the L-corner i2c. So the combined
  refine (rotation + lateral) now clears **7/11 fully**: +mosfet_gate_drive,
  +signal_chain_3block on top of iter-1's five. Partial (3): crystal_load_caps,
  i2c_bidir_ports, indicator_not_anchored — all 2→1. Untouched (1): dual_ic
  (in-mem=0 graze). **Residual pierces 18→4.**
- **validation.** Deterministic — mosfet/signal_chain/i2c/indicator BYTE-IDENTICAL
  across PYTHONHASHSEED 0/1/42. `test_emit_golden_fast` full corpus 31F/30P; the
  NEW drift vs iter-1 is EXACTLY {i2c_bidir_ports, indicator_not_anchored,
  mosfet_gate_drive, signal_chain_3block} and GONE={} — no opamp / other lib=None
  collateral. So iter-1 6 + iter-3 4 + 21 vendor baseline = 31, all intended.
- **RECONCILE now covers 10 non-vendor fixtures** (iter-1 6 + iter-3 4): re-record
  their goldens + scorecard/floor expecteds on a quiet box with the gate train.
- **TRUE remainder = 4 pierces across 4 fixtures** (dual_ic graze; crystal/i2c/
  indicator's second pierce) → still need a serialized-gated WIRE reroute (move the
  piercing wire's final approach). Deferred.

## 2026-07-03  arc:tier-b  motif:current_mirror  (recognizer DONE, lever WIP)
First Tier-B lever (research #6). On branch scorer-faithfulness-fixes.
- **Fixture `bjt_current_mirror`**: minimal NPN sink mirror — Qref diode-connected
  (C tied to B on net IREF), Qout base tied to IREF, Rref injects Iref, Rload on
  IOUT, both emitters to GND. Builds + scores. Default (no lever) = messy
  (1 lethal wire_through_body + 1 HARD) — the generic placer doesn't know it's a pair.
- **Detector `_current_mirror_pair`** (detectors.py): STRICT base/gate-tie +
  diode-connect fingerprint. Fires ('Qref','Qout') on the fixture, None on all 7
  other transistor fixtures (current_source/push_pull/common_source/source_follower/
  level_shifter/mosfet_low_side/diff_pair_mirror). **test_current_mirror.py: 8 pass.**
- **Lever `_apply_current_mirror`** (layer2_templates/current_mirror.py) + wired into
  glue._run_once as opt-in `current_mirror` (default OFF, NOT auto-registered →
  corpus byte-identical, verified on opamp_inverting/signal_bus/current_source).
  Mirrors the pair (Qref flipped so bases face the gap), tucks each feed R above its
  collector. **Clears the LETHAL (wire_through_body 1→0)** and the Qout side renders
  clean, BUT the MIRRORED Qref side keeps 4 HARD (body_overlap/body_over_foreign_pin/
  annotation_over_foreign_body/label_over_annotation): a downstream LEGALIZER reflows
  Rref to rot90 ONTO Qref (Rload on the un-mirrored Qout stays rot0-clean). So the
  lever isn't yet a win (would be guard-rejected) → NOT registered.
- **NEXT (geometry polish):** stop the legalizer reflowing the mirrored side's feed R
  (or place it where the legalizer won't touch it); reach 0-lethal/0-HARD, THEN
  register the lever + record golden. Recognizer is the reusable core; done.

## 2026-07-03  current_mirror  iter:1 — ROOT CAUSE was a false-positive, now CLEAN
Follow-up to the WIP lever. The messy default (1 lethal + 1 HARD) was NOT a
placement gap — it was **`mosfet_low_side_switch` FALSE-POSITIVING** on the mirror
(it matched EACH NPN as a low-side switch: emitter-on-GND + a base → 2 matches,
laying each out badly + reflowing Rref onto Qref). The real fix:
- **`mosfet_low_side_switch.detect` now skips current-mirror legs** (guards on
  `_current_mirror_pair`). BYTE-IDENTICAL on all 7 transistor fixtures
  (mosfet_low_side/gate_drive/high_side, common_source, source_follower,
  level_shifter, current_source) — it only excludes the mirror.
- With that, the **DEFAULT emit of bjt_current_mirror is CLEAN (0,0,0,5)** — a
  correct, readable mirror (Qref/Qout same-Y, Rref/Rload to +5V, bases tied via
  IREF labels). Golden recorded (combo auto-selects `{port_labels}`).
- **current_mirror is DONE / clean.** Fixture + detector (test 8 pass) + the
  false-positive fix + golden. The opt-in `_apply_current_mirror` LEVER (draws the
  compact TRUE mirrored pair) is kept unregistered — it renders idiomatic geometry
  but crowds the multi-way IREF net's labels (+2 label HARD); making it a WIN needs
  the base rail WIRED (suppress IREF per-pin labels), a future polish. Not needed:
  the default already ships clean.
- LESSON: a "bad placement" motif symptom can be an existing recognizer's
  false-positive, not a missing lever — check `iter_primitives` detect first.

## 2026-07-03  back_to_back_fet_switch  — CLEAN default, no lever needed (Tier-B #9)
Second Tier-B, fast. Fixture `back_to_back_fet` (two Q_NMOS common-source, drains
outer VIN/VOUT, gates tied to CTRL via Rpu/Rpd divider, Rload). DEFAULT emit is
CLEAN (0,0,0,7) with NO template false-positives (unlike current_mirror) — a
correct readable switch (gates tied via CTRL labels). Detector
`_back_to_back_fet_pair` (STRICT same-channel + common source/drain + gates-tied;
fires only on the switch, None on 9 others incl the BJT mirror). test 10 pass.
Golden recorded (combo {port_labels}). DONE. No lever needed — default ships clean.

## 2026-07-03  comparator_open_drain_pullup  — recognizer (Tier-B #3), folds into comparators
Third Tier-B. The open-drain OUT + mandatory pull-up is ALREADY present + CLEAN in
the corpus (hysteresis_comparator OUT=[U1.1 open_collector, Rf, Rpu->VCC] emits
0,0,0,4; window_comparator FLAG wired-AND). So per the plan (extend pullup_column,
no new lever) this ships as a RECOGNIZER only:
- Detector `_open_drain_pullup(circuit, parts, catalog)`: a net whose comparator pin
  is OUTPUT-typed (pin_type `open_collector`) + a 2-pin R to a supply rail. GATING ON
  PIN-TYPE is the key — the naive "comparator pin + pull-up to rail" false-positived
  on the THRESHOLD-INPUT divider (research #3 risk 1). Fires [('U1','OUT','Rpu')] on
  hysteresis, wired-AND FLAG on window; [] on op-amps/indicator/mirror. test 6 pass.
- No new fixture/golden (folds into existing clean comparator fixtures). The
  pullup_column-extension lever is unnecessary here (nothing to fix). DONE.
