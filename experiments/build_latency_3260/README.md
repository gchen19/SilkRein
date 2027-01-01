# SR-3260 — where `build_project` spent the paid panel's time

In 24 paid agent-eval runs (`experiments/wide_panel_3209_opus_run/`,
`experiments/panel_fixes_rerun_3209/`) `build_project` was 92 calls and 7,198 s of
9,512 s tool time. This folder replays the slowest of those calls with a stage timer.

Measured 2026-12-06 at `origin/main` @ 8a01d3c30 on the 12-core / 24-thread box, one
process at a time. The box was **not** idle: load 36-55 for the first half of run 1,
4-9 for the second half and the first three cases of run 2, 13-40 for the rest. Every
row carries its load; CPU seconds (user+sys, kicad-cli children included) are beside
wall seconds.

## What was replayed

`index_builds.py` pairs each `build_project` row of a run's `calls.jsonl` with its
arguments in `transcript.jsonl` (`builds_index.json`, all 92). `extract_cases.py`
cuts seven chains out of it (`cases/`): every build the run made into one `out_dir`
up to the slow or refused one, 16 builds. A chain is replayed in order in one fresh
process and one fresh directory, because `preserve_edits` reads what the previous
build left and the server's memos carry over; no tool between the builds wrote the
schematic. The panel ran revisions 0a53dcb9e and a60fee6ff; the replay is on main.

`replay.py` times named functions with plain timers (cProfile triples these builds):
exclusive *phases* that add up to the build, and inclusive *probes* per `_stage_*`.
`report.py` writes `results/TABLE.md` (every row, every group) and
`results/COMPACT.md` (below). `plain_time.py` is the same replay with no
instrumentation, for running on another revision.

## The split

| case #build | parts, pins | eval wall s | run1: load, CPU s | run2: load, CPU s | passes | sweep | orient gate | rescue+ship | emitted build | board+scans | outcome |
|---|---|---|---|---|---|---|---|---|---|---|---|
| ne555_pwm_tht #0 | 9, 27 | 64.7 | 36→37, 103 | 7→6, 39 | 42 | 91 % | 38 % | 3 % | 5 % | 1 % | ok |
| connector_constrained #0 | 10, 46 | 108.0 | 39→36, 129 | 6→5, 52 | 17 | 84 % | – | 6 % | 9 % | 1 % | ok |
| connector_constrained #1 | 11, 48 | 371.1 | 36→42, 601 | 5→4, 266 | 56 | 87 % | 78 % | 9 % | 3 % | – | ok |
| connector_elicited #0 | 9, 45 | 264.7 | 42→37, 513 | 4→4, 276 | 44 | 94 % | 43 % | 3 % | 3 % | – | ok |
| connector_elicited #1 | 11, 49 | 440.8 | 37→24, 981 | 4→19, 713 | 54 | 93 % | 67 % | 5 % | 2 % | – | ok |
| buck_5v_2a #0 | 17, 42 | 407.5 | 26→19, 802 | 20→40, 672 | 93 | 88 % | 79 % | 6 % | 6 % | – | ok |
| respin_change_request #0 | 9, 43 | 114.5 | 19→22, 106 | 38→24, 138 | 28 | 59 % | 9 % | 35 % | 5 % | 1 % | ok |
| respin_change_request #1 | 10, 45 | 454.9 | 22→10, 564 | 24→14, 632 | 56 | 86 % | 77 % | 9 % | 5 % | – | ok |
| respin_change_request #2 | 10, 45 | 228.0 | 10→8, 187 | 14→15, 254 | 40 | 96 % | 23 % | 1 % | 3 % | – | REFUSED net merge |
| usb_hs_si #0 | 20, 104 | 45.7 | 8→8, 61 | 15→14, 78 | 1 | – | – | – | 98 % | 1 % | ok |
| usb_hs_si #1 | 20, 104 | 47.4 | 8→8, 63 | 14→16, 60 | 1 | – | – | – | 98 % | 1 % | ok |
| usb_hs_si #2 | 20, 104 | 44.2 | 8→9, 65 | 16→13, 52 | 1 | – | – | – | 98 % | 2 % | ok |
| usb_hs_si #3 | 21, 106 | 484.2 | 9→7, 342 | 13→18, 492 | 11 | 72 % | – | 12 % | 16 % | – | ok |
| soc_bringup_straps #0 | 34, 112 | 169.7 | 7→6, 179 | 17→22, 261 | 111 | 79 % | 19 % | 14 % | 5 % | 1 % | ok=false |
| soc_bringup_straps #1 | 34, 112 | 244.2 | 6→6, 183 | 22→17, 228 | 111 | 81 % | 19 % | 14 % | 4 % | 1 % | ok=false |
| soc_bringup_straps #2 | 34, 112 | 112.0 | 6→6, 91 | 17→15, 108 | 109 | 62 % | 31 % | 26 % | 11 % | 1 % | REFUSED strict_wire_on_pin |

