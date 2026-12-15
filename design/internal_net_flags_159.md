# #159 — global flags on nets that never leave their sheet

**Status: measured; an opt-in shipped; the default is the owner's decision.**

## The finding, reproduced

`build_project` on the 17-part, 3-sheet `sensor_node` spec
(`kicad_mcp/tests/data/hier_153/sensor_node.spec.json`), defaults, kicad-cli 10.0:

| sheet | net | pins | drawn as |
|---|---|---|---|
| power | `LED_A` | 2 | one wire + one global flag |
| power | `VBUS` | 4 | one global flag + three plain labels |
| mcu | `MISO` | 2 | one wire + one global flag |
| mcu | `RESET` | 4 | one global flag + three plain labels |

None of the four leaves its sheet. The issue named `LED_A`, `MISO` and `RESET`;
`VBUS` on the power sheet is the same shape as `RESET`. The issue body is right.

This is `sch/one_global_label.py` doing what it was written to do (SR-1797, per sheet
since SR-2434): the board carries the spec's bare name, and a `global_label` is what
makes KiCad use that name in the schematic.

## What KiCad names a sheet-internal net, by label kind

Measured by rewriting the flags of the emitted `sensor_node` sheets and exporting the
netlist from the root (`kicad-cli sch export netlist --format kicadxml`):

| drawn as | `LED_A` (power) | `MISO` (mcu) | `RESET` (mcu) |
|---|---|---|---|
| one global flag (today) | `LED_A` | `MISO` | `RESET` |
| plain label(s), no flag | `/power/LED_A` | `/mcu/MISO` | `/mcu/RESET` |
| bare wire, no label | `Net-(D1-A)` | `Net-(J2-Pin_1)` | — |

On a single (root) sheet a plain label gives `/NAME` (SR-1277). **No label kind short
of a global flag (or a power symbol) keeps the bare name.** Option 1 of the issue — "a
plain local label on the wire plus the SR-545 bare-name rule, if `--schematic-parity`
accepts it on a sub-sheet" — does not exist: `--schematic-parity` reports a
`net_conflict` per pad (13 on `sensor_node`, below).

So the flag can only go if the **board's** name for the net changes. That is a change to
what every downstream reader calls the net, which is why it is not made the default
here.

## The four ways, measured

Seven hierarchical specs — `sensor_node` and the six `tests/datasets/cross_sheet/`
fixtures behind the `hier/` emit goldens — each built four times through
`build_project`. "Internal" = a non-power net whose pins are all on one authored sheet.
`flags` counts `global_label` glyphs on internal nets; `mixed` counts internal nets
drawn with a flag AND plain labels; `renamed` is `netlist_partition.renamed`.

| fixture | internal nets | mode | flags | mixed | `ok` | `renamed` | followed |
|---|---|---|---|---|---|---|---|
| sensor_node | 4 | `"one"` (default) | 4 | 2 | true | 0 | — |
| | | `"all"` | 11 | 0 | true | 0 | — |
| | | `False` | 0 | 0 | **false** | 4 | — |
| | | `"follow"` (new) | 0 | 0 | true | 0 | 4 (2 label, 2 wire) |
| rp2040_flash_gpio | 41 | `"one"` | 41 | 1 | true | 0 | — |
| | | `"all"` | 42 | 0 | true | 0 | — |
| | | `False` | 0 | 0 | **false** | 41 | — |
| | | `"follow"` | 0 | 0 | true | 0 | 41 (38 label, 3 wire) |
| mixed_local_and_global | 2 | `"one"` / `"all"` | 2 | 0 | true | 0 | — |
| | | `False` | 0 | 0 | **false** | 2 | — |
| | | `"follow"` | 0 | 0 | true | 0 | 2 (label) |
| two_sheet_signal_clean | 2 | `"one"` / `"all"` | 2 | 0 | true | 0 | — |
| | | `False` | 0 | 0 | **false** | 2 | — |
| | | `"follow"` | 0 | 0 | true | 0 | 2 (label) |
| cross_sheet_with_local_routing, multi_sheet_power_rail, swd_header_between_flags | 0 | all four | 0 | 0 | true | 0 | — |

