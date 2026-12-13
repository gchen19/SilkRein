# SR-2796 — the layout-ruler guard's routed stage on a (mostly) quiet box (2026-11-25/26)

Follow-up to SR-2778 / PR SR-2785. There, at box load 60–140, the same code routed three times
gave 0/0/2, 42/37/28, 0/2/0 and 65/56/54 unconnected and every one of the twelve routes was
cut off at the 600 s budget. The question here: on a quiet box, do the four boards finish
inside the budget, and does the same code then lay the same copper?

**Answer.** Two of the four boards (afe4ch, rs485_node) finish in ~3–5 min and reproduce
exactly. The other two do not fit 600 s even quiet: rp2040_min needs ~600–820 s and daq_node
~1200–1370 s. The bigger finding is that the guard's three runs were **not three runs of one
configuration**: Freerouting's pass-cap memo (`autorouter/fr_pass_cap.py`, box-wide state
under `~/.cache/silkroute/fr_pass_caps.json`, keyed on the DSN's bytes) learned a cap on the
first route of a board and applied it to the next two. With the memo off and a larger budget,
**every board that finishes lays identical copper three times out of three**, and the unconnected
counts agree exactly.

What changed in the guard (`kicad_mcp/scripts/layout_ruler_guard.py`):

1. The route worker sets `SILKROUTE_FR_PASS_CAPS=off` for its own route, whatever the caller's
   environment says, and records it in `route.json` (`fr_pass_caps`).
2. `--route-timeout-s` defaults to **2400** (was 600), `ROUTE_TIMEOUT_S`. It is a ceiling: a
   route that finishes costs what it takes.
3. A route whose budget ran out in *any* stage (`budget.remaining_s` ≤ 1 s) counts as cut off
   (`budget_spent`). `autoroute`'s own `partial` / `timed_out` describe the Freerouting stage
   only, so a KRT finish that ate the rest of the budget shipped a clock-cut board with
   `partial: False` (daq_node at 600 s, runs B2 and H below).

No `--head-runs` flag was added (see the end).

## Method

- Base = head = `origin/main` 822b6777 (one worktree, so all three columns are the same code),
  four boards, the guard's own `_build` / `_route` workers. Placed boards were byte-identical
  across the three sides (uuids aside) on all four boards, as on SR-2778.
- Freerouting 2.5.0 (`~/.local/opt/freerouting/freerouting-2.5.0.jar`), JDK 25, KRT v0.22.1
  provisioned in the worktree. Routes strictly one at a time, `nice -n 10`.
- **Quiet gate** before each route (tables 1–2): 1-min load < 8, no Freerouting java, no openEMS
  process, no `sch_gd_gate_train.sh`, the `ci_solver_job.py` probe clear; wait up to 4 h (2 h for
  table 2), then route anyway and say so (`gate` column). The box is a 24-core machine
  shared with other agent sessions; over the day the gate was held by three gate trains, two
  openEMS jobs and one foreign Freerouting, and three of the twelve 600 s routes ran after the
  4 h wait expired. Tables 3–4 are the guard itself, end to end (`refs --stage routed`), gated
  once at the start, with the load sampled every 30 s.
- Load columns: 1-min load at route start → end, and the mean of 20–30 s samples during the
  route. The route itself contributes ~2–4 (Freerouting + kicad-cli + KRT).
- "Copper" is a hash of the board's sorted `segment` / `via` / `arc` items, uuids stripped and
  each segment's endpoints put in a canonical order (KRT writes the same segment either way
  round between runs; three rp2040_min segments did exactly that). Same letter = same copper.
- Unconnected / DRC: the router's summary for tables 1–2, the guard's own KiCad DRC rows for
  tables 3–4 (they agree wherever both exist).

## 1. The guard as shipped: 600 s, pass-cap memo on (the box default)

