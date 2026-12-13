"""SR-3162 — an impedance target's layer is recorded in the project, so an
unrouted board's impedance table reads the class on the layer it was solved for.

Before: ``declared_impedance_classes`` took a class's layer from where its nets
were routed and otherwise ASSUMED F.Cu, so on a board not yet routed an In1
target (solved on In1) was tabled on F.Cu with F.Cu's impedance — 54.2 ohm for
a 50 ohm line, 98.2 ohm for a 90 ohm pair — in the build result, the fab
bundle's stackup record and ``STACKUP_ORDER_NOTE.txt``.

Now the ``z<ohm>_<net>`` / ``zdiff<ohm>_<class>`` rule of a target off F.Cu
carries a ``(layer "<name>")`` clause: the record the reader prefers, and the
scope of KiCad's width check. An F.Cu target writes no clause, so its rule —
and every board without an off-F.Cu target — is byte-identical.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import fab_stackup as fs
from kicad_mcp.analysis.layout_rules import (
    ImpedanceWidthRule,
    check_impedance_widths,
    impedance_rules_from_dru,
    impedance_width_dru_rules,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.diff_pair_impedance import (
    diff_layers_from_dru,
    diff_pair_dru_rules,
    diff_targets_from_dru,
)
from kicad_mcp.authoring.impedance_coupon import _class_layer, declared_impedance_classes

USB_IN1 = {"netclass": "DiffPair_USB", "zdiff": 90, "layer": "In1.Cu"}
RF_IN1 = {"net": "RF_FEED", "z0": 50, "layer": "In1.Cu"}


def _spec(*targets) -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "U2", "value": "MCU", "footprint": "0603", "at_mm": [106, 50]},
            {"ref": "J1", "value": "USB", "footprint": "0603", "at_mm": [112, 50]},
            {"ref": "J2", "value": "RF", "footprint": "0603", "at_mm": [118, 50]}],
        "nets": [{"name": "USB_D+", "nodes": [["U1", "1"], ["J1", "1"]]},
                 {"name": "USB_D-", "nodes": [["U1", "2"], ["J1", "2"]]},
                 {"name": "RF_FEED", "nodes": [["U2", "1"], ["J2", "1"]]},
                 {"name": "GND", "nodes": [["U2", "2"], ["J2", "2"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer",
                  "controlled_impedance": True, "impedance_solve": "width",
                  "impedance_targets": list(targets)}}


@pytest.fixture(scope="module")
def in1_board(tmp_path_factory) -> tuple[dict, Path]:
    out = tmp_path_factory.mktemp("in1")
    res = build_project(_spec(USB_IN1, RF_IN1), str(out), project_name="w",
                        schematic=False)
    assert res["ok"], res.get("reason")
    return res, out / "w.kicad_pcb"


def _rows(table: list[dict]) -> dict[str, dict]:
    return {r["net_class"]: r for r in table}


# --- the record ---------------------------------------------------------------

def test_the_dru_rules_record_the_inner_layer(in1_board):
    _, pcb = in1_board
    dru = pcb.with_suffix(".kicad_dru")
    text = dru.read_text()
    assert ("(condition \"A.NetName == 'RF_FEED'\")\n\t(layer \"In1.Cu\")\n"
            "\t(constraint track_width") in text
    assert ("(condition \"A.NetClass == 'DiffPair_USB'\")\n\t(layer \"In1.Cu\")\n"
            "\t(constraint track_width") in text
    (rf,) = impedance_rules_from_dru(dru)
    assert (rf.net, rf.layer, rf.width_mm) == ("RF_FEED", "In1.Cu", 0.13)
    assert diff_layers_from_dru(dru) == {"DiffPair_USB": "In1.Cu"}
    assert diff_targets_from_dru(dru) == {"DiffPair_USB": 90.0}   # still read


def test_an_fcu_target_writes_the_rule_as_before():
    """No clause on F.Cu, so a board with no off-F.Cu target is unchanged."""
    rule = ImpedanceWidthRule(net="RF", z0_ohm=50, width_mm=0.3, layer="F.Cu")
    assert impedance_width_dru_rules([rule]) == [(
        "(rule \"z50_RF\"\n\t(condition \"A.NetName == 'RF'\")\n"
        "\t(constraint track_width (min 0.3mm) (opt 0.3mm) (max 0.3mm)))")]
    rec = {"netclass": "DiffPair_USB", "zdiff_ohm": 90.0, "width_mm": 0.2,
           "gap_mm": 0.15, "layer": "F.Cu"}
    assert diff_pair_dru_rules([rec]) == [(
        "(rule \"zdiff90_DiffPair_USB\"\n\t(condition \"A.NetClass == 'DiffPair_USB'\")\n"
        "\t(constraint track_width (min 0.2mm) (opt 0.2mm) (max 0.2mm))\n"
        "\t(constraint diff_pair_gap (opt 0.15mm)))")]


def test_the_layer_is_read_from_the_record_then_the_route_then_assumed():
    rec = {"DiffPair_USB": "In1.Cu", "RF": "In2.Cu"}
    assert _class_layer("DiffPair_USB", ["D+"], rec, {}, "w.kicad_dru") == ("In1.Cu", [])
    assert _class_layer("Z50_RF", ["RF"], rec, {}, "w.kicad_dru") == ("In2.Cu", [])
    layer, notes = _class_layer("Z50_RF", ["RF"], rec, {"RF": "F.Cu"}, "w.kicad_dru")
    assert layer == "In2.Cu" and "solved for In2.Cu" in notes[0]
    assert "ASSUMED" not in notes[0]
    assert _class_layer("Z50_X", ["X"], rec, {"X": "B.Cu"}, "w.kicad_dru") == ("B.Cu", [])
    layer, notes = _class_layer("Z50_X", ["X"], rec, {}, "w.kicad_dru")
    assert layer == "F.Cu" and "ASSUMED" in notes[0]


def test_a_rule_without_a_clause_is_not_read_as_a_record(tmp_path):
    """A DRU written before SR-3162 says nothing about the layer: the routed
    layer (or the assumption) still decides, as it did."""
    pro = tmp_path / "o.kicad_pro"
    pro.write_text(json.dumps({"net_settings": {
        "classes": [{"name": "Default"}, {"name": "Z50_RF", "track_width": 0.3}],
        "netclass_patterns": [{"pattern": "RF", "netclass": "Z50_RF"}]}}))
    (tmp_path / "o.kicad_dru").write_text("(version 1)\n" + impedance_width_dru_rules(
        [ImpedanceWidthRule(net="RF", z0_ohm=50, width_mm=0.3)])[0])
    (cls,) = declared_impedance_classes(tmp_path / "o.kicad_pcb")["classes"]
    assert cls.layer == "F.Cu" and any("ASSUMED" in n for n in cls.notes)


# --- the readers: build result, fab bundle record, order note -----------------

def test_the_unrouted_board_reads_both_classes_on_in1(in1_board):
    """The issue's acceptance: the layer, and the impedance computed on it."""
    res, pcb = in1_board
    classes = {c.name: c for c in declared_impedance_classes(pcb)["classes"]}
    assert {n: (c.layer, c.notes) for n, c in classes.items()} == {
        "DiffPair_USB": ("In1.Cu", []), "Z50_RF_FEED": ("In1.Cu", [])}
    built = _rows((res.get("pcb") or res)["stackup"]["impedance_table"])
    record = fs.stackup_record(pcb)
    bundled = _rows(fs.impedance_table(record))
    assert built == bundled
    for name, target in (("DiffPair_USB", 90.0), ("Z50_RF_FEED", 50.0)):
        row = bundled[name]
        assert row["layer"] == "In1.Cu" and row["target_ohm"] == target
        assert row["computed_z_ohm"] == pytest.approx(target, rel=0.02)
        assert "masked_z_ohm" not in row        # an inner layer has no mask
    note = fs.render_order_note(record, "w")
    for name, target in (("DiffPair_USB", "90"), ("Z50_RF_FEED", "50")):
        line = next(ln for ln in note.splitlines() if ln.strip().startswith(name + "  "))
        assert line.split()[1] == "In1.Cu" and line.split()[4] == target
        assert abs(float(line.split()[5]) / float(target) - 1) < 0.02
    assert "layer In1.Cu" in note and "ASSUMED" not in note


