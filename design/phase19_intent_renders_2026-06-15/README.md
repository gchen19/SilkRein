# Intent-realizer result renders — tps61235_2layer (Phase 19, SR-65)

Review artifacts for the datasheet-faithful intent placement now shipped on the
`tps61235_2layer` recipe (selective tightness knob, `intent_gap_mm=2.0`). All are
zone-stripped (F.Cu + courtyards) for legibility.

| file | what it shows |
|---|---|
| `1_good_reference.png` | the hand-authored GOOD board — the datasheet-faithful target |
| `2_intent_placement_shipped.png` | the SHIPPED intent placement: VOUT caps tight north, **L1 (inductor) tight against the IC west**, the high-Z taps (FB/EN/CC resistors) spread east for routing room |
| `3_intent_routed_floor0.png` | the same board **routed to floor 0** on Freerouting 2.2.4 (0 unconnected, 0 DRC) — FB connects |
| `4_tight_intent_did_not_route.png` | the over-tight intent (uniform `gap=0.3`) for contrast — it wins M1–M4 but crowds the FB divider so the router can't finish it (SR-65) |

Suite at the shipped placement: M1 1.49 / M2 3.64 / M3 1.0 / M4 1.0 — beats the D1
baseline (2.66 / 5.15) AND routes. Both `@freerouting` capstones pass (Java 25).
