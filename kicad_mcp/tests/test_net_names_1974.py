"""SR-1974 — the build compares the schematic's net NAMES with the board's.

``netlist_partition`` (SR-1868) is name-independent by design: it asks whether the
schematic groups the pins the way the spec does. SR-1967 showed what that leaves
out — one ``label`` step made the schematic call a rail ``/+3V3`` while the
board said ``+3V3``; the partition was ``ok``, ERC was clean, and
``kicad-cli pcb drc --schematic-parity`` had 28 ``net_conflict`` items.

The name half reads the same kicad-cli netlist the SR-1797 sync already exports
and the board text that sync just wrote, pad by pad. These tests pin:

* the pure comparison — exact names, grouped per (schematic, board) pair, and
  what it counts without calling a finding;
* a clean build reports no rename, flat and hierarchical — and the oracle
  (``--schematic-parity``) agrees;
* a renamed build is NOT ``ok``, says which net / both names / how many pins,
  warns, and counts the same pads the oracle does — through the library and
  through the MCP tool;
* SR-1967's own shape, with the classifier override it removed put back;
* SR-1997: a ``net_style="hierarchical"`` net is named bare on both sides — the
  root-sheet rail label is a global label, which outranks the sheet pins KiCad
  would otherwise name the net ``/NAME`` from — and the opt-out keeps the path;
* a board-only build says the check did not run, and never ``ok``.
"""
from __future__ import annotations

import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import netlist_partition as NP
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb import schematic_parity_sync as sps
from kicad_mcp.authoring.sch_gd.verification.golden import load_spec
from kicad_mcp.tools.authoring import build_project as _mcp_build_project

_DATA = Path(__file__).parent / "datasets"
_needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _pads(**pads):
    return {tuple(k.split("_")): frozenset(v) for k, v in pads.items()}


# --- the pure comparison -----------------------------------------------------

def test_equal_names_are_not_a_finding():
    rep = NP.compare_net_names(
        {("R1", "1"): "VIN", ("R1", "2"): "Net-(R1-Pad2)", ("U1", "7"): "unconnected-(U1-NC-Pad7)",
         ("U1", "1"): "/amp/FB"},
        _pads(R1_1=["VIN"], R1_2=["Net-(R1-Pad2)"], U1_7=["unconnected-(U1-NC-Pad7)"],
              U1_1=["/amp/FB"]))
    assert rep == {"names_checked": True, "renamed": [], "pins_compared": 4,
                   "pins_without_pad": 0, "pads_without_pin": 0}


def test_a_rename_is_grouped_per_net_with_both_names_and_a_pin_count():
    """SR-1967's shape: every pin of the rail differs the same way — ONE entry."""
    sch = {(f"C{i}", "1"): "/+3V3" for i in range(1, 13)}
    sch[("R1", "1")] = "Net-(U1-FB)"
    board = {pin: frozenset({"+3V3"}) for pin in sch}
    board[("R1", "1")] = frozenset({"FB"})
    rep = NP.compare_net_names(sch, board)
    assert [(r["schematic_net"], r["board_net"], r["pins"]) for r in rep["renamed"]] == [
        ("/+3V3", "+3V3", 12), ("Net-(U1-FB)", "FB", 1)]
    assert len(rep["renamed"][0]["sample"]) == 8          # a sample, not 12 pins
    assert rep["renamed"][0]["sample"][0] == "C1.1"


def test_nothing_is_normalised():
    """A leading slash, a sheet path, a case change: each is ``net_conflict`` to
    KiCad, so each is a finding here."""
    rep = NP.compare_net_names(
        {("A", "1"): "/VIN", ("B", "1"): "/amp/OUT", ("C", "1"): "Vref"},
        _pads(A_1=["VIN"], B_1=["OUT"], C_1=["VREF"]))
    assert {(r["schematic_net"], r["board_net"]) for r in rep["renamed"]} == {
        ("/VIN", "VIN"), ("/amp/OUT", "OUT"), ("Vref", "VREF")}


def test_a_netless_pad_of_a_named_pin_is_a_finding():
    rep = NP.compare_net_names({("U1", "7"): "unconnected-(U1-NC-Pad7)"}, _pads(U1_7=[""]))
    assert rep["renamed"] == [{"schematic_net": "unconnected-(U1-NC-Pad7)", "board_net": "",
                               "pins": 1, "sample": ["U1.7"]}]
    assert "NO net on the board" in NP.net_name_warnings(rep)[0]


