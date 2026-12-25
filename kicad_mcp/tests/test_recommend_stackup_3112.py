"""SR-3112 — ``recommend_stackup``, the unset-``layers`` warning, and the stackup
decision's ``source`` + impedance table in the build result and the fab bundle.

Nothing decided the stackup or recorded who had (SR-2555). Three parts:

1. ``recommend_stackup`` ranks every stackup the spec's fab publishes and gives
   the reason for each rank. Its numbers are other tools' numbers, so the tests
   hold each against the function it came from, never against an ohm or a
   millimetre typed in here (the line models are SR-3037's to change).
2. ``build_project`` warns when ``board.layers`` is unset and a part or net is
   not served by the default 2, and writes the same files either way.
3. The build result, ``manifest.json`` and ``STACKUP_ORDER_NOTE.txt`` carry
   who chose the stackup and the impedance table.
"""
from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from pathlib import Path

import pytest

from kicad_mcp import fab_stackup as fs
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.board_spec_fabs import FAB_PROFILES
from kicad_mcp.authoring.board_spec_parse import parse_board_spec
from kicad_mcp.authoring.fab_stackup_catalog import load_catalog
from kicad_mcp.authoring.stackup_recommend import RANKING_RULE, recommend_stackup

from .test_bga_escape_2550 import _stock

REPO = Path(__file__).resolve().parents[2]
_SPECS = REPO / "experiments" / "authoring_ab_1792" / "specs"
_BGA = Path(__file__).resolve().parent / "datasets" / "bga_2549"
NOTE = "STACKUP_ORDER_NOTE.txt"
_REFUSALS = {"below_width_floor", "outside_model_range", "unreachable", "no_geometry",
             "above_practical_width"}
_fixtures = pytest.mark.skipif(not _stock(),
                               reason="KiCad stock libraries / kicad-cli not installed")


def _load(name: str) -> dict:
    path = (_BGA if name.startswith("bga") else _SPECS) / f"{name}.spec.json"
    return json.loads(path.read_text())


def _names(res: dict) -> list[str]:
    return [c["name"] for c in res["candidates"]]


def _by_name(res: dict) -> dict[str, dict]:
    return {c["name"]: c for c in res["candidates"]}


# --- 1. the recommender -------------------------------------------------------

@pytest.mark.parametrize("name", ["rp2040_min", "daq_node", "bga100_stm32f103"])
def test_three_boards_get_ranked_candidates_with_reasons_twice_the_same(name):
    spec = _load(name)
    before = copy.deepcopy(spec)
    res = recommend_stackup(spec)
    assert spec == before                                   # read-only
    assert res["ok"] and res["fabs"] == ["jlcpcb"]
    assert json.dumps(res, sort_keys=True) == json.dumps(recommend_stackup(spec),
                                                         sort_keys=True)
    json.dumps(res)                                         # plain JSON all the way down
    cands = res["candidates"]
    assert len(cands) >= 2 and "recommended" not in res     # a list, never one answer
    assert [c["rank"] for c in cands] == list(range(1, len(cands) + 1))
    assert res["ranking_rule"] == RANKING_RULE
    # every stackup the fab publishes, each once, each from a profile that offers it
    published = {e.name for e in load_catalog().values() if e.fab == "jlcpcb"}
    assert set(_names(res)) == published and len(cands) == len(published)
    nets = {n["name"] for n in spec["nets"]}
    for c in cands:
        assert c["name"] in FAB_PROFILES[c["fab_profile"]].offered_stackups[c["layers"]]
        assert c["satisfies"] or c["does_not_satisfy"]
        assert c["spec_patch"] == {"board": {
            "layers": c["layers"], "fab_profile": c["fab_profile"],
            "fab_stackup": c["name"], "stackup_source": "recommended"}}
        parse_board_spec(c["spec_patch"]["board"])          # a board the build accepts
        # the reasons name things of this spec and of this candidate
        roles = c["layer_roles"]
        assert roles["layers"] == c["layers"]
        assert len(roles["gnd_layers"] + roles["power_layers"]
                   + roles["signal_layers"]) == c["layers"]
        assert set(c["checks"]["planes"]["power_rails"]) <= nets
    # the order is the stated rule
    keys = [(c["hard_checks_not_met"], c["soft_checks_not_met"], c["layers"],
             not c["fab_default"]) for c in cands]
    assert keys == sorted(keys)


