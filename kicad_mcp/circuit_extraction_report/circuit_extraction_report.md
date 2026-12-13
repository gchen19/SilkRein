# Phase 11 circuit-extraction report (live)

Scored 14/14 parts.

## Overall
- mean score: **0.643**
- mean connectivity F1 (refdes-strict): **0.568**
- mean connectivity F1 (topology, refdes-agnostic): **0.678**
- mean net Jaccard: 0.664
- mean part-type F1: 0.922
- mean value accuracy: 0.59
- tokens: in 124,558 / out 35,674 / cache-read 59,111

## By tier

| tier | n | mean score | mean conn F1 | mean conn F1 (topo) |
|------|---|-----------|--------------|---------------------|
| tier_a_canonical | 4 | 0.841 | 0.782 | 0.782 |
| tier_b_switchers | 5 | 0.504 | 0.408 | 0.616 |
| tier_c_hard | 5 | 0.625 | 0.558 | 0.657 |

## Per part

| part | tier | topology | score | conn F1 | conn F1 (topo) | net jacc | part F1 | value | unmatched GT nets |
|------|------|----------|-------|---------|----------------|----------|---------|-------|-------------------|
| AMS1117-3.3 | tier_a_canonical | ldo_fixed | 0.76 | 0.6 | 0.6 | 0.833 | 1.0 | 1.0 | — |
| TLV70033 | tier_a_canonical | ldo_fixed | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | — |
| MCP73831 | tier_a_canonical | charger_linear | 0.698 | 0.606 | 0.606 | 0.606 | 0.923 | 0.75 | VIN |
| MT3608 | tier_a_canonical | boost | 0.904 | 0.923 | 0.923 | 0.95 | 1.0 | 0.75 | — |
| TPS54331 | tier_b_switchers | buck_nonsync | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | — |
| LMR33630 | tier_b_switchers | buck_sync | 0.25 | 0.069 | 0.805 | 0.289 | 0.9 | 0.143 | — |
| TPS61235P | tier_b_switchers | boost | 0.456 | 0.371 | 0.371 | 0.55 | 0.667 | 0.5 | CC |
| TPS63020 | tier_b_switchers | buck_boost | 0.532 | 0.495 | 0.495 | 0.684 | 0.889 | 0.286 | — |
| LM317 | tier_b_switchers | ldo_adjustable | 0.282 | 0.103 | 0.41 | 0.271 | 0.769 | 0.333 | — |
| LM2662 | tier_c_hard | charge_pump | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | 1.0 | — |
| BQ24074 | tier_c_hard | charger_powerpath | 0.647 | 0.536 | 0.609 | 0.632 | 1.0 | 0.625 | TMR |
| TPS62840 | tier_c_hard | buck_sync | 0.2 | 0.0 | 0.114 | 0.273 | 1.0 | 0.0 | — |
| TPS61088 | tier_c_hard | boost | 0.74 | 0.812 | 0.812 | 0.934 | 0.933 | 0.333 | — |
| TPS65263 | tier_c_hard | pmic_triple_buck | 0.536 | 0.44 | 0.75 | 0.28 | 0.827 | 0.533 | V7V, FB1, N_COMP2 |
