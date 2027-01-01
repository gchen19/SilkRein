"""Near-field → far-field (nf2ff) antenna oracle — issue SR-583 slice A.

Everything upstream of this module is built to make copper that **does not**
radiate: controlled-impedance feeds, continuous reference planes, via fences,
crosstalk clearances. An antenna inverts every one of those goals, and none of
the existing verdicts transfer — an S11 dip proves the structure absorbs power,
not that it re-radiates it. A resistor absorbs beautifully.

So the observable has to be the far field itself: directivity, gain, radiation
efficiency, and the pattern. That is what :func:`CreateNF2FFBox` +
``nf2ff.CalcNF2FF`` provide, and what this module turns into numbers.

**The defaults everywhere else in this package are wrong for a radiator, on
purpose.** Three in particular, all of which fail *silently* — they produce a
plausible number rather than an error:

* **Boundaries.** ``simulate_ports`` defaults to ``MUR`` (1st-order absorbing),
  which is stable and cheap for a transmission line whose energy leaves through
  the ports. A radiator sends energy into every face at every angle, and MUR
  reflects a few percent of it back. Use ``PML_8`` on all six faces
  (:data:`ANTENNA_BC`).
* **Air margin.** The 5 mm default is 0.04 λ at 2.45 GHz. The NF2FF surface has
  to sit in the *radiating* near field, not the reactive one, or the equivalence
  principle it rests on does not apply — and the answer is wrong without being
  suspicious. :func:`min_air_margin_mm` derives λ₀/4 from the frequency.
  ``air_margin_mm`` only ever controlled x/y; z needs ``z_air_above_mm`` /
  ``z_air_below_mm`` too (SR-668), whose defaults are a guided-line box (at least 6 mm
  each side since #103), far inside the reactive near field.
* **End criteria.** A resonant antenna rings down slowly. ``1e-4`` truncates
  into the tail and biases every frequency-domain quantity; ``1e-5`` with a
  generous timestep budget is the floor.

**Acceptance is a known-answer control, not a plausible plot.** The SR-91 lesson
— a clean engine exit with no peaks proves nothing — applies with more force
here, because a far-field pattern always *looks* like something.

* :func:`simulate_dipole_farfield` — **PASSES.** A thin half-wave dipole in free
  space is 2.15 dBi with a figure-8 pattern, from theory, no fitted constants.
  MEASURED 2.06 dBi (−0.09 dB), nulls at −172 dB along the wire, η_rad 0.979,
  and an E-plane cut matching ``cos(π/2·cosθ)/sinθ`` to within 0.06 dB at every
  sampled angle. This validates the nf2ff machinery.
* :func:`simulate_patch_farfield` — **PASSES.** A probe-fed rectangular patch on
  Rogers 5880 adds everything a dipole lacks: a dielectric, a finite ground
  plane, and a vertical feed through the board.

So the oracle is now validated on a bare radiator in vacuum **and** on a
grounded, substrate-loaded one — the configuration every PCB antenna actually
is. Slice B (an IFA generator) has its foundation.

**Both bugs the patch control caught were invisible in the pattern**, which is
the argument for known-answer controls over inspection:

1. A femtometre of mesh drift dropped the radiator entirely
   (:func:`~.mesh.snap_lines_to`). The engine said so once, in one line, then
   ran clean.
2. The phase centre was passed in mm to a **metres** parameter
   (:data:`MM_TO_M`), inverting all six recording-surface normals, negating
   ``Prad`` and making directivity ``-inf``.

With bug 1 alone the rig returned a smooth pattern with a plausible 15-17 dB
front-to-back while radiating nothing. With bug 2 alone it returned a *correct*
pattern shape — broadside peak, 26 dB front-to-back, sensible cuts — attached
to a negative radiated power. Neither is caught by looking at a plot.
"""
from __future__ import annotations

import math
from pathlib import Path

import numpy as np

from .ifa_coverage import band_coverage
from .workdir import manages_sim_workdir

__all__ = [
    "ANTENNA_BC",
    "C0_MM_PER_S",
    "DIPOLE_DIRECTIVITY_DBI",
    "MM_TO_M",
    "PATCH_DIRECTIVITY_DBI_RANGE",
    "antenna_defaults_check",
    "farfield_metrics",
    "lambda0_mm",
    "min_air_margin_mm",
    "patch_dimensions_mm",
    "pattern_cut",
    "simulate_dipole_farfield",
    "simulate_patch_farfield",
    "total_efficiency",
]

#: Speed of light in mm/s — the package works in mm throughout.
C0_MM_PER_S = 299792458.0e3

#: mm → m. The one place this package is *not* in mm is ``CalcNF2FF``'s
#: ``center=`` (the phase centre), which is in **metres** like the field dumps
#: it reads. Getting that wrong is not a scaling error you can spot in the
#: output — ``nf2ff_calc.cpp`` picks each recording face's *outward normal* by
#: ``lines[ny][0] >= m_centerCoord[ny]``, so a centre outside the domain flips
#: all six normals, the equivalent currents are built inward, and ``Prad`` comes
#: back **negated**. MEASURED (SR-583): ``center=[0, 0, 0.7875]`` for a 1.575 mm
#: substrate put the phase centre 787.5 mm away, giving Prad −3.45e-25 and
#: directivity −inf; the same recorded fields with the metre value give
#: +3.60e-25 and **+7.96 dBi**. The pattern *shape* is unharmed either way —
#: the error is uniform across angles — which is why this survived a
#: front-to-back check, a broadside check, and an eyeball of the cuts.
MM_TO_M = 1e-3

#: PML_8 on all six faces. Not ``OPEN_BC_PML`` from :mod:`.ports` by import,
#: because that constant is shared with the non-radiating board recipe and this
#: one must not silently follow a change made for those.
ANTENNA_BC: tuple[str, ...] = ("PML_8",) * 6

#: Directivity of an ideal half-wave dipole: D = 1.643 ⇒ 2.15 dBi. Textbook,
#: no fitted constant — which is exactly why it is the acceptance control.
DIPOLE_DIRECTIVITY_DBI = 2.15

#: Fraction of a free-space wavelength the NF2FF surface must stand off the
#: radiator. λ/4 is the conventional reactive-near-field boundary for a small
#: antenna; below it the equivalence principle degrades quietly.
DEFAULT_AIR_MARGIN_FRACTION = 0.25


def lambda0_mm(f_hz: float) -> float:
    """Free-space wavelength (mm) at ``f_hz``."""
    if f_hz <= 0:
        msg = "f_hz must be > 0"
        raise ValueError(msg)
    return C0_MM_PER_S / f_hz


#: PML depth in cells. ``PML_8`` is literally 8 cells thick, and openEMS places
#: the NF2FF recording surface just inside it.
PML_CELLS = 8

#: Cells of clear air demanded between the outermost copper and the start of
#: the PML. The NF2FF surface lands in this gap; with zero standoff it coincides
#: with metal and the surface integral is over a conductor, not free space.
NF2FF_STANDOFF_CELLS = 2