def test_a_simple_board_ranks_the_two_layer_stackup_first_and_says_what_it_lacked():
    res = recommend_stackup(_load("rp2040_min"))
    assert _names(res)[0] == "JLC-2L-1.6"
    assert res["derived"]["area_arrays"] == []
    assert {d["input"] for d in res["not_derived"]} == {
        "controlled-impedance nets", "highest rail current",
        "antenna reference substrate", "cost delta"}
    assert all(d["reason"] and d["supply"] for d in res["not_derived"])
    for c in res["candidates"]:
        assert c["checks"]["escape"]["status"] == "not_applicable"
        assert c["checks"]["impedance"]["status"] == "not_applicable"
        assert c["checks"]["copper"]["status"] == "not_derived"
        assert c["cost_delta"]["priced"] is False and c["cost_delta"]["reason"]


def test_the_bga_escape_reason_is_the_escape_reports_own():
    from kicad_mcp.authoring.pcb.placement_context import describe_placement_context
    spec = _load("bga100_stm32f103")
    res = recommend_stackup(spec)
    u1 = res["derived"]["finest_pitch_area_array"]
    part = next(p for p in spec["parts"] if p["ref"] == "U1")
    assert (u1["ref"], u1["footprint"], u1["pitch_mm"]) == ("U1", part["footprint"], 0.8)
    two = _by_name(res)["JLC-2L-1.6"]
    assert two["rank"] == len(res["candidates"]) and two["hard_checks_not_met"] == 1
    assert two["checks"]["escape"]["status"] == "not_met"
    assert any(s.startswith("escape: U1") for s in two["does_not_satisfy"])
    for c in res["candidates"]:
        trial = {**spec, "board": {"layers": c["layers"], "fab_profile": c["fab_profile"]}}
        (row,) = describe_placement_context(
            trial, pour_power_planes=c["layers"] >= 4)["bga_escape"]["parts"]
        (got,) = c["checks"]["escape"]["parts"]
        assert got["verdict"] == row["verdict"]
        assert got["signal_layers_needed"] == row["layers"]["signal_layers_needed"]
        assert got["signal_layers_available"] == row["layers"]["signal_layers_available"]
        served = row["verdict"] != "blocked" and row["layers"]["fits"] is True
        assert (c["checks"]["escape"]["status"] == "met") is served
        # the layers the candidate leaves for signals are its own plane assignment's
        if c["layers"] >= 4:
            assert got["signal_layers_available"] == len(c["layer_roles"]["signal_layers"])
    assert _by_name(res)["JLC04161H-7628"]["checks"]["escape"]["status"] == "met"


def _with_targets(name: str, targets: list[dict]) -> dict:
    spec = _load(name)
    spec["board"]["impedance_targets"] = targets
    return spec


