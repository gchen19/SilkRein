"""Distributed-element RF structure synthesis: spec → microstrip copper.

The distributed half of SR-95 (the lumped half is
:mod:`~kicad_mcp.authoring.matching_network`): synthesize the *geometry* of
transmission-line structures — λ/4 impedance transformers (single- and
binomial multi-section), open-stub notch filters, single-stub matching
networks, and edge-coupled (parallel-coupled) bandpass filters — from a
frequency-domain spec plus the stackup, and optionally emit the copper as a
ready-to-mesh ``.kicad_pcb``.

Design math is classical closed-form (Pozar / Matthaei-Young-Jones):

- **λ/4 transformer** — ``Z0k`` per section from the binomial (maximally
  flat) log-impedance taper; widths from the Hammerstad-Jensen inverse solver
  (:func:`~kicad_mcp.analysis.impedance.solve_width_for_z0`), physical length
  ``λg/4`` at each section's own ``εeff`` — Hammerstad-Jensen's, with the
  copper thickness, the one that Z0 implies (SR-3160).
- **Open-stub notch** — a shunt open stub of electrical length 90° at the
  notch frequency shorts the through line (``Zin = −jZ0·cotθ → 0``); the
  physical stub is shortened by the Hammerstad open-end correction ΔL.
- **Single-stub match** — the Pozar 5.2 closed form for the through-line
  distance ``d`` (both roots) + the shunt-stub length that cancels the
  residual susceptance (open or shorted stub); an open stub is shortened by
  the same ΔL as the notch's (SR-3159). A shorted stub's via is neither drawn
  nor modelled, so a shorted stub is REFUSED (``shorted_stub_via_unmodelled``,
  recommending the open stub) wherever a first-order estimate of that via
  reads as more than :data:`SHORT_STUB_MAX_VIA_DEG` of extra stub at f0, and
  is drawn with a warning below that. INTERIM guard (SR-3159): it stands in
  for a via model and is meant to be replaced by one.
- **Edge-coupled bandpass** — lowpass prototype g-values
  (:func:`~kicad_mcp.authoring.filter_synthesis.butterworth_g` /
  ``chebyshev_g``) → admittance-inverter values ``J_k`` → per-section
  even/odd impedances ``Z0e/Z0o``; each section's width AND gap are solved
  for that pair of impedances on the SR-3037 coupled-microstrip model
  (:mod:`~kicad_mcp.authoring.coupled_line_synthesis`, SR-3119), and its length
  is a quarter wave at the mean of the two modes' phase velocities, less the
  open-end ΔL of its strip (SR-3157: each strip of a section ends open).

**Verification is independent of the synthesis** (house rule: a wrong design
formula cannot pass its own tests): every structure's response is recomputed
from the *synthesized* line parameters with exact ideal-TEM network math —
ABCD chains of transmission-line sections for the transformer/stubs, and the
exact coupled-line 2-port (from the 4-port Z-matrix with the unused diagonal
ports open) for the bandpass — then swept and graded (return loss at f0,
notch depth, passband/bandwidth numbers, all from the swept curve).

**The bandpass's verification is dispersive; its copper is not (SR-3393).** The
lengths are sized on the pair model's static ``eps_eff`` of each mode. The
bandpass cascade then takes each mode's ``eps_eff`` to every swept frequency
(Kirschning-Jansen 1984, :mod:`coupled_line_dispersion`), so the reported
centre is where the model puts the EMITTED filter — below f0 by what
dispersion costs (−1.17 % on the 2.4 GHz, 1.53 mm fixture, against −0.45 %
quasi-static, kept as ``verification.quasi_static``). Outside the fit's range
nothing is extrapolated: the block is the quasi-static one, flagged. The
transformer and stub kinds are verified quasi-statically, as before.

**Honesty gates:** widths ride on the Hammerstad-Jensen microstrip (SR-3037;
validated ``0.03 ≤ w/h ≤ 40``). A line whose width is under the fab's track
floor, outside the model's validated range, or not reachable inside the width
solve's bracket is a structured refusal for EVERY kind (SR-3158): the result is
``ok: False`` with ``error``, ``reason`` and ``refused_lines`` and NO
``geometry``, so no copper is drawn that the fab cannot make or the model
cannot vouch for. A
coupled section whose gap or width is under the fab floor, or outside the pair
model's validated range, is the same refusal with each section's ``status``
and ``reason``. The floors are the request's ``min_track_width_mm`` /
``min_clearance_mm``, else those of its ``fab_profile`` (default: the generic
profile, 0.15 mm). The parallel-coupled
topology's inherent spurious passband at 2·f0 is reported as a warning, not
hidden. Under a solder mask the stackup declares, every single line — feed,
through line, transformer section, stub — is solved for the MASKED figure
(SR-3305, :mod:`.distributed_mask`: width, effective permittivity and so every
length; ``impedance_basis: "masked"``), and the emitted board declares that
mask, so the openEMS export draws it. A bandpass's coupled sections are solved
under it too (SR-3497: width, gap and length on the masked mode figures,
``coupled_sections_basis``). With no declared mask every figure is bare
copper, as before. Field validation: two
fixtures are FDTD-gated (``-m openems``) — the stub notch
(``tests/test_openems_stub_notch.py``) and one bandpass
(``tests/test_openems_edge_coupled_bandpass.py``, SR-3157: its passband centre
reads 2.8 % low on that test's mesh and is held to 4 %).
Solver-sourced S-params for arbitrary structures stay on SR-91's general-mesh
track.

**The emitted copper is the sized copper (SR-3315).** Every length here is that
of a FLAT-ended strip, and the openEMS exporter draws a track as a flat
rectangle; KiCad plots a track with a half disc of radius w/2 past each
endpoint. :func:`emit_microstrip_board` therefore pulls a segment's endpoint
back by w/2 and squares the end with a same-net copper polygon wherever the
cap would add copper (open ends, port ends, the wide side of a width step), so
the gerber is the union of the plan's rectangles — held against kicad-cli's
own plot in ``tests/test_distributed_flat_ends_3315.py``.

**The emitted board is one KiCad's DRC passes (SR-3330).** The board outline is
drawn :data:`EDGE_CLEARANCE_MM` outside the ground pour (the plan's extent is
the pour's; the whole plan is shifted by that clearance so the outline starts
at the origin) and the pour carries the zone settings a current KiCad writes,
so the stored fill is the copper KiCad checks and plots; and each
galvanically separate piece of the bandpass is its own net (``SIG_IN``,
``RES1`` …, ``SIG_OUT``), so no ratsnest line asks for its resonators to be
joined. Held against kicad-cli's DRC, as stored and
after a refill, in ``tests/test_distributed_drc_3330.py``.

**No two pieces of a bandpass are closer than a gap that was solved (SR-3343).**
Where two strips of different width meet end to end — a feed and the first
strip, the two halves of a resonator — the step is set back from the junction
by the gap beside it (:func:`_coupled_geometry`), and the plan's own
rectangles are measured before it is returned: a plan with two pieces under
the clearance floor, or under its tightest section gap, is the
``below_clearance_floor`` refusal with ``piece_spacing_mm``, never a board.
KiCad's DRC says nothing of a netted copper polygon that touches or overlaps
another net's copper (SR-3375), so that measurement is the gate.
"""

from __future__ import annotations

import itertools
import math
import uuid
from pathlib import Path
from typing import Optional

import numpy as np

from silkroute.core import sexpr
from silkroute.analysis.analysis.impedance import dielectric_layer_sexpr
from silkroute.core.analysis.line_models import MICROSTRIP_MODEL, out_of_range
from silkroute.authoring.authoring import (
    coupled_line_dispersion, coupled_line_synthesis, distributed_mask,
)
from silkroute.core.authoring.board_spec import resolve_material
from silkroute.core.authoring.board_spec_fabs import get_fab_profile
from silkroute.authoring.authoring.filter_synthesis import butterworth_g, chebyshev_g

__all__ = ["synthesize_distributed_element", "emit_microstrip_board",
           "EDGE_CLEARANCE_MM"]

#: How far outside the ground pour the board outline is drawn, mm (SR-3330):
#: KiCad's default copper-to-edge clearance, which no shipped fab profile
#: overrides. With ``Edge.Cuts`` flush on the pour every board was a
#: ``copper_edge_clearance`` error, and a refill pulled the pour back — so the
#: file was not the copper a fab would make. The outline is added AROUND the
#: plan (and the plan shifted by this much, so the outline starts at the
#: origin); the pour keeps its size and its place under the strips.
EDGE_CLEARANCE_MM = 0.5
GROUND_NET = "GND"

_C0_MM = 299792458.0 * 1e3          # mm/s

# --- INTERIM guard for the shorted stub (SR-3159) ------------------------------
# The single-stub match can ask for a shorted stub, but its via to the
# reference plane is neither drawn nor modelled, and the module's own check
# terminates the stub in an ideal short. Until a via model exists (decision on
# SR-3159, 12-10: "refuse on thick dielectrics, recommend open; a patch for
# now"), the request is refused where a first-order estimate of the via is too
# large to leave out. Everything between these markers and
# ``_shorted_stub_gate`` is that patch: a via model replaces it, it is not a
# design to build on.
#: Drill of the via the estimate assumes, mm (the SR-3159 table's).
SHORT_STUB_VIA_DRILL_MM = 0.3
#: The largest electrical length the unmodelled via may add to the stub at f0,
#: degrees: ``atan(ωL_via / Z0)``. "Thick" is decided by this, not by a height,
#: because the same board is thin at 433 MHz and thick at 5.8 GHz. A stub
#: error of Δθ is a junction susceptance error of at least Δθ·Y0 (exactly that
#: for a λ/4 stub, ``csc²`` times more for any other), so 5° caps the match at
#: 27 dB in the best case; the SR-3159 rows read 1.4° / 3.3° (0.2 mm prepreg at
#: 2.4 / 5.8 GHz: drawn, with a warning) and 20.3° / 41.8° (1.53 mm: refused).
SHORT_STUB_MAX_VIA_DEG = 5.0
ERROR_SHORT_STUB_VIA = "shorted_stub_via_unmodelled"
# -----------------------------------------------------------------------------
BASIS_BARE = "bare_copper"
_NS = uuid.UUID("7c000000-0000-0000-0000-00000d157e1e")  # "distele"


