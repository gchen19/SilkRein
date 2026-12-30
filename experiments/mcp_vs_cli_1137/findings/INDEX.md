# Findings and their issues

Every check said STILL THERE and every control said fixed on 5d52647f, 12026f0f and 79e233e6. A trial repair in a private copy of the
code turned every check green; the trials are described in the issues and are not finished changes. Seconds are for one check
with four others beside it.

| issue | check | seconds | what |
|---|---|---|---|
| #162 | `default-placer-long-connections` | 12 | placer: the default board placer's connections are about twice as long (comment on the open issue) |
| #1150 | `edge-terminal-faces-inward` | 7 | placement: a screw terminal on the left or top edge is turned with its wire openings into the board, with no warning |
| #1151 | `edge-connector-behind-its-pcb-edge-line` | 6 | placement: an edge connector is held behind the 'PCB Edge' line its footprint draws: HDMI by 2.3 mm, a USB-A plug by 16 mm |
| #1152 | `module-courtyard-read-as-rectangle` | 14 | placement: a radio module's T-shaped courtyard is read as one rectangle, so clear poses beside it are refused as overlapping |
| #1153 | `board-references-on-pads-and-outlines` | 11 | board build: references stay where the library drew them, on the neighbour's pads and outlines, even when there is room |
| #1154 | `silk-on-pads-check-switched-off` | 9 | verify: a reference printed on a pad is not reported, because every built project switches KiCad's check for it off |
| #1155 | `pin-labels-off-board-and-under-body` | 4 | pin labels: they run off the board and lie on the part's own outline or under its body, even when there is room beside it |
| #1156 | `compose-names-outside-block` | 18 | compose_sheets and build_project refuse a block or sheet when `decouples` or `diff_pair_with` names something on another one |
| #1157 | `compose-declared-pair-refused` | 12 | compose_sheets refuses a declared differential pair that runs through an ESD array and calls it a contradiction |
| #1158 | `compose-driver-outputs-as-supplies` | 19 | rule layout: the outputs of a motor driver are drawn as supply symbols and listed as supplies (compose_sheets, build_project) |
| #1159 | `compose-power-map-wrong-source` | 12 | compose_sheets: the power map names a load connector as the source of a supply behind a diode or a fuse |
| #1160 | `compose-double-capacitor-notes` | 6 | compose_sheets: a capacitor with `decouples` can get the same note twice, or a 'closest to' note that names an undeclared pin |
| #1161 | `sync-net-classes-lost` | 21 | board sync: a renamed net loses its net class and its pair rules |
| #1162 | `rebuild-own-steps-read-as-edits` | 26 | rebuild: SilkRein's own compose and sync steps count as edits by hand and leave a .bak pair each time |
| #1163 | `board-holes-parity-noise` | 10 | mounting holes and fiducials: each one from the board block is a schematic parity warning |
| #1164 | `composed-pages-called-lethal` | 16 | verify / score_schematic: wires that end on sheet pins are called loose (HARD), and plain crossings on composed pages LETHAL |
| #1165 | `score-supply-name-under-label` | 5 | score_schematic: a net label printed over the name of a supply symbol is not reported |
| #1166 | `wire-names-struck-through` | 15 | build_project: the lever wire_net_names writes net names along their own wire, so the wire strikes them through |
| #1167 | `refine-region-turns-power-symbols` | 4 | refine_region turns ground and supply symbols that have no finding, and leaves the supply name behind on its side |
| #1168 | `mirror-symbol-spoils-drawing` | 12 | mirror_symbol / move_symbol: the new wire may run along the part or through a supply arrow, its value may land on a neighbour |
| #1169 | `recipe-puts-parts-off-board` | 5 | placer: `use_library_recipes` puts a buck's inductor and output capacitors off a board that is legal without the recipe |
| #1170 | `connectors-piled-on-full-edge` | 8 | placer: `edge_connector` parts with no edge given are stacked on a full left edge, and the answer only says to enlarge the board |
| #1171 | `paper-budget-splits-small-sheet` | 28 | auto_split: naming subsystems cuts a 17-part design into 4 pages or warns of overflow, though the rule layout fits it on one A4 |
| #1172 | `rule-layout-request-dropped` | 14 | build_project: sheet_layout='rule' is dropped without a warning when the spec has a clusters or draw block, a pose or a net style |
| #1173 | `default-sheet-opens-a-net` | 11 | sch_gd: trunk_destrike (wires into labels) cuts an op-amp unit's pin off its net, and the build then refuses its own sheet |
| #1174 | `refusal-reason-lost` | 6 | build_project: a refused multi-sheet build answers "AttributeError" instead of the reason |
| #1175 | `dual-opamp-output-open` | 10 | build_project: the output of a dual op-amp follower is left open when another sheet uses it, so the build is refused |
| #1176 | `dual-opamp-decouples` | 7 | build_project: `decouples` on a dual op-amp refuses the build however the part is listed, though the build itself asks for it |
| #1177 | `testpoint-bom-flag` | 10 | build_project: a solder jumper is written as a part to buy, and jumpers and bare test pads fail KiCad's parity check |
| #1178 | `module-antenna-not-at-board-edge` | 10 | placement: a radio module on an edge keeps its antenna keep-out on the board, so the antenna end stops 6 to 16 mm inside |
| #1179 | `round-courtyard-not-judged` | 13 | build: compare round courtyards of fixed parts instead of reporting 'legality not established' (check_placement already can) |
| #1180 | `render-pcb-values-over-silkscreen` | 16 | render_pcb: the F.Fab values are drawn over the silkscreen references, with no way to leave them out |
| #1181 | `padless-footprint-refused` | 2 | spec: KiCad's plain mounting hole is refused as a part, so a hole cannot be in schematic and board together |
| #1182 | `composed-board-needs-sync` | 11 | composed sheets: the board does not take their net names, so the documented hand-over is four calls |
| #1183 | `floorplan-search-stops-early` | 26 | floorplan placer: one search from one start ends far from the best layout its own cost knows |
| #1183 | `repeated-channels-not-alike` | 6 | floorplan placer: equal channels are not laid out alike, and the board's connections come out 1.65 times as long |
| #1184 | `default-large-sheet-not-composed` | 46 | build_project: a flat design of over 30 parts is drawn with many parts no wire joins; compose_sheets draws it as wired blocks |
| #1185 | `spec-format-unreachable` | 2 | server: a client cannot learn how to write a spec: the placement block and many keys are explained only in repo files |
