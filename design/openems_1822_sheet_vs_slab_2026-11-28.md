# SR-1822: 2-D sheet vs 3-D slab copper on the SR-767 gate

**2026-11-28.** PR SR-1761 (SR-1613) draws lossy copper as zero-thickness
ConductingSheets on each layer's dielectric-facing plane, with the z line
snapped onto the plane. PEC copper is still drawn as a 3-D slab that is one
35 µm z cell thick. On the SR-1345 915 MHz IFA at 0.6 mm, the geometry change
alone (the sheet drawn PEC) moved the in-band max |S11| by −0.30 dB, which is
about 5× the copper loss. The issue asked which of the two models is closer
to the truth. This note answers it with six gate solves.

Driver: `kicad_mcp/scripts/openems_1822_sheet_vs_slab.py` (`--plan` builds
every arm's export and mesh without the engine).

## Board and arms

- **Board.** SR-744's converged 915 MHz coarse fold: arm 73.624 mm, tap arc
  5.20 mm, 4 limbs at 8 mm, 60 × 90 mm ground on B.Cu, 0.8 mm FR4 (εr 4.4,
  tan δ 0.02 declared), H 5 mm, 0.6 mm trace. The short reaches ground through
  one via at (1.3, 59.7).
- **Rebuilt.** The September file is gone, so the board was emitted with
  today's `emit_ifa_board` from the same layout dict `simulate_ifa` meshes.
  The port is the same `[6.5, 30.0]` as SR-1761. The mesh is 3.72 M cells at
  0.6 mm, where SR-1761 had 3.82 M, so absolute figures differ from September's
  and both baselines were re-run.
- **Gate.** Every arm is the full `antenna_gate`: PML_8, λ0/4 air, band ±1 %
  of f0, −6 dB bar, and tan δ from the stackup.
- **Copper is PEC in every arm**, so only the geometry differs:
  - `slab`: σ = None, today's 3-D slab path;
  - `sheet`: the lossy path's geometry (2-D sheets, vias 3-D PEC on their own
    property), with the sheet property swapped for PEC metal. This is SR-1761's
    `pec2d` arm.
- **Mesh levels:**
  - `r06`: 0.6 mm / 0.2 mm floor, the issue's level;
  - `r06z2`: the same, plus a forced line at mid-thickness of each copper
    layer (17.5 µm cells) and the 0.8 mm core cut into 6 cells instead of the
    mesher's 3;
  - `r078`: today's gate default at 915 MHz, λ0/420 = 0.78 mm with the
    recipe's 0.10 mm floor (SR-2274).

**Static check (no engine).** At every level, the two arms have
**identical** x/y/z line sets and an identical port span (z 0.035 → 0.835 mm).
The port launch and the mesh do not change between the models, which was the
issue's second ask. The only difference is the copper itself: a one-cell slab
against a sheet on its lower face.

## Results

| arm | cells | in-band max \|S11\| | at f0 | min (f) | BW at −6 dB | Z(f0) Ω | Re Z low 10 % | wall |
|---|---|---|---|---|---|---|---|---|
| slab @ r06 | 3.72 M | −4.23 dB | −5.20 | −17.51 (877.4 MHz) | 4.09 MHz | 141.2 + j62.6 | 18.31 | 4022 s |
| sheet @ r06 | 3.72 M | **−4.39** | −5.41 | −17.70 (878.5) | 5.52 | 133.6 + j61.7 | 17.96 | 5727 s |
| slab @ r06z2 | 4.15 M | **−4.42** | −5.55 | −18.41 (879.7) | 6.55 | 126.0 + j63.0 | 16.62 | 21843 s ¹ |
| sheet @ r06z2 | 4.15 M | **−4.16** | −5.19 | −18.42 (877.4) | 4.36 | 137.7 + j65.2 | 17.75 | 7407 s |
| slab @ r078 (gate default) | 2.35 M | −6.26 | −7.68 | −14.08 (887.9) | 18.3 (full band) | 81.0 + j48.7 | 23.02 | 2036 s |
| sheet @ r078 (gate default) | 2.35 M | **−6.50** | −8.01 | −14.21 (889.1) | 18.3 (full band) | 77.6 + j46.4 | 22.74 | 1918 s |

¹ This solve shared the box with the nightly solver job. The CFL step is the
same as `sheet @ r06z2`.

All six runs were `healthy: True`, with 0 conducting-sheet fallback lines.
Every slab arm logs `Unused primitive (type: Cylinder) … metal_GND` (see
§3).

### Sheet − slab (in-band max / at f0)

| level | Δ in-band max | Δ at f0 | Δ BW |
|---|---|---|---|
| r078 | −0.24 dB | −0.33 dB | 0 (both cover the band) |
| r06 | −0.16 dB | −0.21 dB | +1.4 MHz |
| r06z2 | **+0.26 dB** | **+0.36 dB** | −2.2 MHz |

### What z refinement did to each model (r06 → r06z2)

