| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |
|---|---|---|---|---|---|---|---|---|---|---|
| afe4ch | open_net | long | 1 | 0 / 1 | tie | clean | tie | tie | j1=cc j2=cd j3=dc | 4/6 |
| daq_node | open_net | long | 1 | 0 / 4 | clean | clean | tie | clean | j1=cc j2=tt j3=cc | 4/6 (+1 saw it, tied) |
| rp2040_min | open_net | long | 1 | 0 / 4 | tie | clean | tie | tie | j1=cc j2=dc j3=cd | 4/6 |
| afe4ch | open_net | short | 1 | 0 / 2 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| daq_node | open_net | short | 1 | 0 / 1 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | open_net | short | 1 | 0 / 1 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| afe4ch | decap_far | 10mm | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | decap_far | 10mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=ct j2=tt j3=tt | 1/6 |
| rp2040_min | decap_far | 10mm | 2 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tc j3=cc | 5/6 |
| afe4ch | decap_far | 20mm | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | decap_far | 20mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=ct j2=tt j3=tt | 0/6 (+1 clean, other reason) |
| rp2040_min | decap_far | 20mm | 2 | 0 / 0 | tie | tie | clean | tie | j1=dc j2=cc j3=tc | 2/6 (+2 clean, other reason) (+1 saw it, preferred it) |
| afe4ch | decap_far | 5mm | 2 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tt j3=cc | 4/6 (+1 saw it, tied) |
| daq_node | decap_far | 5mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | decap_far | 5mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=ct j2=tt j3=tt | 0/6 (+1 clean, other reason) |
| afe4ch | decap_far_open | 10mm | 2 | 0 / 1 | tie | clean | tie | tie | j1=cc j2=tc j3=ct | 4/6 (+1 saw it, tied) |
| daq_node | decap_far_open | 10mm | 2 | 0 / 2 | tie | tie | tie | tie | j1=tc j2=tt j3=tt | 1/6 |
| rp2040_min | decap_far_open | 10mm | 2 | 0 / 2 | clean | clean | tie | clean | j1=cc j2=tt j3=cc | 4/6 (+1 saw it, tied) |
| daq_node | gnd_cut_usb | slot | 2 | 0 / 0 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | gnd_cut_usb | slot | 2 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tc j3=cc | 5/6 (+1 saw it, tied) |
| afe4ch | gnd_pour_removed | all | 2 | 0 / 113 | clean | clean | tie | clean | j1=cc j2=tc j3=cc | 5/6 (+1 saw it, tied) |
| daq_node | gnd_pour_removed | all | 2 | 0 / 40 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | gnd_pour_removed | all | 2 | 0 / 15 | tie | clean | tie | tie | j1=cc j2=tc j3=tc | 4/6 (+2 saw it, tied) |
| afe4ch | power_narrowed | all | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | power_narrowed | all | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | power_narrowed | all | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| afe4ch | power_narrowed | one_net | 2 | 0 / 0 | tie | tie | tie | tie | j1=tc j2=ct j3=tt | 2/6 |
| daq_node | power_narrowed | one_net | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | power_narrowed | one_net | 2 | 0 / 0 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| daq_node | signal_on_plane | 4_tracks | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=ct | 0/6 (+3 clean, other reason) |
| daq_node | xtal_far | far | 2 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tt j3=cc | 4/6 (+1 saw it, tied) |
| rp2040_min | xtal_far | far | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=ct j3=tc | 4/6 (+1 saw it, tied) |
| afe4ch | connector_inboard | one | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | connector_inboard | one | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | connector_inboard | one | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| afe4ch | extra_vias | 12 | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | extra_vias | 12 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tc j3=ct | 4/6 |
| rp2040_min | extra_vias | 12 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tc j3=cd | 4/6 (+1 saw it, tied) |
| afe4ch | extra_vias | 4 | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | extra_vias | 4 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=td | 2/6 (+1 saw it, preferred it) |
| rp2040_min | extra_vias | 4 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=td | 2/6 (+1 saw it, tied) |
| afe4ch | ortho_jogs | 3_nets | 3 | 0 / 0 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| daq_node | ortho_jogs | 3_nets | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | ortho_jogs | 3_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=ct j3=cc | 5/6 (+1 saw it, tied) |
| afe4ch | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | clean | tie | j1=cc j2=cc j3=tc | 5/6 (+1 saw it, tied) |
| daq_node | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tc j3=cc | 5/6 |
| rp2040_min | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=cd j3=cc | 5/6 (+1 saw it, preferred it) |

| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 6 | 1 | 5 | 0 | 12 | 20 | 4 | 12/36 | 0 | 1 | 0 |
| decap_far | 2 | 9 | 4 | 5 | 0 | 28 | 25 | 1 | 24/54 | 4 | 1 | 1 |
| decap_far_open | 2 | 3 | 1 | 2 | 0 | 9 | 9 | 0 | 9/18 | 0 | 2 | 0 |
| gnd_cut_usb | 2 | 2 | 1 | 1 | 0 | 5 | 7 | 0 | 5/12 | 0 | 1 | 0 |
| gnd_pour_removed | 2 | 3 | 1 | 2 | 0 | 9 | 9 | 0 | 9/18 | 0 | 3 | 0 |
| power_narrowed | 2 | 6 | 4 | 2 | 0 | 26 | 10 | 0 | 26/36 | 0 | 0 | 0 |
| signal_on_plane | 2 | 1 | 0 | 1 | 0 | 3 | 3 | 0 | 0/6 | 3 | 0 | 0 |
| xtal_far | 2 | 2 | 1 | 1 | 0 | 8 | 4 | 0 | 8/12 | 0 | 2 | 0 |
| connector_inboard | 3 | 3 | 3 | 0 | 0 | 18 | 0 | 0 | 18/18 | 0 | 0 | 0 |
| extra_vias | 3 | 6 | 2 | 4 | 0 | 24 | 9 | 3 | 24/36 | 0 | 2 | 1 |
| ortho_jogs | 3 | 6 | 5 | 1 | 0 | 26 | 9 | 1 | 26/36 | 0 | 2 | 1 |

order consistency (a judge's two orders agree, of 47 planted pairs): j1 41, j2 33, j3 35; of those, both orders on a side (not TIE): j1 33, j2 14, j3 22

controls: 12 pixel-identical pairs; panel false preferences 0; per judge (both orders agreeing on a side) j1 0, j2 0, j3 0; single ballots off TIE 1 of 72
