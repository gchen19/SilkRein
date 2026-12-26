# All findings, one by one

Written by the agents that found them and tidied by a script from the four `findings.json` files. See README.md for how each was confirmed. A proposed fix is a suggestion. Line numbers are those of main `a17c8da0`.

## The tool boundary (B)

### B-01 · silkrein: every command line argument is ignored; `silkrein verify board.kicad_pcb` starts the MCP server and exits 0

- Severity: high. Confidence: high
- Tools: silkrein (console script)
- Nearest known issue: none

`silkrein --help`, `silkrein --version` and `silkrein verify no_such.kicad_pcb` all start the stdio server, print nothing and exit 0 when stdin closes. A CI step written as `silkrein verify board.kicad_pcb` is green for ever. On a terminal it hangs with no word of what it waits for.

**Expected.** --help and --version answer; an unknown argument is an error with exit 2; with no argument the server starts, as MCP clients need.

**Where.** packages/silkrein/src/silkrein/server/server.py main() never reads sys.argv; the entry point is `silkrein = "silkrein.server.server:main"`.

**Proposed fix.** argparse in a small module of its own: no argument or `serve` starts the server, --help, --version, anything else is refused. When stdin is a terminal, say on stderr that this is an MCP server.

**Better message.** silkrein: 'verify' is not a command. `silkrein` starts the MCP server (stdio); it has no command line interface yet.

**Repro and output**

```text
boundary/repro.py REPO OUT b01_argv
```

### B-02 · a schematic given as a board (or a board as a schematic) reads as a clean result

- Severity: high. Confidence: high
- Tools: validate_against_fab, diff_boards, dft_coverage, audit_assembly_marks, component_heights, analyze_impedance_tool, strip_tracks_and_vias, score_schematic
- Nearest known issue: #682 (tracking)

validate_against_fab on a .kicad_sch: ok true, 0 violations. diff_boards on two different schematics: ok true, no difference. dft_coverage with must_cover_nets VOUT: ok true over 0 nets. audit_assembly_marks: ok true, 0 checked. analyze_impedance_tool: ok true. strip_tracks_and_vias writes the schematic's text to a .kicad_pcb with ok true. score_schematic on a .kicad_pcb: ok true with a perfect score (lex 0 0 0 0). check_placement, report_board_craft, report_placement_channels, report_bga_escape and check_antenna_proximity refuse the same file correctly.

**Expected.** every tool that reads a board or a schematic refuses a file whose first token is not kicad_pcb / kicad_sch.

**Where.** each tool reads the s-expression and walks it for the items it knows; a tree with none of them is an empty board. Only the five tools above look at the root token.

**Proposed fix.** one loader in silkrein-core, load_board(path) / load_schematic(path), that checks the root token, the size and the parse; every tool goes through it. A test calls all file tools with the wrong kind, an empty file, a garbage file and a truncated file.

**Better message.** ne555_pwm.kicad_sch is a KiCad schematic, not a board. Pass the .kicad_pcb: ne555_pwm.kicad_pcb is beside it.

**Repro and output**

```text
boundary/repro.py REPO OUT b02_wrong_kind
```

### B-03 · an empty, garbage or truncated file is reported as an internal error with an empty reason

- Severity: medium. Confidence: high
- Tools: 104 tools that read a KiCad file
- Nearest known issue: none

104 tools were called with a missing, an empty, a garbage and a truncated file (416 calls). A missing file is reported well by all. For the other three, 49 tools answer error_type internal: AssertionError with an empty reason (31 tools), 'Not enough closing brackets' (28), 'netlist export failed (rc=3)' (16). None names the file or says it is damaged. verify with an empty string says "PosixPath('.') has an empty name"; verify with a project folder says 'Unrecognized KiCad file type', though design_review takes a folder. record_design_change and ensure_project_file answer ok true on a damaged project.

**Expected.** error_type input, the file's name, and what is wrong with it.

**Where.** silkrein.core.sexpr load passes on the parser's own exceptions; the boundary turns every unknown exception into error_type internal.

**Proposed fix.** the loader of B-02 raises one BoardUnreadable / SchematicUnreadable (path, size, what is wrong); verify accepts a folder through the same project_file() as design_review.

**Better message.** mcu_blink.kicad_pcb is cut off after 61,240 bytes: 14 brackets are still open. It looks like an interrupted copy; restore it from git or the newest .bak.

**Repro and output**

```text
boundary/fuzz.py REPO OUT  (the table); boundary/repro.py REPO OUT b03_damaged
```

### B-04 · `ok` means 'the tool ran' in some results and 'the design is fine' in others; verify has no verdict

- Severity: medium. Confidence: high; the names are a proposal
- Tools: verify, enhanced_erc_report, export
- Nearest known issue: #682, #807

verify on a board with 7 ERC errors, 3 open nets and 4 parity items has erc.ok true and drc.ok true, and no top-level ok or verdict. validate_against_fab and check_isolation_topology use ok for the design's result. enhanced_erc_report and export have no ok. A script or an agent that reads `ok` is right with one tool and wrong with the next.

**Expected.** one meaning. `ok` = the call did its work; `verdict` = clean | findings | not_assessed | incomplete, beside `judged` and `not_judged` counts.

**Where.** each tool builds its own result dict.

**Proposed fix.** a common envelope put on at the boundary (mcp_app.py), filled by the tools group by group; keep today's fields for one release.

**Repro and output**

```text
boundary/repro.py REPO OUT b04_ok
```

### B-05 · MCP protocol: a refused call is sent as a success, schema errors are raw pydantic text, and no tool says whether it writes

- Severity: medium. Confidence: high
- Tools: the MCP boundary
- Nearest known issue: #656 (closed: undeclared arguments refused)

A result with ok false goes out with isError false. A wrong type or a missing argument comes back as pydantic text with a link to errors.pydantic.dev, not as SilkRein's own refusal. An unknown tool ('verfy') or argument gives no near match. serverInfo.version is the MCP SDK's version, not SilkRein's. None of the 261 tools has annotations, so a client cannot tell verify (reads) from strip_tracks_and_vias (writes). 3 of 261 have an output schema.

**Expected.** isError true for a refusal; one refusal shape; near matches; the server's own version; readOnlyHint / destructiveHint on every tool.

**Where.** packages/silkrein/src/silkrein/server/mcp_app.py

**Proposed fix.** all in mcp_app.py: set isError from ok false + error_type; catch ValidationError and rewrite it; difflib for names; pass version; a table tool -> reads | writes files | changes the live board, checked by a test for completeness.

**Better message.** verify has no argument 'projct_path'; did you mean 'project_path'? Nothing was run.

**Repro and output**

```text
boundary/wire.py REPO FOLDER_WITH_garb.kicad_pcb
```

### B-06 · tool list and results cost more than they need: 163k tokens of schemas, tracker labels first, indented JSON, five names for one path argument

- Severity: medium. Confidence: high; bytes / 4 is used for tokens
- Tools: the whole tool list
- Nearest known issue: #165 and #715 (open)

All 261 schemas are 652 kB, about 163k tokens; build_project alone is 34 kB with 57 parameters; the review profile is 39 tools, about 20k tokens. 37 descriptions are longer than the 2,048 characters some clients keep. 48 descriptions open with a tracker or phase label ('SR-2633 -', 'Phase 7b -'), the first words a tool search sees. Results are indented JSON: 13.7 kB against 7.9 kB compact for one verify. The board's path is pcb_path in 61 tools, pcb in 16, project_path in 26, sch_path in 13, and routed_pcb, pcb_in, project and spec_or_project in a few.

**Expected.** compact JSON; a description that starts with what the tool answers; one name per kind of path, old names kept as aliases.

**Where.** each tool was written on its own; no test looks at the list as a whole.

**Proposed fix.** 1) compact separators at the boundary. 2) a docstring check: the first sentence is under 120 characters, starts with a verb, holds no SR-, # or Phase. 3) aliases for path arguments at the boundary. 4) build_project: a short tool for the common case, the rest under `options`.

**Repro and output**

```text
see the review document, 'What the tool list costs'
```

### B-07 · no tool answers a question about a board file: the four board queries need a running KiCad window

- Severity: high. Confidence: high
- Tools: describe_net, board_summary, find_footprints, describe_region
- Nearest known issue: none

The server instructions say 'What is on the board: board_summary, describe_net'. Both, and find_footprints and describe_region, take no path and need KiCad open with its IPC server. Without it they answer ImportError. In the agent experiment the agents then wrote their own parser of the .kicad_pcb file to learn a net's length, width or via count.

**Expected.** the same questions answered from a .kicad_pcb file.

**Where.** the four tools were built on the IPC client only.

**Proposed fix.** give them an optional pcb_path: with it, read the file with the parser the analysis tools use; without it, the live board. describe_net adds what agents computed by hand: track length by layer, width range, via count, pads, zones, open islands. Say in the result which source was read.

**Better message.** describe_net without pcb_path reads the board open in KiCad, and KiCad is not running here. Pass pcb_path to read a file.

**Repro and output**

```text
boundary/repro.py REPO OUT b07_live_only
```

### B-08 · review tools write into the project folder and overwrite reports that are already there

- Severity: medium. Confidence: high
- Tools: design_review, verify
- Nearest known issue: none

design_review says it changes no design file, and writes `<name>.erc.json` and `<name>.drc.json` into the project folder. If files of that name are already there, they are replaced without a word. In the agent experiment, 60 runs were told to change nothing in the design. Afterwards the project folder was different in 23: in 15 an existing report had been overwritten by a tool, in 6 a new one was left behind, and in 2 the agent, cleaning up after the tool, deleted reports that had been in the project from the start. No schematic or board file was changed. Other agents spent steps copying the project first.

**Expected.** a read-only call leaves the folder as it was.

**Where.** packages/silkrein-core/src/silkrein/core/cli.py:434, 496, 584 put the report beside the input by default.

**Proposed fix.** write to a report folder outside the project (a cache folder, or out_dir when given) and return its path; keep the present place behind an argument for the tools that read the report back (design records); never replace a report the tool did not write.

**Repro and output**

```text
boundary/repro.py REPO OUT b08_writes
```

### B-09 · differential pairs are missed by name: USB_DP / USB_DN, CANH / CANL, ETH_TXP / ETH_TXN and ten more spellings

- Severity: high. Confidence: high
- Tools: analyze_length_match_tool, design_review, analyze_impedance_tool
- Nearest known issue: none

