| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |
|---|---|---|---|---|---|---|---|---|---|---|
| daq_node | open_net | long | 1 | 0 / 4 | clean | clean | tie | tie | j1=cc | 2/2 |
| daq_node | open_net | short | 1 | 0 / 1 | tie | tie | tie | tie | j1=tt | 0/2 |
| daq_node | decap_far | 10mm | 2 | 0 / 0 | clean | clean | tie | tie | j1=cc | 2/2 |
| daq_node | decap_far | 20mm | 2 | 0 / 0 | clean | clean | tie | tie | j1=cc | 2/2 |
| daq_node | xtal_far | far | 2 | 0 / 0 | clean | clean | tie | tie | j1=cc | 2/2 |
| daq_node | extra_vias | 12 | 3 | 0 / 0 | clean | clean | tie | tie | j1=cc | 2/2 |

| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 2 | 1 | 1 | 0 | 2 | 2 | 0 | 2/4 | 0 | 0 | 0 |
| decap_far | 2 | 2 | 2 | 0 | 0 | 4 | 0 | 0 | 4/4 | 0 | 0 | 0 |
| xtal_far | 2 | 1 | 1 | 0 | 0 | 2 | 0 | 0 | 2/2 | 0 | 0 | 0 |
| extra_vias | 3 | 1 | 1 | 0 | 0 | 2 | 0 | 0 | 2/2 | 0 | 0 | 0 |

order consistency (a judge's two orders agree, of 6 planted pairs): j1 6, j2 0, j3 0; of those, both orders on a side (not TIE): j1 5, j2 0, j3 0

controls: 0 pixel-identical pairs; panel false preferences 0; per judge (both orders agreeing on a side) j1 0, j2 0, j3 0; single ballots off TIE 0 of 0
