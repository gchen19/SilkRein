judge models: {'j1': ['claude-opus-5-5'], 'j2': ['claude-sonnet-5-5'], 'j3': ['claude-fable-5-1']}
controls — false preferences per judge: {'j1': 0, 'j2': 0, 'j3': 1} (of 6 each)
agreement with the panel majority: {'j1': '47/51', 'j2': '42/51', 'j3': '45/51'}

## Per-model E vs A (the SR-1817 input). Cell = winner [votes a/b/t: a = first-named arm]
| caller model | circuit | schematic A vs E | PCB A vs E |
|---|---|---|---|
| fable | rp2040_min | A [aaa] | A [aaa] |
| fable | afe4ch | A [aaa] | A [aaa] |
| fable | daq_node | A [aaa] | A [aaa] |
| opus | rp2040_min | A_opus [aaa] | A_opus [baa] |
| opus | afe4ch | A_opus [aaa] | A_opus [aab] |
| sonnet | rp2040_min | A_sonnet [aaa] | A_sonnet [aaa] |
| sonnet | afe4ch | A_sonnet [aaa] | A_sonnet (veto; judges E_sonnet) [bbb] |
| haiku | rp2040_min | A_haiku by forfeit (E_haiku produced no project on rp2040_min (build timed out in-agent)) | A_haiku by forfeit (E_haiku produced no project on rp2040_min (build timed out in-agent)) |
| haiku | afe4ch | E_haiku [bbb] | TIE [ttt] |

## Caller dependence (swept arm vs its Fable counterpart)
| circuit | pair | schematic | PCB |
|---|---|---|---|
| rp2040_min | A_opus vs A | A [bbt] | A [bbb] |
| rp2040_min | E_opus vs E | TIE [tta] | E [bbb] |
| rp2040_min | A_sonnet vs A | A [btb] | A_sonnet [aab] |
| rp2040_min | E_sonnet vs E | E [bbb] | E [bbb] |
| rp2040_min | A_haiku vs A | A [bbb] | A (veto; judges TIE) [tbt] |
| rp2040_min | E_haiku vs E | E by forfeit (E_haiku produced no project on rp2040_min (build timed out in-agent)) | E by forfeit (E_haiku produced no project on rp2040_min (build timed out in-agent)) |
| afe4ch | A_opus vs A | A_opus [taa] | A [abb] |
| afe4ch | E_opus vs E | E [bba] | E_opus [aba] |
| afe4ch | A_sonnet vs A | A [bab] | A [bbb] |
| afe4ch | E_sonnet vs E | E [bbb] | E [abb] |
| afe4ch | A_haiku vs A | A [bbb] | A [bbb] |
| afe4ch | E_haiku vs E | E [bbb] | E [bbb] |

## Fable E vs round-2 arms
- rp2040_min: sch E vs C E [aba]; pcb E vs C E [aba]; pcb E vs D2 D2 (veto; judges E) [aab]
- afe4ch: sch E vs C E [aaa]; pcb E vs C E [ata]; pcb E vs D2 D2 [bab]

## daq_node (scale)
- schematic A vs Br: A [aaa]
- schematic A vs E: A [aaa]
- schematic Br vs E: E [bbb]
- pcb A vs Br: A [aaa]
- pcb A vs E: A [aaa]
- pcb A vs D2: D2 [bbb]
- pcb Br vs E: E [bab]
- pcb Br vs D2: D2 [bbb]
- pcb E vs D2: D2 [bbb]
