---
name: hierarchical-schematic
description: How to turn a circuit of more than about 25 parts into a KiCad hierarchy of titled blocks with check_sheets and compose_sheets — divide it by function, check, draw, look once, correct the division, hand over to the board. Use whenever a design needs more than one sheet, a sheet from build_project is too full to read, or somebody asks for a hierarchical, multi-sheet or block-structured schematic.
---

# A schematic of several sheets

**You decide what stands together and what it is called. The tool draws.** Never write positions,
wires or labels, and never edit a drawn sheet to make it look better: the next call draws it anew
(a file changed by hand is copied to `<file>.<time>.bak` first).

For up to 25 parts use `build_project` alone.

## 1. Divide, in the spec file

The spec is the JSON of `build_project`. Add three things to it:

```json
{"parts": [{"ref": "J1", "sheet": "power", "...": "..."}],
 "sheets": [{"name": "power", "title": "Power input and supplies"}, {"name": "mcu", "title": "Controller"}],
 "clusters": [
   {"name": "usb", "title": "USB-C input", "parts": ["J1", "F1", "D1", "R1", "R2"]},
   {"name": "ldo", "title": "3.3 V regulator", "parts": ["U1", "C1", "C2"]},
   {"name": "mcu", "title": "Microcontroller", "parts": ["U2", "Y1", "C5", "C6", "R7"],
    "sections": {"U2A": "Clock, reset and debug", "U2B": "Display port"}}]}
```

- **One function for each block**, 5 to 15 parts. The title is printed above it: say what it does
  ("Battery charger"), not which part it is ("U3").
- A chip, its decoupling capacitors, its crystal and its straps are one block. Name what a
  capacitor serves with `"decouples": "U2.14"` on the part.
- **One sheet for each subject** a reader looks for: power, controller, radio, audio. Three to six
  blocks fit. What does not fit goes on a further sheet by itself.
- Name every net that leaves its block (`USB_DP`, not `Net-(J1-Pad6)`). Avoid `/` in a name: the
  path of a sheet is cut off and any other slash becomes `_`.
- The same circuit several times: the same division each time. It is drawn once and copied.

## 2. `check_sheets(spec_path)` until `errors` is empty

Read every warning once. Two are about the circuit and not about the drawing:

- `open_net`: a named signal ends at one pin. **Look it up in the source of the design before you go
  on**: the usual cause is a pin or a part that the spec has lost. If it is meant (a test point, a
  pin brought out for later), say so to the person at the end.
- `unnamed_net`: give the net a name.

`moves` are parts the tool draws in another block than you asked. Agree unless the reason is wrong.
A block of three or more pull-ups and nothing else stays as you declared it. A chip and a large
connector that only named signals join become two blocks (`split_block`): give each its own title.

## 3. `compose_sheets(spec_path, out_dir, project_name)`

- `ok: false` with `parts_not_drawn`: divide the blocks named `declined`, call again.
- `netlist.ok: false`: do not use the result, report it. It is a fault of the tool.
- `erc.errors`: a fault of the circuit. Correct the spec, not the sheet. `power_pin_not_driven` on a
  supply that a regulator makes means that its symbol calls the pin an Output, not a Power output:
  the wiring is right, say so to the person.

For a large project try the division with `effort="preview"` first.

## 4. Look at every page once

Open each `sheets[].png`. Ask three things: does every block do one thing, does its title say it, can
its signals be followed? What helps when a block reads badly:

| You see | Change |
|---|---|
| a crowded block, wires that cross | divide it by function |
| a block of one or two parts | put them where their signals go |
| a part far from what it serves | move it, or add `decouples` |
| a section of a big chip without a title | `sections` |
| a supply without a source in the power map, or a load named as one | `"power_role": "input"` or `"load"` on the connectors: a fuse, a transistor or a switch between two connectors does not show which one feeds the other |

**At most two rounds.** Then hand over with what is still open. A crossing or two is no reason for a
third.

## 5. The board

```python
spec = json.load(open(composed["spec_as_drawn"]))
build_project(spec, out_dir, project_name, schematic=False)      # the board alone
compose_sheets(spec_path, out_dir, project_name)                 # seconds: puts the sheets back into .kicad_pro
sync_board_to_schematic(f"{out_dir}/{project_name}.kicad_pcb", in_place=True)   # net names as on the sheets
verify(f"{out_dir}/{project_name}.kicad_pro")
```

`build_project` **without** `schematic=False` would replace the composed sheets by its own.

## Tell the person

How many sheets and blocks, ERC, the open nets you could not explain, blocks that were not drawn, and
files that were backed up.
