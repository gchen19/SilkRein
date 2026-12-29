"""Optional PNG views of the PDN analyzers' results (#241).

Two pictures, each drawn from a result the analyzer already returned:

* :func:`plot_ac_pdn` — ``|Z(f)|`` on log-log axes for :func:`analyze_ac_pdn`:
  the ``Z_target`` line (flat, or through the caller's breakpoints), each
  capacitor's own ``|Z|`` faint behind the total, the anti-resonance peaks
  marked, and the band above the plane pair's first cavity mode ``f10`` (#240)
  shaded as out of model.
* :func:`plot_dc_pdn` — a voltage-drop heatmap over the board outline for
  :func:`analyze_pdn`: the nodal solution on the pour mesh and the track
  nodes, one panel per copper layer carrying the rail, with the source and the
  sinks marked and each sink labelled with its reported drop.

Neither changes the analysis. The AC curve is re-swept at full resolution from
the branch set the result reports (the result's own ``z_ohm`` is downsampled);
the DC field rebuilds the analyzer's conductor graph with the same inputs and
solves every sink's current at once — the coupled field, which is what the
board actually sees. matplotlib is imported only here, and only when a picture
is asked for, so a call without ``out_png`` never pays for it.
"""
from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
from silkrein.analysis.analysis.ac_pdn_sweep import target_curve
from silkrein.core.render_dir import category_render_dir

_MATPLOTLIB_HINT = (
    "out_png needs matplotlib — install it (pip install matplotlib); the "
    "analysis result above is complete without it")

# Recessive inks and one sequential hue (light → dark = more drop).
_INK = "#1f2328"
_MUTED = "#6e7781"
_FAINT = "#afb8c1"
_TOTAL = "#0b5cad"
_TARGET = "#c4432b"
_DROP_CMAP = "Blues"


def _require_pyplot():
    try:
        import matplotlib
    except ImportError as exc:  # pragma: no cover - exercised only without matplotlib
        raise RuntimeError(_MATPLOTLIB_HINT) from exc
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def _slug(text: str) -> str:
    """A filename-safe form of a net name (``+3V3`` → ``p3V3``)."""
    s = str(text).replace("+", "p").replace("-", "m")
    return re.sub(r"[^A-Za-z0-9_.]+", "_", s).strip("_") or "net"


def resolve_out_png(out_png: str | bool | Path | None, pcb_path: str | Path,
                    stem: str) -> Path | None:
    """Where to write the picture, or ``None`` when none was asked for.

    ``True`` picks the render-outputs default,
    ``kicad_mcp/renders/pcb/<date>/pdn-<board>/<stem>.png`` (#241); a string or
    path is used as given (a directory gets ``<stem>.png`` inside it).
    """
    if out_png is None or out_png is False or out_png == "":
        return None
    if out_png is True:
        return category_render_dir("pcb", f"pdn-{Path(pcb_path).stem}") / f"{stem}.png"
    path = Path(out_png)
    if path.is_dir() or str(out_png).endswith(("/", "\\")):
        path = path / f"{stem}.png"
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def ac_png_stem(rail: str) -> str:
    return f"ac_pdn_{_slug(rail)}"


def dc_png_stem(net: str) -> str:
    return f"dc_pdn_{_slug(net)}"


# --- AC: |Z(f)| --------------------------------------------------------------


def _ac_curves(result: dict) -> tuple[np.ndarray, np.ndarray, list[tuple[str, np.ndarray]]]:
    """Full-resolution sweep of the result's branch set: ``(f, |Z| total,
    [(label, |Z| of one cap)])``. Same branches as :func:`analyze_pdn_impedance`
    used, on its grid plus the curve's own points, so the refined peaks (#285)
    are on the line."""
    from silkrein.analysis.analysis import ac_pdn

    f = np.union1d(
        np.logspace(math.log10(result["f_start_hz"]), math.log10(result["f_stop_hz"]),
                    int(result["points"])), result["freq_hz"])
    branches = result.get("branches") or {}
    blist: list[dict] = []
    vrm = branches.get("vrm")
    if vrm:
        blist.append({"kind": "vrm", "r": vrm["r"], "l": vrm["l"]})
    per_cap = []
    for cap in branches.get("caps") or []:
        blist.append({"kind": "cap", "c": cap["value_f"], "esr": cap["esr_ohm"],
                      "esl": cap["esl_h"]})
        z = np.abs(ac_pdn.cap_impedance(f, cap["value_f"], cap["esr_ohm"], cap["esl_h"]))
        per_cap.append((str(cap.get("ref") or "C"), z))
    if branches.get("plane_cap_f"):
        blist.append({"kind": "plane_cap", "c": branches["plane_cap_f"],
                      "esr": ac_pdn._PLANE_ESR_OHM, "esl": ac_pdn._PLANE_ESL_H})
    return f, ac_pdn.pdn_impedance_profile(blist, f), per_cap


