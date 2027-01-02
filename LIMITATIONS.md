# Findings & Limitations

Running log of what we've learned while building kicad_mcp, what works, what
is brittle, and what to revisit.

---

## Analytical PDN (Phase 7b)

### What works

- **`analyze_pdn`** on any explicitly-routed power net: parses `.kicad_pcb`
  for tracks + vias belonging to the target net, builds a resistor-weighted
  networkx graph, runs shortest-resistance path source→sink, and reports
  V_drop = I·R per sink against a caller-specified budget. Matches
  `R = ρ·L / (w·t)` to machine precision on a synthetic 10 mm × 0.2 mm
  × 1 oz track (24.57 mΩ for L=10 mm).
- **Two PCB file shapes handled** — KiCad's native save writes a top-level
  `(net N "name")` table + inline integer `(net N)` refs; Freerouting's
  SES writeback drops the table and uses inline quoted-name refs like
  `(net "STAGE1")`. The parser detects the missing table and synthesizes
  sequential ids from the string refs it encounters.
- **Through vias on multi-layer boards** expand from their declared
  `("F.Cu" "B.Cu")` span to every enabled copper layer, so an inner plane's
  via stub sees the same via as the outer layers. Via resistance is split
  across layer-pair edges so one via = one `via_resistance_ohm` total
  regardless of span.

### Confirmed quirks

- **`.kicad_pcb` layer declarations vary in arity.** Copper layers are
  `(N "Name" type)` (3 fields). User layers add an alias: `(N "Name" type
  "Alias")` (4 fields). The parser needs to index `layer[2]` for type and
  `layer[1]` for name. Initial version indexed `[3]` / `[2]` and missed every
  layer, silently producing an empty copper-layer list.
- **`sexpr.find_all` recurses.** It catches `(net …)` refs inside
  segments/vias/pads, not just top-level net-table entries. Distinguish by
  `len(entry) == 3` + numeric first arg to count only the table entries.
- **Pad positions need footprint rotation applied.** Pad-local
  `(at px py)` coordinates are Y-up math; the enclosing footprint's
  `(at fx fy frot)` applies the rotation. PDN's `_parse_pads` runs
  `_rotate(px, py, frot)` before adding footprint origin. (Matches the
  emitter-side convention documented in CLAUDE.md — pad-local coords stay
  unrotated, KiCad transforms at render/DRC/STEP time.)

### Known limitations

- **Rail-sink auto-discovery (SR-653) defines a "load pad" narrowly, and the
  narrowness is the point.** `analyze_pdn(discover=…)` /
  `analyze_all_power_rails(discover=…)` take a net pattern plus a current and
  find the rail's sinks themselves (see
  `kicad_mcp/analysis/pdn_sinks.py`, whose module docstring is the spec). The
  default `strategy="consumers"` counts a pad as a load **iff 12a's
  `annotate()` tagged its schematic pin `power_in`** — the same signal
  `build_power_tree` uses for `consumer_count`. Consequences worth knowing:
  * A **resistive** DC load (a bleeder, a dummy load, an LED string) is
    **missed**: its pin is `passive`, so it reads as a sense/pull resistor.
    Discovery would rather miss a 2 mA indicator than hand a real load's share
    of the current to a 10 kΩ divider. Use `include_refs` to add it back.
  * On a board with **no sibling `.kicad_pro`/`.kicad_sch`**, or one whose
    symbols carry no pin names, there is no annotation to read and discovery
    degrades to a refdes-prefix rule (`U`/`J`/`P`/`M`/`K`). It reports
    `discovery_method: "refdes_prefix"` and warns — it does not pretend the
    stronger rule ran.
  * The **source** ladder is explicit → 12a power tree → a PCB-only refdes
    guess (`U`/`J`/`P`/`BT`, warned). The last rung is *more* than
    `analyze_pdn`'s own source auto-resolution can do (that one needs the
    project file), so a bare `.kicad_pcb` is analyzable through discovery
    where it is not through `load={…}` with the source omitted.
  * `strategy="worst_case_pad"` is a **worst-case probe, not a consumer
    inventory**: it injects the whole stated current at the highest-resistance
    pad on the rail. Right answer for a rail whose loads are off-board (a
    regulator board's output), wrong answer if you wanted a per-consumer
    breakdown. It costs one extra zero-current solve to rank the pads.
  * Zero load pads, zero matched nets, and a load with no current stated are
    all **errors**, never empty-sink reports. An explicit empty sink list
    (`load=`, `currents=`) has nothing to judge: `all_within_budget` is `null`
    and `not_checked` says why, as for a rail whose voltage neither the caller,
    the spec nor its name gives (#845).
- ~~**No copper pour / zone handling.**~~ **DONE (7b-planes).** Pours are
  parsed (`_parse_zones`) and meshed into the conductor graph as a square
  resistor grid (each edge = sheet resistance `ρ/t`); pads/tracks/vias on the
  pour stitch into it. Any net with a pour switches from shortest-path to
  **effective resistance** (reduced-Laplacian solve), so 2-D current spreading
  combines correctly — solar_charger's +BATT and the 4-layer GND plane now
  resolve. **Since #239 the solve is a sparse LU** (`scipy.sparse`, CSC +
  `splu`, one factorization for every sink): solar_charger's GND fill at
  0.5 mm (20.7 k nodes) solves in 0.05 s where the dense `np.linalg.solve`
  took 27 s, agreeing to 3e-10; 82 k nodes in 0.26 s, 329 k in 0.9 s. The node
  cap went from 2,500 (which coarsened a 4-layer plane to ~2 mm) to 250,000;
  at that size the networkx graph and the fill meshing are the cost (3 s at
  82 k, 14 s at 329 k), not the solve. Past the cap the mesh still coarsens
  with a warning.
  **Since #238 the mesh is the filled copper**, not the zone outline: each
  `filled_polygon` island is meshed on its own (`zone_copper_polygons`), so
  anti-pads, clearance moats and splits are voids, and each grid edge is as
  wide as the copper it crosses (no bridging a slot narrower than the step).
  `mesh.copper_basis` (`"filled"` / `"outline"` / `"mixed"`)
  and `mesh.zones` (one row per pour-layer) say what was meshed; a board that
  was never refilled falls back to the outline **with a warning** (an upper
  bound: the drop is optimistic). Islands no terminal reaches are dropped
  (`mesh.islands_dropped`).
  **Contacts are real copper (#270, #271).** The grid is closed (nodes on the
  fill's edges), so a plain sheet is `ρ/t · L/W` at any step, and a pad, via or
  track end spreads current at its own size, not at the grid cell's. A pad in a
  thermal relief joins through the spokes the filler drew, each
  `ρ/t · gap/width` (`thermal_relief` on the terminal); a relief with **no
  spoke left is an open**. A via joins only the copper its ring touches, so one
  standing in a split no longer bridges it (the old 1 mm reach did).
  **A track over its own pour is the pour (#347)**: it adds no resistor in
  parallel, and its current in `segment_currents` is its width's share of the
  sheet current there. Off the pour it is a resistor as before.
  ⚠ **A fill needs a finer grid than an outline.** Necks between anti-pads are
  often < 1 mm; one narrower than the step breaks the island apart on the grid
  (`mesh.islands_fragmented`, warned). The solve re-meshes at half the step
  while a terminal reads as cut off (#239: down to 0.25 mm,
  `_MIN_ZONE_RESOLUTION_MM`, within 10 s of meshing, `_ZONE_REFINE_BUDGET_S`),
  then while any sink's resistance still moves by more than 5 % and the finer
  mesh has at most 25,000 nodes (#270). `mesh.refined_from_mm` names the asked
  step; `mesh.convergence` says how far the answer moved over the last halving
  and warns above 5 %. `segment_currents` and the ampacity checks use the same
  mesh (#272). solar_charger's GND settles at 0.5 mm still moving by ~8 %:
  J1.B12→U1.35 reads 3.2 mΩ, where an independent 0.1 mm raster of the same
  copper reads 4.0 (the other sinks are within ~10 %); +BATT J3.1→U3.8 / U4.1
  reads 2.7 / 2.6 mΩ against 2.7 / 2.6. Where a tight pad escape
  decides the answer, expect 10–20 %, not 1 %, on a large pour.
  **A through-hole pad joins its layers (#245)** through its plated barrel,
  25 µm of copper round the drilled hole over the span between layers
  (~0.34 mΩ for a 1 mm hole through 1.6 mm); a lead soldered into the hole
  would lower it and is not modelled.
  A track **arc** is read as its chord (shorter than the arc, and placed on the
  pour by where the chord runs).
  **One net per solve: the ground return is not in the drop (#860).** Every report
  says so in `not_included`. `load["return_net"]` on `analyze_pdn` solves the return
  with the same currents and judges the budget on the loop. It takes each part's
  largest pad on that net (an upper bound for a part with several) and leaves out
  what other rails send through the same ground. `analyze_all_power_rails` and the
  `design_review` row cannot solve it yet.
- **`check_ampacity` never passes a pour (#860).** Under `loads` it grades the
  hardest-worked straight cut across each pour island (between two mesh lines,
  along x and y) and fails one over the budget. A neck between two mesh lines or at
  an angle to them reads wider than it is, so no hot cut is `null`, not `true`.
  `analyze_ac_pdn`'s plane capacitance reads the same fills, and since #273
  only where the rail's copper faces return copper: each rail-pour layer is
  paired with the return pours above and below it, `A` is the overlap of the
  two fills, and `d` / εr are that layer pair's own. The pairs add in parallel
  and are listed in `plane_pairs` (largest first). Before, it was the rail's
  whole area over the thinnest dielectric anywhere in the stack (up to 12x too
  high over a 1.2 mm core). Blind spots: tracks and pads do not count as
  copper, fringing is ignored, and another net's plane between the two blocks
  the pair completely. A rail pour facing no return **pour** gets no plane
  capacitance and no cavity, and a warning. An unfilled rail or return pour is
  read by its outline (`plane_copper_basis`, with a warning): an upper bound.
- **`analyze_ac_pdn` sweep, return nets and VRM (#285).** Peaks are refined, so
  their height no longer moves with `points_per_decade` (it was good to about
  ±15 % on a sharp peak), and every reported peak is a point of the returned
  curve. With no `return_net` / `return_nets` every ground-named net (the power
  tree's `classify_net`: GND, AGND, PGND, VSS, 0V …) counts, **as one node**:
  the impedance between split grounds is not modelled. `vrm_model: "default"`
  marks the generic 2 mΩ + 2 nH regulator; no part data carries an output
  impedance, so pass `vrm=`. Mounting loops come only from `cap_geometry`; the
  board is not read for them.
- **~~`build_pcb` emits no copper pours.~~ DONE (Phase 16 B′.2).**
  `build_pcb(generate_pours=True)` now generates pours: a ground return plane
  always (B.Cu on 2-layer, In1.Cu on ≥4-layer) and — opt-in `pour_power_planes`
  — the dominant power rail on `In2.Cu` (≥4-layer). ⚠ **Generated zones carry
  only their outline; KiCad must refill them** (`KiCadCli.refill_zones` =
  `drc --refill-zones --save-board`, or `export gerbers --check-zones`, which is
  now on by default) to materialise the `filled_polygon` — without that the pour
  is inert in gerbers/plots/DRC connectivity (the analysis stack `pdn`/`ac_pdn`
  falls back to the *outline* when there is no fill — #238 — so it's gradeable
  pre-refill, with a warning, but fabrication is not).
  A naive pre-filled solid rect can't be emitted — it would short every
  foreign-net pad it covers; only KiCad's filler computes the anti-pads +
  thermal reliefs. ⚠ A power plane is **not** unconditionally good: its
  interplane capacitance can add a PDN anti-resonance (measured: a small,
  thick-core-split 0.45 nF plane *raised* peak |Z|) — hence opt-in + grade with
  `analyze_ac_pdn`. Outline insets from the board edge by `pour_clearance_mm`
  (0.5), which is not the gap to other copper: that is `pour_copper_clearance_mm`
  (#267; unset = the board's default clearance, and KiCad keeps the larger of it
  and the net class's, so it only widens). A board too small to inset emits no pour. Polygon outlines pour to
  their AABB (convex/rect is the V1 case, like the Edge.Cuts emitter).
- **`analyze_ac_pdn` plane-cap validity band — quasi-static, below the first
  cavity mode only.** The plane pair is modelled as a single lumped
  `plane_capacitance = ε·A/d` (`ac_pdn.py:94`). openEMS cross-check (issue SR-91,
  `design/openems_ac_pdn_cavity_2026-07-13.md`): the FDTD mesh reproduces the
  closed-form rectangular-cavity modes `f_mn = (c/2√εr)·hypot(m/Lx, n/Ly)` of a
  bare 50×30 mm / 0.2 mm FR4 plane pair to **≤4.5 % (first three modes ≤1 %)** —
  so the meshing path is trustworthy. The honest ceiling: the lumped branch is
  faithful only **below the first cavity mode `f10 = (c/2√εr)/Lx`** (1.43 GHz for
  that fixture). Above f10 the plane is a distributed 2-D cavity whose modal
  impedance peaks the single-C model *structurally* cannot represent — it shows
  its |Z| *minimum* where the field solution *peaks*. Two caveats: (1) the model
  is a **whole-plane bulk abstraction** (total C as one node), not a point /
  spatial impedance predictor — a vertical-port FDTD `|Z_in|` and the lumped `|Z|`
  are different quantities and don't track in magnitude; on a *bare* plane its
  only feature, a ~200 MHz plane‑C↔VRM‑stub anti-resonance, is a lumping artifact
  absent from the field solution. It grades **bulk decoupling** (plane C among
  VRM + caps), for which the sub-f10 band is the right regime. (2) FDTD is **not**
  wired into `analyze_ac_pdn` and no cavity modes were added to the lumped model
  — this is an honesty band, not a model change. **Since #240 the band is
  enforced:** a rail with a pour over a resolved plane-pair dielectric returns
  `plane_cavity_f10_hz` / `plane_cavity_f01_hz` (and `plane_cavity`: extent,
  εr, gap), every sweep point above f10 carries `out_of_model: true` (a list
  aligned with `freq_hz`; `model_ceiling_hz` is the edge) and is left out of
  `peak`, `within_target`, `margin` and `anti_resonances` (those above go to
  `anti_resonances_out_of_model`), with a warning. A 100 × 80 mm FR-4 pair has
  f10 = 0.707 GHz, so the top of the default 1 GHz sweep is no longer graded; a
  30 × 20 mm pair (2.36 GHz) is unchanged. Blind spots: the extent is the
  **bounding box of the rail's pour outlines** (`approximate: true` for an
  L-shape, several pours, or a pour with cut-outs) — never smaller than the
  copper, so f10 errs low and the band errs toward grading less; εr is that of
  the rail's main plane pair, the one with the most capacitance (#273); the
  return plane's own extent is not read (where it covers only part of the rail
  pour the real cavity is smaller and f10 higher than reported). A sweep that starts above f10
  has no verdict (`within_target: null`), not a pass. The slotted return-path field
  validation is now DONE (`make_return_path.py`,
  `design/openems_return_path_2026-07-13.md`); the via-fence cavity validation
  (`make_via_fence.py`) is now DONE too
  (`design/openems_via_fence_2026-07-13.md`).
- **`analyze_ac_pdn` plane spreading inductance to the load (#242) — closed
  form, infinite plane, below f10.** With `load_ref` (or `load_at_mm`) every
  cap's branch gains `L = (μ0·d/2π)·ln(s²/(r_cap·r_load))`: the via-to-via
  inductance through the plane pair, with `d` the gap of the rail's main pair
  (`plane_pairs[0]`; further pairs in parallel would lower it) and `s` the
  distance from the cap's rail pad to the **nearest** load rail pad. Each cap
  reports `load_sep_mm` and `spreading_l_h` (already inside `esl_h`). Moving a
  cap from 2 mm to 40 mm over a 0.1 mm gap adds `(μ0·d/π)·ln 20` = 120 pH.
  **openEMS cross-check** (`test_openems_plane_spreading_242.py`, the SR-91
  bare 50 × 30 mm / 0.2 mm pair, two 1 mm strip ports with r_eq = w/4, a
  closed PEC box, read at 100 MHz): FDTD 158 / 211 / 274 / 351 / 416 pH
  against 166 / 222 / 277 / 333 / 365 pH at s = 2 / 4 / 8 / 16 / 24 mm. That
  is **within ±6 % for 2–16 mm**, and the closed form reads **14 % low at
  24 mm**, where the ports are 13 mm from the open edges. The mesh moves it
  by about 5 %: at 0.25 mm, s = 8 mm reads 288 pH, +3.8 % against the closed
  form, where 0.5 mm read −1.2 %. The honest band is **±10 % for 2–16 mm**. The term is
  flat in frequency to 300 MHz (≤ 2 %), and the even mode returns the plane C
  within 5 %. The issue's `(μ0·d/2π)·ln(s/r)` is one via's share of the loop
  and misses by 45–55 %. Blind spots: (1) **no edge term**: near an open
  board edge the real inductance is higher than the closed form, so a cap or
  load close to the edge is graded optimistic; (2) a pad stands in for its
  via. The board's actual vias, their count and their radius are not read:
  radius 0.15 mm, or `cap_geometry[ref]["via_radius_mm"]`; (3) every cap still
  sits in parallel at the load node. There is no mutual inductance between
  caps and no distributed plane model; (4) a rail with no plane pair gets no
  term, only a warning, because trace inductance to the load is not modelled;
  (5) the term is added on top of a `cap_models` `esl` override. The override
  is the part, and the spreading is the board. MUR boundaries diverged after
  the pulse on this two-port (energy to `inf` by ~70 k steps, whatever the
  port impedance), which is why `simulate_ports(boundary="PEC")` exists.
- **~~`build_pcb` emits no via stitching.~~ DONE (Phase 16 B′.3).**
  `build_pcb(generate_stitching=True)` pours GND on every (non-power) copper
  layer and drops a GND through-via grid at `stitch_pitch_mm` (5), clipped to the
  inset outline and skipping part courtyards (no via lands on a pad). Validated
  by the PDN mesh: plane-to-plane resistance drops monotonically with stitch
  density (0 stitches ⇒ the layers are *isolated*, no bridge). It stitches GND
  only, and only where a via joins two GND pours (SR-1796): a 2-layer VCC/GND
  plane pair (`pour_specs`) has one GND pour, so it gets **no vias**, by design
  (`result["stitching"]["reason"]` says why). Of several ground nets it stitches one: the
  one poured on two or more layers, then the one with the larger pour (#1337). With
  `generate_pours` every ground gets the same outline on the same layers, and KiCad fills
  the one whose zone has the higher uuid; the vias go to that one. Where that is another
  ground on each layer there is no via, and `filled_by_another_ground` names the layers.
  The default `"grid"` style has no edge row; `stitch_style="targeted"` adds a perimeter row at `stitch_pitch_mm`.
  **Neither is a power-cavity fix:** a perimeter GND fence through a VCC plane
  deletes no VCC/GND cavity mode (#244, #529: f10 about −1 %). The lever for those modes
  is edge decoupling or an RC edge termination. Like pours, the
  vias need a refill to materialise in fab (they're real `(via)` items, so they
  DO reach gerbers without refill, unlike zones — only the *pours* need the
  refill). The **plane-to-plane** stitch flavour ships at build time; the
  **return-path** flavour now ships as a post-route fixer —
  `authoring.return_path.add_return_path_vias(pcb_in, pcb_out, signal_nets,
  reference_net="GND", radius_mm=, existing_ok_mm=)` drops a GND companion via
  beside each signal-net via (spanning the same layer pair) when none is within
  `max(existing_ok_mm, 2·radius_mm)`; it's the fixer the C5 grader points at.
  ~~⚠ v1 uses a fixed +x offset (no obstacle/pad dodge)~~ → since #243 it tries
  the 4 cardinals, the 4 diagonals, then rings out to `2·radius_mm`, and takes the
  first site clear of foreign copper, holes (hole-to-hole for every net), the
  board edge and via-barring rule areas under the board's own `.kicad_pro`
  netclass / `.kicad_dru` rules, and inside a reference pour on ≥ 2 layers of
  the via span (`return_path_sites.SiteChecker`). A via with no legal site is
  reported in `skipped`, never emitted. The old default site (+x at 0.5 mm)
  overlapped the signal via's own copper — every default stitch was a short.
  ⚠ Remaining: `.kicad_dru` conditions are not evaluated — every `clearance` /
  `hole_*` / `edge_clearance` minimum in the file is applied to every pair
  (conservative: may refuse a legal site, never accepts an illegal one); the
  pour test reads zone OUTLINES, not fills (a site inside an outline but in a
  fill void left by island removal or a thermal pattern still counts). Another
  net's pour IS an obstacle (its stored fill, else its outline): measured on
  solar_charger, a GND via dropped inside a stale `+BATT` fill is loaded by
  KiCad 10 on `+BATT` — zero DRC errors, the stitch silently a power via. A via
  touching a foreign track keeps its net on KiCad 10.0.9, but bare DRC reports no
  error there either; only via-on-via overlap is (`shorting_items`). Since #264
  the via-writing tools (`add_return_path_vias`, `generate_rf_fence`,
  `stitch_planes`, `route_planes`, `repair_planes`) read their output back
  (`core.via_net_check`: a kicad-cli re-save plus declared-net geometry) and
  return `ok: False`, `error: "via_net_changed"`. ⚠ `verify=False` (return path:
  `verify_nets=False`) leaves it out. `ipc_add_via` runs it on the live board's text
  after its commit, a batch once in `ipc_end_batch` (`run_drc=False` skips both);
  tested on a fake board with a real kicad-cli, not yet against a live KiCad. `generate_rf_fence` picks its sites with the same `SiteChecker` (#265),
  except that a foreign pour with no stored fill does not block a fence via. ~~openEMS field validation pending~~ → the
  return-path *physics* is now openEMS-validated (issue SR-91,
  `design/openems_return_path_2026-07-13.md`): a signal trace crossing a finite
  slot in its reference plane shows **frequency-growing insertion loss** (return-
  current detour = series L) — measured **0.0 dB @1 GHz → 14.5 dB @10 GHz**
  excess vs a solid-plane control — and a GND stitch bridge across the slot
  recovers **12.1 dB** of it @10 GHz. So the rule (keep the trace over its pour;
  stitch the return path) is confirmed real + large + effective. ⚠ Those are the
  **2026-07-31 re-measurement** (issue SR-727,
  `design/openems_727_return_path_divergence_2026-07-31.md`): the original
  24 dB / ~20 dB came from a MUR solve that diverged, and the fixture class
  needs `boundary="PML_8"` + 200 k timesteps to stay physical. Caveat: validated with a
  *hand-placed* bridge (the straight trace has no signal via for
  `add_return_path_vias` to key off); exercising that exact code path at a
  layer-change via is the next fixture. Magnitudes are geometry-specific (a
  demonstration, not a calibrated model). ~~**Edge
  via-fence** (λ/10 perimeter ring — needs openEMS cavity validation)~~ → DONE
  2026-07-14 (issue SR-91, `design/openems_via_fence_2026-07-13.md`): a λ/10
  perimeter GND ring on a grounded plate pair acts as an **electric wall** —
  the open-edge m·n=0 cavity ladder (f10 1.43, f01 2.38, f20 2.86 GHz) is
  **deleted**, and the first surviving resonance is the f11-class mode at
  2.67 GHz = **1.87× f10** (−4 % vs ideal-PEC f11: a finite-pitch wall is
  slightly inductive/leaky). Validated against the unfenced plane pair as a
  same-site A/B control (which re-passes the closed form ≤4.5 %). Caveats:
  *grounded* cavity (both plates GND); magnitudes are
  geometry-specific (demonstration, not a calibrated model); solver-tier gate
  `tests/test_openems_via_fence.py` (`-m openems`, quiet box, ~2 min).
  **The live-rail case does not inherit that result** (issue #244,
  `design/openems_live_rail_fence_2026-12-16.md`, `make_live_rail_fence.py`):
  the same ring passing *through* a VCC plane on its 0.9 mm board-rule
  anti-pads (2-layer VCC/GND, and the GND/GND/VCC/GND stack
  `generate_stitching` pours on four layers) **deletes no mode**. f10 stays
  the fundamental at 0.986-0.989× its unfenced control, and f01/f11 move
  0.8-2.5 % down (#529; the 0.973× first reported compared it with a diverging
  control in another box). A ring that never touches VCC cannot short
  the VCC edge, so the power cavity keeps its open-edge ladder. **A perimeter
  GND fence is not a power-cavity fix** — edge decoupling or an RC edge
  termination is; `build_pcb` emits no perimeter ring, and should not add one
  for this reason. Not measured: the fence's other job, containing GND-to-GND
  parallel-plate fields and edge radiation in a multilayer stack. Gate:
  `tests/test_openems_live_rail_fence.py` (`-m openems`, two legs). The
  grounded result re-measured at 180 k timesteps (SR-91's 120 k covers only
  2.3× the excitation, which the health check now calls `under_integrated`)
  holds at 2.690 GHz = 1.88× f10. That run also shows a weak 1.96 GHz
  artefact peak, which would trip SR-91's `min(peaks) > 1.05·f01` gate.
  ~~**Thermal** (via array under an exposed pad — needs the package thermal-pad
  geometry + θ budget) remains deferred, pending its own oracle/inputs.~~ →
  **ORACLE BUILT** 2026-07-26 (issue SR-592,
  `design/thermal_592_oracle_2026-07-26.md`): `analysis/thermal.py` +
  `analyze_thermal_tool` / `rank_thermal_via_arrays_tool`. **driftpin was
  evaluated and is only a *partial* oracle** — its `thermal_composite_wall` and
  `h_estimate` gate our 1-D stack (0.0003 %) and convection (0.16 %), but it has
  **no spreading-resistance model at all**, and every 3-D geometry path
  (`fem_mesh`, `thermal_transient_submit(body=…)`) is broken in that install on
  a PySide6/Qt ABI mismatch. Spreading is the dominant term — a 1-D composite
  wall says vias barely matter (FR-4 core is 5.2 % of the budget, convection
  94.8 %), which is a model artifact: the real mechanism is that vias let the
  *bottom* copper join the spreading. So the model is an axisymmetric
  finite-volume network over the real layer stack, gated against an analytic
  flux-tube eigenfunction solution (< 0.05 %). **Ranking-grade (±25 %)** per
  SR-592's own "ship ranking before prediction" guidance — the *ordering* of via
  arrays is the trustworthy output, not absolute θJA. Caveats: a part is
  credited only with the copper on its own nets, ring by ring around it, as
  filled (#706; a pour with no fill in the file is read from its outline, with a
  warning). Copper of another net under the part does take some of its heat, so
  such a part reads warm; copper is spread evenly within a ring, so a pour on
  one side only reads cool; a part whose nets have about no copper within 10 mm
  is `not_assessed`, not a number; plated holes that belong to the footprint's
  own thermal pad are not counted as thermal vias; isoflux source ⇒ mean pad temperature;
  natural convection assumes a vertical plate. Absolute junction temperature
  still needs per-part θJC — supply it via `dissipation`, or the tool states
  plainly that it returned a *pad* temperature.
- **Chip thermal data (issue SR-617) is harvested deterministically and refuses
  to compose θJA.** `datasheets/thermal_table.py` +
  `extract_chip_thermal_data_tool` parse the datasheet's thermal table with
  `pdftotext -layout` (a text parser, *not* a model call — vision extraction
  fabricates values, and a fabricated thermal resistance is indistinguishable
  from a real one downstream). Handles the TI / ADI-Maxim / ST dialects.
  **Composability is the load-bearing part**: `theta_jc_bottom` (exposed-pad
  path) is preferred, `theta_jc_top` and unqualified `theta_jc` are usable but
  flagged, `theta_jb` over-counts (its JEDEC ring-cold-plate fixture adds
  resistance we also model), `psi_jt`/`psi_jb` are *characterization
  parameters* and never resistances, and **`theta_ja` is never composable** —
  it already contains its own JEDEC board's spreading and convection. A
  datasheet publishing only θJA (routine on ST parts) correctly yields *no*
  usable figure. Blind spots: (1) **exposed-pad geometry is still not
  extracted** — it is the dominant residual in the JEDEC cross-check and SR-592's
  other named missing input; (2) the JEDEC test board's via count is assumed
  (9); (3) `rank_via_arrays` takes one copper coverage for every layer, so the
  2s2p board needs a hand-derived sheet-conductance-equivalent scalar (0.42);
  (4) TI states its JESD51 board in a referenced app note rather than the
  table, so `jedec_board` comes back `None` and the tool warns instead of
  assuming; (5) **a value belongs to the package column it is printed under
  (#585)**: "N/A", "TBD" and dashes go to `not_given`, footnotes and revision
  notes are never read, and a package the datasheet does not list — or packages
  that differ when none is named — gives no composable figure. The package must
  be spelled as the table spells it: TPS62840 prints only the code `YBG`, so
  asking for "DSBGA" finds nothing and lists the codes. One package in two pin
  counts is two packages ("SOIC-8", "SOIC-14"). When two tables give one
  package different figures (LM317's legacy and new die), the larger is used,
  low-confidence, and the reason names the other; (6) ADI's
  one-row-per-package table (`Package Type  θJA  θJC` in the heading) is not
  read, and the result says no metrics were found; (7) without a bottom value
  the fallback is still θJC(top), low-confidence: on a wafer-level package that
  is about 1 K/W and flatters the part, where θJB (20 K/W on TPS62743) is
  nearer the board path. **The JEDEC cross-check is the only gate in the thermal work that
  scores against a measurement** rather than another model. See
  `design/thermal_617_chip_data_2026-07-26.md`.
- **Heat enters through the lead frame when there is no exposed pad (issue
  SR-636).** `analysis/thermal_geometry.py` reads the heat-source geometry from
  the footprint instead of guessing, and classifies it: a pad >=3x the median
  lead **and** >=0.8 mm2 is an exposed pad, otherwise the source is **every pad
  summed**. This fixed a real bug -- `analyze_thermal` previously took the
  largest pad unconditionally, which understated the source by **16x** on a
  WQFN-HR18 and made every no-exposed-pad part look far hotter than it is.
  Shape is deliberately not part of the test: RWL0009A's thermal pad is a
  3.04 x 0.44 mm *bar* (9.9x the median lead) and is correctly classified as
  exposed. With real geometry the JEDEC cross-check moves **TPS61235P -7.2 % ->
  +0.8 %**, leaves TPS25810 at -27 % (its guess was already close) and moves
  BQ25622 +8.7 % -> +11.8 % -- worse, but now honest rather than benefiting
  from two errors cancelling. Blind spots: (1) the **test board's via count is
  now the dominant unknown** and is genuinely per-package, so
  `jedec_cross_check` reports a sweep envelope + `implied_n_vias` rather than
  defending one number -- published theta-JA is bracketed for TPS61235P and
  TPS25810 but **not** BQ25622, which would need >36 vias to reconcile; (2) a
  lead-frame source is a **distributed** one (issue SR-669) — its pads ring the
  package, and a distributed source spreads better than a concentrated one of
  equal area, so its extent is the pad **bounding box** (9.86 mm2 on the
  WQFN-HR18) rather than the summed metal (3.30 mm2). That extent comes from
  pads alone, not the courtyard, because the courtyard is absent from 2 of the
  6 footprints here and because `analyze_thermal` sees `.kicad_pcb` pads with
  no courtyard at all — one rule, so a board result and a pre-layout estimate
  cannot disagree about the same part. It is read in the part's own frame, turned
  pads as they lie (#383). **The JEDEC cross-check is only a valid
  gate for an exposed-pad part** (issue SR-669): backing the board out of
  published data gives 0.99x / 1.43x agreement on exposed-pad parts but
  0.84x / **4.46x** on packages without one, because there the composed
  theta-JC is not the board path at all — heat leaves through the leads and the
  junction-to-lead resistance is **not published by any vendor**. The result
  now carries `gate_valid` + `gate_valid_reason` so that number cannot be read
  as a verdict; a two-resistor / DELPHI compact model is the real answer and is
  out of scope. See `design/thermal_636_pad_geometry_2026-07-27.md` and
  `design/thermal_669_leadframe_2026-07-29.md`.
- **`check_rf_structure_layout` (issue SR-95) is a check surface with three
  known blind spots.** The structure-relative RF rule checker
  (`analysis/rf_rules.py`) grades existing copper against the field-validated
  rules (impedance feed / plane continuity / λ_g-10 stitching fence) and is
  deliberately NOT enrolled in default DRC/DFM output (separate enrollment
  decision). Blind spots, each inherited from its underlying analyzer: (1) the
  continuity rule is **adjacent-pour coverage only** — a slot *bridge* (F.Cu
  jumper + stitch vias, the fix the return-path study validated) still flags,
  because pour coverage can't see it (pinned by
  `test_continuity_is_pour_coverage_not_bridge_aware`); (2) the fence rule
  samples a **rectangular**
  region perimeter — an L-shaped or annular structure over-demands vias at the
  bbox corners; (3) λ_g uses the **largest stackup εr** (conservative:
  shortest λ, densest required fence) — a microstrip's true εeff would allow
  a slightly sparser fence.
- **Real-board region FDTD (issue SR-91 B1) — three measured mesh/model traps,
  each now guarded in code.** Extracting a *region* of a routed board
  (`openems/region.py` `plan_region_mesh` + `export_to_csxcad(region_mm=…)` +
  pad-anchored ports) hit three failure modes on solar_charger, all
  invisible-by-default: (1) **outline-as-solid pours short routed nets** —
  every solar_charger layer carries a whole-board GND pour, so any routed
  track inside its outline was a dead short in the model (measured as a
  superluminal 10 ps fake S21 "delay"); the exporter carves an
  **anti-track clearance strip** through same-layer foreign pours (the via
  anti-pad convention; containment sampled at segment endpoints + midpoint —
  a segment clipping a pour corner between samples stays uncarved).
  **That is now the OUTLINE path only** (issue SR-712, `pour_geometry="auto"`):
  a board that carries `filled_polygon` geometry exports each pour as its
  fill islands — the filler's own clearance, anti-pads, reliefs and keepout
  voids — and the reconstructions become mesh-line hints instead of
  geometry (fill vertices are deliberately NOT forced mesh lines; ~3 lines
  per vertex per axis on a 44 733-vertex board is measured impossible).
  Two traps remain, both guarded: a **stale** fill (a reroute after the
  last refill — solar_charger's was, from SR-559 until SR-712 transplanted a
  fresh fill) drops the board to the outline path with a warning, detected
  as foreign-net copper inside a fill — tracks, pads **and vias**; and the
  authoring emitters write a **synthetic** `filled_polygon` equal to the
  outline (every `examples/phase_7c_openems` board), which the via check is
  what catches (`via_transition`'s signal via has no anti-pad hole in it).
  `KiCadCli.refill_zones` on KiCad 10 rewrites the file format
  (`20241229` → `20260206`); transplant the `filled_polygon` blocks rather
  than committing the refilled file.
  **A refill can also wait for ever** (#661): on a board whose zones share the
  all-zero UUID (`tstamp 0`, found in KiCad 4 and 5 files), `pcb drc --refill-zones` may never
  return; 16 of 39 such PCBench boards did not in 45 s. Giving each zone its own
  id cures it. The router bench does that when it converts a board; the product
  does not yet.
  (2) **Forced port mesh lines don't survive smoothing on copper-dense
  boards** — `merge_close_lines` + `SmoothMeshLines` averaged the port-centre
  line 0.05 mm away, openEMS dropped the excite box as an *unused primitive*,
  and every S-param came back NaN with a clean exit; `simulate_ports` now
  re-guarantees port lines **after** smoothing (`_ensure_port_mesh_lines`,
  moving a µm-close line instead of adding a sliver cell). (3) **A mesh
  coarser than the trace staircases thin/diagonal copper into islands** —
  λ/50 at 5 GHz = 0.57 mm vs a 0.2 mm trace produced a fake series-capacitor
  S21 through a fully-connected net; `plan_region_mesh(resolve_traces=True)`
  caps resolution at the finest kept trace (the general-board face of the
  thin-trace MUR rule). A fourth trap: **pad-anchored ports need the pad
  copper** — a trace reaching the pad centre through a 45° jog contacts a
  pad-centred port sheet only at a staircased corner (measured: total
  reflection at the driven port); `export_to_csxcad(draw_pads=True)` now
  draws SMD pads as axis-aligned rectangles (opt-in, auto-enabled by
  `simulate_net(anchor="pads")`; non-90° pads skipped with a warning, and
  since #636 so is every other kind of copper left out, see the antenna gate
  below; plated through-hole pads are drawn with their barrels since #659;
  same anti-copper carve as tracks). **Issue SR-288 closed the residue** — the
  solar through-line gate now passes hard (S21 ≈ 0 dB flat, τ +19 % of the
  launch-corrected closed form) after five more measured traps, each with
  a durable guard: (5) **transitive cluster-merge destroys forced
  refinement on dense copper** — ~1900 forced lines per axis collapsed to
  cluster means, the planned launch lattice never reached the solver grid;
  load-bearing lines (port centres, corridor lattice, `mesh_keep`) now ride
  a protected keep channel, and corridor bands are regridded so their own
  union can't chain-merge. (6) **CFL-collapsed dt under-integrates runs
  with plausible S-params** — tol-floor 0.01 mm gaps made the excitation
  eat 54k/60k timesteps; `min_gap_mm` floors in-plane gaps and
  `engine_health` gains an `under_integrated` verdict (healthy=False).
  (7) **`rising` engine energy is a flag, not a conviction** — healthy
  resonant boards read up to +3 dB; healthy=None, the gate rule decides. (The
  MUR crop cavity once cited here, +13 dB with 1 %-accurate poles, was gaining
  energy for as long as it ran: #284. Accurate poles do not prove a run.) (8) **a region crop severs GND
  return stitching** (ONE GND via kept; series-capacitor S21 through a
  connected net) — opt-in `stitch_crop_nets` draws model-only perimeter
  barrels between adjacent-layer same-net pours (SR-269 electric-wall
  convention at the crop boundary; foreign-copper guards are
  point-sampled). ⚠ A crop of a FILLED board solved before #681 is not to be trusted when
  a signal inside a pour crosses the crop line: the model joined the two there. Nor
  a crop of an UNFILLED one when a pour's edge or a via's centre lay on the line, or a track
  reached a pour only near it; nor `stitch_crop_nets` with another net's via on the crop's
  rim: a barrel could ground it. (9) **rect carves under-carve bend wedges and pad rings
  rasterization-shorted the trace to the pour** (PEC-graph-proven, 166
  bridge edges) — carves now extend end-caps past segment endpoints and
  the corridor lattice covers the net's pads. Residual honesty: the carve
  clearance falls back to the project's Default netclass, then 0.5 mm
  (per-net class assignments not threaded — measured moot on the gate
  net); the τ expectation adds each launch pad's Z₀·C/2 shunt-C group
  delay, and the remaining ~+19 % is the un-de-embedded vertical-port
  discontinuity (documented refinement); a reflective cavity-style
  1-port's |S11| still ripples ~±1 dB (gross tripwire at +2 dB). See
  `design/openems_region_extraction_2026-07-15.md` (SR-91's four traps) and
  `design/openems_thin_trace_launch_2026-07-17.md` (SR-288's five + the
  cheap-diagnostic toolkit: setup-only PEC dump, PEC-graph connectivity,
  time-domain port-pulse probe).
- **`rf_net_sparams` (issue SR-95) scope bounds.** The one-call wrapper
  (`openems/sparams.py`) productizes the recipe above; three honest limits:
  (1) `anchor="open_ends"` drops a z0-terminated lumped port on **every**
  degree-1 trace end — on a deliberately-open stub (a notch filter's
  resonator) that loads the resonator and destroys the physics being asked
  about; port only real launches (`anchor="pads"` on real boards, and the
  coupon acceptance test uses the plain microstrip, not the stub notch, for
  exactly this reason). (2) `health.trusted` is **rig** health (engine
  energy + passivity), not accuracy — the un-de-embedded vertical-launch
  delay (~+19 % τ class on solar) is still in trusted numbers; de-embed is
  SR-302. (3) `f_max_hz` is required, not defaulted: the MUR-stable ceiling
  is board-class coupled (plane cavities 4 GHz, thin-trace microstrip
  10 GHz) and a wrong-class default fails *plausibly*, not loudly.
  (4) **More timesteps is NOT monotonically safer on MUR-marginal cropped
  boards** (measured controlled matrix, 2026-07-18): the cropped microstrip
  coupon never reaches end criteria; at 60k timesteps the slow MUR
  instability is +1.5 dB of tail and the answer is correct to 0.4 %, at
  120k (identical mesh) the tail is +55 dB and the whole spectrum is
  garbage **while passivity still squeaks under the +0.5 dB ceiling**
  (max +0.43 dB). `health_verdict` therefore also trips on
  `rising` + tail slope ≥ 18 dB (measured-broken from +21.3 dB; healthy
  resonant boards up to +3 dB);
  a stronger pre/post-solve discriminator is SR-301's lane.
- **`dielectric_model="djordjevic"`: `n_poles` is floored, and convergence in
  it is non-monotonic (SR-1110).** The multi-pole Djordjević–Sarkar fit (SR-593)
  is only flat when the poles are dense enough in log-frequency. Measured max
  `|tan δ − Df| / Df` over the default band (Dk 4.4 / Df 0.02,
  1.581–15.81 GHz, 3-decade guard-widened pole span, 60 log-spaced points):
  n=1 **43 % low**, n=2 **73 % HIGH** (tan δ 0.0346 vs 0.020), n=3 31 %,
  n=4 13 %, n=5 4.5 %, n=6 **2.7 %** (best), n=8 3.2 % (the default),
  n=12 3.6 %, n=20 4.0 %. Two traps: `n_poles=2` is worse than the single
  pole it replaced *and wrong in the opposite direction*, so it does not read
  as old behaviour; and more poles is **not** monotonically safer past the
  n≈6 knee. `djordjevic_sarkar_params` therefore **refuses** any `n_poles`
  that puts the poles more than `MAX_POLE_SPACING_DECADES` (0.75 decades)
  apart, naming `min_poles_for_band`'s minimum — n≥5 for a 1-decade band,
  n≥7 for 2 decades, n≥8 for 3. The escape hatch (`allow_underresolved=True`)
  is python-only and not reachable from the MCP tool surface. ⚠ The floor
  bounds the *discretization* only: the residual plateau it leaves is set by
  `guard_decades` (fixed at 1.0 for every reachable caller) and grows with
  band width — ~2 % for a 0.5-decade band, ~4 % for 1 decade, ~6 % for 2-3
  decades, and up to ~13 % for a 3-decade band at Df 0.05, which no pole
  count fixes.
- **The DEFAULT `dielectric_model="constant_kappa"` is the wrong *shape*, not
  a small error — measured (SR-593).** Holding κ fixed makes α_d
  frequency-independent, while a datasheet-flat laminate's α_d rises linearly
  with f. FDTD coupon A/B on `microstrip_50ohm.kicad_pcb` (Dk 4.4 / Df 0.02,
  fit at 5 GHz, dielectric loss only, α from the de-embedded |S21| deficit):
  α_d comes back **14.4 → 14.7 dB/m from 1 to 10 GHz — flat** — against a
  closed form that runs 3.00 → 30.03. That is **+380 % at 1 GHz and −51 % at
  10 GHz**, exact only at the fit frequency; the single Debye pole reads
  −62 % / −14 %, and the 8-pole Djordjević fit tracks to ≤ 18 % across the
  decade (≤ 11 % from 2 GHz up, the −18 % being 1 GHz sitting below the
  default band's 1.581 GHz low edge). "Pick f0 near the band centre" is not a
  mitigation over anything wider than a few tens of percent. Every lossy
  result now carries `loss_model.tan_delta_profile` — the tan δ the run
  actually presented, its worst-case error, and a caveat that reaches
  `warnings` — and the pure-math profile predicts each measured FDTD error to
  within a few points, so the error can be read off without spending solves.
  ⚠ Two rig traps this measurement cost: the de-embedded span is **(2/3)·L**
  (`add_msl_port_pair` sets each measurement plane `half_len/3` in from its
  end), and a **10 mm line is degenerate** — `eps_th018_L10` de-embeds to
  **+27 dB |S21|**, an active two-port, so any α normalized from it is
  nonsense. Check the lossless arm reads ≈ 0 dB before dividing by a length.
  See `design/openems_593_substrate_loss_2026-08-25.md`.
- **The Debye materials realize ~10 % MORE loss than the permittivity they are
  given, so `djordjevic` gets the SHAPE right and the LEVEL wrong (SR-1183).**
  All three models match the datasheet `(Dk, Df)` exactly at the fit frequency
  — evaluated there they are identical to six digits (ε = 4.400000 − j0.088000)
  — and a linear medium's response at ω depends only on ε(ω), so the solver
  must agree there. It does not. Measured on a straight microstrip (no antenna,
  no resonance), α_d from the de-embedded |S21| deficit at the fit frequency:
  `debye`/`constant_kappa` = **1.1010 / 1.1013 / 1.0971** across tan δ
  0.005 / 0.02 / 0.05, and **1.1006** on a second fixture with a different
  geometry *and* permittivity — for **both** pole counts, which agree with each
  other to 0.5 %. So the split is bulk-κ vs CSXCAD's `CSPropDebyeMaterial`, not
  one fit against the other. `constant_kappa` is the arm with a closed-form
  check and it passes it (within ~1 % at every tan δ, both boards); divide the
  multi-pole column by 1.100 and it tracks the flat closed form to
  +1.0 / −2.4 / −4.0 % at 2 / 5 / 10 GHz.
  ⚠ **It is NOT a converging discretization error**: refining the mesh makes it
  *worse* (9.2 % → 10.4 % → 12.6 % over λ/25 → λ/50 → λ/100, i.e. as Δt halves)
  while `constant_kappa` converges toward the closed form (−2.17 % → −0.49 %).
  A consistent scheme cannot diverge as Δt → 0. Our side is ruled out — the fit
  reproduces `(Dk, Df)` exactly, the convention matches openEMS's own
  `CalcDebyeMaterial.m`, and the property round-trips bit for bit. Lead, not a
  claim: openEMS's Debye branch builds `v_int = (2·Δt − τ)/τ`, which tends to
  **−1** as Δt → 0 where the Lorentz branch beside it uses the trapezoidal
  form.
  ⚠ **Nothing divides the factor out** — it is a property of the rig, not of
  the model. On the SR-744 antenna the excess is **1.309×**, where the coupon
  number predicts 1.063×; ~21 % accounted for, the rest unattributed. Do not
  port 1.100 to another rig.
  ⚠ **openEMS silently SKIPS any Debye pole with `τ < 2·Δt`** — one stderr
  line, then a less lossy material reported as a successful solve. The
  flat-tan δ band guard-widens by a decade each side, so it is always the
  fastest pole at risk and the margins are thin: 5.2× on the coupon (λ/50),
  2.8× on the sub-GHz rig, **1.6× on the 2.45 GHz IFA rig**.
  `debye.max_timestep_for_poles()` computes the floor and `tan_delta_profile`
  reports it as `max_timestep_s` in the caveat that reaches `warnings`;
  `min_poles_for_band` knows nothing about Δt.
  **Which model to use, settled on measurement:** `constant_kappa` on the
  antenna path (the shipped default) — over an antenna's ±45 % window all
  models coincide at f0, so the *level* is what matters and it gets the level
  right to ~1 %. `djordjevic` when the *shape* across a band is the question,
  reading its level as ~10 % pessimistic. SR-593's stated reason for that default
  (narrow band ⇒ the models agree) was measured and withdrawn; this is the
  right reason for the same default. See
  `design/openems_1183_debye_realization_bias_2026-08-26.md`.
- **Antenna far-field (nf2ff): BOTH known-answer controls pass (SR-583 slice A).**
  `openems/farfield.py` wraps `CreateNF2FFBox` + `CalcNF2FF` into directivity /
  realized gain / radiation + mismatch efficiency / front-to-back / pattern
  cuts, with the efficiency chain reported term by term (collapsing it into one
  "gain" hides which term is wrong — a lossy antenna and a mismatched one fail
  differently, both flatteringly).
  ✅ **Dipole control**: a half-wave dipole in free space measures
  **2.06 dBi vs the textbook 2.15** (−0.09 dB), nulls −172 dB along the wire,
  η_rad 0.979, and its E-plane cut matches `cos(π/2·cosθ)/sinθ` to within
  0.06 dB at every sampled angle. `openems_antenna_selftest` runs it (~1 min).
  ✅ **Patch control** (grounded + substrate-loaded, i.e. what a PCB antenna
  actually is): **7.96 dBi**, η_rad **0.955**, F/B **17.9 dB**, broadside peak,
  378 k cells in ~25 s. Converged, not tuned — 0.6 λ air margin gives 7.963 and
  λ/40 gives 7.959. Resonates at 2.352 GHz, so **the cavity-model synthesis
  lands 4 % low once discretised**: slice B must iterate arm length on the
  *measured* resonance, never the closed form.
  ⚠ **Efficiency here is on a LOSSLESS substrate** — the rig sets `epsilon` and
  never a loss tangent, which is exactly why η_rad has a known answer. Real
  laminate loss is SR-593; no η from this function includes it.
  ⚠ **Two bugs closed it, and NEITHER was visible in the pattern** — the SR-91
  lesson at full strength. (1) `SmoothMeshLines` drifts a line it was given at
  `z=1.575` to `1.5750000000000028`, and CSXCAD's inside-test is **exact**, so a
  zero-thickness sheet caught no E-edge and openEMS discarded the whole radiator
  (`Unused primitive ... property: patch!`) — the run then went clean with a
  *plausible 15–17 dB front-to-back while radiating nothing*. Fixed by
  `mesh.snap_lines_to`; 3-D copper (the board exporter extrudes over
  `layer.thickness_mm`) is immune, so this is NOT repo-wide. (2) `CalcNF2FF`'s
  `center=` (phase centre) is in **METRES** while the rest of the package is mm;
  `nf2ff_calc.cpp` picks each recording face's outward normal by
  `lines[ny][0] >= center[ny]`, so a centre outside the domain **inverts all six
  normals and negates `Prad`** — directivity `-inf` with a *correct* pattern
  shape attached. Fixed via `farfield.MM_TO_M`. **The dipole could never catch
  this: it sits at the origin, and 0 is 0 in any unit.**
  ⚠ **Negative `Prad` means inverted normals, not weak radiation.** Check the
  phase-centre units first, and cross-check by integrating the per-angle
  `P_rad` — it is computed independently of the surface integral.
  ⚠ **`engine_health.dropped_primitives`** now reports geometry openEMS
  discarded. Reported, *not* gated (an exported board can drop a primitive
  benignly); the antenna controls gate on it themselves.
  ⚠ **The thirds-rule hypothesis for dropped 2-D metal is REFUTED** — straddling
  every patch edge changed nothing. Don't re-run it. Use
  `fdtd.Run(setup_only=True)` (seconds) to ask whether the engine accepted your
  geometry, never a full solve.
- **PCB inverted-F antenna generator (SR-583 slice B).** `openems/ifa.py` +
  `openems_synthesize_ifa`: bracketed quarter-wave synthesis → FDTD → measured
  resonance → arm correction → repeat, then emit the copper as a `.kicad_pcb`.
  ✅ MEASURED (FR4 4.4 / 0.8 mm, 5 mm height, 40 × 30 mm counterpoise, 310 k
  cells, ~2 min/solve): converges in **2 solves**, arm 18.87 → 22.71 mm,
  `|S11|` at 2.45 GHz **−5.3 → −36.3 dB**, Zin 48.6 − 0.5j Ω, **−10 dB
  bandwidth 294 MHz** (2.321–2.615 GHz, all of 2.4 GHz ISM), directivity
  2.20 dBi, η_rad 0.987, F/B 1.0 dB (omnidirectional — a board-edge IFA, the
  opposite of the patch's 17.9 dB).
  ⚠ **The closed form is deliberately NOT trusted.** `ifa_dimensions_mm`
  returns a **bracket** (ε_eff between 1 and (ε_r+1)/2), not a number, so a
  tuned arm landing outside it *falsifies the model* instead of passing
  quietly. The Hammerstad ε_eff is wrong here by construction — an IFA keepout
  means there is **no reference plane under the radiator**.
  ✅ The quarter-wave law the tuner rides on is checked over a real arm sweep:
  16/20/24/28 mm → 3.304/2.689/2.367/2.119 GHz, `f_res × (L+H)` constant to
  **3.9 %** across a 75 % length change.
  ⚠ **`argmin |S11|` is NOT a resonance detector on an unmatched antenna** —
  it reported 3.395 GHz on a structure actually resonating at 2.560 GHz
  (a 38 % error that did not exist), and the deep dips in that model belonged
  to the counterpoise, not the antenna. But `Im(Z)=0` is wrong the *other* way
  once matched: a working −14.9 dB IFA had no crossing until 3.37 GHz.
  `_port_resonance` uses the dip when it is genuine (≤ −6 dB, interior) and
  falls back to `Im(Z)=0` otherwise, reporting which via `f_res_from`.
  ⚠ **The feed tap is not an impedance-only trim.** MEASURED: sweeping it
  alone moved the band centre **26 %** (2.255 → 2.850 GHz) and the bandwidth
  **2.5×** (125 → 315 MHz). Both knobs move frequency; only the arm has an
  exact law.
  ⚠ Two silent geometry bugs cost this slice its first three solves, both now
  regression-tested: a feed strip run past the port left an **open shunt stub**
  that dragged Zin at resonance to **0.58 Ω** (an antenna resonating exactly
  where designed, looking like a dead short); and one un-rounded shared edge
  put two forced mesh lines **19 nm** apart, whose sliver chain collapsed the
  CFL timestep to 5.6e-17 s — the SR-288 class reached by a missing `round()`.
  ⚠ **The far field is evaluated at f0, not at the measured resonance**, and on
  a detuned antenna those are different operating points — worth **0.83 dB** of
  realized gain on the SR-744 fold (0.828 dBi at f0 vs 1.659 dBi at its 887.55 MHz
  resonance). `farfield_at` on every result now says which frequency the pattern
  came from and how far that is from resonance;
  `simulate_ifa(farfield_at_resonance=True)` adds `metrics_at_resonance`, with
  the port terms re-read there (SR-1183).
  ⚠ Substrate is modelled **lossless by default**, so η_rad is an UPPER BOUND
  that excludes laminate loss. Since SR-593 `simulate_ifa` takes `loss_tangent`
  / `dielectric_model` (pinned at f0), `metrics.lossless_substrate` flags
  which case a far-field number came from, and `simulate_ports` — hence the
  SR-767 antenna gate — forwards the same knobs, so a verdict can be measured
  on a real laminate. The gate's caveat is now derived from the solve rather
  than hedging over both cases.
  ⚠ **Conductors are PEC by default in `simulate_ifa` / `simulate_ports`**
  (the SR-767 gate grades σ = 5.8e7 since SR-1345, below), so an η_rad off a
  bare solve is an upper bound for a second reason. Since SR-1181
  `simulate_ifa` takes
  `copper_conductivity_s_per_m` (+ `copper_thickness_mm`, the skin-effect
  model's parameter — the geometry stays zero-thickness sheets per SR-583), and
  `loss_model.pec_conductor` says which case a number came from. Measured on
  SR-744's 915 MHz fold, four solves, one knob at a time (η_rad points from the
  PEC/lossless corner): **substrate −12.86, conductor −3.85, both −15.96**
  (superposition residue −0.76 — η_rad is a ratio, so attribution by
  subtraction is only good to ~0.8 points). **The laminate dominates the copper
  better than 3:1 here**, which refutes SR-1181's own expectation that the coupon
  ordering (α_c 6.51 vs α_d 2.98 dB/m at 1 GHz) would carry over to a radiator
  — and that ordering was itself an artefact: the coupon's α_c reference was
  3.3× too high (SR-1762); corrected, α_c is 1.98 dB/m, *below* α_d.
  Together they cost 0.58 dB of realized gain (0.828 → 0.245 dBi). Directivity
  is unmoved (1.865 → 1.863) by either term: loss burns power, it does not
  reshape the pattern.
  ⚠ **The σ-copper magnitude is right at the default mesh but NOT
  mesh-converged (SR-1762).** The coupon reference used to be `1.5·Rs/(Z0·w)`,
  3.3× the Wheeler/Hammerstad–Jensen value (1.98 dB/m at 1 GHz, not 6.51) —
  that, not the solver, was the "4× less conductor loss" SR-1762 was filed on.
  Against the corrected reference, `simulate_microstrip`'s conductor-only
  |S21| deficit (ground = PEC boundary, so the strip's 76 % share) reads
  1.13× at the default λ/50 mesh; with the ground drawn as a lossy sheet too it
  reads 0.97–1.01× of strip + ground. But a zero-thickness sheet strip has a
  singular edge current, so refining y across the trace alone drives the loss
  up to 1.7× (1.8× at 10 GHz), z alone lowers it ~10 %, and both together grow
  it ~4 % per halving. Treat an openEMS conductor-loss number as ±20 % at
  cells ≳ the copper thickness, and don't "refine for accuracy" across a
  trace without refining z with it. The export path (SR-1761, lumped ports)
  read 0.61–0.88× of strip + ground on the same coupon — not investigated.
  ⚠ Conductor loss moves the **match** the same way the substrate does (SR-1182):
  R walks toward the port (38.87 → 40.50 Ω), so |S11| at f0 *improves* 0.08 dB
  and BW₁₀ widens — a bias in the pessimistic direction for an under-matched
  antenna, ~8× smaller than the 0.61 dB the substrate was worth. **The SR-767
  gate grades annealed copper (`copper_conductivity_s_per_m=5.8e7`) by
  default since SR-1345** — a constant, because a stackup declares copper
  thickness, not σ; `None` is a deliberate PEC run — and every verdict
  recorded on PEC copper reads **stale** against today's default (the
  SR-1182 machinery, extended to the conductor side; the substrate reason wins
  when both are stale). Not yet re-gated on a board within 0.1 dB of the
  −6 dB bar, which is where the 0.08 dB could flip a verdict.
  See `design/openems_1181_conductor_loss_2026-08-30.md`.
  ⚠ **It is a control, not a board**: a bare rectangular counterpoise with
  nothing else on it. A battery, a shield can or a hand detunes a real one.
  ⚠ **λ/4 air margin is necessary but NOT sufficient** — this corrects SR-583's
  own prescription. The margin must also clear the PML *in cells*: PML_8 is
  8 cells, and at λ/30 the λ/4 margin is only **7.5 cells**, so the copper sits
  inside the absorber. `min_air_margin_mm(f, resolution_mm=…)` returns the
  larger of the two; the terms cross at `lambda_frac = 4·(pml+standoff)` = 40.
  ⚠ `air_margin_mm` has **never** controlled z — `z_air_above_mm` /
  `z_air_below_mm` (SR-668) default to ~5 mm above and ~1 mm below the copper,
  i.e. an absorbing boundary resting on the ground plane.
  `openems_antenna_setup_check` refuses all of these pre-solve (pure math), and
  refuses rather than warns because each failure is silent.
- **Product antenna tools (#612).** Housing, battery, flex, metal frame, two
  radios, matching from a VNA file, coexistence, the BLE front end. What each
  covers and its measured error: `design/antenna_product_tools_2026-12-22.md`.
  ⚠ **No VNA or chamber correlation exists for any of them.** They agree with
  theory and with a second solver, which is consistency, not accuracy.
  ⚠ **Coupling from a switcher or clock into an antenna is an input** to
  `check_rf_coexistence`, not a prediction; without it `coexistence_ok` is
  `null`, which means unknown.
  ⚠ Housings are boxes, slabs and cylinders in lossy materials; shifts between
  cases on one mesh are the result, absolute frequencies are not.
  ⚠ `openems_frame_antenna` is a concept tool: square corners, a solid chassis,
  no hand. Its plastics carry the right loss at one frequency only.
  ⚠ `ble_soc_antenna` part values are marked "verify": the vendor's reference
  schematic was not reachable when they were entered.
- **Antenna keepout rules (SR-583 slice C).** `analysis/antenna_rules.py`, enrolled
  into `check_rf_structure_layout` / `check_rf_structure_layout_tool`. These
  **invert** every other RF rule here: A2 demands a continuous reference plane,
  and an antenna demands its *absence* — copper where a radiator needs air
  deletes the antenna rather than degrading it, because the ground plane is the
  counterpoise and its edge is part of the resonant structure.
  Three rules: `antenna_keepout_declared` (a `copperpour not_allowed` rule area
  covers the radiator on **every** copper layer), `antenna_keepout_matches_
  footprint` (against the outline the footprint ships on `Dwgs.User`), and
  `antenna_keepout_clear` (no foreign copper actually inside it).
  ✅ Validated against the board they were written for: on
  `experiments/asset_tag_ble_2026-07-25` they reproduce **both** deviations that
  were measured by hand before the rules existed — **+x short by 1.45 mm** and
  **5.05 mm of overreach** — plus 93.2 % radiator coverage.
  ⚠ **Opt-in, and they key off `antenna_ref` (a footprint designator), NOT a
  net.** A library antenna's radiator is one `fp_poly` with **no net** (SR-651),
  so net selection cannot see it; they are absent from the default rule set and
  switch on only when an antenna is named.
  ⚠ **MORE clearance is not safer.** Over-clearing past the vendor outline
  moves the counterpoise edge and retunes the antenna just as surely as
  crowding it, so C2 fails in **both** directions (tolerance `overreach_tol_mm`,
  default 0.5 mm). A rule that only checked "covers the recommendation" would
  pass the asset tag's 5.05 mm overreach.
  ⚠ **A pour outline cannot answer this.** An outline spans the antenna whether
  or not a rule area stops its copper, so "is the radiator inside a pour"
  returns yes on a perfectly good board. The rule area is the only record —
  which is exactly how SR-664's false PASS happened.
  ⚠ The antenna's own signal nets are allowed inside the keepout (the feed must
  reach the radiator, and once inside it has no reference plane — by design);
  its **reference** net is not.
  ⚠ Not covered: enclosure/component clearance (needs mechanical data this
  surface does not have) and the substrate a footprint was drawn for — **no
  KiCad footprint records it**, which is why the asset tag's antenna landed on
  a 0.51 mm core it was never designed for and nothing complained.
- **The antenna gate (SR-767) — `openems_antenna_gate`, a verdict that fab
  checks.** Static rules (C1–C3, D1) → the SR-651 one-port recipe → in-band
  |S11| against a DECLARED bar (default −6 dB) and the nearest resonance
  feature against a declared tolerance (±5 %) → PASS / REFUSED, recorded in
  `<board>.antenna_verdict.json` with the board's SHA-256.
  `export_fab_package(antennas=[{ref, f0_hz}])` warns on a missing / stale /
  rules-only verdict and **errors** on a REFUSED one; `build_project` with
  `spec["rf"]["antennas"]` runs the static stage into the result.
  ⚠ **The verdict is the in-band match, not "the resonance"**: the kind of
  feature the fundamental shows as depends on the feed tap (SR-1056 measured a
  dip with no crossing from one tap and a crossing with no dip from another),
  and in a lossless model Prad = Pacc so radiated power cannot pick a mode.
  ⚠ **It grades one laminate, by default the one the board file declares** (#717),
  which is often not the one a fab builds: `stackup=<fab profile>` grades the
  published one, and `corners=True` the ends of its thickness tolerance. No fab
  in the catalog publishes a permittivity tolerance, so without the caller's
  figure the corners vary the thickness alone; copper etch and mask thickness
  are not varied, and the 2-layer JLCPCB core is derived, not published. A
  failing corner is a warning, not a refusal (#893), and so is one that was not run or
  whose run gave no verdict: `passed` is the nominal laminate's, so read
  `corners.passed` before calling a PASS a pass over the tolerance. A spec with
  `board.enforce_antenna_corners` turns both into a refusal (#968). Solved on
  two boards (`design/antenna_gate_corners_717_2026-12-25.md`): the thin corner took
  one from -17.35 to -10.83 dB. Neither solved corner failed, so that path is tested
  on made-up sweeps only, and no permittivity corner has been solved.
  The tolerance grades the nearest candidate of ANY kind (`nearest_feature`);
  the `resonance` reported beside it is the sweep's genuine |S11| dip (−6 dB
  or deeper, 3 dB clear on both sides, #359) when there is one, so a wide
  match can pass with `resonance.detuning_pct` past the tolerance. With no
  genuine dip the two are the same feature, and it may be an anti-crossing;
  a dip cut off by the end of the sweep is not called genuine. ⚠ An unhealthy engine verdict or a
  rig failure (|S11| > 0 dB) is a refusal, never a pass. ⚠ Efficiency is not
  gated. **The recipe now takes tan δ from the board's own stackup (SR-1182)** —
  `parse_stackup` used to read `epsilon_r` and silently drop the
  `(loss_tangent …)` beside it, so a board that said FR4 was verdicted on a
  board-shaped vacuum. `loss_tangent="stackup"` is the default;
  `loss_tangent=0` asks for a deliberate lossless run.
  ⚠ **A lossless verdict is NOT the conservative one.** Loss adds series
  resistance and walks R *toward* the port, so it improves the match of an
  under-matched antenna — the common sub-GHz case. Measured on one board, two
  full gate runs, one knob: in-band |S11| max **−4.86 dB lossless vs −5.47 dB
  on the declared laminate**, so the declared board closes more than half the
  1.14 dB gap to the −6 dB bar. A lossless gate is therefore optimistic about
  efficiency and bandwidth, **pessimistic about the |S11| it grades** on an
  under-matched antenna (a wrong REFUSE) and optimistic on an over-matched one
  (a wrong PASS — and fab *errors* on REFUSED while only warning on stale, so
  wrong-PASS is the direction that ships). The same runs showed the lossless
  arm reading |S11| = **+0.007 dB** (an active one-port, the SR-744 passivity
  tripwire) where the lossy arm sat at −0.231 dB: the real laminate damps the
  marginal-MUR ringing those excursions come from.
  ⚠ **A recipe change used to be invisible to a stored verdict.** Sidecars are
  keyed by board SHA-256 and f0 only, so flipping the laminate left every
  recorded verdict looking current. `check_antenna_verdicts` now compares the
  recorded `loss_model` against the board's declaration and reports **stale**;
  a verdict predating `loss_model` is treated as lossless, which is what it
  was. Stale lands in `warnings` and REFUSED in `errors`, so this prompts a
  re-gate without blocking fab
  (`design/openems_1182_gate_declared_laminate_2026-08-27.md`). The
  model is free space. ⚠ The static rules need a footprint designator; a
  synthesized IFA (`gr_poly` copper, no footprint) reports them `skipped` and
  is graded by the sweep alone. See
  `design/openems_767_antenna_gate_2026-08-22.md`.
  **What the solve leaves out (#636).** The export does not draw pads at angles
  other than 0/90° (a round through-hole pad is drawn at any), all but the last SMD pad
  of a part that uses one pad number twice, Bezier curves, text on a copper layer,
  or any pad, track, pour or via with no net. Each kind is a line in `warnings` and
  is kept in the verdict (`omitted_copper`), and fab repeats it. A pour with no net
  changes nothing else: no clearance is cut for it, no fill or outline of it is judged
  and the substrate is not sized to it (#1106), so on the real board copper next to it
  has a neighbour the solve has not. When the copper is of
  the antenna's own footprint, or lies inside the radiator's box or its keepout, the
  gate refuses with `refused_on: "rig"`: the solve was of another antenna. A text
  counts only by where it lies, and another part's repeated pad never does (a u.FL
  numbers both shield lands 2), nor does a pad of the antenna with no net that no
  track, via or other copper meets (a chip antenna's no-connect land).
  Plated through-hole pads are drawn since #659, land and barrel, so a library antenna
  grounded through one (the TI SWRA117D footprint) is solved with its short; a verdict
  recorded before that names them as left out. Lands have the outline
  they have on each layer (oval, chamfered, trapezoid, custom, pad stack) and are left off
  the layers `remove_unused_layers` takes them from; a via's lands are not (it is drawn
  with one on every layer). A vertical port in a through-hole pad that joins both of its
  layers is refused, by the solve and by `openems_antenna_estimate`: the barrel shorts it.
  On a board where
  `antenna_ref` names no footprint, the antenna's keepouts are the rule areas that
  meet the port or copper joined to it; anything else left out is a warning. ⚠ A
  text's place is estimated from its character size, good to about a character at
  its ends; tables and dimensions on copper are neither drawn nor counted.
  **A PASS is for the whole band (#636).** A sweep that stops short of `band_hz` is
  refused, before the solve when the window (0.55–1.45 × f0 by default) cannot hold
  it. With `also_bands` (#924) one wider window holds every band. On one 2.4 + 5 GHz
  board it put the 5 GHz resonance where a solve of that band alone did (5.408 GHz) and
  read its worst |S11| 0.5 dB higher (-7.19 against -7.74 dB), as the loss model would.
  **A via is drawn 10 % wide of its size (#945)** where one mesh line crosses it, so that
  the lines on its faces count: as a single line it had the inductance of a wire a quarter
  as thick, and a grounded 5 GHz strip read 4 to 8 % low (a single-band inverted-F moved
  0.13 %: `design/dual_band_antenna_924.md`). ⚠ A via whose pad is under 1.25 x
  its barrel, and any through-hole pad's barrel, keeps the single line at this cell; such a
  via is named in the gate's `warnings` and at the fab check (a pad's barrel is not).
  A verdict recorded before stays current there, with a warning that says so.
  The match a board carries is read from each part's Value and its DNP
  attribute, not from the emitter's hidden properties; a part number falls back to them
  with a warning. A Value that cannot be read, or a part whose pads' nets do not put it
  where its tags say, refuses with `refused_on: "rig"`, and the bare sweep stays usable
  for a tune. Where no pad of `antenna_ref` has a signal net the tags alone are graded,
  with a warning. Fab reads a PASS as stale when its band is narrower than the spec's
  `band_hz`, its sweep was clipped, or the board's match is not the one graded. Two-pad
  parts on the feed without `Antenna_Match_Of` and `Antenna_Match_Role` are only named;
  if they are exactly the caller's graded match, the PASS stands.
- **Crosstalk spacing is stackup-driven, not width-driven (Phase 16 C).** The
  "route aggressors ≥ 3·W away" rule of thumb is geometry-dependent — the
  coupled-line coupling coefficient `k = A·e^(−B·s/h)` contains spacing/**height**
  (s/h) and **no width term**, so coupling at s=3·w spans ~0…0.27 across realistic
  (w,h). Use `impedance.crosstalk_min_spacing(h, k_target)` /
  `crosstalk_spacing_for_layer(stackup, layer, k_target)` to size aggressor↔victim
  spacing for a target coupling from the *stackup height*. ⚠ ~~openEMS full-wave
  NEXT/FEXT cross-check (to calibrate A,B) pending~~ → DONE 2026-07-12 (issue
  SR-91, `design/openems_next_fext_calibration_2026-07-11.md`): the shipped
  microstrip A=0.48/B=0.96 (an IPC-2141A **Zdiff** term) over-predicts
  full-wave NEXT by ~72% mean / 153% max; FDTD-fitted crosstalk terms
  A=0.2129/B=0.7237 (14% mean err — ⚠ **in-sample**: measured on the same 7
  points the fit was anchored on. SR-590 re-scored it leave-one-out at **20.3%
  mean / 51.6% max**, which is the honest generalization figure and the default
  enrollment bar) are available via `calibrated=True` on the
  coupling/spacing functions (default OFF — the pessimistic terms are
  *conservative* for spacing rules; flipping the default is a deliberate
  enrollment). Residual caveats: the width-blind `A·e^(−B·s/h)` form itself
  carries ±25–40% at w/h extremes (same s/h gave a 1.6× measured-k spread —
  ⚠ that is the s/h=1 row; the 17-point SR-590 grid measures **1.82× at s/h=0.5**,
  fading to 1.21× at s/h=3, so the width effect is worst exactly where traces
  are tightest). ~~No width term exists~~ → **`coupled_microstrip_coupling_width_aware(h, s, w)`
  (SR-590)**: `A(w/h)=0.2067·(w/h)^-0.4817`, `B(w/h)=0.7141·(w/h)^-0.1666` — BOTH
  coefficients move with width. **4.6% mean / 9.9% max on 3 HELD-OUT geometries**
  vs 16.0%/26.4% for the width-blind calibrated terms, and its out-of-sample
  error is *lower* than its in-sample 7.8%, so it is not overfitted.
  ⚠ ~~**OPT-IN, wired NOWHERE**~~ → **REACHABLE, still not default (SR-702).**
  `crosstalk_min_spacing(h, k, kind=, model=, width_mm=)` /
  `crosstalk_spacing_for_layer(..., model=, width_mm=)` /
  `build_project(crosstalk_rules=True, crosstalk_model=)` (Python API only: the MCP
  tool has `crosstalk_rules` but refuses `crosstalk_model`) now select
  `"ipc"` (default, byte-identical) | `"calibrated"` | `"width_aware"`, and
  `crosstalk_spacing_report` returns the model used, its held-out accuracy, and
  an envelope verdict. The model is stamped into each `.kicad_dru` rule as a
  `#` comment (MEASURED: `kicad-cli pcb drc` still enforces a commented rule),
  so a board records what it was routed against. **IPC stays the default**
  because it over-spaces — wasteful but conservative for a clearance rule,
  where an under-spacing rule would give false assurance. A default flip gates
  on SR-701's gate returning `ready` **and** the full floor set.
  ⚠ **`width_aware` is NOT uniformly less pessimistic** — MEASURED on the
  SR-702 fixture: `A(w/h) = 0.2067·(w/h)^-0.4817` RISES as traces narrow, so at
  w/h ≈ 0.13 (a thin default track over a thick 2-layer core) it predicts MORE
  coupling than IPC and demands a **wider** clearance (2.605 mm vs 2.500 mm).
  That geometry is far outside the measured w/h ∈ [0.5, 2.0], which is exactly
  why the rule carries the extrapolation warning — but it means enrolling this
  model by default would TIGHTEN clearances on thin-track boards, not relax
  them. Any enrollment decision has to start from that, not from the 4.6 %
  headline.
  ⚠ ~~The envelope verdict is computed and then ignored~~ → **the envelope now
  REFUSES (SR-590).** `envelope_check` was called, its `within` verdict appended
  to `warnings` as prose, and the `.kicad_dru` clearance written from the
  extrapolating model regardless — a router constraint sized by a model that
  was never validated at that geometry, which is precisely the silently-wrong
  output class. `_routing_dru_blocks` now branches on it: a **non-`ipc`** model
  out of envelope falls back to `"ipc"` (pessimistic by design, and the only
  model with no envelope to leave), names the geometry + the violated bound +
  the discarded number in the rule rationale, and surfaces the structured
  verdict at `build_project(...)["crosstalk"]["envelope_gate"]` plus
  `result["warnings"]`. `crosstalk_extrapolate=True` restores the pre-SR-590
  extrapolation, still warned. The gate also covers `"calibrated"`, which
  previously had **no** envelope check at all (the width was only resolved for
  `"width_aware"`, and the check needs a w/h). The `"ipc"` default never
  reaches the gate — output is byte-identical, verified in
  `test_default_model_dru_is_byte_identical`. ⚠ ~~Still open on SR-590: FEXT has
  no term in the single-k model at all~~ → **MEASURED, and it CANNOT have one
  (SR-590 item 3).** Grouped by s/h — the form's only input — the microstrip
  grid's FEXT excess still spreads **6.08 dB at s/h=0.5, 5.10 at 1.0, 3.97 at
  2.0, 3.28 at 3.0**, monotonically in w/h, so no choice of A,B represents it:
  a structural limit, not a precision one. Stripline is flat over 15 points
  (0.08-0.35 dB), confirming even/odd velocity mismatch as the mechanism.
  **Consequence for the router: FEXT ≥ NEXT at 7/7 microstrip points by
  10.7-19.9 dB, and the margin GROWS with spacing** (+23.9 dB by s/h=10), so
  widening clearance to hit a NEXT target moves further into the regime the
  model does not carry. See `design/openems_590_fext_boundary_2026-08-31.md`.
  The model-accuracy half (a default flip) stays gated on SR-701 + the full
  floor set.
  ⚠ **`fext_excess_db` is REFUSED below the rig floor (SR-590).** It is a
  difference of two small numbers reduced by `max`, which is the worst reducer
  to aim at noise. MEASURED on the s/b=6.0 stripline control (NEXT −103 dB,
  four decades under the −91 dB stripline floor): the recorded grid holds
  **+23.119 dB** and a re-run of the same geometry gives **+11.524 dB** — an
  11.6 dB swing where every trustworthy quantity reproduces to ≤0.01 dB, with
  3.5 dB of sample-to-sample jitter against a healthy point's 0.015 dB.
  `next_fext_from_result` now returns `fext_excess_db=None` +
  `fext_excess_floor_limited` + a reason rather than a flagged number.
  **The floor is per-RIG**: microstrip −49 dB (radiative box path under an open
  MUR boundary) vs stripline −91 dB (enclosed by two PEC planes) — now
  `MEASURED_NEXT_FLOOR_STRIPLINE_LIN`, previously prose only. ⚠ `next_peak_lin`
  is `round(...,6)`, so under ~−120 dB it is exactly 0.0 — the floor test runs
  on the unrounded magnitude.
  ⚠ `model="width_aware"` **raises without `width_mm`** rather than falling
  back — a width-aware request silently answered with a width-blind number is
  the failure this whole arc exists to stop. `model="calibrated"` on a
  *stripline* layer DOES fall back to IPC (with a warning), because no
  width-blind stripline calibration exists and refusing would leave half a
  mixed stackup unsized.
  ⚠ ~~the enrollment gate cannot grade this form~~ → FIXED (SR-701).
  `crosstalk_calibration_report` / `openems_fit_crosstalk_model` could fit and
  score only the width-BLIND `A·e^(−B·s/h)`, so the gate structurally could not
  certify the candidate anyone would actually enroll, and the coefficients above
  had been fitted off-tree and transcribed — not re-derivable from the repo.
  `xtalk.fit_coupling_width_aware(s/h, w/h, k, kind=)` now reproduces all four
  shipped coefficients **exactly** from the persisted study JSON (two-stage:
  per-w/h `fit_coupling_ab`, then log-log power laws in w/h; stripline takes the
  mean B). The report grows a `width_aware` arm scored on the same points and
  the same leave-one-out folds, with a fourth check —
  `beats_width_blind_out_of_sample` — because two extra parameters only earn
  their place held out. MEASURED on the anchor grids: microstrip LOO **13.4 %**
  vs the width-blind arm's 19.4 %; stripline **5.5 %** vs **44.3 %**.
  ⚠ The shipped microstrip coefficients carry a **~1.5 % scale-control
  ambiguity**: the grid holds two twins at (w/h 1.0, s/h 0.5) two absolute
  scales apart, and the fit used exactly one. `A₀` reads 0.2067 / 0.2073 / 0.2098
  for the three choices; the exponents are untouched (symmetric log-log
  abscissa). Inside the model's 4.6 % held-out error, so it changes nothing
  physically — but the numbers were only reproducible once the choice was
  written down, which it now is.
  ⚠ **The rig has a measured NEXT floor at 0.003549 (−49 dB)**
  (`xtalk.MEASURED_NEXT_FLOOR_LIN`): a far-separation control at s/h=10 reads
  **118× the model's prediction**. The SR-91 study had no floor control, and its
  widest points (s/h=3) sit only 6.5–7.8× above it ⇒ inflated ~1–15%. s/h ≤ 2 is
  ≥10× clear. `run_calibration_point` now returns a `floor` block per point.
  Stripline is unaffected (enclosed by two PEC planes; resolves to −91 dB).
  ⚠ **FEXT dominance GROWS with separation**: `fext_excess_db` runs +10.7 dB at
  s/h=0.5 → +23.9 dB at s/h=10, so a clearance rule that widens spacing to hit a
  NEXT target moves *into* the regime where the unmodelled forward term is 20 dB
  above the near-end one it does model. Independent confirmation of SR-91: an
  s/h-only refit over 16 points across 5 widths gives A=0.2042/B=0.7162 vs the
  shipped 0.2129/0.7237.
  ~~stripline terms are uncalibrated (no study points)~~ → **MEASURED (SR-590
  item 2, 16-point grid)**: the shipped IPC stripline terms **over-predict
  full-wave coupling by 24-351%**, worsening with width (1.24x at w/b=0.25,
  4.5x at w/b=1.0). ⚠ A 4-point single-width diagnostic had suggested a uniform
  ~2x — that was a sampling artifact, exactly what the enrollment gate's
  `width_span` check exists to catch. Fitted replacement
  `impedance.coupled_stripline_coupling_width_aware(b, s, w)` =
  `0.1143·(w/b)^-0.6960·exp(-3.1012·s/b)`, **2.2% mean / 5.9% max on 3 HELD-OUT
  geometries** vs 163.6% for IPC; OPT-IN via `model="width_aware"` in
  `crosstalk_min_spacing` / `build_project(crosstalk_rules=True,
  crosstalk_model=...)` (SR-702; `crosstalk_model` is Python API only) — reachable, still not the default.
  ⚠ **The width-blind form cannot be rescued by refitting it** — MEASURED by the
  SR-701 gate: refit A,B freely on the stripline anchor grid and leave-one-out
  still lands at **44.3 %**, failing the enrollment bar, while the width-aware
  surface on the identical folds reads 5.5 %. So stripline needs the width
  *term*, not new constants — a stronger claim than "the IPC numbers are wrong",
  and one no single-model report could have made. Note the measured decay
  3.10 is within 7% of IPC's 2.9 — essentially all the error is the prefactor.
  ⚠ **B is width-INDEPENDENT for stripline** (1.4% spread) but varies 23% for
  microstrip: a homogeneous TEM medium sets decay by geometry ratio alone, while
  microstrip's quasi-TEM inhomogeneity couples width into the decay. The two
  kinds need different functional forms for a physical reason, not a fitting
  one. Per-point known-answer control: eps_eff = eps_r exactly, 16/16 at
  4.4001-4.4006 (`run_calibration_point()["eps_eff_check"]`). The enclosed
  stripline rig floors at 7e-6 (-103 dB), ~507x deeper than microstrip's -49 dB.
  `CALIBRATED_ENVELOPES` is now keyed by kind (stripline s/b 0.25-2.0,
  w/b 0.25-1.0; the 2.0 ceiling is where the INSTRUMENT stops being trustworthy,
  not the physics).
  ⚠ **eps_r: MEASURED, NOT ENROLLED (SR-590 / SR-648).** Every calibration point ever
  taken here is FR4 4.4 and neither form carries an eps_r term. A 14-point sweep
  over eps_r 2.2-10 measures `k ~ eps_r^-0.25` (microstrip) / `^-0.30`
  (stripline) = **1.4-1.6x**, reproduced on two geometries per kind. ⚠ It was NOT
  fitted: `k_fdtd` is 50-ohm referenced and, for fixed geometry,
  `Z0 ~ 1/sqrt(eps_r)`, so an eps_r sweep is unavoidably a Z0 sweep. **SR-648 RESOLVED
  this**: `openems.run.renormalize_sparams(S, z_old, z_new)` re-references the
  matrix through the impedance matrix (exact vs the one-port closed form; no-op
  at 50->50; round-trips; preserves reciprocity AND passivity). Re-run through
  it, **stripline coupling is FLAT to 6.8% over eps_r 3-10** (1.58x -> 1.07x) —
  i.e. most of the apparent stripline eps_r dependence was the port convention,
  and the homogeneous-medium theory (C0 cancels eps_r exactly) holds. Microstrip
  goes the other way, **strengthening to ~eps_r^-0.53 (2.3x)**, as its
  inhomogeneity predicts. ⚠ **eps_r <~ 3 is an OPEN CORNER**: the eps_r=2.2
  stripline point stays ~29% high even at lambda/70 with the eps_eff control
  passing. ⚠ The naive fix — `CalcPort(ref_impedance=None)` — **breaks
  reciprocity** (5.8-22.9 dB vs the 1 dB bar) and is NOT a renormalisation
  (`Z_ref` is a freq-dependent complex array); a comment at the call site says
  so. ⚠ **Both conventions are legitimate**: the 50-ohm k is what a 50-ohm
  controlled-impedance board sees (so the width/stripline calibrations stand);
  the line-referenced k is the intrinsic coupler property. `run_calibration_point`
  now returns both (`line_referenced`, with its own reciprocity gate).
  ⚠ lambda/100 on that point FAILS the eps_eff control (2.568 vs 2.2) while
  reciprocity reads a healthy 0.007 dB — reciprocity alone is not sufficient.
  FEXT has no counterpart
  in the single-k form (even/odd velocity-mismatch term — research). ⚠ Not
  yet *enforced*: ~~turning the spacing into a router constraint~~ → DONE
  (Phase 16 C slice 2). `build_project(crosstalk_rules=True)` classifies
  aggressors (clock/switch-node) vs victims (reset/feedback/high-Z) and writes
  `<project>.kicad_dru` with a per-pair clearance rule; `kicad-cli pcb drc` loads
  + enforces it (the working condition token is `A.NetName`/`B.NetName`, NOT
  `A.Net` which silently never matches). The Freerouting autorouter now also
  consumes the rules via the DSN: `autorouter.dsn_si.augment_dsn_text` injects a
  Specctra `(class si_<net> …)` + `(class_class … (rule (clearance N)))` per
  crosstalk pair (and `(keepout …)` polygons per switcher area), wired into
  `orchestrator.autoroute(si_crosstalk_rules=, si_keepout_areas=)` (opt-in,
  default None ⇒ DSN byte-identical). The live round-trip is **VERIFIED** against
  freerouting-2.2.4 (`tests/test_dsn_si_roundtrip.py`, `freerouting` marker): an
  injected aggressor↔victim pair opened from 0.38 mm to ≥ the clearance while
  non-injected pairs stayed put. ⚠ **Load-bearing detail the round-trip exposed:**
  the router only honors `class_class` when each `si_` class carries its **own**
  clearance rule **and** the net is **stripped from `kicad_default`** — a bare
  `(class si_X X)` is parsed but the net stays in the default clearance class and
  the matrix entry is never consulted (silently ignored). `augment_dsn_text` now
  does both (per-class `(rule (width)(clearance))` + `use_via`, and removes the
  nets from pre-existing classes). ⚠ classifier is name/tag-based: `VFB`
  and `VCC_SENSE` are read as signals since #1337, but `VSENSE`, `VSNS` and `VISENSE` still
  as power rails, not victims — name such a net otherwise (`OUT_SENSE`, `VOUT_FB`). ⚠ ~~The calibration oracle (`openems/xtalk.py`) is registered in
  no MCP server~~ → **reachable since SR-590**: `openems_emit_coupled_pair`
  (parametric fixture, no solver) → `openems_measure_crosstalk` (4-port FDTD
  NEXT/FEXT peaks vs both shipped term pairs) → `openems_fit_crosstalk_model`
  (re-fit A,B + leave-one-out cross-validation + an enrollment gate). The
  **measured validity envelope is now published** (`xtalk.CALIBRATED_ENVELOPE`:
  s/h ∈ [0.5, 3.0], w/h ∈ [0.5, 2.0], microstrip only — the extremes of the 7
  points the SR-91 study actually solved) and every crosstalk tool result carries
  it plus `caveats`. The three residuals above are still **open** (SR-590 work
  items 2-4): the oracle is wired, no new study points have been taken.
  ⚠ ~~Taking a stripline point is impossible — `simulate_coupled_lines` is
  microstrip-only~~ → **rig built (SR-609)**: `emit_coupled_stripline_pcb` /
  `openems_emit_coupled_stripline` write a buried-strip fixture (In1.Cu between
  F.Cu/In2.Cu pours over an empty B.Cu since issue #85 — the three-copper-layer
  board it wrote before did not load in KiCad, which takes only an even
  copper count), and the solver reads microstrip-vs-stripline off the
  **stackup** — copper above *and* below the signal layer — switching to
  `STRIPLINE_BC` (PEC on both z faces), `AddStripLinePort`, and the stripline
  closed forms. **VALIDATED against the engine**: εeff reads 4.400–4.401 vs an
  exact 4.4 at every geometry (homogeneous medium ⇒ εeff *is* εr, an identity
  rather than a fit), Z0 41–43 Ω, and NEXT decays −20.3 → −91.1 dB over
  s/b 0.25→3 — 70 dB of clean range, so the plane-pair cavity mode is **not**
  contaminating. Usable range ends near s/b 2: at s/b 3 reciprocity degrades to
  1.63 dB, past the 1 dB bar. ⚠ Two PEC z faces still make the model a
  parallel-plate waveguide; keep checking the passivity block on new geometries.
  ⚠ **FEXT must be read as `peaks["fext_excess_db"]`, not raw |S41|**: a
  coupled pair is electrically short at the low end of the band, so
  |S41| = |S21| there *by construction in both kinds* — the naive
  `fext_peak < next_peak` check passed by 0.02 dB on stripline and would pass on
  a broken rig. Measured excess: **microstrip +14.14 dB by 10 GHz** (rising —
  even/odd velocity mismatch) vs **stripline +0.086 dB, flat**. That is SR-590
  work item 3 settled by measurement: FEXT is identically zero in a homogeneous
  medium and, on microstrip, *exceeds* the NEXT the single-k form does carry.
  ⚠ Related trap: `openems.run._dielectric_gap` returns the *thinnest*
  dielectric, which on a symmetric stripline board is **b/2**, not the
  plane-to-plane separation — `_stripline_gap` exists so nothing has to
  remember that.
- **~~No geometric switcher keep-out zones (12d non-goal: "needs component x/y").~~
  DONE (Phase 16 C).** Thread A's placement supplies the x/y, so
  `build_pcb(switcher_keepouts=True)` (with `place_board`) emits a named keep-out
  rule area over the switching loop (centroid + radius), and `build_project`
  writes `.kicad_dru` `insideArea` rules barring each sensitive net. Authored-spec
  switch-node detection is name-based (`SW`/`LX`/… net + inductor; the
  pin-function detector is extractor-only). ⚠ A bare `(keepout (tracks
  not_allowed))` is NOT enforced by `kicad-cli pcb drc` on its own — only the
  named area + the `insideArea` `.kicad_dru` rule bites (so the zone alone is
  Freerouting-advisory; KiCad DRC enforcement comes from the rule).
- **A switcher keep-out bars the switch net's own tracks too; that is accepted (#40).** On the
  bq25622 board SW is joined by copper pour alone, so `confirm_pour` cannot lay its trace: the net
  stays `unconfirmed`, and its record names the area and the pads in `tracks_barred_by`. An area
  that covers only part of a pad, or leaves a layer a via can reach, is not named.
- **Length/skew matching is mm-based; delay-match only same-layer (Phase 16 C).**
  `build_project(length_match=True, bus_groups=…)` writes `.kicad_dru`
  `(constraint skew (max …mm))` rules for diff pairs (auto from `diff_partner`) +
  named buses; `kicad-cli pcb drc` enforces them (`skew_out_of_range`). ⚠ A mm
  skew budget equals a *delay* budget only when the group shares a layer (same
  εeff) — diff pairs are same-layer ✓, but a bus that changes layers needs the
  delay-accurate post-route `impedance.analyze_length_match` (a microstrip vs
  stripline of equal length differ >5 ps/20 mm). KiCad time-unit skew
  (`(max …ns)`) did not fire under `kicad-cli` without stackup delay context, so
  only mm is emitted.
- **A differential pair is held together by rules KiCad applies by net name (#687).**
  On a `controlled_impedance` board each solved pair class writes, beside its
  `zdiff` width rule, a `diff_pair_gap` band (±20 % of the solved gap, a
  **warning**: KiCad also reports the pad stubs of a good route), a
  `diff_pair_uncoupled` limit (5 mm, an **error**) and one `skew` rule per pair
  (2 mm, an **error**); `max_uncoupled_mm` / `max_skew_mm` in the
  `impedance_targets` entry replace the limits. ⚠ KiCad 10 pairs nets that end
  in `+`/`-` or `P`/`N` (digits may follow). **`USB_DP`/`USB_DM`, `CANH`/`CANL`
  and `TX_P_A`/`TX_N_A` are no pair to it**, so on those only the skew rule
  fires; the build warns. `analyze_impedance` measures gap and coupled length
  from the copper whatever the nets are called, and fails a pair that is not
  coupled. Its Zdiff is the coupled part's at the median gap; the fan-outs are
  measured, not modelled. The limits are rules of thumb, not a standard's.
- **An impedance verdict needs a poured plane, and covers every width (#861).**
  `analyze_impedance` and the RF feed rule grade each (layer, width) with a run over
  2 mm; shorter runs (4 mm of them in all) pass as pad escapes. A net with no pour on
  the layer(s) its model takes as the plane reads `within_tolerance: None`. Any other
  net's pour counts as that plane; ground drawn as tracks, pads or graphics does not,
  and an inner trace needs a pour on both sides. A `coplanar_gaps` net needs the
  plane below it too: the model is the grounded line's.
- **`autoroute` does not couple pairs (#687).** Every engine routes the legs as
  ordinary nets; `uncoupled_pairs` + a warning name them. Run `route_diff_pairs`
  first with the class's `gap_mm` / `track_width_mm` (its own defaults read the
  Default class), then `autoroute` with the pair excluded in `route_nets`:
  `engine="krt"` without that ripped up a finished pair.
- **Reference-plane continuity is a post-route check, not a DRC rule (Phase 16 C).**
  KiCad has no native "trace over a continuous plane" constraint, so
  `pdn.analyze_reference_plane_continuity(pcb, signal_nets, reference_nets=("GND",))`
  is a grader: it cuts each signal trace exactly at the edges of the reference
  pours on the physically adjacent layers (#862; it sampled every 0.5 mm before, so
  a 0.3 mm split read as whole) and lists each gap over 0.01 mm: off the pour edge,
  across a split, on a layer with no adjacent plane, and the clearance hole of a
  via. `find_reference_plane_crossings`, the design review's row, reports splits
  between pours and other nets' pours beside foreign tracks, and leaves the
  clearance holes out. ⚠ A row of via holes that merge into one slot is reported
  only where it parts the plane. Run it on the *routed* board (like
  `analyze_length_match`); it doesn't gate the router.
  ~~Coverage is an upper bound (outline, not fill)~~ → **fixed for filled boards
  (issue SR-712, `design/openems_712_filled_polygon_2026-08-01.md`)**: coverage is
  now measured on `filled_polygon` geometry, so thermal reliefs, clearance
  carve-outs and unfilled islands are real holes in the answer. Read
  `geometry_source` — `"fill"` is exact, `"outline"` is the old upper bound and
  is warned about (5 of the 26 zone-bearing boards in-tree carry no fill at all).
  ⚠ This **changes verdicts on real boards**: all 10 high-speed nets on
  solar_charger read 1.0000 on the outline, and 0.0000–0.9412 on the fill —
  `Net-(J4-SWCLK/TCK)` has no reference plane under it whatsoever. A stale fill
  (foreign-net copper inside a `filled_polygon`) is detected and warned, never
  silently trusted. ⚠ The **openEMS exporter still reads outlines** — that half
  of SR-712 needs fill decimation first (solar_charger's B.Cu plane is a
  12 695-vertex fill; the thirds-rule mesher forces ~3 lines per vertex per
  axis). Adjacency assumes the
  layer-table order is the physical stack order (KiCad convention + our emitter).
  The routing fix it points at — keep the trace over the pour + a return-path
  stitch via at layer changes — now ships as `authoring.return_path.
  add_return_path_vias` (the B′.3 return-path flavour, see the via-stitching note
  above). ~~openEMS return-path field validation pending~~ → DONE (issue SR-91,
  `design/openems_return_path_2026-07-13.md`): a finite reference-plane slot the
  trace crosses shows frequency-growing insertion loss (0.0 dB @1 GHz → 14.5 dB
  @10 GHz excess vs a solid control), and a GND stitch bridge across it recovers
  12.1 dB @10 GHz — the rule is field-confirmed. (Magnitudes re-measured
  2026-07-31 under SR-727; the first record's 24 dB was a divergent solve.)
- **Caller declares current.** Auto-estimating from connected components
  needs datasheet-derived per-component draw numbers (Phase 10 / 11).
- **One via resistance constant.** Real via R scales with barrel area —
  for 0.3 mm drill / 0.6 mm pad that's ≈0.5 mΩ which we use as the default,
  but larger power vias (0.6 mm drill / 1.2 mm pad) are closer to 0.2 mΩ.
  Agents can override per-call via the `via_resistance_ohm` parameter.
- **DC only.** No skin effect, no I²R temperature rise, no AC impedance,
  no IPC-2152 current-carrying derating. Appropriate for
  quick-check-before-fab; not a substitute for real thermal analysis on
  high-current boards.
- **Path is single shortest-resistance, not full current-distribution
  network solve.** In a mesh where multiple paths reach the same sink,
  we report the single lowest-R path's V_drop. For a properly-solved
  network (multiple parallel paths sharing current), drop would be lower;
  our report is conservative.

---

## SPICE simulation (Phase 7a)

### What works

- **`kicad-cli sch export netlist --format spice`** emits a clean `.cir` file
  from any KiCad 10 schematic — no PCB needed. Minimal RC-filter netlist
  comes out as 3 device lines + `.title` + `.end` (nothing else).
- **ngspice 46 batch mode** (`ngspice -b sim.cir`) runs a `.control ... .endc`
  block containing `op` / `ac dec N fstart fstop` / `tran step stop` / `dc
  source vstart vstop vstep` directives and writes results via `wrdata`
  (with `wr_vecnames` + `wr_singlescale` options for clean columnar output).
- **Test stimulus injection** — we append `V1 VIN GND DC 0 AC 1` /
  `PULSE(...)` / `SIN(...)` source lines to the netlist at simulate time,
  so the agent can exercise a circuit without having to add voltage sources
  to the schematic symbol by symbol.

### Confirmed ngspice 46 quirks

- **Leading slashes break `vdb(…)` / `vp(…)`.** KiCad's SPICE export prefixes
  hierarchical nets with `/` (e.g. `/VOUT`). ngspice's expression parser
  reads `/VOUT` as *"divide by VOUT"*, which blows up with
  `PPerror: syntax error in line segment`. Fix: strip leading slashes on
  device-line node tokens before handing off — don't touch directive lines
  (`.include /path/to/lib` must stay intact). `_strip_slash_net_prefixes`
  handles this with a line-by-line regex that only rewrites non-directive
  lines.
- **`wrdata` with `wr_vecnames` + `wr_singlescale` emits columnar output**
  with one header row. For `ac` each complex probe expression (`vdb(x)`,
  `vp(x)`) becomes two columns: the real value + a trailing zero imag. For
  real analyses (`tran`, `dc`) each probe contributes one column.
  `_group_columns` peels the sweep column and groups the rest.
- **`print all > file` dumps the `op` result** as `<node> = <value>` lines —
  one per node voltage plus `v1#branch = <current>` lines for each voltage
  source. Easier to parse than the raw format for scalar results.
- **Batch mode can return `rc=0` on a convergence failure.** Stdout still
  contains `Error:` / `No such vector` / `Warning: convergence failed`
  markers. `simulate()` scans for these after the ngspice run and flags
  `ok=False` with the offending lines in `result["errors"]`, even when the
  return code was clean.
- **Node names come back lowercased.** A schematic net named `VOUT` shows
  up as `vout` in ngspice output. Our op-parser just uses whatever the
  output has; callers should query both cases defensively.
- **macOS install pulls X11 deps.** `brew install ngspice` needs libx11,
  libxaw, libxt, libxmu even for headless batch operation (ngspice has no
  `--no-gui` build variant on the default bottle). ~6 MB main binary +
  ~70 MB of X11 shared libs. Doesn't require the XQuartz GUI runtime for
  batch mode though — just the libraries.

### Known limitations

- ~~**Voltage sources only.**~~ **DONE** (`656e263`): `SpiceSource(is_current=True)` emits `I*` with identical stimulus grammar.
- ~~**No `.model` / `.lib` plumbing for Phase 4-emitted schematics.**~~
  **DONE (7a-models).** Two paths: (1) `simulate(..., models=[...],
  directives=[...])` resolves friendly model names (`"opamp"` → KiCad's
  bundled `Simulation_SPICE.sp`; `"diode"`/`"npn"`/`"pnp"`/`"nmos"`/`"pmos"`
  → generic `.model` cards) and splices raw directives for vendor `.lib`s;
  (2) `PartSpec.spice` (passthrough dict → `Sim.*` instance props) lets
  `build_project` emit symbols that `kicad-cli` turns into `X<ref> …
  <model>` device lines + `.include`. Caveats: generic macromodels only
  (not part-accurate), the author supplies the `Sim.Pins` node-order map
  (unvalidated against the subckt), and `PartSpec.spice` does **not**
  round-trip through `extract_spec`.
- ~~**No parameter sweeps.**~~ **DONE**: `sweep_parameter(source, analysis, parameter, …)` loops `simulate()` across a component value (R/L/C netlist rewrite), a subcircuit's model name (#586, below) or an injected source's field (`dc_v` / `ac_mag_v` / `ac_phase_deg`). Returns per-point results in the same shape `simulate()` returns. Equivalent to ngspice's `.step`; Python-layer implementation so per-iteration artifacts stay separately diffable. Tool: `spice_sweep_parameter`.
- **The generic op-amp stand-in (#496).** A part with no vendor model runs as
  KiCad's `kicad_builtin_opamp`: input offset **10 mV**, open-loop gain 20 k,
  GBW 400 kHz, 10 ohm out, output clamped to its supply pins by `N=0.01`
  diodes whose saturation current overflows from about 29 C (at `.temp 70` the
  clamp carried 9.9e236 A and the output read half the supply). Every result
  now lists each top-level generic instance under `model_fidelity.stand_ins`
  with what it assumes, and warns. `models=["opamp_ideal"]` rebinds every
  top-level `kicad_builtin_opamp` / `_dual` / `_quad` to `silkrein_ideal_opamp`
  (same pins, `VOFF=0`, gain 1e6, GBW 10 MHz, a clamp that does not vary with
  `.temp`) so `error_terms`' `vos_v` is the only offset. A `directives`
  `.subckt` that redefines one the deck already defines is renamed and the
  top-level instances are pointed at it (`model_fidelity.overrides`), and so are
  the other subckts pasted into `directives`. An instance *inside* a subckt of
  the deck or a library (the KiCad dual's own `X1`) keeps the library
  definition; when only such instances use the name, the override would change
  nothing and the run fails (#586). A `.model` redefinition cannot be applied that way:
  ngspice ignores it, and the run now fails and names it (#586). So does a
  parameter the stand-in does not have (`SR=`, `GBW=`); it models no slew rate.
  A result with a non-finite value, a node or branch above 1e6 (V / A), or —
  `op` only — a KiCad stand-in clamp current above 10 mA is `ok: False` with
  the values under `nonphysical`. `dc` / `tran` series are held only to the
  1e6 bound, so a KiCad stand-in warmed to 29-31 C can still return a wrong
  sweep: use `opamp_ideal` or a vendor model above room temperature.
- **`model_fidelity` is the caller's word (#1005).** A model passed by `lib_path` is
  `user_supplied` unless its entry has `fidelity: vendor | from_datasheet | generic`,
  and nothing checks that word against the file. A model from a `url` or a supplier's
  link is `vendor` when the host is on a list of part makers' sites (`VENDOR_HOSTS` in
  `spice_models.py`; not their forums) and `unverified` from any other (#1294): a maker that is
  not on the list reads `unverified` until the entry says `vendor`. `overall` is one word only
  when every model has it, else `mixed`. `spice_compare_candidates` takes the same key in
  a candidate's `model` and reports the same words (#1050).
- **Comparing two models (A/B) in SPICE (#586) — what it does not cover.**
  ngspice has one name space per deck. Two vendor libraries that each bring a
  different top-level `.subckt CORE` (or `.model`) cannot be simulated in one
  deck: the run fails and names both definitions. It fails only when the circuit
  reaches the name, judged by the words on the lines on the way, so a node that
  shares the name can cause a refusal that was not needed. Global `.param` /
  `.func` names are shared too, and there the last one wins without a word: that
  is how a corner file overrides a deck, but two libraries that use one name for
  different values also run with one value. Files are not rewritten for you; the
  exception is a library pasted into `directives`, whose subckts keep their own
  `CORE` beside the deck's. Simulate the candidates in separate runs, or sweep
  them, where each point loads only the libraries its netlist uses; a board that
  needs both parts at once needs a library copy with one of the names changed.
  A sweep over an `X` line swaps the name and keeps the nodes, so all candidates
  must share a port order (an R / L / C line that puts a model name before its
  value is refused too). Another port count, or the same port names in another
  order, is a failed point; ports with *different* names (`IN+` against `1`)
  cannot be compared and only warn. So does a sweep in which no point defines
  the model the netlist names: its candidates are compared with each other. A candidate with another pinout goes through
  `models=[{ref, nodes, ...}]`, one run each. Q / M / J / E / G lines cannot be
  swept. A `.lib`'s `.if` branches are not compared with each other. Each call
  without an `out_dir` keeps its files in a new folder
  (`.spice_tmp/<source>-NNN`, likewise `.spice_sweep` and `.spice_tolerance`)
  and nothing deletes them: a 5000-run Monte Carlo leaves 5000 decks per call.
- **Tolerance analysis (`spice_monte_carlo` / `spice_worst_case`, SR-2587,
  #467) — what it does not cover.** (1) *What varies*: top-level R / L / C
  device lines with a plain numeric value, and — since #467, only when
  declared in `error_terms` — op-amp input offset and its drift, input bias
  and offset current, a reference's initial tolerance and tempco, and R / L
  / C tempco (`spice_error_terms.py`). Offset and bias reach the circuit as
  injected sources (`VOS_<ref>` in series with the + input, `IBP_` / `IBN_`
  to ground), never as edits to the vendor model. Every term is a ± range
  (the datasheet max, sign unknown); a drift term's range is
  `coefficient × |T - 25 °C|`, so `temperatures_c` widens the bounds but
  never moves the nominal — a systematic, signed drift is not modelled, and
  the run's `.temp T` also moves whatever the vendor models themselves model
  (a resistor written with `tc1=` would count twice). Still NOT varied:
  ageing / long-term drift, bias-current drift (state `ib_a` at the hottest
  temperature), offset that follows common-mode or supply (CMRR / PSRR),
  noise, semiconductor model parameters, other source values, and a value
  written as a `{param}` expression (reported under `held`; RKM infix `4k7`
  is read since SR-2615). An op-amp instance on a `+` continuation line, or
  of a letter other than X / E / G, is refused. The contributor `budget`
  (worst case only) is first-order: each term's half swing from its
  one-at-a-time probe, root-sum-squared and summed. (2) *Tolerances are
  per-part and independent*: no tracking between parts of one reel, no
  network-resistor ratio matching, no correlation between error terms.
  (3) *Defaults are an assumption*: a part with neither an explicit
  tolerance nor `ratings.tolerance_pct` runs at R 1 % / C 10 % / L 20 % and
  is named in `defaulted`; a `.kicad_sch` carries no tolerance field the
  tools read, so pass the spec's `parts`. (4) *Worst case is corner
  analysis*: only vertices of the tolerance box are simulated, with each
  component's direction taken from a one-at-a-time ±tol probe around nominal
  (`2N+3` runs). A response with an extremum inside the box (a resonance
  peak read at a fixed frequency) or a sensitivity whose sign depends on the
  other components is under-bounded; `non_monotonic` catches the first only
  when it shows at the band's endpoints. `method="exhaustive"` (≤ 10 parts)
  removes the sign assumption, not the vertices-only one. (5) *One scalar
  per call* (`measure`), and `cutoff_hz` / `*_at` are interpolated on the
  swept grid — a coarse `points_per_decade` shows up as measurement error.
  (6) *What stayed fixed is named, and withholds a pass (#700)*:
  `not_varied` lists every simulated device that kept one value, with the
  reason, and `held_in_path` those that can move the measured node. With one
  there, limits that hold give `pass: null` + `pass_varied_only: true`, not
  `pass: true`, and a Monte Carlo is `partial: true`; a failed limit stays
  `pass: false`. That includes the supply: a divider's `V1` counts until it
  has a `reference` error term or is declared exact with
  `tolerances={"V1": 0}`. A source passed in `sources` cannot take an error
  term; write it in the netlist to vary it. The path is topology, not a
  sensitivity: DC-conducting parts from the measured node outward, every pin
  of an IC, stopping at a rail that voltage sources tie to ground (`ac` and
  `tran` also go through C; `ac` does not count sources). So it can name a
  part that only loads the node, and an op-amp's supply. Over temperature the
  combined `pass` is now `false` when any temperature fails, also beside an
  undecided one. (7) Values are read by the schematic convention (`1M` is one megohm,
  SR-2615 — this line used to say milliohm, the ngspice reading); the netlist
  is respelled to match on load and a nominal-vs-rewritten check still
  refuses the run when the two readings differ.
- **Component values: `M` is mega, `m` is milli — the schematic is
  authoritative (SR-2615).** ngspice is case-insensitive and reads a bare `M`
  as milli (`Meg` is its mega), ignores everything after the scale factor
  (`4k7` → 4 k, `4R7` → 4) and reads `F` as femto. Measured on main before
  the fix (ngspice 42, KiCad 10.0.0): a `.cir` or a swept value `1M` was
  simulated as 1 mΩ; a *schematic* resistor `1M` was already right because
  kicad-cli's SPICE export writes `1Meg`, but a schematic capacitor `1F` is
  exported verbatim and was simulated as 1 fF. `component_values.py` is now
  the one reader, and `simulation.materialize_netlist` respells every
  top-level R/L/C (and plain V/I) value before ngspice sees it; results carry
  `values` = `{normalized, respelled, unparsed, mismatched}`. What it does
  NOT do: (a) lines inside `.subckt` and `.control` are left as SPICE — a
  vendor model's `1M` is the vendor's milli; (b) a raw `.cir` that really
  meant milli by a capital `M` is now simulated as mega, with a warning
  naming the line — write `1m`; (c) `Sim.Params` strings and `.param`
  expressions are not parsed; (d) `1MF` / `1MFD`, `4.7u/16V`, `100n 50V`
  are unreadable on purpose and reported under `unparsed`, passed verbatim;
  (e) case is only significant for `m`/`M` and `f`/`F` — `100N`, `10U`,
  `10K`, `1g` read as nano/micro/kilo/giga. Other readers that keep their
  own table and were audited, not replaced: `extraction/circuit_score`
  and `analysis/connector_protection._ohms` (both M mega / m milli),
  `footprints/triage_units.parse_quantity` (correct with a unit; a BARE
  `1M`/`1m` is one metre — it is a datasheet-attribute parser), and
  `sch_gd/layer2_templates/i2c_pullup_pair._norm_value`, which upper-cases
  and so reads `1m` as mega (pairing-equality only; SR-2635).
- **No noise / distortion / PSS analyses.** Scoped to op / ac / tran / dc.
  `.control` block emission would extend cleanly — it's a per-kind branch
  in `_emit_control_block` — but the result parsers would need
  noise-specific column handling.
- **kicad-cli netlist export warning on unannotated schematics.** Shows
  "Warning: schematic has annotation errors, please use the schematic
  editor to fix them" but still emits a valid `.cir`. Non-fatal;
  `build_project`'s output hits this warning but the simulation works.
- **A deck may not run a program or load code — with or without a root
  (SR-2736).** Before SR-2736 the guard below was a no-op without
  `KICAD_MCP_WORKSPACE_ROOT` (the live server's configuration), and
  `directives=[".control", "shell touch x", ".endc"]` ran the program.
  `check_deck` now always refuses, in the deck and in every file it
  `.include`s: `shell`, `edit`, `gnuplot`, `hardcopy`, `aspice`, `rspice`,
  `bug`, `xgraph` (each spawns a program); `cd`, `load`, `snload` (owner
  decision); `alias`; `source` / `mc_source` / `circbyline` (they execute
  text read or built at run time, after the same block may have rewritten
  it, which no scan can vouch for); backquotes and any command word that is
  not a plain name (`$var`, `^a^b`, `!!`, braces — nutmeg substitutes before
  lookup); `set sourcepath`/`inputdir`; and code loading (`.osdi`, control
  `codemodel`/`osdi`, `pre_` forms) from anywhere but KiCad's stock symbol
  dirs and the vendor-model cache — not even the workspace root, which
  clients write.
- **A deck writes only inside its own run directory — with or without a
  root (SR-2744).** Every write target in a control block is resolved the
  way ngspice opens it and must lie in the top deck's directory (the
  per-run scratch dir), or the workspace root when one is set. That
  covers `wrdata`/`write`/`wrs2p`/`snsave` operands, a bare `write`/`wrs2p`
  (default name in the cwd), any `>`/`>>` redirection (glued `all>f` too),
  and `set rawfile`/`*file`/`*path`/`*dir`. Resolution expands `~`, takes
  a relative path against the server's cwd (which ngspice inherits; it is
  not the deck's dir) and follows symlinks. A write into a code root
  (vendor-model cache, KiCad stock dirs) is refused even when the root
  covers it, and a `$var` or glob in a target is refused. Before SR-2744,
  `echo x > ~/.profile` worked on a root-less server. Still unconfined
  without a root: what a deck READS (`.include /etc/hosts` is read). The
  guard does not see writes made by an XSPICE code model, and it does not
  see a `.spiceinit` beside the server.
- **Under `KICAD_MCP_WORKSPACE_ROOT` the deck is scanned, not sandboxed
  (SR-2654).** `spice_deck_guard.check_deck` runs on the finished deck inside
  `SpiceBackend.run` and refuses, by card and `file:line`, any include-class
  card (`.include`/`.inc`/`.lib`/`.libinclude`, XSPICE
  `file=`/`input_file=`/`state_file=`) that resolves outside the read roots —
  the workspace, KiCad's stock symbol dirs, and the vendor-model cache
  (`~/.local/share/kicad_mcp/spice_models`, which is shared by every
  workspace on the box) — and any `.control` command off an allow-list.
  What it does not see: ngspice's own `.spiceinit` (read from the server's
  cwd and `$HOME` before the deck), and anything ngspice resolves through a
  `sourcepath` set there. A deck with continuation (`+`) lines splitting an
  `.include` from its operand is not reassembled by the scan, but ngspice does
  not reassemble it either: ngspice-42 stops on it with `Error: .include
  filename missing` (fatal) and reads no file.
- **`spice_simulate` and `spice_sweep_parameter` return short curves (#596).**
  A result above 90 kB keeps the lowest and highest sample of each of a few
  hundred equal spans, so a spike stays and the shape between two extremes is
  lost: do not integrate, differentiate or Fourier-transform a curve with
  `curves.reduced: true`. Every point is in the file `artifacts.data` names;
  `full_data=True` returns all of them up to 2 MB and shortens above that, with
  a warning. The points of a sweep share the 90 kB; with many points their
  figures alone can pass it. The library function `simulation.simulate`
  returns every point, as before.
  - `ripple_v` and `frequency_hz` read the last half of the run and count the
    crossings of its middle level. A waveform with two humps a period, or one
    that carries a slower wave, gives the rate of the crossings. `ripple_v` is the
    mean over the periods, so one odd period moves it little; `whole_window_v`
    beside it does not average.
  - With `step_at_s`, a level, a settling time and an overshoot are given only when
    what is still to come at the end of the run is small against the band (a tenth of
    it). It is worked out from the last three tenths after the step as if the output
    came to rest like one exponential; a run of about eight time constants passes at a
    band of 1 %, one of four never does. A slow tail that begins after the end of the
    run, or one slower than the run by far and smaller than that, is not seen.
    The means are taken over whole periods of the ripple. With fewer than about four of them
    after the step, a ripple cannot be told from an output that still moves: the figures are
    left out, and the reason says so.
  - `.meas` results are read from ngspice's log by their printed form. Those that gave
    no value are in `measured_failed` and in a warning; ngspice's reason is in the log.
- **A run that ngspice gives up is a failure (#596).** "Timestep too small"
  goes to stderr with exit code 0 and a file that ends early; such a run used
  to come back as a finished one. `spice_monte_carlo`, `spice_worst_case` and
  the sweep go through the same check. A deck that used to "pass" this way
  now returns `ok: false`.

### Comparing candidates (`spice_compare_candidates`, #596)

- **Simulated, not measured.** Nothing here was compared with a bench, with a
  datasheet's scope picture or with a vendor's own model: this repository
  holds none. The tests hold the models to hand calculations: buck and boost
  ripple within 5 %, pulse-skipping frequency within 3 %, efficiency from
  conduction loss within 0.3 points, an LDO load step within 2 % and an op-amp
  overshoot within 3 % of their closed forms.
- **Outside what the part can do.** An LDO whose given dropout, scaled as a resistance to
  the high load, is more than the bench leaves between input and output has the status
  `outside_limits` and is not run. A part whose output misses its level because of a
  number the tool assumed (a dropout, a current limit, a switch resistance, the switching
  frequency, a shortest on- or off-time, a light-load pulse) has the status `not_known`, and
  the reason names the number: it did not fail. Which of several assumed numbers it was is
  not worked out. Where the numbers given are reason enough, with every assumed one at its
  best, it is a failure (`no_regulation`) and the reason has the level they allow. That is
  worked out for the mean currents: a given current limit that only the ripple on top of the
  load would reach, next to an assumed resistance that is too high as well, can still read
  `not_known`. An op-amp that meets a limit only on the way from one level to the other, which
  hangs on an assumed slew rate, bandwidth, phase margin or output resistance, is `not_known`
  too; one that meets it at rest is `outside_limits`. It is `not_known` again where it rests there
  because of a number that the bench assumes (`vref_v` at mid supply, `gain`, `load_ohm`,
  `feedback_ohm`): another value of that one number, a reference between the supply rails, would keep every limit.
  The reason names the number, and its `decides` lists all figures, though the
  figures of other parts in the call do not hang on it. **For a circuit referenced to ground give `vref_v: 0`** (#726). Two
  assumed numbers that would both have to change are not looked for. An output that
  does not come back into `regulation_band_pct` after the load falls, as an LDO's does not
  when nothing discharges the capacitor, has no settling time.
- **A phase that ends too soon.** An output that misses its level and is still on its way
  when the phase ends has the status `too_short`, and the reason names `settle_s` or `high_s`.
  That is read from the last half of the phase. One that comes nearer has to be fast enough to
  arrive, as if it followed one exponential: a rise that stops later, or one hidden in uneven
  pulses, is judged wrongly. One that still falls after the load step counts if it falls ever
  more slowly, as in the trough before the loop has answered; one that slows down on its way to a
  wrong level looks the same, and is `no_regulation` only once `high_s` is long enough for it to
  rest there. Where the time given is less than this tool would take for the part, any movement
  counts: at the high load that is about 2.5 / `loop_zero_hz` or 40 periods for a switcher, 3.8 /
  `loop_zero_hz` for an LDO, and 0.5 ms for a vendor's model. An output that falls and also hangs
  on an assumed number is `not_known`, and the reason names both. A
  start-up gets the soft start or the time that the capacitor takes to charge at the current
  limit, whichever is longer; a limit nobody gave is assumed there too.
- **The converter is one textbook circuit**: fixed-frequency peak-current-mode
  control with a PI loop, an ideal comparator and resistive switches. A part
  with constant on-time control (given by `on_time_s`), voltage mode,
  hysteretic or multiphase control has its frequency at this bench's input and
  output and *not* its transient behaviour. Droop, overshoot and settling
  follow `crossover_hz`, which datasheets seldom state: left out, it is a
  tenth of the switching frequency and the figure is `generic`. It can be
  read back from a datasheet's load-step figure (droop is roughly
  ΔI / (2π · crossover · Cout)).
- **`peak_current_limit_a` is the high-side (peak) limit.** Some parts, boosts
  among them, state a *valley* limit instead; the peak is that plus the
  ripple current, and the tool cannot tell which of the two it was given.
- **Fidelity is about the numbers, not the topology.** `from_datasheet` says
  that no number the figure hangs on was assumed by the tool. That a number
  came from the datasheet, and at which condition, is the caller's word
  (`source`); nothing checks it. What each figure is said to hang on is a table with a
  few conditions, not a sensitivity analysis of your bench. It was set by halving and
  doubling each assumed number on ten benches, and leaves out what moved a figure by less
  than the scatter from the place of the pulses, up to 4 %. Numbers the bench assumed
  (`bench.…`) are named and do not make a figure generic, because they are the
  same for every part.
- **Not modelled:** dead time and body diodes, switching and gate loss unless
  `switching_charge_c` is given (so efficiency reads high), inductor
  saturation and core loss, a capacitor's loss of capacitance at DC bias (give
  `cout_f` as what is left at `vout_v`), input-capacitor and layout
  inductance, the feedback divider's current, temperature and self-heating,
  spread-spectrum, minimum-frequency (audio) modes, 100 % duty operation
  unless `min_off_time_s` is 0,
  undervoltage lockout, hiccup after an overload. An LDO's noise and PSRR are
  not computed. Soft start is a linear ramp of the reference. An on-time is
  never shorter than a fiftieth of the period, or than half of the one that the bench needs
  where that is less, whatever `min_on_time_s` says. In forced PWM without `startup` the run
  starts with the inductor current that the low load takes.
- **Pulse skipping has one form**: each pulse ends at `light_load_peak_a` and
  the switch then waits for the output to fall. Parts that lower the clock
  frequency instead, or send fixed bursts, differ in ripple and in rate. At a
  very low load the pulses are far apart: with fewer than three in the window
  the low-load figures are left out with a reason, and `settle_s`, `high_s`
  and `recover_s` make the run longer.
- **Ripple is the mean of one period, unless the periods differ.** When all of them together
  span more than twice that, as when a part leaves out pulses because of its shortest
  on-time, the span is the figure and is what is ranked; `per_period_v` and a note give the
  mean. Between one and two times the difference is taken for the solver's: its time steps
  miss a switching instant by a few ns. A real unevenness of that size is only in
  `whole_window_v`.
- **The full waveforms stay on disk.** Each part's folder keeps every point (`out.dat`), and
  nothing removes it. A long run at a high switching frequency left 168 MB for one part; the
  tool refuses a run of more than 1.5 million points, not a full disk.
- **An op-amp is two poles, a slew limit and clamps.** Checked against the
  limits given: supply span, input common mode (at the non-inverting input),
  output swing and output current. A limit that was not given is in
  `not_checked` and in a warning, and is not a pass. Input bias current,
  noise, CMRR, PSRR, crossover distortion, input-stage phase reversal and
  output impedance over frequency are not modelled; output swing does not
  depend on the load. `common_mode_from_vcc_v` and `common_mode_from_vee_v` count upwards
  from the rail, so "VCC - 1.5 V" is -1.5. A value more than 0.5 V beyond its rail is
  refused as a sign the wrong way round; leave the limit out for inputs that do go
  further above VCC.
- **A vendor model** must be definitions only: a file with `.include`, `.lib`,
  `.control`, a backquote, a `file=` or a part outside a `.subckt` is refused,
  so an encrypted model or one split over files does not run. A `lib_path` that is not a
  file fails the row, even if a library for that part number was kept from an earlier
  call; `library` in the row has the origin and the SHA-256 of the file that ran. The origin of a
  `url` is without its user name, password, query and fragment, which may be a key; where the
  query says which file it is, only the SHA-256 tells it. The parts around
  it (feedback divider, bootstrap capacitor, compensation) must be given in
  `model.parts`. `EN` is tied to the input by the bench. Its supply ramps from
  zero, and its figures are read after half of `settle_s` (1 ms unless given):
  a longer soft start needs a longer `settle_s`, or the row says `too_short`, or
  `no_regulation` if the output has not begun to rise or stands still. No real vendor model was run in the tests.
- **No load, no efficiency.** With `load_low_a` 0 the low-load efficiency is left out and not
  ranked.
- **Efficiency** takes out the change of the energy in the output capacitor and
  the inductor. Energy held inside a vendor model is not known; a result above
  1 by more than 0.2 % is refused, and one within that reads as 1.
- **Order.** Rows are ranked within one fidelity, figures within 2 % (or within 0.001 % of
  the output voltage, or 1 ns) tie, and
  generic figures are not ranked at all; nor are those of `user_supplied` or `unverified` models, until
  `model.fidelity` says what they are. One bench is one operating point: a
  part that loses here can win at another input, output or load.

---

## IBIS models in the reflection analysis (SR-2593)

### What works

- `analysis/ibis.py` reads header, `[Component]` / `[Package]` / `[Pin]` /
  `[Diff Pin]`, `[Model Selector]`, and per `[Model]`: `Model_type`, `C_comp`,
  `[Model Spec]`, the range / reference keywords, the four I-V tables,
  `[Ramp]`, the V-t tables and the terminator values — all three corners.
  `dump_ibis` writes that subset back; parse → dump → parse is the identity
  on it (tested on the hand-written fixtures and, when supplied, on five
  public vendor / sample files).
- `analyze_reflection_tool(driver_ibis=…, receiver_ibis=…)` takes its source
  impedance, swing, rise time and load capacitance from the models and says
  which keyword and column each came from. Without a model its result is
  byte-for-byte the old one.

### Confirmed facts

- **The output impedance of a buffer is not one number.** It is read at the
  load-line intersection of the pull-up curve with the line's Z0, so it
  changes with `z0_ohm` (the fixture model: 29.6 Ω on a 50 Ω line, higher on
  75 Ω). That is the resistance that launches the right first step, checked
  against the files' own `[Rising Waveform]` tables: 204 model-corners in six
  public files, median error 0.03 % of the rail, worst 1.14 %.
- **`[Ramp]` dV is not always consistent with the same file's tables.** A
  vendor file's min-corner `[Ramp]` states 0.344 V of swing where its own V-t
  table and I-V tables both say 0.421 V. The swing therefore comes from the
  I-V tables; `[Ramp]` supplies the *time* only.
- **`[Ramp]` `dt` is the 20–80 % time**, so the 0→100 % linear ramp the
  circuit uses is `dt / 0.6`. The V-t table's 20–80 % figure is reported next
  to it (ratio 0.95–1.32 across the same six files).
- **Corners are columns, not magnitudes**: `[Temperature Range]` min is
  usually the *hot* corner. `typ` / `min` / `max` read one column of every
  keyword; `fast` / `slow` are composites (max I-V, rail and ramp with the
  *min* `C_comp`, and the reverse).
- **A changed `[Comment Char]` makes `|` ordinary text.** The round trip
  caught the writer emitting `|` comments into a file whose notes used it.

### Known limitations

- **`analyze_reflection_tool` only:** one resistor behind a linear ramp,
  rising edge only; package R/L/C, the driver's `C_comp` and the receiver's
  clamps are parsed and reported but not in its circuit, so its overshoot is
  unclamped. The behavioural path has them: `analyze_ibis_link_tool`
  (`analysis/ibis_link.py`, SR-2634) runs the fixture-validated driver
  through its package, an ideal lossless line and the receiver's package,
  `C_comp` and clamps, either edge; its `NOT_MODELLED` list is what it
  leaves out (line loss, SSO, `[Driver Schedule]` …).
- Channel / eye simulation exists since SR-2633: `analyze_ibis_eye_tool`
  (`analysis/ibis_eye.py`) drives a PRBS pattern down a lossy RLGC line into
  the receiver and folds the eye.
- Refused by name: `[External Model]`, series elements, and as drivers
  open-drain / open-sink / open-source types and stages with no resting
  level inside their own tables (a charge-pump line driver). Flagged, not
  refused: `[Algorithmic Model]`, `[Add Submodel]`, `[Driver Schedule]`.
- A reader, not `ibischk`: it repeats only four of the golden parser's
  structural rules as warnings (`ibis_conformance`: `[IBIS Ver]` not first
  E0050, `[File Name]` ≠ the file E1014, an NA first/last I-V row E1109,
  `[Rgnd]`/`[Rpower]`/`[Rac]`/`[Cac]` on a non-Terminator E0185). Everything
  else ibischk checks — monotonicity, waveform-vs-I-V end points, line
  length, AMI side files, package matrices — is still only ibischk's (SR-2636).
- Vendor files whose own notice forbids redistribution (NXP, TI, ST, Maxim,
  Xilinx, SPISim, ibisami) and the GPL KiCad parser fixtures are not in the
  repo; their tests still need `KICAD_MCP_IBIS_SAMPLES`.

### Cross-check against ibischk (SR-2636)

- `ibischk8` 8.0.0 (and `ibischk7` 7.2.1) was run on the two hand-written
  fixtures and 20 public sample files. `ibischk` prints no structure — no
  model, pin or row counts — so agreement is tested through what it prints:
  the reader's view written back by `dump_ibis` draws **exactly** the same
  ibischk messages (code and text, numbers included) as the original on
  every file with nothing read past; on the rest only messages about the
  keywords the dump does not write differ (`DUMP_GAINS`). Every model and
  pin an ibischk message names exists in the reader's view; the four
  mirrored rules fire exactly when ibischk reports their code; a file
  ibischk fails always draws a warning or a refused / flagged keyword.
  Mutating the reader (drop a row, a pin, a model, the last V-t point;
  `m` read as 1e-2; min/max swapped) fails 8–19 of the 128 checks run
  with the 20 samples supplied.
- Found by it: both hand-written fixtures were invalid. `hw_unsupported.ibs`
  put `[Comment Char]` before `[IBIS Ver]` (ibischk stops at line 1, E0050);
  `hw_cmos33.ibs` ended two pull-up tables with an NA (E1109). `dump_ibis`
  wrote `[Comment Char]` first too, and scaled numbers carried float noise
  (`3.0ns` → `3.0000000000000004e-09`, enough to break the 80-column rule
  in the dump); suffixes are now applied in decimal.
- Opt-in: `IBISCHK_BIN=… pytest tests/test_ibischk_crosscheck_2636.py`
  (`.github/provision_ibischk.py` fetches and verifies the binary). Its
  licence permits redistributing the unmodified binary with its licence
  text and forbids reverse engineering; it is not committed. Since SR-2695
  CI fetches it on the **Linux x86-64 self-hosted runners only** (owner
  decision 2026-11-24 — no Windows or macOS fetch) through
  `.github/actions/provision-ibischk`, in the smoke, PR-test and nightly
  regression lanes, cached in each runner's `~/.local/opt/ibischk` so ibis.org
  sees one request per runner. The script sends a browser User-Agent
  (ibis.org answers non-browser clients with HTTP 406). A transient download
  failure (exit 3) warns and leaves the cross-check **skipped** for that job;
  a digest mismatch or HTTP 4xx fails the lane. On Windows and macOS lanes the
  cross-check still skips.
- Ten public sample files (no copyright claimed in their own headers; taken
  from pybis2spice, MIT) are committed under `tests/data/ibis/public/` with
  `PROVENANCE.txt`, so CI parses and round-trips real-world-style files:
  `[Add Submodel]`, `[External Model]`, series switches, 231-pin components.
- Read-past keywords each have a recorded decision
  (`ibis_conformance.IGNORED_KEYWORD_REASONS`, reported per file as
  `keyword_decisions` by `describe_ibis_model`). `[Receiver Thresholds]` is
  now flagged (its Vth / ac-dc thresholds are not used). The derivation's
  `C_comp` is the sum of `C_comp_*` when a file states the split (the
  behavioural buffer already summed it; the reflection receiver did not).

## Autorouter integration (Phase 6a)

### What works

- **DSN export via bundled pcbnew** (`pcbnew.ExportSpecctraDSN(board, path)`).
  Produces valid Specctra DSN — solar_charger exports as ~226 KB starting
  with `(pcb "...")`. Runs in ~100 ms via subprocess into
  `/Applications/KiCad/KiCad.app/Contents/Frameworks/Python.framework/.../python3`.
- **SES import via bundled pcbnew** (`pcbnew.ImportSpecctraSES(board, path)`
  + `pcbnew.SaveBoard(path, board)`). Signatures confirmed present in 10.0.1.
- **Freerouting JAR** is the pinned release, 2.6.0 since #510 (2.5.0 from
  SR-2117) (`PINNED_FREEROUTING_VERSION`), downloaded with a SHA-256 check by
  `.github/provision_freerouting.py`; `FREEROUTING_JAR` overrides it. The
  jar the KiCad plugin ships (PCM, 2.2.4 as of KiCad 10.0) at
  `~/Documents/KiCad/<ver>/3rdparty/plugins/app_freerouting_kicad-plugin/jar/freerouting-*.jar`
  is only the fallback for a box that has not run the provisioner.
- **Pluggable backend protocol** (`AutorouterBackend`) is DSN-in / SES-out.
  Non-DSN algorithms wrap themselves. Kept the protocol narrow intentionally.

### Confirmed limitations

- **KiCad 10's zone filler waits forever on zones that share an id (#661).** Two
  zones with one UUID that overlap on a layer, on different nets, with equal
  priority, hang `pcb drc --refill-zones` and `export gerbers --check-zones`
  (measured, 10.0.9). KiCad 4 and 5 boards often have `tstamp 0` on every zone.
  Every refill this package runs gives such zones their own ids first
  (`silkrein.core.zone_ids`): on a private copy for a DRC, a plot and KRT's
  oracle; in the file for a refill that saves it, which is reported (`zone_ids`
  and a warning). Which of two such zones gets the shared copper is decided by
  the id, so a board that cares must set priorities. A refill in the KiCad editor
  or a bare `kicad-cli` call still hangs on the original file.
- **KiCad 10's zone filler is not reproducible run to run (SR-2698, SR-873).**
  Refilling the same unmodified `solar_charger.kicad_pcb` lands in one of
  exactly two states: 31 refills, the committed fill in 12. Three F.Cu pours
  flip together — GND `442e1cab`, +VSYS `71d3c98b`, +BATT `b968fb39` — and the
  other 16 zones are byte-identical every time. It is KiCad's: bare
  `kicad-cli pcb drc --refill-zones --save-board` on a plain copy flips too,
  and so do runs with `MaximumThreads=1` in `kicad_advanced`, with ASLR off
  (`setarch -R`), both together, and under `MALLOC_PERTURB_`. The states differ
  in thermal-spoke ends and knock-out arcs at a few pads (+BATT at J3.1: spoke
  ends round vs flat): area within 0.034 mm² per zone and every vertex within
  0.068 mm of the other outline. So **never compare fills by point list or by
  a text diff of a refilled board** — use
  `zone_fill_diff.compare_zone_fills` (`identical` / `jitter` / `changed`,
  0.05 mm² / 1e-4 area and 0.1 mm Hausdorff), which `run_refill_zones` reports
  as `res.zone_fills`. The per-layer area checks in `zone_refill` and
  `copper_balance` already absorb it (F.Cu net +0.024 mm², the SR-873 number).
  The callers that refill and SAVE a board (the router graders, the plane
  tools, the KRT arm's own refill, the cooperative finish) keep the input's
  fill for every `jitter` zone whose surroundings did not change and take
  KiCad's for the rest (`zone_fill_transplant`, SR-2718; reported as
  `zone_fill_transplant` / `fill_transplant`). Tolerance alone does not prove
  clearance, so a zone takes KiCad's fill when any copper item near its fill
  was added, removed or moved, when its definition or the rules differ, or
  when a neighbour next to it took KiCad's fill; and when the after-DRC names
  a restored zone in a clearance-class or new violation, the board is refilled
  again with KiCad's fill everywhere. Measured on solar_charger: a no-op
  refill-and-save changes 0 `filled_polygon` lines (KiCad's own: 619); one
  deleted B.Cu track inside the B.Cu GND pour, 326 (KiCad's: 945) — that pour
  moved by less than the jitter bound and still takes KiCad's fill.
- **KiCad 10's first save of solar_charger is not a round trip (SR-2698).** The
  committed board is format `20241229`. Its THT/NPTH pads on J1, J2 and J7
  carry `(layers "F&B.Cu" …)`, and kicad-cli 10.0.0 writes them back as
  `*.Cu`. A refill of the committed file reproduces the committed fill. Once
  the file has been saved, though, the next refill reads those pads on every
  copper layer and carves the inner pours. It takes 0.24-3.38 mm² off +VDC and
  VBUS on In2.Cu and GND on In1.Cu and In2.Cu, up to 0.98 mm from the old
  outline. That is real copper: `compare_zone_fills` calls it `changed`. After
  that save the file is a fixed point. The macOS CI runner's kicad-cli
  produces the carved fill on the very first refill. So compare a refilled
  testbed against a board that was itself refilled by the same build, not
  against the committed fill.
- **SWIG pcbnew is deprecated.** No removal date announced, but when it goes,
  `packages/silkrein-route/src/silkrein/route/autorouter/_pcbnew_worker.py` is the entire blast radius —
  replace that one file. Two fallbacks to evaluate when the time comes:
  (a) `run_action("...ExportSpecctraDSN...")` via IPC — *unstable API per
  kipy's own docs*, action names not guaranteed; (b) own DSN serializer from
  IPC board state (option C from the design discussion; ~2 weeks of work).
- **Java 25 is required for Freerouting 2.2+** (the pinned 2.6.0 is
  class-file major 69; 2.0/2.1 ran on Java 21) and is not a KiCad dependency.
  `FreeroutingJarBackend.available()` checks the runtime's major version
  against the jar's and refuses an older one with a diagnostic, instead of a
  mid-route crash. On macOS, stock `/usr/bin/java` is a stub that prints
  "Unable to locate a Java Runtime" and exits nonzero. The remediation paths
  it lists: run the plugin once from KiCad's GUI (auto-downloads a JRE to
  `/tmp/freerouting/jre`), install via a package manager, or set
  `FREEROUTING_JAVA`.
- **DSN embeds the source filename** in its header (first line is
  `(pcb "/path/to/file.dsn" ...)`). Freerouting ignores this, but if anyone
  ever does byte-exact diffs of DSN output, this'll be a source of noise.
- **`pcbnew.ExportSpecctraDSN(filename)` (one-arg form) silently returns
  False** and produces a zero-byte file. Only `(board, filename)` works.
- **A DSN keep-out is net-blind — there is no net-scoped keep-out to emit**
  (SR-547, `javap` against the `freerouting-2.2.4.jar` the KiCad plugin ships).
  `Structure.insert_keepout` resolves the scope's optional `(clearance_class …)`
  and then calls `BasicBoard.insert_obstacle(Area, layer, clearance_class,
  FixedState)` — the overload with **no** net array (same for `via_keepout` →
  `insert_via_obstacle` and `place_keepout` → `insert_component_obstacle`).
  `ObstacleArea.is_obstacle(Item)` *does* open with
  `if (p_other.shares_net(this)) return false;`, so the board model can express
  the exception; nothing in the DSN reader ever populates those nets.
  `(plane <net> <shape>)` is the one structure-scope construct carrying a net,
  and `Structure` inserts it with `is_obstacle=false`, so it bars nothing.
  Consequence: a `board.keepouts` region with `allow_nets` cannot be handed to
  the router as an exception — KiCad exports it as `(keepout "" (polygon …))`
  and the invited net is walled out (`RF_ANT` → `needs_placement`) even though a
  hand-drawn track there is DRC-clean. The exception has to be **geometric**:
  `dsn_si.rewrite_board_keepouts` re-emits the region minus a corridor per
  invited net. Enforcement is unchanged — the `.kicad_dru` `insideArea` rule
  still bars every other net from the whole region.
- **A keep-out with `allow_nets` has an open zone on disk** (#897, measured on
  KiCad 10.0.9). KiCad 10.0.4 and later hold a zone's own `not_allowed` flags
  against every net, and no rule lifts them off a track (a `(severity ignore)`
  rule excuses a via only). So a build sets the track / via / pad flags its
  `.kicad_dru` rule covers to `allowed`; the rule alone bars the other nets.
  Three things follow. The board needs its `.kicad_dru` beside it: without it
  nothing bars the other nets. `autoroute`, KRT and the external routers are given
  the zone shut (`core/keepout_zone_flags.py`), so only Freerouting, through its
  corridor, can take the allowed net in, and that corridor is open to any net
  (DRC reports one that uses it). A router started from KiCad itself sees no track
  keep-out. An area named `A` or `B` stays shut: `insideArea('A')` means the item
  under test in KiCad's rule language, so its rule never fires.
- **Freerouting 2.2.4 cannot re-route a board that already carries routing**
  (SR-1724 / SR-307, measured 2026-09-27 on `solar_charger`). While inserting a new
  connection, `BasicBoard.normalize_traces` → `PolylineTrace.combine` →
  `combine_at_start` throws `NullPointerException: "to_trace_entries" is null`.
  The routing thread dies, the process never exits, and the route times out with
  no SES. This is the same `combine` code upstream rewrote for freerouting#759
  (fixed in 2.3.0).
  - **On 2.4.1:** the same call has no exception and returns `ok` in 499 s. The
    time goes to the fanout stage plus 5 passes, so a 300 s budget is still too
    small.
  - **The stripped board is not affected.** Solar with every track and via removed
    does not trigger it on 2.2.4. It is just slow: about 2–2.5 min a pass at
    `-mt 1`, and 89 unrouted after 13 passes.
  - **Practical rule:** the pinned jar is 2.6.0 (#510), past the 2.3.0 fix,
    so this bites only a box that fell back to the PCM 2.2.4. There, to
    autoroute a partially routed board, strip it first (`strip_tracks_and_vias`)
    or run `.github/provision_freerouting.py` (or point `FREEROUTING_JAR` at a
    2.3.0+ jar).
- **`(window <shape>)` inside a keep-out DOES become a hole** (same jar).
  `Shape.read_area_scope` reads `WINDOW` sub-scopes into the same `shape_list`
  (only skipped for `host_cad = allegro`), and
  `Shape.transform_area_to_board` builds `PolylineArea(shape_list[0],
  shape_list[1:])` — border plus holes. A more compact encoding of the same
  corridor intent than the tiled subtraction we emit; not used because plain
  `(keepout … (polygon …))` is the form already round-trip-verified against the
  jar, and a hole coincident with its border is untested there.

### Phase 6b findings

- **Freerouting 2.x defaults to GUI-on, even in CLI mode.** `-de INPUT -do OUTPUT`
  routes and writes the SES correctly, but it *also* opens a "User Settings"
  (telemetry + email) modal and a "General Settings" (layer picker) window
  every run. On macOS they float over the user's KiCad session uninvited.
  Fix: write a per-run `freerouting.json` with `guiSettings.enabled=false`,
  `userProfileSettings.allow_telemetry=false`, `allow_contact=false`, point
  Freerouting at it via `--user_data_path=<tmp_dir>`, and tag the invocation
  with `-host kicad-mcp`. The JSON key names come from the jar's own
  `@SerializedName` Gson annotations — no public schema doc covers this.
- **CLI flags discovered by strings-dumping the jar** (`Freerouting.class`):
  `-de`, `-do`, `-mp` (max passes), `-mt` (threads), `-host`, `-oit`, `-inc`,
  `-dct`, `-help`, plus `--user_data_path=`. No `--help` output in CLI mode
  (it would open the GUI).
- **Multi-threaded optimization is broken per Freerouting's own log.** "Multi-threaded
  route optimization is broken and it is known to generate clearance violations."
  We force `-mt 1`. Callers can override via `options={"threads": N}`.
- **Freerouting's clearance model is copper-only — it cannot see KiCad's
  `hole_clearance` rule (SR-614).** A via padstack whose annular ring is thinner
  than `hole_clearance − clearance` lets FR park its own vias/tracks legally by
  its model but inside KiCad's 0.25 mm hole clearance: tps65263's 0.30/0.15
  wide-vip microvia (75 µm ring, 150 µm class clearance) drew FR GND vias at
  exact class clearance = 0.225 mm hole-to-copper → 4 post-route
  `hole_clearance` errors. The build-time stamp filters can't catch this (the
  offender is created by the router), so `autoroute()` now guards it on the
  routing side: `dsn.guard_dsn_via_hole_clearances` (default
  `hole_clearance_um=250`) inflates thin-annulus via padstack shapes in the DSN
  so FR's copper standoff implies the hole standoff. Standard 0.6/0.3 padstacks
  (150 µm ring) are untouched — non-HDI DSNs stay byte-identical.
- **`TimeoutExpired.stderr`/`.stdout` come back as `bytes` even with `text=True`.**
  Python subprocess quirk. The backend's timeout-handling code was
  concatenating as strings and blowing up with `TypeError`, which masked the
  real timeout reason. Defensive `_dec()` now decodes.
- **SES writeback is slow and single-threaded.** On solar_charger (1000+
  tracks), routing completes in ~30s but SES write can take an additional
  1–3 minutes. Budget timeouts at 600s for solar_charger-scale, shorter
  for small boards. No progress logging during save.
- **Local minima on dense 4-layer boards.** Freerouting on a fully-stripped
  solar_charger resolves only a minority of nets (88 → 83 unrouted over 50
  passes, ~80s). This is an intrinsic limitation of the Lee/RipUp algorithm
  on dense multi-layer routing, not a bug in our wrapper. The Phase 6b
  exit criterion was relaxed from "no new DRC errors" to "monotonic progress"
  to match the spec's own "accept partial solutions" language.

### Still open

- Does Freerouting's own KiCad import remove the need for DSN/SES for the
  Freerouting arm? Still untested: the pinned jar (2.5.0, and 2.6.0 since #510) carries a KiCad
  board-JSON reader (`app/freerouting/io/kicad/`), and nothing here drives it.
  The protocol is no longer DSN-only, though: the external routers
  (SR-3283, `autorouter/external.py`) take and return `.kicad_pcb` directly
  (Trouting, GridLess), and KRT reads the board itself.
- Can `run_action` be coerced into triggering the DSN export without a
  modal dialog? Worth 30 minutes of probing before committing to own-serializer.

## External routers (SR-3283)

`autoroute(engine=…)` and `best` also run three open-source routers through
`autorouter/external.py`: Trouting (`.kicad_pcb` in and out), GridLess
(`.kicad_pcb`) and Topola (Specctra DSN). Any router a user declares in the
JSON file named by `$SILKREIN_ROUTERS` runs the same way. Whatever a router
says about its own result, the verdict is KiCad's DRC in place after a refill.
`DEFAULT_BEST_ARMS` is `freerouting`, `krt`, `krt_then_fr`, `trouting` and the
`trouting_then_krt` hybrid (SR-3389); every other external router or hybrid joins
`best` only through `best_arms`.

The bench records behind each line below:

- [SR-3283, the first bench](design/router_bench/2026-12-06-3283-external-routers.md);
- [SR-3296, Trouting's variance](design/router_bench/2026-12-07-3296-trouting-variance.md);
- [SR-3297, Trouting on solar_charger](design/router_bench/2026-12-07-3297-trouting-solar-charger.md);
- [SR-3298, the GridLess / Topola re-bench](design/router_bench/2026-12-07-3298-gridless-topola-rebench.md);
- [SR-3323, the plane layers](design/router_bench/2026-12-07-3323-trouting-plane-layers.md);
- [SR-3324, Trouting's budget](design/router_bench/2026-12-07-3324-trouting-budget.md);
- [SR-3388, GridLess as an arm and the upstream ask](design/router_bench/2026-12-08-3388-gridless-best-arm.md).

All of them use the same grade: recipe pours, refill, KiCad DRC, pre-route
violations subtracted. `u` = unconnected items, `e` = net-new DRC errors.

### Confirmed limitations

- **Freerouting is told the own clearance of a round unplated hole only** (#491), as a clearance
  class on its keep-out. A slot, and a hole with any pad nearer than it asks (nothing could then
  reach that pad), keep the board's minimum; `hole_clearance_not_told` counts them. Read
  `hole_clearance` in the DRC delta.
- **Trouting reads a slot as a round hole of its longer side on a board whose `.kicad_dru` has
  routing rules** and a plated pad with a thin ring (#491): there it is told the board's hole
  rule as a custom rule, and it then keeps it from every plated pad. A narrow channel beside a
  slot can close. On other boards only the thin pad is told, and only for the route.
- **Trouting writes its board only at the end, and saves nothing when killed
  (SR-3324).** It reads its clock only between negotiation rounds (1-3 min each
  on solar_charger), so it overruns its own `--max-minutes`:
  - by **67 s** at 600 s and 750 s;
  - by **90 s** at 900 s.

  `run_router` SIGKILLs the process group at `timeout_s`. An overrun past that
  loses the arm's whole board: the census row reads `stage: "timed_out"`.
  That happened on solar_charger at 900 s on 12-06, and at 1800 s on SR-3297's
  base run.

  So `RouterSpec.deadline_headroom_s` (180 s for Trouting) always leaves that
  much of the budget unused. At 600 s the board was then written 146 s
  before the kill, against 53 s before the fix.

  A `$SILKREIN_ROUTERS` router that writes only at the end needs its own
  `deadline_headroom_s`. The default is 0, which leaves the plain 80 % rule.
- **Trouting's plane layers are its own guess unless they are named
  (SR-3323, SR-147).**
  - Left to itself, `Board.find_planes` gives each big-pour net the LOWEST
    layer within 10 % of its biggest pour. That layer is B.Cu on 8 of the 11
    bench boards, including solar_charger.
  - So `--plane-cost 1000` priced the bottom routing layer, and 374-413
    signal segments (about 950 mm, 46 nets) went through solar_charger's
    In1/In2.
  - The adapter passes `--plane-layers` with the layers `detect_plane_layers`
    finds (Trouting 0.5.1, upstream TommyHolt/trouting#5). Until SR-147 a
    shim monkeypatched `Board.find_planes` to the same effect. Only the
    layers' price changes: which net taps which pour is still Trouting's
    own reading.
  - Trouting knows a renamed layer by its user name (`(4 "In1.Cu" power
    "GND")` is `GND`), so the adapter passes that name (#611; until then it
    exited 1 and the arm was lost). A user name with a comma or an outer space
    cannot go through the option: that layer is not priced, and
    `stats["prepared"]["plane_layers_not_named"]` lists it.
  - A KiCad no-tracks rule area is no substitute. Trouting folds it into the
    distance field its via check reads on every layer, so a whole-layer one
    would also forbid every through via (read from the code, not run).
- **`allow_plane_layer_routing` cannot steer the external routers.** Only
  Trouting's `--plane-layers` and `best`'s plane veto act on them:
  - **Trouting:** the flag only names no plane layers, so none is priced.
    Planes are priced (`--plane-cost 1000`), never forbidden.
  - **GridLess:** has no layer option at all. It put 0 segments on a plane
    layer on all 11 boards, by its own behaviour.
  - **Topola:** its DSN reader takes no `use_layer`, so the adapter removes
    the SR-1824 per-class restriction and the result says `restricted: false`
    (#616; it said `true` before): 102 signal segments on a
    plane layer on max38641 (both reps) and on lmr33630 (one rep of two),
    and 32 on solar_charger.
  - **A user-declared router:** gets the DSN restriction if it speaks DSN
    (whether it honours it is unknown), and nothing if it speaks `.kicad_pcb`.

  KiCad's DRC does not flag a track that splits a pour, because the pour
  refills around it. The adapter's `plane_layers` report is the only count.
- **A renamed copper layer goes by its user name in the DSN (#616).** pcbnew
  exports `(4 "In1.Cu" power "GND")` as `(layer GND …)`, so code that compares a
  layer with DSN text, or writes one into it, translates it with
  `plane_layers.board_layer_names`. Results speak the canonical names. Two
  layers with the same user name cannot be told apart in a DSN: the limit is not
  complete there, and `plane_layers` says `restricted: false` with the reason.
- **The plane veto, and what it leaves (SR-3323, SR-147).** `selection_key` puts an arm
  with signal tracks on a plane layer into the same veto tier as an arm with
  DRC errors, unless `allow_plane_layer_routing` is set. The census row
  carries `plane_veto`. Vetoed arms still compete on the M5 key when every arm
  is vetoed.
  - On solar_charger that is the shipped case. Trouting with its plane
    layers named is **0u / 0e, 242 vias, with 7 plane segments left**: 10 mm
    on In1, from 3 nets (+3V0, TPS25810_LD_DET_N, TPS61235P_INACT), each
    ≤ 5 mm. 0.5.1's `--plane-layers` routes all 11 bench boards the same as
    the SR-3323 shim did
    (`design/router_bench/2026-12-14-147-trouting-0-5-1.md`).
  - FR (121u / 16e) and KRT (14u / 81e) are vetoed by errors, so `best`
    still hands back Trouting's board, 7 short slots in the GND plane
    included.
  - On the corpus, naming the planes took adp5052's 7 plane segments to 0. No other
    pick moved.
- **Topola's tracks are 0.2 mm, and its runs differ (SR-3298).**
  - It routes every net at the DSN default 0.2 mm, under the 0.3-0.5 mm
    netclass widths. KiCad's DRC does not check a track against its
    netclass width, only against the board minimum (0.127 mm). On
    solar_charger 199 tracks were narrow enough to fail even that.
  - It is not deterministic. At the same commit and on the same input,
    tps61235 went from 33e to 363e, and tps546c23 from 167e to 83e.
  - It adds errors on 7 of 11 boards. It is not a `best` candidate.
- **GridLess shorts nets on dense boards (SR-3283, SR-3298).**
  - It is deterministic (the same copper in both reps) and fast: 0-104 s on
    the corpus, 469 s on solar_charger on a loaded box. It keeps netclass
    widths but necks down to 0.127-0.19 mm.
  - It adds errors on 5 of 10 corpus boards and on solar_charger.
  - It shorts nets on three of them:
    - tps65263: 1 `shorting_items` in 32e;
    - tps546c23: 2 in 29e;
    - solar_charger: 10 in 288e, of which 200 are `hole_clearance`.
- **Decision: GridLess is not a default `best` arm (SR-3388).** Replayed
  offline over the committed rows with the shipped `select_best`, adding it
  changes two corpus picks, and only on tie-breakers:
  - lm2662: FR → GridLess (2.7 mm less track);
  - tps25810: Trouting → GridLess (1 via fewer, 15.7 mm more track).

  On solar_charger it changes nothing while Trouting has a board. Where
  Trouting has none (not installed, or killed), GridLess's 5u / 288e with
  10 shorts beats KRT's 14u / 81e with none.

  That gain is not worth its wall time plus that bad pick. Opt in with
  `best_arms`.
- **Decision: the all-arms-errored order stays `(unconnected, errors, vias,
  track)` (SR-3388).**
  - **Errors first** would hand solar_charger to FR's 121 open connections.
  - **Shorts first** fixes the GridLess case and moves no other pick. But it
    is lexicographic: one short would lose to any number of opens. It rests
    on one case, and only an opt-in arm creates that case: FR, KRT and
    Trouting produced 0 shorts in every bench row.

  Revisit it, as a short-aware weighting rather than a strict order, if an
  arm that shorts ever joins the defaults.

---

### `export_router_brief` (#1054)

What each set was worth on human-routed boards is in `experiments/router_brief_1054/README.md`.

- **A figure that agrees with people's boards is not yet a figure that helps.** The
  congestion map says where people's tracks are; it does not say which boards routers fail on.
- **`called_a_plane_because: zone_coverage` is a guess.** The layer is typed `signal` and a pour
  covers it. On 35 of 109 such layers people also routed signals there. `declared_power` is the
  designer's own word: 12 of 100.
- **Each pad is judged alone** (`escape`), with no other track laid. `surface` means a way out
  exists, not that all pads can take theirs at once. `walled` can also mean that the pads of
  the part stand closer than the net class allows: then the rule is what to look at.
- **`escape` works on a raster of 0.05 mm, a quarter of that where a pad looks closed.** A way
  with less room to spare than that is missed: 12 of the 929 pads called closed that were solved
  again without a raster.
- **`keep` in the problem file is not every rule.** It holds clearance, mask
  opening and hole distance. Hole to hole (`via_hole_to_hole`), custom rules, openings drawn in the
  mask outside the pads (a logo on `F.Mask`) and those of uncovered vias that are on the board already
  are not in it. Mask margin and `solder_mask_to_copper_clearance` are added up; where the second is
  the larger, KiCad's DRC reports less than that. Where a
  pad allows less than a via's hole needs, the net has `via_hole_keep` besides. On 25 boards KiCad
  reported 3 of 2,983 test tracks laid 4 um further off than `keep`, all three laid badly by the test,
  and 2,966 of 2,985 laid 4 um nearer; for the other 19 `keep` asks for more than KiCad does.
- **`escape` and `congestion` judge clearance, not solder mask.** On 44 of the 234 boards some pads
  have a mask opening wider than their clearance, and KiCad reports foreign copper inside it.
  `rules.mask` and each pad's `mask_margin` in the problem file say where.
- **`nets_that_must_cross` leaves nets out on purpose**: one with a pour of its own, and one with a
  pad on the line. It is a floor. `tracks_that_fit` counts tracks of the size most nets have
  (`tracks_counted_at`) and ignores the tracks already spent on getting there.
- **`congestion` does not count drawn copper** (lines and texts on a copper layer); `escape` does.
- **`pads_under_the_pour` means inside its outline.** The fill can still be cut off by tracks,
  clearances or `island` rules: on one pilot board all 86 AGND pads lie under their pour, and KiCad
  leaves 14 of them open before any track is drawn. Where only the edge of a pour lies on a pad
  (0.02 to 0.1 mm), KiCad joins some and not others, and the count can be off by one or two.
- **`part_pairs` in `order` are parts with 6 or more SMD pads that share 3 or more signal nets.** Parts
  with holes are not looked at.
- **An outline that is not one closed shape is a box** (`outline_is_closed: false`). Its lines still bar
  the cuts of `congestion`, but the area inside a cutout counts as free. KiCad's
  own check calls that `invalid_outline`.
- **`pairs` go by net names.** On some boards people drew most of them side by side, on others few.
- **Custom rules (`.kicad_dru`) are quoted in `rules`, not evaluated.** The problem file only says that
  there are some.

### Router dials, `explain_route` and `patch_route` (#143)

`router_backends` lists the dials each router honours; `route_with_intent` takes them
in the intent (`objective`, `dials`) and `dials_used` says what was sent and what the
router reported back.

- **`confirmed: null` means no read-back, not a failure.** GridLess never prints its via
  cost, and Freerouting reports its settings only from 2.6 on and not through its API.
- **The probe is KRT's word.** `explain_route` decides an open net without a pour by
  asking KRT to close it on the finished board. It says what KRT can do there now. It is
  not proof of why another router stopped, and no DRC grades the probe.
- **`full_channel` is shared.** When several nets are open, one probe serves them all: a
  net it opens instead cannot be laid at the door of one of them.
- **New errors are matched one by one** (item pairs), with the input's pours filled. A
  starved thermal that moves from one pad to another is a new error here. The router
  bench counts per kind and sees none, so its numbers can be lower.
- **KiCad's solder-mask bridges are not repeatable where the opening is drawn.** Of the nets
  that meet in one drawn mask opening it reports some, and which ones, and how many, changes
  from run to run on an unchanged board (KiCad 10.0.9). `explain_route` and `patch_route` take
  from KiCad only that the opening has a bridge, and read from the two boards which nets the
  route brought there: tracks and vias within the board's `pad_to_mask_clearance` of it, of a
  net that had no copper there. A net whose pour outline covers the opening on that side counts
  as there before, unless KiCad saw no bridge at it on the input and every net the route
  brought is such a one. Everything else that compares two DRC reports, the router bench too, can see
  a bridge come or go.
- **`pad_spokes` adds a joint, or nothing.** KiCad counts any track of the net that runs from
  the pad into the pour as a spoke, also one that lies on a spoke already there: its error
  would go and the copper would be the same. So a track must cross the gap where nothing of the
  net is, over its full width, and hold the class clearance. It is as wide as the net class, at
  most the pad's narrower side, or else the board's minimum: `joined` gives each width, and a
  narrow one carries less than a spoke. In a crowded spot nothing fits and the pad stays in
  `left`, with KiCad's error. An intent asks for the step on the finished route, and with
  engine `best` it runs only on the board that was picked: an arm whose only errors are
  starved pads can already have lost to one with open nets, so name that engine to have the
  step on it. **A KRT finish gets it unasked (#1138)**, when starved pads are all that would
  refuse it: `cooperative.pad_spokes` (`adoption.pad_spokes` of `cooperative_route`) names the
  pads, and `pad_spokes: false` in the intent does not switch that off. `kept: false` there: the
  tracks were not enough, and the board does not have them.
- **`patch_route` routes the original board again.** Nothing of the round before is
  kept, so a round can be worse; `best` names the board to use.
- **A hard keep-out binds Freerouting, not the KRT finish after it.** `intent_ignored`
  says so whenever that finish ran; look at what it laid there.
- **A net order switches KRT's plan of all nets off.** KRT 0.25.1+ plans all nets together
  before it routes any, and the plan weighs no net order: with it on, a reversed order
  laid the same copper (#980). So a run with a `net_order`, or class priorities, runs
  without the plan (`KICAD_PLAN_TOGETHER=0`) and gets less out of KRT than one without.
  How much was not measured. A soft-cost region or a corridor does not switch it off:
  the plan prices them (#1023).
- **A round compares only while the original board and its rules stand still.** An edit ends
  the loop (`input_changed`). A project KiCad merely saved is not an edit.

### Hybrid router pipelines (SR-3389)

Six two-stage engines (`autorouter/hybrid.py`): `trouting_then_krt`,
`trouting_then_fr`, `fr_then_trouting`, `krt_then_trouting`,
`gridless_then_fr` and `gridless_then_trouting`. In each, router A routes,
the copper A added on nets with net-new DRC errors is ripped up, and router B
finishes around A's copper, locked. Measured on the 11-board bench in
`design/router_bench/2026-12-08-3389-hybrid-pipelines.md`.

- **Only `trouting_then_krt` is a default `best` arm.** On tps65263 it gave
  0 open / 0 errors in 3 of 3 runs, where every single arm leaves 1-4 open.
  Inside `best` it finishes the `trouting` arm's board, so it must come after
  `trouting` in `best_arms`. Listed first, or on its own, it runs Trouting
  again with 70 % of `timeout_s`.
- **The second router rarely has anything to do.** Stage B ran on 27 of
  66 (pipeline, board) runs. On the others stage A finished the board, and the
  pipeline is stage A's board at stage A's price.
- **`fr_then_trouting` is not repeatable on a board where FR runs out of
  budget.** On solar_charger it gave the only fully clean board (no plane cut)
  once, then 1u/1e and 1u/5e with 16-21 plane segments. Its FR stage gets
  only 50 % of `timeout_s` and stops at a load-dependent point.
- **Trouting keeps locked copper** (all 19 runs), but it can still lay a via
  within `hole_to_hole` of a locked foreign via. That happened on four
  `gridless_then_trouting` boards and 25 times on solar_charger's
  `krt_then_trouting`.
- **`gridless_then_*` win only where GridLess alone is already clean.**
  Ripping GridLess's error nets leaves copper that FR or Trouting cannot
  finish cleanly.
- **The rip-up is by net.** One graze on a GND via takes off every GND track
  stage A laid. The input board's own copper is never removed.

---

## Phase 1 PCB mutation primitives

### Confirmed kipy surface

- **Footprint setters.** `.layer = BoardLayer.BL_B_Cu` commits cleanly through `board.update_items() + push_commit()`; no `refill_zones()` needed for layer changes on pad-only footprints (the passive caps we tested). **Do not use kipy 0.9.3's `FootprintInstance.orientation = …` setter (#421):** it rotates the children on the client and rebuilds `definition.items` from fields, pads, texts, zones and shapes only, so the 3D model, text boxes and every other child are dropped from the update. `rotate_footprint` goes through `footprint_items.set_orientation_keeping_items` instead (see below).
- **Track construction.** `Track()` default-constructs; assign `.start`, `.end` (both `Vector2`), `.layer` (BoardLayer int), `.width` (nanometers), `.net` (a `Net` obtained via `board.get_nets()`), then pass to `board.create_items(...)`. Returns the wrapper list with server-assigned KIIDs.
- **Via construction.** Set `.position`, `.net` and `.type` (`VT_THROUGH` / `VT_BLIND_BURIED`) first — the `type` setter writes the drill span — then write the whole `padstack` proto. Don't `CopyFrom` another via's padstack: it carries that via's size, fill/cap, tenting and layer set (#247, #279). kipy 0.9.3's `Via()` builds a normal padstack (F.Cu template, F.Cu→B.Cu drill) with zero size, `PSS_UNKNOWN` shape and no `layers`.
- **Net lookup.** `board.get_nets()` returns a `Sequence[Net]`; no name-indexed lookup, we iterate.
- **Netclass defaults.** `board.get_netclass_for_nets(net)` returns `{net_name: NetClass(...)}` with `track_width`, `via_diameter`, `via_drill` as nanometer ints. Good source for reasonable defaults.
- **ID round-trip.** `Track().id.value` and `Via().id.value` are the UUID strings we expose across the API surface. `board.remove_items(item)` takes the wrapper object directly; `remove_items_by_id` takes the KIID proto. Either works.

### Known Phase 1 limitations

- **`add_via` builds its padstack from its arguments (#247, #279) — checked with real kipy protobuf objects, not yet against a live KiCad.** Nothing is copied from a via on the board (`padstack_source` is always `"fresh"`). Size: explicit `diameter_mm`/`drill_mm`, else the netclass via size, else 0.45/0.30 mm (`size_source`, `size_sources`). `tented` / `filled` / `capped` are `true`, `false` or unset = KiCad's `*_FROM_DESIGN_RULES` (board setup); plugging, covering and paste are always left to the board setup, zone connection to the zone, and unused annular rings are kept. The padstack layers are the enabled copper layers of the span; a span that names a layer the board does not have, a non-copper layer, or one layer twice is refused. `created[0]` reads back size, type, padstack layers and flags from the created via (from the board by id when unbatched, `size_read_from: "board"`; from the `create_items` reply when batched), and any difference from an explicit request is a warning. A microvia (`VT_MICRO`) cannot be requested. `test_solar_charger.py::test_ipc_add_via_on_a_board_with_no_vias` is the live check; it skips unless a via-less board is open.
- **Track widths say where they came from (#279).** `add_track` and `reroute_net` return `width_source` (`explicit` | `netclass` | `default`); the 0.2 mm fallback also warns. `width_nm` is read from the `create_items` reply, `requested_width_nm` is what was sent.
- **`reroute_net("straight_line")` is a demonstration placeholder.** It chains pads in whatever order `get_items_by_net` returns them, ignoring obstacles and layer topology. Intended as "let the agent see what DRC says" not as a routing algorithm. Real routing still goes through Freerouting (Phase 6a).
- **`rotate_footprint` is relative** (matches the `rotate by 90°, then rotate back` verb). For absolute-set semantics the caller reads `list_footprints` first and computes the delta. `move_footprint`, by contrast, takes absolute coordinates. The asymmetry is intentional but worth remembering.
- **Rotation is done on the client, so it rounds (#421).** KiCad's IPC takes a footprint's children in board coordinates, so `rotate_footprint` turns each pad, field, text, text box, zone and shape about the footprint origin itself (`silkrein.core.footprint_items.set_orientation_keeping_items` — kipy 0.9.3's rotation for the kinds it knows, kicad-python main's for text boxes) and keeps every other child, the 3D model included (its offset is footprint-relative). Each turn rounds to whole nanometres: a +90°/−90° round trip on solar_charger left graphics off by up to 2 nm and reordered the outline's lines (measured with kipy's setter; the helper uses the same arithmetic). A child of a kind it cannot rotate (dimension, barcode, table, reference image, group) keeps its board position and is named in `unrotated_items` + `warnings`. After every rotation and layer change the part is read back and its items counted by kind (`footprint_items`); a kind that lost an item or a missing model filename makes the result `ok: False` — the commit has already been pushed then, so undo it in KiCad. The helper can go when a kicad-python newer than 0.9.3 is pinned (its main keeps every child). `test_solar_charger.py::test_ipc_rotate_and_flip_keep_the_3d_model` is the live check.
- **Flipping a part over IPC needs KiCad 10.0.6 or newer (#424).** Setting a footprint's layer field and pushing it with `update_items` does not flip it: measured on KiCad 10.0.0 with solar_charger's C19, the footprint read `B.Cu` while its pads stayed on F.Cu/F.Mask/F.Paste, its art on F.SilkS/F.CrtYd/F.Fab and its pads unmirrored — and the old `flip_footprint` said `ok: true`. `flip_footprint` and a side-changing `set_footprint_layer` now call KiCad's own flip (`Board.flip_items`, left-right like the F key; it joins an open commit, so it works in a batch) and refuse with `refused: "flip_unsupported"`, `committed: False` before any commit where the KiCad is older than 10.0.6, its version cannot be read, or it answers that it has no `FlipItems` handler. There is no fallback: on KiCad 10.0.0–10.0.5 a part can only be flipped in the PCB Editor. After a flip the part is read back (`side_check`, `silkrein.core.footprint_items`): the footprint layer, each SMD pad's copper / mask / paste and every one-sided silk / courtyard / fab / field layer must be on the new side and each pad mirrored about the footprint position (`x' = 2·cx − x`); anything left behind makes the result `ok: False` after the commit was pushed. `set_footprint_layer` to the side the part is on is a no-op (`changed: False`), to any layer but F.Cu / B.Cu a refusal. A part left half-flipped by the old code (layer B.Cu, pads on the front) is not repaired by either call; flip it in the PCB Editor. The left-right mirror rule is what the KiCad 10.0 handler's `FOOTPRINT::Flip(position, BFD_LEFT_RIGHT)` should give; it has not yet been checked against a live 10.0.6+ editor (`test_ipc_flip_puts_pads_and_graphics_on_the_back` is that check).
- **One DRC run per mutation.** Every mutation spawns `kicad-cli pcb drc` before and after. At ~1s/run, a ten-cap placement sweep burns ~20s of DRC time unbatched. Phase 2 collapsed it: `ipc_begin_batch` + `batched=True` on each mutation defers DRC to one before/after pair at `ipc_end_batch`.
- **`drc_delta` is graded after an in-memory zone refill (#248); the open board itself is not refilled.** Both DRC snapshots run with `--refill-zones` when the board text has a `filled_polygon` (`drc_delta.refilled`, `zones_refilled` on each report; `board_summary`'s DRC counts follow, with `drc_summary.refilled`). It costs about 1 s more per snapshot on solar_charger (42 fills). The refill is on the temp copy: the PCB Editor keeps showing the stale pour until the user presses B, and a board whose zones were never filled is graded unfilled. Violations are matched by type, severity and item uuids: one that only changed position or measured value is under `moved` with both readings — read `changed`, a `description` change can be a *smaller* clearance — and an open that kicad-cli redraws between other endpoints of the same net is `moved` too (`changed: ["endpoints"]`). Verified with kicad-cli on board copies; the same tests against a live PCB editor skip unless one is open.
- **No coordinate snapping.** User-provided mm coordinates go through `Vector2.from_xy_mm` which is a float→nm cast. Sub-nm rounding is handled by protobuf. No grid snap to the project's design grid — if the agent places a track at (1.23456, 2.34567) mm, that's what ends up in the file.

---

## Phase 3 query surface

### Confirmed kipy quirks

- **`Box2.merge` mutates in place and returns `None`.** Idiomatic Python says "returned value is the merged box"; kipy's API does the opposite. Code that writes `merged = bbs[0].merge(bbs[1])` silently loses the result. We accumulate by calling `merged.merge(b)` in a loop and keep `merged` as the running state. Worth upstreaming a fix — not doing so now because it's a live-board hot path and behavior may be intentional.
- **`Pad` has no parent-footprint pointer.** `board.get_items_by_net(net)` returns Pad wrappers with id + number + position + net, but no way to walk back to the owning footprint. We build an index: `{pad.id.value: (fp_reference, pad.number)}` by iterating `fp.definition.pads` across all footprints. O(total-pads) build cost, ~420 pads for solar_charger. Would be worth caching per-tool-call if query volume grows.
- **`Zone.layers` is a plural list, not a singular `.layer`.** Unlike `Track` / `Via` which have single `.layer` ints. Cost us one bug during smoke-testing.
- **`board.get_dimensions()` returns Dimension *annotations* (drawing objects), not board outline dimensions.** For the actual outline bbox, filter `board.get_shapes()` by `BL_Edge_Cuts` and merge their individual bboxes.
- **Stackup proto's `enabled` flag is unreliable.** Every entry reports `enabled=False` on solar_charger despite having an active 4-layer stack. We cross-reference `board.get_enabled_layers()` — that set is authoritative. The stackup's `type` (1=copper, 2=dielectric, 3=silkscreen, 4=mask, 5=paste) and `thickness` / `material_name` fields are all reliable.
- **`BoardLayer.Name(3)` returns `"BL_F_Cu"`** (enum member name) while `board.get_layer_name(3)` returns `"F.Cu"` (human-readable). Both are in the codebase — summaries lean on `get_layer_name` for output, but internal comparisons still use the enum ints.

### Known Phase 3 limitations

- **No spatial indexing.** `find_footprints(in_rect_mm=...)` and `describe_region` loop over all footprints and all tracks. Fine for solar_charger's 115 footprints + 1181 tracks (~30ms). Boards with thousands of parts would need an R-tree or grid index.
- **`describe_region` tests copper, not clearance.** Tracks, arcs and vias are tested at their full width and zones by outline and fill (#249), but footprints still by bounding box, and pads are not listed on their own. An empty result means no copper in the rect, not that a part there would clear its neighbours.
- **The board queries answer the same from a file and from KiCad, with these differences (#873).** Compared in KiCad 10.0.9 on solar_charger, KiCad's demo boards and two boards made of odd cases. With `pcb_path`: a dielectric in the stackup has its name, its material and the thickness of all its sublayers (KiCad's API calls it `undefined` and gives the first sublayer only); a board saved without a stackup has an empty one and a `stackup_note` (the API makes up a default one); `describe_net` lists a net's unfilled zones too (the API leaves them out); a footprint with nothing but texts has a 0.5 mm box, since text sizes need KiCad's fonts; a pad with a chamfered corner is boxed with the corner. A curve (Bezier) in the outline counts with its bulge (KiCad's Python client takes its two ends). An item the file gives no id (a teardrop zone) has `id: null`, and of pads that share one id KiCad renames all but one on opening. A board saved by a KiCad older than 6.0 is refused.
- **`describe_net`'s `metrics.track_length_mm` is copper, not a signal path (#873).** It adds up every track of the net, stubs and parallel branches included, and no via height. What a length match needs is the length tools' routed path.
- **`describe_net`'s `copper_pieces` counts by the zone fills as stored, and gives no number where it is not certain (#989).** `count` is KiCad's `unconnected_items` for the net plus one, compared per net in KiCad 10.0.9 on solar_charger, five more committed boards and KiCad's demo boards, as they are and with tracks and vias removed. It is null, with `not_decided`, for a net with an unfilled zone, a stale fill that shows (another net's copper in it, or copper outside the zone's outline), copper of another net on it, two items within 0.005 mm of touching, or a track on a land that `remove_unused_layers` may have taken off. A zone that is filled on no layer because others of higher priority cover it reads as unfilled. A fill that is stale in a way the file does not show (a track taken away since, a wider clearance) is counted as it is: fill the zones first. The live board is read from the text KiCad gives of it, by the same function; that path has been tested with a stand-in for KiCad only.
- **`diff_boards` does not compare everything, and says so (#250).** Footprints, pad nets, tracks, arcs, vias, zones (settings, outline, fill), the outline and other `gr_*` drawings are compared. `not_compared` lists what is not: footprint silkscreen / courtyard / fab drawings and 3D models, pad mask / paste / thermal overrides, pad shapes of a part that changed side, via padstacks and tenting, locks. A differing top-level item outside the sections is only named in `other_changed` (`setup` covers the stackup); a KiCad re-save writes its defaults out, so it names `setup` with nothing edited.
- **`diff_boards` pairs footprints by uuid, then by reference.** A footprint deleted and re-added under another reference has a new uuid, so it is `removed` + `added`, not `renamed`.
- **`diff_gerbers_vs_pcb` reads Excellon drill files only (#282).** Holes are paired with drill hits by position, size, plating and layer pair; gerber-format (X2) drill files are not read, so such a bundle fails as having no drill file. With gerbonara installed, an Excellon file with trailing zeros suppressed is refused by gerbonara (decimal, the KiCad default, is fine).
- **What the layers draw is compared with a second kicad-cli plot (#858).** The panel's own gerbers, extra layers (`F.Fab`), the job file and the PDFs are not compared; `not_compared` says so. A silkscreen that prints a date or uses an outline font is `not_compared` when it differs, because another day or computer draws it differently. A package plotted by another KiCad version is compared by drawn area, which needs gerbonara. The plot uses the project beside the board: with zones refilled at plot time, changed rules read as changed copper.
- **`autoroute` does not route a placement with a pad short, a clearance violation between pads of two nets, a drilled pad in another part's courtyard or a pad off the board (#380).** `placement_preflight="auto"` is the default: such a board comes back `ok: false`, `error: "illegal_placement"`, `stage: "placement_preflight"` with the findings, before any router is built (~0.2 s). Limits: (1) **a courtyard overlap or a part in a keep-out is reported and routed** — reference boards tuck courtyards on purpose; `"refuse"` stops on those too; (2) **the check is geometric only** — KiCad's DRC is not run, so a rule only the DRC knows is not seen here; (3) **only the `autoroute` tool has it** — the library `autoroute()` and the other routing tools (`cooperative_route`, `route_with_intent`, …) do not check; (4) **a board routed with a stack or a short on purpose needs `placement_preflight="warn"`** (or `"off"`); (5) an unreadable board is `checked: false` and is never refused here.
- **A placement plan is `build_pcb`'s plan, and its verdict is the placer's (#370).** `plan_placement` alone does not see what `build_project` adds on top — layout-recipe anchors, recipe keep-outs, placer overrides — and on a recipe build every part of its plan is elsewhere than the board (7 of 7 on `max38641`); pass `build_project_options` (`plan_project_placement`, #381) and the plan is the board. A board built from a plan with `placement_plan=` has the planned poses and copper, but the reference-silk de-overlap pass runs only with the placer, so a `Reference` text can sit at its default offset (3 texts on that recipe board, none on the four guard boards). Its `collisions` are the pairs KiCad DRC would report (26 of 26 against `check_placement` on 48 agent boards), but `check_placement` on the emitted board is still the legality authority: the plan knows catalog and library footprints the way the placer does, not the board file's drawn graphics. Only a DECLARED `decouples` cap past 3 mm warns; an undeclared bypass cap is measured to the nearest IC pin on its rail and listed in `measured`, because at 3 mm that measure flagged every board of the corpus. `edge_connector` and `keep_together` check declared intent only and no corpus spec declares either. `autoroute`'s preflight is geometric (no KiCad DRC) and by default only reports: hand-laid reference boards overlap courtyards on purpose.

### `schematic_to_spec` — an existing schematic as a spec (#157)

- **`nets_from="kicad"` (default) is KiCad's netlist, so it needs kicad-cli** and carries nothing the netlist does not: no coordinates, no `net_style` / `direction`, no intent properties, no notes or graphics. Measured on 11 hierarchical KiCad demos (2 to 73 sheet instances, up to 3 levels, 3,738 parts): parts and net partition equal KiCad's on 11/11 (`experiments/hier_corpus_157/results.md`).
- **`nets_from="drawing"` (`extract_spec` / `extract_multi_sheet_spec`) is NOT exact on human-drawn projects**: 1 of 16 demos (11 hierarchical, 5 flat; KiCad 10.0.9's) matched KiCad's netlist, and 1,692 of their 3,534 nets. It was 0 of 16 and 1,053 nets until #571 read `(mirror …)` and joined a label anywhere along a wire. It reads no buses or bus entries; it joins two wires at their END points only, so a junction in the middle of a wire is not seen (KiCad splits the wire there when it saves); it walks the root's own sheets and no deeper; it joins sheets by net name, not through sheet pins; a sheet file drawn several times yields one set of references; a multi-unit part is one entry per placed unit with no `unit`. It round-trips sheets this project emitted, which is what it was written for. The tool returns `netlist_check` and a warning either way — read it.
- **Which caller reads which (#174).** `schematic_to_spec` reads KiCad's netlist unless asked otherwise. The self-review (`silkrein.authoring.review`) reads the drawing, compares it with KiCad's netlist and, where the nets differ or a part is missing, scores KiCad's parts and nets with the drawing's intent fields put back on them (by reference; by same pins, else a name only one net has and a pin in common, for a net). `meta.nets_from`, `meta.netlist_checked` and `meta.netlist_note` say which circuit was scored; without kicad-cli it is the drawing, `netlist_checked: false`. Not carried over: a net claim (`driver`, `consumers`, `purpose`, `length_class`) that matches no single KiCad net, which the note names; and the part fields of a nested sheet and of all but one instance of a repeated sheet, which the drawing read does not see (the note counts those parts). `sch_gd/scorecard.py` and `scripts/corpus_discriminator.py` use only `parts` and stay on the drawing. The extractor's gaps above are unchanged.
- **A legacy KiCad 5 `.sch` is refused**, not converted: kicad-cli 10 exports a netlist with zero components for one (SR-2296). Save it in KiCad 6+ first.
- **`sheet` is one flat name.** A nested instance `/a/b/` becomes `a__b`: `build_project` writes one sheet file per name and does not nest, so a rebuilt project is one level deep whatever the original was. A sheet file drawn N times becomes N sheets. A sheet may not have the name of the project, letter case apart: the root page is that file, so the build is refused before it writes one (#1335). When a hierarchy replaces the flat sheet of an earlier build in the same directory, every sheet is laid out anew; `warnings` names the parts somebody had moved by hand there (#1335).
- **Parts on the root sheet come back as `sheet: null`, and rebuild on a generated sub-sheet, not on the root page (#767).** `build_project` draws no parts beside the sheet boxes (`build_multi_sheet_project` refuses root-level parts), so a spec that names sheets on some parts and none on others is a hierarchy whose unnamed parts stand on one sheet `root` (`root_sheet`, `root_sheet_2`, … when a sheet or the project has that name); `warnings` names it, and a name of your own on those parts replaces it. How few parts name a sheet does not matter. Before #767 was decided such a spec was ONE flat sheet: a rebuild in the same directory draws the parts anew on their sheets, hand-moved positions on the old flat sheet included. Still flat, with `sheets flattened` in `warnings`: a mixed spec that also puts the units of one part on two named sheets. `check_spec` (`sheets.mixed_sheet_assignment`) and `schematic_to_spec` say it too. The `experiments/hier_corpus_157` specs have this shape.
- **Net names are KiCad's with the leading `/` dropped** (`/CH1/IN` → `CH1/IN`) unless that collides. A one-pin `unconnected-(…)` or `Net-(…)` net is dropped; a one-pin NAMED net is kept (an interface pin).
- **`_lib_symbols` comes from the sheets' embedded libraries by text scan**, which reads the tab-indented format KiCad 8+ writes. A sheet saved by KiCad 6/7 is first rewritten by `kicad-cli sch upgrade`, on a copy; without kicad-cli it yields none and its symbols are listed in `_meta.missing_symbols`. A symbol saved under a `lib_name` gets the id `<lib>:<lib_name>`; an id two sheets embed differently is listed in `_meta.symbol_conflicts` and the first copy is kept (3 on vme-wren).
- **The spec is not a build.** Footprints are named, not carried: `build_project(schematic=False)` accepted 1 of the 11 corpus specs, the rest stopped at `FootprintResolutionError` on a footprint library that is not installed (project-local, or renamed since). A mounting hole or a fiducial, whose pads have no number, is a part like any other since #1181: no net can be on it, and without a `symbol` one from KiCad's `MountingHole` or `Fiducial` library is drawn as `Mechanical:MountingHole`, `Mechanical:MountingHole_Pad` or `Mechanical:Fiducial` (#1302); one from another library still falls to the resistor, so name the symbol there. `keepout_diameter_mm` on such a hole is the screw head's room, as in `board.mounting_holes`: a rule area in the part's own footprint that bars parts, tracks, vias and pours on every layer. KiCad then gives one `lib_footprint_mismatch` warning for the hole, which is true: "Update footprints from library" would take the area away. A hole whose pad is in a net cannot have a keep-out wider than that pad, for nothing could reach the pad. No full schematic build of a corpus spec has been run.
- **Inline results stop at 256 kB**; a larger spec needs `out_path` (jetson-agx-thor-baseboard is 1.6 MB with its symbols).

### `diff_schematics` (SR-2581)

- **Nets come from kicad-cli, parts and positions from the files.** `nets` is the two `kicad-cli sch export netlist` runs compared pin by pin; with no kicad-cli (or `nets=False`) it is `checked: false` and `electrical_change` is `None` unless a part change already decides it. Two exports cost ~2.5 s on solar_charger.
- **Nets are related through the pins both netlists mention.** A net whose every pin sat on a removed part is `removed`, not renamed. Removing a part also shows its nets under `changed` (pins lost), and KiCad may re-derive an auto name (`Net-(U3-TS_BIAS)` → `unconnected-(U3-TS_BIAS-Pad5)`): that is a `renamed` entry with `auto: true`, and it counts as an electrical change because the board's pad would carry the old name.
- **Match is by reference + unit across the whole hierarchy.** A reference that changed on the same symbol uuid (same sheet) is `reannotated`; a part re-drawn from scratch under a new reference is `removed` + `added`. Power symbols (`#PWR…`) are not parts: they are compared as labels (`kind: "power"`), since their references are annotation noise.
- **Labels have no identity but their text and place.** A leftover pair at one point is `renamed`; a leftover pair with one text is `moved`, nearest first. Two same-text labels swapped on a sheet cancel out. An added or removed label is listed under `labels` and is not by itself an electrical change — `nets` says whether it connected anything.
- **Wires, junctions, no-connects, text and graphics are counted, not located** (`position_only.wiring[sheet][tag] = {added, removed}`). A no-connect flag changes ERC and not the netlist, so adding one reads as a drawing change here; run ERC for that.
- **A moved field is only reported on a symbol that did not itself move** — field positions are absolute in the file, so a moved symbol moves all of them.
- **Sheets are matched by name path.** A renamed sheet is `removed` + `added` (and every part on it changes `sheet`). The same holds for hierarchical net names, which carry the sheet name.
- **`lib_symbols_changed` compares the embedded symbol definitions verbatim** (uuids dropped); a library refresh that only reorders graphics trips it.

---

## Phase 2 batch transactions

### Confirmed kipy commit semantics

- **One commit per client at a time.** `board.begin_commit()` errors with `"client <id> already has a commit in progress"` if called while another commit is live. Must call `push_commit` or `drop_commit` to release the slot. This is why the batch's `board` is stashed in `_BatchState` and reused across mutations — spawning a fresh `_connect_board()` on each batched mutation would fail because each new `kipy.KiCad()` is a new client (new slot), and the mutation would stage into that new slot, not the batch's.
- **One commit can absorb many staging calls.** `board.update_items()`, `create_items()`, `remove_items()` can each be invoked multiple times before push. Mixed types in one commit work too (move + add track + add via within the same `begin_commit … push_commit` is supported).
- **Reads are safe during an open commit.** `get_footprints`, `get_tracks`, `get_nets`, `get_items_by_net`, etc. all work mid-commit and see pre-commit state (pending mutations aren't visible yet via reads). This is why query tools (Phase 3) work mid-batch without special handling.
- **`drop_commit` fully releases the slot.** Confirmed: drop → begin_commit sequence works cleanly.

### Phase 2 limitations

- **Process-global batch state.** `_active_batch` lives at module scope in `ipc.py`. Multiple concurrent agents sharing the same Python process would trample each other. For MCP (single process per agent session) this is correct. If we ever multiplex agents in one process, move state into a per-session context object.
- **`add_track` / `add_via` / `reroute_net` needed a refactor to support batching.** Originally they re-fetched `board.get_tracks()` after push to build per-item summaries. In batched mode the push hasn't happened yet, so the re-fetch would miss the staged items. Now they build summaries inline from `create_items()` return values — works for both modes, slightly cheaper (no full-board walk), and the wrapper IDs are already stable at that point.
- **No DRC streaming / intermediate snapshots.** The aggregate DRC delta only has "before batch" and "after batch" — individual operation contributions aren't separable. For a failing batch, the agent has to bisect by rolling back and trying subsets. Acceptable for now; a future improvement could snapshot the board string after each staged op and do `get_as_string` diffs post hoc, but that wastes memory for long batches.
- **Batch never auto-commits on error.** If a batched mutation fails (e.g. `batched=True` with a bogus reference), the batch stays open and no changes are staged. The agent must still call `end_batch` or `rollback_batch` explicitly. A future tool could offer `end_batch_or_rollback(on_error="rollback")` as a convenience, but silent auto-rollback seems risky — the agent might not realize part of the work was dropped.

---

## Phase 4a circuit authoring

### Why netlist-import was abandoned

Our original Phase 4a plan was "emit a KiCad netlist, then let kicad-cli / kipy / pcbnew import it into a fresh PCB." Research (prior-art survey before building, saved as commit-time reference) showed this path **doesn't exist in KiCad 10**:

- `kicad-cli pcb import` converts *foreign* board formats (Altium / Eagle / PADS / CADSTAR / Fabmaster / pcad / SolidWorks / gEDA). It does NOT accept a KiCad `.net` file. Open feature request [GitLab #16931](https://gitlab.com/kicad/code/kicad/-/work_items/16931).
- kipy (the IPC API) has no `Board.load_netlist()` or equivalent. The `BOARD_NETLIST_UPDATER` path is GUI-internal.
- SKiDL's `generate_pcb()` relies on the SWIG `pcbnew` module, deprecated in KiCad 9 and slated for removal. Only works inside the GUI process anyway.
- The only scriptable path anyone uses in production (atopile/faebryk) is **writing `.kicad_pcb` files directly** and running `kicad-cli pcb drc` on the result.

We adopted the direct-emit path. Much cleaner surface.

### Known Phase 4a limitations

- **~~`invalid_outline` DRC warning on every emitted file~~ — FIXED.** `build_pcb(emit_outline=True)` (default on) emits a bounding-box `Edge.Cuts` rect with a 5 mm margin (overridable via `outline_margin_mm`; both are Python API only, the MCP tool refuses them). Computes pad corners in world coords including `rotation_deg`, picks min/max across all parts. Since #121 the cut goes round a courtyard that reaches past that margin (a module's antenna end, a battery holder), on that side only. Side effect: STEP / GLB export now works on spec-emitted boards, and the Phase 5 `export_fab_package` loop runs end-to-end.
- **Copper at a requested outline (#120).** The placer's last pass (`pcb/placer_edge_guard.py`) brings a part whose copper is nearer a requested outline, notch or cutout than KiCad's default 0.5 mm, or whose courtyard is past it, back inside, if that makes no score tier worse; `placement.edge_clearance` lists what moved and what could not (`unresolved`, also in `warnings`). Three limits. The rule is KiCad's default: no project we write states another, and one stated in a project by hand is not read. A user-locked part is named, never moved, and a hard anchor's `max_dist_mm` is not given up for the edge. `placement.legal` does not count an `unresolved` part whose courtyard is on the board: read the warning, or DRC. A fitted outline is not checked, so an `outline_margin_mm` under 0.5 is yours to judge.
- **~~`lib_footprint_issues` DRC warning per footprint~~ — FIXED (for `build_project`).** The emitted `.kicad_pro` now sets `board.design_settings.rule_severities` to `"ignore"` for `lib_footprint_issues` + `silk_over_copper` (see `project_writer.IGNORED_DRC_RULES`). KiCad honors these when loading the project, so `kicad-cli pcb drc` returns an empty `violations` list on clean spec-emitted boards via `build_project`. Raw `build_pcb` without a matching `.kicad_pro` still produces the cosmetic warnings since KiCad synthesizes default severities when no project is present — pair it with `build_pro` when the warnings are unwanted.
- **PCB emission is catalog-only, and an unregistered footprint is now a typed failure (SR-791).** Every pad-geometry consumer (`_compute_pad_bbox`, `_emit_footprint`, `footprint_geom`, `board_placer`) reads `FOOTPRINT_CATALOG[part.footprint]`; there is no path that emits pads for a footprint we never registered. Until SR-791 that surfaced as a bare `KeyError('RVC0020A')` from whichever subscript ran first — mid-emit, after the schematic had already been written — and `strict_footprints=False` did **not** protect it (that flag only relaxes `parse_spec`'s schematic-side check). Those subscripts now go through one choke point, `pcb_writer.catalog_entry(part)`, and `build_pcb` decides the policy up front: `strict_footprints=True` (default) raises `UnregisteredFootprintError` listing every offending `(ref, footprint)` plus how to register a land pattern (`Lib:Footprint` id / `fetch_footprint` / `generate_footprint_*` / `register_footprint`), before any file is written; `strict_footprints=False` drops those parts (and their net nodes) from the board, reports them in `result["skipped_parts"]` with one warning each, and completes. ⚠ A non-strict build therefore emits a board that is **missing parts** — read `skipped_parts`. The error subclasses both `ValueError` (what `parse_spec` strict mode always raised) and `KeyError` (what the subscripts raised, and what `board_score` catches to skip an unmeasurable part), so no pre-existing handler is orphaned.
- **A sub-sheet's item UUIDs are scoped to its sheet; older sheets keep theirs until redrawn (#547).** Up to #547 two sub-sheets of one project repeated the UUIDs of their wires, power symbols and their pins, labels and no-connects, and KiCad's ERC reported a finding at the position of the other sheet's item. The last step of a sub-sheet's emission (`sch/sheet_item_uuids.py`) now derives each from the sheet file's UUID; a single-sheet project, the root sheet, and every placed part's symbol and pins (what a board's footprints link to) keep the UUIDs they had. Nothing is keyed by the ones that changed: the lock is keyed by reference, `drawn_edits` by geometry, the goldens replace UUIDs. A sheet on disk changes the next time it is drawn; one kept by `reuse_schematic=True` keeps the repeats. **KiCad also files `wire_dangling` and `unconnected_wire_endpoint` under `/` wherever the wire is** (10.0.9, unique UUIDs or not). `KiCadCli.erc` reads the sheet back from the item's UUID and moves the finding there (`reported_sheet` keeps KiCad's path, `core/erc_sheets.py`); the `.erc.json` on disk is KiCad's own and still says `/`. A finding whose UUID is on two sheets, such as a file drawn twice in the hierarchy, stays on `/`.
- **Schematic reuse is exact, so it is narrow (SR-3275).** `build_project` keeps a sheet (`schematic_reuse.how: "kept"`) or rebuilds its recorded lever combo without selection (`"pinned"`) only when the key of everything the schematic stage reads is unchanged (`sch/sheet_reuse.py`; the record is `<sheet>.kicad_mcp.reuse.json`, a cache). What that leaves out, measured: (1) **`at_mm` and `rotation_deg` are in the key** — the schematic placer seeds from both, so moving or turning ONE footprint through those keys is a full search. What is left out of the key is the `board` block and the board pose `pcb_at_mm` / `pcb_rotation_deg` (nothing in the schematic package reads them): pose the board with those two keys, or pass `schematic=False`, to iterate on the board without redrawing. (2) **The process's hash seed is in the key**, because sch_gd's soft geometry is not proven seed-independent: a server started without `PYTHONHASHSEED` reuses for as long as it lives and searches once after a restart. (3) **Under `preserve_edits=True` the second identical build is `pinned`, not `kept`**: the lock the first build wrote gives the second one pins the first did not have; the third is kept. (4) A sheet a later stage rewrites after the bridge returns (SR-2282's package-pin renumbering) is never `kept`, only `pinned`. (5) Any edit to a `silkrein` source file changes the key, as does a different KiCad symbol library, a `KICAD*` / `SCH_GD*` / `SILKREIN_*` environment switch, a lever default or a selection limit. (6) A sheet above the size gate has no combo to pin: it is kept or rebuilt by its one pass. A direct `build_sch` call reads and writes no record.
- **Captions are placed after the sheet is final, and the scores do not see it (#158).** `build_project(place_captions=True)`, the default, ends each sheet it drew with a pass that moves the visible Reference / Value texts of its parts and nothing else (`sch/caption_place.py`; wiring in `caption_stage.py`). What to know: (1) **Only `build_project` runs it.** `build_sch` and the `sch_gd` emit are unchanged, so the emit goldens are too, and `place_captions=False` gives those bytes. (2) **`lever_selection` was scored before the pass**, on the captions the emitter drew; the scans (`lethal_*`, `wire_across_flags`, `netlist_partition`) read the shipped file. Run `score_schematic` on the file for a number that includes the captions. (3) **It measures KiCad's own plots** (four `kicad-cli sch export svg` runs a sheet), so a sheet kicad-cli cannot plot, a sheet with an outline font, and a build with no kicad-cli ship as laid out, with `captions.applied: false` and a `reason`. (4) **A caption moved by hand is not kept by a build that emits the sheet again**, and `drawn_edits` does not name it. That is the same with the pass off: the lock holds part positions only. The places a `draw` entry's `captions: true` gave are superseded too. `reuse_schematic=True` leaves the file, captions included, alone. (5) **It cannot repair a layout.** Where the parts leave no room, the least bad place is taken and the part is named in `captions.unplaced`, with the number of things its captions touch and, when both captions stand nearer to another part, `nearer_to`. A reference is never put more than 3.5 mm from its part when that is nearer to another part, or more than 8 mm away at all: with a long value (some 28 characters and up on a dense sheet) the reference stays and the value goes to a place of its own, and where there is none it crosses something and is reported. The border and title block it keeps clear of are those of KiCad's default drawing sheet; a custom one is not read. Rail glyphs, net labels, notes and sheet symbols are obstacles and are never moved. (6) **The sheet cache is tied to the kicad-cli that measured.** After a KiCad update a sheet with placed captions is rebuilt from its recorded combo and placed again (`schematic_reuse.how: "pinned"`). (7) Under `build_budget_seconds` the search gives up a small share of its time to the pass; when nothing is left the pass is skipped (`reason: "no time left"`). A budget of 13 s or less keeps nothing back for it.
- **Five tracked asset-tag boards predate SR-3506 and keep an un-flipped `BT1` (SR-3514).** `BT1` (`Battery:BatteryHolder_Keystone_3002_1x2032`) is the only back-side footprint on each of: `evals/fixtures/rf_layout_seed/project/tag_pcb_antenna.kicad_pcb` (the `rf_layout_rules` seed), `experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb` (its source — `make_seed.py` copies it verbatim), `experiments/asset_tag_ble_2026-07-25/boards/tag_int_antenna/tag_int_antenna.kicad_pcb`, and `evals/examples/rf_layout_rules/20260823_190956Z_sonnet_03ccb136/workdir/tag_pcb_antenna.kicad_pcb` and `tag_pcb_antenna.fenced.kicad_pcb`. Measured on `main` 9ebd0ab14 against pcbnew 10.0.0's own flip, on all five: pads 3 of 3 correct; 24 of 43 drawn shapes (10 `B.CrtYd`, 8 `B.Fab`, 6 `B.SilkS`) and three text anchors (`Reference`, `${REFERENCE}`, `Value`) are the y-mirror of what KiCad stores. The solder pattern is right; the coin-cell holder's courtyard, body outline and silkscreen are drawn on the wrong side of its pad row, so read the holder's position from its pads. The seed's one `lib_footprint_mismatch` DRC warning is this. Today's emitter writes `BT1` correctly. **Left as they are on purpose** (decision on SR-3514, 2026-12-11): a 53-line in-place correction of `BT1`'s block (sign of `y` only) exists and takes the seed's DRC from 5 violations to 4, but applying it moves `seed.tree_sha256` in `evals/scenarios/rf_layout_rules.json` and `baseline.drc.json`, puts `drc_max_violations: 5` in question, and makes earlier scorecards incomparable; the run's workdir boards are a record of what that run saw.
- **Letter-numbered discretes on numbered footprints (SR-1922).** KiCad's generic `Device:Q_NMOS`/`Q_PMOS` number their pins `G`/`D`/`S` and `Device:Q_NPN`/`Q_PNP` `B`/`C`/`E`; `SOT-23` numbers its pads `1`/`2`/`3`. Until SR-1922 the board bound a node to a pad of the same name, so such a part shipped with every pad on net 0 and `ok: True` (33 nodes in 8 spec files of the test corpus). `build_pcb` now binds each node's symbol pin to a pad (`pcb/pin_pad_map.py`): the part's `pin_map` (`{"G": "1", "S": "2", "D": "3"}`) first, then — on a 3-pad SOT-23 / SOT-323 / SOT-416 / SC-70 / SC-75 only — the JEDEC transistor pinout `G=1 S=2 D=3` / `B=1 E=2 C=3`, **warned per part** because it is an assumption about the part. A node neither resolves stays off the board, but is warned per part and listed under `result["pin_pad_map"]["unresolved"]`; it does not refuse (several fixtures still carry nodes their footprint lacks). Since SR-2282 `build_project` numbers the SCHEMATIC the same way (`sch/package_pin_numbers.py`, from the same rule): the part is pointed at a `lib_symbols` copy named like KiCad's old package-numbered symbols (`Device:Q_NMOS_GSD`, `Device:Q_NPN_BEC`; `<name>_<pin><pad>_…` when the pads are not 1..n) whose pin NUMBERS are the pads and whose pin names, geometry and drawing are unchanged, so `--schematic-parity` is clean and *Update PCB from Schematic* keeps the nets (`result["package_pin_numbers"]` lists what was renumbered). ⚠ The copy's name is not in KiCad's 10.x `Device` library, so *Update Symbols from Library* cannot refresh it (the `lib_symbol_issues` lookup warning is already ignored in every emitted project), and a sheet REUSED from disk (`reuse_schematic`) is never rewritten — one written before SR-2282 keeps its letters. `build_sch` alone (no board) still emits the letters.
- **Footprint catalog extended (Phase 4a polish).** Originally 4 passive sizes (0402/0603/0805/1206). Now also covers SOIC-8/14/16, TSSOP-20/28, and QFN-16/20/32/48 (with exposed pad). Pad geometry computed inline from IPC-7351 density-B params mirroring `footprints/generators.py`. `build_pcb` accepts multi-pin specs cleanly; `build_project` still needs `symbol="..."` on the PartSpec for non-passive parts (`DEFAULT_SYMBOL_FOR_FOOTPRINT` only maps the four passive families — a reasonable default for a multi-pin IC doesn't exist).
- **Static families: the courtyard covers the body; the land is not KiCad's stock land (SR-2657).** A static catalog family is a pad list plus, since SR-2657, its nominal package body (`pcb/static_bodies.py`, the table SR-2608 draws on `F.Fab`), stamped on the entry as `body_bbox`. The courtyard the emitter writes and the placer keeps apart is `union(pads, body) + 0.25 mm` (not rounded to KiCad's 0.01 mm drafting grid: that 5 um step on 0603 / 1206 / 2512 moved placements, e.g. a recipe board's rubric 0.894 -> 0.876, for no containment gain). Before, it was the pad union + 0.25 mm, so a TSSOP-28 / DFN-14 / HTSSOP-44 body overhung its own courtyard and a neighbour could sit on the package with `courtyards_overlap` passing; SOIC / SOT-23 / SC-70 / SON-8 / TSSOP-20 courtyards were also 0.2-0.5 mm short of KiCad's stock ones in y. The courtyard heights now equal the stock footprints' (SOIC-8 5.40, SOT-23 3.40, TSSOP-28 10.20, HTSSOP-44 14.50). What still differs from stock, measured in the SR-2657 PR table and not changed there: SOIC / TSSOP lands sit ~0.35 mm further out (toe-heavy, still landing the foot); QFN perimeter pads are 0.7 mm long against stock 0.8-0.875 mm; SC-70's courtyard is body + 0.25 (2.50) where stock draws 2.20; the generic `SON-8` is a 2x2 mm land, not TI DLC's 1.5x2 mm VSON-HR. **SOT-223 and TO-220 are KiCad's stock lands since SR-2715** (they were a centred strip with no body until then): `SOT-223` is `SOT-223-3_TabPin2` pad for pad, with the tab a second aperture of pad "2" (so `unconnected_items` on an unrouted board counts one more ratsnest edge on that net); `TO-220` is the through-hole `TO-220-3_Vertical` land, origin on pad 2 rather than KiCad's pad 1. Both courtyards equal stock (8.80 x 7.20, 10.50 x 4.90). A horizontal (tab-down) TO-220 still needs a library footprint id. HTSSOP-44 was laid out at 0.5 mm pitch until SR-2657 (a 10.5 mm pin span on a 14 mm body); it is now TI DDW0044G at 0.635 mm (SNVSCU9B p54-55).
- **Calculated land patterns (`footprints/ipc7351.py`, #463): what each density level was checked against.** Level B equals KiCad's stock lands for chips, gull-wing and no-lead packages, but **not for J leads**: KiCad's PLCC generator puts the toe goal on the outer edge and the heel goal on the inner one, this calculator the other way round (a J lead's heel is its outer edge). For a PLCC-20 at B both spans are 0.70 mm larger than the stock land's (outer 10.75 against 10.05 mm, inner 7.35 against 6.65). KiCad's stock SOJ lands were not compared. Levels A and C, and B again, are checked against lands extracted from PCB Libraries' IPC-7351 viewer (`tests/data/ipc7351_density_reference_463.json` has the source, commit, licence and inputs). Its files are from June 2008, before IPC-7351B (June 2010), so they follow the original standard or revision A; the goals agree. The table has 22 packages at three levels, 66 cases. The outer span is within 0.068 mm in all 66. The inner span is within 0.068 mm in the 37 cases that can be compared, of which gull-wing at level A is only two, both 17.2 mm QFPs. In the other 29 it differs by up to 1.08 mm (SOIC-8 at A), 1.36 mm (PLCC-20) and 1.54 mm (SOJ-28). The width is within 0.026 mm for 21 packages, but only after the viewer's cap (pitch less 0.20 mm), which the calculator does not have: a 0.40 mm pitch QFP at A gets 0.32 mm here (unrounded) and 0.20 mm in the viewer. This shows the goals and the arithmetic are right for that standard; it does not test the standard itself. Several inputs (overall tolerances the JEDEC outline gives as basic, some terminal lengths) are assumed and marked so in the table. **No such check exists for:** SOT at A and C (no source of known origin found; it uses the gull-wing goals), pull-back no-lead (level steps only, within 0.07 mm), and the inner edge of J-lead lands (level steps only; the inner edge itself matches neither KiCad nor the viewer). LibrePCB is not a check for SO and QFP: it uses another method, and its level A lands are 0.55 mm (SOIC-8) and 0.9 mm (LQFP-48) shorter overall.
- **What the calculator does not do that the IPC viewer does (#463).** It does not pull a gull-wing heel back near the body: on low SOIC, TSSOP and QFP packages its lands reach further under the body, by up to 0.54 mm a side (SOIC-8 at A). KiCad's stock lands do the same. Secondary sources (Hausherr's articles, landforge) say IPC-7351B allows smaller heel goals when the leads sit close to the body; these are not applied. It does not cap a land's width at the pitch less 0.20 mm: it only warns below 0.10 mm. Its placement tolerance is KiCad's 0.05 mm, where the viewer uses 0.10 mm; with the default rounding, lands come out up to 0.05 mm a side shorter than the viewer's.
- **A no-lead package's pads decide between two rows and four sides (#463, #573).** An extracted DFN, or any QFN-family name, is built with every listed pad where, and as large as, it was read; an off-centre exposed pad, pads of different sizes, rows of unequal distance, an odd pin count and 3 + 2 + 3 + 2 pins are all built so. Before, a DFN-8 came out with two pads on each of four sides. A quarter-turned drawing is turned to KiCad's pose, with a warning; a mirrored one is not mirrored back, and only gets a warning. A DFN or SON with pads on four sides gets a warning too (KiCad has one real one, a 1 x 1 mm DFN-6, among 175). A lead that stands off its row is named, but a whole row that is off centre is not. Which body side lies across the rows is worked out from the pads and affects `F.Fab` and the courtyard only.
- **A back-side part is stored the way KiCad's flip stores it (SR-3506).** KiCad does not mirror a `B.Cu` footprint when it reads one — a pad is at `footprint_at + R(-rot)·(x, y)` on either side — so what puts a land pattern on the back is the flip, which is in the file: every footprint-local `y` negated, pad and text angles negated, side layers swapped. Until SR-3506 a `"layer": "B.Cu"` part was written with the front-side offsets, i.e. the pattern seen through the board: pads 1, 2, 3 … clockwise from the mount side, the mirror image of the package (KiCad's own `lib_footprint_mismatch` flagged every back-side library part; DRC errors and the netlist comparison saw nothing). The convention now, in `silkrein/parts/authoring/pcb/back_side.py`: a back-side part's `rotation_deg` is the angle the file stores, and its local geometry is the front-side footprint with `y` negated — what KiCad's default left-right flip makes of the front-side footprint at `180 - rotation_deg`. **`catalog_entry(part)` returns a back-side part's entry in that frame; a `FOOTPRINT_CATALOG[...]` subscript is always the front-side footprint**, so anything that places a part's pads goes through `catalog_entry(part)` or `footprint_geom`. Measured against KiCad 10's `FOOTPRINT::Flip` on 604 stock library footprints and the 32 catalog families, at five rotations: pads and graphics identical. What is left: (1) a library footprint's **keep-out zones and KiCad 10 `point` items** are copied in footprint-local coordinates on either side, where a board file stores them in board coordinates (they land at the board origin; not new, SR-3506 only moves their layers); (2) the **designators of a catalog-emitted footprint** (Reference / Value) keep the emitter's own offsets and are not mirrored — only a library footprint's own texts follow the flip, and their angle can differ from KiCad's by the 180° KiCad folds upright text through; (3) a part the **placer moves to the back after packing it** (`side="opposite"`, `relocate_backside`, the enclosure head-room flip) is a back-side part in the placer too (SR-3513, `pcb/back_side_settle.py`). An `opposite` companion and a relocated part are known before anything is packed, so they go through the whole cascade as `B.Cu` parts — placed exactly as a part the spec puts on the back. The enclosure flip needs the final XY: there the part takes the back-side pose that fills the packed envelope exactly (`footprint_geom.back_pose_in_place` — for a chip passive the packed pose itself) and is scored as it is emitted. Before SR-3513 all three were packed, guarded and scored with front-side pads and mirrored afterwards: 1.9 mm off on a SOT-23-6, 3.81 mm on a SOIC-8, the reported HPWL up to 3.4 mm from the emitted board's, and a chiral `opposite` companion turned to face its pin ended with another pad facing it. `BoardPlacement.back_posed_refs` names those parts; read their pads at `placement.positions` through `back_side_settle.parts_as_placed`. Since SR-3519 the enclosure flip is **decided before the board is packed** (`pcb/enclosure_side_first.py`): when a pass flips a part whose pads the flip moves, `place_board` runs the cascade again with every part that pass flipped on the back from the start (`backside_relocate_refs`), so the board equals the one a spec declaring them on `B.Cu` gets — a cap seated 2.0 mm from pin 1 of a SOIC-8 was 5.8 mm from it once the IC was flipped in place (a `relative_anchor_violation`) and is 1.995 mm from it again. A board with no flip, or where only chip passives flip, takes one pass and is unchanged, unless a flipped part lands on a back-side part (#634): then it runs again too. A part decided once stays on the back in later passes even if the re-pack moves it clear of the height zone that flipped it (un-flipping can oscillate; the back has the head room); a pass that flips a further chiral part decides it, with whatever else it flipped, and runs again, at most `MAX_RERUNS` (3) re-runs, after which the last board is returned with that part turned in place and `report["enclosure"]["side_first"]["settled"]` false. Costs: a flipped board takes 2-4 cascade passes (0.23 -> 0.57 s on the SR-3513 fixture with refine), and a warning a stage raises is raised by every pass. The opt-in `loop_orient_trial` / `cluster_rotation` searches read each trial through `parts_as_placed` since SR-3519. Which companions to re-seat rather than re-packing the whole board, weighed against board area and PDN / EM impact, is SR-3602; (4) the recipe binder reads the IC's edges in the stored frame (SR-3513), so on a back-side IC a QFN's N and S rows are where the file has them. A `side_hint` is a board-frame octant: one transcribed from a datasheet figure (drawn from the mount side) names the opposite row on a back-side IC at rotation 0, and is dropped with the "points away from the pin's package edge" warning rather than kept unreachable.
- **~~Pad shapes don't rotate with the footprint (multi-pin parts at 90°/270°)~~ — FIXED (Phase 16 A1).** The emitter wrote each pad as `(at px py)` with **no angle**, on the assumption that the outer footprint `(at fx fy frot)` rotates everything. That is true for pad *positions* but **not** pad *shapes*: KiCad orients a pad's rectangle from the pad's own angle, so an angle-less pad stays axis-aligned even when the footprint is rotated. For a coarse-symmetry passive (0402/0603) it's invisible — the pads are far apart — but a fine-pitch multi-pin part (SOIC/TSSOP/QFN) at **90° or 270°** had its 1.27 mm-pitch row of 1.55 mm-long pads collapse onto each other → 12 `clearance` (actual 0.000 mm) + `solder_mask_bridge` DRC **errors** per SOIC-8 (0°/180° were fine because the long axis stays on the same world axis). The earlier "renders correctly" verification was misleading — the *plot* path rotates pad shapes for display, but DRC's pad-polygon generation does not. **Fix:** `_emit_pad` now writes `(at px py angle)` with `angle = footprint_rotation mod 360`, mirroring real KiCad-saved boards (a -90° footprint stores its pads at angle 270 with the local offset left un-rotated — verified against `solar_charger.kicad_pcb`). The angle is omitted at 0° so every unrotated footprint stays byte-identical. Now DRC-clean at 0/45/90/180/270/-90°. NB: the pad *offset* is still left un-rotated (KiCad transforms it) — only the angle is added; pre-rotating the offset would double-transform. This also closes a latent hole in the placer's refine `rotate` move, which freely rotates ICs to 90°/270°. *Genuinely* per-pad differing angles (one beveled QFN corner) remain unsupported — not a practical limitation.
- **Fab stackup catalog: what is and is not published (SR-2553).** `analysis/data/fab_stackups.json` holds the fabs' own tables as retrieved 2026-11-09 (JLCPCB `jlcpcb.com/impedance` + capabilities page, read again on 2026-12-24 and unchanged; OSH Park's 2/4/6-layer service pages). The solder mask each fab publishes (SR-3120: JLCPCB's two thicknesses and dk 3.8; OSH Park's one thickness and the 1 MHz dk of the datasheet it links) was read from the same pages on 2026-12-01 and is its own section below. Blind spots, all visible in the data rather than papered over: (1) **JLCPCB publishes no loss tangent and no frequency for its dielectric constants** — entries emit the repo's generic FR4 `0.02`, listed under `assumed` on the build result and in `list_fab_profiles`; (2) only the **1.6 mm / 1 oz outer / 0.5 oz inner** JLC tables are transcribed — the other thicknesses and copper weights are rendered by script on that page and were not retrieved, so `inner_copper_weight_oz=1.0` on a JLC profile re-weights the 0.5 oz table (the build result says `modified_by: ["copper_weight_oz"]` and `catalog_match: nearest`) instead of switching to JLC's 1 oz table, whose prepreg heights differ; (3) JLCPCB has **no per-layer table for 2-layer boards** — the 1.53 mm core is derived from 1.6 mm minus copper; (4) OSH Park's 4-layer core row has no dk and its 6-layer centre core has neither dk nor df (assumed from the same pages, flagged); (5) a gap with **two prepreg plies** (JLC06161H-2116) is merged into one dielectric with the series dielectric constant, because the board model has one dielectric per copper gap; (6) `jlcpcb_hdi_6layer`, `pcbway_hdi_multilayer`, `jlcpcb_multilayer` and `generic_2layer` have **no catalog entry** and still emit the generic 0.1 mm-prepreg table — `stackup.source` reads `generic` and `validate_against_fab` reports `no_catalog` (SR-2556). (7) **`jlcpcb_4layer` defaults to JLC04161H-3313, and JLCPCB builds JLC04161H-7628 when an order names no stackup** — the build result carries `stackup.order_note` saying to select the -3313, and since SR-2555 `export_fab_package` carries it into the bundle (`manifest.json` `stackup`, `STACKUP_ORDER_NOTE.txt`, a `stackup:` warning). **The name is not stored in the project**: the bundle reads it back by comparing the board file's `(stackup)` with the catalog, so a board whose layers equal no published entry (the generic table, a hand-made board, anything `controlled_impedance` back-solved) is reported `determined: false` with the nearest entry — never as that entry — and with no `fab_profile` argument the fab itself is inferred from the match (a generic 2-layer board reads as `JLC-2L-1.6`). The note's impedance figures are the repo's closed-form model, not the fab's calculator; the -7628 is `board.fab_stackup: "JLC04161H-7628"`, and making it the default moves the hot-loop gates (plane depth 0.1 → 0.21 mm), which is SR-2567. A stackup comparison is on copper/dielectric heights (0.5 µm) and dielectric constant (0.005); loss tangent is not compared. **The default controlled-impedance solve changed at #831**: it holds the published stackup and solves each target's trace width, so a target's `width_mm` is not used (the build says which width it chose instead). `board.impedance_solve: "height"` is the default from before: it moves dielectric heights off the catalog entry, and only under the target's own layer, so a 4-layer board gets one thick and one thin outer prepreg (`modified_by: ["controlled_impedance"]`, `custom_stackup`, `asymmetry`, two build warnings, and an `order_note` that says not to order the entry, #704). The width solve's (SR-2555) limits: bare copper (no solder mask, which takes 0.3-2.8 ohm off a 50 ohm outer line), reference layers assumed solid and adjacent, one width per net (solved for the target's layer only), and a cross-section outside the models' validated range (`analysis.line_models.LIMITS`: a cavity beyond 20:1, dielectric constants more than 1.2:1 apart across it, w/h outside 0.03..40) is refused as `outside_model_range`. Since SR-3037 every reader (`analyze_impedance`, the coupons, the order note, the differential width solve, the height back-solve's read-back) uses the same models as this solve — Hammerstad-Jensen on the outer layers, a 2-D boundary-element stripline at the trace's real offset on the inner ones — so the record's `analysis_z0_ohm` equals `achieved_z0_ohm` and every catalog inner layer is solved (they were all refused before). Against an independent 2-D finite-difference solver the readers are within 1.1 % on every catalog layer for 0.09-0.5 mm traces (Z0; the bare outer-layer `eps_eff` / delay is Hammerstad-Jensen's thick-strip form since SR-3164, within 0.9 % — it was the thin-conductor form, 1.3-8.1 % high, so outer-layer `delay_ps` dropped 0.4-3.3 % at 50 ohm); before, they read up to +174 % (centred stripline on JLC04161H-1080 In2) and -91 % (IPC-2141A microstrip, 0.5 mm on 0.076 mm prepreg). The inner-layer trace is taken to sit in the dielectric toward the TOP of the board (right for In1 of a 4-layer, where that is the prepreg; on the mirrored layer the copper is really embedded in the prepreg below it — a second-order effect on a 4.1/4.6 pair).
- **`recommend_stackup` ranks, it does not decide, and it is only as wide as the catalog (SR-3112).** Candidates are the published entries of the fab behind `fab_profile`: a profile with none (`generic_2layer`, `jlcpcb_multilayer`, the HDI profiles — SR-2556) is refused, not guessed at. Blind spots: (1) **differential targets are solved per candidate since SR-2555** (`checks.impedance.differential_targets[]`; `not_evaluated` is kept and empty), but only the pair's cross-section is checked: `recommend_stackup` does not derive net classes, so it cannot say that the build will skip a `pair` whose nets are not classified as a differential class, and each target costs a candidate one pair width solve (about 2 s on a loaded box, SR-3148; candidates that share an outer layer share it); (2) **an inner-layer target on a 4-layer catalog entry is solved since SR-3037** (the stripline model now takes the 5:1 to 17:1 cavities; before, every one was refused `outside_model_range` and a 4-layer candidate could rank below a 6-layer one for a reason that was the model's) — what can still fail there is the width floor, e.g. 50 ohm on JLC04161H-1080 In1 needs 0.100 mm against a 0.127 mm floor; (3) **the escape check is `report_bga_escape`'s estimate** with its blind spots (through vias only), run on the spec with nothing placed; (4) **copper does not discriminate**: every transcribed entry is 1 oz outer / 0.5 oz inner, so the current check is reported, never ranked; (5) **the cost delta is the offline analytical model**, per layer count, and needs a board size the spec often does not have (`board_size_mm=`); a via-in-pad escape's extra process is named in the reason and not added to the price; (6) the plane assignment is `assign_planes`' (GND on In1, the dominant rail on In2), reported and not ranked. **The unset-`layers` warning** fires for an area array the built 2-layer board cannot escape that the same fab's higher layer count can, and for an impedance target on an inner layer — not for a board that is merely crowded on 2 layers. **The decision record** is two `text_variables` in the `.kicad_pro` (`KICAD_MCP_STACKUP_SOURCE`, `KICAD_MCP_STACKUP`), written only when the spec chose the stackup, so a default build's project file is unchanged; a project with no record is read from its layers (a profile default ⇒ `default`, anything else ⇒ `caller`, `source_recorded: false`), which cannot tell a caller who named the default from nobody choosing. The impedance table's `computed_z_ohm` is the order note's IPC-2141A reading, which differs from the width solve's model by 6-11 % on thin prepreg until SR-3037 lands.
- **`recommend_stackup` refuses a solved width that is too wide to use: `above_practical_width` (#164).** The width solve has a floor and no ceiling, so 50 ohm on the 1.6 mm 2-layer stackup solved to 2.8 mm and the candidate read `met`. Each solved single-ended target now carries `width_ceiling_mm` / `width_ceiling_source`, and one wider than its ceiling is `feasible: false` with `required_width_mm` — a hard check not met, shaped like `below_width_floor`. The ceiling is the first of three the spec supports: (1) `widest_pad` — the widest land the net reaches, each land measured across its narrow side, from the spec's footprints (the narrowest land is in the reason but is not the bound: a 0.35 mm line necking into a 0.3 mm QFN land is ordinary routing); (2) `board_fraction` — 5 % of the board's short side, when no pad of the net resolves; (3) `default` — 1.5 mm, when the spec has no outline either. Blind spots: (a) it is a usability bound, not a physical one — a net that only reaches large lands (two pin headers, 1.7 mm) passes a 1.6 mm trace that may still not fit between its neighbours, and nothing here looks at pitch or at the room on the board; (b) **differential targets have no ceiling**; (c) the fraction and the default are stated constants (`WIDTH_CEILING_BOARD_FRACTION`, `WIDTH_CEILING_DEFAULT_MM`), not derived; (d) **only the recommender applies it** — `solve_impedance_widths` is unchanged, so the same solve called by a build (the default since #831) still returns 2.8 mm as `solved` on that 2-layer stackup, where the height solve that was the default before refused the board as thinner than the fab laminates. Since #969 the build says so in `warnings` (`authoring/wide_track.py`): a solved track more than 4 times the board's default track, the limit held between 0.8 and 1.5 mm, is named with the plane distance that forces it and what would narrow it; the nets of one solve share a line, a differential class is judged on each track's width without the gap, and a target that states `width_mm` is silent. It is a different line from the ceiling above: it reads no pad, so a track that is under it can still be wider than the pads it joins.
- **What the default width solve leaves to the caller (#831).** (a) A target whose width is under the track floor is NOT met: the build is still `ok`, the net gets no impedance class or rule and routes at its ordinary class width, and a warning gives the width needed, the floor's own impedance and what would meet it. The floor is the board's own `min_track_width_mm`, which on the JLCPCB 4- and 6-layer profiles is a design default of 0.127 mm over a published 0.09 mm, so 60 ohm on JLC04161H-3313 F.Cu (0.102 mm) is refused until the spec lowers the rule; 75 ohm (0.051 mm) is beyond the fab. (b) A solved width that is narrower than the net's declared `current_a` needs is kept and warned about, not widened: one trace cannot be both. (c) A target with no `width_mm` gets no warning that its width differs from the Default class; read `controlled_impedance.targets[].width_mm`. (d) A width a connector or a recipe needs is known only as `width_mm`.
- **A build moves the references to where they can be read, and leaves off those with no such place
  (#1153).** The library's place is often a neighbour's pad or outline on a filled board.
  `board.silk_references`: `"arrange"` prints each beside its own part, never moves a part, and names in
  `warnings` the ones left off; `"auto"`, the default, does the same but prints none where fewer than half
  fit; `"none"` prints none; `"library"` leaves each where its footprint has it, as builds did before.
  One left off is still on `F.Fab`, except on the few footprints that have no reference there (solder
  jumpers), which `silk_references["not_on_fab"]` names. It sees a body as its rectangle on `F.Fab`, so
  a round part takes more room than it has. Text over a via is allowed. Pin labels are placed
  first and count as obstacles (next entry). It runs when the board is written, and once more if the routing
  feedback moved parts: a reference moved by hand is placed anew by the next build.
- **A pin label that cannot be read at its pad is moved beside its part, never dropped (#1155).** A label
  (`silk_label_pins`, `label_pins`) goes where it is on the board, off pads, outlines and bodies, and
  nearer to its own pin than to another; the labels of one part keep to one side where one holds them
  all. One with no such place is printed at the pad as before and named in `warnings`. Labels of pins
  closer than about 1.1 mm do not fit beside each other at 0.8 mm height, so a fine-pitch part under
  `silk_label_pins="all"` keeps some that overlap. A part at an angle that is no multiple of 90 degrees
  is given more room than its text needs. The routing feedback moves parts and not their labels.
- **A 2-layer `build_project` board gets its ground net poured on `B.Cu` by default (#163).** Before, no zone was emitted unless `generate_pours=True` was passed, and the router drew ground as tracks necked to the board minimum on a board `recommend_stackup` described as "GND is a pour on B.Cu". The pour is added at emission (the zone `generate_pours=True, pour_thermal=False` writes, byte-identical), so the router is handed a board that already has it; the build result's `ground_pour` block says `added`, `net`, `layer`, `pad_connection`, `source`, `reason` and `opt_out`, read back from the written file. Opt out with `board.ground_pour: false` in the spec or `generate_pours=False`; `board.ground_pour: true` is `generate_pours=True` from inside the spec, and the keyword wins over the field. Limits: (1) **a board with more than two layers is unchanged** — no pour unless asked; (2) **the ground net is found by name**: the spec has no ground-role field, so the candidates are the nets the topology classifier calls ground (`GND`, `AGND`, `DGND`, `PGND`, … — the reading the `Ground` net class and the PWR_FLAG emitter use); a ground called `RTN` or `0V` is not seen and the board is left unpoured with `ground_pour.reason` saying there is no ground net; (3) **of several ground nets only the one with the most pads is poured** (two whole-board zones on one layer do not both fill) and the others are named in a `ground_pour:` warning and routed as tracks; (4) **a spec with isolation domains gets no default pour**, since one board-wide zone would cross the barrier; (5) the zone ships as an outline, as every generated zone does — `autoroute`, `verify` and the fab export refill it, a bare `kicad-cli pcb drc` without `--refill-zones` does not see it; (6) **a 2-layer board's ground pour connects pads with solid copper, not thermal spokes — the default pour (#163) and, since #324, a pour that was asked for** (`generate_pours=True`, `board.ground_pour: true`; `ground_pour.pad_connection: "solid"`; `pour_thermal`, unset, means solid on a 2-layer ground pour and spokes on a board with more layers, whose ground pour is an inner plane the router does not route across). B.Cu is shared with the router, whose tracks cut the fill and fence pads in. KiCad's `starved_thermal` check counts only the spokes that land on fill connected to something else and never looks at tracks, so a through-hole ground pad left with one usable spoke is an error even with a ground track on it (afe4ch routed with an asked-for pour on spokes, #324: 0 unconnected / 1 error, J2 pad 2 "zone min spoke count 2; actual 1" under a 0.4 mm ground track; the same copper refilled with a solid connection: 0 / 0). The cooperative finish did not cause it and cannot repair it: the error names the zone and the pad, and when a finish's own track is what makes KiCad report it, the closure rollback takes that track out and leaves the pad open (the 1 unconnected + 1 error the `layout-ruler-guard` afe4ch row read from SR-2796 on; later routes read 0 / 1). The price is a through-hole ground pin that takes more heat to hand-solder; `pour_thermal=True` brings the spokes back, with this defect. **Not changed:** a pour on a board with more than two layers, `ground_all_layers` and `pour_specs` pours (a spec's own `style` decides), and a board routed by `autoroute` that was not built here — its zone's pad connection is whatever the file says; (7) `build_pcb` (the lower-level emitter and its MCP tool) is not changed: its `generate_pours` still defaults to off; (8) B.Cu stays a routing layer, so a route may cut the pour into islands — the verdict is KiCad's DRC after the refill (unconnected items included), which is what `autoroute` reports. Measured on the 17-part `sensor_node` board of the issue, one Freerouting 2.5.0 route: 0 unconnected, 0 DRC errors, GND drawn as 37.5 mm of 0.4 mm (class-width) F.Cu stubs into 5 vias and one filled zone, no necked GND retry in the router log (the issue's run had eight at 0.127 mm).
- **~~No schematic produced~~ — SUPERSEDED (Phase 4b).** Raw `build_pcb` still emits the board alone; `build_project` emits the `.kicad_sch` (sch_gd) beside it and checks it with ERC and `netlist_partition`.
- **~~Spec doesn't support net classes / clearances / custom design rules~~ — SUPERSEDED.** `build_project` writes net classes into the `.kicad_pro` (`project_builder_stages.py`): a `board` block drives the `Default` class's track / clearance / via (Phase 14a, clamped to the fab's floors, SR-1895), and further classes come from `impedance_targets` (`Z<ohm>_<net>`, SR-544), differential pairs (SR-2641), isolation domains (SR-750) and length classes (SR-1799); custom rules go into the `.kicad_dru` (impedance, isolation spacing, the via-hole rule). Raw `build_pcb` without a project still gets KiCad's single default class.

---

## Phase 4b-1 schematic emission

### Confirmed KiCad 10 facts

- **KiCad never joins a pin typed `no_connect` to a net, so a spec net on one is refused before the search (#620).**
  The netlist (10.0.9) puts the pin alone on `unconnected-(U1-NC{slash}PA10-Pad21)`, hidden or not, and leaves
  the wire and label on its tip as a net without it; ERC only warns (`no_connect_connected`). KiCad's
  `STM32G031K8Tx` types pins 19 `NC/PA9` and 21 `NC/PA10` that way, and names the same ports on pins 22
  `PA9/PA11` and 23 `PA10/PA12`. `build_project` raises `no_connect_pin` with those alternatives (read from the
  symbol's pin names, not from a datasheet); `check_spec` reports `structure.no_connect_pin`. The pin is not
  retyped: if the datasheet says it is bonded, pass a corrected symbol. `strict_net_merge=False` still ships the
  open as a report, and a net of that one pin is not refused.
- **Pins of one unit at the same point are one net, and the board nets their pads the same way (#693).** Hidden or
  not, whatever their names and types, except a `no_connect` pin; `[1,15,38,39]` in a pin's number is all of those
  pads (a range is `[1,38-40]`). A spec that wires `U1.1` of `ESP32-WROOM-32` therefore nets pads 1, 15, 38 and 39
  (`pin_pad_map["stacked"]`). The rule covers a stack with a WIRED pin. An unwired stack is one
  `unconnected-(U1-GND-Pad1)` net of several pins in KiCad, its pads stay netless, and `netlist_partition` lists it
  under `renamed`. On a symbol that uses the bracketed number the spec must name the pin as the symbol does: `U1.1` of
  `ESP32-WROOM-32E` still refuses as a `net_split`, because the schematic writer looks the number up literally.
- **The `10.0.x` STABLE series is format-stable and netlist-stable.** Patch
  releases (10.0.0 → 10.0.4 as of 2026-07) are bugfix-only: they do NOT bump the
  `.kicad_sch` (`20250114`) or `.kicad_pcb` (`20241229`) format versions, and
  `kicad-cli sch export netlist` yields the SAME net partitions across the series
  — `test_netlist_equiv_kicadcli` over the 38-fixture corpus produces an IDENTICAL
  pass/fail set on 10.0.0 and 10.0.4 (both `34 passed, 4 failed`; the 4 —
  `ltm4644`, `tps546c23`, `tps546c25`, `tps59124` — are pre-existing known-reds
  that fail with byte-identical partitions on BOTH versions). This confirms the
  CLI parses emitted `.kicad_sch` the same way. So the emitter's format stamps
  stay valid across a patch
  upgrade. The version gate `test_netlist_equivalence._KICAD_CLI_SERIES` pins the
  `10.0.` prefix, not a single patch — bump it only on a new MINOR/MAJOR
  (`10.1.` / `11.`), which CAN drift format + netlist semantics. **The gerber
  plot and the board re-save are not stable across the series (#132):** 10.0.8
  and 10.0.9 plot degenerate copper differently from 10.0.0 and re-save a
  stackup paste entry as a dielectric — see `copper_balance_report` and the
  solder-mask section below. To validate a
  side-by-side install without touching the shared `kicad-cli` symlink, extract
  its AppImage and point `$KICAD_BIN` at it (honored by both `cli.KiCadCli` and
  the sch_gd netlist verifier); e.g. `KICAD_BIN=.../kicad-10.0.4/squashfs-root/usr/bin/kicad-cli`.
- **Format version `20250114`** for `.kicad_sch` — different from the PCB's `20241229`. The two sides of KiCad's format bump independently; whatever works for `.kicad_pcb` may not work for `.kicad_sch`. Check a freshly-saved demo to confirm before hand-crafting.
- **Lib-symbol naming rule is fatal.** Stock `.kicad_sym` files name symbols with the *bare* name (`(symbol "R" ...)`). Inside a schematic's `(lib_symbols ...)` block, the SAME symbol must be renamed to the library-qualified form (`(symbol "Device:R" ...)`). KiCad's instance-to-definition lookup is a string match against this name. Using the bare name makes ERC silently report every pin as unconnected (no error, no warning — just phantom unconnectedness). Cost us an hour of debugging.
- **`kicad-cli sch erc` requires a `.kicad_pro` file** in the same directory with matching `sheets` array entry. The pro file can be remarkably minimal (under 10 lines), but it must exist.
- **Pin `at` coordinate is the connection point.** For `Device:R`: pin 1 local `(0, 3.81, 270)`, pin 2 local `(0, -3.81, 90)`. The `(at ...)` tuple gives the pin TIP (where wires connect), not the base. Rotation is CCW (math convention), not CW.
- **Library pin Y must be flipped before rotation.** Library `.kicad_sym` files use Y-up math convention for pin positions; the `.kicad_sch` coordinate system is Y-down. When a symbol is instanced at `(x, y, rot)` the renderer negates the library pin's local Y, applies the rotation, then translates. Our `_pin_world_position` was forgetting this — the error is invisible at `rotation_deg=180` (the default for two-pin passives) because the two Y-negations cancel, but `rotation_deg=0` (our default for multi-pin ICs) put emitted wires and no-connect markers at the mirror of the actual pin tip, producing `pin_not_connected` + `unconnected_wire_endpoint` + `no_connect_connected` cascades. Fix was one line: `_rotate_2d(local_x, -local_y, rot)`.
- **Part instances must enumerate every pin UUID.** Each `(symbol (lib_id …))` instance in a schematic needs one `(pin "N" (uuid …))` per pin declared on the lib_symbol. Missing entries cause `pin_not_connected` errors even when wires touch the pin position — KiCad maps connectivity through these UUIDs, not through position intersection alone. The emitter originally hardcoded `(pin "1")` + `(pin "2")`, which was fine for two-pin passives but broke on anything with more pins.
- **A sub-sheet netlisted ON ITS OWN loses every net nothing names (SR-2434).** `kicad-cli sch export netlist` on a hierarchy's sub-sheet file — whose symbol `(instances …)` sit under the project's root path `/<root>/<sheet>` — lists the labelled and power nets with their pins but omits a bare-wire net entirely (a wire R1.1–R2.1: absent; present the moment it carries a label, or the instance paths are re-rooted at the file's own uuid, measured on kicad-cli 10.0). A connectivity check on a standalone sub-sheet must therefore netlist a copy with re-rooted instances (`one_global_label._as_own_root`), or it reads a new label on such a net as a net that appeared from nowhere and reverts it.
- **A straight pin-to-pin wire inside a bus may come back as two labels (SR-2522).** `one_global_label` must give a net drawn only as wire one global label, and inside a parallel bus every place for it lies across a neighbour's wire. When the cheapest place is across a foreign wire, the net is one straight axis-aligned wire between its two pin tips (≥ 10.16 mm), and the redraw is FREE (the summed lex does not rise), the wire is removed and each tip takes a label reading away from its pin — the global flag on one, a plain label on the other. Connectivity is unchanged (the pass's netlist guard holds it) and `one_global_label.label_pairs` names the nets. What it does not reach: a net with a corner, a tee or a third pin; a pair that would cost anything (round-6 rp2040_min E_opus keeps 19 flags across wires for that reason); and wires whose flag stands clear once their neighbours became pairs, so a bus can end up part wires, part labels. `across_wires` still lists every flag that ships across a wire. `bus_label_pair.BUS_LABEL_PAIR = False` restores the old drawing. Since SR-2849 the same redraw is offered to a net of any shape (a corner, a tee, a third pin: every wire of the net out, a label on each pin tip, the flag on one), under the same trigger and the same free-only rule, with no two tips closer than 10.16 mm; `bus_label_pair.TIP_LABELS_ANY_SHAPE = False` turns that part off. It moved 3 of 120 census sheets and does not reach a nested staircase of feeders such as solar_charger_full's J8 pins 5..8, where labels on the tips cost as well — those nets keep their flag across the neighbouring wires (or, where the router could not wire them, their label pair).
- **A parallel run between two facing pin rows ships as a KiCad bus; several shapes of run do not (SR-3146).** Four or more two-pin nets drawn as straight horizontal wires on a 2.54 mm pitch between the same two parts (at least two on adjacent pins), the rows at most 25.4 mm apart, are redrawn on the shipped sheet as stub + plain net label + bus entry on each side of one `(bus …)` line with one **global** bus label (`sch_gd/bus_run.py`, ship-only; `bus_run.DRAW_BUS_RUNS = False` restores the wires; `result["bus_runs"]` names what was drawn). The members connect by name, not through the bus: kicad-cli 10 gives a net whose two stubs carry the same local label one net, the global bus label makes that net's name bare (`GPIO0`, not `/GPIO0`), and ERC's `net_not_bus_member` checks that each stub's name is a member (all three pinned in `tests/test_bus_run_3146.py`). One prefix and an integer each is a vector over the span (`GPIO[0..15]`; a pin of the row wired elsewhere leaves a hole in it — round-4 daq_node takes GPIO4/5 to I2C and ships `GPIO[0..15]` with 14 members — and the other labels standing in those rows are raised with the members); any other set of names is a group behind a `(bus_alias …)` named for the two parts (`{U1_J3}`), so the reader sees the member names on the stubs only. **Not drawn, and left as wires:** a vertical run (rows above one another); a run whose wires jog or tee, or with a third pin; rows further apart than 25.4 mm (that wants a routed bus, which this is not — round-6 rp2040_min E_opus's five QSPI nets, 66 mm apart, stay wires); a run whose member labels do not fit between the rows (each label must end 0.6 mm short of the bus line with 1.27 mm entries: about six characters at 15.24 mm); names with a space or a brace; power nets and cross-sheet nets; and any run whose redraw would add a LETHAL or HARD in either lens. The bus is always the full run between two parts: it is not split, routed around an obstacle or continued to a third part, and two runs never share a bus. The bus label goes above the run when that adds no LETHAL/HARD (it may graze a neighbour's value text: SOFT), else below only if nothing names it. **In the scorer** a bus line and its entries are facts on the pool, not obstacles (`sch/bus_ink.py`): a wire end on an entry that sits on a bus is connected, a wire across the bus line or an entry is SOFT `wire_across_bus`, a net label's text across one is HARD `label_over_bus`, and a `(justify … bottom)` label is modelled 0.87 mm above its anchor line (measured), which is what clears a member label of `label_struck_by_own_wire`. A reference / value text or a power glyph drawn over the bus line is not priced (the bus ends on its last entry so that it does not run into the next pin's glyph, but a glyph's rotated value text can still stand beside its end), and an entry with no wire on it is not reported. A member part the lock file moves back to a hand-edited position (SR-705) drags its stub ends and labels with it, as it does any wire: the nets stay connected by name, the stubs come out slanted and the bus is not redrawn around the part. The in-pipeline netlist check that guards the redraw is the in-process one; kicad-cli is consulted by `build_project`'s `netlist_partition` afterwards, not by the pass. Measured on rp2040_min E_opus (main a29df5cf): 19 → 4 flags across wires, global labels 53 → 38, eyeball lex (1,15,64,103) → (1,15,18,43), production (1,3,84,98) → (1,3,85,74), `netlist_partition` ok with no merged / split / renamed, board pad nets identical. None of the 101 corpus goldens carries a qualifying run.
- **A label printed into a part body stays printed there when no clear pose is near its pin (SR-2419, #26).** A pin-tip label whose outward side is taken (a rail glyph, a neighbour's label, a part placed in the pin column) reads back into its own part — `label_inside_body`, HARD — after the SR-2409 flip and the `label_repose` pass have both found no clear pose within 5.08 mm. solar_charger_full `sheet_p1` ships 8 of them on main 5aa5718f: four plain labels with another net's wire beside the pin tips (`Net-(C4-Pad2)`, `Net-(R2-Pad1)`, `Net-(R33-Pad2)`, a `+3V0` on a decap) and four global flags in crowded IC pin columns (`TPS25810_CHG_EN`, `TPS25810_CHG_HI_EN`, `BQ25622_QON`, `Net-(R1-Pad1)`): placement residuals, not label poses. It was 10 until #26: a label becomes a flag on the written file, after the flip and the re-pose have run, so `flag_body_clear` now moves a flag out of a body afterwards — turned at its pin, along its own wire, or on a new wire of at most two 5.08 mm legs — when that adds no LETHAL / HARD / SOFT in either lens and KiCad's nets keep their names and pins (`Net-(D4-Pad1)` and `BQ25622_STAT` move; production (0,21,103,73) → (0,18,103,73), eyeball (0,29,22,78) → (0,26,22,78)). For the four flags left, no place is clear within 30 mm of leader, straight or with one turn. `flag_body_clear.left` in the result names such nets; a flag on the free end of a wire is not moved. `one_global_label` used to make such a label the net's global flag whenever it came first in the file (one HARD either way, so the promotion was "free", and the flag covers twice the area); it now scores every promotion of such a net and, when another label's is exactly as cheap, puts the flag there (`one_global_label.in_body_scored` names the nets it looked at). Since round 4 (`IN_BODY_TAKES_SMALLEST`, default on) such a net takes its smallest summed lex outright, so a promotion that beats the pass's first-free pick is taken too. **That is a trade the lex makes, not a clean fix:** on `sheet_p1` (main 61509d7c) it removes the sheet's one `label_over_label` LETHAL — `Net-(D4-Pad1)`'s flag leaves the `+3V0` label by the LED — and the flag then overprints the same net's plain label at R27 (HARD, one name printed twice); `Net-(R1-Pad1)`'s flag leaves the BQ25622 and lies across C9 and a `+VSYS` label; `Net-(R33-Pad2)`'s sits over R33's `470`. Production (1,25,132,96) → (0,25,132,98), eyeball (1,36,36,96) → (0,35,35,98); the sheet then shipped 9 `label_inside_body` HARDs (6 flags, 209 → 168 mm²). A LETHAL removed for a HARD gained counts as an improvement under this rule (an older capture of the same sheet paid exactly that). The flag still stays in a body when every other place for it is lex-dearer. `IN_BODY_TAKES_SMALLEST = False` is SR-2960's of-equals rule; `in_body_promotion.IN_BODY_SCORES_ALL = False` restores first-free for every net.
- **An auto-named net may carry KiCad's name on the board, not the spec's (SR-2943, owner's decision: option 1).** A spec net called `Net-(J8-Pad5)` has a name nobody chose — the spec took it from KiCad's auto-naming of the source design. `one_global_label` gives every board-level net drawn only as wire one NEW global flag so the schematic's name equals the board's (SR-1797); for such a net the flag is a ~20 mm hex outline that says what the wire says. Since SR-2943, when that flag has **no free place** (every candidate, and the SR-2522 label pair, raises the pass's summed lex) it is not drawn: the wire stands alone, KiCad names the net by its own rule (`Net-(J8-Pin_5)`, `Net-(U1-NRST)`, `Net-(J1-D+-PadA6)`), and the emitted board takes that name — `pcb/auto_net_follow.py`, the last step of the board tail, renames the net in the `.kicad_pcb` (pads, copper, zones) and in any quoted occurrence in the build's own `.kicad_pro` / `.kicad_dru`. So `netlist_partition.ok` stays true with no `renamed` entry and `--schematic-parity` shows no `net_conflict`, **and the board's name for that net is no longer the spec's verbatim.** The result names every such net: `one_global_label.unflagged_auto_named` (`[{net, lex, was}]`, per sheet on a hierarchy), and `netlist_partition.auto_names_followed` = `schematic_sync.auto_names_followed` (`[{spec_net, board_net, schematic_net, pads}]`, absent when none). What does not change: a net with an author-chosen name always gets its flag, at whatever it costs, and is never renamed; an auto-named net whose flag has a free place still gets it; an auto-named net that already has labels (a label pair) is promoted as before; the flag also stays when the SR-3114 work bound cut the candidate search short or kicad-cli could not read the sheet. `one_global_label.UNFLAG_AUTO_NAMED = False` restores the flag everywhere. The board rule is read off the two files, not off the promotion report (a board net with an auto-name whose pads the schematic puts on ONE net of another auto-name that no other board net holds), so a rebuild over the first build's output and a `reuse_schematic=True` build give the same board; it also means a `single_sheet_global_labels=False` build follows its label-less auto-named wires (a `/NAME` path name is never followed). Measured on main 9bf4633d, the three corpus specs that carry `Net-(…)` names: `solar_charger_full` 11 nets followed (sheet_p1: 7 — J1's D+, D− and CC2, three of the four J8 feeders and the NRST net at C40; sheet_p2: 4 at J6), production lex sheet_p1 (0,21,137,100) → (0,21,134,83), eyeball (0,29,45,101) → (0,29,34,88); sheet_p2 (0,10,6,22) → (0,4,5,13), eyeball (0,12,16,22) → (0,5,11,13); `solar_charger_pd` 3 nets, (1,24,84,50) → (1,23,80,46); `solar_mcu_display` 5 nets. No LETHAL/HARD finding is new on any sheet (7 HARDs gone); ERC 0 errors and DRC by kind unchanged; blind judge (Opus, both orders, 4 moved drawings, 4 identical controls clean): head 2, ties 2, base 0. **Known consequences.** (1) Anything that takes the spec AND the built board and looks a net up on the board by the spec's name misses a followed net — `grade_route_layout` / `grade_layout_recipe` (`recipes/route_grader.py`, `pour_grader.py`), `route_feedback`, and caller-supplied net lists (`route_nets`, `must_cover_nets`) for `autoroute` / `dft_coverage`; map through `auto_names_followed` first (SR-3170 tracks teaching them to). Inside the build, the recipe stamps run before the rename and the SR-750 isolation emit proof reads the followed name. (2) A board-only build (`schematic=False`) with no schematic beside it has nothing to follow and keeps the spec's names, so for these nets it is not the board a full build writes (SR-1969's claim holds for every other net). (3) `follow_in_sidecars` replaces the quoted name as written; a net name containing a quote, a backslash or non-ASCII text is stored escaped in the `.kicad_pro` and would not be carried (no KiCad auto-name has one). (4) KiCad's auto-name depends on the sheet (which pin it picks), so a hand edit that rewires such a net can change its name on the next build's board. (5) The rule is all-or-nothing per net at the moment the pass reaches it: `Net-(J8-Pad8)`, the last of the four J8 feeders, finds a free place once the other three flags are gone and keeps its flag.
- **A net name cannot hold a line break (SR-3554).** KiCad 10.0.0 keeps a line feed or a carriage return in a label's *text* (a `global_label` or `label` written `"A\nB"` loads, and `kicad-cli sch upgrade --force` saves it back unchanged), and drops every one from the net *name* that label gives: `kicad-cli sch export netlist` names the net `AB`, and a label that is only a line break names `<NO NET>`. The board holds `A\nB` as written (SR-3518), so the two files would disagree on the name — `net_conflict` under `--schematic-parity` — and spec nets `"A\nB"` and `"AB"` would be one net. `build_project` therefore refuses such a name before it writes a file (`authoring/net_name_gate.py`: `NetNameRefusal`, an `EmitBlockRefusal` with gate `schematic_net_names`, each net and KiCad's name for it under `net_names`); a `schematic=False` build draws no label, builds, and says so in one warning. A tab, and a name that is only spaces or a tab, KiCad carries: those build as before with `netlist_partition.ok`.
- **A net name may not be empty or hold a character XML cannot hold (SR-3586).** KiCad 10.0.0 carries a vertical tab or form feed in a net name (the schematic loads, `kicad-cli sch export netlist --format kicadsexpr` names the net `"A<VT>B"`, the board loads and DRCs), but writes the character raw into every XML file it exports: the `kicadxml` netlist (`netlist_partition`, the fab DNP pass, the pin map) and the IPC-2581 board export are then not well-formed XML 1.0. An empty name gives KiCad no net at all: the label names `<NO NET>` and the board's pads sit on net `""`, which KiCad reads as no net. `build_project` refuses both before it writes a file, on every build including `schematic=False` (`net_name_gate.check_net_names`: `NetNameRefusal` with gate `net_names`, each net with its `reason` (`xml_illegal` / `empty`) and `codepoints` under `net_names`). The rule is XML 1.0's `Char` production: every C0 control except tab, LF and CR, lone surrogates, U+FFFE and U+FFFF (U+000B, U+000C, U+0001, U+001F, U+0000 tested; the rest by the rule). DEL, U+0085 and U+2028 are XML-legal and build with `netlist_partition.ok`. Part refs, values and sheet names are not checked for the same characters.
- **A lock rebuild that opens a spec net is refused, not repaired (SR-3656).** Lever selection vetoes a candidate that splits a spec net (SR-3446), but the lock passes run after it — the re-pose repair (`gd_bridge._gd_repair_reposed_wires`), `lock_wire_square` and `lock_rake_reroute` — and an open they left used to ship as a `netlist_partition.split` entry and a warning. Under `strict_net_merge` (default on for sch_gd) a checked `split` now refuses the build like a `merged` one (`emit_scans._refuse_partition_split`); `strict_net_merge=False` ships both as a report, and a schematic reused from disk is never refused. Nothing re-routes the open or falls back to an unmoved pose: the caller gets a `ValueError` naming the net and its pin groups, and must move the part elsewhere or pass `False`. Measured on main cab29422c: 257 `build_project` calls across the lock / edit-preservation tests and every test that reads `netlist_partition` (900 passed) shipped 0 splits; a hand-move census of 20 goldens (3 parts × 3 offsets, 131 rebuilds that built; 5 fixtures' specs did not resolve their footprints outside the golden harness and 4 rebuilds were refused by `strict_wire_on_pin`) shipped 1 split — lmr33630, C2 moved (-10.16, +5.08): VIN is [C1.1, U1.2, U1.3 | C2.1] — and 8 merges, which `strict_net_merge` already refused. The test suite had one more: `test_sheet_reuse_3275`'s oos_reroute C1 move (+7.62, +5.08) left J1 unwired, splitting +5V and GND. Both opens are repaired since SR-3659: `reattach_labels` no longer reads a label on a drag's slanted wire as off copper (it had moved lmr33630's only C2 VIN label off the diagonal), and `lock_pin_stitch` wires a pin back to its partner when a re-pose separates two stacked same-net pins (the placer stacks oos_reroute's J1 on C1, and the drag took the shared glyphs with C1). The same census after SR-3659: 0 splits, the same 8 merges, and only the lmr33630 C2 sheet changed of the 131 rebuilds. A split is judged by `compare_partition` over the pins kicad-cli names, so an unverified pin is never an open; `renamed` and `auto_names_followed` (SR-2943) are name findings and never refuse.
- **What the build's own checks do not see (#366).** Each report says when it did not look; none of them says the design is right.
  - `scans_unchecked` lists a sheet an emit-block scan could not parse or score, and a sheet this build wrote that is no longer in `out_dir`. A `strict_*` gate that is on refuses such a sheet only when this build wrote it: another `.kicad_sch` in `out_dir` (a stale or foreign file) is reported with `built: false` and a warning, and never refuses. A foreign sheet that *can* be read is still scanned and gated with the rest, as before.
  - `selection_unmeasured` counts the times lever selection asked for one of five counts and got none: a netlist (`partition`), visual shorts (`visual_short`), the LETHALs of the sheet about to ship (`ship_lethal`), wires on pins and bodies (`wire_family`), caption overlaps (`caption_overlap`). The pick still treats "not measured" as clean. Absent means those counts ran, not that every step of the selection did. A sheet kept or pinned from `<sheet>.kicad_mcp.reuse.json` ran no selection, so the count of the build that recorded it is not repeated.
  - `spec_check` on a `schematic=False` build leaves out the rules about the drawing (`spec_check.SHEET_ONLY_RULES`): no sheet is drawn for them to be about.
  - `schematic_erc` is KiCad's ERC of the delivered root sheet under the project's own severities. It does not refuse, and a clean ERC does not mean a legible sheet or the right nets (see `netlist_partition`).
  - `parts.polarity_suspect` judges LEDs only, on net names: an anode on ground, or a cathode on a supply, directly or through one two-pin resistor `R*` that is alone on the net. It is quiet wherever the names leave a doubt: a cathode that may be on a negative rail (`N12V`, `VCC-`, `VOFF`), a circuit with a negative rail and a cathode net that names no supply, an anode that may be on a higher rail (`24V`, `BOOST_OUT`, `LED+`), a net with an inductor or another diode on it. An LED reversed between two signal nets, or behind anything else, is not found. An inverting converter whose negative output is called just `VOUT` is read as positive. Only KiCad's single-LED symbols, a plain `Device:D` whose value or footprint says it is an LED, and a symbol the spec carries itself are judged: a reversed diode, TVS or Zener is not.
  - `parts.pinout_mismatch` compares a `U*` connector strip with a symbol of the installed libraries (`KICAD_SYMBOL_DIR` first, then KiCad's own) only when the value (or MPN) is that symbol's name up to a voltage or order-code suffix, the symbol is drawn for the same package by name (its own footprint or, when it has none, a footprint filter), every such symbol agrees, and ground and supply are crossed. A library file that cannot be read is skipped without a word. Silence usually means "not compared", not "right": of the 199 parts of the 216 dataset specs that are drawn as a strip and are no connector, 8 have a symbol to compare with.
  - The symbol rules (`parts.chip_as_connector`, `symbol_wrong_kind`, `symbol_wrong_polarity`, `anonymous_symbol`, `unpolarised_symbol`, `connector_as_chip`; `authoring/part_identity`) judge a part by what the spec and KiCad's own libraries say of it. A part number KiCad has no symbol for (`LM2662`, `BSH103`) is known only by its reference letters or the nets round it, so a chip like that gets the mild `strip_without_pin_names`. A replacement is offered only when package, pin numbers and nets all agree; that is no proof of the pinout, since nets named after nothing (`SIG`, `N1`) contradict nothing. A transistor pin nobody names stays `unknown`. A connector's `flow` is `unknown` when only passives share its nets and the nets are not called `VIN` or `VOUT`.
- **What the rule layout does not do yet (#366).** `authoring/rule_layout` draws a small single sheet by the owner's drafting rules. `build_project(sheet_layout="auto")`, the default, uses it where nothing the user fixed would be lost, and `result["sheet_layout"]` says which engine drew the sheet and why.
  - `auto` leaves a sheet to sch_gd when it has more than 25 parts (`MAX_PARTS`, the owner's decision), when a part carries `sch_at_mm` or `sch_rotation_deg`, when the spec has a `draw`, `clusters` or `synth_ic_symbols` block or a net with `net_style`, when `engine="sch_gd"`, `sch_gd_levers`, `lever_budget_seconds`, `stock_library_root` or `reuse_schematic="search"` is set (`reuse_schematic=True` keeps an unchanged sheet, whoever drew it, and draws a changed one as any other build does), when it wires a pin its symbol types `no_connect` (#620, reached only with `strict_net_merge=False`: a box would hide the open), on a hierarchy (the planner's own split of a flat spec into pages included), and on a sheet sch_gd drew before it left a mark in the lock (nobody can tell what was moved on it). `"rule"` lifts the part limit and nothing else. When any of the others hands a sheet to sch_gd under `"rule"`, or a check drops the rule-drawn one, `warnings` says `sheet_layout='rule' was not followed` with the reason (#1172). The legacy `at_mm` / `rotation_deg` place parts on the board; on the sheet they were only ever a seed of the search, so a small sheet that has them is drawn by rule and does not follow them.
  - A sheet ships only when KiCad's netlist is the spec's, its ERC has no error but those the circuit itself has (two outputs on one net; `circuit_erc.py`), no wire crosses a body or a foreign pin, KiCad's own plot has no text over text, and rules O1, O3, O4, O5, O11 and O12 hold. Anything else, an exception or the clock included, gives the sheet to sch_gd. The other rules are preferences: a miss ships and is listed in `sheet_layout.rules_missed`.
  - A ground that a plain output makes (the `AGND`, `GND` or `0V` of a rail splitter or of a follower), and that no pin reads as a supply, is a wire with its name, for KiCad would call a ground symbol there undriven. It does not matter whether the sheet has another ground. An output tied to a ground that a chip also has its ground pin on keeps the ground symbol. A follower's ground stays a wire even when a supply or ground pin takes it; KiCad then reports `power_pin_not_driven` at that pin, and the build calls it an error of the circuit.
  - The output of an amplifier and its own inverting input on one net are joined by a drawn wire and not by a name (rule O5), as are the output and the sense pin of a regulator when the net is no supply. The search keeps other wires off it as it does with a feedback through a part, and a wire that crosses it all the same is a miss of O3. On a supply net they may be joined by its supply symbol.
  - A chip whose supply pins the spec leaves open gets one warning that names the pins (`U1 has no supply: the spec wires neither pin 14 (VCC) nor pin 7 (GND)`), and the sheet ships. KiCad has the error `missing_power_pin` for it only when the supply pins are a unit of their own. On every other chip the sheet has a cross at each open pin, and KiCad is silent.
  - A rule-drawn result has no `lever_selection`, `layer2` or `one_global_label`: nothing was searched.
  - It also declines before that: a symbol that is not installed, a symbol that puts two pads of different nets on one point (KiCad's 16-pin USB-C receptacle with only half its VBUS pads in the spec), no arrangement without a hard fault, or no time left (120 s, or 40 % of what `build_budget_seconds` leaves).
  - **A net that stays on the sheet loses its spec name on the board.** Rule O12 allows no global label for it, so the board follows the sheet as under `single_sheet_global_labels="follow"` (#159): a name on the sheet is a local label, so `SENSE` becomes `/SENSE`, and `DRAIN` on a wire with no room for its name (the last pass writes the author's names only where they lie on nothing, and a supply gets its arrow) becomes KiCad's `Net-(D1-K)`. `netlist_partition.auto_names_followed` lists each one; look a net up on the board by `board_net`. The build record beside the board (`<name>.kicad_mcp.board.json`, `net_names`) keeps the list for the tools that take the spec and the board; `simulate`, `sweep_parameter`, `spice_tolerance` and `extract_spec` read it too, so a probe takes the spec's name and a sheet reads back as its spec. A tool that takes a board and a net name alone (`analyze_pdn`, `route_nets`) sees KiCad's names. `sheet_layout="search"` and `schematic=False` keep the spec's.
  - **Pinning a symbol changes the engine, and with it the board's net names.** `sch_at_mm` / `sch_rotation_deg` on one part give the sheet to sch_gd, which labels its nets with the spec's names, so the board gets `DRAIN` where the same spec without the pin had `Net-(D1-K)`. The copper does not move. Within one engine these keys leave the board byte for byte as it was (#404); ask for `sheet_layout="search"` from the start when the names must not change.
  - `reuse_schematic=True` keeps a rule-drawn sheet, hand edits included, while parts and nets are the same; a changed `at_mm` / `rotation_deg` moves the board alone and does not cost the sheet, whatever other option is set. Two things do cost it, and sch_gd then draws the sheet: a `sch_at_mm` / `sch_rotation_deg` in the spec, also one that repeats the legacy value, and naming that engine (`sheet_layout="search"` or `engine="sch_gd"`), also with an unchanged spec. The other way round nothing is redrawn: `sheet_layout="rule"` keeps an unchanged sheet of sch_gd. When parts or nets changed the rule layout draws the sheet again.
  - A part whose spec names no symbol gets a two-pin symbol (resistor, capacitor, inductor, diode, LED, ferrite bead, and `Device:D_TVS` for a value like `SMBJ5CA`) only when its footprint has the pads 1 and 2 and no other. Of a footprint nobody knows, only these two may be wired and the reference letter has to say such a part. A header in one row and a test point with one pad get KiCad's symbol. Everything else, a connector too, is a box with the pads of the footprint, or with the wired and declared ones when nobody knows it. sch_gd still draws an unnamed chip with pads 1 and 2 wired as a resistor. Name the symbol.
  - A chip on a header symbol is drawn with KiCad's own symbol only when the value names it and the pads agree with the nets, else as a box (`sheet_layout.substitutions`). The box hides open pads nobody names; they stay in the symbol, so the board keeps them.
  - In a box the known pins are sorted: inputs left, outputs right. A signal whose pin nobody explains keeps the side and the order it has in the part's own symbol only when its net runs to connectors alone, for then nothing on the sheet says where it belongs. With a two-pin part or another chip on the net, that neighbour decides the side. A chip given as a header strip keeps nothing, since the order of a strip says nothing about the chip. A breakout with many such signals still gets long wires round the box.
  - A part moved by hand on a rule-drawn sheet stays there (`sheet_layout.hand_placed`), and the wires go round it. On a bus, its pins get new wires to the bus, or names where the bus has no room there; names it then lies on are not moved out of its way. No new wire runs over the line of a pin or ends on a bus. A part put on another one ships with a warning. A place no wire can reach, off the 1.27 mm grid or with a pin on another part's, gives the whole sheet to sch_gd, which keeps the part and draws the rest its own way.
  - **A ground or a supply that nobody named gets a name on a rule-drawn sheet.** The pins decide: `Net-(U2-GND)` on ground pins is drawn as `GND` (as `GND_U2` when the sheet has a `GND` of its own), and a supply takes the name of its pin (`VCC`; `VIN` and `VOUT` at a regulator; `V+` where no pin has a fitting name). A pin's voltage (`5V`) is used only where the pin gives the supply or no other pin names it, and never against the battery or the regulator that feeds the net. An input (`VIN-`, `+TRIGGER`) names no rail. Between two supplies the common net is the ground and the negative rail is `V-`; that is seen from capacitors, batteries and connectors, so a split supply with none of them on its common net is taken for a single one, its negative rail as `GND`. `sheet_layout.renamed_nets` lists them, and the board follows (`auto_names_followed`, `why: "named_on_sheet"`). A name the pins contradict is not renamed but is not drawn as a ground either: `VSSA` that only reaches `AREF` and a capacitor. The roles come from the pin names, so a chip with pins `1`, `2`, `3` tells nothing, and its nets stay wires.
  - One rule says whether a net is a supply (`rule_layout/net_use.py`), and the spelling does not matter: `3V3`, `5V` and `V-` get a symbol as `+3V3` and `-5V` do. The symbol needs a PWR_FLAG where no pin gives the supply. KiCad calls a flag beside an `output`, `tri_state`, `open_collector` or `open_emitter` pin the error `pin_to_pin`, so where a module's symbol gives its `3V3` pin one of these types the net is a wire, with its name when it has one. When a supply pin takes that net as well there is no way round the error, and the sheet goes to sch_gd: call the pin `power_out` in the symbol.
  - What a name alone says of a net: `0V`, `0V0` and `0V_ISO` are grounds. `0V9` is a supply. A sign counts only before a voltage or a word such as `VBAT`, so `+IN` and `-FAULT` are signals, and so are `BIAS`, `AREF`, `VCAP` and `+3V3_PG`. `V+` and `V-` are supplies only where a chip takes its supply from the net or a battery or a regulator feeds it. A name with `GND` in it (`GND_HOST_SIDE`) is a ground when a ground pin or a power pin is on the net; between passives and connectors alone it is a signal. With a GPIO on it, it is a signal too, since the GPIO switches it. sch_gd does not read `0V` as a ground.
  - The steps before the layout proper (which symbol fits, which capacitor serves which pin) know the stated class or the name of a net. The layout itself also weighs its pins. So a net can be a supply on the sheet that the early steps took for a signal.
  - `sheet_layout.faults` counts the faults the counter knows (`rule_layout/counts.py`, `captions.FAULTS` for the texts). A zero is no proof that a sheet reads well. The width of a text comes from a table of KiCad's letters, not from a plot; a letter that is not in the table counts as an average one. Names inside a symbol, such as the names of its pins, are not looked at. A text of the symbol itself that reaches out of its body is, but not on a package of several units. A text may lie up to 0.1 mm (`TOUCH_NUMBER`) on the number of a pin before it counts. The cross of an open pin that touches a number is counted (`cross_on_number`) and does not cause another try: the cross goes one step out on a short wire, and where a wire of the sheet runs one step beside the pins there is no room for that. The boxes are a little larger than the letters: a `name_on_glyph` can be two names that only stand close. A symbol that draws no body, only pins, takes the room of its pins and their names. The name of a supply symbol can still be crossed by the wire of the pin one grid step beside it. A PWR_FLAG that finds no room on what is drawn of its net stands under the sheet on a stub with the net's name.
  - A right sheet whose texts lie on something is drawn again with more room, twice at most. The clock never costs the sheet there: past the deadline such a try takes the arrangement it has and only gives it more room, and when that takes too long the first sheet stays (`cut_short: "deadline"`). After a request to stop there is no such try. So a slow machine can ship a sheet with a text fault that a fast one mends.
  - **A plain crossing on such a sheet is SOFT in the reports, not LETHAL (#966, decided by the owner on 2026-12-27).** Plain: two wires of different nets cross, and nothing else is drawn within 0.5 mm of the point: no pin, dot, label, power symbol, caption, body, third wire, or box or pin of a sub-sheet (#1220). Anything else stays LETHAL. `score_schematic`, `describe_schematic_region`, `verify`, `design_review`, the edit tools' `lex_delta`, the build's `lethal_visual_short` / `lethal_wire_on_body` (as `plain_crossings`) and the eval grader follow it. The search, `refine_region` (its `lex`; `eyeball_lex` follows it), the `strict_visual_short` / `strict_wire_on_body` gates and `score_schematic` in Python (without `plain_crossing_soft`) still price every crossing LETHAL, so no drawing changed. Who drew it: a page from `compose_sheets` says so in its own header, and that goes before any lock beside it (#1164, #1220). For every other sheet the lock says it: a sheet copied without its lock, or built with `preserve_edits=False` where no lock was, reads LETHAL as before. So does a composed page that KiCad has saved again, because KiCad writes its own header.
  - **A tangled sheet gets names, also a small one.** When the wires of a signal cross many others, the search tries the sheet again with names on whole nets and keeps it when it costs less. Two chips with their pins in unlike orders are the usual case: a display with 20 signals to a module, 8 parts in all, had 268 crossings as wires and has 20 with names. A net on a feedback pin stays wired, a pull-up stays wired to a pin of its net, and a net with a made-up name (`Net-(U1-SW1)`) stays a wire: the owner wants separate wires there ("probably", 2026-12-24), except where more than two connectors share five or more of them: that is a bus. So another tangle of such nets keeps its crossings: a computer module with a display, a radio and a header has 90, and 10 with names in the spec. Name the nets in the spec to get names. Four cases still write a made-up name: a line that runs straight through a chip between a connector and another part has it on both sides, the two legs of a differential pair carry theirs on the wire, for the board looks them up, after a part was moved by hand a signal that no wire can reach any more is joined by its name, and so is a net whose wires came out wrong on the sheet (`report.joined_by_name`). A name needs room at each pin, so a wire or a no-connect mark can touch one. `report.joined_by_name` lists the nets.
  - **What gets a wire back, and what keeps its names.** On the finished sheet every net that names alone join is tried once more with wires (`rule_layout/rewire.py`). The nets between the same parts are wired together or not at all, when all their new wires cross two others at most and none is longer than 90 grid steps. When most nets of such a bundle are wired already, the rest may cross six others and be longer. A net that fits neither keeps its names, also on a small sheet, and its pull-up is wired to the nearest pin of the net when that crosses two others at most. Else rule O6 lists the pull-up. The wires cost crossings: a sheet can have more of them than with the names.
  - Eight or more like signals that somebody named have their names at their pins and no wire from part to part (rule O7, the owner's choice of 2026-12-25; `named_at_pins` in `rule_layout/buses.py`), and other named signals between the same parts go with them. A reader finds the other end by the name alone: nothing on the sheet leads there. A net that ends on a ground pin does not count towards the eight. A bus is drawn only for signals whose names KiCad made up, five or more that more than two connectors share. The spec has no key that asks for a bus; `sheet_layout="search"` still draws its own kind.
  - **O2 is met by a symbol at each group of parts.** A rail in several pieces is no miss any more; symbols inside one group are. What a group is, the drawing decides (`rule_layout/rail_groups.py`, written down in `experiments/rule_layout/OWNER_RULES.md`), and the distances in it are ours. It sees only what one straight wire could join: two symbols that a rail with a corner would join, or that stand on both sides of another wire, pass.
  - A net name with a slash (`P0/0`) is written on the board as it is, and KiCad's netlist of the sheet has `P0{slash}0` inside. `kicad-cli pcb drc --schematic-parity` then reports `net_conflict` on each pad, while `netlist_partition` compares the exported names, which have the slash back, and says `ok`. Both engines do this. Use a name without a slash.
  - A unit of a package that the spec wires no pin of and does not list by its number is not drawn (`sheet_layout.units_left_out`), its supply unit included. KiCad then reports `missing_unit` and, for supply pins, the error `missing_power_pin`; the sheet ships and KiCad's words are in `warnings`. Tie the inputs of a spare gate in the spec, and it is drawn.
  - A package with two or more gates in use or listed (a quad op-amp, a two-pole switch) is one body per unit, `U1A`, `U1B` (`rule_layout/bodies.py`). A pin the symbol gives to all of its units is drawn, and joined to its net, on every one of them. In the position lock such a gate is `U1#u2`. With one gate in use the supply pins stay on that gate, unless another package of the same symbol is drawn in units.
  - The owner's rules O16 to O20 (a clamp wired at its connector, the usual form of a crystal, supplies as symbols, a filter wired at its connector, no small steps) are checked by `experiments/rule_layout/owner_rules_support.py` on the finished sheet, not by the build. Channels of the same parts in the same roles are drawn alike, and a small group of parts on one pin is put near that pin, only where that costs no extra crossing; otherwise the shortest drawing stays. `Report.like` names each group found and says whether it is drawn alike.
  - Alike channels stand one below the other when nothing but rails joins them. Two channels that meet in a later gate are placed each on its own and may come out different.
  - A bridge of transistors (two or more half bridges) goes to sch_gd: the columns of the layout do not give the H a reader expects.
  - A diode pair (BAT54C as a power OR) is drawn, but KiCad's symbol does not say which pads are the anodes, so the connector of its output is not known to be one and can stand on the left.
  - Which chip a bypass capacitor serves is read from the spec (`decouples`, `purpose`), else shared out one per chip by reference order. Name it in the spec when it matters. The board follows the same answer (#1305, `authoring/decoupling.py`): `result["decoupling"]` has the `decouples` line of each undeclared capacitor and who chose it, `schematic` or the board `placer` (for a capacitor the rule names no chip for: a bulk one on a rail no chip of the sheet makes, or too few for the chips of a rail). Three blind spots: a sheet drawn by sch_gd goes by sch_gd's own choice and can show an undeclared capacitor at another chip; a layout recipe keeps its own companions (`board_used` says so); and a bulk capacitor on a regulated rail goes to the regulator's output, also where it was meant for the load.
  - O10 is never tested (a spec does not say which parts form a module), and "met" means the test in `rules.py` passed, not that a reader likes the sheet.
- **`isolated_pin_label` is a warning, not an error.** Single-pad nets (VIN, GND, etc.) produce this. ERC passes; the warning is correct — the reviewer should verify those external connections are intentional.
- **Unused IC pins need `(no_connect …)` markers.** KiCad's `pin_not_connected` ERC fires as an *error* (not warning) on every pin without a wire or label. For multi-pin ICs where the spec only wires a subset of pins, the emitter now places a `(no_connect (at x y) (uuid …))` on every pin not in a net. The marker also hides a pin the spec FORGOT, so ERC cannot find it; since #854 `check_spec` does. `pins_not_in_spec` lists every pin marked without a word in the spec, and an open supply pin is a finding: `structure.supply_pin_unwired` (error: typed `power_in`, on a part that is in at least one net; a part in no net at all is `structure.part_in_no_net`, a warning, and the build is not refused for it, it warns "has no supply"; with `"unwired": "why"` on the part both are a waiver instead, #1301, and a part that says so and is in a net is refused), `structure.supply_pin_doubtful` (warning: on a connector, a thermal pad beside a wired ground, or a supply's name on a `passive` pin), `structure.pin_not_in_spec` (warning: a part of 2 pins, a connector of up to 4). A pin left open on purpose goes in the part's `"no_connect": {"12": "why"}`; that is read by the check and by the build's refusal of an open supply pin, is not drawn, and is not recovered by `extract_spec` (nor is `unwired`). A spec with either reads `verdict: pass_with_waivers` in `check_spec`, which lists them in `waivers`; a pin listed without a reason is waived too, a blank `unwired` is not. KiCad knows neither: a package of several units that is left out of every net still gives its ERC error `missing_power_pin`, which the build reports. `verify` has the same finding on any schematic (`bring_up.checks.open_supply_pins`), where the reason is not known, so a declared pin is still named there. `build_project` refuses `supply_pin_unwired` before the search (the doubtful ones are warnings); `strict_supply_pins=False` and a `schematic=False` build warn instead, and `strict_net_merge` has no say in it (#1187). A pin let through that way still gets the no-connect mark, so ERC stays silent about it: the warning, the `spec_check` error, `verify`'s `open_supply_pins` and the command's exit code 1 are what say it.
- **A PWR_FLAG hides a rail nothing feeds (#854).** The emitter flags every net with a `power_in` pin and no `power_out` pin, so ERC never reports `power_pin_not_driven`. `build_project` lists them in `pwr_flags` (`external_pin: null` = no connector, battery or test point on it, or for a supply only ones marked `"power_role": "load"`, #1298). `check_spec` gives `netplan.rail_without_source` (error) when nothing on the net could be a source: a capacitor, a power or signal input, a resistor of 1 kΩ or more and a port of the chip itself are none; everything else, a part with no symbol included, is taken for one. It is `netplan.rail_source_unknown` (warning) when no connector carries a supply or ground (a block of a design), or when the chip has another supply that is fed (`VR_ANA`, `VDDCR`: the output of a regulator inside the chip, typed `power_in` by the library). So a second supply pin on a misspelt rail is only a warning. `"driven_external": true` on the net settles it. The build only warns of either: what can feed a net is a judgement, and a block of a design is built without its supply on purpose. The `silkrein` command ends with exit code 1 on a build whose spec has an error that did not refuse it.
- **Multi-unit symbols emit one `(symbol …)` per placed unit, sharing the Reference.** A dual op-amp (LM358) splits its pins across KiCad *units*: gate A = unit 1 (pins 1,2,3), gate B = unit 2 (5,6,7), shared V± supply = unit 3 (4,8). Each placed unit is its own `(symbol …)` block carrying the SAME `(property "Reference" "U1")` + `(unit N)` + only that unit's `(pin "N" (uuid …))` entries; KiCad ties them into one component by matching Reference. The emitter is unit-aware via `PartSpec.unit` (default 1 → byte-identical for single-unit parts). Listing a pin that doesn't belong to the emitted unit yields a phantom node; conversely all units share the same lib-local origin, so a `(no_connect)` for an *unplaced* unit's pin lands ON a placed sibling pin (`no_connect_connected`) — NC only the pins of units you actually emit.
- **Derived (`extends`) symbols must be FLATTENED into the embedded `(lib_symbols)`, not left as `(extends …)`.** LM358 is `(extends "LM2904")` with no body/pins of its own. KiCad resolves the inheritance when loading a *library*, but does NOT reliably re-resolve an `(extends …)` carried in a *sheet's* embedded lib_symbols — a placed instance then renders with no pins and nothing connects (empirically: `LM2904` placed directly connects; `LM358` via embedded extends does not, even with the parent also embedded). The catalog materialises the parent's drawing/pins under the child's name (renaming `LM2904_u_s` → `LM358_u_s`, dropping `extends`) so the block is self-contained. **Consequence:** the flattened symbol differs from KiCad's stock library entry, so ERC reports advisory `lib_symbol_mismatch` (one per instance) — harmless, the tradeoff for connectivity.
- **One gate of a dual op-amp leaves `missing_unit` + `missing_input_pin` warnings.** Placing only gate A + the supply unit (not gate B) is legal but ERC flags the unplaced/unused gate. Clear them by also placing gate B with its inputs tied off (a voltage-follower termination) — out of scope for the V± supply fix.

### Known 4b-1 limitations

- **~~Grid placement only~~ — SUPERSEDED (historical, 4b-1).** Placement is sch_gd's (motif solver + lever selection, `sch_gd` lane); this note is kept as the record of where it started. Parts laid out in one column sorted by ref. Works for ≤10 parts; chaos for anything bigger. Force-directed + functional grouping arrive in 4b-2.
- **~~Labels-only connectivity~~ — SUPERSEDED (historical, 4b-1).** sch_gd draws wires between pins and labels only where a wire does not fit; wire defects are scored by `score_schematic` / `diagnose`. No wires drawn between connected pins; every pin gets a stub wire + label, and ERC infers connectivity from matching label names. This is electrically complete but visually noisy and doesn't look like a hand-drawn schematic. Wire routing is 4b-2.
- **~~Two-pin passives only~~ — SUPERSEDED (historical, 4b-1).** Pin positions are read from each lib_symbol's own pin definitions (multi-pin ICs, multi-unit parts — see the multi-unit entries above). The pin-position resolver hardcodes `Device:R`'s layout (pin 1 at local (0, 3.81), pin 2 at (0, -3.81)). Any other symbol will splice into lib_symbols cleanly but pin-position lookup will fail. Need a per-symbol lookup table (or parse the lib_symbol's own pin definitions) for multi-pin support.
- **Schematic and PCB coordinates are independent (still true, by design).** The board takes a part's `at_mm` / `rotation_deg` unless `pcb_at_mm` / `pcb_rotation_deg` is given, but sch_gd places the schematic and the board placer (SR-1794) the board, so a hand move on one does not move the other. Original note: `build_project` emits both but they don't share placement. 4b-2 will align them so moving R1 in the sch moves R1 in the pcb.
- **~~No power symbols~~ — SUPERSEDED (historical, 4b-1).** Power nets get `power:` glyphs plus PWR_FLAG since 4b-2 (see the 4b-2 facts). VIN/GND should arguably be `power:GND` / `power:VCC` symbols in the schematic, not bare labels. Adds the `(power global)` classification and lets ERC drive-detect them correctly. Ship in 4b-2.
- **~~No hierarchical sheets~~ — SUPERSEDED (historical, 4b-1).** `build_project` emits sub-sheets (`sub_sheets`, hierarchical ports — next entry). All parts in one flat sheet. For anything beyond ~20 parts this looks terrible. 4b-3 introduces one child sheet per classified subsystem.
- **Port direction is per sheet since #155 (`sch/port_direction.py`), and KiCad
  does not check it.** A cross-sheet net's port takes, in this order: a
  per-sheet `"direction": {"mcu": "out", "sensor": "in"}`; the `driver`'s sheet
  (`output` there, `input` elsewhere); the one-value `"direction": "out"`,
  which is still the SAME shape on every sheet; for a hierarchical net with no
  direction, the pin types (one sheet holds every output pin, every other sheet
  an input pin, nothing bidirectional); else `bidirectional`.
  `sub_sheets[*].pin_sources` says which rule spoke. Pin types rarely decide
  for MCU buses — a GPIO is `bidirectional` in the stock libraries — so I2C or
  SPI from an MCU needs the mapping or a `driver`. KiCad 10.0.0's ERC accepts
  a sheet pin whose shape differs from its hierarchical label's and an `input`
  port on the driving sheet alike (measured, every severity on): a clean ERC
  says nothing about the directions drawn. Global nets with no direction are
  not derived and stay `bidirectional`.
- **No edit preservation.** 4b-1 / 4b-2 regen overwrote everything; 4b-4 adds the sidecar `.kicad_mcp.lock.json` and preserves manually-moved part positions across rebuilds (see the 4b-4 section below).
- **`build_project` multi-unit placement (spec path) — DONE (SR-229).** A
  multi-unit part is spec'd as one entry PER UNIT sharing a ref, each with an
  explicit distinct `unit`; `parse_spec` accepts the group (and stays loud on
  genuine duplicates: missing/repeated units, contradictory
  footprint/value/symbol). `build_sch` keys placement/net/lock state by a
  per-instance alias `<ref>#u<unit>` (`_expand_multi_unit_instances`) and
  restores the real shared Reference at emission; net nodes are re-pointed at
  the unit that owns the pin (`SymbolCatalog.pin_unit`). `build_pcb` collapses
  the group to exactly ONE footprint (lowest-unit entry = deterministic
  source of truth). ERC round-trip on the three SR-226 banked goldens runs
  through `build_project` with zero errors —
  tests/test_build_project_multiunit.py. Both sheet engines place the units
  one by one, also on a sheet of a hierarchy; units of one part on different
  sheets are refused. A `decouples` on such a part may name a pin (`"U1.8"`,
  #1176) or only the part: the bare `"U1"` means its supply pin, as on a part of
  one unit (#1303). The board and both sheet engines put the capacitor at the
  chip it names, at the unit that has the pin (#1255). The last passes over a
  search-engine sheet find a pin on the unit that draws it, and its supply
  pins on every unit (#1173; before, one of them could cut such a pin off its
  net). A pass that cannot place every pin leaves the sheet as it is. Two of
  them skip units: wires between two chips are not drawn as a bus, and a label
  turned the wrong way on a unit is not turned back. Human edits to a
  multi-unit instance's position are lock-stable but cannot be re-detected from
  the sheet (all instances carry the same Reference, so `extract_part_positions`
  is ambiguous). Reference/Value text anchors use the whole-symbol bbox (not
  per-unit) — cosmetic on tall banked units.
- **The real-estate sheet planner decides with the legacy `Cluster.pack`
  dims, not sch_gd's layout (SR-2407).** `cluster_sheet_planner.plan_sheet_assignments`
  runs after the subsystem partitioner on every build and splits a sheet when
  the legacy `Cluster.pack` / `place_in_slot_grid` probe of its clusters does
  not shelf-pack onto `_paper_budget` (A4 up to 25 parts, 30 mm margins,
  `DENSITY_FACTOR`). sch_gd never sees those dims: it lays the page out itself
  and escalates its paper after the layout (`paper="auto"`), so the planner's
  "overflow" is a density proxy, not a fit failure — and sizing it on sch_gd's
  own packing would cost a sch_gd layout per sheet before the partition is
  known (94 min split / 15.3 h unsplit on rp2040_min, SR-2389). The proxy is
  kept because its one measured effect is wanted (blind Opus preferred the
  planner's pages to sch_gd's unsplit 10–11-part page 2–0–2,
  `experiments/authoring_ab_1792/RESULTS_MULTISHEET_2389.md` set B), so an
  authored multi-sheet partition is still split within each authored sheet by
  default; `auto_split=False` keeps it whole, at the unbudgeted lever
  selector's price (15.3 h on rp2040_min against 94 min split). The planner
  can still emit a 1-part page (rp2040_min's J2), and that is measured, not
  overlooked: a three-part floor folding the remainder into its best-bonded
  neighbour LOST to the unfloored pages on both sheets it changed (blind Opus
  both orders, 0/2/2, controls clean) because sch_gd crowds the fuller page.
  `auto_split.pages` lists every page's `part_count` + `refs` + the authored
  sheet it came `from`, so a small page is visible without a render. Sizing
  the split on sch_gd's own overflow signal is SR-2460.
- **A build has no default time limit, and `build_status` reports between candidate
  builds only (#498).** The 15-part STM32G030 board of #498 takes 16–19 min on
  4 cores; nearly all of it is the lever search. The status tool says where a
  running build is, but one candidate on a pin-dense sheet can take a minute or more, and
  nothing is reported inside it (`last_update_seconds_ago`). `counts.limit` is the work
  bound, not an estimate: most searches end far below it, and there is no time-left
  figure because none could be trusted. Cancelling the MCP call does not stop the build:
  it runs on to its end, writes its files, and its status reads `client_cancelled`.
  `stop_build` (#619) does end one early, at its next check between candidate builds.
  Measured on that board, request to result: 46 s asked at 25 s, 199 s at 240 s, 212 s at
  480 s, 39 s at 930 s, against 1,247 s unstopped. The sheet graded as the unstopped one
  each time. `best_so_far` is judged in the search's own frame: the picks it held at 240 s
  and 480 s short two nets as drawn, so the build refused them and wrote the repaired
  default sheet instead, which is most of the 200 s. `best_so_far.ship_checked` (#669) is
  false until the sheet as drawn has been read, which happens once, at the end: during the
  search it is always false. `refused` / `replaced` say what that check turned down.
  It reaches a build of the same server and one of another process that shares the
  `out_dir`; a direct library call of `build_project` has no status record and cannot be
  asked. On a hierarchy the sheets not searched yet ship unselected.
  A status file from another machine or container cannot be checked for a live process
  (`process_alive: null`). A build refused while its spec is read leaves no
  status file: only the server that ran it can answer for it.
  `lever_selection.stopped_early` names the searches that ended on their own trial limit
  (lane shifts, combs, fallback checks), a lane search that did not run, lanes found
  but left off the shipped sheet (#1326),
  candidates that failed to build, and sheets the last guard could not finish or measure
  (`finished_sheet_not_measured`, `shipped_sheet_not_measured`, one row per lever combo and lens). A row of a lane search names the lever combo it searched
  (`candidate`), which need not be the one that shipped. It does not cover the small fixed trial counts
  inside one build's repair passes (a caption walk, a label re-pose, a trunk de-strike):
  what those leave is scored like any other defect.
- **A `build_budget_seconds` that is short for the board buys the repaired default sheet,
  not a better pick (#669).** The search holds back the time of the last repair, and of the
  ship checks a pick with levers needs. A small budget therefore ends the search early and
  can return well inside its budget; `build_budget.repair` reports the repair.
- **A `build_budget_seconds` ends the passes over the written sheet too, and what it
  cannot end is one build of a sheet (#768).** A sheet above the selector's size gate
  (30 parts) is built once, with no search to stop, and `trunk_destrike` then scores
  the whole sheet per trial, each trial running one whole one-global-label promotion.
  Nothing there read the deadline: on a loaded machine a 56-part root sheet built in
  70 s and spent 285 s in those passes (budget 150 s, build 390 s); two 30-part sheets
  spent 352 s there (budget 120 s, build 459 s). Those two stages now stop at the
  deadline on the sheet that is written (`build_budget.stopped` names them): the
  destrike keeps the conversions it had accepted, and each remaining promoted net takes
  its first label choice unscored (`one_global_label.clock_cut`), still held to KiCad's
  netlist of the sheet. The same builds: 143 s, and 104 s. A frame the search judges is
  never cut this way, so no memo depends on the clock. Still not bounded: one build of a
  sheet (70 s above) and the other passes inside it; every sheet of a hierarchy costs at
  least one, deadline or not. `build_budget.longest_unchecked` is the longest stretch
  that ran with no check and the sheet it was on, and an overrun's warning quotes it.
  A sheet cut this way can be one a strict gate refuses: complex_hierarchy at 120 s
  ships two sheets with a LETHAL wire-on-pin that the full destrike happened to remove
  (at 459 s). The refusal then carries `build_budget`, and a larger budget is the way
  out. A `stop_build` request does not end these passes yet.
- **A build under `build_budget_seconds` is served no finished answer of an earlier build
  in the same process (#941).** The lever pick, the rescue's and the lane search's are
  memoised per spec; a budgeted build used to read them, so a second build in one server
  shipped the full search's pick where a fresh process ships what its budget reaches, and
  reported it as the best found so far. It now searches again. The memos of single builds
  still serve it, so it is faster than a first build and can get further before its
  deadline (a hierarchy of two small sheets: 10 s, was 6-7 s with the memo, 15-16 s cold).
  An unchanged sheet rebuilt into the same directory is still reused, budget or not, and
  `schematic_reuse` says so. `lever_budget_seconds` still reads a finished rescue.
- **`lever_budget_seconds` is measured seconds, so a budgeted schematic is not
  reproducible (SR-3277).** The budget used to be converted once into a number of
  candidates from a part-count model, which kept a budgeted build a pure
  function of the spec and was wrong by 2-4x on a pin-dense sheet (a 120 s
  budget ran 342-492 s on the panel's 21-part / 106-pin sheet). It is now
  metered by `sch_gd/lever_budget.SearchBudget`: a candidate is priced at the
  slowest plain pass this search has measured (a connected-pin model before the
  first), and the search stops when one more would cross the budget. Two
  budgeted builds of one spec can therefore stop at different candidates and
  emit different sheets, on a loaded box against a quiet one or on a warm server
  against a cold one. A build with no budget reads no clock and is unchanged.
  What the budget does not cover: the build that is written after the search
  (about two passes: the emitted build and its ship rebuild), and the rescue
  ladder, which gets the passes the leftover seconds buy as a count and is not
  timed rung by rung. On a multi-sheet build the budget is per sub-sheet, and a
  sub-sheet whose budget was too small to search says so only in its own
  `sub_sheets[i].lever_selection` (the top-level warning is single-sheet).
  `connection_aware_orient` candidates are still priced by SR-816's part-count
  multiple of a plain pass, which over-prices them on small sheets (4 orient
  passes of the 9-part 555 took 2.6 s each against 20 s priced), so a tight
  budget leaves them out. Predicted against measured:
  `experiments/lever_budget_3277/RESULTS.md`.
- **The default floorplan has limits of its own (#162).** It needs a board size, places the
  front only, and is the default up to 100 parts; it does not read `subsystem`, a
  `role` other than `connector` and `edge_connector`, or a net's `driver`. A part with an
  `edge` and a `pcb_rotation_deg` but no position sends the board to the cascade. On a board
  much larger than its parts it gathers them in one corner.
- **The cascade clusters by `subsystem`, then `role`; by function only on
  request (#162).** It places the boards the floorplan does not. A spec that tags `role` and `sheet` but no `subsystem` gets
  one block of resistors and one of decouplers, and a spec with no tags gets one
  `misc` block: a pull-up or an LED's resistor lands wherever the pack puts it,
  and a `decouples` cap past 3 mm is a `decouplers_far` warning only. Two
  opt-in `placement_prefs` keys change that, cascade arm only:
  `group_by: "function"` (cluster by `subsystem` / `sheet`, else by
  connectivity; groups ordered along the power flow; a two-pin part seated at
  the hub pin its non-rail net reaches; `placement.function_groups`) and
  `reseat_decouplers: true` (a far cap moved to the nearest legal pose inside
  the bound, or `placement.decoupler_reseat.blocked` names what is in the way;
  nothing else is moved to make room, a cap is never seated on a mounting hole or in
  a rule area that bars footprints (#1251; where one takes the last seat inside the
  bound, the cap goes to the nearest one past it), and never inside the
  escape ring the pin-order seating kept round its hub, so a ringed hub's caps
  stay far and are reported blocked by the ring, #221; nor in the lane in
  front of another pin, 1.5 mm outward from a perimeter pad of a part with
  three or more pads, so a cap at a fine-pitch row often has no pose and is
  reported blocked by `<ref>'s pin escape`). The re-seat does
  not run on the `placement="global"` arm. They are not defaults: on a spec with no
  `sheet` / `subsystem` the inferred groups make a larger board (one rectangle
  per group, `inter_cluster_gap_mm` apart), connectors are put on their edges
  without regard to the group they serve, a second part on an already-served
  pin stays in the pack, and no routed comparison has been run for the
  grouping. The re-seat is not one because it has not passed the routed layout
  guard (#162). Taking the nearest legal pose with no regard for the
  neighbouring pins' escape failed on two of four boards (rp2040_min 3 -> 17
  unconnected, daq_node 10 -> 14). With the lanes daq_node reads 10 -> 4 and
  afe4ch loses its one DRC error, but rp2040_min reads 3 -> 9 and rs485_node
  trades its open pour pad for a starved thermal (the #324 defect). That guard
  cannot resolve a placement change on rp2040_min: the base board with one
  resistor at the far end nudged 0.5 mm reads 7, twice. The re-seat helps
  least where the caps are densest: of 54 far caps on the five measured
  boards 27 are re-seated, and 14 of the 27 left are at the two 0.4 mm
  QFN-56s, whose pad rows leave no pose clear of a lane.
- **Spec `annotations` use a PAGE-ABSOLUTE `at_mm`, on BOTH engines (SR-685).**
  A free-text callout is emitted at the sheet coordinate the spec names — it
  does not follow "the circuit", because neither placer honours the spec's part
  `at_mm` (both re-place), so there is no spec-frame relation to the circuit to
  preserve. Under `engine="sch_gd"` this is more visible: the emitter *centers*
  the content on the page (`serialize._center_translation`) and picks the paper
  from content extent, so the same `at_mm` sits somewhere different relative to
  the circuit than under `engine="legacy"`. The anchor is collision-shifted off
  part bodies / power glyphs / net labels / subsystem titles (bounded 10 mm
  detour, then warn-and-emit), and an anchor past the page edge warns — but
  placing a caption *next to* a specific part still means rendering the sheet,
  looking, and iterating the coordinate. Reference/Value field text is not in
  the obstacle set on either engine, so a caption forced into the circuit can
  graze a value string; `build_project`'s caption pass then moves the value away
  from it where there is room (`place_captions`).
  Since #1006 `at_mm` may be left out. The note then stands beside the parts that
  `about: ["R1", "Q1"]` lists, or under the drawing when it lists none. The search
  engine puts it under those parts, further down until it is off what is drawn, and
  so does the rule layout with a framed note or one with a size or turn of its own;
  only for a plain note does the rule layout look for the nearest free place. Where the
  page ends first, both take the nearest free place on it; the page is not made larger.
  When `build_project` draws several sheets, a note goes to the sheets with parts it is
  `about`, one on the whole circuit to the first, and one with only an `at_mm` to every
  sheet. `compose_sheets` draws no annotations; its warning `notes_not_drawn` names them.
- **A net's visible `purpose` reads back only from the search engine's old text form
  (#1006).** The rule layout lists the nets with `show_purpose` in a table "Signals", one
  for each block on a sheet of `compose_sheets`.
  `extract_spec` reads their `purpose` from the hidden property as before, but not
  `show_purpose`, and it returns the texts of the table as `annotations`. sch_gd still
  draws no visible purpose.
- **`engine="sch_gd"` emitted no `(title_block …)` and no `annotations` at all
  before SR-685** — `parse_spec` built both, `serialize()` never took them, and
  `build_project` returned `ok: true`. Fixed by forwarding
  `CircuitSpec.metadata` / `.annotations` from `_build_sch_via_sch_gd`; the
  corpus/golden emit deliberately does NOT pass them, which is what keeps the
  emit goldens byte-identical.
- **The root page of a build with `net_style: "hierarchical"` nets (#153,
  `sch/root_wires.py`).** Sheets that share a net face each other: up to four
  sheets sit in one row, each sheet pin is on the box edge that faces the net's
  other sheets, and the boxes leave spec order when another order draws fewer
  wire segments (`root_sheet.reordered`). What is left:
  - **The name flag stays.** Each hierarchical net still carries one
    `global_label` on the root (SR-1997), now hung on a stub beside its wire
    rather than on a sheet pin. KiCad names a net that has only sheet pins and
    hierarchical labels by sheet path (`/sheet_a/SIG_AB`); the board carries
    the bare spec name, so without the flag every pad of the net is a
    `net_conflict` under `--schematic-parity`. `bare_sheet_local_net_names=False`
    draws no flag and reports the names as `renamed`.
  - Two sheets in one column (five sheets or more) are joined by a C-shaped
    wire on one side of both; a sheet two columns from a net's trunk reaches it
    over a band above row 0. `root_sheet.wire_crossings` lists every crossing
    that remains, `root_sheet.flags_on_wire` the nets whose flag found no free
    place and sits on its wire.
  - More than six authored sheets are not reordered (720 orders are tried at
    most), and a sheet never gets two pins for one net.

### Schematic pins (`sch_at_mm` / `sch_rotation_deg`, #405)

- **A pin is held at the end, and seeded before.** The pinned parts start at their pins
  on every sheet and ride the solve as one rigid body (the `draw` block's `place`
  machinery), block packing is skipped when pins sit in two blocks, and they are put
  back on their pins after the page centring. Any part a later pass still moved is
  re-posed by the lock-file re-pose path (`_gd_apply_lock_pins` plus its wire repair),
  and every pin is read back off the written `.kicad_sch`. `pipeline_drift_mm` in
  `schematic_pins` says how far the layout had moved each one before that.
- **A motif that would move a pinned part is withdrawn, not adapted.** Its parts stay
  where the solver had them and its nets are routed generically, and the motif is named
  in `schematic_pins.motifs_withdrawn`. A motif does not yet adopt a pin as its anchor
  and draw the rest around it. Measured: pinning every part of afe4ch at its own
  as-written pose withdraws 9 motifs (8 `rc_lowpass`, 1 `opamp_noninverting`), because
  later passes had moved their parts off the motif's own pose; the generic router then
  splits 4 nets and the build refuses with `pose_unroutable`. Pinning only the ICs and
  connectors, or only rotations, withdraws fewer and builds.
- **A fully pinned sheet is not the as-written sheet.** Wires and labels are routed
  again around the pins, and the movers that would have tidied a passive leave a pinned
  one alone, so a sheet pinned from its own build can score differently (ch340g:
  production lex (0, 0, 18, 7) as written, (0, 2, 17, 8) fully pinned).
- **Lever selection scores candidates before the re-pose.** A candidate is chosen on
  the sheet the pipeline drew; parts it moved off a pin are put back afterwards.
- **#397's open is not fixed, only reported honestly.** Pinning afe4ch's U2, U3, J1 and J2
  at their own as-written poses perturbs the layout enough to reopen `AIN2_F`
  (`[C3.1, R5.2, U1.5 | D3.3]`, the #397 shape) on a net no pin touches; the build
  refuses with `net_split`, not `pose_unroutable`. The same 23 rotations as #397,
  written as `sch_rotation_deg`, build with the net intact (the motifs that would turn
  a pinned passive are withdrawn).
- **A multi-unit part is pinned per unit (#716).** List the ref once per unit, each entry
  with its `unit` and its own `sch_at_mm` / `sch_rotation_deg`; the result names the pins
  `U1#u1`, `U1#u2`. A unit without a key is placed by the engine. On a part listed once, a
  `sch_at_mm` pins the lowest unit only, and the build says so. Two units may share a pose
  only when no pin of one lands on a pin of the other (an op-amp's supply unit drawn on a
  gate); every other overlap is `pose_conflict`, judged on the unit's own drawing, or on
  the span of its pins when nothing is drawn (a supply unit).
  Measured on afe4ch with its quad op-amp: all 46 bodies pinned at the engine's own poses,
  and the 9 IC and connector bodies alone, both build with every pin kept and the netlist
  exact; moving three of the five units 25.4 mm down opened a net on a unit nobody moved
  (the #397 shape), which the build refuses.
- **Legacy `at_mm` / `rotation_deg` do not hold a symbol, and the build warns when the sheet
  did not keep them (#716).** The warning is one line: how many parts, and the `sch_*` key to
  write (#828); `schematic_overrides` lists each part's asked and drawn pose. What counts as
  kept is that list's rule: the position after the one shift that keeps
  the most parts of the sheet. A sheet with a single `at_mm` is therefore never warned about.
- **The frame is the pins'.** The sheet is emitted in the translation that puts the
  position pins on their coordinates and is never re-centred; content past the A4
  page escalates the paper. A sheet with only rotation pins is centred as before.
- **`check_spec` forecasts part of the refusals (#403).** `schematic.pose_invalid`,
  `pose_conflict`, `pose_off_sheet` and `motif_not_applicable` come from the build's own
  checks and carry its `code`. A pin without `sch_rotation_deg` may be turned by the engine:
  a refusal at its present rotation that another one avoids is `schematic.pose_doubtful`, a
  warning, and one that only another rotation would cause is not reported.
  `net_split`, `net_merged` and `pose_unroutable` need the emitted sheet and are not
  forecast, so a clean check does not promise that a pinned sheet can be wired.

## Phase 4b-4 edit-preserving regeneration

### Confirmed behavior

- **Reference property is a stable key.** Top-level `(symbol ...)` instances in a `.kicad_sch` always carry `(property "Reference" "R1" ...)`. Power-symbol instances use `#PWR_...` refs; filtering those out gives us "real" parts with no false positives.
- **`(at X Y R)` inside an instance block is the connection anchor.** The same coordinate appears as the second element of the instance body regardless of rotation — i.e. moving a part means rewriting this one line. Properties / pins inside the block *don't* auto-follow on raw text edits (they keep absolute coords), but KiCad's own regeneration fixes them up — our test simulates a drag via line edit and observed this.
- **Locked positions emitted verbatim survive a `kicad-cli sch erc` run with 0 errors.** ERC has no opinion about grid alignment; any reasonable coord works. The 2.54 mm placement grid is a cosmetic convention, not a constraint.
- **`_place_parts` is stable when all refs are pinned.** The F-R loop still runs (pinned refs exert forces on each other, net-effect nothing because we skip absorption), the snap/offset pass short-circuits, and the output matches the input. No-op rebuild is byte-identical on the sch.

### Known limitations

- **Schematic-only merge; the board is guarded, not merged (#251).** The `.kicad_pcb` is still re-emitted from the spec on every run — no pcb-side lock, so hand placement and routing do not carry into the new board. What changed in #251 is that they are no longer destroyed silently: every build records the SHA-256 of the `.kicad_pcb`, the `.kicad_pro` and (when it wrote one) the `.kicad_dru` it left in `<project>.kicad_mcp.board.json`, and the next build compares the files on disk with that record before writing anything. A file that differs — or one the record does not list — is handled by `on_board_edited`: `"backup"` (default) copies it to `<file>.<YYYYmmdd-HHMMSS>.bak`, rebuilds, and names it in `board_preserved` and `warnings`; `"refuse"` raises `BoardEditedError` before any file of the bundle is written; `"overwrite"` replaces it and still warns. A backup the build turned out not to need (a hand-made `.kicad_dru` this build did not write) is removed again. Under `"backup"` the `.kicad_pro` and `.kicad_dru` of an edited board are copied with it under the same stamp, when this build changes them, even if they are no edits (#1299; `kept_with` names the board): a board sync renames a net in all three, and the board put back alone would be under rules that name the net as the spec does. A rule file this build leaves as it was gets no copy, so after a later build that changes it, a restored board is under the newer rules. Blind spots: with no record at all (a project built before #251, or a deleted sidecar) only a board carrying tracks (`segment` / `arc`) counts as edited, so a hand placement with no copper on such a project is still replaced without a backup; a build that stops half way (#895) notes the hash of each file before it writes it, so the next build tells its files from an edit, but a file cut short in the middle of one write still reads as edited; and KiCad can rewrite `.kicad_pro` when it saves or closes a project, so opening the project in KiCad may be enough to back that file up on the next build. Merging placement and copper into the rebuilt board is still open.
- **The power map of `compose_sheets` names no source for a supply that two connectors share over a fuse, a transistor or a switch, unless a name (`VIN`, `+5V_OUT`) or the spec says which one is the input (#1159, #1252, #1298).** `"power_role": "input"` or `"load"` on the connector says it, and outweighs the names. Any other value is refused. The mark is for the whole connector: where a regulator makes the supply, a pin of an `input` that also has another supply is taken for an output. `check_spec` no longer counts a connector marked `load` as what may feed a rail, and warns (`parts.power_role_ignored`) where the marked part is no connector, battery or test point. `role: "power_in"` is a placement hint and is not read here. `extract_spec` does not recover the mark.
- **`compose_sheets` and `sync_board_to_schematic(in_place=True)` keep that record true (#1162).** Both rewrite a board file after the build, and the next build used to back it up as an edit by hand. Each now notes the hash it leaves, when the file it replaced was as recorded; an edit made before it stays an edit. A sync does so only when every sheet still has the hash its tool noted (`<project>.kicad_mcp.sheets.json`, `<sheet>.kicad_mcp.reuse.json`). After a sheet was edited, by hand or by a tool such as `rename_net`, the board carries a change the spec does not have, so the next build still backs it up. The same holds for a sheet no hash is kept of: a rule-drawn one, and the root of a searched hierarchy. Routing, and every other tool that writes the board in place, still counts as an edit.
- **Power symbols / PWR_FLAG / wires / labels are re-derived each run.** Only part positions are locked. If a reviewer relocates a GND symbol for readability it gets overwritten. Intentional — power plumbing follows the consumer pin, so locking it separately would fight the emitter's logic. Consequence: reviewer edits to wires or labels also don't survive. Neither does a Reference / Value text moved by hand, and `drawn_edits` lists labels, glyphs and wires only.
- **Lock key is component reference, not UUID.** Renaming `R1 → R99` in the spec is treated as "remove R1, add R99" and R99 runs through the placer fresh. UUID-keyed tracking would fix this but would need the agent to pass stable UUIDs through the spec; reference-keyed is simpler, human-readable in the JSON, and matches how humans discuss circuits.
- **Position hash quantizes to 0.1 µm.** `position_hash("114.3000/55.8800/180.0")` uses 4-decimal-place mm + 1-decimal-place deg. Stable against float rounding noise; a reviewer who moves a part by ≤ 0.1 µm would be ignored (not a real-world concern but worth recording).
- **Orientation-flip heuristic (GND below centroid) is suppressed whenever anything is pinned.** First-build runs the flip; subsequent runs with preserved parts honor whatever Y order is already locked. Correct for single-domain designs; once mixed domains exist (some pinned, some not), new parts won't trigger a re-flip around the pinned ones. Acceptable — the heuristic was a first-build nicety, not a guarantee.
- **The `_move_part_in_sch` test helper only rewrites `(at …)`**, not the property positions that live inside the same instance. Real KiCad drag moves those too. The result: `_edited.png` shows R1's labels stuck at the old position (artifact of the simulation), while `_after.png` shows the rebuild correctly reconstructs property coords from the preserved `(at …)`. Cosmetic — the functional thing (R1's electrical anchor) moves and stays moved.

## Circuit edits on an existing schematic (SR-2583)

`add_part` / `remove_part` / `connect_pins` (`schematic_circuit_edit.py`) change
the netlist of a `.kicad_sch` the tools did not write.

### Why in place and not extract → rebuild

Measured for SR-2583 (the numbers and method are in the decision comment on
that issue). The 4b-8 round trip (`extract_multi_sheet_spec` → `build_project`)
preserves the CIRCUIT and none of the DRAWING:

| fixture (hand-drawn) | parts | pose kept | pose kept up to one translation | wires | labels | power glyphs |
|---|---|---|---|---|---|---|
| ams1117 | 3 | 0/3 | 1/3 | 0/6 | 0/2 | 0/4 |
| bq25622_charger | 10 | 0/10 | 1/10 | 0/29 | 0/14 | 0/12 |
| adp5052 | 34 | 0/34 | 3/34 | 0/68 | 0/46 | 0/29 |

sch_gd places and routes from the netlist; the extractor's `at_mm` fed
`honor_spec_positions`, a legacy-emitter knob. Text notes and graphics are not
in the spec at all. On solar_charger the default rebuild is refused outright
(`UnregisteredFootprintError` on `RVC0020A`). The same inventory after in-place
edits on solar_charger (add + wire + label on one sheet, remove on the other):
every symbol, wire, label, glyph, text and graphic the edits did not name
survives, 789 of 793 top-level items byte-identical (the 4 are the removed part,
its wire and its two junction dots), at 4–7 s per edit including both kicad-cli
runs.

### Confirmed behavior

- **The file is spliced, never re-serialized.** `schematic_splice.Doc` locates
  every top-level item as a byte span; an edit deletes whole spans and inserts
  freshly written items before `sheet_instances` / `embedded_fonts`. Every
  other byte is the user's — an untouched symbol, wire or label is
  byte-identical, and add → connect → remove returns the original file
  (asserted on `solar_charger`, wire and label variants, LF and CRLF).
  `move_symbol` / `rotate_symbol` / `mirror_symbol` do NOT have this property:
  they re-dump the whole tree (`dumps_kicad`), which is fine on an emitted sheet
  and a whole-file diff on a hand-drawn one.
- **The netlist gate is an expectation, not "unchanged".** Each op states the
  partition it means to produce (add: only new single-part nets; remove: the old
  partition minus the part's pins; connect: exactly the two named nets merged)
  and is written only when kicad-cli's netlist of the edited project is that.
- **A wire must stop at the first copper of its target net.** Routed to the
  target pin's tip, the solar_charger R38.1 → R16.2 wire laid 24 mm on top of
  the wire already hanging from R16.2; KiCad merges the overlap silently and
  `remove_part` then left two `unconnected_wire_endpoint` stubs.
  `schematic_circuit_route._trim` cuts the route at first contact.
- **A new symbol needs its sheet's instance path.** `(instances (project NAME
  (path "/root-uuid/sheet-uuid" (reference …))))` is derived from the project's
  sheet tree (`schematic_circuit_hier.hierarchy_of`) and matches what KiCad wrote
  for the sheet's own symbols.
- **`solar_charger/eink_touch_display.kicad_sch` is an orphan**: it sits in the
  project folder but the root draws only two sheets, so kicad-cli's ERC and
  netlist never read it (and `extract_multi_sheet_spec` returns 115 parts
  without it). Edits to such a sheet are refused by name — they cannot be
  verified.

### Known limitations

- **One sheet file per call.** A ref on another sheet, a hierarchical sheet
  symbol named as a part, a sheet drawn more than once (`add_part` would need one
  reference per instance) and an orphan sheet are refused by name, not handled.
  Cross-sheet nets are made with a label on each side (`connect_pins(net=…)`);
  a NEW hierarchical label (which needs a sheet pin in the parent) is not offered.
- **A routed wire is electrically clean, not necessarily pretty.** The router
  keeps off symbol bodies and other nets' wires, but not off free text or
  another part's pin shafts: on solar_charger the R38.2 → GND wire runs through
  the "Holes to solder in battery connector" note and across J3's (same-net)
  pin lines. `lex_delta` prices it; `render_schematic` shows it. Use
  `mode="label"` or `net=` where a wire would be long.
- **`remove_part` keeps what it cannot prove is the part's own.** A wire that
  also serves a junction or another pin stays, so removing a connector can
  leave a dangling wire end (`unconnected_wire_endpoint` in `erc_delta.added`,
  seen removing J1). A junction dot left joining fewer than three things IS
  removed, including a hand-placed redundant one.
- **A symbol embedded from the KiCad 10 stock libraries carries KiCad 10
  syntax** into a sheet whose `(version …)` may be older (solar_charger is
  20250114 / KiCad 9). kicad-cli 10 reads the result; KiCad 9 was not tried.
- **Multi-unit parts:** `add_part` places one unit (`unit=`); the rest are
  reported in `warnings` and by ERC. Old-style hidden power pins that join a
  global net by name trip the `add_part` gate (the part touched a net that is
  not its own) — refused, not handled.
- **The project-wide ref scan includes orphan sheets**, so an auto-assigned ref
  skips numbers that only a stale, undrawn file still holds (conservative).

### `rename_net` (SR-2603)

`schematic_rename_net.py` (+ `schematic_rename_project.py`, `schematic_rename_verify.py`).
A net's name rides on every item that names it, so a rename is a multi-file edit:

- **Carriers are coupled by NAME, walked over (sheet, local net) nodes.** Local
  and hierarchical labels of one sheet join by name (`NetModel`); a global label
  pulls every same-named global label on every sheet the root reaches; a
  hierarchical label pulls the same-named pin on every sheet symbol drawing its
  file, and a sheet pin pulls the child's hierarchical labels. Only carriers
  whose text is the net's own name are rewritten — an alias label of another
  name on the same wire stays.
- **Only name tokens change**, so a rename and its inverse return every file
  byte-identical (asserted on solar_charger local + global and on
  two_stage_divider's `/MID`, which crosses both sheet pins).
- **Stage, verify, write.** All touched sheets are substituted together into one
  project copy; kicad-cli's netlist must have the same pin partition, exactly the
  asked-for names changed (pin-set keys AND the name multiset, since two nets
  with the same pins would share a key), else nothing is written. The write
  goes through temp files and `os.replace`, restoring the originals if a swap
  fails mid-way.
- **ERC delta pairs renamed violations.** A violation that merely carries the
  label ("Global Label 'X'") is read back under the old name before the diff.
- Measured on solar_charger: 0.7–5 s per rename (both kicad-cli sides; the
  rename back hits the oracle cache for its before side). ERC 60 → 60 on every
  rename; `sync_board_to_schematic` then renames the board net whole
  (`nets_renamed`, 3 pads) with `net_names.renamed == []`.

Known limitations:

- **Power nets need `power=True` (SR-2659, `schematic_rename_power.py`).** A power
  net's name is the `Value` of every glyph of the rail and is global, so every
  glyph on every reached sheet changes (a reused sheet's glyphs once — one global
  net). With a stock `power:<new>` the glyph's `lib_id` and `Value` are rewritten
  and `power:<new>` is embedded (library-qualified, from the stock library) in
  each touched sheet that lacks it; with none, the glyph keeps its symbol and only
  its `Value` changes (`power_swap.mode` = `swap` / `value`). Measured on
  solar_charger `+3V0` → `+3V3`: 24 glyphs on 2 sheets, netlist 38 pins renamed
  and nothing else, ERC 60 → 60 by type under both the box config and an empty
  `KICAD_CONFIG_HOME`, rename back byte-identical, board sync 38 pads with
  `net_names.renamed == []`.
  - **A vacated lib symbol is dropped only if it is byte-for-byte the stock entry
    this tool writes**; the user's own `power:<old>` entry stays, unused (KiCad
    ignores it), and is reported under `kept_unused`. That is what makes the
    round trip byte-identical (the issue expected it would not be).
  - Each glyph's `Description` property (and the instance-level copy of the
    lib's text, "…global label with name \"+3V0\"") is NOT rewritten.
  - Ground-class rails (`GND*`, `Earth`, `Chassis`, `VSS`, `0V`) on either side
    need `allow_ground=True` as well; an existing target is a merge (refused);
    `PWR_FLAG` glyphs are wired, not named, and are never touched, and the edit
    is refused if `power_pin_not_driven` grows.
  - Glyphs on an orphan sheet (solar_charger's `eink_touch_display`) are not
    renamed: kicad-cli never reads that file, so the rename cannot be verified
    there.
- **An auto-named net is refused** with the `connect_pins(net=…)` call that would
  name it; `rename_net` never adds a label.
- **A label in a sheet file drawn more than once** names the net in every
  instance; `scope="net"` refuses, `scope="all_instances"` renames all (gated:
  every renamed net must be `<prefix><old>` → `<prefix><new>`).
- **solar_charger has no hierarchical labels or sheet pins**, so the
  hierarchical acceptance runs on `examples/phase_4b_3/two_stage_divider`.
- New names containing `/`, tabs or newlines are refused (KiCad escapes them
  as `{slash}` etc.; not handled).

## Board ← schematic sync (`sync_board_to_schematic`, SR-2582)

### What works

- **Names and fields, not geometry.** Every pad gets the net name KiCad's netlist of the schematic gives its pin; missing symbol fields are added (the SR-1797 pass) and `Value`, `Datasheet`, `Description` and already-mirrored fields are rewritten. Both board net dialects (SR-1931): the emitter's `(net N "name")` table and KiCad 10's table-less `(net "name")`.
- **A whole-net rename carries its copper.** A board net whose every pad the schematic knows moved to ONE schematic net is renamed (or merged into that net when the board already has it); tracks, vias and zones follow. Measured on solar_charger with `BQ25622_PG` renamed across both sub-sheets: 4 `net_conflict` → 0, no violation or unconnected item came or went.
- **It is not a no-op on solar_charger as checked in**: 115 footprints lack the symbol's (empty) `Manufacturer` field, `U1`'s Value differs, and once the fields exist KiCad compares the other field values (104 `Field … differs` items, `Description` among them, if only the missing fields are added). One sync takes parity from 121 items to 5; the second is byte-identical.

### Known limitations

- **No footprint is placed, swapped or deleted.** A schematic part with pins and no footprint refuses the sync (`missing_footprint`, by reference); a footprint the schematic does not have (`extra_footprints`; one marked `board_only`, KiCad's "not in schematic", as the build's mounting holes, fiducials and test pads are, is not listed) and a part whose schematic footprint differs from the board's (`footprint_mismatch`) are reported and left alone. Placing a new part is `build_project`'s job.
- **Anything but a whole-net move changes pads only.** A split, or one pad moved to another net, re-nets the pad and leaves the copper on its old net — KiCad's own update does the same. `drc_delta` is where the resulting shorts and opens are; the tool warns and does not re-route.
- **Zone fills are not rewritten.** The DRC delta refills zones in memory on both sides, so the verdict is honest; the written file keeps the old fill polygons until the next refill.
- **Rules for several nets do not follow a renamed one (#1161).** What names one net follows it: its net class pattern, its assignment, its declared constraints and the `NetName` tests of the custom rules (`rules_carried`). A wildcard or a regular expression is left as written, and the tool names the net it no longer covers. Merged nets carry nothing: the net that stays keeps its class, with a warning when the two differ. A rule file that stood beside `out_pcb` before the sync is not touched.
- **`Do not populate` / exclude-from-BOM attributes are not synced** (4 `footprint_symbol_mismatch` items remain on solar_charger).
- **Matching is by reference.** A board KiCad linked by symbol path (`(sheetname …)` on the footprint) is checked: a reference the schematic now has on another sheet refuses (`sheet_mismatch`). An emitted board carries no such link, so there a re-annotated schematic is matched by whatever references it now has.
- **Auto net names are re-escaped the way KiCad stores them** — `Net-(J4-SWCLK/TCK)` in the XML netlist is `Net-(J4-SWCLK{slash}TCK)` on the board, like the `unconnected-(…)` form SR-1974 handles. A `/` in a user-written label is a sheet separator and is left alone.
- **The DRC delta is measured in a staged copy** (board + sheet hierarchy + the board's `.kicad_pro` / `.kicad_dru`), so a dry run can be graded and nothing — not even kicad-cli's `.kicad_prl` — is left beside the user's files. A sheet file outside the root sheet's directory cannot be staged: the sync refuses (`unverifiable`) rather than write a board it could not grade; `verify=False` is the explicit opt-out. A board with no `.kicad_pro` to take rules from gets the usual `detached_board` refusal (SR-2410), also before anything is written.

## Phase 4b-2 legible layout

### Confirmed KiCad 10 facts

- **`power_pin_not_driven` fires on any `power_in` pin without a `power_out` driver in the net.** `power:GND` / `power:VCC` / etc. all have `power_in` pins. Solo they look driver-less. KiCad's standard pattern: add a `power:PWR_FLAG` (pin type `power_out`) somewhere on the net. We place one per power net at a 5.08mm offset from the first consumer with a short wire connecting them.
- **`(power global)` does NOT auto-drive the net.** I assumed placing any `(power global)` symbol would satisfy ERC — it doesn't. That flag just makes the net name globally scoped (same `GND` across all sheets is one net); it doesn't contribute a power_out pin. The PWR_FLAG pattern is still required.
- **A `bidirectional` strap pin on a flagged net: the ERC pin matrix is per project and per pin TYPE (SR-3262).** KiCad warns `pin_to_pin` on `bidirectional` × `power_out`, and a PWR_FLAG is `power_out`, so a sensor's SDO / AD0 tied to GND warned against the emitter's own flag. `build_project` now writes `erc.pin_map` with that one pair set to ok and lists the pins in `erc_flag_straps`. It does so only when no `bidirectional` pin shares a net with a part's `power_out` (a strap on a regulator's output keeps KiCad's default matrix, and the warning, for the whole project). Blind spots: the decision is taken from the spec at build time, so a pin added later with `add_part` / `connect_pins` is judged under the matrix already in the `.kicad_pro`; `tri_state` × `power_out` (an error in KiCad's default) is not touched; and `emit_fixed` / `build_sch` callers that write their own `.kicad_pro` through `build_pro` get the default matrix unless they pass `erc_pin_map`.
- **BOOT, COMP and SS pins are `passive`, and ERC does not judge a passive pin (#743).** `check_support_pins` does, and `build_project` puts a visible `CHECK U1 pin 7 (BOOT): …` beside the part, plus a hidden `${ERC_WARNING …}` that KiCad's ERC repeats; `support_pins` in the result lists the same findings. It tests that the external part is there and where it goes, never its value. A pin is recognised by its name, and only on a part that also has a switch-node or feedback pin; a combined name (`SS/TR`, `COMP/EN`) is not judged. A generated symbol records the reason in `MCP_PinRoles`, `unknown` included; an unknown purpose is always reported, as nothing on the sheet can settle it. A soft-start pin left open is let through when the spec gives it a net of its own, or the sheet a no-connect flag. The build flags every pin a spec leaves out, so `verify` sees that flag where only the build saw the omission. The note is written by a build: `add_part`, `connect_pins` and `reuse_schematic=True` neither add nor remove one, so after fixing the wiring by hand, delete it or rebuild.
- **Pin orientation convention for power symbols:** `power:GND` arrow points DOWN with rotation 0°; `power:VCC` / rails point UP with rotation 0° (we emit them with rot 180° to get the arrow pointing into the consumer).

### Known 4b-2 limitations

- **~~Force-directed placement is orientation-agnostic~~ — SUPERSEDED (historical, 4b-2).** sch_gd's motif poses replaced the force-directed placer; rail-up / ground-down is still checked by eye on every build (CLAUDE.md, authoring step 3). Original note: Parts land wherever springs settle; no "VIN at top, GND at bottom" heuristic yet. Voltage divider renders R1 below R2 about half the time. Fixable with a post-pass that re-sorts parts by "distance to GND power symbol" on the Y axis, but that's 4b-3 territory.
- **~~L-router is obstacle-unaware~~ — SUPERSEDED (historical, 4b-2).** sch_gd routes wires with an obstacle-aware A* (`authoring/trace_solver/astar_router.py`) and scores any wire left through a body or across a foreign net as a defect (`score_schematic` / `diagnose`). Original note: Drawn wires are straight Manhattan L-shapes. They can cross symbol bodies, other wires, labels. Acceptable on <10-part schematics; breaks down at density. Proper pathfinding (A* with symbol-bbox obstacles) is a future slice.
- **PWR_FLAG per-net, not per-pad.** Works when each power net has ≤5 consumers; becomes visually cluttered with many consumers. Real designs typically have ONE PWR_FLAG in the whole project, near the regulator. Our pattern is safe but noisy.
- **Net-name regex for power is pattern-matched, not intent-based.** A net literally named `VCC_ALT_SENSE` won't match (only exact `VCC` does). Tunable via the `POWER_SYMBOLS` dict but there's no smart detection (like "any name starting with `+` followed by a voltage"). Good enough for most design conventions.
- **Drawn wires land at the pin TIP.** If a footprint pin moves (e.g. after symbol-library update), wire endpoints don't follow — next regen fixes it, but manually-edited schematics may have stale wire endpoints. Phase 4b-4's edit-preservation will handle.
- **Schematic-PCB placement still uncorrelated (still true, by design)** — see the matching 4b-1 entry. Original note: sch and pcb are both emitted from the same spec but their (x, y) coords are computed independently. A part moved in one doesn't move in the other. Merge happens in 4b-3 or later.
- **Rendered pictures depend a little on the PDF engine.** `render_schematic` / `render_pcb` pipe through `kicad-cli export pdf`, then convert with `pdftoppm` (poppler) where it is installed and with `pypdfium2` where it is not (#950). The two draw edges differently, so compare pictures pixel by pixel only when one engine made both; `pdf_engine` in the `render_schematic` result names it. SVG alternative exists (`kicad-cli sch export svg`) but we use PDF since `sips` / `pdftoppm` are ubiquitous.
- **`_require_ipc` test helper now also checks board-is-open.** IPC-running-but-no-board-loaded (common state when the user closes a project) previously caused 26 test failures; it now skips cleanly with a specific reason.
- **The eyeball report's `composition` block is report-only, and its detectors are heuristics (#158).** `score_schematic(lens="eyeball")` attaches eight counts — `caption_far_from_part`, `decoupler_detached`, `pullup_detached`, `flow_reversed`, `label_where_wire_fits` (`sch/composition_report.py`), `label_over_supply_name` (#1165, `sch/label_over_supply_name.py`) and, on a sheet with a bus, `text_or_glyph_over_bus` and `bus_entry_without_wire` (#73, `sch/bus_ink.py`) — that are in no tier and never move `lex`; nothing selects, refines, floors or rescues on them. They read drawn wire, so a part joined to its net by a label or rail glyph is "detached" however correct the netlist. What they do not know: a decoupler or connector is taken from the spec (`decouples`, `role`) or, without one, guessed from `C*` / `U*` / `J*` reference prefixes and net names; a pull is any two-pin `R*` between a power-glyph net and a labelled net (an LED's series resistor on a label counts); a regulator is a part of at most 8 pins with a `power_in` and a `power_out` pin, so a PMIC, a module or a regulator whose symbol types its output `passive` is not seen and `flow_reversed` examines very little (2 items over the 101 goldens); a net of four or more pins is never read by `label_where_wire_fits`; plain, global and hierarchical labels of one text are treated as one net. **Human drawings trip them too:** over 114 sheets of KiCad's demo projects (inferred) 24 % of decouplers and 22 % of pulls are detached — a decoupler bank on rail glyphs is a convention — against 55 % and 60 % on the emit goldens, and 0 of 28 and 0 of 12 on the 18 `hand_wired` references. `label_over_supply_name` is a true overprint and still in no tier: the scorer prices the arrow of a supply symbol against a label and not its name, so `lex` and `verify` say nothing about one. A flag is read as pointed at both ends, so a name under the corner of a flat end is not found. So the counts separate the emitter from a careful hand drawing, but none is a defect list. The 18 `hand_wired` sheets are the only human reference in the repository: the 43 `good_placement.kicad_sch` beside them are generated output (the scaffold project's sheet next to a hand-placed board) and the census counts them as such — 66 % of their decouplers and 48 % of their pulls are detached, like the goldens. `scripts/composition_census.py` reproduces the numbers and labels each group's population. The detectors stay report-only until a blind-judge round and a human ballot back a tier for one of them; neither has been run (`experiments/authoring_ab_1792/RESULTS_SALIENCE_3584.md` is what happened when a ruler was trusted first).

---

## IPC API reliability

### Confirmed behaviors

- `api.enable_server: true` in `~/Library/Preferences/kicad/<ver>/kicad_common.json`
  is the enablement flag. GUI path exists but is inconsistent across versions;
  direct JSON edit is reliable.
- The relevant Editor (PCB Editor for `get_board`, Schematic Editor for
  schematic ops) must be *open*, not just the launcher. Otherwise the
  handler for `GetOpenDocuments` is absent and calls fail with
  "no handler available for request of type ...".

### Known flakes

- **"KiCad is busy and cannot respond to API requests right now."** Hit
  during testing when running IPC calls while a modal dialog was open
  in the PCB Editor — common when an external process (kicad-cli, our
  pcbnew subprocess) touches a file KiCad has open and KiCad puts up a
  "file changed, reload?" prompt. No programmatic recovery — user has to
  dismiss the dialog. We should consider: (a) retry-with-backoff for
  transient busies, (b) an explicit "dismiss modals" helper if kipy ever
  exposes one, (c) document that the agent should run `ipc.check()`
  before any mutation and surface a clear "please attend to KiCad" error
  if the server isn't responsive.
- **`board.document.project.path` is the file KiCad *actually* has open**,
  not always the path the user thinks. If two copies of the same project
  exist on disk (different folders), IPC mutations target whichever one
  KiCad opened. Worth surfacing in `ipc.check()` output.

---

## CLI wrapper

### Confirmed behaviors

- `kicad-cli pcb drc --format json` has a stable shape:
  `{schema, coordinate_units, date, kicad_version, schematic_parity,
    source, violations, unconnected_items}`.
- `kicad-cli sch erc --format json` wraps violations per sheet:
  `{..., sheets: [{violations: [...]}]}`. Differs from DRC's flat
  `violations` — callers parsing ERC must walk sheets.
- `--exit-code-violations` is NOT set by default in our wrapper — the
  returncode only signals that the command *ran*, not that the design is
  clean. Agents should check the parsed report counts, not rc.
- **`pcb drc` resolves design rules by SAME-STEM sidecar, and falls back to
  built-in defaults in silence (SR-1202).** `<board>.kicad_pro` (netclasses,
  clearances, severities) and `<board>.kicad_dru` (custom rules) must sit next
  to the board *under its own stem*; a differently-named `.kicad_pro` in the
  same directory is ignored (MEASURED). With none, KiCad grades the board at
  its built-in 0.2 mm default clearance and reports violations the board never
  asked for — no warning, no marker in the JSON. Measured on `main@a93ab25c`,
  `--severity-error`, each gold in place vs copied alone to a bare dir:
  bq25622 **0 → 19** phantom `clearance`, tps61235 **0 → 4**, max38641
  **0 → 39**. The magnitude scales with how far the board's real rules sit
  from KiCad's, so the most carefully tuned boards look worst. ⇒ **Never call
  `kicad-cli pcb drc` directly.** `kicad_mcp.drc.run_drc` (which
  `KiCadCli.drc` / `.refill_zones` delegate to) stages the sidecars for a
  board that has been copied somewhere, and REFUSES rather than grade a board
  whose rules it cannot find; `allow_builtin_rules=True` is the declared
  opt-in. Same caveat for `--refill-zones`: the fill geometry comes from the
  netclass clearances, so filling under the defaults voids sub-default copper.
- **KiCad takes a `.kicad_pro` it cannot read for an empty one, and so do some readers
  here (#1046).** A file cut in half, empty, not an object, or with a `NaN` in it: the
  `usb_uart` board has 0 violations with its project and 68 (57 errors) beside such a file,
  rc 0, no message. Every DRC surface now refuses it (`error: "unreadable_project"`, the
  `detached_board` shape), `ensure_project_file` does not overwrite it, and the net facts
  the spec declared (`describe_project`, the PDN rail voltages) and the isolation net
  classes raise with the file's name. The test is Python's JSON reader, which is stricter
  than KiCad's in two places: a project with `//` comments or NUL bytes after its end loads
  in KiCad and is refused here. A project of `{}` is readable and holds no rules: KiCad's
  defaults apply and nothing says so.
  **Still silent** on an unreadable project, read one by one:
  - *ERC severities read on their own*: `project_lowered_checks` / the ignored-check lists
    see no severity the project set. (ERC itself refuses since #1061.)
  - *Records and quotes*: `fab_stackup.recorded_decision` (no stackup decision), quoting's
    minimum spacing (left out), `run_record`'s rules hash (that of an empty project).
  - *Net classes*: `diff_pair_coupling.nets_by_pair_class`, `add_copper_thieving`'s classes,
    `panel_project` (the panel gets no project; its DRC then refuses it),
    `dru_load.unmatched_names` (class names not checked), `route_verdict`'s routed-width
    check (it stays off; `checked: false`, no reason), `isolation_dsn` (the router gets no isolation
    rule), the openEMS board export's pour clearances.
  - *A KiCad or built-in default in the project's place*: `pad_holes.read_hole_floors`,
    the IFA edge clearance, `rf_frontend_ground.via_rule`, the hot-loop clearance, and in
    the router the hole-to-hole, neck-down, pour-confirm and fan-out figures. `autoroute`
    refuses such a board first; the other callers do not all run a DRC.
- **`pcb drc` cannot see a short between pad-less copper (SR-3375).** KiCad's
  connectivity pass takes the net of every track, via and netted copper
  graphic from the PADS of the copper it is joined to. A piece of copper whose
  connected cluster holds no pad of its own net is given the net of whatever
  it touches *before* the rule checks run, so the two items read as one net
  and nothing is reported — no `shorting_items`, no `clearance`, no
  `unconnected_items`. It is not a severity: our generated `.kicad_pro` sets
  only `lib_footprint_issues`, `silk_over_copper` and `hole_to_hole`, and
  forcing `shorting_items` / `clearance` / `tracks_crossing` (and seven more)
  to `error` changes nothing. MEASURED on kicad-cli 10.0.0, minimal two-net
  boards under the generic fab project, as stored and with `--refill-zones`
  (identical). The subject is a netted `gr_poly` of net A; "bare" = neither
  net has a pad, "anchored" = each net has a pad joined to its copper:

  | other item, net B | bare: 0 gap | bare: 0.1 mm overlap | bare: wholly inside | anchored |
  |---|---|---|---|---|
  | `gr_poly` | **silent** | **silent** | **silent** | `shorting_items` (inside, un-anchored inner: **silent**) |
  | `gr_rect` | **silent** | **silent** | **silent** | `shorting_items` |
  | `gr_circle` (filled) | `shorting_items` | **silent** | **silent** | `shorting_items` |
  | `gr_line` (stroked) | `shorting_items` | **silent** | **silent** | `shorting_items` |
  | track | `shorting_items` | **silent** | **silent** | `shorting_items` |
  | via | `shorting_items` | **silent** | **silent** | `shorting_items` |
  | SMD pad (polygon's net bare) | **silent** | **silent** | **silent** | `shorting_items` |
  | through-hole pad (polygon's net bare) | `shorting_items` | **silent** | **silent** | `shorting_items` |
  | zone, stored fill | `clearance` | `clearance` | `clearance` | `clearance` |
  | zone, refilled | clean: the fill is carved about 0.2 mm clear of the polygon | | | |
  | footprint `fp_poly` (no net) | `shorting_items` | `shorting_items` | `shorting_items` | — |
  | board `gr_poly` with NO net, touching A only | silent (not a short) | | | silent |
  | board `gr_poly` with NO net, joining A and B | **silent** | | | `shorting_items` ×2 |

  A 1 nm gap is a `clearance` error in every row; netted `gr_rect`,
  `gr_circle` and `gr_line` as the SUBJECT, probed with an overlapping track,
  behave like the polygon (silent bare, `shorting_items` anchored). A board
  the distributed-element emitter writes is the bare kind — netted `gr_poly`
  strips and no footprint — which is how the 20 % bandpass of SR-3343 was a
  shorted filter with zero DRC errors.
  ⇒ `run_drc` (and the refill-and-save report) runs
  `silkrein.core.drc_graphic_shorts` on the file's own geometry and DECLARED
  nets and merges every contact KiCad did not report into the report as a
  `shorting_items` **error** carrying `silkrein_note` and
  `silkrein_short: {layer, nets, at}` (each `silkrein_*` key is also written
  as `silkroute_*`, its old name, until v1.0); `CliResult.graphic_shorts` is the <!-- legacy-name -->
  summary. **Covered:** every board-level `gr_poly` / `gr_rect` / `gr_circle` /
  `gr_line` / `gr_arc` on a copper layer against every other-net board
  graphic, track, via and pad on that layer, touching (≤ 0.5 nm), overlapping
  or nested; and a no-net board graphic that joins two nets. A contact KiCad
  already names (same two items) is not doubled. Nets tied by a footprint's
  `net_tie_pad_groups` are not reported — for the whole board, which is wider
  than KiCad's own exclusion (inside that footprint). Cost: a board with no
  such graphic is answered from a text scan (solar_charger: 2–5 ms on a 2 MB
  file); with them it is one parse plus a bounding-box-pruned pair test (the
  14-strip bandpass example: 4 ms).
  **Tracks, vias and pads with no graphic involved (SR-3400)** show the same
  hole, on every copper layer. MEASURED on kicad-cli 10.0.0, four-layer
  boards, F.Cu / B.Cu / In1.Cu alike, stored and `--refill-zones` identical;
  the net-A item has no pad of net A in its copper ("bare") or reaches one
  ("anchored"):

  | pair (net A item × net B item) | bare | anchored |
  |---|---|---|
  | track crossing a track | **silent** | `tracks_crossing` |
  | track ending on a track | **silent** | `tracks_crossing` |
  | track overlapping a parallel track | **silent** | `shorting_items` |
  | arc track crossing a track | **silent** | `shorting_items` |
  | track through / ending in / grazing an SMD pad | **silent** | `shorting_items` |
  | track through / grazing a through-hole pad (inner layer too) | **silent** | `shorting_items` |
  | via in an SMD pad (top or bottom) | **silent** | `clearance` + `hole_clearance` |
  | via on a track, or its ring overlapping one (any layer of its span) | **silent** | `shorting_items` |
  | blind via on an inner-layer track | **silent** | `shorting_items` |
  | via ring overlapping a via ring | **silent** (`hole_to_hole` only when the drills are close) | `shorting_items` |
  | via in a through-hole pad's annulus | **silent** | — |
  | track with NO net joining A and B | **silent** | `tracks_crossing` ×2 |
  | only ONE of the two nets anchored | **silent** | |
  | pad-less net C on A while A and B (both anchored) are shorted | `tracks_crossing` for C × A too | |
  | tracks flush side by side, 0 apart | `shorting_items` (flush copper is not *connected*, so not re-netted) | |
  | tracks 1 nm apart | `clearance` | |
  | track inside a zone's stored fill | `clearance`; refilled: clean (carved) | |

  KiCad reports per pair once it sees a short at all (one track over two
  tracks: two `tracks_crossing`), so the merge's "same two items" test is the
  right one here too.
  ⇒ `silkrein.core.drc_track_shorts` (same merge, same result shape,
  `CliResult.track_shorts` the summary) tests every track and via against
  every other-net track, via and pad on the same layer by the DECLARED nets,
  and a no-net track or via that directly joins two nets. It does not try to
  work out which clusters KiCad re-nets (that needs KiCad's whole
  connectivity): every different-net contact is found and the ones KiCad's
  report already names are dropped. Cost, since it runs on every routed
  board: one parse shared with the graphic check, with the board-level
  `(zone …)` blocks cut from the text first (solar_charger 2.0 MB → 0.8 MB),
  a sort-and-sweep over bounding boxes that keeps different-net neighbours,
  and a vectorised distance — about 0.1 s on solar_charger and 0.1–0.2 s on
  the largest routed tracked board, measured on a loaded box; a board with no
  track or via is answered from a text scan.
  No tracked board carries such a contact. The one that did,
  `design/ground_truth_rubrics_2026-06-08/bq_board/recipe/bq.kicad_pcb`
  (a 0.6 mm via on a 0.4 mm-pitch pad reaching both neighbours at 0 mm; a
  bare `kicad-cli pcb drc` named one side, `run_drc` with
  `--all-track-errors` since SR-3423 names both), was regenerated with the
  fixed emitter on 2026-12-10 (SR-3419).
  **Footprint copper, curves, text and chains (SR-3401).** MEASURED on
  kicad-cli 10.0.0, as stored, same generic project; "bare" = no pad on the
  nets involved, "anchored" = each net reaches a pad:

  | item | bare | anchored |
  |---|---|---|
  | footprint `fp_poly` / `fp_rect` / `fp_circle` / `fp_line` / `fp_arc` / `fp_curve`, no net, meeting a track, via, pad, `gr_poly` or another footprint's pad of net B (overlapping; the polygon also touching at 0 and with either wholly inside the other) | `shorting_items` | `shorting_items` |
  | the same graphic joining nets A and B | `shorting_items` ×2 | `shorting_items` ×2 |
  | a footprint graphic on its OWN pad | `shorting_items` (silent when the pad is in a `net_tie_pad_groups` group; a `"net tie"` tag alone does not exempt it) | |
  | a footprint graphic carrying a net in the file (KiCad reads it: `Polygon [A] of U1`) against other-net copper | `shorting_items` | `shorting_items` |
  | two netted graphics of ONE footprint, different nets | **silent** | |
  | two footprints' no-net graphics overlapping (two net ties: nets A and B joined) | — | **silent** |
  | `gr_curve`, net A, overlapping a track / `gr_poly` / via / pad of net B | **silent** | `shorting_items` |
  | `gr_curve` with no net joining A and B | **silent** | `shorting_items` ×2 |
  | `gr_curve` whose edge meets a `gr_poly` at exactly 0 | `clearance` (KiCad's own chords stop just short of the curve) | `clearance` |
  | chain: track A — no-net `gr_poly` — no-net `gr_poly` — track B | **silent** | `shorting_items` ×2 |
  | chain: track A — no-net track — no-net track — track B | **silent** | `tracks_crossing` ×2 |
  | chain: track A — no-net track — no-net via — no-net track (other side) — track B | **silent** | `tracks_crossing` ×2 |
  | chain: track A — no-net track — no-net `gr_poly` — track B | **silent** | `tracks_crossing` + `shorting_items` |
  | netted `gr_poly` A — no-net track — track B | **silent** | `shorting_items` + `tracks_crossing` |
  | a PAD with no net between two nets, or on a no-net `gr_poly` | `shorting_items` | `shorting_items` |
  | copper `gr_text` / knockout text / footprint text meeting a track or `gr_poly` (netted, or a `gr_poly` with no net) | `shorting_items` | `shorting_items` |
  | copper text against copper text | silent (neither has a net) | |

  A footprint graphic and copper text are not re-netted, which is why KiCad
  reports them with no pad in sight; a `gr_text` cannot carry a net (the board
  does not load). KiCad draws a `gr_curve` where the cubic is: at the apex an
  anchored track's first `clearance` error came within 2 µm of where the true
  curve puts it, crossings of the flank were reported and one of the straight
  line from start to end was not. A footprint on the back at 0 / 90 / 180 / 270° needs no
  mirror of our own — the file stores its items mirrored, on `B.*` layers —
  and KiCad names the pair on the same side of the board as we do.
  ⇒ `drc_graphic_shorts` now also reads every footprint graphic and every
  `gr_curve` / `fp_curve` (flattened to chords within 1 µm of the curve, by a
  bound on the second derivative; that 1 µm is its contact slack), and
  `silkrein.core.drc_nonet_chains` (`CliResult.chain_shorts`) groups the
  no-net graphics, tracks and vias that touch one another — a via joins its
  layers — and reports a group that touches two untied nets: one
  `shorting_items` error naming the link on the first net, that net's item,
  the link on the second net and its item, with
  `silkrein_short.chain = {links, uuids}`. A group KiCad already names (a
  collision entry holding two items of the group and its netted neighbours)
  is not added; a single link the two older checks already report is theirs.
  Two KiCad readings met on the way: an `fp_arc`'s round end 0.1 mm into a
  track's start came back as `clearance … actual 0.0141 mm` (an error either
  way; the Gerber has the overlap, and elsewhere KiCad's arc ends were exact
  to 10 µm), and a via with `remove_unused_layers` whose inner ring KiCad has
  dropped is NOT shorted by another net's `gr_poly` lying where the ring was
  — the SR-3375 check drew the ring on every layer and said it was. `run_drc`
  now cuts such vias and pads down to their outer layers before all three
  checks (`not_checked.unused_ring_inner_layers` on the graphic and the track
  summary); `find_graphic_shorts` called by itself still draws every layer.
  Cost: nothing measurable on solar_charger or the largest routed tracked
  board (no footprint copper, no no-net copper: 100–160 ms before and after,
  inside the noise of a box at load 13 of 24 cores); the IFA board with the
  most footprint
  copper (31 links) goes from 1.1–1.4 ms to 4–5.5 ms; a synthetic 5,000
  no-net dots among 5,000 tracks takes 0.25 s in the chain check.
  `remove_unused_layers no` — what KiCad 9+ writes on every through-hole pad
  — is now read as "every ring is there" (it was cut to the outer layers like
  `yes`; 18 tracked boards regain their inner-layer checks, none gains an
  error).
  **NOT covered:**
  - **Copper text** is left to KiCad on the measurements above (nine probes,
    not a proof); its outline is KiCad's font to draw. Counted in
    `graphic_shorts.not_checked.copper_text`. A board whose only copper
    graphic is text is not parsed for the graphic check.
  - **A pad with no net** is not followed as a chain link (KiCad reports it).
  - **Tracks / vias (SR-3400's remainder):** pad against pad is left to KiCad
    (both nets have a pad); a via or pad with `remove_unused_layers` is
    checked on its outer layers only (inside,
    only the barrel is left where it does not connect, and which layers those
    are is KiCad's connectivity to say) — counted in
    `track_shorts.not_checked.unused_ring_inner_layers`; an item with no uuid
    cannot be matched against KiCad's report, so an anchored short on such a
    board would be listed twice.
  - **A chain is reported once**, on the first untied pair of nets it joins;
    a group that reaches a third net does not get a second entry. A
    `gr_curve` with the wrong number of points is counted in
    `not_checked.copper_curve`.
  - **Zone fills**: left to KiCad (`clearance` on a stored fill; a refill
    carves). A STALE stored fill graded without a refill is KiCad's verdict;
    a no-net chain that reaches a net only through a zone fill is not seen.
  - **Net ties are board-wide**: nets tied by one footprint's
    `net_tie_pad_groups` are not reported anywhere on the board (KiCad's own
    exclusion is that footprint). Narrowing it needs KiCad's verdict on a
    tied net's track over the other tied pad, which is not measured.
    (A custom pad's flattened arc primitives now carry the 1 µm chord error
    as slack like every other flattened curve, so a tangential touch there
    is found.)
- **`pcb drc` leaves a track or via at its first copper error unless told not
  to (SR-3423).** MEASURED on kicad-cli 10.0.0: a via whose ring meets two pads
  of two nets is one `shorting_items` (the other pad shows as `hole_clearance`
  only); a track inside the clearance of two pads is one `clearance`.
  `--all-track-errors` names every pair, and every `kicad-cli pcb drc` this
  package runs passes it (`cli.DRC_COMPLETENESS_ARGS`: `run_drc`, the refill,
  and through them `verify`, `autoroute`, the fab DRC and the layout rulers).
  What that does and does not change:
  - **A board with no copper error reads the same.** Census of the 139 tracked
    boards that have a project (`--severity-all --refill-zones`, 2026-12-09):
    all 106 with zero errors stay at zero, all 55 with no violation at all stay
    empty, unconnected counts are identical on all 139. Wall time is unchanged
    (solar_charger 4.29 s without / 4.31 s with, median of 7, refilled).
  - **The error COUNT of a board that already fails rises**, so a count from
    before SR-3423 is not comparable with one after. Four tracked boards move,
    the same on 3 of 3 runs: `bq` 3 → 6 (the second `shorting_items` plus two
    `hole_clearance`), `runs_r4/rp2040_min/E_fable` 1 → 2 (`hole_clearance`),
    `runs_r4/rp2040_min/E_sonnet` 632 → 860, `runs_r7/daq_node/E_sonnet`
    795 → 957 (`clearance` and `hole_clearance`). Stored `*.drc.json` files
    in the repo were written without the flag and are not regenerated.
  - **Byte-identical repeats are collapsed (SR-3435).** With the flag kicad-cli
    lists a via hole too close to a pad twice, byte-identical (`bq`: 4
    `hole_clearance` entries for 2 pairs) — 66 such repeats over the tracked
    boards against 26 without. The one parse of a DRC report
    (`cli._load_drc_report`, behind `run_drc` and the refill) keeps the first
    of each, marks it `silkrein_duplicates: <copies dropped>`, rewrites the
    report file to match and records the total on `duplicate_violations`
    (`{collapsed, by_list, by_type}`). So an error count from before SR-3435 on
    a board with repeats is higher than one after; entries differing in
    anything (a position, a severity) are never merged.
  - **The count is still not "one per collision".** A via short is also a
    `shorting_items` plus its `hole_clearance`, a crossing one
    `tracks_crossing`, so an error total weighs a via short more.
  - **Two boards with ~1,600 errors each do not reproduce their own count**
    (`runs_r3/afe4ch/E_haiku` 1613 / 1669 / 1679 over three runs without the
    flag, 1604 / 1669 / 1669 with): kicad-cli's report is not deterministic at
    that size, flag or no flag, so the flag's effect there is not separable.
  - **KRT's own DRC calls are not changed.** KiCadRoutingTools runs
    `kicad-cli pcb drc` with its own argv (through `drc_canon_shim`, which
    passes it on as written); the verdict on its board is `run_drc`'s, with
    the flag.
  - The SR-3400 check still fills in what KiCad leaves out: with the flag KiCad
    names both pads under the `bq` via itself (`track_shorts.already_reported`
    2, nothing merged); a raw `kicad-cli` call without it names one.

### Gaps

- No DSN / SES export subcommand in `kicad-cli pcb export` as of 10.0.1.
  (`3dpdf, brep, drill, dxf, gencad, gerbers, glb, hpgl, ipc2581, ipcd356,
   odb, pdf, ply, pos, ps, stats, step, stl, stpz, svg, u3d, vrml, xao`.)
  This is the entire reason path A above exists.
- **Wrapped since SR-2588:** `ipc2581`, `ipcd356`, `odb` — `export(kinds=[...])`
  and `export_fab_package(interchange=[...])`, both opt-in (the default export
  set and the default bundle + manifest are unchanged). Each written file is
  structurally checked (`kicad_mcp.fab_interchange.check`): IPC-2581 parses
  as XML with an `<IPC-2581>` root and a `<Step>`; the ODB++ zip has a
  `matrix/matrix` naming a step and layers; the IPC-D-356 file ends in `999`
  and names as many nets as the board has nets with a pad or via. What that
  does NOT establish:
  - **The check is on the file, not against a CAM tool.** No fab's importer
    has read these; "well-formed" is all that is claimed.
  - **IPC-D-356 net names are 14 characters.** KiCad 10 keeps the LAST 14 of
    the upper-cased name (`/MCU_Touch_Display_GDEY0213B74-T11/SWO` →
    `213B74-T11/SWO`) and renames one side of a collision with a `#n` suffix,
    so nets stay distinct but a fab's probe report will not quote schematic
    names. `long_net_names` counts them (solar_charger: 59 of 109).
  - **Only the flags the bundle needs are wrapped**: IPC-2581 `version` /
    `units` / `compress`, ODB++ `compression` / `units`. The IPC-2581
    `--bom-col-*` field mappings, `--variant`, `--drawing-sheet` and
    `--precision` are not; the bundle ships revision C, mm, uncompressed XML
    and a zipped ODB++ job.
  - **IPC-2581 embeds the export time** (`HistoryRecord`, `AvlHeader`) and the
    ODB++ zip carries member mtimes, so their SHA-256 differs run to run on an
    unchanged board. IPC-D-356 is byte-stable.
  - KiCad writes the IPC-2581 file mode `0600`; it is shipped as written.
- Still unwrapped from that list (no `"export", "<kind>"` call in product
  code): `3dpdf, dxf, gencad, hpgl, ps, stpz, u3d`. (`stats` is read by the
  fab drawing, SR-2589.)

### Assembly drawing + fab drawing (SR-2589, `kicad_mcp/fab_drawings.py`)

`export(kinds=["assembly_drawing", "fab_drawing"])` and
`export_fab_package(drawings=["assembly", "fab"])`, both opt-in. KiCad plots
them from an annotated scratch copy of the board; the source board is never
written. Known limits:

- **`build_project` boards draw no component bodies.** The emitted footprints
  put the reference on silkscreen and carry no `F.Fab` outline, so their
  assembly drawing is sketched pads + pad numbers + a reference this module
  adds (`refs_added` names them). It identifies every part and its pin 1; it
  does not show body size or a polarity mark (SR-2608). Library footprints
  (solar_charger) draw their real Fab art.
- **Pin 1 / polarity is the pad number**, plus whatever mark the footprint's
  own Fab art has. No polarity glyph is synthesized for diodes or
  electrolytics.
- **Added references can collide** with a neighbour's pads in a dense
  cluster; they are placed per footprint, not de-conflicted across footprints.
- **DNP is the union of board and schematic.** `kicad-cli pcb export pos
  --exclude-dnp` follows the footprint's `dnp` attribute and the BOM follows
  the symbol's; on `solar_charger` the schematic marks J3/J4/J7/J8 DNP and the
  board marks none. Called on its own the drawing crosses them out and warns
  (`dnp.disagree`). Inside `export_fab_package` (SR-2607) the pos file, panel
  and drawing are made from a staged board whose flags follow the schematic,
  so the bundle's drawing reports no disagreement — `dnp_reconcile` does.
- **SR-2607: the pick-and-place file follows the schematic, one flag one-way.**
  `dnp` and `exclude_from_bom` are copied from the symbol both ways (KiCad's
  *Update PCB from Schematic* semantics); `exclude_from_pos_files` is only
  ever ADDED, because pre-KiCad-9 schematics carry no `(in_pos_files …)` and
  boards exclude test points board-side (solar_charger TP1-TP8 stay out of the
  pos file and are in the BOM — a BOM line with no placement, the harmless
  direction; a build of ours leaves a bare test pad out of both, #1177). KiCad 10.0.0's `--schematic-parity` does not compare that flag
  at all (measured both ways). A footprint with no symbol is in the pos file
  and no BOM; it is named in `dnp_reconcile.pos_without_bom`, not removed.
- **Placement file for JLCPCB: the rotation is only as good as its source (#707).**
  `export_fab_package(pos_variants=["jlcpcb"])` writes KiCad's angle plus an
  offset from a public table (`fab_placement_rotations.py` has the sources and
  the rules a row had to meet). No assembled board or upload has confirmed any
  of them. A footprint without one is written at KiCad's angle and named in
  `pos_reports` and a warning: every chip R/C, any footprint from another
  library, and SOT-23 and 16/20/24/28/40-pin QFN, on which the two public
  tables differ by 90 or 180 degrees. The offset belongs to a package name;
  JLCPCB's zero belongs to a part number, so check the placement preview.
  Bottom angles are `180 - KiCad's angle + offset`, as
  three public exporters do it; JLCPCB's help pages say nothing about the bottom.
- **Placement file for JLCPCB: `Mid X` / `Mid Y` follow one rule (#870).** JLCPCB
  asks for "the component centroid" and does not say how to find it. A footprint
  without the `smd` attribute is written at the middle of the box round all its
  pads (KiCad's origin there is pin 1); one with it keeps KiCad's origin. That is
  what Fabrication-Toolkit, the exporter JLCPCB's KiCad guide recommends, does.
  `pos_reports` lists the parts moved (`moved_to_middle`) and the SMD parts whose
  pads are not centred on their origin (`kept_at_origin`: FFC and USB connectors,
  RF modules), over 0.1 mm. The middle of the pads is not always the middle of the
  body (right-angle connectors, TO-220), and nothing was compared with JLCPCB's
  preview. `pick_and_place.csv` keeps KiCad's origins.
- **The reference check reads a second, SVG plot** (`<desc>` texts) of the
  same annotated board, not the PDF, and that plot includes value texts
  (`kicad-cli pcb export svg` has no `--exclude-value`): a VALUE spelled like a
  reference would be counted as that reference.
- **The fab profile is a parameter.** A project does not record the profile it
  was built for (it lives in the spec's `board.fab_profile`), so the fab
  drawing names a fabricator only when `fab_profile=` is passed. The stackup
  and finish are read from the board file; `build_project` boards that store
  no `(stackup …)` get a line saying so, not an invented one.
- **Dimensions are the overall outline box only** (KiCad's own width/height
  from `pcb export stats`), drawn as plain graphics, not KiCad dimension
  objects. No hole-position dimensions, no datum, no tolerance block.
- **Holes are true-size circles, not per-tool symbols.** KiCad's symbol map
  is `drill/*-drl_map.pdf` in the bundle. The table is KiCad's stats table;
  it is cross-checked against the Excellon hit count (a mismatch warns).
- **Not to scale.** Pages are autoscaled (`--scale 0`) with no drawing frame
  or title block; the title is a text line under the board.
- **`min drill` of a board with no holes** comes back from KiCad as INT_MAX nm
  (2147.48 mm); it is reported as `None` / "n/a".
- A user's own `Cmts.User` content is plotted on both drawings (the notes
  layer), and reads mirrored on the bottom assembly page.

---

## MCP boundary — a client cancel of an in-flight tool call (SR-2202)

Every sync tool body runs in a worker thread (`mcp_app.py`, SR-244) so the stdio
loop stays free. A client that gives up on a long call (Claude Code's stdio
idle limit is 30 min by default, `CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`) sends
`notifications/cancelled` for it. What that does now, and what it used to do:

- **Now:** the handler task is cancelled at once (`abandon_on_cancel=True`),
  the SDK answers the cancelled id with an error, and the next request is
  served normally — measured on a real `ServerSession`/`ClientSession` pair
  and over stdio (`tests/test_mcp_cancel_offload.py`). **The thread is not
  stopped**: an openEMS solve, a Freerouting run or a `kicad-cli` export runs
  on to completion in the background and its result is dropped; a gate solve
  still writes its verdict sidecar. Nothing in the server tells the client
  that a solver is still busy — a second solve started straight after an
  abort runs alongside the orphan (SR-2191 is the cooperative stop + busy signal).
- **Before (ee39af5a and earlier):** the thread wait was shielded, so the
  cancel never reached the handler. The SDK marked the request completed and
  answered with an error anyway; when the thread finally returned, the handler
  called `respond()` on the completed responder and its `assert` tore the
  lowlevel server's task group down. The process stayed alive (the stdio
  reader is itself a shielded `readline` thread) and answered nothing, ever,
  with no error logged — the 2026-10-21 antenna eval lost an hour and a
  verdict to it (SR-2201).
- The remaining window — a cancel arriving after the thread finished but
  before the handler task resumed — is closed by a checkpoint after the
  thread await, so a pending cancel raises in the wrapper, never inside the
  SDK's `respond()`. mcp 1.27.1 / anyio 4.13.0; the test pins the SDK
  `assert` it is written against, so a release that drops it is noticed.
- `KICAD_MCP_OFFLOAD=0` (inline sync tools) never had the fault and never
  had the cancel either: the body blocks the loop, the cancel is read after it
  returns, and the full result comes back.

---

## Enhanced ERC (Phase 13a)

### What works

- Rule-based net classification is ~95% accurate on solar_charger by name pattern alone (matched all 7 rails + GND).
- **A net is a rail by its pins first and its name second (#853, `net_kinds`, `rail_names`).** Supply pins of two parts, or one and a `power_out` pin, make a rail of a net called `N3`; ground-named supply pins of two parts make a ground of `N2`; a name that only starts with `V` is a signal when an output drives it. A signal word behind a rail's name (`3V3_EN`, `VBUS_DET`, `VCP_TX`, `VCC_SENSE-ERROR`) is never a rail, nor is a feedback net (`VFB`, `VFB1`, #1337), except that `VDD_TX` / `AVDD_CLK` name the supply of a block. `3V3_SW` and `3V3_INT` stay rails: the name is used both for a switched / internal rail and for a switching node / an interrupt. A graph built from a spec has no pin types and goes by the names. `VDD12` states no voltage (1.2 V or 12 V).
- Pin-function classification uses pintype as authoritative (corrects KiCad symbol name/pintype mismatches).
- Three-pass annotation: name → pintype → regulator-output override (catches widespread symbol-library quirks where regulators' output pins are mistagged as `pintype=power_in`).
- SCC-based chicken-and-egg detection works end-to-end; synthetic injection test confirms.
  Since #865 a regulator's own input rail is no way out of a loop: an enable has to be
  released from outside it. A loop that only a part of unclear role could start is `info`
  with `confirmed: false`. The rail behind a buck's own inductor is the buck's; the output of
  a boost behind an external diode, and a charger's battery net, still read as external.
- Strap levels (#866) are judged only for the parts in `strap_levels._BOOT_LEVELS`; any other
  strap is `undecided`. Option bytes and eFuses that override a strap are not on a schematic.
  A strap that would be `ok` is `undecided` when another chip's pin on its net has no known type,
  or is a push-pull or tri-state output, fitted pull or not (#996). Beside a fitted pull an
  open-collector, open-emitter or bidirectional pin leaves it `ok` (`also_on_net` names the part):
  one that does drive at reset is not seen. A series resistor in front of the other part is not
  weighed against the pull.
  With the internal pull alone, a driving or untyped second pin of the strapped chip itself on
  the net also gives `undecided`; beside a fitted pull the chip's own pins change nothing.

- Exchanged bus lines (#868, `check_bus_lines`) are judged by pin against pin, never by a net
  name. A pin named as a line meets another named pin, or an MCU pin whose functions are known
  (`(alternate …)` lists, the RP2040 table) and that can only be the other line, on both lines.
  An ESP32 or nRF pin says nothing: `not_assessed` unless the net name agrees with the pin.
  TX on TX is a finding only when both pins are outputs by type, or by name with RX on RX
  between the same two parts; against an STM32 pin it is `not_assessed` here, and `check_pinmux`
  judges it when the nets are named. A choke or a clamp in the line ends it. RS-485 A / B is
  judged between two parts of one type only. Pair polarity of Ethernet, PCIe and LVDS is not read.
- LED current and diode polarity (#868, `check_part_wiring`): 30 mA and 0.05 mA are limits for an
  indicator LED, with a forward voltage guessed from the colour word in its value. They are the
  defaults of `led_max_ma` / `led_min_ma` in `enhanced_erc_report` (#1286); `verify` and
  `check_spec` use them as they are. An LED's own rated current is used before the upper one:
  `ratings.current_a` in a spec, or a symbol field such as `Forward Current: 20mA`. A build does
  not draw `ratings` into the schematic, so a check of the schematic sees only the field. A driver
  chip, a connector, a bipolar transistor or a node with several parts is `not_assessed`. A
  diode in series with the LED is taken to drop 0.2 to 1.0 V whatever its type and current
  (#1065), a second LED as much as the first. That is a diode or an LED the same way round as the
  LED, by the A and K pins of both. One in reverse blocks the LED or breaks down at a voltage that
  is not read, so the LED is `not_assessed` whatever the part number (#1100, #1113), and a diode
  fitted backwards by mistake is no finding of its own. Of two LEDs that face each other, each is
  `not_assessed` and its reason names the other as the one in reverse; `led_reversed` says which
  one is backwards only where its cathode is on a supply or its anode on ground and the two do
  not touch. `led_current_low` is still given where the
  resistor alone keeps the LED dark. The part number or the text is still read in two cases: a
  diode or an LED whose pins are not named A and K, where only a Zener or TVS of a listed family
  is known as one, and one of an unlisted family is taken for a plain diode, which can give a
  false `led_current_high`; and a two-way TVS (`...CA`, or its symbol or description says so),
  which has no direction. A
  flyback diode is judged across a part that is a relay, a coil or a motor by its library or its
  value; a load behind a connector is not recognised, and a missing diode is not reported.
  A diode across a load or from a rail to ground whose pins are not named A and K is
  `not_assessed`; one with more than two pins gets no row.
- Mermaid emitters produce human-readable diagrams directly from the annotated graph.

### Phase 12a — Pull-up detection + diff-pair matching caveats

- **Pull-up detection is rule-based (first-match).** For each signal net, scans connected resistors for the first one whose "other pin" lies on a known power rail. Real designs with multiple pull-ups (or sense resistors masquerading as pulls) can confuse this. Works correctly on solar_charger's 14 pulled signals.
- **What a build writes and what a check says read a rail's name by one set of rules (#853).** `silkrein.analysis.analysis.rail_names` decides the Power and Ground net classes, the pours, the power-flow placement and the synthesised supply too: `3V3_EN` and `VBUS_DET` are signals, `VSS`, `0V` and `PGND1` grounds, `P3V3` a 3.3 V rail. The board placer reads a ground by it too, so a capacitor from `VIN` to `PGND1` is a bypass capacitor to it (#1345); a ground behind a prefix (`PSADC_AGND`, `SENSOR_GND`) is a ground to the placer and a signal to the net classes and the pours. A spec has no pin types, so there the name alone decides. A board built before 2027-01-01 whose nets have such names changes on its next build. With several ground nets, `generate_pours=True` still draws one whole-board zone for each on the same layer and only one of them fills (the default 2-layer pour takes the ground with the most pads).
- **A differential pair is recognised by name, in one place (#852).** `silkrein.core.diff_pair_names` serves the annotator, length match, impedance, the net-class rules, the design review and the symbol banks. The partner of a net is its name with the polarity marker turned over and every other character the same. In KiCad's own names (`Net-(J1-D+-PadA6)` / `Net-(J1-D--PadA7)`) the pin is read, at one reference, and the pad may differ (#1047); where a pin name is on several nets, only legs alone in one pad row (`A`, `B`) pair, and the rest are reported as lone halves. `+` / `-`, `POS` / `NEG`, `H` / `L` and `A` / `B` count only behind a signal's name (`TX0+`, `CLK_POS`, `CANH`, `RS485_A`): `BAT+` / `BAT-`, a charge pump's `C1+` / `C1-`, `GATE_H` / `GATE_L` and `BUS_A` / `BUS_B` are not paired, and neither is a differential analog input called `IN+` / `IN-`. When a board has no pair, the length match and the review name the nets that look like one half and the `+` / `-` names they passed over. A pair the names do not show goes in the spec, which comes first in the annotator (#702), or in `groups=[...]`; the length match does not read pairs out of a project's net classes. `DP` / `DN` is taken for USB (90 ohm) where it is the whole name, or the net or its sheet says USB; `D+` / `D-` and `DP` / `DM` also behind another word, unless that names another interface.
- **~~Connector-pad structural pairs not matched~~ — ADDRESSED (#1047).** `Net-(J1-D+-PadA6)` / `Net-(J1-D--PadA7)` pair by pin name at one reference, whatever the pad suffix; see the #1047 entry above for the limit on dual-port connectors.
- **~~Series passives are not walked~~ — ADDRESSED (Phase 12a close-out; see "Passive-traversal is heuristic" below).** `annotate._build_logical_signal_groups` unions signal nets through series R/L/FB, and the voltage-mismatch check consumes the groups. Original note: A signal passing through a series resistor or ferrite bead is topologically one logical signal; we don't traverse. This means a 3.3V output going through a series termination resistor to a 1.8V-referenced input won't be flagged by the voltage-mismatch check (yet).

### Voltage-mismatch check (algorithm D) known caveats

- **A part's I/O domain is read from its supply-pin names (#411).** `check_voltage_mismatch` keeps every supply of a part: its single supply, else the pin named as an I/O supply (`IOVDD`, `VDDIO`, `VIO`, `VDRIVE`), else what is left once analog / core / backup / USB / regulator-input supplies are set aside. A `VCCA` + `VCCB` translator is read per side (`A<n>` / `B<n>` pins). A part still left with several voltages keeps them all: a net that fits one of them and is more than 1 V from another is listed in `undecided`, not in `violations` (solar_charger: three nets on the TPS25810, 3.0 V AUX against 5 V IN). So a real mismatch on one bank of a multi-bank part is `undecided` at worst, never silent, but never a violation either. Charger ICs running off `+BATT` are still in the 3.7 V domain, though their I²C/status pins swing at whatever external pull-ups set; severity is "warning" when the gap is ≤1 V or the net is a bidirectional bus. A `kicad_mcp.pin_limits/1` table passed as `pin_limits` / `pin_limits_dir` settles a pin (#464): `io_supply` names the supply its level follows, or `"none"` for a fixed-threshold input, open-drain output or analog pin, which is then compared only with its rated maximum (recommended, else abs-max). Blind spots: `io_supply` is written by hand (the extractor reads limits, and a `VIN + 0.3 V` limit is not a logic domain, so existing extracted tables decide nothing here); a `"none"` input is not checked for a driver too LOW for its threshold; `verify`'s summary passes no tables.
- **A part whose supply voltage is not known is listed, not passed (#853).** `not_assessed` names each part with no supply rail of known voltage and the nets it shares with another powered part; `verify`'s row is then at most `partly_assessed`. A part with one known supply is compared by it, and is listed too when its unknown supply pin is named as an I/O supply (`VDDIO`, `IOVDD`, `VCCIO` …): the row then says what it was compared by (`compared_by`), and a finding made that way stands. An unknown supply pin of any other name (`VDDA`, a second `VDD`) is not listed.
- **A pull-up decides a net's level only when no pin on it is push-pull (#686).** Until #686 one resistor from a net to any rail (a divider's top resistor included) made the check skip the net, so a push-pull 5 V output into a 1.8 V input read as clean. Now `pulled_nets.assess_pulled` reads each pin's symbol type. With a push-pull pin (`output`, `tri_state`, `open_emitter`) the endpoints are compared as on any net; if that finds nothing but the pull-up rail is more than 1 V above an input's supply, the net is `undecided`. Without one, the pull-up level is compared with each pin's domain: above an input or bidirectional pin's supply is a finding (a warning up to 1 V, and on I²C / SPI / SWD / status nets); above an open-drain output's supply, or more than 1 V below the supply of a pin that may drive high or has a supply-relative threshold, is `undecided`. A resistor to ground, or pull-ups to several rails, are solved as a resistor network; where a value cannot be read the finding is `undecided`. Blind spots: the pin types come from the symbol, so an open-drain pin typed `output` (other than a status flag by name, or SDA / SCL) is compared as push-pull, and a push-pull pin typed `open_collector` or `passive` is not seen as a driver; an external driver behind a connector is not seen; a pull-up below the supply is not reported for an enable pin, a regulator / charger / load switch (recognised by value pattern or library), or an input behind a divider; a net that also holds a `power_in` / `power_out` pin is taken as a filtered supply and skipped, as before; a pull-up to a rail of unknown voltage (`+VSYS`) is ignored. `check_pin_voltage_tolerance` still takes a pulled net's swing from the pull-up rail alone.
- **"0 violations" from the pin-voltage check covers only the pins in `compared` (#698).** A supply pin with no datasheet table, curated entry or override has no rating: its window is its own rail + 10 %, which holds at any voltage. Such pins count in `self_referential`, are listed in `not_assessed`, and are never a finding: 24 V on a 74HC04's `VCC` is "not assessed", not wrong. `not_compared_by_reason` counts the rest (no known voltage on the net, outputs, passives, connectors). On solar_charger 31 of 399 pins are compared. An `EN` tied to the part's own supply is self-referential too, although the part's other rail might say more. A push-pull output into a lower-voltage input has no known net voltage here; `check_voltage_mismatch` covers it.
- **Rail voltages are read from net names unless the caller gives them (#698).** `VBUS` is taken as 5 V and `VBAT` as 3.7 V whatever the board does. `rail_voltages` on `check_pin_voltage_tolerance_tool`, `check_voltage_mismatch_tool`, `analyze_power_tree` and `enhanced_erc_report` replaces that; a name that matches no net is in `rail_voltages.unmatched`. `design_review` takes it once, for every row (#807): bring-up, pin voltages, clamp ratings and derating at the maximum of a `[min, max]` pair, the voltage drop at the minimum. `check_derating_tool` and `check_connector_protection` called on their own do not take it: the first reads `voltage_v` from its spec.
- **An output known only by its name is undecided (#698).** A `passive`, `unspecified`, `bidirectional` or `power_in` pin named `OUT` / `VOUT` / `VO` / `SYS` is still an output for the power tree, but the pin-voltage check lists it in `undecided_outputs` unless another pin of the part on that net is typed as an output, or the part's own inductor feeds the net. KiCad's `LM16255K` display has a `VO` that is an input. A real output drawn that way (the TPS25810's `OUT` pins in solar_charger) is listed until an override says `{"kind": "power_out"}`.
- **Level shifters aren't recognized structurally.** Signals passing through a TXS0108 / discrete MOSFET translator will legitimately span domains on each side, but our check doesn't know the shifter is bridging them. Flagged and intended for human review.
- **Variable rails (+VSYS, +VDC) have no inferred voltage.** Battery-and-solar-sourced supplies don't have a fixed nominal; rails with such names are simply excluded from the mismatch check. Components powered only from variable rails are skipped.

### Enhanced ERC (Phase 13a) known blind spots (by design — upgrade in Phase 12b/c)

- **Chip-internal pull-ups not visible.** STM32's NRST has an internal pull-up; our analyzer sees no driver + no pull resistor and flags NRST as floating. The flag is correct information ("is this intentional?") but noisy; needs datasheet-level per-component rules to suppress.
- **A pull is compared with the pin's active level, read from the pin name or a short part table (#697).** `EN`, `ON`, `CHG_EN` are active high; any negation mark (`~{EN}`, `!EN`, `EN_N`, `EN#`, `nEN`, `NRST`, `RSTN`) makes a pin active low; `control_level._PART_LEVELS` settles a few families whose symbols drop the mark (AVR / STM32 / ESP reset, AT89 reset, TI charger `CE`). A pin tied or pulled to the level that keeps its part off, with nothing that could move it, is in `held_inactive`: a finding of `check_floating_pins`, and `derive_boot_sequence` returns `ok: false` with `blocked_by`. A plain `RESET`, `RST`, `CE`, `SHDN` or `PS` is `undecided`, because KiCad's libraries carry both polarities under those names. Blind spots: a switch, transistor, diode or connector on the net counts as something that may move the pin (`waits_for_driver`, `confirmed: false`) without checking that it does; a pull-up and a pull-down together are a divider whose ratio is not computed, and pass; a pull against a part's internal pull is judged by the external one alone; a single sheet of a larger design is judged without the driver on the other sheet; compound names (`PF2-NRST`, `~{RESET}/PC6`, `EN1`) are not recognised; and a marked spelling the annotation does not tag (`~{EN}`, `RESET_N`) is judged only when held, not when floating or driven.
- ~~**Logic-gate chains are not walked.**~~ **ADDRESSED** (Phase 12a close-out): `enable_tree._walk_gate_inputs` recognizes single/dual-gate 74-family ICs by value pattern and records each input's upstream driver as `ultimate_drivers` on the enable edge (3-hop cap). Causality still uses the proximate driver so boot sequence is unchanged.
- ~~**Passive-traversal is heuristic.**~~ **ADDRESSED** (Phase 12a close-out): `annotate._build_logical_signal_groups` unions signal nets through series R/L/FB where both pins land on signals. Each group member shares `logical_signal_group` (sorted-first canonical) and propagates `signal_class` + `effective_voltage_v` when exactly one value is set. Voltage-mismatch check (algorithm D) consumes this and flags chain-through-R level crossings that previously slipped by.
- **Regulator identification is name-pattern based.** Missing an IC whose value doesn't match the regex (e.g. a regulator with an uncommon naming scheme) will leave it out of the tree. Workaround: add explicit annotation or extend `REGULATOR_VALUE_PATTERNS`.
- **USB-C port controllers have bidirectional pins** tagged `pintype=power_in` even for pins that can act as outputs (DFP mode). Our regulator-output override catches TPS25810's case by name pattern, but this could mis-handle unusual roles.
- **A rail whose loads are not `power_in` pins reads 0 consumers.** `+3V0_Display` on solar_charger shows `consumer_count: 0`. The cause is not name matching (as this entry used to say): all nine nodes on the rail are found. `build_power_tree` counts only pins whose function is `power_in` (`power_tree.py`), and that rail's loads are connector pins (J5, J6 — the display sits off-board) plus passives and a test point; the only IC on it is the source, U7 (pin 6 `power_out`). Cosmetic; doesn't affect causality.
- **`verify_boot_sequence` checks coverage, not just order (#258).** A proposal must place every non-pseudo node of the causality graph and name nothing outside it: omitted nodes (`coverage.missing`), unknown names (`coverage.unknown`) and an empty proposal all make `ok` false. Before #258 omitted and unknown nodes were warnings, so `[]` or an all-typo proposal verified `ok: true`. `allow_partial=True` is the deliberate prefix check: omitted nodes stop failing `ok`, the result says `partial: true` / `complete: false` and still lists them, and a placed node's prerequisites must still be placed earlier. Since #276 the input is judged too: a node listed twice, an entry with no integer `step` or no list of `nodes`, and a cyclic graph (`cycles` names the members, as `derive_boot_sequence` does) are violations, and nothing about the proposal's shape raises. What it still does not judge: the "required" set is the causality graph as derived, so a rail or part the power/enable tree missed (see the regulator-pattern item above) is not required, and naming it still fails — under `coverage.unknown_to_graph`, apart from a typo, but the check cannot tell a missed regulator from a passive that takes no part in power-up. Pseudo-nodes (`EXT_SOURCE`, `HW_PULL`, `RAIL`) are listed under `coverage.pseudo`; their step is not checked.

---

## Rail budget and I2C pull-up check (#701)

`analyze_power_tree(...)["rail_budget"]`:

- **A schematic states no load current**, so with no inputs every regulator is
  `not_assessed`. A part left out of `loads` makes the sum a lower bound: it can
  prove an overload, never a pass.
- **DC and steady state only.** No inrush, load steps, foldback, duty cycle or
  current sharing between two sources of one rail.
- **A regulator is found by part number or symbol library**, as in the power tree.
  A discrete pass transistor or an ORing diode is a part with no stated current;
  the rail behind it is a rail of its own.
- **A charger's charging current is not modelled**: its dissipation is never
  judged and its input current has to be stated. A part with several outputs gets
  no output-current or dissipation verdict.
- **The feedback divider (#867) needs the reference voltage** from
  `regulators.<ref>.v_ref` or a `feedback_voltage` row of the saved datasheet table;
  without it only a broken divider (open pin, no leg to ground or to the output, a leg on
  another rail) is a finding. Allowed: 5 % of the rail's voltage. The pin is found by name
  (FB, VFB, ADJ, VSENSE); an output set by a SET or RSEL resistor, a strap or I2C is not
  judged. A divider with an active part on it is `not_assessed`.
- **A buck is budgeted on the rail behind its inductor (#867).** Its own VCC / VREG pin
  is in `internal_supplies` when only capacitors and resistors are on it. A stated load
  no row used is in `unused_loads`, which does not change `status`.
- **Without `theta_ja_c_per_w` the package's typical value from the power
  synthesis table is used** (SOT-23-5, SOT-89, SOT-223, TO-252, TO-263, by
  footprint name) and the source says so; any other package is `not_assessed`.

`enhanced_erc_report(...)["i2c_pullups"]`:

- **Lines are found by name**: a net token or a pin called SDA / SCL. A 3-wire SPI
  net that a person named `..._SDA` reads as I2C.
- **Not seen:** pull-ups inside an MCU or beyond a connector, resistor tolerance,
  a part that sinks less than its mode asks for, and bus capacitance (it is not
  estimated from the board).
- **The 20 mA Fast-mode Plus sink current** comes from device datasheets, not from
  the specification text; the module's docstring says so.

The same result's `usb_c_cc`, `crystal_load` and `i2c_addresses` (#876), also rows of
`verify`'s `bring_up` and so of `design_review`:

- **`usb_c_cc` cannot tell what the board means to be.** A correct host pull-up passes
  on a board that should have been a device. A CC pin with a controller, an MCU pin or a
  transistor on it is `not_assessed`. A sheet opened without its project, whose CC nets
  end in a label, reads as having no resistor. The resistor values are those of the USB
  Type-C specification as ST's AN5225 quotes them; the specification itself was not read.
- **`crystal_load` passes nothing without the crystal's CL** (`crystals`, or a `CL` field
  on the symbol); until then only an impossible value, a missing side, or no capacitors
  beside an STM32 that has none inside is a finding. The 100 pF limit is the check's own.
  With CL but no stray capacitance, 0 to 10 pF of stray is allowed for.
- **`i2c_addresses` knows the parts of the small built-in address table**; any other
  needs `i2c_addresses={"U3": 0x29}`, which `verify` and `design_review` do not take. A
  strap on a resistor or a GPIO is not decided. Two parts on either side of a level
  shifter are on two nets, so a clash between them is not seen and not reported.

`opamp_inputs` (#876) and `decoupling_presence` (#701), in the same result and the same rows:

- **`opamp_inputs` calls a Schmitt trigger built from an op-amp a finding.** Its netlist is that
  of an amplifier with IN+ and IN- exchanged. A comparator is left out by its library or
  description (`skipped`); one in a private library with neither is `not_assessed`.
- **It follows the wiring, not the gain.** Separate paths from the output to both inputs
  (Howland pump), a loop through a diode, transistor, resistor network or other chip, and no
  loop at all are `not_assessed`. A loop that closes behind a connector is not seen. A dual
  op-amp needs a symbol with units, or pin names with the channel in them.
- **`decoupling_presence` is per net.** One capacitor to ground anywhere on a rail passes every
  chip on it: it does not see that one of five chips has none of its own, how close the
  capacitor will be, or whether its value suits. `design_review`'s `decoupling` row looks at the
  board. A capacitor under 1 nF does not count, one behind a ferrite bead or up to 10 ohm does
  (`via`); both limits are the check's own.
- **A sheet cut out of a larger project reads as having no capacitor** when they are on another
  sheet. A module without one is `not_assessed`.

---

## Connector ESD/EMC coverage check (SR-2590)

`check_connector_protection` is a netlist-topology check. What it cannot see:

- **"External" is a name match unless declared.** Only USB / RJ / video / DC
  jack / audio jack / D-sub / card slot / terminal block are inferred. A field
  connector drawn as `Conn_01x04`, a JST battery lead, an SMA panel jack and a
  button or touch pad are all treated as internal (and listed with the reason)
  until `external=[...]` or an `Interface=external` property says otherwise.
  Zero external connectors is therefore not a pass.
- **Recognition is by role / library / symbol / part-number family /
  description**, not by electrical behaviour. A discrete clamp built from
  generic diodes (`Device:D` to both rails) or a plain zener is not recognised;
  give the part `role: "protection"` in the spec, or waive the pin. An IC's
  internal ESD cells never count.
- **The rating check is working voltage only (#252).** Each credited clamp gets
  `rating.verdict`: `below_line` (error), `far_above_line` (warning), `ok`, or
  `unchecked` when either voltage is unknown — counted in `ratings_unchecked`,
  never a pass. Capacitance and IEC 61000-4-2 level are still not read. The
  clamp's voltage comes from `ratings.voltage_v`, a `VRWM` property, or part
  numbers that state it: SMAJ / SMBJ / SMCJ / SMDJ / SMF, P4KE / P6KE / 1.5KE
  (A grade; the name is the *breakdown* voltage, x 0.855), Nexperia
  PESD`n`V / PTVS`n`V, onsemi ESD9B5.0-style. USBLC6, TPD4E05, PRTR5V0, SP05xx
  and RClamp are `unchecked` until declared: their digits are not the working
  voltage, or not reliably. The line voltage is nominal, from the net name
  (`VBUS` reads 5 V, so a USB-PD port negotiating more must be judged by hand;
  `VBAT` states none), a pull-up, or the one supply of the ICs directly on the
  line. The last is the IC's bound, not a level: a 3.3 V clamp on USB data into
  a 5 V MCU warns, and line transceivers (RS-232/485, CAN, LIN) are skipped.
- **No placement check.** A clamp three series parts or 40 mm of trace away
  from the pin is worth less; the report gives `hops` and `via`, not distance.
  The walk crosses a resistor only when its value parses and is <= 1 kΩ.
- **Common-mode chokes are crossed to every other signal net of the part**
  (stock symbols number pins 1-4 without naming the pairs), so a clamp on only
  one line behind a choke is credited to both.
- **`no_victim` is a judgement**: a signal pin whose net reaches no
  semiconductor (through any chain of two-pin passives, 4 deep) is listed and
  not counted. A net whose only load is a part with an unrecognised refdes /
  symbol is treated as having a victim, never the other way round.
- **Waivers live on the connector** (`ESD_Waiver` property) or in the call, and each names a
  person (#967). The property holds `pins=reason | by name`, entries separated by `;`:
  `A5,B5=clamped inside the PD controller | by A. Lee; SBU1=unused | by A. Lee` (pin numbers
  or names, `*` for the whole connector). In a call: `{"J1.A5": {"by": "A. Lee", "reason":
  "…"}}`. An entry of the older form, `pins=reason`, waives nothing: its pins are findings
  again, and `malformed_waivers` (`refused_waivers` in a `design_review` row) lists it.
  KiCad nets carry no properties, so there is no net-level waiver in the
  schematic; `waivers={"net:NAME": ...}` is the call-side equivalent.
- **Spec input reads pin names from the symbol library.** A symbol that does
  not resolve leaves names empty and pins are classified by net name alone.

## Emissions — nothing estimates them, and most of it will not be attempted (#469)

- **No tool compares a board with a CISPR 32 or FCC Part 15 limit.** The connector check, the
  plane checks, the hot-loop grades and `check_rf_coexistence` are layout and planning aids. A
  clean result from all of them says nothing about passing an emissions test.
- **What is defensible, with its expected error:** `design/emissions_estimate_469.md`. In short:
  buck input ripple into a LISN up to harmonic 7 may be shown as a number (-4 to +6 dB on 14
  published harmonics of two boards, both at a duty cycle of 0.11 and at no other). The formula
  reads zero where harmonic number times duty is whole, such as harmonic 2 of a 2:1 buck, and a
  real converter does not, so only the highest value over a range of duty may be shown. Loop area,
  hot-loop overshoot and plane-split crossings may only rank two layouts. Cable common mode,
  switching-node common mode and any radiated level in dBuV/m are not attempted, because the cable
  and the enclosure are not in a board file.
- **`find_reference_plane_crossings` severity does not rank a dense board.** On `solar_charger` it
  calls 435 of 450 crossings `high`.

## Requirements trace — what the JSON file does and does not prove (SR-2591)

`trace_requirements` / `record_trace_check` / `report_requirements_trace` keep
one JSON file (`kicad_mcp/traceability/schema/requirements_trace-1.2.schema.json`;
1.1 added `evidence.design_inputs`, 1.2 its `covers`; a 1.0 or 1.1 file is a
valid 1.2 file)
linking requirement → check → evidence. What it cannot do:

- **It does not run or re-run anything.** `record_trace_check` stores the field
  it was told to read out of the result it was handed. It cannot tell a result
  the tool really returned from one typed by hand; what it guarantees is that
  the verdict, the criterion (`pass_when`), the result's SHA-256 and the saved
  result file agree with each other and are re-checkable later.
- **The caller chooses the field and the criterion.** Recording
  `drc.report.unconnected_items.len() == 0` against "DRC shall be clean" proves
  zero unconnected items, not zero violations. The field and `pass_when` are
  in the file and in every export so a reviewer can see what was claimed.
- **A design review that relied on waivers reads `pass_with_waivers`, not `pass` (#829).** A
  criterion `{"op": "eq", "value": "pass"}` on `design_review`'s `verdict` therefore fails such
  a review; to accept one, say so: `{"op": "in", "value": ["pass", "pass_with_waivers"]}`. The
  word covers waived rows (`waived`) and connector pins waived one by one
  (`inputs.connector_protection.waivers`, or an `ESD_Waiver` property), listed in
  `waived_items`, with who gave each; the connector row itself can still read `pass`. KiCad's own
  ERC and DRC exclusions are not honoured: an excluded error is still a finding of the `erc` or
  `drc` row.
- **What counts as a weakened ERC or DRC check, and what is not noticed (#838, #900).**
  `design_review`, `verify` and the fab package's DRC record do not call a result a pass when
  the project turned a check off or down, and name what it did: `project_ignored_checks` (set
  to "ignore"), `project_lowered_checks` (an error in KiCad 10.0.9, a "warning" in the project)
  and `project_weakening_rules` (a `.kicad_dru` rule with `(severity ignore)`, or with
  `(severity warning)` where a violation would be an error). A check is named whether or not it
  found something. Not named: what this tool sets itself (`project_writer`), the rules a build
  wrote, and what KiCad leaves off by default (`core/ignored_checks.py`), `missing_courtyard`
  among them. A build's rules are known from its `<name>.kicad_mcp.board.json`: a board copied
  away without that file has its `pair_gap_*` rule (a warning on purpose) named as the
  project's. A project last saved by an older KiCad may hold that version's lower default, such
  as `pth_inside_courtyard`, and is named for it. Still read as a pass: a pin
  conflict lowered in the ERC pin matrix (`erc.pin_map`), and a limit made looser, in the board
  rules or by a custom rule, instead of a severity.
- **A board that differs from its schematic (#847, decided by the owner on 2027-01-01).**
  KiCad gives every difference as a warning. `design_review`, `verify`, their commands and the
  fab package's DRC record grade them by type (`core/parity_grade.py`): a pad on another net,
  a missing, extra or doubled part, a wrong footprint or value is a finding (`parity_findings`),
  and `strict_drc` refuses the package. A net that only has another name on the board is counted
  (`parity_renamed`) and is none. That is decided from which pads are joined. Where a rename is
  not harmless, it is a finding: the board's name is one the schematic gives to other pins, so a
  net class or a rule would hold for the wrong net, as with two names exchanged over the whole
  board (the board may have a part of a label's sheet path, or none: `SDA` on the pins of `/SCL`
  is one, and `CH2/IN` on those of `/CH1/IN`, #1342. A bare `IN` fits both channels and is
  counted only). Also counted only: a part whose symbol names no footprint, and a symbol field
  the board lacks. A finding although the copper is right: the same footprint under another library
  name, a DNP or BOM flag that differs, and a footprint with no symbol that is not marked
  "not in schematic" (a mounting hole of a build before #1163, a drawn antenna `AE1`). KiCad's
  exclusions are not honoured here either. A board nobody could compare (no schematic, one
  KiCad cannot read, no netlist to tell a rename from a cross) is `partly_assessed` /
  `incomplete`, never a pass. `sync_board_to_schematic` and the routers keep rules of their own.
- **A weakened check can be accepted, one at a time, by a named person (#967).**
  `design_review(waivers={"drc": [{"check": "clearance", "by": "A. Lee", "reason": "…"}]})`, and
  `"erc"` alike; a custom rule is named `"rule <its name>"`. The check moves from the three
  `project_*` lists to `waived_checks`, and with none left the row is `waived` and the review, the
  fab package's DRC verdict, `verify` and the commands say `pass_with_waivers`. In `verify`, `clean`
  stays `false` then; `verdict` beside it has the word. It never covers an error KiCad reports.
  `design_review` keeps it in the project's design record, where the others read it, so it holds
  for later runs until `waivers={"drc": []}` withdraws the row's. It holds only while the
  check has the severity it had then, or the rule its text. What it does not notice: a condition's
  net class or area changed elsewhere, and what the check finds on a board edited since. The
  record is a file anyone can edit, and nothing proves that `by` is who typed it. A project copied
  without its `.kicad_mcp.records` folder has no waivers.
- **An `ok` that only means "it ran" is no verdict (#589).** `triage_parts`
  says `ok: true` when every candidate fails; read `selection_ok`, which is
  true when the best part meets every constraint (a marginal one does not).
  `record_trace_check` refuses a pass read off the bare `ok` of the tools in
  `traceability/verdicts.py` (triage, the part and supply
  searches, the routers, `design_review`, `check_pinmux`, `check_antenna_proximity`,
  the frame antenna, `synthesize_design`), off an `ok` that
  stands beside a false or null verdict field (`all_within_budget`, `passed`,
  `drc_clean`, `no_crossings`, … — `VERDICT_FIELDS` there), and off a result that carries an
  `error` and no `ok: true`. The report judges a pass off that table
  in an older trace `inconclusive`; it holds no result to check for the other
  two. **Not covered:** both lists are kept by hand (a test holds to
  them only the fields whose value is a `roll_up` call written in place, not one
  passed through a variable or a helper, #791), so a tool in neither
  whose result shows its failure under another field name or as a non-empty list,
  and a true field that answers another question, such as
  `counts.candidates >= 1`.
- **`.len()` of a cut list is read from the result's `truncated` block
  (#208).** `verify` cuts its lists to 5 rows by default (#165), and
  other tools do under `max_rows`. `drc.report.violations.len()` on such a
  result records the number `truncated` holds for that list, the count taken
  before the cut, and `record_trace_check` returns a warning naming the field
  and the rows the result holds. A list the result did not cut, and a result
  from `max_rows=0`, are counted by their rows as before. The check is
  refused, and nothing recorded, where the total cannot be tied to the list:
  the `truncated` number is not a count of at least the rows present, it
  disagrees with the report's `counts.<list>.total`, the thing cut is text
  (`autoroute`'s `backend_result.log`: the marker counts lines, `len()`
  characters), or a `truncated` key that is not a path into the result ends
  in the list's name (`report_bga_escape` keys by reference, `U1.rows`).
  **Not covered:** a field that is not `.len()`. An index past the cut
  (`….violations.7`) fails as out of range, and a check that reads one row's
  value says nothing about the rows left out. The saved evidence file is the
  result as passed, so a count recorded this way is backed by the result's
  `truncated` block, not by rows in that file; pass the tool's
  `full_report` file in `artifacts` to keep the rows.
- **Stale covers the design since SR-2644, as far as the check named it.**
  The report re-hashes the evidence files (and every file a recorded fab
  `manifest.json` lists) and, per check, the design files recorded with it
  (`evidence.design_inputs`, `traceability/design_inputs.py`): taken from
  `design_files=`, else the `.kicad_sch` / `.kicad_pcb` / `.kicad_pro` /
  project-directory paths in the check's `parameters` (top level and one
  level in), else the trace's `project.path`. A project directory is every
  `.kicad_sch` and `.kicad_pcb` directly in it, re-listed by the report, so
  an added sheet counts; a single named file does not bring in the other kind
  (a DRC on the `.kicad_pcb` is not staled by a schematic edit). Since #256
  each file also brings what grades it: a schematic, every sheet it reaches
  through `Sheetfile` in any directory; a board, its same-stem `.kicad_dru`;
  both, the same-stem `.kicad_pro`'s grading settings (board rules, severities,
  exclusions, net classes, ERC settings — hashed as canonical JSON, so view
  state, colours and presets do not count). That extract is one hash: a net
  class edit also stales an ERC recorded on the schematic, and a KiCad save
  that writes out defaults the file did not hold is a change. A check recorded
  before #256 is still compared on its own files only, so it does not go stale
  by itself; the report names it in `design_rules_not_recorded` until it is
  recorded again. Not hashed: `.kicad_prl`, library symbols and footprints. A check whose
  parameters name no design and whose trace has no project is listed under
  `design_not_recorded` and cannot go stale this way.
- **Parent requirements roll up, nothing else is inferred.** A requirement
  with no check of its own takes the worst status of its active children. No
  check is ever attached by the kind table; `suggested_checks` is advice
  (`basis: "keyword"` is a guess from the text).
- **`design_requirements` maps the filter intake only.** The dict
  `synthesize_design` / `decide_architecture` accept is one parametric object
  (Bode mask, gain, SNR, constraints) with no ids or text; each checkable key
  becomes a requirement with a derived id. `synthesize_design(trace_path=…)`
  (SR-2644) writes those requirements and, when the run produced a
  `mask_check`, records it against `REQ-FILTER-MASK` with the emitted
  project as its design input; without a `mask_check` (no `out_dir`, or the
  run stopped before the AC sweep) nothing is recorded as evidence. Only the
  mask is verified by that record; gain, SNR and the rest stay unverified.
- **Evidence paths are relative to the trace file** when the file is under its
  directory, absolute otherwise; move the trace together with its
  `<name>.evidence/` folder. Under `KICAD_MCP_WORKSPACE_ROOT` the trace,
  `out_dir` and every `artifacts` path are confined to the workspace.
- **ReqIF is plain-text.** Attributes are strings and enumerations (no
  XHTML); checks are spec objects linked by a `verifies` relation;
  `reqifz` (SR-2644) is the same document in a ZIP. The output validates
  against the OMG `reqif.xsd` — **opt-in** (`REQIF_XSD` + `xmlschema`, not a
  dependency), and it stays opt-in: OMG's notice on the file permits copies
  only "for informational purposes" that "will not be copied or posted on
  any network computer", so the XSD is not committed and CI cannot gate on
  it without fetching it from omg.org on each run.
- **ReqIF import (SR-2644, `trace_requirements(reqif_path=…)`)** reads
  requirements by the Implementation Guide's names (`ReqIF.ForeignID`,
  `ReqIF.Text`, XHTML flattened to text) and the specification hierarchy
  as `parent`. Our export imports back to the same requirements (same
  `text_sha256`), hierarchy and `verifies` links. A requirement with no
  `VerificationMethod` is refused unless `reqif_default_method` is given;
  an id not starting with a letter gets `<id_prefix>-`. Checks in the file
  are NOT imported as evidence — an exported verdict proves nothing about
  the design that imports it.
- **Interchange with a real tool: StrictDoc 0.30.4 only** (opt-in test,
  `STRICTDOC_BIN`). `strictdoc convert` reads our ReqIF — every UID, the
  parent nesting, each check's `verifies` relation (as a `Parent` relation
  with role `verifies`) — and StrictDoc's own ReqIF export of the result
  imports back here with the same ids, parents, methods, retired status and
  links. StrictDoc turns a non-ASCII attribute value into mojibake
  (`§` → `Â§`), our bytes are valid UTF-8 and XML character references
  did not avoid it. **Not tried: DOORS, Polarion, Jama** — none of them can
  be run on this box or in CI, so an import into one is unverified, and
  stays so (SR-2674 re-stated it; nothing changed).
- **JUnit XML (SR-2674, `formats=["junit"]`, `<name>.junit.xml`)** is for a CI
  test reporter, not a requirements tool: a suite per active requirement (a
  retired one is not a test), a case per current check judged for that
  requirement, `failure` for failed AND stale evidence, `skipped` for
  inconclusive and for a requirement with no check. A parent verified only
  through its children has an empty suite (its children carry the cases; a
  failure is not counted twice), so a reader's "tests" total is checks, not
  requirements. The Jenkins `junit-10.xsd` allows `<properties>` on a suite
  only, so the evidence hashes are suite properties keyed by check id
  (`CHK-0001.result_sha256`, `.artifact.1.sha256` …). Validated against that
  XSD in an opt-in test (`JUNIT_XSD`; the XSD is MIT and is fetched, not
  committed, to keep the repo free of vendored schemas), and parsed by
  `junitparser` in every test run (#330, `dev` extra). Other JUnit dialects (the
  Surefire XSD, GitLab, Azure) are not validated. `time` is 0 everywhere.
- **XLSX (SR-2674, `formats=["xlsx"]`)** is the CSV matrix as one sheet, hand-
  written SpreadsheetML (no spreadsheet library is a dependency): text cells
  only, a frozen bold header and an autofilter, no formulas, no colours. A
  cell over Excel's 32,767-character limit is cut (ending `…[truncated]`);
  C0 control characters become U+FFFD. Read back equal to the CSV by
  `openpyxl` in every test run (#330, `dev` extra). The opt-in LibreOffice
  test (`soffice --convert-to csv`) was run once by hand and passed (2027-01-01,
  LibreOffice 24.2.7.2); Excel itself has
  not opened the file: see "Checks against other programs' readers".
- **Doorstop input (SR-2674, `trace_requirements(doorstop_dir=…)`)** reads the
  tree as files (Doorstop is not needed; PyYAML is, a declared dependency
  since SR-2735): item uid → id, `text`, `links[0]` →
  `parent` (Doorstop stores links sorted by uid; further links are reported
  in `doorstop_extra_links` and NOT kept — a trace requirement has one
  parent), `active: false` → retired, `normative: false` and empty-text
  items skipped, and the extended attributes `verification_method`,
  `rationale`, `source`, `kind`, `parameters`. A document's
  `attributes: defaults:` is not applied (Doorstop itself uses it only for
  new items). No method → refused unless `default_method` is given.
  Markdown-format documents (`itemformat: markdown`) are refused. `level`
  only orders items; the Doorstop outline (headings as parents) is not
  hierarchy. The committed fixture is Doorstop 3.2 output (opt-in
  `DOORSTOP_PYTHON` re-generates it byte for byte); Doorstop → trace →
  ReqIF → import keeps ids, `text_sha256` and parents. Re-importing a tree
  (or a ReqIF file) whose item is still inactive now reports it
  `unchanged`, not reactivated-and-retired.
- **No signatures.** SHA-256 detects change, not authorship; the trace file
  itself is not hashed or signed.

---

## External part-data backends — Mouser Search API (ToS-constrained)

Mouser is a **selection/metadata-only** source: its Search API serves price /
stock / lifecycle / parametrics but **no CAD** (verified against the live spec
at `https://api.mouser.com/api/docs/V1` — `MouserPart` carries only
`DataSheetUrl` / `ImagePath` / `ProductDetailUrl`, no footprint/symbol/STEP).
`MouserBackend.fetch()` is a deliberate no-CAD stub (`ok=False`, empty
metadata); the working surface is the search methods. Mouser is in the backend
registry but kept OUT of `DEFAULT_BACKEND_ORDER`.

### Agent surface (all display-only)

- **`find_parts_mouser`** — fuzzy keyword/MPN search (`search_parts`); server-side
  `InStock` filter when `in_stock_only`. A number Mouser does not have still returns
  unrelated products: when you search for a part number, read `exact_matches` and
  `warnings` before taking a hit (#888). Free text has no exact match by nature.
- **`lookup_parts_mouser`** — exact part-number lookup (`search_part_numbers`),
  batched ≤10 MPNs/call (Mouser allows a `|`-joined list), so a known set costs
  `ceil(N/10)` calls. `not_found` names the numbers Mouser does not have,
  `not_checked` those whose call failed (#887); `price_bom_mouser` has both too
  (#922). The two searches ignore punctuation, so `MAX3232ESE` is found as
  `MAX3232ESE+`; `price_bom_mouser` orders the maker's number as written and calls it,
  or Mouser's own `595-LM358P`, not found (#947).
- **`price_bom_mouser`** — live BOM sourcing rollup
  (`authoring/mouser_sourcing.py`): per line the pieces needed, bought and left
  over, their cost, stock, lead time and alternates; a total; not-found /
  out-of-stock / unpriced flags. One MPN is one order, from the cheapest listing
  whose stock covers it, minimum order included (#588). Prices in several
  currencies are not added up without `currency` rates. Batches via the exact
  lookup. **Returns `display_only: True`; do NOT persist into a spec / fab
  package** (§4).
- **`generate_part_from_mouser`** — datasheet bridge: validate the MPN on Mouser
  (confirm it's buyable, read verified manufacturer + datasheet URL + package),
  then run `generate_part` with that manufacturer. CAD still comes from
  LCSC/UL/generators — Mouser serves none. Mouser metadata in the response is
  display-only.

Every listing carries `alternate_mpns` (from `AlternatePackagings`).
`MouserBackend.list_manufacturers()` resolves name→`manufacturerId` for the
server-side `manufacturer_id` search filter — **fetched live, never cached** (§4).

### ToS compliance is load-bearing, not advisory

The verbatim terms are archived in-repo at
`design/mouser_search_api_tos_2013-03-11.txt` (canonical:
`https://www.mouser.com/apiterms/`). Section numbers below refer to it; three
clauses shape the code:

- **§4 — no caching / recording / storing of any returned content; no
  "database of business listing information".** Mouser price/stock must NOT be
  persisted to disk. Enforced three ways:
  - the registry/provenance path is structurally safe — `fetch()` returns
    `ok=False` + empty metadata, so `adopt_artifact` → `write_provenance` never
    run on Mouser data;
  - the resolver path is **guarded** — `resolve_circuit_mpns` raises
    `kicad_mcp.authoring.mpn_resolver.ToSComplianceError` for any backend whose
    `display_only` attribute is truthy (`MouserBackend.display_only = True`),
    because that function bakes the resolved MPN/price/stock into the saved
    circuit spec. Treat `search_parts()` results as display-time; re-query live.
    (Guard reads `search_fn.__self__`; a `partial`/`lambda` wrapper would hide
    `display_only` and slip past — don't wrap the method.)
  - `compare_parts` takes Mouser's data out before it judges what it saves, and
    `record_part_selection` works from that file only (#597, "Comparing parts" below).
  - a **Mouser part number** is never carried to a symbol or a BOM
    (`authoring/distributor_pn.py`, #470), even through such a wrapper.
- **§6 — call limits ("number of calls assigned to you").** Enforced per API
  key (`footprints/mouser_rate.py`, #255): 30/min + 1000/day by default
  (constructor-overridable to the key's actual quota), counted over every
  `MouserBackend`, thread and MCP call. The per-minute ceiling blocks until a
  slot frees (the tools report `rate_limit_waited_s`); the daily one fails with
  `rate_limited: true`. Call times (nothing else; the key only as a SHA-256)
  persist in `~/.cache/kicad_mcp/mouser_rate/`, so a server restart or a
  second server on this machine does not reset the count;
  `SILKREIN_MOUSER_RATE_STATE` moves the directory or turns the file `off`.
  **Not covered:** the same key used on another machine or by another program;
  an unwritable cache directory (the count is then per process); Windows has no
  lock on the file, so two servers racing can under-count. The day is a rolling
  24 h, which may not be how Mouser resets it.
- **§1 / §5 — attribution + keep sources distinct.** Every listing's `to_dict`
  carries `source="mouser"` + an explicit `ATTRIBUTION` string and passes the
  product/datasheet links through untouched (§5 forbids obscuring them);
  surfacing rows "aggregated with third party content (without distinction)" is
  expressly disallowed (§1).

### Other notes

- **Auth is a static `apiKey` query param** (no OAuth/token cache, unlike
  DigiKey). Read from `MOUSER_API_KEY` or a key file (`docs/supplier_keys.md`). urllib
  errors embed the apiKey-bearing URL, so surfaced error strings are run through
  `MouserBackend._redact()` before reaching a caller's logs (§2 key secrecy).
- **§1 "competitive / inconsistent use" is a legal judgment, not code.** A
  BOM-sourcing tool is plausibly complementary, but Mouser reserves sole
  discretion — needs a human/legal read before production use. §2 also requires
  the registered Application to match actual usage.
- **ToS dated 2013-03-11.** §9 lets Mouser change terms by posting to
  `mouser.com/apihome`; re-check the archived copy against canonical before
  relying on specific limits.

---

## Generated and adopted parts — what the checks prove (#573–#576)

Method: `design/footprint_symbol_methodology_570.md`.

**Files that are already there (#59)**
- `generate_part`, `generate_connector`, `generate_footprint_*` and `fetch_footprint` note each
  `.kicad_sym`, `.kicad_mod` and 3D model they write in `<name>.provenance.json` beside it:
  its SHA-256 and its part. They replace a file only when that note fits it. Any other file
  is kept, the result goes beside it as `<name>_silkrein` (`_silkrein2`, ...), and a warning
  names the kept file. Use the paths in the result; the symbol names the footprint that was
  written.
- `fetch_footprint` also records in that file where the part came from. The record of a file that
  is kept stays, and the new one goes beside the new file (`provenance_path` in the result). A
  `<name>.provenance.json` that SilkRein did not write is kept as well.
- Kept are: somebody else's file, one of ours that was edited, the same name for another part
  or another maker, a link, a read-only file. `attach_3d_model` counts as an edit.
- **Output from before these notes is kept too**, because it cannot be told from the user's,
  unless a generator draws exactly the same again. The first rerun into an old `out_dir` gives
  `_silkrein` files. Move the old ones away to get the first names back. Deleting
  the `.provenance.json` files has the same effect.
- KiCad's own symbol keeps the link to KiCad's own footprint, as before. A file of an
  installed KiCad library is never written, and may have no copy beside it (SR-3077).
- The shared `<library_dir>/<namespace>.kicad_sym` holds many parts, so it has no such note:
  a different symbol of the same name in it is replaced, with a warning (SR-3081).

**Verification**
- `verification: confirmed` means the lands agree with a KiCad footprint of the part
  number or the package, that the footprint's own pin-1 or cathode mark is at the right
  pad, and that a DIP's rows fit its body. It never covers pin names against the datasheet.
- A tab or exposed pad under another number than KiCad's (onsemi's DPAK tab is 4, KiCad's
  is 2) is `unconfirmed`, for a person to check. So is a DIP without a body size, a drilled
  part whose body sits elsewhere against its holes, and lands of an SOIC under the name of
  a TSSOP.
- Every warning of the consistency check holds a part at `unconfirmed`, unless KiCad's own
  footprint has every land in the same place. A footprint a user drew does not settle it.
- The tab and the middle lead of a DPAK, D2PAK or SOT-223 on two nets is a question, never a
  refusal. A BSP75N really has the two apart. Packages whose tab is an outer lead, SOT-89-5
  and tab packages with seven or more leads are not asked about.
- The names for small and odd packages (SOT-583, SOT-883, DFN1006-3, PowerPAK, TDSON, LFPAK)
  and 31 NXP outline codes come from a table in `package_reference.py`. The NXP codes were
  written from memory and not checked against NXP's list.
- A leaded body that differs from the reference by up to 0.9 mm and 25 % per side is only
  noted, because vendors draw it with or without mould flash.
- A footprint without a pin-1 or cathode mark is not checked for one. A few correct KiCad
  footprints (some PLCC-4 LEDs, eDIP-12B) stay `unconfirmed` because of theirs.
- There is no package reference for DirectFET, vendor-code package names or TO-220 with
  four or more leads, nor for a bare part number sold in several packages. Those parts
  are at best `unconfirmed`.
- The footprint DRC uses the fab profile `jlcpcb_hdi_6layer` (0.0889 mm clearance). A
  clean result does not mean that a cheaper fab accepts the footprint.

**Footprints**
- An exposed pad's paste is windowed at about 65 %. Thermal vias are drawn only when
  `thermal_via_recommended` is set.
- A part is turned to KiCad's pose (leads left, tab right), never mirrored, and the build
  says so. Check the rotation in the placement file, not against the datasheet drawing.
- Leads that share the slug's land (PowerPAK SO-8, TDSON-8) become one land under the
  lowest number, with a warning. A plain `SO-8` reading without pin names is refused.
- A mirrored ball grid or LGA is a warning, not a refusal. Four Bosch LGAs that really run
  clockwise get it too.
- A lead lost from the pads, the pin count and the pin table at once shows only against the
  package name, or as an empty place in a row or opposite another lead. A package with leads
  that are really cut off (MSOP-12-16, a BM83's pads 51 to 55) gets the same question. A
  package with one row shows nothing.
- A lead off its row or its pitch is a warning. In a part with three leads, and in some with
  four, it is not seen.
- Rows of lands that do not suit the body, a ball field larger than its package and a pin 1
  that is not at the end of its row are warnings. Two correct stock footprints
  (`MPS_QFN-18_2x3mm`, `LGA-28_5.2x3.8mm`) get the last one.
- Which side of a body runs along the leads is worked out from the lands. The outline is
  crosswise for about 300 of 2,295 non-square stock footprints, mostly inductors, transformers and
  modules; the build warns, and the copper is not affected.
- An SSO-8 whose last lead is cut off is refused.
- A diode whose reading names neither end gets its mark at pad 1 and a warning.
- A slotted plated hole becomes a round hole of the larger size, with a review reason.
- A height limit is only a drawing on `Cmts.User` and a warning. No DRC rule checks it.
- `vqfn_rhl0020a` and `wqfn_fcrlf33` return TI's lands since #1114. A board made with an
  earlier `RHL0020A` or `WQFN-FCRLF-33` from them has pads up to 0.15 or 0.51 mm off.
- `qfn18_udcf` (LT8640) returns Analog Devices' land since #1114, **turned a quarter turn**:
  pin 1 is at the top of the left column, as the data sheet's pin configuration draws it,
  where pins 1 to 6 ran along the bottom. A board that reuses a rotation saved for the earlier
  land needs 90 degrees more, and its lands were up to 0.1 mm from the drawing's. The
  drawing gives no mask opening and no paste windows; those follow the board's own rules.
- `vqfn20_rhl0020a` has 0.185 mm between pad 21's fingers and pads 1, 10, 11 and 20, as TI
  draws it. A board with a 0.2 mm clearance gets four DRC errors there.
- CERN's libraries (#827) have few recent parts: 6 of the 24 in `tests/datasets/live_parts`.
  An exposed pad may be the size of the mask opening: TPS54331DDA has 2.4 x 3.1 mm where
  the datasheet prints 4.89 x 2.94 mm of copper. Many connectors have no courtyard. Of 647
  order codes there are several footprints, and `generate_part` refuses until `cern_part`
  names one. Its IPC-7351 names are read, so most lands are compared with KiCad's; that
  check passes the small exposed pad above. An `input` pin may be a supply (31 of 884 compared), which ERC does not see.
  The commit is pinned in `footprints/cern_library.py` and moves only by a change there.
- LCSC parts are EasyEDA community drawings, often turned against KiCad's. The
  verification says so when it finds it; check the rotation in the placement file.

**Symbols**
- Pin types guessed from names alone match KiCad's for about 60 % of the pins of its stock
  symbols (measured without processors), so ERC is only as good as the directions the
  extraction gives.
- An adopted symbol gets a type only where the part's names settle it. SDO, OUT, SW, VBAT
  and VREF stay `unspecified`; ERC warns about them, and an input fed only by such a pin
  reports `power_pin_not_driven` although the circuit is right.
- Two outputs with one name (both `OUT`) in a part drawn as one body count as one node, so a
  short between them is not reported.
- Logic whose names carry no gate index, decoders and transceivers are drawn as one body.
- A pin called VCC or GND that was read as another kind of pin keeps its type, with a warning.
- Contacts of analog switches and multiplexers are passive, so ERC does not check them.
- An exposed pad whose net the datasheet reading does not state is passive, so ERC does not
  check it. Reserved pins are passive too. The warnings name both.
- An output is open-collector only when declared or in the listed families. Any other
  comparator counts as push-pull, so a wired-OR of it gives a false `pin_to_pin` error.
- A second pin of one supply or switch output is passive, as in KiCad's libraries.
- Op-amp pins carry KiCad's names (`+`, `-`, `V+`, `V-`, unnamed output). Wire them by
  number, or look the datasheet's name up in `pin_renames` of the `generate_part` result.

**Datasheet input**
- Finding the pages and the package variant needs a text layer. A scanned datasheet gets its
  first 5 and last 12 pages and a review reason.
- KiCad's libraries name the wrong package for a few parts (THVD1450DR, some DAC855x). They are
  caught only for TI and LTC order codes in the tables of `mpn_match.py`.
- Two or more exposed pads without printed numbers are numbered in reading order, with a
  review reason.
- When a model reply breaks off midway, its output tokens are not known, so the reported
  cost is too low by that much.
- A base part number with several packages is not guessed: all drawings are sent, up to
  a page limit, the result says so, and the part is `unconfirmed`. Give the full order code.
- Checkpoints written before #576 have no `pages_sent`; their `source_page` counts the
  pages of the excerpt.
- The request schema was checked against the documented limits, not against the live API.
- Entries registered before #576 keep the KiCad library id as their catalog id, so
  registering such a part again adds a second row.

---

## Vendor BOM variants — formats and distributor numbers (#470)

- **Every vendor format is checked, only Mouser's and DigiKey's by an upload.** Read 2026-12-23:
  `jlcpcb` against JLCPCB's two help pages, `pcbway` against the README and the upload
  file of PCBWay's own KiCad plug-in, `lcsc` against LCSC's BOM page and its template
  file, `digikey` against what DigiKey's staff wrote on its forum, its KiCad add-on and by
  uploading a three-part file, `mouser` by uploading a three-part file as far as the mapping screen. `generic` is the
  caller's. Each `bom_reports[variant]` has the pages, the date and what is open
  (`format_checked`, `format_note`, `format_basis`; source: `fab_bom_formats.py`).
- **An LCSC code is compared with the symbol only under `jlc_catalog=True` (#691).** Then
  `bom_reports["jlcpcb"]["part_check"]` lists each line as `match`, `differs` or
  `not_checked`, and the last two are warned about (a line without a code only as an empty
  column). Compared: the part number, packing codes aside; the
  package's kind and lead count, and the body where both names state one; the value of an
  R, C or L with the one in the catalog's description. Not compared: manufacturer, tolerance,
  voltage, power, dielectric, exposed pad, pin order. A part number that only begins the
  other (`AMS1117`, `AMS1117-3.3`) is `not_checked`. So is a part other than R, C and L
  whose symbol has no `MPN`. Reel letters the packing table does not have (Murata's last letter)
  read as another part. Tested with typed-in catalog answers, not against the live catalog.
- **Mouser has no field for reference designators.** `bom.mouser.csv` keeps the column for
  the reader; leave it unset on Mouser's mapping screen. "Customer Part #" is cut at 21
  characters.
- **Set all six of DigiKey's columns yourself.** Tried 2026-12-23, not signed in: every column
  starts at "Skip", also with DigiKey's own names, and the choices are not remembered. It
  lets you continue without a quantity and then leaves it blank. Choose row 2 as the first
  part (row 1 has the column names) and set each column of `bom.digikey.csv` to the choice of
  the same name: with only the part number and the quantity, NE555DR had "Multiple matches
  found". A second upload was added to the first list; check the list before you order.
- **What DigiKey's upload does without a message.** Read in the page's script 2026-12-23, not
  tried: it cuts Reference Designator at 255 characters and Customer Reference at 48, and
  looks a line with no part number up by its Customer Reference, where we write the value
  ("10k"). A list made without signing in takes 300 lines. `bom.digikey.csv` is
  not changed for any of these: each gives a warning, and
  `bom_reports["digikey"]` has `too_long` and `no_part_number` (the part lines). The label
  on the bag prints Customer Reference, not the designators.
- **The `DigiKey` cell is empty unless you ask for the numbers.**
  `resolve_circuit_mpns(keep_digikey_numbers=True)` writes them to the circuit and a
  build then to the symbols. Without it they are only in the report the call returns,
  as they are in the design orchestrator's `part_selection`, `find_parts` and
  `resolve_supply`; copy one into `properties["DigiKey"]` by hand if you may. The
  number is for one MPN: change `mpn` in the spec and the build drops it, says so
  once in the result's `warnings`, and the BOM lists the line as unfilled. A
  direct `parse_spec` call drops it silently. An `MPN` edited in KiCad after the build is not seen: clear the
  symbol's `DigiKey` field too.
- **It is the packaging with the smallest minimum order in DigiKey's answer**, so
  usually cut tape. That is not the cheapest one for a large order, and the build
  quantity is not considered. `price_breaks` and the minimum order in a DigiKey
  listing are that packaging's too. A number whose minimum order is above what one
  board uses gets a warning in the build result and an entry in
  `bom_reports["digikey"]["below_minimum_order"]`; the minimum comes from the
  symbol's hidden `DigiKey_MOQ` property, so a number typed by hand is not
  checked. The cell still holds the number.
- **DigiKey's API agreement limits what may be kept, and only part of that is
  enforced.** The API User Agreement (`developer.digikey.com/api-user-agreement`; the
  project owner supplied its text on 2026-12-23) allows internal purchasing use (§1,
  §3.1). It forbids passing the data to third parties (§3.2 iv), building your own
  database from it (§5.1 e) and bulk download (§5.1 d), wants it attributed (§5.1 b,
  c), and wants it deleted when the agreement ends (§7, §9). This is our reading, not
  legal advice. Enforced: DigiKey's part numbers stay out of a schematic by default
  (above). **Kept on purpose, for internal use** (project owner's
  decision, 2026-12-23), and so not enforced: what else ends up in files where DigiKey gave it:

  - `resolve_circuit_mpns`: `unit_price`, `stock`, `package`, `manufacturer` and
    `datasheet_url` in the circuit. A build writes the last two to the symbols.
  - `compare_parts` and `compare_solutions` (page, CSV and JSON), and the reasons in a
    recorded part selection.
  - `record_trace_check`: the whole tool result, under `<trace>.evidence/`.
  - A part or footprint fetched through DigiKey: its part number in `.provenance.json`, in
    `catalog.json`, in the file names, and in the `.fetch_scratch` folder beside the library.
  - A supply cassette in record mode.

  Keep those files inside your organisation, and delete them if
  your agreement with DigiKey ends. The DigiKey answers under `evals/cassettes/` are
  invented, and say so.
- **The `Mouser` cell never fills from a search.** Mouser's API terms (§4, above)
  forbid storing it, so the column holds only what a person typed.
- **`Mount_Type` (PCBWay) is the footprint's `(attr smd|through_hole)`.** A
  footprint that declares neither is left empty; PCBWay's plug-in writes `tht`
  there.

---

## Pluggable part-search backends + parametric filtering (epic SR-335)

Part *search* is a registry (`footprints/supply_backends.py`) that
`find_parts_all` iterates; a third-party plugin can join via a
`silkrein.supply_backends` entry point (opt-in `SILKREIN_LOAD_PLUGINS`). See
`docs/writing_a_vendor_plugin.md`. Current limits:

- **DigiKey pushes parametric filters down server-side (SR-368).** When
  `find_parts_all` gets typed `filters` + a `part_class`, the DigiKey adapter
  (`capabilities().parametric == True`) discovers the query's `FilterOptions`,
  resolves each triage field to a DigiKey `ParameterId`/`ValueId` at runtime
  (no hardcoded ids — the field→parameter-name map already lives in
  `CLASS_ATTRIBUTE_MAPS`), and re-queries filtered — reporting
  `sources["digikey"]["filtered"] == "server"` (or `"partial"` when some
  constraints can't be expressed and fall back to the client pass, recorded in
  `parametric_pushdown.{pushed,residual}`). `find_parts_all` still re-applies
  every constraint client-side over the merged set, so a partial push-down is
  never a silent drop — the server pass is a *narrowing*. Mouser stays
  keyword-only (`parametric == False`); LCSC is resolve-only. The
  `FilterOptions` response schema is parsed defensively (parser tolerant of
  several key spellings), and no live round-trip runs in CI. `CatalogFileBackend` (SR-332) remains the
  reference non-distributor `parametric=True` source.
  Since #696 the request has the shape of DigiKey's published OpenAPI document (one
  `ParameterFilterRequest` with one `CategoryFilter`); before, it was a field that document
  does not have. A request names one category, so the constraints of another are left
  to the client pass.
  Since #886 the filter is built inside a category: DigiKey lists parameters only for a
  search inside one, so an extra call asks for those of the category that most of the first
  hits are in. The filtered search then sees that category alone; `source.category` names it,
  and a warning says when some of the first hits were in others. A value is left out only
  where the whole requirement, operating point included, rules it out: a dropout given at 1 A
  does not for a 0.5 A project. DigiKey
  matches a `UnitOfMeasure` parameter by its number: asked for the unread `0.1 µF/m` it gave
  every 0.1 µF part. Such a value is judged by the quantity it starts with, so a part listed
  so is left out where that fails. `let_through` and a warning name a limit that filtered
  parts fail on a value that was not asked for. Checked live for LDOs, op-amps, bucks and
  MLCCs, two limits each: of the first 50 filtered parts none failed one, and every first
  keyword hit of the category that the filter left out did. Other classes are not checked
  live.
- **`triage_parts`' own search reads at most 4 pages (#696).** With no `candidates` it
  makes up to `MAX_SEARCH_CALLS` (4) API calls of `limit` listings each (50 at most):
  by relevance, one of a single listing for DigiKey's parameters (#886), then with the
  constraints pushed down and, where the first priority is
  `price` or `stock`, sorted on it (DigiKey), then the next pages. Mouser takes neither a
  filter nor a sort and is only paged. On any other first priority the pages come in the
  distributor's order. `source` has `total`, `returned`, `calls` and `sorted_by`, and a
  warning says "best of N of M" when more listings match than were read, and that no filter
  was in force where none was (#886). The result lists the
  `limit` best parts; `counts` has all that were judged. DigiKey's filter, sort and
  paging, and Mouser's paging, are tested against fakes only: a refused filter or
  sort falls back to relevance order and is named in a warning. DigiKey may list parts
  without a price first when it sorts on price.
- **A spec without `availability` rules nothing out for lifecycle or stock (#696).** A
  best part that is obsolete, not for new designs or out of stock is named in `warnings`;
  it stays first. An unknown lifecycle or stock is not named.
- **Parametric class coverage is data, not exhaustive.** `triage_parts`'
  `CLASS_ATTRIBUTE_MAPS` (`footprints/triage_classes.py`) covers 18 classes; an
  unknown `part_class` lists them. Only the `opamp` and `adc` DigiKey
  `ParameterText` names were captured from a live payload; for the older `ldo`,
  `buck`, `mlcc` and `resistor` names (SR-12) no capture is recorded. The names of
  `mcu/wireless_soc/wifi_module/cellular_module` (SR-331), of all of
  `inductor/boost/buck_boost/power_module/comparator/voltage_reference/load_switch/mosfet`,
  and of a few fields of the older classes (a buck's quiescent current and
  temperature range, an op-amp's noise density and input range, #591) are **not
  checked**, nor are the texts they are expected to hold (`11A (Ta), 52A (Tc)`,
  `3.7A (Switch)`). `class_vocabulary` lists them as `unverified_fields`. A name
  that is wrong lands the constraint `marginal` ("missing field"), never a silent
  pass. Verify against a live search before trusting such a result.
- **What the new classes' fields do and do not say (#591).** An inductor's
  `saturation_current` is not comparable between makers that define it at another
  inductance drop, and that drop is not read. A MOSFET's `drain_current` is the figure
  at 25 °C ambient as listed, or one without a mark; `drain_current_case` is never used
  for it. Voltages, currents and charges of a MOSFET are compared by size, so N- and
  P-channel parts rank together unless `channel_type` is constrained, and positive and
  negative regulators do as well (a warning says so). `Voltage - Input` limits of a
  negative regulator keep their sign. An `operating_temperature` marked `(TJ)` is the
  junction's and is judged as it stands, with a note. A listed gate threshold is a
  maximum, so a wanted minimum is `marginal` at best. A tolerance in nH or pF is not
  converted to %, and is unknown to a ranking. A light-load mode is compared by
  meaning, not by its words; where the text does not tell ("PWM/PFM" against a wanted
  forced PWM), the check is `marginal`. An output or gate rating with two signs is read
  by its smaller side: `-10 to +20 mA` is 10 mA, `+6V, -4V` is 4 V. A gate rating that is
  enough on one side only is `marginal` and names both, since the side a circuit drives
  is not known. A negative figure alone under MIN (an offset of -5 mV) is an error of that
  size. Hyphens and spaces are not compared (`Open Drain`, `Open-Drain`). Inductor and MOSFET packages with no size in
  the name or the size parameter are of unknown size.
- **A supply current counts for the whole package (#591).** `60µA (x4 Channels)` is
  240 µA, and `quiescent_current_per_channel` is the figure for one. Without that mark
  a listing's figure is taken as the package's, which it may not be: the check's note
  and `field_sources[...].basis` say so. A datasheet row given per amplifier for a
  part whose number of channels is not known is `marginal`. Where vendors give different
  numbers of channels, the one that makes the current larger counts. A filter's power budget
  counts one whole package per stage, as the emitter places them, so a dual whose
  second half is unused counts in full.
- **A number in a constraint needs its unit (#591).** `output_current >= 300` is
  refused, for it may be mA or A; it was read as 300 A. A name that says the unit
  (`gain_bandwidth_hz`, `supply_voltage_v`) or a quantity with one usual unit (%, dB, °C)
  needs none. A bare number for `input_noise_density_nv_sqrthz` is in nV/√Hz.
  `resistance == 10000` is refused as well, and so is such a number in a filter of
  `find_parts_all` or a requirement of `find_alternates`. Where a listing gives a
  tolerance in pF or nH, a bare number for it, which means %, is `marginal`.
- **A switching frequency given as a range is one the board can set (#591).** `100kHz ~
  2.2MHz` meets `== 500 kHz`. A listing does not tell a range the board sets from a
  spread between parts, so a wide tolerance passes the same way. `find_alternates` does
  not know the frequency a board runs at: a second part whose range overlaps the
  original's and does not cover it is `unknown`, and only one with no common frequency
  fails.
- **A loss compared at different conditions is named, not corrected (#591).** With no
  `operating_point`, `rds_on` at a 10 V gate ranks against one at 4.5 V, and an
  efficiency at 5 V in against one at 12 V. `warnings` names the parts at each
  condition and the key to state; state it, and a value given elsewhere is `marginal`.
  The warning reads one value per part, the one that was ranked. A rejection or a noise
  given at different frequencies is named the same way.
- **Efficiency, thermal resistance and the like come only from a datasheet table
  (#591).** `class_vocabulary` lists them as `datasheet_fields`, and a constraint on
  one without `electrical_characteristics_dir` is refused. Efficiency is mostly
  printed as a curve; `extract_characteristic_curves` reads those (#593), and triage takes
  only a converter's loss from them: a constraint on `efficiency_pct` still needs a
  table's row. A row whose `quantity` is unknown is
  skipped and named in `datasheet.problems`; any other fault still refuses its table.
  The extractor sends the pages of the electrical table only, so limits, thermal
  resistance and temperature ranges printed on another page are missing. Its prompt
  for the quantities of #591 has not been tried on a model.
- **`triage_parts` prices one piece unless the spec has a `build` (#579).** Without
  one, `price_basis` says so, and the ranking is run again for builds of 10, 100,
  1,000 and 10,000 pieces, with their minimum orders and stock. One piece is taken
  from the vendor offer that keeps to the stock floor; when that offer is in a
  currency without a rate, price is refused or left out, as for any mixed list.
  Where another part wins, `price_basis.best_at_quantity` lists the winner at each
  such quantity, and `warnings` names each other winner once, at the smallest of the
  four it wins. A quantity no part could fill is not listed. If that was not checked
  (a vendor offer in a currency without a rate), the warning says why. With one, the
  need is priced as it stands: a split fills from the cheapest vendor first, one
  packaging each, rather than searching for the best split. Whether the need can be
  bought counts every offer: `price` is unknown when only an offer without one can
  fill it, and the stock check is `marginal` when only an offer with unknown stock
  could.
- **`triage_parts`, `price_bom_mouser` and `estimate_pcba_cost` price an order by the
  same rules (#579, #588)**, so the same limits hold. None looks for a cheaper order
  by buying *up* to the next price break, and none knows an *order multiple*: a
  reel-only part needed at 3,500 with a 3,000 minimum is priced as 3,500 pieces, not
  two reels. Exchange rates come from the caller; none is fetched. The two BOM tools
  do not split a line over several listings; it is flagged short instead.
- **What `estimate_pcba_cost` takes for one order (#588).** BOM lines that share an
  LCSC number, an MPN (in any case; `LM358-DR` and `LM358DR` count as two parts, as
  `SMBJ5.0A` and `SMBJ50A` are), or (with neither) value and footprint; one MPN
  under two LCSC numbers, or at two stated prices, is two orders, and a line that
  gives only that MPN joins the one with the lowest LCSC number. It sees a
  hand-filled line's stock only if the line gives `stock`. A line priced as another
  part, because the distributor search had no priced offer for its MPN, has
  `other_part` set and is named in a warning; a line with only a value is priced as
  the best keyword match, named in `priced_mpn` alone.
- **Only DigiKey listings carry several packagings (`packagings`, #579, #588).** They
  come from `ProductVariations`: the listing itself quotes the smallest minimum order
  (`max_moq` without a `build` reads that one), and a build or a BOM line picks among
  all of them. Elsewhere a reel is known only as a listing's minimum order. The
  per-packaging stock (`QuantityAvailableforPackageType`), the packaging name and the
  Digi-Reel fee are read under the names the V4 API is understood to use, which were
  not checked against a live response; without the first, the product's stock counts
  for each packaging. Packagings of one part are never added up as separate stocks.
  The Digi-Reel fee only breaks a tie with cut tape and is in no cost.
- **A Mouser price such as `1,234` can be read two ways (#588).** The other prices
  of the listing decide, then its currency: comma decimal for EUR and similar,
  dot for the rest. A listing whose only price is like that, in a locale that
  writes its currency the other way (euro prices in English), is misread.
- **Values are matched to your operating point only if you state one (#580, #590).**
  Without an `operating_point` in the spec, a table that gives a typical value or a
  supply span at several conditions that disagree is `marginal` and names each row, and
  a guaranteed min / max takes the worst row, even one outside your temperature range.
  With one, the row given there is read. A value given elsewhere, or that does not say
  where, is `marginal` at best; no value is scaled from one condition to another.
  Distributors state few conditions, so most of their figures are then `marginal`, and
  `selection_ok` is false for a part that has nothing better. Temperature decides only
  when you state `ambient`, and ambient and junction temperature are read alike:
  self-heating is added only in the computed fields below (#594). Load, gain and other conditions outside supply,
  input, output, load current, common mode, gate voltage, frequency and temperature are
  shown, not compared. A condition in words or relative to another pin (`VIN = VOUT +
  0.3 V`, `VCM < (V+) - 1.4 V`) is not read and counts as not stated, even in a table
  of your own unless its row has `measured_at`. The same holds for a list of values
  (`VS = 1.8 V, 5 V`), and the check says that the condition is in a form that is not
  read. An op-amp's common mode counts from its negative rail, so one given on split
  supplies is moved by half the supply. `VCM = VS / 2` is read as half of *your* supply; on
  split rails it is not read. An offset, a bias current or a rejection that does not say its
  common mode is `marginal` once you state `input_common_mode` (#675). A supply given as two rails (`VCC = +15 V, VEE =
  -15 V`) is not read either: state it rail to rail (`±15 V`, or `measured_at` with 30 V).
  A typical passes a check, with a note that
  nothing is guaranteed, where the distributor's figure is a typical too (bandwidth,
  slew, noise, offset, supply current, an op-amp's output current), whether it comes
  from the listing or the datasheet, and for a regulator's or a reference's PSRR, for which
  no maker states a minimum (#817); elsewhere a value that is only typical (a
  regulator's accuracy or output current) is `marginal`. So is a typical given at your
  supply when a guaranteed limit at no stated supply, or at another one, fails; a limit at
  another frequency or temperature is not held against it. An adjustable regulator's
  dropout, accuracy or PSRR that does not say its output voltage is `marginal` once you
  state one; a fixed part's, or one whose output is not listed, is taken as its own. A part
  whose own supply, output voltage, load, gate, temperature or input range does not cover the
  point is `marginal` and named in `warnings` (#816), even where it meets every constraint. It is
  not ruled out, since the point does not say how the part is wired: state the limit as a
  constraint for that. A MOSFET's drain-source rating is held against the supply alone, without
  a margin for ringing, and one that never sees the supply is marked all the same. The load is held against a MOSFET's drain current and an inductor's saturation and
  heating current as they are listed, not against a peak. A key that no field of the class
  depends on is named there too. The units after a distributor's `@`
  are taken at their word: `@ 500mA` is the load (a MOSFET's drain current), and a bare
  voltage is the supply only for an op-amp or a comparator, and the gate voltage for a
  MOSFET. A `range` with only one of its two limits in the table fails when that limit
  is outside it. If that limit passes but another row's typical does not (1.5 MHz at
  1.8 V beside a 10 MHz minimum at 5 V), the check is `marginal` too. Two tables of one
  MPN, equally reviewed, are read as one table with all their rows, and `warnings`
  names them.
- **What a part looks better for ranks it back, and only that (#720).** Of two values that are not
  given at your operating point, one that may flatter its part comes after one that does not,
  whatever the numbers: an offset at 25 °C (or that names no temperature) after one given over
  your range, a dropout at a tenth of your load, a loss estimated from RDS(on) after one read
  from an efficiency plot. The size of the effect is not estimated, so 150 µV over the range come
  before 5 µV at 25 °C. A condition that is only another one (an offset at 5 V for your 3.3 V)
  moves no value back; the reason then says that the conditions differ. `weighted` and
  `pareto` count the flattered value as missing beside one that is not.
- **A figure given at another condition still ranks after one given at yours (#590, #927).** That
  can put a worse part first. Where nothing says that the other condition flatters the figure, and the
  part would come first if it counted, `warnings` names the part, both numbers and the field; look
  the figure up at your operating point. A `pareto` reason lists what was not compared. The supply
  current per channel of an op-amp or a comparator at a higher supply counts as an upper bound for a
  lower one, and one at a lower supply as flattered. That is an assumption about amplifiers, not read
  from the part's curves. It is not made for a regulator (more current near dropout) or a converter
  (less at a higher input), nor for the field they share with amplifiers, the whole package's
  `quiescent_current`: rank op-amps on `quiescent_current_per_channel`.
- **Without any price, stock or minimum order nothing is said of quantities (#928).**
  `price_basis.basis` is then `none`. If one candidate has such a figure, the check runs for all, and
  the parts without one count as unknown.
- **A linear regulator is held to the room it has (#814).** A listed dropout larger than the
  lowest input less the output makes it `marginal`, also where the dropout is given for more
  load than yours: it is less at yours, but by how much is not estimated. Where the dropout is
  given for less load or none, is typical, or is not listed and there is less than 2 V of room,
  `warnings` says that it is not known. A dropout grows with temperature, which counts only
  as far as its row says. This needs `input_voltage` and an output voltage.
- **A MOSFET without an on-resistance at your gate voltage is `marginal` (#815)**, as its
  threshold says only when it starts to conduct. The value itself, or DigiKey's `Drive Voltage
  (Max Rds On, Min Rds On)`, has to be given at your lowest gate voltage or less; one that
  names no gate voltage, or that is not listed, does not count (#835). With the
  second alone `warnings` says that the resistance there is not known: the figure shown is
  another gate voltage's.
- **An amplifier's input range comes only from a saved table (#675).** No distributor lists it,
  so `warnings` names a part whose `input_headroom_low` / `input_headroom_high` do not take your
  common mode, and a saved table that lacks them; of a bare listing it says nothing.
- **A supply range given at 25 °C alone is held to the part's operating temperature range
  (#723).** Every row under a "TA = 25 °C" heading has that temperature, a supply range too. With
  `ambient` stated it `meets` when `operating_temperature` (a listing's or a saved row) covers
  the ambient, and the note says so; without one it is `marginal`, and the note says to look it up.
  A row for a range of temperatures keeps its own, and of two rows the one that covers the ambient is
  read. A maker that marks only the rows that hold over temperature, and leaves the supply range
  unmarked, means 25 °C: that is not noticed. No other quantity is read this way.
- **A switch current limit is held to the peak or the valley only if you ask (#727).** Give the
  constraint `senses: peak` or `valley`: a limit of the other kind, or one that does not say, is
  then `marginal` whatever its value. No listing says it, and a saved row does only in its own
  `senses`; its name ("High side current limit") is not interpreted. Without `senses` in the constraint
  the lowest row decides, as before, but rows of two named kinds that give different verdicts are
  `marginal`.
- **Offset drift is a remark, not a verdict (#678).** With `ambient` stated and an offset given at
  another temperature, the check's note says what the table's own drift row (in µV/°C) would add.
  The check stays `marginal` even where the sum is within the limit: a drift is an average over
  its range. The sum leaves out the common-mode and supply error. To limit
  the drift itself, constrain `input_offset_drift` (#713).
- **An op-amp is checked for stability only if you state its gain (#713).** Give
  `operating_point.closed_loop_gain` in V/V, 1 for a buffer and negative for an inverting stage:
  each part's `min_stable_gain` is then held to the noise gain (2 for a gain of -1), and a part
  for which no table gives it is `marginal`. No distributor lists it, and it often stands only in
  the text of the first page, which `extract_electrical_characteristics` mostly leaves out: ask for
  that page with `pages`, or add the row by hand. A capacitive load, the feedback network and the
  layout can make a stage oscillate that passes. `open_loop_gain_db`, `phase_margin`,
  `input_offset_drift` and `input_current_noise_density` come only from a table too; the load or
  capacitance a gain or a margin was measured with is not compared. Settling time,
  capacitive-load drive, distortion and the AEC-Q grade are still no fields.
- **A ceramic capacitor is held to the voltage across it only if you state one (#713).** For an
  `mlcc`, `operating_point.supply`, `input_voltage` or `output_voltage` is that voltage (the highest,
  if several are given). A class II part (X5R, X7R, ...) that passes `capacitance` at 0 V is then
  `marginal`, and so is one with an unknown dielectric, until its record has `dc_bias_curve` or
  `effective_capacitance`; nothing is estimated here, and nothing taken off for tolerance,
  temperature or ageing. No distributor gives either figure, so a search alone always ends
  `marginal`. Without a stated voltage the check is at 0 V and a warning names the parts.
- **A `weighted` score is a geometric mean of ratios (#713).** Ten times worse scores 0.1, whatever
  else is in the list, so a third part does not turn the order of two that have every value. What has
  no ratio has a fixed scale instead, which is this tool's choice and stands in the result: 20 dB as
  a factor of ten, 10 K and ten times the stock as a factor of two, 1 V of headroom as a factor of
  ten. Three things can still depend on the list: a missing value scores 0.001, or as the worst value
  present if that is lower; a value that is not given at the operating point counts as missing
  once another part's is given there (#590); and junction temperatures that the board model cannot
  tell apart are grouped from the best part down (#594).
- **Without an `operating_point` a figure passes wherever it was measured.** `warnings` says so
  and names what passes on a typical figure alone (#678); the status does not change. With a
  half-filled one it names what passes at a single temperature, supply, load or common mode that
  you did not state.
- **A saved curve keeps the conditions that were read when it was extracted (#677).** A file from
  before a caption could be read still lacks that output voltage, or a frequency printed alone
  (#721): delete it and extract again.
- **Package sizes are nominal outlines, not land patterns (#583).** `package_size`
  compares body length by lead-tip-to-lead-tip width (the body itself for a chip or
  a leadless part). A courtyard is larger for every package. A name that fixes no
  size (`DSBGA-6`, `WLCSP`, `Module`, `LQFP-48`) is unknown unless the string gives
  one: it ranks after the known ones and the reason says "unknown" (`weighted`
  scores it as a thousand times larger than the smallest one).
  SOIC, MSOP, TSSOP and SOT-23 names cover several bodies: a stated size
  (`16-SOIC (10.3x7.5)`) is used, with the leads added, and a stated width alone
  (`7.50mm Width`, in either DigiKey package parameter) picks the usual body of
  that width. A width or a lead count that is not in the table is unknown. SOT-223, TO-261,
  SOT-89, TO-252 and TO-263 keep their outline with their usual lead counts (#819).
  A bare `DFN-8` or `QFN-20` is taken as the usual body for that lead count, and
  the check says so. With no size and no width such a name is read as the usual
  body: an 8-pin VSSOP counts as the 3 mm wide one, not the 2.3 mm.
- **`find_alternates` compares package bodies by what the listings state (#694).** Two
  parts with one package name are `same` only when the name fixes one body
  (`SOT-23-5`, `0603`, `TO-252-3`) or both listings state the same one. A bare `SOIC-8`,
  `SSOP`, `MSOP`, `SOT-23-3`, `DFN`, `QFN`, `LQFP` or `Module` is `unknown`, so such a
  part is a `drop_in` only with a width or a size in one of its package parameters, or
  with a KiCad `footprint` on both records. A thin SOT-23 (`TSOT`) counts as another
  package, though its pads nearly match. Lead pitch and the exposed pad are not
  compared: check them in the two datasheets' land patterns.
- **Listings are merged by part number alone (#581).** `find_parts_all` joins
  `parameters` over vendors and judges the least favourable where they differ
  (`parameter_conflicts`), but it does not check that the maker is the same: two
  makers' parts under one number become one candidate, and each `vendor_offers`
  row gives its `mpn` and `manufacturer`. Punctuation and case are ignored but for a
  decimal point (`SMBJ5.0A` is not `SMBJ50A`). Listings in several currencies are
  not compared by price in the merge: the preferred source's comes first, and
  `triage_parts` picks the cheapest once the spec gives `currency` rates. Only DigiKey's parameter names are read, so a
  vendor that names a parameter otherwise contributes no value and no conflict.
  A parametric source that drops a part itself (a catalog, a plugin) takes its
  value out of the merge; DigiKey's own listings are kept only if its first,
  unfiltered page held them. DigiKey's lead-time key is unverified against a
  live payload, so an empty `lead_time` may mean the key is named otherwise.
- **A regulator's `output_voltage` is read from three DigiKey parameters (#582).**
  With neither a maximum nor an output type the voltage is taken as fixed, and the
  row's `output` says that is assumed. A datasheet table found by a shorter part number (a
  family's) does not replace a listed output voltage. Where one vendor says fixed and another
  adjustable, the check names both and a datasheet's `output_voltage` is not read. An adjustable part with no maximum is
  `marginal` above its reference. The span is what the part can be set to; whether it holds
  that from your input is the dropout's to say (#814). A list of several
  outputs (`1.8V, 3.3V`) is not read and leaves the field missing. When
  `triage_parts` searches by itself, the rail's voltage is one of the keywords,
  which favours fixed parts: to compare adjustable ones, search for them with
  `find_parts_all` and pass both lists. `find_alternates` with a `requirement`
  does not compare how high the original's output goes; for a part in another
  package that needs other feedback resistors it says so in `parameters.note`
  and does not reject it.
- **`synthesize_design` never simulates the picked op-amp (#700).** Every op-amp
  runs as KiCad's generic `kicad_builtin_opamp` (GBW 400 kHz, 10 mV offset). A
  design with op-amps that meets the mask has `status: "verified_generic_model"`;
  `"verified"` is left for circuits of R / L / C only (ideal values). The result's
  `simulation_model` and the trace evidence name the model and the parts it stood in
  for. The trace still counts the mask as met: its verdict is `mask_check.ok`.
- **`synthesize_design` picks an op-amp on listing figures (#584).** A part must
  pass the filter's own `opamp_check` with the numbers its listing publishes. A
  figure the listing leaves out (a supply limit, slew, noise) is named in the
  selection's `unverified` and in `warnings`, and the part is still picked; a supply
  minimum is enforced without its maximum. Distributors publish no rail-to-rail
  *input*, CMRR or unity-gain stability: an input range that decides the check is
  named the same way, the other two are not. Listings rarely say at which supply
  bandwidth, slew or noise was measured: a pick whose figures are not given for the
  design's supply is `marginal` and names them there (#590). An unstated `signal.v_peak` is taken as
  1 V, less where the output would come within 0.1 V of a rail, and warns; state it,
  because it decides the output swing, slew and noise. The output swing uses 1 V of
  headroom for a part not listed as rail-to-rail and 50 mV for one that is, not the
  part's own figure at your load. 1 V is not enough for every part (an LM358 stops
  about 1.5 V under V+), so an output that comes within 2 V of a rail is named in
  `unverified`. The SNR counts the output noise of the op-amps and resistors up to
  ten times the corner (for a high-pass, up to 1,000 times), `noise_to_hz` in the
  check, and agrees with ngspice there. Wideband noise past that is left out: a
  second-order Sallen-Key measured over 100 times the corner reads about 8 dB lower.
  1/f noise is not modelled. Listings do not publish an op-amp's input current
  noise, so the SNR leaves it out and reads about 1 dB high for a bipolar part; a
  pick with a stated `snr_db` names this in `unverified`. A part whose listing says
  obsolete, or that has no stock, is refused; a listing that gives neither figure is
  not. No part is picked when the filter's resistors alone miss a stated `snr_db`;
  the impedances are not rescaled. No DC error target can be stated: offset and bias
  current are only compared with 1 % of the signal peak, in the selection's
  `advisory`.
- **`synthesize_power_tree` checks heat for linear stages only (#587).** The loss is
  taken at the source's `v_max` and the source current at `v_min`, for the
  budgeted load. A linear stage is held to typical θJA figures with a 0.70
  derating, not to your board or part, and its ground current's own loss is left
  out. A switcher's loss comes from one assumed efficiency per topology at every
  load, so it can read half the real one; it is warned about, never checked, and
  `ok` stays true. Heat per candidate part is `triage_parts`' work, below.
- **A power-tree requirement goes into `triage_parts` as it is (#594), but not all of
  it can be asked there.** It wants a junction at or below 125 °C and within the part's
  own limit, on the `board` you pass to `synthesize_power_tree`; without a board no part
  meets it. The package it used to name as a ceiling is gone: only a `package_ceiling`
  you set yourself is passed on. What only a datasheet table can answer (an LDO's
  minimum input, PSRR, a switcher's efficiency) stands beside the requirement in
  `datasheet_constraints`, because a listing would leave every part `marginal` on it: add
  those constraints when you pass tables. Integrated output noise has no field in triage and
  is in `not_in_requirement`. An inverting converter is asked for as `buck_boost` with a
  negative output, which also returns non-inverting parts; those fail on the output
  voltage where it is listed. `synthesize_design` passes no board.
  The source's voltage goes in as its nominal and a tolerance. One that is uneven, or wider
  than ±10 %, goes in as a range: a switcher's efficiency then has to be known at both
  ends, and `not_in_requirement` says that the nominal voltage is no longer asked for.
- **`power_loss`, `junction_temperature` and `junction_margin` are computed before there
  is a layout (#594).** They say which part runs cooler, not what a thermocouple will
  read. The limits:
  - *Board.* One part on a rectangular board in still air, spread by the solver of
    `rank_thermal_via_arrays` with its ±25 % band. Neighbours that heat the same copper,
    airflow, a heat sink and the enclosure are not in it, nor is time: pulsed loads are
    out of scope, so state the average load. The vias you state are taken for every
    candidate, whether or not they fit under its pad. Thickness (1.6 mm) and copper
    coverage (85 %) are assumed unless stated, and listed in `thermal.model.assumed`.
  - *Heat path.* Only through an exposed pad. A part without one, or whose pad size or
    θJC(bottom) is not given, has no temperature: it is `marginal`, however hot a SOT-23
    is likely to get; the check's note then gives its loss in watts, where that is known. It
    fails only if it would be too hot with its whole outline soldered down and no resistance
    inside, which no real part reaches without a heat sink. That needs the outline: a TO-252
    or TO-263 has one with any number of leads (#725), but for a TO-220-3, a TO-247, a module
    or an unknown name there is no safe bound, and 20 W in it stay `marginal` unless
    `power_loss` is limited. Listings give
    neither figure: pass them in `part_thermal`, or a footprint and a datasheet to read
    them from. The θJA of a datasheet is shown and never used.
  - *Switchers.* An efficiency curve must be given for your input and output voltage and
    cover your load; there is no interpolation between two curves, and on a rail with a
    tolerance the curve of its nominal voltage stands for the rail. An output range is
    judged at its two ends and needs a curve for each; the voltages between are taken to be
    no worse. A curve for another switching frequency than yours is not used, and one that
    does not say its frequency is `marginal` when you state one. When you state none, the
    curve's own is named in the notes; if it is more than 20 % from the single one the part
    is listed with, the curve comes after the others and leaves the part `marginal` (#721).
    A curve is of a typical part, at the ambient it was drawn for: one for 25 °C is `marginal`
    at 50 °C, and so is one of a page headed `TJ = -40°C to 150°C`: that is the range of the
    table (#722).
    It includes the inductor and what else was on the test board. State `inductor_dcr`
    to take the copper loss off; core loss stays in, so the part reads too hot, and
    without the DCR it can pass but never fail on it. Without a curve the loss is an estimate from
    RDS(on) and supply current that names what it lacks and never passes. A controller
    with external FETs gets no figure, and `power_module` is taken as one body with its
    inductor.
  - *A linear regulator among switchers* is named in `warnings` and judged by
    `(VIN - VOUT) x load` where its listing says what it is (#725): in its category, in a
    parameter for its topology, or at the start of its description ("IC REG LINEAR 3.3V 3A").
    Its class is no constraint, so it can still meet the others. One word of switching
    anywhere in these, "linear" further on in a description, a dropout voltage or the bare part
    number are no sign: such a part is still asked for its FETs' resistance. The loss of
    a linear controller is its external transistor's and is not computed.
  - *RDS(on) and supply current* rise with the temperature. Without `on_resistance_drift`
    in `part_thermal` 0.5 %/K is assumed above the temperature the value is given for, and such a part does
    not pass; a value for a hot junction does. A supply current that is typical or given
    elsewhere is counted twice where it is up to 5 % of the loss, and otherwise bars a
    pass. An LDO's ground current at load is not known to triage: the no-load figure is
    used, which is too low for a bipolar part.
  - *A figure from another condition* neither passes a part nor rejects it, unless the part
    is known to lose more here than there, as a FET does with less gate drive. A resistance
    given for a hotter part than yours is taken to be at least what a drift of 1.2 %/K
    leaves of it: steeper than any FET we know of, but an assumption.
  - *Several channels.* The load you state is one channel's. The loss of a dual FET, load
    switch or regulator is that of one channel, and with a load such a part is `marginal`.
    How many there are is read from the listing; a part that says nothing counts as one.
  - *FETs* are counted for conduction, and for switching once you state a `frequency`, an
    `input_voltage` and the part's `transition_time` in `part_thermal` (#818): the whole supply
    times the whole load over that time, twice a cycle. No listing gives that time, as it
    depends on your driver. Output charge and diode recovery are left out, and a FET that
    switches at almost no voltage, as a synchronous rectifier, is counted too high: this
    share can keep a part from passing, but never fails it. Without the time such a part is `marginal` on
    its heat, and `warnings` says that a ranking on it favours the largest die. An op-amp's output stage is counted as
    supply times load, the most it can be, and that share never fails a part.
  - *Limits.* The part's limit is what you state, or an operating temperature marked TJ.
    `junction_max` is taken at its word, so give the recommended maximum and not the
    absolute one. Above 217 °C, where solder melts, a part fails without a limit too.
  - *Ties.* Two parts tie when their temperatures are closer than the larger of the two
    half bands. That is not transitive: A may tie with B and B with C while A is cooler
    than C. For ranking the coolest part and all that tie with it form a group, then the
    coolest of the rest, and so on; `thermal.ties` lists every tied pair. The band is one
    of the model, shared by all parts on one board, so a tie is cautious: two parts with
    much the same pad and quite different losses are likely in the order they are shown.
  - *Not asked for.* With no limit on the junction one warning says that a part that
    overheats is not marked down; no verdict changes. A place in the ranking is no limit.
    Where the parts are ranked on a temperature that a board makes known, the warning comes
    once a part would get hotter than its own limit, or than 125 °C where none is known; a
    part whose temperature cannot be computed does not bring it. It is not said without an
    `operating_point` or a load, nor where every part is seen to lose less than 0.1 W, as
    it would then stand on every search. A MOSFET's switching loss without a `transition_time`: with
    a `frequency` it is taken to be anything up to the load current times the stated supply, or
    times the drain-source rating, so a small FET can bring the warning for very little heat,
    which then says that the switching loss is not known. An op-amp, a comparator or a reference whose
    supply current is not listed is passed over in silence. The loss it names has the
    faults above; an RDS(on) estimate reads too low.
  - `find_alternates` does not compare these fields.
- **LCSC is resolve-only.** No keyword/parametric endpoint through our backend
  — it contributes at most one ID-only candidate. A search in words returns the first hit's
  own part number and maker as `mpn` and `manufacturer` (#824); it need not be a good match.

## Datasheet tables an agent can make (#592)

`extract_electrical_characteristics` finds a part's datasheet and its
electrical-characteristics pages; the calling agent fills in the rows and
`save_electrical_characteristics` checks and stores them for `triage_parts`.

- **The paid model pass was run once on the benchmark** (2026-12-23, `python -m
  silkrein.parts.extraction.ec_bench`, claude-opus-5-5 asked for): ten parts, 146 truth rows,
  $2.21 measured ($0.12 to $0.33 a part), where the estimate said $1.63 typical and $6.83 at
  worst. One run does not show how much a second one would differ. It found 142 rows. In
  those, all 203 min / typ / max values and all 142 units are right, and none is invented. Of
  the conditions that triage compares, 356 are right, 0 wrong, 5 left out and 7 extra; the 7
  are input common-mode values, such as "(V–) – 0.1 V < VCM", that the truth leaves out.
  Weakest are the conditions in words: 559 of 694 numbers are there, and only 28 rows have
  every one. Nearly all of the rest stand once in the table's header (`CIN = COUT = 1 µF`,
  `RL = 10 kOhm`), and were not repeated in each row.
- **The 4 rows it missed were read, and had no `quantity`**, so triage does not see them: the
  noise density at 1 kHz of TLV9001 and TLV9062 beside the one at 10 kHz, and TPS62840's current
  into VIN when it does not switch. The instructions were part of the cause ("at the flat-band
  frequency", "of the whole part") and now ask for the key on every row that measures the
  quantity. `quantity_left_out` in the number check names a row without the key of a row of the
  same name and symbol: that finds the two noise rows, not TPS62840's.
- **A second paid run on those three parts** (2026-12-23, $0.71) labelled all four rows, again
  with no wrong or invented value. It also labelled TPS62840's soft-start current limit (0.225 A)
  as its switch current limit (1.2 A), which makes triage fail the part for a 0.9 A need
  that it meets. The instructions now leave out a part that starts up or is shut down; no paid run has
  been made since. The runs differ in how much of the header they repeat: every condition was
  there in 10 of TLV9062's 14 rows in the first, in 3 of 15 in the second.
- **A paid request is sent once.** One that times out or meets an overloaded server is not
  repeated, as it may have been billed. An answer that is cut off or does not parse reports its
  cost; when the connection breaks, `usd` is null and the error gives the worst case.
- **The benchmark's truth was checked by an agent, not by a person.** Each value was
  read from the rendered page and again from the page text. The files say so and are
  `reviewed: false`. All ten datasheets are from one maker (TI), so a score says
  nothing about another maker's table layout. Only rows that measure one of the
  quantities in `ec_bench.SCOPE` are in them: most of #591's (an amplifier's input
  range and output swing, on-resistance, switching frequency) are not scored. Their
  `measured_at` was made from the rows' conditions text and is held to it by a test;
  it was not read from the datasheets again.
- **The number check finds a number that is not on the page, and nothing else.** On
  the ten truth tables it raised no false alarm (0 of 1,650 numbers, the structured
  conditions included). With mistakes put in the rows' values and conditions text on
  purpose it caught 82 % of single wrong digits and 77 to 78 % of
  values ten times too large or small; the rest happened to be printed elsewhere on
  the page. It cannot see a value copied from another row (0 % caught), a typical
  put in the `max` column, a wrong unit, or a wrong sign: numbers are compared without
  one. A page that is a scan has no text, so
  every number on it is listed. A `measured_at` that differs from the row's own
  conditions text is listed as well, where that text is plain enough to read.
- **The keyless route was tried on five datasheets** (TLV9062, OPA333, OPA2350,
  TPS62840, TLV755P), from part number to a `triage_parts` verdict. Every value the
  agent filled in was right (84 of 84), but the same agent had read those pages
  before, so this shows the path works, not how often a fresh reader errs. It left
  the table-wide conditions ("at TA = 25 C, RL = 10 kOhm") out of its rows: half the
  numbers in the truth's conditions were missing. Saving now names the rows that state
  no supply or no temperature; any other condition left out is not noticed. The route
  was tried again with structured conditions and an operating point on two of the parts
  (TLV9062 at 1.8 V, TLV755P at 3.3 V out), by one agent.
- **A row has one set of conditions for its min, typ and max.** Many tables give limits
  over the full temperature range and typicals at 25 °C. In one row, the typical then
  counts as given over the whole range; only separate rows keep them apart. The truth of
  OPA2350, whose TYP column is at 5 V by a footnote, does so in the rows that have a limit
  too, and says it in its `notes`.
- **Page finding was right for all ten truth parts, with one sort of waste.** Where a
  datasheet has one table per variant (LM358B: pages 6 to 14), up to ten table pages
  are returned, about 75 kB of text, and nothing says which one is the part's own.
  Table pages past the tenth are left out and named in `warnings`; in a long datasheet
  (LM4040-N) the part's own table can be one of them. Pass `pages` to choose. When no
  page has both a table heading and a MIN TYP MAX header, the first ten pages come
  back.
- **Some rows cannot become a triage field.** CMRR or PSRR in µV/V does not convert
  to dB, nor accuracy in mV to %: leave `quantity` null. A signed current (-10 / -35
  nA) must be written as its magnitude. A misprinted unit (`nV/√/Hz`) has to be put
  right by hand.
- **No URL pattern for MPS, Renesas, ROHM, Richtek or Torex.** Their sites could not
  be reached to check one, and none was guessed. For these a distributor link,
  `datasheet_url` or `pdf_path` is needed. ADI's site refused the download when it
  was tried, though it has a pattern.
- **The distributors' datasheet links are read under unchecked names.** DigiKey's
  `DatasheetUrl` and Mouser's `DataSheetUrl` are the documented fields; no live
  response was available to confirm them. A link can also lead to another part's
  datasheet: `warnings` and the saved table's notes say so when the PDF never prints
  the part number, or its family, as a word of its own. What the family is follows from
  the shape of the number, with TI's package codes and LDO voltages known by rule. A
  datasheet that only prints the family with a placeholder (`REF30xx`) is named wrongly,
  and one that mentions the part in passing is not named.
- **A datasheet URL is refused when it is local.** Only `http(s)` to a public address
  is opened, on every redirect too. Behind a proxy a host name is not looked up here,
  so the proxy decides; a name whose address changes between the check and the
  connection is not caught. A host with an encoded character (`%31`) or a user name is
  refused, whatever it stands for.
- **A paid table does not answer to its family's name.** The part number the datasheet
  prints is kept as an alias only when it is longer than the one asked for. Another order
  code of the same part is therefore extracted, and paid for, again, unless you add the
  alias to the file. `save_electrical_characteristics` takes the aliases it is given.

## Which part a datasheet table belongs to (#695)

An electrical-characteristics, curve or pin-limit table is a part's own when the part's
number is the table's `mpn`, one of its `aliases`, or one of these plus an order code
(package, temperature grade, reel, finish) that `core/mpn_suffix.py` knows.

- **An unknown suffix is not a match.** `LMV321` for an `LMV321AIDBVR` may be another die.
  `triage_parts` reads nothing from the table, makes a pass on a quantity it states
  `marginal`, and names both in `warnings`. The pin-voltage check still uses such a
  table (`match: "unconfirmed"`), but not where that would clear a finding; the mismatch
  check does not let it decide a pin. Both name it in `datasheet_warnings`. An alias in the file settles it.
- **A digit after a digit is another number**: `TPS5430` is no part of `TPS54302`. So a table
  for a fixed-output family (`TPS736`) does not reach its `TPS73633DBVR`; it is then named
  among the tables that matched nothing.
- **The conventions are a hand-written list**: TI, National, onsemi, ST, Microchip with
  Atmel, Analog Devices, Linear, Maxim, NXP / Nexperia, and tape and finish codes that stand
  apart (`-TR`, `#PBF`). They were written from knowledge of the vendors' order codes and
  searched for false matches among KiCad's symbol names (18 pairs accepted, all of one part),
  not compared with the vendors' ordering guides. The vendor
  is guessed from how the number starts. Every other vendor's package codes are unknown, and
  so are `-Q1`, revision letters, output voltages, speed grades and a TI package code that is
  not listed.
- **A grade is taken for the same part.** `OPA333AIDBVR` and `AD8221ARZ` read the table of
  their base number. Where a maker sells an A and a B grade in one datasheet, a table that
  holds only the B grade's limits is too good for the A part.
- **`LM2904-N` and `LM2904N` are still one name** when a table has exactly that name: the
  comparison of whole numbers drops the hyphen.

## Characteristic curves read from a datasheet (#593)

`extract_characteristic_curves` reads plots that are drawn as lines into numbers
(`kicad_mcp.curves/1`), without a model. `value_at` reads a value off a stored curve.

- **Triage reads one kind of curve**: a converter's efficiency against load, from the
  directory given as `curves_dir`, for its loss and junction temperature (#594).
  `compare_parts` (#597) draws the others and takes no value from them. A curve that
  states no input or no output voltage, or whose label is not known, gives no loss.
  `warnings` has one line of figures for each part and reason, and `thermal.curves` names
  each curve (#728); every curve used that nobody has reviewed is in `warnings` too. So is a figure whose
  title names another member of the family (`TPS62932`, `TPS62933F` for a `TPS62933`), and an
  efficiency plot over an x axis nobody knows. A title that names no part is taken for ours,
  though the datasheet may be a family's. A curve read off a
  plot is taken as up to 0.7 points of efficiency wrong, one read by a person or a model as
  1.0: the first is the largest error found on four plots, the second a round number. The
  curve is of a typical part, and the loss from it is one too: it can pass a temperature
  limit, with the board model's band on top, and no spread between parts is added.
- **Accuracy was checked on four plots.** On plots drawn from known data the error
  stays under 0.5 points of efficiency, log axes and dashed curves included. On one
  efficiency plot each of ADP2114, MCP16301, TPS62130 and LT3470, 65 points read by hand
  before the extractor existed differ from it by 0.08 points on average and 0.70 at
  most, on a stretch where 1 mA is worth half a point
  (`kicad_mcp/tests/datasets/characteristic_curves_593.json`). The hand reading was
  done by a model on rendered pages, not by a person. The rules were tuned on about
  thirty datasheet pages of eight makers, these four among them, so a new layout can
  still fail.
- **A plot that is a picture is not read.** It is listed in `not_read` with its page and
  caption. So is a plot with a second y or x axis, an axis without a unit (but a linear
  "Efficiency" axis whose numbers end at 1.0 is a fraction and is stored in %, #728), an axis
  that runs backwards, a fit that misses a gridline by more than 0.5 % of the axis, and a
  page whose drawing is over the size limit. Pictures under 45 points a side are taken
  for logos and not listed. A plot without a frame line on its left and lower side is not
  seen; its caption is listed if it has "efficiency" or "vs" in it, and otherwise nothing
  says that it is missing.
- **Not every way to number an axis is read.** Tick labels with a unit other than %
  (`200mW`), a factor at the end of an axis (`×10⁻³`), and powers of ten whose exponent
  is not raised (`10-1`) are refused. When only positive ones are there (`100 101 102`),
  nothing tells them from the numbers 100, 101 and 102, and they are read as those.
- **A second axis is found by its numbers or its title on the right**, and an efficiency
  plot that speaks of a loss is refused for it. One with neither is not found, and its
  curves are read on the left axis.
- **Curves drawn as filled shapes are not read** (some TI plots draw each dash as a
  small filled box). The warnings count the shapes, and the labels they belong to are
  `missing`.
- **A label told apart only by the colour of its letters is not matched** (Richtek's
  plots, for one). All its curves are stored without a label and the labels are
  `missing`. Two entries with the same colour and dash are treated the same way.
- **`matched_by: "position"` can be wrong.** The label then only stands nearest to its
  curve, clearly nearer than to the others. Each such match is named in `warnings`;
  the check image shows whether it is right. Labels by letter with a key elsewhere
  (`A: VIN = 2.4V`) are not resolved.
- **A legend or caption between two plots can be nobody's.** Where it stands about as near
  to one as to the other it is taken for neither, and `warnings` says so.
- **A level curve can be lost in the grid.** A grey or black one, exactly on a gridline and
  across the whole plot, is taken for the grid; a coloured one is not. A warning names
  such a line where it differs from the rest of the grid. Where dashes or strokes of one
  look meet or cross, the curve is left open there: it comes in pieces, or with a gap.
  Curves drawn dash by dash that run closer together than their dashes are long come in
  pieces too.
- **Where a curve has no value.** Outside its ends, in a gap (it left the frame, or a
  label covers it), where it goes straight up or down, and anywhere on a curve that
  runs back along x. The spaces of a dashed line up to 12 points are drawn over.
- **Conditions are as good as the words.** They come from the label, the plot's own
  texts, its caption and the page's "unless otherwise noted" line, the nearer first. A
  range in that line is not taken: a curve is drawn at one point of it (#722). Nor is that line
  taken where a plot has several curves and none has a label, as they may differ in just what it
  states, such as the temperature (#822): they are listed as not known. One curve that was read
  in pieces loses them too.
  `measured_at` holds what was read as numbers. A mode (`PULSE SKIP`) or an inductor
  stays in the text only. A frequency that stands alone (`400 kHz`, `Efficiency with 2.5 MHz`,
  `fS = 600 kHz`) is read as the switching frequency in a plot of efficiency against load
  current or input voltage, if it is the only one there (#721). When the plot's own words
  mention a voltage
  that is not understood (`12V VOUT Efficiency`), the page's voltages are not taken
  for it. `8 VIN` and `3.3 V output` are understood; a bare `125°C` or `24V` is not, but
  keeps the page's temperature or voltages out. So does `3.3 V in PFM Mode`: a separate
  "in" or "out" names the voltage only at the end of the words, before a comma, semicolon,
  colon, bracket or full stop, or before "to" and a number, so `12 V IN Efficiency` is not
  read either. A condition stated elsewhere on the page is not found.
- **Units in a symbol font are mended by rule.** A tick `10P` is 10 µ where the axis fits
  only so; an axis in `PA`, `qC` or, for a resistance, `mW` is in µA, °C or mΩ. Every
  mend is in `warnings`.
- **Pages are found by the word "efficiency"** beside a figure's caption or axis, or by
  `caption`. At most ten are read at a time, and the others named. A page whose text
  has no usable characters needs `pages`.
- **Every plot is `reviewed: false`** until a person changes the file. The check image
  repeats its colours after ten curves.


## Comparing parts and recording the choice (#597)

`compare_parts` judges as `triage_parts` does and adds no opinion of its own; every limit
of triage above holds here too. What is particular to the page, the files and the record:

- **What is saved has no Mouser data, and is computed without it.** Such data is taken out
  first and the parts are judged again, so no rank, reason or "values differ" in a file
  depends on it. A part that only Mouser lists is in no file, not even by name, unless a
  datasheet table, curves or `part_thermal` of exactly that number were given. The full
  comparison is `live_view` in the tool's result, for the reader of that result only.
  - A record typed in by hand that does not say where it is from **cannot be recognised**
    as Mouser's. Neither can a figure copied into the spec, such as a price limit.
  - Free text (`title`, `reason`, `decided_by`) is refused when it names Mouser. Once data
    was left out it is also refused for any figure that the saved comparison lacks, even
    one of your own ("board 17"), as a rounded price cannot be told from it. A figure in
    words ("about a third of a dollar") is not caught, nor one that the files happen to
    have for something else. `title` and `name` may not have a part number that only
    Mouser lists; the record cannot know such a number and does not look for it.
  - Nothing is written when any text in the files has the word "mouser": this also refuses
    a datasheet table or a file name with it.
- **What you add to a record is taken for the part's, not for one vendor's.** With listings of
  one part from several vendors, a `height_mm`, `area_mm2`, `courtyard_mm2`, `footprint`,
  `pins`, `effective_capacitance` or `dc_bias_curve` on one of them counts for all, in
  `compare_solutions` too. Two that differ, if only in how they are written (9.5 uF and
  9500 nF), are refused.
- **"Not published" is said only of a reviewed datasheet table or a fully reviewed curve
  file that lacks the value.** Everything else is "unknown". A table that a person marked
  reviewed and that is not complete makes "not published" wrong.
- **What would change the order is about one value at a time**, with every other part as it
  is. For a part that misses limits the page says where it would rank if it just met them;
  where a limit is a package, a text, a stock or price limit or a computed temperature it
  says only which one is in the way. A pair of values that would do it together is not looked for.
  "No single value of X's" means just that: a value better than X's might still do it.
- **Curves share axes only at equal stated conditions** (to four digits), and not when they
  leave out one that decides the quantity, such as an efficiency's input voltage. A
  temperature that no curve states does not keep them apart; the chart says "temperature
  not stated". Curves are typical values. At most 8 curves in a chart and 8 charts; what
  is not drawn is listed. A curve with an axis whose `quantity` is null in the file (a capacitance, a
  drain-source voltage) is listed and not drawn (#823). Files made before #823 have null for
  a dropout, a PSRR, an on-resistance and a gate voltage too: extract them again.
- **A retrieval date is the time of the live search.** Records from before #597, recorded
  cassettes and hand-made ones have none and say "retrieval date unknown", with a warning.
  A distributor's own cache may be older than the date.
- **Area** is the package outline with leads, from its name; no courtyard and no parts around it.
  **Height** is there only when a listing, a datasheet table or the record gives it. Both can be
  limited and ranked (`area_mm2`, `height_mm`; next section).
- **A second comparison of the same `name` replaces the first.** `replaced` and a warning say
  so. A record keeps the SHA-256 of the file it was made from but no copy: if that file is
  replaced, `check_part_selections` warns as long as it lies beside the record, and says
  nothing if it lies elsewhere.
- **At most 12 parts.** The table scrolls sideways; it was looked at in Chromium only.
- **The record is a statement, not evidence.** `decided_by` is stored as the caller gave
  it; nobody checks that this person or agent decided. The file is not signed. `replaces`
  names the one record before, not the whole history.
- **`check_part_selections` compares part numbers only**, without case and punctuation, and
  reads them from the symbol's part number property. One that stands only in the symbol's Value
  (all of `solar_charger`) is `unknown`.
  A different ending counts as changed. A part with several units is `changed` when any unit
  carries another number; a unit without one is passed over if another has it. A reference that was renumbered shows as missing or
  as changed. Whether price, stock or the requirement moved since is not checked. Reading a
  project needs `kicad-cli`; the board (`.kicad_pcb`) is not looked at.
- **In the design-record index (#471) as `part_selection.<slot>`, an intent.** The MCP tool
  `record_part_selection` writes the entry, and starts the index of a project that has none:
  on a board this server did not build, `check_design_records` then calls its schematic and
  rule files
  `not_indexed` until `record_design_change` names them. The library function
  `record_selection` writes no entry; such a record shows as `not_indexed`.
- **`check_design_records` runs `check_part_selections` when a selection is recorded**, and
  so needs `kicad-cli` and an existing schematic for that part. Without them it is not `ok`
  and says that nothing was compared: a choice recorded before the first build reads so
  until the build. It judges only the part number, not whether the reasons still hold, and
  a record kept in another folder is reported as not compared. Of a routed copy that has an
  index of its own, the records of the project it came from are not looked at.

## The guide to choosing a part, and its eval (#598)

**The guide** (`.claude/skills/choose-part/SKILL.md`) is followed or not; nothing enforces
it. A client that is not Claude Code, or runs outside this checkout, does not get the skill,
only the one line in the server instructions. Its calls are run by the tests as printed, on
recorded data, but for the two that need a real datasheet: those were run by hand once.

- **Triage says that it left heat out, and still chooses.** Without `board` and a limit on
  the junction a part that would reach 180 °C is `selection_ok: true`; one warning per call
  says that no temperature was judged and which part loses the most. When it is silent stands
  with the junction temperature (#594).
- **`decided_by` is not checked.** An agent that writes a person's name there is caught by the
  eval's grader, not by the tool.

**The eval** (`evals/scenarios/part_choice_*.json`, `evals/part_choice.py`):

- **No model has been run on it.** Everything known about it comes from scripted answers. The
  cost in the scenario files is computed from the size of the tool list and a guess of the
  number of turns, not measured.
- **It tests the tools and the server instructions, not the skill**: the harness runs the agent
  outside the checkout.
- **The grader reads by patterns, not by understanding.** It looks for a labelled
  recommendation or a sentence that recommends, and for the words of the real cause beside the
  part's number. About 210 written answers, right and wrong, are its tests; a correct answer in
  words it does not know fails, and an answer with the right words for a wrong thought passes.
  Of the last 30 answers written before its patterns were adjusted to them it misread six:
  six of twenty right ones failed, none of ten wrong ones passed. An earlier 71, by another
  writer, it misread in 21 cases (12 of 44 and 9 of 27). All of them are read now, which says
  nothing about the next one. A price counts as the reason against a part when the answer
  gives it and a lower one for the part it recommends, whatever else it says.
  English only. Read the transcript of a failed run before you count it.
- **The parts are invented**, so a model cannot know them, and there are four on each list.
  Three traps and one control say nothing about other traps (a wrong package, a second
  source, errata).
- The heat scenario hands over the thermal figures and the 1.8 V one the datasheet tables: that
  an agent reads them correctly out of a PDF is not tested here.

## Whole solutions: `compare_solutions`, `height_mm` and `area_mm2` (#595)

A regulator is compared with the parts it needs around it. The sizing is a first pass that
makes cost, area and height comparable. **It is no design**: no loop stability, no
heat, no EMI, no layout.

**`height_mm` and `area_mm2` in `triage_parts`** (every class; `<=` or a priority):

- A height that the source does not call a maximum, and a body whose leads may stick out,
  can fail a limit and never pass it. Neither limit has a tolerance band.
- `area_mm2` is the package outline, not the courtyard. A name that fixes no size (`Module`)
  or only suggests a usual one (`QFN-16`) has no area: marginal under a limit, last in a ranking.
- An inductor's "Size / Dimension" is taken for its whole outline, though terminals may stick out.

**Totals.** What is unknown is never 0:

- A total with an unknown part in it says "at least" (a stock: "at most"). It can break a
  limit and not keep one, and ranks after every known total, whatever its figure. An
  incomplete solution that would in fact be the best is therefore not first. Where that may
  be so, the headline names it and the notes say which figures would settle it (#679).
- Solutions that are equal in all that is asked share a `rank` (1, 2, 2, 4), and the headline says
  so of the first. Where no solution comes first, `rank` is null for all: the order is then partly that of the names (#724).
- **The area is the sum of the parts' courtyard boxes, square to the board.** It is not the
  board area: room between parts, copper, vias and keep-outs come on top. The courtyard is the
  one the footprint draws, else its pads with 0.25 mm around them. Footprints are those built in and those of
  the KiCad libraries installed here; a project's own library is not searched, so give
  `courtyard_mm2`. Without a footprint, a package whose name fixes its size (`0805`,
  `SOT-23-6`) takes the built-in one, and any other part counts with its outline, "at least".
- **Height** is above the board, without solder; parts on the other side are not told apart.
- **Cost** is for parts only. `cost_per_board` includes the pieces left over from minimum
  orders, and `of_which_leftover` says how much that is; nothing is taken off for parts that
  other circuits on the board share. No assembly cost, tax, shipping or reel fee.
- **"Parts with one distributor"** counts the distributors in the data given: a part found by
  a DigiKey search alone has one. It says nothing about second sources or manufacturers.
- **Stock** is that of the listings, for this circuit alone. Where one vendor of a part gives no
  figure and no order at the others covers the build, the stock is not known: "not shown", and
  no failure.

**Sizing**, for what neither the caller's list nor the saved circuit gives:

- Ideal switches and continuous conduction, over the whole input and output range at the
  lowest frequency and full load. Light load, dropout, slope compensation, minimum on-time
  and duty limits are not looked at. A listing's single frequency is taken for the lowest,
  though the real one can be 10 to 20 % lower; `assumed` says so. A range of frequencies is
  not guessed at.
- **What nobody states is assumed, and named in `assumed`:** 30 % ripple current, output ripple
  1 % of the output, input ripple 2 % of the lowest input, 85 % efficiency for all but a buck, 20 %
  tolerance, a loop crossover at a tenth of the frequency (or a quarter of the
  right-half-plane zero), 10 kΩ below in a divider. An assumption does not make a solution
  "marginal": read the list.
- **An inductor is worked out from the ripple current alone, unless `inductance_range` is given
  (#676).** The datasheet's own table can ask for less: the TPS562201 allows 3.3 to 4.7 µH where
  30 % ripple would take 7.2 µH. With the range, the sizing, the search and a given inductor are held to
  it, and the ripple gives way. `output_capacitance_range` does the same for the output capacitors as
  printed. Without either, nothing here says whether the loop is stable with the parts sized.
- **A switch current limit is on the peak or on the valley of the inductor current (#674).** Say
  which with `current_limit.senses`. Not said, a limit between the two is "not shown" and no failure;
  below both, the part fails. A listing never says it. The valley is taken at the highest frequency and
  inductance, where it comes nearest to the load current.
- **DC bias loss is assumed unless a curve is given.** For a class II ceramic the share left
  follows Johnson's equation with 20 % left at the rated voltage, which is this tool's figure
  and not a maker's. Two real parts of one value, rating and dielectric can differ by more
  than a factor of two. Give `dc_bias_curve` or `effective_capacitance`. Ageing is not counted.
- Ripple counts capacitance only: no ESR or ESL, so electrolytic and polymer capacitors are
  not sized. An ESR range that a regulator needs is not checked.
- The load step has the loop answer in 1 / (2π crossover). It is an estimate, not a simulation.
- The saturation current is held to the peak at the lowest inductance, as the listing gives
  it: makers define it at 10, 20 or 30 % drop, and it falls with heat.
- A divider goes by a reference against ground. **For a part like the LM317, whose reference
  is across the upper resistor, the sized divider is wrong**: give both resistors and no
  `feedback_voltage`; the result then says that the divider is not shown to fit.
  Where no `feedback_voltage` is given, the lowest output of the listing stands for it.
- **What is on a list is held to what is stated**: the datasheet's minimum, and each ripple or
  load step in `targets`. A ripple target of this tool's own only gives a
  warning, so such a list can rank first on cost. A load step is not
  worked out for an LDO, nor a ripple for a module whose inductor is not known; asked for,
  it is then "not shown".
- A listed rectifier diode is held to its rated voltage and mean current, as the listing prints
  them: no margin, no heat, no surge, no recovery. "3A (Per Diode)" is not read. Of several diodes, or
  one beside a synchronous switch, only the voltage is checked.
- Compensation is never sized. Whether a part needs it, a bootstrap or a bypass capacitor is
  "not known" unless `not_needed`, `internal`, a value or an application circuit says it, and
  each such place makes the totals "at least". Other parts a datasheet may ask for (soft
  start, enable, input filter) are only known from an application circuit.
- Losses and junction temperatures (#594) are not computed here. For an LDO a note gives the
  heat at the highest input; from 2 W on it leaves the solution "not shown". Judge the regulator with `triage_parts` and a `board`.
- One output. Of a part with several, the application circuit is listed and not sized.

**Application circuits** are a language model's reading of a figure, and the maker's example
for other voltages. A value it marks as depending on the design is sized again for the parts
above, and otherwise listed as wanted. A capacitor sized again is sized for the whole need: small
ones of fixed value beside it are not taken off. Roles come from words ("output_bulk"); what is not
recognised is "other", as is a divider that does not say it is the feedback's
("resistor_divider_top"): a feedback divider may then be added a second time. That the example
shows no diode or bootstrap capacitor is taken to mean that none is needed; that it shows no
feedback divider makes one "not known", unless `feedback_voltage` is given. `compare_solutions` does not run the extraction, which needs a key.

**Choosing.** Passives are taken only from the records given, the cheapest that will do for the build,
and one part number per place: a bulk and a small bypass capacitor side by side are not
proposed. Inductors above three times the needed inductance are passed over. The parts of all
places are chosen together, by an exact search: first the choices that keep every limit and
leave nothing open, then the cheapest of those, and a limit "fails" only where no mix of the
parts given keeps it. Within that, a part that is going away, an inductor that an overload saturates
and a ceramic of unknown loss are taken only where nothing better is there, whatever the
others cost. `priorities` order the solutions and do not choose the parts: with the area
first, each solution still has its cheapest parts that keep the limits, not its smallest. A part
without a price goes after one that has a price, and one of unknown stock after one whose stock is enough,
counted by the place: where no part has a price, the smallest are taken. With the area before the
cost in `priorities`, a warning names smaller parts that only a missing price or stock kept out, and says how much
area they would save; with the price known they can still be the dearer ones (#724). The choice
includes parts an application circuit gives by value; only the 1 % by which such a resistor may
differ from the drawn value is not looked at when the parts are chosen. Where very many
places share many parts, not every mix is looked at, so that the answer takes seconds: a note
says so, the parts are then a good choice and perhaps not the best one, and a limit that only
another mix could keep is "not shown" instead of failed. An inductor for which every
place finds its part goes before a cheaper one that leaves a place open. A height, a
courtyard, a footprint or an effective capacitance given beside a place counts for whichever part
is chosen there.

**Files.** As for `compare_parts` (above): Mouser's data is in `live_view` only. A part that
only Mouser lists leaves its place open in the files, so their totals and order can differ from the
live ones. A solution's `name`, and the `value`, `ref` and `footprint` of an external part, are
stored as given; one that has a withheld part number is refused, or dropped with the part it
belongs to, but one that quotes a price is not. `record_part_selection` does not take a solution
comparison.

## Wireless module / dev-kit index is curated, not live (SR-333)

`footprints/data/wireless_modules.json` + `wireless_index.py` map a wireless
requirement → silicon/module + dev kit + firmware ecosystem. It is a **curated,
offline** seed (12 entries), **not** a crawler of vendor/Zephyr sites. Zephyr
board targets and dev-kit ordering codes **drift across SDK/Zephyr releases** —
the file's `provenance` field says so, and `find_wireless_module` /
`suggest_dev_kit` echo it. Treat a match as a verified-elsewhere pointer, not a
current guarantee. Coverage is the six major connectivity vendors; niche parts
are absent until the data file grows.

## Chip / ceramic antenna catalog is identification only (SR-1100, lane A1 of SR-584)

`footprints/data/chip_antennas.json` + `footprints/antenna_catalog.py` +
`find_antennas` identify sourceable chip / ceramic / flex antennas by band,
package length and the vendor's copper-free rectangle. **19 curated entries,
every number transcribed from a vendor document fetched on the date the entry
records** (`source` names the document, revision and how it was read; unknown
is `null`). What it does **not** do: assess the antenna on *your* board (lane
B — every gain / efficiency figure is quoted on the vendor's EVB plane,
`evb.board_mm`, and does not transfer), rank against a board outline (A3), or
draw / enforce the keepout (lane C; `analysis/antenna_rules.py` owns that and
needs a chip-antenna footprint before the seed can be enrolled against it).
`ground_clearance_mm` is `null` where the datasheet does not dimension the
rectangle (Abracon ACAG0301) — a `max_clearance_area_mm2` query **excludes**
those rather than guessing. Part numbers drift: Johanson renumbered its line
and re-characterised gain between revisions, Taiyo Yuden renamed
AH316M245001-T → TSA5NA2K2G45NS001T; `aliases` carry the old numbers, and the
file-level `provenance` says to re-verify against `datasheet.url`. LCSC ids
(four entries) came from LCSC product URLs in search results, not fetched LCSC
pages — each says so in `supplier_ids_note`; Mouser / DigiKey ids are all
`null`.

---

## Chip antenna on the user's board is a calibrated SURROGATE, and every number is comparative (SR-2223, lanes B2–B4 of SR-584)

`openems_chip_antenna_check` / `evaluate_chip_antenna` (`kicad_mcp/openems/
chip_antenna_static.py`, rig in `chip_antenna.py`) evaluates a catalog chip
antenna on *your* board. What it is: a static stage (the drawn clearance vs the
catalog's, mounting location, plane vs EVB, feed Z0 by the stackup, matching
slots, SR-583 C1/C3) that REFUSES on an undersized clearance or an interior
corner-mount part, and a `stage="solve"` that runs a surrogate on the board's
plane geometry and reports `f_res` / bandwidth / `eta_rad` as **deltas against
the same surrogate on the vendor EVB** (`delta_vs_evb`), same rig, same mesh,
same loss model. What it is not, each one measured on the Johanson 2450AT18
EVB (`design/openems_2223_chip_antenna_surrogate_2026-10-24.md`):

- **No ceramic internals.** The chip is a dielectric block of the catalog
  package with a **two-layer serpentine meander** buried inside it (one-cell
  strips at a two-cell pitch, the layers joined at the far end); the block's
  permittivity — what couples the layers — is the calibrated parameter
  (`footprints/data/chip_antenna_calibration.json`, with provenance — there
  are no fallback constants, and an uncalibrated part cannot be solved).
  Measured on the way there: a single strip's reactance ignores εr (20 → 60:
  0.8 Ω), a full single-layer meander has no series resonance in the window
  (+6.3 % on a −0.44 dB dip), two layers resonate properly (R 42 Ω) at +26 %
  and a third layer goes UP (+32 %); a lumped series inductance was tried
  and dropped (openEMS's RLC element is exact on a 0.5 mm mesh and reads as
  a wire, then goes non-passive, on this rig's sub-0.3 mm cells). Recorded
  for the Johanson 2450AT18A0100001E: εr 33.85, f_res 2428 MHz (−0.9 % of
  2450, inside ±1 %), reached in 4 solves of 13–25 min each at
  `end_criteria` 1e-4. Only the calibrated resonance is absolute — and even
  that is the gate's "nearest feature" on a shallow dip, not a clean series
  crossing, so the record carries no Q and no bandwidth.
- **The match is NOT the EVB's.** The bare element is a short monopole
  (2.6 − j48 Ω at 2.45 GHz on the EVB), and the surrogate carries no matching
  network (un-tuned — the vendor's EVB values are not the product's). Its
  in-band |S11| does not reach the catalog's ≥ 9.5 dB bar (measured −0.39 dB
  on the EVB), `bw_10db_hz` is 0 by construction, and the known-answer test
  asserts exactly that. Bandwidth deltas come from `bw_potential_10db_hz =
  f/Q × 0.6675` (reactance-slope Q, single-tuned Bode–Fano) **when the sweep
  has a series crossing** — the EVB record does not, so today a bandwidth
  delta against the EVB is `None`, not a number.
- **η_rad is comparative.** FR4 tan δ, copper σ and a lossless block are
  modelled; the ceramic's own loss is not. `catalog_efficiency_pct_scaled`
  (vendor % × η_user/η_EVB) says what the plane did, not what the product
  measures.
- **The board is reduced**: outer-layer reference-pour outlines minus
  copperpour keepouts as axis-aligned rectangles, clipped to the board
  outline inset by the project's `min_copper_edge_clearance` (else KiCad's
  0.5 mm) — where KiCad's filler stops a pour drawn to the edge (issue #85;
  stored fills are not read), the clearance, the chip's
  pads, the stackup's total dielectric (inner planes not drawn), stitching
  walls only when ≥ 4 reference vias exist. Other copper, components, a
  non-rectangular outline and the real feed routing are absent;
  `geometry.assumptions` lists each substitution per board. The chip must be
  axis-aligned and its FEED pad's axis must reach a bottom-layer ground, or
  the solve refuses.
- **The EVB stack-up is assumed** (1.0 mm FR4, tan δ 0.02): Johanson 36S0021A
  Rev 4.0 draws the copper and does not state the laminate.
- **Static-stage blind spots.** The clearance is read from copperpour keepout
  rule areas (a pour drawn short is invisible, as for SR-583 C1); the feed Z0 is
  a microstrip estimate that a coplanar ground lowers; C2 and D1 skip on a chip
  (no `Dwgs.User` outline, no reference substrate) and say so.
- **The B3 ground-plane sweep does not move `f_res` (SR-2226).** Run with the
  recorded calibration on 15 / 25 / 39.5 / 60 / 90 mm planes, every plane
  reads 2427.95 MHz — one bin of the 701-point sweep, found by the
  shallow-minimum fallback on an in-band |S11| of −0.2…−0.4 dB. The
  surrogate's resonance is the block's own mode (ε_r moves it; the plane
  does not), so "how much plane does this chip need" cannot be read off a
  resonance shift here. What the plane moves is the coupling: η_rad at
  f_res 0.04 → 0.23 (at the EVB's 39.5 mm) → 0.12–0.16, R at resonance
  26–34 Ω, all solves `ringing` at the 150 000-timestep cap. A matching
  network as lumped elements is the prerequisite for a plane-sensitive
  `f_res` / `bw_10db_hz`; the design note has the table.
- **Rig-dependent, like the IFA (SR-2189).** A delta here is not comparable to a
  SR-767 gate verdict on the exported board; `RIG_VERSION` is recorded with
  every calibration and a record from another rig reads `stale`.

---

## `compare_ceramic_antennas`: what the board does to a part, not which of two is better (#1086)

The part is a conductor of its outline on its ceramic block, driving the board's ground; the
inside is one tuning reactance with a Q of 100. Record, with every miss:
`design/ceramic_antenna_match_1086_2027-01-01.md` (the boards as the datasheets draw them) and
`design/ceramic_antenna_element_1086_2026-12-29.md` (the model; its table is of boards drawn wrong).

- **Compared with vendors' published figures only.** 18 efficiencies, 1.3 dB rms, worst +3.1 dB; the 13 of
  ceramics 1.5 dB, hardly better than a line through efficiency against frequency. What it adds is the
  effect of the ground. Five figures are of a metal box, from web search excerpts. No board of ours has been
  measured.
- **868 and 915 MHz parts on a 40 x 20 mm ground read 2 to 3 dB low**, and the cause is not
  known. The printed hook on their far pad is drawn and does not close it. A bare measuring cable could do it, and is
  not shown to: if it did, your product, without a cable, is nearer to the model than to the datasheet.
- **Too narrow.** At the vendor's |S11| bar the model holds 0.34 to 1.55 of the vendor's width, under 1 on
  15 of 17 boards; `bandwidth_10db_mhz` compares parts, it does not promise. The list is ordered by expected
  efficiency; `bandwidth_rank` is the other order.
- **The range is wide, and rests on one ceramic.** Only 0830AT54A2200001E has two grounds with a
  published efficiency in the bench. Foretold from one another they miss by up to 2.3 dB, so on an easy board most parts come out
  `close_to_best`.
- **No matching values are computed.** One inductance a part, set from one vendor board, was tested on
  another and failed its rule (0830AT54); on 0900AT43 it gained 0.6 dB at most. `vendor_match` is the vendor's network on the vendor's board: tune from a VNA.
- **A part with `needs_trace` is solved with its vendor's trace on the far pad**, and
  `openems_emit_chip_antenna_board` does not draw that trace.
- **Not modelled:** a body over ground, more than one feed, a housing, a battery, a cable. Those parts are
  listed with the vendor's figure as `not_modelled`.

## `plan_antenna` and `construct_antenna` (#1085)

- **`plan_antenna` quotes an average, not this board.** It has 29 inverted-Fs tuned on bare FR4
  boards of many sizes. Their ground and strip sizes did not foretell the band surely better than
  the average does, so it does not rank two outlines or say what a deeper strip adds: solve both.
  Nine in ten boards lay within a factor of 2.4 of it; ten more with no usable match are not counted.
  With parts it is on the low side: many boards held the bar to the end of their sweep. A bar
  stricter than -10 dB is never called "fits". "Too close to call" means solve it. `with_parts` is three ideal parts, so
  real ones hold less. A loop, an inverted L and a ceramic are judged by the same boards and never
  better than "too close to call". Components, a battery and a housing are not in it.
- **`construct_antenna` tunes with EMerge, and its result is no verdict.** Only
  `openems_antenna_gate` on the written board is. Copper has no loss and no thickness, and
  solder mask is never in the tuning solve: one the drawing declares is only written to the board,
  and lowers the resonance by 1 to 2 %.
- **The tuner is local.** It follows the resonance nearest to the band from the drawing it is
  given. A drawing whose own resonance is far off, or that needs another structure, ends as "no
  further gain", with the sensitivities to redraw from.
- **Two layers, one port, one rectangular outline.** No patch over ground, no inner layers, no
  curved copper but as a polygon.
- **Two published antennas have been rebuilt with it: the frequency agreed on one and was 5.8 % low
  on the other, and the match of the first failed.** On the gate, with nothing tuned, a TI 868 MHz
  antenna at four lengths came within 2.1 % of its measured dip. It never reached -10 dB, where TI
  measured -26 to -31 dB, and a millimetre of its arm was worth a third less than measured. The cause
  is open; the measuring cable is one suspect. A 2.4 GHz antenna was 5.8 % low, and 16 to 36 % too
  narrow at -10 dB by how its plot is read. Redrawn afterwards with the feed as TI measured it, it was
  1.1 % low, which is not a judged result. Both are by one maker:
  `design/antenna_published_1085_2026-12-30.md`.
- **One committed antenna has been drawn again with it and solves the same.** The 2.4 GHz inverted-F of
  `openems_synthesize_ifa`: 0.00 % and 0.1 dB apart on the gate, 0.25 % and 0.8 dB with the kit's 0.5 mm margin. That shows the file is right, not the solvers:
  `design/antenna_redraw_1085_2026-12-31.md`. Two EMerge solves of it within about 0.2 % and 0.4 dB of each other
  cannot be told apart: a thousandth of a millimetre of laminate moves them that much.
- **A drawing with `edge_mm` under 0.5 is cut back by KiCad's next refill** unless the project allows less, and
  the figures are of the board before that. Keep the default, or refill before the gate.
- **DRC on an `inverted_l` or `element` starter gives one warning, `isolated_copper`,** because the bare
  antenna board has no pad on its ground. It is no error. A ground via does not clear it; a pad of the ground net
  does, as `ifa` and `loop` have.
- **The board it writes declares a solder mask on the top face only.** The gate then coats that face
  alone; a fab coats both. What the bottom coat moves has not been measured.

---

## openEMS antenna tuner vs gate — the resonance is rig-dependent (SR-2189, SR-2206)

`openems_synthesize_ifa` / `tune_ifa` measure on their own rig (`simulate_ifa`:
synthetic sheets, lumped port, copper cell = trace width, λ/30 background);
the SR-767 gate measures the EMITTED board on the SR-651 recipe (0.30 mm cell,
1.5 mm background, one-port on the feed line). Same copper, two numbers.
**Since SR-2274 the verdict cell is `max(0.30 mm, λ0/420)`** — 0.30 mm at
2.38 GHz and up, so everything below is unchanged there, and λ0/420 below it
(0.78 mm at 915 MHz, 0.86 mm at 829 MHz): a fixed 0.30 mm was λ0/1092 on a
board three times the size and 22–26 M cells against the 12 M budget, so no
sub-GHz board of the SR-2184 eval could be verdicted at the defaults (and E-1's
polish on the verdict mesh was refused at 22.2 M cells). The polish follows
the same rule (`ifa_tune.verdict_mesh_for`), so the tuner/gate agreement
below holds at every band; the gate's `mesh_cell` block names the cell and
its λ0/cell ratio, and `mesh_cell.control.cell_at_rule` fails when the budget
clamp had to coarsen past the rule. What a coarser-than-0.30 cell costs at
sub-GHz is the SR-2189 bias scaled by the wavelength: `(cell − 0.30)/(L+H)` is
0.57 % on E-1's 83 mm resonator at 0.78 mm, so the expected shift is
0.2–0.6 % — inside the gate's 5 % resonance tolerance. The
2026-10-21 eval (SR-2201) shipped three boards that were `converged` /
`control.passed` / `scaling_law.ok` on the tuner and REFUSED by the gate,
5–7 % higher in frequency. Measured 2026-10-22 on the two gated boards, one
mesh axis at a time, arm pinned, tan δ 0.02, σ 5.8e7 (`fix2189/ladder.py`):

**A — 2.44175 GHz, 1.5 mm trace, 1.6 mm FR4, 20 × 35 mm, L+H 23.84 mm**

| rig | copper cell | background | f_res | vs shipped | cells | wall |
|---|---|---|---|---|---|---|
| tuner as shipped | 1.5 mm | 4.09 mm (λ/30) | 2.4637 GHz | — | 67 k | 14 s |
| tuner | 1.0 mm | 4.09 mm | 2.4759 GHz | +0.50 % | 102 k | 14 s |
| tuner | 0.5 mm | 4.09 mm | 2.5077 GHz | +1.78 % | 256 k | 41 s |
| tuner | **0.3 mm** | 4.09 mm | 2.5174 GHz | **+2.18 %** | 614 k | 161 s |
| tuner | 1.5 mm | **1.5 mm** | 2.4662 GHz | +0.10 % | 211 k | 23 s |
| tuner = verdict mesh | 0.3 mm | 1.5 mm | 2.5174 GHz | +2.18 % | 1.21 M | 286 s |
| **gate on the emitted board** | 0.3 mm | 1.5 mm | **2.5924 GHz** | **+5.22 %** | 2.04 M | — |

**B — 5.5 GHz, 0.5 mm trace, 1.0 mm FR4, 30 × 50 mm, L+H 12.40 mm**

| rig | copper cell | background | f_res | vs shipped | cells | wall |
|---|---|---|---|---|---|---|
| tuner | 1.5 mm | 1.82 mm (λ/30) | 5.2140 GHz | −4.91 % | 95 k | 14 s |
| tuner | 1.0 mm | 1.82 mm | 5.3130 GHz | −3.11 % | 139 k | 14 s |
| tuner as shipped | 0.5 mm | 1.82 mm | 5.4835 GHz | — | 357 k | 29 s |
| tuner | **0.3 mm** | 1.82 mm | 5.5715 GHz | **+1.60 %** | 843 k | 88 s |
| tuner | 0.5 mm | **1.5 mm** | 5.4890 GHz | +0.10 % | 321 k | 42 s |
| tuner = verdict mesh | 0.3 mm | 1.5 mm | 5.5770 GHz | +1.70 % | 778 k | 118 s |
| **gate on the emitted board** | 0.3 mm | 1.5 mm | **5.8606 GHz** | **+6.88 %** | 2.95 M | — |

What the ladder says:

- **Above ~2 GHz the copper cell is the axis, not the background** — the
  reverse of SR-1127's sub-GHz finding (there the λ/30 background was the −2 %
  and the cell was 0.6 mm on an 80 mm resonator). The background moved both
  boards 0.1 %.
- **The shift is a concave function of the cell, so no constant
  pre-compensates** (SR-1127 said the same of the background). Per unit of
  `(cell − 0.30) / (L+H)` it runs from 0.4 (A, 1.5 → 0.3 mm) to 1.0 (B,
  0.5 → 0.3 mm): the last 0.2 mm costs more than the first millimetre.
  `tune_ifa` reports that as `mesh_bias.expected_shift_pct = [lo, hi]`
  (`MESH_BIAS_SLOPE_RANGE`), and `exceeds_tol` when the high end is more
  than the tolerance the tune claims — read it before `converged`.
- **Finishing on the verdict mesh closes the mesh axis and nothing else.**
  `tune_ifa(polish_res_fine_mm=0.30, polish_res_bg_mm=1.5)` — what the MCP
  tool now does by default (`polish=True`) — re-measures the converged
  copper on the gate's mesh and corrects the arm on the same law; the two
  extra solves cost 3–5 min at 2.44 GHz and 2 min at 5.5 GHz on a loaded
  box. `polish.mesh_shift_pct` is the rig disagreement itself.
- **The gate read +3.0 % (A) / +5.2 % (B) above the tuner at the SAME
  mesh — and that was the gate's substrate, not the board or the port
  (SR-2206, 2026-10-24).** A second ladder swapped one rig element per row on
  the same copper at the verdict mesh (0.30 mm cell, 1.5 mm background,
  30 mm air; `fix2206/ladder.py`, rows in `fix2206/runs/ladder2206.jsonl`).
  The control row — the EXPORTED board through the gate's mesher, inside the
  tuner's harness — reproduces the gate to 0.0 % / 0.05 %, so every other
  row is a clean attribution:

  | row (A 2.44 GHz / B 5.5 GHz) | A f_res | B f_res | vs the tuner's verdict mesh |
  |---|---|---|---|
  | tuner rig at the verdict mesh (SR-2189) | 2.5174 GHz | 5.5770 GHz | — |
  | **V** via wall → the emitted 0.35 mm barrel | 2.5272 | 5.5770 | +0.4 % / 0.0 % |
  | **M** gate mesher on the tuner geometry (thirds rule, foil z-lines) | 2.5028 | 5.4945 | −0.6 % / −1.5 % |
  | **VM** barrel via + gate mesher on the tuner geometry | 2.5101 | 5.4890 | −0.3 % / −1.6 % |
  | **G** exported geometry, tuner mesher | 2.5419 | 6.0280 | +1.0 % / +8.1 % |
  | **GM** exported geometry + gate mesher (= the gate) | 2.5921 | 5.8575 | +3.0 % / +5.0 % |
  | SR-767 gate on the emitted board (eval) | 2.5924 | 5.8606 | +3.0 % / +5.1 % |

  The exported geometry differs from the tuner's in one thing that moves the
  resonance: `_export_inputs` sized the SUBSTRATE from the union of pours,
  tracks and copper graphics, so the 1 mm of laminate the emitter puts past
  the arm's outer edge (`edge_gap_mm`; the emitted Edge.Cuts is at 26.75 /
  33.75 mm, the arm ends at 25.75 / 32.75) was not in the gate's model. An
  edge-mounted arm is loaded by that dielectric; without it the resonance
  reads high — +1 % on A and +8 % on B at the tuner's mesh; the gate's
  finer grid resolves the loaded edge differently again (+3 % / +5 %). The via (0.0–0.4 %) and the port (same lumped port,
  same site, same z-span) are not it.

  **Fixed on both sides.** The exporter now sizes the substrate from the
  Edge.Cuts outline union-ed with the copper (`summary["substrate_bbox"]`
  says `edge_cuts` / `copper` / `region`; copper past the outline is
  modelled and warned about) — this is the gate's model of EVERY board, not
  just antennas, though every phase_7c example has its outline on its copper
  and does not move. And the polish grids like the gate:
  `simulate_ifa(mesher="gate")` meshes the tuner's geometry with the gate's
  `build_general_mesh` (thirds-rule straddles, the 35 µm foil z-lines), which
  `tune_ifa(polish_mesher="gate")` — the default — uses for the polish
  solves. Measured after the fix (row **GE**: the exported
  board with the outline-sized substrate, through the gate's mesher — what
  the gate now computes): **A 2.5150 GHz, B 5.4615 GHz**, against the
  polish's gate-mesher rows (M) 2.5028 / 5.4945 — a **+0.5 % / −0.6 %**
  residual, down from +3.0 % / +5.1 %. What is left is the via barrel and
  the 35 µm z-offsets of the exported sheets, inside the ±1 % SR-2206 asked
  for; `test_a_tuned_ifa_passes_the_gate` asserts the residual at ±1.5 %.
  Two consequences worth saying out loud: the eval's A and B REFUSALS
  (SR-2201) were in part the gate's own substrate — on the real boards the
  resonances sit near 2.515 / 5.46 GHz, not 2.59 / 5.86 — and the gate's
  substrate had been the copper's extent for every board it ever graded
  (every phase_7c example has its outline on its copper, so none of them
  moved; a board with copper pulled back from its edge did).
- The eval's tuner reads sat on a ~10 MHz sweep grid (`n_band=201` over
  ±40 %), so three different arms returned the same `f_res` (SR-2198). The
  ladder used 801 points; the grid is not the shift.

---


## openEMS IFA tuner: on a short arm the tap runs out of copper before R reaches 50 Ω — the floor is now a bound, not a refusal (SR-2321)

`_ifa_layout` refuses a feed tap whose copper comes within 0.2 mm of the
shorting strip (`feed_offset_mm = feed_frac × arm_mm < trace_width_mm +
0.2 mm`): below that the "antenna" is a shorted stub. MEASURED (the SR-2272 A/B
on SR-2184's Wi-Fi 5 board, 5.5 GHz, 0.6 mm trace, 50 × 30 mm, 2026-10-30, both
arms): R sat at 85–120 Ω at every reachable tap, the tap stepped toward the
short to lower it, the arm shortened to keep the dip on f0, and after seven
solves `tune_ifa` handed the layout arm 5.24 mm at `feed_frac` 0.147 (gap
0.168 mm), which it refused — the tune came back `ok: False` with no `best`;
the −8.7 dB board of the pass before was lost. Neither bound knew the trace
width: `_TAP_FRAC_BOUNDS` (0.05, 0.85) is a fraction of the arm (0.04 is the
floor on a 20 mm arm at 2.4 GHz, 0.15 on a 5.2 mm arm at 5.5 GHz), and the
arm's `min_arm_mm` was the meander limb-gap floor, 0.0 on a straight arm.

Since SR-2321 (`openems/ifa_tap_floor.py`): the tap step is bounded at
`(trace_width_mm + 0.2 mm + 0.01) / arm_mm` per pass (`tap_steps[i].
floor_clamped`, `tap_floor_frac`, `r_predicted_ohm` re-evaluated at the
clamped tap, the SR-1094 pattern) and a tap already on the floor that wants
lower **stops the search** with the reason in `stop_reason`; the arm step
clamps at the arm the current tap can still be built at (`arm_steps[i].
clamped_short`, `how` names SR-2321) and a clamped arm that repeats a solve
stops the pass. `best` is kept. What the floor does NOT do: lower R. On that
board R above the −10 dB window at the floor is the radiator's — a narrower
trace lowers the floor, more `height_mm` or a larger counterpoise changes the
R the tap has to reach (SR-2192), and the honest result is the kept `best`
with `converged: false`. Folds are unchanged (SR-1094's reachable segments own
the tap on a fold); a FIRST solve that cannot be laid out (SR-2194's
counterpoise refusal) is still `ok: False`. The SR-2272 height knob
(`tune_height=True`, next section) does not lift this floor — it steps on X
at the dip, and this board's residual is R — but its own move respects it:
the arm a height step carries into the next pass (`arm − Δh`, tap held) is
held at the same arm floor (`height_steps[i].arm_floor_clamped`).

## The IFA's lumped match: ideal parts unless asked, and one part family when asked (#82, #150)

`openems_synthesize_ifa` picks its L match with ideal parts by default. On the
wifi5 boards of rounds 4–9 that pick covers 17–62 % of the band once the parts,
their pads and the ground via are in the cascade (100 % with ideal parts).
`parts_model="typical_0402"` picks and grades it through them instead, on the
power that reaches the antenna (`design/openems_150_real_part_search_2026-12-25.md`).
What that does not cover:

- **`openems_antenna_gate`'s `passed` grades ideal parts** whatever `parts_model`
  says; `lumped_match.real_part` holds the other grade and a warning names a
  difference. A 915 MHz match at Q ≈ 3 can be right for real parts and refused
  by the gate, or the reverse.
- One inductor model (Coilcraft 0402HP) and one capacitor model (GJM15). Vendors'
  files for the same 1–2 nH value differ by ±20 %.
- The pad capacitance comes from a fringe factor fitted on 1.0 mm FR4. On a
  0.1–0.2 mm prepreg it reads about twice the microstrip figure
  `tune_antenna_match` uses, so on a thin stack use that tool.
- Two parts, one of each neighbourhood of the ideal solutions. Values under
  0.2 pF are not tried (round-4 wifi5 wants 0.1 pF and stays at 53 %), and a
  one-part match is not offered; `tune_antenna_match` tries both forms.
- No board carrying a #150 pick has been built or measured.

## `compare_antenna_match`: what "buyable" rests on (#990)

- **A part number is not a measurement.** A stocked part is modelled as its family
  (`basis: "typical"`): 0402HP for a wire-wound Murata LQW15AN, a fit to five values of
  LQG15HS for a multilayer one (its Q comes back within 22 %), GJM15 for a capacitor. Give
  the maker's `.s2p` in `own_parts` for the part itself. Its files may not be redistributed,
  so none is shipped.
- **Three 0402 series are searched at JLCPCB**, all Murata (LQW15AN, LQG15HS, GJM1555C1H): its
  catalogue answers for a whole series without a key. Any other part goes in by `own_parts`.
- **DigiKey (#1084) is asked for at most 12 values**, those of the best typical networks, and
  not for whole series, which its terms forbid. The best network of its stock can use a value
  that was not asked for. At most 100 parts are read for a value; more are named in
  `buyable.digikey.problems`. A capacitor counts if it is listed as high Q; its loss is GJM15's.
- **An inductor known by its listed figures only** (`basis: "datasheet"`) has its Q stated at
  100-500 MHz. Against families whose curve is known, well under self-resonance, the reactance
  came out up to 15 % high (31 % for 22 nH at 2.45 GHz) and the resistance at 0.4 to 1.4 of the
  known one up to 2.45 GHz, but at 0.25 to 0.85 at 5.5 GHz. A known family is preferred, except where price decides.
- Mouser is asked about the chosen parts only: its API lists no Q or self-resonance.
- JLCPCB's catalogue is an undocumented endpoint, and stock and price are up to an hour
  old. A series cut off half way is used and named in `buyable.problems`.
- `boards_that_pass` draws each part evenly inside its own tolerance. The antenna, the
  laminate and the solder do not vary in it, so 100 % means the parts are not the problem.
- `parts_usd_per_board` is of the pieces used, at the price tier of `boards`.
  `order_usd_per_board` (#1102) is of what has to be bought: minimum orders, and JLCPCB's $3
  loading fee per extended part number, are in it, and `lowest part cost` goes by it. 0R
  jumpers, shipping and attrition are in neither.
- `ideal` is perfect parts on a fine grid of values, no pads, no via: a reference, no strict
  bound. A network of real parts can come out a few hundredths of a dB above it.
- `apply_antenna_match` writes the part numbers on the board. The BOM is made from the
  schematic, so set them there too.
- Checked on made-up antennas and against the live catalogue; no board has been built.

## openEMS IFA band coverage is graded on the tuner's own sweep; the series reactance knob is the height, searched only on request (SR-2192, SR-2272)

`tune_ifa` / `openems_synthesize_ifa` and the gate now report `coverage` —
covered / uncovered spans of a declared `band_hz` at `s11_max_db`, edges
interpolated between sweep points — and with a band declared `best` ranks on
coverage ahead of resonance-at-f0. `edges_at_bar_hz` / `bandwidth_at_bar_hz`
run past the band to the antenna's own edges (#287; verdicts recorded earlier
hold the width clipped to the band); `bandwidth_clipped_by_sweep` marks a
width that reaches the end of the sweep, a lower bound. Two limits stay:

- **The tuner's coverage is read on the tuner's rig.** The sweep grid is
  `resolution.sweep_grid_pct` of f0 (0.4 % at the defaults, raised for a finer
  `tol_pct`) and the mesh is the tuner's (SR-2189); the gate on the emitted
  board is the oracle for an edge you ship. The eval's own hand-computed
  edges (E: 906.1 MHz) and the interpolated ones (905.9 MHz) differ by the
  grid, and both are the tuner's mesh.
- **The tuner searches the knob that sets the series reactance only when
  asked (`tune_height=True`, SR-2272).** The eval's A board sat at 50 + j35 Ω
  with the arm on f0 and the tap at R = 50;
  the arm moves f_res and the tap moves R. MEASURED (`scripts/
  openems_2192_x_sweep.py`, A board, 2026-10-26, table in
  `design/openems_2192_band_coverage_2026-10-26.md`): **`height_mm` is the
  knob** — X at the dip falls monotonically +44 → +32 → +15 → −4 → −20 Ω over
  4 → 5 → 6 → 8 → 10 mm (≈ −11 Ω/mm at 2.44 GHz on 1.6 mm FR4), crossing zero
  near 7.5 mm where the board reads −24.9 dB and covers all of BLE; below
  4 mm the dip is gone (a 9.6 Ω series crossing). `feed_frac` moves X the
  other way (+13 → +48 Ω over 0.15 → 0.35, R rising with it), so the tap
  loop's walk toward R = 50 also lowers X — but it cannot zero it alone. By
  default the tuner still holds `height_mm` fixed (a packaging decision): with a band
  declared and X left over, raise `height_mm` ~1 mm per 10 Ω, or fit the
  series element `coverage` arithmetic names (`ifa_coverage.
  series_element_for_x`; the control's 2.48 pF takes BLE from 51 % to 100 %).
  Since SR-2272 `tune_height=True` (with `tune_tap=True`) steps the height by
  ΔX / slope — the sweep's −11 Ω/mm scaled to f0 for the first step, the
  secant measured on the board after — bounded by `height_max_mm`. MEASURED
  (`design/openems_2272_height_knob_2026-10-29.md`): on this A board one
  step 5 → 7.5 mm took X at the dip +37.2 → −1.7 Ω (secant −15.5 Ω/mm), BLE
  0 % → 100 % at worst −17.67 dB, gate PASS −16.02 dB, in 7 solves against
  the control's 8; on the SR-2184 Wi-Fi 5 board the knob never engaged because
  its residual is R (109 Ω), which the tap law walks the wrong way. It is
  **OFF by default** (ON needed a win on both boards); the result's
  `height_hint` names the knob when X is the residual.
- **With a band declared and nothing covering it, `best` ranks on the worst
  in-band point and can be a detuned solve** (the sweep's feed 0.10 row: a
  −8.8 % solve at 197 + j29 Ω outranked the on-frequency one at 0 % covered
  either way). Read `best_pick.reason` and `history` when `covered_frac` is 0.

## Phase 19 — datasheet intent-realizer (Track B)

### What works

- **The rule-primary path is on the MCP surface (SR-1010).** `layout_considerations`
  — the datasheet's *written* §-layout guidelines, graded as coordinate-free
  predicates — is the gate
  `design/datasheet_considerations_scoring_scope_2026-06-23.md` locked as
  **primary**, displacing figure/gold resemblance (a measured Goodhart proxy).
  Agents reach it three ways: `grade_layout_considerations` (score a board),
  `build_project(..., place_considerations=True)` (place against the rules), and
  `place_by_rules` (build N seeds, keep the most compliant — gold-free selection).
  Measured on the 7-board corpus (`placement_mean`, library `build_project`),
  the considerations objective **never scores below** the figure-anchored
  `place_intent` objective and **improves 3**: tps61235 0.8830→0.9846,
  bq25622 0.9666→0.9732, max38641 0.9588→0.9669. The other four tie —
  tps25810 ties at 1.0000 on a *different* board; ams1117 / lm2662 / lmr33630
  emit a byte-identical board (already at the objective's optimum). **This is a
  SCORER delta only — no routing claim attaches to it** (standing bar: intent-
  score wins alone prove nothing; PR SR-297 is a +0.22 score lever that cost FR
  unrouted 7→8 and 8→14). That is why `place_considerations` stays default-OFF:
  turning it on needs an FR ×3 controlled-interleaved attribution first.

- **Intent placement from a registered IntentRef.** A recipe's `intent_ref`
  (shipped `recipes/library/intent/<part>.json`, keyed by `(net_role, role)` →
  datasheet direction off the IC) drives each companion to its direction at the
  no-overlap-floor radius, legalized at the **bare** courtyard (`Constraint.tight`).
  Beats the side_hint/D1 default on pose (M1) on all three corpus parts, keeps the
  VOUT column axis-true (M4=1.0), DRC-clean. See the placement suite.

### Known limitations

- **Every library recipe now carries `layout_considerations`, some thinly.**
  The backfill (SR-1014) has reached every recipe: all 32 in
  `recipes/library/*.json` carry at least one rule (was 8 of 29). The thin end is
  `mcu_decoupling_congestion` 1, `tps2514a` 2, `tps25810` 3; the median is 8,
  the most `tps65263` 26 and `adp5052` 23. A recipe with few rules gives
  `place_by_rules` little to select on. An empty rule set is still handled
  loudly: `grade_layout_considerations` returns a `warning` and `n_rules: 0`
  rather than a silent pass, and `place_by_rules` **refuses** (selecting on an
  empty rule set would return an arbitrary seed). New rules: derive what the
  netlist implies, transcribe the rest with §-cites (see
  `layout_considerations_from_datasheet_text` — a field with only a figure and no
  text quote is over-reach).

- **Companion rotation is restricted to 180° flips — misses trace-length-optimal
  90°/270° rotations.** The orientation pass `_orient_min_trace`
  (`authoring/pcb/placer_anchor_geom.py` since the SR-604 split — PR SR-1614 moved it
  out of `board_placer.py`, which now only re-exports it) turns each companion so its *active pad* (the
  pad on the IC pin's net) faces the pin — shortest loop. But it only evaluates
  `{base_rot, base_rot+180}` (the 180° flip of the part's **authored** rotation),
  never a 90° rotation onto the other axis. The exclusion was deliberate for the
  **D1 angle oracle** ("keeps the AABB extents so the oracle angle + legalizer stay
  undisturbed"); the oracle is now replaced by the M1–M4 suite, so the *motivation*
  is obsolete but the constraint is still active. **Measured cost** (intent boards,
  active-pad→pin distance vs the best of all four rotations): bq25622 C5 5.07 vs
  4.04 mm (1.03 mm of avoidable trace), C2 0.73, C7 0.45; tps61235 C1 0.94, C2 0.90,
  C4 0.86, C3 0.77 (6 caps affected); tps25810 R1 0.53, R2 0.43.
- **Why it isn't a one-line fix (measured).** Freeing the orientation to all four
  rotations *does* cut total active-pad→pin trace (tps61235 −20 %, bq −8 %,
  tps25810 −8 %) — but rotation, the part's AABB, the legalizer's packing, and
  column collinearity are **coupled**: rotating the VOUT caps 90° changes their
  AABB, the bare legalizer then packs them off-axis, and the column **breaks**
  (tps61235 M4 1.0 → 0.5, M1 0.79 → 1.40). The 180-flip constraint is what keeps the
  cluster/column structure intact. A proper fix is **rotation-aware packing**: free
  per-companion rotation for trace length while holding cluster/column members on a
  consistent axis (e.g. pick a rotation per cluster, or run the legalizer with
  rotation as a DOF under a collinearity constraint). Research-grade; tracked as
  SR-596 (re-homed there when
  SR-64 closed having delivered
  only the narrow L1→90° fix, `e58c8081`). This is an incremental
  refinement on top of the B0 win, not a regression. Repro:
  `scratch/_diag_rotation_20260615.py`, `scratch/_exp_rot4_20260615.py`.
- **Framing 1 (per-cluster rotation) was BUILT and MEASURED — it is LATERAL, and
  the limitation above stands.** `BoardPlacerConfig.cluster_rotation` /
  `build_project(cluster_rotation=True)` (Python API only, opt-in, **default OFF**) picks one
  rotation *delta* per cluster — keyed `(anchor IC, side_hint)`, the edge-ring
  packer's own grouping — applies it to every member, and keeps it only when the
  board-wide active-pad→pin edge gap strictly improves on the **finished** board
  (`1 + 3C` placements; between-pins bridges and the full-grid inductor role are
  excluded). Measured over the 7-board M1-M4 suite: it fires on 4 boards and is
  byte-identical on 3 — but only **max38641** is a genuine decline (zero avoidable
  gap anywhere). **ams1117 / lm2662 are a DROPPED LEVER**: they carry the corpus's
  highest per-cap avoidable gap (0.37-0.77 mm) yet `_maybe_bridge_to_gnd` rebinds
  their caps to between-pins bridges *during* placement, and that branch never
  consults the forced rotation — the search reports this as
  `rotation_not_reached` rather than letting byte-identity read as evidence.
  Where it fires the objective moves a lot — Σ active-pad→pin −22.6 %
  on tps61235, −19.8 % on bq25622 — **but M1 (gold pose) regresses on exactly
  those two boards** (tps61235 2.102→2.313, bq25622 1.299→1.411 with the shipped
  `place_intent` refine; 1.490→2.024 / 1.227→1.290 without it), and on tps61235
  the column still collapses **M4 1.0 → 0.5** in the `place_intent=False` arm —
  the identical break this entry attributes to freeing every companion. One
  rotation per cluster preserves relative *orientation*, not relative *position*:
  the members' AABBs change together, the legalizer re-packs the row, and the
  perpendicular spread leaves the M4 band. So the cheap framing needs the
  expensive framing's collinearity constraint to be safe — they are not
  independent. No routability claim attaches (M1-M4 are pure geometry; the
  standing bar is PR SR-297's +0.22 score for FR unrouted 7→8). Framing 2 —
  rotation as a genuine legalizer DOF — stays **deferred** under
  SR-596. Full per-board tables,
  the in-place four-rotation oracle re-run (the numbers above this bullet still
  hold in *avoidable mm*, though the absolute gaps have tightened — bq25622 C5 is
  3.15 vs 2.14 today, not 5.07 vs 4.04) and the three things that would have to
  be true to ship it ON:
  `design/rotation_per_cluster_m1m4_2026-09-19.md`.

- **RESOLVED (SR-595, closed 2026-09-13) — historical record below.** The headline
  that follows is stale: `6fb075eb` (2026-06-15) shipped the selective
  `intent_gap_mm` knob (loosens ONLY the high-Z FB/EN/CC taps, keeps the hot loop
  tight), and `recipes/library/tps61235_2layer.json` now wires `intent_ref:
  "tps61235"` + `intent_gap_mm: 2.0`, routing to floor 0 on FR 2.2.4 under the
  `_M5_WIRED` gate. The "drops a needed DOF" question was answered by the
  tap-only gap, not a new abstraction. bq25622 remains a routing-flow ceiling (see
  the `intent_gap_mm tuned per board` entry below), not a placement question.
- **(historical, 2026-06-15) Intent placement is metric-good but
  routability-REGRESSING — `intent_ref` was NOT yet wired into the bundled
  `tps61235_2layer` recipe.** Verified on the production
  router (Freerouting 2.2.4 + Java 25 at `~/.local/opt/jdk25`): the D1
  `datasheet_ref` placement routes the 2-layer datasheet board to **floor 0 (0
  unconnected)**, but the B0 intent placement regresses to **floor 1 — the FB
  feedback net left unconnected** (`Track [FB]` + `Pad 6 [FB] of U1`), DRC-clean.
  Root cause: the intent realizer's tight bare-courtyard pack puts the FB divider
  (R5/R6, which share the `FB/resistor` IntentRef slot → one direction) **tighter
  and closer to the IC** than D1 (gap 1.12 vs 1.80 mm, radius ≈3.2 vs ≈5.3 mm), so
  the FB tap to pin 6 is crowded and the router leaves it open. The placement suite
  (M1–M4) rewards that tightness (the M2 win); an M5 routability gate now EXISTS
  but its coverage is **narrow**: `tests/test_placement_suite.py` gates `_M5_WIRED
  = [("tps61235", "tps61235_2layer"), ("tps25810", "tps25810")]` — two boards, and
  `bq25622` (the board this paragraph is about) is **not** one of them — so on the
  un-gated boards a metric-good, DRC-clean placement can still route *worse*.
  SR-595 was the successor
  (closed: resolved by the selective gap above). Same theme as the rotation limit: the IntentRef abstraction (slot-collapse
  + tight pack) drops information that matters downstream. **Wiring is blocked on a
  routability gate** (add M5 = route-the-board-and-count-unconnected to the suite, or
  routability-aware placement) — until then `intent_ref` ships only via the registry
  (`recipes/library/intent/`, driven by name), not as a recipe default. Tracked as
  SR-65. The M5 routability gate
  (`m5_routability`, `02f318a`) now exists and counts `unconnected + DRC_errors`.
  Repro: `scratch/_verify_capstones_intent_20260615.py`
  (FREEROUTING_JAVA=…/jdk25/bin/java), `scratch/_diag_fb_20260615.py`.
- **Routability-aware placement is a LATERAL move on this board — reaching floor 0
  from the tight pack is research-grade.** Tried making the intent placement
  routability-aware: (1) FAN a multi-member high-Z divider in angle instead of
  stacking it at one slot direction (the gold spreads FB 330°/299°; the slot-collapse
  stacked it collinear), and (2) keep high-Z taps (resistor/pullup roles) OFF the
  tight bare pack (routing-channel courtyard). Together these **fix the FB-unconnected
  — intent now routes 0 unconnected** — but the tight pack's central congestion just
  **moves**: routing FB forces Freerouting to squeeze the SW track 0.1253 mm past a
  GND return via (2 reproducible `clearance` DRC errors), so floor-0 distance goes
  1 → 2 (worse). The congestion is emergent — a GND stitch via sits in the SW
  corridor and routing one net crowds the other — so it can't be fixed by a one-shot
  placement heuristic; it needs a **place → route → adjust feedback loop** (or
  routing-side help, e.g. an SW-corridor keep-out for GND vias). The experiment was
  REVERTED (the M5 metric correctly flagged it as no improvement); only the
  divider-fan / high-Z-loosen *insight* is kept here. Repro:
  `scratch/_diag_pin6_20260615.py`, `scratch/_render_routed_intent_20260615.py`
  (`renders/phase19/routed-intent-2026-06-15/`).
- **intent_gap_mm tuned per board: tps25810 WIRED (gap 0.5); bq25622 BLOCKED on the
  route flow, not the gap (deferred, unwired).** 2026-06-16 sweep
  (`design/intent_gap_tuning_2026-06-16.md`, `scratch/_tune_intent_gap_20260616.py`).
  tps25810 routes to floor 0 at gap 0.5 (smallest that clears a 1-DRC tight pack;
  best pose M1 1.06 vs D1 1.52) — wired into `tps25810.json`; M2 stays looser than
  D1 (4.81 vs 4.09), the known splayed/no-column shape (excluded from `_M2_WINS`).
  **bq25622 does NOT route at any gap** — D1 baseline *and* intent (tight/1.0/1.5/2.0)
  all leave ~33–37 nets unconnected. This is a routing-flow ceiling, not a gap
  problem: the single-pass `m5_routability` flow (escapes → FR 25 passes/1 thread →
  pours → DRC) can't connect the dense charger (BTST + I²C + the SW/PMID/SYS/BAT
  power web), regardless of placement. Intent still *improves the placement*
  (M1 2.92→1.39, M2 2.64→2.06) — the ceiling is downstream. So `intent_gap_mm` is
  undefined for bq until the routing flow reaches floor 0 (needs a layers/escapes/
  FR-budget investigation — a separate effort). bq's recipe is left unwired.

---

## The BGA fanout stage — opt-in, and what it does not do (SR-2551)

`autoroute(fanout="bga")` / the `fanout` tool. Measured on ONE board
(`design/router_bench/2026-11-10-2551-bga-fanout.md`, LFBGA-100 at 0.8 mm):
with via-in-pad consented, fanout + Freerouting 3 open / 0 errors against 5 / 0
bare; fanout + KRT 5 / 3 against 3 / 2 bare (worse). Default off.

- **Default-class geometry only.** KRT `bga_fanout` runs once per part at the
  board's `Default` class track / clearance / via. A ball in a wider class
  (Power, Ground) is escaped at Default sizes; the check judges the via as
  laid. Per-class escape geometry is not implemented (see also SR-2565).
- **A second under-pad run needs consent and KRT's own `auto` choice (#908).**
  KRT 0.25.0 can keep channel escapes under supply balls and leave their plane
  drops to a later tap. The stage then also runs the under-pad engine and
  stamps the result with more balls escaped (`parts[].under_pad_retry`). With a
  named `escape_method`, or without via-in-pad consent, such a supply ball
  stays open for the router.
- **The consent switch governs the stage, not the routers.** With
  `allow_via_in_pad=False` nothing the stage stamps is on a ball, but
  Freerouting and KRT still lay through vias on balls afterwards (11 and 13 on
  the bench board).
- **The check is the report's:** lands of the same part, and the fanout's own
  vias. A part on the other side under the array, another part's pad inside
  the field, mask bridges and annular ring are not checked
  (`report_bga_escape` blind spots). KiCad DRC on the fanned board
  (`verify=True`) is the backstop.
- **Through vias only**, and one fanout tool per part kind: area arrays go to
  `bga_fanout.py`, `mode="perimeter"` to SilkRein's own `qfp_dogbone_fanout.py`
  (`qfn_fanout.py` is not called). `mode="all"` runs the two independently on
  the same input board, so their copper is not checked against each other
  before DRC.
- **A few locked fanout items do not survive a route** (2 to 6 of 77 on the
  bench board: sub-0.1 mm grid-snap tails and two short stubs). Not traced.
  `result["fanout"]["copper_survived"]` reports it.
- **Freerouting below 2.3.0 is refused** (`fr_unfit_for_locked_copper`): the
  fanout copper is locked, and those jars recurse on fixed wiring.
- Perimeter parts get a per-part summary, not per-pad rows.

## JLC's via-hole floor is a `.kicad_dru` rule that only KiCad reads (SR-2956)

A board on a JLC profile (`min_hole_clearance_floor_mm` 0.20, from "Via hole to
Track 0.2mm" / "Inner layer via hole to copper clearance 0.2mm",
https://jlcpcb.com/capabilities/pcb-capabilities, re-read 2026-11-25) gets a
custom `via_hole_clearance` rule in its routing `.kicad_dru`, and keeps the
board-wide `min_hole_clearance` at 0.25 (the same page gives "PTH to Track
0.28mm", a pad-only rule since #832). `authoring/via_hole_rule.py` has the rule and why its condition is
what it is.

- **The condition is not the symmetric `A.Type == 'Via' || B.Type == 'Via'`.**
  KiCad tries a two-item condition both ways round, so that form also relaxed a
  via's COPPER 0.22 mm from a PTH hole (measured, `kicad-cli pcb drc` on the
  LFBGA-100 coupon). The shipped condition holds every pad-owned hole at 0.25,
  and so also holds a via hole next to a PTH pad's copper at 0.25 — stricter
  than JLC asks, not looser.
- **The spec opt-in stands alone.** `board.design_rules.min_hole_clearance_mm`
  set to anything means no via rule is written: it is the author's number for
  every hole.
- **Freerouting ignores it.** It never reads a `.kicad_dru`, and
  `dsn.guard_dsn_via_hole_clearances` still inflates thin-ring via padstacks to
  `hole_clearance_um=250` by default. FR therefore keeps via holes 0.25 from
  foreign copper. That can leave a 0.20-legal dogbone unrouted, but it never
  lays one that DRC fails.
- **KRT 0.22 parses it and does not apply it; 0.25 routes to it.** In 0.22
  `py_router/design_rules.py` accepts the rule and its condition, but no router
  or grader site resolves `hole_clearance` per item pair, so the rule neither
  tightens nor loosens a route. In 0.25.0 `py_router/hole_rule_routing.py` holds
  the copper it lays off holes at the rule's value (#908: read in its source, not
  measured here). The board-wide `min_hole_clearance` of the `.kicad_pro` is
  another matter: 0.22 holds it at NPTH walls only, and a plated hole without a
  rule at copper clearance (SR-1455). 0.25.0 also holds a new via's hole that far
  from other nets' pads, but not from their tracks (measured, #908), so a net 0.22
  closed with a `hole_clearance` error can now stay open. 0.25.1 is the same with
  tracks and lets a few pads through as well: 4 of 95 errors on solar_charger (#980).
  0.25.2 is the same: 3 of 96 (#992). The total rose with the plan of all nets, which
  packs tighter: 57 on 0.25.0, 95 on 0.25.1, 96 on 0.25.2, all 0.175 mm or more where
  0.19 mm is asked. `hole_clearance_guard` removes every one, for 2 open nets on 0.25.2
  where the plain run has none. KRT does hold the same value written as a
  `hole_clearance` rule in the `.kicad_dru`. So a KRT route is given that rule for the
  length of the run, in the rules file beside its own copy (`autorouter/krt_hole_rule.py`,
  #1018); the caller's file and the shipped one do not change. **The price can be an open
  net:** solar_charger goes from 0 open and 96 hole errors to 2 open and none,
  headstage-adapter from 8 and 163 to 10 and none; 73 of the 76 boards measured do not
  change (`design/router_bench/2026-12-29-1018-krt-hole-rule.md`). A result says if the run
  had it (`hole_clearance_rule`). `krt_options={"hole_clearance_rule": False}` turns it off,
  in Python only: no MCP tool takes the option. It is also off beside
  `hole_clearance_guard` and `relax_drc_settings`, on a board whose project ignores
  `hole_clearance`, and in
  `fanout_then_krt`, which has no `.kicad_dru` beside its board, and so in the fine-pitch
  stage of `cooperative_route_netclass` (`gate` in its result). `explain_route` probes with
  it. The pair router, the plane steps and `diagnose_routability` do not have it, so the last
  can call a net routable that a KRT route leaves open. When KRT holds the board's own
  value, `test_krt_hole_rule_1018.py` goes red and this note can go. The hole guard
  (`routability_board_rules.board_hole_rules`) still reads only the
  `.kicad_pro` 0.25, which is the conservative side.
- **`report_bga_escape` reads the `hole_clearance` rules of the `.kicad_dru`, and no
  other kind** (`authoring/hole_room.py`): this one as `board.rules.via_hole_clearance`,
  `pad_hole_to_track` as `component_pad_hole_clearance` (#896), and any rule it does not
  know at its value for every pair. Since SR-2986 the back-side decap placer's
  reserved via sites (`spec_via_sites`), the fanout's site check
  (`via_site_checker`) and the fanout's own stub and via checks
  (`fanout_caps`, `fanout_stage`) read it too: a via's hole is held at 0.20
  against an SMD pad, a track or another via's copper, and every pad-owned
  (PTH / NPTH) hole stays at the board-wide 0.25, or a component hole's 0.28, as KiCad's
  conditions do.
  At 0.20 the ref-order placer found poses on the UFBGA-81 fixture whose
  ground pad hung past the box the fanout's cap step searches (C5, C8), so it
  now takes only poses the fanout sees; a cap with none is `unfit` and goes
  to the top side. `ensure_project_file(fab_profile=…)` writes the same
  via-only rule on a fab that has one (the JLC profiles): it creates the
  `.kicad_dru`, or appends to the user's own when no rule of that name is
  there, and reports it as `via_hole_rule` (`project_file.py`). A fab with no
  via-only floor (generic, PCBWay) gets no `.kicad_dru`.
- **The rule follows the profile on a rebuild (#776).** A rebuild in the same
  directory takes the rule out when the new profile publishes no distance, and
  rewrites it when the distance differs (`authoring/dru_owned_rule.py`, shared with
  `pad_hole_size`). It is
  recognised by its exact name, constraint and condition, so a rule of yours that
  differs in any of them stays, and one you copied word for word does not.
- **Every other rule a build writes follows the spec too (#798).** Keep-out,
  impedance, pair, length, crosstalk and isolation rules are kept word for word in
  `<project>.kicad_mcp.board.json` (`dru_rules`); the next build takes exactly those
  out, writes its own in their place and leaves the rest of the file
  (`authoring/dru_build_rules.py`). Own-peg rules are known by their fixed form. A
  file with nothing of yours left in it is removed. Before, a build that wrote any
  rule replaced the whole file, your rules included.
  - A build's rule you edit becomes yours: it stays, the build writes none of that
    name, and a warning says so. An isolation rule is the exception that stops the
    build: one that is not the derived one is refused, not reported as verified.
  - A directory last built before this has no `dru_rules`. Its file is the build's
    when nobody touched it since and it holds only rules a build names; otherwise
    what cannot be proved stays, and one build names it in a warning. A rule that an
    older build had already left behind is such a case: delete it by hand.

---

## A footprint's own NPTH pegs get a relaxed hole clearance, per reference (#100)

kicad-cli 10.0.9 reports the stock GCT USB4105 USB-C footprint's GND pads
(A1/B12, A12/B1) 0.1944 mm from its own locating pegs against the board's
0.25 mm hole clearance; 10.0.0 does not, and the footprint file is the same in
both. The spacing is the vendor's land pattern, so `build_pcb`, `build_project`
and `ensure_project_file` add one `.kicad_dru` rule per footprint that carries
both NPTH holes and copper pads, `hole_clearance (min 0.15mm)` between that
footprint's own items and its own NPTH holes
(`authoring/own_npth_rule.py`).

- **Per reference, by name.** A KiCad rule cannot compare two items' parents:
  `A.Parent.Reference == B.Parent.Reference` and
  `A.memberOfFootprint(B.Parent.Reference)` parse on 10.0.9 and match nothing. A
  part renamed after the build keeps a rule that names its old reference;
  rebuild, or rename the rule.
- **Routers do not read it.** As with the via-hole rule, they hold the board's
  rule, which only leaves more room.
- Another footprint's pad, a track or a via next to the peg is still held to
  the board rule; the 0.15 mm floor still fails a pad moved onto its own peg.

---

## Component holes on JLC: pad-only rules, and stock parts that miss them (#832)

JLCPCB wants 0.18 mm of copper round a component hole on 2 layers and 0.15 mm on
more (https://jlcpcb.com/capabilities/pcb-capabilities, read 2026-12-24); KiCad has
one ring minimum for vias and pads. A build on a JLC profile therefore adds a
`pad_annular_ring` rule to the `.kicad_dru` (`authoring/component_hole_rule.py`), and a `pad_hole_to_track` rule for the
0.28 mm JLCPCB wants between such a hole and a track.

- **`pad_hole_to_track` covers tracks, vias and pours, not other pads**: those stay at
  the board's 0.25 mm. Routers do not read it; the ring plus the clearance normally
  leaves more. A class at the 0.127 mm minimum beside a 0.15 mm ring leaves 0.277 mm,
  which DRC then reports.
- **Which via placers read it (#896, #904)**: the BGA fanout, the vias of the caps under an
  array, return-path vias, RF fences, `route_rf_chain`'s ground vias, both stitch styles and
  the wide-net vias of `build_pcb`, the perimeter (QFN / QFP) fanout, and the recipe vias that
  do not ask KiCad's DRC: the default one return via per capacitor, and every return, sense or
  wide-net via on a machine without `kicad-cli`. All read
  `authoring/hole_room.py`; `authoring/pad_holes.py` does the arithmetic. A site given up is
  named in the result with the rule, its distance and the one there: `refused_for_hole_room`,
  or `hole_room` in a `…_declined` record.
- **A slot is measured as a slot**, but its distance to a via's hole is held to the board's
  hole-to-hole rule, which KiCad's DRC tests between round holes only. A via beside a slot can
  be refused where DRC would pass it.
- **Recipe vias that do not ask KiCad's DRC** are checked against pads, pad holes and vias. Tracks,
  zones, rule areas and the board edge are not looked at.
- **The perimeter fanout tool lets go of 5 % of every distance.** What it places is judged
  again beside drilled pads and against other vias' holes; the clearance to an SMD pad is not,
  and can come out 0.1425 mm where 0.15 is asked. DRC reports it.
- **Freerouting is told nothing of holes** (`autorouter/hole_room_dsn.py`). A via's hole is
  kept from copper by the via's ring plus the class clearance, so a thin-ring via (0.45 / 0.30)
  is widened in the DSN until that is 0.28 mm on a board with component holes. A via's hole and
  a pad's hole are not kept apart: the default via at the 0.15 mm clearance from a pad with a
  0.15 mm ring leaves 0.45 mm between them where the board asks 0.50, and DRC reports it after
  the route. KRT and Trouting do not read the rule either.
- **Holes of up to 0.30 mm are taken for vias**, and keep the via ring rule. The
  stock `_ThermalVias` footprints need this: their 0.5 mm pads on 0.2 mm holes at the
  rim of the ground pad miss 0.18.
- **Many stock footprints miss 0.18 mm**: 1.00 and 1.27 mm pin headers and sockets
  (0.175 or 0.15), Molex PicoBlade, JST ZH, TO-92 inline. On 2 layers DRC reports each
  pad, and the build names the part in `warnings`. Nothing widens the pad: use another
  footprint, 4 layers where 0.15 is enough, or set
  `board.design_rules.min_annular_ring_mm`, which turns the rule off.
- **On the HDI profile `pad_hole_to_hole` holds component holes 0.45 mm apart**; vias
  keep 0.25 mm, because 0.45 closes via-in-pad on a 0.5 mm ball pitch. A via beside a
  component hole is held to 0.25 mm as well.
- **On the HDI profile the ring (0.15 mm) and the track distance (0.28 mm) are the rigid
  page's** (#970); none from JLCPCB's HDI page is recorded. Its microvias,
  buried and through vias keep the 0.075 mm ring and the 0.20 mm via-hole rule.
- **Freerouting's vias take more room on an HDI board with a through-hole part** (#970). The
  profile's default via (0.30 / 0.15 mm) has a thin ring, so the DSN widens it: to 0.50 mm
  on such a board, 0.44 mm on one without. The larger figure then holds against all copper.

---

## Silkscreen and fiducials on JLC: 1.0 mm text, 3.85 mm from the edge (#832)

- **The silk ladder has no room to shrink on a JLC profile.** Designators are emitted
  1.0 mm tall and JLCPCB calls anything shorter unidentifiable, so a colliding one is
  moved or left out. On the guard's `daq_node` board that is 4 designators left out
  instead of 1. Connector pin labels are 1.0 mm there and 0.8 mm elsewhere.
- **Silkscreen text is drawn at the profile's published stroke where it states one**
  (#971: 0.15 mm on the JLCPCB profiles and the flex one); text too small to carry it is
  left out with a warning. On a profile that states none, pin labels keep a 0.1 mm stroke.
- **The HDI profile has the rigid page's text height and stroke** (#970, #971). Its
  distance to a pad is the 0.15 mm every profile starts from, with no source in its data.
- **A panel's fiducials sit 3.85 mm from its edge only where the fab publishes a
  distance**; on other profiles they stay in the middle of the rail. In a rail too
  narrow for the mask opening at 3.85 mm they move outwards.

---

## Features off the board: what is checked, and what is not (#901)

KiCad's DRC reports no error for a footprint outside `Edge.Cuts`. `features_on_board`
(in the result of `build_pcb`, `build_project`, `insert_test_points` and `panelize`, and
a check of the fab package) reads the board file and names each fiducial, mounting or
tooling hole, test point and mouse bite that is off the laminate or crosses its edge.

- **It finds them by how the footprint name starts** (`Fiducial`, `MountingHole`, `TestPoint`,
  `MouseBites`). A hole or target under another name is not looked at.
- **It warns.** `ok` of the build stays true; the fab package's check fails.
- **An `Edge.Cuts` that is not one closed outline** (an open run, two boards in one file)
  gives `checked: false`, not a pass.
- **A shaped board with no room gets fewer than three fiducials**, with a warning. On a
  strip where three would be in one line it gets two, at the ends.
- **On a rectangle a fiducial with no free place near its corner is still placed over
  what is there**, with the warning it always had: it is on the board, not clear.

---

## Small holes in a footprint's own pads: a pad-only rule on JLC, a warning elsewhere (#548)

KiCad has one `min_through_hole_diameter` for vias and pads. The JLC standard
profiles emit 0.30 because it also sizes the router's vias, but JLCPCB drills
0.15 to 6.3 mm on 2 layers and on multilayer, and charges more for 0.2 mm only
under a 0.45 mm diameter (https://jlcpcb.com/capabilities/pcb-capabilities, read
2026-12-24). They record `min_pad_hole_mm` 0.20, and a board with a plated pad
hole between the two gets a `pad_hole_size` rule in its `.kicad_dru`
(`authoring/pad_hole_rule.py`). Vias and non-plated holes stay at 0.30.

A profile that cannot drill the hole (`generic_2layer` 0.30, `flex_2layer` 0.30,
OSH Park 0.254, 0.2032 on 6 layers) gets no rule: `build_project` warns, and
`validate_against_fab` says it from the spec alone, naming the part and the
profiles that do drill it.

Stock footprints under 0.30 mm, of 15472 in KiCad 10.0.9's libraries (a file
with two sizes counts once per size):

| library | files | hole (mm) |
|---|---|---|
| `RF_Module` | 10 | 0.2: ESP32-S3-WROOM-1 / -1U / -2, ESP32-C3-WROOM-02 / -02U, ESP32-WROOM-32 / 32D / 32E / 32U / 32UE |
| `Package_DFN_QFN` | 262 | 0.2 (one 0.25, one non-plated 0.2), nearly all `_ThermalVias` |
| `Package_SO` | 45 | 0.2, two 0.25 |
| `Package_QFP` | 22 | 0.2 |
| `Package_SON` | 22 | 0.2, one 0.25, one 0.102 (`Texas_X2SON-5_…_RoutingVia`) |
| `Package_CSP` / `Package_LGA` | 4 / 3 | 0.2 |
| `Connector_USB` | 1 | 0.25 |

- **The rule follows the build.** A part added to the board afterwards in KiCad
  has no rule unless one was already needed; rebuild, or add it by hand.
- **A written board is graded against the fab, not the spec's own number.**
  `validate_against_fab(routed_pcb=…)` holds pad holes to the profile's drill
  floor even when the spec sets `board.design_rules.min_hole_mm`; DRC holds them
  to the spec's number. The two can differ. The spec-only check and the build's
  warning use the spec's number.
- **The price condition is not checked.** `Texas_VQFN-HR-12_…_ThermalVias` has
  0.2 mm holes in 0.4 mm lands, which JLCPCB charges more for.
- **The spec check reads library ids only.** A generated or fetched footprint is
  checked by the build, on the board it wrote.
- Only JLCPCB's pages were re-read. OSH Park's figures are from 2026-11-09 and
  PCBWay's have no recorded date (`docs/fab_profiles.md`).

---

## `validate_against_fab` on a board file reads sizes, not distances (#689)

`authoring/routed_copper_scan.py` holds every board-level track, arc and via to
the profile's floors: width, via diameter, via drill, via ring (microvias to the
microvia floors where the profile has them). Not graded, and listed in
`not_checked` with the floor and the tool (`verify`): clearance, hole to hole,
hole clearance, pad annular rings.

- **`verify` grades the project's rules, not the fab's.** Its answer is the fab's
  only when the `.kicad_pro` holds the floors `not_checked` states.
- **Copper that is no track is not read**: copper graphics and the narrow necks of
  a zone fill.
- **The scan and DRC differ on JLC vias on purpose.** JLCPCB makes a 0.2 mm hole in
  a 0.45 mm via and asks for a diameter 0.1 mm over the hole
  (https://jlcpcb.com/capabilities/pcb-capabilities, read 2026-12-24), so the scan
  uses 0.20 mm and a 0.05 mm ring, the `published` figures of the profile. A build
  emits 0.30 and 0.13, its `design_default`. A via between the two is a
  `via under DRC rule` warning. Tracks work the same way (0.10 mm on 2 layers and
  0.09 on more, against 0.127 emitted).
- **Track and clearance floors are JLCPCB's figures for 1 oz copper.** On 2 oz they
  publish 0.16 and 0.15 mm, and nothing checks that. Other published figures with no
  check are listed in `docs/fab_profiles.md`.
- **Price is not checked.** JLCPCB charges more for a 0.2 or 0.25 mm hole under a
  0.45 mm diameter; the 0.45 diameter floor covers it, the HDI profiles do not say.

---

## `diagnose_routability` — what the probe can and cannot locate (SR-2041)

Each failed net carries `failed_pads`, `stuck_at`, `blocking_objects` (pad /
track / via, owner, board mm, `origin: footprint | probe_laid | pre_existing`)
and a three-valued `placement_bound` (`true` / `false` / `null` + a reason).
What sits behind those fields is KRT's `--verbose` text and `JSON_SUMMARY`,
resolved against the input board and the probe's own output board — so:

- **KRT looks at the stuck cell's 8 neighbours, not at the wall.** A fine-pitch
  pin always has its two neighbouring pins beside it; what closes the escape
  corridor further out is not named. When the only static blockers are the
  stuck pad's own-footprint pins the entry says so (`same_footprint: true`,
  `boxed_by: own_footprint_pins`): still `placement_bound: true` — that is the
  package-bound class the bq25622 floor is calibrated on, and it holds under
  both net orders — but it is not something moving parts will change.
  `boxed_by: other_parts` is the placer's subset.
- **A neighbouring pin's escape stub is not an order effect.** KRT counts
  `PMID(1 track, 1 pad)` beside a stuck cell when pin 17 has its own escape on
  it; the pad blocks with or without the track (`beside_its_own_pad`). Only a
  probe-laid track with no pad of its net at that cell turns a failure into
  `congestion`.
- **`committed_copper` is a candidate list.** KRT's `blockers` summary names
  every net whose copper the blocked frontier touched ("the decisive blocker
  may be any of them"). On the T8 `boxed_pad` toy — a pin boxed by pads under
  every net order — it still lists two of the probe's tracks. It never
  overturns a named static blocker.
- **Track positions are the probe's FINAL copper**, not the copper at the
  moment of the failure. A track ripped or re-routed afterwards comes back
  `unresolved` with `pos_mm: null`; no position is invented.
- **No outline, no keep-out.** A blocked grid cell has an owner only when a pad
  or a track put it there. KRT's static sweep reports a BGA exclusion zone as a
  cell count (`kind: keepout_zone`, no position) and names pads only for nets
  it is not routing in that run.
- **One probe cannot tell an order effect from a real failure.**
  `check_stability=True` re-probes under KRT's `inside_out` net order and marks
  `stable`. It is one alternate order, not a proof: a failure both orders share
  can still be an artefact of how KRT routes the power nets first.
  - The probes run without KRT's plan of all nets, because the plan hides the order.
    Measured on KRT 0.25.2 (#1010), one net crossing three others on one layer, no
    rip-up: with the plan, both orders lay the same copper; without it, `inside_out`
    fails three nets and `mps` none. So the check says nothing about how a planned run
    (what `autoroute` makes) would fail.
  - `inside_out` sorts a ball grid's nets only. On a board without one it is the board's
    own net order, which can be the one `mps` gives. Then `stability.checked` is `false`,
    with the reason, and `stable` stays `null`.
- **The probe is not fast on a dense board.** 150-160 s on the 56-pin-QFN
  rp2040 boards of SR-1883 (KRT's terminal-escalation pass is ~120 s of it);
  1-3 s on the toys.

## Reliability outputs — optional, a ballpark and a worksheet (SR-2592)

`estimate_reliability` and `fmea_skeleton` are opt-in. Nothing calls them, no
flow depends on them, neither is a gate.

**`estimate_reliability` — MIL-HDBK-217F Notice 2, Appendix A parts count.**

- **The standard is a 1995 handbook.** Public domain, "for guidance only",
  unmaintained, and pessimistic for current commercial parts. Telcordia SR-332,
  IEC 61709 / TR 62380 and FIDES are licensed and are not vendored. Use the
  number to rank contributors and compare design variants.
- **No stress.** Parts count uses the handbook's default temperatures and
  stress ratios per environment. The ratios `check_derating_tool` computes are
  deliberately NOT applied: the handbook's part-stress method (sections 5-23)
  is a separate model per part type and is not implemented, and scaling a
  generic rate by a stress ratio would be an invented model.
- **Three environments only**: `GB`, `GF`, `GM`. The other eleven columns of
  Appendix A were not transcribed; asking for one is refused.
- **84 generic rows** (`analysis/reliability_tables.py`, each with its page and
  section). Hybrids have no generic rate in the handbook; tubes, lasers,
  motors, meters, lamps and GaAs / microwave parts are not vendored. The board
  and solder-joint rows (sections 16, 17) are not included, so the total is the
  components, not the assembly.
- **Every IC is `unrated` until declared.** The handbook picks an IC's row by
  gate / transistor count; no netlist carries that. Declare it
  (`part_categories`, or a `Reliability_Category` part property) or give a
  manufacturer FIT (`lambda_overrides`, `source` mandatory). Until then the
  verdict is `incomplete`, and lambda is a lower bound / MTBF an upper bound.
  Also unrated without a declaration: transformers, variable resistors,
  polarized capacitors whose technology is not named, non-SMD capacitors,
  switches other than push-button / DIP, transistors of unnamed technology.
- **`assumed: true` rows are defaults, not readings**: an unpolarized SMD
  capacitor is taken as ceramic chip (MIL-C-55681), an SMD resistor as film
  chip, a ferrite bead as "fixed inductor or choke", any board connector that
  is not coaxial / modular / card-edge as "rectangular", an unnamed diode as
  "general purpose analog", a BJT as the low-power row. `counts.assumed` says
  how many.
- **`commercial` is the handbook's bottom rung per family** (microcircuit
  pi_Q 10, plastic discrete 8, resistor / capacitor "Lower" 10, the Non-MIL
  column elsewhere). pi_L is taken as 1 (device in production >= 2 years).
- **Series model.** Every part failure counts as a board failure; redundancy,
  duty cycle and dormancy are not modelled.

**`fmea_skeleton` — a worksheet, not an FMEA.**

- **Severity, occurrence, detection are blank and there is no RPN.** So are
  the next-level and end effects. A row is finished by an engineer.
- **The modes are a generic list per part class**, not a distribution: no
  failure-mode ratios (FMD-97, MIL-HDBK-338) are applied, and the list is not
  exhaustive (no intermittent short, no pin-level modes on ICs).
- **`local_effect` is filled only where the netlist decides it** — a short or
  open across two nets, a rail-to-ground capacitor, a pull resistor on an
  enable / reset pin, a regulator's output rail, an IC's input rails. It reads
  net NAMES: a rail the net classifier does not recognise as power (`VSW`,
  `LX`, an unnamed net) is treated as a signal, and "loads" are the parts with
  a pin the annotator tagged `power_in`.
- **Multi-pin parts get no pin-level effect.** Which terminals of a transistor
  short, which contact of a connector opens, which output of an MCU sticks —
  none is derivable; those rows carry `effect_basis: "not_derived"`. A
  "stuck" IC row lists the enables that IC drives only as candidates.

## Firmware handoff — `export_pin_map` reads the netlist and nothing else (SR-2585)

- **The table is the netlist's, so a net carries the name the netlist gives
  it.** A net the sheet wires pin to pin without a label is `Net-(U1-PB2)`
  there (two of the MCU's nets on `solar_charger`), whatever the spec or the
  designer called it; a local label on a sub-sheet comes with its sheet path
  (`/MCU_Touch_Display…/MCU_UART_TX`). Only the leaf name is read for the
  Zephyr skeleton.
- **MCU recognition is a part-number list, an `MCU_` library prefix, or eight
  Nordic-style `Pn.nn` pin names** (`firmware/pin_map.py::classify_mcu`). Free
  text ("MCU" in a description or keyword) is deliberately not evidence — it
  also describes reset supervisors. A custom symbol for an MCU outside the
  list, in a non-`MCU_` library, is refused; put the part number in its value.
  The refusal lists the supported families.
- **Application processors are not covered (#710).** AM335x, i.MX 6/7/8/9,
  Rockchip RK3xxx, Allwinner, and a Raspberry Pi board or Compute Module are
  recognised by part number or value (`firmware/processors.py`) and refused by
  that name: their pin multiplexing data is not built in, so no overlay is
  written. The exception is a symbol from an `MCU_` library, such as KiCad's
  `MCU_Module:RaspberryPi-CM3`: it is taken as an MCU of family `other`, with
  peripherals read from the net names only. On a sheet that also has a
  supported MCU, that MCU is exported and the processor is not mentioned.
- **Without a pin-function table the Zephyr skeleton derives a peripheral
  only from a net name that spells peripheral, instance and signal**
  (`USART1_TX`, `I2C0_SDA`). That is every nRF (the instance is firmware's
  choice there) and any STM32 whose symbol lists no `(alternate …)` and gets
  no `pin_data`. With a table see the SR-2597 section below.
- **UART direction is read from a DEVICE's pin name at the far end of the
  net**, through one series resistor or ferrite bead since SR-2597, and
  through nothing else but this (#709): a connector's or test point's label
  counts when the net name agrees with it (`UART_TX` on a header pin `RXD`)
  and the MCU pin can carry that signal and not the other. Any other labelled
  connector is a TODO naming both readings, with an entry in the result's
  `warnings` saying what each of the three says; an nRF pin can carry
  either, so there it always is. An unlabelled header pin (`Pin_5`) is a TODO without
  a warning. It is also a TODO when the device's pin contradicts the net name
  (`UART0_TX` on a `TXD`) on an MCU pin that can carry both. A pin that can
  carry only one of the two settles that second case. A CAN, LIN, RS-485 or
  infrared transceiver is read the other way round (#1367): its `RXD` is an output
  to the MCU, so `UART0_RX` on its `RXD` is the pair that agrees. How one is
  recognised, and what is missed, is in the `check_pinmux` section below.
- **On nRF, SPI/I2C are emitted as controller (`SPIM_*`, `TWIM_*`) unless the
  bus reaches another MCU-class part**, in which case controller-or-target is
  a TODO. Only UART, I2C and SPI signals are read; PWM, ADC, QSPI, I2S, NFC and
  the SPI chip select (a `cs-gpios` GPIO in Zephyr) are listed with their
  `<&gpioN n FLAGS>` spec and left to the firmware author.
- The `zephyr` format covers Nordic nRF, STM32, RP2040, ESP32, ESP32-S3 and
  ESP32-C3 (#465). Every other MCU (RP2350, ESP32-S2, -C6, ESP8266, AVR, ...)
  gets the json/csv table, the C header and the Linux overlay below; `zephyr`
  refuses it by name and says what is `missing` (RP2350: its own function
  table, whose header has different macros and which has two CPU types;
  another ESP32: that chip's pin limits; ESP8266: Zephyr has no such SoC).

## Firmware handoff — a C header and a Linux devicetree fragment (#465)

- **One grouping feeds both** (`firmware/pin_groups.py`). A pin's peripheral
  is the Zephyr skeleton's verdict on every part the skeleton covers
  (`zephyr_derive.derive`, so `derived` means the same thing in all three
  outputs), `check_pinmux`'s
  `resolved` function on another part with a table, and otherwise
  only what the net NAME says (`how: "named"`, not checked against the pin).
  A row whose net names the kind but not the instance (`DISPLAY_SPI_CS`)
  joins the one instance of that kind whose nets share its stem
  (`DISPLAY_SPI_CLK` on `spi2`).
- **`c_header`** (`firmware/pin_map_c.py`): a `#define` block per signal pin
  on a NAMED net — `<REF>_<NET>_PORT` / `_PORT_INDEX` / `_PIN` /
  `_PKG_PIN`, plus `_GPIO_NUM` on Nordic. No HAL names (`GPIOA`), so it
  compiles alone. A pin on an auto-named `Net-(…)` net gets no define (two on
  `solar_charger`: PC13, PB2), only a comment; label the net. Port/pin are read
  from the pin NAME for the spellings `P<port><pin>`, `Pn.nn`, `GPIOn`/`IOn`
  (`GPIOn_ADCm` too, on an RP2 part and KiCad's Pico symbols) and PIC
  `R<port><pin>`; any other spelling (i.MX RT pad names, LPC `PIOn_m`)
  gets `_PKG_PIN` only.
- **`linux_dts`** (`firmware/pin_map_dts.py`) is an overlay FRAGMENT, not a
  board file: controller and GPIO-bank labels are spelled from the instance
  (`&i2c1`, `&gpiob`) and marked GUESSED, because the Linux SoC `.dtsi` is not
  read; an unknown instance is `&todo_<kind>_<n>`. An I2C child is written
  only at an address the built-in table knows (`firmware/i2c_known.py`, 13
  part families, fixed or set by strap pins read off their nets: ground,
  supply, or the bus's own SDA/SCL; `firmware/i2c_eeprom.py` for 24LC / 24AA /
  AT24C / M24C / CAT24 EEPROMs, by maker and density); any other part, or a
  strap on a GPIO, is a comment naming the candidates, never an invented
  `reg`; so are two parts at one address, and a part when only one bus line is
  known. A strap net counts as ground or supply only when a `power_in` /
  `power_out` pin is on it as well as the name (#709), so a sheet whose
  symbols type no pin as power leaves every such strap open. Which straps an
  EEPROM listens to is mostly recalled from datasheets, not re-read: check it. A connector on a
  bus is a comment. `compatible` and `spi-max-frequency` are always GUESSED, and
  so is the `cs-gpios` active level (`1`, active-low) where nothing on the net is
  marked. A device's reset and interrupt line is written (`reset-gpios`,
  `interrupts-extended`, property name GUESSED) where its active level is read
  (#710, next section but one), else listed in a comment.
  Raw cells are used so plain `dtc` compiles it without `cpp`.
- **Third-party checks run in the tool, and say when they did not.**
  `compile_check` (`cc`/`gcc`/`clang -std=c99 -Wall -Wextra -Werror`) and
  `dtc_check` (`dtc -@`) are in every result; an absent tool is `ran: false`
  with the reason. Measured 2026-12-21 with gcc 13 and DTC 1.7.0: the
  `solar_charger`, nRF52832 and STM32F103 outputs compile with no warning.
  The overlay has not been applied to a running Linux kernel.
- **`solar_charger`, re-measured (#465): 3 derived of 34**, unchanged and for
  the reasons above. Two schematic edits would make it 8 (measured on a copy
  of the netlist, `test_solar_charger_derived_count_and_what_the_rest_need`):
  naming the SPI data net `DISPLAY_SPI_MOSI` (+1, `spi2_mosi_pb15`) and naming
  header J8's pins 5-8 after the far end's direction (+4, both UARTs). The 26
  left are not peripheral pins and no edit derives them: 23 nets that are
  plain GPIO lines (enables, status, interrupts, SWD, BOOT0; #710 reads the flags of
  some of them, below), the display's
  chip select (a GPIO in Zephyr, `cs-gpios` in the overlay) and the two
  auto-named nets. They are what the C header and `gpio-line-names` are for.

## Firmware handoff — the Zephyr skeleton is a skeleton, and says where each line came from (SR-2597)

- **A pin is derived only when `check_pinmux` resolves it to one function.**
  The instance a net name leaves out is read from the pin's table
  (`BQ25622_I2C_SCL` on PA9, whose only I2C SCL function is `I2C1_SCL`);
  two candidates stay a TODO naming both, a violation or an `undetermined`
  row is a TODO quoting `check_pinmux`. On `solar_charger` that is 3 derived
  of 34 (I2C1 SCL/SDA, SPI2_SCK), not more: 25 nets name no peripheral, the
  SPI data line is called `DATA`, and **all four UART nets end, past their
  22 Ω resistors, on header `J8` (`Pin_5`…`Pin_8`)** — a pin name that says
  neither TX nor RX. The walk is made and reported in the TODO; it cannot
  invent a direction. That is also why the `MCU_LPUART_RX`/`TX` pair on
  PB10/PB11 is not written: it stays `undetermined`. "The pin's only UART
  function" is deliberately NOT taken as the answer when the direction is
  unknown. Until SR-2618 the board had that pair crossed at U1
  (`MCU_LPUART_TX` on PB10, which is `LPUART1_RX` only), and that rule would
  have written a valid-looking `lpuart1_rx_pb10` on the net named TX. The
  pair has since been swapped in the schematic and on the board, so
  each pin now has the function its net names; the rows are `undetermined`
  only because of `J8`.
- **One hop, resistors and ferrite beads only.** A series part is a two-pin
  part whose reference starts `R` or `FB`, or whose symbol name says ferrite.
  A resistor array (`RN1`), a solder jumper, an analog switch, a level
  shifter or a second resistor in the chain is not walked. A pull-up is
  "walked" too, harmlessly: nothing on a supply rail is named TXD.
- **UART, I2C and SPI nodes, and since SR-2639 STM32 timer-channel PWM, ADC
  and CAN nodes, are written.** A pin `check_pinmux` resolves to `TIMn_CHm`
  becomes `&timersN { pwmN: pwm { pinctrl-0 … } }`, `ADCn_INm` (or the one
  analog candidate of an `AIN` net) becomes `&adcN` with a `channel@m`
  child, `CANn_RX/TX` / `FDCANn_*` becomes `&canN` / `&fdcanN`
  (`firmware/zephyr_periph.py`). Left as TODOs because the schematic does
  not say them: the timer `st,prescaler`, every PWM period and polarity (the
  consumer's `pwms` cells), `st,adc-clock-source` / `st,adc-prescaler` and
  each channel's gain, reference and acquisition time (all required by the
  bindings, so an ADC node does not pass edtlib until filled), the CAN
  `bitrate` and transceiver `phys`. Never written: `ADC12_IN5` (shared by
  two converters — which one samples it is firmware's choice), `ADCn_INNm`
  (differential negative leg), F1's instance-less `CAN_RX`, `TIMn_ETR` /
  `_BKIN`, `LPTIMn_*`, and two analog candidates on one pin (a TODO naming
  both). Since SR-2675 F1's `CAN_RX` IS written when a workspace is given:
  the node (`can_rx_pa11`) from the pinctrl file and the controller from the
  SoC devicetree's one `st,stm32-bxcan` node (`can1`); two controllers
  (F105/F107) stay a TODO naming both. An F1 timer output's node carries
  its role (`tim1_ch1_pwm_out_pa8`) and usually a `_remapN` twin on the
  same pad — that pair stays a TODO, because the AFIO remap must agree
  across the timer's pins. `solar_charger` has no PWM, ADC or CAN net, so
  its count is unchanged (3 derived).
- **A net that names only the KIND (SR-2675, `firmware/pinmux_kind.py`).**
  `MOTOR_PWM`, `VBAT_SENSE`, `CAN_TX` are checked against the pin's
  functions of that kind (timer channel `TIMn_CHm[N]`, analog input, CAN
  RX/TX); exactly one is resolved, "kind from net, instance from pin", in
  `check_pinmux` and the skeleton alike; two are a TODO naming both; none is
  `undetermined` for PWM / CAN. `SENSE` is a weak token — `USB_VBUS_SENSE`
  is a digital line as often as not — so a SENSE net on a pin with no analog
  input stays `not_named` with a note, never a violation. `CAN_H` / `CANL`
  is the transceiver's bus side and is not read. A CAN net with no `TX`/`RX`
  takes the signal from the pin's single CAN function.
- **nRF PWM and SAADC (SR-2675, `firmware/zephyr_nrf_periph.py`).** PWM routes
  to any GPIO, so only a net that spells instance AND channel
  (`PWM0_OUT1`, `PWM0_CH1`) is written — an `NRF_PSEL(PWM_OUT1, …)` group
  and `&pwm0`; `LED_PWM` is a TODO saying the choice is firmware's. A
  channel past OUT3, an instance the SoC lacks (PWM3 on an nRF52832; the
  per-SoC instance list is transcribed from the product specifications, as
  the UART/TWI/SPI one is) and two pins on one channel are `check_pinmux`
  violations. SAADC inputs are fixed pins, read from the symbol's own pin
  names (`P0.02/AIN0`, the Nordic model): an analog net on that pin gives
  `channel@n { zephyr,input-positive = <NRF_SAADC_AINn>; }` with the
  channel index = the AIN number (any 0-7 is valid; this one is
  reproducible); on a pin with no `AINn` it is a violation. A symbol whose
  pin names carry no `AINn` cannot be checked (as before). SPI chip selects are a `cs-gpios` TODO inside the
  bus's node (the active level is not in a schematic); a bus is matched to
  its chip select by the net-name stem (`DISPLAY_SPI_CLK` / `DISPLAY_SPI_CS`).
- **Vendor spellings are read from a Zephyr checkout or marked unchecked.**
  With `zephyr_base` / `$ZEPHYR_BASE`: the pinctrl node label comes out of
  the SoC's `-pinctrl.dtsi`, the include out of the directory listing
  (`stm32f103c(8-b)tx-pinctrl.dtsi`), the SoC symbol out of `Kconfig.soc`.
  `hal_stm32` is found (SR-2639, `firmware/zephyr_west.py`) through
  `$ZEPHYR_MODULES`, then the west manifest read off disk
  (`.west/config` → `west.yml`, `self: import:` and a project's `import:`
  followed one level), then `west list` when west is on PATH, then
  `modules/hal/stm32` — `zephyr_tree.hal_stm32_basis` says which answered
  and `hal_stm32_tried` lists the misses (a project the manifest lists but a
  group filter left uncloned is one). The manifest reader is a line reader
  for block-style YAML; a flow-style manifest falls through to `west list`. Without a workspace: non-F1 node names follow
  `genpinctrl`'s rule `<signal>_p<port><pin>` and are flagged
  `node_checked: false`; the `-pinctrl.dtsi` include, the SoC Kconfig symbol
  and the `board.yml` SoC name are TODOs, so an STM32 skeleton does not
  compile until they are filled. **On STM32F1 an unchecked name can be
  wrong**: a remapped pad's node carries `_remapN` (`i2c1_scl_remap1_pb8`),
  which only the file knows; the line says so. An F1 SPI pin is always a
  TODO naming the `_master` and `_slave` nodes.
- **An F103C8 has no `board.yml` SoC entry in Zephyr 4.4** (`soc.yml` lists
  `stm32f103xb` / `xe`), so that field is a TODO listing what is there.
- **Binding-required properties are read, and placeholders are opt-in
  (SR-2675, `firmware/zephyr_required.py`).** With a workspace, the board as
  written is read back through the SoC `.dtsi` chain
  (`firmware/zephyr_dts_read.py`: includes, `&label` merges,
  `/delete-property/`; no `#if`, no `/delete-node/`) and every node that ends
  `okay` — the skeleton's and the SoC's own (`&rcc`) — is held against its
  binding YAML (`firmware/zephyr_bindings.py`: `include:` with allow/block
  lists, `child-binding:` for ADC channels). `mcus[*].required` lists, per
  node, each required property as set by the SoC, set by the board, a
  placeholder, or a TODO; a TODO also lands in the node as a `REQUIRED by
  <binding>, not set` comment. `placeholders=True` writes a stand-in that
  compiles, marked `TODO placeholder` on the same line: 115200 baud, the
  SoC's HSI as system clock at /1 (`&clk_hsi` enabled), ADC gain 1 (nRF
  1/6), internal reference, default acquisition time, otherwise the
  binding's `default` or first `enum` value. A required property with none
  of these stays a TODO even then. Without a workspace nothing is read and
  `placeholders` does nothing (the result says why).
- **Not written, because no schematic says it:** the clock tree (`&rcc`; the
  oscillator pins' nets are listed as facts — a placeholder at most), UART
  `current-speed` (a placeholder at most), a bus device's `compatible`, `zephyr,console`, the board
  `compatible`'s vendor prefix, `board.cmake` (flash runner), `Kconfig.defconfig`, the
  twister `<board>.yaml`, sleep pinctrl states.
- **Compile status.** With a Zephyr 4.4.0-rc3 workspace the three test
  boards preprocess and compile with `dtc` (every include and `&label`
  resolves). With `placeholders=True`, `solar_charger` and the nRF52832
  fixture build `samples/hello_world` with `west build` as generated (SR-2675,
  `test_placeholder_skeleton_builds_hello_world`), and so do an STM32L451
  board with kind-only PWM / ADC / CAN nets and an nRF52832 board with
  PWM + SAADC + UART, with `CONFIG_PWM`/`ADC`/`CAN` and their drivers on.
  The F103 fixture does not (its `board.yml` SoC name is the TODO above). A PWM + ADC + CAN board for
  an STM32L451 (SR-2639, `test_periph_dts_compiles_against_a_real_zephyr`)
  compiles with `dtc` the same way. CI has no Zephyr: the compile
  test (`KICAD_MCP_ZEPHYR_BASE`) is opt-in and skipped there.
- **The board name is the schematic's file stem**, lower-cased to
  `[a-z0-9_]`, with the reference appended when two nRF/STM32 parts are on
  the sheet. The file layout changed from SR-2585's single
  `<project>_<ref>.zephyr.dts`.

## Firmware handoff — GPIO flags, LEDs, keys and bus devices (#710)

- **One derivation for both devicetree writers** (`firmware/sheet_facts.py`,
  `firmware/bus_devices.py`): the Zephyr skeleton and the Linux overlay give a
  part the same address and a line the same level. Zephyr's child nodes carry
  `reg` and no `compatible`; the Linux ones carry a GUESSED one.
- **Active level comes from a mark, or from how an LED or switch is wired.** Marks:
  `_N`, `#`, `~{…}`, a lower-case `n` before or after an upper-case word, and the
  words `NRST`, `CSN`, `NSS`, `RSTN`, `NCS`, `INTN` … on the net or on a device's pin
  (also past one series resistor). `X_N` beside an `X_P` is a differential leg.
  **An unmarked name decides nothing**: `BQ25622_INT`, `_CE` and `_QON` on
  `solar_charger` are active low by the datasheet and drawn unmarked, so they are
  TODOs naming both levels. A plain `EN` / `ON` pin is quoted, never used, and on a
  net marked active low it makes a TODO. A mark on a connector's pin alone does not decide.
- **A pull resistor is reported, not turned into `GPIO_PULL_UP`.** That flag turns on
  the MCU's own resistor, which a line with one on the board does not need. It
  counts only when it goes to a net named like a rail with a power pin on it.
  Resistor arrays are not read. A do-not-populate part is not read at all.
- **A key needs its pull resistor.** A switch with none is a TODO naming
  `GPIO_PULL_UP | GPIO_ACTIVE_LOW` and the missing resistor; so is an open-collector
  output with no pull-up. An LED needs a series resistor and a rail on its far side, and
  nothing else on the line: one driven through a transistor, or hung on a device's
  status output, is not a `gpio-leds` node. `zephyr,code` / `linux,code` is never read.
- **Other marked lines go to `zephyr,user`** in the Zephyr board. Their direction is not
  stated. Device reset / interrupt lines are there too, and quoted in the device's node,
  since the property name belongs to the binding.
- **`solar_charger`: 3 of 34 pins before; 10 now** (3 peripheral, 1 LED, 1 key, 5
  marked lines), 24 TODOs, was 31. Of those, 15 plain lines and the chip select have
  no mark, 4 are the UART nets, 1 is `DISPLAY_SPI_DATA`, 3 are SWD.
- **What was checked.** `dtc` compiles the overlay of every family, and the Zephyr
  `.dts` with stubs in place of the SoC's files. The new nodes were not compiled against a
  real Zephyr checkout or booted under Linux, and nothing ran on hardware.
- **Not covered: Linux processors** (Raspberry Pi CM, i.MX, AM335x, Allwinner,
  Rockchip). `linux_dts` still refuses them as "no MCU".

## Firmware handoff — the Zephyr skeleton for RP2040 and ESP32 (#465)

- **Same rule as STM32: a pin is written only when `check_pinmux` leaves one
  function.** RP2040 instances come from the built-in function-select table.
  On an ESP32 the GPIO matrix routes any signal to any pin that can drive it
  (`firmware/esp32_matrix.py`), so **the instance comes from the net name**
  (`UART1_TX`, `I2C0_SDA`), or from the chip when it has only one such unit
  (the ESP32-C3's I2C and SPI). `SENSOR_SDA` on an ESP32 or -S3 stays a TODO
  naming `i2c0` and `i2c1`; `LED_PWM` stays a TODO for the LEDC channel.
- **ESP32 pin limits that are checked:** input-only pads (GPIO34-39 of the
  original ESP32) cannot transmit; ADC inputs are fixed pads; units the chip
  lacks are violations; a pad of the module's or chip's own SPI flash
  (GPIO6-11 / 27-32 / 12-17) is never given a function. Strapping pads,
  USB pads and pads that some parts give to flash or PSRAM (ESP32 GPIO16/17,
  S3 GPIO26 and 33-37) or to the flash supply (C3 GPIO11) are written, with a
  comment and a `check_pinmux` advisory; the part number is not decoded to
  decide whether PSRAM is fitted. Touch, RTC, DAC, RMT, I2S, SDMMC, Ethernet
  and MCPWM are not modelled. On the original ESP32 a comment on the `&adc1`
  node warns that ADC2 shares its converter with Wi-Fi; `check_pinmux` does not.
- **Clocks.** The RP2040 gets a `Kconfig.defconfig` with
  `I2C_DW_CLOCK_SPEED` 125: Zephyr's I2C driver counts SCL in cycles of that
  figure, and its default of 32 would run a 100 kHz bus at about 434 kHz
  (calculated). It is right for the SoC file's 125 MHz only. A crystal that is
  not 12 MHz (RP2040) or 40 MHz (a bare ESP32 chip) is a TODO; the clock tree
  is not rewritten for it.
- **Boot flash size** comes from the flash part on the RP2040's QSPI nets, or
  from an ESP32 part number that states it (`-N8`, `-H4`, `FH4`). Otherwise it
  is a TODO, and `placeholders=True` writes a stand-in (2 MB / 4 MB) that says
  so. The RP2040 gets one code partition over the whole flash (GUESSED); an
  ESP32 gets Zephyr's own default partition file for the size. An RP2040
  flash the second-stage list does not know gets the slow generic `03h` reads.
- **Not written:** PIO programs, USB device, the RP2040's second core, the
  ESP32's second CPU image (`appcpu`), Wi-Fi / Bluetooth, PSRAM. Only the
  `procpu` target is emitted, so `build_target` is `<board>/esp32/procpu`
  there. A part with several CPU clusters (nRF53, nRF54, STM32H745 / 747 / 755 /
  757) has `build_target: null` and a `build_target_todo` naming them; its files are
  still named for no cluster, so they do not build until one is chosen.
- **What was checked, 2026-12-23.** Every macro name the writer can spell is
  compared, both ways, with a committed list taken from Zephyr's headers
  (`tests/datasets/zephyr_pinctrl_465/`, Zephyr main at `25a34046`, 4.5.99).
  Against that checkout the four test boards pass the C preprocessor and
  `dtc` 1.7.0. With `placeholders=True` they build `samples/hello_world` with
  `west build` and SDK 1.0.1, with the I2C and SPI drivers on, and ADC, PWM
  and CAN where the board has such a net. CI has no Zephyr, so those tests are opt-in
  (`KICAD_MCP_ZEPHYR_BASE`). **No image was run on hardware**, and no other
  Zephyr release was tried.

## Firmware handoff — `check_pinmux` checks names, against a table whose source it reports (SR-2586)

- **A net's required function is its NAME, read by SR-2585's `net_signal`.**
  UART, I2C and SPI signals; plus a net that spells one of the MCU's own
  function names token for token (`TIM1_CH2`, `ADC1_IN5`) and `AIN` / `AINn`.
  A net called `LED1` or `BQ25622_INT` names no peripheral: its pin is
  `not_named` and nothing was checked — 25 of the 34 connected GPIOs on
  `solar_charger`. USB, QSPI, I2S and SAI nets are checked only when the
  net carries the vendor's exact signal name; since SR-2675 a net that names
  only the kind — `PWM`, `CAN`, `SENSE` — is checked against the pin's
  functions of that kind (see the Zephyr skeleton section).
- **The far parts are read by the other check (#1315).** The pin check looks at the MCU's own
  pins and at net names, so SDA on SCL at a sensor passes it. The tool therefore returns
  `bus_lines` of `enhanced_erc_report` too, for the whole sheet also with `ref`, and its verdict
  counts: an exchange is `violations`, a line no pin settles makes a clean result `incomplete`.
  UART lines exchanged under net names that say nothing are `not_assessed` there, not a finding.
  The `RXD` of a CAN, LIN, RS-485 or infrared transceiver sends and is not crossed: a pin with
  CAN's (or a UART's) RX settles it, or a net called RX at a pin with no list of functions; one
  exchanged there is `not_assessed`. The pin check reads such a part the same way where the net
  has a UART's name (#1367, next entry).
  The `pinmux` row of `design_review` has the pin check only; `bus_lines` is in its `bring_up` row.
- **A transceiver is recognised by its pins, not by its part number (#1367).** One rule serves
  both checks and `export_pin_map` (`transceiver_pins`): a pin on the bus side (`CANH`, `LIN`,
  `LBUS`, `IRED...`, or `A` and `B`), and a pin type that says `RXD` sends or `TXD` listens.
  On KiCad's stock symbols it names the 91 transceivers that have an `RXD` / `TXD` and nothing
  else. With a `UART_RX` net, right wiring is then `ok`; the exchange is a violation where the
  MCU pin can carry only one of the two, else `undetermined`. Not covered:
  - A symbol with bus pins and types that do not settle it could be a UART device with a bus too:
    `RXD` and `TXD` both `passive`, `bidirectional` or `unspecified` (as on most symbols adopted
    from a parts shop), or types that contradict each other (both `input`,
    or a second port that runs the other way). The pin check leaves
    it `undetermined`, wired right or wrong: set the two pin types. `bus_lines` takes such a part
    for a transceiver, but does not guess from `A` and `B` without a `DE` or `RE`: two TX pins
    joined at such a part are a question there and no violation. Only the data pins count:
    `TX_EN` or `RX_LED` settles nothing.
  - A transceiver whose symbol draws `RXD` as an input, and `TXD` not as one, is read as a UART
    device: its right circuit is refused. So is one with `A` and `B`, no `DE` or `RE`, a `TXD`
    drawn as an output and an `RXD` that says nothing. Correct the pin type.
  - A bus pin under another name is not seen, and the part is read as a UART device: `A+` / `B-`,
    `485_A` / `485_B`, an infrared part's `LEDA`. Rename it to `A` and `B`, or `IRED_A`.
  - A transceiver past a series resistor is not read where a pin on the net itself has a UART's
    name (a USB bridge on the same line): only the nearer part is checked.
  - A modem named from the host's side has no bus pin and is still read as a UART device, so its
    right circuit is refused where the net has a UART's name. In the stock library: LENA-R8001,
    SARA-U201, SARA-U260, SARA-U270, SARA-U280, UL865 and the FX614. Many more modems do the same
    with `RTS` and `CTS` alone.
  - An RS-485 part with `RO` / `DI` or `R` / `D` names no direction: `undetermined`.
  - A CAN transceiver on a net called `UART_RX` at a pin with CAN and no UART is a violation, as
    the net asks for a UART. Name the net `CAN_RX`.
- **A number in the name has to be the pin's (#465).** `ADC1_CH1` on a pad with
  `ADC1_CH4`, or `CAN2_TX` on a chip with one CAN controller, is a violation
  that names both; they were `ok` before. A bare `ADC3` on a pad of another
  converter is `undetermined`, because boards also count their own analog nets that
  way; `AIN3` is compared only on parts whose inputs are called `AINn`. `ADC_CS`,
  `ADC_DRDY`, `CAN_STBY` and the like are read as lines of an external part
  (`undetermined`, nothing checked), from a fixed word list.
- **CAN and SPI data direction (#465).** The far end is read for CAN as for a
  UART: a transceiver's `TXD` (or `D`, on a part from a CAN library) makes this
  pin TX whatever the net is called. A `MISO` net on a pin named `DI`, or the
  reverse, is `undetermined`. Where no far-end pin name says, a chip that can put
  either signal on the pin (an ESP32) follows the net name, and `basis` says so.
- **`undetermined` is not a pass, and a UART whose far end names no
  direction is undetermined.** Whose TX a net names is read from the pin at the far end
  (a connector's label only when name and pin agree with it);
  `MCU_UART_TX -> R34.1` ends on a resistor, so the row states what the pin
  can be and stops. A net named TX on a pin that is RX only is reported as
  `as_named_from_the_mcu: unavailable`, not as a violation: if the name is
  the far end's, the wiring is right. `solar_charger` had exactly that until
  SR-2618 (`MCU_LPUART_TX` on PB10, `LPUART1_RX` only); the pair was crossed
  and has been swapped, so today its four UART rows (PB6, PB7, PB10, PB11)
  all read `available` and the board has no violation. Since
  SR-2597 the resistor IS walked (one hop), and on this board
  it reaches header `J8`, whose pins name no direction — so the rows are
  still `undetermined`, now saying what the walk found. A pin with no UART in
  either direction IS a violation without the direction.
- **Names, not AF numbers.** The symbol alternates and ST's XML carry
  `USART1_TX`, not `AF7`; two functions that cannot be selected together for
  reasons other than "same signal on two pins" are not seen. Clock trees,
  5 V tolerance and drive strength are out of scope.
- **The symbol-alternates source is stock ST symbols only**, and as stale as
  the KiCad library that placed the symbol. 1,652 of KiCad 10's 2,859
  `MCU_ST_STM32*` symbol files carry the lists (the rest `extends` one that
  does; the schematic embeds the flattened symbol). `MCU_Nordic`,
  `MCU_RaspberryPi:RP2040`, `MCU_Microchip_ATmega` and every generated or
  hand-drawn MCU symbol carry none. A non-ST symbol that does list alternates
  is used and labelled `origin: symbol author`.
- **A vendor file is matched by PAD NAME, not pin number**, because an
  open-pin-data XML or a `-pinctrl.dtsi` may be for another package of the
  die; a file that names fewer than half of the symbol's GPIO pads is refused
  as "a different part". Nothing checks that the file is for the exact order
  code. A Zephyr `-pinctrl.dtsi` lists only pads that have a node, so a pad
  it omits is `undetermined`, and its `analog_pXn` nodes are not read.
- **Nordic: the model, not a table.** Serial signals pass on any GPIO. What
  is checked is what the symbol's pin names carry (`AINn`, `NFCn`, `XLn`,
  `RESET`) and three hand-transcribed product-specification facts: serial
  instance counts and the shared SPIn/TWIn peripheral IDs for nRF52832 /
  52833 / 52840, and the "low frequency I/O only" pin lists for nRF52832 /
  52840 (advisory, raised for SPI only). Any other nRF gets a note that the
  instance was not checked. nRF53's dedicated high-speed pins are not
  modelled. SR-2585's own nRF52832 fixture wires a net named `DBG_UART1_TX`;
  an nRF52832 has one UART, so that fixture reports one violation — it is a
  pin-table fixture, not a clean pinmux reference.
- **The datasheet pass is ON by default (since SR-2668; opt-in under SR-2617)
  and never yields `ok` unreviewed.** Benched live against ST's `STM32_open_pin_data` on three
  datasheets (claude-opus-4-8, $0.50-0.89 and 69-171 s each): every GPIO pad
  and pin number found (WLCSP ball names too), recall 1.0 on the UART/I2C/SPI
  signals `check_pinmux` reads — but precision 34/40 on STM32L412 WLCSP36:
  the die-level AF table lists USART3 / I2C2 / SPI2, which that package does
  not have, and a false "can carry" turns a real violation into a pass
  (F407 58/58, L431 56/56). SR-2617 therefore made `datasheets=` need
  `allow_datasheet_extraction=True`; after SR-2668's instance drop (below) the
  owner turned it on by default (2026-11-15) — `datasheets=` runs it,
  `allow_datasheet_extraction=False` turns it off, the result carries a `warnings` entry,
  and a pin the extraction says CAN carry the signal is `undetermined`
  (`kind: unconfirmed`) until a person sets `"reviewed": true` in the cached
  JSON; its violations stand. Before SR-2617 the pass could not run at all:
  with `max_tokens=32000` the SDK refuses a non-streaming call, so it now
  streams. Page finder: until SR-2666 it picked 2 wrong pages on
  the RP2040 datasheet (its table prints `22 SPI0 SCK UART1 CTS`, no
  `GPIO22`, no underscores) — given the right 4 pages by hand the
  extraction got all 90 RP2040 UART/I2C/SPI pairs right (since SR-2667 it
  scores 90/90 against the built-in table below, and the ST serial counts
  above read 64/64, 63/63, 37/43 because `SPIn_NSS` is now read too).
- **RP2040 is checked against a built-in table (SR-2667)**, the datasheet's
  §2.19.2 function select F1-F9 for GPIO0-29 plus ADC0-3, verified in the
  tests against the pico-sdk's BSD-3 `io_bank0.h` FUNCSEL list (committed
  under `tests/datasets/rp2040_funcsel_2667/`). Not in it: F0 JTAG and F8's
  USB external-PHY muxing (undocumented in the datasheet table), and QSPI
  pins. RP2350 has no built-in table and stays `unchecked`. ESP32, -S3 and
  -C3 have one too, made from GPIO-matrix limits (#465, above). A TABLE's
  `SPIn_RX` / `SPIn_TX` are read as MISO / MOSI, which is the RP2040 as SPI
  controller; as a peripheral they swap, and every SPI data row decided that
  way carries a `note` saying so — including a `violation` for MOSI on an
  RX pin, which is right wiring for a peripheral. A NET named `SPI0_TX` is
  never read as MOSI, only as the RP2040's own function name, token for
  token. Chip select (`SPIn_CSn`, ST's `SPIn_NSS`) is read as signal `cs`,
  but a chip-select net still needs only a GPIO (`cs-gpios`). PWM / PIO /
  clock nets are checked only when spelled as the table spells them
  (`PWM3_A`, `CLOCK_GPOUT0`).
- **An extraction drops the peripheral instances its package does not
  bond out (SR-2668).** The AF table is printed per die, so a small package
  still lists instances it lacks; `extraction/package_instances.py` drops
  an instance whose core signal set is not on the package's pins (UART /
  USART / LPUART / CAN: TX+RX; I2C: SCL+SDA; SPI: SCK + one data line, RX/TX
  spellings included; SDMMC/SDIO: CK+CMD+D0) and records each drop in the
  table's `dropped_instances` and `notes` (cached JSON and
  `data_source` both carry it). On the replayed SR-2617 recordings this
  removes exactly the six false pairs (L412 WLCSP36: I2C2, SPI2, USART3)
  plus L431 LQFP48's SDMMC1 D4/D5 — serial precision 1.0 / 1.0 / 1.0,
  recall unchanged at 1.0. Blind spot: an absent instance whose signals
  ARE all bonded out passes completeness; since SR-2685 the device-feature
  COUNT (below) catches it only when the count is 0. A genuinely present instance
  that is only half bonded out (TX-only UART) is dropped — a visible
  violation, never a silent pass. A reviewed table is never filtered. The
  pass is ON by default since this change (owner, 2026-11-15); the
  `undetermined`-until-reviewed gate stays.
- **The device-feature counts confirm, veto or zero a kind; they never pick
  an instance (SR-2685).** The extraction also reads the datasheet's "device
  features and peripheral counts" table (ST Table 2, the ordered part's
  column) into `peripheral_counts`; the page finder adds that table's pages
  (caption `Table N. … peripheral counts`, not the list-of-tables line).
  Only kinds with a completeness rule take a count (UART/USART/LPUART, I2C,
  SPI, CAN/FDCAN, SDMMC/SDIO) — the timer rows count per class. Per kind,
  `count_findings` says `confirmed`, `zero` (every instance dropped: L431
  LQFP48 SDMMC "No"), `short` (the half-bonded instances are kept) or
  `ambiguous`: MORE instances are fully bonded than the count allows, so one
  is absent and the table does not say which (L412-T's I2C 2 are I2C1 +
  I2C3, not the first two). An ambiguous kind is flagged, never resolved:
  nothing is dropped, its rows in `check_pinmux` name the ambiguity, and no
  instance name ever comes from a count. On the three SR-2617 replays the
  counts confirm every kind and change no number (serial 64/64, 63/63,
  37/37, recall 1.0) — the bench has no fully-bonded absent instance; the
  tests simulate one of each kind. A misread count of 0 would drop a real
  kind (a visible violation, never a silent pass); a count read too HIGH
  re-admits SR-2668's half-bonded instances as `short`.
- **Bus grouping is by net-name stem.** `SENSOR_I2C_SCL` + `SENSOR_I2C_SDA`
  are one bus and must share an instance; `SCL1` + `SDA_SENSOR` are not seen
  as one.
- **The pin-function page finder is a text heuristic (SR-2666).** A page
  counts when it names two UART/I2C/SPI signals (joined by `_`, a space or
  nothing) and five pins: five pad names (`PA9`, `GPIO4`, `P0.06`), or five
  rows that start with a bare pin number and carry two signals each — the
  RP2040 layout, where it now reaches pp. 13-14 and 238-239 (13 pages sent,
  was 2 wrong ones), while the three ST datasheets of the SR-2617 bench get
  the same pages as before. A table whose pads are spelled some other way
  and whose rows are not numbered qualifies no page: on the NXP i.MX RT1062
  datasheet (`GPIO_AD_B0_00` pads) the finder falls back to the pinout
  pass's pages, before and after SR-2666.

## Firmware handoff — `suggest_pin_swaps` scores one swap at a time on the ratsnest (#466)

- **It proposes, it does not apply.** A swap is a spec edit; the schematic,
  the board and the pin map follow from the next build. Gains are measured one
  by one on the placement as it is, so two suggestions may not add up, and a
  rebuild that re-places the board can change them: apply one, rebuild, rerun.
- **No router.** The score is the crossings between the nets' minimum spanning
  trees, then half-perimeter length (at least 1 mm when no crossing goes).
  Fewer crossings do not promise a better route: `check_placement` records how
  weakly the count ranks reasonable placements. Poured nets are not scored.
- **One net, or two nets trading pins.** Moving a bus whole to another
  instance (I2C1 to I2C2) is not tried; a net that names its instance would
  have to be renamed for that anyway. A net whose pin has several matching
  functions moves only to a pin that carries all of them.
- **A net that names no function is never moved.** `LED1` could go anywhere,
  but nothing verifies that, so it is in `not_considered`; an exchange with it
  is a conflict.
- **STM32F1: a peripheral with a second wired pin is a conflict** (`f1_remap`).
  Its AFIO remap moves all of a peripheral's pins, and the symbol's function
  lists do not say which remap a pad belongs to, so valid whole-group moves on
  an F1 are not found.
- **A shared package pin is always a conflict**, even when the function names
  its pad; so is a pin whose name or functions say debug, reset, boot or
  crystal, whether or not this design uses that. JTAG-only pins (PA15, PB3,
  PB4) get a note.
- **An unreviewed datasheet extraction is not a source**, and there is no
  `datasheets` parameter: pass the reviewed JSON as `pin_data`.

## Impedance under solder mask, and which dielectric an inner trace is in (SR-3120)

- **A mask is modelled only where the stackup DECLARES it: a thickness AND an
  `epsilon_r` on `F.Mask` / `B.Mask`.** A new KiCad board and every board this
  repo wrote before SR-3120 carry `(thickness 0.01)` and no dielectric constant;
  that declares nothing, and every outer-layer figure on such a board is bare
  copper, as before, now labelled (`impedance_basis: "bare_copper"`,
  `solved_for: "bare_copper"`). Bare copper reads ABOVE the masked line: on
  the catalog outer layers the mask takes 0.7 % (0.5 mm trace on a 2-layer
  core, 10 um of dk 3.3) to 12 % (0.09 mm, 40 um of dk 4.2) off a single-ended
  line and up to 21 % off a 0.09 / 0.1 mm pair, so an undeclared mask is not a
  small omission on a narrow trace.
- **Where a mask is declared, the masked figure is the line's impedance.**
  Readers report `z0_ohm` (bare) and `z0_masked_ohm` side by side with
  `impedance_basis: "masked"`, and take `deviation_pct` / `within_tolerance` /
  `suggested_width_mm` on the masked one; `impedance_solve: "width"`, the
  differential width solve and the height back-solve all target it
  (`solved_for: "masked"`). The mask comes from the spec
  (`board.mask_epsilon_r`, with `mask_thickness_mm` and optionally
  `mask_over_laminate_mm`) or, when the stackup starts from a fab-catalog
  entry, from what that fab publishes. **A board built on a catalog profile
  therefore changed at SR-3120**: its mask layers now carry the fab's figures and
  its solved outer-layer widths are narrower (50 ohm on JLC04161H-3313 F.Cu:
  0.175 -> 0.155 mm).
- **The geometry is a conformal coat with square corners.** `thickness` (the
  one figure KiCad's stackup holds) is the coat on the top AND the side walls of
  the trace; the coat over the bare laminate beside the trace — and between the
  two traces of a pair — is the same thickness unless a second figure is given.
  A gap narrower than twice the coat is filled to the top. Real LPI mask is
  rounded and thins at the trace's shoulders; nothing here models that.
- **JLCPCB publishes two thicknesses; KiCad's format holds one.** JLCPCB's
  impedance page gives 0.6 mil over the trace, 1.2 mil over the substrate and
  1.2 mil between traces, dk 3.8 (no frequency). Read as ONE thickness that
  coat is 1-3 % off on a narrow trace whichever figure is used (0.6 mil
  everywhere reads +2.2 % at 0.09 mm, 1.2 mil -1.4 %), so both are carried:
  `(thickness 0.01524)` plus `(material "solder mask, 0.03048 mm over
  laminate")`, a string this repo writes and reads back (the storage decision
  on SR-3151: it stays in the string). "Between traces" is read as the
  over-laminate figure. `kicad-cli pcb upgrade --force` — KiCad re-saving the
  file — keeps the string.
- **A KiCad 10.0.8+ re-save turns this repo's stackup paste entries into
  "dielectrics" (#132).** The emitted board's layer table has no `F.Paste` /
  `B.Paste` while its `(stackup)` names them; KiCad 10.0.0 saves them back as
  they are, but 10.0.8 and 10.0.9 write each one as `(layer "dielectric N"`
  `(type "Top Solder Paste") (thickness 0) (material "FR4") (epsilon_r 4.5)`
  `(loss_tangent 0.02))`. The mask strings survive the save. The stackup reader
  takes a layer whose `type` is a solder paste or a silk screen as what the type
  says, whatever its name, so such a file reads the same stack as before (it
  had two phantom zero-thickness dielectrics outside the copper, and the outer
  layers were no longer the copper the mask rides on). A board KiCad itself
  made (solar_charger, whose layer table has the paste layers) keeps its paste
  entries on 10.0.9. Since #105 the emitter declares `F.Paste` / `B.Paste` too,
  so a board built now gets its paste gerbers; one built before that does not.
- **Gerbers are the fab layers, and drill files are separate for plated and
  non-plated holes (#708).** `export_gerbers` plots copper, mask, paste, silkscreen
  and Edge.Cuts; courtyard, Fab, margin, adhesive and User layers are plotted only
  when `export_fab_package(extra_gerber_layers=[...])` names them. What follows:
  - KiCad writes no file for a layer the board does not declare. A pad on `F.Paste`
    on a board without that layer (an emitted board from before #105) gets no
    stencil opening. The export warns and `gerber_layers.missing` names the layer; it
    does not add the layer, and `ok` stays true.
  - A note drawn on the board on `Dwgs.User` (solar_charger has 7 such items) is
    not in the package unless asked for; `gerber_layers.not_plotted` and a warning
    count them. Items inside footprints are not counted: a glue dot on `F.Adhes`
    is left out with nothing said.
  - KiCad always writes `-NPTH.drl`, with no hits on a board that has no such hole.
- **A board whose mask `material` is edited in KiCad loses the second figure,
  and the readers now say so (SR-3151).** KiCad shows that string in Board Setup;
  picking one of its own materials ("Dry Film", "Epoxy", "Liquid Ink") or
  retyping it leaves a one-thickness mask. The stackup reader then puts a
  `material_warning` on that layer's mask — `code: "mask_material_unparsed"`,
  the `layer`, the `material` found, `expected_over_laminate_mm` where known,
  and `using` (the layer's one `(thickness)`, over the copper and over the
  laminate) — and every surface that reads impedance under the mask carries
  it: `solder_mask_warnings` plus a sentence in `warnings` on
  `analyze_impedance`, `analyze_length_match`, the `controlled_impedance_feed`
  rule of `check_rf_structure_layout` and the impedance coupons; in the fab
  bundle's stackup record (`impedance.solder_mask_warnings`, the order note
  and a `stackup:` warning); and as a `solder_mask` warning from
  `validate_against_fab` on a board file. The figure itself is not repaired:
  the reading is still taken on one thickness (1-3 % off on a narrow trace on
  JLCPCB's coat),
  named in the warning. Only the `.kicad_pcb` is read, so "should state one"
  is decided from the file (`analysis/mask_material.py`): the board's layers
  equal a catalog stackup whose fab publishes a separate over-laminate
  thickness and the mask layer either carries some other string or still has
  exactly that fab's thickness and dk; or the other mask layer still states
  one; or the string is a near miss (names the laminate / substrate, or gives
  a length "over" something). A mask with none of these stays quiet — none of
  the 184 tracked boards warns. **Blind spots:** (1) a two-thickness mask that
  came from a spec (`mask_over_laminate_mm`) on a stackup no fab publishes,
  with BOTH strings replaced by text that names neither a laminate nor a
  length, is indistinguishable from a one-thickness mask and is read as one
  without a warning; (2) the pattern is exact — `mm over laminate`, lower
  case — so `0.03048 mm over the laminate` warns rather than parses; (3) a
  mask layer whose `epsilon_r` was removed declares no mask at all, which the
  readers already report as `impedance_basis: "bare_copper"`, not through
  this warning.
- **OSH Park publishes one thickness and a 1 MHz dielectric constant.** The
  stackup tables list `solder resist 0.6 mil (0.0152 mm)` with no statement of
  where it is measured; it is taken as the coat over the copper AND over the
  laminate. The dk (4.5) is from the Taiyo PSR-4000BN datasheet OSH Park links,
  measured at 1 MHz; a mask reads lower at 1 GHz and nothing published says by
  how much. At dk 3.8 instead of 4.5 the masked figure is 0.3-1.0 % higher.
- **The mask model is a ratio, validated on a box.** The masked figure is the
  bare-copper model times the masked / bare ratio of a 2-D boundary-element
  solve of the coat. Against the 2-D finite-difference oracle the masked figure
  is within 2.0 % on every catalog outer layer (0.09-0.5 mm, gaps 0.1-0.3 mm,
  10-40 um, dk 3.3-4.2), and the ratio alone within 0.8 % over
  `line_models.MASK_LIMITS` (coat 0.1-1.5 x the copper thickness, dk up to 5,
  laminate coat up to 0.9 of the coated trace's height). A declared mask
  outside those limits gives `z0_masked_ohm: None` with a `mask_status` and the
  basis falls back to bare copper — said, not guessed.
- **A bare grounded-coplanar trace is read from a 2-D solve, within 2.5 %;
  outside the solve's range it is refused, and the chip-antenna rig's feed
  rule did not move (SR-3331).** `coplanar_z0` / `coplanar_eps_eff`, and so
  every `coplanar_gaps` net (`z0_ohm`, `eps_eff`, `delay_ps`,
  `suggested_width_mm`), `solve_coplanar_*_for_z0` and the bare section of a
  coplanar net under a mask opening, are a boundary-element solve of the bare
  cross-section with copper of real thickness (`coplanar_mask.coplanar_bare`,
  model `grounded_coplanar_bem`; 5-15 ms, cached). Until SR-3331 they were a
  conformal-mapping closed form with a strip-widening thickness correction,
  described in the code as exact: against the 2-D finite-difference oracle
  (`tests/_fd_line_oracle.py`, `coplanar=`) on the nine catalog outer layers
  it read Z0 -16..+30 % and eps_eff -70..+11 % (the correction closes a
  fab-floor slot beside a wide trace; its eps_eff term is 10-50 % low at t/s
  0.2-0.4; it does not tend to a microstrip as the slot widens). **Measured,
  same oracle at its default mesh:** Z0 +0.04..+1.27 % and eps_eff
  -1.02..+0.92 % on 414 catalog sections (0.09-3 mm wide, slots from the
  fab's clearance floor to 4 h); Z0 -0.27..+2.24 % and eps_eff -2.19..+1.53 %
  on 199 corner boards (h 0.06-3.2 mm, 0.5-2 oz, eps_r 2.2 and 10.2), the
  worst being 2 oz traces as tall as they are wide on eps_r 10.2, where the
  oracle's own default mesh is 1.7 % from its limit. `BARE_ACCURACY_PCT`
  states 2.5 % for both (fixed before the measurement) and a report with a
  coplanar net carries it as `coplanar_model`. What moved, as examples: the
  2-layer feed w 0.8 / slot 0.15 on 1.53 mm reads 49.5 ohm (45.2 before; the
  oracle 49.1); 50 ohm at a 0.2 mm slot on that board is 1.03 mm wide (0.84
  before, a line that reads 53 ohm). **Refused, not guessed:** outside
  `coplanar_mask.BARE_LIMITS` (w/h 0.02-50, s/h 0.02-100, s/w 0.025-80,
  t/h 0.005-1.2, t/s and t/w 0.0025-1, eps_r 1-10.2) the functions raise
  `OutsideModelRange` and a reader row carries `z0_ohm: None`, `status:
  "outside_model_range"` and the reason, with its delay on the microstrip
  form. That includes copper of no thickness (the closed form's "exact"
  case), a 1 oz trace beside a slot wider than 14 mm (t/s), and a slot of
  100 h or more — read those as microstrip. A width or slot solve whose
  target no dimension in range reaches raises too; the bisection it replaces
  returned the end of its 0.02-20 mm bracket as if it were the answer.
  **Not moved:** the chip-antenna surrogate rig draws its GCPW feed at the
  width the OLD closed form gives for 50 ohm at a 0.3 mm slot (1.0741 mm on
  the 2450AT18 EVB stack), and its calibration records were fitted on that
  rig, so the formula is kept verbatim as the rig's rule
  (`openems/chip_feed_rule.py`) and the default layout is unchanged. That
  line reads 51.8 ohm on the solve, not 50; the layout's `feed_z0_model_ohm`
  and `feed_width_for_slot` now report the solve's figures (63.75 ohm for the
  record's line at its 1.0 mm slot, 63.1 before). Re-deriving the rig on the
  solved width needs a rig-version bump and solver time (SR-3344).
- **A grounded-coplanar net under a declared mask is read from its own 2-D
  solve of the coated section, beside the bare solve (SR-3304, SR-3331).**
  `coplanar_gaps` (net -> slot in mm; `analyze_impedance`,
  `analyze_length_match`, `line_from_board` and the two MCP tools) is still
  the only way a net is known to be coplanar: nothing detects the copper
  beside a trace. On a board whose stackup declares a mask such a net now
  carries `impedance_basis: "masked"`, `z0_masked_ohm`, `eps_eff_masked` /
  `delay_masked_ps` and `mask_model: "coplanar_conformal_mask_bem"`, read from
  a boundary-element solve of the coated cross-section
  (`analysis/coplanar_mask.py`: the trace, the copper either side, the coat in
  and over the slots). Measured against the 2-D finite-difference oracle
  (`tests/_fd_line_oracle.py`, `coplanar=`): Z0 within 1.2 % and eps_eff
  within 0.5 % on every catalog outer layer (3,840 points: 0.09-3 mm wide,
  slots from the fab's clearance floor to 4 h, each fab's mask and 10-40 um x
  dk 3.3-4.2), within 2.0 % / 1.9 % on 2,880 corner boards;
  `coplanar_mask.ACCURACY_PCT` states 2.5 % for both, `coplanar_mask.LIMITS`
  is the swept span, and a coated section outside it gives `z0_masked_ohm:
  None` with a `mask_status` / `mask_reason` and stays on the bare basis.
  **How large the mask is on this line** (oracle, catalog masks): Z0 -0.5 to
  -12.6 %, eps_eff +1.1 to +31 %; at the clearance floor that is 1.5-2.4 x the
  effect on a microstrip of the same width on the multilayer prepregs and
  2.5-4.6 x on the 2-layer boards, and with slots of 2 h or more it is the
  microstrip's. **The masked figure is NOT a ratio on `z0_ohm`, and the two
  are now comparable.** Since SR-3331 the bare figure (`z0_ohm`, `eps_eff`,
  `delay_ps`) is the same boundary-element solve on the bare section, on
  panels of its own (the coat sizes the coated section's). Measured on 4,908
  coated sections (the catalog grid under each fab's mask and the 10-40 um x
  dk 3.3-4.2 sweep, the corner boards under four coats): `z0_masked_ohm` is
  below `z0_ohm` on every one (by 0.6-20 % on the catalog) and
  `eps_eff_masked` above `eps_eff`, and masked / bare is the oracle's own
  mask effect to 0.7 % (Z0) and 1.2 % (eps_eff) on the catalog, 1.2 % and
  2.3 % on the corner boards. That order is measured, not built in: a coat
  whose effect is under that scatter (a dielectric constant near 1) can read
  either side of the bare figure. (A coated / bare ratio on one set of panels
  carried by the bare solve was measured as the alternative and is worse on
  each count: masked eps_eff 1.7 % from the oracle on the catalog instead of
  0.5 %.) Before SR-3331 the bare figure was a closed form up to 30 % from the
  oracle, a masked row could read ABOVE its bare one, and the report said so;
  that note is gone. The bare solve is what a coplanar net reads on a board
  with no declared mask, under a mask opening (the open section of the SR-3150
  split), and in `suggested_width_mm` when the row's basis is bare; on a
  masked basis `suggested_width_mm` is the width whose MASKED impedance is
  the target (0.868 mm against 1.026 mm bare for 50 ohm at a 0.2 mm slot on
  the JLC 2-layer board). The opening test is
  on the trace's own width: a window over the trace that leaves the slots
  coated reads as bare, although most of this line's field is in the slots.
  No solve builds a coplanar line (`impedance_solve`, the coupons and the
  diff-pair solves are microstrip / stripline), so no solve record changes;
  the chip-antenna rig's GCPW feed width stays on its frozen rule (the entry
  above, SR-3344), and that rig carries no mask (SR-3305, below).
- **A trace under a mask OPENING is read as bare copper by the three board
  readers, and by nothing else (SR-3150).** On a board whose stackup declares a
  mask, `analyze_impedance`, `analyze_length_match` and
  `ibis_link.line_from_board` test each routed outer-layer track against the
  openings on its side (`analysis/mask_openings.py`; the result carries a
  `mask_openings` block). **Read as openings**, each checked against KiCad
  10's own `F.Mask` gerber: graphics on `F.Mask` / `B.Mask` (`gr_` / `fp_`
  line, rect, circle, arc, poly, curve, with stroke and fill); pad apertures
  with `solder_mask_margin` at pad, footprint and board level (none on a pad
  with no copper layer, as KiCad plots it); a track that lists the mask layer
  (`(layers "F.Cu" "F.Mask")`, KiCad 9's own way to expose a trace); the
  STORED fill of a zone on a mask layer. **Not read, and named in
  `mask_openings.not_read` / `approximated` when present:** text, text boxes,
  dimensions, tables and images on a mask layer; a mask zone with no stored
  fill (KiCad plots nothing for it either); custom, trapezoid and chamfered
  pads beyond their anchor rectangle. **Vias are not read at all** (an
  untented via opens the mask over its own ring only), and **the aperture of a
  pad of the track's own net is not an opening**: it is the track's landing,
  where the copper is the pad, so the 0.1-1 mm of track inside it stays on
  the row's figure as before. The test is on the track's FULL WIDTH, five
  points across: a window narrower than the trace leaves the side walls
  coated and is reported (`mask_partly_open_length_mm`) but read as covered.
  Transitions are located to 1 um; an opening shorter than 0.05 mm along the
  track can be missed; an arc track is measured on its chord, as its length
  is. **A partly open net is two sections and no impedance is blended:**
  `mask_open_length_mm` reads `z0_ohm`, `mask_covered_length_mm` reads
  `z0_masked_ohm`, `impedance_basis` (and with it `deviation_pct` /
  `within_tolerance` / `suggested_width_mm`) is the LONGER section's — the
  masked one on a tie — and `other_section` carries the shorter one with its
  own verdict; `delay_line_ps` is the open length at the bare delay plus the
  rest at the masked one (`delay_basis: "mixed"`), and the skews are taken
  on it. `line_from_board` simulates ONE section at the longer section's Z0
  with that summed delay and warns that the step is not simulated. A
  differential entry (`diff_spacing_mm`) names each leg's open length and
  moves to the bare Zdiff only when the open section leads on both legs. The
  open length of a multi-layer net is counted on every masked outer layer but
  read on the dominant layer's figures, like the rest of its length. Still
  bare-blind: `impedance_solve: "width"`, the coupons and every other solve
  take a declared mask to cover the trace. The antenna / distributed-element
  feed-width solves and their openEMS rigs carry a declared mask since SR-3305
  (next entry); the export carves these same openings out of the coat.
- **The openEMS rigs of the antenna and distributed-element paths draw the
  DECLARED solder mask, and their feed widths are solved under it (SR-3305).**
  The decision: an antenna or a distributed element ships under mask (bare or
  thinly tinned copper corrodes and wears), so where the stackup declares one
  the solve has it — over the feed, over the radiator / the strips, and over
  the laminate, on both faces — and the feed is the width that reads its
  target under the coat.
  *What carries it.* `export_to_csxcad` (so `simulate_ports`, the antenna gate,
  `openems_simulate*` and the stub-notch / bandpass rigs) on any board whose
  `F.Mask` / `B.Mask` stackup entries give a thickness and an `epsilon_r`;
  `simulate_ifa` / `tune_ifa` / `openems_synthesize_ifa` with
  `solder_mask={thickness_mm, epsilon_r[, over_laminate_mm]}`, whose emitted
  board then declares that mask; `synthesize_distributed_element` with
  `mask_thickness_mm` + `mask_epsilon_r` in its stackup (every single line:
  width, effective permittivity, lengths; `impedance_basis: "masked"`), whose
  emitted board declares it too; and the chip-antenna feed rule
  (`chip_feed_impedance`), which reads the feed track under the mask unless
  the board opens the mask over the whole feed. **A board that declares no
  mask is bare copper everywhere, exactly as before**; what declares one by
  default is the next entry (SR-3500). A result
  says which it was (`summary["solder_mask"]`, the gate verdict's
  `solder_mask`, `setup["feed_width_basis"]`, `impedance_basis`).
  *What the coat is.* Not meshed: an effective medium in cells the mesh
  already has (`openems/mask_coat.py`), because a line on each face of a
  15 um coat halves the timestep of a mesh with a 35 um foil cell and cuts it
  4.5x on the tuner's. Mask openings the board readers know (SR-3150: pad
  apertures, mask-exposed tracks, graphics and zone fills on the mask layer)
  are carved to air; the emitted IFA and distributed boards have none.
  *How close it is* (`kicad_mcp/scripts/openems_3305_*.py`, JLCPCB's 15.24 /
  30.48 um coat of dk 3.8; each masked / bare pair on one mesh). On a 50 ohm
  microstrip, Z0 moves -0.83 % with the coat meshed, -0.80 % homogenised into
  the 35 um cell an exported board has, -0.54 % in the IFA tuner's own coarse
  cell, against -1.21 % in closed form (0.8 mm laminate); on 0.2 mm, -2.50 /
  -2.35 / -2.06 % against -3.62 %. So a rig with a foil cell sees 57-66 % of
  the closed-form mask shift (69 % with the coat meshed; the tuner's own mesh
  45-57 %, and a tune is finished on the gate's mesh): the strips are
  zero-thickness or one-cell copper with no coated side
  wall, on a mesh a quarter of the laminate wide at the edge, where the 2-D
  solve resolves both. Through the board export the stub-notch fixture's bare
  stub notches 1.98 % lower under the mask (closed form 3.47 %), and the stub
  solved under the mask notches 1.8 % ABOVE the bare pair — the solve corrects
  for the closed-form shift and the rig shows 57 % of it. That residual is
  what a masked design reads high on these rigs; it is not a gate window.
  A masked bandpass field-solved on such a rig sits inside it (63 %, #108;
  the bandpass entry below).
  On an IFA (`openems_3305_ifa_mask.py`: FR4 4.4, 0.8 mm, an 18 mm arm, not
  tuned) the coat lowers the resonance 1.50 % on the tuner's own mesh (2.9449
  -> 2.9008 GHz), 1.74 % on the gate's mesh (2.9547 -> 2.9032 GHz), and the
  gate on the two emitted boards reads its |S11| dip 1.60 % lower on the one
  that declares the mask (2.9477 -> 2.9005 GHz) — about 47 MHz, most of the
  gate's default +/-2 % band. The 50 ohm feed goes 1.491 -> 1.459 mm.
  *What it costs.* No mesh cell smaller than the rig had: the gate-mesh IFA
  is 2 096 034 cells with or without the coat (348 s / 343 s), the gated
  boards 2 247 376 cells (440 s / 456 s); the tuner's own mesh gains one z
  line per face (319 600 -> 338 400 cells) and a PEC-copper board export one
  per face. The engine's timestep follows what is in a cell as well as its
  size: -6.4 % on the stub-notch board (3-D copper), +1.5 % on the gated IFA
  board (sheets).
  *Not done.* (1) A bandpass's coupled sections were still solved on bare
  copper and only re-read under the mask — done since SR-3497 (the bandpass
  entry below). (2) The
  chip-antenna surrogate rig (`2270-v1`) and its frozen feed rule carry no
  mask: its records were fitted on the rig as drawn (#102 entry below). (3) The patch
  control has no mask; `simulate_microstrip` and the coupled-pair / crosstalk rigs draw it
  since #102. (4)
  The coat on a trace's side walls, the coat over via pads, loss in the mask,
  and the laminate-filled clearance gaps the exporter carves in a pour. (5)
  **A masked board needs air between it and the absorber.** The stub-notch
  gate's box (0.5 mm under the board, 2 mm over it, `PML_8` eight cells deep)
  tips on a z-mesh change: the BARE fixture with only the coat's two z lines
  forced ends at 0 dB of its peak energy with S21 up to +6.5 dB, and with the
  coat on both faces the tail rises 55.8 dB (either face alone ran). With 6 mm
  of air each side the same three boards decay to -40 dB. The fixture declares
  no mask, so its gate did not move — but on that 6 mm box the bare fixture's
  notch reads 2.3302 GHz (-6.8 % of f0) against 2.4907 GHz on the gate's box,
  so the gate's 0.6 % agreement is a property of its box as much as of the
  stub. Neither is settled here.
- **`antenna_cross_check` sees a wrong antenna, not a slightly wrong one (#86).** EMerge
  against the gate's sweep: on ten sound boards the resonance is within 1.9 %, |S11| within
  2.3 dB rms, and the impedance at f0 up to 31 ohm apart, with EMerge's resistance the lower on
  nine. A feed stub and undrawn pads, both healthy runs, read `agree: false`. MUR in place of
  PML at the gate's own air is NOT seen. A level or a band edge past its limit with the
  reflections alike is `null`, as is a difference a solder mask can make. EMerge's model
  has no mask and lossless copper. The limit on the reflection (0.25 rms) was set on the
  same boards that show it. Both solvers draw from one exporter, so copper it leaves out
  is missing from both, and neither knows the real laminate.
  `design/antenna_cross_check_86_2026-12-25.md`.
- **The line rigs draw a declared mask since #102; the chip-antenna rig does not.**
  `simulate_microstrip` and the coupled-pair / crosstalk rig carry the coat a stackup
  declares over the signal layer, and the closed form beside them follows it
  (`analytic.basis: "masked"`). They show 62-65 % of the 2-D solve's shift on a single line
  (-2.3 % against -3.5 % of Z0 for 0.37 mm on 0.2 mm FR4): sheet copper has no coated side
  wall. On a tight pair (0.37 / 0.2 / 0.2 mm) k rises 7.9 % and the FEXT peak falls 1.7 dB. The
  crosstalk models are still bare copper, and a masked point says so. The chip-antenna
  surrogate stays bare, because its record was fitted bare: a solve on a board that
  declares a mask warns, and only its deltas are to be read. A re-fit is over 2 hours of
  solving. `design/openems_102_line_rigs_mask_2026-12-25.md`.
- **Which mask an antenna or a distributed element gets by default (SR-3500).**
  The 12-11 decision, one rule on every surface that builds its own board
  (`core/authoring/mask_default.py::choose_mask`): the caller's mask wins
  (`solder_mask={thickness_mm, epsilon_r[, over_laminate_mm]}`, or
  `mask_thickness_mm` + `mask_epsilon_r` in a distributed element's stackup),
  and so does the caller's "no mask" (`solder_mask=False`; `stackup.solder_mask:
  false`); else a `fab_profile` gives the coat that fab PUBLISHES in the
  stackup catalogue (JLCPCB 15.24 / 30.48 um, dk 3.8; OSH Park 15.2 um, dk
  4.5 — the datasheet's 1 MHz figure); else the copper is bare and the result
  carries a `BARE COPPER` warning. `solder_mask_basis` records which
  (`fab_catalog` / `caller` / `caller_bare` / `undeclared`, with the catalogue
  entry and its source page). Surfaces: `simulate_ifa` / `tune_ifa` /
  `openems_synthesize_ifa` (a new `fab_profile` argument),
  `synthesize_distributed_element` (the request's existing `fab_profile`, which
  until now set only the track floors), `emit_chip_antenna_board` and
  `emit_coupled_pair_pcb` / `openems_emit_coupled_pair` (new `solder_mask` /
  `fab_profile` arguments). The surfaces that read a board somebody else wrote
  do not choose — the board's stackup is the declaration: the antenna gate
  (both stages) and the chip-antenna check warn when it declares no mask,
  naming the KiCad-default case of a mask layer with a thickness and no
  `epsilon_r`. *Not assumed:* a profile with no catalogue stackup
  (`generic_2layer`, `jlcpcb_multilayer`, `jlcpcb_hdi_6layer`,
  `pcbway_hdi_multilayer`) stays bare with the warning — no generic LPI figure
  is invented. *What moved:* a distributed element requested with a named
  fab's profile and no mask is now solved under that fab's coat (a 50 ohm
  line on 0.8 mm FR4: 1.4908 -> 1.4594 mm, eps_eff 3.2804 -> 3.3618); no
  openEMS-backed fixture passed a `fab_profile`, so no stored solver baseline
  or gate reading moved. *Blind spots:* (1) a board emitted with
  `solder_mask=False` declares no mask, so the gate's warning cannot tell it
  from one nobody thought about; (2) `openems_simulate*` / `openems_rf_net_sparams`
  on a board with no declared mask say so only in `solder_mask.reason`, not in
  `warnings`; (3) a bandpass under a profile had masked feeds and bare-solved
  coupled sections — its sections are solved under the coat since SR-3497 (next
  entry); (4) a board that declares a mask by
  default now meets the stub-notch box caveat of the SR-3305 entry (item 5) —
  not re-measured here; (5) the stripline coupon takes no mask: a buried strip has none.
- **The edge-coupled bandpass is bare copper too, and only one fixture's
  response is field-solved (SR-3119, SR-3157).** `synthesize_distributed_element` solves each coupled
  section's width and gap for its Z0e / Z0o on the coupled-microstrip model
  (within 1 % of the 2-D finite-difference oracle on the 2-layer and catalog
  4-layer outer layers; it used to invert the IPC-2141A coupling exponential
  and missed by up to 24 %). A section whose gap or width is under the fab
  floor, or outside the model's range, refuses the whole filter (`ok: False`,
  no `geometry`): on the catalog 4-layer prepregs (0.08-0.21 mm) only a 5 %
  filter on the two 0.2 mm ones is drawn, everything else wants a gap under
  0.127 mm. With no declared mask and no `fab_profile` that publishes a coat,
  every section is bare copper, as before.
- **A bandpass's coupled sections are solved under a declared solder mask, and
  no masked bandpass is gated; one is field-solved as a report (SR-3497, #108).** Where the stackup declares a
  mask, or the request's `fab_profile` publishes one (SR-3500), and it is inside
  the mask model's range, each section's width and gap are the ones that give
  Z0e / Z0o on the MASKED mode impedances (`line_models.solve_microstrip_pair(mask=)`:
  the same Newton, floors and refusals as bare, on the bare pair model times
  `microstrip_pair_mask_ratio`), its length is a quarter wave on the masked
  mode permittivities (`microstrip_pair_mask_eps_eff`) less the masked strip's
  open-end ΔL, and the `verification` cascade runs on those figures
  (`coupled_sections_basis: "masked"`, `coupled_line_model.basis`). *What
  moved,* on the SR-3157 fixture's request (2.4 GHz, 10 %, 1.53 mm of eps_r 4.5)
  under JLCPCB's coat (15.24 um over copper, 30.48 um over laminate, dk 3.8):
  end sections 2.237 / 0.444 / 16.9648 mm (width / gap / copper length) ->
  2.208 / 0.473 / 16.7391, inner sections 2.738 / 1.668 / 16.5684 -> 2.708 /
  1.702 / 16.4356; the bare-solved copper read under that coat was Z0o
  -1.86 % and Z0e -0.47 % off its targets on the end sections, and its
  quasi-static cascade centre -1.35 % (now -0.40 %; bare copper on bare
  copper is -0.45 %). On the thin catalog prepregs the coat costs more: the
  JLC04161H-7628 outer layer's 10 % inner section goes 0.358 / 0.271 /
  17.5687 -> 0.335 / 0.296 / 16.9265. Re-read in the finite-difference oracle UNDER the coat, every
  section the 2-layer and catalog 4-layer boards draw is within 0.9 % of its
  targets (the SR-3119 rule's 3 %, unchanged). A masked gap is WIDER than the
  bare one, so a section can clear a clearance floor it used to miss, and a
  masked strip is narrower, so one can now miss the width floor (the 1080
  prepreg's inner section at 5 %: 0.134 mm bare, below 0.127 mm masked); no
  whole filter of that 2-layer / 4-layer matrix changed between drawn and
  refused. *Not done / blind spots:* (1) no masked bandpass is FDTD-gated —
  the committed fixture declares no mask and no `fab_profile`, so its board,
  its record and its gate are byte-identical. One was field-solved as a
  report (#108, `kicad_mcp/scripts/openems_108_masked_bandpass_ab.py`, the
  SR-3157 rig: MUR, λ/50, the coat one 0.035 mm effective-medium cell per
  face, 6 mm of air under the board and 15.3 mm over it). Centre error: the
  bare board -2.54 %, the bare-solved copper under the coat ("A") -3.05 %,
  the copper solved under the coat ("B") -2.15 %; 3 dB fractional bandwidth
  0.1186 / 0.1192 / 0.1184. Every run decayed (no rising tail) and reads
  within 0.03 point of a first run on a 3.06 mm-below box. A -> B moves +0.90
  point, as the dispersive model predicts (+0.90); bare -> A moves -0.51
  against the model's -0.80 — 63 %, inside the 57-66 % a one-foil-cell rig
  sees (SR-3305 entry). So B reads 0.39 point above the bare board where the
  model expects +0.10: accepted as that rig's foil-cell limit, not a gate
  window. |S11| reads up to +0.06 dB below 1.25 GHz on the bare board too: a
  property of the rig, not of the mask; (2) the dispersion law of the
  `verification` block (SR-3393) is fitted to a line with no mask and is applied
  to the masked static permittivities as it is to a thick strip's
  (`dispersion.not_modelled` names the mask); (3) the masked mode
  permittivities come from the coat's boundary-element solve alone, the bare
  ones from Hammerstad-Jensen times a boundary-element ratio — on the same
  bare section the two differ by 0.2-0.6 %, which is inside both models'
  stated accuracy but is a seam a masked length sits across; (4) a mask
  outside the mask model's range solves nothing: the sections stay bare and
  are re-read where the model can (`z0e_masked_ohm` / `z0o_masked_ohm`, else
  `mask_status`); (5) a masked section solve costs about 0.9 s against 0.12 s
  bare (a 3rd-order filter: 2 s against 0.3 s).
- **The bandpass's `verification` is dispersive, its copper is not (SR-3393).**
  Every coupled-section length is a quarter wave at the pair model's STATIC
  eps_eff, which is the f → 0 value. The `verification` cascade takes each
  mode's eps_eff to frequency with Kirschning-Jansen's 1984 coupled-microstrip
  fit (`coupled_line_dispersion`), so it reports where that model puts the
  emitted filter: on the 2.4 GHz / 10 % / 1.53 mm fixture the centre reads
  -1.17 % (quasi-static: -0.45 %, kept as `verification.quasi_static`). That
  is a report, not a correction: no length changed, and the field-solved
  reading is lower still (SR-3317). The fit is used only inside its authors'
  range (0.1 <= w/h <= 10, 0.1 <= s/h <= 10, eps_r <= 18, f·h <= 25 GHz·mm at
  the top of the sweep, 1.6 f0); outside it nothing is extrapolated and the
  block is the quasi-static one, flagged (`eps_eff_basis: "quasi_static"`,
  `dispersion.status: "outside_model_range"`, a warning). The dispersion of
  Z0e / Z0o is not applied, the fit is for a zero-thickness strip, and the
  transformer and stub kinds are still verified quasi-statically.
- **The bandpass's open ends are compensated; its field-solved centre still
  reads 2.8 % low (SR-3157).** Each coupled section is drawn shorter than its quarter wave by the
  Hammerstad open-end ΔL of its strip (`open_end_correction_mm`; `length_mm`
  is the copper, `electrical_length_mm` the quarter wave), as the stub kinds
  are: 0.57-0.59 mm on 17 mm at 2.4 GHz on 1.53 mm of eps_r 4.5, and up to
  9 % of the section at 5.8 GHz on eps_r 9.8. One fixture is solved in openEMS
  (`tests/test_openems_edge_coupled_bandpass.py`, nightly `-m openems`:
  3rd-order 0.5 dB Chebyshev, 2.4 GHz, 10 %, lossless, 349 k cells): without
  the correction its centre read 2.2569 GHz (-5.96 %), with it 2.3325 GHz
  (-2.81 %), a shift of 3.35 % against the 3.4 % that ΔL / length predicts;
  3 dB bandwidth 11.7 % (design 11.5 %), in-band return loss 8.3 dB. The test
  holds the centre to 4 %, which is that reading plus 1.2 points, NOT a model
  accuracy: a 0.5 mm mesh reads 0.5 % higher than the test's 0.71 mm one, two
  points extrapolate to 1.4-2.2 % of rig bias, and the rest (dispersion, the
  width step, an open end beside a continuing strip) is not separated (SR-3317).
  Those figures are the 2026-12-07 rig's. Since SR-3414 (every metal edge on a
  mesh line) and SR-3317 (five cells across each 0.444 mm gap, 426 300 cells)
  the gate reads centre -2.52 %, bandwidth 0.1176, return loss 9.20 dB,
  insertion loss 0.25 dB, and -5.68 % without the correction. Five cells
  across the gap instead of three moved the return loss 0.2 dB and the centre
  not at all, and the rig still has three cells through the laminate (about
  one point of centre, SR-3317's study). The windows are 4 % / 0.105-0.13
  / 8 dB / 1 dB: the return-loss floor went from 6 to 8 dB on 2026-12-11
  (SR-3317), 1.20-1.24 dB under the rig's recorded 9.20 / 9.24 dB, and the
  centre stayed at 4 % because the planned 3 % would have 0.48 of a point on
  this rig; on SR-3392's full recipe (five across the gap,
  0.111 mm cells beside every side edge, sixteen laminate cells; solved once
  on the current mesher, not the gate's rig) the reading is -1.28 % / 0.1093
  / 8.88 dB / 0.31 dB, 0.88 dB over an 8 dB floor and 0.004 over the
  bandwidth floor. SR-3392's 9.96 dB for that recipe was read before SR-3414 and
  is not reproduced.
  The rig draws PEC copper as a 35 um slab one cell thick, so nothing here is
  the sheet-copper question of SR-3160 (which re-emitted this fixture with feeds
  0.04 mm longer and sections 1 um shorter: -2.52 % / 0.1176 / 9.24 dB /
  0.25 dB on the same rig). Other orders, bandwidths, frequencies
  and stackups are not field-solved. Until SR-3157 the bandpass board itself
  was wrong: the staircase was placed from the wrong edge, so on the fixture
  five of the eight strips, the output feed and port 2 were outside
  `Edge.Cuts` and off the ground pour (y down to -8.7 mm on a 25 mm board).
  Any bandpass board emitted before that fix should be regenerated.
- **An emitted distributed element's copper is flat-ended, as it was sized
  (SR-3315).** KiCad plots a track as a stroke with a round aperture: a half
  disc of radius w/2 past each endpoint. `emit_microstrip_board` used to write
  every strip as a plain `segment`, so each open end, each port end and the
  wide side of each width step carried copper neither the synthesis nor the
  openEMS rig had (the exporter draws a track as a flat rectangle): 27 mm² on
  the 2.4 GHz bandpass fixture, 7 % of its copper, reaching 1.42 mm past the
  design. It now pulls such an end's segment back by w/2 and squares it with a
  same-net `gr_poly`; `kicad-cli`'s `F.Cu` gerber is the union of the plan's
  rectangles to 10 um on all four kinds
  (`tests/test_distributed_flat_ends_3315.py`). **Boards emitted before this
  should be regenerated.** What it costs: (1) a strip's `segment` is w/2
  shorter than its copper per squared end, so `analyze_impedance` /
  `analyze_length_match` read the net short (the bandpass fixture's strips:
  136.1 mm of track for 154.5 mm of strip; widths and Z0 are unchanged) — the
  plan's `traces` carry the copper lengths; (2) a strip no longer than its
  pull-back keeps no segment and is a polygon alone (a 20 ohm feed at
  5.8 GHz); (3) the openEMS exporter draws the polygons as netless metal and
  says so in every rig's warnings. The bandpass fixture re-solved on its
  committed rig reads what it read (2.3324 GHz against 2.3325 GHz, bandwidth
  0.1172 both) and the stub notch moved 0.008 % (depth 54.2 dB against
  55.1 dB). The round caps themselves have NOT been cleanly field-solved: the
  one attempt (caps drawn as polygons on the old board) read 2.146 GHz, 8 %
  under the flat-ended board, but its merged mesh lines also moved every
  strip's rasterized edges (widths -0.35 to +0.16 mm against the flat rig's),
  so that figure mixes the two.
- **An emitted distributed element passes KiCad's DRC: its outline is 0.5 mm
  outside the ground pour (SR-3330), and no two pieces of a bandpass are
  closer than a solved gap (SR-3343).** Every board `emit_microstrip_board` wrote failed
  `kicad-cli pcb drc`: `Edge.Cuts` was flush on the B.Cu pour
  (`copper_edge_clearance`, "0.5 mm; actual 0.0 mm"); the zone carried no fill
  settings, so KiCad 10 took the stored fill for a legacy stroked one and grew
  it 0.125 mm; and every strip of the bandpass was on one net, `SIG`, so its
  four coupling gaps were four unconnected items a router would close. Now
  the outline is drawn `EDGE_CLEARANCE_MM` = 0.5 mm (KiCad's default edge
  rule) outside the pour, the zone has the settings KiCad writes, and each
  piece of the bandpass is its own net (`SIG_IN`, `RES1` …, `SIG_OUT`; the
  other kinds keep `SIG`). The outline starts at the origin and the whole plan
  is shifted by the clearance, so the pour starts at (0.5, 0.5), every strip
  and port is 0.5 mm further in x and y than on a board emitted before, and
  nothing is at a negative coordinate (a page plot clips what is).
  `board_l_mm` / `board_w_mm` in the emitter's return are the outline's, 1 mm
  more than the plan's `geometry.board_l_mm` / `board_w_mm`, which stay the
  pour's; `plan_offset_mm` takes a plan point to the board. **Boards emitted
  before this should be regenerated, and port coordinates taken from the new
  return.** Under the generic fab profile's project, as stored and after a
  refill, every kind reads zero errors and zero unconnected items
  (`tests/test_distributed_drc_3330.py`). What is left: (1) the
  `isolated_copper` WARNING on every board — there is no pad or via, so
  nothing ties the pour to anything; (2) a refill rounds the pour's four
  corners by 0.125 mm and moves its sides 0.5 um, so the stored fill is not
  byte-for-byte KiCad's; (3) with separate nets KiCad measures what one net
  hid: the feed, wider than the first section's strip, has its corner
  0.1452 mm from the first resonator on the bandpass fixture (floor 0.15 mm:
  two `clearance` errors), other requests read down to 0.05 mm, and at 20 %
  bandwidth the pieces TOUCHED — a shorted filter that the synthesis returned
  `ok` for and that KiCad's DRC does not flag (SR-3375). **Fixed in SR-3343:**
  each width step of the staircase (feed to first strip, a resonator's two
  halves, last strip to feed) is set back from the junction of its two
  sections by the gap beside it, so the wider strip's corner is a gap away
  from the piece that ends or begins there; centrelines, widths, gaps and
  coupled lengths are as solved, and what is removed is a `|dw|/2` x `gap`
  sliver at each step (0.975 mm2 of 390 mm2 on the fixture). The plan's own
  rectangles are measured before it is returned
  (`geometry.min_piece_spacing_mm`, equal to the tightest section gap), and a
  plan under the floor or under that gap is the `below_clearance_floor`
  refusal with `piece_spacing_mm` — that measurement, not DRC, is what stops
  a shorted bandpass. Five requests (the fixture, 5 %, 20 %, 1 GHz order 2,
  5.8 GHz order 5) read zero DRC errors, stored and refilled. **A bandpass
  board emitted before SR-3343 should be regenerated.** The fixture re-solved
  on its committed rig: centre -2.82 % (was -2.83 %), bandwidth 0.1174
  (0.1174), in-band return loss 8.32 dB (8.25), minimum insertion loss
  0.39 dB (0.40), energy tail +0.10 dB; at a finer mesh (`lambda_frac` 60,
  diagnostic) it reads -2.81 % / 7.41 dB beside the old board's -2.80 % /
  7.77 dB. Only that fixture is field-solved; on a request with a larger
  width step or a tighter gap the sliver is a larger share of the section and
  is unmeasured. Moving the strips SIDEWAYS instead (edges flush on the
  neighbour's side, a piece's strips off one centreline) also cleared DRC and
  was rejected on the field solve: -3.15 % / 6.81 dB on the rig and -3.67 % /
  2.89 dB / 1.48 dB insertion loss at `lambda_frac` 60 — why an offset of
  0.25-0.30 mm costs that much was not looked into. The SR-3317 centre error is
  unchanged by any of this. A board with no
  `.kicad_pro` beside it is graded on KiCad's built-in 0.2 mm clearance, which
  the bandpass fixture now clears (0.444 mm). **The rigs:** relative to the
  pour, the exporter draws the same metal as before on both FDTD fixtures; the
  substrate, and the simulation box with it, is 0.5 mm larger on each side.
  Both gates re-solved on their committed rigs (2026-12-08, one solve each):
  the bandpass reads centre -2.83 % (was -2.82 %), bandwidth 0.1174 (0.1172),
  in-band return loss 8.25 dB (8.28), minimum insertion loss 0.40 dB (0.41),
  energy tail +0.05 dB; the stub notch reads 2.5255 GHz (+1.02 %, the same
  bin) and 46.65 dB (48.30 dB with the outline flush), max S21 -0.007 dB,
  energy tail +2.0 dB — under the 18 dB line, over the engine's +1 dB
  `rising` flag, which on this board is sampling noise (SR-3352). Pulling the
  pour IN by 0.5 mm instead was tried first and dropped: under the MUR rig
  the stub notch then had, that run went non-passive.
- **The two distributed-element FDTD gates grade the RUN before the reading,
  and the stub-notch rig is PML_8 (SR-3352).** The stub-notch gate's only rig
  check was `max S <= +0.5 dB`. Under its old rig (MUR, 30 000 steps) the
  fixture was one box from diverging: with the ground pour 0.5 mm in, or the
  outline 0.5 mm out, the energy climbed 30 and 41 dB back to the excitation
  peak, and the second of those runs PASSED the gate (+0.219 dB). With the
  laminate's loss in, a diverging MUR run does not come near 0 dB at all
  (-0.07 and -0.66 dB at +27 and +30 dB of energy). Both gates now ask
  `tests/_fdtd_gate_health.py::run_health_misses` first — the product's
  `health_verdict`, which fails an energy tail of 18 dB or more whatever the
  spectrum shows, plus a refusal of the verdicts that measured nothing. The
  stub-notch rig is `boundary="PML_8"`, and the gate also solves the fixture
  with its pour pulled in 0.5 mm and its outline pushed out 0.5 and 1.0 mm:
  all four read the same notch, max S +0.03 dB or less. What moved and what
  is left: (1) the reading under PML_8 was 2.5255 GHz (+1.02 %) and 48.3 dB
  (46.65 dB on the board SR-3330 emits now, which is what is stored); under
  MUR it was 2.5156 GHz (+0.62 %) and 54.2 dB — one bin of the 9.9 MHz grid;
  (2) **"any `rising` verdict fails" is NOT the rule, because it cannot be.**
  A resonant board under PML_8 does not ring down inside these windows: the
  energy sits at -25..-30 dB through 200 000 steps and wobbles 2-3 dB, with
  or without laminate loss, and the engine samples it on a wall-clock
  cadence. The same solve, spectrum identical to the last digit, read +1.61
  then -1.99 dB, and -1.06 then +2.99 dB; 7 of 23 healthy solves were flagged
  `rising` (over +1 dB). The healthy tails span -3.3..+3.0 dB and the four
  diverging ones +27.2..+40.8 dB, so the 18 dB line has room on both sides —
  on this board, from one solve per configuration; (3) PML_8's eight cells
  reach about 11 mm into a 5 mm air margin, so the board's rim is inside the
  absorber, as on the return-path boards (SR-727); a 15 mm margin read the same
  notch and was not kept (it needs a `run_two_port` argument); (4) the readings
  above are LOSSLESS although the fixture declares FR4 at Df 0.02 —
  `run_two_port` passed no loss on. Since SR-3367 it passes `loss_tangent` /
  `dielectric_model` / `df_f0_hz` through and the stub-notch rig solves
  `"stackup"` pinned at f0 = 2.5 GHz. On the SR-3160 board with the SR-3414
  mesher (2026-12-12) that is the same bin as lossless on all four boxes,
  2.4859 GHz (-0.56 %), 29.37-29.46 dB deep against 42.65-43.00 dB lossless,
  max S -0.33 dB (constant-κ; pinned at the 5 GHz sweep centre instead, the
  notch sees Df 0.04 — on the SR-3330 board that read 25.3 dB against 31.0-31.2
  dB pinned at f0). The return-path gate, whose boards also
  declare Df 0.02, still solves lossless; (5) the bandpass gate keeps MUR:
  its three solves here (pour in, outline out, the flush fixture) all
  ended `ringing` within 0.17 dB, at -9..-10 dB of energy, but nothing was
  done to make that rig robust to a moved box; (6) since #257 every solver
  gate does the same, and the rule is product code
  (`silkrein.em.openems.run_health.run_misses`; the test helper calls it):
  passivity of whatever S-parameters the result keeps (`s_db`, `s11_db` /
  `s21_db`, the coupled-line four-port, a sweep maximum, `s11_lin`), a NaN
  sample read as divergence, and the engine trace. The product gates apply it
  too: `antenna_gate` and the chip-antenna solve stage refused only
  `healthy is False` before (a matched antenna on a run whose energy rose
  30 dB passed); the dipole, patch and `simulate_ifa` controls lead
  `control.checks` with `run_health`; `simulate_microstrip`'s `within_5pct`
  needs a run with no `agreement.run_health` reasons; `run_calibration_point`
  carries `engine_health`. `tests/test_openems_gate_health_257.py` lists every
  `openems`-marked test and fails on one that reaches no health check
  (8 exempt: setup-only, a log-mechanism run, the SR-3160 probe rig with its
  own decay check). The three cavity gates (`run_cavity_point`) are graded as
  resonators: no passivity ceiling, since a truncated ringing cavity
  overshoots 0 dB. `ended_at_peak` is refused there too since #284, which
  recorded their tails: the plane pair and its crop gain energy under MUR and
  solve in a closed PEC box; the two fence gates stay on MUR, where the via
  fence is sound at its 180k steps and diverges from about 270k
  (`design/openems_cavity_gate_tails_284.md`). `health_verdict` (what
  `rf_net_sparams` reports as `health.trusted`) still reads `undersampled` /
  `coverage_unknown` as flags, not refusals.
- **In an openEMS rig, two primitives that share an edge can disagree about it
  in the last bit, and one of them then loses a row of PEC edges (SR-3335).** A
  track's corner is `y0 + w / 2` in floating point; a polygon's vertex is the
  file's decimal. Measured on the bandpass drawn as tracks plus end
  rectangles: the middle resonator lost its top row over the tracks' length
  and the solved centre moved 1.5 % (2.2975 GHz against 2.3325 GHz). Since
  SR-3335 the exporter keeps one coordinate per edge: every track, pad, pour
  outline and fill, keepout, copper graphic (footprint ones included), carve
  and via tangent line passes through `_CsxBuilder.share`, which draws a
  coordinate within 1e-7 mm of one already drawn ON it. The first primitive
  drawn keeps its value (stage order: tracks, pads, pours, keepouts, graphics,
  vias), so a polygon can move by up to 1e-7 mm and no further. Ties were on
  most routed boards, not only the antenna ones (two track segments meeting at
  a bend compute their common corner twice): 106 of the 132 committed boards
  that export at all now export differently, `solar_charger` with 453 + 761
  fewer forced lines; the three solved `phase_7c_openems` fixtures export bit
  for bit as before. Where a duplicate line sat in a cluster the mesher merges,
  the cluster's mean moves with it (about 1 um on `tag_pcb_antenna` at the
  gate's cell: 11 459 PEC edges before, 11 467 after); no antenna gate has
  been re-solved on the new rigs. Not
  covered: the ports and probes `run_ports` adds after the export, the
  synthesizers that draw their own rigs (`ifa_sim`, `chip_antenna`,
  `run_microstrip`, `run_coupled`), and z. A mesh line could still leave an
  edge for an ordinary reason — the mesher merged lines closer than a
  twentieth of the cell to their mean; that is the next entry (SR-3414).
- **The general mesher keeps a line on every metal edge; where it cannot, the
  result says which edges (SR-3414).** openEMS makes a mesh edge PEC when it
  lies inside the copper, so a strip is solved as wide as the outermost mesh
  lines inside it. `build_general_mesh` forces a line on each metal edge and
  two thirds-rule helpers beside it, then merges lines that sit too close —
  and until SR-3414 it merged an edge line like a helper, to the cluster's
  mean. On the edge-coupled bandpass fixture the gate's own rig had 16 of 47
  edges off their line by up to 0.056 mm: the 0.444 mm gaps were solved
  0.4995 mm wide and an end section's strips 1.988 / 2.196 mm instead of
  2.237. A finer `resolution_mm` did not help (finer helpers land beside
  other edges: 0.60-0.65 mm gaps at 0.35-0.5 mm cells, in-band return loss
  4 dB, SR-3392). Across the 132 committed boards that export, meshed at the
  `simulate_ports` defaults (10 GHz, lambda/50), 105 had at least one edge off
  its line (worst 0.011 mm, a third of the 0.035 mm tolerance); under a
  0.1 mm `min_gap_mm` at 4 GHz, 126 (worst 0.094 mm). The rule now, per
  in-plane axis and per merge pass (sliver tolerance `resolution / 20`, then
  the floor `min_gap_mm` when one is set): a helper within the threshold of a
  metal edge or a keep line gives way; two metal edges (or an edge and a keep
  line) closer than the threshold are both kept down to the pass's minimum
  cell — `min_gap_mm` itself under a floor, so the floor's guarantee and the
  timestep are unchanged, and half the sliver tolerance (`resolution / 40`)
  without one, which can cost up to a factor 2 in `dt`; closer than that is a
  conflict (an edge inside the minimum cell of a keep line is absorbed by it;
  a run of close edges is thinned onto its own edges, both ends kept; a run
  narrower than the minimum cell collapses to its mean). Under a floor a
  collapsed run goes further: the whole chain of lines it sits in (every line
  the merge was given, gaps at or under the floor) takes the lines of the
  merge as it was before SR-3414, and the summary's `floor_legacy_fallback`
  counts those chains and the edges in them. A run on its mean has a line on
  none of its edges, so nothing is given up there, and it was costing copper:
  on an emitted 915 MHz IFA (0.6 mm cell, 0.2 mm floor) the short via's
  0.6 mm landing square lost the lines on all four of its edges to the
  barrel's tangents 0.125 mm inside them, every mesh edge left in the square
  lay under the via's pad disc, and openEMS dropped the square (`antenna_gate`
  refused the board on it). Every edge left
  without a line is counted and listed with its distance and reason in the
  mesh summary's `edges_off_line`, and `simulate_ports` / `plan_region_mesh`
  add a warning. Same census after: the `phase_7c_openems` fixtures and
  the IFA gate fixtures have no edge off its line at the defaults; 92 / 103
  boards (the dense routed ones: pads, arcs, tracks at the clearance) still
  have edges off a line, all reported, the worst 0.014 mm at the defaults and
  up to the floor (0.1 mm) under one. The mesh changes on 105 / 126 of the 132
  boards; cells x0.83-1.03 (median 0.97) and CFL `dt` x0.62-1.38 at the
  defaults, cells x0.77-1.01 (median 0.95) and `dt` x0.99-1.03 under the
  floor. **Under a floor most of a dense board is the old merge**: 100 of the
  132 boards have at least one chain handed back, holding 212 895 of the
  235 212 metal edges (median 88 % of a board's edges, 99.9 % on
  `solar_charger`, 2 of 49 on `openems_2624/lora_matched`), because the chain
  is unbounded and one collapsed run anywhere in it is enough; edges off
  their line under the floor go 232 601 -> 224 380 (212 467 `legacy_fallback`,
  11 913 `edge_conflict`), where edges-first alone left 185 674 and fewer
  lines (cells median x0.71). Without a floor nothing falls back and the
  numbers are edges-first's own. Solved on the new
  mesher, rigs and windows untouched (2026-12-08): the bandpass gate reads
  -2.52 % / 0.1174 / 8.99 dB / 0.25 dB (was -2.82 / 0.1174 / 8.32 / 0.39),
  the stub notch 2.5354 GHz +1.42 % / 43.0 dB (was 2.5255 GHz +1.02 % /
  46.65 dB; one 9.9 MHz bin), both inside their windows. What this does not
  do: (1) it does not resolve a gap — the bandpass rig had three cells
  across 0.444 mm, and SR-3392 read 9.96 dB with five (SR-3317 gave the rig five
  by two kept lines per gap: 9.20 dB, see the bandpass entry above); (2) no other solver gate
  has been re-solved (every rig that goes through `build_general_mesh` with a
  helper beside an edge now meshes differently: the antenna gates, the
  corridor plans, the return-path and via fixtures under a floor); (3) the
  self-drawn rigs (`run_microstrip`, `run_coupled`, `chip_antenna`, the IFA
  tuner's own mesh) do not use this merge and are unchanged; (4) z is not
  merged and not checked; (5) a keep line the CALLER places a hair off an
  edge still wins — the edge is reported, not moved to (`mesh_keep` values
  rounded to 4 decimals did that to four edges in SR-3392's runs); (6) an edge
  ON a line is necessary, not sufficient: a polygon whose vertex differs from
  the line in the last bit is SR-3335's case, and a diagonal or arc edge has no
  axis-aligned line to sit on at all; (7) `edges_off_line.edges` lists the
  worst 200, the counts are complete; (8) `edge_priority=False` reproduces
  the old merge for an A/B and is not for solving.
- **The transformer and stub kinds refuse a line the board cannot carry
  (SR-3158).** `quarter_wave_transformer`, `open_stub_notch` and
  `single_stub_match` used to draw whatever width the solve returned with at
  most a warning (a 100 ohm line on 0.0994 mm of eps_r 4.1 is 0.024 mm). Every
  line of theirs, the feeds included, is now checked like
  `impedance_solve: "width"`: `ok: False`, `error` `below_width_floor` |
  `outside_model_range` | `unreachable`, `refused_lines`, no `geometry`. The
  floor is the request's `min_track_width_mm`, else its `fab_profile`'s, else
  the generic profile's 0.15 mm — so a request that names neither is held to
  0.15 mm, and a 0.09-0.127 mm line a real fab would make is refused until the
  request says which fab. `unreachable` is judged on the width solve's
  0.02-10 mm bracket, not on physics: a line wider than 10 mm is refused even
  where the model would cover it. Only the WIDTH is floored; the lengths, the
  stub-to-line spacing and the board extent are not checked against anything.
- **`microstrip_eps_eff` carries the copper thickness; one cross-section of
  that is field-solved, and a sheet-copper rig must be compared at t = 0
  (SR-3160).** The function was the thin-conductor Hammerstad form with
  `thickness_mm` inert; it is Hammerstad-Jensen's thick-strip form now
  (`line_models.microstrip_eps_eff_hj`, what `analyze_impedance` has reported
  since SR-3164), so every stub, transformer section, feed and through line of
  `synthesize_distributed_element` is sized with the stackup's `copper_mm`.
  Against the 2-D finite-difference oracle with 35 um copper the old form read
  0.8 % high on a 1.53 mm core and 3.5-13.5 % high on 0.1-0.2 mm prepregs; the
  new one is within 0.8 %. **Emitted copper moved**: a quarter-wave element is
  0.4-0.7 % longer on a 1.53 mm core, 1.9-2.9 % on 0.21 mm and 3.0-4.5 % on
  0.1 mm (narrower lines move more), so a board synthesized before this change
  resonates that much HIGH of its design frequency on a thin laminate.
  The evidence beyond the 2-D oracle is ONE full-wave cross-section
  (`design/openems_3160_thick_copper_eps_eff_2026-12-10.md`: 0.175 mm on
  0.0994 mm of eps_r 4.1, 35 um PEC drawn as a 3-D box, mesh refined from 2 to
  10 cells in the copper): FDTD reads 2.950 at the finest rung and 2.943
  extrapolated, against 2.926 for this form, 2.939 for the oracle and 3.104
  for the thin form; the same line drawn as a sheet on the same mesh reads
  3.119. Limits: PEC, rectangular copper (no etch taper, no roughness), BARE
  (a mask is still not solved for these elements, SR-3150), and the open-end ΔL
  is Hammerstad's formula evaluated at this eps_eff, not re-fitted.
  **With no thickness the function is a strip drawn as a sheet** — within
  1.4 % of the old thin form for w/h >= 0.2 — and that is what a rig that
  draws sheet copper has to be compared with: `simulate_microstrip`'s
  `analytic.eps_eff` / `within_5pct` and the coupon known answers
  (`examples/phase_7c_openems/expected*.json`) are evaluated at t = 0 on
  purpose, and read 4 % above the figure `analyze_impedance` gives the same
  coupon's real copper. Three board-export gates (S21 phase and delay of the
  coupon through `openems_simulate` / `openems_simulate_net` /
  `rf_net_sparams`) compare a one-cell 35 um slab with that t = 0 known
  answer (eps_eff 3.29, 242.012 ps, -87.12 deg at 1 GHz; the 35 um form is
  3.1596, 237.169 ps, -85.381 deg). They are zero-thickness comparisons by
  decision (SR-3491), stated in their docstrings and in `expected.json`'s
  `thickness_convention`: their mesh (0.29 mm cells on a 0.33 mm trace)
  cannot tell the two forms apart, both pass their windows (8 deg, 10 %),
  and a pass is not evidence for either form. The patch-antenna sizing in
  `openems/farfield.py` keeps its own inline thin form (w >> h).
- **A shorted stub is refused where its via would matter; the via itself is
  still neither drawn nor modelled (SR-3159, INTERIM).** `single_stub_match`
  with `stub: "short"` solves its lengths for an ideal short at the stub's
  end and emits no via, and `return_loss_db_at_f0` is recomputed with the same
  ideal short, so it reads > 100 dB whatever the board. Until a via model
  exists the request is gated on a first-order estimate: `L = 0.2·h·(ln(4h/d)
  + 1)` nH for a 0.3 mm drill through the stackup's `height_mm` (no pad or
  antipad capacitance, NOT field-solved, and a formula of uncertain accuracy
  for a via this long against its drill). Where `atan(ωL/Z0)` at
  `frequency_hz` is over `SHORT_STUB_MAX_VIA_DEG` (5°) the result is
  `ok: False`, `error: "shorted_stub_via_unmodelled"`, no `geometry`, with
  `shorting_via` (the estimate) and `recommendation` (the same request with
  `stub: "open"`, whether it can be built, and its best root); under it the
  stub is drawn as before with `shorting_via` and a warning. Load 20 − j30 Ω
  on a 50 Ω line: 1.53 mm of εr 4.5 reads 20.3° at 2.4 GHz (estimated match
  9.7 dB) and 41.8° at 5.8 GHz (6.1 dB) — refused; 0.2 mm of εr 4.4 reads
  1.4° (29.8 dB) and 3.3° (22.5 dB) — drawn. So "thick" depends on the
  frequency: for a 50 Ω line the limit is near 0.5 mm at 2.4 GHz, 0.27 mm at
  5.8 GHz and 1.05 mm at 915 MHz; the 1.53 mm board turns thick near
  0.57 GHz and 0.2 mm of prepreg near 8.8 GHz. **What this leaves:** a shorted stub that
  IS drawn is still uncorrected (22.5 dB estimated on 0.2 mm at 5.8 GHz, not
  the reported 105), the board still has no via in it (the caller places
  one), the limit is on the via's electrical length and not on the match (a
  stub far from λ/4 loses more per degree), the drill is fixed at 0.3 mm
  whatever the fab profile, and the 5° is a chosen number. The guard is
  marked in the module to be replaced by a via model, not tuned.
- **Delay under a declared mask is a field-solve figure; the bare delay is
  not (SR-3147).** Where the stackup declares a mask, an outer-layer net carries
  `eps_eff_masked`, `delay_masked_ps_per_mm` and `delay_masked_ps` beside the
  bare `eps_eff` / `delay_ps`, with `delay_basis: "masked"`; `skew_ps` in
  `analyze_impedance`, every skew and verdict of `analyze_length_match`
  (`skew_bare_ps` rides beside it) and the IBIS link's board line are taken on
  the masked delay. The masked effective permittivity is `C masked / C air` of
  the boundary-element solve that gives the masked impedance its ratio: within
  0.3 % of the 2-D finite-difference oracle on every catalog outer layer
  (0.09-0.5 mm, 10-40 um, dk 3.3-4.2; delay within 0.15 %). **The two figures
  now carry the same copper.** Until SR-3164 the bare `eps_eff` was the
  thin-conductor Hammerstad form, 1-8 % above the oracle's bare line on a thin
  laminate, so `eps_eff_masked / eps_eff` understated the mask and a thin
  low-dk coat could read below bare (down to 0.993x on the catalog). The bare
  figure is now Hammerstad-Jensen's thick-strip form (within 0.9 % of the
  oracle), and the masked figure reads 1.02x or more above it on every catalog
  outer layer, 10-40 um, dk 3.3-4.2. Applying the impedance ratio to the bare
  form (`eps_eff / ratio^2`, what SR-3147 first proposed) would have carried the
  old error into the masked figure (up to +8 %); it was measured and not used.
  With no mask declared SR-3147 moved nothing (the bare figure itself moved at
  SR-3164). A mask outside `MASK_LIMITS` and a width outside
  the microstrip model's range stay on the bare delay (`delay_basis:
  "bare_copper"`); a grounded-coplanar trace has its own masked delay since
  SR-3304 (above). Not moved, on purpose: the openEMS comparisons
  (`run_microstrip`'s analytic eps_eff — that FDTD rig has no mask), the
  patch control's length, and a bandpass's coupled sections (SR-3119; solved
  under the mask since SR-3497, below). The IFA
  feed and the single lines of `distributed_elements` are solved under a
  declared mask since SR-3305 (above).
- **Both modes of an edge-coupled pair are held to the oracle; a mode's
  effective permittivity is looser than its impedance at dk 10 (SR-3156).**
  `line_models.ACCURACY_PCT` for a pair (2.5 % surface, 1.5 % inner) covers
  Z_even as well as Z_odd: swept against the 2-D finite-difference oracle over
  `LIMITS` on every distinct catalog cross-section and on corner boards (534
  points), the worst is 1.33 % even / 2.33 % odd on a surface pair and 0.97 % /
  1.34 % on an inner one. The modes' effective permittivities
  (`microstrip_pair_modes`, which set a coupled section's length) are within
  0.84 % (even) / 1.64 % (odd) on the catalog outer layers but reach 3 % on an
  eps_r 10.2 laminate (`PAIR_EPS_EFF_ACCURACY_PCT`: even 2.95 % on a trace as
  thick as the laminate, odd 3.16 % at s/h = 0.05). The inner-layer inverse
  (`line_models.solve_stripline_pair`) exists and reads back in the oracle,
  but nothing synthesizes an inner-layer coupled filter with it yet.
- **Which dielectric an inner trace is embedded in comes from the stackup's
  `type`.** Copper is etched on a core and the prepreg flows round it, so the
  side walls sit in the prepreg when one side is recorded `prepreg` and the
  other `core`. Before, it was always the dielectric toward the top of the
  board: right for In1 of a 4-layer board, wrong for In2 (and In2 / In4 of a
  6-layer one). In the 2-D solver the two embeddings differ by 0.15-0.68 %
  (pairs up to 0.90 %); the model's charge weighting made more of it, so those
  layers read up to 1.5 % low and moved by up to +2.0 % at SR-3120 (worst case
  JLC04161H-1080 In2 at 0.09 mm). Since SR-3149 a two-dielectric cavity is
  weighted by where the air solve's field ENERGY is (the top face's charge
  plus the energy flux through the plane of the trace's top beside it), not by
  which face a charge sits on: the model's embedding effect is the solver's to
  0.05 percentage points, its eps_eff within 0.1 % and its Z0 within 0.6 % on
  every catalog inner layer (the rest is the solver's own mesh at 0.09 mm).
  Still first order in the contrast; `LIMITS` keeps it to 1.2. When the type
  is not recorded, or both sides are the same type (OSH Park's 6-layer In2 /
  In3 sit between two cores in its table), the old rule stands. A spec
  `stackup` entry defaults to `dielectric_type: "core"`, so an explicit list
  that does not name its prepreg keeps the old rule too.
- **Cost.** A mask ratio is one more dense solve: about 3 ms single-ended and
  8-15 ms for a pair on one thread, cached; a masked width solve is 9-10 of
  them. Every dense solve of `line_models` runs on one BLAS thread through
  `threadpoolctl`, a declared dependency since SR-3148: on a 24-core box at load
  60-70 OpenBLAS's fan-out made an inner-layer width solve 3 s and a pair width
  solve 11-33 s; on one thread they are 0.05 s and 0.2-0.8 s. A figure through
  a system of more than about 100 unknowns (a trace of 1 mm and wider, or a
  width solve's 10 mm bracket end) used to depend on the BLAS thread count in
  its last digits (a few 1e-16 of it); on a given machine it is now the same
  whatever pool the caller runs with. Across machines no figure is
  bit-identical, and none ever was: a different BLAS build or CPU rounds
  differently in the same last digits (the macOS runner reads a pair ratio
  3e-16 and a stripline Z0 1.5e-15 from this box's), so a test may pin a
  figure to 1e-12, never by `repr`.
  A stripline figure in a two-dielectric cavity costs a field integral on top
  of its solve (SR-3149): about 3 ms instead of 0.6, a pair 18 ms instead of 4.

## Length matching: tied pads of one part are one end (#833)

- **`analyze_length_match` measures a USB-C pair from where each route leaves its tied
  pads, and the copper beyond that is not in the skew.** A6/B6 (or A7/B7) joined at the
  connector is one end when the joining copper, via barrels included, is at most 4 mm
  (about 28 ps on an FR-4 inner layer; `core/analysis/pad_ties.py` has the figures behind
  the number). The leg lists the pads in `merged_pads` with the longest run from the join to
  one of them, and the report states the limit in `pad_tie_rule`. So two legs that read
  equal can still differ by up to that run, one way up of the plug: read `farthest_pad_mm`
  on both when the skew budget is tighter than that.
- **A tie that goes through a 1.6 mm board and back is about 6 mm and is not merged**: the
  net is `not_checked`, and the reason gives the length. So is a tie with anything else on
  it (another part's pad, a stub, a test point), one that forms a loop, and one whose pads
  are on two footprints. A part the net runs through keeps its copper in the length.

## Differential targets on a held stackup: width and gap (SR-2555)

With `board.impedance_solve: "width"`, the default since #831, a declared differential
`impedance_targets` entry (`{"netclass" | "pair", "zdiff", "gap_mm"?,
"width_mm"?, "solve"?, "layer"?}`) is solved on the stackup as published
(`authoring/diff_pair_held.py`). A pair has two unknowns; the rule, which every
record repeats as `rule`:

- **Width solve (default).** The gap is held at the entry's `gap_mm`, else at
  the fab's minimum clearance rounded up to a 0.025 mm grid (0.15 mm on the
  JLCPCB profiles, 0.175 mm on `oshpark_2layer`), and the width is solved. When
  that width is under the track floor and the gap was not the caller's, the gap
  is widened one grid step at a time, up to five dielectric heights, until the
  width fits (90 ohm on JLC04161H-1080 F.Cu: 0.112 mm at 0.15 mm becomes
  0.130 mm at 0.25 mm). A caller's gap is never moved.
- **Gap solve.** `width_mm` without `gap_mm` (or `solve: "gap"`) holds the
  width and solves the gap, no tighter than the clearance floor.
- **Refusals** are records with `feasible: false`, a `status`
  (`below_width_floor`, `below_gap_floor`, `outside_model_range`,
  `unreachable`, `invalid_target`, `no_geometry`), the `closest` pair on the
  floor and no `width_mm`. The class keeps its template geometry (it still
  carries the nets, the clearance and the via), nothing solved is written to it
  and no `zdiff` rule goes into the `.kicad_dru`.

What this does not cover:

- **Only declared targets under `impedance_solve: "width"`.** The class's
  built-in target (`DiffPair_USB` = 90 ohm when no entry names it) and every
  target under `impedance_solve: "height"` go through the older
  `diff_pair_impedance` path, which holds the class template's gap and writes
  the width it gets. That path is floor-bounded since SR-3161: when its width
  is under the fab's track floor or its gap under the clearance floor, the
  target goes through the same bounded rule, starting from the class gap
  (`diff_pair_held.bounded_class_target`, record `floor_bounded: true`), and a
  pair the fab cannot make is refused rather than written. A spec with no
  differential entry whose pair clears the floors stays byte-identical.
- **A widened gap is a loosely coupled pair.** At 0.45 mm on a 0.1 mm
  dielectric the two traces barely couple: the figure is right, but the pair
  takes the room of two single-ended lines. The record says `gap_source:
  "widened"` and the build warns; give `gap_mm` to refuse instead.
- **Cost.** At most one pair width solve per target (about 2 s on a loaded
  box, SR-3148) and at most 24 evaluations of the pair model; `width_solves` and
  `evaluations` are on the record. `recommend_stackup` pays that per candidate
  with a distinct layer geometry.
- **The target's layer is recorded only off F.Cu** (SR-3162): a target on any
  other layer adds a `(layer "<name>")` clause to its `z<ohm>_<net>` /
  `zdiff<ohm>_<class>` DRU rule, which the impedance table reads on an
  unrouted board and which scopes KiCad's width check to that layer (a
  segment of the net on another layer meets only the board's width floor). An
  F.Cu rule carries no clause, so a DRU written before SR-3162 is not read as
  a record: such a board still takes the routed layer, else assumes F.Cu.
- **`validate_against_fab` lists only DECLARED refused pairs.** Since SR-3161
  it warns once per declared differential `impedance_targets` entry the fab's
  floors refuse (`diff_pair_held.fab_pair_warnings`). The board spec has no net
  classes, so a class's built-in default target (`DiffPair_USB` = 90 ohm) is
  not seen there; the build's `diff_pair_impedance` record and warnings are the
  authority for it.
- Checked against the 2-D finite-difference oracle on every catalog stackup,
  every copper layer, 90 and 100 ohm: worst 1.05 % (98 solved, 22 refused, all
  `below_width_floor`). Not checked against a fab's own calculator or a
  measured board.

## `generate_impedance_coupons` — what the coupon is, and what it does not prove (SR-2631)

- **Standalone, or on a panel rail.** The coupon is its own `.kicad_pcb` (+
  `.kicad_pro`, + the board's `.kicad_dru`) on the board's `(stackup)`.
  `panelize_board`'s `coupons` key (SR-2640) draws the same coupon into one
  widened rail of a panel — a lane is 7.8 mm (single-ended) or 12.9 mm
  (differential) across against ~5 mm rails. On a top/bottom rail the lanes run
  along x; on a left/right rail (SR-2711) the whole coupon is rotated 90° (each
  probe footprint by its own `(at x y 90)`; pads stay footprint-local) and the
  line length is fitted along y between that rail's tooling holes and
  fiducials, so a side-rail line needs panel HEIGHT (rows) where a top/bottom
  one needs width.
- **The check is a quasi-static model, and partly circular.** Each lane is
  re-read from the written file with `analyze_impedance` (SR-3037: the
  `analysis.line_models` figures). When the width was
  SOLVED for the target it is solved with the same model, so
  `deviation_pct` ≈ 0 by construction; what the re-read proves is that the
  file carries that width, on that layer, over that stackup. The check has
  teeth for a class that DECLARES its width (a `Z<ohm>_<net>` class, or
  `width_mm` passed in): a 0.15 mm line declared 50 Ω on a 0.21 mm prepreg
  comes back ~67 Ω, `within_tolerance: false`. No full-wave solver is run;
  the models are within 1.5 % of a 2-D finite-difference solver over their
  stated range (2.5 % for a surface pair) and leave out etch shape. A lane on
  an outer layer is read UNDER the solder mask when the board's stackup
  declares one (SR-3120: `impedance_basis`, with `bare_ohm` beside it), and as
  bare copper when it does not. A class whose lane is outside that range is refused
  (`error: "outside_model_range"`) and no coupon is written.
- **An inner layer is an OFFSET stripline between its two neighbours** since
  SR-3037: `layer_geometry` carries both dielectric heights and both dielectric
  constants (0.21 mm prepreg over a 1.07 mm core) and the model solves the
  trace where it is. Before, it was read as a centred line in the summed
  cavity, +28 % on that example and +80 % on JLC04161H-3313.
- **Reference planes are the ADJACENT copper layers**, poured as GND, whether
  or not the source board has a pour there. Layers further away may also be
  poured (they sit behind the reference plane); a lane's own signal layer
  never is, so a microstrip is not turned into a coplanar line.
- **A differential class's target is the `.kicad_dru`'s, when there is one.**
  The `.kicad_pro` records only `diff_pair_width` / `diff_pair_gap`; the coupon
  takes the target from the class's `zdiff<ohm>_<class>` rule in the
  `.kicad_dru` (SR-2641, `diff_targets_from_dru`) and then `target_declared` is
  true. A class with no such rule (a project `build_project` did not write, or
  a refused target, which writes none) is labelled with the calculated
  impedance and `target_declared` is false (`DiffPair_USB`'s 0.20 / 0.15 mm is
  101.5 Ω on a 0.213 mm prepreg, not 90). Pass
  `classes=[{"z0_ohm": 90, "kind": "differential", …}]` to state it.
- **A class's layer: the DRU's record, else the routed layer, else F.Cu.** The
  coupon reads the layer an impedance rule's `(layer …)` clause records
  (SR-3162) first, and notes it when the nets are routed mostly elsewhere; then
  the dominant routed layer of the class's nets; then, on an unrouted board
  with no clause (an F.Cu target carries none), assumes F.Cu and says so.
- **No stackup, no coupon.** A board built without a `board` block has no
  `(stackup)`; the tool refuses rather than pick a substrate (SR-2554). The
  stackup accessor is `analysis.impedance.parse_stackup` until SR-2554 lands one.
- **DRC is the board's.** The coupon is graded under the board's own project
  rules, so a solved width below the board's `min_track_width` is a real
  `track_width` error (solar_charger: 50 Ω on its 0.1 mm prepreg is 0.141 mm
  against a 0.2 mm minimum). `lib_footprint_issues` is ignored in the coupon's
  project because the probe pads are drawn inline, as `project_writer` does.
- **Probe geometry is a default, not a standard's.** 1.5 mm plated pads with a
  0.9 mm drill at 2.54 mm pitch, S-G and G-S-S-G; ask the fab or the TDR
  probe's datasheet and pass `probe_pitch_mm`. The pads are through-hole on
  every layer, so an outer-layer line has a via-like stub at each launch.

## `copper_balance_report` — what the percentage is, and what it is not (SR-2594)

- **It is a union on a bitmap, clipped to Edge.Cuts.** Copper is tracks, arcs,
  vias, pads, zone fills and copper graphics; every shape sets the 0.02 mm
  pixels whose centre it covers (coarser above 40 M pixels, and the result
  says so). A rectangle on the pixel grid is counted exactly; a curved shape
  converges without bias. **Drill holes are not subtracted.**
- **KiCad's own `pcb export stats` copper area is NOT the same quantity.** It
  adds each item's area without a union: solar_charger F.Cu reads 1719.6 mm²
  there against a 1554.1 mm² union (zones 1375.5 + tracks 136.9 + pads 145.3 +
  vias 42.7 = 1700.4 before overlaps *within* a kind). It overstates density
  by ~8 points on a poured layer, so the report carries it only as an upper
  bound (`cross_check.kicad_stats`), and it covers the outer layers only.
- **The independent check is the gerber route** (`cross_check.gerber`):
  kicad-cli plots the measured board and the plot's primitives are rasterised
  on the same grid. Measured on solar_charger 2026-11-10: F.Cu +0.001,
  In1.Cu -0.001, In2.Cu -0.001, B.Cu -0.028 percentage points. The two routes
  share the rasteriser (covered by closed-form tests), not the geometry. It
  needs the `gerber` extra; without it the report says `checked: false`.
- **A gerber arc is rasterised as the stroke it is, not through gerbonara's
  arc polygon (SR-3307).** KiCad plots a filled circle of diameter d as an arc
  of radius d/4 under a round aperture of d/2. gerbonara 1.6.3's
  `Arc.to_arc_poly().approximate_arcs()` divides by the inner radius
  `r − width/2` when it is zero (`ZeroDivisionError` in
  `utils.approximate_arc`), loses area without an error when it is negative,
  and drops both round ends of every arc (π·w²/4 per arc). The reader now
  sets every pixel within `width/2` of the arc. When a layer still cannot be
  read, `cross_check.gerber` is `checked: false` with the layer, the file,
  the primitive and where it was raised, and the report adds a warning.
- **An item KiCad's gerber plot draws no copper for is left out, and listed
  in `not_plotted` (SR-3326).** The gerber is what is manufactured, so the
  report follows it. Measured on KiCad 10.0.0 with a 2 mm pen: a `segment`,
  `gr_line` or `fp_line` whose start is its end (equal in nm: 0.4 nm apart is
  equal, 1 nm is not), a track `arc` back on its start whose mid point is
  under 10 nm away, a `gr_rect` / `fp_rect` whose start is its end, and a
  `gr_poly` / `fp_poly` whose points are all on one line — KiCad selects the
  pen, swaps in a zero-size aperture and traces a ~1 nm outline, or plots
  nothing at all. Its DRC, its SVG plot and `pcb export stats` DO count
  each of them as a dot, so `kicad_stats` is above the report there. Equally
  degenerate and still plotted, so still counted: a `gr_arc` / `fp_arc` with
  start = mid = end, a circle of radius 0, a `gr_curve` of four equal
  points, a rectangle of zero height, and every pad primitive (KiCad
  polygonises those with the pad). Each left-out item is one record — kind,
  item, layers, position, width, net / reference / uuid where the file has
  them — and its kind is counted in `not_counted`. Only this report reads
  that way (`read_board_copper(as_plotted=True)`): the graphic-shorts check
  and the thieving planner still see the dot, as KiCad's DRC does. None of
  the 184 boards tracked in this repo has such an item (2026-12-10).
- **Three more items are read the way the gerber plot draws them (SR-3479,
  SR-3480, SR-3481; `tests/test_copper_reader_plot_3479_3480_3481.py` re-measures
  each against a live plot).** A copper graphic (or pad primitive) with no
  fill and a stroke width of 0 is drawn with a 0.1 mm pen — in the plot and
  in KiCad's DRC alike, whatever the plot or line-width settings say — so
  every mode of the reader draws it. An arc whose mid point is its start or
  its end is plotted as one arc: the half circle when start → end is parallel
  to an axis (a track bulges to −y, a graphic to +y, start left of end),
  otherwise a circle centred on the vertical through the repeated point; a
  copper polygon is simplified first, so a spike (out along a line and back)
  goes with its pen, and a point list that encloses nothing is left out as
  `copper_poly_zero_area`. Those two are `as_plotted` only: KiCad's DRC sees
  the spike, and reads such a track arc as neither the straight run nor the
  plotted half circle. The same arc as a pad primitive has the same centre, but
  always sweeps the negative way (y down, in the pad's own frame), short or
  long, and is the straight run where that sweep would be 240° or more (#124;
  measured on 10.0.0 and 10.0.4, each direction, radius and pad angle alike).
- **A `gr_arc` / `fp_arc` that is almost straight may have no known copper
  before KiCad 10.0.9 (#124).** KiCad and the gerber hold an arc's centre in
  32-bit nm, so none is more than 2³¹ nm (2.147 m) away. A flatter arc has its
  centre cut off there, x and y each on its own. 10.0.0 and 10.0.4 then plot an
  arc whose two ends do not fit one centre, so its end can be several mm off,
  or one that goes the long way round. That is the normal case for a slanted
  arc whose mid point is on its line, exactly or after rounding to 1 nm, and for
  a horizontal one exactly on its line. What a fab's CAM makes of it is unknown.
  The report guesses no area: the arc is left out, counted in `not_counted` as
  `copper_arc_centre_out_of_range`, and a warning says where each one is. It is
  counted as the straight run, with no warning, where the plot is that: a
  horizontal or vertical arc 1 nm or more off its line (measured to 5 µm), and a
  vertical one exactly on its line that runs down, but not one that runs up.
  10.0.9 plots the straight run for all of these. In a narrow band, where the
  centre is just in range and its offset from the start is not, 10.0.9 cuts the
  offset off too, and the arc is warned about there as well.
  `silkrein.core.flat_arc_plot` follows KiCad's steps to tell them apart; it
  agreed with the plot for all but 3 of 15 400 arcs, and those 3 (radius 2.3 to
  2.7 m) get no warning. A track `arc` this flat is plotted straight by every
  KiCad measured, and so is a pad primitive whose mid point is at most 1 nm off
  its line. **Not warned about:** a pad primitive further off its line whose
  centre is still out of range; 10.0.0 and 10.0.4 plot some of those as almost a
  whole circle 2 m or more in radius.
- **What the plot draws depends on the KiCad that plots it (#132).** The
  entries above are KiCad 10.0.0's plot. Measured on the PPA's 10.0.8 and 10.0.9
  (the hosted CI runners have 10.0.9) with the same one-item boards: **by
  10.0.8** a `segment`, track `arc`, `gr_line` or `fp_line` of no length is
  plotted as its pen's round dot, and a copper polygon is plotted as written —
  no simplification, so a spike is plotted, a polygon on one line is its pen's
  stroke, and `a → b → c → b` is the pen along its two runs; **10.0.9** also
  plots an arc whose mid point is one of its ends, or whose centre is out of
  range, as the straight run start → end, among a pad's primitives too (10.0.8
  still drew the half circle for a track and a graphic; its pad primitives were
  not measured, nor its almost straight arcs). A `gr_rect` / `fp_rect` whose start
  is its end and a polygon whose points all coincide still plot nothing. Every
  changed row now plots what KiCad's DRC reads (`as_plotted=False`), to within
  the raster. The reader keeps a table of this, `copper_geometry.PLOT_RULES`
  (one row per measured KiCad), and `copper_balance_report` reads the board with
  the row for the installed `kicad-cli version` — the newest row at or below it
  — and says which in `method.plot_rules` (`kicad`, `rules_measured_on`). So on
  10.0.8+ a zero-length track is copper in the report, as it is on the film.
  **Blind spots:** 10.0.1–10.0.7 were not measured (the PPA no longer serves
  their packages) and are read with the 10.0.0 row, so one of them that already
  plots the dot under-counts it; with no `kicad-cli` the 10.0.0 row is used;
  and the fab plots with whatever KiCad exported the gerbers, which need not be
  the one installed where the report runs. `read_board_copper` alone defaults
  to the 10.0.0 row (`plot_rules=` picks another). Both truth-table tests
  assert every row of the table on the reader whatever KiCad is installed, and
  the live-plot half against the installed KiCad's row.
- **An arc whose start equals its end is the whole circle on the diameter
  start–mid (SR-3325)** — what KiCad 10.0.0 plots for a `gr_arc`, an `fp_arc`
  and an arc track, fills for such an arc inside a polygon, and takes as a
  closed Edge.Cuts outline. The exception is a `gr_arc` among a custom pad's
  primitives, which KiCad polygonises with no sweep: the pen put down once,
  and so it is read here. KiCad's own `pcb export stats` counts the dot in
  every case, so `kicad_stats.within_bound` is false on a board whose copper
  is mostly such an arc; the gerber route is the one that agrees.
  Every board reader takes that rule from `silkrein.core.arc_geometry`
  (SR-3346): mask openings, the courtyard outline and its box, silk ink, the
  fab-drawing box and arc-track length. KiCad 10.0.0 was measured on each
  (F.Mask, F.SilkS and F.CrtYd plots; `courtyards_overlap` against the disc;
  an arc track's DRC length of 2πr); two stock footprints draw their F.Fab
  body this way (`Diode_Bridge_Round_D9.0mm`, `Choke_EPCOS_B82722A`).
  **eeschema is different**: a symbol or sheet arc with start = end plots as
  a dot at the start point, and `body_ink` reads it so. Not changed: an
  ORDINARY arc is still bounded by its three points alone in
  `placement_board._graphic_points` (courtyard box, Edge.Cuts box), which
  under-bounds one that bulges past them (SR-3355).
- **`kicad_stats` areas are of polygonised shapes (SR-3327).** KiCad 10.0.0
  measures a round shape as an inscribed polygon — a lone ⌀4 pad is
  12.566 mm² and it says 12.423, a 0.2 mm ring of radius 3 is 7.4 % short —
  so its sum is not an upper bound where little overlaps. The bound is its
  figure plus `polygonisation_allowance_mm2`: 0.02 mm (the chord error its
  figures imply; measured, not read from its source) × the layer's curved
  edge length. Measured shortfalls were 0.10–0.64 of that. A non-zone
  polygon's whole perimeter counts as curved, so the allowance is generous
  on copper drawn as graphic polygons; on solar_charger it is 18.7 mm² of
  1719.5 on F.Cu.
- **Not drawn exactly, and named in `not_counted`:** copper TEXT (not
  counted at all); pads and vias marked `remove_unused_layers` (drawn on every
  layer they span — KiCad drops the ones a layer does not connect to, which
  the gerber route would show as a positive delta on the inner layers);
  chamfered round-rect pads (drawn unchamfered); custom padstacks; zones
  inside a footprint; a `gr_curve` / `fp_curve` without its four points.
  A well-formed copper bezier IS drawn since SR-3426 — the pen along the cubic,
  flattened within the chord error, never a fill — and on `Edge.Cuts` it is
  now a run of the outline (before, it left a gap there).
- **A board with no `.kicad_pro` beside it is not refilled** — refilling under
  KiCad's built-in 0.2 mm clearance would measure copper the board never
  declared (SR-1202). The stored fill is measured and a zone without one is
  counted as no copper, both said in `warnings`.
- **The thresholds are placeholders.** 15 points between mirrored layers and
  10 % in a 5 mm cell are stated defaults, not IPC or any fab's rule. The
  report never fails a board on them.
- **Thieving is a separate tool** (`add_copper_thieving`, SR-2630 — below); the
  report itself never adds copper.

## `add_copper_thieving` — what it guarantees, and what it does not (SR-2630)

- **Kept out by construction, then checked on the fill:** the board edge
  (`edge_clearance_mm`), every rule area that bars `copperpour` on ANY layer
  (grown by `keepout_margin_mm`, applied to every layer — antenna keep-outs),
  every existing zone OUTLINE on the layer (a cell inside a pour is the pour's,
  so solar_charger, poured edge to edge, gets nothing at any target), and all
  copper of "sensitive" nets on ANY layer, grown by `rf_clearance_mm`. The
  default keep-away is 5 × the outer dielectric, clamped to 1-8 mm (3 mm with no
  stackup). The written fill is re-rasterised against those areas; any overlap
  refuses the write.
- **"Sensitive" is a name match, not an analysis.** A net is sensitive when its
  net class name matches `^Z\d|RF|ANT|IMPED|DIFF|USB|LVDS|HDMI|MIPI|PCIE|ETH`,
  its own name carries an `RF`/`ANT` token, or the caller names it
  (`avoid_nets`, `avoid_net_classes`); antenna footprints are those whose
  library id / value / reference says `antenna`. A controlled-impedance line in a
  class called `Fast` is NOT seen — name it. Reference-plane voids on another
  layer are not detected beyond the projection of the sensitive copper itself.
- **Floating zones raise one `isolated_copper` warning each** — that is what
  floating thieving is. They are listed in `drc.expected_new`, never dropped;
  every other new violation (any severity) refuses the write. Unconnected items
  are judged by count: a GND-tied zone that joins GND pads redraws the ratsnest.
- **GND-tied thieving only keeps what touches GND copper on that layer**
  (island removal); on a layer with no GND copper the leftover is isolated
  copper ON the net, which is refused. Fab preference is not encoded: floating is
  the classic plating-balance pattern; tying is what EMC reviews tend to ask for.
- **The output is the input text plus the zones**, their fill spliced in from a
  KiCad refill — the board is never re-saved by KiCad, so its file version and
  every other byte stay. No thieving to add means a byte copy.
- **Layer choice:** outer layers, except the heavier side of a flagged mirrored
  pair; inner layers only as the lighter side of a flagged pair and never a
  plane (`power` layer type, or ≥ 50 % of the board inside zone outlines). A
  re-run does not stack: an earlier thieving zone is a zone outline, and is
  excluded like any other.
- **The region is rectilinear on a 0.5 mm tile** (snapped inward, opened to drop
  slivers under three tiles, components under `min_area_mm2` dropped), so it
  under-fills a sparse cell's ragged edge by up to a tile.

## Which way an edge connector faces (#1045)

The placer reads a connector's mating side off its footprint: the side of the drawn body
furthest from the contacts (`pcb/mating_side.py`). It needs them more than 1 mm and 10 % of
the body off centre. What that leaves:

- **Side-entry parts with contacts along their whole length have no mating side**, some
  3.5 mm and 6.35 mm jacks (`Jack_3.5mm_CUI_SJ-3524-SMT_Horizontal`) and many screw terminals
  among them. They lie with the longer side along the edge, so such a jack still opens along it.
  Give the part a `pcb_at_mm` and `pcb_rotation_deg`, or a `fixed` entry in a `placement` block.
- **A connector in the default left column is turned only when its mating side is known**
  (#1234, #1300): a USB receptacle, a JST, a barrel jack, a listed terminal block. One with
  no such side, and an antenna, keeps the rotation of the spec. `pcb_rotation_deg` is never changed.
- **A `.constraints.json` entry with an `edge` and no `rotation_deg` turns terminal blocks only.**
  Another connector keeps its rotation there; put the `edge` in the spec, or give the angle.

## Several connectors on one edge (#1079)

`"edge": "left"` names the edge and not the place along it. Parts pinned to one edge stand
side by side in the order of the spec, about its middle, clear of parts placed by hand, mounting
holes and cutouts (`pcb/edge_seats.py`). What that leaves:

- **A part moves only when it is on another pinned part.** One that is only on a mounting hole or
  a cutout in the middle of its edge stays there, and `placement.footprint_keepouts` names it as
  `unresolved`. Use `pcb_at_mm`.
- **No part is turned on end or sent to another edge to make room.** On an edge
  without room a Python warning names the parts left over. The build is `ok: false` when one is
  on another part; one that is only in a board keep-out area makes `placement.legal` false.
- **A place along the edge cannot be given in the spec.** `edge_pos` is read only from the
  `.constraints.json` file. Else use `pcb_at_mm`.
- **Two parts put on each other with `pcb_at_mm` stay there** (SR-1968): `placement.legal` is false
  and a warning names them, but the build is still `ok`.
- **Whether two fixed parts collide is read from the courtyards as they are drawn**, round and
  slanted ones too (#1179). Three cases are still "legality not established", and then
  `placement.legal` is false: an outline that does not close, a generated (not a library) footprint
  at an angle that is no multiple of 90°, and two parts within a few hundredths of a millimetre of
  an arc (of a whole circle: up to 0.01 mm in it, where KiCad itself may say either). Parts on
  opposite sides of the board are not compared.

## Board outlines: arcs, rounded corners, cutouts, screw heads (#705)

- **`mounting_holes[].keepout_diameter_mm` is a circle on every copper layer and both sides.**
  It bars parts, tracks, vias and pours; it is a rule area of its own on the board, so moving
  the hole by hand in KiCad leaves it behind. There is no per-side form.
- **The router's edge wall follows the outline and its cutouts, for Freerouting only** (#491).
  The bands that tell it the board's copper-to-edge rule open beside a pad that sits in them,
  so copper there can still be under the rule. An outline that crosses itself gets no wall, and
  `edge_keepout.reason` says so; `unwalled_loops` counts the cutouts that got none. The repair afterwards moves a track end or via at
  most 1 mm. The other routers keep the edge rule themselves; `copper_edge_clearance` in the
  DRC delta says whether they did.
- **A panel cuts each copy as its bounding box** and says so in `warnings`; cutouts are copied.
- **Stitching vias still cover the bounding box of an `outline_polygon` of straight sides**, so
  one can land in a notch, as before. With an arc, a corner radius or a cutout they do not.
- **Silkscreen text is not kept off a cutout.** KiCad warns (`silk_edge_clearance`).
- **The area `analyze_thermal` uses** is the bounding box of an outline with arcs, and the quote
  does not subtract cutouts.
- **`import_board_outline` reads ASCII DXF only**, 2D, lines and arcs. Splines, ellipses and
  block inserts are refused, not approximated. No STEP import.

---

## Enclosure 3D verify (issue SR-90 session 5)

- **kicad-cli STEP export frame (10.0.0, default origin):** `x_step =
  x_board`, `y_step = -y_board`; the board substrate spans
  `z ∈ [0, Σ dielectric]`; component models seat at
  `±(t_cu + 0.05 mm)` beyond the substrate faces. The **0.05 mm is an
  unconditional exporter constant** — independent of solder-mask thickness
  and of `--no-extra-pad-thickness` (both probed). Pinned by
  `tests/test_enclosure_3d.py` integration tests; `enclosure_3d.py` owns
  the convention (`KICAD_STEP_SEAT_EXTRA_MM`).
- **`${KIPRJMOD}` in `(model …)` paths does NOT resolve under
  `kicad-cli pcb export step`** when the board is loaded standalone (no
  project context) — models silently drop out with a per-part stderr
  warning ("File not found: ${KIPRJMOD}/…"). Use absolute paths or run
  next to the `.kicad_pro`.
- **STEP point-scan bboxes are writer-dependent.** KiCad's own exporter
  writes trailing-dot reals (`125.`) the old `_CARTESIAN_RE` skipped
  entirely; OCC-authored solids (incl. SR-93's generated bodies) write
  geometry in a placement-lifted local frame the point-scan under-reads by
  the placement offset (0603: 0.65 → 0.55, anti-conservative). Fixed:
  regex accepts trailing-dot reals; `step_bbox_mm_exact()` prefers a
  kernel bbox (`[solids]` extra) with point-scan fallback, used by
  `part_heights`. A point-scan over an *assembled* board STEP mixes local
  frames with placement points — never bbox an assembly that way; import
  it with a kernel.

---

## Checks against other programs' readers: what CI runs, and what is run by hand (#330)

Some files this project writes are checked with another program's reader. CI runs
`openpyxl` and `junitparser` (the `dev` extra, so they are there wherever the default tests
are). The rest are opt-in tests: they skip unless the tool is there, so a change that only
the other program would reject can merge green. The owner decided on 2027-01-01 to record
their runs here and not to add them to CI. Whoever runs one by hand updates its row.

| check | test (`kicad_mcp/tests/`) | needs | last recorded run |
|---|---|---|---|
| LibreOffice converts the XLSX matrix to the same CSV | `test_requirements_trace_2674.py::test_libreoffice_converts_the_workbook_to_the_same_csv` | `soffice` on `PATH` | 2027-01-01, LibreOffice 24.2.7.2: passed (by hand) |
| The JUnit file is valid against Jenkins' `junit-10.xsd` | the same file, `test_junit_validates_against_jenkins_junit_10_xsd` | `JUNIT_XSD`, `xmlschema` | 2026-11-15, xmlschema 4.3.2 |
| Doorstop writes the committed tree | the same file, `test_real_doorstop_writes_the_committed_tree` | `DOORSTOP_PYTHON` | 2026-11-15, Doorstop 3.2 |
| Generated devicetree for STM32 and nRF52 compiles with `dtc`, or builds with `west` | `test_zephyr_skeleton_2597.py`, `test_zephyr_periph_2639.py`, `test_zephyr_periph_2675.py` | `KICAD_MCP_ZEPHYR_BASE`, `dtc`, `gcc`; `west` and an SDK for the builds | Zephyr 4.4.0-rc3; date not recorded |
| The same for RP2040 and ESP32 | `test_zephyr_rp2_esp32_465.py` | the same | 2026-12-23, Zephyr main at `25a34046` (4.5.99), `dtc` 1.7.0, SDK 1.0.1 |
| `ibischk` agrees with the IBIS reader | `test_ibischk_crosscheck_2636.py` | `IBISCHK_BIN` | ibischk 8.0.0; date not recorded. No hosted workflow uses `.github/actions/provision-ibischk` |
| Pin-function pages found in the real datasheets | `test_pin_function_pages_2666.py` | three ST PDFs, `KICAD_MCP_RP2040_DATASHEET` | not recorded; the PDFs may not be redistributed |

An import into DOORS, Polarion or Jama cannot be run here at all.

---

## Project structure

- **IPC acts on the board KiCad has open, not on a path.** A second copy of
  `solar_charger/` outside the repo (one KiCad's recent-files list opens, say)
  is a different board to every IPC tool and test. Open the repo's
  `solar_charger/` in the PCB Editor before running IPC tests, or their
  mutations land on the other copy.
