# Sub-kickoff brief — Net-label × part-body keepout investigation

This brief is handed to a subagent verbatim. Worktree-isolated.

**This is a READ-ONLY investigation slice. Do NOT ship a fix.**
The deliverable is a markdown report. Pattern matches the
successful tighten-12-investigate → B3-reframed sequence — every
direct-dispatch attempt without investigation has gone dormant.

---

## Permission preflight

`Edit/Write(~/SilkRoute/.claude/worktrees/**)` are
allow-listed. If denied, stop + report.

## What we're investigating

Net labels (plain `label`, `hierarchical_label`, `global_label`)
landing on top of part bodies on solar_charger renders.

`_label_clear_endpoint` at `sch_writer.py:153` already implements
`_label_anchor_inside_body` + `_label_midpoint_inside_body`
predicates and extends +X up to `_LABEL_DETOUR_MAX_MM = 15.0` mm
to dodge. But empirically some labels still cut through bodies
on solar_charger. Your job is to characterize WHAT specifically
fails — don't trust the prior mental models.

Three failure modes to characterize (you may find others):

1. **Bbox truncation** — body_bboxes passed to
   `_label_clear_endpoint` are part-body extents, but the
   rendered symbol includes pin labels and graphical decoration
   that extend BEYOND the body bbox. If a label's rendered text
   overlaps a pin label inscription (not the body proper), the
   midpoint-inside predicate misses it.

2. **Extension cap saturation** — 15 mm is enough for an SOIC-14
   width but not enough for a dense cluster. Dense MCU rows with
   24+ pins on one side make labels that need to clear past
   multiple SOICs. The +X extension hits the cap and returns the
   colliding default endpoint.

3. **Wrong own_ref_bbox handling** — `_label_clear_endpoint`
   used to exclude `own_ref_bbox` (line 178 comment from
   tighten-5 explains the change). Verify whether the current
   code correctly handles the "label lands inside its own body"
   case versus "label lands inside neighbor body".

## Read in order

1. `kicad_mcp/authoring/sch_writer.py:140-330` — current
   `_label_clear_endpoint` implementation. Especially the
   inner predicates and the +X extension loop.
2. `kicad_mcp/authoring/sch_writer.py:780-1230` — the 4 call
   sites that invoke `_label_clear_endpoint` and what they pass
   for `body_bboxes`. The bbox source matters — different
   call sites might pass different lists.
3. `kicad_mcp/authoring/sch/text_layout.py` — has
   `_annotation_text_bbox` which the predicates use to compute
   label rendered extent.
4. `kicad_mcp/authoring/sch/keepout.py` (74 lines) — the body
   bbox source.
5. `~/.claude/projects/-Users-user-SilkRoute/memory/project_phase_4d_trace_tighten_11_scope.md`
   — current state; trace-solver saga is closed.
6. `scripts/benchmark_solar_charger_tighten.py` — benchmark.
   Renders for the current state are at
   `renders/phase_4d_trace_tighten/tighten-14-f4/`.

## Deliverables (READ-ONLY)

**One file**: `design/phase_4d_keepout_label_body_investigation_report.md`

Acceptable scratch artifacts:
- Temp `print()` / logger calls in `sch_writer.py` —
  REVERT before exit, OR keep on non-merging branch
- Scratch scripts under `scripts/_investigate_keepout*.py`

### Report sections (required)

**1. Reproduction**

- Run `scripts/benchmark_solar_charger_tighten.py --label keepout-investigate-labels`
- Note: trace-solver saga is closed; baseline = 33 ERC, 10
  crossings. We're not chasing crossings here; we're chasing
  visual label-on-body overlaps.

**2. Enumerate label-on-body overlaps**

Write a helper that, for each emitted `(label, ...)` and
`(hierarchical_label, ...)` and `(global_label, ...)` block in
the .kicad_sch:

a. Compute its rendered text bbox (use
   `_annotation_text_bbox` from `text_layout.py`)
b. Compute its anchor point (the `at` coord) and stub
   start coord (label-text bbox starts at the anchor,
   extends in the +X direction by `len(text) * font_size *
   width_ratio` mm)
c. Compare against EVERY part-body bbox (from `keepout.py`'s
   collector) in the same sheet
d. Flag any overlap (full bbox-bbox intersect, not just
   midpoint-inside — we want a strict measurement)
