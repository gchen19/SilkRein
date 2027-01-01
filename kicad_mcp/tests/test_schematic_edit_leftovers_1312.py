"""#1312 — what four symbol and circuit edits left on the sheet.

On the two-pin sheet of ``test_schematic_edit_1537``: a connector J1 and a capacitor C1 between
+3V3 and ground. Each edit keeps KiCad's netlist as it means to (``needs_cli``).
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_circuit_edit as C
from kicad_mcp import schematic_edit as E
from kicad_mcp import sexpr
from kicad_mcp.schematic_edit_model import NetModel, Sheet, is_power, new_uuid, prop, sym, xy_of
from kicad_mcp.schematic_edit_verify import dumps_kicad
from tests.test_schematic_edit_1537 import _close, _two_pin_sheet, _unwired, _worst

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
_PROJECTS = Path(__file__).resolve().parents[2] / "experiments/mcp_vs_cli_1137/data/projects"


def _with(sch: Path, *nodes: list, drop: tuple[str, ...] = ()) -> str:
    """The sheet with ``nodes`` added and without the symbols whose references are in ``drop``."""
    tree = [n for n in sexpr.loads(sch.read_text())
            if not (isinstance(n, list) and str(n[0]) == "symbol"
                    and prop(n, "Reference") in drop)]
    E._insert_items(tree, list(nodes))
    sch.write_text(dumps_kicad(tree))
    return sch.read_text()


def _items(text: str, tag: str) -> list[list]:
    return [n for n in sexpr.loads(text) if isinstance(n, list) and str(n[0]) == tag]


def _flag(x: float, y: float) -> list:
    return [sym("no_connect"), [sym("at"), x, y], [sym("uuid"), new_uuid()]]


def _project(tmp_path: Path, name: str) -> Path:
    for f in (_PROJECTS / name).iterdir():
        if f.suffix in (".kicad_sch", ".kicad_pro"):
            shutil.copy2(f, tmp_path / f.name)
    return tmp_path


# --- connect_pins looks where its label goes ------------------------------------------

def _blocked(tmp_path: Path) -> tuple[Path, str]:
    """The unwired sheet with the name of another net 2.54 mm from J1.1."""
    sch = _unwired(tmp_path / "a.kicad_sch")
    return sch, _with(sch, E._local_label("SENSE_A", (46.99, 95.25), (1.0, 0.0)))


@pytest.mark.parametrize("kw", [{"to_pin": "C1.2", "mode": "label"}, {"net": "GND"},
                                {"net": "BRAND_NEW"}, {"net": "BRAND_NEW", "label_kind": "global"}])
def test_the_label_of_connect_pins_takes_a_free_place(tmp_path, kw):
    sch, text = _blocked(tmp_path)
    clear = _worst(sch)
    got = C.apply_connect_pins(text, "J1.1", taken_refs=set(), **kw)
    assert got["connected"]["how"] == "label"
    sch.write_text(got["text"])
    assert _worst(sch) == clear


def test_the_label_of_connect_pins_goes_on_the_pin_when_that_is_free(tmp_path):
    text = _unwired(tmp_path / "a.kicad_sch").read_text()
    got = C.apply_connect_pins(text, "J1.2", net="N1")
    assert "stub" not in got["connected"]["label"] and got["connected"]["added"]["wires"] == 0
    (label,) = _items(got["text"], "label")
    assert _close(xy_of(label), (44.45, 97.79))


@needs_cli
def test_a_label_pair_between_wired_pins_lies_on_no_pin_text(tmp_path):
    """U1.5 and U2.4 both have a wire already: the names lay along it, one over the pin's own."""
    sch = _project(tmp_path, "b4_lipo/mcp") / "main.kicad_sch"
    before = _worst(sch)
    got = C.connect_pins(str(sch), "U1.5", "U2.4", mode="label")
    assert got["ok"] and not got["erc_delta"]["added"], got.get("error")
    assert _worst(sch) == before


# --- remove_part takes the no-connect flag of a stub ----------------------------------

def test_the_flag_at_the_end_of_a_removed_stub_goes_too(tmp_path):
    sch = _unwired(tmp_path / "a.kicad_sch")
    text = _with(sch, E._wire((44.45, 95.25), (46.99, 95.25)), _flag(46.99, 95.25),
                 _flag(60.96, 120.65))
    got = C.apply_remove_part(text, "J1")
    assert got["removed"]["no_connects"] == 1 and got["removed"]["wires"] == 1
    (left,) = _items(got["text"], "no_connect")
    assert _close(xy_of(left), (60.96, 120.65)), "a flag elsewhere stays"


@needs_cli
def test_removing_a_connector_leaves_no_dangling_flag(tmp_path):
    sch = _project(tmp_path, "b4_lipo/mcp") / "main.kicad_sch"
    got = C.remove_part(str(sch), "J1")
    assert got["ok"] and got["removed"]["no_connects"] == 6, got.get("error")
    assert "no_connect_dangling" not in {v["type"] for v in got["erc_delta"]["added"]}


# --- a pin that lands on its own net's wire -------------------------------------------

