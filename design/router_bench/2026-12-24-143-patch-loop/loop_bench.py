"""#143: does a loop of intent patches turn unclean routes clean?

Round 0 is a board ``router_bench.py`` already routed: its work directory holds the input
(``pre.*``) and the routed board (``tool:<engine>.rep0.kicad_pcb``). Every arm starts from it.

    loop_bench.py start  --work <bench work>/<board> --engine trouting --out <arm>/<board>
    loop_bench.py explain --dir <arm>/<board> [--round N]           what an agent reads
    loop_bench.py patch   --dir <arm>/<board> --from N --json '{…}'  one round
    loop_bench.py auto    --dir <arm>/<board> [--rounds 3]           apply the tool's own patches
    loop_bench.py ladder  --dir <arm>/<board> --engines a,b,c        blind: change the engine only
    loop_bench.py singles --work <bench work root> --out <arms root>  grade every engine's round 0
    loop_bench.py report  --out <arms root>                          rows.jsonl + the table

``auto`` merges every patch ``explain_route`` offers; where two set the same dial, the one
that treats more wins; it stops when nothing new is offered, so it can use fewer rounds than
it may. ``ladder`` is the control: one round per engine named, nothing read.
Each round is graded twice: by the loop (errors matched one by one) and by the bench
(``router_bench.grade``, errors counted per kind). ``$LOOP_BENCH_LOCK`` names a file that
lets one route run at a time, whichever arm asks: a router's time limit is wall time.
"""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import shutil
import sys
import tempfile
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

KICAD_MCP = Path(__file__).resolve().parents[3] / "kicad_mcp"
sys.path[:0] = [str(KICAD_MCP), str(KICAD_MCP / "scripts")]
import kicad_mcp  # noqa: E402,F401
import router_bench as rb  # noqa: E402
from silkrein.route import patch_loop, run_record  # noqa: E402
from silkrein.server.tools.route_explain import explain_route, patch_route  # noqa: E402


def board_of(folder: Path, n: int) -> Path:
    return folder / ("b.routed.kicad_pcb" if n == 0 else f"b.routed.round{n}.kicad_pcb")


def start(work: Path, engine: str, out: Path, timeout_s: float) -> None:
    from silkrein.route.autorouter.plane_layers import detect_plane_layers
    out.mkdir(parents=True)
    for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
        if (work / f"pre{ext}").is_file():
            shutil.copy2(work / f"pre{ext}", out / f"b{ext}")
    src, dst = work / f"tool:{engine}.rep0.kicad_pcb", board_of(out, 0)
    result = {"ok": src.is_file(), "budget_s": timeout_s, "plane_layers": {
        "layers": detect_plane_layers(out / "b.kicad_pcb").get("layers") or [],
        "allow_plane_layer_routing": False}}
    if src.is_file():
        shutil.copy2(src, dst)
        shutil.copy2(out / "b.kicad_pro", dst.with_suffix(".kicad_pro"))
    else:
        result |= {"stage": "timed_out", "timed_out": True, "reason": "no board in the budget"}
    run_record.write(dst, source=out / "b.kicad_pcb", engine=engine, best_arms=None, intent={},
                     result=result,
                     route_kw={"timeout_s": timeout_s, "placement_preflight": "warn"})


def explain(folder: Path, n: int) -> dict:
    out = explain_route(str(board_of(folder, n)))
    (folder / f"explain{n}.json").write_text(json.dumps(out, indent=1, default=str))
    return out


@contextlib.contextmanager
def one_at_a_time():
    name = os.environ.get("LOOP_BENCH_LOCK")
    with open(name, "a") if name else contextlib.nullcontext() as fh:
        if fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        yield


def patch(folder: Path, n: int, change: dict, rounds: int) -> dict:
    with one_at_a_time():
        return patch_route(str(board_of(folder, n)), change, max_rounds=rounds)


def offered(answer: dict) -> dict:
    """Every patch the tool offers, merged; the one that treats most is applied last."""
    out: dict = {}
    for t in sorted(answer["treatments"], key=lambda t: t["count"]):
        if t["patch"]:
            out = patch_loop.patch_intent(out, t["patch"])
    return out


def auto(folder: Path, rounds: int) -> None:
    n = 0
    for _ in range(rounds):
        change = offered(explain(folder, n))
        if not change:
            print("nothing offered")
            return
        res = patch(folder, n, change, rounds)
        print(json.dumps({k: res.get(k) for k in
                          ("round", "error", "open", "new_errors", "stopped_because")}), flush=True)
        if res.get("error") == "already_tried":
            print("nothing new offered")
        if res.get("error") or res["stopped_because"]:
            return
        n = res["best"]["round"]


def ladder(folder: Path, engines: list[str]) -> None:
    for e in engines:
        res = patch(folder, 0, {"dials": {"engine": e}}, len(engines))
        print(json.dumps({k: res.get(k) for k in
                          ("round", "error", "open", "new_errors", "stopped_because")}), flush=True)
        if res.get("stopped_because"):
            return


