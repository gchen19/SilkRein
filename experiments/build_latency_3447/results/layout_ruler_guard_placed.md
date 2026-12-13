# Layout-ruler guard: PASS

base `bd7c3a984d` x2 vs head `9d1d660367`; boards afe4ch, rp2040_min, rs485_node, daq_node; stages placed

Gate = the legality columns only. `base` lists every base run when they differ; a head value fails when it is above all of them. UNRESOLVED = worse than every base run on a column that depends on how far the router got, on a board where a route was cut off at its time budget: re-run on a quiet box (or with a larger --route-timeout-s) before believing it.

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
{"build": 23.2, "build_cpu": 47.0, "measure": 111.9, "measure_cpu": 301.3, "boards_measured": 8, "rows_shared": 8, "load_avg_1m": 14.2, "total": 135.1, "total_cpu": 348.4}
```

## Known blind spots

- No ruler measures crystal-to-MCU distance or connector-to-edge distance: a crystal moved 7 -> 15 mm or a header moved inboard changes no column here.
- The decoupling ruler reads the NEAREST capacitor per power pin: 0 of 3 planted decap moves on daq_node moved it (another capacitor on the rail is nearer).
- No craft column gates. A board that is legal and worse (jogs, vias, narrowed power, a cut ground return) passes; SR-2546 measured that no ruler tracks the blind panel.
- The DRC verdict is taken under each side's OWN .kicad_pro, so a change that lowers a rule's severity hides the errors it would have raised: read `rule_severities_changed`.
- `placed` cannot see a router regression; `routed` is one default route of four small boards, not the router bench (design/router_bench/). A route that finishes reproduces itself (identical copper 3 of 3 on all four boards, quiet box, SR-2796); a route cut off at its time budget does not (2026-11-16, load 60-140: 0/0/2, 42/37/28, 0/2/0, 65/56/54 unconnected), so on a cut-off board a small routed delta is noise.
