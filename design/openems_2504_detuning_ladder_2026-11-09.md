# SR-2504 — BLE detuning ladder: a measured basis for (not) gating η_total

Follow-up to `design/openems_2504_total_efficiency_2026-11-08.md` (PR SR-2510),
whose "if gated, 0.55 at f0, advisory" floor rests on ONE detuned sample
(BLE arm × 0.70: η_rad 0.864, S11(f0) −3.29 dB, η_total 0.460). Everything
between that row and the worst good row (wifi5@0.03, 0.697) is unsampled.

## Pre-registration (committed before any solve)

**Rig.** The recorded BLE board (`antenna_ifa_ble/20261026_185229Z…`, f0
2.44175 GHz, straight arm 19.88 mm, height 6.0 mm, `feed_frac` 0.25) rebuilt
by `kicad_mcp/scripts/openems_2412_lossy_floor.py --ladder` on its recorded
mesh (mesher, copper cell, background cell), substrate tan δ 0.02, copper σ
5.8e7, `constant_kappa` — the same base as SR-2412's `ble@0.02` (the
undetuned point, −15.78 dB, η_rad 0.890, η_total 0.866) and
`ble_detuned@0.02` (arm × 0.70). Only `arm_mm` changes; `feed_frac` is a
fraction, so the tap scales with the arm, exactly as the × 0.70 row did.

**Ladder.** arm × 0.80, 0.90, 0.85, 0.95 (short side, solve order), then
× 1.10, 1.05 (over-long side) if the budget holds. One `simulate_ifa` solve
each, ~14–20 min (SR-2412: ble@0.02 1230 s, × 0.70 838 s). Budget ≤ 3 h of
solver; stop and report if it would exceed that. Etiquette: per-solve
`/tmp/silkroute-openems.lock`, the script waits out 13:00Z–17:30Z and the
live `openems-solver` job.

**Expectation (written down so a surprise is visible).** × 0.70 moved f_res
+17.6 % (the arm is ~3/4 of L + H), so roughly +2.5 %/0.05 of scale. BLE's
−10 dB bandwidth is 195 MHz (≈ ±4 % about resonance), so × 0.95 should sit
near the −10 dB edge and × 0.90 and shorter should fail `matched_at_f0`.
η_rad is expected to stay ~0.86–0.89 along the ladder (× 0.70 kept 0.864).

**What `matched_at_f0` already implies.** It passes at S11(f0) ≤ −10 dB, i.e.
1 − |Γ|² ≥ 0.90, so with the η_rad floor in force a matched antenna has
η_total ≥ 0.9 · η_rad. At BLE's η_rad ≈ 0.89 the −10 dB line IS an η_total
line at ≈ 0.80; a 0.55 floor is the S11 ≈ −3.9 dB line. Any η_total floor
below ~0.80 is therefore strictly more lenient than `matched_at_f0` on a
board whose η_rad does not move — the ladder measures whether η_rad moves.

**Decision rules.** Let F be a candidate η_total floor.

1. **(i) report-only** — recommended if η_rad moves by < 0.05 across the
   ladder (detuning only moves |Γ|), so that η_total orders the rows exactly
   as S11(f0) does and every η_total floor is an S11 threshold in disguise.
   Then the gate adds no information `matched_at_f0` + the η_rad floor lack;
   its only effect is to choose a different S11 line, a product call.
2. **(ii) advisory η_total floor F** — recommended if η_rad DOES fall with
   detuning by ≥ 0.05 (η_total then carries information S11 alone does not),
   or if the user wants a lenient line beside `matched_at_f0` (wifi5's
   −8.5 dB, 0.74 case). F = the midpoint between the lowest row we would
   call acceptable and the highest row we would not, rounded down to 0.05,
   with ≥ 0.05 margin to the nearest measured row on both sides. If no F
   has ≥ 0.05 margin to every ladder row, no floor is recommended.
