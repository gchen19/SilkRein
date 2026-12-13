# Schematic writer redesign: decision experiments (2026-06-10)

Companion to `sch_writer_architecture_rethink_2026-06-10.md`. Each experiment has a
hypothesis, a method runnable against the fast oracle (`run_on_spec`, seconds/fixture),
and a **decision rule** that picks between architectures — no experiment ships code.
Corpus = the 8 hand-authored references (`tests/datasets/hand_authored_references/`);
hierarchy probes add the 4 `cross_sheet/` specs.

## Run 2026-06-10 — all five DECIDED, see §Results

- **E1 — Cascade vs global lex-best selection.** Does the sequential override cascade
  under-pick vs one global ranking over the same candidate space?
- **E2 — Scoring-surface fidelity.** Do the in-memory pools disagree with the
  serialized score at LETHAL/HARD tier?
- **E3 — Determinism localization.** Is C1/SR-41 drift in placement, routing, or
  serialize-stage element placement? (5 hash-seeds × fresh process; hash positions,
  wires, and full artifact separately.)
- **E4 — Hierarchy = recursion.** Is per-sheet sch_gd ≥ per-sheet legacy on
  lethal/HARD across the `cross_sheet/` specs (same scorer flags both engines)?
- **E5 — Gap-to-gold by defect kind.** Is the SOFT/COSMETIC gap concentrated in few
  kinds (→ placement work) or spread (→ tier/taxonomy rework)?

## Queued — need design work or budget first

- **E6 — Root-sheet-as-layout.** Lay out the root sheet with the sch_gd placer
  (sheet boxes = bodies, hier pins = pins) vs the hardcoded 2D grammar; compare
  collision counts + renders on solar_charger. Needs the virtual-symbol shim from E4's
  decision. *Decides:* retire `_build_root_sch` grammar or keep it.
- **E7 — Lock robustness.** Fuzz round-trips (emit → reload → emit) checking for
  false "human-edited" flags from float drift; prototype IR-identity lock vs SHA256
  position hash. *Decides:* S4 lock redesign priority.
- **E8 — Scale gate.** solar_charger (115 parts) through partition + per-sheet sch_gd
  with wall-clock/memory budget; selector cost curve vs part count. *Decides:* whether
  selection needs incremental rescoring before the default flip (streamline Phase 5).

## Settled by prior work — do not re-run

- **VLM as in-loop objective** — Goodhart-able; objective must precede search. VLM is
  discovery-only (`sch_gd_experiments_report_2026-06-09.md`).
- **Full-redraft of layout per defect** — refuted; targeted levers + gates win (ibid.).
- **Detour-span as legibility proxy** — anti-correlated on signal_bus; never gate on it.
- **Lever-composition for multi-group ICs** — 4/4 attempts regressed; needs the lane
  arbiter as ONE coordinated pass (`sch_gd_lane_arbiter_handoff_2026-06-09.md`).

## Results (2026-06-10 session)

Probes: `kicad_mcp/scratch/exp_rethink_{e125,e3_worker,e3,e4,analyze}_20260610.*`
(gitignored); raw JSON in `kicad_mcp/scratch/exp_rethink_results_20260610/`.

### E1 — DECIDED: replace the cascade with global selection

Sweep: 23 combos/fixture (`_DEFAULT_LEVER_CANDIDATES` ∪ singletons ∪ lazy-override
combos), ranked by the selector's own ordering (serialized lex, then honest area),
vs the production cascade pick:

| fixture | cascade pick → lex | global best → lex | verdict |
|---|---|---|---|
| bq25622 | stat_fanout (0,0,10,13) | same | == |
| crystal_load / crystal_rotated | default | same | == |
| dual_ldo | align+cap_caption_decrowd (0,0,6,7) a=52.3 | align_decaps (0,0,6,7) a=51.0 | ~ (area) |
| **four_sided** | comb+port_labels **(0,0,12,1)** | align+decap_anchor **(0,0,7,5)** | **−5 SOFT left on table** |
| **mcu** | comb+pin_anchor+port_labels **(0,0,15,2)** | orient+coupled_mirror+pin_anchor **(0,0,10,3)** | **−5 SOFT left on table** |
| opamp | orient+port_labels (0,0,5,4) | align_decaps (0,0,5,2) | ~ (−2 cosmetic, −area) |
| signal_bus | orient+mirror+pin_anchor (0,0,6,3) a=36.9 | coupled_mirror (0,0,6,3) a=34.9 | ~ (area) |

