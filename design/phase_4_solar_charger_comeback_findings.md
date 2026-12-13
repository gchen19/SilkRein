# Solar_charger comeback — findings (2026-05-18)

After shipping Suites A/B/C/D/E, we rebuilt solar_charger from its source
schematic and audited the result against the same bbox-overlap metrics
the toy fixtures use. The comparison answers two questions: which toy
problems resolved their target failure modes in solar_charger, and which
new xfails (or new fixtures) should be added.

## Method

1. `extract_multi_sheet_spec(solar_charger/solar_charger.kicad_sch)` →
   `build_multi_sheet_project(..., honor_spec_positions=True,
   preserve_edits=False)`.
2. Render each sub-sheet to PNG under
   `renders/phase_4_solar_charger_comeback/<datetimed_label>/`.
3. Build per-sheet ObstaclePool, count Kind × Kind overlaps + ERC.
4. Audit the SOURCE schematic the same way for a baseline.

## Per-sheet results (key bars)

|                        | mcu_touch_display |              |       | charge_and_usb_pd |              |       |
|------------------------|-------------------|--------------|-------|-------------------|--------------|-------|
| Bar                    | Source            | Rebuild      | Δ     | Source            | Rebuild      | Δ     |
| body × wire            | 0                 | 68           | +68   | 18                | 34           | +16   |
| body × label           | 30                | 73           | +43   | 0                 | 46           | +46   |
| label × pin_text       | 39                | 91           | +52   | 0                 | 26           | +26   |
| label × label          | 0                 | 33           | +33   | 0                 | 24           | +24   |
| body × global_label    | 1                 | 6            | +5    | 2                 | 37           | +35   |
| global × wire          | -                 | 13           | -     | -                 | 31           | -     |
| body × body            | 0                 | 0            | 0     | 7                 | 7            | preserved |
| wire_thru_pin          | 0                 | 11           | +11   | 0                 | 7            | +7    |

ERC: 3 label_dangling + 4 power_pin_not_driven across the project.

## The headline finding

**The rebuild introduces ~250 new visual issues that aren't in the source.**
Solar_charger's hand-drawn version has a small number of pre-existing
overlaps (labels-on-bodies on mcu_touch_display, body × body at the USB-C
on charge_and_usb_pd) — all preserved through the round-trip. The MAJORITY
of overlaps in the rebuild are new, introduced by the emit pipeline.

## Which toy problems resolved what

Honest answer: **none of the Suite A-E learnings transferred to
solar_charger.** Suite A-E pass cleanly on toy fixtures but the dense
solar_charger rebuild fails on every dimension the toys check.

The root cause is **density**. Toy fixtures are 2-5 parts on an A4 sheet;
solar_charger sub-sheets are 60-80 parts on the same sheet area. The
trace solver and annotation_collisions resolver work correctly on the
toys because cross-net interference is minimal. Under solar_charger's
density they break down:

1. **Trace solver per-net obstacle awareness** (Suite A): the solver
   excludes endpoint refs' body bboxes via `_trim_body_for_pin` and adds
   non-endpoint pins via `pin_obstacles_by_ref`. Under low density this
   is enough. Under solar_charger's density, other nets' wires are added
   to obs sequentially (`emitted_segments_by_net`), but the SCORING
   penalty (1e6 for hard collision) gets dominated when ALL variants
   collide — the chooser picks "least bad", which can still produce a
   wire-through-body in cramped quarters. **68 new wire × body crossings
   on mcu_touch_display.**

2. **Label placement resolver** (Suite B): `resolve_annotation_collisions`
   shifts labels to deconflict, but doesn't model OTHER part bodies as
   keepout. Under density, a shifted label lands inside a neighboring
   part's body. **73 new body × label overlaps on mcu_touch_display.**

3. **Cross-net label awareness** (Suite E): the label-as-obstacle fix
   from session 357e849/42ae1bd handles cross-sheet (global/hier) but
   NOT sheet-local plain labels. Solar_charger has many per-pin
   `(label …)` emissions that crowd into adjacent pins' areas. **52 new
   label × pin_text overlaps on mcu_touch_display.**

4. **Per-pin label crowding** (Suite B coverage gap): nets emitting
   per-pin labels at adjacent pins of the same chip stack labels at
   adjacent y-coords. `cluster_at_connector.spec.json` covers the
   8-distinct-name case; solar_charger has the 50-label-on-MCU case
   where the resolver's local search can't deconflict them all. **33
   new label × label overlaps.**

5. **PWR_FLAG election + per-sheet emission** (Suite E coverage gap):
   the ERC fires 4 power_pin_not_driven errors — power-input pins on
   U2, U5, J4 that the elected PWR_FLAGs aren't driving. Likely either
   the election misses certain power-symbol-typed pins OR the FLAG is
   emitted on the wrong sheet for those nets. **4 ERC errors.**

## Plan: new fixtures + new xfails

### New fixture work needed

**`density_grid_4x4` (Suite A/B hybrid)** — 16 SOIC-style chips in a 4×4
grid with bus signals running between them. Reproduces the cross-net
wire interference that hits solar_charger. Targets `body × wire` and
`wire_thru_pin`.

