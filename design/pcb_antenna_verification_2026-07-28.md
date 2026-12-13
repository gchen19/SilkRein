# Verifying a PCB antenna — what was missing, and the recipe that works

**2026-07-28.** Written while reviewing `experiments/asset_tag_ble_2026-07-25`,
whose variant B carries a 2.4 GHz PCB antenna. Issues filed: **SR-651**, **SR-662**,
**SR-664**; PR **SR-668**. Companion to **SR-583** (far-field oracle + IFA synthesis),
which this unblocks.

## The finding

The asset-tag build did not *make* an antenna. It selected KiCad's stock
`RF_Antenna:Texas_SWRA117D_2.4GHz_Left` — TI's reference inverted-F, app note
SWRA117D — placed it, cleared ground around it, and shipped. Nothing established
that the result resonates at 2.4 GHz.

That is not, by itself, a mistake: reusing a vendor reference antenna is the
sensible move, and the repo's own philosophy (`datasheet_equivalence_is_the_bar`)
says so. The mistake is that **reuse of a reference antenna is only valid on the
substrate it was drawn for**, and SWRA117D says exactly that:

> Small changes of the antenna dimensions may have large impact on the
> performance. […] It is also recommended to use the same thickness and type of
> PCB material as used in the reference design. Information about the PCB can be
> found in a separate readme file included in the reference design. **To
> compensate for a thicker/thinner PCB the antenna could be made slightly
> shorter/longer.** — SWRA117D §4.3

The reference thickness is *not printed in the app note* (it defers to a readme
in the CC2511 dongle design files), and **the KiCad footprint records no
substrate metadata at all** — `descr` is a URL, `tags` is `"PCB antenna"`. So
there is no machine-readable answer to "what was this drawn for", and none was
sought. The board it landed on is a 0.6 mm 2-layer stack — **0.5105 mm FR4
core** — chosen for an unrelated reason (to make a 50 Ω microstrip narrow enough
to leave a 0.65 mm-pitch module pad).

Two further deviations, neither noticed:

| | footprint's own hint (`Dwgs.User`, = TI's 15.2 × 5.7 mm) | as built (`antenna_keepout.py`) |
|---|---|---|
| x | 4.85 … 20.05 mm | 0 … **18.6** mm — 1.45 mm **short**, leaving pour where TI says clear |
| y | 2.75 … **7.95** mm | 0 … **13.0** mm — 5.05 mm **too far**, pushing the counterpoise away |

For an IFA the ground plane is not background, it is the counterpoise, and its
edge position is part of the resonant structure. Nothing in the repo reads
`Dwgs.User`, so the hand-written rectangle was never compared to the one the
footprint ships.

## Why no tool caught it

Five independent gaps. All of them are the *silent* kind — no error, no warning,
no implausible number.

1. **SR-651 — the exporter never saw the antenna.** `export_to_csxcad` builds from
   tracks, arcs, vias, pads and pours. SWRA117D's entire radiator is **one
   53-point `fp_poly` on F.Cu**. Measured: nearest exported metal edge to the
   radiator's tip was 2 mm away — the antenna was simply absent, and
   `m.warnings` said nothing.

2. **SR-662 — the ground pour was drawn over it.** Pours export as their *outline*
   extruded solid; a `copperpour not_allowed` rule area does not change the
   outline. The model had ground plane on the antenna's own layer *and* directly
   beneath it.

3. **SR-664 — the analytical rule returned a false PASS.**
   `analyze_reference_plane_continuity` reads pour outlines too. It certified
   `RF_ANT` at **coverage 1.000, pass** — while 3.30 of its 11.17 mm (30 %) run
   over a region where copper is explicitly barred on every layer. This is the
   instrument for the one SI rule KiCad has no DRC for, and on this board it
   certified the single segment that was genuinely broken.

4. **The air box could not hold a radiator.** `build_general_mesh` accepts
   `z_air_above_mm` / `z_air_below_mm`, but `_prepare_sim` never passed them —
   pinned at ~5.1 mm above and ~1.0 mm below the copper. At 2.45 GHz that is
   **0.008 λ₀**: an absorbing boundary sitting on the ground plane.
   `air_margin_mm` only ever controlled x and y.

