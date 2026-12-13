# Sub-kickoff brief — Phase 4d-trace-tighten-7 (chainless-SINGLE_LABEL fallback)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **Phase 4d-trace-tighten-7** — the new
top-priority residual after the 2026-05-11 investigation: when
the smart-label policy assigns `LabelPolicy.SINGLE_LABEL` to a
net whose trace solver couldn't draw any wire chain (collision-
fallback on every elbow / detour / A* attempt), the single
label sits at one pin tip with no electrical path to the
other pin(s) on the net. KiCad ERC flags this as
`isolated_pin_label` — 25 of these on the solar_charger full
pipeline today.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Context

The 2026-05-11 investigation (committed in `e39d5c4`'s memory
record) corrected a measurement artifact that had been driving
the previous tighten rounds: the `/tmp/pmars_solar_charger_v2.py`
script ran ERC on each sub-sheet alone, which reports cross-
sheet wire endpoints as `wire_dangling`. The correct way to
ERC a multi-sheet schematic is on the PARENT project — and at
that scope the trace-solver pipeline has **0 wire_dangling**.

When ERC runs on the parent (`scripts/benchmark_solar_charger_tighten.py`):

| Type | Count | Notes |
|---|---|---|
| `isolated_pin_label` | **25** | the real top problem |
| `pin_to_pin` | 20 | mostly pre-existing |
| `no_connect_connected` | 4 | small |
| `lib_symbol_issues` | 4 | metadata |
| `multiple_net_names` | 3 | |
| `label_dangling` | 3 | |
| `pin_not_driven` | 3 | |
| `power_pin_not_driven` | 3 | |
| ... | | |

Total 69 — vs the hand-authored source's 64 on its parent
project. The +5 net delta is entirely attributable to those
25 `isolated_pin_label` errors (the source has 0).

### Why does this happen?

R2B (`4d-trace-4`) introduced `LabelPolicy.SINGLE_LABEL`: emit
one label per net at the cluster's far endpoint rather than
N stacked labels at each pin. The smart-label policy assumes
the MST drew a wire chain that physically bonds all pins on
the net to that one label.

But on dense MCU regions, the elbow chooser + U-detour +
micro-A* (from tighten-2) sometimes all fail. The MST edge is
recorded but `emit_wire_segments` emits zero `WireSegment`s
for it — `failed_drawn_nets` catches that case and falls back
to `net_strategy = "label"` (legacy per-pin labels). HOWEVER:

1. **Mixed-coverage nets**: a 3-pin net whose MST has 2 edges
   where 1 succeeds and 1 fails. `failed_drawn_nets` is a
   per-net binary flag; if even one edge succeeded, the net
   stays `"drawn"`. The smart-label policy then emits SINGLE_LABEL
   at the connected pin's anchor. The DISCONNECTED pin has no
   wire and no label → `isolated_pin_label` on the connected
   side (KiCad views the single label as bonded to only one
   pin since no wire reaches the others).

2. **All-failed nets that still hit SINGLE_LABEL**: in some
   code paths (cluster-spread, coincident-cluster handling),
   `decide_labels` assigns SINGLE_LABEL before checking
   `failed_drawn_nets`. The label emits at a pin but no
   wires bond.

Either way: SINGLE_LABEL without a complete wire chain
produces ERC noise.

## Read in order

1. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_shipped.md`
   — the previous round's shipped record + the new 2026-05-11
   measurement-artifact finding (read the bottom section).
2. `design/phase_4d_trace_tighten_strategy.md` — full strategy
   doc, especially the Locked Decisions table.
3. `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
   — `decide_labels` is the function you'll extend.
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — the per-net
   strat dispatch around line 740, and how `failed_drawn_nets`
   gates which nets stay `"drawn"`.

## Deliverables

### Detect chainless SINGLE_LABEL in `decide_labels`

Extend `decide_labels` to track per-net wire-segment count
(from the `segments` list it already receives). A net's
"wire chain" is the set of WireSegments where `seg.net_name ==
net.name`. For each SINGLE_LABEL decision that ends up with:

- **Zero segments** for its net (the elbow chooser fully
  failed), OR
- **Fewer pins reached** by the chain than the net has on this
  sheet (mixed-coverage case — connected component analysis on
  the wire graph; if not every local pin is in the same
  component as the anchor, the chain is incomplete).

