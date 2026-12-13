"""SR-1777 — render a DEV emit to PNG (refuses TEST fixtures: they are sealed).

    python render_emit.py <emit_root> <label> name [name ...]
    -> kicad_mcp/renders/schematic/<date>/1777-<label>/<name>.png
"""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

from kicad_mcp.render_dir import category_render_dir

HERE = Path(__file__).resolve().parent
DPI = 150


def main() -> None:
    root, label, names = Path(sys.argv[1]), sys.argv[2], sys.argv[3:]
    split = {r["name"]: r["split"] for r in
             json.loads((HERE / "manifest.json").read_text())["fixtures"]}
    base = category_render_dir("schematic", f"1777-{label}")
    for n in names:
        if split.get(n) == "test":
            print(f"REFUSED {n}: TEST fixtures are sealed (see README)")
            continue
        sch = root / n / f"{n}.kicad_sch"
        with tempfile.TemporaryDirectory() as td:
            subprocess.run(["kicad-cli", "sch", "export", "svg", "-e", "-o", td, str(sch)],
                           check=True, capture_output=True, timeout=300)
            svg = next(Path(td).glob("*.svg"))
            out = base / f"{n}.png"
            subprocess.run(["rsvg-convert", "-d", str(DPI), "-p", str(DPI), "-b", "white",
                            "-o", str(out), str(svg)], check=True, timeout=300)
        print(out)


if __name__ == "__main__":
    main()
