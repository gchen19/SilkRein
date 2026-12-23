# What a board file can say about emissions (#469)

Written 2026-12-23. A decision note. No estimator is built here.

**Tags.** [calc] computed by `emissions_estimate_469/calc.py`, output in `results.txt` beside it.
[read] read in the source named. [repo] read in, or run with, this repository. [search] a search
excerpt; the paper itself was not opened. [general] general knowledge, no source opened.

## 1. The decision

**One quantity may be shown against a limit line, and never as a pass. Three may rank two layouts.
Everything else is not attempted.**

| candidate | verdict | expected error |
|---|---|---|
| Buck input ripple into a LISN (conducted, differential mode), harmonics 1 to 7 | **absolute number**, shown as "filter attenuation needed" | -4 to +6 dB on 14 measured harmonics of 2 boards, **both at one duty cycle, 0.11** [calc]; treat as +-10 dB until our own board is measured, and never use the formula bare near one of its nulls (4.1) |
| The same, above harmonic 7 or about 5 MHz | not attempted | 17 to 26 dB too low at harmonics 9 to 12 of one of those boards, and more than 4 dB too high at harmonic 8 [calc] |
| Field radiated by a loop | **relative ranking** of two layouts of one circuit | order right on 3 placements of 1 board; the size of the change 5 to 8 dB too large [calc] |
| Hot-loop ringing | **relative ranking** of the overshoot; no frequency, no level | order right, size within 2 dB on 3 placements of 1 board [calc]; the frequency can be off by 2.5 times |
| Clock over a plane split | **relative ranking**: a list of nets, no dB | unknown; an area model gives +1 to +4 dB where papers report 20 dB and more |
| Common-mode current on a cable | **not attempted** | over 20 dB: cable length alone moves it by up to 27 dB [calc] |
| Common-mode conducted noise from the switching node | **not attempted** | 20 dB per decade of a stray capacitance nobody knows [calc] |

The issue says a figure wrong by 20 dB is worse than none. By that test every absolute *radiated*
figure fails: the cable usually decides it [general], and the cable is not in the file.

Rules for whatever is built from this:

1. No result says "pass", "compliant" or "margin". Without a measurement the best news is "not
   shown to fail".
2. A ranking prints the ratio it computed ("loop area 2.0 times"), not "6 dB quieter".
3. A missing input gives "unknown", not a default. `check_rf_coexistence` already works this way.

## 2. The limit lines

Radiated, quasi-peak, 120 kHz bandwidth, dBuV/m [read: TI SLYY142 tables 2 and 3; SLYY202 tables 2 and 3]:

| | 30-230 MHz | 230-1000 MHz |
|---|---|---|
| CISPR 32 class A, 10 m / 3 m | 40 / 50 | 47 / 57 |
| CISPR 32 class B, 10 m / 3 m | 30 / 40 | 37 / 47 |

| 47 CFR 15.109 | 30-88 MHz | 88-216 | 216-960 |
|---|---|---|---|
| class A, set at 10 m | 90 uV/m = 39.1 | 150 = 43.5 | 210 = 46.4 |
| class B, set at 3 m | 100 uV/m = 40.0 | 150 = 43.5 | 200 = 46.0 |

The FCC bands also agree with eCFR text [search]. SLYY142 gives the CISPR 3 m values as 40.5 and
47.5; that is the 10 m value plus 10.5 dB, not a second limit.

Conducted, 0.15 to 30 MHz, 50 uH / 50 ohm LISN, dBuV, quasi-peak / average [read: TI SLYY136
figure 2; the 9 kHz bandwidth is in SLYY202]. 47 CFR 15.107 is equivalent, says the same paper:

| | 0.15-0.5 MHz | 0.5-5 | 5-30 |
|---|---|---|---|
| class A | 79 / 66 | 73 / 60 | 73 / 60 |
| class B | 66 to 56 / 56 to 46 | 56 / 46 | 60 / 50 |

- **The sources disagree on class A conducted.** SLYY202 table 4 prints 76-66 / 66 / 70. An old CFR
  edition shows 73 / 60 from 0.5 MHz [search], as SLYY136 does. Read the standard before coding it.
- **These conducted limits are for the AC mains port.** A board fed from 12 V DC is measured
  through its adapter [general]. For such a board the line is a design target, not a rule. Automotive boards
  use CISPR 25, which is not covered here.
