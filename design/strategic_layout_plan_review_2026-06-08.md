# Review: strategic_layout_ground_truth_plan (2026-06-08) against the three challenge datasheets

**Status: review / second opinion (no code).** Reviews
`design/strategic_layout_ground_truth_plan_2026-06-08.md` against the actual
§11/§10 layout sections of the three uploaded datasheets: **BQ25622**
(SLUSEG2D), **TPS25810** (SLVSCR1C), **TPS61235P** (SLVSCK4A). The plan is
correct about BQ25622. The risk is that it is *only* about BQ25622, and "E8 —
generalise" hides most of the real work. This doc pins down what the other two
parts actually demand and which of those demands the existing infra already
covers.

---

## 1. The reframe is right — keep it

"Strategic copper as ground truth → router fulfils the remainder" is the correct
mental model, and the D4 `(type fix)` injection path is the correct lever to
enforce it. The anti-Goodhart stance (grade electrical outcomes — loop area, via
count, continuity — not pixel similarity to the figure) is right. The measurement
discipline lesson (`kicad-cli pcb drc unconnected_items` is the only connectivity
oracle; `pcbnew GetUnconnectedCount` is plane-blind) is load-bearing and should
survive into every experiment. None of that is in dispute.

The dispute is **scope of the primitive set.** The plan's primitives — under-IC
via field, multi-via cap returns, hot loop as fixed copper, SW inner-layer drop —
are a faithful transcription of **one buck datasheet.** Two of the three challenge
parts are not that circuit.

---

## 2. What each datasheet actually calls "strategic copper"

### BQ25622 — buck charger, 4-layer (the plan's home turf)
Confirmed verbatim against §11.1. The plan reads it correctly: input hot loop
(PMID/VBUS decap → GND), SYS/REGN/VBUS/BAT cap grounds "via'd down through
**multiple** vias to an all-ground internal layer that returns to IC GND through
**multiple vias under the IC**," SW node "via'd down with **multiple vias** to a
second internal layer with a **wide trace**," BTST cap on the opposite side, I²C
away from SW. The plan's E1–E6 map onto this 1:1. No notes.

### TPS25810 — USB-C DFP power switch + CC controller. **No switcher at all.**
There is no SW node, no inductor, no buck/boost hot loop. The §10.1 "strategic
copper" is a *different list*:

- **Input bypass loop area** — minimize the loop formed by the 120 µF cap, IN1,
  and GND. (This one *does* map to the plan's loop-area metric.)
- **Current-sized power trace** — VBUS "as short as possible and **sized to carry
  at least twice the full-load current**"; worked example gives trace
  resistance/voltage-drop budgets. This is an **outer-layer trace-width-by-current
  rule** — a primitive the plan has nothing for. `wide_nets` is about inner-layer
  drops + via count, not width sizing.
- **Isolated analog reference island** — REF/REF_RTN "must be **isolated from the
  GND plane**," short, no coupling to switching signals. A *negative* copper
  feature: a void/island in the pour plus a single-point tie.
- **ESD-bounded CC routing** — CC1/CC2 short from the receptacle, **minimal vias,
  no stubs/test points** (1–2 in. max). A *length-and-via-count bound on a net
  class*, not a clearance keepout.
- **Thermal pad → inner GND via array** (this maps), and a note that the reference
  EVM is a **2-layer** board that passes IEC61000-4-2.

### TPS61235P — 8-A boost converter. Has a switcher, but the loop is flipped.
- **The hot loop is OUTPUT-side.** §11.1: "the most critical current path … is
  from the switching FET, through the synchronous FET, the **output capacitors**,
  and back to the ground of the switching FET … output capacitors and their traces
  … on the same layer as the IC and as close as possible **between the VOUT and
  PGND pins**." In a buck the hot loop is the *input* cap; in a boost it is the
  *output* cap. A recipe that transcribes "hot_loop" without encoding polarity will
  put the fixed loop on the wrong net.
- **Explicit PGND/AGND star.** "Use a common ground node for power ground and a
  **different one** for control/analog ground … connect these ground nodes **near
  the ground pins of the IC**." This is a single-point star split, first-class.
- **Bottom-layer GND plane stitched by vias**; large copper on VIN/VOUT/PGND for
  thermal; multiple vias.

---

## 3. The gap the plan under-counts: E8 is not "re-run E1–E6"

Lining the three up:

| strategic feature | BQ25622 | TPS25810 | TPS61235P | covered by plan's E1–E6? |
|---|---|---|---|---|
| PGND plane(s) / pours | ✅ | ✅ (2-layer) | ✅ | yes |
| under-IC thermal via field | ✅ primary return | ✅ thermal only | ✅ | E2 |
| multi-via cap returns | ✅ | — | ✅ | E4 |
| hot loop as fixed copper | ✅ input-side | n/a (no switcher) | ✅ **output-side** | E3, but polarity-blind |
| SW inner-layer wide drop | ✅ | n/a | ◑ (wide top, not inner) | E5 |
| **current-sized trace width** | implicit | ✅ **explicit, with budget** | ✅ | **no primitive** |
| **isolated analog island** | (AGND optional) | ✅ **REF_RTN** | ✅ **AGND star** | not in plan's inventory* |
| **ESD/length-bounded net class** | — | ✅ **CC lines** | — | **no primitive** |
| **layer-count is a variable** | 4 | **2** | 2–4 | plan fixes 4 |

\* but see §4 — the mechanism for this one is already shipped and the plan just
doesn't mention it.

So generalisation needs **three primitives the plan never names**:

1. **Current → outer-trace-width sizing.** TPS25810 states it as a hard rule with
   a worked resistance/drop budget; TPS61235P restates it ("wide and short traces
   for the main current paths"). `wide_nets` today means "drop to an inner layer
   with N vias" — orthogonal to "make this top-layer trace W mm wide because it
   carries I amps." Add a `current_a`/`width_rule` field and a grader that checks
   emitted width vs `2×I_fullload` at the part's copper weight.

2. **Topology-aware hot-loop polarity.** `hot_loop` is a hand-listed net set, so a
   human *can* encode the boost output-side loop — but nothing checks it, and the
   whole plan's language ("input hot loop") assumes buck. At minimum, tag the
   recipe with converter topology and assert the hot-loop nets are the output caps
   for `boost`, input caps for `buck`. Otherwise E3's fixed loop lands on the wrong
   copper on TPS61235P and looks "datasheet-shaped" while being backwards.

3. **Length-/via-bounded net class (ESD).** TPS25810's CC lines want short length +
   minimal vias + no stubs. This is neither a clearance keepout nor a width rule;
   it's a bound on a net's routed length and via count. Needed only for the USB-C
   part, but it is squarely "strategic," not "remainder" — the router cannot be
   trusted to keep CC short on its own.

And one **framing correction**: layer count is **per-part**, not a fixed target.
The plan's "= 4 for BQ25622" acceptance metric is right *for BQ*, but TPS25810's
reference design is 2-layer (top/bottom GND pour + vias, no inner planes). The
"under-IC via field → inner PGND plane" primitive must **degrade gracefully**:
on 2 layers it becomes "thermal pad → bottom GND pour vias." Bake stack height
into the recipe and let the strategic-copper generator target whatever planes
exist, rather than assuming an In1/In2 PGND/AGND sandwich.

---

## 4. The plan undersells infra it already has

The plan's §2 table marks the analog-ground split as absent, and §0 frames the
isolated-reference need as out of scope. But `phase17_t5a_agnd_pgnd_split_deferred.md`
is **shipped, not deferred** (the filename lags the content): `PourSpec(shape="split"|"slot")`,
single-point `tie_pad`, `isolate_signal_roles` (declare the isolated region by the
analog sub-circuit's net roles — IN/FB/CC), `isolate_ground_role` (e.g. `"AGND"`),
and the `coupling_grader.py` transfer-impedance metric with a beats-baseline
acceptance gate.

That is **exactly** the TPS strategic-copper primitive the plan thinks it's
missing:
- TPS61235P's "different node for analog ground, tied near the IC GND pins" → a
  `slot`/`split` pour with `isolate_ground_role="AGND"` + `tie_pad` at the
  power-side star. Already expressible, already graded (`isolation_improved`,
  Z_t reduction).
- TPS25810's "REF_RTN isolated from the GND plane" → `isolate_signal_roles=["REF"]`
  (or the REF_RTN pad) as a dead-branch island off the tie.

**Action:** fold the shipped split/slot-ground + coupling-grader into the §4 Phase
A primitive inventory and into E8, and update the §2 line from ❌ to ✅. Two of the
three challenge parts need analog/power ground separation as their *headline*
strategic feature, and the mechanism is built — it's just not wired into the
"ground-truth copper" story.

---

## 5. Two risks in the proposed acceptance metrics

- **"Via-field count ≥ target" is a Goodhart-able gate** on a tiny WQFN-HR pad.
  The plan flags pitch may limit count, then still gates on count. Gate on the
  *electrical* quantity the vias exist for — DC return resistance and
  thermal resistance (θ via the via array) — and report count as diagnostic. The
  plan already names `mounting_loop_inductance` and DC return resistance; make
  *those* the gate, not the integer.
- **`(type fix)` byte-preservation through the DSN round-trip is asserted, not
  demonstrated**, and E7 defers proving it until after E1–E5. On the densest board
  (TPS61235P at 8 A, lots of fixed output-loop copper) Freerouting is most likely
  to choke or nudge fixed copper. Pull the round-trip determinism check **forward**
  to E3 on the first board that carries a fixed hot loop, so the contract is proven
  before five experiments depend on it.

---

## 6. Suggested re-prioritisation

Keep E1–E6 for BQ25622 as written — they're sound. Then, instead of E8 as a single
"generalise" step, split it so the missing primitives surface early:

- **E8a (TPS61235P, boost):** exercises **hot-loop polarity** (output-side) +
  **PGND/AGND star** (already shipped). Highest learning per unit effort — it
  proves the hot-loop mechanism is topology-general and lights up the split-ground
  infra in a real recipe. *Do this right after E3.*
- **E8b (TPS25810, non-switcher):** exercises **current-sized trace width**,
  **REF_RTN isolation** (shipped), **2-layer degradation**, and the **ESD/CC
  length bound**. This is where the genuinely new primitives (width-by-current,
  net-length bound) get built. Treat width-by-current as its own experiment, not a
  footnote.
- Promote **determinism round-trip** (current E7) to run inside E3.

The headline: the plan is an excellent BQ25622 plan and a good *mental model* for
all three. To be a three-part plan it needs (1) topology-aware hot-loop polarity,
(2) current→width trace sizing, (3) a net-length/ESD bound, (4) per-part layer
count, and (5) to recognise that its biggest "missing" primitive — analog-ground
isolation — is already built. Items 1–4 are the real E8; item 5 is free.

---

## 7. One-line verdict

The line between strategic and reactive copper is drawn in the right *place*; it's
drawn for the wrong *number of circuits*. Generalising it is not "re-run E1–E6" —
it's three new primitives plus claiming credit for the split-ground infra that's
already shipped.
