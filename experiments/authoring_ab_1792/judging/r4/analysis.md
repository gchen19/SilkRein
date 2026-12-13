judge models: {'j1': ['claude-opus-5-5'], 'j3': ['claude-fable-5-1']}
controls — false preferences per judge: {'j1': 0, 'j2': 0, 'j3': 0} (of 6 each)
agreement with the panel majority: {'j1': '34/38', 'j2': '29/38', 'j3': '32/38'}

## Q1 — primary: E4_m vs the same caller's committed A. Cell = winner [votes a/b/t: a = E4]
| caller | circuit | schematic | PCB |
|---|---|---|---|
| fable | rp2040_min | A [bbb] | A [bbb] |
| fable | afe4ch | A [bbb] | A [bbb] |
| fable | daq_node | A [bbb] | A (veto; judges E4) [aaa] |
| opus | rp2040_min | A_opus [bab] | A_opus (veto; judges E4_opus) [aba] |
| opus | afe4ch | A_opus [bbb] | E4_opus [aab] |
| sonnet | rp2040_min | A_sonnet [bbb] | A_sonnet [bab] |
| sonnet | afe4ch | A_sonnet [bbb] | A_sonnet [bba] |
| haiku | rp2040_min | E4_haiku [aaa] | A_haiku [bbb] |
| haiku | afe4ch | E4_haiku [ata] | E4_haiku [aaa] |

Q1 gate (capable callers, 14 cells): E wins 1, ties 0, A wins 13 -> E ties or beats A on 1 of 14 (gate: >= 7 of 14; round 3: 0 of 14)

## daq_node cross-caller rows (the only committed A is Fable's) — not in the gate
- E4_opus vs A (Fable): schematic A [bab]; pcb A (veto; judges E4_opus) [aaa]
- E4_sonnet vs A (Fable): schematic A [bab]; pcb A (veto; judges E4_sonnet) [aaa]

## Q2 — secondary: E4_m vs the same caller's round-3 E. Cell = winner [votes a/b/t: a = E4]
| caller | circuit | schematic | PCB |
|---|---|---|---|
| fable | rp2040_min | E [bab] | E [bab] |
| fable | afe4ch | E [bba] | E4 [aab] |
| fable | daq_node | TIE [bat] | E4 [aaa] |
| opus | rp2040_min | E4_opus [aaa] | E4_opus [aaa] |
| opus | afe4ch | E_opus [bba] | E4_opus [aaa] |
| sonnet | rp2040_min | E4_sonnet [baa] | E_sonnet [bbb] |
| sonnet | afe4ch | E4_sonnet [baa] | E4_sonnet (veto; judges TIE) [bta] |
| haiku | afe4ch | E_haiku [bbb] | E4_haiku [aaa] |

Q2: E4 wins 9, ties 1, round-3 E wins 6 (of 16 pairs)

## Q3 — fab-clean new E boards (exact netlist, 0 DRC errors, 0 unconnected)
- rp2040_min fable: not clean (netlist_exact True, ERC 0, DRC 1, unconnected 1, parity 0)
- rp2040_min opus: not clean (netlist_exact True, ERC 0, DRC 0, unconnected 1, parity 0)
- rp2040_min sonnet: not clean (netlist_exact True, ERC 0, DRC 633, unconnected 4, parity 0)
- rp2040_min haiku: not clean (netlist_exact True, ERC 0, DRC 1691, unconnected 93, parity 0)
- afe4ch fable: FAB-CLEAN (netlist_exact True, ERC 0, DRC 0, unconnected 0, parity 0)
- afe4ch opus: FAB-CLEAN (netlist_exact True, ERC 0, DRC 0, unconnected 0, parity 0)
- afe4ch sonnet: FAB-CLEAN (netlist_exact True, ERC 0, DRC 0, unconnected 0, parity 0)
- afe4ch haiku: not clean (netlist_exact False, ERC 2, DRC 16, unconnected 2, parity 45)
- daq_node fable: not clean (netlist_exact True, ERC 0, DRC 0, unconnected 5, parity 4)
- daq_node opus: not clean (netlist_exact True, ERC 0, DRC 0, unconnected 1, parity 0)
- daq_node sonnet: not clean (netlist_exact True, ERC 0, DRC 0, unconnected 3, parity 0)