Decision rule met (≥2 fixtures, lex-material): **the cascade's sequential acceptance
is leaving 5 SOFT defects per fixture on mcu and four_sided under its own metric.**
The phase0 registry should *enumerate and score the candidate set globally* (one
ranking pass), not encode acceptance order. Note the objective must be made explicit
in the registry: today's pick is path-dependent — neither pure lex-min nor pure
area-min (four_sided's lex-best costs +12 area; orient-only is −60% area at +2 SOFT).

### E2 — DECIDED: gates on the serialized surface only

Default run, three surfaces: light pool == honest pool on 8/8, but **both miss
serialized LETHALs on 3/8 fixtures** (dual_ldo 1, mcu 1, opamp 3 — wire-rake/crossing
kinds that only exist in the emitted artifact). Zero disagreements in the other
direction. **No LETHAL/HARD gate may consult the pool**; pool stays as the area
objective + optional SOFT prefilter. (Confirms and quantifies the selector's
existing comment; now it's a measured corpus-wide rule.)

### E3 — DECIDED: don't rewrite the placer; fix tie-breaks + serialize-stage order

5 seeds × fresh process. `_run_once`: 6/8 byte-stable; crystal_load + opamp drift.
Production path (selector): mcu + opamp drift; crystal_load stable. The localization
is the finding: **part positions were byte-stable in every drifting case** (`pos_sha`
1 variant everywhere). Drift lives in (a) wire geometry (opamp: 2 wire variants) and
(b) serialize-adjacent element placement — labels/annotations/power glyphs (mcu-prod:
5 artifact variants with identical positions AND wires). So C1/SR-41 needs only:
canonical router tie-break keys + ordered iteration in serialize/label/annotation
passes. No placement-solver work required. These are also the *cheap* fixes —
do them before the default-flip gate, not after.

### E5 — DECIDED: keep the lex tiers; the frontier is label placement, not scoring

Corpus-wide by-kind gap (ours − gold, production picks): +18 `sub_threshold_graze`
(COSMETIC), +6 `inter_net_label_overlap`, +5 `label_over_pin_text` (SOFT),
+4 `same_net_power_symbol_overlap`. The entire gap is **4 text/label-proximity
kinds**; we *beat* gold on `critical_attach_far` (−4 HARD) and `wire_over_pin_text`
(−3). Re-weighting tiers cannot change any ranking — confirms the legibility
frontier is joint label/annotation/glyph placement (the lane-arbiter-shaped work),
exactly where the streamline experiments left it.

### E4 — DECIDED: hierarchy = recursion is viable

Per-sheet lex `(lethal, hard, soft, cosmetic)`, same scorer flags both engines
(`detect_net_merge + wire_over_pin_stub + wire_body_lethal`):

| spec / sheet | legacy | sch_gd |
|---|---|---|
| cross_sheet_with_local_routing a/b | (0,**2**,3,2) / (0,**2**,2,1) | (0,0,2,5) / (0,0,2,5) |
| mixed_local_and_global a/b | (**2**,0,5,2) / (**1**,0,4,1) | (0,0,3,3) / (0,0,3,3) |
| multi_sheet_power_rail aa/bb/cc | (0,0,4,2) / (0,0,2,0) ×2 | (0,0,2,1) ×3 |
| two_sheet_signal_clean a/b | (**2**,0,5,2) / (**1**,0,4,1) | (0,0,3,2) / (0,0,3,2) |

sch_gd ≤ legacy on lethal/HARD on **9/9 sheets**. The legacy LETHALs are genuine
`inter_net_wire_crossing` (different-net wires crossing — verified by kind, not a
cross-sheet-label scoring artifact); legacy predates that kind's promotion and nothing
gates it there — disease D1 in one row. **Decision:** build the sheet→virtual-symbol
abstraction; route multi-sheet specs through partition + per-sheet sch_gd. Caveats:
toy-sized sheets (1–3 parts); cross-sheet hier/global-label emission is still
legacy-only plumbing; solar-scale deferred to E8.

## Recommendations (ordered, from the measured results)

1. **Selection algorithm — change it.** Global enumerate-and-rank over the lever
   registry, explicit objective (lex, then area), serialized-surface scored. The
   cascade demonstrably under-picks (E1: −5 SOFT × 2 fixtures) and is the
   order-dependence bug generator (lane-arbiter wall). This sharpens the in-flight
   phase0 registry work: registry as *candidate enumerator*, not *acceptance chain*.
2. **Scoring surface — demote the pools.** All correctness gates on the serialized
   artifact (E2: pools miss 1–3 LETHALs on 3/8 fixtures). Pool = area objective only.
3. **Scoring weights — keep.** No tier/weight rework (E5); spend the effort on joint
   label/annotation/glyph placement instead.
4. **Determinism — targeted fixes only.** Router tie-break keys + ordered
   serialize-stage iteration close C1/SR-41 (E3: placer already byte-stable). This is
   the cheapest item on the default-flip critical path — do it first.
5. **Hierarchy — recursion architecture** (E4): partition → per-sheet sch_gd →
   virtual-symbol abstraction for parents; root sheet via the same engine (E6 next).

Caveats: 8 toy fixtures + 4 cross-sheet toys, one session, n=5 seeds for E3; SOFT
tier is report-only in today's gates, so E1's deltas don't trip any ratchet — they
measure headroom, not regressions.
