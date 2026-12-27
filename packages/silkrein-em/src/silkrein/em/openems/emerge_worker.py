"""Solve one neutral board model with EMerge (FEM), in a python that has it.

    <python with emerge> -I emerge_worker.py in.json out.json

EMerge is GPL-2.0 and optional, so it never enters the server's process:
:mod:`.antenna_estimate` writes the model, starts this file with the python
``SILKREIN_EMERGE_PYTHON`` names, and reads ``out.json``. Nothing here is
imported by the server, and nothing here imports the server.

**The model** (mm, Hz; any axis orientation): ``layers`` of zero-thickness
copper at ``z_mm`` (``ground`` and ``pour`` minus ``carve``, then ``top``, each a
list of ``{"outer", "holes"}`` polygons; edge cells ``ground_mm`` and
``edge_mm``), ``vias`` ``{at, r_mm, z_mm}``, ``dielectrics`` and
``bodies`` ``{shape, x_mm, y_mm, z_mm[, center_mm, diameter_mm], eps_r,
tan_delta | metal}``, one ``port`` ``{origin_mm, u_mm, v_mm, axis, z0_ohm}``
(the current runs along ``v_mm``), ``sweep`` ``{f_min_hz, f_max_hz, n, f0_hz}``
(``points_hz`` in it replaces the ``n`` even points and must span the sweep; ``also_hz``,
some of them, are read for the efficiency too, returned as ``farfield_also``),
``mesh`` ``{resolution, port_mm, max_tets}``, ``air_mm``, ``threads``.

**What it is.** Copper and vias are perfect conductors; the loss is dielectric.
A via is a square bar of the round barrel's equivalent radius. The outer
boundary is a second-order absorber ``air_mm`` out.

The solver is pinned to Pardiso. EMerge's own pick can be Sparta, which is
AGPL-3.0; this file never selects it.
"""
import json
import os
import sys
import time
from pathlib import Path

MM = 1e-3
#: Side of the square bar with a round barrel's equivalent radius (r = 0.59 a).
VIA_SIDE_PER_RADIUS = 1.0 / 0.59
#: Which solid keeps a tetrahedron two of them claim. The board wins over what
#: surrounds it, as the openEMS model has it.
PRIORITY = {"dielectric_body": 4, "metal_body": 6, "board": 9, "via": 14}
#: Most a fit may miss a solved S11 by: 0.6 dB at a -10 dB bar.
FIT_MISS = 0.02
N_FIT = 801                      # points of the returned fitted sweep


def _polygon(em, pts, z_mm):
    xs = [p[0] * MM for p in pts]
    ys = [p[1] * MM for p in pts]
    return em.geo.XYPolygon(xs, ys).geo(em.GCS.displace(0, 0, z_mm * MM))


def _with_holes(em, poly, z_mm):
    face = _polygon(em, poly["outer"], z_mm)
    for hole in poly["holes"]:
        face = em.geo.subtract(face, _polygon(em, hole, z_mm))
    return face


def _unite(em, faces):
    return em.geo.unite(*faces) if len(faces) > 1 else faces[0]


def _layer_copper(em, layer):
    """One copper layer as ``[(face, edge cell mm)]``: the ground, then the rest."""
    z = layer["z_mm"]

    def carved(polys):
        face = _unite(em, [_with_holes(em, p, z) for p in polys])
        for carve in layer["carve"]:
            face = em.geo.subtract(face, _with_holes(em, carve, z))
        return face

    faces = [(carved(layer["ground"]), layer["ground_mm"])] if layer["ground"] else []
    rest = [carved(layer["pour"])] if layer["pour"] else []
    rest += [_with_holes(em, p, z) for p in layer["top"]]
    if rest:
        faces.append((_unite(em, rest), layer["edge_mm"]))
    return [(face.set_material(em.lib.PEC), mm) for face, mm in faces]


def _box(em, s):
    (x0, x1), (y0, y1), (z0, z1) = s["x_mm"], s["y_mm"], s["z_mm"]
    return em.geo.Box((x1 - x0) * MM, (y1 - y0) * MM, (z1 - z0) * MM,
                      position=(x0 * MM, y0 * MM, z0 * MM))


