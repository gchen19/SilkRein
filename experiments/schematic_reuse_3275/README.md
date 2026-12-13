# SR-3275 — keep the drawn sheet, or its lever combo, when the schematic's inputs are unchanged

The SR-3260 measurement found 82 % of `build_project` CPU time in lever selection, and
that a build's own `lever_selection.combo`, run with no selection, reproduces its sheet
byte for byte in 1-6 pipeline passes instead of 17-93. SR-3275 stores that combo and the
emitted sheet's hash per sheet and uses them on the next build:

| `schematic_reuse.how` | when | what runs |
|---|---|---|
| `kept` | the file key matches and the sheet on disk has the recorded hash | nothing; the recorded result is returned |
| `pinned` | a run key matches | one build under the recorded combo (no selection, rescue or ship guard), then the normal serialize and post-passes |
| `searched` | anything else, or `reuse_schematic="search"` | the full build, as before |

Code: `packages/silkroute-schematic/src/silkroute/schematic/authoring/sch/sheet_reuse.py`
(the keys, the record, the pinned build), three hooks in `sch/gd_bridge.py`, and the
policy set by `build_project`'s two schematic stages. A direct `build_sch` call is
policy `off`: no record is read or written.

## The key

Taken whole from what the stage is handed, not listed field by field:

* **the spec dict the bridge passes to the pipeline**, less the top-level `board` block
  and each part's `pcb_at_mm` / `pcb_rotation_deg`. Those three are out because nothing
  in the schematic package reads them — a test scans the package for a read — and a
  change to any of them alone is held byte-identical to a forced search in the tests.
  `at_mm` and `rotation_deg` are in: the schematic placer seeds from both. (SR-3260
  first reported `at_mm` as not reaching the sheet; that was a near-uniform shift, the
  one move the placer does not see. Moving one part changes the sheet and can change
  the selected combo.)
* the lever budget, the pinned levers and the label context (`hex_label_nets`);
* **lever defaults as they are at run time**: every default of `glue._run_once`, and the
  plain-data constants of `selection`, `registry`, `work_bound` and
  `legibility_refine` (candidate tables, gates, limits) — not the memos;
* **the code**: each `silkroute` package's version, and a hash of every `.py` of every
  `silkroute` package (16 MB, 0.05 s, once per process), because a version number does
  not move between releases and the source in a checkout does; the stock symbol
  libraries' path, count, size and newest mtime; the Python version;
* `KICAD*` / `SCH_GD*` / `MCR_*` / `SILKROUTE_*` environment switches;
* **this process's string-hash seed.** sch_gd's soft geometry is not proven the same
  under every `PYTHONHASHSEED`, and the bar is the bytes a full search writes in this
  process. A server with a fixed seed reuses across restarts; one with a random seed
  reuses for as long as it lives, which is the panel's case.

The file key (for `kept`) adds the rest of the bridge call: the output path, sheet
uuid, instance path and project, the hierarchical / global / one-global net maps, the
PWR_FLAG election, `preserve_edits`, and the lock pins, mirrors and held frame — which
is how a hand edit reaches the key.

## Where it lives, and why not the lock

`<sheet>.kicad_mcp.reuse.json` beside each sheet. The lock is the edit-preservation
contract: `preserve_edits=False` does not write it, every build rewrites it, and
deleting it changes the next build. This record is a cache that has to survive
`preserve_edits=False` and whose deletion must cost one search and nothing else. It
holds up to 8 run records (key → combo and selection report) and one file record (key,
sheet sha256, the result dict as JSON). A result JSON cannot hold unchanged is not
stored, and that sheet is then only ever `pinned`.

## Edit preservation

Lock pins are applied after the pipeline run, so they are not in the run key: a hand
edit changes the file (never `kept`) and the pins (a new file key), and the rebuild is
the recorded combo followed by the same re-pose a full search gets. Because the first
`preserve_edits` build writes a lock the second one then reads, the second identical
build is `pinned` and the third `kept`; under `preserve_edits=False` the second is
already `kept`.

## Evidence

`summarize.py` writes `results/SUMMARY.md` from:

* `prove_goldens.py` — each golden fixture, one process: full search, then the same
  sheet rebuilt with the file record dropped, then kept. Three hashes, three result
  dicts.
* `prove_panel.py` — the 16 replayed SR-3260 builds, in lockstep with a directory where
  every call forces a search: the chain build against main's recorded bytes and
  against the forced search, then a repeat, a rebuild from the combo and a kept build,
  each against the forced search's files (`.kicad_sch` and `.kicad_pcb`).