- Above 1 GHz there are other limits. They start to matter when the highest internal frequency is over
  108 MHz [read: SLYY142 table 6]. Not covered here.
- The standards themselves were not opened. The accepted uncertainty of a compliant radiated
  measurement is 6.3 dB [search: CISPR 16-4-2 table 1], so a chamber reading cannot check
  an estimate much closer than that.

## 3. What the repository computes today

All paths are below `packages/`. Each was opened [repo].

| quantity | function | note |
|---|---|---|
| return-plane coverage, slot crossings | `analyze_reference_plane_continuity`, `find_reference_plane_crossings` in `silkrein-analysis/.../analysis/pdn_reference_plane.py` | board file only; severity calibrated on one coupon, in ps of delay |
| hot-loop area and inductance | `grade_recipe_compliance` in `silkrein-layout/.../recipes/grader.py` | needs the circuit and a recipe for the part, not only a board; pad centres, no routing |
| loop inductance, closed form | `mounting_loop_inductance` in `silkrein-analysis/.../analysis/ac_pdn.py` | its docstring says proxy; default width 0.3 mm |
| overshoot budget | `score_datasheet_intent` in `silkrein-layout/.../recipes/datasheet_intent.py` | needs VIN and edge time from the recipe, and a loop current |
| switching-node size | `_grade_node_min` in `silkrein-layout/.../recipes/considerations_grader.py` | a span in mm, not a copper area |
| harmonic levels | `trapezoid_harmonic` in `silkrein-analysis/.../analysis/rf_system.py` | amplitude, duty, edge and clock are inputs |
| driver edge and impedance | `driver_numbers` in `silkrein-analysis/.../analysis/ibis_derive.py` | needs the vendor's IBIS file |
| stackup | `resolve_board_stackup` in `silkrein-core/.../analysis/board_stackup.py` | says when it is assumed |
| far field of a board | `simulate_ports(farfield_hz=...)` in `silkrein-em/.../openems/run_ports.py`, `board_farfield.py` | antenna gain and efficiency; no cable |
| antenna ballpark | `antenna_estimate` in `silkrein-em/.../openems/antenna_estimate.py` | resonance and match only; refuses to judge a class with no bench |

**Run on `solar_charger`** [calc]: the plane checks work from the file alone. The crossing check
reports 450 crossings on 54 of 88 nets and calls 435 of them "high", so its severity does not
rank. No net of 109 is named like a clock.

**Never in a board file:** clock frequencies and which clocks firmware gates, edge times, load
current, bias loss of capacitors, FET capacitance, cables, enclosure, how it is grounded.

**The field solver is not a way round this.** It needs a quarter wave of air on each side: 749 mm at
100 MHz, 75 mm at 1 GHz [calc, `min_air_margin_mm`]. It is a fair judge of two bare layouts at the
upper end of the band. It knows nothing of the cable.

## 4. The candidates

### 4.1 Input ripple into a LISN: an absolute number, to harmonic 7

`V_n = I_out * |sin(n*pi*D)| / (pi^2 * n^2 * fs * C_in)`. The first-harmonic form is TI's
[read: SNVA489C equation 3]; the higher harmonics are the same Fourier series.

TI prints the conducted scan of two unfiltered evaluation boards (figures 8 and 11). Read off
the figures and compared [calc], formula minus measured in dB:

| harmonic | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| LMZ23605, 800 kHz | -2.1 | +0.5 | +5.7 | -4.3 | -4.1 | -1.1 | +0.7 | | | | | |
| LMZ14202, 370 kHz | +0.1 | -3.9 | -0.2 | -0.4 | +1.0 | +2.3 | +4.5 | over +4 | -25.7 | -16.9 | -18.6 | -17.3 |

The first board was read to harmonic 7 only. The second shows no peak at harmonic 8: the formula
says 47.2 dBuV and the trace stays under 43. It shows one of 49.5 dBuV at harmonic 9, where the
formula says 23.8.

**The formula has nulls, and a real converter does not sit on them.** `|sin(n*pi*D)|` is zero where
`n*D` is a whole number. Losses raise the duty above VOUT/VIN and move the null. Both boards convert
30 V to 3.3 V, so D is 0.11, the first null is at harmonic 9, and **harmonics 1 to 7 never met one: the
-4 to +6 dB was checked at one duty cycle only.** The second board shows the shift itself. Its null is
at harmonic 8, which is a duty of 0.125, 1.14 times VOUT/VIN. Other ratios meet a null early [calc]:

