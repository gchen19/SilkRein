# No-gold generalization test — ADP5052 (2026-06-17)

**The question:** does the datasheet-intent pipeline (datasheet → recipe → rubric →
placement) transfer to a part with **no hand-authored gold board** to calibrate or
validate against? bq25622 was validated *with* a gold; ADP5052 is the cold test.

**The part:** ADP5052 (ADI), quad 1.2 A/2.5 A/4 A sync buck + 200 mA LDO, 48-lead
7×7 mm LFCSP. Built on the synthetic `QFN-48` catalog footprint with the real pin
numbers (the same stand-in approach the bq25622 genuine test uses), spec +
recipe authored from the datasheet TEXT only — `tests/test_adp5052_genuine.py`,
`authoring/recipes/library/adp5052.json`, `_investigate_adp5052_nogold_2026-06-17.py`.
**No gold authored; no other part's recipe borrowed.**

## Result: the pipeline transfers end-to-end, and splits the checks in two
Binds with **0 unresolved roles**, builds **DRC-clean**, places plausibly
(companions around the 4 channel-edges). Scoring forces the question of *what we
can trust without a reference*, and the answer is clean:

**Class 1 — transfers with confidence (physics / structural, gold-independent):**
- **Conductor sizing** — τ = IPC-2221 inverse of the *datasheet channel current*
  (4 A / 1.2 A), no gold. The 4 A nets (PVIN1/SW1/PVIN2/SW2) pass on pour
  presence; the 1.2 A nets read thin (same build-time-vs-post-route-pour artifact
  as bq's PMID). **Trustworthy verdict.**
- **Over-reach audit** (inner-layer claims need datasheet text) — clean (0
  over-reach), backed by guideline 3. **Trustworthy.**
- **SW inner-layer 4/4, 17 vias, isolation clearances** — presence/clearance
  facts. **Trustworthy.**

**Class 2 — NOT trustworthy on this part (bq-gold-calibrated bands):**
- **Loop-area τ (15/60 mm²)** — calibrated on bq's charger; a 4 A/4.7 µH buck's
  commutation loop is legitimately bigger, so the 0.67 margin is probably the band.
- **Proximity bands (chain/loose)** — tuned for bq's 9 companions; ADP5052 packs
  ~28 around a denser package, so the high ratio is plausibly courtyard reality.
- **Side-of-IC** — confounded by the *synthetic* QFN-48 geometry vs the real LFCSP
  pin arrangement (the misses are diagonal-octant: want E got NE).

**The crux (the circularity, made concrete):** for Class 2 I **cannot distinguish
"bad placement" from "miscalibrated band" without a reference** — which is exactly
what a gold provides. So the no-gold approach is trustworthy for the
physics/structural checks; its geometric-quality bands need either a per-part gold
(defeats the point) or first-principles derivation (the deferred R5 problem).

## Two schema limits the cold part surfaced — and FIXED this session
The test also exposed two places the rubric **could not express** a multi-rail part
(independent of calibration). Both fixed, with bq25622 back-compatible.

### Fix 1 — multi-aggressor keepout
ADP5052 has 4 switch nodes, each to be kept off its own FB divider; the schema
modelled ONE `aggressor → victims`. Now `keepout` accepts a single object OR a
**list** (`LayoutRecipe.keepouts`, `BoundRecipe.keepout_nets_all`); the scorer
emits one isolation check per switch node (weight split so the archetype total is
preserved), the compiler emits a keep-out per pair. `keepout_nets` stays as the
first pair for back-compat (route_grader / intent_objective / single-keepout
recipes unchanged). ADP5052 now grades all 4 SWx↔FBx (2.0–2.6 mm, all ok).

### Fix 2 — buck output caps with no IC sense pin
A buck's regulated output (VOUTx) is downstream of the inductor and is **not an IC
pin**, so `net_for_role` couldn't even *name* the net — the 4 output caps fell out
of the recipe entirely. Two-part fix:
- **Binder downstream-net fallback** (`_resolve_role`): a role that matches a net
  literally named `role` but **off the IC** resolves to that net (pin-map / on-IC
  matches still win first). So `VOUT1…4` resolve.
- **Scorer inductor anchor** (proximity): a companion with no IC pin anchors to the
  **inductor** that bridges into its net (SWx → inductor → VOUTx) — the datasheet
  wants the output cap close to the inductor. The 4 buck output caps now bind
  (0 unresolved) and are **graded**.

Honest consequence: grading the output caps *lowered* placement_score (0.683 →
0.660) because it now SEES that they sit far from their inductors — the rubric
became more complete, not the layout worse. (Whether that distance is a real defect
or a Class-2 band issue is the same open question as above.)

## First-principles loop + proximity τ — the Class-2 fix (2026-06-17, later)
The Class-2 finding said the loop/proximity τ were bq-gold-calibrated, so you
couldn't tell bad-placement from bad-band without a reference. **Both are now
derived from physics/geometry — gold-independent.**

### Loop τ → mounting inductance vs an overshoot budget
Instead of grading loop *area* against a gold-fit band (15/60 mm²), grade the hot
loop's **mounting inductance** against the physical switch-node overshoot budget:
- measured `L_loop = Σ mounting_loop_inductance(pin→cap run, cap-gnd→ic-gnd run,
  w = trace_min_width_mm(I_load))` over the hot-loop companions (`analysis/ac_pdn`,
  `L = μ₀·h·ℓ/w`).
- budget `L_max = ring_fraction · VIN · t_edge / I_load` — from ΔV = L·di/dt =
  L·I/t_edge ≤ ring_fraction·VIN. A new `Electricals(vin_v, switch_edge_ns=5,
  ring_fraction=0.25)` recipe block supplies VIN + the edge; `I_load` is the
  hot-loop net's `current_a` (already bound). No electricals ⇒ the area band
  (recipes without it are byte-unchanged).

**It discriminates where the gold band was BLIND.** bq25622: the hand **gold**
loop is **3.36 nH** (margin 0.64) vs the auto-**build** **3.70 nH** (0.55) — the
gold's tighter hand-laid loop correctly wins; the old band read **both as 1.0**.
ADP5052 (no gold) gets a real budget from its own VIN=12 V / I=4 A → L_max=3.75 nH,
L_loop=7.63 nH (0.48) — a physical reading with no gold anywhere.

### Proximity τ → courtyard packing
- chain step (rank-r cap) = the cap's own courtyard extent
  `2·max(courtyard_half_extents(cap))` (geometry), not the gold-tuned 2.0 mm.
- keepout-victim relax = the keepout clearance `isolation_good_mm` (the rule's own
  distance), not the gold-tuned 3.0 mm. The floor is already geometric.

Geometry-derived τ is *more* accurate than the gold constant — it lifted the gold's
own proximity margin 0.50 → 0.73 (the fixed 2.0 mm under-credited the chain).

### Honest caveat + what it changes
- **The one remaining assumption is `switch_edge_ns`** (FET transition time) — neither
  datasheet states it (5 ns default for integrated-FET switchers). The *absolute*
  loop margins scale with it; the **discrimination and the cross-part transfer are
  robust to it** (it cancels in relative comparisons on a part). This is an honest
  electrical parameter, not a gold board — the circularity is broken.
- bq25622 re-reads under the physics τ: build placement **0.738 ≈ gold 0.748**, the
  gold marginally ahead **on the very hot loop it was hand-tuned for** — more honest
  than the earlier "build beats gold," which was partly the loop band's blindness.
  (The earlier close-off scorecard used the gold-band τ; the ordering is now a
  near-tie with the gold's loop edge surfaced.)

## State + next
- No-gold pipeline runs end-to-end; schema expresses multi-rail parts; loop +
  proximity τ are first-principles (gold-independent) — Class-2 closed except
  side-of-IC.
- **Side-of-IC** is still confounded by the synthetic QFN-48 vs real LFCSP geometry
  (a real footprint would sharpen it) — the remaining Class-2 item.
- The loop model uses the 1-D run lengths (`mounting_loop_inductance`); the faithful
  check is still the EMS/PDN field solve (don't overclaim the proxy). `switch_edge_ns`
  per-part from datasheet rise/fall where stated.