* `saving.py` — all 92 panel calls replayed run by run, once with the default policy
  and once with every call forced to search: passes (load-free) and CPU seconds.
* `tests/test_sheet_reuse_3275.py` — the committed version of the bar: every step
  against a forced search; each class of key change forces a search; `board` alone
  does not; hand edits; hierarchy; `preserve_edits=False`.

## Results

Measured 2026-12-06/07 on the 12-core box at load 5-40 (other agents' work and my own
proofs in parallel). Passes and byte comparisons do not depend on load; CPU seconds do.

### Goldens

101 fixtures; 100 completed, 1 did not (timeout or error: ['tps546c25']).

| | fixtures | sheet byte-identical across search / rebuild / kept | result dict identical | passes: search | rebuild | kept | CPU s: search | rebuild | kept |
|---|---|---|---|---|---|---|---|---|---|
| selection ran: rebuilt from the recorded combo | 98 | 98 | 98 | 1739 | 112 | 0 | 11255 | 433 | 0 |
| size- or pin-gated: rebuilt by its one pass | 2 | 2 | 2 | 2 | 2 | 0 | 166 | 165 | 0 |

Not identical: none.

### The 16 replayed panel builds

| case #build | chain build = main's bytes | = forced search | repeat = search | rebuilt from combo = search | kept = search | how: chain, repeat, rebuilt, kept | passes: chain, repeat, rebuilt, kept (forced search: chain, repeat) |
|---|---|---|---|---|---|---|---|
| buck_5v_2a #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 93, 5, 5, 0 (10, 10) |
| connector_constrained #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 17, 1, 1, 0 (2, 2) |
| connector_constrained #1 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 56, 6, 6, 0 (7, 7) |
| connector_elicited #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 44, 1, 1, 0 (2, 2) |
| connector_elicited #1 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 54, 2, 2, 0 (3, 3) |
| ne555_pwm_tht #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 42, 1, 1, 0 (2, 2) |
| respin_change_request #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 28, 2, 2, 0 (3, 3) |
| respin_change_request #1 | yes | yes | yes | yes | yes | searched, kept, pinned, kept | 56, 0, 6, 0 (9, 9) |
| respin_change_request #2 | yes | yes | yes | yes | yes | reused SR-1231, reused SR-1231, reused SR-1231, reused SR-1231 | 0, 0, 0, 0 (0, 0) |
| soc_bringup_straps #0 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 111, 6, 6, 0 (10, 10) |
| soc_bringup_straps #1 | yes | yes | yes | yes | yes | searched, kept, pinned, kept | 57, 0, 6, 0 (58, 10) |
| soc_bringup_straps #2 | yes | yes | yes | yes | yes | refused, refused, refused, refused | 109, 1, 6, 0 (10, 10) |
| usb_hs_si #0 | yes | yes | yes | yes | yes | searched, searched, searched, kept | 1, 1, 1, 0 (1, 1) |
| usb_hs_si #1 | yes | yes | yes | yes | yes | searched, kept, searched, kept | 1, 0, 1, 0 (1, 1) |
| usb_hs_si #2 | yes | yes | yes | yes | yes | searched, kept, searched, kept | 1, 0, 1, 0 (1, 1) |
| usb_hs_si #3 | yes | yes | yes | yes | yes | searched, pinned, pinned, kept | 11, 2, 2, 0 (2, 2) |

16 of 16 builds identical at every step.

### The whole panel, replayed with and without reuse

