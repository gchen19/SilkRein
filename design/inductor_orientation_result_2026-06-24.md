# Result: inductor-orientation / output-cap clustering lever

**Date:** 2026-06-24 · **Branch:** pcb-pipeline-dev
**Driver:** max38641's inductor connection won't route. Prior result
(`backside_relocation_result_2026-06-24.md`) found the residual is the inductor's
VOUT pad facing AWAY from the output cluster — an orientation/placement problem,
not back-side. This is that lever.

## Root cause (from the render)

The placer put L1 left of U1 (SW pad → U1.SW, good) but its VOUT pad pointed
further LEFT (x≈143.7) while the output caps C2/C3 sat on the RIGHT of the IC
(x≈152.6) — because the recipe binder anchors output caps to the IC's **VOUT
(sense) pin** (pin 5), not to the inductor. So VOUT had to cross the whole board
(~9 mm past the IC): the unroutable net.

## The fix (shipped, flag-gated, default OFF)

`BoardPlacerConfig.cluster_output_caps` / `build_project(cluster_output_caps=True)`
extends the existing `_place_output_cap_row` (previously gated to the `tight_decaps`
golds) to **re-claim a buck's output/bulk caps from the IC VOUT pin to the inductor
output pad**, laying them as a row at the inductor output. Result: a local
SW→L→VOUT→Cout chain — C2/C3 now sit at the inductor (x≈143–144, beside L1.VOUT),
the output node is compact, and the IC's VOUT *sense* pin taps in.

Verified (render `renders/pcb/2026-06-24/inductor-orient/`): the output caps move
from the IC's far side to the inductor; the board is the correct buck topology.
Golds byte-identical with the flag off (64 placement/corpus tests green); new test
`test_cluster_output_caps_groups_at_inductor`.

## Honest routing outcome — topology fixed, route NOT fully closed

| build | VOUT failure | unrouted |
|---|---|---|
| cluster OFF | L1.VOUT → cluster, ~9 mm **board crossing** | 1 (deterministic) |
| cluster ON  | L1.VOUT → cluster, **2.64 mm LOCAL hop** | 1 (deterministic) |

The lever transforms the failure from an intractable full-board crossing into a
tight LOCAL fan-out at the inductor's large 1206 VOUT pad — but Freerouting still
cannot close that last hop on this dense **2-layer** board (the perpendicular cap
row pinches the inductor pad's escape; widening the inductor→cap gap made it WORSE
— 2 unrouted — and `fanout_prepass` didn't help). So the count is unchanged (1),
but the NATURE of the residual is now a **router fan-out / escape** problem on the
inductor pad, not a placement one.

## Meta-conclusion across all three levers

max38641 has now been pushed by three levers — compactness metric, back-side
relocation, inductor-orientation — and still routes to **1 unrouted**. The
remaining obstacle is not placement: it is the **router's fan-out/escape on the
large inductor pad over a 4-member VOUT net on a 2-layer board** (the VOUT sense
pin is on the opposite side of the IC from the power node, and the 1206 pad is hard
to escape among the caps). The right next levers are router-side or stack-up:
1. **Inductor-pad fan-out / escape routing** (dogbone the 1206 VOUT pad before the
   global route — the KRT fanout work) — the direct fix for the residual hop.
2. **GND plane / 4-layer** — gives the VOUT sense + return room to cross.
3. Optionally an **in-line** output-cap chain (L1.VOUT→C2→C3 collinear) instead of
   the perpendicular row, so the first hop is a straight short trace.

`cluster_output_caps` is the correct placement and ships as the foundation; closing
max38641 to 0 is a router-fanout task, tracked here.

## Update — in-line chain + both-pads-short (2026-06-24)

Feedback: "the other inductor pad fails to get connected, and trace distances for
both pads to both terminals should be short." Verified the PLACEMENT meets the
short-trace requirement on both inductor pads (SW pad → U1.SW = 1.86 mm; VOUT pad →
nearest output cap = 1.89 mm) and switched the output-cap layout under
`cluster_output_caps` from a PERPENDICULAR row to an **IN-LINE collinear chain**
(`L1.VOUT → C2 → C3` along the SW→VOUT axis) so the inductor's large 1206 pad has a
straight escape and both connections are short AND direct — the classic
Cout—L—SWpin buck power chain (render `6_placement_inline.png`). Gated on the flag,
so the golds (perpendicular via the tight gate) stay byte-identical (70 tests
green).

The routing residual is UNCHANGED (still 1 unrouted, the inductor's VOUT-pad escape)
and is now conclusively router-side, confirmed against every lever:
- in-line shrinks the failing hop to 0.96 mm but FR still can't connect the pad;
- VOUT trace width (signal_taxonomy on/off) makes no difference;
- widening the inductor→cap gap makes it WORSE (2 unrouted);
- keeping the GND plane is far WORSE (24 unrouted — the gnd-stitch-via-dangling
  issue on a 2-layer build), so the stripped all-trace 2-layer (1) is the floor.

Conclusion stands: the inductor connection is now a correct, compact, short-trace
PLACEMENT; the last hop is a Freerouting fan-out/escape limit on the large inductor
pad over a congested 2-layer (no-plane) board. Next lever is router-side
(inductor-pad dogbone fan-out) or stack-up (4-layer / working GND plane), NOT
placement.
