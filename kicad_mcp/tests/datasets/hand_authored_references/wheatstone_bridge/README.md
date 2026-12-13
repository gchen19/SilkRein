# wheatstone_bridge

SR-349's exact reproduction spec: a **signal-excited** four-resistor Wheatstone
bridge (`EXC+`/`EXC-` excitation, `BR+`/`BR-` taps) broken out to a 4-pin header.

What it exercises:

* the recognizer's forcing condition — every one of the four nets carries
  **exactly two** 2-pin resistors, which makes the 4-cycle unique and keeps
  ladders, meshes and divider strings out;
* the orientation ladder with **no rail to lean on**: the excitation pair is
  identified from the `EXC` name stem, and `+` puts it on top. A bridge whose
  net names give no such basis declines (the SR-385 DON'T-FIRE discipline) rather
  than posing the excitation on the wrong axis;
* the label-bus handling of `J3`, which sits on all four bridge nets — the motif
  poses the arms and labels the header's pins where they are, never wiring
  across the sheet to them.

The visual convention asserted: the bridge drawn as what it is — **two vertical
divider legs sharing an excitation pair**, excitation top and bottom with a
centre stub carrying each rail's label outward, and the two taps escaping left
and right at mid-height. That is SR-349's rotated diamond expressed on KiCad's
0/90/180/270 rotation set (a literal 45° diamond is not representable).

## Measured

`scratchpad/ab_wheatstone_349.py`, shipped serialization:

| | lex (L,H,S,C) |
|---|---|
| motif OFF (generic fallback) | `(0, 1, 5, 4)` — `label_over_annotation` HARD |
| motif ON | `(0, 0, 4, 0)` |

**SR-349's stated premise has partly aged out and this fixture records that.** The
issue measured a `wire_on_body` LETHAL on the generic fallback; on today's
pipeline that lethal is gone and what remains is a HARD plus four cosmetics. The
motif removes the HARD and all four cosmetics. The four residual
`divider_as_floaters` SOFTs are the SR-400 counter firing on a bridge leg's
label-terminated tap — the shape it counts is a *regulator* feedback divider
drawn as floaters, and a bridge tap legitimately terminates in a label, so that
count is the detector's own scope question, not a defect in this drawing.

**No `at_mm` seeds, deliberately.** Seeding the four arms into a 2×2 grid
pre-arranges them into the exact frame the motif emits, which measurably
flatters the fallback (`(0, 0, 5, 5)` seeded vs `(0, 1, 5, 4)` unseeded) and
makes the A/B meaningless. The solver has to place the bridge.