5. **The MCP surface could not reach any of it.** `openems_simulate` exposed no
   `resolution_mm`, `min_gap_mm`, `max_cells`, `region_mm` or keepout flag. An
   agent asked to check the antenna could not have, even knowing precisely what
   to ask for.

**The compounding failure is the one that matters.** Had anyone run
`openems_simulate_net(pcb, "RF_ANT")` before this work, it would have returned a
clean, healthy, converged solve — of a 50 Ω stub terminating in a 0.5 mm pad
next to a grounded pad. Flat S11, no resonance, `engine_health.verdict`
`decayed`. An agent reading that would have concluded the *match* was bad and
gone off to tune the pi network. The geometry under test was never the antenna.

## The answer: no, it is not usable at 2.4 GHz as built

1-port S11 at the `RF_ANT` feed. 3.7 M cells, PML_8, ±30 mm air, 90 k timesteps,
85 min wall. Renders in
`kicad_mcp/renders/pcb/2026-07-28/asset-tag-antenna-openems-geometry/`.

| | measured | SWRA117D design goal |
|---|---|---|
| resonance (Im Zin = 0) | **2.787 GHz**, Re(Z) = 99 Ω (parallel) | 2.45 GHz |
| \|S11\| minimum | −8.47 dB @ 2.807 GHz | ≤ −10 dB |
| \|S11\| across 2.400–2.4835 GHz | **−1.2 dB** | ≤ −10 dB |
| Zin in band | **3.8 + j15.5 Ω** | ≈ 50 Ω |
| power reflected in band | **75 %** | ≤ 10 % |
| VSWR in band | **≈ 13.9** | ≤ 2 |

The antenna resonates **≈ 340 MHz (14 %) high** and is a near-short across the
band it was chosen for. The reference antenna's own free-space bandwidth is
~250 MHz, so the band edge does not even reach the skirt of this resonance.

**Direction is what the thinner substrate predicts** — less dielectric loading
means a shorter electrical length for the same copper, so resonance moves up —
and it is precisely the failure SWRA117D §4.3 warns about. But this run does
**not** apportion cause: the keepout geometry also deviates from the footprint's
own `Dwgs.User` hint (counterpoise 5 mm further away), and the two effects are
not separated here. That apportionment is now a cheap sweep (one arm ≈ 85 min)
and is the obvious next step; it is not yet evidence.

### The control arm — what the tooling actually "verified" before SR-651

Same board, same mesh, same everything, with `_parse_graphic_polys` stubbed to
return `[]` — i.e. exactly the model the exporter built before this work:

| | as built | control (radiator omitted) |
|---|---|---|
| \|S11\| minimum | −8.47 dB @ 2.807 GHz | **−0.34 dB @ 3.004 GHz** |
| \|S11\| in BLE band | −1.2 dB | **+0.06 dB** |
| Im(Zin) zero crossings | 2.787, 3.018 GHz | **none** |
| `ok` / engine verdict | `True` / ringing | **`True`** / ringing |
| wall | 5087 s | 8116 s |

The control is **flat at 0 dB across the entire 1.0–3.5 GHz sweep** — a totally
reflective structure with no resonance anywhere — and openEMS returned it as a
successful, healthy solve. That is the whole failure mode in one row: an agent
reading it would have concluded "the antenna is badly matched, go tune the pi
network", when the radiator was never in the geometry.

Honest bounds on the number:

* `engine_health.verdict` is **`ringing`** (`healthy: True`, final energy
  −26.6 dB, tail slope −3.03 dB). A high-Q resonator truncated at 90 k
  timesteps smears the spectrum: the resonance *location* is robust, the dip
  *depth* is a lower bound on how deep a converged run would go. The in-band
  mismatch is far too extreme for truncation to explain.
