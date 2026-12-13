"""SR-2581 — ``diff_schematics(a, b)``: electrical changes apart from position-only.

Three layers, cheapest first:

* the pure halves (no kicad-cli): ``diff_nets`` on hand-written pin sets, and
  the part / label / sheet walk on a hand-written two-sheet hierarchy;
* the oracle (kicad-cli) on COPIES of ``solar_charger`` — a real 115-part,
  three-sheet design: self-diff is empty; one moved symbol is one
  position-only entry and no electrical change; a value change, a removed part
  and a renamed net are each reported by name;
* the MCP seam: the registered tool, called by name through the server, in the
  tracked tool-group map.
"""
from __future__ import annotations

import asyncio
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import sch_diff
from kicad_mcp.authoring.sch_diff import diff_nets, diff_schematics

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
_HAS_CLI = shutil.which("kicad-cli") is not None
needs_cli = pytest.mark.skipif(not _HAS_CLI, reason="kicad-cli not on PATH")


# --- a hand-written hierarchy (no kicad-cli) -----------------------------------

def _symbol(ref: str, value: str, x: float, y: float, uuid: str, path: str,
            rot: int = 0, mirror: str = "", footprint: str = "R_0603") -> str:
    return f"""
  (symbol (lib_id "Device:R") (at {x} {y} {rot}) {mirror} (unit 1)
    (in_bom yes) (on_board yes) (dnp no) (uuid "{uuid}")
    (property "Reference" "{ref}" (at {x + 2} {y} 0))
    (property "Value" "{value}" (at {x + 2} {y + 2} 0))
    (property "Footprint" "{footprint}" (at {x} {y} 0) (effects (hide yes)))
    (instances (project "t" (path "{path}" (reference "{ref}") (unit 1)))))"""


def _sheet(body: str, uuid: str) -> str:
    return (f'(kicad_sch (version 20250114) (generator "test") (uuid "{uuid}")\n'
            f'  (paper "A4")\n  (lib_symbols (symbol "Device:R" (pin passive line)))'
            f"{body}\n)\n")


def _project(d: Path, *, root_body: str = "", child_body: str = "",
             child_file: str = "child.kicad_sch") -> Path:
    d.mkdir(parents=True, exist_ok=True)
    root = _sheet(
        _symbol("R1", "10k", 50, 50, "u-r1", "/root")
        + '\n  (label "VIN" (at 40 50 0) (uuid "l1"))'
        + '\n  (wire (pts (xy 40 50) (xy 50 50)) (uuid "w1"))'
        + f"""
  (sheet (at 100 50) (size 20 10) (uuid "sh1")
    (property "Sheetname" "Child" (at 100 49 0))
    (property "Sheetfile" "{child_file}" (at 100 61 0))
    (pin "VIN" input (at 100 55 180) (uuid "p1")))"""
        + root_body, "root")
    child = _sheet(
        _symbol("R2", "1k", 30, 30, "u-r2", "/root/sh1")
        + '\n  (hierarchical_label "VIN" (shape input) (at 20 30 0) (uuid "h1"))'
        + child_body, "child")
    (d / "root.kicad_sch").write_text(root)
    (d / "child.kicad_sch").write_text(child)
    return d / "root.kicad_sch"


def _edit(path: Path, old: str, new: str, count: int = 1) -> None:
    text = path.read_text()
    assert text.count(old) >= 1, f"{old!r} not in {path.name}"
    path.write_text(text.replace(old, new, count))


def test_self_diff_of_a_hierarchy_is_empty_and_walks_every_sheet(tmp_path):
    root = _project(tmp_path / "a")
    r = diff_schematics(root, root, nets=False)
    assert r["ok"] and r["sheets"]["compared"] == ["/", "/Child/"]
    assert not any(r["parts"].values()) and not any(r["labels"].values())
    assert r["position_only"] == {"symbols": [], "fields": [], "labels": [],
                                  "sheets": [], "wiring": {}}
    # nothing differs, but the nets were not asked: that is not "no change"
    assert r["electrical_change"] is None and r["identical"] is False
    assert r["nets"] == {"checked": False, "reason": "nets=False"}


