# The antenna gate's cell follows the verdict wavelength — SR-2274 (2026-10-29)

Lane under SR-2201; evidence from SR-2184 (PR SR-2268). Code: PR for SR-2274
(`feat/2274-openems-the-antenna-gate-s-cell-scales`). Sidecar with every
number here: `design/openems_2274_subghz_gate_mesh_2026-10-29.json`.

## The failure

The SR-767 gate meshed every board at a fixed 0.30 mm cell against a 12 M
cell budget. That is λ0/408 at 2.45 GHz, where the SR-651 recipe was
measured; at 915 MHz it is λ0/1092 on a board three times the size inside
three times the air (the recipe's λ0/4 margin scales, SR-744 — the cell did
not). On the SR-2184 sub-GHz boards:

| brief | board | f0 | cells at 0.30 mm | what happened |
|---|---|---|---|---|
| D `antenna_ifa_lte_low` | 50 × 100 mm, 14-limb fold | 829 MHz | 26.1 M | refused before solving; the agent re-ran by hand at 0.5 mm / `min_gap` 0.25 / `max_cells` 20 M: 6.14 M cells, 59 min, −1.38 dB in band |
| E-2 `antenna_ifa_lora_915` | 60 × 114 mm | 915 MHz | 22.45 M | the agent raised `max_cells` to 24 M; the solve hit the 14400 s tool wall |
| E-1, `lora_ifa_a8` | 60 × 114 mm, 2 × 8 mm fold | 915 MHz | 22.4 M | the gate ran 30 min into the session clock; **the synthesizer's polish on the verdict mesh was refused at 22.2 M too** (`polish.ok: false`), so the board shipped on its 0.6 mm coarse rig |

E is the one brief of six with no verdict on either attempt.

## The rule

```
cell_mm = max(0.30, λ0 / 420)
```

Why a fraction of λ0: the SR-2189 mesh bias is `k × (cell − 0.30) / (L + H)`
with the resonant length `L + H ∝ λ0`, so a cell fixed in mm is a bias that
grows as 1/f, and a cell at a fixed fraction of λ0 holds it constant across
bands. Why 420: λ0/420 at 2.400 GHz is 0.297 mm, under the 0.30 mm floor,
so every verdict at and above 2.38 GHz is bit-identical to before (N = 400
would have moved BLE to 0.307 mm and re-meshed every recorded 2.4 GHz
verdict). Metal edges stay resolved at any cell — `build_general_mesh` puts
a line ON every edge plus thirds-rule straddles; the cell is the pitch
between them — and `min_gap_mm` (0.10) is untouched.

The budget clamp: if the rule's cell still exceeds `max_cells` (the
mesher's estimate, before any timestepping — seconds), the gate coarsens by
the cube-root of the overshoot (+5 %) and re-meshes, up to three times. The
result carries `mesh_cell = {cell_mm, lambda0_mm, lambda_over_cell,
rule_cell_mm, attempts, control: cell_at_rule}` and a warning when the
clamp coarsened past the rule; an explicit `resolution_mm` is used as given
and, over budget, refused with the rule's cell named. The synthesizer's
polish uses the same cell and the gate mesher's 5× background
(`ifa_tune.verdict_mesh_for`), so SR-2206's tuner/gate agreement holds at
sub-GHz; `mesh_bias` grades the coarse rig against f0's verdict cell.

## Mesh preview (no engine; `_prepare_sim` = export + mesher)

| board | cell | rule cell | air | cells | lines x/y/z | res_bg |
|---|---|---|---|---|---|---|
| D `lte_low_ifa` | **0.861** (rule) | 0.861 | 90.4 | **2,377,254** | 181/199/66 | 4.31 |
| D | 0.500 (hand, but `min_gap` 0.10) | 0.861 | 90.4 | 8,284,000 | 250/304/109 | 2.5 |
| D | 0.500 / `min_gap` 0.25 (the recorded hand run) | 0.861 | 90.4 | 6,141,278 | 197/286/109 | 2.5 |
| E-1 `lora_ifa_a8` | **0.780** (rule) | 0.780 | 81.9 | **2,424,576** | 164/224/66 | 3.90 |
| E-1 | 0.300 (old default) | 0.780 | 81.9 | 22,409,400 — REFUSED | 338/510/130 | 1.5 |
| A `ble_ifa` (BLE control) | **0.300** (rule = floor) | 0.300 | 30.7 | **2,079,000** | 180/154/75 | 1.5 |

A's 2,079,000 cells and 180/154/75 lines are exactly the recorded verdict's
(`…/v0nflh_p/workdir/ble_ifa.antenna_verdict.json`): the 2.4 GHz mesh is
unchanged to the line.

## Real solves (one at a time under the solver flock; SR-2303)

Run with the merged code (d416a5c8 = 71e2ad7a), `scratchpad/gate_2274.py`
calling `antenna_gate()` directly on a copy of each recorded board, each
solve under `flock /tmp/silkroute-openems.lock`. A 17:31:00Z start was
killed 1.5 min in: the nightly `openems-solver` job (run 40896883330) was
still on the box and does not take the flock. The chain re-launched at
20:54:11Z, after that job ended (20:53:52Z), and finished 23:56:33Z. Box
load 17–33 on 24 cores throughout, so the wall times below are not
comparable with the recorded runs' (load 4–30) — compare cells, timesteps
and dB. Every number is in `openems_2274_subghz_gate_mesh_2026-10-29.json`.

