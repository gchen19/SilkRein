# R1 — i2c pull-up column to the pin-facing side (investigation, 2026-06-15)

**Read-only investigation** for the held-out 16th fixture `i2c_bidir_ports`.
Continues `design/sch_gd_item_b_c_findings_2026-06-15.md` (item B) and the ⑦
arc (`project_sch_gd_item7_pullup_column_20260613.md`). All measurements taken
on `sch-gd-streamline-phase0` in `~/SilkRoute-p0` with
`PYTHONHASHSEED=0`, the shared venv editable-mapping pointed at the p0 tree.

## TL;DR

The i2c output (auto-select pick `{port_labels, pullup_column}`) is
production-clean lex **(0,0,5,8)** but carries **overlay=1 + wire_body=(0,2)**,
breaching the absolute `_WIRE_BODY_FLOOR (0,0)`. Root cause: `pullup_column`
PINS the spec seed, which places R1/R2/R3 **body-side (right)** of U1 whose pins
face **LEFT** — so the SDA wire crosses U1's body and the jog rides R2's edge.

The gold places the pull-ups **pin-side (left)**, **diagonally staggered** (each
lower pin's pull-up steps further left + down), each with **its OWN +3V3 glyph
on top** (no shared horizontal +3V3 rail wire). The ⑦ "re-cross" risk is
REFUTED: port labels FOLLOW the signal wire's far endpoint, not U1's pin
outward, so moving the pull-ups left moves the ports left too — no re-cross.

The existing `pin_anchor` lever (`_snap_signal_resistors`) ALREADY relocates the
pull-ups pin-side and drives **wire_body→(0,0)** — but as a tight column it
introduces **4 LETHAL** (3 `wire_over_pin_stub` + 1 `inter_net_wire_crossing`)
because the signal rails jog vertically across U1's pin stubs. The missing
ingredient is the gold's **diagonal stagger**, not the side.

**Recommended approach:** a new pin-side relocation that reproduces the gold's
staggered "each pull-up drops onto its own signal pin's outward rail" geometry,
slotted as a `pullup_column` variant (or a sibling lever), composing with
`port_labels`. Detail + verification plan below.

---

## 1. The gold's exact pin-side column geometry

Source: `kicad_mcp/tests/datasets/hand_authored_references/i2c_bidir_ports/hand_wired.kicad_sch`
+ `spec.json`. Gold production score: lex **(0,0,5,1)**, lethal=[], hard=[],
wire_body=(0,0) (verified live via `score_schematic` + `faithful_lethal_wire_counts`).

**U1 (Conn_01x05)** at `(157.48, 100.33)` rot 0. All 5 pins face **LEFT**
(outward `(-1,0)`), pin tips at x = 152.4. Pin rows (y, top→bottom):

| pad | net  | pin-tip y |
|-----|------|-----------|
| 1   | VDD  | 105.41    |
| 2   | GND  | 102.87    |
| 3   | SDA  | 100.33    |
| 4   | SCL  | 97.79     |
| 5   | INT  | 95.25     |

(Connector body is tall: bbox spans y≈93.98..106.68 around the center.)

**Pull-ups — pin-side, diagonally staggered** (each steps further LEFT and
slightly UP as the pin it serves moves up the column):

| R   | net | pos (x,y)       | rot | own +3V3 glyph    | drops onto                        |
|-----|-----|-----------------|-----|-------------------|-----------------------------------|
| R1  | SDA | (130.81, 96.52) | 0   | (130.81, 91.44)   | SDA rail y=100.33 (down ~3.8 mm)   |
| R2  | SCL | (118.11, 99.06) | 0   | (118.11, 93.98)   | SCL rail y=97.79/102.87            |
| R3  | INT | (105.41, 101.6) | 0   | (105.41, 95.25)   | INT rail y=105.41                  |
| Cdec| VDD | (143.51, 88.9)  | 0   | (143.51, 83.82) + PWR_FLAG | VDD climb                |

**How each connects (the outward rail + drop):** each signal pin's wire runs
LEFT from the pin tip into free space (e.g. SDA: a horizontal segment at
y=100.33 from the pin region leftwards). The pull-up sits ABOVE that rail and
its bottom pin drops DOWN onto it; its top pin carries its OWN +3V3 glyph
directly above (NO shared horizontal +3V3 rail wire — there are FOUR separate
`power:+3V3` symbols, one per pull-up + one for VDD). The VDD net climbs from
U1.1 up to a +3V3 glyph at (151.13,83.82), bonded with a `PWR_FLAG` at
(143.51,83.82).

**Boundary PORT labels** (this is the ⑦ crux — see §3): all on the **LEFT**
(pin-facing) side, justify **right**, rot 180:

- `SDA` @ (127, 100.33) — left of R1
- `SCL` @ (114.3, 102.87)
- `INT` @ (99.06, 105.41)

So in the gold, ports AND pull-ups are BOTH on the pin-facing (left) side; the
signal rail reads `label(left) — pull-up-drop — pin(right)` with everything on
ONE side of U1's body. No wire crosses any body.

The defining geometric feature is the **diagonal stagger**: the pull-ups are NOT
column-aligned at one x; each is offset so its drop and its +3V3 glyph have
clear room and the per-signal rails never share a vertical lane that would rake
U1's pin stubs.

## 2. Current `pullup_column` mechanics — it merely PINS the body-side seed

`detect_pullup_fan` — `lane_arbiter.py:287`. STRICT motif: a ≥3-pin
non-transistor IC with ≥2 SIGNAL pins, each on a net that is exactly `{IC, one
2-pin R}` whose R's OTHER net is a COMMON power rail. Returns
`(ic, frozenset(cluster))` where `cluster` = IC + every pull-up + the IC's
non-GND decap. Verified live on i2c: `('U1', {U1, R1, R2, R3, Cdec})`.

`glue.py::_run_once(pullup_column=…)` — `glue.py:550-562`. It only sets
`nodes[r].fixed = True` for every cluster member BEFORE `solve_layout`
(`glue.py:596`). It does **NOT relocate** anything — it freezes the seed so the
force-directed solver can't scatter it.

**The spec seed (`spec.json`)** — verified live:

```
U1   at (110, 92)  rot 0   pins face LEFT, tips x=104.92, body bbox (108.73,85.65,111.27,98.35)
R1   at (124, 80)  rot 90  body (121.46,78.98,126.54,81.02)   [RIGHT of U1, above]
R2   at (131, 80)  rot 90  body (128.46,78.98,133.54,81.02)   [RIGHT of U1, above]
R3   at (124,102)  rot 90  body (121.46,100.98,126.54,103.02) [RIGHT of U1, below]
Cdec at (98, 90)   rot 0   body (95.97,89.24,100.03,90.76)    [LEFT of U1]
```

R1/R2/R3 are all to the RIGHT (x > 111.27) of U1's body, but U1's pins face
LEFT. So a signal wire from a left-facing pin must cross U1's body to reach a
right-side pull-up. `pullup_column` freezes exactly this body-side arrangement.

**Confirmed in the emitted output** (recorded combo `{port_labels:true,
pullup_column:true}`, `tests/goldens/sch_gd_emit/i2c_bidir_ports.canon.sch`,
serialized/page-centered frame):

```
U1 at (147.32,107.95) rot0 -> body bbox (146.05,101.60,148.59,114.30)
R1 at (161.29,96.52)  rot90 -> body (158.75,95.50,163.83,97.54)
R2 at (167.64,96.52)  rot90 -> body (165.10,95.50,170.18,97.54)
R3 at (161.29,118.11) rot90 -> body (158.75,117.09,163.83,119.13)

SDA wire (142.24,107.95) -> (165.10,107.95)   horizontal, y=107.95
jog      (165.10,96.52)  -> (165.10,107.95)   vertical,  x=165.10
```

- **wire_on_body #1**: the SDA wire `(142.24,107.95)→(165.10,107.95)` crosses
  U1's body x∈[146.05,148.59] = **2.54 mm** (full body width).
- **wire_on_body #2**: the vertical jog `(165.10,96.52)→(165.10,107.95)` rides
  **R2's** left body edge (x=165.10), span y∈[96.52,97.54] = **1.02 mm**. (The
  kickoff called this "grazes R1"; it is R2's edge — same defect class.)

Production lex stays (0,0,5,8) because serialize's `wire_cleanup` resolves the
production-gated crossings; the wire-on-body residual is NOT in the production
lex but IS the absolute `_WIRE_BODY_FLOOR` the promotion test enforces.

## 3. The ⑦ re-cross reconciliation (the key deliverable)

The ⑦ memory rejected a "column re-derivation" with: *"`port_labels` puts the
SDA/SCL/INT ports on the RIGHT, so a left-side column makes the signal span
left-pullup ↔ pin ↔ right-port and re-cross."* **This premise is FALSE for the
wire-rendered i2c ports.** Here is the actual port-placement mechanism:

`detect_port_nets` (`port_label.py:282`) classifies SDA/SCL/INT as
**wire-rendered ports** (each is a 2-pin net `{U1, R}` with exactly one IC pin;
the pull-up R is 2-pin < `MAIN_PIN_THRESHOLD`). For a wire-rendered port,
`place_port_labels` → `_wire_port_candidates` (`port_label.py:355`) picks the
boundary as **the net's wire endpoint farthest from U1's body center**, and the
exit axis from `dx = boundary - ic_body_center` (`port_label.py:379-390`). The
label exits along whichever side the wire's far endpoint is on.

So the ports DO NOT key off U1's pin outward — they FOLLOW the signal wire.
Today the pull-ups are RIGHT, so the SDA wire's far endpoint is RIGHT, so the
label lands RIGHT (output: `SDA` @ (165.10,96.52), right of U1@147.32). If the
pull-ups move LEFT (the gold), the SDA wire's far endpoint moves LEFT and the
label follows LEFT — exactly the gold's `SDA@127`. **No re-cross.** The gold IS
the existence proof: ports + pull-ups both left, lex (0,0,5,1), wire_body (0,0).

⇒ The ⑦ "re-cross" was an artifact of *pinning the body-side seed*, not an
intrinsic conflict with `port_labels`. A correct pin-side relocation composes
cleanly with `port_labels`.

## 4. Candidate implementation approaches

### (a) Mirror the seed pull-up column across U1's signal-pin axis

Relocate each cluster member by reflecting it across U1's pin-tip x-line
(x_pin = 104.92 at seed), then pin. R at (124,80) → mirrored to (85.8,80), etc.

- **Where:** in `glue.py::_run_once` pullup_column path (`glue.py:550-562`),
  BEFORE setting `fixed=True` — reflect the cluster member positions about the
  pin axis, then pin the reflected layout.
- **Pros:** minimal new geometry; preserves the seed's relative spacing.
- **Cons:** the seed's relative arrangement is NOT the gold (R1/R2 are a
  horizontal pair above, R3 below — not a diagonal stagger keyed to pin rows).
  A blind mirror lands two pull-ups at the same y, re-creating a shared vertical
  rail lane that rakes pin stubs. Mirroring does not produce the staggered
  per-pin drop. **Rejected** — same failure mode as `pin_anchor` (§4 measured).