*passes* — full runs of the sch_gd pipeline. *sweep* — lever selection
(`select_lever_combo_registry`), candidate builds. *orient gate* — the part of the
whole build spent inside `_gate_connection_aware_orient`'s emit-and-score loop (it
sits mostly inside the sweep). *rescue+ship* — the legibility rescue ladder, the ship
rebuild and the ship lethal guard. *emitted build* — the build that is written, plus
serialize, ERC and the netlist check. Shares are the mean of the two runs.

1. **The work is the same every time.** Both runs and the panel's own results report
   the same number of pipeline passes for every build (42, 17, 56, 44, 54, 93, 28, 56,
   1, 1, 1, 11, 111, 109), the same candidate counts, and the two runs emitted
   byte-identical `.kicad_sch` and `.kicad_pcb` files for all 16 builds. Only the
   seconds move.
2. **82 % of the CPU time is lever selection** (84 % in run 1, 80 % in run 2, over the
   16 builds): 775 pipeline passes to emit 16 builds. The rescue ladder is 4-6 %, the
   ship rebuild and guard 3 %, the build that is emitted with its serialize and ERC
   8-10 %. The board (pours included) is 0.2-0.3 % and the lethal scans 0.1 %.
3. **Half of all CPU time is one lever's gate**: `connection_aware_orient`
   (`glue._gate_connection_aware_orient`) is 47-52 % of the 16 builds, and 67-79 % of
   four of the five slowest (the fifth, `usb_hs_si`, skipped it on cost). It is on the SR-1817 hold list as SR-1062.
4. **A 9-part 555 board is 42 passes**: 39 s at load 6, 103 s at load 36, 65 s in the
   panel. One pass of it is about 1 s.
5. **`usb_hs_si` is over the pin gate** (104 pins > 100), so its first three builds are
   one unselected pass each — and that one pass is 52-78 s, 40 s of it
   `legibility_refine`. The agent then passed `lever_budget_seconds=120`. The budget is
   converted by a parts-only cost model into 9 candidates at an estimated 12.3 s per
   pass; a pass of this sheet costs about 30 s, so the build took 342 s (load 8) to
   492 s (load 15), 484 s in the panel, and the selection returned `{}` — the build it
   would have shipped anyway.

## Box load against real cost

Twelve of the 32 replayed builds ran at load 10 or under. They took 1,805 s; the panel
took 2,184 s for the same twelve calls, so about 17 % of the panel's time on them was
the box (ratio 1.21; per build 0.68 to 2.1 — the box has two kinds of core, which
moves a single-threaded job at any load). The replay at load 13-22 is 1.2 to 1.5
times the quiet figure and at load 36-55 1.9 to 2.6 times, with CPU time equal to wall
time: on this box a loaded CPU second buys less (SMT, frequency), so CPU time is not
load-free either.
`quiet s` in `results/TABLE.md` rescales by a calibration loop sampled before and
after each build; it is rough and is not used for any claim here.

