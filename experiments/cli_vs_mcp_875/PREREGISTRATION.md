# Is the `silkrein` command faster, cheaper and better than the MCP tools? (#875)

Written and committed before the first run.

## Question

The owner made the command line a supported surface on 2026-12-25 and asked whether it is faster
and better than MCP. In the first experiment
([`agent_ab/`](../adversarial_review_2026-12-25/agent_ab)) a prototype cost 22 % less and took
65 % longer, with every answer right in both arms. The model's own time was the same (35 s and 38 s a
run); the rest was each command loading the whole package. The command now loads only the tool it
runs. That experiment could not rank the arms by quality, because no task was hard enough.

## Arms

| | `mcp` | `cli` |
|---|---|---|
| Tools | the MCP server, tools found by the client's tool search (its default) | the command on `PATH` |
| Guidance | the server's `instructions`, sent when the client connects | the output of `silkrein --help` in the system prompt |
| Shell and file tools | yes | yes |

Same commit, same KiCad, same machine. Both arms of a task run at the same time, one pair at a time.

## Tasks and runs

Twelve tasks (`tasks.py`): the eight of the first experiment, whose transcripts shaped the
command, and four new ones that nobody ran before the command was finished: `six` (find six
planted faults), `changes` (find six changes between two versions), `repair` (route two missing
connections) and `build` (make a project from a description). Two models, one mid-size and one small.
Three repetitions: 12 x 2 x 2 x 3 = 144 runs.

## Measures

1. **Quality**: the share of a task's items that are right, by `score.py`, against a key, without a model.
2. **Time**: wall time of the run. Reported with the model's own time, so the tools' share shows.
3. **Cost** in USD, as the client reports it.

For time and cost, the ratio `cli` / `mcp` of geometric means over tasks; for quality the
difference of means. 95 % intervals by a bootstrap within each task and model; p by permuting
the arms within each task and model (`analyse.py`).

## Decision rules

- **Faster** or **cheaper**: the interval of the ratio lies below 1.
- **Better**: the interval of the quality difference lies above 0.
- **Not worse**: its lower end is above -0.05. Otherwise the answer is "cannot tell".
- Each is reported for both models together, for each model, and for the four new tasks alone. If
  the new tasks disagree with the old ones, the new ones count.

## Also reported

Runs that changed a design file or lost a report on a read-only task, runs that hit a limit, turns.

## Rules

No run is dropped. A run that failed for a reason outside the arms (API or container error) is
repeated and named. The scorer may be corrected if it misreads an answer; each correction is named, applied
to both arms and to all runs. Nothing in the product changes between the first run and the last.
Spending stops at 40 USD.
