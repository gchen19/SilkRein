# Arm E: one_air_max_root_blk4 (WK2132 I2C-to-dual-UART, 17 parts)

## Final result
- **Parity:** exact. 14/14 partitions matched, 0 extra.
- **ERC:** 7 errors, all `pin_not_driven`: C54.2, C55.2, C56.2, R32.1, R49.1, R41.1, R25.1. The easyeda passives declare their pins as `Input`, and U8's pins are `unspecified`, so nothing on these nets counts as a driver. The no-draw baseline has the same 7 and nothing else. There are no other ERC kinds.
- **Build:** about 5 s per `check.py` pass. Nothing hung.
- **Spec check:** `nets`, `_lib_symbols` and every part field are byte-equal to the sealed spec. The only additions are `"role": "filter"` on C53–C56 and the 25-entry `draw` list.

## How the layout is expressed (all in `draw`)
- **U8** is placed with `mirror: "y"`, so the UART pins face left and the I2C, crystal and reset pins face right. Signal flow then reads left to right: sensor UARTs → bridge → host bus.
  - I mirrored it because the router's per-pin labels on **left-facing** pins draw their text over the pin number (`angle 180` + `justify left`). In an unmirrored build, A1/SCL/A0/SDA were printed on top of pins 4–7.
- **Crystal block** (upper right): X1, R46, C54, C55.
  - X1 is `place`d right of C53 at rotation 180. R46 is `place`d above X1, pin-aligned and parallel.
  - Two chains, one per net: `X1.2 → gap → shunt_down C54 → gap → branch[[to U8.2],[to R46.2]]`, and the same from X1.1 for OSCO (C55, U8.3, R46.1).
  - Each chain wires every member of its net, so both nets are **claimed** and drawn as wire, with no labels. The result is the textbook Pierce drawing: R46 in parallel on top, load caps hanging to GND.
- **UART diodes** (left): D4 is placed straight on TX1. D5 is placed above D4, column-aligned. D7 and D6 are placed well below D4, column-aligned.
  - Each diode is fed by a `U8.x → gap → to Dn.pin` chain. The `gap` values (2.54 / 5.08) set the knee x, and they are chosen so the four L-shaped runs and the IRQ run nest without crossing.
  - Diode orientations come from `rotation` 0 or 180, so K or A faces U8 as the netlist requires.
- **IRQ pull-up:** R48 is `place`d below U8, with its pin 2 column-aligned to U8.9, and wired by `U8.9 → to R48.2`. +3V3 is at its outer end.
- **Reset:** `U8.8 → gap → shunt_down C56 → gap → series R47`. The +3V3 glyph is at R47's far end.
- **VCC decoupling:** C53 is `place`d above U8, column-aligned to pin 1 (VCC), with +3V3 on top and GND below.
- **Address and I2C pull-up block** (below U8): R32 and R49 (pull-ups, sharing a +3V3 glyph) and R41 and R25 (A1/A0 straps, sharing a GND glyph) are `place`d vertically in a row.
  - They connect to U8 by name. `U8.4..7 → label` chains force label rendering for A1, SCL, A0 and SDA.

## Where the tools did not do what the spec said
1. **Crystal: any chain that did not wire a whole net was silently dropped.** In the first attempt, R46 was left to the router. The poses' `to` wires were discarded without warning: `claimed []`, and no `declined` record. The router then drew OSCI and OSCO as `Net-(U8-OSCI)` labels everywhere.
   - I only found out by adding a private diagnostics hook (`diag.py` in this folder, which wraps `Diagnostics.record`). `check.py`'s `layer2` does not show it.
   - The fix was one chain per net, using `branch` with two `to`s.
2. **Two chains that both `to` into U8 and R46 worked.** This contradicts the "one `to` per target part" note: both crystal chains adopt U8 and R46, and neither net was withdrawn.
3. **Label chains on single-pin nets (PM1_RXD etc.) made the names disappear.** The chain claims the net, and then the label is dropped. I removed those chains. The router's own per-pin labels now name them (as vertical text at the diode ends).
4. **Without label chains, the router drew SCL and SDA as bare wires to the pull-ups.** Both names were lost, and the wires crossed the RSTN wire. The `label` chains have to stay in the spec. The label is not drawn from the chain: it forces the router to render labels instead.
5. **The router's label rotation for A0/SDA was unstable.** Unrelated spacing edits (C53 alignment, X1 gap, strap-block gap) flipped those two labels to vertical text, overlapping pins 6–7. I ran a small sweep of two of my own gaps (X1 gap × C53 gap, 6 builds) and kept a setting where all four labels are horizontal. That is my choice among my own poses, not a lever search.
6. **Things I could not express:**
   - Label text direction and stubs.
   - Where the reference and value captions go. The serializer puts them, and the 33-character crystal value and the 15-character diode values eat space.
   - The pin-name text overlapping X1's tiny symbol body, which is intrinsic to the symbol.
   - PWR_FLAG glyphs, which the tool adds at VCC and at the GND pins.
   - The GND pins 12 and 13. They are wired together with a single GND glyph by the power pass, not by me.
7. **No declines, and no parts moved off their poses** in the final build.

## Iterations
- 11 spec revisions (d1–d10 plus final) and one 6-point sweep of two gaps: about 19 `check.py` builds.
- About 7 extra diagnostic rebuilds through `diag.py`. They use the same build call and only log the records.
- Scratch files in this folder: `d*.json` (draw revisions), `mk.py`, `run.sh`, `diag.py`, `base/` (the no-draw baseline), `var/` (the sweep) and `diagbuild/`.

## Honest assessment
The sheet reads as five functional blocks:
- UART level-diodes on the left;
- the bridge IC in the centre;
- the Pierce crystal network at top right;
- the reset RC at right;
- the VCC decoupler above VCC;
- the I2C pull-up and address-strap block below.

It has no wire crossings, supplies at the top, grounds at the bottom, and every crystal and diode net drawn as wire. That is a large improvement over the no-draw baseline, which was label soup with overlapping text.

Weaknesses:
- The OSCO wire takes a long loop around the right side.
- The IRQ pull-up sits far below, with a long vertical.
- The strap and pull-up resistors connect by name, not by wire.
- Some captions (X1 value, R46/X1 refs, the long diode values) are crowded.

The agent-as-layout-engine cost was about 40 minutes and about 25 builds. Most of that went into discovering undocumented claim and label semantics (silent pose drops, label chains that erase names, router label-rotation flips) rather than into layout decisions. Once those are understood, the `place` + per-net `branch`/`to` vocabulary is expressive enough for a clean sheet of this size.
