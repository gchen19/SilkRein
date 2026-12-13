# Multi-rail buck routing — diagnosis + why a routing tweak can't close them

**Date:** 2026-06-25 · **Branch:** pcb-pipeline-dev
**Scope:** the four no-gold buck-gallery parts that route PARTIAL (after the
dogbone / sense-via work closed the single-rail bucks): tps59124 (dual-rail),
tps65263 (triple-rail, 33 companions), adp5052 (quad buck + LDO), tps546c23
(40-pin synchronous buck).

## The residual is the SAME on all four: fine-pitch IC pad escape

Built each on the gallery config (4-layer, GND + power planes, return/wide/sense
vias, cluster_output_caps) and routed. The unrouted nets are almost entirely the
**IC's own pins**, boxed inside a dense 28–48-pin pad ring (~0.4 mm pitch):

| part | unrouted | residual nets (all at the IC pad) |
|---|---|---|
| tps546c23 | 13 | GND, SW, VIN, VOUT, BOOT, AVIN, BP3, RT, SMB_ALERT |
| adp5052 | 13 | GND, PVIN1-5, SW3/4, BST1/2, FB1, VREG |
| tps59124 | 9 | GND, VBST1/2, DRVH1/2, DRVL2, V5IN, V5FILT, EN1 |
| tps65263 | 9 | GND, VIN, LX3, VOUT1-3, COMP3, BST1 |

`GND` is unrouted on **all four** — the IC's own GND pads never reach the GND
plane (`return_vias` only vias the *companion* gnd_stitch pads, not the IC pads).
KRT classifies BOOT/AVIN/BST/FB/DRV/EN/… as **placement-bound** (physically boxed).

## Levers tried (measured) — none close it, and here's why

1. **Cooperative route (FR routes, KRT finishes the congestion residuals)** —
   `cooperative_route`. Closed **0** nets on every board. KRT is a strictly worse
   router on dense boards (it can't escape the fine pitch either); locking FR's
   copper and handing it only the residuals didn't help.

2. **IC-plane-pad vias (generalise the sense via to every IC pad on a poured
   plane)** — marginal. A 0.6 mm via can't sit beside a 0.4 mm-pitch pad without
   shorting a neighbour, so the DRC oracle drops most candidates (tps546c23 kept
   9/16, adp5052 **2/8**). Best case tps65263 9→6; the others ≈ unchanged.

3. **Smaller via-in-pad (0.25 mm / 0.15 mm)** — keeps more vias (tps546c23 13/16)
   but the route only goes 13→10: the surviving vias close a few GND/power IC
   pads, yet the **non-plane signal pins** (BST/BOOT/RT/SMB_ALERT/COMP/FB/EN/DRV
   and the secondary rails) have no plane to via to AND can't trace out of the
   ring, so they stay.

**It is NOT a plane-count problem.** adp5052 already pours five planes
(GND, PVIN1/2, SW1/2) and still leaves 13 — because the binding constraint is the
*escape*, not the destination copper.

## Root constraint

Fine-pitch IC pad escape on a 4-layer stack:
- a via can't sit *beside* a 0.4 mm-pitch pad (shorts the neighbour), and
- the pin can't trace *out* of the ring (the neighbouring pins box it), and
- the secondary rails (PVIN3-5, VOUT2/3, …) have no plane to drop into (4 layers
  hold GND + one dominant power plane; the rest route as boxed traces).

The single-rail bucks (max38641 SOT-23-6, lt7826) close precisely because they
*don't* have this — few pins, easy escape — so the dogbone + sense-via machinery
is sufficient there.

## The real fixes (in impact order) — each a feature, not a tweak

1. **Via-in-pad fanout.** The standard fine-pitch QFN/BGA technique: a small
   filled/capped microvia *inside each IC pad*, escaping to an inner SIGNAL layer
   — no neighbour clearance needed because the via lives in the pad's own copper.
   Needs (a) emitter support for via-in-pad geometry + (b) a fab profile that
   permits it (JLCPCB via-in-pad is a premium process). Highest leverage: it
   escapes *every* pin, signal pins included, which the plane-via approach can't.

2. **6+ layers.** Inner signal layers for the rail traces + planes for more rails.
   Needs the pour/stackup logic to assign secondary rails to In3/In4.

3. **Placement.** qual is low (0.59–0.82); the multi-rail placer columns the
   companions ("output-cap column-march", "external-FET buck strings FETs into a
   1-D column") instead of clustering them at their IC pins. Tighter clusters
   shorten escapes and route more, independent of (1)/(2).

## Recommendation

Pursue **via-in-pad fanout** as the next build feature — it's the one lever that
attacks the actual constraint (escape) for *all* pin classes, and it generalises
the deterministic-via work already shipped (return / sense vias) from "beside the
pad" to "in the pad". The cooperative-route and plane-via paths are measured dead
for this part class and shouldn't be pursued further.

## UPDATE — via-in-pad fanout BUILT (`generate_via_in_pad_fanout`)

A small through via-IN-PAD (centred in the pad, sized to the fab floor,
DRC-filtered per-pad) escapes each pin off the boxed ring: plane pins to their
plane mid-via, signal pins to B.Cu. Opt-in build flag `via_in_pad_fanout`
(`"plane"` | `"full"`, default off / byte-identical). Measured FR-variance-bound
(full helps adp5052, fragments tps65263's VIN on some runs), so the gallery
applies it **best-of** — route {baseline, plane, full}, keep the fewest unrouted
(never a regression). Gallery result:

| part | baseline | best-of | variant |
|---|---|---|---|
| adp5052 (quad buck) | 13 | **7** | via-in-pad:full |
| tps59124 | 9 | **8** | via-in-pad:full |
| tps546c23 | 13 | **12** | via-in-pad:full |
| tps65263 | 9 | 9 | baseline (fanout didn't win this run) |

So via-in-pad fanout is a **real but FR-variance-bound** win — large on the
densest part (adp5052 −6), marginal/none elsewhere, safe via best-of. Full
closure of these parts still needs the remaining levers (6+ layers for the
secondary rails + multi-rail placement); the escape mechanism is no longer the
sole blocker. The signal pins that remain are the ones whose B.Cu escape FR can't
complete in the congested back-side — a router-strength limit, not an escape one.
