# Motif family research: RC / RLC passive filters

Research note → sprint backlog for a new family of `sch_gd` schematic-layout
motifs covering passive filters built from R, C, L and ferrite beads:
low-pass, high-pass, pi, T, RC snubber, ferrite-bead supply filter, LC output
filter, and (cascaded) band-pass.

Scope and house rules this note builds on (do **not** re-derive — see
`CLAUDE.md`, `primitive.py`, `registry.py`, `detectors.py`):

- A motif is **recognize-then-draw**. Recognition is **connectivity + role/value
  heuristics, NOT subgraph isomorphism** (explicit design rule, `primitive.py`
  docstring).
- **Tier-A Primitive** (`layer2_templates/`): `detect(ctx)->list[Match]`,
  `emit(match,ctx)->LocalLayout`. Wins *structurally* by overriding part
  positions, drawing its own `wires`, and claiming `handled_nets` so Layer 1's
  generic router skips them. Models to copy: `oscillator.py` (owns wires +
  handled_nets for a small fixed cluster the generic router can't reconstruct)
  and `decoupler.py` (owns *positions only*, lets the power-net router wire the
  rail/GND).
- **Tier-B lever** (`registry.py` `LEVERS` + `detectors.py`): a cheap topology
  *detector* predicate plus a declarative `Lever{rank,trigger,candidates,
  improvement,guard}`. Default-OFF, selector-gated, **byte-identical when not
  triggered**, wins only by strictly improving the serialized
  `(lethal,hard,soft,cosmetic)` lex without regressing a guarded dimension.

### Why these are mostly Tier-A Primitives

A passive filter has a *canonical geometry a good engineer always draws the same
way*: series elements ride the horizontal signal path L→R, shunt elements hang
**down** to a GND symbol at the node between them. The generic cluster placer has
no concept of "signal flow direction" or "shunt-to-ground leg," so it scatters
the R/C/L into a Louvain blob and the router rakes stubs around them — exactly
the failure class the oscillator/decoupler Primitives were created to retire.
Owning the geometry (positions + the short series/shunt wires) is the right
tier for the common cases. Levers are reserved here for the two cases where a
filter is *embedded in a larger IC subsystem* and we only want to nudge, not own
(see LC output filter, §7, and the "embedded filter" note in Risks).

### A shared detection primitive: the 2-pin passive chain walker

Every motif below is a short **chain of 2-pin passives** between a small set of
*terminal nodes* (signal-in, signal-out, GND/return). Build this once and reuse:

```
PASSIVE_REF_PREFIX = {"R","C","L","FB"}            # ferrite beads are FB* or L*
is_2pin_passive(ref) = ref-prefix in PASSIVE_REF_PREFIX and pin_count[ref]==2
                       and symbol_of(ref) in {Device:R, Device:C, Device:L,
                                              Device:C_Polarized, Device:FerriteBead,
                                              Device:L_Ferrite, ... R/C/L_Small ...}
kind(ref)  = "R" | "C" | "L" | "FB"  from the lib_id (NOT the refdes alone —
             a designer may letter a bead "L7"; resolve via symbol_of first,
             refdes second)
nets_of(ref), pin_count[ref]  — already computed the way detectors.py does it
is_ground(net)  = power_symbol_for(net.name) resolves to GND (reuse
                  sch.power_symbols.power_symbol_for, as detectors.py does)
```

A **series element** = a 2-pin passive whose two nets are both *signal* nets
(neither is GND). A **shunt element** = a 2-pin passive with exactly one pin on a
signal node and the other on GND (or a rail). This single distinction drives
every recognizer. Degenerate guard shared by all: a passive is only "in a filter"
if its `role == "filter"` **or** it forms a clean series/shunt chain between
nodes that have no *other* high-pin-count consumer hijacking the node (so a decap
on a chip pin doesn't get swept into a "filter").

---

## Ranked motifs

Ranked by frequency-of-appearance × layout-value in the kinds of mixed-signal
power+MCU boards this system targets (solar_charger-class designs).

| # | Motif | Tier | Why it ranks here |
|---|-------|------|-------------------|
| 1 | Ferrite-bead + cap supply filter (π) | Primitive | On nearly every analog/ADC/PLL supply rail |
| 2 | RC low-pass (1st-order) | Primitive | Ubiquitous: ADC AAF, EN/RESET de-bounce, sensor conditioning |
| 3 | RC high-pass / AC-coupling | Primitive | Series cap on every AC-coupled input |
| 4 | RC snubber | Primitive | Every switch node / relay / FET drain in power designs |
| 5 | LC output filter | Primitive (gated) | Post-regulator ripple, class-D out — overlaps buck motif |
| 6 | Pi filter (C–L–C) | Primitive | RF/EMI supply & signal; generalizes #1 |
| 7 | T filter (L–C–L / R–C–R) | Primitive | EMI/RFI, attenuators; less common |
| 8 | Band-pass (cascaded HP→LP) | Composite | Rare in these boards; compose #2+#3 |

---

## 1. Ferrite-bead + cap supply filter (π LC) — *highest value*

**Variants / when it appears.** A ferrite bead (or small inductor) in series on a
supply rail with a bypass cap on each side to GND — the canonical "quiet rail"
filter feeding an analog/ADC/PLL/VCO/RF supply pin. This is **the** most common
passive-filter motif on a mixed-signal board: every datasheet that has an
`AVDD`/`DVDD`/`VDDA` pin recommends one (Analog Devices AN-1368 treats the bead +
decoupling cap as a deliberate low-pass network, not just a "bead"). Variants:
single output cap (FB + one C), bead + bulk||MLCC pair, or a true 3-element π
(input C, bead, output C).

**Recognizer.**
- Find a **series bead/inductor** `FB`: a 2-pin `Device:FerriteBead`/`L_Ferrite`
  (or refdes `FB*`) whose two nets are `RAIL_IN` and `RAIL_OUT`, **both non-GND
  power-ish rails** (`power_symbol_for` resolves either to a supply, or the net
  fans to a `power_out`/PWR_FLAG, or the net name matches `*VDD*|*VCC*|*AVDD*|
  *VDDA*|*VREF*|*+nV*`).
- On `RAIL_OUT`, require **≥1 shunt cap** to GND (a 2-pin `Device:C` with one pin
  on `RAIL_OUT`, the other on a GND net). Optionally a second shunt cap on
  `RAIL_IN` (→ full π).
- The motif's terminal set = `{RAIL_IN, RAIL_OUT, GND}`. Member refs = the bead +
  the 1–2 shunt caps.

**Not-false-trigger.** (a) A plain decoupling cap on a rail with **no series
bead** is *not* this motif — it belongs to the decoupler Primitive; require the
series bead/L. (b) Don't claim the bead if its "output" rail has a high-pin IC
*and no shunt cap* — that's just a series bead with no filter cap (still
draw-able, but downgrade to bare-series, §6 note). (c) If `RAIL_OUT` is a
*regulator output* with a big inductor it's an LC output filter (§5), not a bead
π — disambiguate by `kind(series)=="FB"` or small-L (value < ~10 µH) vs a
power inductor (value ≥ ~1 µH and refdes on a switch node). (d) value/role:
prefer `role=="filter"` on the bead when the spec author set it.

**Idiomatic KiCad drawing.** Bead horizontal in the rail, signal L→R; both caps
hang **down** to a shared GND symbol; output cap nearest the consumer. Rail label
in/out as wire or label per the generic wire-vs-label call; GND handed to the
power router (like the decoupler).

```
   RAIL_IN ──┬──[ FB1 ]──┬── RAIL_OUT  →  (to AVDD pin)
             │           │
            === C1      === C2
             │           │
            GND         GND
```

**Symbol requirements.** All stock: `Device:FerriteBead` (preferred) or
`Device:L_Ferrite` / `Device:L`; `Device:C` (or `C_Small`). Polarized bulk cap →
`Device:C_Polarized`. No custom symbols. ⚠ Verify the bead lib_id against the
*installed* KiCad: the Device lib historically shipped both `Ferrite_Bead` /
`Ferrite_Bead_Small` (underscore) and `FerriteBead` / `FerriteBead_Small`
(camelCase); KiCad has been consolidating naming
([kicad-symbols SR-861](https://github.com/KiCad/kicad-symbols/issues/861),
[Device library](https://kicad.github.io/symbols/Device.html)). Resolve via the
catalog, don't hardcode one spelling.

**Tier: Primitive.** Like the decoupler, emit **positions + the short series wire
+ the two shunt stubs**, and `handled_nets = {RAIL_IN, RAIL_OUT}` (NOT GND — let
the power router drop GND symbols, matching `decoupler.py`'s "connects through
the power net" pattern). It owns the bead-between-two-caps geometry the generic
placer can't reconstruct.

**Minimal fixture sketch** (`ferrite_bead_supply_filter/spec.json`):
```json
{ "parts": [
  { "ref":"U1","value":"ADC","symbol":"Connector_Generic:Conn_01x08",
    "footprint":"SOIC-8","subsystem":"adc","at_mm":[120,90],
    "purpose":"AVDD on pin 1, GND pin 8" },
  { "ref":"FB1","value":"600R@100MHz","symbol":"Device:FerriteBead",
    "footprint":"0603","subsystem":"adc","role":"filter","at_mm":[100,90] },
  { "ref":"C1","value":"1uF","symbol":"Device:C","footprint":"0402",
    "subsystem":"adc","role":"filter","at_mm":[95,95] },
  { "ref":"C2","value":"100nF","symbol":"Device:C","footprint":"0402",
    "subsystem":"adc","role":"filter","at_mm":[110,95] } ],
  "nets": [
    { "name":"+3V3",  "nodes":[["FB1","1"],["C1","1"]] },
    { "name":"AVDD",  "nodes":[["FB1","2"],["C2","1"],["U1","1"]] },
    { "name":"GND",   "nodes":[["C1","2"],["C2","2"],["U1","8"]] } ] }
```

**Risk / deps / open Qs.** Overlaps the decoupler Primitive on the *output* cap
(C2 is both "the π output cap" and "U1's AVDD decoupler"). Decide ownership:
recommend the bead Primitive claims C2's *position* when the bead is present, and
adds C2 to `exclude_decaps` (the `TemplateContext.exclude_decaps` hook already
exists for exactly this Scope-E hand-off — see `decoupler.py`). Open: how to read
the bead's series-vs-shunt nature when the author labels it `L7` with a generic
`Device:L` — rely on `role=="filter"` + "both nets are rails" rather than refdes.

---

## 2. RC low-pass (first-order) — *highest frequency of all*

**Variants / when it appears.** Series R, shunt C to GND between an input signal
node and an output node. Appears as: ADC anti-alias / input RC, sensor signal
conditioning, EN/RESET/PG slow-start de-bounce, PWM-to-analog reconstruction,
reference-pin filtering. Variant: **RL low-pass** (series L, shunt nothing /
series L with load) — rarer, same skeleton with L in place of R
([electronics-tutorials filter_2](https://www.electronics-tutorials.ws/filter/filter_2.html)).

**Recognizer.** Over the chain walker:
- A **series R**: 2-pin `Device:R` on two signal nets `A` (input) and `MID`.
- A **shunt C**: 2-pin `Device:C`, one pin on `MID`, other pin on GND.
- `MID` is the shared node: its members are exactly `{R, C, (optional one
  downstream consumer pin)}`. Terminal set `{A, MID(=OUT), GND}`.
- Direction: input = the net on R's *other* side that is a port/source or a
  higher-fanout net; output = `MID`. If both sides are interior, pick input =
  the side nearer a driver/port (reuse the port detector's notion of source).

**Not-false-trigger.** (a) The series R must **not** be a pull-up/pull-down: a
pull-up has its non-signal net on a *rail*, and its signal net usually has an IC
pin but no shunt cap — require the shunt **C-to-GND** to exist. (b) The shunt C
must not be a decap: a decap's signal-side net is a *rail*; here `MID` is a
*signal* net (not power_symbol-resolvable). (c) An RC where the "C" is actually
two decaps on a rail is the supply-filter case, not a signal low-pass — gate on
`MID` being non-power. (d) If `MID` also hosts a series R onward (R–C–R) it's a
T/π chain (§6/§7), recognize the longer chain first (run longer-chain Primitives
before this one, or have this one bail when `MID` has a second series element).

**Idiomatic KiCad drawing.** R horizontal, signal L→R; C hangs **down** from the
R→OUT node to a GND symbol directly below; OUT continues right (wire or label).
This is the textbook layout (
[electronics-tutorials filter_2](https://www.electronics-tutorials.ws/filter/filter_2.html),
[Knowles filter basics](https://blog.knowlescapacitors.com/blog/filter-basics-part-2-designing-basic-filter-circuits)).

```
   IN ──[ R1 ]──┬── OUT  →
                │
               === C1
                │
               GND
```

**Symbol requirements.** Stock: `Device:R` (or `R_Small`), `Device:C`. RL
variant: `Device:L`. None custom.

**Tier: Primitive.** Emit R+C positions, the series wire `IN→R→MID`, the shunt
stub `MID→C`, and `handled_nets = {MID}` (the short internal node). Leave `IN`
and `OUT`/`MID`-as-output to the generic wire-vs-label call if they're ports; let
the power router own GND. Small, deterministic, exactly the oscillator pattern at
lower complexity.

**Minimal fixture** (`rc_lowpass/spec.json`): a `V_IN` port → `R1` → `OUT` node
with `C1` to GND and one downstream `U1` pin on `OUT`.
```json
"parts":[
 {"ref":"R1","value":"1k","symbol":"Device:R","footprint":"0402","role":"filter","at_mm":[100,90],"rotation_deg":90},
 {"ref":"C1","value":"100nF","symbol":"Device:C","footprint":"0402","role":"filter","at_mm":[110,95]},
 {"ref":"U1","value":"ADC","symbol":"Connector_Generic:Conn_01x08","footprint":"SOIC-8","at_mm":[125,90]}],
"nets":[
 {"name":"V_IN","nodes":[["R1","1"]]},
 {"name":"AIN","nodes":[["R1","2"],["C1","1"],["U1","1"]]},
 {"name":"GND","nodes":[["C1","2"],["U1","8"]]}]
```

**Risk / deps / open Qs.** The single biggest false-trigger risk is the
pull-up-with-bypass-cap pattern (R to rail + C to GND on the same pin — a
referenced-pin RC, *not* a signal low-pass). The non-power `MID` test handles it,
but write that test as an explicit guard test. Open: do we want this Primitive to
also recognize the *two-pole* (R–C–R–C ladder) by chaining instances, or keep it
strictly first-order and let §6/§7 own multi-element? Recommend: first-order only;
longer chains are their own motif.

---

## 3. RC high-pass / AC-coupling — *very common as a series cap*

**Variants / when it appears.** Series **C**, shunt **R** to GND (or to a bias
rail) — the dual of §2. Two real-world flavors: (i) true high-pass with R to GND;
(ii) **AC-coupling cap** with a bias divider / R to a mid-rail (very common on
audio, comparator, and high-speed-link inputs). The series-cap-then-shunt-R
topology is the canonical high-pass (
[electronics-tutorials filter_2](https://www.electronics-tutorials.ws/filter/filter_2.html)).

**Recognizer.** Mirror of §2 with R/C swapped:
- **Series C**: 2-pin `Device:C` on two signal nets `A` and `MID` (neither GND).
- **Shunt R**: 2-pin `Device:R`, one pin on `MID`, other on GND **or a bias
  rail**.
- Terminal set `{A(IN), MID(OUT), GND/BIAS}`.

**Not-false-trigger.** (a) The series C must straddle **two signal nets** — a C
with one pin on a rail is a decap, not a coupling cap. This is the key separator
(decaps have a power net on one pin; coupling caps don't). (b) The shunt R must
not be a feedback divider tap (those bleed to a rail *and* sit on a high-pin IC FB
pin → that's `_has_fb_divider`, §detectors). Distinguish: high-pass shunt R's
top net is a plain signal node, not an IC FB/EN pin with a second divider R.
(c) AC-coupling-into-a-divider: if `MID` has **two** Rs (to rail and to GND)
that's a biased AC-couple — still this motif, draw both shunt legs.

**Idiomatic KiCad drawing.** C horizontal in the signal path; R hangs down from
the C→OUT node to GND (or up to a bias rail for the biased variant). Signal L→R.

```
   IN ──[ C1 ]──┬── OUT  →
                │
              [ R1 ]
                │
               GND
```

**Symbol requirements.** Stock `Device:C`, `Device:R`. Polarized AC-couple →
`Device:C_Polarized` (note polarity orientation in `emit`). None custom.

**Tier: Primitive.** Same shape as §2; emit positions + series wire + shunt leg,
`handled_nets={MID}`. Consider implementing §2 and §3 as **one parameterized
`RcFirstOrderPrimitive`** that branches on which element is series — the detect
logic is symmetric and they'll never both claim the same chain.

**Minimal fixture** (`rc_highpass/spec.json`): `V_IN` → `C1` → `OUT`; `R1` from
`OUT` to GND; `U1` comparator pin on `OUT`.

**Risk / deps / open Qs.** Biggest risk = colliding with the FB-divider detector
(`_has_fb_divider`) and with decap detection. Both are already-shipped predicates;
write cross-exclusion tests against `regulator_with_fb_and_indicator` and the
decap fixtures so this motif is a **no-op** there. Open: should the biased
AC-couple (R-to-rail + R-to-GND at the cap node) draw the divider with the
existing fb/divider machinery instead? Recommend yes — detect the coupling C,
then *delegate* the divider node to whatever owns dividers, to avoid two motifs
fighting over the node.

---

## 4. RC snubber — *every switch node in a power design*

**Variants / when it appears.** A series **R+C pair** placed **across** a
switching node — MOSFET drain-source, transformer secondary, relay/inductor
coil, or a rectifier — to damp ringing. Universal in switching converters and
relay drivers (
[Cadence RC snubbers](https://resources.pcb.cadence.com/blog/rc-snubbers-and-rcd-clamps-for-isolated-dc-dc-converters),
[ROHM snubber app note](https://fscdn.rohm.com/en/products/databook/applinote/discrete/sic/mosfet/sic-mos_snubber_circuit_design_an-e.pdf)).
Variants: R+C to GND/return (most common on a buck SW node), R+C directly
across two device terminals (drain↔source), and the RCD clamp (adds a diode —
treat as a separate motif, out of this family's scope).

**Recognizer.** This is a **series pair to a reference**, not an in-line filter:
- Two 2-pin passives, one `R` one `C`, **sharing a private interior net** `J`
  whose members are exactly `{R, C}` (nothing else hangs on `J` — that's the
  snubber's defining shape).
- The free end of one (canonically the C) is on GND/return; the free end of the
  other (the R) is on a **switch node** `SW` (a net that also touches a FET
  drain / inductor / SW pin of a regulator — high di/dt node). Either order
  (R-top or C-top) occurs; accept both, prefer R on the live node, C on GND.
- Terminal set `{SW, GND}`; member refs `{R, C}`; `J` is fully internal.

**Not-false-trigger.** (a) The private 2-member junction `J={R,C}` is the strong
signal — a series R+C with *anything else* on the middle node is probably a real
filter chain, not a snubber. (b) Distinguish from an RC low-pass (§2): a snubber's
**both** outer nets are "across" the same subsystem (SW and its own GND return),
there is no *through* signal — the C end is GND, not an OUT consumer. Practically:
snubber ⇒ one outer net is GND **and** the other outer net is a switch/power node
(not a quiet signal). (c) Don't grab a bulk R+C that happens to share a node but
where the C is really a decap (C's far net is a rail, not the live SW node).

**Idiomatic KiCad drawing.** Drawn as a **vertical leg** dropping from the switch
node to GND: R on top, C below (or per polarity), tight against the device. The
whole pair reads as one shunt branch off `SW`. Min-loop-area is a *PCB* concern;
on the schematic the convention is simply the compact vertical R-over-C leg
beside the switching device.

```
        SW ●  (FET drain / regulator SW pin)
           │
         [ R1 ]
           │
          === C1
           │
          GND
```

**Symbol requirements.** Stock `Device:R`, `Device:C`. None custom.

**Tier: Primitive.** Emit the two positions stacked vertically under `SW`, the
internal wire `R–J–C`, the `SW→R` stub, and `handled_nets={J}` (the private
node). Hand GND and the `SW` tie-in to their owners. The vertical-leg geometry is
something the generic placer will never produce, so Primitive is correct.

**Minimal fixture** (`rc_snubber/spec.json`): a FET `Q1` (drain on `SW`), `L1`
inductor on `SW`, and `R1`/`C1` snubber from `SW` to `GND` with private junction.
```json
"nets":[
 {"name":"SW","nodes":[["Q1","2"],["L1","1"],["R1","1"]]},
 {"name":"SNUB_J","nodes":[["R1","2"],["C1","1"]]},
 {"name":"GND","nodes":[["C1","2"],["Q1","3"]]}]
```

**Risk / deps / open Qs.** Need a reliable "is `SW` a switch node?" test without
isomorphism. Heuristic: `SW` touches a transistor (`_is_transistor_ref`, already
in `_util.py`) **or** a part with refdes `L*` **or** a regulator `SW`/`LX` pin
(by pin name from the catalog). Open: the across-device (drain↔source, no GND)
variant has *two non-GND* outer nets — recognizer must allow "outer net = source
net that is also GND-ish" since source is often GND anyway. Start with the
SW-to-GND variant (covers the buck case, the most common) and defer drain↔source.

---

## 5. LC output filter — *post-regulator ripple* (gated)

**Variants / when it appears.** Series **L** from a switch node to the output
rail, shunt **C** (often a bank) from the output to GND — the buck/boost output
stage, and standalone post-regulator LC ripple filters / class-D output filters.
Extremely common, but **frequently part of a larger regulator subsystem** already
owned by other placement logic, which is why it's gated.

**Recognizer.**
- **Series L**: 2-pin `Device:L` (power inductor — value ≥ ~1 µH, or refdes `L*`
  on a switch node) between `SW` and `VOUT`.
- **Shunt C bank**: ≥1 `Device:C`/`C_Polarized` from `VOUT` to GND.
- Terminal set `{SW, VOUT, GND}`.

**Not-false-trigger.** (a) The decisive separation from a ferrite-bead π (§1):
`kind(series)=="L"` **and** large value / switch-node input vs `kind=="FB"` /
small bead. (b) The decisive separation from owning the *whole regulator*: if `SW`
is a regulator IC's `SW`/`LX` pin, the inductor + output caps are usually part of
that IC's subsystem cluster — **do not** rip them out into a standalone Primitive;
that fights the regulator placement. Gate on: fire only when the L/C are **not**
already inside a recognized regulator subsystem (no high-pin regulator on `SW`),
i.e. a *standalone* LC filter.

**Idiomatic KiCad drawing.** L horizontal SW→VOUT, output cap bank hanging down to
GND at VOUT. Same skeleton as §1 with an inductor.

```
   SW ──[ L1 ]──┬── VOUT  →
                │
           === C1 (||C2…)
                │
               GND
```

**Symbol requirements.** `Device:L` (power inductor), `Device:C` /
`Device:C_Polarized`. None custom.

**Tier: Primitive, but selector-gated like a lever in spirit.** Recommend a
Primitive whose `detect` returns **nothing** when `SW` belongs to a regulator IC
subsystem (cheap pin-name / high-pin-neighbor check), so it only owns *standalone*
LC filters and never destabilizes the buck/boost fixtures (`tps*`, `lmr33630`,
`lt8640`, …). If even that proves too entangled in practice, demote to a **Tier-B
lever** that only nudges the L+C into the SW→VOUT line and improves the serialized
lex without regressing — the registry's byte-identical-when-off contract is the
safety net for a motif this likely to overlap existing regulator layouts.

**Minimal fixture** (`lc_output_filter/spec.json`): a non-IC `SW` source (e.g. a
class-D half-bridge stand-in) → `L1` → `VOUT` with `C1`/`C2` to GND. Deliberately
**no** regulator IC, to exercise the standalone path.

**Risk / deps / open Qs.** Highest overlap risk in the family. **Validate against
every `tps*`/`lmr*`/`lt*` regulator fixture that it is a strict no-op** before
shipping (the gate train + golden corpus is the check). Open Q: is "standalone LC
filter with no controller IC" common enough in this board class to justify a
Primitive at all, or should §5 ship only as the lever variant? Recommend: lever
variant first (low risk), promote to Primitive only if a real standalone fixture
demands the full geometry.

---

## 6. Pi filter (C–L–C / C–FB–C) — *generalizes #1*

**Variants / when it appears.** Three-element **shunt-series-shunt**: input shunt
C, series L or ferrite bead, output shunt C. The general π is the parent of the
ferrite-bead supply filter (§1, which is a π with a bead). Used for stronger
supply filtering and RF/EMI (3rd-order, ~stronger rolloff;
[Cadence pi filter](https://resources.pcb.cadence.com/blog/2020-passive-pi-filter-design-and-simulation),
[Altium pi filter](https://resources.altium.com/p/pi-filter-circuit-design-formulas-and-calculator)).
A π has "one component between input and output, a second from input to ground,
and a third from output to ground" (Cadence).

**Recognizer.** Superset of §1:
- A **series element** `X` (L/FB, sometimes R for a damped π) on `IN`↔`OUT`.
- A **shunt C on `IN`** to GND **and** a **shunt C on `OUT`** to GND.
- Terminal set `{IN, OUT, GND}`; members `{X, Cin, Cout}`.

**Not-false-trigger.** (a) If only the *output* has a shunt cap → it's §1
(bead+cap) / §5 (LC), not a full π; the **two** shunt caps (one each side) are the
π signature. (b) Don't merge two unrelated decaps that happen to be on `IN` and
`OUT` of an unrelated series part — require both shunt caps to be small signal/HF
caps on a node whose only non-cap members are the series element (and at most one
consumer).

**Idiomatic KiCad drawing.** Series element horizontal; a shunt cap leg down to
GND at **each** end. Symmetric "π" shape — the two vertical cap legs are the two
verticals of the letter, the series element is the bar.

```
   IN ──┬──[ L1/FB1 ]──┬── OUT  →
        │              │
      === Cin        === Cout
        │              │
       GND            GND
```

**Symbol requirements.** `Device:L` / `Device:FerriteBead` / `Device:R` (damped),
`Device:C` ×2. None custom.

**Tier: Primitive.** Implement §1 and §6 as **one `PiFilterPrimitive`** that
emits 1 or 2 shunt legs depending on how many shunt caps it finds (§1 = the
1-output-cap special case). `handled_nets={IN,OUT}`, GND to the power router.
Cleanly subsumes §1's geometry; ship them together.

**Minimal fixture** (`pi_filter/spec.json`): `RF_IN` → `Cin` to GND, `L1` to
`RF_OUT`, `Cout` to GND, consumer on `RF_OUT`.

**Risk / deps / open Qs.** Shares all of §1's decoupler-overlap concerns on
*both* end caps now. Use `exclude_decaps` for both Cin and Cout. Open: ordering
vs §1 — register §6 (full π) to detect first and §1 to fire only when exactly one
shunt cap exists, or fold both into one Primitive (recommended) so there's no
ordering question.

---

## 7. T filter (L–C–L / R–C–R) — *EMI / attenuator*

**Variants / when it appears.** Three-element **series-shunt-series**: two series
elements with a single shunt to GND at the middle node. L–C–L (EMI low-pass),
R–C–R (RC attenuator/filter), or R–L–R. Less common than π on these boards but
shows up on noisy interfaces and as a balanced attenuator. The π/T pairing is the
standard "three-element ladder" dichotomy (
[Cadence pi filter](https://resources.pcb.cadence.com/blog/2020-passive-pi-filter-design-and-simulation)).

**Recognizer.**
- Two **series elements** `X1` (`IN`↔`MID`) and `X2` (`MID`↔`OUT`), same kind
  ideally (L/L or R/R) but allow mixed.
- One **shunt element** (`C`, sometimes L) from `MID` to GND.
- `MID` members = exactly `{X1, X2, shunt}`. Terminal set `{IN, MID(internal),
  OUT, GND}`.

**Not-false-trigger.** (a) `MID` must have **no** consumer IC pin — a consumer on
`MID` means it's two cascaded first-order sections feeding a load, not a clean T.
(b) Disambiguate from a snubber (§4): a snubber's middle node is private with the
two outer ends being SW/GND; a T's outer ends are both *signal* (IN and OUT).
(c) An R–C with a *third* series R is a T; recognize it before the §2 low-pass
claims the first R–C (run longer-chain motifs first, or have §2 bail when its
`MID` has a second series element — already noted in §2).

**Idiomatic KiCad drawing.** Two series elements in line, one shunt leg down to
GND at the midpoint — the "T" shape (horizontal bar = the two series elements,
vertical stem = the shunt).

```
   IN ──[ L1 ]──┬──[ L2 ]── OUT  →
                │
              === C1
                │
               GND
```

**Symbol requirements.** `Device:L` ×2 (or `Device:R`), `Device:C`. None custom.

**Tier: Primitive.** Emit three positions in the T arrangement, the two series
wires, the shunt leg; `handled_nets={IN,MID,OUT}`. Lower priority than π — fewer
real instances — but the geometry is a near-clone of §6 so the incremental cost
is small once the chain walker + shunt-leg emitter exist.

**Minimal fixture** (`t_filter/spec.json`): `IN`→`L1`→`MID`→`L2`→`OUT`, `C1` from
`MID` to GND, consumer on `OUT` only.

**Risk / deps / open Qs.** Ordering against §2 is the main hazard (resolve via
"recognize longest chain first"). Open: balanced/differential T (two stems) — out
of scope for v1.

---

## 8. Band-pass (cascaded HP→LP) — *rare here; compose*

**Variants / when it appears.** Passive RC band-pass = a high-pass section (§3)
followed by a low-pass section (§2): series C, shunt R, series R, shunt C. Or a
series-LC resonant band-pass (
[electronics-tutorials filter_4](https://www.electronics-tutorials.ws/filter/filter_4.html),
[AllAboutCircuits resonant filters](https://www.allaboutcircuits.com/textbook/alternating-current/chpt-8/resonant-filters/)).
Uncommon on power/MCU boards; included for completeness.

**Recognizer.** Don't build a bespoke isomorphism. Detect a **chain of two
first-order sections sharing a mid node**: §3 (high-pass) whose OUT is the IN of a
§2 (low-pass). I.e. run the chain walker, find `C(series)→[node R-to-GND]→
R(series)→[node C-to-GND]`. Terminal set `{IN, MID1, MID2(OUT), GND}`.

**Not-false-trigger.** Require *both* shunt elements present and the alternation
C-series / R-series / R-series / C-series (or the LC-resonant pair); two random
cascaded sections without the band-pass alternation are just two filters — fine to
draw them as two §2/§3 instances rather than forcing a "band-pass" label.

**Idiomatic KiCad drawing.** Two cascaded sections L→R, each shunt leg down to
GND; no special grouping beyond clean left-to-right flow.

```
   IN ─[C1]─┬─[R2]─┬─ OUT  →
            │      │
          [R1]   ==C2
            │      │
           GND    GND
```

**Symbol requirements.** `Device:R`, `Device:C` (LC variant adds `Device:L`).
None custom.

**Tier: Composite / two Primitives.** Recommend **not** writing a dedicated
band-pass Primitive first. Let the §2 + §3 Primitives each claim their section;
the L→R flow constraints they emit will naturally line the cascade up. Only add a
band-pass Primitive if reviewers want the two sections visually bracketed as one
labeled block. The LC series-resonant variant *would* need its own small Primitive
(series L+C in line, then shunt to load) — defer until a fixture needs it.

**Minimal fixture** (`rc_bandpass/spec.json`): chain `V_IN`→`C1`→`MID1`(`R1` to
GND)→`R2`→`OUT`(`C2` to GND)→consumer.

**Risk / deps / open Qs.** Mostly a question of *labeling*, not geometry —
geometry falls out of §2/§3. Open: is band-pass worth any bespoke code in this
board class? Likely no for v1; ship §2/§3 and revisit.

---

## Cross-cutting implementation notes (sprint kickoff)

1. **Build the chain walker first** as a shared helper (the §"2-pin passive chain
   walker" above), with `kind()` resolved from `symbol_of` (lib_id), then refdes.
   Every motif §1–§8 consumes it. Put it next to `decoupler_snap`'s net helpers
   so it reuses `_pin_count_per_ref` / `nets_of` / `power_symbol_for`.

2. **One Primitive, several shapes.** Recommended consolidation to cut code and
   ordering bugs:
   - `RcFirstOrderPrimitive` → §2 + §3 (series R/shunt C vs series C/shunt R).
   - `PiFilterPrimitive` → §1 + §6 (1 or 2 shunt caps; bead = the FB special case).
   - `TFilterPrimitive` → §7.
   - `RcSnubberPrimitive` → §4.
   - LC output filter §5 → start as a **lever**, promote later.
   - Band-pass §8 → emergent from §2+§3; no new code v1.

3. **`handled_nets` discipline (the key correctness contract).** Claim only the
   *internal* signal nodes you actually wire (`MID`, snubber `J`, π `IN`/`OUT`).
   **Never** claim GND — hand it to the power-symbol router, exactly as
   `decoupler.py` does ("connects through the power net … emits only POSITIONS").
   This keeps GND-symbol placement and PWR_FLAG logic centralized and avoids
   `power_pin_not_driven` ERC regressions.

4. **Shunt-leg emitter is the reusable geometry.** "Drop a 2-pin part vertically
   from a node to a GND symbol" recurs in §1,2,3,4,5,6,7. Factor it: given a node
   world-xy, an outward (downward) unit, and the part, return its `(xy, rot)` +
   the stub `WireSeg` + a `PowerSym` request. Mirror the oscillator's `PinFrame`
   (origin/outward/tangent) basis-transform approach (`ir.py`).

5. **Orientation = signal flow.** Series passives rotate to horizontal (rot 90°
   on `Device:R`/`C` puts pins L/R per KiCad convention — confirm against the
   catalog, like `crystal_load_caps` uses `rotation_deg:90`). Shunt passives stay
   vertical, GND pin down. Encode the L→R intent as `SepConstraint`s
   (`ir.LayoutPlan.flow_constraints`) so the placer respects flow even outside the
   motif's owned region.

6. **`role=="filter"` is a gift — use it but don't require it.** The spec `role`
   enum already includes `"filter"`. Prefer it as a strong positive signal
   (raises confidence, lets you relax connectivity heuristics) but keep every
   recognizer working on connectivity alone, since hand/auto specs won't always
   set it (the system's stated heuristic-not-isomorphism rule).

7. **Regression gating.** Every new Primitive must be a **strict no-op** on the
   existing `hand_authored_references` corpus until a filter fixture is added —
   run `kicad_mcp/scripts/sch_gd_gate_train.sh` (golden/byte-identity is the
   lock). The highest-overlap motifs to prove no-op: §1/§6 vs the **decap**
   fixtures (`mcu_decoupling_congestion`, `mcu_quad_decoupling`,
   `dual_ldo_power_tree`), §3 vs `regulator_with_fb_and_indicator` (FB divider),
   and §5 vs every `tps*`/`lmr*`/`lt*` regulator. Add new fixtures under
   `tests/datasets/hand_authored_references/` following the existing JSON shape.

8. **Symbol lib_id verification.** All passives are stock (`Device:R`,
   `Device:C`, `Device:C_Polarized`, `Device:L`, `Device:L_Ferrite`,
   `Device:FerriteBead`/`Device:Ferrite_Bead`). The **only** open symbol question
   is the ferrite-bead spelling (camelCase vs underscore varies by KiCad version —
   [kicad-symbols SR-861](https://github.com/KiCad/kicad-symbols/issues/861)).
   Resolve via the catalog at detect time; no `.kicad_sym` synthesis needed for
   this entire family.

---

## Sources

- [Electronics-Tutorials — Passive Low Pass Filter (signal flow, shunt C to GND)](https://www.electronics-tutorials.ws/filter/filter_2.html)
- [Electronics-Tutorials — Passive Band Pass Filter (cascaded HP→LP)](https://www.electronics-tutorials.ws/filter/filter_4.html)
- [Knowles — Filter Basics Part 2: Designing Basic Filter Circuits](https://blog.knowlescapacitors.com/blog/filter-basics-part-2-designing-basic-filter-circuits)
- [Cadence — Passive Pi Filter Design and Simulation (π and T element placement)](https://resources.pcb.cadence.com/blog/2020-passive-pi-filter-design-and-simulation)
- [Altium — Pi Filter Circuit Design Formulas](https://resources.altium.com/p/pi-filter-circuit-design-formulas-and-calculator)
- [Analog Devices AN-1368 — Ferrite Bead Demystified (bead+cap as a low-pass network)](https://www.analog.com/media/en/technical-documentation/application-notes/AN-1368.pdf)
- [Altium — How to Use (and Not Use) a Ferrite Bead to Reduce EMI](https://resources.altium.com/p/how-use-ferrite-bead-your-design-reduce-emi)
- [Cadence — RC Snubbers and RCD Clamps for Isolated DC-DC Converters](https://resources.pcb.cadence.com/blog/rc-snubbers-and-rcd-clamps-for-isolated-dc-dc-converters)
- [ROHM — Snubber Circuit Design Methods (app note)](https://fscdn.rohm.com/en/products/databook/applinote/discrete/sic/mosfet/sic-mos_snubber_circuit_design_an-e.pdf)
- [AllAboutCircuits — Resonant Filters (series-LC band-pass)](https://www.allaboutcircuits.com/textbook/alternating-current/chpt-8/resonant-filters/)
- [KiCad Device symbol library (stock lib_ids)](https://kicad.github.io/symbols/Device.html)
- [KiCad kicad-symbols SR-861 — consistent naming (ferrite bead spelling)](https://github.com/KiCad/kicad-symbols/issues/861)
