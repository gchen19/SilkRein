# Phase 4c — Schematic intent expression

Drafted 2026-04-24. Replaces the priority ordering in
`phase_4b_render_quality.md` — that doc still contains useful detail on
specific cosmetic problems (pin-side stubs, ref/value text overlap, label
fan-out), but its sequencing optimizes for "small visual wins on a flat
sheet" when the structural fix is hierarchy + intent. Those cosmetic
slices fold into 4c-2 below.

## Premise

A schematic is a document. The reader is a human looking for **what each
part does** and **how the subsystems connect**. Optimizing pin stub
direction on a flat 68-part blob doesn't help that reader; it's
typesetting on a manuscript that's missing chapter breaks.

The fix is to give the spec the vocabulary to declare intent — both the
**role** of each part within its block (power_in / decoupling / MCU /
sensor / connector / test_pad / etc.) and the **subsystem** it belongs to
(power_mgmt / charger / mcu / sensors / etc.). The emitter then enforces a
**convention grammar** at three scales:

- **Within a sheet**: role-driven placement (VIN top, GND bottom,
  decoupling caps adjacent to their consumer's power pin, connectors on
  outer edges, ICs central, test pads beside the signal they tap).
- **Within a sheet, between subsystems**: drawn boundary boxes plus
  block titles around each subsystem cluster. Multiple small subsystems
  can co-habit a sheet without losing legibility — the box + title is
  the chapter break; a new sheet is only required when a subsystem is
  big enough to crowd its neighbors.
- **Across sheets**: subsystem-driven sheet partitioning + root-sheet
  layout grammar (power top-left, MCU center, peripherals around, I/O
  connectors edge, cross-block nets via hierarchical labels).

For specs without role/subsystem annotations, infer both via graph
clustering on the net topology (Louvain or connected-components with
power-rail removal). Inference is the fallback, not the primary path —
because intent is information the author has and the inferrer doesn't.

## `.kicad_sch` primitive inventory

Format `20250114`. Every primitive available to the emitter, grouped by
the hierarchy scope at which it acts. The rules engine in the next
section turns each entry into one or more emission rules.

### Pin-local

- **`(no_connect (at x y) (uuid …))`** — explicit "this pin is
  intentionally unwired." Suppresses ERC `pin_not_driven` /
  `unconnected_pin` warnings on that pin. Currently 4b-1 emits
  `isolated_pin_label` warnings as "expected"; replacing them with
  `(no_connect)` makes intent visible.
- **`(pin "N" (uuid …))`** inside a `(symbol …)` block — required for
  every pin. UUID is referenced by other primitives that target a pin.

### Sheet-local connectivity

- **`(wire (pts (xy x1 y1) (xy x2 y2)) (stroke …) (uuid …))`** — straight
  wire segment.
- **`(label "name" (at x y rot) (effects …) (uuid …))`** — local net
  label, sheet-scoped only. Same name on the same sheet → same net.
- **`(junction (at x y) (diameter d) (color …) (uuid …))`** — explicit
  T-junction dot. Required at every 3+ wire meet; KiCad won't auto-bond
  three converging wires without one.
- **`(bus (pts …) (stroke …) (uuid …))`** — bus wire grouping multiple
  signals. Carries no net directly; members are tapped via `bus_entry`.
- **`(bus_entry (at x y) (size dx dy) (stroke …) (uuid …))`** — short
  diagonal stub from a bus to an individual signal wire.

### Cross-sheet connectivity (port-style)

- **`(hierarchical_label "name" (shape input|output|bidirectional|tri_state|passive) (at x y rot) (effects …) (uuid …))`** —
  on a sub-sheet, declares a port that connects up to the parent.
  **Shape is rendered as a directional arrow** — the most under-used
  intent-expression mechanism in `.kicad_sch`. `output`/`input` arrows
  show flow direction at a glance.
- **`(sheet (at x y) (size w h) (stroke …) (fill …) (uuid …) (property "Sheetname" "…") (property "Sheetfile" "…") (pin "name" input|output|bidirectional|tri_state|passive (at x y rot) (effects …) (uuid …)) …)`** —
  on the parent sheet, a sub-sheet reference block. Each `(pin …)` mirrors
  one of the child's `hierarchical_label`s with the inverse arrow shape
  (output on child = input on parent, etc.).

### Cross-sheet connectivity (global)

- **`(global_label "name" (shape …) (at x y rot) (effects …) (property "Intersheetrefs" "…") (uuid …))`** —
  net visible across every sheet in the project. Same name → same net,
  no port wiring needed. Carries an arrow shape like `hierarchical_label`.
  KiCad auto-populates an "Intersheetrefs" property listing every sheet
  the same name appears on (the small "p.2" / "p.3" annotations next to
  global labels).
- **Power symbols** (`(symbol (lib_id "power:+5V") …)`, etc.) — themselves
  global. The pin name is the net name; placing one snaps a wire endpoint
  onto a project-wide rail.

### Multi-instance

- **`(sheet_instances (path "/uuid" (page "N")))`** — sheet path table.
  Lets one `.kicad_sch` be referenced multiple times in the project tree
  (e.g. four channels of an ADC frontend); each instance gets its own
  page number.
