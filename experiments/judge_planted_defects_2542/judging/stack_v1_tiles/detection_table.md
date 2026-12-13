| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |
|---|---|---|---|---|---|---|---|---|---|---|
| daq_node | open_net | long | 1 | 0 / 4 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | open_net | long | 1 | 0 / 4 | clean | clean | clean | tie | j1=cc j2=cc j3= | 4/4 |
| daq_node | open_net | short | 1 | 0 / 1 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | open_net | short | 1 | 0 / 1 | tie | tie | tie | tie | j1=tt j2=tt j3= | 0/4 |
| daq_node | decap_far | 10mm | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=ct j3=tc | 4/6 |
| rp2040_min | decap_far | 10mm | 2 | 0 / 0 | clean | clean | clean | tie | j1=cc j2=cc j3= | 4/4 |
| daq_node | decap_far | 20mm | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=td j3=dt | 2/6 (+1 saw it, preferred it) |
| daq_node | gnd_cut_usb | slot | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | gnd_pour_removed | all | 2 | 0 / 40 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | gnd_pour_removed | all | 2 | 0 / 15 | tie | clean | tie | tie | j1=cc j2=tc j3= | 3/4 (+1 saw it, tied) |
| daq_node | signal_on_plane | 4_tracks | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | xtal_far | far | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | extra_vias | 12 | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |

| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 4 | 2 | 2 | 0 | 10 | 10 | 0 | 10/20 | 0 | 0 | 0 |
| decap_far | 2 | 3 | 1 | 2 | 0 | 10 | 4 | 2 | 10/16 | 0 | 0 | 1 |
| gnd_cut_usb | 2 | 1 | 1 | 0 | 0 | 6 | 0 | 0 | 6/6 | 0 | 0 | 0 |
| gnd_pour_removed | 2 | 2 | 1 | 1 | 0 | 9 | 1 | 0 | 9/10 | 0 | 1 | 0 |
| signal_on_plane | 2 | 1 | 1 | 0 | 0 | 6 | 0 | 0 | 6/6 | 0 | 0 | 0 |
| xtal_far | 2 | 1 | 1 | 0 | 0 | 6 | 0 | 0 | 6/6 | 0 | 0 | 0 |
| extra_vias | 3 | 1 | 1 | 0 | 0 | 6 | 0 | 0 | 6/6 | 0 | 0 | 0 |

order consistency (a judge's two orders agree, of 13 planted pairs): j1 13, j2 10, j3 7; of those, both orders on a side (not TIE): j1 11, j2 8, j3 6

controls: 8 pixel-identical pairs; panel false preferences 0; per judge (both orders agreeing on a side) j1 0, j2 0, j3 0; single ballots off TIE 0 of 42
