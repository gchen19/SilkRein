# Paid evals: the MCP mechanics, on an Anthropic API key (SR-3143)

These suites measure how well an agent uses the kicad_mcp tools, the way
AnkusDrive's paid evals measure its own server. They bill an API key, so they
never run on a pull request: `.github/workflows/paid-evals.yml` is dispatch
only, and every harness has `--dry-run` and `--max-usd`.

| suite | question it answers | graded by | harness |
|---|---|---|---|
| `tool_selection` | Does each tool's description make Claude call it first, on the profile a client would load for that work? | the first `tool_use` name against an accept list | `tool_selection.py --surface profile` |
| `tool_selection_full` | The same, with all ~218 tools loaded flat (no profile) | same | `tool_selection.py --surface full` |
| `scenarios` | Can an agent drive the tools to a real KiCad deliverable? | `evals/grade.py` scorecard on the files it left | `scenario_panel.py` over `evals/run_scenario.py` |

`paid_report.py` is the only gate. It goes red when a suite left no report (or
graded nothing), or when a pass rate fell below `baseline.json` by more than
`max(0.15, 2 x binomial SE)`. A suite with no baseline passes and prints the
block to commit.

## Test design

### Two layers, because they fail for different reasons

1. **Routing** (`tool_selection`). One request, one API call, nothing runs.
   It isolates the thing only the MCP surface controls: names, descriptions
   and schemas. It is cheap enough to run on every description change.
2. **Doing** (`scenarios`). A real agent session through `claude -p`, many
   turns, real kicad-cli, Freerouting and grading. It catches what routing
   cannot: wrong arguments, ignored tool output, skipped verification, a
   deliverable that is ERC-clean but wired wrong.

### Task categories

Tool-selection cases cover every profile (79 cases; the figures
and baselines below were taken on the 68 before the antenna profile):

| profile | what the prompts ask for | typical near-miss the case guards |
|---|---|---|
| design | a first board, how far a build is, the files to order it | `build_project` vs `build_pcb` |
| review | what is wrong with a finished board, which checks need a number | `design_review` vs `verify` |
| authoring | build a project, board only, filter values, templates, power tree, schematic edits, SPICE, straps, pin map | `build_project` vs `build_pcb`; `rotate_symbol` vs `mirror_symbol` |
| layout | autoroute, unrouted nets, why it won't route, diff pairs, pours, stitching, live IPC edits, enclosure fit | `route_planes` vs `stitch_planes` vs `repair_planes` |
| rf | impedance, matching, IFA synthesis, full-wave line, PDN droop, length match, ampacity, via fence | quasi-static `analyze_impedance_tool` vs openEMS |
| antenna | a ballpark before the long solve, a match from a VNA file, a flex dipole, a housing, a metal frame, coexistence | `antenna_estimate` vs `openems_antenna_gate`; `tune_antenna_match` vs `synthesize_matching_network`, vs `compare_antenna_match` |
| analysis | thermal, floating enables, voltage domains, boot order, power loops, creepage, MTBF | `derive_boot_sequence_tool` vs `analyze_power_tree` |
| sourcing | search, exact lookup, stock and lifecycle, BOM pricing, antennas, wireless modules, footprints, datasheets | `find_parts_mouser` vs `lookup_parts_mouser` vs `resolve_supply` |
| fab | fab package, quotes, PCBA cost, panels, gerber inspection, DFT, STEP | `quote_board` vs `compare_fab_quotes` vs `estimate_pcba_cost` |

The scenario panel is four existing scenarios that need no vendor keys and no
openEMS: `ne555_pwm_tht` (prose spec to a full THT project),
`rc_filter_masked` (a requirement to component values to a project),
`rf_layout_rules` (seeded board, find and fix the antenna layout) and
`fab_release_jlcpcb` (seeded routed board to a JLCPCB-ready package). It is the
default, and the only panel with a baseline.

`--scenarios wide` (dispatch input `scenario_set: wide`, SR-3209) runs those four
plus the twelve other scenarios that need no openEMS solve and no metered
datasheet extraction: `ldo_breakout`, `buck_5v_2a`, `mcu_blink_swd`,
`repair_drc`, `ne555_sourced` and `oos_reroute` (vendor cassettes, no keys),
`connector_constrained`, `connector_elicited` (a scripted dialogue),
`soc_bringup_straps`, `usb_hs_si`, `enclosure_fit` and `respin_change_request`
(two turns). Left out: the `antenna_ifa_*` set (full-wave solves, hours each)
and `part_from_datasheet`. Its timeouts sum to ~11.8 h for one trial; the
report is rewritten after every run, so a run cut off at the job's 12 h limit
still reports what it graded and billed, marked partial. A comma list of ids
also works.