def test_a_repeated_pad_number_must_agree_on_every_pad():
    """A footprint may carry a pad number twice (a split thermal pad). All of them
    on the schematic's net is clean; one of them on another net is a finding."""
    sch = {("U1", "9"): "GND"}
    assert not NP.compare_net_names(sch, _pads(U1_9=["GND"]))["renamed"]
    rep = NP.compare_net_names(sch, _pads(U1_9=["GND", "AGND"]))
    assert [(r["board_net"], r["pins"]) for r in rep["renamed"]] == [("AGND", 1)]


def test_a_pin_without_a_pad_and_a_pad_without_a_pin_are_counted_not_found():
    rep = NP.compare_net_names({("Q1", "B"): "BIAS", ("R1", "1"): "BIAS"},
                               _pads(Q1_1=[""], R1_1=["BIAS"], H1_1=[""]))
    assert rep["renamed"] == []
    assert (rep["pins_compared"], rep["pins_without_pad"], rep["pads_without_pin"]) == (1, 1, 2)


# --- folding it into the partition report ------------------------------------

_CLEAN = {"checked": True, "ok": True, "spec_nets": 1, "merged": [], "split": [],
          "unverified_pins": 0}


def test_a_rename_makes_the_partition_report_not_ok():
    names = NP.compare_net_names({("R1", "1"): "/A"}, _pads(R1_1=["A"]))
    rep = NP.with_net_names(_CLEAN, names)
    assert rep["ok"] is False and rep["merged"] == [] and rep["split"] == []
    assert rep["renamed"][0]["schematic_net"] == "/A"
    assert _CLEAN["ok"] is True and "renamed" not in _CLEAN          # not mutated
    (line,) = NP.partition_warnings(rep)
    assert line.startswith("net name mismatch: schematic net '/A' is 'A' on the board (1 pin")


def test_clean_names_leave_ok_alone_and_a_short_stays_a_short():
    names = NP.compare_net_names({("R1", "1"): "A"}, _pads(R1_1=["A"]))
    assert NP.with_net_names(_CLEAN, names)["ok"] is True
    assert NP.partition_warnings(NP.with_net_names(_CLEAN, names)) == []
    assert NP.with_net_names({**_CLEAN, "ok": False}, names)["ok"] is False


def test_names_that_were_not_compared_are_said_and_never_ok_by_omission():
    rep = NP.with_net_names(_CLEAN, None)
    assert rep["names_checked"] is False and "renamed" not in rep
    assert NP.partition_warnings(rep) == [
        "net names NOT compared with the board: no board was compared"]
    # an unchecked partition has no ``ok`` to flip, with or without names
    off = NP.with_net_names({"checked": False, "reason": "x"},
                            NP.compare_net_names({("R1", "1"): "/A"}, _pads(R1_1=["A"])))
    assert "ok" not in off and off["names_checked"] and off["renamed"]
    assert [w.split(":")[0] for w in NP.partition_warnings(off)] == [
        "netlist partition NOT checked", "net name mismatch"]


def test_the_warning_list_is_bounded_and_the_report_is_not():
    sch = {(f"R{i}", "1"): f"/N{i}" for i in range(20)}
    rep = NP.compare_net_names(sch, {p: frozenset({n[1:]}) for p, n in sch.items()})
    lines = NP.net_name_warnings(rep)
    assert len(rep["renamed"]) == 20 and len(lines) == 7
    assert lines[-1] == ("net name mismatch: 14 more renamed net(s), 14 pin(s) — see "
                         "netlist_partition.renamed")


# --- reading the board -------------------------------------------------------

_BOARD = '''(kicad_pcb
\t(net 0 "")
\t(net 1 "VIN")
\t(footprint "R"
\t\t(property "Reference" "R1"
\t\t\t(at 0 0 0)
\t\t)
\t\t(property "Value" "10k (1%)"
\t\t\t(at 0 0 0)
\t\t)
\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 1 "VIN"))
\t\t(pad "2" smd rect (at 1 0) (size 1 1) (layers "F.Cu") (net 0 ""))
\t\t(pad "3" smd rect (at 2 0) (size 1 1) (layers "F.Cu"))
\t\t(pad "" np_thru_hole circle (at 3 0) (size 1 1) (layers "*.Cu"))
\t\t(pad "4" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net "a \\"q\\" b"))
\t)
)
'''


