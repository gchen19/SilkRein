# Validate-at-scale: motif recogniser on real solar_charger clusters (2026-06-20)

**Task:** greenfield NEXT #3 — run `auto.analyze` + `auto_build` (the netlist-graph
motif recogniser in `experiments/greenfield_sch/auto.py`) on a REAL multi-subsystem board
it was never shaped around, and report the gaps. INVESTIGATION ONLY: no recogniser /
placer / motif / harness code was modified. New scratch script:
`experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py`.

## Board + extraction method

`solar_charger/` is the project's 115-part integration testbed (2 referenced sheets,
custom IC symbols). It ships two artefacts that make a clean cut possible — no hand-built
spec needed, no invented connectivity:

- `extracted_with_purposes.json` — every part (`ref`, `value`, `lib_id`, `footprint`,
  `at_mm`, `rotation_deg`, `purpose`) **plus a full per-sheet `nets` list in the EXACT
  spec shape the recogniser consumes** (`{"name":…, "nodes":[[ref,pin],…]}`). 66 nets/sheet.
- `cluster_assignments.json` — net-affinity cluster ids per ref (the product's own
  clustering: `cluster_u3` = BQ25622 charger, `cluster_u4` = MAX38641 buck, etc.).

**Sub-spec cut** (per cluster): take the cluster's parts; keep each sheet net restricted to
its in-cluster nodes (external nodes dropped; a net reduced to a single in-cluster `(ref,pin)`
survives as an exit port/rail; pure-external nets vanish). Project-local IC symbols
(BQ25622, TPS25810, MAX38641, TPS61235) live in `solar_charger/ul_*/KiCADv6/*.kicad_sym`;
their `(symbol …)` blocks are paren-matched out and preloaded into `_lib_symbols` so the
`SymbolCatalog` resolves real pin numbers/names (BQ25622 = 18 pins, etc.). This is a
**faithful real cut**, not a synthetic fixture.

Three clusters were run: **cluster_u3 (BQ25622 charger, 19 parts)**,
**cluster_u4 (MAX38641 buck, 13 parts)**, **cluster_u5 (TPS25810 USB, 14 parts)**.

---

## Cluster U3 — BQ25622 charger (19 parts, 25 nets after cut)

Parts: U3 (BQ25622, 18-pin) · C4 C5 C6 C7 C8 (caps) · D5 D6 (status LEDs) · L1 (1µH buck
inductor) · R1 R2 R3 R7 R8 R9 R11 R29 R30 (resistors) · J7 (DNP 2-pin).
Anchors (≥3 pins): **U3 only**.

**Recognised:** decap ×4, fb_divider ×1, pullup ×3. **Ports** 11 · **rails** 0 · **NC** 0.

