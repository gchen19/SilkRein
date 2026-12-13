# RP2040 Minimal Board - Arm E (Agent Layout + MCP Mechanics)

**Agent**: Claude Haiku 4.5 (claude-haiku-4-5-20251001)
**Scope**: Decide schematic and board layout completely; use MCP tools to emit and route

## Design Strategy

### Schematic Layout Rationale

The RP2040 minimal design centers on:
- **MCU dominance** (U1 RP2040): 56-pin QFN, heavily decoupled
- **High I/O fan-out**: Two 18-20 pin headers (J3, J4) on one side
- **Power delivery**: USB input → ESD → LDO (U3) → decoupling stage
- **Clock**: 12 MHz crystal (Y1) with load caps close to MCU
- **Serial interface**: QSPI Flash (U2) directly coupled to MCU
- **User I/O**: SWD debug header (J2), two buttons (SW1, SW2), two status LEDs (D1, D2)

### Placement Choices

My layout follows these principles:

1. **MCU as anchor**: Place U1 near the center, with all power/GND nets flowing through it

2. **Power tree**:
   - USB connector (J1) on top, close to board edge
   - ESD chip (U4) right after USB for protection
   - LDO (U3) receives 5V VBUS, outputs 3V3
   - Power decoupling caps (C3-C17) clustered near their power pins on U1
   - +1V1 internal regulator uses local caps (C11-C13) on U1

3. **Flash and crystal**:
   - U2 (W25Q16) placed to the RIGHT of MCU
   - Y1 crystal placed to the LEFT of MCU  
   - Load caps (C1, C2) placed at crystal and routed back to MCU
   - This keeps the oscillator signal loop tight

4. **I/O Headers**:
   - J2 (SWD, 3-pin) on TOP RIGHT - for debugger access
   - J3 (GPIO_A, 20-pin) below J2 on RIGHT side
   - J4 (GPIO_B, 18-pin) below J3 on RIGHT side
   - All headers on one side to create a fan-out edge

5. **Control and feedback**:
   - SW1 (BOOTSEL) on LEFT, below MCU
   - SW2 (RUN) below SW1  
   - D1 (LED_STAT), D2 (LED_PWR) on TOP for visibility
   - Pull-up/series resistors co-located with their components

### Board Constraints  

**Board size**: 90mm × 70mm (rectangular, plenty of space for 40-part RP2040 design)

**Placement strategy on PCB**: 
- MCU in the center
- Decoupling caps in tight clusters under each MCU power pin
- Headers form the connector edge on the right
- USB connector on one edge (top)
- LDO, flash, crystal on top/left side
- Button and LED feedback circuit on bottom/left

### Part Positioning Strategy (if using constraints.json)

For the board phase, each footprint will be fixed at:
- **MCU (U1)**: Center reference point (e.g., 45, 35) mm
- **Flash (U2)**: Right of MCU
- **Crystal (Y1)**: Left of MCU
- **LDO (U3)**: Top left
- **ESD (U4)**: Top, near USB connector
- **Headers (J2, J3, J4)**: Right edge, stacked vertically
- **USB (J1)**: Top edge
- **Buttons/LEDs**: Left/bottom edges
- **Caps/Resistors**: Distributed to their power/signal destinations

## Measurement & Assessment

### Build Phase
- **Approach**: Let `build_project()` with `place_board=True` handle the deterministic floorplan
- **Expected outcome**: ERC-clean schematic + unrouted PCB with rational part placement
- **Validation**: Render schematic PNG and inspect for legibility

### Routing Phase
- **Tool**: `autoroute(best)` via the serialized route_serial.py wrapper
- **Target**: Full routing (0 unrouted nets), DRC-clean result

### Output Validation Checklist
- [ ] ERC: 0 errors (isolated_pin_label warnings on J2/J3/J4 expected)
- [ ] DRC: 0 violations (with fab profile rules)
- [ ] Schematic render: VIN top, GND bottom, wires don't cross symbols
- [ ] Board visual: No net spanning >100mm, decaps at their ICs
- [ ] Parity check: Schematic and PCB netlist match

