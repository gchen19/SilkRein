"""SR-3523 — an exposed pad that is not on the IC's ground net.

``generate_thermal_via_field`` grids vias of the IC's GROUND net over the
exposed pad, and ``_grade_thermal`` counts GROUND vias in the same extent.
Neither asked which net the pad is on. On a SOT-223 the tab is VOUT, on the
TPS61235's RWL0009A the 3.04 x 0.52 mm bar is SW, on a DPAK the tab is VOUT.

Measured on main before the fix (unrouted boards, kicad-cli DRC):

    ams1117   SOT-223, tab pad 2 = VOUT    15 GND candidates, all dropped by
                                           the pad guard -> 0 vias, no word why
    tps61235  RWL0009A, bar pad 2 = SW      4 GND candidates, all dropped -> 0

and a ``thermal`` rule on such a part read "0 GND vias on U1's exposed pad",
unsatisfied, on a board with any drilled via.

The ruling on the issue: refuse and say why. The field is empty with a warning
that names the pad and its net, the grader reports not-applicable with the
same reason, and the boards stay as they are. An own-net field for a DC rail
is a separate issue.

SR-3608 is that issue: a pad the recipe reads as a DC rail (ams1117's and
tlv1117's VOUT tab) now gets an own-net field + landing pour
(``test_thermal_own_net_3608.py``). What stays here is the refusal on a
switching node — the TPS61235 SW bar, byte for byte as SR-3523 left it — and on
a pad nothing classifies.
"""
from __future__ import annotations

import json
import sys
import warnings
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe,
    generate_thermal_via_field,
    library_recipe,
)
from kicad_mcp.cli import KiCadCli
from tests.conftest import seeded_footprints

REFS = Path(__file__).parent / "datasets" / "hand_authored_references"

