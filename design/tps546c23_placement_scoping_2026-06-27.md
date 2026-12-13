# tps546c23 placement — diagnosis + output-cap anchor fix (scoping)

**Date:** 2026-06-27 · **Branch:** pcb-pipeline-dev · Next-item pick after redirect #2
lever B. tps546c23 = 40-pin integrated synchronous buck, the new low-water multi-rail
board (intent placement_score ~0.65). No external FETs ⇒ the half-bridge / FB-TRIP
levers no-op; scored by `score_datasheet_intent`.

## Diagnosis (intent-score breakdown, `scratch/diag_tps546c23.py`)

The whole gap is **proximity + compactness of the output caps**; everything else is
already satisfied:

| archetype | margin | note |
|---|---|---|
| proximity | 0.33 | C1/C2 (VIN) 6.7–8.2 mm; C3/C4 (VOUT) 8.7–13.8 mm from anchor |
| compactness | 0.22 | same caps loose vs the courtyard floor |
| loop / isolation / conductor | 0.97–1.0 | fine |
| side | N/A | footprint ≠ datasheet pinout (redirect #1 robustness fired) |

Eyeball (`renders/pcb/2026-06-27/tps546c23-intent-diag/`): the VOUT output caps C3/C4
hang in a long vertical column to the **south**, far from the IC; C4 ~13 mm out. The
10k resistors column far NW. Input caps NE are OK-ish.

## Root cause — two distinct bugs, found by instrumenting the placer + grader

1. **SCORING (fixed).** The output caps are graded for proximity to the IC's VOUT
   **sense** pin (`bc.ic_pin` branch in `datasheet_intent`), but the datasheet rule is
   "output cap close to the **inductor**". The caps are correctly tucked at the
   inductor output (the buck's real output node), which is ~11–16 mm from the far IC
   sense pin → a phantom proximity miss. Exactly the tps59124-inductor scoring-model
   shape.

2. **PLACEMENT (open).** `_place_output_cap_row(cluster_output_caps=True)` chains the
   output caps tight to the inductor's VOUT pad (measured 1.5 / 6.6 mm at place time)
   **and freezes them** — but the **inductor itself is a soft anchor** and a later
   legalize/refine drifts it ~4 mm north toward the IC, STRANDING the frozen caps off
   the output node (final gap 8–14 mm). The freeze protects the caps but not the group.

## What shipped — the scoring re-anchor (correctness fix, gold-safe)

`score_datasheet_intent` now anchors an **output-node cap** (a cap whose net also
carries the inductor) to **whichever of {IC pin, inductor output} it is actually near
(min)**. Honest (the cap genuinely serves both electrical neighbours; min never
penalises a cap that's at the IC pin) and **monotonic** (min ≤ the old IC distance ⇒
no part can regress — which is why all gold/intent gates pass unchanged). Helper
`_inductor_anchor_on`; the `bc.ic_pin` branch now takes min with the inductor anchor.

- tps546c23 placement_score **0.653 → 0.669** (the rescued output cap C3: 11.3 → 8.7).
- Gold-safe: `test_corpus_pipeline` + `test_placement_suite` +
  `test_layout_considerations` (100) and `test_datasheet_intent` + `test_adp5052`
  (30) all green; the change only ever lowers a cap's measured distance.
- Test: `tests/test_output_cap_anchor.py` (min-anchor grades a rescued output cap to
  the inductor across seeds).

⚠ This is a **scoring-correctness** fix, not a better board — the placement is
byte-identical. It measures the (still sub-optimal) board correctly; it does not move
the caps closer. The standing lesson ("a scorer-only lever is suspect") is respected
here because the metric was genuinely wrong (wrong anchor), not because the score was
gamed — and it's bounded + monotonic + gold-validated.

## Dead end — freezing the inductor with its output caps (measured net-NEGATIVE)

Tried freezing the integrated-buck inductor together with its clustered output caps
(so the legalize/refine can't drift it off the frozen chain). It fixes the strand
(output caps tight) but **regresses the board overall: best-of-6 0.669 → 0.623** — it
pins the inductor at the cascade spot ~4 mm south of the legalizer's IC-SW-pin spot,
worsening the VIN-cap proximity + the hot-loop more than the output-cap tuck gains.
Reverted (no code left); recorded here. Per-seed: freeze 0.609–0.623 vs re-anchor-only
0.663–0.669 (`scratch/diag_seeds.py`).

## Placement bug FIXED — post-settle output-cap re-snap

The cascade-ordering problem (#2) is fixed by **re-chaining the output caps to the
inductor's SETTLED position after placement is final** — call `_place_output_cap_row`
a second time right after the refine (idempotent: same chain logic, the inductor's
final pad). The "re-chain post-legalize/refine" option from the original plan won out;
the "place inductor first" and "freeze inductor with caps" options were both worse
(the freeze pins L1 4 mm south of the legalizer's spot — net-negative, above).

**tps546c23 0.669 → 0.684** (best seed; the output caps C3/C4 leave the
proximity/compactness offender list entirely — eyeball
`renders/pcb/2026-06-27/tps546c23-resnap/`: the long south column is gone, caps tucked
at the inductor). Combined with the re-anchor: **0.653 → 0.684**.

**Gating (two guards, both load-bearing):**
- `cluster_output_caps` only ⇒ the gold `tight_decaps` path + every default build is
  byte-identical (100 corpus/placement/considerations tests green).
- **`not bridges` (no recognized half-bridge) ⇒ integrated converters only.** An
  external-FET buck's inductor is hard-seated + FROZEN at the FET SW node by
  `_place_half_bridges`, so it never drifts and its caps never strand; re-chaining them
  to that far standoff inductor DISTURBS the tuned commutation cluster — measured
  **tps59124 0.839 → 0.693** without this guard, restored to **0.839** with it.
  max38641 (integrated) holds at 0.957.

Tests: `tests/test_output_cap_anchor.py` (the re-snap leaves every output cap < 7 mm
from the inductor output; the min-anchor test stays a latent guard — it activates only
if the strand returns) + the 100 corpus/placement gates + 22 board_placer tests green.

## Remaining tps546c23 misses (next, smaller)

With the output caps fixed, the residual offenders are the **VIN input caps** (C1/C2,
~6.7-8.2 mm from the VIN pin) + a couple bypass caps — an INPUT-cap clustering gap,
separate from the output-cap strand. The 10k resistor column also sits far NW. Side is
N/A (footprint mismatch). These are the next things to chase on this part.

Harnesses (gitignored, `kicad_mcp/scratch/`): `diag_tps546c23.py` (breakdown),
`diag_seeds.py` (per-seed), `diag_tps_caps.py` / `diag_pass.py` (placement instrument),
`diag_anchor.py` (grader anchor).
