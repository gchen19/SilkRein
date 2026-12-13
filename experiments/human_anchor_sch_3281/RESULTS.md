# SR-3281 — schematic human-anchor ballot: results (2026-12-09)

Pre-registration: `PREREGISTRATION.md` (committed 2026-12-06, before any answer). The ballot was answered
on 2026-12-09: 40 of 40 pairs in one pass, about 20 minutes. No API call was made for this write-up.
The answers file stays at `~/silkroute-eval-data/sch_anchor_3281/` and is not committed (build
`7d6bc82114d4` matches `kit/sealed/build.json`). `answers_coded.json` holds the human's answer per pair
in base/head terms, the judge's verdict and the one-line reason verbatim. It holds no times.

    kicad_mcp/.venv/bin/python experiments/human_anchor_sch_3281/score_ballot.py \
        --answers ~/silkroute-eval-data/sch_anchor_3281/sch_anchor_3281_answers.json

## Numbers

Controls: **4 of 4 TIE**, so the ballot is valid.

| set | n | agree | tie-move | flip | human head / tie / base | judge head / tie / base | sign test (human) |
|---|---|---|---|---|---|---|---|
| r2 | 11 | 7 | 2 | 2 | 11 / 0 / 0 | 7 / 2 / 2 | p = 0.001 |
| r3 | 14 | 10 | 2 | 2 | 14 / 0 / 0 | 10 / 2 / 2 | p < 0.001 |
| r4 | 11 | 8 | 2 | 1 | 10 / 1 / 0 | 9 / 1 / 1 | p = 0.002 |
| pooled | 36 | 25 | 6 | 5 | **35 / 1 / 0** | 26 / 5 / 5 | p ≈ 6e-11 |

## Against the pre-registered reading

- **Judge anchored on these pairs?** **No.** The rule allowed at most 4 flips and there are 5. Every
  flip runs the same way: the judge picked base and the human picked head.
- **SR-3000's case supported by the human?** **Yes.** Head > base, 35 to 0, p ≈ 6e-11. The judge's
  26 / 5 / 5 understates the human's preference rather than overstating it.

## The caveat that governs both: one criterion decided the ballot

All 36 reasons name the crystal connection ("crystal connection", "crystal oscillator wired
connection"). SR-3000's head is precisely the change that wires the crystal and its load caps to the
OSC pins. The pairs therefore differ most visibly on one feature, and the human treats that feature as
convention-defining. The one TIE (nrf52810) is the one pair where the human weighed something else
against it ("antenna connection logic better on A").

What this ballot therefore measures:

- **It shows** that a human ranks "crystal wired at its pins, in the usual form" above the text overlap
  and crossings the judge's prompt puts first and second. That is a priority ordering the judge prompt
  does not encode. The prompt lists "common circuits drawn in their usual form" under priority 3.
- **It does not show** whether the human agrees with the judge on priorities 1 and 2 (misleading
  connectivity, illegible text). On these pairs those never decided a vote. The 5 flips are exactly the
  pairs where head wires the crystal but adds clutter, and the judge's reasons name that clutter:

| pair | judge (base) said of head | human (head) |
|---|---|---|
| r2 rp2350a | SWCLK label on J1's pins; XTAL_R / XOUT labels collide with R1 | crystal connection |
| r2 usb2514b | long RBIAS wire crossing pin wires 27, 30, 31, 26, 11 and the XOUT label | crystal attached, more wires instead of labels; "both should have a fanout to reduce clutter" |
| r3 ksz8081 | long wires across the sheet and through other nets; R3 over PHY_RST | crystal connection |
| r3 pic18f45k50 | J1 D+/D- run into J2's area; USB labels over pins | wired crystal connection |
| r4 mcp2517fd | crystal, C1/C2, R1, J1 crammed round U1; labels overlap | crystal connection |

So the 5 flips are not judge noise. They are a real disagreement about weighting: the human puts the
crystal convention first, and the judge puts clutter first.

## What follows

1. **For SR-3000:** the human evidence supports the crystal change more strongly than the judge did.
   It is silent on the clause-4 regressions (dp83848 / ksz8081 struck labels), because a struck label
   never outweighed a wired crystal on this ballot.
2. **For the judge:** these pairs neither anchor it nor refute it on priorities 1 and 2. A follow-up
   ballot needs pairs that **do not differ in one dominant convention**. Two sources: base-vs-head goldens
   of sch_gd PRs that leave the crystal alone (label / glyph / rescue changes such as SR-3274's dp83848),
   or SR-3000 pairs where both sides already wire the crystal.
3. **Prompt question (a decision for the user, not made here):** should "a standard sub-circuit drawn
   in its conventional form (crystal + load caps at the OSC pins)" move up from priority 3? Changing the
   prompt is a pre-registration amendment under the judge-schematic skill, and it would need a re-judge
   of the calibration pairs.
