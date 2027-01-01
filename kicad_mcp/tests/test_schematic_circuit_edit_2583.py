"""SR-2583 — circuit-changing edits on a schematic the tools did not write.

``add_part`` / ``remove_part`` / ``connect_pins`` splice a hand-drawn
``.kicad_sch`` in place. The acceptance, all on a COPY of ``solar_charger``:

* add a part, wire it, remove it → ERC counts back to baseline, netlist
  identical, and the file byte-identical to the original;
* every symbol / wire / label the edit did not name is byte-identical;
* hierarchy is handled (the new symbol carries its sheet's instance path) or
  refused BY NAME (sheet symbol, ref on another sheet, sheet drawn twice,
  sheet the root never draws);
* a ``lib_symbols`` entry the tool adds is library-qualified.
"""
from __future__ import annotations

import asyncio
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_circuit_edit as C
from kicad_mcp import sexpr
from kicad_mcp.schematic_circuit_hier import hierarchy_of, next_ref
from kicad_mcp.schematic_circuit_verify import netlist_delta
from kicad_mcp.schematic_edit import EditError
from kicad_mcp.schematic_edit_model import NetModel, Sheet, child, prop
from kicad_mcp.schematic_splice import Doc, child_spans, line_extent

SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"
SHEET = "charger_and_usb_pd.kicad_sch"
needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")
# Open sheet on charger_and_usb_pd, between U2 and J3 (looked at in the render).
FREE = (240.0, 80.0)


@pytest.fixture
def project(tmp_path: Path) -> Path:
    for f in [*SOLAR.glob("*.kicad_sch"), *SOLAR.glob("*.kicad_pro"),
              SOLAR / "sym-lib-table"]:
        shutil.copy2(f, tmp_path / f.name)
    return tmp_path


@pytest.fixture(params=["box_config", "no_library_table"])
def kicad_config(request, tmp_path_factory, monkeypatch) -> str:
    """Run the kicad-cli acceptance under BOTH library configurations (SR-2616):
    the box's own, and a KiCad config home with no global ``sym-lib-table`` /
    ``fp-lib-table`` — what a fresh CI runner has. There every placed symbol
    earns a ``lib_symbol_issues`` warning, so an edit that adds a symbol adds
    one; the verdict on the edit must not move with it."""
    from kicad_mcp import schematic_edit_verify as V
    monkeypatch.setattr(V, "_ORACLE_CACHE", {})        # keyed on bytes, not on env
    if request.param == "no_library_table":
        monkeypatch.setenv("KICAD_CONFIG_HOME",
                           str(tmp_path_factory.mktemp("kicad_cfg_empty")))
    return request.param


def _library_items(delta: dict) -> list[str]:
    return sorted(v["type"] for v in delta["library_config"]["added"])


def _items(text: str) -> list[str]:
    """Every top-level item of a sheet, as the exact text KiCad wrote."""
    return [text[s.start:s.end] for s in child_spans(text)
            if s.tag != "lib_symbols"]


def _add(text: str, **kw) -> dict:
    h = hierarchy_of(SOLAR / SHEET)
    args = {"lib_id": "Device:R", "ref": "R900", "x_mm": FREE[0], "y_mm": FREE[1],
            "project": h.project, "paths": h.paths}
    return C.apply_add_part(text, **{**args, **kw})


# --- the splicer ----------------------------------------------------------------

def test_span_scan_agrees_with_the_parser_and_skips_parens_in_strings():
    text = '(kicad_sch\n\t(version 20250114)\n\t(text "a ) b ( \\" c"\n\t\t(at 1 2 0)\n\t)\n)\n'
    spans = child_spans(text)
    assert [s.tag for s in spans] == ["version", "text"]
    assert text[spans[1].start:spans[1].end].startswith('(text "a ) b')
    s, e = line_extent(text, spans[1].start, spans[1].end)
    assert text[s:e] == '\t(text "a ) b ( \\" c"\n\t\t(at 1 2 0)\n\t)\n'
    for name in ("charger_and_usb_pd", "mcu_touch_display", "solar_charger"):
        Doc.parse((SOLAR / f"{name}.kicad_sch").read_text())     # raises on a mismatch


def test_remove_then_insert_is_an_exact_inverse():
    text = (SOLAR / SHEET).read_text()
    doc = Doc.parse(text)
    wire = doc.sheet.items("wire")[5]
    doc.remove(wire)
    gone = doc.result()
    assert len(gone) < len(text) and gone.count("\n\n") == text.count("\n\n")
    sp = doc.span_of(wire)
    assert text[sp.start:sp.end] not in gone


