"""#153 — the root page of a build with hierarchical nets.

Every sheet pin used to sit on the RIGHT edge of its box, so two sheets that
share a net never faced each other: the wire left one right edge, went round
the other box and came back to its right edge, and two such nets crossed
(``sensor_node``: SCL over SDA at (118.11, 22.86), reported by the build as an
``inter_net_wire_crossing``). The SR-1997 name flag sat on the first sheet pin,
over the wire's end.

``root_wires`` now picks the edge each pin sits on. These tests hold it to:

* geometry, on plans alone — orthogonal wires, none through a box, every pin
  of a net on one connected set of wires, no two nets touching, a junction at
  every tee, each flag clear of wires and boxes;
* the two- and three-sheet builds of the issue — facing pins, straight wires,
  no crossing, no wire outside the boxes' bounding box by more than one lane,
  and the flag off the sheet pins;
* the names: KiCad still calls a hierarchical net by its bare name, the one
  the board carries (``netlist_partition.renamed == []``).

The flag itself stays. The issue asks for a root with no ``global_label`` on
a net that has sheet pins; KiCad then names the net by sheet path
(``/sheet_a/SIG_AB`` — ``test_net_names_1974`` measures it) and every pad of
it is a ``net_conflict`` against the board.
:func:`test_no_root_flag_means_a_sheet_path_name` keeps that measurement next
to the claim.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import pytest
from silkroute.schematic.authoring.sch import root_layout, root_wires

from kicad_mcp.authoring import build_project
from kicad_mcp.cli import KiCadCli

_DATA = Path(__file__).parent / "data" / "hier_153"
B = "bidirectional"

_needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _subs(*sheets) -> list[dict]:
    return [{"name": name, "part_count": 4, "pins": sorted((n, B) for n in nets),
             "spec_order": i} for i, (name, nets) in enumerate(sheets)]


PLANS = {
    "two": _subs(("a", "XYZ"), ("b", "XYZ")),
    "three": _subs(("power", ""), ("mcu", ["SCL", "SDA"]), ("sensor", ["SCL", "SDA"])),
    "between": _subs(("mcu", ["SCL", "SDA"]), ("power", ""), ("sensor", ["SCL", "SDA"])),
    "star": _subs(("power", ""), ("mcu", ["SCL", "SDA", "TX", "RX"]),
                  ("sensor", ["SCL", "SDA"]), ("comms", ["TX", "RX"])),
    "five": _subs(("s1", "A"), ("s2", "AB"), ("s3", "BC"), ("s4", "C"), ("s5", "A")),
    "ring": _subs(*((f"s{i}", ["BUS", f"N{i}", f"N{(i + 1) % 7}"]) for i in range(7))),
}
#: Plans a reader should get with no crossing at all. ``ring`` (seven sheets
#: in a ring plus a bus through all of them) is the stress case: legal, not pretty.
CLEAN = ("two", "three", "between", "star", "five")


def _plan(name: str) -> dict:
    return root_wires.plan_root_wires(
        root_layout.order_sub_sheets(copy.deepcopy(PLANS[name])), flags=True)


def _boxes(plan: dict) -> list[tuple[float, float, float, float]]:
    return [tuple(round(v, 4) for v in (b["at"][0], b["at"][1], b["at"][0] + b["box_w"],
                                        b["at"][1] + b["box_h"]))
            for b in plan["layout"]["boxes"]]


def _through(seg, box) -> bool:
    """Does ``seg`` enter the interior of ``box``?"""
    (x1, y1), (x2, y2) = seg
    bx1, by1, bx2, by2 = box
    return (min(x1, x2) < bx2 and max(x1, x2) > bx1
            and min(y1, y2) < by2 and max(y1, y2) > by1)


def _touches(p, seg) -> bool:
    (x1, y1), (x2, y2) = seg
    return min(x1, x2) <= p[0] <= max(x1, x2) and min(y1, y2) <= p[1] <= max(y1, y2)


@pytest.mark.parametrize("name", sorted(PLANS))
def test_root_wires_are_legal(name):
    """Orthogonal, outside every box, one connected set per net that reaches
    each of its pins, a junction at every tee, and no end of one net's wire on
    another net's wire (a crossing away from both ends is not a connection)."""
    plan = _plan(name)
    boxes = _boxes(plan)
    for net, segs in plan["wires"].items():
        assert segs, net
        assert all(a[0] == b[0] or a[1] == b[1] for a, b in segs), (net, segs)
        assert all(a != b for a, b in segs)
        assert not [(s, bx) for s in segs for bx in boxes if _through(s, bx)], net
        # Connected: flood the wires from one end and reach every pin.
        ends: dict = {}
        for a, b in segs:
            ends.setdefault(a, set()).add(b)
            ends.setdefault(b, set()).add(a)
        seen, todo = set(), [segs[0][0]]
        while todo:
            p = todo.pop()
            if p not in seen:
                seen.add(p)
                todo.extend(ends[p])
        assert seen == set(ends), f"{net}: wires in more than one piece"
        pins = [at for sheet in plan["pins"].values() for n, (_side, at) in sheet.items()
                if n == net]
        assert len(pins) >= 2 and set(pins) <= seen, (net, pins)
        # No wire of the net ends inside another of its wires (an uncut tee).
        assert not [(p, s) for p in ends for s in segs if p not in s and _touches(p, s)], net
        assert set(plan["junctions"][net]) == {p for p, q in ends.items() if len(q) >= 3}
        for other, osegs in plan["wires"].items():
            if other != net:
                assert not [(p, s) for p in ends for s in osegs if _touches(p, s)], (net, other)