| board | run | gate | load start → end (mean) | wall s | partial (guard) | budget left s | memo | unconnected | DRC | copper |
|---|---|---|---|---|---|---|---|---|---|---|
| afe4ch | B1 | quiet | 5.4 → 12.0 (9.8) | 187 | no | 420 | — | 1 | 1 starved_thermal | A |
| afe4ch | B2 | **4 h expired, load 13** | 13.4 → 26.0 (14.7) | 230 | no | 378 | — | 1 | 1 | A |
| afe4ch | H | **4 h expired, openEMS** | 5.6 → 10.3 (6.9) | 226 | no | 382 | — | 1 | 1 | A |
| rp2040_min | B1 | quiet | 3.0 → 11.0 (12.0) | 608 | **yes** (FR cut, 32 passes) | 0 | learned cap 22 | **12** | 0 | R1 |
| rp2040_min | B2 | quiet | 5.7 → 3.1 (3.9) | 591 | no | 15 | **applied 22** | 5 | 0 | R |
| rp2040_min | H | quiet | 3.1 → 4.0 (2.9) | 571 | no | 36 | **applied 22** | 5 | 0 | R |
| rs485_node | B1 | **4 h expired, load 17** | 17.1 → 11.2 (15.0) | 414 | **yes** (FR cut, 8 passes) | 194 | — | 0 | 2 (annular_width, clearance) | S1 |
| rs485_node | B2 | quiet | 1.2 → 4.1 (1.7) | 231 | no | 375 | — | 0 | 2 | S |
| rs485_node | H | quiet | 4.1 → 3.2 (2.3) | 231 | no | 374 | — | 0 | 2 | S |
| daq_node | B1 | quiet | 3.2 → 1.4 (1.8) | 606 | **yes** (FR cut, 15 passes) | 0 | learned cap 12 | 14 | 0 | D1 |
| daq_node | B2 | quiet | 1.4 → 1.5 (1.7) | 607 | **no — but budget spent** in the KRT finish | 0 | **applied 12** | 14 | 0 | D2 |
| daq_node | H | quiet | 1.5 → 2.9 (1.7) | 607 | **no — but budget spent** in the KRT finish | 0 | **applied 12** | 14 | 0 | D2′ |

D2 and D2′ differ by one 0.1 µm `+3V3` stub on In2.Cu (KRT artefact); every other item is the
same. Freerouting's own output (`.ses`) was identical across all three runs of afe4ch and of
rp2040_min (uncapped B1 included: it returns its best pass, 22 of 32), and across B2/H of
rs485_node and daq_node.

What this shows:

- **afe4ch and rs485_node finish inside 600 s and reproduce exactly** — afe4ch even at load
  13–26. rs485_node's one odd run (S1) is the one routed at load 17: Freerouting was cut after
  8 passes. Same count (0) on different copper.
- **rp2040_min: 12 vs 5 unconnected on identical code, on a quiet box, and it is not noise.**
  B1 ran with no memo entry: Freerouting ran to its self-stop (381 s), the KRT finish got 212 s
  and timed out with 12 open. B1 *learned* a cap of 22 passes; B2 and H were launched capped,
  Freerouting ended at ~180–195 s, and the KRT finish had ~400 s and closed 7 more. The three
  columns of the guard were two different router configurations.
- **The memo is box history, not code.** Whether base 1 is capped depends on whether anybody
  routed that exact DSN on this box before; a head that moves one part has a different DSN key
  and is never capped, while base 2 is. On a PR that moves a board, the guard would compare a
  capped base with an uncapped head.
- **daq_node does not fit 600 s on a quiet box**, and two of its three cut-off routes said
  `partial: False`, because the clock ran out in the KRT finish, not in Freerouting. The
  guard's `UNRESOLVED` protection keys on that flag, so on those runs it would not have fired.

## 2. Pass-cap memo off, 1200 s: the two boards that did not fit

