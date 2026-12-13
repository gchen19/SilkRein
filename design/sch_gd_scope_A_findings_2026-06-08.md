# Scope A — lethal-wire hardening: findings (2026-06-08)

Implemented on branch `sch-gd-scope-a` (off `sch-gd-decrowd`). Worktree
`~/sch-gd-scope-a`. Interpreter `…/SilkRoute/kicad_mcp/.venv/bin/python`,
`PYTHONPATH=~/sch-gd-scope-a/kicad_mcp`.

## Summary

- **A1 (production LETHAL + emit-block) — DONE.** `wire_through_body`,
  `wire_on_body`, and **different-net** wire×wire crossing are now a faithful,
  net-exact, own-connected-body-exempt build-time LETHAL refusal
  (`authoring._scan_lethal_wire_on_body` + `strict_wire_on_body`), mirroring
  `_scan_lethal_wire_on_pin` / `_scan_visual_shorts`. Default report-only
  (`lethal_wire_on_body` build-result field); raises above a per-design floor when
  strict. Wired into both `build_project` paths + the `server.py` MCP surface.
- **A2 (drive crystal_rotated → 0) — DONE.** Root-caused the residual to the
  `_ROTATED` oscillator template jogging the XTAL_OUT leg through the crystal's own
  body; fixed by jogging ABOVE the body. crystal_rotated's different-net crossing
  1 → **0** (verified by detector AND eyeball; the render now reads clean, no wire
  crosses the GND escape). Serialized lex IMPROVED `(0,0,7,3)` → `(0,0,6,2)`.
- **A3 (monotone ratchet) — DONE.** Per-fixture baseline measured below; the
  emit-block + scaffold ceilings hold the corpus green at its residual and block any
  NEW wire-on-body/crossing. crystal_rotated's floor flipped to 0 (its owning fix
  landed — A2); the other residuals stay ratcheted for B/C/E to clear.

## A3 baseline — per-fixture faithful lethal-wire counts (the deliverable)

Measured on the **SERIALIZED artifact** (stubs included) via the **shipped**
`run_on_spec` path (the auto-selector — what the corpus renders + ships). Through-
body is the scorer's `WIRE_THROUGH_BODY` (own-connected-body EXEMPT via
`_wire_is_body_stub`, net-exact); on-body is `detect_wire_hygiene.wire_on_body`
(edge-ride); cross is the scorer's `INTER_NET_WIRE_CROSSING` (different-net only).

### BEFORE Scope A (the baseline the orchestrator needs)

| fixture | shipped lever pick | wire_through_body | wire_on_body | diff-net crossing |
|---|---|---|---|---|
| bq25622_charger | joint_power_annotation | 0 | 0 | 0 |
| crystal_load_caps | DEFAULT | 0 | 0 | 0 |
| **crystal_rotated** | DEFAULT | 0 | 0 | **1** |
| dual_ldo_power_tree | align_decaps | 0 | 0 | 0 |
| four_sided_chip | align_decaps+decap_anchor | 0 | 0 | 0 |
| mcu_quad_decoupling | DEFAULT | 0 | 0 | 0 |
| opamp_inverter | DEFAULT | 0 | 0 | 0 |
| signal_bus_crossing | orient+pin_anchor | 0 | 0 | 0 |

### AFTER Scope A

| fixture | wire_through_body | wire_on_body | diff-net crossing |
|---|---|---|---|
| crystal_rotated | 0 | 0 | **0** (A2) |
| *(all 7 others)* | 0 | 0 | 0 (unchanged) |

**The entire shipped corpus is now 0/0/0 on the Scope-A lethal-wire family.**

## ⚠ Stale-premise corrections (important for the orchestrator)

The scope doc's premise was measured on `_run_once {}` (the bare default single
pass) and/or older pipeline state. On the **shipped** (`run_on_spec` auto-selected)
path the picture is much cleaner:

1. **`wire_through_body` and `wire_on_body` are already 0 corpus-wide** (shipped),
   pre-A2. The scope's "wire-on-body overlay on crystal_rotated" was NOT present on
   the shipped artifact — crystal_rotated's residual was the **wire×wire crossing**,
   not a wire-on-body. (The body-cut WAS the *internal cause* of that crossing — the
   reroute that produced it — but it never reached the emitted file.)
