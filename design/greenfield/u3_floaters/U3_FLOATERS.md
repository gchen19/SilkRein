# u3 (BQ25622) unplaced floaters — what they are, what's recognisable, what's blocked

*greenfield-sch-motifs, 2026-06-21. Renders in `./renders/`. Companion metric:
the `floating_unplaced_part` oracle rule (commit 0993d69) tracks these.*

`cluster_u3` is the messiest cluster: **8 parts float** at their original PCB
positions because no recogniser claims them, so they land wherever they sat on the
board, overlapping the synthesized layout (`renders/u3_floaters_baseline.png`).
They are the cause of u3's lethals (`wire_through_body`, `inter_net_wire_overlap`,
`body_overlap`, `annotation_over_foreign_body`). This documents how each floater is
structured, which are fixable, and why the rest are **blocked by the cluster-cut
data, not the recogniser** — so a fix can be aimed correctly.

---

## 1. The 8 floaters, classified

| part | what it is | net structure | status |
|------|-----------|---------------|--------|
| **D5** + **R29** | Green status LED on **PG** | `+3V0 → D5 → Net-(D5-Pad1) → R29 → BQ25622_PG` (PG = U3.3) | **RECOGNISABLE** ✅ — built, works, but placement-blocked (§3) |
| **D6** + **R30** | Yellow status LED on STAT | `+3V0 → D6 → Net-(D6-Pad2) → R30 → BQ25622_STAT` | **BLOCKED** ✗ — STAT never reaches U3 (§2) |
| **R7** | STAT pull-up | `+3V0 — R7 — BQ25622_STAT` | **BLOCKED** ✗ — STAT never reaches U3 (§2) |
| **R8** | CE pull-down | `GND — R8 — BQ25622_CE` | **BLOCKED** ✗ — CE never reaches U3 (§2) |
| **C4** | BTST bootstrap cap | `Net-(C4-Pad1)=SW(L1.1) — C4 — Net-(C4-Pad2)=BTST(U3.1)` | recognisable in principle; SW node is far from BTST (§4) |
| **J7** | DNP 2-pin connector | no in-cluster net | benign placeholder; a real build drops or places it |

So of the 8: **1 indicator (D5/R29) is genuinely recognisable**, 4 (D6/R30/R7/R8)
are blocked by a data artifact, C4 is a special-case bootstrap, J7 is DNP.

---

## 2. The data artifact — STAT/CE/PG don't all reach U3

The recogniser places a satellite by anchoring it to an **IC pin on its net**. For
half the floaters, **that pin doesn't exist in the spec**:

```
U3 pin 10 "STAT"  → net  Net-(U3-Pad10)     (a port stub)
R7, R30           → net  BQ25622_STAT        ← a DIFFERENT net, no U3 pin on it
U3 pin 14 "CE"    → net  Net-(U3-Pad14)     (a port stub)
R8                → net  BQ25622_CE          ← a DIFFERENT net, no U3 pin on it
```

In the extracted board data (`solar_charger/extracted_with_purposes.json`) U3's
STAT and CE pins are on auto-named `Net-(U3-PadN)` nets, while the named
`BQ25622_STAT` / `BQ25622_CE` nets (carrying R7/R30/R8) are **electrically
separate**. The cluster cut faithfully preserves that split, so R7/R8/D6/R30 form
little islands with **no connection to U3** — there is nothing to anchor them to.
(PG is the exception: `BQ25622_PG = {R29, R9, U3.3}` — PG *does* reach U3.3, which
is why D5/R29 is recognisable.)

**This is an upstream data inconsistency, not a recogniser bug.** No layout logic
can place a part relative to an IC it isn't connected to. The fix lives in the
extraction / net-naming (merge `Net-(U3-Pad10)` with `BQ25622_STAT`, etc.), after
which the same recognisers below would handle D6/R30/R7/R8.

---

## 3. The rail-anode status-LED recogniser — built, correct, placement-blocked

The existing indicator recogniser (`auto.py` block 2) only matches a **GND-cathode**
LED (`IC pin → R → LED → GND`). u3's LEDs are **rail-anode**: the anode is on the
rail and the IC pin sinks current to light it (active-low status):