def _fmt_hz(hz: float) -> str:
    for unit, scale in (("GHz", 1e9), ("MHz", 1e6), ("kHz", 1e3)):
        if hz >= scale:
            return f"{hz / scale:.3g} {unit}"
    return f"{hz:.3g} Hz"


def _fmt_ohm(ohm: float) -> str:
    if ohm >= 1:
        return f"{ohm:.3g} Ω"
    return f"{ohm * 1e3:.3g} mΩ"


def plot_ac_pdn(result: dict, out_png: str | Path, *, title: str | None = None) -> Path:
    """Draw an :func:`analyze_ac_pdn` result as ``|Z(f)|`` and write ``out_png``."""
    plt = _require_pyplot()
    f, ztot, per_cap = _ac_curves(result)
    z_target = float(result["z_target_ohm"])
    corners = result.get("z_target_points") or []
    zt = target_curve(z_target, corners, f)
    f10 = result.get("plane_cavity_f10_hz") or result.get("model_ceiling_hz")

    fig, ax = plt.subplots(figsize=(10, 6), dpi=130)
    for i, (_ref, z) in enumerate(per_cap):
        ax.loglog(f, z, color=_FAINT, lw=0.9, alpha=0.8, zorder=1,
                  label="each capacitor alone" if i == 0 else None)
    ax.loglog(f, ztot, color=_TOTAL, lw=2.0, zorder=3, label="|Z| total (rail)")
    ax.loglog(f, zt, color=_TARGET, lw=1.4, ls="--", zorder=2,
              label=f"Z_target {'from' if corners else '='} {_fmt_ohm(z_target)}")

    if f10 and f10 < f[-1]:
        ax.axvspan(max(f10, f[0]), f[-1], color="#d0d7de", alpha=0.45, lw=0, zorder=0,
                   label=f"above plane cavity mode f10 = {_fmt_hz(f10)}\n"
                         "(lumped model invalid — not graded)")
        ax.axvline(f10, color=_MUTED, lw=1.0, ls=":", zorder=2)

    peaks = [(a, True) for a in result.get("anti_resonances") or []]
    peaks += [(a, False) for a in result.get("anti_resonances_out_of_model") or []]
    for k, (a, graded) in enumerate(peaks):
        breach = a.get("breaches_target")
        ax.plot(a["freq_hz"], a["z_ohm"], marker="v", ms=9, zorder=4,
                color=_TARGET if breach else _INK, mfc="white" if not graded else None,
                ls="none",
                label=("anti-resonance (▼ filled = graded, red = breaches target)"
                       if k == 0 else None))
        ax.annotate(f"{_fmt_hz(a['freq_hz'])}\n{_fmt_ohm(a['z_ohm'])}",
                    (a["freq_hz"], a["z_ohm"]), textcoords="offset points",
                    xytext=(0, 12), ha="center", va="bottom", fontsize=8, color=_INK,
                    zorder=5)

    lo = min(float(ztot.min()), z_target) / 3.0
    hi = max(float(ztot.max()), float(zt.max())) * 4.0
    ax.set_ylim(lo, hi)
    ax.set_xlim(f[0], f[-1])
    ax.set_xlabel("frequency (Hz)")
    ax.set_ylabel("|Z| (Ω)")
    ax.grid(True, which="major", color="#eaeef2", lw=0.8)
    ax.grid(True, which="minor", color="#f6f8fa", lw=0.5)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)

    verdict = result.get("within_target")
    verdict_s = {True: "within target", False: "BREACHES target",
                 None: "no in-model point"}[verdict]
    peak = result.get("peak") or {}
    sub = (f"{result.get('cap_count', len(per_cap))} caps · return {result.get('return_net', '?')}"
           f" · {verdict_s}"
           + (f" · worst {_fmt_ohm(peak['z_ohm'])} @ {_fmt_hz(peak['freq_hz'])}"
              if peak else "")
           + (f" · margin {result['margin']}x" if result.get("margin") is not None else ""))
    ax.set_title((title or f"AC PDN impedance — {result.get('rail', '?')}") + "\n" + sub,
                 fontsize=11, color=_INK, loc="left")
    ax.legend(loc="upper left", fontsize=8, frameon=False)
    fig.tight_layout()
    out = Path(out_png)
    fig.savefig(out)
    plt.close(fig)
    return out


