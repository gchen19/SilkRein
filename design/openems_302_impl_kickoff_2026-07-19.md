# openEMS post-SR-288 follow-ups — session 2 kickoff (the SR-302 residue)

2026-07-19. The first follow-up session (`design/openems_288_followups_kickoff_2026-07-18.md`)
shipped lanes A–C of that plan and left one hardening item:

* **Lane A → PR SR-309 merged.** `rf_net_sparams(pcb, net, f_max_hz=…)` +
  MCP tool `openems_rf_net_sparams`: the one-call region→plan→solve→
  health-gate wrapper. The SR-288 solar hard gate now runs *through* it.
* **Lane B → PR SR-312 merged (`168eb1b6`), SR-301 closed.** Pre-solve PEC
  rasterized-connectivity gate (`openems.diagnose.check_rasterized_connectivity`
  + `preflight=` on the solve tools + `openems_check_connectivity`), stitch
  census + λg/10 pitch check, parameterized diag scripts, and the lane-D
  per-net netclass carve fallback.
* **Lane C → SR-302 research goal MET (comment 2026-07-18), issue still OPEN
  for the implementation.** The two-length pad-launch coupon **decomposed
  solar's +20% τ residual into two independently-measured causes** and, with
  both corrections applied, lands solar at **+4.4%** — inside the ±10% bar.

This doc is the implementation session for what that measurement found, plus
the two smaller residues. **Read the SR-302 comment thread and
`design/openems_thin_trace_launch_2026-07-17.md` first** — the numbers below
are its conclusions, not re-derivations.

## The SR-302 finding you're implementing (measured, don't re-litigate)

Two-length coupon (0.2 mm trace / 0.1 mm core / real solar pad sizes;
`kicad_mcp/scratchpad/lane_c_pad_coupon.py` + `lane_c_two_length_pads.py`),
both legs trusted + matched (S11 ≤ −33 dB):

| quantity | closed form (shipped) | FDTD (measured) | gap |
|---|---|---|---|
| propagation slope | 6.161 ps/mm (εeff 3.411) | 6.615 ps/mm (εeff 3.933) | **εeff +15 %** |
| combined pad launch | 6.30 ps (`Z₀·C_pad/2`) | 11.11 ps (Δτ/ΔL intercept) | **1.76×** |

Both closed forms the SR-288 gate compares against are **low**, and each is
now a measured number. The εeff gap is `t/h`-specific — the 0.2 mm-core
coupon matched the closed form to **0.23 %**, so it appears at thin cores
(here `t/h = 0.035/0.1 = 0.35`), which is exactly solar's regime. Applying
both corrections to the solar gate: `72.1 → 82.8 ps` expected, measured
`~86.5 ps` → **+4.4 %**. (The microstrip-style coupon's launch transferred
to solar's *coplanar* launch within that 4.4 %, so the coplanar fringing the
coupon omits is second-order — no coplanar coupon needed.)

## State you can rely on

* The whole recipe is one call: `rf_net_sparams(pcb, net, f_max_hz=…,
  anchor="pads"|"open_ends", preflight=True?)`. `health.trusted` is the
  measured go/no-go (engine not under-integrated, rising-tail < 18 dB,
  passivity ≤ +0.5 dB). **`f_max_hz` is required** — the MUR ceiling is
  board-class coupled (cavities 4 GHz, thin-trace microstrip 10 GHz, solar
  net 5 GHz).
* **Timesteps are not monotonically safe on MUR-marginal cropped boards** —
  the coupon class is validated at **60 k**, not the wrapper's 120 k default
  (measured 2026-07-18: 120 k let a slow instability own the spectrum while
  passivity still passed; the rising-tail tripwire now catches it, but pass
  the smaller window for these coupons).
* `openems_check_connectivity` / `preflight=True` is a ~40 s setup-only PEC
  gate on the exact solve mesh — run it before any new board/net/mesh combo
  rather than burning a solve to discover a short.
* Two-length de-embed is a proven instrument here: same launches, L1 ≠ L2,
  Δτ/ΔL cancels the launches (slope = propagation) and the intercept = the
  combined launch delay. The coupon emitter is parameterized by length.
* Diag toolkit `kicad_mcp/scripts/openems_diag/` is parameterized
  (`--pcb/--net/--f-max/--anchor/--region`); bare = the solar gate net.

