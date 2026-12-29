"""SR-3554 — a net name with a line break died in ``net_roles._split`` on a bare
``AssertionError`` when ``build_project`` drew the schematic.

Two things were wrong, and both are pinned here.

* **the classifier** — ``_split``'s pattern was called total and was not: ``.``
  stops at a line feed, so a name holding one had no match and the ``assert``
  fired. Every string classifies now; a name with a line break is no rail.
* **the build** — with the classifier fixed the build went on and answered
  ``ok: True`` over a schematic and a board that disagree on the name of the
  net. KiCad 10.0.0 keeps a line break in a label's TEXT, and drops every line
  feed and carriage return from the net NAME that label gives
  (``kicad-cli sch export netlist``): the label ``"A\\nB"`` names the net ``AB``,
  the board's pads say ``A\\nB``. That is measured below against KiCad itself.
  So ``build_project`` refuses the name before it writes a file, as data, naming
  the net and what KiCad would call it. A carriage return used to build and
  come back with ``netlist_partition.ok: False``; it is refused the same way.

What is NOT refused, because KiCad carries it: a tab, and a name that is only
spaces or only a tab — the build is as it was, ``netlist_partition`` ``ok``.
A board-only build (``schematic=False``) draws no label: it builds, KiCad loads
the board (SR-3518), and one warning says no schematic can match the name.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest
from silkrein.authoring.authoring import net_name_gate
from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
from silkrein.core.authoring.netlist_partition import _export_netlist
from silkrein.core.authoring.sch import net_roles
from silkrein.core.cli import find_kicad_cli

from kicad_mcp.authoring import build_project
from kicad_mcp.tools import authoring as authoring_tools

# Net names KiCad's schematic netlist cannot carry → the name it gives instead.
LINE_BREAK_NAMES = {
    "A\nB": "AB",           # the issue's own name
    "A\rB": "AB",
    "A\r\nB": "AB",
    "AB\n": "AB",
    "\nAB": "AB",
    "\n": "",               # only a line break: KiCad leaves the net unnamed
    " \r\n ": "  ",
}
# Whitespace KiCad does carry in a net name: the build is not refused.
CARRIED_NAMES = ["A\tB", "\t", "   ", "A B"]


def _have_kicad_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


needs_kicad = pytest.mark.skipif(not _have_kicad_cli(), reason="kicad-cli not installed")


def _spec(*names: str) -> dict:
    """R1 and R2 in parallel: pad 1 on ``names[0]``, pad 2 on ``GND``; each further
    name gets a resistor pair of its own."""
    parts, nets, gnd = [], [], []
    for i, name in enumerate(names):
        a, b = f"R{2 * i + 1}", f"R{2 * i + 2}"
        parts += [{"ref": a, "value": "10k", "lib_id": "Device:R", "footprint": "0603",
                   "at_mm": [50, 50 + 20 * i]},
                  {"ref": b, "value": "1k", "lib_id": "Device:R", "footprint": "0603",
                   "at_mm": [70, 50 + 20 * i]}]
        nets.append({"name": name, "nodes": [[a, "1"], [b, "1"]]})
        gnd += [[a, "2"], [b, "2"]]
    return {"parts": parts, "nets": [*nets, {"name": "GND", "nodes": gnd}]}


def _build(tmp_path: Path, *names: str, **kw) -> dict:
    return build_project(_spec(*names), tmp_path / "out", project_name="c",
                         place_board=False, **kw)


def _kicad(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([find_kicad_cli(), *args], capture_output=True, text=True,
                          timeout=300, check=False, stdin=subprocess.DEVNULL)


# --- the classifier ----------------------------------------------------------

@pytest.mark.parametrize("name", [*LINE_BREAK_NAMES, *CARRIED_NAMES, "", "A\x0bB", "A\u2028B",
                                  "A\nB7", "7\n7"])
def test_every_string_classifies(name):
    """No name raises, and none of these is a rail."""
    stem, index = net_roles.role_stem(name), net_roles.channel_index(name)
    assert isinstance(stem, str)
    assert index is None or isinstance(index, int)
    assert net_roles.is_ground_net(name) is False
    assert net_roles.is_power_net(name) is False
    assert net_roles.rail_role(name)[0] is None


def test_a_line_break_inside_a_name_stays_in_the_stem():
    assert net_roles._split("A\nB") == ("A\nB", None)
    assert net_roles._split("VOUT\n3") == ("VOUT\n", 3)
    assert net_roles._split("a\r\nb12") == ("A\r\nB", 12)


@pytest.mark.parametrize(("name", "split"), [
    ("BST1", ("BST", 1)), ("GND", ("GND", None)), ("0", ("0", None)), ("", ("", None)),
    ("  vout3  ", ("VOUT", 3)), ("+3V3", ("+3V", 3)), ("GND\n", ("GND", None)),
    ("NET-(R1-Pad1)", ("NET-(R1-PAD1)", None)), ("A\tB2", ("A\tB", 2)),
])
def test_a_name_with_no_line_break_splits_as_before(name, split):
    assert net_roles._split(name) == split


def test_a_rail_name_padded_with_a_line_break_is_still_the_rail():
    """``_split`` strips the name's ends, as it always did: the classifier answers for
    the name a reader sees. The BUILD refuses the padded name all the same (below)."""
    assert net_roles.is_ground_net("GND\n") and net_roles.is_ground_net("\r\nGND")


# --- the refusal -------------------------------------------------------------

@pytest.mark.parametrize(("name", "kicad_net"), LINE_BREAK_NAMES.items())
def test_a_net_name_with_a_line_break_is_refused_by_name(tmp_path, name, kicad_net):
    with pytest.raises(net_name_gate.NetNameRefusal) as exc:
        _build(tmp_path, name)
    refusal = exc.value
    assert isinstance(refusal, EmitBlockRefusal) and isinstance(refusal, ValueError)
    assert refusal.nets == [name]
    assert repr(name) in str(refusal) and "line break" in str(refusal)
    assert refusal.items == [{"net": name, "reason": "line_break", "kicad_net": kicad_net,
                              "characters": sorted(set(name) & {"\n", "\r"})}]
    result = refusal.as_result()
    assert result["ok"] is False and result["refused"] is True
    assert result["gate"] == "schematic_net_names" and result["stage"] == "net_names"
    assert result["net_names"] == refusal.items and result["violation_count"] == 1
    assert result["files"] == {}
    assert not (tmp_path / "out").exists()              # before any file is written


def test_one_refusal_names_every_such_net(tmp_path):
    with pytest.raises(net_name_gate.NetNameRefusal) as exc:
        _build(tmp_path, "A\nB", "OK", "C\rD")
    assert exc.value.nets == ["A\nB", "C\rD"]
    assert "'A\\nB'" in str(exc.value) and "'C\\rD'" in str(exc.value)
    assert "'OK'" not in str(exc.value)


def test_the_mcp_tool_returns_the_refusal_as_data(tmp_path):
    result = authoring_tools.build_project(_spec("A\nB"), str(tmp_path / "out"),
                                           project_name="c", place_board=False)
    assert result["ok"] is False and result["refused"] is True
    assert result["gate"] == "schematic_net_names"
    assert [row["net"] for row in result["net_names"]] == ["A\nB"]
    assert result["net_names"][0]["kicad_net"] == "AB"
    assert "'A\\nB'" in result["error"]
    assert not (tmp_path / "out").exists()


def test_the_gate_reads_the_parsed_circuit():
    from silkrein.layout.authoring import pcb_writer
    with pytest.raises(net_name_gate.NetNameRefusal):
        net_name_gate.check_schematic_net_names(pcb_writer.parse_spec(_spec("A\nB")))
    clean = pcb_writer.parse_spec(_spec(*CARRIED_NAMES))
    net_name_gate.check_schematic_net_names(clean)
    assert net_name_gate.line_break_net_names(clean) == []
    assert net_name_gate.schematic_net_name_warning(clean) is None


# --- what KiCad carries is built as before -----------------------------------

@needs_kicad
@pytest.mark.parametrize("name", CARRIED_NAMES)
def test_whitespace_kicad_carries_builds_and_both_files_load(tmp_path, name):
    result = _build(tmp_path, name, sheet_layout="search")
    assert result["ok"] is True
    partition = result["netlist_partition"]
    assert partition["checked"] is True and partition["ok"] is True
    assert partition["names_checked"] is True and partition["renamed"] == []
    assert partition["merged"] == [] and partition["split"] == []
    assert result["board_load"]["ok"] is True
    # KiCad loads the schematic and names the net as the spec does.
    nets = _export_netlist(Path(result["files"]["sch"]))
    assert nets[name] == frozenset({("R1", "1"), ("R2", "1")})
    assert not [w for w in result["warnings"] if "net name" in w]


# --- board-only: no label is drawn -------------------------------------------

@needs_kicad
@pytest.mark.parametrize("name", ["A\nB", "A\rB", "\n"])
def test_a_board_only_build_is_not_refused_and_says_so(tmp_path, name):
    result = _build(tmp_path, name, schematic=False)
    assert result["ok"] is True and result["board_load"]["ok"] is True
    assert not result["files"].get("sch")
    said = [w for w in result["warnings"] if "line break" in w]
    assert len(said) == 1
    assert said[0].startswith("schematic=False: the board was built, but a schematic of this "
                              "spec would be REFUSED")
    assert repr(name) in said[0]


def test_a_board_only_build_of_an_ordinary_name_says_nothing(tmp_path):
    result = _build(tmp_path, "A\tB", schematic=False)
    assert not [w for w in result["warnings"] if "line break" in w or "REFUSED" in w]


# --- the reason, measured against KiCad --------------------------------------

@needs_kicad
@pytest.mark.parametrize(("name", "kicad_net"), [
    (n, k) for n, k in LINE_BREAK_NAMES.items() if k.strip()])
def test_kicad_drops_the_line_break_from_the_net_name_a_label_gives(tmp_path, name, kicad_net):
    """The fact the refusal rests on. A sheet whose one global label reads ``name`` is a
    file KiCad loads and saves back with the label's text intact — and its netlist names
    the net ``kicad_net``. If a later KiCad carries the line break, this goes red and the
    refusal can go."""
    from silkrein.core import sexpr
    result = _build(tmp_path, "PLAINNAME", sheet_layout="search")
    sch = Path(result["files"]["sch"])
    text = sch.read_text()
    assert text.count('(global_label "PLAINNAME"') == 1
    sch.write_text(text.replace('(global_label "PLAINNAME"',
                                f"(global_label {sexpr.quote(name)}"))
    # KiCad loads it, and keeps the label's text when it saves the sheet.
    saved = tmp_path / "saved.kicad_sch"
    saved.write_text(sch.read_text())
    p = _kicad("sch", "upgrade", "--force", str(saved))
    assert p.returncode == 0, p.stdout + p.stderr
    assert re.search(r'\(global_label ("(?:[^"\\]|\\.)*")', saved.read_text())[1] \
        == sexpr.quote(name)
    # The net it names has no line break in it.
    nets = _export_netlist(sch)
    assert name not in nets
    assert nets[kicad_net] == frozenset({("R1", "1"), ("R2", "1")})
    assert net_name_gate.line_break_net_names(
        type("C", (), {"nets": [type("N", (), {"name": name})()]})())[0]["kicad_net"] == kicad_net
