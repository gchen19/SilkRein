# Phase 16 kickoff — constraint-aware + electrically-aware placement

**Status: kickoff (design only).** Off `main` after Phase 15 merged (PR SR-28,
`91ddec2`). Phase 15 made the board placer route *short and clean* and validated
a routability proxy against the real route oracle. Phase 16 takes placement from
"routes well" to "routes well **and** meets the user's mechanical constraints
**and** the board's electrical (PDN/SI) requirements."

Three threads the user named, ordered by how shippable they are:

1. **A — user placement constraints** (deterministic, highest immediate value).
2. **B — electrically-aware decoupling-cap placement** (loop inductance → PDN).
3. **B′ — current-driven design rules + copper pours + via stitching** (make the
   electrical analysis *set* trace widths / generate planes, not just check them).
4. **C — PDN/SI feeding routing decisions** (the deepest, longest thread).

The Phase-15 discipline is non-negotiable here too: **validate every electrical
proxy against an oracle (Spearman ρ) before it drives placement.** Thread C
nearly died on RUDY in Phase 15; the same trap (a plausible proxy that doesn't
predict the oracle) is everywhere in PDN/SI.

---

## Where we are (the real code to build on)

- **Board placer** `authoring/pcb/board_placer.py`: cascade (connectors→edges,
  cluster, pack, signal-flow order, `_snap_decouplers`, legalize) + the Phase-15
  force-directed global placer + `placer_config("cascade"|"global")` seam.
  Connectors are pinned to the **left edge** (hard-coded) via the `fixed`
  frozenset that both `_legalize` and `force_directed_layout` already honor.
- **Decap snap** `board_placer._snap_decouplers`: moves each `decouples` cap to
  `decoupler_proximity_mm` beyond the IC's named power pad, along the outward
  radial from the IC centre. **No orientation, no via, no loop-area, no
  bulk-vs-HF tiering** — pure proximity.
- **PDN oracle already exists and is ANALYTIC (fast).** `analysis/ac_pdn.py`:
  `cap_impedance(f, c, esr, esl)`, `pdn_impedance_profile(branches, f)`,
  `analyze_ac_pdn(...)` graded vs a target impedance with anti-resonance peaks;
  `default_cap_model(package)→(ESR, ESL)`, `self_resonant_freq`,
  `plane_capacitance`, `_discover_decoupling_caps`. **It does NOT yet add a
  placement-dependent mounting/loop inductance** — that's the hook (Thread B).
- **EM oracle (expensive)** `openems/` (export/mesh/run): full-wave, slow — the
  Phase-15 "Freerouting" of this phase. Use sparingly to validate the analytic
  PDN model + the loop-inductance formula, never in the placement inner loop.
