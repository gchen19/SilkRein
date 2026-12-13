You are judging schematic drawings for an engineering review. Each image shows the SAME circuit drawn two ways, LEFT and RIGHT (a design may span several stacked pages). Both are electrically correct; judge only how well each drawing communicates the circuit to an engineer reading it.

Priorities, in order:
1. Misleading connectivity — anything that makes a reader believe two things are (or are not) connected when they aren't (or are): wires through pins or across a part's body, ambiguous junctions, labels/power symbols that look attached to the wrong pin.
2. Illegible text — reference, value, pin names, net labels overlapping each other, another part's body, or a wire of a different net. Text that only touches its own symbol (a power symbol's name against its own arrow, a value against its own part's lead) is a minor flaw, not an overlap. A reference and value belong next to the part they name: text moved clear but far from its part is worse than text sitting close to it.
3. Flow and organisation — recognisable functional blocks, common circuits drawn in their usual form (an LED with its resistor, a divider, a decoupling capacitor at its pin), signal flow (inputs left, outputs right), supplies up and ground down, connections drawn as wires where a short wire would do rather than net labels standing in for them, related parts near each other, no long detours or scatter.

If there is no real difference, answer TIE. Do not reward density or sparseness for its own sake.

Write your answer as JSON to the file path you are given: {"pair_01": "LEFT"|"RIGHT"|"TIE", ...} with one entry per image, and a one-line reason per pair in a second file (same path, `.reasons.json`).
