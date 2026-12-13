# SR-2251 — the vendor matching network on the chip-antenna surrogate's port

**2026-10-26.** The prerequisite the SR-2226 ground-plane sweep exposed (lane B3
of SR-584; design/openems_2223_chip_antenna_surrogate_2026-10-24.md §5–6). The
calibrated 2450AT18 surrogate reflected 95 % of the offered power on every
plane the sweep tried, so there was no resonance for the plane to move. The
real part is measured *through* the EVB's tee; this gives the surrogate that
tee, re-calibrates it on the EVB, and grades the return-loss claim the
surrogate could not make before — or says, with numbers, why it still cannot.

## 1. Where the elements go, and why not in the field solution

The vendor publishes −16 dB at 2.45 GHz on the EVB through a 1.0 pF / 2.7 nH /
3.9 nH tee (Johanson 36S0021A Rev 4.0 p.3). SR-2223 tried to put a lumped
inductor into the FDTD and measured the engine's lumped element: 3.1 nH reads
3.12 nH in every box shape on openEMS's own 0.5 mm reference loop, reads as a
wire (+3.6 Ω for the asked +48) on the chip rig's 0.30 mm cells in every shape
and both `LEtype`s, and goes non-passive (energy flat for 4.8 M steps) on a
0.04 mm cell — the ADE's coefficients scale as `L/dT` and the chip rig's
timestep is in the wrong regime. That is a measured engine limit, not a
modelling choice to repeat.

An ideal lumped element at a one-port's reference plane needs no mesh: the
input impedance through the network is the ABCD cascade of the elements onto
the measured `Z_port(f)`. So the field solve stays exactly what SR-2223
calibrated — the surrogate on the board, one 50 Ω lumped port
`FEED_IN_PLANE_MM` (4 mm) inside the plane on the GCPW feed — and the network
is a circuit operation on the retained swept impedance:

* `simulate_chip_antenna(..., matching="catalog")` (the default) resolves the
  catalog entry's `matching.evb_values` into elements, cascades them
  antenna → source onto `Z_port(f)`, and grades the **matched** port with the
  gate's two graders — `antenna_verdict` (in-band bar, candidates) and
  `_port_resonance` (dip → crossing → fallback ladder, `bw_10db_hz`,
  `r_at_res_ohm`), the latter through `MatchedPort`, a duck-typed port whose
  `CalcPort` serves the matched sweep. One ladder, two reference planes; not a
  second model (`kicad_mcp/openems/chip_matching.py`).
