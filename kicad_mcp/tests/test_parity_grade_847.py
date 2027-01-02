"""#847 (and #972): which differences between a board and its schematic are findings.

KiCad calls each of them a warning, so crossed nets, a reversed LED and a missing part all
read ``pass``. The owner's rule: grade by type; a net that only has another name on the board
is counted and is no finding. What is only a name is decided from which pads are joined.
"""
from __future__ import annotations

import itertools
import re
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records
from silkrein.core.cli import KiCadCli
from silkrein.core.parity_grade import _Nets, grade
from silkrein.fab import fab_drc
from silkrein.server import design_review as dr
from silkrein.server import verify_drc
from silkrein.server.command.verdict import judge
from silkrein.server.tools import core, fab

REPO = Path(__file__).resolve().parents[2]
PLANTED = REPO / "evals/fixtures/planted_defects"
TIMER = REPO / "evals/examples/ne555_pwm_tht"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


# --- what is only a name, no KiCad --------------------------------------------------------

def _graded(monkeypatch, board: list[tuple[str, str]], sheet: dict[str, str],
            *, ids: bool = True) -> tuple[list[str], int]:
    """``(the pads that are findings, how many are only renamed)``. ``board`` has a
    ``(pad, net)`` for each pad, ``""`` for no net; ``sheet`` is ``{pin: net}``. The items are
    those KiCad writes: one per pad whose two names differ, one per pin with no pad."""
    def split(pin):
        ref, _, number = pin.partition(".")
        return ref, number
    pads = [(f"id{i}" if ids else "", *split(pin), net) for i, (pin, net) in enumerate(board)]
    refs = {f"fp-{r}": r for _i, r, _n, _net in pads}
    items = []
    for i, (pin, net) in enumerate(board):
        want = sheet.get(pin)
        if net != (want or ""):
            ref, number = split(pin)
            items.append({"type": "net_conflict", "severity": "warning", "description": pin,
                          "items": [{"uuid": f"id{i}" if ids else "made up at each load",
                                     "description": f"Pad {number} [{net}] of {ref} on F.Cu"}]})
    for pin in sheet.keys() - {pin for pin, _net in board}:
        ref, number = split(pin)
        items.append({"type": "net_conflict", "severity": "warning",
                      "description": f"No pad found for pin {number} in schematic",
                      "items": [{"uuid": f"fp-{ref}", "description": f"Footprint {ref}"}]})
    nets = _Nets(pads, refs, {split(pin): net for pin, net in sheet.items()})
    monkeypatch.setattr(_Nets, "read", classmethod(lambda *_a: nets))
    got = grade({"schematic_parity": items}, "b.kicad_pcb", "b.kicad_sch")
    assert got.total == len(items) == len(got.findings) + got.renamed
    return [f["description"] for f in got.findings], got.renamed


SHEET = {"U1.1": "/SDA", "J1.1": "/SDA", "R1.1": "/SDA",
         "U1.2": "/SCL", "J1.2": "/SCL", "R2.1": "/SCL"}
RENAMED = [(pin, net.strip("/")) for pin, net in SHEET.items()]


@pytest.mark.parametrize("ids", [True, False])
def test_a_net_with_the_same_pads_and_another_name_is_counted(monkeypatch, ids):
    assert _graded(monkeypatch, RENAMED, SHEET, ids=ids) == ([], 6)


def _with(**changes: str) -> list[tuple[str, str]]:
    return [(pin, changes.get(pin.replace(".", "_"), net)) for pin, net in RENAMED]


@pytest.mark.parametrize("ids", [True, False])
def test_two_nets_crossed_at_one_part_are_a_fault_under_any_name(monkeypatch, ids):
    """Each net still has one counterpart by name. The two crossed pads are the findings, and
    the rest of both nets is a rename."""
    found, renamed = _graded(monkeypatch, _with(J1_1="SCL", J1_2="SDA"), SHEET, ids=ids)
    assert (sorted(found), renamed) == (["J1.1", "J1.2"], 4)


