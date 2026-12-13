# Ralph loop — SR-337: placement intent (density + edge connectors)

Design-heavy: adds a user-facing `placement_prefs` block to the spec and
teaches the PCB placer two intents. Run AFTER the SR-320 emitter arc merges
(edge-connector placement is far more meaningful with real header footprints).

Paste this in a fresh session on a clean `main` checkout:

```
/ralph-loop "You are implementing GitHub issue SR-337 in the SilkRoute repo (kicad_mcp). Work on branch feat/337-placement-intent (create off origin/main if missing; else continue). Track progress in design/ralph/PROGRESS_337.md — read it FIRST every iteration, update before you stop.

CONTEXT: read `gh issue view 337` once, plus SR-336 and SR-308 for the interactions it names. Today placement is decided silently (place_board / placement='cascade'|'global' are algorithm knobs, not intent knobs). Goal: a board-level `placement_prefs` spec block — {density: 'compact'|'spaced', silk_room: bool, edge_connectors: [refs], keep_together: [[refs]]} — plus per-part role {'role': 'edge_connector', 'edge': 'left|right|top|bottom'}. Explore kicad_mcp/authoring/pcb_writer.py and the placement code (place_board, cascade/global placers) FIRST and write a one-page plan of where each pref hooks in to PROGRESS_337.md before coding. Decompose-and-conquer; commit per green milestone.

MILESTONES (in order):
1. Spec plumbing: parse placement_prefs + per-part role/edge into the circuit model with validation (unknown refs in edge_connectors/keep_together -> clear error). Default absent = current behavior.
2. Silent-default warning: when no density pref is given, build_pcb/build_project result warnings state the default chosen (e.g. 'placement density not specified; using compact — set placement_prefs.density'). Cheap, ship early.
3. density='spaced' / silk_room: inflate effective courtyard clearance during placement so parts get room for ref/value/pin silk (pick the inflation from existing silk text size constants; document it). Verify DRC silk_overlap stays clean on a labeled board (pairs with SR-336's silk pin labels if merged) and board area grows sanely vs compact.
4. edge_connectors / role=edge_connector: pin those parts to the requested (or nearest) Edge.Cuts boundary, oriented pads-outward, BEFORE the general placer runs; the placer treats them as fixed. Verify with a breakout fixture: header lands on the edge, autoroute still completes, DRC clean.
5. keep_together: feed adjacency groups into the placer's existing affinity machinery (decoupler-following already exists — reuse, don't duplicate).
6. End-to-end fixture + pytest per pref: compact-vs-spaced area/clearance assertions, edge-connector on-boundary assertion (footprint bbox touches Edge.Cuts within tolerance, pads face outward), keep-together max-distance assertion, no-prefs byte-stability or at least behavior-stability for existing fixtures + tests/test_solar_charger_regression.py.
7. Render + eyeball: python kicad_mcp/scripts/review_board.py on the breakout fixture for compact vs spaced; save renders per the render-outputs convention (kicad_mcp/renders/pcb/<date>/<label>/ via category_render_dir); note observations in PROGRESS_337.md.
8. PR to main via gh pr create: 'placement: user-facing intent — density, silk room, edge connectors, keep_together', body 'Closes SR-337' + summary + renders + test evidence. Commits author as George Chen, NO Claude attribution trailers. No sch_gd gate train (PCB-side); state so in the PR.

When the PR is open and tests are green, output <promise>PLACEMENT INTENT COMPLETE</promise>." --completion-promise "PLACEMENT INTENT COMPLETE" --max-iterations 15
```
