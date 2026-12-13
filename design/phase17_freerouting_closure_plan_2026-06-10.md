# Phase 17 — closing the Freerouting refusal set (plan, 2026-06-10)

**Context.** Session 11 (`design/phase17_session11_side_fidelity_findings_2026-06-10.md`)
left the routed capstones at honest no-regression floors: BQ25622
15/15/9/13 unconnected (4L fidelity / 4L ground-truth / hot-loop variant /
6L), TPS61235 2, TPS25810 0. The side-faithful placement *shrank* the
refusal set (58→54 aggregate); this plan is about closing the remainder.
Prior measured ground truth: `.claude/skills/freerouting/SKILL.md` (the
12-variant matrix + DSN bisect).

## The plan, ordered by information-per-hour

1. **Autopsy the unconnected items before touching anything.** A sampled
   item was `Via [GND] on F.Cu - B.Cu` — a *GND via* missing a connection,
   which smells like our own strategic vias left dangling after zone refill
   (a via outside the final fill polygon / on a removed island reads as
   unconnected), not a router refusal at all. Classify every unconnected
   item on the failing capstones by net, item kinds, and whether an endpoint
   is our stamped copper. If a sizable fraction is dangling stamped vias,
   the fix is in OUR generators (filter vias against the *filled* zone
   outline), no router work needed. Also identifies which connection the
   6-layer's 12→13 cost was.

2. **Jar matrix on the NEW placement.** The skill's matrix (old placement,
   same DSN) measured 1.9.0 → 7 vs 2.2.4 → 11 true unconnected; the floors
   were pinned with the default (plugin) jar. Re-route the post-side-hint
   boards with 1.9.0 / 2.1.0 / default. If 1.9.0 repeats its win, make it
   the backend default for this board class and tighten the floors.

3. **Extend strategic copper to cover the residual refusal set.** If the
   autopsy says the true refusals are pad-escape refusals on the 0.4 mm
   WQFN (the known pass-1 refusal class), grow `generate_pin_escape_stubs` /
   hot-loop-style pre-wiring to cover the historically-refused connections —
   "the router fulfils the remainder" with a remainder it never refuses.
   (Measured: pre-stamped copper survives the SES round-trip and constrains
   the route.)

4. **Per-net iterate loop (if 1-3 don't close it).** route → read top-level
   `unconnected_items` → stamp deterministic stubs/links for exactly those
   nets → re-route, bounded at 2-3 iterations. The self-healing
   generalisation of #3; CLAUDE.md promises per-net iteration but no loop
   exists yet.

5. **One-shot diagnostic (not for shipping):** route the BQ at the HDI fab
   profile's clearance to test whether the refusal class is clearance-bound
   (net-class values are honoured exactly, per the matrix). If HDI routes
   clean, dense-WQFN parts simply *want* the HDI profile — a fab-technology
   profile selection, not a per-board knob.

**Not worth doing** (measured dead in the matrix): more router-knob sweeps
(`via_costs` / `-inc` / `-oit` / passes) and guidance-copper steering
(ignored or dropped).

## Results (measured 2026-06-10, `scratch/s12_fr_autopsy_20260610.py` →
`scratch/s12_fr_20260610/results.json`)

### #2 jar matrix — FLAT; the 1.9.0 advantage is GONE on the new placement

| board | default (2.2.4) | 1.9.0 | 2.1.0 |
|---|---|---|---|
| bq ground-truth (4L) | 15 | 15 | 15 |
| bq 6-layer | 13 | 13 | 13 |
| tps61235 | 2 | 2 | 3 |

The skill's 7-vs-11 jar gap (measured on the *old* placement's DSN) does not
reproduce — every jar leaves the identical set. **Do not pin jar 1.9.0; the
residual set is structural, not jar-dependent.** (All routes: 0 DRC errors.)

### #1 autopsy — the "refusal set" is THREE distinct classes, two of them OURS

Decomposition of bq ground-truth's 15 (6-layer's 13 is the same shape):

