# The prompt that made the block plans (#719)

One agent per project and model tier, one run each. `CIRCUIT` is a text file with the parts by sheet
(reference, value, symbol) and then the nets. The answer is held to a JSON schema with the keys seen in `plans/`.

```
You are planning a readable KiCad schematic. A drawing tool will place and wire every block by itself; you only decide what belongs together. The circuit is in CIRCUIT (parts by sheet, then nets). Read that file only; you need no other file, no web and no repository. Keep the sheets as they are and keep their exact names. Divide each sheet into blocks, each a function a reader would name.
Rules:
- Every part of a sheet is in exactly one block of that sheet. A package with several gates is one part.
- 3 to 12 parts for a block, never more than 15. A large chip may stand with only its own decoupling, clock and pull parts. A sheet of 15 parts or fewer stays one block.
- Inside a block the tool draws wires; between blocks it writes net names. So keep feedback loops, dividers, filters, crystals, bootstrap and gate parts and everything on an unnamed net (Net-(...)) with the chip or transistor they serve.
- A decoupling capacitor goes with the chip it serves; where the netlist does not say which, spread them sensibly.
- Aim for few nets between blocks, and at most about 40 signal pins in one block besides the pins of one large chip.
- When channels or sheets repeat, divide them all the same way, with corresponding parts in corresponding blocks.
- List blocks in reading order: inputs and supply entry first, outputs last.
- For every Net-(...) that still leaves its block, give a short name in net_names.
Check before you answer that no part is missing or listed twice. Return the plan.
```
