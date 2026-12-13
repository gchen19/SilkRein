# SR-247 — coincident-flag pierce class: flag reassignment (2026-07-20)

Branch `fix/247-flag-reassign` off `main @ dc1f1a9f` (post-SR-422). Continues the
`design/early_issue_sweep_next_kickoff_2026-07-20.md` Lane B (SR-247 → SR-200
legibility-guard enrollment). All numbers below are `(lethal, hard, soft)` tier
tuples from `legibility_floor.tier_lex`, measured per fixture as **recorded floor
combo (lever OFF) vs recorded combo + `label_outward_justify=True` (flip)** on
the same tree — the honest enrollment signal (the committed baseline has drifted
both ways on main and is compared separately).

## 1. Full 33-fixture floor re-measure at main dc1f1a9f (pre-fix)

The 2026-07-13 blocker set was STALE. Fresh flip-vs-off:

- **12 improved / 18 unchanged / 3 regressed.**
- **lt3045's flip `inter_net_wire_crossing` LETHAL (07-13 §5.1) is GONE** —
  resolved by intervening merges; off = flip = (0,0,1).
- The 3 remaining flip regressions:
  | fixture | off → flip | class |
  |---|---|---|
  | dual_ldo_power_tree | (0,0,0) → (0,1,0) | 1 `wire_through_own_power_body` — NEW carrier |
  | mcu_decoupling_congestion | (0,0,0) → (0,2,0) | 2 pierces (07-13 had 3; main churn healed 1) |
  | tps546c23 | (0,0,0) → (0,1,0) | `label_over_annotation` (now `AVIN` label over C's `10uF` Value — class drifted from the 07-13 glyph-on-caption) |
- lmr33630 lever-OFF is (1,3,0) on main (the SR-305 regression); the flip *improves*
  it — not an enrollment blocker.

## 2. Root cause of both pierce carriers: the COINCIDENT PWR_FLAG, two ways

Per-item attribution (both fixtures' pierce items carry the `flag/GND`
deterministic UUID `8a014343…`):

- **dual_ldo**: the GND glyph at (115.57,100.33) rot 270 is clear; its coincident
  PWR_FLAG (rot 0, body extends UP) is pierced by a foreign `VDD_3V3` trunk at
  y=97.79. `_relocate_pierced_glyphs` triggered but rejected all 83 candidates
  (72 hard-occupancy, 7 still-pierced, 2 own-pierce, 2 rake): **no re-face can
  move the flag** (it stays at the anchor at rot 0) and every relocation kept the
  anchor inside the 12.7 mm wire span.
- **mcu**: the carrier glyph's **own L-bend stub** ((143.51,165.10)→(140.97,165.10)
  →(140.97,167.64)) runs through its own coincident flag's body. The trigger
  never fired: `_wire_segs_excluding(ps)` excludes the symbol's own stub — the
  docstring promised own-stub inclusion but the code had lost it. (The pool
  oracle sees these pierces — `cur_pierce` was 3 — but the per-glyph geometric
  trigger is what gates action.)

Upstream, `glue._place_flags` (SR-280 destack) SKIPS both sites (busy power node /
no clear slot) and falls back to coincident **without checking the coincident
spot against through-wires** — that fallback is where this class is born.

## 3. Fix — two changes inside the lever-gated pass (default path untouched)

`serialize._relocate_pierced_glyphs` (everything after the
`own_stub_pierce_guard` early-return, so the default path remains byte-identical
by construction; `test_relocate_pierced_glyphs_lever_gated_noop` still locks it):

1. **Flag-reassignment candidates, tried first** (cheapest collateral — nothing
   visible moves but the flag): when the carrier's coincident flag is pierced,
   hand the flag to another same-net glyph whose coincident spot is wire-clear
   (`flag_at=<carrier anchor>`, single-point `flag_stub` ⇒ no stub wire; the flag
   pin bonds at the carrier's connection node exactly like the standard
   coincident emit, and `build_pool_from_geometry` mirrors that emit so the score
   gate is faithful). Same score gate as glyph moves: pierce count strictly
   drops, no production-visible lethal/HARD/SOFT rises.
2. **Own-stub segments included in the pierce trigger** (`_pierced_at` gains
   `own_segs`) for both the glyph and flag boxes, restoring the docstring's
   promise; the run/pen anchor-graze exemption keeps straight approaches
   non-firing. Candidate pre-filters pass the trial path as `own_segs`.

## 4. Measured result (full 33-fixture floor, flip vs off, with fix)

- **dual_ldo (0,0,0)→(0,0,0)** and **mcu (0,0,0)→(0,0,0)** — pierce class CLEARED.
- 12 improved / 20 unchanged / **1 regressed: tps546c23 (0,1,0)** — the
  `label_over_annotation` only.
- Collateral: **lmr33630 flip (0,1,1)→(0,2,1)** (one more `label_over_annotation`;
  the widened trigger acts more and annotations are re-placed AFTER the pass, so
  the pool-frame score gate cannot see them — the known annotation-placer
  divergence). Still strictly improved vs its lever-OFF (1,3,0); not an
  enrollment blocker.
- Renders eyeballed clean (`renders/schematic/2026-07-20/247-flag-reassign-flip/`).

## 5. tps546c23 — the last flip regression is ALREADY CLEARABLE

`{label_outward_justify: True, cap_caption_decrowd: True}` → **(0,0,0)**. The
lever exists in the auto-select ladder (`registry.py` Lever 6, caption trigger +
improvement gate), so the enrollment session's combo re-record can pick it up —
this residual is enrollment MECHANICS (re-record baselines/combos), not an
unsolved defect. The deferred "re-score gate for the annotation placer" (see
`_annotation_overrides` §3a notes) remains the structural fix for the class
(lmr33630's +1 above is the same divergence).

## 6. Enrollment state after this branch

Flip-vs-off on the full floor: **zero pierce regressions; one HARD regression
total (tps546c23), clearable by an existing selectable lever.** The SR-192 S0
default-ON / SR-200 `legibility_guard` enrollment is now blocked only on the
coordinated re-record (combos + floor baseline + goldens + full gate train) —
the kickoff's "main session" step.

Tests: extended `test_s0_lever_no_glyph_pierce_regression_on_vendor_switchers`
(+dual_ldo, +mcu) and added
`test_flag_reassign_clears_coincident_flag_pierce_at_floor_combos` (zero pierce
at the recorded floor combos + flip). 3/3 pass locally; PR CI authoritative
(shared box).