# --- DC: voltage-drop heatmap ------------------------------------------------


def _load_from_result(result: dict):
    """The :class:`PDNLoad` a DC result was solved for, read back off it."""
    from silkrein.analysis.analysis.pdn_types import PDNLoad

    rail_v = result.get("rail_voltage_v") or None
    budget = float(result.get("budget_drop_v") or 0.0)
    return PDNLoad.from_dict({
        "net": result["net"],
        "source": {"ref": result["source"]["ref"], "pad": result["source"]["pad"]},
        "sinks": [{"ref": p["sink"]["ref"], "pad": p["sink"]["pad"],
                   "current_a": p["current_a"]} for p in result.get("paths") or []],
        "rail_voltage_v": rail_v,
        "max_drop_pct": (100.0 * budget / rail_v) if rail_v else 5.0,
    })


def dc_drop_field(pcb_path: str | Path, result: dict, *,
                  copper_thickness_m=None, via_resistance_ohm: float = 0.5e-3,
                  include_zones: bool = True, zone_resolution_mm: float = 1.0) -> dict:
    """The rail's node-voltage field, rebuilt with the analyzer's own graph.

    Returns ``{graph, voltages, source_node, sink_nodes, step_mm, tracks}``:
    ``voltages`` maps every node in the source's component to its drop (V,
    source = 0) with all sinks drawing their current at once. A node off the
    source's copper has no entry. ``tracks`` is each track with its pieces; a
    piece on the pour is part of the sheet, not an edge of the graph (#347).
    """
    from silkrein.analysis.analysis.pdn import _parse_pcb
    from silkrein.analysis.analysis.pdn_analyze import sink_currents
    from silkrein.analysis.analysis.pdn_build import build_refined_rail
    from silkrein.analysis.analysis.pdn_graph import _drop_floating_islands
    from silkrein.analysis.analysis.pdn_solver import _node_voltages
    from silkrein.core.analysis.board_stackup import copper_thickness_map_m

    pcb = _parse_pcb(pcb_path)
    load = _load_from_result(result)
    name_to_id = {n: i for i, n in pcb["net_names"].items()}
    net_id = next((name_to_id[n] for n in (load.net, f"/{load.net}", load.net.lstrip("/"))
                   if n in name_to_id), None)
    if net_id is None:
        raise KeyError(load.net)
    if copper_thickness_m is None:
        copper_thickness_m = copper_thickness_map_m(pcb_path)[0]
    pads = pcb["pads"]
    source = pads[(load.source_ref, load.source_pad)]
    sink_pads = [pads.get((s.ref, s.pad)) for s in load.sinks]
    rail = build_refined_rail(
        pcb, net_id, source=source, sinks=[p for p in sink_pads if p is not None],
        copper_thickness_m=copper_thickness_m, via_resistance_ohm=via_resistance_ohm,
        include_zones=include_zones, check_convergence=False,
        # The step the analysis settled on, so the picture is of the same mesh.
        zone_resolution_mm=(result.get("mesh") or {}).get("step_mm") or zone_resolution_mm)
    graph, src = rail.graph, rail.node(source)
    sink_nodes = {(s.ref, s.pad): rail.node(p)
                  for s, p in zip(load.sinks, sink_pads, strict=True)}
    _drop_floating_islands(graph, [src, *sink_nodes.values()])
    voltages = {} if src is None else _node_voltages(
        graph, src, sink_currents(rail, src, load, sink_pads)[0])
    return {"graph": graph, "voltages": voltages, "source_node": src,
            "sink_nodes": sink_nodes, "tracks": rail.tracks,
            "step_mm": rail.mesh_info.get("step_mm") or zone_resolution_mm,
            "pads": pads, "copper_layers": pcb["copper_layers"]}


