# Does the openEMS antenna gate predict a real board? Pre-registration (#644)

Written and committed before any board is ordered. `frozen.json` holds the SHA-256 of this
file, the predictions, the board files, the fab packages, the protocol and the analysis
script; `analyze.py` refuses to run if one of them has changed.

**Question.** For three inverted-F antennas on one stackup and outline, does
`openems_antenna_gate` at its defaults predict the resonance, and give the right pass/fail
verdict, of boards that were built and measured?

**Scope.** One-port S11 only. Whatever the outcome, it says nothing about efficiency, gain or
radiation pattern, about other antennas, stackups or bands, or about an antenna in a product.

## Boards

| | arm mm | feed offset mm | origin |
|---|---|---|---|
| A tuned | 22.1254 | 5.5314 | the demo's tuned board |
| B middle | 20.5439 | 5.1360 | the arithmetic midpoint of A and C, both dimensions |
| C untuned | 18.9624 | 4.7406 | the demo's first board, which the gate refused |

A and C are emitted again from the dimensions in `docs/demos/antenna/transcript.jsonl` and,
before the launch is added, are byte for byte the boards of that transcript. B was
fixed as the midpoint before anything was solved; its verdict was not known. All three share
a 40.0 x 36.3 mm outline, 0.8 mm FR-4 (er 4.4, tan d 0.02 as declared in the file), 1 oz
copper, green mask, and one U.FL launch. A fourth board carries open, short, load and thru.

## Reference planes

- **Port plane P1**: y = 15.0 mm, on the 50 ohm feed line, 15 mm before the ground edge.
  The gate's port stands here, and every number below, predicted or measured, is S11 at P1 in
  50 ohm. The launch copper, its vias and mask openings are in the solved file; the
  connector body, solder and cable are not.
- **Calibration plane P2**: y = 20.0 mm. On every structure of the calibration board the same
  launch and the same 5.0 mm of line lead to the standard at P2.

Measured data are corrected to P2 with the board's own open, short and load (three-term, one
port), then moved 5.0 mm back to P1 with a line of 50 ohm, effective permittivity 3.36 and
0.85 Np/m at 2.44 GHz. The standards are defined from closed forms: the open is 0.31 mm of extra
line, the short 0.10 nH, the load 50 ohm in series with 0.35 nH. None of these numbers is
adjusted later. The thru is recorded and not used.

## Frozen predictions

The gate ran unchanged on the exact files in `boards/`, with the call the demo uses: 2.44 GHz,
2.400-2.4835 GHz, a -10 dB bar, everything else at its default. `predictions.json` names the
commit, the hash of the product source and of the solver library. Full sweeps are in
`predictions/raw/`.

| board | resonance GHz | worst in-band dB | best in-band dB | -10 dB bandwidth MHz | verdict |
|---|---|---|---|---|---|
| ifa_a_tuned | 2.4243 | -18.85 | -31.59 | 327 | PASS |
| ifa_b_mid | 2.5529 | -11.02 | -16.74 | 400 | PASS |
| ifa_c_untuned | 2.7286 | -6.34 | -8.48 | 444 | FAIL |

### Sensitivity

Each row is the same board file with one property changed, and a full solve. These are
frozen too, and are context, not criteria.

| board | changed | resonance GHz | worst in-band dB | -10 dB bandwidth MHz | band at -10 dB | gate |
|---|---|---|---|---|---|---|
| ifa_a_tuned | as_ordered | 2.4431 | -19.88 | 304 | yes | PASS |
| ifa_a_tuned | er_4.2 | 2.4431 | -21.34 | 345 | yes | PASS |
| ifa_a_tuned | h_0.63 | 2.4902 | -11.65 | 257 | yes | FAIL |
| ifa_a_tuned | etch_in_0.05 | 2.4149 | -17.59 | 317 | yes | PASS |
| ifa_a_tuned | mask_none | 2.4494 | -19.93 | 344 | yes | PASS |
| ifa_b_mid | as_ordered | 2.5686 | -9.15 | 344 | no | FAIL |
| ifa_b_mid | er_4.2 | 2.5718 | -10.35 | 424 | yes | PASS |
| ifa_b_mid | er_4.6 | 2.5310 | -11.81 | 377 | yes | PASS |
| ifa_b_mid | h_0.63 | 2.6251 | -6.37 | 225 | no | FAIL |
| ifa_b_mid | h_0.83 | 2.5404 | -12.01 | 412 | yes | PASS |
| ifa_b_mid | etch_in_0.05 | 2.5435 | -11.25 | 386 | yes | PASS |
| ifa_b_mid | etch_out_0.05 | 2.5467 | -10.64 | 364 | yes | PASS |
| ifa_b_mid | mask_none | 2.5843 | -9.76 | 416 | no | FAIL |
| ifa_b_mid | mask_x2 | 2.5216 | -12.62 | 384 | yes | PASS |
| ifa_c_untuned | as_ordered | 2.7474 | -5.34 | 327 | no | FAIL |
| ifa_c_untuned | er_4.2 | 2.7569 | -6.13 | 475 | no | FAIL |
| ifa_c_untuned | h_0.63 | 2.8196 | -3.91 | 0 | no | FAIL |
| ifa_c_untuned | etch_in_0.05 | 2.7161 | -6.49 | 439 | no | FAIL |
| ifa_c_untuned | mask_none | 2.7694 | -5.82 | 455 | no | FAIL |

Thickness: the fab's 0.8 mm is the finished board, +-0.1 mm, so with two 35 um copper layers the
laminate is 0.63 to 0.83 mm. Etch: every outer copper edge moved by 0.05 mm, so a 0.6 mm trace
becomes 0.5 or 0.7 mm; the fab allows +-20 %. Mask: none, and twice the declared
thickness. "As ordered" is what the fab states for this build, er 4.5 and 0.73 mm.

