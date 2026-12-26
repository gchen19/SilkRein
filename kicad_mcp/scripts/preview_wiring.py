"""Wiring-preview render — the Goodhart guard for the placement solver.

The placement loop optimizes KRT's *placement-bound* count, a proxy. To check it
isn't gaming that proxy, you need to *see how the parts will wire up*. A placed
board is unrouted, so this draws the **ratsnest**: every net's pad-to-pad
connections as a minimum-spanning-tree of airwires over the actual placement —
crossings, long hops, and congestion around the IC jump out immediately. Nets
KRT flags as placement-bound (boxed by static obstacles) are drawn bold red, so
you can eyeball whether they're genuinely hard or whether the solver moved a part
to satisfy the metric without improving the real wiring.

With ``--loop`` it renders **before vs after** the route-feedback loop, so a move
the loop accepted can be judged by what it does to the airwire picture, not just
the KRT key.

``--route`` adds the **ground-truth** companion: Freerouting routes the board and
the actual copper is drawn (traces by layer + vias), reporting the SIGNAL
unconnected count (poured GND/PGND excluded, mirroring KRT's contract). This is
the real Goodhart check — if the KRT placement-bound proxy improves but FR's
signal-unconnected doesn't, the proxy and the router disagree (observed on
bq25622: the loop "closes" SYS by KRT but FR still leaves it unrouted). Two
caveats when reading it: (1) the panel routes the board **as built** — recipes
whose real flow needs pours + return vias (bq, tps61235) route degenerately here
(planes unrouted), so absolute counts are high and only the signal subset is
meaningful; (2) Freerouting is unseeded, so a single before/after delta is
indicative, not definitive — corroborate a surprising delta with a couple of runs
or the full pour/via flow.

Usage::

    python scripts/preview_wiring.py --recipe bq25622 [--loop] [--label L] [--dpi 200]

Output → ``renders/pcb/<YYYY-MM-DD>/<label>/`` (render-outputs convention):
one ``<recipe>[_after].wiring.png`` per panel + an ``INDEX.md``.
"""
from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

_HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(_HERE.parent))

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.pcb import footprint_geom as geom
from kicad_mcp.authoring.recipes.ground_truth_runner import parse_pcb
from kicad_mcp.authoring.pcb.route_feedback import refine_pcb_by_routability
from kicad_mcp.autorouter.routability import diagnose_routability, KiCadRoutingToolsBackend
from kicad_mcp.render_dir import category_render_dir
from kicad_mcp.scratch_dir import scratch_dir

_GROUND = {"GND", "PGND", "AGND", "DGND", "GNDA", "GNDD", "VSS"}

# Copper-layer colors for the routed-ground-truth panel.
_LAYER_COLOR = {
    "F.Cu": "#c0392b", "In1.Cu": "#27ae60", "In2.Cu": "#2980b9",
    "In3.Cu": "#e67e22", "In4.Cu": "#16a085", "B.Cu": "#8e44ad",
}


