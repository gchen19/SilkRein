# Recorded demos

The GIFs in the top-level README are made here, from live sessions against the
MCP server. Nothing on screen is typed by hand: each `record_*.py` spawns
`python -m kicad_mcp.server`, makes real `tools/call` requests over stdio with
the MCP Python client, and writes every request, full JSON result and wall time
to `<demo>/transcript.jsonl` (scratch, checkout and home paths are written as
`<work>` / `<repo>` / `<home>`). `render_demo.py` then draws the frames from that
transcript, reading every number from it.

| Demo | What it shows | Tools it calls |
|---|---|---|
| [`blinker/`](blinker/) | A 9 V 555 LED blinker: template sizing, a refused build (pads off the board), the board placer, ERC/DRC, Freerouting, a fab package | `synthesize_from_template`, `build_project` ×2, `verify`, `render_schematic`, `render_pcb` ×2, `autoroute`, `export_fab_package` |
| [`filter/`](filter/) | A 1 kHz low-pass held to a Bode mask: an order-2 guess fails in ngspice on the built schematic, the architect sizes order 3, which passes | `synthesize_filter`, `build_project`, `spice_simulate` ×2, `decide_architecture`, `synthesize_design`, `render_schematic` |
| [`pdn_ac/`](pdn_ac/) | An ESP32-C3's 3.3 V rail held to a target impedance: a bulk cap alone and a 100 nF/10 nF mix fail, 1 µF/100 nF passes | `build_project` ×3, `analyze_ac_pdn_tool` ×3, `render_pcb` |
| [`pdn_dc/`](pdn_dc/) | IR drop on a 5 V LED-strip splitter: 2 layers miss the budget, a +5V plane passes, and the via check finds the input via over its rating | `build_project` ×2, `autoroute` ×2, `render_pcb` ×2, `analyze_pdn_tool` ×2, `check_via_ampacity_tool` |
| [`antenna/`](antenna/) | A 2.4 GHz inverted-F: the solver setup is checked; the untuned quarter-wave arm is emitted and the gate, solving the board file, refuses it; then the antenna is tuned with losses and solder mask in the model and the gate passes it | `openems_status`, `openems_antenna_setup_check`, `openems_synthesize_ifa`, `render_pcb`, `openems_antenna_gate` |
| [`return_path/`](return_path/) | One trace over a solid ground, a slotted ground, and the slot under a stitched top pour: 4 mm via pitch leaves notches above 8 GHz, 2.5 mm removes them | `build_project` ×4, `autoroute` ×4, `render_pcb` ×4, `openems_simulate_net` ×4 |
| [`chip_antenna/`](chip_antenna/) | A catalog chip antenna (Johanson 2450AT18A): laid out with a trimmed keepout and refused by the vendor-rule check, then laid out with the catalog keepout and passed. Rules only, no field solve | `find_antennas`, `openems_emit_chip_antenna_board` ×2, `openems_chip_antenna_check` ×2 |
| [`part_choice/`](part_choice/) | Five real op-amps compared from their datasheets: a three-way tie at 5 V, a priority that decides it, and a 1.8 V supply for which no part is shown to work. No supplier data, see below | `list_supply_backends`, `compare_parts` ×3 |

The agent's side of each session (what it adds to the template, how it reacts
to a refusal or a failed mask) is fixed in the script, so a re-recording
reproduces the same story; the server's answers are whatever the current tree
returns.

`blinker/` was recorded on 2026-12-23 with the rule layout of
[#366](https://github.com/gchen19/SilkRein/issues/366) (commit `7b896df9`), before it
was merged. Until it is, `main` draws that schematic with the search engine, and it
looks different. It was routed with Freerouting 2.5.0 through `FREEROUTING_JAR`, not the
pinned 2.6.0; the title shows the versions the transcript reports.

`part_choice/` shows no price, stock or lifecycle: they read "unknown". The tools can fetch them
with your own supplier keys, but a transcript here is published word for word, and the suppliers'
terms do not allow that: Mouser's forbid storing its API's answers, DigiKey's forbid passing them
to third parties. (That is our reading, not legal advice.) So the recorder hands the server no key, and
nobody should add supplier data to a demo. The datasheet values come from the tables in
`kicad_mcp/tests/datasets/ec_bench_592`; a model read them from TI's PDFs and no person has checked
them. How many amplifiers a package holds is not in those tables: `AMPS_PER_PACKAGE` in
`render_demo.py` has it, from each datasheet's first pages.

## Re-recording

You need KiCad 10 (`kicad-cli`), and the `kicad_mcp/.venv` from
[`CONTRIBUTING.md`](../../CONTRIBUTING.md). The blinker also needs Java 25 and
the pinned Freerouting jar (`kicad_mcp/.venv/bin/python
.github/provision_freerouting.py`); the filter needs `ngspice`; `pdn_dc` needs
Freerouting too, and both PDN demos build their boards from `pdn_board.py`. `antenna` and
`return_path` need openEMS and its Python bindings
(`.github/provision_openems.sh PREFIX VENV_PYTHON`); `return_path` needs
Freerouting as well. Run `openems_antenna_selftest` first, and record these two
on an otherwise idle machine, one at a time: each solve takes minutes. The renderer
needs `ffmpeg` and the Inter and DejaVu Sans Mono fonts (`apt install ffmpeg
fonts-inter fonts-dejavu-core`), and `cairosvg` to draw the logo (`uv pip install
--python kicad_mcp/.venv cairosvg`). Pillow also needs `libfribidi`, or text is drawn
without kerning.

```bash
kicad_mcp/.venv/bin/python docs/demos/record_blinker.py   # ~70 s, Freerouting included
kicad_mcp/.venv/bin/python docs/demos/record_filter.py    # ~30 s
kicad_mcp/.venv/bin/python docs/demos/record_pdn_ac.py    # ~1 min, no router
kicad_mcp/.venv/bin/python docs/demos/record_pdn_dc.py    # ~1 min, Freerouting included
kicad_mcp/.venv/bin/python docs/demos/record_antenna.py      # ~55 min, four openEMS calls (two gates)
kicad_mcp/.venv/bin/python docs/demos/record_return_path.py  # ~87 min, four openEMS calls (two of 30+)
kicad_mcp/.venv/bin/python docs/demos/record_chip_antenna.py  # ~10 s, no KiCad or solver
kicad_mcp/.venv/bin/python docs/demos/record_part_choice.py   # ~5 s, no KiCad, key or network
kicad_mcp/.venv/bin/python docs/demos/render_demo.py all  # <demo>.gif, .mp4, -poster.png
```

Read the transcript before re-rendering: if the server's answers changed (a
different refusal, a new order), the captions in `render_demo.py` may need to
change with them.

## Logo and colours

The title card shows the full logo and the header the small S, both drawn from
[`logo/svg/`](../../logo/), so a change to the artwork needs only a re-render.

The colours at the top of `render_demo.py` come from the SilkRein logo. Crimson is
for the name and address only; green and dark red mean pass and fail, always with a
mark or a word. The four chart colours stay apart for colour-blind readers, so check
any replacement for that too. Board and schematic pictures keep KiCad's own colours.

## Adding a demo

Write `record_<name>.py` with `mcp_recorder.Recorder`, keep it to one toy
problem with one visible verification signal, and add a `<name>()` storyboard
to `render_demo.py`. Keep the GIF under about 1 MB (8 fps, 960 px, 128
colours already gets a one-minute demo there).