1. **GND: 7 of 15 (6L: 8 of 13) — not router refusals at all.** The DSN
   declares `(plane GND` ×2, and Specctra plane nets are NOT routed by
   Freerouting — it assumes the plane provides connectivity. Items are
   `Pad 2 + Via` / `Pad 2 + Pad 2`: a cap's F.Cu ground pad sitting near its
   stamped return/field via with **no copper joining them** (an SMD pad does
   not touch the inner plane; the via does — the missing piece is a ~0.5-1 mm
   F.Cu stub from pad to via that FR will never draw on a plane net).
   **Fix is ours:** `generate_return_vias` / `generate_thermal_via_field`
   should stamp the pad→via stub (or place the via tangent to the pad).
2. **SW: 2 (+ 1 `Zone + Zone`) — same plane semantics, island flavour.**
   `(plane SW` ×3: the SW island pours are exported as planes, so FR skips
   SW routing entirely; a SW pad not physically inside the island fill (and
   island *fragments* not joined to each other) dangle forever. **Fix is
   ours:** island outline must cover its pads / fragments must merge, or
   stamp pad→island stubs. (t6's `VOUT: Zone + Zone` is the identical
   failure on its VOUT island.)
3. **SYS 3 / PMID 1 / VBUS 1 / SDA 1 ≈ 5-6 — the true pad-escape refusals**
   (`Pad 1 + Pad 9`, `Track` ending short of a 0.4 mm-pitch pad). This is
   the class plan #3 targets — and the capstone builds **do not currently
   call `generate_pin_escape_stubs`**, so the shipped stub generator has
   never been applied to exactly the connections it was built for.

### The three fixes — IMPLEMENTED + measured (same day)

**(a) became a one-line root-cause fix, and it was the headline.** The
"dangling stamped vias" weren't mis-placed — they were **never stamped**:
pcbnew's ``import_ses`` worker re-saves the routed board with name-form
``(net "X")`` references and NO numeric net table, so
``stamp_fixed_wiring``'s numeric-only lookup found 0 nets and
``stamp_fixed=True`` silently stamped nothing post-import. Every strategic
via (thermal field / return / wide-net) was missing from every routed
capstone. Fixed with a name-form net-token fallback (+ regression test
simulating the post-import form). Measured, default jar:

| capstone | session-11 floor | **post-fix** |
|---|---|---|
| bq fidelity (4L) | 15 | **7** |
| bq ground-truth (4L) | 15 | **7** |
| bq hot-loop variant | 9 | 9 (pre-stamps via build flags — never hit the bug) |
| bq 6-layer | 13 | **5** |
| tps61235 | 5→2 | **2** |

All DRC-error-clean. The GND class vanished entirely; the remaining items
are the true jar-independent refusal set (SYS/SDA/SW/PMID/VBUS pad escapes
on the 0.4 mm WQFN + the t6 items below). Floors re-tightened to
≤7/≤7/≤9/≤5/≤2.

**(c) escape stubs: REFUTED, twice.** Full-perimeter stubs made counts WORSE
(bq_gt 7→8, bq_6l 5→6, t6 2→3 + a DRC error — they crowd the pin
corridors), and even stubs targeted at exactly the refused nets didn't get
the router to attach to the stub ends (7→8, items now pairing with the stub
tracks). The ``pin_escape_stubs`` build flag ships default-off with the
negative result in its docstring — do not reach for it to close unconnected
items.

**(b) island spines: implemented, measured boundary found.**
``generate_island_spines`` chains an island pour's pads with DRC-vetted
same-net legs (the fill-fragmentation antidote — island pours are Specctra
planes FR never routes, and foreign pads pinch the fill into fragments).
On the t6 VOUT island the cap-chain legs stamp clean, but the leg that
matters (IC pin → cap column) crosses the recipe's own ``ko_L1_VOUT``
keep-out and is correctly dropped (``items_not_allowed``) — so the t6
``Zone + Zone`` split persists at 2 and the spine helps only where the
pinch is legally bridgeable. Generator ships (exported, unit-tested),
wired nowhere by default.

### The residual-set diagnostics (9 experiments, second pass — 2026-06-10)

All on the post-stamp-fix boards (bq_gt 7 / bq_6l 5 / t6 2), scripts
``scratch/s12_exp_*_20260610.py``:

| experiment | result | verdict |
|---|---|---|
| E-HDI: JLC floors (0.127/0.127) | 6 unc, **16 DRC err** | ✗ refuted — errors explode, refusals barely move |
| E-HDI: HDI-ish (0.09/0.09) | 5 unc, **26 DRC err** | ✗ refuted (FR rounds inside tight clearance) |
| E-CONGEST: rel_anchor_gap 1.0 | **5** unc, 0 err | ◑ congestion ≈ 2 of the 7; non-monotone at 1.5 (6) |
| E-ITER: re-route the routed board | pass 2 **ROUTE FAIL** after ~40 min (vs ~90 s pass 1) | ✗ pathological — the per-net loop premise is dead |
| E-T6KO: remove the keep-out zone | t6 2→**1** (VIN closed) | ⭐ the keep-out WALLS L1's VIN escape (FR treats keep-outs as all-net walls) |
| E-T6MARGIN: island margin 1.5/2.5 | 2 | ✗ pinch is margin-independent |
| E-T6INNER: VOUT via-in-pad → In2 | 2 | ✗ package-blocked: no via fits near U1.9 on the RWL0009A (same as its 0-via thermal field) |
| E-ISLANDS: F.Cu power islands + spines | 5 unc, 1 err; items become ``Zone ↔ U1 pad`` | ◑ island FILL can't reach the inner-row pads (neighbour clearance voids isolate them) |
| E-BQINNER: PMID/SYS/VBUS via-in-pad → In2 islands | **4** unc | ⭐⭐ SYS pad 9 + VBUS pad 18 CLOSED; PMID 17 / SW 16 vias dropped at pad-centre |

