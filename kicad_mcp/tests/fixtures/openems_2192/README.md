# SR-2192 — recorded |S11| sweeps from the 2026-10-21 antenna eval

Each file is `{f_hz, s11_db, re_z_ohm, im_z_ohm}` read off the solve's own
`port_ut_1` / `port_it_1` time series (openEMS LumpedPort arithmetic:
`u_inc = ½(U + I·Z0)`, `S11 = (U − u_inc)/u_inc`, `Z = U/I`), down-sampled to
the band of interest. They are the numbers the eval computed by hand because
the tools reported no coverage; the tests in `test_openems_2192_band_coverage.py`
pin that the shared helper reproduces them.

| file | solve | board | band / bar | hand result |
|---|---|---|---|---|
| `E_lora_915_iter1_sweep.json` | E `sim_t0_i1` (best, −10.21 dB at f0, R 94.6 Ω) | 6-limb fold, 60 × 90 mm, 915 MHz | 902–928 MHz at −10 dB | 902–906 MHz uncovered (−9.83 dB at 902) |
| `C_lte_mid_iter2_sweep.json` | C `sim_t0_i2` (best, −12.54 dB at f0) | straight, 40 × 80 mm, 1.94 GHz | 1.710–2.170 GHz at −6 dB | 1.8048–2.0885 GHz covered (284 of 460 MHz) |
| `A_ble_2g4_iter3_sweep.json` | A `sim_i3` (run 1 best, 50 + j35 Ω at f0) | straight 0.6 mm, 20 × 35 mm, 2.44 GHz | 2.400–2.4835 GHz at −10 dB | nothing covered; X = +35 Ω at f0 |