The code did not get slower between the panel's revision and main: `plain_time.py`, no
instrumentation, back to back at load 8-12 — `usb_hs_si` #0/#1 58 and 55 s on the
panel's tree against 50 and 52 s on main, the 555 51 s against 47 s
(`results/plain_evalrev/`, `results/plain_head/`), with the same pass counts.

So the panel's numbers are close to the real cost. A quiet box would have taken about
a fifth off; the rest is work.

## The refusals

* **`soc_bringup_straps` #2, "3 LETHAL wire-on-pin … refusing" (112 s in the panel,
  91 s at load 6).** The board is under 1 s and the scans under 1 s; 62 % is the sweep
  and 26 % the rescue, over six sheets. The rake is a property of the drawing that
  selection produces, and selection is what tries to remove it, so there is no earlier
  point at which the refusal is known. The time was not wasted either: the panel's next
  build, with one part added, took 17.8 s because the memo served the unchanged sheets.
* **`soc_bringup_straps` #0 and #1 (170 s and 244 s, `ok: false`)** are not schematic
  refusals. The reason is the board: "placement does not fit the requested 58 x 64 mm
  outline". That verdict takes about 1 s to reach and is reported after 180 s of
  schematic work — and #1 differs from #0 only in board keys, so it paid the same
  180 s again for the same six sheets.
* **`respin_change_request` #2 (228 s, net-merge refusal).** The agent passed
  `reuse_schematic=True` with the netlist of the previous build. The previous build ran
  with `preserve_edits=False`, which writes no lock and left the lock of the build
  before it in place, still carrying that build's `netlist_hash`. The reuse read
  "netlist changed", the schematic stage ran again against stale lock positions (40
  passes), and that drawing merged two nets. Filed as SR-3272 and fixed in this PR — see
  below.

## Rebuilds that redrew a schematic for the same circuit

`rebuilds.py builds_index.json`, over all 92 calls — each build's spec against the
earlier builds of the same run:

| the spec | builds | panel s | of build time |
|---|---|---|---|
| identical | 9 | 390 | 5.4 % |
| only `at_mm` and `board` differ | 11 | 732 | 10.2 % |
| only board keys differ, `rotation_deg` among them | 9 | 651 | 9.0 % |
| same `netlist_hash` as an earlier build (what `reuse_schematic` compares) | 40 | 2,328 | 32.3 % |

**Corrected 2026-12-06.** An earlier version of this section said the first two rows
— 20 builds, 1,122 s — redrew a byte-identical sheet, on the strength of
`side_checks.py board-keys`. That check was wrong about `at_mm`: it shifted every part
by nearly the same offset with the combo pinned, and a uniform shift is the one move
the schematic placer does not see. **`at_mm` does change the sheet.** The placer seeds
from it; putting a 5-part spec's parts on a line, or reversing their order, gives a
different sheet under the same combo, and moving one part can change the selected
combo. `board` is the key that does not reach the drawing (nothing in the schematic
package reads it).

`moved_check.py` therefore rebuilt both specs of each of the 11 pairs in the second
row into fresh directories and compared the sheets by hash (`results/moved_check.jsonl`):

