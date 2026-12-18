# Layer-2 motif gap review (2026-12-16)

A review of the sch_gd Layer-2 motif library
(`packages/silkroute-schematic/src/silkroute/schematic/authoring/sch_gd/layer2_templates/`):
what it recognizes, which common textbook sub-circuits it misses or claims
wrongly, and eight hand-authored reference specs built into real KiCad
schematics as evidence.

Read against: commit `4e3e7ca`. Nothing outside this folder was changed.
Issues #198 and #191 and PRs #214 and #216 are open. PR #216 adds the
`opamp_mfb` motif and the Sallen-Key high-pass pose. Here those count as
**in flight**, not missing.

## How the evidence was produced

For each folder:

1. `spec.json` was written in the `hand_authored_references/opamp_sallen_key/spec.json`
   format. Every pin number was checked against `/usr/share/kicad/symbols`, with
   `extends` resolved:
   - `Amplifier_Operational:OPA197xD` extends `OPA333xxD`, single unit: 2=−IN, 3=+IN,
     6=OUT, 7=V+, 4=V−; 1, 5 and 8 are `no_connect`.
   - `Device:D` / `Device:D_Zener` / `Device:D_Schottky`: 1=K, 2=A.
   - `Device:Q_NPN`: pads B/C/E.
   - `Comparator:LM393`: unit 1 is 1=OUT (open_collector), 2=−, 3=+; unit 3 is 8=V+, 4=V−.
2. Each spec was built with `build_project(spec, out_dir, project_name=name)` at
   defaults.
3. `kicad-cli sch erc --severity-all` was run on the emitted `.kicad_sch`.
4. The schematic was rendered with `silkroute.core.rendering.render_schematic(...,
   crop=True)`, and every render was looked at.

When the default build refused (`strict_net_merge`), it was re-run with
`strict_net_merge=False` so that `layer2` and ERC could still be recorded. The
refusal text is in `build_result.json`.

Each folder holds:

- `spec.json`: the source of truth.
- `<name>.kicad_sch` and `<name>.kicad_pro`: the current solver's output, to open in KiCad
  and redraw by hand into the textbook pose.
- `<name>.png`: the render.
- `erc.json`
- `build_result.json`: `layer2.engaged` and `fell_back_to_generic`, the ERC
  summary, the netlist partition and the lethal-defect items.

The `.kicad_pcb`, lock and reuse sidecars were dropped.

**`twin_t_notch/twin_t_notch.kicad_sch` is electrically WRONG.** Net NOTCH_IN is
open at C1.1. That is the t_filter bug described under gap 3. Use `spec.json` as
the reference, and reconnect C1.1 when you redraw it.

## 1. Inventory: registered motifs (48, registration order from `__init__.py`)

`recognizers_tried: 48` in every build matches this list.

