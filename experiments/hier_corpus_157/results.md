## Hierarchical projects

| project | split | kicad-cli | sheets (files, depth) | parts | spec: netlist exact? | symbols missing / conflicting | extractor ok? | extractor: netlist exact? | extractor parts | extractor nets identical | extractor shorts / opens / pins missing | board build accepts? |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| cm5_minima | test | 10.0.0 | 8 (8, 1) | 89 | yes | 0 / 0 | yes | NO | 89/89 (0 dup refs) | 20/96 | 13 / 72 / 36 | NO: FootprintResolutionError: could not resolve library footprint 'CM5IO:C_0402_1005Metric'. Tried: <dir>/C_0402_1005Metric.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact  |
| complex_hierarchy | dev | 10.0.0 | 3 (2, 1) | 68 | yes | 0 / 0 | yes | NO | 39/68 (29 dup refs) | 16/50 | 10 / 8 / 69 | yes (2.3 s) |
| jetson-agx-thor-baseboard | test | 10.0.9 | 15 (15, 1) | 1123 | yes | 0 / 0 | yes | NO | 1123/1123 (3 dup refs) | 604/893 | 150 / 231 / 66 | NO: FootprintResolutionError: could not resolve library footprint 'antmicro-footprints:Spacer_Drill3.7mm_H6.5mm_9774065151R' for parts[0] (H1), parts[1] (H2), parts[2] (H3), parts[3] (H4), parts[4] (H11), |
| kit-dev-coldfire-xilinx_5213 | dev | 10.0.0 | 3 (3, 1) | 160 | yes | 0 / 0 | yes | NO | 160/160 (2 dup refs) | 115/209 | 56 / 86 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'kit-dev-coldfire:SW_PUSH_SMALL'. Tried: <dir>/SW_PUSH_SMALL.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exa |
| multichannel | dev | 10.0.0 | 5 (2, 1) | 114 | yes | 0 / 0 | yes | NO | 36/114 (27 dup refs) | 13/79 | 9 / 1 / 194 | NO: FootprintResolutionError: could not resolve library footprint 'Capacitors THD:CAPPRB254-500X840'. Tried: <dir>/Capacitors THD.pretty/CAPPRB254-500X840.kicad_mod Check the Lib:Footprint id (KiCad's foo |
| openair-max | test | 10.0.0 | 3 (3, 1) | 204 | yes | 0 / 0 | yes | NO | 204/204 (0 dup refs) | 105/120 | 6 / 13 / 2 | NO: FootprintResolutionError: could not resolve library footprint 'easyeda2kicad:C0402'. Tried: <dir>/C0402.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact library + name), |
| pic_programmer | dev | 10.0.0 | 2 (2, 1) | 63 | yes | 0 / 0 | yes | NO | 63/63 (1 dup refs) | 21/34 | 6 / 7 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'MountingHole:MountingHole_4.3mm_M4'. Tried: <dir>/MountingHole_4.3mm_M4.kicad_mod (parsed but has no numbered pads) Check the Lib:Footpri |
| royalblue54L_feather | test | 10.0.9 | 5 (5, 1) | 71 | yes | 0 / 0 | yes | NO | 71/71 (0 dup refs) | 62/68 | 0 / 6 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'LordsBoards-Symbol:LordsBoardsLogo_Small_Silk' for parts[4] (LOGO1). Tried: <dir>/LordsBoardsLogo_Small_Silk.kicad_mod could not resolve  |
| tiny_tapeout | test | 10.0.0 | 2 (2, 1) | 150 | yes | 0 / 0 | yes | NO | 150/150 (2 dup refs) | 53/108 | 17 / 55 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'Fiducial:Fiducial_1mm_Mask2mm'. Tried: <dir>/Fiducial_1mm_Mask2mm.kicad_mod (parsed but has no numbered pads) Check the Lib:Footprint id  |
| video | test | 10.0.0 | 8 (8, 1) | 189 | yes | 0 / 0 | yes | NO | 189/189 (0 dup refs) | 108/371 | 5 / 263 / 0 | NO: FootprintResolutionError: could not resolve library footprint 'Connector_Dsub:DSUB-9_Female_Horizontal_P2.77x2.84mm_EdgePinOffset14.56mm_Housed_MountingHolesOffset15.98mm'. Tried: <dir>/DSUB-9_Female_ |
| vme-wren | test | 10.0.0 | 73 (36, 3) | 1507 | yes | 0 / 3 | yes | NO | 444/1507 (31 dup refs) | 75/1307 | 9 / 110 / 4636 | NO: FootprintResolutionError: could not resolve library footprint 'Pads:MTG270_500'. Tried: <dir>/MTG270_500.kicad_mod Check the Lib:Footprint id (KiCad's footprint chooser shows the exact library + name) |

## Flat or unreadable projects (measured, no spec written)

| project | split | kicad-cli | sheets (files, depth) | parts | spec: netlist exact? | symbols missing / conflicting | extractor ok? | extractor: netlist exact? | extractor parts | extractor nets identical | extractor shorts / opens / pins missing | board build accepts? |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| ecc83/ecc83-pp | — | 10.0.0 | 1 (1, 0) | 15 | yes | 0 / 0 | yes | NO | 15/15 (1 dup refs) | 2/9 | 2 / 2 / 0 | not run |
| ecc83/ecc83-pp_v2 | — | 10.0.0 | 1 (1, 0) | 15 | yes | 0 / 0 | yes | NO | 15/15 (1 dup refs) | 1/9 | 2 / 4 / 0 | not run |
| interf_u | — | 10.0.0 | 1 (1, 0) | 24 | yes | 0 / 0 | yes | NO | 24/24 (0 dup refs) | 15/110 | 9 / 95 / 0 | not run |
| microwave | — | — | — | — | — | — | NO: no root .kicad_sch beside the .kicad_pro | — | — | — | — | — |
| sonde xilinx | — | 10.0.0 | 1 (1, 0) | 25 | yes | 0 / 0 | yes | NO | 25/25 (2 dup refs) | 1/26 | 9 / 21 / 11 | not run |
| stickhub (no spec written: licence) | — | 10.0.0 | 1 (1, 0) | 94 | yes | 0 / 0 | yes | NO | 94/94 (0 dup refs) | 26/45 | 19 / 19 / 0 | not run |
