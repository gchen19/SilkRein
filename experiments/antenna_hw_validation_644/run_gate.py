#!/usr/bin/env python3
"""Run ``openems_antenna_gate``, unchanged, on the boards of #644.

    flock /tmp/silkroute-openems.lock python run_gate.py --work DIR BOARD [VARIANT]
    python run_gate.py --work DIR --plan BOARD [VARIANT]      # the varied file only

``VARIANT`` defaults to ``nominal``: the file in ``boards/``, byte for byte. Any
other variant is the same file with one property changed, for the sensitivity
table. Every run is the gate at its defaults, called as the demo calls it: 2.44 GHz,
2.400-2.4835 GHz, a -10 dB bar, no mesh or convergence argument.

Writes ``predictions/raw/<board>__<variant>.json``: the verdict, the sweep it was
graded on, and which source tree and commit produced it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import time
from pathlib import Path

from silkrein.em.openems import antenna_gate as gate

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
GATE_CALL = {"antenna_ref": "AE1", "f0_hz": 2.44e9, "band_hz": [2.4e9, 2.4835e9],
             "s11_max_db": -10.0}

CORE = '(layer "dielectric 1" (type "core") (thickness 0.8) (epsilon_r 4.4)'
MASK_UM = ("(thickness 0.01524)", "0.03048 mm over laminate")


def core(h_mm: float, eps_r: float):
    def edit(text: str) -> str:
        assert text.count(CORE) == 1
        return text.replace(CORE, f'(layer "dielectric 1" (type "core") (thickness {h_mm:g}) '
                                  f'(epsilon_r {eps_r:g})')
    return edit


def mask(scale: float):
    def edit(text: str) -> str:
        assert text.count(MASK_UM[0]) == text.count(MASK_UM[1]) == 2
        if not scale:
            return re.sub(r'\t\t\t\(layer "[FB]\.Mask" \(type[^\n]*\n', "", text)
        return (text.replace(MASK_UM[0], f"(thickness {0.01524 * scale:g})")
                    .replace(MASK_UM[1], f"{0.03048 * scale:g} mm over laminate"))
    return edit


XY = r'\(xy ([-\d.]+) ([-\d.]+)\)'
POLY = re.compile(r'\(pts ' + ' '.join([XY] * 4) + r'\)')


def etch(d: float):
    """Move every outer copper edge of antenna, feed line and ground inward by ``d``
    mm (negative: outward). Edges shared by two pieces of the same strip stay."""
    def box(m: re.Match) -> tuple:
        v = [float(g) for g in m.groups()]
        return min(v[::2]), min(v[1::2]), max(v[::2]), max(v[1::2])

    def pts(x1, y1, x2, y2) -> str:
        x1, y1, x2, y2 = (round(v, 6) for v in (x1, y1, x2, y2))
        return f"(pts (xy {x1:g} {y1:g}) (xy {x2:g} {y1:g}) (xy {x2:g} {y2:g}) (xy {x1:g} {y2:g}))"

    def strip(m: re.Match) -> str:
        x1, y1, x2, y2 = box(m)
        arm = y1 >= 30 and x2 - x1 > y2 - y1
        return pts(x1 + d, y1 + (d if arm else 0), x2 - d, y2 - (d if y2 > 35 else 0))

    def edit(text: str) -> str:
        out = []
        for line in text.splitlines():
            new = line
            if ("(fp_poly" in line or "(gr_poly" in line) and '"F.Cu"' in line:
                x1, y1, x2, y2 = box(POLY.search(line))
                if not (12 < y1 and y2 < 14.7):       # the U.FL's ground copper
                    new = POLY.sub(strip, line)
            elif '(pad "' in line and "(size 0.6 0.6)" in line:
                new = line.replace("(size 0.6 0.6)", f"(size {0.6 - 2 * d:g} 0.6)")
            elif "39.5" in line and POLY.search(line):
                x1, y1, x2, y2 = box(POLY.search(line))
                new = POLY.sub(pts(x1 + d, y1 + d, x2 - d, y2 - d), line)
            out.append(new)
        return "\n".join(out) + "\n"
    return edit


VARIANTS = {
    "nominal": lambda t: t,
    "er_4.2": core(0.8, 4.2), "er_4.6": core(0.8, 4.6),
    # JLCPCB: 0.8 mm finished, +-0.1 mm; less two 0.035 mm copper layers.
    "h_0.63": core(0.63, 4.4), "h_0.83": core(0.83, 4.4),
    "mask_none": mask(0), "mask_x2": mask(2),
    "etch_in_0.05": etch(0.05), "etch_out_0.05": etch(-0.05),
    # What JLCPCB publishes for the "0.8 mm" two-layer build: er 4.5, and
    # 0.8 mm finished less two 0.035 mm copper layers.
    "as_ordered": core(0.73, 4.5),
}


def source_hash(repo: Path) -> str:
    """One hash over every product module, so a run on an exported tree (no git)
    can be tied to a commit afterwards."""
    h = hashlib.sha256()
    for p in sorted(repo.glob("packages/*/src/**/*.py")):
        h.update(f"{p.relative_to(repo)}\0".encode() + p.read_bytes())
    return h.hexdigest()


def engine_hash() -> str:
    """The solver library this process loaded."""
    maps = Path("/proc/self/maps").read_text()
    lib = next(ln.split()[-1] for ln in maps.splitlines() if "libopenEMS.so" in ln)
    return hashlib.sha256(Path(lib).read_bytes()).hexdigest()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("board")
    ap.add_argument("variant", nargs="?", default="nominal", choices=VARIANTS)
    ap.add_argument("--work", type=Path, required=True)
    ap.add_argument("--plan", action="store_true")
    a = ap.parse_args()

    src = HERE / "boards" / f"{a.board}.kicad_pcb"
    work = a.work / f"{a.board}__{a.variant}"
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    pcb = work / src.name
    pcb.write_text(VARIANTS[a.variant](src.read_text()))
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(src.with_suffix(ext), pcb.with_suffix(ext))
    if a.variant == "nominal":
        assert pcb.read_bytes() == src.read_bytes()
    if a.plan:
        print(pcb)
        return

    module = Path(gate.__file__).resolve()
    if not module.is_relative_to(REPO):
        msg = f"the gate resolves to {module}, outside this checkout"
        raise SystemExit(msg)
    t0 = time.time()
    v = gate.antenna_gate(pcb, sim_dir=str(work / "sim"), **GATE_CALL)
    record = {
        "board": src.name, "variant": a.variant,
        "board_sha256": hashlib.sha256(src.read_bytes()).hexdigest(),
        "solved_file_sha256": hashlib.sha256(pcb.read_bytes()).hexdigest(),
        "gate_module": str(module.relative_to(REPO)),
        "gate_module_sha256": hashlib.sha256(module.read_bytes()).hexdigest(),
        "product_source_sha256": source_hash(REPO),
        "openems_library_sha256": engine_hash(),
        "gate_call": GATE_CALL, "wall_s": round(time.time() - t0, 1),
    }
    for key in ("pcb", "sim_path", "zin_path", "verdict_path"):
        v.pop(key, None)
    zin = json.loads(gate.zin_path_for(pcb).read_text()) if v.get("ok") else None
    out = HERE / "predictions" / "raw" / f"{a.board}__{a.variant}.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps({**record, "verdict": v, "zin": zin}, default=str)
    out.write_text(text.replace(str(a.work), "<work>").replace(str(REPO), "<repo>") + "\n")
    print(a.board, a.variant, "passed", v.get("passed"), v.get("reasons"),
          json.dumps(v.get("resonance")), json.dumps(v.get("s11")), record["wall_s"], flush=True)


if __name__ == "__main__":
    main()
