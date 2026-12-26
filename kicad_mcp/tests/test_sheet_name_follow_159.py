"""#159 — ``single_sheet_global_labels="follow"``: a net that never leaves its sheet is
drawn without a global flag, and the board takes the name KiCad gives it there.

The default build (``"one"``) puts one global flag on every sheet-internal net, because
a ``global_label`` is the only label kind under which KiCad keeps the spec's bare name
(measured in ``design/internal_net_flags_159.md``). On the 3-sheet ``sensor_node`` that
is a hex flag on ``LED_A`` and ``MISO`` — two pins and one wire each — and one flag
beside three plain labels on ``RESET``. ``"follow"`` is the opt-in other way round.

Pinned here:

* the rule as a pure function — a sheet-path form of the board's own name and an
  auto-name for an authored net are followed; a different authored name, a split and a
  name another board net holds never are; the default pass is unchanged by ``accept``;
* the knob — ``"follow"`` draws the sheet as ``False`` does, anything else is refused;
* the build — no flag on a sheet-internal net, the pads carry KiCad's names,
  ``netlist_partition`` is ``ok`` with ``renamed == []``, the result names each followed
  net and why, ``--schematic-parity`` has no ``net_conflict``; and the controls:
  ``False`` still reports the rename, the default still flags those nets and follows
  nothing. The two-sheet toy runs per PR; the ``sensor_node`` pair (the issue's own
  design, minutes each) is ``slow``.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest
from silkrein.layout.authoring.pcb import sheet_name_follow as snf

from kicad_mcp.authoring.pcb import auto_net_follow as anf

SPEC = Path(__file__).parent / "data" / "hier_153" / "sensor_node.spec.json"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


# --- the rule ------------------------------------------------------------------------

@pytest.mark.parametrize(("board", "schematic", "why"), [
    ("LED_A", "/power/LED_A", "sheet_label"),
    ("VIN", "/VIN", "sheet_label"),
    ("Net-(J8-Pad5)", "/Net-(J8-Pad5)", "sheet_label"),
    ("LED_A", "Net-(D1-A)", "unnamed_wire"),
    ("LED_A", "/power/LED_B", None),          # a label that says another name
    ("LED_A", "/power/XLED_A", None),         # ... or one that merely ends like it
    ("LED_A", "LED_B", None),
    ("LED_A", "LED_A", None),
    ("Net-(J8-Pad5)", "Net-(J8-Pin_5)", None),   # auto_net_follow's own, on every build
    ("Net-(U2-GND)", "GND", "named_on_sheet"),   # nobody chose the name the board has (#366)
    ("", "/", None),
])
def test_which_names_the_board_may_take(board, schematic, why):
    assert snf.why_followed(board, schematic) == why
    assert snf.accepts(board, schematic) is (why is not None)


def _board(nets: dict, pads: list) -> str:
    """A board in the emitter's dialect: ``nets`` is ``{id: name}``, ``pads`` is
    ``[(ref, pad, net id)]``; one track on net 1."""
    by_ref: dict = {}
    for ref, pad, nid in pads:
        by_ref.setdefault(ref, []).append((pad, nid))
    out = ["(kicad_pcb\n", '\t(net 0 "")\n']
    out += [f'\t(net {i} "{n}")\n' for i, n in sorted(nets.items())]
    for ref, ps in by_ref.items():
        out.append(f'\t(footprint "x"\n\t\t(property "Reference" "{ref}")\n')
        out += [f'\t\t(pad "{p}" smd rect (at 0 0) (net {i} "{nets[i]}"))\n' for p, i in ps]
        out.append("\t)\n")
    out.append("\t(segment (start 0 0) (end 1 0) (net 1))\n)\n")
    return "".join(out)


_NETS = {1: "LED_A", 2: "RESET", 3: "GND", 4: "Net-(J8-Pad5)"}
_PADS = [("R1", "2", 1), ("D1", "2", 1), ("U2", "1", 2), ("SW1", "1", 2), ("D1", "1", 3),
         ("J8", "5", 4), ("R9", "1", 4)]
_PINS = {("R1", "2"): "Net-(D1-A)", ("D1", "2"): "Net-(D1-A)",
         ("U2", "1"): "/mcu/RESET", ("SW1", "1"): "/mcu/RESET", ("D1", "1"): "GND",
         ("J8", "5"): "Net-(J8-Pin_5)", ("R9", "1"): "Net-(J8-Pin_5)"}


def test_the_board_takes_the_sheets_names_and_says_why():
    text, followed = snf.follow_sheet_named_nets(_board(_NETS, _PADS), _PINS)
    assert followed == [
        {"spec_net": "LED_A", "board_net": "Net-(D1-A)", "schematic_net": "Net-(D1-A)",
         "pads": 2, "why": "unnamed_wire"},
        {"spec_net": "RESET", "board_net": "/mcu/RESET", "schematic_net": "/mcu/RESET",
         "pads": 2, "why": "sheet_label"}]
    assert '(net 1 "Net-(D1-A)")' in text and '(net 2 "/mcu/RESET")' in text
    assert '"LED_A"' not in text and '"RESET"' not in text
    assert '(net 3 "GND")' in text
    assert '(net 4 "Net-(J8-Pad5)")' in text, "a pair of auto-names is the other pass's"
    assert "(segment (start 0 0) (end 1 0) (net 1))" in text, "the track keeps its id"


@pytest.mark.parametrize(("pins", "why"), [
    ({("R1", "2"): "/power/LED_B", ("D1", "2"): "/power/LED_B"}, "a label saying another name"),
    ({("R1", "2"): "/power/LED_A", ("D1", "2"): "Net-(D1-A)"}, "a split is SR-1868's"),
    ({("R1", "2"): "GND", ("D1", "2"): "GND"}, "a short onto a net the board has"),
], ids=["other_name", "split", "collision"])
def test_what_is_never_followed(pins, why):
    board = _board(_NETS, _PADS)
    text, followed = snf.follow_sheet_named_nets(board, pins)
    assert followed == [] and text is board, why


def test_two_board_nets_never_land_on_one_name():
    pins = {("R1", "2"): "Net-(X-Pin_1)", ("D1", "2"): "Net-(X-Pin_1)",
            ("U2", "1"): "Net-(X-Pin_1)", ("SW1", "1"): "Net-(X-Pin_1)"}
    board = _board(_NETS, _PADS)
    assert snf.follow_sheet_named_nets(board, pins) == (board, [])


def test_the_default_pass_follows_no_sheet_name():
    """Control: with no ``accept`` the SR-2943 rule is what it was — only the pair of
    auto-names moves."""
    _text, followed = anf.follow_auto_named_nets(_board(_NETS, _PADS), _PINS)
    assert [f["spec_net"] for f in followed] == ["Net-(J8-Pad5)"]
    assert "why" not in followed[0]


def test_the_sync_reports_both_passes_in_one_list(tmp_path, monkeypatch):
    from kicad_mcp.authoring.pcb import schematic_parity_sync as sps
    pcb, sch = tmp_path / "p.kicad_pcb", tmp_path / "p.kicad_sch"
    sch.write_text("(kicad_sch)\n")
    monkeypatch.setattr(sps, "read_schematic_identity", lambda _p: {
        "pin_nets": dict(_PINS), "single_pin_nets": {}, "fields": {}})
    monkeypatch.setattr(sps, "sync_board_text", lambda text, _identity: (text, {}))

    pcb.write_text(_board(_NETS, _PADS))
    off = sps.sync_board_to_schematic(sch, pcb, follow_auto_names=True)
    assert [f["spec_net"] for f in off["auto_names_followed"]] == ["Net-(J8-Pad5)"]
    assert {r["board_net"] for r in off["net_names"]["renamed"]} == {"LED_A", "RESET"}

    pcb.write_text(_board(_NETS, _PADS))
    on = sps.sync_board_to_schematic(sch, pcb, follow_auto_names=True, follow_sheet_names=True)
    assert [(f["spec_net"], f.get("why")) for f in on["auto_names_followed"]] == [
        ("LED_A", "unnamed_wire"), ("Net-(J8-Pad5)", None), ("RESET", "sheet_label")]
    assert on["net_names"]["renamed"] == []


# --- the knob ------------------------------------------------------------------------

def test_follow_draws_the_sheet_as_false_does_and_a_typo_is_refused():
    from kicad_mcp.authoring.sch.hierarchy import sheet_local_promotion_mode
    assert snf.MODE == "follow"
    assert sheet_local_promotion_mode("follow") is False
    assert sheet_local_promotion_mode("one") == "one"
    with pytest.raises(ValueError, match="'follow'"):
        sheet_local_promotion_mode("followed")


# --- through the build ---------------------------------------------------------------

def _labels(sch: Path) -> dict:
    text = sch.read_text()
    return {"global": sorted(re.findall(r'\(global_label "([^"]+)"', text)),
            "local": sorted(re.findall(r'\t\(label "([^"]+)"', text))}


def _parity_conflicts(pcb: str, tmp: Path) -> list:
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(Path(pcb), report_path=tmp / "parity.json",
                         schematic_parity=True).report or {}
    return [i for i in rep.get("schematic_parity") or [] if i["type"] == "net_conflict"]


@needs_cli
def test_follow_on_a_two_sheet_toy_the_names_agree_and_no_flag_is_drawn(tmp_path):
    """The per-PR tier's build (~20 s): ``two_sheet_signal_clean`` has one net on each
    sheet that never leaves it, drawn with plain labels."""
    from kicad_mcp.authoring.project_builder import build_project
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    spec = gh.load_hier_spec("two_sheet_signal_clean")
    res = build_project(spec, str(tmp_path), project_name="toy",
                        single_sheet_global_labels="follow")
    for sheet, net in (("sheet_a", "LOAD_A"), ("sheet_b", "LOAD_B")):
        labels = _labels(tmp_path / f"{sheet}.kicad_sch")
        assert net not in labels["global"] and net in labels["local"]
    rep = res["netlist_partition"]
    assert rep["ok"] is True and rep["renamed"] == []
    assert [(f["spec_net"], f["board_net"], f["why"]) for f in rep["auto_names_followed"]] == [
        ("LOAD_A", "/sheet_a/LOAD_A", "sheet_label"),
        ("LOAD_B", "/sheet_b/LOAD_B", "sheet_label")]
    assert res["schematic_sync"]["auto_names_followed"] == rep["auto_names_followed"]
    assert _parity_conflicts(str(tmp_path / "toy.kicad_pcb"), tmp_path) == []


@needs_cli
def test_false_on_the_same_toy_still_reports_the_rename(tmp_path):
    """Control: ``False`` draws the same sheets and renames nothing on the board, so
    the two nets are a ``renamed`` finding and KiCad's parity check has conflicts —
    what ``"follow"`` exists to remove."""
    from kicad_mcp.authoring.project_builder import build_project
    from kicad_mcp.authoring.sch_gd.verification import golden as gh
    spec = gh.load_hier_spec("two_sheet_signal_clean")
    res = build_project(spec, str(tmp_path), project_name="toy",
                        single_sheet_global_labels=False)
    rep = res["netlist_partition"]
    assert rep["ok"] is False and not rep.get("auto_names_followed")
    assert sorted(r["board_net"] for r in rep["renamed"]) == ["LOAD_A", "LOAD_B"]
    assert _parity_conflicts(str(tmp_path / "toy.kicad_pcb"), tmp_path)


@needs_cli
@pytest.mark.slow
def test_follow_on_sensor_node_no_flag_on_an_internal_net_and_the_names_agree(tmp_path):
    from kicad_mcp.authoring.pcb.schematic_parity_sync import read_board_pad_nets
    from kicad_mcp.authoring.project_builder import build_project
    spec = json.loads(SPEC.read_text())
    res = build_project(spec, str(tmp_path), project_name="sensor_node",
                        single_sheet_global_labels="follow")

    # No sheet draws a global flag: SDA / SCL are hierarchical, the rest never leave.
    for sheet in ("power", "mcu", "sensor"):
        assert _labels(tmp_path / f"{sheet}.kicad_sch")["global"] == [], sheet
    assert _labels(tmp_path / "mcu.kicad_sch")["local"].count("RESET") >= 3
    assert all("one_global_label" not in s for s in res["sub_sheets"])

    rep = res["netlist_partition"]
    assert rep["ok"] is True and rep["renamed"] == [] and not rep["merged"] and not rep["split"]
    followed = {f["spec_net"]: f for f in rep["auto_names_followed"]}
    assert set(followed) == {"LED_A", "MISO", "RESET", "VBUS"}
    assert followed["RESET"]["board_net"] == "/mcu/RESET"
    assert followed["RESET"]["why"] == "sheet_label"
    assert followed["VBUS"]["board_net"] == "/power/VBUS"
    for wired in ("LED_A", "MISO"):
        assert followed[wired]["why"] == "unnamed_wire"
        assert anf.is_auto_name(followed[wired]["board_net"])
    assert not [w for w in res["warnings"] if "net name" in w]

    pads = read_board_pad_nets((tmp_path / "sensor_node.kicad_pcb").read_text())
    on_board = {n for names in pads.values() for n in names}
    assert {f["board_net"] for f in followed.values()} <= on_board
    assert not {"LED_A", "MISO", "RESET", "VBUS"} & on_board
    assert {"SDA", "SCL", "GND", "+3V3"} <= on_board, "cross-sheet and power names stay bare"
    assert _parity_conflicts(str(tmp_path / "sensor_node.kicad_pcb"), tmp_path) == []


@needs_cli
@pytest.mark.slow
def test_the_default_still_flags_them_and_follows_nothing(tmp_path):
    """Control, and the #159 finding itself: under ``"one"`` LED_A and MISO — one wire
    each — carry a global flag, and RESET one flag beside plain labels."""
    from kicad_mcp.authoring.project_builder import build_project
    spec = json.loads(SPEC.read_text())
    res = build_project(spec, str(tmp_path), project_name="sensor_node")
    assert "LED_A" in _labels(tmp_path / "power.kicad_sch")["global"]
    mcu = _labels(tmp_path / "mcu.kicad_sch")
    assert {"MISO", "RESET"} <= set(mcu["global"]) and "RESET" in mcu["local"]
    rep = res["netlist_partition"]
    assert rep["ok"] is True and rep["renamed"] == [] and not rep.get("auto_names_followed")


def test_a_reader_with_no_build_result_finds_the_sheet_path_form_on_the_board():
    """``board_net_names.followed_names`` reads the map back off the board (SR-3170).
    The sheet-path form is found that way; an authored net left under an AUTO-name is
    not (off the board alone it reads as a rename, which SR-3170 never follows) and
    needs the build result's list."""
    from silkrein.layout.authoring.pcb import board_net_names as bnn
    spec = {"nets": [
        {"name": "LED_A", "nodes": [["R1", "2"], ["D1", "2"]]},
        {"name": "RESET", "nodes": [["U2", "1"], ["SW1", "1"]]},
        {"name": "GND", "nodes": [["D1", "1"]]},
        {"name": "Net-(J8-Pad5)", "nodes": [["J8", "5"], ["R9", "1"]]}]}
    text, followed = snf.follow_sheet_named_nets(_board(_NETS, _PADS), _PINS)
    assert bnn.followed_names(spec, text) == {"RESET": "/mcu/RESET"}
    assert bnn.followed_names(spec, text, followed) == {
        "LED_A": "Net-(D1-A)", "RESET": "/mcu/RESET"}
    assert bnn.followed_names(spec, _board(_NETS, _PADS)) == {}
