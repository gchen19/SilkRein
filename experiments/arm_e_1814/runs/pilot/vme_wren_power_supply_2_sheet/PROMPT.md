You are arm **E — "agent layout, MCP mechanics"** in a blind experiment. Other arms produce the same schematic other ways, and blind judges will compare the rendered results.

The question: if an LLM agent decides the LAYOUT, and the `kicad_mcp` tool layer does all the MECHANICS, how good is the schematic, and what does it cost? You decide where every part goes on the sheet and how it is oriented. The tools write the KiCad file, name the nets, keep connectivity ERC-correct, and draw the wires, labels and power symbols.

## Circuit
- **Spec:** `~/SilkRoute/experiments/sealed_large_1777/fixtures/vme_wren_power_supply_2_sheet/spec.json`. It is a 40-part sheet from a real design.
- **Setup:** copy the spec to `~/SilkRoute/experiments/arm_e_1814/runs/pilot/vme_wren_power_supply_2_sheet/vme_wren_power_supply_2_sheet.spec.json` and work only on that copy.
- **What must not change:** parts, symbols, values and pin→net connections. The `_lib_symbols` blocks stay as given.
- **Multi-unit parts:** a multi-unit part may already be in per-unit form (same ref, one entry per `unit`); keep it that way.

## Your job is the layout — decide it yourself, completely
- Position EVERY part yourself through the spec's top-level `draw` list:
  - `place` entries: relative to another part or to the sheet, with side, gap, pin alignment, rotation and mirror;
  - chains: `series`, `shunt_down`, `shunt_up`, `label`, `to`, and so on.
- Read `~/SilkRoute/kicad_mcp/docs/draw_grammar.md` first; it is the whole vocabulary. Also read the `place` section it links (SR-1556).
- The goal is a sheet an engineer would want to review:
  - recognisable functional blocks;
  - signal flow left to right;
  - supplies up and ground down;
  - decoupling next to the pin it serves;
  - no overlapping text;
  - no misleading connectivity.
- Treat the automatic placer as something to *override*, not to rely on: every part's position should be your decision.

## How to build and check
Run everything with this checkout's code:

    cd ~/SilkRoute/experiments/arm_e_1814/runs/pilot/vme_wren_power_supply_2_sheet
    PYTHONPATH=~/SilkRoute/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python \
        ~/SilkRoute/experiments/arm_e_1814/check.py vme_wren_power_supply_2_sheet.spec.json build --name vme_wren_power_supply_2_sheet

`check.py` builds with ONE deterministic pass, then prints:
- netlist parity (`matched` / `total` / `extra`);
- ERC error kinds;
- `layer2`, which shows which of your poses engaged or declined.

**Parity must be exact.** If a pose is declined or moves a part you did not intend, change the spec and rebuild.

To see the result, render it:

    PYTHONPATH=~/SilkRoute/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python -c \
      "from kicad_mcp.rendering import render_schematic; render_schematic('build/vme_wren_power_supply_2_sheet.kicad_sch', 'build/vme_wren_power_supply_2_sheet.png', crop=True, dpi=120)"

Look at the PNG with the Read tool, and iterate as often as you like.

`pin_not_driven` ERC errors on nets whose driver lives on another sheet are expected; this sheet was cut out of a larger design. Other ERC errors are yours to fix.

## Rules
- Change the output ONLY through your spec copy (`draw` entries and per-part fields such as `rotation_deg` / `mirror`). Never hand-edit `.kicad_sch` text.
- Do not use `lever_budget_seconds`, lever search, or `refine_region` to find the layout for you. You are the layout engine.
- Do not read anything under `~/SilkRoute/experiments/` except `arm_e_1814/check.py` and your spec. Do not look for other arms' outputs or for the original drawing.
- Work only in `~/SilkRoute/experiments/arm_e_1814/runs/pilot/vme_wren_power_supply_2_sheet`.
- Budget: about 60 minutes of work.

## Deliverables in `~/SilkRoute/experiments/arm_e_1814/runs/pilot/vme_wren_power_supply_2_sheet`
- `build/vme_wren_power_supply_2_sheet.kicad_sch`: the final build.
- `build/vme_wren_power_supply_2_sheet.png`: its render.
- `vme_wren_power_supply_2_sheet.spec.json`: the final spec.
- `notes.md`, covering:
  - final parity and ERC;
  - how you expressed the layout;
  - where the tools did NOT do what your spec said (declined poses, parts moved anyway, anything you could not express);
  - the number of build iterations;
  - an honest assessment.

Report back: the final parity and ERC, and a one-paragraph assessment.
