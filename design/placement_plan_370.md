# #370 — a checked placement plan before routing: what was built, what was measured (2026-12-18)

Three steps were proposed on #370: a placement preflight in `autoroute`, a placement
plan file (`plan_placement` + `<name>.placement.json`), and an intent rule checker on
that plan. All three were built and then measured on boards the repo already holds.
This note says which earned their place, what the measurements changed in the design,
and what is still open.

- Code: `packages/silkroute-layout/.../authoring/pcb/placement_plan.py`,
  `placement_rules.py`; `packages/silkroute/.../server/placement_preflight.py`,
  `server/tools/placement_plan.py`; `plan_board` in `board_emit.py`.
- Tools: `plan_placement`, `check_placement_plan`; `placement_plan=` on `build_pcb` /
  `build_project`; `placement_preflight=` on `autoroute`.
- Tests: `kicad_mcp/tests/test_placement_plan_370.py`.
- Evidence: `design/placement_plan_370/` (`e0`, `e0b`, `e2`, `e3`: script + result).
- No router was run and no paid API call was made. The machine was under heavy load from
  other sessions for the whole session, so nothing here is a routing-time measurement;
  the routing times quoted are the ones the A/B runs recorded when they were made.

## Corpus

- **A/B boards**: the 82 `.kicad_pcb` files under `experiments/authoring_ab_1792/runs*`
  (agent-authored, most of them routed), with the spec and `.constraints.json` each run kept.
- **Other boards**: the 112 other tracked `.kicad_pcb` files (tests, examples, hand-authored
  reference placements, RF fixtures, `solar_charger`); 94 are readable by `check_placement`.
- **Guard specs**: the four layout-ruler-guard specs (`afe4ch`, `rp2040_min`, `rs485_node`,
  `daq_node`).

## Step 1 — placement preflight in `autoroute`: kept, as a report; refusing is opt-in

`e0` ran `check_placement` twice on each A/B board: geometric sections only
(`run_drc=False`), and with KiCad's DRC.

| | geometric only | with KiCad DRC |
|---|---|---|
| wall time, median (max) | 0.2 s (0.9 s) | 4.8 s (9.7 s) |
| boards flagged | 10 of 82 | 41 of 69 that have a project file |
| flagged for a reason a placement can fix | 10 of 10 | 6 of 41 |

- **KiCad's DRC cannot be the preflight.** 35 boards are flagged by DRC alone, every one
  for `hole_clearance` ×4 between a USB-C connector's own pads and its own mounting holes
  (0.194 mm against a 0.25 mm rule). That is in the footprint; no placement changes it.
  The preflight therefore runs the geometric sections only.
- **The geometric check had no false positive on the A/B boards.** Eight of its ten
  boards also fail KiCad's DRC on the same items. The other two are a board with two
  connector pads 2.5 mm off the board, which KiCad does not check (SR-1899), and the
  unrouted copy of an already-counted board.
- **Refusing by default would be wrong.** `e0b`: on the other boards the same check
  flags 19 of 94, and 7 of those are `hand_authored_references/*/good_placement.kicad_pcb`
  — reference placements a person laid out with courtyards tucked into each other on
  purpose — plus three RF fixtures with butted matching parts. So the default is
  `"warn"`: the findings are in `result["placement_preflight"]` and the board is
  routed. `"refuse"` returns `error: "illegal_placement"` before a router is built.
- **What it would have saved.** Five final agent boards in the corpus were routed with
  placement errors, and the routed boards carry exactly those errors. The largest:
  `runs_r7/daq_node/E_sonnet`, seven colliding pairs, `engine="best"` for 1 856 s
  (recorded in its `routed.kicad_pcb.route.json`), eight placement errors in the result.
- **Cost on the result.** A clean placement adds four keys. `autoroute`'s summary form
  was already at 8 258 of its 8 300-byte ceiling, so the ceiling is now 8 400.

Not measured: that a `"warn"` preflight leaves the routed bytes unchanged. It reads the
board and adds a key to the result, and nothing it returns is passed to a router; no
route was run to confirm it.

## Step 2 — the plan file: kept

`e2`, on the four guard specs: `plan_placement(place_board=True)` → `apply_placement_plan`
→ `build_project(place_board=False)` against a direct `build_project(place_board=True)`.

