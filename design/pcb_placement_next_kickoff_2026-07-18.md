# PCB component-placement — next-session kickoff (2026-07-18)

**Written after:** the 2026-07-17/18 review + side-hint-gate arc (PR SR-297 merged
opt-in default-OFF after a negative FR verdict). This doc is the ranked work
queue for the placement lane, with the measured evidence that ordered it.

## Where the lane stands

- **Everything shippable is on main.** The epic SR-121 lever arc (tps65263 FR
  13→2 DRC-clean, adp5052 island stitcher, EPAD thermal fields, wide-vip
  guards, pad-short guard, multi-unit placement) is merged; 13 stale merged
  branches were deleted 2026-07-17. Open in scope: SR-157, SR-118, SR-120, SR-103,
  SR-308 (new), epic SR-121 (closeable/re-scope — its live remainder is exactly
  SR-118+SR-120+SR-157).
- **Score-only placement optimization has hit its measured ceiling.** PR
  SR-297's controlled FR A/B is the cleanest evidence yet: a +0.22 intent-score
  lever (side-hint gate) regresses FR unrouted 7→8 (tps546c23) and 8→14
  (tps59124), ×3 interleaved, deterministic. Intent score and routability pull
  in opposite directions on hint-systematic boards. Every next lever must be
  FR-judged, and selection itself must see routability (→ lane A).
- **The remaining hand-vs-auto gap is structural, not tuning** (per
  `design/multirail_placement_frontier_2026-06-27.md` + this session's
  re-measurement): (a) which-IC-edge / arrangement decisions (tps546c23,
  side term permanently N/A on synthetic footprints), (b) coordinated
  multi-part moves the single-part hill-climb can't reach (lmr33630 boot-cap
  span; Metropolis refuted as Goodhart), (c) routability-blind selection
  (lane A), (d) only **3 trustworthy hand golds** (bq25622/tps25810/tps61235).

## Ranked lanes

### A. Routability-aware candidate selection — **SR-308, START HERE**
The direct unlock from SR-297's evidence. Slice 1: lexicographic selection key
(KRT `diagnose_routability` placement_bound count, then intent score) over
{seeds} × {`strip_unreliable_side_hints` on/off} in `place_best_by_*` — reuse
`routability_oracle.select_placement_by_routability`, don't rebuild. Slice 2:
FR-attribute ×3 interleaved (`scripts/fr_residual_count.py`, FANOUT=0) on
tps546c23 + tps59124; acceptance = selector auto-picks the FR-better arm AND
keeps the score win where FR-neutral. Slice 3 (stretch): same key gating
`route_feedback` accepts. Unlocks default-ON for the SR-297 gate.

### B. Hand-gold data investment — **user-in-the-loop, highest value per hour**
`design/hand_authored_pcb_golds_guide_2026-06-21.md` calls growing 3→6-8
trustworthy golds "the single highest-value data investment," and it is still
unmade. Frontier boards, in order: **tps59124, tps546c23, tps65263, adp5052**
(the multi-rail set where the auto-gap concentrates). Flow: hand-place from
the current auto board → `scripts/derive_pcb_gold.py` → frozen
`derived_reference.json`. Feeds honest M1-M7 targets and lever C's
proof-of-value bar. This lane needs George's hands, not agent time — schedule
it as its own session.

### C. Floorplan representation (sequence-pair / B*-tree) — lever C
The named highest-ceiling rewrite (makes "which IC edge" a native legal move;
kills the side-miss class). Its precondition — "defer until A+B plateau" — is
now met (tps59124 stuck at 0.835-era, residual = side structure). Multi-session
research: gate on a tps59124 proof-of-value before generalizing, and judge by
FR from day one (the SR-297 lesson: a representation that packs tighter can
route worse — pair it with lane A's selector).

### D. SR-157 — solar_charger net-aware placement
The placement audit rejects its own layout (4-15 body-overlap pairs; ~60 nets
with 100-300 mm pin spans). Directions per the issue: net-aware clustering
(2-pin nets adjacent at the source), denser-aware partitioning, or
hierarchical-label promotion for genuinely-long nets. Acceptance: audit 0
body-overlaps + trace-solver label-drop goes positive. Schematic-side placer,
so the FR gate doesn't bind — but the audit + ERC completeness gate do.

### E. SR-103 — generic-fallback netlist corruption (severity: electrically fatal)
V5IN↔GND short + dangling pin on tps59124's emitted schematic; same
merge-class on tps65263 + lt3045 (kicad-cli netlister catches what the
in-process detector's coordinate-coincidence model misses). Likely junction
insertion / inter-net clearance in the no-motif fallback wire geometry. Small
scope, high severity — good warm-up slice before A.

### F. Tail (only when the above are dry)
- **SR-118** tps65263 last-2 (direction-swept VOUT1 stub; VOUT3 stacked-microvia
  or In1 steering) — explicitly low-ROI.
- **SR-120** lt7826 pivot — partially unblocked: `tests/lt7826_build.py` now
  exists (the nogold gallery lists it) though the corpus
  `hand_authored_references/lt7826/` dir still doesn't; re-check
  `render_nogold_wiring._load("lt7826")` before re-scoping the FR baseline.

## Validation bars (standing, all measured — do not relitigate)

1. **FR ×3, controlled interleaved, FANOUT=0** for any placement/via lever
   (`fr_residual_count.py`; the scratch `fr_ab_gate.sh` pattern: arms
   alternate per round, worktree per arm). Never separately-run walls; never
   KRT counts as router truth (KRT diagnoses, FR routes).
2. **DRC the routed board separately** — the unconnected count is short- and
   DRC-blind; `try_fanout` games it with non-HDI microvias.
3. **Gold corpus byte-identity** for every default-path change
   (placement suite + genuine-board tests).
4. **Intent-score wins alone prove nothing** (PR SR-297). Pair every score
   claim with the FR delta on the boards the lever touches.

## References
PR SR-297 + `design/side_hint_reliability_gate_2026-07-17.md` (gate + FR A/B) ·
`design/multirail_placement_frontier_2026-06-27.md` (levers A/B/C history) ·
`design/hand_authored_pcb_golds_guide_2026-06-21.md` (gold trust + derive flow) ·
`design/placer_vs_nonswitcher_golds_2026-06-22.md` (2L decap parity) ·
LIMITATIONS.md "intent placement routability" section · issues SR-308 SR-157 SR-103
SR-118 SR-120 · closed ancestors SR-65 SR-64.
