#!/usr/bin/env python3
"""N1+N2 validation: FR-only vs cooperative (FR-first) vs net-class (KRT-first).

Honest loop per variant: route -> refill zones -> KRT check_connected + kicad-cli
DRC. The net-class router (cooperative_route_netclass) is the N1+N2 build: KRT
owns the fine-pitch escaped nets, FR routes the bulk, N2 gate drops the fanout
when it doesn't help.

Env: KICAD_ROUTING_TOOLS_DIR, FREEROUTING_JAVA (Java 25).
Usage: bench_netclass.py <board.kicad_pcb> [...]
"""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, "/home/user/SilkRoute-router-eval/kicad_mcp")
from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
from kicad_mcp.autorouter.orchestrator import autoroute
from kicad_mcp.autorouter.cooperative import (cooperative_route,
                                              cooperative_route_netclass)
from kicad_mcp.cli import KiCadCli

KRT = Path(os.environ["KICAD_ROUTING_TOOLS_DIR"])
KPY = str(KRT / ".venv/bin/python")


def connected(pcb: Path) -> dict:
    r = subprocess.run([KPY, str(KRT / "check_connected.py"), str(pcb)],
                       capture_output=True, text=True, timeout=180)
    m_un = re.search(r"Unrouted nets \((\d+)\)", r.stdout)
    m_ch = re.search(r"Checking (\d+) routed nets", r.stdout)
    clean = "fully connected" in r.stdout.lower()
    return {"routed_nets": int(m_ch.group(1)) if m_ch else None,
            "unrouted_nets": int(m_un.group(1)) if m_un else (0 if clean else None)}


def drc(pcb: Path) -> dict:
    with tempfile.TemporaryDirectory() as td:
        rep = Path(td) / "d.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json",
                        "--exit-code-violations", "-o", str(rep), str(pcb)],
                       capture_output=True, text=True)
        if not rep.exists():
            return {"violations": None, "unconnected": None}
        d = json.loads(rep.read_text())
        return {"violations": len(d.get("violations", [])),
                "unconnected": len(d.get("unconnected_items", []))}


def measure(board: Path, src: Path, cli: KiCadCli) -> dict:
    dru = src.with_suffix(".kicad_dru")
    if dru.exists():
        shutil.copy(dru, board.with_suffix(".kicad_dru"))
    cli.refill_zones(board)
    return {**connected(board), "drc": drc(board)}


def run(board: Path, outdir: Path) -> dict:
    cli = KiCadCli()
    fr = FreeroutingJarBackend()
    out = {}

    # 1) FR-only
    o = outdir / f"{board.stem}.fr_only.kicad_pcb"
    r = autoroute(board, fr, out_pcb=o, verify=False)
    out["FR-only"] = ({"error": r.get("reason") or r.get("stage")} if not r.get("ok")
                      else measure(Path(r["pcb_out"]), board, cli))

    # 2) cooperative (FR-first, KRT finish)
    o = outdir / f"{board.stem}.coop.kicad_pcb"
    r = cooperative_route(board, out_pcb=o)
    if not r.get("ok"):
        out["cooperative"] = {"error": r.get("stage")}
    else:
        m = measure(Path(r["pcb_out"]), board, cli)
        m["stage"] = r.get("stage"); m["closed"] = r.get("closed")
        out["cooperative"] = m

    # 3) net-class (KRT-first: N1+N2)
    o = outdir / f"{board.stem}.netclass.kicad_pcb"
    r = cooperative_route_netclass(board, out_pcb=o)
    if not r.get("ok"):
        out["netclass"] = {"error": r.get("stage"), "gate": r.get("gate")}
    else:
        m = measure(Path(r["pcb_out"]), board, cli)
        m.update(stage=r.get("stage"), gate=r.get("gate"),
                 fine_pitch_nets=len(r.get("fine_pitch_nets", [])),
                 closed=r.get("closed"))
        out["netclass"] = m
    return out


def fmt(tag, m):
    if "error" in m:
        return f"  {tag:>12}: ERROR {m['error']}  gate={m.get('gate')}"
    d = m.get("drc", {})
    extra = ""
    if "gate" in m:
        g = m["gate"]
        extra = (f"  [fp_nets={m.get('fine_pitch_nets')} used_fanout={g.get('used_fanout')}"
                 f" fp_unrouted: nofan={g.get('no_fanout_fp_unrouted')} fan={g.get('with_fanout_fp_unrouted')}]")
    return (f"  {tag:>12}: routed={m.get('routed_nets')} unrouted={m.get('unrouted_nets')}"
            f" DRC_viol={d.get('violations')} DRC_unconn={d.get('unconnected')}"
            f" stage={m.get('stage','-')}{extra}")


if __name__ == "__main__":
    outdir = Path("/home/user/SilkRoute-router-eval/renders/router_comparison-2026-06-20/n3_boards")
    outdir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for arg in sys.argv[1:]:
        b = Path(arg).resolve()
        print(f"\n=== {b.name} ===")
        r = run(b, outdir)
        summary[b.name] = r
        for tag in ("FR-only", "cooperative", "netclass"):
            print(fmt(tag, r.get(tag, {})))
        (outdir / "netclass_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(f"\nwrote {outdir/'netclass_summary.json'}")
