"""SR-2545 — ``report_board_craft``: five located rulers, one scripted defect each.

Every fixture is a board the repo's own emitter wrote (``build_project``,
``schematic=False``) with a QFN-16 or a 4x4 BGA at a chosen angle; the copper a
router would add is appended as text at coordinates worked out HERE, from the
footprint's pad table and a rotation written out per angle (:func:`_world`) —
not through the code under test. ``test_kicad_agrees_where_the_pads_are`` holds
that table to KiCad's own connectivity, so a ruler that located a rotated pad
wrongly cannot agree with it by sharing the mistake.

Each ruler gets a clean control (silent) and a defect (flagged, at the right
place), at 0/90/180/270 and 45 degrees where pad position is what is tested.
The committed routed boards pin it to real data: on the round-7 ``daq_node``
board the pads the escape ruler calls not escaped are exactly the pads KiCad's
recorded DRC calls unconnected.
"""
from __future__ import annotations

import asyncio
import functools
import itertools
import json
import math
import re
import shutil
import subprocess
import tempfile
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb.board_craft import SECTIONS, report_board_craft

REPO = Path(__file__).resolve().parents[2]
ROTS = (0, 90, 180, 270, 45)
U1_AT = (20.0, 20.0)
_KICAD_CLI = shutil.which("kicad-cli")
needs_kicad = pytest.mark.skipif(_KICAD_CLI is None, reason="kicad-cli not on PATH")

# QFN-16, 0.5 mm pitch, 3 x 3 mm: pad centres in the footprint frame (pads
# 0.7 x 0.25 on the left/right rows, 0.25 x 0.7 top/bottom, EP 1.5 x 1.5).
QFN = {"1": (-1.35, -0.75), "2": (-1.35, -0.25), "5": (-0.75, 1.35), "9": (1.35, 0.75),
       "13": (0.75, -1.35), "17": (0.0, 0.0)}
# BGA-16, 4 x 4, 0.5 mm pitch: rows A-D top to bottom, columns 1-4 left to right.
BGA = {f"{row}{col}": (-0.75 + 0.5 * c, -0.75 + 0.5 * r)
       for r, row in enumerate("ABCD") for c, col in enumerate("1234")}
C1_AT, C2_AT, C_PAD_DX = (25.0, 14.0), (34.0, 34.0), 0.53


def _world(rot: int, x: float, y: float, origin=U1_AT) -> tuple[float, float]:
    """Board position of a footprint-local point. KiCad's frame is y-down and a
    positive angle turns the part anticlockwise on screen: at 90 the pad that
    was to the LEFT of the origin is BELOW it."""
    h = math.sqrt(0.5)
    dx, dy = {0: (x, y), 90: (y, -x), 180: (-x, -y), 270: (-y, x),
              45: ((x + y) * h, (y - x) * h)}[rot]
    return (origin[0] + dx, origin[1] + dy)


def _spec(kind: str, rot: int, layers: int, caps: str) -> dict:
    if kind == "bga":
        parts = [{"ref": "U1", "value": "BGA", "footprint":
                  "Package_BGA:BGA-16_1.92x1.92mm_Layout4x4_P0.5mm",
                  "pcb_at_mm": list(U1_AT), "pcb_rotation_deg": rot}]
        nets = [{"name": f"ROW_{row}", "nodes": [["U1", f"{row}{c}"] for c in "1234"]}
                for row in "ABCD"]
        return {"parts": parts, "nets": nets, "board": {"layers": layers, "size_mm": [40, 40]}}
    c1 = {"near": C1_AT, "far": (34.0, 6.0), "none": C1_AT, "decoys": C1_AT}[caps]
    rail = "VOTHER" if caps == "none" else "+3V3"
    parts = [
        {"ref": "U1", "value": "IC", "footprint": "QFN-16", "pcb_at_mm": list(U1_AT),
         "pcb_rotation_deg": rot},
        {"ref": "C1", "value": "100n", "footprint": "0402", "pcb_at_mm": list(c1)},
        {"ref": "C2", "value": "10u", "footprint": "0402", "pcb_at_mm": list(C2_AT)},
        {"ref": "R1", "value": "10k", "footprint": "0402", "pcb_at_mm": [8, 26]},
        {"ref": "R2", "value": "10k", "footprint": "0402", "pcb_at_mm": [8, 30]}]
    nets = [{"name": "+3V3", "nodes": [["U1", "1"]]},
            {"name": rail, "nodes": [["C1", "1"], ["C2", "1"]]},
            {"name": "GND", "nodes": [["U1", "17"], ["C1", "2"], ["C2", "2"], ["R2", "2"]]},
            {"name": "SIG", "nodes": [["U1", "5"], ["R1", "1"]]},
            {"name": "AUX", "nodes": [["R1", "2"], ["R2", "1"]]}]
    if rail == "+3V3":
        nets[0]["nodes"] += nets.pop(1)["nodes"]
    if caps == "decoys":
        # nearer to U1.1 than C1 is: a capacitor from the rail to a SIGNAL, and a
        # resistor from the rail to ground
        parts += [{"ref": "C3", "value": "1n", "footprint": "0402", "pcb_at_mm": [16.0, 19.25]},
                  {"ref": "R3", "value": "10k", "footprint": "0402", "pcb_at_mm": [18.65, 16.5]}]
        by = {n["name"]: n["nodes"] for n in nets}
        by["+3V3"] += [["C3", "2"], ["R3", "1"]]
        by["AUX"].append(["C3", "1"])
        by["GND"].append(["R3", "2"])
    return {"parts": parts, "nets": nets, "board": {"layers": layers, "size_mm": [40, 40]}}


