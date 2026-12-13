# Next-session kickoff — SR-91/SR-95 endgame: RF layout-rule checks + general-board meshing

Written 2026-07-14 after the distributed-element session (PR SR-274). The
sprint's tracker SR-83 stands at 15/17 with only SR-91 and SR-95 open; this doc is
the work queue for finishing both. Evidence trail: the four merged field
validations (`design/openems_ac_pdn_cavity_2026-07-13.md`,
`design/openems_return_path_2026-07-13.md`,
`design/openems_via_fence_2026-07-13.md`,
`design/openems_next_fext_calibration_2026-07-11.md`) + PR SR-274's verdict
numbers below.

## 0. Start-here state

- **SR-91 — all four LIMITATIONS-flagged field validations CLOSED and MERGED**
  (SR-248 ac_pdn cavity, SR-232 NEXT/FEXT, return-path, SR-268+SR-269 via-fence +
  mesh sliver guard). The only open scope box is **general routed-board CSX
  mesh + port strategy** — research-grade by the issue's own framing.
- **SR-95 — merged baseline:** lumped matching (SR-135), 2-port S-matrix + `.s2p`
  (SR-163), and (PR SR-274, CI green at time of writing) distributed-element
  synthesis: `authoring/distributed_elements.py` +
  `synthesize_distributed_element` MCP tool — λ/4 transformers (binomial
  taper), open-stub notch (Hammerstad ΔL), single-stub match, edge-coupled
  bandpass. **FDTD known-answer gate green: notch 2.476 GHz vs 2.5 GHz
  designed = 0.96 % err**, 24 dB deep (`tests/test_openems_stub_notch.py`,
  `-m openems`, 113 s).