def test_a_50_ohm_target_gets_a_width_or_a_named_refusal_on_every_candidate():
    from kicad_mcp.authoring.impedance_width import solve_impedance_widths
    net = _load("daq_node")["nets"][0]["name"]
    targets = [{"net": net, "z0": 50, "layer": "F.Cu"}]
    spec = _with_targets("daq_node", targets)
    res = recommend_stackup(spec)
    assert res["derived"]["impedance_targets"] == targets
    assert "controlled-impedance nets" not in {d["input"] for d in res["not_derived"]}
    statuses = set()
    for c in res["candidates"]:
        check = c["checks"]["impedance"]
        (t,) = check["targets"]
        statuses.add(t["status"])
        # the SR-3048 solve on this entry held as published, called directly
        board = parse_board_spec({
            "layers": c["layers"], "fab_profile": c["fab_profile"],
            "fab_stackup": c["name"], "controlled_impedance": True,
            "impedance_solve": "width", "impedance_targets": targets}, validate_fab=False)
        (want,) = solve_impedance_widths(board)["targets"]
        if t["status"] == "above_practical_width":      # #164: the recommender's own
            assert want["status"] == "solved"
            assert t["required_width_mm"] == want["width_mm"] > t["width_ceiling_mm"]
        else:
            assert (t["status"], t["width_mm"], t["achieved_z0_ohm"]) == (
                want["status"], want["width_mm"], want["achieved_z0_ohm"])
        if t["feasible"]:
            assert t["status"] == "solved" and t["width_mm"] >= t["width_floor_mm"]
            assert check["status"] == "met" and f"{t['width_mm']:g} mm" in check["detail"]
        else:
            assert t["status"] in _REFUSALS and t["width_mm"] is None and t["reason"]
            assert check["status"] == "not_met" and t["status"] in check["detail"]
        control = c["checks"]["impedance_control"]["status"]
        assert (control == "met") is FAB_PROFILES[c["fab_profile"]].controlled_impedance
    assert "solved" in statuses


def test_a_refused_target_is_a_reason_and_ranks_the_candidate_down():
    net = _load("daq_node")["nets"][0]["name"]
    res = recommend_stackup(_with_targets(
        "daq_node", [{"net": net, "z0": 50, "layer": "In1.Cu"}]))
    assert res["ok"]
    two = _by_name(res)["JLC-2L-1.6"]["checks"]["impedance"]
    assert two["status"] == "not_met" and two["targets"][0]["status"] == "no_geometry"
    refused = [c for c in res["candidates"] if c["checks"]["impedance"]["status"] == "not_met"]
    assert refused and all(c["hard_checks_not_met"] == 1 for c in refused)
    for c in refused:
        (t,) = c["checks"]["impedance"]["targets"]
        assert t["status"] in _REFUSALS and t["reason"] in c["checks"]["impedance"]["detail"]
        assert any(s.startswith("impedance: ") for s in c["does_not_satisfy"])
    solved = [c for c in res["candidates"] if c["checks"]["impedance"]["status"] == "met"]
    if solved:      # whatever the model accepts ranks above everything it refuses
        assert max(c["rank"] for c in solved) < min(c["rank"] for c in refused)


def test_a_differential_target_is_solved_not_listed_as_not_evaluated():
    """SR-2555: the pair is solved on every candidate (it was ``not_evaluated``
    with reason SR-3037 before); ``test_diff_pair_held_2555`` holds the figures."""
    pair = {"pair": ["USB_DP", "USB_DM"], "zdiff": 90}
    res = recommend_stackup(_with_targets("rp2040_min", [pair]))
    assert res["not_evaluated"] == []
    assert res["derived"]["impedance_targets"] == []
    assert res["derived"]["differential_targets"] == [pair]
    for c in res["candidates"]:
        chk = c["checks"]["impedance"]
        assert chk["status"] in ("met", "not_met") and chk["targets"] == []
        (row,) = chk["differential_targets"]
        assert row["kind"] == "differential" and row["zdiff_ohm"] == 90.0


def test_the_highest_declared_current_sizes_a_trace_on_each_candidates_copper():
    from kicad_mcp.analysis.pdn_ampacity import trace_min_width_mm
    spec = _load("daq_node")
    spec["nets"][0]["current_a"] = 0.5
    spec["nets"][1]["current_a"] = 3.0
    res = recommend_stackup(spec, allowed_temp_rise_c=20.0)
    top = res["derived"]["highest_current"]
    assert (top["net"], top["current_a"]) == (spec["nets"][1]["name"], 3.0)
    assert "highest rail current" not in {d["input"] for d in res["not_derived"]}
    catalog = load_catalog()
    for c in res["candidates"]:
        cu = c["checks"]["copper"]
        entry = catalog[c["name"]]
        assert cu["status"] == "reported" and cu["net"] == top["net"]
        assert cu["outer_copper_oz"] == entry.outer_copper_oz
        assert cu["min_trace_width"]["outer_mm"] == round(trace_min_width_mm(
            3.0, copper_thickness_m=entry.outer_copper_oz * 35e-6, external=True,
            allowed_temp_rise_c=20.0), 3)
        if entry.inner_copper_oz:
            assert cu["min_trace_width"]["inner_mm"] == round(trace_min_width_mm(
                3.0, copper_thickness_m=entry.inner_copper_oz * 35e-6, external=False,
                allowed_temp_rise_c=20.0), 3)
        else:
            assert cu["min_trace_width"]["inner_mm"] is None


