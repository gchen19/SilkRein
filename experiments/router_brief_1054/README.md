# What should an agent know of a board before it writes a router for it? (#1054)

`export_router_brief` (MCP tool, and `silkrein.layout.authoring.pcb.router_brief` from Python) measures a placed board
and returns **information sets**. Each set is there for one decision of whoever writes the router. This folder holds
the boards the figures were tested on, the test, and the pilot in which agents got different sets.

Results: [`design/router_bench/2026-12-28-1054-router-brief.md`](../../design/router_bench/2026-12-28-1054-router-brief.md).

## The sets

"#919" is what the five routers of `experiments/agent_routers_919` did with that kind of figure. "Boards" is what the
backtest on people's boards says of it; the numbers are in the record.

| set | what it decides | #919 | boards |
| --- | --- | --- | --- |
| problem file | nothing: the board as numbers, so nobody writes a KiCad reader. It holds the rules that every router must obey where they apply: clearance and mask margin with each pad, fill settings with each pour, and a guide to its fields | all five wrote a reader; four crash on a board saved by KiCad 10 | - |
| `features` | what the program must support or refuse | no keepouts, pairs or copper already there in any of them | - |
| `rules` | size of the obstacles, one map per kind of track and via | all five | **holds** on the benchmark boards; on the outside boards people leave the class width for almost half of their track |
| `planes` | layers for signals, what still needs a way to a pour | the brief gave the policy | the count of open connections **agrees with KiCad**; the layer role **holds** where the designer typed the layer `power`, and is a guess elsewhere |
| `nets` | size of the job, nets that need more than a connection | used for the plan | tree length forecasts track length; `pairs` go by name, and on some boards nobody drew them as pairs |
| `escape` | via in pad, neck-down, an escape stage or none | formulas applied by hand | **rarely wrong** when it says `narrow`, `via` or `via_in_pad` (people did leave most `walled` pads: their part stands closer than its class allows). It finds a third of the pads people necked on the benchmark, and few on the outside boards; the one-line rule "pad slimmer than its track" finds more, with more false ones |
| `grid` | step and offset, or no grid | all five measured it themselves | not testable on copper |
| `congestion` | is room the problem, and where | used to rule methods out, in no program | the map shows where tracks go, better than a count of pads; people fill the fullest cut to about a sixth |
| `order` | price of a via, rip-up | in no program | adds nothing to tree length for track length or for which nets get a via; improves the forecast of the number of vias on the held-out boards, which stays a rough one |

## The boards

| file | boards | what it is |
| --- | --- | --- |
| `corpus.json` | 184 | PCBench (MIT), pinned; a hash splits them into 91 for development and 93 held out |
| `outside.json` | 50 | open hardware from 44 repositories, pinned commits, routed by people as far as the repositories tell; 8 are the originals of KRT's own test boards |
| `outside_candidates.json` | 72 | everything looked at. The 22 left out have their reason here or in `outside.json` |

Three boards are second copies of a design that is in the lists already; the reports leave them out.
No board file is in this repository. The licence of each is in its row.

    V=kicad_mcp/.venv/bin/python
    $V kicad_mcp/scripts/router_bench_corpus.py prepare --corpus pcbench-4l
    $V experiments/router_brief_1054/fetch_outside.py --jobs 4
    $V experiments/router_brief_1054/backtest.py measure --boards experiments/router_brief_1054/corpus.json --out rows.jsonl
    $V experiments/router_brief_1054/backtest.py report rows.jsonl

`backtest.py` strips tracks and vias, computes the sets, and only then reads the copper people drew. `outcomes.py`
compares the figures with the recorded failures of Freerouting, KRT and Trouting (#141, #658). `bare_boards.py` lets
KiCad fill the pours of each stripped board and compares its open connections with the forecast.

## The pilot

`pilot/PILOT.md` was written before any agent ran. `kit.py` lays out the folders, `grade.py` runs a router and asks
KiCad, `final.py` grades the finished routers and prints the tables.

## Why the routers fail

`causes/CAUSES.md` was written before the eight pilot routers ran on 24 harder boards; its results are at its end. It
needs the routers' own folders, which are not in this repository.

| script | what it does |
| --- | --- |
| `causes/facts.py` | which boards have rules that the pilot's own boards did not need |
| `causes/run.py` | lays out the boards; runs the routers with the files as given or with one fact changed (`--form`) |
| `causes/sort.py`, `causes/compare.py` | errors by the fact behind them; before and after a change |
| `causes/where_open.py` | whether the nets left open are the ones the brief calls hard |
| `causes/pairs.py` | how much of each pair runs side by side, routers and people |
| `causes/strict_again.py` | counts errors along the whole track again |

## Do the hard nets and the pairs help?

`trial/TRIAL.md` was written before the 24 agents ran; its results are at its end. `trial/BRIEF.md` is what each agent got.
**Before using `lay.py` again**, keep `pairs.json` and `base.json` out of the agents' folders: the first lists the judged pairs.

| script | what it does |
| --- | --- |
| `trial/scan.py`, `trial/boards.json` | which boards qualify; the six own and twelve unseen ones |
| `trial/trial_sets.py` | the two sets under test, `hard` and `pairs`; they are not in the tool |
| `trial/lay.py` | lays out the boards and the 24 folders |
| `trial/pair_score.py`, `trial/judge.py` | what a kept pair is; the grader |
| `trial/person.py`, `trial/check_keep.py` | the same marks for people's copper; whether `keep` says what KiCad says |
| `trial/finish.py` | grades the finished routers, and answers the two questions |
