# KRT improvements — session results (2026-06-15)

Results for the backlog in `krt_improvements_kickoff_2026-06-15.md`. Tier 1
(#1–#3) and the Tier 2 lever (#4) are **shipped + validated**; #5 is **deferred**
research-grade with design notes. All work is on the KRT submodule
(`references/KiCadRoutingTools`, branch `silkroute`); SilkRoute itself only needs
a pointer bump. Everything is in the working tree, **not yet committed** (see
"Commit steps").

Cross-cutting validation rule honoured throughout: judged by the full loop
(`check_drc.py` + `check_connected.py` + `check_orphan_stubs.py`) on the
`kicad_files/` corpus, never the targeted metric alone. 25/25 pytest unit tests
green.

## Shipped

### #2 — `/MA9`-over-VCC-plane via defect → **a PARSER bug** (`kicad_parser.py`)
The reported "signal via coincident with a VCC stitching via at (164.50,134.00)"
was **not** a router defect — the board is correct. `extract_vias`' KiCad-10
name-form pass (`kicad_parser.py:1197`) used an unbounded `.*?` under `re.DOTALL`:
on a board whose vias use numeric `(net <id>)` form it skipped each via's own net
+ uuid and ran downstream to the first name-form `(net "name")`, **synthesizing a
phantom via** at the numeric via's coords stamped with an unrelated net + a
segment's uuid. interf_u carried exactly one such phantom → 8 spurious DRC
violations (6 via-seg + via-via + via-drill).
- **Fix:** temper the gap so it cannot cross a `(uuid`/`(via` token — each
  element's uuid sits right after its net, so the match is scoped to one via
  block at any nesting depth; numeric vias correctly fall through to the numeric
  pass. Verified against ground-truth balanced-paren via counts on the whole
  corpus (phantom removed on the 3 interf_u boards, every other board unchanged),
  and against a fixture with tenting/free/deeply-nested-padstack name-form vias.
- **Impact beyond interf_u:** any KRT DRC/connectivity run on a numeric-via board
  with a downstream name-form net was inflated by one phantom via. (F2's relative
  DRC gate was unaffected — the phantom was constant across runs.)
- **Tests:** `tests/test_locked_copper_parsing.py` +2 (phantom not synthesised;
  name-form via coords correct).
- **Separate pre-existing bug NOTED, out of scope:** `extract_nets` returns 0
  nets for `lvds_converter_dualclk_gnd.kicad_pcb` (its net table form isn't
  parsed), so that board's 9 name-form vias are dropped entirely — independent of
  this fix (both before/after = 0 there). Worth a follow-up.

### #1 — de-loop / self-intersection → `repair_self_loops.py` (new)
interf_u's residual after F2 was 1 `SEGMENT-CROSSING-SAME-NET` + 2
`PAD-DRILL-VIA-DRILL-SAME-NET`, all on `/PC-A3`. Measured finding: **both
crossing branches are load-bearing** (removing either chain disconnects a pad),
so the kickoff's "remove the redundant branch" does not apply — the geometry-
preserving **2-opt uncross** does. Two gated repairs (same gates as F2:
reachability unchanged + targeted defect strictly down + board DRC no-regress,
clean board byte-identical):
- **split-at-crossing** — insert a shared vertex at the intersection,
  subdividing both segments (same copper, crossing → 4-way junction).
- **via-nudge** — push a via off a too-close same-net pad drill along the
  pad→via axis, dragging its incident segment endpoints.
- **Result:** interf_u pipeline **11 → 0 DRC** (8 phantom via #2, 1 crossing +
  2 drill via this pass), all nets connected, orphans 22→22 (prune's job),
  idempotent. Wired as Step 6 of `tests/test_interf_u.py`.
- **Tests:** `tests/test_self_loop_repair.py` (split, nudge, clean-untouched).
- Also clears the 4 same-net crossings the denser #4 routing leaves on kit
  (handled by F2's re-elbow, with this pass as backstop).

### #3 — one-model prune detector (`prune_orphan_stubs.py`, `check_orphan_stubs.py`)
`_net_orphan_count` had drifted to the legacy centre-only heuristic (check (a)
only) while the published lint had been enriched (pad extents, zone pours,
T-junctions, tolerant junctions). Extracted the enriched detector into a single
in-memory helper `check_orphan_stubs.find_net_orphans(...)` and pointed BOTH the
file-level lint and the prune gate at it (the prune also now consults zones).
Pure refactor of the lint (interf_u still 22 orphans); prune still drives
interf_u 22→0 clean. **Test:** `tests/test_orphan_prune.py` +1 (gate count ==
lint count invariant).

### #4 — fine-pitch dogbone escape → `qfp_dogbone_fanout.py` (new) — the big lever
The 86/207 kit failures are at U102 (LQFP-100) / U301 (TQFP-144), 0.5 mm pitch,
~0.2 mm copper gap — a 0.2 mm track + 2×0.2 mm clearance can't fan out laterally
on the surface. A *radial* escape fits (parallel stubs sit a full pitch apart),
so the fix is a **dogbone**: per peripheral signal pad, a 0.15 mm escape stub to
a via that drops the net onto an inner layer (wide open at these fields), where
it fans out freely. Adjacent vias at one pitch would collide, so via depth is
**staggered by along-edge parity** (two rows; diagonal neighbours ~0.707 mm
apart clear a 0.4 mm via at 0.2 mm). Each dogbone is emitted only if it clears
foreign copper + already-placed dogbones; the rest fall back to the surface (no
regression). Runs **before** `route.py`.
- **Result (full kit pipeline, identical settings):** single-ended
  **121/207 → 184/207** (+63), multipoint pads 151→195, **DRC-clean**, orphans
  ≤2. Wired into `tests/test_kit_route.py` (Step 0 + repair passes; `--no-dogbone`
  reproduces the 121 baseline).
- **Default via 0.4 / drill 0.2** (0.1 mm annular ring, fab-safe). Tuning
  `--via-size 0.35` reaches **186/207** but at a fab-marginal 0.075 mm ring —
  left as an opt-in, not the default.
- **Tests:** `tests/test_dogbone_fanout.py` (fine-pitch row fanned + DRC-clean
  via stagger; coarse component skipped).

## Deferred

### #5 — escape-scoped design rules (0.15/0.15 under dense fields) — DEFERRED (research-grade)
#4 already realises the escape-scoped *principle* at the global 0.2 mm bar (the
dogbone stub is 0.15 mm but every clearance honours 0.2). #5's incremental value
is to relax **clearance** to 0.15 mm only inside the dense escape region so the
remaining ~21–23 failures (and the 46 collision-skipped dogbones) fit. That is
genuinely doc-05C: it needs a **per-region design rule** — the final DRC must
accept 0.15 mm *there*, which means (a) emitting a KiCad rule area around each
fine-pitch field, (b) making `check_drc.py` region-aware (it currently has only a
single global clearance — confirmed no rule-area support), and (c) making the
router's obstacle/cost machinery position-aware. The SR-70 exact-clearance code
(`obstacle_map.py` / `obstacle_cache.py` / `routing_utils.py`) is where the
position-aware clearance belongs. Demand-driven; do it when the last ~20 kit
nets are worth the per-region-DRC machinery.

## Commit steps (not yet done — awaiting go-ahead)
KRT submodule on `silkroute` (currently `a520d81`):
- modified: `kicad_parser.py`, `check_orphan_stubs.py`, `prune_orphan_stubs.py`,
  `tests/test_interf_u.py`, `tests/test_kit_route.py`,
  `tests/test_locked_copper_parsing.py`, `tests/test_orphan_prune.py`, `.gitignore`
- new: `qfp_dogbone_fanout.py`, `repair_self_loops.py`,
  `tests/test_dogbone_fanout.py`, `tests/test_self_loop_repair.py`

1. Commit + push KRT `silkroute` (suggest splitting: parser #2, repair #1, prune
   #3, dogbone #4 — or one "KRT backlog #1–#4" commit).
2. Bump the SilkRoute submodule pointer and commit in the superproject.

## Regression status
25/25 pytest unit tests green. Routing-script regressions clean: sonde_u 26/26,
flat_hierarchy 33/33, fanout_and_route OK, interf_u 0 DRC, kit 184/207 DRC-clean
(`test_diff_pair_route` fails only on a missing generated fixture — pre-existing).
