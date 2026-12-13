# daq_node, arm E (agent layout, MCP mechanics), claude-sonnet-5-5

Final counts: ERC 0 violations; DRC 23 (22 silk_overlap warnings + 1 track_dangling); unconnected 1 (RUN pad U1.26, a 0.75 mm stub short of the pad); schematic parity 0. Routing: Freerouting via route_serial (best), 1128 s wall, 1 net left open.

Layout expression
- Schematic: single sheet (multi-unit U6 is refused on hierarchical builds, SR-229). 82 `draw` entries, all `override: true`: 71 `place` entries (every part except U1 placed relative to a neighbour, with `align` pin pairs for QSPI flash, crystal, RUN switch, J3 and the I2C pull-ups) plus chains for R4/R5 (series+label), L1/C24/C25 and the per-channel analog input/output chains. Blocks: decap row above U1, flash/USB/crystal/SWD left, J3/J4 right, buck+LDO above, 4-channel analog far right. Source: layout.py.
- Board: 110x80 mm, 89 locked `fixed` entries (daq_node.constraints.json, from board.py), place_board=True, generate_pours=True. Unrouted board kept as daq_node_unrouted.kicad_pcb.
Where tools did not follow
- First build: 22/82 entries declined because recognizers had already posed the parts (needed override:true everywhere); two `align` pins declined (align must pair the relative_to part). Those units scattered across the sheet (render in trial/). Fixed on rebuild; second build: 82/82 posed, 0 drift, 0 anomalies.
- Residual schematic defects: build reports 20 wire_through_body/wire_on_body items (mostly MCP6004 feedback wiring), J1/U4 region and U2 pin labels cluttered, analog block very far from the MCU (79 stretched nets, labels). Y1 mirror/rotation outcome not ideal. I did not iterate further on the schematic.
- Chains on rails (L1 chain, input chains) left runs undrawn; the router did the rest.
Time/cost: ~3 h wall. Schematic builds are the cost: 59 min (no-override trial), 12 min (final); box load ~150. A no-draw baseline was killed after ~38 min. Board-only builds (schematic=False) take 2 s, so the PCB was iterated freely.
Assessment: placement-by-name works and ERC/netlist stay exact, but each schematic iteration is slow and declines are silent until the result JSON is read, so I got two real schematic iterations. Board side is much more controllable (exact, instant, legal-check warnings). Final board routes to 1 open net but the placement is only moderately tight.
Files: daq_node.kicad_pro/.kicad_sch/.kicad_pcb(routed), erc.json, drc.json, sch.png, pcb_routed.png, trial/sch.png (first build), tb/ (board iterations).
