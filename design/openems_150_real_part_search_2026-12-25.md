# The L match picked through real parts, and what `emit_match` does with it (#150)

2026-12-25. Follow-up of `design/openems_real_part_match_2026-12-08.md` (SR-3394),
items 3 and 4 of its design and the open decision on `REAL-PART SENSITIVE`.
Arithmetic on recorded sweeps; no solve was run.

## Method

`parts_model="typical_0402"` (#82) on the tuner now picks the match, in
`ifa_match_search.py`. Each ideal candidate's two values move within ±3 E24 steps,
capacitors under 10 pF on the 0.1 pF grid (GJM15). Every pair is cascaded on the
retained sweep with the parts, a pad C at each node and the shunt part's via, by
the walk `tune_antenna_match` uses (`match_tuner.evaluate`). It equals
`cascade_real` for Z and `network_loss_db` for the loss when the pads are left out;
with the pads the loss reads 0.01–0.04 dB more at 5 GHz.

Ranking: buildable first, then the share of the band where the delivered power,
(1 − |Γ|²) × efficiency, is at least what a lossless network delivers at the brief's
|S11| bar (−0.46 dB for −10 dB, −1.26 dB for −6 dB), then the worst point. A network
that meets that bar meets the |S11| bar too, so loss cannot buy coverage.

## Result

Cells are covered % / worst in-band dB. "Delivered" is the same on the delivered-power
bar. Pads on 1.0 mm FR4 for every row. `python
kicad_mcp/scripts/real_part_match_3394/pick_table_150.py` prints it.

| board | bare | ideal pick | graded ideal | graded real | real pick | graded ideal | graded real | delivered | parts keep dB | ΔZ(f0) Ω | emit, ideal → real |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 114/lte_mid_r8 | 85.5 / -4.29 | 1nH + 1.1pF | 100.0 / -7.29 | 100.0 / -8.53 | 1.3nH + 1.2pF | 100.0 / -7.60 | 100.0 / -9.07 | 100.0 / -0.64 | 0.06 | 11.5 | on → on |
| 114/lte_mid_r9 | 79.6 / -4.39 | 1.6nH + 1pF | 100.0 / -6.57 | 100.0 / -8.19 | 2.2nH + 1.3pF | 100.0 / -8.28 | 100.0 / -10.34 | 100.0 / -0.52 | 0.11 | 15.4 | on → on |
| 114/wifi5_r4 | 0.0 / -6.03 | 0.43pF + 2.2nH | 100.0 / -10.48 | 17.1 / -4.75 | 0.4pF + 1.6nH | 46.7 / -5.11 | 53.2 / -5.90 | 44.8 / -1.39 | 0.12 | 72.0 | on → on |
| 114/wifi5_r9 | 0.0 / -7.26 | 0.51pF + 3nH | 100.0 / -13.66 | 62.0 / -7.02 | 1.3nH + 0.2pF | 100.0 / -11.72 | 100.0 / -10.32 | 89.6 / -0.55 | 0.13 | 59.3 | on → on |
| 2442/ble_ifa | 100.0 / -14.68 | 7.5nH + 5.1pF | 100.0 / -21.21 | 100.0 / -17.60 | 0.4pF + 1.3nH | 100.0 / -17.58 | 100.0 / -19.06 | 100.0 / -0.09 | 0.03 | 4.5 | off → off |
| 2625/lora_r5 | 0.0 / -1.54 | 10pF + 0.91nH | 100.0 / -11.01 | 0.0 / -3.46 | 7.5pF + 1nH | 29.7 / -6.04 | 100.0 / -13.13 | 84.5 / -0.47 | 0.29 | 5.3 | off → off |
| 2625/wifi5_r5 | 0.0 / -7.34 | 0.51pF + 3nH | 100.0 / -12.45 | 55.7 / -6.64 | 1.3nH + 0.2pF | 100.0 / -12.14 | 94.2 / -9.69 | 84.1 / -0.62 | 0.13 | 57.9 | on → on |
| 2759/wifi5_ifa | 0.0 / -7.34 | 0.51pF + 3nH | 100.0 / -12.45 | 55.7 / -6.64 | 1.3nH + 0.2pF | 100.0 / -12.14 | 94.2 / -9.69 | 84.1 / -0.62 | 0.13 | 57.9 | on → on |
| 2762/lte_mid_ifa | 89.2 / -4.96 | 1.8nH + 1.1pF | 100.0 / -7.98 | 100.0 / -9.77 | 2.2nH + 1.3pF | 100.0 / -8.86 | 100.0 / -11.46 | 100.0 / -0.37 | 0.10 | 15.9 | on → on |
| 2763/lte_low_r6 | 46.2 / -0.87 | 6.2nH + 8.2pF | 63.4 / -0.44 | 66.1 / -0.91 | 6.2nH + 11pF | 68.7 / -0.64 | 71.2 / -1.23 | 67.7 / -7.69 | 1.60 | 2.3 | off → on |
| 2763/lte_mid_r5 | 94.1 / -5.28 | 1.2nH + 0.62pF | 97.6 / -5.83 | 100.0 / -6.82 | 0.91nH + 0.8pF | 100.0 / -7.28 | 100.0 / -9.04 | 100.0 / -0.60 | 0.03 | 7.8 | on → on |
| 2763/lte_mid_r6 | 89.2 / -4.96 | 1.8nH + 1.1pF | 100.0 / -7.98 | 100.0 / -9.77 | 2.2nH + 1.3pF | 100.0 / -8.86 | 100.0 / -11.46 | 100.0 / -0.37 | 0.10 | 15.9 | on → on |
| 2775/lora_r7 | 0.0 / -1.51 | 11pF + 1.1nH | 100.0 / -12.74 | 0.0 / -2.22 | 8.2pF + 1.1nH | 42.9 / -6.44 | 95.0 / -10.30 | 64.5 / -0.76 | 0.33 | 6.2 | off → off |
| 2775/lte_low_r7 | 41.2 / -0.83 | 5.6nH + 7.5pF | 24.8 / -0.30 | 32.0 / -1.02 | 7.5nH + 9.1pF | 34.8 / -0.64 | 63.4 / -1.23 | 37.0 / -8.05 | 1.95 | 2.2 | off → off |
| 2775/lte_mid_r7 | 94.1 / -5.28 | 1.2nH + 0.62pF | 97.6 / -5.83 | 100.0 / -6.82 | 0.91nH + 0.8pF | 100.0 / -7.28 | 100.0 / -9.04 | 100.0 / -0.60 | 0.03 | 7.8 | on → on |
| 2775/wifi5_r7 | 0.0 / -7.34 | 0.51pF + 3nH | 100.0 / -12.45 | 55.7 / -6.64 | 1.3nH + 0.2pF | 100.0 / -12.14 | 94.2 / -9.69 | 84.1 / -0.62 | 0.13 | 57.9 | on → on |
| 513/lora_r10 | 93.9 / -10.04 | 10nH + 10pF | 100.0 / -23.89 | 100.0 / -19.67 | 9.1nH + 9.1pF | 100.0 / -21.96 | 100.0 / -23.23 | 100.0 / -0.11 | 0.10 | 3.2 | on → on |
| 82/r9_lte_mid (gate sweep) | 78.3 / -3.78 | 0.51pF + 24pF | 97.6 / -5.64 | 97.5 / -5.58 | 1.2nH + 1.1pF | 100.0 / -6.16 | 100.0 / -7.04 | 100.0 / -1.02 | 0.06 | 10.0 | on → on |
| 82/r9_wifi5 (gate sweep) | 29.1 / -7.67 | 0.56pF + 3.3nH | 100.0 / -13.02 | 68.7 / -7.35 | 1.3nH + 0.2pF | 100.0 / -12.38 | 100.0 / -11.23 | 99.4 / -0.46 | 0.12 | 51.2 | on → on |

2759/wifi5 and 2775/wifi5_r7 are the board of 2625/wifi5_r5, 2762/lte_mid is 2763/lte_mid_r6,
and 2775/lte_mid_r7 is 2763/lte_mid_r5: 13 distinct boards and two gate sweeps.

**Held out.** The two round-9 boards have the gate's own sweep. The pick made on the
tuner's sweep, graded by the whole gate verdict on that one:

| board | network | ideal parts | real parts |
|---|---|---|---|
| wifi5 | 0.51 pF + 3 nH (emitted then) | PASS 100 % / −13.51 | REFUSED 73.7 % / −7.59 |
| wifi5 | 1.3 nH + 0.2 pF (#150) | PASS 100 % / −12.38 | PASS 100 % / −11.23 |
| lte_mid | 1.6 nH + 1 pF (emitted then) | REFUSED 96.9 % / −5.63 | PASS 100 % / −6.99 |
| lte_mid | 2.2 nH + 1.3 pF (#150) | PASS 100 % / −7.07 | PASS 100 % / −8.99 |

* **wifi5.** The ideal pick covers 17–62 % with real parts on all three boards. The
  series-L pair, which the ideal ranking puts second, uses the pads as part of its shunt C.
  Round 4 stays short (53 %): its best pair is 1.3 nH + 0.1 pF (100 %), under the 0.2 pF
  the tools count as stock.
* **lte_mid.** The real pick is better under *both* models. That is the band-aware
  value choice SR-3394 §6 noticed, not the parasitics.
* **lora (Q ≈ 3).** The two models disagree: the ideal pick reads 0 % with real parts
  and the real pick reads 30–43 % with ideal ones. FRAGILE leaves both off the board.
* **lte_low.** Ranked on |S11|, round 6 would take 5.6 nH + 11 pF: 73 % covered, 3 dB
  burnt in band. Delivered power takes 6.2 nH.

## Decision: what `emit_match` does with `REAL-PART SENSITIVE`

It never refuses on the flag. With real parts it refuses on what the real parts
say, by the rules the ideal grade already had:

| option in #150 | on these boards | taken |
|---|---|---|
| refuse on the \|ΔZ(f0)\| trigger | fires on every board but two lte_low ones, 3–16 Ω on boards whose grade does not move | no; still reported (`z_error_ohm`) |
| scale \|ΔZ\| with frequency | lte_mid at 16 Ω holds and lora at 5 Ω does not, so no scale separates them | no |
| refuse on a verdict flip | leaves wifi5 r5 bare: 94 % covered with the match, 0 % without | warns instead |
| refuse on an SRF under 1.5 × the band | r9 lte_mid's 24 pF series C is at 0.83 × and its grade moves 0.1 dB | warns instead |
| leave the antenna-side pads out | not needed once \|ΔZ\| gates nothing | kept, as an upper bound |

So under `parts_model="typical_0402"` a match stays off the board when it is FRAGILE,
when its gain does not survive the ±2.5 Ω ring, or when it delivers no more of the band
than the bare antenna, all read with real parts. When it helps and the two models
disagree on the bar, or a part self-resonates near the band, it is emitted with a warning.

Not changed here, and the owner's to decide: `parts_model` still defaults to
`"ideal"` on both tools, and the gate's `passed` still grades ideal parts (#82).

## Limits

* One inductor family (0402HP) and one capacitor family (GJM15). SR-3394 found
  ±20 % between vendors at 1–2 nH.
* The pad C comes from a fringe factor fitted on 1.0 mm. `match_tuner` reads 2.3 times
  less on 0.1 mm prepreg; at 0.8–1.6 mm, where these antennas are, they are within 25 %.
* No board with a #150 pick has been built or solved with the parts on it.
