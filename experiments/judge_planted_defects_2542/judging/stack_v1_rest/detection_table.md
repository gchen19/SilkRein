| board | defect | magnitude | prio | variant DRC err / unconn | panel prefers | opus | sonnet | fable | ballots (c=clean d=defect t=tie) | ballots naming the defect |
|---|---|---|---|---|---|---|---|---|---|---|
| afe4ch | open_net | long | 1 | 0 / 1 | tie | clean | tie | DEFECT | j1=cc j2=td j3=dd | 2/6 |
| afe4ch | open_net | short | 1 | 0 / 2 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| afe4ch | decap_far | 10mm | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 5/6 (+1 clean, other reason) |
| afe4ch | decap_far | 20mm | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | decap_far | 20mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=dc j2=cd j3=tc | 3/6 (+1 saw it, preferred it) |
| afe4ch | decap_far | 5mm | 2 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 4/6 (+2 clean, other reason) |
| rp2040_min | decap_far | 5mm | 2 | 0 / 0 | tie | tie | tie | tie | j1=ct j2=tt j3=tt | 1/6 |
| afe4ch | decap_far_open | 10mm | 2 | 0 / 1 | tie | clean | tie | tie | j1=cc j2=tc j3=ct | 4/6 |
| rp2040_min | decap_far_open | 10mm | 2 | 0 / 2 | clean | clean | tie | clean | j1=cc j2=ct j3=cc | 5/6 |
| rp2040_min | gnd_cut_usb | slot | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=cd | 3/6 (+1 saw it, tied) |
| afe4ch | gnd_pour_removed | all | 2 | 0 / 113 | clean | clean | tie | clean | j1=cc j2=ct j3=cc | 5/6 (+1 saw it, tied) |
| afe4ch | power_narrowed | all | 2 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tc j3=cc | 5/6 |
| rp2040_min | power_narrowed | all | 2 | 0 / 0 | clean | clean | clean | tie | j1=cc j2=cc j3=dc | 5/6 |
| afe4ch | power_narrowed | one_net | 2 | 0 / 0 | tie | tie | tie | tie | j1=ct j2=tc j3=ct | 3/6 |
| rp2040_min | power_narrowed | one_net | 2 | 0 / 0 | tie | tie | tie | tie | j1=tt j2=tt j3=tt | 0/6 |
| rp2040_min | xtal_far | far | 2 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=ct j3=tc | 4/6 |
| afe4ch | connector_inboard | one | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | connector_inboard | one | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| afe4ch | extra_vias | 12 | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | extra_vias | 12 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tc j3=ct | 4/6 |
| afe4ch | extra_vias | 4 | 3 | 0 / 0 | clean | clean | clean | clean | j1=cc j2=cc j3=cc | 6/6 |
| rp2040_min | extra_vias | 4 | 3 | 0 / 0 | tie | clean | tie | tie | j1=cc j2=tt j3=tt | 2/6 |
| afe4ch | ortho_jogs | 3_nets | 3 | 0 / 0 | tie | tie | tie | tie | j1=dt j2=tt j3=tt | 0/6 (+1 saw it, preferred it) |
| rp2040_min | ortho_jogs | 3_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=tt j3=cc | 4/6 (+1 saw it, tied) |
| afe4ch | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=ct j3=cc | 5/6 (+1 saw it, tied) |
| rp2040_min | ortho_jogs | all_nets | 3 | 0 / 0 | clean | clean | tie | clean | j1=cc j2=td j3=cc | 4/6 (+1 saw it, tied) (+1 saw it, preferred it) |

| defect | prio | pairs | panel: clean | tie | defect | ballots: clean | tie | defect | detected (clean + names it) | clean, other reason | saw it, tied | saw it, preferred it |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| open_net | 1 | 2 | 0 | 2 | 0 | 2 | 7 | 3 | 2/12 | 0 | 0 | 0 |
| decap_far | 2 | 5 | 3 | 2 | 0 | 22 | 6 | 2 | 19/30 | 3 | 0 | 1 |
| decap_far_open | 2 | 2 | 1 | 1 | 0 | 9 | 3 | 0 | 9/12 | 0 | 0 | 0 |
| gnd_cut_usb | 2 | 1 | 0 | 1 | 0 | 3 | 2 | 1 | 3/6 | 0 | 1 | 0 |
| gnd_pour_removed | 2 | 1 | 1 | 0 | 0 | 5 | 1 | 0 | 5/6 | 0 | 1 | 0 |
| power_narrowed | 2 | 4 | 2 | 2 | 0 | 13 | 10 | 1 | 13/24 | 0 | 0 | 0 |
| xtal_far | 2 | 1 | 0 | 1 | 0 | 4 | 2 | 0 | 4/6 | 0 | 0 | 0 |
| connector_inboard | 3 | 2 | 2 | 0 | 0 | 12 | 0 | 0 | 12/12 | 0 | 0 | 0 |
| extra_vias | 3 | 4 | 2 | 2 | 0 | 18 | 6 | 0 | 18/24 | 0 | 0 | 0 |
| ortho_jogs | 3 | 4 | 3 | 1 | 0 | 13 | 9 | 2 | 13/24 | 0 | 3 | 2 |

order consistency (a judge's two orders agree, of 26 planted pairs): j1 22, j2 15, j3 19; of those, both orders on a side (not TIE): j1 20, j2 8, j3 14

controls: 4 pixel-identical pairs; panel false preferences 0; per judge (both orders agreeing on a side) j1 0, j2 0, j3 0; single ballots off TIE 1 of 24
