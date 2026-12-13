# SR-2223 — a chip antenna on the user's board: calibrated surrogate, EVB known answer, ground-plane sweep

**2026-10-24.** Lanes B2–B4 of SR-584. `find_antennas` (SR-1100) answers *which*
chip antenna exists for a band with the vendor's EVB numbers; nothing
evaluated that chip on the board it is going onto. This note is what was built
for that, what it measured on the Johanson 2450AT18A0100001E evaluation board,
and — above all — what the surrogate is and is not.

## 1. The constraint, and the shape of the answer

The ceramic's internals are not simulable: no vendor publishes the LTCC
metallisation. What *is* board-dependent is the half of the antenna the
designer owns — the ground plane, the clearance, where the chip sits — and
that half is what moves the resonance, the bandwidth and the efficiency when a
chip leaves the EVB. So the deliverable is comparative by construction:

    the same calibrated surrogate on the user's plane geometry
    vs the same surrogate on the vendor EVB, same rig, same mesh, same loss model
    → Δf_res, Δbw, Δη_rad, with the loss model named.

`openems_chip_antenna_check(pcb, mpn, antenna_ref, stage="rules"|"solve")`
(`kicad_mcp/openems/chip_antenna_static.py::evaluate_chip_antenna`) is the
tool; `kicad_mcp/openems/chip_antenna.py` is the rig, the calibration and the
sweep. One rig for both sides is deliberate: SR-2189 measured the IFA tuner and
the SR-767 gate 5–7 % apart on the same copper because they were two rigs, and a
"delta" across two rigs is a rig disagreement wearing a result's clothes.

## 2. The static stage (always runs, no solver)

| rule | asserts | refuses when |
|---|---|---|
| `chip_clearance_vs_catalog` | the copperpour keepout enclosing the chip is at least the catalog `ground_clearance_mm` along the body and across it | smaller, or no keepout encloses the chip (a pour outline is not a clearance, SR-662) |
| `chip_mounting_location` | the chip's land sits where the vendor characterised it (`mounting.locations`: corner / edge) | an interior placement of a corner-mount part |
| `chip_ground_plane_vs_evb` | board extent vs `evb.board_mm` | never — **warns** when smaller, with the direction, and points at `stage="solve"` |
| `chip_feed_impedance` | the dominant feed-chain track's Z0 by the stackup (IPC-2141A microstrip) | no track on the FEED net; **warns** beyond ±10 %, fails beyond ±25 % — a coplanar ground lowers the estimate, and the vendor's line is GCPW |
| `chip_matching_slots` | two-terminal parts on the feed chain, classed series / shunt | none where `matching.required`; **warns** below the topology's count (tee = 3) |
| `antenna_keepout_declared`, `antenna_keepout_clear` | SR-583 C1 / C3 as shipped (`antenna_keepout_report`) | as there |

