# Issue SR-288 — real-board thin-trace launch fidelity: the through-line converges (verdict)

2026-07-16/17, branch `feat/288-thin-trace-launch`. The SR-91 research residue
(`test_solar_pad_ports_s21_phase_delay_matches_eps_eff`, xfail since PR SR-285)
is a **converged, passing hard gate**: the 10.4 mm / 0.2 mm-wide solar_charger
`MCU_LPUART_TX` net, cropped to an 11×7 mm region with two pad-anchored
launches, measures as a clean through-line whose S21 phase-slope delay meets
the launch-corrected closed-form prediction.

## End state (measured, iteration-4 full solve, 34 min wall)

| quantity | value | gate |
|---|---|---|
| S21 in-band | ≈ 0 dB flat (mid 0.03 dB, min −2.0 dB at 4–5 GHz) | passive ≤ +0.5 dB ✓ |
| S11 | ≤ −9.8 dB everywhere (−20 to −34 dB below 4 GHz) | passive ✓ |
| τ (phase slope 1.2–4 GHz) | **86.1 ps**, stable 84–89 ps across every sub-band | 72.1 ps ± 25 % → **+19.4 %** ✓ |
| engine health | `ringing`, healthy (final −16.7 dB, excitation covered) | not `under_integrated`/gaining ✓ |

τ_expected = εeff × routed length (64.25 ps) **+ Z₀·C_pad/2 per launch**
(U1.21 0.176 pF → 4.4 ps; R36.1 0.138 pF → 3.4 ps): a pad-anchored
measurement physically includes each pad's plate capacitance to the 0.1 mm
reference — the trace-only prediction omitted real, launch-included physics.
The remaining +19 % is the un-de-embedded vertical-port discontinuity — the
documented refinement, NOT blocking the gate.

## The five measured traps (this issue's layer — SR-91's four sit below)

Every one was found by a purpose-built cheap diagnostic, not by staring at
full solves; the toolkit is the real deliverable alongside the fixes.

1. **Transitive cluster-merge destroys forced refinement lattices.**
   `merge_close_lines` chains gaps ≤ tol; on dense copper the chains span
   ~0.9 mm and collapse to their mean — 1916/1826 forced lines per axis
   merged; the SR-91 iteration-4 diagonal lattice NEVER reached the solver
   grid (8 surviving lines where 48 were forced). Fix: the **keep channel**
   (`merge_close_lines(keep=)`, `build_general_mesh(keep_lines=)`) — port
   centres + corridor lattice survive verbatim, near lines absorb into
   them, no new slivers. Corollary: overlapping per-segment lattice bands
   union into an irregular comb that the keep-dedupe itself chain-merges
   (49/51 keep lines moved) → `_regrid_lines` consolidates to uniform
   pitch ∈ (step/2, step].
