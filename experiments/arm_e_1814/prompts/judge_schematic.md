You are judging schematic drawings for an engineering review. Each image shows the SAME circuit drawn two ways, LEFT and RIGHT (a design may span several stacked pages). Both are electrically correct; judge only how well each drawing communicates the circuit to an engineer reading it.

Priorities, in order:
1. Misleading connectivity — anything that makes a reader believe two things are (or are not) connected when they aren't (or are): wires through pins or bodies, ambiguous junctions, labels/power symbols that look attached to the wrong pin.
2. Illegible text — reference, value, pin names, net labels overlapping each other, wires or bodies.
3. Flow and organisation — recognisable functional blocks, signal flow (inputs left, outputs right), supplies up and ground down, related parts near each other, no long detours or scatter.

If there is no real difference, answer TIE. Do not reward density or sparseness for its own sake.

Write your answer as JSON to the file path you are given: {"pair_01": "LEFT"|"RIGHT"|"TIE", ...} with one entry per image, and a one-line reason per pair in a second file (same path, `.reasons.json`).
