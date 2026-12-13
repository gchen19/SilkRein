# Rule design inspiration — patterns harvested from real KiCad designs

This doc collects schematic-design patterns from real-world projects that
inform the 4c rule engine (`design/phase_4c_intent_scope.md`). It is **not**
a list of submodules — those live in `references/README.md`. This is a
reading list: where to look for examples of each rule pattern *in the
wild*, what the design choice expresses, and what the rule engine should
emit to reproduce it.

The goal is to keep the rule engine grounded in patterns experienced
designers actually use, not invented conventions. When a rule is
under-specified, scan the references for prior art before guessing.

## Sources

Two tiers of prior art, in priority order:

1. **`../kicad_demos/`** — KiCad-team-maintained official demos.
   **Authoritative**; these show how the format designers intend each
   primitive to be used. Local-only, 340 MB, gitignored — see
   `references/README.md` for the demo → rule map. Always check here
   first for a rule's canonical pattern.
2. <https://www.kicad.org/made-with-kicad/> — curated gallery of public
   community designs across domains (audio, RF, robotics, power,
   instruments). Most entries link out to GitHub repos. Use as
   secondary prior art when the official demos don't cover a pattern,
   or for domain-specific conventions.

This list is **populated lazily**. Add an entry when a rule's design
question surfaces; cite the source repo + the specific aspect it
demonstrates. Don't try to inventory the whole gallery up front.

## Pattern catalog

### Subsystem boundary boxes (R1, R2)

**Where to look:** any complex multi-IC board. Common idiom: thin grey
`(rectangle …)` around a functional cluster + a `(text_box …)` header
2 mm bold above it. Stroke color sometimes encodes block type
(power = orange/red, RF = green, digital = grey).

- **MLX90640 Thermal Camera** (`references/MLX90640-Thermal-Camera/PCB/Thermal_Camera.kicad_sch`)
  — 47 rectangles on a single sheet; the author uses sub-block boxes
  liberally even within one functional area. Good prior art for
  hierarchical boxing (subsystem box containing role-cluster sub-boxes).

### Inline text annotations (R3, R15)

**Where to look:** designs with non-obvious component values or
calibration paths. Audio gear (Eurorack modules), test equipment.

- MLX90640 — 21 free `(text …)` blocks on the sheet; mostly value
  callouts and signal-path notes.
- *(open slot — populate when scanning the gallery for audio /
  instrument designs)*

### `no_connect` discipline (R4)

**Where to look:** any design with high-pin-count ICs (FPGAs, MCUs with
dozens of unused GPIOs). The author's choice to mark each NC pin
explicitly vs. relying on `dnp` or letting ERC scream is a tell about
how seriously they take ERC clean-room.

- MLX90640 — 15 explicit `(no_connect)` marks despite being a
  small board. Author treats ERC clean as a hard requirement.
- A64-OLinuXino — likely many more, but we haven't upgraded the file
  format yet. Sample once upgraded.

### Junction emission (R5)

**Where to look:** dense fan-out points (power rails distributed to many
consumers; bus traces). Most authors emit explicit junctions; KiCad's
auto-bond is reliable but visually ambiguous on dense layouts.

- MLX90640 — 40 junctions on one sheet. High density per sheet area.

### Bus + bus_entry (R6)

**Where to look:** memory interfaces (DDR address/data buses), parallel
LCD panels, GPIO headers exposing groups.

- **`../kicad_demos/video/`** — `bus_pci.kicad_sch` is the canonical
  reference: parallel PCI signals as `(bus …)` + `(bus_entry …)`.
  Read this first when implementing R6.
- A64-OLinuXino, "USB&HDMI,WiFi&BT,Ethernet,LCD.sch" sub-sheet — LCD
  panel parallel data lines are a real-world R6 use case (DATA[0..23]
  + HSYNC/VSYNC). Once the file format is upgraded, sample for
  comparison.
- *(open slot — find a board with explicit DDR address bus
  emission)*

### Hierarchical labels with directional shape (R8)

**Where to look:** boards where sub-sheets represent functional blocks
with clearly defined input/output ports (signal-chain audio, RF
front-ends, digital pipeline stages).

- **`../kicad_demos/complex_hierarchy/`** — explicitly named demo;
  `ampli_ht.kicad_sch` sub-sheet uses `(hierarchical_label …)` +
  matching `(sheet (pin …))` on the root. **Canonical reference for
  R8 and R17.** Read this before any other prior art.
