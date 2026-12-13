# Antenna / openEMS — what to do next

**2026-07-31.** SR-583 is done: all three slices are on `main`. This is the
handoff for what comes after, written so the next session can pick an item and
start without re-deriving the landscape.

Read the three closeouts for detail; this doc is the map, not the territory.

| slice | PR | doc |
|---|---|---|
| A — far-field oracle + patch control | SR-726 | `openems_583_patch_control_closeout_2026-07-30.md` |
| B — IFA generator | SR-736 | `openems_583_ifa_generator_2026-07-31.md` |
| C — antenna keepout rules | SR-741 | `openems_583_antenna_keepout_rules_2026-07-31.md` |

⚠ `openems_583_patch_control_kickoff_2026-07-30.md` is also on `main` and its
**§4 leading hypothesis is refuted**. It is the historical record of a wrong
guess, not guidance. The closeout supersedes it.

---

## 1. Do this first: SR-727

**A number that ships in the codebase may be wrong, and the test that would
catch it has been red on an unmodified tree for an unknown length of time.**

`tests/test_openems_return_path.py::test_slot_degrades_and_bridge_recovers`
fails at `HEAD` with **no local edits** — confirmed at the merge-base, and
byte-identical across runs, so it is deterministic and not a flake.

What makes it urgent is not the red, it is the direction:

| | recorded by the SR-91 study (2026-07-13) | measured now |
|---|---|---|
| slot excess loss, worst in 2–10 GHz | **+24.19 dB** (slot much worse) | **−10.41 dB** (slot 10 dB *better*) |

A 34 dB swing that crosses zero. The slot board reads *better* than the solid
control, which is not a tolerance problem and not a degraded fixture — it is
the wrong sign.

**Why it matters beyond one red.** That study's number is quoted in shipped
code as the justification for a rule:

```python
# analysis/rf_rules.py
"reference_plane_continuity":
    "return-path slot study: 24 dB excess |S21| at 10 GHz over a "
    "reference-plane slot, bridge + stitch vias recover ~20 dB "
    "(design/openems_return_path_2026-07-13.md)",
```

`reference_plane_continuity` is a rule this repo ships, `add_return_path_vias`
is the fix it motivates, and SR-516's slot detector is built on the same framing.
If the A/B is inverted, all of that rests on a number nobody can currently
reproduce.

### Already excluded — don't re-run these

* **SR-651 graphic copper is not it.** All three fixtures
  (`return_path_solid/slot/bridged.kicad_pcb`) contain **zero** `gr_poly` /
  `gr_line`, so the change that made the exporter see graphics cannot have
  changed these models.
* **Region cropping is not invoked at the wrapper.** `return_path.run_two_port`
  passes no `region` to `simulate_ports`, so SR-91 B1's budget-guarded extraction
  is not cropping these boards from that level. ⚠ *Not* fully cleared: check
  whether `simulate_ports` crops or auto-stitches internally before dropping
  this line of enquiry — `SR-288 iteration 3` explicitly added "crop-edge same-net
  stitch vias close the severed return path", and a harness that stitches the
  return path is the one variable this fixture exists to control.

### The cheap decisive move

**Bisect.** 38 commits have touched `openems/` + `analysis/pdn.py` since the
study landed. The test runs in **130 s**, so a bisect over that range is ~6
steps ≈ 15 minutes of compute and it *names the commit* instead of arguing
about mechanisms.

Prime suspects to look at first if you would rather reason than bisect — all
from the `SR-288` series, all of which changed **meshing and pour treatment**,
which is precisely what these fixtures are made of:

* `ffea4455` — crop-edge same-net stitch vias,
* `2b7eda8a` — carve end-caps + pad launch lattice,
* `d31985d3` — CFL min-gap floor + corridor regrid,
* `cc220b02` — protected mesh lines / net-corridor lattice.

The study's own honesty note is the thing to hold onto while debugging:

> The **finite** slot is essential — a full-width gap is a *severed* plane, not
> a return-path discontinuity, and produces meaningless (passive-gain)
> S-params. Fixture geometry has to keep the reference a single connected
> conductor.

A change that alters how the plane's y-margins mesh, or that stitches across
the gap, converts the experiment into a different experiment. **Passive gain is
also exactly what a −10 dB "excess loss" looks like.**

### Do not

Relax the threshold. `−10.4` against `> 0.5` is a sign error; a tolerance
change would bury it and leave the shipped citation unsupported.

---

## 2. Ranked after that

| # | work | why | rough cost |
|---|---|---|---|
| **SR-712** | read zones' `filled_polygon`, not the outline | Removes the "coverage is an upper bound" caveat from `reference_plane_continuity` **and** from SR-583 slice C's `antenna_keepout_clear` pour term. It is the single limitation both rules inherit. ⚠ Every openEMS fixture moves; the asset tag's 2853-point fill would add ~8.5 k forced mesh lines per axis, so it needs a decimation story. | large |
| **SR-744** | meandered monopole, 868/915 MHz | Slice B's unbuilt second half. Tuner, detector, bandwidth reporting and emitter all transfer; only the meander parameterisation and its effect on the scaling law are new. Filed today. | medium |
| **SR-745** | footprint records the substrate it was drawn for | The *deeper* cause of the asset tag's 14 % error. Slice C checks keepout geometry and is structurally silent about the stackup. Filed today. | medium |
| **SR-593** | multi-pole Djordjevic dielectric loss | Every efficiency number slice A and B report is on a **lossless** substrate — an upper bound. Until this lands, η_rad must not be quoted as a real-board figure. | research |
| **SR-584** | chip antennas | SR-583's own caveat: *"for most products a Johanson/Molex part plus its vendor-specified keepout beats a synthesized trace antenna."* Slice C's rules already make a chip antenna's keepout checkable — that half is done. | medium |

