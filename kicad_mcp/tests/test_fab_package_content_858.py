"""#858 — a fab package is held to what the current design draws and is made of.

Before, an empty, cut-off, swapped or out-of-date gerber passed ``diff_gerbers_vs_pcb``
and ``design_review``'s ``fab_package`` row, and so did a part missing from the BOM and
the placement file, a changed value or a wrong quantity. Each planted fault below is one.
"""
from __future__ import annotations

import asyncio
import csv
import json
import re
import shutil
from pathlib import Path

import pytest
from silkrein.core.cli import KiCadCli
from silkrein.fab import fab_package_parts as parts
from silkrein.fab import gerber_content as gc
from silkrein.fab import gerber_inspect as gi
from silkrein.fab.fab_completeness import check_fab_package, pnp_bom_check
from silkrein.fab.fab_package_parts import Line, Part, bom_findings
from silkrein.server import design_review as dr

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
FIXTURE = (Path(__file__).resolve().parents[2]
           / "evals/fixtures/planted_defects/mcu_blink_swd/project")
_PASTE = '\t\t(3 "B.Mask" user)\n'


def _export(project: Path, out: Path, **options) -> None:
    from silkrein.fab.manufacturing import export_fab_package
    pkg = export_fab_package(project, out, include_3d=False, bom_variants=["raw", "jlcpcb"],
                             pos_variants=["jlcpcb"], **options)
    assert pkg.errors == []


