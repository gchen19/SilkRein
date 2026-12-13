# sch_gd Phase 3 — cascade → declarative lever registry: dedicated-session kickoff (2026-06-09)

**For:** a fresh-session agent taking Phase 3 of the `sch_gd_cleanup_streamline_kickoff_2026-06-09.md`
plan. This is **the architectural heart** of the streamline and its highest-effort phase. Read the
companions first: the streamline kickoff (Phase 3 section), `sch_gd_lane_arbiter_handoff_2026-06-09.md`
(Phase 3's proof case), the Phase-2 decomposition map (`scratch/phase0/phase2_scoping/FINDINGS.md`),
and the experiments report `kicad_mcp/design/sch_gd_experiments_report_2026-06-09.md` (PR SR-49 —
**read its E2×E5 result before writing any selector code**; it changes the goal).

## Where this sits (state at handoff)

Branch `sch-gd-streamline-phase0` carries, all committed and green:
- **Phase 0** — the verification foundation: determinism (`_build_runs` fix), the golden harness,
  netlist-equivalence (0c), the (B–F) invariant toolkit, negative controls. This is your safety net.
- **Phase 2** — `glue.py` decomposed 5370→~2118 lines. **`selection.py` (≈517 lines) is the single
  file you rewrite** — it holds the entire 8-stage cascade (`_select_lever_combo`, `_override_holds`,
  `_pick_best_lever_run`, `_auto_select_levers`, `_spec_key`, `_design_is_small`, + the
  `_AUTO_LEVER_*` / `_DEFAULT_LEVER_CANDIDATES` / `_AUTO_LEVER_CACHE` constants). Scoring lives in
  `scoring.py`, trigger detectors in `layer3_judgment/detectors.py`, lever bodies in their
  `layer1/layer2` modules. `glue.py` re-exports every moved private (test-compat).
- **Phase 4** — ONE canonical lethal definition; `_serialized_lex ≡ score_schematic`. The selector's
  acceptance signal is now single-sourced — you build the registry on a *unified* lethal vector.
- **#5** — two ERC-clean production shorts fixed (shared `foreign_wire.py` predicate).
- **#9/SR-10** (shipped) — a robust **set-equality (E) gate** and a **session-scoped emit cache** (the
  fast inner loop is ~1.5× faster; the (E) probe re-emit collapsed 2→1 per fixture).
- **#6 canonicalize-at-entry — BLOCKED, and it became a Phase-3 deliverable (see its own section
  below).** It is NOT in place; do not assume input-order-stable goldens yet.

So you start with: a **fast, deterministic, single-lethal-definition inner loop** with the cascade
**isolated in one file** — but the emit is still **input-order-sensitive**, and closing that is
entangled with the selector you're about to rewrite.

## The cascade wall (why this phase exists)