# ---------------------------------------------------------------------------
# Stackup + line helpers
# ---------------------------------------------------------------------------


def _parse_stackup(req: dict) -> dict:
    """Resolve the request's ``stackup`` into the fields the emitter writes.

    ``loss_tangent`` and ``material`` are carried through (SR-1286). They used to
    be dropped on the floor here while the board was emitted with a hardcoded
    ``(material "FR4") (loss_tangent 0.02)``, so a caller asking for a
    Rogers 4350B substrate got a file naming FR4 and a Df 5.4x too large --
    silently, which is the SR-766 defect class exactly. Both stay ``None`` when
    the caller does not supply them, and the emitter then declares neither.

    A known ``material`` resolves its datasheet Df when the caller gave no
    explicit ``loss_tangent``, matching ``StackupLayer.__post_init__``.

    A solder mask is DECLARED (SR-3120) when the stackup gives both
    ``mask_thickness_mm`` and ``mask_epsilon_r`` (``mask_over_laminate_mm``
    optional); without them it is the request's ``fab_profile``'s published
    coat, and ``solder_mask: False`` in the stackup states bare copper (SR-3500,
    :func:`.distributed_mask.choice_for`). It is carried as ``solder_mask``
    and the key is absent on bare copper. With one, ``impedance_basis`` says
    whether the single lines are solved under it (SR-3305,
    :func:`.distributed_mask.resolve`).
    """
    su = req.get("stackup")
    if not isinstance(su, dict):
        raise ValueError("stackup is required: {height_mm, eps_r[, copper_mm]}")
    h = float(su.get("height_mm", 0.0))
    er = float(su.get("eps_r", 0.0))
    t = float(su.get("copper_mm", 0.035))
    if h <= 0 or er <= 1.0:
        raise ValueError("stackup needs height_mm > 0 and eps_r > 1")
    mat = su.get("material")
    mat = str(mat) if mat else None
    td = su.get("loss_tangent")
    if td is None and mat is not None:
        preset = resolve_material(mat)
        td = preset.get("loss_tangent") if preset else None
    out = {"height_mm": h, "eps_r": er, "copper_mm": t,
           "loss_tangent": float(td) if td is not None else None,
           "material": mat}
    mask = distributed_mask.choice_for(req).as_dict()      # SR-3500
    if mask is not None:
        out["solder_mask"] = mask
    return distributed_mask.resolve(out)


def _floors(req: dict) -> dict:
    """The track and clearance floors a drawn section has to clear: the
    request's own ``min_track_width_mm`` / ``min_clearance_mm``, else those of
    ``fab_profile`` (default: the generic profile)."""
    profile = get_fab_profile(req.get("fab_profile"))
    out = {}
    for key in ("min_track_width_mm", "min_clearance_mm"):
        given = req.get(key)
        if given is not None and float(given) <= 0:
            raise ValueError(f"{key} must be > 0")
        out[key] = float(given) if given is not None else getattr(profile, key)
        out[f"{key}_source"] = ("request" if given is not None
                                else f"fab profile {profile.key}")
    return out


#: The width solve's bracket (:func:`solve_width_for_z0`), mm.
_W_LO, _W_HI = 0.02, 10.0


def _line(z0: float, f0: float, su: dict, floors: dict) -> dict:
    """Microstrip line params for a target Z0: width, εeff, guided λ/4 — or
    the refusal (SR-3158): ``feasible: False``, ``width_mm: None``, a ``status``
    (``outside_model_range`` | ``unreachable`` | ``below_width_floor``) and a
    ``reason``. The order is ``impedance_solve: "width"``'s (SR-3048)."""
    h, t, er = su["height_mm"], su["copper_mm"], su["eps_r"]
    on = f"{h:g} mm of eps_r {er:g}"

    def no(status: str, reason: str, **extra) -> dict:
        return {"z0_ohm": round(z0, 3), "width_mm": None, "feasible": False,
                "status": status, "reason": reason, **extra}

    bad = out_of_range("microstrip", None, h, t, er)
    if bad:
        return no("outside_model_range",
                  f"the microstrip on {on} cannot be solved here: "
                  f"{'; '.join(bad)} for {MICROSTRIP_MODEL}", reasons=bad)
    z_hi, z_lo = distributed_mask.z0(_W_LO, su), distributed_mask.z0(_W_HI, su)
    if not z_lo <= z0 <= z_hi:
        # solve_width_for_z0 would hand back the bracket end, as a number.
        return no("unreachable",
                  f"no trace width in {_W_LO:g}..{_W_HI:g} mm gives {z0:g} ohm "
                  f"on {on} (that span is {z_hi:.1f}..{z_lo:.1f} ohm)")
    w = distributed_mask.solve_width(z0, su, _W_LO, _W_HI)   # masked where declared (SR-3305)
    width = round(w, 4)
    bad = out_of_range("microstrip", width, h, t, er)
    floor = floors["min_track_width_mm"]
    if width < floor - 1e-9:
        at_floor = (None if out_of_range("microstrip", floor, h, t, er)
                    else round(distributed_mask.z0(floor, su), 2))
        reason = (f"{z0:g} ohm on {on} needs a {width:g} mm trace, below the "
                  f"{floor:g} mm floor ({floors['min_track_width_mm_source']})")
        if at_floor is not None:
            reason += (f"; the floor width is {at_floor:g} ohm, the highest "
                       "this stackup reaches")
        if bad:
            reason += f" ({'; '.join(bad)}, so the needed width is an estimate)"
        return no("below_width_floor", reason, required_width_mm=width,
                  z0_at_floor_ohm=at_floor)
    if bad:
        return no("outside_model_range",
                  f"{z0:g} ohm on {on} would be about {width:g} mm, but "
                  f"{'; '.join(bad)} for {MICROSTRIP_MODEL}",
                  required_width_mm=width, reasons=bad)
    ee = distributed_mask.eps_eff(w, su)      # with the copper's thickness (SR-3160)
    lam = _C0_MM / (f0 * math.sqrt(ee))
    return {"z0_ohm": round(z0, 3), "width_mm": width,
            "eps_eff": round(ee, 4), "quarter_wave_mm": round(lam / 4.0, 4)}


def _line_refusal(lines: dict) -> dict | None:
    """The keys of a structure that is not drawn because a line of it cannot
    be: ``ok: False``, the first refused line's ``status`` as ``error``, a
    ``reason``, ``refused_lines`` (the ``role`` of each), and no geometry.
    ``lines`` is ``{role: _line record}``; ``None`` when every line is fine."""
    refused = [role for role, rec in lines.items() if rec.get("feasible") is False]
    if not refused:
        return None
    first = lines[refused[0]]
    hint = {"below_width_floor": "Use a thicker dielectric under the structure "
                                 "or a lower impedance, or give the floor your "
                                 "fab holds (min_track_width_mm / fab_profile)",
            "unreachable": "Change the impedance or the dielectric height",
            }.get(first["status"], "Change the stackup or the impedance")
    return {"ok": False, "feasible": False, "error": first["status"],
            "reason": (f"{len(refused)} of {len(lines)} line"
                       f"{'s' if len(lines) > 1 else ''} cannot be built "
                       f"({', '.join(refused)}): {refused[0]}: "
                       f"{first['reason']}. {hint}"),
            "refused_lines": refused, "verification": None, "geometry": None}


def _open_end_correction_mm(width_mm: float, su: dict) -> float:
    """Hammerstad open-end length extension ΔL of a microstrip stub."""
    h = su["height_mm"]
    ee = distributed_mask.eps_eff(width_mm, su)
    r = width_mm / h
    return 0.412 * h * (ee + 0.3) * (r + 0.264) / ((ee - 0.258) * (r + 0.8))


# ---------------------------------------------------------------------------
# Independent verifiers: exact ideal-TEM network sweeps
# ---------------------------------------------------------------------------


def _tline_abcd(z0: float, theta):
    """ABCD of a lossless line of electrical length ``theta`` (radians)."""
    c, s = np.cos(theta), np.sin(theta)
    return c, 1j * z0 * s, 1j * s / z0, c


def _chain(mats):
    a, b, c, d = mats[0]
    for a2, b2, c2, d2 in mats[1:]:
        a, b, c, d = (a * a2 + b * c2, a * b2 + b * d2,
                      c * a2 + d * c2, c * b2 + d * d2)
    return a, b, c, d


def _s_from_abcd(a, b, c, d, z01: float, z02: float):
    den = a * z02 + b + c * z01 * z02 + d * z01
    s11 = (a * z02 + b - c * z01 * z02 - d * z01) / den
    s21 = 2.0 * math.sqrt(z01 * z02) / den
    return s11, s21


def _rl_db(s11) -> np.ndarray:
    return -20.0 * np.log10(np.maximum(np.abs(s11), 1e-12))


def _il_db(s21) -> np.ndarray:
    return -20.0 * np.log10(np.maximum(np.abs(s21), 1e-12))


def _grid(f0: float, span: float = 1.8, n: int = 1201) -> np.ndarray:
    return np.linspace(f0 * (1.0 - span / 2.0) + 1e3, f0 * (1.0 + span / 2.0), n)


