# SR-2325 — a chip-antenna surrogate with a chip-like bandwidth: the topology ladder

Written 2026-10-31 on branch `feat/2325-openems-chip-antenna-surrogate-with-a`
(lane of SR-584, after SR-2223 → SR-2251 → SR-2270). Follows
`design/openems_2270_chip_surrogate_q_2026-10-29.md`, whose §6 reading this
lane acts on: the stacked serpentine's Q is the topology's own — its mode is
the coupling between the two layers through the ceramic (block loss erases
it, a wider strip runs out of conductor, the feed slot saturates at 18 MHz of
−6 dB width against the 60 MHz bar) — so a chip-like bandwidth needs a
different radiator, not another knob value on `2270-v1`.

## 1. What was built

Two more recorded knobs on the same rig, in `openems/chip_surrogate_topology.py`
(`SURROGATE_KNOBS` is now five; defaults are the recorded rig, so a `2270-v1`
record builds the same CSX — dry build 678,930 cells, unchanged):

* **`layers`** (1..3; the calibration lays that many full-width serpentine
  layers; the SR-2223 rig is 2). `layers=1` with a wide `strip_width_mm` is
  *candidate B*: the meander as one thick conductor, no inter-layer coupling,
  the permittivity re-fitted to bring the shorter conductor's mode back into
  the window.
* **`top_plate_mm`** (0 = none): a conducting plate on the block's **top
  face**, this long along the chip axis from one strip width inside the far
  (non-feed) face toward the feed, the package width across, joined to the
  first layer's **last limb** by a strip-square vertical connector (the
  inter-layer via's footprint). *Candidate A*: a top-loading capacitance in
  place of the second coupled layer. The plate must cover the last limb's
  span (that is where the connector stands) and stop a strip width short of
  the feed face; both are refused with the span needed.

Geometry on the 2450AT18 EVB (3.2 × 1.6 × 1.3 mm block, feed face at the +y
end):

| params | limbs | conductor | plate (board mm) | via |
|---|---|---|---|---|
| two layers, 0.3 strip (the record) | 5 + 5 | 20.8 mm | — | — |
| `layers=1`, strip 0.6 | 3 | **6.6 mm** | — | — |
| `layers=1`, strip 0.6, plate 1.5 | 3 | 6.6 mm | y 1.6–3.1, full width | last limb's free-side square, 0.6 × 0.6 |
| `layers=1`, strip 0.3, plate 1.0 | 5 | 10.4 mm | y 1.3–2.3 | 0.3 × 0.3 |

(The SR-2270 note's "13.2 mm at strip 0.6" was two layers of three limbs; one
layer is 6.6 mm.)

## 2. The ladder

