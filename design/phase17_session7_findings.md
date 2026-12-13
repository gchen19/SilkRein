# Phase 17 session 7 — genuine-part recipe validation for TPS25810 + BQ25622 (findings)

**Branch:** `phase17-session7-genuine-parts` (off `phase17-session6-real-parts`).
Worktree `~/SilkRoute-e3`. Commits `d942377` (A), `d5330ca` (B).

The ask (`design/phase17_session7_kickoff.md`): grade the **TPS25810** and **BQ25622**
recipes — until now only run on synthetic footprints / the simplified `bq25622_charger`
fixture — on the **genuine parts** (real footprint + real UltraLibrarian symbol) through
the production `build_project` / datasheet-recipe path, on each lever's *gradeable*
metric. Discipline: a lever ships only when it **measurably beats the unconstrained
build**; report honestly when a win doesn't resolve on the real geometry.

## Headline

Both recipes validate on their genuine parts, **DRC error-clean**, binding **zero
unresolved** roles. Every applicable lever beats its unconstrained baseline on the real
geometry. One genuine **gap was found and closed**: a recipe's explicit keep-out victims
were never threaded into the build (the BQ25622 `keepout: SW vs [SDA,SCL]` emitted
*nothing*) — now fixed and DRC-enforced.

---

## A. TPS25810 (USB-C power switch) — real RVC0020A + TPS25810RVCR

`tests/test_tps25810_genuine.py` (6 tests). A power **switch** (internal IN1→OUT): no
inductor / no SW node, so the critical loop is the **input bypass cap** (IN1↔GND).

- **A1 — genuine-part validation.** Real symbol (via `extra_lib_symbols`) + real
  RVC0020A land pattern (21 pads = 20 perimeter + thermal) bind the recipe **zero
  unresolved**, **DRC error-clean**. ERC = exactly the **3 expected `power_pin_not_driven`**
  on the real `power_in` IN1/IN2/OUT pins (minimal sub-circuit, no on-sheet supply).
- **A2 — ⭐ T5b between-pins on REAL adjacent pins (headline).** The 100-kΩ current-set
  resistor bridges **REF (10) ↔ REF_RTN (9)** — genuinely adjacent bottom-edge pins
  0.5 mm apart. `bridge_span_mm` is **monotone: between (3.25 mm) < single-pin (6.01 mm)
  < free (24.93 mm)** — ~7× shorter than free, `bridge_improved`. ⚠ **Honest geometry
  note:** on a ~3 mm package the resistor cannot sit at the 0.5 mm pin pitch — it must
  clear the IC courtyard (which extends past the pin row) + a routing gap + its own body,
  so the achieved span floors at ~3 mm, **not** the kickoff's optimistic ~0.5–1 mm. The
  lever's win is real, bounded by courtyard clearance.
- **A3 — input-bypass hot loop.** IN1 bulk + decouple caps near IN1 lower Σ
  `hot_loop_inductance_nh` **−18.6%**, `beats_baseline`.
- **A4 (optional).** Wide IN1/OUT nets + status pull-ups + CC length-match are
  *expressed* in the recipe but not separately graded (no metric moves route-free).

Render: `design/renders/phase17_session7/tps25810_between_pins_20260608.png` — R1
straddling the REF/REF_RTN pin pair, body parallel to the bottom edge.

---

## B. BQ25622 (buck-boost charger) — real WQFN-HR-18 + BQ25622RYKR

`tests/test_bq25622_genuine.py` (9 tests). The richest recipe in the library, and the
**least-tested**: the simplified fixture's synthetic footprint omits SW/BAT/BTST, so its
most important levers were never exercised. Validated here with a complete,
electrically-valid hot-loop sub-circuit on the genuine ~2.8×2.3 mm, 0.4 mm-pitch
WQFN-HR-18 (L-shaped corner pads on pins 1/5/10/14).