→ demote to `LabelPolicy.PER_PIN_LABEL`.

The legacy `"label"` strat path (`sch_writer.py:1123`+) handles
PER_PIN_LABEL via the existing `_label_clear_endpoint` + per-pin
stub + per-pin label emission. ERC sees each pin bonded to a
named label and resolves by name.

### Update `sch_writer.py` to honor the demoted policy

In the per-net loop, when `label_decisions_by_net[n.name].policy
== PER_PIN_LABEL` AND `net_strategy[n.name] == "drawn"`,
override `strat = "label"` for that net's emission. The drawn
wires already in `solver_segments` stay (they're still useful
electrical connections); the label-and-stub emission adds the
missing named-net labels per pin.

(Mixed-coverage case: some pins have drawn wires + we ALSO
emit per-pin labels at all pins. The labels are redundant for
the bonded subset but harmless; they're correct ERC for the
non-bonded subset.)

### Tests

New file `kicad_mcp/tests/test_trace_tighten_chainless_label.py`:

- `test_chainless_single_label_demotes_to_per_pin` — net with
  SINGLE_LABEL but zero wire segments. After
  `decide_labels`: policy = PER_PIN_LABEL.
- `test_mixed_coverage_demotes` — net with 3 pins, MST drew 1
  edge connecting 2 pins, third pin isolated. Expected:
  PER_PIN_LABEL (so the third pin gets a named label).
- `test_full_coverage_stays_single` — net with all pins
  connected via drawn wires. Expected: SINGLE_LABEL.
- `test_solar_charger_isolated_pin_label_drops` — full
  pipeline via `scripts/benchmark_solar_charger_tighten.py`
  pattern. Skip with the same skipif as
  `test_solar_charger_label_drop_from_coincident_suppression`.
  Assert `isolated_pin_label` count ≤ 10 (was 25).
- `test_solver_off_byte_identical` — voltage_divider canary
  with `use_trace_solver=False` byte-identical.

### Decision constraints

- Visual regression is acceptable here. R2B traded label
  clutter for ERC; this slice trades back somewhat for the
  chainless case specifically. The MCU label-cluster mess
  visible in subsystem_0 partially returns.
- Don't touch the SINGLE_LABEL behavior for nets with full
  wire-chain coverage — that's R2B's working path.
- Don't touch `NO_LABEL` / `POWER_SYMBOLS_ONLY` / cross-sheet
  PER_PIN_LABEL paths.

## Exit criteria

- All existing tests pass.
- New tests pass.
- Solver-off byte-identical canaries preserved.
- Solar_charger parent-project ERC:
  - `isolated_pin_label` ≤ 10 (was 25)
  - Total ERC ≤ 55 (was 69; target gets us under source's 64)
  - No new ERC categories introduced
- Use `scripts/benchmark_solar_charger_tighten.py` (parent-
  project ERC) as the canonical benchmark; do NOT use the
  old `/tmp/pmars_solar_charger_v2.py` which had the
  sub-sheet measurement artifact.

## Don't touch

- `solve_mst_pairs` / `emit_wire_segments` / `shift_parallel_overlaps`
  / `cleanup_segments` / `emit_cross_sheet_stubs` (the latter is
  the dropped slice; don't recreate). All preserve.
- `failed_drawn_nets` logic in `sch_writer.py` — this slice
  reads it; doesn't change it.
- Default-off path.

## What to return

1. **What landed** — the chainless detection in `decide_labels` +
   sch_writer override.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics** (parent-project ERC):
   - `isolated_pin_label` count before vs after
   - Total ERC count before vs after
4. **Worktree path + branch** for merge.
5. **Decision conflicts** if any.

## Final sanity check

- All tests pass.
- `git diff main` reviewable in under 300 lines.

---

## Companion files referenced

- `design/phase_4d_trace_tighten_strategy.md` — strategy
- `scripts/benchmark_solar_charger_tighten.py` — canonical
  benchmark (parent-project ERC, not sub-sheet)
- `kicad_mcp/kicad_mcp/authoring/trace_solver/label_placement.py`
  — `decide_labels` extension point
- `kicad_mcp/kicad_mcp/authoring/sch_writer.py` — per-net
  strat dispatch + `failed_drawn_nets` gate
