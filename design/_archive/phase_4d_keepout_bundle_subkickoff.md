# Sub-kickoff brief — Keepout bundle: K-B + K-C-narrow + gate flip + SINGLE_LABEL routing

This brief is handed to a subagent verbatim. Worktree-isolated.

You are implementing **the keepout bundle** — three coupled changes
plus the SINGLE_LABEL routing piece. The prior K-E-c attempt
correctly identified that the gate flip alone produces regressions
(mcu_touch_display nets 66→57; solar_charger ERC 33→46). This
bundle ships the prerequisites (raise cap, endpoint-coincidence
guard) ALONGSIDE the gate flip in one slice so the integrated
effect is what gets measured.

The user's directive: **"none of these schematics are pleasant to
look at"** — we need real visible improvement, not another dormant
infra slice. 5 of 6 slices since tighten-10 have been dormant; this
one must be the exception.

Expected payoff: solar_charger label-body overlaps **47 → ≤ 10**.
ERC stays 33. mcu_touch_display round-trip preserved.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## Read in order

1. `~/SilkRoute/design/phase_4d_keepout_label_body_investigation_report.md`
   — original investigation. The "dormant predicate" finding is
   correct; the "drop the gate" recommendation is incomplete.
2. The previous K-E-c agent's findings (in this conversation's
   prior turn) — they ran the gate flip and got mcu_touch_display
   nets 66 → 57, solar_charger ERC 33 → 46. Three blockers:
   (a) emitter-generated labels overlap bodies even in
   round-trip mode; shifting merges nets via endpoint coincidence
   (b) 15mm cap exhausts inside wide IC bodies (STM32 = 25.4mm)
   (c) wire-aware predicate catches crossings but not endpoint
   coincidence — different hazard.
3. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:140-330` —
   `_label_clear_endpoint`. Specifically:
   - Line 150: `_LABEL_DETOUR_MAX_MM = 15.0` (K-B target)
   - Lines 274-280: `_collides` predicate (K-C-narrow extension
     point)
   - Lines 287-298: +X extension loop (where K-C-narrow check
     fires)
4. `kicad_mcp/kicad_mcp/authoring/sch_writer.py:614-660` — the
   two gates to flip. Specifically:
   - Line 623-625: `label_shift_obstacles = [] if honor_spec_positions else list(sheet_body_bbox_list)`
   - Line 632-656: `label_text_obstacles` collection ALSO gated
     by `if not honor_spec_positions:`
5. `kicad_mcp/kicad_mcp/authoring/sch/constants.py:16` —
   `PIN_STUB_LENGTH = 5.08`, `WIRE_GRID = 1.27`. For
   endpoint-coincidence detection you'll want to know pin-tip
   stub-end coords, which are `pin_world + (PIN_STUB_LENGTH, 0)`
   for the legacy path.
6. `kicad_mcp/tests/test_roundtrip_fidelity.py` — load-bearing
   canary. MUST PASS UNCHANGED.

## Deliverables

### 1. K-B: Raise `_LABEL_DETOUR_MAX_MM`

At `sch_writer.py:141-150`, replace:

```python
# Phase 4c-keepout-tighten-3: Stub-extension cap when the default
# +X label endpoint collides with a body. 15 mm is enough room to
# clear an SOIC-14 body width or step around a typical decoupling
# cap, narrow enough that an unsolvable case still warns rather
# than wandering across the page.
_LABEL_DETOUR_MAX_MM = 15.0
```

with:

```python
# Phase 4c-keepout-tighten-3: Stub-extension cap when the default
# +X label endpoint collides with a body. Phase 4d-keepout-K-B:
# Raised to 30 mm to escape wide IC bodies (STM32 = 25.4 mm,
# QFN-64 = 9 mm, BGAs up to 19 mm). The cap is still tight
# enough that pathological dense-cluster cases warn rather than
# wandering across the page (typical sheet width ~250 mm).
_LABEL_DETOUR_MAX_MM = 30.0
```

If 30mm causes labels to wander too far visually on solar_charger,
try 25mm. Report the empirical choice.

### 2. K-C-narrow: Endpoint-coincidence predicate

Add a new inner predicate inside `_label_clear_endpoint` (next
to `_stub_crosses_wire`):

```python
def _stub_end_coincides_with_pin_or_wire_endpoint(
    anchor: tuple[float, float],
) -> bool:
    """Phase 4d-keepout-K-C-narrow: catch the net-merge hazard
    where a shifted label-stub's endpoint lands exactly on
    another net's pin tip OR another wire's terminal endpoint.
    KiCad bonds by coord-coincidence; two wires meeting at the
    same coord merge their nets electrically — different from
    crossing (which doesn't merge).

    ``pin_world_index`` (keyed (round(x,4), round(y,4)) → (ref,
    pad)) is built once at build_sch entry and threaded in. A
    candidate anchor that matches a non-own pin coord is forbidden.

    For wire endpoints: examine ``existing_wires`` for any whose
    ``a`` or ``b`` equals (or is within tolerance of) the
    candidate anchor on a DIFFERENT net. Forbidden.
    """
    if pin_world_index is None and not existing_wires:
        return False
    key = (round(anchor[0], 4), round(anchor[1], 4))
    if pin_world_index is not None:
        pin_owner = pin_world_index.get(key)
        if pin_owner is not None and pin_owner != (own_ref, own_pad):
            return True
    if existing_wires:
        for w in existing_wires:
            if w.net_name == label_text:
                continue
            for end in (w.a, w.b):
                if (abs(end[0] - anchor[0]) < 0.05 and
                        abs(end[1] - anchor[1]) < 0.05):
                    return True
    return False
