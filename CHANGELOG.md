# Changelog

What changed in each SilkRein release. The number is the version of the `silkrein`
bundle, which names one exact set of packages; how versions move is in
[`packages/VERSIONING.md`](packages/VERSIONING.md).

## [0.1.0] - 2027-01-01

Ten new tools, a better default board placement, and checks that no longer pass a design they
did not judge. The second number moves because 32 path arguments have new names; the old names
still work.

**Alpha.** As before: tools can change in any release, and a passing check is not proof that a
board is right.

### New

- **Large schematics on several sheets:** `check_sheets` says in seconds whether a division
  into blocks draws well, and `compose_sheets` draws it as titled blocks with a top page and a
  power map ([#719](https://github.com/gchen19/SilkRein/issues/719)).
- **Antennas from limits:** `plan_antenna` names the candidates for a board and its bands,
  `construct_antenna` draws and tunes one, and `compare_ceramic_antennas` solves catalogue parts
  on your own ground: efficiency, bandwidth and the best place along the edge
  ([#1085](https://github.com/gchen19/SilkRein/issues/1085),
  [#1086](https://github.com/gchen19/SilkRein/issues/1086)).
- **Antenna matching with parts you can buy:** `compare_antenna_match` sets ideal parts, parts in
  stock at JLCPCB or DigiKey and your own side by side
  ([#990](https://github.com/gchen19/SilkRein/issues/990)).
- **Routing inside a corridor:** `route_guide` and `route_in_corridor`, with a check of the
  return path ([#999](https://github.com/gchen19/SilkRein/issues/999),
  [#1146](https://github.com/gchen19/SilkRein/issues/1146)).
- **`export_router_brief`:** the figures of a placed board that somebody writing a router needs
  ([#1054](https://github.com/gchen19/SilkRein/issues/1054)).
- **`validate_footprint`** checks a `.kicad_mod` file
  ([#712](https://github.com/gchen19/SilkRein/issues/712)).
- **A `placement` block in the circuit description** says where things go: fixed parts, edges,
  regions, keepouts, distances and groups
  ([guide](https://github.com/gchen19/SilkRein/blob/main/docs/placement_brief.md)).
- **Board questions without KiCad open:** `describe_net`, `board_summary`, `find_footprints` and
  `describe_region` read a file given as `pcb_path`
  ([#873](https://github.com/gchen19/SilkRein/issues/873)).
- **More faults found** by `verify`, `enhanced_erc_report` and `check_spec`: swapped I2C and USB
  lines, LED resistors and direction, USB-C CC resistors, crystal load capacitors, two parts at
  one I2C address, swapped op-amp inputs, a supply with no decoupling
  ([#868](https://github.com/gchen19/SilkRein/issues/868),
  [#876](https://github.com/gchen19/SilkRein/issues/876)).
- **A weakened check can be waived by name**, with who and why. The review then reads
  `pass_with_waivers` ([#967](https://github.com/gchen19/SilkRein/issues/967)).
- **Every tool has a title and says whether it only reads, or can overwrite files**, so a client
  can ask before a write ([#1076](https://github.com/gchen19/SilkRein/issues/1076),
  [#871](https://github.com/gchen19/SilkRein/issues/871)).
- **Shorter tool descriptions:** the desktop extension's tools take about 19 % less of a
  conversation ([#874](https://github.com/gchen19/SilkRein/issues/874)).

### Renamed

- **Path arguments have one name per kind, in 28 tools:** a board is `pcb_path` (was `pcb`,
  `pcb_in` or `routed_pcb`), a board to write `out_pcb` (was `out_path` or `pcb_out`), a gerber
  folder `gerber_dir` (was `directory`). `export_fab_package` takes `project_path` (was
  `project`), and `grade_route_layout` takes `baseline_pcb_path` (was `baseline_routed_pcb`).
  The older names are still accepted
  ([#874](https://github.com/gchen19/SilkRein/issues/874)).
- **Connector pin waivers name a person:** `{"J1.A5": {"by": …, "reason": …}}`, and
  `pins=reason | by name` in the `ESD_Waiver` property. The older forms are refused
  ([#967](https://github.com/gchen19/SilkRein/issues/967)).

### Fixed

- **Checks that passed a wrong design** now find the fault or say what they did not judge: 22
  findings of the review in [#843](https://github.com/gchen19/SilkRein/issues/843). Among them:
  files of the wrong kind, `.kicad_dru` rules that KiCad drops silently, voltage drop across a
  buck's inductor, ESD clamps with no ground, and fab files that do not match the board.
- **JLCPCB placement file:** a through-hole part is given by its middle, not by pin 1
  ([#870](https://github.com/gchen19/SilkRein/issues/870)).
- **Lands made again from the makers' drawings:** TPS546C25 and TPS61088
  ([#1114](https://github.com/gchen19/SilkRein/issues/1114)) and LT8640. **The LT8640 land is
  turned by 90 degrees:** a part laid out on the old one needs its rotation changed.
- Freerouting and Trouting keep clear of board edges and holes as the board states them
  ([#491](https://github.com/gchen19/SilkRein/issues/491)).
- An edge connector opens off the board, and two connectors on one edge stand side by side
  ([#1045](https://github.com/gchen19/SilkRein/issues/1045),
  [#1079](https://github.com/gchen19/SilkRein/issues/1079)).
- A `decouples` capacitor is placed at, and measured to, the chip's supply pin. One 6 mm away
  could read as 2 mm ([#1011](https://github.com/gchen19/SilkRein/issues/1011)).
- Parts on round boards, curved edges and copper curves are judged by the real shape
  ([#1120](https://github.com/gchen19/SilkRein/issues/1120),
  [#1117](https://github.com/gchen19/SilkRein/issues/1117)).
- Pours with holes, pours without a net and `F&B.Cu` are read as KiCad reads them, which changes
  some voltage-drop and return-path figures
  ([#1069](https://github.com/gchen19/SilkRein/issues/1069)).
- A round hole is checked as a circle. It was a square, so `autoroute` could refuse a board that
  KiCad finds clean ([#1319](https://github.com/gchen19/SilkRein/issues/1319)).
- A project file that starts with a byte-order mark is read, and a net class pattern holds the
  nets that KiCad gives it ([#1292](https://github.com/gchen19/SilkRein/issues/1292),
  [#1266](https://github.com/gchen19/SilkRein/issues/1266)).
- `analyze_thermal_tool` no longer depends on how a part is turned, so some temperatures move by a
  few degrees ([#383](https://github.com/gchen19/SilkRein/issues/383)).
- Differential pairs are recognised by one rule everywhere
  ([#852](https://github.com/gchen19/SilkRein/issues/852)).
- `silkrein check_placement` no longer ends with a `TypeError` when there are warnings
  ([#1012](https://github.com/gchen19/SilkRein/issues/1012)).
- A net whose name starts with a dash, such as `-12V`, can be routed
  ([#1036](https://github.com/gchen19/SilkRein/issues/1036)).

### Behaviour changes

- **A board with a size is placed by a new placer.** On 33 circuits it was not tuned on, blind
  judges preferred it in 27 pairs and the old one in 2. It is slower: about 80 s for 40 parts,
  against 1 s. `placement="cascade"` asks for the old one
  ([#162](https://github.com/gchen19/SilkRein/issues/162)).
- **References are printed where they can be read,** and left off, with a warning, where there is
  no room. `"board": {"silk_references": "library"}` gives the old result, and with it the old
  placer, which keeps room for that text
  ([#1153](https://github.com/gchen19/SilkRein/issues/1153)).
- **A supply or ground pin in no net refuses the build.** List a pin that is meant to be open in
  the part's `no_connect`. `strict_supply_pins=False` builds anyway
  ([#854](https://github.com/gchen19/SilkRein/issues/854),
  [#1187](https://github.com/gchen19/SilkRein/issues/1187)).
- **More parts pinned to an edge than fit there** fail the build; it used to ship them on top of
  each other ([#1079](https://github.com/gchen19/SilkRein/issues/1079)).
- **`build_project` on the command line exits non-zero on an error in the description**
  ([#854](https://github.com/gchen19/SilkRein/issues/854)).
- **A refused call is an MCP error** (`isError: true`), where it was a result with `ok: false`
  ([#871](https://github.com/gchen19/SilkRein/issues/871)).
- **Inputs that were ignored or guessed at are refused:** negative or NaN figures, unknown keys,
  files of the wrong kind. A rail with no stated voltage gets no verdict; it was graded at 3.3 V
  ([#844](https://github.com/gchen19/SilkRein/issues/844),
  [#845](https://github.com/gchen19/SilkRein/issues/845)).
- **`synthesize_filter`:** `gain` is the gain of the whole filter, not of each stage
  ([#863](https://github.com/gchen19/SilkRein/issues/863)). A band-pass
  with no `gain` has unity at its centre, and its gain there counts for `meets_spec`
  ([#1287](https://github.com/gchen19/SilkRein/issues/1287)).
- **`export_fab_package(strict_drc=True)`** reports a board with no project file as an error
  ([#1293](https://github.com/gchen19/SilkRein/issues/1293)).
- **LED current limits are arguments** of `enhanced_erc_report`, and a part's own `Forward
  Current` goes before them ([#1286](https://github.com/gchen19/SilkRein/issues/1286)).
- **A SPICE model from a site that is not a known maker's** is `unverified`, not `vendor`
  ([#1294](https://github.com/gchen19/SilkRein/issues/1294)).
- **The top-entry surface-mount JST XH connector is refused.** JST does not make that part
  ([#57](https://github.com/gchen19/SilkRein/issues/57)).
- **`verify` and `design_review` leave no report files in the project.** Read `full_report` from
  the result ([#872](https://github.com/gchen19/SilkRein/issues/872)). Pictures with no name given
  are `<name>.sch.png` and `<name>.pcb.png`
  ([#882](https://github.com/gchen19/SilkRein/issues/882)).
- **KiCadRoutingTools is 0.25.2 and holds the board's hole clearance.** A connection with no legal
  way through stays open and is reported
  ([#1018](https://github.com/gchen19/SilkRein/issues/1018)).
- **Sheets of up to 25 parts** are drawn by the rule layout (was 15), and many recorded sheets
  moved a little ([#1006](https://github.com/gchen19/SilkRein/issues/1006)).
- `openems_antenna_gate` shows typical 0402 matching parts beside ideal ones. Its verdict is
  unchanged.
- Silkscreen text is drawn at the fab's published line width where one is stated
  ([#971](https://github.com/gchen19/SilkRein/issues/971)).

### Packages

`silkrein` and `silkrein-parts` are at 0.1.0, `silkrein-firmware` at 0.0.3 and the other eight at
0.0.4. There are 275 tools; none was removed.

- `silkrein-parts` no longer has `footprints.vqfn_hr10_rpa` (use
  `land_patterns_ti.vqfn_hr10_rpa0010a`, which is turned by 90 degrees) or `symbols.diff_pair_key`
  (use `silkrein.core.diff_pair_names`).
- `silkrein-em` needs `scipy`, and `silkrein` needs Pillow and names `pydantic`.

### Known limits

- The antenna solver's figures were compared with two published antennas. The frequencies were
  within 6 %; the match and some of the widths did not agree
  ([#1085](https://github.com/gchen19/SilkRein/issues/1085)).
- Some checks still pass on a faulty design; tracked in
  [#843](https://github.com/gchen19/SilkRein/issues/843).
- The scripts that set up Freerouting, the optional routers and openEMS are in the repository,
  not in the packages or the extension.

## [0.0.3] - 2026-12-27

Fixes two installs that could not start, and adds two ways to install.

**Alpha.** As for 0.0.2: tools can change in any release, and a passing check is not proof
that a board is right.

### New

- **A desktop extension** for the Claude app, chat and Cowork: `silkrein-0.0.3.mcpb`, below.
  It needs KiCad 10 and nothing else
  ([guide](https://github.com/gchen19/SilkRein/blob/main/docs/desktop_extension.md)).
- **An entry in the [MCP Registry](https://registry.modelcontextprotocol.io)**,
  `io.github.gchen19/silkrein`.
- **A tool profile `design`:** the tools to take one board from a description to fab files.
  `KICAD_MCP_TOOL_PROFILE=design`.
- **Every tool that works on files is a shell command:** `silkrein verify board.kicad_pro`,
  with exit codes for scripts and CI. `silkrein` alone still starts the server
  ([#875](https://github.com/gchen19/SilkRein/issues/875)).
- **`synthesize_dual_band_antenna`:** from a board size and laminate to a tuned 2.4 / 5 GHz
  antenna. `openems_antenna_gate` grades several bands on one solve with `also_bands`
  ([#924](https://github.com/gchen19/SilkRein/issues/924)).

### Fixed

- `mcp` below 1.22 is no longer accepted: the server did not start on 1.0.0
  ([#903](https://github.com/gchen19/SilkRein/issues/903)).
- A tool profile works in an installed copy. It stopped the server
  ([#950](https://github.com/gchen19/SilkRein/issues/950)).
- Pictures of schematics and boards no longer need poppler. It is still used where it is
  installed.
- `silkrein` with arguments no longer ignores them and exits 0
  ([#856](https://github.com/gchen19/SilkRein/issues/856)).
- A Mouser call that failed is an error, not a missing part. `price_bom_mouser` lists such
  parts in the new `not_checked`.
- An interrupted build no longer leaves a stale rule set behind, and the next build no longer
  takes its files for hand edits ([#895](https://github.com/gchen19/SilkRein/issues/895)). A
  land-pattern check can remove a wrong solder mask opening.
- A keep-out area with `allow_nets` builds without DRC errors on KiCad 10.0.4 and later
  ([#897](https://github.com/gchen19/SilkRein/issues/897)).
- Fiducials land inside the real board outline, and a feature that is off the board is
  reported ([#901](https://github.com/gchen19/SilkRein/issues/901)).
- A triage's constraints reach DigiKey as filters
  ([#886](https://github.com/gchen19/SilkRein/issues/886)).
- A build with a time budget keeps the time for its last repair
  ([#960](https://github.com/gchen19/SilkRein/issues/960)), and no longer depends on what was
  built before it ([#941](https://github.com/gchen19/SilkRein/issues/941)).
- A header faces its circuit whichever connector symbol it has
  ([#918](https://github.com/gchen19/SilkRein/issues/918)).
- More of the tools that place vias keep them clear of component holes
  ([#904](https://github.com/gchen19/SilkRein/issues/904)).
- The rule layout draws a circuit with a part between two like channels. It stopped with an
  unpacking error, and `sheet_layout="auto"` fell back to the search
  ([#926](https://github.com/gchen19/SilkRein/issues/926)).
- `triage_parts` and `compare_parts` count an op-amp's supply current per channel
  (`quiescent_current_per_channel`) given at a higher supply as an upper bound for yours, so a
  part that draws far more no longer ranks first for lack of a matching figure
  ([#927](https://github.com/gchen19/SilkRein/issues/927)). They give no
  advice on quantity when no candidate has a price, stock or a minimum order
  ([#928](https://github.com/gchen19/SilkRein/issues/928)).

### Behaviour changes

- A check that the project sets to `ignore`, or lowers to `warning`, is no longer passed over:
  `design_review` reports the row as `partly_assessed`, `verify` says `clean: false`, and the
  fab package's DRC verdict is `incomplete`. The same for a custom rule that is silenced. There
  is no waiver yet ([#900](https://github.com/gchen19/SilkRein/issues/900)).
- With a keep-out's `allow_nets`, the zone in the board file is open and the rules file beside
  it bars the other nets. `autoroute` obeys that; a router started from KiCad reads only the
  zone.
- The antenna gate gives a via its real width. Readings on existing boards move: slightly on
  one band, by several percent for a 5 GHz strip grounded by vias
  ([#945](https://github.com/gchen19/SilkRein/issues/945)).
- The optional KiCadRoutingTools router is the official 0.25.0 with patches from this
  repository, so its routes differ from 0.0.2's. `diagnose_routability` waits 360 s by
  default, not 180 ([#908](https://github.com/gchen19/SilkRein/issues/908)).
- Ground stitching stays inside the real board outline, cutouts and arcs included.
- A few schematics come out in an earlier, cleaner arrangement
  ([#428](https://github.com/gchen19/SilkRein/issues/428)).

### Packages

All at 0.0.3, except `silkrein-firmware`, which did not change and stays at 0.0.2.
There are 265 tools. None was removed or renamed.

### Known limits

- Some checks pass on a faulty design; tracked in
  [#843](https://github.com/gchen19/SilkRein/issues/843).
- The scripts that set up Freerouting, the optional routers and openEMS are in the
  repository, not in the packages or the extension.

## [0.0.2] - 2026-12-26

The first release with code in it. The 0.0.1 packages on PyPI only held the names.

**Alpha.** Tool names, arguments and results can change in any release, and a passing
check is not proof that a board is right: see the known limits below, and review a design
yourself before you order it.

### What is in it

- `silkrein`, an MCP server with 264 tools for KiCad 10: schematics and boards from a
  circuit description, checks, placement and routing, part sourcing and generation,
  power, signal and antenna analysis, and fabrication output.
- The ten packages it is built from, each usable as a library: `silkrein-core`,
  `-parts`, `-analysis`, `-route`, `-schematic`, `-layout`, `-em`, `-firmware`, `-fab`
  and `-authoring`, all at 0.0.2.
- Python 3.11 or newer. KiCad 10 is installed separately.

### Changed

- The source tree said 0.1.0 before anything was published. It now carries the version
  that is on PyPI.
- `server_info` no longer reports the commit of the repository a virtual environment
  happens to sit in as SilkRein's own; an installed copy reports its version and no
  commit ([#892](https://github.com/gchen19/SilkRein/issues/892)).

### Known limits

- Some checks pass on a faulty design. A review that planted 251 faults chosen to find
  holes is tracked, finding by finding, in
  [#843](https://github.com/gchen19/SilkRein/issues/843).
- `KICAD_MCP_TOOL_PROFILE`, which serves a smaller set of tools, needs
  `KICAD_MCP_TOOL_GROUPS` to point at a copy of `evals/tool_groups.json` from the
  repository. Without it the server refuses to start under a named profile.
- The scripts that set up Freerouting, the optional routers and openEMS are in the
  repository, not in the packages. `list_corpus_parts` needs a checkout too.
- `silkrein` takes no command line arguments yet and ignores any it is given
  ([#856](https://github.com/gchen19/SilkRein/issues/856)).

[0.1.0]: https://github.com/gchen19/SilkRein/releases/tag/v0.1.0
[0.0.3]: https://github.com/gchen19/SilkRein/releases/tag/v0.0.3
[0.0.2]: https://github.com/gchen19/SilkRein/releases/tag/v0.0.2
