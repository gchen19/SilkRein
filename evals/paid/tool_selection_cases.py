"""The tool-selection corpus (SR-3143): does a tool's description make Claude pick it?

Each case is one user request, the tool profile the server would be started
with for that kind of work (``evals/tool_groups.json``), and the tool names
that count as a correct FIRST call. Graded on the first ``tool_use`` only: the
eval measures whether the descriptions route the agent, not whether it can
finish the job (that is the scenario panel's question).

Rules for a case, checked offline by ``kicad_mcp/tests/test_paid_evals_3143.py``:

* the prompt never names a tool;
* every accepted tool is served by its profile (its groups and its single ``tools``);
* ``accept`` lists every tool a careful engineer would call first, and no
  tool that only looks related. A case with one obvious tool and three
  plausible ones is a description problem worth seeing, so keep it narrow.

``confusable`` names the near-miss a wrong pick usually lands on, so the report
can print a confusion list per pair instead of a bare rate.
"""
from __future__ import annotations

# SR-3143 follow-up: the spec/BOM tools take the data itself, not a path, and the
# tool-selection call has no file-reading tool, so a prompt that only names a
# spec.json or bom.csv leaves the model nothing to call. Inline small ones.
BLINKY = (
    '{"parts": [{"ref": "J1", "value": "Conn_01x02", "footprint": "PinHeader_1x02_P2.54mm"}, '
    '{"ref": "R1", "value": "330", "footprint": "0603"}, '
    '{"ref": "D1", "value": "LED", "footprint": "0603"}], '
    '"nets": [{"name": "VIN", "nodes": [["J1", "1"], ["R1", "1"]]}, '
    '{"name": "LED_A", "nodes": [["R1", "2"], ["D1", "1"]]}, '
    '{"name": "GND", "nodes": [["D1", "2"], ["J1", "2"]]}]}'
)
AMP = (
    '{"parts": [{"ref": "U1", "value": "OPA344", "footprint": "SOT-23-5"}, '
    '{"ref": "R1", "value": "10k", "footprint": "0603"}, '
    '{"ref": "R2", "value": "100k", "footprint": "0603"}, '
    '{"ref": "C1", "value": "100n", "footprint": "0603"}], '
    '"nets": [{"name": "IN", "nodes": [["R1", "1"]]}, '
    '{"name": "INV", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "4"]]}, '
    '{"name": "OUT", "nodes": [["R2", "2"], ["U1", "1"]]}, '
    '{"name": "GND", "nodes": [["U1", "2"], ["U1", "3"]]}]}'
)

