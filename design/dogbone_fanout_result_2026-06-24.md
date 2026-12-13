# Result: dogbone fan-out to planes — diagnosis (the plane machinery is the blocker)

**Date:** 2026-06-24 · **Branch:** pcb-pipeline-dev
**Goal:** close max38641's residual inductor VOUT-pad hop by fanning the power/return
pads out to PLANES (the mechanism the hand solar_charger layout uses), built on the
real 4-layer stack instead of the 2-layer no-plane gallery config.

## What the hand reference establishes (solar_charger U4 = MAX38641)

Confirmed from `solar_charger/solar_charger.kicad_pcb`: **4-layer**
(`F.Cu` power / `In1.Cu` signal / `In2.Cu` power / `B.Cu`), +3V0 and GND are
**poured** (4 GND zones, In2.Cu power plane, **266 vias**). The buck routes because
the power/return nets ESCAPE to planes through vias (the yellow via dogbones in the
screenshot): inductor LX→U4.LX short on the surface; +3V0 a wide trace/island down
to a COLUMN of output caps + U4.VOUT, backed by the plane; every GND pad vias to the
GND plane. So the route is a fan-out-to-plane, not an all-surface route.

## What I tested (and the blocker)

Built max38641 on a 4-layer stack with the existing plane/via machinery and routed:

| config | unrouted |
|---|---|
| 2-layer, stripped, in-line caps (prior best) | **1** |
| 4-layer + GND plane + power plane + return_vias + wide_net_vias | 12→7 |
| 4-layer + GND plane only (FR self-fans-out) | 5 |
| 4-layer + GND + power planes (FR self-fans-out) | 7 |

**Every plane build routed WORSE than the bare 2-layer.** Two failure modes seen:
1. **Pre-stamped vias leave orphan stubs** — `return_vias`/`wide_net_vias` stamp
   degenerate 0.0005 mm GND/VOUT track stubs that don't tie to the plane (the
   dangling-stitch bug at scale), so they read as unconnected.
2. **Poured planes interfere with FR** — even with NO pre-stamped vias (planes only,
   FR self-fans-out), the route is worse (5–7) than no plane (1). FR is not cleanly
   dropping the surface pads onto the poured copper.

So the dogbone fan-out is NOT a matter of enabling the existing features — the
**pour-emission + via-to-plane machinery is itself the blocker**: our pours/vias
make FR route worse, not better. That is the bug to fix before the hand layout's
plane-escape strategy is reproducible.

## What "fixing it" requires (next session — scoped)

1. **Clean pour→pad ties.** Verify the emitted +3V0/GND zones actually connect to
   their pads (thermal-relief spokes / direct) so FR sees the pad as already on the
   plane and only needs a via, not a full route. Today the pad may be isolated from
   the pour it sits on.
2. **Dogbone, not orphan stub.** Replace the degenerate-stub via stamping with a real
   pad→neck→via→plane dogbone: a short trace from the pad to a via whose location is
   INSIDE the plane pour, type-fixed so FR keeps it and routes the rest off-surface.
   Stamp it for the inductor +3V0 pad, the output-cap +3V0/GND pads, and IC GND.
3. **Validate the via lands in copper** (the BUG-C lesson generalized): never stamp a
   via where the target net isn't actually poured at that (x,y,layer).
4. Re-test against the 4-layer stack; target 0 unrouted matching the hand board.

No source changes shipped this turn — the existing machinery makes it worse, so
nothing was committed beyond this diagnosis. The placement work (in-line chain,
both inductor pads short) stands at `ccf527f`; closing the route is this plane/via
fix.
