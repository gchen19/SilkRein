# PCB pipeline walkthrough on two fresh parts: TLV757P + TLV1117 (2026-08-29)

**Issue:** SR-1312 · **Why:** every fix in epic SR-1221 was measured on ONE board
(TPS62130, a 3×3 QFN buck with an exposed pad and a switch node). n=1 is not
evidence they generalise. This runs the identical agent loop on a part that
exercises the paths that board did not: **no exposed pad, no switch node**, so
the recipe fires `decouple` / `path_short` / `plane` / `thermal` and nothing
else. Numbers measured on `main@7a544cca` (KiCad 10.0.0, Freerouting 2.2.4 /
JDK 25) unless a row says otherwise. Companion:
`design/pcb_pipeline_walkthrough_tps62130_2026-08-27.md`.

## The part

TLV757P — TI 1 A, low-I_Q LDO, **DBV = 5-pin SOT-23**, datasheet SBVS322C
rev C (Mar 2024), 41 pages. Not in `recipes/library/`, no gold, no `IntentRef`.
Table 4-1's `Thermal pad` row reads **`—`** for DBV (and `Pad` for the DYD /
DRV variants) — the package has no exposed pad at all, which turns out to be
the whole story. Circuit = Fig 7-4 Typical Application + Table 7-1 (2.5 V in,
1.8 V out, 600 mA): C1 1 µF and C2 1 µF (§7.1.1, both ≥ 1 µF), C3 10 µF input
bulk (§7.3 "use multiple input capacitors in parallel with the 1 µF input
capacitor"), R1 100 k EN pull-up (§7.1.3), J1/J2 2-pin headers. 7 parts, 4 nets.

## Step by step

### 1. Datasheet → rules

`curl ti.com/lit/ds/symlink/tlv757p.pdf`, then `pdftotext -layout` + grep
locates §4 Pin Configuration and Functions (p3), §7.2 Typical Application (p19),
§7.3 Power Supply Recommendations (p20), §7.4 Layout (p21). The layout section
is **four bullets** — an order of magnitude less text than the TPS62130's
§11.1, and a realistic LDO. Figure 7-7 *Layout Example: DBV Package* is
**labelled** (VIN, VOUT, CIN, COUT, EN, GND PLANE, pin numbers), so side hints
are trustworthy.

Six rules transcribed, all with a §-cite, none derived:

| rule | type | cite |
|---|---|---|
| CIN bulk / CIN decouple at the pin | `decouple` VIN bulk 2.0 / decouple 1.0 | §7.4.1 "Place input and output capacitors as close as possible to the device" + §7.3 |
| COUT at the pin | `decouple` VOUT output 1.5 | §7.4.1; §7.1.1 — the ≥0.47 µF output cap is part of the control loop |
| short input path | `path_short` VIN/VOUT | §7.3 "Connect a low output impedance power supply directly to the IN pin" |
| ground plane | `plane` GND | §7.4.1 "Use copper planes for device connections to optimize thermal performance" |
| thermal vias | `thermal` | §7.4.1 "Place thermal vias **around** the device to distribute the heat" |

**This is the step SR-1232 fixed, and it shows.** The TPS62130 run hand-wrote
~100 lines of JSON with no tool behind it; here `register_layout_recipe(recipe,
"tlv757p")` took the payload and answered `n_rules: 6, n_transcribed: 6,
n_derived: 0`, with the SR-1014 note that a hand block is never second-guessed.

### 2. Footprint + symbol

Stock catalog has `SOT-23-5`; nothing had to be fetched or generated. One
friction, loud and self-remedying: `"footprint": "Conn_01x02"` →
`UnregisteredFootprintError` listing the TH families (`PinHeader_1x<N>`, …) and
every catalog key. `PinHeader_1x02` fixed it. The catalog now runs to
1210/1812/2220/2512, so SR-1227's gap is closed.

### 3. Placement — three arms

DRC is always **in place**, with the `.kicad_pro` beside the board, counted **by
type**, `--severity-all`. The emitted project does carry the fab floors
(`min_clearance 0.127`, `min_hole_to_hole 0.5`, `hole_to_hole: error`), so the
verdict means something (SR-1256).

| arm | wall | thermal vias | DRC at placement | via-on-foreign-pad |
|---|---|---|---|---|
| bare cascade | 14.3 s | — | **0 errors**, 2 `silk_overlap` warn, 12 unconnected | 0 |
| recipe (library, `place_considerations`, `thermal_via_field`) | 16.7 s | 8 stamped | **0 errors**, 30 `via_dangling` warn, 38 unconnected | **3** |
| recipe + SR-1324 | 21.3 s | 5 stamped | **0 errors**, 27 `via_dangling` warn | 0 |

What generalised, cleanly:

* **SR-1224** — `objective_requested: considerations` / `objective_engaged:
  considerations` / `placement_mode: considerations`. No silent no-op.
* **SR-1232** — the library recipe was selected by `part_match` with nothing
  passed at the call site; `placement_modes: [{mode: "side_hint",
  side_hint_anchored: 4}]`.
* **SR-1230** — decouple inference fires on a part it has never seen:
  `decouplers_snapped: ["C1","C3","C2"]`, `decouples_inferred: {"C1": "U1.1",
  "C2": "U1.5", "C3": "U1.1"}` — C1/C3 to IN, C2 to OUT, all from the netlist.
* **SR-1231** — the whole loop is seconds, not the 49–63 s of the first run.
* The footprint landed at the datasheet figure's orientation (pins 1–3 in a
  left column, 4–5 right), i.e. the 90° library-footprint path the issue asked
  for, with no pad-angle pathology of the SR-1223 kind.

