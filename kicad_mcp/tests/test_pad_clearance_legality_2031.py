"""SR-2031 — pads of two nets APART but inside the board's clearance rule are not
``legal``.

SR-2009 made pads that touch or share copper a collision; pads that do not touch
were left ``spacing_only`` because judging them needs the board's rules, which
the verdict was not given. Measured on main (05020523): two LOCKED pad-only
``"0603"`` parts, pads of two nets 0.1 mm apart — KiCad DRC ``clearance`` x 2
(``clearance 0.1500 mm; actual 0.1000 mm``: the emitted project's Default class
is 0.15 mm), verdict ``legal: true``, ``spacing_only``. Same at 0.002 mm, and
for 0.4 mm of shared edge (less than the two 0.225 mm corner radii: actual
0.0028 mm).

The verdict is now given the rules ``kicad-cli pcb drc`` will use
(:mod:`clearance_rules`: the board's ``.kicad_pro``, or the net settings the
build writes) and labels such a pair ``pads_clearance`` — the label SR-2009 gave
an unconnected pad touching copper, which KiCad also reports as ``clearance``.
"""
from __future__ import annotations

import json
import shutil
import subprocess

import pytest

import kicad_mcp.tools.placement as tools_placement
from kicad_mcp.authoring.pcb import clearance_rules
from kicad_mcp.authoring.pcb.board_emit import build_pcb
from kicad_mcp.authoring.pcb.outline_fit import placement_collisions
from kicad_mcp.authoring.pcb.spec_parse import parse_spec
from tests._pads_only_footprint import PADS_ONLY_0603_KEY, pads_only_library_0603

# SR-2085: the catalog ``"0603"`` carries a courtyard now, and two of them this
# close are a ``courtyards_overlap`` before any pad is compared. The pad verdicts
# are held on a library pass-through with the same lands — pads (±0.825, 0)
# 0.9 x 1.0 mm, roundrect 0.25 — and no courtyard.
_PAD_ONLY = PADS_ONLY_0603_KEY
_CATALOG = "0603"
# Four nets, none shared: every pad of C1 is foreign to every pad of C2.
_APART_NETS = [{"name": n, "nodes": [[r, p]]}
               for n, r, p in (("A", "C1", "1"), ("B", "C1", "2"), ("C", "C2", "1"),
                               ("D", "C2", "2"))]
_BOTH = [{"name": "A", "nodes": [["C1", "1"], ["C2", "1"]]},
         {"name": "B", "nodes": [["C1", "2"], ["C2", "2"]]}]
_C2_NO_NETS = _APART_NETS[:2]

# C1 at (10, 10): its pads span y 9.5-10.5. C2 one row down, ``gap`` below.
def _below(gap):
    return {"C1": (10.0, 10.0), "C2": (10.0, 11.0 + gap)}


# C2 butted one row down and shifted right so C1 pad 2 and C2 pad 1 share
# 0.4 mm of edge: their rounded corners (0.225 mm each) leave 0.0028 mm.
_SHORT_EDGE = {"C1": (10.0, 10.0), "C2": (12.15, 11.0)}


@pytest.fixture(scope="module", autouse=True)
def _pads_only_footprint(tmp_path_factory):
    with pads_only_library_0603(tmp_path_factory.mktemp("pads_only_2031")):
        yield


def _fn(tool):
    return tool.fn if hasattr(tool, "fn") else tool


def _spec(poses, nets, footprint=_PAD_ONLY) -> dict:
    spec = {"board": {"layers": 2, "size_mm": [20, 30]},
            "parts": [{"ref": r, "value": "100n", "footprint": footprint} for r in poses],
            "nets": nets}
    parse_spec(spec)
    return spec


def _sidecar(pcb, poses) -> None:
    pcb.with_suffix(".constraints.json").write_text(json.dumps({"version": 1, "fixed": [
        {"ref": r, "x_mm": x, "y_mm": y, "lock": True} for r, (x, y) in poses.items()]}))


def _placed(tmp_path, poses, nets, footprint=_PAD_ONLY) -> dict:
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, poses)
    return build_pcb(_spec(poses, nets, footprint), pcb, place_board=True)


def _notes(board_score, key="constraint_violations") -> dict:
    return {"/".join(v["refs"]): v.get("kicad")
            for v in board_score["violations"][key] if "overlap" in v["kind"]}


def _drc(pcb, tmp_path) -> list[dict]:
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], capture_output=True, check=False)
    return [v for v in json.loads(out.read_text()).get("violations", [])
            if v["severity"] == "error"]


def _hv_project(pcb, clearance=0.3, nets=("A",)) -> None:
    """A ``.kicad_pro`` beside the board that puts ``nets`` in an ``HV`` class.
    ``build_pcb`` keeps an existing project file, so DRC and the verdict both
    read this one."""
    cls = {"name": "HV", "clearance": clearance, "track_width": 0.2,
           "via_diameter": 0.6, "via_drill": 0.3, "priority": 0}
    default = dict(cls, name="Default", clearance=0.15, priority=2147483647)
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": pcb.with_suffix(".kicad_pro").name, "version": 3},
        "board": {"design_settings": {"rule_severities": {}}},
        "net_settings": {"meta": {"version": 4}, "classes": [default, cls],
                         "netclass_patterns": [{"pattern": n, "netclass": "HV"}
                                               for n in nets]}}))


