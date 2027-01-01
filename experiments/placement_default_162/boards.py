"""Writes ``boards.json``: the boards of the comparison, chosen by rule before any was built.

    PYTHONPATH=<checkout>/kicad_mcp python boards.py

``sampled`` are circuits of the repository's schematic corpus that name no board size: 12 parts or more, the
first 16 in order of the sha256 of the folder's name. Their size is the outline the default placer draws for
them, rounded up to a millimetre, so it is a size the default placer is known to fit."""

import hashlib
import json
import math
import tempfile
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts the checkout's packages on the path)

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
AB, T = "experiments/authoring_ab_1792", "kicad_mcp/tests"
FRESH = {
    "rp2040_min": f"{AB}/runs/rp2040_min/C/rp2040_min.spec.json",
    "afe4ch_77x40": f"{AB}/runs_r3/afe4ch/E/afe4ch.spec.json",
    "afe4ch_60x42": f"{AB}/runs_r4/afe4ch/E_fable/afe4ch.spec.json",
    "daq_node_100x80": f"{AB}/runs_r3/daq_node/E/daq_node.spec.json",
    "daq_node_80x55": f"{AB}/runs_r5/daq_node/E_fable/daq_node.spec.json",
    "daq_analog": f"{AB}/runs_r5/daq_node/E_sonnet/sub_analog.spec.json",
    "daq_mcu": f"{AB}/runs_r5/daq_node/E_sonnet/sub_mcu.spec.json",
    "daq_power": f"{AB}/runs_r5/daq_node/E_sonnet/sub_power.spec.json",
    "rs485_node": f"{AB}/runs_r5_example/rs485_node/BASE_same_kwargs/rs485_node.spec.json",
    "blinker": "experiments/rule_layout_speed_cost_366/blinker.spec.json",
    "g0_node": f"{T}/data/build_budget_498/g0_node.json",
    "sensor_node": f"{T}/data/hier_153/sensor_node.spec.json",
    "timer_amp": f"{T}/data/sheet_layout_1006/timer_amp.json",
    "flash_gpio": f"{T}/datasets/cross_sheet/rp2040_flash_gpio.spec.json",
    "ecc83": f"{T}/fixtures/demo_regen/ecc83/spec.json",
    "pic_programmer": f"{T}/fixtures/demo_regen/pic_programmer/spec.json",
}
CORPUS = f"{T}/datasets/hand_authored_references"


def sized(path):
    """The spec's size by the default placer, or why there is none."""
    from silkrein.layout.authoring.pcb.placement_board import read_placed_board
    from silkrein.layout.authoring.pcb_writer import build_pcb

    spec = json.loads((ROOT / path).read_text())
    if len(spec["parts"]) < 12 or any(p.get("layer") == "B.Cu" for p in spec["parts"]):
        return None
    with tempfile.TemporaryDirectory() as tmp:
        pcb = Path(tmp) / "b.kicad_pcb"
        try:
            build_pcb(spec, pcb, place_board=True)
            x0, y0, x1, y1 = read_placed_board(pcb).outline
        except Exception as e:  # a footprint that is not to be had, for the most part
            return f"{type(e).__name__}: {e}"[:160]
    return [math.ceil(x1 - x0), math.ceil(y1 - y0)]


def main():
    rows = {n: {"spec": p, "set": "fresh"} for n, p in FRESH.items()}
    for f in sorted((ROOT / "experiments/placement_tune_1192/specs").glob("*.json")):
        rows[f.stem] = {"spec": str(f.relative_to(ROOT)), "set": "tuned"}
    order = sorted(
        (p.parent.name for p in (ROOT / CORPUS).glob("*/spec.json")),
        key=lambda n: hashlib.sha256(n.encode()).hexdigest(),
    )
    with ProcessPoolExecutor(8) as pool:
        sizes = list(pool.map(sized, [f"{CORPUS}/{n}/spec.json" for n in order]))
    for name, size in zip(order, sizes, strict=True):
        if isinstance(size, str):
            print("left out:", name, size)
    good = [(n, s) for n, s in zip(order, sizes, strict=True) if isinstance(s, list)]
    for name, size in good[:16]:
        rows[f"c_{name}"] = {"spec": f"{CORPUS}/{name}/spec.json", "set": "fresh", "size_mm": size}
    (HERE / "boards.json").write_text(json.dumps(rows, indent=1) + "\n")
    print(len(good), "corpus specs to choose from;", len(rows), "boards")


if __name__ == "__main__":
    main()
