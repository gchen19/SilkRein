# sch_gd — LETHAL wire invariants (wires-on-pins / wire-crossings) — next-session kickoff (2026-06-01)

**User directive:** "wires going on pins" and "wires crossing wires" should NEVER occur, must
be CHECKED on every pass, and be classified as **LETHAL**. This doc captures the session-9
investigation that makes that achievable, and the plan to implement it.

## Where we are (branch `sch-gd-placement-wip`, worktree `~/sch-gd-review`)
Bypass-cap rail pass DONE through Slice 3 (commits `51514e7`..`d531fff`, 8 ahead of pushed
`origin/sch-gd-flow-order`, **NOT pushed/merged**):
- bq25622 bypass caps are now the **gold rail by default** (`use_bypass_rail` default-on,
  self-gates to right-edge ≥2-cap clusters → fires bq-only in corpus; solar_charger on the
  cluster path, unaffected). Full gate **236 passed**. See
  `design/sch_gd_bypass_cap_rail_pass_scope_2026-06-01.md`.
- Slice 4 (generalize cap-rail to dual_ldo) is **DEPRIORITIZED** — the user redirected to the
  wire-on-pin / crossing defects, which the cap-rail pass never addressed.

## THE KEY FINDING (session-9) — the rake detector OVER-COUNTS; gold's nonzero is benign

Gold (`hand_wired`) `wire_over_pin_stub`: bq=1, four_sided=6, rest=0. I overlaid those exact
flags on the gold renders (`renders/sch_gd/gold-pinstub-overlay-2026-06-01/`):
- **bq's 1 flag = `D1.1`** — the **LED** pin (a 2-pin part); the R3→LED wire passing near it. Benign.
- **four_sided's 6 flags = ALL `#PWR_GND.1` / `#PWR_VCC.1`** — power-**symbol** pins (the GND/VCC
  stub anchors + decoupling caps). The **QFN16's own pin column is clean.** Benign.

So `detect_wire_hygiene.wire_over_pin_stub` counts wires near **power-symbol pins and ≤2-pin-part
pins** as "rakes." The **real, visually-bad defect** — a wire raking a **multi-pin IC's** pin
column — gold does **ZERO** of. (Ours bq: wire 25 = SDA, vertical bus at x=193.04 y=97.79→148.59
raking U1 pins 18,17,16,15,14,13,12 — 9 of bq's 12 pin_stub flags from that one wire.)

**Consequence:** the user's "never occur / lethal" IS achievable as stated, once the metric is
scoped to the real defect — gold confirms a multi-pin-IC pin-column rake never needs to happen.
My earlier "gold=6 so we can't require zero" caveat was an artifact of the loose metric. NO
"tolerate a single graze" carve-out is needed.

## THE PLAN (next session)
1. **Scope the rake detector** (`layer1_geometry/wire_hygiene.py`, `detect_wire_hygiene` /
   `pin_stub_locs`): count a rake ONLY when the raked pin belongs to a **multi-pin IC** (≥3 pins).
   EXCLUDE power-symbol pins (`#PWR_*` / `Kind.POWER_SYMBOL` anchors) and ≤2-pin parts (R/C/L/D/LED).
   Reuse the `small_2pin` / pin-count≥3 distinction from glue. **Verify gold = 0 on ALL 8** with the
   scoped detector (re-run the gold overlay measurement). This is step 1, measurement only.
2. **Three LETHAL invariants** (each gold=0 with proper scoping):
   - (a) wire raking a **multi-pin-IC** pin stub (the scoped detector above),
   - (b) wire grazing a foreign pin **TIP** (`wire_over_foreign_pin` — gold already 0 everywhere),
   - (c) **different-net wire crossing** (`wire_cross_different_net` — gold 0; ours has some,
     currently tolerated by a ceiling — see scaffold `wire_cross_no_regression`).
3. **Wire them in as lethal + per-pass:** promote to the production lex LETHAL slot
   (`sch/boundary_score.py` `ViolationKind` + lethal classification) so the existing per-pass
   score-gated guards (the `revert-if-lethal/HARD-rose` reverts in `glue.py` wire_hygiene block +
   `legibility_refine`) enforce them on every mutation, AND the corpus gate fails on any occurrence.
   Replace the ratcheted ceilings (`_WIRE_OVER_PIN_STUB_CEIL`, the wire_cross ceiling) with hard 0
   for the scoped classes.
4. **Sequencing (important):** flipping to lethal turns bq RED immediately (SDA bus rakes 7 IC
   pins) + any crossings. So: (i) scope detector + measure corpus lethal-counts; (ii) FIX the
   occurrences — a **bus-escape routing pass**: route a multi-tap signal bus (SDA/SCL/STAT) BEYOND
   the IC pin tips instead of down the pin column, and/or place R1/R2/R3 so their nets don't climb
   past U1's pins; (iii) THEN enforce lethal. Don't flip-then-leave-red.
5. **Open question for the user (unanswered):** should "lethal" also block the PRODUCTION emit path
   (`build_project` refuses/flags), or only the tests/gate? Ask before wiring emit-side enforcement.

## bq's concrete defect (the first fix target)
`wire 25` (net SDA, U1/12 → R2/2): a vertical bus at **x=193.04** (2.54mm inside the pin tips at
x=195.58) running y=97.79→148.59, raking U1's entire right pin column. Root: R1/R2/R3 (I²C
pull-ups + LED resistor) are placed ABOVE U1, so SDA/SCL/STAT climb past all its right-edge pins.
Fix = bus-escape routing (route beyond the pin tips) or re-place R1/R2/R3 to the right/side.

## Env / gotchas
- `PYTHONHASHSEED=0 PYTHONPATH=~/sch-gd-review/kicad_mcp` + `kicad_mcp/.venv/bin/python`.
- Full gate (`tests/test_sch_gd_scaffold.py tests/test_sch_gd_scorecard.py tests/test_bypass_bank_detect.py`)
  ~30 min — run in BACKGROUND, single completion ping; don't sleep-poll.
- `wire_cross_different_net` returns an **int count**, not a list (don't `len()` it).
- Gold overlays + corpus renders under `renders/sch_gd/*-2026-06-01/` (gitignored scratch).
- bq/opamp pre-existing soft/cosmetic nondeterminism — compare hash-SETS; lethal/HARD stable.
- Related: [[bypass-cap rail scope]] `design/sch_gd_bypass_cap_rail_pass_scope_2026-06-01.md`;
  [[placement kickoff]] `design/sch_gd_placement_pass_kickoff_2026-06-01.md`.
