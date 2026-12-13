# sch_gd Layer-1 geometry: determinism and regularity

**Date:** 2026-08-03
**Epic:** SR-710 (coordination only — these are quality items, not flip blockers)
**Issues:** SR-827, SR-828, SR-829, SR-830, SR-831, SR-832

## Why this exists

A 3.3 V LDO board was built as a control experiment: a complete KiCad 10 project
authored with nothing but `kicad-cli`, KiCad's stock libraries, and the Python
standard library — no SilkRoute. ERC 0/0, DRC 0, schematic-parity 0.

Its schematic came out **visibly cleaner than sch_gd's output on comparable
structure**: exactly collinear power rail, uniform column pitch, zero boundary
crossings, every ground a short local drop. That is worth understanding, because
the hand build had no optimiser, no scorer, and no search.

This document records what the hand build did differently, what `solve_layout`
does instead (measured, not assumed), and what to change.

## What the hand-authored schematic actually did

No coordinate was searched. Every one was assigned from three declared
constants:

```python
RAIL  = g(70)      # the one row every rail tap shares
CAP_Y = g(73)      # centre of every vertical shunt passive
GND_Y = g(81)      # where every local GND glyph lines up
```

Parts got columns in electrical order. Shunt elements got one uniform motif:
top pin lands *exactly* on `RAIL`, drop to `GND_Y`, local ground glyph. The rail
was split into segments at every tap so each connection is a wire **endpoint**
rather than a wire passing over a pin.

Three properties followed **by construction**:

| property | how it was obtained |
|---|---|
| exact collinearity | all rail taps assigned the same `RAIL` constant |
| uniform pitch | columns are integer multiples of the 1.27 mm grid |
| no boundary crossings | no global ground net exists to route — each ground drops locally |

And correctness was an **assertion, not a score**:

```python
def check_grid(pt, what):        # raises at build time
def wire(self, a, b):            # refuses diagonals
```

Off-grid and diagonal geometry were *unrepresentable*, not penalised. The first
build produced 34 `endpoint_off_grid` ERC warnings; the fix was to make the
emitter refuse the geometry, after which the class cannot recur.

### The eyeball loop

Renders at two scales: full sheet at 3x for topology, then a 4x crop of the one
region under suspicion. This caught two defects — a rotated reference/value pair
colliding into "GRND1", and a footprint reference field flipping into its own
silkscreen at 180 degrees — that **ERC, DRC, the netlist and schematic-parity all
reported as clean**. Evidence for the render loop being non-optional, and an
argument for making some of what the eye catches measurable (SR-831).

## What sch_gd does instead

`solve_layout` (`layer1_geometry/placement.py`) is a pure-Python IPSep-CoLa
relaxation: alternate a spring/stress step with projection onto separation and
non-overlap constraints, 300 iterations plus an 80-iteration settle. Production
call site is `glue.py:1710`.

Regularity is therefore an *emergent* property of a force balance, never a
declared one. The measurements below are the consequence.

### Method

Probe imports `solve_layout` directly (read-only, no repo changes) and varies one
input property at a time. Source in the appendix; reproducible against
`kicad_mcp/authoring/sch_gd/layer1_geometry/placement.py` at `a1807d96`.

### Result 1 — declaration order changes the layout (SR-827, SR-828, SR-832)

One IC + 4 decaps + 1 resistor, seeded overlapping as a band seed leaves them.
Only the **declaration order** varies:

| metric | value |
|---|---|
| permutations tried | 720 |
| **distinct layouts produced** | **541** |
| worst positional delta vs canonical | **26.9 mm** |

In the worst permutation `U1` moves from `x = -12.12` to `x = +14.82` — the IC
ends up on the opposite side of its own decoupling caps.

Two independent causes:

**(a) Nets are modelled as chains in declaration order.** `glue.py:1678`:

```python
for i in range(len(refs) - 1):
    a, b = refs[i], refs[i + 1]
```

A net is a hyperedge with no inherent linear order; a 6-node GND net becomes a
path graph whose shape is JSON authoring order. The pathology is already
documented in-tree, immediately below the loop that causes it:

> "the high-fan-out GND net spreads decaps along the IC side — stranding a bypass
> cap far from its power pin (bq25622 C2 drifts to the bottom, then its VBUS
> collector rakes the pin stubs)"

