# Verdict — return-path / reference-plane-slot openEMS validation (issue SR-91)

Status: **DONE 2026-07-13**, **RE-MEASURED 2026-07-31 (issue SR-727)**. The third
of SR-91's residual field validations (after NEXT/FEXT and the ac_pdn cavity).
Raw solver output: `kicad_mcp/examples/phase_7c_openems/fdtd_return_path_result.json`
(now the re-measurement).

> ⚠ **The magnitudes in the 2026-07-13 table below are superseded.** They came
> out of a MUR run whose late-time energy rises **+52.8 dB** — untrusted by the
> repo's own later-calibrated rule (`RISING_TAIL_MAX_DB = 18`, SR-288). The rig
> was repaired (PML_8, 200 k timesteps) and the A/B/C set re-solved; all three
> arms are now `health_verdict`-trusted and the slot arm reaches the −40 dB end
> criteria. **Direction and mechanism survived; the magnitude roughly halved:**
> slot excess at 10 GHz **24.19 → 14.51 dB**, bridge recovery **~20 → 12.1 dB**.
> Full diagnosis, bisect and rig comparison:
> `design/openems_727_return_path_divergence_2026-07-31.md`.

## Re-measured result (2026-07-31, PML_8, 200 k timesteps)

| freq | solid | slot | **slot excess** | bridged excess |
|-----:|------:|-----:|----------------:|---------------:|
| 1 GHz | −0.01 | −0.013 | 0.00 | −0.02 |
| 2 GHz | −0.01 | −0.048 | 0.04 | 0.02 |
| 4 GHz | −0.007 | −0.240 | 0.23 | 0.24 |
| 6 GHz | −0.016 | −0.607 | 0.59 | 0.30 |
| 8 GHz | −0.010 | −1.803 | 1.79 | 0.75 |
| 10 GHz | −0.018 | −14.531 | **14.51** | 2.39 |

Two things the repaired rig shows that the polluted one did not:

* the slotted plane has a **narrow ~3.3 GHz resonance** (slot S21 dips to
  −7…−9 dB in a single 160 MHz sample, neighbours ≈ −0.2 dB) — the old MUR run
  smeared it into a smooth −2.3…−3.0 dB. Its depth is not converged (it moves
  with integration length), so the gate grades the 10 GHz spot, not the
  band-worst.
* the recovery is 12.1 dB rather than ~20 dB, and the bridged board carries its
  own resonance near 3.5 GHz.

**2026-10-30 (SR-2287): that 3.5 GHz resonance needs ~475–576 k timesteps to ring
down** (three identical solves: 474 606, 576 147, 491 436. The engine checks energy on a
wall-clock cadence, so the crossing moves with box load). At 200 k the bridged
run stops `ringing` near −26 dB, and its S21 at 3.50–3.55 GHz carries +0.586 dB of truncation ripple. The old `[::13]`
serialisation stride stepped over it (+0.024 dB); SR-2197 removed the stride, and
the passivity check (bar 0.5 dB) went red. Re-grading one decayed solve's port
time series at each cut length gives the spike +0.62 dB at 190 k, under the bar
from ~256 k, and +0.096 dB once decayed. The test now gives the two slotted
boards a 1 M cap and requires `decayed`. The solid control keeps 200 k: given
600 k it does not decay at all (−35.4 dB, `rising` tail, still passive at
+0.05 dB).

The 2026-07-13 record follows, unedited, as the historical account.

## Question

`LIMITATIONS.md` flags "openEMS return-path field validation pending" for the
routing rule the analytic stack points at — *keep the trace over its reference
pour + stitch the return path at discontinuities* — which ships as
`authoring.return_path.add_return_path_vias`. Settle the physics with the oracle:

1. Does a **discontinuity in the reference plane** (a slot the signal trace
   crosses) measurably degrade signal transmission? By how much, vs frequency?
2. Does **stitching the return path across the slot** recover it?

Framing (per SR-91): openEMS is the ground-truth **anchor**, not an in-loop tool.

## Fixtures + method

