# sch_gd detector/recognizer gaps — eyeball review 2026-07-05

The legibility floor sweep landed at **57** (356→57, PR SR-179 on main). But a user eyeball
review of the corpus renders (`renders/schematic/2026-07-05/corpus_legibility_review/`) found
**three real legibility defects that `diagnose()` does not detect** — plus one CI regression
that landing SR-179 introduced. The key implication:

> **The floor of 57 is a floor on _detected_ defects. True legibility is worse.** Before
> investing more in lowering the number, the detector must catch these classes — otherwise the
> metric is blind to real problems (the exact theme the SR-79 host-nudge fix already exposed:
> a lever gamed a narrow gate the eyeball caught). **Detector fidelity is the higher-value
> next step than chasing the residual floor.**

## Detector/recognizer gaps (undetected defects)

| # | issue | fixture | defect diagnose() misses | likely cause |
|---|-------|---------|--------------------------|--------------|
| 1 | SR-180 | adp5052 U1 | wires at pins 12/28/45 traverse the IC **body** to reach the far side, unflagged | `wire_through_body` pin-attachment exemption too broad — exempts any pin-touching wire, incl. ones crossing the whole body interior |
| 2 | SR-181 | lt3045 U1 | net labels placed **over visible pin-name text**, unflagged | `label_over_pin_text` builds no obstacle for *visible* pin names (only the hidden-name drop path exists post-L1) |
| 3 | SR-182 | tps7h4012 R1/R2 | a feedback **divider** (R1/R2 share VSNS) drawn as two **disconnected floaters**, unflagged | divider recognizer misses pairs connected only by a shared sense-net label; no diagnose() check for "divider as floaters" |

All three mean the corpus floor **undercounts**. #1/#2 are pure detector fidelity; #3 is a
recognizer gap (motif miss) that is also a circuit-**intent** legibility failure — the reader
can't see it's a divider.

## Landing regression (separate)

| # | issue | what |
|---|-------|------|
| 4 | SR-183 | `test_power_glyph_refine[dual_ldo_power_tree]` — refine raises SOFT 7→8. **Pre-existing on the branch** (fails at `bfe95129`), but `origin/main` passed pre-SR-179, so landing regressed this one test on main. Bisected: main PASS / branch FAIL / merge FAIL. |

### SR-183 root cause (2026-07-05)
`power_glyph_refine`'s own module docstring mandates it run "AFTER `wire_hygiene` … as the very last
geometry actor … on the final emitted geometry" — its per-move gate (lethal/HARD held + SOFT not
risen + honest cost drops) is only sound if nothing runs after it. **But in the current `_run_once`
it runs EARLY (glue.py:2092)**, before `_repair_floating_pins` (2120), `port_labels` (2266),
`glyph_pierce_refine` (2335), the `wire_hygiene`/`resolve_crossing_trunks` blocks (2363/2493),
`collinear_label_runs` (2497), and `_nudge_pierced_hosts` (2596). Several of those are the greenfield
**L2/L3/L4/SR-79 wire actors that SR-179 merged in.** Instrumented proof: the refine's own final `_score()`
on dual_ldo is clean `(0,0,7,3)` (SOFT held at 7); the `+1 SOFT` (an `inter_net_wire_crossing`) is
induced by a *downstream* actor reacting to the refine's relocated GND stub. In-mem and serialized
pools AGREE on the final `(0,0,8,8)` — so this is an ACTOR-ORDERING bug, not a frame/pool mismatch.
Production is unaffected: the lever selector scores the final serialized frame and won't pick a
net-negative lever, and dual_ldo's committed golden is byte-identical — only the forced-lever unit
test (`_run_once(power_glyph_refine=True)`) sees it. Fix options: (a) move `refine_power_glyphs` to run
LAST as its docstring mandates (pipeline reorder; needs corpus byte-safety validation — it's opt-in so
goldens are safe iff no committed combo selects it); (b) reconcile the test (it over-asserts a clean
full-pipeline win for a lever production only applies when the selector proves it net-positive).

## Evidence
`renders/schematic/2026-07-05/corpus_legibility_review/{adp5052,lt3045,tps7h4012}.annotated.png`
(annotated with the defects `diagnose()` *did* catch — the gaps above are the ones NOT circled).

## Suggested next-session framing
1. **Detector fidelity first** (SR-180/SR-181/SR-182) — make `diagnose()` catch what the eyeball sees,
   then re-measure the honest floor. Cheap, high-leverage: the number becomes trustworthy.
