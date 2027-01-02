# SilkRein

<p align="center">
  <img src="logo/silkrein-social-preview.png" alt="SilkRein logo: a tangled ratsnest from a chip is plaited into an S-shaped ribbon of four red traces ending in gold pads" width="800">
</p>

**An MCP server that lets AI agents design, verify, source, and manufacture real PCBs through KiCad 10.**

SilkRein exposes KiCad 10's CLI and IPC surfaces — plus a purpose-built
spec-to-bundle authoring layer, a graph-drawing schematic generator (`sch_gd`),
a top-down design synthesizer, a part-sourcing and generation stack, a
multi-engine autorouter, an openEMS FDTD bridge, and bare-board fab quoting — as
**276 Model Context Protocol tools** (release 0.1.0; count from the live server,
see [below](#what-an-agent-can-do)). An agent can go from a requirement or a
JSON circuit description (or even a component datasheet) all the way to
ERC/DRC-clean schematics, placed and autorouted boards, sourced BOMs with live
stock/price, a board quote, and a manufacturer-ready fab package — reasoning at
every step about structured verification deltas instead of raw file diffs.

> **Status:** Phases 0–15, 18, 20 and 21 are done (18: the fidelity grader and
> local pours shipped, P1 was a NO-GO; 20: the JLCPCB live quote is deferred).
> Phase 16 (constraint- and electrically-aware placement) and 19 (KRT-assisted
> layout closure) are in progress, and the `sch_gd` schematic engine is under
> active legibility work. The code split into eleven `silkrein-*` packages
> (epic SR-3084) is complete: every module now lives under
> [`packages/`](packages/README.md) with **zero** cross-layer imports, and the
> old `kicad_mcp.*` import paths are aliases, on their way out from 0.2.0 (#638). How the packages
> work, stage by stage, is in [`docs/architecture.md`](docs/architecture.md). See [`PHASES.md`](PHASES.md) for the
> roadmap and per-phase exit criteria, [`LIMITATIONS.md`](LIMITATIONS.md) for
> known quirks and blind spots, and [`CLAUDE.md`](CLAUDE.md) for the agent
> working agreement. Open work is tracked as labelled GitHub issues (see
> [Contributing](#contributing)).

### See it work

Eight toy problems, each recorded live against the MCP server over stdio. Every
tool call, argument and number on screen is what the server returned on
KiCad 10.0.9 (10.0.0 for the two openEMS solver demos; the chip-antenna and op-amp demos make no KiCad call); playback is sped up, and slowed down for the op-amp demo. Each links to its MP4, and the call-by-call
transcripts and recording scripts are in [`docs/demos/`](docs/demos/).

**A 9 V LED blinker, from one prompt to a fab package.** A 555 astable is sized
from a template (1.92 Hz), the agent adds an LED and a battery header, and the
first `build_project` **refuses**: the template's coordinates would leave 24 pads
off the 40 × 30 mm board, which DRC alone would not catch. Rebuilt with the
board placer: ERC 0, DRC 0, the drawn netlist matches the spec pin for pin;
Freerouting takes it from 17 unconnected to 0, and `export_fab_package` ships
gerbers, drill, BOM, P&P and STEP with KiCad's DRC re-run first.
([MP4](docs/demos/blinker/blinker.mp4) ·
[transcript](docs/demos/blinker/transcript.jsonl))

<p align="center">
  <a href="docs/demos/blinker/blinker.mp4"><img src="docs/demos/blinker/blinker.gif" alt="An agent driving SilkRein: a 555 LED blinker is sized, refused for parts off the board, placed, checked, autorouted to zero unconnected and exported as a fab package" width="800"></a>
</p>

**A filter held to its Bode mask.** The spec: at most 3 dB down at 1 kHz, at
least 40 dB down at 5 kHz, ±5 V rails. The agent's 2nd-order Sallen-Key is
built, and ngspice runs on the *built schematic*: −28.2 dB at 5 kHz, a fail.
`decide_architecture` derives order 3, and `synthesize_design` sizes, builds,
ERC-checks and simulates it in one call: corner 993 Hz, −42.2 dB at 5 kHz, mask
passed. ([MP4](docs/demos/filter/filter.mp4) ·
[transcript](docs/demos/filter/transcript.jsonl))

<p align="center">
  <a href="docs/demos/filter/filter.mp4"><img src="docs/demos/filter/filter.gif" alt="An agent driving SilkRein: a 2nd-order filter fails its Bode mask in ngspice, the architect derives order 3, and the rebuilt filter passes" width="800"></a>
</p>

**Decoupling a rail to a target impedance.** An ESP32-C3 pulls 0.5 A bursts
when its radio transmits; 50 mV of ripple makes Z_target 100 mΩ up to 100 MHz.
`analyze_ac_pdn_tool` finds the bypass caps on the built board and sweeps
|Z(f)|. The LDO's 10 µF alone reaches 419 mΩ at 100 MHz. The textbook
100 nF + 10 nF fixes the high end but rings: an anti-resonance at 11.5 MHz,
107 mΩ. Adding 1 µF caps between them passes with a 37 mΩ peak. The model is
lumped: it does not see that the placer left the caps 8–12 mm from the module
([#242](https://github.com/gchen19/SilkRein/issues/242)).
([MP4](docs/demos/pdn_ac/pdn_ac.mp4) ·
[transcript](docs/demos/pdn_ac/transcript.jsonl))

<p align="center">
  <a href="docs/demos/pdn_ac/pdn_ac.mp4"><img src="docs/demos/pdn_ac/pdn_ac.gif" alt="An agent driving SilkRein: an ESP32-C3 rail's impedance is swept three times; a lone bulk cap and a 100 nF/10 nF mix exceed the target, a 1 µF/100 nF mix passes" width="800"></a>
</p>

**IR drop on a 5 V LED-strip splitter.** Three outputs draw 1 A each, and every
one must stay within 100 mV of the input. Routed on 2 layers with 0.5 mm power
tracks, `analyze_pdn_tool` solves all three loads at once: the far outputs drop
118 mV and 108 mV, and 62 mV of the worst comes from the other outputs' current
on shared copper. Rebuilt on 4 layers with a +5V plane, the worst is 15 mV. Then
`check_via_ampacity_tool` finds that the input reaches the plane through one
0.4 mm via carrying all 3 A, rising +87 °C. The fix moved the bottleneck, and
no tool adds current-sized vias yet
([#259](https://github.com/gchen19/SilkRein/issues/259)).
([MP4](docs/demos/pdn_dc/pdn_dc.mp4) ·
[transcript](docs/demos/pdn_dc/transcript.jsonl))

<p align="center">
  <a href="docs/demos/pdn_dc/pdn_dc.mp4"><img src="docs/demos/pdn_dc/pdn_dc.gif" alt="An agent driving SilkRein: a routed 2-layer 5 V splitter misses its IR-drop budget, a 4-layer rebuild with a power plane passes, and a via check finds the input via over its current rating" width="800"></a>
</p>

**A 2.4 GHz antenna, judged on the board file.** The agent first emits the
textbook quarter-wave inverted-F with tuning turned off. `openems_antenna_gate`
reads that `.kicad_pcb`, solves it from scratch and **refuses** it: the |S11| dip
sits at 2.747 GHz, 13 % high, and the band reflects up to −5.9 dB, so none of it
meets −10 dB. The same `openems_synthesize_ifa` call with tuning on, on a
40 × 30 mm ground with FR4 loss, copper loss and JLCPCB's solder mask in the
model, lengthens the arm from 19.0 to 22.1 mm. The gate solves that board again
and passes it: resonance at 2.440 GHz, and |S11| at or below −21.6 dB across
2.400 to 2.4835 GHz. The tuner and the
gate are different models and can disagree on resonance (see "openEMS antenna
tuner vs gate" in [`LIMITATIONS.md`](LIMITATIONS.md)); here they agree, and the
gate's number is the verdict. Both simulate free space, with no enclosure or
hand nearby. ([MP4](docs/demos/antenna/antenna.mp4) ·
[transcript](docs/demos/antenna/transcript.jsonl))

<p align="center">
  <a href="docs/demos/antenna/antenna.mp4"><img src="docs/demos/antenna/antenna.gif" alt="An agent driving SilkRein: an untuned inverted-F is refused by a gate that solves the emitted board file; the antenna is then tuned with openEMS and the gate passes it" width="800"></a>
</p>

**What a slot in the ground plane costs, and the fix.** One 0.6 mm trace on
0.33 mm FR4 is built, routed and solved to 10 GHz on four boards with
`openems_simulate_net`. Cutting a 1 × 10 mm slot in the ground under it costs
11.0 dB at 10 GHz, and KiCad's DRC stays clean. A top ground pour stitched to
the bottom one every 4 mm looks like the fix at 10 GHz, but the sweep shows
notches at 8.4 and 9.8 GHz that fall below the bare slot. Stitching every
2.5 mm removes them: the board stays within 3 dB of the solid plane to 9.9 GHz
and wins back 7.6 dB at 10 GHz. The model is bare copper, with no solder mask.
([MP4](docs/demos/return_path/return_path.mp4) ·
[transcript](docs/demos/return_path/transcript.jsonl))

<p align="center">
  <a href="docs/demos/return_path/return_path.mp4"><img src="docs/demos/return_path/return_path.gif" alt="An agent driving SilkRein: a trace is solved over a solid ground, a slotted ground, and the slot under a stitched top pour; 4 mm via pitch leaves two notches above 8 GHz, and 2.5 mm removes them" width="800"></a>
</p>

**A chip antenna, held to its vendor's rules.** `find_antennas` lists the
catalog's verified 2.4 GHz chips, each with the vendor's copper-free keepout and
the test board its numbers were measured on. The agent takes the Johanson
2450AT18A and has `openems_emit_chip_antenna_board` lay it out on a 46 × 20 mm
board, drawing the part's own catalog matching values (1.0 pF, 2.7 nH, 3.9 nH).
To save space it trims the keepout to 2 × 3.5 mm, and `openems_chip_antenna_check`
**refuses** the board in under a second: the keepout is 2 × 3 mm short of the
vendor's 4 × 6.5 mm, and 28 % of the chip's footprint sits outside it. With the
catalog keepout all 7 rules pass. This is the rules stage only: there is no field
solve, because the solve stage's model of the chip does not meet the return-loss
bar yet. ([MP4](docs/demos/chip_antenna/chip_antenna.mp4) ·
[transcript](docs/demos/chip_antenna/transcript.jsonl))

<p align="center">
  <a href="docs/demos/chip_antenna/chip_antenna.mp4"><img src="docs/demos/chip_antenna/chip_antenna.gif" alt="An agent driving SilkRein: a catalog chip antenna is laid out with a trimmed keepout and refused by the vendor-rule check, then laid out with the catalog keepout and passed" width="800"></a>
</p>

**Choosing a real op-amp, open questions included.** Five TI op-amps are held to a brief:
5 V, offset at most 2 mV, bandwidth at least 0.5 MHz. `compare_parts` finds that three meet it
and says that there is **no single best part**: the TLV9001 draws 60 µA per amplifier, the OPA2350
5.2 mA but with the lowest noise figure, and the result warns that the noise figures are given at
different frequencies. Once the person says that supply current matters most, the TLV9001 comes first.
At 1.8 V the OPA2350 is out, and no other part is **shown** to work, because the datasheet tables
give the offset and the bandwidth at 5 V. Two limits of this recording: price and stock read
"unknown", since the suppliers' licence terms do not let us publish their data (with your own
keys the tools fetch it), and no person has checked the values, which a model read from the
datasheets. ([MP4](docs/demos/part_choice/part_choice.mp4) ·
[transcript](docs/demos/part_choice/transcript.jsonl))

<p align="center">
  <a href="docs/demos/part_choice/part_choice.mp4"><img src="docs/demos/part_choice/part_choice.gif" alt="An agent driving SilkRein: five real op-amps are compared from their datasheets; three tie at 5 V, supply current decides for the TLV9001, and at 1.8 V no part is shown to meet the brief; price and stock are unknown for licence reasons" width="800"></a>
</p>

---

## Why this exists

KiCad 10 has no schematic IPC, no scriptable netlist import, and a deprecated
`pcbnew` SWIG binding. The one stable, scriptable interface is the
S-expression file format itself. So SilkRein takes a deliberate stance:

- **Emit files directly** for everything KiCad won't do over IPC — schematics,
  projects, the whole spec→bundle pipeline. The `.kicad_sch` / `.kicad_pcb`
  formats are treated as the real API, following prior art from atopile and
  faebryk. (The original "emit a netlist, then import it" plan was abandoned
  after confirming KiCad 10 has no such import path — see Phase 4a in `PHASES.md`.)
- **Drive `kicad-cli`** for validation and rendering (ERC, DRC, PNG/PDF, gerbers,
  drill, STEP, BOM).
- **Use IPC (`kicad-python`/kipy)** only for in-session mutation of a board open
  in the PCB editor.

The invariant that runs through every phase: **every mutation returns a
structured delta against the agent's verification signal** — ERC for schematic
changes, DRC for PCB changes. That delta is the object the agent reasons about;
it ships with the result instead of being summarized away.

---

## What an agent can do

| Capability | Representative tools |
|---|---|
| **Synthesize** a design top-down from requirements | `synthesize_design`, `decide_architecture`, `synthesize_power_tree`, `synthesize_filter`, `synthesize_matching_network`, `synthesize_distributed_element`, `size_digital_filter_path`, `synthesize_from_template`, `list_design_templates` |
| **Author** a project from a JSON spec | `build_project`, `build_pcb`, `describe_circuit` |
| **Score & refine** schematic legibility (`sch_gd`) | `score_schematic`, `refine_region`, `describe_schematic_region`, `describe_schematic` |
| **Edit** an emitted schematic, with ERC + legibility deltas | `move_symbol`, `rotate_symbol`, `mirror_symbol` |
| **Change the circuit** of an existing (hand-drawn) schematic in place, with ERC + netlist deltas | `add_part`, `remove_part`, `connect_pins`, `rename_net` |
| **Carry** a schematic edited outside `build_project` to its board — net names (copper follows a whole-net rename), values and fields — with a DRC + parity delta (SR-2582) | `sync_board_to_schematic` |
| **Place** parts against the manufacturer's *written* layout rules | `place_board`, `place_by_rules`, `place_to_match_datasheet`, `grade_layout_considerations`, `grade_datasheet_placement`, `grade_layout_recipe`, `grade_route_layout`, `extract_layout_recipe`, `register_layout_recipe`, `route_feedback` |
| **Place it yourself** (an agent's placement beats the placer — SR-1883): geometry + rules + pours up front, legality with coordinates, channel arithmetic | `describe_placement_context`, `plan_placement`, `check_placement_plan`, `check_placement`, `report_placement_channels` |
| **Can the BGA be escaped at these rules?** (SR-2550): per area array and net class whether a dogbone via, a via-in-pad or a track between balls fits, the rule that blocks it with the margin, the rule change or fab profile that would not, and the signal layers the ball rows need — arithmetic checked against KiCad DRC on stamped coupons | `report_bga_escape` (summary in `check_placement`, `describe_placement_context`) |
| **Which stackup?** (SR-3112): every stackup the spec's fab publishes, ranked, each with what it satisfies and what it does not — the signal layers an area array needs, a manufacturable width for each single-ended impedance target and a width / gap for each differential one (SR-2555; or the named refusal), plane roles, the trace a declared current needs, an antenna footprint's reference substrate, the cost delta — and the inputs the spec did not carry. `build_project` warns when `board.layers` is unset and 2 layers do not serve a part or net; the build result and the fab bundle say who chose the stackup (`caller` / `recommended` / `default`) and carry the impedance table | `recommend_stackup` (the record in `build_project`, `export_fab_package`) |
| **Review the routed board by measurement** (SR-2545): nearest decoupling capacitor per IC power pin, track-angle census, vias under parts, fine-pitch escape, signal tracks on plane layers — located rows, no score | `report_board_craft` |
| **Write a router for one board** (#1054): what an agent needs to know of a placed board, one information set per design decision — rules per net, layer roles, pad escapes, grid cost, fullest cuts, crossings — and the board as plain numbers for the program. Each set was tested on human-routed open-source boards | `export_router_brief` |
| **Render & eyeball** | `render_schematic`, `render_pcb`, `render_part`, `render_gerbers`, `export_board_layers_pdf` |
| **Route** headlessly — Freerouting **and** cooperative KiCadRoutingTools | `autoroute`, `fanout`, `cooperative_route`, `route_through_waypoints`, `route_with_intent`, `explain_route`, `patch_route`, `route_diff_pairs`, `route_length_matched`, `route_planes`, `repair_planes`, `stitch_planes`, `add_teardrops`, `list_unrouted_nets`, `diagnose_routability`, `routability_diagnostics`, `autorouter_diagnostics`, `router_backends`, `strip_tracks_and_vias`, `delete_tracks` |
| **Mutate** a live board over IPC, with DRC deltas | `ipc_move_footprint`, `ipc_rotate_footprint`, `ipc_flip_footprint`, `ipc_set_footprint_layer`, `ipc_add_track`, `ipc_add_via`, `ipc_delete_track`, `ipc_delete_via`, `ipc_reroute_net`, `ipc_begin_batch`/`ipc_end_batch`/`ipc_rollback_batch`/`ipc_batch_status`; `ipc_check`, `ipc_list_footprints` to probe the session |
| **Query** existing state | `find_footprints`, `describe_net`, `describe_region`, `board_summary`, `diff_boards`, `diff_schematics` (electrical vs position-only, per sheet, SR-2581) |
| **Take an existing project in** (#157): a `.kicad_sch` — one sheet or a whole hierarchy — as the spec `build_project` reads, checked against KiCad's own netlist | `schematic_to_spec` |
| **Enhanced ERC** (power/enable/boot/voltage/straps) | `analyze_power_tree`, `analyze_enable_tree`, `check_floating_pins`, `check_voltage_mismatch_tool`, `check_pin_voltage_tolerance_tool`, `check_power_cycles_tool`, `check_strap_conflicts_tool`, `check_connector_protection`, `derive_boot_sequence_tool`, `verify_boot_sequence_tool`, `enhanced_erc_report` |
| **Hand the pin assignment to firmware** (SR-2585): per-MCU pin table (json/csv) read from KiCad's own netlist — net, peers, SR-385 role, power/unconnected pins listed — and a Zephyr board skeleton for nRF, STM32, RP2040, ESP32, ESP32-S3 and ESP32-C3 (SR-2597, #465: `<board>.dts`, pinctrl, defconfig, `board.yml`, `Kconfig.<board>`) that derives a pin only when `check_pinmux` resolves it to one function, reads vendor node names from a Zephyr checkout when given one, and marks the rest `TODO`; GPIO flags, LEDs, keys and bus devices are read off the sheet, each with its evidence, for Zephyr and Linux alike (#710); an export is a design record that goes stale when the schematic changes | `export_pin_map` |
| **Check the pin assignment against what each pin can carry** (SR-2586): per MCU, a net's required function (net name + far-end pin name) vs. the pin's functions — from a vendor file you point at (ST open pin data XML, Zephyr `-pinctrl.dtsi`), the `(alternate …)` lists stock STM32 symbols embed, built-in RP2040 and ESP32 / -S3 / -C3 tables, Nordic's any-pin model, or an opt-in datasheet extraction (SR-2617: benched vs ST data, its "can carry" stays `undetermined` until reviewed); the source is named per MCU. Wrong pin, double-claimed signal and split bus are violations by ref/pin/net; no data = `unchecked`, unreadable = `undetermined`, neither passes | `check_pinmux` |
| **Suggest MCU pin swaps on the placed board** (#466): for each MCU net whose function `check_pinmux` can verify, the free pins (or pins to exchange with) that carry the same function, scored by the ratsnest crossings and half-perimeter length they save. Read-only: each suggestion is an exact spec edit, and a swap that would break something (pin in use, function not there, shared pad, debug / reset pin, F1 remap) is listed apart with every conflict | `suggest_pin_swaps` |
| **Requirements traceability** (SR-2591): one JSON trace file (published JSON Schema) linking requirement → check → evidence; a verdict is read from the tool result you pass, evidence files carry SHA-256; coverage both ways plus failed and stale evidence; CSV / HTML / ReqIF 1.2 / JUnit XML / XLSX exports; ReqIF and Doorstop input | `trace_requirements`, `record_trace_check`, `report_requirements_trace` |
| **Electrical safety** (isolation, derating, spacing) | `check_isolation_topology_tool`, `derive_isolation_rules_tool`, `plan_isolation_layout`, `select_isolation_barrier`, `extract_isolation_ratings`, `check_derating_tool`, `safety_spacing_report` |
| **Reliability, optional** (SR-2592): MIL-HDBK-217F Notice 2 parts-count failure rate / MTBF with every unrated part named, and an FMEA worksheet skeleton (local effect from the netlist; severity / occurrence / detection left blank). Opt-in, never a gate | `estimate_reliability`, `fmea_skeleton` |
| **Simulate** (SPICE) | `spice_simulate`, `spice_compare_candidates`, `spice_sweep_parameter`, `spice_monte_carlo`, `spice_worst_case`, `spice_backend_diagnostics` |
| **Analyze** PDN / SI / thermal | `analyze_pdn_tool`, `analyze_all_power_rails_tool`, `analyze_ac_pdn_tool`, `analyze_impedance_tool`, `analyze_length_match_tool`, `analyze_reflection_tool`, `analyze_ibis_link_tool`, `analyze_ibis_eye_tool`, `describe_ibis_model`, `analyze_reference_plane_continuity_tool`, `analyze_reference_plane_crossings_tool`, `check_ampacity_tool`, `check_via_ampacity_tool`, `segment_currents_tool`, `analyze_thermal_tool`, `extract_chip_thermal_data_tool`, `rank_thermal_via_arrays_tool`, `derive_layout_rules_tool`, `apply_layout_rules_tool` |
| **RF / EM** (openEMS FDTD, antennas) | `openems_simulate`, `openems_simulate_net`, `openems_simulate_microstrip`, `openems_simulate_diff_pair`, `openems_rf_net_sparams`, `openems_measure_crosstalk`, `openems_fit_crosstalk_model`, `openems_emit_coupled_pair`, `openems_emit_coupled_stripline`, `openems_plan_region_mesh`, `openems_export_summary`, `openems_check_connectivity`, `openems_synthesize_ifa`, `openems_chip_antenna_check`, `openems_antenna_gate`, `openems_emit_chip_antenna_board`, `openems_antenna_setup_check`, `openems_antenna_selftest`, `openems_status`, `check_rf_structure_layout_tool`, `generate_rf_fence`, `generate_antenna_keepout` |
| **Antennas in products** (#612): a fast estimate with its measured error, flex / monopole / slot / dual-band 2.4 + 5 GHz / NFC / metal-frame antennas, a plan from the outline and the bands, an antenna of your own drawing, ceramics compared on your ground, the match from a VNA file, housing and battery and hand, two radios on one board, the RF front end of a spec | `antenna_estimate`, `antenna_cross_check`, `openems_synthesize_antenna`, `synthesize_dual_band_antenna`, `plan_antenna`, `construct_antenna`, `compare_ceramic_antennas`, `design_nfc_coil`, `openems_frame_antenna`, `frame_antenna_states`, `find_match_network`, `tune_antenna_match`, `compare_antenna_match` (ideal, parts in stock, your part), `apply_antenna_match`, `antenna_to_touchstone`, `openems_antenna_in_product`, `openems_antenna_isolation`, `check_antenna_proximity`, `check_rf_coexistence`, `rf_link_budget`, `plan_rf_frontend`, `route_rf_chain` |
| **Source** parts — search, triage, live stock/price/lifecycle | `find_parts` (DigiKey), `find_parts_all`, `find_parts_mouser`/`price_bom_mouser`, `resolve_supply` (DigiKey+Mouser+LCSC+JLC), `triage_parts`, `find_wireless_module`, `find_antennas`, `suggest_dev_kit`, `resolve_circuit_mpns`, `resolve_circuit_footprints`, `download_jlc_parts_snapshot`, `fetch_datasheet`, `extract_electrical_characteristics`, `save_electrical_characteristics`, `extract_characteristic_curves`, `compare_parts`, `compare_solutions`, `record_part_selection`, `check_part_selections` |
| **Generate** parts (footprints/symbols/connectors/3D) | `generate_part`, `generate_part_from_mouser`, `generate_connector`, `generate_footprint_soic/_qfn/_bga/_dip/_twopad`, `generate_footprint` (SOT-23, diodes, QFP, TO-92 / 220 / 252, any land pad by pad), `calculate_land_pattern` (a package drawing's min / max to IPC-7351B pads), `search_kicad_library` (stock footprints and symbols by package or part number), `validate_footprint` (check an existing `.kicad_mod`), `extract_datasheet_layout`, `fetch_footprint`, `attach_3d_model`, `find_3d_model` |
| **Mechanical** (enclosure fit, board outline, 3D) | `check_enclosure_fit`, `enclosure_to_board_outline`, `import_board_outline` (DXF), `enclosure_to_solid_spec`, `export_pcb_3d`, `component_heights`, `check_mount_agreement` |
| **Test & DFT** | `plan_test_points`, `dft_coverage`, `list_test_profiles`, `audit_assembly_marks` |
| **Export & inspect** the fab bundle | `export_fab_package`, `export`, `panelize_board`, `generate_impedance_coupons`, `inspect_gerbers`, `diff_gerbers_vs_pcb`, `copper_balance_report`, `add_copper_thieving`, `list_fab_profiles`, `validate_against_fab`, `bom_variants_supported`. Each manufacturer is a file of sourced, dated figures, and you can add your own: [`docs/fab_profiles.md`](docs/fab_profiles.md) |
| **Quote** the board and assembly | `quote_board`, `compare_fab_quotes`, `estimate_pcba_cost`, `estimate_process_cost_delta`, `list_fab_quote_backends` |
| **Serve** a KiCad HTTP library | `start_library_server`, `stop_library_server` |
| **Server & environment** | `server_info` (release + per-package versions, tool profile), `kicad_version`, `ensure_project_file` (give a detached board its `.kicad_pro`, SR-2410), `inspect_checkpoint`, `list_footprint_backends`, `list_supply_backends`, `list_corpus_parts`, `list_passive_packages`, `describe_part` |

Tool bodies live in per-domain modules under
[`packages/silkrein/src/silkrein/server/tools/`](packages/silkrein/src/silkrein/server/tools/)
(plus the 18 openEMS tools in
[`openems/server.py`](packages/silkrein-em/src/silkrein/em/openems/server.py));
registration is an import side effect of
[`server.py`](packages/silkrein/src/silkrein/server/server.py). The largest tool
modules are `parts` (23), `signal_integrity` (19), `fab` (18), openEMS (18),
`analysis` (17), `routing` (16), `ipc` (15) and `placement` (14). To get the live
list, run:

```bash
python -c "import asyncio, kicad_mcp.server as s; print(len(asyncio.run(s.mcp.list_tools())))"
```

`KICAD_MCP_TOOL_PROFILE` (see [Running the server](#running-the-server)) serves a
smaller slice of the surface.

---

## Core workflow loops

### Authoring (Phase 4): spec → bundle → verify → eyeball

When generating a KiCad project from a spec, **three steps run every time, in order**:

1. **`build_project(spec, out_dir, project_name)`** — emits `.kicad_pro` +
   `.kicad_sch` + `.kicad_pcb` + a sidecar `<name>.kicad_mcp.lock.json` that
   records last-emitted part positions. Re-running `build_project` **preserves
   hand edits** to the `.kicad_sch` via that lock file — it's the
   edit-preservation contract, so don't delete it casually. The schematic is
   drawn by **`sch_gd`** (`engine="auto"`, the default), a layered
   graph-drawing pipeline: a binary correctness gate (LETHAL/HARD defects),
   recognize-then-draw motif templates (decouplers, dividers, RC filters,
   crystals, op-amp stages…), constrained placement, and orthogonal wire
   routing, with a placement-lever selector scored by a separate legibility
   score. Rebuilds are byte-stable and netlist-equivalence-gated: kicad-cli's
   netlist of the emitted sheet is compared with the spec's nets and returned as
   `netlist_partition` (a short or an open refuses the build under
   `strict_net_merge`). A per-sheet `<sheet>.kicad_mcp.reuse.json` cache lets a
   rebuild whose schematic inputs did not change keep the sheet instead of
   re-running the lever search. The old `engine="legacy"` emitter was removed
   (SR-1732) and now raises; `"auto"` and `"sch_gd"` are the same engine.
2. **`kicad-cli sch erc` / `kicad-cli pcb drc`** (`verify`) — structured
   validation. Zero errors is the minimum bar; `isolated_pin_label` warnings on
   external interface pins are expected. The emitted project ships
   `rule_severities` overrides for cosmetic warnings, so any DRC violation left
   is actionable.
   The same result carries `bring_up` (boot straps, boot sequence, power cycles,
   floating control pins, voltage mismatches, BOOT / COMP / SS wiring) and
   `legibility` (LETHAL / HARD counts over every sheet). `not_assessed` there means nothing was recognised to
   check; it is not a pass.
3. **`render_schematic(sch_path, out_png)` — render to PNG and *actually look at
   the image*.** ERC-clean doesn't mean legible. `score_schematic` grades
   legibility programmatically and `refine_region` steers a named region, but
   the aesthetic eyeball loop is the only thing that catches layout regressions;
   **never skip it.**

### Top-down synthesis (Phase 18, SR-98): requirement → verified design

`synthesize_design` orchestrates the analog/mixed-signal branch: it picks an
architecture (`decide_architecture`), derives rails and regulators
(`synthesize_power_tree`), solves filter component values (`synthesize_filter`),
sizes matching networks (`synthesize_matching_network`) and digital-filter
paths (`size_digital_filter_path`), and — with `part_selection="triage"` —
selects real in-stock MPNs via the triage engine, landing a board at ERC 0.

### Placement + routing + fab (Phases 5–6, 14–20)

`build_project(place_board=True)` places the board. With a board size it is the
floorplan (`authoring/pcb/floorplan/`), which moves all parts together until
connections are short and uncrossed, capacitors sit at their pins and connectors
at an edge ([what it reads](docs/placement_brief.md)). Without one, or with a
layout recipe, it is the cascade (`authoring/pcb/board_placer.py`): a
cascade→pack→legalize→refine pass that is datasheet-recipe aware (companion
decaps, FB dividers, output-cap rows). It emits an unrouted PCB with an `Edge.Cuts` outline (auto bounding-box,
or a fixed `BoardSpec.size_mm`). A 2-layer board also carries a GND pour
outline on `B.Cu` by default (#163), pads joined solid: the result's
`ground_pour` says net, layer and why; `"board": {"ground_pour": false}` or `generate_pours=False` opts out,
and boards with more layers get no pour unless asked (limits in
`LIMITATIONS.md`). Each reference is printed where it can be read beside its own part, those that
fit nowhere are left off and named in `warnings`, and a board too full for most of them gets none.
`"board": {"silk_references": "library"}` leaves them where the footprints have them, `"arrange"`
prints the few that fit on a full board too, `"none"` prints none. From there:

1. **`autoroute` / `cooperative_route`** — `autoroute` routes headlessly and
   returns a DRC delta + routed `.kicad_pcb`. Its `engine=` picks the router:
   `"freerouting"` (default; the pinned FR 2.6.0 needs Java 25, via `FREEROUTING_JAVA`),
   `"krt"` (KiCadRoutingTools natively, held to the board's rules),
   `"krt_then_fr"` (KRT, then Freerouting finishes around the locked copper;
   needs a 2.3.0+ jar, which the pinned 2.6.0 is), or `"best"`, which runs
   several arms on the same board and keeps the winner. A board with zero DRC
   errors beats any board with errors; ties go to the lowest (unconnected, DRC
   errors, vias, track length). No engine wins every board. The verdict is
   always KiCad's own DRC after a zone refill, never a router's self-report.
   **Any registered external router is an engine too** (SR-3283): the built-in
   specs `topola` (DSN/SES), `gridless` and `trouting` (`.kicad_pcb`), plus any
   declared in the JSON file named by `$SILKREIN_ROUTERS`; they are found
   through their env vars and never downloaded, and `router_backends` lists
   them. **Two-stage pipelines** (SR-3389) — `trouting_then_krt`,
   `trouting_then_fr`, `fr_then_trouting`, `krt_then_trouting`,
   `gridless_then_fr`, `gridless_then_trouting` — route with A, rip A's error
   nets and let B finish around A's locked copper. `best` runs
   `freerouting`, `krt`, `krt_then_fr`, `trouting` and `trouting_then_krt` by
   default (`DEFAULT_BEST_ARMS` in `autorouter/engines.py`); an arm whose router
   is not installed reports `unavailable`. Bench records live in
   `design/router_bench/`.
   `cooperative_route` hands a Freerouting residual to KRT, and
   `route_through_waypoints` steers nets through chosen points. Dense boards
   can hit local minima, so expect partial solutions and iterate per net
   (`diagnose_routability` explains why nets won't route). Diff pairs,
   length-matched groups and planes have dedicated tools (`route_diff_pairs`,
   `route_length_matched`, `route_planes` / `repair_planes` / `stitch_planes`).
   `add_teardrops` gives the finished board teardrops, whichever router drew it.
2. **`export_fab_package(project, out_dir, bom_variants=["jlcpcb"], ...)`** —
   one call → gerbers + drill + pick-and-place + BOM (raw + vendor variants) +
   PCB/schematic PDFs + STEP + `manifest.json` with per-file SHA-256 + optional
   zip. `inspect_gerbers` / `diff_gerbers_vs_pcb` are the read side of the
   bundle, and `panelize_board` builds a panel.
3. **`quote_board` / `compare_fab_quotes` / `estimate_pcba_cost`** (Phase 20) —
   price the bare board (an always-available offline analytical model, OSH
   Park's published rates, and PCBWay's partner API when `PCBWAY_API_KEY` is
   set) plus assembly; `estimate_process_cost_delta` prices process upgrades
   (extra layers, microvia/HDI, heavier copper, ENIG, controlled impedance,
   tighter track/drill) against the base quote and flags infeasible ones.

For PCB eyeball review, `python kicad_mcp/scripts/review_board.py` writes a
composite plus one PNG per copper layer.

### Mutation (Phases 1–2): snapshot → commit → snapshot → delta

Every IPC mutation wraps its commit in `_run_with_drc`: snapshot the in-memory
board, push the kipy commit, re-snapshot, diff. Result is
`{drc_before, drc_after, drc_delta}`. The user's saved file is never touched.
`batched=True` defers DRC to `ipc_end_batch()` — use it for anything multi-step
(measured ~5× faster for 5 ops, scaling toward 10×).

### Query (Phase 3): read before you write

`find_footprints`, `describe_net`, `describe_region`, `board_summary`, and
`diff_boards` are cheap and agent-friendly — use them to reason about existing
state instead of dumping whole-board listings. The first four read the
`.kicad_pcb` you give as `pcb_path`, or without one the board open in KiCad.

---

## Part sourcing, generation & 3D

This is the "get a real, buyable, manufacturable part into the design" stack.
It has three layers — **source** (find an existing part + its CAD), **generate**
(synthesize CAD when none exists), and **3D** (attach or build a solid body).

### Sourcing — search, supply, triage

| Capability | Tools | Backend / status | Auth |
|---|---|---|---|
| **Keyword / MPN search** | `find_parts` (DigiKey), `find_parts_mouser`, `lookup_parts_mouser` | Full | DigiKey OAuth2 creds / `MOUSER_API_KEY` |
| **Unified supply** (stock / price / lifecycle / MOQ) | `resolve_supply` | Full — spans **DigiKey + Mouser + LCSC + JLC** in one call, ranked best-first, degrades per-source | optional per source |
| **JLCPCB assembly catalog** | `download_jlc_parts_snapshot`, `annotate_lcsc_part_numbers` | Full (live-verified) — basic/extended flag, assembly stock, MOQ, price tiers | none (public JLC API) |
| **Live BOM pricing** | `price_bom_mouser` | Full (display-only) | `MOUSER_API_KEY` |
| **Spec-driven triage** | `triage_parts` | Full — requirement spec → ranked meets/marginal/fails shortlist (18 part classes: regulators, op-amps, MOSFETs, inductors, MCUs, …), offline or auto-candidate | none / DigiKey or Mouser creds |
| **Datasheet table for triage** | `extract_electrical_characteristics`, `save_electrical_characteristics` | The calling agent reads the pages the first tool returns and saves the rows with the second; the paid model pass is built but has not been run or benchmarked | none (`ANTHROPIC_API_KEY` for the paid pass) |
| **Characteristic curves** | `extract_characteristic_curves` | Partial — plots drawn as lines, with their labels and conditions, to a cached file and a check image per plot; raster plots and plots with two y axes are refused by name | none (needs poppler) |
| **Part comparison** | `compare_parts`, `record_part_selection`, `check_part_selections` | Partial — up to 12 parts side by side as one offline HTML page, a CSV and JSON: why each part lost, what would change that, every value with its condition and source; a record of the choice, and a check that the design still uses it. Mouser data is shown in the result only, never saved | none |
| **Whole-solution comparison** | `compare_solutions` | Partial — regulators with the parts around each (your list, a saved application circuit, or sized from ripple, load step and DC bias): cost per board at the build quantity, summed courtyards, tallest part, part count, stock in boards; what is unknown makes a total "at least". Sizing is a first pass, not a loop or thermal design | none |
| **Circuit → real MPNs / footprints** | `resolve_circuit_mpns`, `resolve_circuit_footprints` | Full (LLM-backed netlist resolve) | KiCad libraries, then LCSC (no key) |
| **Datasheet fetch** | `fetch_datasheet` | Partial — TI / ST / ON / NXP / Diodes / ADI resolve; **Microchip, Infineon, most Xilinx do not yet** (see SR-250) | none |

**CAD-footprint backends** (behind `fetch_footprint` / `generate_part`,
registry order `kicad_builtin → cern → lcsc → digikey → ultralibrarian`):

| Backend | Status | Auth / dep |
|---|---|---|
| **CERN KiCad libraries** (~20k order codes; strong on connectors) | Full — symbol + footprint, no 3D; downloaded a file at a time from a pinned commit. `SILKREIN_CERN_LIB` names a local clone, or `off` | none, needs `git` |
| **LCSC / EasyEDA** (~500k parts) | Full — symbol + footprint + 3D via `easyeda2kicad` | none, `pip install '.[lcsc]'` |
| **DigiKey + Ultra Librarian** | Full — OAuth2 Product Search V4 + UL CAD bundle from `/media` | `DIGIKEY_CLIENT_ID` + `DIGIKEY_CLIENT_SECRET` |
| **Ultra Librarian** | Full — via DigiKey mirror or a pre-downloaded local bundle (no live UL scrape by design) | DigiKey creds or local bundle |
| **KiCad built-in libraries** | Full — indexes installed stock symbol/footprint libs | local KiCad install |
| **Mouser** | Metadata / price / stock **only — never CAD** (Mouser serves no CAD, by design) | `MOUSER_API_KEY` |
| **SnapEDA / SnapMagic** | **Retired** — unverified stub, not in the fetch order and not registered as a backend; the code survives in `footprints/snapeda.py` (`ENABLED = False`) for future verification only (see SR-251) | approval-gated key |

### Generation — synthesize CAD when no vendor part exists

- **Footprint generators** (`generate_part`, `generate_footprint_*`) — 12
  parametric families: chip 2-pad (0201–1210), SOD, DO-214, SOIC/SOP/TSSOP/SSOP/
  MSOP/POWERSO, TO-92, SOT-23, TO-220/247, TO-252/263/268 (DPAK/D2PAK/D3PAK),
  LQFP/TQFP/PQFP, DIP, QFN/DFN/LGA, and BGA/WLCSP (geometry only — signal→ball
  mapping is caller-supplied). Written by our own `.kicad_mod` writer, optional
  `kicad-cli` DRC gate.
- **Symbol generators** — single-unit, role-banked (power top / ground bottom /
  control left / ports right for ≥12-pin parts), and multi-unit for **op-amp and
  74xx** topologies (other multi-block parts emit as a single unit).
- **Connector generators** (`generate_connector`) — pin headers (THT + SMT),
  JST PH/SH/GH/ZH/XH, screw terminals, FFC/FPC, and a 16-pin USB-2 USB-C
  receptacle. Parametric, no LLM.
- **Datasheet → part extraction** (`generate_part`, `extract_datasheet_layout`)
  — an Anthropic-LLM pipeline turns a datasheet PDF into a `FootprintExtraction`
  (dims/pads), a symbol, and (Phase 11a) a circuit netlist draft. `generate_part`
  asks its sources in this order: a given Ultra Librarian bundle → KiCad built-in →
  downloaded UL folder → checkpoint → CERN → LCSC → local PDF → fetch+extract →
  DigiKey (opt-in). Every part is then compared with an independent footprint and reported
  as `confirmed`, `unconfirmed` or `contradicted`
  ([how](design/footprint_symbol_methodology_570.md)). Needs `[extract]` +
  `ANTHROPIC_API_KEY`.

### 3D CAD

- **Attach existing models** (`attach_3d_model`, `find_3d_model`) — Full,
  pure-Python. Indexes KiCad's bundled `*.3dshapes` + UL trees and writes
  `(model …)` blocks into `.kicad_mod` files. The placed model's box is checked
  against the courtyard, the drawn package and the board surface; a check that
  could not be made says `unchecked`. An absolute path is never written silently.
- **Generate parametric bodies** — `.wrl` mesh bodies (box/SOIC/QFN/QFP/SOT/
  cylindrical, pure-Python, Full) and real parametric **STEP solids** via
  `build123d`/OpenCASCADE (opt-in `[solids]` extra; graceful WRL degrade when
  absent). Mesh→STEP is an intentional honest stub — use the solids path.
- **Heights** (`component_heights`) — 4-tier z-derivation (attached STEP bbox →
  generated WRL bbox → JEDEC/datasheet heuristic table → unknown), always
  labelling a guess as `heuristic`.
- **Whole-board 3D** (`export_pcb_3d`) — shells out to `kicad-cli` to export the
  assembled board (step/stl/glb/vrml/ply/brep/xao); relies on the per-footprint
  `(model …)` blocks the attach path writes.
- **`install_3d_library`** — extracts a KiCad AppImage's bundled 3D tree
  (Linux/AppImage-specific).

---

## The circuit spec

The authoring input is a small, declarative JSON contract
(`PartSpec` / `NetSpec` / `CircuitSpec` in
[`silkrein/core/authoring/pcb/spec_model.py`](packages/silkrein-core/src/silkrein/core/authoring/pcb/spec_model.py),
re-exported by the `authoring.pcb_writer` facade).
A real fixture (`tests/datasets/keepout/A_row_of_socs.spec.json`):

```json
{
  "parts": [
    { "ref": "U1", "value": "U_FN1", "footprint": "SOIC-8" },
    { "ref": "U2", "value": "U_FN2", "footprint": "SOIC-8" },
    { "ref": "U3", "value": "U_FN3", "footprint": "SOIC-8" },
    { "ref": "U4", "value": "U_FN4", "footprint": "SOIC-8" }
  ],
  "nets": [
    { "name": "VCC", "nodes": [["U1", "8"], ["U2", "8"], ["U3", "8"], ["U4", "8"]] },
    { "name": "GND", "nodes": [["U1", "4"], ["U2", "4"], ["U3", "4"], ["U4", "4"]] },
    { "name": "BUS_DATA", "nodes": [["U1", "2"], ["U2", "2"], ["U3", "2"], ["U4", "2"]] }
  ]
}
```

- **`PartSpec`**: `ref`, `value`, `footprint` (catalog key, e.g. `SOIC-8`), with
  optional `at_mm` / `rotation_deg`, `pcb_at_mm` / `pcb_rotation_deg` and
  `sch_at_mm` / `sch_rotation_deg` positions.
- **`NetSpec`**: `name` + `nodes`, a list of `[ref, pad]` pairs.
- **`CircuitSpec`**: `parts` + `nets`.

**Where parts go.** `at_mm` / `rotation_deg` seed the place on a searched sheet;
changing one can redraw the schematic, the slow part of a build. `pcb_at_mm` /
`pcb_rotation_deg` place the footprint and never change the schematic; where
absent, the board uses `at_mm` / `rotation_deg`. `sch_at_mm` / `sch_rotation_deg`
pose only the symbol: pins the sheet holds exactly (`schematic_pins`), or the
build refuses. `{"ref": "U1", ..., "pcb_rotation_deg": 90}` turns U1's footprint
and leaves the sheet as it was. `place_board=True` holds a part at its `pcb_at_mm`
/ `pcb_rotation_deg` and places the others round it; a layout recipe or
`<name>.constraints.json` entry wins, and a pose not kept is in the warnings.
`place_board=False` emits the positions as given. Unset, a part with its own
position stays there. Parts stacked on one point go to the placer.

`sch_at_mm` is two numbers on the 1.27 mm grid and `sch_rotation_deg` a multiple
of 90; a value that cannot be used refuses the build with a `SchematicBuildError`
(code `pose_invalid`). Legacy `at_mm` / `rotation_deg` only seed the layout: a
sheet split into several blocks places its parts itself. A `sch_*` pose is a pin
on every sheet: the pinned parts start at their pins and move as one body through
the layout, a motif that would move one is withdrawn (named in
`schematic_pins.motifs_withdrawn`), and a part some later pass still moved is put
back on its pin with its wires repaired. Two pinned bodies that overlap are
`pose_conflict`, a pin off every sheet is `pose_off_sheet`, and a pinned layout
whose netlist opens or shorts a spec net is `pose_unroutable`. `schematic_pins`
lists every pin (`asked`, `kept`, and per part what was asked, what the sheet
has, and how far the layout had drifted it).

A multi-unit part takes a pose per unit: list the ref once per unit, each entry with
its `unit` and its own `sch_at_mm`, for example `{"ref": "U1", "unit": 2, ...,
"sch_at_mm": [101.6, 114.3]}`. `schematic_pins` names that pin `U1#u2`.

When the sheet does not keep a legacy `at_mm` / `rotation_deg`, `warnings` has one
line with the number of parts and the `sch_*` key to write instead; `schematic_overrides`
lists each part with its asked and drawn pose.

> Symbol/footprint names must be library-qualified where KiCad expects it
> (`Device:R`, not `R`) or pin resolution silently breaks. Power nets need
> `power:GND` + `power:PWR_FLAG` together so ERC's `power_pin_not_driven` check
> is satisfied. Many more such traps are catalogued in
> [`LIMITATIONS.md`](LIMITATIONS.md).

---

## Repository layout

```
SilkRein/
├── packages/                  # the code: eleven silkrein-* distributions (uv workspace)
│   ├── silkrein-core/        # L0  S-expr I/O, kicad-cli, DRC, IPC, board/schematic
│   │                          #     reading, the circuit + board spec model, stackups
│   ├── silkrein-parts/       # L1  footprints, symbols, connectors, 3D, datasheets,
│   │                          #     LLM part extraction, sourcing + triage, resolvers
│   ├── silkrein-analysis/    # L1  PDN, enhanced ERC trees, impedance/IBIS, SPICE,
│   │                          #     layout-rule derivation, thermal, reliability, trace
│   ├── silkrein-route/       # L1  Freerouting, KRT, external + hybrid routers, fanout,
│   │                          #     diff pairs, length match, planes, routability
│   ├── silkrein-schematic/   # L2  sch_gd schematic engine, trace solver, lock file,
│   │                          #     schematic edit tools
│   ├── silkrein-layout/      # L2  board emission, board placer, recipes, BGA escape,
│   │                          #     board craft, schematic↔board sync
│   ├── silkrein-em/          # L2  openEMS FDTD + antenna synthesis (+ its tools)
│   ├── silkrein-firmware/    # L2  pin maps, pinmux checks, Zephyr board skeletons
│   ├── silkrein-fab/         # L2  fab package, gerber inspection, panels, quoting,
│   │                          #     copper balance/thieving, enclosures
│   ├── silkrein-authoring/   # L3  build_project and its stages, design synthesis,
│   │                          #     templates, review sub-agent
│   └── silkrein/             # L4  the MCP server (the bundle): mcp_app, server,
│                              #     tools/ (one module per domain), tool profiles
├── kicad_mcp/                 # the legacy project shell
│   ├── kicad_mcp/             # one-line aliases from every old module path to its
│   │                          #   moved module (going away, #638) + ci_solver_job
│   ├── tests/                 # pytest suite (~1,350 test modules) + datasets/,
│   │                          #   goldens, floors and registry fixtures
│   ├── scripts/               # gate train, review_board.py, layout_ruler_guard.py,
│   │                          #   probes/censuses
│   ├── docs/                  # antenna workflow, draw grammar, MCP deployment,
│   │                          #   writing a vendor plugin
│   ├── examples/              # per-phase worked examples
│   ├── renders/               # render outputs: <category>/<YYYY-MM-DD>/<label>/
│   └── pyproject.toml         # the kicad-mcp distribution (console script, extras,
│                              #   pytest + ruff config)
├── docs/                      # architecture.md (how the packages work), agent claims
├── design/                    # design notes, kickoffs and verdicts per issue
│                              #   (router_bench/ holds the router bench records)
├── evals/                     # end-to-end agent eval harness (model + tools
│                              #   on natural-language design prompts)
├── experiments/               # A/B experiments and their artifacts
├── pmars_corpus/              # hand-authored sub-circuit templates for PMARS
├── scripts/                   # solar_charger + benchmark utilities
├── renders/                   # legacy render tree (don't write here)
├── references/KiCadRoutingTools/  # KRT cooperative router (git submodule)
├── solar_charger/             # 115-part, 4-sheet integration testbed
├── .github/                   # hosted CI workflow, ratchets, deselect ledger,
│                              #   provisioning (Freerouting, KRT, trouting, ibischk)
├── PHASES.md                  # roadmap / status (read first)
├── LIMITATIONS.md             # known quirks & blind spots
├── CLAUDE.md                  # guide for AI coding agents
├── CONTRIBUTING.md            # setup, issue-first flow, checks, licence of contributions
├── NOTICE                     # Apache-2.0 NOTICE
└── THIRD_PARTY_NOTICES.md
```

Each package keeps its modules at the path they had under `kicad_mcp/kicad_mcp/`,
below its own `src/silkrein/<name>/` (e.g. `kicad_mcp/authoring/sch_gd/glue.py` is
now `packages/silkrein-schematic/src/silkrein/schematic/authoring/sch_gd/glue.py`).
A package may import only the packages below it; `.github/layer_ratchet.py` holds
that at zero crossings. [`packages/README.md`](packages/README.md) has the layer
table and versioning rules ([`packages/VERSIONING.md`](packages/VERSIONING.md));
[`docs/architecture.md`](docs/architecture.md) explains how each package works and
how they fit together; `layer_ratchet.py --which <module>` names a module's package.

---

## Installation

Requires **Python ≥ 3.11** and **KiCad 10** (for `kicad-cli` and IPC). On
Ubuntu: `sudo add-apt-repository ppa:kicad/kicad-10.0-releases && sudo apt install kicad`.

**In the Claude desktop app** (chat and Cowork), install KiCad 10, then download
`silkrein-<version>.mcpb` from the
[latest release](https://github.com/gchen19/SilkRein/releases/latest) and open it:
[guide](docs/desktop_extension.md).

For any other MCP client, install the server from [PyPI](https://pypi.org/project/silkrein/) and
[register it with your MCP client](packages/silkrein/README.md#install):

```bash
pip install silkrein                # add extras as in "silkrein[gerber,plot]"
```

(`kicad-mcp` on PyPI is a different project.) The rest of this section is for working on
SilkRein, or for the setup scripts under `.github/`, which the packages do not include.

```bash
git clone https://github.com/gchen19/SilkRein.git
cd SilkRein
```

The repo is a [uv](https://docs.astral.sh/uv/) workspace, so the quickest setup is
`uv sync --all-packages --extra dev` (one `.venv` at the root, with every package
editable). The plain-pip route below also works, and it is what CI uses:

```bash
cd kicad_mcp
python -m venv .venv && source .venv/bin/activate
pip install -e .                          # core
pip install -e ".[dev]"                   # + live-board IPC + pytest/xdist/ruff/mypy
pip install -e ".[extract,lcsc]"          # + datasheet extraction + LCSC parts
```

To run the server without the legacy `kicad_mcp` folder, install the packages
themselves, with either tool:

```bash
uv sync --package silkrein                        # add --extra ipc, --extra extract, …
pip install -r packages/editable.txt              # the same with plain pip
pip install -e "packages/silkrein[ipc,extract]"   # then any extras
```

The `kicad_mcp` route differs in one way worth knowing: it installs none of the
`silkrein-*` packages. Importing `kicad_mcp` puts `packages/*/src` on `sys.path`
first, so the server and tests work, but `import silkrein.…` and
`python -m silkrein.…` on their own do not. That folder is being retired (#638); for
now it still holds the tests and the `dev` extra.

Each package declares what it imports in its own `pyproject.toml`; the `silkrein`
bundle adds `mcp` (capped `<2`: the server is built on FastMCP, which mcp 2.x
removed), `anyio`, `pydantic`, and `Pillow` for cropped renders.

Optional extras:

| Extra | Pulls in | Enables |
|---|---|---|
| `ipc` | `kicad-python` (kipy) | live-board mutation + query tools |
| `plot` (packages only) | `matplotlib` | plots, gerber PNGs |
| `dev` (`kicad_mcp` only) | `pytest`, `pytest-xdist`, `reportlab`, `matplotlib`, `Pillow`, `scipy`, `ruff`, `mypy`, and the packages of `gerber`, `extract`, `lcsc` and `ipc` | test suite (xdist is required by the gate train and CI), PDF generation, lint ratchet |
| `gerber` | `gerbonara` | gerber/Excellon inspection (`inspect_gerbers`) |
| `extract` | `anthropic`, `pypdf` | datasheet → footprint/symbol/circuit |
| `lcsc` | `easyeda2kicad` | LCSC/EasyEDA part catalog (~500k parts) |
| `solids` | `build123d` (OCP/OpenCASCADE) | real parametric STEP solid bodies |
| `digikey` (`kicad_mcp` only) | — (stdlib) | DigiKey + Ultra Librarian backend (needs `DIGIKEY_CLIENT_ID`/`DIGIKEY_CLIENT_SECRET`) |
| `embeddings` (`kicad_mcp` only) | `sentence-transformers`, `scikit-learn` | embedding-based subsystem inference (~750 MB torch) |

**Credential-gated, no extra needed** (pure stdlib + network): **Mouser**
(`MOUSER_API_KEY` → `find_parts_mouser`, `price_bom_mouser`, `resolve_supply`)
**JLCPCB** (no key → `resolve_supply`, `download_jlc_parts_snapshot`), and
**PCBWay** quoting (`PCBWAY_API_KEY` → `quote_board`). Store keys with
`python -m silkrein.core.credentials set <NAME>`, not in a client config or a shell
startup file: [`docs/supplier_keys.md`](docs/supplier_keys.md).

### External tools

| Tool | Used for | Notes |
|---|---|---|
| **KiCad 10 / `kicad-cli`** | ERC, DRC, render, gerber/drill/STEP/PDF/BOM | required (found via `$KICAD_BIN`, PATH, or standard install paths) |
| **trouting** (optional) | a default `best` arm, external router | `kicad_mcp/.venv/bin/python .github/provision_trouting.py` (pinned commit + KiCad's Python with its deps under `~/.local/opt/trouting/`); its `best` row reads `unavailable` without it. `topola` / `gridless` are found through their env vars and never downloaded |
| **Freerouting** (`.jar`) | headless autorouting | `python .github/provision_freerouting.py` downloads the pinned **2.6.0** jar (SHA-256 checked) to `~/.local/opt/freerouting/`; needs **Java 25** (`FREEROUTING_JAVA`); `FREEROUTING_JAR` overrides; `@freerouting` tests skipped by default |
| **KiCadRoutingTools** (submodule, optional) | KRT routing engine, cooperative routing, routability diagnostics | the official [drandyhaas/KiCadRoutingTools](https://github.com/drandyhaas/KiCadRoutingTools) (MIT) at a pinned version, plus a few [patches](packages/silkrein-route/src/silkrein/route/autorouter/krt_patches/README.md). `kicad_mcp/.venv/bin/python .github/provision_krt.py` checks it out, applies the patches, links deps, copies or builds the rust `grid_router.so` and verifies with a real route; `KICAD_ROUTING_TOOLS_DIR` names another checkout |
| **ngspice** | SPICE simulation (Phase 7a) | headless batch mode |
| **openEMS** | FDTD field solver (Phase 7c) | optional Python bindings (`CSXCAD`/`openEMS`) |
| **build123d** | parametric STEP solids | optional `[solids]` extra (OCP wheels are a large download) |
| **poppler** (optional) | reading tables from datasheet PDFs; `pdftoppm` draws the pictures of schematics and boards where it is installed | without it `pypdfium2`, which comes with the packages, draws them |

---

## Running the server

```bash
silkrein                          # console script: with no argument, the MCP server
silkrein verify board.kicad_pro   # with a tool's name, that tool, from the shell
python -m silkrein.server.server  # the same as a module, where the packages are installed
python -m kicad_mcp.server        # the old name; works after `pip install -e kicad_mcp` too
```

**From a shell, a script or CI.** Every tool that works on files is also a command: `silkrein tools <word>` finds one, `silkrein help <tool>` shows its flags, and the exit code says whether it is clean. See [`docs/command_line.md`](docs/command_line.md).

**Upgrading from before the rename?** Run your install command again after pulling (`uv sync --all-packages --extra dev`, or `pip install -e .` in `kicad_mcp/`). Until you do, only `kicad-mcp` and `python -m kicad_mcp.server` start the server.

Two things stop working: <!-- legacy-name --> `python -m silkroute.server.server` (use a command above) and `import silkroute.…` (now `import silkrein.…`, so `silkroute.core` is `silkrein.core`). The server now introduces itself to clients as `silkrein`, not `kicad-mcp`, and `server_info` lists the packages as `silkrein-*`.

These still work: <!-- legacy-name --> `SILKROUTE_*` settings and the `silkroute_*` keys in DRC reports (until v1.0), and, from a checkout, the `kicad-mcp` command, `python -m kicad_mcp.server` and `import kicad_mcp` (until the `kicad_mcp` folder is retired, #638: move to `silkrein`).

Register it with your MCP client (Claude Desktop / Claude Code / etc.) the same
way as any stdio MCP server, pointing at the `silkrein` command (`kicad-mcp` still works). File-emitting
and `kicad-cli` tools work without a running KiCad GUI; IPC tools require KiCad's
PCB editor open with the API enabled and a board loaded (they self-skip cleanly
otherwise). Sourcing/generation tools that call external vendor APIs no-op
cleanly when their credentials or optional deps are absent.

Server environment knobs:

| Variable | Effect |
|---|---|
| `KICAD_MCP_WORKSPACE_ROOT` | Confine every path-bearing tool argument to this root; `..`, out-of-root absolute paths and escaping symlinks are rejected. Covers inputs and outputs, paths nested in dict/list arguments (a SPICE model's `lib_path`, an IBIS `path`), name fragments joined to a base (`project_name`, `label`), URLs (`http(s)` only — `file://` is refused), and an explicit `appimage_path` (refused: the tool would execute it). The table is `kicad_mcp/path_policy.py`; a test fails on any tool parameter that looks like a path and is not in it (SR-2605). Library ids in a spec or a resolver (`footprint`, `symbol`, a library catalog entry) may not carry an absolute path, a separator or `..` in either half, a resolved item may not be a symlink out of its library, and a board's 3D model path is read only inside the workspace or KiCad's 3D model directory (SR-2655). SPICE decks are scanned too, just before ngspice runs: an `.include` / `.lib` / `.osdi` / XSPICE `file=` that leaves the root (in `directives`, a `.cir`, an included library or a schematic `Sim.Library`) is refused by name, and `.control` blocks may run only analysis/output commands — `shell`, `cd`, `load`, `source` outside the root and writes outside it are refused (SR-2654). Unset = no confinement. |
| `KICAD_MCP_CALL_LOG` | Append one JSON line per tool call (tool, argument *shape*, duration, success) to this file. Unset = off. |
| `KICAD_MCP_OFFLOAD` | Long tool calls run on a bounded worker-thread pool so the event loop stays responsive (default on; `0` = inline). |
| `KICAD_MCP_MAX_WORKERS` | Size of that worker pool. |
| `KICAD_MCP_PROTECT_STDOUT` | Serve the stdio transport on a private duplicate of fd 1 and point fd 1 at stderr, so an engine that redirects stdout into its log (openEMS, for the length of a solve), a stray `print()` or a child process cannot swallow or corrupt the protocol (SR-2257; default on, `0` = the SDK's bare `sys.stdout`). |
| `KICAD_MCP_TOOL_PROFILE` | Register only a named slice of the tool surface: `design`, `review`, `authoring`, `layout`, `rf`, `antenna`, `analysis`, `sourcing`, `fab`, or a comma-separated union. Unset or `all` = every tool (the default). Profiles are unions of the groups in `evals/tool_groups.json` (`design` and `review` also list single tools); `server_info.tool_profile` reports the active one. Sizes and details: `kicad_mcp/docs/mcp_deployment.md` (SR-2584). |

Tool failures come back as structured error results rather than raw
exceptions. A call with an argument the tool does not declare is refused by
name (`error: "undeclared_argument"`, with the names it does take) and nothing
runs (#656).

---

## Testing

The pytest config lives in `pyproject.toml` (`[tool.pytest.ini_options]`).

```bash
cd kicad_mcp
pytest -n 8            # default — skips freerouting, openems, bbox, slow
pytest -m freerouting  # just the autorouter tests (~30s+ each)
pytest -m openems      # tests that run the openEMS FDTD solver (~10-40s each)
pytest -m bbox         # bbox-vs-glyph correctness audits (needs Pillow + pdftoppm)
pytest -m slow         # expensive sch_gd production-path checks
pytest -m ''           # full regression — everything
```

All four markers are **deselected by default**. Geometry-only openEMS tests are
unmarked and stay in the default suite, skipping when the bindings are missing.

**Schematic-writer changes gate on the canonical train:**
`kicad_mcp/scripts/sch_gd_gate_train.sh` (run from `kicad_mcp/`). It has three
tiers: full (~60 min wall: the main group under xdist, the serial scaffold, and
the registry), `fast` (main group only, ~35-45 min) and `smoke` (for low-risk
changes). Known reds on `main` are deselected through `.github/ci_deselect.py`,
so GREEN means green.

**CI** ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on
GitHub-hosted Ubuntu runners:
- `lint + ratchets`: ruff, plus the ratchets on PRs. Lint, size, layer, version
  and docstring debt may not grow (see below). Also `uv lock --check`.
- `pytest`: KiCad 10 from the PPA and the default markers. The nightly
  schedule adds the `@freerouting` tests.

The openEMS solver, `slow` / `sch_gd_heavy` tiers and paid model evals are not
run in hosted CI. They need hours or an API key; run them locally with the
markers above.

The ratchets are the part most likely to surprise a first PR:
- the **size ratchet**: a product function of ≥ 400 lines may not grow, and a
  module of ≥ 1,500 lines may grow by at most 20 lines;
- the **lint ratchet**: a broader ruff rule set than the hard gate, whose
  finding count may not rise over the merge base;
- the **layer ratchet**: no new imports across the `silkrein-*` package layers.

Run them before pushing:
`kicad_mcp/.venv/bin/python .github/lint_ratchet.py --vs-base origin/main`
(and the same for `size_ratchet.py`, `layer_ratchet.py`).

**`evals/`** is a separate, end-to-end harness. It gives a model the MCP tool
surface and a natural-language design prompt, then grades whether the agent
carried it to a verified board. See [`evals/README.md`](evals/README.md).

**`solar_charger/`** is the integration testbed — a real 115-part design with 4
copper layers, hierarchical sheets (root + 3 sub-sheets), and the messy edge
cases synthetic fixtures miss. Most IPC tests require its board open in KiCad and
skip cleanly when it isn't. The standing rule: *don't break `solar_charger`.*

---

## Gotchas worth knowing up front

- `.kicad_sch` format version is `20250114`; `.kicad_pcb` is `20241229` — they
  bump independently.
- `lib_symbols` entries must use the library-qualified name (`Device:R`).
- Pad rotation is applied by the **outer footprint** `(at fx fy frot)`; pad
  `(at px py)` stays in footprint-local coords — don't pre-rotate or you'll
  double-rotate downstream.
- `Box2.merge` mutates in place and returns `None`; a `Pad` carries no parent
  pointer — build a pad→footprint index per query.
- Freerouting 2.x defaults to GUI-on even in CLI mode; the backend's
  `freerouting.json` + flags (`-mt 1`, GUI/telemetry off) are load-bearing.
  FR 2.2.4 loops forever on locked copper (freerouting#759), which is why
  `krt_then_fr` requires 2.3.0+ and refuses an older jar immediately.
- Mouser never yields CAD; SnapEDA is retired (unverified stub, not wired into
  the registry) — use CERN / LCSC / DigiKey / Ultra Librarian / KiCad-builtin for
  footprints.

The full list is in [`LIMITATIONS.md`](LIMITATIONS.md) and `CLAUDE.md`.

---

## Contributing

Issues and pull requests are welcome. [`CONTRIBUTING.md`](CONTRIBUTING.md)
has the full guide: clean-machine setup, the issue-first flow, the ratchets,
and the licence terms of a contribution (Apache-2.0, inbound = outbound).

- **Open an issue first** for anything beyond a small fix, so the approach can
  be agreed before you write it.
- **Every PR runs hosted CI**: ruff, the ratchets (above) and the default
  test suite. Run the tests your change touches and the ratchets
  locally first.
- **Schematic-writer (`sch_gd`) changes** also need the gate train
  (`kicad_mcp/scripts/sch_gd_gate_train.sh fast` at minimum). Paste its summary
  into the PR.
- **Board changes** (placement, routing, board emission) get a base-vs-head
  `kicad_mcp/scripts/layout_ruler_guard.py` table in the PR. See
  `.claude/skills/layout-ruler-guard/SKILL.md`.
- **Render outputs** go under
  `kicad_mcp/renders/<pcb|schematic|footprint>/<YYYY-MM-DD>/<label>/`. Resolve
  the path with `kicad_mcp.render_dir.category_render_dir(category, label)`
  rather than hardcoding it.
- Prefer emitting files directly over asking KiCad, keep verbosity high
  (counts and full lists) until a subsystem has earned a summary, and test
  against `solar_charger`.

[`CLAUDE.md`](CLAUDE.md) is the guide for AI coding agents working in this
repo, and it is worth a read for humans too.

**Issue references.** `SR-1234` in code comments, tests and `design/` docs
names an issue in the project's archived internal tracker, which is not public.
Read it as a stable label for a decision, not as a link. A bare `SR-1234` in an
issue, PR or commit means this repository's tracker.

---

## License

Licensed under the **Apache License, Version 2.0** — see [`LICENSE`](LICENSE)
and [`NOTICE`](NOTICE).

Upstream projects whose code or algorithms were ported into `kicad_mcp` keep
their own licenses; they are listed with per-file attribution in
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

SilkRein also imports copyleft libraries that are installed separately:
openEMS (GPL-3.0-or-later, optional) and Open CASCADE (LGPL-2.1 with an
exception, the `solids` extra). The `lcsc` extra runs easyeda2kicad (AGPL-3.0) as
a separate program; the `dev` extra installs it for the tests. A plain install
needs none of them, and running SilkRein yourself is unaffected. If you **redistribute it together with them**, or **host
it for other people with the `lcsc` extra**, their terms apply: see
[Copyleft libraries](THIRD_PARTY_NOTICES.md#copyleft-libraries-installed-separately).