2. **CFL-collapsed dt → under-integrated runs with plausible S-params.**
   Tol-floor 0.01 mm gaps set dt = 2.1e-14 s; the 1.15 ns Gaussian
   excitation consumed 54k of 60k timesteps; the "492 ps delay" was source
   tail on a clean exit. Fix: `min_gap_mm` CFL floor (keep-aware second
   merge; corridor default 0.45·step ≈ the z-stack's finest cell) +
   `parse_engine_log` extracts the excitation length → verdict
   **`under_integrated`** (healthy=False; outranks `rising` — growth during
   an uncovered excitation is expected). 120k-timestep budget on the leg.
3. **Engine-log health is a three-valued signal, not a boolean.**
   `openems/health.py` captures the C++ engine log fd-level
   (`FDTD.Run(cleanup=True)` would rmtree the open log — do cleanup first)
   and parses the energy trace from **raw** values (the printed dB is
   peak-relative: a diverging run pins at 0.0 dB). Calibration: the
   validated crop cavity itself rises +13 dB post-excitation with
   1 %-accurate poles and S11 +1.1 dB — `rising` is a flag (healthy=None,
   S-param passivity decides), only `under_integrated` condemns. Also:
   the energy regex must accept `(- 0.00dB)` — sign, space, digits; the
   first version parsed ZERO samples from a 44-min run and the cavity
   control caught it.
4. **A region crop severs the GND system's return stitching.** The gate
   region keeps ONE GND via (the board's 100+ stitches all lie outside;
   margin 6 mm keeps 2) → the solid B.Cu coplanar pour reaches the In2
   reference only capacitively → series-capacitor S21 (−24 dB at 50 MHz)
   through a fully-connected net. Fix: **crop-edge stitch barrels**
   (`export_to_csxcad(stitch_crop_nets=["GND"], stitch_pitch_mm=2.5)`) —
   model-only via barrels along the perimeter where adjacent-layer
   same-net pours both contain the site and no foreign copper intersects
   the barrel z-span; the SR-269 "λ/10 stitch ring = electric wall"
   validation applied at the crop boundary. Controls: plane-pair GND is
   single-layer → zero sites → the crop-cavity closed form is untouchable.
5. **The trace was rasterization-shorted to the coplanar pour in every
   run.** PEC-dump graph analysis (parse the base64+zlib `.vtp`, union-find
   over 283k Yee edges): trace and GND were one component — 166 bridge
   edges clustered at the 45° bend wedges and both launch pads. Floating
   pour → the short read as series-C; grounded pour (trap 4's fix) → hard
   short (S11 = 0 dB flat; TD port-2 pulse 3.5 % of port-1 vs 70 %
   unstitched). Fixes: **carve end-caps** (KiCad's filler clears the
   rounded end cap — the rect carve stopped at the endpoint and
   under-carved every bend wedge) + **pad launch lattice**
   (`_corridor_refine_lines(pads=)` — the launch ring sat in ~res cells and
   rasterization bridged the 0.16 mm gap). PEC-verified un-shorted.

## The diagnostic toolkit (`kicad_mcp/scripts/openems_diag/`; ~100× cheaper than full solves)

* `setup_only_probe.py` / `pec_probe.py` — exact solver mesh + operator
  creation with `debug_pec=True`, no timestepping (~40 s).
* `pec_connectivity.py` — VTK PolyData parser (base64 + zlib appended,
  header/data as separate b64 chunks) → edge graph → net-to-GND
  connectivity verdict + bridge-edge localization.
* `td_probe.py` — 25k-timestep run, port voltage time series (~4 min):
  port-2 pulse amplitude/arrival separates "trace broken" from "launch
  blocked" without S-parameter post-processing.
* Gotcha for future readers: **"Unused primitive" warnings on abutting
  same-property polys are cell-attribution noise, not missing copper** —
  the iteration-2 run passed 70 % of the port-1 pulse while logging two
  such warnings on the signal net.

## Scope honesty / residue

* The +19 % τ margin is launch discontinuity (vertical lumped port), not
  line physics — an MSL-style de-embed / reference-plane shift would
  tighten it; deliberately not built (the gate meets its bar without it,
  and a de-embed needs its own known-answer standard).
* Stitch-site guards are point-sampled (same v1 bound as the carve); only
  4 of 23 barrels are B.Cu↔In2 (foreign-track vetoes) — sufficient here,
  but a dense-perimeter board could keep zero; the site count is in the
  export summary and worth asserting on before trusting a stitched run.
* Carve end-caps over-carve slightly at corners vs the true rounded cap
  (conservative direction: an over-carve can't short).
* The launch-C expectation term uses the drawn (rect-approximated) pad
  area and the thinnest stackup dielectric — right for these SMD launches,
  unexamined for THT or non-adjacent reference layers.
* f_max 5 GHz, MUR, one board, one net: this is one validated instance of
  the general-board recipe, not a proof of universality. The recipe:
  `plan_region_mesh(resolve_traces=True, corridor_net=…, draw_pads=True)`
  → hand `resolution_mm`/`mesh_lines`/`mesh_keep`/`min_gap_mm` to
  `simulate_net(anchor="pads", stitch_crop_nets=["GND"], nr_timesteps=…)`
  → check `engine_health` + passivity before believing anything.
