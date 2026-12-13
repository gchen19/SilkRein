# P0 — placement↔routing feedback loop (the structural unlock): first close

The scope doc's P0 (`design/pcb_layout_pipeline_scope_2026-06-20.md`): make
`diagnose_routability`'s placement-bound classification *drive* a placement
iteration instead of being a read-only score. This is the single change that
turns the four stages (extract → score → place → route) from tools-chained-by-
hand into one pipeline. **First closure landed** as
`kicad_mcp/authoring/pcb/route_feedback.py` + `tests/test_route_feedback.py`
(new files, additive — uncommitted on `pcb-pipeline-dev`).

## What it does
`refine_pcb_by_routability(pcb, circuit, ...)` — a greedy hill-climb whose
objective is the **real KRT probe**:

1. `diagnose_routability` on the emitted board → the `placement_bound` net set
   (boxed by static obstacles, not congestion — the actionable subset).
2. `offending_refs`: the movable parts to nudge — the failed-pad component →
   named blockers → other members of the placement-bound net. Ground nets and
   anchor ICs (≥ 8 pads) are excluded.
3. For each offending ref, try channel-opening moves (away from nearest
   neighbor, then axis kicks) at **escalating step sizes (0.5 → 1 → 2 mm)** —
   measured necessary: the bq25622 SYS net needs ~1 mm, a 0.5 mm nudge does
   nothing.
4. Commit a move **iff** the probe key `(n_placement_bound, unconnected_pads)`
   strictly improves **and** no courtyard overlap is introduced. Repeat until
   zero placement-bound nets or a local optimum.

The accept gate **is** the router probe — there is no proxy to game (cf. the
repeated proxy-trust misses in the sch_gd work). KRT's probe is deterministic,
so the loop and its tests are reproducible.

## Why file-level (not re-place + re-emit)
The placement-bound signal comes from the recipe's stamped copper/keepouts. A
bare `build_pcb` re-emit does **not** reproduce it (measured: genuine bq25622 =
2 placement-bound nets in the build_project pcb, **0** when re-emitted bare). So
the loop diagnoses and edits the *exact* board the router will see — it rewrites
the footprint-position `(at …)` in-file (pad/property local `(at …)` untouched;
input never mutated; result → `<stem>.route_refined.kicad_pcb`).

## Measured result — genuine bq25622 (intent placement)
| | placement-bound nets | unconnected pads |
|---|---|---|
| before | VPULL, **SYS** (2) | 2 |
| after  | VPULL (1) | 1 |

One accepted move: **L1 (inductor) +1 mm in x**, KRT-probe-validated → SYS
closed. DRC delta is **cosmetic only** (`silk_over_copper` +12,
`lib_footprint_issues` +11 — the categories `project_writer` already suppresses);
**no hard violation** (no clearance, courtyard-overlap, or short). L1's silk now
grazes pad copper.

**VPULL persists by design** — it's a fine-pitch IC-pad *escape* ("boxed by
neighboring pads + clearance"), a router/fanout job (KRT dogbone), not something
moving a passive can fix. The loop correctly leaves it and reports it honestly.

## Tests (`tests/test_route_feedback.py`, 5, ~17 s)
Pure (no KRT): `_set_footprint_at` moves only the anchor; `offending_refs`
excludes ground + anchor ICs. KRT-gated (skip if unavailable): loop closes SYS
on bq25622 by moving L1 (not U1); writes a parseable refined board with the full
footprint set + input untouched; deterministic across two runs. Green:
route_feedback 5, solar_charger regression 2, board_placer 34, datasheet_intent/
placement + diagnose + placer_api 60.

## Wired into `build_project` (2026-06-21)
`build_project(..., route_feedback=True)` (default **False** ⇒ no-op,
byte-identical). The loop runs in `_maybe_route_feedback` **after** `build_pcb`
emits the placed board (keepout context present) but **before** the
strategic-copper via stamps — so a moved part still gets its vias on the new
pads; the IC anchor never moves, so derived keepouts/DRU stay valid. Self-skips
when disabled, when `place_board=False`, or when KRT is unavailable (advisory —
a loop failure is caught and never sinks the build). Overwrites the build's own
pcb in place when a move is accepted; the delta is reported under
`result["layout_recipes"]["route_feedback"]`. Wired in both emit paths
(multi-sheet + single-sheet). Verified on bq25622: flag-on closes SYS (pb 2→1,
L1 moved) and reports the delta; flag-off has no `route_feedback` key.