### (b) Derive each pull-up from its signal pin's row (RECOMMENDED, with stagger)

For each pull-up, compute its position from the signal pin it pulls up: place
the R on the pin's OUTWARD rail (left of U1), body BEYOND the pin tip, dropping
onto a per-pin horizontal rail, with a diagonal stagger (each lower-served pin's
pull-up steps further outboard) and its own rail glyph above.

This is the gold pattern and is *almost* what the existing `pin_anchor` lever
(`placement.py::_snap_signal_resistors:346`) already does — it snaps each
2-pin signal resistor flush outside its consumer IC pin and spreads siblings
along the pin column. **Measured live:** `{port_labels, pin_anchor}` puts
R1/R2/R3 at x=141 (LEFT of U1) and drives **wire_body→(0,0)** — but yields lex
**(4,2,7,6)**:

```
LETHALS: 3x WIRE_OVER_PIN_STUB + 1x INTER_NET_WIRE_CROSSING
HARDS:   2x LABEL_OVER_ANNOTATION
```

Diagnosis (wires dumped live): `pin_anchor` packs the pull-ups in a TIGHT
vertical column at a single x=141 while U1 drifts to x=157.5; the per-signal
rails then jog vertically (e.g. `(144.78,100.33)→(154.94,100.33)→(154.94,110.49)
→(152.4,110.49)`) and rake U1's pin stubs at x=152.4 + cross each other. The
column-pack lacks the gold's **diagonal stagger** and leaves U1 too close, so
the rails share lanes.

