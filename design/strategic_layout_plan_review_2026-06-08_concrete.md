# Concrete addendum: schema diffs, recipe patches, tightened experiments

**Status: concrete companion to `strategic_layout_plan_review_2026-06-08.md`.**
After reading the *actual* recipes (`recipes/library/{bq25622,tps25810,tps61235,
tps61235_split}.json`) and the schema (`recipes/schema.py`) + compiler, the state
is more mature than either the plan or my first-pass review implied. This doc
corrects the record and turns the gaps into exact diffs. Pertinent datasheet pages
are rendered under `design/datasheet_layout_snips_2026-06-08/`.

---

## 0. Correction to my own review — give the recipes their due

Three things I under-credited (and the plan omits):

1. **All three parts already have recipes**, and they are good transcriptions.
   - `tps61235.json` already encodes the **output-side** hot loop
     (`"hot_loop": ["VOUT","PGND"]`) — the boost polarity I worried would be
     buck-blind is *correct by hand*. The gap is not "wrong," it's **unguarded**
     (nothing stops a future mistranscription).
   - `tps61235_split.json` is a **shipped, genuine-part** AGND/PGND slot split
     (`shape:"slot"`, `isolate_ground_role:"AGND"`, `tie_pad:"C2.2"`) with a
     **measured ~49 % Z_t reduction** vs the solid plane (`test_tps61235_split.py`).
     The split-ground infra isn't just built — it's proven on a real footprint.
   - `tps25810.json` already encodes input hot loop (`IN1/GND`), the between-pins
     REF/REF_RTN resistor, per-net widths, pull-ups, and handles REF_RTN isolation
     **the simplest correct way** — as its own net, never poured into GND. My
     "needs `isolate_signal_roles`" was over-engineering; a separate net satisfies
     "isolated from the GND plane."

2. So the plan's "not much on good results" is about **Phase A copper generation**
   (under-IC via field, fixed hot-loop wiring, multi-via returns), **not** the
   recipes. The recipes *declare* the strategic intent; the emitter doesn't yet
   *realize* most of it. That's exactly the plan's E2–E5 — correctly scoped.

3. The genuinely missing pieces reduce to **three small schema gaps** + the
   **emitter work the plan already lists.** Below are the schema gaps as diffs.

---

## 1. Schema gap A — current → ampacity width (kills the magic numbers)

**Symptom.** Every wide net uses a hand-set `width_mm`: `tps25810` IN1/OUT = 0.6,
`tps61235` SW = 0.4 / VOUT = 0.6, `bq25622` SW none. The datasheets specify a
*current*, not a width: TPS25810 "sized to carry **at least twice the full-load
current**" with a worked R/V-drop budget; TPS61235P "wide and short … main current
paths." `compiler.py:19` confirms ampacity widening is **deferred** — width is a
literal pass-through.

**Diff — `schema.py`, `WideNet`:**

```python
@dataclass
class WideNet:
    net_role: str
    inner_layer: bool = False
    min_vias: int = 0
    width_mm: Optional[float] = None
    current_a: Optional[float] = None        # NEW: datasheet full-load current
    width_margin: float = 2.0                # NEW: TPS25810 "2x full-load"
    # from_dict: read d.get("current_a"), d.get("width_margin", 2.0)
```

**Compiler.** When `width_mm` is None and `current_a` is set, derive width via
IPC-2221 external-layer ampacity at the project's copper weight:
`w = ipc2221_width(current_a * width_margin, copper_oz, temp_rise_c)`. Explicit
`width_mm` still wins (escape hatch). This replaces 0.6/0.4 with a number that
*means* something and auto-scales with the part's rated current.

**Why it matters across the set:** TPS25810 at 3 A and TPS61235P at 8 A want very
different widths; today both are ~0.6 mm by coincidence of hand-tuning. Grader: emit
a width-vs-required check (`grade_ampacity`) so under-sized power copper fails the
gate instead of silently passing.

---

## 2. Schema gap B — topology tag + hot-loop polarity guard

**Symptom.** `hot_loop` is a free net list. `bq25622` = input side
(`VBUS,PMID,PGND`), `tps61235` = output side (`VOUT,PGND`), `tps25810` = input cap
(`IN1,GND`). All correct — but **nothing asserts** the loop sits on the datasheet's
commutation side. A boost recipe that listed the input cap would emit a plausible-
looking-but-backwards fixed loop and pass every existing check.

**Diff — `schema.py`, `LayoutRecipe`:**

```python
topology: Optional[str] = None   # "buck" | "boost" | "switch" | None
# from_dict: validate against the set; None = unguarded (legacy)
```

**Lint (`recipes/lint.py`, new, runs in CI over the library):**

- `boost` ⇒ hot_loop must contain the output cap net (`VOUT`/output role) + a
  ground role; warn if it contains only an input net.
- `buck` ⇒ hot_loop input-side (`VBUS`/`PMID`/`VIN`) + ground.
- `switch` ⇒ hot_loop is the input bypass (`IN*` + ground); there is no SW node, so
  warn if `wide_nets`/`pours` reference a `SW` role.

Cheap, static, catches the one class of error that looks datasheet-shaped but
inverts the EMI behaviour. Add `"topology": "buck"|"boost"|"switch"` to the four
recipes.

---

## 3. Schema gap C — ESD / length-bounded net class (TPS25810 CC lines)