`examples/phase_7c_openems/make_return_path.py` emits a deterministic **A/B/C**
set (40×20 mm, 0.2 mm FR4, a 0.3 mm ≈ 53 Ω F.Cu microstrip from x=5 to x=35):

- **solid** — control: one solid B.Cu GND reference plane.
- **slot** — a **finite** 1 mm vertical gap in B.Cu straddling the trace
  (x=20, y=5…15). *Finite* is load-bearing: a full-width slot would sever the
  plane into two isolated halves and float the two ports (an early full-width
  version gave unphysical +26 dB S21); here the plane stays one connected
  conductor via the y-margins, so the return current **detours around the slot
  ends** — the real discontinuity.
- **bridged** — the fix: the slot board + an F.Cu GND jumper across the gap
  beside the trace (y=8) + two GND stitch vias landing on the two B.Cu regions.
  The manual field analog of `add_return_path_vias` (which keys off *signal*
  vias this straight trace doesn't have).

**Method:** two vertical lumped ports (F.Cu→B.Cu) at the trace ends, drive P1,
extract `|S21|`, sweep to 10 GHz (n_freq 801, MUR). `openems/return_path.py`
holds the wrapper + `compare_insertion_loss` (excess loss vs the solid control).
Meshes 243k–352k cells, ~37–55 s/run on a quiet box.

## Result — slot degrades S21, the bridge recovers it (both PASS)

`|S21|` (dB), and excess loss vs the solid control:

| freq | solid | slot | **slot excess** | bridged excess |
|-----:|------:|-----:|----------------:|---------------:|
| 1 GHz | −0.01 | −0.12 | 0.11 | 0.02 |
| 2 GHz | −0.01 | −0.93 | 0.92 | 0.14 |
| 4 GHz | −0.03 | −3.33 | 3.30 | 0.78 |
| 6 GHz | −0.05 | −5.52 | 5.47 | 1.30 |
| 8 GHz | −0.07 | −9.77 | 9.70 | 2.48 |
| 10 GHz | −0.09 | −24.29 | **24.19** | 3.96 |

- **The reference-plane slot causes frequency-dependent insertion loss** that
  grows monotonically — 0.1 dB at 1 GHz to **24 dB at 10 GHz**. This is the
  return-current-detour signature: the detour adds series inductance whose
  impedance `ωL` rises with frequency, so the trace crossing the slot
  progressively fails to transmit. The solid control stays within 0.1 dB of
  lossless across the whole band. **Confirmed: a return-path discontinuity is a
  real, large, high-frequency signal-integrity defect** — the physics behind the
  routing rule.
- **The slot bridge recovers most of it.** With the F.Cu jumper + stitch vias,
  the excess loss collapses from 24.2 dB to **3.96 dB at 10 GHz — a ~20 dB
  worst-case recovery** — because the return current now has a short path across
  the gap instead of detouring around the slot ends. **Confirmed: stitching the
  return path across a plane discontinuity is effective**, validating the fix
  `add_return_path_vias` mechanizes.

This is now a reproducible nightly gate (`test_slot_degrades_and_bridge_recovers`,
`-m openems`): slot excess > 0.5 dB and bridged excess < slot excess.

## Takeaways / honesty

- The **finite** slot is essential — a full-width gap is a *severed* plane, not a
  return-path discontinuity, and produces meaningless (passive-gain) S-params.
  Fixture geometry has to keep the reference a single connected conductor.
- The magnitudes are geometry-specific (slot length, trace-to-margin distance,
  bridge proximity) and are a *demonstration*, not a calibrated model — the
  deliverable is the validated **direction + order of magnitude** and the fix's
  efficacy, not a transfer function. openEMS stays the anchor; nothing here is
  wired into the router or the analytic SI stack.
- The bridge here is a hand-placed field analog; validating the exact
  `add_return_path_vias` code path (companion GND via beside a *signal via* at a
  layer change) is the natural next fixture.

## Scope / follow-ons

- Layer-change fixture that exercises `add_return_path_vias` directly (signal via
  + companion GND via), vs an unstitched control.
- Slot-length / bridge-distance sweep to map the loss vs geometry.
- Real-board (solar_charger) return-path extraction — bare fixture only here.