# ---------------------------------------------------------------------------
# λ/4 transformer (single + binomial multi-section)
# ---------------------------------------------------------------------------


def _binomial_z0s(zs: float, zl: float, n: int) -> list[float]:
    """Section impedances of the binomial (maximally flat) N-section taper:
    ``ln(Z_{k+1}/Z_k) = 2^{−N}·C(N,k)·ln(ZL/ZS)``. N=1 reduces to √(ZS·ZL)."""
    lnr = math.log(zl / zs)
    z = [zs]
    for k in range(n):
        z.append(z[-1] * math.exp(math.comb(n, k) * lnr / 2.0 ** n))
    return z[1:]                     # the N section impedances (Z1..ZN)


def _quarter_wave(req: dict, su: dict, f0: float) -> dict:
    zs = float(req.get("source_ohm", 50.0))
    zl = float(req.get("load_ohm", 0.0))
    n = int(req.get("n_sections", 1))
    if zs <= 0 or zl <= 0:
        raise ValueError("source_ohm and load_ohm must be positive and real")
    if n < 1:
        raise ValueError("n_sections must be >= 1")

    floors = _floors(req)
    sections = []
    for z0 in _binomial_z0s(zs, zl, n):
        sec = _line(z0, f0, su, floors)
        sec["length_mm"] = sec.pop("quarter_wave_mm", None)
        sections.append(sec)
    feed_in, feed_out = _line(zs, f0, su, floors), _line(zl, f0, su, floors)
    refusal = _line_refusal({
        **{f"section_{i + 1}": sec for i, sec in enumerate(sections)},
        "feed_in": feed_in, "feed_out": feed_out})
    if refusal:
        return {"structure": "quarter_wave_transformer", "sections": sections,
                "feed_in": feed_in, "feed_out": feed_out, "floors": floors,
                "warnings": [], **refusal}

    # Independent verify: cascade the synthesized sections (each with its own
    # εeff-derived physical length), terminate in ZL, sweep Γ vs ZS.
    f = _grid(f0)
    mats = []
    for sec in sections:
        beta_l = (2.0 * np.pi * f / _C0_MM * math.sqrt(sec["eps_eff"])
                  * sec["length_mm"])
        mats.append(_tline_abcd(sec["z0_ohm"], beta_l))
    a, b, c, d = _chain(mats)
    zin = (a * zl + b) / (c * zl + d)
    gamma = (zin - zs) / (zin + zs)
    rl = _rl_db(gamma)
    i0 = int(np.argmin(np.abs(f - f0)))
    above = rl >= 20.0
    lo = hi = None
    if above[i0]:
        j = i0
        while j > 0 and above[j - 1]:
            j -= 1
        lo = f[j]
        j = i0
        while j < f.size - 1 and above[j + 1]:
            j += 1
        hi = f[j]
    bw = ((hi - lo) / f0) if (lo is not None and hi is not None) else None

    return {
        "structure": "quarter_wave_transformer",
        "sections": sections,
        "verification": {
            "return_loss_db_at_f0": round(float(rl[i0]), 2),
            "fractional_bw_20db_rl": (round(float(bw), 4) if bw else None),
        },
        "floors": floors,
        "warnings": [],
        "geometry": _transformer_geometry(sections, feed_in, feed_out, zs, zl),
    }


def _transformer_geometry(sections, feed_in, feed_out, zs, zl) -> dict:
    feed_len = round(feed_in["quarter_wave_mm"] * 0.6, 3)
    margin = 5.0
    y = 0.0                          # centreline; emitter shifts to board frame
    traces = []
    x = margin
    traces.append({"start": [x, y], "end": [x + feed_len, y],
                   "width": feed_in["width_mm"], "net": "SIG",
                   "role": "feed_in"})
    x += feed_len
    for i, sec in enumerate(sections):
        traces.append({"start": [x, y], "end": [x + sec["length_mm"], y],
                       "width": sec["width_mm"], "net": "SIG",
                       "role": f"section_{i + 1}"})
        x += sec["length_mm"]
    traces.append({"start": [x, y], "end": [x + feed_len, y],
                   "width": feed_out["width_mm"], "net": "SIG",
                   "role": "feed_out"})
    x += feed_len
    return {
        "board_l_mm": round(x + margin, 3),
        "board_w_mm": round(2 * margin + max(t["width"] for t in traces), 3),
        "centre_y_frac": 0.5,
        "traces": traces,
        "ports": [
            {"at": [margin, y], "role": "port1", "z0": zs},
            {"at": [x, y], "role": "port2", "z0": zl},
        ],
    }


# ---------------------------------------------------------------------------
# Open-stub notch
# ---------------------------------------------------------------------------


def _stub_notch(req: dict, su: dict, f0: float) -> dict:
    z0 = float(req.get("z0_ohm", 50.0))
    z0_stub = float(req.get("stub_z0_ohm", z0))
    if z0 <= 0 or z0_stub <= 0:
        raise ValueError("z0_ohm and stub_z0_ohm must be positive")

    floors = _floors(req)
    line = _line(z0, f0, su, floors)
    stub = _line(z0_stub, f0, su, floors)
    refusal = _line_refusal({"through_line": line, "stub": stub})
    if refusal:
        return {"structure": "open_stub_notch", "through_line": line,
                "stub": stub, "floors": floors, "warnings": [], **refusal}
    dl = _open_end_correction_mm(stub["width_mm"], su)
    stub_phys = stub["quarter_wave_mm"] - dl

    # Independent verify: through line with a shunt open stub of the emitted
    # PHYSICAL length + ΔL back (what the field sees electrically).
    f = _grid(f0)
    beta = 2.0 * np.pi * f / _C0_MM
    th_stub = beta * math.sqrt(stub["eps_eff"]) * (stub_phys + dl)
    y_stub = 1j * np.tan(th_stub) / stub["z0_ohm"]
    th_half = beta * math.sqrt(line["eps_eff"]) * line["quarter_wave_mm"]
    half = _tline_abcd(line["z0_ohm"], th_half)
    shunt = (np.ones_like(f, dtype=complex), np.zeros_like(f, dtype=complex),
             y_stub, np.ones_like(f, dtype=complex))
    a, b, c, d = _chain([half, shunt, half])
    s11, s21 = _s_from_abcd(a, b, c, d, z0, z0)
    il = _il_db(s21)
    i_notch = int(np.argmax(il))
    f_notch = float(f[i_notch])
    # 3 dB notch width around the peak
    above3 = il >= 3.0
    j = i_notch
    while j > 0 and above3[j - 1]:
        j -= 1
    k = i_notch
    while k < f.size - 1 and above3[k + 1]:
        k += 1
    bw3 = (float(f[k] - f[j]) / f0) if (above3[j] or above3[k]) else None

    return {
        "structure": "open_stub_notch",
        "through_line": line,
        "stub": {**stub, "open_end_correction_mm": round(dl, 4),
                 "length_mm": round(stub_phys, 4)},
        "verification": {
            "notch_freq_hz": f_notch,
            "notch_freq_err_pct": round(abs(f_notch - f0) / f0 * 100.0, 3),
            "notch_depth_db": round(float(il[i_notch]), 2),
            "passband_il_db_at_half_f0": round(float(il[0]), 3),
            "fractional_bw_3db": (round(bw3, 4) if bw3 else None),
        },
        "floors": floors,
        "warnings": [],
        "geometry": _stub_geometry(line, stub, stub_phys, z0),
    }


def _stub_geometry(line, stub, stub_phys, z0) -> dict:
    margin = 5.0
    thru = round(2.0 * line["quarter_wave_mm"], 3)   # λ/4 launch each side
    x_stub = margin + thru / 2.0
    y = 0.0
    traces = [
        {"start": [margin, y], "end": [margin + thru, y],
         "width": line["width_mm"], "net": "SIG", "role": "through"},
        {"start": [x_stub, y], "end": [x_stub, y + round(stub_phys, 3)],
         "width": stub["width_mm"], "net": "SIG", "role": "stub"},
    ]
    return {
        "board_l_mm": round(thru + 2 * margin, 3),
        "board_w_mm": round(stub_phys + 2 * margin + line["width_mm"], 3),
        "centre_y_frac": round(margin / (stub_phys + 2 * margin
                                         + line["width_mm"]), 4),
        "traces": traces,
        "ports": [
            {"at": [margin, y], "role": "port1", "z0": z0},
            {"at": [margin + thru, y], "role": "port2", "z0": z0},
        ],
    }


# ---------------------------------------------------------------------------
# Single-stub shunt match
# ---------------------------------------------------------------------------


