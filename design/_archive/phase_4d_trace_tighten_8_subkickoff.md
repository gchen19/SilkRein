# Sub-kickoff brief — Phase 4d-trace-tighten-8 (lib_symbol_issues investigation + fix)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-8** — close the
4 `lib_symbol_issues` ERC errors that our emit introduces on
4 custom-library ICs (U2 TPS61235PRWLR, U3 BQ25622RYKR, U4
MAX38641AELT+, U5 TPS25810RVCR). These errors do NOT exist in
the hand-authored source — they're entirely introduced by our
round-trip extract → emit path.

The slice has an **investigation phase before the fix**: the
root cause isn't fully known. Diagnose first; pick the right
fix path; ship.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

After Phase 4d-trace-tighten-7 (commit `87083fc`), the
solar_charger parent-project ERC is **37 violations** —
**27 below** the hand-authored source's 64. Breakdown by type
vs source:

| Type | Source | Ours | Δ |
|---|---|---|---|
| `lib_symbol_mismatch` | 3 | 3 | 0 (inherited) |
| `lib_symbol_issues` | **0** | **4** | **+4 ← this slice** |
| `pin_to_pin` | 21 | 20 | -1 |
| `power_pin_not_driven` | 7 | 3 | -4 |
| `multiple_net_names` | 2 | 3 | +1 |
| `isolated_pin_label` | 0 | 2 | +2 |
| `no_connect_connected` | 0 | 1 | +1 |
| `label_multiple_wires` | 0 | 1 | +1 |
| `label_dangling` | 27 | 0 | **-27** |
| `pin_not_connected` | 1 | 0 | -1 |
| `unconnected_wire_endpoint` | 2 | 0 | -2 |
| `footprint_link_issues` | 1 | 0 | -1 |
| Total | 64 | 37 | -27 |

The 4 specific `lib_symbol_issues` errors:
- U2 [TPS61235PRWLR] — TI boost converter
- U3 [BQ25622RYKR] — TI battery charger IC
- U4 [MAX38641AELT+] — Maxim regulator
- U5 [TPS25810RVCR] — TI USB charging port controller

All four are **custom-library ICs** (not in KiCad's stock
libraries). Their `lib_symbol` blocks come from extraction of
the source's inlined `(lib_symbols …)` section and pass
through our re-emit. Other custom ICs that don't trigger
this error (e.g. the STM32) succeed; the question is what's
different about U2/U3/U4/U5.

## Investigation phase

### Step 1: read the actual ERC error detail

Run the benchmark to produce a fresh report:

```bash
.venv/bin/python ~/SilkRoute/scripts/benchmark_solar_charger_tighten.py
```

Then read `renders/phase_4d_pmars/solar_charger_full_pipeline/solar_charger_full.erc.json`
and extract the full `description` field for each
`lib_symbol_issues` item — the truncated form available today
just says `"Symbol U3 [BQ25622RYKR]"`. KiCad usually emits more
text like "Symbol BQ25622RYKR doesn't match library" or
"Library symbol BQ25622RYKR could not be found." That message
tells you which fix path applies.

### Step 2: compare emit vs source lib_symbol blocks

For each of the 4 ICs, extract the `(symbol "BQ25622RYKR" …)`
block from:

- `solar_charger/charger_and_usb_pd.kicad_sch` (source, ERC-clean for this category)
- `renders/phase_4d_pmars/solar_charger_full_pipeline/subsystem_1.kicad_sch` (our emit)

Use `diff` to find what differs:
- whitespace / line ordering
- field count (missing Description, Datasheet, Keywords?)
- pin position drift
- electrical type changes
- inherits/extends / parent reference

The source's lib_symbol block survives ERC validation; the
exact difference between our emitted block and the source's
will isolate the root cause.

### Step 3: check whether the on-disk library is referenced

