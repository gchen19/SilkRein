# openEMS provisioning + test tiers (issue SR-91, session 0)

Status: **installed and validated on this Linux dev box** (verified 2026-07-02:
43/43 openEMS tests pass including real FDTD runs). This doc records where the
install lives, how to give a *fresh venv* the Python bindings, and how the
pytest tiers gate on it. The original build recipe (macOS + Linux, from source
via `update_openEMS.sh --python`) lives in `design/phase_7c_openems_scope.md`;
this doc is the box-local + CI operational companion.

## What's installed where (this box)

| Thing | Location |
| --- | --- |
| Source tree (built 2026-05-28) | `~/openEMS-Project` |
| Install prefix (solver + compiled libs) | `~/opt/openEMS` |
| Solver binary | `~/opt/openEMS/bin/openEMS` — v0.0.36-206 |
| Python bindings | `CSXCAD` + `openEMS` packages inside the project venv (`kicad_mcp/.venv`) |

`OpenEMSBackend.resolve_solver()` already probes `~/opt/openEMS/bin/openEMS`,
so the binary is found without PATH changes. The bindings run the engine
in-process; the standalone binary is informational (version probe / CLI
fallback).

## Giving a fresh venv the bindings

The bindings are *not* on PyPI in a usable form — they are Cython packages
inside the source tree, built against the compiled libs in `~/opt/openEMS/lib`.
Two options, in order of preference:

1. **Install from the local source tree** (rebuilds the Cython shims against
   the existing compiled libs). **`CSXCAD_INSTALL_PATH` is mandatory** — the
   package's own `setup.py` refuses to run without it:

   ```bash
   .venv/bin/python -m pip install h5py matplotlib   # runtime deps of the openEMS package
   CSXCAD_INSTALL_PATH=~/opt/openEMS OPENEMS_INSTALL_PATH=~/opt/openEMS \
     .venv/bin/python -m pip install ~/openEMS-Project/CSXCAD/python ~/openEMS-Project/openEMS/python
   ```

   ⚠ The variable is **`CSXCAD_INSTALL_PATH`**, not `CSXCAD_ROOT`. This doc
   said `CSXCAD_ROOT` / `OPENEMS_ROOT` until 2026-08-04 and nothing reads
   those, so the build aborted before compiling anything:

   ```
   RuntimeError: No environment variable CSXCAD_INSTALL_PATH or VIRTUAL_ENV
   found, installation may fail due to missing headers and libraries!
   ```

   That misreading is also why this doc used to say the source build "fails in
   a bare venv for want of build requirements" — it doesn't. Measured
   2026-08-04 in a bare `python3 -m venv`: both wheels build and import clean
   in **38 s**, with no build deps installed beyond what pip resolves itself.

2. **Copy the built packages from a venv that already has them** (they are
   compiled artifacts independent of kicad_mcp code; same Python minor version
   required — 3.12 here):

   ```bash
   cp -r ~/SilkRoute/kicad_mcp/.venv/lib/python3.12/site-packages/{openEMS,CSXCAD}* \
         .venv/lib/python3.12/site-packages/
   .venv/bin/python -m pip install h5py matplotlib   # openEMS imports h5py at module load
   ```

   Still the faster route (a 12 MB copy against a 38 s build), which is why CI
   prefers it — but it is no longer the *only* one that works.

⚠ **`python -m pip`, not `.venv/bin/pip`** in both options. The CI venvs under
`~/.cache/silkroute-ci/venv/` are built in a temp directory and renamed into
place, which leaves every pip-generated console script — `pip`, `pytest`,
`ruff` — with a shebang pointing at the deleted build dir:

```
.venv/bin/pip: cannot execute: required file not found
```

`bin/python` is a symlink and resolves its prefix from `argv[0]`, so `python -m`
is immune. `setup-env` re-points those shebangs as of SR-835, but the convention
is the safe one regardless.

**Verify** (the canonical probe — structured, never raises):

```bash
.venv/bin/python -c "from kicad_mcp.openems.backend import OpenEMSBackend; print(OpenEMSBackend().available())"
# → {'available': True, ..., 'solver_binary': '~/opt/openEMS/bin/openEMS'}
```

## Test tiers (the `openems` marker)

Two distinct gates, deliberately layered:

* **Geometry tier (default suite).** Tests that only need the *bindings*
  importable — CSX export, mesh building, material wiring. Fast (<1 s each).
  They carry the `requires_openems` **skipif** (skip when `CSXCAD`/`openEMS`
  aren't importable) and are NOT marked — they run in every default `pytest`.
* **Solver tier (`@pytest.mark.openems`).** Tests that actually *run the FDTD
  engine* (`simulate_microstrip` / `simulate_ports` / `simulate_net` /
  `simulate_coupled_lines`; ~10–40 s each, ~2–4 min total). These are
  **deselected by default** via `addopts` in `pyproject.toml`, mirroring the
  `freerouting` marker: run them with `pytest -m openems`, or `pytest -m ''`
  for the full regression.

Why the explicit marker when the skipif already existed: with skipif-only
gating, a CI runner whose venv lacks the bindings reports the solver tests as
*skipped* — a solver regression is indistinguishable from a provisioning gap.
With the marker, the default/PR suite simply doesn't select them (no
false-green skips), and the nightly/solver lane runs `pytest -m openems`
explicitly — there, a wall of SKIPPED is a visible provisioning failure, and a
FAILED is a real solver regression.

## CI (the `openems-solver` lane)

`nightly-heavy.yml` runs `pytest -m openems` on `[self-hosted, fr-capable]`
behind a **hard** import guard: bindings missing is `exit 1`, never a wall of
skips. Every test in the tier carries `requires_openems`, so a skip-tolerant
lane would report ~24 skips and a green tick — the exact silence that let a red
sit on `main` for 17 days (SR-727).

Provisioning is part of `.github/actions/setup-env` (step *Provision
openEMS/CSXCAD bindings into the venv*), because the CI venv is keyed on a
hash of `pyproject.toml` + interpreter: anything installed by hand is discarded
the next time that key rotates. The step tries, cheapest first, a CI-owned
cache at `~/.cache/silkroute-ci/openems-bindings/py<X.Y>-<arch>` (a *sibling*
of the venv root — the venv prune deletes everything else under it), then any
donor venv on the box, then a source build. It is best-effort by design: this
composite is shared with the schematic lanes, and a missing FDTD solver must
not red them.

**History of the two follow-on defects.** SR-809/PR SR-812 added that step and it
still did not produce a runnable tier:

* it called `.venv/bin/pip`, whose shebang is dead in these venvs (see the
  warning above) — so `h5py` was never installed, the bindings copied in fine,
  and `import openEMS` still raised `ModuleNotFoundError: No module named
  'h5py'` because openEMS imports h5py at module load;
* its source-build fallback passed `CSXCAD_ROOT` / `OPENEMS_ROOT`, which are
  read by nothing.

Both fixed in SR-835. The lesson worth keeping: the step's own verification
already printed `openEMS bindings still not importable after provisioning` as
a `::warning::` on every run. It went unread for a day because the job it was
warning inside of was green.

**Contention:** solver runs are CPU-heavy and this box is shared. Run the
solver tier serially (no `-n`), never while a gate-train / Freerouting /
another full suite is hammering the box.
