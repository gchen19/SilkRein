# Phase 13 — Enhanced ERC Design

Detailed design for the "enhanced ERC" phase that catches classes of bugs invisible to KiCad's built-in ERC: voltage mismatches, floating control pins, chicken-and-egg startup cycles. Also produces human-readable connectivity diagrams via mermaid.

This doc is the design reference; `PHASES.md` has the summary entry.

## Goal

Detect the kinds of errors that kill boards at bring-up, in structured form an agent can act on. Specifically:

- Power domain errors: voltage mismatches, missing decoupling, domain-crossing without level shifters
- Control-pin errors: floating EN/NRST/PG, missing pull-ups, contention
- Sequence errors: circular dependencies in power/enable, no startup entry point
- Make the connectivity legible: power tree, enable tree, boot sequence

## 13.1 — Core model: an annotated graph

Two graphs, layered:

**Connectivity graph** (bipartite, already available via `describe_project`):

```
nodes = components ∪ nets
edges = {(component, net) : component.pin_on_net}
```

**Causality graph** (derived, new):

```
nodes = "powerable entities" = components ∪ power_rails
edge types:
  power    rail → component           "comp needs rail to operate"
  enable   driver_comp → target_comp  "driver's output drives target's EN/RST/PG pin"
  derive   regulator → rail           "regulator produces rail"
  external src → node                 "external source (button, always-on, pull-to-rail)"
```

Each 13.x algorithm is a small operation on one of these graphs.

**Library choice:** `networkx` — SCCs, topological sort, DAG analysis all built in. One dependency, no reinvention.

## 13.2 — Semantic annotation schema (minimum for 13)

Annotations hang off nets and pins as tag dicts. Source provenance is tracked so we can audit what came from rules vs. LLM vs. user.

**Per-net tags:**

| Tag | Type | Source priority | Purpose |
|---|---|---|---|
| `kind` | `power` / `ground` / `signal` / `control` / `nc` | rule → inference | gates all other analysis |
| `voltage_nominal_v` | float (for power nets) | explicit, or derived from upstream regulator | mismatch check |
| `source_component` | ref string | graph walk | power tree root |
| `signal_class` | `digital` / `analog` / `diff_pair` / `clock` / `i2c` / `spi` / `usb` / `high_speed` / ... | regex on name → LLM | rule derivation, routing priority |

