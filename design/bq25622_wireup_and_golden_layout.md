# BQ25622 — wiring the recipe board + golden-layout extraction (Fig 11-2)

Session 9 follow-up to the user's two findings: (1) the recipe board doesn't
match the datasheet topology, (2) it isn't wired up (no return vias / routing).
Two tasks: **wire it up** (return vias + router), then **VLM-extract Figure 11-2
as a golden model**.

## Part 1 — wire it up: pipeline works, compact placement is the wall

The recipe path emits a **placement + pour scaffold**: 0 traces, 14 GND
*perimeter-stitch* vias, no per-cap return vias. The cap ground pads (F.Cu) had
no path to the PGND inner/bottom planes.

**What I did (all with existing machinery — `generate_return_vias`,
`generate_wide_net_vias`, `autoroute`/Freerouting jdk25, `refill_zones`):**
1. Generated **7 per-cap GND return vias** (ground pad → PGND inner plane,
   DRC-filtered) + **1 SW wide-net via** (the tiny package only fits one).
2. Freed F.Cu for signals (the broad SYS/SW F.Cu pours flood the top layer),
   kept GND planes on In2/B.Cu.
3. Ran **Freerouting**, then **refilled zones**.

**Measured (genuine BQ25622, recipe placement) — `kicad-cli pcb drc`:**
- Return vias + filled GND planes connect every cap ground to PGND, Freerouting
  routes the signal nets → **0 unconnected, 0 DRC errors**. **Fully wired.**
- (See Part 3 for the full per-config table and the measurement correction — my
  intermediate "~18 unrouted / routing wall" reads were a pcbnew artifact; the
  authoritative kicad-cli DRC says 0 unconnected.)

> ⚠ **Two counting mistakes I made, corrected.** (1) Early "0 segments" was a
> **regex artifact** — KiCad 10 writes `(segment\n`, I matched `(segment ` (with a
> space); the import was fine all along. (2) "~18 ratsnest / a routing wall" was a
> **pcbnew artifact** — `GetUnconnectedCount` on a loaded board doesn't credit
> pads connected through a *filled plane*, so it over-counted the 8-pad GND net.
> **Always verify connectivity with `kicad-cli pcb drc` (`unconnected_items`), not
> a hand-rolled pcbnew/text count.** The board was wiring up cleanly the whole time.

Renders (gitignored, for viewing):
`renders/phase17_session9_wired_20260608/bq_routed3_{Fcu_traces,Bcu_gnd}_20260608.png`
— the F.Cu view shows the traces + via holes that landed; most QFN pins still
have ratsnest. Scripts: `scratch/s9_wireup*_20260608.py`, `scratch/s9_*diag_*`.

## Part 2 — golden model from Figure 11-2 (VLM extraction)

`design/bq25622_golden_layout_fig11_2.json` is the structured extraction. I read
Fig 11-2/11-3/11-4 and §11.1's 8 ordered points and encoded the **relational**
topology (pin-relative zones + adjacencies — portable across footprint rotation),
NOT absolute mm. Headline structure:

- **PMID** caps on the PMID edge, **stacked outward** (decouple inner, bulk
  outboard), grounds to the GND pin by the **shortest same-layer copper** (pt 1).
- **VBUS / REGN / BAT** caps each on their pin's edge, grounds **via'd to the
  inner PGND plane** (pts 3-4).
- **SYS** output caps **grouped together** at the SYS pin (pt 2).
- ⭐ **Inductor placed WITH the SYS caps** — its output (SYS) pin **abuts the
  SYS-cap + terminals**; its SW terminal **via'd down** to a wide inner SW trace
  so the top SW node stays small (pt 5).
- ⭐ **CBTST on the BACK side**, via'd to BTST/SW (pt 6).
- **PGND** = all-ground inner layers returning to the IC GND pin through a **via
  field under the thermal pad**; per-cap return vias realise pts 2-4.
- **Channels**: groups are **spaced** to leave routing escapes off the QFN — the
  figure is routable *because* it's zoned with gaps, not a tight ring.

### Diagnostic — our placement vs the golden model
Grounded in the genuine RYK pin edges (computed from the placed board):

| datasheet intent | our pin-local ring | |
|---|---|---|
| per-pin edge zoning (PMID/VBUS top, REGN left, SYS/BAT bottom) | matches | ✓ |
| CPMID decouple-before-bulk ordering | matches (T2c) | ✓ |
| inductor abuts SYS caps (pt 5) | L1 laned ~5.8 mm out, alone | ✗ |
| SYS caps grouped at SYS pin | split (one bottom, one right) | ✗ |
| CBTST backside (pt 6) | flung ~6 mm to a free edge | ✗ |
| channels for routability | packed 3-4 mm, no escapes | ✗ |

