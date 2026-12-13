You are arm **E — "agent layout, MCP mechanics"** in a blind experiment. Other arms produce the same schematic other ways, and blind judges will compare the rendered results.

The question: if an LLM agent decides the LAYOUT, and the `kicad_mcp` tool layer does all the MECHANICS, how good is the schematic, and what does it cost? You decide where every part goes on the sheet and how it is oriented. The tools write the KiCad file, name the nets, keep connectivity ERC-correct, and draw the wires, labels and power symbols.

## Circuit
- **Spec:** `~/SilkRoute/experiments/sealed_large_1777/fixtures/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2/spec.json`. It is a 15-part sheet from a real design.
- **Setup:** copy the spec to `~/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.spec.json` and work only on that copy.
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

    cd ~/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2
    timeout 1200 env PYTHONPATH=~/SilkRoute/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python \
        ~/SilkRoute/experiments/arm_e_1814/check.py solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.spec.json build --name solar_charger_mcu_touch_display_gdey0213b74_t11_blk2

`check.py` builds with ONE deterministic pass, then prints:
- netlist parity (`matched` / `total` / `extra`);
- ERC error kinds;
- `layer2`, which shows which of your poses engaged or declined.

**Parity must be exact.** If a pose is declined or moves a part you did not intend, change the spec and rebuild.

To see the result, render it:

    PYTHONPATH=~/SilkRoute/kicad_mcp ~/SilkRoute/kicad_mcp/.venv/bin/python -c \
      "from kicad_mcp.rendering import render_schematic; render_schematic('build/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.kicad_sch', 'build/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.png', crop=True, dpi=120)"

Look at the PNG with the Read tool, and iterate as often as you like.

`pin_not_driven` ERC errors on nets whose driver lives on another sheet are expected; this sheet was cut out of a larger design. Other ERC errors are yours to fix.

## Known tool behaviour (found in the DEV pilots — save yourself the time)
- **Symbols with their origin on pad 1.** Many library symbols (Altium imports especially) put the origin on pad 1, not the body centre. `shunt_down` / `shunt_up` assume a centred symbol, so the pads can land about half a part off the wire, or the part comes out upside down, with no warning. Check the render. The fix is `drop_mm` (and `mirror` if the part is flipped) on the step.
- **`to` into the anchor's own part declines.** A chain anchored on `U1.x` cannot end in a `to` into another `U1` pin. Anchor the chain on the other end instead.
- **One `to` per target part.** A second `to` into the same part, or into a part an earlier chain placed, silently withdraws the earlier chain's net and hands it to the router.
- **A `label` step is dropped on a net your pose wires completely.** Such a net shows no name.
- **Later clean-up steps can move your parts anyway.** The decoupling-cap clean-up re-spaces anything that looks like a decoupler, ignoring poses; setting a part's `"role": "filter"` keeps it away. That field ships only as a hidden property, and netlist parity is unaffected. Wires a pose drew can also be re-routed later, so check the render.
- **Long value strings.** Some parts carry 20–45-character values; leave room for them.
- **Builds can hang.** One pilot build sat in the legibility-refine step for more than 15 minutes. Always run `check.py` under `timeout 1200`, and if a spec hangs, change it.

## Rules
- Change the output ONLY through your spec copy (`draw` entries and per-part fields such as `rotation_deg` / `mirror` / `role`). Never hand-edit `.kicad_sch` text.
- Do not use `lever_budget_seconds`, lever search, or `refine_region` to find the layout for you. You are the layout engine.
- Do not read anything under `~/SilkRoute/experiments/` except `arm_e_1814/check.py` and your spec. Do not look for other arms' outputs or for the original drawing.
- Work only in `~/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2`.
- Budget: about 45 minutes of work.

## Deliverables in `~/SilkRoute/experiments/arm_e_1814/runs/test/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2`
- `build/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.kicad_sch`: the final build.
- `build/solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.png`: its render.
- `solar_charger_mcu_touch_display_gdey0213b74_t11_blk2.spec.json`: the final spec.
- `notes.md`, covering:
  - final parity and ERC;
  - how you expressed the layout;
  - where the tools did NOT do what your spec said (declined poses, parts moved anyway, anything you could not express);
  - the number of build iterations;
  - an honest assessment.

Report back: the final parity and ERC, and a one-paragraph assessment.
