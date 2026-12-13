# Sub-kickoff brief — Phase 4d-trace-tighten-14 F4 (wire-aware power-symbol L-detour)

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **F4** — make the power-symbol L-detour
decision at `sch_writer.py:962-971` see already-emitted
drawn-trace wires and label-stubs, then pick a `detour_x` (and
possibly `target_y`) that doesn't cross them. Mirror the
wire-aware pattern that `_label_clear_endpoint` already uses.

**Expected payoff**: solar_charger crossings **10 → 5 or fewer**
(closing 4-7 of the 7 power-sym-involved crossings; 3 are
unreachable). ERC stays ≤ 33. Default-off byte-identical on
voltage_divider.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Read in order

1. `~/SilkRoute/design/phase_4d_trace_tighten_14_investigation_report.md`
   (427 lines) — per-crossing attribution with code-path tags
   + F4 rationale. Especially: which crossings have a power-sym
   L-detour leg (7 of 10) and which specifically can't be reached
   by F4 (the 2 solver×solver + 1 label×solver = 3 of 10).
2. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — current state header has the actual category breakdown.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:920-1075` — the
   power-symbol emit block. Two cases:
   - **Straight-line** (line 934 `wire_pts = [pin_world, sym_pos]`):
     no L-detour — DON'T touch this case.
   - **L-detour** (lines 943-971): the target of this slice.
4. `kicad_mcp/authoring/sch_writer.py:149-330` — current
   `_label_clear_endpoint` with B3's wire-aware predicate. The
   pattern to mirror.
5. `kicad_mcp/authoring/sch_writer.py:540-580` — where
   `solver_segments` and `emitted_label_stub_segments` are
   declared. They're in scope inside the per-net loop.

## The L-detour code today

At `sch_writer.py:961-971`:

```python
detour_x = _snap(
    pin_world[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID,
)
sym_pos = (pin_world[0], target_y)
wire_pts = [
    pin_world,
    (detour_x, pin_world[1]),  # horizontal leg
    (detour_x, target_y),       # VERTICAL LEG — the crossing-cause
    sym_pos,
]
```

The vertical leg at `x=detour_x` from `y=pin_world[1]` to
`y=target_y` is what creates the perpendicular crossings against
solver-MST horizontals and label-stub horizontals.

**Critical safety constraint** (preserved by today's code, must
be preserved by F4): `detour_x >= pin_world[0] + PIN_STUB_LENGTH +
PLACEMENT_GRID`. The original code comment at line 960:

> Push detour 1 grid square beyond the label-stub column
> (`pin_x + PIN_STUB_LENGTH`) so the vertical detour segment
> doesn't cross same-x label stubs on neighboring pins and
> accidentally merge GND with those nets.

F4 extends FURTHER in the same direction. Same-axis extension
preserves the safety invariant by construction.

## Deliverables

### 1. Add a `_pick_detour_x` helper

In `sch_writer.py`, near `_label_clear_endpoint` (line 149+):

```python
# Phase 4d-trace-tighten-14 F4: power-symbol L-detour limit on
# crossing-aware detour_x extension. Same +X-only iteration as
# _label_clear_endpoint; PLACEMENT_GRID step; cap at this many
# steps before falling back to the original 1-step offset.
# 12 mm gives 9-ish grid steps which has been empirically
# sufficient on solar_charger's densest column (subsystem_0
# around U1).
_DETOUR_EXTEND_MAX_MM = 12.0


def _pick_detour_x(
    pin_world: tuple[float, float],
    target_y: float,
    *,
    existing_wires: list,  # list[trace_solver.WireSegment]
    own_net_name: str,
) -> float:
    """Phase 4d-trace-tighten-14 F4: choose detour_x for an
    L-detour power-symbol wire so the vertical leg at
    (detour_x, pin_y)→(detour_x, target_y) doesn't perpendicular-
    cross any segment of a DIFFERENT net in ``existing_wires``.

    Starts at the legacy choice (``pin_x + PIN_STUB_LENGTH +
    PLACEMENT_GRID``) and extends +X by PLACEMENT_GRID steps
    until clear OR until ``_DETOUR_EXTEND_MAX_MM`` is reached.
    Falls back to the legacy choice on no-fit (matches
    _label_clear_endpoint's give-up behavior; the audit elsewhere
    will warn).

    Safety invariant: never returns less than
    ``pin_x + PIN_STUB_LENGTH + PLACEMENT_GRID`` — same-X with
    neighboring label stubs is forbidden by the K-series net-merge
    rule at line 960.
    """
    base = pin_world[0] + PIN_STUB_LENGTH + PLACEMENT_GRID
    base_snapped = _snap(base, WIRE_GRID)
    # Also bound the vertical-leg endpoints for the predicate.
    py = pin_world[1]
    # Iterate; check the vertical leg at each candidate detour_x.
    for step in range(0, int(_DETOUR_EXTEND_MAX_MM / PLACEMENT_GRID) + 1):
        cand_x = _snap(base + step * PLACEMENT_GRID, WIRE_GRID)
        vert_leg = ((cand_x, py), (cand_x, target_y))
        if not _segment_crosses_other_net(
            vert_leg, existing_wires, own_net_name,
        ):
            return cand_x
    return base_snapped


def _segment_crosses_other_net(
    seg: tuple[tuple[float, float], tuple[float, float]],
    wires: list,
    own_net_name: str,
) -> bool:
    """True if ``seg`` perpendicular-crosses any segment in ``wires``
    on a DIFFERENT net. Reuses ``perpendicular_crosses`` from
    ``trace_solver`` (the same predicate
    ``_label_clear_endpoint._stub_crosses_wire`` uses).
    """
    if not wires:
        return False
    for w in wires:
        if w.net_name == own_net_name:
            continue
        if perpendicular_crosses(seg, (w.a, w.b)):
            return True
    return False
```

The `perpendicular_crosses` import is already at the top of
sch_writer.py from tighten-12 B3.

### 2. Replace the hardcoded `detour_x` calculation

At line 961, replace:

```python
detour_x = _snap(
    pin_world[0] + PIN_STUB_LENGTH + PLACEMENT_GRID, WIRE_GRID,
)
```

with:

```python
detour_x = _pick_detour_x(
    pin_world, target_y,
    existing_wires=solver_segments + emitted_label_stub_segments,
    own_net_name=n.name,
)
```

`n` (the NetSpec being processed) and `solver_segments` and
`emitted_label_stub_segments` are all in scope at this call site.

### 3. (Optional) Register the L-detour vertical leg

Since tighten-13 added `emitted_label_stub_segments`, it's natural
to ALSO register the power-sym L-detour vertical leg into that
list (or a new `emitted_power_symbol_segments` list) so
SUBSEQUENT power-sym L-detours and label-stubs can dodge it.
But the investigation report says the dominant ordering is
power-sym → labels → solver-MST (solver is computed first but
emitted last as a bulk operation). So:

- Power-sym L-detours emitted EARLY in the per-net loop. Already-
  emitted L-detours sit in `wires` but aren't in any tracking
  list. **Add them.**
- Label-stubs emitted LATER. They already have
  `emitted_label_stub_segments` from tighten-13.

**Recommendation**: append the L-detour vertical leg into
`emitted_label_stub_segments` (the existing list — pragmatic
reuse; the name "label_stub" is slightly off but the consumer
is "list of wires the L-detour decision should avoid", which is
the same shape). Document with a one-line comment.

Concretely, in the L-detour branch around line 1070 where each
segment of `wire_pts` is pushed to `wires`, ALSO add the vertical
leg to `emitted_label_stub_segments`:

```python
# Register the L-detour vertical leg as an obstacle for
# subsequent L-detours and label-stubs (mirrors tighten-13's
# emitted_label_stub_segments pattern; semantically these are
# "wires emitted from sch_writer's legacy path that the
# wire-aware predicate needs to see").
emitted_label_stub_segments.append(_WireSegment(
    a=(detour_x, pin_world[1]),
    b=(detour_x, target_y),
    net_name=n.name,
))
```

The horizontal legs of the L-detour are at `y=pin_world[1]` and
`y=target_y` — they're the legs that would be crossed BY other
verticals, not crossing legs themselves. Don't register them
(or register them too if you want, but they don't perpendicular-
cross other horizontals).

### 4. Tests

New file or extension to `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py`
(prefer extension — same fixture-import pattern):

- `test_pick_detour_x_legacy_when_no_wires` — Pass
  `existing_wires=[]`. Returns the legacy `pin_x + PIN_STUB_LENGTH
  + PLACEMENT_GRID`. Default-off path matches.
- `test_pick_detour_x_extends_past_perpendicular_obstacle` —
  Fixture: one horizontal wire on net "OTHER" crossing the
  default vertical-leg corridor. Assert `detour_x` returns
  one or more grid steps farther.
- `test_pick_detour_x_same_net_does_not_block` — Vertical
  obstacle on the SAME net. The legacy detour_x is fine
  (same-net merges are not a concern at the L-detour vertical
  leg level — power-sym L-detours don't share verticals with
  other power-sym L-detours of the same net under normal
  usage).
- `test_pick_detour_x_unsolvable_falls_back_to_legacy` —
  Wall of wires blocks every candidate up to
  `_DETOUR_EXTEND_MAX_MM`. Assert returns legacy choice.
- `test_solver_off_byte_identical_voltage_divider` — Confirm
  voltage_divider unchanged. Voltage_divider has no L-detours
  (per-pin power emission uses straight-line case at line 934
  — verify this is still true).
- `test_solar_charger_wire_crossings_drop_v3` — Full pipeline.
  Target: **10 → ≤ 5**. If your measurement shows ≤ 3, tighten
  the assertion; if ≤ 8 but not ≤ 5, document why and pin at
  the actual number.

### 5. Benchmark

Run `scripts/benchmark_solar_charger_tighten.py --label tighten-14-f4`
and quote:
- ERC total + per-type breakdown (target: ≤ 33; identical to
  pre is best)
- Crossing count (10 → ≤ 5 target)
- Output dir

### Decision constraints

- Default-off byte-identical: `existing_wires=[]` in default-off
  mode (`solver_segments` is empty AND no
  `emitted_label_stub_segments` yet at L-detour time) — but
  verify on voltage_divider. If voltage_divider triggers an
  L-detour, this slice may shift its rendered output. Document
  whether preserved.
- ERC stays ≤ 33. Anything new is a bug.
- 10 → ≤ 5 target. If you measure 6-8, accept and document
  WHY (3 unreachable plus some geometric impossibility per
  investigation forecast).
- DO NOT touch the straight-line case (line 934). That's not
  the L-detour path.
- DO NOT change `target_y` selection in this slice — only
  `detour_x`. `target_y` has body-clearance constraints that
  are out of scope; if `detour_x` alone can't close enough,
  next slice can touch `target_y`.
- Safety invariant: `_pick_detour_x` never returns less than
  `pin_x + PIN_STUB_LENGTH + PLACEMENT_GRID`. Same-X with
  neighboring label stubs forbidden (line 960 K-series
  net-merge rule).
- DO NOT touch solver MST / cleanup / `_label_clear_endpoint` /
  `shift_parallel_overlaps`.

## Exit criteria

- All existing tests pass.
- New tests pass.
- voltage_divider byte-identical status documented.
- Solar_charger parent ERC ≤ 33 (no regression).
- Solar_charger crossings 10 → ≤ 5 (target -50%).

## Don't touch

- Straight-line power-symbol case (line 934)
- `target_y` selection (lines 943-959)
- `_label_clear_endpoint` (tighten-12 B3 territory)
- `emitted_label_stub_segments` declaration (tighten-13)
- Solver MST / cleanup / shift / scoring
- Upstream keepout / placement

## What to return

1. **What landed** — new helpers (file path:line), modified
   block (file path:line), 4 call-site / registration changes.
2. **Test results** — pytest one-line.
3. **Solar_charger metrics**:
   - ERC + per-type breakdown
   - Crossing count before (10) vs after
   - Output dir path
4. **Worktree path + branch** for merge.
5. **Default-off byte-identical status** — preserved? Explain.
6. **Decision conflicts** if any — especially if F4 closes
   fewer than 4 crossings (suggesting target_y is also needed)
   OR if F4 over-extends `detour_x` and creates new visible
   issues (long horizontal leg dominates the page).

## Final sanity check

- All tests pass.
- voltage_divider byte-identical (if untouched at L-detour level).
- `git diff main` reviewable in under 250 lines.

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:920-1075` — L-detour block
- `kicad_mcp/authoring/sch_writer.py:149-330` — pattern to mirror
- `kicad_mcp/authoring/trace_solver/__init__.py` —
  `perpendicular_crosses` export (already there)
- `kicad_mcp/tests/test_trace_tighten_label_wire_aware.py` —
  test file
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `design/phase_4d_trace_tighten_14_investigation_report.md` —
  data-driven F4 justification
