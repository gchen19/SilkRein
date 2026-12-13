# Next session — DC-DC inductor-bridge aesthetic (+ backlog)

## ✅ PRIMARY ITEM SHIPPED (2026-06-21, commit fc83c25 on greenfield-sch-motifs, UNPUSHED)

The DC-DC inductor TOP-BRIDGE + boost/buck recognition + the `inductor_bridges_sw`
oracle rule are DONE. Renders: `kicad_mcp/renders/schematic/2026-06-21/greenfield-dcdc-bridge/`.

- **Recogniser (auto.py)** now tells boost from buck by the inductor's RAIL-END pin role:
  rail end on VIN → BOOST (the inductor is the INPUT bridge; the OUTPUT is a separate VOUT
  pin with its own caps + FB tap); rail end on VOUT/OUT → BUCK (inductor on the output node).
  This fixed u2, which was mis-read as SW→L→+VSYS and fragmented the real +5V output net.
- **Motif (motifs.py `buck_output_stage`)** draws the inductor HORIZONTAL above the IC, a
  top bridge between the SW pin and the rail pin. Crossing-aware legs: wire straight up when
  clear; the rail end (a named rail the pin also carries) falls back to a glyph tie when
  wiring would cross an appendage; the SW end must wire (private node) and EXTENDS its stub
  past adjacent-row appendage routing to stay crossing-free. On a buck the VOUT pin shares
  its crowded edge with EN/RSEL, so output caps go in a clear lane as standalone rail caps
  (no bus to cross). Cut-SW (u3 BQ) keeps the inline draw — byte-identical.
- **Oracle (oracle.py `inductor_bridges_sw`)** flags a dangling inductor, a rail end that
  isn't a power pin, or an inductor not drawn above the IC body. 0 corpus-wide; verified to
  fire on a moved/disconnected inductor; ratcheted in oracle_floor.py (SEMANTIC FLOOR OK).
- **Scores:** u2 (0,7,6,9)→(0,3,3,6) netlist-whole; u4 (0,2,5,7)→(0,1,5,6) netlist-whole,
  lethal-clean; u3/u5 unchanged. Synthetics unaffected (regulator/powertree/mcu netlist_ok).

**Remaining for this item:** the buck's OUTPUT side is tied by the +3V0 NAME (rail end + OUT
+ caps all labelled) rather than a single wired span, because the MAX38641 symbol buries OUT
under EN. That is faithful + clean but if the EN/RSEL appendages were relocated off the OUT
edge (the clutter item below) the rail end could WIRE to OUT for a one-wire bridge. Nice-to-have.

## ✅ SECONDARY (clutter) — FIRST SLICE SHIPPED (commit 475ea15, UNPUSHED)

The text-label clutter is now MEASURED + RATCHETED and the dominant source reduced:
- **`clutter_floor.py`** (new): serializes each shipped build, runs the production
  eyeball-truth diagnostics, ratchets two aggregates per fixture — `label_on_pin`
  (label_over_pin_text + label_inside_body) and `value_overlap` (annotation_over_annotation
  + annotation_over_foreign_body + label_over_annotation). Debt may only shrink.
- **Bare-port labels grow OUTWARD** (auto.py ports loop): left-edge → justify right + rot
  180 (gold convention), body-aware SLIDE-clear (`_port_label_bbox` vs every foreign body),
  fall back to the at-stub label only if nothing clears — a SOFT at-pin overlap beats a HARD
  label-in-body (caught a soft→hard shift on cramped u3 with the naive always-outward push).
- Results: label_on_pin u2 4→2, u3 9→8, u5 13→5; lex u5 (0,19,8,18)→(0,15,4,17), u2
  (0,3,3,6)→(0,2,2,6), no cluster regresses; synthetics netlist_ok; both floors green.
  Renders `kicad_mcp/renders/schematic/2026-06-21/greenfield-clutter-portlabels/`.

**Clutter slice 2 SHIPPED (commit c251be9):** the buck's at-pin rail glyphs (VOUT-on-OUT,
FB tie, inductor-rail-end label) now sit on a short outboard stub (`_rail_marker_outboard`)
clear of the pin name/number → u4 label_on_pin 4→2, lex (0,1,5,6)→(0,1,3,5).