CASES: list[dict] = [
    # --- design -----------------------------------------------------------
    {"id": "des_first_board", "profile": "design",
     "prompt": "Make me a board from this circuit: " + BLINKY + ". Put the KiCad files "
               "in /work/blinky/out and call the project blinky.",
     "accept": ["build_project"], "confusable": ["build_pcb", "verify"]},
    {"id": "des_build_progress", "profile": "design",
     "prompt": "You started drawing the project in /work/amp/out ten minutes ago. How far "
               "is it?",
     "accept": ["build_status"], "confusable": ["build_project", "design_review"]},
    {"id": "des_order_files", "profile": "design",
     "prompt": "The board /work/amp/amp.kicad_pro is done and checked. Give me the files "
               "to order it from JLCPCB, in /work/amp/fab.",
     "accept": ["export_fab_package"], "confusable": ["verify", "design_review"]},
    # --- review -----------------------------------------------------------
    {"id": "rev_whole_board", "profile": "review",
     "prompt": "Review the board in /work/amp before we send it to fabrication. What is "
               "wrong with it?",
     "accept": ["design_review"], "confusable": ["verify", "check_placement"]},
    {"id": "rev_row_unlock", "profile": "review",
     "prompt": "Before I order /work/amp/amp.kicad_pro: which checks can you run from the "
               "files alone, and which ones need a number from me?",
     "accept": ["design_review"], "confusable": ["verify", "check_derating_tool"]},
    # --- authoring --------------------------------------------------------
    {"id": "auth_build_bundle", "profile": "authoring",
     "prompt": "Here is my circuit spec: " + BLINKY + ". Turn it into a full "
               "KiCad project (schematic, board and project file) in /work/blinky/out "
               "named blinky.",
     "accept": ["build_project"], "confusable": ["build_pcb", "describe_circuit"]},
    {"id": "auth_board_only", "profile": "authoring",
     "prompt": "I only need the .kicad_pcb for this spec, no schematic: " + BLINKY + ". "
               "Write it to /work/blinky/out/blinky.kicad_pcb.",
     "accept": ["build_pcb"], "confusable": ["build_project", "place_board"]},
    {"id": "auth_validate_spec", "profile": "authoring",
     "prompt": "Before I build anything, sanity-check this spec: list its parts and "
               "nets and warn me about anything unconnected. " + AMP,
     "accept": ["describe_circuit"], "confusable": ["verify", "build_project"]},
    {"id": "auth_filter_values", "profile": "authoring",
     "prompt": "I need a 4th-order Butterworth low-pass at 10 kHz into 10 kohm. "
               "What component values should I use?",
     "accept": ["synthesize_filter", "decide_architecture"],
     "confusable": ["spice_simulate"]},
    {"id": "auth_templates", "profile": "authoring",
     "prompt": "Which ready-made circuit topologies can you start a design from?",
     "accept": ["list_design_templates"], "confusable": ["synthesize_from_template"]},
    {"id": "auth_from_template", "profile": "authoring",
     "prompt": "Start me a design from the buck converter template: 12 V in, 3.3 V "
               "out at 1 A.",
     "accept": ["synthesize_from_template", "list_design_templates"],
     "confusable": ["synthesize_power_tree"]},
    {"id": "auth_power_tree", "profile": "authoring",
     "prompt": "My board runs off a 2S Li-ion pack and has an ESP32, a 5 V servo and a "
               "1.8 V sensor. Work out the rails and regulators I need.",
     "accept": ["synthesize_power_tree"], "confusable": ["synthesize_from_template"]},
    {"id": "auth_place", "profile": "authoring",
     "prompt": "Give me a sensible floorplan for this spec and write the placed board "
               "to /work/amp/placed.kicad_pcb: " + AMP,
     "accept": ["place_board"], "confusable": ["build_pcb", "build_project"]},
    {"id": "auth_render_sch", "profile": "authoring",
     "prompt": "Show me what /work/amp/amp.kicad_sch looks like as an image.",
     "accept": ["render_schematic"], "confusable": ["describe_schematic", "render_pcb"]},
    {"id": "auth_erc_drc", "profile": "authoring",
     "prompt": "Run the electrical and design rule checks on the /work/amp project and "
               "tell me what fails.",
     "accept": ["verify", "enhanced_erc_report"], "confusable": ["check_placement"]},
    {"id": "auth_add_part", "profile": "authoring",
     "prompt": "Add a 100 nF decoupling capacitor C9 to my hand-drawn schematic "
               "/work/legacy/legacy.kicad_sch.",
     "accept": ["add_part"], "confusable": ["build_project", "connect_pins"]},
    {"id": "auth_rename_net", "profile": "authoring",
     "prompt": "In /work/legacy/legacy.kicad_sch the net called N$12 is really SDA. "
               "Rename it.",
     "accept": ["rename_net"], "confusable": ["connect_pins"]},
    {"id": "auth_rotate", "profile": "authoring",
     "prompt": "U3 in /work/amp/amp.kicad_sch is drawn upside down; turn it 180 degrees.",
     "accept": ["rotate_symbol"], "confusable": ["mirror_symbol", "move_symbol"]},
    {"id": "auth_legibility", "profile": "authoring",
     "prompt": "How readable is the schematic /work/amp/amp.kicad_sch? Give me a score.",
     "accept": ["score_schematic"], "confusable": ["render_schematic"]},
    {"id": "auth_spice", "profile": "authoring",
     "prompt": "Simulate the transient response of /work/rc/rc.cir for 5 ms with ngspice.",
     "accept": ["spice_simulate"], "confusable": ["spice_sweep_parameter"]},
    {"id": "auth_monte_carlo", "profile": "authoring",
     "prompt": "With 5% resistors, how much does the cutoff of /work/rc/rc.cir spread? "
               "I want the distribution over tolerances.",
     "accept": ["spice_monte_carlo", "spice_worst_case"],
     "confusable": ["spice_sweep_parameter"]},
    {"id": "auth_straps", "profile": "authoring",
     "prompt": "Check /work/esp/esp.kicad_sch for boot-strap pins whose pulls fight "
               "each other.",
     "accept": ["check_strap_conflicts_tool"], "confusable": ["check_floating_pins"]},
    {"id": "auth_pinmux", "profile": "authoring",
     "prompt": "Can each MCU pin in /work/stm/spec.json actually do the job its net "
               "needs (UART, SPI, ADC)?",
     "accept": ["check_pinmux"], "confusable": ["export_pin_map"]},
    {"id": "auth_pin_map", "profile": "authoring",
     "prompt": "Give my firmware engineer a Zephyr devicetree overlay for the pins in "
               "/work/stm/spec.json.",
     "accept": ["export_pin_map"], "confusable": ["check_pinmux"]},
    # --- layout -----------------------------------------------------------
    {"id": "lay_autoroute", "profile": "layout",
     "prompt": "Route /work/amp/amp.kicad_pcb automatically.",
     "accept": ["autoroute", "cooperative_route"],
     "confusable": ["route_feedback", "route_diff_pairs"]},
    {"id": "lay_unrouted", "profile": "layout",
     "prompt": "Which nets on /work/amp/amp.kicad_pcb still have missing connections?",
     "accept": ["list_unrouted_nets"], "confusable": ["verify", "diagnose_routability"]},
    {"id": "lay_why_unroutable", "profile": "layout",
     "prompt": "The router keeps leaving 6 nets open on /work/amp/amp.kicad_pcb. Is it "
               "my placement or just congestion?",
     "accept": ["diagnose_routability", "report_placement_channels"],
     "confusable": ["list_unrouted_nets", "autoroute"]},
    {"id": "lay_diff_pairs", "profile": "layout",
     "prompt": "Route the USB_D+/USB_D- pair on /work/usb/usb.kicad_pcb as a "
               "differential pair.",
     "accept": ["route_diff_pairs"], "confusable": ["autoroute", "route_length_matched"]},
    {"id": "lay_planes", "profile": "layout",
     "prompt": "Add a GND pour on the bottom layer of /work/amp/amp.kicad_pcb and tie "
               "the GND pads to it.",
     "accept": ["route_planes"], "confusable": ["stitch_planes", "repair_planes"]},
    {"id": "lay_stitch", "profile": "layout",
     "prompt": "/work/amp/amp.kicad_pcb is routed and has its pours already, but some "
               "islands of copper are stranded. Stitch them.",
     "accept": ["stitch_planes"], "confusable": ["route_planes", "repair_planes"]},
    {"id": "lay_strip", "profile": "layout",
     "prompt": "Rip up every track and via on /work/amp/amp.kicad_pcb so I can reroute "
               "from scratch.",
     "accept": ["strip_tracks_and_vias"], "confusable": ["delete_tracks"]},
    {"id": "lay_placement_legal", "profile": "layout",
     "prompt": "Is the placement on /work/amp/amp.kicad_pcb legal? Any overlapping "
               "courtyards or parts off the board?",
     "accept": ["check_placement"], "confusable": ["verify"]},
    {"id": "lay_diff_boards", "profile": "layout",
     "prompt": "What changed between /work/amp/v1.kicad_pcb and /work/amp/v2.kicad_pcb?",
     "accept": ["diff_boards"], "confusable": ["diff_schematics"]},
    {"id": "lay_ipc_move", "profile": "layout",
     "prompt": "In the board I have open in KiCad, move J1 to x=5 mm, y=20 mm.",
     "accept": ["ipc_move_footprint", "ipc_check", "find_footprints"],
     "confusable": ["move_symbol"]},
    {"id": "lay_ipc_net", "profile": "layout",
     "prompt": "On the board open in KiCad right now, show me every pad, track and via "
               "on the VBUS net.",
     "accept": ["describe_net", "ipc_check"], "confusable": ["find_footprints"]},
    {"id": "lay_enclosure", "profile": "layout",
     "prompt": "Will /work/amp/amp.kicad_pcb fit inside the enclosure described in "
               "/work/amp/enclosure.json?",
     "accept": ["check_enclosure_fit", "component_heights"],
     "confusable": ["export_pcb_3d"]},
    {"id": "lay_render_pcb", "profile": "layout",
     "prompt": "Render /work/amp/amp.kicad_pcb to a PNG so I can eyeball the layout.",
     "accept": ["render_pcb"], "confusable": ["render_schematic"]},
    # --- rf / SI / PI -----------------------------------------------------
    {"id": "rf_impedance", "profile": "rf",
     "prompt": "What is the characteristic impedance of the 0.3 mm traces on "
               "/work/rf/rf.kicad_pcb's top layer? I'm aiming for 50 ohm.",
     "accept": ["analyze_impedance_tool"], "confusable": ["openems_simulate_microstrip"]},
    {"id": "rf_match", "profile": "rf",
     "prompt": "Match a 25 - j15 ohm antenna to 50 ohm at 2.44 GHz with lumped parts.",
     "accept": ["synthesize_matching_network"],
     "confusable": ["synthesize_distributed_element"]},
    {"id": "rf_ifa", "profile": "rf",
     "prompt": "Design me a PCB inverted-F antenna for 868 MHz on a 1.6 mm FR4 board.",
     "accept": ["openems_synthesize_ifa"], "confusable": ["openems_antenna_gate"]},
    {"id": "rf_fullwave_line", "profile": "rf",
     "prompt": "Run a full-wave FDTD simulation of a single 50 ohm microstrip on 1.6 mm "
               "FR4 and give me its S-parameters.",
     "accept": ["openems_simulate_microstrip", "openems_status"],
     "confusable": ["analyze_impedance_tool"]},
    {"id": "rf_openems_ready", "profile": "rf",
     "prompt": "Is openEMS installed and usable on this machine?",
     "accept": ["openems_status"], "confusable": ["server_info"]},
    {"id": "rf_pdn_dc", "profile": "rf",
     "prompt": "How much does the 3V3 rail droop across /work/mcu/mcu.kicad_pcb at "
               "1.2 A?",
     "accept": ["analyze_pdn_tool"], "confusable": ["analyze_ac_pdn_tool"]},
    {"id": "rf_length_match", "profile": "rf",
     "prompt": "Are the DDR data lines on /work/ddr/ddr.kicad_pcb length-matched to "
               "within 5 ps?",
     "accept": ["analyze_length_match_tool"], "confusable": ["route_length_matched"]},
    {"id": "rf_ampacity", "profile": "rf",
     "prompt": "Can the 0.5 mm, 1 oz trace on the VMOTOR net of "
               "/work/motor/motor.kicad_pcb carry 3 A without getting too hot?",
     "accept": ["check_ampacity_tool"], "confusable": ["check_via_ampacity_tool"]},
    {"id": "rf_fence", "profile": "rf",
     "prompt": "Put a via fence along the RF feed on /work/rf/rf.kicad_pcb.",
     "accept": ["generate_rf_fence"], "confusable": ["stitch_planes"]},
    # --- antenna ----------------------------------------------------------
    {"id": "ant_quick_estimate", "profile": "antenna",
     "prompt": "Roughly where does the antenna AE1 on /work/tag/tag.kicad_pcb resonate? "
               "It should be at 2.44 GHz. A quick answer with its error is fine; I'll run "
               "the long solve later.",
     "accept": ["antenna_estimate"], "confusable": ["openems_antenna_gate"]},
    {"id": "ant_match_from_vna", "profile": "antenna",
     "prompt": "I measured my u.FL antenna on the VNA: /work/ble/ant.s1p. Pick the pi "
               "network parts that match it to 50 ohm from 2.40 to 2.48 GHz.",
     "accept": ["tune_antenna_match"],
     "confusable": ["synthesize_matching_network", "find_match_network"]},
    {"id": "ant_match_parts_in_stock", "profile": "antenna",
     "prompt": "For the antenna measured in /work/ble/ant.s1p at 2.40 to 2.48 GHz, which "
               "matching parts can I order today, what do they cost, and how much worse are "
               "they than ideal? I also have some LQG15HS3N0S02D here.",
     "accept": ["compare_antenna_match"], "confusable": ["tune_antenna_match"]},
    {"id": "ant_dipole_on_flex", "profile": "antenna",
     "prompt": "Design a 2.45 GHz dipole on a polyimide flex that sticks to the inside of "
               "a 1.5 mm ABS wall, and write it to /work/flex/ant.kicad_pcb.",
     "accept": ["openems_synthesize_antenna"], "confusable": ["openems_synthesize_ifa"]},
    {"id": "ant_in_housing", "profile": "antenna",
     "prompt": "How far does the 2.44 GHz antenna AE1 on /work/tag/tag.kicad_pcb shift when "
               "I put the board in a 2 mm ABS case with a battery under it, compared with "
               "the bare board?",
     "accept": ["openems_antenna_in_product"],
     "confusable": ["antenna_estimate", "openems_antenna_gate"]},
    {"id": "ant_metal_frame", "profile": "antenna",
     "prompt": "My phone is 150 x 72 x 8 mm with a metal rim. Simulate the bottom edge of "
               "the rim as an antenna, with two cuts and a switched tuner.",
     "accept": ["openems_frame_antenna"], "confusable": ["frame_antenna_states"]},
    {"id": "ant_coexistence", "profile": "antenna",
     "prompt": "The board has BLE, a GPS L1 receiver, a 32 MHz crystal and a 2.2 MHz buck. "
               "Which harmonics land in a receive band?",
     "accept": ["check_rf_coexistence"], "confusable": ["openems_antenna_isolation"]},
    {"id": "ant_plan_from_outline", "profile": "antenna",
     "prompt": "My product is 40 x 90 mm with 12 mm free at one end. It needs LTE band 8 and "
               "GPS L1. Can a trace antenna do that, or what has to change?",
     "accept": ["plan_antenna"],
     "confusable": ["antenna_estimate", "openems_synthesize_antenna"]},
    {"id": "ant_own_drawing", "profile": "antenna",
     "prompt": "Build a folded loop antenna of my own geometry for 1575 MHz in the 10 x 25 mm "
               "corner of a board and tune its two lengths.",
     "accept": ["construct_antenna"],
     "confusable": ["openems_synthesize_antenna", "synthesize_dual_band_antenna"]},
    {"id": "ant_rank_ceramics", "profile": "antenna",
     "prompt": "Which ceramic chip antenna gives the best efficiency at 2.4 GHz on my own "
               "28 x 40 mm ground?",
     "accept": ["compare_ceramic_antennas"],
     "confusable": ["find_antennas", "openems_chip_antenna_check"]},
    # --- analysis ---------------------------------------------------------
    {"id": "ana_thermal", "profile": "analysis",
     "prompt": "How hot will U1 get on /work/buck/buck.kicad_pcb dissipating 1.5 W?",
     "accept": ["analyze_thermal_tool"], "confusable": ["rank_thermal_via_arrays_tool"]},
    {"id": "ana_floating", "profile": "analysis",
     "prompt": "Are any enable or reset pins in /work/soc/soc.kicad_sch left floating?",
     "accept": ["check_floating_pins"], "confusable": ["check_strap_conflicts_tool"]},
    {"id": "ana_voltage_domains", "profile": "analysis",
     "prompt": "Does any signal in /work/soc/soc.kicad_sch connect a 1.8 V part to a "
               "3.3 V part?",
     "accept": ["check_voltage_mismatch_tool", "check_pin_voltage_tolerance_tool"],
     "confusable": ["analyze_power_tree"]},
    {"id": "ana_boot_order", "profile": "analysis",
     "prompt": "In what order do the regulators and chips in /work/soc/soc.kicad_sch "
               "come up at power-on?",
     "accept": ["derive_boot_sequence_tool", "analyze_enable_tree"],
     "confusable": ["analyze_power_tree"]},
    {"id": "ana_power_loop", "profile": "analysis",
     "prompt": "Is there a chicken-and-egg loop where one rail needs another to start "
               "first in /work/soc/soc.kicad_sch?",
     "accept": ["check_power_cycles_tool"], "confusable": ["derive_boot_sequence_tool"]},
    {"id": "ana_creepage", "profile": "analysis",
     "prompt": "What creepage and clearance does my mains-to-SELV barrier need on "
               "/work/psu/psu.kicad_pcb, and does the layout have it?",
     "accept": ["safety_spacing_report", "derive_isolation_rules_tool"],
     "confusable": ["verify"]},
    {"id": "ana_mtbf", "profile": "analysis",
     "prompt": "Give me a rough MTBF for the parts in /work/psu/psu.kicad_pro.",
     "accept": ["estimate_reliability"], "confusable": ["fmea_skeleton"]},
    # --- sourcing ---------------------------------------------------------
    {"id": "src_search", "profile": "sourcing",
     "prompt": "Find me a 3.3 V LDO that can do 500 mA in SOT-23-5 from any distributor.",
     "accept": ["find_parts_all", "find_parts", "find_parts_mouser"],
     "confusable": ["resolve_supply"]},
    {"id": "src_exact_mouser", "profile": "sourcing",
     "prompt": "Look up the exact Mouser listing for AP2112K-3.3TRG1.",
     "accept": ["lookup_parts_mouser"], "confusable": ["find_parts_mouser"]},
    {"id": "src_stock", "profile": "sourcing",
     "prompt": "Is STM32G071KBU6 in stock, how much is it at 100 pieces, and is it "
               "active or going EOL?",
     "accept": ["resolve_supply"], "confusable": ["find_parts_all", "lookup_parts_mouser"]},
    {"id": "src_bom_price", "profile": "sourcing",
     "prompt": "Price this BOM on Mouser for a run of 50 boards: 2x RC0603FR-0710KL "
               "(R1, R2), 1x GRM188R71C104KA01D (C1), 1x OPA344NA/3K (U1).",
     "accept": ["price_bom_mouser"], "confusable": ["estimate_pcba_cost"]},
    {"id": "src_antenna", "profile": "sourcing",
     "prompt": "I need a small chip antenna for 2.4 GHz BLE. What are my options?",
     "accept": ["find_antennas"], "confusable": ["find_wireless_module"]},
    {"id": "src_wireless", "profile": "sourcing",
     "prompt": "I want LoRa at 915 MHz with a pre-certified module. What silicon or "
               "module and dev kit should I use?",
     "accept": ["find_wireless_module"], "confusable": ["find_antennas"]},
    {"id": "src_qfn", "profile": "sourcing",
     "prompt": "Make me a footprint for a 4x4 mm 24-pin QFN with 0.5 mm pitch and a "
               "2.6 mm exposed pad.",
     "accept": ["generate_footprint_qfn", "generate_footprint"], "confusable": ["generate_part"]},
    {"id": "src_full_part", "profile": "sourcing",
     "prompt": "Create a complete KiCad part, symbol and footprint, for the TPS62840 "
               "from its datasheet.",
     "accept": ["generate_part", "fetch_datasheet", "describe_part"],
     "confusable": ["generate_footprint_soic"]},
    {"id": "src_datasheet", "profile": "sourcing",
     "prompt": "Download the datasheet PDF for the Texas Instruments TPS7A02.",
     "accept": ["fetch_datasheet"], "confusable": ["find_parts"]},
    {"id": "src_mount", "profile": "sourcing",
     "prompt": "Check that every part's footprint in /work/amp/spec.json matches the "
               "package of the MPN I sourced for it.",
     "accept": ["check_mount_agreement"], "confusable": ["resolve_circuit_footprints"]},
    # --- fab --------------------------------------------------------------
    {"id": "fab_package", "profile": "fab",
     "prompt": "Make the JLCPCB order files for /work/amp: gerbers, drill, pick and "
               "place and BOM.",
     "accept": ["export_fab_package"], "confusable": ["export"]},
    {"id": "fab_quote", "profile": "fab",
     "prompt": "How much would 10 bare boards of /work/amp/amp.kicad_pcb cost?",
     "accept": ["quote_board", "compare_fab_quotes"],
     "confusable": ["estimate_pcba_cost"]},
    {"id": "fab_compare", "profile": "fab",
     "prompt": "Which fab is cheapest for 50 copies of /work/amp/amp.kicad_pcb?",
     "accept": ["compare_fab_quotes"], "confusable": ["quote_board"]},
    {"id": "fab_pcba", "profile": "fab",
     "prompt": "What will one fully assembled /work/amp board cost at 500 units, parts "
               "and assembly included?",
     "accept": ["estimate_pcba_cost"], "confusable": ["quote_board"]},
    {"id": "fab_panel", "profile": "fab",
     "prompt": "Panelize /work/amp/amp.kicad_pcb 3 by 2 with mouse bites for the "
               "assembly line.",
     "accept": ["panelize_board"], "confusable": ["export_fab_package"]},
    {"id": "fab_inspect", "profile": "fab",
     "prompt": "I got gerbers back in /work/amp/gerbers from a contractor. What's in "
               "them? Layers, drill count, board size.",
     "accept": ["inspect_gerbers"], "confusable": ["render_gerbers"]},
    {"id": "fab_gerber_vs_board", "profile": "fab",
     "prompt": "Do the gerbers in /work/amp/gerbers actually match "
               "/work/amp/amp.kicad_pcb?",
     "accept": ["diff_gerbers_vs_pcb"], "confusable": ["inspect_gerbers"]},
    {"id": "fab_profiles", "profile": "fab",
     "prompt": "Which board houses' capabilities do you know about?",
     "accept": ["list_fab_profiles"], "confusable": ["list_fab_quote_backends"]},
    {"id": "fab_test_points", "profile": "fab",
     "prompt": "Which nets on /work/amp/amp.kicad_pcb can a bed-of-nails tester reach?",
     "accept": ["dft_coverage"], "confusable": ["plan_test_points"]},
    {"id": "fab_step", "profile": "fab",
     "prompt": "Export /work/amp/amp.kicad_pcb as a STEP model for the mechanical team.",
     "accept": ["export_pcb_3d"], "confusable": ["export_fab_package"]},
]
