# SR-2778 — the per-PR layout-ruler guard for board changes (2026-11-16)

Decided on SR-2543: PCB changes get no per-PR blind-judge guard yet; the deterministic layout
rulers of SR-2546 are the per-PR check in the meantime. This note records what was built, what
was measured, and why the guard has the shape it has. How to run it and how to read it:
`.claude/skills/layout-ruler-guard/SKILL.md`.

- Script: `kicad_mcp/scripts/layout_ruler_guard.py` (`refs`, `pair`, `bite`, `report`, `touches`).
- Rulers: `experiments/authoring_ab_1792/harness/layout_rulers.py`, imported, not modified.
- CI: job `layout-ruler-guard` in `.github/workflows/pr.yml` (placed stage only).
- Evidence: `design/layout_ruler_guard_2778/`.
- Base for every measurement: `origin/main` 488898b2. Head: the same tree plus this PR, which
  changes no product code, so "head" below is a third replicate of base.
- No paid API call, no judging.

## The decisions

**1. Two stages; the placed one is the PR lane.**
The guard compares *unrouted* boards in CI and *routed* boards by hand. The alternative in the
issue, a pinned route, was not built: a route pinned to the base placement is invalid the moment
a PR moves a part, which is the PR the guard is for.

| | placed | routed |
|---|---|---|
| what is built | `build_project(schematic=False, place_board=True, generate_pours=True)` | + `tools.routing.autoroute` at its defaults (Freerouting 2.5.0, cooperative KRT finish, 600 s budget) |
| reproducible | **byte-identical** across base, base again and head, all four boards | **no** on this box today: every route was cut off at its budget (below) |
| cost | 387 CPU-s, 427 s wall at load 92 | 12 routes: 2 h wall, 3213 CPU-s at load 60–140 |
| Freerouting | none | one user box-wide |
| gates | DRC errors, fab violations, courtyard overlaps, pad conflicts | + unconnected |

`schematic=False` because the schematic is another instrument's subject (`judge-schematic`) and
sch_gd is the slow part of a build: with it, a probe of the four boards was stopped after
about five minutes with one board done; without it, 1 to 5 s each on a box at load 18.

**2. The board set is the four SR-1792 specs**: `afe4ch` (2L, 42 parts), `rp2040_min` (2L, 40
parts, QFN-56 + USB-C), `rs485_node` (2L, 45 parts), `daq_node` (4L, 89 parts, a switcher).
They are the circuits the rulers were back-filled on in SR-2546 and three of them are the bases
of the SR-2542 planted-defect set, so each column has a known behaviour on them. They are small
enough to route in minutes. They do not cover a BGA, a dense multi-rail switcher board, RF, or
solar_charger; `scripts/router_bench.py` and `scripts/pcb_bench.py` remain the instruments for
those, and SR-2551 showed solar_charger does not reproduce its own route.

**3. Each side is built by its own code and both are measured by one instrument.** The worker
that builds and routes runs under `PYTHONPATH=<that checkout>/kicad_mcp` and asserts where
`kicad_mcp` was imported from. Every board is then measured by the rulers of the checkout the
script runs from. The base board is also measured under the base checkout's graders; a
difference in a gated column is reported as `instrument`, so a PR that changes a ruler reads as
that and not as a board change.

**4. The verdict rule.** A gated column fails when the head value is above **every** base run.
The base is built `--base-runs` times (2), so each comparison measures its own noise under its
own box load. No table of recorded floors ships: the routed noise depends on load (below), and
a floor recorded on a busy afternoon would widen the gate on a quiet one. A head side with no
board, or with a gated column that cannot be measured, fails. A base side with no board is
`no_verdict` (exit 2). One exception, added after the routed measurement below: where a route
was cut off at its time budget, a worse `unconnected` or `drc_errors` is `unresolved` (exit 2),
not a failure.

**5. Craft is reported with a materiality floor and never gates.** A craft cell is `worse` or
`better` when |head − base| exceeds the largest of: the spread between the base runs, an
absolute floor, and a relative floor (`CRAFT` in the script: 10 % or 2 counts for counts and
lengths, 0.05 for a fraction, 0.5 mm for a decoupling distance). These floors are chosen, not
fitted; SR-2546's planted table counted any difference and so "caught" extra vias with
`plane.coverage` on changes of 0.001 to 0.04.

**6. One measurement per distinct board.** Sides whose `.kicad_pcb` and `.kicad_pro` are the same
bytes (uuids aside) share a ruler row. A PR that does not move a board costs 8 rows (4 boards +
4 instrument checks) instead of 16.

## Noise floor: base against base

### Placed stage

`refs --stage placed`, base twice and head, 2026-11-16, `layout_ruler_guard_2778/placed_report.*`.