def test_an_antenna_footprints_reference_substrate_is_held_against_each_candidate():
    from kicad_mcp.analysis.antenna_substrate import lookup_seed
    fp = "RF_Antenna:Texas_SWRA117D_2.4GHz_Left"
    spec = _load("rp2040_min")
    spec["parts"].append({"ref": "AE1", "value": "IFA", "footprint": fp,
                          "symbol": "Device:Antenna"})
    spec["nets"].append({"name": "RF_ANT", "nodes": [["AE1", "1"]]})
    res = recommend_stackup(spec)
    declared = lookup_seed(fp)
    assert [(a["ref"], a["footprint"], a["source"])
            for a in res["derived"]["antenna_reference_substrates"]] == [
        ("AE1", fp, declared.source)]
    assert "antenna reference substrate" not in {d["input"] for d in res["not_derived"]}
    catalog = load_catalog()
    for c in res["candidates"]:
        check = c["checks"]["antenna_substrate"]
        layers = catalog[c["name"]].to_layers()
        total = sum(ly.thickness_mm for ly in layers if ly.kind in ("copper", "dielectric"))
        assert check["candidate_substrate"]["board_mm"] == pytest.approx(total, abs=1e-6)
        (row,) = check["antennas"]
        axis = {a["axis"]: a for a in row["axes"]}["board_thickness_mm"]
        assert axis["reference"] == declared.board_mm
        off = abs(total / declared.board_mm - 1.0) * 100.0 > check["tolerance_pct"]
        assert (axis["status"] == "fail") is off
        if off:
            assert check["status"] == "not_met" and c["soft_checks_not_met"] >= 1


def test_cost_delta_needs_a_board_size_and_is_the_cost_models_number():
    from kicad_mcp.quoting import resolve_quote_spec
    from kicad_mcp.quoting.delta import ProcessChange, estimate_cost_delta
    spec = _load("daq_node")                                # 4 layers, no size_mm
    bare = recommend_stackup(spec)
    (why,) = [d for d in bare["not_derived"] if d["input"] == "cost delta"]
    assert "size_mm" in why["reason"] and "board_size_mm" in why["supply"]
    res = recommend_stackup(spec, board_size_mm=[50, 40], quantity=100)
    assert "cost delta" not in {d["input"] for d in res["not_derived"]}
    base = resolve_quote_spec(spec, None, quantity=100,
                              overrides={"board_width_mm": 50.0, "board_height_mm": 40.0})
    for c in res["candidates"]:
        (want,) = estimate_cost_delta(
            base, [ProcessChange("x", {"layers": c["layers"]})], quantities=[100])["changes"]
        cost = c["cost_delta"]
        assert cost["priced"] and cost["against_layers"] == 4 and cost["quantity"] == 100
        assert cost["delta_unit_price"] == want["delta_unit_price"][100]
        assert cost["estimated"] is True
    assert _by_name(res)["JLC04161H-3313"]["cost_delta"]["delta_unit_price"] == 0.0


def test_an_unknown_profile_and_one_with_no_published_stackup_are_refused():
    spec = _load("rp2040_min")
    bad = recommend_stackup(spec, "nope_9layer")
    assert bad["ok"] is False and "nope_9layer" in bad["reason"]
    assert "jlcpcb_4layer" in bad["profiles_with_published_stackups"]
    none = recommend_stackup(spec, "generic_2layer")
    assert none["ok"] is False and "no published stackup" in none["reason"]
    no_board = {k: v for k, v in spec.items() if k != "board"}
    assert recommend_stackup(no_board)["ok"] is False
    assert recommend_stackup(no_board, "oshpark_4layer")["fabs"] == ["oshpark"]
    assert recommend_stackup("not a spec")["ok"] is False