def _board_outline(pcb_path) -> list[list[tuple[float, float]]]:
    from silkrein.core.copper_geometry import read_board_copper

    try:
        return [list(loop) for loop in read_board_copper(pcb_path).outline_loops]
    except Exception:  # a picture without an outline beats none
        return []


_DEAD = "#8c959f"      # copper on the rail that the source's copper never reaches
_BOX = {"boxstyle": "round,pad=0.2", "fc": "white", "ec": _FAINT, "alpha": 0.92}


def _track_pieces(seg: list, va: float, vb: float, step_mm: float) -> list:
    """Split a track edge into pieces about half a mesh step long, each
    coloured by the drop at its middle (mV). A track is one uniform resistor
    carrying one current, so the drop along it is linear in length: one
    colour for the whole track would paint its middle at the mean of its ends
    and hide a gradient of several mV on a long run."""
    (x0, y0), (x1, y1) = seg
    n = max(1, min(32, math.ceil(math.hypot(x1 - x0, y1 - y0) / max(step_mm / 2.0, 1e-3))))
    out = []
    for i in range(n):
        t0, t1 = i / n, (i + 1) / n
        tm = 0.5 * (t0 + t1)
        out.append(([(x0 + (x1 - x0) * t0, y0 + (y1 - y0) * t0),
                     (x0 + (x1 - x0) * t1, y0 + (y1 - y0) * t1)],
                    (va + (vb - va) * tm) * 1e3))
    return out


def _drawn_tracks(field: dict, layer: str | None = None):
    """``(ends, drop at each end in V or None, width)`` of every track piece,
    on ``layer`` or on all. On the pour the drop is the sheet's at that point."""
    volts, grids = field["voltages"], {}
    for tr, pieces in field["tracks"]:
        if layer is not None and tr.layer != layer:
            continue
        for pc in pieces:
            if pc.mesh is None:
                va, vb = volts.get(pc.a), volts.get(pc.b)
            else:
                if id(pc.mesh) not in grids:
                    grids[id(pc.mesh)] = pc.mesh.volts(volts)
                grid = grids[id(pc.mesh)]
                va, vb = pc.mesh.volt_at(grid, *pc.p), pc.mesh.volt_at(grid, *pc.q)
            yield [tuple(map(float, pc.p)), tuple(map(float, pc.q))], va, vb, tr.width_mm


