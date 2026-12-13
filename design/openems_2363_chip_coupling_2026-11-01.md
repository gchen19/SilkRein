# SR-2363 — the chip-antenna surrogate's coupling to the counterpoise: the ladder

Written 2026-11-01 on branch `feat/2363-openems-chip-antenna-surrogate`
(lane of SR-584, after SR-2223 → SR-2251 → SR-2270 → SR-2325), **before the first
solve** — §1–§4 are the pre-registration; §5 is filled in from the solver.

## 1. Where this starts

`design/openems_2325_chip_topology_2026-10-31.md` §5.5: three different
conductors at 2450 MHz in the 3.2 × 1.6 × 1.3 mm block — the stacked pair
(εr 33.8), a single layer under εr 331, the pair with a top plate — all read
15–18 MHz at −6 dB, −7.6…−8.2 dB raw, −0.85 dB behind the catalog tee. The
width is set by what is OUTSIDE the conductor: the block's volume and its
coupling to the counterpoise. The one lever that moved the width (SR-2270: the
feed slot, 0.263 → 0.6 → 1.0 mm, −6 dB width 0 → 15 → 18 MHz, R at the dip
31 → 40 → 50 Ω) is a coupling lever, and it had not saturated at 1.0 mm. Two
caveats were left open: the feed trace was sized for the 0.3 mm slot and not
re-solved (SR-2270 §4.5, SR-2325 §6), and SR-2226's plane question re-opens on a
surrogate whose dip a plane can move.

## 2. What was built

Three more recorded knobs on rig `2270-v1`, in
`openems/chip_surrogate_coupling.py` (`SURROGATE_KNOBS` is now eight;
`chip_antenna.py` stays at 1,499 lines — the hooks are line-neutral, the
logic is in the sibling). Defaults are the recorded rig: the record's params
build **1,417,955 cells**, the sidecar's own number, and the layout dict is
equal with the knobs absent or explicitly at their defaults (tested).

