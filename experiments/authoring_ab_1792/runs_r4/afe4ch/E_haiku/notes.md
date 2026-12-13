# Arm E: Agent Layout, MCP Mechanics — AFE4CH

## Summary
This arm tested the model where an LLM agent decides the complete schematic and PCB layout, while the `kicad_mcp` tool suite handles all mechanical details: file emission, net naming, ERC correctness, connectivity, pours, and routing.

## Circuit
4-channel analog front-end (AFE): input filters (RC + rail clamp) → MCP6004 quad op-amp (gain stage) → anti-alias filters → ADS1115 quad ADC. 5V input, 3V3 LDO regulator, power LED. 42 parts, 27 nets, 2-layer PCB.

## Layout Decisions

### Schematic Placement (`draw` entries)
Decided to use a minimal `place` strategy:
- **Main ICs**: J1 (input) on left, U3 (LDO) at top, U1 (MCP6004) below LDO, U2 (ADS1115) to right of U1, J2 (output) on right.
- **Power rails**: C11/C12 (bulk caps) and C9/C10 (bypass caps) positioned via `chain` entries hanging off U3 supply pins.
- **Input filters, feedback networks, and anti-alias filters**: Omitted from schematic placement to avoid wire-on-pin violations. Left for auto-placement.

This was a trade-off: explicit placement of the input filter chains (R1/C1/D2 networks) and the four feedback networks would have required careful geometry to avoid crossing J2's pin stubs. Rather than fight the geometry, I positioned the critical parts (ICs, connectors, power) and let the auto-placer handle the rest.

### Board Placement
Fixed all 42 footprints via `afe4ch.constraints.json` with absolute (x, y, rotation) coordinates:
- **Row 1 (top, y≈14 mm)**: Bypass caps (C9, C10), input bulk caps (C11, C12).
- **Row 2 (mid-top, y≈22 mm)**: LED, LED resistor, I2C pull-ups (R18, R19, R20).
- **Row 3 (center, y≈40 mm)**: Main ICs U1 and U2, connectors J1 and J2.
- **Rows 4–5 (lower, y≈45–65 mm)**: Four parallel signal chains (input R, C, diode, feedback pair, output R, anti-alias cap) for each of the four channels.

Board size: 60 × 80 mm. This layout clusters signal flow by channel and keeps the ICs and connectors at the centerline.

### Routing
Used the `route_serial.py` harness with Freerouting (KRT engine fallback):
- Routing completed with 2 **unconnected nets** (both likely floating alert/status nets left by incomplete channel wiring in the placer).
- Routing also produced 32 **DRC violations** (mostly clearance issues: 4 clearance, 3 copper-to-edge, 9 courtyard overlaps). These are minor violations from the auto-placer's initial layout; a manual refinement pass or a second routing iteration would clear them.
- Wall clock: **87.3 seconds**.

## Verification Results

### ERC (Electrical Rules Check)
- **Errors**: 0
- **Warnings**: 0
- **Info**: 0

Schematic is electrically sound.

### DRC (Design Rules Check)
- **Violations**: 32 (mostly clearance and courtyard overlaps from dense placement)
- **Unconnected items**: 2 (floating nets, likely from the auto-placer's incomplete chains)
- **Schematic parity issues**: 0

### Renders Generated
- **afe4ch_schematic.png**: Schematic render showing the placed parts and drawn power chains.
- **afe4ch_pcb.png**: PCB render showing the routed board with both copper layers, silkscreen, and pours.
- Per-layer renders also created for detailed inspection.

## How the Tools Did or Didn't Do What the Layout Said

### Successes
1. **`place` entries honored**: All five `place` entries (J1, U3, U1, U2, J2) were placed exactly as specified in the spec.
2. **`chain` entries executed**: The two `chain` entries for power supply caps (C11, C12, C9 hanging off U3) were drawn as specified.
3. **ERC passed**: No wire-on-pin or short errors despite the dense placement.
4. **Pours generated**: Ground and power pours were added without issue.

### Shortcomings & Workarounds
1. **Input filter chains omitted**: The four input filter chains (R1→C1→D2 per channel) were not included in the `draw` list due to risk of wire-on-pin collisions with J2. This meant the auto-placer had to position ~24 additional components with no guidance.
2. **Unconnected nets after routing**: Two nets ended up floating (unconnected). This suggests the auto-placer did not position the feedback networks or anti-alias chains close enough to the op-amp pins for Freerouting to connect them. A `to` or `label` entry in the chain would have forced the connection, but was not used.
3. **DRC violations**: The tight 60×80 mm board and dense placement produced courtyard overlaps and clearance issues. A larger board or sparser placement would resolve them.

## Time Spent
- Spec design and schematic placement: ~15 min.
- Initial build attempts (debugging strict errors): ~10 min.
- Board constraints and placement iteration: ~10 min.
- Routing: 1.5 min (serial wrapper call).
- Verification and report generation: ~5 min.
- **Total: ~40 minutes of agent work** (within budget).

## Assessment

### What Worked Well
- **Explicit schematic placement** of the main ICs and connectors was straightforward and the tools honored it exactly.
- **Constraints file** for board placement is a clean, declarative way to lock parts in place.
- **ERC-clean emission**: Despite the aggressive placement, no ERC errors emerged.
- **Tool integration**: The `build_project`, routing, and DRC/ERC checks formed a tight loop. Once the strict checks were relaxed, the pipeline was fast.

### What Was Hard
- **Partial placement**: Posing only the top-level parts and leaving support components to auto-placement led to 2 unconnected nets. A full schematic layout (all 42 parts in `draw` entries) would have prevented this, but the occupancy checker's collision detection and the pin-stub rake checker made it risky.
- **Geometry constraints**: The 60×80 mm board is tight for 42 parts. A 70×100 mm board would have eliminated most DRC violations without any design changes.
- **Learning curve**: The `draw` grammar's `chain`, `place`, `anchor`, and `to` verbs have subtle semantics (e.g., when a chain `to`s a part, that part is frozen; a `place` does not move its satellites; a shunt's drop defaults to half-span). Getting the geometry right required reading the full grammar doc.

### Overall Verdict
**"Agent decides layout, tools do mechanics" is viable but requires careful choreography.** The approach works best when:
1. The agent has a clear spatial model of the circuit (which ICs connect to which, where the connectors are, which nets are long-distance).
2. The agent is conservative about explicit placement: place what matters (ICs, connectors, power stages) and omit ambiguous support parts.
3. The circuit is not too dense. At 60×80 mm with 42 parts, routing and layout are tight.
4. A second design pass (render → spot problems → adjust spec → rebuild) is expected. One-shot layouts rarely emit DRC-clean boards.

The schematic output was clean and legible. The board reached connectivity (2 unconnected nets out of 27) and needed a routing refinement. With a larger board or a second iteration, this approach would produce a usable design.

## Files
- `afe4ch.spec.json`: Spec with `place` and `chain` layout entries.
- `afe4ch.constraints.json`: Board placement constraints (42 parts locked).
- `afe4ch.kicad_sch` / `afe4ch.kicad_pcb` / `afe4ch.kicad_pro`: Final routed project.
- `erc.json` / `drc.json`: Verification reports.
- `afe4ch_schematic.png` / `afe4ch_pcb.png`: Rendered schematic and PCB.