def _dc_layer_artists(ax, field: dict, layer: str, norm, cmap) -> None:
    """Pour cells, tracks and vias of one layer, coloured by drop (mV)."""
    from matplotlib.collections import LineCollection, PolyCollection
    from matplotlib.patches import Polygon as MplPolygon
    from silkrein.analysis.analysis.pdn_graph import _node_xy

    g, volts, step = field["graph"], field["voltages"], float(field["step_mm"])
    for island in g.graph.get("pour_islands") or []:
        if island["layer"] != layer:
            continue
        poly = np.asarray(island["poly"])
        reached = any(n in volts for n in island["nodes"])
        ax.fill(poly[:, 0], poly[:, 1], fc="#eaeef2" if reached else "none",
                hatch=None if reached else "////", ec=_DEAD, lw=0.5, zorder=1)
        hx, hy = island["mesh"].hx / 2.0, island["mesh"].hy / 2.0
        cells, vals = [], []
        for n in island["nodes"]:
            if n in volts:
                x, y = _node_xy(n)
                cells.append([(x - hx, y - hy), (x + hx, y - hy),
                              (x + hx, y + hy), (x - hx, y + hy)])
                vals.append(volts[n] * 1e3)
        if cells:
            # Cells are the mesh's step squares; clip them to the copper they mesh.
            edge = MplPolygon(poly, closed=True, transform=ax.transData)
            pc = PolyCollection(cells, cmap=cmap, norm=norm, lw=0, zorder=2)
            pc.set_array(np.asarray(vals))
            ax.add_collection(pc)
            pc.set_clip_path(edge)
    segs, vals, widths, dead = [], [], [], []
    ends: dict = {}  # piece end (x, y) -> (drop mV, widest track there, mm)
    for seg, va, vb, width in _drawn_tracks(field, layer):
        if va is None or vb is None:
            dead.append(seg)
            continue
        pieces = _track_pieces(seg, va, vb, step)
        segs.extend(p for p, _v in pieces)
        vals.extend(v for _p, v in pieces)
        widths.extend([width] * len(pieces))
        for at, v in zip(seg, (va, vb), strict=True):
            ends[at] = (v * 1e3, max(width, ends.get(at, (0.0, 0.0))[1]))
    lw = field["pt_per_mm"]
    if dead:
        ax.add_collection(LineCollection(dead, colors=_DEAD, linewidths=1.2,
                                         linestyles="--", zorder=3))
    if segs:
        # A track is drawn at its copper width, but never thinner than 1.5 pt.
        # The pieces butt against each other (round caps would bead a wide
        # track); a disc at each end node, in its own drop, rounds the ends.
        lc = LineCollection(segs, cmap=cmap, norm=norm, zorder=4, capstyle="butt",
                            linewidths=[max(1.5, lw * w) for w in widths])
        lc.set_array(np.asarray(vals))
        ax.add_collection(lc)
        xy = np.asarray(list(ends))
        ax.scatter(xy[:, 0], xy[:, 1], c=[v for v, _w in ends.values()], cmap=cmap,
                   norm=norm, s=[max(1.5, lw * w) ** 2 for _v, w in ends.values()],
                   marker="o", lw=0, zorder=4)
    vias = {d["at"] for a, b, d in g.edges(data=True)
            if d.get("kind") == "via" and layer in (a[2], b[2])}
    if vias:
        xy = np.asarray(sorted(vias))
        ax.scatter(xy[:, 0], xy[:, 1], s=16, facecolor="white", edgecolor=_INK,
                   lw=0.7, zorder=5)


def _sink_label(p: dict, field: dict, coupled: bool) -> str:
    key = (p["sink"]["ref"], p["sink"]["pad"])
    if not p.get("reachable"):
        return f"{key[0]}.{key[1]}  unreachable"
    text = f"{key[0]}.{key[1]}  {p['voltage_drop_mv']:.3g} mV"
    node = field["sink_nodes"].get(key)
    together = field["voltages"].get(node) if node is not None else None
    # A per-sink (uncoupled) report states each sink alone; the colours are
    # every sink at once, so say what the map shows when the two differ.
    if not coupled and together is not None and abs(
            together * 1e3 - p["voltage_drop_mv"]) > 0.05 * max(p["voltage_drop_mv"], 1e-9):
        text += f" alone, {together * 1e3:.3g} mV all at once"
    return text


def _clustered(labels: list[tuple[float, float, str]], radius_mm: float) -> list:
    """Merge labels whose anchors sit within ``radius_mm`` into one stacked
    label, so pads a pitch apart do not write over each other."""
    groups: list[list[tuple[float, float, str]]] = []
    for lab in labels:
        for grp in groups:
            if math.hypot(grp[0][0] - lab[0], grp[0][1] - lab[1]) <= radius_mm:
                grp.append(lab)
                break
        else:
            groups.append([lab])
    return [(float(np.mean([g[0] for g in grp])), float(np.mean([g[1] for g in grp])),
             "\n".join(g[2] for g in grp)) for grp in groups]


