"""#364 — a spec's optional top-level ``sheets`` block: root page order, title, paper and
per-sheet ``split``.

What this file locks, one test (or group) per acceptance bullet of the issue:

1. no ``sheets`` key: the parse carries ``None`` and a block that restates the default
   (first-appearance order, no title / paper / split) emits the same schematic bytes;
2. the list order is the root's box order; ``title`` reaches the sub-sheet's title block
   and the root caption; ``paper`` the sub-sheet's ``(paper …)``;
3. ``split: never`` on one sheet and ``auto`` on another: the first ships whole, the
   second goes through the SR-2460 gate; ``auto_split["pages"]`` reports both;
4. a name mismatch between the block and ``parts[].sheet`` is refused at parse with the
   offending names;
5. ``schematic_to_spec`` writes the block and a rebuild from it keeps the order;
6. the reuse key (SR-3275) sees the block.
"""
from __future__ import annotations

import copy
import json
import re
import shutil
from pathlib import Path

import pytest
from silkroute.authoring.authoring.project_builder_options import _BuildOptions
from silkroute.authoring.authoring.project_builder_stages import _plan_sheets
from silkroute.parts.authoring.pcb.spec_parse import parse_spec
from silkroute.schematic.authoring.sch import sheet_reuse

import kicad_mcp.authoring.authored_split_gate as gate
from kicad_mcp.authoring import build_project

_CS = Path(__file__).resolve().parent / "datasets" / "cross_sheet"
_RAIL = _CS / "multi_sheet_power_rail.spec.json"       # three sheets, one part each

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _rail() -> dict:
    return json.loads(_RAIL.read_text())


def _root_order(root: Path) -> list[str]:
    return re.findall(r'\(property "Sheetname" "([^"]+)"', root.read_text())


def _sch_bytes(d: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in sorted(d.glob("*.kicad_sch"))}


# -- 4. parse ----------------------------------------------------------------------------


def test_absent_block_parses_to_none():
    assert parse_spec(_rail()).sheets is None


def test_block_parses_in_list_order():
    spec = {**_rail(), "sheets": [{"name": "sheet_cc", "title": "C", "paper": "A3"},
                                  {"name": "sheet_aa", "split": "never"},
                                  {"name": "sheet_bb"}]}
    sheets = parse_spec(spec).sheets
    assert [s.name for s in sheets] == ["sheet_cc", "sheet_aa", "sheet_bb"]
    assert (sheets[0].title, sheets[0].paper, sheets[0].split) == ("C", "A3", None)
    assert sheets[1].split == "never"


@pytest.mark.parametrize(("block", "needles"), [
    # a part's sheet the block does not list: both the sheet and the part are named
    ([{"name": "sheet_aa"}, {"name": "sheet_bb"}], ["'sheet_cc'", "U3"]),
    # a listed sheet no part names
    ([{"name": "sheet_aa"}, {"name": "sheet_bb"}, {"name": "sheet_cc"}, {"name": "ghost"}],
     ["'ghost'"]),
    ([{"name": "sheet_aa"}, {"name": "sheet_aa"}, {"name": "sheet_bb"}, {"name": "sheet_cc"}],
     ["more than once", "sheet_aa"]),
    ([{"name": "sheet_aa", "paper": "A5"}, {"name": "sheet_bb"}, {"name": "sheet_cc"}],
     ["paper", "'A5'"]),
    ([{"name": "sheet_aa", "split": "sometimes"}, {"name": "sheet_bb"}, {"name": "sheet_cc"}],
     ["split", "'sometimes'"]),
    ([{"name": "sheet_aa", "colour": "red"}, {"name": "sheet_bb"}, {"name": "sheet_cc"}],
     ["unknown key", "colour"]),
    ([], ["non-empty list"]),
])
def test_block_mismatch_refused_at_parse(block, needles):
    with pytest.raises(ValueError, match="sheets") as exc:
        parse_spec({**_rail(), "sheets": block})
    for needle in needles:
        assert needle in str(exc.value)


def test_part_without_sheet_refused_when_block_present():
    spec = _rail()
    del spec["parts"][2]["sheet"]
    with pytest.raises(ValueError, match=r"no 'sheet'.*U3"):
        parse_spec({**spec, "sheets": [{"name": "sheet_aa"}, {"name": "sheet_bb"}]})


# -- 1 + 2. emission ----------------------------------------------------------------------


@needs_cli
def test_default_block_emits_the_same_schematic(tmp_path):
    """A block that restates what the spec already implies changes no schematic byte."""
    plain = build_project(_rail(), tmp_path / "plain", project_name="p")
    spec = {**_rail(), "sheets": [{"name": n} for n in ("sheet_aa", "sheet_bb", "sheet_cc")]}
    block = build_project(spec, tmp_path / "block", project_name="p")
    assert plain["ok"] and block["ok"]
    assert _sch_bytes(tmp_path / "plain") == _sch_bytes(tmp_path / "block")
    assert "split_policy" not in plain["auto_split"]