| board | parts | pose differences | `.kicad_pcb` byte-identical | plan time |
|---|---|---|---|---|
| afe4ch | 42 | 0 | yes | 0.1 s |
| rp2040_min | 40 | 0 | yes | 0.8 s |
| rs485_node | 45 | 0 | yes | 1.1 s |
| daq_node | 89 | 0 | yes | 2.9 s |

`e3`, on 48 agent runs: the plan made from each run's spec and its own
`.constraints.json` has every part at the pose and rotation of the board the agent
shipped (48 of 48 runs, 2 596 of 2 596 parts).

**What the measurement changed.** The first `e3` run planned the agents' specs with the
placer off and matched 0 parts: the agents did not put poses in the spec. In all 48
runs the placement lives in `<name>.constraints.json`, one hard anchor per part — the
sidecar is already the placement input agents use. (Three more runs kept a spec: two
have a sidecar with no `version` field, which the loader refuses, and one put its
poses in the spec.) The plan is therefore the
*output* (resolved poses, and `source` = `constraints` / `spec` / `anchor` / `placer`
per part), and it goes back in through the spec's own `pcb_at_mm` fields; it is not a
fourth input format.

## Step 3 — rules on the plan: the legality rules are kept; the intent rules are mixed

**Legality (`stacked`, `collisions`, `off_outline`, `constraints`)** — kept.
`e3` compared the plan's collision pairs with the pairs `check_placement` finds on the
board the agent emitted: 26 pairs on the plan, 26 on the boards, 26 in common, on the
five illegal boards; nothing on the other 43. Median 0.30 s per plan, no board file.

**What the measurement changed.** The first run found 25 of 26. The miss was two 0603
courtyards meeting at a corner by 0.01 mm: 1e-4 mm² of overlap, under the placer
score's 0.01 mm² area floor, and a KiCad `courtyards_overlap` error. The rule now
judges every pair whose envelopes come within 0.05 mm, not only the pairs the score
lists. The placer's own `legal` verdict still has that floor (follow-up below).

**Intent rules**, on the 43 legal agent boards and the placer's four:

| rule | bound | agent boards flagged | placer boards flagged | verdict |
|---|---|---|---|---|
| `crystal_far` | 12 mm | 0 of 28 with a crystal | 2 of 3 | kept — found a placer defect |
| `companion_far` | 5 mm | 11 of 43 | 1 of 4 | kept as a warning; bound not calibrated |
| `decoupler_far`, declared caps | 3 mm | 1 of 1 that declares any | — | kept (the spec asked for it) |
| `decoupler_far`, undeclared caps | 3 mm | would be 43 of 43 | would be 4 of 4 | **not judged**: listed in `measured` only |
| `edge_connector`, declared edge | 1.5 mm | no spec declares one | — | unexercised by the corpus; unit-tested |
| `keep_together` | 5 mm | no spec declares one | — | unexercised by the corpus; unit-tested |

- **`crystal_far` found something no existing report says.** On `rp2040_min` and
  `daq_node` the default placer leaves the crystal 16.7 mm and 15.6 mm from the MCU.
  XOUT reaches the MCU through a damping resistor on both, so `crystal_seat` (which
  seats a crystal wired straight to both pins) does not fire. The rule follows one
  series part. The agents' 31 placements of a crystal measure 5.2–11.4 mm, with one
  outlier at 17.6 mm on a board that is illegal anyway; that is where the 12 mm bound
  comes from. At the first bound tried (8 mm) the rule flagged 20 of those 31.