**Symptom.** TPS25810 §10.1: CC1/CC2 "keep trace length to a minimum … minimal
vias … do **not** create stubs or test points … 1–2 inches or less." The recipe
has **no CC1/CC2 entry at all** — these nets fall entirely to the router as
"remainder," which is wrong: short CC is strategic (ESD/IEC61000-4-2), not
incidental. There is no primitive for "bound this net's length + via count."

**Diff — `schema.py`, new `NetConstraint` + `LayoutRecipe.short_nets`:**

```python
@dataclass
class NetConstraint:
    net_role: str
    max_length_mm: Optional[float] = None   # CC: ~25–50 mm
    max_vias: int = 0                        # CC: 0–2
    no_stubs: bool = True
# LayoutRecipe: short_nets: list[NetConstraint] = []
#   roles_referenced() must add n.net_role for n in short_nets
```

Realization is mostly a **router constraint + a grader** (measure routed length /
via count on the net post-route, gate on the bound) — no new copper geometry. This
is the only one of the three gaps that is genuinely new mechanism rather than a
field + compiler tweak.

**Recipe patch — `tps25810.json`:**

```json
"pin_map": { ... , "CC1": "11", "CC2": "13" },
"short_nets": [
  { "net_role": "CC1", "max_length_mm": 40, "max_vias": 1, "no_stubs": true },
  { "net_role": "CC2", "max_length_mm": 40, "max_vias": 1, "no_stubs": true }
]
```

---

## 4. Emitter work — the plan's E2/E4 made concrete on the recipe

These are the plan's experiments; here are the exact schema hooks they need so the
strategic copper is *declared in the recipe*, not hard-coded in the emitter.

**E2 — under-IC PGND via field.** Add to `LayoutRecipe`:

```python
@dataclass
class ThermalViaField:
    ground_role: str = "GND"      # net tied to the thermal pad
    pitch_mm: float = 0.5
    target_count: Optional[int] = None   # diagnostic, NOT the gate (see §5)
# LayoutRecipe: thermal_vias: Optional[ThermalViaField] = None
```

`generate_thermal_via_field(bound, circuit, pcb)` stamps a DRC-filtered grid under
the IC's thermal/GND pad → the inner/bottom PGND pour. Applies to **all three**
(BQ thermal pad, TPS61235 RWL pad, TPS25810 PowerPAD). On a 2-layer part the target
plane is `B.Cu` not an inner layer — bake the target layer from the recipe's pours,
not a fixed `In1`.

**E4 — multi-via cap returns.** `Companion.gnd_stitch` is a bool → one via. Make it
a count:

```python
gnd_stitch: bool = False
gnd_stitch_vias: int = 1     # NEW: datasheet "multiple vias"; 2–4 for power caps
```

Compiler passes the count to `generate_return_vias`; grade the
`mounting_loop_inductance` drop vs one via (the metric already exists).

---

## 5. Two metric fixes (unchanged from the first review, restated as the gate)

- **Via-field gate = electrical, not count.** Report `target_count` as a diagnostic;
  gate on **DC return resistance** and **θ (thermal)** of the array — the quantities
  the vias exist for. A count gate is Goodhart-able on a tiny WQFN pad.
- **Determinism round-trip moves into E3.** Prove `(type fix)` copper is
  byte-preserved through the Freerouting DSN round-trip on the **first** board that
  carries a fixed hot loop — and make it TPS61235P (8 A, densest fixed output loop),
  where the router is most likely to disturb fixed copper. Don't defer to E7.

---

## 6. Revised experiment ladder (replaces the plan's E1–E8)

Keep E1–E6 for BQ25622. Then, instead of one "E8 — generalise":

| exp | part | exercises | new code | status of prereqs |
|---|---|---|---|---|
| **E8a** | TPS61235P | output-side hot loop as fixed copper; under-IC via field; **claim the shipped slot-split** | E2 field; topology lint | recipe ✅, split ✅ |
| **E8b** | TPS25810 | **ampacity width (§1)**; **CC short-net bound (§3)**; 2-layer via-field degradation; REF_RTN-as-own-net | §1 + §3 schema; 2-layer field | recipe ✅ (add CC + current_a) |
| **E3′** | TPS61235P | `(type fix)` determinism round-trip | — | folds into E3 |

E8a is highest learning-per-effort: it proves the hot-loop mechanism is
topology-general **and** lights up the already-measured split-ground infra in the
default flow. E8b is where the two genuinely new primitives (current→width,
length-bounded net class) get built and graded.

---

## 7. The datasheet snips (ground truth for the above)

Rendered to `design/datasheet_layout_snips_2026-06-08/` (PNGs + per-part PDFs):

- **BQ25622** pp. 75–77 — §11.1 guidelines + Fig 11-1 (hot-loop schematic), **Fig
  11-2** (top + In2 PGND: shows the **under-IC via field** + multi-via cap returns —
  the E2/E4 ground truth), Fig 11-3 (In3 AGND/SW pour), Fig 11-4 (bottom PGND + BTST
  backside).
- **TPS25810** pp. 28–29 — §10.1 guidelines (2× current sizing, REF_RTN isolation,
  CC ESD rules) + **Fig 29** (top/bottom GND-plane example, 2-layer).
- **TPS61235P** p. 27 — §11.1 guidelines (output-side critical loop, AGND/PGND star)
  + **Fig 39** (output island between VOUT/PGND, bottom GND plane, control nets on
  the far side).

Look at BQ Fig 11-2 specifically when implementing E2: the via cluster under the IC
is the primary return + thermal path, and it is the single most load-bearing piece
of strategic copper the emitter doesn't yet generate.