def _single_stub(req: dict, su: dict, f0: float) -> dict:
    z0 = float(req.get("z0_ohm", 50.0))
    load = req.get("load")
    if not isinstance(load, dict):
        raise ValueError("load is required: {'r':, 'x':}")
    zl = complex(float(load.get("r", 0.0)), float(load.get("x", 0.0)))
    if zl.real <= 0:
        raise ValueError("load needs a positive real part")
    stub_type = req.get("stub", "open")
    if stub_type not in ("open", "short"):
        raise ValueError("stub must be 'open' or 'short'")

    floors = _floors(req)
    line = _line(z0, f0, su, floors)
    refusal = _line_refusal({"line": line})
    if refusal:
        return {"structure": "single_stub_match", "line": line,
                "stub_type": stub_type, "load": {"r": zl.real, "x": zl.imag},
                "floors": floors, "warnings": [], **refusal}
    lam = 4.0 * line["quarter_wave_mm"]
    r, x = zl.real, zl.imag
    # The open end's fringing field reads as ΔL of extra line, so the copper
    # is ΔL shorter than the electrical length (as in _stub_notch, SR-3159).
    dl = _open_end_correction_mm(line["width_mm"], su) if stub_type == "open" \
        else 0.0

    # Pozar 5.2: tan(βd) roots where the line rotates the load to Re(Y)=Y0.
    if abs(r - z0) < 1e-9:
        ts = [-x / (2.0 * z0)]
    else:
        rad = math.sqrt(r * ((z0 - r) ** 2 + x ** 2) / z0)
        ts = [(x + rad) / (r - z0), (x - rad) / (r - z0)]

    solutions = []
    for t in ts:
        d_frac = math.atan(t) / (2.0 * math.pi)
        if d_frac < 0:
            d_frac += 0.5
        # Susceptance seen at d; the stub must add −B.
        gb = (r * (1 + t * t)) / (r * r + (x + z0 * t) ** 2)
        bb = (r * r * t - (z0 - x * t) * (x + z0 * t)) / (
            z0 * (r * r + (x + z0 * t) ** 2))
        need = -bb                                   # stub susceptance target
        y0 = 1.0 / z0
        if stub_type == "open":                      # Y = +j·Y0·tan(βl)
            l_frac = math.atan(need / y0) / (2.0 * math.pi)
        else:                                        # Y = −j·Y0·cot(βl)
            l_frac = math.atan(-y0 / need) / (2.0 * math.pi) if abs(need) > 1e-12 \
                else 0.25
        if l_frac < 0:
            l_frac += 0.5

        d_mm, l_elec = d_frac * lam, l_frac * lam
        if l_elec - dl <= 0.0:          # too short to carry ΔL: add λg/2
            l_elec += lam / 2.0
        l_mm = l_elec - dl              # the emitted copper
        rl_f0 = _single_stub_rl_at_f0(zl, line, f0, d_mm, l_mm, dl, stub_type)
        solutions.append({
            "distance_mm": round(d_mm, 4), "distance_frac_lambda": round(d_frac, 5),
            "stub_length_mm": round(l_mm, 4), "stub_frac_lambda": round(l_frac, 5),
            "stub_electrical_length_mm": round(l_elec, 4),
            "open_end_correction_mm": round(dl, 4),
            "conductance_check": round(gb * z0, 6),   # ≈1 when d is right
            "return_loss_db_at_f0": round(rl_f0, 2),
        })
    solutions.sort(key=lambda s: -s["return_loss_db_at_f0"])

    out = {
        "structure": "single_stub_match",
        "line": line, "stub_type": stub_type,
        "load": {"r": r, "x": x},
        "solutions": solutions,
        "best": solutions[0],
        "floors": floors,
        "warnings": _single_stub_notes(stub_type),
        "geometry": _single_stub_geometry(line, solutions[0], z0),
    }
    if stub_type == "short":
        return _shorted_stub_gate(out, req, su, f0)
    return out


def _shorting_via_estimate(out: dict, su: dict, f0: float) -> dict:
    """INTERIM (SR-3159): what the shorted stub's undrawn via is worth, first
    order. ``L = 0.2·h·(ln(4h/d) + 1)`` nH (h, d in mm — the formula of the
    SR-3159 table; no pad or antipad capacitance, not field-solved) for a
    :data:`SHORT_STUB_VIA_DRILL_MM` drill through the stackup's ``height_mm``;
    its reactance at f0, the stub length that reactance reads as, and the
    return loss of the drawn root with the stub ended in ``jωL`` instead of 0.
    """
    line, best = out["line"], out["best"]
    z0, h, d = line["z0_ohm"], su["height_mm"], SHORT_STUB_VIA_DRILL_MM
    l_nh = 0.2 * h * max(math.log(4.0 * h / d) + 1.0, 0.0)
    x_via = 2.0 * math.pi * f0 * l_nh * 1e-9
    theta = math.atan(x_via / z0)
    beta = 2.0 * math.pi * f0 / _C0_MM * math.sqrt(line["eps_eff"])
    zl = complex(out["load"]["r"], out["load"]["x"])
    td = math.tan(beta * best["distance_mm"])
    ts = math.tan(beta * best["stub_length_mm"])
    zin_d = z0 * (zl + 1j * z0 * td) / (z0 + 1j * zl * td)
    z_stub = 1j * z0 * (x_via + z0 * ts) / (z0 - x_via * ts)
    zin = 1.0 / (1.0 / zin_d + 1.0 / z_stub)
    rl = float(_rl_db(np.array([(zin - z0) / (zin + z0)]))[0])
    return {
        "model": "first-order via inductance 0.2*h*(ln(4h/d)+1) nH; not "
                 "field-solved, no pad/antipad capacitance",
        "drill_mm": d, "length_mm": h,
        "inductance_nh": round(l_nh, 4), "reactance_ohm": round(x_via, 3),
        "equivalent_stub_deg": round(math.degrees(theta), 3),
        "equivalent_stub_mm": round(theta / beta, 4),
        "max_equivalent_stub_deg": SHORT_STUB_MAX_VIA_DEG,
        "exceeds_limit": math.degrees(theta) > SHORT_STUB_MAX_VIA_DEG,
        "return_loss_db_at_f0_estimate": round(rl, 2),
        "drawn": False, "modelled": False, "interim_guard": "",
    }


def _shorted_stub_gate(out: dict, req: dict, su: dict, f0: float) -> dict:
    """INTERIM (SR-3159): the shorted-stub result, or its refusal.

    Under :data:`SHORT_STUB_MAX_VIA_DEG` the result is returned as solved,
    with the estimate as ``shorting_via`` and its figures in the warning.
    Over it: ``ok: False``, ``error`` :data:`ERROR_SHORT_STUB_VIA`, a
    ``reason``, no ``solutions`` / ``geometry``, and ``recommendation`` — the
    same request with ``stub: "open"``, solved, saying whether it can be
    built. A via model replaces this function.
    """
    via = _shorting_via_estimate(out, su, f0)
    said = (f"a {via['drill_mm']:g} mm via through {via['length_mm']:g} mm is "
            f"about {via['inductance_nh']:.3g} nH, {via['reactance_ohm']:.3g} "
            f"ohm at {f0 / 1e9:g} GHz, which reads as "
            f"{via['equivalent_stub_deg']:.1f} deg "
            f"({via['equivalent_stub_mm']:.2f} mm) of extra stub; first-order "
            f"estimate of the match with it "
            f"{via['return_loss_db_at_f0_estimate']:.1f} dB, where "
            f"return_loss_db_at_f0 assumes an ideal short")
    if not via["exceeds_limit"]:
        out["shorting_via"] = via
        out["warnings"][-1] += f" ({said})"
        return out
    alt = _single_stub({**req, "stub": "open"}, su, f0)
    can = alt.get("ok", True) and alt.get("geometry") is not None
    rec = {"stub": "open", "realizable": can,
           "request": {**req, "stub": "open"}}
    if can:
        rec["best"] = alt["best"]
        advice = (f"Use stub: 'open' — it can be built for this request "
                  f"(stub {alt['best']['stub_length_mm']:g} mm at "
                  f"{alt['best']['distance_mm']:g} mm from the load, its open "
                  f"end corrected)")
    else:
        rec["reason"] = alt.get("reason")
        advice = ("stub: 'open' is the alternative, but it is refused for "
                  f"this request too: {alt.get('reason')}")
    return {
        "structure": out["structure"], "line": out["line"],
        "stub_type": "short", "load": out["load"], "floors": out["floors"],
        "warnings": [], "ok": False, "feasible": False,
        "error": ERROR_SHORT_STUB_VIA,
        "reason": ("a shorted stub is not drawn on this stackup at this "
                   "frequency: its via to the reference plane is neither "
                   f"drawn nor modelled, and {said}. That is over the "
                   f"{SHORT_STUB_MAX_VIA_DEG:g} deg this synthesis leaves "
                   "unmodelled (interim guard until a via model exists). "
                   f"{advice}, or put the structure on a thinner "
                   "dielectric"),
        "shorting_via": via, "recommendation": rec,
        "verification": None, "geometry": None,
    }


def _single_stub_rl_at_f0(zl: complex, line: dict, f0: float, d_mm: float,
                          l_mm: float, dl: float, stub_type: str) -> float:
    """Independent verify: return loss at f0 of the EMITTED lengths.

    Full Zin from the physical d-line and stub, with the open end's ΔL added
    back to the open stub's copper (what the field sees electrically, SR-3159).
    """
    z0 = line["z0_ohm"]
    f = _grid(f0)
    beta = 2.0 * np.pi * f / _C0_MM * math.sqrt(line["eps_eff"])
    tl = np.tan(beta * d_mm)
    zin_d = z0 * (zl + 1j * z0 * tl) / (z0 + 1j * zl * tl)
    if stub_type == "open":
        y_st = 1j * np.tan(beta * (l_mm + dl)) / z0
    else:
        y_st = -1j / (np.tan(beta * l_mm) * z0)
    zin = 1.0 / (1.0 / zin_d + y_st)
    rl = _rl_db((zin - z0) / (zin + z0))
    return float(rl[int(np.argmin(np.abs(f - f0)))])


def _single_stub_notes(stub_type: str) -> list[str]:
    """What the single-stub copper leaves out, as result warnings."""
    notes = [("geometry note: the load attaches at the far end of the "
              "d-line; no copper is emitted for the load itself")]
    if stub_type == "short":
        notes.append("shorted stub: the via to the reference plane is neither "
                     "emitted nor modelled; its inductance lengthens the stub "
                     "electrically")
    return notes