- **The undeclared-decoupler rule was wrong twice before it was demoted.** First it
  measured nothing on agent boards: the placer's inference skips a user-fixed cap, and a
  hand placement fixes every part. Then, measured against the pin the inference assigns
  (a round-robin over the rail's pins), agent boards read twice as far as the placer's.
  Measured to the nearest IC pin on the cap's rail, an agent board's median cap sits
  2.8–22.1 mm out (3.1–9.0 mm as the median per design) against the placer's
  3.9–4.2 mm, and every one of the 47 boards has caps past 3 mm. A bound that fires on
  every board separates nothing, so these caps are listed and not counted.

## What this says about the original question

- A plan file is worth having for three measured reasons: it reproduces the build
  exactly, it finds the same collisions as the emitted board without emitting one, and
  it records who decided each pose.
- It is not a new source of truth. The inputs stay the spec and the constraints sidecar.
- The intent rules are the weakest part. Of six, two produced a finding, two have no
  specs to run on, one fired once, and one had to be demoted. They are warnings and
  report columns.

## Follow-ups (not in this PR)

1. **Placer: seat a crystal whose pin is one series resistor away.** `crystal_seat`
   leaves it 15–17 mm out on two of the four guard boards.
2. **Placer score: the 0.01 mm² overlap floor misses a KiCad error.** A corner contact
   of 0.01 mm is `courtyards_overlap`; `score_board` does not list the pair, so
   `placement.legal` can be true on a board KiCad rejects.
3. **`check_placement`: mark a DRC error whose items are all one footprint.** The
   `hole_clearance` ×4 inside the USB-C footprint makes 35 of 69 corpus boards
   `legal: false` for something no placement can change.
4. **`plan_placement` at `build_project` level.** It plans what `build_pcb` would place.
   A build with layout recipes passes recipe anchors that this tool does not see; the
   four guard specs use none.
5. **Decide whether `autoroute` should refuse a pad short by default.** `pad_conflicts`
   fired only on boards that are broken (0 of the 26 flagged-by-overlap-only boards);
   courtyard overlaps are sometimes deliberate.
6. **Calibrate the undeclared-decoupler and companion bounds against an outcome** (PDN
   impedance or routed result), not against a distance somebody picked.

## Addendum (#380) — which findings are ever deliberate

`e5` ran the geometric check on the 174 readable tracked boards and split the findings by kind.

| finding | boards | deliberate |
|---|---|---|
| pad `short` | 7 | 0 (stacked boards) |
| pad `clearance` | 5 | 0 |
| `pth_in_courtyard` | 3 | 0 |
| `pad_off_board` | 4 | 0 |
| courtyard overlap and nothing else | 16 | at least 10 |

Thirteen boards carry one of the first four and none is a board somebody meant.
`placement_preflight="auto"` refuses exactly those (`blocking`) and routes the rest.
It shipped as a mode, not the default, because no Freerouting test had been run with it.

**Default flipped (2026-12-19).** The `@freerouting` suite was run with the default at
`"warn"` and at `"auto"`: the same tests pass, fail and skip in both. Only one of the 31
executed tests reaches the router through the `autoroute` tool, so the library entry
point was hooked to run the `"auto"` check on every board handed to a router: 31 calls
in 27 tests, 31 clean placements, none refused. The suite's boards are clean fixtures,
so this shows the flip breaks nothing there; the 174-board sweep above is the evidence
that what it refuses is never meant. `placement_preflight="warn"` restores the old
behaviour for a caller that routes a stack or a short on purpose.

## Addendum (#381) — the plan of a `build_project` build

`e6`, on the `max38641` recipe build (`tests/max38641_build.py`, `use_library_recipes=True`,
7 parts, the recipe anchors 5):

| plan | parts not where the board puts them | time |
|---|---|---|
| `plan_placement` (`build_pcb` level, what #370 shipped) | 7 of 7 | — |
| `plan_project_placement` (`build_project` level) | 0 of 7 | 0.27 s (the build: 1.5 s) |

The project-level plan runs `build_project`'s own front half and then `plan_board` with
the board tail's keywords and clearance rules, as `outline_error_first` (SR-3447) does.
The five recipe-anchored parts read `source: "anchor"`. It draws no schematic and writes
only the plan file. The MCP tool takes it as `plan_placement(build_project_options={…})`.

**One difference left in the round trip.** Built from that plan with the placer off, the
board has every part at the planned pose and the same copper, but it is not byte-identical:
three `Reference` silk texts sit at their default offset. The reference-silk de-overlap
pass (`_resolve_ref_silk_offsets`) runs only when the placer runs. The four guard specs
have no such overlap, which is why #370's round trip was byte-identical. This applies to
`placement_plan=` on `build_pcb` too; it is cosmetic (silk), and it is not fixed here.
