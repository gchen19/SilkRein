# Rescope: no-gold placement + routing — session close + next-session backlog

**Date:** 2026-06-24 · **Branch:** pcb-pipeline-dev (14 commits, UNPUSHED)
**Context:** drove the datasheet pipeline on the 10 NO-GOLD parts (place → route →
render), reviewed renders, fixed what was tractable. This doc closes the session and
prioritizes the backlog for the review/rescope.

## Done this session (commit → what)

| commit | what |
|---|---|
| `5636c6e` | switcher considerations calibration (corpus 3→6) — all 6 golds in the rule gate |
| `ea7c0ac` | intent test relaxed to on-par (converged builds) |
| `0f2d67d` | **gold-free gate** — STAGE2 = scramble discrimination, not "rank the hand gold"; gold demoted to dev oracle. Runtime confirmed gold-free |
| `24b1a72` | **seed-robust best-of-N** (`place_best_by_rules`); placer refine is stochastic, select best by the rules |
| `3737007` | no-gold placement + wiring gallery scripts |
| `063d1c9`,`ab60c16` | real lt7826 (LFCSP-19) + tps546c23 (LQFN-40) footprints from datasheets, flagged TEMPLATE |
| `9c50b7a` | build: GND stitch/return vias gated on a real pour; opt-in signal-width taxonomy |
| `ad1cbf8` | placer: tuck stranded divider resistors at their pin (lt3045 0.94→0.97) |
| `abea102` | scope doc: auto back-side placement for density |
| `6df1ff8` | placer: pin-tight tuck for bare decap/inductor companions (tlv70033 0.74→0.80) |
| `3fc4edf` | placer: discrete half-bridge recognizer → tight commutation-loop placement (tps59124) |

All gold-corpus placements byte-identical throughout (test_placement_suite +
test_layout_considerations + test_corpus_pipeline green at every step).

## THE cross-cutting finding (the meta-lesson for rescope)

**Placement quality and routing completeness are separate axes — and BOTH the
intent rubric AND the generic autorouter under-value electrically-correct tight
layouts.**

- The **intent rubric saturates**: max38641 scores 0.980 yet the inductor sits a cap
  away from SW and the FB divider isn't tucked — `loop=1.0` stops discriminating, so
  "high score" ≠ "good layout." It also can't *credit* a non-decoupling loop at all
  (the FET commutation loop is N/A), so the half-bridge win is invisible to it.
- The **generic router under-values tight loops**: tps59124's electrically-correct tight
  commutation loop *regresses* Freerouting completion (11→12-13) because the area-blind
  router sees only local congestion. Electrical optimum ≠ what FR rewards.

Until the metric and the router both value tightness, "optimize placement" is judged by
eyeball, not by score. **Closing this gap is the highest-leverage next-session item.**

## Backlog (prioritized)

### P0 — placement-quality metric gap
**(a) COMPACTNESS term — DONE.** The saturation was broader than the loop alone: the
loop, proximity, AND isolation terms all ramp to full credit at the datasheet *budget*,
so any in-budget layout read ~1.0 and the metric couldn't rank "good enough" below "as
tight as physically possible" (max38641 0.980 with the inductor a cap off SW). Fix: a new
`compactness` check (`score_datasheet_intent` §2b, weight 1.5) grades the SAME companions
against their irreducible courtyard ESCAPE FLOOR instead of the budget — so credit keeps
climbing as parts tuck tighter and only saturates at physical contact (the gradient an
optimiser needs). Geometry-derived (no gold constant); keeps the legitimate chain/keepout
outward offsets so a deliberately-spread part isn't punished. Mirrored into the in-memory
placer objective (`intent_objective.py` `compacts` term, same weight/floor) so the placer
climbs what the metric grades. Verified: max38641 best-seed 0.980→0.970, loosened copies
fall monotonically (+1mm 0.886 / +2mm 0.840 / +4mm 0.762); corpus-wide compactness now
spans 0.567 (tlv70033, loose) … 0.971 (lt3045, divider tucked), matching the eyeball.
Tests: `test_compactness_check_emitted_and_floor_relative`,
`test_compactness_discriminates_tight_from_loose`, `test_objective_mirrors_compactness_term`;
all gold/considerations/placement/corpus suites stay green (considerations grader untouched,
default builds byte-identical — the objective is opt-in via `place_intent`).

NOTE: the placer doesn't yet *act* on the new gradient for cascade-pinned parts
(max38641 `place_intent` on/off identical — the binder columns the companions and refine
has little freedom; the objective docstring already flagged this). The metric/objective now
point the right way; giving refine the freedom to use it is the downstream "optimize
placement" work.

**(b) commutation-loop credit — STILL OPEN** (couples to the external-FET P0 below): a
`path_short`/commutation consideration over the FET-loop nets, not just the IC-pin
decoupling quad. Touches `tps59124.json` + per-part considerations.

### P0 — external-FET follow-through (built this session, needs finishing)
`half_bridge.py` recognizes the half-bridge and places the loop tight, but:
1. add a commutation `layout_consideration` to `tps59124.json` so the loop is SCORED
   (couples to P0-metric above);
2. **routing regresses** — needs gate-drive/SW **trace priority / net-class steering** so
   the tight loop routes (the placement↔router divergence);
3. gate-drive priority, 2nd-rail loop balance, and Cin-shared-across-rails are captured
   in the recognizer data (`drvh_pin`/`drvl_pin`/`pgnd_net`) but not yet acted on.