def test_read_board_pad_nets():
    assert sps.read_board_pad_nets(_BOARD) == {
        ("R1", "1"): frozenset({"VIN"}), ("R1", "2"): frozenset({""}),
        ("R1", "3"): frozenset({""}), ("R1", "4"): frozenset({'a "q" b'})}


# --- through the build -------------------------------------------------------

def _net_conflict_pads(pcb: str, tmp: Path) -> int:
    """The oracle: ``--schematic-parity``'s per-pad name conflicts. (KiCad files a
    pin with NO pad under the same ``net_conflict`` type — "No pad found for pin
    …" — which is the SR-415 pin/pad agreement, not a name.)"""
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(Path(pcb), report_path=tmp / "parity.json",
                         schematic_parity=True).report or {}
    return sum(1 for i in rep.get("schematic_parity") or []
               if i["type"] == "net_conflict" and i["description"].startswith("Pad "))


@_needs_cli
def test_a_clean_build_reports_no_rename_and_parity_agrees(tmp_path):
    res = pb.build_project(load_spec("rc_lowpass"), tmp_path, project_name="p")
    rep = res["netlist_partition"]
    assert rep["checked"] and rep["ok"] is True
    assert rep["names_checked"] is True and rep["renamed"] == []
    assert rep["pins_compared"] == 12 and rep["pins_without_pad"] == 0
    assert not [w for w in res["warnings"] if "net name" in w]
    assert "net_names" not in res["schematic_sync"]            # its own shape is kept
    assert _net_conflict_pads(res["files"]["pcb"], tmp_path) == 0


@_needs_cli
@pytest.mark.parametrize("build", [pb.build_project, _mcp_build_project],
                         ids=["library", "mcp_tool"])
def test_a_renamed_build_is_not_ok_and_says_what_differs(tmp_path, build):
    """``single_sheet_global_labels=False`` leaves every label LOCAL, which KiCad
    names ``/V_IN`` — and a label-less wire ``Net-(…)`` — while the board keeps
    the spec's names. Before SR-1974 this returned ``netlist_partition.ok: True``."""
    res = build(load_spec("rc_lowpass"), str(tmp_path), project_name="p",
                single_sheet_global_labels=False)
    rep = res["netlist_partition"]
    assert rep["merged"] == [] and rep["split"] == []          # the PARTITION is right
    assert rep["names_checked"] is True and rep["ok"] is False
    assert {(r["schematic_net"], r["board_net"]) for r in rep["renamed"]} >= {("/V_IN", "V_IN")}
    pins = sum(r["pins"] for r in rep["renamed"])
    assert pins == _net_conflict_pads(res["files"]["pcb"], tmp_path) > 0
    said = [w for w in res["warnings"] if w.startswith("net name mismatch")]
    assert len(said) == len(rep["renamed"]) and "'/V_IN' is 'V_IN'" in "\n".join(said)


@_needs_cli
def test_1967_a_rail_rendered_as_local_labels_is_caught(tmp_path, monkeypatch):
    """SR-1967 itself: put back the classifier override PR SR-1972 removed (a pose
    that ends on ``label`` renders the net as per-pin local labels, rail or not).
    The schematic says ``/+3V3``, the board ``+3V3``; ERC and the partition pass."""
    from kicad_mcp.authoring.sch_gd import glue_stages_wire as G

    spec = json.loads((_DATA / "draw_corpus" / "label_end_fanout" / "spec.json").read_text())
    (hit,) = [n for n in spec["nets"] if n["name"] == "SIG"]
    hit["name"] = "+3V3"

    fixed = pb.build_project(copy.deepcopy(spec), tmp_path / "fixed", project_name="t",
                             preserve_edits=False)
    assert fixed["netlist_partition"]["ok"] is True                    # control: SR-1972 holds
    assert fixed["netlist_partition"]["renamed"] == []

    classify = G.classify_net

    def _as_before_1972(feats, diag=None):
        render = classify(feats, diag=diag)
        if feats.name == "+3V3" and render is G.NetRender.POWER:
            return G.NetRender.LABEL
        return render
    monkeypatch.setattr(G, "classify_net", _as_before_1972)

    res = pb.build_project(copy.deepcopy(spec), tmp_path / "broken", project_name="t",
                           preserve_edits=False)
    rep = res["netlist_partition"]
    assert rep["merged"] == [] and rep["split"] == [] and rep["ok"] is False
    assert rep["renamed"] == [{"schematic_net": "/+3V3", "board_net": "+3V3", "pins": 2,
                               "sample": ["R1.2", "U1.3"]}]
    assert _net_conflict_pads(res["files"]["pcb"], tmp_path) == 2
    assert any("'/+3V3' is '+3V3' on the board (2 pin(s)" in w for w in res["warnings"])


