"""SR-2603 — ``rename_net`` on an existing (hand-drawn) hierarchical schematic.

The acceptance, on COPIES of ``solar_charger`` (hierarchical, hand-drawn) and of
``examples/phase_4b_3/two_stage_divider`` (the only fixture with a hierarchical
label <-> sheet pin pair: ``solar_charger`` has none):

* a local-label net, a global-label net spanning two sheets and a hierarchical
  net crossing two sheet pins each rename with a netlist delta of exactly one
  renamed net (same partition), ERC unchanged, and rename back → every file
  byte-identical;
* ``GND`` (a power net), a name already in use (a merge), an auto-named net and
  a label in a sheet drawn twice are refused by name and write nothing;
* the board follows: ``sync_board_to_schematic`` renames the board net whole and
  leaves no pad whose name disagrees with the schematic.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_rename_net as RN
from kicad_mcp.schematic_edit import EditError
from kicad_mcp.schematic_rename_project import load_project
from kicad_mcp.schematic_rename_verify import write_all
from kicad_mcp.schematic_splice import child_spans, name_token

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger"
NE555 = REPO / "evals" / "fixtures" / "planted_defects" / "ne555_pwm_tht" / "project"
DIVIDER = REPO / "kicad_mcp" / "examples" / "phase_4b_3" / "two_stage_divider"
CHG = "charger_and_usb_pd.kicad_sch"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
SHEET_UUID = "9ce2b94f-a83a-40b3-ac1e-ff3743ebbc50"     # root's charger sheet symbol
TWIN_UUID = "11111111-2222-3333-4444-555555555555"


def _copy(src: Path, dest: Path, board: bool = False) -> Path:
    pats = ["*.kicad_sch", "*.kicad_pro", "sym-lib-table", "fp-lib-table"]
    if board:
        pats.append("*.kicad_pcb")
    for pat in pats:
        for f in src.glob(pat):
            shutil.copy2(f, dest / f.name)
    return dest


@pytest.fixture
def solar(tmp_path: Path) -> Path:
    return _copy(SOLAR, tmp_path)


@pytest.fixture
def divider(tmp_path: Path) -> Path:
    return _copy(DIVIDER, tmp_path, board=True)


@pytest.fixture(params=["box_config", "no_library_table"])
def kicad_config(request, tmp_path_factory, monkeypatch) -> str:
    """Both library configurations (SR-2616); the verdict must not move with it."""
    from kicad_mcp import schematic_edit_verify as V
    monkeypatch.setattr(V, "_ORACLE_CACHE", {})
    if request.param == "no_library_table":
        monkeypatch.setenv("KICAD_CONFIG_HOME",
                           str(tmp_path_factory.mktemp("kicad_cfg_empty")))
    return request.param


def _snap(d: Path) -> dict[str, bytes]:
    return {f.name: f.read_bytes() for f in sorted(d.glob("*.kicad_sch"))}


def _twin(d: Path) -> None:
    """Draw the charger sheet a SECOND time, with its own references (as KiCad
    writes a reused sheet: one ``(path …)`` per instance in every symbol)."""
    rp = d / "solar_charger.kicad_sch"
    t = rp.read_text()
    blk = next(t[s.start:s.end] for s in child_spans(t) if s.tag == "sheet")
    twin = blk.replace(SHEET_UUID, TWIN_UUID).replace('"charge_and_usb_pd"', '"second_copy"')
    rp.write_text(t.replace(blk, blk + "\n\t" + twin, 1))
    cp = d / CHG
    pat = re.compile(r'(\t+)\(path "(/[0-9a-f-]+/)' + SHEET_UUID
                     + r'"\n(\t+)\(reference "([^"]+)"\)\n\t+\(unit (\d+)\)\n\t+\)\n')

    def bump(ref: str) -> str:
        m = re.match(r"(.*?)(\d+)$", ref)
        return f"{m.group(1)}{int(m.group(2)) + 1000}" if m else ref + "_B"

    def rep(m):
        ind, root, ind2, ref, unit = m.groups()
        return (m.group(0) + f'{ind}(path "{root}{TWIN_UUID}"\n{ind2}(reference '
                f'"{bump(ref)}")\n{ind2}(unit {unit})\n{ind})\n')

    cp.write_text(pat.sub(rep, cp.read_text()))


def _one_rename(r: dict, before: str, after: str) -> None:
    assert r["ok"], r.get("error")
    d = r["netlist_delta"]
    assert [(x["before"], x["after"]) for x in d["renamed"]] == [(before, after)]
    assert d["nets_added"] == d["nets_removed"] == []
    assert d["components_added"] == d["components_removed"] == []
    assert d["nets_before"] == d["nets_after"]
    e = r["erc_delta"]
    assert e["after_count"] == e["before_count"] and e["added"] == e["removed"] == []
    assert e["errors_after"] == e["errors_before"]


# --- pure: carriers, coupling, planning (no kicad-cli) -------------------------------

def test_name_token_is_the_first_atom_after_the_tag():
    text = '(kicad_sch (label "A \\" B" (at 1 2 0)) (pin "MID" input))'
    spans = child_spans(text)
    s, e = name_token(text, spans[0].start, spans[0].end)
    assert text[s:e] == '"A \\" B"'
    s, e = name_token(text, spans[1].start, spans[1].end)
    assert text[s:e] == '"MID"'


def test_the_project_is_what_the_root_reaches():
    proj = load_project(SOLAR / "solar_charger.kicad_sch")
    assert sorted(p.name for p in proj.sheets) == [
        CHG, "mcu_touch_display.kicad_sch", "solar_charger.kicad_sch"]   # eink is an orphan
    assert proj.sheets[(SOLAR / CHG).resolve()].names == ["/charge_and_usb_pd/"]


def test_a_hierarchical_net_couples_label_pins_and_both_children():
    proj = load_project(DIVIDER / "two_stage_divider.kicad_sch")
    nets = {"/MID": [{"ref": "R1", "pin": "2"}], "/stage_a/VIN": [{"ref": "R1", "pin": "1"}]}
    pl = RN.plan(proj, DIVIDER / "stage_a.kicad_sch", "MID", "DIV_MID", nets, "net")
    kinds = sorted((c.sheet.path.name, c.kind) for c in pl["group"])
    assert kinds == [("stage_a.kicad_sch", "hierarchical_label")] * 2 + [
        ("stage_b.kicad_sch", "hierarchical_label"),
        ("two_stage_divider.kicad_sch", "label"),
        ("two_stage_divider.kicad_sch", "sheet_pin"),
        ("two_stage_divider.kicad_sch", "sheet_pin")]
    for path, text in pl["staged"].items():                # only name tokens moved
        old = path.read_text()
        assert text.replace('"DIV_MID"', '"MID"') == old
        assert text.count('"DIV_MID"') == old.count('"MID"')


def _plan_err(sch: Path, old: str, new: str, nets: dict, scope: str = "net") -> str:
    from kicad_mcp.schematic_rename_project import root_of_path
    with pytest.raises(EditError) as ei:
        RN.plan(load_project(root_of_path(sch)), sch, old, new, nets, scope)
    return str(ei.value)


def test_plan_refusals_name_the_thing(solar: Path):
    root = solar / "solar_charger.kicad_sch"
    nets = {"GND": [{"ref": "C1", "pin": "2"}], "BQ25622_INT": [{"ref": "U1", "pin": "4"}],
            "BQ25622_PG": [{"ref": "U1", "pin": "1"}],
            "Net-(D1-K)": [{"ref": "C28", "pin": "1"}],
            "/charge_and_usb_pd/TPS61235P_SW": [{"ref": "U2", "pin": "2"}]}
    err = _plan_err(root, "GND", "GND2", nets)
    assert "'GND' is a power net" in err and "power:GND" in err
    err = _plan_err(root, "BQ25622_INT", "BQ25622_PG", nets)
    assert "merge it with the existing net 'BQ25622_PG'" in err and "'BQ25622_INT'" in err
    err = _plan_err(root, "Net-(D1-K)", "LED_K", nets)
    want = "connect_pins(sch_path='mcu_touch_display.kicad_sch', pin='C28.1', net='LED_K')"
    assert "auto-name" in err and want in err
    err = _plan_err(root, "NOPE", "X", nets)
    assert "no net named 'NOPE'" in err
    _twin(solar)
    err = _plan_err(solar / CHG, "TPS61235P_SW", "BOOST_SW", nets)
    assert "drawn 2 times" in err and "/second_copy/" in err and "all_instances" in err


def test_a_label_already_on_the_sheet_is_a_merge_even_without_pins(divider: Path):
    nets = {"/MID": [{"ref": "R1", "pin": "2"}]}
    err = _plan_err(divider / "stage_a.kicad_sch", "MID", "VIN", nets)
    assert "label 'VIN' already on stage_a.kicad_sch" in err


@pytest.mark.parametrize(("new", "needle"), [
    ("a/b", "without '/'"), ("", "non-empty"), ("MID", "already called")])
def test_bad_new_names_are_refused(divider: Path, new: str, needle: str):
    r = RN.rename_net(str(divider / "stage_a.kicad_sch"), "MID", new)
    assert not r["ok"] and needle in r["error"] and r["written"] is None


def test_write_all_is_all_or_nothing(tmp_path: Path, monkeypatch):
    a, b = tmp_path / "a.kicad_sch", tmp_path / "b.kicad_sch"
    a.write_text("A0")
    b.write_text("B0")
    real, calls = os.replace, []

    def flaky(src, dst):
        calls.append(dst)
        if len(calls) == 2:
            msg = "disk full"
            raise OSError(msg)
        real(src, dst)

    monkeypatch.setattr(os, "replace", flaky)
    with pytest.raises(OSError):
        write_all({a: "A1", b: "B1"}, {a: "A0", b: "B0"})
    assert (a.read_text(), b.read_text()) == ("A0", "B0")
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.kicad_sch", "b.kicad_sch"]


# --- the acceptance: kicad-cli is the judge ------------------------------------------

@needs_cli
def test_solar_local_and_global_renames_round_trip(solar: Path, kicad_config: str):
    original = _snap(solar)
    r = RN.rename_net(str(solar / CHG), "TPS61235P_SW", "BOOST_SW")
    _one_rename(r, "/charge_and_usb_pd/TPS61235P_SW", "/charge_and_usb_pd/BOOST_SW")
    assert r["files_changed"] == [CHG] and [i["kind"] for i in r["renamed_items"]] == ["label"]
    assert '(label "BOOST_SW"' in (solar / CHG).read_text()
    back = RN.rename_net(str(solar / CHG), "/charge_and_usb_pd/BOOST_SW", "TPS61235P_SW")
    _one_rename(back, "/charge_and_usb_pd/BOOST_SW", "/charge_and_usb_pd/TPS61235P_SW")
    assert _snap(solar) == original

    # A global label on BOTH sheets the root draws (and not on the orphan).
    g = RN.rename_net(str(solar / "solar_charger.kicad_pro"), "BQ25622_INT", "CHG_INT")
    _one_rename(g, "BQ25622_INT", "CHG_INT")
    assert g["files_changed"] == [CHG, "mcu_touch_display.kicad_sch"]
    assert sorted(i["kind"] for i in g["renamed_items"]) == ["global_label"] * 2
    assert set(g["lex_delta"]) == set(g["files_changed"])
    after = _snap(solar)
    assert after["eink_touch_display.kicad_sch"] == original["eink_touch_display.kicad_sch"]
    assert after["solar_charger.kicad_sch"] == original["solar_charger.kicad_sch"]
    _one_rename(RN.rename_net(str(solar / CHG), "CHG_INT", "BQ25622_INT"),
                "CHG_INT", "BQ25622_INT")
    assert _snap(solar) == original


@needs_cli
def test_solar_refusals_write_nothing(solar: Path):
    original = _snap(solar)
    for old, new, needle in [("GND", "GND_MAIN", "'GND' is a power net"),
                             ("+3V0", "+3V3", "'+3V0' is a power net"),
                             ("BQ25622_INT", "BQ25622_PG", "existing net 'BQ25622_PG'"),
                             ("TPS61235P_SW", "BQ25622_SW",
                              "existing net '/charge_and_usb_pd/BQ25622_SW'")]:
        r = RN.rename_net(str(solar / CHG), old, new)
        assert not r["ok"] and needle in r["error"] and r["written"] is None, (old, r)
    assert _snap(solar) == original


@needs_cli
def test_hierarchical_net_crosses_both_sheet_pins_and_round_trips(divider: Path):
    original = _snap(divider)
    r = RN.rename_net(str(divider / "stage_a.kicad_sch"), "MID", "DIV_MID")
    _one_rename(r, "/MID", "/DIV_MID")
    assert r["files_changed"] == ["stage_a.kicad_sch", "stage_b.kicad_sch",
                                  "two_stage_divider.kicad_sch"]
    root = (divider / "two_stage_divider.kicad_sch").read_text()
    assert root.count('(pin "DIV_MID"') == 2 and '(label "DIV_MID"' in root
    back = RN.rename_net(str(divider / "two_stage_divider.kicad_sch"), "/DIV_MID", "MID")
    _one_rename(back, "/DIV_MID", "/MID")
    assert _snap(divider) == original


@needs_cli
def test_a_hierarchical_net_with_no_parent_label(divider: Path):
    """Named from the sub-sheet ('/stage_a/MID'): the pins and the other child's
    label still have to follow, or the two halves come apart."""
    rp = divider / "two_stage_divider.kicad_sch"
    t = rp.read_text()
    lab = next(t[s.start:s.end] for s in child_spans(t) if s.tag == "label")
    rp.write_text(t.replace(lab, "", 1))
    original = _snap(divider)
    r = RN.rename_net(str(divider / "stage_b.kicad_sch"), "/stage_a/MID", "TAP")
    _one_rename(r, "/stage_a/MID", "/stage_a/TAP")
    _one_rename(RN.rename_net(str(rp), "/stage_a/TAP", "MID"), "/stage_a/TAP", "/stage_a/MID")
    assert _snap(divider) == original


@needs_cli
def test_a_sheet_drawn_twice_renames_every_instance_only_when_asked(solar: Path):
    _twin(solar)
    original = _snap(solar)
    r = RN.rename_net(str(solar / CHG), "TPS61235P_SW", "BOOST_SW")
    assert not r["ok"] and "drawn 2 times" in r["error"]
    r = RN.rename_net(str(solar / CHG), "TPS61235P_SW", "BOOST_SW", scope="all_instances")
    assert r["ok"], r.get("error")
    assert sorted((x["before"], x["after"]) for x in r["netlist_delta"]["renamed"]) == [
        ("/charge_and_usb_pd/TPS61235P_SW", "/charge_and_usb_pd/BOOST_SW"),
        ("/second_copy/TPS61235P_SW", "/second_copy/BOOST_SW")]
    assert r["netlist_delta"]["nets_added"] == r["netlist_delta"]["nets_removed"] == []
    back = RN.rename_net(str(solar / CHG), "BOOST_SW", "TPS61235P_SW", scope="all_instances")
    assert back["ok"], back.get("error")
    assert _snap(solar) == original


@needs_cli
def test_the_gate_refuses_a_netlist_the_rename_did_not_mean(divider: Path, monkeypatch):
    """A staged edit kicad-cli reads differently is refused and nothing is written."""
    original = _snap(divider)
    real = RN.plan

    def sloppy(*a, **kw):          # forget the sheet pins: the halves come apart
        pl = real(*a, **kw)
        for p in list(pl["staged"]):
            if p.name == "two_stage_divider.kicad_sch":
                pl["staged"][p] = p.read_text()
        return pl

    monkeypatch.setattr(RN, "plan", sloppy)
    r = RN.rename_net(str(divider / "stage_a.kicad_sch"), "MID", "DIV_MID")
    assert not r["ok"] and r["error"].startswith("refused:") and r["written"] is None
    assert _snap(divider) == original


@needs_cli
def test_the_rename_reaches_the_board(divider: Path):
    """End-to-end brownfield loop: rename in the schematic, then
    ``sync_board_to_schematic`` renames the board net whole — no pad left whose
    net name disagrees with the schematic."""
    from kicad_mcp.authoring.pcb.board_schematic_sync import sync_board_file
    pcb, sch = divider / "two_stage_divider.kicad_pcb", divider / "two_stage_divider.kicad_sch"
    # The example board predates SR-1974's names ("MID", not "/MID"): sync it first.
    s = sync_board_file(pcb, sch, in_place=True, verify=False)
    assert s["ok"] and s["net_names"]["renamed"] == [], s
    assert '"/MID"' in pcb.read_text()
    r = RN.rename_net(str(sch), "/MID", "DIV_MID")
    assert r["ok"], r.get("error")
    s = sync_board_file(pcb, sch, in_place=True, verify=False)
    assert s["ok"], s
    assert [(n["from"], n["to"]) for n in s["sync"]["nets_renamed"]] == [("/MID", "/DIV_MID")]
    assert s["net_names"]["renamed"] == []
    assert '"/DIV_MID"' in pcb.read_text() and '"/MID"' not in pcb.read_text()


# --- #869: KiCad joins a global and a local label of one name on ONE sheet ------------

def _mid_by_name(d: Path) -> None:
    """``stage_a``: 'MID' is a global and, on another wire, a local label. ``stage_b``: a local
    label 'MID', a net of its own."""
    for name, first in (("stage_a", "global_label"), ("stage_b", "label")):
        f = d / f"{name}.kicad_sch"
        t = f.read_text()
        assert '(hierarchical_label "MID"' in t
        t = t.replace('(hierarchical_label "MID"', f'({first} "MID"', 1)
        t = t.replace('(hierarchical_label "MID"', '(label "MID"')
        f.write_text(re.sub(r'(\(label "MID"\s*)\(shape [a-z]+\)', r"\1", t))


@needs_cli
def test_a_net_named_by_a_global_and_local_labels_is_renamed_whole(tmp_path: Path):
    """The drawing ``build_project`` makes: one global and three local labels, joined by name."""
    d = _copy(NE555, tmp_path)
    original = _snap(d)
    sch = d / "ne555_pwm.kicad_sch"
    r = RN.rename_net(str(sch), "TIMING", "RC_TIMING")
    _one_rename(r, "TIMING", "RC_TIMING")
    assert sorted(i["kind"] for i in r["renamed_items"]) == ["global_label"] + ["label"] * 3
    assert 'label "TIMING"' not in sch.read_text()
    _one_rename(RN.rename_net(str(sch), "RC_TIMING", "TIMING"), "RC_TIMING", "TIMING")
    assert _snap(d) == original


@needs_cli
@pytest.mark.parametrize(("old", "after", "changed", "kinds"), [
    ("MID", "TAP", "stage_a.kicad_sch", ["global_label", "label"]),
    ("/stage_b/MID", "/stage_b/TAP", "stage_b.kicad_sch", ["label"])])
def test_a_local_label_of_the_same_name_on_another_net_stays(
        divider: Path, old: str, after: str, changed: str, kinds: list[str]):
    _mid_by_name(divider)
    original = _snap(divider)
    r = RN.rename_net(str(divider / "two_stage_divider.kicad_sch"), old, "TAP")
    _one_rename(r, old, after)
    assert sorted(i["kind"] for i in r["renamed_items"]) == kinds
    assert {n for n, b in _snap(divider).items() if b != original[n]} == {changed}


@needs_cli
def test_a_global_and_a_hierarchical_label_of_one_name_go_together(divider: Path):
    f = divider / "stage_a.kicad_sch"
    f.write_text(f.read_text().replace('(hierarchical_label "MID"', '(global_label "MID"', 1))
    original = _snap(divider)
    r = RN.rename_net(str(f), "MID", "TAP")
    _one_rename(r, "MID", "TAP")
    assert {i["kind"] for i in r["renamed_items"]} == {
        "global_label", "hierarchical_label", "sheet_pin", "label"}
    _one_rename(RN.rename_net(str(f), "TAP", "MID"), "TAP", "MID")
    assert _snap(divider) == original


def test_a_new_name_that_a_local_label_beside_the_global_has_is_a_merge(divider: Path):
    _mid_by_name(divider)
    nets = {"MID": [{"ref": "R1", "pin": "2"}], "/stage_b/MID": [{"ref": "R3", "pin": "1"}]}
    err = _plan_err(divider / "stage_a.kicad_sch", "MID", "VIN", nets)
    assert "label 'VIN' already on stage_a.kicad_sch" in err


@needs_cli
def test_a_global_net_with_a_local_label_on_a_sheet_drawn_twice_is_one_net(solar: Path):
    """The global makes it the same net in every instance, so nothing else is renamed."""
    _twin(solar)
    f = solar / CHG
    t = f.read_text()
    glob = next(t[s.start:s.end] for s in child_spans(t)
                if t.startswith('(global_label "BQ25622_INT"', s.start))
    at = re.search(r"\(at [^)]*\)", glob).group(0)
    f.write_text(t.replace(glob, glob + f'\n\t(label "BQ25622_INT" {at} (effects (font '
                           '(size 1.27 1.27))) (uuid "11111111-2222-3333-4444-666666666666"))', 1))
    r = RN.rename_net(str(f), "BQ25622_INT", "CHG_INT")
    _one_rename(r, "BQ25622_INT", "CHG_INT")
    assert sorted(i["kind"] for i in r["renamed_items"]) == ["global_label"] * 2 + ["label"]


# --- the MCP seam ---------------------------------------------------------------------

def test_server_registers_rename_net_with_the_delta_contract():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    desc = tools["rename_net"].description or ""
    assert "erc_delta" in desc and "netlist_delta" in desc and "Gate" in desc
    assert len(desc) <= 2000, len(desc)


@needs_cli
def test_rename_net_through_the_mcp_server(divider: Path):
    import kicad_mcp.server as S
    before = _snap(divider)
    res = asyncio.run(S.mcp._tool_manager.call_tool("rename_net", {
        "sch_path": str(divider / "stage_a.kicad_sch"), "old": "VIN", "new": "VSRC",
        "apply": False}))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    assert res["ok"], res.get("error")
    assert res["nets"] == [{"before": "/stage_a/VIN", "after": "/stage_a/VSRC"}]
    assert res["written"] is None and _snap(divider) == before      # a preview
