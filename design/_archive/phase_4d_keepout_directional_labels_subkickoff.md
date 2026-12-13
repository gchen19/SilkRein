# Sub-kickoff brief — Direction-aware net labels

This brief is handed to a subagent verbatim. Worktree-isolated.

You are fixing the **structural root cause of label-on-body
overlaps on solar_charger**: `_label_clear_endpoint` defaults
to placing every label-stub at `pin + (+5.08mm, 0)`, regardless
of the pin's actual outward direction. For pins on the LEFT
side of a body (STM32 left-side pins, connector pins, etc.),
this puts the label INSIDE the body proper. Extending +X
further just goes DEEPER. The +X extension loop can never
escape.

The fix is **direction-aware labels**: emit each label-stub
in the pin's **outward direction**, not always +X.
`_pin_outward_unit(part, pad, catalog)` already exists at the
catalog level and is used by the power-symbol path at
`sch_writer.py:997`. Apply the same pattern to net labels.

**The user is frustrated. This slice must produce real visible
improvement.** Empirically the STM32 region of solar_charger
subsystem_0 has ~25 labels stacked INSIDE the body — those
should ALL clear with direction-aware emission.

Expected payoff: solar_charger label-body overlaps **47 → ≤ 15**
(close ≥ 70%). ERC stays ≤ 33. mcu_touch_display round-trip
preserved (with a fallback gate if needed). voltage_divider
preserved (its pins extend +X naturally; no-op for it).

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)`
allow-listed. If denied, stop + report.

## Read in order

1. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:149-330` —
   `_label_clear_endpoint` (current +X-only default + extension).
2. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:985-1050` — the
   power-symbol L-detour. Note line 997:
   `outward = _pin_outward_unit(part, pad, catalog)`. This is
   the exact API + pattern to mirror for net labels.
3. `kicad_mcp/kicad_mcp/authoring/sch/symbol_catalog.py` —
   `pin_outward_unit` definition. Returns `(ox, oy)` unit
   vector pointing away from body.
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:1085-1230` — the
   4 call sites of `_label_clear_endpoint` (PER_PIN_LABEL,
   hierarchical_label, global_label, plain label branches).
   Each currently:
   - Calls `_pin_world_position(placed[ref], pad, catalog)`
   - Calls `_label_clear_endpoint(pin_world, n.name, ...)`
   - Emits wire `pin_world → stub_end`
   - Emits label at stub_end with `justify="left"` (text rightward)
5. `kicad_mcp/tests/test_roundtrip_fidelity.py` — load-bearing
   canary. mcu_touch_display preserves net-set (electrical
   round-trip), possibly byte-identical too.
6. `kicad_mcp/examples/phase_4b_2/voltage_divider.kicad_sch` —
   the default-off byte-identical canary. Its resistors have
   pins extending +X (natural outward) — direction-aware change
   is a no-op here.

## Deliverables

### 1. Extend `_label_clear_endpoint` signature

Add `outward: tuple[float, float] = (1.0, 0.0)` kwarg. Default
preserves +X behavior for legacy callers (synthetic tests). All
4 production call sites pass `outward` explicitly.

```python
def _label_clear_endpoint(
    pin_world: tuple[float, float],
    label_text: str,
    body_bboxes: list[tuple[float, float, float, float]],
    *,
    outward: tuple[float, float] = (1.0, 0.0),
    own_ref_bbox: Optional[...] = None,
    font_size_mm: float = 1.27,
    base_stub_length: float = PIN_STUB_LENGTH,
    text_obstacles: Optional[...] = None,
    existing_wires: Optional[list] = None,
    pin_world_index: Optional[dict] = None,  # from bundle, if landed
    own_ref: Optional[str] = None,            # from bundle, if landed
    own_pad: Optional[str] = None,            # from bundle, if landed
) -> tuple[float, float]:
```

### 2. Default endpoint follows outward direction

Replace the hardcoded +X default (line ~188):

```python
# Old:
if not obstacles and not text_obs:
    return (pin_world[0] + base_stub_length, pin_world[1])

# New:
default_end = (
    pin_world[0] + outward[0] * base_stub_length,
    pin_world[1] + outward[1] * base_stub_length,
)
if not obstacles and not text_obs:
    return default_end
```

