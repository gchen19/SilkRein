# flasher_astable — a cross-coupled mirrored pair (2-BJT astable LED flasher)

Enrolled 2026-08-27 (SR-1237). The first gold in this corpus that is a **user's
hand edit of a sch_gd emit**: the machine drew the flasher-demo spec through
the `draw` surface (epic SR-1203), the user opened the result in KiCad and
re-drew it by *mirroring* — the drawing the solver could not reach.

## Circuit

Classic two-transistor astable multivibrator driving two LEDs. 11 parts, 8 nets.

```
   VCC ──┬──[LED1]──[RL1 470]──┬── COL1 ──┐            ┌── COL2 ──┬──[RL2 470]──[LED2]──┬── VCC
         │                     │          │            │          │                     │
        [RB1 47k]              │         C1 10u       C2 10u      │                [RB2 47k]
         │                     │          │            │          │                     │
        B1 ──────────────────[Q1]         └── B2 ─────[Q2]──── B1 ┘                    B2
                               │e                                │e
                              GND                               GND
```

`C1` couples Q1's collector (COL1) to Q2's base (B2); `C2` couples COL2 to B1.

## What the gold asserts

* **Facing.** `mirror y` on Q2, J1, LED1, LED2 and `mirror x` on RL1/RL2 make
  the two halves face each other, so every cross-coupling is a short direct
  wire: **1 net label** (COL1) and 23 wires, versus the machine's 6 labels.
* **Correctness.** Netlist-exact against `spec.json`; ERC 0; the one HARD is
  the GND glyph grazing `[Value] MMBT3904`, which the machine emit ships too.
* **Values.** C1 and C2 are both 10 µF *by design* (symmetric timing) — a
  review of the machine render flagged them as "the same" only because their
  captions were piled by the vertical-field artifact (SR-1234).

## Where the `draw` surface got to (SR-1237)

Two sidecars here are the measured answer; both are A/B cards from
`scripts/draw_ab.py <spec.json> --draw <sidecar>`, A = no `draw` = **(3,2,0,4),
2/6 signal nets drawn**. Both were measured on 2026-08-27, BEFORE SR-1251 —
re-run them today and each entry DECLINES over the fired `cross_coupled_pair`
(`pass "override": true to replace their pose`) and the card reads NEUTRAL,
because the A arm is now the recognizer's own (0,0,0,4) with 6/6 drawn. That
is SR-1205 working exactly as intended: a recognizer that owns the carrier beats
a pose over it, and the pose says so instead of half-drawing on top.

| pose | lex | drawn | net labels | verdict vs A |
|---|---|---|---|---|
| the 08-27 pose (`label` terminals only, pre-SR-1237) | (0,1,0,4) | 4/6 | 6 | IMPROVED |
| `draw_face_example.json` — the same, `"face": "right"` on the Q2 entry | **(0,1,0,3)** | 4/6 | 6 | IMPROVED |
| `draw_example.json` — `to` + `jog_mm` + `mirror` on the `to` step | (1,0,0,4) | **6/6** | **0** | IMPROVED |

So the flip pays on its own (one cosmetic), and `to` reaches what `label`
could not say: **every** signal net a drawn wire, zero net labels, HARD 1→0 —
at the cost of **one** `inter_net_wire_crossing`. That crossing was the gap
that was left, and it was a PLACEMENT gap, not a vocabulary one: the generic
placer put Q1 and Q2 ~74 mm apart on the SAME row, so every cross-coupling run
had to traverse that row and the two of them had to cross somewhere. A jog
sweep (6 x 6 x 4 = 144 combinations, both signs) found the crossing in every
single fully-drawn variant. The hand gold avoids it by STACKING the halves.

## Closed by SR-1251 — and the machine now beats the gold

`cross_coupled_pair` (the mirrored-pair recognizer, lane 3) stacks the halves
and PLACES the transistors, which no `draw` verb can do. With no sidecar at all
the production emit is

| | lethal | HARD | net labels |
|---|---|---|---|
| machine at enrollment (2026-08-27) | 1 | 2 | 6 |
| hand gold | 0 | 1 | 1 |
| **machine with SR-1251** | **0** | **0** | **0** |

— ERC 0/0, netlist-exact against `spec.json`, all six signal nets drawn as
wires. This is the first fixture in the corpus where the machine drawing scores
BELOW the user's hand-drawn reference, and the gold's own remaining HARD (the
GND glyph grazing `[Value] MMBT3904`) is one the machine no longer ships.

## Algorithm gap exercised (SR-1237)

Three measured reasons sch_gd could not produce this drawing when the gold
was enrolled — the first two are now closed:

1. ~~the `draw` grammar's only chain terminal is `label` — no `to` verb — so a
   pose cannot *say* "wire this on to that pin"~~ — **closed**, `to` (SR-1237);
2. ~~`mirror` exists in the IR (`placed_mirror`, op-amp motif only) but neither
   `PoseFrame.place` (rotations only) nor the generic placer's move set can
   apply it, so Q2 can never face Q1~~ — **closed**, `mirror` / `face` on an
   entry and `mirror` on a step (SR-1237);
3. ~~no recognizer models a cross-coupled discrete pair (`coupled_mirror`
   faces an IC to its consumer; `multi_channel_repeat` stamps PMIC channels)~~
   — **closed**, `cross_coupled_pair` (SR-1251). It was the binding one: it owns
   the PLACEMENT, and placement is where the last defect came from.

Machine floor at enrollment: `run_on_spec` ships (1,2,0,7) — one inter-net
crossing the mirrored drawing avoids — vs gold (0,1,0,7). Closing that gap is
the carrier for SR-1237's three lanes.

## Files

* `spec.json` — the flasher-demo spec (no `draw`: it is a golden-harness
  fixture, so the spec itself stays pose-free and the poses live beside it).
* `draw_example.json` — the fully-drawn pose (`to` + `jog_mm` + `mirror`);
  `draw_face_example.json` — the label-terminal pose with `"face": "right"`.
  Examples, not goldens: `.venv/bin/python scripts/draw_ab.py
  tests/datasets/hand_authored_references/flasher_astable/spec.json --draw
  <sidecar>` reproduces the cards above.
* `hand_wired.kicad_sch` — the user's gold, saved from KiCad 10.
* `hand_wired.png` — its render.
