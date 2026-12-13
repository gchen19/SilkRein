# Hand-authoring guide — decrowd-branch gap fixtures (2026-06-08)

Companion to `design/sch_gd_toy_corpus_gaps_2026-06-08.md` (why these eight exist)
and the per-fixture `README.md` (what each asserts). This doc covers **how to turn
the first-pass seed into the gold**: the fixups every fixture needs, and the
fixture-specific target each gold must encode.

The eight new fixtures: `bus_with_third_consumer`, `indicator_not_anchored`,
`same_net_doubled_wire`, `diff_pair_mirror`, `i2c_bidir_ports`, `mosfet_gate_drive`,
`regulator_with_fb_and_indicator`, `dual_ic_star_ground`.

---

## 0. Before you start — re-seed locally

The seeds in the repo were emitted in a sandbox **without KiCad libraries or
`kicad-cli`**, using a reconstructed minimal symbol set. Two consequences:

- There are **no `initial.png` previews**, and the embedded `lib_symbols` geometry
  is reconstructed, not library-exact. **Re-run the build on your machine first** so
  the seed uses your real KiCad 10 symbols and you get the preview PNG:

  ```bash
  python scripts/build_reference_fixture.py --all   # or <fixture_name>
  ```

  This is idempotent for `hand_wired.kicad_sch` (it won't clobber a polished file),
  so re-seeding is safe before you start but **not** after you begin editing a gold.

- `mosfet_gate_drive` seeds **Q1 as `Connector_Generic:Conn_01x03`** (a 3-pin
  stand-in, the repo's existing convention — cf. LM358-as-Conn_01x08 in
  `opamp_inverter`). **Swap Q1 to `Device:Q_NMOS_GSD`** in the GUI before wiring;
  pin map is G=1, S=2, D=3.

---

## 1. General fixup considerations (apply to every fixture)

**The netlist is frozen; only the layout changes.** The gold must have the **exact
same connectivity** as `spec.json` / `initial.kicad_sch`. You move parts, redraw
wires, relocate/retype labels, and reorient power symbols — you never add, remove, or
rewire a net. `test_sch_gd_scorecard` compares the auto-output's lex tuple against the
gold on the *same* spec; a netlist drift invalidates the comparison.

**The seed is intentionally crowded.** `build_reference_fixture.py` runs with
`honor_spec_positions=True`, so it honors the starter `at_mm` hints in the spec — and
those hints pack parts tightly *on purpose*, so the first pass reproduces the crowding
each fixture is meant to expose. Every seed currently ships **body-overlap pairs** (the
build prints `could not satisfy keepout for N parts … M body-overlap pair(s)`); the
per-fixture sections below list the specific pairs. De-crowding them **is** the
hand-author's job — that's the gold.

**Decaps land on their IC.** The most common first-pass defect across these eight is a
decoupler placed on top of its IC body (`Cdec/U1`, `Cmcu/U1`, `Cu1/U1`, …). Standard
fixup: pull the decap **outboard** of the bypassed power pin, ~10–15 mm clear (the
decrowd-kickoff clearance knee), supply pad facing the pin (inboard), GND pad outboard,
its power glyph outboard at the cap — not scattered at the IC pin.

**No global labels were emitted.** Every seed came out with `global_labels=0` and a
handful of **local** labels (counts per fixture below). For the port/intent fixtures
(`i2c_bidir_ports`, and external ports generally) the gold needs you to **convert the
relevant labels to global labels** and set their **shape** (input / output / bidir) —
that directional shape is part of what the fixture asserts.

**ERC expectations.** Zero ERC errors is the bar. `isolated_pin_label` warnings on
genuine external-interface pins (ports leaving the sheet) are **expected** — those are
the ports. Each power net still needs its `power:PWR_FLAG` + a driving `power_out`
(the emitter adds these; keep them).

**Render discipline.** When you snapshot comparison PNGs, date-stamp the render folder
(`renders/<phase>/<label>-YYYY-MM-DD/`) — a re-run with the same bare label silently
overwrites the prior snapshot.

**After the gold is wired:** add the fixture to `test_sch_gd_scorecard._FIXTURES`,
run the scorecard once to record its lex tuple, and baseline `_GD_FLOOR` for it. For
the **decoys**, the assertion is inverted — see §2.

---

## 2. The decoys assert *non-action* — gate them differently

`bus_with_third_consumer`, `indicator_not_anchored`, and `same_net_doubled_wire` are
**negative / control** fixtures. Their gold does **not** demonstrate a fancy layout; it
demonstrates the *restrained* one. So the gate is not "auto-output ≤ gold" in the usual
sense — it's:

- **E / B decoys:** assert the heuristic **did not fire** — the auto-output stays
  byte-identical to the restrained baseline (no merge+mirror, no pin-fan). If a future
  B/E implementation changes these fixtures' output, the trigger is too loose.
- **A control:** assert the deliberately-drawn same-net doubled wire and own-body graze
  score **cosmetic, not lethal**. The gold *contains* the "defect"; A must tolerate it.

Wire these as explicit specificity tests, not just floor ratchets.

---

## 3. Per-fixture targets and fixups

### `bus_with_third_consumer` — Scope E **negative**
- **First pass:** 32 wires, 18 local labels; 17 body-overlap pairs (`Cdac/Cmcu`,
  `Cdac/U1`, `Cdac/U2`, …) — the two clusters are piled together.
- **Gold target:** the **aligned, labeled bus** (the P1 layout) — MCU cluster left, DAC
  cluster right, four bus labels exiting/entering at adjacent y so they read as a
  parallel group. J1 (the debug header) taps D0–D3 visibly *before* termination.
- **Fixups:** separate the MCU and DAC clusters horizontally; pull `Cmcu`/`Cdac` outboard
  of their VCC pins; align the four `D0..D3` labels into a clean column at each boundary;
  place J1 so its tap on the bus is obvious. **Do not** merge or mirror — that's the
  whole point. Keep the bus labels (they are correct here).

### `indicator_not_anchored` — Scope B **negative**
- **First pass:** 16 wires, 3 labels; overlaps `Cdec/U1`, `R2/U1`.
- **Gold target:** the power-rail indicator (R1 → D1) sits **at the +3V3 rail** (top,
  near the supply entry), visually independent of U1 — *not* fanned to any U1 pin.
- **Fixups:** pull `Cdec` outboard of U1's +3V3 pin; place the `R2` EN pull-up at the EN
  pin; place R1+D1 as a vertical indicator at the top rail. Confirm R1's net touches no
  IC pin (it shouldn't — that's the decoy).

### `same_net_doubled_wire` — Scope A **positive control**
- **First pass:** 15 wires, 2 labels; overlaps `C2/C3`, `C2/R1`.
- **Gold target:** a clean rail **plus** two deliberately-drawn artifacts: (1) a
  **redundant same-net wire** doubling part of the VCC rail across the collinear nodes,
  and (2) a wire that **grazes a cap's own body** (e.g. C2's own pad wire crossing C2).
