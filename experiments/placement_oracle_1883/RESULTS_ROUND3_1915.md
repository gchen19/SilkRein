# SR-1915 — round 3: the same placements on main after SR-1899 and SR-1895

2026-10-03, main at bb3f4ed8 (adds SR-1907 connector arrangement + outline check,
SR-1908 net classes clamped to the fab profile, SR-1904 scorer parse). Protocol as
`RESULTS_RERUN_1898.md`: `rp2040_min`, 2 layers, `autoroute(engine="freerouting")`,
the six recorded agent placements rebuilt and re-routed, no new agent runs.
One route per board (routing was measured deterministic in SR-1898).
Rows: `data/round3_outcome.json`.

| board | outline mm | round 2: unc + DRC | round 3: unconnected | round 3: DRC errors | round 3: unc + DRC | vias | track mm |
|---|---|---|---|---|---|---|---|
| blind_1 | 64 × 36 | 2 | 1 | 0 | **1** | 62 | 1140 |
| blind_2 | 64 × 36 | 8 | 5 | 0 | **5** | 56 | 1120 |
| blind_3 | 64 × 36 | 8 | 6 | 0 | **6** | 79 | 1235 |
| oracle_1 | 64 × 36 | 2 | 2 | 0 | **2** | 68 | 1128 |
| oracle_2 | 64 × 36 | 5 | 1 | 0 | **1** | 66 | 1222 |
| oracle_3 | 64 × 36 | 3 | 2 | 0 | **2** | 61 | 1184 |
| `place_board`, 64 × 36 requested | 64 × 36 | not legal | 26 | 5 | **31** | 105 | 1827 |
| `place_board`, own outline | 65 × 66 | 32 (at 56 × 146) | 2 | 0 | **2** | 146 | 2567 |

## Reading
- **Every agent board is now DRC-clean.** SR-1908 removed the last error kind
  (`drill_out_of_range` on the USB pair). The cost of the legal, larger pair
  via is in connectivity: open nets over the six boards went 14 → 17, moving
  both ways per board (blind_3 2 → 6, oracle_2 unchanged at 1, blind_1 2 → 1).
- **`place_board` now produces a legal board at the requested outline**
  (SR-1907: J3 on the bottom edge, J4 and J2 on top, USB on the left; 0 pads
  outside, was 36). It still routes far worse than any agent placement on the
  same outline: 26 open + 5 `copper_edge_clearance` against 1–6. Its ratsnest
  explains it — 577 cross-net crossings and 1627 mm, against 50–70 and
  840–905 mm for the agents. The connectors are on the right edges; the
  interior is not arranged around the MCU's pin order.
- **Given its own outline the tool is now close to routable**: 65 × 66 mm
  (1.85× the area of the agent boards, down from 3.6×), 2 open nets, 0 errors
  — the same primary as the best agent boards, paid for in area, 2.2× the
  vias and 2.2× the track.
- **Report vs no report:** blind 1 / 5 / 6, report 2 / 1 / 2. With the router's
  via errors out of the way (rounds 2 and 3) every report-arm board is at or
  below the blind arm's median, but the ranges still overlap (blind_1 is the best board in this round) and n = 3;
  by the pre-registered reading this is still not a detectable effect. It is
  the first round where the direction is visible without router noise, and
  the case for a larger replication is better than it was.
- **The new outline check sees what the agents could not.** Five of the six
  agent placements have a courtyard 0.06–0.20 mm past the board edge (pads
  inside). KiCad DRC does not report it; `outline_fit` does.

## Where this leaves the tool
At a requested outline the gap to an agent is now interior arrangement, not
legality or connectors: crossings 577 against ~60. That is the lever to pull
next for `place_board` (pin-order-aware placement around the main IC), and it
is measurable route-free with the crossings count that SR-1904 made trustworthy
on saved boards.
