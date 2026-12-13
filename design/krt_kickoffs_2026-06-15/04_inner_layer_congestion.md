# C — the dogbone-placed-but-still-failed nets (inner-layer congestion)

## Goal
Recover the ~4 kit nets that **got a clean dogbone but still failed to route**
(distinct from the 19 skipped-dogbone failures A1 targets). These are genuine
inner-layer routing failures once the pad has escaped to In1/In2.

> Smaller, harder residual than A1. Do A1 + #5 first (they shrink this set).
> This is a *bounded diagnostic + targeted fix* slice, NOT the full doc-05A
> global router (that stays Tier-3/research).

## Why (grounded)
After the dogbone fanout, 23 nets fail; 19 are skipped-dogbone (A1's job). The
remaining ~4 escaped to an inner layer but the A* couldn't complete the route —
inner-layer congestion or a local blockage near the destination, not a fan-out
problem.

## Setup
Shared setup. Identify the exact set each run (it shifts as A1 lands):
```bash
# failed_single from the dogbone route JSON_SUMMARY, minus the skipped-dogbone nets
# (skipped list: qfp_dogbone_fanout.py ... -v | grep skip)
```
Use the routing diagnostics skill / `routing_diagnostics.py` classifier on each
failed net to label the failure mode (boxed-in vs. congestion vs. local blocker).

## Iteration plan (bounded)
1. **Diagnose** each of the ~4 with `routing_diagnostics` + `blocking_analysis.py`
   — is it congestion (no free corridor) or a rippable local blocker?
2. **Targeted rip-up/reroute** for blocker cases: raise `--max-ripup` *only for
   these nets*, or use `rip_up_reroute.py` / `reroute_loop.py` on the named nets.
   Gate on no DRC/connectivity regression.
3. **Layer-bias**: try escaping these specific pads to the *other* inner layer
   (In2 vs In1) so they don't fight the A1 escapes for the same corridor (ties
   into A1's parity-layer change).
4. If a net is genuinely congestion-bound, record it as the honest floor.

## DONE when
- Full kit pipeline routed_single increases by the recovered count, DRC=0,
  connectivity/orphans not worse, `pytest tests/ -q` green, `--no-dogbone`
  control still 121.

## STOP / escalate when (hard budget)
- ~6 iterations. Any net that resists targeted rip-up + layer-bias is
  **congestion-bound → hand to Tier-3 doc-05A** (global congestion router /
  per-pin layer assignment, `07_standing_backlog.md`). Record which nets and why.

## Starting points
- `routing_diagnostics.py`, `blocking_analysis.py`, `rip_up_reroute.py`,
  `reroute_loop.py`; the `diagnose-routing-failures` skill.
- `qfp_dogbone_fanout.py` inner-layer selection (shared with A1).

## Anti-goals / dead-ends
- doc-02 push-and-shove was REFUTED on kit (rip whole blocker net recovered
  0/6 — the gap is pad-pitch-bound, not movable-copper-bound). Do NOT re-try
  shove here; use it only on a genuinely *track*-congested fixture.
- Do NOT build the global router in this loop — bounded fixes only.

## RESULT — 2026-06-16 (NO-GO: congestion-bound → Tier-3 T3f / doc-05A)

**The exact set this run.** A fresh kit dogbone+route (silkroute `dc51084`, routed
to /tmp — no fixtures/code touched) reproduced **routed_single 184/207** exactly
(deterministic Rust router). `failed_single` = 23; subtracting the **27**
skipped-dogbone nets (A1's domain) leaves C's **4 single-ended placed-but-failed
nets: `/DTIN0`, `/URTS0`, `/URXD0`, `/URXD2`** — plus 13 multipoint nets with
unconnected taps (`/CLKMOD0`, `/CANRX`, `/QSPI_CS1`, `/UCTS1`, `/VDDPLL`, …;
195/208 tap pads).

**Diagnosis — congestion-bound, not rippable-blocker-bound.** The router's own
rip-up machinery did the work item C's step 2 proposes, exhaustively: it extended
rip-up to the `--max-ripup 10` ceiling, ripping dozens of nets at every depth
N=2..10 (`/RSTI-`, `/RCON-`, `/IRQ-1`, `/XTAL`, `/QSPI_CS1`, `/DDAT0`, …), and
**every reroute retry failed** — `REROUTE RETRY FAILED (N=1..8)`, with
`ripup_success_pairs=[]`, `rerouted_pairs=[]`, `layer_swaps=0`,
`single_ended_target_swaps=[]` in the JSON summary. The frontier is blocked by
*multiple* nets near both source and target (e.g. `/DTIN0`: 5 cells, all near the
source) — there is no free corridor to reroute into.

**Why the bounded levers are exhausted (the STOP condition):**
- *Step 2 (raise --max-ripup for these nets):* already at 10 and exhausted — the
  router ripped local blockers at every depth and could not reroute a single net.
- *doc-02 push-and-shove:* REFUTED on kit (0/6, pad-pitch-bound — not movable).
- *Step 3 (per-pin In1/In2 layer-bias):* not attempted, and the evidence predicts
  it fails or backfires — `layer_swaps=0` means the router never found a beneficial
  layer swap for these nets, In2 is itself saturated in the dense U102/U301 escape
  fields, and A1 proved that changing the escape set *displaces* the global route
  net-negatively (it would threaten the 184 floor for a predicted-zero gain). Proper
  per-pin layer assignment is a *global* problem → doc-05A, not a one-off bias in a
  bounded loop (the anti-goal forbids building the global router here).

**Verdict.** Honest floor **184/207** (`--no-dogbone` control = 121, per A1). The 4
placed-but-failed nets + the multipoint-tap failures are **congestion-bound and
handed to Tier-3 `07_standing_backlog.md` T3f (doc-05A: global congestion router /
per-pin layer assignment)**. No code shipped — this is a diagnostic NO-GO.
