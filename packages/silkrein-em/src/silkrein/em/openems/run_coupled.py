"""A coupled pair: its extraction and ``simulate_coupled_lines``.

Split out of :mod:`run` (SR-1832); re-exported there.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Optional

import numpy as np
from silkrein.analysis.analysis.impedance import (
    differential_z0_microstrip,
    differential_z0_stripline,
)
from silkrein.analysis.analysis.pdn import _parse_pcb

from .health import run_engine_logged, worst_engine_health
from .mesh import add_edge, lambda_resolution_mm
from .ports import set_microstrip_boundaries, set_stripline_boundaries
from .rig_mask import declared, summary_of
from .run_board import (
    _dielectric_gap,
    _new_fdtd,
    _require_backend,
    _stackup_source,
    _stripline_gap,
)
from .run_sparams import (
    mixed_mode_transform,
    renormalize_sparams,
)
from .workdir import manages_sim_workdir

# ---------------------------------------------------------------------------
# D4: Coupled-line board fixture parser (symmetric pair over ground)
# ---------------------------------------------------------------------------


def _extract_coupled_lines(pcb_path) -> dict:
    """Pull the coupled-line geometry: two parallel traces over a ground plane.

    Expects nets ``/DP`` (or ``DP``) and ``/DN`` (or ``DN``).  Both traces must
    be x-propagating with the same length and width; the gap is measured from
    their y-centre-to-centre distance minus the trace width.

    Returns a dict with keys: ``x0, x1, yA, yB, width_mm, gap_mm, eps_r,
    h_mm, sub_xmin, sub_xmax, sub_ymin, sub_ymax``.
    """
    pcb = _parse_pcb(pcb_path)
    net_names = pcb["net_names"]
    name_to_id: dict[str, int] = {n: i for i, n in net_names.items()}

    def _lookup(candidates: list[str]) -> tuple[int, str]:
        for c in candidates:
            if c in name_to_id:
                return name_to_id[c], c
        raise ValueError(f"none of {candidates!r} found in board nets; "
                         f"available: {sorted(name_to_id)}")

    dp_id, dp_name = _lookup(["DP", "/DP", "diff_p", "TXP", "DIFF_P"])
    dn_id, dn_name = _lookup(["DN", "/DN", "diff_n", "TXN", "DIFF_N"])

    def _segs(net_id: int):
        return [t for t in pcb["tracks"] if t.net_id == net_id and t.width_mm > 0]

    segs_a = _segs(dp_id)
    segs_b = _segs(dn_id)
    if not segs_a:
        raise ValueError(f"no routed trace on {dp_name!r}")
    if not segs_b:
        raise ValueError(f"no routed trace on {dn_name!r}")

    w = segs_a[0].width_mm
    if abs(segs_b[0].width_mm - w) > 0.001:
        raise ValueError("coupled-line traces must have equal width")

    xs_a = [c for s in segs_a for c in (s.start[0], s.end[0])]
    ys_a = [c for s in segs_a for c in (s.start[1], s.end[1])]
    xs_b = [c for s in segs_b for c in (s.start[0], s.end[0])]
    ys_b = [c for s in segs_b for c in (s.start[1], s.end[1])]

    x0 = min(min(xs_a), min(xs_b))
    x1 = max(max(xs_a), max(xs_b))
    yA = (min(ys_a) + max(ys_a)) / 2.0
    yB = (min(ys_b) + max(ys_b)) / 2.0

    # edge-to-edge gap between the two traces
    y_lo, y_hi = sorted([yA, yB])
    gap_mm = (y_hi - y_lo) - w  # centre separation minus one trace width
    if gap_mm < 0.0:
        raise ValueError("traces overlap — gap_mm < 0; check board geometry")

    # Microstrip vs stripline is read off the stackup, not a caller flag
    # (issue SR-609): a strip with copper above AND below is stripline, and its
    # reference dimension is the plane-to-plane separation b, not the thinnest
    # dielectric. ``ref_sep_mm`` is whichever of (h, b) the coupling model for
    # this kind takes, so callers can stay kind-agnostic where it doesn't matter.
    signal_layer = segs_a[0].layer
    if any(s.layer != signal_layer for s in segs_a + segs_b):
        msg = "coupled-line traces must share one copper layer"
        raise ValueError(msg)
    sl = _stripline_gap(pcb_path, signal_layer)
    if sl is not None:
        eps_r, b_mm, z_strip = sl
        kind, ref_sep, h = "stripline", b_mm, None
    else:
        eps_r, h = _dielectric_gap(pcb_path, signal_layer)
        kind, ref_sep, b_mm, z_strip = "microstrip", h, None, None

    # substrate bounding box from all copper
    bxs, bys = list(xs_a) + list(xs_b), list(ys_a) + list(ys_b)
    for z in pcb["zones"]:
        for px, py in z.outline:
            bxs.append(px); bys.append(py)

    return {
        "x0": x0, "x1": x1,
        "yA": yA, "yB": yB,
        "width_mm": w, "gap_mm": gap_mm,
        "eps_r": eps_r, "h_mm": h,
        "kind": kind, "signal_layer": signal_layer,
        "ref_sep_mm": ref_sep, "b_mm": b_mm, "z_strip_mm": z_strip,
        "nets": (dp_name, dn_name),
        "stackup_source": _stackup_source(pcb_path),
        "sub_xmin": min(bxs), "sub_xmax": max(bxs),
        "sub_ymin": min(bys), "sub_ymax": max(bys),
    }


# ---------------------------------------------------------------------------
# D4: Full-wave coupled-line / diff-pair simulation
# ---------------------------------------------------------------------------


class _CoupledRun:
    """SR-1850 — the state simulate_coupled_lines threads through its stages.

    One instance per call: the inputs, the pair geometry, the frequency grid and the
    port-wave arrays the four solver runs fill. The three closures are methods; each
    binds the attributes it touches to the local names its body always used.
    """

    def __init__(self, pcb_path, f_max_hz, lambda_frac, end_criteria, n_freq, nr_timesteps,
                 sim_dir, verbose):
        self.pcb_path, self.f_max_hz, self.lambda_frac = pcb_path, f_max_hz, lambda_frac
        self.end_criteria, self.n_freq, self.nr_timesteps = end_criteria, n_freq, nr_timesteps
        self.sim_dir, self.verbose = sim_dir, verbose
        self.healths: list[dict] = []      # one engine-health dict per excitation
        self.S4 = None
        self.all_uf_inc = None
        self.all_uf_ref = None
        self.analytic_note = None
        self.coat = None                   # the declared mask over the pair (#102)
        self.eps_r = None
        self.f = None
        self.fi = None
        self.gap = None
        self.geom = None
        self.h = None
        self.hw = None
        self.kind = None
        self.line = None
        self.max_gain_db = None
        self.meas_shift = None
        self.mm = None
        self.path = None
        self.recip_max_db = None
        self.ref_sep = None
        self.res = None
        self.s4_line_freq_first = None
        self.scd_max_db = None
        self.sdc_max_db = None
        self.sdd21_db = None
        self.stride = None
        self.w = None
        self.x0 = None
        self.x1 = None
        self.yA = None
        self.yB = None
        self.z_strip = None
        self.zdiff_analytic = None

    # Port layout (1-indexed in openEMS):
    #   1 = line A near (x0 side, y=yA)
    #   2 = line B near (x0 side, y=yB)
    #   3 = line A far  (x1 side, y=yA)
    #   4 = line B far  (x1 side, y=yB)
    #
    # Each MSL port spans from the trace end to the midpoint in x, traces the
    # trace width in y, and z from ground to trace.

    def _build_and_run(self, driven_port_idx: int) -> list:
        """Build a fresh FDTD model with port ``driven_port_idx`` (0-based) driven.
        Returns the 4 CalcPort'd port objects after the run."""
        from CSXCAD import ContinuousStructure
        f_max_hz, end_criteria = self.f_max_hz, self.end_criteria
        nr_timesteps, verbose, eps_r, f = self.nr_timesteps, self.verbose, self.eps_r, self.f
        geom, h, hw, kind, meas_shift = self.geom, self.h, self.hw, self.kind, self.meas_shift
        path, ref_sep, res, x0, x1 = self.path, self.ref_sep, self.res, self.x0, self.x1
        yA, yB, z_strip, _line_metrics = self.yA, self.yB, self.z_strip, self._line_metrics
        FDTD = _new_fdtd(nr_timesteps, end_criteria, f_max_hz)
        CSX = ContinuousStructure()
        FDTD.SetCSX(CSX)
        if kind == "stripline":
            set_stripline_boundaries(FDTD)
        else:
            set_microstrip_boundaries(FDTD)
        mesh = CSX.GetGrid()
        mesh.SetDeltaUnit(1e-3)

        # Geometry. Microstrip: substrate 0→h, ground = the PEC z-min boundary,
        # open air above. Stripline: substrate fills 0→b and BOTH z faces are
        # PEC planes, so there is no air region at all. In neither case is the
        # metal drawn here — the port objects add the strip boxes themselves.
        z_top = ref_sep if kind == "stripline" else h
        substrate = CSX.AddMaterial("substrate", epsilon=eps_r)
        substrate.AddBox(
            [geom["sub_xmin"], geom["sub_ymin"], 0.0],
            [geom["sub_xmax"], geom["sub_ymax"], z_top], priority=0,
        )
        trace = CSX.AddMetal("trace")
        coat_z = self.coat.paint(
            CSX, np, h_mm=h, strips=[(x0, y - hw, x1, y + hw) for y in (yA, yB)],
            board=(geom["sub_xmin"], geom["sub_ymin"], geom["sub_xmax"], geom["sub_ymax"]),
        ) if self.coat else []

        # Mesh: x along the line; y fine across each trace, smooth between;
        # z through the dielectric (+ open air above, microstrip only).
        xc = 0.5 * (x0 + x1)
        add_edge(mesh, "x", x0, res)
        add_edge(mesh, "x", x1, res)
        mesh.SmoothMeshLines("x", res)
        for yc in (yA, yB):
            add_edge(mesh, "y", yc - hw, res)
            add_edge(mesh, "y", yc + hw, res)
        mesh.SmoothMeshLines("y", res / 4.0)
        mesh.AddLine("y", [geom["sub_ymin"], geom["sub_ymax"]])
        mesh.SmoothMeshLines("y", res)
        if kind == "stripline":
            # Resolve each half-height, and force a line ON the strip plane —
            # the field is symmetric about it, so a cell straddling z_strip
            # smears the very discontinuity the port integrates across.
            mesh.AddLine("z", np.linspace(0.0, z_strip, 4))
            mesh.AddLine("z", np.linspace(z_strip, ref_sep, 4))
        else:
            mesh.AddLine("z", [*np.linspace(0.0, h, 5), *coat_z])
            mesh.AddLine("z", h + max(10.0 * h, 2.0))
        mesh.SmoothMeshLines("z", res)

        # Four MSL ports.  openEMS port indices are 1-based; driven_port_idx
        # is 0-based so we pass ``excite=-1`` for port driven_port_idx+1.
        port_defs = [
            # (port_id, x_span_lo, x_span_hi, y_center)
            (1, x0, xc, yA),  # line A near
            (2, x0, xc, yB),  # line B near
            (3, x1, xc, yA),  # line A far (x1 is the outer end)
            (4, x1, xc, yB),  # line B far
        ]
        ports = []
        for idx, (pid, xlo, xhi, yc) in enumerate(port_defs):
            excite_val = -1 if idx == driven_port_idx else 0
            # For the "far" ports (idx 2,3) the span goes from x1 inward to xc;
            # AddMSLPort's first corner must be the outer end (the reference
            # plane) and the second corner the inner end (the line side).
            # For near ports propagation direction is +x, for far ports -x —
            # but since xlo vs xhi already reflect that we just specify
            # prop_dir accordingly.
            prop_dir = "x"
            if kind == "stripline":
                # StripLinePort integrates E both up and down from the strip,
                # so its box is FLAT at the strip plane (the constructor raises
                # if start/stop differ in the height direction) and the
                # plane-to-plane separation is passed as `height`. The MSL
                # port's trace→ground span would capture only the lower half
                # of a buried strip's field.
                p = FDTD.AddStripLinePort(
                    pid, trace,
                    [xlo, yc - hw, z_strip], [xhi, yc + hw, z_strip],
                    prop_dir, "z", ref_sep,
                    excite=excite_val,
                    FeedShift=10.0 * res,
                    MeasPlaneShift=meas_shift,
                    priority=10,
                )
            else:
                p = FDTD.AddMSLPort(
                    pid, trace,
                    [xlo, yc - hw, h], [xhi, yc + hw, 0.0],
                    prop_dir, "z",
                    excite=excite_val,
                    FeedShift=10.0 * res,
                    MeasPlaneShift=meas_shift,
                    priority=10,
                )
            ports.append(p)

        import os
        run_path = os.path.join(path, f"ex{driven_port_idx + 1}")
        os.makedirs(run_path, exist_ok=True)
        # SR-942 cwd guard + SR-2191 abort/progress hooks live in engine_call,
        # under run_engine_logged — which reads the engine's energy trace and
        # refuses an excitation that ended at its peak (SR-3499).
        self.healths.append(run_engine_logged(
            FDTD, run_path, end_criteria=end_criteria,
            nr_timesteps=nr_timesteps, verbose=verbose))

        # Line metrics BEFORE the 50 Ω pass, and from inside this scope.
        #
        # ⚠ Both traps here are load-bearing (MEASURED — the first version
        # segfaulted the engine run at ports.py:1086):
        #   1. ``MSLPort``/``StripLinePort.ReadUIData`` dereference
        #      ``self.CSX.GetGrid()``. ``CSX``/``FDTD`` are locals of this
        #      function, so a CalcPort issued after it returns reads a freed
        #      structure — a SEGFAULT, not an exception, and no ``try`` catches
        #      it. It must happen while those references are alive.
        #   2. CalcPort overwrites ``uf_ref``/``uf_inc``, so the un-referenced
        #      call has to come FIRST and the 50 Ω pass after it, or the
        #      harvested wave amplitudes would silently be the wrong ones.
        metrics = _line_metrics(ports[0], run_path) if driven_port_idx == 0 \
            else None

        # ⚠ 50 ohm, always. Normalising to each port's own Z_ref instead
        # (``ref_impedance=None``) was TRIED for SR-590's eps_r arm, to remove the
        # mismatch term the theory warns about — it produces a NON-RECIPROCAL
        # S-matrix (5.8-22.9 dB vs the 1 dB bar) and gave 0.0829/0.0692/0.0502
        # for one geometry across three runs. Z_ref is a frequency-dependent
        # complex array, so using it as a reference impedance is not a valid
        # renormalisation. The reciprocity check caught it; don't re-add the knob.
        for p in ports:
            p.CalcPort(run_path, f, ref_impedance=50.0)
        return ports, run_path, metrics

    def _line_metrics(self, port, run_path) -> dict | None:
        """Single-line Z0 / εeff from the driven port's own field-derived
        quantities — the known-answer control (issue SR-609).

        ``CalcPort`` **without** a 50 Ω reference leaves ``Z_ref`` as the line's
        own characteristic impedance and ``beta`` as the propagation constant,
        giving ``εeff = (β·c/ω)²`` — the same extraction
        :func:`simulate_microstrip` validates against.

        For **stripline this is a hard known-answer**: the medium is homogeneous,
        so εeff must equal εr exactly (no partial air filling, no fitted
        formula). Microstrip has no such identity — its εeff is a fit — which is
        why the stripline rig gets a stronger acceptance test than the
        microstrip one it was derived from.

        Call only from inside ``_build_and_run`` — see the CSX-lifetime trap
        documented there.
        """
        f_max_hz, f = self.f_max_hz, self.f
        try:
            from openEMS.physical_constants import C0
            port.CalcPort(run_path, f)
            band = (f >= 0.2 * f_max_hz) & (f <= 0.8 * f_max_hz)
            z0_arr = np.real(np.atleast_1d(port.Z_ref))
            beta = np.real(np.atleast_1d(port.beta))
            omega = 2.0 * math.pi * f
            eps_arr = (beta * C0 / omega) ** 2
            sel = band if z0_arr.size == f.size else slice(None)
            return {
                "z0_ohm": round(float(np.mean(z0_arr[sel])), 3),
                "eps_eff": round(float(np.mean(eps_arr[sel])), 4),
            }
        except Exception:      # binding differences must not kill the run
            return None

    def _to_db_list(self, arr2d):
        """arr2d shape (n_freq, 2, 2) → list of [[a,b],[c,d]] in dB at sampled f."""
        n_freq, stride = self.n_freq, self.stride
        return [
            [[round(float(20.0 * np.log10(np.abs(arr2d[k, r, c]) + 1e-30)), 3)
              for c in range(2)] for r in range(2)]
            for k in range(0, n_freq, stride)
        ]

    def setup(self):
        """Backend check, the pair's geometry, the mesh resolution, the frequency grid, arrays."""
        pcb_path, f_max_hz, lambda_frac = self.pcb_path, self.f_max_hz, self.lambda_frac
        n_freq, sim_dir, all_uf_inc = self.n_freq, self.sim_dir, self.all_uf_inc
        all_uf_ref, eps_r, f, gap = self.all_uf_ref, self.eps_r, self.f, self.gap
        geom, h, hw, kind, meas_shift = self.geom, self.h, self.hw, self.kind, self.meas_shift
        path, ref_sep, res, w, x0 = self.path, self.ref_sep, self.res, self.w, self.x0
        x1, yA, yB, z_strip = self.x1, self.yA, self.yB, self.z_strip
        _err = _require_backend()
        if _err is not None:
            return _err

        try:
            geom = _extract_coupled_lines(pcb_path)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}

        eps_r = geom["eps_r"]
        kind = geom["kind"]
        if kind == "microstrip":                    # a buried strip has no mask over it
            self.coat = declared(pcb_path, geom["signal_layer"], geom["nets"])
        # Reference dimension: microstrip h (trace→plane), stripline b (plane→plane).
        ref_sep = geom["ref_sep_mm"]
        h = geom["h_mm"]
        z_strip = geom["z_strip_mm"]
        w = geom["width_mm"]
        gap = geom["gap_mm"]
        x0, x1 = geom["x0"], geom["x1"]
        yA, yB = geom["yA"], geom["yB"]
        res = lambda_resolution_mm(f_max_hz, eps_r, n=lambda_frac)

        # We run 4 excitations (one per port) and collect all port waves each time.
        # S[i,j] = (reflected wave at port i) / (incident wave at port j).
        # Each FDTD run drives port j and measures uf_ref at all ports.

        # ⚠ MUST be absolute. openEMS's Run() chdirs into the sim path and then
        # string-compares it against os.getcwd(), so a RELATIVE sim_dir raises
        # "Current working directory is different from `sim_path`" — an error whose
        # text points at the engine developers rather than at the caller. MEASURED:
        # it killed a study run on its first point.
        # (mkdtemp is already absolute; @manages_sim_workdir supplies it — SR-867.)
        path = str(Path(sim_dir).resolve())
        f = np.linspace(max(1e6, f_max_hz / 100.0), f_max_hz, n_freq)

        # Column j of the S-matrix assembled from the j-th excitation run.
        # Shape: (4, 4, n_freq) — [row_port, excite_port, freq]
        all_uf_ref = np.zeros((4, 4, n_freq), dtype=complex)
        all_uf_inc = np.zeros((4, 4, n_freq), dtype=complex)

        hw = 0.5 * w
        half_len = 0.5 * (x1 - x0)
        meas_shift = half_len / 3.0
        self.all_uf_inc, self.all_uf_ref, self.eps_r, self.f = all_uf_inc, all_uf_ref, eps_r, f
        self.gap, self.geom, self.h, self.hw, self.kind = gap, geom, h, hw, kind
        self.meas_shift, self.path, self.ref_sep, self.res = meas_shift, path, ref_sep, res
        self.w, self.x0, self.x1, self.yA, self.yB, self.z_strip = w, x0, x1, yA, yB, z_strip

    def drive(self):
        """Drive each of the four ports in turn and collect the port waves (four solver runs)."""
        all_uf_inc, all_uf_ref, line = self.all_uf_inc, self.all_uf_ref, self.line
        _build_and_run = self._build_and_run
        # Drive each port in turn.
        line = None
        for driven_j in range(4):
            ports, _run_path, metrics = _build_and_run(driven_j)
            for i, p in enumerate(ports):
                all_uf_ref[i, driven_j, :] = p.uf_ref
                all_uf_inc[i, driven_j, :] = p.uf_inc
            if metrics is not None:
                line = metrics
        self.line = line

    def post(self):
        """S-matrix, mixed-mode transform, the line re-reference and the invariant checks."""
        n_freq, S4, all_uf_inc = self.n_freq, self.S4, self.all_uf_inc
        all_uf_ref, analytic_note, eps_r = self.all_uf_ref, self.analytic_note, self.eps_r
        f, fi, gap, h, kind, line = self.f, self.fi, self.gap, self.h, self.kind, self.line
        max_gain_db, mm, recip_max_db = self.max_gain_db, self.mm, self.recip_max_db
        ref_sep, s4_line_freq_first = self.ref_sep, self.s4_line_freq_first
        scd_max_db, sdc_max_db, sdd21_db = self.scd_max_db, self.sdc_max_db, self.sdd21_db
        stride, w, zdiff_analytic = self.stride, self.w, self.zdiff_analytic
        # Assemble S4[i,j,f] = uf_ref[i,j,f] / uf_inc[j,j,f]
        # (incident wave denominator uses the driven port's own uf_inc)
        S4 = np.zeros((4, 4, n_freq), dtype=complex)
        for j in range(4):
            denom = all_uf_inc[j, j, :]
            for i in range(4):
                S4[i, j, :] = all_uf_ref[i, j, :] / (denom + 1e-30)

        # Shape convention for mixed_mode_transform: (N, 4, 4) with freq first.
        S4_freq_first = np.transpose(S4, (2, 0, 1))  # (n_freq, 4, 4)
        mm = mixed_mode_transform(S4_freq_first)

        # Line-referenced S-matrix (issue SR-648). The 50 Ω reading of max_f|S21|
        # carries a mismatch term whenever the line's own Z0 differs from 50 Ω, and
        # that term moves with anything that moves Z0 — including εr at fixed
        # geometry. Re-referencing to the measured line impedance removes it, so
        # `s4_line_db` is the coupling an actually-matched system would see.
        # Reciprocity is re-checked on the result below: a renormalisation must
        # preserve it, and that is exactly what the naive CalcPort route failed.
        s4_line_freq_first = None
        if line and line.get("z0_ohm", 0) > 0:
            try:
                s4_line_freq_first = renormalize_sparams(
                    S4_freq_first, 50.0, float(line["z0_ohm"]))
            except (ValueError, np.linalg.LinAlgError):
                s4_line_freq_first = None

        # --- Physical invariant checks -----------------------------------------
        # (a) Reciprocity: |S_ij| ≈ |S_ji| in dB
        recip_errs = []
        for i in range(4):
            for j in range(i + 1, 4):
                diff_db = np.max(np.abs(
                    20.0 * np.log10(np.abs(S4[i, j, :]) + 1e-30) -
                    20.0 * np.log10(np.abs(S4[j, i, :]) + 1e-30)
                ))
                recip_errs.append(float(diff_db))
        recip_max_db = max(recip_errs)

        # (b) Passivity: no gain — max |S_ij| ≤ 1 → max singular value of S4(f)
        max_gain_db = float(np.max(20.0 * np.log10(np.abs(S4) + 1e-30)))

        # (c) Mode conversion Sdc/Scd should be small for a symmetric pair.
        sdc_max_db = float(np.max(20.0 * np.log10(np.abs(mm["Sdc"]) + 1e-30)))
        scd_max_db = float(np.max(20.0 * np.log10(np.abs(mm["Scd"]) + 1e-30)))

        # Differential through |Sdd21| (port 1 drive → port 2 observe in the diff
        # port numbering, i.e. mm["Sdd"][freq, 1, 0])
        sdd21_db = 20.0 * np.log10(np.abs(mm["Sdd"][:, 1, 0]) + 1e-30)

        # Closed-form reference for differential Z0 — must follow the kind, or a
        # stripline measurement gets graded against a microstrip formula.
        if kind == "stripline":
            zdiff_analytic = differential_z0_stripline(w, ref_sep, 0.035, gap, eps_r)
            analytic_note = ("quasi-static 2-D boundary-element pair, centred "
                             "between the planes (analysis.line_models)")
        else:
            zdiff_analytic = differential_z0_microstrip(w, h, 0.035, gap, eps_r)
            analytic_note = ("Hammerstad-Jensen microstrip x the odd-mode ratio "
                             "of a quasi-static 2-D boundary-element pair "
                             "(analysis.line_models)")
            if self.coat and self.coat.basis == "masked":
                zdiff_analytic *= self.coat.pair_ratios(w, gap)[0]
                analytic_note += ", times the odd mode's masked / bare ratio of that solve"

        # SR-2197: no down-sampling — the caller's `n_freq` is the grid it gets.
        stride = 1
        fi = f
        self.S4, self.analytic_note, self.fi = S4, analytic_note, fi
        self.max_gain_db, self.mm, self.recip_max_db = max_gain_db, mm, recip_max_db
        self.s4_line_freq_first, self.scd_max_db = s4_line_freq_first, scd_max_db
        self.sdc_max_db, self.sdd21_db, self.stride = sdc_max_db, sdd21_db, stride
        self.zdiff_analytic = zdiff_analytic

    def result(self):
        """The result dict."""
        n_freq, S4, analytic_note, eps_r = self.n_freq, self.S4, self.analytic_note, self.eps_r
        fi, gap, geom, h, kind = self.fi, self.gap, self.geom, self.h, self.kind
        line, max_gain_db, mm, path = self.line, self.max_gain_db, self.mm, self.path
        recip_max_db, ref_sep, res = self.recip_max_db, self.ref_sep, self.res
        s4_line_freq_first, scd_max_db = self.s4_line_freq_first, self.scd_max_db
        sdc_max_db, sdd21_db, stride, w = self.sdc_max_db, self.sdd21_db, self.stride, self.w
        x0, x1, zdiff_analytic = self.x0, self.x1, self.zdiff_analytic
        _to_db_list = self._to_db_list
        return {
            "ok": True,
            "geometry": {
                "width_mm": round(w, 4),
                "gap_mm": round(gap, 4),
                "h_mm": round(h, 4) if h is not None else None,
                "kind": kind,
                "signal_layer": geom["signal_layer"],
                "ref_sep_mm": round(ref_sep, 4),
                "b_mm": round(geom["b_mm"], 4) if geom["b_mm"] is not None else None,
                "eps_r": round(eps_r, 3),
                "length_mm": round(x1 - x0, 3),
                "resolution_mm": round(res, 4),
                "stackup_source": geom.get("stackup_source"),
            },
            "analytic": {
                "zdiff_ohm": round(zdiff_analytic, 3),
                "note": analytic_note,
                **({"basis": self.coat.basis} if self.coat else {}),
                # Homogeneous dielectric ⇒ εeff IS εr, exactly. Only true for
                # stripline; None for microstrip, whose εeff is a fitted formula.
                "eps_eff_exact": round(eps_r, 3) if kind == "stripline" else None,
            },
            "line": line,
            "solder_mask": {**summary_of(self.coat, self.pcb_path, geom["signal_layer"]), **(
                {"coupling_over_bare": round(self.coat.coupling_ratio(w, gap), 4)}
                if self.coat and self.coat.basis == "masked" else {})},
            "validation": {
                "reciprocity_max_db": round(recip_max_db, 3),
                "reciprocal_lt_1dB": bool(recip_max_db < 1.0),
                "passive_max_gain_db": round(max_gain_db, 3),
                "passive": bool(max_gain_db <= 0.5),  # 0.5 dB margin for FDTD noise
                "mode_conversion_Sdc_max_db": round(sdc_max_db, 3),
                "mode_conversion_Scd_max_db": round(scd_max_db, 3),
                "mode_conversion_lt_minus20dB": bool(
                    sdc_max_db < -20.0 and scd_max_db < -20.0
                ),
            },
            "freq_hz": [float(x) for x in fi],
            "sdd21_db": [round(float(x), 3) for x in sdd21_db[::stride]],
            "s4_db": {
                f"S{i+1}{j+1}": [round(float(20.0 * np.log10(np.abs(S4[i, j, k]) + 1e-30)), 3)
                                  for k in range(0, n_freq, stride)]
                for i in range(4) for j in range(4)
            },
            # Same matrix re-referenced to the line's own Z0 (SR-648) — the coupling a
            # matched system would see, with the 50 Ω mismatch term removed. None
            # when the line metrics were unavailable.
            "s4_line_db": ({
                f"S{i+1}{j+1}": [
                    round(float(20.0 * np.log10(
                        np.abs(s4_line_freq_first[k, i, j]) + 1e-30)), 3)
                    for k in range(0, n_freq, stride)]
                for i in range(4) for j in range(4)
            } if s4_line_freq_first is not None else None),
            "line_reference_ohm": (round(float(line["z0_ohm"]), 3)
                                   if s4_line_freq_first is not None else None),
            "line_recip_max_db": (round(float(np.max([
                np.max(np.abs(
                    20.0 * np.log10(np.abs(s4_line_freq_first[:, i, j]) + 1e-30)
                    - 20.0 * np.log10(np.abs(s4_line_freq_first[:, j, i]) + 1e-30)))
                for i in range(4) for j in range(i + 1, 4)])), 3)
                if s4_line_freq_first is not None else None),
            "sdd_db": _to_db_list(mm["Sdd"]),
            "scc_db": _to_db_list(mm["Scc"]),
            "sdc_db": _to_db_list(mm["Sdc"]),
            "scd_db": _to_db_list(mm["Scd"]),
            # SR-3499: the least trustworthy of the four excitations' runs.
            "engine_health": worst_engine_health(self.healths),
            "sim_path": path,
        }