2. **Fix the SR-183 regression** (small, soft-tier) or reconcile with main's power_glyph fix.
3. Only then weigh the research-grade dense-column part-relocation (tps546c25-class), which is
   where the remaining *detected* floor lives.

---

## Forensic grounding — 2026-07-05 session (code-level, not eyeball)

Reproduced all three on `docs/sch-gd-detector-gaps` (based off `greenfield-sch-motifs`
merge, floor 57). Faithful `diagnose()` (all detectors ON, `faithful_pin_text=True`) on the
default-combo emits:

| fixture | lex (L,H,S,C) | notable kinds |
|---------|---------------|---------------|
| adp5052 | (0,7,8,33) | `structural_pin_label`×12 (cosmetic), `wire_through_own_power_body`×4 |
| lt3045 | (0,2,3,16) | `label_over_pin_text`=**0**, `structural_pin_label`×7 |
| tps7h4012 | (1,4,4,16) | `inter_net_wire_crossing`×1, no divider kind |

**ROOT CAUSE (unifies all three): these motif-failure fixtures build the IC from a generic
`Connector_Generic:Conn_01xNN` placeholder** (adp5052 → Conn_01x49, lt3045 → Conn_01x11).
That standard KiCad connector symbol **hides pin NAMES** (`(pin_names (offset …) (hide yes))`)
but **renders pin NUMBERS** (`pin_numbers` default-visible, 1.27 mm). Every "detector gap"
below is an artifact of scoring a thin (2.5 mm-wide) connector-as-IC. The gaps are real, but
**their mechanism differs from the eyeball hypotheses** — do NOT implement the table above verbatim.

### SR-180 (adp5052 `wire_through_body`) — hypothesis needs revision
- The 12 `structural_pin_label` cosmetics = wires demoted by `_wire_is_body_stub`. **Instrumented
  every large-body exemption on adp5052: all are `Conn_01x49` stubs, interior_len ≈ 2.54 mm across
  the connector's 2.5 mm width (frac_axis 1.0 only because the body is thin).** No genuine deep
  IC-interior slash surfaced. "Pins 12/28/45" are *connector* pins, not IC pins.
- **Collision with existing contract:** `test_wire_from_bodys_pin_crossing_its_own_body_is_cosmetic`
  (boundary_score:1125) *blesses* a pin-attached wire crossing a body full-width as COSMETIC
  ("the user accepts it"). A naive penetration-fraction tightening breaks that blessed case.
- `_wire_is_body_stub` is on the **non-faithful path too** (not behind a detect flag) → tightening
  it changes the placer/lever pool → **emission churn / goldens break**. Byte-safe only if gated
  behind a new diagnose-only flag.
- **Verdict:** low-value / high-risk as a detector tweak. The honest defect here is "stub rakes the
  connector's pin-number column," which is really the SR-181 pin-number question, not a body cut.

### SR-181 (lt3045 `label_over_pin_text`) — hypothesis INVERTED
- `label_over_pin_text` = 0 in the faithful score is **correct, not a bug**: `Conn_01x11` hides pin
  names, so KiCad draws no name text; the L1 `drop_hidden_pin_names` faithfully drops all 11
  PIN_TEXT (with drop=False there are 6 phantom label×PIN_TEXT overlaps — exactly the class L1
  was built to suppress).
- **The real gap:** the still-visible text at each pin is the **pin NUMBER** (`pin_numbers`
  default-visible). The scorer models pin-NAME text only (`_PIN_TEXT_INWARD_OFFSET_MM`), and builds
  **no obstacle for pin-number text**. A net label over a pin number is therefore invisible to
  `diagnose()`. That is the honest, byte-safe (faithful-path-only) detector fix — but it requires
  modeling pin-number render positions (perpendicular offset above the pin line, not the inward
  name offset) and a judgment call: *is a label-over-pin-number a legibility defect worth flagging?*

### SR-182 (tps7h4012 R1/R2 divider-as-floaters) — recognizer/intent gap (unchanged, cleanest)
- Genuinely no `diagnose()` kind exists for "two 2-pin passives sharing a sense net drawn as
  disconnected floaters." No collision with an existing contract. This is a NEW detector (intent
  legibility), fuzzier to specify but the most legitimately actionable of the three.

