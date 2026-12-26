## Circuit
Spec: `{OUT}/{NAME}.spec.json` ({DESC}). Same refs, symbols, values and pin-to-net connections, exactly. Use the spec's net names. Every pin the spec leaves out gets a no-connect mark.

## The job
Draw ONE schematic sheet, `{OUT}/{NAME}.kicad_sch`. No board. Draw what a good engineer would draw for a colleague: functional blocks, signals left to right, supplies up and grounds down, real wires where they read well and net names where they do not, no wire through a symbol or a pin, no text on anything else.

## Rules
- Work only in `{OUT}`. Read nothing under `~/SilkRoute*` or any other project folder except the paths this prompt names, and do not look for other drawings of this circuit.
- Hard requirement: KiCad's netlist of your sheet equals the spec, and `kicad-cli sch erc` reports 0 errors. A sheet that fails this loses, however good it looks.
- Look at the picture of the whole sheet, and of its dense parts, before you stop. Fix what you see.
- Stop when you would sign the sheet, or after about {MINUTES} minutes. The same limit holds for every arm.

## Leave behind
`{NAME}.kicad_sch`, `{NAME}.kicad_pro`, and `notes.md`: number of draw-look turns, time per turn, what you could not express or had to fight, what is still wrong.
