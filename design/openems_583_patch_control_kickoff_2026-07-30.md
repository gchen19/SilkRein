# SR-583 slice A — making the patch control pass

**Status:** slice A shipped with the dipole control green and the patch control
`xfail(strict=True)`. This doc is the handoff for closing that gap.

**Why it matters:** until the patch passes, the far-field oracle is validated on
a bare wire in vacuum and **not** on a grounded, substrate-loaded radiator —
which is what every PCB antenna is. Slice B (the IFA generator) must not be
built on the oracle until this closes, because a rig that reproduces 2.15 dBi
can still be wrong about a patch, and nothing downstream would catch it.

---

## 1. What is already established

Do not re-derive these.

### The nf2ff machinery works

`simulate_dipole_farfield` passes against theory with no fitted constant:

| quantity | measured | theory |
|---|---|---|
| directivity | **2.06 dBi** | 2.15 (−0.09 dB) |
| E-plane 20° / 40° / 60° | −11.2 / −5.1 / −1.8 dB | −11.20 / −5.04 / −1.76 |
| nulls along the wire | −172 dB | −∞ |
| η_rad | 0.979 | 1.0 (PEC in vacuum) |

58,621 cells, ~1 min, engine `decayed`. So `CreateNF2FFBox` → `CalcNF2FF` →
`farfield_metrics` → `pattern_cut` is sound end to end.

### The supporting pieces are unit-tested (17 fast tests, no solver)

`lambda0_mm`, `min_air_margin_mm`, `antenna_defaults_check`,
`patch_dimensions_mm`, `farfield_metrics`, `pattern_cut`.

### The patch *synthesis* is correct

`patch_dimensions_mm(2.45e9, 2.2, 1.575)` reproduces Balanis by hand:
W 48.37 mm, L 40.47 mm, εeff 2.109, ΔL 0.830 mm. Solver-independent and
unit-tested. **The geometry is not the problem** — only the FDTD rig is.

---

## 2. The failure, exactly

`simulate_patch_farfield()` at its defaults (2.45 GHz, εr 2.2, h 1.575 mm —
the canonical RT/duroid 5880 case):

```
Warning: Unused primitive (type: Box) detected in property: patch!
```

openEMS **discards the patch conductor**, so the port feeds a ground plane and
open air. Consequences:

- `|S11|` = **0.00 dB flat from 1.5 to 3.5 GHz** — total reflection at every
  frequency, no resonance anywhere. This is an open circuit, not a mistuned
  patch, and that distinction is what a broadband sweep buys you.
- `Prad` = **−1.06e-27** — *negative* radiated power. The NF2FF surface
  integral is running over near-noise.
- `Dmax` negative ⇒ `directivity_dbi` = `-inf`.

### ⚠ The trap that makes this dangerous

Despite radiating essentially nothing, the run still produced a **plausible
15–17 dB front-to-back ratio** and a smooth pattern with a peak at θ ≈ 40°.
A plausibility check passes this. Only the known-answer control and the
*negative* `Prad` reveal it. That is the SR-91 lesson again — a far-field pattern
always looks like something.

---

## 3. Ruled out — with the method, so nobody repeats them

| hypothesis | how it was excluded |
|---|---|
| **Mesh alignment** | All six patch edges land **exactly** on grid lines, delta 0.0 on x, y **and** z, verified after all smoothing. `z = 1.575` survives `SmoothMeshLines`. |
| **Air margin / PML** | Found and fixed a real bug en route (§6), but the symptom is unchanged with a correct margin. |
| **The substrate** | Identical failure at `eps_r=1.0` with the substrate box removed entirely — so it is not a material-priority interaction. |
| **Port geometry** | Same failure for a zero-area port *line* and for a finite-width port *box*, with the port edges forced onto the grid on both axes. |

---

## 4. Leading hypothesis: the 2-D metal thirds rule

**This is where to start.** It is a concrete code-level gap, it explains the
one asymmetry in the evidence, and the probe is cheap.

openEMS treats zero-thickness ("2D") metal specially: a sheet's edges want mesh
lines placed by the **thirds rule around** the edge — one line 2/3 of a cell to
one side, one 1/3 to the other — not a line sitting *on* the edge. The upstream
tutorial does exactly this and nothing else unusual:

```matlab
% ~/opt/openEMS/share/openEMS/matlab/Tutorials/Simple_Patch_Antenna.m
mesh = DetectEdges(CSX, mesh, 'ExcludeProperty', 'patch');
mesh = DetectEdges(CSX, mesh, 'SetProperty', 'patch', ...
                   '2D_Metal_Edge_Res', c0/(f0+fc)/unit/50);
mesh = SmoothMesh(mesh, c0/(f0+fc)/unit/20);
```

`farfield._mesh_patch` instead calls raw `mesh.AddLine(ax, [*edges, lo, hi])`,
putting lines **on** the patch edges.

**And this repo already ships the correct helper, unused here:**

```python
# kicad_mcp/openems/mesh.py:43
def thirds_offsets(resolution_mm):
    return np.array([2.0 * resolution_mm / 3.0, -resolution_mm / 3.0])

def add_edge(mesh, axis, edge_mm, resolution_mm):
    mesh.AddLine(axis, edge_mm)
    for off in thirds_offsets(resolution_mm):
        mesh.AddLine(axis, edge_mm + off)
```

`build_general_mesh` uses `add_edge` for every metal edge. `_mesh_patch` does
not. That is the diff.

### Why this also explains the ground-vs-patch asymmetry

The engine warns about `patch` but **not** `gnd`, though both are zero-thickness
boxes on a face of the same substrate. The ground plane spans the entire
substrate out to the domain edge, so its edges sit where the thirds rule is
irrelevant. The patch is an **interior** 2-D sheet whose edges are precisely
where it bites. Nothing else in the construction distinguishes the two.

