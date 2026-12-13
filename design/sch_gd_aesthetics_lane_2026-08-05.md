# sch_gd aesthetics lane — the hand-built LDO A/B and what shipped from it

**Dates:** 2026-08-03 → 2026-08-05.
**Trigger:** a complete AMS1117-3.3 LDO board hand-authored *outside*
SilkRoute (`~/kicad_handmade/ldo_3v3` — kicad-cli + stock
libraries + stdlib only). Its schematic was judged plainly better-looking
than sch_gd's output for the same circuit, while sch_gd's output scored
**lethal 0 / HARD 0**. Everything below follows from that one sentence: the
qualities that made the hand sheet better were neither representable nor
measured.

## What the hand sheet does that sch_gd didn't

1. **Flow** — reads J1(in) → C1 → U1 → C2 → R1/D1 → J2(out), left to right,
   every part top on one rail row (`y = 88.9`). sch_gd put the input header
   bottom-right of the regulator and the output header at the top.
2. **Regularity** — one part row, one aligned GND row below.
3. **Adjacency** — R1 directly above D1 with a drawn wire; sch_gd split the
   2-node LED_A net into a floating label pair.

## Issue disposition (review of SR-827–SR-832, epic SR-710 quality lane)

All six issues' code claims were verified in-tree and all six KEPT:

| issue | lane | state after this arc |
|---|---|---|
| SR-827 chain-springs → hyperedge | determinism | open, unchanged |
| SR-828 Gauss-Seidel → Jacobi | determinism | open, unchanged |
| SR-829 least-penetration cliff | determinism | open, unchanged |
| SR-832 geometry order-independence gate | determinism | open, unchanged (new SR-834/SR-831 code ships its own order-invariance tests, but the solve_layout permutation harness is still missing) |
| SR-830 consensus snapping | regularity | **re-scoped** — see below |
| SR-831 AlignConstraint + regularity metrics | regularity | **SHIPPED** (PR SR-861) |

The one gap none of them covered — within-block signal flow — was filed as
**SR-834** and **SHIPPED** (PR SR-849).

## Shipped

### SR-834 / PR SR-849 — R13 part-level flow (merged 2026-08-04)

`_flow_constraints` (the `step8-flow` TODO in
`layer3_judgment/grouping.py`) emits `consumer.x - driver.x >= 10.16 mm`
SepConstraints per `driver`-annotated net. Ground skipped even when
annotated; driver cycles drop all constraints; no annotations →
byte-identical (the R12 contract). New fixture **`ldo_3v3_board`** = the
hand-built sheet checked in as enrollment-ready gold + driver-annotated
spec; mechanism tests assert the emitted x-order. `J1 < C1` deliberately
not asserted — decap_anchor snaps C1 flush to U1.VI post-solve, and
pin-local decap placement (the critical-net proximity rule) outranks flow
for caps. Corpus: lethal/HARD (0,0) held on all 15 scorecard fixtures;
bus_with_third_consumer cosmetic 10→8; 5 goldens regen'd.

### SR-831 / PR SR-861 — alignment expressible, regularity measured (merged 2026-08-05)

- `AlignConstraint(refs, axis)` in the IR + `_project_alignment` in
  `solve_layout` (spring loop + settle re-assert). Fixed members anchor the
  group and never move. Empty constraints → byte-identical.
- New report-only scorecard stage **`regularity`** with hand-golden
  references: `rail_lines` (distinct snapped coords per supply net on its
  alignment axis, min over axes so rows and columns both count),
  `rail_lines_max`, `shared_row_frac`, `rail_pitch_stdev`. Rail predicate
  widens `is_power_net` measurement-locally for voltage-suffixed spellings
  (`VDD_3V3`); deliberately NOT pushed into `net_roles`.
- Measured gap now visible: dual_ldo `shared_row_frac` 0.0 vs hand 0.625;
  ldo_3v3_board 0.429 vs 0.857.
- Opt-in `align_rail_banks` derivation (same-net-signature 2-pin taps ⇒ one
  row), default OFF for two **measured** reasons: the hand corpus draws
  quad-decoupled ICs pin-local on four sides (hand mcu_quad `rail_lines` is
  7, not 1 — bank⇒row is per-design judgment); and the solver-level row
  forms then is destroyed by post-solve cap-owning passes → **SR-864**.

## Measured and parked

### SR-830 consensus snapping — draft PR SR-860, do not merge

The three-tolerance measurement (2026-08-04):

| tol (mm) | result |
|---|---|
| 2.54 | 3 dense boards break the ZERO lethal/HARD floor (lmr33630 (0,2), tps546c23, tps59124) |
| 1.27 | floors recover; **lmr33630 fails netlist equivalence** (re-aligned row lands a foreign wire on a pin — real coincidence short) + tps56a37 invariants |
| 0.635 | lmr33630 netlist **still** fails — knife-edge routing coincidence, not merge size |

Conclusion: post-hoc coordinate merging cannot ship default-on at any useful
tolerance without a downstream verify guard. The issue body carries a
scope-change banner; the draft PR (rebased onto main, code-only, goldens
dropped) is the reference implementation. The viable path is alignment
**through the solve** so routing adapts — which is SR-864.

## The next lane: SR-864

Cap-owning passes (decap_anchor / decap-following) must take
`plan.align_constraints` as input and move aligned caps as a group — then
`align_rail_banks` registers as a lever selecting on the SR-831 regularity
metrics. That is simultaneously: the completion of SR-831's derivation slice,
the credible SR-830 slice 2, and a concrete instance of SR-687's
"construct, don't repair" inversion.

## Relation to epic SR-710

None of this gates the default-engine flip — SR-710's flip bar is correctness
+ parity, and its blocker list is unchanged. This lane is the
quality/determinism sibling: SR-834/SR-831 shipped, SR-830 parked-with-evidence,
SR-864 next, SR-827/SR-828/SR-829/SR-832 still open for the solver-determinism half.

## Operational notes (this arc's lessons)

- The gate-train script does not run on the macOS box (`declare -A` needs
  bash ≥4; no `flock` CLI). Equivalent: the script's exact main-group pytest
  invocation via the main checkout's `.venv` (`-n 8 --dist=loadfile` +
  `ci_deselect` args + `PYTHONPATH=<worktree>`), scaffold group serial.
- Renders: `kicad_mcp/renders/schematic/2026-08-03/flow-834-*` (A/B evidence:
  hand vs baseline vs R13).
