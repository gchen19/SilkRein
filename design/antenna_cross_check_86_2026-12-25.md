# A second solver's opinion of an antenna verdict (#86)

2026-12-25. `antenna_cross_check(pcb_path, antenna_ref)` solves the board of a recorded
`openems_antenna_gate` run again with EMerge (FEM, in its own process, Pardiso pinned) and
compares the bare port's sweep with the one the gate wrote beside the board. It is advice:
it writes neither sidecar, so `passed` cannot move.

It reuses `antenna_estimate`'s EMerge path (`board_model`, `emerge_solve`, the worker, the
class table). The survey this follows is `design/antenna_external_tools_2026-12-08.md`.
Solves: `kicad_mcp/scripts/antenna_cross_check_86.py`; sweeps:
`kicad_mcp/tests/fixtures/openems_86/`; EMerge 3.0.10, "fast" mesh, 13 points.

## What `agree` says

| `agree` | when |
|---|---|
| `true` | resonance ≤ 2 %, sharp band edges ≤ 2 %, \|S11\| ≤ 2.5 dB rms (#86's limits), and the complex reflection ≤ 0.25 rms |
| `false` | the resonance or the complex reflection is past its limit, and the mask does not explain it |
| `null` | no comparison exists for this kind of board; or EMerge's model lacks copper; or moving EMerge's sweep down by ≤ 2 %, as a solder mask would, removes the difference; or only a level or an edge is past its limit, a bar that one solver alone meets included; or the gate's own run was void |

Two parts are not in the issue, and both came from the data:

- **An edge counts only where it is sharp**: 1 dB of level moves it by ≤ 2 %. The bare
  5.5 GHz port grazes -10 dB, and there two sweeps 1.5 dB apart have edges 8.7 % apart.
- **The complex reflection.** In a deep dip a few ohms are decibels; on a 4 ohm port,
  2 nH in series is not visible in \|S11\| at all. The limit of 0.25 lies between the worst
  sound board (0.20) and the least broken rig (0.27). A first value of 0.17, set on five
  sound boards, called a sixth one (`lora_r7`) broken; the present one was chosen with
  every board in view, so nothing held out supports it.

## Sound boards

Against the sweeps on record (gate mesh). `z` is at f0.

| board | tets | wall s | resonance % | edge % | \|S11\| dB rms | reflection rms | dZ ohm | agree |
|---|---|---|---|---|---|---|---|---|
| ble (2442) | 14,972 | 36 | +0.30 | +0.77 | 0.64 | 0.050 | -1.4 +3.2j | true |
| lte_mid r6 (2762) | 30,821 | 87 | -0.20 | +0.36 | 0.61 | 0.111 | -7.6 -2.2j | true |
| wifi5 (2759) | 37,305 | 134 | +1.38 | not sharp | 1.45 | 0.091 | -16.9 -8.1j | true |
| lora (2624) | 42,188 | 124 | +0.96 | none | 0.70 | 0.034 | -0.4 +0.4j | true |
| wifi5_r5 (2625) | 35,596 | 93 | +0.74 | not sharp | 1.97 | 0.136 | -30.1 +6.7j | true |
| lte_mid_r5 (2763) | 30,869 | 84 | -0.60 | +0.02 | 1.05 | 0.068 | -5.2 -1.0j | true |
| lte_low_r6 (2763) | 44,556 | 141 | -0.46 | -0.97 | 0.69 | 0.109 | -1.2 -2.1j | true |
| lora_r7 (2775) | 41,399 | 116 | -0.65 | none | 0.35 | 0.199 | -0.7 -7.6j | true |
| lte_low_r7 (2775) | 42,536 | 119 | -1.86 | **-2.49** | 1.50 | 0.092 | +2.3 +3.7j | null |
| gated, 0.8 mm JLCPCB laminate | 47,815 | - | +0.30 | **+2.19** | 2.16 | 0.107 | -11.5 -0.3j | null |

So #86's three limits hold on eight of the nine committed boards; `lte_low_r7` misses the
edge limit. The last row is a board that a full gate run passed, and it is the tool's
end-to-end run too (fast mesh: 58 to 89 s, +2.46 %, null, every file beside the board
unchanged). It read `agree: false` until the rule above.

**Why the gated board differs.** openEMS reads 42 ohm at f0, EMerge 31. Not EMerge's mesh:
20,154 and 47,815 tetrahedra read 30.2 and 30.9. Not openEMS's mesh: the quick tier reads
42.1. Two things EMerge's model lacks are half of it: without the solder mask openEMS reads 38.7,
and with perfect copper as well 37.0. The other 6 ohm are not explained.

## Rigs broken on purpose

The BLE board, openEMS quick tier (0.8 mm), against EMerge's sweep of the sound board.

| rig | the gate's run checks | resonance % | \|S11\| dB rms | reflection rms | agree |
|---|---|---|---|---|---|
| sound (control) | healthy | -0.39 | 1.13 | 0.052 | true |
| feed strip carried on past the port (SR-583) | **healthy** | +2.74 | 5.35 | 0.640 | **false** |
| the part's pads not drawn | **healthy** | -25.2 | 7.06 | 0.655 | **false** |
| MUR, 8 mm of air | refused: not passive (+0.4 dB) | +0.40 | 4.26 | 0.273 | false |
| MUR, 5 mm of air | refused: energy rose | - | - | - | no sweep to compare |
| MUR at the gate's own air | healthy | +0.80 | 1.69 | 0.061 | **true** |

The first two broken rows are what the tool is for: nothing in the run is wrong, and the
model is. **MUR in place of PML, which #86 names as a defect to catch, is not caught** at
the gate's air: it moves the band edges by 1.5 %, less than two sound solvers differ.
With PML, air under a quarter wave is refused before the solve (#103), so that case could
only be seeded with MUR. A sixth seed (the short via left off the mesh lines) broke nothing:
the mesh held the via anyway and the sweep moved 0.08 dB rms; it is not in the fixture.

## The 5 ohm on BLE (#86, item 4)

Not there with today's worker: EMerge reads 3.2 ohm more INDUCTIVE at f0, where the survey
read 5 ohm more capacitive at the dip. `delta_z_at_f0` still cannot grade a match: it is up to 31 ohm on
a sound board, and EMerge reads the lower resistance on nine of the ten. The gated board shows the mask and
the copper loss as part of that; the rest, port or absorber, is open.

## What is left of #86

- Phase 2, a preview before the gate: `antenna_estimate` is that (EMerge, about a minute,
  with its measured error, no verdict written). Nothing was added.
- The family screen merged in from #87 (`antenna_family_screen.py`): not started.
- A solder mask and copper loss in EMerge's model would narrow the `null` cases.