- **B0/B1 — genuine-part validation + tiny-package de-risk.** Binds **zero unresolved**
  — **SW(16)/BAT(8)/BTST(1) now resolve** (the gap the fixture couldn't test) — and emits
  a **DRC error-clean** board on the tiny package (de-risk passed; the ~0.2 mm pad gaps
  clear the default rules, unlike the RWL0009A's 0.16 mm).
- **B2 — input hot loop (§11 pt 1).** PMID/VBUS bypass caps near the IC: Σ
  `hot_loop_inductance_nh` **−18.6%**, `beats_baseline`.
- **B3 — SW dropped to a second inner layer (§11 pt 5; the TPS61235-T2 path on a 2nd
  part).** SW poured as an **F.Cu + In2.Cu island pair**, reaches the inductor across both
  layers, `spreading_ratio` ≫ 1, `beats_unconstrained`. The DRC-filtered wide-net via
  stitches the layers **DRC-clean** — ⚠ **1 of 2** candidate vias lands on this tiny
  package (honest; the roomier RWL0009A fit 2).
- **B4 — PGND plane stack (§11.1).** PGND poured on **In2.Cu + B.Cu** (present); the
  SW/SYS islands sit over an adjacent GND reference. ⚠ Full segment-level
  `analyze_reference_plane_continuity` needs a **routed** board (coverage None on the
  unrouted recipe board) — the route-free deliverable is plane-stack presence + island
  adjacency. (T5a single-layer slot is **N/A** — single GND pin, settled session 6.)
- **B5 — ⭐ SW↔I2C keep-out, recipe-threaded + enforced (§11 pt 8).** **Gap found and
  closed.** The recipe declares `keepout: SW vs [SDA,SCL]`, but the build only set a
  boolean flag and re-derived victims **generically** — the switcher detector keys victims
  off the board-sensitive set (FB / analog / reset), which **omits a digital I2C bus**, so
  the recipe's keep-out emitted **nothing**. Now `compile_recipes` surfaces
  `keepout_specs` and `build_pcb` / `_generate_switcher_keepout_zones` thread the recipe's
  **explicit** victims into the SW keep-out zone. `kicad-cli drc` **enforces** it: a clean
  board passes; an SDA track routed into the SW loop zone is flagged `items_not_allowed`
  by the recipe's own rule (`ko_*_SDA`).
- **B6 (optional).** BTST boot cap on the opposite side / `gnd_stitch` return vias — the
  recipe expresses `BTST side=opposite` (backside flip is V1-deferred in the placer) and
  `gnd_stitch` (realized as the board-wide stitch grid).

Renders: `design/renders/phase17_session7/bq25622_fcu_20260608.png` (placement + F.Cu SYS
island) and `…/bq25622_in2_pgnd_sw_island_20260608.png` (PGND plane on In2.Cu with the SW
island carved out + stitch vias).

---

## Production change (additive, default-off)

Closing the B5 gap touched three files; behaviorally **default-off** (a build with no
recipe passes `recipe_keepouts=None`; a recipe with no `keepout` yields empty
`keepout_specs` → no change):

- `recipes/compiler.py` — `CompiledRecipes.keepout_specs: [(aggressor_net, [victims])]`.
- `authoring/__init__.py` — threads `compiled.keepout_specs` into both `build_pcb` calls.
- `authoring/pcb_writer.py` — `build_pcb(recipe_keepouts=…)` →
  `_generate_switcher_keepout_zones`: a recipe aggressor matching a detected switch net
  **overrides** its sensitive_nets with the recipe victims; an undetected aggressor (no
  series inductor) is **synthesized** from the net's components.

+ `test_layout_recipe_compiler::test_compiler_carries_explicit_keepout_specs`.

## Honest caveats

1. **Grades are route-free** reads of the placed board (`schematic_parity=False`) — the
   recipe path's intent. PCB nets come from the spec (correct), not the schematic.
2. **Genuine BQ25622 schematic ERC.** The symbol's adjacent I2C pins (SDA=12, SCL=13) trip
   a **schematic-only** label-merge in the legible-placement engine (a `pin_to_pin`
   short + `multiple_net_names`). The **PCB keeps SDA/SCL separate** (verified) and is
   DRC-clean, so the tests don't assert ERC cleanliness for BQ25622. This is a sch_writer
   limitation with adjacent same-side signal pins, out of scope for this PCB-recipe
   session.
3. **Reference-plane continuity** is a post-route grader — undemonstrable on the unrouted
   recipe board (consistent with the session-5 / E3 freerouting-tail findings).

## Net deltas
- `tests/test_tps25810_genuine.py`, `tests/test_bq25622_genuine.py` (new).
- `tests/datasets/phase17_{tps25810,bq25622}/{TPS25810RVCR,BQ25622RYKR}.kicad_sym`
  (vendored real symbols).
- `recipes/compiler.py`, `authoring/__init__.py`, `authoring/pcb_writer.py` (keepout
  threading) + compiler unit test.
- `design/renders/phase17_session7/…` (PR evidence).
- Scratch oracles (gitignored): `scratch/tps25810_genuine_oracle_20260607.py`,
  `scratch/bq25622_genuine_oracle_20260608.py`, `scratch/bq25622_grades_20260608.py`.
