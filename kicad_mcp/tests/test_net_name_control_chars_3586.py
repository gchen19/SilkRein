"""SR-3586 — a net name holding a vertical tab or form feed died on a bare
``xml.etree.ElementTree.ParseError`` after the schematic was on disk; an empty net name
built and answered ``ok: True`` over a board whose pads are on no net.

What KiCad 10.0.0 does (measured, the last test pins it): it carries U+000B in the net
name (the S-expression netlist names the net ``"A<VT>B"``), but writes the character raw
into the ``kicadxml`` netlist, which is then not well-formed XML 1.0 — and the same goes
for the board's IPC-2581 export. So the name has no XML round trip in KiCad itself.
``build_project`` refuses such a name, and an empty one, before it writes a file, on
every build (a board-only one included), naming the net and the code point.

What is NOT refused: characters XML can hold — tab (and line breaks, which are SR-3554's
refusal on a schematic build), DEL, U+0085, U+2028 and a name of spaces.
"""
from __future__ import annotations

import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest
from silkrein.authoring.authoring import net_name_gate
from silkrein.authoring.authoring.emit_scans import EmitBlockRefusal
from silkrein.core.cli import find_kicad_cli

from kicad_mcp.authoring import build_project
from kicad_mcp.tools import authoring as authoring_tools

XML_ILLEGAL = ["A\x0bB", "A\x0cB", "A\x01B", "A\x1fB", "\x00", "A\x0b\x0cB"]
# Characters XML 1.0 can hold, and KiCad carries in a net name: built as before.
CARRIED = ["A\x7fB", "A\u0085B", "A\u2028B", "A\tB", "   "]


def _have_kicad_cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


needs_kicad = pytest.mark.skipif(not _have_kicad_cli(), reason="kicad-cli not installed")


def _spec(*names: str) -> dict:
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


# --- the gate on its own -----------------------------------------------------

def _circuit(*names: str):
    from silkrein.layout.authoring import pcb_writer
    return pcb_writer.parse_spec(_spec(*names))


@pytest.mark.parametrize("name", [*XML_ILLEGAL, "A\ud800B", "A￾B", "A￿B"])
def test_every_character_xml_cannot_hold_is_named(name):
    rows = net_name_gate.unwritable_net_names(_circuit(name))
    bad = sorted({ch for ch in name if ch in "\x00\x01\x0b\x0c\x1f\ud800￾￿"})
    assert rows == [{"net": name, "reason": "xml_illegal", "characters": bad,
                     "codepoints": [f"U+{ord(c):04X}" for c in bad]}]


@pytest.mark.parametrize("name", [*CARRIED, "A\nB", "A\rB", "ÄB", "A\U0001F600B", "VCC"])
def test_a_character_xml_holds_is_not_flagged(name):
    assert net_name_gate.unwritable_net_names(_circuit(name)) == []
    net_name_gate.check_net_names(_circuit(name))


def test_an_empty_name_is_flagged():
    assert net_name_gate.unwritable_net_names(_circuit("OK", "")) == [
        {"net": "", "reason": "empty", "characters": [], "codepoints": []}]


# --- the refusal, on every build ---------------------------------------------

@pytest.mark.parametrize("schematic", [True, False])
@pytest.mark.parametrize("name", XML_ILLEGAL)
def test_a_name_xml_cannot_hold_is_refused_before_any_file(tmp_path, name, schematic):
    with pytest.raises(net_name_gate.NetNameRefusal) as exc:
        _build(tmp_path, name, schematic=schematic)
    refusal = exc.value
    assert isinstance(refusal, EmitBlockRefusal) and isinstance(refusal, ValueError)
    assert refusal.nets == [name]
    assert repr(name) in str(refusal) and "XML" in str(refusal)
    for ch in set(name) - {"A", "B"}:
        assert f"U+{ord(ch):04X}" in str(refusal)
    result = refusal.as_result()
    assert result["ok"] is False and result["refused"] is True
    assert result["gate"] == "net_names" and result["stage"] == "net_names"
    assert result["net_names"] == refusal.items and result["files"] == {}
    assert not (tmp_path / "out").exists()


@pytest.mark.parametrize("schematic", [True, False])
def test_an_empty_name_is_refused_before_any_file(tmp_path, schematic):
    with pytest.raises(net_name_gate.NetNameRefusal) as exc:
        _build(tmp_path, "", schematic=schematic)
    assert exc.value.gate == "net_names" and exc.value.nets == [""]
    assert "empty name" in str(exc.value)
    assert not (tmp_path / "out").exists()


def test_one_refusal_names_every_such_net(tmp_path):
    with pytest.raises(net_name_gate.NetNameRefusal) as exc:
        _build(tmp_path, "A\x0bB", "OK", "", "C\x0cD")
    assert exc.value.nets == ["A\x0bB", "", "C\x0cD"]
    assert "'OK'" not in str(exc.value)


def test_the_mcp_tool_returns_the_refusal_as_data(tmp_path):
    result = authoring_tools.build_project(_spec("A\x0bB"), str(tmp_path / "out"),
                                           project_name="c", place_board=False)
    assert result["ok"] is False and result["refused"] is True
    assert result["gate"] == "net_names"
    assert result["net_names"][0]["codepoints"] == ["U+000B"]
    assert "'A\\x0bB'" in result["error"]
    assert not (tmp_path / "out").exists()


# --- what XML can hold is built as before ------------------------------------

@needs_kicad
@pytest.mark.parametrize("name", ["A\x7fB", "A\u0085B", "A\u2028B"])
def test_a_character_xml_holds_builds_with_the_partition_ok(tmp_path, name):
    result = _build(tmp_path, name)
    assert result["ok"] is True and result["board_load"]["ok"] is True
    partition = result["netlist_partition"]
    assert partition["checked"] is True and partition["ok"] is True
    assert partition["renamed"] == []


# --- the reason, measured against KiCad --------------------------------------

@needs_kicad
@pytest.mark.parametrize("ch", ["\x0b", "\x0c"])
def test_kicad_carries_the_character_but_its_xml_netlist_cannot_be_read(tmp_path, ch):
    """The fact the refusal rests on. A sheet whose one global label reads ``A<ch>B``
    loads; KiCad's S-expression netlist names the net with the character in it, and its
    XML netlist is not well-formed. If a later KiCad escapes it (or drops it), this goes
    red and the refusal should be revisited."""
    from silkrein.core import sexpr
    result = _build(tmp_path, "PLAINNAME", sheet_layout="search")
    sch = Path(result["files"]["sch"])
    text = sch.read_text()
    assert text.count('(global_label "PLAINNAME"') == 1
    sch.write_text(text.replace('(global_label "PLAINNAME"',
                                f"(global_label {sexpr.quote('A' + ch + 'B')}"))
    sx, xml = tmp_path / "n.net", tmp_path / "n.xml"
    p = _kicad("sch", "export", "netlist", "--format", "kicadsexpr", "-o", str(sx), str(sch))
    assert p.returncode == 0, p.stdout + p.stderr
    assert f'(name "A{ch}B")' in sx.read_text()
    p = _kicad("sch", "export", "netlist", "--format", "kicadxml", "-o", str(xml), str(sch))
    assert p.returncode == 0, p.stdout + p.stderr
    with pytest.raises(ET.ParseError):
        ET.parse(xml)
