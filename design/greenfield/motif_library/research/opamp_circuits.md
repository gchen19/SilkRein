# Op-amp circuit motifs — research + extension spec

Research deliverable for the `sch_gd` motif library. Target: a family of
recognize-then-draw motifs for op-amp gain stages. Grounded in standard analog
practice and verified against the **actual KiCad 10 stock symbol library**
installed on this box
(`.../kicad-10.0/usr/share/kicad/symbols/Amplifier_Operational.kicad_symdir`).

Read alongside:
- `kicad_mcp/authoring/sch_gd/layer2_templates/{primitive,oscillator,decoupler,coupled_mirror}.py` (the Primitive protocol + two worked motifs)
- `kicad_mcp/authoring/symbol_lib.py` (`parse_pin_units`, `flatten_extends`, `extends_parent`) and `authoring/sch/symbol_catalog.py` (`pin_unit`, `pin_numbers(lib_id, unit)`, `pin_name`, `pin_type`)
- `tests/test_multiunit_emit.py` (multi-unit / derived-symbol emission — already landed)
- `tests/datasets/hand_authored_references/opamp_inverter/{spec.json,README.md}` (the existing fixture + the wire-vs-label W1 problem statement)

---

## 0. Ground truth: the KiCad op-amp symbol reality (verified on disk)

**This is the single most important section** — every recognizer and emitter
below depends on it. I dumped the real symbols rather than trusting pin-number
folklore.

### 0.1 Pin partition differs by package — DO NOT hardcode pin numbers

Dual op-amps (the **LM2904 base** — `LM358`, `TL072`, `LMV358`, `OPA2340`,
`NE5532` all `(extends "LM2904")`):

| unit | role | pins (number=name, type) |
|------|------|--------------------------|
| 1 | gate A | `#1=OUT(output)`, `#2=−(input)`, `#3=+(input)` |
| 2 | gate B | `#7=OUT(output)`, `#6=−(input)`, `#5=+(input)` |
| 3 | **shared supply** | `#4=V−(power_in)`, `#8=V+(power_in)` |

Quad op-amp (`LM324` `(extends "LM2902")`): units 1–4 are gates
(`#1/#2/#3`, `#7/#6/#5`, `#8/#9/SR-10`, `SR-14/SR-13/SR-12` as OUT/−/+), and **unit 5 is
the supply** — but with **different power pins and order**: `#4=V+`, `SR-11=V−`.

Single op-amps have **no separate supply unit** — V± live on the *gate* unit:
- `LM741`/`TL071` (8-pin, 1 unit): `#2=−`, `#3=+`, `#6=OUT`, `#4=V−`, `#7=V+`, plus offset-null `#1/#5` and `#8=NC`.
- `OPA340P` (`extends MCP601-xP`, 1 unit): `#2=−`, `#3=+`, `#6=OUT`, `#4=V−`, `#7=V+`, NC on `#1/#5/#8`.
- `MCP6001R` (5-pin SOT-23, 1 unit): **wholly different numbering** — `#1=OUT`, `#2=V+`, `#3=+`, `#4=−`, `#5=V−`.

**Consequence (load-bearing design rule):** recognizers resolve pin *roles*
from the catalog's `pin_name` + `pin_type`, never from numbers. The mapping is
uniform across every part above:

```python
def _opamp_role(cat, lib_id, pad):           # → "in-", "in+", "out", "vpos", "vneg", "nc", None
    name, typ = cat.pin_name(lib_id, pad), cat.pin_type(lib_id, pad)
    if typ == "no_connect": return "nc"
    if typ == "output":     return "out"
    if typ == "power_in":   return "vpos" if "+" in name else "vneg"
    if typ == "input":      return "in-" if name.strip() == "-" else "in+"
    return None
```

Pin names are literally `"-"`, `"+"`, `"V-"`, `"V+"`, and `""` (blank) for the
output. `pin_type` disambiguates blank-named outputs from inputs. This handles
LM741's offset-null pins (`input`-typed but named `NULL`/blank — see §risks) and
the OUT-is-pin-1 vs OUT-is-pin-6 split for free.

### 0.2 Default symbol geometry — the gate is drawn +IN-up