def _single_stub_geometry(line, sol, z0) -> dict:
    margin = 5.0
    feed = round(2.0 * line["quarter_wave_mm"], 3)
    d = sol["distance_mm"]
    x_j = margin + feed
    traces = [
        {"start": [margin, 0.0], "end": [x_j, 0.0],
         "width": line["width_mm"], "net": "SIG", "role": "feed"},
        {"start": [x_j, 0.0], "end": [x_j + d, 0.0],
         "width": line["width_mm"], "net": "SIG", "role": "d_line"},
        {"start": [x_j, 0.0], "end": [x_j, sol["stub_length_mm"]],
         "width": line["width_mm"], "net": "SIG", "role": "stub"},
    ]
    return {
        "board_l_mm": round(x_j + d + margin, 3),
        "board_w_mm": round(sol["stub_length_mm"] + 2 * margin, 3),
        "centre_y_frac": round(margin / (sol["stub_length_mm"] + 2 * margin), 4),
        "traces": traces,
        "ports": [{"at": [margin, 0.0], "role": "port1", "z0": z0},
                  {"at": [x_j + d, 0.0], "role": "load_end", "z0": z0}],
    }


# ---------------------------------------------------------------------------
# Edge-coupled (parallel-coupled) bandpass
# ---------------------------------------------------------------------------


def _coupled_section_abcd(z0e: float, z0o: float, theta_e, theta_o):
    """2-port ABCD of one parallel-coupled section (diagonal ports; the other
    two open), from the coupled-line 4-port Z-matrix with each mode at its own
    electrical length: ``Z11 = −j(Ze·cotθe + Zo·cotθo)/2``,
    ``Z13 = −j(Ze·cscθe − Zo·cscθo)/2``. With ``θe = θo`` it is the textbook
    homogeneous section."""
    z11 = -0.5j * (z0e / np.tan(theta_e) + z0o / np.tan(theta_o))
    z13 = -0.5j * (z0e / np.sin(theta_e) - z0o / np.sin(theta_o))
    a = z11 / z13
    b = (z11 * z11 - z13 * z13) / z13
    c = 1.0 / z13
    return a, b, c, a


def _inverter_values(g_full: list[float], n: int, fbw: float) -> list[float]:
    """``J_k / Y0`` of the n + 1 admittance inverters (Matthaei / Pozar 8.121)."""
    jz = [math.sqrt(math.pi * fbw / (2.0 * g_full[0] * g_full[1]))]
    for k in range(2, n + 1):
        jz.append(math.pi * fbw / 2.0 / math.sqrt(g_full[k - 1] * g_full[k]))
    jz.append(math.sqrt(math.pi * fbw / (2.0 * g_full[n] * g_full[n + 1])))
    return jz


def _coupled_section(j: float, z0: float, f0: float, su: dict, floors: dict) -> dict:
    """One coupled section: the impedances the inverter needs, and the width
    and gap that give them — or the refusal."""
    z0e = z0 * (1.0 + j + j * j)
    z0o = z0 * (1.0 - j + j * j)
    sol = coupled_line_synthesis.solve_pair(
        z0e, z0o, su["height_mm"], su["copper_mm"], su["eps_r"],
        min_width_mm=floors["min_track_width_mm"],
        min_gap_mm=floors["min_clearance_mm"],
        mask=distributed_mask.pair_mask(su))      # masked where declared (SR-3497)
    sec = {"j_over_y0": round(j, 5),
           "z0e_ohm": round(z0e, 3), "z0o_ohm": round(z0o, 3),
           "coupling_k": round((z0e - z0o) / (z0e + z0o), 5),
           **{k: v for k, v in sol.items()
              if k not in ("z0e_ohm", "z0o_ohm", "model", "width_floor_mm",
                           "gap_floor_mm")}}
    if not sol["feasible"]:
        return {**sec, "length_mm": None}
    # A quarter wave at the mean of the two modes' phase velocities, less the
    # open end's ΔL: each strip of a section ends open, and that end's
    # fringing field reads as ΔL of extra line (SR-3157).
    root = 0.5 * (math.sqrt(sol["eps_eff_even"]) + math.sqrt(sol["eps_eff_odd"]))
    quarter = _C0_MM / (4.0 * f0 * root)
    dl = _open_end_correction_mm(sol["width_mm"], su)
    sec.update({"length_mm": round(quarter - dl, 4),
                "electrical_length_mm": round(quarter, 4),
                "open_end_correction_mm": round(dl, 4),
                "eps_eff": round(root * root, 4),
                **distributed_mask.section_reading(sol, su)})
    return sec


def _bandpass_cascade(sections: list[dict], z0: float, f0: float, fbw: float,
                      f: np.ndarray, modes: list[tuple] | None = None) -> dict:
    """The cascade of the EMITTED sections over ``f``, graded from the swept
    curve: each section with the impedances the pair model reads for its drawn
    width and gap and each mode at its own electrical length — the section's
    ``electrical_length_mm``, which is the drawn copper with the open end's ΔL
    put back (SR-3157). ``modes[i]`` is section i's ``(eps_eff_even,
    eps_eff_odd)`` over ``f``; without it each section's static pair is used
    at every frequency."""
    mats = []
    for i, s in enumerate(sections):
        ee, eo = modes[i] if modes else (s["eps_eff_even"], s["eps_eff_odd"])
        beta_l = 2.0 * np.pi * f / _C0_MM * s["electrical_length_mm"]
        mats.append(_coupled_section_abcd(
            s["achieved_z0e_ohm"], s["achieved_z0o_ohm"],
            beta_l * np.sqrt(ee), beta_l * np.sqrt(eo)))
    a, b, c, d = _chain(mats)
    _s11, s21 = _s_from_abcd(a, b, c, d, z0, z0)
    il = _il_db(s21)
    i0 = int(np.argmin(np.abs(f - f0)))
    i_best = int(np.argmin(il))
    within3 = il <= il[i_best] + 3.0
    j = k = i_best
    while j > 0 and within3[j - 1]:
        j -= 1
    while k < f.size - 1 and within3[k + 1]:
        k += 1
    centre = 0.5 * float(f[j] + f[k])
    edge = fbw * 1.5
    i_lo = int(np.argmin(np.abs(f - f0 * (1 - edge))))
    i_hi = int(np.argmin(np.abs(f - f0 * (1 + edge))))
    return {
        "il_db_at_f0": round(float(il[i0]), 3),
        "min_il_db": round(float(il[i_best]), 3),
        "passband_centre_hz": round(centre, 1),
        "passband_centre_err_pct": round(100.0 * (centre / f0 - 1.0), 3),
        "achieved_fractional_bw_3db": round(float(f[k] - f[j]) / f0, 4),
        "skirt_db_at_1p5bw_low": round(float(il[i_lo]), 2),
        "skirt_db_at_1p5bw_high": round(float(il[i_hi]), 2),
    }


def _bandpass_response(sections: list[dict], z0: float, f0: float, fbw: float,
                       su: dict) -> dict:
    """Independent verify of the bandpass: :func:`_bandpass_cascade`, reported
    with each mode's DISPERSIVE eps_eff where the model covers the filter
    (SR-3393, option 2; :func:`coupled_line_dispersion.cascade_report` says what
    the block carries). Every length was sized, and stays sized, on the static
    values."""
    f = _grid(f0, span=1.2, n=2401)
    return coupled_line_dispersion.cascade_report(
        sections, su, f, f0,
        lambda modes=None: _bandpass_cascade(sections, z0, f0, fbw, f, modes))


def _edge_coupled(req: dict, su: dict, f0: float) -> dict:
    n = int(req.get("order", 3))
    fbw = float(req.get("fractional_bw", 0.0))
    family = req.get("family", "chebyshev")
    z0 = float(req.get("z0_ohm", 50.0))
    if n < 1:
        raise ValueError("order must be >= 1")
    if not 0.0 < fbw < 0.6:
        raise ValueError("fractional_bw must be in (0, 0.6) — the "
                         "parallel-coupled synthesis is a narrowband design")
    if family == "butterworth":
        g, g_load = butterworth_g(n), 1.0
    elif family == "chebyshev":
        g, g_load = chebyshev_g(n, float(req.get("ripple_db", 0.5)))
    else:
        raise ValueError("family must be 'butterworth' or 'chebyshev'")
    g_full = [1.0] + list(g) + [g_load]
    floors = _floors(req)

    # Admittance-inverter prototype (Matthaei/Pozar) → per-section Z0e/Z0o →
    # the width and gap that give both (SR-3119).
    sections = [_coupled_section(j, z0, f0, su, floors)
                for j in _inverter_values(g_full, n, fbw)]
    warnings: list[str] = []
    feed = _line(z0, f0, su, floors)
    out = {
        "structure": "edge_coupled_bandpass",
        "order": n, "family": family, "z0_ohm": z0,
        "fractional_bw": fbw,
        "g_values": [round(v, 5) for v in g_full],
        "sections": sections,
        "floors": floors,
        "coupled_line_model": coupled_line_synthesis.model_block(),
        "warnings": warnings,
    }
    refused = [i + 1 for i, s in enumerate(sections) if not s["feasible"]]
    if refused:
        return {**out, **_bandpass_refusal(sections, refused)}
    # Z0e·Z0o > Z0², so every section is narrower than the feed and the floor
    # refuses a section first; the feed alone can still be too WIDE for the
    # model or the bracket.
    feed_refusal = _line_refusal({"feed": feed})
    if feed_refusal:
        return {**out, "feed": feed, "refused_sections": [], **feed_refusal}
    warnings.append(
        "width_mm and gap_mm are solved for each section's Z0e and Z0o on the "
        f"coupled-microstrip model ({coupled_line_synthesis.MODEL}, "
        f"{distributed_mask.sections_basis(su)}), and each section is "
        "shortened by its strip's open-end ΔL "
        "(open_end_correction_mm); the RESPONSE of this request is not "
        "verified by a field solve — the one fixture that is (2.4 GHz, "
        "10 %, 1.53 mm of eps_r 4.5) reads its centre 2.8 % low on a 0.71 mm "
        "FDTD mesh")
    warnings.append(
        "parallel-coupled topology has an inherent spurious passband near "
        "2·f0 — budget the stopband accordingly")
    geometry = _coupled_geometry(sections, feed)
    spacing_refusal = _spacing_refusal(geometry, sections, floors)
    if spacing_refusal:
        return {**out, "feed": feed, **spacing_refusal}
    verification = _bandpass_response(sections, z0, f0, fbw, su)
    warnings.append(coupled_line_dispersion.basis_warning(verification))
    return {**out, "verification": verification, "geometry": geometry}