Same default replacement at the give-up case (line ~270):

```python
# Old:
return (pin_world[0] + base_stub_length, pin_world[1])

# New:
return default_end
```

### 3. Extension iterates along outward direction

Replace the +X extension loop (lines ~287-298):

```python
# Old:
end = (pin_world[0] + base_stub_length, pin_world[1])
if not _collides(end):
    return end
extra = step  # step = PLACEMENT_GRID
while extra <= _LABEL_DETOUR_MAX_MM + 1e-6:
    cand = (pin_world[0] + base_stub_length + extra, pin_world[1])
    ...

# New:
end = default_end
if not _collides(end):
    return end
extra = step
while extra <= _LABEL_DETOUR_MAX_MM + 1e-6:
    cand = (
        pin_world[0] + outward[0] * (base_stub_length + extra),
        pin_world[1] + outward[1] * (base_stub_length + extra),
    )
    ...
```

Same for the shortened-stub fallback (B3) if it survives — apply
outward direction there too.

### 4. Compute outward at each call site

At each of the 4 `_label_clear_endpoint` call sites (~lines 1085,
1140, 1219, 1277 — verify with grep), compute outward and pass it:

```python
pin_world = _pin_world_position(placed[ref], pad, catalog)
outward = _pin_outward_unit(placed[ref], pad, catalog)
stub_end = _label_clear_endpoint(
    pin_world, n.name, label_shift_obstacles,
    outward=outward,
    own_ref_bbox=sheet_body_bboxes.get(ref),
    text_obstacles=emitted_label_bboxes if not honor_spec_positions else None,
    existing_wires=solver_segments + emitted_label_stub_segments,
)
```

(If `_pin_outward_unit` raises on missing-pin or unknown-symbol,
default to `(1.0, 0.0)`.)

### 5. Label justification follows outward

Each `_emit_label`, `_emit_hierarchical_label`, `_emit_global_label`
call currently passes `justify="left"` (text extends rightward
from anchor). For non-+X outward, the label text needs to extend
AWAY from the body in the outward direction:

| `outward` | `justify` | rotation_deg | rationale |
|---|---|---|---|
| `(1, 0)` | `"left"` | 0 | current default; text rightward |
| `(-1, 0)` | `"right"` | 0 | text leftward (away from right-side body) |
| `(0, 1)` | `"left"` | 90 | text upward; rotation puts +X local = +Y world |
| `(0, -1)` | `"right"` | 90 | text downward; rotation + flipped justify |

Add a helper:

```python
def _label_orientation_from_outward(
    outward: tuple[float, float],
) -> tuple[str, int]:
    """Return (justify, rotation_deg) for a label at a stub
    endpoint whose pin extends in ``outward`` direction.

    The text must extend AWAY from the body (in the +outward
    direction). For horizontal pins (outward Y ≈ 0), rotation
    stays 0 and justify flips left/right. For vertical pins
    (outward X ≈ 0), rotation flips to 90 and justify flips
    based on Y sign.

    Diagonal outward (rare; only on rotated symbols with
    non-axis-aligned pin orientations) snaps to the nearest
    cardinal — preserves +X behavior on edge cases.
    """
    ox, oy = outward
    if abs(ox) > abs(oy):
        # Horizontal
        return ("left" if ox >= 0 else "right", 0)
    # Vertical
    return ("left" if oy >= 0 else "right", 90)
```

Pass the computed `justify` + `rotation_deg` into each
`_emit_*_label` call.

`_emit_label` and friends already accept a `justify` parameter
and (for hier/global) a `rotation_deg`. Verify signatures.

### 6. Round-trip fallback gate

The most likely regression: mcu_touch_display extracted spec
has labels at OLD +X positions. New direction-aware emission
moves them. If `test_roundtrip_fidelity` byte-checks
mcu_touch_display, this fails.

Two paths:
- **(a)** If the canary only checks net-set (not byte-equality):
  direction-aware emission preserves net-set as long as
  endpoint coords don't coincide with foreign pins. Should be
  fine.
- **(b)** If the canary byte-checks: add a kwarg
  `direction_aware_labels: bool = True` to `build_sch`,
  defaulting True. The benchmark script passes True
  explicitly. mcu_touch_display test or fixture passes False
  to preserve source byte-identity.

