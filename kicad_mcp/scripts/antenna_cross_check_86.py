#!/usr/bin/env python3
"""#86 — remake the solves behind ``antenna_cross_check``'s tolerance.

One solve per call, so a caller can hold the machine's solver for one at a time:

* ``emerge <board>``: EMerge on a committed board, or on one written again from a recorded
  tune (``emit_ifa_board``);
* ``openems <rig>``: the quick openEMS tier on the BLE board, on a sound rig (``control``)
  or on one broken on purpose. A rig is broken in the SOLVE: the board EMerge gets is
  always the sound one.

``collect`` writes ``tests/fixtures/openems_86/sweeps.json`` from the records in ``--out``.

    python kicad_mcp/scripts/antenna_cross_check_86.py openems feed_stub --out <dir>
"""
from __future__ import annotations

import argparse
import json
import tempfile
import time
from pathlib import Path

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path)

FIX = Path(__file__).resolve().parents[1] / "tests/fixtures"
LTE_LOW, LORA = (829e6, [698e6, 960e6], -6.0), (915e6, [902e6, 928e6], -10.0)
LTE_MID, WIFI5 = (1.94e9, [1.71e9, 2.17e9], -6.0), (5.5e9, [5.15e9, 5.85e9], -10.0)
BLE = (2.44175e9, [2.4e9, 2.4835e9], -10.0)
BOARDS = {
    "ble": ("openems_2442/ble_ifa.kicad_pcb", *BLE),
    "wifi5": ("openems_2759/wifi5_ifa.kicad_pcb", *WIFI5),
    "lte_mid": ("openems_2762/lte_mid_ifa.kicad_pcb", *LTE_MID),
    "lora": ("openems_2624/lora_matched.kicad_pcb", *LORA),
    "wifi5_r5": ("openems_2625/wifi5_r5.ifa_result.json", *WIFI5),
    "lte_mid_r5": ("openems_2763/lte_mid_r5.ifa_result.json", *LTE_MID),
    "lte_low_r6": ("openems_2763/lte_low_r6.ifa_result.json", *LTE_LOW),
    "lte_low_r7": ("openems_2775/lte_low_r7.ifa_result.json", *LTE_LOW),
    "lora_r7": ("openems_2775/lora_r7.ifa_result.json", *LORA),
}
#: The feed strip carried on past the port to the board's edge: an open stub the board
#: does not have (the SR-583 rig break).
STUB = ("(xy 4.309164 10.0) (xy 7.258437 10.0)", "(xy 4.309164 0.0) (xy 7.258437 0.0)")


def _air(xy: float, above: float, below: float) -> dict:
    return {"air_margin_mm": xy, "z_air_above_mm": above, "z_air_below_mm": below}


RIGS: dict[str, tuple[dict, tuple | None]] = {
    "control": ({}, None),
    "feed_stub": ({}, STUB),
    "mur_defaults": ({"boundary": "MUR", **_air(5.0, 5.0, 1.0)}, None),
    "mur_air8": ({"boundary": "MUR", **_air(8.0, 8.0, 8.0)}, None),
    "mur": ({"boundary": "MUR"}, None),
    "pads_undrawn": ({"draw_pads": False}, None),
}


def _rounded(freq_hz, re, im, every: int = 1) -> dict:
    freq_hz, re, im = freq_hz[::every], re[::every], im[::every]
    return {"freq_hz": [round(float(x)) for x in freq_hz],
            "re": [round(float(x), 3) for x in re], "im": [round(float(x), 3) for x in im]}


def emerge(name: str) -> dict:
    from silkrein.em.openems import antenna_estimate as est
    from silkrein.em.openems.ifa_geometry import emit_ifa_board
    where, f0, band, bar = BOARDS[name]
    with tempfile.TemporaryDirectory() as tmp:
        pcb = FIX / where
        if pcb.suffix == ".json":
            doc = json.loads(pcb.read_text())
            pcb = Path(tmp) / f"{name}.kicad_pcb"
            emit_ifa_board(doc.get("result", doc), pcb)
        t0 = time.monotonic()
        req = est._request(pcb, "AE1", f0, band, bar, None, 900.0)
        got = est.emerge_solve(est.board_model(pcb, req["port"], f0_hz=f0), f0_hz=f0)
    if not got["ok"]:
        raise SystemExit(got["error"])
    return {**_rounded(got["freq_hz"], got["re"], got["im"]), "tets": got["size"]["tets"],
            "engine": got["engine_version"], "wall_s": round(time.monotonic() - t0, 1)}


def openems(name: str) -> dict:
    from silkrein.em.openems import antenna_estimate as est
    from silkrein.em.openems.quick_solve import solve_case
    knobs, edit = RIGS[name]
    where, f0, band, bar = BOARDS["ble"]
    text = (FIX / where).read_text()
    if edit:
        if edit[0] not in text:
            raise SystemExit("the board's feed strip is not where this script expects it")
        text = text.replace(*edit)
    port = est._request(FIX / where, "AE1", f0, band, bar, None, 900.0)["port"]
    with tempfile.TemporaryDirectory() as tmp:
        pcb = Path(tmp) / "ble.kicad_pcb"
        pcb.write_text(text)
        got = solve_case(pcb, [port], f0_hz=f0, band_hz=band, farfield=False, **knobs)
    if not got["ok"]:
        raise SystemExit(got["error"])
    zf = got["sim"]["z_in_freq_ohm"]
    return {**_rounded(zf["freq_hz"], zf["re"], zf["im"], every=4), "broken": name != "control",
            "healthy": got["healthy"], "health_reasons": got["health_reasons"],
            "cells": got["cells"], "wall_s": got["wall_s"]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("what", choices=("emerge", "openems", "collect"))
    ap.add_argument("name", nargs="?")
    ap.add_argument("--out", required=True, type=Path)
    args = ap.parse_args()
    if args.what == "collect":
        doc = {key: {p.stem.split(".", 1)[1]: json.loads(p.read_text())
                     for p in sorted(args.out.glob(f"{kind}.*.json"))}
               for key, kind in (("emerge", "emerge"), ("openems_ble", "openems"))}
        path = FIX / "openems_86/sweeps.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps(doc, separators=(",", ":")) + "\n")
        return
    args.out.mkdir(parents=True, exist_ok=True)
    row = {"emerge": emerge, "openems": openems}[args.what](args.name)
    (args.out / f"{args.what}.{args.name}.json").write_text(json.dumps(row))


if __name__ == "__main__":
    main()