def _bandpass_refusal(sections, refused) -> dict:
    """The keys of a bandpass that is not drawn: ``ok: False``, the first
    refusal's ``status`` as ``error``, a ``reason``, and no geometry."""
    first = sections[refused[0] - 1]
    reason = (f"coupled section{'s' if len(refused) > 1 else ''} "
              f"{', '.join(map(str, refused))} of {len(sections)} cannot be "
              f"built: section {refused[0]}: {first['reason']}. Reduce "
              "fractional_bw (weaker end coupling), or use a thicker "
              "dielectric under the filter")
    return {"ok": False, "feasible": False, "error": first["status"],
            "reason": reason, "refused_sections": refused,
            "verification": None, "geometry": None}


def _coupled_geometry(sections, feed) -> dict:
    """Staircase parallel-coupled layout: section k's lower strip and section
    k+1's upper strip are one resonator on one centreline, stepped down by
    (w + gap) each time. Each half is drawn at ITS section's width, so every
    drawn gap is the section's ``gap_mm`` (SR-3119: one trace at the first
    half's width over both used to narrow the next gap wherever the widths
    differ).

    **A width step is set back from the junction by the gap beside it
    (SR-3343).** At the x where section k ends and k+1 begins, two other pieces
    end or begin too: the strip above the first half ends there, and the
    strip below the second half begins there. With the step drawn AT that x,
    the wider strip's corner reached ``|dw| / 2`` towards one of them — the
    feed's corner into the first gap, a resonator's wider half towards the
    end of the strip before — so two separate pieces came closer than the gap
    that was solved and floor-checked, and touched once ``|dw| / 2`` reached
    the gap. The wider strip now starts (or stops) one ``gap_mm`` away from
    that x, the narrower one covering the difference: a strip that WIDENS
    does so a gap past the end of the piece above it, a strip that NARROWS
    does so a gap before the start of the piece below. The corner is then a
    gap away along x, so no two pieces are closer than a section's
    ``gap_mm`` (``min_piece_spacing_mm``; :func:`_piece_spacing` measures it
    off the plan). Every centreline, width, gap and coupled length is as
    solved; what moves is a ``|dw| / 2`` x ``gap_mm`` sliver of copper at each
    step. Moving the step sideways instead (edges flush, the strips off one
    centreline) was field-solved on the SR-3157 fixture and cost 1.4 dB of
    in-band return loss on the gate's mesh and 4.9 dB on a finer one; this
    one reads as the plain staircase did.

    Each galvanically separate piece is its own net (SR-3330): ``SIG_IN`` (the
    input feed and the strip it runs into), ``RES1`` … ``RESn`` (the
    resonators) and ``SIG_OUT``. On one net KiCad reported the n + 1 coupling
    gaps as unrouted connections, and closing any of them shorts the filter.
    """
    margin = 5.0
    z0 = feed["z0_ohm"]
    last = len(sections) - 1

    def piece(k: int) -> str:
        """Net of the piece that section ``k``'s LOWER strip belongs to
        (``k = -1``: the input piece)."""
        return ("SIG_IN" if k < 0 else "SIG_OUT" if k == last
                else f"RES{k + 1}")

    feed_len = round(feed["quarter_wave_mm"] * 0.6, 3)
    traces = []
    x = margin + feed_len
    y = 0.0
    # input feed into the first section's upper strip
    traces.append({"start": [margin, y], "end": [x, y],
                   "width": feed["width_mm"], "net": piece(-1),
                   "role": "feed_in"})
    for i, sec in enumerate(sections):
        l, w, s = sec["length_mm"], sec["width_mm"], sec["gap_mm"]
        y_low = round(y - (w + s), 4)
        x_end = round(x + l, 4)
        traces.append({"start": [x, y], "end": [x_end, y],
                       "width": w, "net": piece(i - 1),
                       "role": f"strip_{i + 1}_upper"})
        traces.append({"start": [x, y_low], "end": [x_end, y_low],
                       "width": w, "net": piece(i),
                       "role": f"strip_{i + 1}_lower"})
        x, y = x_end, y_low
    traces.append({"start": [x, y], "end": [round(x + feed_len, 4), y],
                   "width": feed["width_mm"], "net": piece(last),
                   "role": "feed_out"})
    _set_back_width_steps(traces, [sec["gap_mm"] for sec in sections])
    x = round(x + feed_len, 4)
    y_min = min(min(t["start"][1], t["end"][1]) for t in traces)
    board_w = -y_min + 2 * margin + 1.0
    return {
        "board_l_mm": round(x + margin, 3),
        "board_w_mm": round(board_w, 3),
        # The staircase steps toward -y, so its first row sits near the board's
        # HIGH-y edge and its last near y = 0 (SR-3157: the first row used to be
        # put near y = 0, which drew the rows after the second, the output
        # feed and port 2 off the board and off its ground pour).
        "centre_y_frac": round(1.0 - (margin + 0.5) / board_w, 4),
        "min_piece_spacing_mm": round(min(_piece_spacing(traces).values()), 6),
        "traces": traces,
        "ports": [{"at": [margin, 0.0], "role": "port1", "z0": z0},
                  {"at": [x, y], "role": "port2", "z0": z0}],
    }


def _set_back_width_steps(traces: list[dict], gaps: list[float]) -> None:
    """Move each width step of the staircase plan one gap along x, away from
    the neighbouring piece (SR-3343; in place). ``traces`` is the plan in
    drawing order — the input feed, each section's upper then lower strip,
    the output feed — so two consecutive strips on one net are the two that
    meet end to end; ``gaps`` is each section's ``gap_mm``.

    Section k's upper strip ends, and section k+1's lower strip begins, at
    the x where a strip of section k (or the feed before it) hands over to
    one of section k+1 (or the feed after it). A strip that widens there
    would reach towards the end of section k's upper strip, across gap k: the
    step moves FORWARD by gap k. One that narrows leaves its wider
    predecessor reaching towards the start of section k+1's lower strip,
    across gap k+1: the step moves BACK by gap k+1. A feed has no section
    before (after) it, and a first (last) strip wider than its feed reaches
    towards nothing, so that step stays."""
    for n, (a, b) in enumerate(itertools.pairwise(traces)):
        if a["net"] != b["net"] or a["width"] == b["width"]:
            continue
        k = (n + 1) // 2 - 1            # the section ending at this junction
        if b["width"] > a["width"]:
            shift = gaps[k] if k >= 0 else 0.0
        else:
            shift = -gaps[k + 1] if k + 1 < len(gaps) else 0.0
        a["end"][0] = b["start"][0] = round(a["end"][0] + shift, 4)


def _piece_spacing(traces: list[dict]) -> dict[tuple[str, str], float]:
    """Smallest distance, mm, between the plan rectangles of each pair of
    nets — ``{(net_a, net_b): d}`` in plan order; 0 where two pieces touch or
    overlap. Measured off the copper that is drawn, not the sections."""
    rects = [(t["net"], _strip_rect(t)) for t in traces]
    out: dict[tuple[str, str], float] = {}
    for (na, a), (nb, b) in itertools.combinations(rects, 2):
        if na == nb or a is None or b is None:
            continue
        d = math.hypot(max(a[0] - b[2], b[0] - a[2], 0.0),
                       max(a[1] - b[3], b[1] - a[3], 0.0))
        out[(na, nb)] = min(d, out.get((na, nb), math.inf))
    return out


def _spacing_refusal(geometry: dict, sections: list[dict], floors: dict) -> dict | None:
    """The refusal of a plan whose separate pieces come closer than the
    clearance floor or than the tightest gap the sections were solved for
    (SR-3343) — ``None`` for a plan that honours both. The staircase is drawn
    so that this cannot happen; this is the check that it did not, made on
    the plan's own rectangles, so a layout change that brings two pieces
    together is a refusal and never a shorted board."""
    floor = floors["min_clearance_mm"]
    need = max(floor, min(s["gap_mm"] for s in sections))
    spacing = _piece_spacing(geometry["traces"])
    close = {pair: d for pair, d in spacing.items() if d < need - _EPS_MM}
    if not close:
        return None
    (a, b), d = min(close.items(), key=lambda kv: kv[1])
    how = ("touch" if d <= _EPS_MM else f"are {d:.4f} mm apart")
    return {"ok": False, "feasible": False, "error": "below_clearance_floor",
            "reason": (f"{len(close)} pair{'s' if len(close) > 1 else ''} of "
                       f"separate pieces of the drawn filter come closer than "
                       f"the {need:g} mm it was solved for (floor {floor:g} mm, "
                       f"{floors['min_clearance_mm_source']}): {a} and {b} "
                       f"{how}. The plan is not drawn"),
            "refused_sections": [],
            "piece_spacing_mm": {f"{p}/{q}": round(v, 6)
                                 for (p, q), v in close.items()},
            "verification": None, "geometry": None}


# ---------------------------------------------------------------------------
# Entry point + board emission
# ---------------------------------------------------------------------------


