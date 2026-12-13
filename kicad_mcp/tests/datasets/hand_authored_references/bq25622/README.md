# bq25622 — PCB placement reference (hand-authoring scaffold)

The genuine BQ25622RYKR buck-boost charger (WQFN-HR-18, 4-layer). The **2nd/3rd PCB-placement GOOD-board reference** (after tps61235),
proving the placement metric suite generalises beyond one part (kickoff Track B,
§B2 anti-Goodhart guard) — see
`design/placement_step4_parallel_sprint_kickoff_2026-06-14.md`.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor.
2. The 11 companions sit in a neutral **labeled grid palette** (ref + value
   on silk, ratsnest showing the nets), IC at top, generous Edge.Cuts, **no pours**.
3. Drag each part into the **datasheet-faithful** arrangement (SLUSE40 datasheet layout — hot loop PMID->SW->SYS tight, inductor by SW):
   tight clusters, correct orientation (each part's active pad toward its IC pin),
   abutments, column/chain structure. Your eyeball is the bar.
4. (Optional but ideal) route it + add the ground plane so it doubles as routing/SI
   ground truth, like the tps61235 board.
5. Save. `derive_gold` will measure it into the reference; the suite must rank it
   above the programmatic BADs.

## Files
- `good_placement.kicad_pcb/.kicad_sch/.kicad_pro` — the scaffold project.
- `spec.json` — the genuine datasheet circuit (regenerates the scaffold).

## Status
Scaffold generated 2026-06-14 (neutral palette). **GOOD placement: TODO (user).**

## The six dangling F.Cu escapes are deliberate — don't "fix" them (SR-1195)
`spec.json` models the power stage only, so U1's control/status pins (3 PG, 4 ILIM,
5 TS_BIAS, 6 TS, 7 QON, 10 STAT, 11 INT, 14 CE) are in no net. Five escape traces
and one via still run from them to the board's SW edge, where a host connector would
sit, and terminate free. DRC reports them as 5 `track_dangling` + 1 `via_dangling`
**warnings**; those counts are declared in `_GOLD_DRC_WARNINGS`
(`tests/test_corpus_pipeline.py`) and asserted exactly.

They used to carry no net at all (`(net "")` on the tracks, no `(net …)` on the
pads). Two netless items under one solder-mask aperture read as *different nets*, so
each escape "bridged" the pad it lands on — 6 phantom `solder_mask_bridge` ERRORS —
and the netlessness also blinded KiCad to a real 0.1182 mm PG↔ILIM gap against this
board's own 0.15 mm netclass. SR-1195 gave each pad and escape its pin's own net and
moved the PG break vertex 0.15 mm. Keep the nets: deleting them reintroduces both.

Also: DRC this board **in place**, so `good_placement.kicad_pro` is read. Detached,
KiCad applies its built-in 0.2 mm default and invents 19 clearance errors this board
does not have.
