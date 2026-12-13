# FR ×3 bench: the three SR-1221 levers that shipped with their routing arm unrun

**Issue:** SR-1313 · **Standing bar:** PR SR-297 — an intent/HPWL win alone proves
nothing. `infer_decouples` (SR-1230, **default ON**), `split_cap_roles_by_value`
(SR-1226, opt-in) and `thermal_via_field` (SR-1228, opt-in) were all decided on
placement-side evidence. This routes both arms of each and judges the
manufacturable number. Harness: `kicad_mcp/scripts/lever_fr_ab.py`.

Measured on the SR-1313 branch, which carries **SR-1324** — the bench had to run on
the guarded via field, not the one that drilled through pads.

## Method, and why it differs from `edge_ring_ab.py`

The edge ring is a **routing** option, so that bench builds one board and routes
it under both arms — no placement variance to confound the delta. All three
levers here are **build-time**: two change the placement, one changes stamped
copper. So each arm gets its own `build_project`, and the harness's
`--selfcheck` builds every arm **twice** and compares SHA-256 first: both arms
reproduced byte-identically, so the arm difference is the lever and the route is
the only stochastic step.

* FANOUT=0, FR-alone, `{threads: 1, passes: 25}`, arms **interleaved**
  (off, on, off, on, …) so machine load drifts across both equally.
* Every routed board is **refilled before it is judged** — `kicad-cli drc` does
  not fill zones, and an unfilled board is scored with no zone copper at all.
* The count is the **top-level `unconnected_items`** key plus ERROR-severity
  violations **by type**. (`violations[type=="unconnected_items"]` is always
  empty; five capstones once passed vacuously on it.)
* Floor = unconnected + errors, worst sample (SR-1045 ledger convention).

**A stamp-time probe could not have decided `thermal_via_field`.** New
deterministic copper can displace the router into strands the stamp-time oracle
structurally cannot see (session 14, BQ golden: a probe-clean Z-thread took the
floor 2 → 3). The arm is build → stamp → route → refill → count.

## Step 0 — applicability, before spending any FR time

Two builds per cell, no routing. A lever that emits a byte-identical board
cannot be benched: routing it would sample FR noise and report it as a verdict.

| lever | acts | inert |
|---|---|---|
| `infer_decouples` | every **bare** build (5/5 boards) | every **recipe** build (5/5), byte-identical |
| `thermal_via_field` | lmr33630 (17 vias), tps62130 (3), tlv757p (5) | — |
| `split_cap_roles_by_value` | tlv757p | tps62130 — binding differs, board identical |

**`infer_decouples` is inert on every recipe-driven board.** SR-1230's inference is
a *fallback* for an un-annotated spec; when a recipe binds companions
explicitly its anchors win and the inference never fires. The issue asked for
this lever on four recipe golds — there is nothing to measure there. It was
benched on the **bare** path, which is where SR-1230 measured its win (bare
TPS62130 HPWL 69.7 → 53.5) and the only place the default can act.

`split_cap_roles_by_value` on tps62130 *does* change the binding — off fans both
VIN specs to both caps (`bulk×2, decouple×2`), on gives each one distinct cap —
but the emitted board is byte-identical, because the duplicates collapse under
the compiler's first-spec-wins dedup. It changes what gets **graded**, not what
gets **built**, on that board. On tlv757p it changes the board, so that is where
it was benched.

## Results — 3 reps per arm, every arm stable across all reps

| lever | board | unconnected off → on | errors | verdict |
|---|---|---|---|---|
| `infer_decouples` (bare) | max38641 | 0 → 0 | 0 | neutral |
| | tps25810 | 0 → 0 | 0 | neutral |
| | lmr33630 | 0 → 0 | 0 | neutral |
| | tps61235 | 0 → 0 | 0 | neutral |
| | **tps62130** | **1 → 0** | 0 | **on-better** |
| `thermal_via_field` | lmr33630 | 0 → 0 | 0 | neutral |
| | tlv757p | 0 → 0 | 0 | neutral |
| | **tps62130** | **0 → 1** | 0 | **on-worse** |
| `split_cap_roles_by_value` | tlv757p | 0 → 0 | 0 | neutral |

