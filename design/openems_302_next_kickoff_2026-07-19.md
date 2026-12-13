# openEMS post-SR-302 follow-ups — session 3 kickoff (firming the coupon fits)

2026-07-19. Session 2 (`design/openems_302_impl_kickoff_2026-07-19.md`) shipped
the SR-302 implementation:

* **PR SR-375 (`feat/302-launch-eps-corrections`), OPEN.** Both closed forms the
  SR-288 solar S21 gate compared against were low; the two-length pad-launch
  de-embed measured each gap and both corrections now ship:
  * **Lane A → `pad_launch_delay_ps`** (`analysis/impedance.py`): `Z0·C_pad/2`
    scaled by the FDTD-measured **1.764×** launch excess (vertical port
    transition), referenced to the line's own ~40 Ω.
  * **Lane B → `microstrip_eps_eff(…, thickness_mm=)`**: a **t/h-gated**
    thick-core term (knee 0.20, cal 1.405), exactly zero below the knee so only
    thin-core microstrip shifts. FDTD εeff 3.411→3.933 at t/h 0.35.
  * Gate `test_solar_pad_ports_s21_phase_delay_matches_eps_eff`: `tau_expect`
    72.1→**80.1 ps** vs measured **86.1 ps** (+7.5 %), tolerance **25 %→10 %**,
    full solve GREEN.
* **Lane C moot** — its goal (close SR-95) was already met; **SR-95 closed at the
  SR-369 merge**.
* **Lane D deferred** — the `_ensure_port_mesh_lines` simplification is cosmetic
  and needs quiet-box solver reruns.

**SR-302 closes when PR SR-375 merges.** The lanes below are the residue.

## The honest weak point you're addressing (measured, don't re-derive)

Both SR-302 corrections are **single-coupon fits**. One 0.1 mm-core two-length
coupon (`kicad_mcp/scratchpad/lane_c_two_length_pads*`, results
`intercept 11.111 ps / ratio 1.764 / slope 6.6152 ps/mm`) anchored:

* the εeff ramp **shape above the knee** (a linear `(t/h − 0.20)/√(w/h)` form —
  the *only* datum above the knee is t/h = 0.35; the knee itself is bracketed by
  "0.23 % match at t/h = 0.18" below and this one point above),
* the launch **uniform 1.764×** (assumed independent of pad size / geometry),
* the **1/√(w/h)** εeff scaling (borrowed trend, not measured).

Everything below the knee and every 3-arg caller is byte-identical, so the blast
radius is confined to thin-core microstrip — but the forms *in that regime* rest
on one point each. That is the thing to firm up.

## State you can rely on

