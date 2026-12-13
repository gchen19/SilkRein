# tps65263 routing residual — characterization + dead-lever log (2026-06-29)

**Context:** the role-aware spoke (`design/rank_wrapping_2026-06-29.md`) is
routability-NEUTRAL by FR ground truth — RELAX cram and SPOKE both leave **13
unrouted** on a quiet-box FR 2.2.4 route (`route_nets=["*","!GND"]`). The
13-residual is the actual tps65263 routing frontier and is **placement-
independent** (same 13 for cram + spoke). This doc characterizes it and logs
which remediation levers were tried and FAILED, so the next session starts past
the dead ends.

## The 13 residual (routed SPOKE, KiCad `unconnected_items`)

| net(s) | shape | kind |
|---|---|---|
| LX1, LX3 | `Track [LXn] …; Pad [LXn] of U1` — FR routed the track but stopped short of the IC pad | wide power-net IC-pad **escape** |
| VIN ×3 | pad 12↔13 of U1 not joined; track stops 0.08 mm short | wide power-net escape |
| VOUT3, VOUT1 | track stops short of U1 pad / R1↔U1 not joined | wide power-net escape |
| COMP1 (R7), COMP2 (R8) | `Pad [COMPn] of U1; Pad of Rn` — **no track at all** | signal companion→pin |
| SS1 (C11), SS2 (C12) | no track | signal companion→pin |
| BST3 (C10) | no track | boot companion→pin |
| GND (R4) | track stops 0.78 mm short | local GND attach |

So ~5–6 are **wide power-net escapes** (the track can't make the final
fine-pitch attachment to the IC pad) and ~6 are **signal companion→pin** runs FR
never starts (COMP/SS/BST/FB — the pin's corridor is walled by the power traces
FR lays first). KRT `diagnose_routability` reports **0 failed** on this placement
— it finds a path FR's actual route doesn't take (KRT routes differently; FR is
ground truth).

## Dead levers (measured on the role-aware spoke, FR 2.2.4, quiet box)

| lever | result | verdict |
|---|---|---|
| `wide_net_escapes=True` | **13 → 29 unrouted, +7 shorting / +6 clearance / +39 mask-bridge** | REGRESSES — the BQ-tuned dogbone escapes collide on the QFN-32 spoke geometry |
| `wide_net_escapes + inner_links` | 13 → 29, +9 shorting | REGRESSES (worse) |
| `pin_escape_stubs` | not run — docstring says measured NEGATIVE (crowds corridors, bq 7→8) | SKIP |

`inner_links` is also a no-op-by-config for tps65263: its `wide_nets`
(LX/VOUT/PVIN) carry **no `inner_link`/`inner_layer` flag**, so
`generate_inner_links` stamps nothing for it (it acts only on declared inner-link
nets + IC GND pads). The +shorts above came from `wide_net_escapes` alone.

## Why the BQ levers don't transfer

They were tuned on the BQ25622 WQFN-HR (0.4 mm pitch, opposing inner rows, a very
specific via-corridor geometry). tps65263 is a QFN-32 (~0.5 mm pitch) with a
fundamentally different pad map and the **spoke's** companion ring around it. The
escapes stamp `(type fix)` copper sized/placed for the BQ corridors; on tps65263
that copper lands on/near other pads → the shorts. Closing the residual needs
tps65263-specific escape geometry, DRC-oracle-filtered against the spoke (the same
fill-aware sequential probe the BQ inner-links use), i.e. genuine new work — the
"multi-session, gold-board's-job" research the recipe `_multi_rail_note` flagged.

## Signal companion→pin — FIXED at the recipe (the placement angle paid off)

