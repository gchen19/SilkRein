judge models: {'j1': ['claude-opus-5-5'], 'j2': ['claude-sonnet-5-5'], 'j3': ['claude-fable-5-1']}
controls — false preferences per judge: {'j1': 1, 'j2': 0, 'j3': 0} (of 4 each)
agreement with the panel majority: {'j1': '17/18', 'j2': '16/18', 'j3': '17/18'}
| circuit | modality | pair | votes (opus, sonnet, fable) | judges | final |
|---|---|---|---|---|---|
| afe4ch | pcb | A_haiku vs B | B B B | B | **B** |
| afe4ch | pcb | E vs B | E E E | E | **E** |
| afe4ch | pcb | E_haiku vs B | B B B | B | **B** |
| afe4ch | pcb | E_opus vs B | E_opus E_opus E_opus | E_opus | **E_opus** |
| afe4ch | pcb | E_sonnet vs B | E_sonnet E_sonnet E_sonnet | E_sonnet | **B** (veto) |
| afe4ch | schematic | A_haiku vs B | B B B | B | **B** |
| afe4ch | schematic | E vs B | E E E | E | **E** |
| afe4ch | schematic | E_haiku vs B | E_haiku TIE E_haiku | E_haiku | **E_haiku** |
| afe4ch | schematic | E_opus vs B | E_opus E_opus E_opus | E_opus | **E_opus** |
| afe4ch | schematic | E_sonnet vs B | E_sonnet E_sonnet E_sonnet | E_sonnet | **E_sonnet** |
| rp2040_min | pcb | A_haiku vs B | A_haiku B TIE | TIE | **TIE** |
| rp2040_min | pcb | E vs B | E E E | E | **E** |
| rp2040_min | pcb | E_opus vs B | E_opus E_opus E_opus | E_opus | **E_opus** |
| rp2040_min | pcb | E_sonnet vs B | E_sonnet E_sonnet E_sonnet | E_sonnet | **E_sonnet** |
| rp2040_min | schematic | A_haiku vs B | B B TIE | B | **B** |
| rp2040_min | schematic | E vs B | E E E | E | **E** |
| rp2040_min | schematic | E_opus vs B | E_opus E_opus E_opus | E_opus | **E_opus** |
| rp2040_min | schematic | E_sonnet vs B | E_sonnet E_sonnet E_sonnet | E_sonnet | **E_sonnet** |
| rp2040_min | schematic | E_haiku vs B | — | — | **B** by forfeit |
| rp2040_min | pcb | E_haiku vs B | — | — | **B** by forfeit |