def test_a_symbol_on_a_sub_sheet_is_not_silently_skipped(tmp_path):
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b")
    _edit(b.parent / "child.kicad_sch", '"Value" "1k"', '"Value" "2k2"')
    r = diff_schematics(a, b, nets=False)
    assert r["parts"]["changed"] == [{
        "ref": "R2", "sheet": "/Child/", "units": [1],
        "changes": {"value": {"a": "1k", "b": "2k2"}}}]
    assert r["electrical_change"] is True
    assert r["position_only"]["symbols"] == []


def test_moved_rotated_mirrored_symbol_is_position_only(tmp_path):
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b")
    child = b.parent / "child.kicad_sch"
    _edit(child, "(at 30 30 0)  (unit 1)", "(at 35.56 30 90) (mirror y) (unit 1)")
    r = diff_schematics(a, b, nets=False)
    assert r["position_only"]["symbols"] == [{
        "ref": "R2", "unit": 1, "sheet": "/Child/",
        "moved": {"from": [30.0, 30.0], "to": [35.56, 30.0]},
        "rotated": {"from": 0.0, "to": 90.0},
        "mirrored": {"from": None, "to": "y"}}]
    assert not any(r["parts"].values())
    assert r["summary"]["position_only"] == 1
    assert r["electrical_change"] is None      # nets=False: the oracle not asked


def test_labels_moved_renamed_added_and_wiring_counts(tmp_path):
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b", root_body='\n  (label "EXTRA" (at 10 10 0) (uuid "l9"))')
    _edit(b, '(label "VIN" (at 40 50 0)', '(label "VIN" (at 40 60 0)')
    _edit(b, "(xy 40 50) (xy 50 50)", "(xy 40 60) (xy 50 60)")
    _edit(b.parent / "child.kicad_sch", '(hierarchical_label "VIN"',
          '(hierarchical_label "VBUS"')
    r = diff_schematics(a, b, nets=False)
    assert r["position_only"]["labels"] == [{
        "kind": "label", "text": "VIN", "sheet": "/",
        "from": [40.0, 50.0], "to": [40.0, 60.0]}]
    assert r["labels"]["renamed"] == [{
        "kind": "hierarchical_label", "sheet": "/Child/", "at": [20.0, 30.0],
        "a": "VIN", "b": "VBUS"}]
    assert r["labels"]["added"] == [{"kind": "label", "text": "EXTRA",
                                     "sheet": "/", "at": [10.0, 10.0]}]
    assert r["position_only"]["wiring"] == {"/": {"wire": {"added": 1, "removed": 1}}}
    assert not any(r["parts"].values())


def test_parts_added_removed_reannotated_and_moved_between_sheets(tmp_path):
    a = _project(tmp_path / "a",
                 root_body=_symbol("R3", "47", 60, 60, "u-r3", "/root")
                 + _symbol("R7", "5", 70, 70, "u-r7", "/root"))
    b = _project(tmp_path / "b",
                 root_body=_symbol("R4", "100", 80, 80, "u-r4", "/root")
                 + _symbol("R9", "5", 70, 70, "u-r7", "/root"))
    r = diff_schematics(a, b, nets=False)
    assert [p["ref"] for p in r["parts"]["added"]] == ["R4"]
    assert [p["ref"] for p in r["parts"]["removed"]] == ["R3"]
    assert r["parts"]["added"][0]["value"] == "100"
    assert r["parts"]["reannotated"] == [{"a": "R7", "b": "R9", "unit": 1, "sheet": "/"}]
    # R2 leaves the child for the root: a change of sheet, not remove + add
    c = _project(tmp_path / "c", root_body=_symbol("R2", "1k", 30, 30, "u-x", "/root"))
    child = (c.parent / "child.kicad_sch")
    child.write_text(re.sub(r"\n  \(symbol \(lib_id.*?\)\)\)\)\)", "", child.read_text(),
                            flags=re.DOTALL))
    r = diff_schematics(tmp_path / "a" / "root.kicad_sch", c, nets=False)
    r2 = next(p for p in r["parts"]["changed"] if p["ref"] == "R2")
    assert r2["changes"]["sheet"] == {"a": "/Child/", "b": "/"}
    assert "R2" not in [p["ref"] for p in r["parts"]["added"] + r["parts"]["removed"]]