### 4. What the second board found — and it is not small

`grade_layout_considerations` on the recipe arm:

```
placement_mean 0.8168   mean 0.8553   n_applicable 6/6   misses: []
  r1 decouple    sat=True  0.00 mm slack     C3 power leg 2.29 mm
  r1 decouple    sat=True  0.37 mm slack     C1 power leg 3.27 mm
  r2 decouple    sat=True  0.57 mm slack     C2 power leg 1.87 mm
  r3 path_short  sat=True  MST 34.66 mm vs floor 28.64 mm
  r4 plane       sat=True  GND plane present
  r5 thermal     sat=True  5 vias vs τ 3     "5 GND vias under the U1 thermal pad"
```

Every rule satisfied, nothing missed, and `kicad-cli pcb drc --severity-all`
reporting zero errors. The board was nevertheless **shorted in three places**.

`thermal_via_field=True` stamped 8 vias on a 3×3 grid over U1's *pad-extent
bounding box* — and **three of them were drilled through U1's VIN, EN and OUT
pads**, tying all three to the ground plane. The render
(`renders/pcb/2026-08-29/tlv757p_dbv_recipe/build_recipe_F_Cu.png`) shows a
drill in the middle of each pad; the eyeball step is what caught it, exactly as
in the first walkthrough.

Three separate defects, each its own child:

* **SR-1324 (`priority:high`) — the DRC oracle is blind to this short, so the
  filter that trusts it passes it.** Control on a clean board: a GND via at
  *exactly* a VIN pad's centre and a GND via on bare laminate 8 mm away produce
  the **same** `kicad-cli` output — one `via_dangling` warning each, zero
  errors, no `shorting_items`, no `clearance`. `_DRC_BLOCKING_KINDS` therefore
  can never fire and `_drc_filter_return_vias` keeps the candidate. It is not a
  no-EP artefact: on **`lmr33630`** — a shipped library recipe, a real EP
  package, the spec checked into the corpus — the same call stamps 24 vias of
  which **8 pierce U1's VIN / SW / FB / BOOT / VCC** pads, DRC-clean; and on the
  **`bq25622` golden** 1 of 2 field vias lands on U1 pad 1 (**BTST**), where
  `test_thermal_via_field_lands_and_is_drc_clean` asserted `errors == []` and
  passed. That test was a silent gate for this class.
* **SR-1325 — the via field and the `thermal` rule are package-blind.** Both key
  off the IC's pad-extent bbox, so a package with no exposed pad gets a via
  field anyway and the grader scores it **1.0, "under the U1 thermal pad"**.
  The rule's declared `pad` is never read. The datasheet bullet says vias
  *around* the device.
