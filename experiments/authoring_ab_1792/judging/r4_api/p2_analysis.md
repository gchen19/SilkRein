### r4 pcb (22 pairs, jittered controls as in the original batches): old prompt vs new, panel + per judge
22 pairs judged by every design (19 scored, 3 controls); 7 gate cells

## 1. panel-vote agreement between designs (of 22)
| | old | new | opus_old | opus_new | sonnet_old | sonnet_new | fable_old | fable_new |
|---|---|---|---|---|---|---|---|---|
| old | — | 18 (2 flips) | 21 (0 flips) | 18 (1 flips) | 13 (2 flips) | 14 (3 flips) | 18 (1 flips) | 16 (1 flips) |
| new | 18 (2 flips) | — | 19 (2 flips) | 19 (2 flips) | 13 (4 flips) | 17 (2 flips) | 16 (1 flips) | 19 (0 flips) |
| opus_old | 21 (0 flips) | 19 (2 flips) | — | 19 (1 flips) | 13 (3 flips) | 14 (4 flips) | 17 (1 flips) | 17 (1 flips) |
| opus_new | 18 (1 flips) | 19 (2 flips) | 19 (1 flips) | — | 14 (2 flips) | 14 (4 flips) | 16 (2 flips) | 16 (2 flips) |
| sonnet_old | 13 (2 flips) | 13 (4 flips) | 13 (3 flips) | 14 (2 flips) | — | 16 (2 flips) | 9 (3 flips) | 12 (4 flips) |
| sonnet_new | 14 (3 flips) | 17 (2 flips) | 14 (4 flips) | 14 (4 flips) | 16 (2 flips) | — | 12 (2 flips) | 14 (2 flips) |
| fable_old | 18 (1 flips) | 16 (1 flips) | 17 (1 flips) | 16 (2 flips) | 9 (3 flips) | 12 (2 flips) | — | 16 (0 flips) |
| fable_new | 16 (1 flips) | 19 (0 flips) | 17 (1 flips) | 16 (2 flips) | 12 (4 flips) | 14 (2 flips) | 16 (0 flips) | — |

## 2-6. per design
| design | judges | ballots/pair | control false prefs per judge | panel false prefs (of 3) | position consistency per judge | vs in-session (of 22) | TIEs | finals changed (of 19) | gate E>=A (of 7) | $ total | $/pair |
|---|---|---|---|---|---|---|---|---|---|---|---|
| old | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | 18/22/12/22/18/22 | 17 | 4 | 5 | 1 | $3.07 | $0.140 |
| new | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | 20/22/14/22/18/22 | 18 | 2 | 3 | 2 | $3.23 | $0.147 |
| opus_old | j1 | 2.0 | 0 | 0 | 18/22 | 16 | 3 | 5 | 1 | $0.60 | $0.027 |
| opus_new | j1 | 2.0 | 0 | 0 | 20/22 | 19 | 1 | 2 | 1 | $0.61 | $0.028 |
| sonnet_old | j2 | 2.0 | 0 | 0 | 12/22 | 12 | 7 | 6 | 2 | $0.27 | $0.012 |
| sonnet_new | j2 | 2.0 | 0 | 0 | 14/22 | 14 | 5 | 5 | 2 | $0.28 | $0.013 |
| fable_old | j3 | 2.0 | 0 | 0 | 18/22 | 18 | 3 | 3 | 1 | $2.21 | $0.101 |
| fable_new | j3 | 2.0 | 0 | 0 | 18/22 | 16 | 3 | 5 | 3 | $2.35 | $0.107 |

recorded verdicts: gate 1 of 7; in-session panel vs itself n/a

## unstable pairs (panel vote differs across designs)
- b1_pair_06 [afe4ch pcb A vs E4]: old=LEFT, new=LEFT, opus_old=LEFT, opus_new=LEFT, sonnet_old=TIE, sonnet_new=LEFT, fable_old=LEFT, fable_new=TIE
- b1_pair_07 [rp2040_min pcb E4 vs A]: old=RIGHT, new=RIGHT, opus_old=RIGHT, opus_new=RIGHT, sonnet_old=TIE, sonnet_new=LEFT, fable_old=RIGHT, fable_new=RIGHT
- b1_pair_10 [afe4ch pcb E4_sonnet vs A_sonnet]: old=TIE, new=LEFT, opus_old=TIE, opus_new=RIGHT, sonnet_old=RIGHT, sonnet_new=LEFT, fable_old=TIE, fable_new=LEFT
- b1_pair_11 [rp2040_min pcb E4_opus vs A_opus]: old=LEFT, new=LEFT, opus_old=LEFT, opus_new=LEFT, sonnet_old=LEFT, sonnet_new=LEFT, fable_old=TIE, fable_new=LEFT
- b2_pair_01 [daq_node pcb E vs E4]: old=RIGHT, new=RIGHT, opus_old=RIGHT, opus_new=RIGHT, sonnet_old=TIE, sonnet_new=TIE, fable_old=RIGHT, fable_new=RIGHT
- b2_pair_03 [rp2040_min pcb E4_sonnet vs A_sonnet]: old=RIGHT, new=RIGHT, opus_old=RIGHT, opus_new=RIGHT, sonnet_old=LEFT, sonnet_new=TIE, fable_old=RIGHT, fable_new=RIGHT
- b2_pair_11 [rp2040_min pcb E vs E4]: old=RIGHT, new=LEFT, opus_old=RIGHT, opus_new=RIGHT, sonnet_old=RIGHT, sonnet_new=LEFT, fable_old=LEFT, fable_new=LEFT
- b2_pair_12 [afe4ch pcb E4_sonnet vs E_sonnet]: old=TIE, new=RIGHT, opus_old=RIGHT, opus_new=RIGHT, sonnet_old=LEFT, sonnet_new=LEFT, fable_old=TIE, fable_new=RIGHT
- b2_pair_13 [rp2040_min pcb E4_sonnet vs E_sonnet]: old=TIE, new=TIE, opus_old=TIE, opus_new=RIGHT, sonnet_old=TIE, sonnet_new=TIE, fable_old=RIGHT, fable_new=TIE
- b2_pair_14 [afe4ch pcb E4_opus vs A_opus]: old=RIGHT, new=LEFT, opus_old=RIGHT, opus_new=LEFT, sonnet_old=LEFT, sonnet_new=LEFT, fable_old=RIGHT, fable_new=TIE
- b2_pair_19 [afe4ch pcb E4_opus vs E_opus]: old=LEFT, new=LEFT, opus_old=LEFT, opus_new=LEFT, sonnet_old=TIE, sonnet_new=TIE, fable_old=LEFT, fable_new=LEFT
- b2_pair_20 [afe4ch pcb E4 vs E]: old=TIE, new=TIE, opus_old=TIE, opus_new=TIE, sonnet_old=TIE, sonnet_new=TIE, fable_old=RIGHT, fable_new=RIGHT
- b2_pair_22 [daq_node pcb E4_sonnet vs A]: old=LEFT, new=LEFT, opus_old=LEFT, opus_new=LEFT, sonnet_old=TIE, sonnet_new=LEFT, fable_old=LEFT, fable_new=LEFT

