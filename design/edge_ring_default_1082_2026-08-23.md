# SR-1082 — should `board_edge_clearance_mm` default ON? **No.**

**Date:** 2026-08-23 · **Issue:** SR-1082 · **Follows:** SR-1051 · **Epic:** SR-1009
· **Instrument:** `kicad_mcp/scripts/edge_ring_ab.py`

Lane E of `design/pcb_placement_kickoff_next_2026-08-22.md`. SR-1051 shipped
`autoroute(board_edge_clearance_mm=…)` opt-in and left the default a separate,
measured decision. This is that measurement. **The default stays OFF.**

## Why the obvious harness could not answer it

The kickoff pointed at `scripts/fr_residual_count.py`. That harness counts
`unconnected_items` and its own header calls the number
*"SHORT- and DRC-BLIND"* — while the edge ring's entire benefit is a **DRC error
class** (`copper_edge_clearance`). Residuals alone would have shown the ring's
cost and none of its benefit, i.e. argued against the flip for the wrong reason.
`edge_ring_ab.py` DRCs every routed board and counts violations **by type**.

Two other design points: the board is **built once** and both arms route that
same `.kicad_pcb`, so the delta is the ring and nothing else; and the arms are
**interleaved** (off, on, off, on…) so machine load drifts across both equally.
Arm is `FANOUT=0` FR-alone — the manufacturable one — and every row names it.

## Result

Three corpus boards, ×3 each. FR was deterministic throughout: every metric
collapsed to a single value across the three reps.

| board | arm | unconnected | **edge violations** | other DRC | vias | track mm |
|---|---|---|---|---|---|---|
| lt7826 | off | 1 | **0** | 1 `starved_thermal` | 17 | 56.61 |
| lt7826 | on | 1 | **0** | 1 `starved_thermal` | 17 | 56.61 |
| adp5052 | off | 8 | **0** | 0 | 196 | 131.04 |
| adp5052 | on | 8 | **0** | 0 | 196 | 130.95 |
| tps65263 | off | 3 | **0** | 0 | 110 | 283.99 |
| **tps65263** | **on** | **7** | **0** | 0 | 109 | **239.62** |

**The densest board loses four nets.** `tps65263` goes 3 → 7 unconnected with
the ring, deterministically, and its routed copper drops 44 mm — consistent with
four nets that simply stop being routed. The ring is a keep-out *wall*: it
removes the board perimeter as a routing channel, which is free on a board that
does not need the perimeter and expensive on one that does.

And on all three boards the ring bought **nothing**: zero `copper_edge_clearance`
violations with it OFF. On this corpus it is pure cost.

## The decision

**Default stays OFF.** A flip would regress the densest board in the corpus by
four nets to fix a defect that board does not have.

That is not a verdict against the option — the defect it fixes is real and
already pinned by a committed gate,
`test_edge_keepout_ring_clears_copper_edge_clearance`: on the SR-1051 repro board
(36×24 mm, two edge-anchored headers) the default arm lays 3 GND tracks inside
the 0.5 mm band on an edge-clean placement, and the ring clears them with 0
unconnected. Both facts are true at once, which is exactly why this is a
per-board switch and not a default.

**Set the ring when** the board puts copper near an edge — edge-anchored
connectors, decouplers snapped against a margin — i.e. when a route comes back
"0 unconnected" and DRC reds on `copper_edge_clearance`. **Do not set it** on a
dense multi-rail board whose perimeter is carrying nets. This guidance is now in
the `autoroute` docstring, where the caller deciding the flag will actually read
it (SR-1082's acceptance for a no-flip outcome).

## Defect found while measuring: the width is not the board's

`board_edge_clearance_mm` is whatever the caller passes. Nothing in the
`autoroute` path reads the board's own `copper_edge_clearance`, though SR-1051's
design said it should ("read it from the `.kicad_pro` `board_setup` when
present, else 0.5"). Consequences:

* boards this repo emits carry no explicit value, so KiCad's 0.5 applies and a
  0.5 ring matches them — the case that has been exercised so far;
* an imported board that sets 0.25 gets an over-wide ring (lost channel for
  nothing), and one that sets 1.0 gets an under-wide ring that **still reds**.

`diagnose_routability`/KRT already read `min_copper_edge_clearance` off the
board, so the pattern exists in-repo. Recorded in the docstring; worth its own
issue if anyone routes a board with a non-default edge rule.

## Reproduce

```
cd kicad_mcp
FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java FANOUT=0 \
  .venv/bin/python scripts/edge_ring_ab.py tps65263 3      # ~7 min
```
Raw rows: `kicad_mcp/scratchpad/edge_ring_1082/`.
