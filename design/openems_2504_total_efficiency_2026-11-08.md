# SR-2504 — total efficiency on the SR-2412 rows, and whether to gate it

Source: `design/openems_2412_lossy_floor.json` (21 rows, SR-2412 / PR SR-2496).
**No new solves.** Each row already records `eta_rad` and
`mismatch_efficiency` (1 − |S11|² at the f0 bin, 50 Ω reference — the very
port terms the solve's `radiation_efficiency` was divided by), so
η_total = `eta_rad × mismatch_efficiency` exactly. Two exceptions:

* `ble_rig_break_nf2ff_mm` stores no `mismatch_efficiency` (it is a
  re-transform of `ble@0.02`'s near field, no port read). Its port IS
  `ble@0.02`'s, so the mismatch term is taken from that row (0.97359).
* `wifi_dual@0.02` and `lte_mid@0.02` are not rows (SR-2412 used the record as
  the 0.02 point). Computed from the record's η and its **rounded**
  `s11_at_f0_db` (−20.1 / −14.0 dB) — good to ~3 decimals, marked *record*.

Not in the data at all: lte_mid 0.01/0.03, wifi_dual 0.01 (never run).

## Table — η_total = η_rad · (1 − |Γ(f0)|²)

| row | class | η_rad | S11(f0) dB | 1 − \|Γ\|² | **η_total** | matched_at_f0 |
|---|---|---|---|---|---|---|
| ble@0.01 | good | 0.936 | −14.98 | 0.968 | **0.906** | pass |
| ble@0.02 | good | 0.890 | −15.78 | 0.974 | **0.866** | pass |
| ble@0.03 | good | 0.847 | −16.61 | 0.978 | **0.829** | pass |
| wifi_dual@0.02 *(record)* | good | 0.915 | −20.1 | 0.990 | **0.906** | pass |
| wifi_dual@0.03 | good | 0.881 | −19.64 | 0.989 | **0.871** | pass |
| lte_mid@0.02 *(record)* | good | 0.902 | −14.0 | 0.960 | **0.866** | pass |
| lora_2l_a8@0.01 | good | 0.947 | −13.82 | 0.958 | **0.908** | pass |
| lora_2l_a8@0.02 | good | 0.916 | −13.78 | 0.958 | **0.878** | pass |
| lora_2l_a8@0.03 | good | 0.887 | −13.74 | 0.958 | **0.849** | pass |
| wifi5@0.01 | good (near-matched) | 0.916 | −8.22 | 0.849 | **0.778** | FAIL |
| wifi5@0.02 | good (near-matched) | 0.860 | −8.41 | 0.856 | **0.736** | FAIL |
| wifi5@0.03 | good (near-matched) | 0.808 | −8.60 | 0.862 | **0.697** | FAIL |
| lora_4l@0.01 | poor | 0.712 | −0.64 | 0.137 | **0.098** | FAIL |
| lora_4l@0.02 | poor | 0.584 | −0.78 | 0.164 | **0.096** | FAIL |
| lora_4l@0.03 | poor | 0.495 | −0.92 | 0.191 | **0.094** | FAIL |
| lte_low@0.01 | poor | 0.613 | −2.07 | 0.380 | **0.233** | FAIL |
| lte_low@0.02 | poor | 0.565 | −2.24 | 0.403 | **0.228** | FAIL |
| lte_low@0.03 | poor | 0.524 | −2.40 | 0.425 | **0.223** | FAIL |
| ble_detuned@0.02 (arm × 0.70) | detuned | 0.864 | −3.29 | 0.532 | **0.460** | FAIL |
| ble_shorted_feed@0.02 | broken (ringing) | 0.500 | −0.27 | 0.060 | **0.030** | FAIL |
| ble_rig_break_nf2ff_mm | broken rig | −0.083 | −15.78 *(ble@0.02's port)* | 0.974 | **−0.081** | pass |
| ble@0.10 | 5× laminate | 0.616 | −22.50 | 0.994 | **0.613** | pass |
| lora_2l_a8@0.10 | 5× laminate | 0.706 | −13.57 | 0.956 | **0.675** | pass |

## Reading it

* **η_total separates what η_rad cannot.** Good designs at tan δ ≤ 0.03:
  0.70–0.91 (0.83–0.91 for the ones that pass `matched_at_f0`). The
  detuned arm drops from 0.864 to **0.460**; the poor folds to 0.09–0.23;
  the shorted feed to 0.03.
* **Gap:** worst good (wifi5@0.03, 0.697) − best detuned/poor/broken
  (ble_detuned, 0.460) = **0.237**. The 5× laminate rows (0.61, 0.68) sit
  inside it — physically real, matched, just lossy.
* **The rig break is still η_rad's job**: η_total is −0.08 because η_rad is;
  multiplying by a mismatch term adds nothing there.

## Recommendation: report it, do NOT gate it (yet)

1. **A η_total gate catches nothing new on this data.** Under any floor in
   0.46–0.61 every row it fails already FAILS `matched_at_f0`, and the rig
   break already fails η_rad. (A floor in 0.62–0.70 would start failing the
   5× laminate rows, which pass both — a laminate verdict, not a mismatch one.) `matched_at_f0` (≤ −10 dB ⇒
   1 − |Γ|² ≥ 0.90) together with the η_rad floor already bounds
   η_total ≥ 0.9 · η_rad.
2. **Where it would disagree, it is more lenient, not stricter:** wifi5
   (S11 −8.2…−8.6 dB, η_total 0.70–0.78) fails `matched_at_f0` and would PASS
   a 0.55 η_total floor. Whether a −8.5 dB, 74 %-efficient antenna should
   pass is a product decision, not something the data settles.
3. **The basis for a floor is one detuned sample.** Everything between 0.46
   and 0.70 is unsampled; a floor needs a detuning ladder (e.g. BLE arm ×
   0.80 / 0.85 / 0.90 / 0.95 at tan δ 0.02) to say where "detuned" stops.
   Estimate: 4 BLE solves at the SR-2412 rig, ~14–20 min each (ble_detuned
   took 838 s, ble@0.02 1230 s) — **~1–1.5 h of solver**, replayable with
   `kicad_mcp/scripts/openems_2412_lossy_floor.py` plus an `arm_scale` mod.

**If the user does want a gate:** candidate floor **0.55** — the midpoint of
(0.460, 0.697) = 0.578, rounded down to 0.05 as SR-2412's rule did. Margins:
0.147 below the worst good row (wifi5@0.03), 0.090 above the detuned arm,
0.32 above the worst poor fold. Grade it at f0 (the brief's frequency), with
`metrics_at_resonance.total_efficiency` reported beside it, and name it
`total_efficiency_at_f0` so it is never read as a second η_rad check. It
should be advisory until the ladder in (3) has been run.

> **Update 11-09 — the ladder has been run**
> (`design/openems_2504_detuning_ladder_2026-11-09.md`, BLE arm × 0.80–1.10,
> 79 min of solver). η_total ranks the ladder exactly as S11(f0) does; 0.55
> passes a 10.8 %-detuned out-of-band arm (× 0.80, η_total 0.637), and a floor
> that tracks `matched_at_f0` (≈ 0.80) has only 0.02–0.03 margin. The
> recommendation is now **report-only, and withdraw the 0.55 candidate**.

What shipped in SR-2504: `total_efficiency` (and `mismatch_efficiency`,
`s11_lin`) in `metrics` and `metrics_at_resonance`, the η_rad check's detail
naming it, `antenna_workflow.md` §3 — no gate.