def test_a_cross_between_two_parts_only_has_no_right_side(monkeypatch):
    """Nets of two pads: which end is wrong cannot be said, so every pad is a finding."""
    sheet = {"U1.1": "/A", "J1.1": "/A", "U1.2": "/B", "J1.2": "/B"}
    board = [("U1.1", "A"), ("J1.1", "B"), ("U1.2", "B"), ("J1.2", "A")]
    assert _graded(monkeypatch, board, sheet) == (["U1.1", "J1.1", "U1.2", "J1.2"], 0)
    straight = [("U1.1", "A"), ("J1.1", "A"), ("U1.2", "B"), ("J1.2", "B")]
    assert _graded(monkeypatch, straight, sheet) == ([], 4)


def test_two_names_exchanged_over_the_whole_board_are_a_finding(monkeypatch):
    """The pads are joined as drawn, but each rule and limit then holds for the other net."""
    other = {"/SDA": "/SCL", "/SCL": "/SDA"}
    board = [(pin, other[net]) for pin, net in SHEET.items()]
    assert _graded(monkeypatch, board, SHEET) == (list(SHEET), 0)


@pytest.mark.parametrize("path", ["/", "/IO/"])
def test_two_names_exchanged_are_a_finding_without_their_sheet_path(monkeypatch, path):
    """Local labels: the schematic has ``/SDA``, the board ``SDA`` and ``SCL`` exchanged."""
    sheet = {pin: net.replace("/", path) for pin, net in SHEET.items()}
    other = {"/SDA": "SCL", "/SCL": "SDA"}
    board = [(pin, other[net]) for pin, net in SHEET.items()]
    assert _graded(monkeypatch, board, sheet) == (list(SHEET), 0)
    assert _graded(monkeypatch, RENAMED, sheet) == ([], 6)


@pytest.mark.parametrize(("sheet", "straight"), [
    (("/CH1/IN", "/CH2/IN"), ("CH1/IN", "CH2/IN")),                 # the first slash left out
    (("/TOP/CH1/IN", "/TOP/CH2/IN"), ("CH1/IN", "CH2/IN")),         # and a part of the path
    (("/CH1/IN", "/CH2/IN"), ("/TOP/CH1/IN", "/TOP/CH2/IN")),       # a part more than there
    (("/CH1/IO/IN", "/CH2/IO/IN"), ("CH1/IO/IN", "CH2/IO/IN")),     # the sheet above repeated
    (("/IO/P0{slash}0", "/IO/P0{slash}1"), ("IO/P0/0", "IO/P0/1")),     # a slash in the label
    (("/IN", "/CH1/IN"), ("IN", "CH1/IN"))])                        # one on the root sheet
def test_two_names_with_a_part_of_their_path_exchanged_are_a_finding(monkeypatch, sheet,
                                                                     straight):
    """#1342: the last part of both names may be the same, so the path has to be read."""
    pins = [("U1.1", 0), ("J1.1", 0), ("R1.1", 0), ("U1.2", 1), ("J1.2", 1), ("R2.1", 1)]
    drawn = {pin: sheet[k] for pin, k in pins}
    assert _graded(monkeypatch, [(p, straight[1 - k]) for p, k in pins], drawn) == (
        [p for p, _k in pins], 0)
    assert _graded(monkeypatch, [(p, straight[k]) for p, k in pins], drawn) == ([], 6)


def test_a_name_that_fits_both_copies_of_a_sheet_is_counted(monkeypatch):
    """``IN`` says neither channel, and no channel of the schematic is called ``/A`` or ``/B``."""
    drawn = {"U1.1": "/CH1/IN", "J1.1": "/CH1/IN", "U1.2": "/CH2/IN", "J1.2": "/CH2/IN"}
    for one, two in (("IN", "IN_2"), ("/B/IN", "/A/IN")):
        board = [("U1.1", one), ("J1.1", one), ("U1.2", two), ("J1.2", two)]
        assert _graded(monkeypatch, board, drawn) == ([], 4)


