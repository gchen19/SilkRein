# Cooperative router into the main route pipeline + the VIN-escape dead-end

**Date:** 2026-06-28 · **Branch:** pcb-pipeline-dev · Work on
`design/placer_next_session_kickoff_2026-06-29.md` (START HERE = tps546c23 VIN +
SMB_ALERT escape; "then" = wire cooperative into the main pipeline).

## TL;DR

1. **The kickoff's primary lever — the VIN via-in-pad escape — is a dead end.**
   Built it (gated to single-rail integrated bucks, DRC-filtered, mirroring
   `generate_gate_escape_vias`); it reclassified VIN `needs_placement`→routable but
   **the routed count did not drop (4→4)**. VIN's inner layer is *already its own
   poured plane* (In2.Cu) — the residual is plane-fragmentation + a stranded pull-up,
   not an F.Cu-ring escape. The gate-escape analogue doesn't transfer to a
   plane-backed input node. **Reverted** (patch saved at
   `kicad_mcp/scratch/vin_escape_deadend.patch`).

2. **SMB_ALERT and part of VIN share one root cause: R8 is mis-placed.** R8 is the
   SMB_ALERT(pin 6)↔VIN pull-up; it lands at the bottom of an overcrowded 8-deep
   W-edge resistor column (~142, 106.6), ~6 mm from pin 6 and the VIN plane. This is
   the genuine `needs_placement` residual — a placement-packing fix, deferred (the
   user chose the pipeline payoff instead).

3. **Shipped: the cooperative router (FR bulk + KRT finish) is now wired into the
   MAIN `autoroute` path** — measured **tps546c23 16 → 3 unrouted** through
   `orchestrator.autoroute(cooperative=True)` (FR-alone leaves 16). This is the
   kickoff's payoff: real fab bundles (the MCP `autoroute` tool, default-on) route to
   the cooperative residual, not Freerouting's.

## 1. Why the VIN via-escape doesn't transfer (the dead-end, in full)

The gate escape (`1e23085`) drops a via-in-pad at a half-bridge's gate/PGND terminals
so FR dives the net onto a *free inner layer* instead of crossing the F.Cu companion
ring. The kickoff hypothesised the same for VIN: tight input caps crowd the 40-pin
PVIN ring → escape VIN to an inner layer.

Measured (`scratch/eval_krt_incap.py`, `scratch/diag_vin_residual.py`):

- The escape stamped 6 DRC-clean via-in-pads (5 on the PVIN pad column, 1 cap).
- Cooperative route: VIN moved out of `needs_placement` (`['VIN','SMB_ALERT']` →
  `['SMB_ALERT']`) **but `final_residual_count` stayed 4** (`GND, VIN, SMB_ALERT,
  VOUT`).
- Per-net pad detail showed the stamped vias themselves listed as **unconnected dead
  copper** — they didn't get routed to anything.

Root cause: VIN is a **wide-net poured plane on In2.Cu** (`pours`/`wide_nets`:
`PGND→In1` plane = GND, `VIN→In2` plane). The PVIN pads should connect to that plane
*directly*; a through via-in-pad on VIN lands in the In2 VIN plane region but FR/KRT
never completes it. The real VIN residual (`missing=3`) is:

1. **R8.2** — the stranded SMB_ALERT pull-up's VIN pad, far SW (see §2);
2. **C1.1** + a PVIN-side via **island** isolated from the main VIN plane (plane
   fragmentation, likely the all-layer switcher keep-out splitting In2);
3. another PVIN-pad island.

None is a "can't escape the F.Cu ring" problem, so the via-in-pad lever is a no-op on
the count. **Standing lesson reinforced:** a lever that changes the KRT
*classification* but not the *routed count* is not a win — and only the full
cooperative route exposed that (the isolated PoC looked fine).

## 2. Root cause of the genuine residual: R8

`SMB_ALERT` net = `U1.6 + R8.1`; `R8.2` = `VIN`. So R8 is the open-drain PMBus
pull-up to VIN. Pin 6 is on U1's **W edge** (146.7, 101.4) — so R8's W side-hint is
*correct in principle*, but the W edge already carries the FB/COMP/RT/ADDR divider
resistors (R1–R7). Eight resistors can't fit one edge of a 40-pin part
(`side_hint row … overflows the courtyard corners by 5.32 mm — row relaxed`), so R8
sorts last and lands ~5 mm south of pin 6, in a far-west multi-column blob.