* One-call recipe: `rf_net_sparams(pcb, net, f_max_hz=…, anchor="pads",
  ref_layer=…)`; `health.trusted` is the go/no-go. **`f_max_hz` required**
  (solar net 5 GHz). Solar gate solve ≈ **18 min** end-to-end (measured 2026-07-19
  under box load 45–65 — the **τ phase-slope is load-independent**, only
  wall-clock isn't; the kickoff gotcha held).
* The two-length de-embed is a proven instrument: same launches, L1 ≠ L2,
  Δτ/ΔL cancels the launches → slope = propagation, intercept = combined launch.
  The coupon emitter (`lane_c_pad_coupon.py`) is parameterized by length; it
  already draws solar's real pad sizes on a 0.1 mm core.
* `openems_check_connectivity` / `preflight=True` is a ~40 s PEC gate — run it
  before any new board/net/mesh combo rather than burning a solve on a short.

## Ranked lanes

### Lane A — SR-302 close-out (trivial, do first)
Merge PR SR-375, close SR-302. If CI needs the `OpenEMSBackend` stub on the
preflight wiring test, that fix already landed (`2c32687c`).

### Lane B — coupon sweep to convert the fits from provisional to measured (highest value)
Extend `lane_c_pad_coupon.py` / `lane_c_two_length_pads.py` into a small matrix
and re-fit both corrections against the sweep rather than one point:

* **εeff ramp** — two-length pairs at w/h = 2, t/h ∈ {0.25, 0.30, 0.45}. Confirms
  the knee (~0.20) and whether the above-knee growth is linear or curves. Cheap:
  each t/h is a core-thickness change on the existing emitter.
* **w/h scaling** — pairs at t/h = 0.35, w/h ∈ {1, 3}. Tests the 1/√(w/h) term
  (does the correction really shrink for wider traces, and by that law?).
* **launch uniformity** — vary pad area at fixed core; is the excess a constant
  1.764× on `Z0·C/2`, or does it drift with pad C? If it drifts, the launch term
  needs a geometry argument, not a scalar.

Each pair is one two-length de-embed (2 solves ≈ 30–40 min at current load; far
less on a quiet box — **check `pgrep -af 'pytest|freerouting|openems'` + loadavg
first**, and never run FR concurrently). Acceptance: the shipped constants
(`_EPS_EFF_THICK_CORE_CAL`, `_PAD_LAUNCH_EXCESS`) re-derived from ≥3 points each,
the gate still green, and the residual margin explained. This is the "validation
sweep" the SR-302 kickoff wanted but the loaded box deferred.

### Lane C — MSL de-embed of the coplanar launch (closes the residual +7.5 %)
The remaining gate margin is solar's **coplanar** launch fringing that the
microstrip coupon omits. A coplanar-pad coupon (pads in a coplanar pour, same
two-length method) or a proper MSL/TRL de-embed would measure it and could drop
the gate toward a few percent. Research-grade; scope before building.

### Lane D — wire solver-sourced S-params into `check_rf_structure_layout` (feature, optional)
`rf_net_sparams` unblocked solver-sourced S-params for arbitrary routed boards.
`check_rf_structure_layout` (PR SR-275, `analysis/rf_rules.py`) currently grades
impedance-feed / plane-continuity structures *structure-relatively*. Optionally
let it grade against a solve (opt-in — a solve is minutes, the structure checks
are free). Not needed for SR-95 (already closed); a genuine enhancement. Decide
which checks gain from a solve first.

### Lane E — `_ensure_port_mesh_lines` simplification (cosmetic, gated)
`_ensure_port_mesh_lines` (`openems/run.py:357`) is near-redundant behind the
`mesh_keep` channel. Candidate removal **only with cavity + solar gates green
before AND after** — it touches port meshing on dense boards. Leave it if the
reruns don't fit; purely cosmetic.

## Gotchas that will bite (measured, carried forward)

* **Launch delay references the LINE Z0 (~40 Ω), not the 50 Ω port.** The 1.764×
  was fit against the closed form at line-Z0; feeding 50 Ω over-predicts and
  won't reproduce the coupon's 11.11 ps intercept. `pad_launch_delay_ps` takes
  Z0 as an argument for exactly this reason — pass `row["z0_ohm"]`.
* **The thin-core εeff term is opposite in sign to Hammerstad-Jensen.** A
  published thick-conductor microstrip model will fit the *wrong way*; this is an
  FDTD-empirical term. Don't "correct" it toward the textbook.
* **Don't time separately-run solves.** τ (phase-slope) is load-independent and
  stayed correct at load 60; wall-clock did not. Check loadavg before *timing*.
* **Box is shared; the main tree may hold a gate train.** Don't edit product
  files in `~/SilkRoute` while a `pytest -n8` scaffold train runs
  (it spawns interpreters off the live tree). Use a `git worktree` off
  origin/main.
* **Worktree venv trick** (openEMS/CSXCAD are pip-built, not rebuildable
  cheaply): `PYTHONPATH` does NOT beat the editable finder. `cp -r` the main
  `.venv` into the worktree, then `pip install -e . --no-deps` from the worktree
  to repoint the editable install (the setuptools-missing error is harmless; the
  `.pth` repoint sticks). Verify `import kicad_mcp` resolves to the worktree.
* `_CARVE_END_CAP_EXTENSION` (`openems/export.py`) is **test-only**; production
  must never set it False (it reconstructs the SR-288 iteration-3 short).

## Pointers
* SR-302 impl: PR SR-375; recipe + traps `design/openems_thin_trace_launch_2026-07-17.md`.
* Coupon scripts + recorded results: MAIN-tree `kicad_mcp/scratchpad/`
  (`lane_c_pad_coupon.py`, `lane_c_two_length_pads.py`,
  `lane_c_two_length_pads_results.json`, `study_302_two_length.py`).
* Prior kickoffs: `design/openems_302_impl_kickoff_2026-07-19.md`,
  `design/openems_288_followups_kickoff_2026-07-18.md`.