- **`(symbol_instances (path "/uuid/uuid" (reference "U1") (unit 1)))`** —
  per-instance symbol designators. Same symbol on different instances
  gets different references (`CH1.U1`, `CH2.U1`).

### Symbol-level metadata

- **`(property "Reference" "U1" (at x y rot) (effects …))`** — designator;
  set by the annotation pass, position is layout-driven.
- **`(property "Value" "STM32F4" …)`** — value field; visible by default.
- **`(property "Footprint" "Package_QFP:LQFP-100…" …)`** — footprint
  association.
- **`(property "Datasheet" "url" …)`** — datasheet URL; clickable.
- **`(property "<anything>" "<value>" …)`** — **arbitrary custom
  properties.** Carried into the BOM, searchable in Symbol Fields Editor,
  visible to PCB. The natural home for `Subsystem` / `Role` / criticality
  / replacement notes — anything the spec knows that downstream tools
  would benefit from.
- **`(unit N)`** inside `(symbol …)` — for multi-unit symbols (op-amps
  with separate A/B instances, dual-channel logic gates), declares which
  unit this instance is.

### Document layer (non-electrical)

| Primitive | Purpose |
|---|---|
| `(rectangle (start x y) (end x y) (stroke …) (fill …))` | subsystem boundary boxes; sub-block boxes |
| `(text "…" (at x y rot) (effects …))` | inline annotations |
| `(text_box "…" (at x y rot) (size w h) (stroke …) (fill …) (effects …))` | block titles, sheet metadata, warning callouts |
| `(polyline (pts (xy …) (xy …)) (stroke …) (fill …))` | flow arrows, group separators |
| `(arc …)`, `(circle …)`, `(bezier …)` | curved decorations (rare in practice) |
| `(image (at x y) (scale s) (data <base64>))` | embedded raster — logos, waveform thumbnails. Out-of-scope for v1 |

ERC and netlist ignore everything in this layer. PCB Editor and
kicad-cli SVG/PDF exports render it.

### Project layer (top-level `.kicad_sch` or `.kicad_pro`)

- **`(title_block (title "…") (date "…") (rev "…") (company "…") (comment N "…") )`** —
  corner title block. Standard engineering-drawing convention; supports
  4 free comment slots beyond title/date/rev/company.
- **`(paper "A4|A3|A2|A1|A0|USLetter|USLegal|USLedger") | (paper "User" w h)`** —
  page size.
- **`(text_variables …)`** in `.kicad_pro` — `${VAR}` substitution for
  title-block fields and labels. Lets one variable propagate across all
  sheets.
- **`(netclass_flag "name" (length L) (shape …) (at x y rot) (uuid …))`** —
  attaches a netclass tag to a wire. Drives PCB-side routing rules
  (track width, clearance, via size) for that net. The schematic-level
  hook into PCB constraints.

## Rules engine

Each primitive maps to one or more **emission rules**. A rule is a
named, deterministic transformation: trigger condition → primitive(s)
emitted → intent expressed. The rules are independent and composable —
the emitter applies each in turn during the `build_sch` pass. Every rule
is opt-out via spec hint or `subsystem_styles`/`layout_options` flag.

Rules numbered R1..R20 below. Each implementation slice (4c-1..4c-N)
declares which rules it lands.