Every cell's three reps returned the same number, so none of these deltas is FR
variance.

## The three decisions

### 1. `infer_decouples` — **keep the default ON**

Never worse on five boards, better on one (tps62130 closes its last connection).
The routing arm SR-1230 shipped without now exists and endorses the default. The
scope finding bounds the risk further: the default is **inert on every
recipe-driven board**, so it only ever acts on un-annotated specs — exactly the
population SR-1230 aimed at.

### 2. `thermal_via_field` — **stays opt-in**, and SR-1325 is why

It costs a connection on the SR-1221 reference board. The mechanism, measured:

```
arm off: stamped=0  unconnected=0
arm on : stamped=3  unconnected=1
     Pad 13 [VIN] of U1   (149.180, 103.438)
     Pad 11 [VIN] of U1   (149.893, 104.650)

EP (pad 17)     : (148.430, 104.900)  1.68 x 1.68
  via (146.968, 103.438)  inside EP: False     <- NW corner
  via (149.893, 106.362)  inside EP: False     <- SE corner
  via (149.893, 103.438)  inside EP: False     <- NE corner, between pads 13 and 11
```

Two adjacent pins **on the same net** stop connecting, and **none of the three
vias is under the thermal pad**. The grid spans the *pad-extent bbox* (2.925 mm)
at SR-1255's fab-derived minimum pitch, so its lattice points land on the bbox
corners; the middle candidates are dropped by the DRC filter and SR-1324's pad
guard. What is left is a ring of corner vias in the inter-pad corridors, one of
which walls the hop between U1's two VIN pins. On this board the field delivers
**no thermal path at all** and costs a connection.

Same lever, same code, different package:

| board | package | stamped | under the EP | unconnected off → on |
|---|---|---|---|---|
| lmr33630 | SOIC-8-EP, EP 3.0 × 3.0 | 17 | **9** | 0 → 0 |
| TPS62130 | VQFN-16, EP 1.68 × 1.68 | 3 | **0** | **0 → 1** |
| TLV757P | SOT-23-5, no EP | 5 | n/a | 0 → 0 |

A big EP swallows the grid and the field works; a small one never gets a via and
the leftovers block routing. Confining the grid to the actual thermal pad
(SR-1325's first bullet) would emit an empty field on TPS62130 instead of three
harmful vias. **Fix SR-1325 before revisiting this default.**

### 3. `split_cap_roles_by_value` — **routing-neutral; not decidable here**

Neutral on the one board where it changes the layout at all, and inert on the
other recipe that declares it. An FR bench cannot settle this default: there is
no routing difference to weigh. SR-1226's argument — the VIN decouple rule becomes
*applicable* and reports C7's real leg instead of grading N/A — is grading
honesty, and stands on its own. Recorded as neutral; the flip decision belongs
with the grader, on more than one board.

## Traps

* `reps` is a positional with `nargs="?"`, so `<board> --bare 0` puts the count
  after a flag and argparse rejects it. A sweep wrapper that piped
  `2>&1 | grep '"stage"'` then showed **nothing** for those cells — the error was
  filtered out and read as "no result". Keep stderr in a sweep.
* A gold's recipe stem is not always its board name (`tps61235` →
  `tps61235_2layer`), and two of them need a test module's `_register()` before
  their footprint resolves at all (`tps61235`'s `RWL0009A`). The harness reuses
  `test_corpus_pipeline.GOLDS`, then falls back to
  `render_nogold_placements.PARTS` (where the gallery parts like max38641 live).
* The TPS62130 spec is reconstructed here
  (`scratchpad/b1313/spec_tps62130.json`) from
  `design/pcb_pipeline_walkthrough_tps62130_2026-08-27.md` + the recipe's
  `pin_map`; the SR-1221 walkthrough's own spec was scratch-only. It is the only
  board whose recipe declares both `split_cap_roles_by_value` and
  `_thermal_via_field`.

## Files

`kicad_mcp/scripts/lever_fr_ab.py` (the harness) ·
`kicad_mcp/scratchpad/b1313/` (specs, sweep + bench logs, the regression probe).
