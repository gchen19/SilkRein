"""#157 — ``schematic_to_spec``: an existing schematic as a circuit spec, with
KiCad's netlist as the check.

* the pure half (no kicad-cli): ``netlist_check`` on hand-written netlists —
  an exact spec, a short, an open, a missing part, a repeated reference;
* the oracle (kicad-cli) on a hand-written hierarchy that has what the
  drawing extractor cannot read — a sheet file drawn TWICE and a NESTED sheet
  in a sub-directory — and on ``solar_charger`` (115 parts, human-drawn);
* the MCP seam: the registered tool, its group, ``out_path``, the inline
  limit, the legacy ``.sch`` refusal and workspace confinement.
"""
from __future__ import annotations

import asyncio
import json
import shutil
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from silkrein.schematic.authoring.sch_to_spec import (
    netlist_check,
    sch_to_spec,
    sheet_files,
)

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")


# --- netlist_check, pure ---------------------------------------------------------

def _nl(comps: list[str], nets: dict[str, list[tuple[str, str]]]) -> ET.Element:
    c = "".join(f'<comp ref="{r}"/>' for r in comps)
    n = "".join(
        f'<net name="{name}">' + "".join(f'<node ref="{r}" pin="{p}"/>' for r, p in nodes)
        + "</net>" for name, nodes in nets.items())
    return ET.fromstring(f"<export><components>{c}</components><nets>{n}</nets></export>")


_KICAD = _nl(["R1", "R2", "U1", "#PWR01"], {
    "VIN": [("R1", "1"), ("U1", "1"), ("#PWR01", "1")],
    "MID": [("R1", "2"), ("R2", "1")],
    "GND": [("R2", "2"), ("U1", "2")],
    "unconnected-(U1-Pad3)": [("U1", "3")],
})
_PARTS = [{"ref": "R1"}, {"ref": "R2"}, {"ref": "U1"}]


def _spec(nets: dict[str, list], parts=None) -> dict:
    return {"parts": parts or _PARTS,
            "nets": [{"name": k, "nodes": [list(n) for n in v]} for k, v in nets.items()]}


def test_check_is_exact_when_partition_and_parts_agree_whatever_the_names():
    r = netlist_check(_spec({"a": [("R1", "1"), ("U1", "1")], "b": [("R1", "2"), ("R2", "1")],
                             "c": [("R2", "2"), ("U1", "2")]}), _KICAD)
    assert r["exact"] and r["parts"]["exact"] and r["nets"]["exact"]
    assert r["nets"]["kicad"] == r["nets"]["spec"] == r["nets"]["identical"] == 3


def test_check_names_a_short_an_open_and_a_missing_pin():
    short = netlist_check(_spec({"a": [("R1", "1"), ("U1", "1"), ("R1", "2"), ("R2", "1")],
                                 "c": [("R2", "2"), ("U1", "2")]}), _KICAD)
    assert not short["exact"] and short["nets"]["spec_shorts"] == 1
    assert short["nets"]["shorts_sample"][0]["kicad_nets"] == ["MID", "VIN"]

    opened = netlist_check(_spec({"a": [("R1", "1")], "a2": [("U1", "1")],
                                  "b": [("R1", "2"), ("R2", "1")],
                                  "c": [("R2", "2"), ("U1", "2")]}), _KICAD)
    assert not opened["exact"] and opened["nets"]["spec_opens"] == 1
    assert opened["nets"]["opens_sample"][0]["kicad_net"] == "VIN"

    missing = netlist_check(_spec({"b": [("R1", "2"), ("R2", "1")],
                                   "c": [("R2", "2"), ("U1", "2")]}), _KICAD)
    assert not missing["exact"] and missing["nets"]["pins_missing"] == 2
    assert missing["nets"]["pins_missing_sample"] == ["R1.1", "U1.1"]


