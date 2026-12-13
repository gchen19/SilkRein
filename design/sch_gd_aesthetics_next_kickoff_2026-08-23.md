# sch_gd aesthetics — next-lanes kickoff (2026-08-23)

Tracking issue **SR-1006**. Continues (and supersedes the lane list of)
`design/sch_gd_aesthetics_remaining_lanes_kickoff_2026-08-21.md`. Its first
three lanes are DONE: SR-1032 MERGED `07c23934`, SR-1038 MERGED `69cfec78`,
SR-985 rung 1 on **PR SR-1098** (open at writing — see Lane 0).

⚠ Anchored at `main@291614f0`. Re-anchor before quoting any number; this
arc's numbers have gone stale within DAYS twice now (the 08-21 kickoff's
"106 structural cosmetics across 25/33 fixtures" measured ZERO at tip four
days later).

## What landed (do not redo)

* **SR-1032** (`07c23934`, PR SR-1041) — legacy SR-229 per-unit emission is
  partition-EXACT on both demos (was 2 fused nets each). Producers: the bare
  2-node wire router skips every endpoint-ref pin; the lane-overlap give-up
  couldn't see label stubs. Fix scoped to `_mu_alias` sheets.
* **SR-1038** (`69cfec78`, PR SR-1063) — sch_gd emits the SR-229 per-unit form:
  `_expand_multi_unit_instances` at glue entry (before anything keys by
  ref), stateless `real_ref_of` re-fuses the shared Reference + `(unit N)`
  at serialize. BOTH engines now regen BOTH demos partition-exact; the
  canary's sch_gd cells gate partitions at EQUALITY.
* **SR-985 rung 1** (PR SR-1098) — the `interior_pin_labels` lever: a pin label
  whose glyph overlaps its OWN body re-anchors at a leader wire's outside
  end. Shipped as a LAST geometry actor (before the SR-271 fuse gate) with a
  per-move SHIP-frame serialize→diagnose gate — read the three measured
  pivots in the PR before touching it: at-creation placement failed twice
  (landing-zone blindness, then routing reflow), and an A4-frame gate
  reproduced the two-frames trap on ecc83. Enrolled as a rescue-ladder rung
  keyed on `label_inside_body` (tiered hard in KIND_TIER + RESCUE_KINDS,
  SR-325 terms, NOT LEGIBILITY_KINDS). Sweep 98/99 + one mover (ltm4644,
  re-recorded from the gate, render-adjudicated).
* Fallout main-reds fixed en route: SR-1065/PR SR-1066 (i2c_bidir stale row),
  SR-1080/PR SR-1081 (eclipse carriers read `combo` off the counts-only floor
  baseline). SR-1097 FILED, not fixed (see Lane 1).

## Lane 0 — land PR SR-1098 (first action)

The PR is green-gated locally (fast train, 6h25m sweep, lint). ⚠ Its CI's
wide test selection may pick up `test_sch_gd_fb_divider.py`, which is red on
MAIN (SR-1097) — if CI reds on `test_lever_strictly_improves_where_accepted
[lt8640|tps56a37]`, that is SR-1097's pre-existing red, not the PR's. Fixing
SR-1097 first (Lane 1) makes the landing clean. After merge: check whether
issue SR-985 can CLOSE — rung 2 (PR SR-1024) covered the label↔label-stacks
half of its title, rung 1 the leader/stub-end half.

## Lane 1 — SR-1097: stale fb_divider LEVER_ACCEPTS rows (small, do first)

`test_lever_strictly_improves_where_accepted[lt8640|tps56a37]` pin exact
OFF/ON lex prefixes that predate the current tree (measured tps56a37
OFF=(3,2,5,22) ON=(0,4,10,23) vs recorded ((3,3),(0,3))). Re-measure both
rows on main and update per the file's own convention; bisect only if the
movement looks wrong rather than stale. This was the FOURTH
"test absent from a tree reads green" instance in one week (SR-1065, the
pcb_toys ledger/SR-1064, SR-1080, SR-1097) — the recurring producer is
exact-value rows in slow-marked files nothing selects. Consider filing the
systemic fix as its own `ci` issue: a nightly `-m ""` lane over the orphaned
slow files, or moving exact-value rows into a train group.

## Lane 2 — SR-550: shared power bus for many same-net pins

The ANNA-B112 glyph forest (18 GND glyphs on one module). The issue's
numbers are LEGACY-engine and predate this arc — **start with a toy**
(`toy_problems_for_schematic`): a fixture with one IC carrying ≥6 same-net
power pins, built through sch_gd, diagnose census OFF as the negative
control (the rung-1 toy in `tests/test_interior_pin_labels_985.py` is the
template — committed demo libs make real symbols cheap). The pose: collapse
same-net power pins on one IC into a shared bus/rail stub. Expect the
lever + ladder shape again; the trigger kind is
`same_net_power_symbol_overlap` (already scorer-emitted — check its
KIND_TIER/RESCUE_KINDS membership before assuming the ladder can see it).

