"""#873 — the four board queries answer from a ``.kicad_pcb`` with no KiCad.

``describe_net``, ``board_summary``, ``find_footprints`` and ``describe_region`` read the
board open in KiCad only, so an agent without it wrote a parser of its own. Two boards of
odd cases are compared with what KiCad 10.0.9 answered with the same file open
(``tests/util/board_questions_873.py`` says how that was recorded).
"""
from __future__ import annotations

import hashlib
import json
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core import board_layers, file_queries, ipc, queries

from tests.util import board_questions_873 as asked

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "file_queries_873"
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"


@pytest.fixture(autouse=True)
def no_kicad(monkeypatch):
    """No ``kipy`` and no open board: a file answer may need neither."""
    monkeypatch.setitem(sys.modules, "kipy", None)


# --- against KiCad ---------------------------------------------------------------------


def _has_identity(item) -> bool:
    """A footprint, or a copper item; not a layer row, whose id is no item's."""
    return isinstance(item, dict) and ("reference" in item or isinstance(item.get("id"), str))


def _by_id(items: list[dict]) -> dict:
    return {i.get("id") or i["reference"]: i for i in items}


def _differences(live, file, path="") -> list[str]:
    if isinstance(live, dict) and isinstance(file, dict):
        return [d for k in sorted(live.keys() | file.keys()) if k != "source"
                for d in _differences(live.get(k, "absent"), file.get(k, "absent"), f"{path}.{k}")]
    if isinstance(live, list) and isinstance(file, list):
        if any(map(_has_identity, live + file)):
            return _differences(_by_id(live), _by_id(file), path)
        if len(live) != len(file):
            return [f"{path}: {live} != {file}"]
        return [d for i, (a, b) in enumerate(zip(live, file, strict=True))
                for d in _differences(a, b, f"{path}[{i}]")]
    if isinstance(live, float) or isinstance(file, float):
        # KiCad boxes an arc and a curve by its own polyline, up to 2 um off the true one.
        return [] if live == pytest.approx(file, abs=2e-3 if "bbox" in path else 1e-6) else [
            f"{path}: {live} != {file}"]
    return [] if live == file else [f"{path}: {live} != {file}"]


def _set_aside(board: str, live: dict[str, dict], file: dict[str, dict]) -> None:
    """Check the differences LIMITATIONS.md names, then take them out of both."""
    for a, b in zip(live["summary"]["stackup"], file["summary"]["stackup"], strict=False):
        if b["type_name"] == "dielectric":
            assert (a.pop("layer_name"), a["layer_id"]) == ("undefined", 1)
            assert b.pop("layer_name").startswith("dielectric ")
            b.pop("material_name", None)
    if board == "odd_poses":
        rows = live["summary"]["stackup"], file["summary"]["stackup"]
        # 0.1 mm of FR4 and a sublayer of 0.2 mm
        assert [r[4].pop("thickness") for r in rows] == [100_000, 300_000]
        for name, answer in live.items():        # J1 holds texts only
            for side in (answer, file[name]):
                for fp in side.get("footprints", ()):
                    if fp["reference"] == "J1":
                        fp.pop("bbox_mm")
    else:
        assert file["summary"].pop("stackup_note") and file["summary"].pop("stackup") == []
        live["summary"].pop("stackup")
        # The outline's curve bulges to y = -150; kipy boxes a curve by its two ends.
        for side, top in ((live, -50), (file, -150)):
            assert side["summary"].pop("outline_mm") == {
                "x_mm": -10, "y_mm": top, "w_mm": 200, "h_mm": 150 - top}
        for name, answer in live.items():        # A18: a chamfered corner is boxed whole
            for side in (answer, file[name]):
                for fp in side.get("footprints", ()):
                    if fp["reference"] == "A18":
                        fp.pop("bbox_mm")
    for net in ("net SIG", "net GND"):           # KiCad leaves a net's unfilled zones out
        # Newer than the recorded answers; test_copper_pieces_989 holds it against KiCad.
        assert file[net].pop("copper_pieces").keys() >= {"count", "pieces", "not_decided"}
        filled = _by_id(live[net]["zones"])
        extra = [z for z in file[net]["zones"] if z["id"] not in filled]
        file[net]["zones"] = [z for z in file[net]["zones"] if z["id"] in filled]
        file[net]["counts"]["zones"] -= len(extra)


