"""Print every table of ../2026-12-26-919-krt-025-and-agent-routers.md from the rows beside this file."""
import json
import statistics
from pathlib import Path

HERE = Path(__file__).resolve().parent
VERSIONS = ("0.22.1", "0.24.19", "0.25.0")
DESIGNS = ("rs485_node", "rp2040_min", "bga100_stm32f103")
ENGINES = ("tool:trouting", "tool:krt", "tool:krt_guarded", "fr", "tool:gridless", "tool:freerouting",
           "tool:trouting_then_krt", "tool:trouting_then_fr", "tool:krt_then_fr", "tool:krt_then_trouting",
           "tool:fr_then_trouting", "tool:gridless_then_fr", "tool:gridless_then_trouting")
ROUTERS = ("bga216", "bga100_a", "bga100_b", "rs485", "rp2040")


def load(name: str) -> list[dict]:
    return [json.loads(line) for line in (HERE / name).read_text().splitlines()]


def row(*cells: object) -> None:
    print("| " + " | ".join(str(c) for c in cells) + " |")


def head(*cells: str) -> None:
    print()
    row(*cells)
    row(*["---"] * len(cells))


def result(r: dict | None) -> str:
    if r is None:
        return "not run"
    if r.get("unconnected") is None:
        return "no board"
    return f"{r['unconnected']} / {r['net_new_errors']}, {r['vias']} v, {r['track_mm']:.0f} mm"


krt = [r for r in load("krt_versions.jsonl") if r["run"] == "main"]
by = {(r["krt"], r["board"], r["engine"]): r for r in krt}

head("KRT alone", "boards", "clean", "all joined", "open", "new errors", "route time, s")
for prefix, label in (("d3", "two layers"), ("ml", "four layers")):
    for v in VERSIONS:
        q = [r for r in krt if r["krt"] == v and r["board"].startswith(prefix) and r["engine"] == "tool:krt"]
        row(f"{label}, {v}", len(q), sum(not r["unconnected"] and not r["net_new_errors"] for r in q),
            sum(not r["unconnected"] for r in q), sum(r["unconnected"] for r in q),
            sum(r["net_new_errors"] for r in q), round(sum(r["route_secs"] for r in q)))

head("KRT alone, open / new errors, vias, track", *VERSIONS)
for b in ("ufbga81_stm32u073_hdi", "bga100_stm32f103", "bga216_stm32f429_sdram", "rs485_node", "rp2040_min"):
    row(f"`{b}`", *(result(by.get((v, b, "tool:krt"))) for v in VERSIONS))

others = {(r["board"], r["engine"]): r for r in load("three_designs.jsonl")}
head("setup", *DESIGNS)
for e in ENGINES:
    row(f"`{e}`", *(result(by.get(("0.25.0", b, e)) or others.get((b, e))) for b in DESIGNS))

runs: dict[tuple[str, str], list[dict]] = {}
for r in load("agent_routers.jsonl"):
    runs.setdefault((r["router"], r["board"]), []).append(r)
boards = ("rs485", "rp2040", "bga100", "bga216")
head("router", *boards)
for name in ROUTERS:
    cells = []
    for b in boards:
        q = runs[name, b]
        grades = [r["grade"] for r in q if r.get("grade")]
        clean = [g for g in grades if g["clean"]]
        if not grades:
            cells.append("crashes")
        elif clean:
            vias = sorted(g["vias"] for g in clean)
            mm = statistics.median(g["track_mm"] for g in clean)
            span = f"{vias[0]}" if vias[0] == vias[-1] else f"{vias[0]}-{vias[-1]}"
            cells.append(f"clean {len(clean)} of {len(q)}, {span} v, {mm:.0f} mm")
        else:
            cells.append(f"{min(g['open_connections'] for g in grades)} open")
    row(f"`{name}`", *cells)
direct = [r["direct_drc"] for q in runs.values() for r in q if "direct_drc" in r]
print(f"\n{len(direct)} clean boards checked by kicad-cli alone:",
      f"{sum(d['unconnected'] for d in direct)} open, {sum(d['errors'] for d in direct)} errors")