@pytest.mark.parametrize("name", CLEAN)
def test_root_wires_do_not_cross(name):
    plan = _plan(name)
    assert plan["crossings"] == []
    assert root_wires.crossings(plan["wires"]) == []     # flag stubs included


def test_crossings_are_counted_where_they_cannot_be_avoided():
    """The control for the test above: the detector does see a crossing."""
    plan = _plan("ring")
    assert plan["crossings"]
    for c in plan["crossings"]:
        assert len(set(c["nets"])) == 2


@pytest.mark.parametrize("name", ["two", "three", "between", "star"])
def test_sheets_that_share_a_net_face_each_other(name):
    """Up to four sheets sit in one row, the two pins of a net on facing
    edges at one height: every wire between them is a single straight run
    (cut only where its name flag hangs)."""
    plan = _plan(name)
    assert {b["row"] for b in plan["layout"]["boxes"]} == {0}
    for net in plan["wires"]:
        sides = sorted(side for sheet in plan["pins"].values()
                       for n, (side, _at) in sheet.items() if n == net)
        assert sides == ["left", "right"], (net, sides)
        ys = {at[1] for sheet in plan["pins"].values()
              for n, (_side, at) in sheet.items() if n == net}
        assert len(ys) == 1
        runs = [s for s in plan["wires"][net] if s[0][1] == s[1][1]]
        assert all(s[0][1] in ys for s in runs)
        drop = [s for s in plan["wires"][net] if s[0][0] == s[1][0]]
        assert len(drop) == 1
        assert abs(drop[0][0][1] - drop[0][1][1]) == pytest.approx(root_wires.FLAG_DROP)


def test_boxes_are_reordered_only_to_shorten_wires():
    """``mcu | power | sensor`` would carry SCL / SDA over the power box; the
    planner draws ``mcu | sensor | power``. An order that is already the
    shortest stays the author's."""
    plan = _plan("between")
    assert [b["name"] for b in plan["layout"]["boxes"]] == ["mcu", "sensor", "power"]
    assert plan["reordered"] is True
    plan = _plan("three")
    assert [b["name"] for b in plan["layout"]["boxes"]] == ["power", "mcu", "sensor"]
    assert plan["reordered"] is False


def test_split_pages_stay_together_when_boxes_are_reordered():
    subs = _subs(("mcu_p1", "A"), ("mcu_p2", ""), ("io", ""), ("radio", "A"))
    plan = root_wires.plan_root_wires(root_layout.order_sub_sheets(subs))
    names = [b["name"] for b in plan["layout"]["boxes"]]
    assert abs(names.index("mcu_p1") - names.index("mcu_p2")) == 1
    assert names.index("mcu_p1") < names.index("mcu_p2")
    assert plan["crossings"] == []


