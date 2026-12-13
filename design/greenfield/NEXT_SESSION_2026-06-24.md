# Greenfield constructive schematic — next-session kickoff (2026-06-24)

Read this first, then the `CONCLUSIONS.md` tail (the 2026-06-20 increment #3 entry, newest
last), then `RECOMMENDATION.md`. Supersedes `NEXT_SESSION_2026-06-23.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`. Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/<script>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH geometry AND
electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands — increment #3 DONE (multi-part recognisers)

`build_auto.py <fixture>` recognises motifs from the spec NETLIST GRAPH and places them, NO
hand-coded build_X.py. **5 of 6 loadable corpus fixtures now auto-build netlist-whole** (was 2):

| fixture | auto lex | netlist | notes |
|---|---|---|---|
| i2c_bidir_ports | (0,0,5,3) | whole | connector + pullup bank |
| mcu_quad_decoupling | (0,0,3,6) | whole | bridge decaps, 33-pin |
| bq25622_charger | (0,5,8,8) | whole | QFN + twin pulls + **indicator chain** (D1 handled) |
| crystal_load_caps | (0,1,1,3) | whole | **crystal_load_caps** + standalone Cvcc |
| regulator_with_fb_and_indicator | (0,0,7,9) | whole | **fb_divider + series_indicator**, 0-lethal/0-HARD |
| mosfet_gate_drive | — | NOT whole | cleanly DECLINES (3 unhandled) — needs real-parts unlock |

Increment #3 added THREE graph recognisers to `auto.py` `analyze` (indicator / fb_divider /
crystal) + placement dispatch in `_place_anchor` (lane-staggered motifs, deferred standalone
Cvcc, `_standalone_bulk_fan` for the regulator's 1-GND-pin connector). Sandbox-only — the 8 hand
builds are byte-unchanged (`git diff` = auto.py + build_auto.py). See CONCLUSIONS 2026-06-20 #3.

## ⭐ NEXT — in rough order of payoff

1. **Real-parts `extends`/multi-unit resolver** (PRODUCT-side, unblocks mosfet + named parts).
   The auto-loaded specs stub transistors/op-amps/named-LDOs as connectors because the catalog
   pin parser doesn't follow `(extends ...)` or multi-unit symbols (`2N7002`→0 pins, `LM358`→0).
   FLAT base symbols already work (Q_NMOS_GSD, LM317, Device:*). A `symbol_catalog`/`symbol_lib`
   resolver that follows `extends`/units unlocks: the gate-drive recogniser (`nmos_low_side_switch`
   needs real G/S/D pin-role detection by NAME), named LDOs (MCP1700), real op-amps. User deferred
   this once; it's now the main blocker for the last fixtures + real part numbers corpus-wide.
2. **Gate-drive recogniser** (after #1, or against build_gatedrive's real-MOSFET spec): a 3-pin
   MOSFET (G/S/D by pin NAME) with GPIO→Rg→gate, Rpd gate→GND, drain→load chain →
   `nmos_low_side_switch`. The fb_divider false-positive guard (top must sample the SAME anchor)
   already keeps the gate net from mis-matching as a divider, so adding this is additive.
3. **Multi-IC rail-handoff recogniser** (unblocks powertree): two regulators where IC-A's output
   net == IC-B's input net → inter-stage rail + per-stage motifs. powertree is an AUTHORED spec
   (build_powertree), not `golden.load_spec`-able — either author a loadable fixture or special-case.
4. **bq right-edge decap↔pull CO-PACKING** (the 5 remaining HARD): the +3V3 pulls graze the
   right-edge VBUS/PMID decaps. 2D problem on ONE shared edge — VERTICAL pulls at base_x=lane
   (twin_pullup) coordinated with the decap fan + the indicator (they share bq's right edge). The
   radial signal_lane_x push SHORTED before (CONCLUSIONS 2b) — don't retry the 1D push.
5. **Validate-at-scale**: run auto.py on a real multi-subsystem board (a solar_charger cluster).

Method (unchanged): each detector is a small graph query in `analyze` that, on a match, REMOVES
the involved passives from `unhandled` + appends a higher-level plan entry `_place_anchor`
dispatches. Gate every fixture with `build_auto.py` on netlist == spec + the geometry detectors;
the bar is 0-lethal/0-HARD matching (or beating) the hand build. Validate vs the hand build_X.py.

## Files (experiments/greenfield_sch/)
- `auto.py` — recogniser (`analyze`: appendage classifier + crystal/indicator/fb_divider graph
  detectors) + placement dispatch (`_place_anchor`, `_standalone_bulk_fan`, `_lane_gap`).
  `build_auto.py` — runner (single-anchor subsystem fold).
- `motifs.py` — the motif library (indicator_chain/series_indicator/fb_divider/crystal_load_caps/
  lm317_adj_divider/nmos_low_side_switch/decouple*/pull*/...).
- `placer.py` — place_decoupling/place_bridge_decoupling/place_pull*/place_pullup_bank/_bulk_cap.
  `spreader.py` — signal_lane_x. `harness.py` — measure()+electrical().
- builds: build_{bq,mcu,i2c,regulator,crystal,opamp,gatedrive,powertree}.py (hand refs).

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry.
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
5. Tap a rail only at a wire ENDPOINT (split the rail at the tap) — KiCad won't junction a wire
   interior (the powertree connectivity lesson).