The `decap_anchor` star-spring lever exists to counteract exactly this — a
compensating heuristic carrying a modelling error, which is why it needs its own
trigger, weight and tuning.

**(b) The non-overlap sweep is Gauss-Seidel.** `_project_nonoverlap` iterates
pairs over `list(pos)` and mutates in place, so each pair sees earlier pairs'
results. `_split_push` then moves *both* nodes by `push/2`, so every local
resolution propagates outward; nothing is anchored.

> **Terminology.** `solve_layout` has no RNG and is byte-reproducible for a fixed
> input. The defect is not irreproducibility — it is that the output is a
> function of an incidental input property that carries no design meaning.
> An N-times re-emit byte-compare cannot detect this, because the input never
> changes.

### Result 2 — a 1 nm input change flips the resolution axis (SR-829)

`_project_nonoverlap` resolves along the axis of least penetration:

```python
if pen_x < pen_y:      # placement.py:234
```

A hard branch on a continuous quantity. Two equal 6x6 mm bodies, `pad = 2.54`
(so `need = 8.54` on both axes), seeded at `(0,0)` and `(4+eps, 4)`:

| seed dx | resolved axis | final (dx, dy) |
|---|---|---|
| `4.0 + 0` | **Y** | `(4.000, 8.540)` |
| `4.0 + 1e-9` | **X** | `(8.540, 4.000)` |
| `4.0 + 1e-6` | X | `(8.540, 4.000)` |
| `4.0 + 1e-3` | X | `(8.540, 4.000)` |

"Stacked vertically" and "side by side" are separated by one nanometre. Any
upstream change that perturbs a seed by a float ULP can flip it.

### Result 3 — snapping destroys near-alignment (SR-830)

`_snap_grid` rounds each scalar independently:

```python
return round(v / _GRID_MM) * _GRID_MM
```

Four decaps on one IC, after a normal solve:

```
solved  y: [ -1.8595,   9.4752,  -4.8646,  -1.0616]
snapped y: [ -1.2700,   8.8900,  -5.0800,  -1.2700]   -> 3 distinct rows
solved  x: [ 12.6016, -10.1280,   6.2616,  -0.0784]
snapped x: [ 12.7000, -10.1600,   6.3500,   0.0000]   -> 4 distinct columns

coords moved by snapping : 8/8
largest snap displacement: 0.5895 mm
```

Quantisation *shatters* near-alignment rather than repairing it into exact
alignment.

### Result 4 — alignment is neither expressible nor measured (SR-831)

`ir.SepConstraint` is the sole placement primitive:

```
b.<axis> - a.<axis> >= min_gap
```

Inequality only. **"These parts share a row" is not representable**, so exact
collinearity is unreachable except by accident or by a seed surviving untouched.

And nothing measures regularity. `scorecard.py` tracks HPWL plus defect counts
(`residual_overlaps`, `flow_violations`, `on_grid_frac`, `wire_through_body`,
`cross_net_bridges`, `visual_short`, ...). Alignment appears in the codebase
**only as a defect detector** — `collinear_wire_overlap_different_net`, a visual
short — never as a goal.

Since the lever registry selects on `_override_holds` plus a named improvement
metric, no lever can be rewarded for producing a more regular layout: there is no
dimension for it.

### Result 5 — the gate gap (SR-832)

`registry.py` carries an explicit order-independence contract, gated by
`test_registry_order_independent` and a negative test proving the harness has
teeth. **Layer-1 geometry has no equivalent gate, and fails the property.** The
selection layer is proven order-independent while the geometry beneath it
silently is not.

This is good news for scoping: the instability is entirely in Layer 1.

## What to change

| # | change | why it's ordered here |
|---|---|---|
| SR-830 | consensus snapping — cluster per axis, snap the cluster to one value | cheapest; no IR or solver change; biggest visible win |
| SR-832 | geometry order-independence gate (lands red) | makes the next two verifiable |
| SR-827 | hyperedge springs: chain → star through a virtual net node | removes the dominant order sensitivity |
| SR-828 | Jacobi non-overlap sweep | removes the remainder |
| SR-831 | `AlignConstraint` + regularity metrics | makes regularity expressible *and* selectable |
| SR-829 | declared push axis instead of measured | converts a numeric accident into design intent |

