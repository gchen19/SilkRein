# Phase 17 session 5 — C3: whole-board reproducibly DRC-clean ✅ (root cause: missing project file)

**Status: SHIPPED.** The forced-loop board is **reproducibly DRC error-clean** —
and the fix is deterministic, not a Freerouting seed / passes / nudge.

## The kickoff framing was wrong (in an instructive way)

The session-5 kickoff described C3 as a *stochastic Freerouting routing-quality
tail*: "a VIN track grazing the switch pad at 0.1989 vs 0.200 mm." The prescription
was a deterministic FR seed, more passes, or a post-route DRC-repair nudge.

**None of that was needed.** Routing the board three independent times
(`scratch/c3_repro_20260607.py`) showed a *consistent* 6 "errors" each run — and
every reported clearance was **≥ 0.16 mm**, e.g.:

```
clearance 0.2000 mm; actual 0.1600 — Pad 1 [GND] of U1 ↔ Pad 2 [SW] of U1   (PAD-TO-PAD!)
clearance 0.2000 mm; actual 0.1600 — Pad 2 [SW] of U1 ↔ Pad 9 [VOUT] of U1  (PAD-TO-PAD!)
clearance 0.2000 mm; actual 0.1618 — Track [VIN] ↔ Pad 2 [SW] of L1
clearance 0.2000 mm; actual 0.1750 — Track [GND] ↔ Pad 6 [VOUT] of U1
clearance 0.2000 mm; actual 0.1800 — Pad 2 [SW] of U1 ↔ Track [GND]
clearance 0.2000 mm; actual 0.1630 — Via [GND] ↔ Pad 2 [SW] of L1
```

Two are **pad-to-pad inside U1** — which routing cannot cause (it doesn't move
pads). That was the tell.

## Root cause: `autoroute` dropped the `.kicad_pro` at `out_pcb`

The real RWL0009A (VQFN-HR, 2.5×2.5 mm, 9-terminal) land pattern has **0.16 mm
pad-to-pad gaps**, so the board
runs a **0.15 mm** clearance rule (in its `.kicad_pro`). The pre-route board DRCs
**0 errors** (correct rules). But `autorouter/orchestrator.autoroute`:

- copied the `.kicad_pro` next to the *temp* routed board (so its own internal DRC
  at step 4 was correct), **but never next to the final `out_pcb`** (the
  final-move at the end copied only the `.kicad_pcb`).

So when the *caller* DRCs the routed board (as the oracle does), KiCad finds no
project file → falls back to its **0.2 mm default** clearance → every sub-0.2 mm
(but ≥0.15 mm, hence legal) gap is reported as a phantom violation. The kickoff's
"0.1989 vs 0.200" was the same artifact: a perfectly legal 0.1989 mm gap measured
against 0.2 mm instead of 0.15 mm.

**Proof:** copying the `.kicad_pro` next to each of the three routed boards and
re-running DRC → **0 errors on all three**. The routed copper was reproducibly
clean against the board's own rules all along.

## The fix (deterministic)

`orchestrator.autoroute` now also copies the project file next to the final
`out_pcb` (`result["pro_out"]`), so any downstream DRC reads the board's real
design rules. No FR seed / passes / nudge.

Oracle `test_force_path_return_vias.py::test_forced_loop_ships_and_beats_free_route`
strengthened: (3) now asserts the recipe route is **DRC error-clean** (`_errs ==
[]`) and that the `.kicad_pro` ships, not merely "no worse than the free route."

## Notes for downstream
- Any caller that DRCs / hands off a routed board should keep the `.kicad_pro`
  beside the `.kicad_pcb` — KiCad associates them by basename in the same dir.
- `export_fab_package` already operates on the project; unaffected.
- Scratch: `scratch/c3_repro_20260607.py` (gitignored) — routes N× and dumps every
  DRC violation verbatim; invaluable for spotting "is this routing, or the rules?".
