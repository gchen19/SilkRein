# Layout-ruler guard: FAIL

base `488898b28a` x2 vs head `f1b03c659d`; boards afe4ch, rp2040_min, rs485_node, daq_node; stages routed

Gate = the legality columns only. `base` lists every base run when they differ; a head value fails when it is above all of them.

## Legality (gates)

| board | stage | unconnected | drc_errors | violations | courtyard_overlaps | pad_conflicts | verdict |
|---|---|---|---|---|---|---|---|
| afe4ch | routed | 0 -> 2 **FAIL** | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **fail** — base1: the route hit its time budget (a partial board; load-dependent); base2: the route hit its time budget (a partial board; load-dependent); head: the route hit its time budget (a partial board; load-dependent) |
| rp2040_min | routed | 42/37 -> 28 | 0/1 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — base1: the route hit its time budget (a partial board; load-dependent); base2: the route hit its time budget (a partial board; load-dependent); head: the route hit its time budget (a partial board; load-dependent) |
| rs485_node | routed | 0/2 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — base1: the route hit its time budget (a partial board; load-dependent); base2: the route hit its time budget (a partial board; load-dependent); head: the route hit its time budget (a partial board; load-dependent) |
| daq_node | routed | 65/56 -> 54 | 0 -> 0 | 0 -> 0 | 0 -> 0 | 0 -> 0 | **pass** — base1: the route hit its time budget (a partial board; load-dependent); base2: the route hit its time budget (a partial board; load-dependent); head: the route hit its time budget (a partial board; load-dependent) |

## Craft (reported, never gated)

| board | stage | column | base | head | delta | floor | reading |
|---|---|---|---|---|---|---|---|
| rp2040_min | routed | `craft.vias` | 71 | 79 | 8 | 7.1 | worse |
| rp2040_min | routed | `craft.pads_not_escaped` | 20 | 11 | -9 | 2 | better |
| rp2040_min | routed | `craft.track_mm` | 1177.73 | 1469.95 | 292.226 | 117.773 | worse |
| rp2040_min | routed | `plane.coverage` | 0.3805 | 0.2523 | -0.1282 | 0.0702 | worse |
| rp2040_min | routed | `plane.crossings` | 86 | 145 | 59 | 19 | worse |
| rp2040_min | routed | `ampacity.over_budget_nets` | 2 | 3 | 1 | 0 | worse |
| rp2040_min | routed | `ampacity.over_budget_segments` | 52 | 97 | 45 | 32 | worse |
| daq_node | routed | `craft.decap_path_none` | 13 | 12 | -1 | 0 | better |
| daq_node | routed | `craft.pads_not_escaped` | 30 | 13 | -17 | 14 | better |
| daq_node | routed | `plane.coverage` | 0.7128 | 0.6564 | -0.0564 | 0.05 | worse |
| daq_node | routed | `ampacity.over_budget_segments` | 100 | 126 | 26 | 13 | worse |

85 craft cells within their floor (see report.json).

## Noise (base against base, this run)

- afe4ch@routed: `craft.track_mm` 1.74, `craft.vias` 2, `plane.coverage` 0.0237, `plane.crossings` 6
- rp2040_min@routed: `ampacity.min_width_mm` 0.098, `ampacity.over_budget_segments` 32, `craft.corners_90` 4, `craft.decap_path_none` 9, `craft.pads_not_escaped` 2, `craft.track_mm` 49.467, `craft.vias` 1, `craft.vias_foreign_under_parts` 1, `plane.coverage` 0.0702, `plane.crossings` 19, `veto.drc_errors` 1, `veto.unconnected` 5
- rs485_node@routed: `craft.off_angle_segments` 2, `craft.track_mm` 5.218, `craft.vias` 2, `veto.unconnected` 2
- daq_node@routed: `ampacity.over_budget_nets` 1, `ampacity.over_budget_segments` 13, `craft.corners_90` 2, `craft.pads_not_escaped` 14, `craft.track_mm` 330.546, `craft.vias` 22, `craft.vias_foreign_under_parts` 1, `plane.coverage` 0.0482, `plane.worst_coverage` 0.0227, `veto.unconnected` 9

## Wall time

```
{"build": 0.0, "build_cpu": 0.0, "route": 960.6, "route_cpu": 939.9, "measure": 42.6, "measure_cpu": 122.3, "boards_measured": 16, "rows_shared": 0, "load_avg_1m": 67.9, "total": 1003.3, "total_cpu": 1062.3}
```

## Known blind spots

- No ruler measures crystal-to-MCU distance or connector-to-edge distance: a crystal moved 7 -> 15 mm or a header moved inboard changes no column here.
- The decoupling ruler reads the NEAREST capacitor per power pin: 0 of 3 planted decap moves on daq_node moved it (another capacitor on the rail is nearer).
- No craft column gates. A board that is legal and worse (jogs, vias, narrowed power, a cut ground return) passes; SR-2546 measured that no ruler tracks the blind panel.
- The DRC verdict is taken under each side's OWN .kicad_pro, so a change that lowers a rule's severity hides the errors it would have raised: read `rule_severities_changed`.
- `placed` cannot see a router regression; `routed` is one default route of four small boards, not the router bench (design/router_bench/).