def test_crlf_file_keeps_its_line_endings():
    text = (SOLAR / SHEET).read_text().replace("\n", "\r\n")
    out = _add(text)["text"]
    assert "\n" not in out.replace("\r\n", "")
    assert C.apply_remove_part(out, "R900")["text"] == text


# --- add_part ---------------------------------------------------------------------

def test_add_part_touches_no_existing_byte_and_carries_the_sheet_path():
    text = (SOLAR / SHEET).read_text()
    res = _add(text, value="10k", footprint="Resistor_SMD:R_0402_1005Metric")
    new = res["text"]
    assert not res["lib_symbol_added"]                 # Device:R is already embedded
    for item in _items(text):
        assert item in new                             # byte-identical, every one
    sh = Sheet.from_tree(sexpr.loads(new))
    inst = sh.instances_of("R900")[0]
    assert prop(inst, "Value") == "10k"
    assert prop(inst, "Footprint") == "Resistor_SMD:R_0402_1005Metric"
    # The instance path is the one KiCad wrote for the sheet's own symbols.
    theirs = child(child(sh.instances_of("R16")[0], "instances"), "project")
    mine = child(child(inst, "instances"), "project")
    assert mine[1] == theirs[1] == "solar_charger"
    assert child(mine, "path")[1] == child(theirs, "path")[1]
    assert res["placed"]["pins"] == {"1": [240.03, 76.2], "2": [240.03, 83.82]}
    assert res["grid_snap_mm"] == [0.03, 0.01]
    assert sexpr.loads(new)[1][1] == 20250114          # format version untouched


def test_new_lib_symbol_entry_is_library_qualified_and_removed_with_its_last_user():
    text = (SOLAR / SHEET).read_text()
    assert '(symbol "Device:D_Zener"' not in text
    block = sexpr.loads('(symbol "D_Zener" (property "Reference" "D" (at 0 2.54 0))'
                        ' (property "Value" "D_Zener" (at 0 -2.54 0))'
                        ' (symbol "D_Zener_1_1"'
                        ' (pin passive line (at -3.81 0 0) (length 2.54)'
                        '  (name "K") (number "1"))'
                        ' (pin passive line (at 3.81 0 180) (length 2.54)'
                        '  (name "A") (number "2"))))')
    res = _add(text, lib_id="Device:D_Zener", ref="D900", lib_block=block)
    new = res["text"]
    assert res["lib_symbol_added"]
    lib = Sheet.from_tree(sexpr.loads(new)).lib
    assert "Device:D_Zener" in lib and "D_Zener" not in lib
    for item in _items(text):
        assert item in new
    back = C.apply_remove_part(new, "D900")
    assert back["removed"]["lib_symbol"] and back["text"] == text


@pytest.mark.parametrize("kw, needle", [
    ({"lib_id": "R"}, "library-qualified"),
    ({"x_mm": 264.16, "y_mm": 39.37}, "would land on pin C13"),      # on C13's pins
    ({"x_mm": 250.0, "y_mm": 40.0}, "inside the body of U2"),        # what the render showed
    ({"ref": "R16"}, "already placed"),
    ({"rotation": 45}, "rotation must be"),
    ({"lib_id": "Nope:Missing"}, "none was resolved"),
])
def test_add_part_refusals(kw, needle):
    with pytest.raises(EditError, match=needle):
        _add((SOLAR / SHEET).read_text(), **kw)


def test_old_format_is_refused_by_version():
    text = (SOLAR / SHEET).read_text().replace("(version 20250114)", "(version 20211123)", 1)
    with pytest.raises(EditError, match="predates KiCad 8"):
        _add(text)


# --- remove_part ------------------------------------------------------------------

def test_remove_part_takes_its_private_wires_and_leaves_shared_copper():
    text = (SOLAR / SHEET).read_text()
    res = C.apply_remove_part(text, "U8")
    r = res["removed"]
    # U8 (the NAND gate): its own stubs, its +3V0 / GND glyphs and the one label
    # that named only its pin go; its lib symbol has no other user.
    assert r["wires"] == 7 and r["power_glyphs"] == ["+3V0", "GND"]
    assert r["labels"] == ["TPS25810_UFP_N"] and r["lib_symbol"]
    new = res["text"]
    kept = [i for i in _items(text) if i in new]
    assert len(_items(text)) - len(kept) == 1 + 7 + 2 + 1 + r["junctions"]
    assert not Sheet.from_tree(sexpr.loads(new)).instances_of("U8")