- **Where it slots:** the cleanest home is the `pullup_column` path
  (`glue.py:550-562`): replace the pure pin-with-fixed with a *relocate-then-pin*
  that (i) walks the pull-ups in signal-pin order, (ii) places each on its pin's
  outward rail with an **outboard + along-column stagger** (so each pull-up's
  drop lands on a distinct horizontal rail and no two share a vertical lane),
  (iii) keeps the IC + decap at/near seed, (iv) sets `fixed=True` so the solver
  holds it. Alternatively a small new helper in `lane_arbiter.py`
  (e.g. `stagger_pullup_fan`) called from the same path, reusing
  `pin_world_position`/`pin_outward_unit`/`_orient_two_pin`.
- **Composition with `port_labels`:** clean (§3) — ports follow the relocated
  wires to the left.
- **Pros:** reproduces the gold geometrically; reuses proven primitives
  (`_snap_signal_resistors`' detection + reach math is the starting point, plus
  a stagger term and a U1-distance term it lacks).
- **Cons:** must tune the stagger so the per-signal rails are graze-free
  (the 3 `wire_over_pin_stub` are the thing to design out); needs the
  `LABEL_OVER_ANNOTATION` HARDs cleared too (the tight column also crowds R
  references). This is real geometry work, not a one-liner.