def test_a_rename_onto_a_name_the_schematic_gives_to_another_net_is_a_finding(monkeypatch):
    sheet = {**SHEET, "U1.3": "SDA", "J1.3": "SDA"}         # SDA is a net of its own there
    board = [*RENAMED, ("U1.3", "X"), ("J1.3", "X")]
    found, renamed = _graded(monkeypatch, board, sheet)
    assert (sorted(found), renamed) == (["J1.1", "R1.1", "U1.1"], 5)


def test_a_rename_onto_a_net_the_board_has_is_a_short(monkeypatch):
    board = [(pin, "SDA") for pin in SHEET]
    found, renamed = _graded(monkeypatch, board, SHEET)
    assert (len(found), renamed) == (6, 0)


def test_a_net_renamed_in_part_is_open(monkeypatch):
    sheet = dict.fromkeys(("U1.1", "J1.1", "R1.1", "C1.1"), "SDA")
    board = [("U1.1", "SDA"), ("J1.1", "SDA"), ("R1.1", "SDA"), ("C1.1", "SDA_2")]
    assert _graded(monkeypatch, board, sheet) == (["C1.1"], 0)
    # most of it renamed: KiCad says nothing about the pad that kept its name
    board = [("U1.1", "SDA_2"), ("J1.1", "SDA_2"), ("R1.1", "SDA_2"), ("C1.1", "SDA")]
    assert _graded(monkeypatch, board, sheet) == (["U1.1", "J1.1", "R1.1"], 0)


def test_a_renamed_net_with_one_wrong_pad_has_one_finding(monkeypatch):
    sheet = {**dict.fromkeys(("U1.1", "J1.1", "R1.1", "C1.1"), "/VCC"), "R1.2": "/LED"}
    board = [("U1.1", "VCC"), ("J1.1", "VCC"), ("R1.1", "VCC"), ("C1.1", ""), ("R1.2", "LED")]
    assert _graded(monkeypatch, board, sheet) == (["C1.1"], 4)


def test_pads_of_one_number_are_told_apart(monkeypatch):
    """A shield with two legs, one of them on no net and then on a wrong one."""
    sheet = dict.fromkeys(("J1.SH", "C1.2", "C2.2", "U1.4"), "/GND")
    rest = [("J1.SH", "GND"), ("C1.2", "GND"), ("C2.2", "GND"), ("U1.4", "GND")]
    assert _graded(monkeypatch, [("J1.SH", "GND"), *rest], sheet) == ([], 5)
    for net in ("", "CHASSIS"):
        assert _graded(monkeypatch, [("J1.SH", net), *rest], sheet) == (["J1.SH"], 4)


def test_a_pin_or_a_pad_alone_is_joined_to_nothing(monkeypatch):
    lone = {"U1.7": "unconnected-(U1-NC-Pad7)"}
    assert _graded(monkeypatch, [*RENAMED, ("U1.7", "")], {**SHEET, **lone}) == ([], 7)
    assert _graded(monkeypatch, [*RENAMED, ("U1.7", "SPARE")], {**SHEET, **lone}) == ([], 7)
    assert _graded(monkeypatch, [*RENAMED, ("U1.7", "SDA")], {**SHEET, **lone})[0] == ["U1.7"]
    # a pad no symbol pin numbers; a pin the footprint has no pad for
    assert _graded(monkeypatch, [*RENAMED, ("U1.9", "SPARE")], SHEET) == ([], 7)
    assert _graded(monkeypatch, [*RENAMED, ("U1.9", "SDA")], SHEET)[0] == ["U1.9"]
    assert _graded(monkeypatch, RENAMED, {**SHEET, **lone}) == ([], 7)
    assert _graded(monkeypatch, RENAMED, {**SHEET, "U1.7": "/SDA"})[0] == [
        "No pad found for pin 7 in schematic"]