def _solid(em, s):
    """A body or a laminate slab with its material on it."""
    if s.get("shape") == "cylinder":
        (cx, cy), (z0, z1) = s["center_mm"], s["z_mm"]
        geo = em.geo.Cylinder(s["diameter_mm"] / 2 * MM, (z1 - z0) * MM,
                              em.GCS.displace(cx * MM, cy * MM, z0 * MM), Nsections=16)
    else:
        geo = _box(em, s)
    if s.get("metal"):
        return geo.set_material(em.lib.PEC)
    return geo.set_material(em.Material(s["eps_r"], tand=s["tan_delta"]))


def _build(em, model, spec):
    """Every solid and face; returns ``(copper faces, port plate, air box)``."""
    for s in spec["dielectrics"]:
        _solid(em, s).prio_set(PRIORITY["board"])
    for s in spec["bodies"]:
        _solid(em, s).prio_set(PRIORITY["metal_body" if s.get("metal") else "dielectric_body"])
    copper = [face for ly in spec["layers"] for face in _layer_copper(em, ly)]
    for v in spec["vias"]:
        a, (x, y), (z0, z1) = v["r_mm"] * VIA_SIDE_PER_RADIUS, v["at"], v["z_mm"]
        bar = {"x_mm": [x - a / 2, x + a / 2], "y_mm": [y - a / 2, y + a / 2], "z_mm": [z0, z1]}
        _box(em, bar).set_material(em.lib.PEC).prio_set(PRIORITY["via"])
    p = spec["port"]
    port = em.geo.Plate(*(tuple(c * MM for c in p[k]) for k in ("origin_mm", "u_mm", "v_mm")))
    margin = spec["air_mm"] * MM
    air = em.geo.open_region(margin, margin, margin).background()
    model.commit_geometry()
    return copper, port, air


def _length(v):
    return sum(c * c for c in v) ** 0.5


def _efficiency(data, boundary, f0_hz):
    """Radiated over accepted and over offered power at the solved point ``f0_hz``."""
    ff = data.field.find(freq=f0_hz).farfield_3d(boundary)
    s = complex(data.scalar.find(freq=f0_hz).S(1, 1))
    total = float(ff.Ptot / ff.Pinc)
    return {"freq_hz": float(ff.freq), "total_efficiency": total,
            "radiation_efficiency": total / max(1e-9, 1.0 - abs(s) ** 2)}


def _fitted(np, data, f):
    """``(S11 on f, None)`` from a rational fit through the solved points, or
    ``(None, why)``: a fit that misses a point or passes 0 dB between two is not
    the antenna."""
    at = np.asarray(data.scalar.grid.freq, dtype=float).ravel()
    solved = np.asarray(data.scalar.grid.S(1, 1)).ravel()
    dense = np.concatenate([at, f])
    why = []
    for method in ("vf", "aaa"):
        s = np.asarray(data.scalar.grid.model_S(1, 1, dense, method=method, _warn=False)).ravel()
        miss, top = float(np.max(np.abs(s[:at.size] - solved))), float(np.max(np.abs(s)))
        if miss < FIT_MISS and top <= max(1.0, float(np.max(np.abs(solved)))) + 1e-3:
            return s[at.size:], None
        why.append(f"{method}: off a solved point by {miss:.3f}, |S11| up to {top:.2f}")
    return None, "; ".join(why)


def _peak_gb():
    """Peak memory so far, or ``None`` where the module is missing (Windows)."""
    try:
        import resource
    except ImportError:
        return None
    return round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1e6, 2)


def _points(np, sweep):
    """The frequencies solved: the caller's own, or ``n`` evenly over the sweep."""
    if sweep.get("points_hz"):
        return np.array(sorted(sweep["points_hz"]), dtype=float)
    return np.linspace(sweep["f_min_hz"], sweep["f_max_hz"], sweep["n"])


