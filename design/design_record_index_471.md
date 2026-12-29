# The design-record index (#471)

What a project's records of intent and result are, where each lives, and whether they
still agree. The owner's decision of 2026-12-22 on #471 sets the shape: an index that
points, not one file everybody rewrites; one append-only file per change; a checker.

Code: `silkroute.analysis.design_records` (the store and the checker),
`silkroute.server.design_record_hooks` (`build_project`, `verify`),
`silkroute.server.design_record_writers` (every other wired tool),
`silkroute.server.tools.design_records` (`check_design_records`,
`record_design_change`). Tests: `kicad_mcp/tests/test_design_records_471.py`,
`kicad_mcp/tests/test_design_record_writers_471.py`.

## Before this

A two-resistor project built with `build_project` and graded with `verify` on
`3af9e264` left ten files. The only one that recorded anything about another was
`.kicad_mcp.board.json` (hashes of three board files, read only by the next build):

- the circuit spec was in no file, and no file held its hash;
- the fab profile named in the spec was in no file, only the numbers it led to;
- the lock, constraints and rules did not say which build used them;
- `demo.erc.json` and `demo.drc.json` did not say which bytes they graded, so a report
  from before an edit looked the same as one from after it.

The requirements trace does hash the design a check read (#256), but only for checks
somebody records in a trace.

## Layout

```
<project>.kicad_mcp.records/
    index/<record>.json      one entry per record    kicad_mcp.design_record/1
    changes/<id>.json        one file per change     kicad_mcp.design_change/1
    reports/<board>.*.json   the last ERC / DRC report of verify or design_review (#872)
```

**Why one entry per file.** The alternative was one index file with an atomic
per-entry update, which needs a lock. A lock works between processes on one machine; it
does nothing for two agents on two git branches, where the merge would conflict in the
one file both touched. With one file per entry, two tools that update two records never
write the same file, and there is no lock to leave behind. Each file is written to a
temporary name of its own and renamed into place, so a reader sees the old entry or
the new one. Two writers of the *same* record leave the last one's entry, whole.
`test_two_writers_racing_*` runs both cases with two processes and a reader.

Nothing existing moved or changed format. The records stay where their tools put them.

## An entry

```json
{
 "schema": "kicad_mcp.design_record/1",
 "record": "drc",
 "kind": "result",
 "path": "demo.kicad_mcp.records/reports/demo.drc.json",
 "hash_of": "bytes",
 "sha256": "ca6b…",
 "written_by": "verify",
 "recorded_at": "2026-12-22T01:10:38+00:00",
 "outcome": {"errors": 0, "violations": 0, "unconnected": 0, "parity": 0},
 "computed_from": {"design": {"files": [{"path": "demo.kicad_pcb", "sha256": "8a36…"}]}}
}
```

| field | meaning |
|---|---|
| `record` | the file's stem. A known name (below), that name and what sets the file apart (`lock.<sheet>`, `schematic.<sheet>`, `custom_rules.<board>` for the rules beside a routed copy, `requirements_trace.<trace>` for a second trace), or a new one |
| `kind` | `intent` or `result` |
| `path` | relative to the project directory when under it, else absolute. `null`: in no file |
| `hash_of` | `bytes`; `canonical_json` (sorted keys: a spec given inline and the same spec in a file hash alike); `grading_settings` (the part of a `.kicad_pro` that ERC and DRC read, because KiCad rewrites the rest on open); `fab_profile` (the catalog's data for `value`) |
| `sha256` | what the writing tool wrote or used. `null` for a build result that was kept in no file |
| `written_by`, `recorded_at` | the tool that first recorded this content, and when. An intent entry that would say the same again is not rewritten |
| `value` | `fab_profile` only: the resolved profile key |
| `outcome` | results only: a few counts, copied from the result |
| `computed_from` | results only. `records`: `{record: sha256}` it used (`null` = did not exist). `design`: the same block as a trace check's `evidence.design_inputs` |

| record | file | kind | kept by |
|---|---|---|---|
| `spec` | none unless `record_design_change` names one | intent | `build_project`, `synthesize_design` |
| `constraints` | `<project>.constraints.json` | intent | `plan_isolation_layout` |
| `requirements_trace` | `<project>.trace.json`, or where the trace is | intent | `trace_requirements`, `record_trace_check`, `synthesize_design` |
| `schematic`, `schematic.<sheet>` | `<sheet>.kicad_sch` | intent | `build_project`, `synthesize_design`; `add_part`, `remove_part`, `connect_pins`, `rename_net`, `move_symbol`, `rotate_symbol`, `mirror_symbol`, `refine_region`; `route_diff_pairs` when it swaps a pair on the sheet |
| `project_rules` | `<project>.kicad_pro` | intent | `build_project`, `synthesize_design`, `ensure_project_file`, `apply_layout_rules_tool`, `generate_antenna_keepout`, `build_pcb`, `place_board` |
| `custom_rules` | `<project>.kicad_dru` | intent | as `project_rules`, except `apply_layout_rules_tool`; the entry goes when a build removes the file (#798) |
| `fab_profile` | the catalog | intent | `build_project`, `synthesize_design` |
| `lock`, `lock.<sheet>` | `<sheet>.kicad_mcp.lock.json` | intent | `build_project`, `synthesize_design` |
| `part_selection.<slot>` (#597) | `<project>.part_selection.<slot>.json` | intent | `record_part_selection` |
| `build` | `<project>.build_result.json`, with `max_rows > 0` only | result | `build_project`, `synthesize_design` |
| `erc`, `drc` | `<project>.kicad_mcp.records/reports/<board>.erc.json`, `….drc.json`; beside the board from a routing step or `synthesize_design` | result | `verify`, `design_review`, and any routing step or `synthesize_design` that wrote one |
| `placement_plan` | `<project>.placement.json` | result | `plan_placement`, `check_placement_plan` |
| `route` | the board the last routing step wrote | result | the routing steps, below |
| `design_review` | none | result | `design_review` |
| `antenna_verdict` | `<board>.antenna_verdict.json` | result | `openems_antenna_gate` |
| `fab_package` | the bundle's `manifest.json` | result | `export_fab_package` |
| `pin_map.<format>` (#710) | the exported table or header; none for `zephyr` and `linux_dts` | result | `export_pin_map` with `out_dir` |

**The schematic is recorded by every build**, not only once a tool has edited it. The build
is what writes a sheet most often; without its entry, an edit by hand would show only
through an ERC that somebody had recorded. So a sheet saved in KiCad is `modified` until a
rebuild, an edit tool, or `record_design_change(records=["schematic"])`.

**`route`** has one entry, for the last of `autoroute`, `route_with_intent`, `patch_route`,
`cooperative_route`, `route_diff_pairs`, `route_length_matched`, `route_planes`,
`repair_planes`, `stitch_planes`, `route_through_waypoints`, `route_feedback`, `fanout`,
`delete_tracks` and `strip_tracks_and_vias`. Its hash is the board's, so a board edited
after its route was graded is `modified`. `computed_from.design` is the board the step
read. When that board is the one the step before left, it also keeps what that step began
with, so a chain still goes stale when the placed board changes. `errors` and
`unconnected` are the tool's own, `null` when it graded nothing. A board whose name does
not lead back to the project (`autoroute` to a custom `out_pcb`, `<stem>.stitched`) gets
the origin record `autoroute` writes, and only where there is an index.

**`pin_map.<format>`** has one entry per format, so exporting the header again does not
hide an old board skeleton. `computed_from.design` is the sheets and the `pin_data` files,
without the rules in the `.kicad_pro`: a changed ERC severity moves no pin. Any other edit
of a sheet makes it stale, a moved symbol too. A `zephyr` or `linux_dts` export has no
`path`, because firmware goes on to edit it; `outcome.files` lists what was written. An
export that was only returned (no `out_dir`) is not recorded, and neither is
`check_pinmux`. A Zephyr checkout read through `zephyr_base` is not hashed.

**`design_review`** keeps the verdict and the waivers in `outcome`. A review that relied on a
waiver, of a row (`waived`) or of a connector pin (`waived_items`), reads `pass_with_waivers` (#829); an entry written before that word existed reads `pass`
with a `waived` list beside it. `outcome.waived_checks` (`{"erc" | "drc": [{check, severity, by,
reason}]}`, with `rule_hash` for a custom rule) is the one field here that tools read back (#967):
the weakened checks a named person accepted, which `verify`, `export_fab_package` and every later
review honour (`core/check_waivers.py`). A review keeps those already there; giving it one starts
the index of a project that has none. The `erc`, `drc` and `fab_package` entries repeat the ones their run relied on. The checker compares hashes and grades no verdict, so its `ok`
says nothing about either word.

`verify` and `design_review` write their reports to `reports/` in the records folder, never
beside the design (#872, `core/report_folder.py`): a report already lying there may be somebody
else's. Without an index they go to a cache folder. A `design_review` that overwrites a report
`verify` indexed indexes it again, with itself as the writer, and so does a routing step that
overwrites an indexed one beside its board. `parity` is then `null` if the tool did not run that
check. A report older than a file it graded is left as drift.

The index does not hold a copy of the spec. `build_project` takes it inline and keeps no
file; the entry then has its hash and no path, and the checker calls it
`not_on_disk`. An agent that keeps its spec in a file names it once with
`record_files={"spec": …}`, and later builds keep that pointer.

## A change

```json
{
 "schema": "kicad_mcp.design_change/1",
 "id": "20261222T011037777596Z-9a492ce26e7ceb79",
 "at": "2026-12-22T01:10:37+00:00",
 "tool": "record_design_change",
 "request": "Swap the regulator for a 1 A part",
 "records": [{"record": "spec", "path": null, "before": "5417…", "after": "c02e…"}],
 "covers": ["20261222T010911204518Z-51b0c2d87f6a4e90"],
 "checks": [{"record": "drc", "sha256": "ca6b…", "outcome": {"errors": 0}, "current": true}]
}
```

- A wired tool appends a change with `request: null` when an intent record is no longer
  what the index said. `before` is the index's hash; `on_disk_before` is added when the
  file already differed from the index, that is, somebody edited it unannounced.
- `record_design_change` appends one with the request in words. `covers` names the tool
  changes it explains, so the two are linked without editing either. It also re-indexes
  the records the caller names.
- `checks` is copied from the index, with `current` computed then. A caller cannot assert
  that a check passed, as in `record_trace_check`.
- The id is the UTC time and 8 random bytes: a listing is in time order, and a merge of
  two branches is the union of two directories.

## The checker

`check_design_records` reads and writes nothing.

- **Drift**: `modified`, `missing`, or `not_indexed` (a conventional intent file with no
  entry).
- **Stale**: a result whose `computed_from.records` differ from now, or whose design
  does. The second is `traceability.design_inputs.design_problems`, the rule of #256:
  sub-sheets, `.kicad_dru` and the grading part of `.kicad_pro` count, and a rule file
  that appears later is `added`.
- **`no_result`**: `build` / `erc` / `drc` never recorded. `ok` says nothing about them.
  The other results are not asked for: not every project has an antenna or is routed yet.
- **`problems`**: a file in the index that cannot be read. The others are still checked.
- **`part_selections`** (#598), only when a selection is recorded: the MCP tool also runs
  `check_part_selections`, which reads the schematic with kicad-cli and says whether the
  design still uses each chosen part. `ok` is false when one was changed, is missing,
  carries no part number, or could not be checked. The library's `design_records.check`
  does not do this: the packages it is in may not import the sourcing code.

A project with no index is `ok: false, indexed: false`. `verify` starts no index: it is
often run on boards this server did not build, and its result there is unchanged. The same
holds for every tool in `design_record_writers`, with one exception: `plan_isolation_layout`
and a trace that names its project may start one when the project has no `.kicad_pro` yet,
because they come before the first build and their file would be `not_indexed` after it.
`build_project`, `synthesize_design`, `record_part_selection` and `record_design_change`
start one. On a board this server did not build, the check then lists its schematic and
rule files as `not_indexed` until somebody names them. A routed board with no index of its own uses the
index of the project its schematic belongs to.

## Writers not wired

What these write shows as drift or as a stale result, never as agreement, and
`record_design_change(records=[…])` clears an intent record.

| what | why it has no entry |
|---|---|
| the placed board (`build_pcb`, `place_board`, `sync_board_to_schematic`, the IPC tools) | the board has no record of its own; an edit shows through the `drc`, `route`, `design_review` and `fab_package` it makes stale |
| a finishing step on a routed board (`add_copper_thieving`, `generate_rf_fence`, `generate_antenna_keepout`, coupons, panels) | in place, `route` is `modified`, which is true: the router did not grade that board. A copy is not indexed |
| `verify`'s bring-up and legibility blocks | in no file; `design_review` records its verdict over both |
| edits by hand, and builds through the Python library | nothing at this boundary sees them |

The build status file that #498's follow-up adds beside the project is a separate
record. It is not part of the index; a later change can point an entry at it.

## To wire another tool

Under `@mcp.tool()`, add `@design_record_writers.keeps(start)`:

```python
def _constraints(call: dict, tool: str):           # before the tool runs
    project = _open(dr.project_of(call["out_path"]))
    if project is None:                            # no index: record nothing
        return None

    def entries(result: dict) -> list[dict]:       # after it
        return [dr.entry(project, "constraints", path=result["path"], written_by=tool)]
    return _into(project, tool, entries)
```

`keeps` makes sure that a failure here does not fail the tool, and that a recorded tool
called by another records nothing. Add a new record to `KNOWN`. For a result, pass
`computed_from`, with the design hashed by `_design` in `start`, *before* the tool reads
it.

## Limits

- `before` is what one writer saw. Two builds of one project at the same time can both
  name the same `before`; each change is still true of what its tool did.
- The index says a record changed, not whether two records contradict each other (a
  90 ohm pair in the trace and 100 ohm in the spec).
- The board has no entry of its own: see "Writers not wired".
- `route` and `fab_package` are the last ones. A second variant's package replaces the
  first's entry; both bundles keep their own manifests.
- `fab_package` hashes the manifest, not each gerber. The manifest has their hashes, and
  `report_requirements_trace` checks them when it is recorded as evidence.