# ── the measured cases ───────────────────────────────────────────────────────

@pytest.mark.parametrize("poses", [_below(0.1), _below(0.002), _SHORT_EDGE],
                         ids=["gap_0.1", "gap_0.002", "short_shared_edge"])
def test_pads_of_two_nets_inside_the_clearance_rule_are_not_legal(tmp_path, poses):
    res = _placed(tmp_path, poses, _APART_NETS)
    p = res["placement"]
    assert p["legal"] is False
    hit, = p["locked_collisions"]
    assert hit["kind"] == "pads_clearance" and hit["clearance_mm"] == 0.15
    assert hit["gap_mm"] < 0.15
    assert _notes(p["board_score"]) == {"C1/C2": "pads_clearance"}
    assert p["locked_overlaps"] == {"total": 1, "collisions": 1, "spacing_only": 0,
                                    "unjudged": 0}
    warn, = [w for w in res["warnings"] if "PLACEMENT IS NOT LEGAL" in w]
    assert "KiCad DRC reports 1 of them" in warn and "C1/C2" in warn


def test_the_hit_names_the_pads_and_the_gap(tmp_path):
    p = _placed(tmp_path, _below(0.1), _APART_NETS)["placement"]
    assert p["locked_collisions"] == [
        {"refs": ["C1", "C2"], "kind": "pads_clearance", "pads": [["1", "1"], ["2", "2"]],
         "gap_mm": 0.1, "clearance_mm": 0.15}]
    p = _placed(tmp_path, _SHORT_EDGE, _APART_NETS)["placement"]
    assert p["locked_collisions"][0]["pads"] == [["2", "1"]]
    assert p["locked_collisions"][0]["gap_mm"] == pytest.approx(0.0028, abs=1e-4)


def test_kicad_drc_agrees_on_the_measured_cases(tmp_path):
    for name, poses in (("a", _below(0.1)), ("b", _below(0.002)), ("c", _SHORT_EDGE)):
        d = tmp_path / name
        d.mkdir()
        _placed(d, poses, _APART_NETS)
        found = _drc(d / "b.kicad_pcb", d)
        assert found and {v["type"] for v in found} == {"clearance"}
        assert all("clearance 0.1500 mm" in v["description"] for v in found)


def test_the_rule_is_the_boards_not_kicads_default(tmp_path):
    """0.17 mm is inside KiCad's built-in 0.2 mm but outside the 0.15 mm
    Default class the emitted project declares: legal, and DRC clean."""
    res = _placed(tmp_path, _below(0.17), _APART_NETS)
    assert res["placement"]["legal"] is True
    assert _notes(res["placement"]["board_score"]) == {"C1/C2": "spacing_only"}
    assert _drc(tmp_path / "b.kicad_pcb", tmp_path) == []


@pytest.mark.parametrize("gap", [0.15, 0.25])
def test_pads_at_or_past_the_rule_stay_legal(tmp_path, gap):
    p = _placed(tmp_path, _below(gap), _APART_NETS)["placement"]
    assert p["legal"] is True and p["locked_collisions"] == []


def test_same_net_pads_inside_the_rule_are_not_penalised(tmp_path):
    res = _placed(tmp_path, _below(0.002), _BOTH)
    p = res["placement"]
    assert p["legal"] is True and p["locked_collisions"] == []
    assert _notes(p["board_score"]) == {"C1/C2": "spacing_only"}
    assert _drc(tmp_path / "b.kicad_pcb", tmp_path) == []


def test_an_unconnected_pad_inside_the_rule_is_not_legal(tmp_path):
    p = _placed(tmp_path, _below(0.1), _C2_NO_NETS)["placement"]
    assert p["legal"] is False
    assert [h["kind"] for h in p["locked_collisions"]] == ["pads_clearance"]
    assert {v["type"] for v in _drc(tmp_path / "b.kicad_pcb", tmp_path)} == {"clearance"}


# ── a net class with its own clearance ───────────────────────────────────────

def test_a_net_class_clearance_wider_than_default_is_held(tmp_path):
    """Net A in an ``HV`` class at 0.3 mm: 0.25 mm from net C (Default,
    0.15) is a violation — the pair is held to the larger of the two."""
    pcb = tmp_path / "b.kicad_pcb"
    _hv_project(pcb)
    res = _placed(tmp_path, _below(0.25), _APART_NETS)
    p = res["placement"]
    assert p["legal"] is False
    hit, = p["locked_collisions"]
    assert hit["kind"] == "pads_clearance" and hit["pads"] == [["1", "1"]]
    assert hit["clearance_mm"] == 0.3
    found = _drc(pcb, tmp_path)
    assert [v["type"] for v in found] == ["clearance"]
    assert "clearance 0.3000 mm" in found[0]["description"]


