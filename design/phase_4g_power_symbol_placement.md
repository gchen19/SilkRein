# Phase 4g — Power symbol placement (keepout-aware)

Status: SCOPE (drafted 2026-05-16). Follow-on to the bbox-correctness +
no_connect tracking work in commits `d66c6f6` / `c6afaa1` / `3dddac7` /
`81a16ef`. The bbox math is now accurate; the placement code that
decides WHERE to put rail / GND / PWR_FLAG symbols is wrong.

## The problem

User's framing: *"symbols shouldn't be in that pin area — it should
have been a keepout zone."* The `pin_text` bbox already represents
the keepout (pin LINE + pin number + pin name, from pin tip into body
interior). Currently NOTHING in the emitter respects this keepout
when placing power-related symbols.

Three concrete bugs surfaced by `two_ics_one_passive.png` after the
bbox fixes landed — each currently xfailed in
`tests/test_audit_trace_vs_body.py`:

| # | bug | metric | reproducer |
|---|---|---|---|
| **G1** | PWR_FLAG diamond sits inside the pin-line keep-out zone | `pin_text × power_symbol > 0` | `two_ics_direct`, `two_ics_one_passive`, `decoupler_chain` |
| **G2** | Rail symbols overlap each other on close-pitch pins | `power_symbol × power_symbol > 0` | Same 3 fixtures (10.16 mm pin span vs 5.52 mm rail bbox = 0.88 mm overlap in the middle) |
| **G3** | (Latent) rail symbol's lateral text overflow for long net names like `+3V3` / `VBUS` | `body × power_symbol > 0` for some fixtures | Caught by current audit since `c6afaa1`; not currently failing because the affected fixtures don't have these net names — would surface on solar_charger |

Root cause is in `kicad_mcp/authoring/sch_writer.py::strat == "power"`
(line ~1713 → 1962):

- **Rail / GND anchor** is placed at `pin_world + first_outward *
  PLACEMENT_GRID` — one grid step from the pin tip, no awareness of
  neighbouring power symbols on the same chip.
- **PWR_FLAG anchor** is `(rail_anchor.x + PIN_STUB_LENGTH,
  rail_anchor.y)` — blindly `+X` from the rail, regardless of which
  way the pins face. For any chip whose pins point `-X` (body on the
  right of pin column — connectors, SOIC stand-ins), this lands the
  flag INSIDE the body's pin-line zone.

## Decisions taken

| # | decision | rationale |
|---|---|---|
| 1 | **Keep the existing bbox math** (post-`3dddac7`). Don't shrink rail bboxes to "fix" G2 — the bbox math reflects the actual rendered glyph, and shrinking it would hide a real placement problem. | The bbox is ground truth; the placer must respect it. |
| 2 | **PWR_FLAG goes on the same wire as its rail** (not co-anchored). | KiCad ERC binds by-name; the wire keeps the visual connection between rail + flag. Co-anchoring would visually overlap the two glyphs. |
| 3 | **Place PWR_FLAG by candidate-set search**: try in order (a) `outward + 2*PIN_STUB_LENGTH` past the rail tip, (b) perpendicular ±PIN_STUB_LENGTH, (c) original `+X` (the current behavior). Accept the first candidate that clears the obstacle pool. | Avoids hard-coding a single placement strategy; explores multiple geometries and picks the one that fits. |
| 4 | **For G2 (rail × rail overlap)**: stagger rail anchors along outward when neighbouring rails on the same chip would collide. First rail at `pin + 1*grid`, second at `pin + 2*grid`, etc. | Cheapest fix that maintains the visible per-pin rail convention. Alternative — combining adjacent rails into a single rail with multiple pin-stubs — is bigger architectural change. |
| 5 | **Resolver gets new candidate moves**: shift along outward by N grid units (1, 2, 3, 4) for power-symbol items, in addition to the current rotation candidates. | Closes the loop — when emitter places rail-then-flag, the resolver can spread either one along outward if a collision is detected. |
| 6 | **Default-off behind `use_keepout_aware_power_placement` flag** with the audit suite opting in. | Preserves byte-canaries (solar_charger byte-equivalent on default-off). |

## Deferred

| # | item | reason |
|---|---|---|
| D1 | **Combined-rail emission** (one rail symbol per power net per chip, with multiple pin stubs feeding it) | Bigger refactor; the current per-pin model is what solar_charger expects. Revisit if Tier-3+ chip fixtures have so many power pins that staggered rails consume too much space. |
| D2 | **Rail rotation as a candidate move** (rotate rail 180° when it would otherwise hit the chip body) | The current strat="power" code already does this via `conv_oy`; the bug is that it doesn't re-pick rotation when neighbouring rails appear. |
| D3 | **Stitch power symbols across multiple connected pins into one** (e.g. four parallel GND pins → one GND symbol on a bus) | Visual sugar; not a correctness issue. |

## Module layout

```text
kicad_mcp/authoring/sch/
├── power_symbols.py          # MODIFY. Add place_power_symbols(parts, nets, pool)
│                             #   - One coordinated pass per chip + net combination
│                             #   - Picks rail / GND anchor, PWR_FLAG anchor
│                             #   - Returns list[PlacementDecision]
└── annotation_collisions.py  # MODIFY. resolver gains
                              #   - "shift along outward by N grid units" candidates
                              #     for power_symbol items
                              #   - Per-item outward field tracked on AnnotationItem

kicad_mcp/authoring/sch_writer.py    # MODIFY. strat == "power" delegates to
                                     # place_power_symbols() instead of the
                                     # current inline loop.
```

## Algorithm — keepout-aware power placement

### Per-chip pre-pass