* **SR-1326 — `build_project(place_board=True)` returns no placement report.**
  The prescribed one-call loop cannot see `clusters`, `decouplers_snapped` or
  HPWL; those numbers above came from a separate `place_board` call.

Plus **SR-1327**: nothing infers a *connector*. `connectors: []` for two
`PinHeader_1x02` parts named J1/J2; J1 landed **9.15 mm from the nearest board
edge** — the middle of a 19.1 × 33.9 mm board — where it cannot be plugged in.
SR-1230 does this inference for decouples; the placer's connector test is
`role == "connector"` only, while `silk_label_pins` already accepts a `J` prefix.

### 5. Routing

`autoroute()` on the recipe arm with SR-1324 applied: **21.0 s**, unconnected
0, `drc_clean: True`, `drc_errors_by_type: {}`. DRC in place afterwards: **0
errors, 0 unconnected**, 26 `via_dangling` warnings (the 5 mm stitch grid with
no F.Cu GND copper — the same benign residue the TPS62130 run reported). No
`track_width` sub-rule rescue this time: the recipe's `wide_nets` set 0.5 mm
against a 0.127 mm board minimum, so SR-1229's "routes at 0.127 mm and reports
`ok: true`" did not reproduce here.

### 6. After — the same run with SR-1324 applied

| board | thermal vias stamped | of those, **under the exposed pad** | via-on-foreign-pad |
|---|---|---|---|
| TLV757P (no EP) — before | 8 | n/a (no EP) | **3** |
| TLV757P — after | 5 | n/a | **0** |
| lmr33630 (real EP) — before | 24 | 8 | **8** |
| lmr33630 — after | 17 | **9** | **0** |

The guard removes only shorts: the vias that actually do thermal work went
**up**, 8 → 9, because the shorting candidates are now off the probe board and
no longer perturb what DRC says about the rest. The 10 checked-in hand-reference
boards (236 vias) carry 0 via-on-foreign-pad and are unchanged.

## Board B — TLV1117-18, KVU / TO-252 (DPAK): the thermal-tab case

SR-1312 asked for a DPAK variant alongside the SOT-23-5, to exercise the via
field's "package-honest" logic on a **tab** rather than an exposed pad or a
leaded package. It is the sharpest of the three.

TLV1117-18, SLVS561O rev O, fixed-output option so pin 1 is GND (Table 4-1:
"Ground pin for fixed output option"). Footprint is the stock KiCad land
pattern `Package_TO_SOT_SMD:TO-252-3_TabPin4`, passed as a **fully-qualified
library id** — the parametric catalog has no TO-252, and the
`UnregisteredFootprintError` says so and names that escape hatch. §7.4.1
Layout Guidelines is **two sentences** and says nothing about a ground plane,
so the recipe honestly carries no `plane` rule: 4 rules, `decouple` ×2,
`path_short`, `thermal`.

**The tab is at VOUT, not ground.** TI's own KVU0003A package outline (p47)
numbers the exposed thermal pad **4**, and its bottom view shows the centre
lead (2 = OUTPUT) continuous with that pad — standard for this LM1117/AMS1117
family. `generate_thermal_via_field` takes its net from `_ic_ground_net`
unconditionally, so with the field turned on:

```
thermal_via_field_stamped: 41
distinct vias landing on a foreign U1 pad: 41
   of those, inside pad 4 (the exposed thermal TAB, net VOUT): 36
   others: U1.2 (VOUT) ×4, U1.3 (VIN) ×1
DRC in place, --severity-all, jlcpcb_2layer floors: 0 errors, 51 via_dangling
```

**36 ground vias drilled into the output heatsink tab** — the 1.8 V rail shorted
to ground in 36 places — on a board every gate in the lane calls clean. With
SR-1324's guard: 41 → **10 stamped, 0 on a foreign pad**. Still not *right* (ten
GND vias in the gaps around a tab they cannot cool), which is SR-1325's third
bullet: the field's **net** is as package-blind as its extent, and so is the
grader, which counts GND vias for a thermal pad that is not on GND.

