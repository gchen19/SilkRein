# Session plan — `ac_pdn` plane-cap vs cavity-resonance openEMS validation (issue SR-91)

Status: **planned** (2026-07-13). One of the research-grade field validations
left open on SR-91 after the tractable scope shipped (general mesh + honest vias =
PR SR-147; NEXT/FEXT A,B calibration = PR SR-232). This is the **most bounded** of
the residual validations: it has a closed-form pass bar, a trivial fixture, and
a short solver run.

## The question

`analysis.ac_pdn.analyze_ac_pdn` models a power/ground **plane pair as a single
lumped capacitance** — `plane_capacitance(area, εr, d) = ε·A/d` wired as a
near-ideal series R‑L‑C branch (`ac_pdn.py:94`, `:540`). That is a
**quasi-static approximation**: it is exact at DC and stays good only *below the
plane pair's first cavity resonance*. Above that, a plane pair is a 2‑D resonant
cavity whose modal impedance peaks the lumped model **cannot see** — the single
series-RLC self-resonance it does have is not a cavity mode.

This session answers two things with the openEMS oracle:

1. **Oracle check.** Does the general FDTD mesh (`openems.run.simulate_ports`)
   reproduce the *closed-form* cavity-mode frequencies of a bare plane pair?
   If yes, the plane-pair meshing path is trustworthy. If no, we've found a
   mesh bug in the plane path — itself a valid SR-91 deliverable.
2. **Validity ceiling.** Up to what frequency is the lumped `ac_pdn` plane-cap
   branch within tolerance of the full-wave `|Z(f)|`? Write that honest band
   into `LIMITATIONS.md` — the deliverable is a *number*, not a code change.

**Framing (per SR-91):** openEMS is the ground-truth anchor, **not** an in-loop
tool. Do **not** wire FDTD into `analyze_ac_pdn`, and do **not** add cavity
modes to the lumped model this session (that would be a separate enrollment
decision with its own regression pass, like the NEXT/FEXT `calibrated=True`
opt-in). Negative / quantified results are the whole point.

## Physics + pass bar

Rectangular parallel-plane cavity (magnetic side walls, the standard PDN cavity
model) resonates at:

```
f_mn = (c / (2·√εr)) · √( (m/Lx)² + (n/Ly)² ),   m,n = 0,1,2… (not both 0)
```

This is the analytic ground truth the FDTD must reproduce. The lumped
`plane_capacitance` is exact as f→0; the cavity modes above `f_10` are the real
impedance peaks it is blind to.

- **Primary pass bar (oracle validation):** FDTD `Z_in(f)` peak frequencies
  match the closed-form `f_mn` for the **first 3–4 modes** within **≤ 5 %**.
  (Peak *frequency* is what we compare — the known `simulate_ports` z_in offset
  from the vertical lumped-port discontinuity shifts *magnitude*, not the pole
  locations. See the `simulate_ports` docstring "Scope honesty" note.)
- **Secondary deliverable (validity ceiling):** lumped `ac_pdn` plane-cap
  `|Z(f)|` tracks FDTD `|Z(f)|` within ~2 dB up to ~`f_10 / N`, then diverges at
  the first cavity mode. Report `f_10` and the empirical `N`; that band is the
  LIMITATIONS honesty update.

## Fixture — bare plane pair

New deterministic emitter `examples/phase_7c_openems/make_plane_pair.py`
(UUIDv5-seeded, mirroring `make_coupled_lines.py` / `make_microstrip.py`),
writing `plane_pair.kicad_pcb` + `expected_cavity.json` next to it.