@pytest.mark.parametrize("name", sorted(PLANS))
def test_name_flags_hang_clear_of_wires_and_boxes(name):
    """A hung flag sits at the end of a stub of its own, 2.54 mm off its wire;
    nothing else — wire or box — reaches into the room it takes. Only ``ring``
    has a net with no such room, and says so."""
    plan = _plan(name)
    boxes = _boxes(plan)
    unhung = sorted(n for n, f in plan["flags"].items() if not f["hung"])
    assert unhung == (["N0"] if name == "ring" else [])
    assert set(plan["flags"]) == set(plan["wires"])
    for net, flag in plan["flags"].items():
        if not flag["hung"]:
            continue
        x, y = flag["at"]
        (stub,) = [s for s in plan["wires"][net] if flag["at"] in s and s[0][0] == s[1][0]]
        assert abs(stub[0][1] - stub[1][1]) == pytest.approx(root_wires.FLAG_DROP)
        body = (x, y - root_wires.FLAG_HEIGHT / 2,
                x + root_wires.flag_length(net), y + root_wires.FLAG_HEIGHT / 2)
        pins = {at for sheet in plan["pins"].values() for (_side, at) in sheet.values()}
        assert not [p for p in pins if _touches(p, ((body[0], body[1]), (body[2], body[3])))]
        assert not [bx for bx in boxes if _through(((body[0], body[1]), (body[2], body[3])), bx)]
        for other, segs in plan["wires"].items():
            hit = [s for s in segs if s != stub
                   and _through(s, (body[0] - 0.01, body[1], body[2], body[3]))]
            assert not hit, (net, other, hit)


def test_a_root_without_hierarchical_pins_is_planned_as_before():
    """``plan_root_layout`` alone, defaults untouched: two columns for four
    sheets, the 12.7 mm gutter, the boxes at the page margin."""
    subs = [{"name": f"s{i}", "part_count": 4, "pins": []} for i in range(4)]
    lay = root_layout.plan_root_layout(subs)
    assert lay["columns"] == 2 and lay["paper"] == "A4"
    assert [b["at"] for b in lay["boxes"]] == [
        (20.32, 20.32), (73.66, 20.32), (20.32, 58.42), (73.66, 58.42)]


# --- the builds ---------------------------------------------------------------

def _resistor_sheets(sheets: dict[str, list[str]], nets: list[tuple[str, list[str]]]) -> dict:
    """One resistor per (sheet, net) end; each hierarchical net ties one pin
    per sheet it names, every other pin goes to GND."""
    parts, net_nodes, gnd = [], {name: [] for name, _ in nets}, []
    n = 0
    for name, members in nets:
        for sheet in members:
            n += 1
            parts.append({"ref": f"R{n}", "value": "10k", "footprint": "0603",
                          "sheet": sheet, "at_mm": [100 + 10 * n, 50]})
            net_nodes[name].append([f"R{n}", "1"])
            gnd.append([f"R{n}", "2"])
    order = {s: i for i, s in enumerate(sheets)}
    parts.sort(key=lambda p: order[p["sheet"]])
    return {"parts": parts,
            "nets": [{"name": "GND", "nodes": gnd},
                     *({"name": name, "nodes": nodes, "net_style": "hierarchical"}
                       for name, nodes in net_nodes.items())]}


TWO_SHEETS = _resistor_sheets(
    {"a": [], "b": []}, [("SIG_X", ["a", "b"]), ("SIG_Y", ["a", "b"]), ("SIG_Z", ["a", "b"])])
THREE_SHEETS = _resistor_sheets(
    {"first": [], "second": [], "third": []},
    [("SCL", ["second", "third"]), ("SDA", ["second", "third"]), ("IRQ", ["first", "second"])])