@functools.cache
def _emitted(kind: str = "qfn", rot: int = 0, layers: int = 2, caps: str = "near") -> str:
    """The emitter's unrouted board for one fixture, as text."""
    from kicad_mcp.authoring import build_project
    out = Path(tempfile.mkdtemp(prefix="board_craft_2545_"))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        build_project(_spec(kind, rot, layers, caps), out, project_name="t", schematic=False,
                      place_board=False)
    text = (out / "t.kicad_pcb").read_text()
    shutil.rmtree(out, ignore_errors=True)
    assert f"(at {U1_AT[0]:g}" in text.replace(".0000", ""), "U1 is not where the spec put it"
    return text


def _ids(text: str) -> dict[str, int]:
    table = re.findall(r'^\t\(net (\d+) "([^"]*)"\)', text, re.MULTILINE)
    return {name: int(n) for n, name in table}


class Copper:
    """Tracks, vias and zones to append to an emitted board."""

    def __init__(self, text: str):
        self.text, self.ids, self.items = text, _ids(text), []

    def seg(self, net, a, b, layer="F.Cu", width=0.2):
        self.items.append(f'\t(segment (start {a[0]:.4f} {a[1]:.4f}) (end {b[0]:.4f} {b[1]:.4f}) '
                          f'(width {width}) (layer "{layer}") (net {self.ids[net]}))')
        return self

    def path(self, net, *pts, layer="F.Cu"):
        for a, b in itertools.pairwise(pts):
            self.seg(net, a, b, layer)
        return self

    def arc(self, net, a, mid, b, layer="F.Cu"):
        self.items.append(f'\t(arc (start {a[0]} {a[1]}) (mid {mid[0]} {mid[1]}) (end {b[0]} '
                          f'{b[1]}) (width 0.2) (layer "{layer}") (net {self.ids[net]}))')
        return self

    def via(self, net, at, layers=("F.Cu", "B.Cu"), size=0.6, drill=0.3):
        self.items.append(f'\t(via (at {at[0]:.4f} {at[1]:.4f}) (size {size}) (drill {drill}) '
                          f'(layers "{layers[0]}" "{layers[1]}") (net {self.ids[net]}))')
        return self

    def zone(self, net, layer, rect=(0.5, 0.5, 39.5, 39.5)):
        x0, y0, x1, y1 = rect
        self.items.append(
            f'\t(zone (net {self.ids[net]}) (net_name "{net}") (layer "{layer}") (hatch edge 0.5) '
            '(connect_pads (clearance 0.2)) (min_thickness 0.2) (fill (thermal_gap 0.3) '
            f'(thermal_bridge_width 0.3)) (polygon (pts (xy {x0} {y0}) (xy {x1} {y0}) '
            f'(xy {x1} {y1}) (xy {x0} {y1}))))')
        return self

    def write(self, tmp_path: Path, name: str = "t") -> Path:
        body = self.text.rstrip()
        assert body.endswith(")")
        pcb = tmp_path / f"{name}.kicad_pcb"
        pcb.write_text(body[:-1] + "\n".join(self.items) + "\n)\n")
        return pcb


def _near(got, want, tol=0.002) -> bool:
    return abs(got[0] - want[0]) <= tol and abs(got[1] - want[1]) <= tol


def _one(rows, **match) -> dict:
    hits = [r for r in rows if all(r.get(k) == v for k, v in match.items())]
    assert len(hits) == 1, (match, hits)
    return hits[0]


# --- the pad table is KiCad's ------------------------------------------------

