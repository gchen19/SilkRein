# Phase 17 — datasheet-fidelity experiments (2026-06-09)

**Status: in progress.** Branch `phase17-datasheet-fidelity-exps` off `main`
(`675d2a5`). Baseline script
`kicad_mcp/scratch/exp_baseline_datasheet_fidelity_20260609.py`; renders in
`kicad_mcp/renders/phase17/datasheet-fidelity-baseline-20260609/`. Gold figures:
`design/datasheet_layout_snips_2026-06-08/`.

## 1. Baseline (main @ 675d2a5, capstone-test invocations)

All three genuine parts build DRC-error-clean and ROUTE with the strategic
copper as ground truth (Freerouting jdk25 fills the remainder):

| | BQ25622 (4L golden) | TPS61235 (4L) | TPS25810 (2L) |
|---|---|---|---|
| unrouted DRC errors | 0 | 0 | 0 |
| routed: DRC errors | 0 | 0 | **4 clearance** ⚠new |
| routed: TRUE unconnected (top-level key, see §1a) | **17** | **12** | **4** |
| hot-loop L (nH) | 19.4 | 15.1 | 12.1 |
| companions within datasheet budget | 0/10 (2/10 incl. floor) | 0/6 (3/6) | 1/5 (2/5) |
| strategic copper | field 3, ret 14, sw 1 | field 0 (pkg), ret 4, sw 2 | field 32, ret 3 |

⚠ The TPS25810 post-route 4×clearance is a new observation (the merged E8 suite
only DRCs the *unrouted* TPS25810 — the route capstones cover BQ + TPS61235).

### 1a. ⛔ Route-verification correction (found via the EXP-C A/B, affects the
merged capstones)

Two stacked problems, separated by a controlled A/B
(`scratch/expC_ab_route_20260609.py`):

1. **The capstone unconnected assertion is VACUOUS.** kicad-cli's DRC report
   puts unconnected items under a separate **top-level `unconnected_items`
   key**; `violations[type=="unconnected_items"]` — what
   `test_fidelity_board_wires_up`, the E7/E8 capstones, AND this morning's
   baseline script check — is always empty. (The session-9 memory lesson
   "verify via kicad-cli unconnected_items" was about pcbnew; the tests as
   written still read the wrong key.) Every "routes 0 unconnected" claim above
   the table header in earlier drafts of this doc was corrected accordingly.
2. **Freerouting 2.2.4 stalls today on the UNMODIFIED HEAD board** — pass #2
   "board state has not changed… stopping", leaving 11-17 unrouted (BQ:
   8×GND + one per power net + I2C). Baseline 17 / EXP-B 18 / EXP-B+C 18
   unconnected — i.e. the pour experiments did **not** cause it; the stall
   reproduces on untouched main. Sessions 9/10 reported genuine 0/0 with the
   same jar (2.2.4/jdk25), so the stall is stochastic or environmental.

**Action items:** fix the capstone assertions to read the top-level key (they
will then FAIL until the stall is understood), then re-validate the wire-up
claims. Until that lands, "the router fulfils the remainder" is supported by
the session-9/10 evidence but NOT independently reproduced by this session.

**Phase-A progress (same day, commit `2a37022`):** all five vacuous assertion
sites fixed (top-level key + diagnostic message); `autoroute()` now pads plain
DSN `(clearance N)` rules by `clearance_margin_um=5` (typed `smd_smd`
pin-escape clearances untouched; 0 = byte-identical) — unit-tested. Re-route
validation (`scratch/exp_stall_diag_20260609.py`): **TPS25810 now routes to a
GENUINE 0 unconnected / 0 errors** (the 4 clearance errors are gone — the
margin works). **BQ leaves 10 unconnected on BOTH repeat runs** — reproducible
and BQ-specific (the 2-layer board routing clean rules out the jar/JRE env).

**BQ stall ROOT CAUSE (DSN bisect, `scratch/stall_diag_20260609/`):** every
refused connection terminates at a U1 pad; Freerouting decides them unroutable
in pass #1 (1.1 s) and early-stops. Three stacked causes, isolated by
controlled strips of the exported DSN (all variants 0 DRC errors):

| variant | true unconnected |
|---|---|
| as-exported (planes + keep-outs) | **10** |
| width→0.2 / clearance→0.1 everywhere | 10 (identical route score — rules are NOT the blocker) |
| keep-out zone removed from the board | 8 |
| all `(plane …)` stripped from DSN | 10 |
| planes AND keep-outs stripped | **4** |

