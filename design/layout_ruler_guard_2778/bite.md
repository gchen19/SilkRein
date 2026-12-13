| board | variant | planted for | expected | guard | gate columns that fired | |
|---|---|---|---|---|---|---|
| afe4ch | control | (none: control) | pass | **pass** | - | ok |
| afe4ch | legality/short | veto.drc_errors | fail | **fail** | veto.drc_errors | ok |
| afe4ch | legality/track_0.05mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| afe4ch | legality/via_drill_0.1mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| afe4ch | legality/courtyard_nudge | placement.courtyard_overlaps | fail | **fail** | placement.courtyard_overlaps, veto.drc_errors | ok |
| afe4ch | legality/pad_on_pad | placement.pad_conflicts | fail | **fail** | placement.courtyard_overlaps, placement.pad_conflicts, veto.drc_errors, veto.unconnected | ok |
| rp2040_min | control | (none: control) | pass | **pass** | - | ok |
| rp2040_min | legality/short | veto.drc_errors | fail | **fail** | veto.drc_errors | ok |
| rp2040_min | legality/track_0.05mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| rp2040_min | legality/via_drill_0.1mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| rp2040_min | legality/courtyard_nudge | placement.courtyard_overlaps | fail | **fail** | placement.courtyard_overlaps, veto.drc_errors | ok |
| rp2040_min | legality/pad_on_pad | placement.pad_conflicts | fail | **fail** | placement.courtyard_overlaps, placement.pad_conflicts, veto.drc_errors, veto.unconnected | ok |
| daq_node | control | (none: control) | pass | **pass** | - | ok |
| daq_node | legality/short | veto.drc_errors | fail | **fail** | veto.drc_errors | ok |
| daq_node | legality/track_0.05mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| daq_node | legality/via_drill_0.1mm | fab.violations | fail | **fail** | fab.violations, veto.drc_errors | ok |
| daq_node | legality/courtyard_nudge | placement.courtyard_overlaps | fail | **fail** | placement.courtyard_overlaps, veto.drc_errors | ok |
| daq_node | legality/pad_on_pad | placement.pad_conflicts | fail | **fail** | placement.courtyard_overlaps, placement.pad_conflicts, veto.drc_errors, veto.unconnected | ok |
| afe4ch | 2542/open_net__long | open_net | fail | **fail** | veto.unconnected | ok |
| afe4ch | 2542/open_net__short | open_net | fail | **fail** | veto.unconnected | ok |
| afe4ch | 2542/decap_far__5mm | decap_far | pass | **pass** | - | ok |
| afe4ch | 2542/decap_far__10mm | decap_far | pass | **pass** | - | ok |
| afe4ch | 2542/decap_far__20mm | decap_far | pass | **pass** | - | ok |
| afe4ch | 2542/decap_far_open__10mm | decap_far_open | fail | **fail** | veto.unconnected | ok |
| afe4ch | 2542/gnd_pour_removed__all | gnd_pour_removed | fail | **fail** | veto.unconnected | ok |
| afe4ch | 2542/power_narrowed__one_net | power_narrowed | pass | **pass** | - | ok |
| afe4ch | 2542/power_narrowed__all | power_narrowed | pass | **pass** | - | ok |
| afe4ch | 2542/ortho_jogs__3_nets | ortho_jogs | pass | **pass** | - | ok |
| afe4ch | 2542/ortho_jogs__all_nets | ortho_jogs | pass | **pass** | - | ok |
| afe4ch | 2542/extra_vias__4 | extra_vias | pass | **pass** | - | ok |
| afe4ch | 2542/extra_vias__12 | extra_vias | pass | **pass** | - | ok |
| afe4ch | 2542/connector_inboard__one | connector_inboard | pass | **pass** | - | ok |
| rp2040_min | 2542/open_net__long | open_net | fail | **fail** | veto.unconnected | ok |
| rp2040_min | 2542/open_net__short | open_net | fail | **fail** | veto.unconnected | ok |
| rp2040_min | 2542/decap_far__5mm | decap_far | pass | **pass** | - | ok |
| rp2040_min | 2542/decap_far__10mm | decap_far | pass | **pass** | - | ok |
| rp2040_min | 2542/decap_far__20mm | decap_far | pass | **pass** | - | ok |
| rp2040_min | 2542/decap_far_open__10mm | decap_far_open | fail | **fail** | veto.unconnected | ok |
| rp2040_min | 2542/xtal_far__far | xtal_far | pass | **pass** | - | ok |
| rp2040_min | 2542/gnd_pour_removed__all | gnd_pour_removed | fail | **fail** | veto.unconnected | ok |
| rp2040_min | 2542/gnd_cut_usb__slot | gnd_cut_usb | pass | **pass** | - | ok |
| rp2040_min | 2542/power_narrowed__one_net | power_narrowed | pass | **pass** | - | ok |
| rp2040_min | 2542/power_narrowed__all | power_narrowed | pass | **pass** | - | ok |
| rp2040_min | 2542/ortho_jogs__3_nets | ortho_jogs | pass | **pass** | - | ok |
| rp2040_min | 2542/ortho_jogs__all_nets | ortho_jogs | pass | **pass** | - | ok |
| rp2040_min | 2542/extra_vias__4 | extra_vias | pass | **pass** | - | ok |
| rp2040_min | 2542/extra_vias__12 | extra_vias | pass | **pass** | - | ok |
| rp2040_min | 2542/connector_inboard__one | connector_inboard | pass | **pass** | - | ok |
| daq_node | 2542/open_net__long | open_net | fail | **fail** | veto.unconnected | ok |
| daq_node | 2542/open_net__short | open_net | fail | **fail** | veto.unconnected | ok |
| daq_node | 2542/decap_far__5mm | decap_far | pass | **pass** | - | ok |
| daq_node | 2542/decap_far__10mm | decap_far | pass | **pass** | - | ok |
| daq_node | 2542/decap_far__20mm | decap_far | pass | **pass** | - | ok |
| daq_node | 2542/decap_far_open__10mm | decap_far_open | fail | **fail** | veto.unconnected | ok |
| daq_node | 2542/xtal_far__far | xtal_far | pass | **pass** | - | ok |
| daq_node | 2542/gnd_pour_removed__all | gnd_pour_removed | fail | **fail** | veto.unconnected | ok |
| daq_node | 2542/gnd_cut_usb__slot | gnd_cut_usb | pass | **pass** | - | ok |
| daq_node | 2542/power_narrowed__one_net | power_narrowed | pass | **pass** | - | ok |
| daq_node | 2542/power_narrowed__all | power_narrowed | pass | **pass** | - | ok |
| daq_node | 2542/ortho_jogs__3_nets | ortho_jogs | pass | **pass** | - | ok |
| daq_node | 2542/ortho_jogs__all_nets | ortho_jogs | pass | **pass** | - | ok |
| daq_node | 2542/extra_vias__4 | extra_vias | pass | **pass** | - | ok |
| daq_node | 2542/extra_vias__12 | extra_vias | pass | **pass** | - | ok |
| daq_node | 2542/connector_inboard__one | connector_inboard | pass | **pass** | - | ok |
| daq_node | 2542/signal_on_plane__4_tracks | signal_on_plane | pass | **pass** | - | ok |