Both residual nets trace to this: SMB_ALERT (R8.1→pin 6 must run up the congested W
edge) and one VIN connection (R8.2→VIN plane). Fixing R8's placement — seat the
config-pin pull-up adjacent to pin 6, off the analog divider column — is the genuine
lever. **Deferred** (placement-packing change; cooperative count 4→3 at best because
VIN/VOUT plane issues remain). The user chose the pipeline payoff first.

## 3. Cooperative into the main pipeline (shipped)

`cooperative_route` was gallery-only (`render_nogold_wiring._route_best`); the MCP
`autoroute` tool + `export_fab_package` routed FR-alone. Now:

- **`cooperative.krt_finish_residual(routed, …)`** — the *finish half* of
  `cooperative_route`, factored to run on an **already-routed** board (so the FR
  route — with its load-bearing clearance-margin pad + refill — is reused, NOT
  re-run). Classifies the residual via the KRT diagnosis, KRT routes the
  congestion-class nets with every existing track locked immovable. Degrades
  honestly (KRT unavailable / nothing finishable ⇒ `finished=False`, board
  unchanged).
- **`cooperative.poured_plane_nets(pcb)`** — net names carrying a copper pour, so the
  KRT diagnosis auto-excludes planes (`route_nets=["*","!GND","!VIN",…]`); keep-out
  areas excluded.
- **`orchestrator.autoroute(…, cooperative=False, route_nets=None)`** — when
  `cooperative`, after the FR route it runs `krt_finish_residual` and **keeps the
  board with fewer refilled `unconnected_items`** (strict best-of — KRT only adds
  locked copper). `cooperative` summary in the result. **Default off** so direct
  callers (the `@freerouting` tests) stay byte-identical.
- **MCP `autoroute` tool** — new `cooperative: bool = True` (+ `route_nets`) param:
  the user-facing / fab route path defaults the finish ON, degrading to FR-only when
  the KRT submodule isn't built.

### Validation (`scratch/eval_pipeline_coop.py`, real Freerouting + KRT 0.16.2)

| route | tps546c23 unrouted |
|---|---|
| `orchestrator.autoroute(cooperative=False)` | **16** |
| `orchestrator.autoroute(cooperative=True)` | **3** (`adopted=True`; KRT closed AVIN/BOOT/BP3/BP6/RT/SW; `needs_placement=['SMB_ALERT']`) |

Auto-excluded planes: `['GND','VIN']`. Tests: `tests/test_cooperative_route.py` +5
(poured_plane_nets dialects, krt_finish_residual: already-complete / KRT-unavailable /
all-placement-bound / closes-congestion). Full autoroute fast suites
(board_autoroute, router_backends, route_feedback, diagnose_routability, wide_traces,
return_vias) 63 pass / 3 deselected — `cooperative=False` byte-identical.

`export_fab_package` does **not** route (it packages an already-routed board), so the
single route entry point is `autoroute` — wiring it there is the whole fix.

## Next

- **R8 / SMB_ALERT placement** — the genuine `needs_placement` residual: seat the
  config-pin pull-up adjacent to pin 6, off the overcrowded analog W-edge column.
- **VIN plane fragmentation** — why the In2 VIN plane islands (C1 + PVIN side) don't
  merge (probably the all-layer switcher keep-out splitting In2); a pour/keep-out fix,
  not placement.
- Consider routing the gallery `_route_best` through the new
  `orchestrator.autoroute(cooperative=True)` to drop its bespoke cooperative best-of.

## Harnesses (gitignored, `kicad_mcp/scratch/`)
- `eval_pipeline_coop.py <part>` — build placed → `autoroute(cooperative=False vs
  True)` → unrouted, the main-pipeline best-of check.
- `eval_krt_incap.py <part>` / `diag_vin_residual.py <part>` — the VIN dead-end
  diagnosis (cooperative residual + per-net unconnected pad detail).
- `vin_escape_deadend.patch` — the reverted VIN via-escape lever, if ever revisited.