@pytest.fixture(scope="module")
def exported(tmp_path_factory) -> Path:
    """A clean project with its package: ``proj/`` and ``pkg/``. The fixture board's layer
    table has no paste layers, which is a finding of its own (#105); it gets them here."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    root = tmp_path_factory.mktemp("exported_858")
    shutil.copytree(FIXTURE, root / "proj")
    pcb = root / "proj/mcu_blink.kicad_pcb"
    text = pcb.read_text()
    assert text.count(_PASTE) == 1
    pcb.write_text(text.replace(
        _PASTE, _PASTE + '\t\t(13 "F.Paste" user)\n\t\t(15 "B.Paste" user)\n'))
    _export(root / "proj", root / "pkg")
    return root


class Case:
    """A copy of the project and its package to plant a fault in."""

    def __init__(self, root: Path):
        self.pcb = root / "proj/mcu_blink.kicad_pcb"
        self.sch = root / "proj/mcu_blink.kicad_sch"
        self.pkg = root / "pkg"

    def gerber(self, name: str) -> Path:
        return next((self.pkg / "gerbers").glob(f"*-{name}.*"))

    def edit(self, path: Path, old: str, new: str) -> None:
        text = path.read_text()
        assert old in text, old
        path.write_text(text.replace(old, new))

    def layers(self) -> dict[str, str]:
        """Layer -> problem, by ``diff_gerbers_vs_pcb``."""
        res = gi.diff_gerbers_vs_pcb(self.pkg, self.pcb).to_dict()
        check = next(c for c in res["checks"] if c["name"] == "layer_content")
        assert res["not_compared"]
        assert check["ok"] is not bool(check["detail"].get("differs"))
        assert res["ok"] is check["ok"]
        return {d["layer"]: d["problem"] for d in check["detail"].get("differs", ())}

    def review(self) -> dict:
        return dr._fab_package(dr.Review(sch=self.sch, pcb=self.pcb, fab_dir=self.pkg))

    def problems(self) -> dict[str, list[str]]:
        """Check -> what it said about each part, by ``design_review``."""
        got = self.review()
        return {w["check"]: w.get("parts", []) for w in got.get("worst", ())}


@pytest.fixture
def case(exported, tmp_path) -> Case:
    for name in ("proj", "pkg"):
        shutil.copytree(exported / name, tmp_path / name)
    return Case(tmp_path)


# --- BF-02: what the gerbers draw ---------------------------------------------------

def _undrawn(path: Path) -> None:
    keep = [x for x in path.read_text().splitlines(True)
            if not re.match(r"D\d\d+\*|X|G0|G3", x)]
    path.write_text("".join(keep))


def _swap(a: Path, b: Path) -> None:
    x, y = a.read_bytes(), b.read_bytes()
    a.write_bytes(y)
    b.write_bytes(x)


def _half(path: Path) -> None:
    lines = path.read_text().splitlines(True)
    path.write_text("".join(lines[:len(lines) // 2]))


def _swap_nets(c: Case) -> None:
    """The two SWD pads of J2 exchange their nets; nothing is drawn differently."""
    text = c.pcb.read_text()
    at = text.index('"J2"')
    start, end = text.rindex("(footprint ", 0, at), text.find("\n\t(footprint ", at)
    block = text[start:end]
    a, b = (re.search(rf'\(net (?:\d+ )?"{n}"\)', block)[0] for n in ("SWDIO", "SWCLK"))
    swapped = block.replace(a, "@").replace(b, a).replace("@", b)
    c.pcb.write_text(text[:start] + swapped + text[end:])


LAYER_FAULTS = {
    "track_moved": (lambda c: c.edit(c.pcb, "3.27 9.6644)", "3.27 9.0)"),
                    {"B.Cu": "2 of the board's"}),
    "two_nets_exchanged": (_swap_nets, {"F.Cu": "another net: J2.", "B.Cu": "another net: J2."}),
    "copper_empty": (lambda c: _undrawn(c.gerber("F_Cu")), {"F.Cu": "draws nothing"}),
    "copper_cut_short": (lambda c: _half(c.gerber("F_Cu")), {"F.Cu": "cut short"}),
    "copper_swapped": (lambda c: _swap(c.gerber("F_Cu"), c.gerber("B_Cu")),
                       {"F.Cu": "holds B.Cu", "B.Cu": "holds F.Cu"}),
    "mask_empty": (lambda c: _undrawn(c.gerber("F_Mask")), {"F.Mask": "draws nothing"}),
    "masks_swapped": (lambda c: _swap(c.gerber("F_Mask"), c.gerber("B_Mask")),
                      {"F.Mask": "holds B.Mask", "B.Mask": "holds F.Mask"}),
}


@needs_kicad
@pytest.mark.parametrize("fault", LAYER_FAULTS)
def test_a_gerber_that_is_not_this_boards_names_the_layer(case, fault):
    plant, want = LAYER_FAULTS[fault]
    plant(case)
    got = case.layers()
    assert set(got) == set(want)
    for layer, words in want.items():
        assert words in got[layer]
    row = case.review()
    assert row["status"] == "findings"
    said = next(w for w in row["worst"] if w["check"] == "layer_content")["layers"]
    assert {s.split(":")[0] for s in said} == set(want)


@needs_kicad
def test_an_unchanged_package_passes_and_lists_what_was_not_compared(case):
    row = case.review()
    assert (row["status"], row["findings"]) == ("pass", 0), row
    assert {"PDF", "part numbers"} <= {w for n in row["not_compared"]
                                      for w in ("PDF", "part numbers") if w in n["what"]}


@needs_kicad
@pytest.mark.parametrize("manifest", [True, False], ids=["manifest", "no_manifest"])
@pytest.mark.parametrize("refill", [True, False], ids=["refilled", "stored"])
def test_either_fill_is_compared_with_the_same_fill(exported, tmp_path, refill, manifest):
    """The stored fill is made to differ from a refill: one of its
    corners is pulled to the middle of the board."""
    shutil.copy(exported / "proj/mcu_blink.kicad_pro", tmp_path)
    pcb, out = tmp_path / "mcu_blink.kicad_pcb", tmp_path / "pkg"
    text = (exported / "proj/mcu_blink.kicad_pcb").read_text()
    points = text.index("(pts", text.index("(filled_polygon"))
    first = text.index("(xy ", points)
    second = text.index("(xy ", first + 1)
    pcb.write_text(text[:first] + "(xy 20 15) " + text[second:])
    assert KiCadCli().export_gerbers(pcb, out / "gerbers", check_zones=refill).ok
    claim = {"files": [], "zone_refill": {"refill_zones": refill}}
    if manifest:
        (out / "manifest.json").write_text(json.dumps(claim))
    check, _ = gc.content_check(out, pcb)
    assert check["ok"] is True, check
    assert check["detail"]["fill"] == ("refilled" if refill else "stored")
    if manifest:                    # the same gerbers under the other claim are refused
        claim["zone_refill"]["refill_zones"] = not refill
        (out / "manifest.json").write_text(json.dumps(claim))
        check, _ = gc.content_check(out, pcb)
        assert [d["layer"] for d in check["detail"]["differs"]] == ["B.Cu"]
        assert "filled areas differ" in check["detail"]["differs"][0]["problem"]


@needs_kicad
def test_a_board_only_saved_again_still_matches(case):
    assert json.loads((case.pkg / "manifest.json").read_text())["source"]["pcb_sha256"] == (
        gi._sha256(case.pcb))
    case.pcb.write_text(case.pcb.read_text() + "\n")
    check, _ = gc.content_check(case.pkg, case.pcb)
    assert check["ok"] is True
    assert check["detail"]["board_changed_since_export"] is True


@needs_kicad
def test_a_file_changed_after_the_export_is_found_by_its_hash(case):
    path = case.gerber("F_Cu")
    path.write_text(path.read_text().replace("M02*", "G04 looked at*\nM02*"))
    [bad] = case.review()["worst"]
    assert bad["check"] == "manifest_sha256" and bad["files"] == [f"gerbers/{path.name}"]


@needs_kicad
def test_without_a_plot_only_the_manifest_can_vouch(case, monkeypatch):
    def gone(*_a, **_k):
        msg = "no kicad-cli"
        raise FileNotFoundError(msg)
    monkeypatch.setattr("silkrein.core.cli.find_kicad_cli", gone)
    check, _ = gc.content_check(case.pkg, case.pcb)
    assert (check["ok"], check["detail"]["compared_by"]) == (True, "manifest hashes")
    (case.pkg / "manifest.json").unlink()
    check, left = gc.content_check(case.pkg, case.pcb)
    assert (check["ok"], check["detail"]["checked"]) == (False, False)
    assert "no kicad-cli" in check["detail"]["reason"]
    assert "what the gerbers draw" in [n["what"] for n in left]


@needs_kicad
def test_a_package_on_the_drill_origin_is_compared_there(case):
    case.edit(case.pcb, "(setup\n", "(setup\n\t\t(aux_axis_origin 5 25)\n")
    out = case.pkg.with_name("aux")
    res = KiCadCli()._run("pcb", "export", "gerbers", str(case.pcb), "-o", f"{out}/",
                          "--use-drill-file-origin", "--check-zones")
    assert res.ok, res.stderr
    assert gc.content_check(out, case.pcb, shift_mm=(5.0, -25.0))[0]["ok"] is True
    assert gc.content_check(out, case.pcb)[0]["ok"] is False
    check = next(c for c in gi.diff_gerbers_vs_pcb(out, case.pcb).checks
                 if c["name"] == "layer_content")
    assert check["ok"] is True, check


@needs_kicad
def test_a_plot_of_another_kicad_is_compared_by_area(case, monkeypatch):
    """The same track drawn in two pieces is the same copper; a longer one is not."""
    path = case.gerber("F_Cu")
    text = re.sub(r"(GenerationSoftware,KiCad,Pcbnew,)[^*]*", r"\g<1>9.0.2", path.read_text())
    m = re.search(r"X(\d+)Y(-\d+)D02\*\nX(\d+)Y(-\d+)D01\*\n", text)
    x0, y0, x1, y1 = map(int, m.groups())
    mid = f"X{(x0 + x1) // 2}Y{(y0 + y1) // 2}D01*\n"
    head, tail = m[0].splitlines(True)
    path.write_text(text.replace(m[0], head + mid + tail, 1))
    assert case.layers() == {}
    path.write_text(text.replace(m[0], head + tail + f"X{x1 + 3000000}Y{y1}D01*\n", 1))
    assert "mm2 differ" in case.layers()["F.Cu"]
    monkeypatch.setattr(gc, "_areas_differ", lambda *_a: None)      # no gerbonara
    check, left = gc.content_check(case.pkg, case.pcb)
    assert (check["ok"], check["detail"]["checked"]) == (False, False)
    assert left[0]["what"] == "F.Cu" and "gerbonara" in left[0]["why"]


def test_silkscreen_with_the_mask_openings_cut_out_is_the_boards():
    drawn = {("draw", "C,0.12", True, "1", 0, 0, 5, 0, 0, 0): 2}
    board = gc.Drawn(objects=gc.Counter(drawn))
    cut = gc.Drawn(objects=gc.Counter({**drawn, ("flash", "C,1", False, 1, 1): 1}))
    extra = gc.Drawn(objects=gc.Counter({**drawn, ("flash", "C,1", True, 1, 1): 1}))
    assert gc._same_silk(cut, board) is True
    assert gc._same_silk(extra, board) is False
    assert gc._same_silk(board, cut) is False


def test_inspect_gerbers_warns_of_a_file_cut_short(tmp_path):
    (tmp_path / "b-F_Cu.gtl").write_text("%TF.FileFunction,Copper,L1,Top*%\n%FSLAX46Y46*%\n")
    (tmp_path / "b-B_Cu.gbl").write_text(
        "%TF.FileFunction,Copper,L2,Bot*%\n%FSLAX46Y46*%\nM02*\n")
    assert [w.split(":")[0] for w in gi._cut_short_notes(tmp_path)] == ["b-F_Cu.gtl"]


# --- BF-06: the parts ---------------------------------------------------------------

def _drop_r1(c: Case, *names: str) -> None:
    for name in names:
        path = c.pkg / name
        text = path.read_text()
        path.write_text(re.sub(r'(?m)^"?R1"?,.*\n', "", text))
        assert path.read_text() != text, name


def _new_value(c: Case) -> None:
    for path in (c.pcb, c.sch):
        c.edit(path, '"Value" "270"', '"Value" "2.7k"')


def _new_part(c: Case) -> None:
    text = c.pcb.read_text()
    at = text.index('"Reference" "R1"')
    start, end = text.rindex("\n\t(footprint ", 0, at), text.index("\n\t)\n", at) + 3
    block = re.sub(r"\n\t\t\(path [^\n]*", "", text[start:end])
    block = re.sub(r'\(uuid "[^"]{4}', '(uuid "9999', block.replace('"R1"', '"C99"'))
    block = re.sub(r"\n\t\t\(at \S+ [^\s)]+", "\n\t\t(at 33 26", block, count=1)
    c.pcb.write_text(text[:start] + block + text[start:])


PART_FAULTS = {
    "r1_in_no_file": (
        lambda c: _drop_r1(c, "bom.csv", "bom.jlcpcb.csv", "pick_and_place.csv",
                           "pick_and_place.jlcpcb.csv"),
        {"placement_complete": ["R1: on the board and not in the placement file"],
         "bom_vs_schematic": ["bom.csv R1: in the schematic and not in the BOM",
                              "bom.jlcpcb.csv R1: in the schematic and not in the BOM"]}),
    "part_added_to_the_board": (
        _new_part, {"placement_complete": ["C99: on the board and not in the placement file"]}),
    "value_changed": (
        _new_value, {"bom_vs_schematic": [f"{f} R1: 270 in the BOM, 2.7k in the schematic"
                                          for f in ("bom.csv", "bom.jlcpcb.csv")]}),
    "quantity_wrong": (
        lambda c: c.edit(c.pkg / "bom.csv", 'C_0603","2"', 'C_0603","1"'),
        {"bom_vs_schematic": ["bom.csv C1: quantity 1 for 2 part(s): C1,C5"]}),
    "r1_not_in_the_vendor_bom": (
        lambda c: _drop_r1(c, "bom.jlcpcb.csv"),
        {"bom_vs_schematic": ["bom.jlcpcb.csv R1: in the schematic and not in the BOM"]}),
}


@needs_kicad
@pytest.mark.parametrize("fault", PART_FAULTS)
def test_a_part_that_is_not_the_designs_is_named(case, fault):
    plant, want = PART_FAULTS[fault]
    plant(case)
    got = case.problems()
    got.pop("layer_content", None)          # the added part is not on the films either
    assert got == want


@needs_kicad
def test_dnp_and_excluded_parts_are_not_asked_for(case):
    """R2 is DNP in the schematic; R1 stays in the BOM and out of the placement file."""
    text = case.sch.read_text()
    at = text.index('"Reference" "R2"')
    flag = text.rindex("(dnp no)", 0, at)
    case.sch.write_text(text[:flag] + "(dnp yes)" + text[flag + len("(dnp no)"):])
    board = case.pcb.read_text()
    at = board.index('"Reference" "R1"')
    attr = board.index("(attr smd", at)
    assert attr < board.index("\n\t(footprint ", at)
    case.pcb.write_text(board[:attr] + "(attr smd exclude_from_pos_files"
                        + board[attr + len("(attr smd"):])
    shutil.rmtree(case.pkg)
    _export(case.pcb.parent, case.pkg)
    placed = {r[0] for r in csv.reader((case.pkg / "pick_and_place.csv").open())}
    assert not {"R1", "R2"} & placed and "C1" in placed
    got = check_fab_package(case.pcb, case.pkg)
    assert got["ok"] is True, [c for c in got["checks"] if not c["ok"]]
    checks = {c["name"]: c for c in got["checks"]}
    assert checks["placement_complete"]["excluded"] == ["R1"]


@needs_kicad
def test_with_no_schematic_the_boms_are_not_a_pass(case):
    case.sch.unlink()
    row, _ = parts.bom_check(case.pkg, KiCadCli(), None)
    assert (row["ok"], row["checked"]) == (False, False)
    assert "no schematic" in row["reason"] and "findings" not in row
    _drop_r1(case, "bom.jlcpcb.csv")
    row, _ = parts.bom_check(case.pkg, KiCadCli(), None)
    assert row["findings"] == [{"file": "bom.jlcpcb.csv", "ref": "R1",
                                "problem": "in bom.csv and not in the BOM"}]


def test_a_part_the_design_keeps_out_of_placement_may_be_in_the_bom_alone(tmp_path):
    (tmp_path / "pick_and_place.csv").write_text("Ref,Val\nR1,1k\n")
    (tmp_path / "bom.csv").write_text('"Refs","DNP"\n"R1,TP1",""\n')
    assert pnp_bom_check(tmp_path)["in_bom_not_placed"] == ["TP1"]
    assert pnp_bom_check(tmp_path, ["TP1"])["ok"] is True


_FITTED = {"R7": Part("1k", "L:R_0603", False), "R8": Part("1k", "L:R_0603", False),
           "D1": Part("LED", "L:D_0603", True)}
_QTY = "quantity 3 for 2 part(s): R7,R8"


@pytest.mark.parametrize(("cell", "qty", "want"), [
    ("R7,R8", "2", []),
    ("R7,R7,R8", "3", [("R7", "listed 2 times in one line"), ("R7", _QTY)]),
    ("R7,R7,R8", "2", [("R7", "listed 2 times in one line")]),
    ("r7,R8", "2", [("r7", "in the BOM and not in the schematic"),
                    ("R7", "in the schematic and not in the BOM")]),
])
def test_a_repeated_reference_is_seen_before_the_cell_becomes_a_set(tmp_path, cell, qty, want):
    path = tmp_path / "bom.pcbway.csv"
    path.write_text("Designator,Quantity,Value,Footprint,MPN,Manufacturer,Mount_Type\n"
                    f'"{cell}",{qty},1k,R_0603,,,smt\n')
    got = bom_findings(parts.read_bom(path), _FITTED, vendor=True)
    assert [(f["ref"], f["problem"]) for f in got] == want


def test_dnp_and_repeats_across_lines():
    r7, r8 = Line(("R7",), dnp=False), Line(("R8",), dnp=False)
    d1 = Line(("D1",), dnp=True)
    assert bom_findings([r7, r8, d1], _FITTED, vendor=False) == []
    twice = bom_findings([r7, r7, r8, d1], _FITTED, vendor=False)
    assert twice == [{"ref": "R7", "problem": "on 2 lines"}]
    unmarked = bom_findings([r7, r8, Line(("D1",), dnp=False)], _FITTED, vendor=False)
    assert [f["ref"] for f in unmarked] == ["D1"]
    in_vendor = bom_findings([Line(("R7", "R8", "D1"))], _FITTED, vendor=True)
    assert in_vendor == [{"ref": "D1", "problem": "DNP in the schematic and in a vendor BOM"}]


def test_the_callers_own_columns_are_read_by_their_field(tmp_path):
    path = tmp_path / "bom.generic.csv"
    path.write_text("Where,N,What\n\"R7,R8\",2,1k\n")
    columns = [{"header": "Where", "field": "Reference"}, {"header": "N", "field": "Quantity"},
               {"header": "What", "field": "Value"}]
    assert parts.read_bom(path, columns) == [Line(("R7", "R8"), "1k", None, "2")]
    assert parts.read_bom(path) is None


@needs_kicad
def test_the_tool_returns_the_check_and_what_it_left_out(case):
    from kicad_mcp import server
    out = asyncio.run(server.mcp._tool_manager.call_tool(
        "diff_gerbers_vs_pcb", {"directory": str(case.pkg), "pcb": str(case.pcb)}))
    res = out if isinstance(out, dict) else json.loads(out)
    assert res["ok"] is True and res["not_compared"]


@pytest.mark.parametrize(("gap", "word"), [([], "CLEAN"), ([{"what": "panel/"}], "INCOMPLETE")])
def test_the_command_line_reads_the_list_of_the_check_not_the_standing_one(gap, word):
    from silkrein.server.command.verdict import judge
    check = {"name": gc.NAME, "ok": True, "detail": {"compared": ["F.Cu"], "not_compared": gap}}
    res = {"ok": True, "checks": [check], "not_compared": [*gap, gc.STANDING],
           "warnings": [], "errors": []}
    assert judge("diff_gerbers_vs_pcb", res)[0] == word


def test_a_cut_short_silkscreen_fails_even_when_its_text_varies(tmp_path, monkeypatch):
    """A date or a named font excuses a silkscreen that DIFFERS, never one with no end."""
    from silkrein.fab import gerber_content as gc
    path, plotted = tmp_path / "b-F_Silkscreen.gto", tmp_path / "plot" / "b-F_Silkscreen.gto"
    plotted.parent.mkdir()
    for f in (path, plotted):
        f.write_text("stub")
    monkeypatch.setattr(gc, "gerber_files", lambda d: ([("F.SilkS", plotted)], []))
    monkeypatch.setattr(gc, "compare_layer", lambda *a: {
        "problem": gc.CUT_SHORT, "objects": {"file": 4, "board": 9}})
    got = gc._compare_all([("F.SilkS", path)], plotted.parent, (0, 0),
                          '(gr_text "${CURRENT_DATE}")')
    assert [d["problem"] for d in got["differs"]] == [gc.CUT_SHORT]
    assert got["gaps"] == []