`scripts/chip_antenna_2325_topology_ladder.py --candidate name:knobs@eps_start`:
one secant calibration of `eps_r_block` per candidate on the **raw** block
mode (SR-2251's rule — never the matched feature), the catalog tee applied to
every row through `regrade_result`, `max_solves` 4, εr range 7–200, end
criterion 1e-4, feed slot 1.0 mm (the SR-2270 winner, the recorded knob). Each
row reads the raw dip's −6 / −3 dB width, R at the dip, Z at 2400 / 2450 /
2500 MHz, the raw and tee-matched in-band maxima, the ideal L-section's
in-band max and −10 dB bandwidth, η_rad, engine health, wall. Bars: raw dip
≥ 60 MHz at −6 dB **and** matched in-band max ≤ −7.5 dB (the −9.5 dB bar
within 2 dB). Every solve under `/tmp/silkroute-openems.lock`, started only
after the box's gate-train flock was free and with no `nightly-heavy` run in
progress.

| candidate | knobs | εr start | why |
|---|---|---|---|
| A1 | `layers=1, strip 0.3, top_plate 1.0` | 20 | the SR-2223 single-layer row (+6.3 %, R 2.3 Ω at εr 20) with a plate on its last limb |
| B1 | `layers=1, strip 0.6` | 95 | the one-thick-conductor candidate |
| A2 | `layers=1, strip 0.6, top_plate 1.5` | 60 | wide strip + the largest plate the package allows |
| B2 | `layers=1, strip 0.3` | 20 | control: the SR-2223 single-layer row on the 2270 rig |

## 3. Pre-registered (before the first solve)

* B1 holds 6.6 mm of conductor: expected to **pin at the εr ceiling with the
  resonance still high** (the issue's εr ~95 estimate assumed 13 mm).
* B2 reproduces SR-2223's row within the rig change (slot 0.3 → 1.0): a shallow
  dip near +6 %, R of a few ohms — a short monopole, not a mode.
* A1 is where a chip-like Q is expected if anywhere: the plate adds the
  electrical length the single layer lacks as capacitance at the current
  null, which lowers f_res and raises R at the dip; the width comes with the
  single layer's lower stored energy. Expected −3 dB width 40–60 MHz; f_res
  sensitive to εr (> 1 % per 1 % εr), the fragility worth recording.
* A2: the plate dominates (6.6 mm of strip); either a broad shallow feature
  or a mode well below the band at εr 60.
* Neither candidate is expected to pass the tee bar on this ladder; the
  deliverable is which topology's Q is in the right decade.

## 4. Results

Ladder 1 ran 2026-10-31 11:02–12:40 Z after the box's gate-train chain
(nine back-to-back trains, 04:44–11:02 Z), 18 solves, ≈ 80 min of engine;
single-layer solves take 2–5 min (1.4 M cells, 90 k steps) except at high
permittivity, where the block rings (17–22 min). Every row: raw port
(before the tee), the tee applied by `regrade_result`, sweep window
1.35–3.55 GHz. Full tables: `scratchpad ladder2325/ladder.json` (`--report`).

**A1pkg** — the first four A1 solves ran with the slot knob absent, i.e.
the PACKAGE-RULE slot (0.263 mm), before the ladder named it. Kept as a
free row: at εr 20 / 22.8 / 25.9 / 7 the raw port is 2.2–2.4 − j45 Ω across
the band, no Im Z crossing, detector on its fallback (+6.6–7.2 %) — the
SR-2223 single-layer row, plate or no plate. The secant wandered 20 → 22.8 →
25.9 → 7 on a feature-less port and pinned.

| candidate | knobs (slot 1.0 mm on all) | εr visited | first mode in the window | dip | −6 / −3 dB width | R at dip | η_rad f0 / f_res | health |
|---|---|---|---|---|---|---|---|---|
| **B2** control | 1 layer, strip 0.3 | 20, 38, 72.2, **137.2** | **3538 MHz (+44 %)** at εr 137 | s11 minimum | **60.6 / 95.3 MHz** | 56.5 Ω | 0.78 / 0.39 | decayed |
| **B1** | 1 layer, strip 0.6 | 95, 180.5, 200 | none below 3.55 GHz | — | — | 2.6–2.8 Ω | 0.76 / 0.39 | decayed |
| **A1** | 1 layer, strip 0.3, plate 1.0 | 20, 38, 72.2, **200** | **3119 MHz (+27 %)** at εr 200 | **−22.5 dB** | 38.6 / 71.2 MHz | 41.2 Ω | 0.21 / 0.13 | ringing |
| **A2** | 1 layer, strip 0.6, plate 1.5 | 60, 114, **200** | 2891 MHz (+18 %) at εr 200 | −7.6 dB | 13.4 / 30.3 MHz | 32.7 Ω | 0.77 / 0.09 | **rising** |

Below those permittivities every single-layer row is the same port: Z ≈
4 − j60 Ω at 2450 MHz (slot 1.0; 2.4 − j45 at the package slot), R 2.5–4.5 Ω,
no zero of Im Z anywhere in 1.35–3.55 GHz, η_rad 0.74–0.77 at f0. The
permittivity has no leverage on it until it is large enough to pull the
structure's own mode — which lies ABOVE the window — down into it: the
0.3 mm layer's mode appears at the top edge (3538 MHz) at εr 137; the plate
brings it lower for the same εr (3119 at 200 with the 1.0 mm plate, 2891 at
200 with the wide strip and the 1.5 mm plate).

**Ladder 2 (follow-up, same day).** Since the plate's mode scales roughly
as 1/√εr, A1 was continued past the first ladder's ceiling to put that mode
ON the band:

| point | εr | f_res | dip | −6 / −3 dB width | R at dip | η_rad f0 / f_res | health | wall |
|---|---|---|---|---|---|---|---|---|
| A1x | 320 | **2494 MHz (+1.8 %)** | −7.9 dB | **17.4 / 39.1 MHz** | 40.6 Ω | 0.60 / **0.08** | ringing | 17 min |
| A1x | **331.5** | **2450.0 MHz (0.0 %)**, converged | −7.6 dB | **15.6 / 37.4 MHz** | 36.6 Ω | 0.30 / **0.09** | ringing | 17 min |
| C1 (2 layers + plate 1.0) | 33.846 (the record's) | 2420.6 MHz (−1.2 %) | −7.6 dB | 15.9 / 37.3 MHz | 37.0 Ω | 0.04 / 0.08 | ringing | 14.5 min |
| C1 (2 layers + plate 1.0) | **33.03** | **2450.0 MHz (0.0 %)**, converged | −7.8 dB | **17.1 / 38.3 MHz** | 40.2 Ω | 0.29 / **0.08** | ringing | 12.7 min |

C1 ran 2026-10-31 22:38–23:06 Z (2 solves, 27 min of engine) once the
nightly `openems-solver` job had finished; Z at 2450 MHz on the converged
row is 40.2 − j38.8 Ω, −0.75 dB raw / −0.86 dB behind the catalog tee in
band, and the ideal L-section tuned at 2450 reaches −1.66 dB over 14.7 MHz.
`meets`: f_res yes, return loss no.

## 5. Reading

1. **A single layer in this block is electrically short at any plausible
   permittivity** — B1, B2, A1 and A2 all read as the SR-2223 single-layer
   row (a 2–4 Ω short monopole) up to εr ≈ 100. The plate does not supply
   the missing length: a 1.6 × 1.0 mm plate 1.3 mm above the board is a
   fraction of a picofarad at the current null.
2. **The width a single layer shows is a property of WHERE its mode is, not
   of the topology.** At the top of the window the modes are wide (B2: 61 MHz
   at −6 dB at 3538 MHz; A1: 39 MHz at 3119 MHz); pulled onto the band with
   permittivity (A1x, εr 320 → 2494 MHz) the same structure is 17 MHz wide
   with η_rad 0.08 at resonance, and converged on 2450.0 MHz at εr 331.5 it
   is **15.6 MHz** wide at −6 dB (37 at −3), −7.6 dB raw, −0.85 dB behind
   the tee, η_rad 0.09 at resonance; the ideal L-section tuned at 2450
   reaches −1.6 dB over 15 MHz — the stacked meander's 18 MHz and
   −0.85 dB, with worse efficiency (0.09 vs 0.11). The energy that was in the air around a short radiator is
   now in an εr-320 block: a dielectric resonator, not a chip antenna.
3. So the pre-registration's hope for candidate A does not survive: a
   chip-like bandwidth at 2.45 GHz is not reached by changing the
   conductor's topology inside the 3.2 × 1.6 × 1.3 mm block while the block
   stays a passive dielectric. The real part's 100 MHz at −9.5 dB comes with
   a ground plane that is half the radiator and a matching network on the
   board (SR-584's own premise); what the surrogate still lacks is probably
   not conductor shape but the **coupling to the counterpoise** — the
   lever SR-2270 found (the feed slot) is a coupling lever too.
4. A rig note: at εr ≥ 200 the engine's health verdict degrades (`ringing`
   at 200, `rising` for A2 at 200) — high-permittivity blocks on a 0.30 mm
   cell are near the edge of what the fixed 90 k-step budget resolves; rows
   there are indicative, not calibration-grade.

5. **C1 closes the candidate space the same way.** The stacked pair with
   the plate on their shared node lands on 2450.0 MHz at εr 33.03 — the
   record's own permittivity (33.8), the plate having moved the pair's
   resonance by only −1.2 % at that εr — and is **17.1 MHz** wide at −6 dB
   (38 at −3), −7.8 dB raw, −0.86 dB behind the tee, η_rad 0.08 at
   resonance: the plain stacked pair's numbers (SR-2270: 18.1 MHz, −8.15 dB,
   50 Ω, η 0.11) with a lower R and a worse efficiency. Three different
   conductors at 2450 MHz in this block — the stacked pair, the single
   layer under εr 331, the stacked pair with a top plate — all read 15–18
   MHz at −6 dB. The width is set by what is outside the conductor (the
   block's volume and its coupling to the counterpoise), not by the
   conductor's shape; the topology lane is **closed negative**. The two
   knobs stay as recorded, tested, default-off levers so the candidate
   space is reproducible; the next lever for SR-584 is the coupling
   (feed slot, clearance, ground under the block), not the meander.

## 6. Not in scope

The ground-plane sweep (SR-2226 closed on the old rig; it re-opens on whichever
surrogate has a dip a plane can move), B1 vendor S1P, the catalog's empty
bands (SR-2190), and recording a new rig version — a candidate that meets both
bars is re-recorded by hand, with the topology in `params`.
