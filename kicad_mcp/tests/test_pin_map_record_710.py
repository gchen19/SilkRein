"""#710 — an exported pin map is a design record computed from the schematic, so an
export made before a pin change is reported stale; and the server's instructions
have a firmware line and a sign-off line."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest
from silkrein.analysis import design_records as dr
from silkrein.firmware.firmware import pin_map, pinmux
from silkrein.parts.firmware.pin_functions import table_json
from silkrein.server import instructions
from silkrein.server.tools import design_records as tools
from silkrein.server.tools import firmware

STM = Path(__file__).parent / "datasets" / "pin_map_2585" / "stm32f103_usart_i2c.kicad_sch"
needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


@pytest.fixture
def board(tmp_path, monkeypatch) -> dr.Project:
    """A project with an index, as ``build_project`` leaves one."""
    monkeypatch.delenv("ZEPHYR_BASE", raising=False)
    shutil.copy(STM, tmp_path / "demo.kicad_sch")
    (tmp_path / "demo.kicad_pro").write_text("{}")
    project = dr.Project(tmp_path, "demo")
    dr.record_request(project, "start", records=["schematic", "project_rules"])
    assert _check(project)["ok"]
    return project


def _check(p: dr.Project) -> dict:
    return tools.check_design_records(str(p.home / "demo.kicad_pro"))


def _export(p: dr.Project, fmt: str, **kw) -> dict:
    return firmware.export_pin_map(str(p.home / "demo.kicad_pro"), format=fmt,
                                   out_dir=str(p.home / "fw"), **kw)


def _swap_pins(p: dr.Project) -> None:
    """Exchange two net labels, as a pin swap on the sheet does."""
    sch = p.home / "demo.kicad_sch"
    text = sch.read_text()
    assert '"I2C1_SCL"' in text and '"I2C1_SDA"' in text
    text = text.replace('"I2C1_SCL"', '"@"').replace('"I2C1_SDA"', '"I2C1_SCL"')
    sch.write_text(text.replace('"@"', '"I2C1_SDA"'))


@needs_kicad
def test_an_export_before_a_pin_swap_is_reported_stale(board):
    for fmt in ("c_header", "zephyr", "linux_dts"):
        got = _export(board, fmt)
        assert got["design_records"]["updated"] == [f"pin_map.{fmt}"]
    entry = dr.read_index(board)[0]["pin_map.c_header"]
    assert (entry["kind"], entry["path"]) == ("result", "fw/demo.pin_map.h")
    assert [f["path"] for f in entry["computed_from"]["design"]["files"]] == ["demo.kicad_sch"]
    zephyr = dr.read_index(board)[0]["pin_map.zephyr"]["outcome"]
    assert zephyr["mcus"] == ["U1"] and zephyr["derived"] > 0 and zephyr["gpio"] == 1
    assert _check(board)["ok"]

    _swap_pins(board)
    stale = {s["record"]: s["problems"] for s in _check(board)["stale"]}
    assert set(stale) == {"pin_map.c_header", "pin_map.zephyr", "pin_map.linux_dts"}
    assert stale["pin_map.c_header"][0]["design_file"] == "demo.kicad_sch"

    # exporting one format again settles that one only
    _export(board, "c_header")
    assert {s["record"] for s in _check(board)["stale"]} == {"pin_map.zephyr",
                                                             "pin_map.linux_dts"}


@needs_kicad
def test_what_is_and_is_not_drift(board):
    _export(board, "zephyr")
    _export(board, "c_header")
    dts = next((board.home / "fw").rglob("*.dts"))
    dts.write_text(dts.read_text() + "/* firmware's own */\n")
    # a rule file is no input of a pin map
    (board.home / "demo.kicad_pro").write_text(json.dumps(
        {"erc": {"rule_severities": {"pin_to_pin": "error"}}}))
    got = _check(board)
    assert got["stale"] == [] and [d["record"] for d in got["drift"]] == ["project_rules"]
    header = board.home / "fw" / "demo.pin_map.h"
    header.write_text(header.read_text() + "/* edited */\n")
    assert "pin_map.c_header" in [d["record"] for d in _check(board)["drift"]]


@needs_kicad
def test_a_look_a_refusal_and_a_project_with_no_index_record_nothing(board):
    pro = str(board.home / "demo.kicad_pro")
    assert "design_records" not in firmware.export_pin_map(pro)
    with pytest.raises(ValueError, match="not a part"):
        _export(board, "json", ref="U99")
    assert not any(n.startswith("pin_map") for n in dr.read_index(board)[0])
    shutil.rmtree(board.root)
    assert "design_records" not in _export(board, "c_header")
    assert not board.root.exists()


@needs_kicad
def test_a_changed_pin_data_file_makes_the_export_stale(board):
    sch = board.home / "demo.kicad_sch"
    (mcu,) = pin_map.build_pin_map(pin_map.load_netlist(sch))["mcus"]
    table, _ = pinmux._source_for(mcu, sch, {}, {}, None, None)
    data = board.home / "pins.json"
    data.write_text(table_json(table))
    _export(board, "zephyr", pin_data={"U1": str(data)})
    assert _check(board)["stale"] == []
    data.write_text(data.read_text() + "\n")
    (stale,) = _check(board)["stale"]
    assert stale["problems"][0]["design_file"] == "pins.json"


def test_the_instructions_have_a_firmware_and_a_sign_off_line():
    from kicad_mcp.server import mcp
    lines = instructions.render(t.name for t in mcp._tool_manager.list_tools()).splitlines()
    (made,) = [ln for ln in lines if ln.startswith("- Firmware:")]
    (sign,) = [ln for ln in lines if ln.startswith("- Sign off:")]
    assert instructions.tools_named(made) == {"check_pinmux", "export_pin_map"}
    assert instructions.tools_named(sign) == {"design_review", "check_design_records",
                                              "record_design_change"}
