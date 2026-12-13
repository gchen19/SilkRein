# KRT improvements — next-session kickoff (2026-06-15)

Continuity doc for the KiCadRoutingTools (KRT) improvement thread. Captures what
shipped, what's settled/refuted (so we don't redo it), and the prioritized
backlog with concrete starting points. KRT is the submodule at
`references/KiCadRoutingTools` (private fork, branch `silkroute`).

## Update 2026-06-17 — issue SR-5 (push-and-shove) is unblocked, ready for next session

The KRT backlog is now tracked as GitHub issues on `gchen19/KiCadRoutingTools`
(#1–#6). Since this doc was written, the Tier-1/2 items shipped on
`origin/silkroute` (HEAD `7f35ebc`): fine-pitch dogbone fanout, prune-count
unification, residual same-net DRC repairs, the region-aware DRC enabler, and the
local CI gate. Two further PRs are open against `silkroute`:
- **PR SR-7 (issue SR-2)** — rect + layer-aware dogbone clearance gate, skip unroutable
  nets. kit single-ended 184→185 (default) / 190 (`--retry`), full-pipeline DRC 0.
- **PR SR-8 (issue SR-3)** — escape-scoped clearance: emit `krt_clearance` zone +
  `.kicad_dru` + router `--region-rules`; verified against KiCad 10's own DRC.

**Issue SR-5 — doc-02 push-and-shove (shove-lite + a track-congested fixture) — is now
available to work next session.** Its blocker is cleared: the `stress-test-router`
corpus is provisioned at `$STRESS_DIR` (default `~/Documents/kicad_stress_test`) —
**15 unrouted boards**, 2-layer keyboards (`piantor`, `megadesk`) through 4-layer
SoCs (`glasgow_revC` 251 nets, `hackrf_one` 379) and 6-layer `spirit_cm5` (449
nets); all parse with the repo parser and are stripped (0 residual segments).
Nothing committed (corpus lives off-repo). The pcbnew prep steps used the KiCad-10
AppImage python `~/.local/opt/AppDir/bin/python3.11` (pcbnew 10.0.0); `gh` is authed.

Next-session plan for #5:
1. Route the corpus (or a dense subset) per the `stress-test-router` skill /
   `tests/stress/RUNBOOK.md` to find a genuinely **track-congested** board (movable-
   copper-bound, *not* pad-pitch-bound like kit — see the doc-02 REFUTED note
   below). Density-first candidates: `spirit_cm5` (L6, 449 nets), `hackrf_one`
   (L4, 379), `lumenpnp_mobo` (262), `glasgow_revC` (L4, 251).
2. Implement **shove-lite** (windowed, B-aware rip-reroute of the named blocker)
   reusing the rip-up + grid A*; `blocking_analysis.py` names the blocker,
   `rip_up_reroute.py` / `reroute_loop.py` are the hook. Measure recovered nets vs
   baseline; do **not** re-test on kit (refuted).

## Resume / setup (per-checkout, not version-controlled)

```bash
cd references/KiCadRoutingTools
git submodule update --init                 # if fresh; submodule is private fork
python3 -m venv .venv && .venv/bin/pip install numpy scipy shapely pytest
python build_router.py --from-source        # cargo build; default download = wrong (upstream) fork
```
Run everything via `.venv/bin/python`; test drivers shell out to `python3`, so
`export PATH="$PWD/.venv/bin:$PWD:$PATH"` first. Validation loop on any board:
`check_drc.py` + `check_connected.py` + `check_orphan_stubs.py`. Cross-cutting
rule: judge by that full loop on the `kicad_files/` corpus, never by the metric
a change targets in isolation. Baseline scoreboard + all findings:
`references/KiCadRoutingTools/experiments/d1_baseline_20260613/SCOREBOARD.md`
(gitignored, local-only). KRT research backlog: `docs/research/01..05` + README.

## Shipped this session (KRT `silkroute` HEAD `a520d81`, pushed)

- **doc 01 — connectivity-model-aware orphan-stub prune.** `prune_orphan_stubs.py`
  + enriched `check_orphan_stubs.py`. Key finding: the *detector* was the real
  problem — it over-counted (blind to pad extents, zone fills, T-junctions,
  tolerant junctions), and a naive prune of those false positives regressed
  connectivity 13→27 on kit-dev. Fix = both detector and prune consult
  `check_connected`'s full model. Corpus: sonde 3→0, flat 10→0, interf_u 61→22
  (keeps the 22 *real* rip-up remnants), kit 7→0; prune then clears interf_u's
  22 → 0, zero DRC/connectivity regression. Test: `tests/test_orphan_prune.py`.
- **F2 — escape-stub self-crossing repair.** `repair_escape_crossings.py`. Root
  cause: `bga_fanout`'s 45° transverse escape leg + `route.py` anchoring the
  main route to the grid-snapped leg *tip*, so the route departs across the
  net's own leg. Repair re-attaches to the leg elbow / endpoint-snaps, deleting
  the redundant leg+bridge. Two gates: per-net reachability (partition
  unchanged) + board-level **strict DRC reduction** (clean boards left
  byte-identical, never adds a violation). interf_u: SEGMENT-CROSSING-SAME-NET
  15→1, DRC 25→11. Wired as Step 5 of `tests/test_interf_u.py`. Test:
  `tests/test_escape_crossing_repair.py`. SilkRoute pointer bump: `b5bbb6c`.

## Settled / retired / REFUTED (do not redo)

- **doc 03 (differential pairs) — already fixed at HEAD.** Multipoint LVDS 7/7;
  `--no-fix-polarity` rejects crossing legs and reports FAILED honestly (SR-102 /
  SR-90 both pass). Remaining value only on a harder USB-C dual-row fixture (none
  exists yet).
- **doc 05B (cost-knob tuning) — demoted for kit.** The two highest-leverage
  knobs (`--max-ripup` 10→30, `--ordering inside_out`) gave BYTE-IDENTICAL
  completion (121/207). Still a fine *general* tool for other boards.
- **doc 02 (push-and-shove) — REFUTED for kit (corrects F5).** Upper-bound test
  (rip a blocker's ENTIRE net) on 6 failed kit nets recovered 0/6. The 86
  failures are boxed in by the **static 0.5 mm-pitch pad field** (~0.2 mm
  copper-free gap between adjacent pads — no 0.2 mm track + clearance fits), NOT
  by movable committed copper. kit's gap is **design-rule-vs-pad-pitch bound**,
  not shove-recoverable. Re-test shove only on a genuinely *track*-congested
  fixture before investing.
- **prune → SilkRoute pipeline integration — deferred.** Every real SilkRoute
  board tested has 0 removable orphans (Freerouting leaves no antenna cruft;
  solar_charger 1181 segs clean). Hook point when needed:
  `kicad_mcp/kicad_mcp/autorouter/cooperative.py::cooperative_route` (~L164,
  after the KRT finish pass), subprocess via the KRT venv like
  `routability.py`. Cheap interim: add `prune_orphan_stubs --dry-run` to the
  `review-routed-board` QA skill to watch for the trigger.

## Prioritized backlog

### Tier 1 — direct follow-ons (tractable, reuse the gated-repair pattern)
1. **De-loop / route self-intersection pass.** F2's lone residual (`/PC-A3` @
   144.345,89.10) is a **redundant loop** — two parallel same-net paths to the
   same node, crossing. Detect a same-net cycle, remove the redundant branch (or
   2-opt uncross), reuse the F2 reachability + strict-DRC gates. Closes interf_u
   15→0. Lowest risk. Start from `repair_escape_crossings.py`'s structure.
2. **`/MA9`-over-VCC-plane via defect.** interf_u's other 11 violations (6
   via-segment + 1 via-via + 1 via-drill, all at 164.50,134.00) are a signal via
   dropped on the VCC plane. Root-cause the via placement; contained correctness.
   With #1, interf_u → 0 DRC.
