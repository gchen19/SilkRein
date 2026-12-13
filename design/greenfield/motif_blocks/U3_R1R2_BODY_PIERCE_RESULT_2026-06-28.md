# U3 R1/R2 body pierce — CLOSED (2026-06-28)

**Result:** U3 oracle lethal **1 → 0** (deterministic across hash seeds), cosmetic **13 → 9**.
Corpus total lethal **1 → 0**. Fix is a routing-template change (the `_route_leg_2d` **graze
approach**), NOT the placement relocation the prior diagnosis scoped — see "Why the diagnosis was
half-right" below.

## What the lethal actually was (corrected geometry)

The last U3 lethal (oracle winner `divider_lane=deepest, route_vconf=relocate,
lane_order=conflict_outer, route_legs=True`) was a `wire_through_body` on the **fb_divider's own
top tap R2 (5.23K)** — NOT a crossing of the ILIM pull R1. Exact geometry (geom frame):

- TS_BIAS net `Net-(R2-Pad1)` = U3.5 ↔ R2.1. Pin 5 (TS_BIAS) @ (143.51, 33.02).
- R2 vertical @ (106.68, 31.75); body y∈[29.21, 34.29]; **drive pad R2.1 @ (106.68, 27.94) — ABOVE
  its own body**. R1 (ILIM pull) body x∈[118.36, 120.4]; R1's leg runs at y=29.21 (not 30.48).
- `route_vconf=relocate` had already moved the lane so the leg no longer crosses R1. The ONLY
  residual pierce was the leg's **final vertical climb up R2's OWN body** to reach R2.1.

Root mechanism: `route_legs=True` routes this leg through `_route_leg_2d`, whose **lift template
always ends with a vertical drop at the port column** (`…(P[0], ya), P`). For a pad that sits
beyond its own body that drop threads the body — and R2's body is **exempted** from the obstacle
set because it is the block's own (`exclude_refs=blk.refs`), so the router never saw the pierce.

## The fix — a graze approach for perpendicular-offset pads

`_route_leg_2d` gained a **graze** mode, enabled only when a port pad sits perpendicular-offset
beyond its own block body (`_port_blocking_own_boxes` detects it — non-empty only for the
fb_divider top tap; empty for every normal IC-facing decap/pull pad):