Tuning consts `_HB_PAIR_GAP_MM`/`_HB_COMPANION_STANDOFF_MM` in board_placer.py.

### P1 — wide-power-net / paralleled-pin routing
lt3045's VIN spans 3 IC pads (1/2/3) + GND return → 5 unrouted; a multi-pin power-net
completeness problem the router doesn't close. Affects any part with paralleled power
pins. Likely a fanout/escape + net-class issue (see the freerouting skill's inner-link
notes).

### P1 — multi-rail per-rail binder
tps65263/adp5052: the shared PVIN means all input caps bind to one net → can't be
assigned per-rail → blocks per-rail clustering (the tps65263 "compact but wrong intent").
Binder needs to split a shared rail's caps by proximity/pin.

### P1 — auto back-side relocation for density (already scoped)
`design/auto_backside_density_scope_2026-06-23.md` — eligibility classifier + N-via
preservation rule + flag-gated post-pass. Frees top-side congestion on the multi-rail
boards (the routing-completeness lever after per-rail clustering).

### P2 — fuller trace-width taxonomy
Control vs high-impedance/sensitive split needs a recipe role→class hint
(`_net_taxonomy.FULLER_TAXONOMY_NOTE`). Today: power-vs-thin only (opt-in).

### P2 — footprint template → real (data)
VLM-derived footprints (lt7826, tps546c23) are TEMPLATES, not DRC-clean — tps546c23 pad
spacing fails clearance DRC, lt7826 doesn't match exactly. Refine pad geometry against the
land-pattern table or swap in vendor/KiCad library footprints. **General rule: VLM
footprint = topology-faithful starting point, must pass DRC before fab.**

**SOT-23 / SC-70 land patterns FIXED (2026-06-24).** The generic catalog `_sot23_pads`
laid pins in a 3+2 two-ROW arrangement that put the right-column pins (4/5) on the wrong
physical sides — an LDO's OUT ended up beside its NC instead of opposite its IN — and
oversized the courtyard. Rewrote it to the real two-COLUMN KiCad `Package_TO_SOT_SMD`
geometry (CCW numbering: down the left, up the right). Also: **tlv70033's package variant
was wrong** — it is the SC-70-5 (TI DCK = SOT-353) on solar_charger, not SOT-23-5 (DDC);
added a real `SOT-353_SC-70-5` catalog entry (0.65 mm pitch) + repointed the spec. Same
logical pinout (IN1/GND2/EN3/NC4/OUT5). Note: the hand `good_placement.kicad_pcb` for
tlv70033 still carries the old SOT-23-sized U1 pads — re-author it to SC-70-5 if it gets
wired into a scoring gate. (Also: the SOT-23-5/-6 fix benefits tps59124/mt3608/mcp73831/
regulator_with_fb_and_indicator, all now on the correct land pattern.)

## Current no-gold gallery state (renders/pcb/2026-06-23/{nogold-generalization,nogold-wiring})

| tier | parts | placement | routing |
|---|---|---|---|
| clean | tlv70033, tps22917, lt7826, max38641*, lt3045 | tucked, good | 0–5 unrouted |
| congested | tps59124, adp5052, tps65263, tps546c23 | half-bridge loops now tight (tps59124); rails still crowd | 11–17 unrouted |

*max38641 scores 0.980 but is visually loose — the P0 metric gap.

### P0 — max38641 routing completeness (NEXT-SESSION EXERCISE)
Placement is now good (intent 0.970, compactness 0.928 after the metric fix) but the board
**still does not route to a fully-connected state** — max38641 leaves unrouted items even on
this clean, low-part-count buck. It is the smallest, cleanest reproduction of the
placement↔routing divergence, so it is the right unit exercise to drive the routing-
completeness work before tackling the congested multi-rail boards.

Next-session scope:
1. **Diagnose what's left unrouted** — `scripts/render_nogold_wiring.py` then read the DRC
   delta: is it the GND return (the gnd_stitch-via-vs-no-pour interaction the memory notes —
   place stamps GND stitch vias targeting a plane a 2-layer build doesn't pour, so FR leaves
   them dangling; STRIP gnd_stitch + pours → clean trace route worked for tlv70033/lt3045),
   the SW/VOUT power nets, or a fanout/escape gap on the 6-pin uDFN.
2. **Apply the matching lever** — pour the GND plane (so the stitch vias land) OR strip the
   stitch+pour and route GND as traces; steer SW/VOUT trace priority/net-class if the power
   nets are what's left.
3. **Bar:** max38641 routes to 0 unrouted, then lock it as the routing-completeness regression
   anchor before generalising to the congested tier.
This is the concrete first step of "External-FET routing" / "make the tight loop route" — do
it on max38641 first (simplest), then the FET commutation loop (tps59124), then multi-rail.

## Suggested next-session focus
1. ~~**P0 metric gap** (compactness term)~~ — **DONE** (compactness check + objective mirror).
   Remaining metric work: commutation-loop credit (P0(b), couples to external-FET).
2. **max38641 routing completeness** (above) — the smallest reproduction of the
   placement↔routing divergence; route it to 0 unrouted first.
3. **External-FET routing** (trace priority / net-class steering) — make the tight loop route.
4. Then **per-rail binder + backside relocation** together — the multi-rail congestion combo.
