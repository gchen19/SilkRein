"""SR-2995 — ``report_bga_escape`` says LFBGA-100 needs 2 signal layers; a routed
board proves it.

``bga100_stm32f103`` (0.8 mm, 4 layers, GND on In1, +3V3 on In2) leaves
F.Cu + B.Cu for signals, and the estimate is 2. Until SR-2995 no router had closed
every field net on those two layers (SR-2955: 1 to 7 left open, a different set
each time), so the estimate was neither proven nor refuted.

``datasets/bga_2549/routed_2995/`` is a board that closes. It is the bench
build, its ball field escaped by the fanout tool, with the escapes of the
six-via cluster G2 G3 H2 H3 J2 J3 re-planned by hand, routed by KRT, and its
last off-field opens finished net by net. ``design/router_bench/
2026-11-27-2995-bga100-two-layer-proof.md`` is the record. Graded the way the
bench grades it (refill, then KiCad DRC with the board's own rules): 0
unconnected, 0 errors, all 21 signal ball nets crossing the field boundary,
10 on F.Cu and 11 on B.Cu, none on the plane layers.

The test pins the estimate to that board: if either the estimate or the
board's verdict changes, the record has to be re-opened.
"""
from __future__ import annotations

import gzip
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.bga_escape import report_bga_escape

from .test_bga_escape_2550 import _stock

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_ROUTED = _FX / "routed_2995"
_NAME = "bga100_stm32f103"

pytestmark = pytest.mark.skipif(not _stock(),
                                reason="KiCad stock libraries / kicad-cli not installed")

_SEG = re.compile(r"^\t\(segment\n((?:\t\t[^\n]*\n)+?)\t\)$", re.MULTILINE)
_FIELD = {k: re.compile(p) for k, p in (
    ("start", r"\(start ([-\d.]+) ([-\d.]+)\)"), ("end", r"\(end ([-\d.]+) ([-\d.]+)\)"),
    ("layer", r'\(layer "([^"]+)"\)'), ("net", r'\(net (?:(\d+)|"([^"]*)")\)'))}
_NET = re.compile(r'^\t\(net (\d+) "([^"]*)"\)', re.MULTILINE)


def _board(tmp: Path) -> Path:
    pcb = tmp / f"{_NAME}.kicad_pcb"
    with gzip.open(_ROUTED / f"{_NAME}.kicad_pcb.gz", "rt") as fh:
        pcb.write_text(fh.read())
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(_ROUTED / f"{_NAME}{ext}", tmp / f"{_NAME}{ext}")
    return pcb


def _crosses(x1: float, y1: float, x2: float, y2: float, box) -> bool:
    """A segment with a part inside the box and a part outside (Liang-Barsky)."""
    x0, y0, xb, yb = box
    inside = [x0 <= x <= xb and y0 <= y <= yb for x, y in ((x1, y1), (x2, y2))]
    if inside[0] != inside[1]:
        return True
    if inside[0]:
        return False
    dx, dy, t0, t1 = x2 - x1, y2 - y1, 0.0, 1.0
    for p, q in ((-dx, x1 - x0), (dx, xb - x1), (-dy, y1 - y0), (dy, yb - y1)):
        if p == 0:
            if q < 0:
                return False
            continue
        t = q / p
        t0, t1 = (max(t0, t), t1) if p < 0 else (t0, min(t1, t))
        if t0 > t1:
            return False
    return True


def _signal_nets_crossing(pcb: Path, rows: list[dict], pitch: float) -> dict[str, set[str]]:
    """Per copper layer, the signal ball nets with a track crossing the field
    (the ball lattice's bounding box grown by half a pitch) — SR-2955's census."""
    xs, ys = [r["at"][0] for r in rows], [r["at"][1] for r in rows]
    h = pitch / 2
    box = (min(xs) - h, min(ys) - h, max(xs) + h, max(ys) + h)
    signal = {r["net"] for r in rows if not r["plane_net"]}
    text = pcb.read_text()
    names = dict(_NET.findall(text))
    out: dict[str, set[str]] = {}
    for body in _SEG.findall(text):
        f = {k: rx.search(body) for k, rx in _FIELD.items()}
        # the fanout writes (net <id>), KRT writes (net "<name>")
        name = f["net"] and (f["net"].group(2) or names.get(f["net"].group(1)))
        if name not in signal:
            continue
        (x1, y1), (x2, y2) = (map(float, f[k].groups()) for k in ("start", "end"))
        if _crosses(x1, y1, x2, y2, box):
            out.setdefault(f["layer"].group(1), set()).add(name)
    return out


def test_a_routed_lfbga100_closes_every_field_net_on_the_two_layers_estimated(tmp_path):
    from kicad_mcp.cli import KiCadCli

    pcb = _board(tmp_path)
    spec = json.loads((_FX / f"{_NAME}.spec.json").read_text())
    (u1,) = report_bga_escape(pcb, spec=spec)["parts"]
    lay = u1["layers"]
    assert lay["estimate"] == "formed" and lay["fits"] is True
    assert (lay["signal_layers_needed"], lay["signal_layers_available"]) == (2, 2)
    assert lay["plane_layers"] == ["In1.Cu", "In2.Cu"]
    # the rows span the whole 10 x 10 lattice, so their box is the field
    pitch = u1["pitch_mm"]
    xs = sorted({r["at"][0] for r in u1["rows"]})
    assert round((xs[-1] - xs[0]) / pitch) + 1 == u1["lattice"][0] == 10

    # the verdict is KiCad's, on the refilled board, with its own rules
    cli = KiCadCli()
    assert cli.refill_zones(pcb, rules_from=pcb).returncode == 0
    rep = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False).report
    errors = [v for v in rep["violations"] if v["severity"] == "error"]
    assert not rep.get("unconnected_items"), rep.get("unconnected_items")
    assert not errors, errors

    crossing = _signal_nets_crossing(pcb, u1["rows"], pitch)
    signal = {r["net"] for r in u1["rows"] if not r["plane_net"]}
    assert len(signal) == 21
    assert set(crossing) == {"F.Cu", "B.Cu"}                   # nothing on In1 / In2
    assert {k: len(v) for k, v in crossing.items()} == {"F.Cu": 10, "B.Cu": 11}
    assert set().union(*crossing.values()) == signal            # every one leaves the field
    assert len(crossing) == lay["signal_layers_needed"]