`SR-583` itself can be closed: A, B and C all shipped. Its **DEFERRED** section
(pattern/efficiency optimisation loops, multi-band and diversity,
matching-network co-design against a measured feed impedance, enclosure and
human-body loading, measurement correlation) is genuinely research-grade and
should be re-filed if and when someone wants it, not carried as an open epic.

---

## 3. A cheap experiment that just became possible

The asset-tag verification left one question explicitly unresolved:

> Direction is what the thinner substrate predicts […] But this run does **not**
> apportion cause: the keepout geometry also deviates […] and the two effects
> are not separated here. That apportionment is now a cheap sweep (one arm
> ≈ 85 min).

**It is much cheaper than 85 min now.** Slice B's synthetic IFA rig solves in
**~2 minutes** (310 k cells), and it takes `h_mm` and `gnd_len_mm` as
independent parameters. So the mechanism question — *how much does substrate
thickness move an IFA's resonance, versus how much does moving the
counterpoise edge?* — can be swept in **under an hour** instead of a day, on a
rig whose scaling law is already validated.

That does not retro-diagnose that specific board (different geometry), and it
should not be written up as if it did. What it gives is the **sensitivity of
each factor for an IFA of that class**, which is what apportionment actually
needs, and it is the kind of number slice C's `overreach_tol_mm` default
(currently 0.5 mm, chosen conservatively rather than measured) should be
resting on.

---

## 4. Traps carried forward

Each of these cost real time in this arc. They are in `LIMITATIONS.md` too;
they are repeated here because they are the ones most likely to bite next.

* **A clean solve proves nothing** (SR-91, three times over now). Slice A lost an
  entire patch radiator to 2.9e-15 mm of mesh drift and returned a smooth
  pattern with a plausible 15–17 dB front-to-back **while radiating nothing**.
* **`argmin |S11|` is not a resonance detector when the antenna is unmatched** —
  it reported 3.395 GHz on a structure resonating at 2.560 GHz. But `Im(Z)=0`
  is wrong the *other* way once matched. Read **`f_res_from`**; a result from
  the fallback describes an antenna that does not work yet.
* **Negative `Prad` means inverted nf2ff normals, not weak radiation.** Check
  the phase centre is in **metres** (`farfield.MM_TO_M`) and cross-check by
  integrating the per-angle `P_rad`, which is computed independently.
* **`fdtd.Run(setup_only=True)` is the cheap probe.** Seconds, not minutes. It
  prints dropped primitives *and* the smallest timestep — the latter catches
  sliver cells before you spend a solve. Never run a full solve to ask whether
  the engine accepted your geometry.
* **A lumped port is not a probe you can drop anywhere.** Copper beyond the
  port is part of the circuit under test; in slice B an unterminated feed stub
  dragged Zin at resonance to 0.58 Ω on an antenna that was resonating 4.5 %
  from target.
* **Shared edges must be rounded once, in one place.** Two names for the same
  coordinate, 19 nm apart, produced a 92-cell sliver chain and a 5.6e-17 s
  timestep — the SR-288 class reached by a missing `round()`.
* **A pour outline is not its copper.** It spans the antenna whether or not a
  rule area stops the fill, so outline-based questions answer "yes" on good
  boards (SR-664, and the reason SR-712 matters).
* **More clearance is not safer for an antenna.** The ground plane is the
  counterpoise; over-clearing retunes it just as surely as crowding it.
* **openEMS source is on this box** at `~/openEMS-Project/openEMS/`,
  and the MATLAB tutorials at
  `~/opt/openEMS/share/openEMS/matlab/Tutorials/`. Read them instead
  of speculating — translating the upstream patch tutorial to Python as a
  control arm is what killed "openEMS can't do 2-D metal" in one run.

---

## 5. Entry points

| path | what |
|---|---|
| `kicad_mcp/openems/farfield.py` | the oracle: dipole + patch controls, `farfield_metrics`, `pattern_cut`, `_port_resonance` (the detector), `MM_TO_M` |
| `kicad_mcp/openems/ifa.py` | the generator: `ifa_dimensions_mm` (bracket), `simulate_ifa`, `tune_ifa`, `emit_ifa_board` |
| `kicad_mcp/openems/mesh.py` | `snap_lines_to`, `merge_close_lines`, `build_general_mesh` |
| `kicad_mcp/analysis/antenna_rules.py` | slice C's three rules + `antenna_keepout_report` |
| `kicad_mcp/analysis/rf_rules.py` | `check_rf_structure_layout`; `ALL_RULES` vs `RULES_WITH_ANTENNA` |
| MCP | `openems_antenna_selftest(control=dipole\|patch\|both)`, `openems_synthesize_ifa`, `check_rf_structure_layout_tool(antenna_ref=…)` |
| `experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna` | the real board every antenna rule was validated against |

Solver tier is opt-in: `pytest -m openems` (23 tests, ~24 min). ⚠ It contains
the SR-727 red — that one is pre-existing, not yours.