Before per-net emission, walk each chip and identify all power pins
(pins that connect to nets matching `_power_symbol_for(net) is not
None`). For each chip:

1. Group power pins by net (VCC, GND, +3V3, etc.).
2. For each net's pins on this chip:
   - **Rail anchor candidates**, in order:
     - `(pin + outward * 1*grid)` — current default
     - `(pin + outward * 2*grid)` — staggered out one extra step
     - `(pin + outward * 3*grid)` — staggered out two extra steps
   - Pick the first candidate whose computed bbox doesn't overlap any
     already-placed obstacle (body, pin_text, other power_symbol).
   - If none clear → emit at `1*grid` (the current default) and warn.

### Per-net PWR_FLAG placement

For each net that needs a PWR_FLAG (one per net globally, on the
chosen home sheet):

1. **Anchor candidates**, in order:
   - `rail_anchor + outward * 2 * PIN_STUB_LENGTH` (past the rail arrow tip)
   - `rail_anchor + perpendicular_CW * PIN_STUB_LENGTH`
   - `rail_anchor + perpendicular_CCW * PIN_STUB_LENGTH`
   - `rail_anchor + (PIN_STUB_LENGTH, 0)` (the current default — fallback)
2. Pick the first candidate that clears the pool.
3. Emit a connecting wire from `rail_anchor` to the chosen `flag_pos`.

### Resolver candidate expansion (annotation_collisions)

For items of kind `power_symbol`, when `_try_outward_shifts` runs:

- Extend the shift-distance set from current `(1.27, 2.54, 5.08)` to
  include `(7.62, 10.16)` for power symbols specifically.
- Track the symbol's `outward_direction` on `AnnotationItem` so the
  shift is along the correct axis (currently the resolver doesn't
  know which way is "out").

## Audit assertions

The audit already enforces what we need (commit `81a16ef`):

| pair | target | enforces |
|---|---|---|
| `body × power_symbol` | 0 | G3 — text overflow into body |
| `pin_text × power_symbol` | 0 | G1 — PWR_FLAG / rail in pin zone |
| `power_symbol × power_symbol` | 0 | G2 — overlapping rails |

The 3 xfailed fixtures will flip to xpass as each bug is fixed.

## Fixture corpus

Existing fixtures already cover all three bugs:

- `two_ics_direct.spec.json` — exercises G1, G2 (PWR_FLAG inside pin zone + adjacent VCC/GND rails on the same chip).
- `two_ics_one_passive.spec.json` — same as above; primary repro the user pointed at.
- `decoupler_chain.spec.json` — exercises G1, G2 with 5 caps sharing rails.
- `power_symbol_dense.spec.json` (Suite B) — 4 caps in a row, dense per-pin power symbols.

New fixtures to add post-fix:

| name | purpose |
|---|---|
| `wide_rail_text.spec.json` | One chip with VBUS, +3V3, +12V power pins. Stresses G3 (text overflow into body). Add to Suite A trace_vs_body. |
| `mcu_many_power_pins.spec.json` | 8-pin VCC + 4-pin GND on a single TSSOP-20. Stresses the per-chip staggering (decision #4) at scale. |

## Implementation order

1. **Resolver shift-along-outward candidates** (~150 LOC, ~3 hours)
   - Add `outward_direction: tuple[float, float] | None` to `AnnotationItem`
   - Extend `_try_outward_shifts` to walk `(1.27, 2.54, 5.08, 7.62, 10.16)` for power_symbol kind
   - Set `outward_direction` when constructing AnnotationItem from parsed power_symbol
2. **PWR_FLAG candidate-search placement** (~100 LOC, ~2 hours)
   - In `sch_writer.py::strat == "power"`, replace the hard-coded `flag_pos = (..., +X)` with a candidate-search loop
   - Build a temporary pool of just the bodies + pin_text + already-emitted power symbols for collision checking
3. **Rail staggering for close-pitch pins** (~150 LOC, ~3 hours)
   - In `sch_writer.py::strat == "power"`, when emitting multiple rails on the same chip, increment the outward offset to avoid bbox collisions
   - Emit longer connecting wires (multi-segment if needed)
4. **`wide_rail_text` + `mcu_many_power_pins` fixtures** (~50 LOC, ~1 hour)
5. **Remove xfail markers** when assertions flip to xpass.

Total: ~450 LOC, ~1 day of focused work.

## Open questions for the implementer

1. **Should rail staggering preserve byte-canaries when there's no overlap?** I.e., only stagger when an overlap is DETECTED, not pre-emptively. **Recommendation:** yes — keep first rail at `pin + 1*grid`; only stagger 2nd, 3rd, etc. when overlap detected.
2. **When PWR_FLAG candidate search exhausts all options, what's the fallback?** Current behavior emits at `+X` regardless. **Recommendation:** keep that as the documented final fallback + emit a warning so callers can see which net failed.
3. **Should the resolver's new shift candidates work for ALL items (not just power_symbol)?** Labels could benefit too. **Recommendation:** start with power_symbol only; revisit if Suite B (label_placement) needs it.

## Out of scope

- **PCB-side power placement.** This is schematic-only.
- **Combined rails per chip** (D1) — separate slice if needed later.
- **Hierarchical sheet routing of power flags** — current per-sheet
  PWR_FLAG model with `skip_pwr_flag_for` already handles this.

## What this supersedes

The 3 xfailed fixtures in `tests/test_audit_trace_vs_body.py`
(`two_ics_direct`, `two_ics_one_passive`, `decoupler_chain`) — their
xfail markers should be removed as each item ships. The bbox math
fixes shipped in commits `d66c6f6` / `c6afaa1` / `3dddac7` /
`81a16ef` are pre-requisites; this slice closes the placement loop
that uses them.
