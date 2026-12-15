"""SR-2659 — ``rename_net(power=True)``: rename a POWER net by swapping its glyphs.

On COPIES of ``solar_charger`` (``+3V0`` has 24 glyphs on the two sheets the
root draws, plus one on the orphan ``eink_touch_display`` that kicad-cli never
reads):

* ``+3V0`` -> ``+3V3`` (a stock symbol) swaps every glyph's ``lib_id`` and
  ``Value`` and embeds ``power:+3V3``; the netlist shows exactly one renamed
  net, ERC is unchanged (both library configurations, SR-2616), the orphan and
  the root are byte-identical, and the rename back restores every file;
* a name with no stock symbol keeps each glyph's symbol and changes its Value;
* ground needs a second flag, a target that already exists is a merge, and
  without ``power=True`` the old refusal stands;
* the board follows with ``sync_board_to_schematic``, no parity conflict.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_rename_net as RN
from kicad_mcp import schematic_rename_power as RP
from kicad_mcp.schematic_edit import EditError
from kicad_mcp.schematic_rename_project import load_project, root_of_path

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
CHG = "charger_and_usb_pd.kicad_sch"
MCU = "mcu_touch_display.kicad_sch"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
NETS = {"+3V0": [{"ref": "C19", "pin": "1"}], "+5V": [{"ref": "C13", "pin": "1"}],
        "GND": [{"ref": "C1", "pin": "2"}]}


def _copy(dest: Path, board: bool = False) -> Path:
    pats = ["*.kicad_sch", "*.kicad_pro", "sym-lib-table", "fp-lib-table"]
    if board:
        pats.append("*.kicad_pcb")
    for pat in pats:
        for f in SOLAR.glob(pat):
            shutil.copy2(f, dest / f.name)
    return dest


@pytest.fixture
def solar(tmp_path: Path) -> Path:
    return _copy(tmp_path)


@pytest.fixture(params=["box_config", "no_library_table"])
def kicad_config(request, tmp_path_factory, monkeypatch) -> str:
    from kicad_mcp import schematic_edit_verify as V
    monkeypatch.setattr(V, "_ORACLE_CACHE", {})
    if request.param == "no_library_table":
        monkeypatch.setenv("KICAD_CONFIG_HOME",
                           str(tmp_path_factory.mktemp("kicad_cfg_empty")))
    return request.param


def _snap(d: Path) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in sorted(d.glob("*.kicad_sch"))}


def _plan(d: Path, old: str, new: str, nets=None, **kw) -> dict:
    root = d / "solar_charger.kicad_sch"
    return RN.plan(load_project(root_of_path(root)), root, old, new, nets or NETS, "net", **kw)


def _err(d: Path, old: str, new: str, nets=None, **kw) -> str:
    with pytest.raises(EditError) as ei:
        _plan(d, old, new, nets, **kw)
    return str(ei.value)


_NAME_COLLISION = "same_local_global_label"


def _one_rename(r: dict, before: str, after: str) -> None:
    assert r["ok"], r.get("error")
    d = r["netlist_delta"]
    assert [(x["before"], x["after"]) for x in d["renamed"]] == [(before, after)]
    assert d["nets_added"] == d["nets_removed"] == []
    assert d["components_added"] == d["components_removed"] == []
    e = r["erc_delta"]
    # KiCad 10.0.9 (not 10.0.0 or 10.0.4) also reports a local label that shares a power
    # net's name anywhere in the project (#100): solar_charger has a dangling
    # label 'GND'. Renaming GND away resolves that collision and renaming back
    # recreates it, so it is a real ERC change: set it aside, keep the rest exact.
    def collision(v: dict) -> bool:
        return v["type"] == _NAME_COLLISION and any(
            f"Label '{n}'" in str(i) for i in v["items"] for n in (before, after))
    added = [v for v in e["added"] if not collision(v)]
    removed = [v for v in e["removed"] if not collision(v)]
    assert added == removed == []
    shift = (len(e["added"]) - len(added)) - (len(e["removed"]) - len(removed))
    assert e["after_count"] == e["before_count"] + shift
    assert e["errors_after"] == e["errors_before"]
    changed = {t: v for t, v in e["by_type"].items() if v[0] != v[1]}
    assert set(changed) <= {_NAME_COLLISION}, changed


# --- pure: refusals and staging (no kicad-cli) ---------------------------------------

def test_ground_class_names():
    for g in ("GND", "GNDA", "power:GNDD", "Earth", "VSS", "0V", "Chassis"):
        assert RP.is_ground(g), g
    for s in ("+3V0", "+3V3", "VBUS", "+5V", "VDD", "power:+BATT"):
        assert not RP.is_ground(s), s


def test_a_power_net_still_needs_the_opt_in(solar: Path):
    err = _err(solar, "+3V0", "+3V3")
    assert "'+3V0' is a power net" in err and "power=True" in err and "power:+3V0" in err


def test_ground_needs_a_second_flag_either_way(solar: Path):
    err = _err(solar, "GND", "GNDD", power=True)
    assert "ground-class" in err and "allow_ground=True" in err
    err = _err(solar, "+3V0", "GND_SENSE", power=True)       # supply -> ground name
    assert "ground-class" in err


def test_an_existing_rail_is_a_merge(solar: Path):
    err = _err(solar, "+3V0", "+5V", power=True)
    assert "merge it with the existing net '+5V'" in err
    nets = {k: v for k, v in NETS.items() if k != "+5V"}     # not in the netlist: by glyph
    err = _err(solar, "+3V0", "+5V", nets, power=True)
    assert "would join it to the power '+5V'" in err


def test_stock_target_swaps_lib_id_value_and_embeds_the_symbol(solar: Path):
    pl = _plan(solar, "+3V0", "+3V3", power=True)
    sw = pl["power"]
    assert sw["mode"] == "swap" and sw["lib_id"] == "power:+3V3" and sw["glyphs"] == 24
    assert sorted(f.name for f in pl["staged"]) == [CHG, MCU]       # never the orphan
    for f, text in pl["staged"].items():
        n = 14 if f.name == CHG else 10
        assert text.count('(lib_id "power:+3V3")') == n
        assert text.count('(lib_id "power:+3V0")') == 0
        assert text.count('\n\t\t(property "Value" "+3V3"') == n      # the glyphs
        assert text.count('(symbol "power:+3V3"') == 1           # embedded, qualified
        assert sw["lib_symbols"][f.name] == {
            "inserted": ["power:+3V3"], "dropped": [], "kept_unused": ["power:+3V0"]}
    assert {c.kind for c in pl["group"]} == {"power"}


def test_custom_target_changes_only_the_value(solar: Path):
    pl = _plan(solar, "+3V0", "+3V0_MAIN", power=True)
    assert pl["power"]["mode"] == "value" and pl["power"]["lib_id"] is None
    for f, text in pl["staged"].items():
        orig = (solar / f.name).read_text()
        assert text.count('(lib_id "power:+3V0")') == orig.count('(lib_id "power:+3V0")')
        assert '\n\t\t(property "Value" "+3V0"' not in text            # no glyph left
        assert text.replace('"+3V0_MAIN"', '"+3V0"') == orig


def test_erc_gate_refuses_a_new_undriven_power_pin():
    assert RP.erc_gate({"by_type": {"power_pin_not_driven": [7, 7]}}) is None
    why = RP.erc_gate({"by_type": {"power_pin_not_driven": [7, 8]}})
    assert why and "7 -> 8" in why
    assert "could not be compared" in RP.erc_gate({"error": "kicad-cli erc failed"})


def test_unrename_leaves_a_violation_that_already_pairs():
    """GNDD -> GND: a dangling label 'GND' on another net was there before and is
    there after; read back as 'GNDD' it would show as one removed + one added."""
    from kicad_mcp.schematic_rename_verify import unrename_erc

    def rep(*descs):
        return {"sheets": [{"violations": [
            {"type": "label_dangling", "items": [{"description": d}]} for d in descs]}]}
    after = rep("Label 'GND'", "Global Label 'GND'")
    before = rep("Label 'GND'", "Global Label 'GNDD'")
    got = unrename_erc(after, "GNDD", "GND", before)
    assert [v["items"][0]["description"] for v in got["sheets"][0]["violations"]] == [
        "Label 'GND'", "Global Label 'GNDD'"]
    old_way = unrename_erc(after, "GNDD", "GND")
    assert old_way["sheets"][0]["violations"][0]["items"][0]["description"] == "Label 'GNDD'"


# --- the acceptance: kicad-cli is the judge ------------------------------------------

@needs_cli
def test_solar_power_rail_swap_round_trips(solar: Path, kicad_config: str):
    original = _snap(solar)
    pro = str(solar / "solar_charger.kicad_pro")
    r = RN.rename_net(pro, "+3V0", "+3V3", power=True)
    _one_rename(r, "+3V0", "+3V3")
    assert r["files_changed"] == [CHG, MCU]
    assert r["power_swap"]["mode"] == "swap"
    assert r["erc_delta"]["by_type"]["power_pin_not_driven"][0] == \
        r["erc_delta"]["by_type"]["power_pin_not_driven"][1]
    after = _snap(solar)
    for f in ("solar_charger.kicad_sch", "eink_touch_display.kicad_sch"):
        assert after[f] == original[f]
    back = RN.rename_net(pro, "+3V3", "+3V0", power=True)
    _one_rename(back, "+3V3", "+3V0")
    assert {s: v["dropped"] for s, v in back["power_swap"]["lib_symbols"].items()} == {
        CHG: ["power:+3V3"], MCU: ["power:+3V3"]}
    assert _snap(solar) == original


@needs_cli
def test_custom_rail_and_ground_round_trip(solar: Path):
    original = _snap(solar)
    pro = str(solar / "solar_charger.kicad_pro")
    r = RN.rename_net(pro, "+3V0", "+3V0_MAIN", power=True)
    _one_rename(r, "+3V0", "+3V0_MAIN")
    assert r["power_swap"]["mode"] == "value"
    _one_rename(RN.rename_net(pro, "+3V0_MAIN", "+3V0", power=True), "+3V0_MAIN", "+3V0")
    assert _snap(solar) == original
    r = RN.rename_net(pro, "GND", "GNDD", power=True)
    assert not r["ok"] and "allow_ground" in r["error"] and r["written"] is None
    r = RN.rename_net(pro, "GND", "GNDD", power=True, allow_ground=True)
    _one_rename(r, "GND", "GNDD")
    _one_rename(RN.rename_net(pro, "GNDD", "GND", power=True, allow_ground=True),
                "GNDD", "GND")
    assert _snap(solar) == original


@needs_cli
def test_refusals_write_nothing(solar: Path):
    original = _snap(solar)
    pro = str(solar / "solar_charger.kicad_pro")
    for old, new, kw, needle in [
            ("+3V0", "+3V3", {}, "'+3V0' is a power net"),
            ("+3V0", "+5V", {"power": True}, "existing net '+5V'"),
            ("GND", "AGND", {"power": True}, "allow_ground=True")]:
        r = RN.rename_net(pro, old, new, **kw)
        assert not r["ok"] and needle in r["error"] and r["written"] is None, (old, r)
    assert _snap(solar) == original


@needs_cli
def test_the_power_rename_reaches_the_board(tmp_path: Path):
    from kicad_mcp.authoring.pcb.board_schematic_sync import sync_board_file
    d = _copy(tmp_path, board=True)
    pcb, sch = d / "solar_charger.kicad_pcb", d / "solar_charger.kicad_sch"
    r = RN.rename_net(str(sch), "+3V0", "+3V3", power=True)
    assert r["ok"], r.get("error")
    s = sync_board_file(pcb, sch, in_place=True, verify=False)
    assert s["ok"], s
    assert [(n["from"], n["to"]) for n in s["sync"]["nets_renamed"]] == [("+3V0", "+3V3")]
    assert s["net_names"]["renamed"] == []
    assert '"+3V0"' not in pcb.read_text()


# --- the MCP seam ---------------------------------------------------------------------

@needs_cli
def test_power_rename_through_the_mcp_server(solar: Path):
    import kicad_mcp.server as S
    before = _snap(solar)
    res = asyncio.run(S.mcp._tool_manager.call_tool("rename_net", {
        "sch_path": str(solar / "solar_charger.kicad_pro"), "old": "+3V0", "new": "+3V3",
        "power": True, "apply": False}))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    assert res["ok"], res.get("error")
    assert res["nets"] == [{"before": "+3V0", "after": "+3V3"}]
    assert res["power_swap"]["mode"] == "swap" and res["power_swap"]["glyphs"] == 24
    assert res["written"] is None and _snap(solar) == before      # a preview