### (c) Variant: keep `pullup_column`'s PIN mechanism but fix the SEED

Add an i2c-shaped pin-side seed to the spec or a seed-transform so the *frozen*
seed is already the gold-staggered layout. Functionally equals (b) but moves the
geometry into a seed table; less general. Not recommended over (b).

**Recommendation: (b)** — a relocate-then-pin in the `pullup_column` path that
reproduces the gold's per-pin staggered drop. It is the only approach that
matches the gold's clean geometry; (a) and the plain `pin_anchor` column both
regress to the rail-rakes-stubs lethals.

## 5. Cascade / selector risk

A geometry change to i2c's emit shifts its serialized lex, which can change:

1. **The lever selector's pick.** `pullup_column` is registry lever 11
   (`registry.py:323`), triggered by `_pullup_trigger` (a present serialized
   lethal/HARD + a detected fan) and improving on `_pullup_improves`
   (`cand[3][:2] < chosen[3][:2]` — serialized lethal/HARD strictly down). Its
   guard relaxes the in-memory wire dims (`GuardPolicy(overlay=False,
   crossing=False, xnet=False, wofp=False, wops=False, wtb=False, wob=False)`)
   because the pinned pre-serialize geometry mis-reports them. **Risk:** a
   relocate that *changes* the in-memory wire family could trip a DIFFERENT
   lever's guard, or the auto-selector could pick a different combo for i2c.
   Because i2c is held out, there is no recorded golden to drift YET — but the
   selector also runs on the 15 promoted fixtures, and the four OTHER pull-up
   fans (bq, four_sided, mcu) MUST stay byte-identical. `detect_pullup_fan`'s
   trigger gates on a present lethal/HARD, so those clean fans keep
   trigger=False; verify that still holds after the change.
2. **Recorded goldens.** Changing `pullup_column`'s behavior regenerates
   `tests/goldens/sch_gd_emit/i2c_bidir_ports.canon.sch` (and its combo if the
   pick changes). The golden harness + emit-block tests assert byte/lex stability
   for the OTHER 15 — they must not move.

**Gates to re-run** (the standing rule from the ⑦ arc): scorecard, golden_harness
+ lethal_floor + emit-blocks, registry (selection-lock + D-gate, slow),
lane_arbiter, cross_consumer_lethal, determinism + scaffold, corpus render. Plus
the solar regression (`tests/test_solar_charger_regression.py`) before commit.

