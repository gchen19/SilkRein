# openEMS / antenna — what to do next

**2026-08-25.** Replaces `openems_next_kickoff_2026-08-24.md`, whose ranked
list had exactly one open physics lane left. It is now measured and on a PR:

| item | landed as | state |
|---|---|---|
| SR-593 dielectric loss: coupon A/B + loss threaded to the antenna path | PR SR-1180 | open, CI green |

`SR-584` (chip antennas, tracking umbrella) and `SR-562` (evals S-param mask,
`deferred`/`priority:low`) are unchanged and correctly parked.

## 1. The state of the physics

* **The default loss model is the wrong *shape*, and now the code says so.**
  SR-593's FDTD coupon A/B (shipped 50 Ω coupon, FR4 Dk 4.4 / Df 0.02, fit at
  5 GHz, dielectric loss only): `constant_kappa` returns a frequency-**FLAT**
  α_d — 14.4 → 14.7 dB/m over 1–10 GHz — against a closed form that runs
  3.00 → 30.03. That is **+380 % at 1 GHz and −51 % at 10 GHz**; the single
  Debye pole reads −62 % / −14 %; the 8-pole Djordjević fit tracks to ≤ 18 %
  across the decade. `debye.tan_delta_profile` predicts each of those FDTD
  errors to within a few points from pure math, and now ships inside every
  lossy result (`loss_model.tan_delta_profile`, caveat echoed into
  `warnings`).
