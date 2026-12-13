# SR-828 — `_project_nonoverlap` order independence: measured, and declined for now

**Date:** 2026-08-23 · **Base:** `main` @ `f6bdaf93` · **Issue:** SR-828 (gate: SR-832)

## TL;DR

The one-line fix works and clears the SR-832 census on its own. It is still not
shippable alone, because it re-bases the corpus: 40 of 100 emit goldens move and
the L6 legibility floor rises on 6 of 33 fixtures **including a new lethal**.
Every order-independent variant measured lands a lethal somewhere. A control run
shows why: the committed floor baseline is itself substantially an artifact of
the arbitrary sweep order, so there is no "clean" canonical order to switch to.

**SR-828 needs a paired floor re-baseline lane, not a silent re-record.**

## The defect

`kicad_mcp/authoring/sch_gd/layer1_geometry/placement.py::_project_nonoverlap`
sweeps body-box pairs Gauss-Seidel — `_split_push` mutates `pos` in place, so
each pair reads what earlier pairs wrote. `refs = list(pos)` takes **dict
insertion order**, so the pair order, and therefore the layout, is a function of
how the caller happened to build the dict.

`_project_alignment` right above it already sorts its members for exactly this
reason (SR-831).

## Census (the SR-832 gate)

`tests/test_sch_gd_placement_order.py::test_solve_layout_node_order_independent`,
full 720-permutation census of the evidence shape (1 IC + 4 clustered decaps + 1 R).
Reproduced on current `main` — triage's numbers still hold after SR-864 landed.

| variant | distinct layouts | worst positional delta |
|---|---|---|
| A baseline (`list(pos)`, GS) | 50 | 34.780 mm |
| B `sorted(pos)`, GS | **1** | **0.000 mm** |
| C `sorted(pos)`, Jacobi | 1 | 0.000 mm |
| F geometric `(x, y, ref)` sweep, GS | 1 | 0.000 mm |

**SR-828 clears the whole node-order gate by itself** — it needs neither SR-827 nor
SR-829, contradicting the exit condition originally written into `ci_deselect.py`.

## Convergence proxy (why GS was preferred over Jacobi at first)

30 random clustered boards, N=6..30, counting body-box pairs still overlapping
after the fixed 80-iteration settle:

| variant | residual overlapping pairs | worst penetration |
|---|---|---|
| A baseline | 147 | 0.223 mm |
| B sorted GS | **133** | **0.060 mm** |
| C sorted Jacobi | 235 | 0.162 mm |
| D unsorted Jacobi | 238 | 0.162 mm |

Jacobi resolves every pair against stale positions, so a node in a cluster takes
every neighbour's full push at once and overshoots. **This proxy turned out not
to predict the floor** — see below. The floor is the oracle; the proxy is not.

## Corpus fallout — the part triage's 3-fixture probe missed

Byte-compare of the fast emit goldens at their recorded combos, variant B:
**40 of 100 goldens move** (6213 insertions / 5906 deletions).

<details><summary>the 40</summary>

adp5052, bq25622, bq25622_charger, bus_with_third_consumer, debug_header_bdm26,
diff_pair_mirror, four_sided_chip, instrumentation_amp, ldo_3v3_board, led_bank4,
lm2662, lmr33630, lt3045, lt8640, lt8640s, ltm4644, mcu_dec_bank,
mcu_decoupling_congestion, mcu_quad_decoupling, mosfet_gate_drive,
opamp_difference, opamp_differentiator, opamp_inverter, opamp_summing,
qspi_flash_bootsel, rc_snubber, series_vref, signal_chain_3block, timer_555_pwm,
tps25810, tps546c23, tps546c25, tps56a37, tps59124, tps61088, tps61235, tps65263,
tps7h4012, usb_front_end_c, usb_front_end_micro
</details>

### Legibility floor, variant B, full 33-fixture re-measure

Via `scripts/gen_legib_baseline.py` (the gate's own function, at each fixture's
shipped combo). Tiers are `(lethal, hard, soft)`.

