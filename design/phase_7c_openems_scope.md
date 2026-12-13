# Phase 7c — Full-wave SI via openEMS: setup + integration scope

> **✅ INSTALLED & VERIFIED on this macOS box, 2026-05-28** — openEMS builds and
> runs here, in the repo's `.venv` (Python **3.14**). The exact working recipe
> (the openEMS docs' `brew install openems` is broken — see below):
> ```bash
> brew install cmake boost hdf5 cgal vtk          # cmake+boost were already present
> /…/kicad_mcp/.venv/bin/pip install cython h5py   # numpy already there; HDF5_DIR=$(brew --prefix hdf5)
> git clone --recursive https://github.com/thliebig/openEMS-Project.git ~/openEMS-Project
> cd ~/openEMS-Project && source /…/kicad_mcp/.venv/bin/activate
> ./update_openEMS.sh ~/opt/openEMS --python --disable-GUI   # do NOT pass --python-use-network (arg bug)
> ```
> Result: solver binary `openEMS v0.0.36-206-g655947c` at `~/opt/openEMS/bin/`;
> `from openEMS import openEMS; from CSXCAD import ContinuousStructure` works in
> `.venv`; FDTD + CSXCAD C++ objects exercise cleanly. **Install blocker cleared
> — the exporter/port/mesh build can proceed on this Mac.** (The Linux path below
> still stands as an alternative.) Gotcha confirmed: `--python-use-network` with
> no value aborts the script (exit 22); omit it and pre-install the pip deps.

Status: SCOPE (drafted 2026-05-27). The one item the analytical "dry run" arc
(`[[project_spice_pdn_arc]]`, all of 7b shipped + merged to main) deliberately
can't do: 3-D full-wave electromagnetics. Everything in 7b was closed-form or
lumped (numpy + the bundled ngspice). openEMS is a different class of
dependency — a native C++ FDTD field solver — so this doc separates **what's on
the user's end** (install) from **what we build** (the bridge) from **the
research-grade part** (meshing).

## Why / when

Full-wave is the right (only) tool for: 3-D discontinuities (via-stub resonance
at multi-GHz, connector launches), plane cavity modes, S-parameters of arbitrary
structures, radiated EMI. **None of the current design targets need it** —
solar_charger is a low-speed power board; its decoupling, DC IR-drop, and
controlled-impedance questions are all answered by the shipped 7b tools. So the
near-term reason to stand openEMS up is **validation**: does a field solver agree
with our IPC-2141A Z₀ (`analyze_impedance`) and AC-PDN Z(f) (`analyze_ac_pdn`) on
simple structures? That's a bounded, valuable goal. The "real" use cases pay off
only once a design runs fast enough (>~1 GHz edges) that the analytical models
break.

## What's on the USER's end (the only hard blockers)

1. **Pick the machine — either works; build from source.** This Mac is a viable
   host. (Two corrected false starts in this doc's history: the first draft said
   macOS "won't build cleanly" — too pessimistic; the second trusted the openEMS
   docs' `brew install openems` — which is **broken**: `brew tap thliebig/openems
   …openEMS-Project.git` clones the *source* repo, which has **no Homebrew
   formula**, so the install fails with "No available formula" — verified
   2026-05-28. The real path on both OSes is the `update_openEMS.sh` source
   build; it's macOS-aware and auto-handles the one gotcha, TinyXML.) The thing
   to confirm either way is **the Python bindings** (`--python`) — what our MCP
   code imports.
2. **Install the engine + Python bindings** (I can't reach either box from a
   session; both need a one-time source build):

   **macOS (this box):**
   ```bash
   brew untap thliebig/openems 2>/dev/null   # if you tapped the dead formula
   brew install cmake boost hdf5 cgal vtk    # + optional: qt5compat octave paraview
   git clone --recursive https://github.com/thliebig/openEMS-Project.git
   cd openEMS-Project
   ./update_openEMS.sh ~/opt/openEMS --python --disable-GUI   # ~15-30 min; auto-builds TinyXML from source on macOS
   ```

   **Linux (sibling box):**
   ```bash
   # Debian/Ubuntu deps (vtk pkg name varies: libvtk9-dev or libvtk7-dev)
   sudo apt install build-essential cmake git libhdf5-dev libvtk9-dev \
        libboost-all-dev libcgal-dev libtinyxml-dev qtbase5-dev libqt5xml5
   git clone --recursive https://github.com/thliebig/openEMS-Project.git
   cd openEMS-Project && ./update_openEMS.sh /opt/openEMS --python
   ```

   Either way (`--recursive` matters — engine/CSXCAD/fparser are submodules),
   the gate is the same import (headless; the Qt AppCSXCAD viewer is optional,
   hence `--disable-GUI`):
   ```bash
   python -c "from openEMS import openEMS; from CSXCAD import ContinuousStructure; print('ok')"
   ```
3. **Decide which question to prioritize.** Port placement + mesh are
   per-analysis. V1 is *only* the microstrip validation (below). After that:
   S-params of a specific net? via discontinuity? plane resonance? Each is a
   different setup.
4. **Accept the compute reality.** FDTD is slow; cell count scales with volume ÷
   (finest feature)³ and timesteps with the longest dimension. A whole real
   board is hours-to-intractable — openEMS is for *sub-structures*, not
   solar_charger-in-one-shot.

The validation **example PCB already exists**:
`kicad_mcp/examples/phase_7c_openems/` (a 50 Ω microstrip + `expected.json`
known answer, generated by `make_microstrip.py`).

## Decisions taken

| # | decision | rationale |
|---|---|---|
| 1 | **Separate MCP sub-server** (`kicad_mcp/openems/`), invoked from the main server; `OpenEMSBackend.available()` degrades gracefully wherever the openEMS Python bindings are absent, mirroring `SpiceBackend` / `FreeroutingJarBackend`. Runs on any host with the bindings — **macOS or Linux**, both via the `update_openEMS.sh --python` source build. | openEMS is heavy; the existing backend-availability pattern keeps the main server importable everywhere and skips cleanly in tests. (Not "Linux-only" — macOS builds fine from source; the docs' `brew install openems` formula is broken, but the source build is macOS-aware.) |
| 2 | **Reuse the shipped parsers for geometry.** `pdn._parse_pcb` already yields tracks / vias / pads / zones; `impedance.parse_stackup` yields per-layer thickness + εr. The exporter turns those into CSXCAD primitives. | No new KiCad parsing; the geometry source of truth is the same S-expr the 7b tools read. |
| 3 | **Copper = PEC, dielectric = lossless constant-εr for V1.** Lossy copper (conductivity) + dispersive/lossy dielectric are a later refinement. | Matches the validation board's closed-form known answer; isolates "is the geometry/port/mesh right" from material-model error. |
| 4 | **MSL (microstrip) port for the validation; lumped ports for PDN.** MSL ports return Z₀ directly (the number we're checking). | The microstrip port is openEMS's native way to get characteristic impedance + de-embedded S-params. |
| 5 | **Auto-mesh with the thirds-rule + per-edge refinement, but expose a full mesh override.** | Honest about the research-grade reality: auto-meshing is unreliable; real runs get hand-tuned. We ship a reasonable default + an escape hatch, not a promise of hands-off meshing. |
| 6 | **Validation-first milestone.** Ship the exporter + ports + mesh + run just far enough to reproduce the microstrip `expected.json`, cross-checking `analyze_impedance`. No real-board analysis until that round-trips. | De-risks the whole effort on a known answer before spending it on meshing a real structure. |

## On the open question of fidelity vs. the analytical tools

openEMS doesn't replace 7b — it *validates and extends* it. The first deliverable
is literally "does the field solver reproduce `analyze_impedance`'s 50 Ω?" Once
that holds, openEMS earns trust for the structures the closed-form models can't
reach (3-D discontinuities). Treat divergence on the lossless microstrip as a
toolchain bug; treat divergence on a real lossy/dispersive board as expected
material-model difference.

## Module layout

```text
kicad_mcp/openems/                  # NEW — Linux-only sub-package
├── backend.py     # OpenEMSBackend: locate engine + CSXCAD/openEMS bindings;
│                  #   available() → {available, reason} (graceful on macOS)
├── export.py      # kicad_pcb → CSXCAD: traces → extruded F.Cu polygons,
│                  #   pours → polygons, vias → cylinders, substrate box from
│                  #   parse_stackup (εr, thickness), metal = PEC (V1)
├── ports.py       # MSL port (microstrip, returns Z0) + lumped port; Gaussian
│                  #   excitation; MUR/PML absorbing boundaries
├── mesh.py        # thirds-rule auto-mesh + edge refinement + override hook
├── run.py         # assemble FE_FDTD, run, post-process → Z0 / S-params (touchstone)
└── server.py      # separate MCP sub-server: openems_simulate(pcb, ports, freq)
kicad_mcp/examples/phase_7c_openems/   # DONE (validation board + expected.json)
kicad_mcp/tests/test_openems.py        # skipif backend unavailable (like ngspice)
```

## Validation plan (the V1 milestone)

1. Export `examples/phase_7c_openems/microstrip_50ohm.kicad_pcb` to CSXCAD; MSL
   port at each trace end referenced to the B.Cu plane.
2. Gaussian excitation spanning DC–~10 GHz; MUR/PML boundaries; auto-mesh
   (thirds rule, ≥ ~λ/20 + edge refinement on the 0.33 mm trace + 0.20 mm gap).
3. Extract port Z₀ and S21; compare to `expected.json`:
   - Z₀ within ±5 % of 50.04 Ω,
   - S21 phase slope within ±5 % of the 242 ps delay.
4. Cross-check: the same numbers come out of `analyze_impedance` on the same
   board — so a pass validates the field solver *and* re-validates the
   closed-form tool.

## Deferred (explicit)

| # | item | reason |
|---|---|---|
| D1 | Lossy copper + dispersive/lossy dielectric (Debye/Djordjević). | Get the lossless known-answer first; add loss models once geometry/ports/mesh are trusted. |
| D2 | Robust automatic meshing. | The genuinely hard FDTD problem; ship thirds-rule + override and hand-tune per case. |
| D3 | Whole-board simulation (e.g. solar_charger). | FDTD volume cost is prohibitive; openEMS is for extracted sub-structures, not full boards. |
| D4 | Differential / multi-port S-parameter de-embedding, plane cavity modes, via arrays. | Each is its own port + mesh study; sequence after single-ended microstrip validates. |
| D5 | Auto cross-validation harness (openEMS vs `analyze_impedance` / `analyze_ac_pdn` over a fixture sweep). | Nice once V1 is stable; not needed to prove the toolchain. |

## Exit criteria (for the build)

On a host with openEMS + its Python bindings installed (this Mac via the
Homebrew tap, or the Linux box), `openems_simulate` on the shipped
microstrip board recovers Z₀ within ±5 % of `expected.json`'s 50.04 Ω and an
S21 phase slope matching the 242 ps delay — and that agreement is reproduced by
`analyze_impedance` on the same file. Everything beyond that (real structures,
loss, harder meshes) builds on the validated path.

> **✅ MET + extended, 2026-05-28 (Linux box).** The dedicated
> `openems_simulate_microstrip` recovers Z₀ 50.92 Ω (1.77 % off) + 243 ps,
> reproduced by `analyze_impedance` — exit criteria hit. The **general**
> `openems_simulate(pcb, ports)` (lumped ports + the general thirds-rule mesher,
> not just the single straight line) then reproduced the same board's matched
> through-line: S21 phase −87.3° vs the expected −87.14° (242 ps), |S21| ≈ 0 dB,
> S11 < −19 dB. Two FDTD realities folded into the defaults: **PML diverges where
> full-board copper meets the boundary → default `boundary="MUR"`** + 5 mm
> clearance (PML only for radiating structures); and the **lumped-port vertical
> discontinuity biases the raw port Z low**, so trust the S-parameter
> phase/magnitude. D2 (robust auto-meshing) lands as scoped — thirds-rule + λ/N
> default **plus** the `mesh_override` hook; dense / multi-GHz boards still
> hand-tune. **Port auto-placement done too:** `openems_simulate_net(pcb, net)`
> walks the net's trace graph, ports its open ends automatically, and (with
> `full_matrix=True`) sweeps the excitation for the full N×N matrix — validated
> on the microstrip (auto-derived ports reproduce the through-line; the 2×2
> matrix is reciprocal to <0.01 dB).
>
> **D1 + D2 + D4 then shipped (2026-05-28) via 3 parallel worktree agents,
> integrated + re-validated:** D1 loss (opt-in σ-copper + tanδ dielectric;
> lossy |S21| < lossless monotonically — but constant-kappa under-predicts ~5×
> at 10 GHz, so precise α is **DEFERRED to a Debye dispersive model**), D2 graded
> meshing + cell-budget guard in `build_general_mesh`, D4 differential mixed-mode
> (`openems_simulate_diff_pair`: 4-port → Sdd/Scc/Sdc/Scd, reciprocal 0.09 dB,
> mode conversion < −44 dB). 6 MCP tools, 44 openems tests.
> **Remaining:** Debye dispersive loss (D1 precise-α) and dense-mesh robustness
> beyond grading (D2 — still `mesh_override` for busy boards).