| board | base 1 = base 2 = head (`.kicad_pcb` bytes) | ruler columns that differ |
|---|---|---|
| afe4ch | yes (`b568a28f7e`) | 0 |
| rp2040_min | yes (`483fa113cc`) | 0 |
| rs485_node | yes (`20f7abe813`) | 0 |
| daq_node | yes (`b79b18df64`) | 0 |

The first run measured all 16 rows separately (`placed_report_unshared.json`): every flat column
of every row equal within a board, including the base board under the base checkout's graders.
**The placed floor is 0 on every column.**

Wall time, same box, a Yocto build and the CI runner sharing it:

| run | rows measured | wall | CPU | load (1 min) |
|---|---|---|---|---|
| all 16 rows | 16 | 1177 s (build 161, measure 1016) | not recorded | 110–130 |
| shared rows | 8 | 427 s (build 118, measure 309) | 387 s (build 55, measure 332) | 92 |

One ruler row is about 42 CPU-seconds, and took about 60 s wall with the box at load 18. A
build is 1 to 5 s there and 11 to 32 s at load 120.

### Routed stage

`refs --stage routed`, base twice and head, 12 default routes run one at a time,
`layout_ruler_guard_2778/routed_report.*`. The head tree differs from base only by this PR's
script, test and docs, so the three columns are **three routes of the same code**. The box was
at load 60 to 140 throughout (a Yocto build, the CI runner, other agent sessions); it was never
quiet during this work, so there is no quiet-box column.

| board | unconnected (base 1 / base 2 / head) | DRC errors | vias | track mm | Freerouting passes before the cut |
|---|---|---|---|---|---|
| afe4ch | **0 / 0 / 2** | 0 / 0 / 0 | 50 / 48 / 48 | 1644.8 / 1643.1 / 1635.0 | 5 / 5 / 5 |
| rp2040_min | **42 / 37 / 28** | 0 / **1** / 0 | 71 / 70 / 79 | 1177.7 / 1227.2 / 1470.0 | 1 / 2 / 3 |
| rs485_node | **0 / 2 / 0** | 0 / 0 / 0 | 66 / 64 / 66 | 1656.7 / 1651.5 / 1656.7 | 6 / 6 / 6 |
| daq_node | **65 / 56 / 54** | 0 / 0 / 0 | 130 / 152 / 151 | 2484.5 / 2815.0 / 2711.7 | 1 / 1 / 1 |

`fab.violations`, `courtyard_overlaps` and `pad_conflicts` were 0 on all twelve boards.

What this shows:

- **Every one of the twelve routes was cut off at its time budget.** `autoroute` grants
  Freerouting about 418 s of its 600 s and the KRT finish the rest; under this load Freerouting
  completed 1 to 6 passes in that window and the route shipped the partial board it had. The
  count of open nets is then a measure of how far a wall-clock cut-off got.
- **The same code does not reproduce its own verdict.** Unconnected spreads 2, 14, 2 and 11
  over three runs; rp2040_min shows a DRC error in one run of three. rs485_node's base 1 and
  head are the same copper (66 vias, 1656.709 mm), so the route is repeatable when the same
  number of passes complete; base 2 is not that copper.
- **Two base runs do not bound a third.** afe4ch read 0 and 0 on base and 2 on head. Under the
  first rule ("head above every base run fails") that was a FAIL with no code change:
  `routed_report_before_unresolved.md`. With one head run and two base runs, a column this noisy
  puts the head above both about one time in three by chance.
- The craft columns move the same way: 8 craft cells read `worse` and 3 `better` on identical
  code (rp2040_min track +292 mm, vias +8, plane coverage −0.13).
- Earlier the same afternoon, at load 140, two of three default routes of afe4ch produced no
  board at all: one raised before routing (SR-2780), one returned without a board after 423 s.
  `--resume` re-ran those two.

**What the guard does about it.** A route's result says when it was cut off (`partial` /
`timed_out`). On a board where any side's route was cut off, a worse head value on a column
that depends on how far the router got (`veto.unconnected`, `veto.drc_errors`) is reported as
**UNRESOLVED**, not FAIL, and the run exits 2 (no verdict) with the instruction to re-run on a
quiet box or with a larger `--route-timeout-s`. `fab.violations`, `courtyard_overlaps` and
`pad_conflicts` still fail there. With that rule this run reads: afe4ch unresolved, the other
three pass, overall NO_VERDICT, which is the true statement about a no-change PR measured on
this box today.