@pytest.mark.parametrize("board", ["odd_poses", "odd_items"])
def test_a_file_answers_what_kicad_answers(board):
    live = json.loads((FIXTURES / f"{board}.kicad.json").read_text())
    file = asked.ask(FIXTURES / f"{board}.kicad_pcb")
    assert live.keys() == file.keys()
    assert {a["source"] for a in file.values()} == {"file"}
    assert {a["source"] for a in live.values()} == {"live"}
    _set_aside(board, live, file)
    assert [d for q in live for d in _differences(live[q], file[q], q)] == []


def test_a_zones_layers_and_net_are_kicads():
    """Layers off the copper, wildcards, a layer the board has not, KiCad's order; and a
    zone with no copper layer, whose net KiCad drops."""
    live = json.loads((FIXTURES / "odd_zones.kicad.json").read_text())
    file = asked.ask(FIXTURES / "odd_zones.kicad_pcb")
    everywhere = "region (-500, -500, 2000, 2000)"
    assert len(live[everywhere]["zones"]) == 11
    assert _by_id(live[everywhere]["zones"]) == _by_id(file[everywhere]["zones"])
    assert live["net SIG"]["zones"] == file["net SIG"]["zones"] != []
    # KiCad leaves a net's unfilled zones out; the one with no copper is on no net.
    assert {z["name"] for z in file["net GND"]["zones"]} == {
        "z1", "z2", "z3", "z4", "z5", "z6", "z9 layers off"}


def test_the_layer_table_is_kicads(monkeypatch):
    monkeypatch.undo()
    layers = pytest.importorskip("kipy.board_types").BoardLayer
    theirs = {n: layers.Value(n) for n in layers.keys()}  # noqa: SIM118 - an enum wrapper
    named = {n: i for n, i in theirs.items() if i > 2}
    assert named == board_layers.LAYER_IDS


# --- one small board, by hand -----------------------------------------------------------


HEAD = ('(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (2 "B.Cu" signal) '
        '(25 "Edge.Cuts" user))\n(net 0 "") (net 1 "SIG") (net 2 "GND")\n')


def _board(tmp_path, *items: str, head: str = HEAD) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(head + "\n".join(items) + ")\n")
    return pcb


def _part(ref: str, at: str, pads: str, layer: str = "F.Cu") -> str:
    return (f'(footprint "t:x" (layer "{layer}") (uuid "{ref}") (at {at}) '
            f'(property "Reference" "{ref}") (property "Value" "10k") {pads})')


def _pad(net: str = '(net 1 "SIG")', at: str = "0 0", size: str = "4 1") -> str:
    return f'(pad "1" smd rect (at {at}) (size {size}) (layers "F.Cu") {net} (uuid "p"))'


def _zone(points: list[tuple], fill: list[tuple]) -> str:
    def pts(ring):
        return "(pts " + " ".join(f"(xy {x} {y})" for x, y in ring) + ")"
    return (f'(zone (net 2) (net_name "GND") (layer "F.Cu") (uuid "z") (polygon {pts(points)}) '
            f'(filled_polygon (layer "F.Cu") {pts(fill)}))')


def _square(a: float, b: float) -> list[tuple]:
    return [(a, a), (b, a), (b, b), (a, b)]


def test_a_region_inside_a_pour_finds_the_zone_and_a_gap_in_it_has_no_copper(tmp_path):
    pcb = _board(tmp_path, _zone(_square(0, 20), [(0, 0), (10, 0), (10, 20), (0, 20)]))
    inside, gap, off = (queries.describe_region(x, 9, 1, 1, pcb_path=pcb) for x in (4, 14, 30))
    assert [z["filled_layers_in_region"] for z in inside["zones"]] == [["BL_F_Cu"]]
    assert [z["filled_layers_in_region"] for z in gap["zones"]] == [[]]
    assert off["zones"] == [] and off["counts"]["zones"] == 0


