# Datasheet layout corpus — expansion candidates (problem examples)

**Written 2026-06-16.** Third in the thread:
`strategic_via_stamping_scoping_2026-06-16.md` (gating + provenance) →
`datasheet_intent_rubric_2026-06-16.md` (intent scoring) → **this** (the corpus
those tools are validated against). The intent rubric and via gating are
currently exercised by **three** parts — BQ25622, TPS61235, TPS25810 — which
**over-fit**: they share traits (no exposed pad, single switcher, QFN-ish) that
hide whole archetypes. To trust the rubric we need problem examples that stress
the parts it can't currently see. Good news: the datasheet PDFs already live in
`tests/datasets/phase_11/` — promoting one is recipe + provenance + (user) gold
board + rubric binding, not a from-scratch dataset.

## 1. Current coverage — and what it hides

| Dimension | BQ25622 | TPS61235 (4L/2L) | TPS25810 |
|---|---|---|---|
| Topology | buck-boost charger | boost | USB-C load switch |
| Package | WQFN-HR18 | VQFN-HR (RWL) | WQFN-20 (RVC) |
| **Exposed thermal pad** | ❌ peripheral | ❌ peripheral | ❌ (2-layer) |
| Layers | 4 | 4 / 2 | 2 |
| Commutation loop (SW) | ✅ | ✅ | ❌ pass-switch |
| Inner ground plane | ✅ | ✅ / ❌ | ❌ |
| Multi-rail / multi-SW | ❌ | ❌ | ❌ |
| Diff/length-match | ❌ | ❌ | CC pair (minor) |
| Per-pin decoupling array | ❌ | ❌ | ❌ |

## 2. Gaps (each blocks something concrete)

1. **No exposed thermal pad anywhere.** This is the headline gap — it blocks
   scoping Slice 3 (exposed-pad-aware via *count* / on-pad array) and rubric
   Slice C: the thermal-/return-via-array intent has **no ground truth**. Every
   "center via" result so far is the package-limited 3-via degenerate case.
2. **No plain buck** (we have boost, buck-boost, switch). The most common
   regulator topology is untested.
3. **No multi-switcher / multi-rail** — SW-to-SW isolation, several hot loops,
   shared input, high pin count: a different floorplan class entirely.
4. **No inductor-less hot loop** (charge pump / flying cap) — stresses the gate-B
   "hot loop without a SW commutation node" edge.
5. **No non-switcher-with-thermal negative case** (LDO) — nothing confirms the
   predicate correctly yields *returns only, no field*.
6. **High-speed / length-match / BGA escape** is thin (one minor CC pair).

## 3. Candidate menu (datasheets already in-repo)

### Tier 1 — fills a blocking gap, strong provenance

- **TPS61088 — QFN-20 boost, exposed thermal pad** ·
  `phase_11/tier_c_hard/tps61088_qfn20`. **Top pick.** Same topology as TPS61235
  but *with* an exposed pad and **explicit thermal-via text** (p23: *"the thermal
  pad … soldered to the large ground plate, using **thermal vias underneath the
  thermal pad**"*; *"always use a ground plane under the switching node"*). Fills
  gap #1 with clean provenance, and is a direct **A/B against TPS61235** (same
  boost, opposite exposed-pad/SW-via situation) — the sharpest test of the
  rubric's geometry-robustness *and* the provenance discipline (figure-
  generalization caught TPS61235 once; TPS61088 is the controlled comparison).

- **TPS65263 — QFN-32 triple-output buck** · `phase_11/tier_c_hard/tps65263_qfn32`.
  Three switching nodes (LX1/LX2/LX3), exposed thermal pad, shared input. Fills
  gap #3: SW-to-SW **isolation** between three converters, three hot loops to
  minimize independently, and a high-pin-count floorplan. The first part where
  the rubric must score *per-channel* and the placement is a multi-cluster
  problem (ties to the global-dual work).

### Tier 2 — distinct archetype, cheaper