Notes on the two structural ones:

**SR-827.** Star through a virtual per-net node is the standard force-directed
treatment of hyperedges: O(n) per net, isotropic pull, and it is what
`decap_anchor` already hand-rolls for one special case. Re-measure whether
`decap_anchor` remains load-bearing once it lands.

**SR-831.** Equality projection is trivial (set members to the group mean; a fixed
member wins) and is the natural IPSep-CoLa extension. Emit constraints from
structure — consecutive taps on a power net, repeated motif members, divider
columns — not from user input.

## The larger direction, and its limit

Together these move sch_gd from *"relax, then repair"* toward *"declare what must
be regular, relax only the residual"* — which is what `place_residual`'s name
already promises but does not deliver, since templates fix a handful of parts and
a global spring solve then moves everything else continuously.

**The limit, stated plainly.** The control experiment was 7 parts on a single
rail — the case a declarative template fits best and generalises worst. This is
*not* a proposal to replace the solver with templates; solar_charger is 115 parts
across hierarchical sheets and no template grammar covers that.

What does generalise is the mechanism set: consensus snapping, order-invariant
hyperedges, a Jacobi sweep, and equality constraints are all size-independent and
none of them assume a template exists. The claim is that regularity should be
*declared and measured* where structure is known, and relaxed only where it
isn't — not that structure is always known.

## Appendix — probe source

Read-only; run against a checkout with the sch_gd package importable.

```python
import itertools, sys
sys.path.insert(0, "<repo>/kicad_mcp")
from kicad_mcp.authoring.sch_gd.layer1_geometry.placement import (
    PlaceNode, solve_layout)

GRID = 1.27
snap = lambda v: round(v / GRID) * GRID

BASE = {
    "U1": PlaceNode(pos=(0.0, 0.0), half=(7.6, 6.3)),
    "C1": PlaceNode(pos=(2.0, 1.0), half=(1.9, 2.5)),
    "C2": PlaceNode(pos=(-2.0, 1.5), half=(1.9, 2.5)),
    "C3": PlaceNode(pos=(1.0, -2.0), half=(1.9, 2.5)),
    "C4": PlaceNode(pos=(-1.5, -1.0), half=(1.9, 2.5)),
    "R1": PlaceNode(pos=(3.0, 3.0), half=(1.6, 2.5)),
}
EDGES = [("U1", c, 1.0, 10.0) for c in ("C1", "C2", "C3", "C4")] + \
        [("U1", "R1", 1.0, 12.0)]
REFS = list(BASE)

def run(order):
    return solve_layout({k: BASE[k] for k in order}, EDGES, [], iters=300)

# Result 1 -- order sensitivity
ref, seen, worst = run(REFS), set(), 0.0
for perm in itertools.permutations(REFS):
    out = run(list(perm))
    worst = max(worst, max(max(abs(out[r][0] - ref[r][0]),
                               abs(out[r][1] - ref[r][1])) for r in REFS))
    seen.add(tuple(sorted((r, round(out[r][0], 3), round(out[r][1], 3))
                          for r in REFS)))
print(len(seen), "distinct layouts;", f"{worst:.3f} mm worst delta")

# Result 2 -- the least-penetration cliff
for eps in (0.0, 1e-9, 1e-6, 1e-3):
    nodes = {"A": PlaceNode(pos=(0.0, 0.0), half=(3.0, 3.0)),
             "B": PlaceNode(pos=(4.0 + eps, 4.0), half=(3.0, 3.0))}
    out = solve_layout(nodes, [], [], iters=1, settle_iters=80)
    dx, dy = out["B"][0] - out["A"][0], out["B"][1] - out["A"][1]
    print(eps, "->", "X" if abs(dx) > abs(dy) else "Y", (round(dx, 3), round(dy, 3)))

# Result 3 -- snap-after-solve
caps = ["C1", "C2", "C3", "C4"]
for axis, i in (("y", 1), ("x", 0)):
    vals = [ref[c][i] for c in caps]
    print(axis, [round(v, 4) for v in vals], "->",
          len(set(round(snap(v), 6) for v in vals)), "distinct")
```
