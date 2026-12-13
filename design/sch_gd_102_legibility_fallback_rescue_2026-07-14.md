# SR-102 — the legibility fallback rescue: engaging the fault-handling levers in production

**Date:** 2026-07-14 · **Branch:** `feat/102-legibility-fallback-rescue` · **Issue:** SR-102 (tracking), SR-200 (verified premise), SR-79 (host nudge)

## The gap

SR-102's thesis is *legibility as fault handling*: when a motif recognizer misses
(placeholder values, incomplete topology, out-of-scope structure — the
multi-rail buck fixtures), the generic fallback must still ship a readable
sheet. The L1–L5 sweep (2026-06-29 → 07-03) built exactly that machinery, but
its four gated levers ended the sweep **default-OFF and outside the selection
candidate tuples** (cost + golden byte-safety):

| lever | target kinds | internal gate |
|---|---|---|
| `derake_uncross` (S3) | `wire_over_pin_stub`, `inter_net_wire_crossing` (LETHAL) | final-frame diagnose: lethal strictly drops, tier no-rise, netlist partition unchanged |
| `host_nudge` (SR-79) | `wire_through_own_power_body` (foreign-wire pierce) | final-frame diagnose: pierce strictly drops, tier + full lex no-rise, netlist partition unchanged |
| `power_glyph_avoid_pierce` (S1) | `wire_through_own_power_body` | final-serialized-frame guard: emitted pierce strictly drops, no tier rise |
| `stack_divider_floaters` (S2) | `divider_as_floaters` | restack accept/revert |

Production `build_project` **never engaged any of them** — their wins existed
only as floor-baseline *measurement* combos (e.g. adp5052 `{host_nudge}`). When
the solver shipped a defect-carrying frame, nothing kicked in. That is the gap
this slice closes: the user asked to "enable legibility as a fallback if the
motif solver fails", and this is that switch.

## What shipped

`registry.rescue_levers(spec, combo, res)` — called by `_auto_select_levers`
**after** the combo is selected and the shipped build exists:

1. **Trigger:** serialize + diagnose the shipped frame with the floor's lens
   (A4, hidden placeholder pin numbers, driven power nets). If the
   `LEGIBILITY_KINDS` tier tuple is `(0,0,0)` → return unchanged (clean
   fixtures never build a candidate).
2. **Ladder (kind → lever, lethal tier first):** `derake_uncross` →
   `host_nudge` → `power_glyph_avoid_pierce` → `stack_divider_floaters`. A rung
   is attempted only when its kinds are present in the current counts.