@manages_sim_workdir("kicad_mcp_openems_diff_")
def simulate_coupled_lines(
    pcb_path: Path | str,
    *,
    f_max_hz: float = 10e9,
    lambda_frac: int = 40,
    end_criteria: float = 1e-4,
    n_freq: int = 601,
    nr_timesteps: int = 60000,
    sim_dir: Optional[str] = None,
    verbose: int = 0,
) -> dict:
    """Full-wave 4-port S-parameters of a coupled-line differential pair via openEMS.

    The board must carry exactly two parallel x-propagating traces on nets
    ``DP``/``DN`` (or ``/DP``/``/DN``) on a single copper layer, with a
    dielectric stackup.  Four ports are added (one at each trace end), driven in
    turn to assemble the full single-ended 4×4 S-matrix (the same
    column-by-column excitation strategy as ``simulate_net(full_matrix=True)``).
    The mixed-mode transform is then applied to yield Sdd/Scc/Sdc/Scd blocks.

    **Microstrip or stripline is decided by the stackup** (issue SR-609), not by a
    flag: a signal layer with copper above *and* below is stripline, and then
    the substrate fills the whole plane-to-plane separation ``b``, both z faces
    are PEC planes (no air region), and the ports are ``AddStripLinePort``
    rather than ``AddMSLPort`` — an MSL port would integrate only the lower half
    of a buried strip's field.  ``geometry.kind`` reports which ran, and
    ``geometry.ref_sep_mm`` is the dimension the coupling model for that kind
    takes (h for microstrip, b for stripline).

    ⚠ Stripline puts PEC on both z faces, which makes the model a parallel-plate
    waveguide supporting plane-pair cavity modes.  Check the passivity /
    reciprocity block before trusting a stripline result — the SR-477 arc measured
    small boards going non-passive by +35 dB with no other visible symptom.

    A solder mask the stackup declares over the pair is drawn (#102), and
    ``analytic.zdiff_ohm`` is then the figure under it (``basis: "masked"``).
    ``solder_mask`` says what was drawn, or why nothing was.

    Port ordering convention (same as ``mixed_mode_transform``):
        port 1 = line A (DP) near end
        port 2 = line B (DN) near end
        port 3 = line A (DP) far end
        port 4 = line B (DN) far end

    Physical invariants validated before returning:
        (a) reciprocity: max |S_ij − S_ji| < 1 dB (symmetric environment)
        (b) passivity: |S_ij| ≤ 1 everywhere (no gain)
        (c) for a symmetric pair: mode conversion |Sdc/Scd| ≪ 1 (reported)

    Returns ``{ok, geometry, analytic, s4_db, sdd_db, scc_db, sdc_db, scd_db,
    validation, freq_hz, sim_path}`` or ``{ok: False, error: ...}``.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    r = _CoupledRun(pcb_path, f_max_hz, lambda_frac, end_criteria, n_freq, nr_timesteps,
                    sim_dir, verbose)
    early = r.setup()
    if early is not None:
        return early
    r.drive()
    r.post()
    return r.result()