3. **(iii) hard gate** — only if a ladder row PASSES `matched_at_f0` and the
   η_rad floor yet has η_total below every good SR-2412 row's (0.697) by ≥ 0.05
   — a case the existing checks miss. Physics makes this unlikely (it needs
   η_rad < ~0.72 on a matched BLE arm); if it does not appear, no hard gate.

**Reporting.** Per row: arm scale, f_res, detuning %, S11(f0), η_rad,
1 − |Γ|², η_total, `matched_at_f0` pass/fail; the band of S11 where an F
floor and `matched_at_f0` disagree; and solver time. No product-code gate in
this PR whatever the result — the decision is the user's.

## Results

Source: `design/openems_2504_detuning_ladder.json` (6 solves, 10:05Z–11:25Z
11-09, **4750 s = 79 min of solver**, all `engine_verdict: decayed`, every
row passes the η_rad check and fails only `matched_at_f0` where marked).
The × 0.70 and × 1.00 rows are SR-2412's (`ble_detuned@0.02`, `ble@0.02`),
same rig. BLE band 2.400–2.4835 GHz; f0 2.44175 GHz.

| arm × | f_res GHz | detuning % | S11(f0) dB | η_rad | 1 − \|Γ\|² | **η_total** | matched_at_f0 | bw_10dB MHz | wall s |
|---|---|---|---|---|---|---|---|---|---|
| 0.70 *(SR-2412)* | 2.871 | +17.6 | −3.29 | 0.864 | 0.532 | **0.460** | FAIL | 0 | 838 |
| 0.80 | 2.705 | +10.8 | −5.55 | 0.883 | 0.721 | **0.637** | FAIL | 322 | 1145 |
| 0.85 | 2.627 | +7.6 | −7.62 | 0.893 | 0.827 | **0.739** | FAIL | 322 | 656 |
| 0.90 | 2.559 | +4.8 | −11.09 | 0.898 | 0.922 | **0.828** | pass | 283 | 696 |
| 0.95 | 2.491 | +2.0 | −16.93 | 0.896 | 0.980 | **0.878** | pass | 254 | 709 |
| 1.00 *(SR-2412)* | 2.422 | −0.8 | −15.78 | 0.890 | 0.974 | **0.866** | pass | 195 | 1230 |
| 1.05 | 2.354 | −3.6 | −9.71 | 0.873 | 0.893 | **0.780** | FAIL | 147 | 720 |
| 1.10 | 2.295 | −6.0 | −6.45 | 0.845 | 0.773 | **0.654** | FAIL | 78 | 825 |

`total_efficiency` as returned by `simulate_ifa` equals η_rad × (1 − |Γ|²)
to 1e-6 on every row.

### Against the expectation

* **× 0.90 passes `matched_at_f0`** (−11.09 dB) — predicted to fail. The
  −10 dB bandwidth widens as the arm shortens (195 → 283–322 MHz), so the
  ±4 % estimate from the undetuned row was too tight on the short side.
  Its f_res (2.559 GHz) is **outside the BLE band**; `matched_at_f0` grades
  one frequency, so a +4.8 % detuned arm passes it. Band coverage is
  `resonance.bw_10db_hz` / the gate's job, not this check's.
* **× 0.95 is better matched than the record** (−16.9 vs −15.8 dB): the
  recorded tune sits at −0.8 %, slightly long.
* **η_rad is flat on the short side and falls on the long side**: 0.883–0.898
  for × 0.80…0.95 (0.864 at × 0.70), but 0.873 at × 1.05 and 0.845 at
  × 1.10. Spread over the ladder 0.898 − 0.845 = **0.053**.

### Decision analysis (against the pre-registered rules)