_WIRE = re.compile(r"\(wire\n\t\t\(pts \(xy ([\d.-]+) ([\d.-]+)\) \(xy ([\d.-]+) ([\d.-]+)\)\)")
_SHEET = re.compile(r"\(sheet\n\t\t\(at ([\d.]+) ([\d.]+)\)\n\t\t\(size ([\d.]+) ([\d.]+)\)")
_PIN = re.compile(r'\(pin "([^"]+)" (\w+)\n\t\t\t\(at ([\d.-]+) ([\d.-]+) (\d+)\)')
_FLAG = re.compile(r'\(global_label "([^"]+)"\n\t\t\(shape (\w+)\)\n\t\t\(at ([\d.-]+) ([\d.-]+) ')


def _read_root(path: Path) -> dict:
    text = path.read_text()
    return {
        "wires": [((float(a), float(b)), (float(c), float(d)))
                  for a, b, c, d in _WIRE.findall(text)],
        "boxes": [(float(x), float(y), float(x) + float(w), float(y) + float(h))
                  for x, y, w, h in _SHEET.findall(text)],
        "pins": [(n, shape, (float(x), float(y)), int(rot))
                 for n, shape, x, y, rot in _PIN.findall(text)],
        "flags": {n: (float(x), float(y)) for n, _s, x, y in _FLAG.findall(text)},
    }


def _file_crossings(wires) -> list:
    """Crossings read off the FILE, with no net names: a vertical and a
    horizontal wire that meet away from the ends of both."""
    out = []
    for v in wires:
        for h in wires:
            if v[0][0] != v[1][0] or h[0][1] != h[1][1]:
                continue
            x, y = v[0][0], h[0][1]
            if (min(h[0][0], h[1][0]) < x < max(h[0][0], h[1][0])
                    and min(v[0][1], v[1][1]) < y < max(v[0][1], v[1][1])):
                out.append((x, y))
    return out


def _erc(sch: Path, tmp: Path) -> dict[str, list[str]]:
    r = KiCadCli().erc(sch, report_path=tmp / "root.erc.json")
    out: dict[str, list[str]] = {"error": [], "warning": []}
    for sheet in (r.report or {}).get("sheets", []):
        for v in sheet.get("violations", []):
            out.setdefault(v["severity"], []).append(v["type"])
    return out


def _check_built_root(res: dict, tmp: Path, nets: dict[str, int]) -> dict:
    """The issue's "done when", on an emitted root."""
    root = _read_root(Path(res["files"]["sch"]))
    # Facing pins: each two-sheet net has one pin on a right edge (angle 0) and
    # one on a left edge (180), at one height.
    for net, count in nets.items():
        pins = [p for p in root["pins"] if p[0] == net]
        assert len(pins) == count == 2
        assert sorted(p[3] for p in pins) == [0, 180], (net, pins)
        assert len({p[2][1] for p in pins}) == 1, (net, pins)
    # Zero crossings: the planner's own count, and the file's.
    assert res["root_sheet"]["wire_crossings"] == []
    assert _file_crossings(root["wires"]) == []
    root_name = Path(res["files"]["sch"]).name
    for report in ("lethal_visual_short", "wire_across_flags"):
        items = res.get(report, {}).get("items", [])
        assert not [i for i in items if i["sheet"] == root_name], report
    # No wire outside the boxes' bounding box by more than one lane.
    x1 = min(b[0] for b in root["boxes"]) - root_layout.LANE_PITCH
    y1 = min(b[1] for b in root["boxes"]) - root_layout.LANE_PITCH
    x2 = max(b[2] for b in root["boxes"]) + root_layout.LANE_PITCH
    y2 = max(b[3] for b in root["boxes"]) + root_layout.LANE_PITCH
    for seg in root["wires"]:
        for (x, y) in seg:
            assert x1 <= x <= x2 and y1 <= y <= y2, seg
        assert not [b for b in root["boxes"] if _through(seg, b)]
    # The name flag: one per net, on the end of its own stub — never on a
    # sheet pin, never where a wire of another net runs.
    assert set(root["flags"]) == set(nets)
    assert res["root_sheet"]["flags_on_wire"] == []
    pin_points = {p[2] for p in root["pins"]}
    for net, at in root["flags"].items():
        assert at not in pin_points
        ends_here = [s for s in root["wires"] if at in s]
        assert len(ends_here) == 1 and ends_here[0][0][0] == ends_here[0][1][0], (net, ends_here)
    # Names: KiCad's netlist of the schematic agrees with the board.
    rep = res["netlist_partition"]
    assert rep["checked"] is True and rep["names_checked"] is True
    assert rep["ok"] is True and rep["renamed"] == [] and rep["merged"] == []
    assert rep.get("split", []) == []
    erc = _erc(Path(res["files"]["sch"]), tmp)
    assert erc["error"] == [], erc
    assert set(erc["warning"]) <= {"isolated_pin_label"}, erc
    return root