## Hard-DRC guard (SHIPPED, default on)
`refine_pcb_by_routability(..., drc_guard=True)`: before committing a
routability-improving move, run kicad-cli DRC and **reject it if it adds an
actionable violation** — anything outside `_DRC_IGNORE` (`silk_over_copper`,
`lib_footprint_issues`, `silk_overlap`, `via_dangling`, `track_dangling`: the
cosmetic categories the build already suppresses + unrouted-board noise). DRC
runs **only on would-commit candidates** (≈one per accepted move), so the cost
is small; degrades to off if kicad-cli is unavailable. Verified: the bq SYS move
adds only cosmetic silk → admitted (`drc_rejected=0`); a move adding a real
clearance/overlap/short would be vetoed. `drc_rejected` is reported.

## Validation across recipes (KRT probe = the oracle, no new ground truth)
- **bq25622** — 1 placement-bound net closeable (SYS, by L1) → the positive case.
- **tps61235**, **adp5052** — **0 placement-bound nets** on the emitted board →
  the loop correctly **no-ops** (0 iterations, no false moves). This is the
  important safety property: the loop acts only when there's a real boxed net.
- `mcu_decoupling_congestion` not run — it's a recipe with no driving spec.

## Rotation moves — MEASURED NEGATIVE, not shipped
Rotating the residual VPULL pull-ups (R1/R2) by 90/180/270° never closes VPULL
(it's a fine-pitch IC-pad *escape* — a fanout-via job, not a passive re-orient),
and R2 at 180/270° just *relocates* the boxed net to SCL (same count, different
net). No rotation closes a net translation can't. Per measured-negative→revert
discipline, rotation is **not** added to the move set.

## Full pour/via flow confirmation (Goodhart check, 2026-06-21)
After the FR-routed companion (`scripts/preview_wiring.py --route`) showed a
KRT-proxy-vs-FR **disagreement** on the *bare* bq25622 build (KRT "closes" SYS by
moving L1, but FR still leaves SYS unrouted), the disagreement was re-checked on
the **real shipping route** — the `test_fidelity_board_wires_up` pipeline:
bq25622_golden + PGND pours (In1.Cu+B.Cu) + wide/return vias + inner links +
Freerouting(passes=25) + refill.

| build | route_feedback | unconnected (total / signal) | error DRC |
|---|---|---|---|
| golden, full flow | off | 1 / 1 | 0 |
| golden, full flow | on  | 1 / 1 (loop **no-op**, pb []→[]) | 0 |

**Verdict: no Goodhart issue on the real route.** On the golden build (the one
that actually routes, to floor 1) KRT finds **0 placement-bound nets**, so the
loop makes **no move** — route_feedback=True leaves the real route unchanged. The
earlier disagreement was an artifact of the **bare "bq25622" build (no pours)**,
which is not how bq routes.

**Actionable lesson:** the KRT placement-bound proxy is sensitive to the board's
copper context — it flags SYS on the pourless build but not on the poured one. So
the loop (and any KRT-proxy placement decision) must run on the board **as it
will actually route** (recipe pours/copper present), not a stripped build. For bq
the loop is correctly inert on the real board. To find boards where the loop
genuinely improves the *real* route, test recipes whose **poured** placement
still has placement-bound nets (e.g. a congested fixture like
`mcu_decoupling_congestion`, which needs a spec authored). Conclusion: do NOT add
an FR-corroboration gate yet — the premise (loop firing on the real board)
doesn't hold for the boards we have.

## Congestion fixture — where the loop fires on the real route (2026-06-21)
`tests/datasets/route_feedback/mcu_congestion.spec.json` + the test
`test_congestion_fixture_fires_the_loop_on_the_real_poured_route`: a QFN-32 MCU +
12 decaps + 4 IO pull-ups on a tight 15×15 2-layer board, GND poured on B.Cu
(built via the `mcu_decoupling_congestion` recipe). **This is the board where the
loop fires on the real (poured) route** — KRT finds **+3V3, IO0, IO3
placement-bound** (vs bq25622_golden which is clean → no-op). The test asserts
the loop fires (placement-bound before non-empty, GND actually poured) and never
worsens it.

But the loop **does not relieve this congestion**: it's *distributed* — measured
(18×18) **0 of 56 single-part moves improve the KRT key, 105 overlap-blocked**.
The wiring render (`scripts/preview_wiring.py --spec … --recipe
mcu_decoupling_congestion`) shows why: the placer **columns all 12 caps far from
U1's power pins**, so +3V3/IO are boxed by long crossing nets — a *structural*
mis-placement (the whole cap fan is in the wrong place), not an isolated boxed
pin like bq's SYS that one L1 move closed. **The next lever is multi-part /
cluster moves** (relocate the cap fan around the IC), or fixing the placer's
intent fan-out so the caps land near their pins in the first place — a single
greedy translate cannot.

## Root-cause fix (b): fan decaps across the IC's power pins (2026-06-21)
The congestion render showed the placer **columns all 12 VDD caps far from U1's
power pins**. Root cause is upstream, in the **binder**: a single `decouple`
companion spec fans to all N caps on the net, but `_assign_companion_anchor` only
spreads across pins when there are multiple *specs* (the LT8640 case) — so the
single-spec fan anchored **all 12 caps to `pins[0]` (pin 1)**. The placer then
piled them into a column 3–13 mm from 3 of the 4 power pins (1, 8, 17, 24).

Fix — **opt-in** `Companion.fan_across_pins` (schema) + `_distinct_edge_pins` +
per-ref pin distribution in `bind_recipe` (binder): when set, a single-spec fan
of >1 cap on a net spanning >1 distinct package edge distributes the caps
round-robin across those edge-pins (each with its edge hint). The
`mcu_decoupling_congestion` recipe opts in; **every other recipe is byte-identical
with the flag off** (verified: bq25622/tps61235/adp5052 decap anchors unchanged —
crucially tps61235's VOUT bulk still anchors to pin 9, not redistributed without
route+golden re-validation).

Distribution is **per-pin** (`_net_pins_with_edges` returns every IC pin on the
net, round-robin) — one anchor per power pin so each gets its own share, not
per-edge (which collapsed pins 1,8→W and 17,24→E onto two anchors). Measured on
the congestion fixture:
| | decap ic_pin split | mean cap→VDD pin | placement-bound |
|---|---|---|---|
| before (pin_map pin 1 only) | 12 on pin 1 | ~6 mm (max 13) | +3V3, IO0, IO3 (3) |
| per-edge fan (2 anchors) | 6 on 1 / 6 on 17 | 3 mm (max 6) | +3V3, IO1 (2) |
| **per-pin fan (4 anchors)** | **3 each on 1/8/17/24** | 4 mm (max 6) | **none (0)** |

Per-pin **clears the congestion entirely** — the real poured placement comes back
**0 placement-bound**, so the route-feedback loop is now a no-op on it (like
bq25622_golden). This is the *upstream* fix the render pointed to: fixing the
placement (decaps fanned to every power pin) beats any post-hoc cluster move in
the loop. The mean cap→pin distance ticks 3→4 mm because caps now reach the far
corner pins 8/24 — but that's *more* datasheet-correct (every power pin gets
local decoupling) and routability (placement-bound) is what matters. The recipe's
`max_dist_mm=1.0` stays aspirational (3 0603/0805 caps can't physically sit within
1 mm of one QFN pin; min achieved 1.9 mm). Regression: bind byte-identical
(flag-off — bq25622/tps61235/adp5052 unchanged), route_feedback suite,
solar_charger + intent + placement + bq genuine.