def synthesize_distributed_element(request: dict) -> dict:
    """Synthesize a distributed microstrip structure at ``frequency_hz``.

    Request keys (all structures): ``kind`` — ``quarter_wave_transformer`` |
    ``open_stub_notch`` | ``single_stub_match`` | ``edge_coupled_bandpass``;
    ``frequency_hz``; ``stackup`` — ``{height_mm, eps_r[, copper_mm=0.035]}``
    (the signal-layer→plane geometry the widths are solved on).

    Per kind: transformer — ``source_ohm``/``load_ohm`` (real), ``n_sections``
    (binomial taper when > 1); stub notch — ``z0_ohm``, ``stub_z0_ohm``;
    stub match — ``z0_ohm``, ``load`` ``{'r':, 'x':}``, ``stub`` open|short;
    bandpass — ``order``, ``fractional_bw``, ``family`` butterworth|chebyshev,
    ``ripple_db``, ``z0_ohm``. Every kind: the floors its copper must clear —
    ``min_track_width_mm`` (and, for the bandpass's gaps,
    ``min_clearance_mm``), else ``fab_profile``'s, else the generic profile's
    (0.15 mm); they come back as ``floors``.

    ``stackup`` may declare a solder mask (``mask_thickness_mm`` +
    ``mask_epsilon_r``[, ``mask_over_laminate_mm``]). Every single line is
    then solved for the masked figure (SR-3305): ``impedance_basis: "masked"``,
    ``solved_for``, ``mask_model``. A bandpass's coupled sections are solved
    under it too (SR-3497: ``coupled_sections_basis: "masked"``; ``achieved_*``,
    ``eps_eff_*`` and ``z0e_masked_ohm`` / ``z0o_masked_ohm`` are the masked
    figures, and ``verification`` runs on them). A mask outside the mask model's
    range solves nothing (``mask_status``). With no mask in the stackup the
    request's ``fab_profile`` gives that fab's PUBLISHED coat (SR-3500); with no
    profile, or one that publishes none, every figure is bare copper and
    ``warnings`` says so. ``stackup.solder_mask: False`` states bare copper.
    ``solder_mask_basis`` records which it was.

    Returns ``{ok, structure, ..., verification, warnings, geometry}`` where
    ``verification`` is recomputed from the synthesized dimensions with exact
    ideal-TEM network math (independent of the synthesis formulas) and
    ``geometry`` is the copper plan (``traces`` + ``ports`` in mm) that
    :func:`emit_microstrip_board` turns into a ``.kicad_pcb``. A bandpass's
    ``geometry.min_piece_spacing_mm`` is the smallest distance between two of
    its separate pieces of copper, which is its tightest section gap (SR-3343). An open-ended
    strip is drawn shorter than its electrical length by the Hammerstad
    open-end ΔL, reported as ``open_end_correction_mm`` (the notch's stub, the
    match's open stub, and each coupled section of the bandpass, whose
    ``length_mm`` is the copper and ``electrical_length_mm`` the quarter wave).

    A bandpass's ``verification`` is computed with each mode's DISPERSIVE
    effective permittivity (SR-3393; the copper is sized on the static one and
    does not move): ``eps_eff_basis`` is ``"dispersive"``, ``dispersion`` names
    the model, its validated range and each section's two permittivities at
    f0, and ``quasi_static`` is the same cascade without it. A filter outside
    the model's range reports the quasi-static figures instead, flagged
    (:func:`coupled_line_dispersion.cascade_report`), with a warning.

    A structure with copper the board cannot carry is refused, never drawn:
    ``ok: False``, ``error``, ``reason``, ``verification: None`` and
    ``geometry: None``. For a line of any kind (SR-3158) ``error`` is
    ``below_width_floor`` (the solved width is under the track floor),
    ``outside_model_range`` (the stackup or the width is outside what the
    microstrip model was validated on) or ``unreachable`` (no width in the
    solve's 0.02-10 mm bracket gives the impedance), ``refused_lines`` names
    the lines by role, and each line's record carries its own ``status`` /
    ``reason`` with ``width_mm: None``. For a bandpass's coupled section it is
    one of those or ``below_clearance_floor``, with ``refused_sections``; a
    bandpass whose drawn pieces would come closer than its solved gaps is
    ``below_clearance_floor`` with ``piece_spacing_mm`` (SR-3343).

    A ``single_stub_match`` with ``stub: "short"`` is refused the same way
    with ``error: "shorted_stub_via_unmodelled"`` where its via — which is
    neither drawn nor modelled — would read as more than
    :data:`SHORT_STUB_MAX_VIA_DEG` of extra stub at ``frequency_hz`` by a
    first-order estimate (``shorting_via``: inductance, reactance, equivalent
    length, estimated return loss). ``recommendation`` is the same request
    with ``stub: "open"`` and says whether that one can be built
    (``realizable``, ``best``). Under the limit the shorted stub is drawn,
    with ``shorting_via`` and a warning. INTERIM (SR-3159): this guard stands in
    for a via model.
    """
    req = dict(request)
    kind = req.get("kind")
    if "frequency_hz" not in req:
        raise ValueError("frequency_hz is required")
    f0 = float(req["frequency_hz"])
    if f0 <= 0:
        raise ValueError("frequency_hz must be > 0")
    su = _parse_stackup(req)

    dispatch = {
        "quarter_wave_transformer": _quarter_wave,
        "open_stub_notch": _stub_notch,
        "single_stub_match": _single_stub,
        "edge_coupled_bandpass": _edge_coupled,
    }
    if kind not in dispatch:
        raise ValueError(f"kind must be one of {sorted(dispatch)}")
    result = dispatch[kind](req, su, f0)
    result.setdefault("ok", True)
    result.update({"frequency_hz": f0, "stackup": su})
    distributed_mask.label(result, su, kind, distributed_mask.choice_for(req))
    return result


def _u(tag: str) -> str:
    return str(uuid.uuid5(_NS, tag))


#: Coverage-test slack, mm (well under KiCad's 1 nm grid).
_EPS_MM = 1e-9


def _strip_rect(t: dict) -> tuple | None:
    """``(x0, y0, x1, y1)`` of the flat-ended rectangle a plan trace stands
    for, or ``None`` when it is not axis-aligned (or has no length)."""
    (xa, ya), (xb, yb) = t["start"], t["end"]
    h = t["width"] / 2.0
    if ya == yb and xa != xb:
        return (min(xa, xb), ya - h, max(xa, xb), ya + h)
    if xa == xb and ya != yb:
        return (xa - h, min(ya, yb), xa + h, max(ya, yb))
    return None


def _covered(box: tuple, rects: list) -> bool:
    """Is the axis-aligned ``box`` wholly inside the union of ``rects``?
    Exact for rectangles: the box is cut along every rectangle edge that
    crosses it and each piece's centre is looked up."""
    x0, y0, x1, y1 = box
    xs = sorted({x0, x1, *(v for r in rects for v in (r[0], r[2]) if x0 < v < x1)})
    ys = sorted({y0, y1, *(v for r in rects for v in (r[1], r[3]) if y0 < v < y1)})
    for xa, xb in itertools.pairwise(xs):
        for ya, yb in itertools.pairwise(ys):
            cx, cy = 0.5 * (xa + xb), 0.5 * (ya + yb)
            if not any(r[0] - _EPS_MM <= cx <= r[2] + _EPS_MM
                       and r[1] - _EPS_MM <= cy <= r[3] + _EPS_MM for r in rects):
                return False
    return True


def _flat_end_plan(traces: list[dict]) -> list[dict]:
    """How each plan trace is written so the FABRICATED copper is the
    flat-ended rectangle the synthesis sized (SR-3315).

    KiCad plots a track as a stroke with a round aperture: a half disc of
    radius w/2 beyond each endpoint. Where that half disc lies inside the
    other strips' rectangles (a strip joining an equal or wider one, a stub
    leaving the middle of a line) it adds no copper and the end is left alone.
    Everywhere else — an open end, a port end, the wide side of a width step —
    the segment's endpoint is pulled back by w/2, so its cap ends ON the
    designed end, and a ``w/2 x w`` rectangle of the same net squares the
    corners the cap leaves. The union is the designed rectangle exactly.

    Returns one record per trace: ``start`` / ``end`` (the segment's
    endpoints, ``None`` for a strip too short to keep a segment) and
    ``patches`` (``(x0, y0, x1, y1)`` rectangles; the whole strip when there
    is no segment). A trace that is not axis-aligned is written as a plain
    segment, caps and all (no synthesis here draws one).
    """
    rects = [_strip_rect(t) for t in traces]
    plan = []
    for i, t in enumerate(traces):
        (xa, ya), (xb, yb) = t["start"], t["end"]
        length = math.hypot(xb - xa, yb - ya)
        if length <= 0:
            plan.append({"start": (xa, ya), "end": (xb, yb), "patches": []})
            continue
        h = t["width"] / 2.0
        ux, uy = (xb - xa) / length, (yb - ya) / length
        others = [r for j, r in enumerate(rects)
                  if j != i and r is not None and traces[j]["net"] == t["net"]]
        ends, patches = [], []
        for (ex, ey), sign in (((xa, ya), -1.0), ((xb, yb), 1.0)):
            # the square the cap sits in: from the end to w/2 past it
            fx, fy = ex + sign * ux * h, ey + sign * uy * h
            cap = (min(ex, fx) - abs(uy) * h, min(ey, fy) - abs(ux) * h,
                   max(ex, fx) + abs(uy) * h, max(ey, fy) + abs(ux) * h)
            if rects[i] is not None and _covered(cap, others):
                ends.append((ex, ey))
                continue
            bx, by = ex - sign * ux * h, ey - sign * uy * h     # pulled back
            ends.append((bx, by))
            patches.append((min(ex, bx) - abs(uy) * h, min(ey, by) - abs(ux) * h,
                            max(ex, bx) + abs(uy) * h, max(ey, by) + abs(ux) * h))
        if rects[i] is None:
            # not axis-aligned: the caps cannot be squared with rectangles
            plan.append({"start": (xa, ya), "end": (xb, yb), "patches": []})
        elif len(patches) * h >= length - _EPS_MM:
            plan.append({"start": None, "end": None, "patches": [rects[i]]})
        else:
            plan.append({"start": ends[0], "end": ends[1], "patches": patches})
    return plan


