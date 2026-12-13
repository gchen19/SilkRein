# SR-592 — evaluating driftpin as the thermal oracle, and what shipped

**Date:** 2026-07-26
**Issue:** SR-592 (via stitching: thermal flavour has no oracle)
**Branch:** `feat/592-thermal-analysis`

## The question

SR-592 deferred the thermal via-stitching flavour for want of an **oracle**.
openEMS closed the other three flavours (cavity modes, return path, via fence),
but it is an electromagnetic solver and cannot answer a thermal question. The
issue explicitly names `mcp__driftpin`'s thermal tooling as the thing to
evaluate before building one.

## Verdict: driftpin is a partial oracle — necessary, not sufficient

| driftpin capability | status | use for SR-592 |
| --- | --- | --- |
| `thermal_composite_wall` (exact 1-D series network) | **works** | ✅ gates our layer stack |
| `h_estimate` (Churchill–Chu / Hilpert correlations) | **works** | ✅ gates our convection |
| `thermal_lumped`, `thermal_transient_1d` | **works** | transient screens, not needed here |
| `thermal_transient_submit` (analytic slab, ElmerSolver) | **works** (3.7 s) | 1-D only |
| `thermal_transient_submit(body=…)` — 3-D Gmsh+Elmer | **BROKEN** | ✗ |
| `fem_mesh` / `fem_run` — 3-D CalculiX | **BROKEN** | ✗ |
| `cht_*` conjugate heat transfer | unavailable | no OpenFOAM/SU2 installed |
| **spreading resistance** | **does not exist** | ✗ — and it is the dominant term |

Two independent blockers:

1. **Environment.** Every path that meshes real geometry dies on
   `ImportError: PySide6/libpyside6.abi3.so.6.11: undefined symbol
   _ZN9QtPrivate9sizedFreeEPvm, version Qt_6` — a Qt ABI mismatch in
   `~/DriftPin/.venv`. ElmerSolver and CalculiX are both installed
   and the *analytic-slab* Elmer path runs fine, so this is a packaging fault,
   not a missing solver. Fixing it would unlock a genuine 3-D cross-check.
2. **Architecture.** driftpin has no spreading-resistance model anywhere
   (`grep -rn spreading driftpin/` is empty). This is the part that matters
   most, and no install fix produces it.

## Why spreading is the whole ballgame

Measured with driftpin `thermal_composite_wall` on a 1.6 mm FR-4 stack
(35 µm Cu / 1.5 mm FR-4 / 35 µm Cu, h = 10.9 W/m²K):

```
r_total = 0.096743 m²K/W    of which   FR-4 core  0.005    =  5.2 %
                                       convection 0.0917   = 94.8 %
```

So a 1-D composite wall — the only board-shaped model driftpin offers — says
**the vias barely matter**. That conclusion is an artifact of the model, not
physics. The real bottleneck is that a 3 mm exposed pad has to deliver its heat
to a ~50 mm board before the board can convect it: the *spreading* resistance.
Thermal vias help because they let the **bottom copper participate in that
spreading**, not because they shorten a 1.6 mm path through FR-4.

A PCB is also strongly orthotropic — in-plane ≈ 17–26 W/m·K (the copper),
through-plane ≈ 0.31 W/m·K (the FR-4), a ratio of 50–80×. Any isotropic or
1-D treatment gets this qualitatively wrong.

## What shipped

`kicad_mcp/analysis/thermal.py` + two MCP tools.

* **`analyze_thermal_tool(pcb_path, dissipation, …)`** — steady-state junction
  temperatures for a laid-out board. Reads the real layer stack, per-layer
  copper coverage (from the pours, so a signal layer is not credited as a
  plane), and the vias actually under each thermal pad.
* **`rank_thermal_via_arrays_tool(pad_size_mm, power_w, via_counts, …)`** —
  SR-592's ranking question, board-independent so it is usable at layout-decision
  time, before the vias exist. Returns θJA per candidate, gain vs. no vias,
  marginal gain per added via, and the knee.

