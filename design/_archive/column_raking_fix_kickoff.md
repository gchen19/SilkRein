# Kickoff: fix the column-raking `wire_through_foreign_pin` LETHALs

**Status: RESOLVED (2026-05-25).** Shipped behind opt-in `avoid_pin_raking`
(default False, byte-identical off — verified). All 4 raking fixtures now
emit 0 `wire_through_foreign_pin` LETHALs; the red-target test
(`test_router_column_raking.py`) is green (xfail removed). See
**Resolution** at the bottom.

**Status (original):** scoped, not started. Prior session root-caused it,
tried one fix at the wrong layer (reverted), and wrote this so the next
session starts at the right place.

**Goal:** make the router (`build_sch` cluster-architecture path) stop
emitting wires/stubs that run *parallel to and through* a part's pin
column/row. Each such pass-through is a `wire_through_foreign_pin` LETHAL
(KiCad's connect-by-coord silently merges nets at the crossed pin). The
hand-authored reference schematics are LETHAL-free; the router is not.

---

## How "good" is measured (read this first)

Evaluation is **file-based**, post-emit:

```
score = score_schematic(path)   # boundary_score.py
#   -> obstacle_pool_parser.build_pool_from_sch(path)  (parses the .kicad_sch)
#   -> score_pool(pool)                                 (geometry audit)
```

Both the router output and the hand_wired gold standard are scored by
parsing their `.kicad_sch` files — NOT the emitter's in-memory structures.
The LETHAL of interest is `ViolationKind.WIRE_THROUGH_FOREIGN_PIN`, detected
by `_detect_lethal_wire_through_pin` (wire interior passes through a pin tip
whose net differs from the wire's).

**Caveat that matters for the fix:** KiCad `(wire …)` forms carry **no net
name**. The scorer *infers* each wire's net via `_infer_wire_nets`
(union-find over the wire graph, colored by label/power-symbol endpoint
coincidence). So file-side "this wire is on net X" is a reconstruction. The
**emitter knows the true net** of every segment it draws — so the fix
should reject raking *at emit time using true nets*, not rely on the
file-parse inference.

### Reproduce the current state

```python
# seed-pinned because the cluster build iterates hash-ordered string sets
# (see test_solar_charger_regression / _solar_score_subprocess.py)
import json; from pathlib import Path
from kicad_mcp.authoring import pcb_writer
from kicad_mcp.authoring.sch.boundary_score import score_schematic
from kicad_mcp.authoring.sch_writer import build_sch
BASE = Path("kicad_mcp/tests/datasets/hand_authored_references")
for name in ("mcu_quad_decoupling","crystal_load_caps","four_sided_chip",
             "opamp_inverter","signal_bus_crossing"):
    spec = json.loads((BASE/name/"spec.json").read_text())
    c = pcb_writer.parse_spec(spec, strict=False)
    build_sch(c, Path(f"/tmp/{name}.kicad_sch"), preserve_edits=False,
              strict_footprints=False, extra_lib_symbols=spec.get("_lib_symbols",{}),
              use_cluster_architecture=True)
    s = score_schematic(Path(f"/tmp/{name}.kicad_sch"))
    # vs score_schematic(BASE/name/"hand_wired.kicad_sch")
```

Run under `PYTHONHASHSEED=0` for reproducible numbers.

### Measured gap (router build_sch vs hand_wired, base+critical lex)

| fixture | router | hand_wired | LETHAL source |
|---|---|---|---|
| mcu_quad_decoupling | (2,2,30,12) | (0,2,11,1) | power-net rake |
| crystal_load_caps | (2,6,9,8) | (0,4,7,2) | mixed |
| four_sided_chip | (12,7,29,10) | (0,1,10,7) | VCC/GND power-net rake |
| opamp_inverter | (0,3,6,6) | (0,0,5,0) | (no LETHAL; HARD gap) |
| signal_bus_crossing | (10,4,26,10) | (0,2,6,4) | give-up-to-label stub rake (+2 label_anchor_on_foreign_wire) |

---

## Root cause (verified)

A wire/stub leg drawn **parallel to a densely-packed pin column/row**
(connector `Conn_01x0N` stand-ins; QFN per-side columns) passes through the
tips of co-linear pins on other nets. Two confirmed emission paths, both
active under `use_cluster_architecture`:

1. **Power-net wires** (four_sided VCC/GND, mcu_quad): a VCC/GND wire leg
   runs down a pin column to reach the one power pin on that side, raking
   the 3 signal/other-net pins co-linear with it. Emitted via the
   trace-solver MST: `_emit_wire_segments(mst_solution, …)` (sch_writer.py,
   called ~L2210) and/or `route_2node_wire` leg selection.
2. **Give-up-to-label per-pin stubs** (signal_bus D*_T): when a 2-pin
   "wire" net bails to per-pin labels, the stub from the pin to the label
   is drawn DOWN the pin column (label placed below the part) instead of
   exiting OUTWARD, raking the pins below it.

Both are an **L-route / stub *leg-direction* choice** that doesn't reject
running parallel to (and through) the pin field.

## DEAD-END — do not repeat

A foreign-pin "rake" rejection term was added to `_label_clear_endpoint`
(the outward-aware label-stub placer) behind a gated `avoid_pin_raking_stubs`
flag (pin-tip set + `_lce` closure threaded through `build_sch`). It was a
**provable no-op** on the fixtures (byte-identical on/off) and was reverted.
Reason: these raking wires are NOT emitted through `_label_clear_endpoint` —
four_sided's are power-net wires (never label stubs), and signal_bus's go
through the give-up-to-label / trace-solver path. `_label_clear_endpoint`
correctly routes outward in isolation; it just isn't the code these stubs
use.

## Where the fix actually lives

Add column-raking rejection to the **leg/stub direction choosers**, using
the emitter's TRUE net (so "foreign pin" is exact, not inferred):

1. `sch_writer.py` **`_emit_wire_segments`** / the MST solution leg
   selection — reject/penalize a candidate wire leg whose segment passes
   through a foreign pin tip; prefer a leg that clears the pin field.
   (`route_2node_wire` already has *endpoint*-pin exclusion — extend it to
   *all co-linear* pins along the leg, not just the two endpoints.)
2. The **give-up-to-label per-pin stub** emission (the `strat == "wire"`
   bail path, sch_writer.py ~L2122+) — choose the stub's outward cardinal
   and reject a direction that rakes the column (this is the part the
   `_label_clear_endpoint` term *would* have done, if this path used it —
   consider routing the give-up stub THROUGH `_label_clear_endpoint` with a
   pin-tip set, which also resurrects the reverted work).
3. **Power-symbol stub** placement for multi-pin power nets — prefer a
   per-pin power symbol with a short outward stub over a rail wire that
   threads the column.

Key entry points: `_classify_nets` (sch_writer.py ~L1831, wire-vs-label
strategy), `_emit_wire_segments` (imported ~L2000, called ~L2210),
`route_2node_wire` (`sch/routing.py`, has the endpoint-pin exclusion to
generalize), `emit_per_pin_label_stub` (`sch/net_emission.py`),
power-symbol emission (`sch/power_symbols.py`). Line numbers drift — grep
by name.

## Gating + testing requirements (non-negotiable)

- **Default-off, byte-identical.** Every prior emitter change this arc is
  opt-in (pin-aware K11, cross-cluster exemption). Add a flag, default
  False; the cluster-architecture umbrella (sch_writer.py ~L1707) does NOT
  auto-enable it until solar_charger is re-baselined.
- **Run `tests/test_solar_charger_regression.py`** before committing — it
  now builds each sheet in a `PYTHONHASHSEED=0` subprocess
  (`tests/_solar_score_subprocess.py`) so it's deterministic. The rule may
  only *lower* LETHAL/HARD; if it raises, gate harder.
- **Fixture target:** `wire_through_foreign_pin` LETHALs → 0 on the 5
  fixtures (red-target test below).
- **Full suite:** zero new failures vs the 42 pre-existing (env/dep +
  hash-flaky trace tests). Run solo (NOT concurrently — concurrent
  solar_charger builds collide on shared tmp/render state and produce false
  failures).

## Suggested first step

Before changing any code, confirm *which* sub-path emits each fixture's
raking wires — instrument the emitter to tag each emitted segment with its
net + producing path, OR add a debug dump. The file-parse net inference is
approximate; the emitter's own net is ground truth. Only then add the
rake-rejection to the confirmed chooser(s).

## Related

- `design/architecture_schematic_pipeline.md` — emit pipeline overview.
- Memory: `project_critical_net_proximity_rule.md` (router-emulation gap +
  this dead-end), `project_hand_authored_references_plan.md` (the corpus),
  `feedback_dont_trust_lex_tuple_alone.md` / `feedback_render_and_eyeball.md`.
- Committed this arc (branch `critical-net-proximity`): `critical_attach_far`
  scorer + pin-aware K11 (`5c8673a`), cross-cluster-wire exemption
  (`13f0b11`). This kickoff is the next, separate piece.
- Red-target test: `tests/test_router_column_raking.py` (xfail until fixed).

---

## Resolution (2026-05-25)

Fixed behind opt-in `avoid_pin_raking` (default False). The cluster
umbrella does NOT auto-enable it — see "next step" below. With flag off,
output is byte-identical to before (verified by stash/rebuild/diff on all
5 fixtures) and the full suite's failure set is unchanged (45 pre-existing
env/dep + solar-file-missing + calibration-drift; zero new).

### What actually emitted the rakes (vs the kickoff's guess)

The kickoff guessed `_emit_wire_segments` (trace-solver MST). That path is
**inactive** for these fixtures — `use_cluster_architecture` does NOT set
`use_trace_solver`, so the legacy per-net loop runs. Instrumenting
`_emit_wire_segment` with caller-line + net (true net from the emitter)
pinned the rakes to three legacy choosers:

| site | code | fixtures (rakes) |
|---|---|---|
| **A** PWR_FLAG stub | post-loop flag wire (`+X` blind stub) | mcu_quad (2), crystal (2), signal_bus (2), four_sided GND/VCC flags |
| **B** route_2node leg | `route_2node_wire` straight-L (legacy: body-only veto) | four_sided IO1/IO2, signal_bus D1_T/D2_T/D3_T (6) |
| **C** power L-detour | per-pin rail L-detour vertical leg at body edge | four_sided VCC pad3 + GND pad11 (8) |

### Fixes (all gated on `avoid_pin_raking`)

- **B — `sch/routing.py`:** the legacy straight-L check vetoed only
  bodies; now (when the flag, or autorouter mode, is on) it also vetoes
  foreign **pin tips**, so a raking leg is rejected and the existing
  pin-aware detour runs — or the caller's give-up-to-label fires (always
  electrically safe). The `strat=="wire"` caller now passes
  `endpoint_pads` so the per-pad obstacle set is built (legacy whole-body
  skip let the leg thread the endpoint chip's OTHER pins — the four_sided
  IO rake).