### Net recommendation
The eyeball review's instinct ("detector is blind, fix fidelity before chasing the number") is
right; the specific mechanisms were guessed from the render and two of three are off. Ranked:
1. **SR-181 as pin-NUMBER-text modeling** — cleanest honest win, byte-safe (faithful path only, placer
   uses drop=False regardless → emission byte-identical). Adds a real `label_over_pin_text` (or a new
   `label_over_pin_number`) mass on the connector-as-IC fixtures → floor rises to honest value.
2. **SR-182 divider-as-floaters detector** — new intent check, no contract collision, but needs a spec.
3. **SR-180 — DEFER / reframe.** As written it's a thin-connector artifact colliding with a blessed
   test and the non-faithful path. The underlying "stub rakes the pin-number column" is subsumed by SR-181.

**Deeper root fix (out of detector scope):** these fixtures shouldn't emit a bare connector as the
IC at all — D1 spec re-authoring (give the placeholder a real multi-pin chip symbol) removes the
name-hidden/number-visible mismatch that produces SR-180+SR-181 simultaneously.

---

## Implemented 2026-07-05 (branch `docs/sch-gd-detector-gaps`)

User chose: implement **SR-181 + SR-182**, flag label-over-pin-number. SR-180 deferred (reframed above).

### SR-181 — pin-NUMBER text modeling (MEASUREMENT-only, faithful path)
- `obstacle_pool_parser._pin_numbers_hidden()` (mirror of `_pin_names_hidden`) + per-pin
  `numbers_hidden`; `build_pool_from_sch(model_pin_numbers=…)` registers a `PIN_TEXT` obstacle
  (uuid `…/pinnum/<i>`) for the visible pin NUMBER at the pin-LINE midpoint, so a net label over it
  flags the existing `label_over_pin_text` kind (no new kind, no scorer change).
- **SCOPED to `names_hidden` pins** (user decision): the re-baseline showed "flag always" dings 9
  clean goldens + 18 same-pin number×name `pin_text_over_pin_text` on bq25622 (artifacts of modeling
  a number beside a *visible* name). Restricting to hidden-name pins keeps the honest connector-as-IC
  signal and drops the artifacts (bq25622 back to unchanged).
- `score_schematic` passes `model_pin_numbers=faithful_pin_text`; `diagnose()` (faithful) opts in.
  Emission pool (default OFF) untouched ⇒ **byte-identical**.

### SR-182 — divider-as-floaters (spec-aware intent detector, OPT-IN)
- New `ViolationKind.DIVIDER_AS_FLOATERS` (SOFT) + `_detect_divider_floaters(pool, spec)`: a ≤3-node
  tap net with exactly two distinct 2-pin resistors whose OTHER pins are on different nets (a series
  divider, not a rail or parallel pair), realized by ≥2 net-labels (floaters) rather than a wired
  R-over-R stack. Gated by `detect_divider_floaters` (default OFF; `diagnose()` opts in).
- Calibrated on geometry: proper dividers (goldens regulator/mosfet_gate_drive/opamp_inverter) carry
  0 tap-net labels → **score 0**; tps7h4012 VSNS has 3 labels → flags. Added to floor `LEGIBILITY_KINDS`/
  `KIND_TIER` (soft).

## Next-item scoping — 2026-07-06 (post SR-181/SR-182/SR-183, branch pushed)

**New honest floor = 215** across 33 fixtures (summing the re-ratcheted
`legibility_floor_baseline.json`). The pre-detector "57" was the *detected* floor — making
`diagnose()` honest revealed true legibility debt is ~3.8× higher. Debt breakdown:

| kind | count | % | note |
|------|------:|--:|------|
| `label_over_pin_text` | **148** | **69%** | the SR-181 class — labels over the pin-NUMBER column of connector-as-IC placeholders |
| `wire_through_own_power_body` | 40 | 19% | placement/routing debt (needs part-relocation, research-grade) |
| `divider_as_floaters` | 12 | 6% | the SR-182 class |
| annotation/label/wire misc | 15 | 6% | |

Top fixtures: tps59124 (34), tps65263 (29), adp5052 (22), tps546c25 (18), tps546c23 (17) —
**all connector-as-IC datasheet boards**; their debt is almost entirely the 148 pin-number-column labels.