| board | cell (λ0/cell) | `min_gap` | cells (x/y/z) | steps | wall | health | verdict |
|---|---|---|---|---|---|---|---|
| D `lte_low_ifa`, 829 MHz, 698–960 MHz @ −6 dB | **0.861 mm (420)** | 0.10 | 2,377,254 (181/199/66) | 165,390 of 203,696 | 5192 s | decayed, −50.1 dB | **REFUSED** (antenna): dip **−14.5 dB @ 859.9 MHz** (R 68 Ω, +3.7 % from f0), −7.8 dB at f0, −6 dB covers **818.8–905.9 MHz = 33 %** of the band (87 MHz), worst −0.84 dB @ 699 MHz |
| E-1 `lora_ifa_a8`, 915 MHz, 902–928 MHz @ −10 dB | **0.780 mm (420)** | 0.10 | 2,424,576 (164/224/66) | 118,300 of 166,876 | 3634 s | decayed, −50.1 dB | **REFUSED** (antenna) by 0.58 dB: dip **−10.37 dB @ 905.6 MHz** (R 26.9 Ω, −1.0 % from f0), −10.17 dB at f0, −10 dB covers **902–918.7 MHz = 64 %**, worst −9.42 dB @ 927.9 MHz — **the first LoRa verdict** (SR-2184 brief E had none in two attempts) |
| A `ble_ifa`, 2.44175 GHz, 2.400–2.4835 GHz @ −10 dB (control) | **0.30 mm (409, the floor)** | 0.10 | 2,079,000 (180/154/75) | 53,972 of 90,000 | 1226 s | decayed, −50.1 dB | **PASS**: in-band max −11.8 dB, −14.21 dB at f0, dip −15.26 @ 2407.2 MHz, 100 % covered |

`mesh_cell.control.cell_at_rule` passed on all three (one mesh attempt
each; the clamp never had to coarsen past the rule).

### A vs its recorded verdict — unchanged to the Hz

`…/20261026_202618Z_…/workdir/ble_ifa.antenna_verdict.json` (10-26, main
091b7cc8, same board sha f3236ab2…): f_res 2407216678.57 Hz **both**;
in-band max −11.8 / at f0 −14.21 / min −15.26 dB **both**; 2,079,000 cells,
x180/y154/z75, 53,972 timesteps **both**. 0.00 % — the 2.4 GHz gate is
bit-identical under the rule, as the floor was chosen to make it. (The one
field that differs, `s11.bandwidth_at_bar_hz` 83.5 vs 197.8 MHz, is SR-2192's
coverage arithmetic now clipping the edges to the declared band — a
definition change between 091b7cc8 and main, not the mesh.) Wall 1226 s
here vs 1410 s recorded is load.

### D vs the agent's hand run — the two meshes disagree, and it matters

| | hand run 10-27 (recorded verdict) | rule cell 10-29 |
|---|---|---|
| cell / `min_gap` / `max_cells` | 0.50 / **0.25** / 20 M | **0.861** / 0.10 / 12 M |
| cells, steps, wall | 6,141,278, 129,480, 3566 s (load ~4–10) | 2,377,254, 165,390, 5192 s (load ~20–30) |
| at f0 (829 MHz) | −4.29 dB | **−7.8 dB** |
| in band | max −1.38 @ 959 MHz; best point −5.07 near 792; **0 % at −6 dB** | max −0.84 @ 699 MHz; **818.8–905.9 MHz at −6 dB (33 %)** |
| nearest feature | anti-crossing 795 MHz, R 176 Ω; only dip −19.6 dB at **1.19 GHz** | **s11 minimum −14.5 dB @ 859.9 MHz**, R 68 Ω |

Both runs are healthy and both are the SR-767 gate on the same board. The
agent's hand mesh says "no match anywhere in band"; the rule mesh says "87
MHz of −6 dB bandwidth centred 860 MHz" — closer to the synthesizer's own
(unpolished, 0.5 mm-cell) prediction of −21 dB at 945 MHz than the hand
run was, but still 9 % below it. The suspect is the CFL floor, not the
cell: `min_gap_mm` 0.25 is half the 0.5 mm trace, and the keep-aware sliver
merge at that floor may move a trace edge by up to 0.25 mm on a fold whose
limb gaps are sub-mm, while the cell itself (0.5 → 0.861) is worth
0.2–0.4 % on a 150 mm resonator by the SR-2189 slope. Which axis moved the
verdict is a four-gate ladder, filed as **SR-2304**; until it runs, D's "0 %
of 698–960 MHz" in the eval record is a property of the hand mesh as much
as of the antenna. The gate's job here — a verdict at the defaults, with no
hand re-mesh — is done either way: 2.38 M cells, one attempt, control
passed.

### E-1 — what the first LoRa verdict says

The tuner's coarse rig (0.6 mm cell, λ/30 background, **unpolished** — its
polish at the old 0.30 mm verdict cell was refused at 22.2 M cells) read
918.66 MHz, −13.78 dB at f0, R 33.9 Ω, 878–963 MHz at −10 dB. The gate at
the rule cell reads the dip at 905.6 MHz (**−1.4 %**), −10.17 dB at f0,
R 26.9 Ω, and 16.7 MHz of −10 dB bandwidth (902–918.7). So the board misses
the top 9 MHz of the LoRa band by 0.58 dB: a real near miss, and the
reported mismatch is the unpolished tuner-vs-gate disagreement that SR-2189/
SR-2206 exist to close — under the merged code the same synthesis would have
polished on the 0.78 mm cell (2.4 M cells) instead of being refused, and
shipped a board whose resonance the gate agrees with to under 1 %.

### Solver time

D 5192 s + E-1 3634 s + A 1226 s = **10,052 s ≈ 2.8 h** of engine (plus
the 1.5 min killed at 17:31Z); CPU 15,279 + 17,148 + 8,127 s. No API cost.
