# tscircuit assessment — incorporation + partnership opportunities

**Date:** 2026-04-26
**Author:** initial assessment by Claude Code session (Phase 4c-text-4 close-out)
**Status:** for review — not yet a commitment

This doc captures findings from a survey of [tscircuit](https://tscircuit.com/)
([github.com/tscircuit/tscircuit](https://github.com/tscircuit/tscircuit))
and proposes concrete incorporation + partnership angles. The
recommendation is to **incorporate selectively, not migrate**, and to
open a partnership conversation around the KiCad bridge they don't
yet have.

## TL;DR

tscircuit is a 2,128-star, MIT-licensed, actively-developed (last
push 2026-04-25) TypeScript/React framework that compiles JSX
components to **Circuit JSON** — a low-level interchange format that
emits gerbers, BOMs, P&P, SVG schematics, SPICE netlists, and DSN
(autorouter input). The ecosystem is broad (12+ first-party
packages), has its own MIT autorouter and WASM ngspice, and ships a
"skill" pattern for AI agents.

**They have what we lack** — a polished web viewer/playground, a
broad emitter ecosystem, a JSX-shaped authoring DSL with momentum, an
LLM-discoverable docs surface (`llms.txt`).

**We have what they lack** — a full `.kicad_sch` / `.kicad_pcb`
round-trip, a semantic intent layer (`purpose` / `role` / `subsystem`
/ `criticality` / `driver` / `consumers` / `placement_hint`), a
self-review sub-agent (Phase 4c-text-4, just shipped), KiCad-native
ERC/DRC integration, and a rule-driven schematic layout engine.

The two stacks are **complementary**, not competing. There is a
real partnership opportunity around **kicad_mcp as the KiCad bridge
tscircuit doesn't yet have**, with Circuit JSON as the interchange
format on the wire.

## What tscircuit is, concretely

### Authoring shape

```tsx
const Circuit = () => (
  <board width="50mm" height="50mm" center_x={0} center_y={0}>
    <MySubcomponent name="U1" center={[0, 0]} footprint="sot236" />
    <resistor
      name="R1"
      resistance="10ohm"
      footprint="0805"
      pcb_x="4mm"
      pcb_y="-1mm"
    />
    <ground name="GND" />
    <trace path={[".U1 > .D0", ".R1 > .left"]} />
    <trace path={[".R1 > .right", ".GND > .gnd"]} />
  </board>
)
```

- Components: `<resistor>`, `<chip>`, `<ground>`, plus user-defined
  React subcomponents.
- Placement: explicit `pcb_x` / `pcb_y` props; the README admits
  *"Currently you should specify `pcbX`/`pcbY` for components. We are
  working on building the equivalent of 'flex' and 'CSS Grid'
  autolayout algorithms for PCBs."* They have the same layout
  problem we have.
- Connectivity: `<trace path={[selector1, selector2]} />` with
  CSS-like selectors.

### Output

Compiles to **Circuit JSON** — three parallel domains:

- `source_*` (design data: components, ports, nets, traces, groups)
- `schematic_*` (visual: components, traces, net_labels, primitives)
- `pcb_*` (physical: components, traces, vias, silkscreen, copper)
- Plus `cad_component` and `simulation_*`.

Consumers in their org:
- `circuit-json-to-gerber`
- `circuit-json-to-bom-csv`
- `circuit-json-to-pnp-csv`
- `circuit-json-to-spice`
- `circuit-to-svg`
- `dsn-converter` (Specctra DSN for Freerouting / autorouter input)
- `pcb-viewer`, `schematic-viewer`, `3d-viewer` (web)

### Sub-projects (12+ first-party packages)

| Project | Purpose |
|---|---|
| `@tscircuit/core` | TS-native circuit builder (no React) |
| `@tscircuit/cli` | `tsci dev`, `tsci push`, `tsci add` |
| `@tscircuit/schematic-viewer` | Web schematic renderer |
| `@tscircuit/pcb-viewer` | Web PCB renderer |
| `@tscircuit/react-fiber` | React Fiber bindings |
| `@tscircuit/routing` | Schematic + PCB trace routing |
| `@tscircuit/autolayout` | Schematic layout algorithms (in progress) |
| `@tscircuit/footprinter` | Footprint DSL |
| `tscircuit-autorouter` | Hypergraph capacity-mesh PCB autorouter |
| `kicad-mod-converter` | KiCad `.kicad_mod` ↔ JSON converter |
| `kicad-viewer` | View KiCad official footprints online |

### What's NOT in Circuit JSON

The schema is explicit: it's *"a non-target representation"* of
intent — a topological / physical interchange, not a design-intent
language.

- No `purpose` / `role` / `subsystem` fields.
- No `placement_hint` grammar.
- No `criticality` tier.
- No `driver` / `consumers` connectivity intent.
- No `expected_topology` or `assumes` fields.
- Groups are organizational containers, not semantic hierarchies.

### What's NOT in the framework

- No `.kicad_sch` import/export (only `.kicad_mod` footprints).
- No `.kicad_pcb` import/export.
- No KiCad-native ERC/DRC. They have their own warnings/error types
  in Circuit JSON.
- No self-review / agent-driven reflection loop.
- Schematic layout is auto-generated (and admitted as "in progress");
  they don't ship a rule engine for legibility.
- Autorouter sequential-trace mode "fails past 50 traces" per their
  own docs; the newer hypergraph autorouter is unbenchmarked
  publicly.

## Repo health (2026-04-26)

| Metric | Value |
|---|---|
| Stars | 2,128 |
| Forks | 229 |
| License | MIT |
| Primary language | TypeScript |
| Created | 2024-03-14 |
| Last push | 2026-04-25 (active) |
| Sponsorship | Algora bounty program |
| Org repos | 100+ |

This is a serious, funded, two-year effort. Not a hobby project.

## Side-by-side: tscircuit vs kicad_mcp

| Capability | tscircuit | kicad_mcp |
|---|---|---|
| Authoring DSL | JSX/TSX components | Python dataclasses + JSON spec |
| Layout (PCB) | Manual `pcb_x/y`; auto in progress | R1-K16 rule engine + Freerouting |
| Layout (schematic) | `@tscircuit/autolayout` in progress | R1-R10 + K11-K16 shipped |
| Intent layer | None | `purpose` / `role` / `subsystem` / `criticality` / `driver` / `consumers` / `placement_hint` |
| Self-review loop | None | Phase 4c-text-4 (shipped) |
| KiCad round-trip | Footprints only | Full sch + pcb + pro |
| Manufacturing files | Gerber / BOM / P&P from Circuit JSON | Phase 5 fab package via kicad-cli |
| Simulation | WASM ngspice (browser) | ngspice subprocess |
| Autorouter | Hypergraph capacity-mesh (own MIT) | Freerouting (Java) |
| Web viewers | Polished, public | None |
| Agent integration | "Skill" pattern + `llms.txt` | MCP server + tool surface |
| Stars / maturity | 2,128, 2 yrs, MIT, ecosystem | Internal project |

The two stacks are **structurally complementary**:
tscircuit operates above KiCad (authoring DSL, web rendering,
manufacturing emit). kicad_mcp operates below (KiCad-format emit,
ERC/DRC, intent layer, self-review). Circuit JSON could sit at the
seam.

## What we can incorporate today (low risk)

1. **`kicad-mod-converter`** — TypeScript `.kicad_mod` ↔ JSON.
   Could speed up parts of the Phase 10b footprint pipeline if we
   shell out to it.
2. **`llms.txt` for kicad_mcp docs** — minimal cost, mirrors a
   pattern they've validated. Helps agent discoverability of our
   tool surface.
3. **Track `@tscircuit/autolayout`** — when it ships, it's a
   benchmark we can compare to our R1-K16 placer. If theirs is
   measurably better, port their algorithm; if ours is, document why.
4. **Watch their AI skill pattern.** `tscircuit/skill` (or wherever
   it lives) is the same surface area we're building toward. Worth
   reading even if we don't adopt.

## What's worth experimenting with (medium risk)

1. **Circuit JSON export adapter** from `extract_spec`.
   `kicad_mcp.circuit_json.from_spec(spec) -> dict` would buy us
   access to their viewers, 3D rendering, BOM/P&P emitters, SVG
   renderer, and autorouter benchmark — without giving up
   `.kicad_sch` as our authoring substrate. Estimated effort: ~one
   Python module, one weekend.
2. **Benchmark `tscircuit-autorouter` against Freerouting** on
   solar_charger. If it wins on density at our 115-part scale, it
   becomes a Phase 6c alternative. If not, document why and stay on
   Freerouting.
3. **Circuit JSON import adapter.** Inverse of (1):
   `kicad_mcp.circuit_json.to_spec(circuit_json) -> CircuitSpec`. The
   inputs are different shapes; the lossy bits are the intent layer
   (which Circuit JSON doesn't carry). Useful as the entry path if
   tscircuit users want to build with kicad_mcp's KiCad bridge.

## What we should NOT do

1. **Don't migrate authoring to JSX/TSX.** They have the same layout
   problem we have, MINUS our intent layer. Migrating forfeits
   Phase 4c-text-1 through 4c-text-4.
2. **Don't replace KiCad as the verification substrate.** They have
   no `.kicad_sch` / `.kicad_pcb` round-trip; ERC and DRC would have
   to be reimplemented. KiCad is the entire reason kicad_mcp exists
   (CLI, manufacturer trust, stable .pretty libraries).
3. **Don't fragment the agent surface.** Either kicad_mcp's MCP
   tools call into tscircuit emitters, or we build a unified
   surface. Don't ship two parallel agent surfaces with overlapping
   responsibilities.

## Partnership opportunities

This is the headline. tscircuit is missing exactly the bridge
kicad_mcp provides; kicad_mcp is missing exactly the ecosystem
tscircuit provides. Three concrete partnership shapes:

### A. tscircuit-as-frontend, kicad_mcp-as-backend

The pitch: tscircuit users author in JSX, get an "Export to KiCad"
button that runs through kicad_mcp's `build_project` and ships
real `.kicad_sch` + `.kicad_pcb` files plus the full Phase 5 fab
package. They get the KiCad bridge for free; we get distribution
to 2,128+ users.

- Concretely: kicad_mcp gains a `circuit_json_to_spec` adapter +
  publishes a small TypeScript wrapper or web service.
- The intent layer would still be authored in tscircuit-side via
  prop annotations (`purpose="..."`, `role="..."`, etc.) which
  kicad_mcp picks up during the conversion.
- Net new: KiCad-native ERC/DRC verification on every tscircuit
  build.

### B. Shared schematic-layout engine

Their `@tscircuit/autolayout` is "in progress." Our R1-K16 placer
is shipped and validated on solar_charger. There may be value in
co-designing a shared schematic layout spec that both stacks emit
into — could be a KiCad-side rule serialization or Circuit JSON
extension proposal.

- Concretely: contribute our R1-K16 algorithm as a TS port, OR
  agree on a layout-hints contract that both engines respect.

### C. Joint intent-layer proposal for Circuit JSON

The `purpose` / `role` / `subsystem` / `criticality` / `driver` /
`consumers` / `placement_hint` fields are ones any agent-driven
EDA tool will eventually need. We've shipped them; they haven't.
A proposal upstream to Circuit JSON to add an optional `intent`
field set would let both stacks share the same agent-readable
metadata.

- Concretely: propose a Circuit JSON extension PR with the field
  additions, the same enum values we shipped (4c-text-1 + 4c-text-2),
  and the soft-cap rules (Decision #1).
- Risk: tscircuit may decline and prefer to keep Circuit JSON
  intent-free; that's OK — we keep our spec layer as our own.

## Suggested next concrete actions

1. **(2 hr)** Read the rest of the tscircuit org top-to-bottom —
   `@tscircuit/core`, `@tscircuit/eval`, `@tscircuit/skill`. Identify
   surprises this doc missed.
2. **(half-day)** Prototype `kicad_mcp.circuit_json.from_spec` against
   a tiny test fixture; render the result in their web viewer. Proof
   of life for the export adapter.
3. **(half-day)** Run `tscircuit-autorouter` on solar_charger's
   exported DSN; compare to Freerouting baseline. Document numbers.
4. **(1 hr)** Reach out to @seveibar (main author, active on Twitter
   and Discord) with a low-cost hypothesis: *"You don't have a
   `.kicad_sch` round-trip; we do. Want to talk?"* Discord is the
   stated primary channel.
5. **(2 hr)** Add an `llms.txt` to kicad_mcp docs as a tactical move —
   improves agent discoverability regardless of partnership outcome.

## Open questions

- Does tscircuit see KiCad as a target export, an import source,
  both, or neither? The `kicad-mod-converter` exists, but no
  `kicad-sch-converter` is published. Is that a "haven't gotten to
  it" or a "won't"?
- Is their `@tscircuit/autolayout` headed toward a rule-engine
  shape (R1-K16 style) or a constraint-solver shape, or something
  else? Affects whether B above is feasible.
- What's the hypergraph capacity-mesh autorouter's actual
  benchmark vs Freerouting on a 100+ part design? Their docs imply
  they expect it to win; we should verify before pivoting.
- Their "skill" — what's the actual scaffold they ship for agents?
  Is it a markdown doc, an MCP server, a CLI flag set?

## Appendix — sources

- [tscircuit homepage](https://tscircuit.com/)
- [tscircuit/tscircuit (main repo, 2,128 ★)](https://github.com/tscircuit/tscircuit)
- [tscircuit/circuit-json (interchange schema)](https://github.com/tscircuit/circuit-json)
- [tscircuit/tscircuit-autorouter (MIT autorouter)](https://github.com/tscircuit/tscircuit-autorouter)
- [tscircuit/autorouting (algorithms + dataset)](https://github.com/tscircuit/autorouting)
- [tscircuit/kicad-mod-converter](https://github.com/tscircuit/kicad-mod-converter)
- [tscircuit/autolayout](https://github.com/tscircuit/autolayout)
- [tscircuit/footprinter](https://github.com/tscircuit/footprinter)
- [Autorouting API docs](https://docs.tscircuit.com/web-apis/autorouting-api)
- [`<board />` element docs](https://docs.tscircuit.com/elements/board)
- [docs.tscircuit.com llms.txt](https://docs.tscircuit.com/llms.txt)
- [@seveibar (main author)](https://x.com/seveibar)
- [tscircuit Discord](https://tscircuit.com/join)
