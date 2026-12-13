# P2 — the hot-loop lever: measured, and it trades routability for the rubric (2026-06-22)

Follow-up on `[[placement_levers_p2_2026-06-22]]`, which identified `loop` (w=3.0,
the heaviest archetype) as the genuine placement lever on the genuine boards
(bq25622 loop margin 0.61, meas 3.48 nH vs L_max 1.95; adp5052 0.69). **Result:
the loop's apparent headroom is NOT realizable — it is either DRC-dirty (caps
must overlap) or, where DRC-clean, it worsens real routability. Do not ship a
hot-loop tighten. The loop residual is structural; the real fix is return vias
(via-stamp stage), not placement.**

Harness (reproducible): `_measure_bq_loop_p2` (per-cap quad decomposition),
`_loop_floor_experiment_p2` (achievable-floor + DRC + routability A/B).

## How the loop is driven
`mounting_loop_inductance` is `L ∝ (pin→cap run + cap→return run) / trace_width`
per hot-loop cap (`ac_pdn.py:139`). Decomposing bq25622's 3.48 nH:

```
C1 (PMID decouple) pin->cap 1.57mm  cap->ret 2.07mm  L 0.65 nH   <- well placed
C2 (PMID bulk)     pin->cap 4.11mm  cap->ret 5.00mm  L 1.57 nH   <- worst
C3 (VBUS decouple) pin->cap 2.58mm  cap->ret 4.66mm  L 1.26 nH
```

Arithmetic that looked promising: 3 caps each as tight as C1 (0.65 nH) ≈ 1.95 nH
= exactly L_max. So the target looked reachable by tightening C2/C3.

## Why it isn't reachable
Three measured walls, each fatal:

1. **Shared pin.** C1 (decouple) and C2 (bulk) are both on PMID pin 17 — they
   must STACK. They cannot both reach the floor; the bulk is forced one cap-body
   out. The forward run is already near the `_proximity_floor` (C1 hits 1.57 mm).

2. **DRC-dirty headroom.** Manually pulling all three caps to the floor drops the
   loop to 2.42 nH (margin 0.61→0.88) — but it creates **2 hard DRC violations**
   (the stacked caps overlap). A collision-aware inward slide (bisect the move,
   keep only the fraction that doesn't raise courtyard overlap) moves them
   **zero** distance on bq: the caps are already courtyard-packed. So 3.48 nH is
   the DRC-clean floor for bq's placement.

3. **Routability cost where headroom IS clean.** adp5052 (bigger, looser 4-layer)
   DOES have collision-free inward room — a tighten there cleanly improves the
   proxy (loop 6.09→5.82 nH, score 0.728→0.753, hard-DRC still 0). But the KRT
   probe shows it **breaks routability: placement_bound [] → ['BST2','VOUT3']**.
   Pulling the input caps inward crowds the IC's pin-escape area. The proxy gain
   is bought with real un-routability — the exact "proxy≠outcome / don't trade
   routability for a rubric tick" trap the kickoff forbids.

A `tighten_hot_loop` opt-in pass was built and measured against all three
(collision-aware slide, default-off byte-identical) — then **reverted**: its only
non-no-op effect (adp5052) is net-negative on the real outcome.

## The real lever is elsewhere
For every bq hot-loop cap the RETURN run (`cap→ret`) is the larger term, because
the metric models the return as lateral copper to the IC ground pin. On a 4-layer
board the physically-correct hot loop drops a **return via at the cap's ground
pad** straight to the GND plane (`cap→via ≈ 0`), which both shrinks the real loop
and is exactly the **`via_stitch`=0 gap** flagged in `[[placement_levers_p2_
2026-06-22]]`. That lives at the via-stamp stage (routing-thread surface), not
placement, and would also need the loop metric to credit return vias.

## Conclusion
The hot-loop lever is a measured dead end *for placement*: no DRC-clean headroom
where it matters (bq packed), and where room exists (adp5052) tightening trades
routability for the rubric. Third instance this session of the same lesson — the
decap fan HURTS tps65263, isolation is a package floor, loop-tighten breaks
adp5052 routing. The honest next step for the loop is **return-via stamping**
(coordinate with the routing thread), not a placement pass.
```