1. The block's own offset body is re-introduced as an obstacle for **cleanliness** (so the
   pad-column drop is correctly rejected) but kept **out of span-bracketing** (so the lift still
   brackets only the FOREIGN span and its climb lane lands in the clear R1↔R2 gap, x=117.09 — not
   outside the whole own+foreign union, which would re-cross a neighbour's leg).
2. A **graze tail** ends the lift at `(far, P[1]) → P`: climb the cleared gap lane to the pad's
   own row, then run horizontally INTO the pad. Plus a graze-sweep fallback for the no-span case.

Final clean leg: `(143.51,33.02)→(121.67,33.02)→(121.67,30.48)→(117.09,30.48)→(117.09,27.94)
→(106.68,27.94)` — jogs around R1's body, climbs the gap, grazes into R2.1. Zero
touches/overlaps/crossings vs any foreign net (verified segment-by-segment).

## Why the prior diagnosis was half-right

`U3_R1R2_BODY_PIERCE_2026-06-27.md` concluded the lethal was **placement-bound** and that the
reverted routing foundation (own-bodies-as-obstacles + Z-approach) introduced 2 new lethals on the
dense edge. That was true **of the blunt version** — making own-bodies global obstacles widened the
lift bracket so the climb column jumped right of R1 and crossed R1's leg. The working version keeps
own-bodies out of the span (gap-preserving) and only grazes the one offset pad. The edge is dense
but NOT unroutable for this specific leg; the placement relocation (relocator block-slot search) is
no longer needed to close THIS lethal.

## Validation

- **U3 oracle**: `(0,0,5,9)` deterministic across PYTHONHASHSEED 0/1/2/unset (geometry identical).
  Corpus oracle eval: corpus lethal `1→0`, U2/U5 unchanged (0), U4 unchanged.
- **Floor gates**: `oracle_floor` SEMANTIC FLOOR OK (`leg_through_sibling_body: 0` all clusters);
  `erc_floor` OK (no connectivity regression, clusters broken 0/4).
- **Byte-identity**: DEFAULT strategy byte-identical for ALL clusters; `route_legs=True`
  byte-identical for U2/U4/U5 — **only U3 changes** (the intended fix). The graze fires solely on
  the fb_divider offset pad, so all other legs route exactly as before.
- Renders: `kicad_mcp/renders/schematic/2026-06-27/greenfield-session12-review-annotated/`
  (U3_oracle clean / 0 marked).

## Detector false-negative fix (`boundary_score.py`) — user-flagged, same session

The user noted the renders had FALSE NEGATIVES: wires slicing through resistor/cap bodies that
weren't flagged. Confirmed: `_wire_is_body_stub` demoted ANY wire reaching a body's own pin to
cosmetic `structural_pin_label` (the multi-pin-IC rationale: a chip's pin-to-pin internal wire
legitimately crosses its body region). It over-applied to **compact 2-pin passives**, whose pins
sit OUTSIDE their body bbox — so a wire with interior run is threading the body, not connecting.
Evidence: U3's DEFAULT build cuts through R2 (5.23k) and R8; only R1 (a foreign cut) was flagged
(1 of 5 real cuts).

**Fix:** a compact-passive guard — body SIZE is the discriminator (`max(bbox dim) > 7 mm` ⇒
IC/connector ⇒ keep the downgrade; ≤7 mm ⇒ compact passive). Pin-count is NOT usable
(`_iter_pins_on_body` geometrically mis-assigns a neighbour's pin to a small passive; synthetic
pools carry no pin tally). For a compact body, demote ONLY when the matched pin is INSIDE the bbox
(a wire reaching a pin recessed in a loose rotated-LED graphic margin); a pin OUTSIDE the bbox
means the wire threads the body → stays HARD/LETHAL.

**Validation (production scorer — blast radius checked):**
- U3 default: 1 → 5 `wire_through_body` flagged (the real R cuts). LEDs stay demoted (recess).
- **0/34 golden fixtures change** their wire_through_body / structural_pin_label / lex counts —
  the goldens are well-formed (no passive-cuts), so the scorecard gate is unaffected.
- `test_boundary_score.py` + `test_wire_on_body_emit_block.py` (77) + `test_coupled_mirror.py`
  (20) all pass; 2 new regression tests added (compact-passive cut → HARD; recessed-pin → cosmetic).
- U3 ORACLE (graze fix) is still genuinely 0 lethal UNDER the stricter detector — not a blind spot.
- ⚠ The greenfield **toy** fixture gate now FAILs: 2 real wire_through_body surfaced (previously
  hidden) — a follow-on geometry fix for the toy build, not a detector bug.
- ⚠ Full `sch_gd_gate_train.sh` (~55 min) not run end-to-end; the golden-count diff (the scorecard
  test's core) is provably 0-change, which is the gate's main risk.

## Residual corpus items (for review)

- **U4_oracle = 1 `inter_net_wire_crossing`** near the MAX38641 OUT/RSEL node (170.18, 95.25).
  PRE-EXISTING and unrelated (byte-identity proves U4 unchanged): the oracle picks a 1-lethal
  strategy over U4's own clean default (`U4_default = (0,0,2,9)`, 0 marked). The backstop only
  catches netlist breaks, not lethal-vs-default regressions — an oracle-selection gap worth a
  "never ship worse than default" guard.
- **W6 `cluster_bbox_overlap` seam** (×4) — still the only structural HARD class corpus-wide.
- **C2/C3 → PMID decap fanout** — user-flagged decap-motif gap (parallel bank, not a fanout).