def test_no_finding_means_the_same_pads_are_joined(monkeypatch):
    """Every way to put four pads on the nets A, B, C or none, against five schematics."""
    pins = ("P.1", "P.2", "P.3", "P.4")
    clean = 0
    for drawn in ("AABB", "XXYY", "AAXX", "XXXY", "BBBC"):
        sheet = dict(zip(pins, drawn, strict=True))
        sheet_groups = {frozenset(p for p in pins if sheet[p] == n) for n in drawn}
        for nets in itertools.product(("A", "B", "C", ""), repeat=4):
            board = list(zip(pins, nets, strict=True))
            groups = {frozenset(p for p, n in board if n == net) for net in nets if net}
            groups |= {frozenset([p]) for p, n in board if not n}
            crossed = any(n and n in drawn and n != sheet[p] for p, n in board)
            found, _ = _graded(monkeypatch, board, sheet)
            assert (not found) == (groups == sheet_groups and not crossed), (drawn, board)
            clean += not found
    assert clean > 20


# --- by type, no KiCad ----------------------------------------------------------------------

def _item(kind: str, text: str = "", severity: str = "warning") -> dict:
    return {"type": kind, "severity": severity, "description": text, "items": []}


def test_the_type_says_what_is_a_finding_and_not_the_severity():
    wrong = [_item(k) for k in ("missing_footprint", "extra_footprint", "duplicate_footprints",
                                "a_type_of_a_later_kicad")]
    wrong += [_item("footprint_symbol_mismatch", "Value (1k) doesn't match symbol value (2k)"),
              _item("footprint_symbol_mismatch", "R_0603 doesn't match footprint given by "
                                                 "symbol (kicad_mcp:R_0805)"),
              _item("footprint_symbol_field_mismatch", severity="error")]
    counted = [_item("footprint_symbol_field_mismatch", "Missing symbol field 'MPN'"),
               _item("footprint_symbol_mismatch", "R_0603 doesn't match footprint given by "
                                                  "symbol ()")]
    got = grade({"schematic_parity": [*counted, *wrong]}, None)
    assert list(got.findings) == wrong
    assert got.fields() == {"parity": 9, "parity_findings": 7, "parity_renamed": 0,
                            "parity_warnings": 2}


def test_what_was_not_compared_has_no_count(tmp_path):
    assert grade({"schematic_parity": []}, None, gap="no sheet").fields() == {"parity": None}
    # a conflict, and no file that says whether it is a rename
    got = grade({"schematic_parity": [_item("net_conflict")]}, tmp_path / "gone.kicad_pcb")
    assert (got.findings, got.renamed, got.undecided) == ((), 0, 1)
    assert "no schematic found" in got.fields()["parity_unjudged"]
    rec = fab_drc.summarize_drc_report({"schematic_parity": [_item("net_conflict")]}, None, got)
    assert rec["verdict"] == "incomplete"
    assert any("not known if they are only renamed" in m for m in fab_drc.findings(rec))


# --- KiCad's own items ------------------------------------------------------------------------

def _stage(src: Path, to: Path) -> Path:
    """A copy of the design of the board ``src``, for the board's path in it."""
    to.mkdir()
    for ext in (".kicad_pcb", ".kicad_sch", ".kicad_pro"):
        shutil.copy(src.with_suffix(ext), to)
    return to / src.name


BLINK = PLANTED / "mcu_blink_swd/project/mcu_blink.kicad_pcb"


def _footprint(text: str, ref: str) -> str:
    return next(m[0] for m in re.finditer(r"(?ms)^\t\(footprint .*?^\t\)\n", text)
                if f'"Reference" "{ref}"' in m[0])


def _on(ref: str, change):
    """The board with ``change`` made to the footprint ``ref``."""
    def mutate(text: str) -> str:
        old = _footprint(text, ref)
        return text.replace(old, change(old))
    return mutate


