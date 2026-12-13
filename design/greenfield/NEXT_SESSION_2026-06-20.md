# Greenfield constructive schematic — next-session kickoff (2026-06-20)

Read this first, then the `CONCLUSIONS.md` tail (the 2026-06-19 PM entries, chronological),
then `RECOMMENDATION.md` (architecture). Supersedes `NEXT_SESSION_2026-06-19.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`, **HEAD `9f96ed6`** (7 commits this session, all pushed-local).
Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_<X>.py <label>
```

## Thesis (unchanged)
A constructive, composition-first schematic generator: emit each sub-circuit from a parameterized
MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH geometry AND electrical
correctness (ERC + netlist == spec) — not hill-climb a scorer.

## ⭐ Where it stands — three fixtures, all netlist-WHOLE
| fixture | constructive lex | gold lex | build |
|---|---|---|---|
| bq25622_charger (QFN, 4-sided) | **(0, 0, 4, 7)** | — | `build_bq.py spread` |
| mcu_quad_decoupling (Conn_01x33) | **(0, 2, 6, 15)** | (0,2,0,1) | `build_mcu.py` |
| i2c_bidir_ports (Conn_01x05) | **(0, 1, 5, 2)** | (0,0,0,1) | `build_i2c.py` |

lex = (lethal, hard, soft, cosmetic). **All three: 0 lethal, ELEC ok, netlist == spec.** bq is the
(0,0)-on-lethal+hard capstone; mcu/i2c are gold-LEVEL on lethal+hard (match the hand ref's hard
count). Renders: `renders/session-20260619-{BQ-spread,MCU,i2c}/p.png` (open them).

## What this session built (the connector-motif phase)
The QFN motifs (place_decoupling + twin_pullup) cram on single-row connectors. Built a connector
motif set, validated on mcu + i2c:
- **`placer.place_bridge_decoupling(ic, cap_specs, gnd_pins)`** — each decap BRIDGES its power pin
  and the nearest IC GND pin (decouple_bridge_grid): rail symbols collinear out past the cap, IC GND
  pin tied THROUGH the cap's GND node, no per-pin glyph cluttering the column. Auto-pairs nearest
  GND; depth-staggers caps on one pin; glyphs leftover GND pins; INLINES a pinless bulk cap beside
  the bridge on the first power pin (or, with no sibling, tucks it above via the `anchor` fallback).
- **`placer.place_pull_resistors(ic, specs, obstacles)`** — individual pull resistors, each shifted
  tangentially AWAY from the nearest placed decap on its edge (auto-derived direction). Pull-UP and
  pull-DOWN are the SAME motif inverted: only `rail_net` differs (VCC vs GND).
- **`placer.place_pullup_bank(ic, specs, rail_net)`** — N pull-ups on CONSECUTIVE signal pins fanned
  into an outward lane (each vertical, signal pin at the IC-pin height, stepped progressively out,
  rail up) instead of cramming radially. Built on pullup_vertical. (twin_pullup doesn't transfer:
  its shared rail crosses wires once the bank spans >2 pins.)
- Also (early session): bq dense-edge pierce killed (`_allocate_1d_away` — decap fans grow away from
  the edge centre toward the open corner); the **per-(net,pin) rail-glyph keying fix** (multi-pin
  power nets were fragmenting — invisible to the geometry gate, caught only by the netlist check).

KEY DISCIPLINE that paid off repeatedly: the ELEC/netlist gate is co-equal — it caught the VDD
fragmentation (mcu) and the nRESET→GND short (i2c) that the geometry lex was blind to. Always run it.

## ⚠ User feedback on the mcu render (2026-06-19) — address these
Looking at `renders/session-20260619-MCU/p.png`:

1. **R1 / R2 are PULL-UPS too — make them follow the pull-up motif.** nRESET (R1, pin 2) and BOOT0
   (R2, pin 32) are currently placed by `place_pull_resistors` as HORIZONTAL radial resistors with a
   sideways VDD glyph — inconsistent with the i2c pull-ups (vertical, rail up) and unconventional.
   They should use the SAME vertical pull-up motif (`pullup_vertical`, or a 1-wide bank). ⚠ NOTE: I
   tried `pullup_vertical` for mcu R1/R2 earlier this session and it SHORTED (net_merge: nRESET→GND)
   — so first root-cause that short (the vertical pull-up's down-then-in signal routing likely
   collides with the adjacent bridge decap's GND), then switch R1/R2 to the vertical motif. Goal: one
   pull-up motif used everywhere, conventional orientation.

2. **Power-symbol (VDD/GND) bboxes are NOT respected in placement — ROOT-CAUSED.** The residual mcu
   hards (`power_symbol 'GND' overlaps annotation '[Value] 10k'`, `wire runs through power symbol
   'GND' glyph body`) are because the placer's footprint model **`placer.motif_footprint`** measures
   only the PART's `body_world_bbox` + its pin tips + value text — it does NOT measure the appended
   `PowerSym` glyph bodies (the VDD arrow / GND triangle) or their `VDD`/`GND` net-name TEXT. Its
   docstring *claims* it covers "the PART plus attached power glyphs," but that's an APPROXIMATION
   (assumes the glyph fits inside the part's bounding square). It breaks because the bridge motif
   (`decouple_bridge_grid`) places the rail symbols COLLINEAR OUT PAST the cap, and the rail-marker
   text sticks out further still — so the placer reserves too little and a neighbour's value text /
   wire lands in the glyph's space. The SCORER measures the glyph correctly (it flags the overlap) —
   this is a PLACER-RESERVATION gap, not a scorer faithfulness bug.
   - FIX: make the footprint/clearance the placers use include the power-symbol glyph extent + its
     net-name label. Either (a) reuse the scorer's power-symbol bbox model (whatever
     `boundary_score`/`obstacle_pool` uses for a `power` lib symbol) and fold it into `motif_footprint`
     + the bridge depth/spacing, or (b) add a measured power-glyph margin (glyph body ≈ 2.54 mm + one
     text line ≈ 1.27 mm) to `CLEAR_MM`/`depth_step` along the axis the glyph projects on. Verify on
     mcu (the 2 hards should clear) AND i2c without regressing bq.
   - GENERAL PRINCIPLE (carry forward): a motif's reserved footprint must include EVERYTHING it draws
     — body, pins, value text, AND the attached power-symbol glyphs + their net labels — not just the
     part's bounding square.

## NEXT — priority order
1. ⭐ **regulator_with_fb_and_indicator (Conn_01x06)** — the next motif gap, a bigger build. Spec:
   VIN decaps C1/C2 (pins 1,3), VOUT decaps C3/C4 (pin 6), an **FB voltage divider** Rfb1/Rfb2
   (VOUT→FB→GND, pins 6/4/2), a **power-good indicator** Rpg+D1 (PG pin5 → Rpg → PGIND → D1 → GND).
   - NEEDS a NEW **FB-divider motif**: two resistors in series with a mid-tap to the FB pin. (No
     existing motif. Conventional: Rfb1 top to VOUT, Rfb2 bottom to GND, tap = FB, drawn as a
     vertical 2-R stack beside the FB pin.)
   - The indicator REUSES `motifs.indicator_chain` (R→tap→LED→GND) — but here the "rail" is the PG
     SIGNAL pin, not a power rail; check it wires PG→Rpg→PGIND→D1→GND.
   - Decaps: C1/C2 bridge VIN; C3/C4 on VOUT (pin 6) — but VOUT's nearest GND may not be adjacent,
     so the bridge auto-pair will reach for a far GND pin — watch for the same "bridge spans a signal
     pin" short the i2c hit (fix pattern: tuck standalone + supply rail glyph, see build_i2c.py).
   - Start: `build_regulator.py` modeled on build_i2c.py; measure vs the gold; expect to discover 1-2
     motif gaps. Write the FB divider first (probably the cleanest new motif).
2. **Pull-DOWN bank** (mirror place_pullup_bank with the rail extending the other way) — not yet
   needed by a fixture, low priority; do it when a pulldown bank appears.
3. **Residual softs** (low value, don't over-optimise): i2c Cdec reads a bit far + SDA/SCL/INT labels
   on pin names; mcu rail-label legibility. These are the legibility frontier, not the (0,0) bar.
4. **Eventually**: wire the constructive pipeline in as sch_gd's intra-cluster placement replacement
   (keep sch_gd grouping + hierarchy + detectors-as-gates).

## Motif/placer inventory (experiments/greenfield_sch/)
- `motifs.py`: decouple_grid (radial), decouple_bridge_grid (bridge a VCC/GND pin pair), pull_
  resistor_grid (radial pull R), pullup_vertical (vertical pull R), twin_pullup (2-R shared-rail),
  indicator_chain (R→tap→LED→GND), decap_vertical, gnd_pin_glyph, rail_marker, snap_parts_to_grid.
- `placer.py`: place_decoupling (QFN, fan-away), place_bridge_decoupling (connector + bulk cap),
  place_pull_resistors (auto-shift, up/down), place_pullup_bank (fan N), place_perimeter, _bulk_cap.
- `harness.py`: measure() [all detectors → lex + render], electrical() [ERC + netlist==spec].
- builds: build_bq.py, build_mcu.py, build_i2c.py.

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry (this caught real shorts twice this session).
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