**Highest-value next item = the "deeper root fix" (D1 re-authoring): synthesize a real named-pin IC
rectangle symbol instead of `Connector_Generic:Conn_01x{pin_count}`.** Root located: `circuit_to_spec.
map_ic_footprint()` (circuit_to_spec.py:331-361) returns the generic connector for any *unmapped*
package (`matched=False`). But `circuit_to_spec` already receives `pinmaps` (IC ref → pin-name→number),
so **the pin names needed to draw a proper symbol are in hand** — the connector just discards them
(`(pin_names (hide yes))`, numbers default-visible, 2.5 mm-wide body → the label crowding). A real
wide-body symbol with visible, function-sorted named pins would eliminate most of the 148 (69% of the
floor) at the source AND kill SR-180 (no thin-connector body-stub raking).

**Blast radius / why this needs a go-ahead, not an autonomous commit:**
- **No synthesizer exists** (`symbol_lib.py` absent; `symbol_catalog.py` doesn't build rectangle
  bodies) → must build named-pin IC-symbol synthesis + pin-side/role assignment + wire into emit.
- **Not byte-safe**: it rewrites the emitted `.kicad_sch` for every connector-as-IC board (~15+
  datasheet fixtures) → committed goldens churn → full re-baseline + the mandatory per-fixture
  render/eyeball loop (CLAUDE.md step 3). This is a multi-step directed feature, not a quick win.
- **Open validation question**: does a wide named-pin body actually *clear* the 148 label overlaps, or
  merely convert them to label-over-NAME overlaps? Needs a prototype on adp5052/lt3045 before committing.

**Ranked next items:**
1. **D1 real-IC-symbol synthesis** — targets 69% of the honest floor; high-value, high-blast-radius,
   needs buy-in on approach + acceptance of the golden re-baseline. Recommend a 1-fixture (lt3045)
   prototype first to answer the validation question before the corpus-wide rewrite.
2. `wire_through_own_power_body` (40 / 19%) — part-relocation, **research-grade / DEFER** (the
   tps546c25-class dense-column problem the doc already flagged as step 3).
3. SR-180 body-stub tightening — DEFERRED (thin-connector artifact, subsumed by D1; see above).

## D1 prototype result — 2026-07-06 (lt3045, ANSWERED: naive synth RELABELS, not clears)

Built a named-pin IC rectangle symbol synthesizer (`scratchpad/d1_proto_lt3045.py`) and injected it
for lt3045's U1 via `spec["_lib_symbols"]={"Custom:LT3045":block}` + `part.symbol="Custom:LT3045"`
(the `run_on_spec` corpus path picks it up at glue.py:713 — no emitter change). Pins split by role
(VIN/ctrl left, VOUT/PG right, GND bottom), visible names, wide body, 5.08 stubs. Measured honest
`diagnose()` lex, same harness both ways:

| build | lex (L,H,S,C) | label_over_pin_text |
|-------|---------------|--------------------|
| BEFORE (stock Conn_01x11) | (0, **0**, 10, 13) | 7 (labels over pin-**number** column) |
| AFTER (synth Custom:LT3045) | (0, **1**, 12, 5) | 8 (labels over pin-**name** text) |

**The symbol swap did NOT clear the crowding — it RELABELED it** (label-over-number → label-over-name,
7→8) and **added a HARD** (`wire_through_own_power_body`) + new `same_net_label_overlap` /
`inter_net_label_overlap`. Cosmetics fell 13→5 but the tier tuple got WORSE (1 HARD > 0). Root cause is
**architectural, confirmed in both renders**: sch_gd emits a net label at *every* pin stub regardless of
whether the pin already has a visible functional name, so a visible name just becomes the new overlap
target; and same-net pins (VIN×3, VOUT×2) now each get a duplicate label that stack-overlaps.

**Implication — D1 is a 2-part change, not a symbol swap:** to actually win it needs
(1) the named-pin symbol synth PLUS (2) **net-label SUPPRESSION at pins whose visible name conveys the
net** (the real datasheet convention — the pin name IS the label), PLUS (3) multi-side placement/routing
tuning (the naive multi-side body induced the body-pierce HARD). That is materially more than the "swap
the symbol" the 69%-floor headline implied. The prototype did its job: it caught this BEFORE any
corpus-wide rewrite. Byte-fidelity caveat: the hand-rolled symbol loads in our parser (diagnose works)
but kicad-cli's strict loader rejects it — a production synth must emit KiCad-valid symbols. Also a
heuristic bug (PGFB matched `"PG"` → wrong side) to fix in any real version.