# --- the MCP seam ---------------------------------------------------------------

def _call(tool: str, args: dict) -> dict:
    from kicad_mcp.server import mcp
    res = asyncio.run(mcp.call_tool(tool, args))
    return res[1] if isinstance(res, tuple) else json.loads(res[0].text)


def test_mcp_seam_returns_the_library_result():
    spec = _with_targets("bga100_stm32f103", [{"net": "USART1_TX", "z0": 50}])
    want = recommend_stackup(spec, quantity=25, board_size_mm=[60.0, 45.0])
    got = _call("recommend_stackup", {"spec": spec, "quantity": 25,
                                      "board_size_mm": [60.0, 45.0]})
    assert got == json.loads(json.dumps(want))
    lean = _call("recommend_stackup", {"spec": spec, "checks": False})
    assert all("checks" not in c and c["satisfies"] for c in lean["candidates"])
    assert _names(lean) == _names(recommend_stackup(spec))
    refused = _call("recommend_stackup", {"spec": spec, "fab_profile": "generic_2layer"})
    assert refused["ok"] is False and refused["reason"]


def test_tool_is_registered_grouped_and_its_description_fits():
    import kicad_mcp.server as server
    tool = {t.name: t for t in asyncio.run(server.mcp.list_tools())}["recommend_stackup"]
    assert len(tool.description) <= 2000            # the client cuts at 2048 (SR-2196)
    assert set(tool.inputSchema["properties"]) == {
        "spec", "fab_profile", "quantity", "board_size_mm", "allowed_temp_rise_c", "checks",
        "max_rows"}                                     # #165
    assert tool.inputSchema["required"] == ["spec"]
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "recommend_stackup" in groups["fab"]["tools"]


# --- 2. the unset-layers warning ------------------------------------------------

def _build(spec: dict, out: Path, **kw) -> tuple[dict, dict[str, str]]:
    res = pb.build_project(spec, out, project_name="p", schematic=False, **kw)
    assert res["ok"], res.get("error")
    files = {p.name: hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(out.iterdir()) if p.is_file()}
    return res, files


def _layer_warnings(res: dict) -> list[str]:
    return [w for w in res["warnings"] if w.startswith("layers: ")]


@_fixtures
def test_unset_layers_with_a_bga_two_layers_cannot_escape_is_a_located_warning(tmp_path):
    spec = _load("bga100_stm32f103")
    spec["board"] = {"fab_profile": "jlcpcb_2layer"}
    unset, files_unset = _build(spec, tmp_path / "unset")
    (w,) = _layer_warnings(unset)
    (item,) = unset["layer_count"]["unserved"]
    assert unset["layer_count"]["declared"] is False and unset["layer_count"]["layers"] == 2
    built = next(p for p in unset["bga_escape"]["parts"] if p["ref"] == "U1")
    assert built["verdict"] == "blocked"
    assert (item["kind"], item["ref"], item["at"]) == ("part", "U1", built["at"])
    assert "board.layers is not set" in w and "U1" in w and "0.8 mm pitch" in w
    assert f"({built['at'][0]:g}, {built['at'][1]:g})" in w
    assert item["served_by"]["layers"] == 4 and "On 4 layers (jlcpcb_4layer)" in w
    assert "recommend_stackup" in w
    # the same spec with layers written: no warning, and the same files
    spec["board"]["layers"] = 2
    declared, files_set = _build(spec, tmp_path / "set")
    assert _layer_warnings(declared) == [] and "layer_count" not in declared
    assert files_unset == files_set
    strip = [w for w in unset["warnings"] if not w.startswith("layers: ")]
    assert strip == declared["warnings"]


