#!/usr/bin/env python3
"""SR-2549 — the BGA baseline bench: build, look, place-check, route, count balls.

What the pipeline does with a BGA board TODAY, before any fanout stage (SR-2551)
or escape-feasibility check (SR-2550) exists. Everything goes through the MCP
tool functions (``kicad_mcp.tools.*``) so the numbers are the ones an agent
gets; the one Python-only arm (``fanout_prepass=True``) says so in its name.

    cd kicad_mcp
    export PYTHONPATH=$PWD FREEROUTING_JAVA=~/.local/opt/jdk25/bin/java
    B=../experiments/bga_baseline_2549/bench.py
    .venv/bin/python $B build bga100_stm32f103 --work /tmp/bga
    .venv/bin/python $B route bga100_stm32f103 --arm krt --timeout 600 --work /tmp/bga
    .venv/bin/python $B census /tmp/bga/bga100_stm32f103/krt/routed.kicad_pcb
    .venv/bin/python $B report /tmp/bga

Arms (``route --arm``):

* ``fr``         ``autoroute(engine="freerouting")`` — MCP defaults, i.e. with
                 the cooperative KRT finish.
* ``krt``        ``autoroute(engine="krt")``.
* ``best``       ``autoroute(engine="best")``.
* ``fr_fanout``  Python-only ``autorouter.autoroute(fanout_prepass=True)`` on
                 the Freerouting backend (the perimeter dogbone pre-pass).
* ``fan_fr`` / ``fan_krt``  SR-2551: ``autoroute(engine=…, fanout="bga",
                 fanout_options=--fanout-opts)`` — the fanout stage, then the
                 engine on the fanned board.
* ``regrade``    no route: grade ``--board`` as an arm named ``--name`` (the
                 exploratory hand-run boards).

The verdict of every arm is this script's own: the routed board is copied,
its zones refilled, and ``kicad-cli pcb drc`` run in place against the
pre-route board's rules. A router's summary is recorded, never believed.

Only ONE Freerouting java may run on this box. ``route`` refuses to start an
FR-using arm while ``freerouting_busy()`` says another is live.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import shutil
import subprocess
import sys
import time
from collections import Counter
from pathlib import Path

# SR-2971: Freerouting's pass-cap memo is box-wide history keyed on the DSN — a board
# routed before runs capped and leaves its finish more time. Comparisons pin it off.
os.environ["SILKROUTE_FR_PASS_CAPS"] = "off"

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
PKG = REPO / "kicad_mcp"
SPECS = PKG / "tests/datasets/bga_2549"

import kicad_mcp  # noqa: E402

assert str(PKG) in kicad_mcp.__path__[0], (
    f"measuring the wrong tree: {kicad_mcp.__path__} (set PYTHONPATH={PKG})")

from kicad_mcp import sexpr  # noqa: E402
from kicad_mcp.cli import KiCadCli  # noqa: E402

FIXTURES = {
    "bga100_stm32f103": dict(bga="U1", pitch=0.8),
    "bga216_stm32f429_sdram": dict(bga="U1", pitch=0.8),
    "ufbga81_stm32u073_hdi": dict(bga="U1", pitch=0.5),
}
# What a real BGA board carries and what the build_project tool tells a caller
# to pass on >= 4 layers: a GND plane and a power plane, solid (no thermal
# spokes on chip passives).
BUILD_KW = dict(generate_pours=True, pour_power_planes=True, pour_thermal=False)


# ── board reading ───────────────────────────────────────────────────────────

def _kids(node, head):
    return [c for c in node if isinstance(c, list) and c and str(c[0]) == head]


def _kid(node, head):
    got = _kids(node, head)
    return got[0] if got else None


def _net_name(node) -> str:
    n = _kid(node, "net")
    if n is None:
        return ""
    return str(n[-1]) if len(n) > 1 else ""


def read_board(pcb: Path) -> dict:
    """Pads (absolute mm), track segments and vias of a KiCad 10 board."""
    root = sexpr.load(pcb)
    net_by_id = {}
    for n in _kids(root, "net"):
        if len(n) >= 3:
            net_by_id[str(n[1])] = str(n[2])

    def net_of(node):
        name = _net_name(node)
        return net_by_id.get(name, name)

    pads = []
    for fp in _kids(root, "footprint"):
        at = _kid(fp, "at")
        fx, fy = float(at[1]), float(at[2])
        rot = float(at[3]) if len(at) > 3 else 0.0
        ref = ""
        for prop in _kids(fp, "property"):
            if str(prop[1]) == "Reference":
                ref = str(prop[2])
        th = math.radians(rot)
        for pad in _kids(fp, "pad"):
            pat = _kid(pad, "at")
            px, py = float(pat[1]), float(pat[2])
            size = _kid(pad, "size")
            pads.append(dict(
                ref=ref, pad=str(pad[1]), kind=str(pad[2]),
                x=fx + px * math.cos(th) + py * math.sin(th),
                y=fy - px * math.sin(th) + py * math.cos(th),
                lx=px, ly=py,
                w=float(size[1]), h=float(size[2]), net=net_of(pad),
                layers=[str(x) for x in (_kid(pad, "layers") or [])[1:]]))
    segs = []
    for s in _kids(root, "segment"):
        a, b = _kid(s, "start"), _kid(s, "end")
        segs.append(dict(x1=float(a[1]), y1=float(a[2]), x2=float(b[1]), y2=float(b[2]),
                         w=float(_kid(s, "width")[1]), layer=str(_kid(s, "layer")[1]),
                         net=net_of(s)))
    vias = []
    for v in _kids(root, "via"):
        at = _kid(v, "at")
        vias.append(dict(x=float(at[1]), y=float(at[2]), size=float(_kid(v, "size")[1]),
                         drill=float(_kid(v, "drill")[1]), net=net_of(v),
                         layers=[str(x) for x in _kid(v, "layers")[1:]]))
    return dict(pads=pads, segs=segs, vias=vias)


# ── the ball census ─────────────────────────────────────────────────────────

def _has_net(net: str) -> bool:
    return bool(net) and not net.startswith("unconnected-")


def ball_census(pcb: Path, ref: str, pitch: float, drc_report: dict | None = None) -> dict:
    """Per BGA ball that carries a net: does copper leave it, by ring.

    ``escaped`` = a same-net track segment ends on the pad, or a same-net via
    sits on it (via-in-pad). ``ring`` 1 is the outermost row/column of the
    footprint's full lattice (depopulated sites still count as lattice).
    ``open`` = the pad is named in KiCad DRC's ``unconnected_items`` of the
    refilled board — the oracle; ``escaped`` is only where the copper is.
    """
    b = read_board(pcb)
    balls = [p for p in b["pads"] if p["ref"] == ref]
    if not balls:
        return {"error": f"no pads for {ref}"}
    xs = sorted({round(p["lx"] / pitch * 2) for p in balls})
    ys = sorted({round(p["ly"] / pitch * 2) for p in balls})
    # lattice index from local coordinates (half-pitch units tolerate an even grid)
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
    ncol, nrow = (x1 - x0) // 2 + 1, (y1 - y0) // 2 + 1
    for p in balls:
        i = (round(p["lx"] / pitch * 2) - x0) // 2
        j = (round(p["ly"] / pitch * 2) - y0) // 2
        p["ring"] = min(i, ncol - 1 - i, j, nrow - 1 - j) + 1

    open_pads: set[str] = set()
    for item in (drc_report or {}).get("unconnected_items", []) or []:
        for it in item.get("items", []):
            d = it.get("description", "")
            if f" of {ref}" in d and d.startswith(("Pad ", "PTH pad ", "BGA pad ", "SMD pad ")):
                # "Pad A1 [NET] of U1 on F.Cu"
                parts = d.split()
                open_pads.add(parts[parts.index("pad") + 1] if "pad" in parts
                              else parts[1])

    rows = []
    for p in balls:
        if not _has_net(p["net"]):
            continue
        r = max(p["w"], p["h"]) / 2 + 1e-3
        seg_touch = any(
            s["net"] == p["net"] and s["layer"] in p["layers"] and (
                math.hypot(s["x1"] - p["x"], s["y1"] - p["y"]) <= r
                or math.hypot(s["x2"] - p["x"], s["y2"] - p["y"]) <= r)
            for s in b["segs"])
        via_in = any(v["net"] == p["net"] and math.hypot(v["x"] - p["x"], v["y"] - p["y"]) <= r
                     for v in b["vias"])
        rows.append(dict(pad=p["pad"], net=p["net"], ring=p["ring"],
                         escaped=seg_touch or via_in, via_in_pad=via_in,
                         open=p["pad"] in open_pads))

    def tally(sel):
        sel = list(sel)
        return dict(balls=len(sel), escaped=sum(r["escaped"] for r in sel),
                    via_in_pad=sum(r["via_in_pad"] for r in sel),
                    open=sum(r["open"] for r in sel))

    by_ring = {str(k): tally(r for r in rows if r["ring"] == k)
               for k in sorted({r["ring"] for r in rows})}
    # where the vias are, relative to the ball field
    bx0, bx1 = min(p["x"] for p in balls), max(p["x"] for p in balls)
    by0, by1 = min(p["y"] for p in balls), max(p["y"] for p in balls)
    where = Counter()
    for v in b["vias"]:
        dx = max(bx0 - v["x"], 0, v["x"] - bx1)
        dy = max(by0 - v["y"], 0, v["y"] - by1)
        d = math.hypot(dx, dy)
        if d == 0:
            on_pad = any(math.hypot(v["x"] - p["x"], v["y"] - p["y"]) <= max(p["w"], p["h"]) / 2
                         for p in balls)
            where["in_field_on_ball" if on_pad else "in_field_between_balls"] += 1
        elif d <= 2.0:
            where["within_2mm_of_field"] += 1
        else:
            where["beyond_2mm"] += 1
    return dict(
        ref=ref, lattice=[ncol, nrow], balls_total=len(balls), balls_with_net=len(rows),
        outer_two_rings=tally(r for r in rows if r["ring"] <= 2),
        interior=tally(r for r in rows if r["ring"] > 2),
        by_ring=by_ring, vias_total=len(b["vias"]), vias_where=dict(where),
        via_sizes=dict(Counter(f"{v['size']}/{v['drill']}" for v in b["vias"])),
        not_escaped=sorted(f"{r['pad']}[{r['net']}]r{r['ring']}" for r in rows
                           if not r["escaped"]),
        open_pads=sorted(f"{r['pad']}[{r['net']}]r{r['ring']}" for r in rows if r["open"]))


# ── grading ─────────────────────────────────────────────────────────────────

def _copy_board(src: Path, dst: Path, rules_from: Path) -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    for ext in (".kicad_pro", ".kicad_dru", ".kicad_prl"):
        side = rules_from.with_suffix(ext)
        if side.exists():
            shutil.copy2(side, dst.with_suffix(ext))


def grade(board: Path, pre: Path, work: Path) -> dict:
    """Refill, then KiCad DRC in place with the pre-route board's rules."""
    cli = KiCadCli()
    graded = work / "graded.kicad_pcb"
    _copy_board(board, graded, pre)
    refill = cli.refill_zones(graded, rules_from=pre)
    drc = cli.drc(graded, report_path=work / "graded.drc.json",
                  schematic_parity=False, rules_from=pre)
    rep = drc.report or {}
    errs = Counter(v["type"] for v in rep.get("violations", [])
                   if v.get("severity") == "error")
    warns = Counter(v["type"] for v in rep.get("violations", [])
                    if v.get("severity") == "warning")
    b = read_board(graded)
    track = sum(math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"]) for s in b["segs"])
    by_layer = Counter()
    for s in b["segs"]:
        by_layer[s["layer"]] += math.hypot(s["x2"] - s["x1"], s["y2"] - s["y1"])
    return dict(graded=str(graded), refill_rc=refill.returncode,
                unconnected=len(rep.get("unconnected_items", []) or []),
                drc_errors=sum(errs.values()), drc_errors_by_type=dict(errs),
                drc_warnings_by_type=dict(warns), vias=len(b["vias"]),
                track_mm=round(track, 1),
                track_mm_by_layer={k: round(v, 1) for k, v in sorted(by_layer.items())},
                _report=rep)


def grade_and_census(board: Path, pre: Path, work: Path, fx: str) -> dict:
    g = grade(board, pre, work)
    rep = g.pop("_report")
    cfg = FIXTURES[fx]
    g["balls"] = ball_census(Path(g["graded"]), cfg["bga"], cfg["pitch"], rep)
    return g


# ── build ───────────────────────────────────────────────────────────────────

def _short(v, n=4000):
    s = json.dumps(v, default=str)
    return v if len(s) <= n else s[:n] + f"... (+{len(s) - n} chars)"


def cmd_build(a) -> int:
    from kicad_mcp.render_dir import category_render_dir
    from kicad_mcp.tools import authoring, placement, routing

    fx = a.fixture
    spec = json.loads((SPECS / f"{fx}.spec.json").read_text())
    out = Path(a.work) / fx / "build"
    if out.exists():
        shutil.rmtree(out)
    kw = dict(BUILD_KW)
    kw.update(json.loads(a.build_kw) if a.build_kw else {})
    t = time.time()
    if a.board_only:           # seconds, same board (SR-1969): for routing while sch_gd runs
        from kicad_mcp.authoring import project_builder as pb
        res = pb.build_project(spec, out, project_name=fx, schematic=False, **kw)
        pcb = Path(res["files"]["pcb"])
        _copy_board(pcb, out.parent / "pre" / pcb.name, pcb)
        print(json.dumps({"ok": res.get("ok"), "pcb": str(pcb),
                          "warnings": res.get("warnings")}, indent=1, default=str))
        return 0 if res.get("ok") else 1
    res = authoring.build_project(spec, str(out), project_name=fx, **kw)
    rec: dict = {"fixture": fx, "build_kw": kw, "build_wall_s": round(time.time() - t, 1),
                 "ok": res.get("ok"), "error": res.get("error"),
                 "warnings": res.get("warnings"),
                 "netlist_partition": res.get("netlist_partition"),
                 "placement": _short(res.get("placement")),
                 "netclass_fab_clamps": res.get("netclass_fab_clamps"),
                 "auto_split": _short(res.get("auto_split"), 1500)}
    (out.parent / "build_result.full.json").write_text(json.dumps(res, indent=1, default=str))
    if not res.get("ok"):
        (out.parent / "build.json").write_text(json.dumps(rec, indent=1, default=str))
        print(json.dumps(rec, indent=1, default=str))
        return 1
    sch, pcb = Path(res["files"]["sch"]), Path(res["files"]["pcb"])
    cli = KiCadCli()
    erc = cli.erc(sch, report_path=out.parent / "erc.json").report or {}
    ev = [v for s in erc.get("sheets", []) for v in s.get("violations", [])]
    rec["erc"] = dict(errors=sum(v["severity"] == "error" for v in ev),
                      warnings=sum(v["severity"] == "warning" for v in ev),
                      by_type=dict(Counter(f"{v['severity']}:{v['type']}" for v in ev)))
    pre = out.parent / "pre" / pcb.name
    _copy_board(pcb, pre, pcb)
    g = grade_and_census(pre, pcb, out.parent / "pre", fx)
    rec["drc_unrouted"] = {k: g[k] for k in ("unconnected", "drc_errors", "drc_errors_by_type",
                                             "drc_warnings_by_type", "vias", "track_mm")}
    rec["balls_unrouted"] = g["balls"]
    # step 3: render both and LOOK
    sdir = category_render_dir("schematic", f"2549-{fx}")
    r = authoring.render_schematic(str(sch), str(sdir / f"{fx}.png"), dpi=150)
    rec["schematic_pages"] = r.get("pages") or [r.get("png_path")]
    rv = subprocess.run([sys.executable, str(PKG / "scripts/review_board.py"), str(pcb),
                         "--label", f"2549-{fx}-placed"], capture_output=True, text=True,
                        env={**os.environ, "PYTHONPATH": str(PKG)})
    rec["board_render"] = (rv.stdout.strip().splitlines() or [rv.stderr[-400:]])[-6:]
    t = time.time()
    cp = placement.check_placement(str(pcb), spec=spec)
    rec["check_placement"] = _short(cp, 6000)
    rec["check_placement_legal"] = cp.get("legal")
    ch = placement.report_placement_channels(str(pcb))
    (out.parent / "channels.json").write_text(json.dumps(ch, indent=1, default=str))
    rec["placement_channels"] = _short(
        {k: v for k, v in ch.items() if k not in ("sides",)}
        | {"sides_of_bga": [s for s in ch.get("sides", []) if s.get("part") == "U1"]}, 6000)
    dr = routing.diagnose_routability(str(pcb), timeout_s=a.diag_timeout)
    (out.parent / "diagnose.json").write_text(json.dumps(dr, indent=1, default=str))
    rec["diagnose_routability"] = _short(dr, 6000)
    rec["checks_wall_s"] = round(time.time() - t, 1)
    (out.parent / "build.json").write_text(json.dumps(rec, indent=1, default=str))
    print(json.dumps(rec, indent=1, default=str))
    return 0


# ── route ───────────────────────────────────────────────────────────────────

def _child_cpu() -> float:
    import resource
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return ru.ru_utime + ru.ru_stime


def _pre(work: Path, fx: str) -> Path:
    return work / fx / "build" / f"{fx}.kicad_pcb"


def cmd_route(a) -> int:
    from kicad_mcp.autorouter.freerouting import freerouting_busy
    from kicad_mcp.tools import routing

    fx, arm, work = a.fixture, a.arm, Path(a.work)
    pre = Path(a.pre) if a.pre else _pre(work, fx)
    name = a.name or arm
    adir = work / fx / name
    if adir.exists():
        shutil.rmtree(adir)
    adir.mkdir(parents=True)
    src = adir / pre.name
    _copy_board(pre, src, pre)
    routed = adir / "routed.kicad_pcb"
    row: dict = dict(fixture=fx, arm=name, timeout_s=a.timeout, pre=str(pre),
                     started=time.strftime("%Y-%m-%dT%H:%M:%S"), load1=os.getloadavg()[0])
    if arm not in ("krt", "fan_krt", "regrade"):     # krt_then_fr: FR finishes
        busy = freerouting_busy()
        if busy:
            print(f"REFUSED: another Freerouting is live: {busy}", file=sys.stderr)
            return 3
    t = time.time()
    cpu0 = _child_cpu()
    res: dict = {}
    try:
        if arm == "regrade":
            shutil.copy2(a.board, routed)
        elif arm == "fr_fanout":
            from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
            res = autoroute(src, FreeroutingJarBackend(), out_pcb=routed,
                            timeout_s=a.timeout, cooperative=True, fanout_prepass=True)
        else:
            engine = {"fr": "freerouting", "krt": "krt", "best": "best",
                      "krt_then_fr": "krt_then_fr",
                      "fan_fr": "freerouting", "fan_krt": "krt"}[arm]
            kw = {}
            if arm.startswith("fan_"):
                kw = {"fanout": "bga",
                      "fanout_options": json.loads(a.fanout_opts or "{}")}
            res = routing.autoroute(str(src), out_pcb=str(routed), timeout_s=a.timeout,
                                    engine=engine, **kw)
    except Exception as exc:  # a crash is a row
        res = {"ok": False, "stage": "exception", "reason": f"{type(exc).__name__}: {exc}"}
    row["wall_s"] = round(time.time() - t, 1)
    # CPU seconds of the router subprocesses: the box is shared, wall alone lies
    row["cpu_s"] = round(_child_cpu() - cpu0, 1)
    (adir / "result.json").write_text(json.dumps(res, indent=1, default=str))
    row["router"] = {k: res.get(k) for k in (
        "ok", "stage", "reason", "engine_chosen", "drc_clean", "unconnected_after",
        "drc_errors_by_type", "not_clean_reasons", "timed_out", "partial") if k in res}
    if isinstance(res.get("fanout"), dict) and "parts" in res["fanout"]:
        fo = res["fanout"]       # SR-2551 stage report: keep the counts, not 35 rows
        part_keys = ("ref", "kind", "ok", "reason", "balls_to_escape", "escaped",
                     "refused", "left_to_router", "by_method", "refused_by_reason",
                     "vias_placed_by_tool", "vias_refused_by_oracle",
                     "tracks_refused_by_oracle")
        row["fanout_stage"] = {
            **{k: fo.get(k) for k in (
                "mode", "copper", "copper_stamped", "copper_survived", "unlocked",
                "routed_board", "drc_errors_added_by_type")},
            "via_in_pad_stamped": (fo.get("via_in_pad") or {}).get("stamped"),
            "parts": [{k: p.get(k) for k in part_keys} for p in fo["parts"]]}
    for k in ("fanout", "cooperative", "engines", "arm_budgets", "edge_keepout",
              "plane_layers"):
        if k in res:
            row[k] = _short(res[k], 2500)
    row["warnings"] = _short(res.get("warnings"), 3000)
    out_board = Path(res.get("pcb_out") or routed)
    if out_board.exists():
        row.update(grade_and_census(out_board, pre, adir, fx))
        if res.get("ok") is False and (arm.startswith("fan_")
                                       or not row["vias"] and not row["track_mm"]):
            row["no_board"] = True       # the engine left the input copy: nothing routed
    else:
        row["no_board"] = True
    with (work / "rows.jsonl").open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
    print(json.dumps(row, indent=1, default=str))
    return 0


def cmd_fanout(a) -> int:
    """EXPLORATORY, not product code: KRT's own ``bga_fanout.py`` run by hand.

    Via / track / clearance are the board's Default net class, sizes exact
    (``--escalation off``), the project file left alone
    (``--no-fix-drc-settings``), the poured inner layers forbidden and declared
    as the plane plan. Writes ``<work>/<fx>/<name>/fanned.kicad_pcb`` and a row.
    """
    from kicad_mcp.autorouter.fanout_prepass import board_design_rules
    from kicad_mcp.autorouter.routability import _find_krt_dir, _find_krt_python

    fx, work = a.fixture, Path(a.work)
    pre = Path(a.pre) if a.pre else _pre(work, fx)
    name = a.name or f"x_bga_fanout_{a.method}"
    adir = work / fx / name
    if adir.exists():
        shutil.rmtree(adir)
    adir.mkdir(parents=True)
    src = adir / pre.name
    _copy_board(pre, src, pre)
    rules = board_design_rules(src)
    text = src.read_text()
    import re
    copper = re.findall(r'\(\d+ "((?:F|B|In\d+)\.Cu)"', text)
    planes = dict(re.findall(r'\(zone\s*\(net_name "([^"]+)"\)\s*\(layer "([^"]+)"\)',
                             re.sub(r'\(net \d+\)\s*', '', text)))
    plane_layers = set(planes.values())
    kdir = _find_krt_dir()
    fanned = adir / "fanned.kicad_pcb"
    cmd = [_find_krt_python(kdir), str(kdir / "py_router/bga_fanout.py"), str(src),
           "--output", str(fanned), "--component", FIXTURES[fx]["bga"],
           "--layers", *copper,
           "--layer-costs", *["-1" if c in plane_layers else "1.0" for c in copper],
           "--track-width", str(rules["track_width"]), "--clearance", str(rules["clearance"]),
           "--via-size", str(rules["via_size"]), "--via-drill", str(rules["via_drill"]),
           "--escape-method", a.method, "--escalation", "off", "--no-fix-drc-settings"]
    if planes:
        cmd += ["--plane-net-layers", *[f"{n}:{lay}" for n, lay in planes.items()]]
    cmd += a.extra or []
    t = time.time()
    cpu0 = _child_cpu()
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=a.timeout,
                              stdin=subprocess.DEVNULL)
        rc, out = proc.returncode, proc.stdout + "\n--- stderr ---\n" + proc.stderr
    except subprocess.TimeoutExpired as exc:
        rc = "timeout"
        out = "".join(x.decode(errors="replace") if isinstance(x, bytes) else (x or "")
                      for x in (exc.stdout, exc.stderr))
    (adir / "bga_fanout.log").write_text(out)
    row = dict(fixture=fx, arm=name, timeout_s=a.timeout, pre=str(pre),
               wall_s=round(time.time() - t, 1), cpu_s=round(_child_cpu() - cpu0, 1),
               load1=os.getloadavg()[0], cmd=" ".join(cmd[1:]), rc=rc, rules=rules, planes=planes,
               summary=[ln for ln in out.splitlines()
                        if re.search(r"JSON_SUMMARY|escaped|fanned|failed|dropped|"
                                     r"Total|WARNING|ERROR", ln)][-25:])
    if fanned.exists():
        # the project file must still be the board's own
        shutil.copy2(pre.with_suffix(".kicad_pro"), fanned.with_suffix(".kicad_pro"))
        row.update(grade_and_census(fanned, pre, adir, fx))
    else:
        row["no_board"] = True
        row["router"] = {"stage": f"bga_fanout rc={rc}"}
    with (work / "rows.jsonl").open("a") as fh:
        fh.write(json.dumps(row, default=str) + "\n")
    print(json.dumps(row, indent=1, default=str))
    return 0