@pytest.mark.parametrize("side", ["F.Cu", "B.Cu"])
@pytest.mark.parametrize(("part", "pad", "want"), [
    (90, "3 0", (8, 6.5, 4, 1)),    # a pad's angle in the file is the pad's on the board …
    (90, "3 0 90", (9.5, 5, 1, 4)),   # … and has its footprint's in it already
    (0, "3 0 90", (12.5, 8, 1, 4)),
])
def test_a_pad_is_turned_once(tmp_path, side, part, pad, want):
    """``want``: the pad's own box. The part's also holds 0.5 x 0.5 mm round (10, 10)."""
    pcb = _board(tmp_path, _part("R1", f"10 10 {part}", _pad(at=pad), side))
    x, y, w, h = want
    x0, y0, x1, y1 = min(x, 9.75), min(y, 9.75), max(x + w, 10.25), max(y + h, 10.25)
    (got,) = queries.find_footprints(pcb_path=pcb)["footprints"]
    assert got["bbox_mm"] == {"x": x0, "y": y0, "w": x1 - x0, "h": y1 - y0}
    (at,) = queries.describe_net("SIG", pcb_path=pcb)["pads"]
    assert at["position_mm"] == [x + w / 2, y + h / 2]


def test_net_metrics(tmp_path):
    pcb = _board(
        tmp_path,
        '(segment (start 0 0) (end 3 4) (width 0.2) (layer "F.Cu") (net 1) (uuid "a"))',
        '(segment (start 0 0) (end 2 0) (width 0.5) (layer "B.Cu") (net 1) (uuid "b"))',
        '(arc (start 0 0) (mid 1 1) (end 2 0) (width 0.3) (layer "F.Cu") (net 1) (uuid "c"))',
        '(via (at 0 0) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (uuid "v"))')
    got = queries.describe_net("SIG", pcb_path=pcb)
    assert got["metrics"] == {
        "track_length_mm": 10.1416,                                  # 5 + 2 + pi
        "track_length_by_layer_mm": {"BL_B_Cu": 2.0, "BL_F_Cu": 8.1416},
        "track_width_min_mm": 0.2, "track_width_max_mm": 0.5}
    assert (got["counts"]["vias"], got["counts"]["arcs"]) == (1, 1)
    bare = queries.describe_net("GND", pcb_path=pcb)
    assert bare["ok"] and bare["metrics"]["track_width_min_mm"] is None


def test_the_live_board_has_the_same_metrics(monkeypatch):
    class Track:
        id, net = SimpleNamespace(value="a"), SimpleNamespace(name="SIG")
        layer, width = 3, 200_000
        start, end = SimpleNamespace(x=0, y=0), SimpleNamespace(x=3_000_000, y=4_000_000)
    board = SimpleNamespace(get_nets=lambda: [SimpleNamespace(name="SIG")],
                            get_footprints=list, get_items_by_net=lambda _n: [Track()])
    monkeypatch.setattr(ipc, "_connect_board", lambda: (board, None))
    monkeypatch.setattr(ipc, "_layer_name", {3: "BL_F_Cu"}.get)
    got = queries.describe_net("SIG")
    assert got["source"] == "live"
    assert got["metrics"] == {
        "track_length_mm": 5.0, "track_length_by_layer_mm": {"BL_F_Cu": 5.0},
        "track_width_min_mm": 0.2, "track_width_max_mm": 0.2}


def test_net_zero_is_no_net(tmp_path):
    for net in ("(net 0)", '(net 0 "")', ""):
        pcb = _board(tmp_path, _part("R1", "1 1", _pad(net)))
        assert queries.board_summary(run_drc=False, pcb_path=pcb)["counts"]["nets"] == 3
        assert not queries.describe_net("0", pcb_path=pcb)["ok"]