def test_the_same_pair_is_legal_without_the_class(tmp_path):
    p = _placed(tmp_path, _below(0.25), _APART_NETS)["placement"]
    assert p["legal"] is True


def test_a_wide_class_does_not_penalise_its_own_net(tmp_path):
    _hv_project(tmp_path / "b.kicad_pcb", nets=("A",))
    p = _placed(tmp_path, _below(0.25), _BOTH)["placement"]
    assert p["legal"] is True


# ── the rules ────────────────────────────────────────────────────────────────

def test_rules_take_the_larger_class_and_the_board_floor():
    ns = {"classes": [{"name": "Default", "clearance": 0.15},
                      {"name": "HV", "clearance": 0.5}],
          "netclass_patterns": [{"pattern": "HV_*", "netclass": "HV"},
                                {"pattern": "MAINS", "netclass": "HV"}]}
    r = clearance_rules.from_net_settings(ns, source="project")
    assert r.for_net("SIG") == 0.15 and r.for_net(None) == 0.15
    assert r.for_net("HV_IN") == 0.5 and r.for_net("MAINS") == 0.5
    assert r.between("SIG", "HV_IN") == 0.5 and r.between(None, "SIG") == 0.15
    floor = clearance_rules.from_net_settings(ns, {"min_clearance": 0.2}, source="project")
    assert floor.between("SIG", None) == 0.2 and floor.between("HV_IN", "SIG") == 0.5


def test_no_net_settings_is_kicads_built_in_default(tmp_path):
    assert clearance_rules.from_net_settings(None, source="project").between("A", "B") == 0.2
    r = clearance_rules.for_board(tmp_path / "x.kicad_pcb", None)
    assert r.source == "kicad_default" and r.between("A", "B") == 0.2


def test_for_board_reads_the_project_before_the_build_writes_it(tmp_path):
    circuit = parse_spec(_spec(_below(0.1), _APART_NETS))
    pcb = tmp_path / "b.kicad_pcb"
    built = clearance_rules.for_board(pcb, circuit)
    assert built.source == "build" and built.between("A", "C") == 0.15
    assert clearance_rules.for_board(pcb, circuit, will_emit_project=False).between(
        "A", "C") == 0.2
    _hv_project(pcb)
    on_disk = clearance_rules.for_board(pcb, circuit)
    assert on_disk.source == "project" and on_disk.between("A", "C") == 0.3


def test_without_rules_the_old_verdict_is_kept():
    """``placement_collisions`` without ``clearance`` judges contact only (SR-2009)."""
    spec = _spec(_below(0.1), _APART_NETS)
    for part in spec["parts"]:
        part["pcb_at_mm"] = list(_below(0.1)[part["ref"]])
    circuit = parse_spec(spec)
    assert placement_collisions(circuit.parts, circuit.nets, [["C1", "C2"]]) == []
    rules = clearance_rules.ClearanceRules(classes={"Default": 0.15})
    assert [h["kind"] for h in placement_collisions(
        circuit.parts, circuit.nets, [["C1", "C2"]], rules)] == ["pads_clearance"]


# ── the MCP seam ─────────────────────────────────────────────────────────────

def test_mcp_place_board_seam(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, _below(0.1))
    res = _fn(tools_placement.place_board)(_spec(_below(0.1), _APART_NETS), str(pcb))
    assert res["legality"]["legal"] is False
    assert [h["kind"] for h in res["legality"]["locked_collisions"]] == ["pads_clearance"]
    assert _notes(res["board_score"]) == {"C1/C2": "pads_clearance"}


def test_mcp_place_board_reads_the_project_beside_the_board(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    _sidecar(pcb, _below(0.25))
    _hv_project(pcb)
    res = _fn(tools_placement.place_board)(_spec(_below(0.25), _APART_NETS), str(pcb))
    assert res["legality"]["legal"] is False
    assert res["legality"]["locked_collisions"][0]["clearance_mm"] == 0.3


# ── SR-2085: the catalog family ────────────────────────────────────────────────

def test_catalog_parts_this_close_are_a_courtyard_overlap_first(tmp_path):
    """The measured case with the catalog ``"0603"``: pads of two nets 0.1 mm
    apart. Its courtyards (pads + 0.25 mm) overlap by 0.4 mm, so the pair is
    labelled ``courtyards_overlap`` — and KiCad reports that beside the same
    two ``clearance`` errors."""
    res = _placed(tmp_path, _below(0.1), _APART_NETS, _CATALOG)
    p = res["placement"]
    assert p["legal"] is False
    assert p["locked_collisions"] == [{"refs": ["C1", "C2"], "kind": "courtyards_overlap"}]
    kinds = sorted(v["type"] for v in _drc(tmp_path / "b.kicad_pcb", tmp_path))
    assert kinds == ["clearance", "clearance", "courtyards_overlap"]