For LM2904 unit 1 (library-local, KiCad Y-up):
`OUT #1 @(+7.62, 0)` right · `−IN #2 @(−7.62, −2.54)` lower-left · `+IN #3 @(−7.62, +2.54)` upper-left.
Supply unit 3: `V+ #8 @(−2.54, +7.62)` stub up · `V− #4 @(−2.54, −7.62)` stub down.

So **in KiCad's default orientation −IN sits at the BOTTOM-left and +IN at the
TOP-left** — the opposite of the textbook inverting layout where the feedback
loop arcs over the top to −IN. The idiomatic "feedback resistor above the body"
drawing therefore requires the emitter to **mirror the gate about its horizontal
axis** (`mirror="x"`, swapping +IN/−IN vertically) for topologies whose feedback
goes to −IN and where you want that node on top. This vertical-flip decision is a
per-motif emit choice, not a symbol property — call it out explicitly (see
§emit-core and §risks). Sources for the canonical drawing convention:
[Electronics-Tutorials: inverting op-amp](https://www.electronics-tutorials.ws/opamp/opamp_2.html),
[Ultimate Electronics: inverting amplifier](https://ultimateelectronicsbook.com/op-amp-inverting-amplifier/),
[JLCPCB: op-amp symbol explained](https://jlcpcb.com/blog/op-amp-symbol-explained).

### 0.3 Emission mechanics already available

`test_multiunit_emit.py` proves the emitter can place a chosen `(unit N)` with
only that unit's pins, and that gate-unit + supply-unit instances share the
`reference` ("U1") but get distinct UUIDs. So a motif emits **two part instances
for one dual op-amp**: `PartSpec(ref="U1", unit=1)` (the gate) and
`PartSpec(ref="U1", unit=3)` (the V± supply stub), placed independently. For a
single op-amp there is only the one unit and V± are on it.

**ERC:** V+ / V− are named rails with no auto rail-glyph. Use `PowerSym(lib="power:PWR_FLAG")`
(the IR already documents this exact op-amp case in `ir.py` `PowerSym.lib`) so
`power_pin_not_driven` is satisfied, plus a `power:+5V`/`+15V`/`-15V` glyph on the
supply stub. The `power:GND` + `PWR_FLAG` pairing rule from `CLAUDE.md` applies to
the reference (`+IN`-to-ground) net.

---

## 1. Shared architecture: one `OpAmpStage` Primitive, many recognizers

Every motif in §2 is a **single op-amp gate plus a feedback element and an input
element**, drawn the same way (triangle, signal L→R, feedback above the body,
bypass caps at V±). They differ only in *what occupies the feedback slot*
(R / C / R‖C / wire / none) and *what drives which input*. So the recommended
implementation is **one parameterized Tier-A `OpAmpStagePrimitive`** whose
`detect()` runs a topology classifier and returns a `Match` per recognized stage
(`meta["topology"] ∈ {inverting, noninverting, buffer, summing, difference,
integrator, differentiator, tia, sallen_key}`), and whose `emit()` dispatches on
that tag through a shared geometry core. This mirrors how `oscillator.py` wraps
one detect+emit pair, and keeps the wire-vs-label decision (§W1) in **one** place.

The three-op-amp **instrumentation amp (§2.10)** is the exception — it is a
*composite* of these blocks and is recommended as a **Tier-B lever**.

### 1.1 Why Tier-A (Primitive), not Tier-B (lever), for the gain stages

- They are **structurally unambiguous and self-contained**: a feedback resistor
  from OUT to −IN is a 2-pin net that is *always* drawn the same idiomatic way.
  There is no "only sometimes better" judgement — the canonical drawing is
  strictly preferred, which is the Primitive contract (cf. `oscillator`,
  `decoupler`). Levers exist for cascade-prone, fixture-specific perturbations
  that must prove themselves on a serialized lex; an op-amp feedback wire is not
  that.
- They **own nets the generic router botches**. Adding the feedback net to
  `LocalLayout.handled_nets` makes Layer 1 skip it — directly killing the
  "give-up-to-label" misfire the `opamp_inverter` README documents.
- They need **multi-unit placement** (gate + supply stub as two instances), which
  only a motif that understands the part can emit.

### 1.2 The shared emit core (`_emit_opamp_stage`)

Pseudocode for the geometry every variant reuses:

```
gate_pos   = anchor (solver/cluster position of U)
mirror     = "x" if feedback_node == "in-" and want_feedback_on_top else None
place U(unit=gate_unit) at gate_pos, mirror=mirror      # triangle, OUT → right
place U(unit=supply_unit) at gate_pos + (0, -SUPPLY_DY) # V± stub, only if a separate supply unit exists

# Inputs flow in from the LEFT, on the −IN / +IN pin rows:
#   input element (Rin / Cin / wire) inline on the driven-input row, left of the body
#   reference element (Rg to GND, or +IN→ref) on the other input row
# Feedback element (Rf / Cf / Rf‖Cf / wire) ABOVE the body:
#   from OUT (right) up-and-over to the −IN node (left), a drawn ⊓ wire path
place feedback_part centered above body at y = body_top + FB_DY
draw wire: OUT_pin → (OUT_pin.x, fb_y) → feedback right pin
draw wire: feedback left pin → (in-_pin.x, fb_y) → in-_pin       # the ⊓ over the top
mark OUT-net and −IN-net as handled (feedback drawn, not labelled)

# Supply: bypass caps Cvp/Cvn at V+/V- (delegate to DecouplerPrimitive — they
# already snap GND-down to the nearest power pin), PWR_FLAG + rail glyph on V±.
# +IN reference: GND glyph (inverting/summing) or Rbias/divider (noninverting).
```

`FB_DY` ≈ one grid above `body_world_bbox` top; `SUPPLY_DY` puts the V± stub clear
of the feedback arc. Reuse `sch/geometry.pin_world_position`, `pin_outward_unit`,
`body_world_bbox` exactly as `coupled_mirror.py`/`decoupler.py` do. The feedback
wire is emitted as `WireSeg`s with the OUT net name; the over-the-top ⊓ keeps it
off the body (the README's requirement 2).

---

## 2. Ranked motif catalog

Ranked by **structural strength × frequency × Tier-A cleanliness** (highest =
implement first). Ranks 1–4 share ~90% of the emit core and should land together.

### Rank 1 — Voltage follower / buffer  ★ strongest recognizer

**When:** unity-gain buffer, the unit cell of MUX front-ends, ADC drivers, the
input stage of a 3-op-amp in-amp.

**Recognizer (over roles from §0.1):**
- OUT pin and −IN pin are on the **same net**, and that net has **no other
  passive** in the feedback slot (direct short OUT→−IN), AND
- the signal source drives **+IN** (a named input net or a 2-pin part), AND
- −IN connects to *nothing else* (no Rg to ground, no Rin).
- Net-degree check: `net(OUT) == net(−IN)` and that net's non-U members are wires
  only. This is the **least ambiguous** op-amp topology — a single equality.

**Avoid false triggers:** require the OUT≡−IN net to *also* touch OUT; a stray
−IN-to-OUT label without a real short won't satisfy the same-net test. A Sallen-Key
unity-gain section (§2.8) also shorts OUT→−IN — disambiguate by checking for the
2R/2C ladder on +IN *first* (classifier order: try Sallen-Key before buffer).

**Idiomatic drawing:** feedback is a **drawn wire**, OUT looped straight back to
−IN (short ⊓ over the top, or a tidy right-side return). Signal label/port enters
+IN from the left; OUT exits right.

```
        ┌─────────────┐  (OUT→−IN: drawn wire, over the top)
        │   ┌──────┐  │
  Vin ──┼──┤+\     │  │
        │  │  >────┴──┼── Vout
        └──┤−/        │
           └──────────┘
```

**Symbol:** any single gate. V± supply unit + bypass caps as §0.3.

**Tier:** **Tier-A Primitive.** It's the canonical handled-net case.

**Fixture sketch (real symbol):** `U1 = Amplifier_Operational:OPA340P` (single
op-amp, true unit-1 supply). Nets: `IN→[U1,3(+)]`, `OUT≡FB: [U1,6(OUT)],[U1,2(−)]`,
`V+:[U1,7],[Cvp,1]`, `V-:[U1,4],[Cvn,1]`, `GND:[Cvp,2],[Cvn,2]`.

**Risk:** none beyond multi-unit emission; the cleanest motif to ship first as
the emit-core smoke test.

Source: [TI/Electronics-Tutorials non-inverting (buffer is its degenerate case)](https://www.electronics-tutorials.ws/opamp/opamp_3.html).

---

### Rank 2 — Inverting amplifier  ★ the W1 anchor case

**When:** gain `−Rf/Rin`, level-shift, current-summing front-ends. **This is the
existing `opamp_inverter` fixture.**

**Recognizer:**
- A resistor `Rin` from a signal net to **−IN** (one pad on −IN's net, other pad
  on an input net with no other U pin), AND
- a resistor `Rf` whose two pads are on **OUT's net and −IN's net** (the feedback
  bridge: `net(pad_a)==net(OUT)`, `net(pad_b)==net(−IN)`), AND
- **+IN tied to a reference** (GND or a bias net) with no gain element.
- −IN's net therefore has exactly: `{Rin, Rf, U.−IN}` (the virtual-ground node).

**Disambiguate from non-inverting:** the *signal* enters through Rin **on −IN**,
and **+IN is at reference**. Non-inverting is the mirror: signal on +IN, divider
on −IN. The deciding predicate is "which input pin does the source-side resistor
land on, and is the other input at a fixed reference."

**Idiomatic drawing (matches the fixture README exactly):**

```
        ┌───[ Rf ]───┐         Rf ABOVE the body, drawn as a WIRE (⊓)
        │            │
  Vin─[Rin]──┤−\     │
        (virt) │  >──┴── Vout
        GND ───┤+/
               └────┘
```

Rin inline on the left into the −IN row; Rf over the top from OUT to −IN; +IN to a
GND glyph below-left. **Feedback = drawn wire, net `OUT` + node `NINV` in
`handled_nets`** — this is the precise fix for the README's
"`OUT`/`NINV` appearing as labels → give-up-to-label misfire."

**Symbol:** gate unit (mirror `x` so −IN is on top and the Rf ⊓ clears the body),
+ supply unit, + Cvp/Cvn.

**Tier:** **Tier-A Primitive.**

**Fixture upgrade:** replace the placeholder `Connector_Generic:Conn_01x08` in the
existing `spec.json` with `Amplifier_Operational:LM358` `unit:1` for U1 (gate) and
a second `U1 unit:3` part for the supply, then re-point nets to roles
(`NINV:[Rin,2],[U1,2],[Rf,1]`, `OUT:[U1,1],[Rf,2]`, `V+:[U1,8],[Cvp,1]`,
`V-:[U1,4],[Cvn,1]`). The current spec's purpose-comment already lists the correct
LM358 pin map.

**Risk:** the wire-vs-label decision (repo **W1** backlog). Owning the feedback
net in the Primitive sidesteps Layer 1's heuristic entirely — but the Primitive
must draw the ⊓ **above** the (mirrored) body or it re-creates the body-graze that
triggers the fallback. Validate with `annotate-defects` for `wire_through_body`.

Sources: [Electronics-Tutorials inverting](https://www.electronics-tutorials.ws/opamp/opamp_2.html),
[Ultimate Electronics](https://ultimateelectronicsbook.com/op-amp-inverting-amplifier/),
[CircuitBread inverting/non-inverting](https://www.circuitbread.com/tutorials/op-amp-inverting-and-non-inverting-circuits).

---

### Rank 3 — Non-inverting amplifier

**When:** gain `1+Rf/Rg`, high-Z sensor buffer with gain.

**Recognizer:**
- **Signal drives +IN** (input net → U.+IN, no gain element on +IN, or via a
  bias resistor), AND
- `Rf` bridges **OUT ↔ −IN**, AND
- `Rg` from **−IN ↔ GND** (the lower leg of the gain divider). −IN's net =
  `{Rf, Rg, U.−IN}` and **does not touch the input signal**.

**Disambiguate from inverting:** −IN is a *divider tap to GND* (Rg present, no Rin
from signal); +IN carries the signal. From a buffer: Rg + Rf present (buffer has
neither — direct short).

**Idiomatic drawing:** signal label/port into +IN (bottom-left, no mirror needed —
matches KiCad default +IN-low when you want the gain divider stacked under −IN);
Rf over the top OUT→−IN; Rg drops from −IN to a GND glyph. The Rf/Rg divider reads
as a vertical stack on the left.

```
              ┌──[ Rf ]──┐
              │          │
  Vin ──┤+\   │          │
        │  >──┴────────── Vout
   ┌────┤−/
 [ Rg ]
   │
  GND
```

**Tier:** **Tier-A Primitive.** **Symbol:** as Rank 2 (mirror choice flips since
+IN-on-bottom is now wanted). **Fixture:** `TL072 unit:1`, `Rf:OUT↔−IN`,
`Rg:−IN↔GND`, `Vin→+IN`.

**Risk:** Rg-to-GND glyph placement must not collide with the supply stub; reuse
the decoupler GND-down orientation logic.

Source: [Electronics-Tutorials non-inverting](https://www.electronics-tutorials.ws/opamp/opamp_3.html).

---

### Rank 4 — Summing (inverting adder)

**When:** audio mixers, DAC current-summing, sensor fusion. A direct generalization
of Rank 2.

**Recognizer:** **≥2 input resistors** `R1..Rn` each from a distinct signal net to
the **same −IN node** (virtual ground), one `Rf` OUT↔−IN, +IN at GND. Predicate:
−IN's net = `{Rf, U.−IN, R1, R2, …}` with `n ≥ 2` source resistors. (Inverting amp
is the `n==1` case — the classifier picks "summing" when `n≥2`.)

**Idiomatic drawing:** the input resistors **stack vertically on the left**, each
on its own row feeding into the −IN node; Rf over the top. The fan-in of input
rows is the visual signature.

```
  V1 ─[R1]─┐
  V2 ─[R2]─┤−\     ┌─[Rf]─┐
  V3 ─[R3]─┤  >────┴──────┴── Vout
       GND─┤+/
```

**Tier:** **Tier-A Primitive** (shares emit core; `emit` lays the input-R column).

**Risk:** the input-R stack pitch must clear each resistor's Ref/Value caption
(reuse `coupled_mirror`'s `_COUPLED_R_PITCH_MM ≈ 7.62`). Many input rows → tall
block; ensure the cluster bbox doesn't overlap neighbors (`cluster_bbox_overlap`).

Source: [Wikipedia: summing amplifier](https://en.wikipedia.org/wiki/Summing_amplifier).

---

### Rank 5 — Difference / differential amplifier (1 op-amp, 4 R)

**When:** single-ended-from-differential, current-shunt sense, the **output stage
of a 3-op-amp in-amp**.

**Recognizer:**
- `R1` from `IN−` net → **−IN**; `R2` (feedback) **OUT ↔ −IN**, AND
- `R3` from `IN+` net → **+IN**; `R4` from **+IN ↔ reference (GND or Vref)**, AND
- both U inputs are loaded by exactly one series R + one shunt/feedback R
  (symmetric four-resistor bridge). Predicate: −IN net = `{R1,R2,U.−IN}`,
  +IN net = `{R3,R4,U.+IN}`.

**Disambiguate:** distinguished from inverting by the **+IN divider** (R3/R4
present vs +IN-at-GND), and from non-inverting by −IN carrying a *signal* series R
(R1 from a signal net) rather than Rg-to-GND.

**Idiomatic drawing:** symmetric — R1/R2 on the −IN (top) row with R2 over the top,
R3/R4 on the +IN (bottom) row with R4 dropping to GND/Vref. Mirror so −IN is on top
keeps R2 as the over-the-body feedback.

```
  IN− ─[R1]──┤−\   ┌─[R2]─┐
             │  >──┴──────┴── Vout
  IN+ ─[R3]──┤+/
        ┌────┘
      [ R4 ]
        │
       GND / Vref
```

**Tier:** **Tier-A Primitive** (recognizer is a bit heavier but still pure
connectivity). **Symbol:** as above. **Fixture:** `LMV358 unit:1` + 4× `Device:R`.

**Risk:** the +IN divider can be mistaken for a non-inverting Rg if Vref==GND;
require R3 to come from a *signal* net (degree ≥1 external) to keep them distinct.

Sources: [AllAboutCircuits: 3-op-amp in-amp](https://www.allaboutcircuits.com/technical-articles/learn-about-three-op-amp-instrumentation-amplifiers/),
[Electronics-Tutorials instrumentation amp](https://www.electronics-tutorials.ws/opamp/instrumentation-amplifier.html).

---

### Rank 6 — Transimpedance amplifier (TIA, photodiode front-end)

**When:** photodiode / current-output sensor → voltage. Common, structurally
strong, and the feedback element is **distinctive** (R with an optional small
parallel C).

**Recognizer:**
- `Rf` **OUT ↔ −IN** (the transimpedance resistor), optionally a `Cf` **in
  parallel** (Cf pads also OUT↔−IN — same node pair), AND
- a **current source on −IN with no input resistor**: −IN's net touches a
  photodiode/sensor pin (or an input port) **directly**, not through a series R,
  AND
- +IN at GND or a bias net.
- Predicate: −IN net = `{Rf, [Cf], U.−IN, sensor}`; no `Rin`. The "feedback R but
  bare-current input (no Rin)" pair separates TIA from the inverting amp.

**Idiomatic drawing:** photodiode on the left into −IN (cathode to −IN for the
standard reverse-bias-to-GND configuration), Rf over the top with Cf drawn
**parallel and just above Rf** (two-element feedback stack), +IN to GND.

```
            ┌──[ Cf ]──┐     (Cf ∥ Rf, both OUT↔−IN, drawn stacked above body)
            ├──[ Rf ]──┤
        ▽   │          │
  ───▶─┤(PD)┤−\        │
        │   │  >───────┴── Vout
       GND ─┤+/
```

**Tier:** **Tier-A Primitive.** **Symbol:** a single low-bias op-amp
(`OPA340P`, `MCP6001R`) is idiomatic; photodiode = `Device:D_Photo` or a port.

**Risk:** the **Rf‖Cf parallel pair** is two 2-pin parts on the *same* node pair —
the emit core must lay them as a stacked parallel pair above the body (not two
separate ⊓ arcs that cross). This is new geometry vs Ranks 1–5 (single feedback
element). Handle Cf as an optional second feedback row.

Sources: TIA convention — [ScienceDirect: feedback resistor](https://www.sciencedirect.com/topics/engineering/feedback-resistor);
op-amp current-to-voltage is the inverting-with-current-input case in
[Ultimate Electronics](https://ultimateelectronicsbook.com/op-amp-inverting-amplifier/).

---

### Rank 7 — Integrator / differentiator (inverting-family variants)

**When:** analog compute, PID loops, ramp/triangle generators, charge amps.
Topologically these are **Rank 2 with one R swapped for a C** — implement as
classifier tags on the same emit core, not separate motifs.

**Recognizer:**
- **Integrator:** `Rin` (signal → −IN) + **`Cf` in the feedback slot** (OUT↔−IN),
  +IN at GND. I.e. Rank-2 predicate with the OUT↔−IN element being a **capacitor**.
- **Differentiator:** **`Cin`** (signal → −IN) + `Rf` (OUT↔−IN), +IN at GND. The
  input element is a capacitor; feedback is a resistor.
- Both keyed by `symbol_of(part)` being `Device:C` vs `Device:R` in the input vs
  feedback slot. (Real designs add a parallel Rf across Cf for DC-stability and a
  series Rin with Cin — treat those extra elements as the §2.6 parallel-pair case.)

**Idiomatic drawing:** identical to inverting (Rin/Cin inline left, feedback element
over the top, +IN→GND). The only visual difference is the cap glyph in the
feedback (integrator) or input (differentiator) slot.

**Tier:** **Tier-A Primitive** (same core, `topology ∈ {integrator,
differentiator}`).

**Risk:** virtually none beyond Rank 2 — the wire-vs-label and mirror logic are
shared. Main subtlety: the practical integrator's **parallel DC resistor** across
Cf reuses the Rank-6 parallel-pair geometry, so build Rank 6 first.

Sources: [Electronics-Tutorials integrator](https://www.electronics-tutorials.ws/opamp/opamp_6.html),
[Wikipedia: op-amp integrator](https://en.wikipedia.org/wiki/Op_amp_integrator),
[MIT OCW op-amp circuits](https://ocw.mit.edu/courses/6-071j-introduction-to-electronics-signals-and-measurement-spring-2006/).

---

### Rank 8 — Sallen-Key active filter (2nd-order)

**When:** anti-alias / reconstruction filters, audio. Single non-inverting op-amp,
**2 R + 2 C** ladder. Structurally strong but the **routing is the hardest** of the
family.

**Recognizer (low-pass unity-gain canonical form):**
- Op-amp configured as a **buffer or non-inverting amp** (OUT↔−IN short or Rf/Rg),
  AND
- a **2R/2C ladder on +IN**: `R1` (input → node X), `R2` (node X → +IN), `C2`
  (+IN → GND), and **`C1` bootstrapped from node X → OUT** (the bootstrap cap to
  the output is the signature). Predicate: +IN net = `{R2, C2, U.+IN}`; an internal
  node X = `{R1, R2, C1}`; `C1` other pad on **OUT's net**.
- The C1-to-OUT bootstrap is what distinguishes Sallen-Key from a passive RC into a
  buffer. High-pass swaps R↔C roles (two series C, two shunt/bootstrap R) — same
  recognizer with R/C transposed.

**Idiomatic drawing:** the RC ladder runs **left-to-right into +IN** along the
bottom; C2 shunts +IN to GND; **C1 arcs back from the R1/R2 junction to OUT** (a
second over-the-top feedback-like wire). Gain divider (if non-unity) on −IN.

```
  Vin─[R1]──┬──[R2]──┤+\
            │        │  >──┬── Vout
          [ C1 ]──────────┘  (C1: ladder node → OUT, drawn wire)
            │
      ... [C2] to GND on +IN
```

**Tier:** **Tier-A Primitive**, but **ship after Ranks 1–7** — it has *two*
non-trivial routed feedback-style paths (C1→OUT bootstrap and the −IN feedback if
non-unity), the most wire-vs-label surface in the family.

**Risk (highest in the family):** the C1 bootstrap wire crosses the RC ladder
region; the emit core must route it over the top like the feedback ⊓ and add it to
`handled_nets`, or Layer 1 will label-route it (defeating the point). Sweep for
`inter_net_wire_overlap`/`wire_through_body` with `annotate-defects`.

Sources: [Electronics-Tutorials Sallen-Key](https://www.electronics-tutorials.ws/filter/sallen-key-filter.html),
[Wikipedia: Sallen–Key topology](https://en.wikipedia.org/wiki/Sallen%E2%80%93Key_topology),
[mbedded.ninja Sallen-Key](https://blog.mbedded.ninja/electronics/circuit-design/analogue-filters/sallen-key-filters/).

---

### Rank 9 — Instrumentation amplifier (3 op-amp)  → Tier-B lever

**When:** bridge/strain-gauge/thermocouple front-ends. The classic in-amp = **two
non-inverting input buffers + one difference output stage**, the gain set by a
single `Rg` between the two −IN nodes.
([AllAboutCircuits](https://www.allaboutcircuits.com/technical-articles/learn-about-three-op-amp-instrumentation-amplifiers/),
[Electronics-Tutorials](https://www.electronics-tutorials.ws/opamp/instrumentation-amplifier.html)).

**Recognizer:** a **composite** — two Rank-3-ish input gates whose −IN nodes are
joined by a shared `Rg` (and each has a feedback R to the §2.5 output stage), feeding
a Rank-5 difference amp. Often **all three gates are units of one or two physical
op-amps** (e.g. two duals: a `TL072` for the inputs + one gate of a second for the
output) — so the recognizer must group **gate units across shared references**, not
just distinct refs.

**Idiomatic drawing:** two input op-amps stacked vertically on the **left** (the +IN
ports entering from the far left, Rg vertical between their −IN rows), the difference
amp on the **right** with its 4-R bridge, output exits far right. Three-column flow.

**Tier:** **Tier-B lever (recommended), default-OFF, selector-gated.** Reasons:
- It is a **multi-block arrangement** (place + face three sub-stages and a shared-Rg
  column), exactly the cascade-prone, layout-perturbing kind of change the lever
  framework exists for (cf. `coupled_mirror`, `lane_arbiter`). A bad arrangement
  regresses neighbor clusters' bboxes.
- It can be **composed from the Rank-3/Rank-5 Primitives** plus a placement lever
  that mirrors/stacks them — judge it on the serialized `(lethal,hard,soft,cosmetic)`
  lex like every other lever, winning only if the 3-column layout beats the generic
  placement.
- Trigger: detect the {two input gates + shared Rg + difference stage} composite;
  candidate: the stacked 3-column arrangement; improvement: `cluster_bbox_overlap` +
  crossing reduction vs generic.

**Risk:** cross-reference unit grouping (which physical op-amp owns which gate); the
shared-Rg vertical column placement; **don't** try to make it a Primitive — the
arrangement judgement belongs in a lever.

---

## 3. Cross-cutting requirements & dependencies

**Multi-unit emission (shared by all):** the placement pipeline must accept **two
`PartSpec` instances with the same `ref` but different `unit`** (gate + supply) and
the cluster/seed logic must keep them in one block. `test_multiunit_emit.py` proves
emission works; verify the **placer + subsystem inference** don't treat the two
`U1` instances as a collision or split them across clusters. *This is the #1
integration risk* — exercise it with the buffer (Rank 1) before anything else.

**Single vs dual/quad supply asymmetry:** the emit core must branch on "is there a
separate supply unit?" — `cat.pin_unit(lib_id, vpos_pad) != gate_unit`. For singles
(LM741/OPA340P/MCP6001) V± are on the gate unit and there is **no** second instance
to place. The role resolver in §0.1 already finds V± regardless.

**Wire-vs-label feedback (repo W1 backlog — the central decision):** every motif
draws the feedback element as a **wire over the top of the body** and puts the OUT
and −IN nets into `handled_nets` so Layer 1 never label-routes them. The mirror
choice (§0.2) is what keeps the ⊓ clear of the body; get it wrong and you re-trigger
the `give-up-to-label`/`wire_through_body` fallback the `opamp_inverter` README warns
about. This Primitive family is effectively the **solution** to W1, scoped to op-amps.

**Pin-role recognizer over numbers (§0.1):** never hardcode pin 2/3/6 — resolve via
`pin_name`+`pin_type`. Watch **LM741/TL071 offset-null pins** (`#1/#5`, typed
`input`, named blank/`NULL`): the `_opamp_role` mapper returns `in-`/`in+` for them
incorrectly if you key only on type. Guard: a true −IN/+IN has name exactly `"-"`/`"+"`;
blank-named `input` pins (offset null) → treat as unused. Verify per part with
`parse_pin_units` / `parse_pins_from_symbol_block`.

**ERC / power flags:** V± are named rails → emit `PowerSym(lib="power:PWR_FLAG")` on
each (the IR's documented op-amp case) plus a rail glyph; +IN-reference and bypass-cap
returns use `power:GND`. Bypass caps Cvp/Cvn delegate to `DecouplerPrimitive`
(GND-down, snapped to the V± pins) — don't re-implement.

**Build order:** Rank 1 (buffer, smoke-tests multi-unit emit) → Rank 2 (inverting,
upgrades the existing fixture + closes W1) → Ranks 3–5 → Rank 6 (introduces the
Rf‖Cf parallel-pair geometry) → Rank 7 (free, reuses 2+6) → Rank 8 (hardest routing)
→ Rank 9 (Tier-B, composes 3+5).

**Validation loop (per `CLAUDE.md`):** build → `kicad-cli sch erc` (expect 0 errors;
`isolated_pin_label` on external ports OK) → `render_schematic` + **eyeball** (VIN
left, OUT right, GND down, feedback ⊓ visibly above the body, no body graze) →
`annotate-defects` for `wire_through_body` / `inter_net_wire_overlap`. Gate any
schematic-writer change through `scripts/sch_gd_gate_train.sh`.

---

## 4. Summary table

| Rank | Motif | Feedback slot | Input slot | +IN | Tier | Notes |
|------|-------|---------------|------------|-----|------|-------|
| 1 | Buffer/follower | wire (OUT≡−IN) | — | signal | A | strongest recognizer; smoke-test multi-unit |
| 2 | Inverting | Rf | Rin→−IN | GND | A | the W1 fixture; upgrade placeholder→LM358 |
| 3 | Non-inverting | Rf | Rg(−IN→GND) | signal | A | +IN-low default orientation |
| 4 | Summing | Rf | ≥2 R→−IN | GND | A | input-R column; inverting `n≥2` |
| 5 | Difference | R2 | R1→−IN | R3/R4 divider | A | symmetric 4-R; in-amp output stage |
| 6 | Transimpedance | Rf‖Cf | bare current (no Rin) | GND | A | new parallel-pair geometry |
| 7 | Integrator/diff | Cf / Rf | Rin / Cin | GND | A | inverting variant; reuses 2+6 |
| 8 | Sallen-Key | (Rf/Rg) | 2R/2C ladder on +IN | ladder | A | hardest routing; C1→OUT bootstrap |
| 9 | Instrumentation | per-stage | 2 buffers + Rg | diff stage | **B** | composite; lever-arranged 3-column |