1. **The switcher keep-out exports to ALL FOUR copper layers** in the DSN
   (the KiCad zone is F.Cu-only) and its 6 mm circle **covers U1** → ~6
   attachments blocked. Compounds G7: the fix is shrink/reshape + keep it off
   the IC's pad ring (and audit the exporter's all-layer expansion).
2. Plane/keep-out interaction accounts for the remainder of the delta.
3. **Irreducible 4 (GND/BAT/PMID/VBUS, middle-of-row pins):** a 0.4 mm-pitch
   WQFN middle pin simply cannot be track-attached under a 0.155 mm clearance
   — the corridor between neighbouring pads is 0.2 mm, and even relaxing to
   0.1 mm doesn't fit `width + 2·clearance`. The datasheet attaches these
   pads with POURS. Freerouting will never create this attach; a pre-stamped
   `(type fix)` **escape stub straight out the pad end** (track no wider than
   the pad, so KiCad-clearance-legal) would — i.e. **generalising
   `generate_hot_loop_escape_wiring` into a per-pin escape-stub generator for
   fine-pitch ICs is REQUIRED for full wire-up**, not a nice-to-have. This
   also re-frames the session-9/10 "0 unconnected" reports: with the
   assertion vacuous, the BQ full-route claim cannot be considered verified
   in CI at any point; TPS25810 is the only part with a genuine
   end-to-end-verified route today.

Also observed once: Freerouting 2.2.4 `ConcurrentModificationException`
crash (upstream bug, `scratch/stall_diag_20260609/relax_noko/fr.log`).

**Phase-A remainder shipped (same day, commit `e12f081`):**
- **`generate_pin_escape_stubs`** — `(type fix)` stub out every netted F.Cu
  pad of the recipe IC along the pad's long axis, ≤ pad width (neighbour
  corridor unchanged ⇒ KiCad-legal at standard 6/6 mil), end past neighbour
  pad ends + clearance, DRC-oracle shrink-filtered. 11/11 survive on the
  genuine BQ; stamped board DRC-error-clean. Stamp BEFORE the route (the
  known `stamp_fixed`-after-`import_ses` no-op trap reconfirmed: post-route
  stamping silently dropped every fixed via).
- **Keep-out reshape (G7)** — `switcher_keepout_geometry` centres on the
  placed inductors and clips past the aggressor IC's courtyard
  (`exclude_rect`); the BQ zone went from a 6×6 mm circle ON U1 to an 11-gon
  hugging L1 below the IC. The old loop-centroid unit test was asserting the
  bug and was adapted.
- **EXP-C islands → `bq25622_golden_islands` (opt-in)** — island fill
  fragments register as `unconnected_items` the router cannot bridge; they
  cannot live in the wire-up capstone recipe.
- **Capstone (honest counts):** 19 → 7 → **11 true unconnected, 0 DRC
  errors** across the iterations. The remaining 11 are an UPSTREAM
  Freerouting 2.2.4 instant-refusal: pass #1 completes in ~1.2 s, the score
  never changes, and the refused set now includes trivial open-space
  stub-end→cap runs — independent of rules, planes, keep-outs, and stubs.
  TPS25810 (2-layer) routes a genuine 0/0 with the same jar, so the trigger
  is board-complexity-related. **Next probe: an older/newer Freerouting jar
  on the identical DSN** (blocked this session on permission to download and
  run an external binary — user decision).
- Gates: 94 passed across the 7 affected test files.

**Trace-width finding (user-reported) + jar-version A/B (same evening):**
- Measured per-net segment widths on the routed boards: **Freerouting honours
  the DSN class widths it is given** (VPULL 0.3, SW 0.4, VBUS 0.5 — exactly
  their classes). The "wrong widths" were OUR class derivation: **no net in
  the spec declares `current_a`**, so PMID (the hot-loop net!), SYS, and REGN
  fell through to `kicad_default` 0.2 mm (7.9 mil). Fixed at the recipe level:
  `wide_nets` += PMID/SYS @ 0.5 mm (19.7 mil) in both golden recipes → DSN now
  shows `Wide_PMID`/`Wide_SYS` 500 classes. The principled path stays the
  technology-profile + `current_a` ampacity derivation (§ strategy doc 4.5).