- **LMR33630 — HSOIC-8 (DDA) PowerPAD buck** · `phase_11/tier_b_switchers/lmr33630_hsoic8`.
  Canonical exposed-PowerPAD **buck** (fills gap #2 + an SO-package exposed pad,
  vs QFN). Datasheet p5: *"This pad must be soldered to a ground plane."* Smaller
  pin count than TPS65263 → a cleaner first exposed-pad fixture if TPS61088 feels
  too coupled to the boost A/B. (Alt: **TPS54331 SOIC-8 PowerPAD**, simpler.)

- **LM2662 — SOIC-8 switched-cap (charge pump)** · `phase_11/tier_c_hard/lm2662_soic8`.
  No inductor; the hot loop is the **flying-cap** path. Fills gap #4 — exercises
  the gate-B distinction (hot loop present, *no SW commutation node*) the current
  parts can't.

- **LDOs — promoted from "negative control" to first-class (gap #5).** Drafting
  these surfaced a real result: the under-pad via field is **two intents** —
  loop-reduction (switcher) vs **thermal-dissipation** (heat sink) — and an LDO is
  the only part that fires the **thermal** gate while the **loop** gate stays off,
  so it *isolates* the two (scoping §1b). They're not just a guard against
  over-firing; they're how we learn the thermal gate exists.
  - **AMS1117 SOT-223** — tab = VOUT, dissipates up to 1.2 W; datasheet p5: *"the
    heat dissipation capability of the PC board and its copper traces is used as a
    heat sink … junction-to-tab 15 °C/W."* The thermal-only case. **Drafted.**
  - **TLV70033 SOT-23** — tiny low-power LDO; cap-stability placement dominates,
    thermal marginal (NC pins "tied to ground to improve thermal dissipation").
    The minimal/handheld LDO end — provenance captured, recipe next.
  - (Breadth later: **LM317 TO-220** adjustable / through-hole tab — a third
    thermal package class.)

### Tier 3 — different archetype family (heavier, later)

- **STM32F407 LQFP-100** / **iMX RT1062 BGA-196** (`phase_10b/tier3_bga`). Per-pin
  **decoupling completeness**, escape/fanout, and (BGA) length-match/impedance —
  gap #6. A different rubric family (decoupling-coverage, not hot-loop); the
  `mcu_quad_decoupling` hand fixture is the toy seed. Defer until the hot-loop
  rubric is solid.

## 4. Per-candidate work + who does what

Promoting one part:

| Step | Tractable here? |
|---|---|
| Datasheet PDF | ✅ already in `tests/datasets/phase_11/` |
| Provenance extraction (§-layout text → guideline list, quoted) | ✅ (read the layout section; the §0.5 method) |
| Recipe transcription (`<part>.json`) | ✅ |
| Footprint + symbol (real via DigiKey/UL, or synthetic stand-in) | ◑ medium (real exposed-pad footprint matters for gap #1) |
| **Hand-authored gold board** | ⚠ **USER step** — polished in KiCad (`hand_authored_references_plan`) |
| Intent-rubric binding | ✅ once rubric Slice A exists |
| Test fixture (`test_<part>.py`) | ✅ |

The gold board is the one human-in-the-loop step; everything else is mechanical.
So a useful split: I can land **recipe + provenance + footprint + a placement
render** for review *before* the gold board exists, and the rubric can score the
auto-placement against the *guidelines* (intent) even without a gold (that's the
whole point of the intent rubric — it doesn't need the example layout).

## 5. Recommendation & status

**Drafted 2026-06-16** (recipe + provenance, schema-validated; NO gold/footprint/test yet):
- ✅ **TPS61088** → `library/tps61088.json` — exposed-pad boost, the A/B vs
  TPS61235; established the **thermal-via** intent (gap #1).
- ✅ **AMS1117** → `library/ams1117.json` — SOT-223 LDO; **isolates** the thermal
  gate from the loop gate (gap #5, §1b).

**ADI tranche drafted 2026-06-16** (recipe + provenance VERIFIED against datasheet
PDFs now in `tests/datasets/`; spot-checked verbatim, no fabricated quotes; NO
gold/test yet — LT8640 footprint+render in progress). These add archetypes the
in-repo TI corpus does *not* cover:
- ✅ **LT8640** → `library/lt8640.json` (PDF `lt8640/lt8640.pdf`, Rev G) — 42V/5A
  synchronous **buck**, Silent Switcher. New archetype: the **split symmetric hot
  loop** — two input caps at VIN1/GND1 and VIN2/GND2 on opposite sides so the two
  high-di/dt loops' fields cancel; the rubric must score a *matched pair* (both
  small AND balanced), not one area. Traps: exposed pad = **SW** (not GND); the GND
  thermal-via array goes under GND1/GND2 pins, distinct from the SW pad. Fills gap
  #2 (plain buck) + is the synchronous A/B vs the boost parts.
- ✅ **LT8640S** → `library/lt8640s.json` (PDF `lt8640s-...pdf`, Rev D) — Silent
  Switcher **2**, 42V/6A LQFN. The **integrated / layout-insensitive** A/B against
  LT8640: VIN/BST/INTVCC bypass caps are integrated *inside* the package (p15), so
  the hot loop is internal and the symmetry penalty must be relaxed. Trap: exposed
  pad = **GND** — *inverted* vs LT8640's SW pad.
- ✅ **LTM4644** → `library/ltm4644.json` (PDF `LTM4644-4644-1.pdf`, Rev G) — quad
  **µModule** (inductor+FETs in-package), 77-BGA. New archetype: regulator-in-
  package → **no board hot loop** (`hot_loop` omitted), layout = per-channel
  VINx/VOUTx caps + thermal-via field. Traps: SGND is a separate copper area tied
  to GND at a single point; "no via on pad unless capped." Names a demo board +
  Gerbers (p36) — a gold-board shortcut.
- ✅ **LT3045** → `library/lt3045.json` (PDF `lt3045.pdf`, Rev D) — 20V/500mA
  **ultralow-noise / high-PSRR LDO**, DFN-10, exposed pad = GND. New archetype:
  **precision / noise-isolation** layout — SET-pin **guard ring** (p15), **Kelvin**
  sensing of OUTS/SET/ILIM, star ground. No hot loop (LDO). Adds a noise-isolation
  flavor the plain LDOs (AMS1117/TLV70033) lack. Demo board **DC2491A** (p21).

**Next, in order:**
1. **TPS65263** — multi-switcher/multi-rail + per-channel scoring (gap #3);
   provenance captured (3× LX nodes, exposed pad). The biggest floorplan jump.
2. **TLV70033** — second LDO (tiny/low-power end) for package + dissipation
   breadth; provenance captured.
3. **LM2662** charge pump (gap #4) and a PowerPAD **buck** (LMR33630, gap #2) for
   topology coverage.

Hold Tier 3 (MCU/BGA) until the hot-loop intent rubric (rubric Slice A/B) is
shipped — it's a different archetype family and would fork the effort early.

Each draft is reviewable now as recipe + provenance; the build/render and the
hand gold board follow. The next mechanical step for the two drafts is a footprint
catalog entry + a test spec so they can be placed and rendered for eyeball review.

## 6. User-provided TI buck tranche (2026-06-16) — the complex/strange examples

Four TI datasheets dropped into `tests/datasets/` (top level). All four are
**synchronous bucks**, but each is a distinct *new archetype* well beyond the
jellybeans — reviewed in depth (4 parallel agent reads, verbatim provenance).

| Part | Package | Topology / what's new | Headline archetype gap | Layout prose pages |
|---|---|---|---|---|
| **TPS56A37** | VQFN-HR-10 **HotRod** | 10 A buck, flip-chip-on-leadframe: the "thermal pad" is **exposed power pins** (SW=6, PGND=9), not a centre pad | first **HotRod / flip-chip** part; plain high-current buck; ultra-short input loop | p20 §7.4.1, fig p21 |
| **TPS59124** | VQFN-24 (RGE) | **DUAL** buck **controller** (external FETs) — two independent channels, shared 5 V/TONSEL, split PGND1/2 | first **dual / multi-rail**, two hot loops + inter-channel isolation; first **controller** (board-copper hot loop) | p17 |
| **TPS546C25** | WQFN-FCRLF-33 | 35 A, **2×/3×/4× stackable** multi-phase + **PMBus** telemetry; ISHARE+TRIGGER inter-IC buses | first **multi-phase / stacked / current-shared**; **digital-power/PMBus**; 35–140 A copper via-farms | p152-153, §6.4.5 p29 |
| **TPS7H4012-SP** | HTSSOP-44 (DDW) **+ ceramic CFP-20** | rad-hard space buck, 3 A/6 A; **3-way ground isolation** (analog / topside PGND / inner-layer thermal-pad GND) | first **rad-hard / HTSSOP PowerPAD**; multi-ground-domain noise-isolation | p49 §10.4.1, fig p50 |

**Key provenance caveats the reviews surfaced (matter for corpus integrity):**
- **TPS546C25**: the layout *prose* pin numbers ("PVIN pin 20") **contradict** Table 4-1 (PVIN=7/18/32, SW=10-15) — trust the table; and Fig 8-18 (p154) is a **rendered image with no extractable text**, so provenance is prose-only.
- **TPS59124**: it is a **controller** (external FETs) → the hot loop lives in board copper, a different archetype; and the EPAD rule is inverted — *"Do NOT connect PGNDx to this thermal land underneath the package"* (p17). A connectivity trap.
- **TPS56A37**: HotRod *"Do not allow switching current to flow under the device"* (p20) — SW is an underside land; thermal vias go under PGND pin 9, not a centre pad.
- **TPS7H4012-SP**: deliberate noise isolation — *"The thermal pad does not need to directly connect to ground on the top layer … the topside PGND … can be noisy"* (p49). Dual-package (plastic HTSSOP + hermetic ceramic CFP w/ GND lid).

### Footprint retrieval via our tools — measured (free tiers: KiCad lib + LCSC)
`generate_part(pn, allow_fetch=False, allow_extract=False, allow_lcsc_fallback=True)`:

| Part | Result |
|---|---|
| TPS56A37RPAR | ✅ **exact** LCSC hit (C22392669), .kicad_mod emitted — but validator flags **pad overlaps** (HotRod lands) → needs cleanup |
| TPS59124RGER | ⚠️ **false-positive fuzzy match → TPS51124** (C51385): a *different* part. RGE-24 package likely identical, but **must verify** before use |
| TPS546C25VBDR | ❌ not on LCSC → no free footprint |
| TPS7H4012 | ❌ not on LCSC (space part) → no free footprint |

**Takeaways:** (1) the free LCSC tier works for mainstream parts but has two real
hazards — **fuzzy mismatches** (TPS59124→TPS51124) that must be caught, and
**validation issues** on exotic packages (HotRod overlaps); (2) the specialty
parts (stackable, rad-hard) miss entirely on free tiers — use the paid
PDF-extraction tier (`allow_extract=True`, ~$0.20-0.50) or a **catalog generic
stand-in** (the `QFN-20`/`SOT-223` approach used for tps61088/ams1117: catalog has
generic QFN/HTSSOP/VQFN that are structurally adequate for the scaffold; the real
exposed-pad geometry is only needed for final fidelity).

### Status — drafted 2026-06-16 (recipes load, specs bind; library 10→14)
- ✅ **TPS56A37 — END-TO-END.** `library/tps56a37.json` + fixture
  `hand_authored_references/tps56a37/` with datasheet + spec (4-layer buck) +
  **cleaned real footprint** (`footprints/VQFN-HR-10_TPS56A37.kicad_mod` from LCSC
  C22392669) + symbol + **scaffold project** + render
  (`renders/phase19/corpus-scaffolds-2026-06-16/tps56a37_palette.png`). Bind: 9
  companions (+4 VOUT name-only — a buck's output is post-inductor, expected).
  **Found a product bug:** `generate_part`'s pad-overlap validator is
  **rotation-blind** (false-positived the HotRod's 90°-rotated pads;
  `footprint_to_catalog_entry` handles rotation correctly). Worth a separate fix.
- ✅ **TPS59124 / TPS7H4012 — DRAFTED + SCAFFOLDED.** Recipe + spec + README +
  datasheet + **scaffold project + render** (renders/phase19/corpus-scaffolds-2026-06-16/).
  Generic catalog footprints **added** (`pcb_writer.py`): `QFN-24` (24+EP pad 25,
  → Conn_01x25) for TPS59124's VQFN-24, `HTSSOP-44` (44+EP pad 45, → Conn_01x45)
  for TPS7H4012's PowerPAD TSSOP. Traps captured: TPS59124 EPAD-not-PGND +
  controller/external-FETs (24 parts incl. Q1-Q4 external FETs); TPS7H4012 3-way
  ground + multiplied pins (SW 23-34) + no-VOUT-pin sensing.
- ✅ **TPS546C25 — DRAFTED + SCAFFOLDED** with a **hand-authored footprint.** Its
  WQFN-FCRLF-33 (VBD) has power lands **underneath** the package, so a generic
  ring won't do — I hand-authored `footprints/WQFN-FCRLF-33.kicad_mod` from the
  datasheet land pattern **VBD0033A** (p161-163): 30 perimeter pads + the **3
  underneath center lands (31/32/33)**, DRC-clean (zero pad overlaps), registered
  via `parse_kicad_mod`→`footprint_to_catalog_entry`. Symbol → `Conn_01x33`.
  Scaffold + render done (`tps546c25_footprint.png` shows the 3 underneath lands);
  recipe binds 30/0. Multi-phase stacking stays DEFERRED/research-grade.
  **Method note:** the catalog format represents underneath lands fine (explicit
  `(num,(x,y),(w,h))`); only the generic ring-*generator* can't — hand-authoring
  or a real `.kicad_mod` is the path for underneath-land packages.

### Footprint-retrieval lesson for the tranche
Only TPS56A37 had a clean LCSC hit. Generic catalog stand-ins (`QFN-24`,
`HTSSOP-44`) unblocked the TPS59124 + TPS7H4012 scaffolds — the same pattern as
tps61088/ams1117. **The exception is underneath-land packages** (TPS546C25's
FCRLF-33): a peripheral ring can't model pads beneath the body, so those need the
real footprint. (Also surfaced: `generate_part`'s pad-overlap validator is
rotation-blind — it false-positived TPS56A37's 90°-rotated pads.)

### Sequencing recommendation for this tranche
Order by tractability × distinct-gap, **not** by impressiveness:
1. **TPS56A37 (HotRod buck)** — *first*. Plain high-current buck + the HotRod
   exposed-power-pin story; footprint retrievable (clean up overlaps). Single
   channel, single loop — tractable.
2. **TPS59124 (dual buck controller)** — *second*. The dual/multi-rail two-loop
   archetype; but it's a **controller** (external FETs) → needs the spec to model
   the discrete half-bridges, a bigger circuit. Verify the LCSC package match.
3. **TPS546C25 (stackable multi-phase)** — **DEFER / research-grade.** The most
   distinctive (multi-phase, PMBus, 35 A) *and* the most complex: multi-IC
   symmetric arrays, current-share buses, pin-numbering datasheet errors, no
   extractable figure, no free footprint. High value, high cost — a phase of its
   own, after the rubric handles single-IC intent well.
4. **TPS7H4012-SP (rad-hard)** — **DEFER.** Rich (3-way ground isolation) but
   niche; dual-package + no free footprint. Add when the multi-ground-domain
   intent archetype is worth a fixture.

## Pointers
- Datasheets: `tests/datasets/phase_11/{tier_b_switchers,tier_c_hard,tier_a_canonical}/`,
  `tests/datasets/phase_10b/tier3_bga/`.
- Existing layout fixtures: `tests/datasets/hand_authored_references/{bq25622,tps61235,tps25810}/good_placement.kicad_pcb`.
- Companion docs: `strategic_via_stamping_scoping_2026-06-16.md`,
  `datasheet_intent_rubric_2026-06-16.md`. Corpus-building method:
  `hand_authored_references_plan` (memory), `HAND_AUTHORING_GUIDE_2026-06-08.md`.