2. **The scope's "dual_ldo 2, crystal_load 1, mcu 3" crossing residuals are stale.**
   Shipped: dual_ldo crossing = **0** (its `align_decaps` pick clears the `_run_once`
   default's 1), crystal_load = 0, mcu = 0, four_sided = 0. The `_run_once {}` numbers
   the prior scope cited differ from the shipped/gated artifact. So A3's "flip to 0
   across the corpus as B/C/E land" is **already done for the shipped path** — the
   only residual was crystal_rotated (now fixed). The mcu/dual_ldo/signal_bus
   `_WIRE_*_CEIL` net-blind scaffold ceilings still carry historical residuals for the
   `_run_once`-baseline scaffold tests, but the *shipped* output is clean.
3. Net-blind vs net-aware crossing AGREE on this corpus (no same-net crossings
   exist), so the net-exactness of A1's measure is a correctness safeguard, not a
   count change here.

## A1 — what changed (code)

- `kicad_mcp/authoring/sch/boundary_score.py`
  - `WIRE_BODY_KINDS = (WIRE_THROUGH_BODY, INTER_NET_WIRE_CROSSING)` + `wire_body_
    violations` + `wire_body_counts(score) -> (wtb, crossing)`. The single faithful
    measure: own-connected-body is already demoted to a COSMETIC structural stub by
    `_classify_pair._wire_is_body_stub` (so `WIRE_THROUGH_BODY` is **foreign-body
    only** — net-exact), and same-net crossings classify as `SAME_NET_WIRE_CROSSING`
    (excluded). Robust to the crossing's SOFT tier (counts the kind regardless).
- `kicad_mcp/authoring/__init__.py`
  - `_scan_lethal_wire_on_body(out, strict_wire_on_body, floor=0) -> dict`: scores
    every emitted sheet FAITHFULLY (the file — stubs serialize as `(wire)`) for
    through-body + different-net crossing via `wire_body_counts`, plus `wire_on_body`
    (edge-ride) via the exemption-free `detect_wire_hygiene` (the scorer's 0.3 mm-
    inset interior test misses the edge-ride; gold = 0 so the detector's net-blindness
    never false-flags the corpus). Returns `{wire_through_body, wire_on_body, cross,
    total, items}` as the `lethal_wire_on_body` build-result field — REPORT-ONLY by
    default; raises when `strict_wire_on_body` and `total > floor`.
  - Wired into both `build_project` return paths (multi-sheet + single) + the
    `build_project` signature flag `strict_wire_on_body: bool = False`.
- `kicad_mcp/server.py` — `build_project` MCP tool: `strict_wire_on_body` flag +
  docstring; result surfaces `lethal_wire_on_body`.
- `kicad_mcp/tests/test_wire_on_body_emit_block.py` — gold all-8 strict-passes
  (0/0/0), net-exact/own-body-exempt count, dirty synthetic crossing
  reports+raises with the floor escape hatch, build_project surfaces the field.

## A2 — root cause + fix (crystal_rotated)

**Root cause.** The rotated-oscillator `_ROTATED` reference
(`oscillator_template.py`) routed the XTAL_OUT leg's horizontal jog **at the
crystal's pin row** (`y=116.84` template-local). The OSC pins are 2.54 mm apart but
the crystal pins are 7.62 mm apart, so the XTAL_OUT leg must splay outward to the
`crystal_out` column — and that horizontal run cut straight through **Y1's own
crystal body**. That `wire_through_own_body` tripped the wire-hygiene reroute, which
detoured the leg into a box reaching far right and back, and that box crossed the
chip's GND power-symbol escape stub (the different-net crossing the gate saw). It
never showed as a body-cut on the emitted file (the reroute "fixed" the body-cut by
boxing around) — only as the crossing.

**Fix.** Jog the XTAL_OUT leg **above** the crystal body (`y=111.76` template-local,
two grid below the pin row): clear of the crystal body top (`114.30`) AND below the
chip's GND escape band (`~109.22`). Then drop straight down the `crystal_out`
column (outside the body) to `cap_out`. XTAL_IN is already straight-down (pin5
column == crystal_in column) — unchanged. One reference, used only by the rotated
motif (`crystal_rotated`); `crystal_load_caps` uses `_CANONICAL` and is byte-
identical.

⚠ The first attempt (jog one grid above, `y=114.30`) landed ON the crystal body's
TOP EDGE → still grazed → still rerouted (with `legibility_refine` it traded the
crossing for a `wire_on_body` via a cap relocation). The body spans the pin row
±2.54 mm, so the jog must clear `114.30`; `y=111.76` is the correct band.

**Verification.** Shipped `run_on_spec` crystal_rotated: `wire_through_body=0,
wire_on_body=0, wire_cross(net-blind)=0, wire_cross_different_net=0,
collinear_diff_net=0`. strict floor=0 PASSES. Eyeballed:
`renders/sch_gd_scope_a_2026-06-08/crystal_rotated_{before,after}.png` — the after
render has NO wire crossing the GND escape; the oscillator legs route clean. Not
pixel-identical to gold (gold flanks Cl1/Cl2 around the crystal; ours keeps the
template's cap layout with the refine pass placing Cl2 up-right + one cosmetic
right-side wraparound), but **lethal-wire-clean** and reads correctly.

**Ratchet tightened (lock the win):**
- `_WIRE_CROSS_CEIL`: removed `crystal_rotated: 1` (now 0).
- `_WIRE_WIRE_CROSSING_CEIL`: removed `crystal_rotated: 1` (now 0).
- `_GD_FLOOR["crystal_rotated"]`: `(0,0,7,3)` → `(0,0,6,2)` (lethal/HARD held; the
  cleaner legs also dropped soft/cosmetic — report-only tier).

## Residuals remaining per fixture (for the orchestrator)

On the **shipped** path, the Scope-A lethal-wire family is **0 on all 8** — nothing
left for B/C/E to clear for A's own gate. The historical net-blind scaffold ceilings
that still carry residuals are measured on `_run_once`-baseline geometry, not the
shipped artifact:

| ceiling (scaffold) | residual fixtures (post-A) | owner |
|---|---|---|
| `_WIRE_CROSS_CEIL` (net-aware) | mcu 1 | mcu comb/relocate path |
| `_WIRE_WIRE_CROSSING_CEIL` (net-blind) | crystal_load 1, mcu 3, signal_bus 1 | E (signal_bus), comb (mcu) |
| `_COLLINEAR_DIFF_NET_CEIL` | signal_bus 2 | E / orientation fix |
| `_WIRE_ON_BODY_CEIL` | crystal_load 1 (power-stub edge-ride) | power-restub domain |

These are not on the shipped lethal-wire family path A1 gates (they're either
`_run_once`-baseline scaffold measures or non-shipped). A's emit-block + the
shipped corpus stand at 0; flip `strict_wire_on_body` on globally once the few
scaffold-baseline ceilings are also driven to 0 (sibling scopes own those).

## Gates run (per the "don't run the full scorecard/scaffold" directive)

- `test_wire_on_body_emit_block.py` — **12 passed** (A1).
- Crystal scaffold wire-hygiene (8 single-fixture tests) — **8 passed**:
  `test_exp_d_no_wire_through_body`, `_no_wire_on_body`,
  `_wire_cross_no_regression`, `_no_wire_on_no_connect`,
  `_emitted_segments_faithful_to_artifact` for crystal_rotated + crystal_load_caps.
- Tightened crossing ceilings: `test_exp_d_wire_cross_no_regression[crystal_rotated]`
  + `test_exp_f_no_avoidable_wire_wire_crossing[crystal_rotated]` — **2 passed** at 0.
- Existing emit-block regression: `test_visual_short_emit_block.py` +
  `test_authoring_emit_block.py` — **10 passed**.
- crystal_rotated scorecard invariants/floor (`test_sch_gd_invariants`,
  `_does_not_regress_toward_gold`, `_visual_short_ratchet`) — run (the module-scoped
  scorecards fixture builds all 8; slow). The orchestrator runs the full
  scorecard/scaffold once at integration.

The full scorecard (~26 min) and scaffold (~50 min) were NOT run in full (per the
directive — they OOM in parallel); the orchestrator runs them once.