How to read it:

- A stays in band and C stays out in every row. B passes in six of its nine rows and in the
  frozen prediction, and fails as ordered, at the thin end of the thickness tolerance and
  without mask.
- A at 0.63 mm covers the band, but the gate refuses it on a static rule: the board no longer
  has the thickness the antenna was drawn for.
- Moving the copper edges in or out both lower B's dip, by 0.4 and 0.2 %. A real effect
  would change sign, so a shift of that size is within what the mesh does.
- er 4.6, 0.83 mm, etch outward and double mask were solved on B only, to save solver time.

## Measurement

`PROTOCOL.md`. At least three units per design; three sessions, each with a new pigtail, a new
calibration and one connection of every unit, in a frozen random order.

- **Primary units**: the first three serials of each design that look right and read at most
  1 ohm from feed to ground. Serials are given out before any RF. A unit is rejected on
  that inspection only, never on its S11, and is listed with the reason.
- **Primary sessions**: the first three valid ones. A session is valid if all its files are there
  and readable, and the open and load, connected again at the end, are within 0.10 and 0.05 (in
  |reflection|) of their definitions anywhere from 1.8 to 3.4 GHz. An invalid session is
  replaced as a whole and still reported.
- Every file is in `RESULTS.md`: spares, rejected connections, touch tests, invalid sessions.

## How a trace is read

- **Resonance**: the |S11| minimum nearest 2.44 GHz, in 1.8-3.4 GHz, that is at or below -6 dB and
  stands 3 dB clear on both sides before the trace goes lower. It is a measured point:
  no smoothing, no interpolation, no fit. These are the gate's thresholds; on the gate's
  own sweeps the rule returns the gate's number.
- **No such dip**: the error counts as infinite. The unit is not dropped.
- **Worst in-band |S11|**: the largest value at a measured point in 2.400-2.4835 GHz.
- **Unit**: the median of its three sessions, for each number. A unit whose resonance
  spreads more than 1 % is marked unstable and still counts.
- **Unit error**: (measured - predicted) / predicted resonance, against its own design.
- **Design**: passes if the median of its three units' worst in-band |S11| is at or below
  -10.00 dB, which is the same as two units of three passing. Split units are named.
  This is the whole of a measured pass. The gate also wants a resonance feature within 5 % of
  2.44 GHz; that screens its own sweep and is not applied to a board, whose job is the band.

## Outcome

- **SUPPORTED**: the median absolute resonance error over the nine primary units is at most
  3.0 %, **and** the measured pass/fail equals the gate's on all three designs.
- **NOT SUPPORTED**: the data are complete and either part fails.
- **INCOMPLETE**: fewer than three valid units of a design or three valid sessions, or a file
  that cannot be read, is misnamed or repeats another. Not a verdict, and not support.

The primary result uses the predictions above as they stand. No permittivity, thickness or
other parameter is fitted to the measurement. The script also prints, marked secondary,
the comparison with the "as ordered" prediction and with the standards' parasitics halved and
increased by half. Those cannot change the outcome. Any later analysis goes under a separate
heading and is called exploratory.

## Threats, known before the measurement

- **B may well come out "wrong" because of the laminate, not the solver.** The files declare the
  demo's 0.8 mm and er 4.4. The fab states er 4.5 and a finished 0.8 mm, so about 0.73 mm of
  laminate. The gate passes B at -11.02 dB on the first and refuses it at -9.15 dB on the
  second. If the boards are as the fab states and the gate is accurate, B measures as a fail
  against a frozen pass, and the outcome is NOT SUPPORTED. The primary prediction stays with the
  file, because the file is what the gate was given, and it was not switched after this was
  seen. The "as ordered" comparison is frozen beside it as secondary. Resonance is not at issue:
  the two differ by 0.6 to 0.8 %.
- **The verdict on B is fragile in any case.** It is 1.0 dB from the bar, with its dip 4.6 % above
  2.44 GHz against the gate's 5 % limit. B was chosen by geometry, not to be borderline. A wrong
  B alone does not show the solver to be far off, and a right B is weak evidence. A and C are
  8.8 and 3.7 dB from the bar. The per-design errors are reported so that both can be seen.
- **The launch moves the prediction.** With it, the dips of A and C are 0.6 to 0.7 % below the
  2.4400 and 2.7474 GHz recorded in the demo for the same antennas without a launch.
- **Thickness alone can use up the 3 %.** At the thin end of the fab's tolerance the dips move
  up by 2.7 % (A), 2.8 % (B) and 3.3 % (C). Board thickness is measured and reported, and is
  not used to correct anything.
- **The cable is not in the model.** The ground plane, 39 x 29.5 mm, is about a quarter
  wavelength, so current on the cable's outside can move the resonance. The sleeves and the
  touch test limit and show this; they do not remove it.
- **The connector body, solder and surface finish are not in the model.** The gate's port sees
  0.6 mm of launch copper behind P1 (about 0.06 pF, 0.02 in reflection) that the measurement
  calibrates out.
- **On-board standards are not traceable.** Their parasitics are estimates; the secondary table
  shows how much they matter. One calibration board serves all units, so board-to-board
  variation of the launch stays in the error.
- **One fab, one batch, three units.** The spread between batches is not tested.
- **The three designs are one family** and not independent evidence.
- **Two launch details are shaped by the gate.** It skips through-hole pads without saying so
  (#636), hence a surface-mount U.FL and not an SMA. And it gives a pad a solder-mask
  coat that the pad's own mask opening then removes: openEMS drops that empty solid, and
  the gate refuses the board as a bad rig. All three boards hit this on the first
  layout, so copper now covers every pad. The gate was not changed.
