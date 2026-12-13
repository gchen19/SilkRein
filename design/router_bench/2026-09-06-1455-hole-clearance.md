# Router bench record — 2026-09-06 (evening): the copper-to-hole gap, every knob measured (SR-1455)

**Measured:** 2026-09-06 17:00–19:30 PDT, KRT **0.22.0** (`references/KiCadRoutingTools`,
fork branch `silkroute-0.22`), `py_router/route.py --overwrite --grid-step 0.05 --max-ripup 8
--escalation board` plus the arm's knob, on the **same stamped pre-route boards** as the
morning bench (`2026-09-06.md` §2), graded by `kicad-cli pcb drc` in place after a zone
refill against the **original** `.kicad_pro`. **Rows:** `2026-09-06-1455-hole-clearance-arms.jsonl`
(`errors` by type; `pre_errors` is the pre-route baseline; `m5_key_net` = open nets +
net-new errors).

⚠ KRT rewrites the sibling `.kicad_pro` to the floors it routed at — including
`min_hole_clearance` **to its copper clearance** (0.15). Graded against that rewritten file
every arm below reads clean. The original project is restored before grading here; the
first pass of this sweep was thrown away for exactly that reason.

## The arms

Cells are `hole_clearance errors / open nets`. `—` = not run.

| arm | tps61235 | adp5052 | tps65263 | bq25622 | tps546c23 | lmr33630 | max38641 |
|---|---|---|---|---|---|---|---|
| base | 3 / 0u | 16 / 3u | — | — | — | — | — |
| declared_hole_0.25 | 3 / 0u | 16 / 3u | 4 / 6u | 0 / 1u | — | — | — |
| m1.2 | 3 / 0u | 16 / 3u | — | — | — | — | — |
| m1.5 | 3 / 0u | 16 / 3u | — | — | — | — | — |
| ring0.1 | 3 / 0u | 17 / 3u | 4 / 6u | — | — | — | — |
| ring0.125 | 3 / 0u | 15 / 3u | 4 / 6u | — | — | — | — |
| c0.175 | 0 / 0u | 12 / 3u | — | — | — | — | — |
| c0.2 | 2 / 0u | 7 / 3u | — | — | — | — | — |
| c0.225 | 2 / 0u | 3 / 3u | 4 / 4u | — | — | — | — |
| c0.25 | 5 / 0u | 4 / 3u | 15 / 5u | — | — | — | — |
| v0.7 | 5 / 0u | 17 / 3u | — | — | — | — | — |
| nc0.225 | 0 / 1u | 0 / 6u | 0 / 6u | 0 / 4u | 0 / 6u | 0 / 0u | 0 / 0u |
| nc0.25 | 0 / 2u | 0 / 8u | 0 / 8u | — | — | — | — |

Arms: `base` = `--escalation board` alone. `declared_hole_0.25` = `rules.min_hole_clearance:
0.25` written into the staged project. `m1.x` = `--routing-clearance-margin`. `ringX` =
`rules.min_via_annular_width` raised to X in the staged project. `cX` = `--clearance X`
(the Default class). `v0.7` = `--via-size 0.7`. `ncX` = `--net-clearances <file>` mapping
**every** net to X, plus `--clearance X`.

## What it settles

1. **Every graze is a 0.45/0.3 via (0.075 ring) laid by KRT's via-in-pad clamp**, parked at
   exact class clearance (0.15 mm) from foreign copper. KiCad measures copper → hole edge,
   so the drill sits `0.25 − 0.075 − 0.15 = 0.025 mm` inside the rule; actuals 0.225–0.245.
   (tps61235: `Pad 2 [SW] of U1 ↔ Via [VOUT] 0.45/0.3`; adp5052: 8 × 0.225 exactly.)
2. **KRT reads `min_hole_clearance`** (`obstacle_map.resolve_hole_clearance`) **but applies it to
   NPTH walls only** (`routing_config.hole_clearance`'s own comment). Declaring it changes
   nothing. Its `--routing-clearance-margin` is inert on this class. The via-in-pad clamp
   derives its own ring floor and ignores the board's `min_via_annular_width` (0.10 and 0.125
   declared, 0.45/0.3 laid regardless). A wider Default `--clearance` is non-monotonic: it
   re-routes, and the non-Default classes keep 0.15.
3. **A per-net clearance map at `hole_clearance − ring floor + grid_step` = 0.225 mm removes
   every graze on every board**, and improves the M5 key wherever grazes existed: tps61235
   3 → 1, adp5052 19 → 6, tps65263 10 → 6. It costs open nets where there were none:
   **bq25622 1 → 4** (the board KRT beats Freerouting on), tps546c23 7 → 6, lmr33630 and
   max38641 unchanged. So it ships **opt-in**:
   `KiCadRoutingToolsBackend.route_pcb(..., options={"hole_clearance_guard": True})`, and
   every KRT result carries `stats["hole_clearance_risk"]` — the vias whose ring is thinner
   than `hole_clearance − clearance` — so a caller sees when to switch it on.
4. The bench now flags a **rule canary** (`scripts/router_bench.py`): a KRT row reporting
   `failed: 0` while DRC in place adds errors is a failure of the run, never a pass.
5. Our own project files now declare `min_hole_clearance` (KiCad's implicit 0.25) so the
   rule is visible to any router that reads the project — correct, and measured to be
   insufficient for KRT ≤ 0.22 on its own (item 2).

The upstream fix is in the obstacle model: apply copper-to-hole to via drills with the
standoff `max(clearance, hole_clearance − ring)`, read `hole_clearance` as KiCad's 0.25
default when the key is absent (not the 0.20 fab floor), and stop the writeback from
lowering `min_hole_clearance` to the copper clearance. Reported on the fork
(gchen19/KiCadRoutingTools) with these boards.

## Re-run

```bash
# any KRT checkout; boards from the morning bench's --work dir (pre.kicad_pcb + .kicad_pro)
cd <krt>; .venv/bin/python py_router/route.py <copy>.kicad_pcb --overwrite --grid-step 0.05 \
    --max-ripup 8 --escalation board [--net-clearances nets.json --clearance 0.225]
cp <original>.kicad_pro <copy>.kicad_pro          # restore BEFORE grading
kicad-cli pcb drc --severity-error --format json -o out.json <copy>.kicad_pcb   # after a refill
```
