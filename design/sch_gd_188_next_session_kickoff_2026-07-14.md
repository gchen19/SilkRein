# Next-session kickoff — SR-188 quality-at-scale: fix what the sweep found

Branch `feat/sch-gd-heldout-corpus`, worktree `agent-a55fa591f7e7e80a1`
(own `.venv`). Written 2026-07-14 after the S10 measurement session.
Full evidence: `design/sch_gd_188_quality_at_scale_2026-07-13.md`.

## 0. Start-here state

- **Everything is pushed** through `47f8e3c2`; product tree clean (only
  `scratchpad/` untracked + the pre-existing KRT submodule pointer — leave it).
- **SR-197 CLOSED** on GitHub (perf lane exhausted + goal met). **SR-249 OPEN**
  (filed this session, evidence below). SR-217/SR-228: guard measured correct 3/3
  at held-out scale, default OFF.
- Fresh held-out artifacts to reuse (don't re-emit unless you change code):
  `kicad_mcp/tests/datasets/held_out/<fx>/render/spec.{kicad_sch,png}` +
  regenerated `SCORECARD.md`; annotated A/B renders under
  `kicad_mcp/renders/schematic/2026-07-13/197-vlm-{sonde_u,interf_u}/`.
- Sweep/probe harnesses (scratchpad, untracked): `heldout_sweep.sh`,
  `refine_guard_eval.py`, `vlm_refine_ab.py`,
  `refine_stats_<fx>.jsonl` (probe output).
- **Gate-train invocation GOTCHA** (cost me one dead run): a bare dep-less
  `pytest` sits on PATH (`~/.local/bin/pytest`) and the script prefers it, and
  the tier is a POSITIONAL arg (env `GATE_TRAIN_TIER` is ignored). Correct:
  `PYTEST=$PWD/.venv/bin/pytest scripts/sch_gd_gate_train.sh fast` from
  `kicad_mcp/`. Last train: fast GREEN 478 (`logs/gate_train/20260714-010527-fast`).
- Refine convergence probe is IN TREE (env-gated): set
  `KICAD_MCP_REFINE_STATS_FILE=<path>.jsonl` to harvest per-descent
  iteration/accept stats on any run; byte-identical when unset.

## 1. What S10 established (measurement, no product changes)

All 6 held-out boards build+ERC-0+render. Per-board and aggregate defect
tables in the S10 doc §1–§2. The four findings that define the work queue:

1. **SR-249 — merged nets ship.** interf_u (173→171) and kit (278→277): the
   router lays parallel different-net runs on a shared track; KiCad's
   netlister fuses touching collinear wires. `inter_net_wire_overlap`
   (lethal) fires on the exact mechanism; sonde_u/tigard carry non-merging
   instances. ERC is BLIND to it — only `netlist_ok` catches the merge.
2. **The SOFT bulk is SR-192's class, concentrated**: `label_over_pin_text` =
   80 % of all SOFT (826/1034). Placement-bound; refine can't reach it.
3. **SR-217 is per-board, not universal**: sonde_u refine ships +25.9 WORSE,
   interf_u −259 BETTER. PR SR-228's final-frame guard adjudicated 3/3
   correctly at ~+10 % wall.
4. **Scale-only lethals**: sonde_u's 16 lethals are ONE congestion hotspot
   (74LS125 pin field); kit adds 10× `inter_net_power_symbol_overlap`;
   tigard/kit overflow the hard-coded A4 page.

Refine-descent perf coda: kit accepts an improvement on EVERY iteration to
the `max_iters=40` cap (cost −32 %, truncated). Not churn — the perf lane
stays closed; `max_iters` is a *quality* knob the SR-228 guard could arbitrate.

## 2. Recommended next lane — fix SR-249 (correctness beats legibility)

A board that looks fine and is electrically WRONG is the worst artifact the
emitter can ship, and 2 of 6 held-out boards do. Suggested slices:

- **S1 — router overlap ban.** The bendmin router
  (`kicad_mcp/authoring/sch_gd/layer1_geometry/routing.py`) must never emit a
  segment collinear-overlapping a DIFFERENT-net segment. The SR-197 S4/S5
  occupancy index already indexes segments — an emit-time overlap check is
  cheap. Nudge the offending run to the next free track (the same-net rules
  already do lane assignment). HARD RULE: build TOY fixtures for the trigger
  (two adjacent-pin parallel nets between two tall parts — see
  `feedback_toy_problems_for_schematic`); tune ONLY on toys + tuning corpus;
  held-out stays report-only (`held_out/README.md`).
- **S2 — verification gate.** `netlist_ok` already flows into the validation
  card's `ok`; add a diagnose-level guarantee: any `inter_net_wire_overlap`
  that SHARES endpoints/segment (i.e. would merge) should be its own
  detector kind or upgrade, so the render overlay pinpoints merge sites
  (today you must diff netlists to find them — see the S10 session's
  net-naming scripts inline in the log).
- **S3 — regression lock.** Byte-level: gate train + golden set (the fix will
  reroute SOME tuning-corpus wires — expect golden re-records; validate over
  the FULL floor set incl. vendor ICs, the SR-245 lesson). Held-out: re-run
  `scratchpad/heldout_sweep.sh interf_u kit` and report netlist_ok flips to
  True in SR-249, then close it.

## 3. The other queued lanes (pick by appetite after SR-249)

- **paper="auto"** (cheapest, ~1 slice): smallest `_PAGE_DIMS` page fitting
  the content bbox in `serialize.py` (`_center_translation` already computes
  the bbox; A3 exists in `_PAGE_DIMS`). Byte-identical for every board that
  fits A4 ⇒ tuning corpus unchanged by construction. Kills the
  tigard/kit overflow mode.
- **Congestion hotspot** (research-first): sonde_u's 16 lethals are wires
  fanning into one 74LS125's pin band. Diagnose WHY the router funnels there
  (probably many 2-pin nets whose far ends all sit right of U1) before
  proposing a lever; a toy fixture (quad-buffer with 8 fan-in nets) is the
  starting point.
- **SR-192 at scale**: the 80 % SOFT bulk. NOTE: `sch_gd_192_107_research`
  memory says the SR-192 lane shipped `feat/192-s0-label-justify` levers
  (held-out LoPT 250→143→1 on their corpus) — check what's merged into THIS
  branch before new work; the S10 sweep ran plain `_run_once` defaults.
- **Guard default-ON** (SR-217/SR-228): prove byte-identity over the full
  33-fixture floor set (refine wins everywhere on the tuning corpus ⇒ guard
  should keep it ⇒ identical bytes expected, but PROVE it), and decide the
  selection-path question (guard inside `_run_once` would double every
  auto-select candidate emit — final-emit-only is the likely shape).

## 4. Box + hygiene notes

- Held-out walls (quiet-ish box, this session): bq 6s, esp_prog 12s,
  sonde_u 18s, interf_u 336s, tigard 1978s, kit 4755s. Schedule kit-touching
  loops accordingly (background + notification, never poll).
- Same-process interleaved ABAB only for walls; call-count/lex probes are
  load-independent and preferred (`controlled_interleaved_ab_not_cross_load`).
- The `/tmp` flock queues gate trains box-wide; don't edit product files
  while a train runs.
- Render/eyeball loop is mandatory for any geometry change
  (`feedback_render_and_eyeball`, `run_diag_detectors_before_clean_claim`).