## Lane 3 — the pic_programmer DoD gap (the arc's actual finish line)

The SR-1006 DoD wants both demos at lex (0,0,·,·) readable. Current measured:

* ecc83 sch_gd default: (1,0,5,5) — 1 perpendicular `inter_net_wire_crossing`
  (no bond) + wire_over_pin_text softs.
* pic sch_gd default: (4,7,53,41); with `interior_pin_labels` ON:
  hard 7→1, all 3 `label_inside_body` cleared (kind deltas in PR SR-1098 —
  re-measure the exact ON tuple at tip).

Two distinct sub-lanes:

* **3a — lever REACH**: pic (60 parts) is size-gated out of selection AND
  the rescue ladder (`rescue_levers` runs only from `selection.py`), so the
  demo-regen default path can never take rung 1's win. Options to measure:
  give the size-gated `_run_once` fallback a rescue pass; or pass
  `lever_budget_seconds` in the demo-regen flow (SR-708's budget opens the
  gate); or a default-ON decision for the lever after corpus soak. This is
  the decision that converts rung 1 from "exists" to "ships on the demo".
  The SR-986 canary then re-records pic's cells (reviewed diff).
* **3b — the 4 `wire_through_body` LETHALs** on pic (wires crossing the
  40-pin socket / PIC body interiors) — a routing-density lane, not labels.
  Locations in the SR-1038 PR's probe notes; likely wants the derake/reroute
  family or a body-aware detour cost, on a toy first.

## Lane 4 — SR-1042: unit-0 common power pins (ERC completeness)

Both engines bind a multi-unit part's common power pins (74LS125 pin 14/7)
on the LOWEST placed unit only; the sibling instances' rendered copies get
`unconnected-` nets → 6-8 `different_unit_net` ERC errors on pic. Netlist
partitions are EXACT (measured) — this is the ERC half of the completeness
gate (`erc_is_the_completeness_gate`). Fix direction in the issue: emit the
common-pin connection on EVERY placed instance. Consider recording
`erc_error_count` into the SR-986 canary baseline alongside partitions when
this lands.

## Traps (this arc's measured additions; the 08-21 list still applies)

* **Pin BOTH probe arms with the lever kwarg** (False/True): a bare
  `run_on_spec(spec)` on a small design runs SELECTION — an OFF-arm without
  kwargs measures selection-vs-single-pass, not the lever (ecc83 showed ±9
  kind deltas with ZERO lever activity).
* **Per-move gates serialize a DEEPCOPY with the SHIP kwargs**
  (`paper="auto", horizontal_fields=True, hide_placeholder_pin_numbers=True,
  pierce_clear=True`): serialize mutates power symbols in place, and the
  A4-basic frame accepts moves the shipped artifact scores worse
  (two-frames trap, thrice-measured).
* **A launch command must ONLY launch**: a `setsid nohup … &` sharing a
  command with a blocking wait-loop dies with the Bash timeout's group
  kill. Verify liveness separately; monitor by PID resolved via
  `/proc/<pid>/cwd` (cmdlines use relative paths — no worktree name to
  grep; `pgrep -f` also matches your own inspection shells and other
  sessions' `--deselect` args).
* **Lint gates by EXIT CODE, one command each**: `| tail` swallows the
  ratchet's failure past `&&` (a regressed finding got pushed and PR'd this
  session before being caught).
* **When a PR's CI fails on a test the diff can't plausibly touch, bisect
  MAIN first** — four instances this week; `git checkout <sha> -- kicad_mcp`
  in the worktree bisects in seconds (the venv serves the swapped files).
* **The rescue ladder's lens ≠ the ship frame**: `_final_frame_legibility`
  serializes A4-basic. A fixture can carry a rung's trigger kind in that
  lens while its ship frame is clean (ltm4644: ship diagnose (0,0,0,0) on
  BOTH canons; the win is render-visible, not lex-visible). Adjudicate
  movers on the RENDER.
* `gh pr merge --delete-branch` SWITCHES that branch's worktree onto main —
  remove such worktrees promptly. GitHub job reruns reuse the ORIGINAL
  merge snapshot; push a main-merge to the branch instead.

## Definition of done (inherited, unchanged)

Both kicad_demos regens ship netlist-exact, lex (0,0,·,·), readable without
a defect hunt — netlist-exact is DONE (both engines, both demos); the lex
gap is Lane 3; ERC completeness is Lane 4; the nightly holds it all via the
SR-986 canary.