@needs_cli
def test_order_title_paper(tmp_path):
    spec = {**_rail(), "sheets": [
        {"name": "sheet_cc", "title": "Driver C", "paper": "A3"},
        {"name": "sheet_aa"},
        {"name": "sheet_bb", "title": "Driver B"}]}
    out = tmp_path / "b"
    r = build_project(spec, out, project_name="p")
    assert r["ok"]
    assert _root_order(out / "p.kicad_sch") == ["sheet_cc", "sheet_aa", "sheet_bb"]
    root = (out / "p.kicad_sch").read_text()
    assert '(text "Driver C - 1 part: U3' in root
    assert '(text "Driver B - 1 part: U2' in root
    cc, aa = (out / "sheet_cc.kicad_sch").read_text(), (out / "sheet_aa.kicad_sch").read_text()
    assert '(paper "A3")' in cc and '(title "Driver C")' in cc
    assert '(paper "A4")' in aa and "(title_block" not in aa

    # reordering the list reorders the boxes
    spec2 = copy.deepcopy(spec)
    spec2["sheets"] = [spec["sheets"][1], spec["sheets"][2], spec["sheets"][0]]
    build_project(spec2, tmp_path / "c", project_name="p")
    assert _root_order(tmp_path / "c" / "p.kicad_sch") == ["sheet_aa", "sheet_bb", "sheet_cc"]


# -- 3. split policy ----------------------------------------------------------------------


def _two_splittable_sheets() -> dict:
    """``rp2040_flash_gpio``'s ``flash_debug`` (the planner splits it into three pages)
    twice, as sheets ``fa`` and ``fb``, the second copy's refs and nets suffixed."""
    src = json.loads((_CS / "rp2040_flash_gpio.spec.json").read_text())
    flash = {p["ref"] for p in src["parts"] if p.get("sheet") == "flash_debug"}
    parts, nets = [], []
    for tag in ("a", "b"):
        def ref(r, tag=tag):
            return r + tag.upper() if tag == "b" else r
        parts += [{**p, "ref": ref(p["ref"]), "sheet": f"f{tag}"}
                  for p in src["parts"] if p["ref"] in flash]
        for n in src["nets"]:
            nodes = [[ref(r), pin] for r, pin in n["nodes"] if r in flash]
            if nodes:
                nets.append({k: v for k, v in n.items() if k not in ("driver", "consumers")}
                            | {"name": n["name"] + ("" if tag == "a" else "_B"),
                               "nodes": nodes})
    return {k: v for k, v in src.items() if k not in ("parts", "nets")} | {
        "parts": parts, "nets": nets}


def _plan(spec, **opts):
    return _plan_sheets(_BuildOptions(**opts), parse_spec(spec), None)


def test_planner_splits_both_copies_without_a_block():
    _c, _h, info = _plan(_two_splittable_sheets())
    assert len(info["split_report"]["fa"]) > 1 and len(info["split_report"]["fb"]) > 1
    assert "split_policy" not in info


def _gate(circuit, info, spec, monkeypatch, counts):
    measured = []

    def fake(path):
        name = Path(path).stem
        measured.append(name)
        return {"count": counts[name], "kinds": {}}
    monkeypatch.setattr(gate, "label_collisions", fake)

    def emit_whole(c, out_dir):
        return {"sub_sheets": [{"name": s, "path": str(Path(out_dir) / f"{s}.kicad_sch")}
                               for s in sorted({p.sheet for p in c.parts})]}
    authored = gate.authored_sheet_of(parse_spec(spec).parts)
    circuit, info = gate.gate_authored_splits(circuit, info, authored, mode=True,
                                              emit_whole=emit_whole)
    return circuit, info, measured


@pytest.mark.parametrize(("count", "fb_pages"), [(0, 1), (99, 3)])
def test_never_ships_whole_auto_goes_through_the_gate(monkeypatch, count, fb_pages):
    spec = {**_two_splittable_sheets(),
            "sheets": [{"name": "fa", "split": "never"}, {"name": "fb", "split": "auto"}]}
    circuit, _h, info = _plan(spec)
    assert info["split_policy"] == {"fa": "never", "fb": "auto"}
    assert info["split_report"]["fa"] == ["fa"]
    assert any("'fa' kept whole (split: never)" in w for w in info["warnings"])
    circuit, info, measured = _gate(circuit, info, spec, monkeypatch, {"fb": count})
    assert measured == ["fb"]                              # never is not measured
    assert info["density"]["sheets"]["fb"]["decision"] == (
        "kept_whole" if count == 0 else "split")
    by_from: dict = {}
    for page in info["pages"]:
        by_from.setdefault(page["from"], []).append(page["sheet"])
    assert by_from["fa"] == ["fa"]                         # pages report both sheets
    assert len(by_from["fb"]) == fb_pages
    assert {p.sheet for p in circuit.parts if p.ref.endswith("B")} == set(by_from["fb"])
    assert {p.sheet for p in circuit.parts if not p.ref.endswith("B")} == {"fa"}


