# Kickoff 1 — E-A1: density fan-down placer (greenfield)

**Goal.** On a saturated IC edge, stop stacking pull-ups/indicators radially on adjacent
pins (they pile). Place them as a **vertical column displaced outboard** — one shared rail
glyph, resistors fanned at a computed pitch — the solar_charger drawing. Unblocks the u3/u5
right-edge banks; lets reconciled u3 lay out R7/R8/D5/D6.

**Read first:** `io_labels/EXPERIMENTS.md` §"Track A / E-A1" (the spec) and §"E-A0" (already
shipped — GND pulls drop rail-down; **do NOT re-derive pull-down orientation**).

## Where
- `auto.py` dispatch `_place_anchor` (~`auto.py:789-810`) routes pulls to
  `place_pullup_bank` / `twin_pullup` / `place_pull_resistors`; the saturated path is
  `place_single_edge_spread` (`placer.py:583`), gated by `oversubscribed_edges`
  (`placer.py:573`).
- New: `place_pullup_fan` in `placer.py` (sibling of `place_pullup_bank:295`), dispatched
  when the density test fires.

## Mechanism (the oracle)
Per IC edge, `n = count(pull-ups/indicators on the edge)`. When a fixed-gap bank would
collide (n high, or measured label/glyph overlap > 0):
- `span = |y(top pin) − y(bottom pin)|`; `pitch = max(min_R_pitch, span / max(1, n−1))`;
- column x = `T_x + o·base_gap`; stack the N resistors vertically at `pitch`, each signal
  routed horizontally pin→column; **ONE shared rail glyph** at the column top;
- leave the label anchoring to E-A2 (agent 2) — emit at the pin tip for now; E-A2 moves it
  past the column. Coordinate the far-end x via the column geometry you set.

## Owns / don't touch
- **Edit:** `placer.py` (new `place_pullup_fan` + the spread/dispatch), `auto.py` dispatch.
- **Do NOT edit** `pullup_vertical`'s *label* emission (agent 2's E-A2 lives there) — compose
  at the placer level. **Do NOT touch** `motifs.py` label sites.
- `clutter_floor.py` DEBT: tighten only the rows you improve (u3/u5); whoever lands last
  reconciles the dict.

## Gate
- u5 right-edge pull bank reads as a clean column (eyeball vs `io_labels/renders/` +
  solar_charger crop); u3/u5 `clutter_floor` rows improve, none regress.
- **bq + i2c BYTE-IDENTICAL** (their dispatch branch must be unchanged — assert by hashing
  the serialized output before/after).
- netlist-whole (elec gate), no new crossings/shorts.

## Run (from `kicad_mcp/`)
```
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/clutter_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u5 ea1   # PNG path printed
.venv/bin/python -m pytest tests/test_solar_charger_regression.py -q
```
Open the PNG. Don't trust the lex tuple alone.