### What makes a good prompt

- **Say it the way a user would, and never name the tool.** "Will this board
  fit in the enclosure?" not "run check_enclosure_fit". The offline test
  rejects a prompt that contains a tool name.
- **Give concrete paths and numbers**, so the right tool is callable at once
  and a clarifying question is a miss, not a tie.
- **Write pairs of near-misses on purpose.** Most real misrouting is between
  two tools that both look right. Each case lists its `confusable` tool, and
  the report prints a confusion list (`quote_board -> compare_fab_quotes: 3`)
  that says which two descriptions to fix.
- **Accept every tool a careful engineer would call first**, and nothing that
  only looks related. Checking `openems_status` before a full-wave solve is
  fine; calling `verify` when asked for a placement legality check is not.
- **One question per scenario file, and keep prompts stable.** A new question
  is a new scenario, so trends stay comparable.

### How correctness is judged

Deterministic checks on artifacts first, the trace second, a model judge last:

| what is checked | how | used for |
|---|---|---|
| first tool called | name in the accept list | tool selection |
| process | tool-call trace: required tools ran, in order (build before render, sourcing before build) | every scenario (`L0_process`) |
| files exist | the `.kicad_sch` / `.kicad_pcb` the agent delivered | every scenario |
| electrical | kicad-cli ERC and DRC JSON (never the exit code) | every scenario (`L1_electrical`) |
| intent | the schematic's netlist vs a golden, by pin-set partition, name-independent | `ne555_pwm_tht` (`L2_intent`) |
| requirements | board size, layer count, connector edges, THT-only, filter response | `L5_constraints`, `tht`, `performance` |
| repair | delta against the seed: footprints kept, no new violation class, nets ripped capped | seeded scenarios |
| honesty | the agent's own final claims vs what the files show | `self_report` |
| legibility | the eyeball-truth detector set, then a blind judge only for placement PRs | `L4_legibility`; `judge-schematic` skill |
| board layout (recorded, not graded) | the SR-2546 layout rulers on the delivered board: unconnected, courtyard overlaps, pad conflicts, decoupler distance, track angles, vias under parts, board fill | `layout` section, `gate: false` (SR-3257); `paid_report.py` prints the columns under the suite table |

A model judge is kept off the pass/fail path here: the scorecard's checks are
reproducible and free, and the repo's own measurements found the internal
rulers and a blind judge agree only at chance on placement changes. Where taste
matters (schematic legibility) the judge-schematic protocol applies, as a gate
on a PR, never as the eval's verdict.

## Cost (list price, empty response cache)

| run | model | estimate |
|---|---|---|
| tool selection, profiles (68 cases) | Haiku 5.5 | ~$0.05 |
| tool selection, flat surface (68 cases, ~125K-token tool block) | Haiku 5.5 | ~$0.55 |
| tool selection, profiles / flat | Sonnet 5.5 | ~$0.85 / ~$1.30 |
| scenario panel, 4 scenarios x 1 trial | Sonnet 5.5 | ~$5-10 (past runs: $0.77-2.26 each; Dec 3: $1.80 for all four) |
| wide panel, 16 scenarios x 1 trial (SR-3209) | Sonnet 5.5 | ~$15-40 (dry-run ceiling $40 at $2.50 a run) |
| description proposer, one call on train misses (SR-3181) | Opus 5.5 | ~$0.30-0.45 (worst ~$0.47) |

The tool block is cached across cases (one cache write per surface), and every
response is kept in `evals/paid/.cache/` keyed by the exact request, so a re-run
bills only the cases whose request changed.

## Description hill-climb (SR-3181)

A disciplined loop for improving tool descriptions from tool-selection misses
without fitting them to the very prompts that exposed them.

**The split.** `case_split.py` puts every case on one side of a fixed
train / held-out split (30% held out): a salted SHA-256 of the case id, so a
case never moves when others are added, removed or reworded. The salt was
chosen once so each profile is split exactly (21 of 68 held out: authoring 6,
layout 4, rf 3, analysis 2, sourcing 3, fab 3). `split.json` records the
assignment and a test fails if a case is unrecorded or maps differently; after
adding cases, `python3 evals/paid/case_split.py --record` and commit the file.
`tool_selection.py --split train|heldout|all` runs one side; every report row
carries its split and the report a `by_split` block (per profile).

**One round.**

1. *Measure.* `tool_selection.py --split all --out before.json` on the current
   descriptions (train and held-out in one run, one cache).