def _dc_terminals(ax, field: dict, result: dict, layer: str, first: bool) -> None:
    """Source ★ and sinks ● (✕ when unreachable). Every panel shows the
    markers; a label goes on the panel of the layer the pad snapped to (the
    first panel when it snapped nowhere), so each is written once."""
    pads = field["pads"]
    src = (result["source"]["ref"], result["source"]["pad"])
    sn = field["source_node"]
    if src in pads:
        x, y = pads[src].world_at
        ax.plot(x, y, marker="*", ms=17, color="#2da44e", mec=_INK, mew=0.8, zorder=7)
        if (sn[2] == layer) if sn is not None else first:
            ax.annotate(f"source {src[0]}.{src[1]}", (x, y), xytext=(-10, 12),
                        textcoords="offset points", ha="right", fontsize=8, color=_INK,
                        zorder=8, bbox=_BOX)
    labels = []
    for p in result.get("paths") or []:
        key = (p["sink"]["ref"], p["sink"]["pad"])
        if key not in pads:
            continue
        x, y = pads[key].world_at
        node = field["sink_nodes"].get(key)
        if p.get("reachable"):
            ax.plot(x, y, marker="o", ms=8, color="white", mec=_INK, mew=1.5, zorder=7)
        else:
            ax.plot(x, y, marker="X", ms=10, color=_TARGET, mec=_INK, mew=0.6, zorder=7)
        if (node[2] == layer) if node is not None else first:
            labels.append((x, y, _sink_label(p, field, bool(result.get("coupled")))))
    for x, y, text in _clustered(labels, radius_mm=2.5):
        ax.annotate(text, (x, y), xytext=(12, -14), textcoords="offset points",
                    va="top", fontsize=8, color=_INK, zorder=8, bbox=_BOX,
                    arrowprops={"arrowstyle": "-", "color": _MUTED, "lw": 0.6})


def _dc_view(field: dict, result: dict, outline: list) -> tuple:
    """``(x0, y0, x1, y1)`` of the view: the rail's copper and terminals with
    a margin, or the whole board when the rail covers most of it."""
    from silkrein.analysis.analysis.pdn_graph import _node_xy

    pads = field["pads"]
    pts = [_node_xy(n) for n in field["graph"].nodes]
    keys = [(result["source"]["ref"], result["source"]["pad"])]
    keys += [(p["sink"]["ref"], p["sink"]["pad"]) for p in result.get("paths") or []]
    pts += [pads[k].world_at for k in keys if k in pads]
    board = [p for loop in outline for p in loop]
    if not pts:
        pts = board or [(0.0, 0.0)]
    rx0, ry0 = np.min(pts, axis=0)
    rx1, ry1 = np.max(pts, axis=0)
    m = max(3.0, 0.15 * max(rx1 - rx0, ry1 - ry0))
    view = (rx0 - m, ry0 - m, rx1 + m, ry1 + m)
    if board:
        bx0, by0 = np.min(board, axis=0)
        bx1, by1 = np.max(board, axis=0)
        bm = 0.03 * max(bx1 - bx0, by1 - by0)
        whole = (bx0 - bm, by0 - bm, bx1 + bm, by1 + bm)
        if (view[2] - view[0]) * (view[3] - view[1]) > 0.5 * (whole[2] - whole[0]) * (
                whole[3] - whole[1]):
            return whole, False
        return view, True
    return view, False


def _dc_overview(ax, field: dict, result: dict, outline: list, view: tuple) -> None:
    """The whole board: its outline, every layer's rail copper in one ink, the
    terminals, and the zoomed view boxed — where the panels sit on the board."""
    from matplotlib.collections import LineCollection
    from matplotlib.patches import Rectangle

    g = field["graph"]
    for loop in outline:
        xy = np.asarray(loop + loop[:1])
        ax.plot(xy[:, 0], xy[:, 1], color=_INK, lw=1.2, zorder=3)
    for island in g.graph.get("pour_islands") or []:
        poly = np.asarray(island["poly"])
        ax.fill(poly[:, 0], poly[:, 1], fc=_FAINT, ec="none", zorder=1)
    segs = [seg for seg, *_rest in _drawn_tracks(field)]
    if segs:
        ax.add_collection(LineCollection(segs, colors=_MUTED, linewidths=1.0, zorder=2))
    ax.add_patch(Rectangle((view[0], view[1]), view[2] - view[0], view[3] - view[1],
                           fc="none", ec=_TOTAL, lw=1.4, ls="-", zorder=4))
    pads = field["pads"]
    src = (result["source"]["ref"], result["source"]["pad"])
    if src in pads:
        ax.plot(*pads[src].world_at, marker="*", ms=10, color="#2da44e", mec=_INK,
                mew=0.6, zorder=5)
    board = np.asarray([p for loop in outline for p in loop])
    bx0, by0 = board.min(axis=0)
    bx1, by1 = board.max(axis=0)
    m = 0.03 * max(bx1 - bx0, by1 - by0)
    ax.set_xlim(bx0 - m, bx1 + m)
    ax.set_ylim(by1 + m, by0 - m)
    ax.set_aspect("equal")
    ax.set_title("whole board — rail copper (grey), view (box)", fontsize=10,
                 color=_INK, loc="left")
    ax.tick_params(labelsize=7, colors=_MUTED)
    ax.set_xlabel("x (mm)", fontsize=8, color=_MUTED)
    ax.set_ylabel("y (mm)", fontsize=8, color=_MUTED)