The misses are **exactly** what blocks routing (Part 1) — so the golden model
isn't cosmetic; closing it (group SYS + inductor, BTST backside, channel spacing)
is what makes the board **routable**, which is the electrical outcome we grade.

### How it's meant to be used (anti-Goodhart)
The golden model is a **diagnostic + placement seed**, never a fitness function.
Optimising figure/pixel similarity is the trap the project forbids. The path:
seed a **domain-zoned placement** from the golden zones (inductor-with-SYS, BTST
backside, group multi-cap nets, channel spacing) → legalise deterministically with
the placer → re-run the wire-up → grade on **routability + loop area** (the
electrical truth). The golden topology is the *hypothesis*; the route + graders
are the *test*.

## Part 3 — the board WIRES UP (and a measurement correction)

**Result: the genuine BQ wires up fully — 0 unconnected, 0 DRC errors — on both
4 layers and 6 layers.** Pipeline: build → per-cap GND return vias + SW via →
Freerouting (jdk25) → `refill_zones`.

| board | layers | unconnected | DRC errors |
|---|---|---|---|
| `bq.routed3` | **4** (GND planes In2+B, F.Cu pours stripped) | **0** | **0** (2 cosmetic warns) |
| `bq.bcu3.0.routed` | 4 (single B.Cu GND plane) | 0 | 0 |
| `bq.six.routed` | **6** (GND planes In2+B, F.Cu+In3 stripped) | **0** | **0** (3 cosmetic warns) |
| `bq.routed` | 4 (all recipe pours, F.Cu SYS flood) | 0 | 1 `starved_thermal` |

⚠ **Correction — I cried wolf on a "routing wall."** My intermediate analysis
claimed 8-18 "ratsnest" and a 4-layer routability ceiling. That was **wrong** — a
measurement artifact. I was reading `pcbnew … GetConnectivity().GetUnconnectedCount()`
on a freshly-loaded board, which **does not credit pads connected through a filled
copper plane** (and needs an explicit zone-fill/connectivity pass). The genuine
ground-1 GND net (8 pads) all connect through the **filled PGND plane** + the
return vias — so KiCad's *authoritative* check (`kicad-cli pcb drc`,
`unconnected_items`) reports **0**, while my pcbnew read reported ~18. **kicad-cli
DRC is the manufacturability oracle; pcbnew's raw ratsnest count is not.** (This is
the *third* counting mistake this thread — after the `(segment ` regex and the
stale-connectivity read. Lesson, now internalised: verify routing/connectivity with
`kicad-cli pcb drc`, never a hand-rolled count.)

So there is **no 4-layer wall**: `bq.routed3` — the *first* clean 4-layer board —
was already fully wired. The board needs the **GND plane(s) + per-cap return vias**
(stripping *all* planes routes GND as a trace mesh → 0 unconnected but introduces
shorts/clearance errors); with a plane it is clean.

**6-layer (the chosen path) is delivered and is the more datasheet-faithful
stack** — 2 PGND planes + 4 signal layers coexist (the datasheet's Top / PGND-inner
/ signal-inner / PGND-bottom concept), 0 unconnected, 0 errors. Renders:
`renders/phase17_session9_wired_20260608/bq_6layer_wired_{top,allcu}_20260608.png`
(most routing rides the inner signal layers; the all-copper view is dominated by
the GND plane fill). Scripts: `scratch/s9_sixlayer_20260608.py`,
`scratch/s9_wireup3_20260608.py`.

## Honest residuals (cosmetic / fidelity, not connectivity)
- **2 `isolated_copper` + 1 `silk_overlap` warnings** on the 6-layer board — small
  floating GND-pour fragments + a silk text overlap; cosmetic, not errors. Worth a
  cleanup pass (tie or remove the fragments) but not blocking.
- **Topology is still the compact ring**, not the golden zoning. The board is
  *wired* and *clean*, but doesn't yet realise the Fig 11-2 relationships
  (inductor-with-SYS, grouped SYS, BTST-backside). Those remain the
  fidelity follow-up (the golden-zones placement) — now decoupled from routability,
  which is solved.

## Next
1. ✅ **DONE — landed the 6-layer wired board** as a freerouting-marked
   acceptance test (`test_genuine_6layer_board_wires_up`): 0 unconnected (asserted
   via `kicad-cli pcb drc`, the right oracle) + DRC error-clean. Commit `a097fad`.
2. ✅ **DONE — golden-zones placement, inductor-with-SYS (§11 pt 5).**
3. Clean up the 2 isolated-copper fragments (open).

