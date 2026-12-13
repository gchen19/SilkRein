# SR-2415 — the lumped L-match at the feed, measured on brief B (2026-11-05)

Child of tracking SR-2201. The second match knob the round-2 record asked for
(`design/openems_2362_round2_2026-11-01.md` §4.2): three of the six SR-2184
briefs stop at an R the tap cannot reach, and B (Wi-Fi 5, 5.15–5.85 GHz on
1.0 mm FR4, 30 × 50 mm counterpoise) is the brief it exists for.

## 1. What shipped

| deliverable | where | what |
|---|---|---|
| 1 arithmetic | `openems/ifa_lumped_match.py`, `tune_ifa` | every solve keeps its swept `Z(f)` (`resonance.band_trace`); when the objective is not met the result carries `lumped_match`: the exact L sections for `Z(f0)` → 50 Ω from the SR-95 synthesizer (`authoring/matching_network.py`, topology `l`, E24), each cascaded over the WHOLE sweep with SR-2251's `cascade_input_impedance` and graded with `band_coverage` at the bar — `bare` vs `matched` figures, the matched window, `residual`, `network.q_loaded`, every candidate. No solve. |
| 2 verified | `tune_ifa(verify_match=True)` | one solve of the kept `best` on the verdict mesh (gate mesher), the network cascaded on THAT sweep and graded with `antenna_gate.antenna_verdict` (SR-767 rules); `lumped_match.verified` carries `gap_db_at_f0`, `matched_verified` the pass. A polished `best` is re-graded, not re-solved (§3.2). |
| 3 board | `emit_ifa_board(lumped_match=…)`, `openems_synthesize_ifa(emit_match=True)` | two 0402 footprints at the feed port, tagged `Antenna_Match_Of = AE1` with role / kind / value / order properties; `Value` fields (`0.51pF`, `3nH`) are the BOM lines; `board.match` reports them. A bare emission is byte-identical to before. |
| 4 gate + scorecard | `antenna_gate(matching="board")`, `check_antenna_verdicts`, `evals/grade.py` | the gate cascades the board's network on its own board solve: `match: "lumped"`, `passed` / `s11` / `coverage` are the matched figures, `bare` keeps the raw port's, `passed_on` says which. Fab's checker rows carry `match` / `passed_on`; the eval grader honours `rubric.antenna.lumped_match_allowed` (default `true`, added to the six SR-2184 scenarios) and records `match` / `passed_on` either way. |
| 5 measured | this note, §3 | B: bare → arithmetic → verified → gate on the emitted board. |

Tests: `tests/test_openems_2415_lumped_match.py` (20, no solver): the
arithmetic on a sweep fitted to B's recorded numbers, `tune_ifa` with the
solver stubbed, the emitter ↔ gate round trip (pad geometry read back with
the PDN parser, KiCad DRC adds no error class), fab's checker, the grader
and the scenario lint.

## 2. Design decisions