```

Where:
- `pin_world_index` is a new kwarg (Optional, dict keyed by
  rounded coord → (ref, pad) tuple). Build it at build_sch entry
  from `placed` + catalog. Pass through to `_label_clear_endpoint`.
- `own_ref`, `own_pad` are new kwargs (Optional, identifies the
  pin this label belongs to so we don't false-positive on it).
- The tolerance `0.05` mm catches +/- one round-tripped float
  digit without false-positiving on legitimate near-but-not-equal
  coords.

Add to the `_collides` chain:

```python
def _collides(anchor: tuple[float, float]) -> bool:
    return (_label_anchor_inside_body(anchor)
            or _label_midpoint_inside_body(anchor)
            or _label_text_collides(anchor)
            or _stub_crosses_wire(anchor)
            or _stub_end_coincides_with_pin_or_wire_endpoint(anchor))
```

The +X extension loop now also skips endpoint-coincidence
candidates, falling back to legacy on no-fit (existing behavior
preserved).

### 3. Gate flip: drop the `honor_spec_positions` empty-list guards

At `sch_writer.py:623-625`, replace with:

```python
# Phase 4d-keepout-K-E-c: always pass the body bbox list.
# Combined with K-B (raised cap) + K-C-narrow (endpoint-coincidence
# guard), the predicate produces minimal-shift output that
# preserves round-trip connectivity AND closes solar_charger
# overlaps. Clean round-trips no-op via the predicate's
# zero-collision short-circuit.
label_shift_obstacles: list[tuple[float, float, float, float]] = (
    list(sheet_body_bbox_list)
)
```

At `sch_writer.py:632-656`, remove the `if not honor_spec_positions:`
guard. Always collect Reference + Value text bboxes.

### 4. SINGLE_LABEL routing through `_label_clear_endpoint`

The previous K-E-c agent shipped this piece narrowly with
`base_stub_length=0.0` — preserved their work pattern. Apply it
here. Locate `kicad_mcp/authoring/trace_solver/label_placement.py`
+ the SINGLE_LABEL emit branch in `sch_writer.py` (around line
770 per prior investigation). Route the `decision.anchor`
through `_label_clear_endpoint(..., base_stub_length=0.0)` so
SINGLE_LABEL anchors shift to clear bodies the same way
PER_PIN_LABEL anchors do.

Emit a connecting wire from the original anchor to the shifted
anchor if they differ. Reference the prior K-E-c agent's
implementation pattern (worktree
`worktree-agent-a0df801b970191c17` has the working code).

### 5. Tests

- **`test_solar_charger_label_body_overlap_drop`** — enumerate
  label-body overlaps; assert 47 → ≤ 10. If you only achieve
  ≤ 15, accept the actual number; document why.
- **mcu_touch_display round-trip** in `test_roundtrip_fidelity.py`:
  MUST PASS UNCHANGED. If it regresses, abort the gate flip
  and ship K-B + K-C-narrow + SINGLE_LABEL routing alone (still
  expected to produce some improvement; report numbers).
- **voltage_divider byte-identical canary** — must pass.
- **All `honor_spec_positions=True` tests** —
  test_phase_4c_text_2.py, test_trace_tighten_annotation_dedup.py,
  test_trace_tighten_label_wire_aware.py. All must pass.
- **K-B unit test** — synthetic fixture with 20mm body; label
  default endpoint is inside; assert post-shift endpoint is
  outside (would fail with 15mm cap).
- **K-C-narrow unit test** — synthetic fixture with a non-own
  pin at the natural shifted endpoint coord; assert
  `_pick_detour_x`-style fallback engages.

### 6. Benchmark + render

Run `scripts/benchmark_solar_charger_tighten.py --label keepout-bundle`.
Quote:
- ERC total + per-type breakdown (target: stays 33)
- Label-body overlap count (47 → target)
- Output dir path

Open the resulting `subsystem_0.png` and `subsystem_1.png` in
VS Code (the `show-in-vscode` skill or `code <path>`) at the end
so the user can eyeball the improvement.

### Decision constraints

- **mcu_touch_display round-trip MUST PASS UNCHANGED.** With K-C-narrow
  in place, the gate flip should preserve nets (endpoint-coincidence
  guard catches the merge hazards that broke prior attempt). If it
  STILL regresses, abort gate flip; ship the rest.
- **voltage_divider byte-identical** preserved.
- ERC stays ≤ 33. New ERC errors are blockers.
- Solar_charger overlaps drop ≥ 50% (47 → ≤ 23) is the MINIMUM
  acceptable. 75%+ (47 → ≤ 12) is the goal. Past 90% (47 → ≤ 5)
  the residual is probably structural (label inside its own
  pin-cluster body, unavoidable).
- If you have to abort the gate flip, ship K-B + K-C-narrow +
  SINGLE_LABEL routing and quote: what overlap reduction did
  THOSE alone produce?
- No new flags. Data-driven only.
- DO NOT touch trace_solver / power-symbol / placement / FR.

## Exit criteria

- mcu_touch_display round-trip passes unchanged
- voltage_divider byte-identical preserved
- All existing `honor_spec_positions=True` tests pass
- ERC stays 33
- Solar_charger overlaps drop ≥ 50%, ideally ≥ 75%
- Renders opened in VS Code at end for visual confirmation

## Don't touch

- The predicate body's existing predicates
  (`_label_anchor_inside_body`, etc.) — only ADD `_stub_end_coincides_*`
- Trace solver internals
- Power-symbol L-detour (tighten-14 territory)
- Upstream keepout / placement / FR
- `PIN_STUB_LENGTH`, `WIRE_GRID`, `PLACEMENT_GRID` constants

## What to return

1. Files changed (path + one-line rationale)
2. pytest summary (one line). EXPLICITLY confirm
   `test_roundtrip_fidelity` pass count.
3. Solar_charger metrics:
   - ERC + per-type breakdown
   - Label-body overlap count before (47) vs after
   - Output dir path
4. Branch + worktree path
5. mcu_touch_display round-trip status with rationale
6. **If you aborted the gate flip**: what fraction of overlaps did
   K-B + K-C-narrow + SINGLE_LABEL alone close?
7. Decision conflicts — especially if K-C-narrow itself causes
   regressions, or if 30mm cap creates visually ugly long stubs

## Final sanity check

- mcu_touch_display passes
- voltage_divider byte-identical
- `git diff main` reviewable in under 350 lines (bundle is
  bigger than typical; OK up to 350)
- Renders opened in VS Code

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:140-660` — both target regions
- `kicad_mcp/authoring/sch/constants.py` — PIN_STUB_LENGTH etc
- `kicad_mcp/tests/test_roundtrip_fidelity.py` — canary
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- Prior K-E-c worktree:
  `~/SilkRoute/.claude/worktrees/agent-a0df801b970191c17`
  (has SINGLE_LABEL routing implementation to reference)
- `design/phase_4d_keepout_label_body_investigation_report.md`
  — original investigation