- **Fixups:** first spread C1/C2/C3 along the VCC rail with clear pitch and the R1
  pull-up at the input pin; *then intentionally add* the doubled same-net segment and the
  own-body graze. Annotate in the README which wires are the intentional artifacts so a
  future reader doesn't "fix" them. The assertion: A scores both **cosmetic**.

### `diff_pair_mirror` — Scope E **second positive**
- **First pass:** 19 wires, 6 local labels; overlaps `Cdrv/U1`, `Crcv/U2`, `R1/R2`.
- **Gold target:** U1 (driver) and U2 (receiver) **adjacent**, U1 **mirrored across the
  horizontal axis** so INP/INN face the receiver's INP/INN directly; R1/R2 a **symmetric
  pair** in the gap; **no exposed net labels** (the four Di nets are internal point-to-
  point).
- **Fixups:** mirror the driver (remember to recompute pin sides after the flip — the
  `half[]` gotcha); stack driver over receiver so the pair is symmetric about the bus
  axis; delete the 6 net labels and draw the INP/INN paths as short direct wires through
  R1/R2; pull both decaps outboard.

### `i2c_bidir_ports` — Scope D **second positive**
- **First pass:** 17 wires, 4 local labels; overlaps `Cdec/U1`, `R1/R2`, `R1/U1`.
- **Gold target:** SDA, SCL, INT and the supply read as **boundary ports** de-crowded
  off the IC pins, each carrying correct **direction** and **class**: SDA/SCL =
  **bidirectional** global-label shape, INT = **output** shape, +3V3/VDD = a **power**
  port (distinct from a signal port).