e. Categorize the overlap:
   - **anchor-inside-body**: the label's anchor coord is inside
     a body. Worst case — the label-text bbox is fully inside.
   - **midpoint-inside-body**: anchor is outside but the bbox
     midpoint is inside. Caught by current code; if it still
     happens, the extension exhausted.
   - **edge-nick**: bbox edges overlap but neither anchor nor
     midpoint is inside. Falls outside current predicates by
     design (tighten-3 commit explained this) — flag anyway.
   - **pin-label-overlap**: the label-text bbox overlaps a pin
     label inscription on the body (look up the symbol's pin
     positions; a 2.54 mm-tall pin label inscription extends
     inward from the pin tip). Probably misses current predicates.

Output a table with: sheet, label_text, label_type (plain /
hier / global), anchor, rendered bbox, overlap-type, the
overlapping body's ref + bbox. Quote ALL on solar_charger
(both subsystems). If there are too many to quote individually
(>30), give counts and ≤10 worst representatives.

**3. Root cause analysis for ≤5 representative overlaps**

For each representative overlap, walk back through
`_label_clear_endpoint`:

- What `body_bboxes` was passed to the call (count, sample)?
- What did `_label_midpoint_inside_body(default_anchor)`
  return?
- If False on default, why is there an overlap? (the predicate
  may not have fired; the overlap may be midpoint-fine but
  edge-bad)
- If True on default, did the +X extension exhaust? At what
  `extra` value did the loop give up? What were the
  intervening candidates and why did each collide?
- Was `own_ref_bbox` involved (the "label inside its own
  body" guard)?
- Were pin-label inscriptions in the relevant bboxes? (probably
  not — `keepout.py` returns body bboxes, not pin-label
  extents)

**4. Category counts**

Group all observed overlaps by failure mode (bbox-truncation /
extension-cap / own-ref / pin-label / other). One row per
failure mode, count, and the rough fix area.

**5. Fix-path candidates** (recommend ONE, data-justified)

- **K-A**: Extend body bbox to include pin-label inscriptions
  (modify `keepout.py` to return enriched bboxes). Touches
  the bbox SOURCE — affects ALL keepout consumers downstream.
- **K-B**: Raise `_LABEL_DETOUR_MAX_MM` from 15 to higher
  (20 mm or 25 mm). Cheap; might just postpone the wall, not
  remove it.
- **K-C**: Add -Y / +Y candidate after +X extension exhausts.
  Tighten-3 commit forbade this (cardinal switching merges
  nets). Maybe legitimate with the trace-solver wire-aware
  guards now in place — revisit and assess.
- **K-D**: Pre-process label text length and elevate the +X
  start anchor when the label is long (e.g. labels >8 chars
  start 1 PLACEMENT_GRID further out). Reduces overlap risk
  proportional to text length.
- **K-E**: Something else the data shows.

The recommendation should be a data-justified ONE-of-the-above.
Quote category counts. If multiple paths close >50% of
observed overlaps, mention secondary path too but pick the
primary.

**6. Default-off impact analysis**

Each candidate's effect on voltage_divider /
charger_and_usb_pd / cm5_minima canaries.

**7. Investigation completeness**

- [ ] All net labels on solar_charger enumerated
- [ ] All on-body overlaps counted + categorized
- [ ] ≤5 representative overlaps walked back to root cause
- [ ] Counts per failure mode quoted
- [ ] One fix-path recommendation with data
- [ ] Default-off impact analyzed

## What you're allowed to do

- Read any file
- Add scratch instrumentation — revert OR non-merging branch
- Run the benchmark
- Run pytest selectors
- Write scratch scripts under `scripts/_investigate_keepout*.py`

## What you must NOT do

- Modify production code beyond reverted scratch instrumentation
- Commit a fix
- Touch any trace-solver module — saga is closed
- Skip the per-overlap attribution

## What to return

1. Path to the report
2. Top-line recommendation (K-A/K-B/K-C/K-D/K-E)
3. Headline metric (e.g. "12 of 17 are bbox-truncation; K-A
   is the high-leverage fix")
4. Branch / "instrumentation reverted"
5. Any surprises

## Final sanity check

- Production code unchanged on main (`git diff main --stat -- kicad_mcp/`)
- Report under 10 minutes of reading
- Every recommendation claim traces to a quoted data point

---

## Companion files referenced

- `kicad_mcp/authoring/sch_writer.py:140-330` — `_label_clear_endpoint`
- `kicad_mcp/authoring/sch/text_layout.py:78` — annotation bbox
- `kicad_mcp/authoring/sch/keepout.py` — body bbox source
- `scripts/benchmark_solar_charger_tighten.py` — benchmark
- `renders/phase_4d_trace_tighten/tighten-14-f4/` — current
  rendered output baseline