## Ranked lanes

### Lane A — launch-term refinement + tighten the SR-288 gate (self-contained, highest value/effort)

The gate (`test_solar_pad_ports_s21_phase_delay_matches_eps_eff`) currently
passes at a loose **25 %** tolerance because both its closed-form terms are
low. Replace the launch term's `Z₀·C_pad/2` with the measured correction —
either an empirical `×1.76` on that form or (cleaner) add the vertical-port
transition physics the parallel-plate C omits — and tighten the gate toward
~5–10 %. **Blast radius is just the openEMS gate test + the launch helper**,
so this is the tractable half. Acceptance: solar gate green at ≤10 % tol
with the corrected expectation; the pad coupon's 11.11 ps intercept
reproduced by whatever form you ship (its own known-answer). Note the gate
also needs Lane B's εeff correction to reach ~5 % — ship them together or
land Lane A at a ~10 % tol first.

### Lane B — thin-core εeff correction in `analyze_impedance` (high value, broad blast radius)

`microstrip_eps_eff` (`analysis/impedance.py:86`) under-predicts εeff by
~15 % at `t/h ≈ 0.35`. A **`t/h`-gated** thickness correction (NOT a blanket
bump — the 0.2 mm-core coupon proves the formula is right at `t/h ≈ 0.18`)
fixes the trace-delay half of the residual and helps every impedance
consumer. **This touches all of `analyze_impedance`'s users**, so it needs
its own validation sweep: the existing impedance known-answers must still
pass, and the thin-core coupon's FDTD εeff 3.933 must reproduce within a few
percent. Consider whether to fit the correction to FDTD or to a published
thick-conductor microstrip model (Hammerstad-Jensen with the `t` term).
Higher risk than Lane A; do it behind the validation sweep.

### Lane C — close SR-95: RF checks consume solver-sourced S-params

`rf_net_sparams` unblocked the last SR-95 scope ("solver-sourced S-params for
arbitrary routed boards"). The remaining work is wiring
`check_rf_structure_layout` (PR SR-275, `analysis/rf_rules.py`) to optionally
grade its impedance-feed / plane-continuity structures against
solver-sourced S-params (opt-in — a solve is minutes, the structure-relative
checks are free). Then **SR-95 closes**. Scope this before building: decide
which checks gain from a solve vs stay structure-relative.

### Lane D — mesh-line hardening residue (small, gated on solver reruns)

`_ensure_port_mesh_lines` (`openems/run.py:357`) is now near-redundant behind
the `mesh_keep` protected channel introduced in SR-288. Candidate
simplification — **only with the solver gates (cavity + solar) green before
AND after**, since it touches port meshing on dense boards. If the reruns
don't fit the session, leave it; it's cosmetic.

## Gotchas that will bite (measured)

* Don't compare separately-run solver wall-clocks — a sibling gate train at
  load 25 was running during the lane-C solves; the **τ (phase-slope)
  numbers are load-independent and stayed correct**, but wall-clock was not.
  Check `pgrep -af 'pytest|freerouting|openems'` + loadavg before *timing*
  anything.
* The box is shared: a sibling session may hold the working tree on another
  branch. **`git branch --show-current` before committing**; for isolated
  doc/experiment work use a `git worktree` off `origin/main` (this kickoff
  was written that way) or the gitignored `kicad_mcp/scratchpad/`.
* A wrapper/preflight test that drives `simulate_net` past its
  `OpenEMSBackend.available()` gate must **stub the backend** or it silently
  short-circuits on binding-less CI (bit us on SR-312's post-retarget run).
* `_CARVE_END_CAP_EXTENSION` (`openems/export.py`) is a **test-only** knob —
  `False` reconstructs the SR-288 iteration-3 short for the preflight's
  positive control. Production must never set it.

## Pointers

* Recipe + traps: `design/openems_thin_trace_launch_2026-07-17.md`.
* Prior kickoff (lanes A–C, done): `design/openems_288_followups_kickoff_2026-07-18.md`.
* SR-302 measured finding: the issue comment dated 2026-07-18/19.
* Coupon scripts: `kicad_mcp/scratchpad/lane_c_pad_coupon.py`,
  `lane_c_two_length_pads.py`, `study_302_two_length.py` (the 50 Ω method
  control).
