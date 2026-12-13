# daq_node / E_sonnet notes
Final (routed by autoroute best -> krt chosen): ERC 1 error (R33 pin 2 not connected) + 18 label_multiple_wires + 1 isolated_pin_label warnings.
DRC (--schematic-parity --refill-zones): 856 violations, all errors except warnings: annular_width 145, via_diameter 145, track_width 199, clearance 226, hole_clearance 44, hole_to_hole 14, drill_out_of_range 15, courtyards_overlap 7; unconnected 3; parity 3 net_conflict warnings (ADC1/ADC2).
netlist_partition ok=False: ADC1, ADC2 split in the schematic (R33.2 unwired).
Layout expression: single sheet (multi-unit U6 forbids hierarchy, SR-229); 57 draw entries (place chains for MCU/power/AFE leaders, chain poses for reset/USB/buck); 89 fixed board positions in daq_node.constraints.json (110x95 mm, J3/J4 on left/right edges, J1 on top edge).
Tool did not do what layout said: hierarchy refused; recognizers (qspi_flash, opamp_noninverting) declined places without override; two chains declined on collisions; per-channel AFE small-part placements caused net MERGES (strict_net_merge refused builds 2 and 3, ~40 min each), so v4 left AFE small parts to the placer, which scattered ~15 of them and drew long diagonal wires; 7 locked courtyard overlaps in my PCB table; krt arm won 'best' with 608 DRC errors (via/track width below fab floor) vs freerouting 56 errors / 38 unrouted.
Time: ~2h50m wall, of which ~2h in four 18-40 min sch_gd builds.
Honest assessment: the mechanics layer is slow and fragile to dense hand placement; result is not fab-clean.
