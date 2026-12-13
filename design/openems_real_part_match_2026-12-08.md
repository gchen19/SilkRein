# Real-part L-match models vs the antenna tools' verdicts (SR-3394)

2026-12-08. The question: `openems_synthesize_ifa`'s `lumped_match` (SR-2415)
and `openems_antenna_gate`'s `match: "lumped"` treat the two E24 0402 parts as
ideal. They model no ESR, no SRF and no pad parasitics, and they put the parts
at the port's reference plane. Does modelling the parts as real components
change any verdict? And should kicad_mcp take on scikit-rf to do it?

This is arithmetic on recorded sweeps. No openEMS solve was run. The scripts
are in `kicad_mcp/scripts/real_part_match_3394/`, and the run recipe is at the
end of this document.

## Answer in brief

* **Yes, at 5 GHz. No, at 0.7–2.2 GHz.** There are 12 distinct boards that
  were emitted with a match and gated `match: "lumped"`. Five real-part models
  on each give 60 combinations. Ten of them flip the verdict against the ideal
  cascade on the same sweep:
  * **Eight are PASS→REFUSED, all on wifi5 (5.15–5.85 GHz).** r4 wifi5 fails
    under all five models. Under the two parametric Coilcraft models it misses
    narrowly, at −9.98 and −9.74 dB against a −10 dB bar. Under the Murata
    S2P it reaches 0 % coverage. r5 and r9 wifi5 fail under the multilayer
    LQG15HS inductor (87–90 %, −8.9 to −9.0 dB) and under the low-Q bracket.
  * **Two are REFUSED→PASS on r9 lte_mid.** That board misses the bar by
    0.37 dB with ideal parts. With real parts it lands at −6.07 / −6.08 dB,
    0.07 dB inside the bar. The cause is mostly ESR loss plus the LQW15AN's
    lower effective L. The loss is 0.04–0.11 dB, so the extra coverage costs
    efficiency.
  * **No lte_low, lora or other lte_mid board flips.** The coverage on those
    boards moves by −4 to +20 points. The verdicts hold because those boards
    sit far from the bar: the lte_low boards are at 25–64 %.