**Elements at the port's reference plane, not in the field solution.** The
issue sketched SR-2251's tee as "AddLumpedElement at the port". It is not:
SR-2251 tried in-FDTD lumped elements and measured a 3.1 nH element reading as
a wire (+3.6 Ω for the asked +48) on 0.30 mm cells and going non-passive on
0.04 mm ones (`openems/chip_matching.py` module docstring), so the chip rig
cascades the network on the retained port sweep. This knob does the same,
with the same function. The price is the same caveat, carried in every
block: ideal elements (no ESR, SRF, pad parasitics), and a network with its
own resonance (the matched `f_res` is the feature nearest the antenna's).

**The board puts the series part ON the port plane.** The feed strip
starts at `port_at` and runs to the ground edge; the series 0402 sits
across that plane (antenna pad over the strip's first 0.6 mm, source pad
0.4 mm behind it on net `RF_IN`), the shunt 0402 beside the strip on a
ground via — just above the plane for `shunt_at_antenna` (R > 50 Ω, B's
side), beside the series part's source pad for `shunt_at_source` (R < 50 Ω,
C/D's side). In the gate's one-port solve everything behind the plane is
isolated from the measured structure by the series part's own gap, so the
gate measures the same reference plane the cascade assumes and no exporter
change was needed: the raw board figure IS the bare board's figure.

**Which figure PASS means is the brief's call.** The gate grades the
matched port on a matched board and keeps `bare` beside it; the eval
scenario says whether that counts (`lumped_match_allowed`), recorded, not
assumed.

## 3. Brief B, measured

Round-2 geometry (`antenna_ifa_wifi5`, run `20261102_095203Z`): f0 5.5 GHz,
band 5.15–5.85 GHz at −10 dB, εr 4.4, h 1.0 mm, tan δ 0.02, σ 5.8e7,
height 4 mm, trace 1.0 mm, feed_frac 0.25, 30 × 50 mm, `tune_tap=True`,
`max_iter=6`, polish on the verdict mesh. One `openems_synthesize_ifa` call
with `verify_match=True, emit_match=True`, then `openems_antenna_gate` on
the emitted board; both under `/tmp/silkroute-openems.lock`, outside the
nightly solver job (box load 16–19 throughout).

### 3.1 The tune reproduced round 2 to the digit

8 solves (5 coarse + 2 polish + the verify), 1181 s wall. `best` = polish
iter 6: arm 7.6408 mm, dip 5.214 GHz (−5.2 %), **−8.15 dB at f0, 0 %
covered**, worst −7.34 dB at 5.83 GHz; `Z(f0) = 114.3 + j1.3 Ω`, at the dip
R 102.1 Ω, X +15.9 Ω. `stop_reason`: the tap law broke (ff 0.25 → 0.2146
predicted 50 Ω, read 4.26 Ω — the 5 Ω stub mode, SR-2321). `residual`:
`R+X` (R outside the 26–96 Ω window at the dip, X 15.9 > 10 Ω — the height
hint says 4.64 mm or 1.82 pF would zero X; neither moves R).

### 3.2 Arithmetic, verified, and the gate

| | s11 at f0 | covered | worst in band | Z at f0 |
|---|---|---|---|---|
| bare (tuner polish sweep) | −8.15 dB | 0.0 % | −7.34 dB at 5.830 GHz | 114.3 + j1.3 Ω |
| **L match, arithmetic** — 0.51 pF series + 3 nH shunt (highpass, shunt across the antenna) | **−40.14 dB** | **100 %** | **−12.45 dB** at 5.830 GHz | 51.0 + j0.1 Ω |
| L match, alternative — 1.6 nH series + 0.3 pF shunt (lowpass) | −32.93 dB | 100 % | −11.84 dB | — |
| verified (re-solve on the verdict mesh, same rig) | −40.14 dB | 100 % | −12.45 dB | gap **0.00 dB** |
| **gate on the emitted board, bare port** (REFUSED) | −9.37 dB | 35.7 % (5.150–5.400 GHz) | −8.06 dB at 5.8465 GHz | 99.0 + j13.5 Ω |
| **gate on the emitted board, behind the match** (**PASSED**, `match: "lumped"`) | **−21.38 dB** | **100 %** | **−13.71 dB** at 5.1535 GHz | 45.2 − j6.6 Ω |

Both candidates are buildable E24 0402 values; the pick is the one covering
more of the band then the shallower worst point (the highpass section
wins by 0.6 dB at the top edge; it also blocks DC). Loaded Q 1.13
(√(114/50 − 1)); the network's own −10 dB fractional bandwidth on a
constant load is 1.40 (highpass) / 0.86 (lowpass) — wide against the
brief's 12.7 %, which is why two parts cover the whole band here: B's
antenna was never narrow, it was mis-terminated.

**The verify solve was a tautology, and the code now says so.** `best` was
a polish solve on the verdict mesh (gate mesher, 0.30 mm cell, 1,646,892
cells); the verify re-solve of the same geometry on the same rig returned
the same cell count and the same sweep to the bit — gap 0.00 dB, which is
the engine's determinism, not a measurement. `verify_lumped_match` now
re-grades a polished `best` instead of re-solving it (`solve_reused:
true`, the note names the gate as the independent check) and spends the
solve only when `best` is a coarse-rig solve. The independent check is
the last two rows: the SR-767 gate's own export of the emitted board file,
different exporter, port placed from the board, the match read back from
the footprints.

The gate (578 s, 0.30 mm cell, 3,156,660 cells, decayed, 4 / 4 static
rules pass with the two parts on the board) read the board's network off
the `Antenna_Match_Of` footprints (`C1 0.51pF` series, `L1 3nH` shunt) and
**passed it behind the match: in-band |S11| ≤ −13.71 dB across all of
5.15–5.85 GHz, dip −34.45 dB at 5.620 GHz, R 50.8 Ω at the dip**. The same
solve's bare port is round 2's refusal to the decimal: 35.7 % covered
(round 2: 32.4 %), −9.37 dB at f0 (−9.29), worst −8.06 dB at 5.8465 GHz
(−8.10 at 5.8465). The sidecar records both, `passed_on: "lumped"`.

Where the arithmetic and the independent solve disagree is instructive. The
tuner's polished sweep reads `Z(f0) = 114 + j1 Ω`; the gate's export of the
same copper reads `99 + j13.5 Ω` — the residual SR-2206 rig/exporter
disagreement (1.2 dB on the bare |S11| at f0, −8.15 vs −9.37). An L network
designed for the first point and applied to the second lands at 45 − j7 Ω
instead of 51 + j0: still −21 dB, still covered, but the −40 dB notch the
arithmetic promised at f0 is not a number a different rig can reproduce,
because a notch's depth in dB is the logarithm of a small difference. The
figures that transfer are the ones the brief asks for — coverage (100 % on
both) and the worst in-band point (−12.45 arithmetic vs −13.71 gate, the
gate 1.3 dB *better*) — and the design note's advice to a reader is to
read `matched.worst_db` and `covered_frac`, not `s11_at_f0_db`, when the
match is deep.

### 3.3 Reading against the bars

* **B covered_frac ≥ 0.9 with the verified L match** — **MET.** 100 % covered at −10 dB behind the 0.51 pF / 3 nH L match on the verified figure (the same-rig re-solve) and, independently, on the SR-767 gate's solve of the emitted board carrying the parts (in-band max −13.71 dB). The band was never the limit on B; the termination was.
* **Tuner-arithmetic vs verified-solve agreement within 1 dB at f0** —
  the same-rig re-solve agrees to 0.00 dB (deterministic); against the
  independent gate solve of the emitted board the gap at f0 is
  18.8 dB on the matched figure (−40.1 vs −21.4), which is a notch-depth artefact of a 1.2 dB / 15 Ω bare-port disagreement between the tuner's export and the gate's (§3.2); on the worst in-band point the two agree to 1.3 dB and on coverage exactly. **Read the bar as met on the figures that carry across rigs and NOT met as literally written at f0**: a deep match's dB at f0 is not a stable observable, and the bar should be restated on `worst_db` for round 3.
* Round 3 of the scorecard (SR-2201) runs after this lands with
  `tune_height=True`; B's row should now be read with `emit_match=True`,
  and the brief's `lumped_match_allowed` is `true`.

## 4. What this leaves open

* **C and D were not measured** (the solver budget went to B's two
  solves; C's gate is ~80 min at 1.94 GHz). The arithmetic for them runs
  on any result with a `band_trace`; C's residual (R low at the band
  edge) is the `shunt_at_source` orientation the emitter covers.
* Ideal elements. Vendor S2P / ESR / SRL is the follow-up the issue
  names; at 5.5 GHz a 3 nH 0402 inductor's SRF (~6–10 GHz for a wirewound
  LQW) is close enough that the real part will shift the match.
* The feed below the port is still the integrator's: the emitted board
  has no connector, and the series part's source pad is the only copper
  behind the plane.
* `openems_synthesize_ifa` has no post-hoc "apply the match to the board I
  already have" path — `emit_match=True` must be set on the call. A
  cheap re-emit from the `.ifa_result.json` sidecar is the obvious next
  tool.