* **The antenna path is no longer hard-lossless.** `simulate_ifa` built
  `AddMaterial("substrate", epsilon=eps_r)` unconditionally and
  `simulate_ports` never forwarded `export_to_csxcad`'s loss parameters, so
  every η_rad and every SR-767 verdict on record was lossless. Both carry the
  knobs now, pinned at the band centre (f0 for the gate's 0.55–1.45 window)
  rather than a hard-coded 5 GHz.
* **What FR4 costs the SR-744 antenna, measured.** Its converged 915 MHz coarse
  fold, lossless → tan δ 0.02: η_rad **0.9987 → 0.8700** (the closeout's
  "η_rad 0.99 (lossless)" was 15 % high), realized gain **0.827 → 0.389 dBi**,
  directivity unchanged — loss burns power, it does not reshape the pattern.
* ⚠ **And the match gets BETTER.** R at resonance walks 38.9 → 42.6 Ω *toward*
  the 50 Ω port on an under-matched antenna, so mismatch η rises 0.789 → 0.819,
  |S11| at f0 deepens 0.67 dB and the −10 dB bandwidth widens 19 %. **A
  lossless gate is not the conservative choice** — it is optimistic about
  efficiency and *pessimistic about the |S11| it actually grades*. That is
  SR-1182 below, and it is the most consequential thing this session found.
* ⚠ **The two lossy models disagree by 4 points of η_rad on the same antenna,
  and tan δ does not explain it.** `djordjevic` came back 0.8288 / 0.090 dBi
  where `constant_kappa` read 0.8700 / 0.389 dBi — yet at the 884 MHz
  resonance `constant_kappa` presents 3.5 % MORE loss (0.02070 vs 0.02001) and
  Re ε differs by only −0.1 %. The sign is backwards for the obvious cause.
  One confounder is identified (every far-field metric is computed at f0 while
  both arms resonate ~30 MHz below it, and their resonances differ by 2 sweep
  bins) and one is not. **Do not read "the tan δ profiles agree over a narrow
  window" as "the answers agree"** — that inference is exactly what this arm
  refutes, and it is the argument the antenna default rests on. Filed as
  SR-1183.

## 2. Ranked — what remains

| # | work | why / status | cost |
|---|---|---|---|
| **SR-1182** | the SR-767 gate grades \|S11\| on a lossless laminate | `needs-decision`. Measured above: the bias runs **both** ways — an under-matched antenna is graded harder than reality (a wrong REFUSE), an over-matched one easier (a wrong PASS, and `export_fab_package` only *errors* on REFUSED). The stackup already carries Dk/Df per layer and `constant_kappa` is nearly free over an antenna's window, so the change is cheap; the cost is re-gating every recorded verdict. **Also fix the staleness check**: sidecars are keyed by board SHA-256, so a recipe change does not invalidate them, and a lossless verdict is not comparable to a lossy one. | small + a decision |
| **SR-1183** | the two lossy models disagree by 4 points of η_rad | The measurement above, unexplained. It matters because the *reason* `constant_kappa` is the antenna default is that the models agree over a narrow window — and on the answer they do not. Step 1 is cheap: re-run the three arms tuned to their own resonances (or evaluate the far field at each arm's f_res instead of a common f0) to remove the detuning confounder. If a gap survives, isolate it on a structure with a closed-form answer (the SR-583 patch or the dipole) rather than against each other. | small → medium |
| **SR-1181** | the antenna rig's radiator is PEC | The other missing loss term. `_build_ifa` draws every conductor with `AddMetal`; `simulate_ifa` has no `copper_conductivity_s_per_m` at all, so even a lossy-substrate η_rad is still an upper bound. A meandered sub-GHz IFA is the worst case — small R_rad (SR-744 measured 2.5–4.5 Ω on straight 868 MHz arms, 23.6 Ω ceiling on the tight fold), long narrow copper — and on the shipped coupon α_c is the *larger* term below ~2 GHz (6.51 vs 2.98 dB/m at 1 GHz). Copy `simulate_microstrip`'s `AddConductingSheet` branch; re-measure SR-744 on the (PEC \| σ) × (lossless \| tan δ) grid so the two terms are attributed separately. | medium |
| SR-590 | FEXT unmodelled; the envelope check never refuses | A gate that writes router constraints without asserting its thing — `enhancement`-labelled but `bug`-shaped by this repo's own rule. The EM solver is the oracle; SR-590's memo already records IPC being wrong by 24–351 %. | medium |
| SR-1177 | 20 `test_openems_*` modules bare-skipif their bindings guard | CI hygiene, finishes the SR-1112 sweep. Mechanical, and it is what makes "skipped" honest on a box without bindings. | small |
| SR-1106 | no MCP tool can author a copper keepout / rule area | The SR-767 static rules C1–C3 grade a keepout **no tool can create**, so an agent cannot fix a board the gate refuses. Blocks the antenna loop closing end-to-end. | medium |
| SR-584 / SR-1100 | chip antennas | tracking umbrella + the catalog lane — unchanged | — |
| SR-562 | evals S-param mask | `deferred`/`priority:low` — authoring the mask IS the research; correctly parked | — |

**Nightly `openems-solver`:** the tier grew again — SR-593 adds the coupon A/B
(4 solves, ~50–85 s wall depending on box load). SR-1047's five-green counter is
unaffected by new tests' teething.

## 3. Sharp edges added this session — do not re-derive

* ⚠ **A 10 mm coupon is degenerate, not merely small.** `eps_th018_L10`
  de-embeds to **+27 dB |S21|** — an active two-port, because the two MSL
  ports' measurement planes land on top of each other. The first two-length
  differential of this session was built on it and produced α of 214 dB/m.
  **Check the lossless arm reads ≈ 0 dB before dividing any deficit by a
  length.**
* ⚠ **The de-embedded span is (2/3)·L**, not L — `add_msl_port_pair` sets each
  measurement plane `half_len/3` in from its end. Using L scales every α by
  0.67, which would have made `constant_kappa` read 30 % low at its own fit
  frequency. That check — constant-κ against its own known answer — is the
  cheapest calibration of the rig there is, and it landed at −1 % on two
  independent fixtures.
* ⚠ **The Djordjević band defaults to a decade centred on the fit frequency.**
  Points outside it droop (that is the −18 % at 1 GHz for a 5 GHz fit, since
  the pole span starts at 1.581 GHz). Name `df_band_hz` when the band you care
  about is wider or off-centre; `n_poles` has a floor (SR-1110).
* ⚠ **A dispersive material is expensive**: the 8-pole arm ran 40 s where the
  lossless arm ran 9 s on the same 106 k-cell coupon (the engine drops to fewer
  threads). Budget for it in sweeps; `constant_kappa` is nearly free and is
  adequate over an antenna's ±45 % window *on tan δ* (82 % worst-case error
  there against 400 % over a decade) — though see SR-1183 for why that is not
  the same as being adequate on the answer.
* ⚠ **`antenna_gate(recipe={...})` reaches every `simulate_ports` knob** —
  `recipe_for` splats with no whitelist. Loss needed no new gate parameter.
* ⚠ **The lint RATCHET is a separate gate from `ruff check`.** Plain ruff was
  green on this branch while the ratchet found 25 added findings across 7
  rules — including `PLR0915` firing because a *function grew past 50
  statements*. Run `python .github/lint_ratchet.py --vs-base origin/main`
  before pushing, not after CI says lint failed.

## 4. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/debye.py` | `tan_delta_profile` (the instrument), the three fits, `MAX_POLE_SPACING_DECADES` |
| `kicad_mcp/openems/run.py` | `_band_centre_hz`, the loss threading through `_prepare_sim` / `simulate_ports` / `simulate_net` |
| `kicad_mcp/openems/ifa.py` | `_substrate_material`, `_ifa_loss_model`, `_resolved_dims` |
| `kicad_mcp/openems/antenna_gate.py` | `_loss_caveat`, `RECIPE_DEFAULTS` — SR-1182's ground |
| `design/openems_593_substrate_loss_2026-08-25.md` | the coupon A/B, the SR-744 lossy re-measure, the rig traps |
| `design/openems_1127_rig_calibration_2026-08-23.md` | rig attribution + polish walks + gate verdicts |
| `design/openems_1094_limb_aware_tap_2026-08-24.md` | tap mechanism + the saturation verdict |
| `design/openems_585_edge_straddle_cap_2026-08-24.md` | the factor ladder + the cap re-key |