#: The zone settings a current KiCad writes for a solid pour. Without
#: ``filled_areas_thickness no`` KiCad 10 takes the stored fill for a legacy
#: stroked one ("Legacy zone fill strategy is not supported anymore") and
#: grows it by ``min_thickness / 2`` — 0.125 mm past where the file puts it.
_ZONE_SETTINGS = (
    "\t\t(connect_pads (clearance 0.5))",
    "\t\t(min_thickness 0.25)",
    "\t\t(filled_areas_thickness no)",
    "\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5))",
)


def _net_table(traces: list[dict]) -> dict[str, int]:
    """``{net name: net number}``: the traces' nets from 1 in the order the
    plan first names them, then the pour's ``GND``."""
    names = list(dict.fromkeys(t["net"] for t in traces if t["net"] != GROUND_NET))
    return {name: i for i, name in enumerate([*names, GROUND_NET], start=1)}


def emit_microstrip_board(result: dict, out_path: Path | str) -> dict:
    """Write ``result['geometry']`` as a deterministic 2-layer ``.kicad_pcb``.

    The board is the openEMS-fixture shape (``make_return_path.py`` family):
    signal traces on F.Cu over a B.Cu GND pour, the synthesis stackup in the
    file's stackup block. The pour is the plan's extent
    (``geometry.board_l_mm`` x ``board_w_mm``); Edge.Cuts is
    :data:`EDGE_CLEARANCE_MM` outside it on every side, with its low corner at
    the origin, so the pour starts at ``(0.5, 0.5)`` and nothing is at a
    negative coordinate (a page-based plot clips what is). Geometry-plan
    coordinates are centreline-relative; they land at ``centre_y_frac ×
    board_w`` from the pour's low-y edge — ``plan_offset_mm`` in the return is
    the ``(dx, dy)`` that takes a plan point to the board.

    The board passes KiCad's DRC as written and after a refill (SR-3330): the
    pour keeps the edge clearance from the outline, and the zone has the
    settings KiCad itself writes (without ``filled_areas_thickness no`` KiCad
    reads a stored fill as a legacy stroked one and grows it by half the
    zone's minimum width). A refill rounds the pour's four corners by that
    half width, 0.125 mm, and moves its sides by 0.5 um. Each net the plan's
    traces name is declared (one, ``SIG``, for every kind but the bandpass, whose pieces are
    separate nets); ``GND`` is the pour's. The one thing DRC still says is the
    ``isolated_copper`` WARNING: the board has no pad or via, so nothing ties
    the pour to anything.

    The copper KiCad plots is each plan trace's FLAT-ended rectangle (SR-3315):
    a strip is a ``segment`` (so the net, its width and the track readers
    still see it) whose endpoint is pulled back by w/2 wherever its round end
    cap would add copper, with a ``gr_poly`` of the same net squaring that end
    — see :func:`_flat_end_plan`. A segment therefore reads w/2 SHORTER than
    its strip per squared end; the plan's ``traces`` carry the copper lengths.

    UUIDv5-seeded — same result → byte-identical file. Returns
    ``{path, board_l_mm, board_w_mm, n_traces, n_segments,
    n_flat_end_polygons, nets, ground_pour, plan_offset_mm, ports}`` (ports
    in board coordinates — the FDTD port sites; ``n_traces`` counts the plan's
    strips; ``nets`` is the board's net table by name; ``board_l_mm`` /
    ``board_w_mm`` are the BOARD's, i.e. the Edge.Cuts rectangle from the
    origin, twice the edge clearance more than the plan's extent;
    ``ground_pour`` gives the pour's ``edge_clearance_mm`` and ``rect_mm``
    ``[x0, y0, x1, y1]``).
    """
    geo = result.get("geometry")
    if not geo:
        raise ValueError("result carries no geometry block"
                         + (f" (refused: {result['reason']})"
                            if result.get("ok") is False else ""))
    su = result["stackup"]
    bl, bw = geo["board_l_mm"], geo["board_w_mm"]
    c = EDGE_CLEARANCE_MM
    # plan -> board: the pour's low corner sits at (c, c), the plan's
    # centreline centre_y_frac x board_w above the pour's low-y edge
    x0, y0 = c, round(geo["centre_y_frac"] * bw + c, 4)
    ol, ow = round(bl + 2 * c, 6), round(bw + 2 * c, 6)     # the outline

    flat = _flat_end_plan(geo["traces"])
    nets = _net_table(geo["traces"])

    def num(v: float) -> float:
        return round(v, 6) + 0.0          # KiCad's grid is 1 nm; no "-0.0"

    def seg(t, i):
        if flat[i]["start"] is None:
            return []
        (x1, y1), (x2, y2) = flat[i]["start"], flat[i]["end"]
        net = nets[t["net"]]
        line = (f'\t(segment (start {num(x1 + x0)} {num(y1 + y0)}) '
                f'(end {num(x2 + x0)} {num(y2 + y0)}) '
                f'(width {t["width"]}) (layer "F.Cu") (net {net}) '
                f'(uuid "{_u(f"seg-{i}")}"))')
        return [line]

    def patches(t, i):
        net = nets[t["net"]]
        out = []
        for k, rect in enumerate(flat[i]["patches"]):
            ax, bx = num(rect[0] + x0), num(rect[2] + x0)
            ay, by = num(rect[1] + y0), num(rect[3] + y0)
            out.append(
                f'\t(gr_poly (pts (xy {ax} {ay}) (xy {bx} {ay}) (xy {bx} {by}) '
                f'(xy {ax} {by})) (stroke (width 0) (type solid)) (fill yes) '
                f'(layer "F.Cu") (net {net}) (uuid "{_u(f"flat-{i}-{k}")}"))')
        return out

    def edge(ax, ay, bx, by, tag):
        return (f'\t(gr_line (start {ax} {ay}) (end {bx} {by}) '
                f'(stroke (width 0.1) (type solid)) (layer "Edge.Cuts") '
                f'(uuid "{_u(tag)}"))')

    px1, py1 = num(bl + c), num(bw + c)
    rect = f"(xy {c} {c}) (xy {px1} {c}) (xy {px1} {py1}) (xy {c} {py1})"
    mask_rows, mask_front, mask_back = distributed_mask.stackup_text(su)   # SR-3305
    lines = [
        "(kicad_pcb",
        "\t(version 20241229)",
        '\t(generator "kicad_mcp_distributed_elements")',
        f"\t(general (thickness {round(su['height_mm'] + 2 * su['copper_mm'], 3)}))",
        '\t(paper "A4")',
        "\t(layers",
        '\t\t(0 "F.Cu" signal)',
        '\t\t(31 "B.Cu" signal)',
        *mask_rows,
        '\t\t(44 "Edge.Cuts" user)',
        "\t)",
        "\t(setup",
        "\t\t(stackup",
        *mask_front,
        f'\t\t\t(layer "F.Cu" (type "copper") (thickness {su["copper_mm"]}))',
        dielectric_layer_sexpr("dielectric 1",
                               thickness_mm=su["height_mm"],
                               epsilon_r=su["eps_r"],
                               loss_tangent=su.get("loss_tangent"),
                               material=su.get("material")),
        f'\t\t\t(layer "B.Cu" (type "copper") (thickness {su["copper_mm"]}))',
        *mask_back,
        "\t\t)",
        "\t)",
        '\t(net 0 "")',
        *[f'\t(net {i} "{sexpr.escape(name)}")' for name, i in nets.items()],
        *[ln for i, t in enumerate(geo["traces"]) for ln in seg(t, i)],
        *[ln for i, t in enumerate(geo["traces"]) for ln in patches(t, i)],
        (f'\t(zone (net {nets[GROUND_NET]}) (net_name "{GROUND_NET}") '
         '(layer "B.Cu")'),
        f'\t\t(uuid "{_u("gnd-pour")}")',
        "\t\t(hatch edge 0.5)",
        *_ZONE_SETTINGS,
        f"\t\t(polygon (pts {rect}))",
        f'\t\t(filled_polygon (layer "B.Cu") (pts {rect})))',
        edge(0, 0, ol, 0, "edge-bottom"),
        edge(ol, 0, ol, ow, "edge-right"),
        edge(ol, ow, 0, ow, "edge-top"),
        edge(0, ow, 0, 0, "edge-left"),
        ")",
    ]
    out = Path(out_path)
    out.write_text("\n".join(lines) + "\n")
    return {
        "path": str(out), "board_l_mm": ol, "board_w_mm": ow,
        "n_traces": len(geo["traces"]),
        "n_segments": sum(f["start"] is not None for f in flat),
        "n_flat_end_polygons": sum(len(f["patches"]) for f in flat),
        "nets": dict(nets),
        "ground_pour": {"edge_clearance_mm": EDGE_CLEARANCE_MM,
                        "rect_mm": [c, c, px1, py1]},
        "plan_offset_mm": [x0, y0],
        "ports": [{**p, "at": [round(p["at"][0] + x0, 4),
                               round(p["at"][1] + y0, 4)]}
                  for p in geo["ports"]],
    }
