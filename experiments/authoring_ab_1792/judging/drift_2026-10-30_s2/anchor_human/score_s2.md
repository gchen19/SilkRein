| category | id | fixture | vs | human | opus | | human's reason |
|---|---|---|---|---|---|---|---|
| agreed_now | d03 | por_rc | m1 | **m1** | now | flip | C1 label placement is close and therefore better |
| agreed_now | d07 | opamp_integrator | m1 | **now** | now | agree | V- label is not overlapped at all |
| agreed_now | d14 | mcu_quad_decoupling | m1 | **TIE** | now | tie-move | similar motif structure, though it is to say that the R2 placement for BOOT0 and wiring for that is awkwardly placed for both. |
| agreed_now | d15 | t_filter | m1 | **m1** | m1 | agree | both are extremely awful, but the right has the 10nF closer to the capacitor. The labels and values should be closer to the component. |
| agreed_old | d02 | series_vref | r6 | **TIE** | r6 | tie-move | barely any different visually |
| agreed_old | d05 | bus_with_third_consumer | r6 | **now** | TIE | tie-move | labels are placed a bit better, VCC label is away from U1 component. However, R4 label and value for both are terrible. |
| agreed_old | d06 | flasher_astable | r6 | **r6** | r6 | agree | label placement relatively the same - but VCC label is not overlapping |
| agreed_old | d11 | vdda_0r_filter | m1 | **TIE** | now | tie-move | +3V3 label on left or top does not matter so long as there is no body overlap |
| control | d13 | indicator_not_anchored | m1 | **TIE** | TIE | agree | both are equally awful because DOUT, and the +3V3 labels overlap. And the LED motif is not being used. |
| control | d19 | usb_front_end_micro | m1 | **TIE** | TIE | agree | both are bad, USB_DP_CONN and USB_DM_CONN labels should not be used but a direct wire for both. |
| opus_tie | d01 | lm2662 | r6 | **TIE** | TIE | agree | both are equally bad - wires to C3 overlay the capacitor, VIN label has a wire cross. and ground connection power flag is awkwardly placed |
| opus_tie | d04 | tps25810 | m1 | **TIE** | TIE | agree | C1 and C2 wiring is awful on both images, and the placement of R2 also is awkwardly placed for both. |
| opus_tie | d12 | adp5052 | r6 | **TIE** | TIE | agree | both are equally awful because they use too many netlabels and don't use wires to express intent. There are too many overlaps. |
| opus_unstable | d08 | mosfet_gate_drive | r6 | **TIE** | TIE | agree | both have similar problems - GPIO label is too close to the wire. +12V label is not being overlapped, so on top or on the side should be the same. |
| opus_unstable | d09 | lmr33630 | r6 | **TIE** | now | tie-move | both are awful. C2 and C1 overlapping too many bodies is a problem, and usage of net labels instead of wires complicates matters. |
| opus_unstable | d10 | qspi_flash_bootsel | m1 | **TIE** | now | tie-move | aesthetically the same, having +3V3 label on left or top does not matter so long as there is no body overlap |
| opus_unstable | d16 | qspi_flash_bootsel | r6 | **TIE** | TIE | agree | +3V3 label on left or top does not matter so long as there is no body overlap |
| opus_unstable | d17 | ferrite_bead_pi | m1 | **now** | now | agree | the probe is not overlapping +3V3, BUT C1 and C2 label and value placement for both components are awkward |
| opus_unstable | d18 | opamp_sallen_key | m1 | **now** | now | agree | a bit more spacing on V_In and V- is not overlapping two wires |
| opus_unstable | d20 | vdda_bead_filter | m1 | **TIE** | m1 | tie-move | both are acceptable, +3V3 label on left or top does not matter so long as there is no body overlap |
| opus_unstable | d21 | opamp_inverter | m1 | **TIE** | m1 | tie-move | both are equally problematic. The OUT label is too tight, and the wire to Rf should have been spaced better to ensure OUT label is not overlapping anything. |
| opus_unstable | d22 | tps7h4012 | m1 | **m1** | TIE | tie-move | both are extremely awful, but the right at least attempts to space R3 in such a way there there is no overlap with another boundary. |

| category | agree | tie-move | flip | n |
|---|---|---|---|---|
| agreed_now | 2 | 1 | 1 | 4 |
| agreed_old | 1 | 3 | 0 | 4 |
| all | 10 | 9 | 1 | 20 |
| opus_tie | 3 | 0 | 0 | 3 |
| opus_unstable | 4 | 5 | 0 | 9 |

human false preferences on identical controls: 0/2