* **The existing margins absorb the effect below about 2.5 GHz, and they do
  not absorb it at 5.5 GHz.** I expressed each model as the antenna-plane
  impedance error it is worth at f0: invert the ideal network on the
  real-part Z_in. That error is 0.5–3.9 Ω for the parametric models on every
  lte and lora board. That is the same scale as the tuner's `ROBUST_Z_OHM =
  2.5 Ω` (SR-2763). On wifi5 it is **21–72 Ω**, and ±3 % / ±2.5 Ω flagged none
  of the three wifi5 matches. On r4 wifi5 the ideal ±3 % floor was 78.5 % and
  the gain held. The real parts take the same network to 85–87 % under
  Coilcraft and 0 % under the Murata S2P.
* **Pad and via parasitics are as large as the parts themselves.** On the eval
  boards' 1.0 mm FR4, a realistic 0402 pad is about 0.04 pF. Add that pad
  alone to the ideal network and every wifi5 board flips PASS→REFUSED: r9
  wifi5 goes from −13.51 to −9.71 dB. It also flips r9 lte_mid
  REFUSED→PASS, by −6.00 dB against the −6 dB bar.
* **A synthesizer that searched through real-part models would pick
  differently most of the time.** The best value pair differs from the ideal
  model's best in 86 of 120 board×model cases. It matters in 19 cases: those
  where the ideal-best network loses more than 5 points of coverage through
  the real model. They are all wifi5 and lora (915 MHz, 5 Ω → 50 Ω). Elsewhere
  the median gain is 0 points and 0.38 dB. A warning comes with this: through
  a lossy model, the search can "match" by burning power. The pessimistic
  bracket model on lte_low buys 72 % coverage at up to 4.5 dB of in-band loss.
  A real-part search must rank on delivered power, not on |S11|.
* **Recommendation: implement a small in-house parasitic cascade, and do not
  adopt scikit-rf as a dependency.** See the last section.

## Data

### Boards

Every eval-round workdir under `~/.cache/kicad-mcp-evals/round*_runs/` that has
a tuner record (`*.ifa_result.json`, with `best.resonance.band_trace`) and a
gate verdict (`*.antenna_verdict.json`), plus
`~/SilkRoute-worktrees/ctl-2980-rerun-ad/evals/runs`. That covers rounds 3–9
(SR-2201 / SR-2980; issue numbers 2416, 2489, 2539, 2683, 2774, 2882, 2980). In
the round naming, brief B is wifi5 and brief C is lte_mid.

* **Emitted and gated `match: "lumped"`:** 16 boards. Four are byte-identical
  re-runs and are skipped: r6, r7 and r8 wifi5 are the same as r5 wifi5, and
  r7 lte_mid is the same as r5 lte_mid. That leaves **12 distinct boards**.
* **Gate Z(f):** the SR-2951 sidecar (`*.antenna_zin.json`) exists only for
  round 9. That gives two matched boards (r9 wifi5, r9 lte_mid) and three
  unmatched ones. For the other ten boards the gate sweep is a **proxy**: the
  tuner's sweep plus the constant gate-minus-tuner offset at f0 (the SR-2763
  model). The offset is taken from the verdict's
  `lumped_match.z_port_at_f0_ohm`.
* **The repo's own numbers are reproduced first:**
  * Tuner: the ideal cascade on the retained sweep matches the record's
    `lumped_match.matched` covered_frac and worst dB exactly on all 12
    boards. The script asserts that Z(f0) matches the record to 0.05 Ω.
  * Gate, sidecar rows: the ideal cascade gives the recorded verdict exactly.
    r9 wifi5 is PASS, 100 %, −13.51 dB; r9 lte_mid is REFUSED, 96.9 %,
    −5.63 dB.
  * Gate, proxy rows: the PASS/REFUSED verdict at the bar is reproduced on all
    10 boards. The worst-dB error is up to 0.41 dB (r8 lte_mid) and the
    coverage error is up to 3.6 points (r5 lte_low). A proxy row's verdict
    uses the in-band bar only. Its passivity and resonance checks are not
    meaningful, because the offset can push Re Z negative out of band, which
    makes r5 wifi5 read as a "rig failure". **Treat any model effect smaller
    than about 0.4 dB on a proxy row as noise.**
* **Cross-check of the cascade:** the same networks were built as scikit-rf
  two-ports and cascaded with `**`. They agree with the 15-line in-house
  cascade to within 3.3e-12 Ω over every board, model and frequency.

### Part models and their sources

| model | inductor | capacitor |
|---|---|---|
| `ideal` | jωL | 1/(jωC) — today's tools |
| `cc_hp` | Coilcraft **0402HP** equivalent circuit (wirewound, high-Q; the LQW15AN class) | GJM15-class C + ESL 0.32 nH + ESR 0.22 Ω |
| `cc_cs` | Coilcraft **0402CS** equivalent circuit (wirewound) | same |
| `bracket` | pessimistic: flat Q = 20, 0.1 pF across the part | ESL 0.5 nH, ESR 0.3 Ω |
| `s2p_lqw` | Murata **LQW15AN** measured S2P (≥ 1.5 nH; the exact value from LQG15HS when LQW15AN lacks it, e.g. 1.0 / 1.2 / 2.2 nH) | Murata **GJM1555C1H** measured S2P, nearest value |
| `s2p_lqg` | Murata **LQG15HS** (multilayer) measured S2P | same |

* **Coilcraft:** coilcraft.com/pdfs/spice_0402hp.pdf (Doc 158-22, rev
  04/29/26) and spice_0402cs.pdf (Doc 158, rev 10/13/17). The topology from
  the Doc 158-1 figure is Z = R2 + [C ∥ (RVAR + (R1 ∥ jωL))], with RVAR =
  k·√f. The tabulated R1 is read as kΩ, because the unit glyph is mangled in
  the PDF. On that reading the model's Q at 0.9 and 1.7 GHz is 5–30 % below
  the 0402hp.pdf datasheet's "Q typ", and its SRF is within about 15 %
  (2.2 nH: Q 50 / 57 against a datasheet 60 / 86; SRF 17.0 against 15.1 GHz).
  That is the spread Coilcraft itself warns of, between a de-embedded model
  and a production fixture. **Coilcraft states that its S2P files are
  generated from these same lumped models**, so for Coilcraft parts a
  parametric model is the S2P. Values that are not in the table use the
  nearest row with L set to nominal (for example 1.8 nH from the 0402HP-2N0
  row).
* **Murata S2P:** murata.com/tool/data/sparameterdata. The files are
  `lqw15an-00-s-v45`, `lqg15hs-02-s-v45` and `gjm-s-v79`, all series-mode
  two-ports, with Z = 2·Z0·(1/S21 − 1). **Murata's terms forbid
  redistribution** ("You shall not redistribute or reproduce the DATA without
  prior consent of Murata"), so the files are **not committed**. Point
  `MURATA_S2P_DIR` at your own download. LQP15MN is no longer in Murata's
  library, so LQG15HS stands in as the multilayer family.
* **GJM15 capacitor parasitics** were fitted to the Murata files with
  `parts.fit_gjm15()`. ESL is 0.29–0.36 nH and the median ESR over
  0.7–6 GHz is 0.17–0.30 Ω, over 0.5–47 pF. The parametric models use
  0.32 nH and 0.22 Ω.
* **Pads and vias:** the eval boards are 2-layer, with 1.0 mm FR4 (εr 4.4)
  and GND on B.Cu. A 0.6 × 0.6 mm 0402 pad is 0.014 pF as a parallel plate,
  and about **0.04 pF** with roughly 2.5× fringing. The brief's 0.1–0.3 pF
  fits thin 4-layer stacks. A 0.3 mm via through 1.0 mm is about **0.7 nH**
  (0.2·h·(ln(4h/d) + 1)). The cascade puts the pad C at each signal node, two
  for a series part and one for a shunt part. The via goes in series with the
  shunt part. The antenna-side pads are on the antenna net, so the gate's FDTD
  model may already contain part of their copper (SR-2624 draws them). The
  sweep therefore treats them as an **upper bound**.

Effective inductance, Q and SRF of the inductor models (`parts.l_part_card`):

| L nominal | model | file | L_eff 0.9 / 1.94 / 5.5 GHz (nH) | Q 0.9 / 1.94 / 5.5 GHz | SRF GHz |
|---|---|---|---|---|---|
| 1.0 | cc_hp | — | 1.001 / 1.004 / 1.037 | 45.5 / 66.9 / 76.7 | >20 |
| 1.0 | cc_cs | — | 1.005 / 1.025 / 1.247 | 70.4 / 106.5 / 91.7 | 12.35 |
| 1.0 | bracket | — | 1.003 / 1.015 / 1.135 | 19.9 / 19.7 / 17.6 | 15.9 |
| 1.0 | s2p_lqw | LQG15HS1N0B02.s2p | 1.212 / 1.221 / 1.392 | 42.2 / 63.5 / 53.2 | 12.28 |
| 1.0 | s2p_lqg | LQG15HS1N0B02.s2p | 1.212 / 1.221 / 1.392 | 42.2 / 63.5 / 53.2 | 12.28 |
| 1.8 | cc_hp | — | 1.805 / 1.824 / 2.016 | 47.2 / 59.6 / 46.6 | 16.77 |
| 1.8 | cc_cs | — | 1.803 / 1.813 / 1.911 | 27.7 / 39.6 / 45.4 | >20 |
| 1.8 | bracket | — | 1.81 / 1.849 / 2.291 | 19.9 / 19.5 / 15.7 | 11.85 |
| 1.8 | s2p_lqw | LQW15AN1N8C00.s2p | 1.416 / 1.401 / 1.434 | 24.1 / 34.2 / 51.7 | >20 |
| 1.8 | s2p_lqg | LQG15HS1N8B02.s2p | 1.987 / 2.059 / 3.722 | 27.6 / 42.8 / 24.4 | 7.46 |
| 3.0 | cc_hp | — | 3.009 / 3.043 / 3.388 | 56.8 / 75.7 / 69.0 | 16.24 |
| 3.0 | cc_cs | — | 3.012 / 3.059 / 3.546 | 43.7 / 56.8 / 52.6 | 14.01 |
| 3.0 | bracket | — | 3.029 / 3.14 / 4.665 | 19.8 / 19.1 / 12.8 | 9.18 |
| 3.0 | s2p_lqw | LQW15AN3N0B00.s2p | 2.606 / 2.617 / 2.747 | 68.2 / 86.9 / 51.1 | >20 |
| 3.0 | s2p_lqg | LQG15HS3N0B02.s2p | 3.081 / 3.172 / 4.916 | 33.4 / 48.0 / 25.2 | 8.39 |
| 6.2 | cc_hp | — | 6.258 / 6.48 / 9.503 | 62.0 / 68.4 / 33.7 | 9.32 |
| 6.2 | cc_cs | — | 6.251 / 6.443 / 8.899 | 46.9 / 55.8 / 35.5 | 9.98 |
| 6.2 | bracket | — | 6.325 / 6.827 / 23.241 | 19.6 / 18.2 / 5.2 | 6.38 |
| 6.2 | s2p_lqw | LQW15AN6N2B00.s2p | 5.751 / 5.8 / 6.671 | 59.6 / 62.6 / 58.3 | 14.06 |
| 6.2 | s2p_lqg | LQG15HS6N2B02.s2p | 6.243 / 6.914 / -47.462 | 29.5 / 35.8 / -3.4 | 5.23 |
| 22 | cc_hp | — | 22.554 / 24.836 / 218.538 | 44.3 / 38.5 / 2.0 | 5.73 |
| 22 | cc_cs | — | 22.538 / 24.744 / 177.14 | 39.3 / 34.7 / 2.4 | 5.82 |
| 22 | bracket | — | 23.66 / 32.625 / -13.486 | 18.6 / 13.4 / -32.7 | 3.39 |
| 22 | s2p_lqw | LQW15AN22NG00.s2p | 21.517 / 22.59 / 47.449 | 49.7 / 54.7 / 21.2 | 7.26 |
| 22 | s2p_lqg | LQG15HS22NG02.s2p | 23.201 / 49.658 / -4.67 | 22.6 / 12.2 / -48.5 | 2.5 |

| GJM15 file | C pF | SRF GHz | ESL nH | median ESR 0.7-6 GHz (ohm) |
|---|---|---|---|---|
| GJM1555C1HR50BB01.s2p | 0.5 | 13.22 | 0.29 | 0.297 |
| GJM1555C1H1R0BB01.s2p | 1.0 | 8.44 | 0.356 | 0.244 |
| GJM1555C1H1R1BB01.s2p | 1.1 | 8.24 | 0.339 | 0.239 |
| GJM1555C1H2R0BB01.s2p | 2.0 | 6.31 | 0.318 | 0.218 |
| GJM1555C1H5R1BB01.s2p | 5.1 | 3.86 | 0.334 | 0.167 |
| GJM1555C1H100FB01.s2p | 10 | 2.86 | 0.31 | 0.168 |
| GJM1555C1H220FB01.s2p | 22 | 1.98 | 0.294 | 0.166 |
| GJM1555C1H470FB01.s2p | 47 | 1.36 | 0.29 | 0.388 |

Three observations from this table matter for the tools:

* **At small L, the "same" nominal value differs by about ±20 % between
  vendors' S2P files.** The LQW15AN 1.8 nH file reads 1.40 nH and LQG15HS
  1.8 nH reads 2.0 nH. 1.0 nH (LQG15HS) reads 1.21 nH, and 3.0 nH (LQW15AN)
  reads 2.61 nH. Each vendor de-embeds to its own reference plane, and the
  pad-to-pad inductance on a real board adds a few tenths of a nH on top. The
  lte_mid and lora matches use 0.9–1.8 nH series parts, so this ambiguity is
  as large as the whole Q / SRF effect.
* **Multilayer inductors have their SRF near or inside the wifi5 band.**
  LQG15HS 2.2 nH has an SRF of 6.35 GHz, 3.0 nH 8.4 GHz and 6.2 nH 5.2 GHz.
  At 5.5 GHz a "3 nH" LQG15HS reads 4.9 nH.
* **Not every emitted BOM value can be bought in the high-Q capacitor
  series.** GJM15 steps in 0.1 pF below 10 pF, so 0.43 / 0.51 / 0.62 pF become
  0.4 / 0.5 / 0.6 pF. It stops at 47 pF, so a 75 pF pick is out of range.
  LQW15AN starts at 1.5 nH and has no 2.2 nH.

## Results

### 1. Gate verdicts, ideal vs real parts (emitted matches)


Cell: verdict, covered % / worst in-band dB. Sidecar rows use the full gate verdict; proxy rows the in-band bar only (the proxy sweep is not the gate's, so its passivity / resonance checks are not meaningful). **bold** = verdict differs from `ideal` on the same sweep.

| board | network (source→antenna) | gate Z | recorded gate | ideal | cc_hp | cc_cs | bracket | s2p_lqw | s2p_lqg |
|---|---|---|---|---|---|---|---|---|---|
| r4 lte_mid | 22nH shunt, 5.1pF series | proxy | REFUSED 91.6 / -4.84 | REFUSED 90.7 / -4.82 | REFUSED 88.8 / -4.57 | REFUSED 88.8 / -4.57 | REFUSED 88.6 / -4.57 | REFUSED 88.2 / -4.47 | REFUSED 91.3 / -4.96 |
| r4 wifi5 | 0.43pF series, 2.2nH shunt | proxy | PASS 100.0 / -11.28 | PASS 100.0 / -11.12 | **REFUSED** 97.0 / -9.98 | **REFUSED** 94.8 / -9.74 | **REFUSED** 77.3 / -8.28 | **REFUSED** 0.0 / -3.92 | **REFUSED** 0.0 / -3.92 |
| r5 lora | 10pF shunt, 0.91nH series | proxy | REFUSED 0.0 / -2.53 | REFUSED 0.0 / -2.53 | REFUSED 0.0 / -2.75 | REFUSED 0.0 / -2.74 | REFUSED 0.0 / -2.93 | REFUSED 0.0 / -3.70 | REFUSED 0.0 / -3.70 |
| r5 lte_low | 6.8nH shunt, 6.8pF series | proxy | REFUSED 26.3 / -0.45 | REFUSED 29.9 / -0.79 | REFUSED 31.9 / -1.17 | REFUSED 32.5 / -1.31 | REFUSED 35.0 / -1.76 | REFUSED 28.8 / -1.05 | REFUSED 31.6 / -1.40 |
| r5 lte_mid | 1.2nH series, 0.62pF shunt | proxy | REFUSED 96.4 / -5.57 | REFUSED 93.7 / -5.35 | REFUSED 94.6 / -5.46 | REFUSED 94.9 / -5.50 | REFUSED 95.5 / -5.57 | REFUSED 91.1 / -5.04 | REFUSED 91.1 / -5.04 |
| r5 wifi5 | 0.51pF series, 3nH shunt | proxy | PASS 100.0 / -13.71 | PASS 100.0 / -12.44 | PASS 100.0 / -12.25 | PASS 100.0 / -11.72 | PASS 97.2 / -10.00 | PASS 100.0 / -12.70 | **REFUSED** 87.4 / -8.92 |
| r6 lte_low | 6.2nH shunt, 8.2pF series | proxy | REFUSED 44.5 / -0.38 | REFUSED 40.9 / -0.27 | REFUSED 61.5 / -0.59 | REFUSED 61.8 / -0.69 | REFUSED 64.3 / -1.15 | REFUSED 38.5 / -0.52 | REFUSED 62.4 / -0.89 |
| r6 lte_mid | 1.8nH series, 1.1pF shunt | proxy | PASS 100.0 / -7.35 | PASS 100.0 / -7.04 | PASS 100.0 / -7.38 | PASS 100.0 / -7.40 | PASS 100.0 / -7.51 | PASS 100.0 / -7.82 | PASS 100.0 / -7.12 |
| r7 lte_low | 5.6nH shunt, 7.5pF series | proxy | REFUSED 24.3 / -0.30 | REFUSED 25.5 / -0.40 | REFUSED 28.4 / -1.02 | REFUSED 27.2 / -0.75 | REFUSED 29.4 / -1.22 | REFUSED 27.9 / -0.96 | REFUSED 27.9 / -0.96 |
| r8 lte_mid | 1nH series, 1.1pF shunt | proxy | PASS 100.0 / -6.74 | PASS 100.0 / -7.15 | PASS 100.0 / -7.53 | PASS 100.0 / -7.52 | PASS 100.0 / -7.72 | PASS 100.0 / -7.41 | PASS 100.0 / -7.41 |
| r9 wifi5 | 0.51pF series, 3nH shunt | sidecar | PASS 100.0 / -13.51 | PASS 100.0 / -13.51 | PASS 100.0 / -11.99 | PASS 100.0 / -11.55 | **REFUSED** 94.7 / -9.60 | PASS 100.0 / -14.57 | **REFUSED** 89.8 / -9.02 |
| r9 lte_mid | 1.6nH series, 1pF shunt | sidecar | REFUSED 96.9 / -5.63 | REFUSED 96.9 / -5.63 | REFUSED 99.3 / -5.92 | REFUSED 99.2 / -5.92 | **PASS** 100.0 / -6.08 | **PASS** 100.0 / -6.07 | REFUSED 98.9 / -5.89 |

The gate graded with real parts. `r4 wifi5` S2P uses GJM15 0.4 pF, because
there is no 0.43 pF in the series, and the LQG15HS 2.2 nH, because LQW15AN
has no 2.2 nH. That inductor's SRF is 6.35 GHz, inside reach of the band,
hence the 0 %.

### 2. Tuner view of the same networks, with the SR-2625 / SR-2763 robustness checks re-run through each model

Cell: covered % / worst dB (±3 % shift floor, `gain_min` in points; F =
FRAGILE, U = UNRELIABLE GAIN).

| board | recorded tuner | ideal | cc_hp | cc_cs | bracket | s2p_lqw | s2p_lqg |
|---|---|---|---|---|---|---|---|
| r4 lte_mid | 92.8 / -5.12 | 92.8 / -5.12 (±3 % min 79.1, gain_min +4.9) | 90.8 / -4.84 (±3 % min 77.2, gain_min +2.9) | 90.8 / -4.84 (±3 % min 77.2, gain_min +2.9) | 90.6 / -4.83 (±3 % min 77.0, gain_min +2.7) | 90.1 / -4.73 (±3 % min 76.5, gain_min +2.3) | 93.6 / -5.27 (±3 % min 79.7, gain_min +5.4) |
| r4 wifi5 | 100.0 / -10.48 | 100.0 / -10.48 (±3 % min 78.5, gain_min +97.1) | 87.3 / -8.92 (±3 % min 67.1, gain_min +84.2) | 84.7 / -8.65 (±3 % min 64.8, gain_min +81.7) | 66.0 / -7.32 (±3 % min 47.5, gain_min +63.3) | 0.0 / -3.48 (±3 % min 0.0, gain_min +0.0, U) | 0.0 / -3.48 (±3 % min 0.0, gain_min +0.0, U) |
| r5 lora | 100.0 / -11.01 | 100.0 / -11.01 (±3 % min 5.9, gain_min +15.9, F) | 100.0 / -11.13 (±3 % min 11.2, gain_min +54.2, F) | 100.0 / -11.11 (±3 % min 10.9, gain_min +53.7, F) | 76.3 / -8.44 (±3 % min 0.0, gain_min +13.6, F) | 69.0 / -7.79 (±3 % min 0.0, gain_min +0.0, FU) | 69.0 / -7.79 (±3 % min 0.0, gain_min +0.0, FU) |
| r5 lte_low | 27.5 / -0.42 | 27.5 / -0.42 (±3 % min 25.5, gain_min -18.0, U) | 29.4 / -0.77 (±3 % min 27.2, gain_min -15.9, U) | 29.8 / -0.90 (±3 % min 27.7, gain_min -15.4, U) | 32.3 / -1.32 (±3 % min 29.9, gain_min -12.8, U) | 26.6 / -0.70 (±3 % min 24.6, gain_min -18.9, U) | 29.1 / -1.02 (±3 % min 26.9, gain_min -16.2, U) |
| r5 lte_mid | 97.6 / -5.83 | 97.6 / -5.83 (±3 % min 83.4, gain_min +1.4) | 98.5 / -5.95 (±3 % min 84.2, gain_min +1.4) | 98.8 / -5.98 (±3 % min 84.4, gain_min +1.4) | 99.3 / -6.05 (±3 % min 84.9, gain_min +1.4) | 94.8 / -5.48 (±3 % min 80.8, gain_min -0.0, U) | 94.8 / -5.48 (±3 % min 80.8, gain_min -0.0, U) |
| r5 wifi5 | 100.0 / -12.45 | 100.0 / -12.45 (±3 % min 94.6, gain_min +100.0) | 100.0 / -10.44 (±3 % min 81.5, gain_min +98.8) | 97.8 / -10.06 (±3 % min 77.0, gain_min +94.6) | 78.0 / -8.54 (±3 % min 57.9, gain_min +75.3) | 100.0 / -13.13 (±3 % min 100.0, gain_min +100.0) | 73.5 / -7.87 (±3 % min 53.2, gain_min +71.3) |
| r6 lte_low | 63.4 / -0.44 | 63.4 / -0.44 (±3 % min 55.0, gain_min -3.5, U) | 66.0 / -0.80 (±3 % min 57.8, gain_min +17.5) | 66.3 / -0.90 (±3 % min 58.1, gain_min +17.8) | 69.1 / -1.40 (±3 % min 61.2, gain_min +20.4) | 53.8 / -0.69 (±3 % min 51.3, gain_min -5.8, U) | 67.0 / -1.11 (±3 % min 58.8, gain_min +18.5) |
| r6 lte_mid | 100.0 / -7.98 | 100.0 / -7.98 (±3 % min 96.5, gain_min +5.2) | 100.0 / -8.37 (±3 % min 98.8, gain_min +5.2) | 100.0 / -8.37 (±3 % min 98.7, gain_min +5.2) | 100.0 / -8.49 (±3 % min 100.0, gain_min +5.2) | 100.0 / -8.67 (±3 % min 97.1, gain_min +5.2) | 100.0 / -8.09 (±3 % min 100.0, gain_min +5.2) |
| r7 lte_low | 24.8 / -0.30 | 24.8 / -0.30 (±3 % min 23.0, gain_min -19.9, U) | 27.5 / -0.92 (±3 % min 25.5, gain_min -16.8, U) | 26.3 / -0.65 (±3 % min 24.5, gain_min -18.0, U) | 28.4 / -1.11 (±3 % min 26.4, gain_min -15.6, U) | 27.0 / -0.86 (±3 % min 25.0, gain_min -17.3, U) | 27.0 / -0.86 (±3 % min 25.0, gain_min -17.3, U) |
| r8 lte_mid | 100.0 / -7.29 | 100.0 / -7.29 (±3 % min 91.2, gain_min +10.7) | 100.0 / -7.66 (±3 % min 92.5, gain_min +10.7) | 100.0 / -7.65 (±3 % min 92.5, gain_min +10.7) | 100.0 / -7.84 (±3 % min 93.1, gain_min +10.7) | 100.0 / -7.57 (±3 % min 92.7, gain_min +10.7) | 100.0 / -7.57 (±3 % min 92.7, gain_min +10.7) |
| r9 wifi5 | 100.0 / -13.66 | 100.0 / -13.66 (±3 % min 100.0, gain_min +100.0) | 100.0 / -10.99 (±3 % min 88.2, gain_min +100.0) | 100.0 / -10.59 (±3 % min 83.4, gain_min +100.0) | 83.0 / -8.90 (±3 % min 63.0, gain_min +80.4) | 100.0 / -13.81 (±3 % min 100.0, gain_min +100.0) | 79.3 / -8.33 (±3 % min 59.0, gain_min +77.1) |
| r9 lte_mid | 100.0 / -6.57 | 100.0 / -6.57 (±3 % min 87.8, gain_min +12.1) | 100.0 / -6.91 (±3 % min 89.7, gain_min +12.1) | 100.0 / -6.91 (±3 % min 89.6, gain_min +12.1) | 100.0 / -7.09 (±3 % min 90.6, gain_min +12.1) | 100.0 / -7.10 (±3 % min 90.0, gain_min +12.1) | 100.0 / -6.87 (±3 % min 89.7, gain_min +12.1) |

### 3. What each model is worth as an antenna-plane impedance error, and what it dissipates

The ideal network is inverted on the real-part Z_in(f0); the result is
compared with the tuner's `ROBUST_Z_OHM` = 2.5 Ω.

| board | cc_hp | cc_cs | bracket | s2p_lqw | s2p_lqg |
|---|---|---|---|---|---|
| r4 lte_mid | 2.96 | 2.99 | 3.38 | 3.85 | 1.59 |
| r4 wifi5 | 24.9 | 27.26 | 40.85 | 71.5 | 71.5 |
| r5 lora | 1.94 | 1.93 | 3.55 | 3.73 | 3.73 |
| r5 lte_low | 2.03 | 2.17 | 3.54 | 2.46 | 2.4 |
| r5 lte_mid | 0.49 | 0.5 | 0.6 | 3.12 | 3.12 |
| r5 wifi5 | 28.83 | 30.75 | 48.46 | 20.91 | 46.58 |
| r6 lte_low | 2.02 | 2.11 | 3.54 | 2.25 | 2.32 |
| r6 lte_mid | 1.82 | 1.77 | 2.38 | 7.07 | 2.1 |
| r7 lte_low | 2.47 | 2.06 | 3.51 | 2.35 | 2.35 |
| r8 lte_mid | 1.64 | 1.48 | 2.41 | 1.28 | 1.28 |
| r9 wifi5 | 31.03 | 32.99 | 52.02 | 21.27 | 48.42 |
| r9 lte_mid | 1.45 | 1.4 | 1.91 | 6.46 | 1.44 |

Network dissipation, P_load / P_in of the two parts alone, in dB at f0 /
worst in band:

| board | cc_hp | cc_cs | bracket | s2p_lqw | s2p_lqg |
|---|---|---|---|---|---|
| r4 lte_mid | 0.04 / 0.07 | 0.04 / 0.07 | 0.07 / 0.11 | 0.03 / 0.05 | 0.04 / 0.06 |
| r4 wifi5 | 0.20 / 0.23 | 0.12 / 0.14 | 0.38 / 0.43 | 0.23 / 0.24 | 0.23 / 0.24 |
| r5 lora | 0.29 / 0.31 | 0.26 / 0.28 | 0.50 / 0.53 | 0.23 / 0.24 | 0.23 / 0.24 |
| r5 lte_low | 0.15 / 2.35 | 0.20 / 3.04 | 0.33 / 4.51 | 0.14 / 2.54 | 0.22 / 3.88 |
| r5 lte_mid | 0.02 / 0.03 | 0.04 / 0.06 | 0.07 / 0.11 | 0.03 / 0.05 | 0.03 / 0.05 |
| r5 wifi5 | 0.08 / 0.08 | 0.09 / 0.09 | 0.25 / 0.25 | 0.13 / 0.13 | 0.13 / 0.13 |
| r6 lte_low | 0.17 / 2.24 | 0.20 / 2.74 | 0.36 / 4.44 | 0.14 / 2.28 | 0.23 / 3.69 |
| r6 lte_mid | 0.04 / 0.04 | 0.06 / 0.06 | 0.12 / 0.12 | 0.06 / 0.06 | 0.06 / 0.07 |
| r7 lte_low | 0.36 / 4.56 | 0.21 / 3.04 | 0.41 / 5.13 | 0.26 / 4.30 | 0.26 / 4.30 |
| r8 lte_mid | 0.03 / 0.04 | 0.02 / 0.03 | 0.07 / 0.07 | 0.03 / 0.04 | 0.03 / 0.04 |
| r9 wifi5 | 0.08 / 0.08 | 0.09 / 0.09 | 0.25 / 0.26 | 0.13 / 0.13 | 0.13 / 0.14 |
| r9 lte_mid | 0.04 / 0.04 | 0.06 / 0.06 | 0.10 / 0.11 | 0.04 / 0.04 | 0.04 / 0.05 |

The lte_low in-band maxima of 2–5 dB occur at the band edge, where the match
is far from matched and the shunt-L current is high. The matched lte_mid
boards lose at most 0.12 dB, and wifi5 loses 0.08–0.43 dB.

### 4. Pad and via sensitivity (ideal parts, on the gate sweep)

Cell: verdict, covered % / worst dB, and the antenna-plane |ΔZ|. **bold** =
the verdict differs from the no-pad row. The rule is the same as in §1: full
verdict on the sidecar rows (r9), in-band bar on the proxy rows.

| board (ideal parts) | no pads | pad 0.04 pF | pad 0.1 pF | pad 0.3 pF | via 0.7 nH | pad 0.04 pF + via 0.7 nH |
|---|---|---|---|---|---|---|
| r4 lte_mid | REF 90.7 / -4.82 | REF 93.2 / -5.20 (3.3 Ω) | REF 97.8 / -5.84 (8.2 Ω) | **PASS** 100.0 / -9.18 (22.3 Ω) | REF 90.8 / -4.84 (0.3 Ω) | REF 93.3 / -5.22 (3.6 Ω) |
| r4 wifi5 | PASS 100.0 / -11.12 | **REF** 74.6 / -7.31 (33.0 Ω) | **REF** 20.5 / -4.14 (65.9 Ω) | **REF** 0.0 / -0.87 (117.3 Ω) | **REF** 74.2 / -7.52 (37.0 Ω) | **REF** 36.9 / -5.19 (57.9 Ω) |
| r5 lora | REF 0.0 / -2.53 | REF 0.0 / -2.54 (0.1 Ω) | REF 0.0 / -2.55 (0.3 Ω) | REF 0.0 / -2.60 (1.1 Ω) | REF 0.0 / -2.97 (5.6 Ω) | REF 0.0 / -2.98 (5.8 Ω) |
| r5 lte_low | REF 29.9 / -0.79 | REF 30.3 / -0.80 (0.3 Ω) | REF 31.1 / -0.81 (0.7 Ω) | REF 34.0 / -0.87 (1.9 Ω) | REF 33.3 / -0.92 (1.9 Ω) | REF 33.8 / -0.93 (2.1 Ω) |
| r5 lte_mid | REF 93.7 / -5.35 | REF 97.6 / -5.83 (4.0 Ω) | **PASS** 100.0 / -6.66 (10.0 Ω) | **PASS** 100.0 / -10.47 (27.8 Ω) | REF 95.3 / -5.56 (1.5 Ω) | **PASS** 99.5 / -6.07 (5.5 Ω) |
| r5 wifi5 | PASS 100.0 / -12.44 | **REF** 88.2 / -8.82 (34.5 Ω) | **REF** 41.9 / -5.11 (70.1 Ω) | **REF** 0.0 / -1.13 (104.8 Ω) | PASS 100.0 / -10.60 (23.4 Ω) | **REF** 72.9 / -7.28 (52.7 Ω) |
| r6 lte_low | REF 40.9 / -0.27 | REF 42.6 / -0.28 (0.3 Ω) | REF 45.7 / -0.28 (0.6 Ω) | REF 59.3 / -0.31 (1.9 Ω) | REF 59.5 / -0.33 (2.0 Ω) | REF 59.5 / -0.33 (2.2 Ω) |
| r6 lte_mid | PASS 100.0 / -7.04 | PASS 100.0 / -7.62 (4.1 Ω) | PASS 100.0 / -8.41 (10.6 Ω) | PASS 100.0 / -8.82 (32.0 Ω) | PASS 100.0 / -7.71 (5.5 Ω) | PASS 100.0 / -8.29 (9.8 Ω) |
| r7 lte_low | REF 25.5 / -0.40 | REF 25.9 / -0.40 (0.2 Ω) | REF 26.5 / -0.41 (0.5 Ω) | REF 28.8 / -0.44 (1.6 Ω) | REF 29.4 / -0.50 (2.1 Ω) | REF 29.8 / -0.50 (2.3 Ω) |
| r8 lte_mid | PASS 100.0 / -7.15 | PASS 100.0 / -7.56 (3.4 Ω) | PASS 100.0 / -7.99 (8.8 Ω) | PASS 100.0 / -7.30 (27.2 Ω) | PASS 100.0 / -7.93 (4.2 Ω) | PASS 100.0 / -8.21 (7.8 Ω) |
| r9 wifi5 | PASS 100.0 / -13.51 | **REF** 97.1 / -9.71 (34.1 Ω) | **REF** 37.2 / -5.35 (70.1 Ω) | **REF** 0.0 / -1.06 (103.5 Ω) | PASS 100.0 / -11.66 (23.4 Ω) | **REF** 78.5 / -7.80 (52.9 Ω) |
| r9 lte_mid | REF 96.9 / -5.63 | **PASS** 99.9 / -6.00 (4.2 Ω) | **PASS** 100.0 / -6.46 (10.7 Ω) | **PASS** 100.0 / -6.41 (31.5 Ω) | **PASS** 100.0 / -6.28 (4.5 Ω) | **PASS** 100.0 / -6.61 (8.7 Ω) |

The same sweep with the S2P parts (`s2p_lqw`) is in the JSON (`pads`) and in
`tables.py`'s full output. It gives the same picture: at 0.04 pF, r5 and r9
wifi5 hold through S2P (−10.5 / −11.0 dB) but fail with the via added.

### 5. Unmatched boards: the synthesizer's pick, graded on the gate's own sweep

These are the round-9 sidecar boards that were not emitted with a match. The
network is the SR-95 synthesizer's top buildable pick from the tuner sweep.

| board | pick | gate Z | bare | ideal | cc_hp | cc_cs | bracket | s2p_lqw | s2p_lqg |
|---|---|---|---|---|---|---|---|---|---|
| r9 lora | 75pF series, 43nH shunt | sidecar | PASS 100.0 % / -15.00 | PASS 100.0 % / -17.19 | PASS 100.0 % / -16.76 | PASS 100.0 % / -16.75 | PASS 100.0 % / -16.70 | PASS 100.0 % / -15.72 | PASS 100.0 % / -16.60 |
| r9-rerun ble | 0.43pF shunt, 6.8pF series | sidecar | PASS 100.0 % / -10.57 | PASS 100.0 % / -13.16 | PASS 100.0 % / -12.57 | PASS 100.0 % / -12.57 | PASS 100.0 % / -12.17 | PASS 100.0 % / -12.71 | PASS 100.0 % / -12.71 |
| r9-rerun lte_low | 0.51pF shunt, 6.2pF series | sidecar | REFUSED 28.2 % / -1.30 | REFUSED 22.6 % / -0.60 | REFUSED 23.1 % / -0.65 | REFUSED 23.1 % / -0.65 | REFUSED 23.3 % / -0.67 | REFUSED 23.1 % / -0.63 | REFUSED 23.1 % / -0.63 |

No verdict flips, and every worst-dB move is at most 1.5 dB. ble and lora pass
bare and stay PASS under every model. lte_low is refused under all of them,
and its "match" loses coverage, as `loses_coverage` (SR-2775) already reports.

### 6. Would the synthesizer pick differently through real-part models?

For each of the 24 distinct (scenario, pick) cases, the search ran over the
ideal candidates' topologies, with each value moved up to 3 E24 steps, graded
through each model on the tuner sweep. "Ideal-best" is that same search
through the `ideal` model.

* The best pair through a real model differs from the ideal-best in **86 of
  120** case×model combinations, usually by 1–2 E24 steps.
* In **101 of 120** combinations the ideal-best network loses at most 4.2
  points of coverage through the real model (median 0 points, 0.18 dB).
  Retuning the values does not matter there.
* It matters in **19 combinations**:
  * wifi5. r4 wifi5 through the S2P models goes from 0 % to 100 % with
    0.36 pF + 2.4 nH. r5 wifi5 through LQG15HS goes from 72 % to 100 %.
  * lora (915 MHz, Z(f0) ≈ 5 + 9j Ω, a Q ≈ 3 transformation). r5 lora through
    the S2P models goes from 57 % to 100 % with 8.2 pF + 1.2 nH.
  * r7 lte_low under the lossy bracket only.
* **The pitfall: the search can buy coverage by burning power.** Through the
  bracket model, the r7 lte_low "best" reaches 57 % at 3.9 dB of in-band
  loss, and the r5 lte_low best reaches 72 % at up to 4.5 dB. The search
  ranks on |S11|, which treats a resistor as a match. A real-part search has
  to rank on delivered power, 1 − |Γ|² times the network efficiency, or cap
  the dissipation.
* An aside: **the ideal neighbourhood search itself beats the exact-at-f0
  pick** on most band objectives. For r6 lte_mid, 1.8 nH + 1.5 pF reaches
  −10.70 dB worst-in-band against −7.98 dB for the emitted 1.8 nH + 1.1 pF.
  For r5 lte_low it reaches 39.8 % against 27.5 %. That is a separate lever,
  band-aware value selection. It is bigger than the parasitics below 2.5 GHz,
  and it is out of scope here.

## Does the existing robustness margin absorb it?

* **0.7–2.2 GHz (lte_low, lte_mid, lora): mostly yes.**
  * The parametric models are worth 0.5–3.9 Ω of antenna-plane error. That is
    the scale of `ROBUST_Z_OHM` = 2.5 Ω, and those models flip nothing.
  * The one flip (r9 lte_mid) is a board already within 0.4 dB of the bar,
    which is inside the proxy and tuner-vs-gate noise.
  * The S2P models reach 6–7 Ω on r6 / r9 lte_mid. That comes from LQW15AN's
    1.8 / 1.6 nH files reading about 20 % low, which is the value-definition
    ambiguity, not loss.
  * lora's Q ≈ 3 match was already flagged FRAGILE by SR-2625 under ideal
    parts.
* **5.15–5.85 GHz (wifi5): no.**
  * The models are worth 21–72 Ω. ±3 % in frequency never moves the
    effective element values the way an SRF does: the real "3 nH" reads
    3.4–4.9 nH at 5.5 GHz.
  * The tuner's robustness check passed r4 wifi5 under ideal parts, with a
    78.5 % shift floor, gain held, and not fragile. The real parts take it to
    0–87 %.
  * A 0.04 pF pad alone flips all three wifi5 boards.
* **The robustness flags themselves move under real parts.**
  * r4 wifi5 becomes UNRELIABLE GAIN under the S2P models, so `emit_match`
    would have left it bare.
  * r5 lte_mid becomes UNRELIABLE GAIN under S2P, with gain_min −0.0.
  * r6 lte_low loses its UNRELIABLE GAIN flag under four of the five models.

## Recommendation

**Implement a small in-house parasitic cascade. Do not adopt scikit-rf.**

* **scikit-rf (BSD-3-Clause) is not needed for the arithmetic.**
  * The cascade the tools need is 15 lines, and it matched scikit-rf to
    3e-12 Ω on every board here.
  * The only thing scikit-rf adds is Touchstone parsing. Murata forbids
    redistributing its files, so we could not ship a part library built on
    them anyway.
  * Coilcraft publishes its S2P as the output of the same lumped model this
    study used, so a parametric table is that S2P.
  * scikit-rf 2.3.0 pulls **pandas (81 MB) and scipy (109 MB) as hard runtime
    dependencies**. The `kicad-mcp` runtime has neither today: scipy is only
    in `[dev]`, and pandas is absent.
  * If we ever accept a user's S2P, a 2-port RI/MA/DB Touchstone reader is
    about 40 lines. Alternatively, scikit-rf could be an *optional* import
    behind a `[rf]` extra.
* **Doing nothing is not safe at 5 GHz.**
  * Ideal parts certified wifi5 boards that a typical multilayer inductor, or
    a 0.04 pF pad, turns into a REFUSED. 8 of the 15 wifi5 part-model
    combinations flip, and all three wifi5 boards flip with the realistic pad
    alone.
  * Below about 2.5 GHz the current margins hold, and the bigger lever there
    is band-aware value selection (§6).

The follow-up issue (filed alongside this PR) carries this design:

1. **`parts_model` option** on `openems_synthesize_ifa` / `lumped_match` and
   on the gate's `match: "lumped"`. It takes `"ideal"` (today's behaviour) or
   `"typical_0402"`:
   * L: the Coilcraft 0402HP equivalent-circuit table, nearest row with L
     scaled to nominal.
   * C: C + 0.32 nH + 0.22 Ω.
   * The emitted footprint's pad C at each node (0.04 pF on the reference
     stack, computed from the stackup) and the shunt part's ground-via L.

   A user-supplied S2P per part could be added later. Start it in report-only
   mode: grade the network under both models and report both.
2. **A new flag, `REAL-PART SENSITIVE`.** It is raised when the ideal and
   typical verdicts differ, when the antenna-plane equivalent |ΔZ| at f0
   exceeds `ROBUST_Z_OHM`, or when any part's SRF is below 1.5 × the band's
   top edge. Under `emit_match`, a sensitive network is left off, like
   FRAGILE.
3. **Synthesizer search through the model.** Neighbourhood E24 search, ranked
   on delivered power (mismatch × network efficiency), with the dissipation
   reported. Never rank on |S11| alone through a lossy model.
4. **Value realism.** Snap capacitors below 10 pF to the 0.1 pF grid that
   high-Q 0402 C0G parts actually come in, and say so in the BOM line.

## Reproducing

The scripts are in `kicad_mcp/scripts/real_part_match_3394/`:

* `parts.py`: the models.
* `experiment.py`: discovers the boards, runs the cascades, the gate and
  tuner grades, the robustness checks, the pad sweep and the search, and
  writes JSON.
* `tables.py`: prints these tables from that JSON.

```
python -m venv /tmp/rpm && /tmp/rpm/bin/pip install scikit-rf
echo "$PWD/kicad_mcp/.venv/lib/python3.12/site-packages" \
  > /tmp/rpm/lib/python3.12/site-packages/zz_repo.pth      # numpy, networkx …
export PYTHONPATH=$(ls -d packages/*/src | tr '\n' :)
export MURATA_S2P_DIR=<dir with lqw15an/ lqg15hs/ gjm/Temperature_compensating/1005_0402/>
/tmp/rpm/bin/python kicad_mcp/scripts/real_part_match_3394/experiment.py out.json   # ~15 s
/tmp/rpm/bin/python kicad_mcp/scripts/real_part_match_3394/tables.py out.json
```

The run needs the eval caches under `~/.cache/kicad-mcp-evals/round*_runs/`
(this box). Without `MURATA_S2P_DIR`, the two `s2p_*` columns read n/a.