- 2:1 buck, 2 A, 500 kHz, 20 uF: harmonic 2 is zero at D = 0.50, 50.1 dBuV at 0.51, 56.1 at 0.52. The
  class B average limit there is 46. The bare formula says "no emission" for a board 10 dB over the line.
- 5 V to 3.3 V: 8 % more duty moves harmonic 3 by 16.5 dB.

So an estimator must take **the highest value over a range of duty**, from VOUT/VIN to 1.15 times
it, widened by any input-voltage range. On the 14 harmonics above this moves the error only from
-4.3 .. +5.7 to -4.1 .. +6.4 dB; for the 2:1 buck it gives 67 dBuV instead of nothing [calc]. The
1.15 rests on one board and on [general] buck efficiency.

**The agreement is partly luck.** The formula leaves out the LISN split and the peak-to-RMS step,
together -9 dB. It also uses the printed capacitance, and a class-II ceramic at 30 V may lose half
to two thirds of it [general], +6 to +9.5 dB. The two cancel. A tool that "corrects" only one will be
worse.

A 3D field solver with SPICE, on another converter, reported under 5 dB to 3 MHz and under 12 dB to
400 MHz [search: Riener et al., Electronics 2022]. A closed form cannot claim more than that.

- **Checked at D = 0.11 only.** No board near D = 0.5 has been compared.
- From the files: `C_in` and its voltage rating. From the spec: VIN, VOUT, load, switching frequency.
- Not available: bias loss, unless the part's curve is given; the filter's own parasitics.
- Can it mislead? Yes, if read as the whole conducted result. It has no common mode and no ringing,
  so a low number proves nothing. Hence "at least N dB of attenuation is needed", and never a pass.

### 4.2 Radiation of a loop: rank two layouts, no field strength

`E = 1.317e-14 * f^2 * A * I / r` in free space; twice that, 2.63e-14, with a perfect ground
reflection [calc; the doubled form is in TI SNVA638A equation 1, which cites Ott].

Validity [calc]: at 30 MHz and 3 m the near field adds 1.1 dB. With a uniform current the formula
reads 1 dB high at a perimeter of 0.95 wavelengths; a real loop's current stops being uniform well
before that, so keep to a tenth of a wavelength [general]. The geometry is not the problem. These are:

- **Which current.** TI's example (12 mm2, 2 A, 10 ns, 3 m) puts the whole 1.05 A at 35 MHz: 42.6
  dBuV/m, over class B. The 35th harmonic of the same waveform is 19 mA: 7.9 dBuV/m (its envelope is
  23 mA: 9.6 dBuV/m). Two reasonable readings of one loop differ by **33 to 35 dB**.
- **What a plane does.** For a 3 x 4 mm loop 0.25 mm above a plane at 200 MHz, ideal image theory
  gives -60 dB and TI's perimeter model -4.7 dB. TI's board improved by 4 dB when two planes were
  added.
- **The measured slope is far smaller.** TI moved one input capacitor to three places:

| loop area | formula | measured emission | switch-node spike |
|---|---|---|---|
| 6 to 12 mm2 | +6.0 dB | +0.5 dB | +4.5 dB |
| 6 to 18 mm2 | +9.5 dB | +1.6 dB | +7.7 dB |

The order is right. The size is not. These peaks sit near 32 dBuV/m, and the report's own noise-floor
plot has spikes of about 30, so part of this is the room. That data cannot calibrate a slope, and
nothing better was found with a board attached.

- From the files: pad positions, stackup, so area and height. Not available: edge time, load current.
- Can it mislead? As dBuV/m, badly, in both directions. As "layout B has 2.0 times the hot-loop
  area of A", no.

### 4.3 Ringing: rank the overshoot

`f = 1 / (2*pi*sqrt(L*C_oss))`. The spike column above follows the area to within 2 dB, on one board.

The frequency looks easy, but the closed-form inductance decides it. For a 3 mm run 0.2 mm above a
plane, a width of 0.3 mm gives 2.55 nH and 2 mm gives 0.42 nH: 257 or 637 MHz with an assumed
150 pF [calc]. That is a different part of the limit table. The spike's level also needs damping and
gate drive, which no file gives. A full-wave model did reach 2.19 nH against 2.0 nH measured [search:
Missouri S&T thesis on buck layout], so the input can be improved, at the cost of a solve.

