# tps25810 — PCB placement reference (hand-authoring scaffold)

The genuine TPS25810RVCR USB-C source controller (RVC0020A). The **2nd/3rd PCB-placement GOOD-board reference** (after tps61235),
proving the placement metric suite generalises beyond one part (kickoff Track B,
§B2 anti-Goodhart guard) — see
`design/placement_step4_parallel_sprint_kickoff_2026-06-14.md`.

## Author the GOOD board
1. Open `good_placement.kicad_pro` in KiCad's PCB editor.
2. The 5 companions sit in a neutral **labeled grid palette** (ref + value
   on silk, ratsnest showing the nets), IC at top, generous Edge.Cuts, **no pours**.
3. Drag each part into the **datasheet-faithful** arrangement (SLVSD89 datasheet layout / typical application):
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
