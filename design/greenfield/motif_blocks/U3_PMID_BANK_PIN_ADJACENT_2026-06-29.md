# U3 C2/C3 PMID bank — pin-adjacent origin investigated → CONGESTION-BOUND

**Session 15 · branch `greenfield-sch-motifs` · NEXT_SESSION_2026-06-29 item A.**
Verdict: the C2/C3 PMID decap bank **cannot** ship pin-adjacent without a net-worse board. The
user-endorsed `critical_attach_far` exemption (2 banked softs) is the correct call. No code shipped —
the `pin_adjacent` origin variant was prototyped, proven inert/net-negative by an exhaustive oracle
sweep, and reverted (byte-identical to HEAD).

## The goal (item A)
Drop U3's 2 endorsed `critical_attach_far` softs by standing the C2/C3 comb in a clear lane within
decoupler distance of PMID instead of a bus-length outboard (`array_origin="outboard"` flings it
54–62 mm out). Framed in the kickoff as the "tractable, lower-risk" decap item.

## Why it can't be done — the geometry
PMID is **pin 17, a right-edge pin at (189.23, 25.4)**, sitting in the MIDDLE of a dense 9-pin column
(pins 10–18 stacked at 2.54 mm pitch, y = 22.9 … 43.2). The buck output **inductor L1 (200.66, 27.94)**
and **R8 (200.66, 38.1)** sit immediately outboard. So PMID's entire <20 mm neighbourhood is filled by
(a) the pin-stub column and (b) the L1/R8 output ring.

Cap thresholds (the binding constraint): **C3 = 0.1 µF → decoupler, 20 mm**; C2 = 10 µF → bulk, 40 mm.
C3's 20 mm is what must be met.

## The proof — exhaustive oracle sweep
A `pin_adjacent` origin variant (clear-spot search: dodges placed bodies + the IC's other pin stubs,
scans tangential lanes + outward gaps, keeps the clear candidate nearest the pin) was prototyped, then
**every** clear comb origin within 20 mm of pin 17 was built and scored by the real oracle
(`score_placement`, in-process `diagnose`):

| origin | maxdist | oracle lex |
|---|---|---|
| outboard winner (reference) | 54–62 mm | **(0, 0, 6, 7)** ← 2 banked softs exempt from ranking |
| (190.2, 31.4) best pin-adjacent | 10.5 mm | (0, **3**, 6, 15) |
| (196.2, 23.4) | 14.8 mm | (1, 0, 4, 11) |
| (193.2, 27.4) | 11.8 mm | (1, 0, 5, 13) |
| …every other <20 mm spot | — | ≥1 lethal **or** ≥3 hard |

The best clean (0-lethal) pin-adjacent layout is **(0,3,6,15)** — it trades the 2 SOFT for **3 HARD**
(C3 body crossed by foreign wire, L1's reference label over C2, a wire raking L1's body) plus worse
cosmetics. HARD ≫ SOFT lexicographically, so it is strictly worse. Every spot closer than ~14 mm rakes
the pin-stub column (`wire_over_pin_stub` / `wire_through_foreign_pin` on pins 12–18); every spot at the
pin's y-row collides with L1 (`wire_through_body`, `annotation_over_foreign_body`). There is no win.

## Conclusion — same class as item B (single-cap stranding)
The bank is **congestion-bound**, not placement-tunable: the inductor abutting PMID + the dense pin
column leave no lane the comb's body + GND bus + tie-leg + GND glyph can occupy within C3's 20 mm
without raking neighbour copper. Forcing adjacency would need either a different (vertical-stack) cap
motif that still doesn't fit the ~9 mm gap between the pin column and L1, or relocating L1 (disturbs the
buck output stage — out of scope). Not worth it against a user-endorsed exemption.

**Action taken:** reverted the prototype (`array_origin="pin_adjacent"` + the strategy entry); corpus
byte-identical to HEAD, oracle still lethal 0 / hard 0, U3 still `(0,0,6,7)`. The 2 banked
`critical_attach_far` remain a deliberate, reported, exempt-from-ranking PCB-layout-intent trade.

**Lesson (re-confirmed):** validate a placement lever against the REAL detectors over the WHOLE
neighbourhood — a "clear of bodies" spot is not clear of pin stubs, and the comb's own wiring (not just
its caps) is what rakes. A part stranded outboard is often stranded to dodge congestion the cap
positions alone don't reveal. See [[U5_INPUT_CAP_BANK_2026-06-28]], NEXT_SESSION item B.