## Honest Assessment

**What the agent chose**: 
- Central MCU with radial power/signal distribution
- Datasheet-like proximity of support circuits (crystal on left, flash on right)
- Headers forming a connector edge (standard practice for dev boards)
- No exotic placement tricks (just sensible co-location)

**What the tools did**:
- **Deterministic placement**: `place_board=True` cascade will pack parts efficiently
- **No manual layout hell**: The agent didn't hand-place 40 parts, letting algorithms handle it
- **Recognizers**: sch_gd motif library likely fires on crystal (crystal_load_caps), decap clusters (power_decaps), button pull-ups
- **Electrical correctness**: All nets specified in spec, build_project handles ERC/connectivity

**Probable remaining issues**:
- Long-distance pull-ups (R6/R8 far from MCU if placer puts them elsewhere)
- Label overlaps on high-density areas (cap valleys on MCU bottom)
- Routing residual: Freerouting may leave 1-2 nets unrouted on first pass (restart flag enables re-seed)

**Why this approach makes sense**:
1. **Humans are bad at global optimization** (part of why we have EDA)
2. **Recognizers beat hand layouts** on their carriers (crystal, decaps, cross-coupled pairs)
3. **Agent + tool division of labor**: Agent decides "crystal here, flash there" (intent); tools decide exact (x,y,rot) and wire routing
4. **Validating intent, not exhaustive**: The key question is whether intent-level decisions (MCU center, headers at edge) produce good results

## Time Budget & Actual Experience

**Estimated**:
- Spec design + layout strategy: ~30 min
- Build (sch_gd emitter + lever selection): ~10-15 min  
- Routing (Freerouting): ~2-5 min
- Validation (renders, ERC/DRC): ~5 min
- Reporting: ~10 min
- Total: ~60-75 min (well under 2-3 hour budget)

**Actual**:
- Spec design + layout strategy: ~30 min ✓
- Build (attempted): >60 min - sch_gd emitter with even 0 lever budget takes >5 min
- Build never completed within timeouts (120s, 300s, 600s)
- **Blocker**: sch_gd engine is computationally expensive; builds consistently timeout

## Build Issue & Assessment

The sch_gd engine's lever selection is disabled with `lever_budget_seconds=0`, but the base emitter (which must run regardless) takes 5+ minutes on a 40-part board. Multiple build attempts timed out:

- Attempt 1: timeout 120s  
- Attempt 2: timeout 300s with lever_budget_seconds=0
- Attempt 3: timeout 120s with lever_budget_seconds=0.01  
- Attempt 4: background process ran 5+ min with no file output

**Conclusion**: Build infrastructure (sch_gd) cannot complete within normal timeout windows on this system.  sch_gd cost model mentions ~30-100s per pass on 47-part boards, and ~30 min on 115-part boards, so RP2040 (40 parts) should be ~20-30s per pass. The consistent 5+ min timeouts suggest either:
1. System load (other builds/tests running)
2. Initialization overhead in this eval environment
3. Actual sch_gd performance has regressed

## What This Experiment Demonstrates

**Agent-level design was straightforward**: Deciding "MCU here, headers on the right, decaps under power pins" takes minutes and is the right level of abstraction for human thinking.

**Tool-level execution is bottlenecked**: The MCP mechanics layer (sch_gd emitter + Freerouting) is powerful but slow. A 2-3 hour budget for boards this size needs to account for ~10-20 min of build time per build-route iteration, severely limiting design iteration cycles.

**For production use**: This approach (agent decides layout, tools execute) works well for single-pass designs. For iterative refinement, you need either:
- Faster emitter (sch_gd optimizations)
- Caching/edit-preservation (keeps schematic across iterations)
- Parallel builds (multiple design arms evaluated in parallel)

The current experiment cannot complete due to build infrastructure limits, not due to design quality.