```
+3V0 ──▶|── (Net-(D5-Pad1)) ──[R29]── PG (U3.3)        the LED is ON when PG is low
       D5
```

A `rail_anode` variant was prototyped this session (recogniser branch +
`rail_anode_indicator` motif): it **recognises D5/R29 and draws the chain correctly**
— `PG → R29 → D5 → +3V0` as a clean vertical indicator (see the placed Green-LED
column in `renders/u3_rail_anode_attempt.png`). The recogniser/motif are sound.

**But it can't land cleanly on u3, so it was reverted.** Placing D5/R29 dropped 5
HARD defects (the floating LED's own overlaps) but **added a lethal + a short** — its
column collides with the **other** floaters (D6/R30/R7/R8) that are still pinned at
their board positions and *cannot be moved* (§2). On a cluster where 4 parts float
uncontrollably, placing a 5th well doesn't help — it just runs into them. This is the
same wall the prior session hit ("built + reverted — placement-bound in U3's
saturated edge"); now the cause is pinned down: **it's the co-floaters, not the lane.**

The recogniser is therefore best validated on an **isolated toy fixture** (a clean IC
with one rail-anode status LED), where it produces a lethal-clean, netlist-whole
result — then revived for u3 once §2 is fixed.

---

## 4. C4 — the bootstrap cap

`C4` (47 nF) bridges `BTST` (U3.1) and the switch node `SW` (L1.1). In a real layout
the bootstrap cap sits right between the BTST and SW pins. Here `L1` (the inductor /
SW node) is placed by the cut-SW buck motif far from BTST, so a faithful bootstrap
cap would need a long BTST→SW wire. Recognisable (a cap from an IC pin to the SW
node) but low-value until the buck/SW placement gives it an adjacent home.

---

## 5b. UPDATE (2026-06-21) — the reconciliation is IMPLEMENTED (opt-in)

`reconcile_split_pin_nets()` (in the cut module) merges `Net-(U3-Pad10)→BQ25622_STAT` and
`Net-(U3-Pad14)→BQ25622_CE`. Surgical: only u3 matches (u2/u4/u5 have no `<ICprefix>_<pin>`
named net for their isolated pins). Verified — with `--reconcile` (or `build_subspec
reconcile=True`): **R7 (STAT pull-up) + R8 (CE pull-down) become genuine pulls that get
PLACED**, D5/D6/R30 a real STAT indicator (recognised motifs pullup 3→5, indicator 1→2,
floater 8→6).

**It is OFF by default** on this branch, and lands together with two pieces:
1. **The IO-label spurious-label suppression** (E-B1a/B1b — moved to a separate branch to
   avoid a collision). Without it the reconciliation's new pull/indicator labels pile onto the
   un-suppressed dangling labels and regress the clutter floor (u3 `label_in_body` 2→4,
   `label_over_pin` 6→8). With it, the ratchet's reconciled u3 debt `{1,7,4}` matches → green.
2. **The fan-down placer** (Track A, `io_labels/EXPERIMENTS.md`). Once STAT/CE are real nets,
   the SATURATED u3 edge can't place all of R7/R8/D5/D6, so the measure-and-choose floats the
   LEDs → their now-connected pins read UNCONNECTED in ERC. The fan-down (density-triggered
   vertical pull/indicator column) gives the edge room.

So the blocker has moved from DATA (solved here — correct copper) to PLACEMENT + the label
suppression. Flip `reconcile=True` once both are present — a one-flag change.

## 5. Recommendation (for discussion)

- **The metric is in place** — `floating_unplaced_part` ratchets the count
  (u3 = 8) so any progress is measured.
- **The blocker is the data (§2), not the recogniser.** The highest-leverage fix is
  upstream: reconcile the U3 pin nets with the `BQ25622_*` named nets in the cluster
  cut / extraction. That unblocks D6/R30/R7/R8 **and** lets the (working) rail-anode
  recogniser place all three status LEDs.
- **Land the rail-anode recogniser on a toy fixture** to ship the capability cleanly,
  independent of u3.
- Treat C4/J7 as low-value tail (bootstrap needs SW-adjacency; J7 is DNP).

In short: u3 won't get clean by adding recognisers alone — 4 of its 8 floaters have
no electrical path to U3 in the current data. Fix the net reconciliation first.
