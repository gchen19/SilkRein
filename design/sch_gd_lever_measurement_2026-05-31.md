# sch_gd placement-lever measurement — R8 (align_decaps) + the lever selector (2026-05-31)

**Context.** Taking on R8 ("decoupling cap adjacent to the pin it bypasses; bypass caps in
pin order") — the VLM's #2–3 defect class (`part_alignment`/`signal_flow`). There's an
existing opt-in lever, `run_on_spec(align_decaps=True)`, that slides each L/R decap so its
signal pin lines up with the bypassed pin. The task was to make it shippable (ideally
default-on). **Measured first** (the established gold-validate loop), and the verdict is:
it is a per-fixture MIXED bag, already correctly captured by the opt-in `select_best_levers`,
and a default-on version is a large corpus-wide rebaseline — NOT a quick win.

## Measurement — `align_decaps` OFF vs ON (production lex, detect_net_merge)

| fixture | OFF | ON | verdict |
|---|---|---|---|
| bq25622_charger | (0,0,11,12) | (0,0,17,9) | SOFT **+6** (regress) |
| crystal_load_caps | (0,0,13,5) | (0,**1**,10,3) | **HARD** (`critical_attach_far`) |
| crystal_rotated | (0,0,7,3) | (0,0,7,3) | no change |
| dual_ldo_power_tree | (0,0,7,9) | (0,0,**6**,7) | SOFT −1 (clean win) |
| four_sided_chip | (0,0,13,7) | (0,0,**12**,**4**) | SOFT −1, cosmetic −3 (clean win) |
| mcu_quad_decoupling | (0,0,14,4) | (0,**1**,9,3) | **HARD** (`label_over_annotation`) |
| opamp_inverter | (0,0,8,3) | (0,0,**5**,2) | SOFT −3 (clean win) |
| signal_bus_crossing | (0,0,12,4) | (0,0,14,4) | SOFT +2 (regress) |

Clean wins: **opamp, four_sided, dual_ldo**. HARD cascade: **mcu, crystal_load**. SOFT
regress: **bq, signal_bus**. So `align_decaps` cannot be a global default (it cascades or
regresses on 4/8), and the cascades are DOWNSTREAM (routing/scoring), so there is no cheap
per-decap LOCAL safety gate — only a full-result honest-lex gate can tell win from cascade.

## ⚠️ Stale-memory correction
Prior memory said `align_decaps` "cascades to HARD on **mcu/four_sided**". Re-measured:
**four_sided now WINS big** (honest area 112.3 → 54.4 via the selector — roughly halved;
SOFT 12→7). Only **mcu** still HARD-cascades. Don't avoid four_sided align on the old basis.

## `select_best_levers` already captures this (opt-in)
`select_best_levers(spec)` builds the spec under each lever combo in
`_DEFAULT_LEVER_CANDIDATES` (incl. `align_decaps`), scores each on the HONEST in-memory pool
(`build_pool_from_geometry` — labels + power glyphs + pin-text, no serialize round-trip),
gates lethal/HARD against the default build, and minimises honest area cost. Verified it
picks the wins and rejects the cascade:
- opamp:      default honest (0,0,8,3) area 19.6 → **selected (0,0,6,2) area 19.4**
- four_sided: default honest (0,0,12,7) area 112.3 → **selected (0,0,7,5) area 54.4**
- mcu:        default honest (0,0,13,4) area 7.8 → **keeps default** (rejects the cascade)

So the wins are AVAILABLE today via `select_best_levers`. It is opt-in for one reason: cost
— one full `run_on_spec` per candidate (7 candidates ≈ 7× build; on solar that's prohibitive).

## Why default-on is NOT a quick ship
Making the default path select levers means changing what `run_on_spec` (the function every
test calls) emits for the affected fixtures — a corpus-wide rebaseline of the scorecard
floors, annotation ceilings, dense corpus, and solar regression, plus the cost question on
solar. That is a large, gate-churning change, not a bounded one.

## Recommendation / options for a future session
1. **Size-gated default selector** (highest value, medium effort): a default-on 2-candidate
   selector ({} vs {align_decaps}) for SMALL designs (< ~30 parts), skipped for large
   (solar). Captures four_sided/opamp/dual_ldo (area 112→54 on four_sided!) at ~2× build for
   small fixtures, no solar cost. Requires the corpus rebaseline above.
2. **Keep opt-in** (status quo): the wins are reachable via `select_best_levers`; document it
   as the recommended path for final/quality builds. Cheapest; no rebaseline.
3. **Fix the 2 HARD cascades** (mcu `label_over_annotation`, crystal_load `critical_attach_far`)
   so `align_decaps` is at least HARD-safe — but it still SOFT-regresses bq/signal_bus, so
   this alone doesn't unlock a default.

No code shipped for R8 (deliberately — measured-then-deferred, the project's pattern for
research-grade items). The measurement + the selector verification are the deliverable.

## Aside — box-title fixpoint (also attempted)
Tried to clear the last 2 box-title × refdes residuals (signal_bus R2, crystal_rotated VALUE)
by re-emitting the subsystem box AFTER `_annotation_overrides` with the ACTUAL refdes anchors.
It REGRESSED (cross 2→5): moving the box emit after the part symbols exposed
`_joint_relocate_boxed_ics`'s in-place power-symbol mutation to the second box computation (a
confound), and the crystal_rotated case is a tall rotated VALUE the Reference-only union can't
lift past anyway. Reverted. The committed title-lift (`8d55d8f`, cross 5→2) stands; the 2
residuals are genuinely hard (box↔annotation circularity + rotated long value).