| # | Trigger | Emits | Intent |
|---|---|---|---|
| **R1** | subsystem has ≥2 parts on a sheet | `(rectangle …)` framing the parts' bbox + 1.27 mm margin | "these parts belong together" |
| **R2** | R1 fired | `(text_box "<title>" …)` above the rectangle, 2 mm bold | name the block |
| **R3** | spec has `Annotation` entry | `(text …)` or `(text_box …)` (warning/callout style) at `near_part` / `near_net` / `at_mm` | author-supplied callouts |
| **R4** | part has `nc: True` on a pin (in `PartSpec.unconnected_pins`) | `(no_connect (at <pin_x> <pin_y>) …)` | replace `isolated_pin_label` warnings with explicit intent |
| **R5** | a wire vertex is shared by ≥3 wires | `(junction …)` at the meet | T-junctions visually unambiguous; ERC happy |
| **R6** | ≥3 nets share a common prefix (`DATA[0..7]`, `A[0..15]`) on the same sheet | `(bus …)` trunk + `(bus_entry …)` per member | replace per-pin label fan-out with a single bus |
| **R7** | every part with `role` and/or `subsystem` set | `(property "Role" "<role>")` and `(property "Subsystem" "<name>")` on the symbol | persist intent into BOM and PCB; downstream tools can read without round-tripping the spec |
| **R8** | net spans exactly 2 subsystems (= 2 sheets) | `(hierarchical_label …)` on each sheet + matching `(pin …)` on the root's `(sheet …)` block; **shape encoded by direction** (driver = output, consumer = input) | port-style cross-sheet |
| **R9** | net spans ≥3 subsystems OR is in a curated "always global" set (power rails, system reset, system clock) | `(global_label …)` on every participating sheet | project-wide signal |
| **R10** | project has a `metadata` block in spec | `(title_block …)` populated with title/date/rev/company/comments | corner title block |
| **R11** | part has `dnp: True` | `(text_box "DNP" (stroke (color 200 0 0 255)))` adjacent to the part + the existing `(dnp yes)` symbol property | DNP visible in print, not just in CAD |
| **R12** | wire endpoint sits on a power rail with a non-default netclass (`HIGH_CURRENT`, `DIFF_PAIR_LANE0`, etc.) | `(netclass_flag "<class>" …)` at the endpoint | wires schematic-level rail to PCB-level routing rule |
| **R13** | sheet repeats N≥2 times (spec `replicate: N` on a subsystem) | one `.kicad_sch` + `(sheet_instances …)` for each page + `(symbol_instances …)` for the per-page references | replicated channels (multi-channel ADC, multi-port USB hub) |
| **R14** | symbol is multi-unit (op-amps, multi-gate logic) and the spec uses individual units across different parts of the design | `(unit N)` inside each `(symbol …)` instance + correct `(symbol_instances …)` paths | dual op-amps (LM358) on different sheets correctly route to the same physical IC |
| **R15** | part has a `notes` field in the spec | `(text_box "<notes>" …)` placed near the part, italic | inline rationale next to interesting parts |
| **R16** | spec has `properties: {key: value}` on a part | `(property "<key>" "<value>" …)` on the symbol | user-defined custom properties propagate to BOM |
| **R17** | sub-sheet placed on root | `(sheet …)` block sized + positioned by R8/R9-driven port density and the root-sheet 2D grammar | root-level layout |
| **R18** | annotation in spec is `style="warning"` | red stroke + red bold italic text | high-priority callouts visually distinct |
| **R19** | label is sheet-local (net stays within one sheet) | `(label …)` only — never `global_label` or `hierarchical_label` | precision: don't pollute the global namespace with sheet-local signals |
| **R20** | every emitted symbol | one `(pin "N" (uuid …))` per pin inside the symbol body | required for cross-references in `symbol_instances` and `no_connect` |
| **R21** | part has `purpose: "..."` and/or net has `purpose: "..."` set | for parts: `(property "Purpose" "<text>")` on the symbol (rides on R7's plumbing — surfaces in BOM and Symbol Fields Editor). For nets: `(text "Purpose: <net_name>: <text>" …)` free-floating annotation anchored at the first label endpoint on the net's home sheet. Phase 4c-text-1 Decision #4: net-purpose `(text …)` defaults to `(hide yes)`; opt in to visible legend via `NetSpec.show_purpose=True`. | **agent-readable rationale** — what each part/net does and why. Round-trips on extract: parts via the property; nets via prefix match on the text body. Multi-line strings preserved verbatim. The agent reads via `describe_part(spec, ref)` / `describe_net(spec, name)` for full relational context (peers, sheet, role+subsystem of every node on a net). |
| **R22** | part has `placement_hint: "..."` and/or `purpose: "..."` containing a recognized cue (`near X`, `within N mm of X [pad P]`, `top edge`, `bottom edge`, `avoid right side`, `avoid left side`, `adjacent to X [pad P]`) | `(property "MCP_PlacementHint" "<text>")` on the symbol (hidden via `(hide yes)`; stripped from BOM via the `MCP_*` prefix per Decision #5 — post-processor shipped in 4c-text-2 as `cli._strip_mcp_columns`). The placer's `_parse_placement_hint` extracts cues into `PlacementConstraint`s: soft cues (`near`, `within` without pad) become extra attractive edges in the FR pass; hard cues (`top/bottom_edge`, `avoid_*`, `adjacent_to`, `within ... pad`) clamp positions in a post-K11/K13/K15 pass. Decision #6 parser-on-both: cues are extracted from BOTH `placement_hint` (full weight) and `purpose` (half weight). | **structured natural-language placement constraint** — agents express *where* a part should land in the same prose channel they already use for *what* it does. Closes the agentic loop's first text-driven cue. Hard constraints win over role-driven placement and the K-series staged passes (explicit author intent overrides heuristics). Soft cues add to the weighted force-directed sum and resolve naturally. |
| **R23** | part has `criticality: "high" \| "medium" \| "low"` set | `(property "MCP_Criticality" "<value>")` on the symbol (hidden, BOM-stripped). Placer wiring: `"high"` injects `at_mm` into `pinned_positions` (exact-coord authority — wins over R22 hard cues); `"medium"` multiplies attractive-edge weights involving the part by 1.5× in the FR loop; `"low"` is a placer no-op (metadata only). | **placement priority** — agents flag parts whose position is non-negotiable (clock crystals, switching reg power inductors, sensitive analog frontends). Conflict-priority order (highest first): caller-pinned via lock or `honor_spec_positions` → `criticality="high"` → R22 `placement_hint` hard cue → role seed → FR convergence. |
| **R24** | net has `length_class: "short" \| "matched" \| "long_ok"` set | `(text "LengthClass: <net_name>: <value>" …)` visible annotation on the first label endpoint (no `MCP_` prefix — manufacturer-relevant) **AND** `(netclass_flag "<value>" …)` primitive at the same position. Closes R12's deferred status — `netclass_flag` is the schematic-level hook into PCB autoroute constraints. | **routing intent** — clock signals get `"short"` for priority routing, diff pairs / parallel buses get `"matched"`, low-bandwidth signals get `"long_ok"` to release routing pressure. Visible because routing intent is reviewable by humans / contract manufacturers. |
| **R25** | net has `driver: "<ref>/<pad>"` and/or `consumers: ["<ref>/<pad>", ...]` set | `(text "Driver: <net_name>: <ref>/<pad>" …)` and `(text "Consumers: <net_name>: <ref>/<pad>,..." …)` hidden annotations on the first label endpoint (no `MCP_` prefix; hidden because rendering on every net of a busy schematic is noise). Plus the **R8 driver-aware shape upgrade**: when an explicit driver is set on a cross-sheet net, the `hierarchical_label` / `global_label` shape is forced to `output` on the driver's home sheet and `input` on every other participating sheet. Overrides the `bidirectional` default from 4c-3b; warns when explicit `direction` conflicts with what the driver implies. | **electrical role declaration** — closes R8's deferred direction-inference work. `parse_spec` validates that each `<ref>/<pad>` exists in the net's nodes (typos surface as `ValueError`, not silent confusion downstream). Self-review (4c-text-4) will compare documented consumers against actual nodes and flag mismatches. |

The rules carry **conflict-resolution priority**: R8/R9 run before R19
(otherwise every cross-sheet net would emit a redundant local label),
R6 runs after R5 (junctions identified first, then bus consolidation),
R3/R15 (annotations) run last so they don't push other primitives off
the grid.

This list is the canonical reference. New rules added here get a new R#;
the implementation slices below reference rules by number.

## Spec shape changes

`PartSpec` gains two optional fields. Existing specs are unaffected:

```python
class PartSpec(BaseModel):
    # ... existing fields ...
    role: Optional[Literal[
        "power_in",          # external input rail (USB VBUS, DC jack)
        "power_mgmt",         # regulator, charger IC, supervisor
        "decoupling",         # caps glued to a power pin (auto-attaches)
        "filter",             # RC/LC filter passives
        "mcu",                # processor / FPGA / large digital
        "sensor",             # ADC-attached or I²C/SPI peripheral
        "connector",          # USB, headers, DC jack, screw terminals
        "test_pad",           # TP_*, scope hooks
        "indicator",          # LEDs, buzzers
        "protection",         # TVS, fuse, ESD diode
        "passive",            # generic R/C/L without a more specific role
        "digital", "analog",  # explicit catch-alls
    ]] = None
    subsystem: Optional[str] = None  # author-owned sheet name
```

`subsystem` and the existing 4b-3 `sheet` field are unified —
`subsystem` is the new spelling; `sheet` becomes its alias for one
release. Subsystem name no longer maps 1:1 to `.kicad_sch` filename:
small subsystems can co-habit one sheet (separated by drawn boundary
boxes), and the partitioner (4c-3) decides assignment from a packing
threshold — see "Sheet partitioning rules" below.

The project spec gains two more optional fields for document-layer
control:

```python
class Annotation(BaseModel):
    """Free-form text callout for the reader. Not electrical."""
    text: str
    near_net: Optional[str] = None        # auto-position next to a net's wire
    near_part: Optional[str] = None       # auto-position next to a part
    at_mm: Optional[tuple[float, float]] = None  # explicit coordinate override
    style: Literal["note", "warning", "callout"] = "note"
    sheet: Optional[str] = None           # restrict to a specific subsystem's sheet


class SubsystemStyle(BaseModel):
    """Per-subsystem boundary-box style. All fields optional."""
    title: Optional[str] = None           # display title (defaults to subsystem name)
    stroke_color: Optional[tuple[int, int, int, int]] = None  # RGBA 0..255
    stroke_dash: Literal["solid", "dash", "dot"] = "solid"
    fill_color: Optional[tuple[int, int, int, int]] = None    # rare; mostly None
    show_box: bool = True                 # opt out for a subsystem that fills its sheet
    show_title: bool = True


class ProjectSpec(BaseModel):
    # ... existing fields ...
    annotations: list[Annotation] = []
    subsystem_styles: dict[str, SubsystemStyle] = {}  # subsystem name → style
```

Style defaults: thin grey stroke (`120,120,120,180`), no fill, 2 mm bold
title above the box. `style="warning"` annotations get a red border + red
italic text; `style="callout"` gets a black border + bold text.

## Convention grammar

### Within a sheet

The grammar runs as a placement pass after force-directed initial
positions, so role-tagged parts override the placer:

| Role | Placement rule |
|---|---|
| `power_in` (power symbol) | top edge of sheet, left-aligned per-rail |
| `ground` (auto-detected) | bottom edge, distributed |
| `power_mgmt` IC | upper third, between input and consumer rails |
| `decoupling` cap | within 2.54 mm of its consumer IC's power pin (read net membership) |
| `mcu` | sheet center; everything else is laid out around it |
| `sensor` | clustered around their bus (I²C SDA/SCL, SPI MISO/MOSI) on the right or below the MCU |
| `connector` | sheet edges — left for inputs (USB), right for outputs (header), bottom for power-out |
| `test_pad` | adjacent to the signal it taps (read net membership), small footprint, no central footprint |
| `protection` | inline between connector and consumer |
| `indicator` | bottom-right (status leds), or adjacent to its driver pin |

The placer keeps its force-directed pass for un-roled parts and for
intra-role positioning. Pin-side stub routing (the old 4b-5 work) lands
inside this pass — once a part has a role-derived position, the within-pin
stubs can use the symbol's pin-side metadata to face outward.

### Subsystem boundary boxes (within-sheet, between subsystems)

After role-driven placement settles, the emitter walks each subsystem's
parts on a sheet, computes their bounding box, and draws:

- A `(rectangle …)` framing the bbox plus a small margin
  (1× minor-grid + 1.27 mm).
- A `(text_box "<title>" …)` header positioned just above the rectangle,
  text size 2 mm bold by default. Title comes from
  `subsystem_styles[name].title` if set, else the subsystem name itself.
- Any inline `Annotation` entries that target this subsystem (via
  `near_part`, `near_net`, or explicit `at_mm`).

Boundary boxes are the unit of in-sheet chapter division. The decision
"does this subsystem need its own sheet?" (4c-3, below) checks bbox
density first — small subsystems share a sheet with siblings, separated
only by their boxes; large subsystems get their own sheet.

### Across sheets (root sheet layout)

For an N-sheet project, the root sheet's `(sheet …)` blocks follow a
2D grammar:

```
[power_mgmt] [mcu]      [interface_connectors]
[charger]    [sensors]  [test/debug]
[battery]    [indicators]
```

Specifically:

- **Power-source subsystems** (anything containing `power_in` parts) →
  top-left.
- **Compute subsystems** (anything containing `mcu` parts) → top-center.
- **Peripheral subsystems** (sensors, displays, comms) → middle row,
  ordered by net-density to the MCU.
- **External-interface subsystems** (top-level connectors, USB) →
  right edge.
- **Test/debug** → bottom-right.

Each sheet's `(sheet …)` block has hierarchical pins for every net that
crosses sheet boundaries; the root layout draws those connections as
short wires between adjacent sheet boxes when their bbox edges align,
falling back to labels when they don't.

## Implementation slices

### 4c-1 — Spec vocabulary + within-sheet grammar + boundary boxes (small)

**Implements rules:** R1, R2, R3, R7, R10, R15, R16, R18.

- Add `role` + `subsystem` fields to `PartSpec` (alias `sheet`).
- Add `Annotation` and `SubsystemStyle` models; add `annotations` and
  `subsystem_styles` to `ProjectSpec`.
- Add `metadata: ProjectMetadata` and `properties: dict[str, str]` on
  `PartSpec` for R10 (title block) and R16 (custom properties).
- Within-sheet placement pass that overrides force-directed positions
  for role-tagged parts using the role table.
- **Boundary-box emission pass** after placement (R1, R2): for each
  subsystem with ≥2 parts on a sheet, emit a `(rectangle …)` framing
  the bbox + a `(text_box "<title>" …)` header, styled per
  `subsystem_styles`.
- **Annotation pass** (R3, R15, R18): for each `Annotation` in the spec
  and for each part with a `notes` field, emit a `(text …)` or
  `(text_box …)` with style-driven stroke.
- **Property persistence** (R7, R16): emit `(property "Role" …)` and
  `(property "Subsystem" …)` on each tagged symbol; emit one property
  per `properties[k]` entry.
- **Title block** (R10): emit `(title_block …)` from `ProjectMetadata`.
- New canary `role_grammar_minimal`: a 12-part RC + LDO + MCU spec with
  full role/subsystem/annotation coverage. Render shows the grammar
  *and* the boundary boxes + a couple of inline annotations.
- Existing canaries (voltage_divider, rc_filter, parallel_3,
  two_stage_lpf) un-annotated → byte-identical PNGs (regression watchdog).

**Exit criteria:**
- For `role_grammar_minimal`, eyeball confirms VIN at top, GND at
  bottom, MCU central, decoupling cap visually adjacent to MCU's VDD
  pin, each subsystem has a labeled boundary rectangle, and the title
  block populates with project metadata.
- An `Annotation` placed `near_part="U1"` renders as text within ~5 mm
  of U1's body bbox.
- A `style="warning"` annotation renders with a red stroke.
- The MCU symbol has `Role` and `Subsystem` custom properties readable
  via `kicad-cli sch export bom`.
- 4 existing canaries unchanged.
- Tests: spec validation accepts role/subsystem/annotations; emitter
  places per-role parts at expected coordinates ±2.54 mm; un-annotated
  parts fall back to existing placer; boundary-box and property
  emission produce the expected S-expressions.

### 4c-2 — Pin-side stub routing + IC rotation + junctions + no_connect (medium)

**Implements rules:** R4, R5. Plus the cosmetic stub work that was the
content of the old 4b-5.

Pin-side stub work runs *after* role-driven placement so stubs face
outward from their final positions, not from arbitrary placer positions:

- Parse pin sides from each lib_symbol.
- Stub direction matches pin side.
- IC rotation heuristic for >6-pin non-square parts.
- Ref/Value anchor moves above body for multi-pin ICs.

Plus rules:

- **R4 — `(no_connect)` emission**: for every pin listed in
  `PartSpec.unconnected_pins`, emit `(no_connect (at <pin_x> <pin_y>) …)`.
  Replaces the `isolated_pin_label` warnings 4b-1 currently treats as
  "expected" — explicit intent beats warning suppression.
- **R5 — junction emission**: walk the wire graph; at every grid point
  where ≥3 wires meet, emit `(junction …)`. Currently the emitter relies
  on KiCad's auto-junction inference, which is fine for most cases but
  fails on dense fan-out points where wires happen to overlap rather
  than visibly converge.

**Exit criteria:**
- Label stubs don't cross neighbor symbol bodies on
  `role_grammar_minimal` or solar_charger's `charger_and_usb_pd`.
- Ref/Value text outside every body bbox.
- A canary with three wires meeting at one point shows an explicit
  junction dot in the rendered PNG.
- A pin with `unconnected_pins: ["NC"]` in the spec produces a
  `(no_connect)` symbol on the pin and zero `isolated_pin_label`
  warnings from ERC.
- Canaries unchanged for connectivity that doesn't trigger R4 / R5.

### 4c-3 — Sheet partitioning + root-sheet layout + cross-sheet labels (medium-large)

**Implements rules:** R8, R9, R11, R17, R19.

Subsumes "4b-3 hierarchical synthesis" from the old render-quality doc
(distinct from the shipped 4b-3 scaffold). The partitioner is **packing-
threshold driven**, not "one subsystem per sheet": small subsystems
co-habit a sheet, separated by 4c-1 boundary boxes.

**Sheet partitioning rules:**

For a project's set of subsystems, decide sheet assignment as follows:

1. Compute each subsystem's expected bbox (from its parts' role-driven
   layout in 4c-1).
2. Compute a target sheet area (default A3 landscape minus margins).
3. Greedy pack subsystems onto sheets:
   - A subsystem larger than 60 % of a sheet's area gets its own sheet.
   - Subsystems below that threshold pack onto a shared sheet, using
     2D bin-packing on their bboxes; respect the within-sheet 2D grammar
     when placing them on the shared sheet (power top-left, MCU center,
     etc.).
   - If a project has only one subsystem, emit a flat single-sheet —
     the boundary box is optional in this case.
4. The author can override packing via a `force_own_sheet: bool` flag
   per subsystem (default `False`).

Then, per rule:

- **R17 — root-sheet layout**: emit one `(sheet …)` block per resolved
  sheet, sized + positioned per the 2D grammar above (power top-left,
  MCU center, peripherals around, connectors right edge, test/debug
  bottom-right).
- **R8 — port-style cross-sheet labels**: for any net with endpoints
  on exactly 2 resolved sheets, emit `(hierarchical_label …)` on each
  participating sheet + matching `(pin …)` on the root's `(sheet …)`
  block. **Direction-aware**: the driving end gets `output` shape, the
  receiving end gets `input`; bidirectional nets get `bidirectional`.
  Driver detection rule: power_in/power_out role → power direction;
  digital signal → defer to the spec's optional `direction` hint or
  fall back to `bidirectional`.
- **R9 — global labels**: nets that span ≥3 resolved sheets, or any
  net listed in the spec's `global_nets` set, become `(global_label …)`
  on every participating sheet — no port wiring on the root, just
  same-name connectivity. Use sparingly: power rails (already global
  via power symbols), system reset, system clock.
- **R19 — local label precision**: nets fully contained on one sheet
  emit `(label …)` only — never `global_label` or `hierarchical_label`.
  Prevents the global namespace from filling with internal signals.
- **R11 — DNP visibility**: parts with `dnp: True` get a `(text_box "DNP" …)`
  with red stroke adjacent to them, on every sheet they appear on.
- Build on the 4b-3 format scaffold (sheets array in `.kicad_pro`, root
  `(sheet …)` plumbing) and 4b-8's `honor_spec_positions=True`
  deterministic-layout path.

**Exit criteria:**
- A 3-subsystem hand-built spec where one subsystem is large
  (`mcu` + 30 parts) and two are small (`power_mgmt` + `sensors`,
  ~6 parts each) emits exactly 2 sheets: `mcu` alone, and a shared
  `power_and_sensors` sheet with both small subsystems boxed and
  labeled. ERC-clean across both.
- Forcing `force_own_sheet: True` on `sensors` re-emits as 3 sheets.
- Root sheet has `power_*` left, `mcu` center per the grammar.
- Hierarchical labels connect cross-sheet nets — verifiable via
  `kicad-cli sch erc` on the root.
- A spec-tagged signal driver (`role: "mcu"` driving a sensor `enable`
  pin) renders with `output` arrow on the MCU sheet and `input` arrow
  on the sensor sheet.
- A `dnp: True` part has a red `DNP` callout next to it in the render.

### 4c-3.5 — Bus + bus_entry emission (medium)

**Implements rules:** R6, R20.

Once 4c-3 has subsystem-aware layout, ≥3 same-prefix signals
(`DATA[0..7]`, `ADDR[0..15]`, `LED[1..8]`) within one subsystem can
collapse from per-pin label fan-out into a single bus trunk + entries.

- Detect candidate signal groups by prefix + numeric suffix in net
  names.
- Emit `(bus …)` along the obstacle-free axis of the subsystem, with
  one `(bus_entry …)` per member at the tap point.
- Members keep their original `(label …)` between the bus_entry and
  the part pin — readability over compactness.
- **R20** lands here as a side-effect: every emitted symbol carries
  per-pin UUIDs (`(pin "1" (uuid …))`). Not strictly needed for bus
  emission, but bus + symbol_instances rules in 4c-4.5 both depend on
  resolvable pin UUIDs, so plumb it now.
- Skip groups with <3 members (label fan-out is fine for 2) or >12
  members (a bus that wide spans a sheet and creates more clutter
  than it removes — fall back to labels).

**Exit criteria:**
- A canary with an 8-bit data bus (8 nets named `DATA0`..`DATA7`,
  endpoints on MCU + memory IC) renders as one bus + 8 entries +
  per-net labels, not 16 parallel label stubs.
- ERC-clean (KiCad understands bus_entry → label → wire conversion).

### 4c-4 — Auto-inference fallback (medium)

**Implements rules:** R-inferred subset of R7, R8, R9 (the cross-sheet
labelling rules apply equally to inferred subsystems).

For specs without role/subsystem:

- **Subsystem inference**: Louvain modularity on the non-power net
  graph. Each community becomes a candidate subsystem; if the modularity
  score is below a threshold, fall back to a single sheet (the
  pre-4c behavior).
- **Role inference**: rules-based, deliberately conservative.
  - `Device:R/C/L` with exactly one endpoint on a `power_in` net and the
    other on GND → `decoupling`.
  - `Device:R/C/L` with both endpoints on signal nets → `passive`.
  - `Connector:*` lib_id → `connector`.
  - Anything matching a curated MCU lib_id list → `mcu`.
  - Anything matching a curated regulator/charger list → `power_mgmt`.
  - Everything else → no role (placer fallback).

Inference output is **shown to the agent before commit**: the synthesized
spec is dumped as JSON, the agent or human can confirm/edit before
`build_project` re-runs with explicit annotations. This is the
"escape hatch" mentioned in old 4b-7 — but as the *only* path for
un-annotated specs, not as override-only.

**Exit criteria:**
- Run `extract_spec` on solar_charger → resulting spec has
  inference-populated subsystem boundaries that approximate the
  human-authored 4 sheets (≥2 of 4 boundaries match).
- Inferred roles cover ≥80% of parts on solar_charger.
- Eyeball-renderable as multi-sheet without any human edits to the
  spec (acceptance bar: not "as good as the human" but "obviously
  better than a flat blob").

### 4c-4.5 — Multi-instance + multi-unit handling (medium, lower priority)

**Implements rules:** R13, R14.

Two related concerns the existing emitter punts on:

- **R13 — replicated channels (`sheet_instances`):** when the spec has
  `replicate: N` on a subsystem (4-channel ADC frontend, multi-port
  USB hub), emit one `.kicad_sch` referenced N times via
  `(sheet_instances …)`. Each page gets its own `(symbol_instances …)`
  block so per-channel references (`CH1.U1`, `CH2.U1`, …) don't
  collide. Currently we'd duplicate the file N times — wasteful and
  drifts on edit.
- **R14 — multi-unit symbols (`(unit N)`):** for symbols like LM358
  (dual op-amp), `74HC00` (quad NAND), where one physical IC contains
  multiple independent functional units, the spec's `unit` field per
  part picks which unit. The emitter writes `(unit N)` inside the
  `(symbol …)` block and the right `(symbol_instances …)` path so all
  instances of the same physical IC route to the same package on PCB.

**Exit criteria:**
- A `replicate: 4` channel-frontend canary emits one `.kicad_sch` and
  4 `(sheet_instances …)` entries; references resolve to
  `CH1.U1` / `CH2.U1` / etc.
- An LM358 spec where `U1A` and `U1B` are placed on different sheets
  resolves to one IC on the PCB (verified via netlist export).
- ERC-clean across replicated pages.

## Relationship to shipped work

| Shipped slice | What it gave 4c |
|---|---|
| 4b-3 (format scaffold) | sheets array, root `(sheet …)` blocks, hierarchical_label emission — all the format mechanics 4c-3 needs |
| 4b-4 (lock file) | edit-preservation contract; 4c-1 placement still respects it |
| 4b-8 (round-trip + honor_spec_positions) | deterministic re-emit; 4c-3 uses it to make root-sheet layout reproducible |

What 4c does **not** rely on: any in-flight 4b-5/6/7 work. Those numbers
are retired in favor of 4c-1/2/3/4.

## Companion strategy docs

The rule engine in this doc handles *what gets emitted* — primitives,
labels, properties, sheet structure. Two adjacent concerns get their
own strategy docs because they're qualitatively different:

- **`design/phase_4c_text_strategy.md`** — the closed-loop text-driven
  layer. R21 / R22 / R23 / R24 / R25 fields plus the agent self-review
  loop. Lives separately because it's a probabilistic feedback
  mechanism (embedding inference, parser-on-purpose) that wouldn't
  fit "trigger → emit → intent" cleanly.
- **`design/phase_4c_keepout_strategy.md`** — placement-quality keepout
  passes. The K-series passes (K11/K13/K14/K15) shipped in 4c-1c
  handle the easy cases; K22/K23/K24/K25/K26 in
  `phase_4c_known_issues.md` track the gaps that 4c-text-3's
  solar_charger round-trip surfaced (body-into-body overlap, intra-
  subsystem cramping, label-stub-into-body crossing, etc.). Lives
  separately because it's a layer that runs *after* placement, not
  during emission.

## Test / eyeball criteria

Every 4c sub-phase ships:

1. **Drop renders into `renders/phase_4c_<n>/<label>/`.** Use the
   helper from `kicad_mcp.render_dir`. Snapshot a `baseline` before
   the phase's first emitter change; snapshot `current` after each
   iteration.
2. **Existing canaries byte-identical** when re-emitted from
   un-annotated specs. Regression watchdog.
3. **Phase-specific canary** (e.g. `role_grammar_minimal` for 4c-1,
   `multi_subsystem_minimal` for 4c-3). Hand-authored, lives in
   `kicad_mcp/examples/`.
4. **Solar_charger re-render** at every phase close. Side-by-side
   PNG vs. the human-authored layout dropped into `renders/phase_4c_<n>/`.
   The acceptance bar is qualitative: each phase makes the render
   *visibly more legible*, even if it's not yet "as good as the human."
5. **ERC clean across all emitted sheets** (zero errors; documented
   `isolated_pin_label` warnings on declared external interfaces).

## Open questions

- **Role taxonomy granularity.** 12 roles is a guess; might be too few
  (no distinction between "high-speed digital" and "control digital")
  or too many (`indicator` vs. `protection` rarely changes placement
  rules). Settle by trying 4c-1 against solar_charger and pruning.
- **Subsystem hierarchy.** Solar_charger has nested sheets in the source
  (eink_touch_display under mcu_touch_display). Does 4c-3 need to
  support sub-sheets-within-sheets, or is one level of nesting enough
  for v1? Recommend: one level for 4c-3, defer nested to a later slice.
- **Connector orientation conventions.** "Input on left, output on right"
  is one common style; "all connectors on left edge" is another. Allow
  spec-level override per connector? Or pick one convention by fiat?
- **Auto-inference confidence.** Should 4c-4 emit a low-confidence
  warning to the agent ("I clustered this as 3 subsystems but the
  modularity score was 0.31, you might want to annotate explicitly")?
  Yes — same rationale as the 10b extractor's `unclassified` rubric.
- **Packing threshold for 4c-3.** "60 % of sheet area triggers own
  sheet" is a guess. Need to try it on solar_charger (where author
  partitioned 4 sheets) and on smaller projects (where 1–2 sheets are
  natural) to see whether the threshold needs tuning per sheet size or
  per role mix. Pulling the threshold into a `ProjectSpec.layout_options`
  field is the easy lever.
- **Direction inference for R8 (`hierarchical_label` shape).** Heuristic
  proposed: power flow direction for power nets, role-driven for
  digital (mcu output → sensor input). Fallback: `bidirectional`. The
  spec needs an optional `direction: "in"|"out"|"bidir"` per net to
  override when the heuristic is wrong. Where does that field live —
  on the spec's net dict, or on the part's pin map? Recommend
  per-net at the project level (single source of truth across sheets).
- **Local label vs. hierarchical for single-sheet nets that touch a
  sheet pin (R19).** Edge case: a net is fully on one sheet but the
  author wants to expose it as a sheet pin for a later expansion.
  Honor an explicit `expose: True` flag on the net in the spec; default
  is "local label only."
- **Junction over-emission risk (R5).** KiCad auto-bonds wires whose
  endpoints coincide regardless of explicit junction presence. Always
  emitting `(junction …)` at every 3+ meet is safe but adds visual
  noise on dense renders. Toggle: `emit_explicit_junctions: bool`
  in `layout_options`, default `True`.

## Recommended ordering

4c-1 → 4c-2 → 4c-3 → 4c-3.5 → 4c-4 → 4c-4.5. Rationale:

- **4c-1** is the smallest visible win and sets the spec vocabulary
  every later slice depends on. R1, R2, R3, R7, R10, R15, R16, R18.
- **4c-2** (pin-side stubs + junctions + no_connect) layers on cleanly
  once roles are fixed — pin sides only matter once parts have stable
  positions. R4, R5.
- **4c-3** (multi-sheet partitioning + cross-sheet labels) is the
  structural fix; it's larger but builds on the 4b-3 scaffold and
  4b-8's deterministic emission, so the format work is mostly done.
  R8, R9, R11, R17, R19.
- **4c-3.5** (bus + bus_entry) is best done after 4c-3 because the
  prefix-grouping decision changes per sheet. R6, R20.
- **4c-4** (inference) sits late because the inference rules are much
  easier to write once well-annotated specs exist as ground truth.
- **4c-4.5** (sheet_instances + multi-unit) lowest priority — useful
  but only triggers on specific design shapes (multi-channel,
  multi-unit ICs). R13, R14.

R12 (netclass_flag emission for power rails with non-default netclasses)
is now superseded by R24 (Phase 4c-text-2): `NetSpec.length_class`
drives `(netclass_flag …)` emission for any net the agent flags as
short/matched/long_ok. The original R12 framing — "named netclass per
power rail" — would need a `NetSpec.netclass: Optional[str]` field to
land cleanly; revisit when a PCB-side per-rail constraint workflow
actually demands it (Phase 6c).

## Out of scope for 4c entirely

- 3D model integration with role-aware placement (keep STEP work in 10c).
- Real-time UI for the agent to drag-edit subsystem assignments. CLI
  + spec edit + re-emit is the loop for v1.
- Embedded raster images (`(image …)`) on the schematic. Format
  supports it, but it's outside the intent-expression toolkit; revisit
  if a logo / waveform thumbnail use case surfaces.
- Per-net netclass_flag emission (R12). Deferred to Phase 6c
  (PCB-constraint integration).
