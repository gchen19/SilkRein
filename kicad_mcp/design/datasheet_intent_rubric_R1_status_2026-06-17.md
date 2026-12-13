# R1 status — `score_datasheet_intent` shipped (placement tier) + findings

## ✅ bq25622 — CLOSED (2026-06-17). Final scorecard: build matches/beats the gold

The pipeline-built bq25622 (datasheet → recipe → rubric → place + datasheet pour
flow) now equals or exceeds the hand-authored gold on **every** rubric tier:

| | BUILD (place+pour) | GOLD (hand) |
|---|---|---|
| placement_score | **0.874** | 0.859 |
| copper_score | **1.000** | 1.000 |
| aggregate | **0.940** | 0.933 |
| DRC errors | 0 | — |
| BTST boot cap | B.Cu (backside ✓) | B.Cu |

Conductor sizing realised via pours (pour-aware check), SW inner-layer + vias
stamped, boot cap on the back by default — the datasheet's own strategy. Commits
`e5a9792` (conductor archetype) · `05c43e1` (SW via stamp) · `7187524` (pour-aware
conductor + format-robust copper parser → gold readable as full ground truth) ·
`829e282` (backside boot-cap default), all pushed.

**Documented follow-ons (deferred, NOT blocking the close):**
- **Backside BTST via** — stamp the via that connects the now-backside boot cap to
  the front BTST pin (the gold has it) so C8 fully routes on tight configs; the
  6-layer routing-stress test is pinned to front-C8 until then. The datasheet pour
  flow already routes backside at floor-one.
- **Silk declutter (GH SR-67)** — ref/value pile-ups in the render are a silk pass,
  board-wide, not a placement/copper defect.
- Plus the rubric research items below (first-principles loop-area τ, sim-backed
  checks, PDF auto-extraction).

Next: prove the approach generalises on a part with **no gold reference** (ADP5052).

---

**Written 2026-06-17.** Implements slices **R1 + R2(lite) + R3(touch)** of
`datasheet_rubric_placement_kickoff_2026-06-17.md`. The unified
`score_datasheet_intent(pcb, bound, circuit)` now exists and grades a layout by
**compliance with the datasheet's written guidelines**, per-item, pose-robust —
the gap the kickoff named as "step 2."

## Decisions taken (kickoff §"Decisions to make first")
Followed the kickoff's recommendations, all four:
1. **Rubric source = recipe** (the compiled datasheet artifact), not raw PDF.
2. **Success criterion = discrimination** (gold > scrambled) first.
3. **Augment**, not replace — the rubric is a grader; the recipe still seeds.
4. **bq25622 first**, then generalised to tps61235 + tps25810.

### New decision (forced by the data): a two-tier rubric
The hand-authored GOOD boards are **placement-only** — bq25622 has 14 zones +
93 segments but **0 vias**; the kickoff's "ready ground truth" boards carry
poses, not via stitching. So the rubric splits:

- **placement tier** — loop area, proximity, side-of-IC, isolation,
  opposite-side. Scorable from poses alone; this is the subject of
  *component-placement* scoring and is what the gold boards validate. Every
  metric is a function of *relative* pad positions → invariant to the Edge.Cuts
  outline and to a global board translation.
- **copper tier** — inner-layer assignment + via stitching. Needs a
  routed/poured board; marked `applicable=False` (N/A) when the board has no
  vias/zones, so a placement-only gold board is **not** failed for copper it
  never carried. Reported as a separate aggregate.

The headline `placement_score` is the placement-tier weighted aggregate; the
DoD discrimination gates on it.

## What shipped
- `kicad_mcp/authoring/recipes/datasheet_intent.py` — `score_datasheet_intent`
  + `IntentCheck` / `DatasheetIntentScore` / `IntentThresholds`. Exported from
  `recipes/__init__`.
- The rubric is **assembled from the bound recipe** (companions+budgets,
  hot_loop, keepout, wide_nets) — no new per-part code; reuses grader
  primitives (`_loop_area_mm2`, `_proximity_floor`, `grade_side_fidelity`,
  via/zone parsers). Each check returns a [0,1] **margin** (a ramp, not a step,
  so it is a usable gradient for the R4 optimiser) + the raw measured quantity
  + a datasheet quote.
- `_investigate_datasheet_intent_2026-06-17.py` — the validation harness (A/B/C
  below). Ad-hoc, not a committed test yet (see "before promoting").