TLV1117_SPEC = {
    "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
    "parts": [
        {"ref": "U1", "value": "TLV1117-18",
         "footprint": "Package_TO_SOT_SMD:TO-252-3_TabPin4"},
        {"ref": "C1", "value": "10uF", "footprint": "0805"},
        {"ref": "C2", "value": "10uF", "footprint": "0805"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["C1", "1"]]},
        # KVU0003A: the centre lead (2 = OUTPUT) is continuous with the tab (4)
        {"name": "VOUT", "nodes": [["U1", "2"], ["U1", "4"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["C1", "2"], ["C2", "2"]]},
    ],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    with seeded_footprints("RWL0009A"):
        yield


def _case(name):
    """``(spec, build kwargs, exposed pad number, its net)`` of a part whose
    exposed pad is not ground."""
    if name == "ams1117":
        spec = json.loads((REFS / "ams1117" / "spec.json").read_text())
        return spec, {}, "2", "VOUT"
    if name == "tlv1117":
        return TLV1117_SPEC, {}, "4", "VOUT"
    sys.path.insert(0, str(Path(__file__).parent))
    import test_sw_inner_layer as tps61235  # genuine RWL0009A boost
    tps61235._register()
    return tps61235._spec(), {"extra_lib_symbols": tps61235.LIB_SYMBOLS}, "2", "SW"


def _build(name, out, **flags):
    spec, kw, pad, net = _case(name)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(spec, out, project_name="t", place_board=True,
                            layout_recipes=[name], **kw, **flags)
    circ = parse_spec(spec, strict=True)
    bound = bind_recipe(circ, library_recipe(name))[0]
    return res, Path(res["files"]["pcb"]), circ, bound, pad, net


def _drc_errors(pcb, report):
    rep = KiCadCli().drc(pcb, report_path=report, schematic_parity=False).report
    return sorted((v["type"], v.get("description", ""))
                  for v in rep.get("violations", []) if v.get("severity") == "error")


def _names_pad_and_net(text, ic, pad, net):
    return f"{ic}'s exposed pad {pad}" in text and f"net {net}" in text


# --- the rule ---------------------------------------------------------------

def _fake(ep_net):
    """Eight leads around a 3 x 3 mm exposed pad "9" on ``ep_net``."""
    pads = {("U1", str(i)): [SimpleNamespace(world_at=(i * 1.27, 3.0),
                                             size_mm=(0.6, 1.1))]
            for i in range(1, 9)}
    pads[("U1", "9")] = [SimpleNamespace(world_at=(5.0, 0.0), size_mm=(3.0, 3.0))]
    nets = [SimpleNamespace(name="GND", nodes=[("U1", "1"), ("C1", "2")]),
            SimpleNamespace(name="VIN", nodes=[("U1", "2")])]
    if ep_net:
        for n in nets:
            if n.name == ep_net:
                n.nodes.append(("U1", "9"))
                break
        else:
            nets.append(SimpleNamespace(name=ep_net, nodes=[("U1", "9")]))
    return pads, SimpleNamespace(nets=nets)


def test_the_rule_names_the_pad_and_its_net():
    from kicad_mcp.authoring.recipes.hot_loop_thermal import off_ground_exposed_pad

    pads, circuit = _fake("VOUT")
    rec = off_ground_exposed_pad(circuit, pads, "U1", "GND")
    assert rec["ic"] == "U1" and rec["pad"] == "9"
    assert rec["net"] == "VOUT" and rec["ground_net"] == "GND"
    assert _names_pad_and_net(rec["reason"], "U1", "9", "VOUT")


def test_a_ground_exposed_pad_is_not_refused():
    from kicad_mcp.authoring.recipes.hot_loop_thermal import off_ground_exposed_pad

    pads, circuit = _fake("GND")
    assert off_ground_exposed_pad(circuit, pads, "U1", "GND") is None


def test_a_pad_the_netlist_does_not_name_and_a_lead_frame_are_left_alone():
    """Neither is this defect: a pad on no net keeps today's reading (the pad
    guard treats it as foreign), and a package with no exposed pad has its own
    verdict (SR-1325)."""
    from kicad_mcp.authoring.recipes.hot_loop_thermal import off_ground_exposed_pad

    pads, circuit = _fake(None)
    assert off_ground_exposed_pad(circuit, pads, "U1", "GND") is None
    del pads[("U1", "9")]
    assert off_ground_exposed_pad(circuit, pads, "U1", "GND") is None


def _grade(pads, circuit, vias):
    from kicad_mcp.authoring.recipes.considerations_grader import _grade_thermal

    checks = []
    lc = SimpleNamespace(rule=4, type="thermal", cite="p1", derived="",
                         weight=None, pad="9")

    def _na(lc_, tier, detail, nets=()):
        checks.append(SimpleNamespace(applicable=False, measured=None,
                                      satisfied=False, detail=detail,
                                      nets=list(nets)))

    _grade_thermal(SimpleNamespace(checks=checks), lc, SimpleNamespace(ic_ref="U1"),
                   circuit, pads, vias, True,
                   SimpleNamespace(thermal_via_floor=4), lambda _lc: 1.0, _na)
    assert len(checks) == 1, checks
    return checks[0]


def test_the_grader_reports_not_applicable_with_the_reason():
    """It used to read ``applicable=True measured=0`` — "0 GND vias on U1's
    exposed pad", a miss the board could only fix by shorting VOUT to ground."""
    from kicad_mcp.authoring.recipes.hot_loop_thermal import off_ground_exposed_pad

    pads, circuit = _fake("VOUT")
    chk = _grade(pads, circuit, {"GND": [(20.0, 20.0)]})
    assert chk.applicable is False and chk.satisfied is False, chk
    assert chk.measured is None
    assert off_ground_exposed_pad(circuit, pads, "U1", "GND")["reason"] in chk.detail


def test_the_grader_still_counts_on_a_ground_pad():
    pads, circuit = _fake("GND")
    vias = {"GND": [(4.5, -0.5), (4.5, 0.5), (5.5, -0.5), (5.5, 0.5), (20.0, 20.0)]}
    chk = _grade(pads, circuit, vias)
    assert chk.applicable is True and chk.satisfied is True
    assert chk.measured == 4
    assert chk.detail == "4 GND vias on U1's exposed pad"


# --- the two packages of the issue, built -----------------------------------

@pytest.fixture(scope="module", params=["tps61235"])
def built(request, tmp_path_factory):
    """The part built without the field and with it. (ams1117 left this
    fixture with SR-3608: its VOUT tab is a DC rail and now gets copper.)"""
    name = request.param
    root = tmp_path_factory.mktemp(name)
    base = _build(name, root / "base")
    flag = _build(name, root / "flag", thermal_via_field=True)
    return SimpleNamespace(name=name, root=root, base=base, flag=flag)


def test_the_library_field_is_empty_and_says_why(built):
    _res, pcb, circ, bound, pad, net = built.base
    field = generate_thermal_via_field(bound, circ, pcb, cli=KiCadCli())
    assert list(field) == []
    assert [(r["ic"], r["pad"], r["net"]) for r in field.refused] == [("U1", pad, net)]
    assert _names_pad_and_net(field.refused[0]["reason"], "U1", pad, net)
    # SR-3608: the SW bar reads as a switching node, so no own-net copper either
    assert field.refused[0]["kind"] == "switch_node"
    assert list(field.landing) == [] and list(field.own_net) == []


def test_build_project_reports_the_refusal_and_warns(built):
    res, _pcb, _circ, _bound, pad, net = built.flag
    lr = res["layout_recipes"]
    assert lr["thermal_via_field_stamped"] == 0
    assert [(r["ic"], r["pad"], r["net"]) for r in lr["thermal_via_field_refused"]] \
        == [("U1", pad, net)]
    said = [w for w in res["warnings"] if "thermal via field" in str(w)]
    assert len(said) == 1, res["warnings"]
    assert _names_pad_and_net(said[0], "U1", pad, net)


def test_the_board_is_the_one_built_without_the_field(built):
    """Boards stay as they are: nothing is stamped, so the board is byte for
    byte the board of a build that never asked, and DRC reads the same."""
    base_pcb, flag_pcb = built.base[1], built.flag[1]
    # (other recipe stamps lay a couple of vias on both boards; the claim is
    # that the field adds none, which byte equality says exactly)
    assert flag_pcb.read_bytes() == base_pcb.read_bytes()
    assert _drc_errors(flag_pcb, built.root / "flag.drc.json") \
        == _drc_errors(base_pcb, built.root / "base.drc.json")


def test_a_build_that_did_not_ask_says_nothing(built):
    res = built.base[0]
    assert "thermal_via_field_refused" not in res["layout_recipes"]
    assert not [w for w in res["warnings"] if "thermal via field" in str(w)]


def test_the_grader_on_the_built_board_is_not_applicable(built):
    """With a drilled ground via elsewhere on the board the rule used to count
    0 on the pad and fail."""
    from kicad_mcp import sexpr
    from kicad_mcp.analysis.pdn_parse import _parse_pad_apertures

    _res, pcb, circ, _bound, pad, net = built.base
    gnet = next(n.name for n in circ.nets if n.name.rsplit("/", 1)[-1] == "GND")
    chk = _grade(_parse_pad_apertures(sexpr.load(pcb)), circ, {gnet: [(1.0, 1.0)]})
    assert chk.applicable is False, chk
    assert _names_pad_and_net(chk.detail, "U1", pad, net)


def test_the_mcp_tool_result_carries_the_warning(tmp_path):
    """ams1117 with its VOUT net named ``SW``: the recipe still asks to pour
    the role (a DC-rail signal) but the net name is a switching-node pin name.
    The signals disagree, so the pad is refused (SR-3608) — through the tool."""
    from kicad_mcp.tools import authoring as tools_authoring

    spec, _kw, pad, _net = _case("ams1117")
    spec = json.loads(json.dumps(spec).replace('"VOUT"', '"SW"'))
    net = "SW"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = tools_authoring.build_project(
            spec, str(tmp_path), project_name="t", place_board=True,
            layout_recipes=["ams1117"], thermal_via_field=True)
    said = [w for w in res["warnings"] if "thermal via field" in str(w)]
    assert len(said) == 1, res["warnings"]
    assert _names_pad_and_net(said[0], "U1", pad, net)
    assert res["layout_recipes"]["thermal_via_field_refused"][0]["net"] == net
    assert res["layout_recipes"]["thermal_via_field_refused"][0]["kind"] == "switch_node"
    assert res["layout_recipes"]["thermal_via_field_stamped"] == 0
    assert "thermal_via_field_own_net" not in res["layout_recipes"]


# --- a ground exposed pad is untouched --------------------------------------

@pytest.mark.parametrize("name", ["lmr33630", "adp5052"])
def test_a_ground_exposed_pad_still_gets_its_field(name, tmp_path):
    spec = json.loads((REFS / name / "spec.json").read_text())
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = build_project(spec, tmp_path / "p", project_name="t", place_board=True,
                            layout_recipes=[name], thermal_via_field=True)
    lr = res["layout_recipes"]
    assert lr["thermal_via_field_stamped"] >= 1
    assert "thermal_via_field_refused" not in lr
    assert not [w for w in res["warnings"] if "thermal via field" in str(w)]