- Can it mislead? The ranking, only when edge or part changes too, so refuse the comparison then.

### 4.4 A clock over a plane split: a list, no dB

Worked case [calc]: 50 MHz, 3.3 V, 1 ns, 100 mm of trace 0.2 mm above its plane. Not knowing the load
moves the fundamental current by 11.5 dB. Treated as a loop with its image, harmonic 3 comes out at
36 to 38 dBuV/m at 3 m, against 40: too close to call with errors of this size. That loop is 0.2 m
round, 0.10 wavelengths at 150 MHz, so harmonic 3 is the last one inside the rule of 4.2. Harmonic 5
would read 41 to 44 against 47, but at 0.17 wavelengths it is outside the rule and is no evidence.

Now cut a slot with a 10 mm detour. Extra loop area adds 1.0 dB for a 0.5 mm slot, 3.5 dB for 2 mm.
Published studies report about 20 dB and more [search: "Effects of gapped groundplanes and guard
traces on radiated EMI", IEEE EMC 1997, for a 20 cm gap; "Effects on signal integrity and radiated
emission by split reference plane"]. The area model misses the mechanism: the voltage across the slot
drives the two halves of the board, and the cables on them, against each other [general].

Our own slot study does not fill the gap. It saw 0.04 dB of extra insertion loss at 2 GHz
(`openems_return_path_2026-07-13.md`), so S21 is blind to what matters below 1 GHz.

- From the files: which nets cross, slot width, detour. Not available: which nets toggle, how fast,
  and whether firmware gates the clock (off half the time is 6 dB on an average detector, 0 dB on peak).
- Can it mislead? As a number, yes. As a list, only if it is long: 435 "high" findings hide the one.

### 4.5 Common-mode current on a cable: not attempted

Two forms: `E = mu0 * f * L * I / r` for a cable under 0.16 wavelengths, `E = 60 * I / r` at resonance.
The current that meets class B [calc]:

| | 3 m, 40 dBuV/m | 10 m, 30 dBuV/m |
|---|---|---|
| 1 m cable at 30 MHz, short-wire form | 8.0 uA | 8.4 uA |
| at resonance, free space | 5.0 uA | 5.3 uA |
| at resonance, full ground reflection | 2.5 uA | 2.6 uA |

**The budget is too lenient for a longer cable.** `60 * I / r` is for a half-wave wire. A longer
cable radiates more for the same largest current. With a 0.1 m board and a cable of 0.5, 1, 1.5 and
2 m, the solved field exceeds the formula by at most 0.1, 2.2, 3.7 and 4.8 dB between 30 and 300 MHz
[calc]. So for 2 m of cable the free-space 5.0 uA becomes 3.3 uA below 230 MHz, and the 11.2 uA that
goes with the 47 dBuV/m limit above 230 MHz becomes 6.4 uA. Halve both for a full ground reflection.
Cables over 2 m were not solved. The current is the largest anywhere on the cable; a clamp at one
place can read less.

With that correction it is worth printing as **a budget for a current clamp on the bench**. It is a
property of the limit, not of the board. Predicting the current is another matter:

- **A tiny source is enough.** A 0.1 m board driving its cable with 0.68 mV reaches class B at 3 m, at
  210 MHz [calc, thin-wire moment method]. A 10 mA return current makes that across 52 pH of plane.
  No tool here has been shown to resolve 52 pH.
- **The cable is unknown.** The same 1 mV into 0.5, 1, 1.5 and 2 m of cable differs by 13 dB at a
  typical frequency and 27 dB at the worst [calc].
- **Even a measured current is a rough predictor.** Radiated level from a clamp reading was within
  about 10 dB, with 20 dB at one frequency [search: Schneider, "Pre-Compliance Test Method for
  Radiated Emissions", Stuttgart, 2012].

A worst-case *bound* is a real alternative. The Clemson calculators assume the worst cable. Their
closed form agrees with full-wave results within a few dB, and was called an effective upper bound
on measured boards [search: Deng, Hubing and Beetner 2008; Fu and Hubing 2007]. We leave it out for
now: with a budget of 0.68 mV it would probably flag nearly every board. Look again once section 5 has data.

### 4.6 Common mode from the switching node: not attempted

`V = 25 ohm * 2*pi*f * C_stray * V_n`. For 12 V at 1 MHz, harmonic 5 is 17.8, 37.8 or 57.8 dBuV with
0.01, 0.1 or 1 pF [calc]; the class B average limit there is 46. A 100 mm2 node has 0.018 pF to a
wall 50 mm away, 0.18 pF at 5 mm, and less over a ground plane. The wall is the enclosure, and it is
not in the file. TI doubled the node's length on a board with planes and saw less than 1 dB of change
[read: SNVA638A section 4]. Keep the existing node-span check as a layout rule.

## 5. The measurement that would calibrate this

**Build** one circuit, a 12 V to 3.3 V, 2 A buck plus a 50 MHz clock on a 100 mm trace, in four
layouts from this repository. Change one thing each time and keep the parts from one reel:

- A: input capacitor at the pins, solid plane. B: capacitor moved so the hot-loop area is 3 times A's.
- C: as A, with a 10 mm slot under the clock trace. D: as A, on 2 layers.

**Measure**, cheapest first:

1. Input capacitance at the working voltage, on an LCR meter.
2. Conducted, 150 kHz to 30 MHz, two LISNs, both lines at once, split into sum and difference.
   Battery supply, no filter.
3. Switch-node spike and ring frequency; 1 GHz scope, spring ground on the probe.
4. Cable current, 30 to 300 MHz, clamp 50 mm from the board, with 0.5, 1 and 2 m of cable.
5. Peak scan at 3 m in a chamber, 1 m cable, clock on and off. Keep only points 10 dB above ambient.

**Repeat** each set-up three times from a full teardown. That spread is the floor for any claim.

**Record** one CSV row per point: board, set-up, repeat, quantity, frequency, detector, bandwidth,
level, ambient level. Commit it with the KiCad projects.

**What it would change.** 4.1 loses its +-10 dB when three boards from two vendors stay within 6 dB.
A ranking is confirmed when its sign is right for every pair whose measured difference beats the
teardown spread. 4.4 may get a number only when A against C is measured with the cable attached.

## 6. First child issue

**"Buck input ripple against a conducted limit: how much filter attenuation is needed."** First because
it is the only absolute figure with public measurements to test against, and it answers a question a
designer has at schematic time.

Input: VIN (a range), VOUT, load, switching frequency, the input capacitors, class A or B, detector.
Output: one row per harmonic with level (the highest over the duty range of 4.1), limit and
attenuation needed, plus a `not_covered` list (common mode, ringing, all radiated).

Acceptance test:

1. Harmonics 1 to 7 of both TI boards come out within 7 dB of the readings in `calc.py`.
2. Harmonic 8 and above, and anything over 6 MHz, are returned as `not_estimated`, with no level.
3. No result, for any input, contains a pass. A level under the limit by less than 10 dB reads
   `undecided`; further under reads `not_shown_to_fail`.
   **A null is not a pass:** 5 V to 2.5 V, 2 A, 500 kHz, 20 uF must return harmonic 2 at 56 dBuV or
   more and an attenuation of 10 dB or more against class B average, never `not_shown_to_fail`. 5 V
   to 3.3 V does the same for harmonic 3 at 59 dBuV or more. The result says the error figure was
   checked at D = 0.11 only.
4. A missing load, frequency or capacitance gives `unknown` and names the input.
5. A capacitor given with its bias curve changes the reported *range*, not silently the level (4.1).
6. A DC-fed board says that the limit is a target, not a rule for that port.

Second child, after that: a two-layout table (hot-loop area and inductance, node span, crossings of
nets the user names as clocks), ratios only, refused when the two circuits differ. It should first
make the crossing severity rank, since today 435 of 450 are "high".

## 7. Sources opened

Texas Instruments: SNVA638A (AN-2155, layout and EMI, 8 boards measured), SNVA489C (AN-2162, conducted
EMI, 2 boards), SLYY142 and SLYY136 (radiated and conducted limits), SLYY202 (CISPR 32 tables), all at
`https://www.ti.com/lit/pdf/<number>`. Only numbers are taken from them. The papers tagged [search] are
on hosts this session could not reach: open them before building on them.
