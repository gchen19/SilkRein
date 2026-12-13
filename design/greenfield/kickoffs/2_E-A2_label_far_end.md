# Kickoff 2 — E-A2: label-at-far-end (greenfield)

**Goal.** Suppression (E-B1a/B1b) dropped the *spurious* labels; the ones that REMAIN are
human-meaningful named signals (`TPS25810_FAULT_N`, `LD_DET_N`, `UFP_N`, `POL_N` on u5's
right-edge bank; `nRESET`/`BOOT0`; …). They still graze the pin name / R body because
anchored AT the pin (`at=T`). Move them PAST the R, where solar_charger draws them.

**Full spec already written:** `../io_labels/NEXT_E-A2_label_far_end.md` — read it; this is
the one-screen summary.

## Where
`motifs.py` — `pullup_vertical` (its two `_io_label_orient` label sites, ~`motifs.py:1351`
and `:1385`) + `pull_resistor_grid` (`:1473`). Signal wire = `T → knee → R.signal_pin`.

## Mechanism
After the R is placed, compute `L = R_far + clearance` along the outward axis; append a
short **same-net stub** `R.signal_side → L`; emit `LabelGlyph(at=L, …)` with the outward
justify instead of `at=T`. Label now lives beyond the whole appendage → no
`label_inside_body`, no `label_over_pin`.

## Key fact (why this parallelizes with E-A1)
The label anchors **relative to its own R** ("one segment past it") — geometry-agnostic, so
it composes with whatever column E-A1 builds. Work against the CURRENT placement now; if
E-A1's column spacing lands later, a 1-commit clearance re-tune is all that's needed.

## Owns / don't touch
- **Edit:** `motifs.py` `pullup_vertical` / `pull_resistor_grid` **label sites only**.
- **Do NOT touch** `placer.py` dispatch (agent 1's E-A1) or `pullup_vertical`'s placement
  geometry (the R pose) — only the label anchor + its stub.

## Gate
- u5 FAULT/LD_DET/UFP/POL `label_in_body` + `label_over_pin` → 0; tighten those
  `clutter_floor` rows.
- NO new wire-crossing/short (stub on the existing outward axis — check the crossing/short
  diag detectors).
- **i2c / mcu / bq BYTE-IDENTICAL** (assert by hashing serialized output).
- netlist-whole. **Track C bonus:** re-measure the `SDA`/`SCL`/`INT` at-pin graze — E-A2
  likely closes it for free.

## Run (from `kicad_mcp/`)
```
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u5 ea2
.venv/bin/python -m pytest tests/test_solar_charger_regression.py -q
```
Open the PNG. Don't trust the lex tuple alone.