def _trunk(tmp_path: Path) -> tuple[Path, str]:
    """C1.1 hangs from a wire that runs on to x = 67.31, where a label names it, and has no supply
    symbol."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch")
    return sch, _with(sch, E._wire((52.07, 95.25), (67.31, 95.25)), E._junction((52.07, 95.25)),
                      E._local_label("VIN", (67.31, 95.25), (1.0, 0.0)), drop=("#PWR02",))


def _joined(text: str, *pins: str) -> bool:
    sheet = Sheet.from_tree(sexpr.loads(text))
    model = NetModel(sheet)
    at = [p.world for spec in pins for ref, num in [spec.split(".")]
          for p in sheet.pins_of(sheet.instances_of(ref)[0]) if p.number == num]
    return len({model.net(x) for x in at}) == 1


def test_a_pin_that_lands_on_its_own_wire_gets_a_dot_and_no_label(tmp_path):
    _sch, text = _trunk(tmp_path)
    got = E.apply_symbol_edit(text, "C1", "move", (7.62, 0.0))
    (row,) = [r for r in got["rerouted"] if r["pin"] == "1"]
    assert row["points"] == [] and row["junction_added"]
    assert [f for f in got["label_fallbacks"] if f["pin"] == "1"] == []
    assert len(_items(got["text"], "label")) == 1                          # VIN, as before
    dots = [xy_of(j) for j in _items(got["text"], "junction")]
    assert any(_close(d, (59.69, 95.25)) for d in dots)
    assert not any(_close(d, (52.07, 95.25)) for d in dots), "the old dot joins two wires only"
    assert _joined(got["text"], "C1.1", "J1.1")


def test_a_pin_moved_back_along_its_own_wire_takes_the_end_with_it(tmp_path):
    """A label on the middle of its wire keeps that wire; the end may not stay behind."""
    sch = _two_pin_sheet(tmp_path / "a.kicad_sch", gap=15.24)
    text = _with(sch, E._local_label("VIN", (54.61, 95.25), (0.0, -1.0)))
    got = E.apply_symbol_edit(text, "J1", "move", (5.08, 0.0))
    (row,) = [r for r in got["rerouted"] if r["pin"] == "1"]
    assert row["points"] == [] and "junction_added" not in row
    ends = {e for w in _items(got["text"], "wire") for e in E.wire_pts(w)}
    assert any(_close(e, (49.53, 95.25)) for e in ends)
    assert not any(_close(e, (44.45, 95.25)) for e in ends)


def test_the_end_another_moved_pin_goes_back_to_stays(tmp_path):
    """Both pins of C1 are wired to the end of the wire from J1.2, and one of them lands on that
    wire: cut back, it would leave the other pin's new wire to nothing."""
    sch, end = _unwired(tmp_path / "a.kicad_sch"), (49.53, 97.79)
    text = _with(sch, E._wire((44.45, 97.79), end), E._wire((52.07, 95.25), (49.53, 95.25)),
                 E._wire((49.53, 95.25), end),
                 E._wire((52.07, 102.87), (49.53, 102.87)), E._wire((49.53, 102.87), end),
                 drop=("#PWR01", "#PWR02"))
    assert _joined(text, "C1.1", "C1.2", "J1.2")
    got = E.apply_symbol_edit(text, "C1", "move", (-5.08, 2.54))
    assert _joined(got["text"], "C1.1", "C1.2", "J1.2")
    assert got["label_fallbacks"] == []


@needs_cli
def test_a_divider_moved_along_its_net_keeps_netlist_and_erc(tmp_path):
    sch = _project(tmp_path, "b4_lipo/mcp") / "main.kicad_sch"
    labels = len(_items(sch.read_text(), "label"))
    got = E.move_symbol(str(sch), "R6", -12.7, 0)
    assert got["ok"] and got["netlist"]["renamed"] == [] and not got["erc_delta"]["added"]
    assert len(_items(sch.read_text(), "label")) == labels


# --- a supply symbol that rode along --------------------------------------------------

@needs_cli
def test_supply_symbols_carried_into_others_go_to_a_free_place(tmp_path):
    """U2 mirrored: the symbols of SDO and CSB rode along at the end of their wires and lay on
    those of C3."""
    sch = _project(tmp_path, "b2_sensor/cli") / "b2_sensor.kicad_sch"
    before = _worst(sch)
    got = E.mirror_symbol(str(sch), "U2", "y")
    assert got["ok"] and not got["erc_delta"]["added"], got.get("error")
    assert _worst(sch) == before and got["warnings"] == []
    anew = [c for c in got["carried"] if c.get("placed_anew")]
    assert {(c["pin"], c["name"]) for c in anew} == {("2", "+3V3"), ("5", "GND")}


def test_a_supply_symbol_that_rode_along_freely_stays_rigid(tmp_path):
    _two_pin_sheet(tmp_path / "a.kicad_sch")
    text = (tmp_path / "a.kicad_sch").read_text()
    got = E.apply_symbol_edit(text, "C1", "move", (12.7, 25.4))
    assert not any(c.get("placed_anew") for c in got["carried"])
    assert re.search(r"#PWR01", got["text"])
    grounds = [s for s in Sheet.from_tree(sexpr.loads(got["text"])).instances()
               if is_power(s) and prop(s, "Value") == "GND"]
    assert len(grounds) == 1