def test_check_counts_missing_parts_and_repeated_references():
    nets = {"a": [("R1", "1"), ("U1", "1")], "b": [("R1", "2"), ("R2", "1")],
            "c": [("R2", "2"), ("U1", "2")]}
    gone = netlist_check(_spec(nets, [{"ref": "R1"}, {"ref": "U1"}]), _KICAD)
    assert not gone["exact"] and gone["parts"]["missing_sample"] == ["R2"]
    assert gone["nets"]["exact"]                 # the nets alone would have passed
    twice = netlist_check(_spec(nets, [*_PARTS, {"ref": "U1"}]), _KICAD)
    assert not twice["exact"] and twice["parts"]["duplicate_sample"] == ["U1"]
    units = netlist_check(_spec(nets, [{"ref": "R1"}, {"ref": "R2"},
                                       {"ref": "U1", "unit": 1}, {"ref": "U1", "unit": 2}]),
                          _KICAD)
    assert units["exact"]                        # two UNITS of one part are one part


# --- a hand-written hierarchy: a sheet drawn twice, and a nested sheet ------------

_FX = "(effects (font (size 1.27 1.27)))"
_HID = "(effects (font (size 1.27 1.27)) (hide yes))"
# tab-indented, as KiCad 8+ writes it: the embedded-library scan reads that form
_LIB = f"""(lib_symbols
		(symbol "Device:R" (pin_numbers (hide yes)) (pin_names (offset 0))
			(exclude_from_sim no) (in_bom yes) (on_board yes)
			(property "Reference" "R" (at 2 0 90) {_FX})
			(property "Value" "R" (at 0 0 90) {_FX})
			(property "Footprint" "" (at 0 0 0) {_HID})
			(symbol "R_0_1" (rectangle (start -1.016 -2.54) (end 1.016 2.54)
				(stroke (width 0.254) (type default)) (fill (type none))))
			(symbol "R_1_1"
				(pin passive line (at 0 3.81 270) (length 1.27)
					(name "~" {_FX}) (number "1" {_FX}))
				(pin passive line (at 0 -3.81 90) (length 1.27)
					(name "~" {_FX}) (number "2" {_FX}))))
	)"""


def _sym(uuid, x, y, paths):
    """paths: [(instance path, ref)] — the LAST one is also the Reference property."""
    inst = "".join(f'(path "{p}" (reference "{r}") (unit 1))' for p, r in paths)
    ref = paths[-1][1]
    return f"""
  (symbol (lib_id "Device:R") (at {x} {y} 0) (unit 1) (exclude_from_sim no)
    (in_bom yes) (on_board yes) (dnp no) (uuid "{uuid}")
    (property "Reference" "{ref}" (at {x + 2} {y} 0) {_FX})
    (property "Value" "1k" (at {x + 2} {y + 2} 0) {_FX})
    (property "Footprint" "Resistor_SMD:R_0603_1608Metric" (at {x} {y} 0) {_HID})
    (pin "1" (uuid "{uuid}-p1")) (pin "2" (uuid "{uuid}-p2"))
    (instances (project "t" {inst})))"""


def _sheet_block(uuid, name, file, x, y, pins, paths):
    ps = "".join(
        f'(pin "{n}" passive (at {x} {y + 2.54 * (i + 1)} 180) (uuid "{uuid}-pin{i}") {_FX})'
        for i, n in enumerate(pins))
    inst = "".join(f'(path "{p}" (page "{i + 2}"))' for i, p in enumerate(paths))
    return f"""
  (sheet (at {x} {y}) (size 20 10) (stroke (width 0.1524) (type solid))
    (fill (color 0 0 0 0.0)) (uuid "{uuid}")
    (property "Sheetname" "{name}" (at {x} {y - 1} 0) {_FX})
    (property "Sheetfile" "{file}" (at {x} {y + 11} 0) {_FX})
    {ps}
    (instances (project "t" {inst})))"""


def _wire(x1, y1, x2, y2, u):
    return (f"\n  (wire (pts (xy {x1} {y1}) (xy {x2} {y2})) "
            f'(stroke (width 0) (type default)) (uuid "{u}"))')


def _hlabel(name, x, y, u):
    return (f'\n  (hierarchical_label "{name}" (shape passive) (at {x} {y} 180) '
            f'{_FX} (uuid "{u}"))')


