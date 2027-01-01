# What a net can declare about itself

Five optional keys on a `nets[]` entry of a circuit spec. A spec that uses none of them
builds the files it always built.

```json
{"name": "LANE_A", "nodes": [["U1", "3"], ["J1", "2"]],
 "diff_pair_with": "LANE_B", "impedance_ohm": 100, "net_class": "HS"}
```

| key | meaning | what the build does with it |
|---|---|---|
| `diff_pair_with` | the pair's other net; one leg saying it is enough | replaces pairing by name; differential net class; a `skew` rule |
| `impedance_ohm` | target impedance; on a leg of a declared pair, the pair's **differential** impedance | an entry of `board.impedance_targets`: solved width, net class, `track_width` rule, and for a pair the gap and uncoupled-length rules |
| `max_length_mm` | longest routed length | a `length` rule in the `.kicad_dru` |
| `net_class` | the KiCad net class the net is in | the class in the `.kicad_pro`, with the net assigned to it (a name that as a pattern holds other nets too is written so that it does not: `VBAT\+` for `VBAT+`, #1309) |
| `voltage_v` | nominal voltage of a supply rail (not zero; negative is fine) | the net is a power net whatever its name, at this voltage |

- **`impedance_ohm` needs `board.controlled_impedance: true`.** Without it the fab holds no
  impedance: the value is recorded, no width is solved, and the build warns. If
  `board.impedance_targets` names the same net or pair, the ohms must agree. The width is
  solved on the fab's published stackup; `board.impedance_solve: "height"` changes the
  dielectric heights instead, and the result is a custom stackup.
  A solved track far wider than the board's default (50 ohm on a 1.6 mm 2-layer board is
  2.8 mm) is built and named in `warnings`, with what would narrow it.
- **`net_class` is a name, not a geometry.** A new class takes the widths its nets would have
  had, the largest of each when they differ. Naming a class that exists joins it as it is. A
  net whose solved impedance width the class cannot carry stays where it was, with a warning.
- **DRC checks `max_length_mm`; no router aims for it.**
- KiCad pairs only names ending in `+`/`-` or `P`/`N`. For other names it checks the skew
  rule, which names the nets, and neither the gap nor the uncoupled length. The build says so.
- Contradictions (a net with two partners, legs that declare different impedances, a pair leg
  with a `voltage_v`) are refused when the spec is read.

## For the analysis tools

The build records the fields in the project's `text_variables`
(`SILKREIN_NET_CONSTRAINTS`), because a schematic has no place for them.
`describe_project` reads the record and `annotate` puts it on the net graph's tags, with
`"spec"` as the source, so the ERC tools see a declared rail voltage with no extra input.

A tool that takes `rail_voltages` from its caller passes it on:
`annotate(graph, rail_voltages={"VBAT": 14.4})`. The order is the caller, then the spec, then
the name, and `sources["voltage_nominal_v"]` says which (`caller`, `spec`, `rule`). A tool that reads a board and builds no graph calls
`declared_nets.board_rail_voltages(pcb_path, nets, given)`.

`extract_spec` does not read these fields back.