@_needs_cli
def test_a_hierarchical_build_is_clean_and_parity_agrees(tmp_path):
    """Sub-sheet nets. Measured, not assumed: the hierarchy emitter names a
    sheet-local net bare on BOTH sides (no ``/<sheet>/NAME`` appears in any of the
    14 hierarchical builds SR-1974 looked at), so there is no path form to excuse."""
    spec = json.loads((_DATA / "cross_sheet" / "mixed_local_and_global.spec.json").read_text())
    res = pb.build_project(spec, tmp_path, project_name="p")
    assert res["files"]["sub_sheets"], "control: this spec is hierarchical"
    rep = res["netlist_partition"]
    assert rep["names_checked"] is True and rep["renamed"] == [] and rep["ok"] is True
    assert rep["pins_compared"] > 0
    assert _net_conflict_pads(res["files"]["pcb"], tmp_path) == 0


def _hier(spec: dict, net: str) -> dict:
    spec = copy.deepcopy(spec)
    (hit,) = [n for n in spec["nets"] if n["name"] == net]
    hit["net_style"] = "hierarchical"
    return spec


def _erc_by_severity(sch: Path, tmp: Path) -> dict[str, set[str]]:
    from kicad_mcp.cli import KiCadCli
    r = KiCadCli().erc(sch, report_path=tmp / "root.erc.json")
    out: dict[str, set[str]] = {"error": set(), "warning": set()}
    for sheet in (r.report or {}).get("sheets", []):
        for v in sheet.get("violations", []):
            out.setdefault(v["severity"], set()).add(v["type"])
    return out


@_needs_cli
def test_an_explicit_hierarchical_net_is_named_bare_on_both_sides(tmp_path):
    """SR-1997. ``net_style="hierarchical"`` draws sheet pins + hierarchical labels
    on the sub-sheets and one rail wire on the root. That wire used to carry a
    plain ``(label …)`` — a LOCAL label, so KiCad named the net ``/SIG_AB``
    while the board said ``SIG_AB`` (measured on main: one ``renamed`` entry,
    2 ``net_conflict`` pads, and a ``label_dangling`` ERC ERROR on the root).
    A ``(global_label …)`` on that wire outranks the sheet pins in KiCad's
    driver order, so the net is ``SIG_AB`` on both sides and the sub-sheets
    keep the ports the author asked for."""
    spec = _hier(json.loads(
        (_DATA / "cross_sheet" / "mixed_local_and_global.spec.json").read_text()), "SIG_AB")
    res = pb.build_project(spec, tmp_path, project_name="p", preserve_edits=False)
    assert res["files"]["sub_sheets"], "control: this spec is hierarchical"
    sub = {Path(s["path"]).name: Path(s["path"]).read_text()
           for s in res["files"]["sub_sheets"]}
    assert all('(hierarchical_label "SIG_AB"' in t for t in sub.values()), \
        "control: the opt-in still draws ports on every sub-sheet"
    root = Path(res["files"]["sch"]).read_text()
    assert root.count('(pin "SIG_AB" bidirectional') == 2
    assert '(global_label "SIG_AB"\n\t\t(shape bidirectional)' in root
    assert '(label "SIG_AB"' not in root

    rep = res["netlist_partition"]
    assert rep["names_checked"] is True and rep["renamed"] == [] and rep["ok"] is True
    assert not [w for w in res["warnings"] if w.startswith("net name mismatch")]
    assert _net_conflict_pads(res["files"]["pcb"], tmp_path) == 0
    erc = _erc_by_severity(Path(res["files"]["sch"]), tmp_path)
    assert erc["error"] == set(), f"ERC errors: {erc['error']}"
    assert "label_dangling" not in erc["warning"]