# --- connect_pins -----------------------------------------------------------------

def test_wire_stops_at_the_first_copper_of_the_target_net_and_remove_undoes_it():
    """R16.2's net hangs a wire down to a label; the route from the new part must
    END on that wire's tip, not run up it to the pin (measured: the un-trimmed
    route overlaid 24 mm of wire and ``remove_part`` left 2 dangling ends)."""
    text = (SOLAR / SHEET).read_text()
    added = _add(text)["text"]
    res = C.apply_connect_pins(added, "R900.1", to_pin="R16.2", mode="wire")
    c = res["connected"]
    assert c["how"] == "wire" and c["points"][-1] == [203.2, 68.58]
    assert c["points"][-1] != [203.2, 50.8]                    # R16.2's own tip
    new = res["text"]
    for item in _items(added):
        assert item in new
    sh = Sheet.from_tree(sexpr.loads(new))
    m = NetModel(sh)
    pins = {p.number: p.world for p in sh.pins_of(sh.instances_of("R900")[0])}
    r16 = {p.number: p.world for p in sh.pins_of(sh.instances_of("R16")[0])}
    assert m.net(pins["1"]) == m.net(r16["2"]) != m.net(pins["2"])
    assert C.apply_remove_part(new, "R900")["text"] == text


@pytest.mark.parametrize("pin,to", [("J1.1", "C1.1"), ("J1.2", "C1.2")])
def test_a_new_wire_keeps_off_outlines_and_power_symbols(tmp_path, pin, to):
    """J1 faces away from C1. The wire from J1.1 ran along the top edge of J1 and through the
    +3V3 arrow on C1.1 (#1259)."""
    from tests.test_schematic_edit_1537 import _J1_BOX, _unwired, _wires_on
    text = _unwired(tmp_path / "a.kicad_sch").read_text()
    assert text.count("(mirror y)") == 1
    new = C.apply_connect_pins(text.replace("(mirror y)", ""), pin, to_pin=to, mode="wire")
    arrow, ground = (51.37, 92.8, 52.77, 95.15), (51.37, 102.97, 52.77, 105.4)
    assert new["connected"]["how"] == "wire"
    assert not _wires_on(new["text"], _J1_BOX, arrow, ground)


def test_connect_by_name_copies_the_nets_own_carrier():
    added = _add((SOLAR / SHEET).read_text())["text"]
    gnd = C.apply_connect_pins(added, "R900.2", net="GND", taken_refs=set())
    assert gnd["connected"]["label"]["kind"] == "power_glyph"
    assert gnd["connected"]["added"]["power_glyphs"] == 1
    lab = C.apply_connect_pins(added, "R900.1", net="TPS61235P_INACT")
    assert lab["connected"]["label"]["kind"] == "global_label"
    fresh = C.apply_connect_pins(added, "R900.1", net="BRAND_NEW")
    assert fresh["connected"]["label"]["fresh"] and "does not join" in fresh["warnings"][0]
    assert fresh["expect"]["target"] is None


def test_connect_pins_argument_refusals():
    text = (SOLAR / SHEET).read_text()
    for kw, needle in (({}, "exactly one"), ({"to_pin": "R1.1", "net": "X"}, "exactly one"),
                       ({"net": "GND", "mode": "wire"}, "joined with a label"),
                       ({"to_pin": "R1.9"}, "has no pin '9'"),
                       ({"to_pin": "R1"}, "REF.PIN")):
        with pytest.raises(EditError, match=needle):
            C.apply_connect_pins(text, "R16.2", **kw)
    same = C.apply_connect_pins(text, "R16.2", to_pin="U2.8")
    assert same["already_connected"] and same["text"] == text


# --- the gates (pure) ---------------------------------------------------------------