Totals over the seven: **49 internal nets, 49 flagged by default, 3 of them mixed-kind.**
`merged` and `split` are empty in all 28 builds. ERC errors are the same in all four
modes of every fixture (0, except `rp2040_flash_gpio`'s 2 — `pin_not_driven` and
`power_pin_not_driven` on U2, whose driver is outside the cut-down partition).

KiCad's own check on the `sensor_node` boards (`kicad-cli pcb drc --schematic-parity`):
`"one"` 0 `net_conflict`, `False` 13, `"follow"` 0; the DRC violations are the same two
`silk_overlap` warnings in all three.

The single-sheet emit goldens are emitted by `run_on_spec` and carry no global label
at all, so the pass does not show in them. Counted statically instead (the rule
`sheet_local_nets_to_promote` applies, on the 80 of 101 golden specs that parse without
a footprint resolver): of 500 nets, **334 get a flag under a default `build_project`,
196 of them two-pin** — and on a single sheet every one of them is a net that does not
leave the sheet.

## What shipped: `single_sheet_global_labels="follow"` (opt-in)

* **Schematic:** exactly what `False` draws — no promotion pass runs. A net the solver
  drew as wire stays a wire, a net it drew with labels keeps plain labels.
* **Board:** after the SR-1797 sync, each board net whose every pad sits on one
  schematic net is renamed to that net's name when the name is the board's own behind a
  sheet path (`/power/VBUS`) or a KiCad auto-name (`Net-(D1-A)`), and no other board net
  has or takes it (`pcb/sheet_name_follow.py`; the rename itself, copper, zones and the
  `.kicad_pro` / `.kicad_dru` rules that quote the name, is SR-2943's machinery).
* **Report:** each one is listed in `netlist_partition.auto_names_followed` beside the
  SR-2943 entries, with `why: "sheet_label" | "unnamed_wire"`, so the readers that
  already resolve a spec name through that list (the isolation report, the route
  grader, `board_net_names.followed_names`) resolve these too.
  `netlist_partition.ok` stays true with `renamed: []`.

The default (`"one"`) and the other values are untouched: no golden moves.

## The trade the owner is asked to decide

`"follow"` buys a sheet with no flag on an internal net and no mixed-kind net, with
parity intact. It costs:

1. **The board's net names change.** `VBUS` on the board is `/power/VBUS`. Anything that
   looks a net up on the built board by the spec's name must go through
   `auto_names_followed` (`board_net`). `board_net_names.followed_names` reads the
   sheet-path form back off a board without the build result; tools that take a literal
   net name (`describe_net`, `autoroute(route_nets=…)`, a hand-written rule with a
   wildcard) do not.
2. **A net drawn as bare wire loses its author's name in both files.** `LED_A` becomes
   `Net-(D1-A)`. On `rp2040_flash_gpio` that happened to `VBUS` (`Net-(J3-Pin_19)`),
   `BOOTSEL` and `LED_STAT`. Read off the board alone this is indistinguishable from a
   rename, so `followed_names` without the build's list does not resolve it (SR-3170
   pins that an author's name is never followed by read-back).
3. **Names move when the partition moves.** `GPIO25` is `/flash_debug_p2/GPIO25`: the
   sheet in its name is a page the planner split off, so re-planning renames the net on
   the board.

Options, from least to most change:

* **A. Keep the default** (`"one"`), offer `"follow"` to whoever wants it. This PR.
* **B. Make `"follow"` the default on hierarchies only.** Single-sheet builds keep
  `"one"`. Needs point 1 closed for the literal-name tools first.
* **C. `"follow"` with a name kept for wired nets:** give a bare-wire net one PLAIN label
  (the placement search `one_global_label` already has, emitting `label`), so it is
  `/power/LED_A` rather than `Net-(D1-A)`. Removes cost 2; puts a label back on the
  R-to-LED wire, which is the glyph the issue objected to in a lighter form. Not built.
* **D. Issue option 2 — every label of a flagged net the same kind.** That is
  `"all"`, which exists: it removes `mixed` (3 → 0) and raises the flag count
  (sensor_node 4 → 11). SR-1797 measured it worse on 17 of 21 sheets, which is why
  `"one"` replaced it.

## The sheets

`"one"` on the left, `"follow"` on the right (`design/internal_net_flags_159/`).

| | `"one"` (default) | `"follow"` |
|---|---|---|
| sensor_node `power` | ![](internal_net_flags_159/sensor_node_power_one.png) | ![](internal_net_flags_159/sensor_node_power_follow.png) |
| sensor_node `mcu` | ![](internal_net_flags_159/sensor_node_mcu_one.png) | ![](internal_net_flags_159/sensor_node_mcu_follow.png) |
| rp2040_flash_gpio `gpio_headers` | ![](internal_net_flags_159/rp2040_gpio_headers_one.png) | ![](internal_net_flags_159/rp2040_gpio_headers_follow.png) |

## Blind judge: `"one"` (base) against `"follow"` (head)

The `judge-schematic` per-PR protocol on the sub-sheets of the seven builds above whose
renders differ in pixels (10 of 18; the root is never a pair): Opus on the image and on
its mirror, 4 pixel-identical controls, sealed sides. 28 ballots, $0.28
(`--max-tokens 5000` instead of the default 8000, to keep the worst case of the two runs
under a $2 cap; no ballot truncated).

**head wins 3, ties 4, base wins 3 of 10; controls 0 false preferences of 4.** Ten
pairs cannot reach significance; it is evidence, not a gate.

| sheet | verdict | the judge's reason, shortened |
|---|---|---|
| sensor_node `power` | **head** (both orders) | base "adds a redundant LED_A global label on the R1–D1 wire, which is already drawn and needs no label" |
| sensor_node `mcu` | **head** (both orders) | in base the PB1 wire "runs into the added MISO label at J2 pin 1" |
| rp2040_flash_gpio `flash_debug_p2` | **head** (both orders) | base's GPIO25 flag "sits on top of R9's body and runs past the sheet border" |
| rp2040_flash_gpio `gpio_headers` | **base** (both orders) | head "staggers GPIO8–13 as rotated text with long wires that cross other labels" |
| rp2040_flash_gpio `flash_debug_p1` | **base** (both orders) | in head "the CS wire runs vertically straight through the QSPI_SCLK…SD3 label text" |
| rp2040_flash_gpio `flash_debug_p3` | **base** (both orders) | head "turns the ground symbol sideways" |
| two_sheet_signal_clean `sheet_a`, `sheet_b` | TIE (TT) | "the only difference is … a global vs. local style" |
| mixed_local_and_global `sheet_a`, `sheet_b` | TIE (orders split) | same layout and wiring |

Reading it:

* On the design the issue was filed on, the judge prefers the sheet without the flags
  on both changed sheets, in both orders, for the issue's own reason.
* Where the only difference is the glyph around a label that has to be there anyway
  (the toys), it has no preference.
* **The three base wins are not about flags.** They are layout defects of the sheet the
  solver draws when it is not told which nets carry a hex flag: under `"one"` a
  sub-sheet net with a single pin on the sheet is sized as a flag in the solve
  (`gd_bridge._sub_sheet_single_pin_flag_nets`) and the shipped file is scored with its
  flags (SR-3292), and the plain-label path — `False`, and so `"follow"` — gets neither.
  `gpio_headers` is 30 single-pin header nets: every one needs a name on its pin, and
  the plain-label sheet stacks six of them rotated. That path is the one a default flip
  would put every hierarchy on, and it is less finished than the flagged one.

So the round does not support flipping the default as the code stands; it supports
the issue's reading of a wired two-pin net, and it names what the plain-label path
would have to fix first.