**The unifying diagnosis.** The invariant refusals are the WQFN-HR's
**inner-row power pads** (U1 16/17, with 9/18 in the corner necks): at any
clearance a track cannot escape between the neighbours, and even zone fill
retreats off them (the clearance voids of the flanking pads isolate the
pad's own fill blob). The ONLY mechanism that lands copper on such a pad is
a **via in the pad** down to an inner island — which is precisely what the
datasheet does (Fig 11-3: SW + power routing on Inner Layer 3). Where the
via fits (SYS 9, VBUS 18), the item closes; where the pad-centre via is
pinched by the corner-pad necks (PMID 17, SW 16), it drops — but those pads
extend INTO the package (the VQFN-HR "high-routing" geometry), so an
**inner-end via placement** (shift along the pad's long axis toward the
package centre) has room the centre doesn't.

### Recommended next steps (evidence-ranked)

1. **BQ "inner-island completion" work package** (high confidence,
   one session): extend `bq25622_golden` with `inner_layer: true` for
   PMID/SYS/VBUS (datasheet-faithful per Fig 11-3); add an inner-end via
   placement variant for HR inner-row pads (rescues PMID 17 / SW 16);
   distinct fill priorities for abutting In2 islands (one clearance error
   measured); stamp island spines in the build path. Expected: BQ floors
   7/7/9/5 → **~0-2** (BTST backside + tail).
2. **t6 keep-out reshape** (small): clip `ko_L1_VOUT` to leave the L1 VIN
   escape corridor → 2→1. The VOUT fill split is *package-bound* at
   standard rules (margin / keep-out / via-in-pad all refuted on the
   RWL0009A) — document as the honest floor, or revisit under a real HDI
   profile (microvia would fit where the 0.6/0.3 via doesn't).
3. **Optional**: `rel_anchor_gap_mm` 1.0 closed 2 items for free — worth an
   A/B against the proximity + side-fidelity ratchets before adopting.

**Dead ends, now all measured:** jar choice, clearance/fab tightening
(errors explode), escape stubs (both variants), re-route iteration,
island margins, F.Cu islands without inner vias.

## The inner-island completion package — ATTEMPTED, REVERTED (2026-06-10)

Four build+route measurement cycles (`scratch/s12_pkg*_20260610/`) tried to
realize recommendation #1 (PMID/SYS/VBUS `inner_layer` islands + via-in-pad
rescue + island spines + fill priorities). Every variant came out
Pareto-worse than the standing floors (7/7/9/5/2, 0 DRC errors); the package
was **reverted in full** and the floors stand. What the cycles measured —
the design input for the next attempt:

| cycle | config | result |
|---|---|---|
| pkg1 | recipes + spines, stock via code | gt4 **2 unc** but **1 zone-zone DRC error**; 6l 4 |
| pkg2 | + IC-pad-first vias, bare inner-end rescue, zone clearance 0.25 | gt4 4 + 1 err (IC vias never fit; islands fill-blocked off pads) |
| pkg3 | + stub+via composite, island outlines grown by clearance | gt4 4 + **3 errs**, thermal field **starved to 0** |
| pkg4 | growth + recipes reverted, composite kept for SW/GND | gt4 7, 6l 6 — composite failed to land, lost a cap via |

Mechanisms found (each verified, none patchable in isolation):

1. **Multi-island layers have an unfixable-by-knob zone-gap problem.**
   KiCad's priority knockout only engages between OVERLAPPING outlines;
   near-touching different-net islands fill to their edges and violate
   (measured actuals 0.0086-0.129 mm). Raising the zone clearance raises
   the DRC requirement with it; growing outlines merely shifts the
   near-touch threshold onto previously-safe pairs. The real fix is
   outline CLIPPING (lower-priority outline minus higher-grown-by-
   clearance) — polygon surgery, not margins.
2. **kicad-cli DRC FILLS ZONES inside our strategic-via DRC probes** — any
   island change reshapes what the via filters see (grown islands blanketed
   the IC interior and starved the thermal field 3 → 0). Probe semantics
   must be understood before any island work.
3. **A 0.6/0.3 via can NEVER sit beside a 0.4 mm-pitch neighbour pad**
   anywhere along the pad (lateral gap is exactly 0) — bare and inner-end
   placements are geometrically dead; only the stub+via composite (via past
   the row) can work, and it landed in only one of three cycles (its DRC
   probe interacts with fills per #2).
4. **Island fill cannot reach the inner-row pads either** (E-ISLANDS:
   items become ``Zone ↔ U1 pad``) — neighbouring pads' clearance voids
   isolate a pad's own fill blob, which `island_removal_mode 0` then drops.

**The surviving design (next session, fresh):** the `inner_link` — NO
zones for these nets at all. Via at the IC pad (stub+via composite where
the row pinches), via at the nearest cap pad, and a stamped wide In2 TRACK
between them. Tracks dodge all four mechanisms: no fill reach, no zone
gaps, no probe/fill coupling, and every element terminates at a pad or
via. Prereqs: make every strategic DRC probe fill-aware (#2) and stamp
generators strictly sequentially (the build-flag path already does).

### Consequences for the plan

- #2 is answered: jar pinning is dead; floors stand regardless of jar.
- #3 splits into three concrete, all-deterministic fixes with an expected
  reach of ~13 of 15 (bq_gt), ~12 of 13 (6L), 2 of 2 (t6):
  (a) pad→via stubs in the return/field via generators (closes class 1);
  (b) island-covers-its-pads + fragment merging (closes class 2);
  (c) wire `generate_pin_escape_stubs` into the capstone/strategic build
  (attacks class 3, the only *actual* router-refusal class).
- #4 (per-net loop) stays the fallback if (c) leaves stragglers.
- Caveat recorded honestly: the script's stamped-via position matching
  failed (`n_stamped_vias=0` — generator return type mismatch), so the
  "stamped" attribution above is inferred from plane-net semantics (FR
  cannot create vias on nets it does not route), not from coordinates.

## Session 13 — the `inner_link` closure sprint (2026-06-10, measured)

Kickoff: `design/phase17_session13_inner_link_kickoff.md`. Every cycle was
monotone; the two-non-monotone STOP rule never fired.

### L0 — probe-fill semantics VERIFIED: outcome (b), both discriminators

`scratch/s13_probe_fill_20260610.py`, 5 conditions on the BQ golden board:

- kicad-cli DRC does **NOT** fill zones (38 vs 22 unconnected, unfilled vs
  refilled, no via) — every strategic probe had been zone-blind on
  as-emitted boards.
- Fills are checked **AS-SAVED**: a GND via stamped into a foreign island's
  stale fill fires 8 phantom clearance/hole errors that vanish when the fill
  is recomputed with the via present. This is the session-12 "field starved
  to 0" mechanism — probe artefact, not geometry. The session-12 composite
  failures were artefacts too: on honest probes the composite landed first
  try (PMID micro-experiment, 0 errors).
- Fix shipped: `_probe_drc_report` — every probe (escape / return-via /
  spine / stub / inner-link) refills WITH the candidates stamped
  (`refill_zones` is itself a DRC pass). Regression tests incl. the
  discriminating stale-foreign-fill case.

### L1 — `generate_inner_links` shipped; BQ floors 7/7/9/5 → 2/2/4*/3*

Three pieces of copper per designated net (recipe `wide_nets[].inner_link`,
build flag `inner_links=True`, stamped after return/thermal): via at the IC
pad (ladder), via at each companion pad (chain), wide inner track joining
them. NO zones. What the ladder had to learn (all measured on the WQFN-HR-18):

1. **Opposing rows**: the inner rows face each other 0.9 mm end-to-end =
   exactly via + 2×0.15 — only the corridor MIDPOINT fits (fixed offsets
   overshoot 0.05 into the facing pad: `actual 0.10; required 0.15`).
2. **Slot scarcity**: pad columns sit 0.4 mm apart; link vias need 0.8 mm.
   Corridor + each outward side host ~2 vias in alternating columns —
   5 slots for 6 wanting pads. Recipe `wide_nets` order = probe priority
   (VBUS first: corner neck + HighCurrent clearance = fewest live rungs;
   its inward pocket is 0.964 mm vs the 1.0 it needs — inward DEAD).
3. **Via-OK ≠ exit-OK**: a corridor via can probe clean while every straight
   inner-track exit crosses the return/thermal barrel forest or an earlier
   link's track. The ladder CONTINUES past track failures to the next rung.
4. **Chains serve island-walled pads**: SYS pads inside foreign island
   outlines pair with our fixed track in `unconnected_items` (FR never
   attaches to injected copper) — chaining ALL companion pads with
   vias+tracks closed both SYS leftovers.
5. **Via-only inside its own pour**: a via landing inside the net's own
   inner island outline needs no track (the island IS the link — datasheet
   Fig 11-3). Closed SW pad 16.

Honest tail: **PMID pad 17** (no clean inner exit — every slot combination
measured) and **BAT pad 8** (its corridor slot is taken by the SW via —
zero-sum at this pitch). VPULL congestion appears on the 6-layer only.

### L2 — `rel_anchor_gap` 1.0: NOT ADOPTED (superseded)

The pair it closed (SDA + one SYS item, E-CONGEST) is already closed by the
inner links in every measured run. Adopting a placement change would have
invalidated the link-geometry measurements for no remaining benefit. Stays 0.5.

### L3 — keep-out escape clips: shipped; t6 UNCHANGED, 6-layer −1

`switcher_keepout_geometry(escape_clips=…)`: half-plane keeps freeing each
placed inductor's non-switch pads (derived in the emitter; degenerate clips
skipped). On t6 the clip is a NO-OP — the IC-courtyard clip had already
freed L1's VIN pad; the kickoff's 2→1 came from whole-zone REMOVAL (not
shippable — sacrifices the victim rule). The binding VIN wall is the zone
across the route path, not the pad corridor; **t6 honest floor stays ≤2**.
On the BQ 6-layer the clip closed one item at baseline (5→4).

### Floors after session 13 (capstones updated, sequential pre-stamp flow)

| capstone | s12 floor | s13 floor | residue |
|---|---|---|---|
| bq fidelity 4L | 7 | **2** | BAT 8, PMID 17 |
| bq ground-truth 4L | 7 | **2** | BAT 8, PMID 17 |
| bq hot-loop variant | 9 | **2** | BAT 8, PMID 17 (one-call flag stack) |
| bq 6-layer | 5 | **3** | BAT 8, PMID 17, VPULL |
| tps61235 | 2 | 2 | VIN escape + VOUT split (package-bound) |
| tps25810 | 0 | 0 | — |

All final-generator measurements, all runs 0 DRC errors. Mission target
(≤2/≤2/≤2/≤2) hit on three of four; the 6-layer carries the extra VPULL
congestion pair.

### Next-session leads (NOT attempted — timebox)

- PMID pad 17: the only mechanism left is a routed (multi-segment) inner
  exit — a tiny deterministic dogleg router for the link track, or accept
  as the floor.
- BAT pad 8 vs SW pad 16 share one corridor slot; a recipe knob choosing
  the winner (or BAT inner_link once SW is via-only-served… measured: SW
  via-only still occupies the corridor) would trade one for the other.
- t6 VIN: needs net-restricted keep-outs in the DSN (Specctra region rules)
  — rabbit hole, deferred.