def _mst_edges(pts: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """Prim's MST over points (Euclidean) → the canonical ratsnest for a net."""
    n = len(pts)
    if n < 2:
        return []
    in_tree = {0}
    edges = []
    while len(in_tree) < n:
        best = None
        for i in in_tree:
            for j in range(n):
                if j in in_tree:
                    continue
                d = math.dist(pts[i], pts[j])
                if best is None or d < best[0]:
                    best = (d, i, j)
        edges.append((best[1], best[2]))
        in_tree.add(best[2])
    return edges


def _net_pad_points(circuit, parsed, by_ref):
    """net_name -> [pad world positions], using the emitted footprint poses."""
    out: dict[str, list[tuple[float, float]]] = {}
    for net in circuit.nets:
        pts = []
        for node in net.nodes:
            ref = node[0] if isinstance(node, (list, tuple)) else None
            pad = node[1] if isinstance(node, (list, tuple)) and len(node) > 1 else None
            fp = parsed["footprints"].get(ref)
            part = by_ref.get(ref)
            if fp is None or part is None:
                continue
            world = geom.pad_world_positions(part, at=tuple(fp["at"]),
                                             rot_deg=float(fp.get("rot", 0.0)))
            if pad in world:
                pts.append(world[pad])
        if len(pts) >= 2:
            out[net.name] = pts
    return out


def preview_wiring(pcb_path: Path, circuit, out_png: Path, *, title: str,
                   backend=None) -> dict:
    """Draw the placement + per-net airwire ratsnest, placement-bound nets in
    red. Returns the diagnose summary used for the highlight."""
    text = Path(pcb_path).read_text()
    parsed = parse_pcb(text)
    by_ref = {p.ref: p for p in circuit.parts}

    diag = diagnose_routability(pcb_path, route_nets=["*", "!GND", "!PGND"],
                                grid_step=0.05, clearance=0.15, track_width=0.2,
                                backend=backend)
    pbound = set(diag.get("placement_bound", []) or []) if diag.get("ok") else set()

    nets = _net_pad_points(circuit, parsed, by_ref)

    fig, ax = plt.subplots(figsize=(10, 10))
    xs, ys = [], []

    # courtyards + pads + ref labels
    for ref, fp in parsed["footprints"].items():
        part = by_ref.get(ref)
        fx, fy = fp["at"]
        if part is not None:
            rot = float(fp.get("rot", 0.0))
            from dataclasses import replace
            hw, hh = geom.courtyard_half_extents(
                replace(part, rotation_deg=rot) if rot != part.rotation_deg else part)
            ax.add_patch(Rectangle((fx - hw, fy - hh), 2 * hw, 2 * hh,
                                   fill=True, facecolor="#eef2f6",
                                   edgecolor="#9bb0c1", lw=0.8, zorder=1))
            xs += [fx - hw, fx + hw]
            ys += [fy - hh, fy + hh]
        ax.text(fx, fy, ref, fontsize=7, ha="center", va="center",
                color="#26323d", zorder=4, weight="bold")
        for pad in fp.get("pads", []):
            # local pad → world (rotate by footprint rotation)
            rot = math.radians(float(fp.get("rot", 0.0)))
            lx, ly = pad["at"]
            wx = fx + lx * math.cos(rot) - ly * math.sin(rot)
            wy = fy + lx * math.sin(rot) + ly * math.cos(rot)
            ax.plot(wx, wy, marker="s", ms=2.0, color="#c9a227", zorder=3)

    # airwires: regular nets faint gray; placement-bound bold red; power dashed
    for name, pts in nets.items():
        bound = name in pbound
        power = name.upper() in _GROUND or name.upper().startswith(("V", "+", "PVD", "VBUS", "VIN", "VOUT", "SYS"))
        if bound:
            color, lw, z, alpha, ls = "#d62728", 2.2, 6, 0.95, "-"
        elif power:
            color, lw, z, alpha, ls = "#5b8fb0", 0.8, 2, 0.55, (0, (4, 3))
        else:
            color, lw, z, alpha, ls = "#7f7f7f", 0.8, 2, 0.5, "-"
        for i, j in _mst_edges(pts):
            (x0, y0), (x1, y1) = pts[i], pts[j]
            ax.plot([x0, x1], [y0, y1], color=color, lw=lw, alpha=alpha,
                    ls=ls, zorder=z)
        if bound:  # label the boxed net at its centroid
            cx = sum(p[0] for p in pts) / len(pts)
            cy = sum(p[1] for p in pts) / len(pts)
            ax.text(cx, cy, name, fontsize=8, color="#d62728", weight="bold",
                    ha="center", va="bottom", zorder=7)

    ax.set_aspect("equal")
    ax.invert_yaxis()                       # KiCad y is downward
    ax.margins(0.05)
    pb = ", ".join(sorted(pbound)) or "none"
    sub = (f"placement-bound (red): {pb}   |   "
           f"unconnected pads: {int((diag.get('summary') or {}).get('pads_total',0)) - int((diag.get('summary') or {}).get('pads_connected',0))}"
           if diag.get("ok") else "KRT unavailable — airwires only")
    ax.set_title(f"{title}\n{sub}", fontsize=11)
    ax.grid(True, lw=0.3, alpha=0.3)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=args_dpi[0])
    plt.close(fig)
    return {"placement_bound": sorted(pbound), "summary": diag.get("summary")}


