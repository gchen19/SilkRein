# sch_gd taste + correctness — parallel integration (2026-06-08)

Integration of the 5 review-identified next-items from
`sch_gd_taste_and_correctness_kickoff_2026-06-08.md`, executed as **4 parallel agents**
in isolated git worktrees off `sch-gd-decrowd`, then merged + gated on branch
`sch-gd-taste-correctness`.

## Parallelization decision

The 5 scopes are **fixture-disjoint** and each is gated to keep the other fixtures
byte-identical, so they parallelize cleanly. B and C both de-crowd bq25622, so they were
combined into one agent. The slow corpus gates (scorecard ~26 min, scaffold ~50 min)
**cannot** parallelize (they OOM and re-baseline shared floors), so agents iterated only on
the fast oracle (`_run_once`, seconds) and the gate run was serialized at integration.

| agent | scope(s) | fixture(s) | branch |
|---|---|---|---|
| A (priority/foundation) | A — lethal wire-on-body/crossing | crystal_rotated (+corpus) | `sch-gd-scope-a` |
| BC | B fanout + C cap de-crowd | bq25622, dual_ldo | `sch-gd-scope-bc` |
| D | port-intent labels | opamp (+four_sided, mcu) | `sch-gd-scope-d` |
| E | coupled-system mirror | signal_bus | `sch-gd-scope-e` |

## What each scope shipped (composed result)

Each scope's lever **auto-selects only on its fixture** (lazy selector override gated on a
strict trigger), so the corpus default path stays byte-identical until opted in. The
auto-selected combos in the integrated tree:

| fixture | selected combo | lex `(L,H,S,C)` | result |
|---|---|---|---|
| crystal_rotated | `{}` (A2 fix in oscillator template) | (0,0,6,2) | wire-on-body + crossing → 0 |
| bq25622_charger | `stat_fanout` (B) | (0,0,11,12)* | STAT_DRV indicator → right, beside U1.STAT |
| dual_ldo_power_tree | `align_decaps + cap_caption_decrowd` (C) | (0,0,6,7)* | cap caption overlaps 2 → 0 |
| opamp_inverter | `connection_aware_orient + port_labels` (D) | (0,0,5,4) | OUT recovered; ports labeled w/ direction |
| four_sided_chip | `comb_planner + port_labels` (D) | (0,0,12,1) | IO1/IO2 boundary ports added |
| mcu_quad_decoupling | `comb_planner + pin_anchor + port_labels` (D) | (0,0,12,4) | BOOT0/nRESET ports added |
| signal_bus_crossing | `connection_aware_orient + pin_anchor + coupled_mirror` (E) | (0,0,6,1) | == gold; mirrored facing-pair, no labels |

\* lethal/HARD strictly held; soft/cosmetic report-only per the two-tier ratchet policy.

## Selector override chain (order matters)

`orient → comb → pin_anchor (P1) → stat_fanout (B) → caption_decrowd (C) → port_labels (D)
→ coupled_mirror (E)`. Each override builds its candidate lazily (only when its trigger
fires) and accepts only a lex-monotone, visual-short-clean, faithful-hygiene-clean result.

## Stale scope premises found by the agents

- **A:** measured on the *shipped* (auto-selected) path, wire-on-body/through-body were
  already 0 corpus-wide; the cited mcu/dual_ldo/crystal_load crossing residuals were the
  bare `_run_once {}` numbers, not shipped. Only crystal_rotated had 1 shipped crossing
  (now fixed). So **A3's "flip to 0 as B/C/E land" is effectively already done** for the
  shipped path — the integrated corpus is 0/0/0 on the lethal-wire family.
- **D:** the dropped `OUT` was because 2-pin nets are classified as wires (never labeled),
  not a placer bug. Direction comes from pin *geometry* (the fixture's connector pins are
  all `passive`, so the "electrical type" premise was stale on this fixture; gold uses
  label justification, not KiCad global-label shapes).
- **E:** `half[]` is mirror-invariant for a single-row connector (the kickoff's
  "recompute half[] or the router rakes" was defensive; the real rake-preventer is the short
  clean facing bus). A *real* ERC bug surfaced instead: mirroring flipped the MCU power pins
  into the gap → `pin_not_connected`; fixed by re-placing the upstream decap below the
  gap-facing power band (the boundary score was blind to it; the CLAUDE.md ERC step caught it).

## Merge mechanics