C2 (`Dwgs.User` hint) and D1 (reference substrate) skip on a chip — no
vendor outline inside the footprint, no reference stack-up — and the report
says so instead of counting them as passes. A static refusal skips the solve:
acceptance 2 of the issue (5 × 3 mm drawn against the catalog's 6.5 × 4) is
`tests/test_chip_antenna.py::test_undersized_clearance_is_refused_before_any_solve`.

## 3. The surrogate

A dielectric block of the catalog `package_mm` (3.2 × 1.6 × 1.3) standing on
two 0.8 × 1.6 mm pads (the datasheet's 4.2 mm land, p.3 raster), a vertical
riser from the FEED pad up the feed-end face, and a **serpentine meander**
buried at mid-height inside the block: limbs one gate-mesh cell wide
(0.30 mm) across the chip at a two-cell pitch, joined by one-cell connectors
on alternating sides, five limbs over the 3.2 mm body. The limb length
`limb_mm` is the calibrated parameter — one cell is a straight strip (the
bare element), the package width is the longest conductor the block can
hold (10.4 mm of copper). Lumped 50 Ω port on the feed
line 4 mm inside the ground plane (the SR-651 placement note), GCPW slot where
the top layer carries ground, PEC walls along the plane edges for the
EVB's "highly recommended" ground vias. Mesh and loss model are the SR-767
gate's: 0.30 mm copper cell, 1.5 mm background, PML_8, λ0/4 air, copper σ
5.8e7 S/m as a skin-effect sheet, the substrate's declared tan δ.

**What the EVB solves said about the parameters** (46 × 20 mm, 1.0 mm FR4
assumed, 1.49 M cells, ~5 min each):

| rig state | Z(2.45 GHz) | resonance in 1.35–3.55 GHz | η_rad at f0 |
|---|---|---|---|
| strip on the block's TOP face, εr 20 | 0.06 + j7.6 Ω | none | 0.19 |
| same, εr 60 | 0.06 + j7.7 Ω | none | 0.22 |
| → the GCPW slot did not clear the trace END: the top-ground piece beyond it touched the trace. A 1 mm shorted stub, three solves in a row. Fixed (`channel = expand(trace, gap, gap)`). | | | |
| strip BURIED at mid-height, εr 20 | 2.58 − j48.0 Ω | none | 0.65 |
| same, εr 60 | 2.71 − j47.2 Ω | none | 0.67 |
| + 3.1 nH loading, lumped element in the DEFAULT (parallel) topology | 3.14 − j44.4 Ω | none | 0.72 |
| + 3.1 nH, series topology, 3-D box / one-edge line (both) | 3.1 − j44.6 Ω | none | 0.72 |
| single-layer MEANDER, limbs 1.6 mm (10.4 mm of conductor), εr 20 | R 2.3 Ω at the dip | −0.44 dB dip at 2604 MHz (+6.3 %), no Im Z crossing | 0.64 |
| TWO layers, both 1.6 mm (20.8 mm), εr 20 | R 40.6 Ω at the dip | **real `s11_minimum` at 3097 MHz (+26.4 %)**, bw_10dB 7 MHz | 0.66 |
| THREE layers (31.2 mm), εr 20 | R 25.7 Ω | `s11_minimum` at 3229 MHz (+31.8 %) — UP, engine `ringing` | 0.64 |

Four measured facts shaped the parameter set:

* **The block's permittivity has no leverage.** εr 20 → 60 moved the feed
  reactance by 0.8 Ω. A 1.0 mm strip in a 1.6 × 1.3 mm block keeps most of its
  field outside the ceramic, so "εr of the block" — the issue's second
  candidate parameter — cannot tune anything. It is held at 20
  (`BLOCK_EPS_R`), not fitted.
* **The bare element is a textbook short monopole.** 2.6 − j48 Ω at 2.45 GHz
  off a plane edge 1.8 mm away is what a ~4.5 mm element gives
  (R ≈ 40π²(h/λ)² × 4 for near-uniform current ≈ 2 Ω). It needs ~+j48 Ω of
  loading to resonate at 2.45 GHz — which is exactly what the ceramic's
  internal meander provides in the real part: conductor length.
* **Conductor length runs out before 2.45 GHz, and the stacked layers are
  a coupled resonator.** One full meander layer is the most copper a single
  plane of the block holds and it still has no series resonance in the
  window; two layers stacked a third of the height apart give a genuine
  resonance — the first real `s11_minimum` with a tens-of-ohms R the rig
  produced — at +26 %; a third layer raises it (+32 %). So the fundamental is
  set by the layers' mutual coupling, not by total length, and the knob that
  moves that coupling is the ceramic between the layers: `eps_r_block`. That
  is also what an LTCC chip is — a meander in high-K ceramic — so the
  parameter is the one the issue named ("εr of the block"), arrived at by
  measurement rather than assumption.
* **A lumped loading inductance is not usable on this rig.** The obvious
  shortcut — `load_nh` as a series lumped element at the FEED pad — was
  tried first and is kept only as an opt-in knob. On openEMS's own
  reference loop (0.5 mm cells) a 3.1 nH element reads 3.12 nH in every
  box shape and both topologies (`scratchpad/lumped_exp.py`); on the chip rig
  the same element read as a wire (+3.6 Ω for the asked +48, 3-D box, 1-D
  line, series or parallel), and with the rig's 0.04 mm cells reproduced on
  the loop it read 822 nH, then ran 4.8 M timesteps with the energy flat at
  0 dB — a non-passive element, not a slow solve. The ADE's coefficients
  scale as `L/dT`, and this rig's timestep is 6–10× the reference's. A
  geometric conductor has no such regime, so the meander is the loading.
  (Two lesser traps, also measured: the binding's default `LEtype` is
  parallel, where an absent C is the grid's own capacitance; and the gate's
  default `nr_timesteps` is a ceiling only when something sets it — every
  surrogate solve now caps at `MAX_TIMESTEPS` whatever the excitation budget
  asks for.)

### 3.1 Calibration on the EVB (B4)

Two full layers, `stub_len_mm` 3.2, secant on `eps_r_block` seeded with the
εr-20 point, `end_criteria` 1e-4 (the two-layer mode rings; 1e-5 took 782 s on
the first two-layer solve, 1e-4 still 13–25 min per solve), 1.41 M cells:

| solve | eps_r_block | f_res (MHz) | vs 2450 | feature | R at the feature (Ω) | in-band max \|S11\| (dB) | η_rad f0 / f_res | engine | wall (s) |
|---|---|---|---|---|---|---|---|---|---|
| seed | 20 | 3097 | +26.4 % | `s11_minimum` | 40.6 | −0.49 | 0.66 / 0.29 | decayed | 593 |
| 1 | 60 | 1847 | −24.6 % | argmin fallback | 20.6 | −0.46 | 0.65 / 0.06 | ringing | 811 |
| 2 | 40.7 | 2222 | −9.3 % | argmin fallback | 26.1 | −0.40 | 0.58 / 0.19 | ringing | 945 |
| 3 | 29.0 | 2612 | +6.6 % | `s11_minimum` | 32.9 | −0.55 | 0.69 / 0.27 | decayed | 1494 |
| **4** | **33.85** | **2428** | **−0.9 %** | argmin fallback | 31.0 | **−0.39** | 0.04 / 0.23 | decayed | 1183 |

**Recorded** (`footprints/data/chip_antenna_calibration.json`, rig `2223-v1`):
`eps_r_block = 33.846`, both limbs 1.6 mm, residual **−0.9 %** — inside the
±1 % target. `meets.return_loss = false`: the in-band |S11| never leaves
−0.4 dB. Note what "resonance" means on that last row: the gate's nearest
feature is the `argmin` fallback (the dip is shallow and the reactance skims
zero without a clean crossing — the SR-1056 matched-vs-unmatched ambiguity on a
poorly matched element), so `q_series` / `bw_potential_10db_hz` are `None`
for the EVB record and a bandwidth delta cannot be formed from it. η_rad at
f0 (0.04) is the near-total-reflection artefact of dividing a small radiated
power by a small accepted power; `eta_rad_at_res` (0.23) is the number to
compare.

The known-answer test (`test_the_2450at18_surrogate_calibrates_on_its_evb`,
`-m openems`) re-runs the calibration starting at the recorded εr (one solve
on an unchanged rig) and asserts ±1 % **and** `return_loss False`.

## 4. What the surrogate is NOT

* **It does not reproduce the EVB's match.** The real chip on its EVB reads
  −16 dB at 2.45 GHz *through* a 1.0 pF / 2.7 nH / 3.9 nH tee. The surrogate
  carries no matching network (un-tuned, on purpose: the vendor says the
  product's values differ from the EVB's), and its radiation resistance at
  resonance is a short monopole's, so its in-band |S11| is nowhere near the
  catalog's ≥ 9.5 dB bar and `bw_10db_hz` is 0 by construction. The
  known-answer test asserts that, rather than hiding it. For a bandwidth that
  survives the missing match the solve reports `q_series` (from the reactance
  slope at the series crossing) and `bw_potential_10db_hz = f/Q × 0.6675` — the
  single-tuned Bode–Fano estimate of the −10 dB bandwidth the element could
  have once matched; comparative, like everything else here.
* **It has no ceramic internals.** The calibrated resonance is the only
  absolute thing about it; every other number is a delta.
* **η_rad is comparative.** FR4 tan δ, copper σ and the block are modelled;
  the ceramic's own loss is not. `delta_vs_evb.catalog_efficiency_pct_scaled`
  = the vendor's 74 % × (η_user / η_EVB) is an indication of what the plane
  did, not a measurement of the product.
* **The user's board is reduced.** Outer-layer reference pour outlines minus
  copperpour keepouts, as axis-aligned rectangles; the clearance; the chip's
  pads; the stackup's total dielectric. Other copper, components, a
  non-rectangular outline and the real feed routing are not drawn, and
  `geometry.assumptions` lists each substitution per board.
* **The EVB stack-up is assumed** (1.0 mm FR4, tan δ 0.02): the datasheet
  draws the copper and does not state the laminate. Recorded in the
  calibration's `assumptions`.

## 5. Measured — the ground-plane sweep (B3)

Run 2026-10-24 17:31–19:36Z (SR-2226), after the nightly solver window, with
the **recorded** calibration (`eps_r_block` 33.846, two full meander layers,
limbs 1.6 mm, stub 3.2 mm): five 20 mm-wide planes, `end_criteria` 1e-5,
`MAX_TIMESTEPS` 150 000, 0.30 mm cell. Raw rows:
`design/openems_2226_sweep_2450AT18.json` (the script's `--out`, verbatim).

| plane (mm) | f_res (MHz) | vs 2450 | feature | bw_10dB (MHz) | in-band max \|S11\| (dB) | η_rad f0 / f_res | R@res (Ω) | health | cells | wall (s) |
|---|---|---|---|---|---|---|---|---|---|---|
| 15 | 2427.95 | −0.9 % | s11_minimum | 0 | −0.22 | 0.007 / 0.043 | 31.9 | ringing | 0.86 M | 603 |
| 25 | 2427.95 | −0.9 % | s11_minimum | 0 | −0.26 | 0.013 / 0.087 | 33.7 | ringing | 1.09 M | 1705 |
| **39.5 (EVB)** | 2427.95 | −0.9 % | argmin fallback | 0 | −0.39 | 0.039 / 0.233 | 31.0 | ringing | 1.41 M | 1465 |
| 60 | 2427.95 | −0.9 % | argmin fallback | 0 | −0.27 | 0.023 / 0.116 | 26.3 | ringing | 1.88 M | 1523 |
| 90 | 2427.95 | −0.9 % | s11_minimum | 0 | −0.33 | 0.032 / 0.156 | 30.4 | ringing | 2.58 M | 2174 |

**Reading, and it is not the curve B3 asked for.** `f_res` is the same
number on every plane — 2427.95 MHz is bin 343 of the 701-point sweep
(3.15 MHz steps), reached by the shallow-minimum fallback each time. With
in-band |S11| between −0.22 and −0.39 dB, a "minimum" is a dip of a few tenths
of a dB on a nearly total reflection, and its position is set by the block's
own mode (the calibration moved it with ε_r: 60 → 1847, 40.7 → 2222, 29.0 →
2612, 33.85 → 2428 MHz) and not by the ground plane: 15 mm and 90 mm of
plane read the same bin. The EVB point reproduces the recorded calibration
exactly, which is what the known-answer test asserts, and says the same
thing: the recorded −0.9 % is the block mode, and the plane does not move it
on this rig.

What the plane *does* move is how much the element couples and radiates:
η_rad at f_res climbs from 0.04 (15 mm) to 0.23 at the EVB's 39.5 mm and
falls again to 0.12–0.16 at 60–90 mm, and R at resonance sits at 26–34 Ω
throughout. That is a real, if modest, plane dependence of the coupling — and
it peaks at the vendor's plane length, which is the one thing the datasheet
would predict. Every solve ended `ringing` at the timestep cap rather than
converging, so these are upper-bound-quality numbers (SR-1157), consistent
across the five because the cap is the same.

So the B3 deliverable as scoped — "how much plane does this chip need" read
off a resonance shift — cannot be answered by this surrogate: an un-tuned
element that reflects 95 % of the offered power has no resonance for the
plane to move. The honest next step is §6's second bullet, the matching
network as lumped elements, after which the dip is deep enough for the plane
to show in `f_res` and `bw_10db_hz`; until then `openems_chip_antenna_check`'s
`stage="solve"` deltas carry `eta_rad` and `r_at_res_ohm` as their
plane-sensitive observables and `f_res` as a block property.

The un-calibrated single-layer table (ε_r 20, 2604 MHz on the EVB) from the
first attempt is kept below as the rig-state record it was:

| plane (mm) | f_res (MHz) | vs 2450 | feature | R (Ω) | in-band max \|S11\| (dB) | η_rad f0 / f_res | cells | wall (s) |
|---|---|---|---|---|---|---|---|---|
| 15 | 3552 | +45.0 % | argmin (window edge: no feature) | 1.7 | −0.21 | 0.22 / 0.73 | 0.86 M | 46 |
| 25 | 3552 | +45.0 % | argmin (window edge) | 2.8 | −0.26 | 0.41 / 0.84 | 1.09 M | 65 |
| **39.5 (EVB)** | 2604 | +6.3 % | shallow dip | 2.3 | −0.44 | 0.64 / 0.67 | 1.41 M | 94 |
| 60 | 3552 | +45.0 % | argmin (window edge) | 2.2 | −0.26 | 0.39 / 0.79 | 1.88 M | 147 |
| 90 | 2759 | +12.6 % | shallow dip | 2.1 | −0.31 | 0.52 / 0.67 | 2.58 M | 221 |

## 6. What to do next

* B1 (vendor S1P ingest) stays open; no S-parameter file was found for the
  2450AT18 and none is assumed here.
* A surrogate with the vendor's matching slots populated as lumped elements
  (catalog `matching.evb_values` are parseable) would let the EVB side of the
  comparison be graded against the published return-loss curve, and would
  make `bw_10db_hz` a measured delta instead of a Q-derived one.
* Running the surrogate on the user's *exported* copper through
  `simulate_ports` (a post-export geometry hook) would lift the rectangle
  reduction — at the cost of no far field, so η_rad would stay on this rig.
