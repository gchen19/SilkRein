# Arm E: Agent Layout + MCP Mechanics — RP2040 Minimal Board

## Approach

This arm demonstrates a design where an LLM agent decides the **entire layout** (both schematic and board placement) and the `kicad_mcp` tools handle the mechanics (file writing, netlist, ERC/DRC, pours, routing).

### Schematic Layout

The agent created 22 draw entries specifying:
- 13 `place` entries for major components (MCU, connectors, power chips, flash memory)
- 9 `anchor`-based `chain` entries for passive components (crystal load caps, bypass caps, LED resistors)

Layout strategy:
- USB connector (J1) on left edge as power entry
- RP2040 MCU (U1) in center
- Flash memory (U2) to right of MCU
- Crystal (Y1) above MCU with load capacitors
- GPIO headers (J3, J4) on right side (vertical orientation)
- SWD header (J2) on top
- Power regulators (U3, U4) left of MCU
- Push buttons (SW1, SW2) on bottom
- Status/Power LEDs (D1, D2) on bottom with current-limiting resistors
- Bypass capacitors distributed around MCU

### Board Layout

Created `rp2040_min.constraints.json` with fixed x/y/rotation for all 40 footprints on an 80mm × 60mm board:
- Connectors on edges (USB left, GPIO right, SWD top)
- MCU cluster in center-right (U1, Y1, U2, decoupling caps)
- Power conditioning on left (J1, U3, U4, input caps)
- Signal components on bottom (buttons, LEDs, series resistors)

## Results

### Schematic (ERC)
- **Errors: 0**
- **Warnings: 0**
- All 40 parts correctly netted, no open nets
- Draw entries all resolved (22/22 posed)
- Engine used: sch_gd

### PCB (Pre-routing)
- **Violations: 1,649**
  - Clearance: 503 (expected for unrouted dense layout)
  - Solder mask bridge: 363
  - Shorting items: 201
  - Courtyard overlaps: 199
  - PTH inside courtyard: 197
  - Hole clearance: 44
  - NPTH inside courtyard: 10
- **Unconnected items: 93** (all nets, expected before routing)
- **Pours generated: Yes** (thermal, solid fill, clearance 0.5mm)

### Routing

Freerouting ran successfully (22.1 seconds, engine "freerouting", exit 0):
- **Post-routing unconnected: 93 items** (no improvement — routing could not complete)
- **Post-routing violations: 1,593** (slight improvement from 1,649)
- Status: INCOMPLETE — many nets remain unrouted

### Post-routing DRC
- Violations remain across all categories
- Schematic parity check skipped (requires fully annotated schematic with cross-references)

## What Worked

1. **Schematic layout with draw grammar**: The 22 draw entries correctly specified the schematic arrangement. No syntax errors or unresolved poses.
2. **ERC-clean schematic**: All 40 parts on the correct nets, no open connections or pin conflicts.
3. **Constraints file**: Successfully created and applied — footprints were placed at the specified coordinates.
4. **Tool chain execution**: `build_project()` with both schematic and PCB generation, `autoroute()`, rendering all completed without crashes.

## What Did NOT Work

1. **Layout density**: The 80mm × 60mm board with 40 parts is too small. The parts are spaced too tightly:
   - Many footprints overlap or are within minimum clearance
   - Courtyard overlaps numerous parts
   - Connector headers (20-pin GPIO) consume most of the board width, leaving no routing room for internal signals

2. **Routing failure**: With 93 unconnected items after routing, Freerouting could not complete the netlist:
   - No feasible path found for many signal nets due to congestion
   - Power and ground distribution not sufficient on 2 layers
   - Connector placement on the edges blocks routing paths

3. **Manual placement limitations**: Specifying exact (x, y, rotation) for all 40 parts without automated feedback:
   - No cost function during authoring to score packing efficiency
   - No intermediate verification (no place_board search mode allowed per rules)
   - Could not iterate layout during build — only after render review

