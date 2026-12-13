# sch_gd — P1: ship the signal_bus legibility win deterministically (pin_anchor bus override)

**Date:** 2026-06-08  **Branch:** `sch-gd-decrowd` (worktree `~/sch-gd-overlay`)
**Kickoff:** `design/sch_gd_next_session_kickoff_2026-06-08.md` (P1)

## The win
On `signal_bus_crossing` a 4-bit data bus (D0-D3) runs MCU `U1` → 4 series-termination
resistors `R1-R4` → DAC `U2`. The VLM (PR SR-44 review) preferred the **`pin_anchor`**
layout — R1-R4 stacked in pin order making a clean parallel bus — over the default's
**2×2 resistor scatter**. The geometric selector never takes pin_anchor (it only raises
honest area, EXPERIMENT E1). P1 reproduces the VLM's verdict deterministically.

## What the kickoff hypothesised — and why it was WRONG
The kickoff proposed reusing the `sch-gd-bend-penalty` **detour-span** proxy
(`_max_wire_tree_span`) and gating a pin_anchor override on it: "default span high,
pin_anchor span low." **Measured the opposite:**

| combo (signal_bus) | max wire-tree span | cosmetic | overlay | crossing |
|---|---|---|---|---|
| `{}` (default) | — | 4 | 2 | 0 |
| `{connection_aware_orient}` (ships today) | **43.2** | 5 | 0 | 0 |
| `{orient, pin_anchor}` | **78.7** | 9 | 0 | 0 |

pin_anchor **raises** span 43→79 and cosmetic 5→9. Root cause (geometry probe): the
clusters are placed far apart — `U1`↔`U2` ≈ **107 mm** under pin_anchor (84 mm default)
vs the human gold's **58 mm**. pin_anchor pulls R1-R4 to one column (x≈146, toward U1),
which shoves the dac cluster right (U2→x≈210), so all four D_T bus wires stretch ~64-78
mm. The default scatter "cheats" by keeping R1/R2 near U2, so no single net is maximal.
With the clusters this far apart, **any** aligned R-column has long bus wires (gold avoids
it only by placing the clusters closer — a placement-distance property, not pin_anchor's).

So the detour-span regression is **real**, not a metric blind spot. Detour-span is the
wrong proxy (anti-correlated). Receiver-anchoring (R→U2) just mirrors the long wires onto
the D side — also no win.

## The proxy that DOES separate it: bus scatter (alignment)
The legibility the VLM saw is **bus alignment** (R1-R4 collinear, in pin order = a
readable parallel bus), not wire length. The deterministic proxy is the
**min-axis-spread of an adjacent-pin signal-resistor group** (`_signal_bus_scatter`):

- bus group = ≥2 two-pin resistors whose one net is exactly `{R, one ≥3-pin IC}` (the
  pin_anchor target set), anchored to the SAME IC on **consecutive** pins;
- proxy = `min(x_spread, y_spread)` of the group's R centers — ~0 when aligned in one
  column/row, large when scattered.

Measured across the corpus (default → pin_anchor):

| fixture | bus group | adjacent? | proxy default→pin_anchor | fires? |
|---|---|---|---|---|
| **signal_bus** | U1 [1,2,3,4] n=4 | **yes** | **31.8 → 0.0** | **✓** |
| opamp | none | — | — | no bus |
| crystal_load / crystal_rotated / dual_ldo | none | — | — | no bus |
| bq25622 | U1 [12,13] | yes | 0.0 → 0.0 | already aligned |
| four_sided | U1 [1,4] | **no** | 0.0 → 0.0 | non-adjacent |
| mcu | U1 [2,32] | **no** | 1.2 → 0.0 | non-adjacent (+ already pin_anchor via comb) |

Only signal_bus has a real ≥2 **adjacent**-pin bus that goes scattered→aligned. The proxy
measures real legibility (alignment), NOT "pin_anchor is on" — a hand layout that aligns
the bus reads 0 too. The **adjacency** requirement is what makes it mean "bus" (parallel
nets), excluding mcu's `[2,32]` / four_sided's `[1,4]` unrelated pairs structurally.

## The override (mirrors the comb / orient overrides)
`_select_lever_combo`, after the comb override, lazily tries `{**chosen, pin_anchor:True}`
when `_signal_bus_scatter(chosen) > 10 mm`, and accepts ONLY if the bus lands aligned
(`≤ 5 mm`) with **no regression** in: lethal, HARD, faithful overlay-short, faithful
diff-net crossing (incl. wire×stub), geometry.wires crossing, or the exemption-free
wire-on-pin/-body family (wofp/wops/wtb/wob). Soft/cosmetic IS allowed to rise — the
report-only Tier-2 trade, **exactly** the comb's soft 7→12 on four_sided.

`{orient, pin_anchor}` on signal_bus is electrically + faithfully clean:
`lethal/HARD = (0,0)`, overlay 0, diff-net crossing 0, net-blind collinear 2 (= the orient
floor, unchanged), through_body/on_body/foreign_pin/pin_stub/no_connect all 0. So every
scorecard hard gate and scaffold ceiling holds; only report-only cosmetic (5→9) and the
unscored wire length move.

### The honest trade (for the reader / reviewer)
The shipped layout is **visually tidier (aligned parallel bus) but has longer bus wires**
than the scatter, because sch_gd places the two clusters ~107 mm apart. The VLM judged the
alignment worth the wire length; the deterministic gates confirm it introduces no
electrical/faithful/visual-short defect. The remaining gap to the *gold* profile (tidy AND
short) is **cluster compaction** (gold = 58 mm apart) — a placement-distance fix, out of
scope for a pin_anchor override. If a future pass compacts the clusters, the bus stays
aligned and the wires shorten automatically.

## Validation
- `_select_lever_combo` picks: signal_bus → `{connection_aware_orient, pin_anchor}`; the
  other 7 unchanged (override no-ops where the proxy is ≤ trigger).
- Other-7 byte-identity: canon_compare of `run_on_spec` output, before vs after.
- Gates: `test_pin_anchor_bus_override.py` (proxy + override), scorecard, scaffold.

## Files
- `glue.py`: `_signal_bus_scatter` + `_BUS_SCATTER_TRIGGER_MM`/`_BUS_ALIGNED_CEIL_MM` +
  the override block in `_select_lever_combo`.
- `tests/test_pin_anchor_bus_override.py`.
- Oracles (scratch, gitignored): `pin_anchor_override_oracle_20260608.py`,
  `pin_anchor_probe_signalbus_20260608.py`, `bus_scatter_proxy_20260608.py`,
  `pin_anchor_gold_probe_20260608.py`.