@_fixtures
def test_a_bga_no_layer_count_escapes_is_left_to_the_escape_report(tmp_path):
    spec = _load("bga100_stm32f103")
    spec["board"] = {"fab_profile": "generic_2layer"}       # 4 and 6 layers: same rules
    res, _ = _build(spec, tmp_path)
    assert res["bga_escape"]["parts"][0]["verdict"] == "blocked"
    assert _layer_warnings(res) == [] and "layer_count" not in res


def _small(**board) -> dict:
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": "0603"},
                  {"ref": "R2", "value": "10k", "footprint": "0603"}],
        "nets": [{"name": "RF", "nodes": [["R1", "1"]]},
                 {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
                 {"name": "GND", "nodes": [["R2", "2"]]}],
    }
    if board is not None:
        spec["board"] = {"size_mm": [30.0, 20.0], **board}
    return spec


def test_no_demanding_part_or_net_adds_nothing_with_layers_unset(tmp_path):
    unset, files_unset = _build(_small(), tmp_path / "unset")
    declared, files_set = _build(_small(layers=2), tmp_path / "set")
    assert _layer_warnings(unset) == [] and "layer_count" not in unset
    assert files_unset == files_set and unset["warnings"] == declared["warnings"]
    no_board = _small()
    del no_board["board"]
    res, _ = _build(no_board, tmp_path / "none")
    assert _layer_warnings(res) == [] and "layer_count" not in res


def test_unset_layers_with_a_target_on_an_inner_layer_names_the_net(tmp_path):
    board = {"controlled_impedance": True,
             "impedance_targets": [{"net": "RF", "z0": 50, "layer": "In1.Cu"}]}
    unset, files_unset = _build(_small(**board), tmp_path / "unset")
    (w,) = _layer_warnings(unset)
    assert "net RF" in w and "In1.Cu" in w and "F.Cu and B.Cu" in w and "4 layers" in w
    assert unset["layer_count"]["unserved"] == [{
        "kind": "net", "net": "RF", "layer": "In1.Cu",
        "reason": "its impedance target is on In1.Cu; a 2-layer board has F.Cu and B.Cu",
        "served_by": {"layers": 4}}]
    declared, files_set = _build(_small(layers=2, **board), tmp_path / "set")
    assert _layer_warnings(declared) == [] and files_unset == files_set


# --- 3. who chose the stackup, and the impedance table ---------------------------

def test_stackup_source_is_a_record_of_a_named_stackup():
    with pytest.raises(ValueError, match="stackup_source"):
        parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                          "fab_stackup": "JLC04161H-7628", "stackup_source": "me"})
    with pytest.raises(ValueError, match=r"needs board\.fab_stackup"):
        parse_board_spec({"layers": 4, "fab_profile": "jlcpcb_4layer",
                          "stackup_source": "recommended"})
    board = parse_board_spec({"fab_profile": "jlcpcb_2layer"})
    assert board.layers == 2 and board.layers_declared is False
    assert parse_board_spec({"layers": 2}).layers_declared is True


@pytest.mark.parametrize(("board", "source", "names"), [
    ({"layers": 4, "fab_profile": "jlcpcb_4layer"}, "default", None),
    ({}, "default", None),
    ({"layers": 4, "fab_profile": "jlcpcb_4layer", "fab_stackup": "JLC04161H-7628"},
     "caller", "JLC04161H-7628"),
    ({"layers": 4, "fab_profile": "jlcpcb_4layer", "fab_stackup": "JLC04161H-7628",
      "stackup_source": "recommended"}, "recommended", "JLC04161H-7628"),
    ({"layers": 4, "fab_profile": "jlcpcb_4layer", "target_thickness_mm": 1.2},
     "caller", None),
    ({"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
      "impedance_solve": "height",
      "impedance_targets": [{"net": "RF", "z0": 50, "width_mm": 0.2}]}, "caller", None),
    # #831: the default solve leaves the profile's own stackup, which nobody chose
    ({"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
      "impedance_targets": [{"net": "RF", "z0": 50, "width_mm": 0.2}]}, "default", None),
])
def test_the_build_says_who_chose_and_records_it_only_when_somebody_did(
        tmp_path, board, source, names):
    res, _ = _build(_small(**board), tmp_path)
    st = res["stackup"]
    assert st["decision_source"] == source and st["decision_basis"]
    assert st["source"] in ("fab_catalog", "generic")       # SR-2553's key is untouched
    tv = json.loads((tmp_path / "p.kicad_pro").read_text())["text_variables"]
    if source == "default":
        assert tv == {}                                     # the project file main wrote
    else:
        assert tv[fs.SOURCE_VAR] == source and tv.get(fs.NAME_VAR) == names
    rec = fs.stackup_record(tmp_path / "p.kicad_pcb")
    assert rec["source"] == source and rec["source_basis"]
    assert rec["source_recorded"] is (source != "default")