@_needs_cli
def test_two_sheet_root_faces_its_pins(tmp_path):
    res = build_project(copy.deepcopy(TWO_SHEETS), tmp_path, project_name="two",
                        preserve_edits=False)
    root = _check_built_root(res, tmp_path, {"SIG_X": 2, "SIG_Y": 2, "SIG_Z": 2})
    assert len(root["boxes"]) == 2 and len({b[1] for b in root["boxes"]}) == 1
    assert res["root_sheet"]["order"] == ["a", "b"] and res["root_sheet"]["reordered"] is False


@_needs_cli
def test_three_sheet_root_faces_its_pins(tmp_path):
    """``second`` shares IRQ with ``first`` and SCL / SDA with ``third``: its
    IRQ pin sits on its left edge, the other two on its right."""
    res = build_project(copy.deepcopy(THREE_SHEETS), tmp_path, project_name="three",
                        preserve_edits=False)
    root = _check_built_root(res, tmp_path, {"IRQ": 2, "SCL": 2, "SDA": 2})
    assert len(root["boxes"]) == 3 and len({b[1] for b in root["boxes"]}) == 1
    assert res["root_sheet"]["order"] == ["first", "second", "third"]
    text = Path(res["files"]["sch"]).read_text()
    second = text[text.index('"Sheetname" "second"'):text.index('"Sheetname" "third"')]
    angles = {n: int(rot) for n, _s, _x, _y, rot in _PIN.findall(second)}
    assert angles == {"IRQ": 180, "SCL": 0, "SDA": 0}


@_needs_cli
def test_no_root_flag_means_a_sheet_path_name(tmp_path):
    """Why the flag is still drawn. Without it (``bare_sheet_local_net_names=
    False`` is the knob that leaves it out) the root has the same facing pins
    and straight wires and no ``global_label`` at all — and KiCad names every
    hierarchical net by sheet path, which the board does not."""
    res = build_project(copy.deepcopy(TWO_SHEETS), tmp_path, project_name="two",
                        preserve_edits=False, bare_sheet_local_net_names=False)
    root = _read_root(Path(res["files"]["sch"]))
    assert root["flags"] == {} and len(root["wires"]) == 3
    assert all(a[1] == b[1] for a, b in root["wires"])
    assert _file_crossings(root["wires"]) == []
    rep = res["netlist_partition"]
    assert rep["ok"] is False
    renamed = {r["board_net"]: r["schematic_net"] for r in rep["renamed"]}
    assert {"SIG_X", "SIG_Y", "SIG_Z"} <= set(renamed)
    assert all(renamed[n].startswith("/") and renamed[n].endswith("/" + n)
               for n in ("SIG_X", "SIG_Y", "SIG_Z")), renamed


@pytest.mark.slow
@_needs_cli
def test_sensor_node_root_has_no_crossing(tmp_path):
    """The build the issue was found on: 17 parts on power / mcu / sensor, SDA
    and SCL hierarchical. On ``main`` the root reported an
    ``inter_net_wire_crossing`` at (118.11, 22.86) and ``SCL`` over the ``SDA``
    flag. ``slow``: three sch_gd sub-sheets, minutes on a loaded box."""
    spec = json.loads((_DATA / "sensor_node.spec.json").read_text())
    res = build_project(spec, tmp_path, project_name="sensor_node", preserve_edits=False)
    _check_built_root(res, tmp_path, {"SCL": 2, "SDA": 2})
    assert res["root_sheet"]["order"] == ["power", "mcu", "sensor"]