| fixture | was | now | |
|---|---|---|---|
| adp5052 | (0, 0, 4) | (0, 2, 3) | ROSE |
| lm2662 | (0, 0, 0) | (0, 2, 0) | ROSE |
| mcu_decoupling_congestion | (0, 0, 0) | (0, 2, 0) | ROSE |
| tps59124 | (0, 1, 2) | (0, 3, 1) | ROSE |
| tps61088 | (0, 0, 1) | (0, 2, 0) | ROSE |
| **tps65263** | **(0, 3, 3)** | **(1, 2, 3)** | **ROSE — NEW LETHAL** (`wire_over_pin_stub`) |
| lmr33630 | (0, 0, 1) | (0, 0, 0) | fell |
| tps546c25 | (0, 1, 1) | (0, 1, 0) | fell |

`gen_legib_baseline.py` **REFUSED** the re-record. Correctly — this was not
blessed and the baseline on this branch is unchanged.

### Other canonical orders — all land a lethal somewhere

| variant | result |
|---|---|
| B `sorted(pos)` by ref, GS | 6 rises / 2 falls · **lethal on tps65263** |
| C `sorted(pos)` by ref, Jacobi | 2 rises / 3 falls (8 fixtures) · **lethal on tps61088** (0,0,1)→(1,1,1) |
| F geometric `(x, y, ref)` sweep, GS | **lethal on tps546c23** (0,0,0)→(1,3,0) — found only in the full 33-fixture run, the 8-fixture screen missed it |
| G geometric `(y, x, ref)` sweep, GS | no lethal, but **tps59124 (0,1,2) → (0,12,2)** |
| K largest-body-area first, GS | mcu_decoupling_congestion still rises to (0,2,0) |

Note F: an 8-fixture screen said "3 rises, no lethal"; the full corpus found the
lethal on a fixture the screen never touched. **Screen subsets do not adjudicate
this change — only a full 33-fixture floor run does.**

## The control that explains all of it

Run the sweep in **reversed insertion order** — no fix, still order-dependent,
just a different arbitrary order that main's own (absent) contract permits:

| fixture | committed | reversed | |
|---|---|---|---|
| adp5052 | (0, 0, 4) | (0, 0, 4) | = |
| lm2662 | (0, 0, 0) | (0, 0, 0) | = |
| mcu_decoupling_congestion | (0, 0, 0) | (0, 1, 0) | ROSE |
| tps59124 | (0, 1, 2) | (0, 6, 2) | ROSE (1 hard → 6) |
| tps61088 | (0, 0, 1) | (0, 0, 0) | fell |
| tps65263 | (0, 3, 3) | (0, 2, 3) | fell |

**4 of 6 fixtures move on a pure reorder.** The committed floor baseline is not a
robust property of the corpus — it substantially encodes one arbitrary iteration
order. That is exactly SR-832's thesis, now measured on the floor rather than on a
synthetic toy.

## Recommendation

1. **Do not** land SR-828 as a standalone one-liner with a silent golden/floor
   re-record. The floor rises are real defects in the emitted sheets even if
   their *baseline* was luck, and one of them is lethal-tier.
2. Land it paired with a floor re-baseline lane that renders and adjudicates
   each rise against the SR-878 bar (`--bless-up` + render + named cause).
3. The candidate variant, when that lane exists, is `refs = sorted(pos)` — it is
   the smallest change, matches `_project_alignment`'s SR-831 precedent, and is the
   only variant that also *improves* the residual-overlap proxy over baseline.
4. Worth trying first in that lane: fixing SR-829 (the discontinuous
   least-penetration branch) **before** pinning the order. Several of the rises
   look like a pair flipping which axis it resolves on; a continuous branch may
   make the corpus far less sensitive to the order, which would shrink the
   re-baseline this lane has to adjudicate.

The fix itself, for whoever picks that lane up:

```python
# placement.py::_project_nonoverlap
-    refs = list(pos)
+    refs = sorted(pos)
```

## Status

`SR-832`'s gate stays deselected, with its exit condition corrected in
`.github/ci_deselect.py`. SR-827 and SR-829 remain open and independent; note that
**after SR-828 lands, SR-829 will have no gate of its own** — the node-order census
is already green under any order-independent variant.
