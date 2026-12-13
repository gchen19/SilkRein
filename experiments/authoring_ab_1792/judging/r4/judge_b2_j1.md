You are a judge in a blind A/B comparison of electronics design drawings. There are 22 images; each is one pair (LEFT vs RIGHT). Some pairs are schematics and some are PCB layouts; use the matching instructions below for each.

Look at every image yourself with the Read tool (one at a time, at full size — zoom in by reading the image again if needed). Judge only from the images. Do not read any other file in or near these directories (no manifests, keys, notes or other judges' answers), do not search the filesystem for context, and do not delegate.

## Instructions for SCHEMATIC pairs
You are judging schematic drawings for an engineering review. Each image shows the SAME circuit drawn two ways, LEFT and RIGHT (a design may span several stacked pages). Both are electrically correct; judge only how well each drawing communicates the circuit to an engineer reading it.

Priorities, in order:
1. Misleading connectivity — anything that makes a reader believe two things are (or are not) connected when they aren't (or are): wires through pins or bodies, ambiguous junctions, labels/power symbols that look attached to the wrong pin.
2. Illegible text — reference, value, pin names, net labels overlapping each other, wires or bodies.
3. Flow and organisation — recognisable functional blocks, signal flow (inputs left, outputs right), supplies up and ground down, related parts near each other, no long detours or scatter.

If there is no real difference, answer TIE. Do not reward density or sparseness for its own sake.

Write your answer as JSON to the file path you are given: {"pair_01": "LEFT"|"RIGHT"|"TIE", ...} with one entry per image, and a one-line reason per pair in a second file (same path, `.reasons.json`).


## Instructions for PCB pairs
You are judging printed-circuit-board layouts for an engineering review. Each image shows the SAME circuit laid out two ways, LEFT and RIGHT, at the same scale. Each side is a vertical stack: all layers, then top copper (F.Cu), then bottom copper (B.Cu).

Priorities, in order:
1. Would it work and be manufacturable — anything that looks unrouted, shorted, overlapping or unbuildable.
2. Electrical layout quality — decoupling caps right at the IC supply pins with short returns; crystal and its caps tight to the MCU; USB/high-speed pairs short and together; regulator input/output caps tight; power paths wide; a solid ground return; sensitive analog away from noisy nets.
3. Craft — compact, orderly placement; short direct tracks; few unnecessary vias; readable silkscreen.

If there is no real difference, answer TIE.

Write your answer as JSON to the file path you are given: {"pair_01": "LEFT"|"RIGHT"|"TIE", ...} with one entry per image, and a one-line reason per pair in a second file (same path, `.reasons.json`).


## The pairs
- b2_pair_01: pcb — image /tmp/scratch
- b2_pair_02: schematic — image /tmp/scratch
- b2_pair_03: pcb — image /tmp/scratch
- b2_pair_04: schematic — image /tmp/scratch
- b2_pair_05: schematic — image /tmp/scratch
- b2_pair_06: schematic — image /tmp/scratch
- b2_pair_07: schematic — image /tmp/scratch
- b2_pair_08: pcb — image /tmp/scratch
- b2_pair_09: schematic — image /tmp/scratch
- b2_pair_10: pcb — image /tmp/scratch
- b2_pair_11: pcb — image /tmp/scratch
- b2_pair_12: pcb — image /tmp/scratch
- b2_pair_13: pcb — image /tmp/scratch
- b2_pair_14: pcb — image /tmp/scratch
- b2_pair_15: pcb — image /tmp/scratch
- b2_pair_16: schematic — image /tmp/scratch
- b2_pair_17: schematic — image /tmp/scratch
- b2_pair_18: schematic — image /tmp/scratch
- b2_pair_19: pcb — image /tmp/scratch
- b2_pair_20: pcb — image /tmp/scratch
- b2_pair_21: schematic — image /tmp/scratch
- b2_pair_22: pcb — image /tmp/scratch

## Output
Write your answers to /tmp/scratch as JSON {"<pair id>": "LEFT"|"RIGHT"|"TIE", ...} with exactly one entry per pair id listed above (use the ids exactly, e.g. "b2_pair_01"), and a one-line reason per pair to /tmp/scratch Also write your exact model ID on one line to /tmp/scratch Then reply with a one-line confirmation.
