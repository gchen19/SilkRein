# PCB placement + routing strategy review — 2026-09-06

**Question asked.** Is the current placement/routing direction good? Is there an
oracle that says a placement is routable and near-optimal? Has KRT improved since
we last touched it? Is there a better router, or a more methodical way to route?

**One-line answer.** The direction (rule-primary placement, DRC-in-place as the
verdict, place → route → adjust loop) is right and independently confirmed by the
KRT upstream's own 120-placement study. What is *stale* is the routing engine: we
pin KRT 0.18.2 (July) while upstream is at 0.22.0 with 2,062 commits we have never
run, and **held to the board's own DRC floors it now beats Freerouting 2.2.4 on our
hardest gold** (bq25622: 1 unconnected vs 3, zero new DRC errors, 10 s vs 21 s).
There is no route-free oracle — two independent studies refuted every proxy but the
legality counts — but a 5–10 s router *is* a usable oracle, and the upstream ships a
router-in-the-loop placement repair that closed bq25622's last net.

Every number below is from this session's harness on `origin/main@1c34a425`
(worktree `~/SilkRoute-rb`), routers on the **same stamped pre-route
board**, graded by `kicad-cli pcb drc` **in place** after a zone refill, with the
pre-route board's own violations subtracted. Harness + raw rows:
`~/tmp/claude-1000/-home-user-SilkRoute/2f385ab0-…/scratchpad/` (`route_bench.py`,
`oracle_bench.py`, `reports.py`, `rb_*.jsonl`, `ob_*.jsonl`, `e3_bq/`).

## 1. What moved under us (verified 2026-09-05)

| engine | what we run | what exists | delta |
|---|---|---|---|
| KiCadRoutingTools | fork `silkroute` @ `83f1f0bc` = **0.18.2** + 51 fork commits, synced 2026-07-18 | upstream **v0.22.0** (2026-09-04), releases every ~3 days | **2,062 upstream commits** not in our pin |
| Freerouting | **2.2.4** (May 2026) | **2.4.1** (2026-09-03); 2.3.0 added an SMD fanout pre-pass + an MCP server; 2.4 is a core/GUI split on Java 25 with the 1,157-board PCBench corpus | 2 minor versions |
| commercial | — | DeepPCB KiCad plugin (Apache plugin, **cloud** engine, credits, no CLI), ProtoFlow, Quilter | none is a local drop-in |

What upstream KRT added that we designed around *not having*:

- **Global planning (SR-589) + PathFinder history congestion (#590)** — the
  "K6 negotiated-congestion global planner" that
  `design/krt_fr_router_evaluation_2026-06-20.md` §4 named as the gate for KRT
  replacing FR. Our fork prototyped it (`--negotiate`); upstream shipped it.
- **KiCad-standard design rules (SR-530)**: track/via/clearance read from the
  sibling `.kicad_pro` net classes, `--escalation {off,board,fab}` and
  `--fab-tier`, every descent counted in `JSON_SUMMARY.design_rules`. This is the
  SR-1108 `sub_rule_rescued` problem solved at the source — *if* we pass
  `--escalation board`.
- **A placement lane** (`py_placer/`): `place_optimize` (quench),
  `place_route_loop` (router-in-the-loop repair), `place_portfolio` (K diverse
  candidates, probe-routed), `place_seed` (intent → seed), `converge` (cheapest
  evidence first: legality → cost → scoped route → full chain), floorplan intent
  and a design brief. With a measured predictor study
  (`docs/placement-predictors.md`, 6 boards × 20 placements, each routed).
- **Layout**: engine moved to `py_router/` (SR-522). Our
  `KiCadRoutingToolsBackend.available()` checks `<dir>/route.py` and reports
  "not a KRT checkout" on any upstream ≥ SR-522. The integration cannot even *see*
  the current KRT.

## 2. E1 — router head-to-head on the gold corpus

Same build (`build_project` with the library recipe, `place_board=True`), same
stamped SW escapes + return vias, then each router; the recipe's local power pours
stamped, zones refilled, DRC in place against the project's own rules. One rep
(FR is stochastic; KRT is deterministic). Pre-route baseline errors (bq25622: 1
`shorting_items` + 2 `solder_mask_bridge`; tps61235: 1 `clearance`, both from the
recipe's stamped copper, not the router) are subtracted.

| board | FR 2.2.4 | KRT 0.18.2 (our pin) | KRT 0.22.0 `auto` | **KRT 0.22.0 `--escalation board`** |
|---|---|---|---|---|
| ams1117 | 0u / 0e · 13v 7.6 mm · 16 s | 0u / 0e · 12v 10.1 mm · 0.9 s | 0u / 0e · 12v · 5 s | 0u / 0e · 12v 10.1 mm · 5.6 s |
| **bq25622** | **3u** / 0e · 17v 35.3 mm · 21 s | 0u / **7e** (annular, hole, clearance×2, drill) · 1.6 s | 0u / **23e** (13 track_width 0.125/0.089 mm, 0.15 mm drills) · 10 s | **1u / 0e** · 24v 43.9 mm · 9.8 s |
| lm2662 | 0u / 0e · 15v 18.9 mm | 0u / 0e · 14v 23.3 mm | 0u / 0e | 0u / 0e · 14v 23.3 mm · 4.8 s |
| lmr33630 | 0u / 0e · 22v 40.6 mm · 11 s | 0u / 0e · 21v 40.0 mm · 1.3 s | 0u / 0e | 0u / 0e · 21v 44.4 mm · 5.3 s |
| max38641 | 0u / 0e · 11v 17.8 mm · 21 s | 0u / 0e · 9v 42.0 mm · 1.8 s | 0u / 0e | 0u / 0e · 10v 31.4 mm · 9.8 s |
| tps25810 | 0u / 0e · 21v 28.9 mm · 23 s | 0u / **2e** (annular) · 2.3 s | 0u / 0e | 0u / 0e · 25v 25.1 mm · 6.8 s |
| tps61235 | **1u** / 0e · 10v 41.5 mm · 17 s | 0u / 2e (hole_to_hole, drill) | 0u / 4e (drill ×4) | 0u / **3e** (`hole_clearance` ×3, 0.235 vs 0.25 mm) · 53 s |

### 2.1 The frontier boards, and Freerouting 2.4.1

Same harness. tps546c23's *pre-route* board carries 12 errors of its own (4
`shorting_items` on U1's corner pads — SR-1275's finding, still present — 2
clearance, 6 mask; SR-1463), subtracted below.

| board | FR 2.2.4 | FR 2.4.1 (1 rep) | KRT 0.18.2 (our pin) | KRT 0.22 `auto` | KRT 0.22 `--escalation board` |
|---|---|---|---|---|---|
| tps546c23 | **6u** / 0e · 31 s | 9u / 3e (track_width ×3) | 2u / 10e | 3u / 9e | **4u / 3e** (clearance +1, hole_clearance 2, hole_to_hole 1) · 18 s |
| adp5052 | **7u** / 0e · 37 s | 5u / 0e · 43 s | 2u / 5e | 2u / 10e | **2u / 16e — all `hole_clearance`** · 30 s |
| tps65263 | **4u** / 0e · 30 s | 5u / 2e (drill ×2) | 0u / 9e | 2u / 14e | **6u / 4e** (`hole_clearance` ×4) · 20 s |

And FR 2.4.1 on the seven golds: bq25622 2u (vs 3u), tps25810 1u (vs 0), tps61235
2u (vs 1u), the rest 0/0. One rep, so a direction only: 2.4.1's fanout pre-pass
helps the fine-pitch boards (bq25622, adp5052) and hurts elsewhere, and it lays
copper below the board's floors (track_width, drill) where 2.2.4 never did.

What the frontier adds to the reading:

7. **`--escalation board` is not a universal win.** It trades KRT's rule
   descents for open nets: bq25622 1u vs FR 3u (win), tps546c23 4u vs 6u (win on
   nets, +3 errors), tps65263 6u vs 4u (loss), adp5052 2u vs 7u but 16 grazes.
8. **One unmodelled rule decides two of the three frontier boards.** KRT has no
   copper-to-hole-edge clearance term: 16 of adp5052's 16 errors, 4 of
   tps65263's 4, 2 of tps546c23's 3. With that rule modelled (SR-1455), the
   board-rules arm would be at or under FR on every frontier board's M5 key.
9. That is the argument for a **per-board winner** (SR-1451) over a flag-day
   engine swap: on today's evidence the M5 key picks KRT on bq25622 and
   tps546c23, FR on tps65263 and adp5052.

Reading it:

1. **KRT 0.22 under `--escalation board` is at parity or better on 6 of 7 and
   wins the hard one.** bq25622 is the board every prior session measured FR at
   floor 1–3 on; KRT closes all but SDA with zero new DRC errors. The June 2026
   verdict ("KRT 4/11 vs FR 1/0, not a drop-in") was against 0.15.11 and is no
   longer true.
2. **`auto` escalation is a trap.** Default KRT 0.22 "connects everything" on
   bq25622 by necking to 0.089 mm and drilling 0.15 mm — 23 violations against
   the fab floors SR-1256 wrote into the project. The routed-nets count in KRT's own
   summary says `failed: 0` for that board. **KRT's verdict is not the verdict;
   DRC in place is** (the standing bar from SR-1221, re-confirmed).
3. **One KRT rule gap remains:** `hole_clearance` (KiCad's copper-to-hole-edge
   constraint) is not modelled — tps61235's three 0.235 mm grazes. Upstream-fixable
   (`--hole-to-hole-clearance` exists; copper-to-hole does not).
4. **Our pinned 0.18.2 is the worst of the three KRTs** on DRC (annular/drill
   violations on 3 boards): it ignores the board's via rules. Every KRT-backed
   number in the repo (diagnose_routability, cooperative finish, route_feedback)
   was measured on this version.
5. **Zone refill before DRC is mandatory for KRT output.** `autoroute()` refills
   its own output; KRT's does not — unrefilled, lm2662 read 13 and max38641 3
   phantom GND-via "unconnected" items. Any harness comparing the two without a
   refill charges KRT for the stamped return vias.
6. Speed: KRT 0.22 is 5–10 s per board (global plan + reconciliation) against
   FR's 11–23 s; the pinned 0.18.2 is 1–2 s. Fast enough to sit inside a
   placement loop; FR is not.

## 3. E2 — is there an oracle for placement?

Two independent studies now say the same thing:

- **Ours (SR-1012, 2026-08-22):** on 14 boards / 103 routed arms, no route-free
  proxy predicts the FR floor. HPWL is a *length* oracle (0.92 on length pairs,
  0.32 on floor pairs — worse than chance); RUDY anti-correlates; `crossings` is
  HPWL in disguise; `escape_deficit` is a veto that saturates; `occupancy` 0.59.
- **KRT upstream (SR-703, 2026-08):** 6 boards × 20 perturbed placements, each
  routed: the predictors that rank routed `blocking` are the **legality counts**
  (pad shortfall / overlap / courtyard pairs, ρ ≈ +0.79 on 6/6 boards);
  `crossings` 5/1 with one board inverted; **`hpwl` 4/2, median ρ +0.06, negative
  on two boards**. Their `placement-calibration.md` then *withdrew* a
  hpwl/halo-ratio gate because it refused a perfect repair.

So the honest statement is: **there is no cheap oracle; the oracle is a route.**
The question that remains is *whose* route. This session re-ran the SR-1012
candidate set (density × pack_order × `refine_seed`) on the fast golds, matched by
pose hash to the recorded FR floors, and probed every arm with KRT:

| board | unique arms | FR floors | KRT 0.22 (`board`) floors | KRT keys on FR-separated pairs |
|---|---|---|---|---|
| lmr33630 | 7 | 0,0,1,1,1,1,1 | 0 on all 7 (every KRT key) | **tied on all 10** — KRT routes every arm FR fails |
| tps25810 | 11 | all 0 | all 0 | no floor pairs (FR routes all) |
| max38641 | 11 | all 0 | all 0 | no floor pairs |
| tps61235 (fresh FR floors) | 4 | 1,1,1,**2** | 0,0,0,**1** (pinned diag: 0,0,0,**1** failed) | **3 of 3 concordant** — the tightest arm is worst under both |

Three things this settles:

1. **KRT cannot rank FR failures because KRT does not fail there.** SR-308's
   "KRT inverts / KRT is blind" (on 0.15.11) is the same observation with the sign
   read the wrong way: the routers disagree on *which* placements route, so a
   KRT probe is a bad oracle *for an FR production route* — and a perfect oracle
   for a KRT production route (it *is* the route). The oracle must be the
   production router. If the router becomes KRT, a 5–10 s probe is the oracle.
2. **The `refine_seed` axis is dead on recipe boards**: seeds 0–2 produced the
   identical placement (pose hash) as `default` on all four boards. Candidate
   diversity comes only from the density sweep (4–7 unique arms per board).
   `place_best_by_rules(n_seeds=…)` on a recipe board is not sampling anything.
3. **Legality is the one route-free signal both studies agree on.** Our hard
   tiers already gate it; upstream's numbers say that is the *whole* of what a
   route-free proxy can do.
4. **Where KRT does discriminate it points the same way as FR** (tps61235,
   3/3 pairs, small n) — and `hpwl` orders lmr33630's FR floors 10/10 by
   *spread* (FR fails the sparser arms), the opposite sign to the crowding
   story SR-1012 measured on the toys. Wirelength keeps changing sign between
   boards; it is not a routability key.

## 4. E3 — router-in-the-loop placement repair (upstream `place_route_loop.py`)

Run on the bq25622 recipe placement (U1 locked, KRT 0.22 `--escalation board` as
the inner router, 5 rounds, 3 mm cap widening ×1.5 on reject):

| round | failed nets | router iterations | vias | verdict |
|---|---|---|---|---|
| 0 | SDA | 56,144 | 8 | — |
| 1 | SDA | 40,354 | 9 | accepted (iterations) |
| 2–4 | SDA | 40,304 | 9 | rejected ×3, cap widened |
| 5 | **none** | 35,377 | 7 | **accepted** |

It closed the last net by moving 6 parts: five passives 1–6.5 mm, and **L1 by
8 mm with a 90° turn**. Our datasheet grader on the result: `placement_mean`
1.000 → 0.968; `path_short` SYS↔VBUS 14.7 → 20.5 mm (threshold 15.7), isolation
SDA↔SW 5.6 → 3.8 mm (still > 1.3). So: the mechanism works, the acceptance signal
is real (two of four candidates were reverted), and **it has no idea what a hot
loop is** — exactly the constraint-capture failure upstream's own research doc
predicts. The fix is not a new placer; it is feeding the loop our constraints:
lock the recipe's anchored companions (or pass an intent JSON), and use
`--accept-cmd` with our grader + DRC-in-place as the score.

## 5. Verdict on the four questions

**Is the direction good?** Yes on placement: rule-primary, DRC-in-place-by-type,
gold-corpus byte-identity, the standing bar that an intent score proves nothing.
Upstream's independent measurement lands on the same design. The remaining
placement lever is the loop (§4), and the missing piece there is constraint
capture, which we already have (recipes), not search.

**Is there an oracle?** Not route-free. Legality counts are the only proxy that
survives two studies; everything else we tried is a wirelength term. The oracle is
the production router, and the production router has to be fast enough to be one.
FR at 15–60 s/candidate is priced out (SR-308); KRT 0.22 at 5–10 s is not.

**Has KRT improved?** Dramatically — by a version we have never run. Held to the
board's rules it beats FR 2.2.4 on the capstone and on tps546c23, loses on
tps65263, and adp5052 turns on one rule. Its default (`auto`) is unsafe against
our fab floors and its own `failed` count is not a verdict; the unmodelled
copper-to-hole clearance is the single biggest lever left (SR-1455).

**Is there a better router / a more methodical way?** No new local engine
exists; the commercial entrants are cloud. The methodical way is what both
codebases converged on: (1) placement legality as the hard gate; (2) the router
as the only routability oracle, run inside the placement loop; (3) staged routing
by capability — fanout/escape and fine-pitch to KRT, bulk to whichever engine wins
the board, planes as the completion strategy — with DRC in place as the *only*
verdict; (4) a standing head-to-head bench so the engine choice is re-decided by
measurement every time either engine moves, instead of a June memory.

## 6. Strategies filed as issues (tracking: SR-1457)

| # | strategy | evidence | first step |
|---|---|---|---|
| A = SR-1449 | **Standing router bench** (this harness) as a repo script + nightly-heavy lane: FR pinned / FR latest / KRT pinned / KRT upstream, same pre-route board, DRC in place, baseline-subtracted, refilled | §2, SR-307's red lane has no engine axis | land `scripts/router_bench.py`; ledger row per board × engine |
| B = SR-1450 | **Re-sync the KRT submodule to upstream 0.22** (51 fork commits to reconcile), teach the backend the `py_router/` layout, pass `--escalation board` always, refill before DRC | §1, §2 items 2/4/5 | fork branch `krt-sync-0.22`; `available()` probes both layouts |
| C = SR-1451 | **Promote KRT 0.22 (`board`) to a first-class production arm**: `autoroute(engine=…)` + a per-board *winner* selector by DRC-in-place; cooperative flow inverted (KRT first, FR residual) as a third arm | §2 bq25622 | behind a flag; gold corpus + toy ledger FR ×3 |
| D = SR-1452 | **Router-in-the-loop placement repair with our constraints**: `route_feedback` v2 = upstream `place_route_loop` semantics (failed + blocker nets → movable set, accept on re-route) with recipe anchors locked and `--accept-cmd` = grader + DRC | §4 | bq25622 SDA as the canary; grade must not drop |
| E = SR-1453 | **Replace the seed axis**: `refine_seed` is a no-op on recipe boards; candidate diversity = density × pack_order × upstream-style portfolio (jitter / rotation / block-swap) probe-routed by KRT | §3 item 2 | measure unique pose hashes per board before/after |
| F = SR-1454 | **Freerouting 2.4.1 arm** (fanout pre-pass, Java 25) in the bench; the plugin jar is pinned by KiCad's PCM | §1 | bench row; if it wins, `FREEROUTING_JAR` default |
| G = SR-1455 | **KRT rule gaps to file upstream**: copper-to-hole `hole_clearance`; `failed` count vs KiCad connectivity; and the `auto` escalation default being fab-unsafe for a project that already carries rules | §2 items 2/3 | minimal boards from this bench |
| H = SR-1456 | Retire `LIMITATIONS.md`/skill text that says "KRT routes worse, never swap it in" — true for 0.15.11, false for 0.22 under `board` | §2 | doc edit with the table |
| — = SR-1463 | tps546c23's pre-route board still shorts U1's corner pads (SR-1275) and the SW escape stub crosses pad 13 | §2.1 | footprint binding + `generate_sw_escape` adjacent-pad awareness |

Status at hand-off (2026-09-06): SR-1449 → PR SR-1459 (this doc + `scripts/router_bench.py`);
SR-1450 → PR SR-1461 (submodule at upstream 0.22.0, backend layout/escalation/refill,
148 KRT-lane tests green). E2/E3 raw rows and the harness live in the session scratch
(`route_bench.py`, `oracle_bench.py`, `reports.py`, `rb_*.jsonl`, `ob_*.jsonl`, `e3_bq/`).
