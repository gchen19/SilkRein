# Rule-structured layout: what is tested, fixed before any result (2026-12-22)

Question: can a small set of drawing rules, applied to the spec's net graph with no per-circuit template,
draw simple sheets (about 15 parts or fewer) that read better than what `sch_gd` ships today?

## Arms

| arm | what draws the sheet |
|---|---|
| `ship` | today's committed golden (`kicad_mcp/tests/goldens/sch_gd_emit/<fixture>.canon.sch`) |
| `A` | constructive: classify nets and two-pin parts, reduce passives to tapped series/parallel blocks, hang the blocks on IC pins in lanes |
| `B` | layered: the same kind of blocks, placed by a layered (left-to-right) graph-drawing pass with fixed ports |

Both may use role-sided box symbols where the catalog only has a connector strip (`Drawing(spec, synth=True)`).
That is a confound for those fixtures, so the result is reported separately for fixtures with and without a strip IC.

## Fixtures

- **Development** (algorithms may be tuned on these): rc_lowpass, opamp_sallen_key, opamp_noninverting,
  common_source_amp, flasher_astable, crystal_load_caps, ldo_3v3_board, lmr33630, lt3045, i2c_pullup_pair,
  mosfet_low_side_switch, timer_555_pwm, bias_string, usb_front_end_micro
- **Held out** (not opened by whoever writes an algorithm; first run after the code is frozen): opamp_summing,
  opamp_difference, instrumentation_amp, hysteresis_comparator, mosfet_high_side_switch,
  regulator_with_fb_and_indicator, max38641, tps61235, lt8640, tps56a37, bq25622_charger, mcu_quad_decoupling,
  signal_chain_3block, dual_ldo_power_tree, t_filter, transimpedance_amp, qspi_flash_quad, wheatstone_bridge,
  led_bank4, mosfet_gate_drive

`sch_gd` was developed on all of these fixtures, so the held-out comparison favours `ship`.

## Gates and scoring

1. Hard gate, per sheet: kicad-cli netlist partition equals the spec, 0 ERC errors, every part placed. A sheet that
   fails loses its pair whatever it looks like.
2. Blind pairs on the held-out set, `ship` against each arm, sides seeded, both image orders per judge; a judge whose
   two orders disagree scores TIE. Primary judge: Opus (the repo's calibrated single judge). Secondary: Fable.
   Four pixel-identical control pairs; a preference on a control voids that judge.
3. An arm **wins** if, for the primary judge, its wins exceed its losses with a two-sided sign test p < 0.05 (ties
   dropped). Anything else is reported as "not shown".

The judges run inside this session as subagents, not through `judge_api.py` (no API key here), so the numbers are not
comparable with earlier API ballots.

## Amendment 1 (2026-12-22, before any held-out sheet was drawn or viewed by a layout author)

1. The owner's rules arrived (`OWNER_RULES.md`). Both arms were first written without them. The arm that reads better on
   the **development** set gets one more round on the development set to follow O1-O8, and is then frozen. The other arm
   is frozen as it is. The held-out set is drawn once, after both are frozen.
2. Extra endpoint: `owner_rules.py` on the held-out sheets of every arm, `ship` included. It is reported beside the
   blind verdict and never replaces it, because the new arm was written to pass it.
3. The judges are **not** told the owner's rules. They are asked which sheet an engineer would rather review.
4. Known leak: `enrich.py` (pin roles and box symbols) was run on, and partly tuned on, all specs including the held-out
   ones. The layout code was not. The result is therefore "layout unseen, pin roles seen".
5. Exploratory, no threshold: on six held-out fixtures an agent places the sheet by hand with the same kit, judged
   against the frozen arm. Earlier work in this repo found agent-drawn sheets beat every automatic layout, so beating
   `ship` alone does not settle which route to take.

## Amendment 2 (2026-12-22, still before any held-out sheet was drawn)

1. The author of arm B read `OWNER_RULES.md` while still writing it and already added code for O2, O4, O5 and O6. So B
   was never "written without the rules". It also reads better on the development set, so B gets the extra round.
2. B's author tuned on 13 stress specs of their own. Some are the same **kind** of circuit as held-out ones (bridge,
   transimpedance, gate drive, LED bank, charger). The held-out set is unseen as files, not as circuit types.
