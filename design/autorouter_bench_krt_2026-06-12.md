# Autorouter bench: KiCadRoutingTools vs Freerouting (2026-06-12)

> ⚠ **SUPERSEDED for the ENGINE CHOICE — this bench measured KRT 0.15.11.**
> Its conclusion ("KRT routes worse, never swap it in"; BQ capstone FR 1/0 vs
> KRT 4/11) was retired by SR-1456 on 2026-09-06. Re-measured 2026-09-05 on the
> same pre-route boards, KRT **0.22.0** under `--escalation board` is at parity
> on 6 of 7 golds and beats FR 2.2.4 on bq25622 (1u/0e vs 3u/0e, 9.8 s vs
> 21 s) — see `design/routing_placement_strategy_2026-09-06.md`.
>
> What is still current here is the **method**: same pre-route boards, DRC in
> place, baseline-subtracted. The numbers below are history, and the reason
> this file is kept: an engine verdict is a bench result with a date and a
> version on it, never a standing rule.

**Question.** Is there a better autorouter than Freerouting, or should we
build an LLM-native one? Landscape survey (memory:
`project_autorouter_landscape_20260612`) shortlisted **KiCadRoutingTools**
(github.com/drandyhaas/KiCadRoutingTools, MIT, Python + Rust A* core,
operates directly on `.kicad_pcb`, per-net routing + blocking analysis,
built for Claude-driven pipelines). This bench measures it head-to-head on
the hardest board we have.

**Harness.** `kicad_mcp/scratch/exp_krt_bench_20260612.py` (untracked, per
scratch convention; results in `scratch/krt_bench_20260612/`). Mirrors
`test_post_route_pour_flow_reaches_floor_one` exactly: BQ25622 golden,
In2 stripped, strategic copper stamped, inner links with planned SW pour,
rescue-ability wide-net order. The SAME stamped pre-route board goes to
each backend; post-route each gets the SW island + F.Cu GND flood pours,
refill, DRC. Scored on top-level `unconnected_items` + severity errors.
KRT = v0.15.11 prebuilt (`~/.local/opt/KiCadRoutingTools`, own venv).

## Results

| condition | unconnected | errors | route time | notes |
|---|---|---|---|---|
| FR 2.2.4 (default jar) | **1** | **0** | 15-17 s | the capstone floor: PMID pad-17 exit only |
| FR 1.9.0 (xvfb) | 2 | 0 | 29 s | re-confirms s12: no 1.9.0 advantage on this placement |
| KRT defaults (`--max-ripup 3`) | 6 | 9 (incl. a BTST/VBUS **short**) | 1.2 s | defaults grid 0.1 / clearance 0.25 / track 0.3 — too coarse for 0.4 mm WQFN |
| KRT tuned (grid 0.05, clr/track 0.2, power widths, ripup 8) | 5 | 9 | 0.9 s | short gone; SDA/SCL/BAT still "boxed in" |
| KRT margin 0.06 (vs 0.01) | 5 | 9 | 1.0 s | violation actuals IDENTICAL → obstacle-model gap, not router greed |
| KRT grid 0.025 + `--nets "*" "!GND"` | 4 | 11 | 1.9 s | SCL closed; GND-track violations gone; marginals move 0.1875→0.1975 (= grid quantum) |

## Verdict: NOT a drop-in replacement; the diagnostics ARE the prize

**Routing quality (this board class): FR 2.2.4 wins decisively** (1/0 vs
4/11). KRT cannot close BAT 8 / SDA / SW-C8 that FR closes, and its routed
copper fails KiCad DRC in three measured classes:

1. **Grid-quantized clearance encroachment** — actuals land one grid
   quantum inside the rule (0.1875 @ 0.05 grid, 0.1975 @ 0.025 grid);
   `--routing-clearance-margin` does NOT move them (identical actuals at
   0.01 vs 0.06). This is KRT's own README known-issue SR-70. Upstream-fixable.
2. **Obstacle-model gaps around special pads/vias** — 0.1945 vs U1 pad 3
   `<no net>`, 0.15 via vs U1 SYS pad 9, and 0.049-0.095 track-vs-stamped-
   via (our wide-net vias under-modelled). Parser/model bugs, reportable.
3. **No plane-net concept** — it routes GND as tracks unless excluded
   (`--nets "*" "!GND"` = the FR plane contract; closed 1 item + killed a
   violation class when applied).