def _doc(uuid, body, root=False):
    tail = '\n  (sheet_instances (path "/" (page "1")))' if root else ""
    return ('(kicad_sch (version 20250114) (generator "eeschema") (generator_version "9.0") '
            f'(uuid "{uuid}")\n  (paper "A4")\n\t{_LIB}{body}{tail}\n  (embedded_fonts no))\n')


_R, _A, _B = ("00000000-0000-0000-0000-00000000000" + c for c in "123")
_C = "cccccccc-0000-0000-0000-00000000000c"


def _project(d: Path) -> Path:
    """root (R1) draws chan.kicad_sch twice (CH_A: R10, CH_B: R20); each
    draws sub/leaf.kicad_sch (R11 R12 / R21 R22). Hierarchical pins only."""
    d.mkdir(parents=True, exist_ok=True)
    # root: R1 (pin 1 -> sheet pin IN of CH_A and of CH_B), R1.2 unconnected
    root = (_sym("aaaaaaaa-0000-0000-0000-000000000001", 50.8, 50.8, [(f"/{_R}", "R1")])
            + _wire(50.8, 46.99, 101.6, 46.99, "w1") + _wire(101.6, 46.99, 101.6, 53.34, "w2")
            + _wire(101.6, 53.34, 101.6, 83.82, "w3")
            + _sheet_block(_A, "CH_A", "chan.kicad_sch", 101.6, 50.8, ["IN"], [f"/{_R}/{_A}"])
            + _sheet_block(_B, "CH_B", "chan.kicad_sch", 101.6, 81.28, ["IN"], [f"/{_R}/{_B}"]))
    # chan (drawn twice): R? pin1 on IN, pin2 -> nested sheet "leaf" pin X
    chan = (_sym("bbbbbbbb-0000-0000-0000-000000000001", 50.8, 50.8,
                [(f"/{_R}/{_A}", "R10"), (f"/{_R}/{_B}", "R20")])
            + _hlabel("IN", 50.8, 46.99, "h1")
            + _wire(50.8, 54.61, 101.6, 54.61, "w4") + _wire(101.6, 54.61, 101.6, 53.34, "w5")
            + _sheet_block(_C, "LEAF", "sub/leaf.kicad_sch", 101.6, 50.8, ["X"],
                           [f"/{_R}/{_A}/{_C}", f"/{_R}/{_B}/{_C}"]))
    leaf = (_sym("dddddddd-0000-0000-0000-000000000001", 50.8, 50.8,
                [(f"/{_R}/{_A}/{_C}", "R11"), (f"/{_R}/{_B}/{_C}", "R21")])
            + _sym("dddddddd-0000-0000-0000-000000000002", 60.96, 50.8,
                  [(f"/{_R}/{_A}/{_C}", "R12"), (f"/{_R}/{_B}/{_C}", "R22")])
            + _hlabel("X", 50.8, 46.99, "h2")
            + _wire(50.8, 54.61, 60.96, 54.61, "w6"))
    (d / "sub").mkdir(exist_ok=True)
    (d / "root.kicad_sch").write_text(_doc(_R, root, root=True))
    (d / "chan.kicad_sch").write_text(_doc("11111111-0000-0000-0000-000000000002", chan))
    (d / "sub" / "leaf.kicad_sch").write_text(_doc("11111111-0000-0000-0000-000000000003", leaf))
    return d / "root.kicad_sch"


def test_sheet_files_walks_nested_and_repeated_sheets(tmp_path):
    root = _project(tmp_path / "p")
    assert sheet_files(root) == {
        "/": "root.kicad_sch", "/CH_A/": "chan.kicad_sch", "/CH_B/": "chan.kicad_sch",
        "/CH_A/LEAF/": "sub/leaf.kicad_sch", "/CH_B/LEAF/": "sub/leaf.kicad_sch"}