**Rule (i) vs (ii) — does η_rad move?** By the letter, yes: the spread is
0.053, past the 0.05 line by 0.003, all of it on the over-long side. But the
reason the rule was written — "η_total then carries information S11 alone
does not" — is **not** borne out: η_total ranks the eight rows in exactly
the order S11(f0) does (0.95, 1.00, 0.90, 1.05, 0.85, 1.10, 0.80, 0.70 on
both). The η_rad drop on the long side is too small to reorder anything;
on this ladder every η_total floor IS an S11(f0) threshold.

**Rule (ii) — is there a floor with ≥ 0.05 margin?** Sorted η_total:
0.460 · 0.637 · 0.654 · 0.739 · 0.780 · 0.828 · 0.866 · 0.878. The gaps
wide enough for ±0.05 margin:

* **0.460 → 0.637** only: F ∈ [0.51, 0.587] ⇒ **0.55** (SR-2510's candidate,
  margins 0.087 above × 0.70, 0.087 below × 0.80). It survives, but what it
  decides is now measured: it **passes × 0.80 and × 1.10** — −5.5 / −6.5 dB,
  f_res 10.8 % high / 6 % low, both out of band — and × 0.85 / × 1.05. It is
  the S11 ≈ −4.2 dB line at η_rad 0.89 (the pre-registration's −3.9 dB was
  an arithmetic slip: 1 − 0.55/0.89 = 0.382 ⇒ −4.18 dB), i.e. ≈ +15 % detuning
  on the short side of this arm by interpolation.
* A floor that tracks `matched_at_f0` would sit between × 1.05 (0.780,
  −9.71 dB) and × 0.90 (0.828): midpoint 0.804 → **0.80**, margins **0.028 /
  0.020** — under the 0.05 bar, so by the pre-registered rule **no floor is
  recommended there**. It would also add nothing: at η_rad 0.87–0.90 the
  −10 dB line *is* η_total ≈ 0.79–0.81.
* 0.654 → 0.739 (0.085 wide): F = 0.70 has margins 0.046 / 0.039 — fails
  the bar too.

**Where η_total and `matched_at_f0` disagree.** Only where a floor is set
below ≈ 0.80: a floor F passes every row with S11(f0) between −10 dB and
the F-line that `matched_at_f0` fails. At F = 0.55 that is four of the eight
rows (× 0.80, 0.85, 1.05, 1.10); at F = 0.70 two (× 0.85, 1.05); at 0.80,
none on the ladder. The reverse (`matched_at_f0` passes, η_total low) never
happens: the matched rows are 0.828–0.878.

**Rule (iii) — a hard gate?** It needs a row that passes `matched_at_f0` and
the η_rad floor with η_total < 0.647 (0.697 − 0.05). None: the matched rows'
lowest is 0.828. **No hard gate.**

## Recommendation: report-only (the SR-2510 recommendation, now measured)

1. `total_efficiency` stays reported beside `radiation_efficiency`, ungated.
   On a detuning ladder it orders designs exactly as S11(f0) does, so a gate
   on it is an S11 threshold with η_rad folded in, not a new signal.
2. **The 0.55 advisory floor from SR-2510 should be withdrawn**, not adopted:
   it is the only floor with margin, and it is a −4.2 dB line that passes a
   10.8 %-detuned, out-of-band BLE arm. If the user wants a softer mismatch
   bar than −10 dB (wifi5's −8.5 dB, 0.74 case), set it as an S11 threshold
   on `matched_at_f0` where it reads as what it is.
3. What the ladder did surface is a **band** gap, not an efficiency gap:
   `matched_at_f0` passes × 0.90 with f_res 4.8 % above f0 and outside the
   BLE band. Whether that matters is the band-coverage check's call
   (`bw_10db_hz` against the brief's band) — worth a look, not part of SR-2504.
4. The one place η_total could earn a gate is a board whose η_rad *falls*
   with detuning enough to reorder designs. The over-long side shows the
   start of it (−0.045 at × 1.10 vs the record); a ladder on a lossier or
   tighter-ground board (lora_4l / lte_low) would test it. Not run.
