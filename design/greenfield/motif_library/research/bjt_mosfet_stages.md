# Motif family research: Discrete BJT / MOSFET stage motifs

Research deliverable for the `sch_gd` schematic auto-layout system. Grounds each
motif in real engineering schematic convention, then maps it onto the system's
recognize-then-draw extension API (Tier-A `Primitive` / Tier-B `Lever`).

**Scope:** single- and dual-transistor discrete stages — switches (low/high
side), followers, common-emitter/source amplifiers, level shifters, current
sources/sinks/mirrors, complementary push-pull, back-to-back FET load switch,
and the RC-snubber add-on. (Multi-transistor *integrated* gate-driver-IC +
half-bridge is treated as a placement/cluster problem, not a discrete-stage
motif — see Appendix A.)

---

## 0. Cross-cutting facts (read once, apply to every motif)

These are ground truth for the recognizers and emitters below; stated once so
each motif section stays short.

### 0.1 Transistor recognition primitive
The codebase already has the device test:
`kicad_mcp/authoring/sch_gd/_util.py::_is_transistor_ref(ref, parts)` — true when
the ref starts with `Q*` **or** the value/lib_id names a transistor
(`mosfet|fet|transistor|npn|pnp|bjt`). Every motif below starts from "find a
3-terminal device" = a ref with exactly 3 distinct pads on nets for which
`_is_transistor_ref` holds. The 3 terminals are then **classified by what hangs
off each**, never by subgraph isomorphism (per the system's stated design).

### 0.2 The pin-numbering trap (verified on this install — load-bearing)
The brief assumed `Device:Q_NMOS_GSD` / `Q_NPN_BCE`. **That is mainline-KiCad
naming and is NOT what this machine's Device library ships.** Verified against
`~/.local/opt/AppDir/share/kicad/symbols/Device.kicad_symdir`:

| lib_id present | pad **numbers** (the strings `pin_world(ref, pad)` wants) | pad names |
|---|---|---|
| `Device:Q_NMOS`, `Device:Q_PMOS` | **`"G"`, `"S"`, `"D"`** (letters!) | G/S/D |
| `Device:Q_NPN`, `Device:Q_PNP` | **`"B"`, `"C"`, `"E"`** (letters!) | B/C/E |
| `Device:Q_NJFET_GSD` / `Q_PJFET_GSD` | `"1"=G, "2"=S, "3"=D` | G/S/D |
| `Device:Q_NJFET_DGS` | `"1"=D, "2"=G, "3"=S` | |
| `Device:Q_NPN_CurrentMirror` (dual) | `"C1","C2","E1","E2","B"` | |
| `Device:Q_NPN_BRT`, `Q_*_Darlington` | (extended/packaged) | |

The MOSFET **GSD/BCE numeric-pin variants the brief names do not exist in this
library at all** — only the generic letter-pin `Q_NMOS`/`Q_NPN` and the JFET
`*_GSD`/`*_DGS` numeric variants. Packaged parts (`2N7002`, `BSS138`) are
mainline KiCad `(extends "Q_NMOS_GSD")` derived symbols; the catalog
(`sch/symbol_catalog.py`) DOES flatten `(extends …)` (LM358→LM2904 precedent at
lines 50–64), so an injected `_lib_symbols` 2N7002 resolves — **but its pad
numbers follow whatever base it extends** (numeric "1/2/3" upstream, letters
here).

**Consequences for every emitter below — non-negotiable:**
1. **Never hardcode a pad string** (`"1"`, `"G"`, `"D"`). Resolve terminal
   identity *functionally*: query which of the device's 3 pads sits on the
   gate/base net, which on the drain/collector net, which on the
   source/emitter net, using `_pad_on_net(circuit, ref, pad)` (already imported
   in `lane_arbiter.py`). The recognizer hands the emitter `(gate_pad,
   drain_pad, source_pad)` strings; the emitter only ever calls
   `pin_world(ref, gate_pad)` etc.
2. The repo **authoring convention** (seen in `mosfet_gate_drive/spec.json`) is
   to stand transistors up as `Connector_Generic:Conn_01x03` with numeric pads
   `1=G/B, 2=S/E, 3=D/C` and a `purpose` note "HAND-AUTHOR: swap to
   Device:Q_NMOS_GSD". So a recognizer keying on **symbol prefix is unsafe** —
   key on `_is_transistor_ref` (which catches the `Q*` ref) **plus** a
   net-role classification, and tolerate the 3-pin-connector stand-in.
3. Because pad *names* differ across symbols, the only portable terminal
   discriminator is **net role** (what's GND-ward, what's rail-ward, what's the
   signal-in). The classification logic in §0.4 is symbol-agnostic by design.

### 0.3 Canonical orientation (matches the system's existing "VIN top / GND bottom")
Every source/power text engineer draws these stages the same way, and it
coincides with the system's existing flow convention
(`default_rotation_for_footprint` docstring: pin-1-top → screen-top, VIN enters
top, GND exits bottom):

- **Transistor body vertical.** Drain/Collector terminal **UP** toward the load
  and the positive rail; Source/Emitter **DOWN** toward GND (for N-type
  low-side); Gate/Base enters from the **LEFT** through its series resistor.
- **Signal flows left→right, power flows top→bottom.** Gate drive comes in from
  the left (from the MCU/driver pin or input coupling cap); the switched
  output/load sits above the drain.
- **`power:GND` glyph at the bottom** of the source/emitter leg; **rail glyph
  (`+12V`, `+5V`, `VCC`) at the top** of the load. `power:PWR_FLAG` is required
  on any rail with no `power_out` driver (CLAUDE.md gotcha).
- High-side P-type and PNP **invert** this (source/emitter UP to the rail, drain
  DOWN to the load) — see §2.

These conventions are textbook: collector/drain to the supply-side load,
emitter/source to the common reference, base/gate driven through a series
resistor ([electronics-tutorials CE amp](https://www.electronics-tutorials.ws/amplifier/amp_2.html),
[MOSFET-as-switch](https://www.electronics-tutorials.ws/transistor/tran_7.html),
[baldengineer low vs high side](https://www.baldengineer.com/low-side-vs-high-side-transistor-switch.html)).

### 0.4 Terminal-role classification (shared sub-routine for all recognizers)
Given a transistor `Q` with pads `{p_g_or_b, p_sd1, p_sd2}` (gate/base found via
`pin input` pin-type or by elimination), classify the two power terminals:

```
for each non-gate pad p of Q:
    net = net_on(Q, p)
    if power_symbol_for(net) names a GND/VSS rail  -> p is the GROUND-side terminal
    elif power_symbol_for(net) names a +V rail      -> p is the SUPPLY-side terminal
    else                                            -> p is the LOAD/signal terminal
```
- **N-channel / NPN:** source/emitter = GND-side, drain/collector = load/supply-side.
- **P-channel / PNP:** source/emitter = supply-side, drain/collector = load/GND-side.
- The **gate/base pad** is the one whose net carries a series resistor toward a
  driver pin (switch/amp) or is the diode-connected short to the
  collector/drain (current mirror reference — §6).

This 3-way split (GND-side / supply-side / load-side) is the disambiguation
backbone: **switch vs amp vs follower vs source** all differ in *which terminal
is the common/AC-ground and which is the output*, which §0.4 already exposes.

### 0.5 Tier guidance (which API to use)
- **Tier-A `Primitive`** (`layer2_templates/`, the `decoupler.py`/`oscillator.py`
  pattern): use when the motif is a **tight, self-contained geometric group**
  whose canonical drawing the generic placer/router cannot reconstruct (it owns
  positions, and optionally wires + `handled_nets`). Best for the stages where
  the *internal* arrangement (transistor + its 2–4 satellites) is the whole
  problem.
- **Tier-B `Lever`** (`registry.py::LEVERS` + `layer3_judgment/detectors.py`):
  use when the motif is really a **placement re-arrangement of an existing
  chain** that must be **default-OFF, selector-gated, and win only by improving
  the serialized `(lethal,hard,soft,cosmetic)` lex**. Best when the risk of
  perturbing other fixtures is high (the `coupled_mirror` / `lane_arbiter`
  discipline). **`lane_arbiter` already detects a low-side gate-drive chain**
  (`_detect_gate_drive_motif`) and lanes it beside one IC pin — several motifs
  below should *extend that detector* rather than add a parallel one.

---

## RANKED MOTIF LIST

Ranking weighs (a) frequency in real boards, (b) how badly the generic
placer/router mangles it today, (c) tractability in this API, (d) reuse of
existing precedent.

---

## 1. Low-side N-MOSFET / NPN switch  ★ keystone — build first

**When it appears:** the single most common discrete stage on digital boards —
MCU GPIO drives a FET/BJT that sinks a load (LED, relay coil, motor, solenoid,
buzzer) to GND. The repo already ships the fixture
(`tests/datasets/hand_authored_references/mosfet_gate_drive/spec.json`).

**Variants:** N-MOSFET (logic-level) | NPN BJT (adds base resistor sizing, no
pull-down strictly needed but common) | with **flyback diode** across an
inductive load | with **gate pull-down** Rgs.

**Recognizer (connectivity predicate):**
1. Find `Q` with `_is_transistor_ref` and N-type (value/lib contains `nmos`/`npn`
   or is the generic stand-in; default to N-type when source-terminal net is
   GND).
2. Classify terminals (§0.4): **source/emitter net == GND rail** (hard
   requirement — this is what makes it *low-side*).
3. **Gate/base net** carries exactly one 2-pin `R*` (the gate/base series
   resistor `Rg`) whose *other* net reaches a driver pin (a ≥3-pin IC pin) or a
   net label / port. Optionally a second 2-pin `R*` from gate→GND = **pull-down
   `Rgs`** (its other net is the GND rail). This is the
   `_detect_gate_drive_motif` shape already in `lane_arbiter.py`.
4. **Drain/collector net** reaches a **load**: a chain of 2-pin parts (`Rs`,
   `D1` LED, relay coil `L`, motor) terminating at a `+V` rail. Optionally a
   **flyback diode** `D` directly across the drain↔rail (cathode to rail/load
   top, anode to drain) — recognized as a 2-pin `D*` whose two nets are
   {drain net, rail}.

**Disambiguation (avoid false triggers):**
- vs **amplifier (§5):** a switch's gate/base R goes to a *digital* driver pin
  or label, and there is **no DC bias divider** on the gate/base and **no
  emitter/source degeneration resistor** between source/emitter and GND
  (source/emitter ties *directly* to GND). An amplifier has the
  emitter/source-to-GND path through `Re`/`Rs` (degeneration) and/or a bypass
  cap, plus an AC input coupling cap. → If source/emitter→GND is a *direct* net
  (no series R), it's a switch; if through `Re`, lean amp/source.
- vs **follower (§4):** a follower takes its output from the
  emitter/source, which is **not** GND — fails the §1.2 GND requirement.
- vs **current sink (§7):** a current sink's gate/base is held at a *fixed bias*
  (divider or reference), not driven by a logic pin, and the
  emitter/source-to-GND degeneration R is the defining sense element.

**Idiomatic KiCad drawing:**
```
              +12V
               │
            ┌──┴──┐   (load)
            │ Rs  │   Rs / relay coil / motor
            └──┬──┘
               │◄───┐   flyback diode D1 (anode=drain, cathode=load top)
              LOAD  │   (only for inductive loads)
               │────┘
   GPIO   Rg   │ D (drain, UP)
   ───[ ]──●───┤        Q1  (N-MOSFET / NPN, body VERTICAL)
            │  │ S (source, DOWN)
           Rgs │
            │  │
           GND GND
```
- Q vertical, **drain up** to the load, **source down** to GND.
- **Gate from the LEFT** through `Rg`; `Rgs` pull-down drops straight to GND
  beneath the gate node.
- Flyback diode **beside the load**, reverse-biased rail-to-drain.
- Gate R (10–500 Ω, suppresses ringing) and gate-to-source pull-down (~100 kΩ,
  holds the FET off when the driver is hi-Z) are standard
  ([Arduino forum on gate/pull-down R](https://forum.arduino.cc/t/resistor-configuration-on-mosfet-high-side-low-side-switches/643155),
  [thewanderingengineer low-side switch](https://thewanderingengineer.com/2016/11/15/n-channel-mosfet-low-side-switch/)).
- Flyback/"flywheel" diode across the inductive load, cathode to the +rail end,
  protects the FET from back-EMF
  ([electronics-tutorials MOSFET switch](https://www.electronics-tutorials.ws/transistor/tran_7.html)).

**Symbol requirements:** `Device:Q_NMOS` (pads `G/S/D`) or `Device:Q_NPN`
(`B/C/E`); the fixture stand-in is `Connector_Generic:Conn_01x03` (`1=G,2=S,3=D`).
Flyback diode `Device:D`. Resistors `Device:R`. **Resolve pads by net role
(§0.2), never by literal pad string.**

**Tier recommendation: extend the existing Tier-B `lane_arbiter` gate-drive
path, AND add a small Tier-A primitive for the standalone case.**
- `lane_arbiter._detect_gate_drive_motif` already finds `IC.pin → Rg → Q.gate
  (+Rpd) → load chain` and lanes the whole chain beside one IC pin — this is the
  *MCU-pin-adjacent* case and is already shipped. **Add flyback-diode awareness**
  to the chain BFS (currently it walks 2-pin parts but doesn't special-case the
  diode-across-load orientation).
- For a **standalone** low-side switch not hung off a single IC edge (gate driven
  by a label/port), add a Tier-A `SwitchStagePrimitive` that owns the
  transistor + Rg + Rpd + flyback positions and emits the vertical canonical
  group. Default the diode beside the load, drain-up.

**Minimal fixture sketch:** the existing `mosfet_gate_drive` is the seed. Add a
variant `low_side_relay` with an inductive load + explicit flyback diode:
`nets: GPIO→Rg→GATE→Q.gate(+Rpd→GND); +12V→Lcoil→DRAIN; DRAIN↔(D flyback)↔+12V;
Q.source→GND`.

**Risks / open questions:**
- **Gate-drive direction:** which side of `Rg` is the driver vs the gate? Resolve
  by "the gate-net pad of Q" vs "the other R pad reaching a ≥3-pin IC / label".
  Already solved in `_detect_gate_drive_motif`.
- **Flyback-diode association:** the diode's polarity (anode=drain) must be drawn
  reversed across the load. The recognizer knows the two nets; the **emitter
  must orient `Device:D` so its cathode points to the rail/load-top** — query
  which diode pad is on the rail net.
- **Inductive vs resistive load:** flyback only correct for inductive loads;
  drawing it across a resistive LED load is harmless but non-idiomatic. Treat the
  diode as optional/recognized-if-present, never synthesized.

---

## 2. High-side P-MOSFET / PNP switch  ★ second

**When it appears:** switching a grounded load's supply (so the load stays
referenced to GND), reverse-protection front-ends, power-gating a downstream
rail. P-channel high-side is the simple discrete idiom; N-channel high-side
needs a gate driver/charge pump (defer to Appendix A).

**Variants:** P-MOSFET high-side with **gate pull-UP** to source (Rgs holds it
off) + a **level-shift NPN/NMOS** pulling the gate low to turn it on (since the
gate must go *below* source by Vgs, an MCU at 3V3 can't drive a 12V-source PMOS
gate directly) | PNP high-side (base pulled up, NPN sink to turn on).

**Recognizer:**
1. `Q` P-type (`pmos`/`pnp` in value/lib, or source-terminal net == `+V` rail).
2. **Source/emitter net == a +V rail** (defines *high-side*).
3. **Drain/collector net == the load**, load's far side → GND.
4. **Gate/base net:** a pull-up `R` to the source rail (`Rgs`/`Rb`) **and**
   typically a small N-FET/NPN `Q2` whose drain/collector pulls the gate node
   down (the level-shift driver). Recognize the companion driver as a second
   transistor on the gate net whose own source/emitter is GND.

**Disambiguation:** the **source-on-rail** test is the clean separator from the
low-side §1 (source-on-GND). vs reverse-protection §9: a *single* high-side PMOS
with a driver is a switch; a back-to-back *pair* sharing source/drain is §9.

**Idiomatic KiCad drawing:**
```
            +12V ───────┬───────────●  S (source, UP — tied to rail)
                        │           │
                       Rgs(pull-up) │  Q1 P-MOSFET (body vertical)
                        │           │  D (drain, DOWN)
            gate ●──────┴───────────┤
              │   (driver pulls      │
             Q2  gate low to turn    │
            (NMOS on)                ▼ load
              │                     ┌┴┐
             GND                    │R│  grounded load
                                    └┬┘
                                    GND
```
- **Inverted from §1:** source UP to rail, drain DOWN to the grounded load.
- Gate pull-up resistor from gate to the source rail; the level-shift driver FET
  hangs off the gate, sinking to GND.
- High-side PMOS needs the gate driven *below* source to turn on; the resistor +
  small NPN/NMOS level-shifter is the standard discrete arrangement
  ([Utmel P-channel high-side](https://www.utmel.com/blog/categories/pcb/how-to-design-reliable-high-side-switching-circuits-with-p-channel-mosfets),
  [components101 PMOS reverse-protection](https://components101.com/articles/design-guide-pmos-mosfet-for-reverse-voltage-polarity-protection)).

**Symbol requirements:** `Device:Q_PMOS` (`G/S/D`) / `Device:Q_PNP` (`B/C/E`);
driver `Device:Q_NMOS`/`Q_NPN`. The vertical orientation must put **source at
top** — the emitter must rotate the PMOS so its source pad is the upper terminal
(query pad-on-rail-net → place that pad up).

**Tier recommendation: Tier-A `Primitive`** — the high-side group is a tight
2-transistor + 1-resistor cluster whose inversion the generic placer won't
produce. Emit positions + the gate-node wire; mark the gate/source nets handled.
Pair with a Tier-B lever only if it needs to relocate relative to a host IC.

**Minimal fixture sketch:** `high_side_pmos_switch`: `+12V→Q1.source; Q1.drain→
load R→GND; Rgs from +12V to GATE; GATE→Q2.drain; Q2.source→GND; Q2.gate→Rg→
GPIO`.

**Risks / open questions:**
- **Orientation flip is the whole risk** — get source-up wrong and the schematic
  reads as a broken low-side switch. The `power_symbol_for(net)` rail/GND test on
  the source net is the single source of truth.
- Two-transistor recognition can collide with the level-shifter §3 and push-pull
  §8 detectors — gate this motif on **source-on-rail + a grounded load on the
  drain**, which neither of those satisfies.

---

## 3. Discrete level shifter (N-FET open-drain / NPN open-collector)  ★ third

**When it appears:** bidirectional I²C/1-Wire level translation (the canonical
BSS138 + 2 pull-ups), or unidirectional logic translation. Extremely common on
mixed-voltage boards.

**Variants:** **bidirectional MOSFET** (one N-FET, pull-up each side, gate to the
low rail — the Philips AN97055 / SparkFun pattern) | **unidirectional
open-collector NPN** (input→Rb→base, collector→Rpu to the high rail = inverting
shifter).

**Recognizer:**
1. Single N-FET `Q`, gate net tied (directly or via R) to the **lower** supply
   rail (`VL`).
2. **Source net** has a pull-up `R` to `VL`; **drain net** has a pull-up `R` to
   the **higher** rail `VH`. Both source and drain are *signal* nets (each also
   reaches a port/IC pin), NOT power rails — this is the key separator from a
   switch.
3. (NPN open-collector variant) base via `Rb` to input; collector via `Rpu` to
   `VH`; emitter to GND.

**Disambiguation:** vs switch §1 — a level shifter's **drain/source are signal
nets with pull-ups to two DIFFERENT rails**, and the gate sits at a fixed rail,
not a driver. The "two pull-ups to two rails straddling one FET" signature is
distinctive and low-false-trigger.

**Idiomatic KiCad drawing:**
```
     VL ──┬── Rpu_L          VH ──┬── Rpu_H
          │                       │
   LV ────●── S   Q   D ──────────●──── HV
   side       (N-FET, gate=VL)         side
              G
              │
              VL
```
- FET often drawn **horizontal** here (source=LV side left, drain=HV side
  right) because the two bus sides are the dominant left/right flow; gate drops
  to VL. Pull-ups rise to their respective rails.
- Gate to the lowest supply VL, source to the LV bus, drain to the HV bus, one
  pull-up per side ([Adafruit AN97055 bidirectional shifter](https://cdn-shop.adafruit.com/datasheets/an97055.pdf),
  [PenguinTutor MOSFET level shift](https://penguintutor.com/electronics/mosfet-levelshift)).

**Symbol requirements:** `Device:Q_NMOS` (BSS138 is mainline
`(extends Q_NMOS_GSD)`); two `Device:R`. Two distinct rail glyphs (`+3V3`,
`+5V`) + GND for the gate.

**Tier recommendation: Tier-A `Primitive`.** The symmetric two-rail two-pull-up
arrangement around one FET is a fixed geometric template the generic placer can't
infer (it would scatter the two pull-ups). Emit the FET + both pull-ups in the
canonical straddle, mark the two signal nets handled.

**Minimal fixture sketch:** `i2c_level_shifter_bss138`: nets `SDA_LV→Q.source,
Rpl→+3V3; SDA_HV→Q.drain, Rph→+5V; Q.gate→+3V3; (repeat for SCL with Q2)`. (Pairs
well with the existing `i2c_bidir_ports` fixture's pull-up-fan precedent.)

**Risks / open questions:**
- **Which side is LV vs HV** matters for left/right placement — derive from the
  two rail glyph voltages if parseable, else default source-left.
- The bidirectional shifter has **two FET stages** (SDA + SCL) that should lane
  side-by-side — reuse `lane_arbiter`/`pullup_column` precedent for the pull-up
  columns.
- Gate-to-rail can be a direct net or through a resistor; accept both.

---

## 4. Emitter / source follower (common-collector / common-drain buffer)  ★ fourth

**When it appears:** impedance buffer / output driver where voltage gain ≈ 1 and
the output follows the input with high input-Z, low output-Z. Common on
reference buffers, headphone/line drivers, sensor front-ends.

**Variants:** NPN emitter follower (collector to +V, emitter to load+Re to GND) |
PNP (collector to GND) | N-FET source follower | with base bias divider + input
coupling cap.

**Recognizer:**
1. `Q` (NPN/N-FET typical).
2. **Collector/drain net == a +V rail directly** (the "common" terminal — AC
   grounded through the supply) — this is the defining test
   ([all-about-circuits common-collector](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/common-collector-amplifier/),
   [electronics-tutorials common-collector](https://www.electronics-tutorials.ws/amplifier/common-collector-amplifier.html)).
3. **Emitter/source net == the OUTPUT** — carries `Re`/`Rs` to GND **and** an
   output coupling cap / load (the output is taken from the emitter, not GND).
4. **Base/gate net** = input via coupling cap and/or a bias divider (two R's, one
   to +V one to GND).

**Disambiguation:** the **collector/drain-on-rail + output-on-emitter** pair is
exactly the *inverse* of the common-emitter amp §5 (which takes output from the
collector). The single cleanest discriminator: **where is the output coupling
cap / load — on the collector (=amp §5) or the emitter (=follower §4)?**

**Idiomatic KiCad drawing:**
```
            +V ──────────●  C (collector UP, tied to rail = "common")
                         │
   in ──||──●───[Rb1]──  │   Q (NPN, vertical)
   Cin      │            │
          [Rb2]          ● E (emitter) ──||── out
            │            │              Cout
           GND          [Re]
                         │
                        GND
```
- Collector to the rail (top), emitter to the output node + `Re` to GND (bottom),
  base from the left via the divider/coupling cap.

**Symbol requirements:** `Device:Q_NPN`/`Q_NMOS`; `Device:R` ×(2 bias + 1
emitter); `Device:C` ×(in/out coupling). Rail + GND glyphs.

**Tier recommendation: Tier-A `Primitive`.** The bias divider + degeneration +
coupling caps form a recognizable cluster; emit the vertical transistor with the
divider stacked on the left of the base, `Re` below the emitter, caps inline.

**Minimal fixture sketch:** `emitter_follower`: `+5V→Q.collector; IN→Cin→BASE;
+5V→Rb1→BASE; BASE→Rb2→GND; Q.emitter→Re→GND; Q.emitter→Cout→OUT`.

**Risks / open questions:**
- Distinguishing follower vs amp hinges on output-node detection — needs the
  coupling-cap-on-emitter-vs-collector heuristic; document it as the tiebreak.
- Bias-divider recognition overlaps the FB-divider motif (`_has_fb_divider`);
  scope by "divider feeds a transistor base/gate" so it doesn't double-fire.

---

## 5. Common-emitter / common-source amplifier  ★ fifth

**When it appears:** the canonical single-transistor voltage-gain stage
(inverting). Sensor amplifiers, simple gain blocks, comparator-ish stages.

**Variants:** CE BJT with `Rc` collector load, `Re` emitter degeneration (+
optional bypass cap `Ce`), base bias divider, in/out coupling caps | common-source
FET equivalent.

**Recognizer:**
1. `Q` (NPN/N-FET).
2. **Collector/drain net == the OUTPUT**, through `Rc`/`Rd` to +V **and** an
   output coupling cap / next stage (output taken from the collector — defining
   test, opposite of §4).
3. **Emitter/source** to GND via `Re`/`Rs` (degeneration), optionally bypassed by
   `Ce` to GND.
4. **Base/gate** = bias divider (Rb1 to +V, Rb2 to GND) + input coupling cap
   `Cin` ([electronics-tutorials CE amp](https://www.electronics-tutorials.ws/amplifier/amp_2.html),
   [all-about-circuits CE amp](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/common-emitter-amplifier/)).

**Disambiguation:** **output on collector** (§5) vs **output on emitter** (§4) vs
**collector→GND-load = switch** (§1). The presence of *both* `Rc` to rail AND `Re`
to GND AND a base bias divider is the strong CE-amp signature; a switch has
neither degeneration nor a bias divider.

**Idiomatic KiCad drawing:**
```
            +V ───[Rc]───●──||── out
                         │ Cout
   in ──||──●──[Rb1]──   │
   Cin      │         C  │
          [Rb2]  in→ B───┤ Q (NPN, vertical, output from COLLECTOR)
            │            │ E
           GND          [Re]──●──||─ GND  (Ce bypass optional)
                         │
                        GND
```

**Symbol requirements:** `Device:Q_NPN`/`Q_NMOS`; `Device:R` ×(Rc, Rb1, Rb2, Re);
`Device:C` ×(Cin, Cout, optional Ce). Rail + GND.

**Tier recommendation: Tier-A `Primitive`** (largest satellite count — 4 R + 2–3
C). High value because the generic placer scatters the 4-resistor bias network
badly; a canonical template (Rc above collector, divider left of base, Re below
emitter) is a big legibility win.

**Minimal fixture sketch:** `common_emitter_amp` with the full 4R/3C network as
above.

**Risks / open questions:**
- Highest part count → highest chance the recognizer mis-bins a satellite (e.g.
  treats `Re` as a switch's sense resistor). Build the §4/§5 pair together so the
  output-node tiebreak is shared.
- The emitter bypass cap `Ce` shares GND with `Re` — make sure the GND-side comb
  doesn't strand it.

---

## 6. Discrete current mirror (matched transistor pair)  ★ sixth

**When it appears:** bias generation, replicating a reference current to one or
more outputs; audio current sources, LED-string drivers. Two **matched**
transistors with a common base/gate and a diode-connected reference.

**Variants:** 2-NPN sink mirror | 2-PNP source mirror | with emitter degeneration
resistors (Widlar/ratio) | the dedicated `Device:Q_NPN_CurrentMirror` /
`Q_PNP_CurrentMirror` dual symbols.

**Recognizer:**
1. **Two** transistors `Qref`, `Qout` of the same polarity whose **base/gate nets
   are the SAME net** (bases/gates tied together).
2. `Qref` is **diode-connected**: its collector/drain net == its base/gate net
   (base shorted to collector) — the reference-side test
   ([all-about-circuits current-mirror](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/current-mirrors/),
   [Cadence current mirror](https://resources.pcb.cadence.com/blog/2023-current-mirrors-a-1-1-current-source)).
3. The common base/gate node is fed by a reference current (a resistor `Rref`
   from a rail into Qref's collector).
4. Both emitters/sources to the same reference (GND for NPN sink, +V for PNP
   source), optionally each via a matched degeneration R.

**Disambiguation:** the **base/gate-tied + one-leg-diode-connected** pair is a
near-unique fingerprint; nothing else shorts base-to-collector. vs push-pull §8
(complementary, opposite polarities, bases driven not tied) and back-to-back §9
(common source/drain, no base tie).

**Idiomatic KiCad drawing (NPN sink, mirror is symmetric):**
```
       +V ──[Rref]──┐         ┌──────●── Iout (load)
                    │         │
          (diode-   ● Cref    ● Cout
           conn)    │         │
              Bref──┼────●────┼──Bout   (bases TIED)
                    │    │    │
              Qref ─┤    │    ├─ Qout   (matched, drawn as a mirrored PAIR)
                    │ E       │ E
                  [Re1]     [Re2]
                    │         │
                   GND       GND
```
- Drawn as a **left-right mirrored pair** sharing a horizontal base rail; Qref's
  collector loops back to the base (diode-connect). Matching is visual — the two
  transistors are placed symmetrically.

**Symbol requirements:** `Device:Q_NPN`/`Q_PNP`, OR the purpose-built
`Device:Q_NPN_CurrentMirror` (pads `C1,C2,E1,E2,B`) which draws both halves as one
symbol — **note this dual symbol exists in this install** and may be the cleaner
emission target. Matched `Device:R` degeneration pair.

**Tier recommendation: Tier-B `Lever`** — strong precedent: the **`coupled_mirror`
lever already exists** and the name space is shared. A mirror is fundamentally a
*symmetry placement* (mirror Qout against Qref about the shared base rail), which
is exactly the lever idiom: default-OFF, gated on the base-tie + diode-connect
fingerprint, winning by reducing crossings/overlaps on the symmetric layout.
Reuse `_apply_coupled_mirror`'s `replace(part, mirror="y")` machinery.

**Minimal fixture sketch:** `bjt_current_mirror`: `+V→Rref→CREF; CREF==BASE
(diode-connect Qref); BASE→Qref.base & Qout.base; Qref.collector→CREF;
Qout.collector→IOUT load; both emitters→(Re)→GND`.

**Risks / open questions:**
- **Diode-connect detection:** "collector net IS the base net" must be tested
  exactly (same net name, not just shared). Easy to mis-detect if the short is
  drawn as two pads on one net.
- **Matching/symmetry:** the value of the motif is the *visual* matched pair;
  mirror geometry must keep the two transistors at the same Y and equal spacing.
- Multi-output mirrors (1 ref → N outputs) generalize the base-tie to N
  transistors — handle the 2-device case first.

---

## 7. Current source / sink (single transistor + degeneration)  ★ seventh

**When it appears:** constant-current LED drivers, bias tails, the "active load"
half of an amp. A single transistor with a **fixed gate/base bias** and an
**emitter/source degeneration resistor** that sets the current.

**Variants:** NPN sink (emitter R to GND, base at fixed divider/zener) | PNP
source (emitter R to +V) | N-FET sink | with a zener/reference instead of a
divider.

**Recognizer:**
1. Single `Q`.
2. **Base/gate net == a FIXED bias** — a resistor divider to rails, or a
   zener/TL431 reference, with **no AC coupling cap and no driver pin** (the
   separator from switch §1 and amp §5).
3. **Emitter/source → GND (or +V for source) through a sense/degeneration `R`**
   (`Rset`) — the defining element that programs the current
   ([sound-au.com current sources/sinks/mirrors](https://sound-au.com/ism.htm)).
4. **Collector/drain → the load**, load's other end to the opposite rail.

**Disambiguation:** fixed-bias base + degeneration-R-to-rail + load-on-collector,
with **no input coupling cap** (distinguishes from amp §5) and **no logic driver**
(distinguishes from switch §1). A current mirror §6 has a *second* tied
transistor; a source/sink is the single-device case.

**Idiomatic KiCad drawing (NPN sink):**
```
            +V ──● load ──┐
                          │ C (collector UP, to load)
       +V ─[Rb1]─●         │
                 ●── B ────┤ Q (NPN, vertical)
       GND─[Rb2]─●         │ E
                          [Rset]   ← sets I = (Vb - Vbe)/Rset
                           │
                          GND
```

**Symbol requirements:** `Device:Q_NPN`/`Q_PNP`/`Q_NMOS`; `Device:R` (bias divider
+ Rset); optional `Device:D_Zener` for the reference. Rail + GND glyphs.

**Tier recommendation: Tier-A `Primitive`** (small, self-contained; shares ~80%
of its emitter geometry with §1/§5 — implement as a parameterized variant of the
vertical-transistor template that just changes which satellites attach).

**Minimal fixture sketch:** `npn_current_sink`: `+V→load→COLL; +V→Rb1→BASE;
BASE→Rb2→GND; Q.emitter→Rset→GND; Q.collector→COLL`.

**Risks / open questions:**
- Disambiguation from §5 amp is the main hazard (both have a base divider) — the
  **absence of input/output coupling caps** is the tiebreak; document it.
- Zener-referenced variant needs `Device:D_Zener` orientation (cathode up).

---

## 8. Complementary push-pull / totem-pole output stage  ★ eighth

**When it appears:** class-AB/B output buffers, FET gate-driver totem-poles, motor
half-bridge legs, line drivers. Two complementary devices stacked vertically with
a shared output node.

**Variants:** NPN(top)/PNP(bottom) emitter-follower push-pull (class AB, with bias
diodes between bases) | NPN(top)/NPN(bottom) totem-pole (TTL-style) | N-FET/P-FET
complementary (CMOS-like) gate-drive totem-pole.

**Recognizer:**
1. **Two transistors of OPPOSITE polarity** (one NPN/N-FET, one PNP/P-FET) — or
   two same-polarity in totem-pole.
2. The **upper device collector/drain == +V rail**; the **lower device
   emitter/source == GND**; their **other two power terminals share the OUTPUT
   net** (the shared output node is the fingerprint)
   ([Wikipedia push-pull output](https://en.wikipedia.org/wiki/Push%E2%80%93pull_output),
   [microcontrollerslab totem-pole driver](https://microcontrollerslab.com/totem-pole-tutorial/)).
3. **Bases/gates** driven from a common input (directly, or each through its R,
   or via bias diodes between the two bases for class-AB).

**Disambiguation:** **opposite-polarity pair sharing an output node, stacked
rail-to-GND** is unique. vs back-to-back §9 (same source or same drain tied, both
in series in ONE current path, not a top/bottom totem). vs mirror §6 (bases tied,
same polarity).

**Idiomatic KiCad drawing (complementary push-pull):**
```
              +V
               │
               │ C/E  Q1 NPN (top, sources current)
        in ────┤
        (──D──)│       (bias diodes between bases, class AB)
        in ────┤●───── OUT  (shared output node, middle)
               │ C/E  Q2 PNP (bottom, sinks current)
               │
              GND
```
- **Vertically stacked**: NPN on top (emitter follower to OUT), PNP on bottom,
  output taken from the **shared middle node**. Input(s) from the left.

**Symbol requirements:** `Device:Q_NPN` + `Device:Q_PNP` (or `Q_NMOS`+`Q_PMOS`);
optional `Device:D` ×2 bias diodes; gate/base R's. Rail top, GND bottom, OUT
label at the middle.

**Tier recommendation: Tier-A `Primitive`** — the vertical complementary stack
with a centered output node is a fixed template the generic placer cannot
produce (it would place the two transistors side-by-side and route the output
awkwardly). Emit Q1 above Q2, output node between, bases aligned on the left.

**Minimal fixture sketch:** `push_pull_output`: `+V→Q1.collector;
Q1.emitter→OUT; Q2.collector→OUT (or drains); Q2.emitter→GND; IN→Q1.base &
Q2.base (via bias diodes)`.

**Risks / open questions:**
- **Vertical stacking direction:** NPN/N-FET must be the *top* (sources to OUT),
  PNP/P-FET the *bottom* — derive from polarity + which device's far terminal is
  on +V.
- **Class-AB bias diodes** between the bases must be drawn in the small gap
  between the two base nets — tight geometry.
- Totem-pole (same-polarity) variant has a different mid-node (the upper
  emitter / lower collector) — handle complementary first.

---

## 9. Back-to-back FET load switch (reverse-current / reverse-polarity protect)  ★ ninth

**When it appears:** battery-disconnect switches, USB-C / hot-swap load switches,
reverse-polarity protection front-ends. **Two same-channel FETs in series with
body diodes opposing**, sharing a common source (or common drain), one gate node.

**Variants:** two NMOS common-source (battery protect) | two PMOS common-source
(high-side reverse-block) | common-drain. Often with a gate pull-up/down + a
zener gate clamp.

**Recognizer:**
1. **Two FETs of the SAME channel** whose **source nets are the SAME net** (common
   source) OR **drain nets the same** (common drain) — the back-to-back
   fingerprint ([TI E2E back-to-back PMOS](https://e2e.ti.com/support/power-management-group/power-management/f/power-management-forum/769313/reverse-current-protection-using-two-pmos-in-back-to-back-configuration),
   [Nexperia IAN50020 power-switch MOSFETs](https://www.nexperia.com/applications/interactive-app-notes/IAN50020_Power_Switch_MOSFETs)).
2. The **two outer drains** (common-source case) are the **input rail** and the
   **output/load** respectively — current passes through both FETs in series.
3. **Gates tied** to a common control net (with pull-up/down + optional zener
   clamp). No shared output node to GND/rail in the totem sense — both devices
   carry the *same* series current.

**Disambiguation:** **same-polarity + common source/drain + series in one current
path** separates it from push-pull §8 (opposite polarity, shared output to a
load) and mirror §6 (bases tied but separate current paths, diode-connect).

**Idiomatic KiCad drawing (two NMOS, common source):**
```
   Vin ──┤ D1  Q1            Q2  D2 ├── Vout/load
          │  (NMOS)      (NMOS)  │
          └── S1 ───●─── S2 ─────┘   (common source node, middle-bottom)
                    │
              gates tied ●── ctrl (Rpu to source, zener clamp)
                    │
              (body diodes point OUTWARD, opposing — blocks reverse)
```
- Two FETs **horizontal, mirror-imaged**, sources meeting in the middle, drains
  facing out to Vin (left) and Vout (right); gates tied below to the control
  node. The opposing body diodes are the whole point (one blocks forward-leak
  when off, the other blocks reverse current).

**Symbol requirements:** two `Device:Q_NMOS` or `Q_PMOS` (the intrinsic body diode
is part of the standard MOSFET symbol — no separate diode part needed); gate R's;
optional `Device:D_Zener` clamp. Vin/Vout labels left/right.

**Tier recommendation: Tier-B `Lever`** (mirror-symmetry placement, like §6) —
the two FETs should be drawn as a mirrored pair about the common-source node;
default-OFF and gated on the common-source/drain + same-channel fingerprint. Reuse
`coupled_mirror`'s `mirror="y"` machinery.

**Minimal fixture sketch:** `back_to_back_load_switch`: `VIN→Q1.drain;
Q1.source==Q2.source (COMMON); Q2.drain→VOUT; Q1.gate==Q2.gate→CTRL; Rpu CTRL→
common-source; (zener CTRL→source)`.

**Risks / open questions:**
- **Common-source vs common-drain** changes which terminals face out — detect
  from which terminal net is shared.
- The **body-diode direction** is implicit in the symbol (drain/source assignment)
  — the emitter must keep Q1 and Q2 mirror-imaged so the diodes visibly oppose; a
  reviewer reads correctness from that mirror.
- Easy to confuse a *single* high-side PMOS §2 with reverse-protection — gate on
  the *pair* with a shared source/drain.

---

## 10. RC snubber (add-on sub-motif, not standalone)  ★ tenth — lowest

**When it appears:** across a switching FET's drain-source or across an inductive
load/relay contact, to damp ringing. Always an *accessory* to §1/§2/§8, never
alone.

**Recognizer:** a series `R`+`C` (2-pin R whose far net carries a 2-pin C) whose
two outer nets are {a transistor's drain/collector net, GND or the rail} — i.e. an
RC pair bridging the switching node and a reference.

**Idiomatic drawing:** the R-C series leg drawn **beside** the transistor's
drain, parallel to it, dropping to GND/rail — tight to the switch node.

**Tier recommendation: NOT its own motif** — fold into the §1/§2/§8 primitives'
satellite handling (recognize the RC leg as an extra branch off the drain and
place it adjacent, the way the flyback diode is handled). A standalone snubber
detector would over-fire on any series RC.

**Risk:** distinguishing a snubber from a feedback/filter RC — only treat an RC
leg as a snubber when one end is a transistor switching node.

---

## Appendix A — Deferred: integrated gate-driver IC + half-bridge / bootstrap

A **gate-driver IC** (IR2110-class) driving a high-side N-FET with a **bootstrap
cap + diode** ([onsemi AN-6076 bootstrap](https://www.onsemi.com/pub/collateral/an-6076.pdf),
[TI SLUA887 bootstrap selection](https://www.ti.com/lit/SLUA887)) is **not a
discrete-stage motif** — it is a ≥3-pin IC with satellite components, which is the
domain of the existing **`lane_arbiter`** (IC-pin-anchored chains) and the
cluster/decoupler machinery. The bootstrap cap is a `decoupler`-like satellite on
the driver's `HB`/`VB` pins; the half-bridge FETs are two switches (§1 low-side +
an N-channel high-side that needs the driver). **Recommendation:** handle via the
existing IC-cluster levers + the §1 switch primitive, not a new monolithic motif.
Revisit only if half-bridge fixtures show the generic placer mangling the
bootstrap loop.

---

## Implementation roadmap (suggested order)

| # | Motif | Tier | Reuse / precedent | Priority |
|---|-------|------|-------------------|----------|
| 1 | Low-side N-FET/NPN switch | A + extend `lane_arbiter` | `mosfet_gate_drive` fixture, `_detect_gate_drive_motif` | **now** |
| 2 | High-side P-FET/PNP switch | A | new (orientation flip) | next |
| 3 | Level shifter (open-drain) | A | `i2c_bidir_ports`, `pullup_column` | next |
| 4 | Emitter/source follower | A | bias-divider geom | mid |
| 5 | Common-emitter/source amp | A | (build with §4) | mid |
| 6 | Current mirror (discrete) | B | **`coupled_mirror`** lever + `Q_NPN_CurrentMirror` sym | mid |
| 7 | Current source/sink | A | shares §1/§5 emitter | mid |
| 8 | Push-pull / totem-pole | A | new (vertical stack) | later |
| 9 | Back-to-back load switch | B | `coupled_mirror` mirror geom | later |
| 10 | RC snubber | (fold into §1/§2/§8) | flyback-diode handling | low |

**Three shared sub-routines to build once and reuse everywhere:**
1. `classify_transistor_terminals(Q, circuit) -> (gate_pad, supply_pad,
   gnd_or_load_pad, polarity)` (§0.4) — the net-role classifier, **pad-string
   agnostic** (§0.2).
2. `emit_vertical_transistor(Q, terminals, satellites) -> LocalLayout` — the
   canonical vertical body + drain-up/source-down placement that §1/§4/§5/§7/§8
   all parameterize.
3. `mirror_pair(Qa, Qb, axis)` — extracted from `coupled_mirror._apply_coupled
   _mirror`, reused by §6/§9.

---

### Sources
- [electronics-tutorials — MOSFET as a Switch](https://www.electronics-tutorials.ws/transistor/tran_7.html)
- [electronics-tutorials — Common Emitter Amplifier](https://www.electronics-tutorials.ws/amplifier/amp_2.html)
- [electronics-tutorials — Common Collector Amplifier](https://www.electronics-tutorials.ws/amplifier/common-collector-amplifier.html)
- [all-about-circuits — Common-Emitter Amplifier](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/common-emitter-amplifier/)
- [all-about-circuits — Common-Collector Amplifier](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/common-collector-amplifier/)
- [all-about-circuits — Current Mirrors](https://www.allaboutcircuits.com/textbook/semiconductors/chpt-4/current-mirrors/)
- [baldengineer — Low-side vs High-side transistor switch](https://www.baldengineer.com/low-side-vs-high-side-transistor-switch.html)
- [thewanderingengineer — N-Channel MOSFET Low-Side Switch](https://thewanderingengineer.com/2016/11/15/n-channel-mosfet-low-side-switch/)
- [Arduino forum — gate / pull-down resistor configuration](https://forum.arduino.cc/t/resistor-configuration-on-mosfet-high-side-low-side-switches/643155)
- [Utmel — High-Side Switching with P-Channel MOSFETs](https://www.utmel.com/blog/categories/pcb/how-to-design-reliable-high-side-switching-circuits-with-p-channel-mosfets)
- [components101 — PMOS reverse-polarity protection](https://components101.com/articles/design-guide-pmos-mosfet-for-reverse-voltage-polarity-protection)
- [Adafruit — AN97055 bidirectional I²C level shifter](https://cdn-shop.adafruit.com/datasheets/an97055.pdf)
- [PenguinTutor — MOSFET level shift](https://penguintutor.com/electronics/mosfet-levelshift)
- [Cadence — Current Mirrors: a 1:1 current source](https://resources.pcb.cadence.com/blog/2023-current-mirrors-a-1-1-current-source)
- [sound-au.com — Current Sources, Sinks & Mirrors in Audio](https://sound-au.com/ism.htm)
- [Wikipedia — Push–pull output](https://en.wikipedia.org/wiki/Push%E2%80%93pull_output)
- [microcontrollerslab — Totem Pole MOSFET driver](https://microcontrollerslab.com/totem-pole-tutorial/)
- [TI E2E — back-to-back PMOS reverse-current protection](https://e2e.ti.com/support/power-management-group/power-management/f/power-management-forum/769313/reverse-current-protection-using-two-pmos-in-back-to-back-configuration)
- [Nexperia — IAN50020 Power-Switch MOSFETs](https://www.nexperia.com/applications/interactive-app-notes/IAN50020_Power_Switch_MOSFETs)
- [onsemi — AN-6076 Bootstrap design](https://www.onsemi.com/pub/collateral/an-6076.pdf)
- [TI — SLUA887 Bootstrap selection for half-bridge](https://www.ti.com/lit/SLUA887)
- [KiCad Device symbol library reference](https://kicad.github.io/symbols/Device.html)