- **C — `sch_writer.py` power L-detour:** when the conventional detour leg
  would rake a side's pin column, fall back to a short stub in the pin's
  ACTUAL outward direction (unconventional rail orientation, but clean —
  matches the hand-wired per-pin power symbols).
- **A — `sch_writer.py` PWR_FLAG:** the stub is routed clear of EVERY pin
  (chip pins + other power-symbol pins), not just foreign-net ones — the
  same-net skip was wrong because (1) the +X stub routed back through the
  consumer pin the flag's anchor symbol already connects to (file-side
  scorer can't verify the pin's net by coincidence → fires anyway), and
  (2) on a 4-sided chip the VCC and GND flag stubs threaded each other's
  power-symbol pins (a real cross-rail merge).

Shared emit-time helper `_seg_rakes_foreign_pin` mirrors
`boundary_score._seg_passes_through_point` (axis-aligned, strictly-
interior, tol=0.1) but uses the emitter's TRUE net (exact, not inferred).

### Fixture results (base+critical lex; WTFP = wire_through_foreign_pin)

| fixture | off lex / WTFP | on lex / WTFP |
|---|---|---|
| mcu_quad_decoupling | (2,2,25,12) / 2 | (0,2,17,10) / 0 |
| crystal_load_caps | (2,2,8,8) / 2 | (0,2,6,6) / 0 |
| four_sided_chip | (12,7,25,10) / 12 | (0,5,12,9) / 0 |
| opamp_inverter | (0,3,5,6) / 0 | (0,3,5,6) / 0 |
| signal_bus_crossing | (10,4,24,10) / 8 | (0,2,15,5) / 0 |