def _again(block: str) -> str:
    """A second R1 in a free corner, joined to nothing: no copper error says it is there."""
    other = re.sub(r'\(uuid "\w{8}', '(uuid "0847cafe', block)
    return re.sub(r'\n\t\t\t\(net "[^"]*"\)', "", other.replace("(at 17.5 19.5)", "(at 34 26)"))


def _exchange(a: str, b: str):
    other = {a: b, b: a}
    return lambda text: re.sub(rf'\(net "({a}|{b})"\)', lambda m: f'(net "{other[m[1]]}")', text)


def _turned(a: str, b: str):
    """The part the other way round: the copper is the same, and so is every clearance."""
    other = {a: b, b: a}
    return lambda text: re.sub(rf'(\(pad )"({a}|{b})"', lambda m: f'{m[1]}"{other[m[2]]}"', text)


#: The seven of the issue and the type KiCad gives each. No copper error, no open net says it.
MUTATIONS = {
    "two nets crossed on the whole board": ("net_conflict", _exchange("SWDIO", "SWCLK")),
    "two nets crossed at the header": ("net_conflict", _on("J2", _turned("2", "4"))),
    "the LED reversed": ("net_conflict", _on("D1", _turned("1", "2"))),
    "a part missing": ("missing_footprint", _on("R1", lambda _b: "")),
    "a part added": ("extra_footprint", _on(
        "R1", lambda b: b + _again(b).replace('"R1"', '"R99"'))),
    "a wrong value": ("footprint_symbol_mismatch", _on(
        "R1", lambda b: re.sub(r'("Value" ")[^"]*', r"\g<1>9k9", b))),
    "a wrong footprint": ("footprint_symbol_mismatch", _on(
        "R1", lambda b: re.sub(r'\(footprint "[^"]*"', '(footprint "Other:R_1206"', b, count=1))),
    "a reference twice": ("duplicate_footprints", _on("R1", lambda b: b + _again(b))),
}


@needs_kicad
@pytest.mark.parametrize("what", MUTATIONS)
def test_a_board_that_is_not_its_schematic_is_a_finding_everywhere(tmp_path, what):
    kind, mutate = MUTATIONS[what]
    pcb = _stage(BLINK, tmp_path / "p")
    sch, text = pcb.with_suffix(".kicad_sch"), pcb.read_text()
    pcb.write_text(mutate(text))
    assert pcb.read_text() != text
    cli = KiCadCli()

    row = dr._drc(dr.Review(sch=sch, pcb=pcb, cli=cli))
    assert row["status"] == "findings" and row["parity_findings"] == row["parity"] > 0
    assert row["parity_warnings"] == 0
    assert "does not match its schematic" in row["reason"]
    assert (row["errors"], row["unconnected"]) == (0, 0)
    (said,) = [w["example"] for w in row["worst"] if w["type"] == kind]
    assert "R1" in said or "R99" in said or "Pad" in said, said

    rec = fab_drc.board_drc_record(cli, pcb, sch, tmp_path / "drc.json")
    assert rec["verdict"] == "fail" and rec["parity_finding_count"] == row["parity"]
    assert any("does not match its schematic" in m for m in fab_drc.findings(rec))

    _run, block, parity = verify_drc.run(cli, pcb, sch, allow_builtin_rules=False)
    assert block["parity_findings"] == len(parity.findings) == row["parity"]


@needs_kicad
def test_strict_drc_refuses_crossed_nets_and_the_commands_say_so(tmp_path):
    pcb = _stage(BLINK, tmp_path / "p")
    pcb.write_text(MUTATIONS["two nets crossed on the whole board"][1](pcb.read_text()))
    out = fab.export_fab_package(str(pcb), str(tmp_path / "a"), include_3d=False)
    assert out["ok"] and out["drc"]["verdict"] == "fail"            # warned, as for an open net
    (said,) = [w for w in out["warnings"] if "does not match its schematic" in w]
    assert "4 difference(s)" in said and "of U1" in said
    assert "4 schematic-parity item(s) (4 to correct" in (tmp_path / "a/README.md").read_text()
    word, why, code = judge("export_fab_package", out)
    assert (word, code) == ("FINDINGS", 1) and "4 differences from the schematic" in why
    strict = fab.export_fab_package(str(pcb), str(tmp_path / "b"), include_3d=False,
                                    strict_drc=True)
    assert strict["ok"] is False
    assert [e for e in strict["errors"] if "does not match its schematic" in e]
    assert judge("verify", core.verify(str(pcb)))[0] == "FINDINGS"


