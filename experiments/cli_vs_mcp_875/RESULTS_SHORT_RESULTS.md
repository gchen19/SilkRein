# Short results in the MCP tools: do they help? (#875, #165)

144 agent runs on 2026-12-25 and 26, 17.29 USD at list price. Rules set before the first counted run:
[`PREREGISTRATION_SHORT_RESULTS.md`](PREREGISTRATION_SHORT_RESULTS.md).

## Answer

**Not enough to change the default.** The planned comparison shows a gain, but most of it comes from runs in
which the short results were never read.

| `short` / `mcp`, 95 % interval | Cost | Wall time | Score, difference |
|---|---|---|---|
| All 144 runs (planned) | 0.90 [0.84, 0.95] | 0.91 [0.85, 0.97] | 0.00 [-0.03, 0.03] |
| Cells where all six runs called SilkRein (78 runs) | 0.97 [0.91, 1.05] | 1.02 [0.95, 1.08] | 0.01 [-0.03, 0.06] |
| ... mid-size model (48) | **0.90 [0.86, 0.95]** | 0.97 [0.92, 1.03] | 0.01 [0.00, 0.02] |
| ... small model (30) | 1.10 [0.93, 1.32] | 1.09 [0.94, 1.27] | 0.02 [-0.10, 0.14] |
| Cells where no run called it (36) | 0.91 [0.80, 1.03] | 0.89 [0.79, 1.02] | -0.01 [-0.04, 0.00] |

A cell is one task with one model, three runs an arm. Only the first row was planned; the split was made after
the runs.

By the rule set beforehand, "cheaper", "faster" and "not worse" all hold in the first row, which is what a
recommendation needed at least. It is not given, because the row does not measure what was asked:

- **54 of the 144 runs never called a SilkRein tool**, 28 in `mcp` and 26 in `short`. They used the shell and
  `kicad-cli`. A reply that nobody gets cannot save anything, yet those cells differ by as much as the total.
- **One cell carries most of the time saved.** The small model built the project with SilkRein in all three `short`
  runs (75 s, 0.019 USD) and by hand, with its own generator script, in all three `mcp` runs (235 s, 0.054 USD).
  It chose before any reply had come, and the first request was the same size in both arms. In the
  earlier eval one of three `mcp` runs chose SilkRein. Without that cell: cost 0.93 [0.88, 0.99], time 0.95 [0.89, 1.02].

What remains is about 10 % lower cost for the mid-size model where it uses the tools, and no gain for the small one.
The replies did shrink as planned, from 23,000 to 9,000 characters a run (mid-size) and from 19,000 to 11,000
(small). But 20 of the 46 `short` runs that used SilkRein opened a file with the full result, 12 of 20 with the small
model, which also needed more turns (1.24 [1.10, 1.40]).

So of the command's 24 % lower cost, short results explain a part for one model. The rest is in what else the command
does: several calls in one shell command, and no tool descriptions to load.

## What seems worth more: that the tools are used at all

| Runs that called SilkRein | mid-size | small |
|---|---|---|
| MCP, both evals | 55 of 72 | 32 of 72 |
| MCP with short results | 26 of 36 | 20 of 36 |
| The command | 35 of 36 | 33 of 36 |

The command's text stands in the agent's instructions. With MCP the client shows only the names of 263 tools until
the model searches for one, and the small model often did not. This was seen, not tested; the two ways differ in
more than that text. A test of it would give the MCP arm the same few lines in its instructions.

The result of the first eval stands with this split: where all six runs used SilkRein, the command cost 0.73
[0.68, 0.78] of MCP and took 1.16 [1.08, 1.24] of its time (end of `results.txt`).

## A fault that passed every check

In one `short` run the small model left pin 2 of the output connector (ground) out of the spec. The build drew it as a
deliberate no-connect, so ERC, the netlist comparison and `verify` passed, and the agent reported success. The full
result does not mention it either, so the shortening did not hide it. `check_spec` is silent on the same spec. Added
to #854, whose proposed check covers supply pins only.

## Limits

- The split was chosen after seeing the data, and which cells it takes depends on what the agents did.
- Three runs a cell: the 30 runs behind the small model's row allow anything from 7 % cheaper to 32 % dearer.
- Quality is at the ceiling: 132 of 144 runs had every item right.
- Short results are not free for other clients: the tools' output schemas had to go, and a client that reads the
  JSON would break. An option of the server would avoid that.
- The limits of the [first eval](README.md#limits) hold here too.

## Scores

Every failed item was read in the answer or the files: 12 runs, 6 in each arm. No mark was changed.
Two are strict: `release` wrote a complete package, but in `project/fab` instead of `./fab`; `damaged` named the line where
the board file breaks without saying that it is cut off. Numbers: `results_short.txt`, `scores_short.json`.

## Running it again

As in [`README.md`](README.md#running-it-again), with `EVAL_ARMS=mcp,short` for `run.py` and `mcp,short` as the second word of
`analyse.py`.