def test_erc_delta_counts_library_table_items_apart():
    """SR-2616 — no kicad-cli: the same edit seen by two machines. One lists the
    ``Device`` library, the other has no library table at all."""
    from kicad_mcp.schematic_edit_verify import LIBRARY_CONFIG_ERC_TYPES, _erc_delta

    def erc(*viols):
        return {"sheets": [{"path": "/", "violations": [
            {"type": t, "severity": sev, "description": t,
             "items": [{"description": i}]} for t, sev, i in viols]}]}

    pin = [("pin_not_connected", "error", f"Symbol R38 Pin {n}") for n in "12"]
    old = ("label_dangling", "warning", "Label X")
    nolib = [("lib_symbol_issues", "warning", f"Symbol R{n} [R]") for n in range(1, 4)]
    with_table = _erc_delta(erc(old), erc(old, *pin))
    without = _erc_delta(erc(old, *nolib), erc(
        old, *nolib, *pin, ("lib_symbol_issues", "warning", "Symbol R38 [R]"),
        ("footprint_link_issues", "warning", "Symbol R38 [R]")))
    keys = ("before_count", "after_count", "net", "errors_before", "errors_after",
            "added", "removed")
    assert {k: with_table[k] for k in keys} == {k: without[k] for k in keys}
    assert without["net"] == 2 and without["before_count"] == 1
    lc = without["library_config"]
    assert (lc["before_count"], lc["after_count"]) == (3, 5)
    assert sorted(v["type"] for v in lc["added"]) == ["footprint_link_issues",
                                                      "lib_symbol_issues"]
    assert without["by_type"]["lib_symbol_issues"] == [3, 4]          # raw signal kept
    assert with_table["library_config"]["added"] == []
    assert lc["types"] == sorted(LIBRARY_CONFIG_ERC_TYPES)


def _nl(*nets):
    return {"components": [], "nets": [
        {"name": f"N{i}", "nodes": [{"ref": r, "pin": p} for r, p in n]}
        for i, n in enumerate(nets)]}


def test_gates_refuse_a_netlist_the_edit_did_not_mean():
    from kicad_mcp.schematic_circuit_verify import partition
    before = partition(_nl([("R1", "1"), ("U1", "1")], [("R1", "2")]))
    ok_add = _nl([("R1", "1"), ("U1", "1")], [("R1", "2")], [("R9", "1")], [("R9", "2")])
    assert C._gate_add("R9")(before, ok_add) is None
    touched = _nl([("R1", "1"), ("U1", "1")], [("R1", "2"), ("R9", "1")], [("R9", "2")])
    assert "not" in C._gate_add("R9")(before, touched)
    assert C._gate_remove("R1")(before, _nl([("U1", "1")])) is None
    assert C._gate_remove("R1")(before, _nl([("U1", "1")], [("X", "1")])) is not None
    exp = {"a": ("R1", "2"), "target": ("U1", "1"), "fresh": False}
    assert C._gate_connect(exp)(before, _nl([("R1", "1"), ("U1", "1"), ("R1", "2")])) is None
    assert "still apart" in C._gate_connect(exp)(before, _nl(*[list(g) for g in before]))
    d = netlist_delta(_nl([("R1", "1")]), _nl([("R1", "1"), ("R2", "1")]))
    assert d["changed"] and len(d["nets_added"]) == len(d["nets_removed"]) == 1


# --- hierarchy ----------------------------------------------------------------------

def test_hierarchy_of_solar_charger():
    h = hierarchy_of(SOLAR / SHEET)
    assert h.project == "solar_charger" and len(h.paths) == 1 and not h.orphan
    assert h.instance_names == ["/charge_and_usb_pd/"]
    assert h.refs["U1"] == "mcu_touch_display.kicad_sch"
    root = hierarchy_of(SOLAR / "solar_charger.kicad_sch")
    assert root.paths == [h.paths[0].rsplit("/", 1)[0]]
    # eink_touch_display.kicad_sch sits in the folder but the root never draws it.
    assert hierarchy_of(SOLAR / "eink_touch_display.kicad_sch").orphan
    assert next_ref({"R1": "", "R37": "", "RV2": ""}, ["symbol", "x",
                    [sexpr.sexpdata.Symbol("property"), "Reference", "R"]]) == "R38"