def test_a_missing_sub_sheet_refuses_by_name(tmp_path):
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b")
    (b.parent / "child.kicad_sch").unlink()
    r = diff_schematics(a, b)
    assert r["ok"] is False
    assert "'Child'" in r["error"] and "child.kicad_sch" in r["error"]
    assert "parts" not in r                    # never a root-only diff


def test_sheet_added_and_sheet_file_changed(tmp_path):
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b", child_file="other.kicad_sch")
    shutil.copy(b.parent / "child.kicad_sch", b.parent / "other.kicad_sch")
    r = diff_schematics(a, b, nets=False)
    assert r["sheets"]["changed"] == [{
        "sheet": "/Child/", "file": {"a": "child.kicad_sch", "b": "other.kicad_sch"}}]
    assert r["electrical_change"] is True
    _edit(b, '"Sheetname" "Child"', '"Sheetname" "Power"')
    r = diff_schematics(a, b, nets=False)
    assert [s["sheet"] for s in r["sheets"]["added"]] == ["/Power/"]
    assert [s["sheet"] for s in r["sheets"]["removed"]] == ["/Child/"]


@pytest.mark.parametrize("bad", ["nope.kicad_sch", "board.kicad_pcb"])
def test_unreadable_side_is_a_named_refusal(tmp_path, bad):
    a = _project(tmp_path / "a")
    (tmp_path / "board.kicad_pcb").write_text("(kicad_pcb)")
    r = diff_schematics(a, tmp_path / bad)
    assert r["ok"] is False and bad in r["error"]


# --- the pure net comparison ---------------------------------------------------

def _n(**nets):
    return {k.replace("__", "/"): frozenset(tuple(p.split(".")) for p in v.split())
            for k, v in nets.items()}


def test_diff_nets_renamed_merged_split_changed_added_removed():
    a = _n(VIN="U1.1 C1.1", SW="U1.2 L1.1", FB="U1.3 R1.1 R2.1",
           A="U2.1 R3.1", B="U2.2 R3.2", GONE="J9.1 J9.2", GND="U1.4 C1.2")
    b = _n(VBUS="U1.1 C1.1", SW="U1.2 L1.1 D1.1", FB="U1.3 R1.1", FB2="R2.1",
           AB="U2.1 R3.1 U2.2 R3.2", NEW="J8.1 J8.2", GND="U1.4 C1.2")
    r = diff_nets(a, b)
    assert r["renamed"] == [{"a": "VIN", "b": "VBUS", "pin_count": 2, "auto": False}]
    assert r["changed"] == [{"net": "SW", "pins_added": ["D1.1"], "pins_removed": [],
                             "pins_added_count": 1, "pins_removed_count": 0}]
    assert r["merged"] == [{"net": "AB", "from": ["A", "B"],
                            "pins": {"A": ["R3.1", "U2.1"], "B": ["R3.2", "U2.2"]}}]
    assert r["split"] == [{"net": "FB", "into": ["FB", "FB2"],
                           "pins": {"FB": ["R1.1", "U1.3"], "FB2": ["R2.1"]}}]
    assert [n["net"] for n in r["added"]] == ["NEW"]
    assert [n["net"] for n in r["removed"]] == ["GONE"]


