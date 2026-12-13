# bias_string

A **resistor bias / level-set divider ladder**: three `Device:R` in series from the
`VCC` rail at the top down to `GND` at the bottom (R1: VCC→THR_HI, R2: THR_HI→THR_LO,
R3: THR_LO→GND), with two intermediate TAP nodes feeding the high-impedance bias /
threshold inputs of a comparator/IC stand-in `U1` (pin1=IN_HI on THR_HI, pin2=IN_LO
on THR_LO, pin3=OUT). This is the canonical window-comparator / multi-level-detector
threshold string.

The `bias_string` Primitive draws it as a clean VERTICAL string — V+ glyph at the
top, GND glyph at the bottom — with each tap stubbing horizontally (in pin order, so
no crossings) to its IC input pin, and claims only the internal tap nets
(`THR_HI`, `THR_LO`) — never GND (handed to the power-symbol router, like
`decoupler.py`/`rc_lowpass.py`) and not the V+ rail.

**Critical discriminator vs `fb_divider`** (research note
`design/greenfield/motif_library/research/comparator_reference_bias.md` §4): a bias
string's endpoints are a fixed, undriven supply rail (top, carrying **no** ≥3-pin IC
pin) and GND (bottom), and its taps feed high-impedance *inputs*. A feedback divider's
string top is the IC's **own driven output** (the `regulator_with_fb_and_indicator`
fixture's Rfb1/Rfb2 sit on `VOUT`, which carries U1's output pin and is not a named
rail). The recognizer requires the top net to be a recognised rail with no IC pin, so
the two motifs are mutually exclusive and `bias_string` never steals an fb_divider
fixture.