Root cause was NOT orientation or congestion — it was a **wrong-edge hint** in
`library/tps65263.json`. Channel 3 correctly hints its FB3/COMP3/SS3 to **S**
(with the rest of the channel); channels 1 & 2 hinted FB/COMP/SS to **N** while
their IC pins sit on the **E**/**W** edges → the companions packed 5–8 mm from
their own pins (COMP1 5.22, COMP2 6.63, VOUT1/FB1 7.30 mm) and FR never started
the run. The design doc's risk-note #3 predicted exactly this.

**Fix:** re-hint ch1's FB1/COMP1/SS1 → **E**, ch2's FB2/COMP2/SS2 → **W**
(matching channel 3's working pattern). The signal resistors snap to their pins
(COMP1 5.22→**2.08**, COMP2 6.63→**2.05**, FB1 7.30→**1.68** mm); rank-wrapping
absorbs the now-fuller power edges (the synergy the doc flagged — "2-D ranking is
required regardless"). Measured FR residual **13 → 11** (stable ×3, DRC clean);
COMP2/SS1/SS2/BST3 now route. 37 tps65263-touching tests still pass
(pad-short/silk/phase-11). Recipe-scoped — only tps65263 changes.

## Wide power-net escapes — FIXED via targeted via-in-pad (11 → 6, 2026-06-29 PM)

The dead-lever analysis below (`wide_net_escapes` REGRESSES 13→29 +7 shorts) sent
the next session looking for *new* escape geometry. The fix turned out to be an
**existing** lever applied to the right nets: `via_in_pad_fanout="wide"` — a
DRC-filtered through-via centred in each **wide-net** IC pad (LX/VIN/VOUT). Unlike
the dogleg `wide_net_escapes` (no DRC filter → shorts on the QFN-32 spoke), the
via-in-pad's hole-to-hole DRC filter (`generate_via_in_pad_fanout` →
`_drc_filter_return_vias`) keeps every via clean by construction, and the via drops
each wide pad off the boxed F.Cu pin ring onto a free layer so FR finishes the
fine-pitch attachment it otherwise leaves short.

- **Measured (real Freerouting, gallery 4-layer route, ×3, quiet-enough box):**
  baseline **11 / 11 / 11** DRC-clean → wide-vip **6 / 6 / 6** DRC-clean. Stable,
  **−45%**. 13 vias stamped (od 0.30 / drill 0.15 mm) across the 7 wide nets.
- **Why not "plane" mode:** tps65263's recipe declares its own `pour_specs`, which
  *take precedence* over the default 4-layer power-plane pour (`pcb_writer.py:3682`)
  — so **only GND is poured**, no VIN/VOUT plane to tap. `via_in_pad_fanout="plane"`
  stamped 0 vias → measured no-op (11/11/11). The wide nets need their *own* pad to
  drop to a free layer, which `"wide"` mode does.
- **Scoped to the wide nets ONLY.** Extending to companions / all IC pads fragments
  the route and displaces FR (the same lesson `generate_gate_escape_vias` records for
  tps59124 — companion via-in-pad made it WORSE).
- **Gate:** `_route_plan` sets `via_in_pad_fanout="wide"` only when
  `rec._multi_rail_note` (alongside `rank_wrap_overflow`), so single-rail bucks +
  every gold stay byte-identical. New `"wide"` mode in
  `_stamp_recipe_via_in_pad_fanout` targets `bound.wide_nets`. Tests:
  `test_vip_wide_escape.py` (3) + 45 placer/pad-short/silk/datasheet-placement green.

## ⚠ Manufacturability caveat — the wide-vip vias are microvia-class (HDI) (2026-06-29 PM)

Honest DRC accounting (the `_vip_wide_validate` harness originally counted only
shorting/clearance/mask-bridge → mislabeled the board "clean"): the via-in-pad
escape stamps vias at **0.30 mm Ø / 0.15 mm drill** (`generate_via_in_pad_fanout`
floor), which is **microvia-class** geometry. Against the `jlcpcb_4layer` standard-
via profile (min via Ø 0.60 / drill 0.30 / annular 0.13 mm) each via fires
`annular_width` (0.075 vs 0.10 mm) + `drill_out_of_range` + `via_diameter` → **13
vias × 3 = 39 DRC errors** on the wide-vip board (and the same class on tps59124's
gate-escape — see `corpus_floor_recon_2026-06-29.md`, the 12-via cluster). The
`_drc_filter_return_vias` oracle only filters clearance/short/mask-bridge, so it
passes these through. **This is intrinsic to the via-in-pad escape mechanism** — at
0.5 mm pitch a fab-legal 0.60 mm via shorts the neighbour, which is *why* the lever
uses microvia geometry. So the wide-vip win (and the pre-existing tps59124 gate-
escape) **assume an HDI / microvia-capable process** that the `jlcpcb_4layer`
profile doesn't model. OPEN DECISION (user's fab-capability call): (a) stamp as
`(type micro)` + model microvia rules in the profile (JLC offers microvias at
extra cost); (b) accept + document "requires HDI"; (c) reconsider the escape. The
routing win (11→6→5 unrouted) is real *given* the vias; their manufacturability is
the separate open question.

## Signal companion→pin — ch3 RE-HINT (6 → 5, the ch1/ch2 fix finished) (2026-06-29 PM)

The earlier re-hint fixed ch1/ch2 but this doc **wrongly claimed "Channel 3
correctly hints its FB3/COMP3/SS3 to S"**. It does not: ch3's SS3/COMP3/FB3 pins
(17/18/19) sit on the **same E edge as ch1's** signal pins (pins 17-24 are one QFN
edge), NOT on ch3's S power edge. Hinting the ch3 *signals* to S walled COMP3/FB3
behind the S power pads + the new wide-vip vias → FR never started them. Fix:
re-hint **FB3/COMP3/SS3 → E** (signals only; ch3's PVIN3/LX3/BST3/VOUT3-cap power
stay S near the switching pins). Measured FR (×3, stable): **6 → 5 unrouted**,
closing COMP1 + COMP3 + FB3. The E edge is now fuller (ch1+ch3 signals + both
VOUTs) so rank-wrap pushes them outboard, surfacing VOUT1/VOUT3 + an SCL residual —
a net −1 (the signal class closed; the wide-net escape class is the new frontier).
Gold-safe (recipe-scoped; 20 placer/silk/pad-short tests green).

## EPAD thermal via field — residual 5 → 2 (2026-06-30)

The dominant remaining residual after the ch3 re-hint included a **GND** unconnected
(U1 pad 33 EPAD ↔ pad 4 AGND). Root cause: the QFN-32 exposed thermal pad (EPAD, pin
33) is GND-only and was **isolated from the B.Cu GND plane** — the gallery build never
stamped the datasheet-mandated under-IC via field (recipe `_thermal_note`: vias
"directly under the device" for the EPAD→ground thermal path). Since the route excludes
GND (`!GND`, GND rides the pour), an un-via'd EPAD reads unconnected to AGND.

Fix: enable `thermal_via_field=True` (multi-rail-gated in `_route_plan`) — a DRC-filtered
under-IC GND via grid (standard 0.6/0.3 vias, fab-legal, independent of the HDI microvia
work). Measured FR ×3 (stable): **5 → 2 unrouted, DRC clean, viaSpec(HDI)=none**. The
via field closed GND (EPAD→plane) **plus** FB3 and one VOUT3 (tying the EPAD to the plane
freed routing room). Full arc: **13 → 11 → 6 → 5 → 2.**

### Remaining 2 (VOUT1, VOUT3 — last-mm via-stubs)
- **VOUT1:** FR routed an F.Cu stub 0.72 mm short of its F.Cu↔In1.Cu microvia — a
  same-layer (F.Cu) completion gap FR didn't finish.
- **VOUT3:** FR routed the track on **B.Cu**, but the wide-vip microvia spans
  F.Cu↔In1.Cu and **cannot reach B.Cu** — a layer mismatch the microvia change
  introduced (the old through-via reached B.Cu). The escape got VOUT3 off the F.Cu ring
  but FR chose B.Cu for the run; closing it needs either steering FR to In1 or a via that
  reaches B.Cu (which reintroduces the manufacturability question). Both are marginal
  FR-internal/placement-bound gaps — the genuine tail.

## (Superseded) Remaining 5 (the residual after ch3 re-hint)

| net(s) | shape | kind |
|---|---|---|
| VOUT1 | R1.1↔via + track 1.5 mm short | wide-net via-stub (R1 FB divider walls the path) |
| VOUT3 | R5.1↔via + L3↔via | wide-net via-stub (companion is S, only clean escape is E) |
| SCL | R11↔U1 pad 3, no track | I2C pull-up run (newly surfaced by E crowding) |

The VOUT via-stubs were investigated FR-free (agent): the via sits exactly on the
pad (0-length pad→via stub is a no-op); straight companion stubs are walled
(R1's FB1 pad sits on the VOUT1 line); the only DRC-clean escape heading is due-E,
0.6–1.4 mm clean. A DRC-direction-swept fixed escape stub is a *candidate* but
marginal + FR-uncertain, and the real root cause is placement (R1/R5 jammed on the
E edge). Deferred behind the via-spec (HDI) decision, since the vias are central.

## (Superseded) Remaining 6 (the residual after wide-vip)

| net(s) | shape | kind |
|---|---|---|
| VOUT1, VOUT3 | track stops short of the wide-net via (via placed, stub unfinished) | wide-net via stub |
| COMP1 (R7), COMP3 (R9) | `Pad COMPn of U1; Pad of Rn` — no track | signal companion→pin |
| FB3 | track stops 1.0 mm short of U1 pad 19 | signal companion→pin |
| GND (R4) | track 0.27 mm short + dangling via | local GND attach |

So the wide-vip closed LX1/LX3, VIN, and one VOUT outright; 2 VOUT nets are now
*partial* (the via lands but FR doesn't finish the short stub to it), and the
residual is otherwise the COMP/FB signal companion→pin runs (same class the recipe
re-hint already halved) + a local GND attach. The next angle is those partial VOUT
stubs (a short fixed stub from pad→via?) and the COMP/FB companion runs.

## (Historical) Remaining 11 — the frontier BEFORE wide-vip

The residual is now mostly the **wide power-net IC-pad escapes** (LX1/LX3,
VIN, VOUT1/2/3) plus a few FR routing-order quirks (COMP1 still opens despite
2 mm; FB3/V7V shuffle run-to-run). KRT now flags LX3/VOUT3 placement-bound (the
fuller E/W edges cost a little power-escape room — a fair trade for the signal
nets). Closing these still needs tps65263-specific escape geometry (the BQ levers
regress — see below); that is the multi-session routing research.

## Tractable next angles (for a future session)

1. ~~Signal companion→pin~~ — **DONE** (recipe re-hint above).
2. **SS caps still ~6 mm out** (role `decouple` → rank 1 on the fuller edges).
   Minor; the SS net is GND-side, less route-critical than FB/COMP. Could bump
   `SSn` to a higher rank priority or its own edge if it ever blocks.
2. **Wide power-net escapes (LX/VIN/VOUT).** A tps65263-specific
   `wide_net_escapes` geometry — narrower stub, DRC-filtered against the spoke
   companions — instead of the BQ dogbone. Validate each candidate by the
   full build→route→refill→count loop (a stamp-clean probe is blind to router
   displacement — the session-14 BQ lesson).
3. Re-confirm the 13 is stable across FR seeds/jar (1.9.0 vs 2.2.4) before
   investing — FR 1.9.0 routes some dense nets 2.2.4 refuses (skill).

## Standing lesson
The off-the-shelf routing-remediation flags are **per-package-tuned** and
REGRESS a new package — never enable them blind. Measure each on the target
board's full route; a flag that closed the BQ residual opened 7 shorts here.
