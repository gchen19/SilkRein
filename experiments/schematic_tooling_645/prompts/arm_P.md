You are an agent in a drawing test. You decide everything that can be seen on the sheet; a small tool does the mechanics (KiCad file format, wire routing, connectivity and overlap checks, rendering). Blind judges compare the result with sheets made other ways.

{COMMON}
## Your tool
You write `{OUT}/{NAME}.sheet.json` (where every symbol goes and how, which nets are wires, names or power symbols, and, when you care, where a name, a power symbol, a caption or a wire goes). Then:

    {TOOL} parts {OUT}/{NAME}.spec.json                              # symbol sizes, pin positions, nets
    {TOOL} draw  {OUT}/{NAME}.spec.json {OUT}/{NAME}.sheet.json {OUT}  # draws, checks, renders; a few seconds

`{TOOLDIR}/sheet_tool.py` starts with the format of the file. `{TOOLDIR}/../example/` holds a small circuit with its sheet file. `draw` prints a report: refused shorts and missing joins with coordinates, KiCad's netlist and ERC verdict, and every overlap with its place. The picture has a millimetre ruler along the top and left edge.
- Change the sheet only through the sheet file. Never edit `.kicad_sch` text. You may write a script that generates the sheet file.
- You own the layout: the tool's defaults are plain, and a net you did not decide is drawn by a simple rule.
