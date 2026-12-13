# Sub-kickoff brief — Multi-cardinal label resolver + label-on-label crowding

This brief is handed to a subagent verbatim. Worktree-isolated.

You are extending the **direction-aware label resolver** in
`sch_writer.py` (shipped at 70ba5df) to close two specific
visual residuals on solar_charger:

1. **U5 cluster**: Labels around the TPS25810 (U5) land inside
   U5's body because the resolver picks the pin's outward
   direction without checking that the outward endpoint is
   body-clear. For R22's pin 1 next to U5: legacy +X is bad
   (in R22's own body), outward = -X goes INTO U5's body, but
   the resolver flips to outward anyway — pin-coincidence
   guard catches net merges but not body-overlap.

2. **Label-on-label crowding at U5 + J6**: Multiple labels
   from adjacent pins land at the same X column (same Y row),
   stacking text on text. `emitted_label_bboxes` was designed
   to catch this but is disabled when `honor_spec_positions=True`.

The fix:
- **Multi-cardinal resolver**: try outward → +Y → -Y → -outward;
  pick first that's body-clear AND pin-clear.
- **Enable `emitted_label_bboxes` for direction-aware path** so
  each new label-stub sees previously emitted labels as
  obstacles (independent of `honor_spec_positions`).

Expected payoff: solar_charger any-body overlap pairs
**34 → ≤ 15** (close ≥ 55% of the remaining). ERC stays ≤ 32.
U5 cluster + J6 cluster show visible cleanup. Round-trip
canaries preserved.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)`
allow-listed. If denied, stop + report.

## Context

`directional-labels` (commit 70ba5df on main) introduced
`_resolve_label_dir` at `sch_writer.py:766`. It only considers
TWO directions:
- Legacy +X (the historical default)
- The pin's outward direction (from `_pin_outward_unit`)

Pick logic:
1. If `direction_aware_labels=False` → legacy
2. If legacy +X endpoint is in NO body → legacy (preserve byte-identity)
3. If legacy +X is in some body → check if outward path is
   pin-clear → flip to outward
4. If outward path has pin coincidence → try extending outward
   for up to `_LABEL_DETOUR_MAX_MM` until pin-clear
5. If extension exhausts → fall back to legacy

**The bug**: step 3's outward direction is NOT checked for body
collision. Outward can land inside ANOTHER body — that's what
happens at U5 (R22's pin extends into U5).

Also: the per-label `_label_clear_endpoint` extension loop
(lines 287-298) uses `obstacles` for body collision and
`text_obs` for text collision. `text_obs` is plumbed in only
when `honor_spec_positions=False`. For solar_charger this is
empty, so labels can stack at the same coord.

## Read in order

1. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:766-831` —
   the resolver. Target for the multi-cardinal extension.
2. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:149-330` —
   `_label_clear_endpoint`. The `_collides` chain (line ~277)
   has body / text / wire predicates.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:614-660` —
   the `honor_spec_positions` gates for `label_shift_obstacles`
   and `label_text_obstacles` / `emitted_label_bboxes`.
4. `kicad_mcp/tests/test_directional_labels.py` — existing
   tests; extend with multi-cardinal cases.