def test_a_recommenders_patch_builds_and_is_recorded_as_recommended(tmp_path):
    spec = _small(layers=2, fab_profile="jlcpcb_2layer",
                  impedance_targets=[{"net": "RF", "z0": 50}])
    pick = recommend_stackup(spec)["candidates"][0]
    assert pick["layers"] >= 4                              # 2 layers: no impedance control
    spec["board"].update(pick["spec_patch"]["board"], controlled_impedance=True,
                         impedance_solve="width")
    res, _ = _build(spec, tmp_path)
    assert res["stackup"]["entry"] == pick["name"]
    assert res["stackup"]["decision_source"] == "recommended"
    (target,) = pick["checks"]["impedance"]["targets"]
    (row,) = res["stackup"]["impedance_table"]
    assert (row["net_class"], row["layer"], row["nets"]) == ("Z50_RF", "F.Cu", ["RF"])
    assert row["width_mm"] == target["width_mm"]            # the width the tool promised


def _model_z(pcb: Path, row: dict) -> float:
    """The table's ``computed_z_ohm``, from the function the order note uses."""
    from kicad_mcp.analysis.impedance import layer_geometry, parse_stackup
    from kicad_mcp.authoring.impedance_coupon import _z
    geo = layer_geometry(parse_stackup(pcb), row["layer"])
    return round(float(_z(geo, row["width_mm"], row["gap_mm"])), 1)


def _cli():
    from kicad_mcp.cli import KiCadCli
    try:
        return KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")


def _bundle(tmp: Path, name: str, **board) -> tuple[dict, dict, Path]:
    built = _call("build_project", {"spec": _small(**board),
                                    "out_dir": str(tmp / "proj"), "project_name": name,
                                    "sheet_layout": "search"})   # #366: the spec's net names
    res = _call("export_fab_package", {
        "project": str(tmp / "proj" / f"{name}.kicad_pro"),
        "out_dir": str(tmp / "fab"), "include_3d": False})
    return built, res, tmp