- **Two pieces of constraint prior art already exist — neither makes the board
  *placer* honor user intent:**
  - **IPC-level `constraints.json`** (`kicad_mcp/constraints.py`, the Phase-1
    transverse slice): a `{project}.constraints.json` sidecar pins fixed refs
    (USB-C, mounting holes, stacking headers) with optional `x/y/rotation/layer/
    tolerance`; Phase-1 mutations + `find_footprints(fixed=…)` *refuse to move*
    them (`refuse_if_fixed`). It guards against disturbing a pinned part — it does
    NOT seed the placer. Thread A should make `place_board` **read this same
    sidecar** (don't invent a second constraint format) and treat its entries as
    fixed anchors.
  - **Schematic-side `placement_hint` grammar** (`authoring/sch/placement/`):
    `near`/`within`/`top_edge`/`bottom_edge`/`avoid_left|right`/`adjacent_to`,
    `criticality="high"`→pinned, role zones. The **board placer has none of
    this** — Thread A ports the *concept* (not the code) onto `board_placer`.

---

## Thread A — user placement constraints (ship first)

**The gap.** Today `place_board` auto-arranges everything; the only board-side
"constraint" is the hard-coded connector→left-edge rule. A user cannot say "USB
on the **right** edge at (80, 30), locked" and have the placer arrange the rest
around it. (You *can* set `pcb_at_mm` + `place_board=False`, but then **no**
placement runs at all — all-or-nothing.)

**The mechanism is already there.** Both the legalizer and the force-directed
placer take a `fixed` frozenset of refs that are pinned (absorb no displacement,
still emit forces/repulsion). User-constrained parts are just *additional* fixed
anchors. So Thread A is mostly a spec surface + a resolver that turns constraints
into `(fixed_positions, fixed_refs)` the existing passes consume.

**Proposed spec surface** (per-part, on `PartSpec` or a board-level
`constraints` list — pick one, keep board-less specs byte-identical):

```
placement:
  at_mm: [80, 30]          # absolute; lock here
  edge: "right"            # OR snap to a named edge…
  edge_pos: 0.5            # …at a relative position along it (0..1), optional
  rotation_deg: 90
  lock: true               # hard-pin (else a strong soft pull)
  region: [x0,y0,x1,y1]    # OR keep inside a rect (soft or hard)
```

**Design decisions to make:**
- **Absolute vs edge vs region** — support all three; absolute+lock is the MVP
  ("USB at exactly (80,30)"), edge is the ergonomic case ("USB on the right"),
  region is the soft case ("RF stays top-left").
- **Hard vs soft.** `lock:true` ⇒ add to `fixed`, never moved (legalizer pushes
  *others* away; if infeasible, report a violation rather than silently move it).
  Soft ⇒ a strong attractive term toward the target (cascade: seed there; FD: a
  zone pull like the schematic side).
- **Outline coupling.** An explicit `BoardSpec.size_mm`/`outline_polygon` is
  required to resolve "edge" to coordinates (which edge of *what* board). Edge
  constraints imply the board outline is pinned, not bbox-fit — make that a
  validation error if missing, with a clear message.
- **Conflict + feasibility.** Two locked parts overlapping, or a lock outside the
  outline ⇒ surface a structured violation (don't quietly relocate). The scorer
  already has hard tiers; add a `constraint_violations` tier above HPWL.

**No oracle needed** — this is deterministic geometry. It's the right first slice:
high user value, unblocks real boards (every enclosure dictates connector
positions), and it *also* derisks Threads B/C, which both need "pin this part,
optimize the rest."

---

## Thread B — electrically-aware decoupling-cap placement

**The physics.** A decap's job is a low-inductance charge reservoir for the IC
power pin. What matters is the **mounting loop inductance** L_mount of the path
*IC power pin → cap → cap ground pad → ground via → plane → IC ground pin*. At
high frequency the cap's *effective* series inductance is `ESL_cap + L_mount`,
and the PDN impedance there is `≈ ω·(ESL_cap + L_mount)`. Proximity (today's
`_snap_decouplers`) is a crude proxy for this; the real levers are:

- **Loop area** — cap as close to the pin as possible, AND the ground via as
  close to the cap ground pad as possible (loop area, not just cap-to-pin
  distance, sets L_mount).
- **Orientation** — rotate the cap so its *power* pad faces the IC power pin and
  its *ground* pad faces the via (this is Phase-15's deferred "idea B —
  connection-aware orientation", applied to decaps; there's a parallel
  schematic-side orientation experiment to borrow intuition from).
- **Bulk vs HF tiering** — the small HF cap (0402/100 nF) wins the spot closest
  to the pin; bulk (10 µF) can sit further. Today all `decouples` caps are
  treated identically. Tier by parsed capacitance / package self-resonant freq.
- **Via assignment** — where the decap's ground via lands is part of placement,
  not just routing. Reserve/position it with the cap.

**The validation cascade (this is the point).**
1. **Geometric proxy** `L_mount(geometry)` — a fast closed-form estimate from
   loop area / cap-pin-via distances. Drives the placement inner loop.
2. **Analytic PDN oracle** (`ac_pdn`, cheap) — extend the cap model so each
   branch's L = `ESL_cap + L_mount(placement)`, then `analyze_ac_pdn` gives
   `|Z(f)|` vs target. **First task: validate that L_mount actually moves the PDN
   oracle** (ρ of proxy vs |Z| at the IC's switching band across a fixture
   corpus) — exactly the Phase-15 gate. If a "tighter loop" proxy doesn't lower
   the PDN oracle, it's RUDY again; find the real signal.
3. **Full-wave EM oracle** (`openems`, expensive) — validate the analytic PDN +
   the L_mount closed form on a *handful* of cases. Never in the loop.

**First slice:** wire placement-dependent L_mount into `ac_pdn`'s cap model
(today it's a fixed per-package ESL), build the decap fixture corpus, and run the
proxy-vs-oracle ρ gate **before** writing any placement objective. Only if the
loop proxy predicts the PDN oracle do we add an `objective="pdn"` decap term to
the placer (default-off, byte-identical, like every Phase-15 lever).

---

## Thread B′ — current-driven design rules + copper pours (+ via stitching)

Same move as B — **make the electrical analysis a driver, not a checker** — but
for design *rules* and *copper*, not part positions. Three pieces.

### B′.1 — current-driven trace width (replace the name list)
**The gap.** Trace width is set by net *name* today: `derive_layout_rules`
(`analysis/layout_rules.py`) puts a net in `HighCurrent_Power` (0.50 mm) only if
its name is in a hardcoded set `{+BATT, VBUS, +5V, +VDC, +VSYS, …}`; everything
else gets `Power` 0.30 / `Ground` 0.40 / `Default` 0.20 mm. A `+VSOLAR_IN`
carrying 5 A silently lands on the 0.20 mm Default. The physics already exists
but only as a **post-hoc check**: `pdn.py::check_ampacity` (IPC-2221
`I = k·ΔT^0.44·A^0.725` → `min_width_mm`) and `analyze_pdn` (IR-drop) compute the
*required* width but never *set* it.

**The fix.** Estimate each net's current, then pick the class width that
satisfies **both** ampacity (ΔT budget) **and** IR-drop (V_drop budget) — the two
oracles already return those targets; B′ just feeds them back into
`NetClassDefinition.track_width` (and via size). Width becomes
`max(min_width_ampacity, min_width_ir_drop, fab_floor)` per net/class.
- **Where current comes from** (in rough order of fidelity): explicit per-net
  annotation → the source IC's rated output current (Phase 10b/11 datasheet
  data) → a rule-of-thumb from rail role. Unknown ⇒ keep the name-based default
  and flag "width not current-verified" (honest, not silently wrong).
- **No new oracle** — ampacity/IR-drop are closed-form and already validated; this
  is a deterministic rule-derivation change, gated by re-running `check_ampacity`
  on the emitted board (the width it sets must clear the check it's derived from).
- Default-off / name-based-fallback keeps every current-less board byte-identical.

### B′.2 — copper-pour generation (today: none)
**The gap.** `build_pcb` emits **no zones** ("no tracks and no zones"). Pours
exist only if a human adds them; `pdn.py::_parse_zones` only *reads* them. So
nothing decides "drop a GND pour here." Decisions a generator must make:
- **Which nets** get a pour (ground always; high-current rails as plane shapes on
  the inner layers of a 4-/6-layer stack; the net-class ladder already labels
  these).
- **Which layer(s)** — a dedicated GND plane on `In*.Cu` for ≥4-layer boards
  (`BoardSpec` already carries the stackup); a top/bottom fill on 2-layer.
- **Outline** — board-outline inset by the class clearance; respect keepouts
  (Thread C / switcher zones).
- **Connection style** — thermal-relief spokes on pads vs solid (a fab/thermal
  trade), set per net class.
- **Grading** — `pdn.py` **already meshes pours + solves effective plane
  resistance** and `ac_pdn` gives plane capacitance, so a generated pour is
  immediately gradeable by the existing oracle (no new solver). openEMS (7c) is
  the expensive check for plane resonance.

### B′.3 — via stitching for the pours (the part to get right)
A pour is only as good as its connection to the rest of the same net on other
layers and its return-path integrity. Stitching is **part of pour generation**,
not an afterthought, and it comes in four flavours — each with a different rule:
- **Plane-to-plane (PDN)** — same-net pours on different layers must be **one
  electrical node**; without stitching vias the layers float relative to each
  other and the plane's spreading inductance balloons. The PDN graph
  (`_add_zones_to_graph`) **already stitches multi-layer pours through vias with
  real barrel resistance**, so *via density is a directly-gradeable knob*: more/
  closer stitches → lower modeled plane resistance + lower connection inductance.
  Rule of thumb: a stitch grid at a pitch set by the target plane impedance
  (denser near high-di/dt loads), validated by re-meshing in `pdn.py`.
- **Return-path (SI)** — at every layer transition of a high-speed signal via,
  place a **ground via adjacent** (within ~1–2 mm) so the return current has a
  continuous path; a missing return via is a reference-plane discontinuity (a
  Thread-C SI rule — the via that carries the signal *implies* a stitch via).
- **Edge / via-fence (EMI)** — a perimeter ring (and fences around noisy
  sections) suppresses edge radiation and cavity-mode resonance; **pitch ≤ λ/10
  (ideally λ/20)** at the highest frequency of concern (λ from the dielectric
  εr). openEMS validates the cavity modes; the closed-form λ/N rule sets the
  default pitch.
- **Thermal** — a via array under an exposed-pad (QFN/DFN) drains heat into the
  GND plane; pitch/count from the package's thermal-pad drawing (Phase 10b
  geometry) + a thermal-resistance budget.

**Plumbing that exists:** the IPC `add_via` primitive (`ipc.py`) places vias; the
PDN mesh models them; `BoardSpec` carries the stackup; the net-class ladder
labels the nets. B′.3 is a **stitch-pattern generator** (grid / fence / per-
transition / thermal-array) that emits vias with the pour, parameterised by the
rule above and graded by the PDN/EM oracle — default-off, byte-identical.

**Sequencing within B′:** B′.1 (width) is the cheapest, shippable independently,
and directly answers the "power traces must be thicker" need. B′.2 (pours) +
B′.3 (stitching) go together and lean on the same PDN oracle as Thread B — do
them after B′.1 and alongside/after B.

---

## Thread C — PDN / SI feeding routing decisions

**The gap.** `analysis/` (PDN, AC-PDN, layout-rules, switcher keepouts) and
`openems/` are **post-hoc analysis** — they grade a finished board, they don't
steer placement or routing. Net classes (Phase 14d: power/ground/high-current/
diff-pair, controlled impedance) are the only electrical signal the router
currently consumes.

**Where SI should bite (each its own validated slice):**
- **Length / skew matching** — diff pairs and parallel buses routed to equal
  length (the net-class system knows which nets; the router doesn't match yet).
- **Crosstalk spacing** — aggressor/victim spacing (≥3·W) as a routing keepout,
  derived from which nets are high-dV/dt vs sensitive (the layout-rules
  classifier already tags some of this).
- **Reference-plane continuity / return path** — keep high-speed nets off plane
  splits and over a continuous return; a placement+layer-assignment concern as
  much as routing.
- **Sensitive-net keepouts** — `derive_switcher_keepouts` already exists; this is
  the template: an SI rule → a geometric placement/routing constraint.

**Methodology, same as B:** the EM/field oracle is expensive, so each SI rule
needs a fast proxy validated against the field solver (or against a measured/
reference design) before it gates routing. Don't ship an SI heuristic that hasn't
been shown to predict the SI oracle.

**Sequence C after A+B** — it's the deepest thread, needs the router to consume
new constraint types, and benefits from A (pin the critical nets' endpoints) and
B (the PDN-aware mindset + the analytic-oracle plumbing).

---

## Proposed sequencing

1. **A1** — spec surface + resolver for **locked absolute** placements
   (`placement.at_mm + lock`), threaded into the cascade seed + FD `fixed` set +
   a `constraint_violations` hard scorer tier. Deterministic, +tests, default-off
   byte-identical. (MVP: "USB at exactly (80, 30)".)
2. **A2** — **edge / region** constraints (`edge:"right"`, `region:[…]`), soft and
   hard variants; requires an explicit outline. Port the schematic-side grammar
   *concept*.
3. **B′.1** — **current-driven trace width**: feed the `check_ampacity` +
   `analyze_pdn` targets back into `derive_layout_rules`' class widths (name-based
   fallback when current is unknown). Cheapest electrical win, ships on its own,
   directly answers "power traces must be thicker." Gate: the set width clears
   the ampacity check it was derived from.
4. **B1** — placement-dependent **L_mount** into `ac_pdn`'s cap model + decap
   fixture corpus + **the proxy-vs-PDN-oracle ρ gate** (no placement change until
   it passes). Validate openems vs analytic on a few cases.
5. **B2** — if the gate passes: an opt-in **PDN/loop decap objective** + tiering
   (HF-closest) + connection-aware decap orientation (Phase-15 idea B).
6. **B′.2 + B′.3** — **copper-pour generation + via stitching** (plane-to-plane,
   return-path, edge-fence, thermal), graded by the existing `pdn.py` plane mesh +
   `ac_pdn` plane cap; openEMS for cavity resonance. Goes with/after B (shared
   oracle).
7. **C** — SI rules → routing/placement constraints, one validated rule at a time
   (length-match → crosstalk spacing → plane continuity); return-path stitching
   (B′.3) is the bridge from C into B′.

**Cross-cutting:** keep the `placer_config(strategy)` seam — these become new
opt-in knobs / strategies, never default-on until oracle-validated, and always
default-off byte-identical (the Phase-15 contract).

## Open questions
- Spec surface: extend the existing **`{project}.constraints.json`** sidecar
  (already has `x/y/rotation/layer/tolerance` per fixed ref — add `edge`/`region`/
  `lock` and have `place_board` read it) vs a per-part `placement:` block on
  `PartSpec` vs both? (Lean: reuse `constraints.json` so there's ONE constraint
  format the placer and the IPC mutation guard share; add a per-part `placement:`
  block only if co-locating with the spec part proves more ergonomic.)
- Does the analytic PDN model capture enough of L_mount to be a faithful oracle,
  or does it need an openems-fit correction term per package/stackup?
- Decap ground-via placement: own it in the placer, or hand the router a "via
  must land within r of this pad" constraint (Thread A region applied to a via)?