def test_a_board_of_kicad_7_keeps_its_references(tmp_path):
    part = ('(footprint "t:x" (layer "F.Cu") (tstamp aa) (at 1 1) (fp_text reference "R7" (at 0 0) '
            '(layer "F.SilkS")) (fp_text value "1k" (at 0 0) (layer "F.Fab")))')
    pcb = _board(tmp_path, part, head=HEAD.replace("20241229", "20221018"))
    (got,) = queries.find_footprints(ref_prefix="R", pcb_path=pcb)["footprints"]
    assert (got["reference"], got["value"]) == ("R7", "1k")


# --- filters and refusals ----------------------------------------------------------------


@pytest.mark.parametrize(("layer", "refs"), [
    ("B.Cu", ["R2"]), ("BL_B_Cu", ["R2"]), ("F.Cu", ["R1"]), ("F.Mask", [])])
def test_layer_filter_takes_both_names(tmp_path, layer, refs):
    pcb = _board(tmp_path, _part("R1", "1 1", _pad()), _part("R2", "9 9", _pad(), "B.Cu"))
    got = queries.find_footprints(layer=layer, pcb_path=pcb)
    assert [f["reference"] for f in got["footprints"]] == refs


@pytest.mark.parametrize(("bad", "said"), [
    ({"layer": "Top"}, "unknown board layer 'Top'"),
    ({"in_rect_mm": [1, 2, 3]}, "in_rect_mm must be"),
    ({"in_rect_mm": []}, "in_rect_mm must be"),
    ({"in_rect_mm": [1, 2, 3, "x"]}, "in_rect_mm must be"),
    ({"fixed": True}, "requires constraints_path"),
    ({"on_net": "NOPE"}, "net 'NOPE' not found"),
])
def test_a_filter_that_is_none_is_refused_not_answered_empty(tmp_path, bad, said):
    pcb = _board(tmp_path, _part("R1", "1 1", _pad()))
    got = queries.find_footprints(**bad, pcb_path=pcb)
    assert (got["ok"], got["source"]) == (False, "file") and said in got["reason"]


QUESTIONS = {
    "find_footprints": queries.find_footprints,
    "describe_net": lambda **kw: queries.describe_net("SIG", **kw),
    "describe_region": lambda **kw: queries.describe_region(0, 0, 1, 1, **kw),
    "board_summary": queries.board_summary,
}
GOOD = HEAD + _part("R1", "1 1", _pad()) + ")"


@pytest.mark.parametrize("ask", QUESTIONS.values(), ids=QUESTIONS)
@pytest.mark.parametrize(("text", "said"), [
    ("", "is empty"),
    (GOOD + ")", "closes 1 bracket"),
    (GOOD[:GOOD.index("Reference") + 4], "cut off"),
    (GOOD.replace("kicad_pcb", "kicad_sch", 1), "is a KiCad schematic"),
    (GOOD.replace("20241229", "20171130"), "older than 6.0"),
    (None, "no such file"),
], ids=["empty", "extra bracket", "cut in a string", "schematic", "KiCad 5", "absent"])
def test_a_bad_file_is_refused_by_name(tmp_path, ask, text, said):
    pcb = tmp_path / "bad.kicad_pcb"
    if text is not None:
        pcb.write_text(text)
    got = ask(pcb_path=pcb)
    assert (got["ok"], got["source"]) == (False, "file")
    assert said in got["reason"] and "bad.kicad_pcb" in got["reason"]


@pytest.mark.parametrize("ask", [QUESTIONS["find_footprints"], QUESTIONS["describe_region"]])
def test_a_position_that_is_no_number_is_refused(tmp_path, ask):
    got = ask(pcb_path=_board(tmp_path, _part("R1", "one 1", _pad())))
    assert not got["ok"] and "b.kicad_pcb cannot be read" in got["reason"]


TRACK = '(segment (start 1 1) (end 5 1) (width 0.2) (layer "F.Cu") (net 1) (uuid "t"))'
VIA = '(via (at 5 1) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) (uuid "v"))'
EDGE = '(gr_line (start 0 0) (end 9 0) (layer "Edge.Cuts") (uuid "e"))'
POUR = _zone(_square(0, 9), _square(0, 9))


