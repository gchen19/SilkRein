# Constraint floorplan against the author's placement and the default placer (#162)

The question: on real open-source boards, does placing by explicit costs (`floorplan/`) give boards that
route, with the bypass capacitors at their pins, and does it give the same board every time?
Results and what they do not show: `RESULTS.md`. The review behind it: `design/placement_review_162_2026-12-28.md`.

```
python fetch.py corpus                               # the boards of boards.json and boards_unseen.json, pinned
python bench.py corpus out mjuart human floorplan:0  # one board, any number of arms; rows go to out/rows.jsonl
```

Needs KiCad 10 (`kicad-cli`, and `/usr/bin/python3` with `pcbnew`) and `KICAD_ROUTING_TOOLS_DIR` as an
absolute path. No third-party board is kept in this repository.

| arm | placement |
|---|---|
| `human` | the author's own |
| `cascade`, `cascade_refine` | the default placer, without and with its refine step |
| `floorplan:<variant>` | the constraint floorplan, connectors held where the author has them |
| `floorplan_free:<variant>` | the same with nothing held; connectors go to an edge |
| `floorplan_brief:<variant>` | with the brief `briefs.json` has for the board |
| `loop:<variants>:<rounds>` | variants, then rounds aimed at the nets that failed, judged by the router; with the board's brief if it has one |

Every arm gets the same treatment: tracks and zones stripped, parts moved, ground poured, routed by
KiCadRoutingTools with the same options, zones refilled, `kicad-cli pcb drc`.

- **ILL**: the placement has shorts, overlaps or clearance errors the author's does not. It is not routed.
- **score**: signal connections left open, plus DRC errors beyond the author's unrouted board. Starved
  thermals are left out. Mask windows drawn on the board itself stay behind when parts move, so their
  errors are counted apart (`mask_art`) in every arm.
- **ground open**: pads the router's stitching pass left off the pour. A via closes each; it says little
  about the placement, so it is its own column.
- **decap**: median distance from a supply pin to the nearest capacitor on its rail; **loop**: pin to
  capacitor to the nearest ground pin of the chip (`decap_loop.py`, which shares no code with the placer).

The two default-placer arms get a board turned into a spec by `cascade_arm.py`: a rectangular outline and no
roles, no pin types and no declared `decouples`. A spec written by hand tells it more, so read those two
columns as the placer on a bare netlist.