A merged clean (no glue.py touch). BC clean. D conflicted in glue.py (additive helper +
override) + the `_GD_FLOOR` table — resolved "keep both." E's glue.py three-way **tangled
two independent new functions on shared loop boilerplate** (both diff algorithms); resolved
by taking the clean post-D glue.py and surgically re-applying E's 7 clean hunks via `patch`
plus hand-placing the selector override (a fuzzy auto-patch had misplaced it inside an inner
helper). `_GD_FLOOR`: opamp from D, signal_bus from E (supersedes P1's 12,9 → gold 6,1).

## Gates

- **Phase 1 (scorecard + 3 new unit files):** ✅ **123 passed / 0 failed** (27:44). The
  composition check — `run_on_spec` per fixture vs `_GD_FLOOR`, plus A's
  `test_wire_on_body_emit_block` (12), D's `test_sch_gd_port_labels` (14), E's
  `test_coupled_mirror` (18).
- **Phase 2 (scaffold):** first run **220 passed / 2 failed** (51:23) — both failures on
  signal_bus's `annotation_over_annotation` kind (a SOFT/cosmetic stack the coarser
  scorecard lex doesn't carry). Root cause: `connection_aware_orient` (co-selected with
  `coupled_mirror`) was re-orienting E's Cmcu decap rot 270→90, breaking its Reference/
  Value de-stack (2 stacks > ceiling 1). **Fix:** `RunResult.coupled_decaps` exempts the
  coupled-mirror decaps from the orient gate, so Cmcu keeps its gold-like de-stacked
  rot-270 placement. Inert for every other fixture (empty unless `coupled_mirror` fired).
  signal_bus annotation stacks 2→1 (== ceiling, gold 0); cosmetic 1→3 (report-only);
  lethal/HARD/SOFT/crossing unchanged. `_GD_FLOOR[signal_bus]` → `(0,0,6,3)`.
  **Targeted signal_bus scaffold: 19 passed** (incl. the 2 fixed + determinism). Final
  full-scaffold confirmation in progress (the 220 non-signal_bus tests are provably
  unaffected — the fix is signal_bus-only).

## Visual confirmation (integrated tree vs gold)

Rendered to `renders/sch_gd_integration_20260608/`. Eyeballed vs
`design/corpus_review_2026-06-08/*_gold.png`:
- **signal_bus (E):** reproduces the gold facing-pair — adjacent mcu/dac, mirrored MCU,
  R1–R4 in the gap, direct green bus, no exposed labels. (Minor: a couple of bus hops route
  slightly longer than gold; within the gold tier.)
- **opamp (D):** OUT recovered + all ports labeled with outward direction. Layout less
  compact than gold (orient placement); PINV stays at its pin (Cvn blocks the boundary
  escape — documented residual).
- **bq (B):** STAT_DRV (R3 + LEDD1) fanned to the right beside U1.STAT. (Minor right-side
  label crowding.)
- **crystal_rotated (A):** clean oscillator, legs jog around the crystal body, no crossing.

## VLM confirmation (optional, per kickoff)

D and E are taste calls the kickoff flagged for opt-in VLM *confirmation* (never in the
pipeline). The deterministic heuristics are encoded + gated; the before/after renders above
are ready for a VLM A/B if desired (D: "do the labels read as directional ports?"; E: "is the
mirrored facing-pair clearly better than the separated bus?"). Not run here (paid, ~$4/corpus).

## Residuals / follow-ups

- bq right-side label crowding (STAT_DRV/+3V3 drawn twice) — a label-de-crowd follow-up.
- opamp PINV at-pin (placement-bound, not a label-placement issue).
- signal_bus bus-hop routing slightly longer than gold (cosmetic, within tier).
- A's `strict_wire_on_body` emit-block stays default-OFF globally (the legacy `build_sch`
  path still emits a residual on raw specs); `strict` refuses on demand.

## Engine work items surfaced by the gap-corpus (2026-06-08)

The 8 new gap-fixture seeds (`phase17-session8-placement`, see
`design/sch_gd_gap_corpus_measured_2026-06-08.md` on that branch) were run through these
shipped levers. The three decoys pass (E/B correctly withhold); the rest expose real gaps:

1. **E generalization (`diff_pair_mirror`)** — E's trigger fires (it's the same side-by-side
   topology as signal_bus), but the mirror is rejected (crossing 0→2) AND genuinely tangles
   when forced: E3's internal-label-drop doesn't fire for a **separated-cluster 2-net pair on
   mid-pins (3/4)**, so the 4 bus labels stay exposed and the wires cross. The non-mirror
   fallback ships **3 lethal pin-stub rakes**. Fix: make E3 drop labels for a separated-cluster
   pair + tighten 2-net placement (NOT loosen the override gate — that ships the tangle).
2. **D×E specificity** — `port_labels` labels `INP_T`/`INN_T` on `diff_pair_mirror`, which are
   *internal* point-to-point nets E should wire directly. `_dropped_port_nets` should exclude
   nets internal to a would-be merged pair. Add a specificity test.
3. **B generalization (`mosfet_gate_drive`)** — `_detect_indicator_motif` is series-R+LED only;
   a transistor gate-drive off one GPIO pin isn't fanned. Generalize "indicator" → "functional
   motif off one IC pin."
4. **D shapes (`i2c_bidir_ports`)** — shipped D emits label *justification*, not KiCad
   global-label *shapes*; and direction-from-electrical-type needs a typed-pin symbol (the seed
   uses a passive `Conn_01x05`). Both unshipped.
5. **Composition (`regulator_with_fb_and_indicator`)** — B's trigger fires but `stat_fanout`
   isn't selected; the 4-group IC de-crowds poorly (wire-on-body 2, cosmetic 11). The FB-divider
   is a motif no scope owns.
6. **Star-ground (`dual_ic_star_ground`)** — central-GND-glyph routing (deferred
   `comb_centralized_gnd`); ships clean but with scattered per-pin GND glyphs.
