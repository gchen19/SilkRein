# SR-477 — the solar S21 excess is a reference-plane slot, not a launch term

> Ported to main in 2026-12 (SR-3667) from a research branch that was never pushed. The `scratchpad/*.py` drivers it names were not kept; the numbers below are the record.

2026-07-25. Closes the investigation opened by
`design/openems_477_launch_term_kickoff_2026-07-24.md`. Read that first for
where the arc stood; this doc records what the measurements said.

## Verdict

**The +14 % solar S21 excess is return-path damage — a real defect on the real
board. No closed-form launch term should be added.** Measured: healing the
reference plane alone removes 74 % of it, and removing all three return-path
perturbations lands the measurement **within 2 % of the existing closed
forms** (86.09 → 76.83 ps vs a 75.36 ps prediction).

The kickoff framed the excess as either (1) a real coplanar launch
discontinuity or (2) an FDTD vertical-lumped-port artifact. **Both are
refuted.** So is every other distributed explanation. The carrier is geometry
the coupon never had: foreign copper routed *on the reference plane*.

## The number under investigation

Solar `MCU_LPUART_TX`, through the gate rig (`rf_net_sparams`, f_max 5 GHz,
`ref_layer="In2.Cu"`, τ from −dφ/df over 1.2–4.0 GHz):

| quantity | ps |
|---|---|
| measured τ (mesh-robust: in-plane −1.6 %, z −1 %) | **86.09** |
| thin-εeff propagation (10.43 mm routed) | 64.25 |
| closed-form pad launch (`pad_launch_delay_ps`, 1.764×) | 11.11 |
| **prediction (launch-alone)** | **75.36** |
| **excess** | **+10.73** |

## What was refuted, and by what

### 1. The coplanar pour — NULL (9 geometries)

`sweep_477_coupon.py` splices solar's launch environment (F.Cu pour, carve gap
around trace + both pads) onto the validated SR-302 two-length Δτ/ΔL coupon.
Δ launch-intercept vs the plain (no-pour) twin:

| config | gap mm | Δ intercept ps |
|---|---|---|
| cpl_solar (solar pads) | 0.16 | **+0.44** |
| cpl_gap030 | 0.30 | +0.08 |
| cpl_gap060 | 0.60 | +0.01 |
| cpl_pad_lo (0.3²) | 0.16 | +0.09 |
| cpl_pad_hi (1.0²) | 0.16 | +0.71 |
| cpl_wh1 (w 0.1) | 0.16 | +0.87 |
| cpl_pad_min (0.2²) | 0.16 | −0.26 |
| cpl_wh3 (w 0.3, mcc1) | 0.16 | −0.26 |

Every value sits between −1.2 and +0.9 ps against a 10.73 ps target. The
solar-geometry case was re-run **core-resolved** (`min_core_cells=2`,
120k steps) and held: +0.48 ps, i.e. Δ vs its matched-mesh plain twin
+0.24 ps. The pour is not the carrier at any gap, pad size, or line Z0.

Bonus: this also kills the Ghione–Naldi GCPW reading of the line — the pour
barely moves the *slope* either.

### 2. The FDTD vertical port — ~0.1 ps

`pad_min` (no pour, 0.2 × 0.2 mm pads ≈ bare trace ends) measures a launch
intercept of **0.764 ps** against a 0.640 ps closed form. The vertical
lumped-port transition is worth ~0.1 ps at h = 0.1 mm, not the ~5 ps/port the
artifact hypothesis needed.

Cross-checked independently with an **in-plane MSL port** (de-embedded at
measurement planes, no vertical transition at all): εeff 3.4383 / 3.4647 on the
two base boards vs textbook 3.4114 — within 1.6 %. The line is textbook under
either port style. **Essentially all coupon intercept is real pad launch.**

This also re-validates the shipped constant: `_PAD_LAUNCH_EXCESS` re-measures
at 1.803 core-resolved vs the shipped 1.764 — mesh-robust, so it is a genuine
property of the vertical pad transition. **Leave it alone.**

### 3. Solar's launch geometry is *identical* to the coupon's

The census closed the door on any launch-side explanation: the net is entirely
on B.Cu (7 segments, 10.43 mm), both pads (R36.1, U1.21) are B.Cu SMD, the
reference In2.Cu sits 0.1 mm away, and the net has **zero vias**. Same
topology the coupon was built to reproduce.

