# Greenfield constructive schematic — next-session kickoff (2026-06-25)

Read this first, then the `CONCLUSIONS.md` tail (the two 2026-06-20 entries: increment #3 and the
gate-drive/extends entry, newest last), then `RECOMMENDATION.md`. Supersedes
`NEXT_SESSION_2026-06-24.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`. Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/<script>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH geometry AND
electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands — ALL 6 loadable corpus fixtures auto-build netlist-whole

`build_auto.py <fixture>` recognises motifs from the spec NETLIST GRAPH and places them, NO
hand-coded build_X.py:

| fixture | auto lex | netlist | notes |
|---|---|---|---|
| i2c_bidir_ports | (0,0,5,3) | whole | connector + pullup bank |
| mcu_quad_decoupling | (0,0,3,6) | whole | bridge decaps, 33-pin |
| regulator_with_fb_and_indicator | (0,0,7,9) | whole | fb_divider + series_indicator |
| **mosfet_gate_drive** | **(0,0,1,1)** | whole | **gate-drive recogniser + real 2N7002 — beats the hand build** |
| crystal_load_caps | (0,1,1,3) | whole | crystal block; 1 HARD value-text graze |
| bq25622_charger | (0,5,8,8) | whole | indicator chain; 5 HARD = right-edge co-pack |

Recognisers in `auto.py analyze`: appendage classifier (decap/pull/port/gnd/rail) + graph detectors
for crystal / indicator (chain & series) / fb_divider / **MOSFET gate drive**. The gate-drive
detector swaps Q's connector stub to a real N-MOSFET (`build_auto`), enabled by the product-side
`(extends ...)` resolver shipped this session (symbol_lib `b4dddc0`, on phase19-krt-closure-kickoff).

## ⭐ NEXT — in rough order of payoff

1. **bq right-edge decap↔pull CO-PACKING** (the only remaining HARD on a 0-lethal fixture — 5 HARD):
   the +3V3 pulls graze the right-edge VBUS/PMID decaps. 2D problem on ONE shared edge — VERTICAL
   pulls at base_x=lane (twin_pullup) coordinated with the decap fan + the indicator (they share
   bq's right edge). The radial signal_lane_x push SHORTED before (CONCLUSIONS 2b) — don't retry
   the 1D push. This is the last fixture not at gold-level lethal+HARD.
2. **Multi-IC rail-handoff recogniser** (the last motif class with no detector): two regulators
   where IC-A's output net == IC-B's input net → inter-stage rail + per-stage motifs. powertree is
   an AUTHORED spec (build_powertree), NOT `golden.load_spec`-able — first author a loadable fixture
   (or a load shim) so build_auto can run it, then add the detector. With the LM317 ADJ divider
   (`lm317_adj_divider`) + the fb_divider detector already present, much of the machinery exists.
3. **Named real parts end-to-end**: the extends resolver now lets the catalog resolve `2N7002`,
   `LM358`, `AMS1117`, etc. Consider (a) emitting the DERIVED 2N7002 symbol in the gate-drive (real
   part number, not the generic Q_NMOS_GSD), and (b) a recogniser that picks a named LDO/op-amp when
   the spec names one. The opamp_inv_feedback motif + a real LM358 would be a clean demo.
4. **Validate-at-scale**: run auto.py on a real multi-subsystem board (a solar_charger cluster) —
   the first test of the recogniser on a board it wasn't shaped around.
5. **crystal 1 HARD** (low priority): a value-text graze in the tight Y1 column; within 1 of the
   hand build. Only worth it if chasing a fully-clean corpus.

Method (unchanged): each detector is a small graph query in `analyze` that, on a match, REMOVES the
involved passives from `unhandled` + appends a higher-level plan entry `_place_anchor` dispatches
(add the kind to BOTH the dispatch AND the `motifs` filter — a gate-drive bug this session was
forgetting the filter). Gate every fixture with `build_auto.py` on netlist == spec + geometry
detectors; the bar is 0-lethal/0-HARD matching (or beating) the hand build. ALWAYS open the PNG.

## Files (experiments/greenfield_sch/)
- `auto.py` — recogniser (`analyze`: appendage classifier + crystal/gate_drive/indicator/fb_divider
  graph detectors) + placement dispatch (`_place_anchor`, `_standalone_bulk_fan`, `_lane_gap`) + the
  real-MOSFET swap in `auto_build`. `build_auto.py` — runner (single-anchor subsystem fold).
- `motifs.py` — the motif library (nmos_low_side_switch/indicator_chain/series_indicator/fb_divider/
  crystal_load_caps/lm317_adj_divider/decouple*/pull*/...).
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