- **No traces, no parts.** Two full rectangular pours: `VCC` on `F.Cu`, `GND` on
  `B.Cu`, `Lx × Ly`, one dielectric `d`, FR4 `εr=4.4`, lossless model. A stackup
  section so `parse_stackup` resolves the plane-pair gap (required by both
  `analyze_ac_pdn`'s `plane_capacitance` path and the exporter z-stack).
- **Dimensions:** `Lx = 50 mm`, `Ly = 30 mm`, `d = 0.20 mm`. Rectangular (not
  square) so modes are **non-degenerate and separable**. Closed-form check
  (`c/(2√4.4) = 7.15e10 mm/s`):
  - `f_10 ≈ 1.43 GHz`, `f_01 ≈ 2.38 GHz`, `f_11 ≈ 2.78 GHz`, `f_20 ≈ 2.86 GHz`.
  First mode ~1.4 GHz keeps runtime in the microstrip class (~20–40 s) and the
  band multi-GHz-modest.
- `expected_cavity.json`: closed-form `f_mn` table + `plane_capacitance` value +
  geometry, so the analytic test needs no solver.

## Port strategy

One **vertical lumped port** between `F.Cu` and `B.Cu` via `simulate_ports`
(single port, `driven_port=0`). Extract `S11` → `Z_in(f)`; a lossless cavity
port shows poles at the modes.

- Place the port at an **asymmetric interior point** (e.g. `(Lx/4, Ly/4)`), off
  the modal nodal lines, so it excites `f_10`, `f_01`, `f_11` together. A
  center port kills the odd modes — avoid it.
- Sweep `f_max_hz ≈ 5 GHz` (covers through `f_20`). One port is enough; no N×N
  loop needed.

## Steps

1. **Fixture emitter + `expected_cavity.json`.** Fast, deterministic. (analytic)
2. **Analytic self-check test** (default suite, no solver): `plane_capacitance`
   and `f_mn` match the JSON to hand-calc; `analyze_ac_pdn` on the fixture
   returns a `plane_cap` branch and *no* discovered caps (isolates the plane).
3. **openEMS one-port run** (`@pytest.mark.openems`, `-m openems` lane):
   `simulate_ports` to ~5 GHz, extract `Z_in(f)` peaks, compare to
   `expected_cavity.json`. Tune port location + `mesh_override` (z-lines across
   the 0.2 mm gap; in-plane λ/50 at 3 GHz ≈ 0.9 mm cells) until the first 3–4
   modes resolve and energy-decay converges. Record cell count + thirds-rule at
   plane edges (the SR-91 mesh-acceptance convention).
4. **Overlay** lumped `analyze_ac_pdn` `|Z(f)|` (plane-cap branch, no caps) vs
   FDTD `|Z_in(f)|`. Find the divergence frequency; compute the validity ceiling
   `f_10 / N`.
5. **Verdict doc** `design/openems_ac_pdn_cavity_2026-07-13.md`: mode-frequency
   agreement table, validity-ceiling number, mesh/runtime notes. Update the
   `ac_pdn` block in `LIMITATIONS.md` with the honest validity band. Commit raw
   solver JSON under `kicad_mcp/tests/data/` (NEXT/FEXT-study pattern).

## Scope boundaries

**IN:** bare plane-pair fixture; one-port FDTD; cavity mode-frequency
validation; lumped validity ceiling; verdict doc + LIMITATIONS update + raw
JSON. One session.

**OUT (each a natural follow-on, not this session):**
- Wiring FDTD into `ac_pdn`, or adding cavity modes to the lumped model.
- Multi-port plane transfer-impedance (Z12 across the plane).
- **Via-stitched** plane pair (stitching *damps/shifts* the modes — the honest
  next study, and it leans on the return-path/via work).
- Real-board (solar_charger) plane extraction — bare fixture only here.

## Operational notes

- **Test tier:** analytic test in the default suite; solver test behind
  `@pytest.mark.openems` (nightly lane, skips where bindings absent).
- **Quiet box.** Long solver runs stall under gate-train / Freerouting load
  (the NEXT/FEXT study lost hours to load1 50–120). Check
  `pgrep -af 'freerouting|fr_bench'` + gate-train flock first; launch from a
  **session-owned** background task, never a subagent shell (agent-parented
  processes die silently with the agent).
- **openEMS is live on this box:** `~/opt/openEMS/bin/openEMS` v0.0.36-206,
  bindings in `.venv` (verified importable). See
  `design/openems_provisioning.md`.

## Estimated effort

One session: fixture + analytic test (fast) + 2–4 solver runs @ ~20–40 s each
plus port/mesh tuning + write-up.