def min_air_margin_mm(
    f_hz: float,
    fraction: float = DEFAULT_AIR_MARGIN_FRACTION,
    *,
    resolution_mm: float | None = None,
    pml_cells: int = PML_CELLS,
    standoff_cells: int = NF2FF_STANDOFF_CELLS,
) -> float:
    """Smallest usable air margin (mm) — the **larger** of two independent
    requirements, which is not what the physics rule alone would tell you.

    1. **Wavelength.** ``fraction · λ₀`` (default λ₀/4) keeps the NF2FF surface
       out of the reactive near field.
    2. **Mesh.** ``(pml_cells + standoff_cells) · resolution_mm`` keeps the
       outermost copper out of the PML.

    MEASURED, and the reason this takes ``resolution_mm`` at all: at λ/30 the
    λ/4 margin is **7.5 cells while PML_8 is 8** — the structure ends up inside
    the absorber. A patch run that way returned a *negative* radiated power and
    a directivity of −inf, because the NF2FF surface integral was taken over
    metal. Requirement 1 alone is therefore not sufficient, and the failure is
    silent enough to pass a plausibility check: the pattern still had a
    believable 17 dB front-to-back.

    The two coincide at ``lambda_frac == 4·(pml_cells + standoff_cells)`` — 40
    for the defaults. Coarser than that and the mesh term dominates; finer and
    the wavelength term does. Omit ``resolution_mm`` to get requirement 1 only,
    which is the old behaviour and is safe only when you have checked the cells
    yourself.
    """
    lam_term = fraction * lambda0_mm(f_hz)
    if resolution_mm is None or resolution_mm <= 0:
        return lam_term
    return max(lam_term, (pml_cells + standoff_cells) * resolution_mm)


def antenna_defaults_check(
    f0_hz: float,
    *,
    air_margin_mm: float,
    boundary: str,
    z_air_above_mm: float | None = None,
    z_air_below_mm: float | None = None,
    end_criteria: float | None = None,
    resolution_mm: float | None = None,
    fraction: float = DEFAULT_AIR_MARGIN_FRACTION,
) -> dict:
    """Grade a proposed antenna setup against the three silent-failure modes.

    Pure math, no solver — call it *before* spending a run. Returns
    ``{ok, lambda0_mm, required_margin_mm, problems, warnings}``; ``ok`` is
    False when a setting would invalidate the far field rather than merely
    degrade it.

    The z margins are checked separately from ``air_margin_mm`` because that
    argument has never controlled z (:func:`~.mesh.build_general_mesh` takes its
    own ``z_air_above_mm`` / ``z_air_below_mm``, added in SR-668). A caller who
    sets ``air_margin_mm=40`` and stops there gets a box that is 40 mm wide in
    x/y and ~5 mm tall — the failure this check exists to name.
    """
    lam = lambda0_mm(f0_hz)
    need = min_air_margin_mm(f0_hz, fraction, resolution_mm=resolution_mm)
    problems: list[str] = []
    warnings: list[str] = []
    if resolution_mm is None:
        warnings.append(
            "resolution_mm not given — only the lambda/4 requirement is "
            "checked. The PML_8 absorber is 8 CELLS deep, so at a coarse mesh "
            "lambda/4 can be thinner than the PML and the copper ends up "
            "inside it (measured: negative radiated power at lambda/30)")

    if not str(boundary).upper().startswith("PML"):
        problems.append(
            f"boundary={boundary!r} — a radiator needs PML_8 on all six faces; "
            f"MUR reflects a few percent of every obliquely-incident wave back "
            f"into the domain and there is no symptom in the result")
    if air_margin_mm < need:
        why = (f"lambda0/{1/fraction:g}" if resolution_mm is None else
               f"max(lambda0/{1/fraction:g}, "
               f"{PML_CELLS + NF2FF_STANDOFF_CELLS} cells)")
        problems.append(
            f"air_margin_mm={air_margin_mm:g} is below {why} = {need:.1f} mm "
            f"at {f0_hz/1e9:.3g} GHz — the NF2FF surface would sit in the "
            f"reactive near field, or inside the PML")
    for label, val in (("z_air_above_mm", z_air_above_mm),
                       ("z_air_below_mm", z_air_below_mm)):
        if val is None:
            problems.append(
                f"{label} not set — air_margin_mm controls x/y ONLY, so z "
                f"keeps its transmission-line default (at least 6 mm each "
                f"side); set it to >= {need:.1f} mm")
        elif val < need:
            problems.append(
                f"{label}={val:g} is below {need:.1f} mm")
    if end_criteria is not None and end_criteria > 1e-5:
        warnings.append(
            f"end_criteria={end_criteria:g} — a resonant antenna rings down "
            f"slowly; 1e-5 or tighter, or the run truncates into the tail and "
            f"biases every frequency-domain quantity")
    return {
        "ok": not problems,
        "lambda0_mm": round(lam, 3),
        "required_margin_mm": round(need, 3),
        "margin_cells": (None if not resolution_mm
                         else round(air_margin_mm / resolution_mm, 2)),
        "pml_cells": PML_CELLS,
        "settings_checked": ["boundary", "air_margin_mm", "z_air_above_mm", "z_air_below_mm",
                             *(["end_criteria"] if end_criteria is not None else [])],
        "problems": problems,
        "warnings": warnings,
    }


def port_terms_at(port, path: str, f_hz: float) -> tuple:
    """``(|S11| linear, P_incident W)`` at ONE frequency (issue SR-1183).

    The two port terms :func:`farfield_metrics` needs to turn a pattern into an
    efficiency. :func:`_port_resonance` already returns them **at f0**, which is
    the right pair only when the antenna actually resonates there; evaluating a
    far field at f_res while dividing by f0's accepted power mixes two
    operating points and the error lands squarely on ``radiation_efficiency``.

    Post-processing only — ``CalcPort`` re-reads the recorded port dumps, no
    solve. ⚠ It also *overwrites* the port's cached arrays, so call this after
    anything that still wants the band sweep.
    """
    f = np.atleast_1d(float(f_hz))
    port.CalcPort(path, f, ref_impedance=50.0)
    s11 = float(np.abs(port.uf_ref / port.uf_inc)[0])
    p_inc = float(np.real(0.5 * port.uf_inc * np.conj(port.if_inc))[0])
    return s11, p_inc


def total_efficiency(eta_rad: float | None,
                     s11_lin: float | None) -> float | None:
    """η_total = η_rad · (1 − |Γ|²), the TOTAL (realised) efficiency (SR-2504).

    ``radiation_efficiency`` is P_rad / P_**accepted**: reflected power never
    enters it, so a detuned antenna keeps its matched twin's η_rad (SR-2412
    measured 0.864 at |S11| −3.3 dB against 0.890 matched). The number a
    datasheet or a chamber quotes is usually this one — P_rad / P_**offered**
    — which the reflection does reach: that detuned arm is 0.46.

    ``s11_lin`` must be |Γ| at the SAME frequency as the pattern η_rad came
    from (SR-1183) and against the reference impedance the solve's S11 used
    (50 Ω everywhere in this package). ``None`` when either term is ``None``.
    A negative η_rad (a broken rig, SR-583) is passed through, not clipped — the
    sign is the diagnostic.
    """
    if eta_rad is None or s11_lin is None:
        return None
    return float(eta_rad) * max(0.0, 1.0 - float(s11_lin) ** 2)