- **Fixups:** spread R1/R2 (and R3) so the pull-ups don't pile on U1; **convert the four
  local labels to global labels**, move them to the cluster boundary along each pin's
  outward axis, and set the global-label **shape** per electrical type (bidir for
  SDA/SCL, output for INT). Make sure none is dropped — every external-interface net
  must show a visible port.

### `mosfet_gate_drive` — Scope B **second positive**
- **First pass:** 21 wires, 9 local labels; overlaps `Cmcu/U1`, `D1/Q1`, `D1/Rs`.
- **Gold target:** the gate-drive motif (Rg → Q1, Rpd) fanned to the **GPIO pin side** of
  U1; Q1 drain up to the load (Rs + D1) to +12V, source to GND — a compact functional
  cluster beside its driving pin, not stranded.
- **Fixups:** **swap Q1 → `Device:Q_NMOS_GSD`** first. Place Rg flush outboard of
  U1.GPIO, Q1 just beyond it gate-facing-in, Rpd from gate to GND, the Rs+D1 load above
  Q1's drain, +12V glyph at the top. Pull `Cmcu` outboard of U1's VCC. Target a short
  wire-tree span on the GATE/GPIO net.

### `regulator_with_fb_and_indicator` — P2 composition (**B × C × E**)
- **First pass:** 24 wires, 14 local labels; **13 body-overlap pairs** (`C1/C2`,
  `C1/U1`, `C2/U1`, …) — the densest seed, exactly the three-pressure crowding.
- **Gold target:** input caps (C1/C2) fanned **left** of VIN; output caps (C3/C4) fanned
  **right** of VOUT with readable pitch; the FB divider (Rfb1/Rfb2) **stacked at the FB
  pin**; the PG indicator (Rpg + D1) **below**, clear of the cap banks — every body and
  caption non-overlapping, no wire-on-body, no crossing.
- **Fixups:** this is the big de-crowd. Resolve all 13 overlaps by separating the four
  functional groups onto distinct sides/lanes of U1, then verify the three motifs don't
  re-collide at their shared right edge. This gold is the **interaction oracle**: a
  single-scope fix (B or C alone) that regresses another group here is an unsafe
  composition.

### `dual_ic_star_ground` — P2 centralized ground
- **First pass:** 12 wires, 2 labels; overlaps `Cu1/U1`, `Cu2/U2`.
- **Gold target:** a **single central GND meeting point** (one glyph at the star) between
  the two ICs, with the analog (U1) and digital (U2) returns approaching it from their
  own sides; SIG drawn as a direct wire U1→U2.
- **Fixups:** pull both decaps outboard of their VCC pins; route all four GND returns
  (U1, U2, Cu1, Cu2) to one centrally-placed `power:GND` glyph rather than four scattered
  per-pin glyphs; keep the analog/digital sides visually distinct (this is the precursor
  to an eventual AGND/PGND split).

---

## 4. Quick checklist per gold

1. Re-seeded locally (real symbols, PNG preview). `mosfet`: Q1 swapped to Q_NMOS_GSD.
2. Netlist identical to spec (no adds/removes/rewires).
3. All first-pass body overlaps resolved (or, for `same_net_doubled_wire`, the
   *intentional* artifacts deliberately present).
4. Decaps outboard, glyphs outboard, power symbols oriented.
5. Ports (where applicable) are global labels at the boundary with correct shape.
6. ERC clean (expected `isolated_pin_label` on real ports only).
7. Saved as `hand_wired.kicad_sch`; comparison render date-stamped.
8. Positive fixtures: added to `_FIXTURES`, `_GD_FLOOR` baselined.
   Decoys: wired as specificity / cosmetic-tolerance assertions (§2), not floor ratchets.