find_diff_pairs knows six token pairs, and DP only with DM. 13 of 20 common spellings are not paired: USB_DP/USB_DN (used in this repo's own usb_uart fixture), DP/DN, ETH_TXP/TXN, TX0+/TX0-, HDMI_D0+/HDMI_D0-, CANH/CANL, CAN_H/CAN_L, LVDS_CLKP/N, RS485_A/B, PCIE_TX_DP/DN, USB_DP_CONN/USB_DN_CONN, CLK_POS/NEG and /USB_DP with /USB_DN. analyze_length_match_tool then has no group, and design_review says 'no differential pair recognised by name'. kicad_pairs in core/authoring/diff_pair_coupling.py already accepts any P / N suffix, so two parts of the product disagree about the same board.

**Expected.** one recogniser for the whole product.

**Where.** packages/silkrein-core/src/silkrein/core/analysis/length_match.py:36-40 and :204; more copies in annotate._POLARITY_SUBS and banking.diff_pair_key.

**Proposed fix.** one function in silkrein-core with a table of spellings in the tests; pairs named in the project's net classes or the spec come first; the review row lists nets that look like half a pair.

**Better message.** no differential pair recognised. Nets that look like one half: CANH, CANL. Pass groups=[...] or name the pair in the spec.

**Repro and output**

```text
boundary/repro.py REPO OUT b09_pairs
```

### B-10 · rename_net refuses a net that carries both a global and a local label, which is how build_project draws one

- Severity: medium. Confidence: high
- Tools: rename_net
- Nearest known issue: none

On the ne555_pwm example, net TIMING has one global label and three local labels of the same name. rename_net rewrites the global label only (renamed_items lists one of four), sees that the net fell apart, and refuses: 'the pin partition changed (1 net(s) gone, 2 new)'. The gate works; the rename does not. In the agent experiment all 8 runs that tried it were refused, and edited the file by hand.

**Expected.** every label that names the net is renamed, as the tool's description says ('every item naming the net is rewritten on every sheet': local labels, global labels ...).

**Where.** not traced; the collection of items that name the net stops at the first kind.

**Proposed fix.** collect the items from the net, not from the name's kind: all labels, global labels and hierarchical labels whose wires belong to the netlist net. Keep the gate.

**Better message.** refused: 3 local labels 'TIMING' on ne555_pwm.kicad_sch belong to the same net and were not renamed.

**Repro and output**

```text
boundary/repro.py REPO OUT b10_rename
renamed 1 item: global_label; error: refused: the pin partition changed (1 net(s) gone, 2 new)
```

### B-11 · JLCPCB placement file: 'Mid X' and 'Mid Y' of a through-hole part hold pin 1, not the middle, with no warning

- Severity: medium. Confidence: high for the coordinates; what the assembler does with them was not checked
- Tools: export_fab_package
- Nearest known issue: #707 (closed: origin of the coordinates, vendor layout)

pick_and_place.jlcpcb.csv takes KiCad's footprint origin. For KiCad's through-hole footprints that is pin 1. On the 555 example C1 (5 mm pitch) is 2.5 mm from its middle, a diode 3.8 mm, the DIP-8 3.8 mm in both axes. The columns say 'Mid'. The export warns about unverified rotations and says nothing about positions. In the agent experiment all 9 release runs noticed and corrected the file by hand, and their corrections for the same part disagreed by 1.3 mm.

**Expected.** the middle of the part in a column named Mid, or a warning that names the parts whose origin is not their middle.

**Where.** the vendor file copies the position of KiCad's position export.

**Proposed fix.** for each footprint compute the middle (courtyard or pad box, one rule, written down), rotate it with the part, and write that; list in pos_reports each part whose origin differs by more than 0.1 mm. Compare with the vendor's preview for a few parts before trusting it.

**Better message.** 6 parts have their KiCad origin at pin 1; Mid X / Mid Y were moved to the middle of the pads: C1 +2.50, 0.00 mm; ...

**Repro and output**

```text
boundary/repro.py REPO OUT b11_mid
C1,160.5000,-104.4400: the position of pin 1; pin 2 is 5 mm further
```

### B-12 · some tools take a project folder and some refuse it, one with an empty message; render_gerbers writes into the tool's own source tree by default

- Severity: low. Confidence: high
- Tools: verify, describe_schematic, render_gerbers
- Nearest known issue: none

design_review accepts a project folder. verify answers 'Unrecognized KiCad file type', describe_schematic 'Expected .kicad_pro or .kicad_sch path, got ' and then nothing. In the agent experiment 15 of 69 runs hit this, in every arm. render_gerbers without out_dir writes its pictures under renders/ of the SilkRein checkout, not near the caller's files.

**Expected.** a folder is accepted wherever a project is; outputs land beside the input's package or in a temporary folder, and the path is returned.

**Where.** only design_review goes through review_entry.project_file(); category_render_dir() is the default of render_gerbers.

**Proposed fix.** use project_file() in every tool that takes a project or a schematic.

**Better message.** describe_schematic: the project folder has no .kicad_pro. Schematics found: a.kicad_sch, b.kicad_sch. Pass one.

**Repro and output**

```text
boundary/repro.py REPO OUT b12_folder
Expected .kicad_pro or .kicad_sch path, got
```

## Schematic and spec checks (SCH)

### SCH-01 · check_spec / build_project: a supply or ground pin the spec forgot is drawn as a deliberate no-connect, and check_spec, ERC, verify and design_review all pass

- Severity: high. Confidence: high: built and graded with kicad-cli 10.0.9
- Tools: check_spec, build_project, verify, design_review
- Nearest known issue: none (#693 is the reverse case)

A BME280 whose VDD (pin 8) is in no net, or whose two GND pins are in no net, gives check_spec ok: true with no finding, a build with no warning about it, ERC 0 errors ('clean': true) and design_review 'erc' and even 'decoupling' passed. The emitter puts a no_connect marker on every pin the spec does not mention, so KiCad's own pin_not_connected error, which would have caught it, never fires. On a schematic with VDD, VDDA and VSS of an STM32 all marked no-connect, every bring_up row is still no_findings.

**Expected.** A power_in pin in no net is an error in check_spec unless the spec says it is meant (KiCad types the pin, so no name guess is needed).

**Where.** LIMITATIONS.md:2352 describes the marker on every unlisted pin and says the slip-through on purpose; check_spec has rules for nodes on no_connect pins (packages/silkrein-authoring/src/silkrein/authoring/authoring/spec_check.py:153) but none for unlisted power pins

**Proposed fix.** In check_spec add structure.supply_pin_unwired (error): each unlisted pin typed power_in (or named VDD/VCC/GND/VSS/EP), not hidden-stacked on a wired pin, not in a declared no_connect list. Emit no no_connect marker on such a pin, so ERC says it too. In verify's bring_up add the same row for a schematic: a power_in pin on an unconnected-(...) net.

**Better message.** U1 (BME280): supply pin 8 (VDD) is in no net, so the part has no power. Add ["U1","8"] to its rail, or list it under parts[].no_connect with a reason.

**Repro and output**

```text
forgotten_pin.py REPO WORK
## vdd_pin_forgotten build: ok | verify: erc {'errors': 0, ..., 'clean': True} {} | review: with_findings ['drc','legibility'] passed ['erc','test_access','orientation_marks','placement','decoupling']
## all_gnd_forgotten build: ok | the same
probe3.py: 'both AVDD/VDD of MCU no-connect' -> bring_up all no_findings
```

### SCH-02 · build_project: a rail nothing feeds gets a PWR_FLAG, so ERC cannot report it and no result names the flagged nets

- Severity: high. Confidence: high
- Tools: build_project, check_spec, verify
- Nearest known issue: none

A 24LC02 supplied from '+3.3V' while the source is on '+3V3' (two spellings, two nets) builds with no warning, ERC 0 errors. The emitter adds a PWR_FLAG to any net with a power_in pin and no power_out pin, which silences power_pin_not_driven. The rail is only the EEPROM's VCC and its capacitor. Nothing in the full build result mentions '+3.3V'. On a hand-drawn sheet of the same defect ERC does report power_pin_not_driven.

**Expected.** A flagged net that reaches no connector, battery or declared external source is reported; two rails with the same voltage under two spellings are reported.

**Where.** packages/silkrein-core/src/silkrein/core/authoring/pcb/spec_model.py:490-502 (the pwr_flag heuristic)

**Proposed fix.** Return pwr_flags: [{net, why, external_pin}] in the build result. In check_spec add netplan.rail_without_source (error when no connector / battery / inductor / regulator output is on the net and driven_external is not set) and netplan.rail_spelled_twice (warning: +3V3 / +3.3V / 3V3, or names equal except for case).

**Better message.** Net '+3.3V' feeds U1.8 but nothing on it is a source (its other pins: C1.1). '+3V3' has the same voltage: did you mean that net? If it comes from off the board set "driven_external": true.

**Repro and output**

```text
self_enable.py REPO WORK (last case)
## EEPROM VCC on '+3.3V', source on '+3V3': check_spec ok True [] | build warnings [two placement notes] | '+3.3V' named in result under [] | ERC 0 bring_up not_assessed []
   PWR_FLAG symbols on the sheet: 3
forgotten_pin.py net_typo_two_nodes: same on a BME280 (design_review's decoupling row does fire there)
```

### SCH-03 · bring-up checks: a buck's output rail is taken for an external supply, so a circular enable is never found and a wrong boot order verifies ok

- Severity: high. Confidence: high
- Tools: check_power_cycles_tool, derive_boot_sequence_tool, verify_boot_sequence_tool, analyze_power_tree, verify
- Nearest known issue: none

For a buck with only a switch pin (TPS562200; also the LMR33630 of the buck_5v_2a fixture) the rail behind the inductor is listed in 'sources' and 'becomes available' in step 1 from 'external', before the regulator. (1) EN tied or pulled up to the buck's own output: cycles [], boot ok true, no finding; the same circuit with an LDO is found. (2) An MCU GPIO enables the buck that powers the MCU: cycles [], boot ok true. (3) verify_boot_sequence_tool accepts +3V3 and its load before +12V and the buck: ok true. rail_budget in the same analyze_power_tree result does know the rail is behind the inductor (output_rail '+3V3', topology_basis 'inductor on its switching pin').

**Expected.** The rail behind the regulator's own inductor has that regulator as its source in the power tree, and both cases above are cycles.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/power_tree.py:93-97 fills rail_source and the derive edges only from nets on power_out pins; regulator_outputs.py:38 (_own_inductor_feeds) and rail_budget_loads._reg already follow the inductor

**Proposed fix.** Give build_power_tree the inductor walk the budget uses (one shared helper), set source_component and add the derive edge regulator -> rail; keep the SW node out of the rails.

**Repro and output**

```text
self_enable.py, enable_cycle.py [--ldo], last.py
## buck EN tied to its own output: cycles=[] boot ok=True [['+12V','+3V3'],['U1','U2'],['SW']]   (LDO: cycles=[['+3V3','U2']] boot ok=False)
## verify_boot_sequence wrong: +3V3 and its load before the buck ok = True []
buck_5v_2a fixture: sources ['VIN','VOUT'], VOUT source_component None
```

### SCH-04 · check_power_cycles: a regulator's own input rail counts as a way out of an enable loop, so 'critical' stays empty for a loop that can never start

- Severity: high. Confidence: high
- Tools: check_power_cycles_tool, verify
- Nearest known issue: none (LIMITATIONS.md:3269 claims it works end to end)

MCU enables the LDO that powers it, no pull-up, no button: the loop ['+3V3','U1','U3'] is found but filed under info with the entry +12V -> U1 (kind power), critical is [], and verify's power_cycles row is no_findings. Any regulator has an input rail, so any loop through a regulator has such an entry. The input is necessary, not sufficient: EN still waits for the MCU. derive_boot_sequence on the same board says ok: false, so verify contradicts itself.

**Expected.** critical holds the loop; an entry counts only if it can satisfy the edge that closes the loop (an enable from a pull-up, button or other supply domain).

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/checks.py:471 and :497 (_valid_external_entries takes every incoming edge whatever its kind)

**Proposed fix.** For each member with an enable edge from inside the loop, need an enable-kind (or HW pull) entry from outside; a power-kind entry to that member does not count.

**Better message.** U1 cannot start: its EN (net BUCK_EN) is driven only by U3, which U1 powers through +3V3. Add a pull-up from the input rail, or drive EN from an always-on part.

**Repro and output**

```text
enable_cycle.py REPO WORK --ldo
enable net BUCK_EN, rail +3V3: critical=0 cycles=[['+3V3','U1','U3']] boot ok=False verify={'power_cycles':'no_findings','boot_sequence':'findings'}
sr check_power_cycles_tool -> info[0].entries = [{'from':'+12V','to':'U1','kind':'power'}]
```

### SCH-05 · net kind by name: '3V3_EN', 'VCP_TX', 'VSYNC' are read as power rails and VSS as a positive rail, which hides floating enables and voltage crossings with 'no_findings'

- Severity: high. Confidence: high
- Tools: check_floating_pins, check_voltage_mismatch_tool, analyze_enable_tree, derive_boot_sequence_tool, verify
- Nearest known issue: #709 item 3 (closed) fixed VDD_EN for the firmware strap only

classify_net matches a prefix with an optional suffix, so every net that starts with V, or with a voltage, is 'power': VCP_TX (the ST-Link name), VSYNC, VALVE_CTRL, VBUS_DET, 3V3_EN, 5V_EN, VDD_EN. Measured: a floating buck EN on a net named 3V3_EN / 5V_EN / VOUT_EN / VCORE_EN is not reported (BUCK_EN, EN and N7 are): the pin counts as 'tied to a rail'. A 5 V UART into a 3.3 V MCU is caught on USART1_RX and N1 but not on VCP_RX or V24_RX. An MCU-driven enable called 3V3_EN is an external rail in the boot order. A ground named VSS or 0V is a power rail, so EN pulled down to VSS reads as hardware-enabled. verify says no_findings in each case, not not_assessed.

**Expected.** A net is a rail because of its pins (power_out, power_in, regulator output, connector supply), the name only breaks ties; a net with a signal suffix (_EN, _PG, _TX, _RX, _DET, _SENSE) is never a rail; VSS / VSSA / 0V / GND1 / GNDPWR are ground.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/annotate.py:21 (_GROUND_NAMES has no VSS, 0V) and :25-37 (unanchored regex whose suffix group is optional), used by enable_tree.py:186

**Proposed fix.** Anchor the regex; classify signal suffixes before power (classify_signal_subtype already knows 3V3_EN is 'enable'); take ground from nets that hold pins named GND/VSS typed power_in; one shared ground set (derating, connector_protection, checks and annotate each keep their own).

**Repro and output**

```text
name_dependence.py REPO WORK (table in matrix.json, rows with [..])
{'defect':'5 V UART into 3.3 V MCU','names':'UART nets VCP_RX / VCP_TX','caught':false,'verify':{'status':'no_findings'}}
{'defect':'buck EN not driven','names':'net 3V3_EN','caught':false,'verify':{'status':'no_findings'}}
{'defect':'buck EN held off by R to ground','names':'ground VSS','caught':false,'verify':{'status':'no_findings'}}
```

### SCH-06 · check_voltage_mismatch: a part whose rail has no readable voltage drops out in silence, and the result has no list of what was not compared

- Severity: high. Confidence: high
- Tools: check_voltage_mismatch_tool, verify, design_review
- Nearest known issue: #698 (closed; fixed for the pin-voltage tool only), LIMITATIONS 'Variable rails'

The same 5 V to 3.3 V crossing is caught with the rail named +3V3 or VCC_3V3 and missed when it is +3.3VA (a stock KiCad power symbol), +3V3A, VDD33, VCC3V3, P3V3, VDD or N3. The tool returns violation_count 0, warnings 0, undecided 0 and no other hint; verify's row says no_findings because two other parts have a known rail. check_pin_voltage_tolerance_tool lists such pins since #698; this tool does not.

**Expected.** compared / not_assessed as in the pin-voltage check; the verify row is partly_assessed when a net has an endpoint with no known supply voltage.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/checks.py _primary_power_rail_per_component skips a rail with no voltage; packages/silkrein/src/silkrein/server/verify_summary.py _voltage only needs 2 parts with a known rail; annotate.py:54-63 does not parse 3V3A, 3.3VA, VDD33, VCC3V3, P3V3

**Proposed fix.** Add not_assessed: [{ref, rail, nets}] with 'needs': `rail_voltages.<rail>`; parse the seven spellings; a fixed regulator's output (AP2112K-3.3) can also give its rail a voltage without any name.

**Better message.** 7 signal nets not compared: the voltage of rail 'VDD33' (U1, U3) is not known. Pass rail_voltages={"VDD33": 3.3}.

**Repro and output**

```text
name_dependence.py: 7 of 8 rail spellings missed, each {'tool_says': {}, 'verify': {'status':'no_findings'}}
(+3.3VA, +3V3A, VDD33, VCC3V3, P3V3, VDD, N3)
```

### SCH-07 · check_strap_conflicts: the strap's level is never judged: BOOT0 floating or pulled high, ESP32 GPIO0 tied to ground, GPIO12 pulled up all read 'no_findings'

- Severity: high. Confidence: high; ESP32 levels are from Espressif's checklist as cited in the code, not re-read here
- Tools: check_strap_conflicts_tool, verify
- Nearest known issue: #697 (closed; EN and reset only)

The check looks for loads on a strap, not for its level. STM32F030 BOOT0 with no pull at all, or pulled to +3V3 (boots the ROM loader), ESP32 GPIO0 tied or pulled to GND (download mode for ever), GPIO12/MTDI tied or pulled to +3V3 (1.8 V flash supply, module does not boot): violation_count 0, verify strap_conflicts no_findings. The straps list shows a member resistor but not where it goes, so an agent cannot see it either. Floating BOOT0 is only seen by KiCad ERC. A pull resistor marked DNP is still listed as a member.

**Expected.** Each strap has level (high / low / floating / internal pull) and the boot mode it selects where the family is known; a level that stops a normal boot is a finding, an unknown one is undecided.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/checks.py:617 (only four load rules) and :693 (a hard strap is 'only in the inventory' whichever rail it is)

**Proposed fix.** Reuse held_pins (net pull direction and DNP) for strap pins; add a small table of normal-boot levels: STM32 BOOT0 low, ESP32 GPIO0 high, GPIO12 low, ESP32-S3/C3 equivalents, RP2040 QSPI_SS high.

**Better message.** U1 IO0 (GPIO0) is tied to GND: the ESP32 enters download mode at every reset. Pull it up to +3V3 and let a button pull it low.

**Repro and output**

```text
last.py and circuits.py boot0_floating / boot0_pulled_high
## IO0 tied to GND violations 0 straps [...('IO0_25','GND','hard-strapped to a r')] | bring_up no_findings
## IO12/MTDI pulled UP violations 0 | bring_up no_findings
boot0_floating: straps [{'pinfunction':'BOOT0_1','net':'BOOT0','members':[]}] violations []
```

### SCH-08 · analyze_power_tree: a buck with an internal VCC regulator (LMR33630) is budgeted on VCC; a stated 10 A on VOUT is ignored and ends in 'no_findings'

- Severity: high. Confidence: high
- Tools: analyze_power_tree
- Nearest known issue: none

On the buck_5v_2a fixture rail_budget takes VCC (the chip's internal 5 V LDO pin) as U1's output_rail. With loads {VOUT: 10} and a stated 3 A rating nothing is reported and 'needs' asks for 'loads: VCC'. Give it that (5 mA) and status is no_findings with 10 A still stated on a 3 A buck. The unused load is not mentioned.

**Expected.** The rail behind the inductor is the output; VCC is an internal supply. A stated load on a rail no regulator is judged for is reported.

**Where.** packages/silkrein-authoring/src/silkrein/authoring/authoring/rail_budget_loads.py _reg: 'if not out' follows the inductor only when no other power_out pin exists

**Proposed fix.** When the part has its own inductor, add the rail behind it always and drop VCC / VREG / INTVCC / BOOT-class power_out pins that carry only capacitors; list loads that reached no regulator in unused_loads.

**Better message.** loads: 10 A on VOUT was used by no regulator check (no regulator is known to feed VOUT).

**Repro and output**

```text
last.py on evals/fixtures/planted_defects/buck_5v_2a
## LMR33630 (3 A) loads {'VOUT': 10.0} status not_assessed output_rail VCC findings [] needs ['loads: VCC ...']
## LMR33630 (3 A) loads {'VOUT': 10.0, 'VCC': 0.005} status no_findings output_rail VCC findings []
```

### SCH-09 · analyze_power_tree: the output voltage is read from the rail's name; a feedback divider that sets another voltage is never compared

- Severity: high. Confidence: high that nothing sees it; the 0.765 V reference is from memory of the datasheet
- Tools: analyze_power_tree, check_spec, design_review, verify
- Nearest known issue: none (#701's list has loop stability, not the divider)

TPS562200 with 33.2k / 10k makes 3.3 V. With 52.3k / 10k (about 4.8 V), with the two resistors exchanged, with the top resistor on +12V, without the bottom resistor, or with FB unconnected, no check changes at all; rail_budget still prints output_v 3.3 and a dissipation computed with it. Nothing says the divider was not judged.

**Expected.** output_v has a source ('rail name' or 'divider'); a divider on an FB pin is solved when the reference is known, else not_assessed with needs regulators.U1.v_ref; topology faults (no bottom resistor, top not on this regulator's output, FB open) need no reference and are findings.

**Where.** no code reads an FB divider for its voltage (derating.py checks only its tolerance); support_pins.py covers BOOT / COMP / SS

**Proposed fix.** Add a feedback row to rail_budget: find FB/VFB/ADJ pin, the resistors to the own output and to ground; compare Vref*(1+Rt/Rb) with the rail's voltage, 5 % allowance; Vref from `regulators.<ref>.v_ref` or the saved electrical characteristics.

**Better message.** U1 feedback: 52.3k / 10k with a 0.765 V reference gives 4.77 V, but the rail is named +3V3.

**Repro and output**

```text
self_enable.py
## divider 33.2k/10k: output_v=3.3 status=no_findings
## divider 52.3k/10k: output_v=3.3 status=no_findings findings=[] divider mentioned=False
circuits.py: fb_divider_makes_5V, fb_divider_swapped, fb_top_to_12V, fb_bottom_missing: no row added in any of 15 checks
```

### SCH-10 · check_connector_protection: a clamp whose ground pin is open or on +3V3 still counts as protection (ok: true)

- Severity: high. Confidence: high
- Tools: check_connector_protection
- Nearest known issue: #252 (closed; voltage only)

USBLC6-2SC6 on USB: with pin 2 (GND) not connected, on a net that reaches only a test point, or on +3V3, the result is ok: true, errors 0, unprotected []. The array cannot shunt a strike to ground.

**Expected.** A clamp counts only when its ground / return pin is on a ground net.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/connector_protection.py:310-311: shunts[ref] is any(pin on ground OR on a rail), so VBUS alone satisfies it

**Proposed fix.** Require a ground pin on ground when the part has a pin named GND/VSS (or, without names, one pin on a ground net); report protection_parts[].return: 'open' and an error naming the pin.

**Better message.** D2 (USBLC6-2SC6) is on USB_DP but its GND pin 2 is not on a ground net: it protects nothing.

**Repro and output**

```text
probe2.py
## clamp_gnd_open {'ok': true, 'error_count': 0, 'warning_count': 0, 'unprotected': []}
## clamp_gnd_on_3v3 the same
## clamp_gnd_only_to_testpoint the same
```

### SCH-11 · check_floating_pins: a pull-up marked do-not-populate still holds the enable, so an open EN reads clean

- Severity: high. Confidence: high
- Tools: check_floating_pins, analyze_enable_tree, check_strap_conflicts_tool, verify
- Nearest known issue: none

R3, the only pull on the buck's EN, has dnp yes: violation_count 0, bring_up without a finding. The I2C and ESD checks ignore DNP parts correctly on the same sheet type.

**Expected.** A part that is not fitted pulls nothing.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/enable_tree.py:137 (_find_pull_rails has no DNP test; held_pins.py:113 has one, so held returns None and the 'elif pulls' branch files the pin as hw_enabled); annotate.py:250 and checks.py:617 also lack it

**Proposed fix.** Filter DNP parts once, when the NetGraph is built for these checks, and list them in the result; or call _is_dnp in the three places.

**Better message.** U1.5 (EN) floats: its only pull-up R3 is marked do-not-populate.

**Repro and output**

```text
probe3.py
## EN pull-up DNP {'violation_count': 0, 'violations': [], 'suppressed': []} bring_up findings: []
## i2c pull-ups fitted=DNP -> 'no pull-up. An open-drain line with none never goes high'
```

### SCH-12 · check_pinmux: verdict 'clean' and a design_review 'pass' when no net name could be read (0 pins checked)

- Severity: medium. Confidence: high
- Tools: check_pinmux, design_review
- Nearest known issue: #807 item 2 (open) says no populated board reaches this today; this one does

With nets N1, N2, ... every MCU pin is not_named, summary has violations 0, undetermined 0, verdict 'clean', and design_review lists pinmux under passed. The TX/RX swap that is a violation with real names is 'clean' here. The summary does not count not_named or ok pins.

**Expected.** verdict 'not_assessed' when no pin is ok; counts of ok and not_named in the summary.

**Where.** packages/silkrein-firmware/src/silkrein/firmware/firmware/pinmux.py:797

**Proposed fix.** Count statuses; 'clean' needs ok > 0; add checked / not_named to summary and make the review row partly_assessed with the count.

**Better message.** 0 of 7 signal pins checked: no net name says which peripheral it carries. Name the nets (USART1_TX, I2C1_SCL, ...).

**Repro and output**

```text
run_all.py WORK REPO --neutral uart_swapped
pinmux verdict clean {'mcus_checked': 1, ..., 'violations': 0} pins all 'not_named'; design_review passed ['erc','pinmux']
```

### SCH-13 · no check compares a bus pin's name with the net it is on: SDA on the SCL net, D+ on D-, pass everywhere

- Severity: medium. Confidence: high
- Tools: check_pinmux, enhanced_erc_report, check_spec, design_review
- Nearest known issue: #709 (closed; TX/RX in firmware export)

SDA and SCL exchanged at the BME280, or UD+ and UD- exchanged at the CH340C, changes no row in 15 checks. check_pinmux judges only the MCU's side, and enhanced_erc's i2c_pullups finds the lines by net or pin name but does not notice that they disagree.

**Expected.** A pin that names a bus role (SDA/SDI, SCL/SCK on an I2C part, D+/DP/UD+, D-/DM/UD-, CANH/CANL, A/B of RS-485) on a net or beside pins that name the other role of the same bus is a finding.

**Where.** not present

**Proposed fix.** A net-level rule in enhanced_erc_report: collect role tokens of all pins (and of the name) on a net; both roles of one pair on one net is a finding. It needs no net names, so it also works with N1 / N2.

**Better message.** Net I2C1_SCL joins U1.17 (I2C1_SCL) to U3.3 (SDI = SDA) while U3.4 (SCK) is on I2C1_SDA: SDA and SCL are exchanged at U3.

**Repro and output**

```text
run_all.py WORK REPO i2c_swapped_at_sensor usb_dp_dm_swapped node; summarize.py: nothing added over the baseline
```

### SCH-14 · check_spec: ok: true for specs build_project refuses (unknown pin, unknown symbol, footprint with too few pads)

- Severity: medium. Confidence: high
- Tools: check_spec
- Nearest known issue: none

The tool promises 'using the build's own decisions'. A node on R1 pin 7, symbol Sensor:BME999, and a BME280 on SOT-23 all give ok: true with no warning; build_project then stops with node_without_pad or SymbolNotFound. Also silent: resistor values 'banana', '10uF', '-4.7k', both ends of a resistor on one net, and nets that differ only in case (SDA / Sda).

**Expected.** ok: false for what the build refuses.

**Where.** spec_check.py check_spec does not call pad_binding_gate.nodes_without_pad nor resolve every symbol

**Proposed fix.** Call nodes_without_pad and the symbol resolver; add parts.value_unreadable / value_wrong_unit (parse_value plus the unit letter against R / C / L), structure.part_shorted (all pins on one net), netplan.names_differ_by_case.

**Better message.** U1: KiCad has no symbol 'Sensor:BME999' in library Sensor. Close: BME280, BME680.

**Repro and output**

```text
spec_abuse.py REPO; forgotten_pin.py REPO WORK unknown_pin symbol_unknown footprint_wrong_pins
## unknown_pin: check_spec ok=True ... build: REFUSED node_without_pad
## symbol_unknown: check_spec ok=True ... build: REFUSED SymbolNotFound
```

### SCH-15 · check_pin_voltage_tolerance_tool: overrides that match nothing are ignored in silence, and the U1.16 spelling fails with 'not enough values to unpack'

- Severity: medium. Confidence: high
- Tools: check_pin_voltage_tolerance_tool
- Nearest known issue: none

{'U99,1': {'v_max': 2}} and {'U1,16': {'vmax': 2}} return violation_count 0 with no word about the unused override; the right spelling of the second gives 1 violation. {'U1.16': ...}, the form check_connector_protection's waivers use, gives a Python unpack error. rail_voltages on the same tool already reports unmatched names.

**Expected.** Both spellings accepted; an unknown pin or key is refused or listed.

**Where.** packages/silkrein/src/silkrein/server/tools/analysis.py:287-289; pin_voltage.py:534-538 (unknown ref is skipped; an unknown key is merged)

**Proposed fix.** Parse 'U1.16' and 'U1,16'; refuse unknown keys; add overrides.unmatched beside rail_voltages.unmatched.

**Better message.** overrides['U1.16']: write the pin as "U1,16". overrides['U1,16']: unknown key 'vmax'; accepted: v_max, v_min, v_nom, kind.

**Repro and output**

```text
last.py
## override {'U1.16': {'v_max': 2.0}} {'ok': False, 'reason': 'not enough values to unpack (expected 2, got 1)'}
## override {'U99,1': ...} {'violation_count': 0}
## override {'U1,16': {'vmax': 2.0}} {'violation_count': 0}
```

### SCH-16 · LED and diode checks: no series resistor, a 330M or 3.3 ohm resistor, and a reversed flyback diode pass; the LED and polarity rules run only on a spec, not on a schematic

- Severity: medium. Confidence: high for the misses; thresholds are a proposal
- Tools: check_spec, design_review, verify
- Nearest known issue: #701 (open) lists neither

An LED straight on an MCU pin, R6 = 3.3 or 330M, and a flyback diode the wrong way round across a relay coil (a short when the FET turns on) give no finding anywhere. A reversed LED, a reversed electrolytic and a MOSFET with drain and source exchanged ARE caught by check_spec, but design_review and verify on the same .kicad_sch show nothing and do not say that these rules were not run.

**Expected.** The rules run on both forms; LED current is estimated from rail, a stated forward-voltage range and the resistor.

**Where.** packages/silkrein-authoring/src/silkrein/authoring/authoring/spec_check_values.py:120 (polarity_suspects: LEDs only, called only from check_spec)

**Proposed fix.** Run the parts.* rules on the netlist in design_review as a 'part_wiring' row; add led_current (none, > 30 mA, < 0.05 mA) and diode_across_rail (anode on the higher of two known rails, or anode on the coil's supply side).

**Better message.** D1 has no series resistor between U1.10 and GND.

**Repro and output**

```text
run_all.py WORK REPO led_no_resistor led_resistor_10x_low led_resistor_typed_330M flyback_diode_reversed led_reversed node supply; summarize.py
```

## Electrical and physical checks (AN)

### AN-01 · pdn: a rail whose only connector is the load is graded from that connector to itself, 0.0 mV, within budget

- Severity: high. Confidence: high
- Tools: analyze_pdn_tool, analyze_all_power_rails_tool, design_review (pdn_drop)
- Nearest known issue: #161 (closed, another way to a wrong guessed source)

With no source given, the ladder takes the regulator's power_out pin, else the first J* pad on the rail. On a buck the output rail sits behind the inductor, so no regulator pin is on it and the output connector is taken as the SOURCE. The caller names that same pad as the sink; the drop is 0.0 mV whatever the copper is. On buck_5v_2a with every VOUT track cut to 0.2 mm the real path L1.2 -> J2.1 is 89 mOhm / 179 mV at 2 A; the tool says 0.0 mV, all_within_budget true, no warning, and the design_review row reads pass with rails: 2. The unmutated fixture does the same, so the row can never fail for this rail.

**Expected.** The rail reached through the regulator's inductor starts at the inductor's rail pad (or: not judged). A sink that is the source pad is never a graded path.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_analyze.py:163-206 (_auto_resolve_source: regulator pin on the rail, else first J* pad) and :394-412 (no check that the resolved source is one of load.sinks); packages/silkrein/src/silkrein/server/design_review_rows.py pdn_drop takes all_within_budget as it is

**Proposed fix.** 1) Resolve a switching rail through its inductor: regulator SW pin -> L -> rail pad. 2) Never pick a pad that is a sink of the load. 3) A sink equal to the source is an unjudged sink: all_within_budget null + not_checked. 4) pdn_drop row reports such a rail as a gap.

**Better message.** rail 'VOUT': no source given, and the only connector on it (J2.1) is the load you named, so nothing was measured. Pass source: {ref: 'L1', pad: '2'} (the inductor's output pad).

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR self_source
source given as L1.2: {'ref': 'J2', 'pad': '1', 'voltage_drop_mv': 178.77748488868951, 'within_budget': True}
source auto-resolved: {'ref': 'J2', 'pad': '1', 'auto_resolved': True} {'net': 'VOUT', 'ref': 'J2', 'pad': '1', 'voltage_drop_mv': 0.0, 'within_budget': True} True []
design_review pdn_drop: pass rails 2
ampacity of the same board: {'net': 'VOUT', 'layer': 'F.Cu', 'width_mm': 0.2, 'temp_rise_c': 94.46, 'within_budget': False, 'min_width_mm': 0.781} | row in design_review checks: False | in other_checks: True
```

### AN-02 · pdn / ampacity / ac_pdn: a negative, zero, NaN or missing load current reads as within budget, and design_review's pdn_drop turns from findings to pass

- Severity: high. Confidence: high
- Tools: analyze_pdn_tool, analyze_all_power_rails_tool, design_review (pdn_drop), check_ampacity_tool (loads), analyze_ac_pdn_tool
- Nearest known issue: incomplete fix of #636 (its item 7 fixed the sign only for net_currents)

A sink of -20 A gives a drop of -302 mV, and -302 <= 50 mV budget, so the rail passes; +20 A fails. An empty sinks list, or 0 A, is all_within_budget true with no warning (LIMITATIONS says discovery refuses an empty sink list because it is vacuously true; the load= and currents= paths still accept it). check_ampacity takes the magnitude of net_currents (#636) but loads= with NaN solves to 0.0 A per track and passes a 0.15 mm neck. analyze_ac_pdn with i_transient_a 0 or -1 makes Z_target infinite: within_target true, margin Infinity. analyze_ac_pdn also accepts v_ripple_v 50 (margin 15) and a frequency range of 1 to 10 Hz (margin 25) without a word.

**Expected.** A current must be a finite number above 0; anything else is refused (a rail that sources current can say so by name). No sinks: null + not_checked.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_analyze.py:848 (within_budget = v_drop <= budget_drop_v, signed), :924-926 (all() over an empty list), packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_types.py (float(current_a) with no check), packages/silkrein-analysis/src/silkrein/analysis/analysis/ac_pdn.py:403 (z_flat = inf when i_transient_a <= 0). NaN -> 0.0 A in segment_currents: not traced to the line

**Proposed fix.** One validator for physical inputs shared by these tools, as rf_link_budget already has (it refused all 15 abuses tried, each with the range and the unit). Compare abs(v_drop).

**Better message.** sinks[0].current_a = -20.0 is not a load current: give the current the pad draws, in amps, above 0.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR current_sign
rails VIN +20 A: {'net': 'VIN', 'ref': 'U1', 'pad': '2', 'voltage_drop_mv': 301.7921298636498, 'within_budget': False} False
   design_review pdn_drop: findings
rails VIN -20 A: None True
   design_review pdn_drop: pass
analyze_pdn, no sinks -> True []
analyze_pdn, 0 A -> True []
ampacity loads NaN A -> True {'net': '+5V', 'layer': 'F.Cu', 'width_mm': 3.0, 'current_a': 0.0, 'temp_rise_c': 0.0, 'within_budget': True, 'min_width_mm': None}
```

### AN-03 · analyze_thermal: a dissipation given under an unknown key (power_mw, power) is 0 W, and the part passes at ambient; design_review agrees

- Severity: high. Confidence: high
- Tools: analyze_thermal_tool, design_review (thermal)
- Nearest known issue: #684 (closed; unknown keys in the circuit spec, not in tool arguments)

{'U1': {'power_mw': 9000, 'theta_jc_k_w': 10}} gives 25.0 C, all_within_budget true, no warning, and the design_review thermal row is pass; the same 9 W given as power_w is 440 C. Unknown keys in the per-part dict are dropped and power_w defaults to 0.0. 'theta_jc' for 'theta_jc_k_w' is dropped too: 124 C pass where the right key gives 147 C fail. A negative theta_jc_k_w is used as it is (3 W reads 60 C, pass, in the review too).

**Expected.** Unknown keys and a missing or non-positive power refused; theta_jc_k_w >= 0.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/thermal.py:744-763 (_resolve_dissipation: setdefault('power_w', 0.0), no key check)

**Proposed fix.** Check keys against the documented set with a did-you-mean (SpecKeyError and undeclared_args do this elsewhere); power_w required, finite, > 0; theta_jc_k_w finite, >= 0.

**Better message.** dissipation['U1']: unknown key 'power_mw' - did you mean 'power_w' (watts)? Accepted: power_w, theta_jc_k_w, pad, datasheet_pdf, package, part.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR thermal_keys
{'power_w': 9, 'theta_jc_k_w': 10} -> 440.33 C False ['U1: 440 C is above the melting point of solder (217 C) — read it as far too hot, not as a temperature'] | review: findings
{'power_mw': 9000, 'theta_jc_k_w': 10} -> 25.0 C True [] | review: pass
{'power_w': 2.3, 'theta_jc_k_w': 10} -> 146.95 C False [] | review: findings
{'power_w': 2.3, 'theta_jc': 10} -> 123.95 C True [] | review: not_assessed
{'power_w': 2.3} -> 123.95 C True [] | review: not_assessed
{'power_w': 3, 'theta_jc_k_w': -30} -> 60.26 C True [] | review: pass
```

### AN-04 · analyze_thermal: all_within_budget is true against max_junction_c when only the pad temperature is known; design_review refuses the same verdict

- Severity: medium. Confidence: high
- Tools: analyze_thermal_tool
- Nearest known issue: none

Without theta_jc_k_w the figure is the thermal-pad temperature. The tool still compares it with max_junction_c and returns within_budget true and all_within_budget true, warnings []. Only a note inside the part says it is not a junction. 2.3 W on the buck: 124 C against 125 C 'within budget'; with the part's 10 K/W it is 147 C. design_review treats this case as not_assessed, so the two surfaces disagree.

**Expected.** Pad temperature over the limit: false. Under the limit with no theta_jc: null, with a not_checked row, as design_review does.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/thermal.py:1158-1162 (within_budget = t_j <= max_junction_c) and :1165-1166 (note only)

**Proposed fix.** Move design_review_rows' pad_only rule into analyze_thermal.

**Better message.** U1: 124 C is the pad, not the junction; the limit of 125 C cannot be judged. Pass theta_jc_k_w (datasheet, junction-to-case bottom) or datasheet_pdf.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR thermal_keys
{'power_w': 9, 'theta_jc_k_w': 10} -> 440.33 C False ['U1: 440 C is above the melting point of solder (217 C) — read it as far too hot, not as a temperature'] | review: findings
{'power_mw': 9000, 'theta_jc_k_w': 10} -> 25.0 C True [] | review: pass
{'power_w': 2.3, 'theta_jc_k_w': 10} -> 146.95 C False [] | review: findings
{'power_w': 2.3, 'theta_jc': 10} -> 123.95 C True [] | review: not_assessed
{'power_w': 2.3} -> 123.95 C True [] | review: not_assessed
{'power_w': 3, 'theta_jc_k_w': -30} -> 60.26 C True [] | review: pass
```

### AN-05 · ampacity / pdn: copper_thickness_m takes 0.035, 35, 0 or a negative value and reports a 0.0 C rise, within budget

- Severity: high. Confidence: high
- Tools: check_ampacity_tool, analyze_pdn_tool, analyze_all_power_rails_tool, design_review (pdn_drop)
- Nearest known issue: none

The parameter is in metres; its neighbours are in mm (analyze_impedance: copper_thickness_mm) and um (analyze_thermal: outer_cu_um, via_plating_um). 0.035 (meaning mm) is 35 mm of copper: a 0.15 mm neck at 3 A drops from +381 C to 0.0 C and passes, and the PDN drop is 1000 times too small. 0 and negative thickness also pass, because a cross-section <= 0 is given a 0.0 C rise. No warning.

**Expected.** Values outside a copper foil's range (about 5 um to 500 um) refused with the unit; an undefined cross-section is an error, not 0.0 C.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_ampacity.py:81-82 and :139-140 (area <= 0 -> 0.0 C); packages/silkrein-core/src/silkrein/core/analysis/board_stackup.py:227-233 (float(value), no range)

**Proposed fix.** Range-check in copper_thickness_map_m (one place, all callers) and return inf / raise for area <= 0. Better still, accept copper_thickness_um on every tool and keep the _m form as an alias.

**Better message.** copper_thickness_m = 0.035 is 35 mm of copper: the unit is metres. 1 oz is 3.5e-05.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR copper_units
truth: 0.15 mm x 35 um at 3 A, IPC-2221 outer: +381 C
  copper_thickness_m = None -> False 381.33 C []
  copper_thickness_m = 0.035 -> True 0.0 C []
  copper_thickness_m = 35 -> True 0.0 C []
  copper_thickness_m = 0 -> True 0.0 C []
  copper_thickness_m = -3.5e-05 -> True 0.0 C []
  analyze_pdn at 0.035: {'ref': 'U1', 'pad': '1', 'voltage_drop_mv': 0.06192, 'within_budget': True} True (truth 61.9 mV)
```

### AN-06 · check_ampacity: a net carried by a pour passes when it also has one short track; the pour neck is never named

- Severity: high. Confidence: high
- Tools: check_ampacity_tool
- Nearest known issue: none (#636 fixed the pour-only case)

A pour-only net is correctly null + not_checked. Add a 1 mm stub of 2 mm track on the pad and the same net is all_within_budget true with not_checked [] and no mention of the pour, under net_currents and under loads. The 0.3 mm x 4 mm neck in the pour carries 3 A: +122 C by the tool's own IPC-2221 fit. Most real power nets are pour plus a few tracks. The tool text says pours are excluded; the verdict does not.

**Expected.** A net with a pour whose current was not graded is null with a not_checked row, or the neck is graded: the loads solve already has the mesh current.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_ampacity.py:434-441 (only 'no tracks at all' is recorded) and :395-420 (loads path, same)

**Proposed fix.** Record not_checked {net, why: 'the pour on F.Cu carries part of the current and is not graded'} whenever the net has filled copper. Then, under loads, grade the mesh: current through the narrowest cut.

**Better message.** net '+5V': its tracks are within budget, but it also runs in a pour on F.Cu that this check does not grade. Look for necks there, or widen the pour.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR pour_neck
truth: 3 A through a 0.3 mm pour neck, IPC-2221 outer: +122 C
pour only net_currents -> None not_checked 2 warnings ["net '+5V' has no track segments (pour-only or unrouted) — am", "net '+5V' has no vias and no track segments (pour-only or un"]
pour only loads -> None not_checked 2 warnings ["net '+5V': no solved track segments", "net '+5V' has no vias and no track segments (pour-only or un"]
pour + a 1 mm stub of 2 mm track net_currents -> True not_checked 0 warnings ["net '+5V' has no vias — via ampacity is a barrel metric; ski"]
pour + a 1 mm stub of 2 mm track loads -> True not_checked 0 warnings ["net '+5V' has no vias — via ampacity is a barrel metric; ski"]
```

### AN-07 · design_review: no ampacity row, so a 94 C track on a rail whose current it was given reads pass

- Severity: medium. Confidence: high
- Tools: design_review
- Nearest known issue: #699 (closed; rows and verdict)

Given inputs.pdn_drop.currents, the review knows the current of each rail and still does not run check_ampacity. buck_5v_2a with VOUT at 0.2 mm and 2 A: DRC pass, pdn_drop pass; check_ampacity on the same board says +94 C, min width 0.781 mm. Ampacity is only listed in other_checks, which has no status and does not enter verdict, so (read from the code, not run) a review can reach pass with it never run. The same holds for return_path (plane continuity).

**Expected.** An ampacity row fed from the pdn_drop currents; not_assessed when there are none.

**Where.** packages/silkrein/src/silkrein/server/design_review.py (CHECKS has no ampacity; other_checks is a plain list) and :336 (verdict counts rows only)

**Proposed fix.** Add the row (loads model where source and sinks are known, else net_currents). Make other_checks entries not_assessed rows, or name them beside a pass verdict.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR self_source
source given as L1.2: {'ref': 'J2', 'pad': '1', 'voltage_drop_mv': 178.77748488868951, 'within_budget': True}
source auto-resolved: {'ref': 'J2', 'pad': '1', 'auto_resolved': True} {'net': 'VOUT', 'ref': 'J2', 'pad': '1', 'voltage_drop_mv': 0.0, 'within_budget': True} True []
design_review pdn_drop: pass rails 2
ampacity of the same board: {'net': 'VOUT', 'layer': 'F.Cu', 'width_mm': 0.2, 'temp_rise_c': 94.46, 'within_budget': False, 'min_width_mm': 0.781} | row in design_review checks: False | in other_checks: True
```

### AN-08 · analyze_impedance: only the widest-share width is graded; a net with 24 of its 50 mm at 86 ohm passes a 50 ohm target

- Severity: high. Confidence: high
- Tools: analyze_impedance_tool, design_review (impedance), check_rf_structure_layout_tool (controlled_impedance_feed)
- Nearest known issue: none

A net 26 mm at 0.375 mm (48.3 ohm) and 24 mm at 0.1 mm (86.2 ohm by the same tool) reports one row: width 0.375, length_mm 50.0, 48.3 ohm, within tolerance, warnings []. Nothing in the result says other widths exist. With a third width the tool grades the largest single share, whatever it is. The tool text says 'dominant width'; the result does not.

**Expected.** Every (layer, width) section longer than a materiality length graded, or at least listed; a section out of tolerance over a length that matters is a failure.

**Where.** packages/silkrein-core/src/silkrein/core/analysis/length_match.py:61-62 (dominant_layer / dominant_width_mm) used by packages/silkrein-analysis/src/silkrein/analysis/analysis/impedance.py:528-575

**Proposed fix.** Return sections: [{layer, width_mm, length_mm, z0_ohm, within_tolerance}] and grade all of them, with a floor (for example 2 mm or 10 % of the net) for pad escapes, stated in the result. As a first step add graded_fraction and make the verdict null under 0.9.

**Better message.** net 'SIG': 26.0 of 50.0 mm graded (0.375 mm, 48.3 ohm, ok); 24.0 mm at 0.1 mm is 86.2 ohm, out of tolerance at [31, 20]..[55, 20].

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR impedance
z_ok         {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck       {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck_only  {} -> 0.1 mm 86.24 ohm fail not_checked [] warnings [] source board
z_noplane    {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_ok         {'dielectric_height_mm': 1.5, 'dielectric_eps_r': 4.4} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
design_review impedance row, no plane on the board: pass
```

### AN-09 · analyze_impedance: a microstrip with no reference plane under it passes 50 ohm; the copper is assumed, not looked for

- Severity: high. Confidence: high
- Tools: analyze_impedance_tool, design_review (impedance), check_rf_structure_layout_tool (controlled_impedance_feed)
- Nearest known issue: none

Delete the GND pour: 2-layer board, one track on F.Cu, no copper on B.Cu. Result unchanged: 48.3 ohm, all_within_tolerance true, not_checked [], warnings []; the design_review impedance row is pass. The height to the next copper LAYER of the stackup is used, whether or not that layer has copper under the track. Same for a track that runs over a VCC half of the plane.

**Expected.** A net with no pour on the layer the model takes as its reference is not graded; partial coverage is stated.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/impedance.py:531-535 (_resolve_geometry reads the stackup only; zones of the parsed board are never read)

**Proposed fix.** Run the sampling of assess_reference_plane_continuity for each graded net on its reference layer; coverage 0 -> not_checked, below 1 -> a reference_coverage field and a warning.

**Better message.** net 'SIG': no copper on B.Cu under it, so 48.3 ohm (which assumes a plane 0.2 mm below) does not hold. Add a reference pour or pass coplanar_gaps.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR impedance
z_ok         {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck       {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck_only  {} -> 0.1 mm 86.24 ohm fail not_checked [] warnings [] source board
z_noplane    {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_ok         {'dielectric_height_mm': 1.5, 'dielectric_eps_r': 4.4} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
design_review impedance row, no plane on the board: pass
```

### AN-10 · reference planes: continuity samples every 0.5 mm, so a plane cut in two by a 0.3 mm or 0.45 mm gap reads continuous

- Severity: high. Confidence: high
- Tools: analyze_reference_plane_continuity_tool, check_rf_structure_layout_tool (reference_plane_continuity)
- Nearest known issue: none

Samples are points; a gap narrower than sample_step_mm falls between them. Pour-to-pour gaps are normally 0.2 to 0.5 mm, the size the default step can miss. Two GND pours 0.3 mm (and 0.45 mm) apart across a 50 mm track: coverage 1.0, all_continuous true, no warning; at step 0.05 the same board is false. A large step passes any board (2 samples). An arc track is sampled on its chord: an arc that leaves the plane by 6 mm is coverage 1.0. analyze_reference_plane_crossings also says no_crossings true on these boards (AN-11), so every plane check passes a split plane.

**Expected.** The gap found whatever its width: intersect the track's centre line (arcs as arcs) with the fill.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_reference_plane.py:229-232 (point samples on the start-end line; an arc is sampled on its chord)

**Proposed fix.** Exact segment / polygon intersection: collect the crossings with every fill edge, then test the midpoint of each interval. No step needed; keep the parameter as an upper bound and refuse <= 0. Flatten arcs first, as length_match does.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR plane_step
plane cut in two by a 0.3 mm gap, step default 0.5: True 1.0 []
plane cut in two by a 0.3 mm gap, step 0.05: False 0.994 []
   rf rule reference_plane_continuity: pass
plane cut in two by a 0.45 mm gap, step default 0.5: True 1.0 []
plane cut in two by a 0.45 mm gap, step 0.05: False 0.991 []
   rf rule reference_plane_continuity: pass
step 1e6: True samples 2
arc bulging 6 mm past the plane edge: True 1.0 []
```

### AN-11 · analyze_reference_plane_crossings: no_crossings is true for a signal over a split between pours, a VCC half-plane or a VCC island; design_review's row reads pass

- Severity: high. Confidence: high
- Tools: analyze_reference_plane_crossings_tool, design_review (reference_plane_crossings)
- Nearest known issue: none

The tool says it detects 'signal nets crossing a slot/split in their reference plane'. It looks only for a foreign TRACK on the reference layer. A 2 mm gap between two GND pours, a plane that is GND on one half and VCC on the other, and a VCC pour carved out of the GND pour are all no_crossings true, not_checked [], warnings []; analyze_reference_plane_continuity finds all three on the same boards. design_review runs only this one, so its row is pass, and traceability offers the verdict as evidence for 'plane-split crossings'.

**Expected.** Splits between pours reported as crossings, or no_crossings null naming what was not scanned; the design_review row covers them.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_reference_plane.py:422-440 (only tracks are offenders); packages/silkrein/src/silkrein/server/design_review.py:213-229; packages/silkrein-analysis/src/silkrein/analysis/traceability/suggest.py:28

**Proposed fix.** Merge the two checks in the review row: run continuity over the nets with a reference pour. In the tool, add the fill gaps along each signal as crossings with offender 'gap' or the foreign pour's net.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR plane_split
2 mm gap between two GND pours: no_crossings True warnings [] | continuity False 0.9604 | review row pass
half the plane is VCC: no_crossings True warnings [] | continuity False 0.4752 | review row pass
VCC pour carved into GND: no_crossings True warnings [] | continuity False 0.7921 | review row pass
VCC track cut through GND (control): no_crossings False warnings ['tracks of 1 net(s) on B.Cu were not scanned: no reference pour on a layer next to them'] | continuity False 0.9901 | review row findings
```

### AN-12 · synthesize_filter: gain is ignored for sallen_key, rc and passive_lc and unknown request keys are dropped, with meets_spec true

- Severity: high. Confidence: high
- Tools: synthesize_filter
- Nearest known issue: none

gain: 10 with topology sallen_key returns a unity-gain stage: ngspice reads 0.0 dB where 20 dB was asked, meets_spec true, no warning. gain is a listed request key and the text does not say it is MFB only. For a fourth-order MFB the gain is applied per stage: 10 gives 40 dB, also meets_spec true. The verification never compares the passband gain. Misspelt keys ('gian', 'stopband_attn_db') are ignored in silence; synthesize_matching_network refuses them by name.

**Expected.** The asked passband gain built and verified, or refused for the topology.

**Where.** packages/silkrein-authoring/src/silkrein/authoring/authoring/filter_synth_design.py:205 (gain read) and :221-240 (used by _mfb_* only, once per stage); no key check in the request parser

**Proposed fix.** Refuse gain != 1 for sallen_key / rc / passive_lc (or build the K > 1 Sallen-Key stage), split the gain over the MFB stages, add a passband_gain check to verification, and refuse unknown keys as synthesize_matching_network does.

**Better message.** gain = 10 is not available with topology 'sallen_key' (unity gain). Use topology 'mfb', or add a gain stage.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR filter_gain
{'topology': 'sallen_key', 'order': 2, 'gain': 10} -> meets_spec True | DC gain simulated -0.0 dB | warnings ['designed and verified with an IDEAL op-amp model -']
{'topology': 'mfb', 'order': 2, 'gain': 10} -> meets_spec True | DC gain simulated 20.0 dB | warnings ['designed and verified with an IDEAL op-amp model -']
{'topology': 'mfb', 'order': 4, 'gain': 10} -> meets_spec True | DC gain simulated 39.99 dB | warnings ['designed and verified with an IDEAL op-amp model -']
{'topology': 'sallen_key', 'order': 2, 'gian': 10} -> meets_spec True | DC gain simulated -0.0 dB | warnings ['designed and verified with an IDEAL op-amp model -']
{'topology': 'passive_lc', 'impedance_ohm': 50, 'stopband_hz': 2000, 'stopband_attn_db': 80, 'order': 2} -> meets_spec True | DC gain simulated -6.02 dB | warnings []
```

### AN-13 · pdn: a rail whose voltage is not known is graded at 3.3 V without saying so, and a misspelt rail_voltages key is ignored

- Severity: medium. Confidence: high
- Tools: analyze_pdn_tool, analyze_all_power_rails_tool
- Nearest known issue: none

15.09 mOhm at 5 A drops 75 mV. At the rail's 1.0 V the 5 % budget is 50 mV: fail. With rail_voltages left out, or misspelt ('VINN'), it is graded against 3.3 V (165 mV): pass, warnings []. design_review catches the first case (_voltage_is_a_guess) but the tools do not.

**Expected.** Unknown voltage: the drop reported and the verdict null. An unmatched rail_voltages key: not_checked.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_analyze.py:1064 (infer_rail_voltage(...) or 3.3), packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_types.py:33,50

**Proposed fix.** Carry rail_voltage_source: stated | name | assumed, return null when assumed, and run rail_voltages through by_board_net as targets are.

**Better message.** rail 'VIN': its voltage is not in its name; pass rail_voltages={'VIN': <V>}. The drop is 75.4 mV; no budget to judge it by.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR rail_voltage
rail_voltages={'VIN': 1.0} -> graded at 1.0 V budget 50.0 mV drop 75.4 -> False []
none given -> graded at 3.3 V budget 165.0 mV drop 75.4 -> True []
misspelt {'VINN': 1.0} -> graded at 3.3 V budget 165.0 mV drop 75.4 -> True []
```

### AN-14 · check_isolation_topology: a barrier part that states 1 mm creepage passes a pair that needs 8 mm

- Severity: high. Confidence: high (the description names insulation class and voltage only, so the creepage half is a gap, not a broken promise)
- Tools: check_isolation_topology_tool, design_review (isolation_topology)
- Nearest known issue: none

isolation_rating.creepage_mm / clearance_mm are parsed and never compared. For MAINS / SELV at 2xMOPP, 250 Vrms, derive_isolation_rules gives 8 mm creepage and 5 mm clearance; a part whose rating says creepage_mm 1.0, clearance_mm 1.0 is ok true with no violation. A 250 V peak rating against 250 V rms (354 V peak) is ok true with a warning only, although the figures decide it. The board DRC may still catch the pads, but this is the pre-layout gate, and a certified package distance is not what DRC measures.

**Expected.** barrier_under_rated when the part's own creepage or clearance is under the derived one; both voltages on one basis before comparing.

**Where.** packages/silkrein-core/src/silkrein/core/authoring/isolation.py _evaluate_crossings:615-631 (covers = insulation and voltage only)

**Proposed fix.** Take the derived distances of the pair (derive_isolation_rules) and compare; not stated -> a warning naming the field. Convert rms <-> peak by sqrt(2) for the comparison, an error when it does not cover.

**Better message.** barrier 'U1' states creepage 1.0 mm; 'MAINS'/'SELV' needs 8 mm (2xMOPP, 250 Vrms, iec60601-1).

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR isolation
required: [('clearance', '5mm'), ('creepage', '8mm')]
{'creepage_mm': 8.0} -> ok True []
{'creepage_mm': 1.0, 'clearance_mm': 1.0} -> ok True []
{'working_voltage_basis': 'peak'} -> ok True [('barrier_voltage_basis_mismatch', 'warning')]
```

### AN-15 · analyze_pdn: the drop in the ground return is not included and not mentioned; 530 mV of loss on 5 V reads 37 mV, within budget

- Severity: medium. Confidence: high that it is silent; whether it should fail by default is the owner's call
- Tools: analyze_pdn_tool, analyze_all_power_rails_tool, design_review (pdn_drop)
- Nearest known issue: none

A 2 mm rail with its GND return on one 0.15 mm x 50 mm track at 3 A: the load loses 37 mV in the rail and 493 mV in the return. The tool judges the rail alone and returns all_within_budget true, warnings []. One net per call is by design, but neither the tool text, the result nor LIMITATIONS says the budget excludes the return.

**Expected.** The result says the return is not included; better, it is solved too.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_analyze.py (one net per solve; no field for the return)

**Proposed fix.** Short term: not_included: ['ground return'] in every report and in the review row. Then return_net: solve it with the same sinks reversed at their ground pads and add it to the budget.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR return_drop
GND return 0.15 mm x 50 mm at 3 A drops 493 mV of 5 V (budget 250 mV)
analyze_pdn: {'ref': 'U1', 'pad': '1', 'voltage_drop_mv': 36.85714285714286, 'within_budget': True} True []
```

### AN-16 · MCP results: a numpy bool is sent as the string "True" / "False", so within_budget "False" is truthy (check_ampacity loads)

- Severity: medium. Confidence: high
- Tools: check_ampacity_tool
- Nearest known issue: none

When a track lies on its own pour the solved current is a numpy scalar and dt <= allowed is a numpy.bool. FastMCP serialises it with fallback=str: worst.within_budget and hot_segments[].within_budget arrive as "False". An agent or script that tests `if worst['within_budget']` reads a 222 C track as fine. The top-level all_within_budget is a real bool.

**Expected.** JSON booleans.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_ampacity.py:369 (within = dt <= allowed_temp_rise_c); the boundary turns any unknown type into str (mcp func_metadata to_json fallback=str, and mcp_app.py:288 default=str)

**Proposed fix.** bool() at :369 and :463, float() in track_current; and at the boundary convert numpy scalars with .item() and fail a test on anything else that falls back to str.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR bool_string
nets[0].worst.within_budget = "False" at 222.53 C
```

### AN-17 · analyze_impedance: dielectric_height_mm / dielectric_eps_r / copper_thickness_mm are ignored in silence when the board declares a stackup

- Severity: low. Confidence: high
- Tools: analyze_impedance_tool, analyze_length_match_tool
- Nearest known issue: none

dielectric_height_mm 1.5 (117 ohm by the same tool on a board with no stackup) on a board that declares 0.2 mm returns 48.3 ohm, stackup_source 'board', warnings []. Negative and 200 mm values give the same. An agent asking 'what if the core were 1.5 mm' gets the old answer. Giving one of the two arguments is ignored as well. A target of -50 passes too (compared by magnitude).

**Expected.** Override, or a refusal.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/impedance.py:510-535 (_resolve_geometry prefers the stackup)

**Proposed fix.** Explicit arguments win (stackup_source: 'argument'), or are refused with the declared values; validate > 0.

**Better message.** dielectric_height_mm = 1.5 was not used: the board's stackup gives 0.2 mm on F.Cu. Edit the stackup, or pass override_stackup=true.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR impedance
z_ok         {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck       {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_neck_only  {} -> 0.1 mm 86.24 ohm fail not_checked [] warnings [] source board
z_noplane    {} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
z_ok         {'dielectric_height_mm': 1.5, 'dielectric_eps_r': 4.4} -> 0.375 mm 48.3 ohm pass not_checked [] warnings [] source board
design_review impedance row, no plane on the board: pass
```

### AN-18 · analyze_reference_plane_continuity: sample_step_mm 0 or negative never returns

- Severity: medium. Confidence: high
- Tools: analyze_reference_plane_continuity_tool, check_rf_structure_layout_tool
- Nearest known issue: none

0 is clamped to 1e-6 mm: 50 million point-in-polygon samples per 50 mm of track. The call was stopped after 90 s with no answer, twice; the server is busy meanwhile. sample_step_mm NaN answers 'cannot convert float NaN to integer', which does not name the argument.

**Expected.** Refused.

**Where.** packages/silkrein-analysis/src/silkrein/analysis/analysis/pdn_reference_plane.py:230 (max(sample_step_mm, 1e-6))

**Proposed fix.** Refuse sample_step_mm <= 0 or not finite; with AN-10 the step goes away.

**Better message.** sample_step_mm = 0 must be above 0 (default 0.5).

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR step_zero
step 0.0001 500001 samples 0.9 s; step 0 (or negative) becomes 1e-6: 50 million samples, not run
step 2e-05 2500001 samples 4.5 s; step 0 (or negative) becomes 1e-6: 50 million samples, not run
```

### AN-19 · design_review: a spice limit on an operating point never finds a net written in capitals, and the unlock call it prints is one of those

- Severity: low. Confidence: high
- Tools: design_review (spice), spice_simulate
- Nearest known issue: none

For kind op, ngspice's data keys are lower case ('out'), so a limit on 'OUT' (KiCad's spelling, and what unlock suggests) is 'no value for OUT' and the row stays not_assessed for ever; 'out' works. It fails safe. spice_simulate op with probes ['OUTT'] returns ok true, no warning, and data without the probe; tran and ac refuse the same probe, but with 'no wrdata output - likely no probes requested', which names neither the probe nor the nets.

**Expected.** Case-insensitive lookup, as spice_worst_case does; an unknown probe named, with the nets that exist.

**Where.** packages/silkrein/src/silkrein/server/design_review_rows.py _figure (data.get(lim['probe']))

**Proposed fix.** Use the measure lookup of spice_worst_case in both places.

**Better message.** probe 'OUTT' is not a node of the deck; nodes: IN, OUT.

**Repro and output**

```text
python repro.py REPO_ROOT OUT_DIR spice_case
limit on OUT -> not_assessed 1 of 1 limits not assessed: 1 x no value for OUT 
limit on out -> findings None
op, probe OUTT: ok True warnings None data {'in': 5.0, 'out': 2.5, 'v1#branch': -0.00025}
```

## Board and fab checks (BF)

### BF-01 · design_review / export_fab_package: a board that is not its schematic reads as a DRC pass (schematic parity is a KiCad warning, and only errors count)

- Severity: high. Confidence: high
- Tools: design_review, export_fab_package
- Nearest known issue: none (#838 is about severities set to ignore)

KiCad 10 gives net_conflict, missing_footprint, extra_footprint, duplicate_footprints and footprint_symbol_mismatch the default severity `warning`. design_review counts parity items only when severity == 'error' and prints `parity: 0`; export_fab_package's verdict does the same, stays `pass` with strict_drc=True, and adds no warning. Reproduced for: two signals crossed on the whole board, an LED reversed, a part missing, a part added, a wrong value, a wrong footprint, a duplicate reference. A board beside a different design's schematic (57 parity items) and a board with no parts at all (11) also pass. Seen on mcu_blink_swd (all) and buck_5v_2a (two nets crossed, part missing). `verify` does list the items.

**Expected.** design_review's drc row is `findings` with the parity count and the pins; the fab verdict is `fail`; strict_drc refuses.

**Where.** packages/silkrein/src/silkrein/server/design_review.py:107 and packages/silkrein-fab/src/silkrein/fab/fab_drc.py:62,78 (severity == "error" filter); fab_drc.py:83 findings() never mentions parity warnings. The code comment above design_review.py:107 says "the board is not its schematic".

**Proposed fix.** One shared function in silkrein-core that grades schematic_parity by TYPE, not severity: net_conflict, missing_footprint, extra_footprint, duplicate_footprints and footprint_symbol_mismatch are findings; footprint_symbol_field_mismatch stays a warning with a count. Use it in design_review, fab_drc and verify's summary. Alternatively also have project_writer emit these as `error` in rule_severities; that alone does not help boards from outside. Keep the known benign cases out of it (auto-named nets, a net name holding a slash: LIMITATIONS.md).

**Better message.** drc: the board does not match its schematic: 4 pads carry another net (U1.19 board SWCLK, schematic SWDIO; ...). Run sync_board_to_schematic for the list, then re-route or correct the schematic.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT parity
none | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {} | export strict ok True pass parity_count 0 warned False
swap_two_nets | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'net_conflict:warning': 4} | export strict ok True pass parity_count 4 warned False
polarity | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'net_conflict:warning': 2} | export strict ok True pass parity_count 2 warned False
part_missing | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'missing_footprint:warning': 1} | export strict ok True pass parity_count 1 warned False
part_extra | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'extra_footprint:warning': 1} | export strict ok True pass parity_count 1 warned False
value_changed | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'footprint_symbol_mismatch:warning': 1} | export strict ok True pass parity_count 1 warned False
footprint_swapped | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'footprint_symbol_mismatch:warning': 1} | export strict ok True pass parity_count 1 warned False
dup_ref | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify parity {'duplicate_footprints:warning': 1, 'missing_footprint:warning': 1, 'footprint_symbol_mismatch:warning': 2, 'net_conflict:warning': 2} | export strict ok True pass parity_count 6 warned False
```

### BF-02 · fab package checks never look at copper or mask: an empty, truncated, swapped or out-of-date gerber passes diff_gerbers_vs_pcb and design_review

- Severity: high. Confidence: high
- Tools: diff_gerbers_vs_pcb, design_review, inspect_gerbers
- Nearest known issue: #282 / #253 (closed: drill count and positions only)

diff_gerbers_vs_pcb compares the copper layer NAMES, the outline size and the drill hits. Nothing compares what is on a copper, mask, paste or silkscreen layer. With F.Cu holding no object at all, cut in half (no M02 end), exchanged with B.Cu, or with an empty or swapped mask, it answers ok:true and design_review's fab_package row reads `pass`. The same holds for a package exported before the board was re-routed or had two nets exchanged. The result does not say that the content was not compared. (A manifest= argument catches a file changed after export, but not a board changed after export, and design_review does not check the manifest.)

**Expected.** ok:false naming the layer and how far it differs; or at least a `not_compared` list and `partly_assessed` in design_review.

**Where.** packages/silkrein-fab/src/silkrein/fab/gerber_inspect.py:1308 (its five checks; none reads layer objects) and packages/silkrein-fab/src/silkrein/fab/fab_completeness.py:212

**Proposed fix.** Plot the board again to a temporary folder with the same options as the export (refill choice and layer list are in manifest.json) and compare each layer: objects after dropping the date / comment lines, or the union area of copper as copper_balance already does. kicad-cli needs about a second. Cheap floor without a plot: fail a used layer whose gerber draws nothing, and a file with no M02. Also run the manifest hash check from design_review when manifest.json is present, and record the board's SHA-256 in the manifest so a changed board is named at once.

**Better message.** F.Cu: the gerber is not this board's: 0 mm2 of copper in the file, 214 mm2 on the board. Export the package again from the current board.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT package
unchanged | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
board_track_moved | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
board_two_nets_swapped | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
fcu_empty | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
fcu_truncated | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
fcu_bcu_swapped | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
fmask_empty | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
masks_swapped | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
fmask_deleted | design_review fab_package findings | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
drill_deleted | design_review fab_package findings | diff_gerbers_vs_pcb ok False | inspect_gerbers warnings []
```

### BF-03 · verify / design_review / export_fab_package: a .kicad_dru that KiCad cannot parse is dropped whole, and the board passes DRC without its custom rules

- Severity: high. Confidence: high
- Tools: verify, design_review, export_fab_package
- Nearest known issue: none

One misspelt constraint or one missing bracket makes KiCad ignore the entire rules file. kicad-cli prints nothing about it and returns 0. A 3 mm rule that gives 136 errors when written correctly gives 0 when misspelt, and the result still names the file under design_rules.dru as if it had been applied. A build's own rules in the same file (via hole clearance, isolation, length match) go with it. A rule whose condition names a net that is not on the board matches nothing and is also silent.

**Expected.** DRC refused or marked untrustworthy: rules file not applied.

**Where.** KiCad's behaviour; packages/silkrein-core/src/silkrein/core/drc.py:132 reports the path of the rules file without ever checking that it loads

**Proposed fix.** In run_drc, when a .kicad_dru exists, check that it loads: parse it with our own s-expression reader and check constraint names against KiCad 10's list, or put a canary rule first in a staged copy: `(rule "silkrein_canary" (constraint track_width (min 1000mm)))` fires on every track when the file loads and not at all when KiCad drops it (tested). Refuse with error `rules_file_not_loaded`. Separately warn for each A.NetName / A.NetClass literal in a condition that matches nothing on the board.

**Better message.** mcu_blink.kicad_dru was NOT applied: KiCad rejects it at line 5 (unknown constraint 'clearence'; did you mean 'clearance'?). No custom rule was checked, so this DRC result proves nothing about them.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT dru
good | design_review drc {'status': 'findings', 'errors': 136, 'unconnected': 0, 'parity': 0} | verify violations 136 rules file reported True | export strict fail
typo_constraint | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify violations 0 rules file reported True | export strict pass
missing_paren | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify violations 0 rules file reported True | export strict pass
net_not_on_board | design_review drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | verify violations 0 rules file reported True | export strict pass
(tested way to detect it: a canary rule `(rule "silkrein_canary" (constraint track_width (min 1000mm)))` put first in a staged copy fires for `good` and `net_not_on_board`, and not for the two broken files)
```

### BF-04 · export_fab_package(refill_zones=False): DRC runs on a refilled board while the gerbers ship the stored fill, so a missing ground plane gets verdict pass

- Severity: high. Confidence: high
- Tools: export_fab_package
- Nearest known issue: #248 (closed, same mistake in the IPC tools)

With refill_zones=False the gerbers carry the fill stored in the file, but the bundle's DRC always refills in memory. On a board whose zone has no stored fill, the B.Cu gerber has no pour at all and six GND connections are open, yet the package says verdict pass, 0 unconnected, no warning, also with strict_drc=True. The README in the bundle prints PASS. `verify` on the same file reports 6 unconnected.

**Expected.** The DRC grades the copper that is plotted: verdict fail, 6 unconnected.

**Where.** packages/silkrein-fab/src/silkrein/fab/fab_drc.py:116 (refill_zones=True is hard-coded; export_fab_package does not pass its own refill_zones on)

**Proposed fix.** Pass refill_zones through board_drc_record to run_drc, and make `command` say which was run. Also warn when a zone has no stored fill and refill_zones=False.

**Better message.** DRC of the stored fill: 6 unconnected items on GND. Zone GND on B.Cu has no stored fill and refill_zones=False plots it as empty. Export with refill_zones=True, or fill the zones and save first.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT stored_fill
none | export ok True pass unconnected 0 | B.Cu regions in gerber 1 | verify unconnected 0
zone_unfilled | export ok True pass unconnected 0 | B.Cu regions in gerber 0 | verify unconnected 6
```

### BF-05 · validate_against_fab: stencil_review, check_fiducials and check_test_coverage are silently dropped when no spec with a board block is given

- Severity: high. Confidence: high
- Tools: validate_against_fab
- Nearest known issue: #254 (closed; same tool, nothing checked)

The documented way to grade a board file on its own (routed_pcb + fab_profile) ignores the three opt-in reviews and test_method. The answer is ok:true with no `stencil` or `test_coverage` key and no warning. The same call with a minimal board block returns two violations. Even test_method='nonsense' is accepted on the file-only path.

**Expected.** The reviews run (they read only the board file), or the call is refused.

**Where.** packages/silkrein/src/silkrein/server/tools/fab.py:334,337 (returns _validate_board_file(routed_pcb, fab_profile) without the flags) and :98

**Proposed fix.** Pass the flags to _validate_board_file and apply _apply_assembly_reviews and the fiducial check there. Until then list them in not_checked and set ok to false.

**Better message.** stencil_review was asked for but not run: ... (only if it cannot be run)

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT fab_flags
no_spec | ok True keys [] violations [] warnings 0
no_board_block | ok True keys [] violations [] warnings 0
with_board | ok False keys ['stencil'] violations ['fiducials', 'test_method'] warnings 0
```

### BF-06 · design_review fab_package: BOM and pick-and-place are compared with each other only, so a part missing from both, a changed value or a wrong quantity passes

- Severity: high. Confidence: high
- Tools: design_review
- Nearest known issue: #468 (closed; asked only that the two files agree)

pnp_vs_bom compares the two files in the package, and pnp_vs_board looks up only the rows that are in the file. Nothing asks whether every part on the board has a row, and no value, quantity or vendor BOM is read. All of these read `pass`: R1 deleted from the BOMs and the placement files; an SMD part added to the board after the export; R1 changed from 270 to 2.7k in schematic and board after the export; a quantity of 1 for two references; R1 deleted from bom.jlcpcb.csv only (the file that is uploaded).

**Expected.** A finding for each: board parts with no placement row, BOM values that are not the schematic's, vendor BOM and raw BOM disagree.

**Where.** packages/silkrein-fab/src/silkrein/fab/fab_completeness.py:176 (package files only) and packages/silkrein-fab/src/silkrein/fab/fab_placement.py:131 (iterates the file's rows, not the board's footprints)

**Proposed fix.** Export the raw BOM of the current schematic to a temporary file and compare reference, value, footprint, DNP and count; check each vendor BOM's references against it; in placement_checks add `on_board_not_in_file` for footprints without DNP / exclude_from_pos_files.

**Better message.** the package is older than the design: R1 is 2.7k in the schematic and 270 in bom.csv; C99 is on the board and in no placement file. Export the package again.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT package
unchanged | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
board_value_changed | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
board_smd_part_added | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
r1_not_in_bom_or_pnp | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
r1_not_in_jlc_bom | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
bom_qty_wrong | design_review fab_package pass | diff_gerbers_vs_pcb ok True | inspect_gerbers warnings []
```

### BF-07 · audit_assembly_marks: a pin 1 or cathode mark at the wrong end of the part passes

- Severity: high. Confidence: high that it is missed; the pad rule needs calibration
- Tools: audit_assembly_marks, design_review
- Nearest known issue: none

The check only asks whether the silkscreen is changed by a 180 degree turn. A TSSOP-20 whose pin 1 mark is drawn at the opposite corner, and an LED whose cathode bar is drawn at the anode, both count as marked. On the MCU board the planted defect even clears the only finding, so design_review's orientation_marks row changes from `findings` to `pass`. That mark makes an assembler fit the part backwards.

**Expected.** A finding such as `mark_at_wrong_end`, or a statement that the position of the mark is not checked.

**Where.** packages/silkrein-layout/src/silkrein/layout/authoring/pcb/orientation_silk.py:187-203 (asymmetry only; pad 1 / K position is never compared)

**Proposed fix.** Compare the centroid of the asymmetric points with the position of pad 1 (IC, connector) or the cathode / minus pad (diode, LED; by pin name when known, else pad 1 of KiCad's diode footprints), in footprint coordinates. Report `mark_at_wrong_end` when the mark is clearly nearer the opposite end, `mark_position_unclear` when it is neither. Try it on the stock KiCad libraries first to set the margin. For polarised capacitors the mark may be at + or -, so report the side rather than judge it.

**Better message.** U1: the orientation mark is at pin 11's corner, 7.9 mm from pin 1. As drawn, the part will be fitted turned by 180 degrees. Fix the footprint's silkscreen.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT marks
U1 as built | findings [('U1', 'obscured')] | design_review findings
U1 silk mark turned to the wrong end | findings [] | design_review pass
D1 as built | findings [('U1', 'obscured')] | design_review findings
D1 silk mark turned to the wrong end | findings [('U1', 'obscured')] | design_review findings
```

### BF-08 · check_enclosure_fit: a misspelt key, a negative standoff, NaN or an unknown reference gives fits: true, all_verified: true

- Severity: medium. Confidence: high
- Tools: check_enclosure_fit
- Nearest known issue: #684 (closed; the same gap for circuit specs)

A board that does not fit a 5 mm cavity (11 errors) `fits` when the standoff is -10 mm or NaN, or when the cavity height is NaN. `top_clearance` instead of `top_clearance_mm` drops the limit (11 errors become 0). A height_overrides entry for a reference that is not on the board is ignored (1 error becomes 0). No warnings in any case. A board with no parts also returns all_verified: true.

**Expected.** Refused with the field name, as wrong `wall` and `zones` keys already are.

**Where.** packages/silkrein-core/src/silkrein/core/enclosure_spec.py:112 (`v <= 0` is false for NaN), :199 (no sign or finite check, unknown keys not refused); packages/silkrein-fab/src/silkrein/fab/enclosure.py:315 (override references not checked)

**Proposed fix.** Refuse unknown keys at the top level and in zones / keepouts / port_windows with a close-match hint; require finite numbers, standoff >= 0 and clearances >= 0; refuse height_overrides references that are not on the board; all_verified false when part_count is 0.

**Better message.** enclosure: unknown key 'top_clearance'; did you mean 'top_clearance_mm'?

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT enclosure
5 mm cavity | fits False all_verified False errors 11 warnings [] 
standoff -10 | fits True all_verified True errors 0 warnings [] 
standoff NaN | fits True all_verified True errors 0 warnings [] 
cavity Z NaN | fits True all_verified True errors 0 warnings [] 
16 mm, top_clearance_mm 20 | fits False all_verified False errors 11 warnings [] 
16 mm, top_clearance 20 (typo) | fits True all_verified True errors 0 warnings [] 
16 mm, U1 is 30 mm tall | fits False all_verified False errors 1 warnings [] 
16 mm, override for U9 (typo) | fits True all_verified True errors 0 warnings []
```

### BF-09 · design_review: a drc row with no schematic to compare says parity: 0 and pass

- Severity: medium. Confidence: high
- Tools: design_review
- Nearest known issue: #194 / SR-2296 (closed; done for verify and the fab DRC only)

With the .kicad_sch missing, KiCad cannot check parity. The LED on this board is reversed, and the drc row reads pass with `parity: 0`; nothing in the row says that parity did not run. verify and the fab DRC already carry parity_skipped / parity_checked.

**Expected.** partly_assessed, reason: no schematic, so the board was not compared with one.

**Where.** packages/silkrein/src/silkrein/server/design_review.py:88-113 (res.parity_skipped is not read, and the missing schematic is not considered)

**Proposed fix.** When there is no schematic or parity_skipped is set, return parity: null and status partly_assessed with the reason. Fix together with BF-01.

**Better message.** drc: no error in the copper rules; the board was NOT compared with a schematic (none found beside it). Put mcu_blink.kicad_sch there and run again.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT no_schematic
design_review drc {'status': 'pass', 'findings': 0, 'errors': 0, 'unconnected': 0, 'parity': 0, 'tool': 'verify'}
```

### BF-10 · no check reports component pads with no solder mask opening, and a missing paste opening is only seen by an opt-in review

- Severity: medium. Confidence: high; edge connectors and net ties need the exemption
- Tools: design_review, check_placement, validate_against_fab, export_fab_package
- Nearest known issue: #105, #468 (closed; the paste layer as a whole)

All 20 pads of the MCU without F.Mask are covered by solder mask and cannot be soldered. DRC, design_review (with a fab profile and with the fab package), check_placement, validate_against_fab(stencil_review=True) and export_fab_package(strict_drc=True) report nothing. The same with F.Paste removed: only stencil_review with a spec finds it (paste_layer_missing), and design_review has no row for it and does not list that it was not checked.

**Expected.** An error for a netted SMD or through-hole component pad with copper and no mask layer; a design_review row for paste.

**Where.** no such check exists; KiCad 10.0.9 DRC does not report it. packages/silkrein-analysis/src/silkrein/analysis/analysis/stencil.py:665 has the paste check, not wired into design_review

**Proposed fix.** Add `pad_without_mask_opening` beside the paste check in stencil.py (error on an outer-layer pad with a pin number and no matching *.Mask, unless another pad or mask graphic opens it) and give design_review a `solder_openings` row that runs both.

**Better message.** U1: 20 of 20 pads on F.Cu have no F.Mask opening. Solder mask will cover them and the part cannot be soldered. Add F.Mask to the pads' layers.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT mask
none | design_review findings ['orientation_marks', 'reference_plane_crossings'] | fab_package pass | placement True | stencil [] | export True []
mask_missing | design_review findings ['orientation_marks', 'reference_plane_crossings'] | fab_package pass | placement True | stencil [] | export True []
paste_missing | design_review findings ['orientation_marks', 'reference_plane_crossings'] | fab_package pass | placement True | stencil [('paste_layer_missing', 'U1')] | export True []
```

### BF-11 · panelize_board: unknown keys in `panel` are ignored and fractional rows / cols are cut down, with no warning

- Severity: medium. Confidence: high
- Tools: panelize_board, export_fab_package
- Nearest known issue: #684 (closed; the same gap for circuit specs)

{rail_width_mm: 8, breaks: 'v_score'} gives a panel with 3 mm rails and mouse bites, ok:true, warnings []. rows 1.9 x cols 2.9 gives 1 x 2. rail_mm NaN fails with `IndexError: list index out of range`. export_fab_package(panel=...) takes the same path into the ordered panel.

**Expected.** Refused by key name; rows and cols must be whole numbers; NaN refused by field.

**Where.** packages/silkrein-fab/src/silkrein/fab/authoring/panelize.py:304 (int()), :190 (_positive lets NaN through), parse_panel_spec has no unknown-key check

**Proposed fix.** Refuse unknown keys with a close match, require integral rows / cols, require finite numbers in _positive.

**Better message.** panel: unknown key 'rail_width_mm'; did you mean 'rail_mm'? Known keys: rows, cols, rail_mm, ...

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT panel
{'rows': 2, 'cols': 2, 'rail_mm': 8, 'break_method': 'v_score'} | ok True {'rows': 2, 'cols': 2, 'rail_mm': 8.0, 'break_method': 'v_score'} warnings [] 
{'rows': 2, 'cols': 2, 'rail_width_mm': 8, 'breaks': 'v_score'} | ok True {'rows': 2, 'cols': 2, 'rail_mm': 3.0, 'break_method': 'mouse_bites'} warnings [] 
{'rows': 1.9, 'cols': 2.9} | ok True {'rows': 1, 'cols': 2, 'rail_mm': 3.0, 'break_method': 'mouse_bites'} warnings [] 
{'rows': 2, 'cols': 2, 'rail_mm': nan} | ok False {'rows': None, 'cols': None, 'rail_mm': None, 'break_method': None} warnings None list index out of range
```

### BF-12 · design_review: the result never names the board it graded, and a second .kicad_pcb in the folder is not mentioned

- Severity: medium. Confidence: high
- Tools: design_review
- Nearest known issue: #161 / #194 (closed; finding the schematic of a routed board)

With mcu_blink.kicad_pcb and mcu_blink.routed.kicad_pcb (the name autoroute writes) in one folder and one .kicad_pro, a folder path grades the first. The routed one has an open net. The answer is `drc: pass`, and no field holds the file name, so an agent cannot see which board the pass is for. Two .kicad_pro files are refused by name; two boards are not.

**Expected.** `reviewed: {sch, pcb}` in every result, and other boards in the folder listed.

**Where.** packages/silkrein/src/silkrein/server/review_entry.py:38 (project_file stops at the one .kicad_pro) and packages/silkrein/src/silkrein/server/design_review.py run() (no file names in the output)

**Proposed fix.** Add `reviewed` with the schematic and board file names and their SHA-256 (short), and `other_boards` when the folder has more. The hash also lets a later step see that the board has changed since the review.

**Better message.** reviewed mcu_blink.kicad_pcb; NOT reviewed: mcu_blink.routed.kicad_pcb (newer). Pass its path to review it.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT two_boards
folder | drc {'status': 'pass', 'errors': 0, 'unconnected': 0, 'parity': 0} | any file name in the result: False
file | drc {'status': 'not_assessed', 'errors': None, 'unconnected': None, 'parity': None} | any file name in the result: False
```

### BF-13 · dft_coverage, validate_against_fab, export_fab_package: a board with no parts, nets or tracks passes

- Severity: medium. Confidence: high; how likely it is in use is debatable
- Tools: dft_coverage, validate_against_fab, export_fab_package, design_review
- Nearest known issue: #254, #258 (closed; same pattern, other tools)

All footprints, tracks and zones removed: design_review reads pass for drc, fab_profile and test_access (its placement row fails correctly), dft_coverage is ok:true over 0 nets, and export_fab_package(strict_drc=True) ships a bundle with verdict pass and no warning.

**Expected.** not_assessed / ok:false with "0 nets, nothing to check", as check_placement and report_board_craft already do.

**Where.** each tool returns ok when its list of findings is empty; packages/silkrein/src/silkrein/server/design_review.py _dft does not look at counts.nets

**Proposed fix.** Treat zero judged items as not_assessed in design_review's rows (test_access, fab_profile) and as ok:false + error nothing_checked in the two tools; a fab export of a board with no footprint should warn. BF-01 catches the export case when a schematic is present.

**Better message.** dft_coverage: mcu_blink.kicad_pcb has 0 nets with pads: nothing was checked.

**Repro and output**

```text
python3 -W ignore repro.py $SR $REPO $OUT empty_board
design_review {'drc': 'pass', 'fab_profile': 'pass', 'test_access': 'pass', 'placement': 'failed'} | export strict True pass [] | enclosure True True | dft ok True 0
```

### BF-14 · component_heights, diff_boards: an empty or truncated .kicad_pcb gives `AssertionError` with an empty reason

- Severity: low. Confidence: high
- Tools: component_heights, diff_boards
- Nearest known issue: none

A zero-byte board returns {"ok": false, "error_type": "internal", "error": "AssertionError", "reason": ""}; a truncated one "Not enough closing brackets..." as an internal error, with no file name. diff_boards does not say which of its two files is bad. An agent reads `internal` as a tool bug.

**Expected.** error_type input, the file named, what to do.

**Where.** silkrein.core.sexpr.load raises the parser's own exceptions; not traced further

**Proposed fix.** Wrap the load in sexpr.load: raise one BoardUnreadable(ValueError) with the path, size and the parser's message.

**Better message.** zero.kicad_pcb is empty (0 bytes): it is not a KiCad board. Restore it from the last build or the .bak file.

**Repro and output**

```text
cp $REPO/evals/fixtures/planted_defects/mcu_blink_swd/project/mcu_blink.kicad_pcb a.kicad_pcb; : > zero.kicad_pcb
sr component_heights pcb=zero.kicad_pcb
  {ok: false, error_type: internal, error: AssertionError, reason: ""}
sr diff_boards pcb_a=zero.kicad_pcb pcb_b=zero.kicad_pcb
  the same
head -c 60000 a.kicad_pcb > cut.kicad_pcb; sr diff_boards pcb_a=a.kicad_pcb pcb_b=cut.kicad_pcb
  {error_type: internal, error: ExpectClosingBracket, reason: Not enough closing brackets. ...}
```