**Broader implication:** once the placer fans decaps correctly, the congestion
vanishes and the loop has nothing to do — consistent with bq's golden build (0
placement-bound). The route-feedback loop's value is a *backstop* for residual
boxed pins; the higher-leverage fix is correct placement upstream.

## Generalization: default-on decap fan (2026-06-21)
Promoted the fan from the per-recipe `fan_across_pins` opt-in to **default-on for
the `decouple` role** in the binder. Any multi-power-pin IC with decoupling now
fans automatically — no recipe flag.

**Where the fan must live — measured.** Tried generalizing it in the *intent
objective* (`build_intent_plan` distributing proximity targets across the net's
pins): **ineffective** — with the binder anchoring all 12 MCU caps to pin 1, the
intent-plan fan left mean cap→pin at 5.8 mm and placement-bound at 3 (no change).
The fan's real lever is the binder's `ic_pin` feeding the **deterministic
cascade** that places the caps; the intent objective's proximity term is too weak
to relocate caps the cascade already columned. So the fan stays in the binder;
the (reverted) `build_intent_plan` change is documented there as a dead end.

**Golden-safe by role.** Default-on is scoped to `decouple` because no
gold-pinned recipe has a decouple group on a multi-pin net (verified: bq25622
PMID, adp5052 PVINx are single-pin; tps61235 VIN is a single cap). The one
multi-pin gold fan — tps61235's VOUT **bulk** (3 caps, pins 9+6) — is a different
role and stays untouched (`fan_across_pins` remains an explicit opt-in for
`bulk`/other roles, since redistributing a tuned bulk group needs route + golden
re-validation first). Verified: bq25622/tps61235/adp5052 binds byte-identical;
the MCU fans without any flag → placement-bound 0; route_feedback 10,
datasheet_intent + placement + side_fidelity + bq genuine + solar 85.

## Next (this loop)
- Hand VPULL-class IC-pad escapes to the **fanout/dogbone path** (KRT thread) —
  the loop's residual is exactly the router's job, not placement's.
- Validate on a genuinely congested fixture once one has a spec
  (`mcu_decoupling_congestion` needs one authored).
- **Validate on more recipes** (tps61235, adp5052, mcu_decoupling_congestion) —
  needs each spec; bq is the first, not the proof of generality.
- **Hand off VPULL-class escapes** to the fanout/dogbone path (KRT thread) — the
  loop's residual is exactly the router's job.