- **Jar A/B on the identical capstone DSN** (user-fetched 1.9.0 + 2.1.0,
  jdk25): 2.2.4 → 11 true unconnected, 2.1.0 → 8, **1.9.0 → 7** (and the old
  jars route things 2.2.4 refused, e.g. REGN stub→cap, GND→pin 15). So 2.2.4
  is measurably worse, BUT a shared ~7-connection core refuses across ALL
  THREE versions — including open-space cap-to-cap runs — so the core is
  semantic, not a version bug: (a) DSN `(plane)` polygons (the SW F.Cu island)
  are solid obstacles to foreign nets for every router generation, even though
  KiCad's actual fill voids around foreign items; (b) injected fixed wiring
  fragments don't round-trip through SES import in a bare backend run (they
  must be stamped into the board pre-export — trap reconfirmed twice today).
- **Exemption experiment (RAN, refined the conclusion):** stripping SW+GND
  from the DSN net list made things slightly WORSE (2.2.4: 11→12; 1.9.0:
  7→9) — because today's ground truth does NOT fully close those nets on the
  KiCad side: pin-15's GND stub ends mid-air with no terminal via, the
  backside boot cap's SW pad has no via down (datasheet §11 pt 6 explicitly
  wants "vias to connect to the BTST and SW node"), and the clustered SW
  F.Cu island refills as two fill fragments not bridged on F.Cu. **Refined
  principle (the unifying lesson of every run tonight): routers — all three
  generations — reliably connect PADS; they do not finish mid-air fixed
  fragments or bridge zones. Every deterministic element must terminate at a
  pad or a via.** Work list that follows (deterministic, DRC-filterable):
  (a) terminal vias at stub ends on plane-connected nets, (b) backside-pad
  vias for `side=opposite` companions, (c) island-fragment bridge vias,
  (d) hot-loop runs emitted contiguous pad-to-pad (the DRC-truncated prefix
  ends mid-air — exactly the unconnectable-fragment class). THEN net
  exemption becomes valid (and `RouterSettings.ignore_net_classes` — found
  in the 2.2.4 jar — is the clean mechanism, our classes already isolate
  SW/GND).
- **12-variant router matrix (`scratch/exp_fr_matrix_20260609.py`, results
  `scratch/stall_diag_20260609/fr_matrix/matrix_results.json`, distilled into
  the agent skill `.claude/skills/freerouting/SKILL.md`):** every 2.2.4
  CLI/json tuning knob is DEAD (`-inc`, `router.via_costs` 5 vs 500,
  `automatic_neckdown`, `-oit`, extra passes — byte-identical routes); jar
  1.9.0 routes 7 unconnected / 54 segments vs 2.2.4's 11 / 23 on the
  identical DSN. Guidance copper measured NO: waypoint traces ignored,
  waypoint/terminal vias dropped from the SES; ⭐ `(type protect)` copper
  round-trips through the SES while `(type fix)` is dropped (pre-stamp it).
- **Architectural conclusion (the real remainder-shrinker):** nets whose
  connectivity IS the pour ground truth (SW, and with EXP-C: PMID/SYS/VBUS/
  BAT) plus plane-connected GND should be **exempted from the autorouter's
  net list entirely** — the pour + via field already connects them on the
  KiCad side; asking the router to also "route" them only generates refusals
  against their own plane-obstacles. The router should receive signals only
  (BTST/SDA/SCL/CE/INT/PG…), which every jar version routes without complaint.
  Mechanism to build next: `augment_dsn_file` strips/locks pour-owned nets
  (or rewrites their class to an empty fromto set) + the completeness gate
  verifies pour connectivity on the KiCad side (it already does).

## 2. Diagnosis — why the renders still don't read like the datasheet figure

Ranked by visual + electrical impact, from eyeballing the cropped per-layer
renders against TI Fig 11-2 (BQ), Fig 39 (TPS61235), Fig 29 (TPS25810):

- **G1 — un-anchored parts fling to grid slots and drag the outline.** The
  TPS61235 feedback divider R1 (100k) lands ~15 mm from the FB pin in an empty
  bottom quadrant → half the board is vacant; one lone routed trace crosses it.
  (Same class as the session-8 BQ pull-up/boot-cap fix — the fix never
  generalized to the *other* recipes; the datasheet *names* the FB parts:
  "voltage feedback network close to the IC".)
- **G2 — board outline ≫ cluster.** Outline = bbox(all parts)+margin, then the
  GND stitch grid fills the vacancy with a uniform via lattice — reads as
  "empty board with a part-cloud", not the tight EVM rectangle. With G1 fixed,
  the outline margin is the remaining slack.
- **G3 — the wide-net (SW) F.Cu island sprawls.** `_island_outline` is the bbox
  of *every* pad on the net grown by margin; on the BQ the SW net (IC pin +
  inductor + backside boot cap) bbox covers ~2/3 of the board. The datasheet SW
  pour is a compact polygon hugging the SW pin + inductor terminal only.