def farfield_metrics(
    res,
    *,
    freq_index: int = 0,
    p_incident_w: float | None = None,
    s11_lin: float | None = None,
) -> dict:
    """Turn an ``nf2ff_results`` into the numbers an antenna is judged by.

    ``res`` is what ``nf2ff.CalcNF2FF`` returns. Reads ``Dmax``, ``Prad`` and
    the ``E_norm`` pattern at ``freq_index``.

    The efficiency chain is reported term by term rather than as one "gain",
    because the three terms fail for different reasons and collapsing them
    hides which one is wrong:

    * ``directivity_dbi`` — pattern shape alone. A perfectly-matched antenna
      that dissipates all its power in copper still has full directivity.
    * ``radiation_efficiency`` — ``Prad / P_accepted``: how much of the power
      that *entered* the antenna left as radiation rather than heat. Needs
      ``p_incident_w`` and ``s11_lin``.
    * ``mismatch_efficiency`` — ``1 − |S11|²``: how much offered power entered
      at all. Needs ``s11_lin``.
    * ``total_efficiency`` — ``radiation_efficiency × mismatch_efficiency``
      = ``Prad / P_offered`` (SR-2504). ``radiation_efficiency`` EXCLUDES
      mismatch by definition; this is the one to compare with a datasheet's
      or a chamber's "efficiency".
    * ``realized_gain_dbi`` — directivity × both efficiencies, i.e. what a link
      budget actually sees.

    Omit the port terms and you get directivity and the pattern only, with the
    efficiency fields ``None`` — honest, and the common case when the port data
    is not to hand. Never substitute directivity for gain: on a lossy or
    mismatched antenna they differ by many dB, always in the flattering
    direction.

    ``front_to_back_db`` compares the peak against the antipodal direction
    (θ → π−θ, φ → φ+π), the standard definition.
    """
    dmax = float(np.asarray(res.Dmax).ravel()[freq_index])
    prad = float(np.asarray(res.Prad).ravel()[freq_index])
    e = np.asarray(res.E_norm[freq_index])          # (theta, phi)
    theta = np.asarray(res.theta, dtype=float)
    phi = np.asarray(res.phi, dtype=float)

    it, ip = np.unravel_index(int(np.argmax(e)), e.shape)
    # Antipode of the peak: theta -> pi - theta, phi -> phi + pi.
    jt = int(np.argmin(np.abs(theta - (math.pi - theta[it]))))
    jp = int(np.argmin(np.abs(
        ((phi - (phi[ip] + math.pi)) + math.pi) % (2 * math.pi) - math.pi)))
    peak, back = float(e[it, ip]), float(e[jt, jp])

    directivity_dbi = 10.0 * math.log10(dmax) if dmax > 0 else float("-inf")
    eta_rad = eta_mis = realized = None
    if p_incident_w is not None and s11_lin is not None and p_incident_w > 0:
        eta_mis = max(0.0, 1.0 - float(s11_lin) ** 2)
        p_acc = p_incident_w * eta_mis
        eta_rad = (prad / p_acc) if p_acc > 0 else None
        if eta_rad is not None and eta_rad > 0:
            realized = directivity_dbi + 10.0 * math.log10(eta_rad * eta_mis)

    return {
        "freq_hz": float(np.asarray(res.freq).ravel()[freq_index]),
        "directivity_dbi": round(directivity_dbi, 3),
        "directivity_lin": round(dmax, 5),
        "radiated_power_w": prad,
        "radiation_efficiency": (None if eta_rad is None
                                 else round(eta_rad, 5)),
        "mismatch_efficiency": (None if eta_mis is None
                                else round(eta_mis, 5)),
        "total_efficiency": (None if eta_rad is None
                             else round(total_efficiency(eta_rad, s11_lin), 5)),
        "realized_gain_dbi": (None if realized is None else round(realized, 3)),
        "peak_theta_deg": round(math.degrees(float(theta[it])), 2),
        "peak_phi_deg": round(math.degrees(float(phi[ip])), 2),
        "front_to_back_db": (round(20.0 * math.log10(peak / back), 2)
                             if back > 0 else None),
    }


def pattern_cut(res, *, freq_index: int = 0, phi_deg: float = 0.0,
                normalize: bool = True) -> dict:
    """A single φ-plane cut of the far-field pattern, in dB vs θ.

    ``normalize`` reports dB relative to the cut's own peak (pattern shape);
    otherwise raw ``|E|`` in dB. Returns
    ``{phi_deg, theta_deg: [...], amplitude_db: [...]}``.
    """
    e = np.asarray(res.E_norm[freq_index])
    phi = np.asarray(res.phi, dtype=float)
    ip = int(np.argmin(np.abs(phi - math.radians(phi_deg))))
    cut = e[:, ip]
    ref = float(np.max(cut)) if normalize else 1.0
    ref = ref if ref > 0 else 1.0
    with np.errstate(divide="ignore"):
        db = 20.0 * np.log10(np.maximum(cut / ref, 1e-12))
    return {
        "phi_deg": round(math.degrees(float(phi[ip])), 2),
        "theta_deg": [round(math.degrees(float(t)), 2)
                      for t in np.asarray(res.theta, dtype=float)],
        "amplitude_db": [round(float(v), 3) for v in db],
        "normalized": bool(normalize),
    }


