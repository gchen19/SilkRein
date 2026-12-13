# wheatstone_bridge_rail

The **rail-excited** twin (`+3V3` / `GND`), which SR-349's review added to the
acceptance criteria: *"both excitation variants get a fixture, and the
rail-excited one must not regress against today's `lane_arbiter` output."*

This variant is already clean on `main` — the rank-10 `lane_arbiter` lever claims
all four arms as lanes and emits 0 lethal. The motif therefore **detects and
emits nothing** here, and this fixture's golden pins that byte-identity. Two
independent reasons, both recorded in the module docstring:

* the house rule is that a lever wins only by strictly improving the serialized
  lex, and there is no lex left to win;
* `lane_arbiter` runs *after* the template pass and deliberately re-places what
  templates put on a multi-group IC's edge (`glue.py`), so a Primitive posing
  into its territory gets partly overwritten.

`Rw4` is `1k05` rather than `1k` — an intentionally unbalanced arm, the way a
real single-gauge quarter/half bridge reads, so the fixture also documents that
the recognizer does **not** gate on value symmetry.

## Measured

`scratchpad/ab_wheatstone_349.py`, measured under the combo this fixture actually
SHIPS under (`label_outward_justify`, applied by the SR-102 rescue rung — see the
design note): motif OFF `(0, 0, 1, 0)` → motif ON `(0, 0, 1, 0)`, **byte-identical
serialized output**. That is the acceptance criterion, asserted directly in
`test_sch_gd_wheatstone_bridge.py` on the artifact rather than inferred from the lex.

Under the bare DEFAULT combo the pair is `(0, 0, 2, 0)` → `(0, 0, 2, 0)` — also
byte-identical, but that combo is not what ships, so the shipped figure is the one
quoted.

Note the recognizer's deliberate asymmetry, which this variant is what forces:
the TAP nodes must be degree-2 with no other 2-pin passive, but the excitation
nets are unconstrained — on any real board they are a rail and GND, carrying the
whole design. Constraining them symmetrically would make the rail-excited bridge
recognizable only inside a bare fixture like this one.