def _halved(np, at):
    """``at`` with a point midway in every step."""
    return np.sort(np.concatenate([at, (at[:-1] + at[1:]) / 2]))


def _swept(np, mw, at, f, threads):
    """``(points, data, S11 on f or None, why)`` of the sweep ``mw`` is set to. When no fit
    holds there is more than one resonance between its points: once more with twice as many."""
    data = mw.run_sweep(nthreads=threads)
    s, why = _fitted(np, data, f)
    if s is None:
        at = _halved(np, at)
        mw.set_frequency([float(x) for x in at])
        data = mw.run_sweep(nthreads=threads)
        s, why = _fitted(np, data, f)
    return at, data, s, why


def _far(sweep, efficiency):
    """What ``efficiency`` says at f0, and at the frequencies asked for beside it."""
    out = {"farfield": efficiency(sweep["f0_hz"])}
    if sweep.get("also_hz"):
        out["farfield_also"] = [efficiency(f) for f in sweep["also_hz"]]
    return out


def solve(spec):
    """The model solved; see the module docstring for the result's keys."""
    os.environ.setdefault("EMERGE_STD_LOGLEVEL", "ERROR")
    for var in ("OMP_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ[var] = str(spec["threads"])
    import emerge as em
    import numpy as np

    t0 = time.perf_counter()
    model = em.Simulation("silkrein_estimate")
    model.set_solver(em.solvers.Pardiso)
    mw, mesh, sweep, p = model.mw, spec["mesh"], spec["sweep"], spec["port"]
    copper, port, air = _build(em, model, spec)
    mw.set_resolution(mesh["resolution"])
    at = _points(np, sweep)
    mw.set_frequency([float(x) for x in at])
    for face, edge_mm in copper:
        model.mesher.set_boundary_size(face, edge_mm * MM)
    model.mesher.set_face_size(port, mesh["port_mm"] * MM)
    model.generate_mesh()
    tets = int(model.mesh.n_tets)
    t_mesh = time.perf_counter() - t0
    if tets > mesh["max_tets"]:
        return {"ok": False, "refused": "mesh_too_large", "tets": tets, "error":
                f"the mesh has {tets} tetrahedra, over the {mesh['max_tets']} that fit in "
                "the free memory: engine='openems_quick' needs far less"}
    axis = {"x": em.XAX, "y": em.YAX, "z": em.ZAX}[p["axis"]]
    mw.bc.LumpedPort(port, 1, width=_length(p["u_mm"]) * MM, height=_length(p["v_mm"]) * MM,
                     direction=axis, Z0=p["z0_ohm"])
    outer = air.boundary()
    mw.bc.AbsorbingBoundary(outer, order=2)
    f = np.linspace(sweep["f_min_hz"], sweep["f_max_hz"], N_FIT)
    at, data, s, why = _swept(np, mw, at, f, spec["threads"])
    if s is None:
        return {"ok": False, "refused": "no_fit", "tets": tets, "error":
                f"no rational fit holds through {at.size} solved points ({why})"}
    out = {"ok": True, "engine": f"EMerge {em.__version__}", "solver": "Pardiso",
           "freq_hz": f.tolist(), "s11_re": s.real.tolist(), "s11_im": s.imag.tolist(),
           "tets": tets, "points": int(at.size), "t_mesh_s": round(t_mesh, 1)}
    if spec.get("efficiency", True):
        out |= _far(sweep, lambda f: _efficiency(data, outer, f))
    out["wall_s"] = round(time.perf_counter() - t0, 1)
    out["rss_gb"] = _peak_gb()
    return out


def main(argv):
    """Read ``argv[1]``, write ``argv[2]``. A failure is written too, not only raised."""
    out = Path(argv[2])
    try:
        result = solve(json.loads(Path(argv[1]).read_text()))
    except Exception as exc:
        out.write_text(json.dumps({"ok": False, "error": f"{type(exc).__name__}: {exc}"}))
        raise
    out.write_text(json.dumps(result))


if __name__ == "__main__":
    main(sys.argv)