**LLM ergonomics: every claim verified, and it's genuinely good.**
- Blocking analysis **independently named our measured residue pads**
  (U1.15 GND, U1.17 PMID, U1.9 SYS — the exact pads sessions 13-16
  measured to via precision) and emits actionable hints with current vs
  suggested parameters.
- `JSON_SUMMARY` per run: routed/failed nets, failed pads with coords,
  ripup pairs, iteration counts.
- **15-30x faster than FR** (1-2 s vs 15-30 s) — fast enough to live
  INSIDE a probe loop like `generate_inner_links`' ladder, where FR's 15 s
  + DSN round-trip never could.
- Per-net routing, guide corridors, layer costs, via costs all live flags
  (vs FR's measured-dead knob surface).

## Recommendations

1. **Keep FR 2.2.4 as the production router.** Nothing changes in the
   shipped flow; the floors stand.
2. **Adopt KRT as a DIAGNOSTIC backend, not a router**: its blocking
   analysis + JSON summary at 1-2 s/run is the per-net explainability
   instrument the program has been hand-building. Candidate integration:
   a `diagnose_routability(pcb)` tool that runs KRT and returns the
   failed-pads + blockers JSON — placement feedback at build time, before
   any FR run. This directly serves the placement-density mainline (the
   named root cause): a placer iteration loop scored by KRT diagnostics
   is ~100x cheaper than one scored by FR routes.
3. **File the two upstream bugs** (clearance margin not applied to grid
   quantization; stamped-via/no-net-pad under-clearance) — single-dev
   project, daily commits, likely fast turnaround. Re-bench after.
4. **Don't build a custom router from scratch.** If the program ever
   needs its own, fork KRT's MIT Rust core; the gap to FR is three
   measured bug classes, not architecture.

Env notes: KRT at `~/.local/opt/KiCadRoutingTools` (deps venv at
`.venv` inside it: numpy/scipy/shapely; rust binary
`rust_router/grid_router.so` from release v0.15.11 via `build_router.py`).
FR 1.9.0 xvfb wrapper: `kicad_mcp/scratch/dogleg_20260612/java_xvfb.sh`
(main checkout).

## Integration: `diagnose_routability` (shipped this session)

`kicad_mcp/autorouter/routability.py` + two MCP tools in `server.py`
(`diagnose_routability`, `routability_diagnostics`). Tests:
`tests/test_diagnose_routability.py` (8 hermetic parser tests on captured KRT
stdout + 1 live probe gated on KRT availability; all green).

- **Read-only**: KRT routes into a discarded temp file; the input board is
  never modified (no `--overwrite`). The value is the *diagnosis*, not the
  route — production routing stays Freerouting via `autoroute`.
- **Output**: per failed net → blocking obstacle nets + a
  **placement / congestion / unknown** classification (parsed from KRT's
  "no rippable blockers found" / "previously-routed nets blocking" verbose
  lines), plus failed-pad coords from `JSON_SUMMARY`. `placement_bound` is the
  actionable subset for the placer — the datasheet-density mainline.
- **External-tool discovery** mirrors the Freerouting backend exactly:
  `KICAD_ROUTING_TOOLS_DIR` (+ optional `KICAD_ROUTING_TOOLS_PYTHON`),
  defaulting to `~/.local/opt/KiCadRoutingTools/.venv`. `available()` returns
  an actionable reason; `diagnose_routability` returns `{ok: False,
  available: False}` (never raises) when KRT is absent, so callers treat it as
  "no diagnosis available", and CI skips the live test cleanly.

## Fork question — recommendation: GitHub fork as a hedge, NOT vendor

The dependency is **non-critical and pin-frozen**: we use KRT only for
diagnosis (the routed output is discarded), production routing is unaffected,
and our integration shells out to a pinned external install (v0.15.11, recorded
in its `VERSION` file; re-fetchable via `build_router.py --tag v0.15.11`).
Nothing we run touches upstream at runtime, so if the repo vanished tomorrow
our checkout keeps working indefinitely. Graduated plan:

1. **Now (done):** pinned external install, decoupled via env var, graceful
   skip when absent. No vendoring — we don't take on fork maintenance for a
   diagnostic aid.
2. **Cheap insurance — fork on GitHub.** 30 seconds, free, gives a durable URL
   surviving upstream deletion + a place to push fixes + the option to switch
   our pin to the fork if upstream stalls. This is the "modify it ourselves"
   capability without the maintenance burden of a subtree/submodule.
3. **File the 2 bugs upstream as a responsiveness probe** (clearance-margin vs
   grid-quantization = their known issue SR-70; under-clearance vs no-net
   pads/stamped vias). The dev's turnaround tells us empirically whether we'll
   ever need to rely on the fork. **Caveat that weakens the fork case:** both
   bugs are routing-*output*-quality bugs — for our diagnostic use we discard
   the output, so they don't actually affect us. We may never need them fixed.
4. **Only vendor (subtree/submodule + local Rust mods) if** we start relying on
   modifications to the *diagnostic path* itself (e.g. a clean `--diagnose-json`
   mode, or obstacle-model fixes that improve blocking attribution and upstream
   won't take). Not needed today.

Bottom line: fork-severity should match dependency-criticality. KRT is a
non-critical, pin-frozen diagnostic aid → a GitHub fork is the right-sized
hedge; full vendoring is premature.

### Fork DONE → now a PRIVATE standalone repo (2026-06-12)

- Repo: **github.com/gchen19/KiCadRoutingTools** — created as a fork of
  `drandyhaas/KiCadRoutingTools`, then made **PRIVATE**. Making a public-repo
  fork private is only possible by DETACHING it from the fork network, so it is
  now a standalone private repo (`isFork:false`, `parent:null`). This is fine:
  we never intended to PR upstream, and upstream sync is unaffected (below).
- **Branch model:** `silkroute` is the **default branch** and our durable
  integration line (= upstream `main` + our patches; carries the locked-copper
  fix). **Merge all our work into `silkroute`.** `main` stays a clean mirror of
  upstream. (Topic branches must NOT use the `silkroute/` namespace — a ref
  named `silkroute` and `silkroute/x` can't coexist, D/F conflict.)
- Local checkout `~/.local/opt/KiCadRoutingTools` remotes: `origin` → the
  private repo, `upstream` → drandyhaas original. Push to `origin`; pull
  upstream via `git fetch upstream && git merge upstream/main` — the `upstream`
  git remote is independent of GitHub's fork-network link, so detaching did NOT
  break sync (verified: `git fetch upstream` → 5697c6a).
- **Working tree pinned at `c49fa9c` (VERSION 0.15.11)** — the exact source
  the diagnostic integration was built + tested against, matching the
  downloaded `grid_router.so` (release v0.15.11). `origin/main` is 3 commits
  ahead; deliberately NOT advanced (don't bump the dep as a side effect).
  To adopt upstream later: fetch, re-run `build_router.py`, re-run
  `tests/test_diagnose_routability.py`, then move the pin.
- Decision: do NOT file upstream (don't burden the solo dev) — fix in the fork.

### Fork fix: locked-copper parsing (commit cc96f8e, branch silkroute)

Investigating the "bug 2" via-clearance violations found the real, clean root
cause — **KRT's parser silently drops user-locked copper.** The KiCad-9
via/segment regexes only tolerated an optional `(free ...)` between
`layers`/`layer` and `net`; KiCad 10 emits `(locked yes)` there, so every
locked track/via failed to match and was never parsed — invisible to both the
obstacle map (other nets route through it → clearance DRC) and connectivity.

Measured on the pre-stamped 4-layer bench board: parsed vias **17 → 40** (23
locked vias were being dropped). After the fix the two large foreign-via
clearance violations (0.049 / 0.085 mm vs a 0.2 mm rule) **disappear** and one
unconnected item **closes** (4 → 3) — locked copper now feeds the per-net
obstacle cache automatically, no obstacle-logic change needed. No change to
routable-copper behavior; `tests/test_locked_copper_parsing.py` (in the fork)
pins it; our `tests/test_diagnose_routability.py` still 9/9 green against the
patched checkout. This fixes the universal "lock my hand-routing, autoroute the
rest" workflow.

**Not fixed (left to upstream):** the remaining 11 errors are all the SR-70
sub-cell quantization class (≤0.0125 mm inside the rule; worst 0.05 = one cell,
a via-near-pad floor). That's a delicate discretization trade-off (a blunt
floor→ceil over-blocks fine-pitch corridors and would *break* routability) and
issue SR-70 is already open with the maintainer's own floor→ceil plan — not worth
a risky speculative change in the fork.

### Pin update

Working checkout `~/.local/opt/KiCadRoutingTools` now on branch
**`silkroute`** (cc96f8e = origin/main 5697c6a + the parser
fix), pushed to the fork. The `grid_router.so` binary stays **v0.15.11** — the
fix is pure-Python (obstacle map is computed in Python, fed to the Rust core),
so no rebuild. To advance later: rebuild only if a Rust-side change is made.