`lib_symbol_issues` can also fire when:
1. KiCad sees an inlined `(symbol "BQ25622RYKR" …)` block.
2. The schematic also references a library globally (via the
   project's sym-lib-table).
3. The library lookup succeeds but the looked-up symbol
   disagrees with the inlined block — KiCad warns of drift.

If our emit references a sym-lib-table that the source
doesn't (or vice versa), that's the bug. Inspect the emitted
`.kicad_pro` for `sym-lib-table` keys; compare to the source's
`solar_charger.kicad_pro`.

## Fix path (decide after investigation)

Based on what the investigation surfaces, pick ONE:

### Path A — Re-emit lib_symbol block byte-identical to source

If the diff in Step 2 shows whitespace/ordering drift, fix the
extractor or emitter to preserve the original block verbatim.
Probably `_extract_lib_symbol_blocks` already preserves the
text; the loss is happening in re-emission via the
`SymbolCatalog`. Check `kicad_mcp/authoring/sch/symbol_catalog.py`
for any re-serialization.

### Path B — Suppress via rule_severities

If the lib_symbol_issues warning is a cosmetic library-version-
drift signal (KiCad checks against a global library you don't
expect to have), add `lib_symbol_issues` to the project's
`rule_severities` override emitted by `project_writer`. This
mirrors how `lib_footprint_issues` and `silk_over_copper` are
already suppressed for the 4a emitter's minimal output. Suppress
isn't ideal — it hides real bugs — but it's the right call if
the error is genuinely about library lookup, not symbol
integrity.

### Path C — Strip the sym-lib-table reference from emit

If Step 3 shows our `.kicad_pro` references a global library
the source doesn't, the fix is to omit that sym-lib-table key
in `project_writer.build_pro`. KiCad then trusts the inlined
lib_symbol block exclusively.

### Path D — Combination

Often the right answer is A + C: fix any extractor drift AND
ensure the emitted project doesn't reference a stale on-disk
library. Path B is the last-resort.

## Deliverables

### Investigation writeup

Add a comment block at the top of `kicad_mcp/authoring/sch/symbol_catalog.py`
(or wherever the fix lands) documenting what Step 1 + 2 + 3
found. Future readers should be able to understand why this
class of error was either fixed or suppressed.

### The fix (per chosen path)

Whatever Path A/B/C/D resolves to.

### Tests

New file `kicad_mcp/tests/test_trace_tighten_lib_symbol.py`:

- `test_solar_charger_lib_symbol_issues_drops_to_zero` — full
  pipeline via the canonical benchmark
  (`scripts/benchmark_solar_charger_tighten.py` pattern).
  Assert `lib_symbol_issues` count == 0 (was 4). Skip with
  the standard skipif if corpus / kicad-cli missing.
- `test_solver_off_byte_identical_voltage_divider` — solver-off
  emission unchanged.
- Plus 1-2 unit tests on whatever helper changed (e.g. a
  pure-function test that lib_symbol round-trip preserves
  the source bytes if Path A).

### Decision constraints

- Don't introduce new `lib_symbol_*` errors elsewhere.
- Don't regress the existing 587 tests.
- The 3 `lib_symbol_mismatch` errors are inherited from source;
  closing them is **out of scope** here (separate slice if we
  want to fix them).
- Don't touch the default-off path.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solar_charger parent-project ERC:
  - `lib_symbol_issues` count: **0** (was 4)
  - `lib_symbol_mismatch` count: 3 (unchanged — inherited)
  - Total ERC: ≤ 33 (was 37; -4 from this slice)
  - No new categories introduced.
- Solver-off byte-identical canaries preserved.

## Don't touch

- `lib_symbol_mismatch` cases (J1, J2, Q1) — those are source-
  inherited and out of scope.
- Trace solver modules (`trace_solver/*.py`) — orthogonal.
- Default-off path.

## What to return

1. **Investigation findings** — what Steps 1+2+3 surfaced, which
   path was picked, and why.
2. **What landed** — files changed + the actual fix.
3. **Test results** — pytest one-line.
4. **Solar_charger parent-project ERC** before vs after:
   - `lib_symbol_issues` count
   - `lib_symbol_mismatch` count (should be unchanged)
   - Total
5. **Worktree path + branch** for merge.
6. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 250 lines (this is a
  small-scope fix once the investigation lands).

---

## Companion files referenced

- `scripts/benchmark_solar_charger_tighten.py` — canonical
  parent-project ERC benchmark
- `kicad_mcp/authoring/sch/symbol_catalog.py` — likely fix point
- `kicad_mcp/authoring/sch_extractor.py` — `_extract_lib_symbol_blocks`
  preserves source bytes (the round-trip 4b-8 contract)
- `kicad_mcp/authoring/project_writer.py` — `rule_severities` if
  Path B is the right answer
- `solar_charger/charger_and_usb_pd.kicad_sch` — source lib_symbol
  reference
- `renders/phase_4d_pmars/solar_charger_full_pipeline/` — current
  emitted output
