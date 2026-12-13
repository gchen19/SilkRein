# sch_gd legibility floor — remaining-work sweep kickoff (2026-06-29)

Successor to `sch_gd_L2_step2_rake_trade_verdict_2026-06-29.md`. Goal: **drain the
remaining 122 corpus legibility defects to the irreducible floor**, as a tightened,
parallelized, self-terminating loop that renders every change for your review so you
can pick / adjust which lever to pull.

Branch: `greenfield-sch-motifs` (L2 lives here; L1-step-1 also on `pcb-pipeline-dev`).
Tracking: GitHub SR-102. Bug spun out this session: SR-103 (tps59124 V5IN↔GND short, PRE-EXISTING).

---

## 1. Where the floor stands (corpus = 122, baseline JSON enrolled)

Tier mapping is `legibility_floor.KIND_TIER`; the gate ratchets the `(lethal,hard,soft)`
tuple lexicographically (a lethal drop outranks any lower-tier rise — your 2026-06-29 rule).

| tier | kind | count | concentration |
|------|------|------:|---------------|
| **lethal** | `inter_net_wire_crossing` | **32** | tps65263 9, tps59124 6, lmr33630 4, tps546c23 3, lt3045/max38641/mcu/tps7h4012 2 ea, lt8640/tps546c25 1 |
| **lethal** | `wire_over_pin_stub` | **3** | tps546c25 (known not-single-trade-able → placement-bound) |
| **hard** | `wire_through_own_power_body` | **48** | 24 fixtures, ≤4 each (adp5052/four_sided/tps546c25/tps7h4012 =4) |
| **hard** | `dense_anchor_cluster` | **10** | tps546c25 3, tps61088/tps7h4012 2 |
| **hard** | `label_over_annotation` | **7** | spread |
| **hard** | `annotation_over_foreign_body` | **5** | spread |
| **soft** | `pin_text_over_pin_text` | **16** | **all four_sided_chip** (VISIBLE generic names) |
| **soft** | `label_over_pin_text` | **1** | — |

Tier totals: **lethal 35 / hard 70 / soft 17**. Worst fixtures: four_sided_chip 20,
tps65263 14, tps546c25 12, tps59124 11, lmr33630 8, tps7h4012 8, adp5052 7.

## 2. Lever surface that already exists (don't rebuild — tune + gate)

In `glue._run_once` (`if wire_hygiene:` block) and the layer1 engines:

- **`glyph_pierce_refine`** (DEFAULT-ON): re-faces a lateral-pin power glyph toward its pin
  so its own stub stops cutting the triangle body → the `wire_through_own_power_body` lever.
  The 48 residual are what it can't yet turn. **Lever to extend.**
- **`resolve_wire_crossings`** (global uncross) + **`resolve_inter_net_crossings`** (hop-local)
  → the `inter_net_wire_crossing` levers. The 32 residual are crossings these can't undo
  (hop-local scope, or the uncross pass would re-create a rake — the L2 tension).
- **`boundary_score`** DCDC power-loop crossing exemption + net-intent exemptions
  (`boundary_score.py:1087`, `:808`) → some of the 32 may be **false positives** a scoped
  exemption should clear (byte-identical emission, measurement-only — the cheapest wins).
- **`resolve_pin_stub_rakes` / `resolve_pin_stub_crossings(allow_crossing_trade=)`** → L2,
  the residual 3 rakes (placement-bound; needs block-relocation, see SR-79 prior art).
- Label placement layer (`pin_text_over_pin_text`) → four_sided_chip's 16 soft; self-contained
  on the label-placement layer (L1 step-2).

## 3. The universal acceptance contract (what makes the loop safe + autonomous)

Reuse the L2 byte-safe pattern, **extended with a netlist guard** (the L2 lesson: I nearly
shipped without checking connectivity; tps59124 turned out pre-existing-broken, but only a
netlist check proved it). Every lever change accepts a fixture's new emit **iff ALL hold**:

1. **faithful** per-kind count of the targeted kind **strictly drops**, AND
2. tier tuple `(lethal,hard,soft)` **does not rise** (`legibility_floor.regressions`), AND
3. **netlist preserved** — `test_netlist_equivalence` in-process partition unchanged vs the
   PRE-change emit for that fixture (not vs spec — tps59124-class fixtures are pre-broken;
   we require *no new* break, diff-against-self), AND
4. every committed golden stays **byte-identical** (golden harness).

Else **revert** that fixture's hop set. A fixture with no reducible target can't satisfy (1)
→ reverts → byte-identical. This is the stopping signal and the safety net in one: the loop
may try aggressively because a miss costs nothing.