def render_routed(pcb_path: Path, circuit, out_png: Path, *, title: str,
                  fr_backend, passes: int, timeout: float) -> dict:
    """Route ``pcb_path`` with Freerouting and draw the ACTUAL copper (traces
    colored by layer + vias) — the ground-truth companion to the airwire view.
    Reports the remaining unconnected items so before-vs-after-loop is a real
    routed comparison, not a proxy one. Returns {ok, unconnected, tracks}."""
    from kicad_mcp.autorouter.orchestrator import autoroute
    from kicad_mcp.analysis.pdn import _parse_pcb

    routed = out_png.parent / (out_png.stem + ".kicad_pcb")
    r = autoroute(pcb_path, fr_backend, options={"passes": passes},
                  out_pcb=routed, timeout_s=timeout, verify=False)
    ok = bool(r.get("ok"))
    # Signal-routability metric: count unconnected items EXCLUDING the poured
    # nets (GND/PGND) — FR doesn't route planes as tracks, so counting them is
    # noise that swamps the real signal. Mirrors KRT's "*,!GND,!PGND" contract,
    # making this a trustworthy before/after Goodhart check. (Raw total kept too.)
    unrouted = sig_unrouted = viol = None
    sig_nets: list[str] = []
    if ok and routed.exists():
        from kicad_mcp.cli import KiCadCli
        from silkrein.core.run_report import require_report
        rep = require_report(KiCadCli().drc(routed, report_path=out_png.parent / (out_png.stem + ".drc.json"),
                                            schematic_parity=False, rules_from=routed))
        unc = rep.get("unconnected_items", [])
        unrouted = len(unc)
        viol = len(rep.get("violations", []))
        net_re = re.compile(r"\[([^\]]+)\]")
        sig = set()
        for u in unc:
            nets = {net_re.search(it.get("description", "")).group(1)
                    for it in (u.get("items") or [])
                    if net_re.search(it.get("description", ""))}
            for n in nets:
                if n.upper() not in _GROUND:
                    sig.add((u.get("uuid"), n))
                    sig_nets.append(n)
        sig_unrouted = len(sig)

    text = Path(pcb_path).read_text()
    parsed = parse_pcb(text)
    by_ref = {p.ref: p for p in circuit.parts}

    fig, ax = plt.subplots(figsize=(10, 10))
    # faint placement context
    from dataclasses import replace as _replace
    for ref, fp in parsed["footprints"].items():
        part = by_ref.get(ref)
        fx, fy = fp["at"]
        if part is not None:
            rot = float(fp.get("rot", 0.0))
            hw, hh = geom.courtyard_half_extents(
                _replace(part, rotation_deg=rot) if rot != part.rotation_deg else part)
            ax.add_patch(Rectangle((fx - hw, fy - hh), 2 * hw, 2 * hh, fill=False,
                                   edgecolor="#c8d2da", lw=0.7, zorder=1))
        ax.text(fx, fy, ref, fontsize=6, ha="center", va="center",
                color="#9aa7b1", zorder=2)

    layers_seen = set()
    if ok and routed.exists():
        rp = _parse_pcb(routed)
        for t in rp["tracks"]:
            col = _LAYER_COLOR.get(t.layer, "#555555")
            layers_seen.add(t.layer)
            ax.plot([t.start[0], t.end[0]], [t.start[1], t.end[1]],
                    color=col, lw=max(0.8, t.width_mm * 6), solid_capstyle="round",
                    alpha=0.9, zorder=5)
        for v in rp.get("vias", []):
            ax.plot(v.at[0], v.at[1], marker="o", ms=3.5, mfc="white",
                    mec="#333333", mew=0.8, zorder=6)
    from matplotlib.lines import Line2D
    legend = [Line2D([0], [0], color=_LAYER_COLOR.get(l, "#555"), lw=2, label=l)
              for l in sorted(layers_seen)]
    if legend:
        ax.legend(handles=legend, loc="upper right", fontsize=8, framealpha=0.9)

    ax.set_aspect("equal")
    ax.invert_yaxis()
    ax.margins(0.05)
    sig_list = ", ".join(sorted(set(sig_nets))) or "none"
    status = (f"FR routed: ok={ok}  |  SIGNAL unconnected: {sig_unrouted} "
              f"({sig_list})  |  total unconnected (incl. poured GND): {unrouted}  "
              f"|  DRC violations: {viol}") if ok else \
             f"FR route FAILED ({r.get('stage')}: {r.get('reason')})"
    ax.set_title(f"{title}\n{status}", fontsize=10)
    ax.grid(True, lw=0.3, alpha=0.3)
    fig.tight_layout()
    out_png.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_png, dpi=args_dpi[0])
    plt.close(fig)
    return {"ok": ok, "signal_unconnected": sig_unrouted, "signal_nets": sorted(set(sig_nets)),
            "unconnected": unrouted, "violations": viol}