def test_force_skips_the_measurement(monkeypatch):
    spec = {**_two_splittable_sheets(),
            "sheets": [{"name": "fa", "split": "force"}, {"name": "fb", "split": "never"}]}
    circuit, _h, info = _plan(spec)
    circuit, info, measured = _gate(circuit, info, spec, monkeypatch, {})
    assert measured == []
    assert len(info["split_report"]["fa"]) > 1 and info["split_report"]["fb"] == ["fb"]


def test_sheet_value_wins_over_project_auto_split(monkeypatch):
    """``auto_split=False`` is the default for a sheet that states none; ``fb``'s own
    ``force`` still pages it."""
    spec = {**_two_splittable_sheets(),
            "sheets": [{"name": "fa"}, {"name": "fb", "split": "force"}]}
    _c, _h, info = _plan(spec, auto_split=False)
    assert info["split_policy"] == {"fa": "never", "fb": "force"}
    assert info["split_report"]["fa"] == ["fa"] and len(info["split_report"]["fb"]) > 1
    assert info["applied"] is True


# -- 5. schematic_to_spec ----------------------------------------------------------------


@needs_cli
def test_schematic_to_spec_round_trip_keeps_the_order(tmp_path):
    from silkroute.schematic.authoring.sch_to_spec import sch_to_spec
    spec = {**_rail(), "sheets": [{"name": "sheet_bb", "title": "Driver B", "paper": "A3"},
                                  {"name": "sheet_cc"}, {"name": "sheet_aa"}]}
    assert build_project(spec, tmp_path / "a", project_name="p")["ok"]
    read = sch_to_spec(tmp_path / "a" / "p.kicad_sch")
    assert read["ok"]
    assert read["spec"]["sheets"] == [
        {"name": "sheet_bb", "title": "Driver B", "paper": "A3"},
        {"name": "sheet_cc"}, {"name": "sheet_aa"}]
    rebuilt = {k: v for k, v in read["spec"].items() if k != "_meta"}
    for p, orig in zip(sorted(rebuilt["parts"], key=lambda p: p["ref"]),
                       sorted(_rail()["parts"], key=lambda p: p["ref"]), strict=True):
        p["footprint"] = orig["footprint"]
    assert build_project(rebuilt, tmp_path / "b", project_name="p")["ok"]
    assert _root_order(tmp_path / "b" / "p.kicad_sch") == ["sheet_bb", "sheet_cc", "sheet_aa"]


# -- 6. reuse key --------------------------------------------------------------------------


def test_reuse_key_sees_the_block():
    """The sub-sheet spec carries its narrowed block, and the run key hashes it: a
    changed title or paper is a different key, so a stale drawing is not kept."""
    from silkroute.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet
    spec = {**_rail(), "sheets": [{"name": "sheet_aa", "title": "A"},
                                  {"name": "sheet_bb"}, {"name": "sheet_cc"}]}
    part_sheet = {p["ref"]: p["sheet"] for p in spec["parts"]}
    sub = _subset_spec_dict_for_sheet(spec, "sheet_aa", part_sheet)
    assert sub["sheets"] == [{"name": "sheet_aa", "title": "A"}]
    parse_spec(sub)                                       # a sub-sheet spec still parses
    spec2 = copy.deepcopy(spec)
    spec2["sheets"][0]["paper"] = "A3"
    sub2 = _subset_spec_dict_for_sheet(spec2, "sheet_aa", part_sheet)
    assert sheet_reuse.spec_for_key(sub) != sheet_reuse.spec_for_key(sub2)
    # without a block the sub-sheet spec has none either
    plain = _subset_spec_dict_for_sheet(_rail(), "sheet_aa", part_sheet)
    assert "sheets" not in plain


def test_split_pages_carry_the_title_with_a_page_suffix():
    from silkroute.schematic.authoring.sch.sheets_block import narrow_sheets_block
    spec = {"parts": [{"ref": "R1", "sheet": "x"}, {"ref": "R2", "sheet": "x"}],
            "sheets": [{"name": "x", "title": "Power"}]}
    part_sheet = {"R1": "x_p1", "R2": "x_p2"}
    sub = narrow_sheets_block({"parts": [spec["parts"][1]]}, spec, "x_p2", part_sheet)
    assert sub["sheets"] == [{"name": "x", "title": "Power (2/2)"}]
