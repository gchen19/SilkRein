# The design-record index (#471)

What a project's records of intent and result are, where each lives, and whether they
still agree. The owner's decision of 2026-12-22 on #471 sets the shape: an index that
points, not one file everybody rewrites; one append-only file per change; a checker.

Code: `silkroute.analysis.design_records` (the store and the checker),
`silkroute.server.design_record_hooks` (the wired tools),
`silkroute.server.tools.design_records` (`check_design_records`,
`record_design_change`). Tests: `kicad_mcp/tests/test_design_records_471.py`.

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
 "path": "demo.drc.json",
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
| `record` | the file's stem. A known name (below), `lock.<sheet>` for a sub-sheet's lock, or a new one |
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
| `spec` | none unless `record_design_change` names one | intent | `build_project` |
| `constraints` | `<project>.constraints.json` | intent | not wired |
| `requirements_trace` | `<project>.trace.json` | intent | not wired |
| `project_rules` | `<project>.kicad_pro` | intent | `build_project` |
| `custom_rules` | `<project>.kicad_dru` | intent | `build_project`, when it writes one |
| `fab_profile` | the catalog | intent | `build_project` |
| `lock`, `lock.<sheet>` | `<sheet>.kicad_mcp.lock.json` | intent | `build_project` |
| `part_selection.<slot>` (#597) | `<project>.part_selection.<slot>.json` | intent | `record_part_selection` |
| `build` | `<project>.build_result.json`, with `max_rows > 0` only | result | `build_project` |
| `erc`, `drc` | `<board>.erc.json`, `<board>.drc.json` | result | `verify` |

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
- **`problems`**: a file in the index that cannot be read. The others are still checked.
- **`part_selections`** (#598), only when a selection is recorded: the MCP tool also runs
  `check_part_selections`, which reads the schematic with kicad-cli and says whether the
  design still uses each chosen part. `ok` is false when one was changed, is missing,
  carries no part number, or could not be checked. The library's `design_records.check`
  does not do this: the packages it is in may not import the sourcing code.

A project with no index is `ok: false, indexed: false`. `verify` starts no index: it is
often run on boards this server did not build, and its result there is unchanged.
`build_project`, `record_part_selection` and `record_design_change` do. On a board this
server did not build, the check then lists its rule files as `not_indexed` until somebody
names them. A routed board with no index of its own uses the index of the project its
schematic belongs to.

## Writers not wired

Until a writer is wired, what it writes shows as drift (`modified` / `not_indexed`), and
`record_design_change(records=[…])` clears it. That is the safe direction: an unwired
tool is reported, never hidden.

| record | tools |
|---|---|
| `requirements_trace` | `trace_requirements`, `record_trace_check`, `synthesize_design` |
| `constraints` | `plan_isolation_layout` (`constraints_out`), and every hand edit |
| `project_rules` | `ensure_project_file`, `apply_layout_rules_tool` |
| `custom_rules` | `ensure_project_file`, `generate_antenna_keepout` (`write_dru`) |
| `erc`, `drc` | `design_review`, `synthesize_design`, and routing steps that run DRC with the default report path: they overwrite the report files `verify` indexed |

Results with no entry at all yet: `autoroute`, `design_review`, `export_fab_package`
(its `manifest.json`), `build_pcb` / `place_board`, a `plan_placement` plan, the antenna
gate's verdict, and `verify`'s own bring-up and legibility blocks, which are in no file.
Building through the Python library instead of the MCP tool indexes nothing.

The build status file that #498's follow-up adds beside the project is a separate
record. It is not part of the index; a later change can point an entry at it.

## To wire another tool

```python
project = design_records.project_of(path)
before = design_records.snapshot(project)          # before the tool writes
...
design_records.record_run(project, [
    design_records.entry(project, "constraints", path=out, written_by="plan_isolation_layout"),
], before, "plan_isolation_layout")
```

Add a new conventional record to `KNOWN`. For a result, pass `computed_from`, with the
design hashed by `design_inputs.collect` *before* the check runs. An index failure must
not fail the tool: see `design_record_hooks`.

## Limits

- `before` is what one writer saw. Two builds of one project at the same time can both
  name the same `before`; each change is still true of what its tool did.
- The index says a record changed, not whether two records contradict each other (a
  90 ohm pair in the trace and 100 ohm in the spec).
- The board and schematic have no entry of their own. An edit to either is seen through
  the ERC / DRC results it makes stale, so not before the first `verify`.
