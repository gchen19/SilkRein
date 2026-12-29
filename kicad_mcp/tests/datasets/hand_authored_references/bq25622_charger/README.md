# bq25622_charger — the asymmetric-body multi-side-decoupling case

**The primary reference fixture.** Captures every problem class
the cluster autoplacer is built to solve.

## Circuit

10 parts across 2 clusters.

**`charger` cluster** (8 parts):
- **U1** — BQ25622 charger IC. 18 pins. Lib body bbox is
  `(7.62, -25.40, 38.10, 5.08)` — i.e. the body sits **22.86 mm
  right of the symbol anchor**, the asymmetric case that broke
  the symmetric-half-extent keepout model (see
  `project_asymmetric_keepout_root_cause`). Pins 1–9 on the LEFT,
  pins 10–18 on the RIGHT.
- **C1, C2** — 1 µF VBUS decouplers on pin 18 (right side, top).
- **C3** — 10 µF PMID decoupler on pin 17 (right side, just below
  pin 18).
- **C4** — 100 nF SYS decoupler on pin 9 (**LEFT side, bottom**).
- **C5** — 100 nF REGN decoupler on pin 2 (**LEFT side, top**).
- **R1, R2** — 10 kΩ I²C pull-ups on SCL (pin 13) and SDA (pin 12),
  both right side.

**`led` cluster** (2 parts):
- **D1** — status LED.
- **R3** — 1 kΩ current limit.

STAT (U1 pin 10) is an open-drain output that pulls low while
charging, so it sinks the LED: +3V3 → R3 → `LED_A` → D1 anode
(pin 2), D1 cathode (pin 1) → `STAT_DRV` → U1 pin 10.

## What this fixture exercises

Every failure mode from the prior sessions surfaces here:

1. **Asymmetric body keepout** — U1's lib body is offset from the
   anchor by 22.86 mm. The default symmetric-half-extent keepout
   inflates U1's "phantom" footprint to ~2× the real size. K30
   then pushes U1 off-page on dense renders (the original
   solar_charger U3-at-y=-55.88 bug).
2. **Multi-side decoupling** — C1/C2/C3 belong on U1's right
   (VBUS/PMID), C4/C5 on the left (SYS/REGN). The current
   `snap_decouplers_to_consumers` stacks every decoupler east of
   the consumer chip; left-pin caps then have to route long wires
   across the body OR fall through to labels. The reference shows
   the pin-side-aware target layout.
3. **Cluster bbox overlap** — `led` and `charger` cluster
   rectangles can spill into each other if part positions push the
   `charger` cluster's east edge past `led`'s west edge. The
   `CLUSTER_BBOX_OVERLAP` HARD detector (added in commit `02501c2`)
   gates the autoplacer on this; the reference's polish locks in a
   non-overlapping spatial assignment.
4. **Connector-to-IC routing** — STAT_DRV connects U1 pin 10 (in
   `charger`) to D1 (in `led`). Cross-cluster nets should be net
   labels, not drawn wires. Reference layout shows STAT_DRV
   exiting U1's east edge as a label, entering `led`'s west edge
   as a label.

## What the hand-polished reference asserts

When you open `initial.kicad_sch` in KiCad and clean it up,
encode these conventions in `reference.kicad_sch`:

1. **U1 centered** in its cluster rectangle. Body visible.
2. **C1, C2 (VBUS, 1 µF) above pin 18** on the right side. Wires
   from C1.pin1, C2.pin1 to U1.pin 18 are short and don't cross
   each other.
3. **C3 (PMID, 10 µF) right of pin 17**, just below the C1/C2
   group. Different value, same side.
4. **C4 (SYS, 100 nF) below pin 9 on U1's LEFT side.** Crucially,
   NOT stacked with the right-side caps.
5. **C5 (REGN, 100 nF) above pin 2 on U1's LEFT side.**
6. **R1, R2 (I²C pull-ups)** right of pins 13/12, with `+3V3`
   power symbols pointing up.
7. **GND power symbols** below each cap, pointing down.
8. **VBUS / PMID / SYS / SCL / SDA labels** on the right edge of
   the cluster bbox (entering/leaving as labels — `charger`'s
   external interface).
9. **led cluster (D1 + R3) in a corner**, with STAT_DRV label
   shared between the two clusters. The two cluster bboxes
   **DO NOT overlap**.

## Why this is the gold standard

This fixture is the toy from `scripts/toy_asymmetric_ic.py`,
formalised. The toy script demonstrated the autoplacer can reach
lex `(0, 0, 16, 16)` from a broken-placer starting point, but
visually:

- C3 still ends up on the wrong side of U1.
- The cluster_charger sometimes stretches vertically more than it
  needs to.
- The autoplacer can't see "aesthetic correctness" — only the
  13-kind lex tuple.

Once `reference.kicad_sch` exists, the future
`test_hand_authored_corpus.py` gate can compare the autoplacer's
output to this reference and fail when the autoplacer's score is
worse than what the human can demonstrate is achievable. That
closes the [[feedback-dont-trust-lex-tuple-alone]] loop.

## Files

- `spec.json` — circuit definition. Includes the BQ25622 lib
  symbol block inline so the fixture is self-contained (no
  dependency on `solar_charger/` source).
- `initial.kicad_sch` + `initial.kicad_pro` — placer-driven
  starting point (regenerate via
  `python scripts/build_reference_fixture.py bq25622_charger`).
- `hand_wired.kicad_sch` + `hand_wired.kicad_pro` — the
  hand-polished gold standard. Seeded as a copy of
  `initial.kicad_sch` by the build script; edit in KiCad's GUI
  and save in place. The build script never overwrites it if it
  already exists.
- `initial.png` — preview of the initial layout.
