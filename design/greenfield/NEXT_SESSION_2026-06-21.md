# Greenfield constructive schematic — next-session kickoff (2026-06-21)

Read this first, then the `CONCLUSIONS.md` tail (the 2026-06-20 entries), then
`RECOMMENDATION.md`. Supersedes `NEXT_SESSION_2026-06-20.md`.

Sandbox: `experiments/greenfield_sch/` (disposable; never edits sch_gd product code).
Worktree `greenfield-sch-motifs`, **HEAD `e4d63de`** (8 commits this session, pushed-local).
Run from `kicad_mcp/` with its venv:
```
cd ~/SilkRoute/kicad_mcp && .venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_<X>.py <label>
```

## Thesis (unchanged)
Constructive, composition-first schematic generator: emit each sub-circuit from a
parameterized MOTIF that is clean-by-construction, force-wired to its pins, gated on BOTH
geometry AND electrical correctness (ERC + netlist == spec). Not hill-climb a scorer.

## ⭐ Where it stands — FOUR fixtures, all netlist-WHOLE 0-lethal
| fixture | constructive lex | gold lex | build |
|---|---|---|---|
| bq25622_charger (QFN, 4-sided) | **(0, 0, 4, 6)** | — | `build_bq.py spread` |
| mcu_quad_decoupling (Conn_01x33) | **(0, 0, 2, 6)** | (0,2,0,1) | `build_mcu.py` |
| i2c_bidir_ports (Conn_01x05) | **(0, 0, 5, 2)** | (0,0,0,1) | `build_i2c.py` |
| regulator_with_fb_and_indicator (Conn_01x06) | **(0, 0, 6, 6)** | (0,5,2,1) | `build_regulator.py` |

(Lex updated through commit `e4d63de`: ALL FOUR fixtures now 0-lethal **0-HARD** — power-glyph
ROTATION fixes (bridge glyphs horizontal like the gold; leftover-GND end-pins point into the open
end; PWR_FLAGs de-stacked). mcu beats its gold (0,2) on lethal+HARD.)

bq + regulator are 0-HARD; mcu + i2c are gold-LEVEL on lethal+HARD. mcu + regulator now
BEAT their gold on lethal+HARD. Renders: `renders/final-20260620-vpullup-MCU/`,
`renders/probe5-20260620-reg/` (open the p.png).

## What this session did (2026-06-20)
1. **mcu user-feedback (commit fe76887)**: R1/R2 → conventional VERTICAL pull-up (rail up)
   via `placer.place_pull_resistors(orientation="vertical")` (radial default byte-identical),
   reusing the auto-shift-away — which also cleared R2's VDD-glyph collision with C4 (the
   "power-symbol bbox" note). + IO net labels now grow OUTWARD off the pin via
   `motifs._io_label_orient` → **justify** (NOT rot 180 — the detector collapses 180→0, so
   justify='right' is what reads as growing off a left-edge body). mcu (0,2,6,15)→(0,1,6,14).
   The "pullup_vertical SHORTS" warning from the old handoff was a RED HERRING (it doesn't
   short at the default gap; only wider gaps run the signal leg into the GND lane).
2. **regulator probe #3 (commit 0c3539e)**: two NEW motifs — `fb_divider` (vertical 2-R
   divider, FB pin taps the junction) + `series_indicator` (IC-pin-driven R→LED→GND chain).
   `build_regulator.py` → **(0,0,6,5)**. See CONCLUSIONS for the 3 short-traps found (don't
   double-bridge two VIN pins to one GND pin; don't stack VOUT bulk caps vertically; vertical-R
   lanes need ~10 mm to a neighbour cap body).