Per SR-592's own guidance ("ship the *ranking* capability before the *prediction*
capability"), both are labelled **ranking-grade, ±25 %**.

### The model

Each dissipating part is solved as its own axisymmetric finite-volume network
(`solve_radial_network`): every copper layer is a radially-discretized sheet,
adjacent layers couple through the dielectric, and the via array adds copper to
that coupling **only inside its own radius**. Other parts' power is added as a
board-wide bulk rise (superposition).

A homogeneous analytic flux tube (`flux_tube_spreading_resistance`, the exact
Bessel eigenfunction solution) is retained as the **known-answer control**.

> **Design note — a wrong turn worth recording.** The first implementation used
> the analytic flux tube as the production model and bolted the via array on as
> a lumped correction, `credit = 1/g_with_vias − 1/g_bare_pad`. That
> double-counts: the flux tube has *already* solved the lateral spreading, so
> subtracting the full under-pad 1-D path (566 K/W for a 3×3 mm pad) swamped
> the 64 K/W spreading term and **one via appeared to cancel the entire
> spreading resistance**. A homogeneous model cannot express a local change in
> k_z; that is exactly why the production path is the discretized network.

## Validation

Every physics claim is checked against something derived independently
(`kicad_mcp/tests/test_thermal.py`, 32 tests, ~17 s).

| gate | result |
| --- | --- |
| flux tube → half-space isoflux limit `8/(3π²ka)` | **0.51 %** at b/a=1000, monotone approach |
| radial network ↔ flux tube (18 cases, thermally-thin) | **< 0.05 %** |
| 1-D stack ↔ driftpin `thermal_composite_wall` | **0.0003 %** |
| convection ↔ driftpin `h_estimate` (h, Nu, Ra, Pr) | **0.16 %** |

The network↔flux-tube agreement is the strong one: a finite-volume network and
a Bessel eigenfunction series are genuinely independent derivations.

### Behavioural gates

3×3 mm exposed pad, 1 W, 50×50 mm 2-layer FR-4, 0.3 mm vias:

```
  N   θJA (K/W)   T_j (°C)   gain    marginal/via
  0     46.17      71.17      —          —
  1     43.74      68.74    -2.43     -2.4340
  4     40.30      65.30    -5.87     -1.1443
  9     38.23      63.23    -7.94     -0.4148
 16     37.11      62.11    -9.06     -0.1601
 25     36.47      61.47    -9.70     -0.0706
 49     35.84      60.84   -10.33     -0.0189
```

Monotone, saturating, knee at 4 vias, **23 % total gain** — consistent with the
industry rule of thumb (~20–30 % for a QFN thermal via array) and with the
physical story above. 4-layer beats 2-layer; filled barrels beat plated ones,
but only slightly (36.47 → 35.63 at N=25) because by then spreading, not the
dielectric, is the bottleneck.

## Known limitations

1. **Copper coverage uses zone *outlines*, not filled polygons** — clearances,
   anti-pads and thermal reliefs are not subtracted, so coverage is an upper
   bound and θJA is optimistic. The result emits a warning naming the saturated
   layers. Reading `filled_polygon` from the zone is the fix.
2. **Isoflux (not isothermal) source** → mean pad temperature; an isothermal
   source reads ~8 % lower. For a metal pad the truth is between.
3. **Natural convection, vertical plate.** Orientation is not resolved.
4. **Both faces convect but the network has one sink**, `h_top + h_bottom`.
   Exact for the 1-D term, approximate for spreading.
5. **No 3-D FEM cross-check yet** — blocked on the driftpin PySide6 fault above.

## Next

The tool takes `theta_jc_k_w` per part and, without it, says plainly that the
number it returns is a **pad** temperature, not a junction temperature. Sourcing
θJC / θJA / ΨJT from datasheets is the natural follow-on and is what turns this
from a board-relative ranking instrument into a junction-temperature budget.
`recipes/datasheet_extract.py` is the plausible extraction path; SR-592's other
missing input (the θ budget) is a design-intent field, not something derivable
from the board.