* The result's top-level `f_res_hz`, `detuning_pct`, `bw_10db_hz`, `in_band`
  are the matched port's; `unmatched` keeps the raw port's; `matching` says
  what was applied, where (`reference_plane: "port"`, the caveat names the
  4 mm + the unreferenced pad-to-plane run that separate it from where the
  EVB's 0402s sit), and `port_sweep` keeps the 701-point raw `Z(f)` so any
  network can be re-applied without a solve (SR-836's lesson).
* `η_rad` is unchanged by a lossless network (radiated / accepted is a
  property of the element); `eta_rad_at_res` is now evaluated at the matched
  port's resonance, which is the operating point that matters.
* `matching.tuned` is the diagnostic: the exact L-section for `Z_port(f0)`
  (the SR-95 synthesizer, E24), cascaded over the real swept impedance and
  graded the same way. It separates "wrong values for this element" from
  "an element no network can match across the band": the −10 dB bandwidth
  it reaches is the measured twin of the Bode–Fano `bw_potential_10db_hz`.

**Topology honoured.** The catalog string is in the datasheet drawing's
order, feed line → antenna: GCPW → 1.0 pF series → 2.7 nH shunt → 3.9 nH
series → chip (read off the p.3 raster on 2026-10-26; recorded as
`matching.evb_values_order = "source_to_antenna"` with a note). Reversing a
tee is a different network: cascading the vendor order onto the EVB's
back-solved chip point (28.4 − j114.9 Ω — the tee removed from 50 Ω) returns
49.9 − j0.03 Ω, the reversed order 2.5 + j113.6 Ω. The test suite asserts the
former.

**Rig version.** The field rig is SR-2223's; the calibration's objective moved
from the raw port to the matched one, and a `2223-v1` record carries neither
a `matching` block nor a retained sweep, so `RIG_VERSION` is `2251-v1` and
the old record is stale until re-recorded.

## 2. What to expect, written before the solve

SR-2226's EVB row: R = 31 Ω at the |S11| argmin with |S11| = −0.39 dB
(|Γ| = 0.956) ⇒ |X| ≈ 256 Ω at the port — a short, capacitive monopole. The
vendor tee back-solved from the published −16 dB wants 28 − j115 Ω at its
antenna terminal: right quadrant, right resistance, **twice** the reactance.
On a series-RLC stand-in presenting 31 − j256 Ω at 2.45 GHz
(`tests/test_chip_antenna.py::_rlc_stand_in`):

| network | Z_in(f0) (Ω) | in-band max \|S11\| (dB) | bw_10dB (MHz) | f_res (MHz) |
|---|---|---|---|---|
| none (raw port) | 31 − j256 | −0.4 | 0 | — |
| vendor tee (1.0 pF / 2.7 nH / 3.9 nH) | 2.2 − j12.6 | −0.56 | 0 | 3089 (the network's own dip) |
| tuned L-section (4.3 nH shunt, 15 nH series) | ≈ 50 | −11.9 | 125 | 2450 |

_(§3 corrects this stand-in: the real port is 31 − j42 Ω at a ~25 MHz-wide dip, not 31 − j256 Ω — the in-band max was read at the band edge.)_

So the pre-registered expectation is: **the vendor's values do not meet the
bar on the surrogate** (residual ≈ 9 dB against −9.5), and **the element is
matchable** — an L-section covers the 100 MHz band with margin, so the
surrogate's Q is not the problem; its port impedance is simply not the real
chip's. The honest claim this enables is therefore the comparative one the
tool makes: the same network on the user's plane vs on the EVB, plus the
tuned section's bandwidth as the plane-sensitive observable.

## 3. Measured — the EVB re-calibration

Run 2026-10-26 18:52–21:25Z after the nightly window, queued on
`/tmp/silkroute-openems.lock` per solve (`scripts/chip_antenna_2251_match_calibrate.py`,
`end_criteria` 1e-4, 90 k-step cap, 1.41 M cells, box load 40–66). Three
solves, every one cached with its 701-point `port_sweep`:

| eps_r_block | **raw** block mode f_res (MHz) | vs 2450 | raw dip (dB @ MHz) | Z at the dip (Ω) | Z(2450) (Ω) | raw in-band max \|S11\| (dB) | **matched** feature, tracked (MHz, dB) | matched in-band max (dB) | tee's own dip (MHz, dB) | tuned L-section → in-band max / bw_10dB | η_rad f0 | health | wall (s) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| **33.846** (recorded) | **2427.95** | **−0.9 %** | −6.0 @ 2424.8 | 31.0 − j42.2 | 9.0 − j62.0 | −0.39 | 2435.3, −2.97 | **−0.22** | 1634.2, −8.1 | 9.1 nH series + 6.8 nH shunt → **−1.32 / 0 MHz** | 0.040 | decayed | 4873 |
| 11.305 | 3552.5 (window edge, no dip) | — | −0.61 @ 3552.5 | 2.0 − j33 | 2.4 − j45.1 | −0.45 | 1634.2, −7.6 (network) | −0.21 | 1634.2, −7.6 | 750 pH shunt + 2.2 nH series → −7.28 / 73.5 MHz | 0.64 | decayed | 310 |
| 7.0 | 2633.8 (fallback, no dip) | — | −0.45 @ 2629.6 | 2.2 − j41 | 2.3 − j45.8 | −0.42 | 1641.5, −7.3 (network) | −0.20 | 1641.5, −7.3 | 6.2 pF shunt + 3.6 nH series → −5.36 / 44.1 MHz | 0.62 | decayed | 120 |

**What the three solves said, in order of importance.**

1. **A matching network has a resonance of its own, and a calibration must
   not fit to it.** The first version of this branch fitted εr on the
   *matched* port's `f_res`. All three solves read the same 1634 MHz: the raw
   port is 2 − j75 Ω there at every εr (the feed's own capacitance, nothing
   to do with the block), and 1.0 pF + 3.9 nH series / 2.7 nH shunt on that
   load is a −8 dB dip — the deepest in the window, so the cold ladder picked
   it while the block mode seen through the tee (−3 dB at 2435 MHz) sat in
   `candidates`. A 3× change in εr moved the matched `f_res` by 0.00 MHz.
   Fixed in this branch: the secant fits the **raw** block mode
   (`unmatched.f_res_hz`), and the matched grading **tracks** the raw
   resonance (`_port_resonance(track_hz=…)`, SR-1056's mechanism), so the
   matched feature reported is the element's; the network's dip stays in
   `candidates`. The record was then re-graded from the cached sweep —
   `regrade_result()`, no solver — and `measured.regraded` says so. Solve 3
   (εr 7.0) was already running when this was diagnosed and finished on its
   own (120 s: nothing to ring down); it changed nothing, as predicted.
2. **The block mode exists only on the calibrated point.** εr 33.846 has a
   real −6 dB dip at 2425 MHz with Z = 31 − j42 Ω (the 10-24 answer, bin for
   bin); εr 11.3 and 7.0 have no dip above −0.6 dB anywhere in 1.35–3.55 GHz
   (R ≈ 2 Ω throughout: the bare short monopole of SR-2223 §3). The secant's
   proportional first step (−33 % error → εr 11.3) therefore landed outside
   the regime where the knob works at all; that is the matched-objective
   defect in (1), not a new fact about the block.
3. **The surrogate's Q is the problem, not the vendor's values.** The §2
   pre-registration assumed a 31 − j256 Ω element from the in-band max; that
   inference was wrong — the in-band *max* is at the band edge, and at the
   dip the port is 31 − j42 Ω, only ~25 MHz wide, already 9 − j62 Ω at
   2450. The vendor tee on it reads −0.22 dB in band (it *detunes* the
   surrogate: the tee is built for a ~28 − j115 Ω, ~100 MHz-wide element),
   and the ideal L-section tuned exactly at 2450 reaches −1.32 dB in band
   with **0 MHz** of −10 dB bandwidth. No lumped network covers 2400–2500 MHz
   with this element: its −6 dB raw dip is a quarter of the band. The real
   chip's ≥ 9.5 dB over 100 MHz implies a loaded Q of ~15–20; the surrogate's
   is several times that (two coupled meander layers in a lossless εr-34
   block, ceramic loss unmodelled). The next surrogate change that can meet
   the bar is a lossier / lower-Q element (ceramic tan δ, or a wider meander
   strip), not a different tee.

**Recorded** (`footprints/data/chip_antenna_calibration.json`, rig `2251-v1`,
re-graded from the 21:21Z-cached εr 33.846 solve): `eps_r_block = 33.846`,
`residual_pct −0.9` (block mode), `residual_matched_pct −0.6` (tracked
feature through the tee), `meets = {f_res: True, return_loss: False}`,
matched in-band max −0.22 dB vs the −9.5 dB bar, `matching` block with the
three elements and their vendor MPNs, `port_sweep` retained. `eta_rad_at_res`
is `None` on the record with a `farfield_at.regrade_note`: the solve evaluated
it at the network's 1634 MHz dip and a re-grade cannot move a far field.

**Decision for PR SR-2253.** The sidecar IS re-recorded — from a solve that
resolves the block mode (εr 33.846, −0.9 %, the same point as 10-24) — and the
PR ships the matching network, the corrected calibration objective, the
tracking, `regrade_result`, and this finding. The return-loss bar is **not**
met and the known-answer test asserts the −0.22 dB residual against the
record, with the reason above. No further solve is needed for this PR; the
next solve belongs to a surrogate-Q issue, not to this one.

## 4. What this does and does not change for `openems_chip_antenna_check`

* `stage="solve"` now grades both sides of the delta behind the same network
  (`matching="catalog"` by default; `None` for the raw port; a string or an
  element list for the user's own values). The record side says what it was
  graded behind, and a mismatch between the two sides is a warning naming the
  two reference planes.
* The absolute matched |S11| on a user's board is still not the shipped
  match: the vendor says the values on a client's PCB differ, and the elements
  here are ideal (no ESR, no SRF, no pad parasitics). `matching.tuned` is the
  values that would match **this** board's surrogate at f0 — a starting point
  for the VNA sweep, not its replacement.
* B1 (vendor S1P ingest) stays open; nothing here assumes an S-parameter file.