**Measured since, on a quiet box (SR-2796, `design/router_bench/2026-11-26-2796-routed-guard-quiet.md`).**
Two of the four boards (afe4ch, rs485_node) finish inside 600 s and reproduce exactly;
rp2040_min needs ~600–820 s and daq_node ~1200–1370 s, so they cannot. And the three runs above
were not one configuration: Freerouting's pass-cap memo (`autorouter/fr_pass_cap.py`, box-wide,
keyed on the DSN) let the first route of a board learn a cap that the next two ran under
(rp2040_min 12 vs 5 unconnected on identical code at load 3). With the memo off in the route
worker and the budget raised to 2400 s, every finished route laid identical copper three times
out of three, with identical counts:

| board | unconnected (base 1 / base 2 / head), memo off, 1800 s, load 6–8 | DRC errors | copper | wall per route |
|---|---|---|---|---|
| afe4ch | 1 / 1 / 1 | 1 / 1 / 1 | identical | ~3 min |
| rp2040_min | 5 / 5 / 5 | 0 / 0 / 0 | identical | 13 min |
| rs485_node | 0 / 0 / 0 | 2 / 2 / 2 | identical | 5 min |
| daq_node | 5 / 5 / 5 (head cut off at load 15) | 0 / 0 / 0 | base 1 = base 2 | 21–23 min |

The routed stage can now resolve a one-net regression on a finished route. The guard also
counts a budget spent in the KRT finish as a cut-off (`autoroute` said `partial: False` there).

Wall time: 12 routes took **7198 s (2 h 0 min) wall, 3213 CPU-s**; measuring the 13 boards
that existed (13 rows with the instrument check) took 255 s wall, 612 CPU-s (47 CPU-s per row); the whole first pass 7613 s.
The two afe4ch retries added 961 s. (`routed_report.md` was regenerated with `--resume` after
the rule change, so its own wall-time line reads 0.)

## Does it bite?

`bite --out DIR`, 65 rows, **0 not as expected**, 1547 s wall at load 100–140
(`layout_ruler_guard_2778/bite.md`, `bite.json`). Each planted board is compared with its own
clean board through the same `compare` the guard uses, at the routed stage.

**Planted legality defects**, five on each base of the SR-2542 set (afe4ch, rp2040_min,
daq_node), as `pcbtext` ops with no search and no DRC in the loop:

| plant | what is planted | planted for | guard | gated columns that fired (all three boards) |
|---|---|---|---|---|
| `short` | a 0.2 mm track of pad 1's net across a two-pad part onto pad 2 | `veto.drc_errors` | **fail 3/3** | drc_errors |
| `track_0.05mm` | the longest track segment set to 0.05 mm | `fab.violations` | **fail 3/3** | fab.violations, drc_errors |
| `via_drill_0.1mm` | one via re-drilled to 0.1 mm | `fab.violations` | **fail 3/3** | fab.violations, drc_errors |
| `courtyard_nudge` | a passive pushed 0.3 mm into its nearest neighbour's courtyard | `placement.courtyard_overlaps` | **fail 3/3** | courtyard_overlaps, drc_errors |
| `pad_on_pad` | a passive's pad 1 dropped onto a different-net pad | `placement.pad_conflicts` | **fail 3/3** | pad_conflicts, courtyard_overlaps, drc_errors, unconnected |
| control | the clean board against itself, measured twice | — | **pass 3/3** | none; every column equal |

rp2040_min's clean board already has 2 courtyard overlaps (round 7's note: the placer's
courtyards are 0.25 mm stricter than KiCad's); the guard counts new ones (2 -> 3), not those.

**The 47 committed SR-2542 variants** against their clean boards, from the committed SR-2546 rows
(`judging/rulers_2546/planted_rows.json`; `bite --remeasure` re-measures them):

| defect | variants | guard fails | guard passes |
|---|---|---|---|
| open_net | 6 | **6** (`veto.unconnected`) | 0 |
| decap_far_open | 3 | **3** (`veto.unconnected`) | 0 |
| gnd_pour_removed | 3 | **3** (`veto.unconnected`) | 0 |
| decap_far (re-connected) | 9 | 0 | 9 |
| xtal_far | 2 | 0 | 2 |
| gnd_cut_usb | 2 | 0 | 2 |
| power_narrowed | 6 | 0 | 6 |
| signal_on_plane | 1 | 0 | 1 |
| ortho_jogs | 6 | 0 | 6 |
| extra_vias | 6 | 0 | 6 |
| connector_inboard | 3 | 0 | 3 |
| **total** | **47** | **12** | **35** |

The 12 are exactly the variants KiCad's DRC reports as unconnected. The 35 are legal boards
that are worse, and the guard passes all of them: that is the decision on SR-2543 and SR-2546, and
the limit of this guard. `bite.json` lists the craft columns that moved on each.