5. `scripts/_count_label_body_overlaps.py` — overlap counter
   (in main checkout's `scripts/`).
6. `renders/phase_4d_trace_tighten/directional-labels/` —
   current baseline state (36 overlaps on subsystem_0, 4 on
   subsystem_1).

## Deliverables

### 1. Extend `_resolve_label_dir` to try multiple cardinals

Replace the 2-direction logic with a 4-cardinal priority order:

```python
def _resolve_label_dir(
    ref: str, pad: str,
) -> tuple[tuple[float, float], str, int]:
    legacy = ((1.0, 0.0), "left", 0)
    if not direction_aware_labels:
        return legacy
    try:
        part = placed[ref]
        outward = _pin_outward_unit(part, pad, catalog)
        pin_world = _pin_world_position(part, pad, catalog)
    except Exception:
        return legacy

    # Helper: is the candidate endpoint (and its path from pin)
    # body-clear AND foreign-pin-clear?
    def _is_clear(direction: tuple[float, float]) -> bool:
        end = (
            pin_world[0] + direction[0] * PIN_STUB_LENGTH,
            pin_world[1] + direction[1] * PIN_STUB_LENGTH,
        )
        # Body-clear: endpoint not inside any body
        for x0, y0, x1, y1 in sheet_body_bbox_list:
            if x0 < end[0] < x1 and y0 < end[1] < y1:
                return False
        # Pin-clear: path doesn't cross another part's pin
        n_steps = int(round(PIN_STUB_LENGTH / PLACEMENT_GRID))
        for k in range(1, n_steps + 1):
            cx = pin_world[0] + direction[0] * PLACEMENT_GRID * k
            cy = pin_world[1] + direction[1] * PLACEMENT_GRID * k
            qx = int(round(cx * 100))
            qy = int(round(cy * 100))
            other = pin_world_index.get((qx, qy))
            if other is not None and other != (ref, pad):
                return False
        return True

    # Priority order: legacy +X (if clear), outward, perp+, perp-,
    # -outward. Legacy first preserves byte-identity for clean
    # cases. Outward second is the natural fix for left-side pins.
    # Perpendicular last-resort for dense clusters.
    plus_x = (1.0, 0.0)
    if _is_clear(plus_x):
        return legacy
    # +X is blocked; try the rest in priority order.
    # Perpendicular pair derived from outward direction.
    perp1 = (-outward[1], outward[0])   # rotate outward by +90°
    perp2 = (outward[1], -outward[0])   # rotate outward by -90°
    minus_outward = (-outward[0], -outward[1])
    for direction in (outward, perp1, perp2, minus_outward):
        if _is_clear(direction):
            j, r = _label_orientation_from_outward(direction)
            return (direction, j, r)
    # No clean cardinal; fall back to legacy (cosmetic body
    # overlap is preferred over net-merge risk).
    return legacy
```

Note: this drops the "extend outward until pin-clear" path
from the current resolver. The new behavior is "try all 4
cardinals at base distance; pick first clean". `_label_clear_endpoint`
still handles further extension once a direction is committed.

### 2. Enable `emitted_label_bboxes` when direction-aware

In `sch_writer.py:632-656`, the gate:

```python
text_obstacles=emitted_label_bboxes if not honor_spec_positions else None,
```

Change to:

```python
text_obstacles=emitted_label_bboxes if (not honor_spec_positions or direction_aware_labels) else None,
```

At all 4 call sites. This makes the `emitted_label_bboxes` list
participate as text obstacles whenever direction-aware is on,
independent of round-trip preservation. Subsequent labels see
prior labels and pick a non-stacking position.

Same change for `label_text_obstacles` extension at line
~656 — collect Reference + Value text bboxes whenever
direction_aware_labels=True.

### 3. Tests

Extend `test_directional_labels.py`:

- `test_resolver_outward_blocked_by_neighbor_body_uses_perp` —
  synthetic fixture: pin's outward direction points into a
  neighbor's body bbox; assert resolver picks one of the
  perpendicular cardinals (or legacy if all blocked).
- `test_resolver_all_blocked_falls_back_to_legacy` — fixture
  where every cardinal lands in some body; assert resolver
  returns legacy.
- `test_label_text_obstacles_active_with_direction_aware` —
  fixture with two adjacent pins emitting labels; second
  label sees first's bbox; assert positions differ.
- `test_solar_charger_label_body_overlap_drop_v2` — full
  pipeline. Target: 34 → ≤ 15 on subsystem_0 (currently 36
  per metric; combined sheets = 40).

### 4. Benchmark + render

Run `scripts/benchmark_solar_charger_tighten.py --label multicardinal`
and quote:
- ERC total + per-type breakdown (target: ≤ 32, ideally 32)
- Any-body overlap pairs from `_count_label_body_overlaps.py`
- Output dir

**OPEN PNGs IN VS CODE** at end:
```bash
code renders/phase_4d_trace_tighten/multicardinal/subsystem_0.png \
     renders/phase_4d_trace_tighten/multicardinal/subsystem_1.png
```

### Decision constraints

- **mcu_touch_display round-trip MUST PASS** (test_roundtrip_fidelity
  net-set preservation). With direction_aware_labels=False
  (default), this is preserved by construction.
- **voltage_divider byte-identical** preserved.
- ERC stays ≤ 32. Anything new is a regression.
- Solar_charger any-body-overlap pairs (subsystem_0 + subsystem_1
  combined): 40 → target ≤ 18 (-55%). If you achieve ≤ 12,
  tighten; if ≤ 20, document why.
- All cardinals get the pin-coincidence check — net merges are
  hard ERC failures, never accept them.

## Exit criteria

- mcu_touch_display preserves net-set
- voltage_divider byte-identical
- ERC ≤ 32 on solar_charger
- Overlap pairs ≤ 18
- Renders opened in VS Code

## Don't touch

- Trace solver internals
- Power-symbol L-detour (separate path; out of scope this slice)
- Upstream keepout / placement / FR
- The base `_label_clear_endpoint` extension loop — it still
  iterates in whatever direction the resolver picks

## What to return

1. Files changed
2. pytest summary; confirm `test_roundtrip_fidelity` count
3. Solar_charger metrics: ERC, overlap count before (40) vs after
4. Branch + worktree
5. mcu_touch_display status
6. Decision conflicts — especially if perpendicular cardinals
   create new ERC issues (net merges via perpendicular path)
7. PNG confirmation

Target `git diff main` under 250 lines.

If perp directions cause net merges, ABORT the perp path and
ship multi-cardinal limited to (outward, -outward) + legacy
fallback. Better partial than broken.

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:766` — resolver
- `kicad_mcp/authoring/sch_writer.py:632-656` — text obstacle
  gate
- `kicad_mcp/tests/test_directional_labels.py`
- `scripts/_count_label_body_overlaps.py`
- `scripts/benchmark_solar_charger_tighten.py`