| class | motifs |
|---|---|
| op-amp linear stages | `opamp_buffer`, `opamp_noninverting`, `opamp_inverting`, `opamp_summing`, `opamp_difference`, `instrumentation_amp` (3-op-amp), `opamp_integrator` (incl. leaky), `opamp_differentiator`, `transimpedance_amp` |
| active filters | `opamp_sallen_key` (unity-gain LP only today; HP pose + `opamp_mfb` in flight, PR #216) |
| passive filters | `rc_lowpass`, `rc_highpass`, `rc_snubber`, `ferrite_bead_pi` (C-L-C / C-FB-C), `t_filter` (L-C-L / R-C-R), `lc_output_filter` |
| comparators / references / bias | `hysteresis_comparator` (Schmitt, Comparator:* gate), `window_comparator`, `tl431_shunt_ref`, `bias_string`, `wheatstone_bridge` |
| discrete transistor stages | `mosfet_low_side_switch`, `mosfet_high_side_switch`, `source_follower`, `common_source_amp`, `current_source`, `push_pull_output`, `level_shifter`, `cross_coupled_pair` (the `current_mirror` module is a lever, not a registered motif) |
| power / regulator | `decoupler`, `bypass_rail` (opt-in), `compensation_network`, `bootstrap_cap`, `fb_divider`, `multi_channel_repeat`, `vdda_supply_filter`, `mcu_internal_regulator` |
| timing / clocks | `oscillator` (crystal + load caps), `timer_555` (astable posed, PWM recognize-only), `por_rc` |
| MCU periphery | `boot_strap`, `led_indicator`, `qspi_flash`, `debug_header`, `i2c_pullup_pair` (recognize-only), `usb_front_end`, `quad_ic_carrier` (opt-in) |
| user | `user_pose` (spec `draw` field) |

Modules in the folder that are not registered motifs (levers and helpers):
`comb`, `coupled_mirror`, `connector_ic`, `current_mirror`, `lane_arbiter`,
`fb_lane`, `lane_open`, `pose_corridor`, `pose_dsl`, `primitive`, `reserved`,
`user_pose_knee`.

**Hand-authored references** (`kicad_mcp/tests/datasets/hand_authored_references/`,
106 folders). The analog ones are:

- Op-amp stages: `opamp_{buffer,inverting,inverter,noninverting,difference,summing,integrator,differentiator,sallen_key}`,
  `instrumentation_amp`, `transimpedance_amp`.
- Comparators, references and bias: `hysteresis_comparator`, `window_comparator`,
  `wheatstone_bridge(_rail)`, `tl431_shunt_ref`, `series_vref`, `vref_caps`,
  `bias_string`.
- Discrete transistor stages: `bjt_current_mirror`, `diff_pair_mirror`, `current_source`,
  `common_source_amp`, `source_follower`, `push_pull_output`, `level_shifter`,
  `mosfet_*`, `back_to_back_fet`.
- Timers: `timer_555_pwm`, `flasher_astable`.
- Passive filters: `rc_lowpass`, `rc_highpass`, `rc_snubber`, `pi_filter`, `t_filter`,
  `lc_output_filter`, `ferrite_bead_pi`.
- Crystals: `crystal_*`.

The rest are regulators and MCU boards.

`kicad_mcp/tests/datasets/filter_corpus/` holds `{rc,lc}_{lp,hp}`, `lc_bp`,
`sk_{lp,hp}_10k`, `mfb_{lp,bp}_10k`. None of these corpora has a notch,
oscillator, biquad, Howland, precision-rectifier, AC-coupled single-supply or
rail-splitter circuit.

## 2. Ranked gaps

The ranking weighs how common the structure is, then how severe the failure is.
From worst to least bad: a build refusal or open net, then a mis-claim, then a
generic fallback.

Line numbers are at `4e3e7ca`. `L2/` means `.../sch_gd/layer2_templates/`.

| # | sub-circuit | status today (measured) | evidence | deliverable |
|---|---|---|---|---|
| 1 | **MFB low-pass / band-pass** | mis-claimed by integrator / differentiator | issue #198 | **in flight** (PR #216); corpus fixtures `mfb_{lp,bp}_10k` exist |
| 2 | **Sallen-Key high-pass** | mis-claimed by `rc_highpass` | issue #198 | **in flight** (PR #216); `sk_hp_10k` exists |
| 3 | **Twin-T notch** (and any T with a parallel path across it, e.g. **CAN/RS-485 split termination**) | **MIS-CLAIM + OPEN NET + build refused.** `t_filter` claims R1-C3-R2 of the twin-T and owns NOTCH_IN/NOTCH_OUT. C1.1 is left unconnected, so `build_project` refuses at default `strict_net_merge` (`spec net NOTCH_IN is 2 nets [C1.1 \| R1.1]`). With strict off: ERC 1 error (`pin_not_connected`). A CAN split termination (R-C-R from CANH/CANL to a 3-pin connector) fails the same way (`CANL is 2 nets [J1.2 \| R2.2]`). | `L2/t_filter.py:147-163` guard (a) inspects only MID. `:175-182` checks only that the outer nets are non-GND and distinct, never what else sits on them. `:330-349` assumes in_net is "a single-node interface port", emits one label there and puts `in_net`/`out_net` in `handled_nets`, so Layer 1 never connects their other members. | spec `twin_t_notch/`; probe for CAN termination (scratch, not kept) |
| 4 | **Howland current pump** | **MIS-CLAIM + OPEN NET** when the load is off-sheet. `opamp_difference` claims all four resistors, takes the positive-feedback R4 (OUT→+IN) as the diff amp's "reference leg", and the build opens VOA (`VOA is 2 nets [R2.2, U1.6 \| R4.2]`, refused at default strict). With an on-sheet load (J1 on +IN): plain fallback, ERC 0 errors. | `L2/opamp_difference.py:205-216`: with no GND leg on +IN it picks "the lower-degree net as the reference" and never checks that this net is not the op-amp's own OUT. `:186-188` is the 2-member +IN gate that a 3rd member (the load) trips. | spec `howland_current_pump/spec.json` (on-sheet load) + `spec_offsheet_load.json` with `build_result_offsheet_load.json` |
| 5 | **AC-coupled single-supply non-inverting amp with mid-supply bias** (the most common single-supply audio/sensor stage) | **mis-claim + fallback.** `rc_lowpass` engages on Rg+Cg, the gain leg's AC ground, as if it were an RC filter. `rc_highpass` engages on Cout+Rl (correct). Both posed nothing (empty `owns_refs`). `opamp_noninverting` declines, so U1, Rf, Rg, Cin and the R1/R2 bias all fall back. ERC 0 errors. | `L2/rc_lowpass.py:190-193` guard (a) rejects only a power/GND input net, not an op-amp −IN node. `L2/opamp_noninverting.py:113-124` requires Rg's far end on GND, so Rg→Cg→GND fails. `L2/rc_highpass.py:138-157` guard (d) bails on Cin because MID (+IN) also carries R1 (a 2-resistor bias divider, not one shunt R). | spec `ac_noninv_single_supply/` |
| 6 | **Op-amp buffer driving an on-sheet load: virtual-ground / rail splitter** | **buffer not recognized.** `opamp_buffer` declines because OUT carries Riso. `rc_lowpass` engages on Riso+C2 (no-op). R1/R2/C1 (divider + filter) and U1 fall back. ERC 0 errors. | `L2/opamp_buffer.py:123-130`: OUT≡−IN must carry no other part. Since OUT and −IN are one net, any on-sheet consumer of a buffer's output disqualifies it. So the motif only fires when the output leaves by label. This is broader than the rail splitter: it applies to every buffer that drives something on the same sheet. | spec `virtual_ground_splitter/` |
| 7 | **Two-integrator-loop biquads (Tow-Thomas; KHN / state-variable is the same family)** | **partial claim, loop not drawn.** `opamp_integrator` takes U2 and `opamp_inverting` takes U3, both locally right. U1 (summing node with Rin + Rq‖C1 + loop R5) matches nothing, and R5's global return goes by label. ERC **4 errors**: `pin_to_pin` PWR_FLAG on the BP/LP op-amp outputs, plus duplicate ±12 V PWR_FLAGs. That is the known motif-PWR_FLAG duplication that PR #214's `motif_flag_reconcile` fixes. | `L2/opamp_integrator.py:104-108`: the −IN node must have 2-3 members; U1's has 4. No motif reasons across stages. | spec `tow_thomas_biquad/` |
| 8 | **Wien-bridge oscillator** | **full fallback** (no motif engages except the decaps). ERC 0 errors. | `L2/opamp_noninverting.py:105-111`: −IN may carry only resistors, and the amplitude-limit diodes D1/D2 sit on it. Without the diodes the gain stage alone could match, but nothing knows the series-RC/parallel-RC arm on +IN. | spec `wien_bridge_osc/` |
| 9 | **Precision rectifier, plus the diode-in-loop family (peak detector, log amp)** | **full fallback.** Peak-detector probe: `decoupler` snaps the hold cap to the op-amp supply as a decap when the spec gives it no `role`. Log-amp probe (NPN in feedback): fallback. ERC 0 errors. | `L2/opamp_inverting.py:115-127`: −IN must be exactly two resistors. `L2/transimpedance_amp.py:102`: −IN must be {Rf,[Cf], current source}. `L2/decoupler.py:126-127`: a role-less cap counts as a decap by heuristic. | spec `precision_rectifier/`; probes for peak detector and log amp |
| 10 | **RC phase-shift oscillator** | **partial.** `opamp_inverting` claims R3/Rf, which is locally correct. The 3-section CR ladder (C1..C3, R1, R2) falls back. ERC 0 errors. This build took **~3 min 15 s**, against 15-25 s for every other spec here (the lever search; not investigated). | `L2/rc_highpass.py:138-157` guard (d) bails on a ladder node, which is correct (no mis-claim), but no ladder or oscillator motif exists. | spec `rc_phase_shift_osc/` |
| 11 | **Open-collector comparator + pull-up** (comparator_reference_bias.md §3, ranked "high frequency, crisp") | full fallback (LM393, 3 units, plus Rpu and the threshold divider) | `hysteresis_comparator` needs positive feedback; no module implements research §3 | probe only (+ research note) |
| 12 | **Zener shunt regulator; bridge rectifier + reservoir; reverse-polarity diode + TVS input protection** | full fallback. `decoupler` takes the bulk caps (acceptable). No mis-claim: `led_indicator` is gated on `Device:LED` (`L2/led_indicator.py:50`). | no module | probes only |

**Covered, so not gaps:**

| circuit | covered by |
|---|---|
| Schmitt trigger | `hysteresis_comparator` |
| crystal Pierce with load caps | `oscillator` |
| LDO in/out caps | `decoupler` |
| ADC anti-alias R-C | `rc_lowpass` |
| shunt current-sense with a discrete 4-R diff amp | `opamp_difference` |
| TL431 reference | `tl431_shunt_ref` |
| 555 | `timer_555` |
| matched-pair mirror | `current_mirror` lever |

**Not verified by a build:** long-tailed differential pair with a tail resistor,
cascode, Darlington, discrete H-bridge (whether `push_pull_output` claims each
half), discrete-inverter Pierce, sample-and-hold, series voltage reference + op-amp
buffer. No module recognizes the first three by name (grep), but I did not build
them. Treat them as probably missing, unverified.

### Cross-cutting findings

- **A Layer-2 mis-claim can now break a build, not just look ugly.** Three of the
  probes were refused at default settings with a netlist split: twin-T,
  Howland with an off-sheet load, and CAN split termination. In each case a motif put a net
  in `handled_nets` that still had unposed members: `t_filter` emits
  `{mid, out, in}` (`t_filter.py:349`), and `opamp_difference` owns `VOA`. A
  user-visible refusal on a valid circuit is arguably `priority:high` under
  CLAUDE.md's label rules.
- **"Engaged but owns nothing"** (`rc_lowpass` on Rg/Riso, `rc_highpass` on Cout)
  appears in `layer2.engaged` with empty `owns_refs`. It is harmless today, but it
  makes `engaged` a poor signal for "was this recognized correctly".

## 3. Reference specs and results

Each `_comment` gives the net-level topology and the textbook drawing (what sits
on top, the left→right signal flow, where each feedback element goes). Each part
carries a `purpose`.

| folder | circuit | `layer2.engaged` (excluding `decoupler`) | `fell_back_to_generic` | ERC (errors / warnings) | build at defaults |
|---|---|---|---|---|---|
| `twin_t_notch/` | twin-T notch (1 kHz) + buffer | `opamp_buffer` U1; **`t_filter` {R1,R2,C3}** (mis-claim) | C1, C2, R3 | **1** (`pin_not_connected`, C1.1) / 1 | **refused** (NOTCH_IN split) |
| `wien_bridge_osc/` | Wien bridge + antiparallel-diode AGC | — | C1, C2, D1, D2, R1, R2, Rf1, Rf2, Rg, U1 | 0 / 0 | ok |
| `rc_phase_shift_osc/` | 3-section CR phase-shift osc | `opamp_inverting` {U1,R3,Rf} | C1, C2, C3, R1, R2 | 0 / 0 | ok (~3 min) |
| `tow_thomas_biquad/` | Tow-Thomas biquad (BP/LP) | `opamp_integrator` {U2,R2,C2}; `opamp_inverting` {U3,R3,R4} | C1, R5, Rin, Rq, U1 | **4** (PWR_FLAG `pin_to_pin`; fixed by PR #214) / 1 | ok |
| `howland_current_pump/` | basic differential Howland, load on J1 | — | J1, R1-R4, U1 | 0 / 2 | ok |
| ↳ `spec_offsheet_load.json` | same, load off-sheet | **`opamp_difference`** {U1,R1-R4} (mis-claim) | — | **1** (`pin_not_connected`) / 1 | **refused** (VOA split) |
| `ac_noninv_single_supply/` | AC-coupled +5 V non-inverting, Vcc/2 bias | `rc_highpass` (Cout, owns nothing); **`rc_lowpass` (Rg, owns nothing)** | Cg, Cin, Cout, R1, R2, Rf, Rg, Rl, U1 | 0 / 1 | ok |
| `precision_rectifier/` | inverting half-wave superdiode | — | D1, D2, R1, R2, Rl, U1 | 0 / 1 | ok |
| `virtual_ground_splitter/` | divider + buffer + Riso + Cload | `rc_lowpass` (Riso, owns nothing) | C1, C2, R1, R2, Riso, U1 | 0 / 0 | ok |

All ERC warnings are `isolated_pin_label` on the external input label, which
CLAUDE.md lists as expected.

Other lethal-defect items reported by the build:

- `precision_rectifier`: one `power_glyph_on_body`.
- `rc_phase_shift_osc`: one `wire_over_power_glyph` and two `inter_net_wire_crossing`.
- `tow_thomas_biquad`: two `inter_net_wire_crossing`.

**Renders.** In the renders, the fallback parts sit scattered and are joined by net
labels: the Wien D1/D2 and Rg sit alone, and Tow-Thomas Rin, Rq and C1 float to
the left of U1. In the twin-T, C2 and C3 overlap. The `ac_noninv` render puts the
+5 V glyph at the corner of the NN feedback wire. I checked with kicad-cli: the
netlist is correct there (R1.1 is on +5V; Rf.1, Rg.1 and U1.2 are on NN), but it
reads as a short.

## 4. External references (canonical topology and drawing)

- **Twin-T notch:** Analog Devices MT-225,
  https://wcm-cce.cldnet.analog.com/media/en/training-seminars/tutorials/mt-225.pdf
  Also ADI *Basic Linear Design* ch. 8 "Analog Filters", Twin T Notch section,
  https://www-cce.cldnet.analog.com/media/en/training-seminars/design-handbooks/Basic-Linear-Design/Chapter8.pdf
- **Tow-Thomas / biquad:** Analog Devices MT-205,
  https://www-cce.cldnet.analog.com/media/en/training-seminars/tutorials/MT-205.pdf
  and ADI ch. 8 (above).
- **Wien bridge and phase-shift oscillators:** TI SLOA060 (Mancini/Palmer, *Sine-Wave
  Oscillator*), https://ti.com/lit/pdf/SLOA060. Also TI SNOA665 (AN-263, *Sine Wave
  Generation Techniques*), https://ti.com/lit/pdf/snoa665
- **Howland current pump:** TI AN-1515 / SNOA474, *A Comprehensive Study of the
  Howland Current Pump*, https://ti.com/lit/SNOA474. Also TI SBOA437,
  https://ti.com/lit/SBOA437
- **AC-coupled single-supply non-inverting amp:** TI SBOA224 (Analog Engineer's
  Circuit), https://ti.com/lit/SBOA224. Also TIPD185, https://www.ti.com/tool/TIPD185
- **Precision half-wave rectifier:** TI SBOA227, https://ti.com/lit/SBOA227
- **Virtual ground / rail splitter:** TI SLOA030 (*Single-Supply Op Amp Design
  Techniques*), https://ti.com/lit/pdf/SLOA030. Also ADI AN-581,
  https://www.analog.com/en/resources/app-notes/an-581.html

I read search-result abstracts and summaries of these documents, not their full
text. The net-level topologies in the specs are the standard textbook forms; I
did not check them figure-by-figure against each PDF.

## 5. Uncertainties

- The "engaged" entries that own nothing (`rc_lowpass`/`rc_highpass` with empty
  `owns_refs`) may be recognize-without-pose by design. I counted them as
  mis-claims only where the matched structure is not a filter (Rg+Cg).
- The Tow-Thomas ERC errors are attributed to PR #214's PWR_FLAG issue from PR
  #214's own description. I did not re-run on that branch.
- `opamp_buffer` declining every buffer with an on-sheet output load is inferred
  from the code (`opamp_buffer.py:126-130`) and the one build here. The repo's own
  `hand_authored_references/opamp_buffer` spec is consistent with this: its VOUT net
  is only {U1.1, U1.2}, so that fixture never exercises an on-sheet load.
- The rc_phase_shift build time (~3 min) was measured once, on a 4-core machine
  with another build running in parallel.
