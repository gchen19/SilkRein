# ferrite_bead_pi

Ferrite-bead pi supply filter — the "quiet rail" network on nearly every
analog/ADC/PLL/RF supply pin, and the highest-value RC/RLC filter in the
research ranking (`design/greenfield/motif_library/research/rc_rlc_filters.md`
§1, ranked #1). It subsumes the plain C–L–C pi filter (§6).

A series ferrite bead `FB1` sits on the supply rail between `+3V3` (RAIL_IN) and
`AVDD` (RAIL_OUT), with a shunt `Device:C` to GND on **each** side: `C1` (1uF) on
the `+3V3` input node and `C2` (100nF) on the `AVDD` output node. `U1` is the
downstream consumer (an ADC stand-in, `Conn_01x08`) whose AVDD supply pin (pin 1)
sits on the filtered rail; pin 8 is GND.

Visual convention the motif asserts (the textbook pi): the bead horizontal on
the L→R rail, a shunt cap dropped to a GND power symbol under each rail node, the
recognised `+3V3` supply entering from the left as a rail glyph, the filtered
`AVDD` continuing to the consumer:

```
   +3V3 --+--[ FB1 ]--+-- AVDD -> U1
          |           |
         === C1      === C2
          |           |
         GND         GND
```

The bead lib_id is resolved via the catalog, not a hardcoded spelling:
`Device:FerriteBead` (camelCase) resolves in this KiCad 10 install; the underscore
`Device:Ferrite_Bead` does not. The recognizer requires a **ferrite-bead-family**
series element (so a buck inductor `Device:L` on a switch node — the LC output
filter, §5 — never matches) plus a shunt cap to GND on **each** side (so a plain
decap pair, which has no series bead, never matches). The motif claims only the
internal SIGNAL rail nodes in `handled_nets` (never GND — handed to the
power-symbol router, like `decoupler.py`).
