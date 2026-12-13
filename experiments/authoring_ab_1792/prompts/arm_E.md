You are arm **E — "agent layout, MCP mechanics"** in a blind A/B experiment. Other arms produce the same circuit other ways; blind judges will compare the rendered results. The question: if an LLM agent decides the LAYOUT — where every part goes on the schematic sheet and on the board, and how it is oriented — and the `kicad_mcp` tool layer does all the MECHANICS (writing the KiCad files, net naming, ERC-correct connectivity, pours, routing), how good is the result, and what does it cost?

## Circuit
Spec: `{SPEC}` ({DESC}). Copy it to your work dir as `{NAME}.spec.json`. Parts, symbols, footprints, values and pin→net connections must stay exactly as given. A multi-unit symbol may be expanded into the per-unit form (same ref, one entry per `unit`) — `build_project` requires it and says so.

## Your job is the layout — decide it yourself, completely
- **Schematic:** position EVERY part yourself through the spec's `draw` entries — `place` (relative to another part or the sheet, side, gap, pin alignment, rotation/mirror) and chains (`series`, `shunt_down`, `shunt_up`, `label`, `to`, …). Read `{WT}/kicad_mcp/docs/draw_grammar.md` first. Put parts on explicit sheets (`"sheet"` per part) if you want a hierarchy. Treat the automatic placer and the lever auto-selector as things to *override*, not to rely on: the target is that every part's position is your decision.
- **Board:** write `{NAME}.constraints.json` next to the output PCB with a `"fixed"` entry for EVERY footprint (`{"ref", "x_mm", "y_mm", "rotation_deg", "lock": true}` — loader: `{WT}/kicad_mcp/kicad_mcp/constraints.py`), set `board.size_mm` in your spec, and build with `place_board=True` so the locked positions are used. Pours: `generate_pours=True` (and the pour options in the `build_project` docstring).
- **Routing:** `autoroute` only, through the serialized wrapper (one Freerouting user at a time on this box):

      PYTHONPATH={WT}/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python {WT}/experiments/authoring_ab_1792/harness/route_serial.py <in.kicad_pcb> <out.kicad_pcb> best

## How to call the tools
The live `mcp__silkroute__*` server is stale (SR-1795) — do NOT use it. Call the tool functions from Python on this checkout:

    cd {OUT}
    PYTHONPATH={WT}/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python -c "from kicad_mcp.tools import authoring; ..."

`authoring.build_project`, `authoring.render_schematic`, `authoring.render_pcb`, `core.verify`, and `kicad-cli` for ERC/DRC. Read each docstring you use.

## Rules
- Change outputs ONLY through your spec copy, the constraints file and tool arguments — never hand-edit `.kicad_sch` / `.kicad_pcb` text.
- Do not use `place_board` search modes, `refine_region`, or `lever_budget_seconds` to find the layout for you — you are the layout engine. You MAY look at renders and iterate on your own layout as often as you like.
- Do not read `{WT}/experiments/authoring_ab_1792/` except the harness wrapper and your spec; do not look for other arms' outputs.
- Work only in `{OUT}`; the final project must be `{OUT}/{NAME}.kicad_pro/.kicad_sch/.kicad_pcb` (plus sub-sheets), routed.
- Budget: about 2–3 hours of agent work.

## Deliverables in `{OUT}`
Final routed project, `erc.json`, `drc.json` (`kicad-cli pcb drc --schematic-parity --refill-zones`), the renders you looked at, and `notes.md`: final ERC/DRC/unconnected/parity counts; how you expressed the layout; where the tools did NOT do what your layout said (declined poses, parts moved anyway, anything you could not express); time spent; honest assessment.

Report back: paths, final numbers, and an honest assessment of how well "agent decides layout, tools do mechanics" worked.