| run | calls | passes: forced search | with reuse | CPU s: forced search | with reuse | kept / pinned / searched (sheets) | load |
|---|---|---|---|---|---|---|---|
| 00_buck_5v_2a | 6 | 235 | 235 | 1004 | 1022 | 0 / 0 / 6 | 15-32 |
| 01_connector_elicited | 3 | 131 | 131 | 405 | 390 | 0 / 0 / 3 | 5-7 |
| 02_oos_reroute | 7 | 126 | 126 | 122 | 105 | 0 / 0 / 7 | 15-36 |
| 03_respin_change_request | 6 | 124 | 124 | 1108 | 1082 | 0 / 0 / 3 | 15-31 |
| 04_soc_bringup_straps | 10 | 359 | 310 | 816 | 757 | 0 / 4 / 14 | 14-20 |
| 05_usb_hs_si | 13 | 19 | 18 | 1804 | 1457 | 1 / 0 / 8 | 13-24 |
| 06_enclosure_fit | 2 | 34 | 34 | 92 | 97 | 0 / 0 / 2 | 8-9 |
| 07_buck_5v_2a | 2 | 93 | 93 | 387 | 386 | 0 / 0 / 1 | 5-5 |
| 08_connector_constrained | 3 | 80 | 79 | 560 | 722 | 0 / 1 / 2 | 16-32 |
| 09_connector_elicited | 3 | 101 | 100 | 1526 | 1399 | 0 / 1 / 2 | 14-23 |
| 10_enclosure_fit | 3 | 40 | 40 | 82 | 92 | 0 / 0 / 3 | 9-16 |
| 11_ldo_breakout | 4 | 90 | 90 | 138 | 140 | 0 / 0 / 3 | 15-17 |
| 12_mcu_blink_swd | 2 | 26 | 25 | 110 | 108 | 0 / 1 / 1 | 24-28 |
| 13_ne555_pwm_tht | 1 | 42 | 42 | 101 | 87 | 0 / 0 / 1 | 29-35 |
| 14_ne555_sourced | 1 | 12 | 12 | 49 | 46 | 0 / 0 / 1 | 33-34 |
| 15_oos_reroute | 4 | 59 | 59 | 34 | 32 | 0 / 0 / 4 | 8-9 |
| 16_rc_filter_masked | 2 | 12 | 12 | 10 | 10 | 0 / 0 / 2 | 19-24 |
| 17_respin_change_request | 9 | 162 | 161 | 665 | 1009 | 1 / 0 / 6 | 8-27 |
| 18_soc_bringup_straps | 6 | 491 | 239 | 533 | 274 | 5 / 9 / 12 | 5-10 |
| 19_usb_hs_si | 5 | 3 | 2 | 263 | 207 | 1 / 0 / 2 | 22-34 |
| **total** | 92 | 2239 | 1932 | 9811 | 9425 | 8 / 16 / 83 | |

Passes 2239 -> 1932 (14 % fewer); CPU 9811 s -> 9425 s (4 % less).


Reading the three tables:

* **Goldens.** 100 of 101 fixtures: the sheet rebuilt from the recorded combo, and the
  sheet kept, are the full search's sheet byte for byte, and the result dict is the
  same. 1,739 passes become 112. `tps546c25` did not finish its first (searched) build
  inside the 2-hour limit under load; it is one of the `sch_gd_heavy` rows.
* **Panel builds.** All 16, at every step, `.kicad_sch` and `.kicad_pcb`. The chain
  build also equals what main wrote before this change.
* **The whole panel.** The saving on the calls as the agents made them is small: 14 %
  fewer passes, and a CPU difference (4 %) inside the load noise — single runs moved
  by more than that in both directions. Two reasons. Agents posed the board through
  `at_mm` / `rotation_deg`, which are schematic inputs, so most rebuilds are real
  searches. And the forced-search arm already has the in-process memo, which serves a
  spec it has seen. What reuse adds on top is per-sheet reuse on a hierarchy
  (`soc_bringup_straps`: 491 passes to 239, 533 CPU s to 274 at load 5-10) and keeping
  a pin-gated sheet whose only cost is its one pass (`usb_hs_si`).

These proofs ran on the gated tree before 14 commits of main were merged into the
branch (they moved the authoring files and changed two sch_gd emit details, SR-3286 and
SR-3287). `results/postmerge/` holds what was re-run after the merge, at load 60-90:
23 golden fixtures (all identical; I stopped the rest to free the box) and the panel
chains, where reuse equals the forced search at every step. Their "= main's bytes"
flag is false on most rows, as it should be: it compares with hashes recorded on the
older main, whose emit those two fixes changed.

## What it does not do

* **A moved or turned footprint is a search** when the move goes through `at_mm` /
  `rotation_deg`, which is how every panel spec posed its board. Identical specs,
  `board`-only changes and `pcb_at_mm` / `pcb_rotation_deg` changes are reused.
* A restart with a random hash seed searches once per sheet.
* A sheet above the size or pin gate has no combo: it is kept, or rebuilt by its one
  pass.
* A sheet rewritten after the bridge returns (package-pin renumbering, SR-2282) is not
  the recorded file, so it is rebuilt from the combo rather than kept.
* The first build into a new directory always searches; the in-process memo is
  unchanged and still serves a spec it has seen.