@pytest.mark.parametrize("ask", QUESTIONS.values(), ids=QUESTIONS)
@pytest.mark.parametrize(("item", "old", "new"), [
    (TRACK, "(start 1 1)", "(start one 1)"), (TRACK, "(end 5 1)", "(end 5)"),
    (TRACK, "(width 0.2)", "(width wide)"), (VIA, "(at 5 1)", '(at 5 "1")'),
    (VIA, "(size 0.6)", "(size)"), (EDGE, "(end 9 0)", "(end 9 x)"),
    (POUR, "(xy 9 0)", "(xy 9 O)"),
])
def test_a_number_that_is_none_is_refused_not_read_as_zero(tmp_path, ask, item, old, new):
    assert old in item
    assert ask(pcb_path=_board(tmp_path, _part("R1", "1 1", _pad()), item))["ok"]
    bad = _board(tmp_path, _part("R1", "1 1", _pad()), item.replace(old, new, 1))
    got = ask(pcb_path=bad)
    assert not got["ok"] and "is not in numbers" in got["reason"], got


ARC = '(arc (start 0 0) (mid 1 1) (end 2 0) (width 0.3) (layer "F.Cu") (net 1) (uuid "c"))'
HOLE = '(gr_circle (center 5 5) (end 6 5) (layer "Edge.Cuts") (uuid "h"))'
PART = _part("R1", "1 1", _pad())


@pytest.mark.parametrize("ask", QUESTIONS.values(), ids=QUESTIONS)
@pytest.mark.parametrize(("item", "gone"), [
    (TRACK, "(start 1 1)"), (TRACK, "(width 0.2)"), (ARC, "(mid 1 1)"),
    (VIA, "(at 5 1)"), (VIA, "(size 0.6)"),
    (PART, "(at 1 1)"), (PART, '(layer "F.Cu")'), (PART, "(at 0 0)"), (PART, "(size 4 1)"),
    (EDGE, "(end 9 0)"), (HOLE, "(center 5 5)")])
def test_a_missing_position_or_size_is_refused(tmp_path, ask, item, gone):
    assert gone in item
    got = ask(pcb_path=_board(tmp_path, item.replace(gone, "", 1)))
    assert not got["ok"] and f"has no {gone.split()[0]} " in got["reason"], got


def test_a_tuning_pattern_writes_its_ends_in_another_way(tmp_path):
    pattern = '(generated (uuid "g") (type tuning_pattern) (end (xy 5 1)) (origin (xy 1 1)))'
    pcb = _board(tmp_path, TRACK, pattern)
    assert queries.describe_net("SIG", pcb_path=pcb)["metrics"]["track_length_mm"] == 4


@pytest.mark.parametrize("ask", QUESTIONS.values(), ids=QUESTIONS)
def test_a_pad_needs_two_sizes(tmp_path, ask):
    got = ask(pcb_path=_board(tmp_path, _part("R1", "1 1", _pad(size="4"))))
    assert not got["ok"] and "the pad p has a (size …) of one number" in got["reason"]


def test_a_via_without_a_drill_has_no_drill_size(tmp_path):
    pcb = _board(tmp_path, VIA.replace("(drill 0.3)", ""))
    (via,) = queries.describe_net("SIG", pcb_path=pcb)["vias"]
    assert (via["diameter_nm"], via["drill_diameter_nm"]) == (600_000, None)


@pytest.mark.parametrize(("name", "ask"), QUESTIONS.items(), ids=QUESTIONS)
def test_without_kicad_the_refusal_names_the_file_way(name, ask):
    got = ask()
    assert (got["ok"], got["source"]) == (False, "live")
    assert got["reason"].startswith(f"{name} without pcb_path reads the board open in KiCad")
    assert got["reason"].endswith("Pass pcb_path to read a file.")


# --- board_summary ----------------------------------------------------------------------


def _summary_drc(tmp_path, monkeypatch, *, project: bool, res=None):
    pcb = _board(tmp_path, _zone(_square(0, 9), _square(0, 9)))
    if project:
        pcb.with_suffix(".kicad_pro").write_text("{}")
    seen = {}

    class Cli:
        def drc(self, board, **kw):
            from silkrein.core.drc import board_design_rules
            seen.update(kw, board=Path(board))
            with board_design_rules(board, rules_from=kw["rules_from"], what="DRC"):
                return res
    monkeypatch.setattr(file_queries, "KiCadCli", Cli)
    before = {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in tmp_path.iterdir()}
    got = queries.board_summary(pcb_path=pcb)
    assert got["ok"] and got["counts"]["zones"] == 1
    assert before == {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
                      for p in tmp_path.iterdir()}
    return got["drc_summary"], seen, pcb