Run the test FIRST. Determine which canary mode is enforced.
Apply (b) only if byte-equality matters.

### 7. Tests

- **`test_label_clear_endpoint_outward_left_default`** — outward=(-1, 0),
  no obstacles, default endpoint = pin + (-5.08, 0).
- **`test_label_clear_endpoint_outward_up_default`** — outward=(0, 1),
  no obstacles, default endpoint = pin + (0, 5.08).
- **`test_label_orientation_horizontal`** — outward=(1,0) →
  ("left", 0); outward=(-1,0) → ("right", 0).
- **`test_label_orientation_vertical`** — outward=(0,1) →
  ("left", 90); outward=(0,-1) → ("right", 90).
- **`test_label_clear_endpoint_extends_in_outward_direction`** —
  fixture: body to the LEFT of pin (outward = (-1, 0)); body
  forces extension further left; assert returned endpoint has
  more-negative X than default.
- **`test_solver_off_byte_identical_voltage_divider`** —
  Voltage_divider's resistors have +X outward; direction-aware
  is no-op. Must preserve byte-identity.
- **`test_solar_charger_label_body_overlap_drop`** — target
  47 → ≤ 15 (target -70%). If you achieve ≤ 10, tighten; if
  ≤ 20, document why the residual exists (likely small bodies
  + same-side label crowding).

### 8. Benchmark + render

Run `scripts/benchmark_solar_charger_tighten.py --label
directional-labels` and quote:
- ERC total + per-type breakdown (target: ≤ 33)
- Label-body overlap count (47 → target)
- Output dir path

**Open the result PNGs in VS Code** at the end:
```bash
code renders/phase_4d_trace_tighten/directional-labels/subsystem_0.png \
     renders/phase_4d_trace_tighten/directional-labels/subsystem_1.png
```

### Decision constraints

- **mcu_touch_display round-trip MUST PRESERVE NET-SET.** If
  the canary is net-set-only, you're fine. If byte-equality
  is required, use the `direction_aware_labels` flag option.
- **voltage_divider byte-identical** — its outward is +X so
  direction-aware is a no-op. Must pass.
- **ERC stays ≤ 33** on solar_charger.
- **Solar_charger overlap drop ≥ 50%** is the minimum.
  70%+ (47 → ≤ 14) is the goal. If you can't hit ≥ 50%, abort
  and report — something else is wrong.
- DO NOT touch trace_solver internals, power-symbol L-detour,
  upstream keepout/placement, FR.
- DO NOT introduce new flags beyond `direction_aware_labels`
  if byte-canaries force it.

## Exit criteria

- mcu_touch_display preserves net-set (byte if needed)
- voltage_divider byte-identical preserved
- All existing tests pass (or have explicit migration plan)
- ERC stays 33 on solar_charger
- Solar_charger overlap drop ≥ 50%, ideally ≥ 70%
- Renders opened in VS Code at end

## Don't touch

- Trace solver internals
- Power-symbol L-detour
- Upstream keepout / placement / FR
- The +X-extension shortened-stub fallback (B3) — apply
  outward there too, but don't rewrite the logic
- The bundle's K-B / K-C-narrow (worktree-only; this slice
  can branch off current main without those)

## What to return

1. Files changed (path + one-line rationale each)
2. pytest summary (one line). Explicitly confirm
   `test_roundtrip_fidelity` pass count.
3. Solar_charger metrics: ERC + breakdown, overlap count
   before (47) vs after, output dir.
4. Branch + worktree path.
5. mcu_touch_display round-trip status (net-set preserved? byte?)
6. **Whether `direction_aware_labels` flag was needed** (byte
   canary path) or not (net-set canary path).
7. Decision conflicts — especially if direction-aware
   emission breaks some other test we hadn't anticipated.
8. Confirmation that PNGs were opened in VS Code.

## Final sanity check

- mcu_touch_display passes
- voltage_divider byte-identical
- `git diff main` reviewable in under 350 lines
- Renders open in VS Code

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:149-330` — function to extend
- `kicad_mcp/authoring/sch/symbol_catalog.py` — `pin_outward_unit`
- `kicad_mcp/authoring/sch_writer.py:1085-1230` — 4 call sites
- `kicad_mcp/tests/test_roundtrip_fidelity.py` — canary
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
