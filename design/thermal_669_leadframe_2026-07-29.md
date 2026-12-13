# SR-669 — a lead frame is a distributed source, and what the cross-check may claim

**Date:** 2026-07-29
**Issue:** SR-669 (follow-on to SR-636 / PR SR-640)
**Branch:** `fix/669-leadframe-courtyard` (stacked on `fix/636-exposed-pad-geometry`)

SR-636 flagged one open lever: BQ25622 stayed unbracketed by the JEDEC
cross-check even at 36 vias, and the suspected cause was that a lead-frame heat
source is modelled as **one equal-area disc**, ignoring that the leads ring the
package. Chasing it produced a fix — and a second finding that changes what the
cross-check is allowed to claim.

## Finding 1 — the concentrated-disc approximation is real

A distributed source spreads better than a concentrated one of equal area, so
collapsing the lead frame into a disc of *pad-metal* area over-states spreading
resistance.

| BQ25622 source extent | θJA over 0–36 vias | published | best err |
| --- | --- | --- | --- |
| pad metal 3.30 mm² (shipped) | 64.9 – 80.6 | 60.1 | +7.9 % |
| pad bbox 9.86 mm² | 62.3 – 73.5 | 60.1 | **+3.6 %** |
| courtyard 13.32 mm² | 61.6 – 71.6 | 60.1 | +2.4 % |

**The pad bounding box wins over the courtyard**, despite scoring slightly
worse, because:

* the courtyard is **absent from 2 of the 6** footprints in this repo
  (RVC0020A, RWL0009A both have none), whereas a bbox needs only pads;
* `analyze_thermal` reads `.kicad_pcb` pads and has no courtyard at all, so a
  pads-only rule is the *only* way the board path and the pre-layout path can
  agree about the same part — the consistency requirement SR-636 set;
* it is the actual metal envelope rather than assembly clearance, and being
  smaller it errs pessimistic.

Only ~20–35 % of that envelope is metal, which argues for an added constriction
term. **The data does not support one**: the bbox model is still pessimistic at
+3.6 %, and a constriction would push it further the wrong way. Left out.

## Finding 2 — the cross-check is not a gate without an exposed pad

Backing the board out of published data
(`implied board = published θJA − composable θJC`) against what the board model
produces:

| part | exposed pad? | implied board | our board | ratio |
| --- | --- | --- | --- | --- |
| TPS61235P | yes (θJC-bottom 1.6) | 27.1 | 27.3 | **0.99×** |
| TPS25810 | yes (θJC-bottom 4.2) | 35.1 | 24.5 | 1.43× |
| BQ25622 | **no** (θJC-top 42.1) | 18.0 | 21.5 | 0.84× |
| MAX38641 | **no** (θJC unqual. 122) | 101.6 | 22.8 | **4.46×** |

The board model tracks the measurement wherever the composition is physically
sound — an exposed pad means θJC(bottom) really *is* the path into the board.

For a package **without** one there is no such quantity. Heat leaves through
the leads, and the junction-to-lead resistance is **not published by any
vendor**; θJC(top) describes the path up through the mould compound, which is
not the board path. So the 0.84×–4.46× spread on those parts is the residual of
composing a resistance that does not belong in that series — not board-model
error. MAX38641 is what that mismatch looks like when the package is tiny and
its lead path dominates; BQ25622 landing at 0.84× is closer to luck than to
validation.

`jedec_cross_check` now returns `gate_valid` + `gate_valid_reason`. It still
computes `error_pct` (it is informative), but the flag stops that number
reading as a verdict.

**This retires the SR-636 note** that BQ25622's non-bracketing indicated a
board-model gap. It partly did — finding 1 — but the larger part is that the
comparison was never valid for that part.

## Net effect

```
                     SR-636            SR-669        gate?
TPS61235P (EP)      +0.8 %          +0.8 %       valid
TPS25810  (EP)     -27.0 %         -27.0 %       valid
BQ25622   (no EP)  +11.8 %          +7.1 %       NOT a gate
MAX38641  (no EP)      n/a         -34.5 %       NOT a gate
```

Exposed-pad parts are untouched (the envelope rule only fires without one).

## Still open

1. **No vendor publishes junction-to-lead**, so no-EP packages cannot be gated
   against measurement. A two-resistor / DELPHI compact model is the real
   answer — out of scope here, and worth its own issue if the need becomes
   pressing.
2. The metal-fraction constriction is deliberately absent (see above); revisit
   only with data that shows the model turning optimistic.
3. TPS25810's −27 % remains unexplained by geometry — it is an exposed-pad
   part, so it *is* a valid gate and the residual is a genuine open question.
