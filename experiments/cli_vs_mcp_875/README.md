# The `silkrein` command against the MCP tools (#875)

144 agent runs on 2026-12-25, 15.73 USD at list price. The design was committed before the first
run: [`PREREGISTRATION.md`](PREREGISTRATION.md).

## Answer

| Is the command… | Result | `cli` / `mcp`, 95 % interval |
|---|---|---|
| cheaper? | **Yes, by about 24 %** | 0.76 [0.72, 0.82] |
| faster? | **No.** About 9 % slower over all tasks; on the four new tasks no difference shows | 1.09 [1.01, 1.17]; new tasks 1.01 [0.87, 1.19] |
| better? | **No difference found.** Not worse, by the rule set beforehand | score 0.968 and 0.968, difference 0.00 [-0.02, 0.02] |

"Cheaper" holds for both models and for the new tasks alone, though not for every task: `repair` cost more. On time, the permutation test does not
reach 5 % over all runs (p = 0.11); for the mid-size model alone it does (1.16, p = 0.003), and for
the small one there is no difference (1.02 [0.89, 1.16]).

Do the command's short results alone improve MCP? Tested in 144 more runs:
[`RESULTS_SHORT_RESULTS.md`](RESULTS_SHORT_RESULTS.md). Not enough to change the default. It also shows that 68 of 72 command runs
used SilkRein and only 43 of 72 MCP runs; where every run did, the command cost 0.73 [0.68, 0.78] of MCP.

## Why it is cheaper and still not faster

The model itself works 15 % less with the command (0.85 [0.79, 0.92]): shorter tool
descriptions, short results, several commands in one shell call. The time saved goes into starting
programs. A run called the command 11 times, and tool time per run was about 25 s against 15 s
(mid-size model) and 22 s against 10 s (small). Each command is a new process that needs 0.3 to
0.9 s before its own work; the MCP server starts once. A third of the calls were
`silkrein help` and `silkrein tools`.

So the start-up work of #875 closed most of the gap (the prototype was 65 % slower, on eight of
these tasks), and the rest is the price of one process per call.

## What the runs showed besides the averages

- **One systematic miss with the command.** In `six`, the mid-size model found U1's missing solder
  mask openings in 3 of 3 runs with MCP and in 0 of 3 with the command. All three MCP runs asked for
  the render of each layer: `per_layer` stands in the tool description they had loaded. The command
  runs called `render_pcb` with no option, one of them after reading its help, and got one picture. Three runs are few, and
  this was seen afterwards, not predicted. The small model missed the fault in all six runs. No SilkRein check
  reports it (#859); if one did, neither arm would depend on it.
- **`render_schematic` and `render_pcb` write the same file** (`<name>.png` beside the project) when no
  name is given: the second replaces the first, without a word. 10 of the 72 command runs rendered both that way in one
  shell call; at least one had to render again.
- **Both arms were misled by the same check.** A command run wrote that `design_review` "reported zero
  parity issues" where C4 was missing from the board, and found it with `kicad-cli` instead (#844).
- Neither arm changed a design file in a read-only task. Each overwrote an older ERC or DRC report in 4 runs.

## Which one to use

- **CI and scripts: the command.** An MCP client is not needed, and the exit code says what was found.
- **An agent with a shell: either.** The command where cost counts; MCP where seconds count. The answers are as good.
- **An agent without a shell, or work on a board open in KiCad with batched edits: MCP.**

What would help both: checks that report what the agents had to find by hand. What would make the
command faster: fewer `help` calls (name the flags that matter in the verdict's file or in `tools`),
and tool modules that import less.

## Scores

Mean of three runs. `mid` and `small` are the two models. All numbers: `results.txt`, `scores.json`.

| Task | score mid mcp / cli | score small mcp / cli | seconds mid mcp / cli | USD mid mcp / cli |
|---|---|---|---|---|
| review | 1.00 / 1.00 | 1.00 / 1.00 | 79 / 77 | 0.31 / 0.23 |
| measure | 1.00 / 1.00 | 1.00 / 1.00 | 31 / 46 | 0.13 / 0.11 |
| edit | 1.00 / 1.00 | 1.00 / 1.00 | 25 / 41 | 0.16 / 0.14 |
| release | 1.00 / 1.00 | 1.00 / 1.00 | 70 / 80 | 0.35 / 0.23 |
| damaged | 1.00 / 1.00 | 1.00 / 1.00 | 31 / 35 | 0.16 / 0.13 |
| t_match | 1.00 / 1.00 | 0.67 / 0.83 | 89 / 89 | 0.38 / 0.23 |
| t_rules | 1.00 / 1.00 | 1.00 / 0.83 | 23 / 26 | 0.10 / 0.08 |
| t_rail | 1.00 / 1.00 | 1.00 / 1.00 | 33 / 50 | 0.14 / 0.12 |
| six (new) | 1.00 / 0.83 | 0.56 / 0.72 | 107 / 71 | 0.37 / 0.22 |
| changes (new) | 1.00 / 1.00 | 1.00 / 1.00 | 38 / 48 | 0.15 / 0.14 |
| repair (new) | 1.00 / 1.00 | 1.00 / 1.00 | 48 / 67 | 0.18 / 0.22 |
| build (new) | 1.00 / 1.00 | 1.00 / 1.00 | 67 / 66 | 0.32 / 0.17 |

## Limits

- Most scores are at the ceiling: 131 of 144 runs had every item right. The eval can say that neither
  arm is much worse; it cannot find a small difference in quality.
- For the mid-size model all misses are the same item in one task, so its quality interval has no width.
- Both arms had a shell. What MCP does without one was looked at in the first experiment, on two tasks.
- Both arms of a pair ran at the same time on one 4-core machine. That is fair, and slower than either alone.
- One vendor's models and client. The client loads MCP tools through its tool search; one that puts all
  261 descriptions into the context would make MCP dearer.
- The author of the command also wrote the tasks and the key. The key is in `score.py`.

## Corrections to the scorer after the runs

The answers behind every failed item were read; so were the passes of the small model's `changes` runs and of the
mask item. Each correction was applied to all runs. Seven marks changed, all from wrong to right,
four in `mcp` and three in `cli`; no answer above changed.

| Item | Why |
|---|---|
| `review` R1 | "56 k" with a space was not recognised |
| `measure` D | 16.1 mV, with all the current through the last stub to pin 3, is right; the key ended at 16 |
| `release` LCSC | a later heading "Not blockers" hid the list |
| `build` packages | SilkRein's own 0603 land is an 0603 package for the LED |

## Running it again

```
python fixtures.py REPO FX
SILKREIN_REPO=REPO EVAL_FX=FX EVAL_WORK=SCRATCH python run.py OUT/mid MODEL 3     # paid
EVAL_FX=FX python score.py scores.json OUT/mid OUT/small
python analyse.py scores.json
```

`FX` also needs the eight older task folders, from
[`agent_ab/fixtures.py`](../adversarial_review_2026-12-25/agent_ab/fixtures.py). The transcripts are not kept here:
they hold paths of the machine.