### 4. Route shape — REFUTED WITH THE WRONG SIGN

`replica_477.py` emits solar's exact 7-segment path (mitered 90°, Z-jog of two
45°s, 45° pad entry, 0.09 mm stub, real pads) and a straight line of identical
port-to-port length, and solves both at identical settings:

| replica | τ ps |
|---|---|
| bent (solar's path) | 69.07 |
| straight (same length) | 70.56 |
| **route-shape excess** | **−1.50** |

The bends make the line marginally *faster*. Route shape is not the carrier.

⚠ Rig note: the first attempt at 5 GHz went **MUR-unstable on both legs**
(non-passive +35 / +10 dB); the health gate caught it and the numbers above are
the 10 GHz core-resolved re-run, both trusted. Small boards with staircased
45° segments need the finer mesh.

## What the carrier is

With pads, pour, port and route all excluded, the difference had to be the
environment. Surgery on the real board (text edits, re-measured through the
gate's exact rig):

| variant | removed | τ ps | Δ vs as-is | vs predict 75.36 |
|---|---|---|---|---|
| as-is | — | 86.09 | — | +10.73 |
| novias | 9 foreign vias in corridor | 83.28 | −2.81 | +7.92 |
| noneighbors | 19 foreign B.Cu segments | 83.86 | −2.23 | +8.50 |
| clean | both of the above | 82.32 | −3.77 | +6.96 |
| **noslots** | **5 In2 plane-slot segments** | **78.20** | **−7.90** | **+2.84** |
| **allclean** | **all three** | **76.83** | **−9.26** | **+1.47 (2.0 %)** |

Notably **not additive** (−7.90 ∪ −3.77 → −9.26): all three perturb the same
return-current region — they are one mechanism, not three.

**This is the confirmation.** Healing the reference plane *alone* — deleting 5
segments, touching nothing else — removes **74 % of the entire excess**. With
all three return-path perturbations gone the measured delay sits **within 2 %**
of a prediction built from nothing but thin-conductor εeff and the existing
`pad_launch_delay_ps`. The closed forms were right the whole time; the board
was the defect.

Then the census found what no coupon has:

> **`In2.Cu` — the reference plane — carries foreign power traces.**
> `+5V` runs vertically at x = 143.16 and its diagonal crosses **directly under
> the signal trace at x ≈ 143.2**, mid-span. `+3V0` (0.5 mm wide) runs ~1.5 mm
> away.

KiCad's filler — and our exporter's anti-track carve (`export.py:805-845`,
unconditional for same-layer foreign copper, trace width + 2× clearance with
end-cap extension) — cuts a **clearance slot through the GND pour** around that
copper. The `+5V` path forms a continuous barrier fully crossing the corridor,
so the return current must detour around it.

### Why this explains everything else

- **Slot inductance is a lumped discontinuity.** A solid-plane coupon cannot
  reproduce it at any pad size or gap — matching the null sweep.
- **No distributed model can express it.** Reproducing 86 ps as a transmission
  line needs εeff 4.63 > εr 4.5, which is impossible. That impossibility was
  the tell.
- **It is insensitive to refining the microstrip mode's mesh** — which resolves
  the Lane C puzzle left open in SR-378: solar is mesh-robust (−1.6 %) while
  coupons are mesh-sensitive (−17 %), because solar's excess lives in a
  geometric return-path detour, not in the mode's field distribution.

## Mechanism confirmed independently, and its scaling (phase H)

Surgery proves a fact about solar; a coupon proves the *mechanism*. Same
validated SR-302 geometry, one polygon changed: the B.Cu reference pour gets a
notch cut in from the far edge, crossing under the trace at mid-span. Control
and slot legs are otherwise identical, so propagation and both launches cancel
exactly and the delta **is** the slot delay. All legs trusted, 10 GHz, mcc2.

| config | slot w mm | past trace mm | τ ps | **slot delay** |
|---|---|---|---|---|
| control (solid plane) | — | — | 68.45 | — |
| slot_solar | 0.52 | 0.5 | 76.93 | **+8.48** |
| slot_w10 | 1.00 | 0.5 | 81.22 | **+12.78** |
| slot_w20 | 2.00 | 0.5 | 87.74 | **+19.29** |
| slot_deep | 0.52 | **2.0** | 101.87 | **+33.42** |

Rig cross-check: control (68.45 ps @ 10.0 mm) vs the straight replica
(70.56 ps @ 10.3415 mm) implies 6.19 ps/mm against the measured ~6.0 ps/mm
slope — two independently built coupons agree.

**Scaling (each axis swept alone — 4 points do not license a 2-D separable
model, but each 1-D law is clean):**

- **width**: `delay ≈ 12.8 · w^0.61` ps — exponent 0.627 / 0.594 between
  successive pairs, fits all three points to 1.5 %. Linear scaling is
  decisively excluded (it would predict +32.6 ps at 2 mm).
- **detour depth**: exponent **0.99** — essentially *linear* in how far the
  return current must travel around the slot's interior end.

**The actionable asymmetry: depth dominates width.** Quadrupling the gap
width only doubles the delay, while quadrupling the detour nearly quadruples
it. A hairline slot is almost as damaging as a wide one — so a detector must
flag *any* crossing and rank by **distance from the crossing to the nearest
end of the slot**, not by gap width.

⚠ Honesty on the coupon-vs-solar correspondence: the coupon's +8.48 ps and
solar's −7.90 ps are the same *magnitude and mechanism*, not directly
comparable numbers. Solar's slot runs much further past the trace (worse) but
contains the offending `+5V` conductor providing capacitive bridging (better) —
two differences pulling opposite ways.

## Recommendations

1. **Do NOT add a launch/coplanar term.** Fitting a term to this would repeat
   exactly the SR-375 mistake — the excess is not a property of launches, it is a
   property of *this board's* return path. `pad_launch_delay_ps` and its 1.764
   factor are measured-good; leave them. The allclean residual (2 %) is the
   proof: the closed forms already predict this net correctly.
2. **Keep the gate measuring real board physics**, and document the slot as the
   known residual rather than tightening `rel` onto a number that encodes a
   defect. Re-tightening is only honest against a healed board — and note that
   `rel=0.25` currently passes only *because* it is wide enough to swallow a
   defect, which is worth stating in the test's own comment.
   The durable fix is (4): reroute the board, then tighten to a few %.
3. **Build the detector — filed as SR-516.** We have the oracle (SR-91
   `openems/return_path.py`) and the fixer
   (`authoring/return_path.py::add_return_path_vias`) but nothing that *finds*
   this. It is pure geometry, no solve required, and would have answered SR-477 in
   one query.
4. **Fix the testbed board.** solar_charger routes `+5V` and `+3V0` across
   In2.Cu, the plane that references its own signal nets — a genuine SI defect,
   now quantified at ~8 ps on this net alone. Rerouting those two off In2 in
   that corridor both improves the board and lets the gate tighten from 25 % to
   a few %. Filed as SR-559.

## Reusable infrastructure (this session)

- `scratchpad/sweep_477_coupon.py` — coplanar-pour coupon emitter (4 hand-filled
  rectilinear zones; `gap=None` delegates to the plain SR-302 emitter).
- `scratchpad/sweep_477_run.py` — two-length de-embed vs plain twins.
- `scratchpad/solar_477_surgery.py` — board surgery variants (vias / B.Cu
  neighbors / **In2 plane slots**) via balanced-paren s-expr block excision.
- `scratchpad/replica_477.py` — route-shape A/B emitter + rig.
- `scratchpad/msl_477_run.py` — in-plane MSL port cross-check.

## Traps paid for in this arc

- **`pgrep` wait-guards self-match via the *writer*.** Creating a wait-script
  with a heredoc inside a shell wrapper puts the script's own guard pattern into
  the wrapper's argv; the guard then matches the process that created it and
  waits forever. Cost 12 h here. Write such scripts with the `Write` tool, and
  never `pkill -f` a pattern your own shell contains (it SIGTERMs you, exit 144).
- `_EPS_EFF_THICK_CORE_CAL` / `_KNEE` were removed from `impedance.py` by the
  SR-479 revert — scratchpad harnesses importing them need a fallback.
- Small staircased boards go MUR-unstable at 5 GHz; use 10 GHz + `min_core_cells=2`.
- Default-mesh two-length εeff readings are **pad-size contaminated** (3.18–3.93
  depending on pads vs 3.32–3.38 for minimal pads). Part of the old +15 % εeff
  "excess" was slope contamination, not only core under-resolution.
