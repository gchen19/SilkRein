# Antennas in products: what to build, what to borrow, and how fast each tier is (#612)

Written 2026-12-22. It answers four briefs: a u.FL antenna and its pi match, a
tuned copper trace, a flex antenna, and a structured antenna like a phone's. It
also covers the enclosure with the electronics running, and a ceramic antenna
beside a Bluetooth chip. Tags: **[run]** measured here, **[read]** read in code
or package metadata, **[web]** a search excerpt, not read in full (vendor sites
were outside the session's network).

## 1. How product teams do it

| stage | usual practice | tools | here |
|---|---|---|---|
| space claim | keepout, ground size, where on the board | vendor app notes; Kyocera AVX Antenna Integrator Studio, Ignion (free, web, no API) [web] | `find_antennas`, `antenna_estimate`, `plan_rf_frontend` |
| simulate with the real product around it | antenna alone, then board, then housing, battery, display, hand, each step compared with the last [web] | HFSS, CST, Feko, XFdtd, COMSOL | `openems_antenna_in_product`, `openems_frame_antenna` |
| mock-up and VNA | cut long, trim, measure in the printed housing and in the hand [web] | a VNA | read the file with `tune_antenna_match` |
| match | pi pads on every prototype, values from the measurement with real parts and tolerance [web] | Optenni Lab | `tune_antenna_match`, `apply_antenna_match` |
| coexistence | which harmonics land in a receive band; isolation between radios; sniff with a probe [web] | spreadsheets, bench | `check_rf_coexistence`, `openems_antenna_isolation` |
| passive, then active chamber | efficiency, then TRP and TIS | a chamber | `rf_link_budget` for the targets; nothing replaces the chamber |

## 2. Use or build

No commercial suite can be the engine: all need a licence, and the free editions
of CST and Feko exclude commercial work [web]. They fit as a *handoff*:
`export` already writes IPC-2581, ODB++ and STEP, and Touchstone moves both ways
now. No KiCad exporter for HFSS or CST turned up.

| tool | licence | verdict | why |
|---|---|---|---|
| openEMS | GPL-3 | **keep** as the verdict | the gate's 67 % record on buildable briefs is built on it |
| EMerge 3.0 (FEM) | GPL-2; it pulls in AGPL parts | **adopt, optional**, own venv, subprocess only | same answer several times faster (§4). `pip install emerge` also installs the AGPL `sparta-solver`, and `gmsh` turns AGPL at 5.0: `.github/provision_emerge.py` leaves both out [run] |
| scikit-rf | BSD-3 | optional | de-embedding; the reader and the cascade here are numpy |
| kicad-rfsim | MIT | borrow code | a KiCad 10 plugin that drives both solvers |
| antenna-cad | MIT | borrow the patch laws | patch and array only |
| Palace | Apache-2 | defer | no simple install; the way out if GPL ever becomes a problem |
| NEC-2 | GPL-3 | no | no dielectric, input R off by 2 to 3 times (2026-12-08 study) |
| Meep, gprMax, OpenParEM, bempp, scuff-em | mixed | no | no lumped RF port, or a source build for nothing gained |
| Tidy3D | paid cloud | no by default | uploads the user's design |
| Sonnet Lite | terms bar this use [web] | no | |

EMerge, scikit-rf and NEC were installed and run; the rest are judged from their
metadata and documentation.

## 3. What was built

Before this, one structure had a synthesizer and a gate (a single-band
inverted-F), and a layout checker covered 19 catalog chip antennas. Nothing
covered a u.FL or a measured antenna, a flex board (0.4 mm was the thinnest
board the profiles allowed and polyimide was not a material), a dipole, an
enclosure, a second radio, or the RF block of a Bluetooth board.

| brief | tools | state |
|---|---|---|
| u.FL and the pi match | `find_match_network`, `tune_antenna_match`, `apply_antenna_match`, `antenna_to_touchstone` | works from a `.s1p`; example 18 ohm, Q 9, 60 MHz high: worst S11 in band -4.6 to -14.6 dB, under a second with stock values |
| trace | `openems_synthesize_ifa` and its gate (existing); `openems_synthesize_antenna` for a monopole or slot | slot: met in 2 solves; monopole: covers the band by 0.2 dB after 4, so plan a match |
| flex | `openems_synthesize_antenna(substrate="flex", environment=[wall])`, `flex_2layer` fab profile, `design_nfc_coil` | u.FL dipole on 1.5 mm ABS: tuned on the first solve, -21 dB worst in band; the wall moved it 12.9 %. Folded to 38 x 12 mm it does not meet -10 dB: length cannot fix its 24 ohm |
| like a phone | `openems_frame_antenna`, `frame_antenna_states` | concept tool: one solve per port (498 s for three), then every tuner state by arithmetic |
| enclosure, battery, screen, hand | `openems_antenna_in_product`, `bodies=` on the gate | simple shapes |
| electronics running | `check_rf_coexistence`, `openems_antenna_isolation`, `rf_link_budget` | frequencies and levels; the coupling from a clock or converter to the antenna is an input |
| ceramic beside a Bluetooth chip | template `ble_soc_antenna`, `plan_rf_frontend`, `route_rf_chain`, `check_antenna_proximity` | 46 x 20 mm, 4 layers: ERC 0, DRC 0, 0 unconnected in the ceramic, u.FL and both variants |
| a ballpark first | `antenna_estimate` | §4 |

Behaviour that changed in existing code: vias silently dropped by a coarse mesh
are now pinned, curved tracks are drawn as copper, `synthesize_matching_network`
refuses unknown keys and writes the component losses into its `.s2p`, and a chip
antenna's keepout no longer shrinks when the vendor figure is unknown.

## 4. Speed and error

The estimate tiers have their own record,
[`antenna_estimate_bench_2026-12-22.md`](antenna_estimate_bench_2026-12-22.md).
In short, on three bare inverted-F boards from 1.9 to 5.5 GHz:

| tier | time | resonance error | worst S11 in band |
|---|---|---|---|
| closed form | under 0.2 s | 3 to 24 % | none |
| EMerge, `fast` | 36 to 114 s | 1.2 % | within 1.8 dB |
| openEMS quick, 0.8 to 1.0 mm cell | 150 to 540 s on a loaded machine | 0.7 % | within 2.0 dB |
| `openems_antenna_gate` | 5 to 40 min | the reference | the reference |

In a housing, beside a battery, and with both, EMerge was within 1.4 % and the
quick tier within 0.5 % of a finer run. At 915 MHz both were within 0.7 % and 0.1 dB, on
one board (first given as 5 to 6 %, for an error of the reference: #641). 2 dB is wide
beside a -10 dB bar: on the boards' own briefs, most of them met or missed by 0 to 5 dB,
14 of 16 runs came back "too close to call". Asked 624 easier and harder questions of the
same sweeps, it gave 345 clear answers, none of them wrong. Use it to rule a design out or to pick between two.

The numbers below are the product tools', on the same 4-core machine. All **[run]**.

| check | result | against |
|---|---|---|
| half-wave dipole, bare | 2.500 GHz, 69 - j14 ohm, 2.08 dBi, efficiency 0.98 | theory: 2.15 dBi |
| two dipoles a quarter wave apart | 9.2 dB isolation, ECC 0.004, S12 and S21 within 0.04 dB, 160 s per port | theory: 9.28 dB |
| BLE inverted-F, 2 mm slab of eps_r 3 held 1 mm above it | -4.5 % | EMerge (FEM): -4.3 % |
| the same in a closed 2 mm shell | -8.1 % at 0.8 mm; -7.9 % with the air by the wall graded; -7.8 % at half that | EMerge: -7.3 % on two meshes, 15 to 25 MHz apart |
| phone frame: a shorted tuner port, or the strap drawn | 1.931 and 1.939 GHz | itself |
| phone frame: 2.5 mm or 1.4 mm cell | resonances move up to 5 % | itself |
| strip dipole, 57 x 2 mm | X = 0 at 0.463 wavelength, 73 ohm | a thin-wire moment method: 0.467 to 0.469, 73 to 77 ohm |
| flex film as a thicker slab of the same sum((eps_r - 1) t) | same dip in air; 0.6 % low on a wall; 41 to 44 s | the resolved film, 93 to 181 s |
| `design_nfc_coil`, five coils | within 1.2 % | a filament (Neumann) sum |
| `route_rf_chain`'s 50 ohm line | 50.0 ohm | an independent Hammerstad-Jensen: 51.9 |

Two solvers agreeing is not a measurement. No board from these tools has been
on a VNA or in a chamber, so every figure above is consistency, not accuracy.

## 5. Limits, and what comes next

- **Correlate one board.** Fabricate the BLE inverted-F and the flex dipole,
  measure S11 bare and in a printed housing, and record the offsets. Nothing
  else on this list adds as much trust.
- **The match values for a ceramic antenna are not predicted.** One of 19 parts
  has a calibrated model. The board, its slots and the 50 ohm line are ready;
  the values come from a sweep.
- **Active circuits are not solved with the fields.** A joint simulation of the
  converters, the clock tree and the antenna is not here, nor is it what product
  teams do. The bookkeeping says which harmonic lands on which channel and what
  level would hurt; a near-field probe supplies the level.
- **Housings are boxes, slabs and cylinders.** STEP import would need a
  tessellator and a mesh that follows it.
- **The `ble_soc_antenna` part values need the vendor's reference schematic**
  before fabrication; its site was not reachable from here.
- **`antenna_estimate` is unverified on a routed board** (40 or more pads and
  tracks), and says so. On the asset tag it reads 2.467 GHz, and the finest gate solve
  2.469 GHz, but that mesh ladder has not converged (2.381 to 2.469 GHz, #641). A
  converged solve of one routed board settles it.
- **Two tuner records read low**, by 5.7 % at 915 MHz and 2.4 % at 5.5 GHz, against
  mesh ladders (`antenna_reference_solves_2026-12-25.md`). The estimate no longer leans on
  them; why the tuner read low is not known.
- **`preflight` grades connectivity on the mesh without the bodies.**
- **The frame tool** has one conductivity per plastic, exact at one frequency:
  solve a low band by itself. No hand or head.
- **Regulatory figures** (band edges, 47 CFR 1.1307, EIRP limits) were written
  from memory and are labelled so. Check them before relying on one.
- Not started: dual-band trace (#18), patch, bend rules for flex, gate rules for
  the new structures, a handoff package for HFSS or CST, a solve lock shared by
  separate processes, catalog land patterns, a pad-capacitance model that holds
  on thin prepreg, and evals for these briefs.
- Leave out: characteristic-mode analysis, SAR and EMC pass/fail verdicts. The
  first needs another solver; the other two are a lab's to give.
