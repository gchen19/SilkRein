# Layout-ruler guard: PASS

base `488898b28a` x2 vs head `488898b28a`; boards afe4ch, rp2040_min, rs485_node, daq_node; stages placed

Gate = the legality columns only. `base` lists every base run when they differ; a head value fails when it is above all of them.

## Legality (gates)

| board | stage | unconnected | drc_errors | violations | courtyard_overlaps | pad_conflicts | verdict |
|---|---|---|---|---|---|---|---|
| afe4ch | placed | n/a | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — head board identical to base |
| rp2040_min | placed | n/a | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — head board identical to base |
| rs485_node | placed | n/a | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — head board identical to base |
| daq_node | placed | n/a | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — head board identical to base |

## Craft (reported, never gated)

No craft column moved past its floor.

28 craft cells within their floor (see report.json).

## Noise (base against base, this run)

Every gated and reported column was identical across the base runs.

## Wall time

```
{"build": 117.8, "build_cpu": 55.3, "measure": 308.6, "measure_cpu": 332.1, "boards_measured": 8, "rows_shared": 8, "load_avg_1m": 91.5, "total": 426.6, "total_cpu": 387.4}
```

## Known blind spots

- No ruler measures crystal-to-MCU distance or connector-to-edge distance: a crystal moved 7 -> 15 mm or a header moved inboard changes no column here.
- The decoupling ruler reads the NEAREST capacitor per power pin: 0 of 3 planted decap moves on daq_node moved it (another capacitor on the rail is nearer).
- No craft column gates. A board that is legal and worse (jogs, vias, narrowed power, a cut ground return) passes; SR-2546 measured that no ruler tracks the blind panel.
- The DRC verdict is taken under each side's OWN .kicad_pro, so a change that lowers a rule's severity hides the errors it would have raised: read `rule_severities_changed`.
- `placed` cannot see a router regression; `routed` is one default route of four small boards, not the router bench (design/router_bench/).
