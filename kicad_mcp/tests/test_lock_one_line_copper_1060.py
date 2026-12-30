"""#1060 — ``lock_routed_copper`` edited a board line by line: a track or via written
on one line got its ``(locked yes)`` after the block's own closing parenthesis, and
KiCad could not load the board. Arcs were not locked at all, in any layout."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.autorouter.residual_route import (
    lock_for_router,
    lock_routed_copper,
    locked_copper_uuids,
    unlock_copper,
)

_UUID = "00000000-0000-4000-8000-00000000000{}"
SEGMENT = ('(segment (start 5 5) (end 10 5) (width 0.2) (layer "F.Cu") (net 1) '
           f'(uuid "{_UUID.format(1)}"))')
VIA = ('(via (at 10 5) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 1) '
       f'(uuid "{_UUID.format(2)}"))')
ARC = ('(arc (start 10 10) (mid 12 11) (end 14 10) (width 0.2) (layer "F.Cu") (net 2) '
       f'(uuid "{_UUID.format(3)}"))')
ONE_LINE = {"segment": SEGMENT, "via": VIA, "arc": ARC}

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger" / "solar_charger.kicad_pcb"


def _multi_line(block: str) -> str:
    """The same block as KiCad writes it: each child on its own line."""
    node = re.sub(r" \((?=start|mid|end|at|size|drill|width|layer|net|uuid)", "\n\t\t(", block)
    return node[:-1] + "\n\t)"


def _board(*blocks: str) -> str:
    return ('(kicad_pcb\n\t(version 20241229)\n\t(generator "pcbnew")\n'
            '\t(general\n\t\t(thickness 1.6)\n\t)\n\t(paper "A4")\n'
            '\t(layers\n\t\t(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)\n'
            '\t\t(25 "Edge.Cuts" user)\n\t)\n'
            '\t(net 0 "")\n\t(net 1 "A")\n\t(net 2 "B (x)")\n'
            '\t(gr_rect (start 0 0) (end 30 30) (stroke (width 0.1) (type solid))'
            ' (fill no) (layer "Edge.Cuts"))\n'
            + "".join(f"\t{b}\n" for b in blocks) + ")\n")


def _write(tmp_path: Path, *blocks: str) -> Path:
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board(*blocks))
    return pcb


def _locks(pcb: Path) -> dict[str, int]:
    """``{tag: how many (locked yes) children}`` summed over the board's copper."""
    doc = sexpr.load(pcb)
    return {tag: sum(sexpr.tag_of(child) == "locked" for node in sexpr.find_all(doc, tag)
                     for child in node) for tag in ONE_LINE}


@pytest.mark.parametrize("kind", ONE_LINE)
def test_one_line_copper_is_locked_and_the_lock_comes_off(tmp_path, kind):
    pcb = _write(tmp_path, ONE_LINE[kind])
    before = pcb.read_text()
    added = lock_for_router(pcb)
    assert len(added) == 1
    assert _locks(pcb) == {tag: int(tag == kind) for tag in ONE_LINE}
    # between the layer and the net: the order KRT's own reader needs
    assert re.search(r'\(layers? [^)]*\) \(locked yes\) \(net', pcb.read_text())
    assert unlock_copper(pcb, added) == 1
    assert pcb.read_text() == before


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
@pytest.mark.parametrize("kind", ONE_LINE)
def test_kicad_loads_the_locked_board(tmp_path, kind):
    """KiCad's own re-save of the result still has the item, locked."""
    pcb = _write(tmp_path, ONE_LINE[kind])
    lock_routed_copper(pcb)
    report = tmp_path / "drc.json"
    drc = subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(report),
                          str(pcb)], capture_output=True, text=True, check=False)
    assert drc.returncode == 0, drc.stdout + drc.stderr
    assert "violations" in json.loads(report.read_text())
    subprocess.run(["kicad-cli", "pcb", "upgrade", "--force", str(pcb)],
                   capture_output=True, text=True, check=True)
    assert _locks(pcb)[kind] == 1


