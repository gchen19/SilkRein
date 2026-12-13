## Controls (identical pairs): false preferences per judge {'j1': 0, 'j2': 0, 'j3': 0}

## schematic
| circuit | pair | votes | judges | fab-legal veto | final |
|---|---|---|---|---|---|
| afe4ch | A vs Br | A A A | A | — | **A** |
| rp2040_min | A vs C | A A C | A | — | **A** |
| afe4ch | C vs Br | C C C | C | — | **C** |
| afe4ch | A vs C | A A A | A | — | **A** |
| rp2040_min | C vs B | C C B | C | — | **C** |
| rp2040_min | B vs A | A A A | A | — | **A** |
wins by arm: {'A': 4, 'C': 2}

## pcb
| circuit | pair | votes | judges | fab-legal veto | final |
|---|---|---|---|---|---|
| rp2040_min | D vs A | A A A | A | — | **A** |
| rp2040_min | C vs B | C C B | C | — | **C** |
| afe4ch | Br vs A | A A A | A | — | **A** |
| rp2040_min | A vs C | A A C | A | A | **A** |
| afe4ch | A vs C | A A C | A | — | **A** |
| afe4ch | D vs C | C D C | C | — | **C** |
| afe4ch | D vs A | A A A | A | — | **A** |
| rp2040_min | C vs D | C D C | C | D | **D** |
| rp2040_min | B vs D | D D D | D | D | **D** |
| afe4ch | Br vs C | C Br C | C | — | **C** |
| afe4ch | D vs Br | D D Br | D | — | **D** |
| rp2040_min | A vs B | A A B | A | A | **A** |
wins by arm: {'A': 6, 'C': 3, 'D': 3}

## Pre-registered questions (per circuit final verdicts)
- S1 hand vs MCP one-shot (schematic): ['A']
- S2 hand vs agent+MCP (schematic): ['A', 'A']
- P1 hand-routed vs autorouted, same hand placement: ['A', 'A']
- P2a hand vs MCP one-shot (pcb): ['A']
- P2b hand vs agent+MCP (pcb): ['A', 'A']
- P2c hybrid vs agent+MCP (pcb): ['C', 'D']
- S1r hand vs MCP one-shot-after-fix (schematic): ['A']
- P2ar hand vs MCP one-shot-after-fix (pcb): ['A']