**Per-pin tags** (overlay on KiCad's built-in pin types):

| Tag | Type | Source priority | Purpose |
|---|---|---|---|
| `function` | `power_in`, `power_out`, `ground`, `digital_io`, `digital_in`, `digital_out`, `analog_in`, `analog_out`, `enable`, `reset`, `power_good`, `clock_in`, `clock_out`, `nc` | regex on pin name → datasheet | causality edges, floating-pin detection |
| `voltage_range_v` | tuple (min, max) | datasheet | mismatch check |
| `default_state` | `driven` / `pulled_up` / `pulled_down` / `floating` | connectivity + rule | floating-pin detection |

**Minimum required for 13's first shipping version:**
- Net `kind` — rule-based from symbol pin types (any net touching a `power_in` pin is probably a power net)
- Pin `function` — regex on pin names from symbols (`EN`, `!RESET`, `PG`, `VCC`, `VDD`, `GND`, `SDA`, `SCL`, etc.)
- *That's it.* Full voltage ranges and datasheet-sourced constraints upgrade depth later.

**Dependency on Phase 12:** only 12a (name/rule-based classification). 12b/12c upgrade accuracy but aren't prerequisites.

## 13.3 — The five algorithms

Each is a ~100–200 line graph operation. Sketched below in pseudocode.

### A. Power-tree extraction → power-tree diagram

```
1. Identify regulator components:
   - symbols in lib Regulator_Linear, Regulator_Switching, etc.
   - OR pins with functions {power_in, power_out} both present
   - OR name patterns: LDO, Buck, Boost, BuckBoost
2. For each regulator R:
   - IN = net connected to power_in pin → R's "parent rail"
   - OUT = net connected to power_out pin → R's "child rail"
3. For each power net N:
   - Find producing regulator (or external source: connector pin, header)
   - Find consuming components (any power_in pin connected to N)
4. Emit tree: external_source → [regulator → [rail → consumer[]]]*
```

Output: JSON tree + mermaid `flowchart TD`. Deterministic.

### B. Enable-tree extraction → enable-tree diagram

```
1. For each pin P with function in {enable, reset, power_good}:
   - N = net connected to P
   - drivers = pins on N with function in {digital_out, power_out, power_good, gpio}
   - If 1 driver: edge (driver.component → P.component)
   - If multiple: open-drain bus — note and handle specially
   - If 0: mark as floating (feeds algorithm C)
2. Build directed graph from these edges
```

Output: JSON graph + mermaid `flowchart LR`.

### C. Floating control-pin check

```
For each pin P with function in {enable, reset}:
  N = net connected to P
  drivers = pins on N with function in digital_out | power_out | power_good
  pulls = resistors on N to a power rail or GND
  external_control = connector pins on N (button, header)
  If not (drivers or pulls or external_control):
    emit violation(severity=error, pin=P,
                   reason="control input with no driver or pull")
```

### D. Voltage-mismatch check

Requires `voltage_nominal_v` on the net and `voltage_range_v` on downstream pins (Phase 12c). Degrades gracefully without:

```
For each net N with kind=signal:
  V_driver = V_nominal of the power rail supplying the driver component
  For each consumer pin Q on N:
    V_range = Q.voltage_range_v (or default to VDD of consumer's power rail)
    If V_driver ∉ V_range:
      emit violation(pin=Q, detected=V_driver, expected=V_range)
```

Minimum-viable version: check only same-voltage-family mismatches inferable from rail names (e.g. a pin on a chip powered from `VCC_1V8` receiving a signal clearly driven by `VCC_3V3`).

### E. Chicken-and-egg detector (the core check)

The algorithm that earns Phase 13 its reason to exist.

```
1. Build causality graph G:
   - nodes: components + power rails
   - edges:
       for each component C:    (rail_of_C.power_in → C)
       for each regulator R:    (R → rail_of_R.power_out)
       for each enable edge (D → T) from algorithm B: (D → T)
2. Compute SCCs: networkx.strongly_connected_components(G)
3. For each SCC with size > 1:
   external_entries = edges from nodes NOT in SCC to nodes IN SCC
     (excluding edges used to build the SCC)
   Valid external entries:
     - connector pins (USB, button, power jack)
     - always-on rails (e.g. 3V3_BACKUP from coin cell)
     - pull-up/pull-down resistors on enable nets that default the chip enabled
     - supervisor chips outside the cycle
   If no valid external entry:
     emit CRITICAL violation:
       "Power/enable cycle with no entry point: {component list}
        Nothing in this cycle can come up on its own power."
   Else:
     emit INFO: "cyclic dependency with entry via {entry_point}"
```

Detects the killer pattern: MCU.GPIO5 enables PMIC.EN; PMIC.VOUT powers VCC_3V3; VCC_3V3 powers MCU.VDD → SCC with no entry unless PMIC.EN has a pull-up or external button.

## 13.4 — Mermaid emitter

Pure function: `annotated_graph → mermaid_string`. Three outputs:

- **Power tree** (`flowchart TD`): regulators as rectangles, rails as rounded boxes, consumers grouped by rail with decoupling count summarized.
- **Enable tree** (`flowchart LR`): components as nodes, labeled edges showing driver-pin → target-pin.
- **Boot sequence** (`sequenceDiagram`): topological sort of the causality DAG (after cycles are resolved/flagged), with inferred milestones (POR, PG assertion, post-reset delay).

**Styling conventions:**
- Red for critical violations / unresolved cycles
- Green for healthy power flow
- Yellow for info-level (cycles with entry points)

No external renderer dependency — mermaid renders wherever markdown is (GitHub, Claude chats, internal docs).

## 13.5 — Tool interface

Five MCP tools, matching the five algorithms:

```
analyze_power_tree(project)          → { tree, mermaid, findings }
analyze_enable_tree(project)         → { graph, mermaid, floating_pins }
check_voltage_mismatch(project)      → { violations }
check_floating_control_pins(project) → { violations }
check_power_cycles(project)          → { cycles, critical, info }
```

Plus one aggregator:

```
enhanced_erc_report(project) → {
  power_tree, enable_tree, all_violations, mermaid_bundle
}
```

All outputs follow the invariants:
- **I2** — structured, machine-readable, mutation returns delta vs check
- **I3** — include both summary counts and full item lists until trust is earned

## 13.6 — Module layout

```
kicad_mcp/analysis/
  graph.py           # NetGraph + CausalityGraph types (networkx backed)
  annotate.py        # pin+net tag inference (rule-based; Phase 12a lives here)
  power_tree.py      # algorithm A
  enable_tree.py     # algorithm B
  checks.py          # algorithms C, D, E
  mermaid.py         # emitter
  __init__.py        # high-level façades
```

## 13.7 — Open questions (tracked, not blockers)

1. **Open-drain buses** (I²C, reset lines with wired-OR drivers) — multiple "drivers" on one net. Algorithm B needs an open-drain mode that doesn't flag these as contention.
2. **Filters between signals** (series resistor on a signal, or ferrite bead) — is a pin "driven by" another pin through a passive? Usually yes; should we traverse passives automatically?
3. **Always-on rails from batteries / coin cells** — annotation required, or recognition from `Battery` / `Battery_Cell` symbols.
4. **Supervisor / sequencer chips** — external-entry pattern match needs to recognize voltage supervisors and power-sequencing ICs as valid entry points.
5. **Redundant power** — two regulators producing the same rail via OR-ing MOSFETs. Not a cycle, but looks like one naively.

None block a first version. Each becomes a tagged issue in the tracker.

## 13.8 — Exit criteria

**13a (trees + mermaid)** is done when, for solar_charger:
- Power-tree diagram correctly shows `VBUS → charger → VSYS → LDO/boost → per-chip consumers`.
- Enable-tree diagram correctly shows which MCU GPIOs drive which PMIC/peripheral enables.
- Both diagrams are eyeball-consistent with the hand-drawn schematic.

**13b (checks)** is done when:
- All three checks run on solar_charger with zero false-positives after annotation tuning.
- Chicken-and-egg detector catches at least one synthetic cycle we introduce for testing.
- All checks return structured violations in the same shape as existing ERC/DRC.

## Cross-cutting: placement constraints

Not a Phase 13 concept but lives in the same analysis neighborhood. Components like USB-C, mounting holes, board-to-board connectors have fixed mechanical positions. Represented as a sidecar `constraints.json` alongside the `.kicad_pro`:

```json
{
  "placement_constraints": [
    {
      "ref": "J1",
      "kind": "fixed",
      "x_mm": 0.0, "y_mm": 25.0,
      "rotation_deg": 90,
      "layer": "F.Cu",
      "source": "user",
      "notes": "USB-C at board edge, matches enclosure cutout"
    },
    {
      "ref": "H1..H4",
      "kind": "zone",
      "zone_polygon": [[0,0], [50,0], [50,40], [0,40]],
      "source": "derived_from_enclosure"
    }
  ]
}
```

Consumed by:
- Phase 1 mutations — `move_footprint` refuses to move a `kind: "fixed"` component, emits an explicit override flag if the agent really wants to.
- Phase 3 queries — `find_footprints(constrained=True)` filter.
- Phase 6 autorouter — constraints passed to backends that honor them; Freerouting respects already-placed parts so fixed-and-preplaced is the simplest implementation.
- Phase 12d rule derivation — e.g. "connector mating zone must be clear of traces."
