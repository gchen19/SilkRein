# rc_snubber

An **RC snubber** across a switching node: a series `Device:R` (R1) + `Device:C`
(C1) damping leg bridging a high-di/dt switch node and GND. R1 and C1 share a
**private interior junction** (`SNUB_J`, members exactly `{R1, C1}`); the free
ends are the switch node `SW` (which also carries a low-side N-MOSFET Q1 drain and
the switch-node inductor L1) and `GND`. This is the canonical snubber on every
buck SW node / relay coil / FET drain in a power design (research note
`design/greenfield/motif_library/research/rc_rlc_filters.md` §4).

**Problem class it exercises.** Disambiguating a snubber from the look-alike RC
*filters* (rc_lowpass / rc_highpass) and from a decap. The discriminator is the
**private 2-member junction** (a filter's shared R-C node carries a downstream
consumer; a decap's cap far-net is a rail) combined with **one outer net = GND and
the other = a switch node** (touches a transistor / inductor / regulator-SW pin).

**Visual convention the motif asserts.** The R+C are drawn as a compact **vertical
leg** dropping from the switch node to GND — the SW-side element (R1) on top, the
GND-side element (C1) at the bottom to a GND power symbol, placed beside the
switching device. The motif claims only the internal `SNUB_J` node in
`handled_nets` (never GND — handed to the power-symbol router, like
`decoupler.py`; never the shared `SW` node — owned by the generic router).