## Part 4 — golden-zones placement: inductor-with-SYS (§11 pt 5)

The Fig 11-2 relationship the pin-local ring most clearly missed: **the inductor
belongs with the SYS output caps, not alone at the SW pin.** Implemented as the
`bq25622_golden` library recipe — identical to `bq25622` except the **inductor
companion anchors by `net_role: SYS`** (not SW), so it joins the SYS-cap cluster on
the SYS pin via the existing edge-ring packer. No schema/placer change needed — the
inductor *is* on SYS, so the existing pin-anchor + role-prefix machinery places it
there; the SW node is still handled by the `wide_net SW` inner-layer drop.

**Graded by the new `inductor_to_output_mm` metric** (the deferred T2c pt-5 point):
nearest distance from the inductor's output-net pad to a SYS-cap pad — recipe-
agnostic (reads the inductor's SYS pad whether it's anchored to SW or SYS).
`compare_grades` reports `inductor_adjacency_improved`.

**Measured:** default (inductor@SW) **9.17 mm** → golden (inductor@SYS) **2.50 mm**
(3.7× closer, datasheet-adjacent). The golden board stays **DRC error-clean** and
its **input hot loop still wins** (the inductor move doesn't disturb the PMID loop).
Default `bq25622` is **untouched** (byte-identical; the 87-test recipe suite stays
green). Test: `test_golden_recipe_places_inductor_with_sys_caps`. Render:
`renders/phase17_session9_wired_20260608/bq_golden_inductor_vs_default_20260608.png`
(L1/2.2 µH moves from the top SW pin to the bottom SYS-cap cluster).

**Grouped-SYS falls out** (C-SYS1/2 + L1 now share the SYS pin).

## Part 5 — BTST boot cap on the BACK side (§11 pt 6)

The last golden zone (the standing T1c deferral). The datasheet places CBTST on
the opposite side, via'd to the BTST/SW pins. Implemented as an **opt-in placer
flag** `BoardPlacerConfig.backside_opposite` (default **off** ⇒ a `side="opposite"`
companion stays near-side front, so the shipped recipes are byte-identical). With
it on, the boot cap lands on **B.Cu**:

- **Emitter** (`pcb_writer`): a part on a back layer emits its SMD pads on
  `"B.Cu" "B.Mask" "B.Paste"` (KiCad's flip representation, verified against a
  pcbnew `Flip`) + silk/fab on `B.SilkS`/`B.Fab` with `(justify mirror)` (clears
  `nonmirrored_text_on_back_layer`). Pad-local offsets stay as-is — an MLCC is
  symmetric, so the flip's x-mirror only swaps pad 1↔2 (the net assignment handles
  that), and the world positions stay consistent with `analysis.pdn._parse_pads`
  (verified: pcbnew `GetPosition` == `_parse_pads` for a flipped footprint, so the
  **grader needs no change**).
- **Placer** (`board_placer`): `place_board` collects the opposite-side anchor
  refs into `BoardPlacement.backside_refs`; `apply_to` sets their `layer="B.Cu"`.
- **Front emission is byte-identical** (the front branch is unchanged string-for-
  string; the 70-test genuine+recipe suite + 45-test emission suite stay green).

**Measured:** the BTST cap emits on B.Cu, pads on back copper/mask/paste, mirrored
silk, **DRC error-clean** (the `nonmirrored_text` warning is cleared). Tests:
`test_btst_cap_backside_is_opt_in` (off ⇒ front), `test_btst_cap_emits_on_back_layer`
(on ⇒ B.Cu + back pads + DRC-clean). Render:
`renders/phase17_session9_wired_20260608/bq_fidelity_backside_C8_20260608.png`
(C8/100 nF on the back GND plane, text mirrored, via'd up).

⚠ **Honest bound:** the cap lands on the back at its *packed 2-D position* (near
the BTST pin edge), not directly *under* the IC — true under-the-IC backside needs
**layer-aware legalization** (the 2-D legalizer currently keeps it clear of the
IC's front courtyard). That's the residual; the electrical intent (boot cap on the
back, via'd to BTST/SW, top-side space freed) is met.

## ⭐ Capstone — all three golden zones compose into a wired board
`test_fidelity_board_wires_up` (freerouting): **golden recipe (inductor-with-SYS,
pt 5) + BTST cap on the back (pt 6) + 6-layer stack** → **0 unconnected, 0 DRC
errors**. A datasheet-fidelity *and* fully-routed genuine BQ25622, reachable from
named artifacts (`bq25622_golden` + `BoardPlacerConfig(backside_opposite=True)` +
the wire-up pipeline).