def cmd_census(a) -> int:
    pcb = Path(a.board)
    fx = a.fixture or next(f for f in FIXTURES if f in str(pcb))
    work = Path(a.work or pcb.parent / "census")
    print(json.dumps(grade_and_census(pcb, Path(a.pre) if a.pre else pcb, work, fx),
                     indent=1, default=str))
    return 0


def cmd_report(a) -> int:
    rows = [json.loads(line) for line in (Path(a.work) / "rows.jsonl").read_text().splitlines()]
    print("| fixture | arm | budget s | wall s (cpu s, load) | unconnected | DRC errors (by type) | vias "
          "| track mm | balls w/ net | escaped outer-2 | escaped interior | open balls "
          "| vias: on ball / between balls / <=2 mm / beyond |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        if r.get("no_board"):
            print(f"| {r['fixture']} | {r['arm']} | {r['timeout_s']} | {r['wall_s']} "
                  f"({r.get('cpu_s')}, {r.get('load1', 0):.0f}) | "
                  f"no board: {r['router'].get('stage')} | | | | | | | | |")
            continue
        b = r["balls"]
        o, i, w = b["outer_two_rings"], b["interior"], b["vias_where"]
        et = ", ".join(f"{k} x{v}" for k, v in sorted(r["drc_errors_by_type"].items()))
        print(f"| {r['fixture']} | {r['arm']} | {r['timeout_s']} | {r['wall_s']} "
              f"({r.get('cpu_s')}, {r.get('load1', 0):.0f}) | "
              f"{r['unconnected']} | {r['drc_errors']}{' (' + et + ')' if et else ''} | "
              f"{r['vias']} | {r['track_mm']} | {b['balls_with_net']} | "
              f"{o['escaped']}/{o['balls']} | {i['escaped']}/{i['balls']} | "
              f"{o['open'] + i['open']} | {w.get('in_field_on_ball', 0)} / "
              f"{w.get('in_field_between_balls', 0)} / {w.get('within_2mm_of_field', 0)} / "
              f"{w.get('beyond_2mm', 0)} |")
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("fixture", choices=sorted(FIXTURES))
    b.add_argument("--work", required=True)
    b.add_argument("--build-kw", help="JSON merged over the default build kwargs")
    b.add_argument("--diag-timeout", type=float, default=180.0)
    b.add_argument("--board-only", action="store_true",
                   help="schematic=False: the board in seconds, no ERC / renders / checks")
    b.set_defaults(fn=cmd_build)
    r = sub.add_parser("route")
    r.add_argument("fixture", choices=sorted(FIXTURES))
    r.add_argument("--arm", required=True,
                   choices=["fr", "krt", "best", "krt_then_fr", "fr_fanout", "fan_fr",
                            "fan_krt", "regrade"])
    r.add_argument("--timeout", type=float, default=600.0)
    r.add_argument("--work", required=True)
    r.add_argument("--pre", help="route this board instead of the build's")
    r.add_argument("--board", help="regrade: the already-routed board")
    r.add_argument("--name", help="row/arm directory name (default: the arm)")
    r.add_argument("--fanout-opts", default=os.environ.get("BENCH_FANOUT_OPTS"),
                   help="fan_* arms: JSON fanout_options ($BENCH_FANOUT_OPTS)")
    r.set_defaults(fn=cmd_route)
    f = sub.add_parser("fanout", help="EXPLORATORY: KRT bga_fanout.py by hand")
    f.add_argument("fixture", choices=sorted(FIXTURES))
    f.add_argument("--method", default="auto",
                   choices=["auto", "channel", "underpad", "dogbone"])
    f.add_argument("--timeout", type=float, default=600.0)
    f.add_argument("--work", required=True)
    f.add_argument("--pre")
    f.add_argument("--name")
    f.add_argument("extra", nargs="*", help="extra bga_fanout.py arguments after --")
    f.set_defaults(fn=cmd_fanout)
    c = sub.add_parser("census")
    c.add_argument("board")
    c.add_argument("--fixture", choices=sorted(FIXTURES))
    c.add_argument("--pre")
    c.add_argument("--work")
    c.set_defaults(fn=cmd_census)
    rp = sub.add_parser("report")
    rp.add_argument("work")
    rp.set_defaults(fn=cmd_report)
    a = p.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
