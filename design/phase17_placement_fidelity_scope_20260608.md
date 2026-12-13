# Scope — why the genuine-part renders don't reflect the datasheet layout, and what it takes to fix

**Trigger.** Session-7's TPS25810 / BQ25622 renders
(`design/renders/phase17_session7/`) pass their *electrical* grades but **do not look
like the datasheet's recommended layout**: companions sit 2–6 mm from their pins at
arbitrary diagonal angles, the boot cap is flung ~19 mm away, the board is huge relative
to the IC, and there is no routed copper. This doc diagnoses **why** (with measured
evidence), states **what "datasheet-faithful" actually means** per part, and scopes
**what is needed** to close the gap — sequenced, with effort/risk and the honest
anti-Goodhart caveat.

> **TL;DR.** Three independent gaps stack up: (1) the **placer cannot meet the datasheet
> proximity budgets** (every companion is *out of budget*, even with hard anchors — a real
> capability gap, not a tuning knob); (2) the **acceptance gate doesn't require meeting
> them** (`beats_baseline` ignores `within_budget` — a metric/Goodhart gap); (3) the board
> is **unrouted** (the datasheet figures are routed — the "loop" the figure shows literally
> doesn't exist yet). Placement fidelity (1)+(2) is the high-leverage, in-reach work;
> routing (3) is the research-grade tail.

---

## 1. Measured evidence (this is not a vibe)

Per-companion achieved distance vs the recipe's datasheet `max_dist_mm`, on the genuine
parts, **soft (default) and hard anchors** (`grade_recipe_compliance`):

| Part | companion | role | budget | soft | hard | within budget? |
|---|---|---|---|---|---|---|
| TPS25810 | C1 | IN1 bulk | ≤2.0 | 5.76 | 3.50 | ❌ |
| TPS25810 | C2 | IN1 bulk | ≤2.0 | 3.24 | 3.31 | ❌ |
| TPS25810 | C3 | OUT | ≤2.0 | 2.67 | 2.56 | ❌ |
| TPS25810 | R1 | REF (between) | ≤1.0 | 1.62 | 1.64 | ❌ |
| TPS25810 | R2 | FAULT pull-up | ≤1.5 | 1.93 | 2.65 | ❌ |
| BQ25622 | C1 | PMID decouple | ≤1.0 | 5.94 | 2.84 | ❌ |
| BQ25622 | C2 | PMID decouple | ≤1.0 | 3.47 | 2.96 | ❌ |
| BQ25622 | C3 | VBUS decouple | ≤1.0 | 3.02 | 2.84 | ❌ |
| BQ25622 | C6 | REGN decouple | ≤1.0 | 2.35 | 2.42 | ❌ |
| BQ25622 | C7 | BAT decouple | ≤1.0 | 2.94 | 2.70 | ❌ |
| BQ25622 | C4/C5 | SYS output | ≤1.5 | 2.89/6.10 | 3.42/3.62 | ❌ |
| BQ25622 | L1 | SW inductor | ≤2.0 | 4.80 | 2.80 | ❌ |
| BQ25622 | C8 | BTST boot (opposite) | — | **18.61** | **18.60** | n/a (never anchored) |

**`companions_within_budget = 0/5` (TPS) and `0/8` (BQ) — soft AND hard.** Other measured
facts: board outline ~**14.7 × 27 mm** for a 2.8 mm IC; part rotations are arbitrary
non-orthogonal angles (L1 79.6°, C1 103.3°, C4 301.2°, C7 280.4°), not clean 0/90 rows.

---

## 2. What "datasheet-faithful" means (the intent we're missing)

**TPS25810 §10.1** (`tests/datasets/tps25810.pdf`): 120 µF bulk **closest to IN1 & GND**
(minimize the bypass-cap↔IN1↔GND loop area); 10 µF near the receptacle; REF resistor
**between REF & REF_RTN, as short as possible, no coupling to switching signals**; REF_RTN
**isolated from the GND plane**; pull-ups **close to their pin**; CC lines length-matched;
thermal pad **via'd to inner GND**.

**BQ25622 §11.1** — an explicitly **ordered** recipe (Figures 11-2/3/4):
1. CPMID1 **then** CPMID2 +terminals **as close as possible** to PMID; cap GND on the
   shortest trace to the GND pin.
2. CSYS1/CSYS2 near SYS; cap GND **via'd down to an all-ground inner layer that returns to
   the GND pin through vias under the IC**.
3. CREGN close to REGN (gate-driver supply); GND via'd down.
4. CVBUS/CBAT close to VBUS/BAT; GND via'd down.
5. Inductor input pin near the SYS-cap +terminal; **SW terminal via'd down to a 2nd inner
   layer with a wide trace back to SW**.
6. **BTST cap on the *opposite* side** of the board, vias to BTST + SW.
7. Separate analog GND plane not required if those parts are placed away from power.
8. **I2C SDA/SCL routed away from SW.**

The common thread: **tight pin-adjacent placement, a specific cap ordering, a hugged
commutation loop, backside boot cap, and routed return vias** — almost none of which the
current placement realizes.

---

## 3. Root causes, categorized

### Category A — the placement engine can't meet datasheet proximity (the real gap)
- **A1. Anchors clear the whole IC *courtyard*, not the pin.** The relative-anchor pass
  (`board_placer._place_relative…`) puts a companion at `IC_centre + û·(ic_reach + gap +
  comp_reach)` — i.e. just past the IC **courtyard** + a 0.5 mm routing gap. On a 2.8 mm
  package the courtyard half-extent alone is ~1.5–2 mm, so the cap centre lands ~2.5–3.5 mm
  out **by construction** — already above a 1 mm budget before the legalizer touches it.
  The datasheet wants the cap pad almost touching the IC pad. *Need:* anchor to the **pin
  escape point**, with the body clearing only the *adjacent pads* (a local clearance), not
  the full courtyard.
- **A2. Multiple caps on one pin aren't stacked/ordered.** CPMID1 *and* CPMID2 both target
  pin 17; the legalizer just separates them (one lands 5.94 mm, the other 3.47 mm). The
  recipe's `order:` is carried but never realized geometrically. *Need:* a **radial stack**
  — innermost `order` nearest the pin, the next collinear just beyond it.
- **A3. `side="opposite"` companions are never placed.** `board_placer.py:565` skips them
  ("backside layer-flip deferred (V1)"), so the BTST boot cap falls to a default grid slot
  ~19 mm away. *Need:* **backside placement** (flip to B.Cu, place under the SW/BTST pins) —
  exactly BQ25622 §11 point 6.
- **A4. Soft anchors let the force-directed legalizer pull caps off-pin.** Default
  `layout_recipes_hard=False` balances the anchor spring against courtyard repulsion +
  wirelength; hard anchors roughly halve the worst error but still miss budget. *Need:* a
  **datasheet placement mode** where critical companions are pinned and the *rest* of the
  board legalizes around them.

### Category B — cosmetics (amplify the "looks wrong" impression)
- **B1. Arbitrary rotations.** `_orient_toward` rotates each cap to face its pin from
  wherever it landed → 79°/103°/301°. With A1–A2 fixed (cap correctly pin-adjacent) the
  natural orientation is 0/90; until then it twists. *Need:* snap to 0/90/180/270 in tidy
  rows once placement is pin-local.
- **B2. Oversized board outline.** The outline is the bbox of the scattered cluster +
  margin → 14.7 × 27 mm. A compact, datasheet-like board needs the cluster tight first
  (A1–A4), then a tighter outline inset.

### Category C — no routing (the biggest *visual* gap)
- **C1.** `build_project` emits an **unrouted** board; the datasheet figures are **routed**
  (the hot loop, the SW inner-layer drop with vias, the GND return under the IC, I2C kept
  off SW). The "loop" the figure is *about* doesn't exist on our render at all. This is the
  freerouting tail (sessions 4-5 / E1 / E3): needs an **obstacle-aware hot-loop router** (or
  partial-pin hybrid) + live Freerouting (jdk25), which the prior work marked research-grade.

### Category D — metric blind spots (the Goodhart gap)
- **D1. The gate ignores absolute proximity.** `compare_grades.beats_baseline =
  inductance_improved and pours_improved`. `within_budget` is **computed and reported but
  not gated** — so a board with **0/8** companions meeting the datasheet distance still
  "passes." The metric rewards *better-than-unconstrained*, not *meets-the-datasheet*.
- **D2. The loop metric is a per-cap sum, not a loop area.** `hot_loop_inductance_nh` =
  Σ(pin→cap + cap→via) mounting-loop inductance per hot-loop cap. It doesn't capture the
  **enclosed commutation-loop area** (the thing §11 Figure 11-1 is about), cap **ordering**,
  inductor-near-SYS-cap, or the return path. A layout can shrink the sum while the real loop
  stays large/ill-formed.
- **D3. Several datasheet points aren't graded at all:** cap ordering (BQ pt 1), inductor
  adjacency to the SYS cap (pt 5), BTST-on-backside (pt 6), REF_RTN-isolated-from-GND
  (TPS), I2C-away-from-SW **as a routed check** (pt 8 — we ship the keepout DRU, but it's
  only exercised by a synthetic stamped track, never a real route).

---

## 4. The anti-Goodhart caveat (important, honest framing)

The project's stated philosophy (CLAUDE.md, the Phase-17 kickoffs) is **deliberately**
"grade the electrical outcome, **not** visual resemblance to the figure" — precisely so a
recipe can't cheat by drawing a pretty picture. So "make it look like the datasheet" is in
*partial* tension with that, and must be approached carefully:

- **Legitimate (do this):** the datasheet `max_dist_mm` budgets, cap ordering, the
  commutation-loop area, and the backside boot cap **are the electrical intent** (loop
  inductance, ESR/ESL, return-path area). Enforcing them is *more* anti-Goodhart, not less
  — it closes the D1 loophole where the gate passes at 0/N.
- **Avoid (don't do this):** grading **pixel/IoU similarity to the datasheet figure** as an
  optimization target. That *is* Goodhart bait. A figure-comparison (e.g. VLM or geometric)
  is acceptable only as a **non-optimized sanity check** that flags gross divergence.

So the fix is "satisfy the datasheet's *electrical* placement constraints (and gate on
them)", which *happens* to also make the render look right — not "optimize for looking
right."

---

## 5. What's needed — tiered work

### Tier 1 — placement fidelity (highest leverage; makes placement datasheet-true)
| # | Work | Touches | Effort | Risk |
|---|---|---|---|---|
| T1a | **Pin-local anchor** — place companion at the pin escape, body clearing adjacent pads only (not the full courtyard); meet ≤1 mm budgets | `board_placer` relative-anchor pass | M | DRC clearance on 0.4 mm-pitch packages (mitigate: clearance-checked nudge, fall back to courtyard-edge if it can't fit clean) |
| T1b | **Radial cap stacking** by `order` (CPMID1 inner, CPMID2 beyond, collinear) | `board_placer` | M | over-tight stack → DRC; cap-to-cap clearance check |
| T1c | **Backside placement** for `side="opposite"` (flip to B.Cu under SW/BTST) | `board_placer:565`, emitter layer field | M–L | needs backside courtyard handling + the boot cap's SW/BTST vias |
| T1d | **Datasheet placement mode** — pin hot-loop-critical companions hard, legalize the rest around them | `build_project`/compiler flag | S | interacts with T1a |

### Tier 2 — metric honesty (close the Goodhart gap; cheap, high value)
| # | Work | Touches | Effort | Risk |
|---|---|---|---|---|
| T2a | **Gate on proximity** — add `within_budget` (or a target fraction) to `beats_baseline`, or a separate `meets_datasheet_proximity` acceptance | `grader.compare_grades` | S | will turn current "passing" recipes red until Tier 1 lands — *that's the point*; stage behind a flag |
| T2b | **Commutation-loop-area metric** — enclosed loop of the hot-loop pins + their caps + return, not the per-cap sum | `grader` (+ a small geometry helper) | M | defining the loop polygon route-free is approximate; document assumptions |
| T2c | **Grade the ungraded datasheet points** — cap ordering, inductor↔SYS-cap adjacency, BTST-backside, REF_RTN isolation | `grader` | M | per-point, additive |

### Tier 3 — cosmetics (do after Tier 1; mostly falls out of it)
| # | Work | Touches | Effort | Risk |
|---|---|---|---|---|
| T3a | Snap companion rotations to 0/90/180/270 in tidy rows | `board_placer` orientation | S | only sane once T1a places caps pin-local |
| T3b | Tighten board outline to the placed cluster | emitter outline | S | low |

### Tier 4 — routing (the biggest *visual* gap; research-grade)
| # | Work | Touches | Effort | Risk |
|---|---|---|---|---|
| T4a | **Route the board** so the render shows the hot loop / SW inner-layer drop / GND return / I2C-off-SW | freerouting tail, E1 hot-loop mini-router | **L (research)** | the E1/E3 blocker — obstacle-aware hot-loop router or partial-pin hybrid + live FR jdk25; prior sessions left this open |

---

## 6. Recommendation & sequencing

1. **Tier 2a first (1–2 h).** Make the gap *visible and gated*: add proximity to the
   acceptance (behind a flag so current tests don't break). This converts "looks wrong" into
   a measured, regressible signal and prevents future recipes from passing at 0/N.
2. **Tier 1a + 1b + 1d (the core).** Pin-local anchoring + cap stacking + a datasheet
   placement mode — this is what actually pulls the renders toward the figures and flips
   T2a green. Validate on TPS25810 (simpler) then BQ25622.
3. **Tier 1c (backside boot).** Self-contained; lands BQ25622 §11 pt 6 and removes the
   19 mm outlier.
4. **Tier 3 cosmetics** — fall out of Tier 1; quick polish + re-render for evidence.
5. **Tier 2b/2c** — deepen the metric so it rewards the *arrangement*, not just proximity.
6. **Tier 4 routing** — schedule separately; it's the research-grade tail (and the only
   thing that makes the render truly resemble the *routed* figure). Don't block 1–3 on it.

**Acceptance per tier:** T2a — `meets_datasheet_proximity` reports `k/N` and the gate uses
it. T1 — `within_budget` goes from `0/N` to `≥⌈0.8N⌉` on both genuine parts, DRC-clean,
re-rendered. T1c — BTST cap on B.Cu under SW/BTST with vias. T4 — a routed board whose hot
loop + SW inner-layer drop + I2C-off-SW match the figure, DRC-clean.

## 7. Honest scope boundary
Tiers 1–3 are **in-reach** and make the *placement* datasheet-faithful + gated (the right
fix for "the renders don't reflect the datasheet"). Tier 4 (routing) is what makes the
render visually match a *routed* figure and is **research-grade** (the standing E1/E3
freerouting blocker). None of this should chase figure pixel-similarity as an optimization
target (§4). Evidence/oracles: `scratch/{tps25810_genuine_oracle_20260607,
bq25622_genuine_oracle_20260608,bq25622_grades_20260608}.py`; the 0/N budget numbers above
are reproducible from `grade_recipe_compliance` on the session-7 specs.
