| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |
|---|---|---|---|---|---|---|---|---|---|---|
| daq_node | decap_far | 5mm | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=tt | 2/6 |
| daq_node | decap_far_open | 10mm | 2 | 0 / 2 | tie | clean | tie | tie | j1=cc j2=tc j3=tt | 3/6 |
| daq_node | power_narrowed | all | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | power_narrowed | one_net | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | connector_inboard | one | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=cd j3=cc | 5/6 (+1 saw it, preferred it) |
| daq_node | extra_vias | 4 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=tc | 3/6 (+1 saw it, tied) |
| daq_node | ortho_jogs | 3_nets | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| daq_node | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |

| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| decap_far | 2 | 1 | 0 | 1 | 0 | 2 | 4 | 0 | 2/6 | 0 | 0 | 0 |
| decap_far_open | 2 | 1 | 0 | 1 | 0 | 3 | 3 | 0 | 3/6 | 0 | 0 | 0 |
| power_narrowed | 2 | 2 | 2 | 0 | 0 | 12 | 0 | 0 | 12/12 | 0 | 0 | 0 |
| connector_inboard | 3 | 1 | 1 | 0 | 0 | 5 | 0 | 1 | 5/6 | 0 | 0 | 1 |
| extra_vias | 3 | 1 | 0 | 1 | 0 | 3 | 3 | 0 | 3/6 | 0 | 1 | 0 |
| ortho_jogs | 3 | 2 | 2 | 0 | 0 | 12 | 0 | 0 | 12/12 | 0 | 0 | 0 |

order consistency (a judge's two orders agree, of 8 planted pairs): j1 8, j2 6, j3 7; of those, both orders on a side (not TIE): j1 8, j2 4, j3 5

controls: 2 pixel-identical pairs; panel false preferences 0; per judge (both orders agreeing on a side) j1 0, j2 0, j3 0; single ballots off TIE 0 of 8