- **G4 — no top-layer power-net islands.** The defining feature of TI Fig 11-2
  is per-net copper islands (PMID/VBUS/SYS/BAT/REGN) flooding *around the very
  pads they serve*, with via arrays into the planes. Our top layer carries only
  thin freerouting traces (E1 deliberately dropped the SYS F.Cu *flood* because
  a full-bbox flood blocks routing — the untested middle ground is *compact*
  pad-hugging islands).
- **G5 — cosmetics**: ref/value text overlaps everything at this board scale;
  uniform stitch lattice vs the datasheet's in-pour via clusters; arbitrary
  part values rendering over pads.
- **G7 — the "giant circle" (user-reported).** The BQ board carries a **6×6 mm
  12-sided keep-out zone** (`switcher_ko_L1`, F.Cu) centred on the SW/L1
  region — in pcbnew it draws as a big hatched circle that reads like an empty
  circular pour. It is OUR C3 "switcher quiet zone" primitive, not a datasheet
  feature, and it is over-strong: `(tracks not_allowed)(vias not_allowed)` for
  **every** net, where the datasheet (§11 pt 8) only wants SDA/SCL kept away —
  which the emitted `.kicad_dru` rule already enforces net-specifically
  (session-7 B5). `copperpour` is `allowed` (the E2 fix held), so planes are
  NOT voided — the visual is the zone outline itself. ⚠ The zone cannot simply
  be dropped: the DRU rule addresses it by name (`insideArea('switcher_ko_…')`)
  and the DSN export hands the polygon to Freerouting as a hard keep-out —
  which is the only way Freerouting (no net-specific keep-outs) respects the
  quiet zone at all; the all-net bar is a deliberate conservative
  over-approximation for the router. Recommendation: keep the named zone but
  (a) shrink it to a **rectangle hugging the SW copper** (kills the giant
  circle, matches the figure), and (b) consider `tracks allowed` on the KiCad
  side so only the DRU victim rule gates KiCad DRC while the DSN keep-out
  still steers the router — measure the route-quality delta before/after.
  (TPS61235's `ko_L1_VOUT` is the same primitive and barred the hot-loop VOUT
  escape in E8 — over-strength has already cost us once.)

## 3. Experiments