## 4. Parallelization (levers are GLOBAL → fan out DIAGNOSIS, serialize IMPLEMENTATION)

The engine files are shared, so N agents cannot edit `wire_cleanup.py`/`glue.py` in parallel.
Decompose so the expensive, independent part fans out and the shared-code edits are serial:

**Phase A — DIAGNOSE (fan-out, read-only, ~10 agents, fully parallel & safe).**
One agent per high-debt fixture. Each: `glue._run_once` → `serialize_to_file` → render →
`corpus_render.diagnose(sch, spec)` to localize every defect → classify ROOT CAUSE and the
**lever prescription** per defect, one of:
  `EXEMPT` (scorer false-positive — name the exemption) / `REROUTE` (a pass exists but its
  scope/gate misses this hop — name the gate) / `NEW-PASS` (no actor covers it) /
  `PLACEMENT-BOUND` (needs block-relocation, defer to SR-79) / `SPEC` (D1 re-author).
Output is structured JSON, no edits. (Render-first — never trust a named root cause; bisect
the actor pipeline, the #1 L2 lesson.)

**Phase B — IMPLEMENT (the ralph loop, serial per lever).** Group Phase-A prescriptions by
lever. Loop, highest tier-lex cluster first:
  1. pick the cluster (e.g. "tps65263+tps59124+lmr33630 crossings the uncross pass leaves").
  2. pull the lever (extend a gate / add a scoped exemption / add a final actor), reusing §3.
  3. validate: `legibility_counts` over the AFFECTED fixtures + the §3 gate; corpus floor
     regression check; netlist diff-against-self on changed fixtures; golden-harness subset.
  4. **render every changed fixture** into the review folder (§5).
  5. tier tuple dropped, 0 regressions, netlist clean → commit + re-ratchet baseline.
     Else adjust the gate once; if still no clean win → mark **DEFERRED** with a note and
     move on (don't grind).
Stopping condition (**loop-until-dry**): stop when K=2 consecutive clusters yield no clean
tier-lex drop. Each commit is one lever; the doc/issue SR-102 checklist tracks progress.

**Phase C — REVIEW (you).** The loop produces, per committed lever, a dated render folder +
a before/after table (per-fixture per-kind count diff). You eyeball and say keep / adjust /
revert the lever. The contract guarantees nothing shipped is byte-unsafe or netlist-unsafe;
your call is purely aesthetic + "is this the right lever."

## 5. Render-for-review protocol (so you can pull/adjust levers)

Every changed fixture renders to `renders/schematic/<YYYY-MM-DD>/<lever-label>/<fx>.png`
via `render_dir.category_render_dir("schematic", label)` (render-outputs skill — dated folder
mandatory). Pattern (already in scratchpad `render_check.py`):

```python
res = glue._run_once(golden.load_spec(fx))
out = category_render_dir("schematic", f"{lever}-{fx}")
serialize_to_file(res.geometry, res.parts, res.catalog, out/f"{fx}.kicad_sch",
                  paper="A4", driven_power_nets=getattr(res,"driven_power_nets",None))
render_schematic(out/f"{fx}.kicad_sch", out/f"{fx}.png", dpi=150)
```

Plus a markdown table per lever: `fx | kind | before → after | tier Δ | netlist`. That table +
the PNGs are the review artifact handed to you each loop iteration.

## 6. Validation harness (cheap, parallel-safe, box-contention-aware)

- Per-fixture: `legibility_floor.legibility_counts(spec, combo)` (memoized, read-only).
- Corpus floor: the baseline JSON + `regressions()`; re-ratchet ONLY changed fixtures,
  `json.dumps(..., indent=2, sort_keys=True)`, **no trailing newline** (L2 diff-noise lesson).
- Netlist: `test_netlist_equiv_inprocess[<fx>]` (fast) on changed fixtures; kicad-cli variant
  before final commit.
- Gate train (`scripts/sch_gd_gate_train.sh fast`) ONLY when the box is quiet — see §7.

## 7. Box-contention discipline (the L2 time sink)

24 logical CPUs; each test forks `kicad-cli` (6-9 cores/call). Under a parallel session the
1-min loadavg hit 47 and the gate train was SIGTERM-killed at ~95 min. **Before any corpus
sweep or gate train:** `cat /proc/loadavg` (want 1-min ≲ 6-8) and
`pgrep -af 'kicad-cli|freerouting|rustc|pytest'` (want empty). Otherwise use single-fixture
default-combo builds (~1-3 min, survive). Never wrap the gate train in `timeout`. Don't edit
product files while the scaffold/determinism tests run (fresh interpreters off the live tree).

## 8. Immediate next item — L3: drain the 32 lethal `inter_net_wire_crossing`

Highest tier; do this cluster first.
- **Phase A targets:** tps65263 (9), tps59124 (6), lmr33630 (4), tps546c23 (3) cover 22/32.
  Split each crossing into EXEMPT (DCDC loop / net-intent false positive — cheapest, byte-id)
  vs REROUTE (uncross pass scope/gate miss) vs PLACEMENT-BOUND.
- **Known tension:** the uncross pass `resolve_wire_crossings` trades a crossing for a pin
  rake (the L2 root cause). Any new crossing reroute must run UNDER the L2 rake-credit gate so
  it can't re-introduce lethals — the §3 contract already covers this.
- Then L2 residual (tps546c25 3 rakes, likely PLACEMENT-BOUND → SR-79), then the 48 hard
  `wire_through_own_power_body` (extend `glyph_pierce_refine`), then L4 annotation (22 hard),
  then L1 soft (four_sided_chip 16 `pin_text_over_pin_text`).

## 9. Proposed execution (your go/no-go)

When you approve, I run this as a **Workflow**: Phase A = parallel `diagnose` agents (one per
high-debt fixture, structured-output lever prescriptions, rendered); then I drive Phase B as
the serial ralph loop in-session (each lever committed + rendered for your review), pausing at
each committed lever so you can keep/adjust. Workflow opt-in needed (multi-agent + token cost).
Alternatively, smaller: just the L3 crossing cluster first, same loop, no fan-out.

**Open question for you:** full-corpus drain via Workflow fan-out, or L3-crossings-only first
to calibrate the loop before committing to the whole sweep?

---

## 10. Phase-A DIAGNOSIS RESULT (2026-06-30) — decision: L3 crossings only, run-to-dry

Diagnosed the top-4 crossing fixtures (net pairs via geometry match, `center_on_page=False
relocate_crossing_stubs=False` to align scorer locations with `geometry.wires` — same frame
trap as L2 step-0). Counts shown are relocate-OFF (≈ baseline; relocate fixes a couple):

| fixture | xings | structure (all the SAME archetype) |
|---------|------:|------------------------------------|
| tps65263 | 9–10 | dual-channel: COMP2 + LX2 adjacent vertical trunks (2.54 mm apart) BOTH pierced by BST1/BST2/LX1 horizontal escapes |
| tps59124 | 6–7 | DRVL1 full-height vertical trunk pierced by EN2/V5FILT/VBST2; PGND1 vertical |
| lmr33630 | 4 | FB feedback-sense trunk crosses BOOT/GND/SW; BOOT×VIN |
| tps546c23 | 3 | ADDR0/ADDR1/AVIN vertical signal trunks pierced by horizontal escapes |

**Single root archetype: a long vertical net trunk pierced by foreign horizontal pin-escapes.**
None are DCDC power-loop pairs → the existing `boundary_score` loop exemption correctly does
NOT fire (these are real visual crossings, not false positives). The global uncross pass
(`resolve_wire_crossings`) cannot clear them (the trunk x is pinned; routing the escape around
re-adds a crossing or a rake — the L2 tension).

**Lever (NEW-PASS, not EXEMPT/REROUTE):** the wire-vs-label classifier (`wire_label.classify_net`)
already has crossing-awareness but decides UP-FRONT from heuristics (fanout/span/cluster) — it
can't see the final routed trunk×escape crossings. So add a **post-routing final actor**
(architecture = the L2 rake actor in `glue` block (b)): for a net whose wired trunk pierces
≥K foreign nets, convert that net from a wired trunk to **net-name labels at its pin tips**
(connect-by-name, netlist-equivalent, trunk wires dropped → crossings gone). Accept under the
§3 universal contract: `inter_net_wire_crossing` strictly drops AND tier tuple doesn't rise
(labels may add `label_over_*` — gated) AND netlist diff-against-self clean AND goldens
byte-identical; else revert. Byte-safe: a fixture with no pierced trunk can't drop the count.

**Phase-B plan:** implement `resolve_crossing_trunks` (label-conversion final actor) + a
rake-credit-style gate in `glue`; iterate lmr33630 (4, smallest) → tps546c23 (3) → tps59124
(7) → tps65263 (10) → the 2-each tail (lt3045/max38641/mcu/tps7h4012) → singles (lt8640,
tps546c25). Loop-until-dry K=2. Render each changed fixture; re-ratchet baseline per commit.

## 11. L3 SHIPPED (`5ae24386`, 2026-06-30) + L5 Phase-A diagnosis

L3 shipped as above: corpus 122→~95, crossings cleared on tps65263 (9→0), tps59124 (6→2),
lmr33630 (4→1), lt3045/max38641 (2→0); netlist-neutral (parent-confirmed), byte-safe
(goldens disjoint from crossing fixtures). tps65263/lt3045 added to SR-103.

**K=1 follow-up SHIPPED (same actor, `min_crossings` 2→1 + two determinism fixes):** picks up
the 12 sub-threshold (1-per-trunk) crossings — mcu 3→0, lt8640 1→0, tps546c23 5→3, tps7h4012
8→7, tps546c25 12→11, and lmr33630/tps59124 dropped further (0, 4). The re-ratchet exposed
hash-seed FLICKER (tps65263 2↔3, mcu 0↔2): the actor's `max(_pierced, key=…)` selected over a
SET and `_convert_net_to_labels` emitted labels in SET order — both hash-seed-dependent. Fixed
with `max(sorted(_pierced), …)` + `sorted(_net_pins_c[net])`; 3-seed sha checks confirm
tps65263 / mcu now byte-DETERMINISTIC. tps546c23 in-process merge is PRE-EXISTING (parent
revert-run-restore, identical partition). **Corpus floor 122 → 83 (−32%).**

**L5 (next tier) Phase-A diagnosis — `wire_through_own_power_body` (48, hard).** Diagnosed
four_sided_chip (4), adp5052 (4), tps546c25 (3): SINGLE archetype — a wire penetrates a
GND/VCC power glyph's TRIANGLE BODY (0.86–3.40 mm) approaching from a non-pin side. The
production `glyph_pierce_refine` (default-on, re-faces lateral-pin glyphs toward their pin)
leaves these — its re-orient candidate set / gate doesn't reach them. Lever = extend
`glyph_pierce_refine` (more orientations / relocate the glyph off the wire) OR a new
reorient-or-relocate actor, same byte+score-gated contract. **DECISION NEEDED: four_sided_chip
is a COMMITTED GOLDEN carrying 4 of these — fixing it re-baselines a real `.canon.sch` (a
hand-verified golden), not just the floor JSON. The other holders (adp5052, tps546c25,
tps7h4012, tps61088, …) are non-goldens.**

## 12. L5 ATTEMPT — NEGATIVE RESULT (2026-06-30, reverted, DEFERRED)

Scope clarified: `wire_through_own_power_body` is on **11 committed goldens** (18 pierces), not
just four_sided. User decision: **skip goldens** — achieved cleanly by making relocation a
`pierce_relocate` combo lever (default OFF; goldens' combos omit it → byte-identical; non-golden
holders enroll it in their floor combo). That mechanism is sound and worth reusing.

But the **lever itself does not work.** Two attempts at glyph relocation (move the pierced glyph
off the wire via `_pwr_stub_candidates`):
- Attempt 1: build_pool gate under-counted relocated L-stubs → regressed four_sided 4→8.
- Attempt 2: fixed the gate (serialize→`score_schematic`) + cheap `_glyph_pierced` bbox
  attribution → **no floor improvement (adp5052 4→4).**

Decisive diagnostic: a frame-check showed the pierces are REAL in both frames (adp5052 default
gate-frame=4 == floor-frame `serialize_to_file`=4) — NOT a serializer artifact. Glyph relocation
within the placer's grid simply can't move the glyph clear of the piercing wire (the foreign wire
follows / the safety gate blocks). The bbox attribution also flagged the wrong glyphs.

**A working L5 needs a different lever:**
1. precise pierce→glyph attribution from the scorer's pierce VIOLATION items (`items[0]`=glyph,
   `items[1]`=wire) — not a geometric bbox guess; then
2. a WIRE-SIDE fix — reroute the *piercing wire* off the glyph (the wire is the mover, not the
   glyph), or make the serializer's `relocate_crossing_stubs` power-glyph-aware.

LESSON: always gate/validate on the FLOOR metric, never an intermediate proxy; a bbox is too
coarse to stand in for the scorer's pierce set.

## 13. Next-session starting points (priority order)
> ⚠ SUPERSEDED IN PART by §14 — the `dense_anchor_cluster` slice of the L4 tier SHIPPED
> (`7b63e462`, floor 83→76). Read §14 first; the still-open items below are updated there.
- **L4 annotation tier** (hard): `dense_anchor_cluster` 10 + `label_over_annotation` 7 +
  `annotation_over_foreign_body` 5 = 22 — likely more tractable than L5; diagnose first.
  *(dense_anchor slice DONE in §14; caption/title slice still open.)*
- **L5 redo** with the wire-side lever above (the `pierce_relocate` combo-lever plumbing is the
  right shell; replace the glyph-relocation body).
- **L1 soft**: four_sided_chip's 16 `pin_text_over_pin_text` (label-placement layer).
- **L3 residual**: tps546c23 1 / tps7h4012 1 crossings (gate-reverted = genuinely placement-bound).
- Corpus floor now **83**: lethal ~? / hard dominated by `wire_through_own_power_body` 48 (L5) +
  L4's 22; soft `pin_text_over_pin_text` 16. Re-measure the full corpus at session start.

## 14. L4 STEP-1 SHIPPED (`7b63e462`, 2026-06-30, PUSHED) — dense_anchor slice

Doc: `sch_gd_L4_label_column_bus_2026-06-30.md`. Phase-A diagnosed all 9 L4 holders (none is a
committed golden → the whole L4 tier is golden-free, unlike L5). Rendering resolved the one
judgment call: `dense_anchor_cluster` is a REAL defect, not exempt-able — 8 of its 10 are a
wide multi-pin net (SW/VIN/PVIN/VOUT) labelled once per pin, stacking identical glyphs down an
IC edge into an unreadable "SW SW SW…" smear (tps7h4012 SW ×12).

**Lever = the MIRROR of L3** (wire→labels there; labels→wire here; disjoint cases, gate reverts
any bus that re-adds a crossing so no oscillation): `wire_cleanup.collinear_label_runs` (pure
geometry, 7 unit tests) finds ≥3 contiguous collinear same-net non-port labels (gap >5.1 mm
splits the run so an interleaved outlier can't block a clean one); a `glue` final actor (after
L3, gated `wire_hygiene`) replaces each run with a SEGMENTED bus (consecutive WireSegs between
adjacent tips — every tip a shared endpoint so the in-process netlist connects all; a single
span strands the middle pins, the U5 lesson) + one label. §3 gate: accept iff `dense_anchor_cluster`
strictly drops AND no short/overlay/crossing added AND `(lethal,hard,soft)` tier no-rise AND the
in-process netlist partition is unchanged vs before; else revert.

**Result: `dense_anchor_cluster` 10 → 3, hard 61 → 54, corpus floor 83 → 76, zero soft/lethal
rise.** Wins: tps7h4012 2→0, tps61088 2→0, tps546c25 3→2, tps546c23 1→0, lt8640s 1→0 (fully
clean). tps65263 VIN correctly REVERTS (pins interleaved with foreign pins → bus shorts).
Validated: all committed goldens byte-identical (actor inert where no dense_anchor); floor
no-regression + ratchet 16 pass; determinism 5/5 byte-stable across 3 seeds; netlist
partition-neutral (same-process env-guarded 0-diff — the tps546c25 vs-spec in-process 17↔16 is
PRE-EXISTING hash-seed flicker, not this change).

### Updated open items (supersedes §13's L4 line)
- **L4 caption/title slice** (still open, likely next): `annotation_over_foreign_body` 5 (3 small
  component-caption misses + 2 subsystem-title-over-connector) + `label_over_annotation` 4 —
  caption/title placement levers (extend `serialize._annotation_overrides` / the subsystem-title
  box). Diagnose per-defect first (rendered in `renders/schematic/2026-06-30/L4-diag-baseline/`).
- **L4 dense_anchor residual**: 2 GND POWER-SYMBOL stacks on tps546c25 (the redundant-flag case
  the detector was originally built for — a separate "merge redundant GND flags" lever, NOT the
  label-column actor) + tps65263 VIN 1 (placement-bound, interleaved pins).
- **L5 redo** (wire-side lever) and **L1 soft** (four_sided 16 `pin_text_over_pin_text`) unchanged
  from §13.
- **Corpus floor now 76.** Re-measure the full corpus at session start (baseline JSON re-ratcheted
  for the 5 changed fixtures).
- LESSONS carried forward: an ADD-wires lever must score `detect_overlay_short` (L3 removed wires,
  didn't need it); segment buses endpoint-to-endpoint or the in-process netlist strands interior
  pins; tps546c23/tps546c25 in-process partitions are hash-seed-nondeterministic → verify
  partition-neutrality with a same-process env-guarded diff, not a cross-process vs-spec count.