def test_bundle_of_a_controlled_impedance_board_carries_source_and_table(tmp_path):
    _cli()
    built, res, tmp = _bundle(
        tmp_path, "ci", layers=4, fab_profile="jlcpcb_4layer",
        fab_stackup="JLC04161H-7628", stackup_source="recommended",
        controlled_impedance=True, impedance_solve="width",
        impedance_targets=[{"net": "RF", "z0": 50}])
    assert res["ok"], res["errors"]
    st = res["stackup"]
    assert st["name"] == "JLC04161H-7628"
    assert (st["source"], st["source_recorded"]) == ("recommended", True)
    assert built["stackup"]["decision_source"] == st["source"]
    (row,) = st["impedance_table"]
    # SR-3120: F.Cu on a JLCPCB entry is under the mask the catalog declares, and
    # the row says so, with the bare-copper figure beside the masked one
    assert set(row) == {"net_class", "kind", "layer", "width_mm", "gap_mm", "target_ohm",
                        "computed_z_ohm", "impedance_basis", "bare_z_ohm", "masked_z_ohm",
                        "nets"}
    assert row["impedance_basis"] == "masked"
    assert row["computed_z_ohm"] == row["masked_z_ohm"] < row["bare_z_ohm"]
    assert (row["net_class"], row["kind"], row["layer"], row["gap_mm"],
            row["target_ohm"], row["nets"]) == ("Z50_RF", "single", "F.Cu", None, 50.0, ["RF"])
    (solved,) = built["controlled_impedance"]["targets"]
    assert row["width_mm"] == solved["width_mm"]
    pcb = tmp / "proj" / "ci.kicad_pcb"
    assert row["computed_z_ohm"] == _model_z(pcb, row)
    assert built["stackup"]["impedance_table"] == st["impedance_table"]
    manifest = json.loads(Path(res["manifest_path"]).read_text())
    assert manifest["stackup"] == st
    note = (tmp / "fab" / NOTE).read_text()
    assert "Stackup chosen by: recommended" in note
    lines = note.splitlines()
    head = lines.index("Impedance table (computed on this board's stackup):")
    assert lines[head + 1].split() == ["net", "class", "layer", "width", "mm", "gap", "mm",
                                       "target", "ohm", "computed", "ohm"]
    assert lines[head + 2].split() == [
        "Z50_RF", "F.Cu", f"{row['width_mm']:.4f}", "-", "50",
        f"{row['computed_z_ohm']:g}"]
    files = [f["path"] for f in manifest["files"] if f["category"] == "stackup"]
    assert files == [NOTE]                                  # the one notes file


def test_bundle_without_a_controlled_net_gains_only_the_source(tmp_path):
    _cli()
    built, res, tmp = _bundle(tmp_path, "plain", layers=4, fab_profile="jlcpcb_4layer")
    st = res["stackup"]
    assert (st["source"], st["source_recorded"]) == ("default", False)
    assert built["stackup"]["decision_source"] == "default"
    assert "impedance_table" not in st and "impedance_table" not in built["stackup"]
    new = {"source", "source_basis", "source_recorded"}
    assert new <= set(st)
    # everything else is what stackup_record wrote before SR-3112
    assert set(st) - new == {
        "determined", "status", "name", "fab", "fab_name", "determined_by", "fab_profile",
        "pcb", "select_at_order", "fab_default", "notes", "compared_with", "copper_layers",
        "board_thickness_mm", "board_layers", "catalog", "detail", "impedance",
        "order_note", "warnings",
        "catalog_age"}                          # #748
    note = (tmp / "fab" / NOTE).read_text()
    assert "Impedance table" not in note
    added = [ln for ln in note.splitlines() if ln.startswith("Stackup chosen by: default")]
    assert len(added) == 1


def test_a_record_the_layers_no_longer_match_is_not_believed(tmp_path):
    _build(_small(layers=4, fab_profile="jlcpcb_4layer", fab_stackup="JLC04161H-7628",
                  stackup_source="recommended"), tmp_path)
    pro = tmp_path / "p.kicad_pro"
    doc = json.loads(pro.read_text())
    doc["text_variables"][fs.NAME_VAR] = "JLC04161H-1080"   # as if edited after the build
    pro.write_text(json.dumps(doc))
    rec = fs.stackup_record(tmp_path / "p.kicad_pcb")
    assert rec["name"] == "JLC04161H-7628"
    assert (rec["source"], rec["source_recorded"]) == ("caller", False)
    assert "no longer equal" in rec["source_basis"]


def test_an_unrecorded_board_is_read_from_its_layers(tmp_path):
    from kicad_mcp.authoring import build_pcb
    from kicad_mcp.authoring.pcb_writer import parse_spec
    for name, board, want in (
            ("dflt", {"layers": 4, "fab_profile": "jlcpcb_4layer"}, "default"),
            ("named", {"layers": 4, "fab_profile": "jlcpcb_4layer",
                       "fab_stackup": "JLC04161H-1080"}, "caller")):
        pcb = tmp_path / f"{name}.kicad_pcb"
        build_pcb(parse_spec(_small(**board)), pcb, emit_project=False)
        rec = fs.stackup_record(pcb)                        # no project beside it
        assert (rec["source"], rec["source_recorded"]) == (want, False), name
