#!/usr/bin/env python3
"""K1 re-measurement: FR-only vs fanout+FR, honest full loop.

For each board: route with FR-only and with the K1 fanout pre-pass, then measure
completion (KRT check_connected JSON), DRC (kicad-cli), and orphan stubs (KRT
check_orphan_stubs). Prints a side-by-side table.

Env: KICAD_ROUTING_TOOLS_DIR, FREEROUTING_JAVA (Java 25 for FR 2.2.4).
Usage: python3 bench_k1.py <board.kicad_pcb> [<board2.kicad_pcb> ...]
"""
import json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

sys.path.insert(0, str(Path("/home/user/SilkRoute-router-eval/kicad_mcp")))
from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
from kicad_mcp.autorouter.orchestrator import autoroute
from kicad_mcp.cli import KiCadCli

KRT = Path(os.environ["KICAD_ROUTING_TOOLS_DIR"])
KPY = str(KRT / ".venv/bin/python")


def krt_connected(pcb: Path) -> dict:
    """Run KRT check_connected; return {nets_total, nets_unrouted, issues}."""
    r = subprocess.run([KPY, str(KRT / "check_connected.py"), str(pcb)],
                       capture_output=True, text=True, timeout=120)
    out = r.stdout
    m_un = re.search(r"Unrouted nets \((\d+)\)", out)
    m_iss = re.search(r"FOUND (\d+) ISSUES", out)
    m_chk = re.search(r"Checking (\d+) routed nets", out)
    clean = "fully connected" in out.lower() or "all nets connected" in out.lower()
    return {
        "unrouted_nets": int(m_un.group(1)) if m_un else (0 if clean else None),
        "issues": int(m_iss.group(1)) if m_iss else (0 if clean else None),
        "routed_nets_checked": int(m_chk.group(1)) if m_chk else None,
    }


def krt_orphans(pcb: Path) -> int | None:
    r = subprocess.run([KPY, str(KRT / "check_orphan_stubs.py"), str(pcb)],
                       capture_output=True, text=True, timeout=120)
    m = re.search(r"(\d+)\s+orphan", r.stdout + r.stderr, re.IGNORECASE)
    return int(m.group(1)) if m else None


def cli_drc(pcb: Path) -> dict:
    with tempfile.TemporaryDirectory() as td:
        rep = Path(td) / "drc.json"
        subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json",
                        "--exit-code-violations", "-o", str(rep), str(pcb)],
                       capture_output=True, text=True)
        if not rep.exists():
            return {"violations": None, "unconnected": None}
        d = json.loads(rep.read_text())
        return {"violations": len(d.get("violations", [])),
                "unconnected": len(d.get("unconnected_items", []))}


def measure(pcb: Path, tag: str) -> dict:
    return {"tag": tag, **krt_connected(pcb), "orphans": krt_orphans(pcb),
            "drc": cli_drc(pcb)}


def run(board: Path, outdir: Path) -> dict:
    backend = FreeroutingJarBackend()
    cli = KiCadCli()
    results = {}
    for tag, fanout in (("FR-only", False), ("fanout+FR", True)):
        out_pcb = outdir / f"{board.stem}.{tag.replace('+','_').replace('-','_')}.kicad_pcb"
        res = autoroute(board, backend, out_pcb=out_pcb, verify=False,
                        fanout_prepass=fanout)
        if not res.get("ok"):
            results[tag] = {"error": res.get("reason") or res.get("stage"), "raw": res}
            continue
        routed = Path(res["pcb_out"])
        # Carry the board's real design rules next to the routed output, then
        # refill copper pours — on a 4-layer board most connectivity is realized
        # through planes, so an unfilled board reads as massively unconnected.
        dru = board.with_suffix(".kicad_dru")
        if dru.exists():
            shutil.copy(dru, routed.with_suffix(".kicad_dru"))
        cli.refill_zones(routed)
        m = measure(routed, tag)
        m["fanout"] = res.get("fanout")
        m["pcb_out"] = res["pcb_out"]
        results[tag] = m
    return results


def fmt(m: dict) -> str:
    if "error" in m:
        return f"  {m.get('tag','?'):>12}: ERROR {m['error']}"
    drc = m["drc"]
    fo = m.get("fanout")
    fos = ""
    if fo:
        fos = f"  [fanout: {fo.get('n_dogbones')} dogbones on {fo.get('components')}]"
    return (f"  {m['tag']:>12}: unrouted_nets={m['unrouted_nets']}  issues={m['issues']}"
            f"  DRC_viol={drc['violations']}  DRC_unconn={drc['unconnected']}"
            f"  orphans={m['orphans']}{fos}")


if __name__ == "__main__":
    outdir = Path("/home/user/SilkRoute-router-eval/renders/router_comparison-2026-06-20/k1_boards")
    outdir.mkdir(parents=True, exist_ok=True)
    summary = {}
    for arg in sys.argv[1:]:
        board = Path(arg).resolve()
        print(f"\n=== {board.name} ===")
        res = run(board, outdir)
        summary[board.name] = res
        for tag in ("FR-only", "fanout+FR"):
            print(fmt(res[tag]))
    (outdir / "bench_summary.json").write_text(json.dumps(summary, indent=2, default=str))
    print(f"\nwrote {outdir/'bench_summary.json'}")
