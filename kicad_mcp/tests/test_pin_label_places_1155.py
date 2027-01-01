"""#1155 — a pin label is printed where it can be read: on the board, off outlines, pads and
bodies, beside its own pin. One with no such place is named."""
from __future__ import annotations

import json
import math
import re
import shutil
import subprocess

import pytest
from silkrein.layout.authoring.pcb.silk_board import _apart, _inside, _line_to_box, _read, text_box

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import library_footprint as lf

HEADER = "Connector_PinHeader_2.54mm:PinHeader_1x{:02d}_P2.54mm_Vertical"
TERMINAL = "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"
NAMES = ("VBAT", "SDA", "RESET", "GND", "SCL", "IRQ")

pytestmark = pytest.mark.skipif(lf.resolve_library_footprint_path(HEADER.format(3))[0] is None,
                                reason="KiCad libraries not installed")
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

TEXT = re.compile(r'\t\(gr_text "((?:[^"\\]|\\.)*)"\s*\(at (\S+) (\S+?)(?: (\S+?))?\)\s*'
                  r'\(layer "([FB])\.SilkS"\)')


def _header(at, *, ref="J1", n=3, names=NAMES, **more):
    part = {"ref": ref, "value": "CONN", "footprint": HEADER.format(n),
            "symbol": f"Connector_Generic:Conn_01x{n:02d}", "pcb_at_mm": list(at), **more}
    return part, [(names[i], ref, str(i + 1)) for i in range(n)]


def _build(tmp_path, *parts, name="b", mode="connectors", **board):
    nets: dict[str, list] = {}
    for _part, nodes in parts:
        for net, ref, pin in nodes:
            nets.setdefault(net, []).append([ref, pin])
    out = tmp_path / f"{name}.kicad_pcb"
    res = build_pcb({"parts": [p for p, _ in parts],
                     "nets": [{"name": k, "nodes": v} for k, v in nets.items()],
                     **({"board": board} if board else {})}, out, silk_label_pins=mode)
    return out, res


def _labels(path):
    """``(text, side, middle, angle, what it covers)`` of each pin label."""
    return [(t, side, (float(x), float(y)), float(a or 0),
             text_box(t, (float(x), float(y)), float(a or 0), 0.8))
            for t, x, y, a, side in TEXT.findall(path.read_text())]


def _wrong(path) -> list[tuple[str, str]]:
    """What is wrong with each label, read from the written file alone."""
    text, bad, before = path.read_text(), [], []
    bare = _read(TEXT.sub(lambda m: m[0].replace("SilkS", "Cmts.User"), text))
    for name, side, mid, _angle, box in _labels(path):
        why = []
        if any(_line_to_box(a, b, box) == 0 for a, b in bare.edges) or not _inside(mid, bare.edges):
            why.append("edge")
        if any(s.near(box, 0.0999) for s in (*bare.solid[side], *bare.drawn[side])):
            why.append("on a pad or outline")
        if any(p.body.off(box) <= 0 for p in bare.parts if p.body and p.face == side):
            why.append("under a part")
        if any(_apart(box, b) < 0.0999 for b in before):
            why.append("on a label")
        before.append(box)
        bad += [(name, w) for w in why]
    return bad


def _nearest_net(path, mid):
    pads = re.findall(r'\(pad "[^"]*".*?\(net \d+ "([^"]*)"\)', path.read_text(), re.DOTALL)
    parts = _read(path.read_text()).parts
    assert len(parts) == 1        # one header: its pads are 2.54 mm apart down the board
    x, y, _rot = parts[0].at
    return min((math.dist(mid, (x, y + 2.54 * i)), net) for i, net in enumerate(pads))[1]


def test_a_stock_header_near_the_right_edge(tmp_path):
    """The smallest input of the issue: all three labels crossed the edge, two of them the
    header's own outline, and the build said nothing."""
    out, res = _build(tmp_path, _header((27, 10)), size_mm=[30, 30])
    assert res["silk_pin_labels"] == 3
    assert _wrong(out) == []
    for name, _side, mid, _angle, _box in _labels(out):
        assert mid[0] < 27 and _nearest_net(out, mid) == name
    assert not [w for w in res.get("warnings", []) if "pin labels" in w]


def test_with_room_on_both_sides_the_labels_stay_on_theirs(tmp_path):
    out, _res = _build(tmp_path, _header((15, 10)), size_mm=[30, 30])
    assert _wrong(out) == []
    assert all(mid[0] > 15 for _t, _s, mid, _a, _b in _labels(out))


@pytest.mark.parametrize("rot, layer", [(90, "F.Cu"), (180, "F.Cu"), (270, "F.Cu"),
                                        (0, "B.Cu"), (90, "B.Cu"), (30, "F.Cu")])
def test_however_the_header_is_turned_and_on_either_side(rot, layer, tmp_path):
    out, res = _build(tmp_path, _header((15, 15), rotation_deg=rot, layer=layer),
                      size_mm=[30, 30])
    labels = _labels(out)
    assert _wrong(out) == [] and len(labels) == 3
    assert {s for _t, s, *_ in labels} == {layer[0]}
    assert all(-90 < a <= 90 or 270 <= a < 360 for *_x, a, _b in labels)       # upright
    assert not [w for w in res.get("warnings", []) if "pin labels" in w]


