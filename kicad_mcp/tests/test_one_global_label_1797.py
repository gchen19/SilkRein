"""SR-1797 — a single-sheet build names its nets like its board, for ONE global label per net.

SR-1277's ``single_sheet_global_labels`` promoted every label of every board-level net and
stayed opt-in because the wider glyphs cost the sheet (21 builds: lex worse on 17, LETHALs
added on 8). KiCad only needs one global label per net to use the bare name, so the default
is now ``"one"``: the scorer picks which label, and a net drawn as bare wire gets one at a
pin tip. These pin the default, the rule, and the result through the real gates.
"""
from __future__ import annotations

import inspect
import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.project_builder import build_project

REF = Path(__file__).parent / "datasets/hand_authored_references"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")


def _spec(name: str) -> dict:
    return json.loads((REF / name / "spec.json").read_text())


def _labels(sch: Path, kind: str) -> list[str]:
    return re.findall(rf'^\t\({kind} "([^"]+)"', sch.read_text(), re.MULTILINE)


def _parity(pcb: Path, report: Path) -> list:
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(pcb, report_path=report, schematic_parity=True).report or {}
    return rep.get("schematic_parity") or []


def test_one_is_the_default_everywhere_the_option_is_declared():
    from kicad_mcp.authoring.project_builder_options import _BuildOptions
    from kicad_mcp.tools import authoring
    for fn in (build_project, authoring.build_project):
        assert inspect.signature(fn).parameters["single_sheet_global_labels"].default == "one"
    assert _BuildOptions.__dataclass_fields__["single_sheet_global_labels"].default == "one"


def test_an_unknown_mode_is_refused(tmp_path):
    with pytest.raises(ValueError, match="single_sheet_global_labels"):
        build_project(_spec("ams1117"), str(tmp_path), project_name="x",
                      single_sheet_global_labels="some")


def test_the_project_file_ignores_the_erc_note_this_arrangement_earns(tmp_path):
    from kicad_mcp.authoring.project_writer import build_pro
    build_pro(tmp_path / "p.kicad_pro", sheet_uuid="00000000-0000-4000-8000-000000000000")
    sev = json.loads((tmp_path / "p.kicad_pro").read_text())["erc"]["rule_severities"]
    assert sev["same_local_global_label"] == "ignore"


@needs_cli
def test_the_default_build_agrees_with_its_board_and_promotes_one_label_per_net(tmp_path):
    """lm2662: VIN carries three labels and N_CAPM two. One of each becomes global."""
    res = build_project(_spec("lm2662"), str(tmp_path), project_name="lm2662", place_board=True,
                        sheet_layout="search")                      # #366: the flag pass is its
    sch = Path(res["files"]["sch"])
    report = res["one_global_label"]
    assert report["promoted"] and not report["unlabelled"]
    globals_ = _labels(sch, "global_label")
    assert sorted(globals_) == sorted(report["promoted"]), "exactly one global label per net"
    assert _labels(sch, "label").count("VIN") == 2, "the other labels stay local"
    assert not _parity(Path(res["files"]["pcb"]), tmp_path / "p.json")
    # never a LETHAL for a name
    assert report["lex_after"][0] <= report["lex_before"][0]


@needs_cli
def test_a_net_drawn_as_bare_wire_gets_a_label_and_the_sheet_scores_the_same(tmp_path):
    """flasher_astable wires all six signal nets with no label: KiCad calls them
    ``Net-(Q1-B)`` and the board ``B1``. Each gets one global label at a pin tip — and
    with the off-the-wire candidates there is room for all six at no cost."""
    res = build_project(_spec("flasher_astable"), str(tmp_path), project_name="flasher_astable",
                        place_board=True, sheet_layout="search")
    report = res["one_global_label"]
    assert len(report["added"]) == 6 and report["added"] == report["promoted"]
    assert report["lex_after"][:2] == report["lex_before"][:2], report
    assert not _parity(Path(res["files"]["pcb"]), tmp_path / "p.json")


@needs_cli
def test_false_still_ships_the_disagreement(tmp_path):
    """The off switch is real: the defect reproduces, so the default is what fixes it."""
    res = build_project(_spec("ams1117"), str(tmp_path), project_name="ams1117", place_board=True,
                        single_sheet_global_labels=False)
    assert "one_global_label" not in res
    assert not _labels(Path(res["files"]["sch"]), "global_label")
    items = _parity(Path(res["files"]["pcb"]), tmp_path / "p.json")
    assert any("schematic (/" in i["description"] for i in items)


# --- where a NEW label may go -------------------------------------------------------

def _wire(a, b) -> str:
    return (f"\t(wire\n\t\t(pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))\n"
            "\t\t(stroke (width 0) (type default))\n\t)\n")


