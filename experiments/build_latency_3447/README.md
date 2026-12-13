# SR-3447 — the board verdict first; the orient gate re-measured

Follow-up to SR-3260 (`../build_latency_3260/`), decision items 5 and 6.

## Files

| file | what |
|---|---|
| `run_replay.sh <tree> <out>` | `../build_latency_3260/replay.py`, unchanged, on any tree — the tree's `packages/*/src` on `PYTHONPATH` (the shared venv's editable install points at the main checkout) |
| `compare.py OLD.. -- BASE -- HEAD` | the SR-3260 split next to main's and this branch's, per build, plus whether every emitted file is byte-identical |
| `fit_first_check.py`, `run_fit_check.sh` | item 6: a corpus of specs at four requested outlines, placer on and off, on base and head; `compare` holds the early verdict against the late one |
| `soc_timing.py N`, `results/run_soc.sh` | item 6: `soc_bringup_straps` build N of the SR-3260 panel, unpinned, on main and on the branch |
| `results/` | everything measured, with the load beside it |

## Item 6 — the board verdict before the schematic search

**What it is.** The late verdict, taken early — not a bound. `build_pcb` judges the
outline on the poses it is about to write (the spec's, or the placer's), and nothing in
that half of `build_pcb` reads the schematic. So `build_project` now runs exactly that
half (`board_emit._pcb_plan`, moved out of `build_pcb`, not copied) before the schematic
stage, with the board tail's own keywords (`board_pcb_kwargs`, shared with
`_emit_board`), the same predicted no-connect names and the same clearance rules
(the tail's `.kicad_pro` written to a scratch directory and read back), on a deep copy
of the circuit. An `error` sends the build down its `schematic=False` tail, which judges
again; only if that also says `error` is the result returned — the same `ok`,
`reason`, `outline_fit`, `outline_ok`, plus `board_verdict_first: true` and one warning.
Anything else (fits, warning only, the pre-check raised) runs the full build unchanged.

**Caller-visible.** An early refusal writes the `.kicad_pro` and the `.kicad_pcb` (the
reason's "the files were written" stays true for them) but **no `.kicad_sch` and no
lock**: `files.sch` / `files.lock` are `None`, `schematic` is `False`, as on a
`schematic=False` build. The MCP tool passes the result through; the evals harness
grades only a workdir holding both a sheet and a board, so such a run fails the
artifacts layer (unless an earlier build's sheet is on disk); `design_orchestrator`
now reads it as `build_failed` instead of crashing on `Path(None)`.

### The corpus (`fit_first_check.py`, `results/fit_*.jsonl`, `results/fit_compare.txt`)

Six specs (rc_filter_masked, oos_reroute, rp2040_flash_gpio, ecc83, usb_hs_si_3, the
SR-3260 `soc_bringup_straps` #1 spec) x four requested outlines (1.5, 1.0, 0.75, 0.5 x the
reference size) x placer on / off, on `origin/main` @ bd7c3a984 and on the branch, one
process per tree, schematic search pinned to one pass (`sch_gd_levers={}`) on both.
Load 14-21; the item 5 base replay ran in another process throughout.

| | builds | result |
|---|---|---|
| refused early on the branch | 25 | every one refused late on main with the **same `reason` text and the same `outline_fit`**; 2,045 s on main, 6.4 s on the branch |
| went through | 23 | the pre-check's `outline_fit` == the build's own late one on every build; none had a late outline error; every `.kicad_pro` / `.kicad_sch` / `.kicad_pcb` / lock **byte-identical** to main's |
| mismatches | 0 | |

Pre-check cost on the 23 that went through: 0.93 s in all against 1,243 s of build
time (0.07 %), at most 0.28 s (usb_hs_si_3, placer on). `<name>.kicad_mcp.reuse.json`
(SR-3313) is left out of the byte comparison: it keys the sheet cache on a digest of the
installed source, so it differs between any two trees. ecc83's 8 builds raise
`FootprintResolutionError` (a library footprint not installed here) identically on both
trees before any outline is judged — they test nothing. The placer-off rows of the
specs that give no `pcb_at_mm` are one stack and refuse at every size, on both trees.

### The SR-3260 refusals (`soc_timing.py`, `results/soc_timing.log`)

Unpinned, the panel's own keywords, a fresh directory each, one at a time:

| build | outline | main: wall / CPU s, load | branch: wall / CPU s, load | branch result |
|---|---|---|---|---|
| soc_bringup_straps #0 | 52 x 46 | 273.4 / 272.9, 15.7→15.9 | 2.1 / 2.1, 15.9→16.1 | same reason (92 courtyard overlaps), `board_verdict_first` |
| soc_bringup_straps #1 | 58 x 64 | 333.6 / 333.3, 16.1→17.6 (117 pipeline runs) | 1.7 / 1.7, 17.6→17.7 (0) | same reason (1 overlap, J1/U1), `board_verdict_first` |

(The panel reported 170 s and 244 s for them.)

## Item 5 — the orient gate (measured; no code change shipped)

**The SR-3260 replay on main @ bd7c3a984** (`run_replay.sh`, `results/main_run1/`, load 6-60;
`results/compare_memo.md` has every row): 1,640 passes and 14,487 CPU s for the 16 builds,
against 775 passes and about 4,650 CPU s in SR-3260. The orient gate is now **79 % of CPU**
(about 50 % then); the sweep 70 % (82 %). It has grown, not shrunk: connector_constrained
#1 is 561 passes (56 then), 7,100 CPU s, 94 % in the gate; respin_change_request #1 305
passes (56), 3,054 CPU s, 93 %; buck_5v_2a #0 178 (93). Two former refusals now ship:
respin_change_request #2 (was the SR-3272 net merge) and soc_bringup_straps #2 (was 3
LETHAL wire-on-pin), 125 passes.

**The candidate: serve the gate's trial builds from `build_memo`** (`item5_proposal/
orient_trial_memo.patch`). After the sweep, the selected combo's gate runs again (fresh
pick build, rescue, ship guard) and rebuilt the full proposal and every trial. Head
replay on the reduced set (`results/head_memo/`, load 10-41):

| build | main passes | head passes | files |
|---|---|---|---|
| ne555 #0 | 42 | 42 | identical |
| connector_constrained #0 / #1 | 36 / 561 | 36 / 554 | identical |
| connector_elicited #0 / #1 | 69 / 54 | 67 / 51 | identical |
| buck_5v_2a #0 | 178 | 174 | identical |
| respin_change_request #0 / #1 / #2 | 39 / 305 / 39 | 39 / 300 / 39 | identical |

Every `.kicad_sch` / `.kicad_pcb` byte-identical and every selected combo the same, but
the saving is **21 of 1,323 passes (1.6 %)** — not the 15-20 % of gate CPU the SR-3260
split suggested. The CPU columns move with load (main's ran at up to 60) and are not a
measure of it. By the rule set for this item, no real saving ⇒ no code PR; the patch and
`orient_repeats.py` (the repeat counter) are kept under `item5_proposal/`.

**Where the gate's time actually goes now:** in the sweep — 83 gate calls on
connector_constrained #1, 69 on respin_change_request #1 — each a distinct candidate
(different keywords), so nothing is repeated to remove. connector_constrained #1 also
runs the gate 65 times outside the sweep (32 in the ship path, 33 elsewhere) where the
other builds run it 1-2 times; the memo did not serve them, so their keywords differ
too. That is the next thing to read. Changing any of it changes what is selected: see
the proposals on SR-3447.