**Placed stage** (`layout_ruler_guard_2778/placed_bite.md`): the two placement plants on the
unrouted afe4ch board the guard itself built, through `pair --stage placed`. `courtyard_nudge`:
fail (courtyard_overlaps 0 -> 1, drc_errors 0 -> 1). `pad_on_pad`: fail (pad_conflicts 0 -> 1,
courtyard_overlaps 0 -> 1, drc_errors 0 -> 3).

The same verdicts are held in `kicad_mcp/tests/test_layout_ruler_guard.py` without KiCad: the
comparison logic on hand rows, and the 12 / 35 split on the committed rows.

## Known blind spots (printed in every report)

- No ruler for **crystal-to-MCU distance** or **connector-to-edge distance** (`xtal_far` 0 of 2
  and `connector_inboard` 0 of 3 above; the panel preferred clean on 1 of 2 and 3 of 3).
- The decoupling ruler reads the **nearest** capacitor per power pin: 0 of 3 planted decap moves
  on daq_node moved it, and no decap move fails the guard on any board.
- No craft column gates.
- The DRC verdict is taken under each side's own `.kicad_pro` and `.kicad_dru`; a lowered rule
  severity or a changed custom rule is reported (`rule_severities_changed`,
  `custom_rules_changed`), not failed.
- The placed stage cannot see a router regression, and the routed stage is one default route of
  four small boards that could not resolve a 2-net change on the day it was measured (it can
  on a quiet box since SR-2796, when the routes finish).
- `check_placement` is stricter than KiCad's courtyards by 0.25 mm, so `courtyard_overlaps` can
  fail a board KiCad's DRC passes. Whose margin counts is the open ruling from SR-2546.

## The custom rules (#703, 2026-12-24)

Until this date the ruler copied only the `.kicad_pro` beside the board it graded and called
`kicad-cli` itself, so the gate never read a board's `.kicad_dru`. It now stages both files and
grades through `run_refill_zones` + `run_drc(rules_from=<the board>)`. The route worker carries the
`.kicad_dru` to the routed board, and two sides share a ruler row only when their rules files are
equal too. `router_bench.py` had the same gap in its build-to-bench copy.

Placed stage, main `afc322f1` against itself (kicad-cli 10.0.9), base 1 = base 2 = head:

| `drc_errors` | afe4ch | rp2040_min | rs485_node | daq_node |
|---|---|---|---|---|
| before (rules file not read) | 0 | 4 | 0 | 4 |
| after | 0 | 0 | 0 | 0 |

The blindness ran in both directions. The 4 were `hole_clearance` between connector J1's own pads
and its own locating pegs, which the emitted `own_npth_hole_clearance_J1` rule permits. A standing
false error on both sides is not only cosmetic: a head that lost one and gained a real one would
have read `4 -> 4`, pass.

The comparison rule is unchanged and still holds: head fails above every base run, so an error
both sides carry does not fail. What is new is that a change to the emitted rules can move the
count with no copper moved; `custom_rules_changed` names the rules.

`bite` gained one plant per base board that only the `.kicad_dru` can see, its clean board under
the same rule, and the planted board without the rule: fail / pass / pass on all three (74 rows, 0
not as expected). The evidence files under `design/layout_ruler_guard_2778/` and every routed
count above predate this and were read without the rules file. The routed stage was not re-run.

## Found on the way

- **SR-2780**: `find_kicad_python` accepts an interpreter only if `import pcbnew` answers in 5 s.
  At load 140 it raised "Could not locate a Python with the pcbnew SWIG module" and the route
  never started. The guard's route worker probes once with 180 s and pins
  `KICAD_BUNDLED_PYTHON`.
- With relative board paths the `engine="krt"` route exits 1 (KRT's log: no `.kicad_pro` next
  to the board). The guard passes absolute paths. Not filed, not investigated further.

## Not done

- No ruler was added: crystal distance, connector-to-edge, every-capacitor distance and a
  length-weighted rail width are still the missing rulers SR-2546 lists.
- No second head run was added. Measured on a quiet box since (SR-2796): a finished route has no
  spread to replicate, and a cut-off one is `UNRESOLVED` already, so a `--head-runs` replicate
  would double the head's routing time for nothing.
- The routed stage is not in any CI lane. `nightly-heavy.yml` (`fr-capable`) is where a
  scheduled routed run would go; it would compare main with main-a-day-ago, which is a
  different question from a per-PR guard and was not built.
- `fab.violations` and `check_placement`'s courtyard and pad counts gate here as the issue asks.
  SR-2546 flagged that each needs a ruling before it sits beside the round veto (is 0.3 mm the
  right drill floor for `jlcpcb_4layer`; whose courtyard margin counts). The guard compares head
  with base, so a standing violation on both sides does not fail; the ruling still decides what
  a *new* one means.