@needs_cli
def test_kicad_read_is_exact_on_repeated_and_nested_sheets(tmp_path):
    r = sch_to_spec(_project(tmp_path / "p"))
    assert r["ok"] and r["nets_from"] == "kicad"
    # #767: R1 sits on the root beside four named sheets, and the read says what a
    # rebuild of that shape does. Nothing else is warned about.
    (w,) = r["warnings"]
    assert w.startswith("1 part(s) are drawn on the root sheet and carry `sheet: null` "
                        "beside 4 named sheet(s)")
    assert r["netlist_check"]["checked"] and r["netlist_check"]["exact"]
    spec = r["spec"]
    assert {p["ref"]: p["sheet"] for p in spec["parts"]} == {
        "R1": None, "R10": "CH_A", "R20": "CH_B",
        "R11": "CH_A__LEAF", "R12": "CH_A__LEAF", "R21": "CH_B__LEAF", "R22": "CH_B__LEAF"}
    assert {p["symbol"] for p in spec["parts"]} == {"Device:R"} == set(spec["_lib_symbols"])
    assert all(p["footprint"] == "Resistor_SMD:R_0603_1608Metric" for p in spec["parts"])
    assert all("at_mm" not in p for p in spec["parts"])
    nets = {frozenset(map(tuple, n["nodes"])) for n in spec["nets"]}
    assert nets == {
        frozenset({("R1", "1"), ("R10", "1"), ("R20", "1")}),     # one net through both
        frozenset({("R10", "2"), ("R11", "1")}), frozenset({("R20", "2"), ("R21", "1")}),
        frozenset({("R11", "2"), ("R12", "2")}), frozenset({("R21", "2"), ("R22", "2")})}
    assert all(not n["name"].startswith(("/", "unconnected-")) for n in spec["nets"])
    assert [(s["path"], s["depth"], s["file"], s["parts"]) for s in r["sheets"]] == [
        ("/", 0, "root.kicad_sch", 1), ("/CH_A/", 1, "chan.kicad_sch", 1),
        ("/CH_A/LEAF/", 2, "sub/leaf.kicad_sch", 2), ("/CH_B/", 1, "chan.kicad_sch", 1),
        ("/CH_B/LEAF/", 2, "sub/leaf.kicad_sch", 2)]
    assert spec["_meta"]["missing_symbols"] == [] == spec["_meta"]["unresolved_parts"]


@needs_cli
def test_drawing_read_of_the_same_project_is_reported_inexact(tmp_path):
    """What the drawing extractor does with a repeated, nested hierarchy is
    measured here, not asserted to be right: the result must SAY it is wrong."""
    r = sch_to_spec(_project(tmp_path / "p"), nets_from="drawing")
    assert r["ok"] and r["nets_from"] == "drawing"
    chk = r["netlist_check"]
    assert chk["checked"] and not chk["exact"]
    # the leaf sheets are not walked, and CH_A / CH_B share one reference
    assert chk["parts"]["missing_in_spec"] >= 4 and chk["parts"]["duplicate_refs"] == 1
    assert any("does not match KiCad's netlist" in w and "nets_from='kicad'" in w
               for w in r["warnings"])


def test_refusals_name_their_reason(tmp_path):
    legacy = tmp_path / "old.sch"
    legacy.write_text("EESchema Schematic File Version 4\nEELAYER 30 0\n$EndSCHEMATC\n")
    assert "legacy KiCad 5" in sch_to_spec(legacy)["reason"]
    assert "not a .kicad_sch" in sch_to_spec(tmp_path / "nope.kicad_sch")["reason"]
    root = _project(tmp_path / "p")
    assert "nets_from must be" in sch_to_spec(root, nets_from="wires")["reason"]
    assert "hierarchy=False" in sch_to_spec(root, hierarchy=False)["reason"]


def test_single_sheet_drawing_read_says_it_was_not_checked(tmp_path):
    root = _project(tmp_path / "p")
    r = sch_to_spec(root.parent / "sub" / "leaf.kicad_sch", nets_from="drawing",
                    hierarchy=False)
    assert r["ok"] and {p["ref"] for p in r["spec"]["parts"]} == {"R21", "R22"}
    assert r["netlist_check"]["checked"] is False and r["sheets"] is None
    assert any("NOT compared" in w for w in r["warnings"])