def test_diff_nets_identical_is_empty_and_auto_names_are_flagged():
    a = _n(GND="U1.1 C1.1")
    assert not any(diff_nets(a, dict(a)).values())
    r = diff_nets({"Net-(R5-Pad1)": frozenset({("R5", "1"), ("U1", "2")})},
                  {"Net-(R7-Pad1)": frozenset({("R7", "1"), ("U1", "2")})},
                  ref_map={"R7": "R5"})
    assert r["renamed"] == [{"a": "Net-(R5-Pad1)", "b": "Net-(R7-Pad1)",
                             "pin_count": 2, "auto": True}]
    assert r["changed"] == []                  # the reannotated pin is followed


def test_netlist_unavailable_is_reported_never_read_as_no_change(tmp_path, monkeypatch):
    a = _project(tmp_path / "a")

    def boom(path):
        msg = "kicad-cli not found (test)"
        raise RuntimeError(msg)
    monkeypatch.setattr(sch_diff, "_export_nets", boom)
    r = diff_schematics(a, a)
    assert r["nets"] == {"checked": False, "reason": "kicad-cli not found (test)"}
    assert r["electrical_change"] is None and r["identical"] is False


# --- the oracle: solar_charger copies ------------------------------------------

def _solar_copy(tmp_path: Path, name: str) -> Path:
    d = tmp_path / name
    d.mkdir()
    for f in [*SOLAR.glob("*.kicad_sch"), SOLAR / "solar_charger.kicad_pro"]:
        shutil.copy(f, d / f.name)
    return d / "solar_charger.kicad_sch"


def _symbol_block(text: str, ref: str) -> tuple[int, int]:
    """Span of the top-level ``(symbol …)`` instance carrying ``ref``."""
    at = text.index(f'(property "Reference" "{ref}"')
    start = text.rindex("\n\t(symbol\n", 0, at) + 1
    depth = 0
    for i in range(start + 1, len(text)):      # start is the tab before "("
        depth += {"(": 1, ")": -1}.get(text[i], 0)
        if depth == 0:
            return start, i + 1
    raise AssertionError(ref)


@needs_cli
def test_solar_charger_self_diff_is_empty():
    root = SOLAR / "solar_charger.kicad_sch"
    r = diff_schematics(root, root)
    assert r["ok"] and r["identical"] is True and r["electrical_change"] is False
    assert len(r["sheets"]["compared"]) == 3   # root + both sub-sheets
    assert r["nets"]["checked"] is True
    assert not any(v for k, v in r["summary"].items() if k != "sheets_compared")


@needs_cli
def test_solar_charger_one_moved_symbol_is_one_position_only_change(tmp_path):
    """C1 is moved by the SR-1537 tool, which reconnects it (its GND glyph rides
    along, its +VDC pin gets a glyph of its own): exactly one symbol in the
    position-only half, and nothing electrical."""
    from kicad_mcp import schematic_edit
    b = _solar_copy(tmp_path, "b")
    mv = schematic_edit.move_symbol(str(b.parent / "charger_and_usb_pd.kicad_sch"),
                                    "C1", 2.54, 0)
    assert mv["ok"] and mv["written"]
    r = diff_schematics(SOLAR / "solar_charger.kicad_sch", b)
    assert r["ok"] and r["identical"] is False
    assert r["electrical_change"] is False
    assert r["position_only"]["symbols"] == [{
        "ref": "C1", "unit": 1, "sheet": "/charge_and_usb_pd/",
        "moved": {"from": [54.61, 26.67], "to": [57.15, 26.67]}}]
    assert not any(r["parts"].values())
    assert r["nets"]["checked"] and not any(
        v for k, v in r["nets"].items() if k != "checked")
    # a diff reads: kicad-cli's .kicad_prl is not left beside either side
    assert not list(b.parent.glob("*.kicad_prl"))


