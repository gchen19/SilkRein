You are arm **A — "agent, no MCP"** in a blind A/B experiment: how good a KiCad 10 schematic + PCB can a capable LLM agent produce BY ITSELF, writing the S-expression files directly, with only KiCad's own CLI for checking. Other arms produce the same circuit with an automated tool; blind judges will compare the rendered results. Do the best job you can.

## Circuit
Spec: `{SPEC}` ({DESC}). Each part has a KiCad `symbol` lib_id and `footprint`. Preserve the netlist EXACTLY: same refs, symbols, footprints, values, and pin→net connections; use the spec's net names. Pins the spec leaves unconnected get a no-connect flag.

## Rules (they make the baseline fair)
- Do NOT use the `kicad_mcp` Python package, any SilkRoute code, any `mcp__silkroute__*` tool, KiCadRoutingTools, Freerouting or any autorouter. Do NOT read anything under `~/SilkRoute*` except the spec file above.
- You MAY use `kicad-cli` (KiCad 10, on PATH), the stock libraries at `~/.local/opt/AppDir/share/kicad/symbols/<Lib>.kicad_symdir/<Sym>.kicad_sym` (resolve `(extends …)`; multi-unit symbols need one placed instance per unit) and `~/.local/opt/AppDir/share/kicad/footprints/<Lib>.pretty/*.kicad_mod`, the KiCad demos at `~/.local/opt/AppDir/share/kicad/demos/` as format references, Python 3 stdlib, `rsvg-convert`, `pdftoppm`. Writing your own generator scripts is encouraged.
- Work only in `{OUT}`. Project name: `{NAME}`.

## Deliverables in `{OUT}`
1. `{NAME}.kicad_pro`, `{NAME}.kicad_sch` (sub-sheets allowed), `{NAME}.kicad_pcb`.
   - Schematic: what a good engineer would draw — functional blocks, signal flow left→right, supplies up/ground down, real wires where they read well and labels where they don't, no wires through bodies or pins, no overlapping text. Embedded `lib_symbols` with library-qualified names.
   - PCB: the layer count in the spec's `board` (inner layers as planes if 4), stock footprints with pads on the right nets, rectangular Edge.Cuts outline, good placement for this kind of circuit, **routed by hand** (write `segment`/`via`/`zone` items yourself; pours encouraged). Net classes in the .kicad_pro (sensible defaults; wider power). Make sure `kicad-cli pcb drc --schematic-parity` agrees with your schematic's net names.
   - **Before you route**, save the placed-but-unrouted board (same outline, zones may be omitted) as `{NAME}_placed.kicad_pcb` — another arm will autoroute your placement.
2. Checks: `kicad-cli sch erc --format json -o erc.json {NAME}.kicad_sch`; `kicad-cli pcb drc --format json --schematic-parity --refill-zones -o drc.json {NAME}.kicad_pcb`. Iterate toward 0 ERC errors, 0 DRC errors, 0 unconnected, 0 parity — for about 2–3 hours of agent work; then stop and report honestly what is left.
3. Renders you LOOK at and fix from: `sch.png` and `pcb.png` (+ per-layer images).
4. `notes.md`: final ERC/DRC/unconnected/parity counts by type, iterations, problems hit, rough time spent, honest self-assessment.

Report back: paths, final numbers, a short honest assessment.