## DoD evidence (bq25622 gold board)
- **(A) per-item legibility** — 5 placement checks, each `margin` + `measured` +
  τ + datasheet quote; 2 copper checks reported N/A.
- **(B) pose-insensitivity** — `placement_score` **identical to 16 digits**
  under (i) ballooning the Edge.Cuts outline and (ii) translating the whole
  board (+37,−22). Outline- and translation-invariant by construction.
- **(C) discrimination** — gold **0.785** > scrambled **0.192** (companions
  flung 18 mm off their pins). Generalises with zero per-part code:
  tps25810 **0.869**, bq25622 **0.785**, tps61235 **0.632** — all ≫ scrambled.

## Findings the rubric surfaced (the honest part)
1. **Proximity τ is miscalibrated** (the §6.1 τ problem, mechanically surfaced).
   The recipe `max_dist_mm` budgets (1–2 mm) are tighter than the gold board's
   *achieved* pin→cap distances (1.9–6.7 mm). Folding in the existing
   `_proximity_floor` (a cap can't beat its package courtyard floor) lifted the
   gold's proximity margin 0.17→0.48. The residual gold "misses" are mostly
   **defensible tradeoffs**: the PMID *bulk* cap + the inductor sit deliberately
   farther, and R1/R2 (I2C pull-ups) trade proximity for the **isolation**
   guideline — a real tension the rubric exposes but cannot yet adjudicate.
   → R5: calibrate proximity τ per-role (decouple vs bulk vs inductor vs
   isolated pull-up) from the gold floors.
2. **Side-map vs gold disagreement** — the gold board's SYS caps C4/C5 read
   S/SE, not the hand-read golden "E" (side margin 0.81). Either the hand-read
   `GOLDEN_BQ` map is slightly off for SYS or the author placed SYS more south.
   Worth re-reading Fig 11-2 against the gold pose.
3. **Isolation is a placement proxy** — pad↔pad SW↔I2C distance, not routed
   clearance (1.35 mm on the gold, margin 0.48). The faithful check needs the
   route (copper tier / route grader).

## Before promoting to a committed test
- The scrambled fixture in the investigate script uses `hash(ref)` → **not
  deterministic** across `PYTHONHASHSEED`. A committed discrimination test must
  use a fixed angle map (or the `test_placement_suite` synthetic-bad
  generators, which the kickoff's R2 names).
- Thresholds in `IntentThresholds` are documented placeholders, **not**
  calibrated; the loop-area band (good=15, bad=60 mm²) and isolation band
  (good=2.5, bad=0.3 mm) want R5 honest-floor calibration before they gate.

## R4 — resolver optimises the rubric (wired, reviewable)
`board_placer` now accepts `refine_objective="intent"` + an `intent_plan`
(`pcb/intent_objective.py`: `build_intent_plan(bound, circuit)` →
`IntentPlan`; `intent_cost = 1 − placement_score` over candidate world pads).
The refine hill-climb minimises the rubric under the **same HARD lex tiers**, so
the courtyard-overlap tier enforces the physical proximity floor for free — the
objective only needs "closer/smaller is better." Default path
(`"hpwl"`/`"routability"`) is **byte-unchanged** (additive field + one `elif`);
solar_charger regression + side_fidelity floors green (24 passed).

**bq25622 review (`_investigate_r4_intent_objective_2026-06-17.py`, boards under
`renders/r4-intent-2026-06-17/`):**

| board | placement | loop | prox | side | iso |
|---|---|---|---|---|---|
| seed (recipe, no refine) | 0.681 | 1.00 | 0.51 | 0.81 | 0.48 |
| hpwl refine | 0.663 | 1.00 | 0.68 | **0.56** | 0.48 |
| **intent refine** | **0.723** | 1.00 | 0.64 | **0.88** | 0.48 |
| gold (hand) | 0.785 | 1.00 | 0.48 | 0.81 | 0.48 |

The intent objective beats both seed and HPWL and approaches the gold. The
decisive axis is **side-of-IC**: HPWL *degrades* it (0.81→0.56 — wirelength
pulls caps off their figure sides), intent *improves* it (0.81→0.88). This is the
EXP-D insight made actionable — optimising the rubric fixes exactly what HPWL is
blind to. Built boards also activate the **copper tier** (SW inner pour landed),
since `build_project` emits pours; the gold (0-via) shows copper N/A.

Caveats for promotion: the side-margin gain rests on the (hand-read) GOLDEN_BQ
map; `IntentThresholds` bands are uncalibrated; the demo doesn't pass
`backside_opposite` so the built boards miss the opposite-side BTST (a fixture
flag, not the objective). Combining `"intent"` with `"routability"` (route-safe
+ intent) is unexplored.

### Refine overlap-growth bug — found in review, fixed
User review of the intent board caught **C5 (1206) overlapping C4 (0805)** — a
real DRC short (kicad-cli: `shorting_items` SYS↔GND + `solder_mask_bridge` +
`clearance`). Root cause was **general, not intent-specific**: the refine
acceptance gated on `len(courtyard_overlaps)` (a *pair count*) + the cross-net
pad-gap floor. C4/C5 are **same-net (SYS)** — the gap floor ignores same-net
pairs — and the seed already had a 0.36 mm² courtyard graze (counted as 1 pair,
DRC-clean). So a rotation move (both objectives rotated them to 90°/270°) grew
the graze to **4.28 mm²** without raising the pair count → the lex tier never
rejected it. HPWL refine hit it *worse* (4 DRC violations vs intent's 3); the
seed was clean.

Fix (`board_placer.py`): `_total_courtyard_overlap_area` + a refine-acceptance
ceiling at the seed's total overlap area (sibling to the `gap_floor` guard) — a
move can never make courtyard overlap worse than the seed. After: C4∩C5 = 0.0
mm², the short + mask-bridge + clearance violations gone on both objectives
(only a pre-existing `silk_overlap` ref-text graze + unrouted `via_dangling`
remain, both present on the clean seed too). Byte-stable: 72 placer/genuine/
suite tests + 46 placer-core + 24 regression/side-fidelity all pass (the guard
only *adds* a rejection, so clean boards are unaffected). Honest score impact:
intent 0.723→0.706, hpwl 0.663→0.674 — the prior intent edge was partly the
overlap "cheat"; intent still wins legitimately (side 0.88 vs 0.69).

## R5 (v1) — net-structural proximity calibration (the DRC/spacing point)
User flagged the proximity τ as likely a DRC/spacing-rule mismatch. Probing the
3 gold boards confirmed it cold: **almost every companion exceeds its recipe
`max_dist_mm`** — and the excess is *structural*, not noise:
- **package floor** — the nearest cap on a net hugs its pin at the courtyard
  floor (`_proximity_floor`, the DRC-clean achievable spacing), which the budget
  (1.0 mm) ignores (PMID C1 1.95, VBUS C3 1.88);
- **net chaining** — the 2nd/3rd cap on a net chains outward (PMID C1→C2 4.0;
  VOUT C2→C3→C4 = 1.58→3.48→5.33);
- **isolation trade-off** — I2C pull-ups are pulled off their pins on purpose to
  satisfy the SW↔I2C keepout (bq R1/R2 = 4.4/6.7 mm).

A per-role corpus-max τ would be far too loose (decouple max 4.79 mm passes bad
boards). So the proximity check now grades a **net-structural target**: per net,
nearest cap vs its package floor; rank-r extra caps add `r·prox_chain_step_mm`;
keepout victims get `+prox_isolation_relax_mm`. All three are datasheet-justified,
not arbitrary loosening, and grounded in real (courtyard/DRC) geometry.

Effect (bq25622): the systematic false-misses clear — gold proximity margin
**0.48 → 0.74**, placement_score **0.785 → 0.843**. The *residual* misses are
real gold looseness (REGN decoupler 4.0 mm from its pin, the inductor at 6.1,
R2 still far past the iso-relax) — the rubric correctly flags an imperfect human
placement rather than rubber-stamping it. R4 with the calibration: intent
**0.782** > hpwl 0.730 > seed 0.749 (proximity margins 0.91/0.86/0.82), still
DRC-clean, side still the decider (0.88 vs 0.69). Discrimination intact: gold
0.843 > scrambled 0.417.

### R5 (v2) — the conditional-guideline predicate engine
The design's §6.2 hard part ("X required UNLESS Y"). New `schema.Conditional`
(+ `LayoutRecipe.conditional`): the one antecedent kind modelled is **placement
separation** — the `requirement` is N/A when every part on an `away_roles` net
sits ≥ `min_clearance_mm` from every part on a `from_roles` net. The scorer reads
`bound.recipe.conditional` (no binder plumbing — uses the resolved `net_for_role`)
and emits a placement-tier `conditional` check.

bq25622 §11.1 pt7 ("a separate analog-GND plane is not required *if* the analog
components are placed away from the power components"): bound with
`away_roles=[SDA,SCL]`, `from_roles=[PMID,VBUS,BAT]` (the power-STAGE caps — SYS is
deliberately excluded, since the I2C↔inductor proximity is §11.1 pt8's *keepout*
concern, a different guideline). On the gold the I2C pull-ups sit **5.78 mm** from
the nearest power cap (≥ 2 mm) → antecedent holds → **N/A by exemption**, so the
rubric confirms (not faults) the design's deliberate omission of the split. Tests
exercise BOTH branches (raise the bar to 9 mm → requirement flips to ACTIVE),
proving it's a real evaluation. Finding en route: a naive `from_roles` incl. SYS
caught R1↔L1 at 1.15 mm and false-flagged the requirement — the fix (scope to the
power-stage caps) is faithful to the two distinct guidelines, not threshold tuning.

Still deferred (genuinely research-grade): first-principles loop-area floor; other
conditional antecedent kinds (only placement-separation is modelled); and the
in-memory placer objective keeps the simpler "closer is better" (the HARD overlap
tier stops it at the floor anyway) — fine for a search gradient.

## Intent + routability (route-safe AND datasheet-faithful)
The intent refine is already route-*safe* — the gap-floor + overlap-area
acceptance guards forbid a move that compresses a cross-net channel or grows a
courtyard overlap past the seed. To make it route-*seeking*, `board_placer` gains
`intent_w_route`: the intent objective adds `intent_w_route · escape_deficit`
(the slice-1-validated saturating routability term — only spreads crowded pads,
never the whole board). `0` ⇒ pure intent (byte-identical); placer regression +
side-fidelity green (59 passed).

bq25622 tradeoff curve (placement_score vs escape_deficit, lower deficit = less
pad crowding):

| `intent_w_route` | placement | escape_deficit |
|---|---|---|
| 0.0 (pure intent) | 0.782 | 9.18 |
| **0.1** | **0.744** | **5.16** |
| 0.5 | 0.580 | 1.54 |
| 1.0 | 0.580 | 1.54 (saturated) |

`w_route=0.1` is the sweet spot: a small intent cost buys a 44 % drop in
crowding. The boards stay DRC-clean (the overlap guard is objective-independent).
**Caveat:** escape_deficit is a *correlation-validated proxy* (ρ≈−0.56), not a
route — real Freerouting/KRT confirmation that the spread actually lowers
unconnected count is the follow-on (the boards here are unrouted build outputs).

## R2 test — SHIPPED
`tests/test_datasheet_intent.py` (6 tests, deterministic): pose-insensitivity
(outline balloon + whole-board translation → bit-identical placement score),
discrimination (gold > scrambled by >0.2, **fixed** per-ref scatter — no
PYTHONHASHSEED dependence), the two-tier N/A behaviour, the ramp units, the R5
net-structural relax, and tps25810 generalisation. Closes the kickoff R2.

## Routing confirmation + KRT reevaluation (the modified KRT)
`_investigate_route_confirm_2026-06-17.py` — a 2×2 (pure intent w=0 / intent+route
w=0.1) × (old KRT / modified KRT) `diagnose_routability` matrix on bq25622. Both
honest, both slightly negative *on this board*:

- **intent_w_route does NOT change the real route here** — all four cells route
  8/10 nets (2 failed: SCL, and SYS at the inductor L1.2). The escape_deficit
  proxy dropped 9.18→5.16, but the 2 residual failures are **structural**
  (blocker `unknown`, not congestion) — the S1 package-bound floor-1 residue, not
  pad crowding — so spreading crowded pads can't fix them. The combo's value is
  latent: it would matter on a crowding-limited board, not this mostly-poured
  4-layer charger.
- **Modified KRT == old KRT on bq25622** — identical 6 placement-bound / 8 failed,
  same nets, at the 0.20 probe (the S3 ratchet still holds with both). The
  modified KRT's gains (fine-pitch dogbone fanout, kit 121→184) target the dense
  825-pad "kit" stress fixture, not this board.
- **Actionable config finding:** the backend's *default* KRT install
  (`~/.local/opt/KiCadRoutingTools`, `9cb019b`) is **stale** vs the in-repo
  submodule (`references/KiCadRoutingTools`, `597d424` — the modified KRT). So
  kicad_mcp's routability gating currently runs the OLD router unless
  `KICAD_ROUTING_TOOLS_DIR` points at the submodule. Worth either refreshing the
  install or defaulting the backend to the submodule. (Re-confirming the kit
  121→184 through our `diagnose_routability` wrapper failed with rc=1 — a
  wrapper/fixture mismatch on KRT's own stress board; that result lives in KRT's
  `test_kit_route.py`.)

## KRT default → submodule (done)
`_find_krt_dir` now prefers the in-repo submodule (`references/KiCadRoutingTools`,
`597d424`, the co-developed fork) when it is present + built, falling back to the
`~/.local/opt` install; `KICAD_ROUTING_TOOLS_DIR` still overrides. Routability
gating now runs the modified KRT by default. S3 floor + 35 routability tests green
(bq routes identically under both, so no ratchet move).

## intent_w_route real-route benefit — CONFIRMED on a congestion-limited board
The datasheet corpus can't show it (too small / mostly-poured / structural
failures: bq25622 2 structural, tps61235 1 structural, tps25810 100% routed — all
flat across `w_route`). So I gave a genuinely congestion-limited board a recipe:
`recipes/library/mcu_decoupling_congestion.json` binds the `dense_corpus/
mcu_with_12_decouplers` fixture (QFN-32 MCU, 12 bypass caps on +3V3, 4 IO
pull-ups) — good peripheral pin escape, so failures are CROWDING not structural;
GND poured (B.Cu), +3V3 + IO routed as tracks (`_investigate_mcu_congestion_2026-06-17.py`).

At **15×15 mm** (the congestion regime — 18×18 has room → no congestion, 13×13 is
too tight to matter), routed/failed vs `w_route`:

| `w_route` | 0.0 | 0.1 | 0.2 | 0.3 | 0.4 | 0.6 |
|---|---|---|---|---|---|---|
| routed/failed | 3/3 | 2/4 | **4/2** | **4/2** | **4/2** | **4/2** |

So `w_route ≥ 0.2` **deterministically** lowers the real unconnected count
(3 failed → 2, routed 3 → 4; w=0.4 bit-identical across re-runs). The win is
real but modest (1 net) and needs enough weight to clear the w=0.1 basin dip;
it appears only in the congestion regime, exactly as theory predicts (the
gap-floor guard already handles the worst-case channel, so `w_route` only earns
its keep when aggregate crowding is the binding constraint). Honest scope: the
escape_deficit proxy here is partly saturated by the QFN's own 0.5 mm pin pitch,
so the real-route count — not the proxy — is the verdict, and it improves.

**Net:** the route-SAFETY guards (gap floor + overlap ceiling) deliver routable
intent placement on every board; the route-SEEKING term additionally cuts real
unconnected nets on congestion-limited boards (`w_route≈0.3` a safe setting).

## R3 — copper tier on a routed board + the SW-inner over-reach (SHIPPED)
Two parts, both done:
- **Copper tier activates on a poured board.** The placement-only gold boards
  report it N/A; a `build_project` board carries the recipe's pours, so
  `has_copper=True` and the layer/via checks score real margins. bq25622 built:
  SW inner-layer assignment **poured on In2.Cu → margin 1.0** (the SW inner-drop
  via check honestly reads 0 — the build doesn't stamp SW drop vias even with
  `inner_links=True`; a known WQFN-HR stamping gap, reported as a miss not hidden).
- **Provenance audit surfaces the tps61235 SW-inner over-reach.** New
  `WideNet.text_source` (the verbatim datasheet TEXT quote). An `inner_layer`
  claim with no `text_source` is figure-only → the rubric flags it `[OVR]` and
  **excludes it from the score** (`over_reach=True`, `applicable=False`). bq25622's
  SW-inner carries §11.1 pt5 → graded; **tps61235's 4-layer SW-inner has no text
  source → flagged over-reach** (the figure-generalisation the scoping doc Slice 5
  named); the corrected `tps61235_2layer` recipe drops `inner_layer` entirely (the
  control). Realises `layout_considerations_from_datasheet_text` as a mechanical
  check.

Tests: 3 added to `test_datasheet_intent.py` (bq text-backed, tps61235 4L
over-reach, 2L control); 9 total green. Regression: 36 genuine-build + 58
recipe/grader/side-fidelity green (the `text_source` field is additive). Demo:
`_investigate_r3_copper_tier_2026-06-17.py`.

## Session cont. (2026-06-17 PM) — conductor-sizing archetype + SW-via stamping fix
Two of the kickoff's "Remaining (next session)" items, run as parallel slices.

### Conductor-sizing archetype — the 8th/last archetype (SHIPPED)
The design's archetype set was 7/8 implemented; **conductor sizing** ("wide +
short power traces ≥ load current", design §3/§4) was the gap. Now shipped as a
**copper-tier** check with a **first-principles τ** — the only one of the rubric's
thresholds that derives cleanly from physics rather than a gold floor:

- `WideNet.current_a` (schema) — the datasheet-stated load current per net,
  sourced from the **electricals TEXT** (provenance discipline). The check derives
  the *required* width via the existing IPC-2221 inverse `trace_min_width_mm(I)`
  (`analysis/pdn.py`) and grades the board's **narrowest stamped segment** on the
  net against it (`_parse_segment_widths_by_net` in `grader.py`, net-format-agnostic).
- N/A (`applicable=False`) when the board has no copper **or** the net carries no
  routed segment — mirrors the via-stitch N/A so a placement-only GOOD board is
  never failed. `external` layer-class chosen per the narrowest segment's layer
  (the inner IPC curve demands a wider trace).
- **bq25622 bound** (SLUSEG2D Recommended Operating Conditions): VBUS/PMID **3.2 A**
  (input current `IVBUS`), SW/BAT **3.5 A** (`ISW` / fast-charge). **SYS left
  unbound** — no single rated number (application/DPM-dependent) → under-claim, not
  invent. No "≥2× current" guideline exists in BQ §11, so currents bound directly
  (no 2× fold-in); IPC default ΔT=10 °C / 1 oz external. Required widths: 3.2 A →
  **1.49 mm**, 3.5 A → **1.69 mm**.
- **Honest finding:** on the *strategically-stamped* (un-routed) bq board the power
  stubs are 0.30 mm → the check correctly **MISSes** (the board doesn't yet realise
  the conductor-sizing intent — it grades real copper, not the aspiration). It
  scores full credit on a board routed at the IPC width (test-covered) and is N/A
  on the placement gold. Follow-on: have the compiler stamp the current-derived
  width so the build itself realises it (a build enhancement, not a rubric gap).
- Tests: 5 added to `test_datasheet_intent.py` (ramp boundaries on a wide segment,
  N/A on placement gold, τ == `trace_min_width_mm`, inner-vs-outer width, absent
  without `current_a`); **16 total green**.

### SW-drop-via stamping gap — FIXED (closes R3's honest "reads 0")
R3 reported the WQFN-HR build stamps **0** SW inner-drop vias even with
`inner_links=True`. Root cause (two compounding defects):
1. `generate_inner_links`'s ladder can't seat a via beside the bq25622 SW **IC
   pad 16** (0.4 mm-pitch inner row — every rung shorts neighbouring GND), so it
   skips SW entirely; and
2. `generate_wide_net_vias` (the `min_vias` array) capped its candidate pool at the
   first `min_vias` net pads, so the blocked IC pad consumed a slot and the array
   degraded to 1 via — even though the inductor (L1) and boot cap (C8) pads take a
   via **cleanly** (the datasheet's actual move: via the SW node down *at* the
   inductor/boot pads, wide trace back to the SW pin).

Fix (`hot_loop.py` + `authoring/__init__.py`): with the DRC oracle, over-generate
via candidates from **every** net pad then DRC-filter (no-`cli` path byte-identical);
and compose the wide-net via array into the `inner_links=True` build path for
`inner_layer` nets (stamped after the ladder so its filter sees the ladder copper).
**bq25622: 0 → 2 SW vias**, copper-tier via-stitch check flips **MISS → ok** (margin
1.0), board stays DRC-error-clean. Blast radius: only `inner_layer` SW recipes —
tps61235 (2-pad SW) is a no-op; the dual-flag idempotency is handled by the DRC
filter dropping duplicate barrels. Two `@freerouting` capstones re-verified with a
real route (jdk25). New `tests/test_sw_inner_via_stamping.py` (3 tests).
Investigate harness: `_investigate_sw_vias_2026-06-17.py`.

**Combined cross-slice verification:** `test_datasheet_intent` (16) +
`test_sw_inner_via_stamping` (3) + `test_solar_charger_regression` +
`test_side_fidelity` = **43 passed** together.

### Conductor sizing made faithful + the copper-tier parser fix (2026-06-17, later)
Following the conductor-archetype ship, an eyeball pass ("are the renders good
now?") drove three coupled corrections — the v1 conductor check was measuring the
wrong thing, and a long-standing parser bug hid the real copper ground truth.

**The discovery.** The bq25622 hand GOLD pours EVERY high-current pin
(VBUS/PMID/BAT/SW/SYS) as an F.Cu copper island and vias SW down — **0 routed
power tracks**. So the datasheet realises conductor sizing as wide **copper
pours**, not wide traces. The v1 check (min track-segment width) therefore (a)
caught the unavoidable fine-pitch pad-escape neck (~0.2 mm, pad-width-limited on
the WQFN-HR — the designer can't widen it) and (b) reported a *poured* power net
as "thin." Both wrong.

**Fix 1 — pour-aware + body-width conductor check** (`datasheet_intent.py`):
a current-bearing wide net **poured** on a copper layer → realised by the
plane/island (≫ any trace width) → credit; a **tracked-only** net → grade the
trace *body* (`_body_width`, length-weighted median so the short pad neck isn't
mistaken for the conductor); **no copper / neither** → N/A. The τ stays the
IPC-2221 `trace_min_width_mm(I)`.

**Fix 2 — the copper-tier parser bug** (`grader.py` `_zones` +
`_parse_vias_by_net`): both only matched the emitter's `(net N)`/`(net_name)`
form and read **zero** zones/vias on a canonical pcbnew/kicad-cli board (name-form
`(net "GND")`). That is why the gold (and any refilled/routed board) read as
*placement-only* — `has_copper=False`, the whole copper tier N/A. Made both
format-robust. **Impact: the gold now scores its real copper tier — copper_score
0.785-placement → 1.0, aggregate 0.933, with GND 35 vias / SW 7 vias parsed and
every power net credited as poured.** This closes the kickoff's "copper tier on a
fully-routed gold" item as a side-effect — the gold WAS full copper ground truth
all along; the parser just couldn't see it.

**Fix 3 — PMID added to `local_power_pours`** (`bq25622.json`): the gold pours
PMID (input-FET rail, 3.2 A) but the recipe omitted it, leaving it the lone
conductor MISS once the others were credited. Added as a post-route island (the
route-safe mechanism the `_pours_note` validated — not a build-time plane).

**Realisation, measured** (`_pour_eyeball_2026-06-17.py`, deterministic, no FR —
mirrors the gold's place+pour strategy): applying `local_power_pours` to the
placed board + `refill_zones` lifts the build's **copper_score 0.333 → 1.0**
(all conductor checks credited, SW inner-layer + via-stitch ok), DRC-clean,
aggregate 0.797 → **0.892** (vs gold 0.933 — the residual gap is *placement*,
0.774 vs 0.859, not copper). Render: `renders/eyeball/bq-poured-2026-06-17/`
(the F.Cu power islands + GND flood, like the gold; vs the bare-pads unrouted
build in `bq-2026-06-17/`).

**Honest scope.** This realises the wide-copper intent via the validated
*post-route pour* flow, the datasheet's actual strategy; build-time F.Cu planes
were deliberately NOT reintroduced (they wall the IC pad ring → route refusal,
per `_pours_note`). The live FR route was flaky this session (`m5_routability`
returned `reason:None` once — a known FR 2.2.4 quirk), so the realisation is shown
on the place+pour board (which is exactly what the gold is). The *placement* gap
(crammed centre, oversized outline, boot cap on F.Cu not B.Cu) is unchanged — that
is the next lever for "datasheet-faithful by eye," not conductor sizing.

Tests: `test_datasheet_intent.py` 16→17 (pour-credit on gold, copper-free N/A,
body-width tracked grading; the gold-tier test now asserts copper_score≥0.9 +
SW via-stitch≥2). Regression: 37 grader + 71 genuine/side-fidelity/solar green;
the parser fix is additive (emitter-format boards parse identically).

### Placement gap — BTST boot cap to the back side (2026-06-17, later)
With conductor sizing made faithful, the residual build→gold gap was **placement**
(0.774 vs 0.859). Decomposed per-item, it was ONE real miss: the **opposite-side**
companion (the BTST boot cap C8) sat on F.Cu, margin 0.00 — the recipe declares it
`side="opposite"` (the datasheet/gold place it on B.Cu, vias to BTST/SW) but the
build left it front. The other components were already at/above the gold:
side-of-IC 0.81 is *identical* on built and gold (both put C4/C5 in an adjacent
octant — a shared side-map limitation, not a gap), and proximity is *better* on the
build (0.82 vs the gold's 0.74 — the gold's REGN decoupler + inductor sit loose).

Root cause: `board_placer`'s `backside_opposite` (which lands a `side="opposite"`
companion on B.Cu via `backside_refs`) was **opt-in, default OFF** for byte-
stability while the mirror/via handling matured. It is now mature — DRC-clean and
proven by the routing capstones (which pass `backside_opposite=True`). So
`build_project` now **enables it by default when a layout recipe declares a
`side="opposite"` companion** (`authoring/__init__.py`); an explicit `placer`
(incl. `BoardPlacerConfig(backside_opposite=False)`) keeps the caller in control.
Verified `placer=None` ≡ `BoardPlacerConfig()` byte-identical, so ONLY C8's layer
changes.

Effect: the default `build_project(layout_recipes=["bq25622"])` now places C8 on
B.Cu (mirrored pads/silk, DRC-clean), opposite-side margin **0.00 → 1.00**,
**placement_score 0.774 → 0.874** — at/above the gold's 0.859. The rubric placement
gap is closed; the residual build vs gold is now within rubric noise. (Render:
the back-layer C8 + its vias in `renders/eyeball/bq-2026-06-17/built_B_Cu.png`.)

Honest follow-on (routing): a backside boot cap needs a stamped **BTST via** to
connect its back pad to the front BTST pin (the gold has it). The datasheet pour
flow routes it within floor (`test_post_route_pour_flow_reaches_floor_one` passes
with backside), but the tighter 6-layer routing-stress acceptance
(`test_genuine_6layer_board_wires_up`, F.Cu-stripped) is pinned to front-C8 until
the backside BTST-via is stamped — so the placement default doesn't perturb its
tuned unconnected floor. Stamping that via is the next step to make backside C8
fully route everywhere.

Honest scope: the remaining *eyeball* differences (tight central cluster, ref/value
silk pile-ups) are NOT placement-rubric — the tight cluster is correct (small
loops), and the silk overlap is the deferred GitHub SR-67 silk-declutter pass, not a
placement defect. Tests: `test_btst_cap_backside_is_opt_in` → split into
`test_btst_cap_backside_is_recipe_default` (recipe build now defaults backside) +
`test_btst_cap_backside_explicit_off_forces_front` (the override). Regression: 80
genuine-bq/side-fidelity/strategic/force-path green.

### Still remaining (kickoff "next session" list)
First-principles loop-area τ (the conductor τ is now done; loop-area still wants
electricals); compiler stamping the current-derived power-trace width; copper tier
on a *fully-routed* gold (vias, not just pours); simulation-backed loop-inductance /
IR-drop; PDF→rubric auto-extraction.

## Next (kickoff slices)
  gold vs unconstrained-build vs `test_placement_suite` bad set, deterministic.
- **R3** — bind the copper tier on a *routed* board (the tps61235 routed gold)
  so the via/layer checks score non-N/A; surfaces the 4-layer SW-inner
  over-reach.
- **R4 (research)** — wire `placement_score` as a `board_placer.refine_objective`
  (`"hpwl"|"routability"` → add `"intent"`); the margins are already gradients.
- **R5 (research)** — per-role proximity τ + loop-area floor calibration from
  the gold boards (the τ problem this status surfaced concretely).

## Pointers
- Code: `authoring/recipes/datasheet_intent.py`; primitives in `grader.py`.
- Seed rubric (provenance + archetypes): `design/ground_truth_rubrics_2026-06-08/bq25622.json`.
- Ground truth: `tests/datasets/hand_authored_references/{bq25622,tps61235,tps25810}/good_placement.kicad_pcb` + `spec.json`.
- Design lineage: `datasheet_intent_rubric_2026-06-16.md`, this kickoff.
