# Arm E — one_air_max_root_blk6 (TPL5010 watchdog + BOOT button, 10 parts)

## Final result

- **Netlist parity: exact** — `matched 5 / total 5 / extra 0` (`build/check.log`).
- **ERC: 2 × `pin_not_driven`**, both pre-existing symbol-pin-type artifacts, not layout:
  - `R5.1` on `BOOT` — the easyeda resistor symbol types its pins *Input*; BOOT's driver (the MCU) is on another sheet.
  - `R7.2` on `Net-(U3-DELAY/M_RST)` — same symbol typing; `U3`'s pins are *unspecified*, so KiCad sees no driver. The net is entirely on this sheet, so this one is not the "driver elsewhere" case — it is unfixable without editing `_lib_symbols`, which must stay as given.
  - A control build of the spec with **no `draw`** (`iterations/build_v0_control/`) reports the identical two errors, so neither is mine.
- Build time ~2 s per pass (`sch_gd`, `use_plan`), no hangs.
- Deliverables: `build/one_air_max_root_blk6.kicad_sch`, `build/one_air_max_root_blk6.png` (the prompt's 120 dpi render; `_200dpi.png` is the same sheet larger), `one_air_max_root_blk6.spec.json`.

## How the layout is expressed (final `draw`, 6 entries)

Reading the circuit first: `U3` TPL5010 has VDD + DELAY on its left, RSTn/WAKE/DONE on its right, GND underneath. `R7` sets the delay, `C9`/`C70` decouple VDD, `R6`(pull-up)+`C67`(filter)+`TP9` hang on the RSTn output net `EN`, and `SW1`+`R5`+`C8` are an independent BOOT button with pull-up and debounce cap sharing only the rails.

`U3` is the sheet's reference frame; every other part is placed relative to it:

| entry | what it says |
|---|---|
| `place SW1` left of `U3`, gap 58.42, `align pin:U3.3=SW1.1` | button block at the far left, its BOOT row level with the DELAY row |
| anchor `SW1.1`, `face: right`, chain `gap 7.62 → shunt_up R5 → shunt_down C8`, `captions` | the classic button drawing: SW1.1 mirrored to face the sheet, pull-up up to +3V3, cap down to GND, both on one junction |
| anchor `U3.1` (VDD), chain `gap 17.78 → shunt_down C9 → gap 12.7 → shunt_down C70`, `captions` | the two decouplers stand in a row left of the IC, glyph-per-pin |
| anchor `U3.3` (DELAY), chain `gap 7.62 → shunt_down R7` | delay resistor straight down to GND between IC and decouplers |
| `place TP9` right of `U3`, gap 33.02, `align pin:U3.6=TP9.1` | test point stands at the end of the EN row |
| anchor `U3.6` (RSTn), chain `gap 10.16 → shunt_up R6 → gap 12.7 → shunt_down C67 → gap 7.62 → to TP9.1`, `captions` | EN drawn as one wire left→right, pull-up up, filter down, ends on the test point |

Per-part fields: `"role": "filter"` on `C8/C9/C67/C70` (keeps the decoupling-cap clean-up off my poses) and `"subsystem": "watchdog_and_boot"` on all ten parts (so the block title is honest and the box encloses `TP9`, see below). Parts, symbols, values and pin→net connections untouched.

Supplies are up (+3V3 glyphs on every pull-up and decoupler top), ground is down (GND glyphs on every cap/resistor bottom and `U3.2`), signal runs left→right (`SW1` → BOOT; `RSTn` → `R6/C67` → `TP9`; `DONE` → `WD_RST` label), decoupling sits beside VDD, WAKE carries a no-connect.

## Where the tools did NOT do what the spec said

1. **A net that is not fully wired by a pose gets no wire at all.** The VDD chain (`U3.1 → C9 → C70`) positions the caps but +3V3 is a power net, so the router draws it glyph-per-pin and the chain's wire is simply absent. Fine for decouplers (that is the idiom), but the only way to make it draw a *signal* net is to wire every member — hence `to TP9.1` on EN.
2. **A `label` step forces the whole net onto per-pin labels.** v1 ended the EN chain with `{"label": true}` and got four scattered `EN` labels and no R6/C67 wiring. So the choice is binary: *drawn* (fully wired, name dropped) or *named* (every member on a label, nothing drawn). I chose drawn for BOOT and EN; **the names BOOT and EN therefore do not appear on the sheet**, which I could not express otherwise (a drawn net that still carries its name).
3. **A pose wire got re-routed into a loop.** In v1 the BOOT chain `shunt_up R5 → gap → shunt_down C8 → label` claimed the net, the label was dropped (as documented), and the straight R5→C8 segment was replaced by a detour *over* R5 (`build` v1, since overwritten). Putting R5 and C8 on the same junction (v2 onward) removed it.
4. **The subsystem box excluded `TP9`.** With the inferred `subsystem_1`, `TP9` carried no subsystem, `compute_subsystem_bboxes` unions only parts that have one, and the test point was drawn outside the block frame (v2/v3). Giving every part an explicit `subsystem` fixed it.
5. **Two named blocks are not expressible.** Assigning `watchdog_timer` / `boot_button` produced ONE box titled `watchdog_timer` around everything; `boot_button` never reaches the output file (the build relabels every part into one subsystem). I kept a single, honest title instead.
6. **Caption placement by the serializer is unstable near glyphs.** Without `captions`, `C9`'s value/ref jumped to its left side (between the caps) or stacked under `C70`'s, depending on a 2.54 mm change of the VDD gap; one variant (v6a) even made the router join C70 and C9 with a short +3V3 rail. `"captions": true` on the three RC poses gave a stable, consistent ref/value stack beside each body.
7. **`U3.2`'s GND glyph has a 1.27 mm down / 2.54 mm left jog** in every build. Not controllable from the spec; cosmetic.
8. No pose was declined in any iteration; `layer2` reported all six engaged every time and 0 drift of posed refs.

## Build iterations

11 builds: v1, v2, v3, v4a/v4b, v5a/v5b, v6a/v6b, v7, plus the final re-build of v7 into `build/` (byte-identical) and one no-`draw` control. Every intermediate spec and build is kept under `iterations/`.

## Honest assessment

The mechanics did their job: once the vocabulary was understood, every build was parity-exact in two seconds, no pose ever declined, and the final sheet is one an engineer can read at a glance — a button/RC block, a watchdog with its decouplers and delay resistor, and a reset/EN row ending on a test point. The cost was understanding tool behaviour, not layout: half of the eleven builds were spent discovering that unclaimed nets never get a pose's wire, that `label` turns a chain into labels, that a claimed net loses its name, and that the block box only counts parts with a subsystem. The real deficiencies left are the missing `BOOT`/`EN` net names (a vocabulary gap — drawn nets cannot carry a label), the single block title where two would be better, and the jogged `U3` ground glyph. Against the no-`draw` control (`iterations/build_v0_control/zoom.png`: label fan-out everywhere, "BOOT" text over R5's body, the DELAY net routed as a loop under the IC), the agent-decided layout is clearly the one to review.
