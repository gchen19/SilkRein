# Motif family: Comparator / Voltage-Reference / Bias networks

Research spec for a new family of `sch_gd` schematic-layout motifs. Each entry is
written against THIS system's two extension tiers and the existing levers it must
*complement* (never duplicate). Ranked by leverage = (recognizer crispness ×
real-world frequency × tractability), with explicit interaction notes against the
existing `fb_divider` / `indicator` recognizers.

> Scope reminder (don't re-derive): a motif is **recognize-then-draw**.
> - **Tier-A Primitive** (`authoring/sch_gd/layer2_templates/`): `name`,
>   `detect(ctx)->list[Match]`, `emit(match,ctx)->LocalLayout`. `emit` returns
>   `placed_parts {ref:((x,y),rot)}`, `wires:[WireSeg(a,b,net)]`,
>   `labels:[LabelGlyph]`, `power_symbols:[PowerSym]`, `handled_nets`. Registered
>   with `register(...)`; `apply_templates` overrides generic placement for those
>   parts and tells the generic router to skip `handled_nets`. Worked examples:
>   `decoupler.py`, `oscillator.py`.
> - **Tier-B Lever** (`registry.py::LEVERS` + a detector in
>   `layer3_judgment/detectors.py`): default-OFF, selector-gated, declared as
>   `Lever(name, rank, trigger, candidates, improvement, guard)`. It wins only by
>   *strictly improving* a serialized `(lethal, hard, soft, cosmetic)` lex while
>   the `GuardPolicy` holds the no-regression dims. It never adds parts — it
>   re-places existing ones via a combo flag (e.g. `pin_anchor`, `stat_fanout`).

## Cross-cutting facts established during research

**Verified stock symbols on this box** (KiCad 10 AppDir,
`.../share/kicad/symbols/`). lib_ids and pin partitions read directly from the
`.kicad_sym` source:

| lib_id | kind | unit / pin partition |
|---|---|---|
| `Comparator:LM393` (extends `LM2903`) | dual comparator | u1: `1`=OUT(`open_collector`), `2`=`-`(input), `3`=`+`(input); u2: `5`=`+`, `6`=`-`, `7`=OUT; **u3 (shared power)**: `4`=V-, `8`=V+ |
| `Comparator:LM339` (quad) | quad comparator | u1 OUT=`2`,`-`=`4`,`+`=`5`; u2 OUT=`1`,`-`=`6`,`+`=`7`; u3 `-`=`10`,`+`=`11`,OUT=`13`; u4 `-`=`8`,`+`=`9`,OUT=`14`; u5 power V+=`3`,V-=`12` |
| `Comparator:LM311` (single) | single comparator | `1`=GND, `2`=`+`, `3`=`-`, `4`=V-, `5`=BAL, `6`=STRB, `7`=OUT(`open_collector`), `8`=V+ |
| `Reference_Voltage:TL431DBZ` (and `TL431LP`, `TL431D`, `TL431PK`, …) | shunt ref | `1`=K (cathode), `2`=REF, `3`=A (anode); all `passive` |
| `Reference_Voltage:LM4040DBZ-2.5` (etc.) | 2-pin shunt ref | `1`=K, `2`=A |
| `Reference_Voltage:ADR420ARMZ` / `ADR421…` etc. | series ref | `2`=VIN(`power_in`), `4`=GND(`power_in`), `6`=OUT(`output`), `1/3/5/7/8`=NC/TP/TRIM |
| `Device:R`, `Device:C`, `Device:LED`, `Device:D` | passives | stock 2-pin |

**Correction to the task brief:** there is **no bare `Reference_Voltage:TL431`**
symbol — TL431 is only present as package-qualified variants
(`TL431DBZ`, `TL431LP`, `TL431D`, `TL431PK`, `TL431PS`, `TL431PW`, `TL431KTP`,
`TL431P`, `TL431DBV`, `TL431DCK`, …). A recognizer must match on a **lib_id
prefix** (`Reference_Voltage:TL431*`) or on value text, not an exact id. Same for
LM4040 / ADR4xx (all package-suffixed). Sources:
[TI TL431 datasheet](https://www.ti.com/lit/ds/symlink/tl431.pdf),
[TI LM4040](https://www.ti.com/lit/gpn/LM4040).

**Two facts that shape every recognizer below:**

1. **Comparator output pins carry the KiCad electrical type `open_collector`**
   (`catalog.pin_type(lib_id, pad) == "open_collector"`) — a free, high-precision
   "this is a comparator/open-drain output" signal **when a real comparator
   symbol is used**.
2. **But fixtures routinely use placeholder symbols.** `opamp_inverter/spec.json`
   models its op-amp as `Connector_Generic:Conn_01x08`; `regulator_with_fb_and_indicator`
   models the regulator as `Conn_01x06`. The auto-memory's headline failure mode is
   exactly this ("placeholder-component specs make motif RECOGNIZERS miss → generic
   fallback mess"). **Therefore every recognizer here is primarily connectivity +
   `ref`/`role`/`value` heuristics, with `pin_type`/lib_id used only as a
   *confirming* signal, never a *gating* one.** This mirrors how `_has_fb_divider`
   and `_detect_indicator_motif` already work (they key off pin-count proxies and
   `ref.startswith("R")`, not symbol identity).

**Multi-unit emission contract** (from `pcb_writer.PartSpec`): a multi-unit part
(LM393, LM339) needs **one `PartSpec` per used unit, all sharing the same `ref`**,
distinguished by the `unit:int` field (default 1). `catalog.pin_numbers(lib_id,
unit=N)` returns unit-N pads ∪ unit-0 common pads; `pin_world(ref,pad)` already
honors the unit. So "one comparator" = `U1`@unit1 (the gate triangle) + `U1`@unit3
(the V+/V- power pins), placed as two bodies that the motif must keep coherent.

**What the existing levers already own (do not re-trigger these):**
- `_has_fb_divider` (→ `pin_anchor_fb`, rank 4): a **non-power** net on **exactly
  one** ≥3-pin non-transistor IC carrying **≥2** two-pin series `R`, **≥1 of which
  bleeds to a power rail** on its other net. This is the regulator FB string
  (Vout→Rfb1→FB→Rfb2→GND). Fires only on `regulator_with_fb_and_indicator`.
- `_detect_indicator_motif` (→ `stat_fanout`, rank 5): a 2-pin `R*` whose IC-side
  net is exactly `{R, one ≥3-pin IC, one LED/diode}` and whose other net is a
  ≥2-member supply rail. Decoy fixture `indicator_not_anchored` proves it must NOT
  fire on a bare rail R+LED with no IC pin.
- `pin_anchor_bus` (rank 3): ≥2 two-pin `R` on **adjacent** (consecutive) IC pins
  → snap to a column. `_coupled_pair_for_mirror`: a ≥2-wide point-to-point IC↔IC bus.

The motifs below are deliberately positioned in the *gaps* between these.

---

# Ranked motifs

## 1. TL431 shunt voltage reference + programming divider  ★ highest leverage

**Variants.** (a) *Programmable* — REF tapped off a Vout divider, cathode is the
regulated node (the classic application). (b) *Fixed 2.5 V* — REF tied directly to
cathode (no divider), 2-terminal use. (c) *Opto-feedback* (SMPS secondary side) —
cathode drives an optocoupler LED; same local drawing. (d) **Shunt-ref siblings**
`LM4040`/`LM385` (2-pin K/A) and `TLV431` — same cathode-up idiom, simpler (no REF
pin). Appears on virtually every adjustable-output flyback, every "cheap precision
rail", and bench supplies.

**Recognizer (concrete).** A part whose `symbol` lib_id matches
`Reference_Voltage:TL431*` / `Reference_Voltage:TLV431*` (variant a–c), OR whose
`value`/`purpose` text matches `tl431|tlv431` (placeholder-symbol safety net). Then
classify by REF-pin (pad `2`) connectivity:
- pad `3` (A) on a GND net  AND
- pad `1` (K) on a non-GND net (the regulated/cathode node), AND
- pad `2` (REF): if its net also carries **≥2 two-pin `R`** with one R's other net
  being the cathode node and another R's other net being GND → **variant (a)
  programmable** (claim K, REF, A + the two divider Rs + the series/bias R from
  supply→K if present); if pad `2` net == pad `1` net → **variant (b) fixed**.

For the 2-pin shunt siblings (LM4040/LM385): lib_id prefix `Reference_Voltage:LM4040*`
/ `LM385*`, K (pad 1) on a rail through a **series bias resistor `Rs`** (K's net has
exactly `{ref, Rs}` and Rs's other net is a supply), A (pad 2) on GND.

**Why this does not collide with `_has_fb_divider`.** A TL431 is a 3-pin part, so a
naive read of `_has_fb_divider` ("exactly one ≥3-pin IC + ≥2 series R, one to rail")
**could** trip on the TL431 REF divider. Two mitigations, both needed:
(i) `_has_fb_divider` already excludes transistors via `_is_transistor_ref` but has
no concept of references — so this motif must **register a Tier-A primitive that
runs first and adds the TL431 + its divider Rs to `handled_parts`/`handled_nets`**,
and (ii) extend the fb-divider trigger guard to bail when the "IC" is a reference
(lib_id prefix test). The Tier-A primitive owning the parts is the clean fix; the
guard tweak is belt-and-suspenders so the `pin_anchor_fb` lever doesn't also fire
and fight the primitive's placement.

**Idiomatic KiCad drawing.** Cathode **up**, anode **down** to GND, REF taps the
midpoint of the vertical divider drawn to the **right** of the cathode node; series
bias `Rs` from the incoming supply down into the cathode node at top. This is the
universal TL431 drawing (TI fig. and every app note).

```
        VIN/Vsupply
            │
           [Rs]          series bias resistor (supply -> cathode)
            │
   Vout ────�$────────┐         $ = cathode node (regulated output)
            │         │
        ┌───┴───┐    [R1]       upper divider leg
        │  K(1) │     │
        │ TL431 │─────┼──(2)REF tap   <- REF to divider midpoint
        │  A(3) │    [R2]       lower divider leg
        └───┬───┘     │
            │         │
           GND ───────┘
```

**Symbol requirements.** `Reference_Voltage:TL431DBZ` (or any package variant) —
pins `1`=K, `2`=REF, `3`=A, all `passive`. No custom symbol needed for stock TL431.
If a spec uses a placeholder `Conn_01x03`, the recognizer's text fallback handles
it but `emit` should still place the real triangle once the spec is corrected — note
this as a spec-authoring dependency (D1 re-authoring track).

**Tier recommendation: Tier-A Primitive.** It owns a *fixed local arrangement of
≥4 parts with internal wiring* (cathode node, REF tap, anode-to-GND) — exactly the
oscillator/decoupler shape, not a "nudge an existing placement" lever. Emit:
`placed_parts` for {TL431, R1, R2, Rs?}, the internal divider/cathode `wires`, a
`PowerSym` GND glyph on the anode, and `handled_nets` = {cathode node, REF net,
anode/GND-stub}. Interaction: explicitly **pre-empts `pin_anchor_fb`** (see above);
no interaction with `indicator` unless an opto-LED is present (then leave the LED to
the generic router — don't claim it).

**Minimal fixture sketch** (`tl431_shunt_ref/spec.json`):
```
parts: U1 Reference_Voltage:TL431DBZ (role:reference); Rs 1k Device:R; R1 10k; R2 10k; C1 100nF
nets:  VIN   [[Rs,1]]                       (rail in)
       VOUT  [[Rs,2],[U1,1],[R1,1],[C1,1]]  (cathode node)
       FBREF [[U1,2],[R1,2],[R2,1]]          (REF tap)
       GND   [[U1,3],[R2,2],[C1,2]]
```
Plus a **negative/decoy**: `tl431_not_ref` — a 3-pin connector with a divider that
should still be claimed by `fb_divider`, proving the reference primitive only fires
on an actual TL431.

**Risks / open questions.** (1) The REF divider genuinely *is* a divider — getting
the hand-off with `fb_divider` exactly right (primitive claims first; lever guard
yields) needs a combo-identity check on the existing corpus (the `(C)` differential
gate in `registry.py`). (2) Cathode-up requires the primitive to set rotation so
pad `1` faces the supply — verify against `pin_world` after rotation. (3) LM4040/LM385
have no REF pin; treat them as a *simpler sub-recognizer* of the same primitive, not
a separate motif, to avoid a second near-duplicate detector.

Sources: [TI TL431 datasheet (typical-application divider, cathode/anode/REF)](https://www.ti.com/lit/ds/symlink/tl431.pdf),
[Wikipedia TL431 (A→GND, REF→divider output, K→divider input)](https://en.wikipedia.org/wiki/TL431),
[Jameco TL431 design](https://www.jameco.com/Jameco/Blog/precision-regulator-hiding-in-plain-site-tl431-circuit-design.html),
[TI/Microchip LM4040 (series Rs from supply to cathode)](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/LM4040-41-Precision-Micropower-Shunt-Voltage-Reference-DS20005757B.pdf).

---

## 2. Comparator with hysteresis (Schmitt trigger)  ★ high leverage, lit-gap recognizer

**Variants.** (a) *Non-inverting* hysteresis — input via series R to `+`, feedback R
from OUT to `+`. (b) *Inverting* hysteresis — input to `-`, divider/Vref to `+`,
feedback R from OUT to `+`. (c) *Threshold detector* (degenerate, no feedback R) —
Vref divider on one input, signal on the other, OUT to logic/LED; this is the same
drawing minus the feedback R and is treated as a **labeled sub-case**, not its own
motif. Appears in every level/over-/under-voltage detector, zero-cross detector,
oscillator (relaxation), and "clean up a noisy logic edge" block.

**Recognizer (concrete).** A comparator/op-amp-like IC `Ucmp` (≥3-pin; confirm with
lib_id prefix `Comparator:*`/`Amplifier_Operational:*` or `pin_type=open_collector`
on an output pad when available). Identify its `+`/`-`/`OUT` pins by name when a real
symbol is present (`catalog.pin_name` returns `"+"`,`"-"`), else by the
connectivity below. **The distinctive predicate (this is what `fb_divider` does NOT
own):** a 2-pin `R_fb` whose two nets are `{net(OUT), net(one input pin)}` — i.e. a
resistor **directly bridging the comparator's own output to its own non-inverting
input**. That OUT→+IN positive-feedback resistor is the hysteresis signature and is
absent from `fb_divider` (whose Rs go IC-pin→other-R→rail, never IC-OUT→IC-IN). To
avoid false-trigger on an op-amp's *negative* feedback (OUT→`-`), prefer the
feedback R landing on the `+`/non-inverting pin when pin names are available; when
names are unavailable, accept either input but require an **input divider/reference
present** on the *other* input (so it reads as a thresholding stage, not a linear
amplifier).

**Idiomatic KiCad drawing.** Comparator as the op-amp triangle, `+`/`-` on the left
stacked, OUT on the right, V+ up / V- (or GND) down. Hysteresis R drawn as a
horizontal feedback path **above** the triangle from OUT back to `+`. Input divider
drawn vertically on the left into the `+` (or `-`) pin. This is the canonical
electronics-notes/Microchip Schmitt drawing.

```
   Vref/in                V+
     │                     │
    [Rin]            ┌─────┴
     │      +(3) ┌───┤＼
     ├──────────►│    ＞──── OUT ──┬──►  (to logic / next stage)
     │      -(2) └───┤／           │
    [Rgnd]           └──┬──        │
     │                  │GND/V-    │
    GND          ┌──────────[Rfb]──┘   feedback OUT -> +IN  (hysteresis)
                 └──> back to +(3)
```

**Symbol requirements.** `Comparator:LM393` (dual; use **unit 1** for the gate
`{1=OUT,2=-,3=+}` + **unit 3** for power `{4=V-,8=V+}`, same `ref`), or
`Comparator:LM311` (single, OUT=`7` is `open_collector`, V+=`8`, V-=`4`), or a
single op-amp `Amplifier_Operational:*`. The motif must emit the **power unit** body
too (one extra `PartSpec` at `ref`, `unit=3` for LM393) and place V+/V- glyphs. No
custom symbol needed.

**Tier recommendation: Tier-A Primitive.** The triangle + feedback-R + input
divider is a coherent local block with internal wiring and a mandatory power-unit
placement that the generic placer cannot reconstruct (same rationale the oscillator
primitive cites for owning its disjoint legs). Emit the triangle pose, the OUT→+IN
feedback wire, the input divider column, V+/V- power glyphs, and `handled_nets` for
the feedback net + input-divider tap. Interaction: it sits *upstream* of the
`indicator` lever — if OUT then drives an R+LED, **leave that to `stat_fanout`**
(claim only up to OUT). No collision with `fb_divider` because the feedback R is
IC-internal (OUT→IN), never R-to-rail.

**Minimal fixture sketch** (`comparator_hysteresis/spec.json`):
```
parts: U1 Comparator:LM393 unit1 (OUT/-/+); U1 Comparator:LM393 unit3 (power, same ref);
       Rin 100k; Rg 100k; Rfb 1M; (optional Rpu pull-up -> see motif 3)
nets:  VSENSE [[Rin,1]]; THR [[Rin,2],[Rg,1],[U1,3],[Rfb,2]]; GND [[Rg,2],[U1,4]];
       OUT [[U1,1],[Rfb,1]]; V+ [[U1,8]]
```
Decoy: `opamp_neg_fb` — feedback R from OUT to `-` with no input reference → linear
amp, motif must **not** fire (guards the +IN-only / reference-present rule).

**Risks / open questions.** (1) Distinguishing hysteresis (+IN feedback) from a
linear op-amp (−IN feedback) is **only reliable when pin names resolve**; under
placeholder symbols both inputs look alike — the "reference-on-other-input" backstop
is the mitigation but needs corpus validation against `opamp_inverter`. (2) The
mandatory second power-unit `PartSpec` is a spec-authoring requirement — flag for the
fixture authors. (3) Open-drain output handling overlaps motif 3; compose them (this
primitive places the triangle, motif 3's lever adds the pull-up) rather than
duplicating.

Sources: [Electronics-Notes op-amp Schmitt trigger (positive feedback resistor, two thresholds)](https://www.electronics-notes.com/articles/analogue_circuits/operational-amplifier-op-amp/schmitt-trigger.php),
[Microchip Developer Help — comparators with hysteresis](https://developerhelp.microchip.com/xwiki/bin/view/products/amplifiers-linear/operational-amplifier-ics/introduction/comparators-with-hysteresis-schmitt-trigger/),
[AllAboutCircuits hysteresis comparator (R2/R1 ratio, Vref)](https://www.allaboutcircuits.com/tools/hysteresis-comparator-calculator/),
[LibreTexts 7.5 Comparators](https://eng.libretexts.org/Bookshelves/Electrical_Engineering/Electronics/Operational_Amplifiers_and_Linear_Integrated_Circuits_-_Theory_and_Application_(Fiore)/07:_Nonlinear_Circuits/7.05:_Comparators).

---

## 3. Open-drain (open-collector) comparator output + pull-up  ★ high frequency, crisp

**Variants.** (a) *Simple pull-up* — Rpu from OUT to logic V+. (b) *Pull-up + LED
indicator* — OUT also sinks an LED (open-drain drives an indicator). (c) *Wired-AND
/ wired-OR bus* — multiple open-drain OUTs tied to **one** shared pull-up (this is
the bridge to the window comparator, motif 5). The LM393/LM339/LM311 outputs are
**open-collector NPN and physically cannot source current** — a pull-up is
mandatory, so this motif is present on essentially every comparator instance.

**Recognizer (concrete).** A comparator output pad (`pin_type == "open_collector"`,
or — placeholder-safe — the OUT pin identified by motif 2's gate recognizer) whose
net contains a 2-pin `R_pu` with the R's **other** net being a supply rail
(`power_symbol_for(net)` truthy, or a ≥2-member non-GND rail). Distinguish from a
plain signal pull-up (the `indicator`/EN-pullup case) by requiring the pulled-up pin
to be a **comparator/driver OUTPUT**, not an input pin — i.e. the net has a single
driving open-drain source. For variant (c), the same net carries **≥2** open-drain
OUTs and exactly one `R_pu` → mark as wired-AND.

**Idiomatic KiCad drawing.** Pull-up `R_pu` drawn **vertically above OUT** up to the
V+ rail glyph; OUT continues horizontally to the load/next stage. For wired-AND, the
shared pull-up sits above the *junction* of the tied outputs.

```
        V+
         │
       [Rpu]          mandatory: open-drain cannot source
         │
 OUT ────┴────────►  (logic / LED / next stage)
  ▲
 (open-drain comparator output)
```

**Symbol requirements.** None new — pull-up is `Device:R`, rail is a `PowerSym`. The
comparator symbol is whatever motif 2/5 placed.

**Tier recommendation: Tier-B Lever** (default-OFF, selector-gated), *not* a
standalone primitive — because the comparator triangle is already owned by motif 2
(or the generic placer), and all this motif does is **pin the pull-up into the
OUT→V+ column** so the solver can't scatter it into a rail-climbing crossing. This
is structurally identical to the existing **`pullup_column`** lever (rank 11), which
already pins a *broken pull-up fan* to its clean seed and gates on a present
lethal/HARD. **Recommendation: extend `detect_pullup_fan` / the `pullup_column`
lever's detector to recognize the open-drain-output case** rather than adding a new
lever — its `Improvement` (serialized `(lethal,HARD)` ↓ strictly) and relaxed
`GuardPolicy` already fit. Interaction with `indicator`: if variant (b), the LED
chain is the `stat_fanout` lever's job; this lever handles only the pull-up R, and
the two must be ordered (pull-up column before/independent of LED fan) — they touch
different parts so they compose.

**Minimal fixture sketch.** Fold into motif 2's `comparator_hysteresis` fixture by
adding `Rpu` on `OUT`→`V+`. A dedicated `comparator_wired_and/spec.json` exercises
variant (c) with two LM393 units' OUTs tied to one Rpu (also seeds motif 5).

**Risks / open questions.** (1) Must not re-fire on EN/signal pull-ups already owned
by the `indicator` decoy logic — gate on "pulled-up pin is an OUTPUT-typed /
driver pin." (2) Whether to truly reuse `pullup_column` vs. add a sibling lever is an
implementation call; reuse is cleaner but its trigger currently keys off
`detect_pullup_fan`'s seed geometry — confirm that detector generalizes to a
single open-drain OUT. (3) `open_collector` pin-type is invisible under placeholder
symbols → fall back to motif-2's OUT identification.

Sources: [onsemi LM393 datasheet (open-drain/open-collector NPN output, sink-only)](https://www.onsemi.com/download/data-sheet/pdf/lm393-d.pdf),
[TI LM393 (open-collector output)](https://www.ti.com/lit/ds/symlink/lm393.pdf),
[learningaboutelectronics LM393 (external pull-up required)](https://www.learningaboutelectronics.com/Articles/LM393-voltage-comparator-circuit.php).

---

## 4. Resistor bias string / level-set divider (multi-tap)  ★ complements `fb_divider`

**Variants.** (a) *Two-tap bias string* — a rail→R→tap→R→GND column feeding **a
comparator/IC input** (sets a threshold/bias). (b) *Multi-tap ladder* — ≥3 series R
between rail and GND with **multiple taps to multiple input pins** (window-comparator
threshold string, multi-level detector, R-2R-ish bias). (c) *Single level-set
divider* feeding one input — the thresholding sibling of `fb_divider` but the tap
goes to an **input/sense pin, not a feedback pin, and there is no IC-output in the
loop**. Ubiquitous in any analog front-end.

**Recognizer (concrete).** A chain of ≥2 two-pin `R` connected in series
(R1.b≡R2.a, …) whose **top** net is a supply rail (`power_symbol_for` truthy) and
whose **bottom** net is GND, with one or more **interior tap nets each joining
exactly one ≥3-pin IC input pin** (and no IC output pin on any chain net). The
"series chain rail→…→GND" topology + "tap to an *input*" is what separates it from:
- `fb_divider` (tap goes to a regulator **FB** pin and the divider's job is the
  control loop — there the IC drives Vout which feeds the top of the divider, a
  *loop*; here it's an *open* rail→GND string with no return path through the IC);
- `pin_anchor_bus` (those are R's on *adjacent* pins each as an independent
  series/pull-up element, not a rail→GND ladder).

**Why it doesn't duplicate `fb_divider`.** `_has_fb_divider` requires "≥1 R bleeds
to a power rail" but is agnostic about whether the string is a *closed feedback
loop* or an *open bias ladder*. The discriminator: in a bias string **both ends are
rails** (V+ at top, GND at bottom) and the IC pin is a *high-impedance input on a
mid tap*; in fb_divider the **top of the string is the IC's own regulated OUTPUT**
(Vout net contains the IC's output pin). So: this recognizer requires the chain's
top net to be a **named supply rail that the IC does not drive**, fb_divider's case
has the top net == the IC's output. Implement the discriminator as: "top net has a
power glyph AND no IC output pin is on the top net."

**Idiomatic KiCad drawing.** Vertical resistor column, rail glyph at top, GND glyph
at bottom, each tap stubs **horizontally to its IC input pin**. Taps in pin order
(top tap → top input pin) to avoid wire crossings.

```
   V+
    │
   [R1]
    ├───────► IN_HI   (upper threshold tap -> comparator -)
   [R2]
    ├───────► IN_LO   (lower threshold tap -> comparator +)
   [R3]
    │
   GND
```

**Symbol requirements.** `Device:R` only; rail/GND `PowerSym`. No custom symbol.

**Tier recommendation: Tier-B Lever**, reusing the `pin_anchor` machinery. A bias
string is a *placement* concern (align the column + order the taps), not a fixed
geometric block with novel wiring — the generic router already wires rail→R→R→GND
fine once the column is aligned. **Add a detector `_has_bias_string(circuit, parts)`
in `detectors.py`** (sibling to `_has_fb_divider`, sharing the series-chain walk) and
a `Lever("pin_anchor_bias", rank≈4.5, ...)` whose candidate is `{"pin_anchor": True}`
and whose `Improvement` is bus-scatter→aligned (reuse `_signal_bus_scatter` or a
column-spread metric) with the default `GuardPolicy`. Interaction: it must be
**mutually exclusive with `fb_divider`** at the trigger level (the top-net
discriminator guarantees this); place its rank adjacent to `pin_anchor_fb` so the
fold tries the right one. When this string feeds a window comparator (motif 5), the
primitive there claims it instead — so the lever's trigger should yield if motif 5's
primitive already handled those parts (`handled_parts` check).

**Minimal fixture sketch** (`bias_string_threshold/spec.json`): a 3-R ladder V+→GND
with two taps to a `Conn_01x06` IC's two input pins, plus a decoy net proving the tap
goes to an input (not an output/FB). Pair with `level_set_divider` (single 2-R divider
→ one input) to exercise variant (c) against the `fb_divider` boundary.

**Risks / open questions.** (1) The top-net discriminator is the whole ballgame — it
must be validated that `regulator_with_fb_and_indicator` still routes through
`fb_divider` (the Vout net carries `U1/6`, an output) and a new bias-string fixture
routes through this lever; a combo-identity gate is mandatory. (2) "IC input pin" is
hard to assert under placeholder symbols (no pin direction) — fall back to "tap net
joins exactly one ≥3-pin IC and the chain is rail-to-GND," accepting some over-trigger
risk, then let the lex gate decide. (3) Decide whether single-divider (variant c) is
worth its own trigger or should be merged here to avoid yet another near-`fb_divider`
detector.

Sources: [TI LM4040 (Rs bias-current sizing, divider string)](https://ww1.microchip.com/downloads/aemDocuments/documents/OTH/ProductDocuments/DataSheets/LM4040-41-Precision-Micropower-Shunt-Voltage-Reference-DS20005757B.pdf),
[components101 LM393 window-comparator threshold string](https://components101.com/ics/lm393-low-offset-voltage-dual-comparators).

---

## 5. Window comparator (dual comparator + threshold string + wired-AND)  ★ composite

**Variants.** (a) *LED/flag window* — two comparators, V_in to both, upper/lower
thresholds from a 3-R bias string, OUTs wired-AND to one pull-up + LED → "in-window"
flag. (b) *Out-of-window* (wired-OR / inverted). (c) *Quad-packed* (LM339) doing two
independent windows. Common in battery/UVLO/over-temp monitoring.

**Recognizer (concrete).** Compose motifs 2/3/4: **two comparator gates** (two units
of one dual `Comparator:*`, or two single comparators) such that (i) one shared
`V_in` net reaches **one input of each** comparator, (ii) the **other** input of
each comparator is fed by a **different tap of one shared bias string** (motif 4
topology), and (iii) the **two OUT pins are tied together** through a single shared
pull-up (motif 3 variant c). All three conditions → window comparator.

**Idiomatic KiCad drawing.** Bias string as a vertical column on the left; the two
comparator triangles stacked (upper comparator up, lower down) with V_in entering
both from the left; OUTs merging on the right into one pull-up node → flag.

```
  V+         V+
   │          │
  [R1]      [Rpu]
   ├──►-(2)U1a ＼            in-window flag
  [R2]          ＞──┬───────►
   │   +(3)U1a ／   │
   ├──Vin──┐        │   (wired-AND of two open-drain OUTs
  [R3]     ├──►+U1b │        through one shared pull-up)
   │       └──►-U1b ／──┘
  GND
```

**Symbol requirements.** `Comparator:LM393` using **both** gate units (`unit1`
`{1,2,3}` and `unit2` `{5,6,7}`) **plus** the shared power unit (`unit3` `{4,8}`) —
three `PartSpec`s, one `ref`. (LM339 for two windows: units 1–4 + power unit 5.)

**Tier recommendation: Tier-A Primitive** that **composes** motifs 2+3+4 rather than
re-deriving them: it claims the two gates, the bias string, and the wired-AND pull-up
as one block, emitting the dual-triangle + column layout and `handled_nets` for the
internal thresholds and the tied-OUT node. Rank it lower than 1–4 because the
recognizer is the heaviest (3-way composition) and the frequency lower. Interaction:
**must run before** the motif-4 bias-string lever and the motif-3 pull-up lever and
add their parts to `handled_parts` so those levers yield (the `apply_templates`
`handled_parts` set is exactly the mechanism). No `fb_divider` collision (no IC
output in the string; the string is rail→GND).

**Minimal fixture sketch** (`window_comparator/spec.json`): one LM393 (two gate units
+ power unit), a 3-R string V+→GND with the two interior taps to U1a.- and U1b.+
respectively, V_in to U1a.+ and U1b.-, U1a.OUT≡U1b.OUT≡Rpu→V+, plus an LED to GND.

**Risks / open questions.** (1) High composition complexity → biggest false-trigger
surface; gate it strictly on **all three** conditions and the dual-comparator unit
structure. (2) The "which input gets V_in vs threshold" assignment determines
in-window vs out-of-window and the triangle stacking — needs pin-name resolution
(reliable only with real symbols); under placeholders, pick a deterministic
assignment and rely on the lex gate. (3) Verify two `PartSpec`s sharing a `ref` at
different units place coherently (the multi-unit path is exercised by op-amp
fixtures but not yet by a comparator window — likely the single biggest new-code risk
in the whole family).

Sources: [learningaboutelectronics LM393 window comparator](https://www.learningaboutelectronics.com/Articles/LM393-voltage-comparator-circuit.php),
[components101 LM393 (dual comparator, window config)](https://components101.com/ics/lm393-low-offset-voltage-dual-comparators),
[onsemi LM393 (two independent comparators, open-collector)](https://www.onsemi.com/download/data-sheet/pdf/lm393-d.pdf).

---

## 6. RC power-on reset (POR) network  ★ crisp, distinct from decoupler

**Variants.** (a) *Basic RC* — R from VCC to the RESET node, C from RESET node to
GND; node drives an active-LOW MCU `RESET`/`NRST` pin. (b) *RC + discharge diode* —
add a diode across R (cathode at VCC) so C dumps fast on power-down for a clean
re-arm. (c) *RC + button* — a momentary switch from RESET node to GND. Present on a
large fraction of MCU/CPLD boards lacking an internal POR.

**Recognizer (concrete).** A net `N_rst` that simultaneously: (i) joins **exactly one
2-pin `R`** whose other net is a supply rail, (ii) joins **exactly one 2-pin `C`**
whose other net is GND, and (iii) joins **exactly one ≥3-pin IC pin** (the reset
pin). Optional: a 2-pin diode `D` whose nets are `{rail, N_rst}` (variant b). The
"R-to-rail **and** C-to-GND **meeting at an IC pin**" triad is the signature.

**Why it's not the decoupler.** The decoupler primitive (`_looks_like_decoupler`)
matches a cap **directly across a rail and GND at a power pin**; the POR cap sits on
a **signal (reset) node**, not across the rail, and is paired with a series R to the
rail. The triad (R-to-rail + C-to-GND + shared signal node + IC pin) is disjoint from
both decoupler (no series R, cap is rail↔GND) and `fb_divider` (no second R, no
rail-to-rail string). It also differs from a plain RC filter on a signal because one
leg goes to a **power rail** (charging path), not signal-to-signal.

**Idiomatic KiCad drawing.** R vertical from VCC down to the RESET node; C vertical
from the RESET node down to GND; the node stubs horizontally to the IC reset pin;
optional diode drawn in parallel with R (anode at node, cathode at VCC).

```
        VCC
     ┌───┴───┐
    [R]    (D)   optional fast-discharge diode (cathode up to VCC)
     │  ◄────┘
     ├──────────►  RESET / NRST  (to MCU reset pin)
    [C]
     │
    GND
```

**Symbol requirements.** `Device:R`, `Device:C`, optional `Device:D`; `PowerSym` for
VCC + GND. No custom symbol.

**Tier recommendation: Tier-A Primitive.** It's a small fixed block (R/C/optional D)
with a mandatory drawn arrangement (R above C, node to the reset pin) that the
generic placer scatters — same justification as the decoupler primitive but a
distinct topology. Emit `placed_parts` {R, C, D?}, the VCC→R→node→C→GND `wires`, the
VCC/GND `PowerSym`s, and `handled_nets` = {reset node's R/C internal segments}; leave
the IC reset-pin stub to the generic router so the IC stays placed by its cluster.
Interaction: none with `fb_divider`/`indicator` (different topology), but it **must
not** let the decoupler primitive also claim the C — coordinate via `handled_parts`
or a `_looks_like_decoupler` exclusion (the decoupler already supports an
`exclude_decaps` set — reuse it).

**Minimal fixture sketch** (`rc_power_on_reset/spec.json`):
```
parts: U1 Conn_01x04 (MCU, pin4=NRST); R1 100k Device:R; C1 100nF Device:C; D1 Device:D(opt)
nets:  VCC   [[R1,1],[D1,2]]
       NRST  [[R1,2],[C1,1],[U1,4],[D1,1]]
       GND   [[C1,2]]
```
Decoy: `rc_filter_signal` — R and C both on signal nets (neither to a rail) → must
**not** fire (guards the "R-to-rail + C-to-GND" requirement). Also verify it doesn't
steal `C1` from a real decoupler in a combined fixture.

**Risks / open questions.** (1) Cap-ownership hand-off with the decoupler primitive
is the main integration risk — the POR cap *looks* like a decap to a loose detector;
the "cap's other net is a *signal* reset node, not the rail" check is the
discriminator and must be airtight. (2) Active-high vs active-low reset changes the
diode orientation but not the recognizer. (3) Under placeholder IC symbols the
"reset pin" is just "an IC pin" — acceptable, since the R/C triad already uniquely
identifies the motif.

Sources: [pcb-hero MCU power-on reset (RC, R charges C, node to reset pin)](https://www.pcb-hero.com/blogs/lisas-column/the-working-principle-of-the-mcu-reset-circuit-the-mcu-power-on-reset-circuit-diagram-sharing),
[ST AN2017 — different ways to reset (RC + discharge diode)](https://www.st.com/resource/en/application_note/an2017-different-ways-to-reset-st7-microcontroller-stmicroelectronics.pdf),
[Microchip reset section (RC reset behavior)](http://ww1.microchip.com/downloads/en/devicedoc/31003a.pdf).

---

## 7. Series voltage reference + bypass  ☆ lowest unique value → DEFER / Tier-B note

**Variants.** (a) *3-pin series ref* (`ADR42x`, `REF30xx`, `LM4128`, `MAX6126`) —
VIN, GND, VOUT with an output bypass C. (b) *Series ref + output divider* (rare;
collapses into motif 4 if a divider is present). Used where a *low-noise sourcing*
reference is needed instead of a shunt.

**Recognizer (concrete).** A part with lib_id prefix in a small reference-IC
allow-list (`Reference_Voltage:ADR4*`, `REF30*`, `LM4128*`, `MAX6*`) **and** the
3-terminal VIN/GND/VOUT shape (a `power_in` pin on a rail, a GND pin, an `output`
pin with a bypass C). Optionally a series input R.

**Idiomatic KiCad drawing.** Identical to a 3-pin LDO: VIN top-left, GND bottom,
VOUT right, input + output bypass caps flanking — VIN at top, GND at bottom (the
project's standard regulator orientation).

```
   VIN ──┬──[ Uref ]──┬── VOUT
        [Cin]   │    [Cout]
         │     GND     │
        GND     │     GND
```

**Symbol requirements.** Stock `Reference_Voltage:ADR420ARMZ` (`2`=VIN, `4`=GND,
`6`=OUT) etc. No custom symbol.

**Tier recommendation: DEFER (or thin Tier-B note).** A series reference is
*electrically and visually a 3-pin regulator*, and the existing regulator-cluster
placement + `decoupler` primitive (which already snaps the VIN/VOUT bypass caps to
their power pins) **already produce the idiomatic drawing**. There is little net-new
layout intelligence to add; building a dedicated primitive would mostly re-create the
decoupler+regulator behavior. **Recommendation:** ship motifs 1–6 first; if the
corpus later shows series refs laying out poorly, add a *recognizer only* that tags
the part as "regulator-like" so the existing cluster/orientation logic treats it
consistently — no new emit path. Interaction: the bypass C is the decoupler
primitive's job (leave it); no `fb_divider` interaction unless a divider is added
(then motif 4 owns the divider).

**Minimal fixture sketch.** `series_vref/spec.json`: `ADR420ARMZ` with VIN rail +
Cin, GND, VOUT + Cout — primarily a regression check that the **existing** placement
handles it cleanly (a "should already work" fixture), not a new-primitive test.

**Risks / open questions.** (1) Confirm the existing regulator/decoupler path
already orients VIN-up/GND-down for a reference IC; if yes, no new code. (2) The
reference-IC allow-list is open-ended (many part numbers) — keep it a prefix list and
accept that exotic refs fall back to generic placement. (3) If a series ref *with* an
output divider shows up, ensure motif 4 (bias string) vs `fb_divider` resolves
correctly (the ref's VOUT is an *output*, so `fb_divider` could claim it — same
discriminator as motif 4).

Sources: [TI LM4040 (shunt vs series distinction)](https://www.ti.com/product/LM4040),
[Analog Devices ADR42x series references](https://www.analog.com/en/products/lm4040.html).

---

# Summary ranking + tier map

| # | Motif | Tier | Owns / claims | Complements (no-collide with) |
|---|---|---|---|---|
| 1 | TL431 shunt reference + divider | **A** primitive | TL431 + REF divider + bias Rs, GND glyph | pre-empts `fb_divider` (TL431 is a ref, not a regulator) |
| 2 | Comparator w/ hysteresis (Schmitt) | **A** primitive | triangle + OUT→+IN feedback R + input divider + power unit | not `fb_divider` (feedback is IC-internal, not R-to-rail); hands OUT to `indicator` |
| 3 | Open-drain output + pull-up | **B** lever (extend `pullup_column`) | pull-up R into OUT→V+ column | distinct from EN/signal pull-up (`indicator`); composes w/ 2 & 5 |
| 4 | Resistor bias string / level-set divider | **B** lever (`pin_anchor`) | rail→…→GND ladder + tap alignment | mutually exclusive w/ `fb_divider` via top-net discriminator |
| 5 | Window comparator | **A** primitive (composes 2+3+4) | 2 gates + bias string + wired-AND pull-up | claims parts so levers 3/4 yield |
| 6 | RC power-on reset | **A** primitive | R/C/(D) reset network | distinct from decoupler (cap on signal node); reuse `exclude_decaps` |
| 7 | Series voltage reference | **DEFER** / recognizer-only | (none new) | existing regulator+decoupler path already draws it |

**Build order recommendation:** 1 (TL431) and 6 (POR) first — crispest recognizers,
zero ambiguity, immediate corpus value, and they exercise the two distinct
hand-off mechanisms (`handled_parts` vs `exclude_decaps`). Then 2 (hysteresis) and 3
(pull-up, as a `pullup_column` extension). Then 4 (bias string) with its mandatory
`fb_divider` combo-identity gate. Then 5 (window) as the composition capstone (and
the multi-unit-comparator stress test). Defer 7.

**Single biggest cross-cutting risk:** every comparator motif (2, 3, 5) depends on
**multi-unit emission** — one `ref`, multiple `PartSpec`s at different `unit`s,
including the shared power unit (LM393 unit 3 = V±). This path is exercised today
only by op-amp fixtures; a dual-comparator window is new territory and should get an
early standalone unit test (`U1`@unit1 + `U1`@unit2 + `U1`@unit3 place coherently and
`pin_world(ref,pad)` resolves per-unit) before any of the comparator primitives are
wired into the selector.

**Recognizer-robustness caveat (applies to all):** the hand-authored fixtures model
ICs with placeholder `Connector_Generic:Conn_01x0N` symbols, so `pin_type`
(`open_collector`) and pin-name (`+`/`-`/`K`/`REF`) resolution are **unavailable on
those fixtures**. Each recognizer above is therefore specified to gate on
connectivity + `ref`/`role`/`value`/pin-count, using symbol-derived signals only as
confirmation — matching how `_has_fb_divider` and `_detect_indicator_motif` are
already written. New fixtures should be authored with the **real** comparator/TL431
symbols so the confirming signals can also be regression-tested.