No fixture regressed on LETHAL/HARD. signal_bus is also ERC 2→0 (the
D*_T label-merge cleared). Renders eyeballed: signal_bus clean (per-pin
labels for the bus crossing); four_sided rakes gone (layout cramped, but
unraked).

### Follow-ups

1. **Enable under the umbrella + re-baseline — DONE 2026-05-25.** The
   `use_cluster_architecture` block (~L1668) now sets BOTH
   `avoid_pin_raking = True` and `pin_aware_decouplers = True` (a paired
   unit — see Gap-1/Gap-2 below). This also closes the critical-net
   proximity "Router-emulation gap": `pin_aware_decouplers` was threaded
   `build_sch`→`place_parts`→`place_parts_cluster_first`, and the
   autoplacer's `_evaluate` now scores `score_schematic(sch, spec=…)` so
   `critical_attach_far` is in its objective. solar re-baselined to the
   new floor (PYTHONHASHSEED=0 subprocess, deterministic):
   `mcu_touch_display` (30,58,…)→**(7,30,144,86)**, `charger_and_usb_pd`
   (26,121,…)→**(0,72,205,133)**. Full suite failure set IDENTICAL to
   baseline (45, 0 new) WITH the umbrella flags on. The snap alone would
   have regressed charger (26→39 LETHAL); paired with rake it's 0 — the
   two are complementary and the umbrella enables them together.
2. **four_sided's residual GND/VCC short is NOT a rake.** ERC still flags
   `multiple_net_names` (GND↔VCC) on four_sided ON — but it's a *separate,
   pre-existing* bug: the power-symbol collision-shift (K33) routes C3.VCC
   and C2.GND stub corners through a COMMON point (~177.8,138.43), merging
   them. Present in the flag-off build too (identical wires). The
   `boundary_score` WTFP detector doesn't catch it (not a wire-through-PIN)
   and neither does any other LETHAL kind — so the scorer reports
   four_sided ON as LETHAL-free while ERC says shorted. A scorer blind
   spot + a collision-shift routing bug for a future session.
