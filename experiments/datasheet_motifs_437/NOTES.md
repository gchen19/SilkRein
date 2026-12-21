# #437: datasheet-shaped symbols and reference-design templates (proof of concept)

Parts: LMR33630 (TI, SNVSAN3F) and LT8640 (ADI). Both are corpus fixtures
(`kicad_mcp/tests/datasets/hand_authored_references/{lmr33630,lt8640}`).
**No product code changed.** sch_gd selection, levers and goldens are untouched.
Everything here is under `experiments/datasheet_motifs_437/`.

## Sources

| part | PDF | sha256 | figure |
|---|---|---|---|
| LMR33630 | TI SNVSAN3F (Rev F), fetched with `silkroute.parts.datasheets.fetch_datasheet` from ti.com | `3b0920a4…c04a` | Figure 9-1, *Example Application Circuit (400 kHz)*, p20 |
| LT8640 | ADI *LT8640/LT8640-1* data sheet (the page footers say Rev G, the PDF metadata says Rev E) | `05c2503e…f244` | *Typical Application, 5V 5A Step-Down Converter*, p1 |

analog.com timed out on every fetch from this machine (the resolver's URL and a
direct curl, HTTP/1.1 and /2). The LT8640 PDF is therefore an earlier download
of the vendor file, identified by its hash and by its ADI metadata (author,
title). It was **not** taken from any web summary. Both PDFs stay outside the
repo. Every read of them runs in a `python -I` subprocess (`figure_trace.py`,
`pin_table.py`, standard library only). The driver itself only reads their JSON.

Both figures are vector art (`pdfimages -list`: no images on either page). No
raster reading and no API were needed.

## Pipeline

```
pin_table.py    vendor PDF text   -> [{name, numbers, exposed_pad}]      data/<part>_pins.json
figure_trace.py vendor PDF vector -> IC body, pin terminals, parts, nets data/<part>_trace.json
template.py     trace + pins      -> datasheet symbol                    data/<PART>_DS.kicad_sym
                trace             -> placement template
                template + fixture spec -> mapping by connectivity       data/<part>_template.json
                template + ANY symbol's pin tips -> sch_at_mm / sch_rotation_deg per part
run_poc.py      build_project (sch_gd) on the posed spec, then ERC, netlist, eyeball score, render
compose.py      figure | shipped | datasheet-symbol | vendor-symbol, one PNG per part
```

Reproduce: `build_shipped.py <build dir>`, then `run_poc.py <datasheet dir>
<build dir>`, then `compose.py`. Run all three with
`PYTHONPATH=<repo>/kicad_mcp <repo>/kicad_mcp/.venv/bin/python`.
The datasheet directory must hold `lmr33630.pdf` and `lt8640_revE_localcopy.pdf`.

### The figure trace (what is exact, what is not)

`pdftocairo -svg` gives every stroke and fill of the page in paint order. The
tracer:

* flattens the paths into page points, the same frame as `pdftotext -bbox`;
* **applies paint order.** ADI draws a wire straight through a capacitor,
  a resistor, an inductor *and the IC body*, then hides the piece with a later
  white stroke (a cap's gap, the line under a zigzag) or with the body's pink
  fill. A wire is cut wherever a later shape of another colour covers it. Before
  this, LT8640's INTVCC and FB were one wire under the body, and every cap was a
  short.
* classifies by geometry: junction dots (small filled curves; TI also strokes
  an outline round each dot, which is dropped); open-circle terminals; arrows
  (small filled triangles, the PG and SYNC/MODE pins); zigzags and humps (R and
  L, whose terminals are the glyph's two ends); capacitors (two equal, parallel,
  centred plates, each fed at its middle from the opposite side); ground glyphs
  (a fed bar with a shorter unfed bar just past it);
* builds nets by union-find over visible segments. An endpoint on a segment
  joins it, a dot joins everything through it, and a crossing with neither does
  not;
* finds the IC body as the largest rectangle with pin-table names inside it.
  A pin is a visible segment that ends on the body edge, named by the nearest
  pin-name word on that edge;
* attaches text: values, refdes (`CIN`, `RFBT`) and port names (`VIN`, `VOUT`,
  `PG`) by distance. TI sets "kΩ" in a symbol font that pdftotext reads as
  "NŸ", and the tracer maps it back.

Both figures trace to the netlist a reader sees. I checked each net by eye
against the 200 dpi crops (`<part>_datasheet_figure.png`):

* LMR33630: VIN = {VIN, EN, CIN, CHF}; SW = {SW, CBOOT, L}; BOOT; VCC = {VCC,
  CVCC, R(PG pull-up)}; PG; FB = {FB, CFF, RFBT, RFBB}; VOUT = {L, CFF, RFBT,
  COUT, port}; GND = {PGND, AGND, CIN, CHF, CVCC, COUT, RFBB}. 10 parts, all with
  value + refdes.
* LT8640: VIN = {VIN1, VIN2, EN/UV, 4.7µF, 1µF, 1µF, port}; GND = {GND1, GND2,
  GND, 6 parts}; BST; SW; VOUT = {BIAS, L, 4.7pF, 1M, 47µF, port}; FB; RT;
  INTVCC; TR/SS; PG and SYNC/MODE end on arrows. 12 parts, all with values.

## 1(a) The symbol, against the pin table

| part | figure pins (side, top to bottom) | pin table | mismatch |
|---|---|---|---|
| LMR33630 (HSOIC DDA) | left VIN 2, EN 3, PG 4, VCC 6; right SW 8, BOOT 7, FB 5; bottom PGND 1, AGND (PowerPAD) | Table 6-1: 1-8 + THERMAL PAD = AGND | none. All 9 covered, none invented. The PowerPAD is the figure's AGND pin; the fixture footprint numbers it 9 (by rule: `ep_number`) |
| LT8640 (UDC/UDCF) | top EN/UV 14; left VIN1 4, GND1 6, PG 19, SYNC/MODE 17, TR/SS 16, INTVCC 2, RT 15; right VIN2 13, GND2 10, BST 3, SW 8, BIAS 1, FB 20, GND 18 | Pin Functions: 1-4, 6-11, 13-22 (5 and 12 removed) | none. All 20 covered, none invented. 7 (GND1), 11 (GND2), 9 (SW) and the exposed pads 21, 22 (SW) are stacked hidden under the drawn pin |

Rules for pins the figure draws once or not at all:

* A name with several package pins is drawn once. The others stack hidden
  under it, as KiCad's own libraries do.
* **A stacked duplicate is `passive`.** As `power_in`, the hidden GND1 pin 7
  acted as KiCad's implicit global label "GND1", and ERC warned
  `multiple_net_names` (measured, then fixed).
* Neither package has an NC pin. LT8640's pins 5 and 12 do not exist.

Geometry: the figure's resistor glyph maps to a KiCad Device:R body (5.08 mm),
so the parts around the IC keep the figure's proportions to it. Pin offsets
snap to the 2.54 grid, keep their order and stay at least one grid apart:
LT8640's SW/BIAS squeeze (8 pt against a 14 pt pitch) keeps its squeeze. The
body also grows to fit the pin-name text. The result really is the figure's
shape (`LT8640_DS_symbol.png`, `LMR33630_DS_symbol.png`). It is **big**:
LMR33630 is 30.5 × 35.6 mm and LT8640 25.4 × 45.7 mm. A stock 8-pin regulator
is about 15 × 15 mm.

Pin electrical types come from a name rule (VIN*, BIAS and GND* are power_in;
VCC and INTVCC are power_out; SW is output; PG is open_collector; EN, FB and
SYNC are input; the rest are passive). The TI table's G/P/A column is too
coarse to type a pin by, and ADI's prose has no type column at all.

The .kicad_sym files go through the repo's own writer
(`silkroute.parts.symbols.generators`). The writer has no per-pin `hide`, so
the hidden pins are post-processed in (`template.hide_stacked`).

## 1(b) The template and its mapping

The template records, for each figure part: its kind, value and refdes text;
the side of the IC it sits on; its distance out from that edge; its
orientation; and its terminals' figure nets and positions.

Parts are mapped to the fixture **by connectivity**, never by refdes:

* A fixture net corresponds to a figure net when they share an IC pin name.
* A net no IC pin touches (VOUT) is learnt through a part already matched
  across it (L1: SW to VOUT).
* A greedy match takes, at each step, the pair with the most terminals already
  known. The value breaks ties and gates it: a fully known pair more than 10×
  apart is not taken.
* A figure "4x 22 µF" may absorb up to four fixture parts.

| part | mapped | fixture part not in the figure | figure part not in the fixture |
|---|---|---|---|
| LMR33630 | 9/9: C1↔CIN (4.7 µF vs 10 µF), C2↔CHF, C3↔CBOOT, C4↔CVCC, C5+C6↔COUT "4x 22 µF", L1↔L, R1↔RFBT, R2↔RFBB | none | CFF (no value printed), the 100 kΩ PG pull-up (the fixture leaves PG open) |
| LT8640 | 11/12: C1, C2 ↔ the two 1 µF (interchangeable, see below), C3↔4.7 µF, C4↔0.1 µF, C5↔INTVCC 1 µF, C7↔47 µF, C8↔4.7 pF, L1, R1↔1M, R2↔243k, R3↔41.2k | **C6** (1 µF BIAS to GND; the figure ties BIAS to VOUT instead) | the 10 nF TR/SS cap (the fixture leaves TR/SS open) |

Two notes on the mapping:

* LT8640's two 1 µF input caps are equivalent by connectivity, because the
  fixture's VIN and GND are single nets. Which one lands at VIN1 and which at
  VIN2 is the greedy's order, not a fact. The split-symmetric hot loop the
  README describes is not in the fixture's netlist.
* C6 is placed by rule: one column out on its pin's side, hanging from the
  BIAS row.

## 2-3. The drawings

Every drawing is a real `build_project` (sch_gd, auto-select). Every part is
pinned with `sch_at_mm` / `sch_rotation_deg` (#404/#405). The datasheet symbol
rides in through `_lib_symbols`. The vendor case uses:

* **LMR33630:** the stock KiCad 10.0.9 `Regulator_Switching:LMR33630ADDA`
  (it `extends` LMR33640ADDA). Its sides differ from the figure: BOOT sits
  above SW, PG is on the right, and PGND + PowerPAD stack as one GND pin.
* **LT8640:** no stock KiCad symbol exists (the library has LT8610 family
  only), so the fixture's own `Connector_Generic:Conn_01x22` strip is used,
  as the fixture ships it.

The template is realised the same way on any symbol:

* A part keeps the figure's **side** and the figure's distance out, scaled
  (flow: input left, output right), whatever side its pin has in the symbol.
* Its **row** is the row of the nearest already-placed thing on its net: the
  IC pin it hangs from, or a part placed before it. A source on the same
  figure row wins.
* A vertical part hangs from its upper terminal, as the figure draws a shunt
  cap under its rail. An overlap, or a pin tip on another net's tip, pushes it
  out one column.

The pin-tip check is load-bearing: without it, C8 landed on a pin of a
different net, and #405 refused the build ("the re-pose onto the pin could not
be drawn").

Results (`data/results.json`). The netlist column has two checks:
`build_project`'s `netlist_partition` (`ok`, no merged, split or renamed
nets), and kicad-cli's exported netlist compared node-set for node-set with
the spec. Both pass for all six drawings.

| drawing | ERC err / warn | netlist identical | lethal | hard | soft | cosmetic | wires | labels | power glyphs |
|---|---|---|---|---|---|---|---|---|---|
| lmr33630 shipped (Conn_01x09) | 0 / 0 | yes | 0 | 1 | 3 | 6 | 23 | 11 | 8 |
| lmr33630 datasheet symbol + template | 0 / 0 | yes | **0** | **0** | 3 | 9 | 25 | 12 | 11 |
| lmr33630 stock LMR33630ADDA + template | 0 / 0 | yes | 0 | 1 | 1 | 10 | 22 | 11 | 10 |
| lt8640 shipped (Conn_01x22) | 0 / 0 | yes | 0 | 2 | 8 | 11 | 30 | 22 | 15 |
| lt8640 datasheet symbol + template | 0 / 0 | yes | **0** | **1** | **3** | 9 | 27 | 22 | 13 |
| lt8640 Conn_01x22 + template | 0 / 0 | yes | 0 | **11** | 3 | 14 | 30 | 25 | 15 |

Defect kinds by drawing:

* lmr33630:
  * shipped: hard `label_inside_body`.
  * datasheet: soft `label_over_pin_text`, `power_glyph_on_own_net_label`,
    `annotation_crowds_foreign_part`.
  * stock: hard `label_inside_body`.
* lt8640:
  * shipped: hard `label_struck_by_own_wire` ×2.
  * datasheet: hard `wire_along_own_pin` ×1.
  * Conn_01x22 + template: hard `label_struck_by_own_wire` ×5,
    `label_over_annotation` ×2, `power_symbol_inside_body`,
    `label_on_connector_strip`, `wire_along_own_pin`, `wire_through_lead`.

### What the renders show (looked at, beside the figure crops)

Renders are in `kicad_mcp/renders/schematic/2026-12-20/437-datasheet-motifs/`
(gitignored). `<part>_comparison.png` stacks figure, shipped, datasheet and
vendor.

**LMR33630, datasheet symbol.** The IC reads like Figure 9-1:

* VIN, EN, PG and VCC are on the left with the figure's gaps; SW, BOOT and FB
  are on the right; PGND and AGND are at the bottom.
* The input caps are far left, CIN outside CHF. CVCC hangs under VCC.
* CBOOT lies horizontal between BOOT and SW, and L sits on the SW row.
* RFBT over RFBB form a stacked divider, and both COUTs are on the far right.

The connections are where it falls short of the figure:

* VIN, VOUT and FB are joined by **labels**, not the figure's rails. Neither
  input cap has a wire to VIN.
* The FB pin's wire climbs to the divider's midpoint instead of running
  straight. The divider hangs from the SW/VOUT row, and the KiCad resistor is
  shorter than the figure's leads, so its midpoint is far above the FB row.
* Text crowds at the L1 value / R1 refdes ("8uHR1").

**LMR33630, stock symbol.** The same template on LMR33630ADDA reads much the
same: BOOT above SW in the stock symbol still gets CBOOT between them, and L
stays on SW. FB is again a label.

**LT8640, datasheet symbol.** The IC reads like the page-1 figure: EN/UV on
top, VIN1/GND1/PG/SYNC/TR-SS/INTVCC/RT on the left, and
VIN2/GND2/BST/SW/BIAS/FB/GND on the right. The parts follow the figure:

* 4.7 µF at top left, one 1 µF input cap at each of VIN1 and VIN2.
* INTVCC cap and RT resistor horizontal on the left.
* BST cap, L, the 4.7 pF and the divider on the right, then 47 µF. C6 (not in
  the figure) is on the far right.

Again **most connections are labels** (SW, VOUT, FB, BST, RT, INTVCC, VIN).
22 labels against 27 wires: the same label count as the shipped strip sheet.
The BST cap (7.62 mm long) cannot span BST to SW (5.08 mm apart on the
symbol). It crosses the SW row, and the SW wire becomes a label.

**LT8640, Conn_01x22 + template.** Poor.

* The flow survives (inputs left, outputs right), but every pin is on one
  edge of a strip.
* The right-side parts reach their pins through labels and one long VOUT wire
  that runs down and round the page.
* C3 and R3 crowd each other, and labels sit on the strip.
* 11 hard defects, against 2 on the shipped sheet.

One earlier variant of this drawing (before the pin-tip check) was **refused**
by `strict_net_merge`, with GND and SW bonded on one wire component. sch_gd
caught it; it did not ship.

## Reading the numbers (the SR-1637 question)

SR-1637's four-sided synthesized symbols took the shipped sheets from 7 to 42
lethal. Here, **with every part pinned to the template**, the four-sided
datasheet symbols cost nothing lethal. They are at or below the shipped sheets
on lethal + hard:

* LMR33630: 0/0 against 0/1.
* LT8640: 0/1 against 0/2, and soft drops from 8 to 3.

That is not a refutation of SR-1637. Two things differ:

* **The template does the placement.** No motif pose, decap anchor or rail
  merge has to cope with a four-sided body. SR-1637's damage came from those
  actors, assuming strip symbols, placing parts around an unfamiliar body.
  Here they only wire.
* **Two parts are a sample of two.** Both are small regulators with one IC and
  about ten passives.

The cost shows up instead as **connections**. sch_gd's wiring, given pinned
parts, still falls back to labels wherever a straight wire would cross a body
or a lead. That happens often, because a KiCad passive is about three pin
pitches long and the figure's glyph is one. The datasheet drawings keep the
shipped sheets' label count (LMR33630 12 vs 11, LT8640 22 vs 22). The
placement is right; the rails are not drawn.

The vendor-symbol case splits:

* A real vendor symbol whose sides mostly agree (LMR33630ADDA) takes the
  template well: 0/1/1.
* A connector strip (Conn_01x22) does not: 0/11/3. The template keeps the
  flow, but it cannot make a strip read like the figure.

## How general is the extraction

* **Worked on two vendors' house styles with no per-figure tuning** beyond the
  page and region. TI uses stroked plates, pin stubs drawn outside the body,
  open-circle terminals, outlined dots and a symbol-font Ω. ADI uses wires
  under parts and under the body, hidden by paint order (white strokes, the
  body's fill), and arrows for PG/SYNC.
* **Hand-given:** the page and region of the figure. The caption is findable
  by text ("Typical Application", "Example Application Circuit"), but the
  region is not derived.
* **Assumed:** one IC, axis-aligned wires, and two-terminal parts only.
  Diodes, FETs, polarized-cap glyphs, transformers, multi-IC figures, rotated
  pin text and bus notation are all unhandled. A schematic with a crossing
  drawn as a hop would also need work.
* **The weakest link is the pin table:** two regexes, one per vendor style
  (TI's table, ADI's prose). A third vendor would need a third. The
  pin-number cross-check against the fixture and the figure is what makes it
  safe to use. The figure alone gives names, never numbers.
* **Raster figures are out of scope** (they would need image reading through
  the API).

## What landing it in the emitter would take

1. **A symbol source switch:** datasheet-shaped when a vector figure traces
   cleanly and the cross-check passes; otherwise today's rule-based symbol.
   The writer needs a per-pin `hide` and must type stacked duplicates
   `passive`.
2. **The template as a motif.** Its relational form (side, distance-rank, row
   source, orientation, terminal facing) is what transfers across symbols.
   The realiser here is about 150 lines of greedy placement. In the emitter it
   should feed the existing `draw` / pin machinery (#405 already holds pinned
   parts rigid and refuses an unroutable pose), not replace the solve.
3. **Length reconciliation.** A KiCad passive is 7.62 mm pin to pin; the
   figure's parts sit between pins one pitch apart. Either the symbol's pitch
   grows (bigger bodies: 25-36 mm here) or the realiser must route the extra
   length on purpose: a cap spanning BST to SW gets a jog, not a label. This
   is where the remaining labels come from, and it is the next experiment.
4. **The wiring actors**, rail merging and label-at-pin-tip, need to prefer
   the template's straight rails when the template provides them. That is the
   SR-1637 work this PoC sidesteps by pinning everything.
5. **Gates:**
   * the golden harness re-baselines every fixture whose IC gets a datasheet
     symbol;
   * the judge (judge-schematic skill) should compare the datasheet drawing
     against the shipped sheet blind. The internal rulers alone do not show
     whether a reader is helped.
   * the reader-task test (#110 part C) can use these drawings as its
     reference set.

## Not verified

* That the LT8640 PDF is the newest revision: analog.com was unreachable. The
  file is ADI's, by its metadata and content, and its pin functions match the
  fixture's spec, which was verified against the datasheet when it was
  authored.
* Whether the two 1 µF input caps went to the side the board's hot-loop
  placement intends: the fixture's netlist cannot say.
* Any judge or human comparison. These scores are the internal eyeball lens
  only. No API credit was spent.
