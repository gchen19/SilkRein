"""Issue SR-301 — pre-solve rasterized-connectivity gate (the durable SR-288 guard).

The measured lesson this productizes: the SR-288 gate net was
rasterization-shorted to the coplanar pour in **every** SR-91/SR-288 full solve —
four ~30 min runs were spent discovering what a 40 s setup-only PEC check
would have caught. The toolkit that cracked it (``scripts/openems_diag/``)
was hardcoded to the solar gate net; this module is its product form.

How it works: build the **exact** solver setup (:func:`~.run._prepare_sim` —
the same export, mesh, boundaries, and ports the solve would use), run
``openEMS`` with ``setup_only=True, debug_PEC=True`` (no timestepping), parse
the ``PEC_dump.vtp`` Yee-edge dump, union-find the edge graph, and answer the
two questions that killed those solves:

* is the signal net **internally connected** port-to-port after
  rasterization? (thin/diagonal copper staircases into islands — the fake
  series-capacitor S21 class), and
* is the signal net **isolated from every reference net**? (pour bridging at
  bend wedges / pad rings — the total-reflection / fake-delay class),

with bridge-edge localization on failure so the fix is a look, not a hunt.

Wired as opt-in ``preflight=True`` on ``simulate_ports`` / ``simulate_net``
(default off — it costs a full export + mesh build, ~40 s on a solar-class
region) and standalone via :func:`check_rasterized_connectivity` / the
``openems_check_connectivity`` MCP tool.
"""
from __future__ import annotations

import base64
import re
import struct
import zlib
from collections import Counter
from pathlib import Path
from typing import Optional

import numpy as np

from .workdir import manages_sim_workdir

# Fraction of the guard ring added around signal copper when classifying PEC
# points as "belongs to the signal net's drawn geometry" for bridge
# localization (mm) — matches the hand toolkit's 0.02 mm.
_GEOM_TOL_MM = 0.02


# ---------------------------------------------------------------------------
# PEC_dump.vtp parsing (openEMS debug_PEC output)
# ---------------------------------------------------------------------------