| board | run | gate | load start → end (mean) | wall s | FR ended at s | partial | budget left s | unconnected | copper |
|---|---|---|---|---|---|---|---|---|---|
| rp2040_min | B1 | quiet | 0.7 → 2.9 (1.7) | 603 | 224 (own stop) | no | 603 | 5 | R |
| rp2040_min | B2 | quiet | 2.9 → 2.8 (2.0) | 605 | 227 | no | 601 | 5 | R |
| rp2040_min | H | quiet | 2.8 → 3.0 (1.7) | 603 | 224 | no | 603 | 5 | R |
| daq_node | B1 | quiet | 2.8 → 2.6 (2.7) | 894 | 763 (**cut**, 32 passes) | yes | 312 | 5 | F |
| daq_node | B2 | quiet | 2.6 → 8.1 (5.5) | 918 | 764 (**cut**, 27 passes) | yes | 288 | 5 | F |
| daq_node | H | quiet, +60 s wait | 5.8 → 7.1 (6.0) | 1012 | 764 (**cut**, 25 passes) | yes | 196 | 5 | G |

rp2040_min now needs ~600 s whatever the memo says and reproduces: same copper as the capped
runs of table 1. daq_node's Freerouting stage is still budget-bound at 1200 s (granted 1020 s,
self-stop ~760 s); the copper depends on how many passes the box allowed (25 vs 27/32), the
count did not move here (5/5/5).

One daq_node route at 2400 s, memo off (quiet gate, load 4.6 → 7.2, mean 6.2, max 12.7):
Freerouting ended **on its own at 1041 s**, the route at 1190 s, 5 unconnected, copper **F** —
the same copper as the two cut runs above that got 27–32 passes.

## 3. The guard end to end: `refs --stage routed`, memo off, 1800 s

`layout_ruler_guard.py refs --base W --head W --stage routed` from this branch at
`--route-timeout-s` 1800, 2026-11-26 03:27–05:38. Gated once at the start (load 5.7); the box
then drifted up as other sessions started work (load 5.6 → 16, means 6–8 per route). Verdict
**PASS**, "every gated and reported column was identical across the base runs", no craft cell
moved past its floor.

| board | run | load start → end (mean) | wall s | FR ended at s | partial | unconnected | drc_errors | copper |
|---|---|---|---|---|---|---|---|---|
| afe4ch | B1 | 7.4 → 7.6 (6.7) | 194 | 165 | no | 1 | 1 | A |
| afe4ch | B2 | 6.9 → 5.8 (6.1) | 172 | 142 | no | 1 | 1 | A |
| afe4ch | H | 7.4 → 5.6 (6.3) | 176 | 147 | no | 1 | 1 | A |
| rp2040_min | B1 | 5.7 → 5.6 (6.1) | 753 | 294 | no | 5 | 0 | R |
| rp2040_min | B2 | 7.7 → 7.6 (6.1) | 800 | 315 | no | 5 | 0 | R |
| rp2040_min | H | 7.4 → 5.6 (6.0) | 820 | 318 | no | 5 | 0 | R |
| rs485_node | B1 | 7.2 → 13.8 (9.8) | 327 | 301 | no | 0 | 2 | S |
| rs485_node | B2 | 12.5 → 8.1 (8.0) | 332 | 307 | no | 0 | 2 | S |
| rs485_node | H | 8.2 → 9.7 (8.1) | 312 | 287 | no | 0 | 2 | S |
| daq_node | B1 | 8.8 → 10.6 (7.9) | 1270 | 1098 | no | 5 | 0 | F |
| daq_node | B2 | 13.4 → 8.5 (7.4) | 1257 | 1097 | no | 5 | 0 | F |
| daq_node | H | 15.1 → 14.3 (8.3) | 1367 | 1148 (**cut**, 33 passes) | yes | 5 | 0 | H′ |

Wall: 7795 s routing (2 h 10 min), 10 427 CPU-s; 68 s measuring 12 rows. `rows_shared` was 0
because the routed `.kicad_pcb` files are not byte-identical even where the copper is: the
same tracks are written in a different order from run to run (afe4ch B1 vs B2: 3021 diff lines,
an identical sorted item set). The copper hash above is the comparison that matters; the
guard's one-row-per-distinct-board saving does not apply on the routed stage, and its
`head_identical_to_base` note will read false there on a no-change PR.