@_needs_cli
def test_the_bare_name_opt_out_keeps_kicads_path_name_and_says_so(tmp_path):
    """``bare_sheet_local_net_names=False`` is the documented "give me KiCad's
    sheet-path names" knob (SR-545). It draws no root rail label (SR-2435 dropped
    the local one, which dangled), so KiCad names the net by sheet path, and
    the build reports the disagreement instead of hiding it — the SR-1974
    contract."""
    spec = _hier(json.loads(
        (_DATA / "cross_sheet" / "mixed_local_and_global.spec.json").read_text()), "SIG_AB")
    res = pb.build_project(spec, tmp_path, project_name="p", preserve_edits=False,
                           bare_sheet_local_net_names=False)
    root = Path(res["files"]["sch"]).read_text()
    assert '(label "SIG_AB"' not in root and '(global_label "SIG_AB"' not in root
    rep = res["netlist_partition"]
    assert rep["ok"] is False
    # No label on the root wire: KiCad names the net by the first sub-sheet's
    # hierarchical label, sheet path included.
    renamed = {(r["schematic_net"], r["board_net"]) for r in rep["renamed"]}
    assert ("/sheet_a/SIG_AB", "SIG_AB") in renamed
    pins = sum(r["pins"] for r in rep["renamed"])
    assert pins == _net_conflict_pads(res["files"]["pcb"], tmp_path) > 0


def test_a_board_only_build_says_the_check_did_not_run(tmp_path):
    res = pb.build_project(load_spec("rc_lowpass"), tmp_path, project_name="p",
                           schematic=False)
    rep = res["netlist_partition"]
    assert rep["checked"] is False and "schematic=False" in rep["reason"]
    assert "ok" not in rep and "renamed" not in rep
    assert rep["names_checked"] is False and "no schematic" in rep["names_reason"]
    assert not [w for w in res["warnings"] if "net name" in w or "netlist partition" in w]


@_needs_cli
def test_a_board_only_rebuild_is_held_to_the_schematic_beside_it(tmp_path):
    """The SR-1728 loop: the schematic stays, the board is rebuilt. The SR-1797 sync
    reads that schematic anyway, so the names are compared — and a spec whose net
    was renamed since is caught, still without an ``ok``."""
    spec = load_spec("rc_lowpass")
    pb.build_project(spec, tmp_path, project_name="p", sheet_layout="search")
    same = pb.build_project(spec, tmp_path, project_name="p", schematic=False)
    rep = same["netlist_partition"]
    assert rep["checked"] is False and "ok" not in rep
    assert rep["names_checked"] is True and rep["renamed"] == []

    moved = copy.deepcopy(spec)
    (hit,) = [n for n in moved["nets"] if n["name"] == "V_IN"]
    hit["name"] = "V_SRC"
    res = pb.build_project(moved, tmp_path, project_name="p", schematic=False)
    rep = res["netlist_partition"]
    assert "ok" not in rep
    assert [(r["schematic_net"], r["board_net"]) for r in rep["renamed"]] == [("V_IN", "V_SRC")]
    assert any(w.startswith("net name mismatch") for w in res["warnings"])


# --- the one name the XML netlist spells differently from KiCad ---------------

def test_only_an_unconnected_name_is_re_escaped():
    assert sps._as_kicad_stores("unconnected-(U1-PA13/SWDIO-Pad34)") == \
        "unconnected-(U1-PA13{slash}SWDIO-Pad34)"
    for kept in ("/amp/FB", "/VIN", "Net-(R1-Pad1)", "+3V3", "unconnected-(U1-NC-Pad7)"):
        assert sps._as_kicad_stores(kept) == kept


@_needs_cli
def test_a_slash_in_a_no_connect_pins_name_is_not_a_parity_conflict(tmp_path):
    """Found measuring the corpus for this check (``debug_header_bdm26``, 2 pads):
    kicad-cli's XML netlist un-escapes ``unconnected-(U1-PA13{slash}SWDIO-Pad3)``,
    the SR-1797 sync wrote the un-escaped spelling onto the pad, and parity called
    it a ``net_conflict`` — one the comparison could not see either, having read
    both sides from the same XML."""
    spec = json.loads((_DATA / "draw_corpus" / "label_end_fanout" / "spec.json").read_text())
    spec.pop("draw")
    spec["_lib_symbols"]["TOY:CONS4"] = spec["_lib_symbols"]["TOY:CONS4"].replace(
        '(name "OUT"', '(name "PA13/SWDIO"')
    for net in spec["nets"]:
        net["nodes"] = [n for n in net["nodes"] if n != ["U1", "3"]]
    res = pb.build_project(spec, tmp_path, project_name="t", preserve_edits=False)
    board = Path(res["files"]["pcb"]).read_text()
    assert '"unconnected-(U1-PA13{slash}SWDIO-Pad3)"' in board
    assert "PA13/SWDIO-Pad3" not in board
    assert res["netlist_partition"]["renamed"] == []
    assert _net_conflict_pads(res["files"]["pcb"], tmp_path) == 0
