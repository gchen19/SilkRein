# SR-617 — chip thermal data, and the first check against a measurement

**Date:** 2026-07-26
**Issue:** SR-617 (follow-on to SR-592)
**Branch:** `feat/617-chip-thermal-data` (stacked on `feat/592-thermal-analysis`)

## What was missing

SR-592 shipped the **board** side: spreading over the real layer stack, per-layer
copper coverage, and the vias under each thermal pad. It accepted
`theta_jc_k_w` per part but nothing supplied it, so every result was a *pad*
temperature — which the tool said out loud, but which is not what a designer
needs.

## Deterministic parsing, not a model call

Thermal data is a small, highly regular labelled table, so this is a text parser
over `pdftotext -layout` — no API cost, and **no opportunity to invent a
value**. That last point drove the choice: vision/LLM extraction has been
observed fabricating plausible numbers from vendor PDFs, and a fabricated
thermal resistance is indistinguishable from a real one downstream.

Three dialects, taken from datasheets tracked in this repo:

| vendor | shape | wrinkle |
| --- | --- | --- |
| TI (`tps61235p`, `bq25622`, `tps25810`) | symbol-first table, one metric per line | — |
| ADI/Maxim (`max38640`) | prose rows, symbol parenthesised, value glued to unit | board condition is a *heading*; two package blocks in one section |
| ST (`stm32l431cc`) | one symbol column spanning many rows | package is printed *below* the value; 8 package variants |

### Three real bugs the vendor files exposed

1. **ST's package attribution was inverted.** Package follows the value, so a
   backward-only search tagged all eight variants `LQFP100`. Fixed by searching
   forward first, stopping at a blank line or the next metric.
2. **`µDFN` never matched.** NFKC folds U+00B5 to Greek mu, which Python counts
   as a word character, so `\b[QD]FN` failed — and a *distant* stray "WLP"
   mention won the nearest-heading tiebreak. The package regex now matches the
   mu prefix explicitly.
3. **`_packages()` de-duplicates by first appearance**, so "nearest heading
   wins" silently picked the *earliest* name. The backward search now walks
   line by line outward.

## What composes — the part that actually matters

A wrong number is a bad estimate; a wrongly-*composed* number is a silent
modelling error. So each value is stored with its **kind**, and
`composable_theta_jc()` refuses rather than guesses:

| kind | composable? | why |
| --- | --- | --- |
| `theta_jc_bottom` | **yes, preferred** | junction → exposed pad: the path heat actually takes into the board |
| `theta_jc_top` | yes, flagged | the heatsink path, not the board path |
| `theta_jc` (unqualified) | yes, flagged | vendor did not say top/bottom |
| `theta_jb` | fallback, flagged | its JEDEC ring-cold-plate fixture adds resistance we also model → over-counts |
| `psi_jt`, `psi_jb` | **never** | characterization *parameters*, not resistances |
| `theta_ja` | **never** | measured on a JEDEC board; already contains that board's spreading and convection |

ST publishes **only** θJA, so "no composable figure" is a first-class outcome,
not an error. That case is pinned by a test.

## The JEDEC cross-check — first gate against a measurement

Every gate in SR-592 compared one model to another. Vendor θJA is non-composable
but not useless: model the JEDEC board it was measured on, add the published
θJC, and the total should land on the published θJA.

Building it exposed a real error in my own board spec. I first set
`plane_coverage = 0.90` for JESD51-7 and the model under-predicted by 38–49 %.
JESD51-7 is *not* uniform: the outer layers are sparse 2 oz trace fan-out and
only the two inner layers are solid 1 oz planes. The sheet-conductance
equivalent is

```
[2*(70um*0.15) + 2*(35um*0.95)] / (2*70um + 2*35um) = 0.42
```

**Derived from the JESD51-7 copper specification, not fitted to any published
θJA.** With it:

| part | θJC used | published θJA | modelled | error |
| --- | --- | --- | --- | --- |
| TPS61235P | 1.6 (JC-bottom) | 28.7 | 26.6 | **−7.2 %** |
| BQ25622 | 42.1 (JC-top) | 60.1 | 65.4 | **+8.7 %** |
| TPS25810 | 4.2 (JC-bottom) | 39.3 | 28.5 | −27.4 % |
| STM32L431 | — | 42.0 | — | declined (no θJC) |

Two of three inside the ±25 % band the model claims, from an independently
derived board spec. **The residual is dominated by two inputs we are guessing**
— the exposed-pad size and the test board's via count. Both are package data,
which is SR-592's other named missing input, so a miss here is not necessarily a
board-model error. It is a coarse sanity gate, not a calibration, and
`jedec_cross_check()` says so in its return value.

## What shipped

* `kicad_mcp/datasheets/thermal_table.py` — parser, `ThermalData` with the
  composability rules, `jedec_board_spec()`, `jedec_cross_check()`.
* **`extract_chip_thermal_data_tool`** — harvest metrics from a PDF, with an
  optional JEDEC cross-check.
* **`analyze_thermal_tool`** — a dissipation entry may now carry
  `datasheet_pdf` (+ optional `package`); θJC is resolved automatically and the
  part's result carries `theta_jc_source` (value, kind, confident, reason). An
  explicit `theta_jc_k_w` always wins — the datasheet is a fallback, never an
  override.

End-to-end on solar_charger, all three outcomes visible at once:

```
U1  theta_jc=1.6   kind=theta_jc_bottom confident=True    T_j=86.35C
U2  theta_jc=42.1  kind=theta_jc_top    confident=False   T_j=82.08C   (flagged)
U3  theta_jc=0.0   kind=None            -> pad temperature, with reason
```

24 tests in `kicad_mcp/tests/test_thermal_data.py`; the SR-592 suite still passes
(56 total).

## Still open

1. **Exposed-pad geometry is not extracted** — it is the dominant residual in
   the cross-check and SR-592's remaining named input. `ExposedPad` already
   exists in `extraction/models.py`; wiring it in is the next lever.
2. **Test-board via count assumed** (9). Vendor thermal-board drawings state it.
3. **`rank_via_arrays` takes one coverage for all layers**, which is why the
   JEDEC board needs a hand-derived equivalent scalar. Per-layer coverage would
   remove that step.
4. **Board condition often absent on TI parts** — TI states JESD51 in a
   referenced app note, not the table, so `jedec_board` is `None` and the tool
   warns rather than assuming.