**Unhandled (9):**
| ref | value | reason |
|---|---|---|
| C4 | 47nF | cap with no GND pin, other net not on an anchor (it's the BTST/SW boot cap, IC-pin→IC-pin) |
| D5 | Green LED | `Device:LED (no recogniser)` |
| D6 | Yellow LED | `Device:LED (no recogniser)` |
| J7 | DNP | `Connector_Generic:Conn_01x02 (no recogniser)` |
| L1 | 1µH | `Device:L (no recogniser)` |
| R29 | 470 | resistor `Net-(D5-Pad1)/BQ25622_PG` (not a simple pull) |
| R30 | 470 | resistor `Net-(D6-Pad2)/BQ25622_STAT` (not a simple pull) |
| R7 | 10K | resistor `BQ25622_STAT/+3V0` (not a simple pull) |
| R8 | 100K | resistor `GND/BQ25622_CE` (not a simple pull) |

**Build:** lex **(12, 19, 14, 31)**, 76 defects (lethal incl. inter_net_wire_crossing ×5,
net_merge ×1, power_glyph_on_body ×1, wire_through_foreign_pin ×2).
**ELEC: ok=False, shorts=2, netlist_ok=False** (12 spec partitions vs fragmented emit).
PNG: `renders/solar-u3-bq-20260620-solar-cluster_u3/p.png`.

**Eyeball:** the BQ symbol is single-edge-ish (pins 10–18 stub right as bare ports, pins 1–9
crammed left with the decaps + divider piled on top of each other); L1, R7, R8, D6, R30 are
stranded floating on the left with no placement at all. Unreadable, disconnected.

**Why the LEDs miss** (the headline gap): both D5/D6 are **rail-anode status indicators
driven by an open-drain IC pin** — `+3V0 → D(anode) → D(cathode) → R → IC STAT/PG pin`. The
indicator recogniser hard-requires **GND on one LED pin** (`_is_gnd(na)/_is_gnd(nb)`); here
neither LED pin is GND, so it bails immediately and the LED + its series R both fall through.
Real status LEDs on charger/PMIC parts are almost always this rail-to-opendrain form, not the
GND-cathode form the recogniser knows.

---

## Cluster U4 — MAX38641 buck (13 parts, 9 nets after cut)

Parts: U4 (MAX38641, 6-pin, genuine 2-edge) · C20 C21 C22 C23 (caps) · L3 (2.2µH output
inductor) · R12 R13 (feedback resistors) · TP1 TP3 TP4 TP5 TP6 (test points).
Anchors: **U4 only**.

**Recognised:** decap ×4, gnd ×1, **pullup ×2** (R12, R13). **Ports** 1 · rails 0 · NC 0.

**Unhandled (6):** L3 (`Device:L`), TP1 TP3 TP4 TP5 TP6 (`1-pin passive (not handled)`).

**Build:** lex **(8, 6, 7, 11)**, 32 defects (lethal incl. wire_through_foreign_pin ×3,
wire_through_body ×1, label_anchor_on_foreign_wire ×2). **ELEC: ok=False, shorts=1,
netlist_ok=False** (9 spec partitions → 12 emit partitions).
PNG: `renders/solar-u4-buck-20260620-solar-cluster_u4/p.png`.

**Eyeball:** cleanest of the three geometrically (true left IN/LX/GND, right EN/OUT/RSEL),
BUT the buck output filter is broken: L3 floats unplaced at the top, the output caps
C20–C22 + R13 collide on the right, and the 5 test points scatter as orphans across the
bottom.

**Why the FB "divider" misclassifies** (second headline gap): this isn't a textbook divider.
`R12: pin1→U4.4 (RSEL/NC), pin2→GND` and `R13: pin1→+BATT, pin2→Net-(C23-Pad1)=U4.6`. They
do **not** share a common mid-net on one IC pin, so the `fb_divider` graph query (one mid-net
on exactly one anchor pin + exactly two Rs) correctly rejects them — and the fallback 2-pin
classifier then labels **each as a `pullup`** (R12 a pull-to-GND on RSEL, R13 a pull-from-BATT
on FB). The netlist still fragments because the **output node is split by the unhandled
inductor L3** (LX→L3→OUT) and the output cap C23 shares the FB pin. The recogniser has no
notion of "this IC pin is an output that the inductor + output-caps + feedback tap all hang
off" — i.e. **no switching-regulator output-stage motif**.

---

## Cluster U5 — TPS25810 USB power switch (14 parts, 15 nets after cut)

Parts: U5 (TPS25810, 21-pin, genuine 2-edge) · C11 C12 C16 C17 C18 C19 (caps) · R22 R23 R24
R25 (100K CC/status **pull-up bank**) · R6 (100K 1% sense, IC-pin↔IC-pin) · R27 (470) · TP2.
Anchors: **U5 only**.

**Recognised:** decap ×6, gnd ×2, **pullup ×4** (R22–R25 — the bank IS recognised). **Ports**
6 · **rails** 1 (`U5.15 VBUS`) · **NC** 2.

**Unhandled (3):** R27 (`Net-(D4-Pad2)/TPS25810_FAULT_N` — its other end is the external D4),
R6 (`Net-(R6-Pad1)/Net-(R6-Pad2)` — both ends are bare IC-pin nets, neither rail nor gnd),
TP2 (`1-pin passive`).

**Build:** lex **(0, 17, 9, 23)** — **0 lethal**, the only lethal-free cluster — 49 defects
(HARD incl. label_inside_body ×7, dense_anchor_cluster ×2, wire_through_own_power_body ×3).
**ELEC: ok=False, shorts=0, netlist_ok=False** (15 → 21 emit partitions).
PNG: `renders/solar-u5-usb-20260620-solar-cluster_u5/p.png`.

**Eyeball:** the most legible — decaps fan left, the R22–R25 pull-up bank fans right
(`place_pullup_bank` fired correctly), no wire crossings. But the left decap labels pile onto
the IC pin text (cram), R6 is stranded mid-left, R27 sits orphaned, TP2 floats. Still
electrically wrong because R6/R27 are unplaced/unwired and the bank mid-nets fragment.

---

## PRIORITISED gap list (the deliverable)

Ranked by how often a real cluster hit it × how badly it breaks connectivity.

### P0 — motif classes that are common on real PMIC/charger/buck parts and are entirely missing

1. **Switching-regulator OUTPUT-STAGE motif (inductor + output caps + feedback tap).**
   `Device:L` has **no recogniser at all** — it's the single most damaging miss. On every
   switcher (U3 BQ buck via L1, U4 MAX buck via L3, and the broader board's TPS61235/TPS25810)
   the inductor sits in the power path `SW/LX → L → VOUT`, so leaving it unhandled **fragments
   the output net** and guarantees `netlist_ok=False`. Needed: a motif that recognises
   `IC_SW_pin → inductor → VOUT(rail) ← output-caps ← (and a feedback divider tap)` as ONE
   block and places L + Cout + the FB resistors as the canonical buck output stage. This is
   the highest-leverage addition; it appears on 2 of 3 clusters and is the reason both U3 and
   U4 fail the netlist even though their decaps/pulls placed fine.

2. **Rail-anode / open-drain status-LED indicator** (`rail → LED → R → IC open-drain pin`).
   The existing `indicator` recogniser only handles **GND-cathode** LEDs. Charger/PMIC status
   LEDs (BQ PG/STAT, the D5/D6 here) are driven from a rail through the LED+R into an
   open-drain IC pin — no GND on the LED. Add the rail-anode variant: 2 LEDs + 2 series Rs fell
   through on U3 alone.

3. **Boot-strap / flying cap between two IC pins** (BTST↔SW, charge-pump caps). C4 (`47nF`,
   `BTST`↔`Net-(C4-Pad1)` with L1) is a cap whose **neither pin is GND and whose "other" net
   doesn't land on an anchor** (it lands on the inductor). The decap classifier requires
   GND + an anchor pin, so it's unhandled. Real switchers always have a BTST/boot cap and
   often a charge-pump flying cap; needs an "IC-pin-to-IC-pin cap" recogniser.

### P1 — appendage-classifier blind spots that the 2-pin fallback mishandles

4. **Series / sense resistor between two IC pins** (`IC_pin ↔ R ↔ IC_pin`, neither rail nor
   gnd). R6 (U5, 100K 1% across U5.9↔U5.10) → `not a simple pull` → unhandled. The classifier
   only knows pull-up/down (one end must be rail or gnd). A "series element between two anchor
   pins" appendage (also covers series termination Rs, the R20/R36 22Ω damping Rs the board
   has on SWD) would catch these.

5. **Resistor whose "other" end leaves the cluster** (to an external part, not an anchor pin).
   R29/R30 (U3, to the LED nets), R27 (U5, to external D4) → `not a simple pull` because the
   target isn't an anchor pin in the cut. Two sub-cases: (a) genuinely part of a multi-part
   motif (the LED indicator — fixed by #2); (b) a true exit (the resistor should become a
   stubbed exit port, not "unhandled"). The classifier should distinguish "dangling to an exit
   net" (place as a port-terminated series element) from "I don't understand this".

6. **Resistor to a non-whitelisted named status net mis-counted.** R7 (`+3V0 / BQ25622_STAT`)
   is a real pull-up, but `BQ25622_STAT` after the cut **has no U3 pin on it** (only R30+R7),
   so `anchor_pin_on` returns nothing and it's "not a simple pull". Edge-of-cut artefact, but
   it shows the classifier assumes every pull lands on an anchor pin — internal-net pulls
   (pull between two passives) aren't modelled.

### P2 — spec-shapes / part kinds the pipeline silently drops

7. **1-pin parts: TestPoints and DNP / generic 2-pin connectors.** TP1–TP6 (U4), TP2 (U5)
   are `1-pin passive (not handled)` and J7 (`Conn_01x02 DNP`) is `no recogniser`. They're
   left completely unplaced (floating orphans in all renders). Real boards are littered with
   test points and probe headers; the recogniser needs at least a "tap this net with a TP
   glyph at its source" rule (or an explicit drop-with-reason so they don't silently float).

8. **Single-anchor fold assumption is fine, but multi-IC clusters aren't tested.** All three
   cuts had exactly one anchor IC, so `auto_build` never exercised the multi-anchor path on
   real data. The genuinely interesting real cases (a charger feeding a buck feeding an LDO —
   rail-handoff between U3→U4→U5) were severed by the per-cluster cut. A follow-up should cut a
   **2-IC rail-handoff** span (e.g. U3+U4 sharing +BATT/+VSYS) to test whether the recogniser
   handles inter-anchor rails.

### Cross-cutting observations

- **The decap + pull-up bank recognisers TRANSFER well to real parts.** On U5 the 6 decaps
  and the 4-wide R22–R25 pull-up bank both placed correctly and lethal-free — the pieces the
  recogniser was shaped around generalise. The failures are all **missing motif classes**, not
  regressions in the known ones.
- **Every real cluster failed `netlist_ok`.** Not because the known motifs wire wrong, but
  because the **unhandled parts (inductor, LEDs, sense/series Rs, TPs) leave their nets
  fragmented** — the emit partition has more, smaller nets than the spec. The single biggest
  lever to flip `netlist_ok` is the inductor/output-stage motif (#1): it's on the critical
  power path of two of the three clusters.
- **Geometric legibility scales inversely with anchor pin count / single-edge symbols.** The
  21-pin 2-edge TPS25810 (U5) rendered lethal-free; the 18-pin mostly-single-edge BQ25622 (U3)
  produced 12 lethals. The recogniser's radial-fan placement assumes a multi-edge IC; a real
  part with most pins on one edge (or stubbed as ports) crams the appendages.

## Repro

```
cd ~/SilkRoute/kicad_mcp
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u3 solar-u3-bq-20260620
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u4 solar-u4-buck-20260620
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u5 solar-u5-usb-20260620
```
The script prints the recogniser plan (recognised motif kinds, ports/rails/NC, the full
unhandled table with reasons), then the build lex + full diag defect table + ELEC/netlist
result, and writes the PNG under `renders/<label>-solar-<cluster>/p.png`.