**Eyeball (the rotation-revert lesson — metric≠legibility, verify CONNECTIVITY):**
render i2c and confirm each pull-up actually drops onto its signal pin's rail,
the +3V3 glyphs sit atop each pull-up (not crammed/overlapping), the ports read
left, and NO decap→pin or pull-up→pin wire was dropped. Re-eyeball four_sided /
bq / mcu (the other fans) for any unintended shift.

## 6. Concrete measurement / verification plan for the implementer

Confirm the geometry change drives all FOUR conditions, using the scorecard's
own metric fns + `score_schematic` (NOT a bare serialize — pass
`driven_power_nets=res.driven_power_nets`, or phantom overlay-shorts appear):

```python
# i2c is HELD OUT (no recorded combo to cache); use run_on_spec auto-select OR
# _run_once with the candidate combo. Serialize WITH driven_power_nets.
res = run_on_spec(spec)                       # or _run_once(spec, port_labels=True, pullup_column=True)
serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="A4",
                  driven_power_nets=res.driven_power_nets)
sc = score_schematic(out, spec=circuit, detect_net_merge=True)
r  = faithful_lethal_wire_counts(out, spec=circuit)
```

Acceptance (the promotion bar):

1. **wire_body → (0,0):** `(r["wire_through_body"], r["wire_on_body"]) == (0,0)`.
2. **overlay → 0:** `_overlay_short_count(res, circuit) == 0` (today 1 — the
   +3V3-glyph crowding from the body-side seed; the staggered glyphs should
   clear it).
3. **production lethal/HARD stays (0,0):** `sc.lex_tuple()[:2] == (0,0)` — and
   specifically NO `wire_over_pin_stub` / `inter_net_wire_crossing` reappears
   (the `pin_anchor` failure mode). Dump `sc.lethal` / `sc.hard` to confirm.
4. **No re-cross:** confirm SDA/SCL/INT ports land LEFT and the signal rails
   don't rake U1's pin stubs (dump wires; eyeball render).

Then the promotion (mirror the regulator/same_net promotion in
`tests/test_sch_gd_scorecard.py`):

- add `"i2c_bidir_ports"` to **`_FIXTURES`** (→ 16) [`test_sch_gd_scorecard.py:60`];
- **`_HAND_GOLD["i2c_bidir_ports"] = {"lex": (0,0,5,1), "hpwl": <measure>}`**
  [`:86`] — gold lex verified (0,0,5,1); measure hpwl via `hand_reference_metrics`;
- **`_GD_FLOOR["i2c_bidir_ports"] = (0,0,<soft>,<cos>)`** [`:143`] — the new
  sch_gd serialized soft/cosmetic (report-only);
- **`_VISUAL_SHORT_FLOOR["i2c_bidir_ports"] = (0,0)`** [`:652`];
- `_WIRE_BODY_FLOOR` is auto `(0,0)` for every `_FIXTURES` member [`:701`] —
  nothing to add but it now ENFORCES the fix;
- no `_OVERLAY_SHORT_CEIL` entry (defaults to 0) once overlay→0.

`test_hand_gold_is_clean` asserts the frozen `_HAND_GOLD` lex matches the live
reference — gold is (0,0,5,1), so the entry must be exact.

---

### Appendix — measured artifacts

- Recorded combo: `tests/goldens/sch_gd_emit/i2c_bidir_ports.combo.json` =
  `{port_labels:true, pullup_column:true}` (== auto-select pick; verified
  `run_on_spec` reproduces it).
- `{port_labels, pullup_column}` (recorded): lex (0,0,5,8), overlay 1,
  visual (1,0), wire_body (0,2). Body-side R1/R2/R3.
- `{port_labels, pin_anchor}`: wire_body (0,0) (pin-side!) but lex (4,2,7,6) —
  3 `wire_over_pin_stub` + 1 `inter_net_wire_crossing` + 2 `label_over_annotation`.
- `{port_labels, pin_anchor, pullup_column}`: lex (4,0,8,12), wire_body (0,0) —
  same rake lethals.
- Gold: lex (0,0,5,1), lethal/hard [], wire_body (0,0).
- Renders: `/tmp/i2c_sch_gd_output.png` (bad), `/tmp/i2c_gold.png` (target).
