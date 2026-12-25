# Adversarial review of the checks, the MCP tools and the command line (2026-12-25)

**Question.** Where do SilkRein's checks say a design is fine when it is not, where do its tools mislead the
agent that calls them, and would the same tools serve an agent better as commands than as MCP tools?

**Method.** Four testers (agent sessions) attacked four areas: the tool boundary, the schematic and spec checks,
the electrical and physical checks, the board and fab checks. They planted known faults in the repo's own example
designs, called the real tools through the MCP boundary, and noted whether each fault was reported. The findings of
the last three areas were then run again by a second session, which got the same output; the boundary findings were run
twice by their finder. What was only read in the code is marked so (part of AN-07). A separate experiment gave an agent the same tasks with
MCP tools and with a command line; a different agent judged the runs, first without knowing which was which.

- [`FINDINGS.md`](FINDINGS.md): all 61 findings, with cause, proposed fix, better message and repro.
- `boundary/`, `schematic/`, `analysis/`, `board/`: `findings.json` and the repro scripts. Outside `boundary/`
  also `matrix.json`, one row per planted fault and check.
- `agent_ab/`: the prototype command line, the tasks, the scorer, the scores, and the assessor's grades and report
  ([`ASSESSMENT.md`](agent_ab/ASSESSMENT.md)).

Code tested: main `a17c8da0`, KiCad 10.0.9. No product code was changed.

## Result in brief

1. **A pass often means "not looked at".** 251 faults were planted for the schematic, electrical and board
   checks. No check that was tried reported 107 of them, and most of those checks answered with a pass or an
   empty list, not with "not assessed". The faults were chosen to find holes, so this is not a miss rate for ordinary
   designs.
2. **The holes share a few causes.** Eight causes, below, account for most findings; a shared file loader and a
   shared input check alone close 15 of the 61.
3. **An agent with a shell corrects for much of this, and pays for it.** In the runs below the agent found the
   truth behind a false pass 12 times out of 12. With the MCP tools alone it missed the ignored rules file 3 times
   out of 3, and said it could not tell. An automatic gate (`strict_drc`, a CI step, a script that reads `ok`) has no doubts.
4. **A command line was cheaper and no less correct, but slower.** See "MCP or command line".

## How a false pass comes about

| cause | examples | findings |
|---|---|---|
| **An empty list of faults is a pass**, whatever was looked at | a schematic given as a board has 0 fab violations; pin-mux is "clean" after judging 0 pins; an empty board passes the fab check | B-02, BF-13, SCH-12, SCH-06 |
| **What the tool does not understand is dropped** | `power_mw` for `power_w` gives 25 °C instead of 440 °C; one typo in the rules file switches off every custom DRC rule; a requested review is not run | AN-03, BF-03, BF-05, BF-08, BF-11, SCH-15 |
| **A figure no design can have is computed with** | a load of −20 A passes; copper thickness 0.035 m gives a 0.0 °C rise | AN-02, AN-05, AN-18 |
| **The name decides, not the circuit** | `3V3_EN` is taken for a supply; `USB_DP`/`USB_DN` is not a pair; a rail's voltage is read from its name and never compared with the divider that sets it | SCH-05, SCH-06, SCH-09, B-09 |
| **Only the easy part is judged** | impedance on the widest section; ampacity on tracks, not on the pour; plane continuity at points 0.5 mm apart | AN-06, AN-08, AN-10, AN-11 |
| **An assumed fact is not checked** | the reference plane is taken to be there; the output connector is taken as the source of its own load | AN-01, AN-09 |
| **One stage hides the fault from the next** | the emitter draws "no connect" on a forgotten supply pin and a power flag on a rail with no source, so ERC is silent; a board that is not its schematic is only a KiCad warning, and only errors count | SCH-01, SCH-02, BF-01, BF-09 |
| **The check runs on something other than what ships** | DRC on refilled zones, gerbers from the stored ones; the package is never compared with the board; the review does not say which of two boards it read | BF-02, BF-04, BF-06, BF-12 |

### How to keep them out

1. **A pass must carry a count.** `judged` greater than 0, with what was not judged listed. A test over the whole
   registry can enforce it.
2. **Refuse, do not guess.** Unknown key, impossible figure, name that matches nothing: an error that names the
   argument, the unit and the nearest valid name. `rf_link_budget` does this already (15 of 15 bad inputs refused).
3. **Plant faults as a standing test.** The scripts here are the start of one: a set of clean designs, a list of
   faults, a table of which check must report each. A new check comes with its rows; a row that turns from caught
   to missed fails the build. An unexplained miss is written down, not hidden.
4. **Rename the nets.** Run each planted fault again with neutral names (`N1`, `N2`, ...). A result that changes
   depends on names, and must say "not assessed" when they do not help.
5. **Compare two independent sources.** Most serious misses here fall to such a comparison: board against
   schematic, gerber against board, BOM against schematic, divider against rail name, tool against hand calculation.

