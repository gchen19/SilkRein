# The `silkrein` command

Every SilkRein tool that works on files can be run from a shell, a script or CI. It is a
supported surface, like the MCP server, and it is made from the same tool registry: a tool
added to the server is a command at once, with the same arguments, checks and refusals.

```bash
silkrein                            # start the MCP server on stdio (also: silkrein serve)
silkrein tools impedance            # which tools fit a word
silkrein help analyze_impedance_tool
silkrein verify board.kicad_pro     # run one tool
```

The command comes with the install in the [README](../README.md). In a checkout it is
`kicad_mcp/.venv/bin/silkrein`. An install made before this page needs its `pip install -e` or
`uv sync` run once more.

## Arguments

- Words without a flag fill the tool's required arguments in order; every argument also has a flag
  (`--out_dir`, or `--out-dir`).
- A list is `--nets VCC,GND`, or the flag repeated, or JSON.
- A structured argument is JSON, or `@file.json`: `silkrein build_project @spec.json out --project_name ldo`.
- A flag that is true or false can stand alone; `--no-verify` is `--verify false`.
- A flag or tool that does not exist is refused, with the closest names. Nothing is run.

## Output

The first line is the verdict, then a short result as JSON, then the path of a file with the
full one. Messages and engine logs go to stderr.

```
$ silkrein verify usb_uart.kicad_pro
FINDINGS: ERC 0 errors; DRC 0 errors, 2 warnings, 1 unconnected, 1 differences from the schematic; ...
{"erc":{...},"drc":{...}}
full result: /tmp/silkrein-verify-rds0pmau.json
```

`--json` prints the full result and nothing else. `--get drc.report.counts` prints one part of it.

| Exit code | First word | Meaning |
|---|---|---|
| 0 | `CLEAN`, `PASS`, `DONE` | ran, and reports nothing wrong. `DONE`: a tool that does something and judges nothing |
| 1 | `FINDINGS` | ran, and found something |
| 2 | `REFUSED`, `FAILED` | did not run, or could not finish |
| 3 | `INCOMPLETE`, `UNJUDGED` | ran, but something it should judge was not assessed, or its result has no plain pass or fail |

So `silkrein verify board.kicad_pro` works as a CI step as it stands. Code 3 is not a pass: read
what is named after `NOT ASSESSED`. A start-up check with nothing to judge (no boot pin on the board,
say) is named on the line and does not change the code; one that crashed or left a pin or net open, and
a sheet that was not scored, give code 3. A DRC warning is counted on the line and does
not change it either; an unconnected item and a difference from the schematic do.

A router is judged by the DRC of the board it made: one run with `--no-verify` gives code 3.
`silkrein export_fab_package` gives code 1 when the board has DRC errors or open connections, although the package is written.
`silkrein export` gives code 2 when a kind failed or nothing was written, and 3 when a kind was skipped.

A tool whose result holds no pass or fail the command can read gives code 3, unless it is one of the
tools that only do, describe or compute something (`JUDGES_NOTHING` in
`packages/silkrein/src/silkrein/server/command/verdict.py`). A new tool starts with code 3. A check
that had nothing to look at, such as one with no external connector on the board, gives code 3 too.
`analyze_power_tree` is judged by its `rail_budget`, and `build_project` gives code 1 when the
schematic's nets are not the spec's, ERC finds errors in it, or the drawing has a visual short or a
wire over a part. A tool that places, builds or routes
gives code 1 when a check it ran beside its work failed (a placement that is not legal), and 3 when
such a check could not run.

Where a tool says in its own way that something is wrong, left out or not finished, one line in
`packages/silkrein/src/silkrein/server/command/tool_rules.py` says how to read it. With
`engine="best"` only the board that was kept is judged, not the ones that lost.

An edit gives code 1 when DRC finds more errors after it than before, and code 3 comes also when the
tool could not use something you gave it, such as a net name that is not on the board.
A check that did not run gives code 3 wherever it is in the result, unless you switched it off.
`--max_rows` shortens what is printed, not what is judged. A board built without some of its parts
(`--no-strict_footprints`) gives code 3.

An option that is a switch or a text, such as `--out_png` of `analyze_pdn_tool`, takes the word after
it: put the switch last, or write `--out_png=true`.

The verdict is only as good as the tool's result: a check that misses a fault gives exit code 0.

## For an agent

Give the agent the text of `silkrein --help`, for example in its instructions file. It holds the
order of work and which tool answers what, the same text an MCP client gets when it connects.
In 144 paired agent runs the command cost 24 % less than the MCP tools, took about 9 % longer and
gave answers that were as often right:
[`experiments/cli_vs_mcp_875/`](../experiments/cli_vs_mcp_875/). Each command is a new process, so put
several in one shell call.

Give `render_schematic` and `render_pcb` different `--out_png` names: left out, both write `<name>.png`.

## What does not work from a shell

- `ipc_begin_batch`, `ipc_end_batch`, `ipc_batch_status`, `ipc_rollback_batch`: a batch lives in the
  server that began it. The other `ipc_*` tools need the board open in KiCad, as they do through
  MCP. `describe_net`, `describe_region`, `find_footprints` and `board_summary` need it only when
  they get no `--pcb_path`: with one they read that file.
- `start_library_server`, `stop_library_server`: the library server ends with the process that started it.

`build_status` and `stop_build` do work: run them in a second shell while `build_project` runs.

## Stability

The commands `serve`, `tools` and `help`, the options `--json` and `--get`, the exit codes and the
rule that the first line is the verdict stay as they are within a minor release, and a change is
listed as a breaking one in the release notes. The words after the verdict and the short result
may change: a script reads `--json` or the exit code. Tool names and arguments follow the rules for
the MCP tools ([`packages/VERSIONING.md`](../packages/VERSIONING.md)).
