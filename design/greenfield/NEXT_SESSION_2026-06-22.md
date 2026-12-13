# Greenfield constructive schematic — next-session kickoff (2026-06-22)

Read this first, then the `CONCLUSIONS.md` tail (the two newest 2026-06-20 entries:
crystal + opamp), then `RECOMMENDATION.md`. Supersedes `NEXT_SESSION_2026-06-21.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`, **HEAD `f1b4303`** (2 commits this session, pushed-local).
Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_<X>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a
parameterized MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH
geometry AND electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands — SIX fixtures, all netlist-WHOLE 0-lethal 0-HARD
| fixture | constructive lex | gold lex | build | motif(s) |
|---|---|---|---|---|
| bq25622_charger (QFN) | (0,0,4,6) | — | `build_bq.py spread` | decap fan / bridge |
| mcu_quad_decoupling (Conn_01x33) | (0,0,2,6) | (0,2,0,1) | `build_mcu.py` | bridge decap / pull |
| i2c_bidir_ports (Conn_01x05) | (0,0,5,2) | (0,0,0,1) | `build_i2c.py` | pullup bank |
| regulator_with_fb_and_indicator | (0,0,6,6) | (0,5,2,1) | `build_regulator.py` | fb_divider / indicator |
| **crystal_load_caps** (Conn_01x08) | **(0,0,2,2)** | (0,2,1,1) | `build_crystal.py` | **crystal_load_caps (NEW)** |
| **opamp_inverter** (Conn_01x08) | **(0,0,0,3)** | (0,0,0,0) | `build_opamp.py` | **opamp_inv_feedback (NEW)** |

crystal BEATS its gold on lethal+HARD; opamp is GOLD-LEVEL on lethal/HARD/SOFT (3 residual
cosmetics). Renders: `renders/final-20260620-crystal/`, `renders/probe4-20260620-opamp/`
(open the p.png).

## What this session did (2026-06-20 PM) — corpus growth, the #1 priority
Picked two REAL reference-design circuits and built them constructively; where the existing
vocabulary (decap/pull/divider/indicator) couldn't, that WAS the new motif.
1. **crystal_load_caps (commit 5a3e018)** — Y1 vertical between two adjacent OSC pins, a load
   cap on each leg to GND, balanced. The two-pins-bridged-by-a-part block is structurally new.
2. **opamp_inv_feedback (commit f1b4303)** — the first FEEDBACK-loop motif: Rin into the NINV
   junction, Rf from OUT back to NINV. Plus V+/V- `decap_vertical` decouplers, V_IN/PINV/OUT ports.

Both gate-clean; all four prior fixtures byte-unchanged (additive). Full findings in CONCLUSIONS.

## Reusable lessons banked this session
- **Subsystem-title-strip collision**: a power pin at the box-TOP edge (e.g. a connector's pin 1
  carrying VCC) pokes the auto-drawn `(name)` title strip → `label_over_annotation`. The lever is
  to make a real PART BODY (a cap/resistor, modelled accurately with the box margin) top the box,
  giving the title its headroom. crystal does this with `spread=12.7`; opamp gets it for free
  (Rf sits above the OUT pin). The HAND golds have NO subsystem box, so they never show this — but
  the constructive path DRAWS the box, so it's a real collision to design around, not a phantom.
- **Decouplers near NC pins**: a vertical decap hanging DOWN past unused pins trips
  `body_over_foreign_pin` — give it a big gap to clear the pin column (the gold's 12.7mm on the
  V- cap; the bottom-most supply pin can tuck tight since nothing is below it).
- **2-pin passive net order**: query-actual-pins + flip so pin1/pin2 land on the spec's nets —
  the netlist gate checks WHICH pin is on which net even for symmetric R/C.

## NEXT — priority order
1. ⭐ **Keep growing the corpus** (still the #1 lever — each new real circuit either confirms the
   vocabulary or reveals the next motif). Concrete targets, each likely ≥1 NEW motif, NO gold
   needed (the Class-1 gate validates correctness gold-free):
   - **gate driver** (half-bridge driver IC + boot cap + gate resistors)
   - **differential pair / instrumentation front-end** (mirror-symmetry motif)
   - **multi-IC power tree** — needs the multi-IC / rail-handoff primitive (currently single-IC
     only); the parked `dual_ldo_power_tree` probe is the natural first case.
   Method/discipline (settled): topology from datasheets / vendor reference designs (not scraped
   online schematics); hand-author a gold ONLY to certify Class-2 taste on a pattern you want
   human-level, and only if trusted + KiCad-native.
2. **Force-wire the regulator VIN/VOUT rails** to the IC pins (currently name-tied) + tighten the
   FB tap wire. Low risk, improves legibility.
3. **Residual cosmetics** (low value): opamp value-text grazes + the OUT structural-pin-label;
   crystal's far-Cvcc soft (structural separation tradeoff, mirrors the gold).
4. **Eventually**: wire the constructive pipeline in as sch_gd's intra-cluster PLACEMENT
   replacement (keep sch_gd grouping + hierarchy + detectors-as-gates). SIX fixtures now prove the
   motif library covers QFN + four connector classes + crystal + op-amp feedback. Lane/block
   assignment is still hand-coded per build_X.py — automating it is part of this step.

## Motif/placer inventory (experiments/greenfield_sch/)
- `motifs.py`: decouple_grid (radial), decouple_bridge_grid (bridge a VCC/GND pin pair),
  pull_resistor_grid, pullup_vertical, twin_pullup, indicator_chain, fb_divider, series_indicator,
  decap_vertical, gnd_pin_glyph, rail_marker, snap_parts_to_grid, _io_label_orient,
  **crystal_load_caps + _load_cap (NEW)**, **opamp_inv_feedback (NEW)**, destack_pwr_flags.
- `placer.py`: place_decoupling (QFN fan-away), place_bridge_decoupling, place_pull_resistors,
  place_pullup_bank, place_perimeter, _bulk_cap.
- `harness.py`: measure() [all detectors → lex + render], electrical() [ERC + netlist==spec].
- builds: build_bq.py, build_mcu.py, build_i2c.py, build_regulator.py, **build_crystal.py (NEW)**,
  **build_opamp.py (NEW)**.

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry.
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