CLEAN = [
    *((f"planted {p.parent.name}", next(p.glob("*.kicad_pcb")), 0)
      for p in sorted(PLANTED.glob("*/project"))),
    ("fab_release_seed", REPO / "evals/fixtures/fab_release_seed/project/ne555_pwm.kicad_pcb", 17),
    *((f"ne555 {p.parent.name[:16]}", p / "ne555_pwm.kicad_pcb", 17)
      for p in sorted(TIMER.glob("2026*/workdir"))),
    ("two_stage_lpf", REPO / "kicad_mcp/examples/phase_8/two_stage_lpf.kicad_pcb", 6)]


@needs_kicad
@pytest.mark.parametrize(("pcb", "renamed"), [c[1:] for c in CLEAN], ids=[c[0] for c in CLEAN])
def test_a_board_that_is_only_renamed_stays_clean_and_says_how_many(tmp_path, pcb, renamed):
    pcb = _stage(pcb, tmp_path / "p")
    sch, cli = pcb.with_suffix(".kicad_sch"), KiCadCli()
    row = dr._drc(dr.Review(sch=sch, pcb=pcb, cli=cli))
    assert (row["status"], row["parity_findings"], row["parity_renamed"]) == ("pass", 0, renamed)
    assert row["parity"] == row["parity_warnings"] >= renamed
    assert "reason" not in row
    rec = fab_drc.board_drc_record(cli, pcb, sch, tmp_path / "drc.json")
    assert (rec["verdict"], rec["parity_renamed_count"]) == ("pass", renamed)
    assert fab_drc.findings(rec) == []


def test_the_clean_boards_are_all_there():
    assert len(CLEAN) == 8 and all(c[1].is_file() for c in CLEAN)


@needs_kicad
def test_two_nets_crossed_on_a_renamed_board_are_a_finding(tmp_path):
    """Its schematic says ``/VIN`` and ``/VOUT``, so no name is the same on both sides."""
    lpf = _stage(CLEAN[-1][1], tmp_path / "p")
    lpf.write_text(_exchange("VIN", "VOUT")(lpf.read_text()))
    row = dr._drc(dr.Review(sch=lpf.with_suffix(".kicad_sch"), pcb=lpf, cli=KiCadCli()))
    assert row["status"] == "findings"
    assert (row["parity_findings"], row["parity_renamed"]) == (3, 3)      # STAGE1 is a rename


@needs_kicad
def test_a_renamed_board_with_one_real_fault_names_the_fault(tmp_path):
    lpf = _stage(CLEAN[-1][1], tmp_path / "p")
    text = lpf.read_text()
    old = _footprint(text, "C2")
    lpf.write_text(text.replace(old, _exchange("VOUT", "GND")(old)))
    row = dr._drc(dr.Review(sch=lpf.with_suffix(".kicad_sch"), pcb=lpf, cli=KiCadCli()))
    assert row["status"] == "findings" and row["parity_findings"] > 0
    assert row["parity_renamed"] > 0
    (example,) = [w["example"] for w in row["worst"] if w["type"] == "net_conflict"]
    assert "of C2" in example or "VOUT" in example


# --- nothing to compare with --------------------------------------------------------------------