def _dc_legend(fig) -> None:
    from matplotlib.lines import Line2D
    from matplotlib.patches import Patch

    handles = [
        Line2D([], [], marker="*", ms=12, color="#2da44e", mec=_INK, ls="none",
               label="source"),
        Line2D([], [], marker="o", ms=7, color="white", mec=_INK, mew=1.4, ls="none",
               label="sink (drop as reported)"),
        Line2D([], [], marker="X", ms=8, color=_TARGET, mec=_INK, ls="none",
               label="sink unreachable"),
        Line2D([], [], marker="o", ms=5, color="white", mec=_INK, ls="none", label="via"),
        Patch(fc="none", ec=_DEAD, hatch="////", label="rail copper not reached from source"),
        Line2D([], [], color=_DEAD, ls="--", label="track not reached from source"),
    ]
    fig.legend(handles=handles, loc="outside lower center", ncol=3, fontsize=8,
               frameon=False)


def plot_dc_pdn(pcb_path: str | Path, result: dict, out_png: str | Path, *,
                copper_thickness_m=None, via_resistance_ohm: float = 0.5e-3,
                include_zones: bool = True, zone_resolution_mm: float = 1.0) -> Path:
    """Draw an :func:`analyze_pdn` result as a drop heatmap and write ``out_png``.

    Pass the same copper / via / zone arguments the analysis ran with, so the
    field is solved on the same graph. One panel per copper layer the rail has
    tracks or pour on (a layer a via only passes through gets none); one colour
    scale (mV of drop from the source) for all. The view is the rail's copper
    and terminals; when that is a small part of the board, an inset shows where
    it sits on the outline.
    """
    plt = _require_pyplot()
    from matplotlib.colors import Normalize

    field = dc_drop_field(pcb_path, result, copper_thickness_m=copper_thickness_m,
                          via_resistance_ohm=via_resistance_ohm,
                          include_zones=include_zones, zone_resolution_mm=zone_resolution_mm)
    g, volts = field["graph"], field["voltages"]
    carried = {d.get("layer") or a[2] for a, b, d in g.edges(data=True)
               if d.get("kind") in ("track", "plane")}
    carried |= {tr.layer for tr, _pieces in field["tracks"]}
    carried |= {i["layer"] for i in g.graph.get("pour_islands") or []}
    layers = [ly for ly in field["copper_layers"] if ly in carried]
    layers = layers or field["copper_layers"][:1]
    vmax = max([v * 1e3 for v in volts.values()] + [1e-6])
    norm = Normalize(vmin=0.0, vmax=vmax)
    cmap = plt.get_cmap(_DROP_CMAP)

    outline = _board_outline(pcb_path)
    (x0, y0, x1, y1), zoomed = _dc_view(field, result, outline)
    overview = zoomed and bool(outline)
    n = len(layers) + int(overview)
    cols = n if n <= 3 else math.ceil(n / 2)
    rows = math.ceil(n / cols)
    panel_w = 6.0
    panel_h = panel_w * (y1 - y0) / max(x1 - x0, 1e-6)
    field["pt_per_mm"] = 72.0 * panel_w / max(x1 - x0, 1e-6)
    fig, axes = plt.subplots(rows, cols, figsize=(panel_w * cols + 1.4, panel_h * rows + 1.6),
                             dpi=130, squeeze=False, layout="constrained")
    for i, layer in enumerate(layers):
        ax = axes[i // cols][i % cols]
        for loop in outline:
            xy = np.asarray(loop + loop[:1])
            ax.plot(xy[:, 0], xy[:, 1], color=_INK, lw=1.4, zorder=6)
        _dc_layer_artists(ax, field, layer, norm, cmap)
        _dc_terminals(ax, field, result, layer, first=(i == 0))
        ax.set_xlim(x0, x1)
        ax.set_ylim(y1, y0)          # KiCad's y grows downward
        ax.set_aspect("equal")
        ax.set_title(layer, fontsize=10, color=_INK, loc="left")
        ax.tick_params(labelsize=7, colors=_MUTED)
        ax.set_xlabel("x (mm)", fontsize=8, color=_MUTED)
        ax.set_ylabel("y (mm)", fontsize=8, color=_MUTED)
    if overview:
        k = len(layers)
        _dc_overview(axes[k // cols][k % cols], field, result, outline, (x0, y0, x1, y1))
    for j in range(n, rows * cols):
        axes[j // cols][j % cols].set_visible(False)

    sm = plt.cm.ScalarMappable(norm=norm, cmap=cmap)
    cbar = fig.colorbar(sm, ax=axes.ravel().tolist(), shrink=0.85)
    cbar.set_label("drop from source (mV), every sink drawing at once", fontsize=9)
    _dc_legend(fig)
    worst = result.get("worst") or {}
    budget = result.get("budget_drop_mv")
    sub = (f"{result.get('total_current_a', 0):.3g} A delivered to "
           f"{sum(1 for p in result.get('paths') or [] if p.get('reachable'))} of "
           f"{len(result.get('paths') or [])} sink(s) · rail "
           f"{result.get('rail_voltage_v') or '?'} V"
           + (f" · budget {budget:.3g} mV" if budget else "")
           + (f" · worst {worst['ref']}.{worst['pad']} {worst['voltage_drop_mv']:.3g} mV"
              if worst else "")
           + {True: "", None: " · no verdict"}.get(result.get("all_within_budget"),
                                                    " · NOT all within budget"))
    fig.suptitle(f"DC IR drop — {result.get('net', '?')}\n{sub}", fontsize=11,
                 color=_INK, x=0.01, ha="left")
    out = Path(out_png)
    fig.savefig(out, bbox_inches="tight")
    plt.close(fig)
    return out


# --- the tools' one call -----------------------------------------------------


def _attach(result: dict, path: Path | None, draw) -> dict:
    """Draw into ``path`` and name it on the result as ``png``; a failure to
    draw is ``png_error``, never a lost analysis."""
    if path is None or not isinstance(result, dict) or not result.get("ok"):
        return result
    try:
        result["png"] = str(draw(path))
    except Exception as exc:  # the numbers stand without the picture
        result["png_error"] = f"{type(exc).__name__}: {exc}"
    return result


def attach_ac_png(result: dict, pcb_path: str | Path,
                  out_png: str | bool | Path | None) -> dict:
    """:func:`plot_ac_pdn` for ``analyze_ac_pdn_tool(out_png=…)``."""
    if not out_png or not isinstance(result, dict) or not result.get("ok"):
        return result
    path = resolve_out_png(out_png, pcb_path, ac_png_stem(result.get("rail", "rail")))
    return _attach(result, path, lambda p: plot_ac_pdn(result, p))


def attach_dc_png(result: dict, pcb_path: str | Path,
                  out_png: str | bool | Path | None, **solve) -> dict:
    """:func:`plot_dc_pdn` for ``analyze_pdn_tool(out_png=…)``; ``solve`` is
    the copper / via / zone arguments the analysis ran with."""
    if not out_png or not isinstance(result, dict) or not result.get("ok"):
        return result
    path = resolve_out_png(out_png, pcb_path, dc_png_stem(result.get("net", "net")))
    return _attach(result, path, lambda p: plot_dc_pdn(pcb_path, result, p, **solve))


__all__ = ["ac_png_stem", "attach_ac_png", "attach_dc_png", "dc_drop_field", "dc_png_stem",
           "plot_ac_pdn", "plot_dc_pdn", "resolve_out_png"]
