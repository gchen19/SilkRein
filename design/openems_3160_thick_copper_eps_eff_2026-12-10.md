# SR-3160 — a microstrip solved with real copper thickness, and what it says about `microstrip_eps_eff`

2026-12-10. Decision on the issue (George, 12-10): give one FDTD rig real
copper thickness to confirm, then switch `microstrip_eps_eff` to the
Hammerstad-Jensen-implied form. This note is the confirmation, and the census
of what the switch moved.

## Why a solve was needed

`microstrip_eps_eff` was the thin-conductor Hammerstad form,
`(er+1)/2 + (er-1)/2 (1 + 12 h/w)^-0.5`, with `thickness_mm` inert. Against
the repo's 2-D finite-difference oracle (`tests/_fd_line_oracle.py`) with
35 um copper it reads 0.8 % high on a 1.53 mm core and 13.5 % high on a
100 ohm line over 0.0994 mm of prepreg, while the permittivity the
Hammerstad-Jensen Z0 model implies (`line_models.microstrip_eps_eff_hj`, the
readers' figure since SR-3164) is within 0.7 %.

Two things stood against simply switching:

* Every openEMS coupon that had been compared with the function drew its
  copper as a zero-thickness sheet, and on those the thin form is right
  (`examples/phase_7c_openems/fdtd_result.json`: FDTD 3.3241, thin form
  3.2911). So no full-wave result in the repo said which form a real trace
  follows; the 2-D oracle was the only witness.
* An earlier thickness term had been shipped and reverted. SR-302/SR-375 added a
  t/h-gated bump that RAISED eps_eff by 15 % at t/h 0.35; SR-476 reverted it
  after `design/openems_378_coreres_sweep_2026-07-24.md` showed the coupon it
  was fitted to converges from 3.93 at 0.5 cell per core gap to 3.33, the
  thin-conductor value, at 2 or more. It was a coarse mesh reading high.

The trap to stay out of is therefore specific: a thickness effect read off a
mesh that does not resolve the cross-section. Three things in the rig answer
it. The mesh is keyed on the copper (the cell at the trace corners is `t / N`
in y and z, every copper face is a mesh line, cells grow by at most 1.3x); the
sheet control is solved on the identical mesh, lines through the copper
included, so "thick minus sheet" is one mesh's answer to one question; and the
ladder runs N = 2 .. 10 so the direction and size of the mesh error are on the
page.

## The rig

`kicad_mcp/tests/_thick_microstrip_rig_3160.py`. One PEC microstrip over a PEC
ground (z-min boundary), PML_8 on the two ends, MUR 2 mm (20 h) beside and
above. The cross-section is the issue's 0.0994 mm / 50 ohm row: w 0.175 mm,
h 0.0994 mm, eps_r 4.1, t 0.035 mm (t/h 0.35). The copper is a 3-D PEC box
h .. h + t, or for the control the sheet the MSL ports lay at z = h. Line
16 mm, 0.05 mm cells along it, Gaussian to 20 GHz, end criterion -50 dB.

eps_eff is read inside one solve from five voltage probes (ground to the
copper's underside) 3 mm apart: for three equidistant points on a uniform
line `V[k-1] + V[k+1] = 2 cos(beta d) V[k]` whatever the reflected wave is, so
neither the ports nor the PML's residual reflection is in it. The figure is
the mean over 5-15 GHz (it rises 0.004 across that band: dispersion on a
0.1 mm substrate is small, and the 5 GHz end is the one nearest the static
models).

## The pass rule, posted on the issue before the first solve

Confirmed if, at the finest rung, `|FDTD_thick - HJ_thick|` is less than a
third of `|FDTD_thick - thin|`, and `|FDTD_thick - thin| - |FDTD_thick -
HJ_thick|` is more than twice the spread of the two finest thick rungs.

## Result

References for this cross-section:

| | eps_eff |
|---|---|
| thin-strip form (what the function was) | 3.1044 |
| Hammerstad-Jensen, t = 0 | 3.1056 |
| 2-D oracle, sheet (0.1 um) | 3.1012 |
| Hammerstad-Jensen, 35 um (what the function is now) | 2.9259 |
| 2-D oracle, 35 um | 2.9391 |

The ladder (one solve at a time, 4 threads, 2026-12-10):

| N (cells in t) | corner cell, um | cells | across w / under trace | FDTD thick | FDTD sheet | thick - sheet | wall s (thick / sheet) |
|---|---|---|---|---|---|---|---|
| 2 | 17.50 | 382,720 | 8 / 5 | 2.9800 | 3.1309 | -0.1509 | 35 / 21 |
| 3 | 11.67 | 499,200 | 10 / 6 | 2.9668 | 3.1252 | -0.1583 | 62 / 57 |
| 4 | 8.75 | 573,440 | 12 / 6 | 2.9628 | 3.1250 | -0.1622 | 62 / 58 |
| 5 | 7.00 | 609,280 | 12 / 7 | 2.9582 | 3.1225 | -0.1643 | 63 / 69 |
| 6 | 5.83 | 710,400 | 14 / 8 | 2.9543 | 3.1204 | -0.1661 | 113 / 102 |
| 7 | 5.00 | 773,760 | 14 / 8 | 2.9532 | 3.1205 | -0.1673 | 121 / 130 |
| 8 | 4.38 | 819,200 | 16 / 8 | 2.9524 | 3.1207 | -0.1683 | 162 / 155 |
| 10 | 3.50 | 957,440 | 18 / 9 | 2.9496 | 3.1192 | -0.1696 | 288 / 208 |

Against the rule, at N = 10:

* `|FDTD_thick - HJ_thick|` = 0.0237 (0.8 %); `|FDTD_thick - thin|` = 0.1548
  (5.0 %). 0.0237 < 0.1548 / 3. **Met.**
* The margin, 0.1311, against twice the spread of the two finest rungs
  (2 x 0.0028 = 0.0056; the whole N = 3 .. 10 range is 0.0172). **Met.**

**Confirmed.** What else the table shows:

* The mesh error has the sign SR-476 found, and it works against the result:
  a coarse mesh reads HIGH, so refining moves the thick-copper reading further
  below the thin form every rung. Nothing about the confirmation depends on
  the mesh being fine; a coarser one would only have understated it.
* The readings are first-order in the corner cell. A straight line through
  N >= 3 extrapolates the thick reading to 2.9425 at a zero cell (residual
  0.0014): 0.1 % from the 2-D oracle's 2.9391, 0.6 % above the
  Hammerstad-Jensen form. The sheet extrapolates to 3.1167, 0.4-0.5 % above
  the zero-thickness forms.
* The sheet control lands on the thin form (+0.5 % at N = 10), as every sheet
  coupon in the repo has. The thin form was never wrong about a sheet.
* Thick minus sheet on one mesh is -0.170 at N = 10 and still growing slowly
  (about -0.174 extrapolated); the 2-D oracle's difference is -0.162 and
  Hammerstad-Jensen's -0.180. The full-wave answer sits between them. That
  figure is the cleanest one here: the box size, the frequency and most of
  the mesh error are common to both solves.

Cross-checks, all at N = 5:

| check | thick | sheet |
|---|---|---|
| base (in-solve probes, 16 mm line) | 2.9582 | 3.1225 |
| two-length: S21 phase between the port planes, 16 mm vs 24 mm lines | 2.9555 | 3.1221 |
| in-solve probes on the 24 mm line | 2.9575 | 3.1220 |
| 0.025 mm cells along the line | 2.9579 | - |
| 4 mm of air beside and above (was 2 mm) | 2.9534 | 3.1189 |

The two-length method agrees with the in-solve reading to 0.09 %. Doubling
the air box lowers both coppers by 0.004 (0.15 %) and leaves their difference
at -0.1655 (-0.1643 with 2 mm).

The record is `design/data/openems_thick_copper_eps_eff_3160.json`;
`tests/test_eps_eff_thick_copper_3160.py` holds the rule and the cross-checks
to it in the fast tier, and re-solves the N = 3 rung under `-m openems`.

What this does not show: one cross-section was solved (t/h 0.35, w/h 1.76,
eps_r 4.1). The claim for the rest of the range rests on the 2-D oracle, which
this solve agrees with to 0.1 % where they meet. Copper is PEC and
rectangular: no etch taper, no roughness, no solder mask.

## The switch

`microstrip_eps_eff(w, h, eps_r, thickness_mm=0.0)` is now
`line_models.microstrip_eps_eff_hj(w, h, thickness_mm, eps_r)`. With no
thickness it is Hammerstad-Jensen's zero-thickness permittivity, which is the
old thin form to within 1.4 % for w/h >= 0.2 (0.7 % for w/h >= 1, 3.4 % at
w/h 0.03).

Callers:

| caller | before | now |
|---|---|---|
| `distributed_elements._line` (every transformer section, stub, feed and through line) | thin form | with the stackup's `copper_mm` |
| `distributed_elements._open_end_correction_mm` (Hammerstad's open-end ΔL) | thin form | with `copper_mm` (ΔL +0.1 .. +1.0 %) |
| `length_match._fallback_eps_eff` (delay of a trace whose impedance was refused) | thin form | with the layer's copper |
| `run_microstrip.simulate_microstrip` (`analytic.eps_eff`, `eps_eff_deviation_pct`, `within_5pct`, the closed-form loss rows) | thin form | `thickness_mm=0.0`, stated: this rig draws a sheet |
| `examples/phase_7c_openems/make_microstrip.py`, `make_coupled_lines.py`, `make_return_path.py` | thin form | `thickness_mm=0.0`, stated: the known answers of the sheet coupon |

Not callers, unchanged: `analyze_impedance` / `analyze_length_match` (on the
thick form since SR-3164), the coupled sections of the bandpass (the pair
model's mode permittivities, with thickness, since SR-3119), the patch-antenna
design formula in `openems/farfield.py` (its own inline thin form, w >> h).

### Emitted copper (tracked fixtures and three catalog-like stackups, 35 um)

| structure | figure | before | now | change |
|---|---|---|---|---|
| `stub_notch.kicad_pcb` (0.2 mm, er 4.4, 2.5 GHz) | line eps_eff | 3.3084 | 3.1821 | -3.8 % |
| | stub copper | 16.4049 mm | 16.7285 mm | +1.97 % |
| | through line | 32.964 mm | 33.612 mm | +1.97 % |
| | open-end ΔL | 0.0771 mm | 0.0776 mm | +0.6 % |
| `edge_coupled_bandpass.kicad_pcb` (1.53 mm, er 4.5, 2.4 GHz) | each feed | 9.733 mm | 9.773 mm | +0.41 % |
| | end sections | 16.9658 mm | 16.9648 mm | -1.0 um |
| | middle sections | 16.5692 mm | 16.5684 mm | -0.8 um |
| | board length | 98.424 mm | 98.500 mm | +0.076 mm |
| | copper area | 389.9938 mm2 | 390.2029 mm2 | +0.05 % |
| 50 -> 100 ohm λ/4 transformer, 2.4 GHz, 1.53 mm er 4.5 | section | 17.386 mm | 17.502 mm | +0.67 % |
| same, 0.2104 mm er 4.4 | section | 17.621 mm | 18.131 mm | +2.90 % |
| same, 0.0994 mm er 4.1 | section | 18.207 mm | 19.029 mm | +4.51 % |
| 50 ohm open-stub notch, 2.4 GHz, 1.53 mm | stub | 16.368 mm | 16.435 mm | +0.41 % |
| same, 0.2104 mm | stub | 17.085 mm | 17.410 mm | +1.90 % |
| same, 0.0994 mm | stub | 17.686 mm | 18.219 mm | +3.01 % |
| single-stub match (25 - j30 ohm), 0.0994 mm | distance / stub | 13.105 / 9.384 mm | 13.499 / 9.667 mm | +3.0 % |

### Stored numbers that moved

| file | what | before | now |
|---|---|---|---|
| `examples/phase_7c_openems/stub_notch.kicad_pcb` | re-emitted (table above) | | |
| `expected_stub_notch.json` | `synthesized.*`: eps_eff, quarter_wave_mm, length_mm, open_end_correction_mm; ports; board size | 3.3084 / 16.482 / 16.4049 / 0.0771 | 3.1821 / 16.8061 / 16.7285 / 0.0776 |
| | `analytic_verification.notch_depth_db` (the depth of an ideal null on a 1201-point grid) | 98.2 | 92.6 |
| | `measured` (re-solved, below) | | |
| `examples/phase_7c_openems/edge_coupled_bandpass.kicad_pcb` | re-emitted (table above) | | |
| `expected_edge_coupled_bandpass.json` | section length_mm / open_end_correction_mm; port 2 x; board l_mm | 16.9658, 16.5692 / 0.5685, 0.5892; 92.924; 98.424 | 16.9648, 16.5684 / 0.5694, 0.5900; 93.0004; 98.5 |
| | `measured.emitted` (re-solved, below) | | |
| `expected.json` (coupon known answer, t = 0) | eps_eff / delay / S21 phase at 1 GHz | 3.2911 / 242.051 ps / -87.14 deg | 3.2900 / 242.012 ps / -87.12 deg |
| `expected_lossy.json` | eps_eff; alpha_d rows; attenuation rows | 3.2911; 2.9752 .. 29.7519 dB/m | 3.2900; 2.9743 .. 29.7429 dB/m (-0.03 %) |
| `expected_diff.json` | single-line eps_eff / delay | 3.1715 / 237.614 ps | 3.1678 / 237.476 ps (-0.12 % / -0.06 %) |
| `expected_return_path.json` | eps_eff (read by no test) | 3.2667 | 3.2646 |
| `tests/test_distributed_drc_3330.py` | bandpass plan copper area; port 2 x | 389.993802 mm2; 92.424 | 390.202852 mm2; 92.5004 |

The four coupon JSONs move because `HJ(t = 0)` is not digit-for-digit the old
thin form; nothing about the coupons changed.

### The solver gates, one by one

The board-export rig (`run_two_port`, `simulate_ports`, `rf_net_sparams`)
draws PEC copper as a 35 um slab one cell thick, not a sheet (SR-1613, SR-1822).
The MSL-port coupon rig (`simulate_microstrip`) draws a sheet. So:

| gate | rig copper | analytic side | decision |
|---|---|---|---|
| `test_openems_stub_notch.py` (fixture + three moved boxes) | slab | f0; the stub is sized with `copper_mm` | with thickness: rig and synthesis both carry the copper. Window unchanged (6 %, 15 dB) |
| `test_openems_edge_coupled_bandpass.py` | slab | f0; sections on the pair model (thickness, SR-3119), feeds and ΔL now with thickness | with thickness. Windows unchanged |
| `test_openems.py::test_microstrip_fdtd_recovers_z0`, `::test_simulate_microstrip_tool_recovers_z0` (`within_5pct`) | sheet | `microstrip_eps_eff(t = 0)` | t = 0, like for like. Window unchanged (5 %) |
| `test_openems_loss.py::test_lossy_s21_in_analytic_ballpark`, `test_openems_debye.py::test_debye_vs_constant_kappa_at_band_edge` (closed-form loss at the coupon's eps_eff) | sheet | t = 0 | t = 0, like for like. Tolerances unchanged |
| `test_openems.py::test_simulate_ports_reproduces_microstrip_through_line`, `::test_simulate_net_named_net_reproduces_through_line` (S21 phase at 1 GHz, 8 deg), `test_openems_sparams.py::test_microstrip_coupon_through_wrapper_matches_known_answer` (delay, 10 %) | slab | `expected.json`, t = 0 | left at t = 0 and reported, not moved: see below |

The last row is the one place the analytic side and the rig's copper do not
match, and it is left that way on purpose. Those three gates read the coupon's
known answer, which is shared with the sheet rig; their slab is one 0.29 mm
cell per 0.33 mm trace and one cell thick, which is the mesh class SR-378 showed
reads eps_eff high; and what they measure sits on the t = 0 figure: solved
2026-12-10 through `rf_net_sparams` (the third gate's call), the S21 delay is
243.9 ps and the phase at 1 GHz -86.81 deg, against 242.0 ps / -87.12 deg at
t = 0 and 237.2 ps / -85.4 deg with the copper. Giving them the thick figure
would still pass both windows (+2.8 % of 10 %, 1.4 deg of 8), but it would
re-base three gates on a mesh that cannot tell the two forms apart. They are a
follow-up, not part of this change.

Re-run after the switch, one at a time, 2026-12-10 (`pytest -m openems
<node>`; wall time is the whole pytest call):

| node | result | wall | reading |
|---|---|---|---|
| `tests/test_openems_stub_notch.py::test_stub_notch_fdtd_frequency` | pass | 34 s | 2.4859 GHz (-0.56 %), 42.80 dB; was 2.5354 GHz (+1.42 %), 43.00 dB |
| `...::test_stub_notch_rig_survives_a_moved_box[pour_in_0p5]` | pass | 55 s | same bin, 42.65 dB |
| `...::test_stub_notch_rig_survives_a_moved_box[outline_out_0p5]` | pass | 32 s | same bin, 42.95 dB |
| `...::test_stub_notch_rig_survives_a_moved_box[outline_out_1p0]` | pass | 33 s | same bin, 43.00 dB |
| `tests/test_openems_edge_coupled_bandpass.py::test_edge_coupled_bandpass_fdtd_passband` | pass | 199 s; 209 s | three cells across the gap (before SR-3317 merged): -2.51 %, 0.1174, 9.03 dB, 0.25 dB; was -2.52 %, 0.1174, 8.99 dB, 0.25 dB. On SR-3317's five-cell rig, after merging it (426 300 cells, unchanged): -2.52 %, 0.1176, 9.24 dB, 0.25 dB; was -2.52 %, 0.1176, 9.20 dB, 0.25 dB |
| `tests/test_openems.py::test_microstrip_fdtd_recovers_z0` | pass | 5 s | |
| `tests/test_openems.py::test_simulate_microstrip_tool_recovers_z0` | pass | 5 s | |
| `tests/test_openems.py::test_simulate_ports_reproduces_microstrip_through_line` | pass | 25 s | |
| `tests/test_openems.py::test_simulate_net_named_net_reproduces_through_line` | pass | 13 s | |
| `tests/test_openems_sparams.py::test_microstrip_coupon_through_wrapper_matches_known_answer` | pass | 35 s | 243.9 ps against 242.012 |
| `tests/test_openems_loss.py::test_lossy_s21_in_analytic_ballpark` | pass | 9 s | |
| `tests/test_openems_debye.py::test_debye_vs_constant_kappa_at_band_edge` | pass | 18 s | |
| `tests/test_eps_eff_thick_copper_3160.py::test_a_35um_copper_box_reads_the_thick_form_and_a_sheet_the_thin_one` (new) | pass | 72 s | thick 2.96685, sheet 3.12520: the record's N = 3 rung to five digits |

The stub notch is the gate that saw the switch: its stub grew 1.97 % and its
notch came down 1.98 %, from 1.42 % above the design frequency to 0.56 %
below it. On a slab one cell thick that is a consistency check, not a second
confirmation.

`MEASURED` in `make_stub_notch.py` (all four rows) and `MEASURED["emitted"]`
in `make_edge_coupled_bandpass.py` are those readings. The bandpass's
`without_open_end_correction` row was not re-solved (its sections are the
pair model's full quarter wave, which this change does not touch). No gate
window was changed.