def test_hierarchy_refusals_name_the_thing(project: Path):
    sub, root = str(project / SHEET), str(project / "solar_charger.kicad_sch")
    r = C.remove_part(root, "charge_and_usb_pd")
    assert not r["ok"] and "hierarchical sheet symbol" in r["error"] and SHEET in r["error"]
    r = C.connect_pins(sub, "R16.2", "U1.3")
    assert not r["ok"] and "mcu_touch_display.kicad_sch" in r["error"]
    r = C.remove_part(sub, "U1")
    assert not r["ok"] and "it is on mcu_touch_display.kicad_sch" in r["error"]
    r = C.add_part(str(project / "eink_touch_display.kicad_sch"), "Device:R", 50, 50)
    assert not r["ok"] and "not drawn anywhere under solar_charger.kicad_sch" in r["error"]
    r = C.add_part(sub, "Device:R", *FREE, ref="U1")
    assert not r["ok"] and "already exists in the project (on mcu_touch_display" in r["error"]
    before = {f.name: f.read_bytes() for f in project.glob("*.kicad_sch")}
    # Draw the sub-sheet a second time: one file, two instances.
    rp = project / "solar_charger.kicad_sch"
    text = rp.read_text()
    blk = next(text[s.start:s.end] for s in child_spans(text) if s.tag == "sheet")
    twin = blk.replace("9ce2b94f-a83a-40b3-ac1e-ff3743ebbc50",
                       "11111111-2222-3333-4444-555555555555").replace(
        '"charge_and_usb_pd"', '"second_copy"')
    rp.write_text(text.replace(blk, blk + "\n\t" + twin, 1))
    r = C.add_part(sub, "Device:R", *FREE)
    assert not r["ok"] and "drawn 2 times" in r["error"] and "second_copy" in r["error"]
    assert (project / SHEET).read_bytes() == before[SHEET]      # refusals write nothing


# --- the acceptance: kicad-cli is the judge ------------------------------------------

@needs_cli
def test_solar_charger_add_wire_remove_round_trip(project: Path, kicad_config: str):
    sch = project / SHEET
    original = sch.read_bytes()
    orig_items = _items(original.decode())

    a = C.add_part(str(sch), "Device:R", *FREE, value="10k")
    assert a["ok"], a.get("error")
    ref = a["placed"]["ref"]
    assert ref == "R38"                                 # next free R in the PROJECT
    base_erc = a["erc_delta"]["before_count"]
    base_err = a["erc_delta"]["errors_before"]
    base_nets = a["netlist_delta"]["nets_before"]
    assert [c["ref"] for c in a["netlist_delta"]["components_added"]] == [ref]
    assert sorted(v["type"] for v in a["erc_delta"]["added"]) == ["pin_not_connected"] * 2
    assert a["erc_delta"]["net"] == 2
    # The library-table items are the machine's, and are reported as such: one
    # (the new R) where the config does not list ``Device``. What the box's own
    # config yields is the box's business — not asserted.
    if kicad_config == "no_library_table":
        assert _library_items(a["erc_delta"]) == ["lib_symbol_issues"]
    assert not {v["type"] for v in a["erc_delta"]["added"] + a["erc_delta"]["removed"]} \
        & set(a["erc_delta"]["library_config"]["types"])
    assert {n["name"] for n in a["netlist_delta"]["nets_added"]} == {
        "unconnected-(R38-Pad1)", "unconnected-(R38-Pad2)"}

    w1 = C.connect_pins(str(sch), f"{ref}.1", "R16.2", mode="wire")
    assert w1["ok"] and w1["connected"]["how"] == "wire", w1.get("error")
    assert [(n["name"], len(n["nodes"])) for n in w1["netlist_delta"]["nets_added"]] == [
        ("TPS61235P_INACT", 4)]
    w2 = C.connect_pins(str(sch), f"{ref}.2", "C13.2", mode="wire")
    assert w2["ok"] and w2["connected"]["how"] == "wire", w2.get("error")
    assert w2["netlist_delta"]["nets_added"][0]["name"] == "GND"
    # Wired: the two pin_not_connected errors are gone, nothing else moved.
    assert w2["erc_delta"]["after_count"] == base_erc
    assert w2["erc_delta"]["errors_after"] == base_err
    assert w2["netlist_delta"]["nets_after"] == base_nets
    wired = sch.read_text()
    for item in orig_items:                             # untouched ⇒ byte-identical
        assert item in wired

    rm = C.remove_part(str(sch), ref)
    assert rm["ok"], rm.get("error")
    # Two routes of 3 and 5: the second goes round J3, its +BATT and the note above it, all
    # of which a route of 3 ran through (#1259).
    assert rm["removed"]["wires"] == 8
    assert rm["erc_delta"]["after_count"] == base_erc
    assert rm["erc_delta"]["errors_after"] == base_err
    assert not rm["erc_delta"]["added"]
    assert rm["erc_delta"]["library_config"]["after_count"] == \
        a["erc_delta"]["library_config"]["before_count"]
    assert rm["netlist_delta"]["nets_after"] == base_nets
    assert [c["ref"] for c in rm["netlist_delta"]["components_removed"]] == [ref]
    assert sch.read_bytes() == original                 # netlist identical a fortiori

    # ...and kicad-cli agrees the round trip changed nothing at all.
    from kicad_mcp.schematic_circuit_verify import report, run_oracles
    b, after = run_oracles(sch, original.decode(), sch.read_text())
    rep = report(b, after, "production")
    assert rep["netlist_delta"]["changed"] is False
    assert rep["erc_delta"]["added"] == rep["erc_delta"]["removed"] == []
    assert rep["erc_delta"]["library_config"]["added"] == []
    assert rep["erc_delta"]["by_type"] and all(
        b == a_ for b, a_ in rep["erc_delta"]["by_type"].values())    # raw, every type