**Still open in the clutter item (next slices):**
1. **value_overlap** — INVESTIGATED, mostly NOT cleanly sandbox-fixable: the u5/u3 decap-
   column piles are a cap's OWN rail glyph over its OWN reference designator (per-cap field
   placement = serialize/production, gate-train) + neighbour ref/value packing; u3's are
   mostly the UNPLACED floaters (D5/R29/R30, backlog #3). Only the neighbour-packing bits
   yield to a wider column pitch in placer.py. Ratchet (clutter_floor `value_overlap`)
   already tracks it. Lower ROI than it looked.
2. **pullup IO labels — ATTEMPTED, NEGATIVE (commit 9d96c3f), do NOT re-try the perpendicular
   stub.** The IO labels ALREADY grow outward (`_io_label_orient`). The residual is stuck:
   a right-edge signal boxed by its own pull resistor (u5 CC1/CC2, u3 decap labels) grows
   outward INTO the R (HARD label_inside_body), inward into the IC body (also hard), and a
   perpendicular stub either SHORTS (crosses an adjacent pin/wire — measured: u4 shorts 0→1,
   u3 0→3, reverted) or, made crossing-safe, finds NO clear side (byte-identical, zero gain).
   Partly a long-auto-net-name artifact (Net-(U5-Pad11); a real net name is short). i2c/mcu
   grazes are irreducible at-pin anchor overlaps, not worth the showcase byte-stability risk.
   The clutter floor now SPLITS label_in_body (HARD: u3=2, u5=3) vs label_over_pin (SOFT) so
   these are honest, distinct debt. To move the needle, the real lever is the PLACER (give the
   boxed pin's R more standoff / relocate the bank) or shorter net names, not the label.
3. **value_overlap** — mostly serialize field placement (a cap's own glyph over its own ref) +
   u3's unplaced floaters; only neighbour ref/value packing yields to a wider placer column pitch.
4. u3's 5 LETHAL are the unplaced D5/D6 floaters + series-R (backlog #3, see below).

## ✅ BACKLOG #3 (u3 floaters) — METRIC SHIPPED + DIAGNOSED (commits 0993d69, d246cd0)

- **`floating_unplaced_part` oracle rule** (0993d69): tracks every part no recogniser claims
  (it keeps its board position + floats). Synthetics 0; debt u2=1/u3=8/u4=5/u5=3; ratcheted
  in oracle_floor (threaded via `semantic_check(..., unhandled=)`).
- **u3 is DATA-BLOCKED, not recogniser-blocked** (full write-up + renders:
  `design/greenfield/u3_floaters/U3_FLOATERS.md`). Of u3's 8 floaters: D5/R29 (PG status LED)
  is recognisable — a `rail_anode` indicator recogniser + `rail_anode_indicator` motif were
  PROTOTYPED and draw it correctly (PG→R29→D5→+3V0), but placing it adds a lethal+short (it
  collides with the OTHER floaters) so it was REVERTED (u3 kept at baseline). Those others
  (D6/R30/R7/R8) are BLOCKED: U3.STAT=`Net-(U3-Pad10)` and U3.CE=`Net-(U3-Pad14)` are ISOLATED
  single-node nets, while `BQ25622_STAT`/`BQ25622_CE` (carrying R7/R30/R8) are separate nets —
  no IC pin to anchor to. C4=bootstrap (BTST↔SW far apart); J7=DNP.
- **(b) DONE — rail-anode recogniser SHIPPED on a toy** (commit 2d6033d): `build_rail_anode.py`
  (two rail-anode LEDs on a device's PG/STAT pins) forces placement + self-asserts 2 recognised,
  netlist==spec, 0 lethal, 0 unhandled → (0,3,4,5). The recogniser (`auto.py` analyze
  `rail_anode` variant) + motif (`motifs.py rail_anode_indicator`) are live. A
  MEASURE-AND-CHOOSE in `auto_build_best` (rail-anode recognition ON/OFF axis, keep lower lex)
  PLACES it where clean and leaves it FLOATING where it'd crowd co-floaters → u3 stays
  byte-identical at baseline; GND-cathode indicators + all clusters/synthetics unchanged.
- **NEXT for u3 = (a) upstream net reconciliation** (merge U3 pin nets with the `BQ25622_*`
  named nets in the cut/extraction) — unblocks D6/R30/R7/R8 AND lets the now-live rail-anode
  recogniser's measure-and-choose place all 3 status LEDs cleanly.

**Net clutter state after 3 slices:** label_in_body HARD only u3=2/u5=3 (stuck); label_over_pin
SOFT spread thin (irreducible grazes); value_overlap mostly serialize/floaters. The cheap
text-label wins are banked — further progress needs PLACEMENT changes (placer/spread), which
are higher-risk (synthetic showcase) and better paired with the u3 floater placement (backlog #3).

## NEXT: the clutter item above (value_overlap + pullup labels) is the dominant remaining work.

## (shipped) PRIMARY SCOPED ITEM: the DC-DC converter conventional drawing

USER aesthetic (2026-06-21, with the TPS61235P datasheet "Typical Application",
`design/greenfield/refs/tps61235p_typical_application_2026-06-21.png`):

> "SW and VIN/VOUT usually are visually connected with the inductor."

In the conventional DC-DC drawing the switch node and the adjacent power rail are
**bridged by the inductor drawn horizontally across the TOP of the IC**, so the
`SW → L → rail` path reads as ONE clean connection:

- **BOOST** (TPS61235P, u2; ref `refs/tps61235p_typical_application_2026-06-21.png`):
  `VIN → L → SW` — the inductor is on the INPUT side. Input cap C1 on VIN (left), L1
  bridges VIN up-and-over to SW at the top, VOUT + output caps on the right, FB taps VOUT.
- **BUCK** (MAX38641, u4; ref `refs/max38640a_typical_operating_circuit_2026-06-21.png`):
  `LX → L → OUT` — the inductor is on the OUTPUT side, bridging the switch node LX and the
  output OUT across the TOP (the datasheet draws LX top-left, OUT top-right, the 2.2 µH
  spanning between them). Input cap CIN on IN (left), output cap COUT on OUT (right), the
  RSEL/FB divider hangs off OUT. **The SAME rule applies as the boost** (user, 2026-06-21):
  the inductor visually bridges the switch node and its adjacent rail.

The canonical flow, left→right: **input cap → IC → inductor-bridge(top) → output caps →
FB divider**. The inductor is the visual hinge between the switch node and its rail.

### Where the current motif falls short (the work)

`motifs.buck_output_stage` (auto.py recogniser `(4)`) currently:
- draws the inductor HORIZONTAL one gap OUTBOARD of the SW pin → VOUT bus. On u2 this
  lands close (L2 horizontal at top, SW→+VSYS) but the area is CROWDED — the `+5µH`/`+5V`
  rail glyph + C13 value text mash at the inductor's left end, and the output caps
  (C13/C14/C10/C9) fan with overlapping value text.
- does NOT distinguish boost (inductor on VIN side) from buck (inductor on VOUT side):
  for u2 it ran SW→L→+VSYS (treating +VSYS as the output) rather than the boost's
  `VIN→L→SW`. Verify the recognised `sw_net`/`vout_net` against the real topology — the
  inductor's non-SW end should bind to the pin the convention bridges (VIN for boost,
  VOUT for buck), chosen by which of the inductor's two nets lands on an IC power pin.
- the input cap is just a decap on VIN, not drawn as the conventional left-side input
  bulk; FB is a clean rail tap now (good) but the divider (when present) should sit on
  the VOUT side.
- **u4 (buck) specifically** (current render `refs/max38641_u4_current_render_2026-06-21.png`):
  L3 DOES bridge LX→OUT across the top, BUT it's cluttered — R13 (the 10K EN pull-up) is
  routed up and across the top alongside the inductor, and the bridge wires run as long
  verticals up from the side pins (LX on the left edge, OUT on the right). The EN pull-up
  R13 should stay DOWN by the EN pin (left), NOT share the top with the inductor; the
  LX→L→OUT bridge should be the clean, uncluttered top span the datasheet shows. (Note the
  symbol pinout: LX/OUT are on the left/right EDGES here, not the top edge as in the
  datasheet IC — so the bridge legitimately routes up from the sides; keep those legs
  short and keep everything else off the top.)

GOAL: redraw the switching stage as the datasheet layout — input cap left of VIN, the
inductor a clean horizontal bridge at the top between SW and its adjacent rail pin (no
glyph/text pile at its ends), output caps to the right of VOUT, FB/divider tapping VOUT.
Eyeball against the datasheet ref. Gate: netlist == spec, geometric lex no worse, and the
new oracle rule below = 0.

### Oracle hook (encode the aesthetic, don't just eyeball it)

Add a Layer-1 convention rule `inductor_bridges_sw` (oracle.py): a recognised buck_out's
inductor must connect the SW pin to an adjacent POWER pin (VIN/VOUT) drawn as a top
bridge — flag when the inductor is dangling / not bridging / its rail end isn't a power
pin. Then the redraw is VERIFIABLE (the rule → 0), per the proxy-vs-reality discipline.

## ⭐ SECONDARY SCOPED ITEM: clutter / legibility (the dominant remaining geometric debt)

The CONVENTION defects are fixed (decap-on-sense 0, doubled-wire ~0), but the cluster
renders are still visibly BUSY — and that busy-ness IS the remaining HARD/SOFT lex
(u2 (0,**7**,6,9), u5 (0,**19**,8,18), u3 (5,**13**,12,12)). It is NOT one bug; it is a
set of TEXT/LABEL crowding problems the geometric lethal/HARD gate under-counts and the
convention oracle doesn't yet cover:

1. **Value-text overlap** — adjacent caps' value strings collide ("C18F"/"C0SF" where
   C18's "C18" + C19's value mash; "22uF"/"C9"/"22F" on the u2 output bank; the
   `+5µH`/`+5V`/`C13` pile at the u2 inductor end). Refs sub-folder renders show it.
2. **Net-label-on-pin-name overlap** — a stubbed pin's net label drawn ON TOP of the IC's
   own pin-name text (`TPS25810_CHG` over `CHG`/`CHG_HI`/`EN` on u5's right edge,
   `Net-(U3-PadN)` over the BQ pin names). The right-edge port stubs collide with the
   symbol's pin labels.
3. **Appendage packing** — caps/glyphs packed too tight in a column so bodies+value text
   pile (the u5 input-cap column; the u3 cram).

These are LEGIBILITY, distinct from convention. The PRODUCT side already has detectors for
exactly this (`detect_pin_text_pile`, `detect_annotation_stack`, the legibility floor) and
the sandbox diag (`corpus_render.diagnose`) ALREADY runs them — so the data exists; it's
just not gated in the sandbox. WORK: (a) reduce the source — wider appendage pitch / move
value text to the non-colliding side / route port stubs clear of the pin-name band; and
(b) ENCODE it as oracle Layer-1 clutter rules (`value_text_overlap`, `label_over_pin_text`)
so it's tracked + ratcheted like decap-on-sense, not just eyeballed. The inductor-area
clutter (R13/EN on the top, the inductor-end text mash) is one INSTANCE of this — fixing
the DC-DC layout removes that instance; this item is the rest of it corpus-wide.

## CONTEXT — where things stand (all PUSHED on greenfield-sch-motifs, HEAD 481e79b)

The semantic/convention ORACLE is live (oracle.py + oracle_floor.py, runs every build):
- `decap_on_sense_pin` (decap on FB/EN/COMP…; pin_role = name + symbol pin_type) — 0
  corpus-wide after the motif fix (was 3: C14/FB, C23/EN, C12/EN). Decaps now anchor on
  POWER pins (prefer_power); a cap on a control pin → `control_cap` (no rail glyph).
- `doubled_wire` (same-net collinear overlap) — `dedupe_collinear_wires` (contains-only,
  safe) clears u2/u3/u4. The floor measures the SHIPPED build (auto_build_best).

## BACKLOG (rough priority)

1. **DC-DC inductor bridge** (above) — the primary scoped item.
2. **Clutter / legibility** (above) — value-text overlap, net-label-on-pin-name, tight
   packing; the dominant remaining HARD/SOFT. Reduce the source + encode oracle clutter
   rules. (The inductor-area clutter is one instance, fixed by #1.)
3. **U3 floaters** — status LEDs (D5/D6 rail-anode) + series-R (R29/R30/R7/R8) sit
   UNPLACED at spec positions in the BQ cluster = the dominant remaining visual gap. Needs
   the rail-anode status-LED recogniser (logic was built + reverted — placement-bound in
   U3's saturated edge; revisit with the spread) + a series/sense-R recogniser. Add an
   oracle `floating_unplaced_part` rule to track it.
4. **u5 doubled_wire (1, sub-cosmetic)** — column rail drawn as overlapping verticals.
   Needs a `place_decoupling` shared-rail-bus for a column of caps. A post-pass MERGE is
   UNSAFE (extending a wire shorts through foreign pins — proven, breaks 4 synthetics);
   must be a source-level column-bus restructure. Low value (geometric scorer demotes it
   to cosmetic); do only if u5 cleanliness matters.
5. **Oracle Layer-3** — parse the hand schematic DRAWING for per-cap anchor conformance
   (only where the symbol pin_type is insufficient). Corpus-bounded.
6. **More Layer-1 rules** as reviews surface them (input/output cap proximity,
   one-rail-symbol-per-net, rail_glyph_on_non_rail).

## RUN
```
cd ~/SilkRoute/kicad_mcp
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/build_auto.py <fixture> <label>
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/_validate_solar_clusters_2026-06-20.py cluster_u2 <label>   # u2=boost, u4=buck
.venv/bin/python ../../SilkRoute-greenfield/experiments/greenfield_sch/oracle_floor.py                                            # the convention ratchet
```
Latest renders: `kicad_mcp/renders/schematic/2026-06-21/greenfield-oracle-motif-fixes/`.
ALWAYS open the PNG + run the oracle — the geometric lex is blind to convention.