3. **Acceptance (the sweep's universal contract):** candidate final-frame
   legibility tier **strictly drops** · shared `_override_holds` guard holds
   (never-declinable serialized lethal/HARD + visual-short/wire-on family) ·
   in-process netlist partition equals the spec. Otherwise keep the incumbent.
4. **Memo:** per spec-key (`_RESCUE_COMBO_CACHE`), parallel to the combo memo.

### Two deliberate placement choices

- **Post-selection, on the SHIPPED frame.** First attempt hooked the rescue
  inside `select_lever_combo_registry` on the memoized candidate builds — and
  immediately false-fired on `crystal_rotated`: the selector's builds are
  scored with `glyph_pierce_refine=False` (scoring neutrality), so their frames
  carry phantom pierces the shipped emit resolves. The L4 lesson again: *a gate
  is only correct when it scores the frame its metric is measured on.* The
  rescue only ever measures full-default `_run_once` builds.
- **Not the SR-200 recipe.** Falling back to `{}` when the pick is less legible
  was measured (SR-200 comment, 2026-07-10) a corpus-wide no-op — `{}` is
  electrically broken wherever it looks more legible. The rescue keeps the
  electrically-correct pick and composes fault handling on top.

### Blast-radius properties (by construction)

- `select_lever_combo_registry` output unchanged → the (C) selection lock
  (`*.combo.json`) and (D) permutation gates untouched.
- `test_emit_golden_fast` re-emits under the *recorded* combo (never runs
  selection) → all 17 committed emit goldens byte-identical.
- Explicit-kwarg `run_on_spec` calls (mechanism A/B tests) and >30-part designs
  bypass `_auto_select_levers` → no rescue.
- A lever that can't help reverts internally → serializes identically → no
  strict tier drop → flag not added → combo/emit unchanged.

What DOES change: the artifact a bare `build_project`/`run_on_spec` ships for a
small design whose frame carries legibility defects — i.e. exactly the SR-102
fault path.

## Measurements (production path, this branch)

- `tlv70033`: pick `{pin_anchor, port_labels}` → rescue adds
  `power_glyph_avoid_pierce`; `wire_through_own_power_body` 3→2, tier
  (0,3,0)→(0,2,0). (Matches SR-200's forced measurement.)
- `lt3045`: pick `{decap_anchor, port_labels}`; only defect is a
  placement-bound soft `divider_as_floaters` → S2 declines internally →
  unchanged. Correct no-op.
- `crystal_rotated`: shipped frame legibility-clean → trigger never fires.

### Full 33-fixture floor sweep (production path: live pick → shipped build → rescue)

**9 engaged · 19 correctly inert · 0 worsenings · legibility tier totals
(lethal, hard, soft) = (0, 35, 8) → (0, 23, 7)** — HARD −34%. Every engagement
was `power_glyph_avoid_pierce`; every engaged build passed the rescue-level
netlist gate. 4 fixtures rescue to fully clean.

| fixture | before → after | note |
|---|---|---|
| ams1117 | (0,2,0) → **(0,0,0)** | the SR-200 poster case, fully rescued |
| indicator_not_anchored | (0,2,0) → **(0,0,0)** | |
| dual_ldo_power_tree | (0,1,0) → **(0,0,0)** | |
| regulator_with_fb_and_indicator | (0,1,0) → **(0,0,0)** | |
| bus_with_third_consumer | (0,2,4) → (0,0,3) | hard cleared + a soft |
| tlv70033 | (0,3,0) → (0,2,0) | matches SR-200's forced measurement |
| max38641 | (0,2,0) → (0,1,0) | |
| crystal_load_caps | (0,2,0) → (0,1,0) | |
| tps61088 | (0,2,1) → (0,1,1) | |

Inert-with-defects (gates correctly declined — placement-bound residuals):
four_sided_chip (0,4,0), tps546c25 (0,3,1), i2c_bidir_ports / diff_pair_mirror
(0,2,0), dual_ic_star_ground / lmr33630 / lt8640 / mosfet_gate_drive /
signal_bus_crossing / signal_chain_3block / tps546c23 (0,1,0), bq25622 /
lt3045 (0,0,1). Clean-and-untouched: crystal_rotated, lm2662, lt8640s,
mcu_quad_decoupling, opamp_inverter, same_net_doubled_wire.

Skipped: adp5052 / tps65263 (>30 parts — no auto-select path);
mcu_decoupling_congestion / tps59124 / tps7h4012 exceeded the sweep's 25-min
per-fixture budget (the *selector's* pre-existing SR-197 cost — tps546c23 alone
takes ~24 min; re-measured separately with a 90-min budget).

Notes: no lethal legibility kind appears anywhere on the live path (the floor
baseline's `wire_over_pin_stub` entries are `{}`-combo artifacts — the live
pick doesn't rake), so `derake_uncross` never fired; `host_nudge`'s floor
carriers (adp5052 / lt3045) are respectively out of the auto-select path and
soft-only on the live pick, so S1 carried every win this sweep.
3-seed byte-determinism verified on the rescued ams1117 emit.

## Cost

+1 serialize+diagnose per bare small-design build (the trigger, on the already
built shipped frame). Defect-carrying fixtures additionally pay one full
`_run_once` + serialize+score per *matched* rung. Memoised per spec key.
This is the SR-197-tracked per-build cost family; if the trigger ever shows up in
profiles, the S6 caches on `feat/sch-gd-heldout-corpus` are the mitigation.

## Not in this slice

- `label_over_pin_text` rung (S0 `label_outward_justify`): the lever lives on
  PR SR-231 (CI green, awaiting merge). Once merged, adding the rung is one
  ladder line — it would give the held-out boards the 250→1 LoPT win on the
  fallback path without the paused global default-ON flip.
- Floor-baseline combo enrollment of rescue winners (the baseline currently
  measures recorded combos, not the live pick — the shelved re-baseline
  semantics; see `sch_gd_remaining_slices_2026-07-07.md`).
- adp5052 / tps65263 (>30 parts): no auto-select path (SR-197 scale work).