**`label_storm` (Suite B)** — 1 large MCU (50+ pins) with per-pin labels
on every pin. Reproduces the resolver's local-search failure on label
density. Targets `label × label`, `label × pin_text`, `body × label`.

**`mixed_local_global_density` (Suite E)** — extend the cross-sheet
audit with a fixture that has BOTH dense per-pin labels AND cross-sheet
global_labels in the same sheet. Reproduces the interference between
the two label types.

**`pwr_flag_split_sheet` (Suite E)** — multiple sub-sheets, each with a
power_input pin on a different power net. Catches the case where the
elected PWR_FLAG sheet doesn't drive all input pins.

### New xfails to land

Add `tests/test_solar_charger_comeback.py` as a regression suite — runs
the rebuild and asserts the audit numbers stay AT or BELOW the current
values (250 issues). Each issue category gets an xfail with the gap
spelled out. Targets shrink one-by-one as new toy fixtures land that
exercise the relevant code path.

Example skeleton:

```python
_REBUILD_CEILING = {
    "mcu_touch_display": {
        "body_x_wire":      (68, "trace solver under density — needs density_grid_4x4"),
        "body_x_label":     (73, "label resolver doesn't model foreign bodies — needs label_storm"),
        ...
    },
    ...
}

@pytest.mark.xfail(strict=False)
def test_solar_charger_rebuild_does_not_regress():
    overlaps = count_overlaps_by_pair(...)
    for (a, b), (ceil, _reason) in _REBUILD_CEILING[sheet].items():
        actual = overlaps[(a, b)]
        assert actual <= ceil, f"{sheet} {a}×{b}: {actual} > {ceil} (regression)"
```

### What to NOT do

- Don't try to fix solar_charger directly. The toy fixtures are the
  level of abstraction we work at.
- Don't loosen Suite A-E bars to match solar_charger's failure mode —
  the toys are the contract, solar_charger needs its own ceiling.
- Don't add solar_charger to the main `pytest` run as a strict assertion
  yet — the rebuild has too many issues; gate behind a marker.

## Conclusion

Suite A-E gave us the vocabulary to MEASURE solar_charger's gap, but
the FIXES need new toy fixtures that reproduce the failure modes under
density. The comeback was successful in mapping the gap; the next 2-3
sessions should ship the four density fixtures above, and each new
fixture should drive a corresponding reduction in solar_charger's
rebuild audit numbers.

## Update — 2026-05-18: trace solver vs legacy path

The 250-issue baseline above was measured with `use_trace_solver=False`
(the default). Re-running with `use_trace_solver=True` exposes that the
modern trace-solver path already closes ~65-82% of the gap:

| Bar              | mcu legacy | mcu solver | Δ      | charge legacy | charge solver | Δ      |
|------------------|------------|------------|--------|---------------|---------------|--------|
| body × wire      | 68         | 6          | -91%   | 34            | 12            | -65%   |
| body × label     | 73         | 23         | -68%   | 46            | 19            | -59%   |
| label × pin_text | 91         | 40         | -56%   | 26            | 28            | +8%    |
| label × label    | 33         | 15         | -55%   | 24            | 8             | -67%   |
| wire_thru_pin    | 11         | 10         | -9%    | 7             | 0             | -100%  |

The original measurement effectively benchmarked the LEGACY label-and-stub
path, not the modern emission pipeline. The trace-solver path is the
authoritative baseline; the gap to close is much smaller than originally
stated.

**Trade-off**: trace-solver path triggers a different ERC profile:
7 → 252 hard violations, dominated by `label_dangling`. Labels shifted
by `resolve_annotation_collisions` get displaced past their pin-tip
bond; the wire-endpoint-rewrite logic doesn't always cover the case
when the original anchor was a pin tip (not a wire endpoint).

The remaining density-fixture plan still applies — toy fixtures that
isolate the surviving failure modes (label-storm, body-overlapping
labels under tight clearance, ERC label-dangling under aggressive
shifts) are the next session's work.

## Update — 2026-05-18: Stage 4 body-escape fallback to `_resolve_one_item`

Added a min-overlap fallback to `_resolve_one_item` that activates when
Stages 1-3 don't find a fully-clear position and the current placement
overlaps a hard body. The fallback walks the shift grid scoring with
`_score()` and returns the candidate with the lowest
`(hard_count, hard_area, soft_count, soft_area)` IF strictly better
than the current. This formalises labels-as-linkages: body escape is
always worth a peer-label overlap.

Effect on solar_charger: **none measurable**. The trace-solver path's
Stages 1-3 already find clear positions for all body-overlapping items
in solar_charger; Stage 4 is dormant on this codebase. Suite A-E still
passes; the fallback is non-regressing.

This means the residual body × label = 42 across both sheets comes
from cases where Stages 1-3 DO find a "clear" position but that
position still overlaps a body — i.e., the resolver's body keepout
detection has a gap, not the candidate-selection logic. Suspect: pinned
items (kind=hier_label / global_label with criticality=high) emit at
their original anchor without going through `_resolve_one_item`, and
that anchor sits inside a body. Worth investigating next session.