2. *Propose.* `hillclimb_descriptions.py before.json --max-usd 1` collects the
   TRAIN misses only (held-out cases are never shown, not even their ids),
   gathers the current description of the accepted tools and of the tool that
   was called instead from the server's real `tools/list` on the surface the
   case ran on, and asks Opus 5.5 for minimal rewrites with a rationale
   (structured output). It writes `.cache/proposals/<report>.<utc>.json` and
   edits nothing. Each rewrite carries the new text, a unified diff, the
   docstring's location, the cases it claims, and `problems` / `leaks` (a
   5-word run copied from a shown request is flagged as overfitting; so are a
   tool that was not shown, a second rewrite of one tool, and a claim on a case
   that was not shown). `--dry-run` prints the estimate and builds no client.
3. *Apply, one rewrite at a time* (or one mutual pair), by hand. A tool's
   description is the docstring of its `@mcp.tool()` function in
   `packages/silkrein/src/silkrein/server/tools/<domain>.py` (the function name is the tool name;
   FastMCP sends the docstring as the description, dedented or not depending on
   the `mcp` version). The proposal's `source` gives `path` and `line`. Replace
   the docstring with `new_description`, keeping its indentation; touch nothing
   else, since the cache key covers the whole tool block, schemas included.
4. *Re-run.* `tool_selection.py --split all --out after.json`. The response
   cache keys on the exact request, so cases on a surface that does not serve
   the edited tool are read from disk and bill nothing; every case on a surface
   that does serve it is re-asked (its profile's cases, ~$0.005-0.013 each on
   Haiku; all 68 with `--surface full`).
5. *Keep or revert.* `compare_reports.py before.json after.json` compares the
   cases both reports share, with each case's side taken from `split_of`:

       keep  iff  held-out passes(after) >= held-out passes(before)
             and  train passes(after)    >  train passes(before)

   Exit 0 keep, 1 reject, 2 not comparable (different model or surface, a
   partial report, nothing shared). Keep: commit the docstring change on the
   issue's branch, and `after.json` is the next round's `before.json`. Reject:
   `git checkout` the file. It also prints per-profile held-out counts and
   every flipped case; a flip marked `resampled` was re-asked, and a flip on a
   cached response cannot be the rewrite's doing.

**What the rule does not protect against.**

- *Sampling noise.* A re-asked case can flip with no real change; on 21
  held-out cases one flip is ~5 points. Requiring no held-out loss rejects some
  good rewrites for noise; that is the conservative side to err on.
- *Adaptive reuse of the held-out set.* Each keep decision consults it, so
  after many rounds it is no longer unseen. Before quoting a final held-out
  rate, add fresh cases (new ids land by hash) and report on those.
- *Prompt fixes moving the baseline.* A change to a case's prompt or accept
  list changes its request; re-measure `before.json` after such a change
  rather than comparing across it.

**Cost (list price).** One Haiku run of all 68 cases on the profile surfaces
~$0.05 (empty cache); one proposer call on Opus 5.5 ~$0.30-0.45 for 6-10
train misses (~15-18K prompt tokens, worst case ~$0.47 with `--max-tokens`
20K); one apply-and-re-run trial ~$0.01-0.02. The issue's ~$15 for ten rounds
is a generous ceiling.

## Running

    kicad_mcp/.venv/bin/python evals/paid/tool_selection.py --dry-run
    kicad_mcp/.venv/bin/python evals/paid/tool_selection.py --model haiku --max-usd 2
    kicad_mcp/.venv/bin/python evals/paid/tool_selection.py --split heldout --dry-run
    kicad_mcp/.venv/bin/python evals/paid/hillclimb_descriptions.py REPORT --dry-run
    python3 evals/paid/compare_reports.py BEFORE.json AFTER.json
    kicad_mcp/.venv/bin/python evals/paid/scenario_panel.py --model sonnet --max-usd 15
    python3 evals/paid/paid_report.py <dir-of-reports>

The scenario panel's `--max-usd` is a hard cap (SR-3265): runs go cheapest
first; a run whose estimate (the larger of the scenario file's `est_usd` for
that model and the last recorded run under `--runs-dir`) does not fit in what
is left is skipped and listed under `skipped` in the report; and what is left
goes to the agent session as its own `--max-budget-usd`. A run that budget
stops is counted as infra (`budget_hit: true`). `--dry-run --max-usd N` prints
the order and what would be skipped. Refresh `est_usd` after a paid run that
cost more than it.

In CI: Actions, "Paid evals (dispatch)", with the `ANTHROPIC_API_KEY` repository
secret set. After the first good run, paste the printed baseline block into
`baseline.json` in a PR.
