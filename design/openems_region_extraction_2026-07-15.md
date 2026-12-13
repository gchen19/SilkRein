# Issue SR-91 B1 — pad-anchored ports + budget-guarded region extraction (verdict)

2026-07-15. The bounded general-board slice from
`design/rf_91_95_next_session_kickoff_2026-07-14.md` §3: anchor FDTD ports at
component pads, crop a real board to a rectangular region, find mesh knobs
under the cell budget by ladder instead of guessing, and gate the whole rig on
known answers. Code: `openems/region.py` (new), `export_to_csxcad(region_mm=)`,
`simulate_ports`/`simulate_net(region_mm=, anchor=, resolution_mm=)`,
`run.pad_ports`, MCP `openems_plan_region_mesh` + extended
`openems_simulate_net`. Tests: `tests/test_openems_region.py`
(default + bindings tiers fast; two `-m openems` known-answer legs).

## Result 1 — crop-resizes-cavity known answer: **PASS ≤ 1.02 %**

Crop the validated 50×30 mm plane-pair fixture to **35×30** (`region_mm`),
port at the crop's (Lx/6, Ly/6), f_max 4 GHz (plane-cavity config). The crop's
open edges are magnetic side walls, so the *crop dimensions* feed the closed
form — the measured `|Z_in|` poles must move from the parent plate's modes to
the crop's:

| mode | closed form (35×30, εr 4.4) | FDTD | err |
|---|---|---|---|
| (1,0) | 2.0417 GHz | 2.0500 GHz | **0.41 %** |
| (0,1) | 2.3820 GHz | 2.3893 GHz | **0.31 %** |
| (1,1) | 3.1373 GHz | 3.1693 GHz | **1.02 %** |

Negative control: the parent plate's f10 (1.4293 GHz, Lx=50) appears nowhere
in the peak list (nearest spurious peak 1.851 GHz = +29 % away) — the crop
physically resized the cavity; it didn't just draw a smaller substrate.
Rig tripwire: |S11| ≤ +2 dB (a reflective 1-port ripples ~±1 dB around 0 dB
from lumped-port normalization; MUR instability = tens of dB).
Gate: `test_region_crop_resizes_cavity_to_closed_form` (~30 s).

## Result 2 — real-board pad-port S21 delay (solar_charger): **RESIDUE (xfail), four traps fixed en route**

Net `/MCU_Touch_Display_GDEY0213B74-T11/MCU_LPUART_TX`: 10.4 mm, 0.2 mm wide,
routed on B.Cu over the In2.Cu GND fill (0.1 mm core), exactly two SMD
launches (R36.1, U1.21), three 45° jogs. Region = net bbox + 2 mm
(11.2×7.3 mm); `plan_region_mesh(resolve_traces=True, draw_pads=True)` →
res 0.2 mm, ~3 M cells (vs 22 M for uniform trace/2 refinement — the
diagonal-local lattice is what makes this tractable). Gate: measured S21
phase-slope delay vs `analyze_impedance`'s εeff × routed length (64.2 ps),
±25 %, plus the stub-notch passivity rig-gate.

Four full-length iterations (~18 min each), each ending in a *clean solver
exit* whose S-params exposed a distinct modeling trap (§ below):

| iteration | S21 | S11 | diagnosis |
|---|---|---|---|
| 1 (naive) | fake 10 ps "delay" (superluminal) | −1 dB | pour outline short |
| 2 (+carve) | NaN | NaN | port lines lost to smoothing |
| 3 (+port lines) | −47→−13 dB rising (series-C) | ≈0 dB | sub-cell staircase |
| 4 (+trace-res, +diag lattice, +pads) | peak −6.5 dB | +3.3 dB | launch fidelity residue |

Every fix is durable, guarded, and fixture-neutral; the end-to-end
through-line on a 0.2 mm coplanar-carved trace at one cell across is **not
yet converged** (|S11| also creeps past +3 dB — borderline numeric health).
The test ships `xfail(strict=False)` as the honest bar for the follow-on
"general routed-board FDTD meshing (research)" issue — it flips XPASS when
launch fidelity lands. A solar-board *cavity* known answer was also checked
and is physically unavailable: the In1↔In2 plane band carries 108 stitching
vias, largest via-free span 3.2 mm — no closed-form rectangle exists on a
properly stitched board (that's what the via-fence study validated, from the
other side).

## The three measured traps (each cost a full-length run to find)

Every one produced a *clean solver exit* with wrong-or-NaN S-params — the
"no peaks from a clean exit" lesson generalizes: **run a known answer, never
trust an exit code.**

1. **Outline-as-solid pours short routed nets.** Every solar_charger layer
   carries a whole-board GND pour; the exporter draws outlines as solid, so
   the B.Cu-routed net measured a *superluminal* 10 ps "delay" (1.3 ps/mm <
   vacuum's 3.3) — S21 was pour-to-pour coupling, not propagation. Fix: carve
   an **anti-track clearance strip** through same-layer foreign pours (the
   via anti-pad convention: strip at `_PRIO_ANTIPAD` from the zone clearance,
   track re-drawn above it). Committed fixtures have no same-layer
   track/pour overlap → their geometry is untouched.
2. **Forced port mesh lines don't survive smoothing on dense copper.**
   `merge_close_lines` averaged the port-centre line 0.05 mm off;
   openEMS silently dropped the excite box (`Unused primitive:
   port_excite_1`), injected zero energy, and returned all-NaN S-params.
   Fix: `_ensure_port_mesh_lines` re-guarantees lines **after** smoothing —
   moving a µm-close line onto the port instead of adding a sliver cell
   (the via-fence CFL lesson). No-op on all validated fixtures.
3. **A mesh coarser than the trace staircases it into islands.** λ/50 at
   5 GHz = 0.57 mm vs the 0.2 mm trace → a fake series-capacitor S21
   (−47 dB rising +20 dB/decade) through a *fully-connected* net; at exactly
   one cell across, the 45° jogs still connect only at cell corners
   (S21 −20 dB, S11 +2 dB). Fix: `resolve_traces=True` caps resolution at
   the finest kept trace AND lays a local width/2 lattice across **diagonal**
   thin segments only (`_diagonal_refine_lines` → plan's `mesh_lines`,
   handed to the solver as `mesh_override`).

## Scope honesty / residue

- SMD pads now draw as **axis-aligned rectangles, opt-in** (`draw_pads=True`,
  auto-enabled by `simulate_net(anchor="pads"|"both")`): rect approximation
  for every shape, non-90° pads skipped with a warning, THT not drawn; pads
  inside same-layer foreign pours get the anti-copper carve. Default-off so
  every validated fixture's geometry is untouched.
- **Open residue (the xfail):** launch fidelity on thin carved-coplanar
  traces — 1 cell across the strip mis-models Z0/propagation; candidate next
  steps for the follow-on issue: 2–3 cells across via local (not global)
  lattice along the whole net corridor, an MSL-style port de-embed at the pad,
  and a MUR health metric (energy-slope assert) surfaced from the engine log.
- The carve uses the zone's `connect_pads` clearance, 0.5 mm default when the
  pour omits it (over-carves vs the real netclass value).
- Carve containment sampled at segment endpoints + midpoint; a segment
  clipping a pour corner between samples stays uncarved.
- Crop edges terminate copper **open** — the caller owns picking a region
  whose boundary condition makes sense (that convention is also exactly what
  makes Result 1's closed form exist).
- openEMS stays the ground-truth anchor: nothing here wires the solver into
  any in-loop tool (per SR-91's framing).
