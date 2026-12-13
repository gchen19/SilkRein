# PCB placement lane (SR-1009) — kickoff, 2026-08-22

**Written after:** the 2026-08-21/22 sprint on SR-1009. Supersedes the ranked
table in `design/pcb_placement_datasheet_research_2026-08-17.md` §3 and
`design/placement_kickoff_next_2026-07-19.md`. Every number below is from the
live issue/PR state on 2026-08-22, not from session memory.

## Where SR-1009 stands

The epic's finding was that the rule-primary placement path (Gen 2,
`layout_considerations`) was built, measured, and **unreachable from the MCP
surface** while the tools an agent could reach still advertised the refuted
figure-resemblance objective. That is now fixed, and the lane has the cheap
routing truth it lacked.

| lane | issue | state | landed as |
|---|---|---|---|
| 1 — expose the rule path to agents | SR-1010 | **CLOSED** | PR SR-1035 — `grade_layout_considerations` + `place_by_rules` MCP tools, `place_considerations` on `build_project` (and the sharper finding: `place_intent=False` was forwarded unconditionally, so a recipe build got the plain HPWL cascade — neither datasheet objective) |
| 2 — fix the agent-facing narrative + silent degradation | SR-1011 | **CLOSED** | PR SR-1036 — docstrings name rule compliance as the bar; `placement_mode` / `datasheet_ref_engaged` reported. Instrumented: precise-angle placement fired on **0 of 29** recipes (`intent_ref` preempts `datasheet_ref`), not 1 of 29 |
| 3 — route-free routability proxy (NSLW + RUDY) | SR-1012 | OPEN, claim **EXPIRED**, branch has **0 commits** | — (handover notes on the issue: `rudy()` / `routability_features()` already exist in `authoring/pcb/routability.py`; oracle = M5 floor + vias/track; seeds from the fast golds; route study arms with the edge ring) |
| 4 — sweep placement order | SR-1013 | **CLOSED** | PR SR-1040 — `pack_order` knob, default `height` kept: `width` wins 14–23 % HPWL on 4/7 corpus boards, **loses 27 % on tps59124**, and is FR-neutral where measured. tps59124's FR A/B (≈5 h) is still unrun |
| 5 — backfill `layout_considerations` | SR-1014 | OPEN | **PR SR-1055 open** — derives rules from recipe metadata for the 21 zero-rule recipes (91 % recall vs the hand transcriptions) |
| 6 — power-flow anchors | SR-1015 | **measured, shipped OPT-IN** | `pack_order="power_flow"` — anchors derived from the circuit (net-name rail roles + non-ground hop distance), NOT from `build_power_tree` (degenerate on authored specs: 21/21 boards report EVERY rail a top-level source, 0/21 regulators carry a power_in/out pin). **−35.3 % HPWL, 21 wins / 3 no-flow ties / 0 losses over 24 boards** (incl. −30 % on tps59124, where SR-1013's `width` *lost* 27 %), but the rule gate is **flat (+0.002)** and the FR arm is **unrun** ⇒ default stays `height`. `design/power_flow_anchors_1015_2026-08-23.md` |
| 7 — mask-based hard constraints | SR-1016 | OPEN, `deferred` | — |
| 8 — expose `route_feedback` as an MCP tool | SR-1044 | OPEN, claim **EXPIRED**, branch has **0 commits** | — (SR-1034, its unbounded case, has **PR SR-1049 open**: the hang was sch_gd's lever selection on the tps59124 fixture, not the router) |
| 9 — toy suite + `pcb_ledger.json` + ratchet | SR-1045 | **CLOSED** | PR SR-1054; re-blessed in PR SR-1067 (SR-1064) |

**Defects the toys found, all fixed and merged:**

- SR-1050 → PR SR-1060 — the decap snap pushed the cap off an explicit outline;
  the legalizer had no notion of the outline at all. Now: snap clamp + every
  movable part carries the outline as a keep-in region (a push that would
  escape goes to the free partner) + decouplers re-snap after a wedge escape.
  Gold corpus byte-identical; T4 `[0,0,1,0] → [0,0,0,0]`, FR floor 4 → 1.
- SR-1051 → PR SR-1061 — **re-scoped after measurement**: the edge-anchored parts
  were fine; Freerouting lays tracks inside the 0.5 mm `copper_edge_clearance`
  band because the DSN carries no edge clearance. `autoroute(board_edge_clearance_mm=…)`
  injects a keep-out ring from the DSN boundary. Opt-in; route-neutral on the
  toys; **default-ON is an open decision**.
- SR-1052 → PR SR-1058 — `loop_min` read `satisfied=True` at 115 % of its budget;
  the verdict is now hard at the budget.

## The measurement layer (use it)

`kicad_mcp/tests/goldens/pcb/pcb_ledger.json` is the one machine-readable
record of placement/routing quality. Ten toys (`authoring/pcb/toys.py`: T1
decap ladder, T2 hot loop, T3 FB↔SW isolation, T4 which-edge, T6 chain pack,
T7 crossing, T8 boxed pad, T9 rail ladder ×1/2/4), each with a known answer
and a sabotage arm, build in 0.1–1 s and route in 15–25 s. The whole ×3 FR
bench is ~10 min versus ~51 min for **one** tps59124 route.

```
cd kicad_mcp
.venv/bin/python scripts/pcb_bench.py --ratchet                       # seconds; exit 1 on regression
FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java \
  .venv/bin/python scripts/pcb_bench.py --fr 3 --krt --ratchet --write   # ~10 min; the commit is the bless
.venv/bin/python -m pytest tests/test_pcb_toys.py -q                  # tier A (default lanes)
.venv/bin/python -m pytest tests/test_pcb_toys.py -m freerouting -q   # tier B (nightly-heavy)
```

Current ledger (rev `4109de1a`): 9/10 toys at FR floor 0; T8 at floor 1 (the
boxed pin, by design; KRT says `placement_bound: ["BOXED"]`); T4 at floor 1
(C2's VOUT pad — a routing choice on a legal board); T6's known answer is
recorded **False** (the cascade packs a chain as a height-sorted column — the
`pack_order` canary for SR-1013's slice 4).

A placement lever under test: `toys.build_toy(name, out, build_kw={"placer":
BoardPlacerConfig(...)})` → `route_free_metrics` / `route_toy`; improvements
surface as raise candidates, never as regressions.

## Ranked remaining lanes

### A. SR-1012 — route-free routability proxy — **START HERE** (adopt: `claim.py claim 1012 --adopt`)
The missing middle between score-only (dead, SR-297) and the FR probe
(30–60 s/candidate, SR-308). The issue text predates the repo's own `rudy()`,
`net_crossing_estimate()`, `pin_escape_congestion()`, `escape_deficit()` and
the `"occupancy"` arbiter (`routability_oracle.score_placement_escape_occupancy`,
"FR validation of the full loop pending") — **measure those first**, NSLW
only if they fail. Slices:
1. Candidates with FR variance: `place_best_by_rules(n_seeds=6…12)` on the
   fast golds (tps61235, tps25810, max38641, lmr33630 — `m5_routability`
   routes each in well under a minute). The toys do not vary (that is their
   point); tps59124 is 51 min/run — last.
2. Oracle = the M5 floor (`unconnected + DRC errors`), tie-broken by
   `vias` / `track_mm`; route the arms with `board_edge_clearance_mm=0.5` or
   exclude `copper_edge_clearance` — otherwise edge-band tracks inflate the
   floor with errors no placement proxy can see.
3. Spearman ρ per proxy per board, published on the issue whether or not it
   ships. A proxy that does not correlate does not ship (Phase-16-B2).
4. If ρ holds: selection key in `place_best_by_*` behind the hard tiers;
   FR ×3 interleaved at FANOUT=0 on any board where it changes the pick.

### B. SR-1014 — land PR SR-1055 (derived `layout_considerations`)
Review + merge. Then the hand golds must still score high
(`test_layout_considerations`), and SR-1010's tools stop reporting `no_rules`
on 21/29 recipes. After it lands, re-run the toy ledger (`--write`) — T1–T3
carry inline recipes and are unaffected, but the corpus rows it unlocks
(`pcb_bench.py --merge`) are the next tier.

### C. SR-1044 — expose `route_feedback` (adopt; land PR SR-1049 first)
PR SR-1049 bounds the tests (the hang was sch_gd, not the router). Then the
tool: placed board in → `placement_bound` pads → local moves → re-legalize →
board out, returning the `diagnose_routability` delta, `rounds_run`,
`stopped_because`. T8 `boxed_pad` is its unit canary (`placement_bound`
before, 0 after). FR ×3 interleaved on one board where it fires.

### D. SR-1013 slice 4 — `pack_order` as a candidate-diversity dimension
Gated on A (needs a routability-aware selection key, not HPWL). T6 gives the
per-key ranking for free; the outstanding tps59124 A/B (≈5 h) is tier C of
the ledger — run it when FR is idle for the box (`pgrep -af 'java.*freerouting'`).

### E. Edge ring default-ON (SR-1051 follow-up, decision)
`autoroute(board_edge_clearance_mm=0.5)` is route-neutral on every toy (floor
and vias unchanged, track +0–4.6 mm). Flipping the default changes every
route near an edge, so it wants the corpus FR residuals (tps65263, adp5052,
lt7826 in `fr_residual_count.py`) before/after, then a one-line change in
`tools/routing.py`.

### F. SR-1015 power-flow anchors (M–L) · SR-1016 masks (deferred)
Unchanged from the research doc: anchor the force-directed placer on the
power tree, validate on T4 (`which_edge` has the analytic answer) before the
frontier boards; masks stay behind A.

## Standing bars (measured — do not relitigate)

FR ×3 controlled-interleaved at FANOUT=0 for any placement lever · DRC the
routed board separately · gold corpus byte-identity on every default-path
change (`scripts/…build_corpus` hash-compare of the 9 default builds is the
quick form; the placement suite + genuine tests the full one) · **intent-score
wins alone prove nothing** (PR SR-297; re-demonstrated by SR-1013: −20.8 % HPWL,
zero FR change) · a gate whose bad arm passes is vacuous (every toy ships a
sabotage arm; SR-1051's e2e asserts the *default* arm reproduces).

## Traps recorded this sprint

- The legalizer knows nothing about the board outline — only `regions`. Any
  one-shot clamp before `_legalize` is undone by the push-apart.
- `build_pcb` alone emits KiCad-default rules (0.2 mm clearance); a spec's
  `design_rules` only land via `build_project`.
- `pcb_at_mm` in a spec is not honoured by the placer; absolute locks go in
  the `.constraints.json` sidecar (`{"version": 1, "fixed": [...]}`).
- KiCad writes `(via\n…` — `count("(via ")` is always 0.
- `pgrep -af freerouting` matches a sibling session's `pytest -m "not
  freerouting"`; the FR-busy guard must match the java jar process.
- Claims expire while a branch still has 0 commits (SR-1012, SR-1044 this
  sprint): check `git rev-list --count origin/main..origin/<branch>` before
  assuming there is work to adopt.

## References
`design/pcb_placement_datasheet_research_2026-08-17.md` (the epic's analysis)
· `design/pcb_toys_ledger_1045_2026-08-21.md` (the measurement layer) ·
`design/pack_order_sweep_1013_2026-08-21.md` · `design/placement_kickoff_next_2026-07-19.md`
(prior kickoff; lane B hand golds still the highest-value data investment) ·
issues SR-1009 SR-1012 SR-1014 SR-1015 SR-1016 SR-1044 SR-1034 · PRs SR-1035 SR-1036 SR-1040
SR-1054 SR-1058 SR-1060 SR-1061 SR-1067 · open PRs SR-1055 SR-1049.
