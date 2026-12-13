# sch_gd schematic-layout rules — distilled from the VLM-vs-gold audit (2026-05-31)

**Purpose.** The boundary-score metric is unreliable as a *legibility* rubric (it
scores bbox-overlap area only; it is gameable — four_sided's pinwheel scores ≈gold yet
renders as a knot — and density proxies were refuted by measurement). So we used a
**gold-anchored VLM judge on the rendered images** (`scripts/exp_vlm_vs_gold_20260531.py`,
record in `design/sch_gd_vlm_audit_2026-05-31.{md,json}`) to surface concrete, fixable
LAYOUT defects relative to the hand-drawn references, then distilled them here into a
ruleset that can be **consistently applied and (mostly) deterministically checked**.

60 defects across 8 fixtures. Frequency: `label_collision 12 · crowding 9 ·
part_alignment 9 · signal_flow 8 · label_side 6 · power_symbol_orientation 5 ·
wire_crossing 3 · annotation_collision 2 · annotation_placement 2 · wire_bends 2 ·
power_glyph_proliferation 1 · pin_stub_rake 1`.

Each rule is tagged **[HARD]** (categorical invariant — gold never violates it; should
be a gate failure + the generator should be structurally incapable of producing it) or
**[SOFT]** (a preference the placement/serializer should optimize toward). `Check` =
how to detect it deterministically (geometry-only where possible). `Lever` = the
generator stage that owns the fix. `Status` = today.

---

## A. Hard invariants (deterministic, ungameable — complete these first)

**R1 — Orthogonal wires only.** Every wire segment and power/label stub is
axis-aligned; no diagonal segments. *Evidence:* the diagonal C5/C2 hops the operator
caught (4/8 fixtures leaked one). *Check:* `|ax-bx|>ε ∧ |ay-by|>ε` on every segment.
*Lever:* `orthogonalize_wires` (last-actor) + router. *Status:* ✅ **SHIPPED this
session** (detector + dogleg fix + scaffold test).

**R2 — Power-symbol orientation by polarity.** ~~Positive rails (VCC/VDD/+nV) point UP;
grounds/returns point DOWN — uniformly.~~ **🛑 REFUTED by gold ground truth (2026-05-31).**
Measured every power symbol's rotation in all 8 golds vs ours: **gold uses ~24 non-rot0
power symbols** — mcu gold has `GND@270 ×5` and `VDD@90 ×4`; four_sided gold has
`GND@180` (triangle pointing UP) and `VCC@180`; signal_bus gold has `VCC@90/270`,
`GND@90/270`. Gold rotates power glyphs *freely* to extend away from the body — exactly
what our `rotation_for_outward` already does. Ours has only **2** non-rot0 (four_sided
`VCC@180`+`GND@180`), which gold *also* does. So "GND-down / VCC-up uniformly" FAILS the
gold≤ours validation bar (gold 24 ≫ ours 2). The VLM's `power_symbol_orientation` flags
were a NOISY signal: crystal_load's "GND pointing up" is at rot 0 (points down) in our
geometry — a VLM *perception error*; the rest conflate part-orientation/placement with
glyph rotation. **No code change. Rule withdrawn.** *Lesson:* this is precisely the
propose-then-refute the gold-anchored loop exists to catch — the VLM frequency table
suggested 5 fixtures; geometry + gold said the rule doesn't hold.

**R3 — Net-label text is horizontal (rot ∈ {0,180}).** ✅ **SHIPPED this session**, but
*narrowed by gold validation*. Split into two halves:
- **Net labels — VALIDATED + shipped.** Gold has **0 vertical (90/270) net labels**
  across the corpus; ours had **7** (bq25622 SDA/STAT_DRV, dual_ldo VDD_3V3, signal_bus
  D0/D2/D3) because a label on a vertical pin picked rot 90/270 to grow its text along
  the pin's `outward` axis — rendering the net name sideways *through the part body* (the
  SDA-over-R2 defect). Gold ≤ ours (0 ≤ 7) ✓. *Fix:* constrained net-label rotation to
  {0,180} at all three decision points — `rotation_for_label_outward` (side picked by
  `outward.x`), `_slide_labels_off_annotations` (`_HORIZONTAL_LABEL_ROTS`), and
  `legibility_refine._label_candidates`. Now **0/19 vertical**; eyeball confirms SDA now
  horizontal at R2's pin. `test_net_labels_horizontal` (8 fixtures) guards it.
