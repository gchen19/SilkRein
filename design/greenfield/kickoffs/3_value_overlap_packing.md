# Kickoff 3 — Track 3a: value_overlap decap-column packing (greenfield)

**Goal.** Drive down the `value_overlap` clutter metric (cap value / reference strings
colliding with another annotation or a foreign body) — concentrated on the crowded decap
columns of u3/u5 (and crystal/regulator/rail_anode). This is **serializer field placement**,
NOT geometry — it composes cleanly with E-A1/E-A2 (different file).

`value_overlap` = `annotation_over_annotation` + `annotation_over_foreign_body` +
`label_over_annotation` (see `clutter_floor.py:_VALUE_OVERLAP`).

## Where
`authoring/sch_gd/serialize.py` — the **occupancy-aware Reference/Value placement**
(~`serialize.py:685`, "Occupancy-aware Reference/Value placement"). It searches the four
body sides + a stack-below-Reference slot for each part's ref/value text. The overlaps
remain where a crowded column leaves no clear side (e.g. u4 `C21`/`0.1uF`; u3's BQ-body
region: `470`/`5.23K`/`R29` over the IC body).

## Mechanism (suggested)
- Extend the occupancy search: when all four sides + stack-below are blocked, allow a
  longer outward offset (push the value text further along the clear axis) before falling
  back to the colliding default — i.e. don't give up at the first ring.
- Consider the OTHER appendages' value boxes as occupancy too (a decap column's stacked
  values currently each pick locally; pack them as a group so adjacent values stagger).
- Keep it deterministic + grid-native (the floor is seed-checked).

## Owns / don't touch
- **Edit:** `serialize.py` field-placement only. Do NOT touch `placer.py` / `motifs.py`
  (agents 1, 2) or the IR.
- `clutter_floor.py` DEBT: tighten only `value_overlap` rows you improve.

## Gate
- u3/u5/crystal/regulator `value_overlap` rows shrink; **NO regression** on any other
  fixture or metric (label_in_body/over_pin unchanged — you're only moving value/ref text).
- The 7 synthetic fixtures: ideally byte-identical OR strictly-fewer overlaps (hash-check;
  a field-only move can shift bytes — verify no NEW overlap via the floor, not just bytes).
- Run the diag detectors + open the PNG (field moves are exactly what the eyeball catches).

## Run (from `kicad_mcp/`)
```
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
.venv/bin/python -m pytest tests/test_solar_charger_regression.py -q
```
⚠ `serialize.py` is shared product code (not a greenfield experiment file) — re-run the
sch_gd gate train if you touch anything beyond field placement. Scope tightly to the
occupancy search; the broader serializer is load-bearing for every fixture + golden.
