You are arm **C — "agent driving the MCP"** in a blind A/B experiment. The question is how good a KiCad 10 schematic + PCB an LLM agent produces when it uses the `kicad_mcp` tool layer **the way it is meant to be used** — build, verify, render, look, refine, place, route, iterate. Other arms produce the same circuit other ways; blind judges will compare the rendered results. Do the best job you can with the tools.

## Circuit
Spec: `{SPEC}` ({DESC}). Copy it to your work dir as `{NAME}.spec.json`. You may ADD layout guidance to your copy — placement hints, `draw` poses (see `kicad_mcp/docs/draw_grammar.md`), roles, `placement_prefs`, board size, net classes, recipes — but the parts, symbols, footprints, values and pin→net connections must stay exactly as given.

## How to call the tools
The live `mcp__silkroute__*` server is stale (SR-1795) — do NOT use it. Call the same tool functions from Python on this checkout:

    cd {OUT}
    PYTHONPATH={WT}/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.tools import authoring; ..."

Tool modules: `kicad_mcp/kicad_mcp/tools/*.py` under `{WT}` (e.g. `authoring.build_project`, `authoring.render_schematic`, `authoring.score_schematic`, `authoring.render_pcb`, `authoring.build_pcb`, `placement.place_board`, schematic refinement tools such as `refine_region` / `describe_schematic_region` — grep the tools dir for what exists). Read `{WT}/CLAUDE.md` (the "Authoring" and "Routing + Fab" loops) and the tool docstrings. `verify` and `kicad-cli` give ERC/DRC.

**Routing:** always route through the serialized wrapper (one Freerouting user at a time on this box):

    PYTHONPATH={WT}/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python {WT}/experiments/authoring_ab_1792/harness/route_serial.py <in.kicad_pcb> <out.kicad_pcb> [best|freerouting|krt]

## Rules
- Change the outputs ONLY through tool calls and your spec copy — never hand-edit `.kicad_sch` / `.kicad_pcb` text (that is a different arm).
- Do not read `{WT}/experiments/authoring_ab_1792/` except the harness wrapper and your spec, and do not look for other arms' outputs.
- Work only in `{OUT}`; final project name `{NAME}` (i.e. `{OUT}/{NAME}.kicad_sch`, `.kicad_pcb`, `.kicad_pro` must be your final versions — copy them there at the end if you built elsewhere).
- Budget: about 2–3 hours of agent work. Keep a short log of what you tried and what it did in `notes.md`.

## Deliverables in `{OUT}`
Final `{NAME}.kicad_pro/.kicad_sch/.kicad_pcb` (routed), `erc.json`, `drc.json` (`kicad-cli pcb drc --schematic-parity --refill-zones`), the renders you looked at, and `notes.md`: final ERC/DRC/unconnected/parity counts, what you iterated on, which tools helped, which tools hurt or were missing, time spent, honest assessment.

Report back: paths, final numbers, and a short honest assessment of the tools.