def parse_pec_dump(vtp_path: Path | str) -> dict:
    """Parse an openEMS ``PEC_dump.vtp`` into points + Yee-edge lines.

    Format gotcha (measured, kickoff 2026-07-18 list): the VTP appended data
    is base64 **with the zlib header block and the compressed data as two
    separate b64 chunks** — decoding header+data as one stream desyncs after
    the header. DataArrays appear in document order: Points, then per-section
    (Verts, Lines, Strips, Polys) connectivity+offsets — the PEC edges are
    the *second* connectivity array.

    Returns ``{points_mm: (N,3) float64, edges: (M,2) int64}`` — coordinates
    converted to mm (the dump is in metres for our mm-unit exports).
    """
    raw = Path(vtp_path).read_bytes()
    text_end = raw.find(b"<AppendedData")
    if text_end < 0:
        raise ValueError(f"{vtp_path}: no <AppendedData> section")
    xml = raw[:text_end].decode()
    data_start = raw.find(b"_", text_end) + 1
    appended = raw[data_start:raw.find(b"</AppendedData>")]

    def _b64(off, nbytes):
        nchars = ((nbytes + 2) // 3) * 4
        return base64.b64decode(appended[off:off + nchars]), nchars

    def read_block(offset, dtype):
        head4, _ = _b64(offset, 4)
        (nb,) = struct.unpack("<I", head4[:4])
        hlen = 4 * (3 + nb)
        header_bytes, hchars = _b64(offset, hlen)
        header = struct.unpack(f"<{3 + nb}I", header_bytes)
        comp_sizes = header[3:]
        data_bytes, _ = _b64(offset + hchars, sum(comp_sizes))
        out, pos = b"", 0
        for cs in comp_sizes:
            out += zlib.decompress(data_bytes[pos:pos + cs])
            pos += cs
        return np.frombuffer(out, dtype=dtype)

    tags = re.findall(r"<DataArray[^>]*/>", xml)
    points_off = None
    conn_offs = []
    for t in tags:
        name = re.search(r'Name="(\w+)"', t)
        off = re.search(r'offset="\s*(\d+)"', t)
        if not (name and off):
            continue
        if name.group(1) == "Points":
            points_off = int(off.group(1))
        elif name.group(1) == "connectivity":
            conn_offs.append(int(off.group(1)))
    if points_off is None or len(conn_offs) < 2:
        raise ValueError(f"{vtp_path}: missing Points / Lines connectivity")
    pts = read_block(points_off, "<f4").reshape(-1, 3).astype(np.float64)
    conn = read_block(conn_offs[1], "<i8")      # Verts, LINES, Strips, Polys
    return {"points_mm": pts * 1e3, "edges": conn.reshape(-1, 2)}


def pec_component_labels(n_points: int, edges: np.ndarray) -> np.ndarray:
    """Union-find over the PEC edge graph → per-point component root."""
    parent = np.arange(n_points)

    def find(a):
        root = a
        while parent[root] != root:
            root = parent[root]
        while parent[a] != root:
            parent[a], a = root, parent[a]
        return root

    for a, b in edges:
        ra, rb = find(int(a)), find(int(b))
        if ra != rb:
            parent[ra] = rb
    return np.fromiter((find(i) for i in range(n_points)), dtype=np.int64,
                       count=n_points)


# ---------------------------------------------------------------------------
# Geometry helpers: where SHOULD the signal / reference metal be?
# ---------------------------------------------------------------------------


def _signal_polys(pcb: dict, net_id: int) -> list[list[tuple]]:
    """The signal net's drawn copper as xy polygons (tracks + pads), with the
    toolkit's ``_GEOM_TOL_MM`` guard so on-grid staircase points still
    classify as trace metal."""
    from silkroute.core.analysis.pdn_parse import pad_rect_of
    from silkroute.core.pad_rect import PadRect

    from .export import _trace_corners

    polys: list[list[tuple]] = []
    for t in pcb["tracks"]:
        if t.net_id != net_id:
            continue
        c = _trace_corners(t.start[0], t.start[1], t.end[0], t.end[1],
                           t.width_mm + _GEOM_TOL_MM)
        if c is not None:
            polys.append(list(zip(c[0], c[1])))
    for p in pcb["pads"].values():
        if p.net_id != net_id:
            continue
        w, h = p.size_mm
        if w <= 0 or h <= 0:
            continue
        rect = pad_rect_of(p)         # centred on the SHAPE (drill offset, SR-3503)
        cx, cy = rect.cx, rect.cy
        # the turned rectangle itself, at any pad angle (SR-3460: a pad off the
        # quarter turns was taken as unrotated)
        polys.append(PadRect(cx, cy, w + _GEOM_TOL_MM, h + _GEOM_TOL_MM,
                             p.rot_deg or 0.0).corners())
    return polys


def _ref_samples(pcb: dict, net_id: int, max_per_zone: int = 12) -> list[dict]:
    """Sample coordinates on a reference net's copper: pour-outline vertices
    (strided to ``max_per_zone``), track endpoints, via centres — each with
    the copper layers it lives on."""
    samples: list[dict] = []
    for z in pcb["zones"]:
        if z.net_id != net_id or not z.outline:
            continue
        stride = max(1, len(z.outline) // max_per_zone)
        for x, y in z.outline[::stride]:
            samples.append({"at": (x, y), "layers": list(z.layers)})
        # an interior point too — clipped outline vertices can sit exactly on
        # the crop boundary where the mesh may not lay metal edges
        cx = sum(p[0] for p in z.outline) / len(z.outline)
        cy = sum(p[1] for p in z.outline) / len(z.outline)
        samples.append({"at": (cx, cy), "layers": list(z.layers)})
    for t in pcb["tracks"]:
        if t.net_id == net_id:
            samples.append({"at": t.start, "layers": [t.layer]})
            samples.append({"at": t.end, "layers": [t.layer]})
    for v in pcb["vias"]:
        if v.net_id == net_id:
            samples.append({"at": v.at, "layers": list(v.layers)})
    return samples


def _nearest_pec_point(points_mm: np.ndarray, x: float, y: float,
                       z_lo: float, z_hi: float,
                       max_xy_mm: float) -> Optional[int]:
    """Index of the nearest PEC point to ``(x, y)`` within the layer z-slab,
    or None when nothing lies within ``max_xy_mm`` — 'no metal here'."""
    zsel = (points_mm[:, 2] >= z_lo - 1e-3) & (points_mm[:, 2] <= z_hi + 1e-3)
    if not zsel.any():
        return None
    idx = np.where(zsel)[0]
    d2 = ((points_mm[idx, 0] - x) ** 2 + (points_mm[idx, 1] - y) ** 2)
    best = int(np.argmin(d2))
    if d2[best] > max_xy_mm ** 2:
        return None
    return int(idx[best])


# ---------------------------------------------------------------------------
# The gate
# ---------------------------------------------------------------------------


@manages_sim_workdir("kicad_mcp_pec_gate_")
def check_rasterized_connectivity(
    pcb_path: Path | str,
    signal_net: str,
    *,
    ref_nets: tuple | list = ("GND",),
    ports: Optional[list] = None,
    anchor: str = "pads",
    signal_layer: str = "F.Cu",
    ref_layer: str = "B.Cu",
    z0: float = 50.0,
    f_max_hz: float = 10e9,
    lambda_frac: int = 50,
    resolution_mm: Optional[float] = None,
    air_margin_mm: float = 5.0,
    boundary: str = "MUR",
    mesh_override: Optional[dict] = None,
    mesh_keep: Optional[dict] = None,
    min_gap_mm: Optional[float] = None,
    max_cells: int = 12_000_000,
    region_mm: Optional[tuple] = None,
    draw_pads: Optional[bool] = None,
    stitch_crop_nets: Optional[list] = None,
    stitch_pitch_mm: float = 2.5,
    honor_copper_keepouts: bool = False,
    pour_geometry: str = "auto",
    sim_dir: Optional[str] = None,
) -> dict:
    """Setup-only PEC-connectivity gate on the **exact** solver rasterization.

    Builds the same setup ``simulate_ports`` would (same export, same mesh,
    same ports — via ``_prepare_sim``), asks openEMS for its metal
    distribution (``setup_only=True, debug_PEC=True``; no timestepping,
    ~40 s on a solar-class region), and grades the Yee-edge graph:

    * ``ports_connected`` — every port's nearest signal-layer PEC point lies
      in one connected component (rasterization kept the net whole);
      ``port_on_metal`` flags a port with **no** PEC metal within
      ``3 × resolution`` of its centre (the dropped-excitation class).
    * ``ref_isolated`` — per reference net: no sampled point of its copper
      shares a component with the signal net. On failure ``bridges`` lists
      PEC edges that cross the signal net's drawn-geometry boundary on each
      signal layer, clustered by location (the fix-here map; measured SR-288:
      166 edges clustered at the 45° bend wedges).

    ``passed`` is the single verdict the preflight consumes. Knobs mirror
    ``simulate_ports`` so the graded setup is the one you were about to
    solve. Returns ``{ok, passed, ports_connected, port_on_metal,
    port_components, ref_isolated, ref_hits, bridges, n_pec_points,
    n_pec_edges, mesh, pour_geometry, warnings, sim_path}`` or
    ``{ok: False, error}``. ``pour_geometry`` is the export's
    ``summary["pour_geometry"]`` census — what copper the pours actually
    were (SR-712: fill islands vs outline reconstruction); pass
    ``pour_geometry="outline"``/``"fill"`` to force a mode.

    **Workdir retention (SR-867).** ``sim_dir`` names a directory the engine
    artifacts are written to; it is *yours* and is never removed. Without one
    the solve runs in a temporary directory that is **removed when the call
    returns** — pass ``keep_sim_dir=True`` to keep that one instead. The
    result's ``sim_dir_kept`` says which happened, and ``sim_path`` is ``None``
    exactly when the directory was removed.
    """
    from silkroute.analysis.analysis.pdn import _parse_pcb

    from .export import _clip_pcb_to_region, _point_in_polygon
    from .health import _redirect_fds_to, engine_call
    from .run import _prepare_sim, auto_ports

    # openEMS Run() chdirs into the sim dir — resolve before it can bite
    pcb_path = Path(pcb_path).resolve()

    if ports is None:
        try:
            ports = auto_ports(pcb_path, signal_net, ref_layer=ref_layer,
                               z0=z0, anchor=anchor)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
    if draw_pads is None:
        draw_pads = anchor in ("pads", "both")

    prep = _prepare_sim(
        pcb_path, ports, signal_layer=signal_layer, ref_layer=ref_layer,
        driven_port=0, f_max_hz=f_max_hz, lambda_frac=lambda_frac,
        resolution_mm=resolution_mm, air_margin_mm=air_margin_mm,
        boundary=boundary, end_criteria=1e-4, nr_timesteps=100,
        mesh_override=mesh_override, mesh_keep=mesh_keep,
        min_gap_mm=min_gap_mm, max_cells=max_cells, region_mm=region_mm,
        draw_pads=draw_pads, stitch_crop_nets=stitch_crop_nets,
        stitch_pitch_mm=stitch_pitch_mm,
        honor_copper_keepouts=honor_copper_keepouts,
        pour_geometry=pour_geometry)
    if not prep["ok"]:
        return prep
    model = prep["model"]
    resolved = prep["resolved"]
    res = prep["resolution_mm"]

    path = Path(sim_dir)              # owned by @manages_sim_workdir (SR-867)
    path.mkdir(parents=True, exist_ok=True)
    log_path = path / "setup_probe.log"
    # SR-942 cwd guard (Run chdirs even on this setup_only early return) and
    # the SR-2191 in-flight record both live in engine_call.
    with _redirect_fds_to(log_path):
        engine_call(prep["fdtd"], path, log_path=log_path, setup_only=True,
                    debug_PEC=True)
    vtps = sorted(path.glob("*PEC*.vtp"))
    if not vtps:
        return {"ok": False, "error":
                f"openEMS wrote no PEC dump in {path} (see {log_path})",
                "sim_path": str(path)}
    dump = parse_pec_dump(vtps[0])
    pts = dump["points_mm"]
    edges = dump["edges"]
    labels = pec_component_labels(len(pts), edges)

    warnings: list[str] = list(model.warnings)
    parsed = _parse_pcb(pcb_path)
    pcb = (_clip_pcb_to_region(parsed, region_mm, [])
           if region_mm is not None else parsed)
    name_to_id = {n: i for i, n in pcb["net_names"].items()}
    sig_id = name_to_id.get(signal_net)
    if sig_id is None:
        return {"ok": False, "error": f"net {signal_net!r} not found"}

    # -- port anchors -------------------------------------------------------
    port_components: list = []
    port_on_metal: list = []
    for spec, p in zip(ports, resolved):
        # _resolve_port drops the layer name; the spec (auto_ports) keeps it
        layer = spec.get("signal_layer", signal_layer)
        z_lo, z_hi = model.layer_z_mm.get(layer, (p["z_top"], p["z_top"]))
        i = _nearest_pec_point(pts, p["at"][0], p["at"][1], z_lo, z_hi,
                               max_xy_mm=3.0 * res)
        port_on_metal.append(i is not None)
        port_components.append(int(labels[i]) if i is not None else None)
    on_metal = all(port_on_metal)
    live = [c for c in port_components if c is not None]
    ports_connected = on_metal and len(set(live)) == 1
    signal_comps = set(live)

    # -- reference nets -----------------------------------------------------
    ref_isolated: dict = {}
    ref_hits: dict = {}
    for net in ref_nets:
        rid = name_to_id.get(net)
        if rid is None:
            warnings.append(f"reference net {net!r} not found in board")
            ref_isolated[net] = None
            continue
        comps = set()
        n_hit = 0
        for s in _ref_samples(pcb, rid):
            for layer in s["layers"]:
                if layer not in model.layer_z_mm:
                    continue
                z_lo, z_hi = model.layer_z_mm[layer]
                i = _nearest_pec_point(pts, s["at"][0], s["at"][1],
                                       z_lo, z_hi, max_xy_mm=3.0 * res)
                if i is not None:
                    comps.add(int(labels[i]))
                    n_hit += 1
        ref_hits[net] = n_hit
        if n_hit == 0:
            warnings.append(
                f"reference net {net!r}: no PEC point found near any of its "
                "copper samples — cannot grade isolation")
            ref_isolated[net] = None
        else:
            ref_isolated[net] = not (comps & signal_comps)

    # -- bridge localization on any short -----------------------------------
    bridges: list[dict] = []
    if any(v is False for v in ref_isolated.values()):
        polys = _signal_polys(pcb, sig_id)

        def in_signal(x, y):
            return any(_point_in_polygon(x, y, poly) for poly in polys)

        sig_layers = {t.layer for t in pcb["tracks"] if t.net_id == sig_id}
        sig_layers |= {ly for p in pcb["pads"].values()
                       if p.net_id == sig_id for ly in p.layers
                       if ly.endswith(".Cu") and ly != "*.Cu"}
        cache: dict = {}

        def cls(i):
            if i not in cache:
                cache[i] = in_signal(pts[i, 0], pts[i, 1])
            return cache[i]

        for layer in sorted(sig_layers):
            if layer not in model.layer_z_mm:
                continue
            z_lo, z_hi = model.layer_z_mm[layer]
            onlayer = ((pts[:, 2] >= z_lo - 1e-3)
                       & (pts[:, 2] <= z_hi + 1e-3))
            crossing = []
            for a, b in edges:
                a, b = int(a), int(b)
                if not (onlayer[a] and onlayer[b]):
                    continue
                if cls(a) != cls(b):
                    crossing.append((a, b))
            locs = Counter((round(pts[a, 0], 1), round(pts[a, 1], 1))
                           for a, _b in crossing)
            for (x, y), n in locs.most_common(12):
                bridges.append({"layer": layer, "at": [x, y],
                                "n_edges": n})

    passed = ports_connected and all(v for v in ref_isolated.values()
                                     if v is not None) \
        and not any(v is None for v in ref_isolated.values())
    return {
        "ok": True,
        "passed": bool(passed),
        "signal_net": signal_net,
        "ports_connected": bool(ports_connected),
        "port_on_metal": port_on_metal,
        "port_components": port_components,
        "ref_isolated": ref_isolated,
        "ref_hits": ref_hits,
        "bridges": bridges,
        "n_pec_points": int(len(pts)),
        "n_pec_edges": int(len(edges)),
        "mesh": prep["mesh_summary"],
        "pour_geometry": model.summary.get("pour_geometry"),
        "warnings": warnings,
        "sim_path": str(path),
    }


def check_net_connectivity(
    pcb_path: Path | str,
    signal_net: str,
    *,
    f_max_hz: float,
    ref_nets: tuple | list = ("GND",),
    anchor: str = "pads",
    ref_layer: str = "B.Cu",
    margin_mm: float = 2.0,
    region_mm: Optional[tuple] = None,
    corridor_cells: int = 3,
    stitch_crop_nets: Optional[list] = ("GND",),
    max_cells: int = 12_000_000,
    sim_dir: Optional[str] = None,
    keep_sim_dir: bool = False,
) -> dict:
    """Net-level front door to the gate: plan first, then grade THAT mesh.

    Mirrors :func:`~.sparams.rf_net_sparams`'s region + plan stages (same
    defaults) before running :func:`check_rasterized_connectivity`, so the
    rasterization being graded is the one a subsequent wrapper solve would
    actually use — grading an unplanned λ/N mesh would answer a question
    nobody is about to solve. Returns the gate's shape plus ``plan``;
    ``{ok: False, error, stage}`` on region/plan failure.
    """
    from .region import plan_region_mesh, region_of_net

    if region_mm is not None:
        region = tuple(region_mm)
    else:
        try:
            region = region_of_net(pcb_path, signal_net, margin_mm=margin_mm)
        except ValueError as exc:
            return {"ok": False, "error": str(exc), "stage": "region"}

    draw_pads = anchor in ("pads", "both")
    try:
        plan = plan_region_mesh(
            pcb_path, region, f_max_hz=f_max_hz, max_cells=max_cells,
            resolve_traces=True, draw_pads=draw_pads,
            corridor_net=signal_net, corridor_cells=corridor_cells)
    except (RuntimeError, ValueError) as exc:
        return {"ok": False, "error": str(exc), "stage": "plan"}
    if not plan["ok"]:
        return {"ok": False, "error": plan["error"], "stage": "plan",
                "plan": plan}

    r = check_rasterized_connectivity(
        pcb_path, signal_net, ref_nets=tuple(ref_nets), anchor=anchor,
        ref_layer=ref_layer, f_max_hz=f_max_hz,
        resolution_mm=plan["resolution_mm"],
        mesh_override=plan["mesh_lines"], mesh_keep=plan["mesh_keep"],
        min_gap_mm=plan["min_gap_mm"], max_cells=max_cells,
        region_mm=region, draw_pads=draw_pads,
        stitch_crop_nets=list(stitch_crop_nets) if stitch_crop_nets else None,
        sim_dir=sim_dir, keep_sim_dir=keep_sim_dir)
    if r.get("ok"):
        r["plan"] = plan
    return r