- **`../kicad_demos/jetson-agx-thor-baseboard/`** — modern multi-sheet
  baseboard with csi / dcdc / expansion_connector / level_shifter_x8
  sub-sheets. Directional `hierarchical_label` shapes are visible
  (output on driver, input on consumer); good intermediate-complexity
  reference between `complex_hierarchy/` and A64-OLinuXino.
- solar_charger and A64-OLinuXino use globals for cross-sheet, not
  hierarchical — not useful for R8 design questions.

### Global labels (R9)

**Where to look:** any multi-sheet design without explicit ports.
Power rails are universal; system reset / clock are common; bus
backbones (CAN, I²C system-wide) often use globals.

- solar_charger — globals only between sheets; no hierarchical ports
  on the root.
- A64-OLinuXino (after format upgrade) — likely a similar pattern;
  confirm.

### Custom symbol properties (R7, R16)

**Where to look:** designs with strict BOM hygiene — manufacturers,
project release pipelines. Per-symbol properties for MPN, supplier
SKU, alternate-part list, lifecycle status.

- *(open slot — find a board where the schematic is the BOM source
  of truth, with per-part `MPN`/`Manufacturer`/`Supplier` properties.
  Industrial automation projects on the kicad.org gallery are the
  natural place to look)*

### DNP visibility (R11)

**Where to look:** designs with multiple build variants (assembly
options, region-specific component populations). The author's choice
between `dnp` symbol property alone vs. an explicit visible callout
is the signal.

- A64-OLinuXino — multiple BOM variants suggest DNP is per-variant;
  sampling whether the schematic shows DNP visibly is a useful
  check.
- *(open slot — find a board with explicit `(text_box "DNP" …)`
  callouts in the schematic, not just the symbol property)*

### Replicated channels (R13, sheet_instances)

**Where to look:** multi-channel ADC frontends, multi-port USB hubs,
LED matrix drivers, audio mixer channel strips, DC-DC converter banks.

- **`../kicad_demos/multichannel/`** — `multichannel_mixer.kicad_sch`
  root references `channel_strip.kicad_sch` N times via
  `(sheet_instances …)`. **Canonical reference for R13.** This is the
  exact pattern the rule engine should emit; read before implementing.

### Multi-unit symbols (R14)

**Where to look:** classic dual op-amp / quad-NAND designs where the
units of one IC are scattered across functional blocks.

- `../kicad_demos/multichannel/channel_strip.kicad_sch` — likely uses
  multi-unit op-amps for the mixer channel; sample for the
  `(unit N)` + `(symbol_instances …)` pairing pattern when
  implementing R14.
- *(open slot — find a synth-module project where one TL072 has its
  two op-amp halves on different functional blocks of the schematic)*

### Title block + project metadata (R10)

**Where to look:** any well-curated commercial project. Title block
populated with revision, designer, project ID, fab notes in comment
slots.

- **`../kicad_demos/interf_u/`** — small board with a populated
  title block including a custom page-layout file (`pagelayout_logo.kicad_wks`).
  Reference for "what fields the format expects" and how
  `(text_variables …)` interpolation flows from `.kicad_pro` to
  `(title_block …)` fields.
- A64-OLinuXino root sheet — once format-upgraded, sample the
  title-block pattern; OLIMEX is a long-running commercial vendor
  with established conventions.
- MLX90640 — likely sparser; sample for contrast with commercial.

### Netclass flags (R12) — deferred

**Where to look:** RF / high-current / differential-pair designs.
Per-net netclass overrides on schematic level are uncommon but
diagnostic of authors who think across sch ↔ pcb boundary.

- *(deferred until Phase 6c; no priority pattern hunt needed yet)*

## Process for adding entries

1. When a rule's design choice surfaces a question — "should we use
   `global_label` or `hierarchical_label` for this signal?" — go look.
2. Browse the kicad.org gallery for a domain match.
3. Clone or sample the repo; read the relevant `.kicad_sch`.
4. Add a sub-bullet under the matching pattern with: repo URL, file
   path, what the design choice was, what we learned.
5. If the board becomes a recurring testbed, promote it to a submodule
   under `references/` and add a row to `references/README.md`'s test
   matrix.

Don't add a submodule for every gallery board — that's hundreds of
megabytes of clone for one schematic comparison. Submodule when the
board earns repeated reference.