### Faults that no check looks for

Planted, unreported, and not a defect of an existing check: wrong USB-C CC resistors, missing or wrong crystal
load capacitors, two parts at one I2C address, op-amp inputs exchanged, an inductor of the wrong magnitude, a
missing flyback diode. #701 lists some of these; one child of the epic holds the rest.

## MCP or command line

### Which tools can be commands

240 of the 261 tools take files and figures and return a result: each works as a single command, and the
prototype in `agent_ab/silkrein_cli.py` (about 200 lines, generated from the same registry) runs them unchanged. The
other 21 need a live partner: 15 `ipc_*` tools and 4 board queries talk to an open KiCad window (the queries should
read a file too), and 2 start and stop a library server. Long jobs (`build_project`, `autoroute`, openEMS) suit a
command well: the shell runs it in the background, and `build_status` / `stop_build` already work from another process.

### The experiment

*Run again with the finished command, 144 runs: [`cli_vs_mcp_875/`](../cli_vs_mcp_875/). There it was 24 % cheaper,
about 9 % slower and as often right.*

One model (a mid-size one, the same in every run) got the same task in the same folder, with a shell in every arm:

- **mcp**: the server as shipped, 261 tools, found through the client's tool search;
- **mcprev**: the server's `review` profile, 39 tools, all in context (two tasks only);
- **thin**: a `silkrein` command that prints each tool's JSON unchanged;
- **lean**: the same command, with a verdict on the first line, a shortened result, the full JSON in a file, and
  an exit code for clean / findings / refused / not assessed.

Five tasks with a known answer (review a board with three planted faults, measure four figures, edit a schematic,
make a fab package, judge a damaged project), three runs each, and three "trap" tasks where a SilkRein check gives a
false pass. 69 runs, and afterwards 6 more of the first two traps with **mcponly**: as `mcp`, but with no shell and no
way to read a file.

Mean cost per run in USD at list price, and mean time in seconds, three runs each:

| task | mcp | thin | lean | mcprev |
|---|---|---|---|---|
| review a board | 0.33 / 80 s | 0.24 / 106 s | 0.21 / 82 s | 0.33 / 64 s |
| measure four figures | 0.13 / 31 s | 0.15 / 75 s | 0.13 / 80 s |  |
| edit a schematic | 0.19 / 33 s | 0.17 / 84 s | 0.15 / 88 s |  |
| make a fab package | 0.33 / 71 s | 0.28 / 109 s | 0.29 / 135 s |  |
| judge a damaged project | 0.15 / 32 s | 0.14 / 48 s | 0.10 / 41 s | 0.28 / 36 s |
| trap: board is not its schematic | 0.34 / 85 s |  | 0.23 / 103 s |  |
| trap: rules file ignored | 0.10 / 25 s |  | 0.09 / 34 s |  |
| trap: supply drop | 0.15 / 33 s |  | 0.14 / 82 s |  |

**Correct answers.** Every arm got every task right that has one right answer: 45 of 45 in the first five tasks, 6 of 6 for
`mcprev`, 12 of 12 in the first two traps. The supply-drop question turned out to be ambiguous (does the drop count from the
inductor or from the feedback point?): all six runs gave the true 179 mV, and three concluded YES and three NO. So these tasks were too
easy for this model to show a difference in reliability; they show cost and speed.

**Cost.** Over all eight tasks `lean` cost 22 % less than `mcp` ($0.168 against $0.215 a run); over the first five `thin` cost 14 %
less and `lean` 22 % less. In a permutation test within tasks neither difference looks like chance (p = 0.007 for `thin`, below 0.001 for
`lean`). For `lean` it is about a third in the review, the damaged project and the first trap, a quarter in the edit, 13 % in the fab package, and
little or none in the others.
`mcprev`, with 39 schemas in context, cost more than `mcp` with tool search on the same two tasks ($0.30 against $0.24).

**Speed.** The commands were slower: 81 s a run for `lean` against 49 s for `mcp`. Each command loads the whole package first.

**Without a shell.** With MCP tools only, the mismatch between board and schematic was still found 3 times of 3: `verify` lists it, though
the review says pass. The ignored rules file was found 0 times of 3. No tool shows the rules or says that KiCad dropped them. All three
answered CANNOT TELL, which is honest, after 10 to 17 turns and at two to three times the cost of the runs that read the file. So the shell,
not the tools, caught that fault in the other arms.

**Limits.** Three runs per cell, one model, four runs at a time on a small machine, tasks on small boards.

### What the independent assessor found

The assessor was a separate agent on a different model. It graded the 69 final answers first, without being told which arm wrote them (26 answers name a
tool, so the blinding was not complete), and read all 69 transcripts afterwards. Its report is
[`agent_ab/ASSESSMENT.md`](agent_ab/ASSESSMENT.md); the six `mcponly` runs came later and are not in it.