@needs_cli
def test_solar_charger_label_round_trip_with_a_stock_symbol(project: Path, kicad_config: str):
    """A symbol the project does not embed (stock library), joined by NAME on one
    pin and by label to a pin on the other; removing it restores the bytes."""
    sch = project / SHEET
    original = sch.read_bytes()
    assert b'"Device:D_Zener"' not in original
    a = C.add_part(str(sch), "Device:D_Zener", *FREE, ref="D50")
    assert a["ok"] and a["lib_symbol_added"], a.get("error")
    assert '(symbol "Device:D_Zener"' in sch.read_text()        # library-qualified
    g = C.connect_pins(str(sch), "D50.1", net="GND")
    assert g["ok"] and g["connected"]["label"]["kind"] == "power_glyph", g.get("error")
    p = C.connect_pins(str(sch), "D50.2", "C13.1", mode="label")
    assert p["ok"] and p["connected"]["how"] == "label", p.get("error")
    assert p["netlist_delta"]["nets_added"][0]["name"] == "+5V"
    assert p["erc_delta"]["after_count"] == a["erc_delta"]["before_count"]
    if kicad_config == "no_library_table":
        # D50 and its two power glyphs each name a library this config lacks.
        assert _library_items(a["erc_delta"]) == ["lib_symbol_issues"]
        assert p["erc_delta"]["library_config"]["after_count"] == \
            a["erc_delta"]["library_config"]["before_count"] + 3
    rm = C.remove_part(str(sch), "D50")
    assert rm["ok"] and rm["removed"]["lib_symbol"], rm.get("error")
    assert sorted(rm["removed"]["power_glyphs"]) == ["+5V", "GND"]
    assert sch.read_bytes() == original


@needs_cli
def test_removing_a_hand_drawn_part_passes_the_netlist_gate(project: Path):
    sch = project / SHEET
    before = sch.read_text()
    r = C.remove_part(str(sch), "R3", apply=False)
    assert r["ok"] and r["written"] is None, r.get("error")
    assert sch.read_text() == before                    # preview writes nothing
    d = r["netlist_delta"]
    assert [c["ref"] for c in d["components_removed"]] == ["R3"]
    gone = {tuple(n) for net in d["nets_removed"] for n in net["nodes"]}
    kept = {tuple(n) for net in d["nets_added"] for n in net["nodes"]}
    assert gone - kept == {("R3", "1"), ("R3", "2")}


# --- the MCP seam ---------------------------------------------------------------------

def test_server_registers_the_circuit_tools_with_the_delta_contract():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    for name in ("add_part", "remove_part", "connect_pins"):
        desc = tools[name].description or ""
        assert "erc_delta" in desc and "netlist_delta" in desc and "Gate" in desc
        assert len(desc) <= 2000, (name, len(desc))    # the client cuts at 2048


@needs_cli
def test_add_part_through_the_mcp_server(project: Path, kicad_config: str):
    import kicad_mcp.server as S
    sch = project / SHEET
    res = asyncio.run(S.mcp._tool_manager.call_tool("add_part", {
        "sch_path": str(sch), "lib_id": "Device:C", "x_mm": FREE[0], "y_mm": FREE[1],
        "value": "100n"}))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    assert res["ok"], res.get("error")
    assert res["placed"]["ref"] == "C41" and res["written"] == str(sch)
    assert res["netlist_delta"]["components_added"][0]["value"] == "100n"
    assert res["erc_delta"]["net"] == 2 and "after" in res["lex_delta"]
    if kicad_config == "no_library_table":
        assert _library_items(res["erc_delta"]) == ["lib_symbol_issues"]
    res = asyncio.run(S.mcp._tool_manager.call_tool("remove_part", {
        "sch_path": str(sch), "ref": "NOPE1"}))
    if not isinstance(res, dict):
        res = json.loads(res[0].text)
    assert res["ok"] is False and "no placed part 'NOPE1'" in res["error"]
