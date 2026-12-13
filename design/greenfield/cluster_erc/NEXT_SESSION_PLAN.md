# Cluster ERC repair — next-session plan (u2–u5)

Goal: drive the four real solar clusters to **`netlist_ok=True` + ERC-clean** (the completeness
bar `erc_floor.py` enforces). Today: 0/4 clusters complete (synthetics 7/7). The T-junction
serializer fix (`5e0c1cc`) already bonded the boost inductor rail-end (u2 unconn 2→1).

## Break inventory (measured, `stitch`/`erc_floor` — emit_only singletons = islanded pins)
| Cluster | unconn | shorts | islanded parts (what floated / didn't bind) |
|---|---|---|---|
| u2 | 1 | 0 | **C10** (2nd input decap, 1 pad); J3 (DNP) |
| u3 | 7 | 2 | **C4** (BTST cap, both pads); **D5/D6** (status LEDs); **R29/R30** (LED series-R); L1 (1 pin); J7 (DNP); U3.1 |
| u4 | 0 | 0 | **C23** (EN decap, both pads); TP1/TP6 |
| u5 | 2 | 0 | **R23/R24** (2 of 4 pull-ups); **R6** (REF divider, both pads → floats U5.9/10); **R27** (FAULT-LED series-R); TP2 |

## Meta-diagnosis (the ONE pattern behind ~all of it)
A spec net fragments in the emitted schematic whenever a part is **not claimed by any
recogniser**. Two sub-cases:
1. **Fully unclaimed** → the part keeps its board position and is wired to NOTHING (both pads on
   their own auto-named 1-node nets). C23, C4, D5, R6, R29, the DNP connectors, testpoints.
   These ARE the `floating_unplaced_part` oracle debt — now seen as the ERC break it always was.
2. **Label-tie that doesn't bind** → a part ties to a named rail by a LABEL, but the rail's
   wire-net isn't consistently named, so the label names a different net. C10, R23/R24, R27, R30.
   (The wire-touch half of this class — T-junctions — was the `5e0c1cc` fix.)

So: **ERC completeness is gated by recogniser COVERAGE + name-binding consistency, not by the
placer.** That reframes the whole repair.

## Answer: are the solvers known? — MIXED. Two tiers.

### TIER 1 — KNOWN (engineering, not research). Do these first; they close most of the ledger.
- **[K1] Generic unhandled-part netlist-closure fallback.** *The highest-leverage item.* Today
  the pipeline FLOATS any part no recogniser claims. Change that: place each unclaimed part in a
  free lane and emit a **net label on every one of its pins** (binds to its spec net by name).
  This GUARANTEES `netlist_ok` for all four clusters at once — ugly (auto-placed labeled stubs)
  but ELECTRICALLY COMPLETE. Then Tier-2 recognisers progressively make it pretty without ever
  risking connectivity again. Known approach (label-binding); experimentation only in free-lane
  placement + label de-collision. Closes: C23, C4, R6, R29, the testpoints, DNPs — most of the
  table. **Recommend building this FIRST** — it flips the ERC floor to green and changes every
  later motif from "fix a break" to "improve legibility."
- **[K2] Testpoint + DNP handling.** A 1-pin testpoint on a net, or a DNP connector, just needs a
  label tying it to its net (or a no-connect for true DNP). Trivial; subsumed by K1 but worth a
  dedicated clean motif. Closes: TP1/TP6/TP2, J3/J7.
- **[K3] Multi-part-per-(net,pin) name consistency.** `place_decoupling` (placer.py:~521) gives
  only the FIRST cap per `(net,pin)` the rail glyph; on a NAMED rail (`+VSYS`/`+3V0`, label-based)
  the siblings' label-only ties don't bind. Fix: when a named rail uses labels, ensure EVERY tie
  point (incl. the IC pin + first cap) carries the rail name, or wire siblings to the shared node.
  Same fix serves the u5 pull bank (R23/R24 share U5.5). Known; some golden churn to manage.

### TIER 2 — EXPERIMENTATION (new recognisers; validate on toy fixtures per the project method).
Each needs a new motif + a `build_<x>.py` toy that self-asserts netlist-whole before touching the
real cluster (the established toy-problem discipline). These IMPROVE legibility over K1's stubs.
- **[E1] LED status-indicator + series-R motif.** rail → R → LED → GND (or pin → R → LED). Closes
  D5/D6/R29/R30 (u3), R27 (u5). The rail-anode work (`build_rail_anode.py`) is a partial start.
- **[E2] Reference / FB voltage-divider motif (no-IC-output divider).** R6 (u5 REF/REF_RTN, both
  divider pins on the IC), R12 (u4 RSEL — currently mis-wired REVERSED, a real bug to fix). The
  existing `fb_divider`/`lm317_adj_divider` motifs don't claim these — investigate why (pin-role
  mismatch?) then extend or add a sibling.
- **[E3] Bootstrap / BTST cap motif.** C4 (u3, SW↔BTST cap). A 2-pin cap across two IC pins; the
  `decouple_bridge_grid` may be close — investigate.

### TIER 3 — DEPENDS ON STITCHING (u3 specifically).
u3 is the data-blocked cluster: S0's census proved **board-wide `reconcile_split_pin_nets` fixes
U3 STAT/INT/CE** (3 pins), but u3's ISOLATED cut can't see those cross-cluster named nets. So part
of u3's repair is not a per-cluster fix at all — it needs the **stitching context** (run reconcile
board-wide before cutting). Sequence u3's final close AFTER the stitching S0→S2 work, or run the
board-wide reconcile as a pre-pass. Partly proven (S0), partly pending the stitch pipeline.

## Recommended ordering for next session
1. **K1** (generic netlist-closure fallback) → ERC floor flips toward green across all clusters;
   re-baseline the floor debts to the new (lower) unconnected counts.
2. **K3** (name-binding consistency) → fixes the label-tie family cleanly (u2 C10, u5 pulls).
3. **K2** (testpoint/DNP) → tidy the trivial floaters.
4. **E1→E2→E3** (recognisers) → convert K1's ugly stubs into legible motifs, each toy-validated.
5. **Tier 3** u3 via board-wide reconcile / stitching.

## Verify every step
`erc_floor.py` (the hard gate — debt may only shrink) + the clutter/oracle floors (no legibility
regression) + **open the render** (K1's stubs must not pile; recognisers must read clean). Per the
ERC-is-the-completeness-gate rule, a cluster is only "done" at `unconnected=0/shorts=0/netlist_ok
=True`. Synthetics must stay complete throughout (K1/K3 touch shared product code → run the golden
harness, expect zero NEW failures vs the 17 pre-existing corpus env-noise fails).
```
.venv/bin/python ../experiments/greenfield_sch/erc_floor.py
.venv/bin/python ../experiments/greenfield_sch/clutter_floor.py   # + oracle_floor.py
.venv/bin/python -m pytest tests/test_golden_harness.py -q        # K1/K3 only
```