- **Refdes/value — 🛑 REFUTED.** ~~"refdes/value horizontal"~~ does NOT hold: gold's
  R4 Reference is at **angle 90** (vertical) on its 90°-rotated resistor — gold rotates
  field text *with* the part body (so it sits alongside it). The VLM's "gold uses
  horizontal refdes" claim is wrong; what it actually saw was vertical *resistors*
  (part orientation = R11), not vertical *text* settings. Our refdes/value are already
  emitted at angle 0 and KiCad auto-orients them to the symbol rotation just like gold.
  **No code change.** (NOTE: the apparent "vertical refdes" in our render is the SAME
  `fields_autoplaced` re-orientation gold uses — not a defect.)

---

## B. Annotation placement (refdes + value)  — the #1 defect class

**Gold-anchored measurement (2026-05-31, session-3).** Two flavours of "annotation
collision" exist; they validate very differently:
- **annotation × FOREIGN-body** (refdes/value over a *neighbour's* body) — the
  scorer's `annotation_over_foreign_body` HARD: **ours 0, gold 0** → ALREADY SOLVED
  (the `_annotation_overrides` placer prevents it). `label_over_annotation`: **ours 0,
  gold 2** → we're already BETTER than gold. So this half of R4 needs no work.
- **annotation × annotation** (refdes/value boxes overlapping *each other*) — this is
  the VLM's real #1 defect (`C00nF`, `R3100` merges) and it is **SCORER-BLIND** (there
  is no `annotation_over_annotation` kind, exactly as diagonals were unscored). Direct
  geometry: **ours 15, gold 0**. Breakdown: ~7 SAME-part Reference↔Value stacks (R5),
  ~8 part-ref × subsystem-box-TITLE.

