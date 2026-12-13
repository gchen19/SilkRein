"""SR-3014 — ``report_bga_escape`` says TFBGA-216 needs 2 signal layers: what holds.

``bga216_stm32f429_sdram`` (0.8 mm, 6 layers, GND on In1, +3V3 on In2) has F.Cu,
In3, In4 and B.Cu for signals. The estimate is 2. The boards in
``datasets/bga_2549/routed_3014/`` were made with In3 / In4 forbidden: their layer
tables type both ``power``, so the report counts 2 signal layers on them (SR-3042):

* ``escaped`` — the default placement, nothing routed: every one of the 57 signal
  ball nets is joined from its ball to a stub 0.5 mm outside the field, 20 on F.Cu
  and 37 on B.Cu, with 0 DRC errors. The fanout stage reaches 97 of 100 balls; the
  other three (M2, N6, N9) and five neighbours are planned by hand.
* ``routed_spaced`` — the same field plan on the ``spaced`` placement, routed by
  Freerouting + KRT: 1 unconnected (SD_A11, its leg outside the field), 0 errors.

So the FIELD leaves on 2 layers. No board was closed on 2 layers, and this test
does not say so. ``design/router_bench/2026-11-27-3014-bga216-two-layer.md``.
"""
from __future__ import annotations

import gzip
import json
import shutil
from collections import defaultdict
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape

from .test_bga_escape_2550 import _stock
from .test_bga_layers_routed_2995 import _FIELD, _NET, _SEG, _signal_nets_crossing

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_NAME = "bga216_stm32f429_sdram"

pytestmark = pytest.mark.skipif(not _stock(),
                                reason="KiCad stock libraries / kicad-cli not installed")


def _load(tmp: Path, which: str) -> tuple[Path, dict]:
    src = _FX / "routed_3014"
    pcb = tmp / f"{_NAME}.kicad_pcb"
    with gzip.open(src / f"{which}.kicad_pcb.gz", "rt") as fh:
        pcb.write_text(fh.read())
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(src / f"{_NAME}{ext}", tmp / f"{_NAME}{ext}")
    spec = json.loads((_FX / f"{_NAME}.spec.json").read_text())
    (u1,) = report_bga_escape(pcb, spec=spec)["parts"]
    return pcb, u1


def _drc(pcb: Path, tmp: Path) -> tuple[list, list]:
    from kicad_mcp.cli import KiCadCli

    cli = KiCadCli()
    assert cli.refill_zones(pcb, rules_from=pcb).returncode == 0
    rep = cli.drc(pcb, report_path=tmp / "drc.json", schematic_parity=False).report
    return (rep.get("unconnected_items") or [],
            [v for v in rep["violations"] if v["severity"] == "error"])


def _segments(pcb: Path) -> dict[str, list]:
    text = pcb.read_text()
    names = dict(_NET.findall(text))
    out: dict[str, list] = defaultdict(list)
    for body in _SEG.findall(text):
        f = {k: rx.search(body) for k, rx in _FIELD.items()}
        net = f["net"] and (f["net"].group(2) or names.get(f["net"].group(1)))
        if net:
            out[net].append((f["layer"].group(1), tuple(map(float, f["start"].groups())),
                             tuple(map(float, f["end"].groups()))))
    return out


def _reaches_outside(ball: tuple, segs: list, box: tuple) -> bool:
    """Walk the net's segments from the ball's point: shared end points, on any
    layer (the only layer change on an escape is the via on the ball itself)."""
    def near(a, b):
        return abs(a[0] - b[0]) < 0.06 and abs(a[1] - b[1]) < 0.06
    seen, todo = set(), [ball]
    while todo:
        p = todo.pop()
        if not (box[0] <= p[0] <= box[2] and box[1] <= p[1] <= box[3]):
            return True
        for i, (_, a, b) in enumerate(segs):
            if i not in seen and (near(p, a) or near(p, b)):
                seen.add(i)
                todo += [a, b]
    return False


def _pin_estimate(u1: dict) -> None:
    lay = u1["layers"]
    assert lay["estimate"] == "formed" and lay["fits"] is True
    assert (lay["signal_layers_needed"], lay["signal_layers_available"]) == (2, 2)


def test_every_bga216_signal_leaves_the_field_on_two_layers(tmp_path):
    pcb, u1 = _load(tmp_path, "escaped")
    _pin_estimate(u1)
    _, errors = _drc(pcb, tmp_path)                  # nothing is routed: opens are expected
    assert not errors, errors
    rows, pitch = u1["rows"], u1["pitch_mm"]
    xs, ys = [r["at"][0] for r in rows], [r["at"][1] for r in rows]
    box = (min(xs) - pitch / 2, min(ys) - pitch / 2, max(xs) + pitch / 2, max(ys) + pitch / 2)
    assert (round(max(xs) - min(xs), 2), round(max(ys) - min(ys), 2)) == (11.2, 11.2)  # 15 x 15
    crossing = _signal_nets_crossing(pcb, rows, pitch)
    signal = {r["net"] for r in rows if not r["plane_net"]}
    assert {k: len(v) for k, v in crossing.items()} == {"F.Cu": 20, "B.Cu": 37}
    assert set().union(*crossing.values()) == signal and len(signal) == 57
    assert not crossing["F.Cu"] & crossing["B.Cu"]
    segs = _segments(pcb)
    boxed = [r["pad"] for r in rows if not r["plane_net"]
             and not _reaches_outside(tuple(r["at"]), segs[r["net"]], box)]
    # one signal net (VDDA) has two balls; each is joined to its own escape
    assert not boxed, boxed


def test_the_best_two_layer_board_is_one_off_field_leg_short(tmp_path):
    pcb, u1 = _load(tmp_path, "routed_spaced")
    _pin_estimate(u1)
    opens, errors = _drc(pcb, tmp_path)
    assert not errors, errors
    assert [("SD_A11" in i["description"]) for o in opens for i in o["items"]] == [True, True]
    crossing = _signal_nets_crossing(pcb, u1["rows"], u1["pitch_mm"])
    assert {k: len(v) for k, v in crossing.items()} == {"F.Cu": 20, "B.Cu": 38}
    assert len(set().union(*crossing.values())) == 57    # SD_DQ9 crosses on both
    signal = {r["net"] for r in u1["rows"] if not r["plane_net"]}
    on_inner = {n: s[0][0] for n, s in _segments(pcb).items() if n in signal
                and any(ly in ("In1.Cu", "In2.Cu", "In3.Cu", "In4.Cu") for ly, *_ in s)}
    assert not on_inner, on_inner