`selection.py`'s `_select_lever_combo` is **8 sequential override stages**, each building
`_build({**combo, lever:True})` *on top of the previously accepted combo* and mutating a running
`chosen`. Acceptance is "beats whatever the previous stage left" → **order-dependent**. This is the
bug generator (orient×mirror fight; the lane-arbiter's "groups fight at the shared edge"). Adding a
lever = another bespoke stage. The lane-arbiter handoff records **four failed attempts** to compose
its work inside this structure and concludes: *"the arbiter must be ONE coordinated pass, not a lever
stack … placement ORDER is load-bearing."* The cascade cannot express grouped, order-sensitive
placement. That is the wall Phase 3 removes.

Cascade facts (from the decomposition map §3, verify against `selection.py`):
- Stages **1 (orient)** and **2 (comb)** keep **bespoke** acceptance — their improvement is a
  *reduction metric* (fewer overlay shorts; fewer visual shorts, iterative), not the symmetric
  "regress nothing." Stages 3–8 route through the shared `_override_holds` (3/6/7 add a bespoke
  pre-condition). The Phase-3 job is to express orient's and comb's improvement as **registry data**
  (a metric + direction), so acceptance is single-sourced for ALL levers.
- The cross-pass contract is **owner-sets** — `coupled_decaps` / `bypass_owned` / `comb_caps` — a
  part-set placed up front and excluded from downstream de-collision/block-pack. This is *already*
  the `lane_owned` mechanism the lane arbiter needs.

## ⚠ THE HARD CONSTRAINT — read this before designing anything

**Phase 3 is a REFACTOR, not a selection-quality change. Land it SELECTION-PRESERVING.**

PR SR-49's **E2×E5** measured it directly: a stronger search (a portfolio) strictly lex-beat the
production pick on 7/17 fixtures — but **2 of the 3 biggest lex wins read WORSE to a blind VLM**. The
hand-tuned **soft tier is Goodhart-able**: any selector that optimizes harder into it produces
*technically better, uglier* schematics. Therefore:

- The registry must select the **same combo the cascade does today** on every corpus fixture (the one
  intended exception is the lane arbiter's two fixtures). Prove it with the **(C) differential** gate
  (`verification.invariants.differential_run`): registry vs cascade, **lex-equal-or-better, never a
  surprise strict win**. A strict win that isn't the lane arbiter is a RED flag, not a feature.
- **Do NOT** add portfolio/input-order/best-of-K search, deeper candidate grids, or any
  selector-strengthening in Phase 3. Those are **blocked on the objective fix** (M3: a VLM-distilled
  scorer, or at minimum VLM-majority-gating of soft-tier trades). Phase 3 changes the selector's
  STRUCTURE (order-independent, extensible, one acceptance), not its TASTE.

The win of Phase 3 is **order-independence + extensibility + the lane arbiter**, not a higher score.

## Canonicalize-at-entry — a Phase-3 deliverable (the input-order contract)

PR SR-49 (E1) measured the engine's pervasive instability: shuffling a spec's `parts`/`nets` list order
changes the emit on **17/17** fixtures, because list position is the universal placement/routing
tie-break. Two semantically-identical `build_project` dict specs therefore produce different
schematics. The proposed fix (E1d) is **canonicalize-at-entry**: sort parts by ref, nets by name,
nodes within nets, at the sch_gd entry only (NOT global `parse_spec` — it's shared with the PCB path).

**This was attempted as a standalone gated change (2026-06-09) and BLOCKED — keep the finding, it is a
Phase-3 test case.** With the `_build_runs` fix already in, canonicalize-at-entry achieved **17/17
byte-stable** (even E1d's residual drifters gone), **netlist partition unchanged**, and **PCB path
untouched** (verified byte-identical). But it **regressed the SELECTED layout** and failed the
lethal/HARD-(0,0) gate:
- **`crystal_rotated` gains an unrecoverable HARD** — `CRITICAL_ATTACH_FAR` (load cap Cl1 stranded far
  from Y1); under canonical order the force-directed seed strands it and **no lever combo clears it**
  (all 5 candidates score `(0,1,7,0)`). This is a **placement-seed** fragility, not a selector one.
- **`four_sided` / `mcu` / `signal_bus` break ratchets** (four_sided overlay 0→2, decap_glyph 0→4):
  under canonical order the selector **stops picking `comb_planner`** that had driven them to zero.
  This is a **selector** fragility — a cleaner candidate exists but isn't chosen.

**The lesson (a correction to E1d's framing): byte-stability ≠ selected-layout quality.** Canonicalizing
the input picks ONE order and exposes the engine's placement/selection fragility to order. So
canonicalize-at-entry is **necessary but not sufficient**, and it lands **with** Phase 3, not before
it, via two coupled fixes the registry is the right home for:
1. **An absolute lethal/HARD/visual-short FLOOR in the candidate gate** — reject a candidate that
   carries a HARD (or breaks a visual-short ratchet) when a cleaner candidate exists. Today the gate
   is relative (lex-best among candidates); an absolute floor fixes four_sided/mcu/signal_bus and is
   exactly the kind of acceptance the registry's `guard_policy` should encode. (Watch the E2×E5
   constraint: a floor on **lethal/HARD/visual-short** is correctness, NOT a soft-tier strengthening —
   that's allowed and wanted.)
2. **A canonical-order-robust placement seed** for `crystal_rotated` (decoupler-snap / nearest-consumer
   style, so the load cap isn't stranded under canonical order). May be a separate placement fix, but
   it must land for canonicalize-at-entry to ship.

Use `crystal_rotated` (placement), `four_sided`/`mcu`/`signal_bus` (selector floor) as the gating test
cases. The reward when it lands: the emit becomes a pure function of spec *content*, goldens stop
churning on list order, and the **input-order property gate** (already written, 17/17 stable on the
attempt) flips on permanently — removing the "errors keep coming back" tie-break instability at its
root.

## ⛔ USER DIRECTIVE (2026-06-10) — visible wire defects must reach ZERO, corpus-wide

The user reviewed the `corpus-20260610` renders and flagged that schematics still ship with
**wire-on-body, wire-on-pin, and wire-on-wire** defects (`signal_bus_crossing`, `i2c_bidir_ports`,
`dual_ldo_power_tree`), with the directive: **these should be non-existent — the end goal of this
work is that they never happen.** Scoring the exact rendered artifacts shows TWO distinct mechanism
gaps, neither of which is a detector blind spot:

1. **The lethal gate does not cover the corpus.** `i2c_bidir_ports` ships **2 LETHAL
   `inter_net_wire_crossing`** — measured, known, shipped — because the `_GD_FLOOR` lethal/HARD-(0,0)
   contract only covers the scorecard's fixture subset; corpus fixtures outside it have byte-goldens
   but NO lethal floor. **Phase-3 fix:** the absolute lethal/HARD/visual-short floor in the candidate
   `guard_policy` (slice 3) must be **corpus-wide, not scorecard-subset**. And the floor only *rejects
   candidates* — when NO candidate clears it (likely i2c's case), the fixture becomes a **named,
   xfail→ratchet work item** for an emitter/placement fix; silent acceptance of a lethal-carrying
   "best available" is the bug, not a fallback.
2. **The defect family the user is pointing at is mostly tier-tolerated by design.** What reads as
   wire-on-pin/wire-on-body in those renders is largely `wire_over_pin_text` / `label_over_pin_text`
   (SOFT, e.g. dual_ldo's 7.16 mm² `VDD_3V3`-on-pin collisions ×2, signal_bus ×6 pin-text rakes) plus
   `same_net_power_symbol_overlap` / text-graze (COSMETIC, e.g. signal_bus's stacked GND glyphs that
   read as a spurious component). These tiers are report-only — the selector tolerates them
   *forever*. **End-state goal: drive this family to zero corpus-wide** via placement/routing fixes
   (pin-text-aware escape channels, label de-crowd, glyph de-overlap — EXP-G showed the routable
   cases; the rest are placement-bound, which is lane-arbiter/seed territory), and **ratchet each
   fixture to zero as it is fixed** so it can never come back.

⚠ Reconcile with E2×E5 (no selector strengthening): this family is **legibility-correctness** —
defects that *read as electrical shorts or phantom components* — so a floor/ratchet on it is on the
allowed side of the line, like lethal/HARD. But it is still a SELECTION change: it does NOT enter
during slices 1–2 (selection-preserving); it lands from slice 3 onward as deliberate, reviewed,
per-fixture ratchets. Where a fix needs new *placement* behavior rather than a different pick, that
is emitter work the registry merely gates — schedule it as named follow-on items, don't bend
`guard_policy` to pretend a pick exists.

**Diagnostics ship with every render set from now on** (user directive, same review):
`verification/corpus_render.py` (committed with this doc revision) renders the corpus AND writes
`<fixture>.diag.json` (combo + lex + every violation with tier/kind/location/area) plus a `DIAG.md`
summary table next to the PNGs — so the next review pairs each image with what the pipeline knew
about it, and a visible defect is immediately classifiable as blind-spot vs tolerated vs ungated.
Use it instead of ad-hoc render scripts:
`python -m kicad_mcp.authoring.sch_gd.verification.corpus_render [label]` (label defaults to a
timestamp per the CLAUDE.md date-stamp rule). Baseline run: `renders/streamline/corpus-20260610-diag`
— 17/17 rendered+scored; only i2c carries lethal; soft counts run 4–16 per fixture.

## The design

### A. The lever registry (rewrite `selection.py`)
Each lever is data: `{trigger, apply, improvement_metric, guard_policy}`.
- `trigger(circuit, parts) -> bool` — the strict motif/condition detector (reuse `detectors.py`).
- `apply(combo) -> combo` — sets the lever flag(s) for `_build`.
- `improvement_metric` — a **named metric + direction** (e.g. `overlay_short ↓`, `visual_short ↓`,
  `dropped_ports ↓`, `caption_overlaps ↓`); this is how orient's and comb's bespoke "reduction"
  acceptance becomes data instead of control flow.
- `guard_policy` — the no-regression contract, single-sourced through `_override_holds` extended to
  read the metric + direction. (Per streamline-kickoff "what NOT to do": do **not** fold comb's
  iterative improvement into `_override_holds` as a lethal-clear *exemption* — express it as a
  bounded metric so it can't hand `coupled_mirror` a free pass on the diff_pair tangle.)

The selector then: evaluates all triggers, builds the **curated candidate combos**, scores each on the
**single lex vector** (Phase-4 unified), and picks the **global best** — **order-independent**. No
"accept if it beats the previous stage."

### B. Grouped placement passes are first-class (touch `_run_once` in `glue.py`)
The cascade can only nudge per-lever. The lane arbiter must own a **part-set** (`lane_owned`, a new
owner-set alongside `coupled_decaps` / `bypass_owned` / `comb_caps`) placed as a coherent unit up
front, that downstream passes (de-collision, block-pack) respect. Add `lane_owned` to the `_run_once`
owner-set accumulators and its exclusion sites. Optionally convert `_run_once`'s straight-line body to
the **declared, named pass list** the decomposition map §2 specifies (`PASSES = [...]`) — this makes
the lane-arbiter pass a clean insertion rather than another inline `if` block, and makes the
order-couplings explicit data (the map flags 5 load-bearing ones: pin_anchor→block_pack→coupled_mirror,
all-placement→ref_bboxes, center→templates, the power_glyph→hygiene→repair→flags chain, owner-set
exclusion). The pass-list conversion is byte-golden-gated (it changes no output).

### C. Land the lane arbiter ON this model — the proof case (gates #6/#7 of the authoring loop)
Per `sch_gd_lane_arbiter_handoff_2026-06-09.md`: detect a multi-group single-edge IC; assign each
group (input caps / output caps / FB divider / status-or-gate-drive branch) a contiguous **band**
along the pin column so no net spans the IC body; place each group as a coherent sub-layout AND
co-relocate any shared downstream chain (the mosfet load with Q1); run as a **single late actor before
routing**, with everything it placed in `lane_owned`; gate via the shared `_override_holds` + a STRICT
trigger. If the registry expresses this cleanly, it is the right model. Reusable pieces already in the
tree: `detectors._has_fb_divider`, the reverted-clean `_detect_gate_drive_motif` design, the column
math in `_fanout_indicator_motif`, the owner-set exclusion pattern.

> **SLICE 5 LANDED ✅ (2026-06-12, regulator half) —** `layer2_templates/lane_arbiter.py`:
> `detect_multi_group_ic` (strict: ≥2 pin-anchored groups, ≥1 UNOWNED chain — divider or gate-drive —
> which is what excludes bq's stat_fanout/bypass-owned groups; fires on exactly the handoff's two
> fixtures, locked by `tests/test_sch_gd_lane_arbiter.py`), the recreated `_detect_gate_drive_motif`
> + full load-chain BFS, a NEW series-indicator detector (`_detect_indicator_motif` false-matches
> Rfb2+D1 through the GND rail — kept out of the arbiter), and the band walk: groups in pin order
> down the column on the PIN side, cap banks as comb-pitch outboard rows, chains at annotation-aware
> pitch with chain-end glyph allowance, caption hints (bank captions below the row wire; chain
> captions outboard-lateral, split laterally on 90/270 parts). Registry lever rank 10
> (improvement = (lethal,HARD,family,soft) strictly ↓; (C) divergence shape 3). **Measured:
> regulator (0,0,9,12)+wtb1/wob1 → (0,0,11,5)+family-0, HARD 0, render-eyeballed clean** (the
> 2-soft rise = C3/C4 attach_far — the through-body fix moves the VOUT bank down-column; named
> frontier). **mosfet still self-gates** (v4: 2 lethal — Q1 body crossing + an inter-net cross;
> the gate-drive needs subsystem-box-aware lane depth) — selection unchanged there, carrier kept.
> Iteration log: v1 body-pitch HARD×5 (band-boundary spills) → v2 annotation pitch → v3 hint
> whack-a-mole → v4 comb cap-pitch + outboard-lateral captions = clean.

## Verification ladder (the gates — helpers already exist in `verification/invariants.py`)

| gate | tool | bar |
|---|---|---|
| netlist-equivalence | `verification.netlist` | **required** — partition unchanged on every fixture (the lane arbiter re-LAYS-OUT, never re-WIRES) |
| (C) differential cascade-vs-registry | `invariants.differential_run` | registry **lex-equal-or-better** on every fixture; the ONLY strict wins allowed are the lane arbiter's two |
| (D) order-independence | `invariants.order_independence` | shuffling lever-eval order yields **identical selection** — FAILS on today's cascade, PASSES on a correct registry. This is the discriminating test. |
| (B) lex-non-regression | `invariants.lex_non_regression` | any `_GD_FLOOR` re-baseline is lex-equal-or-better, documented |
| byte-golden | `test_golden_harness` | a **diff-review aid**, not a pass/fail (selection changes for the lane arbiter fixtures by design); the slow auto-select selection-golden is the commit gate |
| lane arbiter golds | new fixtures | `regulator` + `mosfet_gate_drive`: author as **xfail first, ratchet** only once the arbiter genuinely produces lethal/HARD/`wtb`/`wob` = 0 |

⚠ Chicken-and-egg: the (C)/(D) gates need the **slow auto-select** path (~20 min full corpus; mcu is
192 s). Run them on a 3–4 fixture subset for the inner loop and full-corpus pre-merge, or pull a slice
of Phase 5 (candidate pruning) forward. Use the emit cache (SR-10) and keep the cascade live behind a
flag for the differential run; **delete the cascade the moment the corpus is proven** (it doubles
selector runtime).

## Suggested slices

1. **Build the registry behind a flag; keep the cascade.** Run **both** on every fixture, assert (C)
   lex-equal-or-better and (D) order-independence on the registry. Target: byte-identical selection on
   all 17 (no lane arbiter yet). This proves the structure is faithful.
   *(STARTED 2026-06-10: `registry.py` + `tests/test_sch_gd_registry.py` — Lever declarations with
   declared `rank` as the ordering datum, generic rank-ordered fold, flag
   `KICAD_MCP_SCH_GD_SELECTOR=registry`, shared `_build_candidate` extracted to selection.py module
   level so the two paths can't diverge on scoring. DESIGN ANSWER to the guard-baseline question: every
   lever predicate reads only `(current chosen, ctx constants)` — the cascade's per-stage state is
   exactly that pair, so a fold where each candidate is judged against the then-current chosen
   reproduces the cascade verbatim while rank lives in data. The comb's mid-stage `cur_*` rebasing
   falls out for free. (C) is asserted as combo IDENTITY, stronger than lex-≤.)*
2. **Express orient + comb as registry data** (metric + direction); confirm still byte-identical.
3. **Add the absolute lethal/HARD/visual-short floor to the candidate `guard_policy`** + the
   canonical-robust placement seed, then **land canonicalize-at-entry** (see its section). Gate: the
   input-order property test flips on (17/17 stable) AND scorecard lethal/HARD stays (0,0) — i.e.
   crystal_rotated/four_sided/mcu/signal_bus all clean under canonical order. This is a deliberate,
   reviewed golden re-baseline (the emit becomes canonical-order); netlist partition unchanged.
   *(PARTIAL 2026-06-10 — live canonical-order repro CORRECTS this section's account in two places.
   (1) four_sided is a TIERING bug, not a missing floor per se: the family-CLEAN `decap_anchor`
   candidate is rejected by the cheap gate for a SOFT regression (pin-text 10→13) while the kept
   default draws 5 overlay SHORTS. (2) mcu has NO clean candidate under canonical order — the comb
   pass itself emits dirty geometry (wtb/wob 0→2/2 on four_sided's comb too; mcu comb+pin_anchor
   gains a lethal) — that is PASS order-sensitivity, not selector fragility; best canonical mcu =
   `decap_anchor` with a residual ov=1. SHIPPED: the absolute-floor RESCUE in
   `select_lever_combo_registry` (re-fold from family-cleaner base candidates + the orient seed when
   the pick is family-dirty; strictly-cleaner-only, ties keep the incumbent) — fixes signal_bus
   (clean `{orient,pin_anchor,coupled_mirror}` closure recovered) and four_sided (`decap_anchor`
   family 5→0) under canonical order. SHIPPED: `spec_canon.canonicalize_spec_order` (not yet wired)
   + input-order property gates (fast canonicalizer units green; emit-level xfail-until-wired).
   SHIPPED: attach-aware `legibility_refine` gate — refine's `_score` was BLIND to the
   CRITICAL_ATTACH_FAR HARD its clearance nudges create (canonical crystal_rotated: Cl1 9→16 mm off
   Y1, unrecoverable); now derives critical_attachments from the live pool per score;
   current-order corpus byte-identical (18/18). ⚠ A blanket osc-cap refine exclusion was tried and
   REGRESSED BOTH orders — refine's osc-cap nudges are load-bearing; don't retry it.
   REMAINING for canonicalize-at-entry to land: canonical crystal_rotated still scores (0,5,7,5) —
   the canonical seed CROWDS U1/Cl1 (4 label_over_annotation HARDs + marginal 12.7 mm attach;
   refine was masking the crowding by stranding Cl1) → the canonical-robust SEED work is real;
   mcu needs comb canonical-robustness or a documented ov=1 carrier; then wire the canonicalizer
   into `run_on_spec`, flip the property gate, re-baseline goldens + scorecard soft slots.
   ⭐ SLICE 3 LANDED 2026-06-11 (`2ce1e54` + the `7ce7a04` snapshot): canonicalize-at-entry is wired
   in `_run_once`; the REGISTRY is the default selector (cascade behind
   KICAD_MCP_SCH_GD_SELECTOR=cascade until slice 6); the input-order emit property is a HARD gate.
   The decisive bisect: parts order and net-LIST order are inert — NODE-order-within-net alone
   re-topologizes the placement spring chains, so the canonical order is SEMANTIC (hub-first by
   degree + ref-prefix kind tier), not alphabetical. Companion fixes the landing surfaced: ground
   nets never decap-hop (column contention was net-order-dependent); a reroute corner exactly ON a
   foreign pin tip was exempted by `_near_pin`'s endpoint rule → electrical merge (netlist gate
   caught it; fixed in `_polyline_clean`); a 9th registry lever `decap_power_hop` (glyph-only
   trigger) replaced the comb-side-effect serendipity (mcu glyph ceiling LOCKED at 0; four_sided is
   a NAMED carrier at 4 — restore path = comb canonical-robustness). Full gate train green
   2026-06-11: scorecard 95, registry 24, netlist+determinism 64, floor+input-order 40+1 named
   xfail, scaffold 222 (helper timeout 600→2400 s measured — selector cost is the Phase-5 item).
   Render pass `renders/streamline/corpus-20260611-canonical-landing` + DIAG: HARD 0 corpus-wide,
   no wire-through/on-body or overlay anywhere; the soft pin-text family is the remaining frontier.
   (The original seed-direction sizing below is kept for the record — it was WRONG about the axis:)
   SEED DESIGN DIRECTION (sized 2026-06-10): the input-order dependence enters `solve_layout` via
   the INITIAL PlaceNode positions and the projection iteration order — both follow part-list
   order. Alphabetical canonical order (Cl1 first, U1 fourth) inverts the hand-authored
   convention (IC first) the layouts were tuned on, relocating the whole arrangement. The robust
   fix is a SEMANTIC SEED ORDER derived from the circuit — anchors (multi-pin ICs by pin count
   desc), then crystals/motif parts, then attached passives nearest-consumer — applied to seed
   positions + projection iteration inside the placement pass. That kills input-order sensitivity
   at the root (any input order → same semantic order) AND reproduces today's layouts (hand specs
   already list IC-first), so the golden churn at landing should be near-zero. It is a multi-site
   change inside `solve_layout`/`_seed_by_block`/node-dict construction — budget a focused session
   with the byte-golden as the inner-loop gate.)*
4. **Add `lane_owned` + the pass-list seam in `_run_once`** (byte-golden-gated, no output change).
   *(DONE 2026-06-10: `lane_owned` accumulator + RunResult field + both exclusion sites (cap
   de-collision filter, legibility-refine `exclude_refs`); fast byte-golden 18/18 green. The full
   pass-list conversion remains optional/undone.)*
5. **Implement the lane arbiter as a registry lever + coordinated pass**; land `regulator` +
   `mosfet_gate_drive` golds (xfail→ratchet). The other intended selection change.
6. **Delete the cascade**, make the registry the only path. Final: (D) green corpus-wide, golds
   ratcheted, netlist-equivalence + scorecard green, input-order property gate green.

## What NOT to do

- **Don't strengthen the selector** (portfolio, input-order search, deeper grids) — blocked on the
  objective fix (E2×E5). Selection-preserving only.
- **Don't add the lane arbiter as a 9th cascade stage** — that deepens the wall. It's a coordinated
  pass selected by the registry.
- **Don't fold comb's iterative improvement into `_override_holds` as a lethal-clear exemption** —
  express it as a bounded metric (risk: it ships the diff_pair tangle).
- **Don't break order-independence** — if (D) fails, the registry still has hidden sequential state.
- **Don't re-baseline a golden to make a diff "pass"** — (C)/(D)/netlist are the gates; the golden is
  a diff viewer on behavior-changing phases.

## Definition of done

1. `selection.py` is a declarative lever registry; the 8-stage cascade is deleted.
2. (D) order-independence green across the corpus; (C) differential shows lex-equal-or-better with the
   only strict wins being the lane arbiter's two fixtures; netlist-equivalence + scorecard green.
3. The lane arbiter is a registry-driven coordinated pass owning `lane_owned`; `regulator` +
   `mosfet_gate_drive` golds produced and ratcheted (lethal/HARD/`wtb`/`wob` = 0).
4. Selection is otherwise byte-identical to the cascade (proven, documented) — **no taste change**.
5. Hooks left for Phase 5 (pruning/incrementality) and the objective fix (the registry's metric layer
   is where a VLM-distilled soft-tier scorer plugs in).
6. **(User directive 2026-06-10)** The absolute lethal/HARD floor is **corpus-wide** (i2c_bidir_ports'
   2 lethal crossings are either fixed or a named xfail→ratchet item — never silently shipped), the
   wire/label-on-pin-text + power-glyph-overlap family has per-fixture zero-ratchets started, and
   every render set ships with `corpus_render.py` diagnostics (`.diag.json` + `DIAG.md`).

## Env & pointers

- venv `SilkRoute/kicad_mcp/.venv`; `PYTHONPATH=<worktree>/kicad_mcp`. Corpus specs under
  `kicad_mcp/tests/datasets/hand_authored_references/*/spec.json`.
- The cascade to replace: `selection.py`. Scoring: `scoring.py` (`_serialized_lex` — now the canonical
  lethal). Detectors: `layer3_judgment/detectors.py`. Pass body: `_run_once` in `glue.py` (decomposition
  map §2 has the named pass list + the 5 order-couplings). Gates: `verification/invariants.py`
  ((C)/(D)/(B)/(E)) + the golden/netlist harnesses.
- Slow gates: scorecard ~15 min, scaffold ~50 min. The Phase-0 fast harness (+ emit cache) is the
  iteration loop; run the slow ones only to confirm.

**Next session starts at slice 1.** The hard part is not the registry mechanics — it's keeping
selection byte-identical while making it order-independent, then proving the lane arbiter is the *only*
thing that changes.

> **UPSTREAM FALLOUT (2026-06-12, bisected):** main's t5a bay-slot `pcb_writer` merge (PR SR-53,
> `fe540e8`) broke `four_sided_chip`'s geometry↔artifact faithfulness (35/35 at `15944e8` → 37/36
> after the `34bf6cb` sync; a 0.24 mm IO1 fragment + off-grid splits the serializer normalizes
> away). Shipped artifact unaffected (byte-golden + floor green). Named strict-xfail in
> `test_emitted_segments_faithful_to_artifact`; reconciliation = a follow-up work item.

> **SLICE 6 LANDED ✅ (2026-06-12) —** the 8-stage cascade (`_select_lever_combo`, ~256 lines) is
> DELETED from `selection.py`; the registry is THE selector (no `KICAD_MCP_SCH_GD_SELECTOR` escape,
> `registry_enabled()` gone, `_AUTO_LEVER_CACHE` retired — the registry's content-keyed memos are
> the cache). `selection.py` keeps the shared primitives the registry composes (`_build_candidate`,
> `_override_holds`, `_pick_best_lever_run`, the `_AUTO_LEVER_*` grid, `_spec_key`,
> `_auto_select_levers`). The (C) gate pivots from live cascade-differential to the RECORDED
> combo-golden lock (`test_registry_selects_recorded_combo` — a pick change is a reviewed regen,
> never an accident) + `test_no_selector_escape_hatch` locks the deletion; (D) unchanged. Four test
> files pivoted to the registry selector via aliases. Gate: scorecard byte-identity (deleting the
> unused path changes no output) + the registry/pivoted suites.

> **UPSTREAM FALLOUT #2 (2026-06-12, bisected):** `crystal_rotated`'s EMIT-byte golden went stale at
> the FIRST main merge (`15944e8` already mismatches → PR SR-51's rotated-osc product fix moved one
> junction 161.29→165.10; t5a not involved). Scores unchanged (the scorecard gates lex, not bytes —
> only `test_golden_harness` catches emit drift, and it wasn't in the canonical train). Render
> eyeballed clean (lex 0,0,7,3; motif intact); golden refreshed deliberately. **Train lesson: add
> `test_golden_harness` + `test_sch_gd_port_labels` to the canonical gate train** — both caught
> regressions today that the train missed.
