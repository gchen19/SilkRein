"""#547 — two sub-sheets of one project drew their items under the same UUIDs.

The serializer seeds an item's UUID from its index on the sheet (``wire/0``), and each
sub-sheet is its own run, so sheet ``a`` and sheet ``b`` both had that wire. KiCad's ERC
resolves a finding's items by UUID over the whole hierarchy: a wire left dangling on one
sheet was reported at the position of a wire that was fine on the other. KiCad also files
wire findings under the root whichever sheet they are on; ``KiCadCli.erc`` reads the
sheet back from the item's UUID, which only works once those are unique.
"""
from __future__ import annotations

import collections
import re
import shutil

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.core.erc_sheets import file_findings_by_sheet
from silkrein.schematic.authoring.drawn_edits import drawn_items
from silkrein.schematic.authoring.sch.sheet_item_uuids import scoped_text
from silkrein.schematic.authoring.sch.uuids import deterministic_uuid

from kicad_mcp import sexpr
from kicad_mcp.authoring.project_builder import build_project

SHEETS = ("a", "b")
SPEC = {
    "parts": [
        {"ref": f"{kind}{n}", "value": value, "footprint": "0603", "sheet": sheet}
        for n, sheet in enumerate(SHEETS, 1)
        for kind, value in (("R", "10k"), ("C", "100nF"))
    ],
    "nets": [
        {"name": "GND", "nodes": [["C1", "2"], ["C2", "2"]]},
        {"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]},
        {"name": "MID_A", "nodes": [["R1", "2"], ["C1", "1"]]},
        {"name": "MID_B", "nodes": [["R2", "2"], ["C2", "1"]]},
    ],
}
#: where the dangling wire is put: clear of everything the spec draws.
FREE = ((30.48, 170.18), (40.64, 170.18))

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _build(out):
    assert build_project(SPEC, out, project_name="two")["ok"]
    return {p.stem: p for p in sorted(out.glob("*.kicad_sch"))}


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    return _build(tmp_path_factory.mktemp("uuids_547"))


def _item_uuids(path) -> list[tuple[str, str]]:
    """``(kind, uuid)`` of every item on a sheet, nested ones (pins) included."""
    out = []

    def walk(node, kind):
        for child in node[1:]:
            if not isinstance(child, list):
                continue
            tag = sexpr.tag_of(child)
            if tag == "uuid":
                out.append((kind, str(child[1])))
            elif tag != "lib_symbols":
                walk(child, f"{kind}/{tag}".strip("/"))
    walk(sexpr.load(path), "")
    return out


def test_no_uuid_is_used_twice_in_a_project(built):
    assert set(built) == {"two", *SHEETS}
    used = collections.defaultdict(list)
    for name, path in built.items():
        for kind, uid in _item_uuids(path):
            used[uid].append((name, kind))
    kinds = {k for where in used.values() for _n, k in where}
    assert {"wire", "symbol", "symbol/pin", "global_label"} <= kinds     # not vacuous
    assert {u: w for u, w in used.items() if len(w) > 1} == {}


def test_a_part_keeps_the_uuid_its_reference_gives_it(built):
    """A board's footprint is linked to its symbol by that UUID."""
    for n, sheet in enumerate(SHEETS, 1):
        uids = {u for _k, u in _item_uuids(built[sheet])}
        for ref in (f"R{n}", f"C{n}"):
            assert deterministic_uuid(f"sym/{ref}") in uids
            assert deterministic_uuid(f"pininst/{ref}/1") in uids


def test_two_builds_write_the_same_bytes(built, tmp_path):
    again = _build(tmp_path)
    assert {n: p.read_bytes() for n, p in again.items()} == {
        n: p.read_bytes() for n, p in built.items()}


_WIRE = re.compile(r"\t\(wire\n\t\t\(pts \(xy [^)]+\) \(xy [^)]+\)\)")


@needs_cli
@pytest.mark.parametrize("sheet", SHEETS)
def test_erc_reports_a_dangling_wire_on_its_own_sheet(built, tmp_path, sheet):
    """The first wire of one sheet is dragged off into free space, as a hand edit
    leaves it: its UUID stays the one the emitter gave it."""
    for p in built["two"].parent.glob("two.*"):
        shutil.copy(p, tmp_path)
    for name in SHEETS:
        shutil.copy(built[name], tmp_path)
    path = tmp_path / f"{sheet}.kicad_sch"
    (ax, ay), (bx, by) = FREE
    text, n = _WIRE.subn(f"\t(wire\n\t\t(pts (xy {ax} {ay}) (xy {bx} {by}))",
                         path.read_text(), count=1)
    assert n == 1
    path.write_text(text)
    res = KiCadCli().erc(tmp_path / "two.kicad_sch")
    found = [(s["path"], i["pos"]["x"], i["pos"]["y"], v["reported_sheet"])
             for s in res.report["sheets"] for v in s["violations"]
             if v["type"] in ("unconnected_wire_endpoint", "wire_dangling")
             for i in v["items"]]
    assert found
    assert {(p, y, was) for p, _x, y, was in found} == {(f"/{sheet}/", ay, "/")}
    assert {x for _p, x, _y, _w in found} <= {ax, bx}


def _report(*uuids):
    return {"sheets": [
        {"path": "/", "uuid_path": "/ROOT", "violations": [
            {"type": "wire_dangling", "items": [{"uuid": u} for u in uuids]}]},
        *({"path": f"/{n}/", "uuid_path": f"/ROOT/{deterministic_uuid(n)}", "violations": []}
          for n in ("one", "two"))]}


def _hierarchy(folder, files):
    sheets = "".join(f'(sheet (uuid "{deterministic_uuid(n)}") (property "Sheetfile" "{f}"))'
                     for n, f in zip(("one", "two"), files, strict=True))
    wire = '(kicad_sch (wire (uuid "{}")))'
    (folder / "r.kicad_sch").write_text(
        f'(kicad_sch (wire (uuid "{deterministic_uuid("w/root")}")) {sheets})')
    for f in set(files):
        (folder / f).write_text(wire.format(deterministic_uuid(f"w/{f}")))
    return folder / "r.kicad_sch"


def _paths(report):
    return [s["path"] for s in report["sheets"] for _v in s["violations"]]


def test_a_finding_moves_only_when_one_sheet_holds_all_its_items(tmp_path):
    root = _hierarchy(tmp_path, ("x.kicad_sch", "y.kicad_sch"))
    x, y, r = (deterministic_uuid(f"w/{n}") for n in ("x.kicad_sch", "y.kicad_sch", "root"))
    assert _paths(file_findings_by_sheet(_report(y), root)) == ["/two/"]
    for items in ((r,), (x, y), (x, r), ("unknown",), ()):
        assert _paths(file_findings_by_sheet(_report(*items), root)) == ["/"]


def test_a_file_drawn_twice_or_missing_leaves_the_finding_on_the_root(tmp_path):
    root = _hierarchy(tmp_path, ("x.kicad_sch", "x.kicad_sch"))
    x = deterministic_uuid("w/x.kicad_sch")
    assert _paths(file_findings_by_sheet(_report(x), root)) == ["/"]
    (tmp_path / "x.kicad_sch").unlink()
    assert _paths(file_findings_by_sheet(_report(x), root)) == ["/"]


def test_a_sheet_drawn_before_this_holds_the_same_drawn_items(built, tmp_path):
    """The migration: only UUIDs differ, and no record of a hand edit is keyed by
    them — the digests the lock keeps are the same with the old UUIDs."""
    path = built["a"]
    old = re.sub(r'\(uuid "[^"]+"\)', f'(uuid "{deterministic_uuid("wire/0")}")',
                 path.read_text())
    (tmp_path / "a.kicad_sch").write_text(old)
    assert drawn_items(tmp_path / "a.kicad_sch") == drawn_items(path)


def test_a_group_follows_its_renamed_member():
    sheet, wire, part = (deterministic_uuid(s) for s in ("file", "wire/0", "sym/R1"))
    text = (f'(kicad_sch\n\t(uuid "{sheet}")\n\t(wire (uuid "{wire}"))\n'
            f'\t(symbol (lib_id "Device:R") (uuid "{part}"))\n'
            f'\t(group "g" (uuid "{deterministic_uuid("g")}") (members "{wire}" "{part}"))\n)\n')
    tree = sexpr.loads(scoped_text(text, sheet))
    new = str(sexpr.value_of(sexpr.first(tree, "wire"), "uuid"))
    assert new != wire
    assert [str(m) for m in sexpr.first(sexpr.first(tree, "group"), "members")[1:]] == [new, part]
    assert str(sexpr.value_of(tree, "uuid")) == sheet