@needs_kicad
@pytest.mark.parametrize("how", ["gone", "unreadable"])
def test_with_no_parity_data_nothing_passes(tmp_path, how):
    pcb = _stage(BLINK, tmp_path / "p")
    sch = pcb.with_suffix(".kicad_sch")
    sch.unlink() if how == "gone" else sch.write_text("not a schematic")
    given, cli = (None if how == "gone" else sch), KiCadCli()
    rec = fab_drc.board_drc_record(cli, pcb, given, tmp_path / "drc.json")
    assert (rec["verdict"], rec["parity_checked"]) == ("incomplete", False)
    assert any("not compared with a schematic" in m for m in fab_drc.findings(rec))
    _run, block, _p = verify_drc.run(cli, pcb, given, allow_builtin_rules=False)
    assert block["parity"] is None and block["parity_skipped"]
    fine = {"status": "no_findings"}
    word, why, code = judge("verify", {"erc_completeness": {"errors": 0}, "bring_up": fine,
                                       "legibility": fine, "drc": block})
    assert (word, code) == ("INCOMPLETE", 3) and "schematic against board" in why


@needs_kicad
def test_the_record_of_a_review_that_compared_nothing_has_no_count(tmp_path):
    """The report on disk has an empty list either way; only the run knows. ``verify`` noted
    null here and ``design_review`` after it 0 differences, 0 findings."""
    pcb = _stage(BLINK, tmp_path / "p")
    pcb.with_suffix(".kicad_sch").write_text("not a schematic")
    project = design_records.project_of(pcb)
    project.index.mkdir(parents=True)
    for tool in (core.verify, core.design_review):
        assert tool(str(pcb))
        kept = design_records.read_index(project)[0]["drc"]
        assert kept["written_by"] == tool.__name__
        assert kept["outcome"]["parity"] is None and "parity_findings" not in kept["outcome"]


@needs_kicad
def test_the_readme_gives_no_count_when_the_schematic_cannot_be_read(tmp_path):
    pcb = _stage(BLINK, tmp_path / "p")
    pcb.with_suffix(".kicad_sch").write_text("not a schematic")
    out = fab.export_fab_package(str(pcb), str(tmp_path / "a"), include_3d=False)
    assert out["drc"]["verdict"] == "incomplete"
    readme = (tmp_path / "a/README.md").read_text()
    assert "not compared with a schematic" in readme and "schematic-parity item" not in readme


@needs_kicad
def test_conflicts_nobody_can_judge_are_not_assessed(tmp_path, monkeypatch):
    """The netlist cannot be had: no pass, and no finding that may be a rename."""
    lpf = _stage(CLEAN[-1][1], tmp_path / "p")
    sch = lpf.with_suffix(".kicad_sch")

    def no_netlist(_sch):
        gone = "kicad-cli wrote no netlist"
        raise RuntimeError(gone)
    monkeypatch.setattr("silkrein.core.authoring.netlist_partition.export_netlist", no_netlist)
    row = dr._drc(dr.Review(sch=sch, pcb=lpf, cli=KiCadCli()))
    assert (row["status"], row["findings"]) == ("partly_assessed", 0)
    assert "6 pad(s)" in row["reason"] and "wrote no netlist" in row["reason"]
    assert fab_drc.board_drc_record(KiCadCli(), lpf, sch, tmp_path / "d.json")[
        "verdict"] == "incomplete"


@needs_kicad
def test_verify_compares_a_routed_board_with_the_sheet_it_came_from(tmp_path):
    """kicad-cli reads only the sheet of the board's own name, and said 0 differences."""
    pcb = _stage(BLINK, tmp_path / "p")
    routed = pcb.with_name("mcu_blink.routed.kicad_pcb")
    shutil.copy(pcb, routed)
    shutil.copy(pcb.with_suffix(".kicad_pro"), routed.with_suffix(".kicad_pro"))
    routed.write_text(MUTATIONS["two nets crossed at the header"][1](routed.read_text()))
    block = core.verify(str(routed))["drc"]
    assert block["parity_findings"] > 0 and "parity_skipped" not in block
    assert not routed.with_suffix(".kicad_sch").exists()
