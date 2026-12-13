# openEMS next-session kickoff — SR-477 launch/port-transition term (+ SR-378 close-out, cap follow-ups)

2026-07-24. Follows the SR-378/SR-375 arc (`design/openems_378_coreres_sweep_2026-07-24.md`,
`design/openems_302_lane_a_validation_2026-07-23.md`). Read those two first.

## Where we are (do not re-derive)

| item | state |
|---|---|
| SR-450 corridor-keyed mesh cap (`min_core_cells`) | **MERGED** (`7dd6b3ba`) |
| ⚠ SR-450 docstring correction (mcc≥2, not =1) + evidence + design note | on branch `feat/378-core-mesh-cap` **after** the merge point — land via the recovery PR that carries this kickoff |
| SR-479 revert of the SR-302/SR-375 εeff bump | **MERGED** (main coherent: bump gone, gate widened, SR-450 cap intact) |
| SR-476 (revert) | **CLOSED** |
| SR-477 (launch/port-transition term) | **OPEN** — this kickoff's Lane A |
| SR-378 (εeff generalization) | **OPEN** — ready to close as "artifact, cap shipped"; Lane B |

**Settled facts (measured this arc — trust, don't re-run):**
- The SR-302/SR-375 thin-core εeff "excess" is a **mesh under-resolution artifact**.
  Killer datum: `eps_th018` (w/h 2) converges **4.004 → 3.996 (1 cell/gap) →
  3.374 (2) → 3.334 (3)** = analytical thin-conductor value. Requirement:
  **≥2 cells across the core gap**; 1 is not enough.
- FDTD absolute scale is sound: stripline known-answer εeff 4.379 vs 4.5 (−2.7%).
- **Solar B1 net τ = 86.09 ps, mesh-ROBUST** (in-plane res 0.2→0.1: −1.6%; z: −1%).
  Reproduces the gate. This is the number to explain.
- Analytical preds for solar: thin-εeff propagation 64.25 + launch 11.11 =
  **launch-alone 75.36 ps**; the reverted SR-375-bump gave 80.10.
- **Coplanar is REFUTED**: grounded-CPW (Ghione–Naldi conformal) εeff for solar
  geom (w0.2, gap0.16, h0.1, εr4.5) = **2.74 < microstrip 3.411** → coplanar
  would LOWER τ. And 86 ps needs εeff **4.63 > εr = 4.5** → impossible for any
  distributed line. **⇒ the +14% (75.36→86) is a LUMPED launch / vertical-port-
  transition delay, not distributed.**

## Lane A (primary) — SR-477: identify and model the lumped launch term

**Question:** what is the ~10.7 ps (≈+14%, ~5.3 ps/port) excess of measured
solar τ over launch-alone? Two candidates, and they need separating:
1. A **real** launch discontinuity (pad → coplanar → trace transition) that a
   physical board would show.
2. An **FDTD vertical-lumped-port transition artifact** — the gate measures
   *through* the lumped ports, whose vertical current injection has its own
   group delay that a real SMT launch would not.

**Hard constraint (the lesson of this whole arc):** do NOT fit a term to solar's
single point. That is exactly what produced SR-375. Any term must be de-embedded
across **≥3 launch geometries** and shown to generalize.

**Concrete plan:**
1. **De-embed the port transition itself.** Reuse the two-length Δτ/ΔL rig
   (`scratchpad/sweep_302_run.py`, `sweep_302_coupon.py` — now in the recovery
   PR's tree) which already isolates *launch* as the intercept. Build coupons
   with the **coplanar pad-launch geometry** (pad + carve gap + surrounding
   pour), not the plain microstrip pads — the current coupon omits solar's
   coplanar launch. Sweep pad size / carve-gap / line-Z0 (≥3 points each).
   Core-resolve every solve (`min_core_cells=2`; watch the cell budget — see
   Lane C) so the launch number isn't itself artifact-inflated.
2. **Separate port-artifact from real launch.** Run the SAME launch geometry with
   (a) vertical lumped ports (the gate's method) and (b) an alternative excitation
   that has no vertical transition — e.g. an in-plane/MSL-style port or a
   waveguide port — and diff the intercepts. The delta is the FDTD port artifact;
   the residue is the real launch.
3. **Decide the home of the term.** If the excess is real launch → add a
   `coplanar_launch_delay_ps` (or extend `pad_launch_delay_ps`) in
   `analysis/impedance.py`, gated on coplanar-pad geometry, calibrated across the
   ≥3-point sweep. If it is mostly a port artifact → do NOT model it; instead have
   the gate measure a **de-embedded** (port-transition-removed) τ so it validates
   board physics, and document the residual.
4. **Re-tighten the solar gate** (`test_solar_pad_ports_s21_phase_delay_matches_eps_eff`)
   once the term/de-embed lands — it is currently re-widened to `rel=0.25`
   (pre-SR-375) with the launch excess unexplained.

**Success bar:** the launch term (or the de-embed) predicts solar τ to within a
few % AND reproduces the ≥3 coupon launch intercepts it was NOT anchored on.

## Lane B — close SR-378

The εeff generalization question is answered: the surface is a mesh artifact, no
term to ship, the cap shipped instead (SR-450). Post a one-line close referencing
`design/openems_378_coreres_sweep_2026-07-24.md` and issuecomment-5074744846,
close SR-378.

## Lane C — cap-design follow-ups (from SR-450, opt-in cap is functional but blunt)

1. **Wrong axis.** `min_core_cells` keys on the core *gap* but converges by
   lowering *global in-plane* res (the driver is in-plane/field resolution; z is
   −1% per Lane A's zcheck). Verify cleanly and, if confirmed, re-key the cap on
   trace-width / field resolution. NB a `mesh_override`-z probe is a **no-op** —
   those lines are best-effort and get merged; only `keep_lines` are forced
   (`mesh.py:144`). Use `keep_lines` for any forced z-refinement test.
2. **Over-refinement.** Global-res lowering blew the solar solve's cell budget
   (12M→24M→32M). A real-board cap must refine the corridor field region
   **locally**, not lower global res.
3. **Coupon-vs-solar asymmetry** (unresolved): the coupon is mesh-sensitive
   (−17% on refinement), solar is not (−1.6%). Why? (Solar already trace/3-
   resolved via the corridor keep-lattice; coupon convergence comes from the
   surrounding field region.) A dedicated probe would close the axis question.

## Reusable infra (all validated this session)

- **Worktree venv:** `git worktree add -b <branch> <dir> origin/main`, then
  `cp -a --reflink=auto <main>/kicad_mcp/.venv <dir>/kicad_mcp/.venv`
  (reflink = instant, CoW), then `.venv/bin/pip install -e . --no-deps` to
  repoint the editable finder. The main venv's finder was **hijacked to a /tmp
  base-check** by another session — always `assert '/SilkRoute-<N>/' in
  kicad_mcp.__file__` before trusting a run, or `sys.path.insert(0, pkgdir)`
  explicitly (PYTHONPATH does NOT beat the editable finder).
- **Sustained-quiet waiter:** the box thrashes (gate trains back-to-back, xdist
  workers, kicad-cli). Require **12 min sustained** quiet: 0 real
  `/.venv/bin/python… /.venv/bin/pytest` trains + 0 FR/openEMS + load<8, over 8
  consecutive 90s checks (a 4.5-min window false-fires into a gap). Load<8 is the
  catch-all for xdist workers (they don't carry `.venv/bin/pytest` in argv).
  Self-match-safe: drop the watcher's own pid via a NONCE + exclude
  `shell-snapshots|bash -c|pgrep|grep`.
- **Sweep harness:** `scratchpad/sweep_302_run.py` (env: `MIN_CORE_CELLS`,
  `NR_TIMESTEPS`; per-mcc output files) + `sweep_302_coupon.py` (emitter).
  Solar re-derivation: `scratchpad/solar_375_{rederive,inplane}.py`.
- **openEMS:** solver `~/opt/openEMS/bin/openEMS` v0.0.36-206; CSXCAD/openEMS
  bindings live in the main venv (clone it, don't rebuild).

## Traps (each cost real time this arc)

- `rf_net_sparams(min_core_cells=…)` **does NOT add `health`** on the raw
  `simulate_net` — the wrapper does; call the wrapper or you get KeyError.
- The load guard aborts a solve above load 8 (`LANE_B_FORCE=1` to override; τ is
  load-independent, only wall-clock suffers — but don't oversubscribe the box).
- `pgrep 'openEMS'` false-matches a `ugrep … -E …openEMS` search cmdline — check
  for the real binary/engine, not the pattern text.
- The finest core-resolved coupons went **`under_integrated` at 60k timesteps**
  (smaller dt) — use `NR_TIMESTEPS=120000` for `min_core_cells≥2`.
- A merged PR can strand later branch commits (this arc: SR-450 merged at
  `fd08bf47`, leaving `e9725b85`/`656f7207` behind) — check `origin/main..branch`
  after any merge you didn't drive.
