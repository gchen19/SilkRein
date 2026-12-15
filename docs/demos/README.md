# Recorded demos

The GIFs in the top-level README are made here, from live sessions against the
MCP server. Nothing on screen is typed by hand: each `record_*.py` spawns
`python -m kicad_mcp.server`, makes real `tools/call` requests over stdio with
the MCP Python client, and writes every request, full JSON result and wall time
to `<demo>/transcript.jsonl` (scratch and checkout paths are written as
`<work>` / `<repo>`). `render_demo.py` then draws the frames from that
transcript, reading every number from it.

| Demo | What it shows | Tools it calls |
|---|---|---|
| [`blinker/`](blinker/) | A 9 V 555 LED blinker: template sizing, a refused build (pads off the board), the board placer, ERC/DRC, Freerouting, a fab package | `synthesize_from_template`, `build_project` ×2, `verify`, `render_schematic`, `render_pcb` ×2, `autoroute`, `export_fab_package` |
| [`filter/`](filter/) | A 1 kHz low-pass held to a Bode mask: an order-2 guess fails in ngspice on the built schematic, the architect sizes order 3, which passes | `synthesize_filter`, `build_project`, `spice_simulate` ×2, `decide_architecture`, `synthesize_design`, `render_schematic` |

The agent's side of each session (what it adds to the template, how it reacts
to a refusal or a failed mask) is fixed in the script, so a re-recording
reproduces the same story; the server's answers are whatever the current tree
returns.

## Re-recording

You need KiCad 10 (`kicad-cli`), and the `kicad_mcp/.venv` from
[`CONTRIBUTING.md`](../../CONTRIBUTING.md). The blinker also needs Java 25 and
the pinned Freerouting jar (`kicad_mcp/.venv/bin/python
.github/provision_freerouting.py`); the filter needs `ngspice`. The renderer
needs `ffmpeg` and the Inter and DejaVu Sans Mono fonts (`apt install ffmpeg
fonts-inter fonts-dejavu-core`).

```bash
kicad_mcp/.venv/bin/python docs/demos/record_blinker.py   # ~70 s, Freerouting included
kicad_mcp/.venv/bin/python docs/demos/record_filter.py    # ~30 s
kicad_mcp/.venv/bin/python docs/demos/render_demo.py all  # <demo>.gif, .mp4, -poster.png
```

Read the transcript before re-rendering: if the server's answers changed (a
different refusal, a new order), the captions in `render_demo.py` may need to
change with them.

## Adding a demo

Write `record_<name>.py` with `mcp_recorder.Recorder`, keep it to one toy
problem with one visible verification signal, and add a `<name>()` storyboard
to `render_demo.py`. Keep the GIF under about 1 MB (8 fps, 960 px, 128
colours already gets a one-minute demo there).