| model | Δ in-band max | Δ at f0 | ΔR(f0) |
|---|---|---|---|
| slab | −0.19 dB | −0.35 dB | −15.2 Ω |
| sheet | +0.23 dB | +0.22 dB | +4.1 Ω |

## 1. Neither model is z-converged; together they bracket the answer

With z refined, the models move by about the same amount in **opposite**
directions and swap places. At the gate's z mesh the sheet reads deeper than
the slab by 0.16 dB. With the copper split and the core cut finer, it reads
shallower by 0.26 dB. On this board the refined in-band max lies between
−4.16 and −4.42 dB, a ±0.13 dB band around −4.3 dB. Both unrefined models
fall inside or at the edge of that band (−4.23, −4.39).

So the answer to "which is closer to the truth" is that **neither is
measurably closer**. The geometry choice is a ~0.2–0.3 dB effect, and the
z-mesh uncertainty of either model is the same size. The −0.30 dB in the
issue was one sample of that spread, taken at one mesh.

The two refinements cannot be separated on these solves. The slab got both
the copper split and the finer core; the sheet gets nothing from the copper
split except one air-side line 17.5 µm above it, so its +0.23 dB is mostly
the core going from 3 to 6 cells. A separate solve would be needed to split
the slab's −0.19 dB into its copper-split and core parts. The direction is
still clear: the gate's 3-cell core is itself worth about 0.2 dB on a 0.8 mm
board.

## 2. The lateral mesh dwarfs both: 0.78 mm passes the board that 0.6 mm fails

At today's gate default (0.78 mm, 0.10 floor), **both** models pass the bar
with the whole band covered (−6.26 / −6.50 dB). At 0.6 mm / 0.2 floor both
fail by 1.6–1.8 dB. The resonance moves about 1.2 % (878 → 889 MHz) and R(f0)
from about 135 Ω to about 80 Ω. That is roughly 10× the sheet-vs-slab effect.
Two knobs change between those levels, the cell and the floor (0.2 mm is a
third of the 0.6 mm trace). This is the same confound SR-2304 reports on brief
D's fold, so the data is posted there rather than filed again.

## 3. The PEC slab path refuses this board on a redundant via pad

In every slab arm, openEMS reports one `metal_GND` Cylinder as unused, and
since SR-2624 the gate turns that into an `engine health` reason, so the
verdict is `refused_on: rig`. The cylinders on `metal_GND` are the short
via's barrel (r 0.175 mm, which owns mesh nodes at (1.2/1.4, 59.733)) and its
two annular pads (r 0.30 mm). The F.Cu pad is exactly covered by the short
stub's 0.6 × 0.6 mm rectangle, and the B.Cu pad sits inside the B.Cu pour, on
the same property and at the same priority. One of them owns no edge. The
short itself is intact: the slab and sheet results agree to 0.2 dB, and an
open short would not.

The sheet path draws vias on their own `metal_GND_via` property and drops
nothing. The upshot is that a deliberate PEC gate run (`σ = None`) on an
emitted IFA board is refused for a benign reason. Filed as SR-3029.

## Recommendation

- **The gate keeps the 2-D sheet, which is today's default.** σ = 5.8e7 is
  `RECIPE_DEFAULTS` since SR-1345, and it draws sheets. Measured here, the slab
  is not closer to the converged answer, so there is no case for drawing
  lossy copper 3-D, which openEMS cannot do anyway (SR-1613). The sheet path
  has two further advantages: it carries the copper loss, and it does not
  trip the dropped-pad refusal in §3. **No default changes.**
- **The verdict now says which geometry it used** (the issue's third ask).
  - `export_to_csxcad` records `loss_model.copper_geometry` for PEC copper as
    well. It reads `"3-D slabs (one z cell per copper layer)"` beside the
    existing `"2-D sheets …"`.
  - `antenna_gate` adds a `copper geometry: …` caveat. It names the drawing
    and the measured spread (0.26 dB, each model moving about 0.23 dB under z
    refinement), and says that an in-band max within about 0.3 dB of the bar
    is a mesh call, not a verdict.
  - Records without the key (the IFA rig, sidecars from before SR-1822) get no
    geometry claim.
- **Re-gating the recorded near-bar boards under both models is not worth the
  solves.** On the evidence above, both models sit inside one mesh
  uncertainty band, and on this board the lateral mesh (§2) moves the verdict
  about 8× more. The open question is SR-2304's cell-vs-floor ladder.

## Follow-ups

- **SR-2304** (comment): this board is a second data point. The rule mesh
  (0.78 / 0.10) passes and 0.6 / 0.2 fails, by about 2 dB.
- **SR-3029:** PEC (`σ = None`) gates on emitted IFA boards are refused on
  a redundant via annular pad that openEMS reports unused (§3).
- Not filed: a mesh rule for the gate's core z density (3 → 6 cells moved the
  sheet 0.23 dB). It belongs to the same convergence ladder as SR-2304 and
  should be measured there, not guessed here.