**R4/R5 — Reference and Value must not stack on each other.** ✅ **SHIPPED (conservative).**
Root cause: `_annotation_overrides`' last-resort branch scored Value candidates by
`(body_hits, fat_hits, …)`; the part's own Reference is kind `"ann"` (not "fat") and
shares the part's exempt key, so stacking Value *on its own Reference* scored
`body=0/fat=0` and beat a side that merely grazed a wire → both annotations collapsed to
one anchor (bq's "10065"/"1006F" garble). *Fix:* when the pre-fix choice stacks on the
Reference, move Value to the **canonical stack-below-Reference slot** (gold's own layout:
refdes above, value below) — but ONLY if that slot is body+power+label clear. **Same-part
overlaps 9 → 6, 0 HARD, 0 lex regression**; render confirms bq C4/C5 now read cleanly
"C5" with "100nF" stacked below. Guarded by `test_same_part_annotations_dont_stack`
(per-fixture residual ceilings).

*Why conservative, not a free 4-side re-search:* the aggressive 4-side search reaches
**9 → 2** but lands opamp Cvn's Value on a GND power glyph → a scorer-VISIBLE
`label_over_annotation` HARD — a bad trade (scorer-blind cosmetic → HARD). The placer's
`annotation_text_bbox` extends only ~0.25 mm below its baseline anchor while the scorer's
`oriented_text_bbox` (the pool parser's model) extends ~0.85 mm, so the placer reads that
side as power-clear when the scorer doesn't, and an occ-based guard can't catch it (occ
uses the placer's model). **Follow-up to unlock 9→2 safely:** align the placer's
annotation bbox with the scorer's `oriented_text_bbox` model; then the 4-side search is
HARD-safe. Other residuals: part-ref × subsystem-box-TITLE overlaps (~7, separate box
placement). **`annotation_over_annotation` is now a real scorer kind (✅ 2026-05-31,
SOFT, opt-in `detect_annotation_stack`)** — see the priority-order section and the kickoff
doc Task A. Key lesson: it had to be OPT-IN (default-off), not a plain default-on Kind — the
score-gated refine passes serialize with `destack_annotations=False`, so counting the
transient stack made the greedy gate chase it and cascade +7 pin-text grazes on bq25622.

*Cascade trap + fix:* `run_on_spec`'s score-gated wire passes (label-slide, crossing-
reroute, uncross, graze, flag-destack) all `serialize()` internally to score candidate
moves — so this text-only change shifted their lex tuples and the greedy label-slide
gate accepted a stub it used to revert → an opamp_inverter wire crossing (0→1). Fixed
with a `serialize(destack_annotations=…)` flag: **OFF for every internal gate
serialization** (≈116 calls/run, kept byte-stable) and **ON only for the final/public
emit**. De-stacking moves Value TEXT only (never wires), so the final wires equal the
gate-chosen wires.

*Occ-completeness bug fixed (root cause of a 2nd opamp HARD):* `_annotation_overrides`'s
occupancy modelled each power symbol's glyph but **omitted the de-stacked PWR_FLAG**
(`ps.flag_at`), which `serialize` DOES emit (a ~3 mm diamond on the rail net). On
`power_avoid_wires=True` opamp the GND flag sat exactly where the de-stacked Value went →
`power_symbol 'GND' over annotation` HARD. Added the flag glyph to the occupancy so the
annotation placer (and the de-stack clearance check, which now uses a scorer-faithful
`oriented_text_bbox` Value box) avoids it. Genuine completeness fix — annotations should
always dodge emitted flags.

---

## C. Net-label placement

**R6 — [SOFT] Net labels attach at the wire endpoint / pin, clear of part bodies.**
*Evidence:* SDA over R2, STAT_DRV over R3, VDD_3V3 rotated mid-block (bq25622, dual_ldo).
*Check:* label bbox ∩ any foreign body = ∅; label coincident with a wire end. *Lever:*
`wire_label` + serializer label placer. *Status:* 🟡 **MEASURED PLACEMENT-BOUND
(2026-05-31).** Validated gaps (gold≤ours, scorer-visible): `label_over_pin_text` ours
11 / gold 0, `structural_pin_label` ours 12 / gold 1, `inter_net_label_overlap` ours 4 /
gold 0. R3 already made these labels horizontal; **a last-actor side-flip (0↔180 by
min body-overlap) is a measured NO-OP on these kinds** — the label sits AT the pin tip
where the pin-NAME text lives, so it overlaps the pin-text band regardless of which
horizontal direction the text extends. Clearing it requires an OUTWARD slide (which
appends a stub → the same crossing-reroute cascade that produced `wire_through_body` on
dual_ldo when R3 was tried upstream) or a PLACEMENT change (push the part/pin band).
So R6 is the placement-bound frontier — it belongs to the R9–R13 cluster
(near-pin/alignment/spacing), NOT to a rotation or label-only pass. Do not force it with
cascade-prone slides; the safe wins (R1 orthogonal, R3 horizontal, R4/R5 non-stack) are
exhausted at the label/serializer layer.

**R7 — [SOFT] I/O and supply nets are labelled at their sheet-edge endpoints.**
*Evidence:* four_sided omits IO1/IO2; opamp omits OUT; input labels (VDD_3V3/VDD_1V8/
VIN_5V) belong at the left end of the input wire. *Check:* each boundary/interface net
has a label at its terminal stub. *Lever:* label emission policy. *Status:* ❌ partial.

---

## D. Component placement (the structural gap)

> **⏱ MEASURED gold-vs-ours 2026-05-31 (session-4) — `scripts/diag_placement_cluster_20260531.py`.**
> The placement cluster is the documented "deepest work," and prior placement attempts
> were repeatedly killed by measurement, so this was measured BEFORE touching code. The
> verdict overturns most of the VLM's placement defects:
> - **R9 alignment — REFUTED.** Cap X/Y spread is as-low-or-LOWER in ours than gold on
>   most fixtures (opamp caps at identical X = 0.0 spread; mcu 4.7 vs gold 6.7; bq
>   30.9/8.1 vs 31.6/18.2). `gold ≤ ours` fails — ours is already at-or-better aligned.
> - **R10 near-pin — at parity** (corpus wire length ≈1.02× gold; no sprawl — prior audit).
> - **R11 orientation — tiny + cascade-prone.** Only **3** real 90°-body differences
>   corpus-wide (bq D1 LED V→H, crystal_rotated Cvcc H→V, opamp Rf V→H); every other
>   "mismatch" is a 0↔180 / 90↔270 PIN-FLIP = identical body for a non-polarized R/C.
>   signal_bus R1–R4 ALREADY match gold (the VLM's "vertical resistors" was wrong again).
>   Rotating a part re-routes its net (cascade) for a 1-part gain → not worth it alone.
> - **R12 flow — THE validated gap, but DATA-BLOCKED** (see E below).
>
> So the only real placement gap is R12, and it is gated on a *data* prerequisite, not a
> placement-algorithm one. Do NOT spend effort on R9/R10/R11 alignment passes.

**R8 — [SOFT] Decoupling cap adjacent to the pin it bypasses; bypass caps in pin
order.** *Evidence:* `signal_flow`/`part_alignment` on mcu (C4 near pin1, Cbulk far
bottom-left; "stack caps top-to-bottom in supply-pin order, each next to its pin"),
four_sided C2 detached. *Check:* cap→consumer-pin distance; vertical order vs pin order.
*Lever:* placement (decap anchoring) + `solve_layout`. *Status:* partial (`decap_anchor`
lever exists, opt-in, imperfect).

**R9 — [SOFT] Related parts share an axis (row/column).** *Status:* 🛑 **REFUTED
(2026-05-31)** — ours is already at-or-better aligned than gold (see measurement block
above). No work.

**R10 — [SOFT] Support parts (pull-ups, series R, feedback) sit near the pin they
serve.** *Evidence:* R1/R2 pull-ups far from SCL/SDA (bq25622); R2/IO2 long wraparound
(four_sided); BOOT0 R2 routed around the whole sheet (mcu). *Check:* part→its-net-pin
HPWL vs a threshold. *Lever:* placement. *Status:* ❌.

**R11 — [SOFT] Signal-path parts oriented inline (horizontal) along the flow.**
*Status:* 🟡 **MEASURED tiny (2026-05-31)** — only 3 real 90° cases (bq D1, crystal_rotated
Cvcc, opamp Rf); the rest are pin-flips; signal_bus R1–R4 already match gold. Rotating a
part re-routes its net, so it's cascade-prone for a 1-part gain. Deferred (low value).

---

## E. Flow / convention

**R12 — [SOFT] Left-to-right signal flow; source left, sink right.** *Status:* 🟢
**MECHANISM SHIPPED + signal_bus proven (2026-05-31, branch `sch-gd-flow-order`).**
*Confirmed real:* both multi-IC fixtures ordered blocks WRONG L→R vs gold —
`grouping.build_layout_plan` used `block_order = sorted(block ids)` (ALPHABETICAL:
"dac"<"mcu", "vdd_1v8"<"vdd_3v3") and `_seed_by_block`/block-tiling lay bands in that
order, so MCU landed right of DAC, 1V8 left of 3V3 — reversed from gold's flow.
*Fix:* `_flow_ordered_blocks` derives block flow from the EXISTING `NetSpec.driver`
("<ref>/<pad>") field — the driver's block is upstream of every other block on that net —
and topologically sorts `block_order` source→sink (Kahn, alphabetical tie-break,
cycle→alphabetical). **OPT-IN + solar-safe:** a net with no `driver` adds no edge, so any
undriven design (solar_charger, every unannotated fixture) returns the byte-identical
alphabetical order. (This is what the inert `_flow_constraints` TODO was waiting for —
the data signal is `driver`, which `parse_spec` already carries, NOT the all-`passive`
pin types.)
*signal_bus — SHIPPED clean:* annotated its bus nets `driver:"U1/n"` → blocks flip to
**MCU-left/DAC-right** (matches gold); SOFT 13→12, 0 hygiene regressions, gate **289
passed** (fits existing ceilings), render eyeballed. Tests
`test_flow_ordered_block_order_signal_bus` + `test_flow_ordering_is_opt_in_and_cycle_safe`.
*dual_ldo — correct order, ROUTING follow-up (investigated 2026-05-31 session-6):* the
same annotation correctly orders 3V3-left/1V8-right, but the new layout routes VIN_5V
THROUGH cap C2 (`wire_through_body`). Diagnosis: VIN_5V chains U1,C1,C2 in SPEC order, so
the C1→C2 hop climbs the right side and threads C2's tiny body to reach C2's far pin
(C2 is the hop's own target → the per-net obstacle list can't forbid it; the router's
`_is_clear` passes). Three fixes tried + REJECTED:
  (1) global spatial (L→R) chain sort — fixes dual_ldo (wtb 1→0) but CASCADES bq25622
      (SOFT 11→17, its own new `wire_through_body`); a one-size chain order is wrong.
  (2) per-net gated reorder (sort only when the chain crosses an own small-member body)
      — DOESN'T fire: the through-body is introduced by a DOWNSTREAM pass (crossing-
      reroute / orthogonalize), so the INITIAL route this gate inspects is clean.
  (3) → so a correct gate would have to re-run the whole pipeline per chain order and
      compare final hygiene (too expensive/messy).
Real fix = make the downstream routing own-body-aware: route to a small same-net part
from its pin's OUTWARD side (never approach the far pin across the body), or a nearest-
neighbour chain that's validated not to regress the corpus. Out of scope for a safe
bounded change. Reverted dual_ldo's annotation to keep the gate green. *Lever:*
`grouping.build_layout_plan` `block_order` (done) + the net router's chain/topology.

---

## F. Spacing / crowding

**R13 — [SOFT] Don't pack parts against the chip / each other / the title block;
lengthen stubs to breathe.** *Evidence:* `crowding ×9` (caps jammed on the IC edge;
U1 overlapping the mcu_osc title box; right half of sheet empty while left is dense).
*Check:* NOT raw density (refuted) — use min inter-part gap along the *crowded* axis +
title-block clearance, validated against gold by the VLM, not a scalar threshold.
*Lever:* placement spread. *Status:* ❌ (and the scorer is blind to it — see audit).

**R14 — [HARD] Nothing overlaps the title block.** *Evidence:* crystal_rotated U1 +
label run through the title box. *Check:* obstacle ∩ title-block rect = ∅. *Lever:*
title-block keepout in placement. *Status:* partial (keepout exists; label escaped it).

---

## G. Power-symbol economy

**R15 — [SOFT] One power symbol per rail tap; consolidate, don't stub a glyph at every
pin.** *Evidence:* `power_glyph_proliferation` + four_sided's 20-vs-gold-12 glyph knot.
*Check:* power-symbol count per net vs pin count; prefer a rail. *Lever:*
`_place_power_keepout` consolidation / rail routing. *Status:* ❌ (one glyph per pin).

---

## Priority order (frequency × tractability) — UPDATED 2026-05-31

**Done this session:** R1 (orthogonal wires) ✅; R3-net-labels (horizontal) ✅. **R2
(power polarity) and R3-refdes/value REFUTED by gold** — see strikethroughs above; the
gold-anchored validation killed both before any code shipped. The corpus is now at **0
diagonal wires + 0 vertical net labels**, the only two clean HARD invariants the
8-fixture gold actually upholds.

The remaining defect classes are all SOFT and PLACEMENT-bound — there are no more cheap
deterministic HARD invariants to harvest (R14 title-clear is the last; gold upholds it
but ours rarely violates it). Next-step order:

**Done in session-3 (R4/R5/R6 batch):** R4/R5 same-part annotation non-stack ✅ (7→2,
scorer-blind annotation×annotation; +3 fixtures' soft/cosmetic dropped). R4 foreign-body
& `label_over_annotation` were already at/better than gold (no work). R6 net-label
placement MEASURED and proven placement-bound (rotation/side-flip is a no-op; slides
cascade). So the label/serializer layer's clean deterministic wins are now EXHAUSTED.

**Done in session-3 (R4/R5/R6 batch):** R4/R5 same-part annotation non-stack ✅ (9→6).
R6 net-label placement MEASURED placement-bound. Label/serializer layer EXHAUSTED.

**Done in session-4 (placement cluster MEASURED — the key result):** R9 REFUTED (ours
≥ gold alignment), R10 at-parity, R11 tiny (3 cascade-prone parts), **R12 = the only real
placement gap but DATA-BLOCKED** (no flow direction in the corpus — see R12). So the
"deepest work" is NOT a placer/alignment rewrite; the leverage is a *data* prerequisite.

**Next-step order (revised by the session-4 measurement):**
1. **Source flow DIRECTION** (the R12 prerequisite, and the single highest-leverage
   item): populate `NetSpec.direction` — either annotate the corpus specs, or have the
   Phase-11 datasheet→schematic extractor emit per-pin in/out. Without it, R12 (the one
   validated placement gap) cannot be done safely.
2. **Then R12 flow-ordering**: order `block_order` source→sink (topological), wake
   `_flow_constraints`; validate against gold (signal_bus MCU-left, dual_ldo 3V3-left)
   and guard the **solar_charger** regression (block reorder is a big relayout there).
3. **De-prioritised by measurement:** R9 (refuted), R10 (parity), R11 (tiny). Don't build
   alignment/near-pin/orientation passes — gold doesn't beat us there.
4. **Cheap label/serializer follow-ups:** ✅ `annotation_over_annotation` promoted to a real
   (opt-in) scorer kind 2026-05-31 — part-ref × subsystem-box-title overlaps AND same-part
   stacks are now gate-visible via `detect_annotation_stack`. Remaining: align the placer's
   `annotation_text_bbox` to the scorer's `oriented_text_bbox` (unlocks the aggressive R4/R5
   9→2 de-stack — kickoff Task B); fix the part-ref × box-title overlaps at box placement.

**Validation loop (how we keep the rubric honest going forward):** the VLM-vs-gold
audit is the offline oracle. Any new deterministic rule-check is promoted only if it
(a) gold scores ≤ ours on it across the corpus, and (b) it correlates with the VLM
defect counts. Cheap rule-checks then move into the gate; the VLM stays the periodic
ground-truth, not the inner loop.
