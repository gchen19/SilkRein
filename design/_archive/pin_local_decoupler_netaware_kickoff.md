# Kickoff — net-aware, ERC-clean pin-local decoupler router

**Branch:** `critical-net-proximity`  **HEAD at handoff:** `0e5a439`
**Status:** scoped, not started. The approach is *validated* (below); the work
is making it ERC-clean.

## Goal

Draw each decoupling cap to its MCU power pins with **minimal wire** AND
**ERC-clean**. The cap-to-pin wiring already works and is clean; the problem
is it uses ~1.5× the wire of the hand layout because the routing isn't
net/obstacle-aware.

## Where things stand (committed, HEAD `0e5a439`)

The pin-local decoupler primitive ships, opt-in via `wire_decouplers_to_pins`
(the fixture runner sets it; NOT in the `use_cluster_architecture` umbrella).

- `kicad_mcp/kicad_mcp/authoring/sch/pin_local_decoupler.py` —
  `detect_pin_local_decouplers` (caps with `PartSpec.decouples="U1.<vcc_pin>"`
  whose other pin is GND and whose chip has an adjacent GND pin on that edge)
  + `emit_pin_local_decoupler` (place the cap just outside the edge,
  perpendicular; 3-segment channel-route cap→VCC pin and cap→GND pin).
- `sch_writer.py` — the gated `if wire_decouplers_to_pins:` block (~L1792)
  detects + emits, overrides cap positions, collects `pld_wires` +
  `pld_handled_pins`; the per-net power loop skips `pld_handled_pins`; legs
  emitted near the oscillator-wire emission (~L3665).
- **Rails currently live on the caps** (commit `9f9915f`): the CHIP VCC/GND
  pins are suppressed (`handled_pins` = the chip pins), and the **power loop**
  emits the cap rail symbols. ERC-clean, placement-robust.
- four_sided spec has `decouples=U1.{3,6,10,15}` on C1–C4.

**Result:** four_sided autoplaced = one cap hugging each edge, perpendicular,
wired to its VCC+GND pin pair, ERC-clean (only the benign QFN16
`lib_symbol_issues`). **drawn ≈ 277 mm vs hand_wired 179 mm.** Matches the
user's target screenshot topologically.

Tests: `test_pin_local_decoupler.py` (3), `test_decoupler_orientation.py` (6),
`test_oscillator_template.py` (4). Solar regression byte-identical (opt-in
flag). Full suite baseline = 43 failed + 2 pypdf collection errors, 0 new.

## The problem (user, this session)

277 mm is wire-heavy and the **power loop detours the cap rails**: measuring
C4's actually-connected net gave **71 mm for one decoupler** — two ~14 mm
near-parallel verticals (the VCC/GND rail stubs the power loop L-detoured into
a shared column) + fan-out horizontals. The power loop routes each rail blind,
*after* the legs, with no shared trunks.

User's diagnosis (correct): **the generator (router) doesn't interact with the
discriminator (obstacle/net pool).** Wiring should start "not from the node
points, but from a wire position closest to the node to connect to" — i.e.
tap the nearest existing point on the net, share trunks, consult the pool.

## Validated experiment (REVERTED — not committed)

Self-emitting the cap rails (bypass the power loop) as short fixed stubs +
suppressing BOTH cap and chip pins:

| | power-loop rails (HEAD) | self-emitted (experiment) |
|---|---|---|
| C4 connected wire | 71 mm | **23 mm** |
| four_sided drawn | 277 mm | **152 mm** (below hand's 179!) |

**The approach works.** It was reverted because bypassing the power loop broke
ERC three ways (whack-a-mole), and the project gate is ERC-clean. To reproduce:
in `emit_pin_local_decoupler`, suppress all 4 pins, emit `rail_symbols` at
`pad + pad_outward*2.54` (VCC up / GND down via `_ROT_FROM_OUTWARD`), thread
them through `sch_writer` to `_emit_power_symbol` (signature:
`(lib_id, net, pos, rot, uuid, sheet_uuid, seed, outward=, instance_path=,
instance_project=)`, in `sch/power_symbols.py`). The reverted diff is in this
session's transcript.

## The three sub-problems — must be solved TOGETHER

1. **Net-driving.** Suppressing both cap+chip pins from the power loop drops
   each VCC/GND net's `PWR_FLAG`/power-output → `power_pin_not_driven`. The
   primitive must take over that bookkeeping: guarantee exactly one
   power-output per VCC and GND net (emit a PWR_FLAG, or keep one chip pin
   driving). The PWR_FLAG logic lives in the power loop ~L3590–3633 and keys
   off `emitted_pwr_symbol_records` — self-emitted rails don't populate that.

2. **Degenerate-route handling.** The 3-seg channel route leaves a **dangling
   5 mm stub** when the cap pad already aligns with the pin on the channel
   axis (zero-length middle segment → unconnected_wire_endpoint). Collapse to
   2 (or 1) segments; emit no zero-length/dangling segs; endpoints must be
   connectivity-exact (shared coords, on grid).

3. **Disjoint legs on same-edge pin pairs.** Top/bottom edge pins share a *y*
   (left/right share an *x*), so both legs' channel segments land on one line
   → **GND↔VCC merge** (`multiple_net_names` / `pin_to_pin` flags connected).
   Per-leg channel depths (VCC at 2.54, GND at 5.08) separates the channel
   lines but must be made connectivity-exact so it doesn't reintroduce (2).

**Verification bar:** four_sided autoplaced ERC-clean (only QFN16
`lib_symbol_issues`), `drawn < 200 mm`, C4 connected wire `< 30 mm`; render +
eyeball vs `four_sided_chip/Screenshot 2026-05-25 at 10.50.46 PM.png` and
`hand_wired.kicad_sch`; `test_pin_local_decoupler.py` lethal-clean; solar
regression unchanged; full suite 43-baseline / 0-new.

## Broader context (parallel track, not blocking)

This is the concrete instance of the session's recurring theme: **make the
generator interact with the discriminator (the obstacle/net pool).** The OTHER
half of four_sided's excess wire is the **optimizer spreading R1/R2** far from
their IO pins (the two longest segments, ~24+18 mm) — because the objective
has **no wire-length / compactness term**. That's the next discriminator
feature (`scripts/corpus_discriminator.py` is the harness; add HPWL/drawn-
length vs hand_wired, pass the gold-wins test, wire into the optimizer). The
harness already caught the lex objective miscalibrated on mcu_quad and
falsified a bad orientation feature — see
`renders/column-raking/discriminator-20260525/corpus_discriminator.png`.

## Don't redo

- The `decouples` field, orientation rule, rotated/canonical oscillator
  templates, and the discriminator harness all shipped this session — see
  [[project_column_raking_fix_shipped]].
- `_deterministic_uuid("wire/pld/...")` HASHES the seed → grepping the .sch
  for `wire/pld/` gives 0 even when wires ARE emitted. Verify drawn wires by
  COUNTING `(wire` segments, not the seed string. (Cost real time.)
