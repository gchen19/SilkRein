# Clean projects for the planted-defect test (SR-3258)

`kicad_mcp/tests/test_evals_planted_defects_3258.py` asks what a scenario-grader
pass is worth: it takes a project the grader passes, plants one defect, and
checks which scorecard layers go red. These are the projects it starts from.
They are committed because making one takes a `build_project` run (190-560 s on
this box) and a Freerouting route, and neither belongs in a default `pytest`.

## What is here

One directory per scenario:

| file | what it is |
|---|---|
| `recipe.json` | the MCP tool calls that make the project, in order, and where they came from |
| `project/` | the result: `<name>.kicad_pro`, `.kicad_sch`, `.kicad_pcb` (and `.kicad_dru` when the build wrote one) |
| `reroute.json` | copper patches for the three plants that have to stay a clean, routed board |

Nothing else from the build is kept (no lock file, DSN/SES, reports or renders).

## Where the recipes came from

Each recipe replays the tool calls of an agent run that passed its scenario in
the Opus 5.5 paid panel (SR-3220) or its rerun (SR-3234); `recipe.json` names the
run and the call numbers. `ne555_pwm_tht` starts from the committed
`ne555_pwm` design template (`synthesize_from_template`); the other three carry
the circuit spec the agent wrote. Only the final build, the route and the
edits made after it are replayed; the agent's earlier attempts are not.

## How the projects were made

    cd kicad_mcp
    pgrep -af 'freerouting|fr_bench'     # must print nothing: one router at a time
    PYTHONPATH=$PWD .venv/bin/python ../evals/fixtures/planted_defects/make_fixtures.py

`make_fixtures.py` replays each recipe in a scratch directory, grades the
result with `evals/grade.py` under the scenario's own rubric, and writes
`project/` only when the scorecard passes. Pass scenario ids to redo some of
them. It needs kicad-cli, the pinned Freerouting jar and Java 25
(`FREEROUTING_JAVA`), as `autoroute` does.

## What `reroute.json` is

Three plants move or remove pads: a decoupler deleted, a decoupler moved, a
footprint swapped for another package. Done as a bare edit, each leaves tracks
ending in mid-air, and the grader then fails the board on `track_dangling` or
an open connection. That would record the defect as caught when the thing
that was caught is the untidy edit. So for each of them `make_fixtures.py`:

1. plants the edit on the clean board;
2. removes the tracks and vias KiCad's DRC reports as dangling, repeatedly;
3. if a connection is open, routes the edited part's nets with `autoroute`;
4. requires zero DRC violations and zero unconnected items;
5. stores the difference in tracks and vias as
   `{"remove": [uuid, ...], "add": [track text, ...]}`.

The test applies the edit and then the patch. `--reroute-only` redoes just
this step for the projects already here.

## After regenerating

A regenerated board is a different routed board, so the patches are derived
again in the same run, and the positions the plants use
(`planted_defects.TARGETS`) may no longer suit it. Run the test; where a
verdict moved, read why (`python evals/planted_defects.py <scenario>` prints
the red layers and the reason per plant) before touching the ledger.