def test_a_bare_t_or_a_crossing_is_not_followed_onto_another_nets_wire():
    """KiCad joins wires at a shared endpoint or a junction dot. A wire end resting on the
    middle of another wire is a different net — and a label put there is a short (measured:
    afe4ch arm-E opus, ``multiple_net_names`` and 6 parity items before this rule)."""
    from kicad_mcp.authoring.sch.one_global_label import _wire_vertices
    mine = _wire((10, 10), (20, 10)) + _wire((20, 10), (20, 30))
    foreign = _wire((0, 20), (40, 20)) + _wire((40, 20), (40, 40))      # crosses x=20 at y=20
    tee = _wire((20, 30), (60, 30)) + _wire((30, 30), (30, 50))         # bare T at (30, 30)
    got = _wire_vertices(mine + foreign + tee, [(10.0, 10.0)])
    assert (40.0, 20.0) not in got and (0.0, 20.0) not in got, "followed a crossing"
    assert (30.0, 50.0) not in got, "followed a dotless T"
    assert {(20.0, 10.0), (20.0, 30.0), (60.0, 30.0)} <= set(got)


def test_a_corner_another_nets_wire_passes_over_is_not_offered():
    """A label binds to every wire through its anchor."""
    from kicad_mcp.authoring.sch.one_global_label import _wire_vertices
    mine = _wire((10, 10), (20, 10)) + _wire((20, 10), (20, 30))
    foreign = _wire((0, 30), (40, 30))                                  # runs over (20, 30)
    got = _wire_vertices(mine + foreign, [(10.0, 10.0)])
    assert (20.0, 30.0) not in got and (20.0, 10.0) in got


def test_a_junction_dot_does_join():
    from kicad_mcp.authoring.sch.one_global_label import _wire_vertices
    text = (_wire((10, 10), (50, 10)) + _wire((30, 10), (30, 40))
            + "\t(junction\n\t\t(at 30.0000 10.0000)\n\t)\n")
    assert (30.0, 40.0) in _wire_vertices(text, [(10.0, 10.0)])


def test_a_pass_that_changes_connectivity_is_undone(tmp_path, monkeypatch):
    """The guard of last resort: KiCad's netlist before and after must partition the pins
    the same way, or the sheet goes back as it was and says so."""
    import xml.etree.ElementTree as ET

    from kicad_mcp.authoring import netlist_partition
    from kicad_mcp.authoring.sch import one_global_label as ogl

    sch = tmp_path / "s.kicad_sch"
    original = ('(kicad_sch\n\t(label "A"\n\t\t(at 10.0000 10.0000 0)\n'
                "\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
                '\t\t(uuid "00000000-0000-4000-8000-000000000001")\n\t)\n)\n')
    sch.write_text(original)
    apart = ('<export><nets><net name="/A"><node ref="R1" pin="1"/></net>'
             '<net name="B"><node ref="R2" pin="1"/></net></nets></export>')
    merged = ('<export><nets><net name="A"><node ref="R1" pin="1"/>'
              '<node ref="R2" pin="1"/></net></nets></export>')
    nets = iter([apart, merged])
    monkeypatch.setattr(netlist_partition, "export_netlist",
                        lambda _p: ET.fromstring(next(nets)))
    monkeypatch.setattr(ogl, "_lex", lambda *_a: (0, 0, 0, 0))

    from types import SimpleNamespace
    circuit = SimpleNamespace(nets=[SimpleNamespace(name="A", nodes=[("R1", "1")])])
    report = ogl.promote_one_label_per_net(sch, {"A": "bidirectional"}, circuit=circuit)
    assert report["reverted"] and report["promoted"] == []
    assert report["would_have_promoted"] == ["A"]
    assert sch.read_text() == original


def test_a_netlist_kicad_cannot_export_is_retried_and_never_reverts(tmp_path, monkeypatch):
    """The Windows smoke lane built one spec twice and got two schematics: kicad-cli wrote
    no netlist once, the guard read that as "connectivity changed" and put the sheet back.
    One miss is retried; a check that could not run leaves the promotion and says so."""
    import xml.etree.ElementTree as ET
    from types import SimpleNamespace

    from kicad_mcp.authoring import netlist_partition
    from kicad_mcp.authoring.sch import one_global_label as ogl

    original = ('(kicad_sch\n\t(label "A"\n\t\t(at 10.0000 10.0000 0)\n'
                "\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
                '\t\t(uuid "00000000-0000-4000-8000-000000000001")\n\t)\n)\n')
    same = ET.fromstring('<export><nets><net name="/A"><node ref="R1" pin="1"/></net>'
                         "</nets></export>")
    circuit = SimpleNamespace(nets=[SimpleNamespace(name="A", nodes=[("R1", "1")])])
    monkeypatch.setattr(ogl, "_lex", lambda *_a: (0, 0, 0, 0))

    def run(answers):
        sch = tmp_path / "s.kicad_sch"
        sch.write_text(original)
        it = iter(answers)

        def export(_p):
            a = next(it)
            if a is None:
                msg = "kicad-cli wrote no netlist"
                raise RuntimeError(msg)
            return a
        monkeypatch.setattr(netlist_partition, "export_netlist", export)
        return ogl.promote_one_label_per_net(sch, {"A": "bidirectional"}, circuit=circuit), sch

    report, sch = run([same, None, same])          # one miss after the edit: retried
    assert report["promoted"] == ["A"] and report["guard"] == "passed"
    assert "(global_label" in sch.read_text()

    report, sch = run([same, None, None])          # KiCad never answers: kept, and said
    assert report["promoted"] == ["A"] and report["guard"] == "unverified"
    assert "reverted" not in report and "(global_label" in sch.read_text()
