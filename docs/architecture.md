# How SilkRein works — an architecture review

*Snapshot of `main` at 2026-12-16 (release 0.1.0, 258 MCP tools, 11 packages,
~1,040 Python modules, ~384k lines in `packages/`). This doc says how each package
works and how they fit together. For what each package **owns**, see
[`packages/README.md`](../packages/README.md) and each package's own README; for
the roadmap, see [`PHASES.md`](../PHASES.md); for known quirks,
[`LIMITATIONS.md`](../LIMITATIONS.md). Each package section ends with
**weak spots**: evidence-based candidates for the next fixes. A summary of them
is in [Where to fix next](#where-to-fix-next).*

Paths below are relative to each package's `src/silkrein/<name>/` unless they
start with `packages/`. A `path:function` reference names where the code is.

---

## 1. The big picture

### The layers

```
L4  silkrein            MCP server: 258 tools, structured errors, path policy, profiles
      │
L3  silkrein-authoring  build_project and its stages, design synthesis, review
      │
L2  schematic   layout   em   firmware   fab
      │           │        │      │        │
L1  parts      analysis     route
      │           │           │
L0  silkrein-core       S-expr I/O, kicad-cli, DRC, IPC, spec model, stackups
```

| Package | Modules | Lines | What it does, in a phrase |
|---|---:|---:|---|
| `silkrein-schematic` | 346 | 124k | lays a circuit out as a legible `.kicad_sch` (sch_gd) and edits existing sheets |
| `silkrein-layout` | 122 | 49k | emits and places the `.kicad_pcb` |
| `silkrein-parts` | 134 | 46k | gets a real part: footprint, symbol, 3D, datasheet, supply |
| `silkrein-analysis` | 72 | 29k | checks a design without changing it: PDN, ERC trees, SI, SPICE, rules |
| `silkrein-authoring` | 81 | 28k | `build_project` and design synthesis |
| `silkrein-core` | 92 | 27k | KiCad file I/O, kicad-cli, DRC, the spec model |
| `silkrein-em` | 53 | 27k | openEMS FDTD and antenna synthesis |
| `silkrein-route` | 58 | 22k | the routers and the `engine=` choice |
| `silkrein-fab` | 26 | 14k | the fab package, panels, quotes |
| `silkrein` (server) | 35 | 13k | the MCP surface |
| `silkrein-firmware` | 22 | 5k | pin maps, pinmux, Zephyr |

The schematic engine alone is about 30 % of the code. The layer rule is enforced
by `.github/layer_ratchet.py`, and today the report shows **0 crossing edges out
of 5,475 package-internal import edges** — the split (epic SR-3084) is done. The
size ratchet (`.github/size_ratchet.py --report`) lists **one** module over
1,500 lines (`packages/silkrein-em/src/silkrein/em/openems/server.py`, 1,579)
and **no** function over 400 lines.

### Three design stances that shape everything

1. **Files are the API.** KiCad 10 has no schematic IPC and no netlist import, so
   schematics, boards and projects are emitted as S-expressions directly
   (`silkrein.core.sexpr`). `kicad-cli` is the oracle (ERC, DRC, netlist,
   render, export); IPC (kipy) is used only to mutate a board open in the PCB
   Editor.
2. **Every mutation ships its verification delta.** Schematic work returns ERC
   (plus the netlist partition); board work returns DRC before/after; routers
   are judged by KiCad's own DRC after a zone refill, never by their own
   summary.
3. **Refuse rather than ship wrong.** Gates refuse a build for a short or open
   net (`strict_net_merge`), a detached board (`detached_board`, SR-2410), an
   unreachable engine, an isolation violation (`strict_isolation`); reports
   carry `checked:`/`unchecked`/`undetermined` so "nothing scanned" is never read
   as "nothing found".

### One request, end to end

The main flow an agent drives — spec → verified, routed, fab-ready board — passes
through every package:

```
MCP client
  │  build_project(spec, out_dir, ...)                  silkrein.server.tools.authoring
  ▼
silkrein.server.mcp_app  ── path policy (KICAD_MCP_WORKSPACE_ROOT), thread offload,
  │                          structured errors, call log, result sizing
  ▼
silkrein.authoring.authoring.project_builder:build_project
  │ 1 options    _BuildOptions (≈85 keywords), engine + strict defaults      [authoring]
  │ 2 expand     multi-unit ICs to per-unit form (multi_unit_gate)           [authoring]
  │ 3 parse      dict → CircuitSpec, isolation topology gate                  [core spec model, parts spec_parse]
  │ 4 recipes    compile layout recipes (datasheet layout rules)              [layout recipes]
  │ 5 rules      project rules: stackup decision, net classes, .kicad_dru     [core, layout, analysis]
  │ 6 sheets     plan sheets / auto-split into a hierarchy                    [schematic subsystem inference]
  │ 7 outline    refuse early if the outline cannot fit the parts (SR-3447)   [layout]
  │ 8 schematic  sch_gd: gate → motifs → place → levers → wires → labels      [schematic]
  │              + lock file (hand edits) + reuse cache + netlist_partition   [schematic, core netlist]
  │ 9 board      emit .kicad_pcb, place (floorplan, or the cascade, #162),    [layout]
  │              pours / stitching / recipes stamped
  │10 verdicts   lethal scans, isolation verdict, antenna verdict             [authoring, analysis, em]
  ▼
result: files + warnings + netlist_partition + placement + stackup record
  │
  │  verify / run_drc / render_schematic (look at it)    core cli + rendering
  │  autoroute(pcb, engine="best")                       route: arms → DRC after refill → pick
  │  export_fab_package(project, out_dir)                fab: gerbers, drill, PnP, BOM, PDFs, STEP, manifest
  │  quote_board / estimate_pcba_cost                    fab.quoting
  ▼
fab-ready bundle with per-file SHA-256
```

Side loops hang off this spine: the IPC mutation loop (core `ipc`, snapshot →
commit → snapshot → DRC delta), the query surface (core `queries`), schematic
edits on a hand-drawn sheet (schematic `schematic_*`), design synthesis in front
of `build_project` (authoring), checks over any project (analysis, firmware), and
the EM loop (em).

### The legacy shell

`kicad_mcp/kicad_mcp/` now holds only one-line aliases from every old module path
to its moved module (being retired, #638), real re-exporting packages for the old
package paths (so a monkeypatch through either name reaches the same object, via
`_mirror_package`), and `ci_solver_job` (run as a script by file path). Its
`__init__` prepends `packages/*/src` to `sys.path`, which is how the
`pip install -e kicad_mcp` route (CI's) finds the packages: that distribution
does **not** declare the `silkrein-*` packages as dependencies. The packages do
not need it: each declares its own dependencies, and the `silkrein` bundle defines the
`silkrein` command (`silkrein.server.command:main`: the MCP server with no argument, one
tool with a tool's name, [`command_line.md`](command_line.md)). This distribution still defines
`silkrein` and the old `kicad-mcp` through `kicad_mcp.command:main`, for that route.

---

## 2. Core and route (L0, L1)


Notation: `core/x.py` = `packages/silkrein-core/src/silkrein/core/x.py`;
`ar/x.py` = `packages/silkrein-route/src/silkrein/route/autorouter/x.py`;
`server/...` = `packages/silkrein/src/silkrein/server/...`.
**[V]** = verified in code or by running a script. **[I]** = my inference.

Snapshot (2026-12-16): core has 101 `.py` files and route has 57 (48,818 lines across both).
`python3 .github/layer_ratchet.py --report` gives **0 crossings** repo-wide [V].
`python3 .github/size_ratchet.py --report` gives **no offender in core or route**. Its only
offender is `em/openems/server.py`, at 1,579 lines [V].

---

### 2.1 silkrein-core (L0)

#### Purpose
Core is the bottom layer every other package uses. It does four jobs:
- reads and writes KiCad S-expressions;
- wraps `kicad-cli` (ERC, DRC, refill, exports, netlist, render);
- defines a DRC contract that grades a board under *its own* rules, and refuses when it
  cannot find them;
- holds the data model (`CircuitSpec`/`PartSpec`/`NetSpec` and `BoardSpec`, fab profiles,
  the published fab stackup catalog), plus closed-form line/impedance math and board
  parsing.

Core also holds the live-KiCad IPC mutation harness (kipy) and its read-only query
surface. It decides nothing about a design.

#### Entry points actually used (import counts across `packages/*/src`) [V]
| Used as | Where | Notes |
|---|---|---|
| `from silkrein.core import sexpr` (117 imports) | `core/sexpr.py: loads, load, find_all, first, value_of, quote, escape, insert_before_final_paren` | the most-imported symbol in the repo |
| `KiCadCli` (74 modules) | `core/cli.py:KiCadCli` (`drc`, `erc`, `refill_zones`, `export_*`, `export_netlist`), `LazyKiCadCli` | 18 route modules import it |
| spec model (55) | `core/authoring/pcb/spec_model.py: CircuitSpec(547), PartSpec(22), NetSpec(378), PlacementPrefs, ProjectMetadata` | |
| board parsing (46) | `core/analysis/pdn_parse.py: _parse_pcb, _net_tables, _loads_board_text, _net_ref_tokens, _iter_pads, pad_rect_of, NetsNotReadable` | **private `_` names imported by other packages**, see 1.6 |
| board spec (39 / 11 / 4) | `core/authoring/board_spec.py` (façade), `board_spec_fabs.get_fab_profile`, `board_spec_rules.resolve_design_rules/stackup_provenance` | |
| DRC (31) | `core/drc.py: run_drc, require_design_rules, stage_design_rules, carry_project, DetachedBoardError, DRC_COULD_NOT_RUN` | server `tools/routing.py:1034` calls `require_design_rules` before every autoroute |
| `unrun_check` (31) | `core/unrun_check.py: unrun, mark, TOOL_FAILURES` | tells a check that "could not run" apart from a check that is defective (SR-3328) |
| refill + DRC | `core/zone_fill_transplant.py: refill_and_drc, refill_keeping_fills` | the router's verdict path (6 importers) |
| IPC | `core/ipc.py` (only `server/mcp_app.py` imports it), `core/queries.py` | |
| netlist partition (11) | `core/authoring/netlist_partition.py:check_netlist_partition` | `build_project`'s short/open check |
| project writer (8) | `core/authoring/project_writer.py:build_pro` | writes the `.kicad_pro` with the `rule_severities` overrides |

#### How it works end to end

**S-expr parse and emit** (`core/sexpr.py`, 254 lines) [V]
- `loads()` is a regex-tokenizer fast path. Its output is byte-identical to
  `sexpdata.loads`, and it falls back to `sexpdata` on any unexpected shape.
- Symbols are interned, and an atom is classified int → float → Symbol.
- There is **no generic tree→text emitter**. Emission is `quote`/`escape` plus
  `insert_before_final_paren(text, blocks)`. Writers above core build their S-expr
  strings by hand, and many readers bypass the tree with regex: `zone_fill_transplant`,
  `drc_anchor_canon._net_table`, and the routers.

**kicad-cli wrapper** (`core/cli.py`, 926 lines) [V]
- `find_kicad_cli()` does install discovery (with `kicad_install.py`).
- `KiCadCli._run` runs each call under `_cli_timeout_s()`: 600 s by default,
  `KICAD_MCP_CLI_TIMEOUT_S` overrides it, and `TimeoutExpired` bytes are decoded.
- Results come back as `CliResult` (returncode/stdout/stderr/report, plus `design_rules`,
  `legacy_npth`, `parity_skipped`).
- Every DRC call adds `DRC_COMPLETENESS_ARGS = ("--all-track-errors",)` (SR-3436).

**DRC pipeline** (`core/drc.py`, 646 lines) [V]
1. `KiCadCli.drc()` is a thin delegate to `drc.run_drc()`. `_drc_raw` is private and
   must only be called from `run_drc`.
2. `run_drc` turns `--schematic-parity` off when the sibling schematic is a KiCad 5
   `.sch`. Reason: kicad-cli 10 segfaults on it (SR-2296).
3. `board_design_rules(pcb, rules_from=...)` is a context manager:
   - it stages any missing same-stem `.kicad_pro`/`.kicad_dru` from `rules_from`, and
     removes them again on exit;
   - if kicad-cli would still fall back to its built-in rules, `_no_rules()` **raises
     `DetachedBoardError`** (SR-2410);
   - `allow_builtin_rules=True` downgrades that to a `BuiltinDesignRulesWarning`.
4. `require_design_rules()` is the router's stricter variant: what it stages stays
   beside the board. `detached_board_result()` is the dict form that tools return.
5. Post checks: `_legacy_npth_check` (via `npth_layers`, a legacy `F&B.Cu` NPTH
   rewritten on a copy, SR-2727) and `_declared_short_check`.

**Refill** [V]
- `run_refill_zones` runs `_refill_zones_raw`, which is `drc --refill-zones
  --save-board`, the only headless refill KiCad 10 has.
- `zone_fill_transplant.refill_and_drc()` does three steps:
  1. it refills, keeping the baseline's fill on every pour the route did not touch
     (`transplant_unchanged_fills`, SR-2718; KiCad's filler is not reproducible,
     SR-2698);
  2. it runs DRC;
  3. if that DRC flags a kept fill (`kept_fill_violations`), it refills everything with
     KiCad's fill and runs DRC again.

**Canonicalisation** [V]
- `drc_anchor_canon.canonicalize` rewrites `unconnected_items` endpoints to
  deterministic cluster-nearest anchors (SR-2692). It changes only the anchors, never
  the count, nets or clusters.
- It is applied through `drc_canon_shim`: a fake `kicad-cli` that `shim_env()` puts
  first on KRT's `PATH`. KRT's plane-finalize oracle then stops forking on KiCad's
  run-to-run anchor noise. `SILKREIN_DRC_ANCHOR_CANON=0` disables it.
- **Our own `run_drc` reports are not canonicalised.** Only KRT's subprocess sees the
  shim. [V: `drc_canon_shim` is imported only by `ar/routability_backend.py`]

**IPC mutation harness** (`core/ipc.py`, 1,109 lines) [V]
- `_run_with_drc(board, cli, label, apply_fn, run_drc, batched)` at `:389` runs the
  unbatched path in this order:
  1. `_snapshot_and_drc` writes `board.get_as_string()` to a temp `.kicad_pcb` and runs
     `cli.drc(..., rules_from=<the open project>)`, with an in-memory zone refill when
     the board has a filled zone (#248);
  2. `board.begin_commit()`, then `apply_fn(commit)`, then `push_commit`
     (`drop_commit` if anything raises);
  3. it snapshots and runs DRC again;
  4. `_drc_delta` diffs the two snapshots.
- Batched calls (`batched=True`) append to the module-global `_active_batch` under
  `_BATCH_LOCK`. `begin_batch` (`:462`), `end_batch` (`:505`) and `rollback_batch`
  manage the batch.
- `_drc_delta` matches violations by type, severity and item uuids
  (`core/drc_delta.py`, shared with `copper_thieving`). One that only changed position
  or measured value is listed under `moved`, not `added` + `removed` (#248).
- The user's saved file is never written.

**Spec model** [V]
- `pcb/spec_model.py` defines the dataclasses `CircuitSpec`, `PartSpec`, `NetSpec`,
  `PlacementPrefs`, `Annotation`, `ProjectMetadata`. They were moved verbatim out of
  `pcb_writer` (SR-604).
- `CircuitSpec.board` is a `BoardSpec`. The board-spec code is split:
  - `board_spec_model.py`: `BoardSpec`, `StackupLayer`, `DesignRules`, `Keepout`,
    `MountingHole`, `Fiducial`;
  - `_parse`: `parse_board_spec`, 143 lines;
  - `_validate`: `validate_against_fab`, 180 lines;
  - `_rules`: `resolve_design_rules`, `stackup_provenance`;
  - `_profiles` and `_fabs`: `FabProfile`, `get_fab_profile`, `list_fab_profiles`. The
    figures come from `fab_data/*.toml` (`fab_profile_data`, `fab_data_fields`), user
    files from `$SILKREIN_FAB_PROFILES` (`fab_user_profiles`), and `fab_capabilities`
    keeps published and design values apart (`docs/fab_profiles.md`);
  - `_stackup`: generated 2/4/6/N-layer stackups, `assign_planes`;
  - `_impedance`: `solve_impedance_stackup`, 212 lines, the largest function in core;
  - `_density`, `_mask`, `_stackup_check`.
- `board_spec.py` (169 lines) is the façade.

**Stackup catalog** [V]
- `authoring/fab_stackup_catalog.py` loads `core/analysis/data/fab_stackups.json`, which
  is shipped as `package-data` in `pyproject.toml`.
- `check_catalog` validates its schema. Each entry carries a source URL and date;
  values the fab does not publish sit under `assumed` and are reported by
  `assumed_fields()`.
- `CatalogStackup.to_layers()` merges plies by series ε.
- `fab_stackup_select.py` picks an entry. Line math sits in `analysis/tline.py`
  (1,343), `line_models.py` (1,202), `single_ended_line.py`, `board_stackup.py`,
  `impedance_width.py` and `diff_pair_impedance.py`.

#### Key data structures
- `CliResult` (`cli.py:209`). Its `report` is the parsed DRC JSON:
  `violations[]` / `unconnected_items[]`, each with `severity` and `items[]`.
- `DesignRules` (`drc.py:111`): pcb, project, dru, staged, `rules_in_board`, `builtin`.
- `DetachedBoardError`.
- The spec dataclasses above, plus `FabProfile`, `CatalogStackup`, `StackupLayer`.
- `pdn_parse._parse_pcb()` returns a dict of `_Track` / `_Via` / `_Pad` / `_Zone` /
  `_KeepoutArea`. This is the de facto board model, with underscore names.
- `drc_anchor_canon.Item`.
- `_BatchState` (`ipc.py:32`).
- Interfaces that core provides for higher layers:
  - `escape_plan` (`planner`, `in_cap_box`, `BoardUnreadable`): layout registers its
    BGA planner here and route reads it;
  - `netclass_floors`.

#### Interfaces
- Core imports no `silkrein.*` package and no `kicad_mcp.*` [V].
- `kicad_mcp/kicad_mcp/<path>.py` are one-line aliases back into core. 928 files remain
  under `kicad_mcp/kicad_mcp/`. The only one over 63 lines is `ci_solver_job.py` (167),
  which is the deliberate hold-out [V].
- Third-party imports: `sexpdata` (top level of `sexpr.py`), `numpy` (8+ modules), and
  `kipy` (lazy, in `ipc._import_kipy`).

#### Weak spots / candidate fixes (core)
1. **`silkrein-core` declares `dependencies = []`** [V]
   (`packages/silkrein-core/pyproject.toml`).
   - `sexpr.py` imports `sexpdata` at module level, and `numpy` is imported by
     `copper_raster`, `drc_anchor_canon`, `zone_fill_transplant`, `line_models` and
     others. Route likewise declares only `silkrein-core`, yet imports `numpy`
     (`ar/fanout_repair.py:50`).
   - Every third-party dependency lives only in `kicad_mcp/pyproject.toml`. No
     `silkrein-*` package declares one [V, all 11 checked].
   - [I] A standalone `pip install silkrein-core` cannot `import silkrein.core.sexpr`.
     This blocks the "packages install separately" goal of SR-3084.
2. **The private board parser is a public API in practice** [V].
   - Other packages import `_net_tables` (12×), `_loads_board_text` (9×),
     `_net_ref_tokens` (6×), `_net_name_of`, `_parse_pcb`, `_quote_net`, `_num` and
     `_extract_net_id` from `core/analysis/pdn_parse.py` (795 lines).
   - It is the board model, but it lives under "PDN" with underscore names, and several
     modules re-derive net tables by regex instead.
   - Candidate: promote it to a named public `board_model` module and deprecate the `_`
     imports.
3. **The IPC `drc_delta` was noisy** — fixed in #248: both snapshots are graded after a
   refill, a violation is identified by its items' uuids, and an open that kicad-cli
   redraws between other endpoints of its net is `moved`. The router path still
   canonicalises nothing.
4. **Two shapes of DRC delta exist.**
   - `ipc._drc_delta` gives added/removed/moved lists.
   - `ar/route_verdict.simple_drc_delta` gives counts only. Its docstring says it
     "matches the shape used in ipc.move_footprint", but it does not: it has no
     added/removed [V].
   - Candidate: one delta in core, used by both.
5. **IPC limits still open per `LIMITATIONS.md`:**
   - the batch state is process-global;
   - `add_via` needs a seed via;
   - nothing retries on "KiCad is busy";
   - there is no per-op DRC within a batch.
6. **Stale docstrings.** 82 `kicad_mcp.<module>` references in 41 core and route files
   [V]. Examples:
   - `drc.py` points at `kicad_mcp.project_file.ensure_project_file`;
   - `cli.py:448` points at "see :mod:`kicad_mcp.drc`";
   - `queries.py` points at `kicad_mcp.ipc`.

   They are harmless until the alias removal (#638), at which point they become wrong.
7. **`_no_rules(strict=...)` is dead.** Its docstring says that since SR-2410 every path
   refuses, so `strict` changes nothing [V `drc.py:329`].
8. **The README was stale** *(fixed alongside this review)*. `packages/silkrein-core/README.md` said the package is
   "Being filled now… core's remaining modules are still in `kicad_mcp/kicad_mcp/`" and
   "Paths are today's, below `kicad_mcp/kicad_mcp/`". In fact every core module has
   moved; only `ci_solver_job` is held back [V].
9. **Size.** No ratchet offenders. The closest are `analysis/tline.py` (1,343) and
   `line_models.py` (1,202). The biggest functions are `solve_impedance_stackup` (212)
   and `validate_against_fab` (180). There is no TODO/FIXME/XXX/HACK in core [V].
10. **Broad exception catches.** 45 `except Exception` in core [V]. `unrun_check`
   (SR-3328) exists to classify them. [I] Auditing which sites still bypass `unrun` is
   a cheap win.

---

### 2.2 silkrein-route (L1)

#### Purpose
Route takes a placed `.kicad_pcb` and returns a routed board, plus a verdict that is
always KiCad's own DRC, run in place after a refill.

It wraps several routers behind one result contract:
- Freerouting (DSN/SES via a JVM);
- KiCadRoutingTools (KRT, a git submodule run as a subprocess);
- external CLI routers (Trouting, GridLess, Topola, and any declared in
  `$SILKREIN_ROUTERS`).

It composes them in four ways: the cooperative FR→KRT finish, two-stage hybrids, `best`
(every arm, then pick one), and fanout pre-passes. It also does diff-pair /
length-match / plane routing through KRT.

#### Entry points actually used [V]
- **MCP tool `autoroute`** is `server/tools/routing.py:743`, 393 lines, the biggest
  function in the server tools. It does the following:
  1. `core.drc.require_design_rules` (a `detached_board` refusal);
  2. optionally `ar/fanout_stage.route_fanned`;
  3. builds the `_fr_route` closure over `ar/orchestrator.autoroute`, with impedance,
     isolation and keep-out rules read from the project through
     `ar/board_constraints.read_board_constraints` (core's `board_route_rules`
     plus `ar/isolation_dsn.isolation_rules_from_project`);
  4. `engine=="freerouting"` calls the closure directly. Any other engine calls
     `ar/engines.route_with_engine`;
  5. `route_verdict.stamp_clean_verdict` / `stamp_netclass_floor_check`, then
     `summarize_autoroute`.
- **Other tools:**
  - `ar/cooperative.cooperative_route`;
  - `ar/diff_pair.route_diff_pairs`;
  - `ar/length_match.route_length_matched`;
  - `ar/planes.route_planes/repair_planes/stitch_planes`;
  - `ar/teardrops.add_teardrops` (after any router, needs none);
  - `ar/routability.diagnose_routability`;
  - `ar/tools.list_unrouted_nets/delete_tracks/strip_tracks_and_vias`;
  - `ar/fanout_stage.fanout_board`;
  - `ar/waypoint_steer.route_through_waypoints`;
  - `base.list_backends` (the `router_backends` tool).
- **Imported by layout and authoring:**
  - `fixed_wiring.stamp_fixed_wiring_file` (16×) and `stamp_zone_pours_file`;
  - `dsn_si.FixedWire/FixedVia`;
  - `engines.fab_key` and `_count_copper`, which is private;
  - `_verify.drc_before_after`, `_has_copper_pour` and `_simple_drc_delta`, all
    private;
  - `plane_layers.detect_plane_layers`;
  - `isolation_dsn.check_routed_isolation`.

#### How it works end to end

**Registry** [V]
- `ar/__init__.py` registers two backends: `"freerouting"` →
  `FreeroutingJarBackend` and `"kicad-routing-tools"` → `KiCadRoutingToolsBackend`.
- It then calls `external.register_external_routers()`.
- The protocols are in `base.py`: `AutorouterBackend` (`available`, `capabilities`,
  `route_pcb`) and `DsnRouterBackend` (adds `route(dsn_path,…) -> AutorouterResult`).

**Dispatch: `engines.route_with_engine(pcb, engine, fr_route=…)`** (`engines.py:746`) [V]
- `known_engines()` is the union of `ENGINES`, `hybrid_engines()` and
  `registered_engines()`:
  - `ENGINES` = `freerouting, krt, krt_guarded, krt_then_fr, best`;
  - `hybrid_engines()` = the 6 `HYBRIDS`;
  - `registered_engines()` = the external routers.
- An engine in `HYBRIDS` goes to `hybrid.route_hybrid`. A name outside `ENGINES` goes
  to `external_arm.route_external`.
- `freerouting` calls the caller's `fr_route` closure. The `krt*` arms call
  `route_krt` / `route_krt_guarded` / `route_krt_then_fr`, which have their own code and
  do not go through `hybrid`.
- `best` goes to `_route_best`. Every arm's result then passes through
  `pour_confirm_stage.confirm_routed`.

**`best`** (`_route_best`, `engines.py:866`) [V]
- It runs the arms of `DEFAULT_BEST_ARMS = (freerouting, krt, krt_then_fr, trouting,
  trouting_then_krt)` **sequentially**, each into its own temp dir. An arm that crashes
  becomes a census row.
- Selection is done by `select_best` → `selection_key`. That is `fab_key(m5_key)`, with
  the veto widened by `plane_veto`:
  - `m5_key` = `(unconnected, DRC errors, vias, track mm)`;
  - `fab_key` puts any arm with errors after any arm with zero errors (SR-1721);
  - `plane_veto` covers signal copper on a plane layer without the opt-in (SR-3323).
- The winner's board is copied to `out_pcb` together with the **input's**
  `.kicad_pro`/`.kicad_dru` (SR-1864).
- The result carries `engine_chosen`, the `engines` census and `arm_budgets`.
- A hybrid arm reuses an earlier arm's board through `_route_arm` → `hybrid.reusable`.

**Freerouting arm: `orchestrator.autoroute`** (`orchestrator.py:791`, 364 lines,
most of them docstring) [V]
- `autoroute` creates one `_AutoroutePass` per route. `_run_unshipped` (`:1398`) calls
  its stages in a fixed order:
  1. `prepare` (`:118`):
     - checks `backend.available()`;
     - runs the optional K1 `fanout_prepass.generate_fanout`;
     - `plane_layers.detect_plane_layers`;
     - `route_verdict.netclass_floor_check`.
  2. `route` (`:259`):
     - `dsn.export_dsn` runs `_pcbnew_worker.py` in KiCad's Python, i.e.
       **pcbnew SWIG `ExportSpecctraDSN`**;
     - then `pad_dsn_clearances` (margin 5 µm), the via-hole and hole-to-hole guards,
       `dsn_si.augment_dsn_text` (SI / isolation / keep-outs / fixed wiring /
       plane-layer `use_layer`), via restriction and image folding;
     - then `backend.route(...)`, with the time granted by the shared
       `deadline.Deadline`;
     - if no SES comes back, it retries once at margin 0 (`fr_budget.retry_budget`).
  3. `import_routed` (`:327`):
     - copies the board and stages its `.kicad_pro`;
     - `dsn.import_ses` (SWIG `ImportSpecctraSES`);
     - restores the via sizes the guards inflated (`via_echo`);
     - stamps fixed wiring and fanout copper;
     - `copper_dedupe`.
  4. `neck_repair`, then `cooperative_finish` (the FR→KRT finish of congestion
     residuals, adopted only when the board is strictly better under a refilled DRC,
     `finish_adoption`), then `assemble`.
  5. `verify_drc` (`:590`):
     - before-DRC on the input (`rules_from=pcb`);
     - `refill_and_drc` on the routed copy (refill only if it has a pour);
     - `simple_drc_delta`;
     - `drc_verdict` (`drc_tally.py`), which yields `drc_errors_by_type`,
       `drc_errors_added_by_type`, `unconnected_after` and `drc_clean`;
     - `not_clean_reasons`.
  6. `isolation_gate` (SR-751), then `_try_short_repair` (rip up and re-route nets the
     router itself shorted).
- The default edge mode (SR-1981) has one more step: if the first, unwalled route
  *added* `copper_edge_clearance`, `_try_edge_nudge` is tried. If the board is still
  not clean, it routes again with `edge_keepout` walls and keeps the better board.
- `ok` means only "a board was produced". The verdict is `drc_clean` (SR-1903).

**Freerouting backend** (`freerouting.py`, 735 lines) [V]
- `_find_jar` takes the provisioned jar first (2.6.0 in `~/.local/opt/freerouting`),
  then `FREEROUTING_JAR`, then KiCad PCM.
- `_find_java` picks a JVM that meets `_min_java_major` (Java 25 for 2.2+).
- `route()`:
  1. `fr_pass_cap.PassCap` caps max_passes from remembered cycling (SR-2700);
  2. `_route_jar` writes the headless `freerouting.json` and builds
     `freerouting_cli_args`, which are version-aware (`-mt 1`, optimizer threads,
     neckdown off, `neck_width_um`) and add a `job_timeout` set by
     `fr_budget.self_stop_s`, so Freerouting writes a partial SES itself.
- `_run_jar` runs the jar one of two ways:
  - through the 2.5+ REST API (`fr_api.run_api`, which stops on cycling), falling back
    to the CLI;
  - under `fr_watchdog.run_watched`, which kills the JVM after a fatal exception with no
    progress.
- `_timed_out_result` turns a budget stop into `ok` + `stats.partial` whenever an SES
  was written.

**KRT** (`routability.py` → `routability_backend.py:KiCadRoutingToolsBackend`, 1,427
lines) [V]
- `route_pcb` (314 lines) runs KRT's `route.py` in the submodule's venv through
  `krt_run.run_streamed`, with streamed logging, checkpoints and a moving deadline. The
  `drc_canon_shim` sits on its `PATH`.
- The backend snapshots and restores the project rules, because KRT writes back into
  the `.kicad_pro` (SR-1108).
- The `krt` arm is `engines.route_krt` → `route_pcb` (with a fallback pass) →
  `grade_routed`.
- `krt_tools/` holds SilkRein's own scripts that run with KRT's Python: the plane
  stitch, the orphan-stub prune and the dogbone fanout (#908). `krt_tools/krt_adapter.py`
  is the only file there that imports KRT; run it as a script after a KRT update to see
  what no longer fits.
- `krt_then_fr` locks KRT's copper as DSN `(type fix)`. It refuses jars older than
  2.3.0.

**External routers** (`external.py`, 672 lines) [V]
- A `RouterSpec` (exe env/names, argv template, `kind ∈ {dsn, kicad_pcb}`,
  `deadline_headroom_s`) becomes one of two adapters:
  - `ExternalDsnBackend` reuses `orchestrator.autoroute`;
  - `ExternalPcbBackend` runs the router in a scratch copy with the board's sidecars.
- There are built-in specs for Topola, GridLess and Trouting (pinned commit, told the plane
  layers with `--plane-layers`, by their user names where renamed). User specs come from `$SILKREIN_ROUTERS` via
  `load_user_specs`. Nothing is ever downloaded.
- `external_arm.route_external` grades the result like the KRT arm.

**Hybrids** (`hybrid.py`, 326 lines) [V]
1. Stage A goes through `route_with_engine` and is always graded.
2. `rip_up_added` removes the copper A *added* on nets that carry net-new DRC errors.
3. If no residual remains, A's board is the result.
4. Otherwise stage B routes around A's locked copper (`residual_route.lock_for_router`).
5. The final board is graded against the *caller's* input.

Budget: `SECOND_RESERVE` gives B 30% of `timeout_s` for FR and KRT, and 50% for
Trouting. FR's share is also capped at `FR_FINISH_TIMEOUT_S` = 180 s.

**Other lanes** [V]
- `diff_pair.py`, `length_match.py` and `planes.py` wrap KRT entry points in
  DRC-before → mutate → DRC-after.
- `length_match` re-measures achieved skew with `core.analysis.length_match`.
- `fanout_stage.py` is SR-2551's escape of area-array balls before routing. It reads
  layout's planner through `core.escape_plan`.
- `cooperative.py` runs FR, then a KRT diagnosis that classifies residual nets as
  congestion or placement-bound, then a KRT finish under the same `Deadline`.

#### Key data structures
- `AutorouterResult` (`base.py:51`): ok, backend, `ses_path`, `pcb_out`, log, stats,
  reason.
- `BackendCapabilities`.
- `RouterSpec`.
- `_AutoroutePass`, the per-route state object.
- `Deadline` (`deadline.py`): `grant(stage, min_s, reserve_s)`, `remaining`,
  `spent_reason`.
- `FanoutResult`, `FixedWire` / `FixedVia` (`dsn_si`), `Waypoint`, `KrtRun`.
- The result dict contract. Its keys:
  - `ok`, `drc_clean`, `not_clean_reasons`;
  - `drc_before` / `drc_after` / `drc_delta`, `drc_errors_by_type` /
    `_added_by_type`, `unconnected_after`;
  - `pcb_out` / `pro_out` / `dru_out`, `dsn_path`, `backend_result`;
  - `plane_layers`, `edge_keepout`, `cooperative`, `fanout`, `warnings`;
  - for `best`: `engine_chosen`, `engines`, `arm_budgets`.
- `M5Key` / `FabKey` tuples.

#### Interfaces [V]
- Route imports only `silkrein.core`. The modules it uses:
  - `cli.KiCadCli` (18 modules), `drc` (`stage_design_rules`,
    `board_design_rules`, `carry_project`);
  - `zone_fill_transplant`;
  - `analysis.pdn_parse` (private helpers, 8 sites) and `analysis.length_match`;
  - `escape_plan`, `netclass_floors`, `unrun_check`, `arc_geometry`, `sexpr`,
    `drc_canon_shim`.
- It has 0 layer crossings.
- External processes: KiCad's Python (pcbnew SWIG), Java plus the Freerouting jar, the
  KRT submodule venv, and external router binaries.
- Consumers: layout (recipes, `bga_escape`, `routability_oracle`, `route_feedback`),
  authoring (`project_builder_stages`, `pcb/toys`, `rf_fence`, …) and the server.

#### Weak spots / candidate fixes (route)
1. **Engine behaviour is split between the server and route** [V].
   - What the Freerouting arm routes *under* is assembled only in
     `server/tools/routing.py:autoroute`. That includes the impedance widths from the
     `.kicad_dru`, the isolation rules, the board keep-out corridors, and the
     post-route impedance audit.
   - The arm itself is the `_fr_route` closure handed to `route_with_engine`.
   - Since [gchen19/SilkRein#338](https://github.com/gchen19/SilkRein/issues/338)
     `orchestrator.autoroute` reads any of the three sets its caller leaves `None`
     off the board's own project (`ar/board_constraints.reads_board_constraints`),
     so a non-MCP caller (authoring, layout recipes, `router_bench`, a backend's
     `route_pcb`) gets them too. The readers moved to `core/board_route_rules.py`.
2. **`best` has no overall budget** [V].
   - `_route_best` gives every non-KRT arm the "full timeout_s" (its own rule string).
     Only the KRT arms get `krt_arm_budget`. The arms run serially, and no `Deadline`
     covers the call.
   - [I] Worst case wall ≈ freerouting + trouting at `timeout_s` each, plus the KRT
     arms, so roughly 2–3× `timeout_s`. This is exactly what SR-2700's `Deadline` fixed
     for `autoroute`.
   - Candidate: thread one `Deadline` through `_route_best`, or run independent arms in
     parallel processes.
3. **The pcbnew SWIG dependency for DSN/SES** [V `_pcbnew_worker.py`].
   - It is deprecated upstream, so it is a single point of failure.
   - `LIMITATIONS.md` "Still open": does Freerouting's native KiCad import remove
     DSN/SES? Can `run_action` export a DSN?
   - The external `kicad_pcb` routers and KRT already avoid it.
4. **Before/after DRC grading is implemented four times, with drift** [V]:
   - `orchestrator._AutoroutePass.verify_drc`;
   - `engines.grade_routed`;
   - `_verify.drc_before_after` (the only one that stages rules first);
   - `waypoint_steer` (`:231-342`).

   `_copy_sidecars` is duplicated too: `engines.py:206` copies only if absent,
   `cooperative.py:44` overwrites. Two rule snapshot/restore pairs also exist:
   `orchestrator._snapshot_rules/_restore_rules` and
   `routability_board_rules._snapshot_project_rules/_restore_project_rules`.
   Candidate: one `grade(pcb_in, routed) -> verdict` in route, used by every arm.
5. **There are two hybrid implementations.**
   - `krt_then_fr` "keeps its own code" (`hybrid.py:48`, `engines.py:560`) alongside
     the generic `HYBRIDS`.
   - [I] Fixes to rip-up and locking have to land twice.
6. **Private cross-module and cross-package APIs** [V].
   - layout and authoring import `engines._count_copper`, `_verify._has_copper_pour` and
     `_simple_drc_delta`.
   - `_has_copper_pour` lives in `drc_tally.py`, is re-exported by `orchestrator.py`
     and is imported from there by 4 modules.
   - `engines.py` imports private names from `orchestrator`.
7. **`orchestrator.py` is 1,444 lines, 56 under the 1,500-line module ratchet** [V].
   - `_AutoroutePass.__init__` takes 26 parameters, and each stage
     unpacks `self.x` into locals and writes them back. That is the shape of a
     mechanically split monolith. The next feature will hit the +20 lines/PR cap.
   - Other near-threshold files: `routability_backend.py` (1,427; `route_pcb` 314,
     `route_diff_pairs` 222) and `routability_diagnose.diagnose_routability` (261).
8. **Stale docs** [V]:
   - *(Fixed alongside this review.)* The route README said "Two imports still leave the package… length matching reads
     analysis' `impedance` and `pdn` models". The layer ratchet reports 0 crossings, and
     `length_match` now reads `core.analysis.length_match`.
   - The route package README also does not mention external routers, hybrids or `best_arms` (the top-level README now does).
9. **Known router limits** (from `LIMITATIONS.md`, still open):
   - Trouting overruns `--max-minutes` and saves nothing when killed;
   - hybrid rip-up is per net, so one GND graze strips all of GND;
   - Trouting can lay a via within `hole_to_hole` of a locked via;
   - Freerouting is copper-only and blind to `hole_clearance`, worked around by DSN
     padstack inflation;
   - FR hits local minima on dense boards;
   - DSN keep-outs are net-blind.
10. **Long routes are not cancellable** [V, I].
   - `core/inflight.py` provides cancellation hooks per MCP call. Only
     `em/openems/solve_lock.py` registers one, and no route module imports `inflight`.
   - [I] A client cancel does not stop a JVM, KRT or Trouting child. It runs until its
     own budget is spent.
11. **Hygiene.**
   - No TODO/FIXME/XXX/HACK in route [V]. 16 `except Exception` [V].
   - `ar/krt_deps.py:28` comment names a personal checkout path.
     [I] That is borderline under the repo's "no machine-specific detail" rule.
   - There are no tests inside `packages/`. Router tests live in `kicad_mcp/tests/`
     (≈71 files match route/engine/freerouting/krt names) [V].

---

## 3. Parts and analysis (L1)


Both are L1 packages: each may import only `silkrein.core`. Everything below was read
from the tree at `packages/silkrein-{parts,analysis}/src/silkrein/{parts,analysis}/`
on 2026-12-16. Line counts come from `wc -l`. Function lengths come from an AST walk.
Gate results come from `.github/size_ratchet.py --report` and `.github/layer_ratchet.py --report`.
Where something is **inference**, it is labelled that way.

| | parts | analysis |
|---|---|---|
| `.py` files / lines | 134 / 46,165 | 72 / 29,243 |
| Imports from | `silkrein.core` (57 import lines), self (352) | `silkrein.core` (82), self (113) |
| Imported by (files) | schematic 73, layout 26, authoring 13, server 8, firmware 5, fab 3, em 2 | layout 34, em 20, authoring 19, server 9, fab 3 |
| Layer crossings | 0 | 0 (the ratchet reports 0 crossing edges repo-wide) |
| Own tests dir | none (tests live in `kicad_mcp/tests/`) | none |

---

### 3.1 `silkrein-parts` (`silkrein.parts`)

#### Purpose
Everything about one part in isolation. It finds or generates a part's footprint, symbol,
3D model and datasheet, and resolves a spec's generic parts to buyable MPNs with supply
data. It also owns the **footprint catalog** that the catalog-only PCB emitter reads, and
`parse_spec`, which checks a circuit spec against that catalog. The spec *model*
(`CircuitSpec`) lives in core (`silkrein.core.authoring.pcb.spec_model`). Its *parser*
lives here because the parser needs the catalog.

#### Entry points (verified imports)
MCP server, mostly through `packages/silkrein/src/silkrein/server/mcp_app.py:133-170` plus lazy imports inside the tools:
- `footprints/registry.py:fetch_footprint`, `registered_backends`, `get_backend` (`tools/footprints.py:343`).
- `footprints/generators.py:{twopad,soic,qfn,dip,bga}`, `footprints/library.py:save_to_pretty`, `footprints/mount_agreement.py:check_mount_agreement`.
- `extraction/generate_part_entry.py:generate_part` (`tools/parts.py:151,818`); `extraction:{describe_part,list_corpus_parts,render_part,inspect_checkpoint}` (`tools/parts.py:972-1030`, `tools/runtime.py:31`).
- `footprints/supply.py:{resolve_supply,find_parts_all,annotate_lcsc_part_numbers,list_supply_backends}` (`mcp_app.py:161-167`, `tools/spice.py:11`, `tools/quoting.py:231`).
- `footprints/triage_surface.py:triage_parts` (`tools/parts.py:522`). Mouser tools: `footprints/mouser.py:MouserBackend`, `authoring/mouser_sourcing.py:price_bom_mouser`.
- `authoring/mpn_resolver.py:resolve_circuit_mpns` and `authoring/footprint_resolver.py:resolve_circuit_footprints` (`tools/parts.py:951,999`).
- `connectors/build.py:generate_connector`, `datasheets/isolation_table.py:extract_isolation_ratings`, `footprints/isolation_parts.py:select_barrier_parts`, `footprints/{wireless_index,antenna_catalog,jlc_catalog}`.
- `threed:{build_index,detect_kicad_3dmodel_dir,…}` (`tools/mech_3d.py`), `threed/heights.py:height_report`, `datasheets/thermal_table.py:extract_thermal_data` (`tools/analysis.py:297`), `library_server` (`tools/runtime.py:58`).

Other packages:
- schematic: `authoring/pcb/footprint_registry.py` (38 files), `authoring/sch/symbol_catalog.py` (20), `authoring/pcb/spec_parse.py` (19), `authoring/symbol_lib.py` (9).
- layout: `footprint_registry` (11), `footprint_catalog` (6), `library_footprint`, `threed.heights`.
- authoring: `spec_parse`, `symbol_catalog`, `footprint_resolver`, `symbol_resolver`, `footprints.triage`.

#### How it works end to end

**a. Footprint backend registry** (`footprints/backends.py`, 50 lines; `footprints/registry.py`, 465 lines)
- `FootprintBackend` is a `runtime_checkable` Protocol with `name`, `available() -> (bool, why)` and `fetch(FootprintQuery, out_dir) -> FootprintArtifact`.
- Backends are registered by zero-arg factory (`register_backend`, `registry.py:44`). The defaults are `cern`, `lcsc`, `digikey`, `ultralibrarian`, `kicad_builtin` and `mouser` (`registry.py:98-111`).
- `DEFAULT_BACKEND_ORDER = ("kicad_builtin", "cern", "lcsc", "digikey", "ultralibrarian")` (`registry.py`). `mouser` is registered but is **not** in the default order. Mouser is metadata-only, and its `fetch` is a no-CAD stub (`mouser.py:749`).
- `fetch_footprint` (`registry.py:311-396`) works through the order. If `available()` is false it skips the backend, unless the caller passed `extra` (for example an offline UL bundle). Otherwise it calls `fetch` into a sibling scratch dir `.<pretty>.fetch_scratch`. On the first success it runs `adopt_artifact`, which copies the files into the `.pretty` and writes a provenance sidecar (`write_provenance`). `footprints/owned.py` decides what any generator may replace: a file the sidecar notes with its present SHA-256 and part. Any other is kept and the result goes beside it as `<name>_silkrein` (#59). It never raises on normal failures: it returns a `FetchResult` with an `attempts` list.
- Per backend:
  - `cern.py` reads CERN's KiCad libraries (#827) through `cern_library.py`: a bare git repository in the cache that holds one pinned commit and fetches a file's blob on first use, or the clone `$SILKREIN_CERN_LIB` names. It matches the order code, refuses a part drawn in several ways, and repairs its copy (pin types, `${…}` placeholders, dead 3D links).
  - `lcsc.py` runs `easyeda2kicad` (AGPL) as a separate process through `easyeda_process.py`, the one file that imports it (#600): it uses the LCSC id directly when the query is `C\d+`, otherwise it needs an exact part-number match (#576), then post-normalises the generated footprint's `attr`.
  - `digikey.py` (1,140 lines) handles OAuth client-credentials and the media lookup.
  - `ultralibrarian.py` adopts a local `ul_bundle` offline, or else delegates to DigiKey.
  - `kicad_builtin.py` indexes the installed KiCad symbol libraries. The index is cached on a library mtime stamp. It matches the MPN, including wildcard symbol names, and adopts the symbol's default footprint.
- `snapeda.py` is retired (SR-251): `ENABLED = False` and it is never registered.

**b. `generate_part` cascade** (`extraction/generate_part_entry.py:generate_part`; method in [`design/footprint_symbol_methodology_570.md`](../design/footprint_symbol_methodology_570.md))

The real order, as the code runs it:
1. An Ultra Librarian bundle the caller passed (`ul_bundle`).
2. KiCad stock library (`_try_kicad_builtin`). It finishes only when the stock symbol names a footprint; a symbol-only hit falls through.
3. A folder of downloaded UL bundles (`ul_dir`).
4. Checkpoint JSON in `<corpus>/extraction_checkpoints/`.
5. CERN's KiCad libraries, by order code.
6. LCSC/EasyEDA, on an exact part number only.
7. Local corpus PDF, then LLM extraction.
8. Datasheet URL resolve + fetch, then extraction. Missing or unnamed pins trigger a second pinout pass (`extract_pinout_table`).
9. DigiKey/UL. It is **off by default** (`allow_digikey_fallback=False`). The docstring records 0/15 usable CAD from DigiKey: its "EDA Models" link is a gated UL portal page.

Each failed tier keeps its reason (`tier3_reason`, `tier4_reason`, …), and those reasons are folded into the final error. Helpers live in `generate_part_{build,sources,checks,format,result,threed}.py`, 2,514 lines in all. A successful build:
- writes `.kicad_mod` and `.kicad_sym`, with symbol layout chosen by `banking=` / `multi_unit=` (`symbols/banking.py`, `multi_unit.py`);
- attaches a 3D body (`generate_part_threed.py`);
- is compared with an independent footprint (`generate_part_checks.verify_part`); a contradicted part is not registered;
- registers the part with the library server catalog.

**c. Parametric generators**
- `footprints/generators.py` (1,336 lines) builds footprints in memory with `footprints/writer.py`, our own `.kicad_mod` writer (#600): `twopad`, `sod`, `do214`, `soic`, `to92`, `sot23`, `to220`, `to252`, `lqfp`, `dip`, `qfn`, `bga`, `land_pattern`. `footprints/land_patterns_ti.py` holds the single-part lands read off a TI drawing and `footprints/land_patterns_adi.py` the one read off an Analog Devices drawing (the LT8640's UDCF); `wqfn_fcrlf33`, `vqfn_rhl0020a` and `qfn18_udcf` in `generators.py` are earlier names for three of them.
- `validate.py` and `diff.py` compare a footprint against an expected one.
- `symbols/generators.py` is a hand-rolled `.kicad_sym` emitter (format 20251024). Layout comes from `symbols/layout.py`, role banking from `banking.py`, multi-unit from `multi_unit.py`, and `derived.py` builds derived symbols.
- `connectors/generators.py` (771 lines) covers pin header, JST, screw terminal, FFC/FPC and USB-C 16P/24P. `connectors/build.py:generate_connector` emits mod + sym together.

**d. Datasheets and LLM extraction**
- `datasheets/resolvers.py:resolve` has per-vendor URL candidate functions. A manufacturer substring is matched against `MANUFACTURER_RESOLVERS` (`resolvers.py:453`): TI, ST, onsemi, NXP, Diodes, Xilinx/AMD, Microchip/Atmel, ADI/Linear, Infineon, Espressif, SiLabs and Nordic.
- `datasheets/fetcher.py` downloads with these limits: 30 s timeout, 2 retries, 40 MB cap, and a PDF magic-byte check. It opens only `http(s)` URLs to a public address, on every redirect too (`url_problem`, #592).
- `extraction/ec_table_tool.py` (#592) takes one part to the electrical-characteristics table `triage_parts` reads, behind the `extract_electrical_characteristics` and `save_electrical_characteristics` tools:
  - `get_table` returns the table held, or fetches the datasheet (distributor link, then URL pattern; a file that does not open is skipped and never replaces a held one), warns when it does not print the part's name or has more than ten table pages, and returns its table pages' text, `electrical_characteristics.row_schema()` and a cost estimate. It runs the paid model pass only with `confirm_spend`, a `max_usd` at or above the worst case, and a credential.
  - `save_filled_table` validates rows the calling agent filled in, looks each number up on its page, the structured conditions' too (`check_numbers`), names the rows that leave out the table header's supply or temperature, and writes the table unreviewed. A held table needs `overwrite=True`.
  - `extraction/ec_bench.py` scores tables against ten hand-checked ones in `kicad_mcp/tests/datasets/ec_bench_592`.
- `extraction/curves_tool.py` (#593) takes one part to its characteristic curves, behind the `extract_characteristic_curves` tool. No model is used:
  - `extraction/curve_reader/` reads one page: `page.py` gets strokes, images and words from poppler (`pdftocairo -svg`, `pdftotext -bbox`), `axes.py` finds frames and fits tick labels to gridlines (linear or log; a poor fit is refused), `trace.py` joins strokes into curves, `labels.py` matches legend entries, leaders and nearby texts to them, `surroundings.py` finds captions and conditions, and `reader.py` returns the plots and each one that was refused.
  - `extraction/characteristic_curves.py` is the stored format `kicad_mcp.curves/1`: its validator, its cache files, and `value_at`, which reads a value at an x without extrapolating.
  - `curve_reader/check_image.py` draws the stored points over the printed plot, for a person to review. It is written to the cache only.
- Extraction (`extraction/extractor.py`, `pinout_extractor.py`, `circuit_extractor.py`, `pin_function_extractor.py`, `pin_limit_extractor.py`):
  - it calls `anthropic.Anthropic().messages.parse()` with Pydantic schemas (`extraction/models.py`: `FootprintExtraction`, `PinoutExtraction`, `CircuitExtraction`, …);
  - it narrows the PDF first with `page_finder.py` and `pdf_slicer.py`;
  - model and effort come from `model_config.py` (`claude-opus-5-6`, effort `high`, both overridable by env).

**e. Supply resolution** (`footprints/supply.py`, 1,140 lines; `supply_backends.py`; `supply_cassette.py`)
- `resolve_supply(query, sources=DEFAULT_SUPPLY_ORDER=("digikey","mouser","lcsc"))` normalises each distributor's listings into `SupplyOffer`. It ranks them with `_offer_sort_key` and returns `{ok, best, rationale, offers, sources}`.
- Errors degrade to a per-source diagnostic. `for_persistence=True` drops Mouser, which is display-only under its ToS. `jlc_catalog=True` adds a `jlc_assembly` block (`jlc_catalog.py`: live endpoint, TTL cache and snapshot fallback).
- `find_parts_all` merges candidates across backends and applies parametric filters. `supply_merge.py` takes each parameter from whichever vendor states it and lists the values that differ; triage judges the least favourable.
- The registry is extensible in two ways: entry-point plugins (`plugins.py`, gated by `SILKREIN_LOAD_PLUGINS`), and `SILKREIN_CATALOG_FILE`, which registers `CatalogFileBackend`.
- Cassettes: `KICAD_MCP_SUPPLY_CASSETTE=record:<dir>|replay:<dir>` decorates `search_parts` (DigiKey, Mouser), `resolve_lcsc_id` and the three `available()` gates. Replay never falls back to live: a missing entry raises `CassetteMiss`.

**f. Triage** (`footprints/triage*.py`, 31 modules, 10,238 lines)

A `PartRequirement` (part class + `Constraint`s with ops `== <= >= range enum`, unit-normalised) is evaluated against each candidate's fields. The fields come from the data-driven `CLASS_ATTRIBUTE_MAPS` (`triage_classes.py`, 18 part classes), keyed on DigiKey V4 `ParameterText`; fields whose names were never compared with a live payload are marked unverified there. With `electrical_characteristics` tables, `triage_datasheet.py` adds every quantity a table states, over the distributor's value, and each can be constrained and ranked on. Each constraint gets its own check, also when two name one field. The result is meets / marginal / fails; a missing field counts as marginal. A regulator's `output_voltage` is what it can be set to: one value when fixed, a range when adjustable. With an `operating_point` in the spec, `triage_conditions.py` reads the conditions of each value (a datasheet row's `measured_at` or its text, a distributor's `@`) and its `RULES` table says whether it holds there; a value given elsewhere is marginal and ranks after one that is not; of two given elsewhere, `triage_evidence.py` puts the one that may flatter its part (25 °C, a loss with a part left out) after the other. The survivors are ranked by priorities, then by stock, price, lifecycle and MPN, with an explanation for each place in the order. `triage_directions.py` holds each field's better direction, the span fields, the fields compared without their sign and the limits with no marginal band; every field is in exactly one direction set. `triage_warnings.py` names values that were compared at different conditions, and parts whose own ranges do not cover the operating point. `triage_text.py` compares fields in words. `triage_bias.py` holds a class-II ceramic capacitor to the voltage across it, and `triage_stability.py` an op-amp's smallest stable gain to the project's noise gain. A `weighted` ranking scores each value by its ratio to the best one (`triage_scales.py`), so that no third part turns the order of two. With a `build` in the spec, `triage_purchase.py` restates each candidate's price and stock for that quantity before it is judged, from every vendor offer and DigiKey packaging; the listing itself is returned unchanged. Without one, price is that of one piece: the ranking is run again for 10, 100, 1,000 and 10,000 pieces, `price_basis.best_at_quantity` lists each quantity another part wins, and `warnings` names each such part once, at the smallest of them. With a `board` in the spec, or a constraint or priority on `power_loss`, `junction_temperature` or `junction_margin`, `triage_thermal.py` computes the three for each candidate: `triage_loss.py` has one loss model per class, `triage_junction.py` settles loss against temperature on the board, `triage_ties.py` groups the parts the model cannot tell apart, `triage_linear.py` tells a linear regulator among switching ones by its listing, `triage_board.py` and `triage_curves.py` read the board, the parts' pads and the efficiency curves. Where such a part has an operating point and nothing limits its junction, `triage_heat.py` adds one warning that names the part with the largest loss and what to give. The board solver is that of `rank_thermal_via_arrays`, passed in by `authoring/part_thermal.py` because `silkrein-parts` may not import `silkrein-analysis`. The BOM tools (`price_bom_mouser`, `estimate_pcba_cost`) price their orders through the same module. `triage_parts`'s default backends are DigiKey and Mouser (`triage_surface.py:_default_backend_for`).

`footprints/compare/` (#597) puts triaged parts side by side, behind `compare_parts`:
- `surface.py` takes out display-only data (`display_only.py`), triages what is left, and has `model.py` build the comparison, `kicad_mcp.part_comparison/1`. The HTML page, the CSV and the selection record are made from that model alone. With display-only data the tool's result also has `live_view`, made from everything.
- `reasons.py` finds "what would change it" by giving one candidate one other value and calling triage's own `_order_survivors` again. `charts.py` groups digitised curves by quantity, unit kind and stated conditions; `plot_svg.py` draws them.
- `page.py` escapes every text where it enters the page and allows its own style and script by hash (Content-Security-Policy). `table_csv.py` marks cells a spreadsheet would run as text.
- `selection.py` writes `<project>.part_selection.<slot>.json` (`kicad_mcp.part_selection/1`) and compares a design's part numbers with it, behind `record_part_selection` and `check_part_selections`. `server/design_record_hooks.py` enters the record in the design-record index (#471), and `check_design_records` runs the comparison too.

`footprints/solution/` (#595) puts regulators side by side with everything they need around them, behind `compare_solutions`:
- `inputs.py` reads the spec and the candidates. `needs.py` holds the regulator to the operating point, and `stage.py` has the currents of a switching stage, each worst case searched over the whole input and output range. `derating.py` says what a ceramic capacitor keeps in the circuit.
- `bill.py` fills the places around the regulator: from the caller's list, else a saved `extract-circuit` result (`circuit.py`), else sized, with `choose.py` picking the parts. A place is `part`, `wanted` or `unsure`.
- `totals.py` adds up cost, area, height, count and stock, each with what is unknown of it. `verdict.py` holds them to the limits and puts the solutions in order. `report.py` makes `kicad_mcp.solution_comparison/1`, which #597's page and CSV show.
- The courtyards come from `authoring/solution_area.py`, because `silkrein-parts` may not import `silkrein-layout`.

**g. Footprint catalog, registry and `parse_spec`**
- `authoring/pcb/footprint_catalog.py:FOOTPRINT_CATALOG` is a module-global dict of 119 static entries, each `{pads:[(num,(x,y),(w,h))], attr, namespace, …}`. Its pad layouts come from the module's own `_soic_pads`, `_qfn_pads`, `_sot23_pads`, ….
- `footprint_registry.py` adds:
  - `register_footprint`, which **mutates that global**;
  - `catalog_entry`, the single typed choke point (`UnregisteredFootprintError`, SR-791);
  - `FOOTPRINT_3D_MODEL`, plus default symbol and rotation per footprint.
- Phase 11d (`authoring/footprint_resolver.py`): the PCB emitter is catalog-only, so a real `.kicad_mod` that LCSC fetched is parsed and **adapted into a catalog entry** under an MPN-derived key.
- `spec_parse.py:parse_spec` (1,122 lines in the module) lifts a dict into `CircuitSpec`:
  - it validates text fields, nets and pins, and pad uniqueness (SR-582);
  - with `strict=True` it also requires every footprint to be in the catalog;
  - the same module carries `describe_circuit` / `describe_part` / `describe_net`.

**h. 3D** (`threed/`, 11 modules)
- V1 attaches an existing STEP: `index.py` indexes KiCad and UL roots, `resolve.py` maps a spec to a model, and `attach.py` text-splices a `(model …)` block.
- V2: `generate.py` and `bodies.py` write a deterministic VRML (`.wrl`) body with no CAD kernel.
- `solids.py` builds real STEP solids for the box and cylinder families through build123d, behind the optional `[solids]` extra.
- `heights.py` reports part heights. It reads them from STEP/WRL bounding boxes, falling back to a footprint-name heuristic.

**i. Library server** (`library_server/`)

A stdlib `http.server` that implements KiCad's HTTP-library GET endpoints over a JSON catalog (`catalog.py:register_part`). It serves metadata only; KiCad still needs sym/fp-lib-table rows pointing at `kicad_mcp_generated.*`.

#### Key data structures
- `FootprintQuery` / `FootprintArtifact` / `FootprintBackend` (`backends.py`) and `FetchResult` (`registry.py:128`).
- `GeneratePartResult` (`generate_part_result.py:191`).
- The Pydantic extraction models (`extraction/models.py`).
- `SupplyOffer` (`supply.py:76`), `SupplyQuery` and `SupplyCapabilities` (`supply_backends.py`).
- `PartRequirement` and `Constraint` (`triage_model.py`). Note that `silkrein.core.constraints.Constraint` is a different class with the same name.
- `FOOTPRINT_CATALOG` entry dicts, and `CircuitSpec` / `PartSpec` (from core).
- `BodyGeometry` and `FootprintSpec` (threed).

#### Interfaces and layer crossings
- There are 0 layer crossings, and every outbound import goes to `silkrein.core`.
- Private names imported across packages (single-line `from … import _x` only, so this is a lower bound): 4. They are `_PASSIVE_FAMILIES`, `_matching_close`, `_bom_field` and `_PASSIVE_`.
- `kicad_mcp.*` mentions left in docstrings and comments across both packages: 151. They are stale paths, mostly harmless.

#### Weak spots / candidate next fixes

**Verified**
1. **`footprints/generators.py` is under the size ratchet's threshold** (1,336 lines; the threshold is 1,500) since its bespoke single-part footprints moved to the `land_patterns_*` modules (#1082, #1114).
2. ~~`generate_part` is near the 400-line function cap.~~ Split in #576: `_Cascade` keeps the bookkeeping.
3. **The two parts paths use DigiKey differently.** `fetch_footprint`'s default order includes `digikey` and `ultralibrarian` (which delegates to DigiKey online). `generate_part` turned DigiKey off by default after it measured 0/15 usable CAD (`generate_part_entry.py:80-92`). With credentials set, `fetch_footprint` still spends a DigiKey call on every LCSC miss.
4. **Pad generation is duplicated.** `footprint_catalog.py` has its own `_soic_pads` / `_qfn_pads` / `_sot23_pads`, independent of `footprints/generators.py:soic/qfn/sot23`. Two sources of truth for the same land shapes can drift.
5. **`FOOTPRINT_CATALOG` is process-global and mutable** (`register_footprint` → `FOOTPRINT_CATALOG[key] = entry`, `footprint_registry.py:~286`). *Inference:* in a long-lived MCP server, an 11d entry registered by one project's build stays visible to later builds in the same process.
6. **Helpers are copy-pasted.** `_safe_stem` exists in `registry.py:399`, `kicad_builtin.py:95`, `ultralibrarian.py:266`, `footprint_resolver.py:64`, `threed/resolve.py:510` and `snapeda.py:228`. The `threed` variant keeps `.`, so the copies are not identical, and the same MPN can produce different stems.
7. **Some datasheet vendors do not resolve.**
   - There is no resolver for Maxim, Renesas, ROHM, Vishay, Murata, MPS, Richtek, Toshiba, Nexperia or Bosch (0 hits in `resolvers.py`).
   - u-blox, Ambiq, Qualcomm and Semtech are documented as inference-only (`resolvers.py:340-351`).
   - Nordic and Xilinx/AMD return HTML product or doc pages, which the fetcher's magic-byte check rejects by design.
   - All of these fall through to LCSC.
8. **SnapEDA is a dead file kept on purpose** (`snapeda.py`, `ENABLED=False`, SR-251). `footprints/__init__.py:7` still says the backends are "Stubbed for now", which is stale.
9. **Mesh→STEP is a stub.** `threed/bodies.py:60` raises `StepNotImplemented`. Real STEP needs the optional build123d extra, and BGA bodies fall back to a flat box (`generate.py` docstring).
10. **The extraction quality bench is stale.** `model_config.py` says the Phase 10b extraction bench was last run on Opus 5.5 (5/6 PASS) and has **not** been re-run on `claude-opus-5-6`. PHASES.md:240-244 says the pin-limit paid extraction run and its hand-labelled bench are still pending.
11. **`fetcher.USER_AGENT` points at an old personal repo URL** (`datasheets/fetcher.py:48`). It should carry the project's public identity.
12. **Credential-gated paths.** These need keys: DigiKey (`DIGIKEY_CLIENT_ID` / `SECRET`), Mouser (`MOUSER_API_KEY`) and Anthropic, for extraction. Offline coverage exists for DigiKey, Mouser and LCSC through the cassettes and injectable `search_fn` / `fetch_fn` (`kicad_mcp/tests/test_supply_cassette.py`, `test_digikey_backend.py`, `test_mouser_backend.py`, `test_lcsc_backend.py`). The LLM extraction passes have only stubbed-client tests; `pin_function_extractor.py:213` notes that only the stubbed client ever passed one path.

**Inference / worth checking**
- **`spec_parse` is arguably in the wrong package.** It sits in `parts` only because of the catalog check. A catalog *interface* in core plus the parser in core would let `schematic` read specs without its 19 `spec_parse` imports pulling in all of `parts`.

---

### 3.2 `silkrein-analysis` (`silkrein.analysis`)

#### Purpose
Read-only checks and calculations over a design. It never mutates the design: at most it writes reports, or a `.kicad_pro` / `.kicad_dru` patch when the caller explicitly applies one. It covers:
- DC and AC power integrity;
- power, enable and boot-sequence graphs (the "enhanced ERC");
- quasi-static signal integrity (impedance, lossy lines, IBIS);
- layout rules derived from net classification;
- thermal, reliability, FMEA and derating;
- an ngspice bridge with a deck sandbox;
- requirements traceability.

#### Entry points (verified)
- `mcp_app.py:24-63` imports `simulation` and, from `analysis/__init__`:
  - `NetGraph`, `annotate`;
  - `build_power_tree`, `build_enable_tree`, `check_power_cycles`, `check_floating_control_pins`, `check_voltage_mismatch`, `check_strap_conflicts`;
  - `derive_boot_sequence`, `verify_boot_sequence`;
  - `analyze_pdn`, `analyze_all_power_rails`, `analyze_ac_pdn`, `check_ampacity`, `check_via_ampacity`;
  - `analyze_impedance`, `analyze_length_match`;
  - `derive_layout_rules`, `apply_layout_rules_to_pro`;
  - the mermaid renderers.

  It also imports `pdn.analyze_reference_plane_continuity`, `pin_voltage.*`, `rf_rules.check_rf_structure_layout` and `authoring/matching_network.py:synthesize_matching_network`.
- Tools:
  - `tools/analysis.py:analyze_power_tree` / `analyze_enable_tree` (`NetGraph.from_describe(describe_project(...))` → `annotate` → build);
  - `tools/signal_integrity.py` (`analyze_pdn_tool:283`, `analyze_impedance_tool:530`, `analyze_ac_pdn_tool:927`, `derive_layout_rules_tool:970`, and the IBIS eye, link and reflection tools);
  - `tools/spice.py` (`spice_models`, `spice_tolerance`);
  - `tools/reliability.py` (`reliability`, `fmea`), `tools/connector_protection.py`, `tools/traceability.py`, and `tools/routing.py:1013` (`layout_rules`).
- Other packages:
  - the most-imported modules are `analysis.pdn` (41 import lines), `impedance` (30), `annotate` (12) and `layout_rules` (11);
  - em uses `pdn._parse_pcb`, `antenna_rules`, `antenna_substrate` and `xtalk_envelope`;
  - layout uses `circuit_to_netgraph`, `layout_rules*`, `thermal_geometry` and `ac_pdn`.

#### How it works end to end

**a. Net graph and enhanced ERC** (`analysis/graph.py`, `annotate.py`, `power_tree.py`, `enable_tree.py`, `sequence.py`, `checks.py`, `pin_voltage.py`)
- `NetGraph` is a bipartite networkx graph of components and nets, with `NetTags` and `PinTags` overlays. It is built from `describe_project` (core), or from a spec through `authoring/circuit_to_netgraph.py:circuit_to_netgraph`.
- `annotate()` (`annotate.py:551`) runs regex and pin-function passes:
  - net kind and rail voltage from the name (`classify_net`, `infer_rail_voltage`);
  - regulator-output reclassification;
  - pull-up/-down detection, then effective voltage;
  - diff pairs, by name and by structure;
  - logical signal groups, unioned through series R/L/FB.
- `build_power_tree` identifies regulators by value regex and returns rails, regulators, sources and a `CausalityGraph`. `build_enable_tree` walks EN/RESET drivers, including 74-family gate inputs up to 3 hops.
- `checks.py` holds the power-cycle SCC detector, floating control pins, voltage mismatch and strap conflicts.
- `sequence.py` derives a boot order from the causality DAG and verifies it.
- `pin_voltage.py` builds an abs-max overlay with this precedence: overrides, then curated table, then structural inference, then datasheet `pin_limits` files read from disk. The data comes from `parts`' extractor through files, not through imports. `pin_voltage_coverage.py` counts what the check compared and why the other pins were not; `rail_voltages.py` applies voltages the caller gives over those read from net names.

**b. PDN** (`pdn.py` is a re-export façade; the implementation sits in `pdn_{types,graph,solver,analyze,sinks,ampacity,reference_plane}.py`, split by SR-1666)
- Board parsing and constants live in **core** (`core/analysis/pdn_parse.py:_parse_pcb`, `pdn_constants.py`).
- `pdn_graph._build_graph` turns tracks and vias into a resistor graph, quantised to `_POS_QUANTUM_MM`. Via barrel R comes from the plating. `_add_zones_to_graph` meshes each zone *outline* into a square resistor grid, and `_snap_pad_to_graph` attaches the pads.
- `pdn_solver` sets up a reduced Laplacian and solves it with `np.linalg.solve`. This is a dense O(N³) solve, so the mesh is auto-coarsened to `_MAX_MESH_NODES = 2500` (`core/analysis/pdn_constants.py:141`).
- `analyze_pdn` (`pdn_analyze.py:234`, 210 lines) resolves the source and sinks, then reports per-sink IR drop and the budget verdict, with self-heating as an option. Sinks come from an explicit list or from `pdn_sinks.discover_rail_sinks`, which counts `power_in`-annotated pads.
- `pdn_ampacity` checks tracks and vias against IPC-2152/2221. `ac_pdn.py` builds a lumped |Z(f)| from decaps, plane C and the VRM.

**c. Signal integrity**
- `impedance.py:analyze_impedance` reads the board stackup and evaluates line models that live in **core** (`core/analysis/{line_models,tline,coplanar_mask,length_match}.py`). It refuses to estimate outside a model's range. It also checks length and skew matching.
- `lossy_line.py` builds an RLGC ladder for ngspice, with skin-effect and dielectric-loss fits.
- `ibis.py` is a stdlib `.ibs` reader. `ibis_buffer`, `ibis_derive`, `ibis_reflection` (which wraps `simulation.analyze_reflection`), `ibis_eye` and `ibis_link` build on it, and `ibischk.py` cross-checks against the external ibischk.

**d. Layout rules** (`layout_rules*.py`, 10 modules)
- `derive_layout_rules` (`layout_rules_derive.py:90`) maps the annotated graph to a `LayoutRulesPatch`. The patch holds net classes (`NetClassDefinition`), `netclass_patterns` and `switcher_keepouts`.
- `apply_layout_rules_to_pro` merges the patch into the `.kicad_pro` `net_settings`; it is idempotent.
- `.kicad_dru` rule-block builders cover crosstalk, length matching, keepouts, board keepouts and impedance width, and `render_kicad_dru` joins the blocks. *Writing* the `.kicad_dru` file happens in layout and authoring (`layout/authoring/net_settings.py`, `isolation_rules.py`, `pcb/stitching.py`, `authoring/antenna_keepout.py`).

**e. Thermal and reliability**
- `thermal.py:analyze_thermal` (226 lines) is a closed-form junction-to-ambient network: spreading resistance plus convection, with via arrays letting bottom copper join the spreading. It was gated against driftpin screens (module docstring). `thermal_jedec.py` cross-checks against JEDEC θJA, and `thermal_geometry.py` holds the via-field geometry used by layout.
- `reliability.py` is a MIL-HDBK-217F N2 parts count. ICs are `unrated` unless the caller declares them, and the verdict is `incomplete` in that case.
- `fmea.py` produces a skeleton worksheet: severity, occurrence and detection are left blank and there is no RPN.
- `derating.py` checks voltage, DC bias on ceramics and similar per `PartRatings` (core).
- `stencil.py` and `connector_protection.py` round out the reliability group.

**f. SPICE** (`simulation.py`, 1,498 lines; `spice_models.py`, 1,024; `spice_tolerance.py`, 930; `spice_deck_guard.py`)
- `simulate()` first runs `materialize_netlist`, which calls `kicad-cli sch export netlist --format spice` for a `.kicad_sch` source. It then emits a `.control` block and calls `SpiceBackend.run`.
- `SpiceBackend.run` calls `spice_deck_guard.check_deck` (`simulation.py:99`) and only then spawns `ngspice -b`. Results are parsed from wrdata, fourier output or `print all`.
- `check_deck` refuses `shell`, `source` and similar commands, code loading outside the code roots, and writes outside the write roots, recursively through `.include`s.
- `spice_models` resolves vendor models in this order: lib_path, then URL, then a URL scraped from supply offers. The `resolve_supply` function is **passed in** from `tools/spice.py:11`, because analysis cannot import parts.
- `spice_deck_edit` puts a new value or model name on one device line and gives each call its own run folder; `spice_deck_audit` fails a run in which ngspice ignored part of the deck (two definitions of one name, an unknown op-amp parameter).
- `sweep_parameter` and `spice_tolerance` provide sweeps and Monte Carlo.
- `simulate()` fails a run that ngspice gave up before its end (`spice_netlist_parts.gave_up`): ngspice says so on stderr only, returns 0 and writes the points it has.
- `spice_compare/` (#596) is behind `spice_compare_candidates`, one bench for up to eight parts. `compare.py` is the entry; `request.py` reads numbers (never text) and `benches.py` the bench and the run times. A part's model is written from checked numbers by `switchers.py` (buck and boost, peak-current mode, pulse skipping or forced PWM), `linear.py` (LDO) or `opamp.py`, or `vendor.py` admits a vendor library that holds definitions only. `decks.py` writes one deck per part, run in its own folder. `waveform.py` and `figures.py` turn uneven time steps into figures with their windows, `rows.py` gives each figure a fidelity (vendor, from datasheet figures, user-supplied, unverified, generic) and the assumed numbers it hangs on, `ranking.py` orders within one fidelity only, and `overlay.py` draws the page.
- `spice_compare/result.py` shortens what `spice_simulate` and `spice_sweep_parameter` return: figures of each probe, `.meas` results, and curves (`curves.py`) that keep the lowest and highest sample of each span. The library function `simulate()` still returns every point; `design_orchestrator`, `spice_tolerance`, the IBIS analysis and the eval grader read that.

**g. Traceability** (`traceability/`, 13 modules)
- One JSON trace file (schema `requirements_trace-1.2`) links requirement → check (tool + params) → evidence (verdict read from a named field, plus file SHA-256s).
- It imports from ReqIF and Doorstop and exports CSV, HTML, JUnit, ReqIF and XLSX.
- `synthesis_trace.record_synthesis` is called from `tools/synthesis.py:255`.

#### Key data structures
- `NetGraph`, `NetTags`, `PinTags`, `CausalityGraph` (`graph.py`) and `Regulator` (`power_tree.py:37`).
- `PDNLoad` / `PDNSink` (`pdn_types.py`); the PDN graph is a `networkx.Graph` keyed by `(qx, qy, layer)`.
- `LayoutRulesPatch` (`layout_rules_derive.py:47`), `NetClassDefinition`, `SwitcherKeepout` and `SwitcherKeepoutArea`.
- `SpiceBackend`, `SpiceSource`, `SpiceAnalysis` (`simulation.py`) and `ThermalStack` (`thermal.py:261`).

#### Interfaces and layer crossings
- There are 0 crossings. Its core dependencies are heavy and fine-grained: `core.analysis.pdn_parse` (13 import lines), `board_stackup` (8), and `schematic`, `pin_limits`, `component_values` (4 each).
- Analysis takes its parts data as **values or files**: pin limits, a `resolve_supply` callable, and `PartRatings` from core. That is the right pattern for the layer rule.
- **Private API leaks.** At least 39 single-line `from silkrein.analysis… import _x` statements sit outside the package. `_parse_pcb`, a *core* private function re-exported by `analysis.pdn`, is used in 17 files outside core and analysis (8 of them in `em/openems/*`), plus `_parse_graphic_polys`, `_parse_pads`, `_point_in_poly`, `_build_graph` and `_add_zones_to_graph`.

#### Weak spots / candidate next fixes

**Verified**
1. **`simulation.py` is 2 lines under the 1,500 module ratchet** (1,498 lines). `analyze_reflection` / `reflection_coefficient` / `line_delay_ps` (`simulation.py:1335+`) are reflection SI rather than a SPICE bridge, and are a natural split. `_simulate_netlist` is 243 lines.
2. **Several long functions are below the cap but are refactor candidates:** `pdn_ampacity.check_ampacity` (256 lines), `check_via_ampacity` (228), `thermal.analyze_thermal` (226), `pdn_analyze.analyze_pdn` (210), `checks.check_strap_conflicts` (203) and `rf_rules.check_rf_structure_layout` (201).
3. **The PDN solver uses a dense O(N³) solve with a 2,500-node cap.** Large planes auto-coarsen with a warning. LIMITATIONS.md (Phase 7b, "Known limitations") says scipy-sparse would lift the cap. It also says zones are meshed from the *outline*, not `filled_polygon`, so a pad fed through a fill finger outside the outline does not snap.
4. **Docstrings have drifted from the code.**
   - `pdn.py:16-21` still says zones are only "pass-through" and that sheet spreading is not solved; zone meshing is DONE (`pdn_graph._add_zones_to_graph`, LIMITATIONS "7b-planes").
   - `impedance.py:4` points at `.line_models`, which is now `silkrein.core.analysis.line_models`.
5. **The private `_parse_pcb` is effectively the public board parser.** It should be promoted to a public name in core and imported from core directly; em currently takes it through analysis.
6. **Enhanced-ERC blind spots are still open** (LIMITATIONS.md, "Enhanced ERC (Phase 13a) known blind spots"):
   - regulators are identified by a name pattern only;
   - chip-internal pull-ups are invisible, so NRST is flagged as floating;
   - pins that are power_in on USB-C controllers can act as outputs, and only a name-pattern override handles that;
   - hierarchical rail names count 0 consumers.
7. **Deferred work:**
   - 12b, LLM context classification (PHASES.md:249);
   - the MIL-217 part-stress method (PHASES.md:278);
   - AC PDN, which is valid only below the first cavity mode (LIMITATIONS, `ac_pdn.py:94` lumped plane C);
   - the datasheet tier of `pin_voltage`, which depends on a pending paid pin-limit extraction run.

**Inference**
- **The PDN chain is split across two layers.** Parsing and constants are in core, the graph and solver in analysis. That makes `pdn.py`'s re-export façade, with its monkeypatch caveat at `pdn.py:40-46`, the de-facto API. A deliberate public `silkrein.analysis.pdn` surface (and a public `silkrein.core.board_parse`) would let the 39+ private imports go.

---

### Ranked next fixes (both packages)
1. Make `_parse_pcb` public in core and repoint the 17 external users (low risk, mechanical).
2. Pre-emptively split `footprints/generators.py` (its bespoke footprints) and `simulation.py` (its reflection SI) before they cross 1,500 lines.
3. Reconcile `DEFAULT_BACKEND_ORDER` with the `generate_part` evidence: drop DigiKey/UL from the default order (`kicad_builtin` is first since #576).
4. Unify the SOIC/QFN/SOT pad math between `footprint_catalog.py` and `footprints/generators.py`, and dedupe `_safe_stem`.
5. Scope or reset the global `FOOTPRINT_CATALOG` mutations per build.
6. Add a scipy-sparse PDN solve and lift the 2,500-node cap.
7. Re-run the extraction bench on Opus 5.6, and fix the stale docstrings (`pdn.py`, `simulation.py`, `impedance.py`, `footprints/__init__.py`).

---

## 4. Schematic (L2)


Measured on the working tree checked out on 2026-12-16 (version `0.1.0`).
`packages/silkrein-schematic/src/silkrein/schematic/` holds **346 `.py` files and 124,469 lines**.
Paths below are relative to that directory unless they start with `packages/`.
Statements marked *(inference)* were not checked line by line in the code. Everything else was.

| subtree | files | lines | what it is |
|---|---:|---:|---|
| `authoring/sch_gd/` (top level) | 77 | 32,037 | pipeline driver (`glue*.py`), lever selection (`selection`, `registry*`), serializer (`serialize*`), ship guards |
| `authoring/sch_gd/layer0_invariants/` | 4 | 952 | correctness gate + legibility score |
| `authoring/sch_gd/layer1_geometry/` | 36 | 14,400 | routing, wire cleanup, glyph/label refiners |
| `authoring/sch_gd/layer2_templates/` | 61 | 23,592 | motif recognizers/poses (48 registered by import) |
| `authoring/sch_gd/layer3_judgment/` | 3 | 1,164 | grouping (Louvain/subsystem) + detectors |
| `authoring/sch_gd/verification/` | 10 | 2,508 | golden harness, netlist/invariant oracles |
| `authoring/sch/` + `sch/placement/` | 126 | 38,694 | scorer (`boundary_score*`, `pair_classify`), obstacle pool, element emitters, power symbols, hierarchy, bridge, reuse cache, lock repairs, plus legacy-writer leftovers |
| `authoring/trace_solver/` | 8 | 3,622 | Phase 4d MST/label solver (legacy-era, used only by the hierarchy root-wire path, default off) |
| `authoring/*.py` | 6 | 3,000 | `sch_writer` (shim), `lockfile`, `sch_extractor`, `sch_to_spec`, `subsystem_inference`, `role_inference` |
| `schematic_*.py` | 15 | 4,500 | edit tools for existing sheets (move/rotate/mirror, add/remove/connect, rename, refine, inspect) |

### 4.1 Purpose

The package turns a JSON circuit spec (parts, nets, optional placement and `draw` hints) into a
legible, ERC-clean KiCad 10 `.kicad_sch` (one sheet, or a root plus sub-sheets) and edits
existing schematics in place. The generator is **sch_gd**, a layered pipeline. It
places, routes and labels the sheet, then searches over "levers" (opt-in placement and
legibility mechanisms). Each candidate is serialized and scored with a tiered violation scorer
(LETHAL > HARD > SOFT > COSMETIC). Correctness tiers gate a candidate and legibility only ranks
it. KiCad 10 has no schematic IPC, so everything is S-expression text. The verdicts come from
`kicad-cli` (ERC and the exported netlist) together with the in-process scorer.

### 4.2 Entry points (who calls what)

The layer ratchet (`python3 .github/layer_ratchet.py --report`) reports **0 crossing edges**
repo-wide, and schematic imports only `core` and `parts`. Every caller outside the package
appears below (grep of `silkrein.schematic` across `packages/`). `silkrein-firmware` is
allowed to import schematic but has no import today; `firmware/pin_map.py` names it only in
a docstring.

**`build_project` (silkrein-authoring)**, `packages/silkrein-authoring/src/silkrein/authoring/authoring/project_builder_stages.py`:
- `_plan_sheets` (l.389) → `sch.partition:partition_subsystems_to_sheets` (Louvain
  `subsystem_inference:infer_subsystems_from_nets` + `role_inference:infer_roles_from_topology`),
  then `sch.cluster_sheet_planner:plan_sheet_assignments` (auto-split), and
  `sch.multi_unit_sheets` for multi-unit atoms.
- `_emit_schematic_single` (l.581) → `_reuse_decision` (`lockfile:netlist_hash_for/read_netlist_hash`,
  then `authoring/reuse_pose.verdict`). The sheet is then either reused from disk or emitted by
  `sch_writer:build_sch(engine="sch_gd", …)` inside `sch.sheet_reuse.policy(...)`. Afterwards
  `reuse_pose.stamp` re-stamps the lock.
- `_emit_schematic_multi` (l.510) → `sch.hierarchy:build_multi_sheet_project`, which calls
  `build_sch` once per sub-sheet (`hierarchy.py` l.1019) and then `_build_root_sch` (l.1102).
- `_renumber_package_pins` → `sch.package_pin_numbers` (SR-2282).
- `rule_sheet_stage.single_sheet` picks the engine of a single sheet (`sheet_layout.why_not` decides
  from the spec, the options and the lock). The rule layout draws in a scratch directory
  (`sch.rule_bridge:draw_sheet` → `rule_layout:draw`), the sheet goes through the pin renumber, the
  captions and every check, and only then to `out_dir`; any miss falls back to
  `_emit_schematic_single`. The lock's `sheet_layout` mark keeps who drew the sheet and what was
  moved by hand. The board of a rule-drawn sheet follows its net names (#159).
- `silkrein.authoring.sheets` (`check_sheets`, `compose_sheets`, #719) does not go through
  `build_project`. It reads `sheets` and `clusters` (`division.py`), has `block_sheets.repaired` move
  parts that stand in the wrong block, and `block_sheets.compose_pages` draws: every block alone by
  the rule layout in a worker process (`workers.py`, `block.py`), equal ones once and unchanged ones
  not at all (`store.py`), what the rest of the project means for a block told by
  `rule_layout.outside`. `page.py` packs the blocks, `further.py` divides a sheet that does not fit on
  A3, and `root.py` hands the top page to `sch.hierarchy:_build_root_sch`. Then `compose.py` compares
  the netlist and runs ERC in a scratch directory, and only then `files.py` puts the files in place.
- `caption_stage.settle_captions` → `sch.caption_place:place_captions` (plots with kicad-cli, then
  `caption_sheet` / `caption_ink` / `caption_candidates` / `caption_choose`) and
  `sch.sheet_reuse:record_captions/placed_captions`.
- `_project_rules` →
  `sch.pwr_flag_pin_map:build_pro_with_flag_straps` (SR-3262 `erc.pin_map`).
- Post-emit scans in `authoring/emit_scans.py` call `sch.boundary_score:score_schematic`,
  `sch.obstacle_pool_parser:build_pool_from_sch`, `sch.wire_across_flag:crossed_nets`,
  `sch.offwire_merge:_detect_offwire_label_merge` and `sch_gd.layer1_geometry.wire_hygiene`.
  `sch_gd.draw_report:draw_report_warnings`, `sch_gd.work_bound` and
  `sch_gd.selection:pin_gate_warnings` feed result keys.
- `project_builder_options.py` l.647 → `sch.entry:check_engine`. `spec_schematic_identity.py`
  reaches into private helpers (`sch_gd._util:_assign_extra_units`, `_emitted_pads`,
  `sch.multi_unit_instances:_expand_multi_unit_instances`, `sch.hierarchy:_subset_spec_dict_for_sheet`).
- `authoring/__init__.py` re-exports `build_sch`, `build_multi_sheet_project`, the partition
  helpers, both inference entry points and the trace_solver names.
- `hier_golden.py` and `authored_split_gate.py` read `sch_gd.verification.{canonical,golden}`,
  `schematic_inspect:score_schematic_report` and `work_bound`. `review/reviewer.py` reads
  `sch_extractor`.
- `netlist_partition` itself is **core** (`silkrein.core.authoring.netlist_partition`).
  Schematic calls it in `sch/gd_bridge.py` l.828, `sch_gd/ship_lethal_guard.py:shipped_partition_counts`
  and `sch_gd/registry_frames.py` (`compare_partition`). The build-level report and refusal
  live in authoring (`emit_scans._scan_netlist_partition`, `_refuse_partition_split`).

**MCP tools (silkrein server)**, under `packages/silkrein/src/silkrein/server/`:
- `tools/authoring.py`:
  - `score_schematic` → `schematic_inspect.score_schematic_report`
  - `describe_schematic_region` → `schematic_inspect.describe_schematic_region`
  - `refine_region` → `schematic_refine.refine_region`
  - `move_symbol`, `rotate_symbol` and `mirror_symbol` → `schematic_edit.{move,rotate,mirror}_symbol`
  - `build_project` validates `sch_gd_levers` with `sch.gd_bridge:known_lever_names`, which
    introspects `glue._run_once`'s signature, and wraps the build in `sch_gd.run_stats.collecting`.
- `tools/schematic_circuit.py`:
  - `add_part`, `remove_part` and `connect_pins` → `schematic_circuit_edit`
  - `rename_net` → `schematic_rename_net.rename_net`
- `tools/schematic_import.py:schematic_to_spec` → `authoring/sch_to_spec.sch_to_spec`, which
  uses kicad-cli netlist or `sch_extractor` drawing mode.
- `render_schematic` is **not** in this package: it calls `core.rendering`.

### 4.3 sch_gd end to end

#### Call chain

```
build_sch (authoring/sch/entry.py)            validates engine + dict spec
 └ _build_sch_via_sch_gd (sch/gd_bridge.py, 286-line fn)
    ├ parse_spec, lock pins/mirrors/frame from <name>.kicad_mcp.lock.json
    ├ sheet_reuse.Session(...)               → "kept": return recorded result
    ├ _build(): Session.run → run_on_spec     ("pinned": _run_once under recorded combo)
    │    then lock re-pose + wire repairs + cross-sheet label backfill
    ├ serialize_to_file(..., ship-frame flags) + one-global-label promotion
    └ result {ok, path, layer2, lever_selection, netlist_partition, work_bound, schematic_reuse…}

run_on_spec (sch_gd/glue.py l.1137, inside symbol_snapshot())
 ├ bare call & small design (≤30 parts, pin gate) or budget → selection._auto_select_levers
 │    registry.select_lever_combo_registry (fold over LEVERS, memoised, SearchBudget)
 │    → _run_once(combo) → registry_rescue.rescue_levers (legibility rescue ladder)
 │    → open_lanes.after_rescue → ship_build → ship_lethal_guard.guard_ship
 └ else one _run_once with ABOVE_GATE_LEVERS (currently {}) + _ship_label_flip
```

#### The pass: `glue._run_once` (glue.py l.387, 409 lines; 376 lines of code without the docstring by the ratchet's count; **70 parameters**)

`_run_once` is a driver that calls extracted `_stage_*` functions in a fixed order (SR-1669 split
it into `glue_stages_{frame,place,wire,labels,hygiene,refine,levers,ipll}.py`). Its keywords are
frozen into a `glue_options._RunOptions` (474 lines, about 70 fields). The function re-enters
itself in three places:
- `_gate_legibility_refine_final_frame` (SR-217)
- `_gate_connection_aware_orient`, an emit-and-score gate over `_orient_overrides`
- the pin-tip-declash rerun and the Layer-2 "place rerun", both through `_counted_rerun`

These gates forward the caller's keywords by capturing `locals()` before any other local exists.
SR-1472 records that an earlier hand-typed passthru silently dropped 10 levers.

Stage order, verified at glue.py l.554-786:

| # | stage (module) | does |
|---|---|---|
| 0 | `spec_canon.canonicalize_spec_order` | content-canonical part/net order. Determinism depends on it: the solver is order-sensitive, per the SR-832 note in `ci_deselect.py` |
| 1 | `_stage_prepare` (`glue_stages_frame`) | parse_spec(non-strict), SymbolCatalog, multi-unit expansion, optional IC symbol synth, user `place`/`draw` poses (`user_place`, `layer2_templates/user_pose`, `pose_dsl`) |
| 2 | `_stage_layout_plan` (`glue_stages_place`) | Layer 3: `layer3_judgment/grouping` (spec subsystems, else Louvain) → `LayoutPlan`/blocks |
| 3 | `_stage_place_parts`, `_stage_pack_blocks`, `_stage_pair_motifs` | Layer 1 placement: `layer1_geometry/placement.solve_layout` (springs + non-overlap), block packing, decoupler/pair snapping (`sch/placement/decoupler_snap`) |
| 4 | `_stage_pin_geometry`, `_stage_center_on_sheet` | pin world coordinates and outward vectors (`sch/geometry`) |
| 5 | `_stage_layer2_templates` | Layer 2: `layer2_templates.apply_templates`. A motif either draws its idiomatic pose or triggers a place rerun |
| 6 | `_stage_post_template_placement`, `_stage_comb_orient_settle` | cap spreading/eviction, comb planner (`side_comb`, `layer2_templates/comb`) |
| 7 | `_stage_declash_seed`, `_stage_classify_nets` | per-net render decision: wire / label / power glyph (`net_render`) |
| 8 | `_stage_route_wire_nets`, `_stage_route_hops` (`glue_stages_wire`) | Layer 1 routing: `layer1_geometry/routing`, `maze_router`, `crossing_wire_first`, `open_lanes` |
| 9 | `_stage_complete_geometry` | power glyphs + PWR_FLAG need (`sch/power_symbols`, `sch/pwr_flag_completeness`), label placement → `ir.Geometry` |
| 10 | `_stage_label_slide`, `_stage_guarded_label_slide`, `_stage_crossing_reroute`, `_stage_legibility_refine`, `_stage_wire_hygiene` | refiners: `layer1_geometry/{legibility_refine,wire_cleanup,wire_hygiene,power_glyph_refine}` |
| 11 | `_stage_port_labels` … `_stage_interior_pin_leaders` | label passes: trunks/columns, glyph-label refine, host nudge, pin-label grouping, divider restack, derake, convert-label rescue |
| 12 | `_stage_terminal_open_gate`, `_stage_terminal_fuse_gate`, `_stage_dangling_label_gate` | netlist-safety gates (opens, fusions, dangling labels) |
| 13 | `_stage_legibility_score` | Layer 0: Geometry → `sch/obstacle_pool_from_geometry` → `sch/boundary_score_pool.score_pool` → `layer0_invariants.legibility_score` |
| 14 | `_stage_pin_tip_declash`, `_stage_result` | optional declash rerun. `_stage_result` builds `RunResult` and stores the build in `build_memo` |

#### Correctness gate and legibility

- The scorer is `sch/boundary_score*.py`: model, pool, pins, wires, attach and api, with pairwise
  checks in `sch/pair_classify.py` (1,492 lines). It emits `ViolationKind`s in four tiers. It runs
  on the in-memory pool (`obstacle_pool_from_geometry`) or on a file
  (`obstacle_pool_parser*` → `score_schematic`).
- `layer0_invariants/gate.py:is_better` compares `(n_lethal, n_hard)` lexicographically first.
  Only on a tie does it compare `legibility.total`. HPWL is deliberately absent.
  `legibility.py` sets `CROSSING_WEIGHT = BEND_WEIGHT = 0.0` and hard-codes
  `crossings = bends = 0` (l.67-68, 132-133, `TODO(step7)`), so crossings and bends are never
  priced as graph terms.
- The selector does not use the in-memory score alone. `selection._serialized_lex` serializes each
  candidate and scores the file, because the light pool "is BLIND to serialize-stage HARDs … and
  can HALLUCINATE a HARD" (`glue.select_best_levers` docstring). Ship-frame judges come on top of
  that:
  - `ship_guard` (SR-126): fall back to `{}` if the pick ships worse `(lethal, hard)`
    than it; before it ships a pick it refused, it compares finished sheets (`ship_finish`, #1125)
  - `lethal_floor` (SR-1596/1692)
  - `ship_lethal_guard.guard_ship` (SR-2209): never ship a LETHAL the incumbent didn't, checked
    together with `shipped_partition_counts`
  - `registry_frames` netlist-preservation (`compare_partition` "split")

#### Layer 2: motif recognition and poses

`layer2_templates/primitive.py` defines `Primitive`, `Match`, `TemplateContext`, `register` and
`apply_templates`. `layer2_templates/__init__.py` imports **48** motif modules for their
registration side effect, and **import order is precedence**: op-amp mirrors are registered
before `decoupler` so the decoupler snaps to the mirrored supply pins. Recognition uses
connectivity rules plus spec roles, not subgraph isomorphism. Examples are
opamp_*, decoupler, oscillator, fb_divider, usb_front_end, qspi_flash, timer_555 and
multi_channel_repeat. Author poses (`draw`) go through `user_pose.py` (1,283 lines) and
`pose_dsl.py`. Several motifs are levers rather than always-on (comb_planner, fb_divider,
compensation_network, multi_channel_repeat, current_mirror, coupled_mirror).

#### Lever selection

- The size gate is `selection._AUTO_LEVER_MAX_PARTS = 30` plus a pin gate (SR-2573). Above it
  a bare build gets one pass with `ABOVE_GATE_LEVERS = {}`. That constant is empty "by
  measurement": `interior_pin_labels` raised HARD on 2 of 14 sheets.
- `registry_levers.LEVERS` declares **18 levers** (ranks 1-18, no rank 15), each as
  `{rank, trigger, candidates, improvement, guard}`. `registry_select.select_lever_combo_registry`
  folds over them in an order-independent way. This replaced the old 8-stage cascade
  ("slice 6"). Rescue rungs come from `registry_rescue._LEGIBILITY_RESCUE_LADDER`.
- Budgets:
  - `lever_budget.SearchBudget` (SR-3277) is wall-clock, so budgeted builds are **not**
    reproducible (LIMITATIONS.md, "Known 4b-1 limitations").
  - `work_bound` (SR-3114) caps units of work, not seconds.
  - `build_memo` (SR-1062) and the selector's combo memo dedupe builds.
- `sheet_reuse.py` records that 82 % of `build_project` CPU time is lever selection, measured
  on the SR-3260 paid panel.
- Any explicit lever kwarg bypasses selection ("overriding"). Exceptions are the context kwargs:
  `CONTEXT_KWARGS` includes `pinned_refs`, `lever_budget_seconds`, `wire_net_names` and
  `hex_label_nets`. `sch_gd_levers` therefore pins a combo, and on a small design it trades away
  the whole sweep (`gd_bridge` comment l.608).

#### Labels, power glyphs, PWR_FLAG, ERC pin map

- Net rendering is decided in `_stage_classify_nets`. Label passes live in
  `glue_stages_labels.py` (1,493 lines, 7 short of the module ratchet). Other label modules:
  `label_uncross`, `label_repose`, `struck_label_flip` (ship-only), `trunk_destrike`, `bus_run`
  (SR-3146, ship-only KiCad buses), `rail_value_slot`, `name_lens`.
- Single-sheet net naming (SR-1797): `sch/one_global_label.py` promotes exactly one global label
  per sheet-local net, chosen by scoring the emitted file. `hierarchy.sheet_local_promotion_mode`
  decides between `"one"`/`True`/`"all"`/`"follow"`/`False`.
- Power glyphs: `sch/power_symbols.py` (`power_symbol_for`, `find_pwr_flag_position`, 222-line
  fn). Glyph refinement: `layer1_geometry/power_glyph_refine.py` (`refine_glyph_pierce` 370
  lines), `glyph_reface`, `pwr_flag_unstack`, `pwr_flag_naming`. Ship-only flag turns
  (`turn_stacked_flags`, `turn_flags_off_own_pin`) are passed by the bridge.
- ERC strap handling (SR-3262): `sch/pwr_flag_pin_map.py:build_pro_with_flag_straps` writes the
  `.kicad_pro` `erc.pin_map` with the bidirectional/power_out pair cleared. Authoring calls it
  and reports `erc_flag_straps`.
- Support pins (#743): `core/authoring/sch/support_pins.py` says why a pin is passive (bootstrap,
  compensation, soft start, unknown), `analysis/analysis/support_pins.py` checks its wiring, and
  `sch/support_pin_notes.py` writes the note after layout. Authoring calls them through
  `support_pin_check.py` and reports `support_pins`; a sheet with no finding is not touched.
- Wiring checks (#868): `analysis/analysis/bus_lines.py` and `part_wiring.py` read an annotated
  net graph. `authoring/authoring/wiring_checks.py` gives them the pin functions of an MCU and
  the graph of a spec, and runs the spec's polarity rules on a schematic; `verify`,
  `enhanced_erc_report` and `check_spec` call it. Nothing they find changes an emitted file.

#### Serialize

`sch_gd/serialize.py` (126 lines) is a façade over:
- `serialize_emit.serialize`: 228 lines, 31 parameters, implemented by a `_SerializePass` class
- `serialize_frame`: paper ladder, centering, title strips
- `serialize_glyphs` (1,375 lines): pierced-glyph and stub relocation
- `serialize_annotations` (1,184 lines): field placement. `_AnnotationPass._value_fallback` is
  284 lines.
- `serialize_grid`

It reuses `sch/emit.py` element emitters. `gd_bridge._ser_to` turns on the ship-frame-only flags
`horizontal_fields`, `destack_escape_rings`, `omit_invented_titles`, `collapse_point_wires` and
`turn_*`. **Selection never scores these**: they are ship-only by design, and
`ship_lethal_guard` exists to catch what they change.

#### Lock file (edit preservation) and reuse cache

- `lockfile.py` (356 lines) writes `<name>.kicad_mcp.lock.json` with per-ref last-emitted
  position and hash, mirrors, frame and `netlist_hash`. A ref whose current position hash differs
  from its last-emitted hash counts as user-moved and is preserved.
- `gd_bridge` applies the lock **after** the pipeline. `_gd_lock_pins` and
  `_lock_pins_minus_respec` (SR-3278: a changed spec pose outranks the lock) decide the pins.
  `_gd_apply_lock_pins` re-poses. `_square_and_repair` then runs `square_dragged_wires`,
  `stitch_stacked_pins`, `reroute_off_moved_pins`, `_gd_repair_reposed_wires`,
  `reroute_stub_rakes`, `reattach_labels` and `unseat_from_foreign_wires`
  (`sch/lock_wire_square.py`, `lock_rake_reroute.py` 584 lines, …).
- The bridge never passes `pinned_refs` into `run_on_spec`: the only mentions in gd_bridge are
  l.374/382. Its docstring says "The pipeline itself does not yet plan around a pin — see
  SR-720". This is why SR-3656/3659 exist: a re-pose could open a net, and it is now refused
  under `strict_net_merge`.
- `sch/sheet_reuse.py` (400 lines, SR-3275) writes `<sheet>.kicad_mcp.reuse.json`.
  - **kept**: the file key matches and the on-disk sha matches, so the recorded result is returned.
  - **pinned**: the run key matches, so `_run_once` runs under the recorded combo with no
    selection, rescue or ship guard (`pinned_build`).
  - **searched**: anything else.
  - The keys hash the spec (minus `board`, `pcb_at_mm` and `pcb_rotation_deg`), lever defaults,
    every `silkrein` package source digest and version, symbol libraries, env switches and
    `PYTHONHASHSEED`. Any source edit or a server restart without a fixed seed invalidates them.
- `reuse_schematic=True` (authoring `_reuse_decision`) is a separate, whole-sheet reuse keyed on
  `netlist_hash` plus `reuse_pose.verdict`. It keeps the sheet of either engine; one it cannot
  keep goes to the engine `sheet_layout` picks (`rule_sheet_stage.single_sheet`).

#### Hierarchy and partitioning

- `sch/hierarchy.py:build_multi_sheet_project` is 346 lines. It:
  - partitions parts by `PartSpec.sheet` (`_partition_by_sheet`)
  - narrows the spec per sheet (`_subset_spec_dict_for_sheet`, `_narrow_net_endpoints`)
  - computes cross-sheet nets and PWR_FLAG overrides
  - runs `build_sch` per sub-sheet with `hierarchical_nets`/`global_nets`/`instance_path`
  - emits the root sheet itself (`_build_root_sch`, `root_wires.plan_root_wires`)
- The header docstring is stale: it still says "Out of scope: nested hierarchies…".
- Partitioning happens before that, in authoring `_plan_sheets`:
  - `sch/partition.py` is a part-count pack threshold with Louvain subsystem and rule-based role
    inference.
  - `sch/cluster_sheet_planner.py` is a real-estate split. LIMITATIONS.md, "Known 4b-1
    limitations", says it uses **legacy `Cluster.pack` dims, not sch_gd's layout**: a density
    proxy kept because blind judges preferred it. SR-2460 is open to size it on sch_gd's own overflow signal.
- Inside one sheet, Layer 3 `grouping.py` reuses `subsystem_inference` for blocks.

#### Legacy engine status

`engine="legacy"` is **gone**:
- `sch/entry.py:check_engine` raises `REMOVED_ENGINE_MESSAGE`. The decision note is
  `design/legacy_engine_decision_2026-09-23.md` (SR-1672 → SR-1727/1732), and the 3,520-line
  `legacy_emit.build_sch` was deleted.
- `engine` survives only as `"auto"`, which equals `"sch_gd"`.

Leftovers are still present. A reachability walk from every non-schematic module plus the
`schematic_*` tools, with `sch_writer` excluded as a shim, finds **17 modules and 4,387 lines not
reachable from product code**:
- `sch/cluster_autoplacer.py` (983): imported by 1 test only
- `sch/label_drc.py` (401)
- `sch/body_crossing_repair.py` (373)
- `sch/label_endpoint.py` (314)
- `sch/net_emission.py` (286)
- `sch/obstacle_pool_debug.py` (274)
- `sch/net_label_reconcile.py` (274)
- `sch/routing.py` (219)
- `sch/label_direction.py` (160)
- `sch/post_emit_cleanup.py` (158)
- `sch/label_detour.py` (144)
- `sch/caption_attribution.py` (133)
- `sch/boundary_score_overlay.py` (116)
- `sch_gd/pipeline.py` (45)
- the test-only verifiers `verification/on_grid.py` and `flag_attach.py`
- `sch_writer.py` itself (291)

`sch_writer.py` has become a re-export shim, roughly 60 import lines of legacy helpers. Its
docstring still describes the "Phase 4b-2" force-directed L-router writer. 21 test files import
it, some for private legacy names (`_place_parts`, `_drc_place_labels`, `_label_clear_endpoint`,
`_replace_body_crossing_wires_with_labels`). Because `silkrein.authoring.authoring/__init__.py`
imports `build_sch` from it, these dead modules are still **loaded** at server import time.
`design/architecture_schematic_pipeline.md` still documents the legacy `build_sch` flow with its
`use_trace_solver`/`honor_spec_positions` flags, and LIMITATIONS.md, "Known 4b-1
limitations", still says multi-unit is "legacy engine only".

#### Edit tools for existing sheets

These are S-expression edits, never IPC. Each writes only after kicad-cli oracles agree.
- `schematic_edit.py` (1069 lines, SR-1537): `move/rotate/mirror_symbol`. Model:
  `schematic_edit_model.py`, which handles pin world coordinates, the net model and a small
  re-router (`_route_pins`). Verify: `schematic_edit_verify.verify_edit` runs before and after
  on throwaway project copies. It produces:
  - a `netlist` partition compare, which **gates**: every pin keeps its partners and declared
    names are kept
  - an `erc_delta` (added/removed, `library_config` split out)
  - a `lex_delta` from `score_schematic`

  `schematic_edit_drawing.finish_drawing` runs before that: it places the captions of the edited
  part anew when one landed on something, and names the LETHAL / HARD findings the edit adds.
  Where no clean wire exists, `schematic_edit_places.place_fallback` puts the label or power
  symbol at a free place round the pin, also for `connect_pins`, and `free_carried` does so for a
  supply symbol that rode along and collided; `schematic_edit_names` keeps the name of a turned
  supply symbol off its arrow.
- `schematic_circuit_edit.py` (695 lines, SR-2583): `add_part`, `remove_part`, `connect_pins`.
  - It uses text splicing (`schematic_splice.py`) so a brownfield file's untouched bytes survive.
  - `schematic_circuit_hier.py` resolves instance paths and `schematic_circuit_route.py` draws
    the new wire.
  - `schematic_circuit_verify.py` inverts the gate: the edit is written only if kicad-cli's
    netlist equals the partition the tool *meant*.
- `schematic_rename_net.py` + `schematic_rename_project.py` (name carriers across sheets) +
  `schematic_rename_power.py` (glyph swap) + `schematic_rename_verify.py` (multi-file
  all-or-nothing). This is SR-2603/2659.
- `schematic_inspect.py` (read-only `score_schematic`, `describe_schematic_region`) and
  `schematic_refine.py` (`refine_region`: re-orients labels and glyphs in a bbox and returns
  the lex delta).

### 4.4 Key data structures

- **Input**: the JSON dict spec. `build_sch` refuses a `CircuitSpec` because sch_gd reads
  `_lib_symbols` and the `place`/`draw`/motif hints off the dict. `parse_spec(strict=False)` →
  `core.authoring.pcb.spec_model.{CircuitSpec, PartSpec, NetSpec}` is re-derived inside.
- **`parts.authoring.sch.symbol_catalog.SymbolCatalog`**: pins, bodies, units per lib_id. It runs
  under `symbol_text.symbol_snapshot()` for the whole `run_on_spec`.
- **`sch_gd/ir.py`** (437 lines):
  - `LayoutPlan`, `Block`, `SepConstraint`, `AlignConstraint` (Layer 3 output)
  - `LocalLayout` (template output)
  - **`Geometry`**: `part_poses`, `wires: [WireSeg]`, `labels: [LabelGlyph]`,
    `power_symbols: [PowerSym]`, `no_connects`, `annotation_hints`, `hex_label_nets`,
    `flag_keepouts`, claimed `draw` nets. This is what is serialized and scored.
  - `BusRun`
  - `NetGraph` is still a stub: `fanout`/`nets_of` raise `NotImplementedError` with
    `TODO(step4/5)`. It is imported in glue but not exercised.
- **`glue_result.RunResult`**: `positions`, `ref_bboxes`, `net_render`, `counts`, `geometry`,
  whitespace terms, `score: BoundaryScore`, `legibility`, `diag: Diagnostics`, `parts`,
  `catalog`, `net_intent`, `driven_power_nets`, `lever_selection`, `work`, …
- **`sch/obstacle_pool.ObstaclePool`** (`Obstacle`, `Kind`, `Mutability`) → **`BoundaryScore`**
  (tiered violations, `lex_tuple()`).
- **`layer0_invariants.Evaluation`** = `InvariantReport` + `LegibilityScore`.
- **Lever combo**: a `dict[str, bool|…]` of `_run_once` kwargs. **`Lever`** declarations live in
  `registry_levers`.
- **Sidecars**: `Lock`/`LockEntry` (`lockfile`) and the reuse record (`sheet_reuse`).
- **`build_sch` result dict**: `ok, path, part_count, net_count, sheet_uuid, lock_path,
  preserved_refs, placed_refs, layer2, lever_selection, netlist_partition, work_bound`, and
  reuse keys.

### 4.5 Interfaces with other packages

- **Imports out** (222 import statements, all to core/parts):
  - `parts.authoring.pcb.footprint_registry` (47; `default_symbol_for`, a PCB-side registry used
    for symbol choice)
  - `core.authoring.pcb.spec_model` (44)
  - `parts.authoring.pcb.spec_parse` (24)
  - `core.authoring.sch.net_roles` (22)
  - `parts.authoring.sch.symbol_catalog` (20)
  - `core.sexpr` (12)
  - `core.authoring.sch.pin_roles` (11)
  - `core.cli` (5, kicad-cli)
  - `core.authoring.netlist_partition` (5)
  - `core.legacy_schematic` (1)
- **Imported by**: authoring (about 14 modules) and the server (4 modules). There are **0 layer
  crossings** today.
- **Soft coupling to watch**:
  - authoring reaches private `_`-prefixed names (`spec_schematic_identity.py`,
    `project_builder_stages.py` `_sheet_uuid_for`, `_compute_half_extents`;
    `glue._run_once`/`_serialized_lex` are imported by 2 files each).
  - The MCP surface's lever validation depends on `inspect.signature(glue._run_once)`, so every
    new `_run_once` kwarg becomes a public `sch_gd_levers` name.
- `pcb_to_spec` stays in authoring (`authoring/sch_gd/__init__.py`) because it needs route's KRT
  parser. Golden and corpus readers locate `kicad_mcp/tests/` by walking up from the module
  (`verification/golden.py` l.79-81), so the package is not self-contained for tests.

### 4.6 Weak spots and candidate next fixes

**Size (verified with `.github/size_ratchet.py`).** `--report` lists **no** schematic offenders:
0 functions ≥400 code lines and 0 modules ≥1,500 repo-wide except `em/openems/server.py`. Many
pieces sit just under the line, and they are where the next feature will hit the ratchet:
- Modules:
  - `sch_gd/glue_stages_labels.py`: 1,493
  - `sch/pair_classify.py`: 1,492
  - `layer1_geometry/routing.py`: 1,482
  - `layer1_geometry/wire_cleanup.py`: 1,454
  - `serialize_glyphs.py`: 1,375
  - `glue_stages_hygiene.py`: 1,352
  - `glue_stages_place.py`: 1,342
  - `power_glyph_refine.py`: 1,312
- Functions (code lines, docstring excluded):
  - `glue._run_once`: 376
  - `layer2_templates/comb._comb_replace_decaps`: 374
  - `power_glyph_refine.refine_glyph_pierce`: 370
  - `sch/obstacle_pool_from_geometry.build_pool_from_geometry`: 365
  - `sch/obstacle_pool_parser_register._register_symbol`: 355
  - `sch/hierarchy.build_multi_sheet_project`: 346
  - `sch/boundary_score_pool.score_pool`: 325
  - `trace_solver/trace_lines_emitter.emit_wire_segments`: 318
  - `multi_channel_repeat._apply_multi_channel_repeat`: 315
  - `glue_stages_hygiene._stage_wire_hygiene`: 313

**Knob proliferation (verified).**
- `_run_once` has **70 parameters**. Defaults: 43 `False`, 12 `True`, 9 `None`. Each is
  simultaneously a lever, a mechanism flag and a public `sch_gd_levers` name.
- The phrase "byte-identical" appears **297 times** in sch_gd. Almost every feature lands
  default-off to keep goldens, so the space of untested flag combinations grows with each one.
- Three `locals()`-capture re-entries in `_run_once` exist to keep these flags forwarded.
- *Next fix (inference)*: separate context, levers and ship-only flags into distinct option
  objects, and retire flags that have been default-on or default-off long enough.

**Two scoring frames and four ship judges (verified).**
- Candidate-frame lex, final-frame diagnose lex, ship-frame production lex, the SR-126 guard,
  the SR-1596/1692 lethal floor and the SR-2209 ship-lethal guard all exist because the
  in-memory pool and the serialized sheet disagree, and because ship-only flags run after
  selection.
- *Next fix (inference)*: make the pool and the ship-only transforms part of the scored frame, so
  that selection sees what ships. The guards could then collapse.

**Cost (verified).**
- 82 % of build CPU is lever selection (`sheet_reuse.py` docstring).
- The full gate train is about 59 min wall and registry-bound (`scripts/sch_gd_gate_train.sh`
  header; tps546c23 alone takes 21 min). 19 heavy rows run only weekly (`tests/_sch_gd_heavy.py`).
- **529 of 1,382** test files under `kicad_mcp/tests/` import schematic modules.
- LIMITATIONS.md records 15.3 h unsplit vs 94 min split on rp2040_min.
- Budgets are wall-clock and so non-reproducible (SR-3277).

**Lock is post-hoc (verified).** The pipeline never sees `pinned_refs` from the bridge. Instead
the lock re-pose is followed by 7 repair passes, and an open is refused rather than repaired
(SR-3656). *Next fix*: SR-720, which plans around pinned parts inside `_run_once`.

**Unfinished Layer-0/IR terms (verified TODOs; 12 TODO markers in the package, 0 FIXME/HACK).**
- `legibility.py` crossing and bend weights are 0 and their counts are hard-coded to 0.
- `ir.NetGraph` is a stub.
- `layer1_geometry/routing.py` l.617 and `placement.py` l.485 carry `TODO(step8-glue)`.
- glue.py's own module docstring still says templates/Louvain are "not yet" wired, which is
  stale: stages 2 and 5 do both.

**Dead and stale legacy surface (verified, §3.9).** About 4.4k unreachable lines, kept alive by
the `sch_writer` shim and private-name test imports, and loaded at import. Stale docs:
- `sch_writer.py` docstring
- `design/architecture_schematic_pipeline.md`
- `hierarchy.py` header
- LIMITATIONS.md, "Known 4b-1 limitations" (multi-unit "legacy engine only", annotations "on BOTH engines")

*Next fix*: migrate the 21 test importers to `sch.entry.build_sch`, delete the shim and the 17
modules, and rewrite the architecture doc.

**Sheet planner uses legacy dims (verified, LIMITATIONS.md, "Known 4b-1 limitations").** It can emit 1-part pages.
SR-2460 is open.

**Known reds and goldens (verified in `.github/ci_deselect.py`).**
- `STATIC_DESELECT` is **empty**, but its comment history runs to about 1,590 lines (l.111-1699)
  of resolved entries. Trimming that is cheap.
- Live schematic deselects:
  - `GOLDEN_GAP_TESTS`: 4 corpus gates (`test_emit_golden_fast`, `test_corpus_lethal_hard_floor`,
    `test_corpus_cross_net_power_symbol_floor`, `test_registry_selects_recorded_combo`), applied
    per fixture to fixtures without a committed `.canon.sch`. 101 canon goldens and 101
    combo.json files are committed against 104 corpus fixtures, so a few are still
    gapped *(inference: the exact gap set also depends on `list_fixtures` tiering)*.
  - `KICAD_DRIFT_DESELECT` (pinned KiCad 10.0.0) has schematic rows:
    `test_emit_golden_fast[tl431_shunt_ref]`, `test_selection_golden_slow[tl431_shunt_ref]`,
    `test_rail_value_slot_2387[flasher_astable]` and
    `test_rename_power_net_2659::test_custom_rail_and_ground_round_trip`.
- The module docstring warns that `@slow` registry combo-lock entries are verified only by the
  heavy lanes.

**Determinism caveats (verified).**
- `solve_layout` is node-order-sensitive. Production stays deterministic only through
  `canonicalize_spec_order` (SR-832 note).
- The reuse key includes `PYTHONHASHSEED` because soft geometry "is not proven
  seed-independent".

**Suggested order (inference from the above):**
1. Delete the legacy shim and dead modules, and fix the stale docs. This is cheap, removes about
   4.4k lines, and lowers import cost.
2. Split `_run_once` options into context, lever and ship objects before the next lever lands.
3. Fold the ship-only transforms into the scored frame, then simplify the guards.
4. SR-720: lock-aware placement.
5. SR-2460: sheet planner on sch_gd dims.
6. Implement the crossing and bend legibility terms, or remove them.

---

## 5. Layout and fab (L2)


Snapshot reviewed 2026-12-16. "Verified" means read in the tree or measured with a command.
"Inference" is marked as such. Paths are relative to the repo root. `L/` stands for
`packages/silkrein-layout/src/silkrein/layout/` and `F/` for `packages/silkrein-fab/src/silkrein/fab/`.

Sizes: layout has 122 `.py` files and 49,406 lines. Fab has 26 `.py` files and 14,213 lines.
Every old `kicad_mcp/kicad_mcp/<name>.py` is a 10-line alias that does
`sys.modules[__name__] = <moved module>`. For example, `kicad_mcp/kicad_mcp/manufacturing.py`
aliases `silkrein.fab.manufacturing`.

---

### 5.1 silkrein-layout

#### Purpose

`silkrein-layout` turns a parsed `CircuitSpec` into a `.kicad_pcb` file by writing
S-expressions directly. It does not use netlist import or pcbnew. It owns:
- the deterministic board placer that decides where each footprint goes
- the datasheet "layout recipe" system that biases placement and stamps fixed copper
- a set of read-only rulers and reports over a written board (craft, legality, channels, BGA escape, DFT)
- the two board↔schematic sync passes

It sits at L2. It may import `core`, `parts`, `analysis` and `route`. It is imported by fab,
authoring and the server.

#### Entry points actually used (verified by grep)

**From `silkrein-authoring` (`build_project`):**
- `L/authoring/pcb_writer.py:build_pcb` and `CircuitSpec` (re-exported), called from
  `packages/silkrein-authoring/.../project_builder_stages.py:64-79`.
- `L/authoring/net_settings.py:_board_net_settings`, `_routing_dru_blocks` and
  `length_class_netclass_patch`. Two of these are private names imported across a package boundary.
- `L/authoring/netclass_fit.py:netclass_fit_report`, `note_netclass_fit` and `hoist_netclass_reports`.
- `L/authoring/pcb/bga_escape_build.py:hoist_bga_escape` and `note_bga_escape`.
- `L/authoring/pcb/schematic_parity_sync.py:sync_board_to_spec` and `sync_board_to_schematic`
  (`project_builder_stages.py:797,822`).
- `L/authoring/isolation_rules.py:verify_isolation_emitted` and `isolation_netclass_patch`.
- The recipes path in `project_builder_recipes.py:446-467` calls `recipes.select_library_recipes`,
  then `recipes/compiler.py:compile_recipes`, then
  `pcb/considerations_objective.py` and `pcb/intent_objective.py:build_intent_plan`
  (`BoardPlacerConfig` objectives).
- `recipe_stamps.py` makes about 17 calls to `recipes.generate_*` (return/sense/thermal vias,
  via-in-pad fanout, hot-loop escape wiring, inner links, pin-escape stubs, wide-net escapes) and to
  `pcb/route_feedback.py:refine_pcb_by_routability`.
- `board_verdict_first.py` calls `pcb/board_emit.py:board_outline_verdict` and `pcb/clearance_rules`.

**From the MCP tools (`packages/silkrein/src/silkrein/server/tools/`):**
- `placement.py` defines these tools:
  - `place_board` → `pcb/board_placer.place_board`, plus `outline_fit` and `placer_keepouts`
  - `grade_layout_recipe` and `grade_route_layout` → `recipes`
  - `grade_datasheet_placement`, `place_to_match_datasheet` and `extract_datasheet_layout`
    → `recipes/datasheet_*`
  - `grade_layout_considerations` → `recipes/considerations_report.grade_considerations`
  - `place_by_rules` → authoring's `place_best`
  - `route_feedback` → `pcb/route_feedback` and `route_feedback_quench` (the loop; its parts are
    `quench_board` and `quench_copper`, which read the board, `quench_moves`, the search, and
    `quench_legality` with `quench_clearance`, `quench_shapes` (the real outlines) and
    `quench_kernels`, the rules, which are SilkRein's reading of KiCad's. KiCad has the last
    word: `route_feedback_quench` has DRC grade each new placement before it is routed, puts
    back the parts a new error names, and `route_feedback_accept` refuses a routed round
    whose placement makes an error, of any kind and between any parts, that the best board so
    far does not have)
  - `describe_placement_context`, `check_placement`, `report_placement_channels`,
    `report_board_craft` and `report_bga_escape`
- `router_brief.py` defines `export_router_brief` (#1054); the work is in
  `silkrein.layout.authoring.pcb.router_brief`
- `fab.py` defines these tools:
  - `dft_coverage`, `plan_test_points` and `validate_against_fab`, imported in `mcp_app.py:121-131`
    from `pcb/dft` and `pcb/assembly_review`
  - `audit_assembly_marks` → `pcb/orientation_audit`
- `board_sync.py:sync_board_to_schematic` → `pcb/board_schematic_sync`.
- `routing.py` uses `pcb/board_net_names.absent_net_names` and `pcb/bga_escape.LayoutEscapePlanner`.
- `analysis.py` and `authoring.py` use `pcb_writer.parse_spec`, `PourStyle` and `isolation_rules`.

**Stackup recommendation is not in layout.** `recommend_stackup` lives in
`silkrein.authoring.authoring.stackup_recommend` (verified: `tools/fab.py:125`).

#### How it works, end to end

**A. Board emission: `build_pcb` (`L/authoring/pcb/board_emit.py`, 1,219 lines).**
`pcb_writer.py` (249 lines) is now only a re-export surface. SR-604 split a 5,570-line file into
`pcb/*` along a dependency DAG: spec_model → footprint_catalog → footprint_registry → emit_geom →
sexpr_emit → spec_parse → silk_labels → outline → zones → stitching → board_features → board_emit.
Some of those modules now live in core or parts.

`build_pcb` (179 lines, l.97) runs two halves.

1. **`_pcb_plan`** (SR-3447) does the parse, place and outline work:
   1. `_pcb_load_circuit` and `_pcb_drop_unregistered` load the circuit. With
      `strict_footprints=True` an unregistered footprint raises `UnregisteredFootprintError`
      before anything is written. With `False` the part is dropped and reported in `skipped_parts`.
   2. `parts.authoring.pcb.pin_pad_map.resolve_pin_pads` binds symbol pins to pads (SR-1922).
   3. **Stack guard (SR-1794).** `stacked_guard.resolve_stacked_default` notices parts that would
      land on the (100, 50) default and runs the placer for those parts only. Parts with a distinct
      position are held as anchors. The guard reports `placement["auto_placed"]` and adds a warning.
   4. **Held poses (SR-3279).** `explicit_pose_hold.hold_explicit_poses` turns `pcb_at_mm` and
      `pcb_rotation_deg` into hard constraints. `check_held_poses` then records
      `held_explicit_pose`, and `pose_override.note_overridden_poses` warns when the placer moved one.
   5. **`_pcb_place`** (l.979) runs only when placement is on:
      1. It loads the `{project}.constraints.json` sidecar (Phase 16 A1) and merges recipe anchors
         under it; the sidecar wins.
      2. It calls `default_placer.place_default`: the floorplan (`pcb/floorplan/`) on a board with a
         size when nobody chose a placer, else the cascade, `board_placer.place_board` (#162).
      3. It records `board_score`, HPWL before and after, and decoupler-distance warnings (SR-2564).
      4. It judges legality on the placed parts with `outline_fit.placement_legality`, using the
         clearance KiCad's DRC will apply (`clearance_rules.for_board`, SR-2031) and the
         no-connect net names (SR-2448).
      5. It applies the keep-out verdict (SR-3528) and recentres on the page unless an outline,
         locks or a rule area pins the coordinates.
   6. `_pcb_net_tables` and `_pcb_outline` follow. An Edge.Cuts rectangle is drawn around the pad
      bbox plus a margin, or the requested `board.size_mm` / `outline_polygon` is used.
   7. `outline_fit.check_outline_fit` checks a requested outline against the placed parts
      (SR-1899/1914). KiCad DRC has no "footprint off board" check, so this is the only one.
2. **The emit half** writes the file:
   1. `_pcb_fiducials_and_stackup` resolves the stackup and impedance-solved stackup and writes the
      `(layers)` and `(setup)` blocks.
   2. `_pcb_header_lines` writes the header.
   3. `_pcb_pours` writes the pieces that `zones.py` (1,082 lines) and `stitching.py` (877 lines)
      generate:
      - GND and power planes, and recipe pour specs
      - GND stitching, with the `"grid"` or `"targeted"` style from `stitch_placement.py` (SR-1902)
      - wide-net vias
   4. `_pcb_footprint_lines` writes the footprints through `sexpr_emit` (362 lines), plus silk pin
      labels, switcher and recipe keep-outs, and fiducials.
   5. `_pcb_result` builds the result. UUIDs are UUIDv5-seeded, so the output is deterministic.
   6. With `emit_project=True` a matching `.kicad_pro` is written (SR-1202). `build_project`
      passes `False` and writes its own `.kicad_pro`, using `net_settings._board_net_settings`
      and `_routing_dru_blocks`.

**Net classes.**
- `_net_taxonomy.py` buckets signal nets.
- `net_settings.py` (619 lines) builds `.kicad_pro` net settings and the routing `.kicad_dru`,
  including length-class and diff-pair blocks.
- `netclass_fit.py` (SR-2565) scales the JLC-tuned class templates to the chosen fab profile and
  reports pad conflicts.
- `isolation_rules.py` (939 lines, SR-750) derives creepage and clearance per isolation domain pair
  into netclass-conditioned DRU rules.

**B. The cascade** (`pcb/board_placer.py`, a 201-line re-export facade). `pcb/default_placer.py` says
when it places a board and when the floorplan does.
The real entry is `placer_cascade.py:place_board` (l.1347). It runs these steps in order:

1. **Underside decaps (SR-2564).** `_place_with_underside` → `decap_underside*.py` puts the caps
   of an area-array ball on B.Cu under that ball.
2. **Optional trials.** These re-enter `place_board` one level deep:
   - `_cluster_rotation_search` (SR-596)
   - `_loop_orient_search` (SR-1404/1511, per-recipe opt-in)
3. **The loop.** `SideFirst` (SR-3519, enclosure flips) wraps it. Each iteration first tries the
   config's own strategy, then falls back to the cascade with `global_place=False` (SR-1914,
   `_keep_or_fall_back`). Each try runs `_CascadePass` through these stages:
   1. `setup` resolves anchors and constraints and computes courtyards.
   2. `partition` splits connectors from interior parts and ranks power flow (`power_flow.py`).
   3. `seed` either runs force-directed global placement (`placer_global._global_place_adaptive`,
      `force_directed.py`) or runs cascade steps B–E:
      - cluster by `subsystem` (`placer_cluster`)
      - shelf-pack the clusters (`_pack_interior`)
      - order the clusters by signal flow
      - snap decouplers to their IC pin (`_snap_decouplers`; `decap_infer.py` handles undeclared bypass caps)
   4. `companions` places relative anchors (`placer_rel_anchor._RelAnchorPass`), then the output
      and input cap rows, half-bridges, FB dividers, pull-ups, orphan tuck
      (`placer_companions.py`, 1,143 lines) and backside parts.
   5. `legalize` pins the hard anchors, runs `placer_legalize._legalize` (push-apart), and seats
      crystals and oscillators at their IC pin pair (`crystal_seat.seat_oscillators` and
      `legalize_with_preseat`, SR-2848; a crystal that gets closer may cost 2 % of HPWL, #42). It
      then snaps to grid with courtyard repair (`_snap_to_grid_keeping_courtyards`).
   6. `outline_refine` fits the outline and runs the opt-in Pass G hill-climb
      (`placer_refine._refine`). The climb takes moves only when `BoardScore.lex_tuple` decreases
      and never trades up a tier.
   7. `resnap` re-seats the output and input caps and pull-ups on the settled converter.
   8. `guards` runs the pad-short guard, the half-bridge clearance nudge and enclosure heights.
   9. `cascade_reseat` ([gchen19/SilkRein#162](https://github.com/gchen19/SilkRein/issues/162), opt-in) runs next.
   10. `cascade_guard` (SR-3528 keep-outs) runs last and has the final word.
4. **Scoring.** `board_score.score_board` (252-line function) produces tiered `Violation` lists in
   this order: `constraint_violations` > `courtyard_overlaps` > `off_board_parts` >
   `keepout_violations`, with HPWL last.

`BoardPlacement.apply_to(circuit)` writes the result into each part's `pcb_at_mm` and
`pcb_rotation_deg`.

Separate placement-adjacent pieces:
- `placement_portfolio.py` (SR-1453) is the real candidate portfolio.
- `route_feedback*.py` closes the placement↔routing loop through KRT `diagnose_routability`.
- `routability_oracle.py` (Phase 18/19) is the KRT-backed oracle.

**C. Layout recipes** (`L/authoring/recipes/`; 32 JSON files in `library/`, plus 3 in `library/intent/`).
- **Schema.** `schema.py:LayoutRecipe` is keyed by pin function (PMID, SW, BTST…). It holds
  `Companion`, `WideNet`, `Keepout`, `PourSpec`, `GuardRing`, `Electricals` and
  `LayoutConsideration` entries.
- **Pipeline:**
  1. `select_library_recipes(circuit)` picks recipes.
  2. `binder.bind_recipe` resolves them to `BoundRecipe` (real refs and nets) through the netgraph
     classifier.
  3. `compiler.compile_recipes` returns `CompiledRecipes`: relative-placement `Constraint`s, pour
     specs, width overrides, wide-via specs, keep-outs and placement modes.
  4. Those feed `build_pcb(extra_constraints=…, pour_specs=…, recipe_keepouts=…)`.
  5. After emit, the `hot_loop*.py` generators (about 11 modules) build `FixedWire` and `FixedVia`
     items (types from `route.autorouter.dsn_si`). `route.autorouter.fixed_wiring.stamp_fixed_wiring_file`
     stamps them.
- **Graders.** There are at least six:
  - `grader.grade_recipe_compliance`: hot-loop inductance and companion proximity (D6)
  - `route_grader`: route-level checks
  - `considerations_grader.score_layout_considerations`: rule-primary
  - `datasheet_intent.score_datasheet_intent`
  - `datasheet_placement` and `placement_suite`: M1–M4 resemblance
  - `ground_truth_runner`: rubric JSON
- `considerations_derive.py` derives considerations from what a recipe already declares (SR-1014).

**D. Board reports (read-only, over a written `.kicad_pcb`).**
- `placement_context.py` is what an agent needs before placing, from the spec alone.
- `placement_check.py:check_placement` reports courtyard overlaps and shorts.
- `placement_channels.py` counts tracks per gap.
- `board_craft.py:report_board_craft` (SR-2545) runs five located rulers: decoupling, track angles,
  vias under parts, fanout, and signals on planes.
- `bga_escape.py:report_bga_escape` (SR-2550) checks dogbone, via-in-pad and channel-fit
  arithmetic per area array and net class against the board's rules. `bga_escape_build` copies the
  same verdict into the `build_project` result.
- `router_brief/` (#1054) measures a placed board for somebody who writes or picks a router:
  `view.py` reads it once, `sets.py`, `access.py` (pad exits) and `cuts.py` (congestion) compute
  the information sets, `problem.py` writes the board as plain numbers. Backtest and agent pilot:
  `experiments/router_brief_1054`.
- `dft.py` (1,016 lines) handles `dft_coverage`, `plan_test_points` and `insert_test_points`.
- `assembly_review.validate_against_fab` wraps the core validator and adds stencil and test
  coverage (SR-3087).
- `orientation_audit` and `orientation_silk` check polarity marks; `orientation_position` checks
  that the mark is at pin 1 or the cathode.

**E. Schematic↔board sync.**
- `schematic_parity_sync.py` (SR-1797) is the build's own tail. It copies symbol fields onto the
  footprints and names the pads of one-pin nets as `unconnected-(…)`. It never renames a net.
- `board_schematic_sync.py` (SR-2582) carries a schematic edited outside the build to the board:
  fields, DNP attributes and pad nets. It grades the result in a staged copy with a DRC delta and
  refuses on `missing_footprint`, `sheet_mismatch` or `unverifiable`.

#### Key data structures
- `CircuitSpec`, `PartSpec`, `NetSpec` (`core/authoring/pcb/spec_model.py`) and `BoardSpec`
  (`core/authoring/board_spec.py`). These are owned by core, not layout.
- `BoardPlacerConfig` (`placer_types.py:53`): a 347-line dataclass with about 71 annotated
  fields. It is the single "strategy seam".
- `BoardPlacement` holds `positions`, `rotations`, `outline_bbox`, `score`, `report`,
  `backside_refs` and `back_posed_refs`, plus `.apply_to`.
- `BoardScore` and `Violation` (`board_score.py`).
- `_BoardPlan` is the NamedTuple handed between the plan and emit halves of `build_pcb`.
- `Constraints` and `Constraint` (`core/constraints.py`): the shared sidecar model for IPC,
  placer and recipes.
- `LayoutRecipe`, `BoundRecipe`/`BoundCompanion`, and `CompiledRecipes`.
- `BoardProbeGeometry` and `TestPointProposal` (dft), and `PlacedBoard` and `ViaSite` (bga_escape).

#### Interfaces and layer crossings
- `python3 .github/layer_ratchet.py --report` reports **0 disallowed crossings** across all 11
  packages (5,475 internal edges).
- Imports out of layout, counted by `from|import` lines: `core` 165, `analysis` 66, `parts` 51,
  `route` 29.
- The route dependency is almost entirely `dsn_si.FixedWire`/`FixedVia` plus `fixed_wiring` (the
  hot-loop stamps), and `routability` (KRT `diagnose_routability`) for `route_feedback`,
  `routability_oracle` and `placement_portfolio`.
- **Private names cross package boundaries (verified):**
  - The server imports `_ANCHOR_PAD_COUNT`, `_LIBRARY_DIR`, `_emit_keepout_zone`,
    `_as_kicad_stores`, `_NOT_MIRRORED`, `_parse_footprint_placements` and `_has_pad_short`.
  - Authoring imports `_board_net_settings` and `_routing_dru_blocks`.
  - Layout imports `route.autorouter.engines._count_copper` and `routability._version_tuple`.
  - The layer ratchet counts packages, not underscore names, so none of this is gated.

#### Weak spots and candidate next fixes

**Verified facts:**
1. **Size ratchet.** `python3 .github/size_ratchet.py --report` reports no layout or fab offender.
   The only repo offender is `em/openems/server.py` at 1,579 lines. Several layout files sit just
   under the thresholds (function ≥400, module ≥1500), so the next feature touching them will trip
   CI:
   - `recipes/grader.py`: 1,499 lines, one line below the module limit.
   - `pcb/placer_cascade.py`: 1,462 lines.
   - `stitching.py:_generate_switcher_keepout_zones`: 395 lines, five below the function limit.
   - `generate_inner_links` in `hot_loop_inner_link.py`: 329 lines.
   
   **Classes are not functions to the ratchet.** `_CascadePass` is 819 lines,
   `placer_rel_anchor._RelAnchorPass` is 574 lines, and `BoardPlacerConfig` is 347 lines. Their
   methods are each under 400, so the ratchet does not see the class.
2. **`BoardPlacerConfig` sprawl.** It has about 71 fields. Many opt-in arms are stated to be
   default-off to keep output byte-identical: cluster rotation, loop orient, refine, infer
   connectors and decouples, `cascade_reseat`, and global placement. The combination space is
   untested by construction. That last point is inference; the measured per-board split is in
   `board_emit.py:1040-1047` for `infer_connectors`.
3. **Overlapping legality checkers.** All of these judge "is this placement legal":
   - `board_score` tiers
   - `outline_fit.placement_legality` (982-line module)
   - `pad_clash` (SR-2009)
   - `clearance_rules` (SR-2031)
   - `placement_check` (SR-1892)
   - `placer_keepouts` (SR-3528)
   
   Each was added as a patch for a gap the previous one missed, as their docstrings say.
   Consolidating them into one legality model is a refactor candidate.
4. **Overlapping placement graders.** At least six recipe and placement graders exist (listed in
   1.3 C). The `datasheet_placement` single-angle oracle is documented as "lied" in the
   `placement_suite.py` docstring, yet the MCP tools still expose
   `grade_datasheet_placement` → `datasheet_placement`.
5. **Recipe coverage gap** (LIMITATIONS §"Phase 19 — datasheet intent-realizer"). 21 of 29
   recipes carry zero `layout_considerations`, so `place_by_rules` refuses and
   `grade_layout_considerations` returns `n_rules: 0` (backfill SR-1014). Two recipes carry TODOs:
   `library/tps7h4012.json` ("HTSSOP-44 … NOT in the catalog — registration TODO") and
   `library/tps56a37.json` ("pad 8 … degrades … fidelity TODO").
6. **Companion rotation is 180° flips only** (`placer_anchor_geom._orient_min_trace`). The
   measured cost is up to 1.03 mm of avoidable trace (bq25622 C5). The fix is rotation-aware
   packing (SR-596, research-grade).
7. **Open phases (PHASES.md):**
   - Phase 16 is IN PROGRESS. B2 decap objective is NO-GO; only oracle-arbitrated compact packing
     is left.
   - Phase 18: the floor-1 PMID residue is "interior-via-packing-bound, not placement-bound".
   - Phase 19: "placement-closure work proper (diagnostics-scored placement) remains kickoff".
     Lanes are SR-1451, SR-1452 and SR-1455 under SR-1457.
8. **The layout-ruler-guard is blind to recently added placer features**
   (`.claude/skills/layout-ruler-guard/SKILL.md` §"What it cannot see"):
   - There is no crystal-to-MCU ruler, yet `crystal_seat.py` (SR-2848) is a dedicated stage.
   - There is no connector-to-edge ruler, yet connector edging is a cascade rule and `infer_connectors` an arm.
   - The decoupling ruler reads the nearest cap only. Planted far-decap moves were caught 0 of 3 times.
   - BGA, dense switchers, RF and boards above 4 layers are not exercised, yet `decap_underside`
     and `bga_escape` target exactly those.
   
   Adding crystal-distance and connector-edge rulers is a concrete, cheap next fix.
9. **BGA escape limits** (LIMITATIONS §SR-2551): Default-class geometry only, through vias only,
   and no check against another part's pads under the array.
10. **board_schematic_sync limits** (LIMITATIONS §SR-2582):
    - no footprint add, swap or delete
    - zone fills not rewritten
    - `.kicad_pro`/`.kicad_dru` not edited after a net rename
    - DNP and exclude-from-BOM attributes not synced (4 `footprint_symbol_mismatch` on solar_charger)
11. **Parsing is duplicated.** Board files are read four ways: `core.analysis.pdn_parse`
    (14 modules), per-module regexes over `(footprint` (5 modules: `footprint_attrs`,
    `board_schematic_sync`, `schematic_parity_sync`, `placement_portfolio`,
    `recipes/hot_loop_stubs`), by its brackets (`quench_board`, which writes poses back), and `grader._parse_footprint_placements`.
    There is no shared typed board reader in layout.
12. **Stale README** *(fixed alongside this review)*. `packages/silkrein-layout/README.md` "Status" said `place_best`,
    `place_nuisance`, `recipe_extractor` and `toys` "stay in `kicad_mcp` until step 8". They are
    now in `packages/silkrein-authoring/.../authoring/{recipes,pcb}/`, and the `kicad_mcp`
    copies are aliases. It also says "108 modules"; the package has 122 `.py` files.

**Inference:**
- `board_emit.build_pcb` takes 28 keyword arguments and threads them through several helpers with
  15-20 keyword arguments each. A `BuildPcbOptions` dataclass mirroring authoring's
  `project_builder_options` would cut that plumbing.

---

### 5.2 silkrein-fab

#### Purpose

`silkrein-fab` takes a finished KiCad project to a manufacturable, checked bundle. It wraps
every relevant `kicad-cli` export into one call that writes a SHA-256 manifest. It then layers on:
- read-back checks (gerber inspection and gerber-vs-PCB diff)
- fab-facing documents (stackup order note, assembly and fab drawings, IPC-2581, ODB++, IPC-D-356)
- copper balance and thieving
- panelization with rail coupons, and impedance coupons
- isolation spacing evidence
- enclosure fit
- bare-board and PCBA quoting

It sits at L2. It may import `core`, `parts`, `analysis` and `layout`. It is imported by
authoring and the server.

#### Entry points actually used (verified)

**MCP tools (`tools/fab.py`, `tools/quoting.py`, `tools/mech_3d.py`, `tools/core.py`; module
handles imported in `mcp_app.py:117-120`):**
- `export_fab_package` → `F/manufacturing.py:export_fab_package`. The tool injects
  `antenna_checker=silkrein.em.openems.antenna_gate.check_antenna_verdicts`, which keeps EM out
  of fab's imports.
- `bom_variants_supported` → `manufacturing.bom_variants_supported`.
- `inspect_gerbers`, `render_gerbers` and `diff_gerbers_vs_pcb` → `F/gerber_inspect.py`.
- `safety_spacing_report` → `F/authoring/spacing_evidence.py`.
- `panelize_board` → `F/authoring/panelize.py:panelize`.
- `generate_impedance_coupons` → `F/authoring/impedance_coupon.py:emit_impedance_coupons`.
- `copper_balance_report` → `F/copper_balance.py`.
- `add_copper_thieving` → `F/copper_thieving.py`.
- `check_enclosure_fit` and `enclosure_to_board_outline` → `F/enclosure.py`.
- `enclosure_to_solid_spec` → `F/enclosure_3d.py`.
- `list_fab_quote_backends`, `quote_board`, `compare_fab_quotes`, `estimate_process_cost_delta`
  and `estimate_pcba_cost` → `F/quoting/{__init__,delta,pcba}.py`.
- `tools/core.py` imports `fab_drawings` and `fab_interchange` for the generic `export` tool.

**Authoring:**
- `authoring/__init__.py` re-exports `spacing_evidence` and `panelize`.
- `stackup_decision.py` uses `fab_stackup.stackup_record`, `impedance_table` and `NAME_VAR`/`SOURCE_VAR`.
- `stackup_recommend.py` uses `quoting.resolve_quote_spec` and `quoting.delta.estimate_cost_delta`.

**Not fab:**
- The fab profiles themselves (`list_fab_profiles`, `validate_against_fab`) are core
  (`core/authoring/board_spec*.py`) plus layout's `assembly_review`.
- The fab stackup *catalog* is core (`core/authoring/fab_stackup_catalog.py`).

#### How it works, end to end

**A. `export_fab_package`** (`manufacturing.py`, 1,195 lines; the function is 316 lines at l.644).
It runs stages in this order:

1. **Setup.**
   1. `_resolve_project` accepts `.kicad_pro`, a directory, `.kicad_sch` or `.kicad_pcb`.
   2. `FabPackage` is created.
   3. It warns when gerbonara is absent, which means degraded verification (SR-317), and when no
      sourcing backend is configured (SR-323).
2. **DRC record** (`fab_drc.board_drc_record`, SR-2288). It runs `kicad-cli pcb drc` with
   schematic parity into `drc.json`. The verdict is `pass`, `fail`, `incomplete`
   (nothing found, but the project set a check to ignore, or the board was compared with no
   schematic) or `unchecked`. `core/parity_grade.py` says which differences from the
   schematic are findings (#847); `design_review` and `verify` ask it too. The default only
   warns; `strict_drc=True` turns findings into errors, and a board whose project file is
   missing or cannot be read (#1293).
3. **Gerbers.** `cli.export_gerbers(check_zones=refill_zones)` plots the fab layers
   (`core.gerber_layers`; `extra_gerber_layers` adds others), then `_check_zone_refill`
   reports which layers' stored fill changed (SR-2309) and `fab_gerber_layers` warns about a
   layer the board uses that got no file (#708).
4. **Drill.** Separate PTH and NPTH Excellon files plus the hit-count report and a PDF map of each.
5. **Pick-and-place with DNP reconcile** (`fab_dnp.reconcile`, SR-2607). The footprint's DNP flag
   is set from the symbol in a staged copy (`asm_pcb`), so P&P and BOM drop the same parts.
   `check_pos` verifies this, and `cleanup` removes the copy after the panel export. The file is on
   the page origin, like the gerbers and drill (#707); `pos_variants` adds a vendor's layout
   (`fab_placement`).
6. **BOMs.** `_export_bom_variant` per variant (`raw`, `jlcpcb`, `lcsc`) uses `kicad-cli` field and
   label flags (`_BOM_VARIANT_SPECS`). The optional `jlc_catalog` adds basic/extended, stock and MOQ
   columns through `parts.footprints.jlc_catalog`, and `fab_jlc_part_check` compares each code's
   catalog part with the symbol (`bom_reports["jlcpcb"]["part_check"]`, #691).
7. **PDFs and 3D.**
   - PCB and schematic PDFs.
   - `_export_3d` writes STEP or another format. `on_escaping_models` is `refuse` or `strip` (SR-2789).
8. **Opt-in extras.**
   - `fab_interchange.add_to_package` writes IPC-D-356, IPC-2581 and ODB++, with structural checks (SR-2588).
   - `fab_drawings.add_to_package` writes the assembly drawing per populated side and the fab drawing (SR-2589).
   - `_export_panel` panelizes `asm_pcb` and exports the panel's gerbers, drill and P&P (SR-759).
9. **Evidence.**
   - `_export_spacing_evidence` (isolation, SR-752).
   - `_export_antenna_evidence` uses the injected checker. A stale verdict warns and a REFUSED
     verdict is an error (SR-767).
10. **Stackup.** `fab_stackup.add_to_package` identifies which published fab stackup the board's
    `(stackup)` equals and writes `STACKUP_ORDER_NOTE.txt` (SR-2555).
11. **Manifest and wrap-up.**
    1. `_build_manifest` records per-file SHA-256 by category via `core.fab_artifact`. The manifest
       itself is recorded after it is written.
    2. `_render_readme` writes the README.
    3. An optional zip follows.
    4. `FabPackage.to_dict()` is returned. `ok` is False if any stage error was recorded; the rest still ships.

**B. Read-back** (`gerber_inspect.py`, 1,415 lines).
- `inspect_gerbers` gives the layer set, outline bbox, per-layer apertures and object counts,
  approximate copper area, and a drill histogram. It uses gerbonara, or a header-only stdlib
  fallback marked `degraded: true`.
- `diff_gerbers_vs_pcb` checks the copper-layer set, outline against Edge.Cuts, the drill
  count per plating and size, each hole's position (`F/drill_positions.py`), what every
  layer draws against a second plot of the board (`F/gerber_content.py`) and the manifest SHA
  cross-check.
- `fab_completeness.check_fab_package` (`design_review`'s `fab_package` row) adds the BOMs and the
  placement file against the current design (`F/fab_package_parts.py`).
- `render_gerbers` writes PNGs under `renders/gerber/<date>/<label>/` beside the fab package and has no fallback.

**C. Copper.**
- `copper_balance.copper_balance_report` (SR-2594) rasterizes each layer's copper on a grid
  (`core.copper_raster`), clipped to Edge.Cuts. It gives density and mirrored-pair symmetry and
  names the sparse cells.
- `copper_thieving.add_copper_thieving` (SR-2630) is a board mutation. It adds hatched or solid
  zones in those cells, minus exclusions grown by keep-away distances (`copper_thieving_board`,
  `copper_thieving_region`), and returns a DRC delta.

**D. Panels and coupons.**
- `panelize.py` (1,480 lines) does `parse_panel_spec` → `read_source_board` (sexpdata) →
  `plan_panel` → `panelize`. Each copy gets nets renamed `<net>_<k>`. `panel_project.py` re-keys
  netclass patterns per copy (SR-2712). Rails, tabs, tooling and fiducials are drawn with layout's
  private `_deterministic_uuid` and `_emit_mounting_hole`.
- `impedance_coupon.py` (SR-2631) writes a standalone TDR coupon board per controlled-impedance
  class. `panel_coupons.py` (SR-2640) puts the same coupon on a panel rail.

**E. Quoting** (`quoting/`, Phase 20 SHIPPED).
- `QuoteSpec` is built either pre-route (`quote_spec_from_board_spec`) or post-route
  (`quote_spec_from_pcb`, an S-expr parse plus optional Excellon enrichment).
- `FabQuoteBackend` is a Protocol. `_backend_factories` lists three backends:
  - `analytical`: offline parametric `_COST_MODEL`
  - `oshpark`: published rate sheet
  - `pcbway`: partner API, gated on `PCBWAY_API_KEY`
- `quote_with_backend("auto")` tries `_AUTO_ORDER = ("pcbway", "oshpark", "analytical")`.
- `compare_quotes` covers several backends.
- `delta.py` estimates cost deltas from `ProcessChange` lists across a quantity ladder.
- `pcba.py` rolls up board, assembly and BOM costs.
- `via_in_pad.py` prices IPC-4761 Type VII with cited sources, used by the BGA via-in-pad verdict.

**F. Enclosure.**
- `enclosure.check_enclosure_fit` (a 314-line function) does AABB math in the cavity frame against
  part heights from `parts.threed.heights`.
- `enclosure_to_board_outline` derives the outline and mounting holes.
- `core.authoring.outline_shape` holds arcs, corner radii and cutouts; `outline_dxf` reads them from a DXF.
- `enclosure_3d.enclosure_to_solid_spec` emits explicit solids for CAD boolean checks.

#### Key data structures
- `FabPackage` (`manufacturing.py:91`): `files: list[FabArtifact]`, errors and warnings, `drc`,
  `dnp_reconcile`, `stackup`, `interchange`, `drawings`, `zone_refill`, and `manifest_path`.
  `FabArtifact` and `sha256_file` live in core.
- `_BOM_VARIANT_SPECS` maps each variant to fields, labels, group-by and DNP exclusion.
- `GerberInspection` (and the diff result), both with `.to_dict()`.
- `QuoteSpec`, `FabQuote` (line items, `display_only` ToS flag), `FabQuoteBackend` and `ProcessChange`.
- `PanelSpec`, `SourceBoard` and `PanelLayout` (panelize).

#### Interfaces and layer crossings
- No disallowed crossings (layer ratchet: 0).
- Fab imports: `core` 89, `analysis` 7 (impedance and layout_rules for coupons and stackup),
  `layout` 7, `parts` 6.
- The layout edges are `fab_dnp` → `pcb.footprint_attrs`, `spacing_evidence` →
  `isolation_rules` (`required_spacing`, `NETCLASS_PREFIX`), and `panelize` → `pcb_writer`
  **private** `_deterministic_uuid` and `_emit_mounting_hole`.
- EM is decoupled by dependency injection (`antenna_checker`).

#### Weak spots and candidate next fixes

**Verified facts:**
1. **Near the size ratchet.**
   - `authoring/panelize.py` is 1,480 lines, 20 below the module limit. The ratchet lets an
     oversized module grow by at most 20 lines per PR, so one panel feature will need a split.
   - `gerber_inspect.py` is 1,415 lines and `spacing_evidence.py` 1,192.
   - `export_fab_package` is 316 lines.
   - `enclosure.check_enclosure_fit` is 314 lines.
2. **`export_fab_package` is a linear god-function.** It runs about 15 stages inline, each guarded
   by `_expect_ok`. Stage order carries hidden coupling: `asm_pcb` must outlive the panel export
   before `fab_dnp.cleanup`. A stage list or registry would make reorders and opt-ins safer. That
   is inference from the reading.
3. **No determinism for interchange.** IPC-2581 embeds the export time and ODB++ carries member
   mtimes, so their SHA-256 changes on every run of an unchanged board (LIMITATIONS §CLI wrapper
   "Gaps"). This defeats the manifest's "reruns can be diffed" purpose for those files. There are
   two more limits there:
   - IPC-D-356 net names are truncated to 14 characters; 59 of 109 nets on solar_charger.
   - The interchange files are not checked against any CAM importer.
4. **Still-unwrapped `kicad-cli` exports:** `3dpdf, dxf, gencad, hpgl, ps, stpz, u3d` (same section).
5. **JLCPCB live quote backend is DEFERRED** (PHASES 20c, SR-261). The web XHR is gated and
   OpenAPI needs partner credentials. So "auto" quoting is OSH Park or analytical unless a PCBWay
   key is set, and JLC (the default BOM variant vendor) has no live price.
6. **Private-name coupling into layout** (`panelize` → `_deterministic_uuid` and
   `_emit_mounting_hole`). This is invisible to the layer ratchet. Promote both to a public
   `layout` API or move them to core.
7. **Two more S-expression stacks.** `panelize.py` is the only module in either package using
   `sexpdata`, and it carries its own `dumps` serializer (l.377). Core has no shared
   parse/serialize pair: `schematic/schematic_edit_verify.dumps_kicad` and
   `route/.../edge_keepout._sexpr` are separate implementations. Consolidating on one typed reader
   and writer in core would also serve layout item 11.
8. **Optional-dependency cliffs.** Without gerbonara every read-back is header-only, and
   `render_gerbers` refuses. This is flagged in-band (`degraded: true`), which is good, but the
   default install verifies less than the bundle claims to support.
9. **Stale README** *(fixed alongside this review)*. `packages/silkrein-fab/README.md` said "Paths are today's, below
   `kicad_mcp/kicad_mcp/`". Everything is now under `src/silkrein/fab/`.

---

### 5.3 Cross-cutting priorities (synthesis)
1. **Cheap and high value:** add crystal-to-IC and connector-to-edge rulers to the
   layout-ruler-guard, because the placer now has stages for both that no gate observes. Also make
   the decoupling ruler per-declared-`decouples`, not nearest-cap.
2. **Pre-empt ratchet failures** by splitting `recipes/grader.py` (1,499),
   `authoring/panelize.py` (1,480), `placer_cascade.py` (1,462) and
   `stitching._generate_switcher_keepout_zones` (395) before the next feature lands in them.
   Consider extending `size_ratchet.py` to classes (`_CascadePass` 819, `_RelAnchorPass` 574).
3. **Publish the private cross-package names** (about 12 listed in 1.5 and 2.5), or add an
   underscore-import rule to `layer_ratchet.py`.
4. **Unify** the six-plus legality checkers and the six-plus placement graders, and the three
   board-file parsing styles.
5. **Product gaps that remain:**
   - recipe `layout_considerations` backfill (SR-1014)
   - rotation-aware companion packing (SR-596)
   - per-class BGA escape geometry
   - DNP sync in `sync_board_to_schematic`
   - deterministic IPC-2581/ODB++ hashing
   - JLC live quote (SR-261)
6. ~~Fix the stale package READMEs~~ (layout "Not moved", fab "Paths are today's": fixed alongside this review).

---

## 6. Authoring, server, EM and firmware (L3, L4, L2)


Scope: `silkrein-authoring` (L3), `silkrein` / `silkrein.server` (L4), `silkrein-em` (L2) and
`silkrein-firmware` (L2). All paths below are relative to the repo root. Line counts come from `wc -l`.
Function sizes leave out the docstring, which is how `.github/size_ratchet.py` measures them.
Each claim is marked **[verified]** (read in code or by running a script) or **[inference]**
(a reading of the code that was not run).

Checks run on 2026-12-16:

- `python3 .github/size_ratchet.py --report` gave: 1 module ≥ 1500 lines (`em/openems/server.py`, 1579) and 0 functions ≥ 400 lines, across 1969 product files.
- `python3 .github/layer_ratchet.py --report` gave: 0 crossing edges out of 5475 package-internal import edges.
- `grep '^\s*@mcp.tool'` found 223 decorated tools. `openems.server.register` adds 35 more, for **258 registered tools**. That matches the 258 distinct tools in the 18 groups of `evals/tool_groups.json`.

---

### 6.1 silkrein-authoring (`packages/silkrein-authoring/src/silkrein/authoring/`, 27.8k lines)

#### Purpose
This package turns a JSON circuit spec into a consistent KiCad bundle: `.kicad_pro`, `.kicad_sch`, `.kicad_pcb`, an optional `.kicad_dru`, and the lock and reuse sidecars. It also checks that bundle against the spec. Above that, it synthesizes specs from requirements (an architect and an orchestrator, plus filter, power and distributed-element synthesis, and templates). It turns extracted circuits and boards back into specs, and it hosts an LLM self-review agent. It owns no domain engine: schematic drawing goes to `silkrein.schematic`, board emission and placement to `silkrein.layout`, and the antenna rules to `silkrein.em`.

#### Entry points
- `authoring/authoring/project_builder.py:build_project`: the library entry point.
- `authoring/authoring/__init__.py`: a re-export surface only (148 lines). Its header says it used to be the 2228-line implementation.
- `authoring/authoring/design_orchestrator.py:synthesize_design` (line 935) and `design_architect.py:decide_architecture` (line 1048).
- `filter_synthesis.py:synthesize_filter`, `power_synthesis.py:synthesize_power_tree`, `distributed_elements.py:synthesize_distributed_element` (line 1143), `digital_path.py:size_digital_filter_path`.
- `templates/__init__.py:synthesize_from_template` / `list_templates`.
- `circuit_to_spec.py:circuit_to_spec` (line 410) and `sch_gd/pcb_to_spec.py`.
- `review/__init__.py:self_review` / `review_project`, run with `python -m kicad_mcp.review`.
- MCP wrappers live in the server package: `server/tools/authoring.py:build_project` and `tools/synthesis.py` (9 tools).

#### How `build_project` works end to end [verified, from `project_builder.py`, 335 lines]
The signature takes `spec` and `out_dir` plus **71 keyword-only knobs**. The body is a stage pipeline, split out in SR-1668:

0. **Options.** `_BuildOptions(**locals())` (`project_builder_options.py:81`) mirrors the signature. `_OPTION_NAMES` is computed from its fields. The function is wrapped in `@symbol_snapshot()` from `silkrein.parts`.
1. **Pre-normalisation.** `synth_ic_symbols` is written into the spec dict. `multi_unit_gate.expand_single_entry_multi_unit` rewrites a multi-unit IC that is listed once into per-unit form (SR-1862).
2. **`_resolve_engine`** (`options.py:630`):
   - `check_engine` runs. `"legacy"` is gone, so every build now resolves to `engine = "sch_gd"` (SR-1732).
   - `auto` is refused on a `CircuitSpec` input, because sch_gd needs the dict for `_lib_symbols` and the pose hints.
   - The four `strict_*` gates come from `resolve_strict_defaults`.
   - The HDI master switch blanks `via_in_pad_fanout` and `gate_escape` unless `hdi_via_escape` is set.
   - A `lever_budget_seconds` given with `schematic=False` becomes a warning.
3. **`_parse_and_gate`** (`options.py:789`) runs every refusal before any file is written:
   - `pcb_writer.parse_spec(strict=strict_footprints)` (layout package).
   - `check_net_names` (SR-3586), on every build.
   - On schematic builds only: `check_schematic_net_names` (SR-3554) and `check_multi_unit_emission` (SR-968).
   - `_isolation_gate`: the isolation topology and the derived spacing `iso_ruleset` (SR-749/750).
   - On a board-only build, the schematic-only gates turn into `warnings` (`_sheet_only_gate_warnings`, SR-1889).
4. **`_compile_layout_recipes`** (`project_builder_recipes.py:429`) produces a `_RecipePlan`: the placer, constraints, pour specs, keepouts, width overrides and stamp bounds.
5. **`_project_rules`** (`stages.py:274`) creates `out_dir` and the paths. It builds the Default netclass from the BoardSpec and fab floors (`_board_net_settings`), and adds the isolation netclasses, the length-class netclasses and the `netclass_fit` report. It also adds the DRC `rules` block (`board_design_rules`, plus `hdi_design_rules` when HDI is on).
   - **Stackup decision:** `stackup_decision.decide` labels the stackup as chosen by `caller`, `recommended` or `default`. `stackup_text_variables` is written into the `.kicad_pro` only when the source is not `default`. `note_stackup_decision` reads the finished board and adds `decision_source`, `decision_basis` and `impedance_table` (SR-3112).
   - `stackup_recommend.recommend_stackup` is a separate tool and is not called by the build.
6. **Sheet planning.**
   - `authored_sheet_of` captures the author's own partition (SR-2460).
   - `_plan_sheets` (`stages.py:389`) runs the auto-split planner and returns `(circuit, hierarchical, auto_split_info)`.
   - `schematic=False` goes to `_board_only_build`.
   - Otherwise `outline_error_first` checks first whether the requested outline can hold the placement (SR-3447). It returns a board-only early refusal if not.
7. **Schematic emission (calls into silkrein.schematic).**
   - **Single sheet** (`rule_sheet_stage.single_sheet`, #366): by the drafting rules, or by the search
     engine (`_emit_schematic_single`, `stages.py:581`), which goes:
     - `_reuse_decision` hashes the netlist (`lockfile.netlist_hash_for`) and compares it with the lock (SR-1231/3272/3311).
     - The global-label promotion mode is resolved (`"one"` by default, SR-1797).
     - `build_sch(spec_dict, engine="sch_gd", preserve_edits, lever_budget_seconds, sch_gd_levers, global_nets/one_global_nets)` runs inside the `sheet_reuse.policy` context (SR-3275).
     - `reuse_pose.stamp` writes the netlist hash into the lock.
   - **Hierarchy** (multi-sheet path):
     - `gate_authored_splits` re-emits an authored sheet whole and decides whether to keep the planner's split.
     - `_emit_schematic_multi` then calls `build_multi_sheet_project`.
   - **Both paths** run `_renumber_package_pins` (SR-2282), which rewrites the `lib_symbols` of letter-pin discrete parts so their pins carry the pad numbers.
   - **Then `caption_stage.settle_captions`** (`place_captions=True`, the default) moves the visible Reference / Value texts of each sheet's parts, and nothing else, to a free place (`schematic/authoring/sch/caption_place.py`). A sheet reused from disk is skipped, a `"kept"` one already has its captions, and any failure leaves the sheet as laid out. The report is `result["captions"]`.
8. **Board tail** (`_emit_board`, `stages.py:853`; the same code for single-sheet, multi-sheet and board-only builds):
   - `build_pro_with_flag_straps` writes the project file and the ERC `pin_map` for strap pins (SR-3262).
   - `_predict_identity` provides the no-connect pad names.
   - **`build_pcb(circuit, pcb_path, **board_pcb_kwargs(...))`** (layout package) emits the board. It also runs **placement**: `place_board`, `placer`/`placer_overrides`, `refine`, `infer_*`, and the recipe constraints.
   - `_strip_orphan_gnd_vias` runs, and `_routing_dru_blocks` gives the DRU's rules and `core/authoring/dru_build_rules.py` writes them beside the user's when crosstalk, keepout, length-match, impedance, isolation or via-hole rules need one.
   - `_stamp_recipes_reporting_skips` stamps the recipe copper in its measured order.
   - `_parity_sync` copies the schematic's footprint fields and net names onto the board and returns `net_names` (SR-1974).
   - `note_bga_escape` and `note_stackup_decision` run last.
9. **Scans and grades** (`_scan_and_grade`, `stages.py:939`):
   - The emit-block LETHAL scans (`emit_scans.py`): wire-on-pin, net-merge, visual-short, wire-on-body and other. Each refuses only when its `strict_*` gate is on.
   - Wires across flags, and stacked symbols.
   - A sheet a scan could not read is noted (`unread_sheets.py`), not counted as clean: `scans_unchecked` lists it, and a `strict_*` gate that is on refuses when the sheet is one this build wrote.
   - **`netlist_partition`:** `emit_scans._scan_netlist_partition` gets kicad-cli's netlist of the root sheet and compares it with the circuit (the logic is in `core/authoring/netlist_partition.py:check_netlist_partition`). It refuses on `merged` or `split` entries under `strict_net_merge`, and never on a schematic reused from disk. `with_net_names` folds in the `renamed` / `auto_names_followed` results.
   - The isolation report proves the spacing rules reached the `.kicad_dru` and `.kicad_pro`.
   - A `ValueError` from this stage is re-raised by `refusal_with_context`, which lists the files left on disk (SR-2570).
10. **Antenna grade** (`_grade_antennas`): only when the spec has `rf.antennas`. It runs the *static* rules from `silkrein.em.openems.antenna_gate`; the solver is never run here.
11. **Result assembly:**
    - `_single_sheet_result` (157 lines), `_multi_sheet_result` (176) or `_board_only_result`.
    - `_finished` then adds `erc_flag_straps` and `board_load`, KiCad's own load check of the written board (`core.board_load_check`, SR-3512).
    - `build_checks.BuildChecks.add` runs last, after every file is written: `schematic_erc` (KiCad's ERC of the delivered root sheet), `spec_check` (the read-only `spec_check.py` on the spec as given, without the motif forecast) and, when a selection measurement did not run, `selection_unmeasured`. Report-only.
    - The result keys are `ok, engine, strict_defaults, isolation_ok, isolation, out_dir, sheet_uuid, files{pro,sch,pcb,lock,dru}, warnings, netlist_partition, lever_selection, schematic_reuse, captions, placement, stitching, outline_fit, stackup, antenna, schematic_sync, scans_unchecked, schematic_erc, spec_check`, plus optional diagnostic blocks that appear only when they fire.
12. **MCP wrapper** (`server/tools/authoring.py:485`, 604 lines including a 435-line docstring):
    - It pre-validates with `parse_spec(strict=False)`, then the library parses again with `strict=True`.
    - It validates `sch_gd_levers` against `known_lever_names()` and builds a `PourStyle` from 8 flat `pour_*` arguments.
    - It counts the build's work with `run_stats.collecting()` and turns an `EmitBlockRefusal` into a result.
    - `result_detail.finish_build` adds `build_s`, `pipeline_runs` and `build_work` (SR-1865), and produces the `max_rows` summary form.

**Lock file.** The lock is written by the schematic package (`schematic/authoring/lockfile.py:lock_path_for`, called through `build_sch` with `preserve_edits`). Authoring only reads it for the reuse decision and stamps `netlist_hash` and the poses into it (`reuse_pose.stamp`) [verified].

#### Design synthesis [verified from module headers and signatures]
- **`decide_architecture`** checks the requirements (a Bode mask, gain, supply and so on). `derive_features` computes the transition ratio, order, Q and regime. It then walks an ordered, data-driven `DECISION_RULES` table and picks passive, active, rf, digital or infeasible, with an audit trail of every rule.
- **`synthesize_design`** (signature at `design_orchestrator.py:935`; the module is 1098 lines) runs this chain:

  `decide_architecture → synthesize_filter → (triage_parts) → size_digital_filter_path → synthesize_power_tree → build_project → kicad-cli ERC → ngspice AC of the built sheet → check_bode_mask`.

  If the mask fails, it retries at order+1, up to `max_attempts`. Every step is recorded in `pipeline` and `attempts`. `status` is one of 13 enumerated outcomes; a mask met with op-amps on the generic model is `verified_generic_model`, not `verified`, and `simulation_model` names the stand-in. With `out_dir=None` it stops at the spec.
- **Filter synthesis** handles the butterworth, chebyshev and bessel families over passive_lc, sallen_key, mfb and rc topologies. The math is closed-form or numpy, values are snapped to the E-series, and an analytic check runs on the snapped values. The work is split across `filter_synth_{prototype,ladder,biquad,opamp,design,emit,verify}.py`.
- **Power synthesis** (`power_synth_*.py`) works out rail merging, the current budget and an LDO-vs-switcher table. It then checks itself round trip by building the circuit and running `analysis/power_tree` plus `pin_voltage` on it.
- **Templates:** `TEMPLATES` has only 3 entries, all NE555 (`ne555_astable`, `ne555_monostable`, `ne555_pwm`).
- **`circuit_to_spec`** maps pin names to pin numbers using a pinmap, maps footprints for passives and ICs, and stamps an "agent draft" notice on the result.
- **`schematic_to_spec`** is an MCP tool (`server/tools/schematic_import.py`), but its engine is in `silkrein.schematic.authoring.sch_to_spec`, not in authoring.
- **Review** (`review/reviewer.py`): extract the spec, render a PNG, infer subsystems, run deterministic structural checks, run a Claude rubric call (`DEFAULT_MODEL = "claude-opus-5-5"`, `anthropic` imported lazily), filter by per-category threshold, and return a `ReviewResult`. **No MCP tool exposes review**; it is reachable only from the CLI and Python [verified: no `review` import under `server/`].

#### Key data structures
- `_BuildOptions` (frozen dataclass, `options.py:81`, roughly 545 lines of fields and docs).
- `_RecipePlan`, `_ProjectRules`, `_BoardResult` (pro/pcb results, dru_path, xtalk_report, net_names) and `_AntennaGrade`.
- `CircuitSpec`, `PartSpec` and `NetSpec` come from `silkrein.layout.authoring.pcb_writer`. Authoring does not own the spec model.

#### Interfaces
Imports by package, counting import lines in `src/` [verified]: layout 94, schematic 66, core 90, analysis 32, route 21, parts 18, fab 7, em 1 (the `antenna_gate`, imported inside a function). No imports from firmware.

#### Weak spots / candidate fixes
1. **Knob sprawl [verified].** The library has 71 keyword knobs and the MCP tool has 51 parameters. 31 library knobs cannot be reached over MCP. Among them:
   - `strict_isolation` and `isolation_standard`
   - `refine_board`, `refine_anneal`, `loop_orient_trial`, `cluster_rotation`
   - `inner_links`, `pin_escape_stubs`, `silk_ladder`, `signal_taxonomy`, `route_feedback`
   - `placer_overrides` and `extra_lib_symbols`

   The in-code comments on `loop_orient_trial` and `cluster_rotation` say "a knob the recipe path cannot reach is not a feature (SR-1440)", yet neither is on the MCP surface. In the other direction, 8 `pour_*` flat arguments plus `placement` and `max_rows` exist only on MCP. **Fix:** group the knobs into nested option objects (pour, stitch, crosstalk, recipe stamps, placement), generate the MCP schema from `_BuildOptions`, and add a parity test between the two surfaces.
2. **Size-ratchet pressure [verified].**
   - `project_builder_stages.py` is 1472 lines, 28 under the module gate.
   - `distributed_elements.py` is 1498 lines.
   - `_single_sheet_result` and `_multi_sheet_result` build the result dict twice in parallel ("key for key as it always was"). Merging them into one builder would remove about 150 lines and a source of drift. SR-1715 was exactly such a drift: the antenna grade existed on only one of the two paths.
   - The largest functions here are `power_synth_sequencing.synthesize_rail_sequencing` (300 lines), `digital_path.size_digital_filter_path` (235) and `design_orchestrator._analog_branch` (233).
3. **Double work [inference].**
   - The spec is parsed twice per MCP call (strict=False, then strict=True).
   - When an outline is requested, `outline_error_first` runs `board_outline_verdict` on a deep copy using the same `build_pcb` keywords, so placement probably runs twice on every build with an outline.
4. **Templates are thin [verified].** There are 3 templates, all NE555, so the template library is close to a stub.
5. **Inconsistent LLM defaults [verified].** `recipes/recipe_extractor.py:36` uses `DEFAULT_MODEL = "claude-opus-4-8"`, while the reviewer uses `claude-opus-5-5`.
6. **Stale docstrings [verified].** 53 files across the four packages still name `kicad_mcp.*` paths in docstrings, for example `templates/__init__.py:17` shows `from kicad_mcp.authoring.templates import`. They will be wrong when the aliases go (#638).

---

### 6.2 silkrein: the MCP server (`packages/silkrein/src/silkrein/server/`, 12.7k lines)

#### Purpose
This is the L4 bundle. It owns the FastMCP instance, the boundary plumbing every tool call passes through, the tool definitions (`tools/*.py`, plus openEMS's own registration), the tool profiles, the result summaries, provenance and the release manifest. Each tool body is meant to parse its arguments, call a lower package and shape the result.

#### Entry points
- `server/server.py:main`, the bundle's `silkrein` console script. In a `pip install -e kicad_mcp` venv, `silkrein`, its old name `kicad-mcp` and `python -m kicad_mcp.server` reach it through the alias `kicad_mcp/kicad_mcp/server.py`.
- `server/mcp_app.py:mcp`, the single `FastMCP("silkrein")` instance.

#### How it works [verified]
1. **Import order is load-bearing** (`mcp_app.py`):
   - About 200 lines of eager imports from every lower package. Many helpers are imported under underscore aliases (`_build_project`, `_autoroute` and so on).
   - Then `mcp = FastMCP(...)` and `_cli = LazyKiCadCli()`. The server must import without KiCad installed (SR-3332).
   - Then `_install_structured_errors(mcp)` replaces `mcp.tool`.
   - Then `tool_profiles.install(mcp, ACTIVE)` wraps it again, as the outermost layer.
2. **The per-call wrapper** (`_offloaded_wrapper`, `mcp_app.py:496`) does these steps in order:
   - Open an `inflight` token.
   - `_guard_path_kwargs`: path confinement through `core.path_policy`. It is active only when `KICAD_MCP_WORKSPACE_ROOT` is set (SR-240/2605). Which arguments count as paths is a table in core, and a test fails on any path-like parameter the table does not cover.
   - Run the body with `anyio.to_thread.run_sync(abandon_on_cancel=True)` under a capacity limiter of `KICAD_MCP_MAX_WORKERS` (default 8) (SR-244/2202).
   - Run a progress heartbeat every 20 s from `KICAD_MCP_PROGRESS_INTERVAL_S` (SR-2191).
   - An `anyio` checkpoint after the await.
   - On cancel, `token.cancel()` fires the body's hooks; openEMS writes an `ABORT` file.
   - An exception becomes `_tool_error_result`: `{ok: False, error_type: input|internal|environment, error, reason}` with the home directory replaced by `~`. `DetachedBoardError` and `KiCadCliNotFoundError` get special cases.
   - `call_log.record` writes JSONL with the argument *shapes* only, when `KICAD_MCP_CALL_LOG` is set (SR-527).
   - `_deliver` stamps `server_staleness` (`server_provenance`, SR-1795). For tools whose declared return type is not a dict, it raises `StructuredToolError` with the dict as JSON (SR-3342).
   - The decorator returns the **unwrapped** function, so direct Python callers and the tests get the raw behaviour, including exceptions.
   - `KICAD_MCP_OFFLOAD=0` switches to an inline sync path. Coroutine tools get an async variant.
3. **Registration** is an import side effect. `server.py` imports every `tools/*` module and re-exports the tool functions by name. It then calls `silkrein.em.openems.server.register(mcp)`, which runs `mcp.tool()(fn)` over 19 functions. openEMS tools that run the engine are additionally serialised by `@one_solve_at_a_time`.
4. **Tool profiles** (`tool_profiles.py`): `KICAD_MCP_TOOL_PROFILE=authoring,fab` selects a union of groups from `<repo>/evals/tool_groups.json`, which it locates through `Path(__file__).parents[5]`, from the copy in an installed package (#950), or from `KICAD_MCP_TOOL_GROUPS`. There are 9 profiles over 18 groups. Tools are filtered at registration time, so a withheld tool never reaches FastMCP. The default `all` never reads the map. An unknown profile stops the server at import. `instructions.py` (#402) then renders the MCP `instructions` from the registered tools, the last step of `server.py`.
5. **Payload sizing** (`result_detail.py`): the `max_rows` knob. `0` returns the full result; `>0` cuts lists, adds `counts`, `omitted` and `truncated`, and writes `full_report` JSON beside the output. It has summarisers for verify, autoroute, power rails, stackup and build, plus two dedupes. Five tool modules use it. `verify_summary.py` (#402) adds the fixed-size `bring_up` and `legibility` blocks to `verify`: five analysis checks on one net graph, and the `score_schematic` eyeball counts over every sheet.
6. **`server_info`** (`tools/core.py:31`) reports provenance (git SHA, branch, dirty, behind/ahead of main, `head_moved`), the kicad-cli version, staleness, `tool_profile` and `release_manifest.manifest()`. The manifest reads the versions from `packages/*/pyproject.toml` in a checkout, or from `importlib.metadata` when installed.
7. **stdio guard** (`stdio_guard.run`): the transport is served from a private duplicate of fd 1, and fd 1 is pointed at fd 2. This is so the openEMS fd redirect, or a stray print, cannot swallow protocol frames (SR-2257).
8. **The `kicad_mcp` alias shim:**
   - `kicad_mcp/kicad_mcp/__init__.py:_put_packages_on_path` puts `packages/*/src` first on `sys.path` in a source tree.
   - `_mirror_package` makes a monkeypatch of a legacy package name also patch the moved package.
   - 897 of the 928 `.py` files under `kicad_mcp/kicad_mcp/` are one-line aliases (`# silkrein: alias of …`, then `sys.modules[__name__] = _impl`). The rest are re-exporting `__init__`s and `ci_solver_job.py`, which is kept on purpose.

#### Tool count: 229 [verified]
| module | tools | module | tools |
|---|---|---|---|
| tools/parts.py | 24 | tools/mech_3d.py | 8 |
| tools/signal_integrity.py | 19 | tools/core.py | 7 |
| em/openems/server.py (register) | 19 | tools/query.py | 7 |
| tools/fab.py | 18 | tools/spice.py | 6 |
| tools/analysis.py | 17 | tools/quoting.py | 5 |
| tools/routing.py | 17 | tools/schematic_circuit.py | 4 |
| tools/ipc.py | 15 | tools/traceability.py | 3 |
| tools/placement.py | 14 | tools/runtime.py | 3 |
| tools/authoring.py | 11 | tools/reliability, recipes, firmware, placement_plan, electrical_characteristics | 2 each |
| tools/footprints.py | 10 | schematic_import, schematic_diff, connector_protection, board_sync | 1 each |
| tools/synthesis.py | 9 | **total** | **229** |

#### Interfaces
The server imports every package: layout 54 import lines, parts 49, analysis 29, authoring 27, core 24, route 24, fab 20, schematic 7, em 2, firmware 2. It also has 67 imports of its own `silkrein.server` modules. There are no layer crossings, because L4 may import anything.

#### Weak spots / candidate fixes
1. **Stale counts in the docs [verified].**
   - The `tool_profiles` docstring says "~190 tools".
   - The `mcp_app` and `server.py` headers say "139 tool bodies".
   - PHASES.md:167 calls openEMS a "6-tool MCP sub-server"; it registers 19 tools.
   - The `server.py` docstring says it re-exports "every tool function by name", but 28 tools outside openEMS are not re-exported. Examples: `server_info`, `ensure_project_file`, `recommend_stackup`, `fanout`, `rename_net`, `check_placement`.
2. **Tool definitions live in two packages [verified].** 19 tools are defined in L2 `silkrein-em`, and its `openems/server.py` is the **only module in the repo over 1500 lines**, at 1579. The silkrein README says the server "owns every MCP tool definition". **Fix:** move the openEMS tool bodies into `server/tools/openems.py`. That clears the only size-ratchet offender and keeps em a pure library.
3. **A wide import hub [verified].** `mcp_app.py` imports roughly 60 helpers from lower packages eagerly, under underscore names, and `server.py` re-exports them. Tool modules depend on `mcp_app` private names rather than on the packages directly, so any rename ripples through. Startup imports every package [inference: this matters for cold-start time; not measured].
4. **Depends on a checkout [verified].** `tool_profiles.CHECKOUT_MAP` and `release_manifest.REPO` both use `parents[5]` to reach the repo root. An installed package has its own copy of the profile map (#950) and reads versions from its metadata.
5. **Large tool modules [verified]:** `routing.py` 1249 lines, `parts.py` 1174, `placement.py` 1141, `authoring.py` 1105 (mostly the 435-line docstring), `signal_integrity.py` 1010.
6. **Alias removal, tracked in #638 [verified].** 897 alias files and 53 docstrings still name `kicad_mcp.*`. The `kicad-mcp` console script also resolves through an alias. The bundle has its own `silkrein` script and the packages declare their dependencies, so they run without `kicad_mcp`; the tests, scripts and tool settings still have to move out before the folder can go.

---

### 6.3 silkrein-em (`packages/silkrein-em/src/silkrein/em/openems/`, 26.9k lines)

#### Purpose
This package does full-wave FDTD with openEMS on real KiCad boards: N-port S-parameters, crosstalk calibration, return-path studies and the far field. On top of that it does antenna synthesis and gating (IFA, chip antennas) that produces fab-checkable verdicts. The heavy bindings (`CSXCAD`, `openEMS`) are imported lazily, and `OpenEMSBackend.available()` gates every tool.

#### Entry points
- `openems/server.py:register` and its 19 tool functions. These cover:
  - `openems_status`, `export_summary`, `plan_region_mesh`, `check_connectivity`
  - `simulate_microstrip`, `simulate`, `simulate_net`, `rf_net_sparams`, `simulate_diff_pair`
  - `emit_coupled_pair` / `emit_coupled_stripline`, `measure_crosstalk`, `fit_crosstalk_model`
  - `antenna_setup_check`, `antenna_selftest`, `synthesize_ifa`, `antenna_gate`, `chip_antenna_check`
- The library façades are `openems/__init__.py` and `run.py`. `run.py` re-exports from `run_board`, `run_ports`, `run_microstrip`, `run_nets` and `run_coupled`.

#### How it works [verified from module headers]
1. **Export** (`export.py:export_to_csxcad`, a façade over `export_stages.py` with 11 stages and `export_geometry.py`):
   - It parses the board with `analysis.pdn._parse_pcb` and the stackup with `core...safe_resolve_board_stackup`.
   - Substrate boxes go per dielectric gap; PEC copper goes per net (tracks extruded, pours as polygons).
   - Each via is a plated barrel, annular pads and anti-pads through foreign-net pours.
   - An optional `region_mm` crop.
   - The loss model uses Debye / Djordjevic-Sarkar (`debye.py`) and conductor sheets (`conductor_*`).
   - It returns an `ExportedModel`.
2. **Region and mesh.**
   - `region.region_of_net` crops around a net's copper.
   - `region.plan_region_mesh` (273-line function) walks a coarsening ladder driven by `MeshBudgetError`. It does no solve.
   - `mesh.build_general_mesh` applies the thirds rule, the λ/N target, a minimum-gap floor and edge-first merge (`mesh_edges.py`).
3. **Ports.**
   - `ports.add_msl_port_pair` is for the microstrip validation case.
   - `add_lumped_port` is for general boards.
   - `run.auto_ports` / `find_open_ends` place ports at a net's open trace ends.
   - The boundary conditions are named: MUR, PML_8 and stripline PEC.
4. **Run.**
   - `health.run_engine_logged` executes inside `solve_lock.engine_run`. It redirects fd 1/2 to `openems_engine.log`, parses the energy decay (decayed, ringing or growing), and checks the ABORT file through `CheckAbortCond`.
   - `workdir.manages_sim_workdir` owns retention of temporary sim directories (SR-867).
5. **S-parameters.** `sparams.rf_net_sparams` runs crop, corridor mesh, solve and `health_verdict` in one call. The verdict combines engine health and passivity; `trusted` is the gate.
6. **Far field.** `farfield.py` runs nf2ff with `ANTENNA_BC` (PML_8 on all six faces) and an air-margin check. It produces directivity, gain, efficiency and pattern cuts, with dipole and patch reference rigs.
7. **IFA synthesis.**
   - `ifa.ifa_dimensions_mm` returns a *bracket*, not a single value.
   - `ifa_tune.tune_ifa` iterates arm, tap and height on the measured resonance. The pieces are `ifa_search`, `ifa_laws`, `ifa_height`, `ifa_coverage`, `ifa_lumped_match` and `ifa_sim.simulate_ifa`.
   - `ifa_geometry.emit_ifa_board` writes the board.
8. **Antenna gate** (`antenna_gate.py`):
   - Static rules C1–C3 and D1, then an openEMS one-port sweep, then in-band |S11| against a declared bar, giving PASS or REFUSED. With `corners=True`, a miss at an end of the fab's tolerances is a warning, or a refusal where the spec's `board.enforce_antenna_corners` is on, which the project file carries to the fab export (`gate_corners.py`, `core.authoring.antenna_corners`).
   - The verdict and Zin sidecars are written beside the board with `pcb_sha256`, so `export_fab_package(antennas=…)` can check them.
   - `antenna_verdict` is the pure grader.
9. **Chip antenna** (`chip_antenna_static.evaluate_chip_antenna`):
   - The static stage refuses on clearance, mount, feed or matching problems.
   - `stage="solve"` runs a calibrated LTCC surrogate (`chip_antenna.simulate_chip_antenna`), with calibration data from `chip_antenna_calibration.json`. It reports deltas against the same surrogate on the vendor EVB.
   - `chip_matching` applies the vendor tee network as an ABCD cascade on the swept Zin.
10. **solve_lock.** `one_solve_at_a_time` refuses a second concurrent call with `{ok: False, busy}`, connects cancel to `request_abort` (the ABORT file) and feeds progress to the heartbeat. `openems_status` shows `solve_in_progress`.

#### Key data structures
`ExportedModel`, `_CsxBuilder` / `_ExportInputs` / `_LossModel`, `DebyeParams`, `MeshBudgetError`, `ChipAntenna`, the `_STATE["active"]` solve record, `CALIBRATED_ENVELOPES` (xtalk), and the verdict sidecar JSON.

#### Interfaces
Imports: analysis (`pdn._parse_pcb`, impedance, antenna_rules), core (stackup, board_outline, inflight) and parts (the antenna catalogue) [verified]. em is imported by authoring (only `antenna_gate`, static rules) and by the server (`register`) [verified].

#### Weak spots / candidate fixes
1. **Size ratchet [verified].**
   - `server.py` at 1579 lines is the repo's only offender (see server item 2).
   - `ifa_tune.py` and `chip_antenna.py` are **both exactly 1499 lines**, one under the module gate. That suggests they were trimmed to the line rather than decomposed [inference]. Both need a real split before they can grow.
   - Other large modules: `xtalk.py` 1268, `farfield.py` 1204, `antenna_gate.py` 1137, `ifa_geometry.py` 1127, `export_stages.py` 1113.
2. **A hole in the solve lock [inference from reading `solve_lock.engine_run`].**
   - `openems_chip_antenna_check` is the only tool that can run the engine (`stage="solve"`) without `@one_solve_at_a_time`. It relies on `engine_run`'s transient record.
   - But when another solve already holds `_STATE["active"]`, `engine_run` reuses *that* record, overwrites its `sim_dir`, and clears it on exit. It does not refuse.
   - So a chip solve concurrent with an IFA solve is neither refused nor reported correctly.
   - **Fix:** decorate the tool, or make `engine_run` refuse when the active record belongs to another call.
3. **Robust meshing is still marked research-grade.** PHASES.md 7c says "Next: general routed-board meshing (SR-91 sessions 2–3)", and the `mesh_override` escape hatch remains. PHASES also labels 7c "capability-ahead-of-demand" [verified].
4. **Re-export façades** (`export.py`, `run.py`, `ifa.py`) keep old names alive. `export_geometry`'s header warns that a test which rebinds a name "must patch every binding". That is fragile for monkeypatching [verified].

---

### 6.4 silkrein-firmware (`packages/silkrein-firmware/src/silkrein/firmware/`, 4.5k lines)

#### Purpose
This package is the hardware-to-firmware handoff. It reads which MCU pin does what from KiCad's own netlist of the saved schematic. It checks that each pin can carry the function its net name asks for, and it writes a Zephyr board skeleton in which every line is either read from the schematic or vendor files, or marked `TODO`.

#### Entry points
- `firmware/pin_map.py:export_pin_map` (line 387) and `firmware/pinmux.py:check_pinmux` (line 647). The MCP wrappers are `server/tools/firmware.py` (2 tools; `check_pinmux` adds the `bus_lines` of `enhanced_erc_report`, #1315, `export_pin_map` passes straight through).
- `firmware/zephyr.py:zephyr_skeleton` and `zephyr_board.py:board_skeleton`.
- `extraction/pin_function_bench.py`, the extraction bench.

#### How it works [verified]
1. **`export_pin_map`:**
   - `root_schematic(project_path)`, then `load_netlist`: `kicad-cli sch export netlist` to XML, then `parse_netlist_xml` (libparts, nets, components).
   - `classify_mcu` recognises an MCU by part-number list, an `MCU_` library prefix, or eight `Pn.nn` pin names.
   - `build_pin_map` writes one row per symbol pin: pin, name, type, net, peers, `roles` (from `core.authoring.sch.pin_roles.pin_name_roles`), kind and status.
   - `series_walk.series_parts` adds one hop through an R or ferrite bead.
   - Output formats: `json`, `csv` (`pin_map_csv`), or `zephyr`.
2. **`check_pinmux`:** the pin-function source for each MCU is the first that exists, and `data_source` reports which:
   1. `pin_data` (ST open-pin-data XML, a Zephyr pinctrl dtsi, or `pin_functions/1` JSON).
   2. The symbol's `(alternate …)` lists.
   3. A built-in RP2040 or ESP32 / -S3 / -C3 table, or the Nordic rules (`rp2040_functions.py`, `esp32_matrix.py`, `zephyr_nrf_periph.py`).
   4. A datasheet PDF through the LLM extractor. Results stay `undetermined` until the cache JSON says `reviewed: true` (`extraction_trust.demote_unconfirmed`, SR-2617/2668).

   The required function is read from the net name by `zephyr.net_signal`, the same reader used for the table's function names. That covers own-function tokens (`TIM1_CH2`), `AIN`, and kind-only nets through `pinmux_kind` (`MOTOR_PWM`, `VBAT_SENSE`, `CAN_TX`). UART direction comes from the far-end pin name, crossed for a device and not for a bus transceiver (#1367): `core/authoring/sch/transceiver_pins.py` decides which a part is from all its pins, for this and for `bus_lines`.
   - Per-pin status: `ok | violation | undetermined | not_named`.
   - Violation kinds: `function_unavailable | signal_conflict | bus_split | shared_instance`.
   - Overall verdict: `violations | incomplete | clean`.
3. **The Zephyr pipeline** (nRF, STM32, RP2040, ESP32, ESP32-S3, ESP32-C3):
   - `zephyr_derive.derive` intersects what the net asks for with what the pin can do, by calling `pinmux.check_mcu`, so the skeleton and `check_pinmux` cannot disagree. One candidate is derived; several become a TODO.
   - `zephyr_vendor` reads node names and SoC includes from `$ZEPHYR_BASE` when one is given.
   - `sheet_facts` and `bus_devices` read GPIO levels, pull resistors, LEDs, switches and bus devices off the netlist, for this pipeline (`zephyr_lines`) and the Linux overlay (`pin_map_dts`) alike.
   - `zephyr_board` writes `<board>.dts`, `-pinctrl.dtsi`, `_defconfig`, `board.yml` and `Kconfig.<board>`.
   - `zephyr_required.apply` checks every `okay` node against its binding's `required` properties (`zephyr_dts_read`, `zephyr_bindings`). It records each as `soc`, `board`, `placeholder` (only with `placeholders=True`) or `todo`.
   - `zephyr_f1_remap` and `zephyr_f1_can` cover STM32F1 quirks.
   - `pinmux_named` compares the unit or channel a net numbers with the pin's, and reads CAN and SPI direction from the far end; `zephyr_clusters` finds parts whose build target needs a CPU cluster.
   - `zephyr_flat`, `zephyr_flat_dts` and `zephyr_flash` cover the RP2040 and ESP32 parts: coverage per part, macro names, board files, boot flash.

#### Key data structures
The `pin_map` dict (`mcus[*].pins[*]`), `PinFunctionTable` (from `silkrein.parts.firmware.pin_functions`), `PinMapError`, `ZEPHYR_FAMILIES`, and the per-MCU `data_source` block.

#### Interfaces
Imports core (`cli`, `pin_roles`) and parts (`pin_functions`). **It imports nothing from schematic**, even though the layer table allows firmware→schematic. The pin roles moved to core, so that edge is unused and could be dropped from `ALLOWED` [verified by grep]. Only the server imports firmware; authoring does not, contrary to the README's "Imported by authoring and the server" [verified].

#### Weak spots / candidate fixes
1. **Coverage gaps [verified, the "Firmware handoff" sections of LIMITATIONS.md and PHASES.md:913–946].**
   - Zephyr support is nRF, STM32, RP2040, ESP32, ESP32-S3 and ESP32-C3; other parts get the table, the C header and the Linux overlay.
   - Only UART, I2C and SPI are derived on nRF.
   - Clocks, baud rates, AF numbers and electrical limits are not checked.
   - MCU recognition by part-number list refuses a custom MCU symbol outside the list.
2. **Net-name dependence [verified, by design].** Everything keys on net names. Auto-named nets (`Net-(U1-PB2)`) and sheet-path prefixes leave rows `not_named`. A candidate improvement: let `build_project` carry spec-level pin intent through to the netlist.
3. **Docs drift [verified].** `pin_map.py:14` still cites `kicad_mcp.authoring.sch.pin_roles`; the module is now at `silkrein.core.authoring.sch.pin_roles`. The package README's dependency and "imported by" lines are stale (see Interfaces).
4. **Healthy size [verified].** The largest module is `pinmux.py` at 687 lines, with no function over 200 lines. This package needs no decomposition.

---

### Cross-cutting priorities (ranked)
1. **Move the openEMS tool bodies into the server** (clears the only size offender, unifies ownership of tools) and **fix the `chip_antenna_check` solve-lock gap**.
2. **Bring the `build_project` knobs under control.** Nest the options, generate the MCP schema from `_BuildOptions`, add a parity test, and expose or deliberately drop the 31 library-only knobs.
3. **Merge `_single_sheet_result` and `_multi_sheet_result`** before `project_builder_stages.py` crosses 1500 lines.
4. **Split `ifa_tune.py`, `chip_antenna.py` and `distributed_elements.py`** (1498–1499 lines each) for real.
5. **Finish the alias removal (#638).** Rewrite the 53 `kicad_mcp.*` docstring references, decide whether the `kicad-mcp` command stays, and remove the `parents[5]` checkout assumptions in `tool_profiles` and `release_manifest`.
6. **Fix the stale docs:** tool counts (139 / ~190 / "6-tool"), the README edges for firmware, and the `server.py` re-export claim.

---

## 7. Where to fix next

This ranking pulls together the weak spots from sections 2–6. The first group is
bugs, ordered by how likely each is to put a wrong answer in front of a user. The
later groups are structural work, ordered by how much later work each one
unblocks. **[V]** = checked in the code for this review; **[I]** = inferred from
reading the code, needs a test before acting. Open issues are linked where one
already exists.

### 7.1 Correctness: wrong answers today

1. **`openems_chip_antenna_check(stage="solve")` bypasses the one-solve lock [V].**
   - It is the only engine-running openEMS tool without `@one_solve_at_a_time`
     (`em/openems/server.py`).
   - When another solve holds the slot, `solve_lock.engine_run` adopts that call's
     record instead of refusing. The two solves then run side by side on a
     single-tenant engine, and the second clears the first call's `sim_dir` and
     start time when it ends.
   - Fix: decorate the tool, or refuse in `engine_run` when the active record
     belongs to another tool.
2. **Agent-facing tool docs gave the wrong Java version [V, fixed].** The
   `autoroute` docstrings (`server/tools/routing.py`) and LIMITATIONS.md now say
   Java 25, which the pinned Freerouting 2.5.0 needs.
3. **Routing constraints reached the router only through the MCP tools [V, fixed].**
   The impedance widths, `allow_nets` keep-out corridors and isolation rules were
   read in `server/tools/routing.py`, because two of the readers lived in
   analysis and route may import only core. `route_through_waypoints` and every
   library caller of `orchestrator.autoroute` (`route_pcb` backends, the
   routability oracle, scripts) routed without them. Fixed in
   [gchen19/SilkRein#335](https://github.com/gchen19/SilkRein/issues/335)
   and [gchen19/SilkRein#338](https://github.com/gchen19/SilkRein/issues/338):
   the readers live in `core/board_route_rules.py`, and `orchestrator.autoroute`
   reads any set its caller leaves `None` (`route/autorouter/board_constraints.py`).
4. **The IPC DRC delta compares whole violation JSON and never refills [I].**
   `core/ipc` diffs DRC before and after with no zone refill. kicad-cli names
   different endpoints for the same open from run to run, so the delta may
   report opens added and removed that did not change. The routers already use a
   canonicaliser; IPC does not.
5. **Gates that pass wrong boards** (both have open issues):
   - [gchen19/SilkRein#67](https://github.com/gchen19/SilkRein/issues/67)
     (priority:high): an eval passes a board with an open net.
   - The layout-ruler-guard has no crystal-distance or connector-to-edge ruler, and
     its decoupling ruler reads only the nearest capacitor (0 of 3 planted far-cap
     moves caught). The placer has stages for all three now; no gate watches them.
6. **Emitters write values into KiCad files with no escaping**
   ([gchen19/SilkRein#106](https://github.com/gchen19/SilkRein/issues/106),
   68 f-string sites). A quote in a part value corrupts the file.

### 7.2 Packaging: make the package split pay off

The split is done at the import level (0 crossings), but the packages cannot yet
ship as separate wheels:

7. **No `silkrein-*` package declares its third-party dependencies [V].**
   `silkrein-core` has `dependencies = []` but imports `sexpdata` at module level
   and `numpy` in many places. All third-party dependencies live in
   `kicad_mcp/pyproject.toml`. That distribution in turn does not depend on the
   `silkrein-*` packages; it reaches them through a `sys.path` prepend in
   `kicad_mcp/__init__.py`. `tool_profiles` and `release_manifest` find the repo
   root by walking up from their own file, so named tool profiles work only from
   a checkout. Fix: move each dependency to the package that imports it, make
   `kicad-mcp` (or `silkrein`) the installable entry point, and add a CI job that
   installs the bundle wheel into a clean venv and lists the tools.
8. **Private names are the de facto API [V].** The layer ratchet counts package
   edges but not underscore imports. The board parser is the main case:
   `pdn_parse._parse_pcb` is used in 17 files outside core and analysis, and
   `_net_tables` / `_loads_board_text` in about 20 more. On top of that come about
   39 private analysis imports and about 12 layout→fab ones (`panelize` uses
   `pcb_writer` internals). Fix: publish one board model in core, then add an
   underscore-import rule to `layer_ratchet.py`.
9. **Finish the alias removal (#638).** 897 of the 928 files in
   `kicad_mcp/kicad_mcp/` are one-line aliases. 41–53 files still name
   `kicad_mcp.*` paths in docstrings.

### 7.3 Size and complexity: the next ratchet failures

10. **A wall of modules just under the 1,500-line cap [V].**
    - At or over the cap: `em/openems/server.py` (1,579, the one offender),
      `ifa_tune.py`, `chip_antenna.py` and `recipes/grader.py` (1,499 each).
    - Just under: `distributed_elements.py` (1,498), `simulation.py` and `sch_gd/glue_stages_labels.py` (1,493 each),
      `footprints/generators.py` (1,490), `panelize.py` (1,480),
      `project_builder_stages.py` (1,472), `placer_cascade.py` (1,462).
    - Functions near 400 lines: `glue._run_once` (376),
      `_generate_switcher_keepout_zones` (395), `generate_part` (373).
    - Three files sitting at exactly 1,499 suggests the cap is being met by
      trimming, not by splitting. Split them along real seams before the next
      feature lands in them. The cheapest start: move the 19 openEMS tool bodies
      into `server/tools/openems.py`, which clears the only offender and keeps
      `em` a library. The ratchet does not measure classes (`_CascadePass` 819
      lines, `_RelAnchorPass` 574).
11. **Knob proliferation at every stage boundary [V].**
    - `build_project` has 71 keywords; the MCP tool exposes 51, and 31 cannot be
      reached over MCP (e.g. `strict_isolation`, `refine_board`,
      `loop_orient_trial`). The code's own comments say "a knob the recipe path
      cannot reach is not a feature" (SR-1440).
    - `glue._run_once` takes 70 parameters, `BoardPlacerConfig` has about 71
      fields, and `_AutoroutePass.__init__` takes 26.
    - Fix: group them into nested option objects (context / levers / ship-only for
      sch_gd), generate the MCP schema from `_BuildOptions`, and add a parity test.
12. **Dead legacy schematic code [V].** `engine="legacy"` raises (SR-1732). About
    17 modules (~4.4k lines, `sch/cluster_autoplacer.py` at 983 lines) are now
    reachable only through the `sch_writer` re-export shim that 21 test files use.
    The only other references are docstrings. Delete them, and update
    `design/architecture_schematic_pipeline.md`, the `sch_writer` and
    `hierarchy.py` headers, and `LIMITATIONS.md` ("Known 4b-1 limitations").
13. **Duplicated logic worth one owner each.**
    - The before/after DRC-plus-refill grading is implemented four times in route.
    - `krt_then_fr` has its own path beside the generic `hybrid.py`.
    - SOIC/QFN/SOT pad math exists in both `footprint_catalog.py` and
      `footprints/generators.py`; there are six copies of `_safe_stem`.
    - Layout has six-plus legality checkers and six-plus placement graders, and
      board files are parsed three ways (`panelize` carries its own S-expression
      reader and writer).
    - Authoring has two parallel result builders (single-sheet ~157 lines,
      multi-sheet ~176).

### 7.4 Product gaps, by package

- **Schematic:**
  - placement that respects locked parts (SR-720);
  - a sheet planner sized on sch_gd's own dimensions (SR-2460);
  - the crossing and bend legibility weights are hard-coded to 0
    (`layer0_invariants/legibility.py:68`): implement them or remove them;
  - score the frame that actually ships, so the three ship guards can collapse;
  - hierarchy:
    [gchen19/SilkRein#167](https://github.com/gchen19/SilkRein/issues/167),
    [gchen19/SilkRein#153](https://github.com/gchen19/SilkRein/issues/153);
  - the extractor matches KiCad on 0 of 16 hand-drawn projects:
    [gchen19/SilkRein#174](https://github.com/gchen19/SilkRein/issues/174);
  - op-amp motif misfires: [gchen19/SilkRein#191](https://github.com/gchen19/SilkRein/issues/191),
    [gchen19/SilkRein#198](https://github.com/gchen19/SilkRein/issues/198), [gchen19/SilkRein#199](https://github.com/gchen19/SilkRein/issues/199).
  - Lever selection is 82 % of build CPU, and 529 of about 1,380 test files touch
    this package; that is the gate train's ~60 minutes.
- **Route:**
  - `best` has no overall budget: arms run one after another, each with the full
    `timeout_s`;
  - long routes cannot be cancelled: no route module uses core's `inflight`
    cancel hooks, so a client cancel leaves the JVM, KRT or Trouting child running;
  - DSN/SES still goes through the deprecated pcbnew SWIG.
- **Layout and fab:**
  - `layout_considerations` for the 21 of 29 recipes that lack them (SR-1014);
  - companion parts can only flip 180°, not turn 90° (SR-596);
  - per-net-class BGA escape geometry;
  - DNP in `sync_board_to_schematic`;
  - deterministic IPC-2581 / ODB++ hashes;
  - the JLCPCB live quote (SR-261).
- **Parts and analysis:**
  - drop DigiKey from the default footprint fetch order (measured 0 of 15 usable
    footprints in `generate_part`);
  - scope the global `FOOTPRINT_CATALOG` mutations to one build;
  - a sparse PDN solve to lift the 2,500-node dense cap;
  - re-run the datasheet-extraction bench on the current model;
  - mesh→STEP is still a stub.
- **CI:** KiCad 10.0.8 turns 21 default-tier tests red
  ([gchen19/SilkRein#100](https://github.com/gchen19/SilkRein/issues/100));
  CI stays pinned to 10.0.0 (`KICAD_DRIFT_DESELECT`) until that is resolved.

### 7.5 Docs debt (cheap, do alongside)

- Tool counts in code headers: "139" (`mcp_app.py`, `server.py`), "~190"
  (`tool_profiles`), and "6-tool" for openEMS in `PHASES.md`. The live count is 229.
- The `server.py` re-export list misses 27 tools.
- `autorouter/krt_deps.py:28` names a personal checkout path in a comment.
- The route package README does not mention external routers, hybrids or
  `best_arms`.
