# Running the silkrein server — which code does it load? (SR-1795)

The `silkrein` MCP server is an **editable install**: `kicad_mcp/.venv/bin/kicad-mcp`
imports the package from the checkout it was installed from, at whatever commit that
checkout has checked out **when the server starts**. If agents `git switch` that checkout,
every session's tools change behaviour on the next server restart. On 2026-10-03 the
primary checkout `~/SilkRoute` was on a fix branch **211 commits behind
`origin/main`**.

## What the server tells you now

* `server_info` (tool): package dir, git SHA, branch, dirty flag, commits behind/ahead
  of `origin/main` (at the last fetch, so no network call), and `head_moved`, meaning the
  checkout moved after the server started and you need to restart to load it.
* Every tool result carries `server_staleness` (and a `server_staleness:` line at the
  head of any `warnings` list; a first line on string results) when the loaded code is
  more than `KICAD_MCP_STALE_COMMITS` (default 20) commits behind `origin/main`, or the
  checkout moved since start. Being on a feature branch near main is not a warning.
* Startup prints the same provenance to stderr.
* `KICAD_MCP_STALENESS=0` disables the per-result stamp. The test suite sets it in
  `tests/conftest.py`.

## Recommended deployment: a dedicated checkout that tracks main

Serve from a worktree that no agent works in, fast-forwarded to `origin/main`:

```bash
git -C ~/SilkRoute worktree add --detach ~/SilkRoute-mcp origin/main
# keep it current (cron, or a post-merge hook) — detached, so --ff is a plain checkout
*/15 * * * * git -C ~/SilkRoute-mcp fetch -q origin && git -C ~/SilkRoute-mcp checkout -q --detach origin/main
```

Point the MCP config at that tree, reusing the main venv's interpreter, with
`PYTHONPATH` selecting the code:

```json
"silkrein": {
  "type": "stdio",
  "command": "<home>/SilkRoute/kicad_mcp/.venv/bin/python",
  "args": ["-m", "kicad_mcp.server"],
  "env": {"PYTHONPATH": "<home>/SilkRoute-mcp/kicad_mcp"}
}
```

`PYTHONPATH` wins over the editable install's path hook, so the server loads
`~/SilkRoute-mcp` regardless of what the primary checkout has checked out. Restart the MCP
server after an update; `server_info.head_moved` says when one is due. Dependency changes
(a new requirement in `pyproject.toml`) still need `pip install -e` into the venv.

Never serve from a checkout agents switch branches in: the primary checkout, or any
`SilkRoute-worktrees/*`.

### The same deployment with uv (SR-3086)

The repo is also a uv workspace (root `pyproject.toml`, one `uv.lock`; epic SR-3084 is
splitting the code into `silkrein-*` packages under `packages/`). uv can run the server
from the dedicated checkout with no venv or `PYTHONPATH` to manage:

```json
"silkrein": {
  "type": "stdio",
  "command": "uv",
  "args": ["run", "--project", "<home>/SilkRoute-mcp", "--package", "silkrein",
           "--locked", "silkrein"]
}
```

* The first start builds `~/SilkRoute-mcp/.venv` from `uv.lock` (a few seconds from uv's
  cache); later starts reuse it, and a dependency change in the lock is picked up on the next
  restart, with no `pip install -e`. Measured on a fresh checkout: 216 tools, ~5 s to the
  `initialize` reply.
* `--locked` refuses to start if `uv.lock` is out of date with a `pyproject.toml`, instead of
  silently resolving something else. After changing any dependency, run `uv lock` and commit
  the lock.
* Add `"--extra", "ipc"` for the KiCad IPC tools (`kicad-python`).
* `server_info.release` reports the release version and every package's version (from the
  checkout's `packages/*/pyproject.toml`); `packages/VERSIONING.md` says how they move.
* The profiles file is found the same way (`<checkout>/evals/tool_groups.json`).
* A config written before #638 says `"--package", "kicad-mcp"`. It works until the
  `kicad_mcp` folder is retired; change it to `silkrein`.

The venv + `PYTHONPATH` recipe above keeps working, and CI still uses `kicad_mcp/.venv`.

## Tool profiles: serve a slice of the surface (SR-2584)

The server registers every tool by default (193 on 2026-11-10). A client without deferred
tool loading reads every schema on every turn, and picks the wrong tool more often as the
count grows. Start the server with `KICAD_MCP_TOOL_PROFILE` to register only one slice:

```json
"env": {"PYTHONPATH": "<home>/SilkRoute-mcp/kicad_mcp",
        "KICAD_MCP_TOOL_PROFILE": "authoring"}
```

* Unset, empty or `all`: every tool. This is the default and the profile code does nothing
  on that path (no filter installed, the map is not read).
* `authoring,fab`: comma-separated names take the union.
* An unknown name, or a named profile whose map cannot be read, stops the server at import
  with the reason and the valid names. It never falls back to serving everything.
* `design`: one board from a circuit description to fab files. The tools the server's own
  instructions name, and what they lead to. The desktop extension starts with
  `design,review` ([guide](../../docs/desktop_extension.md)).
* `review`: for looking at a finished board. 39 tools (256 in all, 103 under `analysis,rf`):
  `design_review`, the tools its rows and `unlock`s name, and the renders. Give it to an
  agent that is asked to review and not to change anything.
* The profile is fixed for the life of the process. There is no CLI flag: tools register
  when the module is imported, before `main()` could parse one.
* `server_info.tool_profile` reports `name`, `tool_count`, `withheld`, `groups` and the
  `available` names; startup prints the same line to stderr. Every profile includes the
  `introspection` group, so `server_info` is always there to ask.

**Where the profiles are defined.** `evals/tool_groups.json`, under `profiles`: each is a
list of that file's capability groups, the same groups `evals/report.py --coverage`
partitions the live surface with. A profile may also list single `tools` where whole groups
would be too much; `review` does. There is one text: the server reads
it from the checkout it is running from (`<repo>/evals/tool_groups.json`), which is what
the deployment above is, and an installed package reads the copy the build took from it
(#950). `KICAD_MCP_TOOL_GROUPS` names another map.

**Adding a tool.** Add it to a group in `evals/tool_groups.json` (the existing SR-719 rule).
It then belongs to every profile that lists that group. A new *group* must be added to at
least one profile; `tests/test_tool_profiles.py` fails until it is.

**Measured size** — `scripts/tool_profile_sizes.py`, one real server per profile, `mcp`
1.30.0, measured 2026-12-25 (#715). Bytes are the compact JSON of the `tools/list` payload;
tokens are bytes / 4, a rule of thumb and not a tokenizer count. Description length differs
between `mcp` versions (some dedent docstrings), so re-run the script rather than comparing
against these numbers on another version.

| profile | tools | schema bytes | ~tokens | of `all` | groups |
|---|---:|---:|---:|---:|---|
| `all` | 256 | 614,001 | 153,500 | 100% | (every group) |
| `review` | 39 | 78,659 | 19,665 | 13% | introspection + 35 named tools |
| `authoring` | 77 | 205,067 | 51,267 | 33% | introspection, authoring, verification, refine_repair, simulation, digital_boot |
| `layout` | 94 | 201,200 | 50,300 | 33% | introspection, verification, routing, refine_repair, interactive_ipc, datasheet, mech_3d |
| `rf` | 81 | 210,932 | 52,733 | 34% | introspection, verification, si_pi_rf, openems, antenna, simulation |
| `antenna` | 107 | 314,489 | 78,622 | 51% | introspection, authoring, verification, openems, antenna, routing, fab |
| `analysis` | 68 | 143,272 | 35,818 | 23% | introspection, verification, digital_boot, thermal, safety, si_pi_rf, simulation |
| `sourcing` | 51 | 96,769 | 24,192 | 16% | introspection, sourcing, part_cad, datasheet |
| `fab` | 56 | 102,271 | 25,568 | 17% | introspection, verification, fab, mech_3d, safety |

The grouping was drawn for eval coverage, so three seams show: `refine_repair` holds both
the schematic symbol edits and the board placement graders, so `authoring` and `layout`
both take it; `interactive_ipc` holds the read-only board queries (`board_summary`,
`describe_net`, `describe_region`, `find_footprints`; with `pcb_path` they read a file and
need no KiCad) along with the live-editor mutations, so only `layout` has them; and `verification` (`verify`, the renders, `export`)
is in every profile but `sourcing`.

## Server `instructions` (#402)

The server sends a short MCP `instructions` text at `initialize`: first the call that starts
a review (`design_review` with the project folder), then the order of work
(build, `verify`, render and look, route, release) and which tool answers which question.
It is under 250 words and is rendered from the tools the process registered, so a
sentence naming a tool the active profile withholds is left out. The text is in
`packages/silkrein/src/silkrein/server/instructions.py`; whether a client shows it to the
model is the client's choice.

## Path arguments: one name each, older names still work (#874)

A tool's schema shows one name for each kind of path: `pcb_path` (a board read), `out_pcb` (a
board written), `baseline_pcb_path`, `project_path`, `sch_path`, `gerber_dir`. 28 tools had other
names (`pcb`, `pcb_in`, `pcb_out`, `routed_pcb`, `out_path`, `project`, `directory`). Those names
are still accepted, in a call and on the command line, and no end is planned for them. The table
is `RENAMED` in `packages/silkrein/src/silkrein/server/path_names.py`. A call that gives both
names with two values is refused (`argument_given_twice`). The schema says
`additionalProperties: false`, so a client that checks arguments against it before sending has
to use the published name.

Results are JSON without indentation.

## What a check judged: the `assessment` block (#846)

`ok` means "the call ran" in most tools and "the design passed" in some, and a result with no
findings looks the same whether forty nets were judged or none. So the result of every checking
tool has one more key. No other field changes:

```json
"assessment": {"verdict": "incomplete", "judged": 3, "not_judged": 4, "unit": "ratings",
               "why": "unassessed: J1, R1, R2, C1"}
```

| `verdict` | meaning |
|---|---|
| `clean` | nothing wrong in the `judged` things; `not_judged` is what that does not cover |
| `pass_with_waivers` | clean, but for checks a named person accepted, or parts and pins the spec says are left open on purpose |
| `findings` | something is wrong |
| `incomplete` | nothing wrong was found, and it is no pass: `why` says what is open |
| `not_assessed` | there was nothing to judge, or the tool could not |

- It is the verdict of the command line (`docs/command_line.md`) with one rule added: `clean`
  needs something that was judged. A SPICE worst case with no limits ends with exit code 0
  there and is `not_assessed` here.
- `judged` is null when the result does not say. A thing judged in part counts on both sides.
- `not_judged` counts what the result lists, sometimes in rows and not in `unit`. Zero does not
  mean that the check covers everything: its docstring says what it cannot see.
- A refused call (`ok: false` with a reason) has no block. Nor has a tool that does, describes
  or computes something, such as `build_project` or `export_pin_map`.
- Where the counts come from is one table, `COUNTED` in `silkrein/server/assessment.py`. A new
  checking tool without a row fails `tests/test_assessment_846.py`.

## Result size: `max_rows` on the tools with long lists (#165)

A tool profile cuts what the server sends on every turn; `max_rows` cuts what one call
returns. `max_rows=0` returns the complete result and `max_rows=N` returns the summary
form. The default is `0` on every tool but one:

**`verify` defaults to `max_rows=5`.** A call that does not name the knob gets the summary
form: 5 rows of each list, `report.counts` for the totals, and in `full_report` the
`.erc.json` / `.drc.json` files that hold every row. Pass `max_rows=0` for both reports
complete in the result. They are never beside the design (#872): a project with design records
has them in `<project>.kicad_mcp.records/reports/`, any other in a folder of its own under
`$SILKREIN_REPORTS_DIR` (default `~/.cache/silkrein/reports`), the last report of each design.
With `KICAD_MCP_WORKSPACE_ROOT` set, point `SILKREIN_REPORTS_DIR` inside the root if other
tools are to open them. It is the one tool whose full report is on disk whatever the
caller asks, and 5 is the cap its size was measured at: 21.6 KB complete, 5.6 KB capped,
on the 17-part board of `tests/fixtures/payload_165`. Count rows with `counts`
(`drc.report.counts.unconnected_items.total`) or with the number `truncated` holds for
the list, never with the length of a list that `truncated` names.

`verify` also returns two summary blocks (#402), the same at every `max_rows`:

* `bring_up`: boot straps, boot sequence, power cycles, floating control pins, voltage
  mismatches and the wiring of BOOT, COMP and SS pins (#743), run on one net graph. Each check has a `status` (`findings`, `no_findings`,
  `partly_assessed`, `not_assessed`, `failed`), its counts, up to three `worst` rows, and
  the `tool` that returns everything (`tool_not_served` under a profile without it).
  `assessed` and `not_assessed` name the checks. Pins and rails resolve by name, so a
  check that recognised nothing is `not_assessed` with the reason, never a zero. A
  voltage mismatch on a part with several supplies, one of which matches the other end,
  is counted as `undecided`: `check_voltage_mismatch_tool` reads one rail per part.
* `legibility`: LETHAL and HARD counts by kind over every sheet of the project, as
  `score_schematic(sheet, lens="eyeball")` reports them. A sheet larger than 4 MB, or one
  reached after 10 s of scoring, is named in `not_scored`.

Neither changes the ERC or DRC result, and an exception in one is reported inside it. They
add about 1 s (one netlist export plus the scoring) and 1.4 to 3 KB of result text; the capped result on
the 17-part board above is now 7.3 KB. The code is
`packages/silkrein/src/silkrein/server/verify_summary.py`.

`record_trace_check` does that itself (#208): a field ending in `.len()` that points at a
list `truncated` names records the count before the cut, for any tool's summary form, and
the call returns a warning naming the field and the rows the result holds. Where that
count cannot be tied to the list (the marker disagrees with `counts`, the thing cut is
text, or the marker key is not a path into the result) the check is refused; call the tool
with `max_rows=0` and record that result. The reader is
`packages/silkrein-core/src/silkrein/core/result_marker.py`.

| tool | summary form | `full_report` |
|---|---|---|
| `verify` | violation / unconnected / parity lists cut, `report.counts` added | the `.erc.json` / `.drc.json` kicad-cli writes |
| `autoroute` | `drc_before` / `drc_after` as `counts` + N rows, router log cut to its tail | `<routed stem>.autoroute.json` |
| `build_project` | ref lists and `lethal_*.items` cut; `placement` and per-sheet search diagnostics omitted; of `sheet_layout` and `captions` only the verdict, its reason and what is left to do | `<out_dir>/<project>.build_result.json` |
| `analyze_all_power_rails_tool` | `rails[].paths`, each `path_segments` and the discovered `pads` cut | `<board stem>.pdn.json` |
| `recommend_stackup` | N candidates whole, the rest one row each in `also_ranked` | none (`{}`): it has nowhere to write, call again with `max_rows=0` |
| `check_via_ampacity_tool`, `dft_coverage`, `score_schematic` | rows per via, per net and per violation tier; `rows_left_out` says how many are missing from each list; verdicts, counts, `violations` and `warnings` of `dft_coverage` are whole | none (`{}`): they only read, call again with `max_rows=0` |
| `report_board_craft`, `report_bga_escape` | each list cut | none: `truncated` holds the counts |

In the summary form of the first five:

* each list in the table is cut to its first N rows, and `truncated` maps its path to the
  number it held;
* a DRC / ERC report gains `counts`: totals by type, severity and net, taken before the cut;
* a block that explains a verdict but is not one is left out and named in `omitted`
  (`a[].b` means that key of every item);
* `full_report` maps a label to the JSON file that holds everything, or to
  `{"not_written": reason}` where the directory cannot be written.

A warning, a verdict or a count is never cut. The code is
`packages/silkrein/src/silkrein/server/result_detail.py`; its module docstring is the
contract, and `tests/test_tool_payload_size_165.py` holds each summary under a ceiling in
bytes. `scripts/measure_tool_payloads.py` measures the five tools on one board, in both forms.

**Adding a tool with long lists.** Give it the same knob with the same meaning
(`max_rows: int = 0`, complete by default) and say what it cuts in the tool's docstring,
inside the first 2000 characters, which is what a client delivers. A capped default is a
decision per tool, recorded here and in `test_verify_is_the_only_registered_tool_capped_by_default`.

## What a client is told about a call

* **A refusal is an error.** A call that did no work (a wrong or missing argument, a tool
  that is not there, a file of the wrong kind, a missing engine) goes out with
  `isError: true` and a JSON body: `ok: false`, `reason`, and mostly `error_type` and
  `error`. `did_you_mean` holds the closest names. A check that ran and found something is
  an answer: `isError` stays false, also where that check says `ok: false`. So does a refusal
  that brings a table or a block of its own.
* **Every tool says what it may do**, in its annotations. `readOnlyHint` is true for a tool
  that changes no file of the project with any arguments. `destructiveHint` is true for one
  that can write a design or library file, or change the board open in KiCad. Neither is
  true for a tool that only writes files of its own; `verify` and `design_review` are among
  these: they leave no report beside the board (#872), but each writes its entry in
  the project's design record. The table is
  `silkrein/server/tool_effects.py`; a new tool needs a line in it.
* **Every tool has a title** for a person to read, such as "Analyze AC PDN" for
  `analyze_ac_pdn_tool`. It is made from the tool's name; a new abbreviation, or a name that
  says too little about what the tool does, needs a line in `silkrein/server/tool_titles.py`.
* **`serverInfo.version`** is SilkRein's release.
