# Next session — E-A2 (label-at-far-end), my items (greenfield-sch-motifs)

Branch MERGED (`27915d8`): io-label suppression (E-B1a/B1b) + E-A0 (GND pulls
rail-down) + my DC-DC bridge / rail-anode toy / floater metric / u3 reconciliation
(opt-in, default OFF). Both floors green. Source of truth: `io_labels/EXPERIMENTS.md`.

Two agents co-working; ownership split (other agent's hand-off):
- **THEM:** E-A1 = density fan-down placer (`place_bridge_decoupling` /
  `place_single_edge_spread` / `twin_pullup` lineage). Builds on E-A0 — GND pulls
  already drop rail-down, so DON'T re-derive pull-down orientation.
- **ME:** E-A2 = label-at-far-end (below).

## E-A2 — anchor KEPT pull/IO labels at the OUTBOARD end of the signal wire

Suppression (B1a/B1b) dropped the *spurious* labels; the ones that REMAIN are
human-meaningful named signals (`TPS25810_FAULT_N`, `LD_DET_N`, `UFP_N`, `POL_N` on
u5's right-edge pull bank; `nRESET`/`BOOT0`; etc.). They still graze the pin name / R
body because anchored AT the pin (`at=T`). E-A2 moves them PAST the R.

- **Where:** `motifs.py` `pullup_vertical` (its two `_io_label_orient` label sites) +
  `pull_resistor_grid`. Signal wire = `T → knee → R.signal_pin`; extend ONE segment
  past the R into open space, anchor the label there (where solar_charger draws
  `TPS25810_FAULT_N`).
- **Mechanism:** after R placed, `L = R_far + clearance` along the outward axis; add a
  short same-net stub `R.signal_side → L`; emit `LabelGlyph(at=L, …)` with the outward
  justify instead of `at=T`. Label now lives beyond the whole appendage → no
  `label_inside_body`, no `label_over_pin`.
- **Gate:** u5 FAULT/LD_DET/UFP/POL `label_in_body`+`label_over_pin` → 0; NO new
  wire-crossing/short (stub on the existing outward axis — check the crossing/short
  detectors); i2c/mcu/bq BYTE-IDENTICAL (assert); netlist-whole. Tighten cleared
  clutter_floor debts.
- **Coordinate:** the far-end x depends on the R-column geometry → E-A2 is cleanest
  AFTER E-A1's fan-down sets the column. Sequence: E-A1 (column) → E-A2 (labels). If
  working before E-A1, target the current column x and re-tune after.
- **Track C bonus:** E-A2 likely closes the irreducible `SDA/SCL/INT` at-pin graze for
  free — re-measure before spending separate effort.

## Then — flip u3 reconciliation default-ON (own step, AFTER E-A1)

`build_subspec(reconcile=True)` is verified (u3 STAT/CE merged → R7/R8 placed pulls,
D5/D6/R30 a real indicator, floater 8→6). OFF now because (1) w/o fan-down the
saturated edge floats the LEDs → ~7 UNCONNECTED, and (2) it shifts clutter counts.
Per the other agent's note: flip it as its OWN step after E-A1, then re-baseline BOTH
floors — oracle u3 `floating_unplaced_part` 8→6; clutter u3 to the reconciled+placed
values (re-measure). Verify u2/u4/u5 unchanged + solar regression green.

## Backlog (lower)
- `value_overlap` decap-column packing (u5/u3) — mostly serialize field placement, low ROI.
- Broader recogniser/motif coverage (new part types).

## Gates (run from kicad_mcp/)
```
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u5 <lbl>   # --reconcile to demo
.venv/bin/python -m pytest tests/test_solar_charger_regression.py -q
```
ALWAYS open the PNG + run the diag detectors (clutter is SOFT/HARD, not the production
lex). Don't trust the lex tuple alone.