@needs_cli
def test_solar_charger_value_change_removed_part_and_renamed_net_by_name(tmp_path):
    b = _solar_copy(tmp_path, "b")
    design = sch_diff.load_design(b)
    by_ref = {s["ref"]: s for s in design["symbols"]}
    r_refs = sorted((r for r in by_ref if re.fullmatch(r"R\d+", r)),
                    key=lambda r: int(r[1:]))
    changed_ref, removed_ref = r_refs[0], r_refs[1]
    old_value = by_ref[changed_ref]["fields"]["Value"]

    f = b.parent / design["sheets"][by_ref[changed_ref]["sheet"]]
    text = f.read_text()
    s, e = _symbol_block(text, changed_ref)
    block = text[s:e]
    assert f'(property "Value" "{old_value}"' in block
    f.write_text(text[:s] + block.replace(f'(property "Value" "{old_value}"',
                                          '(property "Value" "123k"', 1) + text[e:])

    f = b.parent / design["sheets"][by_ref[removed_ref]["sheet"]]
    text = f.read_text()
    s, e = _symbol_block(text, removed_ref)
    f.write_text(text[:s] + text[e:].lstrip("\n"))

    for f in b.parent.glob("*.kicad_sch"):     # one net, every sheet
        f.write_text(f.read_text().replace('"BQ25622_PG"', '"CHG_PGOOD"'))

    r = diff_schematics(SOLAR / "solar_charger.kicad_sch", b)
    assert r["ok"] and r["electrical_change"] is True
    assert [(p["ref"], p["changes"]) for p in r["parts"]["changed"]] == [
        (changed_ref, {"value": {"a": old_value, "b": "123k"}})]
    assert [p["ref"] for p in r["parts"]["removed"]] == [removed_ref]
    assert r["parts"]["added"] == []
    named = [(n["a"], n["b"]) for n in r["nets"]["renamed"] if not n["auto"]]
    assert named == [("BQ25622_PG", "CHG_PGOOD")]
    # the removed resistor's two pins leave their nets — said, by net
    lost = [p for n in r["nets"]["changed"] + r["nets"]["removed"]
            for p in n.get("pins_removed", n.get("pins", []))]
    assert {f"{removed_ref}.1", f"{removed_ref}.2"} <= set(lost)
    assert r["nets"]["merged"] == [] and r["nets"]["split"] == []
    assert r["position_only"]["symbols"] == []
    assert {x["a"] for x in r["labels"]["renamed"]} == {"BQ25622_PG"}


# --- the MCP seam ----------------------------------------------------------------

def test_server_registers_diff_schematics_and_groups_it():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    assert "diff_schematics" in tools
    desc = tools["diff_schematics"].description or ""
    for word in ("position_only", "electrical_change", "kicad-cli", "sheets.compared"):
        assert word in desc
    assert set(tools["diff_schematics"].inputSchema["required"]) == {"sch_a", "sch_b"}
    groups = json.loads((REPO / "evals" / "tool_groups.json").read_text())["groups"]
    assert "diff_schematics" in groups["refine_repair"]["tools"]


def test_diff_through_the_mcp_server(tmp_path):
    import kicad_mcp.server as S
    a = _project(tmp_path / "a")
    b = _project(tmp_path / "b")
    _edit(b, '"Value" "10k"', '"Value" "22k"')
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "diff_schematics", {"sch_a": str(a), "sch_b": str(b), "nets": False}))
    assert res["ok"] and res["parts"]["changed"][0]["ref"] == "R1"
    assert res["parts"]["changed"][0]["changes"] == {"value": {"a": "10k", "b": "22k"}}
    json.dumps(res)                            # the result is plain JSON


def test_mcp_boundary_confines_both_sides(tmp_path, monkeypatch):
    import kicad_mcp.server as S
    from kicad_mcp import workspace
    a = _project(tmp_path / "ws" / "a")
    outside = _project(tmp_path / "outside")
    monkeypatch.setenv(workspace.ENV_VAR, str(tmp_path / "ws"))
    for args in ({"sch_a": str(a), "sch_b": str(outside)},
                 {"sch_a": str(outside), "sch_b": str(a)}):
        res = asyncio.run(S.mcp._tool_manager.call_tool("diff_schematics", args))
        assert res["ok"] is False and "escapes" in res["reason"]