3. **Unify `prune_orphan_stubs._net_orphan_count` with the enriched detector**
   (one-model principle; trivial; currently conservative-but-stale).

### Tier 2 — the real completion lever (F5-corrected)
4. **Fine-pitch escape: via-in-pad / dogbone fanout to an inner layer.** The
   physical fix for the pad-pitch-bound kit failures (SR-86): inner-row 0.5 mm
   pads can't escape on F.Cu at any rule that fits the gap, so escape via a
   via-in-pad/dogbone to an inner layer. doc 04-adjacent (via topology). Highest
   value for kit's 121/207. Real feature build.
5. **Escape-scoped design rules (0.15/0.15 under dense fields)** — doc 05C
   (per-region rules); the cheaper complement to #4. The SR-70 exact-clearance
   machinery is the natural place to make clearance position-aware.

### Tier 3 — standing backlog (feature-class, demand-driven)
6. **doc 04B — 3+-pad stub layer-swaps** (multipoint completion; medium,
   self-contained in the layer-swap + multipoint re-route path).
7. **doc 05B — `tune.py` cost-knob search** (cheap general tool; low value for
   kit per F5, may help other boards).
8. **doc 05A — global congestion router / per-pin layer assignment**
   (PathFinder-style; the big architectural lever; per-pin layer choice for
   dense fields lives here).
9. **doc 04A — blind/buried vias (HDI)** (large, demand-driven) and **re-test
   doc 02 push-and-shove on a track-congested fixture** before fully discarding.
   → **issue SR-5, now unblocked** — the stress corpus is provisioned; see the
   2026-06-17 update at the top of this doc.

## Recommended order
#1 (de-loop) → #2 (/MA9) takes interf_u to 0 violations and finishes the
repair-pass thread. #4 (fine-pitch dogbone) is the bigger, higher-value play for
real completion gains. Tier 3 is demand-driven.

## Coordination note
`phase19-krt-closure-kickoff` is shared with a concurrent "placement
oracle / datasheet→placement" workstream (heavy commit traffic). KRT itself was
untouched by it (pointer stayed `a520d81`). Sync before large edits; commit KRT
on `silkroute` then bump the SilkRoute pointer (see
`design/krt_submodule_codev_2026-06-13.md`).