- Remaining SR-95 scope: **(a)** structure-relative RF layout-rule *checks*,
  **(b)** solver-sourced S-params for arbitrary routed boards (gated on
  SR-91's general mesh), **(c)** optional coupled-gap calibration study.
- Key code: `authoring/distributed_elements.py` (synthesis + board emitter),
  `openems/{run,cavity,return_path,mesh}.py` (note `run.py` already has
  `find_open_ends` / `auto_ports` / `simulate_net` — the port-strategy work
  is *extension*, not greenfield), `analysis/impedance.py` (forward+inverse
  Z0 solvers, calibrated coupling k), `analysis/pdn.py`
  (`analyze_reference_plane_continuity` — reuse for lane A).
- Environment: `kicad_mcp/.venv/bin/python` (`python` NOT on PATH); openEMS
  live at `~/opt/openEMS/bin/openEMS` v0.0.36-206; solver lane
  `pytest -m openems`, quiet box only. **Check `git worktree list` + branch
  existence before starting** (the 07-14 double-dispatch lesson); worktree
  `~/SilkRoute` holds `feat/95-distributed-elements`.
- Gate train: **not implicated** — these lanes touch `openems/` +
  `analysis/` + `authoring/` RF modules + fixtures/docs only.

## 1. Solver config cheat-sheet (all measured, each cost a full run)

MUR stability is **config+board coupled, in both directions**. Pick f_max by
board class, never by habit:

| board class | f_max | why | failure signature if wrong |
|---|---|---|---|
| plane cavities (plane_pair, via_fence) | **4 GHz** | 5 GHz destabilizes MUR | energy →2e6, fake evenly-spaced 1/T "peak ladder" |
| thin-trace microstrip (return_path_*, stub_notch, coupled) | **10 GHz** | 4 GHz meshes λ/50 = 0.71 mm > the 0.33 mm trace → unstable | energy 1e-13→1e+5, S21 = +15 dB "passive gain" |

- **Always run a known-answer control leg** ("no peaks from a clean exit" is
  a rig symptom, not physics — via-fence verdict lesson 3).
- **Assert passivity** (all S-params ≤ 0 dB) in every new solver gate — it
  turns instability into an explicit rig failure
  (`test_stub_notch_fdtd_frequency` is the pattern).
- Via-dense boards: the SR-268 `merge_close_lines` sliver guard makes λ/50
  safe; `run_cavity_point(lambda_frac=)` remains the per-run escape hatch.
- Band-limit peak/notch searches away from the low-f capacitive tail and the
  near-f_max ABC artifact (stay ≲ 0.8·f_max).

## 2. Lane A (recommended first) — SR-95 RF layout-rule checks

The last bounded SR-95 item. The *rules* are now field-validated physics; this
lane turns them into structure-relative **checks** — grading copper that
exists, not generating it. Suggested shape: a
`check_rf_structure_layout(pcb, net_or_region, f_max_hz)` in
`analysis/` returning per-rule findings, composed of:

- **A1 — controlled-impedance feed:** actual trace width vs
  `solve_width_for_z0` target on the parsed stackup (reuse
  `analyze_impedance`'s net-geometry extraction). Cite: impedance oracle
  (microstrip FDTD validation).
- **A2 — reference-plane continuity under the structure:** point
  `analyze_reference_plane_continuity` at the structure's footprint; flag
  slots/splits crossing the trace. Cite: return-path study (24 dB @10 GHz
  excess, bridge recovers ~20 dB).
- **A3 — fence/stitching adequacy:** perimeter GND-via pitch ≤ λ_g/10 at
  f_max around the structure region; stitch vias near any layer transition.
  Cite: via-fence verdict (SR-269 — λ/10 ring = electric wall, mode ladder
  deleted).

Verification: **toy fixtures per rule** (emit pass/fail boards —
`emit_microstrip_board` output + injected defects, e.g. a slot from
`make_return_path`'s pattern, a sparse fence from `make_via_fence`'s). No
solver needed; every threshold cites its study. Keep findings-shaped output
(counts + full lists, per `debug_output_early_phase`).

Scope honesty: this is a *check* surface, not auto-fix; wiring into
DFM/DRC defaults or `apply_layout_rules_to_pro` is a separate enrollment
decision (the `calibrated=True` opt-in pattern).

## 3. Lane B — SR-91 general-board meshing: one bounded slice, then the split decision

- **B1 (bounded): pad-anchored auto-ports + budget-guarded real-board
  extraction.** Extend `auto_ports`/`find_open_ends` to anchor ports at
  component pads (SMD pad centre → vertical port to the reference plane),
  and drive one **solar_charger** region through `export_to_csxcad` +
  `build_general_mesh` with a `MeshBudgetError`-driven coarsening loop
  (`res_bg_mm`, `lambda_frac`, region crop). Success bar = a known answer:
  the extracted power-plane region's first cavity mode vs the closed form
  (ac_pdn pattern), or a routed 50 Ω net's S21 phase delay vs
  `analyze_impedance`'s εeff. Risks: MUR on mixed geometry (both instability
  directions are now documented — budget a control leg), port launch quality
  on real pads.
- **B2 (decision, user's call): keep SR-91 open vs split.** Recommendation on
  the issue already: after B1 lands, close SR-91 on its validation record and
  file a narrower "general routed-board FDTD meshing (research)" issue so
  SR-83 can close 16/17 with one clean research pointer. **Ask the user before
  closing SR-91** — it changes the tracker's shape.
- Unblocks: SR-95's solver-sourced S-params item (its last box) rides B1's
  port strategy directly.

## 4. Lane C (optional stretch) — coupled-gap calibration study

`edge_coupled_bandpass` gaps ride the width-blind IPC exponential (±25–40 %
residual, SR-232). A SR-232-pattern study — sweep a small (w, s) grid of
edge-coupled fixtures through the solver, extract even/odd impedances, fit a
width-aware (Z0e, Z0o) → s inversion — would tighten the gaps and feed the
result back as a `calibrated=True`-style opt-in. Bounded (~7–10 solver runs
@ 10 GHz), but only after lanes A/B; it improves accuracy, not capability.

## 5. What NOT to do

- Don't wire openEMS into any in-loop tool — it stays the ground-truth
  **anchor** (per SR-91's framing; every verdict doc repeats it).
- Don't auto-enroll lane-A checks into default DRC/DFM output — separate
  enrollment decision.
- Don't run the solver alongside Freerouting/gate-train work — check
  `pgrep -af '[f]reerouting|[f]r_bench'` + load, launch from a session-owned
  background task, never a subagent shell.
- Don't start work without checking `git worktree list` — this sprint's
  double-dispatch produced two sessions on one worktree; the branch-exists
  error is the tell.
