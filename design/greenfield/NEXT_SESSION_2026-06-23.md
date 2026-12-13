# Greenfield constructive schematic — next-session kickoff (2026-06-23)

Read this first, then the `CONCLUSIONS.md` tail (the 2026-06-20 entries, newest last), then
`RECOMMENDATION.md`. Supersedes `NEXT_SESSION_2026-06-22.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`, **HEAD `ef2ee70`** (10 commits this arc, pushed-local).
Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/<script>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH geometry AND
electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands

### Motif library — EIGHT fixtures, all netlist-WHOLE, 0-lethal, 0-HARD
| fixture | lex | build | notes |
|---|---|---|---|
| i2c_bidir_ports | (0,0,5,2) | build_i2c.py | connector + pullup bank |
| mcu_quad_decoupling | (0,0,2,6) | build_mcu.py | 33-pin, bridge decaps |
| regulator_with_fb_and_indicator | (0,0,6,6) | build_regulator.py | fb_divider + series_indicator |
| bq25622_charger | (0,0,4,6) | build_bq.py spread | QFN, twin pullups, indicator |
| crystal_load_caps | (0,0,2,2) | build_crystal.py | balanced crystal (beats gold) |
| opamp_inverter | (0,0,0,3) | build_opamp.py | feedback loop (gold-level) |
| gate_driver (mosfet_gate_drive) | (0,0,1,3) | build_gatedrive.py | **REAL MOSFET** Q_NMOS_GSD |
| LM317 power tree | (0,0,0,2) | build_powertree.py | **REAL LM317** + rail handoff |

Status montages: `renders/status-20260620-montage_A_fixtures.png` (all 8),
`renders/status-20260620-montage_B_auto.png` (the auto-builds).

### Automation (auto.py + build_auto.py) — the spec → plan → emit path
`build_auto.py <fixture> [label]` recognises motifs from the spec NETLIST GRAPH and places them,
NO hand-coded build_X.py. Status:
- **SELECTION solved + self-delimiting** corpus-wide: every connector/QFN fixture classifies its
  decaps/pulls/ports/gnds/rails correctly; the `unhandled` list cleanly names what it declines.
- **PLACEMENT clean** for every anchor topology's decaps + pulls + ports:
  - i2c (simple connector): **(0,0,5,3)** auto — no build_i2c.py.
  - mcu (dense 33-pin connector): **(0,0,3,4)** auto — matches hand on lethal+HARD, no build_mcu.py.
  - bq (multi-side IC / QFN): decaps now FAN via place_decoupling — **(0,6,9,7)**, netlist NOT whole
    only because its indicator LED is unhandled (see below).

auto.py structure:
- `analyze(spec, parts, cat)` → recognises appendages (decap/pullup/gnd/port/rail) + `unhandled`.
  Cap-to-GND on any anchor net = decoupler; R from rail/GND to an anchor signal pin = pull. Decaps
  spread across a rail's power pins (nearest-available from at_mm; leftover → bulk on a connector).
- `_place_anchor` → DISPATCH on topology: multi-side IC (n_edges≥2) → place_decoupling; dense
  single-row connector → place_bridge_decoupling; simple → standalone/vertical. Decaps FIRST, then
  pulls (bank for 2+ consecutive same-rail pins; else individual vertical, auto-shifted off decaps).

## ⭐ NEXT — increment #3: bespoke recognisers for the MULTI-PART motifs
The recogniser only handles single 2-pin appendages (decap/pull). The motifs that span 2+ coupled
passives fall through as `unhandled`, so their fixtures still need a hand build_X.py — AND it's
exactly what leaves bq's D1 floating in its own box. Add graph-pattern detectors in `analyze` that
emit the EXISTING bespoke motifs. In rough order of payoff:

1. **Indicator chain** (unblocks bq + regulator): a resistor whose mid-net also carries a Device:LED
   whose other pin is GND → `series_indicator` (IC-pin-driven) or `indicator_chain` (rail→R→tap→LED→
   GND). Detect: R.netA on an anchor pin, R.netB == LED.netX, LED.other == GND.
2. **FB divider** (unblocks regulator + the LM317 path): two resistors Rtop/Rbot sharing a MID net
   that lands on an anchor FB/ADJ pin, with Rtop's other end on an output rail and Rbot's other end
   on GND → `fb_divider` (or `lm317_adj_divider` when the IC pin is named ADJ / the part is a
   regulator). Detect the 2-R series through a tapped anchor pin.
3. **Crystal load caps** (unblocks crystal): a Device:Crystal between two adjacent anchor pins + a
   Device:C from each crystal node to GND → `crystal_load_caps`.
4. **MOSFET gate-drive / low-side switch** (unblocks gate_driver): a MOSFET (3-pin, G/S/D) with
   GPIO→Rg→gate, Rpd gate→GND, source→GND, drain→load chain → `nmos_low_side_switch`. Needs
   real-symbol pin-role detection (gate/source/drain by pin NAME, not number).
5. **Multi-IC rail handoff** (unblocks powertree): two regulators where IC-A's output net == IC-B's
   input net → the inter-stage rail + per-stage motifs.

Method: each detector is a small graph query in `analyze` that, on a match, REMOVES the involved
passives from `unhandled` and appends a higher-level plan entry; `_place_anchor` (or a new
`_place_motif`) dispatches it to the existing motif. Gate every fixture with `build_auto.py` on
netlist == spec + the geometry detectors; the bar is 0-lethal/0-HARD matching (or beating) the
hand build. Validate against the hand build_X.py outputs (same lex family).

### Also on the list (lower priority)
- bq QFN decap↔pull CO-PACKING on a shared edge: the right-edge +3V3 pulls graze the right-edge
  VBUS/PMID decaps. The radial signal_lane_x push SHORTED (tried + reverted, see CONCLUSIONS 2b) —
  needs VERTICAL pulls at base_x=lane (the build_bq twin_pullup approach) coordinated with the
  decap fan. Do this WITH the indicator recogniser (they share bq's right edge).
- Real-parts unlock: a PRODUCT-side `extends`/multi-unit resolver in symbol_catalog/symbol_lib →
  named LDOs (MCP1700), real op-amps (LM358), etc. (Flat base symbols — Q_NMOS_GSD, LM317,
  Device:* — already work today; this is the named-part follow-on. User deferred it once.)
- Validate-at-scale: run auto.py on a real multi-subsystem board (a solar_charger cluster).

## Files (experiments/greenfield_sch/)
- `auto.py` — recogniser + placement dispatch (the automation core). `build_auto.py` — runner.
- `motifs.py` — the motif library (decouple/bridge/pull/pullup_bank/twin/indicator_chain/
  series_indicator/fb_divider/lm317_adj_divider/crystal_load_caps/opamp_inv_feedback/
  nmos_low_side_switch/cap_pin_to_gnd/_vert_2pin/destack_pwr_flags/...).
- `placer.py` — place_decoupling/place_bridge_decoupling/place_pull_resistors/place_pullup_bank/
  place_perimeter/_bulk_cap. `spreader.py` — signal_lane_x. `harness.py` — measure()+electrical().
- builds: build_{bq,mcu,i2c,regulator,crystal,opamp,gatedrive,powertree}.py.

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry.
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
5. Tap a rail only at a wire ENDPOINT (split the rail at the tap) — KiCad won't junction a wire
   interior (the powertree connectivity lesson).
