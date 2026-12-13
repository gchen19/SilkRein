# Greenfield constructive schematic — next-session kickoff (2026-06-26)

Read this first, then the `CONCLUSIONS.md` tail (the 2026-06-20 entries: increment #3, gate-drive
+ extends, bq co-pack, rail-handoff, and the TWO review-polish entries — newest last), then
`RECOMMENDATION.md`. Supersedes `NEXT_SESSION_2026-06-25.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code — EXCEPT the
one product change below, which is intentional and on a different branch).
Worktree `greenfield-sch-motifs` (PUSHED → origin, HEAD `2cca032`). Run from `kicad_mcp/`:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/<script>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH geometry AND
electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands — ALL 7 loadable fixtures auto-build netlist-whole; 6/7 0-lethal/0-HARD

`build_auto.py <fixture>` recognises motifs from the spec NETLIST GRAPH and places them, NO
hand-coded build_X.py. Montage: `renders/motif-structure-montage-montsrc-20260620.png`.

| fixture | auto lex | notes |
|---|---|---|
| i2c_bidir_ports | (0,0,4,3) | connector + pullup bank; bulk decap lifted clear of the bank |
| mcu_quad_decoupling | (0,0,3,5) | bridge decaps; BOOT0 (bottom pin) fans DOWN below the connector, VDD-up |
| bq25622_charger | (0,0,4,6) | QFN decap fan + twin pullups (lane) + indicator chain |
| crystal_load_caps | (0,1,1,3) | oscillator + standalone Cvcc; **1 HARD** = Y1-column value graze |
| regulator_with_fb_and_indicator | (0,0,3,6) | fb_divider + series_indicator; VIN/VOUT rails wired (stubs) |
| mosfet_gate_drive | (0,0,1,1) | gate-drive recogniser + real 2N7002 — beats the hand build |
| powertree (authored) | (0,0,1,1) | 2× LM317 rail handoff; adj_divider + output cap right of divider |

Recognisers in `auto.py analyze`: appendage classifier (decap/pull/port/gnd/rail) + graph detectors
for crystal / indicator (chain & series) / fb_divider / MOSFET gate-drive / **LM317 adj_divider**
(rail handoff). The gate-drive + powertree depend on the product-side `(extends ...)` resolver
(symbol_lib `b4dddc0`, on `phase19-krt-closure-kickoff`, PUSHED) — it flattens derived KiCad symbols
(2N7002, LM358, AMS1117…) so real part symbols resolve in the catalog.

### This session also closed (vs the 2026-06-25 handoff's NEXT list)
- bq right-edge co-pack ✓ — twin_pullup at a signal_lane_x lane clears the decap fan. (0,5,8,8)→(0,0,4,6).
- multi-IC rail-handoff ✓ — `adj_divider` (tapped pin named "ADJ") → `lm317_adj_divider`; build_auto
  `_load_spec` shim runs the authored powertree. (0,4,3,8)→(0,0,1,1).
- review polish ✓ (two rounds, from montage review) — regulator rails wired; powertree GND-down +
  output cap clear of the ADJ wire; i2c bulk decap lifted; mcu BOOT0 fans down VDD-up. Details below.

## ⭐ NEXT — in rough order of payoff
1. **PRODUCT — promote cross-net power-symbol overlap to HARD/lethal** in the verification tier.
   FINDING this session: a `GND` glyph overlapping a `+3V3` glyph IS detected (`inter_net_label_overlap`,
   "different nets") but tiered SOFT — lumped with cosmetic label overlaps. It's a real visual short
   and should gate. Our geometry-clean lex is currently BLIND to it (the i2c residual is one). Promote
   it so the floors catch these. (sch_gd verification, not the sandbox.)
2. **Named real parts end-to-end** — the extends resolver resolves 2N7002 / LM358 / AMS1117 etc. (a)
   emit the DERIVED 2N7002 in the gate-drive (real part #, not the generic Q_NMOS_GSD); (b) a recogniser
   that picks a named LDO/op-amp when the spec names one (opamp_inv_feedback + a real LM358 = clean demo).
3. **Validate-at-scale** — run auto.py on a real multi-subsystem board (a solar_charger cluster); first
   test on a board the recogniser wasn't shaped around. Expect new appendage/topology gaps.
4. **i2c residual** (1 cross-net SOFT) — the connector's OWN adjacent +3V3/GND power pins (2.54 mm
   apart) overlap glyph bodies. Structural (adjacent pins); a per-pin rail-stub-apart would fix it but
   wasn't worth the risk this session. Pairs naturally with #1 (once it's HARD, it's forced).
5. **crystal 1 HARD** (low priority) — Y1-column value-text graze; within 1 of the hand build.

## Placement logic worth knowing (added/changed this session — in `placer.py` + `auto.py`)
- **Pull-up below its IC pin** (mcu BOOT0): a bottom-half side pin keeps rail-UP (VDD up — the
  convention) but drops the WHOLE R into the open space BELOW the last pin, signal routed down
  (around-body), gap=5.08 so the drop leg clears the VDD glyph. Do NOT use rail-down (VDD-down reads
  wrong) and do NOT go leftward/radial (crams the pin-number column). Verified by render comparison.
- **GND-down decaps** (`place_decoupling(side_vertical=…)`): left/right-edge decaps stand upright
  GND-down — GATED to SPARSE ICs (≤4 pins, e.g. LM317). A dense QFN packs better FLAT; upright there
  REGRESSED bq (lethals). The taste-vs-density tension is real — gate it on edge density.
- **Regulator I/O cap on a divider pin** (`adj_divider`/powertree): the OUTPUT decap (decap on the
  sampled output net) is CLAIMED by the divider and hung DOWN one step PAST the divider (clear of the
  ADJ→junction wire). Don't let the decap placer fan it radially onto the divider.
- **Rail stubs**: a power pin tied by name should get a short WIRE stub to its rail symbol (a bare
  label on the pin tip reads as unwired). Used for the regulator VIN/VOUT.

Method (unchanged): each detector is a small graph query in `analyze` that, on a match, REMOVES the
involved passives from `unhandled` + appends a higher-level plan entry `_place_anchor` dispatches
(add the kind to BOTH the dispatch loop AND the `motifs` filter — forgetting the filter silently
leaves the parts at spec positions, unwired). Gate every fixture with `build_auto.py` on netlist ==
spec + the geometry detectors; the bar is 0-lethal/0-HARD matching (or beating) the hand build.
ALWAYS open the PNG — the lex is geometry-clean but blind to the cross-net glyph overlap (#1).

## Files (experiments/greenfield_sch/)
- `auto.py` — recogniser (`analyze`: appendage classifier + crystal/gate_drive/indicator/fb_divider/
  adj_divider graph detectors) + placement dispatch (`_place_anchor`, `_standalone_bulk_fan`,
  `_lane_gap`) + the real-MOSFET swap in `auto_build`. `build_auto.py` — runner (subsystem fold +
  `_load_spec` shim for authored specs like powertree).
- `motifs.py` — motif library (nmos_low_side_switch/indicator_chain/series_indicator/fb_divider/
  crystal_load_caps/lm317_adj_divider/cap_pin_to_gnd/twin_pullup/pullup_vertical[rail_down]/...).
- `placer.py` — place_decoupling[side_vertical]/place_bridge_decoupling/place_pull_resistors/
  place_pullup_bank/_bulk_cap. `spreader.py` — signal_lane_x. `harness.py` — measure()+electrical().
- `_montage_motifs_20260620.py` — tiles the auto renders into the review montage.
- builds: build_{bq,mcu,i2c,regulator,crystal,opamp,gatedrive,powertree}.py (hand refs; build_mcu now
  picks up the BOOT0 fan-down too — no longer byte-identical, but improved).

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry.
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
5. Tap a rail only at a wire ENDPOINT (split the rail at the tap) — KiCad won't junction a wire
   interior (the powertree connectivity lesson).
6. Decap GND points DOWN; pull-up VDD points UP — orientation is part of taste, not just position
   (the BOOT0 lesson). When clearance forces a move, move the BODY, keep the orientation.
