# mcu_decoupling_congestion — congested PCB fixture (driving spec)

The congested-board fixture the placement↔routing loop (`route_feedback.py`) and
the wide-net-escape work both needed (`design/pcb_pipeline_next_session_scope_2026-06-21.md`:
*"Shared need: a congested fixture … `mcu_decoupling_congestion` needs a spec authored"*).
Pairs with the recipe `kicad_mcp/authoring/recipes/library/mcu_decoupling_congestion.json`.

## What it is
A synthetic **QFN-32 MCU** (`value: "MCU"`, catalog footprint `QFN-32`) with **12
bypass caps** on `+3V3` and **4 IO pull-ups**. 17 parts. Not a datasheet part — a
deliberately congestion-limited board (good QFN peripheral pin escape, so route
failures come from **crowding**, not the package-bound pin escape that makes the
bq25622/tps corpus boards structural).

## Binding (verified)
`bind_recipe(parse_spec(spec), library_recipe("mcu_decoupling_congestion"))` →
**1 IC, 16 companions, 0 unresolved**: the `decouple` companion on `VDD` fans to
all 12 `C*` on `+3V3`; `pullup` companions resolve R1–R4 on IO0–3. Recipe pin_map
anchors `VDD→1`, `GND→2`; the recipe pours `GND` on `B.Cu`.

## Why it is congestion-bound (the point of the fixture)
It **ships economy 2-layer rules** (`board.design_rules`: default track **0.3 mm**,
clearance **0.25 mm** — hand-solder / cheap-fab class) on purpose. Measured with
`autorouter.routability.diagnose_routability` on the built+poured board:

| design rules | placement-bound nets |
|---|---|
| economy (0.3 / 0.25 — **shipped**) | **IO0, IO1, IO2, IO3** (4) |
| fine (0.2 / 0.15) | none (routes clean) |

So at realistic economy rules the IO pull-ups crowd the IO escape and KRT cannot
route IO0–3 → a real congested board for the loop to act on.

## Integration note for the route_feedback loop — FIXED
`route_feedback.py` used to **pin its KRT probe at grid 0.05 / clearance 0.15 /
track 0.2 mm** (`_PROBE_GRID_MM` etc., matched to the bq `.kicad_pro`). At those
fine rules this board routes clean, so the rule-blind loop **no-op'd** on it —
silently doing nothing on a whole class of economy-rule boards. `_resolve_probe_rules`
now reads clearance + track from the spec's `board` design rules
(`resolve_design_rules`), so the probe sees the geometry the autorouter will
actually route with. The grid stays pinned (routing resolution, not a fab rule),
and board-less specs (and bq25622) still resolve to 0.15/0.2 → byte-identical.
Guarded by `test_loop_engages_on_economy_rules_where_fine_probe_no_ops` +
`test_probe_rules_follow_economy_board_design_rules` in `tests/test_route_feedback.py`:
the loop now probes this board at 0.25/0.3 and surfaces IO0–3, with a control
that the fixed-fine probe still reads it clean.

## Build it
```
build_project(spec, out, project_name="mcu_decoupling_congestion",
              place_board=True, layout_recipes=["mcu_decoupling_congestion"])
```
The build prints a keepout/body-overlap warning (3–4 pairs) — that **is** the
crowding this fixture exists to expose; not a failure.

## Optional: a 4th trustworthy GOLD
This dir is also a home for a hand-authored `good_placement.kicad_pcb` (a 4th
trustworthy placement gold beyond bq25622/tps25810/tps61235). See
`design/hand_authored_pcb_golds_guide_2026-06-21.md` for the full procedure; this
one is synthetic (no datasheet) so the GOOD arrangement is judged by decap-to-pin
SI craft, not a datasheet figure.

## Files
- `spec.json` — the driving circuit (this fixture). Binds the recipe above.
- `good_placement.*` — **TODO (user)**: the hand-placed gold, if/when authored.