def _loop_grade(board: Path, source: Path, cli) -> dict:
    """The loop's own count, taken now: a stored one may be from an earlier version of it."""
    from silkrein.route.explain_board import DrcFailedError, new_problems
    if not board.is_file():
        return {"open": None, "new_errors": None}
    try:
        added, opens, _ = new_problems(source, board, cli)
    except DrcFailedError as exc:
        return {"open": None, "new_errors": None, "stage": "drc", "reason": str(exc)}
    return {"open": len(opens), "new_errors": len(added),
            "new_errors_by_type": dict(Counter(v["type"] for v in added))}


def singles(work: Path, out: Path) -> None:
    """Every engine's own first board, graded as the loop grades a round. A board an engine
    did not finish in its time has a row without numbers."""
    cli, rows = rb.KiCadCli(), []
    for pre in sorted(work.glob("work.*.[abc]/*/pre.kicad_pcb")):
        engine = pre.parent.parent.name.split(".")[1]
        rows.append({"board": pre.parent.name, "engine": engine, **_loop_grade(
            pre.with_name(f"tool:{engine}.rep0.kicad_pcb"), pre, cli)})
    (out / "singles.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))


def _bench_grade(board: Path, source: Path, cli) -> dict:
    if not board.is_file():
        return {"bench_open": None, "bench_net_new": None}
    with tempfile.TemporaryDirectory() as td:
        pre, routed = Path(td) / "pre.kicad_pcb", Path(td) / "routed.kicad_pcb"
        for ext in (".kicad_pcb", ".kicad_pro", ".kicad_dru"):
            if source.with_suffix(ext).is_file():
                shutil.copy2(source.with_suffix(ext), pre.with_suffix(ext))
        shutil.copy2(board, routed)
        shutil.copy2(pre.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
        base = rb._filled_census(cli, pre, pre, Path(td) / "pre.filled.kicad_pcb")
        g = rb.grade(routed, {"pre": pre, "baseline": base, "recipe": SimpleNamespace()}, cli)
    return {"bench_open": g["unconnected"], "bench_net_new": g["net_new_errors"]}


def report(root: Path) -> None:
    cli, rows = rb.KiCadCli(), []
    keep = ("round", "from", "engine", "patch", "vias", "track_mm", "seconds", "stage", "reason")
    for folder in sorted(p for arm in ("auto", "agent", "ladder") for p in root.glob(f"{arm}/*")):
        path, source = folder / "b.routed.kicad_mcp.rounds.json", folder / "b.kicad_pcb"
        zero = board_of(folder, 0)
        if path.is_file():
            rounds = json.loads(path.read_text())["rounds"]
        elif (folder / "explain0.json").is_file():  # asked, and nothing was offered
            rounds = [{"round": 0, "engine": run_record.read(zero)[0]["engine_ran"],
                       "board": zero.name}]
        else:                                       # this arm did not run this board
            continue
        for r in rounds:
            board = folder / r["board"]
            mine = _loop_grade(board, source, cli)
            rows.append({"arm": folder.parent.name, "board": folder.name,
                         **{k: r[k] for k in keep if r.get(k) is not None}, **mine,
                         **(_bench_grade(board, source, cli) if mine["open"] is not None else
                            {"bench_open": None, "bench_net_new": None})})
    (root / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    arms = sorted({r["arm"] for r in rows})
    print("| board | round 0 | " + " | ".join(arms) + " |\n|---|---|" + "---|" * len(arms))
    for b in sorted({r["board"] for r in rows}):
        def cell(r: dict) -> str:
            return "no board" if r["open"] is None else f"{r['open']} / {r['new_errors']}"
        line = []
        for arm in arms:
            mine = [r for r in rows if (r["arm"], r["board"]) == (arm, b)]
            best = min(mine, key=patch_loop._rank) if mine else None
            line.append("-" if not best else f"{cell(best)} (round {best['round']} of "
                        f"{mine[-1]['round']}, {best['engine']})")
        zero = next(r for r in rows if r["board"] == b and r["round"] == 0)
        print(f"| {b} | {cell(zero)} | " + " | ".join(line) + " |")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=("start", "explain", "patch", "auto", "ladder", "singles",
                                    "report"))
    ap.add_argument("--work", type=Path)
    ap.add_argument("--dir", type=Path)
    ap.add_argument("--out", type=Path)
    ap.add_argument("--engine", default="trouting")
    ap.add_argument("--engines", default="krt,freerouting,trouting_then_krt")
    ap.add_argument("--timeout-s", type=float, default=600.0)
    ap.add_argument("--round", type=int, default=0)
    ap.add_argument("--from", dest="start_from", type=int, default=0)
    ap.add_argument("--rounds", type=int, default=3)
    ap.add_argument("--json", default="{}")
    a = ap.parse_args()
    if a.cmd == "start":
        start(a.work, a.engine, a.out, a.timeout_s)
    elif a.cmd == "explain":
        print(json.dumps(explain(a.dir, a.round), indent=1, default=str))
    elif a.cmd == "patch":
        print(json.dumps(patch(a.dir, a.start_from, json.loads(a.json), a.rounds), indent=1,
                         default=str))
    elif a.cmd == "auto":
        auto(a.dir, a.rounds)
    elif a.cmd == "ladder":
        ladder(a.dir, a.engines.split(","))
    elif a.cmd == "singles":
        singles(a.work, a.out)
    else:
        report(a.out)


if __name__ == "__main__":
    main()
