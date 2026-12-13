# ⑦ i2c_bidir_ports 2-LETHAL crossing — diagnosis (2026-06-13)

## The defect
Production lex carries 2 LETHAL `inter_net_wire_crossing` (the corpus floor's one
named xfail carrier, `KNOWN_LETHAL_CARRIERS`). Exact crossings (in-memory coords):
- **SDA × +3V3** at (139.7, 95.25)
- **SDA × GND** at (139.7, 97.79)

(With `detect_overlay_short=True` there are also 2 `wire_over_power_glyph` shorts
nearby — same root cause region, opt-in detector.)

## Net / pin structure
U1 = 5-pin connector, pins face LEFT, top→bottom: 1=+3V3, 2=GND, 3=SDA, 4=SCL, 5=INT.
Pull-ups (all +3V3→signal): R1→SDA, R2→SCL, R3→INT.

## Root cause (PROVEN)
SDA is pin 3 (below the +3V3 pin-1 and GND pin-2 escapes). The placer scatters R1
(the SDA pull-up) to **top-right, above the +3V3 rail**, so SDA's wire must climb
from pin 3 up past the +3V3 and GND escapes to reach R1 → the 2 crossings. The
crossing-resolver (`wire_cleanup` Pass 4) can't reshape around it: any orthogonal
path from SDA (below the full-width +3V3 rail) to R1 (above it) crosses the rail.

**It is a PLACEMENT problem, confirmed by isolation:**
- Spec `at_mm` (= the hand gold) places R1/R2 at the TOP (y=80, above U1) — a clean
  arrangement. `solve_layout` SEEDS from `at_mm` but with `fixed=False` and the
  force-directed solver moves the pull-ups off the clean seed.
- **Monkeypatch `solve_layout` → identity (keep seed positions) + our router →
  `lex=(0,0,5,8)`, ZERO LETHAL.** A clean layout EXISTS; the router finds it given
  the clean arrangement. The solver is what breaks it.

## What does NOT work (measured)
- `pin_anchor` (the `_snap_signal_resistors` lever, purpose-built for I2C pull-ups):
  WORSE — `lex=(4,3,8,9)`, adds `wire_over_pin_stub` LETHALs. Confirms the kickoff's
  "combo changes won't help."
- Pinning ONLY the pull-ups to seed (let U1/Cdec solve): WORSE (U1 drifts off, 5
  crossings). It's the **relative arrangement of the whole cluster** that matters,
  not the pull-ups' absolute positions.

## Fix direction (NOT yet implemented — research-grade placer change)
The solver's wirelength-ish objective doesn't preserve the clean seed topology and
has no crossing-awareness. Candidate levers, in rough order of promise/generality:
1. ~~Down-weight high-fanout POWER-RAIL springs in placement.~~ **TESTED → REFUTED.**
   Reweighting the +3V3 rail edges to ~0 still scatters the pull-ups (lex=(2,0,5,2),
   2 LETHAL): each pull-up's SIGNAL spring to U1 + the non-overlap constraint
   distribute them around U1 regardless of the rail springs. Not the lever.
2. **Topology heuristic (the real fix): a lane-arbiter-family pass that recognizes
   the "N pull-ups to one IC's signal pins" cluster and lays them out as a COLUMN
   aligned to the signal pins on the escape side, rail on the outside** — i.e.
   produce the clean seed arrangement deterministically instead of letting the
   force-directed solver distribute them. This is the same class of work as the
   parked lane-arbiter mosfet half (⑤). Research-grade; its own slice.
3. Crossing-aware placement objective (hardest, most general).

**Verdict: ⑦ is research-grade.** The clean layout provably EXISTS (seed arrangement
→ (0,0)), but no quick lever produces it (pin_anchor, pin-pullups, rail-spring
down-weight all FAIL/regress). It needs a topology-aware placement pass. Recommend
scoping it as a dedicated placer slice, not a quick fix.

Any of these MOVES GEOMETRY corpus-wide → full battery + golden regen + per-fixture
render review (and — per the 2026-06-13 rotation lesson — eyeball CONNECTIVITY, not
just the crossing count). Verify on i2c first, then confirm no corpus regression.

## Verify-success exit
On a clean fix: i2c production `serialized_lex[:2] == (0,0)`, render-eyeballed clean,
then DELETE the `KNOWN_LETHAL_CARRIERS["i2c_bidir_ports"]` entry (the strict-xfail
ratchet) so the corpus floor locks at (0,0) with no carriers.

## RESOLVED 2026-06-13 — `pullup_column` lever (pin the fan to its clean seed)

The fix is NOT a column re-derivation (that fights the port placement — see below)
but the simplest form of "place the fan as one coherent unit": **PIN the whole
pull-up cluster to its clean seed BEFORE the force-directed solve**, so the solver
can't scatter it. Cluster-subset sweep (the discriminator):

| pinned (fixed=True before solve) | lex |
|---|---|
| R1,R2,R3 only | (5,0,5,6) — WORSE (the IC drifts; the findings' "pin-pullups regresses") |
| R1,R2,R3,U1 | (0,2,5,4) — lethal cleared, 2 HARD (the decap drifts onto the rail) |
| **R1,R2,R3,U1,Cdec** | **(0,0,5,8)** — the whole cluster pinned reaches the floor |

So the coherent unit is **IC + pull-ups + the IC's (non-GND) decap**. On i2c that
is all 5 parts, so the production emit == the proven-clean seed arrangement.

Implementation (3 files):
- `lane_arbiter.py::detect_pullup_fan` — the STRICT motif: a ≥3-pin non-transistor
  IC with ≥2 signal pins each on a net `== {IC, one 2-pin R}` whose R's other net
  is a COMMON power rail. Returns `(ic, frozenset(cluster))`.
- `glue.py::_run_once(pullup_column=…)` — when on, `nodes[r].fixed = True` for the
  cluster before `solve_layout`. Default OFF, byte-identical when off.
- `registry.py` lever 11 `pullup_column` — trigger = motif present AND the chosen
  build still carries a serialized lethal/HARD (so it fires only on a BROKEN fan,
  not the 3 already-clean corpus fans — bq/four_sided/mcu, which the solver HELPS,
  so pinning them to seed could only regress). Improvement = serialized
  `(lethal,HARD)` strictly down; guard RELAXES the in-memory wire dims (the
  pre-serialize geometry mis-reports overlay/crossing on the pinned layout — the
  reason `_lane_improves` + the default guard rejected the candidate at first).

Production i2c combo `{port_labels, pullup_column}` → lex `(0,0,5,8)`, render-clean
(pull-ups wire to their pins, signals reach their ports, power escapes left to the
decap). `KNOWN_LETHAL_CARRIERS` is now empty; the corpus floor locks at (0,0).

### Why the left-column re-derivation FAILED (the path not taken)
Placing the pull-ups as a column on the escape (left) side aligned to the signal
pins still left 2 LETHAL — because `port_labels` puts the SDA/SCL/INT boundary
ports on the RIGHT, so the signal net spans left-pull-up ↔ pin ↔ right-port and
crosses the +3V3/GND escapes again. The proven-clean seed routes signals to the
RIGHT (pull-ups + ports on one side) and power to the LEFT (decap) — two wire
families on opposite sides. Pinning the seed reproduces that for free; a derivation
would have to co-place the ports, which the seed already encodes.