## ✅ RESOLVED this session — the power-glyph ROTATION class of bugs
The serializer draws each power glyph at `ps.rotation` (default 0), but motifs only set
`outward` → every non-conventional glyph mis-oriented. Three fixes landed (commits f5cedce,
e4d63de): (a) **bridge decap glyphs → horizontal 90°/270°** (gold-style — they pointed into
the cap at rot 0, VDD/GND bbox overlap); (b) **`gnd_pin_glyph` orients along outward** via
`_glyph_rotation_along` (fixed i2c's pierce); (c) **leftover-GND END pins point into the open
package end** (mcu pin 1 → up, since its outward lane holds the adjacent nRESET pull-up). The
old "marginal bridge pierce" was actually pin 1's down-pointing GND glyph overhanging pin 2's
wire — NOT the bridge wire. All four fixtures are now 0-HARD. Remaining mcu cosmetic = 2
coincident bridge flags (the de-stack skips horizontal glyphs; cheaper than re-piercing).

## NEXT — priority order
1. ⭐ **GROW THE CORPUS to discover missing motifs** (USER will drive this next session).
   The four fixtures validated the EXISTING vocabulary but are single-IC / IC+passives and
   somewhat synthetic (authored to hit known concerns) — they confirm coverage of patterns we
   already thought about, not the ones we haven't. Grow by picking REAL target circuits and
   building them constructively; where the library can't, that IS the next motif. Concrete
   first targets to try (each likely needs ≥1 NEW motif):
   - **crystal + load caps** (Y1 + 2 caps to GND, conventional balanced draw)
   - **op-amp inverting/non-inverting stage** (Rin/Rf feedback network around an op-amp)
   - later: gate driver, differential pair, multi-IC power tree (needs the multi-IC /
     rail-handoff primitive — currently single-IC only).
   METHOD / DISCIPLINE (settled 2026-06-20):
   - Topology source = **datasheets / vendor reference designs**, NOT scraped online schematics.
     (Ties into the repo's datasheet→recipe thread — manufacturer docs state the intended layout.)
   - Most corpus growth needs **NO gold**: the Class-1 gate (netlist==spec + ERC + geometry
     detectors via `harness.measure`/`electrical`) validates CORRECTNESS gold-free. Build as
     many `build_X.py` as you like and the gate tells you if they're wired-right and clean.
   - Hand-author a gold ONLY to calibrate Class-2 TASTE/legibility on a pattern you specifically
     want certified as human-level — and it must be trusted + KiCad-native (don't adopt random
     online schematics as golds; that corrupts the oracle — the repo has been burned there).
2. **Force-wire VIN/VOUT rails to the IC pins** (regulator currently name-ties them — the
   i2c lone-supply pattern). The taste rule prefers a real wire; tighten the FB tap wire too
   (it reads far from the IC = the `critical_attach_far` soft). Low risk, improves legibility.
3. **Pull-DOWN bank** (mirror `place_pullup_bank` rail-the-other-way) — only when a fixture needs it.
4. **Residual softs / legibility** (low value): regulator bottom-left label crowding; mcu
   rail-label legibility; i2c Cdec reads far. The legibility frontier, not the (0,0) bar.
5. **Eventually**: wire the constructive pipeline in as sch_gd's intra-cluster PLACEMENT
   replacement (keep sch_gd grouping + hierarchy + detectors-as-gates). This is the real
   payoff — four fixtures now prove the motif library covers QFN + three connector classes.
   (Note: lane/block assignment is still hand-coded per build_X.py — automating it is part of
   this step.)

## Motif/placer inventory (experiments/greenfield_sch/)
- `motifs.py`: decouple_grid (radial), decouple_bridge_grid (bridge a VCC/GND pin pair),
  pull_resistor_grid (radial pull R), pullup_vertical (vertical pull R, IO label grows
  outward), twin_pullup, indicator_chain (side-pin-tapped R→LED→GND), **fb_divider (NEW —
  vertical 2-R divider, FB tap)**, **series_indicator (NEW — IC-pin-driven R→LED→GND)**,
  decap_vertical, gnd_pin_glyph, rail_marker, snap_parts_to_grid, _io_label_orient.
- `placer.py`: place_decoupling (QFN fan-away), place_bridge_decoupling (connector + bulk),
  place_pull_resistors (radial OR **vertical** via orientation=, auto-shift), place_pullup_bank,
  place_perimeter, _bulk_cap.
- `harness.py`: measure() [all detectors → lex + render], electrical() [ERC + netlist==spec].
- builds: build_bq.py, build_mcu.py, build_i2c.py, **build_regulator.py**.

## Firm taste rules (do not violate — see RECOMMENDATION + feedback memories)
1. Force-wire components to pins in conventional orientation; labels/relocation are a LAST RESORT.
2. A rail is only for ONE power net with MULTIPLE decaps; GND via per-cap glyphs.
3. ERC + netlist gate CO-EQUALLY with geometry (caught the VIN→GND + VOUT→GND shorts this session).
4. Measure PER-KIND vs gold + ALWAYS open the PNG. The scorer is faithful now, but still eyeball.