### r4 identical pcb controls (3): old vs new
3 pairs judged by every design (0 scored, 3 controls); 0 gate cells

## 1. panel-vote agreement between designs (of 3)
| | old | new |
|---|---|---|
| old | — | 3 (0 flips) |
| new | 3 (0 flips) | — |

## 2-6. per design
| design | judges | ballots/pair | control false prefs per judge | panel false prefs (of 3) | position consistency per judge | vs in-session (of 3) | TIEs | finals changed (of 0) | gate E>=A (of 0) | $ total | $/pair |
|---|---|---|---|---|---|---|---|---|---|---|---|
| old | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | n/a/n/a/n/a | 3 | 0 | 0 | 0 | $0.55 | $0.183 |
| new | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | 3/3/3/3/3/3 | 3 | 0 | 0 | 0 | $0.45 | $0.150 |

recorded verdicts: gate 0 of 0; in-session panel vs itself n/a

### anchor pcb pairs: human vs old vs new
14 pairs judged by every design (13 scored, 1 controls); 4 gate cells

## 1. panel-vote agreement between designs (of 14)
| | human | old | new | opus_new |
|---|---|---|---|---|
| human | — | 7 (1 flips) | 7 (1 flips) | 7 (2 flips) |
| old | 7 (1 flips) | — | 12 (0 flips) | 11 (0 flips) |
| new | 7 (1 flips) | 12 (0 flips) | — | 12 (1 flips) |
| opus_new | 7 (2 flips) | 11 (0 flips) | 12 (1 flips) | — |

## 2-6. per design
| design | judges | ballots/pair | control false prefs per judge | panel false prefs (of 1) | position consistency per judge | vs in-session (of 14) | TIEs | finals changed (of 13) | gate E>=A (of 4) | $ total | $/pair |
|---|---|---|---|---|---|---|---|---|---|---|---|
| human | j_human | 1.0 | 0 | 0 | n/a | 7 | 6 | 5 | 1 | n/a | n/a |
| old | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | 11/14/9/14/11/14 | 11 | 4 | 3 | 1 | $1.92 | $0.137 |
| new | j1,j2,j3 | 2.0/2.0/2.0 | 0/0/0 | 0 | 13/14/9/14/13/14 | 10 | 2 | 3 | 1 | $1.94 | $0.138 |
| opus_new | j1 | 2.0 | 0 | 0 | 13/14 | 12 | 1 | 1 | 0 | $0.39 | $0.028 |

recorded verdicts: gate 0 of 4; in-session panel vs itself n/a

## unstable pairs (panel vote differs across designs)
- b1_pair_09 [afe4ch pcb E4_haiku vs E_haiku]: human=TIE, old=LEFT, new=LEFT, opus_new=LEFT
- b1_pair_10 [afe4ch pcb E4_sonnet vs A_sonnet]: human=LEFT, old=TIE, new=LEFT, opus_new=RIGHT
- b1_pair_11 [rp2040_min pcb E4_opus vs A_opus]: human=TIE, old=LEFT, new=LEFT, opus_new=LEFT
- b1_pair_13 [rp2040_min pcb E_opus vs E4_opus]: human=TIE, old=RIGHT, new=RIGHT, opus_new=RIGHT
- b2_pair_01 [daq_node pcb E vs E4]: human=TIE, old=RIGHT, new=RIGHT, opus_new=RIGHT
- b2_pair_03 [rp2040_min pcb E4_sonnet vs A_sonnet]: human=LEFT, old=RIGHT, new=RIGHT, opus_new=RIGHT
- b2_pair_12 [afe4ch pcb E4_sonnet vs E_sonnet]: human=TIE, old=TIE, new=RIGHT, opus_new=RIGHT
- b2_pair_13 [rp2040_min pcb E4_sonnet vs E_sonnet]: human=RIGHT, old=TIE, new=TIE, opus_new=RIGHT