def test_the_labels_of_a_terminal_are_beside_its_body(tmp_path):
    part = {"ref": "J2", "value": "PWR", "footprint": TERMINAL,
            "symbol": "Connector:Screw_Terminal_01x02", "pcb_at_mm": [12, 14]}
    out, _res = _build(tmp_path, (part, [("VBAT", "J2", "1"), ("GND", "J2", "2")]),
                       size_mm=[30, 30])
    assert _wrong(out) == []
    by_name = {t: mid for t, _s, mid, *_ in _labels(out)}
    assert abs(by_name["VBAT"][0] - 12) < 1 and abs(by_name["GND"][0] - 17.08) < 1


def test_a_round_board_a_cutout_and_a_hole_are_kept_clear_of(tmp_path):
    out, _res = _build(tmp_path, _header((35, 20)), name="round",
                       outline_polygon=[
                           [round(20 + 18 * math.cos(k * math.tau / 24), 3),
                            round(20 + 18 * math.sin(k * math.tau / 24), 3)] for k in range(24)])
    assert _wrong(out) == []
    # the side the labels stood on is a slot, then a mounting hole
    out, _res = _build(tmp_path, _header((15, 10)), name="slot", size_mm=[30, 30],
                       cutouts=[{"rect_mm": [17.5, 8, 22, 18]}])
    assert _wrong(out) == [] and all(mid[0] < 15 for _t, _s, mid, *_ in _labels(out))
    out, _res = _build(tmp_path, _header((15, 10)), name="hole", size_mm=[30, 30],
                       mounting_holes=[{"at_mm": [19.5, 12.5], "diameter_mm": 3.2}])
    assert _wrong(out) == []


def test_a_neighbour_is_in_the_way(tmp_path):
    near = {"ref": "R1", "value": "1k", "footprint": "0603", "symbol": "Device:R",
            "pcb_at_mm": [18, 12.54]}
    out, _res = _build(tmp_path, _header((15, 10)), (near, [("SDA", "R1", "1")]),
                       size_mm=[30, 30])
    assert _wrong(out) == []


def test_two_headers_side_by_side_share_the_gap(tmp_path):
    out, _res = _build(tmp_path, _header((12, 10), n=6), _header((20, 10), ref="J2", n=6),
                       size_mm=[30, 30])
    labels = _labels(out)
    assert _wrong(out) == [] and len(labels) == 12
    for k, (_t, _s, mid, *_x) in enumerate(labels):      # J1's nearer to J1, J2's to J2
        assert (abs(mid[0] - 12) < abs(mid[0] - 20)) == (k < 6)


def test_a_label_that_fits_nowhere_is_named_and_printed_as_before(tmp_path):
    names = ("A_NET_WITH_A_VERY_LONG_NAME", "SDA", "GND")
    out, res = _build(tmp_path, _header((4, 4), names=names), size_mm=[12, 14])
    said = [w for w in res["warnings"] if "pin labels" in w]
    assert len(said) == 1 and said[0].startswith("silkscreen: 1 of 3 pin labels")
    assert "J1 pin 1 'A_NET_WITH_A_VERY_LONG_NAME'" in said[0]
    assert "'SDA'" not in said[0]
    labels = _labels(out)
    assert [t for t, *_ in labels] == list(names) and res["silk_pin_labels"] == 3
    assert {t for t, _why in _wrong(out)} == {names[0]}


def test_labels_that_read_well_already_do_not_move(tmp_path):
    """And a build that asks for none is not touched: the pass reads no board for it."""
    from silkrein.layout.authoring.pcb import silk_label_places as places
    from silkrein.layout.authoring.pcb.silk_labels import _emit_pin_silk_labels
    from silkrein.parts.authoring.pcb.spec_parse import parse_spec
    spec = {"parts": [{"ref": "U1", "value": "X", "footprint": "SOIC-8", "at_mm": [100, 70],
                       "label_pins": True}],
            "nets": [{"name": "VCC", "nodes": [["U1", "8"]]},
                     {"name": "GND", "nodes": [["U1", "1"]]}]}
    out = tmp_path / "u.kicad_pcb"
    build_pcb(spec, out)
    nets = {"8": (1, "VCC"), "1": (2, "GND")}
    for block in _emit_pin_silk_labels(parse_spec(spec).parts[0], nets):
        assert block in out.read_text()
    places.place_pin_labels(["not a board"], [], None, [])


@pytest.mark.parametrize("mode", ["library", "arrange"])
def test_labels_and_references_keep_off_each_other(mode, tmp_path):
    out, _res = _build(tmp_path, _header((15, 10)), _header((15, 22), ref="J2"),
                       size_mm=[30, 34], silk_references=mode)
    refs = [p.printed(p.text, p.angle, p.size) for p in _read(out.read_text()).parts if p.text]
    assert refs
    assert not [t for t, *_x, box in _labels(out) if any(_apart(box, r) <= 0 for r in refs)]


@needs_kicad
def test_kicad_finds_no_label_on_an_outline_a_pad_or_the_edge(tmp_path):
    out, _res = _build(tmp_path, _header((27, 10), n=4), _header((8, 22), ref="J2", n=2),
                       size_mm=[30, 30])
    pro = out.with_suffix(".kicad_pro")
    rules = json.loads(pro.read_text())
    rules.setdefault("board", {}).setdefault("design_settings", {}).setdefault(
        "rule_severities", {}).update(silk_over_copper="warning", silk_overlap="warning",
                                      silk_edge_clearance="warning")
    pro.write_text(json.dumps(rules))
    report = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--severity-all", "--format", "json", "-o",
                    report, out], check=True, capture_output=True)
    assert not [v for v in json.loads(report.read_text())["violations"]
                if v["type"].startswith("silk")]