args_dpi = [200]  # set from CLI


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recipe", required=True, help="layout recipe to build with")
    ap.add_argument("--spec", default=None,
                    help="path to a spec JSON to build (default: the recipe's "
                         "bundled test spec)")
    ap.add_argument("--loop", action="store_true",
                    help="also render after the route-feedback loop")
    ap.add_argument("--route", action="store_true",
                    help="add the FR-routed ground-truth panel (slower)")
    ap.add_argument("--passes", type=int, default=8, help="Freerouting passes")
    ap.add_argument("--timeout", type=float, default=300.0)
    ap.add_argument("--label", default=None)
    ap.add_argument("--dpi", type=int, default=200)
    a = ap.parse_args()
    args_dpi[0] = a.dpi

    label = a.label or f"{a.recipe}-wiring"
    out_dir = category_render_dir("pcb", label)

    import json as _json
    # Build tree: the artifacts are the PNGs + INDEX.md under `out_dir`, so the
    # project itself is scratch (SR-885).
    td = scratch_dir(prefix="preview_wiring_")
    if a.spec:                       # render any spec file (e.g. the congestion fixture)
        spec_obj = _json.loads(Path(a.spec).read_text())
        build_kwargs = {}
    else:
        spec_mod = _recipe_spec(a.recipe)
        spec_mod["register"]()
        spec_obj = spec_mod["spec"]
        build_kwargs = spec_mod.get("build_kwargs", {})
    res = build_project(spec_obj, td / "p", project_name=a.recipe,
                        place_board=True, layout_recipes=[a.recipe], **build_kwargs)
    pcb = Path(res["files"]["pcb"])
    circuit = pcb_writer.parse_spec(spec_obj, strict=True)
    be = KiCadRoutingToolsBackend()

    fr = None
    if a.route:
        from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
        fr = FreeroutingJarBackend()
        avail, why = fr.available()
        if not avail:
            print(f"[--route] Freerouting unavailable, skipping routed panels: {why}")
            fr = None

    written = []
    p0 = out_dir / f"{a.recipe}.wiring.png"
    preview_wiring(pcb, circuit, p0, title=f"{a.recipe} — placed (before loop)", backend=be)
    written.append(p0)
    if fr:
        pr0 = out_dir / f"{a.recipe}.routed.png"
        s = render_routed(pcb, circuit, pr0, title=f"{a.recipe} — FR routed (before loop)",
                          fr_backend=fr, passes=a.passes, timeout=a.timeout)
        print(f"  [before] signal-unconnected={s['signal_unconnected']} {s['signal_nets']} "
              f"| total={s['unconnected']} violations={s['violations']}")
        written.append(pr0)

    if a.loop:
        rf = refine_pcb_by_routability(pcb, circuit, out_pcb=td / "after.kicad_pcb")
        after = Path(rf.out_pcb) if rf.out_pcb else pcb
        moves = "; ".join(f"{m['ref']} {m['key_before']}->{m['key_after']}" for m in rf.moves) or "no move"
        p1 = out_dir / f"{a.recipe}_after.wiring.png"
        preview_wiring(after, circuit, p1,
                       title=f"{a.recipe} — after loop ({moves})", backend=be)
        written.append(p1)
        if fr:
            pr1 = out_dir / f"{a.recipe}_after.routed.png"
            s = render_routed(after, circuit, pr1, title=f"{a.recipe} — FR routed (after loop)",
                              fr_backend=fr, passes=a.passes, timeout=a.timeout)
            print(f"  [after]  signal-unconnected={s['signal_unconnected']} {s['signal_nets']} "
                  f"| total={s['unconnected']} violations={s['violations']}")
            written.append(pr1)

    idx = out_dir / "INDEX.md"
    idx.write_text(f"# {a.recipe} wiring preview\n\n"
                   + "\n".join(f"- ![{p.name}]({p.name})" for p in written) + "\n")
    print("wrote:")
    for p in written:
        print("  ", p)
    print("  ", idx)


def _recipe_spec(recipe: str) -> dict:
    """Resolve a recipe to its driving spec + footprint register fn by reusing
    the genuine test module that owns it."""
    import importlib.util
    table = {
        "bq25622": ("test_bq25622_genuine", "_spec", "_register", {"extra_lib_symbols": "LIB_SYMBOLS"}),
        "tps61235": ("test_wide_traces", "_SPEC", "_register", {}),
        "adp5052": ("test_adp5052_genuine", "_spec", "_register", {}),
    }
    if recipe not in table:
        raise SystemExit(f"no spec wired for {recipe!r}; known: {sorted(table)}")
    modname, spec_attr, reg_attr, kw = table[recipe]
    s = importlib.util.spec_from_file_location(modname, _HERE.parent / "tests" / f"{modname}.py")
    m = importlib.util.module_from_spec(s)
    s.loader.exec_module(m)
    spec_val = getattr(m, spec_attr)
    spec = spec_val() if callable(spec_val) else spec_val
    build_kwargs = {k: getattr(m, v) for k, v in kw.items()}
    return {"spec": spec, "register": getattr(m, reg_attr), "build_kwargs": build_kwargs}


if __name__ == "__main__":
    main()
