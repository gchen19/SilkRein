"""Print every table of ../2026-12-27-980-krt-0251.md from the rows beside this file."""
import json
from pathlib import Path

ROWS = [json.loads(s) for s in (Path(__file__).parent / "rows.jsonl").read_text().splitlines()]
OLD, NEW = "0.25.0 patched", "0.25.1 patched"


def cell(r: dict | None) -> str:
    if r is None:
        return "not run"
    if not r["vias"]:
        return "no board"
    return (f"{r['unconnected']} / {r['net_new_errors']}, {r['vias']} v, "
            f"{r['track_mm']:.0f} mm, {r['route_secs']:.0f} s")


def table(*lines: tuple) -> None:
    print()
    for i, line in enumerate(lines):
        print("| " + " | ".join(map(str, line)) + " |")
        if not i:
            print("|" + " --- |" * len(line))


bench = {(r["krt"], r["board"], bool(r.get("guard"))): r for r in ROWS if r["set"] == "bench"}
names = sorted({b for k, b, _ in bench if k == NEW})
table(("board", OLD, NEW, f"{NEW}, hole guard"),
      *((b, cell(bench.get((OLD, b, False))), cell(bench.get((NEW, b, False))),
         cell(bench.get((NEW, b, True)))) for b in names))

boards = {(r["krt"], r["board"], r["engine"]): r for r in ROWS if r["set"] == "boards"}
lines = []
for title, prefix in (("two layers", "d3:"), ("four layers", "ml:")):
    of = sorted(b for k, b, _ in boards if k == NEW and b.startswith(prefix))
    for krt in ("0.25.0", "0.25.1", NEW):
        rs = [boards[krt, b, "tool:krt"] for b in of]
        lines.append((
            f"{title}, {krt}", len(rs),
            sum(not r["unconnected"] and not r["net_new_errors"] for r in rs),
            sum(not r["unconnected"] for r in rs), sum(r["unconnected"] for r in rs),
            sum(r["net_new_errors"] for r in rs), sum(r["vias"] for r in rs),
            round(sum(r["route_secs"] for r in rs))))
table(("KRT alone", "boards", "clean", "all joined", "open", "new errors", "vias", "time, s"),
      *lines)

four = sorted({b for _, b, _ in boards if b.startswith("ml:")})
table(("four layers", "0.25.0", NEW, "new errors on 0.25.1"),
      *((b[3:], cell(boards.get(("0.25.0", b, "tool:krt"))),
         cell(r := boards.get((NEW, b, "tool:krt"))),
         ", ".join(f"{k} {n:+d}" for k, n in (r or {}).get("new_kinds", {}).items()))
        for b in four))

own = sorted({(b, e) for _, b, e in boards if ":" not in b}, key=lambda x: (x[1], x[0]))
table(("own boards", "0.25.0", "0.25.1", NEW),
      *((b + (", hole guard" if e.endswith("guarded") else ""),
         *(cell(boards.get((k, b, e))) for k in ("0.25.0", "0.25.1", NEW))) for b, e in own))

table(("with more time, as released", "limit, s", "open / new errors"),
      *((f"{r['board'].removeprefix('ml:')}, {r['krt']}", r["limit_s"], cell(r))
        for r in ROWS if r["set"] == "long"))
