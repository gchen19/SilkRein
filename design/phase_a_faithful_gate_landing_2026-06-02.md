# Phase A — faithful gate: review findings + landing

**Date:** 2026-06-02 · **Branch:** `sch-gd-placement-wip` (worktree `~/sch-gd-review`)
**Builds on:** `design/sch_gd_faithful_gate_correctness_kickoff_2026-06-02.md`
**Measured at:** worktree HEAD `1970e53` (code lineage == `de927cf`). All numbers below are
from the **authoritative scaffold path** (`_emit_and_detect`: `run_on_spec` →
`serialize_to_file(..., driven_power_nets=…)` → detect), `PYTHONHASHSEED=0`.

> ⚠ Env: the venv's editable `kicad_mcp` resolves to the MAIN checkout
> (`~/SilkRoute`, branch `phase-15`), which is a DIFFERENT sch_gd lineage
> (no `bypass_rail`/`bypass_bank`, different `glue`/`wire_hygiene`). **Always run with
> `PYTHONPATH=~/sch-gd-review/kicad_mcp`** or you measure the wrong code.
> An early pass of this review did exactly that and produced spurious F2 numbers.

---

## 1. Review verdict — the kickoff's thesis is CORRECT and well-evidenced

The faithful-gate diagnosis holds. Verified, on the actual branch:

| fixture            | F1 `wire_on_no_connect` | F2 `xnet` (faithful, incl. stubs) | net-blind cross | seg geom/file |
|--------------------|:--:|:--:|:--:|:--:|
| crystal_load_caps  | **2** | 0 | 0 | 17/17 |
| crystal_rotated    | 0 | **1** | 1 | 24/24 |
| mcu_quad_decoupling| 0 | **3** | 3 | 43/43 |
| (other 6)          | 0 | 0 | 0 | OK |

- **F1 confirmed.** `crystal_load_caps` lands two connecting wires on U1's NC pins 4 & 7
  (XTAL approach legs jog down the pin-tip column x=154.94). KiCad ERC:
  `no_connect_connected` ×2 at exactly (154.94, 109.22) and (154.94, 116.84).
- **F2 confirmed; the doc's count is exact** — crystal_rotated 1, mcu 3 **different-net**
  wire×power-stub crossings, invisible to the wires-only gate. (A transient "4 fixtures"
  reading was the wrong-checkout artifact above; it is **2**.)
- **Smoking gun (test level):** `test_exp_d_wire_cross_no_regression` measured `xnet` over
  `geometry.wires` only with `_WIRE_CROSS_CEIL = {}`, and `_WIRE_WIRE_CROSSING_CEIL`'s
  comment asserted these residuals are "SAME-NET, electrically harmless / enforced at the
  gold floor of 0." Both are **wrong**, precisely because they never saw the stubs. On this
  corpus the net-blind and net-exact crossing counts are *identical* → there are **no**
  same-net crossings at all; every crossing is different-net.
- **Crossing source (probe):** all 4 F2 crossings have a **power STUB** as one partner
  (crystal_rotated: XTAL wire × GND stub; mcu: nRESET/VDD wires × VDD/GND stubs); **none**
  is wire×wire. So they come from power-symbol placement, not signal routing or lever choice.

## 2. Corrections the review adds to the kickoff

1. **F1 is an ERC *Warning* (`no_connect_connected`), not an error.** `kicad-cli sch erc
   --exit-code-violations` returns 0. The North-Star "0 errors" check would **pass despite
   the defect** — Phase B must gate on this specific violation (or count warnings), not "0
   errors."
2. **`bq25622_charger` already has 1 real ERC *error*** (`pin_to_pin`: Power-output ×
   Power-output) + an `unconnected_wire_endpoint` warning, unrelated to F1/F2. "0 errors on
   all 8" is not reachable by fixing F1/F2 alone.
3. **`emitted_segments(geometry)` has a restub caveat.** `serialize` RELOCATES colliding
   power symbols and rewrites `ps.stub` (`serialize.py:390`) on a translated copy — *after*
   the caller's geometry. So a pre-serialize `emitted_segments(geometry)` can diverge from
   the emitted file when a relocation fires. The genuinely faithful surface is the file (or
   post-serialize segments). Mitigation landed: `segments_match_file` tripwire (count
   geom==file), enforced per-fixture; **OK on all 9 today** (restub is a no-op on this
   corpus), so the geometry surface is currently safe — but the test catches future drift.

## 3. What landed in Phase A (measurement surface only — zero change to `run_on_spec` output)

- `wire_hygiene.emitted_segments(geometry)` — net-tagged full segment set (wires + stubs +
  flag_stubs), the single faithful source.
- `wire_hygiene.segments_match_file(geometry, path)` — faithfulness tripwire.
- `HygieneReport.wire_on_no_connect` + `no_connect_locs`; detector §3 no longer blanket-
  exempts NC-coincident endpoints. ERC-faithful (per-NC-pin, exact coincidence — reads 2 on
  crystal_load_caps, matching ERC's 2).
- `_emit_and_detect` now computes `xnet` over `emitted_segments` (was wires-only) → the
  blind crossing test is faithful.
- New tests (`test_sch_gd_scaffold.py`): `test_no_wire_on_no_connect` (F1),
  `test_emitted_segments_faithful_to_artifact` (North-Star #3 faithfulness invariant).
- Ratchets set to the measured floors, with Phase-B intent documented:
  `_WIRE_CROSS_CEIL = {crystal_rotated:1, mcu_quad_decoupling:3}`,
  `_NO_CONNECT_CEIL = {crystal_load_caps:2}`. False "same-net harmless" comments corrected.

## 4. Does it improve RESULTS? (the user's question)

- **Diagnostics: yes, verified.** F1 went from invisible → caught (ERC-faithful); F2 went
  from net-blind/mislabeled-"same-net" → net-exact and correctly different-net. A test that
  was green-while-broken is now honest.
- **Outputs: no, by design — that's Phase B.** The probe shows every F2 crossing is
  wire×power-stub, so the lever selector (placement/decap/bypass combos) cannot remove them.
  The fix is Phase B.1: make `_place_power_keepout` / `restub_dirty_power` treat existing
  wires + other stubs as crossing obstacles when choosing a stub route. F1 is Phase B.2:
  forbid the terminal leg from riding a ≥3-pin part's pin-tip column / landing on an NC pin.

## 5. Next (Phase B)

1. Feed the selector's xnet term + `_to_pool` the `emitted_segments` set (gate change; expect
   pick-unchanged since the crossing is lever-independent — verify, then it's safe).
2. Stub router avoids foreign-net wire crossings → crystal_rotated/mcu F2 → 0.
3. Routing fix for F1 (pin-row landing, no NC-column jog) → crystal_load_caps ERC-clean.
4. Wire `kicad-cli sch erc` into the corpus loop, gating on `no_connect_connected` (+ resolve
   bq's Power-output×Power-output error).