# --- the scope: what the width rule checks ------------------------------------

_SEGS = (('In1.Cu', 0.25, 60), ('F.Cu', 0.25, 64), ('In1.Cu', 0.13, 68))


def _with_segments(src: Path, out: Path) -> Path:
    """``src``'s board + project with three RF_FEED segments: 0.25 mm on In1
    (wrong for the In1 target), 0.25 mm on F.Cu (another layer), 0.13 mm on In1."""
    out.mkdir()
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(src.with_suffix(ext), out / f"w{ext}")
    text = src.read_text()
    net = next(ln.split()[1] for ln in text.splitlines()
               if ln.strip().startswith("(net ") and '"RF_FEED"' in ln)
    segs = "".join(
        f'\t(segment (start 105 {y}) (end 110 {y}) (width {w}) (layer "{lay}") '
        f'(net {net}) (uuid "31620000-0000-0000-0000-0000000000{i:02d}"))\n'
        for i, (lay, w, y) in enumerate(_SEGS))
    cut = text.rstrip().rfind(")")
    board = out / "w.kicad_pcb"
    board.write_text(text[:cut] + segs + ")\n")
    return board


def test_the_width_check_is_scoped_to_the_recorded_layer(in1_board, tmp_path):
    board = _with_segments(in1_board[1], tmp_path / "segs")
    rep = check_impedance_widths(board)
    (rf,) = rep["nets"]
    assert rf["net"] == "RF_FEED" and rf["segments"] == 2        # In1 only
    assert rf["off_target_widths_mm"] == [0.25] and rep["mismatched_nets"] == ["RF_FEED"]


def test_kicad_drc_flags_only_the_wrong_width_on_the_recorded_layer(in1_board, tmp_path):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli unavailable")
    board = _with_segments(in1_board[1], tmp_path / "drc")
    report = board.with_name("drc.json")
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report),
                    str(board)], check=True, capture_output=True, timeout=300)
    hits = [v for v in json.loads(report.read_text())["violations"]
            if v["type"] == "track_width"]
    assert len(hits) == 1, hits
    assert "z50_RF_FEED" in hits[0]["description"]
    assert "on In1.Cu" in hits[0]["items"][0]["description"]