### EXP-A — anchor the TPS61235 CC network (G1) ✅ clear win
One-line recipe change (`tps61235.json`: add
`{"net_role":"CC","role":"resistor","max_dist_mm":1.5}` — the binder already
supports resistor roles since session 4's TPS25810 work): R1 binds, lands
**2.19 mm** from the CC pin (was ~15 mm flung), board outline
**19.6×32.4 → 19.0×22.2 mm (−33 % area)**, DRC error-clean. Render:
`renders/phase17/datasheet-fidelity-baseline-20260609/tps61235_expA_ccanchor.png`.
Lesson: every recipe should anchor **all** datasheet-named small parts — every
un-anchored part is a board-sprawl liability (this was the session-8 BQ
pull-up fix, never propagated to the other recipes).

### EXP-D — deterministic side-of-IC fidelity metric (G6, new gap class)
The P-dev VLM protocol (below) surfaced that the datasheet figure assigns each
functional group a **side of the IC** and our boards meet *distance* budgets
while landing groups on the *wrong side*. `scratch/exp_d_side_map_20260609.py`
scores it deterministically (octant of companion-centre about the IC vs a
hand-read golden side map, adjacent octant = half credit, ±k·90° sweep):

- **BQ25622: 56 %** (worst: L1 lands S, datasheet E; SYS caps SE vs E)
- **TPS61235: 43 %** (output bank N vs E; L1 S vs N)
- **TPS25810: 90 %** (only R2 a half-credit NW vs N) — the part whose render
  already reads datasheet-like scores high: the metric discriminates.
- The k·90° sweep shows **k=0 is already best on all three** — the
  misalignment is NOT a global IC rotation; it's the edge-ring/lane packer
  letting groups slide around courtyard corners off their pin's natural edge.

This metric is the deterministic consumer of the V1 golden-graph extraction
(VLM used ONCE at recipe-ingestion, output hand-verified, then frozen into the
recipe) — objective-before-search, per the sch_gd lesson.

### EXP-B — compact clustered island pours (G3) ✅ default-viable
(ran as a subagent; scripts `scratch/expB_island_clusters_20260609.py`.)
`pcb_writer`: `_cluster_points` (single-linkage union-find) + `_island_outlines`
(one zone per cluster, overlap-merged) + **per-side pad filtering** for outer
layers (an F.Cu island no longer follows B.Cu pads — it was the *backside boot
cap* dragging the BQ SW island across the board). Measured: BQ SW F.Cu island
**107.7 → 51.2 mm² (−52 %)**, one compact pin+inductor polygon; TPS61235
byte-identical (already single clusters); DRC 0 → 0. Calibration findings: the
naive 4-5 mm cluster threshold split the SW pin from its inductor terminal
(hops 5.2-7.0 mm) and broke the pour-continuity gate — **shipped at 7.5 mm**
(clustering is protective; the side filter does the de-flooding), and
overlapping grown clusters must merge (else `zones_intersect`).

### EXP-C — top-layer power-net islands on bq25622_golden (G4) ◑ opt-in only
PMID/VBUS/SYS/BAT/REGN F.Cu islands, margin tuned 2.0 → **0.8 mm** (2.0 tiled
the top layer → router starvation): PMID 17.9 / VBUS 9.0 / SYS 24.4 / BAT 19.5
/ REGN 5.8 / SW 51.2 mm² on a 433 mm² board. Unrouted DRC 0; abutting island
fills needed **distinct zone fill priorities** (new `_emit_zone` priority
param) → routed+refilled board 0 error violations. Renders
`renders/phase17/expBC-pour-islands-20260609/` — F.Cu finally reads like Fig
11-2 (copper hugging the cluster, free margin). HONEST: "still routes to 0
unconnected" is unverifiable while the §1a router stall stands, and the island
fill cannot survive between 0.4 mm-pitch QFN pins (the pour is not a pin
escape; the router still owns those). Stays recipe-level opt-in.

Regression gates after both: the 4 affected test files **49 passed / 0
failed** (5 freerouting deselected); pour/zone units 71 passed; recipe sweep
79 passed + 1 assertion adapted to the intentional EXP-A recipe change
(`test_binds_boost_companions` now expects `{"C5","R1"}` on CC).

### EXP-V — VLM-as-evaluator protocols, measured on planted defects ⭐
`scripts/exp_vlm_evaluator_protocols_20260609.py` (claude-opus-4-8, n=3/cell,
58 calls; raw JSON `design/vlm_evaluator_protocols_2026-06-09.json`). Planted
ground truth: BQ boot cap C8 flung to a corner (the real historical bug),
TPS61235 L1 flung, plus the natural R1-flung baseline; null pair = identical
images. Renders `renders/phase17/vlm-eval-exp-20260609/`.

| protocol | result | verdict |
|---|---|---|
| **P-abs** absolute 0-10 score (the old way) | good **3,3,3** vs defect **3,3,3** (BQ); **2,2,2** vs 2,2,2 vs 2,2,2 (T6) — zero discrimination; the score saturates on render-style mismatch | ❌ dead. Explains why prior agents "used it with little benefit" |
| **P-pair** A/B/tie vs the figure, both orders | good wins **8/9 shown-first, 1/9 shown-second** → first-position bias swamps the signal; but **12/12 honest ties** on the null pair | ❌ single-order; order-debiased (require both-order agreement) yields "no signal" on real pairs — fine as a guard, useless as a gradient |
| **P-dev** structured deviation list (fixed taxonomy → levers) | **9/9 planted defects NAMED** (component + expected + observed), 2-4 deviations/run, stable; good-board findings were *genuine* deviations (they discovered G6 side-of-IC), not hallucinations | ✅ the only in-loop-worthy protocol; output is directly actionable |
| **V1** golden placement-graph from the FIGURE alone | run-to-run agreement near-perfect (one adjacent-octant flip, one function-label flip); **matches my independent hand-read** of all three figures; also extracts the pour inventory (13 BQ pours) | ✅ the highest-value use: VLM at *ingestion*, frozen into the recipe |

**Evaluator architecture that follows (the answer to "how should the VLM be
used"):**
1. **Ingestion (once per part):** V1 extracts `{component → side_of_ic, layer,
   pour}` + the pour inventory from the datasheet figure; n=2 runs, keep the
   agreement set, human spot-check; freeze into the recipe as `side_hint` /
   expected-pour fields.
2. **In the search loop:** deterministic metrics ONLY — the existing graders +
   the EXP-D side-map agreement + pour presence. No VLM in the loop (the
   sch_gd "objective before search" lesson, now with placement evidence).
3. **Regression arbiter (per candidate lever):** P-dev deviation-set diff vs
   baseline (counts by type/component, never scalar scores); a lever lands only
   if it removes deviations without adding new ones.
4. **Discovery (occasional):** P-dev on the current-best board to find gap
   classes the metrics don't measure yet (it found G6 this session).