| knob | default | what it draws |
|---|---|---|
| `feed_width_mm` | `None` → the rig rule: the 50 Ω GCPW width for the **0.3 mm slot** (1.074 mm), whatever the slot is | the trace, the channel and the port width. Bounded by the package width (1.6 mm, the pad): refused above it. |
| `ground_side_gap_mm` | `None` → the EVB notch (plane edge 3.7 mm from the block's long side) | the EVB's corner notch re-cut so the plane edge PARALLEL to the chip is this far from the block, both layers, the via wall following the edge. EVB geometry only. |
| `ground_under_block` | `0` (the EVB clears both layers) | `1`: the bottom layer's corner under the chip (x 39.5–46, y 0–6.5) is ground; the feed still enters the plane at y = 6.5 (same port). EVB only. |

Every layout now carries `feed_width_from`, `feed_z0_model_ohm` (the
closed-form Z0 of the line as drawn), `ground_side_gap_mm`,
`ground_under_block`, `notch_edge_x_mm`; every solve's `params` carry the
three knobs (`feed_width_mm` `None` under the rule, like `gcpw_gap_mm`), so
the cache key tells the points apart and a pre-SR-2363 cache reads back as
the rig.

**The feed width per slot, on the EVB stack** (1.0 mm FR4 εr 4.4, 35 µm;
`--feed-widths`):

| slot (mm) | 50 Ω width solved | drawn | Z0 of the drawn line | the record's 1.074 mm line at this slot |
|---|---|---|---|---|
| 0.263 (package rule) | 0.978 | 0.978 | 50.0 Ω | 48 Ω |
| 0.3 (the rig rule) | 1.074 | 1.074 | 50.0 Ω | 50.0 Ω |
| 1.0 (the record) | **1.701** | **1.6 (capped)** | 51.7 Ω | **63.1 Ω** |
| 1.5 | 1.811 | 1.6 (capped) | 53.6 Ω | 65.7 Ω |
| 2.0 | 1.871 | 1.6 (capped) | 54.7 Ω (= microstrip) | 67.1 Ω |

So "re-solve the trace for the slot" cannot be done literally on this EVB:
from 1.0 mm up the 50 Ω line is wider than the chip's pad, and a trace edge
0.05 mm from the pad edge is two load-bearing mesh lines 0.05 mm apart (a
CFL collapse). The ladder draws the pad width, 1.6 mm, which puts the line
within 10 % of 50 Ω at every slot — against 63–67 Ω for the record's line.
That is the SR-2270 §4.5 caveat as a measurable: W1 below changes ONLY the
line (63 → 52 Ω) at the record's slot.

Geometry facts the knobs expose (EVB: board 46 × 20 mm, chip centre
(44, 2.6), block x 43.2–44.8, y 1.0–4.2, feed face +y, plane from y = 6.5):

* the right-hand top ground beside the launch is a 0.46 mm sliver at the
  record (slot 1.0, trace 1.074), 0.2 mm at W1, and **gone past 1.46 mm of
  slot** (the board edge): W2 and W3 are one-sided GCPW (3 top rects, not 4;
  9 walls, not 11);
* the lateral plane edge is 3.7 mm from the block on the EVB; 1.5 mm is
  still outside the catalog's 4 × 6.5 mm clearance (x 42–46), 1.2 mm would
  be its edge;
* the feed is unreferenced for 1.8 mm (pad end 4.7 → plane 6.5) on every
  row, ground under the block included — the knob fills the bottom corner,
  the feed port and the plane edge along the feed do not move.

## 3. The ladder (pre-registered)

`scripts/chip_antenna_2363_coupling_ladder.py --default-candidates`: rig
`2270-v1`, εr start **33.846** (the record), one secant calibration of
`eps_r_block` per candidate on the RAW block mode (SR-2251), `max_solves` 2,
εr range 7–200, `end_criteria` 1e-4, 90 k-step budget, catalog tee through
`regrade_result`, **slot named on every row** (the script refuses a
candidate without `gcpw_gap_mm`). Rows read the raw dip's −6 / −3 dB width,
R at the dip, Z at 2400 / 2450 / 2500, raw and tee-matched in-band maxima,
the ideal L-section, η_rad at f0 / f_res, engine health, wall. Baseline =
the record (slot 1.0, line 1.074 mm): 2435.3 MHz, −8.15 dB, R 50.3 Ω,
**18.1 / 38.9 MHz**, −0.85 dB behind the tee, η_rad 0.11, ringing, 33 min.

| cand | knobs | written before solving |
|---|---|---|
| W1 | `gcpw_gap_mm=1.0, feed_width_mm=1.6` | the record's slot, the line 63 → 52 Ω: f_res within 0.5 % of 2435, R at the dip and the −6 dB width within 15 % of 50 Ω / 18 MHz. If the width is instead a large lever, SR-2270's attribution of the slot lever to the element was wrong. |
| W2 | `gcpw_gap_mm=1.5, feed_width_mm=1.6` | one-sided GCPW. The monotone slot series flattens: width ≤ 25 MHz, R at the dip 50–60 Ω (over-coupled, dip shallower than −8 dB), f_res −1 ± 0.5 %. |
| W3 | `gcpw_gap_mm=2.0, feed_width_mm=1.6` | saturated — within noise of W2. |
| G1 | `gcpw_gap_mm=1.0, ground_under_block=1` | f_res down 1–3 % (the image lowers the mode), R at the dip DOWN (the image current opposes the horizontal limbs), η_rad at f0 down ≥ 30 %, width narrower or unchanged — the vendor's "clear all layers" measured as a loss, not a lever. |
| P1 | `gcpw_gap_mm=1.0, ground_side_gap_mm=1.5` | the lateral edge 3.7 → 1.5 mm: f_res down 1–2 %, R at the dip UP, width up but < 30 MHz. The row most likely to move the width; if it does, 0.6 mm (two cells, inside the vendor clearance) is the follow-up. |
| P2 | `gcpw_gap_mm=1.0, ground_side_gap_mm=6.0` | the other direction: f_res up < 1 %, R down, width down. P1/P2 give the sign and slope of the width in the lateral coupling. |

Bars (SR-2270 / SR-2325): raw dip ≥ 60 MHz at −6 dB **and** ≤ −7.5 dB behind
the catalog tee in band. **No row is expected to meet either**; the
deliverable is the sign and the slope of each coupling lever on the width,
so the next lane combines the ones that help. The sidecar is not
re-recorded here. Budget ≤ 12 solves (6 × ≤ 2 secant steps) at ≈ 13–17 min
of engine each on an idle box (the record point took 33 min while sharing
the box); every solve under `/tmp/silkroute-openems.lock`, started after
the gate-train flock is free, never while the nightly `openems-solver` job
is queued or running.

## 4. Dry builds (no solve; `scratchpad/ladder2363/dry_build.json`)

| point | cells | lines x / y / z | smallest cell x / y / z (mm) | walls | top / bottom rects | line as drawn |
|---|---|---|---|---|---|---|
| record | 1,417,955 | 203 / 127 / 55 | 0.19 / 0.10 / 0.22 | 11 | 4 / 2 | 1.074 mm, 63.1 Ω |
| W1 | 1,424,940 | 204 / 127 / 55 | 0.175 / 0.10 / 0.22 | 11 | 4 / 2 | 1.6 mm, 51.7 Ω |
| W2 | 1,454,475 | 205 / 129 / 55 | 0.15 / 0.125 / 0.22 | 9 | 3 / 2 | 1.6 mm, 53.6 Ω |
| W3 | 1,438,910 | 206 / 127 / 55 | 0.175 / 0.125 / 0.22 | 9 | 3 / 2 | 1.6 mm, 54.7 Ω |
| G1 | 1,417,955 | 203 / 127 / 55 | 0.19 / 0.10 / 0.22 | 12 | 4 / 3 | 1.074 mm, 63.1 Ω |
| P1 | 1,424,940 | 204 / 127 / 55 | 0.19 / 0.10 / 0.22 | 11 | 4 / 2 | notch edge 41.7 mm |
| P2 | 1,424,940 | 204 / 127 / 55 | 0.19 / 0.10 / 0.22 | 11 | 4 / 2 | notch edge 37.2 mm |

No candidate introduces a smaller cell than the record's (the 0.10 mm y
cell is the meander's); solve time should be the record's ± 3 %.

## 5. Results

Run 2026-11-02 07:24–09:50 Z, **8 solves, 146 min of engine** (the box was
carrying other sessions' gate trains, load 11–25; solves took 15–25 min
instead of the budgeted 13–17). Launched without the gate-train wait on the
coordinator's instruction (the per-solve `/tmp/silkroute-openems.lock` and
the nightly-job guard are the etiquette; the flock wait had held the ladder
for six hours behind back-to-back trains). Every candidate converged on
f_res (W1 and W3 needed one secant step, εr 33.846 → 35.27 / 35.06); **no
row met either bar**. Rows verbatim: `design/openems_2363_chip_coupling_2026-11-01.json`
(the ladder's `--out`); `--report` prints them. Baseline = the `2270-v1`
record (slot 1.0, line 1.074 mm, εr 33.846).

| row | knobs (slot 1.0 unless said) | εr | raw f_res (MHz) | dip (dB) | R at dip (Ω) | −6 / −3 dB width (MHz) | Z 2400 / 2450 / 2500 (Ω) | tee in-band max (dB) | tuned L max / bw10 | η_rad f0 / f_res | health | wall |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **record** | line 1.074 (63 Ω) | 33.846 | 2435.3 (−0.6 %) | −8.15 | 50.3 | **18.1 / 38.9** | 10−j47 / 47−j92 / 4−j71 | −0.85 | −1.47 / 7 MHz | 0.11 / — | ringing | 33 min |
| W1 | line 1.6 (52 Ω) | 33.846 | 2501.5 (+2.1 %) | −6.8 | 36.9 | 12.0 / 36.0 | 5−j50 / 7−j45 / 36−j41 | −0.48 | −4.1 / 37 MHz | 0.62 / 0.12 | ringing | 16.7 min |
| W1 | line 1.6, re-fitted | **35.268** | 2450.0 (0.0 %) | −6.5 | 31.8 | **9.2 / 34.4** | 7−j47 / 32−j40 / 5−j63 | −0.65 | −1.6 / 14.7 MHz | 0.30 / 0.14 | rising | 21.4 min |
| W2 | slot 1.5, line 1.6 (54 Ω) | 33.846 | 2428.0 (−0.9 %) | −7.1 | 43.4 | 13.5 / 36.2 | 11−j43 / 17−j84 / 3−j63 | −0.49 | −1.4 / 0 MHz | 0.05 / 0.11 | rising | 24.7 min |
| W3 | slot 2.0, line 1.6 (55 Ω) | 33.846 | 2494.1 (+1.8 %) | −7.0 | 41.8 | 12.8 / 35.7 | 6−j52 / 9−j46 / 46−j62 | −0.61 | −3.5 / 37 MHz | 0.62 / 0.11 | ringing | 20.5 min |
| W3 | slot 2.0, line 1.6, re-fitted | **35.064** | 2450.0 (0.0 %) | −6.7 | 37.0 | 10.8 / 34.3 | 8−j49 / 37−j43 / 6−j66 | −0.75 | −1.9 / 14.7 MHz | 0.29 / 0.12 | ringing | 17.1 min |
| **G1** | ground under the block | 33.846 | 2428.0 (−0.9 %) | **−14.0** | **68.5** | **31.2 / 54.4** | 10−j2 / 43−j88 / 3−j47 | −0.35 | −0.8 / 0 MHz | **0.031** / — | **decayed** | 14.5 min |
| **P1** | lateral edge 1.5 mm | 33.846 | 2428.0 (−0.9 %) | **−12.4** | 39.7 | **24.7 / 43.0** | 9−j38 / 52−j96 / 4−j67 | −0.67 | −1.0 / 7.3 MHz | **0.073** / — | ringing | 14.9 min |
| **P2** | lateral edge 6.0 mm | 33.846 | 2435.3 (−0.6 %) | −7.3 | 48.2 | 15.3 / 38.6 | 11−j50 / 44−j91 / 5−j71 | **−0.93** | −1.7 / 14.7 MHz | **0.134** / — | ringing | 15.3 min |

(η_rad at f_res is `None` on the one-solve rows: the far field was evaluated
at the graded — tee-tracked — resonance and dropped by `regrade_result` when
the raw and graded frequencies differ; η_rad at f0 is on every row.)

**Against the pre-registration, row by row.**

1. **W1 falsified the "line within 15 %" expectation.** Re-solving the trace
   to the pad width (63 → 52 Ω by the model) moved the block mode UP 2.7 %
   at the record's εr (2435 → 2501 MHz), and re-fitted onto 2450 (εr +4 %)
   it reads R 32 Ω instead of 50, a −6 dB width of **9.2 MHz instead of
   18.1**, η_rad at f0 0.30. The record's narrow, 63 Ω line is part of its
   coupling: the trace's own capacitance to the slot edges and its width at
   the pad are a larger part of the launch than the 20°-of-line transformer
   estimate in SR-2270 §4.5 allowed. So the "untried" re-solve of SR-2325 §6 is
   now tried, and it goes the wrong way on every observable — the 1.074 mm
   line stays.
2. **The slot has saturated at 1.0 mm** (W2 ≈ W3 ≈ W1 at the same line:
   12.0 / 13.5 / 12.8 MHz at εr 33.846; the right-hand top ground being gone
   past 1.46 mm changes nothing the port sees). As pre-registered.
3. **Ground under the block was predicted wrong in sign and right in
   efficiency.** The dip went to −14.0 dB with R 68 Ω (up, not down) and
   the −6 dB width to **31.2 MHz** — the widest row of the lane, +72 % on
   the record — but η_rad at f0 fell to **0.031** (−72 %), the engine
   verdict is `decayed` for the first time on this surrogate (a leakier
   mode), and behind the tee it is the worst row (−0.35 dB). f_res moved
   −0.3 % against the record, not the predicted −1…−3 %.
4. **The lateral edge has the predicted sign on width and the opposite on
   R**: 1.5 mm gives 24.7 MHz (+36 %, R 40 Ω, η 0.073), 6.0 mm gives 15.3 MHz
   (−16 %, R 48 Ω, η 0.134, and the lane's best tee number, −0.93 dB —
   0.08 dB better than the record). Slope ≈ −2.1 MHz of −6 dB width per mm
   of edge distance between 1.5 and 6.0 mm; f_res moves < 0.3 %.

**The reading.** Every coupling lever that widened the dip did it by
**loss, not radiation**. Read the −3 dB widths as a loaded Q and divide by
η_rad to get the radiation Q: record Q_t ≈ 63, Q_rad ≈ 570; P1 (plane
closer) Q_t ≈ 56, **Q_rad ≈ 770**; G1 (ground under) Q_t ≈ 45,
**Q_rad ≈ 1450**; P2 (plane further) Q_t ≈ 63, Q_rad ≈ 470. Bringing the
counterpoise closer — beside the block or under it — stores more of the
mode's energy in the 1.0 mm tan δ 0.02 FR4 between the block and the
copper, which lowers the loaded Q (the width) and raises the radiation Q at
the same time; moving it away does the reverse. The real chip needs a
radiation Q of ~27 (≥ 9.5 dB over 100 MHz at 74 % efficiency); the
surrogate's is 500–1500 whatever the plane does, and the one lever that
improved it (P2, the edge 6 mm away) improved it by 20 %. So the width of
this surrogate is not set by its coupling to the counterpoise any more than
by its conductor (SR-2325): the stacked-meander mode in a lossless block is a
high-Q resonator, and the plane can only load it. Bars: best −6 dB width
31 MHz vs ≥ 60 (and bought with η 0.03), best tee −0.93 dB vs ≤ −7.5 —
**not met; the lane closes negative**. The record stays `2270-v1`; the
three knobs stay as recorded, tested, default-off levers. What is left for
SR-584's bandwidth claim is not the surrogate's geometry: it is the vendor's
own S-parameters (B1) or treating the surrogate as the comparative
instrument it was built to be (Δf_res, Δη_rad across planes), which this
lane did measure — P1/P2 are the first plane-dependence rows with a real
dip (SR-2226's re-open condition is now met, with the plane's effect read on
η_rad, not on f_res).

## 6. Not in scope

The plane-LENGTH sweep (SR-2226's five-plane table; `plane_len_mm` already
exists and takes the new knobs), vendor S1P (B1), the catalog's empty bands
(SR-2190), a new rig version — a candidate that meets both bars is
re-recorded by hand.