def test_a_block_is_locked_the_same_on_one_line_as_on_many(tmp_path):
    one, many = tmp_path / "one.kicad_pcb", tmp_path / "many.kicad_pcb"
    one.write_text(_board(*ONE_LINE.values()))
    many.write_text(_board(*map(_multi_line, ONE_LINE.values())))
    counts = {"segments": 1, "arcs": 1, "vias": 1, "skipped_excluded": 0}
    assert lock_routed_copper(one) == lock_routed_copper(many) == counts
    assert sexpr.load(one) == sexpr.load(many)
    assert '\n\t\t(layer "F.Cu")\n\t\t(locked yes)\n\t\t(net 1)\n' in many.read_text()


@pytest.mark.parametrize("layout", [str, _multi_line], ids=["one_line", "many_lines"])
def test_locked_copper_is_not_locked_twice(tmp_path, layout):
    pcb = _write(tmp_path, *map(layout, ONE_LINE.values()))
    lock_routed_copper(pcb)
    once = pcb.read_text()
    assert _locks(pcb) == {"segment": 1, "via": 1, "arc": 1}
    assert lock_routed_copper(pcb) == {
        "segments": 0, "arcs": 0, "vias": 0, "skipped_excluded": 0}
    assert pcb.read_text() == once


@pytest.mark.parametrize("flag", ["(locked\n\t\t\tyes)", "(locked)", "locked"])
def test_another_spelling_of_the_lock_counts_as_locked(tmp_path, flag):
    pcb = _write(tmp_path, SEGMENT.replace("(width", f"{flag} (width"))
    before = pcb.read_text()
    assert lock_routed_copper(pcb)["segments"] == 0
    assert pcb.read_text() == before


def test_an_explicit_unlocked_flag_is_replaced(tmp_path):
    pcb = _write(tmp_path, SEGMENT.replace("(layer", "(locked no) (layer"))
    assert lock_routed_copper(pcb)["segments"] == 1
    assert _locks(pcb)["segment"] == 1
    assert locked_copper_uuids(pcb.read_text()) == {_UUID.format(1)}


def test_an_excluded_net_stays_free_on_one_line(tmp_path):
    """The net's name holds a parenthesis, and comes from the board's net table."""
    pcb = _write(tmp_path, *ONE_LINE.values())
    assert lock_routed_copper(pcb, exclude_nets=["b (X)"]) == {
        "segments": 1, "arcs": 0, "vias": 1, "skipped_excluded": 1}
    assert _locks(pcb) == {"segment": 1, "via": 1, "arc": 0}


def test_kicads_own_layout_is_edited_as_before(tmp_path):
    """solar_charger's board, saved by KiCad: one line after each layer token and
    every other byte the input's, which is what the line edit wrote."""
    text = SOLAR.read_text()
    pcb = tmp_path / SOLAR.name
    pcb.write_text(text)
    lock_routed_copper(pcb)
    want = re.sub(
        r'(\n\t\((?:segment|via)\n(?:\t\t(?!\(layer|\(locked)[^\n]*\n)*\t\t\(layers? [^\n]*\))'
        r'(?!\n\t\t\(locked yes\))', r"\1\n\t\t(locked yes)", text)
    assert want.count("(locked yes)") - text.count("(locked yes)") > 1000
    assert pcb.read_text() == want


def test_child_spans_goes_by_tokens():
    block = '(via (at 1 2)(layers "F (1)" "B \\") x")\n (net 1 "a") free (tenting (front no)))'
    assert [(tag, block[a:b]) for tag, a, b in sexpr.child_spans(block)] == [
        ("at", "(at 1 2)"), ("layers", '(layers "F (1)" "B \\") x")'),
        ("net", '(net 1 "a")'), ("tenting", "(tenting (front no))")]
