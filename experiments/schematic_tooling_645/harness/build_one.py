"""One-shot build with whatever silkrein PYTHONPATH points at: build_one.py SPEC.json OUT_DIR NAME ROW.json

The tool's own defaults, on one sheet (auto_split off, so every arm draws one page), with no board placement or pours:
only the drawing is under test. A refusal is a result, not a crash.
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("SILKREIN_FR_PASS_CAPS", "off")


def main():
    spec, out, name, row_path = Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4])
    out.mkdir(parents=True, exist_ok=True)
    from silkrein.server.tools import authoring
    row, t, load = {"load1": round(os.getloadavg()[0], 1)}, time.time(), None
    try:
        r = authoring.build_project(json.loads(spec.read_text()), str(out), project_name=name, place_board=False,
                                    generate_pours=False, auto_split=False)
        row |= {"ok": bool(r.get("ok", True)), "error": r.get("error"), "sheet_layout": r.get("sheet_layout"),
                "lever_selection": r.get("lever_selection"), "warnings": len(r.get("warnings") or [])}
    except Exception as e:  # noqa: BLE001 - a refusal is this arm's answer
        row |= {"ok": False, "error": f"{type(e).__name__}: {str(e)[:800]}"}
    load = os.times()
    row |= {"wall_s": round(time.time() - t, 1), "cpu_s": round(load.user + load.system + load.children_user + load.children_system, 1)}
    row_path.write_text(json.dumps(row, indent=1, default=str) + "\n")


if __name__ == "__main__":
    main()