@manages_sim_workdir("kicad_mcp_dipole_")
def simulate_dipole_farfield(
    *,
    f0_hz: float = 1e9,
    length_frac: float = 0.47,
    wire_radius_mm: float | None = None,
    lambda_frac: int = 40,
    air_margin_frac: float = DEFAULT_AIR_MARGIN_FRACTION,
    end_criteria: float = 1e-5,
    nr_timesteps: int = 60000,
    n_theta: int = 91,
    n_phi: int = 73,
    sim_dir: str | None = None,
    verbose: int = 0,
) -> dict:
    """**The acceptance control**: a thin centre-fed dipole in free space.

    A half-wave dipole is the one antenna whose answer is known without a
    solver, a fit, or a reference simulation: **2.15 dBi**, a figure-8 pattern
    with nulls along the wire, and (being PEC in vacuum) essentially 100 %
    radiation efficiency. Every fitted or measured number this package will ever
    quote for a real radiator rests on this rig reproducing it.

    Deliberately **not** built through the KiCad exporter. The exporter is the
    other half of the antenna problem (SR-651/SR-662 both landed there), so routing
    the control through it would mean a failure could be the nf2ff machinery or
    the geometry export, and the control could not discriminate. Here the
    geometry is four numbers.

    ``length_frac`` is the dipole length in free-space wavelengths — 0.47 rather
    than 0.5 because a finite-thickness dipole resonates a few percent short.
    Directivity is insensitive to this; the input impedance is not.

    Returns ``{ok, metrics, e_plane, h_plane, control, setup, engine_health,
    sim_path}`` or ``{ok: False, error}``. ``control`` grades the run against
    the textbook answer — read it before anything else.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    try:
        from CSXCAD import ContinuousStructure
        from openEMS import openEMS
    except ImportError as exc:                       # pragma: no cover
        return {"ok": False, "error": f"openEMS bindings unavailable: {exc}"}

    from .health import run_engine_logged

    lam = lambda0_mm(f0_hz)
    length = length_frac * lam
    res = lam / float(lambda_frac)
    radius = wire_radius_mm if wire_radius_mm is not None else lam / 400.0
    margin = min_air_margin_mm(f0_hz, air_margin_frac, resolution_mm=res)

    fdtd = openEMS(NrTS=nr_timesteps, EndCriteria=end_criteria)
    fdtd.SetGaussExcite(f0_hz, f0_hz * 0.8)
    fdtd.SetBoundaryCond(list(ANTENNA_BC))
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    # Two PEC arms with a one-cell feed gap at the origin; the lumped port
    # bridges the gap. Feed gap = one cell so the port is not itself a
    # radiating structure of appreciable size.
    gap = res
    half = 0.5 * length
    metal = csx.AddMetal("dipole")
    metal.AddBox([-radius, -radius, gap / 2.0], [radius, radius, half],
                 priority=10)
    metal.AddBox([-radius, -radius, -half], [radius, radius, -gap / 2.0],
                 priority=10)

    port = fdtd.AddLumpedPort(1, 50.0,
                              [-radius, -radius, -gap / 2.0],
                              [radius, radius, gap / 2.0],
                              "z", 1.0, priority=5)

    # Mesh: fine through the feed gap and along the wire, coarse out to the
    # PML. The gap lines are forced — SmoothMeshLines would otherwise step
    # straight over a one-cell feature and the port would span no cell.
    for ax in ("x", "y"):
        mesh.AddLine(ax, [-radius, 0.0, radius])
        mesh.AddLine(ax, [-margin, margin])
        mesh.SmoothMeshLines(ax, res, 1.4)
    mesh.AddLine("z", [-half, -gap / 2.0, 0.0, gap / 2.0, half])
    mesh.SmoothMeshLines("z", res / 2.0, 1.3)
    mesh.AddLine("z", [-half - margin, half + margin])
    mesh.SmoothMeshLines("z", res, 1.4)

    # Must come after the grid and the boundaries are final: CreateNF2FFBox
    # reads both to place the recording surface inside the PML.
    nf2ff = fdtd.CreateNF2FFBox()

    path = sim_dir                    # owned by @manages_sim_workdir (SR-867)
    engine_health = run_engine_logged(
        fdtd, path, end_criteria=end_criteria, nr_timesteps=nr_timesteps,
        verbose=verbose)

    freq = np.array([f0_hz])
    port.CalcPort(path, freq, ref_impedance=50.0)
    s11 = float(np.abs(port.uf_ref / port.uf_inc)[0])
    p_inc = float(np.real(0.5 * port.uf_inc * np.conj(port.if_inc))[0])

    theta = np.linspace(0.0, 180.0, n_theta)
    phi = np.linspace(0.0, 360.0, n_phi)
    # The dipole is centred on the origin, so its phase centre is 0 in any
    # unit — which is exactly why this control stayed green while the patch's
    # non-zero centre was silently 1000x too large (see :data:`MM_TO_M`).
    ff = nf2ff.CalcNF2FF(path, freq, theta, phi, center=[0.0, 0.0, 0.0],
                         verbose=verbose)

    metrics = farfield_metrics(ff, freq_index=0, p_incident_w=p_inc,
                               s11_lin=s11)
    e_plane = pattern_cut(ff, freq_index=0, phi_deg=0.0)
    h_plane = pattern_cut(ff, freq_index=0, phi_deg=90.0)

    # The control. Directivity is the assertion; the pattern nulls are the
    # corroboration — a rig that got 2.15 dBi with an isotropic pattern would
    # be broken in a way the scalar alone cannot see.
    d_err = metrics["directivity_dbi"] - DIPOLE_DIRECTIVITY_DBI
    null_db = min(e_plane["amplitude_db"][0], e_plane["amplitude_db"][-1])
    broadside = e_plane["amplitude_db"][n_theta // 2]
    checks = [
        {"name": "directivity_2p15_dbi",
         "pass": abs(d_err) <= 0.5,
         "detail": (f"{metrics['directivity_dbi']:.2f} dBi vs textbook "
                    f"{DIPOLE_DIRECTIVITY_DBI} (err {d_err:+.2f} dB, "
                    f"tol +/-0.5)")},
        {"name": "figure_8_nulls_along_wire",
         "pass": null_db <= -15.0,
         "detail": f"end-fire (theta=0/180) {null_db:.1f} dB vs peak (need <= -15)"},
        {"name": "broadside_is_the_peak",
         "pass": broadside >= -0.5,
         "detail": f"theta=90 is {broadside:.2f} dB below peak (need >= -0.5)"},
        {"name": "radiation_efficiency_near_unity",
         "pass": (metrics["radiation_efficiency"] is not None
                  and 0.80 <= metrics["radiation_efficiency"] <= 1.20),
         "detail": (f"eta_rad = {metrics['radiation_efficiency']} "
                    f"(PEC in vacuum ⇒ ~1.0; tol 0.8-1.2 for port/mesh "
                    f"discretisation)")},
    ]
    from .run_health import run_health_check  # #257: graded run first
    checks.insert(0, run_health_check({"engine_health": engine_health,
                                       "s11_lin": s11}))
    return {
        "ok": True,
        "control": {"passed": all(c["pass"] for c in checks),
                    "checks": checks},
        "metrics": metrics,
        "e_plane": e_plane,
        "h_plane": h_plane,
        "s11_lin": round(s11, 5),
        "setup": {
            "f0_hz": f0_hz, "lambda0_mm": round(lam, 3),
            "length_mm": round(length, 3), "length_frac": length_frac,
            "wire_radius_mm": round(radius, 4),
            "resolution_mm": round(res, 4), "air_margin_mm": round(margin, 3),
            "boundary": list(ANTENNA_BC),
            "cells": int(np.prod([len(mesh.GetLines(a)) for a in "xyz"])),
        },
        "engine_health": engine_health,
        "sim_path": str(Path(path)),
    }


#: Directivity band a textbook rectangular half-wave patch over a finite ground
#: plane occupies. Wider than the dipole's ±0.5 dB because, unlike the dipole,
#: this is not a closed-form answer — 6-8 dBi is the range the standard
#: cavity-model patch spans over sensible substrate and ground-plane choices.
PATCH_DIRECTIVITY_DBI_RANGE = (6.0, 8.5)


def patch_dimensions_mm(f0_hz: float, eps_r: float, h_mm: float) -> dict:
    """Cavity-model dimensions of a rectangular half-wave microstrip patch.

    The standard Balanis synthesis: width from the half-wave-in-the-average-
    medium condition, effective permittivity from the Hammerstad form, and the
    fringing extension ``dL`` that makes the patch electrically longer than it
    is physically.

    ``inset_mm`` is the probe offset from the patch centre that transforms the
    (high) radiating-edge resistance to 50 Ω, from
    ``R(y) = R_edge·cos²(π·y/L)``. It is a starting point, not a match: the
    cavity model does not know about the probe's own inductance, so expect to
    tune it if S11 matters. Directivity — the thing the acceptance control
    asserts — is insensitive to it.

    Returns ``{width_mm, length_mm, eps_eff, delta_l_mm, inset_mm}``. Pure math.
    """
    if f0_hz <= 0 or eps_r < 1.0 or h_mm <= 0:
        msg = "need f0_hz > 0, eps_r >= 1, h_mm > 0"
        raise ValueError(msg)
    lam0 = lambda0_mm(f0_hz)
    w = (lam0 / 2.0) * math.sqrt(2.0 / (eps_r + 1.0))
    eps_eff = ((eps_r + 1.0) / 2.0
               + (eps_r - 1.0) / 2.0 * (1.0 + 12.0 * h_mm / w) ** -0.5)
    w_h = w / h_mm
    dl = (0.412 * h_mm * (eps_eff + 0.3) * (w_h + 0.264)
          / ((eps_eff - 0.258) * (w_h + 0.8)))
    length = lam0 / (2.0 * math.sqrt(eps_eff)) - 2.0 * dl
    # cos^2(pi y / L) = 50 / R_edge, with R_edge ~ 240 ohm for a half-wave patch.
    inset = length / math.pi * math.acos(math.sqrt(50.0 / 240.0))
    return {"width_mm": round(w, 4), "length_mm": round(length, 4),
            "eps_eff": round(eps_eff, 4), "delta_l_mm": round(dl, 4),
            "inset_mm": round(inset, 4)}


def _mesh_patch(mesh, *, res: float, margin: float, h_mm: float, w: float,
                length: float, gnd_x: float, gnd_y: float, y_feed: float,
                fw: float) -> None:
    """Grid for the patch rig: fine over the copper, graded out to the PML.

    BOTH port edges are forced on BOTH in-plane axes. A lumped port whose box
    does not land on grid lines is silently degenerate — it reads |S11| ~ 1 with
    no error, which is indistinguishable from an antenna that simply does not
    resonate, and cost a full debugging pass to rule out here.

    **Every line the 2-D copper sits on is then snapped back to its exact
    coordinate** (:func:`~.mesh.snap_lines_to`). ``SmoothMeshLines`` returns a
    line it was given at ``z = 1.575`` as ``1.5750000000000028``, and CSXCAD's
    inside-test is exact, so that femtometre is the difference between a patch
    and no patch — see the function's docstring for the measurement. Snapping
    after *both* smoothing passes is the point; doing it earlier accomplishes
    nothing, because the second pass reintroduces the drift.
    """
    from .mesh import snap_lines_to

    for ax, lo, hi in (("x", -gnd_x, gnd_x), ("y", -gnd_y, gnd_y)):
        edges = ([-w / 2.0, w / 2.0, -fw, fw] if ax == "x"
                 else [-length / 2.0, length / 2.0, y_feed - fw, y_feed + fw])
        mesh.AddLine(ax, [*edges, lo, hi])
        mesh.SmoothMeshLines(ax, res / 2.0, 1.3)
        mesh.AddLine(ax, [lo - margin, hi + margin])
        mesh.SmoothMeshLines(ax, res, 1.4)
        snap_lines_to(mesh, ax, [*edges, lo, hi])
    # z: several lines through the substrate (the patch's whole cavity lives in
    # there), then coarse air above and below.
    mesh.AddLine("z", list(np.linspace(0.0, h_mm, 5)))
    mesh.AddLine("z", [-margin, h_mm + margin])
    mesh.SmoothMeshLines("z", res, 1.4)
    # The one that actually bit: the patch plane. The ground plane at z=0 is
    # the same kind of 2-D sheet and survived only because 0.0 accumulates
    # exactly — snap both rather than rely on that.
    snap_lines_to(mesh, "z", [0.0, h_mm])


#: The two ways a one-port antenna can resonate, named by the slope of Im(Z)
#: through zero. Which one the antenna RADIATES on is a property of the feed,
#: not of the sweep — see ``_port_resonance``'s ``mode`` and issue SR-1046.
RESONANCE_MODES = ("series", "anti")


def _check_resonance_mode(mode: str) -> None:
    if mode not in RESONANCE_MODES:
        msg = (f"mode={mode!r}: expected one of {RESONANCE_MODES} (the mode "
               f"the feed radiates on — 'series' for an IFA/monopole/dipole, "
               f"'anti' for a patch)")
        raise ValueError(msg)


#: An interior |S11| local minimum must stand this far (dB) below the lower
#: of its two shoulders to count as a feature at all. FDTD ripple on a
#: converged run is < 0.2 dB; a 2.5 Ω series resonance on a 50 Ω port — the
#: shallowest real mode measured on the SR-744/SR-837 rig — is a 0.87 dB dip.
#: This is a ripple floor, NOT a match threshold: it decides what is a
#: candidate, never which candidate is the resonance.
_DIP_PROMINENCE_DB = 0.5


#: |S11| at or below this (dB) is a match the antenna radiates on, so the dip
#: IS the resonance; shallower, only Im(Z) = 0 means anything. Shared by the
#: tuner (:func:`_port_resonance`) and the antenna gate (#359).
REAL_DIP_DB = -6.0


def _im_z_crossings(band, re_z, im_z) -> list:
    """Im(Z) sign changes, linearly interpolated, with ``Re(Z) > 0``.

    A crossing with ``Re(Z) < 0`` is numerical, not a mode. ``kind`` is the
    slope test — ``series`` rises through zero (capacitive → inductive),
    ``anti`` falls — and it is exact, so there is no threshold on R to argue
    about (SR-836).
    """
    out = []
    for i in range(len(im_z) - 1):
        if im_z[i] == 0.0 or im_z[i] * im_z[i + 1] < 0.0:
            t = (0.0 - im_z[i]) / (im_z[i + 1] - im_z[i]) if im_z[i] else 0.0
            f_c = float(band[i] + t * (band[i + 1] - band[i]))
            r_c = float(re_z[i] + t * (re_z[i + 1] - re_z[i]))
            if r_c > 0.0:
                out.append({
                    "f_hz": f_c, "r_ohm": round(r_c, 3),
                    "kind": ("series" if im_z[i + 1] > im_z[i] else "anti"),
                })
    return out


def _resonance_candidates(band, s11_db, re_z, im_z, crossings: list,
                          mode: str) -> list:
    """Every feature in the sweep a tuning loop may legitimately track (SR-1056).

    Two kinds, because the same physical resonance shows up as either
    depending on where the feed taps the conductor:

    * **interior |S11| local minima** with at least ``_DIP_PROMINENCE_DB`` of
      prominence — ``kind="s11_minimum"``. Depth is NOT a criterion: a dip's
      depth is the match, and the arm loop must not lose the resonance
      because the tap is poorly matched. The slope of X at the dip is
      reported but not enforced — near the short an IFA's fundamental is a
      dip at X ≈ −20 Ω that never crosses zero.
    * **Im(Z) crossings of the declared mode** — ``kind="im_z_<mode>_crossing"``.
      The other mode's crossings are never candidates: SR-744's 290 Ω
      anti-crossing is exactly the feature a series-mode loop must not be
      able to wander onto.

    A minimum pinned to a window edge is a property of the window and is not
    a candidate.
    """
    n = len(band)
    out = []
    for i in range(1, n - 1):
        if not (s11_db[i] < s11_db[i - 1] and s11_db[i] <= s11_db[i + 1]):
            continue
        shoulder = min(float(np.max(s11_db[:i])), float(np.max(s11_db[i:])))
        prom = shoulder - float(s11_db[i])
        if prom >= _DIP_PROMINENCE_DB:
            out.append({
                "f_hz": float(band[i]), "kind": "s11_minimum",
                "s11_db": round(float(s11_db[i]), 2),
                "prominence_db": round(prom, 2),
                "r_ohm": round(float(re_z[i]), 3),
                "x_ohm": round(float(im_z[i]), 3),
                "x_slope": ("+" if im_z[i + 1] > im_z[i - 1] else "-"),
            })
    out.extend({**c, "kind": f"im_z_{mode}_crossing"}
               for c in crossings if c["kind"] == mode)
    out.sort(key=lambda c: c["f_hz"])
    return out


def _port_resonance(port, path: str, f0_hz: float, *, span: float = 0.4,
                    n_freq: int = 161, dip_db: float = REAL_DIP_DB,
                    mode: str = "series", track_hz: float | None = None,
                    trace: bool = False, band_hz: tuple | None = None,
                    bar_db: float | None = None) -> tuple:
    """Band sweep → ``(resonance, s11_at_f0, p_inc_at_f0)``.

    **The cheap intermediate gate, and the reason it is a sweep rather than a
    spot value.** A single point at f0 cannot tell a mistuned antenna from no
    antenna: both read |S11| ≈ 1. A *band* can — a flat 0 dB across the whole
    span is an open circuit, a dip somewhere else is a detuned resonator, and
    the two want completely different fixes. The SR-583 patch spent a debugging
    pass looking like the second while being the first.

    ⚠ **Which feature is "the resonance" depends on whether the antenna is
    matched at all**, and getting that backwards costs a debugging pass in
    either direction. Both failures were measured on the SR-583 slice B IFA:

    * **Unmatched** (``|S11| ≈ 1`` everywhere). ``argmin |S11|`` is then just
      where reflection happens to dip least inside the window — it reported
      **3.395 GHz** on a structure whose true resonance was **2.560 GHz**, a
      38 % error that did not exist. Worse, the deep dips in that model
      (down to −27 dB above 5 GHz) belonged to the counterpoise and the feed
      line, not the antenna. Here only ``Im(Z) = 0`` means anything.
    * **Matched.** Once there is a real dip, ``Im(Z) = 0`` becomes the awkward
      one: the same IFA tuned to a **−14.9 dB dip at 2.420 GHz** — a working
      antenna, 240 MHz of −10 dB bandwidth — had no ``Im(Z)`` crossing until
      3.37 GHz, because a matched IFA's reactance skims zero without crossing.
      Picking the crossing would have reported +38 % detuning on an antenna
      sitting on target.

    So: **use the ``|S11|`` minimum when it is a genuine dip** (deeper than
    ``dip_db`` and not against a window edge), otherwise fall back to
    ``Im(Z) = 0`` nearest f0 with ``Re(Z) > 0``. ``f_res_from`` always says
    which, and it is worth reading — a result whose resonance came from the
    fallback is describing an antenna that does not yet work.

    ⚠ **Among the crossings, prefer the ones of the mode the antenna radiates
    on — and the CALLER says which** (SR-836, SR-1046). A series resonance goes
    capacitive → inductive (Im(Z) rising, small ``Re(Z)``); an *anti*-resonance
    falls through zero and carries a large ``Re(Z)``. They obey different laws,
    and the nearest-to-f0 rule alone will happily hand back the wrong one — see
    the comment on ``crossings`` for the measured 290 Ω case. ``kind`` on each
    crossing is the discriminator and ``f_res_from`` distinguishes
    ``im_z_series_crossing`` from ``im_z_anti_crossing``.

    Which mode is *the* resonance is a property of the feed, not of the
    sweep, and it is NOT the same for every antenna:

    * ``mode="series"`` (default) — a series-fed radiator: IFA, monopole,
      meander, centre-fed dipole. The feed sits at a current maximum and sees
      a few ohms to ~73 Ω. MEASURED on SR-744's meander and SR-837's straight
      arm: every real resonance at 2.5-4.5 Ω, the 290 Ω crossing the impostor.
    * ``mode="anti"`` — an edge- or probe-fed **patch**. The TM010 mode is a
      PARALLEL resonance at the feed: ``Im(Z)`` falls through zero with a
      large ``Re(Z)`` (hundreds of ohms at the edge — the entire reason inset
      feeds exist). MEASURED (SR-1046, the patch control, 3 nights): the
      default rule picked a **0.93 Ω** series crossing at +13.1 % over the
      **161.7 Ω** anti-crossing at −2.55 %, and 0.9 Ω on a patch is nearly a
      short, not a mode. The same function is the tuner's objective, so the
      preference cannot be reverted for the patch without re-breaking SR-744.

    When no crossing of the declared mode is in the window the other kind is
    still reported so the caller has a number, and ``f_res_from`` names it —
    a law fitted to that point is fitted to the wrong mode, which is what
    ``ifa._usable_points`` filters on. ``mode`` is echoed in the result.

    ⚠ **The ladder is a cold-start rule; a loop should TRACK** (SR-1056). The
    dip-or-crossing choice switches on ``dip_db``, and the dip's depth is the
    match — so a tuner whose tap happens to be poorly matched gets a dip on
    one solve and a crossing 25 % away on the next, and fits a law across
    them. Pass ``track_hz`` (where the loop's own law predicted the
    resonance) and the pick becomes the nearest *candidate* — an interior
    |S11| minimum with real prominence, or a crossing of the declared mode —
    regardless of depth. ``candidates`` lists them all, ``tracked`` says
    tracking fired, and ``f_res_from`` still names the kind of feature.

    ⚠ **``resonance_in_window`` is the point that must be dropped from a fit.**
    ``argmin |S11|`` against a band edge is a property of the window, not of
    the antenna. ``passive_ok`` is the other run-level grade: ``|S11| > 0 dB``
    on a passive port is a rig failure and voids everything under it.

    ``bw_10db_hz`` / ``band_10db_hz`` are the contiguous ``|S11| ≤ −10 dB``
    span around the dip (0 and ``None`` when it never gets there) — SR-583 asks
    for the achieved bandwidth to be *reported*, not assumed, because an IFA
    trades it against tap position and a narrow match that happens to land on
    f0 in simulation will not survive a real board.

    Also returns ``r_at_res_ohm`` — **the match knob's observable**. A
    resonance with 0.6 Ω needs the feed tap moved, not the arm.

    ``band_hz`` / ``bar_db`` (SR-2192) grade the sweep as a radio brief would:
    ``coverage`` says which spans of the declared band sit at or below the
    bar, with interpolated edges, the covered fraction and the worst in-band
    point. With no band declared the block still carries the edges at the
    bar around f0 (``bar_db`` defaults to −10, so they are ``band_10db_hz``
    with interpolated edges). See :mod:`ifa_coverage`.

    Costs nothing extra: it re-reads the same recorded port data.
    """
    _check_resonance_mode(mode)
    band = np.linspace(f0_hz * (1.0 - span), f0_hz * (1.0 + span), n_freq)
    port.CalcPort(path, band, ref_impedance=50.0)
    s11_band = np.abs(port.uf_ref / port.uf_inc)
    k0 = int(np.argmin(np.abs(band - f0_hz)))
    kmin = int(np.argmin(s11_band))
    with np.errstate(divide="ignore"):
        s11_db = 20.0 * np.log10(np.maximum(s11_band, 1e-12))
    z_in = port.uf_tot / port.if_tot
    re_z, im_z = np.real(z_in), np.imag(z_in)

    # Im(Z) sign changes, linearly interpolated, keeping only the ones with a
    # positive resistance — a crossing with Re(Z) < 0 is numerical, not a mode.
    #
    # ⚠ **Not every Im(Z) = 0 is a resonance, and picking the nearest one is
    # how a fitted law ends up describing the wrong mode** (issue SR-836). A
    # series resonance — the one an antenna radiates on — has Im(Z) rising
    # through zero (capacitive below, inductive above) and a SMALL Re(Z). An
    # *anti*-resonance has Im(Z) falling through zero and a large Re(Z); it is
    # a parallel mode of the same structure and its frequency obeys a different
    # law. MEASURED (SR-744, 868 MHz meander): the crossing nearest f0 was at
    # 606 MHz carrying **R = 290 Ω** — an anti-resonance — where every series
    # resonance on that rig, straight arm included, sat at **2.5-4.5 Ω**
    # (SR-837). Fitting a scaling law across both compares a series mode to a
    # parallel one, and that is part of SR-744's "58.2 % spread".
    crossings = _im_z_crossings(band, re_z, im_z)

    at_edge = bool(kmin <= 1 or kmin >= n_freq - 2)
    real_dip = bool(s11_db[kmin] <= dip_db and not at_edge)
    # The caller declares the mode its feed radiates on (SR-1046); the slope
    # test above is exact, but which slope is "the resonance" is not a
    # property of the sweep. A series-fed IFA and an edge-fed patch give the
    # opposite answer on the same crossing list.
    wanted = [c for c in crossings if c["kind"] == mode]
    other = [c for c in crossings if c["kind"] != mode]
    if real_dip:
        f_res, src = float(band[kmin]), "s11_minimum"
    elif wanted:
        pick = min(wanted, key=lambda c: abs(c["f_hz"] - f0_hz))
        f_res, src = pick["f_hz"], f"im_z_{mode}_crossing"
    elif other:
        # Only the other mode's crossings are in the window. Report one so
        # the caller has a number, but name it — a law fitted to this is
        # fitted to the wrong mode, and `_scaling_law`/SR-836's fit both filter
        # on `f_res_from`.
        pick = min(other, key=lambda c: abs(c["f_hz"] - f0_hz))
        f_res, src = pick["f_hz"], f"im_z_{pick['kind']}_crossing"
    else:
        f_res, src = float(band[kmin]), "argmin_s11_fallback"
    # **Track the feature across solves** (SR-1056). The ladder above is a
    # cold-start rule and it is discontinuous in the match: a tuner whose
    # tap is poorly matched sees the dip fall just short of `dip_db` on one
    # solve and is handed a crossing 25 % away instead. MEASURED (held tap,
    # arm 19.86 mm): a real −4.8 dB dip at +9.3 % refused, a 6.6 Ω series
    # crossing at +35.5 % fitted. The IFA's fundamental is not even the same
    # KIND at every tap — near the short it is a dip with X ≈ −20 Ω and no
    # crossing, far from it a clean series crossing with no dip — so no slope
    # rule can be right at both. What IS continuous is the feature itself:
    # once a loop has measured it, the next solve wants the candidate nearest
    # where its own law predicted it, dip or crossing, not a fresh ladder.
    candidates = _resonance_candidates(band, s11_db, re_z, im_z, crossings,
                                       mode)
    tracked = False
    if track_hz is not None and candidates:
        pick = min(candidates, key=lambda c: abs(c["f_hz"] - track_hz))
        f_res, src, tracked = pick["f_hz"], pick["kind"], True
    kres = int(np.argmin(np.abs(band - f_res)))

    # Contiguous -10 dB span containing the dip.
    if s11_db[kmin] <= -10.0:
        lo = hi = kmin
        while lo > 0 and s11_db[lo - 1] <= -10.0:
            lo -= 1
        while hi < n_freq - 1 and s11_db[hi + 1] <= -10.0:
            hi += 1
        bw, span_hz = float(band[hi] - band[lo]), [float(band[lo]),
                                                   float(band[hi])]
        bw_edge = bool(lo == 0 or hi == n_freq - 1)
    else:
        bw, span_hz, bw_edge = 0.0, None, False

    # **Is the answer inside the window at all?** (issue SR-836.) When the only
    # thing to report is `argmin |S11|` and that argmin sits against a band
    # edge, the number returned is "where reflection happened to dip least at
    # the edge of where we looked" — it is not a measurement of the antenna,
    # and it moves with the window rather than with the geometry. MEASURED:
    # SR-744's first meander point reported f_res = 1.2152 GHz, which is
    # **exactly** the top of its own 0.5208–1.2152 GHz search window, and its
    # next two points sat at 92 % of the span. A "resonance" pinned to the
    # window ceiling is why that sweep read a 2.6× arm growth as 4 % of
    # frequency movement. Callers fitting a law MUST drop these points.
    in_window = bool(src != "argmin_s11_fallback" and not (
        f_res <= band[1] or f_res >= band[-2]))
    # Passive-port tripwire: |S11| > 0 dB means the port returned more power
    # than was offered, which no passive antenna does. It is a rig failure
    # (a broken port, an unconverged run, a numerical blow-up) and every
    # number in the run is void, so grade the RUN before the physics.
    s11_max_db = float(np.max(s11_db))
    resonance = {
        "f_res_hz": f_res,
        "f_res_from": src,
        "mode": mode,
        "r_at_res_ohm": round(float(re_z[kres]), 3),
        # SR-2272: the series reactance AT THE DIP — the height knob's
        # observable (a detuned dip adds its slope to X at f0, SR-2192).
        "x_at_res_ohm": round(float(im_z[kres]), 3),
        "crossings": crossings,
        # Every feature a loop could track, so the next red is diagnosable
        # from the log; `tracked` says the pick came from `track_hz`, not
        # the cold-start ladder.
        "candidates": candidates,
        "tracked": tracked,
        "track_hz": track_hz,
        "resonance_in_window": in_window,
        "search_window_hz": [float(band[0]), float(band[-1])],
        "s11_max_db": round(s11_max_db, 3),
        "passive_ok": bool(s11_max_db <= 0.1),
        "s11_min_db": round(float(s11_db[kmin]), 2),
        "f_s11_min_hz": float(band[kmin]),
        "s11_min_at_band_edge": at_edge,
        "bw_10db_hz": bw,
        "band_10db_hz": span_hz,
        "bw_clipped_by_window": bw_edge,
        "s11_at_f0_db": round(float(s11_db[k0]), 2),
        "detuning_pct": round(100.0 * (f_res - f0_hz) / f0_hz, 2),
        "z_at_f0_ohm": [round(float(re_z[k0]), 2), round(float(im_z[k0]), 2)],
        # SR-2192: coverage of the declared band at the declared bar, from this
        # very sweep — the number a brief asks for, with its edges.
        "coverage": band_coverage(
            band, s11_db, bar_db=(-10.0 if bar_db is None else float(bar_db)),
            band_hz=band_hz, f0_hz=f0_hz),
    }
    if trace:
        # The swept curve itself, so a study can re-derive its numbers without
        # re-solving (SR-836: a 20-minute solve is too expensive to repeat
        # because the post-processing changed). Off by default — this is a few
        # thousand floats and nothing in the production path reads it.
        resonance["band_trace"] = {
            "f_hz": [float(v) for v in band],
            "s11_db": [round(float(v), 4) for v in s11_db],
            "re_z_ohm": [round(float(v), 4) for v in re_z],
            "im_z_ohm": [round(float(v), 4) for v in im_z],
        }
    p_inc = float(np.real(0.5 * port.uf_inc * np.conj(port.if_inc))[k0])
    return resonance, float(s11_band[k0]), p_inc


def _patch_control_checks(metrics: dict, e_plane: dict, eps_r: float,
                          *, dropped: list | None = None) -> list:
    """Grade a patch run against the textbook answer (issue SR-583).

    Split out of :func:`simulate_patch_farfield` so the acceptance criteria can
    be read — and argued with — without wading through 50 lines of geometry
    construction. Five checks, because directivity alone cannot distinguish a
    working patch from a broken one: with the radiator dropped (the SR-583 bug)
    this rig returned a plausible 15 dB front-to-back while radiating
    essentially nothing.

    ``no_dropped_primitives`` is first and is not a far-field check at all —
    it asserts the engine simulated the structure that was built. It leads
    because when it fails every number below it is describing some *other*
    antenna, and all four of them still look reasonable.
    """
    lo, hi = PATCH_DIRECTIVITY_DBI_RANGE
    d = metrics["directivity_dbi"]
    # theta=0 is broadside (+z, out of the board) for a patch.
    broadside = e_plane["amplitude_db"][0]
    fb = metrics["front_to_back_db"]
    eta = metrics["radiation_efficiency"]
    return [
        {"name": "no_dropped_primitives",
         "pass": not dropped,
         "detail": (f"openEMS discarded {dropped} as unused — that geometry "
                    f"was NOT simulated, so every metric below describes a "
                    f"different structure" if dropped else
                    "engine kept every primitive")},
        {"name": "directivity_in_patch_band",
         "pass": lo <= d <= hi,
         "detail": f"{d:.2f} dBi (textbook patch band {lo}-{hi})"},
        {"name": "broadside_is_the_peak",
         "pass": broadside >= -1.0,
         "detail": (f"theta=0 (+z, out of the board) is {broadside:.2f} dB "
                    f"below peak (need >= -1.0)")},
        {"name": "radiates_forward_not_backward",
         "pass": fb is not None and fb >= 5.0,
         "detail": (f"F/B = {fb} dB — a ground plane must put substantially "
                    f"more power up than down (need >= 5)")},
        {"name": "radiation_efficiency_high_on_lossless_substrate",
         "pass": eta is not None and eta >= 0.70,
         "detail": (f"eta_rad = {eta} (PEC on a lossless eps_r={eps_r} "
                    f"substrate; surface-wave loss into the finite ground is "
                    f"the honest shortfall)")},
    ]


@manages_sim_workdir("kicad_mcp_patch_")
def simulate_patch_farfield(
    *,
    f0_hz: float = 2.45e9,
    eps_r: float = 2.2,
    h_mm: float = 1.575,
    ground_margin_frac: float = 0.5,
    lambda_frac: int = 30,
    air_margin_frac: float = DEFAULT_AIR_MARGIN_FRACTION,
    end_criteria: float = 1e-5,
    nr_timesteps: int = 60000,
    n_theta: int = 91,
    n_phi: int = 73,
    sim_dir: str | None = None,
    verbose: int = 0,
) -> dict:
    """**The second acceptance control**: a probe-fed rectangular patch.

    The dipole control validates the nf2ff machinery, but a dipole is a bare
    wire in vacuum — it exercises none of what makes a *PCB* antenna a PCB
    antenna. This one adds all three: a dielectric substrate, a finite ground
    plane, and a vertical probe feed through the board. A rig can reproduce
    2.15 dBi and still be wrong about a grounded, substrate-loaded radiator, so
    both controls are the bar, not either.

    MEASURED at the defaults (2.45 GHz, εr 2.2, h 1.575 mm, 378 k cells, ~25 s):
    **7.96 dBi**, η_rad **0.955**, front-to-back **17.9 dB**, peak at θ = 2°,
    engine ``decayed``. The band sweep resonates at **2.352 GHz** — the
    cavity-model synthesis lands **4 % low** once discretised, which is why
    slice B must iterate arm length on the *measured* resonance rather than
    trusting the closed form.

    Directivity sits in the upper half of the 6.0-8.5 dBi band because the
    ground plane is finite and generous (λ/2 beyond the patch on every side,
    ≈1.4 λ × 1.3 λ); a textbook 6-7 dBi assumes an infinite one. Widen
    ``ground_margin_frac`` and it climbs further — that is physics, not drift.

    **It is converged, not tuned.** Perturbing the two knobs that would expose a
    fitted answer moves it by thousandths of a dB: air margin 0.25 λ → 0.6 λ
    (741 k cells) gives 7.963 dBi, and λ/30 → λ/40 (597 k cells) gives 7.959.
    At ``eps_r=4.4, h_mm=1.6`` it returns 6.90 dBi and still passes — note that
    is a *lossless* εr 4.4 substrate, **not** FR4: this rig sets ``epsilon``
    only and never a loss tangent, which is the whole reason η_rad has a known
    answer here. Modelling real laminate loss is SR-593's single-pole Debye work,
    and no efficiency number from this function should be read as including it.

    **Two bugs had to be fixed here, and neither was visible in the pattern.**
    Both are recorded where they can be re-hit: :func:`~.mesh.snap_lines_to`
    (a femtometre of ``SmoothMeshLines`` drift dropped the whole radiator) and
    :data:`MM_TO_M` (a phase centre passed in mm to a metres parameter inverted
    all six recording-surface normals and negated ``Prad``). Four other
    hypotheses were excluded first and are not worth re-running: 2-D thirds-rule
    edge treatment (tested — no effect on the dropped primitive), air margin /
    PML depth (swept 0.25 λ / 0.6 λ / 0.9 λ — ``Prad`` stayed negative at all
    three), the substrate (identical at ``eps_r=1``), and port geometry.

    ``|S11|`` over the band is returned as ``resonance`` and is the **cheap
    intermediate gate**: a dip near f0 says the patch exists and is fed, long
    before the far field is worth reading. A flat 0 dB is an open circuit, not
    a mistuned antenna, and only a sweep tells those apart. ``s11_at_f0_db`` is
    only −2.1 dB here — the cavity-model inset is a starting point, not a match
    — which costs *realized gain* (3.62 dBi) but not directivity or η_rad,
    exactly as :func:`farfield_metrics` splits them.

    Defaults are the canonical low-loss case (Rogers 5880, εr 2.2, 1.575 mm)
    deliberately: it is the substrate the textbook answer is quoted for, so
    directivity **and** radiation efficiency both have a number to be checked
    against and a failure is unambiguous.

    ``ground_margin_frac`` sizes the ground plane and substrate beyond the patch
    in wavelengths — a patch's pattern depends on its ground plane, and an
    infinite-ground textbook figure is not what a finite board gives.

    Returns the same shape as :func:`simulate_dipole_farfield`, with ``patch``
    carrying the synthesised dimensions.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    try:
        from CSXCAD import ContinuousStructure
        from openEMS import openEMS
    except ImportError as exc:                       # pragma: no cover
        return {"ok": False, "error": f"openEMS bindings unavailable: {exc}"}

    from .health import run_engine_logged

    lam = lambda0_mm(f0_hz)
    dims = patch_dimensions_mm(f0_hz, eps_r, h_mm)
    w, length = dims["width_mm"], dims["length_mm"]
    res = lam / float(lambda_frac)
    margin = min_air_margin_mm(f0_hz, air_margin_frac, resolution_mm=res)
    gnd_x = w / 2.0 + ground_margin_frac * lam
    gnd_y = length / 2.0 + ground_margin_frac * lam

    fdtd = openEMS(NrTS=nr_timesteps, EndCriteria=end_criteria)
    fdtd.SetGaussExcite(f0_hz, f0_hz * 0.5)
    fdtd.SetBoundaryCond(list(ANTENNA_BC))
    csx = ContinuousStructure()
    fdtd.SetCSX(csx)
    mesh = csx.GetGrid()
    mesh.SetDeltaUnit(1e-3)

    sub = csx.AddMaterial("substrate", epsilon=eps_r)
    sub.AddBox([-gnd_x, -gnd_y, 0.0], [gnd_x, gnd_y, h_mm], priority=0)
    gnd = csx.AddMetal("ground")
    gnd.AddBox([-gnd_x, -gnd_y, 0.0], [gnd_x, gnd_y, 0.0], priority=10)
    patch = csx.AddMetal("patch")
    patch.AddBox([-w / 2.0, -length / 2.0, h_mm],
                 [w / 2.0, length / 2.0, h_mm], priority=10)

    # Probe feed: a vertical lumped port from ground up to the patch, offset
    # along the resonant (length) axis to the ~50 ohm point.
    y_feed = -dims["inset_mm"]
    fw = res / 2.0
    port = fdtd.AddLumpedPort(
        1, 50.0, [-fw, y_feed - fw, 0.0], [fw, y_feed + fw, h_mm],
        "z", 1.0, priority=5)

    _mesh_patch(mesh, res=res, margin=margin, h_mm=h_mm, w=w, length=length,
                gnd_x=gnd_x, gnd_y=gnd_y, y_feed=y_feed, fw=fw)

    nf2ff = fdtd.CreateNF2FFBox()

    path = sim_dir                    # owned by @manages_sim_workdir (SR-867)
    engine_health = run_engine_logged(
        fdtd, path, end_criteria=end_criteria, nr_timesteps=nr_timesteps,
        verbose=verbose)

    # A probe-fed patch radiates on the PARALLEL (TM010) mode: Im(Z) falls
    # through zero at the feed with a large Re(Z). Declaring it is what keeps
    # the series-fed rule SR-836 earned on the IFA from picking a ~1 Ω crossing
    # 13 % away over the 160 Ω one 2.5 % away (SR-1046, red 3 nights).
    resonance, s11, p_inc = _port_resonance(port, path, f0_hz, mode="anti")

    freq = np.array([f0_hz])
    theta = np.linspace(0.0, 180.0, n_theta)
    phi = np.linspace(0.0, 360.0, n_phi)
    ff = nf2ff.CalcNF2FF(path, freq, theta, phi,
                         center=[0.0, 0.0, h_mm * MM_TO_M / 2.0],
                         verbose=verbose)

    metrics = farfield_metrics(ff, freq_index=0, p_incident_w=p_inc,
                               s11_lin=s11)
    e_plane = pattern_cut(ff, freq_index=0, phi_deg=90.0)   # along L
    h_plane = pattern_cut(ff, freq_index=0, phi_deg=0.0)    # along W

    checks = _patch_control_checks(
        metrics, e_plane, eps_r,
        dropped=engine_health.get("dropped_primitives"))
    from .run_health import run_health_check  # #257: graded run first
    checks.insert(0, run_health_check({"engine_health": engine_health,
                                       "s11_lin": s11}))
    return {
        "ok": True,
        "control": {"passed": all(c["pass"] for c in checks),
                    "checks": checks},
        "metrics": metrics,
        "patch": dims,
        "resonance": resonance,
        "e_plane": e_plane,
        "h_plane": h_plane,
        "s11_lin": round(s11, 5),
        "setup": {
            "f0_hz": f0_hz, "lambda0_mm": round(lam, 3), "eps_r": eps_r,
            "h_mm": h_mm, "ground_mm": [round(2 * gnd_x, 2),
                                        round(2 * gnd_y, 2)],
            "resolution_mm": round(res, 4), "air_margin_mm": round(margin, 3),
            "boundary": list(ANTENNA_BC),
            "cells": int(np.prod([len(mesh.GetLines(a)) for a in "xyz"])),
        },
        "engine_health": engine_health,
        "sim_path": str(Path(path)),
    }