3. The extra round may also use `enrich.py` for box symbols and may add development fixtures from the rest of the corpus
   (anything not in the held-out list). It ends with the file hashes written here. After that the code does not change.

Arm A frozen: alg_a.py sha256 `ace69fb68408b500` (it uses kit.py and the existing `synthesize_ic_symbols`, not enrich.py).

Freeze, before any held-out run. sha256 (first 16):
- kit.py `1c23102d258c8529`
- enrich.py `e4e3774e003c1777`
- owner_rules.py `a213587a632a6b12`
- alg_a.py `ace69fb68408b500`
- alg_b.py `577ed681e46c9db3`
- alg_b_align.py `1cd59035c96da3b5`
- alg_b_bus.py `9baf9872eb95f2ca`
- alg_b_emit.py `595253b6a94d69cd`
- alg_b_notes.py `5cdf782dbfb85ce5`
- alg_b_pair.py `747ac9a949c47b41`
- alg_b_pre.py `f91ad70a70b48a81`
- alg_b_rails.py `6e547db1dbcce154`

## Amendment 3 (2026-12-22, after the held-out result: `ship` lost to A 19-1 and to B 19-1, 18-2 with the ERC gate)

The held-out result stands and is not re-run. What follows is new and labelled as such.

1. **Text-only control.** Arm A also won 19-1, although it reads worse than B. So part of the gain may be tidy reference
   and value text, not layout. `ship+text` = the shipped held-out sheets with only the reference/value text moved
   (symbols, poses, wires, labels untouched). Judged against `ship` and against B, same protocol. If `ship+text` beats
   `ship`, text placement is a separate, cheaper repair. If B still beats `ship+text` at p < 0.05, layout has its own effect.
2. **Agent-placed sheets** (six held-out fixtures drawn by seeded random sample) against B. Six pairs: direction only.
3. **Repair round for B** on faults the held-out set exposed (bridge shape, right-to-left flow, bus touching a wire, long
   bus name). The held-out set is therefore burnt for the repaired version, "B2".
4. **Fresh set for B2**: all corpus fixtures of 4 to 24 parts that no layout author has used, 36 of them:
   back_to_back_fet, bjt_current_mirror, bq25622, compensation_network, crystal_damping_r, crystal_lse_32k, crystal_rotated, current_source, debug_header_bdm26, diff_pair_mirror, dual_ic_star_ground, ferrite_bead_pi, i2c_bidir_ports, lm2662, lt8640s, ltm4644, mcu_dec_bank, mcu_reset_supervisor, opamp_differentiator, opamp_inverter, opamp_inverting, pi_filter, qspi_flash_bootsel, rc_snubber, same_net_doubled_wire, series_vref, source_follower, tl431_shunt_ref, tlv70033, tps25810, tps546c23, tps546c25, tps59124, vdda_0r_filter, vdda_bead_filter, wheatstone_bridge_rail.
   Drawn once after B2 is frozen; same gates, judges and win criterion against `ship`.

B2 frozen (2026-12-22), before any fresh fixture was drawn. sha256 (first 16); files not listed are unchanged:
- kit.py `106ffd7a8d30f487`
- alg_b.py `71599a4064b6b0e2`
- alg_b_align.py `564738829fa39f77`
- alg_b_bus.py `d73744d23b2c5b09`
- alg_b_emit.py `eeccd7a20f6a723e`
- alg_b_flow.py `16f9644eef8325eb`
- alg_b_names.py `62ebd892f17b7931`
- alg_b_notes.py `add5afdf13cb17b5`
- alg_b_pair.py `747ac9a949c47b41`
- alg_b_pre.py `f91ad70a70b48a81`
- alg_b_rails.py `bc2d613f0f1808e4`
- alg_b_shape.py `b1ff55b5605dad13`
- alg_b_stock.py `7a84cc03c5d348c8`
- retext.py `f73db69a513949c0`

B2 drew the 36 fresh sheets once, from the frozen files: 36 of 36 netlist-exact, 0 ERC errors, one visibly bad sheet
(ltm4644: parts drawn over each other). Nothing was changed or re-run. Judging of all four comparisons (text-only vs
ship, B vs text-only, agent-placed vs B, B2 vs ship) is one blind batch: 82 pairs and 6 pixel-identical controls, both
image orders, two judges.