def _unconnected(pcb: Path) -> list[str]:
    out = pcb.with_suffix(".drc.json")
    subprocess.run([_KICAD_CLI, "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, text=True, timeout=120,
                   check=False)
    return [" | ".join(i["description"] for i in u["items"])
            for u in json.loads(out.read_text()).get("unconnected_items", [])]


@needs_kicad
@pytest.mark.parametrize("rot", ROTS)
def test_kicad_agrees_where_the_pads_are(tmp_path, rot):
    """A track drawn to the tabled position of U1.1 and U1.5 connects them in
    KiCad's own DRC; drawn to the mirror-handed position it does not. Both
    nets are routed completely, so ANY ratsnest line left on them is U1's:
    which two pads KiCad names for an open link differs between builds."""
    def board(name, pos):
        c = Copper(_emitted("qfn", rot))
        c.seg("+3V3", pos(*QFN["1"]), (C1_AT[0] - C_PAD_DX, C1_AT[1]))
        c.seg("+3V3", (C1_AT[0] - C_PAD_DX, C1_AT[1]), (C2_AT[0] - C_PAD_DX, C2_AT[1]))
        c.seg("SIG", pos(*QFN["5"]), (8 - C_PAD_DX, 26))
        return c.write(tmp_path, name)
    good = _unconnected(board("good", lambda x, y: _world(rot, x, y)))
    assert not [u for u in good if "[+3V3]" in u or "[SIG]" in u], good
    res = report_board_craft(tmp_path / "good.kicad_pcb", sections=["escape"])
    assert res["escape"]["parts"][0]["by_how"].get("track") == 2
    if rot in (90, 270, 45):                      # a wrong-handed rotation is visible there
        bad = _unconnected(board("bad", lambda x, y: _world(rot, x, -y)))
        assert [u for u in bad if "Pad 1 [+3V3] of U1" in u], bad
        assert [u for u in bad if "Pad 5 [SIG] of U1" in u], bad
        res = report_board_craft(tmp_path / "bad.kicad_pcb", sections=["escape"])
        assert res["escape"]["parts"][0]["by_how"].get("track", 0) < 2


# --- 1. decoupling -----------------------------------------------------------

@pytest.mark.parametrize("rot", ROTS)
def test_decoupling_finds_the_nearest_capacitor_at_every_angle(tmp_path, rot):
    pin = _world(rot, *QFN["1"])
    cap = (C1_AT[0] - C_PAD_DX, C1_AT[1])
    pcb = Copper(_emitted("qfn", rot)).seg("+3V3", pin, cap).write(tmp_path)
    res = report_board_craft(pcb, sections=["decoupling"])
    assert res["ok"] and res["decoupling"]["counts"]["ics"] == 1
    assert [i["ref"] for i in res["decoupling"]["ics"]] == ["U1"]
    row = _one(res["decoupling"]["rows"], ref="U1", pad="1")
    want = math.hypot(pin[0] - cap[0], pin[1] - cap[1])
    assert _near(row["at"], pin) and row["net"] == "+3V3" and row["why_power"] == "net_name"
    assert row["cap"] == "C1" and row["cap_pad"] == "1" and _near(row["cap_at"], cap)
    assert row["dist_mm"] == pytest.approx(want, abs=0.002) and row["same_side"] is True
    assert row["path"] == {"kind": "tracks", "length_mm": pytest.approx(want, abs=0.002),
                           "vias": 0}
    assert row["cap_ground"]["net"] == "GND" and row["layer"] == "F.Cu"
    assert res["counts"]["power_pins"] == 1 and res["counts"]["power_pins_without_cap"] == 0


def test_decoupling_far_capacitor_and_vias_in_the_path(tmp_path):
    """Defect: the only capacitors are 16-20 mm away and the supply goes down
    to the back and up again on its way."""
    pin = _world(90, *QFN["1"])
    caps = {"C1": (34.0 - C_PAD_DX, 6.0), "C2": (C2_AT[0] - C_PAD_DX, C2_AT[1])}
    name, cap = min(caps.items(), key=lambda kv: math.hypot(pin[0] - kv[1][0], pin[1] - kv[1][1]))
    v1, v2 = (pin[0], pin[1] + 2.0), (cap[0], cap[1] - 2.0)
    c = Copper(_emitted("qfn", 90, caps="far"))
    c.seg("+3V3", pin, v1).via("+3V3", v1).seg("+3V3", v1, v2, layer="B.Cu")
    pcb = c.via("+3V3", v2).seg("+3V3", v2, cap).write(tmp_path)
    row = _one(report_board_craft(pcb)["decoupling"]["rows"], ref="U1", pad="1")
    assert row["cap"] == name and row["dist_mm"] > 15.0
    assert row["path"]["kind"] == "tracks" and row["path"]["vias"] == 2
    assert row["path"]["length_mm"] == pytest.approx(
        4.0 + math.hypot(v1[0] - v2[0], v1[1] - v2[1]), abs=0.003)


def test_decoupling_reports_a_pin_with_no_capacitor_and_an_unrouted_one(tmp_path):
    none = Copper(_emitted("qfn", 0, caps="none")).write(tmp_path, "none")
    res = report_board_craft(none, sections=["decoupling"])
    row = _one(res["decoupling"]["rows"], ref="U1", pad="1")
    assert row["cap"] is None and row["finding"] == "no_capacitor_to_ground_on_this_net"
    assert _near(row["at"], _world(0, *QFN["1"])) and res["counts"]["power_pins_without_cap"] == 1
    unrouted = Copper(_emitted("qfn", 0)).write(tmp_path, "unrouted")
    res = report_board_craft(unrouted)
    assert res["routed"] is False
    row = _one(res["decoupling"]["rows"], ref="U1", pad="1")
    assert row["cap"] == "C1" and row["path"] == {"kind": "none"}


def test_decoupling_takes_only_a_capacitor_to_ground(tmp_path):
    """C3 (rail to a signal, 2.1 mm from the pin) and R3 (rail to ground, 2.8 mm)
    are both nearer than C1 (7.8 mm) and neither is its decoupling."""
    pcb = Copper(_emitted("qfn", 0, caps="decoys")).write(tmp_path)
    res = report_board_craft(pcb, sections=["decoupling"])
    row = _one(res["decoupling"]["rows"], ref="U1", pad="1")
    assert row["cap"] == "C1" and row["dist_mm"] == pytest.approx(7.83, abs=0.01)
    assert res["decoupling"]["counts"]["capacitors_seen"] == 3


def test_decoupling_capacitor_on_the_other_side_and_through_a_pour(tmp_path):
    """C1 turned over to the back (its footprint block's layers swapped); the
    supply is a B.Cu pour reached by one via at the pin."""
    text = _emitted("qfn", 0, layers=2)
    head, *blocks = re.split(r"(?=^\t\(footprint )", text, flags=re.MULTILINE)
    blocks = [b.replace('"F.', '"B.') if '"Reference" "C1"' in b else b for b in blocks]
    pin = _world(0, *QFN["1"])
    c = Copper(head + "".join(blocks))
    pcb = c.zone("+3V3", "B.Cu").seg("+3V3", pin, (pin[0] - 1.5, pin[1])) \
        .via("+3V3", (pin[0] - 1.5, pin[1])).write(tmp_path)
    row = _one(report_board_craft(pcb)["decoupling"]["rows"], ref="U1", pad="1")
    assert row["cap"] == "C1" and row["same_side"] is False and row["cap_side"] == "B"
    assert row["why_power"] == "poured_net"
    assert row["path"] == {"kind": "pour", "vias": 1, "pour_layers": ["B.Cu"]}


def test_decoupling_path_joins_a_tee_and_a_via_in_mid_track(tmp_path):
    """The capacitor taps the pin's trunk in mid-segment, and the trunk passes a
    via without ending on it: joined by copper, not by coincident ends."""
    pin = _world(0, *QFN["1"])
    cap = (C1_AT[0] - C_PAD_DX, C1_AT[1])
    c = Copper(_emitted("qfn", 0))
    c.seg("+3V3", pin, (pin[0], 10.0))                       # trunk, straight up
    c.seg("+3V3", (pin[0], 14.0), cap)                       # tee off it at y = 14
    pcb = c.via("+3V3", (pin[0], 12.0)).write(tmp_path)
    res = report_board_craft(pcb)
    row = _one(res["decoupling"]["rows"], ref="U1", pad="1")
    assert row["path"] == {"kind": "tracks", "vias": 0, "length_mm": pytest.approx(
        (pin[1] - 14.0) + (cap[0] - pin[0]), abs=0.003)}
    assert res["track_angles"]["board"]["corners_90"] == 0      # a tee is not a corner


# --- 2. track angles -----------------------------------------------------------

def test_track_angles_clean_route_is_silent(tmp_path):
    c = Copper(_emitted("qfn", 0))
    pcb = c.path("AUX", (5, 5), (10, 5), (12, 7), (12, 12), (14, 14), (18, 14)).write(tmp_path)
    ta = report_board_craft(pcb, sections=["track_angles"])["track_angles"]
    assert ta["corners"] == [] and ta["off_angle_segments"] == []
    b = ta["board"]
    assert (b["segments"], b["corners_90"], b["corners_acute"], b["bends_45"]) == (5, 0, 0, 4)
    assert {k: v["n"] for k, v in b["by_class"].items()} == {"0": 2, "45": 2, "90": 1, "other": 0}
    assert b["length_mm"] == pytest.approx(5 + 5 + 4 + 4 * math.sqrt(2), abs=0.002)
    assert [n["net"] for n in ta["per_net"]] == ["AUX"]


def test_track_angles_flags_each_defect_where_it_is(tmp_path):
    c = Copper(_emitted("qfn", 0))
    c.path("AUX", (5, 5), (10, 5), (10, 9))                       # right angle at (10, 5)
    c.path("SIG", (5, 32), (12, 32), (9, 35))                     # 45 deg acute at (12, 32)
    c.seg("AUX", (20, 34), (24, 35))                              # 14.04 deg off-grid
    c.arc("AUX", (30, 30), (31.414, 30.586), (32, 32))
    pcb = c.path("GND", (30, 5), (34, 5), (34, 8), layer="B.Cu").write(tmp_path)
    res = report_board_craft(pcb, sections=["track_angles"])
    ta = res["track_angles"]
    right = _one(ta["corners"], net="AUX")
    assert right == {"net": "AUX", "layer": "F.Cu", "at": [10.0, 5.0], "angle_deg": 90.0,
                     "kind": "right", "joint": "corner", "covered_by": None}
    acute = _one(ta["corners"], kind="acute")
    assert (acute["net"], acute["at"], acute["angle_deg"]) == ("SIG", [12.0, 32.0], 45.0)
    assert _one(ta["corners"], net="GND")["layer"] == "B.Cu"
    off = _one(ta["off_angle_segments"])
    assert off["start"] == [20.0, 34.0] and off["angle_deg"] == pytest.approx(14.036, abs=0.01)
    assert res["counts"]["corners_90"] == 2 and res["counts"]["corners_acute"] == 1
    assert res["counts"]["off_angle_segments"] == 1 and res["counts"]["arcs"] == 1
    per = {n["net"]: n for n in ta["per_net"]}
    assert (per["AUX"]["corners_90"], per["AUX"]["arcs"], per["SIG"]["corners_acute"]) == (1, 1, 1)
    assert per["AUX"]["by_class"]["other"]["n"] == 1 and per["GND"]["corners_90"] == 1


def test_track_angles_corner_under_a_pad_and_branch_off_a_trunk(tmp_path):
    pin = _world(0, *QFN["17"])                                   # the exposed pad's centre
    c = Copper(_emitted("qfn", 0))
    c.path("GND", (pin[0] - 5, pin[1]), pin, (pin[0], pin[1] - 5))      # right angle in the EP
    c.seg("AUX", (5, 5), (15, 5)).seg("AUX", (10, 5), (13, 8))          # 45 deg branch
    ta = report_board_craft(c.write(tmp_path), sections=["track_angles"])["track_angles"]
    covered = _one(ta["corners"], net="GND")
    assert covered["covered_by"] == "pad U1.17" and covered["at"] == [20.0, 20.0]
    branch = _one(ta["corners"], net="AUX")
    assert (branch["joint"], branch["kind"], branch["at"]) == ("junction", "acute", [10.0, 5.0])
    b = ta["board"]
    assert (b["corners_90"], b["corners_acute"], b["covered_corners"], b["junctions_acute"]) \
        == (0, 0, 1, 1)


# --- 3. vias -----------------------------------------------------------------

@pytest.mark.parametrize("rot", ROTS)
def test_vias_under_a_part_are_classified_at_every_angle(tmp_path, rot):
    in_pad, beside, foreign = _world(rot, 0.3, -0.3), _world(rot, -0.9, -0.9), \
        _world(rot, 0.9, 0.9)
    c = Copper(_emitted("qfn", rot))
    c.via("GND", in_pad).via("+3V3", beside).via("AUX", foreign).via("AUX", (5, 5))
    res = report_board_craft(c.write(tmp_path), sections=["vias"])
    v = res["vias"]
    fp = _one(v["per_footprint"])
    assert fp["ref"] == "U1"
    assert (fp["own_net_in_pad"], fp["own_net_not_in_pad"], fp["foreign"]) == (1, 1, 1)
    by = {x["class"]: x for x in fp["vias"]}
    assert _near(by["own_net_in_pad"]["at"], in_pad) and by["own_net_in_pad"]["pad"] == "17"
    assert _near(by["own_net_not_in_pad"]["at"], beside) and by["own_net_not_in_pad"]["pad"] is None
    assert _near(by["foreign"]["at"], foreign) and by["foreign"]["net"] == "AUX"
    assert {n["net"]: n["vias"] for n in v["per_net"]} == {"+3V3": 1, "AUX": 2, "GND": 1}
    assert _one(v["rows"], at=[5.0, 5.0])["under"] == []
    assert res["counts"]["vias"] == 4 and res["counts"]["vias_under_parts"] == 3
    assert res["counts"]["vias_foreign_under_parts"] == 1


def test_vias_beside_a_part_are_not_under_it(tmp_path):
    """Control. At 45 degrees a via 1.9 mm out along both axes is inside the
    courtyard's bounding box (half 2.76 mm) and outside the courtyard."""
    c = Copper(_emitted("qfn", 45))
    c.via("AUX", (U1_AT[0] + 1.9, U1_AT[1] + 1.9)).via("GND", (U1_AT[0] - 1.9, U1_AT[1] + 1.9))
    res = report_board_craft(c.write(tmp_path), sections=["vias"])
    assert res["vias"]["per_footprint"] == [] and res["counts"]["vias_under_parts"] == 0
    assert all(r["under"] == [] for r in res["vias"]["rows"]) and res["counts"]["vias"] == 2


def test_via_that_does_not_reach_the_parts_side_is_not_under_it(tmp_path):
    c = Copper(_emitted("qfn", 0, layers=4))
    c.via("AUX", _world(0, 0.9, 0.9), layers=("In1.Cu", "B.Cu"))
    res = report_board_craft(c.write(tmp_path), sections=["vias"])
    assert res["vias"]["per_footprint"] == []
    assert res["vias"]["rows"][0]["layers"] == ["In1.Cu", "B.Cu"]


# --- 4. escape -----------------------------------------------------------------

def _qfn_escape(rot: int, *, with_sig: bool = True) -> Copper:
    """Pin 1 leaves straight out for 1 mm, turns 45 degrees for 1 mm, and drops
    a via; pin 5 leaves straight for 2 mm to an open end; the EP has a via."""
    c = Copper(_emitted("qfn", rot))
    p1, p5 = QFN["1"], QFN["5"]
    a, b, d = _world(rot, *p1), _world(rot, p1[0] - 1.0, p1[1]), \
        _world(rot, p1[0] - 1.0 - math.sqrt(0.5), p1[1] - math.sqrt(0.5))
    c.path("+3V3", a, b, d).via("+3V3", d)
    if with_sig:
        c.seg("SIG", _world(rot, *p5), _world(rot, p5[0], p5[1] + 2.0))
    return c.via("GND", _world(rot, 0.0, 0.0))


@pytest.mark.parametrize("rot", ROTS)
def test_escape_census_at_every_angle(tmp_path, rot):
    res = report_board_craft(_qfn_escape(rot).write(tmp_path), sections=["escape"])
    part = _one(res["escape"]["parts"])
    assert (part["ref"], part["min_pitch_mm"], part["area_array"]) == ("U1", 0.5, False)
    assert (part["pads"], part["pads_with_net"], part["pads_to_escape"]) == (17, 17, 3)
    assert part["escaped"] == 3 and part["not_escaped"] == []
    assert part["by_how"] == {"track": 2, "via_in_pad": 1} and part["escape_layers"] == {"F.Cu": 2}
    p1 = _one(part["rows"], pad="1")
    assert _near(p1["at"], _world(rot, *QFN["1"])) and p1["how"] == "track"
    ex = _one(p1["exits"])
    out = _world(rot, -1.0, 0.0, origin=(0.0, 0.0))            # footprint -x on the board
    assert ex["heading_deg"] == pytest.approx(math.degrees(math.atan2(out[1], out[0])) % 360,
                                              abs=0.01)
    assert (ex["layer"], ex["ends"], ex["reaches"]) == ("F.Cu", "bend", "via")
    assert ex["straight_mm"] == pytest.approx(1.0, abs=0.002)
    assert ex["to_via_mm"] == pytest.approx(2.0, abs=0.002)
    assert _near(p1["via_at"], _world(rot, QFN["1"][0] - 1.0 - math.sqrt(0.5),
                                      QFN["1"][1] - math.sqrt(0.5)))
    p5 = _one(_one(part["rows"], pad="5")["exits"])
    assert (p5["ends"], p5["to_via_mm"]) == ("open", None)
    assert p5["straight_mm"] == pytest.approx(2.0, abs=0.002)
    assert _one(part["rows"], pad="17")["how"] == "via_in_pad"
    unconnected = _one(part["rows"], pad="2")
    assert unconnected["single_pad_net"] is True and unconnected["escaped"] is False
    assert res["counts"]["pads_not_escaped"] == 0


@pytest.mark.parametrize("rot", (0, 90, 45))
def test_escape_names_the_pad_with_no_copper(tmp_path, rot):
    res = report_board_craft(_qfn_escape(rot, with_sig=False).write(tmp_path),
                             sections=["escape"])
    part = _one(res["escape"]["parts"])
    assert part["not_escaped"] == ["5"] and part["escaped"] == 2
    row = _one(part["rows"], pad="5")
    assert row["net"] == "SIG" and row["how"] is None and row["layer"] == "F.Cu"
    assert _near(row["at"], _world(rot, *QFN["5"])) and res["counts"]["pads_not_escaped"] == 1


def test_escape_ignores_a_coarse_part_and_pitch_is_a_parameter(tmp_path):
    pcb = _qfn_escape(0).write(tmp_path)
    assert report_board_craft(pcb, fine_pitch_mm=0.4)["escape"]["parts"] == []
    assert [p["ref"] for p in report_board_craft(pcb, fine_pitch_mm=0.5)["escape"]["parts"]] \
        == ["U1"]
    assert report_board_craft(pcb, escape_min_pads=18)["escape"]["parts"] == []


def _bga(rot: int, *, skip=(), odd=()) -> Copper:
    """Every ball gets a dogbone: 0.354 mm of track to a via half a pitch
    down-right of it IN THE FOOTPRINT FRAME. ``odd`` balls go down-left."""
    c = Copper(_emitted("bga", rot))
    for ball, (x, y) in BGA.items():
        if ball in skip:
            continue
        dx = -0.25 if ball in odd else 0.25
        via = _world(rot, x + dx, y + 0.25)
        c.seg(f"ROW_{ball[0]}", _world(rot, x, y), via, width=0.1)
        c.via(f"ROW_{ball[0]}", via, size=0.2, drill=0.1)
    return c


@pytest.mark.parametrize("rot", ROTS)
def test_area_array_regular_dogbones(tmp_path, rot):
    res = report_board_craft(_bga(rot).write(tmp_path), sections=["escape"])
    part = _one(res["escape"]["parts"])
    assert part["area_array"] is True and part["pads_to_escape"] == 16 and part["escaped"] == 16
    assert part["rings"] == [
        {"ring": 0, "pads_to_escape": 12, "escaped": 12, "with_via": 12, "by_how": {"track": 12}},
        {"ring": 1, "pads_to_escape": 4, "escaped": 4, "with_via": 4, "by_how": {"track": 4}}]
    assert part["via_pattern"] == {
        "pads_with_via": 16, "offsets": [{"offset_mm": [0.25, 0.25], "count": 16}],
        "distinct_offsets": 1, "modal_share": 1.0, "modal_share_mirrored": 1.0}
    b2 = _one(part["rows"], pad="B2")
    assert b2["ring"] == 1 and _near(b2["at"], _world(rot, *BGA["B2"]))
    ex = _one(b2["exits"])
    assert ex["ends"] == "via" and ex["straight_mm"] == pytest.approx(0.3536, abs=0.002)
    assert _one(part["rows"], pad="A1")["ring"] == 0


def test_area_array_inner_ball_left_in_and_one_irregular_dogbone(tmp_path):
    res = report_board_craft(_bga(90, skip=("C3",), odd=("A4",)).write(tmp_path),
                             sections=["escape"])
    part = _one(res["escape"]["parts"])
    assert part["not_escaped"] == ["C3"]
    assert part["rings"][1] == {"ring": 1, "pads_to_escape": 4, "escaped": 3, "with_via": 3,
                                "by_how": {"track": 3, "none": 1}}
    row = _one(part["rows"], pad="C3")
    assert row["ring"] == 1 and _near(row["at"], _world(90, *BGA["C3"]))
    vp = part["via_pattern"]
    assert vp["pads_with_via"] == 15 and vp["distinct_offsets"] == 2
    assert vp["offsets"] == [{"offset_mm": [0.25, 0.25], "count": 14},
                             {"offset_mm": [-0.25, 0.25], "count": 1}]
    assert vp["modal_share"] == pytest.approx(14 / 15, abs=0.001)
    assert vp["modal_share_mirrored"] == 1.0


# --- 5. signal copper on plane layers -------------------------------------------

def _planes(tmp_path, build, **kw):
    c = Copper(_emitted("qfn", 0, layers=4))
    build(c)
    res = report_board_craft(c.write(tmp_path), sections=["plane_signal"], **kw)
    return res, res["plane_signal"]


def test_plane_signal_clean_board_is_silent(tmp_path):
    res, ps = _planes(tmp_path, lambda c: c.zone("GND", "In1.Cu").seg("SIG", (5, 5), (15, 5))
                      .seg("GND", (5, 8), (9, 8), layer="In1.Cu"))
    assert ps["rows"] == [] and res["counts"]["signal_segments_on_planes"] == 0
    plane = _one(ps["planes"])
    assert (plane["layer"], plane["nets"], plane["declared"], plane["inner"]) \
        == ("In1.Cu", ["GND"], True, True)
    assert plane["cover"] == pytest.approx(0.95, abs=0.01) and plane["own_net_segments"] == 1
    assert res["counts"]["plane_layers"] == 1


def test_plane_signal_flags_the_foreign_track(tmp_path):
    res, ps = _planes(tmp_path, lambda c: c.zone("GND", "In1.Cu")
                      .seg("SIG", (5, 5), (15, 5), layer="In1.Cu").seg("SIG", (15, 5), (15, 9)))
    assert ps["rows"] == [{"net": "SIG", "layer": "In1.Cu", "start": [5.0, 5.0],
                           "end": [15.0, 5.0], "length_mm": 10.0, "arc": False,
                           "plane_nets": ["GND"]}]
    assert ps["counts"] == {"plane_layers": 1, "segments": 1, "length_mm": 10.0, "nets": 1}
    assert _one(ps["planes"])["foreign_segments"] == 1
    assert res["counts"]["signal_segments_on_planes"] == 1


def test_plane_signal_how_a_layer_becomes_a_plane(tmp_path):
    def build(c):
        c.zone("GND", "B.Cu").zone("+3V3", "In2.Cu", rect=(2, 2, 12, 12))
        c.seg("SIG", (5, 5), (9, 5), layer="B.Cu").seg("SIG", (5, 6), (9, 6), layer="In2.Cu")
        c.seg("SIG", (5, 7), (9, 7), layer="In1.Cu")
    _res, ps = _planes(tmp_path, build)
    by = {p["layer"]: p for p in ps["planes"]}
    assert ps["rows"] == [] and set(by) == {"In2.Cu", "B.Cu"}       # In1.Cu has no zone
    assert by["B.Cu"]["declared"] is False and "outer-layer pour" in by["B.Cu"]["why"]
    assert by["B.Cu"]["foreign_segments"] == 1                      # counted, not listed
    assert by["In2.Cu"]["declared"] is False and by["In2.Cu"]["cover"] < 0.1
    _res, ps = _planes(tmp_path, build, include_outer_pours=True)
    assert [(r["layer"], r["start"]) for r in ps["rows"]] == [("B.Cu", [5.0, 5.0])]
    _res, ps = _planes(tmp_path, build, plane_layers=["In1.Cu", "In2.Cu"])
    assert [(r["layer"], r["plane_nets"]) for r in ps["rows"]] \
        == [("In1.Cu", []), ("In2.Cu", ["+3V3"])]
    _res, ps = _planes(tmp_path, build, plane_min_cover=0.05)
    assert [r["layer"] for r in ps["rows"]] == ["In2.Cu"]


# --- the whole report ------------------------------------------------------------

def test_clean_board_every_ruler_is_silent(tmp_path):
    """One board, all five rulers, nothing to report."""
    pin, cap = _world(0, *QFN["1"]), (C1_AT[0] - C_PAD_DX, C1_AT[1])
    sig, r1 = _world(0, *QFN["5"]), (8 - C_PAD_DX, 26.0)
    c = Copper(_emitted("qfn", 0, layers=4)).zone("GND", "In1.Cu")
    c.path("+3V3", pin, (pin[0] - 1.0, pin[1]), (pin[0] - 2.0, pin[1] - 1.0), (pin[0] - 2.0, 15.0),
           (pin[0] - 1.0, 14.0), cap)
    c.path("SIG", sig, (sig[0], sig[1] + 2.0), (sig[0] - 2.65, r1[1]), r1)
    res = report_board_craft(c.via("GND", U1_AT).write(tmp_path))      # the EP's own via
    assert res["ok"] and res["routed"] and list(res["blind_spots"]) == list(SECTIONS)
    assert res["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    counts = res["counts"]
    for key in ("power_pins_without_cap", "decaps_on_other_side", "corners_90", "corners_acute",
                "off_angle_segments", "vias_foreign_under_parts", "pads_not_escaped",
                "signal_segments_on_planes", "copper_without_net", "arcs"):
        assert counts[key] == 0, key
    assert res["track_angles"]["corners"] == [] and res["plane_signal"]["rows"] == []
    assert res["track_angles"]["board"]["bends_45"] == 6
    assert _one(res["vias"]["per_footprint"])["own_net_in_pad"] == 1
    assert _one(res["decoupling"]["rows"])["path"]["vias"] == 0
    assert all(s["heuristic"] for s in (res[k] for k in SECTIONS))
    json.dumps(res)


def test_sections_max_rows_and_bad_input(tmp_path):
    c = Copper(_emitted("qfn", 0))
    for k in range(6):
        c.via("AUX", (5 + k, 5))
    pcb = c.write(tmp_path)
    res = report_board_craft(pcb, sections=["vias"], max_rows=4)
    assert set(SECTIONS) & set(res) == {"vias"} and len(res["vias"]["rows"]) == 4
    assert res["truncated"] == {"vias.rows": 6} and res["counts"]["vias"] == 6
    assert "truncated" not in report_board_craft(pcb, sections=["vias"])
    bad = report_board_craft(pcb, sections=["vias", "nope"])
    assert bad["ok"] is False and "nope" in bad["reason"]
    gone = report_board_craft(tmp_path / "missing.kicad_pcb")
    assert gone["ok"] is False and "no such board" in gone["reason"]


# --- real routed boards ---------------------------------------------------------

DAQ = REPO / "experiments" / "authoring_ab_1792" / "runs_r7" / "daq_node" / "E_fable"


def test_not_escaped_pads_are_the_pads_kicad_calls_unconnected():
    """Round-7 daq_node (KiCad 10's own save, name-only nets): the board's
    recorded DRC lists two unconnected items, both at U1."""
    drc = json.loads((DAQ / "drc.json").read_text())
    want = set()
    for item in drc["unconnected_items"]:
        for part in item["items"]:
            m = re.search(r"Pad (\S+) \[[^\]]*\] of U1\b", part["description"])
            if m:
                want.add(m.group(1))
    assert want == {"21", "36"}
    res = report_board_craft(DAQ / "daq_node.kicad_pcb")
    u1 = _one(res["escape"]["parts"], ref="U1")
    assert set(u1["not_escaped"]) == want and res["counts"]["pads_not_escaped"] == 2
    assert res["counts"]["segments"] == 891 and res["counts"]["vias"] == 127
    assert res["plane_signal"]["counts"] == {"plane_layers": 1, "segments": 0, "length_mm": 0.0,
                                             "nets": 0}


def test_solar_charger_hand_routed_board():
    """The 115-part testbed: pin types present, parts on both sides, four layers."""
    res = report_board_craft(REPO / "solar_charger" / "solar_charger.kicad_pcb")
    assert res["ok"] and res["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    # SR-2618: MCU_LPUART_RX re-routed inside U1's pad ring, 4 -> 10 segments.
    # SR-2751: RX re-laid south of TX (10 -> 3), the +3V0 In2.Cu spur (2 segs,
    # its via and B.Cu stub) replaced by 3 B.Cu segments: 1194 -> 1187, 267 -> 266.
    assert (res["counts"]["segments"], res["counts"]["vias"]) == (1187, 266)
    assert res["counts"]["off_angle_segments"] == 0 and res["counts"]["corners_acute"] == 0
    rows = res["decoupling"]["rows"]
    u1 = _one(rows, ref="U1", pad="1")                  # STM32 VBAT, C39 beside it on the back
    assert (u1["why_power"], u1["pin_name"], u1["cap"], u1["same_side"]) \
        == ("pintype", "VBAT", "C39", True)
    assert u1["dist_mm"] == pytest.approx(1.889, abs=0.002) and u1["path"]["vias"] == 0
    u8 = _one(rows, ref="U8", pad="5")                  # front-side part, capacitor on the back
    assert (u8["cap"], u8["same_side"], u8["path"]["vias"]) == ("C36", False, 2)
    planes = {p["layer"]: p for p in res["plane_signal"]["planes"]}
    assert planes["In1.Cu"]["declared"] and planes["In1.Cu"]["nets"] == ["GND"]
    assert planes["In1.Cu"]["foreign_segments"] == 181
    assert not planes["F.Cu"]["declared"] and not planes["B.Cu"]["declared"]


# --- the MCP seam -----------------------------------------------------------------

def _call(name, args):
    import kicad_mcp.server as server
    return asyncio.run(server.mcp._tool_manager.call_tool(name, args))


def test_mcp_seam_returns_the_library_result(tmp_path):
    pcb = _qfn_escape(90, with_sig=False).write(tmp_path)
    res = _call("report_board_craft", {"pcb_path": str(pcb)})
    assert res == report_board_craft(pcb)
    assert res["escape"]["parts"][0]["not_escaped"] == ["5"]
    json.dumps(res)
    res = _call("report_board_craft", {"pcb_path": str(pcb), "sections": ["vias"],
                                       "max_rows": 1, "fine_pitch_mm": 0.4})
    assert res == report_board_craft(pcb, sections=["vias"], max_rows=1, fine_pitch_mm=0.4)


def test_mcp_seam_unreadable_board_is_not_ok(tmp_path):
    res = _call("report_board_craft", {"pcb_path": str(tmp_path / "nope.kicad_pcb")})
    assert res["ok"] is False and res["reason"]
    empty = tmp_path / "e.kicad_pcb"
    empty.write_text('(kicad_pcb (version 20241229) (generator "t"))')
    res = _call("report_board_craft", {"pcb_path": str(empty)})
    assert res["ok"] is False and "nothing to check" in res["reason"]


def test_tool_is_registered_grouped_and_its_description_fits():
    import kicad_mcp.server as server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["report_board_craft"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    assert set(tool.inputSchema["properties"]) == {
        "pcb_path", "sections", "ic_min_pads", "fine_pitch_mm", "escape_min_pads",
        "angle_tol_deg", "plane_min_cover", "plane_layers", "include_outer_pours", "max_rows"}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "report_board_craft" in {t for g in groups.values() for t in g["tools"]}