The shipped board B does not turn the field on. As placed and routed:

| stage | result |
|---|---|
| placement | **0 violations, 0 errors**, 9 unconnected; `objective_engaged: considerations`, `side_hint_anchored: 2` |
| autoroute | 17.4 s, unconnected → **0**, `drc_clean: True`, `drc_errors_by_type: {}` |
| DRC in place, routed | **0 violations, 0 errors, 0 unconnected** (`rc=0`) — a completely clean board |

One good diagnostic worth recording, because it is the tool being right and
loud: my `side_hint: "E"` transcribed off Figure 7-11 drew

> `U1.3 (VIN decouple): side_hint 'E' points away from the pin's package edge —
> hint dropped (it picks among reachable edges; it cannot teleport a pin)`

The datasheet figure's orientation and the KiCad land pattern's pin geography
disagreed, and the binder said exactly that instead of silently honouring or
silently dropping the hint.

## What n=2 says about the SR-1221 fixes

Generalised without qualification: SR-1224 (objective reported), SR-1230 (decouple
inference), SR-1231 (build wall), SR-1232 (recipe library + registration), SR-1227
(passive catalog), SR-1256 (fab floors in the `.kicad_pro`), SR-1223 (no pad-angle
pathology on a 90° library footprint).

Did **not** generalise, because it was never true: the standing bar
"DRC in place, by type, against the fab floors, branch on `drc_clean`" does not
cover a via drilled through a pad. The first walkthrough's lesson was that an
*intent* score of 0.79 hid three shorts; this one is that a **DRC verdict** of
zero errors hid three more. The oracle has a hole, and every gate that
delegates to it inherits the hole.

Rule subsets fired, as predicted by SR-1312: board A `decouple` ×3, `path_short`,
`plane`, `thermal`; board B `decouple` ×2, `path_short`, `thermal` and no
`plane` at all (its datasheet never asks for one). Neither fired `loop_min`
(an LDO has no commutation loop, so the loop-via gate correctly stayed off),
`node_min` or `isolation` — the `path_short`/`plane`/`decouple`-only subset
SR-1312 predicted.

One more pre-existing red surfaced while running the affected set and is
**not** from this work: `test_anti_goodhart_recipe_beats_baseline` fails on
clean `main` (recipe loop 7.09 nH vs baseline 5.07 nH, −39.8 %), undeclared,
and it is SR-1319's shape — the baseline improved past the recipe. Filed as
SR-1328 with the clean-main control.

## Traps recorded

* `python some_script.py` from a worktree imports **main's** package via the
  editable finder. Every probe here ran `python -m …` with `PYTHONPATH=.` from
  `<wt>/kicad_mcp` and printed `kicad_mcp.__file__` beside the result.
* A land pattern may write **one logical pad as several entries** — the bq25622
  WQFN-HR corner pads are L-shaped pairs — so a naive (via, pad) overlap scan
  counts one via as two shorts. Dedupe on `(via_pos, ref, pad_number)`; the
  first bq25622 count read 2 and was really 1.
* `kicad-cli pcb drc` reporting `via_dangling` for a via is **not** evidence
  that the via touches nothing: it reports that for a via sitting inside a pad
  too.
* `ci_affected.py` takes positional `<base> <head>` and needs real commits —
  staged-but-uncommitted work makes it print nothing.
* The lint ratchet blocked the push with 6 findings while plain `ruff` was
  green, for the third time in this lane.

## Files

Scratch (session only): `kicad_mcp/scratchpad/ldo1312/` — both specs, both
recipes, build/route results, `via_pad_short.py` and the DRC helper.
Recipes, committed: `kicad_mcp/authoring/recipes/library/tlv757p.json` and
`.../tlv1117.json`, both with `_thermal_via_field` deliberately unset and a
note saying why. Renders: `kicad_mcp/renders/pcb/2026-08-29/` under
`tlv757p_dbv_recipe/`, `tlv757p_dbv_routed_1324/` and `tlv1117_dpak_routed/`.