* The port sits ~9.2 mm of feed upstream of the antenna, and the last 3.3 mm of
  that feed has no reference plane (it is inside the keepout), so it is part of
  the radiating structure rather than a transmission line. `|S11|` magnitude is
  what to trust; the raw `Zin` is at the port plane, not the antenna's
  intrinsic feedpoint.
* **The pi network is deliberately excluded** — the port is on the antenna side
  of L1, and C10/C11 ship DNP. A pi *can* force a match to 3.8 + j15.5 Ω, but
  matching cannot move a resonance: it buys a narrowband match into a low
  radiation resistance, trading efficiency and bandwidth. TI's remedy is to
  change the antenna's length, not the network.

## The recipe

Every default in `openems_simulate` is wrong for a radiating structure, on
purpose (they are tuned for guided nets). All of them must be overridden:

```python
openems_simulate(
    pcb_path, ports=[{"at": [23.5, 8.9], "width_mm": 0.9, "axis": "y"}],
    signal_layer="F.Cu", ref_layer="B.Cu",
    honor_copper_keepouts=True,        # SR-662 — MANDATORY, else the radiator is shorted
    boundary="PML_8",                  # MUR does not absorb a radiator
    air_margin_mm=30.0,                # >= lambda_0/4 (122 mm at 2.45 GHz)
    z_air_above_mm=30.0, z_air_below_mm=30.0,
    resolution_mm=0.30, min_gap_mm=0.10,   # 3.7 M cells; 29.7 M without the floor
    f_max_hz=3.5e9, f_min_hz=1.0e9, n_freq=701,
    end_criteria=1e-5, nr_timesteps=90_000,   # resonators ring down slowly
    max_cells=8_000_000,
)
```

Notes that cost time to learn:

* **Port placement.** Put the port on the feed line where a reference plane
  still exists — here x = 23.5 mm, since the keepout clears B.Cu below
  x = 18.6. `|S11|` magnitude is invariant to an intervening lossless line, so
  resonance frequency reads correctly at that plane even though the phase does
  not.
* **`min_gap_mm` is not optional at board scale.** Without it the whole board's
  metal-edge straddles mesh to 29.7 M cells. Keep it well under the antenna's
  finest gap (SWRA117D's is D2/D3 = 0.30 mm) or the meander staircases into a
  solid blob.
* **The rasterized-connectivity preflight cannot grade this case.** Its
  `bridges` are "PEC edges crossing the signal net's *drawn geometry* boundary",
  and a netless radiator attached to a net is, by that definition, all bridge.
  Use the `debug_PEC` metal dump directly instead — probe points where the
  answer is unambiguous.
* **Verify the carve against the solver, not your own rasterizer.** The SR-662
  evidence is nearest-PEC-point distances from openEMS's own metal
  distribution: 0.129 mm → 1.973 mm inside the keepout, with the ground-plane
  control unchanged at 0.083 mm.

## What is still not covered

* **Efficiency and gain need SR-583 Slice A** (nf2ff) — and **SR-593** bounds what
  those numbers can claim, since a flat-tan-δ laminate wants the multi-pole
  Djordjevic form and we ship single-pole Debye. S11 says *whether it resonates
  in band*; it does not say how much of the accepted power leaves the board.
* **Pour geometry is still the outline, not `filled_polygon`.** Thermal reliefs,
  clearance carve-outs and unfilled islands remain invisible; coverage numbers
  are an upper bound. Subsuming SR-662 and the track-carve reconstruction into a
  filled-polygon export is strictly more faithful and deserves its own issue —
  every existing fixture moves, and this board's 2853-point fill would add
  ~8.5 k forced mesh lines per axis.
* **Nothing reads `Dwgs.User`.** A footprint that ships its own recommended
  keepout should have it checked against the rule area actually drawn. Natural
  home is SR-583 Slice C.
* **Nothing records what substrate a footprint was designed for.** The deeper
  fix is a footprint-level field (reference stackup / reference εr / reference
  thickness) so "you are using this antenna on 0.51 mm core; it was drawn for
  X" is a check rather than an act of memory.
* **FDTD is a design aid, not a VNA.** Simulated resonance in free space is not
  resonance in the enclosure, against a coin cell, in a hand.