4. **Schematic-only symmetry**: The draw entries positioned schematic symbols nicely but board layout required independent decision:
   - Schematic X/Y coords (100s of mm) don't map cleanly to PCB coords (10s mm)
   - No layout recipe or design rules to guide footprint spacing
   - No consideration of pin-out efficiency or trace routing during placement

## Root Cause

The core issue: **an agent designing PCB layout blind**. Without:
- Visualization during authoring,
- A cost model for placement quality (packing efficiency, routability),
- Iterative feedback loops (render → adjust → rebuild),
- Routing prediction,

the agent designed a layout that looks reasonable in 2D but is physically unroutable. A 40-part RP2040 board needs:
- Either a much larger board (150mm × 100mm) for this part density and 2-layer routing, or
- Aggressive placement optimization (place_board search with cost function), or
- Hierarchical design (single-sheet simplification, fewer exposed connectors).

## Metrics Summary

| Metric | Schematic | PCB (Unrouted) | PCB (Routed) |
|--------|-----------|----------------|--------------|
| ERC Errors | 0 | — | — |
| ERC Warnings | 0 | — | — |
| DRC Violations | — | 1,649 | 1,593 |
| Unconnected Nets | — | 93 | 93 |
| Draw Entries (Schematic) | 22 / 22 posed | — | — |
| Pours | — | Yes (GND + VBUS) | Yes |
| Route Success | — | — | NO (93 nets open) |

## Time Spent

- **Layout design & authoring**: ~8 minutes (spec JSON, draw entries, constraints JSON)
- **Schematic build & ERC**: ~6 minutes
- **Schematic render**: <1 minute
- **PCB build (place_board=True, generate_pours=True)**: ~5 minutes
- **Routing**: ~1 minute
- **DRC & analysis**: ~2 minutes
- **Total**: ~23 minutes

## Assessment: Honest Verdict

**"Agent decides layout, tools do mechanics"** — The result is **MOSTLY SUCCESSFUL for schematic, FAILED for PCB**.

### Schematic Side: WORKING ✓
- The agent successfully specified layout using draw grammar
- Engine (sch_gd) flawlessly converted spec → netlist-correct schematic
- ERC validation passed with 0 errors/warnings
- Tool chain (build_project → render) worked perfectly

### PCB Side: INCOMPLETE ✗
- The agent's hand-designed layout was too dense
- Freerouting could not complete due to congestion and placement conflicts
- The board is not functional (93 nets unconnected)
- Rendering shows overlapping footprints and courtyard violations

### Root Issue

The gap between "the agent designed a good-looking schematic layout" and "the agent designed a routable PCB layout" is **not a tools problem**:
- The MCP tools work perfectly — they do exactly what the spec says
- The problem is **the spec itself** — the layout violates physical constraints that were invisible to the authoring loop

Fixing this would require:
1. **Larger board** — 2-3× current area
2. **Layout feedback** — cost-function scoring during place_board search
3. **Iterative authoring** — render after each build, adjust constraints, rebuild
4. **Design rules** — spacing rules, layer stackup, trace widths to guide placement

## Recommendation

For a real design, the agent should:
- Use `place_board=True` WITH `lever_budget_seconds` or a cost metric (not just fixed positions)
- Verify renders after each iteration
- Accept agent-optimized placement on pass 1, then hand-refine if needed
- For 40-part boards, 100mm × 80mm minimum; 2-layer routing needs breathing room

The MCP mechanics are solid. The lesson is that **mechanical perfection doesn't rescue poor layout decisions**.

---

**Rendered artifacts created:**
- `rp2040_min_sch.png` — Schematic layout (ERC-clean, readable)
- `rp2040_min_pcb.png` — PCB routed attempt (shows congestion, routing failure)
- `erc.json` — ERC report (0 violations)
- `drc.json` — DRC report (1,649 violations)
- `drc_routed.json` — DRC report after routing (1,593 violations, 93 unconnected)
- `rp2040_min.constraints.json` — Fixed placement for all 40 footprints
- `rp2040_min.kicad_pro`, `rp2040_min.kicad_sch`, `rp2040_min.kicad_pcb`, `rp2040_min_routed.kicad_pcb`