def test_drc_runs_on_a_copy_under_the_boards_own_rules(tmp_path, monkeypatch):
    res = SimpleNamespace(returncode=0, report={"violations": [1, 2], "unconnected_items": [3]})
    drc, seen, pcb = _summary_drc(tmp_path, monkeypatch, project=True, res=res)
    assert drc == {"checked": True, "violation_count": 2, "unconnected_net_count": 1,
                   "refilled": True}
    assert seen["board"].parent != pcb.parent and seen["rules_from"] == pcb


def test_a_drc_that_gave_no_report_has_no_count(tmp_path, monkeypatch):
    res = SimpleNamespace(returncode=3, report=None, stderr="Failed to load board", stdout="")
    drc, _seen, _pcb = _summary_drc(tmp_path, monkeypatch, project=True, res=res)
    assert drc["checked"] is False and drc["violation_count"] is None
    assert "Failed to load board" in drc["reason"]


def test_a_board_without_its_project_is_not_graded(tmp_path, monkeypatch):
    drc, _seen, _pcb = _summary_drc(tmp_path, monkeypatch, project=False)
    assert (drc["checked"], drc["error"]) == (False, "detached_board")
    assert drc["violation_count"] is None and "ensure_project_file" in drc["fix"]


def test_without_kicad_cli_the_counts_still_come(tmp_path, monkeypatch):
    def missing():
        msg = "kicad-cli not found"
        raise FileNotFoundError(msg)
    pcb = _board(tmp_path, _part("R1", "1 1", _pad()))
    monkeypatch.setattr(file_queries, "KiCadCli", missing)
    got = queries.board_summary(pcb_path=pcb)
    assert got["ok"] and got["counts"]["footprints"] == 1
    assert got["drc_summary"]["checked"] is False
    assert "kicad-cli not found" in got["drc_summary"]["reason"]


# --- a real board, through the tools -------------------------------------------------------


def test_the_tools_answer_from_solar_charger(tmp_path):
    from silkrein.server.tools import query as tools
    pcb = str(shutil.copy2(SOLAR, tmp_path))
    text = SOLAR.read_text()
    summary = tools.board_summary(run_drc=False, pcb_path=pcb)
    assert summary["counts"]["footprints"] == text.count("\n\t(footprint ")
    assert summary["counts"]["vias"] == text.count("\n\t(via\n")
    core = [("copper", "F.Cu", 35_000), ("dielectric", "dielectric 1", 100_000),
            ("copper", "In1.Cu", 35_000), ("dielectric", "dielectric 2", 1_240_000),
            ("copper", "In2.Cu", 35_000), ("dielectric", "dielectric 3", 100_000),
            ("copper", "B.Cu", 35_000)]
    assert [(r["type_name"], r["layer_name"], r["thickness"]) for r in summary["stackup"]] == [
        ("silkscreen", "F.Silkscreen", 0), ("paste", "F.Paste", 0), ("mask", "F.Mask", 10_000),
        *core, ("mask", "B.Mask", 10_000), ("paste", "B.Paste", 0),
        ("silkscreen", "B.Silkscreen", 0)]
    net = tools.describe_net("VBUS", pcb_path=pcb)
    assert net["counts"]["vias"] == len(net["vias"]) > 0 < net["metrics"]["track_length_mm"]
    x, y = net["vias"][0]["position_mm"]
    around = tools.describe_region(x - 0.1, y - 0.1, 0.2, 0.2, pcb_path=pcb)
    assert net["vias"][0]["id"] in {v["id"] for v in around["vias"]}
    assert tools.find_footprints(on_net="VBUS", pcb_path=pcb)["count"] == len(
        {p["footprint_ref"] for p in net["pads"]})
