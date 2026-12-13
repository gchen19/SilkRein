# cluster_u3 reference — author a hand gold for the BQ25622 charger

This folder is the seed for a **hand-authored reference layout** of `cluster_u3` (the solar_charger
BQ25622 buck charger). We have no human gold for this cluster, so the auto-placement has been graded
against itself — circular. Draw a clean reference here and we can grade the algorithm against a real
human layout (placement-similarity, legibility ceiling, the lot).

## Files
- `_seed.kicad_sch` — the current AUTO-generated layout. **Open it in KiCad and polish it by hand**
  into `hand_wired.kicad_sch` (same parts, same nets — only move/redraw, never change connectivity).
- `_seed.png` — render of the seed (the starting point + its known warts).
- `cluster_u3_netlist.md` — parts, nets, and the U3 pin map (the connectivity to preserve).
- `cluster_u3_spec.json` — the machine spec (the build input; for reference / re-deriving).

## The contract (don't break connectivity)
The hand gold MUST keep the **same netlist** as `cluster_u3_spec.json` — the grader compares net
PARTITIONS (sets of `ref.pad`), name-independent. Move parts and redraw wires freely; do not add or
drop a connection. Net names you may rename (e.g. `SW`, `Net-(U3-Pad17)`=PMID) — partitions are what
count. The two unconnected single-node nets `Net-(U3-Pad11/12/13/18)` = INT/SDA/SCL/VBUS are exit
ports (bare labelled stubs) and `J7` is DNP (leave it a labelled stub, it's expected to "float").

## What the circuit IS (so the layout reads right)
A BQ25622 single-cell buck charger. The motifs, by pin (see `cluster_u3_netlist.md`):
- **Buck power stage** — `SW`(16) → **L1** → `+VSYS`; `SYS`(9) is the output rail `+VSYS`.
  **C4**(47nF) is the bootstrap on `BTST`(1), its low pad on the `SW` node.
- **Output / rail decoupling** — **C7,C8**(10µF) on `+VSYS` at SYS; **C2,C3**(10µF/0.1µF) on
  `PMID`(17); **C5**(4.7µF) on `REGN`(2); **C6**(10µF) on `BAT`(8)=`+BATT`.
- **FB / programming** — **R2,R3** divider on `TS`/`TS_BIAS`; **R1** on `ILIM`(4).
- **Pulls** — **R9**(100K, PG→+3V0) and **R11**(100K, QON→+3V0) pull-UP; **R7**(10K, STAT→+3V0)
  pull-up; **R8**(100K, CE→GND) pull-DOWN.
- **Status LEDs** — **D5**(green) on `PG`(3) and **D6**(yellow) on `STAT`(10), each a rail-anode
  chain `+3V0 → LED → R(29/30) → IC pin` (active-low).

## Target for the hand gold (the design intent we've been chasing)
Draw it the way a person would lay out a charger page:
1. **VIN/VBUS at top, GND at bottom**, the buck power stage (L1, C7/C8) grouped near SW/SYS.
2. **Every decap adjacent to the pin it decouples** — C2/C3 right at PMID, C7/C8 at SYS, C5 at
   REGN, C6 at BAT. No remote bands, no by-name-only ties where a short wire reads better.
3. **Pull-ups to their rail, the pull-down (R8) to GND**, each beside its pin; spread, not stacked.
4. **FB divider (R2/R3) as a clean vertical stack** on the TS node.
5. **Status LEDs as readable rail-anode chains** off PG / STAT, spaced so the bodies + values don't
   graze. (These are the hardest to place near a buried pin — your call on where reads best is
   exactly the human judgement we want to capture.)
6. **Generous spacing.** Bias toward fanning OUT into open area over packing tight.

## Known warts in `_seed` to fix by hand (what the algorithm still gets wrong)
These are the open items — the reference should show how they *should* look:
- **D5 (PG LED) sits far to the left.** PG is a buried mid pin (pins 4–9 below it), so the algorithm
  routes the chain outboard. Put it where a human would (it grows UP in the seed — keep or improve).
- **Right edge is dense** — L1, C2/C3, R7/R8, the SW loop-back, and the I²C exits all share it.
  Show the clean human arrangement.
- The `SW` switch-node trace loops over the top to the BTST cap (C4). Intentional (explicit
  bootstrap loop); redraw it however reads cleanest.

## Authoring + grading
1. `cp _seed.kicad_sch hand_wired.kicad_sch`, open in KiCad 10, lay it out, save.
2. Sanity-check connectivity: `kicad-cli sch erc hand_wired.kicad_sch` (zero errors; isolated-pin
   warnings on the exit ports are expected).
3. To wire it into the grader, drop `hand_wired.kicad_sch` into a corpus fixture dir
   (`kicad_mcp/tests/datasets/hand_authored_references/cluster_u3_charger/`) and register the spec
   in `golden.load_spec`, then `harness.baseline("cluster_u3_charger")` reports gold-vs-auto lex +
   the placement-similarity delta. (Ping me to wire that up once the gold exists.)