**Recommendation:** the decisive next experiment is to add net-label suppression at named pins and
re-measure — if that clears the label mass without the HARD, D1 (both parts) is worth the corpus
rewrite; if not, D1's value is smaller than the raw 148 count and the honest floor's connector-as-IC
mass is partly intrinsic to the per-pin-label emit model. This is an emit-path change → needs a
go-ahead before building.

## D1 prototype v2 — 2026-07-06 (PIVOT: label-GROUPING beats symbol synth, symbol-independent)

Followed the prototype fork by testing the connectivity-safe form of "label suppression":
**net-label GROUPING** — for same-net collinear pin labels, keep ONE and connect the rest with a
wire (netlist-preserving by construction). Measured 4 lt3045 variants (`scratchpad/d1_proto_v2.py`),
ERC-verified on the stock-connector ones (kicad-cli loads them):

| variant | lex (L,H,S,C) | label_over_pin_text | ERC |
|---------|---------------|--------------------|-----|
| A stock connector, per-pin labels | (0,0,10,13) | 7 | **0 errors** |
| **B stock connector + grouping** | **(0,0,7,10)** | **4** | **0 errors** |
| C synth symbol, per-pin labels | (0,**1**,12,5) | 8 | (won't load) |
| D synth symbol + grouping | (0,**1**,9,4) | 5 | (won't load) |

**Findings:**
1. **Label-grouping is the real lever and it is SYMBOL-INDEPENDENT.** On the *stock* connector (B),
   collapsing same-net collinear pin labels to wire+single-label dropped label_over_pin_text 7→4 and
   SOFT 10→7, **ERC clean (netlist whole)** — eyeball-confirmed: the VIN×3 and VOUT×2 label stacks
   collapse to one each with a connecting wire. (−3 labels, +2 wires.)
2. **The symbol synthesis is unnecessary AND counterproductive here.** B (stock+grouping) is strictly
   better than C/D — the synth's multi-side body *adds* a `wire_through_own_power_body` HARD that B
   never has. So the expensive D1 symbol rewrite is the wrong tool for the 69% mass.
3. Residual on B (4 label_over_pin_text) = the SINGLETON control pins (SET/ILIM/PGFB/PG) whose lone
   label still overlaps its pin-number — that's the placement/local-wiring (research-grade) part, not
   grouping.

**REVISED recommendation — build a `group_same_net_pin_labels` sch_gd lever, NOT D1:**
- Wire same-net collinear pins (same ref, same net, collinear tips, ≤~3 mm gaps) + emit ONE label per
  run. Insert at the per-pin label loop (glue.py:1287-1294). Netlist-preserving (ERC-proven).
- Gate it with the normal lever selector (final serialized score) so it only applies where it wins →
  byte-safe for any golden that doesn't select it. Far cheaper/safer than D1: no symbol synth, no
  golden-symbol rewrite, no corpus re-baseline gamble.
- Then re-measure the corpus honest floor (was 215; the 148 label_over_pin_text should fall
  materially). D1 symbol synthesis: DROP (prototype-disproven as the lever for this mass).

## Grouping lever — corpus measurement 2026-07-06 (REALITY CHECK: modest, small-LDO only)

Shipped the `group_same_net_pin_labels` mechanism (`707e9b4e`, byte-safe opt-in, 7 tests). Then measured
its impact across the 23 lopt>0 corpus fixtures in the PRODUCTION scenario (each fixture's baseline combo
vs `{**combo, group_same_net_pin_labels:True}`, real emit path, `scratchpad/measure_grouping_corpus.py`):

**corpus `label_over_pin_text`: 148 → 132 (Δ −16, −11%)** — far below the 69% headline. Why:
- Only **6 fixtures changed**, all small LDOs with power STACKS: lmr33630 4→3, lt3045 6→4, lt8640 8→5,
  lt8640s 5→3, tps546c23 16→11, tps65263 23→20.
- **Big connector-as-IC fixtures UNCHANGED**: adp5052 12→12, tps59124 28→28, tps546c25 8→8, tps61088 5→5,
  bus_with_third_consumer 8→8. On a 41–49-pin IC most pins are UNIQUE nets (1 label each) → nothing to
  group. Grouping only collapses DUPLICATE same-net labels, so it cannot touch the unique-net crowding
  that is the BULK of the 148.
- **2 HARD regressions** (lt3045 0,1→0,2; tps546c23 0,1→0,2 — a connecting wire rakes a glyph/body on the
  host_nudge base) → the selector must gate these OUT. tps65263 instead IMPROVES HARD (4→3): net win.
- **ERC delta = 0 everywhere** (netlist-safe confirmed; the 3 ERC=1 fixtures are pre-existing, unchanged).

**Honest verdict:** under selector gating (accept only tier-non-regressing), grouping is a CLEAN but
MODEST ~−9 lopt win on ~4 small-LDO fixtures (lmr33630/lt8640/lt8640s/tps65263). It is NOT the crack in
the 69%. The dominant floor mass = big-IC UNIQUE-net label crowding (adp5052/tps59124/tps546c25), which
is placement/symbol-bound (route pins to consumers / distribute pins on a real multi-side body), i.e. the
research-grade part — grouping structurally cannot help it. Land the lever (small honest win, netlist-safe)
but do not expect it to move the floor materially; the 148 is mostly placement debt, not duplicate labels.

## Scoping the placement-bound bulk — 2026-07-06 (GROUND TRUTH + fix ladder)

Characterised the dominant floor mass (the 148 `label_over_pin_text` grouping can't touch) from geometry
+ renders (`scratchpad/scope_bigic_crowding.py`, renders `renders/schematic/2026-07-06/scope-bigic-crowding/`):

**GROUND TRUTH (confirmed, not eyeballed-guessed):** every `label_over_pin_text` violation is
`<IC-uuid>/pinnum/<i>` vs a net-label uuid — i.e. each net label overlaps **its OWN pin's NUMBER text**,
not another label. adp5052 (0,6,26,33): 12 of them; tps59124 (0,4,37,62): 28; tps546c25: 8. The render
shows why: the connector-as-IC placeholder is a **single N-pin column** (adp5052 = Conn_01x49) with the
red pin numbers 1..N running down it, many pins no-connect (×), and each functional pin's net label
(SW3/FB5/VOUT5/PVIN1…) crammed on top of its own red number. So the 148 = **net-label-over-connector-
pin-NUMBER on a dense single column** — a label-*placement* problem, NOT unique-label-vs-label.

**ROOT (three layers):**
1. The connector-as-IC placeholder emits one tall pin column with pin NUMBERS visible (names hidden).
2. There IS an outward label-slide mechanism — `wire_label._slide_labels_off_annotations` +
   `_LABEL_SLIDE_MM=(0,2.54,…,12.7)` — that slides a label along its pin's outward axis on a stub
   (connectivity-safe) to clear obstacles. But its clear set is `_LABEL_HARD_KINDS={ann,power,label,title}`
   (+body when grazing) — it **DELIBERATELY excludes pin-text** (comment: chasing it "churns clean labels
   into worse label_over_pin_text SOFTs"). So it never slides to clear a pin number.
3. SR-181's pin-NUMBER obstacle is NEW this session and not in that clear set.

**FIX LADDER (tractable → deep):**
- **B — extend the label-slide to clear pin-NUMBER text (RECOMMENDED PROTOTYPE).** Add the `pinnum`
  obstacle to `_slide_labels_off_annotations`'s clear_kinds so a crammed label slides one step (2.54 mm)
  past its pin number. Surgical reuse of an existing, stub-based, connectivity-safe, already-tries-
  increasing-distance mechanism; directly targets the 148; no info loss. RISKS to measure: (a) the churn
  the design comment warned about; (b) dense-column outward room — adp5052 has components on BOTH sides,
  so slid labels+stubs may hit `label_over_annotation` HARD or run out of room (the slide already scores
  HARD kinds, so it'd refuse rather than regress, but then it just no-ops on the tightest pins).
- **A — hide the connector pin numbers at emit** (they're placeholder noise). Trivial (`(pin_numbers
  (hide yes))` on the emitted connector), clears the whole 148 obstacle set. But loses pad→schematic
  traceability and is partly DETECTOR-FACING (removes exactly what SR-181 was built to flag) — a judgment
  call about whether a connector-placeholder's sequential number is information or noise.
- **C — real distributed multi-side IC symbol / consumer-adjacent placement.** The deep, correct fix
  (pins grouped by function on 2–4 sides, numbers small, labels clear); research-grade; D1 naive single-
  symbol synth already disproven (relabels). 

**RECOMMENDATION:** prototype **B** first (extend the slide's clear set to `pinnum`, measure floor drop +
HARD/churn cost on adp5052/tps59124/tps546c25, ERC-check). It's the only option that reuses proven
connectivity-safe machinery and neither loses info (A) nor needs a new symbol/placer (C). If B is
density-blocked on the worst columns, the residual is genuinely C-class placement work.

## Prototypes B + A — 2026-07-06 (both viable; A simpler+full, B faithful+partial)

**B — slide labels outward to clear their pin-number** (`scratchpad/proto_B_slide_sim.py`, simulated
against the real faithful obstacle field: for each crammed label, does an outward slide clear ALL
pin-numbers without hitting a body/power-glyph/free-text/other-net-label?):

| fixture | crammed | CLEARED | density-BLOCKED |
|---------|--------:|--------:|----------------:|
| adp5052 | 18 | 14 | 4 |
| tps59124 | 32 | 29 | 3 |
| tps546c25 | 10 | 9 | 1 |
| lt3045 | 6 | 5 | 1 |
| lt8640 | 11 | 11 | 0 |
| tps65263 | 26 | 20 | 6 |
| **TOTAL** | **103** | **88 (85%)** | **15 (15%)** |

**B is 85% achievable** — NOT density-blocked as feared (my first pass falsely counted the sheet-wide
`subsystem_region` bbox + the label's own 0.1 mm `pin_tip` as blockers → 0/103; real blockers are only
part bodies / power glyphs / free-text). The 15% blocked = a cap body or GND glyph genuinely sitting in
the outward direction (C-class placement). CAVEATS (why B is a 2-part change, not a slide tweak): (1) the
production slide's self-gate (`glue.py:1560`, revert-if-lex-rises) uses `score_schematic` WITHOUT
`faithful_pin_text`, so it's BLIND to pin-numbers → would revert these slides; B needs the gate to VALUE
pin-number clearance (an emission change). (2) 88 new stub wires add cosmetic/structural_pin_label the sim
does NOT score — the real net floor effect needs the live slide + re-diagnose (grouping taught this).

**A — hide the connector-as-IC pin numbers** (insert `(pin_numbers (hide yes))` on the placeholder;
`renders/…/scope-bigic-crowding/adp5052_A_hidenums.png`): adp5052 lex `(0,6,26,33)→(0,6,11,33)`,
label_over_pin_text **12→0**; clears the WHOLE mass on every connector-as-IC fixture (trivially — no
pin-number obstacle to overlap). **Eyeball-confirmed GENUINE gain, not gaming**: the red 1–49 column
vanishes and the net labels become readable; the sequential connector numbers were unreadable noise
crammed under labels. Loses only the VISUAL pad number (the netlist still records pin→pad), and for a
PLACEHOLDER connector that number isn't the real IC pin function anyway.

**Comparison / recommendation:**
- **A**: trivial emit change, **100%** coverage of the 148, eyeball-legit, only visual-number loss.
  Judgment call: it hides exactly what SR-181 (shipped this session) flags — defensible (hiding genuinely
  fixes the defect), but it makes SR-181 moot for placeholders.
- **B**: keeps numbers visible, **85%** coverage, but is a 2-part emission change (slide + faithful gate)
  + adds 88 unscored stubs + 15% density-blocked.
- **Recommend A** as the tactical fix (cheap, full, eyeball-verified) IF we accept hiding placeholder pin
  numbers; keep B as the faithful fallback if numbers must stay visible. Either way the residual deep mess
  (49-pin single column, many no-connects) is the D1/placement frontier. **This is a design decision for
  the user** (hide placeholder numbers vs preserve+slide).

## A IMPLEMENTED — 2026-07-06 (user chose "Build A"), behind a default-OFF flag

`serialize(..., hide_placeholder_pin_numbers=False)` (`serialize.py`): two helpers —
`_connector_as_ic_libs(parts)` selects lib_ids that are a `Connector_Generic:Conn_NNxMM` symbol on a
`U*` reference (the placeholder; a real `J*` connector keeps its numbers), and
`_hide_pin_numbers_in_blocks(blocks, libs)` inserts `(pin_numbers (hide yes))` into those lib_symbol
blocks (idempotent — blocks that already carry a `pin_numbers` directive, e.g. `Device:C`, are untouched).
The pin→pad instance data is unchanged; only the rendered number glyph is suppressed.

**Key impl subtlety:** the lib_id must be resolved the way the serializer's `lib_of` does —
`p.symbol or default_symbol_for(p.ref, p.footprint)`. The multi-section fixtures (adp5052/tps59124/tps546c25)
carry `symbol=None` on the IC and synthesise the connector lib_id from the footprint (`QFN-48 → Conn_01x49`);
keying off `p.symbol` alone silently missed them (measured 12→12 until fixed → 12→0).

**Byte-safe:** default OFF → `_blocks = catalog.all_blocks()` unchanged; the 17 trustworthy `emit_golden_fast`
goldens stay byte-identical (verified; the 21 "fails" are exactly the `ci_deselect.py` known-reds, run raw).

**Measured (per-fixture, flag OFF→ON, ERC on the ON variant):**

| fixture | label_over_pin_text OFF→ON | lex SOFT OFF→ON | ERC(ON) |
|---------|:--:|:--:|:--:|
| lt3045 | 6→**0** | 10→4 | OK |
| adp5052 | 12→**0** | 26→11 | OK |
| tps546c25 | 13→**0** | 23→9 | — |
| tps59124 | 30→**10** | 37→14 | — |
| **TOTAL** | **61→10 (−84%)** | | |

Clears the label_over_pin_text mass on connector-as-IC fixtures, ERC-clean (hiding numbers is netlist-safe).
tps59124's residual 10 are on parts the `U*` gate deliberately skips (its non-`U`/real-connector placeholders
keep their numbers) — conservative by design. **8 new unit tests** (`test_sch_gd_hide_placeholder_pin_numbers.py`),
all pass.

**ENABLED IN PRODUCTION — 2026-07-06 (user go-ahead), commit `43048eb8`.** Flag turned ON at the three
FINAL-emit sites (all selector-blind — the scorecard/selector use `serialize_to_file` DEFAULTS, flag OFF,
so selection does NOT churn; same pattern as `horizontal_fields`):
- `golden.SERIALIZE_KW` (goldens + corpus/floor emit)
- `sch_writer.build_sch` (the shipped public artifact)
- `legibility_floor.legibility_counts` (the tracked floor)

Re-baseline (reviewed):
- **15 committed `.canon.sch` regenerated** — diff is `pin_numbers`-ONLY (+48 lines, 0 deletions, 0 geometry
  change; the filter for any non-`pin_numbers` line change came back empty), so the pre-existing drift
  fixtures (indicator/diff_pair/i2c) are byte-untouched except the directive.
- **`legibility_floor_baseline.json` re-ratcheted DOWN** corpus-wide: tps546c23 17→1, tps65263 29→6,
  adp5052 22→10, tps59124 34→15, lt3045 8→2, lt8640 8→0, lt8640s 5→0, opamp/same_net/mcu_congestion 1→0.
  **Regen-guard LESSON:** `legibility_counts` returns `{}` for BOTH emit-failure AND genuine-zero; a naive
  "empty ⇒ keep old" guard wrongly preserved 5 fixtures whose floor was ENTIRELY `label_over_pin_text` (it
  drops to 0). Under box contention `diagnose`'s `kicad-cli sch erc` subprocess ALSO returns `{}` — so
  distinguish by measuring WITHOUT the try/except (exception = real failure; clean `{}` = genuine zero).
  Each of the 5 verified by direct OFF-vs-ON (e.g. lt8640 OFF=`{label_over_pin_text:8}`→ON=`{}`).
- `emit_golden_fast` 17/17 (subprocess-free, reliable under load). Gate-train (fast) bless queued via flock.

### Validation
- 8 new unit tests (`test_boundary_score.py`), all pass.
- **17/17 committed goldens `emit_golden_fast` byte-identical** — emission unaffected (both detectors
  measurement-only / opt-in). The 21 emit fails are the pre-existing no-`.canon.sch` corpus fixtures.
- `test_hand_gold_is_clean`: 14 pass, 1 pre-existing (`indicator_not_anchored` serialized lethal — not
  from this change; my additions are SOFT-only and don't touch `serialized_lex`).
- Floor baseline re-ratcheted UP to the honest values (`legibility_floor_baseline.json`): 22 fixtures
  rose (all via the new SOFT kinds). Eyeball-confirmed on lt3045 (`renders/schematic/2026-07-05/
  detector-gaps-181-lt3045/`) — VIN/ILIM/PGFB/VOUT labels visibly crammed over the pin-number column;
  R3/R4/R5 scattered floater dividers. Both detectors are honest, not artifacts.