def test_no_kicad_cli_refuses_the_kicad_read_and_flags_the_drawing_read(tmp_path, monkeypatch):
    from silkrein.schematic.authoring import sch_to_spec as mod

    def gone(_path):
        msg = "kicad-cli not found (test)"
        raise RuntimeError(msg)
    monkeypatch.setattr(mod, "export_netlist", gone)
    root = _project(tmp_path / "p")
    r = sch_to_spec(root)
    assert r["ok"] is False and "kicad-cli not found" in r["reason"]
    d = sch_to_spec(root, nets_from="drawing")
    assert d["ok"] and d["netlist_check"] == {"checked": False,
                                              "reason": "kicad-cli not found (test)"}
    assert any("NOT compared" in w for w in d["warnings"])


# --- a real human-drawn project ---------------------------------------------------

@needs_cli
def test_solar_charger_whole_project_is_exact_from_kicad():
    r = sch_to_spec(SOLAR / "solar_charger.kicad_sch")
    assert r["ok"] and r["netlist_check"]["exact"], r["netlist_check"]
    assert len({p["ref"] for p in r["spec"]["parts"]}) == r["netlist_check"]["parts"]["kicad"]
    assert len(r["sheets"]) == 3
    assert {p["sheet"] for p in r["spec"]["parts"]} == {
        s["path"].strip("/") for s in r["sheets"] if s["parts"] and s["path"] != "/"}
    assert r["spec"]["_meta"]["unresolved_parts"] == []


# --- the MCP seam ----------------------------------------------------------------

def test_server_registers_schematic_to_spec_and_groups_it():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "schematic_to_spec" in tools
    desc = tools["schematic_to_spec"].description or ""
    assert len(desc) <= 2048                     # what the client keeps (SR-2196)
    for word in ("netlist_check", "nets_from", "buses", "legacy KiCad 5", "out_path"):
        assert word in desc
    assert tools["schematic_to_spec"].inputSchema["required"] == ["sch_path"]
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "schematic_to_spec" in groups["authoring"]["tools"]


@needs_cli
def test_tool_writes_the_spec_or_returns_it_inline(tmp_path, monkeypatch):
    from silkrein.server.tools import schematic_import

    import kicad_mcp.server as S

    root = _project(tmp_path / "p")
    call = S.mcp._tool_manager.call_tool
    inline = asyncio.run(call("schematic_to_spec", {"sch_path": str(root)}))
    assert inline["ok"] and inline["summary"] == {"parts": 7, "nets": 5, "lib_symbols": 1}
    json.dumps(inline)                           # the result is plain JSON
    out = tmp_path / "out" / "spec.json"
    written = asyncio.run(call("schematic_to_spec",
                               {"sch_path": str(root), "out_path": str(out)}))
    assert written["ok"] and "spec" not in written and written["spec_path"] == str(out)
    assert json.loads(out.read_text()) == inline["spec"]
    monkeypatch.setattr(schematic_import, "INLINE_LIMIT_BYTES", 100)
    big = asyncio.run(call("schematic_to_spec", {"sch_path": str(root)}))
    assert big["ok"] is False and "spec" not in big and "out_path" in big["reason"]
    assert big["netlist_check"]["exact"]         # the check still came back


def test_tool_refuses_a_legacy_sheet_and_a_path_outside_the_workspace(tmp_path, monkeypatch):
    import kicad_mcp.server as S
    from kicad_mcp import workspace
    call = S.mcp._tool_manager.call_tool
    legacy = tmp_path / "ws" / "old.sch"
    legacy.parent.mkdir()
    legacy.write_text("EESchema Schematic File Version 4\n")
    res = asyncio.run(call("schematic_to_spec", {"sch_path": str(legacy)}))
    assert res["ok"] is False and "legacy KiCad 5" in res["reason"]
    outside = _project(tmp_path / "outside")
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path / "ws"))
    res = asyncio.run(call("schematic_to_spec", {"sch_path": str(outside)}))
    assert res["ok"] is False and "escapes" in res["reason"]
    inside = _project(tmp_path / "ws" / "p")
    res = asyncio.run(call("schematic_to_spec", {
        "sch_path": str(inside), "nets_from": "drawing", "check": False,
        "out_path": str(tmp_path / "elsewhere.json")}))
    assert res["ok"] is False and "escapes" in res["reason"]