- **No ranking by reliability.** All 69 answers were right, with one false side remark. With 24 of 24, a true failure rate of
  about 12 % could still go unseen.
- **The faults that matter come through either door:** a check that says pass without having checked, and a review that writes
  into the project. Fixing these two is worth more than the choice between MCP and a command.
- **Where agents went around the tools:** which pad is on which net, and track widths (no query on a board file); whether an
  edit changed another net (`diff_schematics` does this, and one run found it); the middle of a part for assembly (B-11).
- **What the commands wasted:** about 93 `help` and 37 `tools` calls against about 150 working ones. The short help left out nested arguments,
  so 16 of 24 `lean` runs asked for the long one as well. The first line "ran, no verdict of its own" was of no use.
- **What MCP wasted:** a tool search or two in most runs, and `verify` straight after `design_review`, which repeats its checks.
- **Why `lean` was cheaper:** fewer turns, since several commands fit in one shell call; not less text.
- It also showed that the scorer's `own_scripts` column undercounts. Do not use that column to compare arms.

### What this says about building the tools

In order of expected gain. The order is a judgement; none of these changes was tested, apart from what the prototype has.

1. **Say what was not checked,** through every door: no clean DRC when the rules file did not load, the mismatches with the schematic in the
   review, a count of what was judged.
2. **Leave the project alone.** Review tools write reports into the project folder. After the 60 runs that were told to
   change nothing, the folder was different in 23: 15 times a tool had overwritten an existing report, 6 times a new
   one was left, and twice the agent, cleaning up, deleted reports that were there before.
3. **Answer the questions agents ask.** Most runs in every arm parsed the `.kicad_pcb` file themselves. Board queries that read a file
   would remove that.
4. **One registry, two doors.** Generate the command line from the MCP registry: `silkrein serve` for clients that
   speak MCP, `silkrein <tool> ...` for a shell, CI and a person. No tool is written twice.
5. **The first line is the verdict,** then what was judged, then the few figures that matter; the full report goes to
   a file whose path is given. The saving came from both: about 14 % from the command, a further 9 % from the short result (that second
   step is weak evidence). MCP results should get the same form.
6. **Exit codes** 0 clean, 1 findings, 2 refused, 3 not everything assessed, so that a script cannot take a gap for
   a pass.
7. **Several steps in one call.** This is what made the command cheaper. For MCP: one call that takes a list of edits, and a
   review that already holds what `verify` says.
8. **Fewer, clearer names.** A short list by task, a first sentence that says what the tool answers, one name for the
   path argument, a project folder accepted everywhere, nested arguments shown in the help.
9. **Start faster.** A command loads the whole package each time (2 to 6 s here). Load a tool's module when it is
   called.

## What the tool list costs

| profile | tools | schema bytes | tokens (bytes / 4) |
|---|---|---|---|
| all | 261 | 651,609 | about 163,000 |
| authoring | 77 | 216 k | about 54,000 |
| analysis | 68 | 152 k | about 38,000 |
| fab | 57 | 109 k | about 27,000 |
| review | 39 | 82 k | about 20,500 |

`build_project` alone is 34.5 kB with 57 parameters. A client with tool search does not load the list; one without
it pays for it in every session: a pilot review with all schemas in context cost $1.37, against $0.32 with tool search.

## What held up

Path confinement (absolute, `..`, symlink, nested inputs), 8 `verify` calls at once on one project, refusal of undeclared
arguments, malformed JSON on the wire, missing files; opens, shorts, edge and outline faults, solder-mask bridges, missing
drill, mask and paste files, wrong JLCPCB rotation; missing or mis-tied I2C pull-ups, 5 V into a 3.3 V pin, a missing
bootstrap capacitor, reversed parts in a spec; length matching, SPICE worst case and Monte Carlo, matching networks,
via ampacity.

## Not covered

Freerouting, KiCadRoutingTools and openEMS (not installed), anything that needs KiCad's window, live supplier data,
`solar_charger` as a base for planted faults, IBIS, 4-layer fab packages, KiCad 9 files. Most planted faults sit on
small two-layer boards. Two figures rest on memory of a datasheet and must be confirmed before use: the ESP32 strap
levels (SCH-07) and the TPS562200 reference voltage (SCH-09).

## Run it again

```bash
PY=kicad_mcp/.venv/bin/python; E=experiments/adversarial_review_2026-12-25; OUT=$(mktemp -d)
$PY $E/boundary/repro.py $PWD $OUT                          # tool boundary
$PY $E/analysis/repro.py $PWD $OUT                          # electrical and physical
$PY -W ignore $E/board/repro.py $E/call_tool.py $PWD $OUT   # board and fab, about 6 min
$PY $E/schematic/name_dependence.py $PWD $OUT               # one of the schematic scripts; each says what it takes
```

`agent_ab/run.py` starts paid model runs (this round: about $16 at list price, pilots included) and needs root for a
private `/tmp` per run. `score.py` and `process.py` read the transcripts, which are not committed.