### Consistent with the dipole passing

The dipole's arms are **3-D** boxes (finite radius in x/y, finite length in z),
so 2-D edge treatment never applies. It also uses raw `AddLine` and is fine.
Only the 2-D primitive fails — which is the pattern this hypothesis predicts.

### Probe (cheap, no solver for step 1)

1. Rewrite `_mesh_patch` to use `add_edge(mesh, ax, edge, res)` for each patch
   edge on x and y. Re-plan and confirm the grid now straddles each edge.
2. Re-run `simulate_patch_farfield()`. **The first gate is not the far field —
   it is `|S11|` developing a resonance dip.** If the warning disappears and
   S11 dips near 2.45 GHz, the hypothesis is confirmed and what remains is
   tuning.

---

## 5. Fallback hypotheses, in order

Only if §4 does not clear the warning.

1. **Finite-thickness patch.** Give the conductor 35 µm and force the two z
   lines. Sidesteps 2-D handling entirely. Costs z cells; acceptable for a
   control.
2. **Port priority / overlap.** Upstream uses `AddLumpedPort(..., priority 5)`
   with metal at 10 — same as here — but re-check the port box does not
   straddle the patch plane in a way that lets metal win the cell.
3. **Explicit NF2FF box placement.** Upstream places it by hand three cells
   inside the domain (`mesh.x(4) … mesh.x(end-3)`) rather than relying on
   `CreateNF2FFBox()`'s auto-fit. Worth trying if the far field is wrong *after*
   S11 looks right.
4. **Dump and inspect.** Write the CSX to XML and read what the engine actually
   received. Slower, but it ends all guessing about primitives.

---

## 6. A finding already folded in — don't undo it

`min_air_margin_mm` returns the **larger** of two requirements, and the second
one is not in the issue text:

| | at λ/30 | at λ/40 |
|---|---|---|
| λ/4 margin | 7.5 cells | 10 cells |
| PML_8 depth | 8 cells | 8 cells |
| result | **copper inside the absorber** | 2 cells standoff |

SR-583 prescribes "air margin ≥ λ/4". That is necessary but **not sufficient**:
PML_8 is 8 *cells* deep, so at a coarse mesh λ/4 is thinner than the PML and the
structure sits inside the absorber. That is what produced the first negative
`Prad`. The two terms cross at `lambda_frac = 4·(pml + standoff)` = 40 — which
is why the dipole at λ/40 squeaked through and the patch at λ/30 did not.

Related: `air_margin_mm` has **never** controlled z. `z_air_above_mm` /
`z_air_below_mm` (SR-668) default to ~5 mm above and ~1 mm below the copper — an
absorbing boundary resting on the ground plane. `antenna_defaults_check`
refuses all of this pre-solve; it refuses rather than warns because every one of
these failures is silent.

---

## 7. Acceptance

Already encoded in `farfield._patch_control_checks`; the test is
`test_patch_control_reproduces_a_textbook_patch`.

1. `directivity_in_patch_band` — 6.0–8.5 dBi
2. `broadside_is_the_peak` — θ=0 (+z, out of the board) within 1.0 dB of peak
3. `radiates_forward_not_backward` — F/B ≥ 5 dB
4. `radiation_efficiency_high_on_lossless_substrate` — η_rad ≥ 0.70

**Use S11 as the cheaper intermediate gate.** A resonance dip near f0 tells you
the patch exists and is fed, long before the far field is worth reading. Four
far-field checks passing on a structure with `|S11|` = 0 dB would mean the
checks are wrong, not that the patch works.

⚠ `xfail(strict=True)` means the suite **fails when the test starts passing**.
That is deliberate: it is the completion signal. Remove the marker in the same
commit that fixes the rig.

Defaults are the low-loss case (Rogers 5880) rather than FR4 on purpose: with a
lossless substrate, directivity **and** efficiency both have known answers. On
FR4, tan δ 0.02 halves efficiency and the control could no longer distinguish a
meshing bug from the laminate.

---

## 8. Traps

- **A plausible pattern is not a working antenna.** 15–17 dB F/B while
  radiating nothing. Read `Prad` — negative is the tell — and the control block
  before anything else.
- **A clean engine exit proves nothing** (SR-91). Check `engine_health.verdict`.
- **`python /tmp/script.py` resolves `kicad_mcp` to a sibling checkout.** Run
  from `kicad_mcp/` with the repo venv, or use a heredoc, and always
  `assert "<your-worktree>" in kicad_mcp.__file__`. This bit once already.
- **`pkill -f <pattern>` matches your own shell.** It killed the session's shell
  mid-run here.
- **A resonant antenna rings down slowly** — `end_criteria=1e-4` truncates into
  the tail. 1e-5 with a generous timestep budget is the floor.

---

## 9. Files

| path | what |
|---|---|
| `kicad_mcp/openems/farfield.py` | `simulate_patch_farfield`, `_mesh_patch` ← **edit here first**, `_patch_control_checks`, `patch_dimensions_mm` |
| `kicad_mcp/openems/mesh.py:43-52` | `thirds_offsets` / `add_edge` — the unused helper |
| `kicad_mcp/tests/test_openems_farfield.py` | the `xfail(strict=True)` test |
| `kicad_mcp/openems/ports.py` | `ANTENNA_BC` and the BC constants |
| `~/opt/openEMS/share/openEMS/matlab/Tutorials/Simple_Patch_Antenna.m` | upstream known-good construction (MATLAB; the Python bindings ship no tutorials) |

Related: SR-583 (this slice), SR-668 (`z_air_*`, graphic copper, keepouts),
SR-593 (single-pole Debye — blocks any *efficiency* claim on a lossy laminate,
not this control, which is deliberately lossless).
