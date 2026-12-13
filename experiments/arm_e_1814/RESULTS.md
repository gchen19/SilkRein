# SR-1814 — results: arm E on the sealed SR-1777 TEST set (pre-registered)

The pre-registration is at `3a443c77`. `analyze.py`, `build_judging.py` and the
prompts are unchanged since then. Deviations are in `DEVIATIONS.md`: a
rate-limit re-run, scratch-dir isolation, the model pin and pause, and an
observation about the `subsystem` field. Raw output is in
`judging/test/analysis.txt`.

## Primary: E (agent decides layout, MCP emits) vs R (default `build_sch`)

**E 27 / R 2 / tie 0. One-sided exact sign p = 8.1e-7. SUPPORTED.**

- Of the 27 E wins, 24 were unanimous.
- The two R wins were 2–1 splits: `royalblue54l_feather_npm1300_sheet` and
  `solar_charger_mcu_touch_display_gdey0213b74_t11_blk2`.
- **Controls:** 1 false preference in 18 votes on jittered identical pairs (6 %).

## Secondary (two-sided, report only)

| comparison | result | p |
|---|---|---|
| E vs H (the designer's original) | **H 20 / E 8 / tie 1** | 0.036 |
| R vs H | **H 27 / R 2** | 4e-7 |

The agent-posed sheet closes much of the gap to the human drawing but does not
reach it:
- **E beats H on 8 sheets.** These are mostly regular structures: decap banks,
  LED ladders, TVS rows, a pull-up ladder, the `ddr4` cap grid.
- **H wins every IC-dense sheet**: the converters, MCUs, USB-PD and the debugger.

**Limitation:** the H crop is the bounding box of the carved block on the
original sheet. Where a block spans several drawn sub-circuits (e.g.
`jetson dcdc_blk0`), H also shows parts the fixture does not contain, and its
styling is recognisable. H comparisons were pre-declared secondary for this
reason.

## Cost

| | median | range | total |
|---|---|---|---|
| E agent tokens | 173 k | 91–243 k | 4.8 M for 29 sheets |
| E agent wall time | 16 min | 2.5–26 min | |
| E build (one posed pass) | seconds | 1.6–55 s | |
| R build (default, lever sweep) | 204 s | up to 87 min | |

All 29 E outputs passed `verify_e.py`: unchanged parts and nets, and exact
kicad-cli partition parity against the original spec.

## What held E back (agents' own reports; the judges' loss reasons agree)

1. **Labels on left-facing pins are emitted `(at … 180)(justify left)`**, and
   KiCad draws them into the symbol body over the pin names. Nearly every
   agent hit this and laid out around it, e.g. by mirroring ICs. It was the
   judges' most cited defect.
2. **A pose draws wires on a net only if it wires every member.** Otherwise the
   net falls back to per-pin labels, silently. Supply rails are never drawn
   as wires.
3. **A `label` step is dropped** on a net the pose fully wires, and on
   single-pin nets. That causes ERC `pin_not_connected`, or drawn nets that
   carry no name.
4. **Clean-up passes override poses.** The decoupler clean-up and the
   bypass/decoupler recognizers ignore poses; `role: filter` and
   `override: true` were needed.
5. **Positioning quirks:**
   - pad-1-origin symbols land half a part off under `shunt_*`;
   - `place` relative to a chain-posed part resolves from its pre-chain position;
   - `mirror: "x"` flips vertically.
6. **Caption placement can't be controlled** (`captions: true` is often a no-op).
   Agents widened pitches to keep captions unambiguous, which made sheets sparse.
7. **SR-1868:** a spacing change silently merged +3V3_PI into +5V while staying
   ERC-clean. Only the parity check caught it.

## Reading

On real hand-drawn sheets of 9–40 parts, an agent deciding every pose through
the existing `draw` surface beats the autonomous pipeline 27–2, at about
170 k tokens per sheet. It still loses to the human 8–20, and the agents
attribute most of the remaining gap to the emitter: label orientation, rail
drawing and captions, not to the layout vocabulary. Fixing item 1 alone was
called out by several agents as the change most likely to move sheets toward
the human reference.
