# Phase 15 Slice 5 kickoff — integrate the placer + close the last gaps

**START HERE next session.** Slices 1–4 are done + pushed (PR SR-28, branch
`phase-15-placement-routability`). The routability *machinery* is validated; what
remains is making it **reachable from the agent-facing API** and closing two
correctness gaps the oracle exposed. This is an integration + hardening slice, not
a research slice — bounded and testable.

Prereq reading (short): `design/phase15_slice4_p1_refine_safety.md` (the comfort
gate + the refuted channel guard) and `design/phase15_slice4_p2_adaptive_placer.md`
(the adaptive global clearance). Running state:
`memory/project_phase15_slice4_refine_safety_20260603.md`.

## Where Phase 15 stands (validated, pushed)

| piece | knob | status |
|---|---|---|
| routability objective | `refine_objective="routability"` | slice 2 — opt-in win |
| comfort gate (refine safe on large comfortable boards) | `refine_comfort_eps` | slice 4 P1 — mcu 0→108 fixed |
| force-directed global placer | `global_place=True` | slice 3 — wins ≤13p |
| adaptive clearance (global scales) | `fd_adaptive=True` | slice 4 P2 — mcu 118→1, −39% len |

All are `BoardPlacerConfig` knobs, all **default-off byte-identical**. 42 board
tests green.

### Two findings the next session MUST respect (don't re-litigate)
1. **No route-free pad proxy predicts the large-board refine failure.** The
   `escape_deficit(4)` channel guard passed the corpus ρ gate *and* the acid test,
   yet the guarded mcu board still routed dirty 108 (correlation ≠ causation, like
   RUDY in slice 1). The erosion is *structural*. Don't build another congestion
   proxy for it.
2. **Don't pair the routability refine with the global placer on a large board.**
   `global_adaptive + refine` routes **dirty 108** (refine compacts the crowded
   spread seed; comfort gate inactive). The clean win is the adaptive *placement*
   alone.

## The slice-5 work (prioritised)

### 5a — thread the placer config through the public API (the main deliverable)
Today the validated knobs are reachable only by constructing a `BoardPlacerConfig`
directly. The agent-facing surface exposes almost none of it:
- `pcb_writer.build_pcb(spec, out, *, place_board=False, refine=False, …)` →
  `_place_board(circuit, refine=refine)` — no `global_place`/`fd_adaptive`/
  `refine_objective`.
- `authoring/__init__.build_project(…, place_board=False, refine_board=…)` →
  forwards only `place_board` + `refine`.
- `server.py` MCP tools: `build_pcb(spec, out)` (exposes *nothing* — not even
  `place_board`!), `build_project(…, place_board=False)`, `place_board(spec, out,
  refine=False)`.

**Task:** add a placement-strategy seam — cleanest is a single optional param that
build_pcb forwards into `place_board`, e.g. `placer: BoardPlacerConfig | None` (or
a small `placement="cascade"|"global"` enum + booleans) — and thread it through
`build_project` and the three MCP tools. Keep every default exactly as today
(`place_board=False`, cascade) so the change is byte-identical off the new path.
Add a test that `build_pcb(place_board=True, placer=global+adaptive)` emits the
adaptive floorplan.

### 5b — defaults / when-to-use decision (design, then wire)
The oracle says the choice is **not** one-size-fits-all:
- **Small boards (≤~13p):** `global_adaptive` is *strictly* better — routes clean
  (dirty 0) **and** 30–69 % shorter than the cascade. Safe to prefer.
- **Large boards (~47p):** `global_adaptive` is **−39 % shorter but dirty 1**,
  while the cascade is **dirty 0 but long**. Not strictly better — it trades one
  residual violation for a third less wire.

So decide: does `place_board=True` stay cascade-by-default (conservative, clean)
with global as an opt-in strategy, or pick the strategy by part-count? Recommend
**keep cascade the default; expose global as an explicit strategy**, and document
the trade. Don't silently flip the default.

### 5c — close the global placer's last residual (dirty 1 → 0 on large boards)
`global_adaptive` lands mcu at dirty 1 (gap_min 1.41). Cheap things to try, each
oracle-checked:
- Escalate the adaptive clearance **one band past** the first 0-overlap solution
  (more channel margin — does the last net route?).
- A **light per-net cleanup** after global place (the autorouter already supports
  per-net iteration), or a single targeted local move on the offending pair.
- Raise the comfort target the *placement* spreads to (the 0-overlap criterion is
  legality, not routability margin).
The goal is a fab-clean (dirty 0) global board so 5b can recommend it
unconditionally on large boards too.

### 5d — end-to-end demonstration (the CLAUDE.md loop)
Prove the whole stack from the agent's seat: a spec → `build_project(place_board=
True, placer=global+adaptive)` → `kicad-cli drc` → `autoroute` → render + eyeball,
on the routable solar_charger `mcu_touch_display` subset (and a small fixture).
Date-stamp the render folder (`renders/phase15/slice5-e2e-YYYY-MM-DD/`).

## Future slices (research, after integration lands)
- **Idea B — connection-aware orientation:** rotate footprints so a net's pads
  face each other before routing (the global placer holds rotation fixed = idea
  B deferred). Optimise the *validated* objective; ρ-gate any new term. (Note: a
  parallel *schematic*-side connection-aware-orientation exp exists on branch
  `sch-gd-orientation` — different surface, possibly transferable intuition.)
- **Idea D — connectivity clustering:** the global placer already gets clustering
  "for free" (idea D emerges from idea C), so D is largely subsumed; only pursue
  if a board needs explicit cluster constraints the springs don't discover.

## Env / harness (re-establish each session — unchanged from slices 1–4)
- **Work in the worktree** `~/SilkRoute-phase15` (branch
  `phase-15-placement-routability`); the shared tree gets switched by other
  sessions. Run python with the main venv + PYTHONPATH override:
  ```
  WT=~/SilkRoute-phase15/kicad_mcp
  cd $WT && PYTHONPATH=$WT ~/SilkRoute/kicad_mcp/.venv/bin/python …
  ```
  (the Bash tool resets cwd after every call — set `cd $WT &&` each time).
- Oracle env: `KICAD_BUNDLED_PYTHON=~/.local/opt/AppDir/bin/python3.11`,
  `FREEROUTING_JAR=~/.local/share/kicad/10.0/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-2.2.4.jar`,
  `FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java`. Route **sequentially** (concurrent
  Freerouting collides on `-host kicad-mcp`); add retry; **no `+` in emitted
  filenames**. mcu route ≈ 35 s × k. Full 115-part board is infeasible (>7 min) —
  use the 47-part `mcu_touch_display` subset (`scratch/solar_subset.py`).
- Harnesses (gitignored `scratch/`): `route_corpus.py`, `route_corr.py`,
  `route_accept.py`, `_p2_diag.py`, `_p2_adaptive_oracle.py`, `solar_extract.py` /
  `solar_subset.py`. ⭐ Re-scoring a *new proxy* against the slice-1 oracle is
  FREE — `gen_population` is deterministic, so regenerate members and correlate
  vs the stored `exp_results/phase15_proxy_data.jsonl` dirty (byte-faithful).
