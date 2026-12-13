#!/usr/bin/env python3
"""SR-3014 - bga216 with In3 / In4 forbidden for signal, for the routers and the fanout.

``declare`` copies a build with In3 / In4 typed ``power`` in its layer table; both
routers already keep track copper off such a layer (SR-1824). The fanout stage does
not look at the layer type (SR-3033), so ``fanout`` and ``bench`` first add the two
layers to the report the stage reads. Product code is unchanged.

    cd kicad_mcp && export PYTHONPATH=$PWD; R=../experiments/bga_layers_3014/restrict.py
    python $R declare <build.kicad_pcb> <pre.kicad_pcb>
    python $R fanout <pre.kicad_pcb> <fanned.kicad_pcb>
    python $R bench route bga216_stm32f429_sdram --arm fan_fr --name fan_fr_2l --pre <pre> --work <work>
"""
from __future__ import annotations

import json
import re
import shutil
import sys
from collections import Counter
from pathlib import Path

LAYERS = ("In3.Cu", "In4.Cu")


def declare(src: Path, dst: Path) -> None:
    text = src.read_text()
    for ly in LAYERS:
        text, n = re.subn(rf'(\(\d+ "{re.escape(ly)}" )signal\)', r"\1power)", text)
        assert n == 1, ly
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_text(text)
    for ext in (".kicad_pro", ".kicad_dru"):
        if src.with_suffix(ext).exists():
            shutil.copy2(src.with_suffix(ext), dst.with_suffix(ext))


def patch_fanout() -> None:
    """The stage imports ``report_bga_escape`` from its module at call time."""
    from kicad_mcp.authoring.pcb import bga_escape
    real = bga_escape.report_bga_escape

    def report(*a, **k):
        r = real(*a, **k)
        p = r["board"]["plane_layers"]
        r["board"]["plane_layers"] = [*p, *(ly for ly in LAYERS if ly not in p)]
        return r

    bga_escape.report_bga_escape = report


def main(argv: list[str]) -> int:
    if argv[0] == "declare":
        declare(Path(argv[1]), Path(argv[2]))
        return 0
    patch_fanout()
    if argv[0] == "bench":
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bga_baseline_2549"))
        import bench
        return bench.main(argv[1:])
    from kicad_mcp.tools.routing import fanout
    r = fanout(argv[1], argv[2], allow_via_in_pad=True, timeout_s=600)
    p = r["parts"][0]
    text = Path(argv[2]).read_text()
    print(json.dumps({
        "escaped": p["escaped"], "of": p["balls_to_escape"], "by_method": p["by_method"],
        "dropped": [[x["pad"], x["net"]] for x in p["rows"] if not x["escaped"]],
        "segments": Counter(re.findall(
            r'\t\(segment\n(?:\t\t[^\n]*\n)*?\t\t\(layer "([^"]+)"\)', text)),
        "drc_errors": r.get("drc_errors_by_type"), "unconnected": r.get("unconnected_after")}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