| the 11 "only `at_mm` and `board` differ" builds | builds | panel s |
|---|---|---|
| rebuilt byte-identical (3 with `board` alone changed, 3 with one part moved) | 6 | 379 |
| a different sheet (`soc_bringup_straps` #1: two parts moved, 7 sheets) | 1 | 244 |
| not comparable: the earlier build of the pair had failed (2), or the spec needs a generated footprint that is no longer on disk (2) | 4 | 110 |

So what the panel is known to have spent redrawing a byte-identical sheet is the 9
identical specs and those 6: **15 builds, 769 s, 10.7 % of `build_project` time** — not
20 builds and 1,122 s. One part moved leaves the sheet alone on some specs and not on
others, so `at_mm` cannot be left out of any reuse key; of the 6, only the 3
`board`-only builds (185 s) are safe to reuse on the spec alone.

**`rotation_deg` changes the sheet as well** (585 of 2,454 lines on the 555): it is the
author's schematic rotation (SR-548) and also the board rotation
when `pcb_rotation_deg` is not given. No panel spec used `pcb_at_mm` /
`pcb_rotation_deg`; the agents posed the board with `at_mm` / `rotation_deg`, so moving
or turning a footprint re-ran selection, usually for a different drawing of the same
circuit.

`reuse_schematic=True` is the existing way out. It was passed 3 times in 92 calls and
worked once (the other two are the lock bug below). It is single-sheet only, so
`soc_bringup_straps` could not have used it.

## The same sheet without the search

`side_checks.py pinned` passes a build's own `lever_selection.combo` back as
`sch_gd_levers`, which skips selection (`results/pinned_combo.json`, load 7):

| first build of | selected: passes, CPU s | combo pinned: passes, CPU s | sheet |
|---|---|---|---|
| ne555_pwm_tht | 42, 39 | 1, 3.7 | byte-identical |
| connector_constrained | 17, 52 | 1, 8.8 | byte-identical |
| connector_elicited | 44, 276 | 2, 18.5 | byte-identical |
| buck_5v_2a | 93, 672 | 6, 31.6 | byte-identical |
| respin_change_request | 28, 138 | 1, 7.9 | byte-identical |

The selection's whole result is the combo: with it in hand the sheet is reproduced
byte for byte in 1 to 6 passes instead of 17 to 93, 6 to 21 times less CPU (the
selected figures are run 2's, at the loads in the first table). Nothing stores it between calls
except the in-process memo, keyed on the whole spec.

## What this PR changes

* **`reuse_schematic` after a `preserve_edits=False` build** (SR-3272,
  `project_builder_stages.py`).
  The netlist hash is now stamped on the lock that is on disk after every schematic
  write, not only on a lock that build wrote. Before, a lock left by an earlier build
  kept the old hash, with two results: a reuse that should have matched fell back to a
  full rebuild (the 228 s case), and a reuse of the *first* netlist after a
  `preserve_edits=False` build of a *second* matched the stale hash and kept the second
  netlist's schematic under the first netlist's board, `ok: true`. With no lock at all
  the reason now says so instead of "built before SR-1231".
  Measured on the `respin_change_request` chain: build #2 goes from a
  187-254 s refusal (40 passes) to 1.2 s, `ok: true`, schematic reused, 0 passes
  (`results/fix_respin/`).
* **A latency budget test**, `tests/test_build_latency_budget_3260.py`: three panel
  specs built cold in a fresh interpreter, held to 1.5x their measured pipeline passes
  and candidate builds (load-free) and to a CPU ceiling: seconds for the two small
  ones, and since #1108 a multiple of a fixed piece of work for the 555. The 4-part and
  5-part specs run per PR (about 12 s together); the 555 is `slow`. Since #1277 they are placed by the
  cascade, as when they were measured: on the 4-part board the floorplan, the default since
  #162, takes longer than the sheet (14.0 to 14.5 CPU s in all against 6.5 to 6.9, four builds
  of each on one 2.1 GHz Xeon). Its own budget is the number of moves it tries.

No sch_gd code is touched, so no gate train ran.

## Not changed — proposals

On SR-3260 as a comment, with the numbers above: reuse the schematic (or the stored
combo) automatically when its inputs are unchanged; stop a board rotation from
redrawing the schematic; price `lever_budget_seconds` by pins; the orient gate's cost
(SR-1062, held under SR-1817); report the board verdict before the schematic stage.

## Reproducing

    PY=kicad_mcp/.venv/bin/python
    $PY experiments/build_latency_3260/index_builds.py <run tree> <run tree> --out builds_index.json
    $PY experiments/build_latency_3260/extract_cases.py builds_index.json
    experiments/build_latency_3260/run_all.sh run1            # serial; about 75 min quiet
    $PY experiments/build_latency_3260/report.py --compact results/run1 results/run2
    $PY experiments/build_latency_3260/rebuilds.py builds_index.json
    PYTHONPATH=kicad_mcp $PY experiments/build_latency_3260/side_checks.py pinned ne555_pwm_tht