At 1800 s `autoroute` reserves 540 s for the finish and grants Freerouting 1260 s, which
stops itself at 1139 s. daq_node's Freerouting needed 1097 s at mean load 7–8 and more than
1139 s at load ~15: one run in three was cut, on different copper, same count. That is why the
default is 2400 s, not 1800 s (Freerouting's self-stop then sits near 1520 s).

## 4. daq_node at the new default: `refs --stage routed --boards daq_node`, 2400 s

From this branch at its default budget, 2026-11-26 05:41–06:42, gated at the start (load 6.1).
Verdict **PASS**, every column identical across the base runs.

| board | run | load start → end (mean) | wall s | FR ended at s | partial | budget left s | unconnected | drc_errors | copper |
|---|---|---|---|---|---|---|---|---|---|
| daq_node | B1 | 6.0 → 7.2 (6.0) | 1191 | 1040 (own stop) | no | 1215 | 5 | 0 | F |
| daq_node | B2 | 8.1 → 5.5 (6.0) | 1221 | 1062 (own stop) | no | 1185 | 5 | 0 | F |
| daq_node | H | 5.9 → 7.3 (6.4, max 12.6) | 1211 | 1059 (own stop) | no | 1195 | 5 | 0 | F |

All three finished with ~20 min of budget left, on the copper (F) every uncut daq_node route
has laid in this note. 3660 s wall for the three routes.

## The determinism verdict

- **When a route finishes, the same code lays the same copper.** 3 of 3 on afe4ch (in every
  table, at loads up to 26), rp2040_min (tables 2–3, and table 1's capped pair), rs485_node
  (table 3; table 1 except the run cut at load 17), daq_node in every run whose Freerouting
  stage was not cut (table 2's 2400 s run, table 3's base runs and all of table 4 give F). Freerouting's `.ses` is
  identical whenever the same passes complete; the KRT finish adds nothing worse than a reversed
  segment or a 0.1 µm stub.
- **When a route is cut, the copper is the clock's**, and its unconnected count may or may not
  move (here it did not, 5/5/5; on SR-2778 at load 60–140 it moved by up to 14). The guard's
  `UNRESOLVED` rule handles that, now that it also sees a budget spent in the finish.
- **The unconnected count is not zero on three of the four boards** (afe4ch 1, rp2040_min 5,
  daq_node 5) and rs485_node and afe4ch carry 2 and 1 DRC errors. That is the router's real
  result on these boards at main 822b6777, the same on every run; the guard compares head with
  base, so a standing count does not fail, and a one-net change is now resolvable on them.

## `--head-runs 2`: not added

The case for it was a noisy column: with one head run against two base runs a column that
spreads at random puts the head above both about one time in three. With the memo off and a
budget the routes finish in, there is no spread on a finished route: identical copper, identical
counts, 3 of 3 on every board. A second head run would double the head's routing time
(~40 min of a ~2 h guard at 2400 s) to replicate a number that does not move. The remaining
noise source is a route cut off at its budget, and there the guard already reports
`UNRESOLVED` (exit 2) instead of failing; a second cut-off head run would not make a cut-off
run trustworthy. Re-visit only if a quiet-box run ever shows a finished route disagreeing with
itself.

## Not done / follow-ups

- `autoroute`'s own `partial` flag does not cover a budget spent in the cooperative KRT finish
  (`budget.remaining_s` 0, `cooperative.stage` `krt_finish_failed` / `budget_spent`). The guard
  reads the budget itself now; the flag in `tools/routing.py` is SR-2970.
- The pass-cap memo makes `autoroute`'s result depend on what the box routed before. That is
  its design (SR-2700), and is fine for an agent re-routing one board; it is wrong for anything
  that compares two routes (this guard, `router_bench.py`, `engine="best"` arms): SR-2971.
- Raw data (scratchpad, not committed): per-route `driver_log.jsonl`, `route.json`,
  `route_result.json`, boards and the guard report.
