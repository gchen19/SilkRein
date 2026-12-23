# ruff: noqa: B023  (every lambda runs at once, inside its own loop turn)
"""#645 — how long one edit-to-render turn takes on the current tools.

usage: latency.py <out_dir> <results.json> NAME=SPEC [...]

Per spec, in one process: a cold build in a fresh directory, a rebuild of the same spec with the
sheet cache on, a rebuild after one symbol's ``sch_at_mm`` changed, one ``move_symbol`` on the
emitted sheet, and the read-only steps of a turn (render, score, ERC, netlist). Load averages are
stored beside every number: this is a shared machine. No model is called.
"""
import copy
import json
import os
import subprocess
import sys
import time
from pathlib import Path

os.environ.setdefault("SILKREIN_FR_PASS_CAPS", "off")
from silkrein.schematic.authoring.lockfile import extract_part_positions
from silkrein.server.tools import authoring


def timed(rows, name, fn):
    load = os.getloadavg()[0]
    cpu0, t0 = os.times(), time.perf_counter()
    out, err = None, ""
    try:
        out = fn()
    except Exception as exc:  # noqa: BLE001 - a refusal is a result here
        err = f"{type(exc).__name__}: {str(exc)[:400]}"
    cpu1 = os.times()
    cpu = sum(cpu1[:4]) - sum(cpu0[:4])
    row = {"step": name, "wall_s": round(time.perf_counter() - t0, 2), "cpu_s": round(cpu, 2),
           "load1": round(load, 1), "ok": not err and (not isinstance(out, dict) or out.get("ok", True)),
           "error": err or (out.get("error", "") if isinstance(out, dict) else "")}
    if isinstance(out, dict) and "schematic_reuse" in out:
        row["reuse"] = (out["schematic_reuse"] or {}).get("how")
    if isinstance(out, dict) and "schematic_pins" in out:
        row["pins"] = {k: out["schematic_pins"].get(k) for k in ("asked", "kept")}
    rows.append(row)
    print("  ", row, flush=True)
    return out


def two_pin_part(spec):
    """A two-pin passive to move: the last resistor of the spec."""
    return [p["ref"] for p in spec["parts"] if str(p["ref"]).startswith("R")][-1]


def main():
    out_root, results = Path(sys.argv[1]), Path(sys.argv[2])
    table = json.loads(results.read_text()) if results.exists() else {}
    for arg in sys.argv[3:]:
        name, path = arg.split("=", 1)
        spec = json.loads(Path(path).read_text())
        out, rows = out_root / name, []
        print(name, len({p["ref"] for p in spec["parts"]}), "parts", flush=True)

        def build(s, reuse, out=out, name=name):
            return authoring.build_project(copy.deepcopy(s), str(out), project_name=name,
                                           place_board=False, generate_pours=False,
                                           reuse_schematic=reuse)

        built = timed(rows, "cold build", lambda: build(spec, True))
        sch = out / f"{name}.kicad_sch"
        if built is not None and sch.exists():
            timed(rows, "rebuild, same spec (cache)", lambda: build(spec, True))
            ref = two_pin_part(spec)
            (x, y), _rot = extract_part_positions(sch)[ref]
            timed(rows, "render_schematic",
                  lambda: authoring.render_schematic(str(sch), str(out / "r.png")))
            timed(rows, "score_schematic (eyeball)",
                  lambda: authoring.score_schematic(str(sch), lens="eyeball"))
            timed(rows, "kicad-cli erc", lambda: subprocess.run(
                ["kicad-cli", "sch", "erc", "--format", "json", "-o", str(out / "erc.json"),
                 str(sch)], capture_output=True, check=True) and None)
            timed(rows, "kicad-cli netlist", lambda: subprocess.run(
                ["kicad-cli", "sch", "export", "netlist", "-o", str(out / "n.net"), str(sch)],
                capture_output=True, check=True) and None)
            timed(rows, "move_symbol (one part, 5.08 mm)",
                  lambda: authoring.move_symbol(str(sch), ref, dx_mm=5.08, dy_mm=0.0,
                                                out_path=str(out / "moved.kicad_sch")))
            moved = copy.deepcopy(spec)
            for p in moved["parts"]:
                if p["ref"] == ref:
                    p["sch_at_mm"] = [round((x + 5.08) / 1.27) * 1.27, round(y / 1.27) * 1.27]
            timed(rows, "rebuild, one sch_at_mm changed", lambda: build(moved, True))
        table[name] = {"parts": len({p["ref"] for p in spec["parts"]}), "steps": rows}
        results.write_text(json.dumps(table, indent=1) + "\n")


if __name__ == "__main__":
    main()
