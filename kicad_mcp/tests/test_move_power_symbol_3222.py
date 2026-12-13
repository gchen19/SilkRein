"""SR-3222 — ``move_symbol`` / ``rotate_symbol`` / ``mirror_symbol`` address power symbols.

In an eval an agent called ``move_symbol "#PWR_VBUS"`` to repair a power glyph
drawn into its own pin and the tool refused, listing only C/J/R/U refs: the
target resolution filtered every power instance out. These pin the repair seam:

* a glyph is addressed by its Reference as stored (``#PWR_0_GND``), by the
  scorer's ``#PWR_<net>`` pin name, or by ``<ref>@x,y`` (its pin);
* a name that fits more than one glyph — a hand sheet's shared ``#PWR``, a net
  with several GND glyphs, two glyphs stacked on one point — is REFUSED with the
  candidates listed, never resolved by a guess;
* a moved glyph is wired back to what it powered (checked on the edit's own
  connectivity model here; the kicad-cli netlist gate runs where kicad-cli is),
  and a move that cannot be wired back cleanly is refused, not label-patched;
* the eval's defect (``power_glyph_into_own_pin``) is gone after the turn.
"""
from __future__ import annotations

import asyncio
import copy
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import schematic_edit as E
from kicad_mcp import sexpr
from kicad_mcp.schematic_edit_model import (
    NetModel,
    Sheet,
    child,
    new_uuid,
    prop,
    rot_of,
    set_at,
    wire_pts,
    xy_of,
)
from kicad_mcp.schematic_edit_verify import dumps_kicad

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
BIAS = _FX / "bias_string" / "good_placement.kicad_sch"     # sch_gd refs: #PWR_0_GND …
DUAL_LDO = _FX / "dual_ldo_power_tree" / "hand_wired.kicad_sch"   # eight GND glyphs
R3_PIN2 = (134.62, 121.92)      # bias_string R3 pin 2, facing down (+Y)
GND_AT = (134.62, 124.46)       # where bias_string's #PWR_0_GND sits, on a stub
_HAS_CLI = shutil.which("kicad-cli") is not None
needs_cli = pytest.mark.skipif(not _HAS_CLI, reason="kicad-cli not on PATH")


def _close(a, b, tol=1e-3):
    return abs(a[0] - b[0]) < tol and abs(a[1] - b[1]) < tol


def _glyph(text: str, ref: str):
    sh = Sheet.from_tree(sexpr.loads(text))
    [g] = sh.instances_of(ref)
    return g


def _glyph_into_pin() -> str:
    """bias_string with its GND glyph on R3's bottom pin and turned 180° —
    body drawn back up over the pin line (the eval's defect), no stub wire."""
    tree = sexpr.loads(BIAS.read_text())
    keep = []
    for c in tree:
        tag = str(c[0]) if isinstance(c, list) and c else ""
        if tag == "wire" and any(_close(p, GND_AT) for p in wire_pts(c)):
            continue
        if tag == "junction" and _close(xy_of(c), GND_AT):
            continue
        if tag == "symbol" and prop(c, "Reference") == "#PWR_flag_GND":
            continue
        keep.append(c)
    for c in keep:
        if isinstance(c, list) and c and str(c[0]) == "symbol" \
                and prop(c, "Reference") == "#PWR_0_GND":
            set_at(c, R3_PIN2, 180)
    return dumps_kicad(keep)


def _relabel_power(text: str, ref: str) -> str:
    """Every power instance's Reference set to ``ref`` (a hand sheet's ``#PWR``)."""
    tree = sexpr.loads(text)
    for c in tree:
        if isinstance(c, list) and c and str(c[0]) == "symbol" \
                and (prop(c, "Reference") or "").startswith("#"):
            for p in c:
                if isinstance(p, list) and p and str(p[0]) == "property" \
                        and str(p[1]) == "Reference":
                    p[2] = ref
    return dumps_kicad(tree)


def _same_net(text: str, a, b) -> bool:
    m = NetModel(Sheet.from_tree(sexpr.loads(text)))
    return m.net(a) == m.net(b)


def _into_own_pin(text: str, tmp_path: Path) -> list:
    from kicad_mcp.authoring.sch.glyph_into_own_pin import detect_glyphs_into_own_pin
    from kicad_mcp.authoring.sch.obstacle_pool_parser import build_pool_from_sch
    p = tmp_path / "probe.kicad_sch"
    p.write_text(text)
    return detect_glyphs_into_own_pin(build_pool_from_sch(p, drop_hidden_pin_names=True))


# --- addressing ----------------------------------------------------------------

def test_a_power_symbol_is_addressed_by_its_stored_reference(tmp_path):
    """The eval's repair: turn the glyph about its own pin. Before SR-3222 this
    raised ``no placed symbol``."""
    text = _glyph_into_pin()
    assert len(_into_own_pin(text, tmp_path)) == 1, "fixture must show the defect"
    res = E.apply_symbol_edit(text, "#PWR_0_GND", "rotate", 180)
    ps = res["power_symbol"]
    assert ps["reference"] == "#PWR_0_GND" and ps["matched_by"] == "reference"
    assert ps["net"] == "GND" and ps["at"] == list(R3_PIN2)
    g = _glyph(res["text"], "#PWR_0_GND")
    assert int(rot_of(g)) % 360 == 0 and _close(xy_of(g), R3_PIN2)
    assert res["rerouted"] == [] and res["label_fallbacks"] == []
    assert _same_net(res["text"], xy_of(g), R3_PIN2)
    assert _into_own_pin(res["text"], tmp_path) == []
    assert any("lock" in w for w in res["warnings"])


def test_mirror_of_a_glyph_is_written_as_a_plain_rotation():
    res = E.apply_symbol_edit(_glyph_into_pin(), "#PWR_0_GND", "mirror", "x")
    g = _glyph(res["text"], "#PWR_0_GND")
    assert child(g, "mirror") is None and int(rot_of(g)) % 360 == 0


def test_the_scorers_pwr_net_name_resolves_the_one_rail_glyph():
    """``#PWR_<net>`` is how the legibility scorer names a glyph's pin; on
    bias_string GND has one rail glyph (its PWR_FLAG is not a candidate)."""
    res = E.apply_symbol_edit(BIAS.read_text(), "#PWR_GND", "rotate", 180)
    assert res["power_symbol"]["reference"] == "#PWR_0_GND"
    assert res["power_symbol"]["matched_by"] == "net"


def test_an_unknown_ref_lists_the_power_symbols_with_their_selectors():
    with pytest.raises(E.EditError) as ei:
        E.apply_symbol_edit(BIAS.read_text(), "#PWR_VBUS", "move", (0, 2.54))
    msg = str(ei.value)
    assert "refs on this sheet: R1, R2, R3, U1" in msg
    assert "#PWR_0_GND@134.62,124.46 [GND]" in msg
    assert "#PWR_1_VCC@129.54,91.44 [VCC]" in msg


# --- ambiguity: refused with candidates, never guessed --------------------------

def test_a_shared_reference_is_refused_with_every_candidate():
    text = _relabel_power(BIAS.read_text(), "#PWR")
    with pytest.raises(E.EditError, match=r"names 4 power symbols") as ei:
        E.apply_symbol_edit(text, "#PWR", "move", (0, 2.54))
    msg = str(ei.value)
    for sel in ("#PWR@134.62,124.46", "#PWR@139.7,124.46", "#PWR@129.54,91.44",
                "#PWR@124.46,91.44"):
        assert sel in msg
    assert "nothing edited" in msg


def test_the_anchor_selector_edits_exactly_that_glyph():
    text = _relabel_power(BIAS.read_text(), "#PWR")
    sh0 = Sheet.from_tree(sexpr.loads(text))
    others0 = sorted(xy_of(s) for s in sh0.instances_of("#PWR") if not _close(xy_of(s), GND_AT))
    res = E.apply_symbol_edit(text, "#PWR@134.62,124.46", "move", (0, 2.54))
    assert res["power_symbol"]["matched_by"] == "reference"
    assert res["power_symbol"]["net"] == "GND"
    sh1 = Sheet.from_tree(sexpr.loads(res["text"]))
    moved = [s for s in sh1.instances_of("#PWR") if _close(xy_of(s), (134.62, 127.0))]
    assert len(moved) == 1 and prop(moved[0], "Value") == "GND"
    others1 = sorted(xy_of(s) for s in sh1.instances_of("#PWR")
                     if not _close(xy_of(s), (134.62, 127.0)))
    assert others1 == others0, "only the selected glyph may move"
    # Spaces / parentheses in the selector are accepted.
    again = E.apply_symbol_edit(text, "#PWR @ (134.62, 124.46)", "rotate", 90)
    assert again["power_symbol"]["at"] == list(GND_AT)


def test_a_net_name_that_fits_several_glyphs_is_refused():
    with pytest.raises(E.EditError, match=r"'#PWR_GND' names 8 power symbols") as ei:
        E.apply_symbol_edit(DUAL_LDO.read_text(), "#PWR_GND", "rotate", 180)
    assert "#PWR_GND/C1/2@" in str(ei.value)


def test_glyphs_stacked_on_one_point_cannot_be_told_apart():
    tree = sexpr.loads(BIAS.read_text())
    src = next(c for c in tree if isinstance(c, list) and c and str(c[0]) == "symbol"
               and prop(c, "Reference") == "#PWR_0_GND")
    dup = copy.deepcopy(src)
    child(dup, "uuid")[1] = new_uuid()
    tree.insert(tree.index(src) + 1, dup)
    text = dumps_kicad(tree)
    with pytest.raises(E.EditError, match=r"stacked on one point"):
        E.apply_symbol_edit(text, "#PWR_0_GND@134.62,124.46", "move", (0, 2.54))


def test_a_selector_off_every_glyph_is_refused():
    with pytest.raises(E.EditError, match=r"has its pin at \(1\.0, 2\.0\)"):
        E.apply_symbol_edit(BIAS.read_text(), "#PWR_0_GND@1,2", "move", (0, 2.54))


# --- connectivity: wired back, or refused ---------------------------------------

def test_a_moved_glyph_is_wired_back_to_the_pin_it_powered():
    text = E.apply_symbol_edit(_glyph_into_pin(), "#PWR_0_GND", "rotate", 180)["text"]
    res = E.apply_symbol_edit(text, "#PWR_0_GND", "move", (0, 2.54))
    g = _glyph(res["text"], "#PWR_0_GND")
    assert _close(xy_of(g), (R3_PIN2[0], R3_PIN2[1] + 2.54))
    [r] = res["rerouted"]
    assert r["to"] == list(R3_PIN2) and len(r["points"]) >= 2
    assert res["label_fallbacks"] == []
    assert _same_net(res["text"], xy_of(g), R3_PIN2)


def test_a_moved_glyph_on_a_stub_keeps_its_net():
    res = E.apply_symbol_edit(BIAS.read_text(), "#PWR_0_GND", "move", (2.54, 5.08))
    g = _glyph(res["text"], "#PWR_0_GND")
    assert _same_net(res["text"], xy_of(g), R3_PIN2)
    assert res["label_fallbacks"] == []


def test_a_move_that_cannot_be_wired_back_cleanly_is_refused():
    """Still turned into its pin, the glyph's wire would have to leave back
    across its own body: refused (no glyph copy dropped on the pin)."""
    with pytest.raises(E.EditError, match=r"no clean wire .* rotate_symbol"):
        E.apply_symbol_edit(_glyph_into_pin(), "#PWR_0_GND", "move", (0, 2.54))


def test_a_glyph_cannot_land_on_another_net():
    """Parked on R1's VCC pin, the GND glyph would short GND to VCC."""
    with pytest.raises(E.EditError, match=r"a short"):
        E.apply_symbol_edit(BIAS.read_text(), "#PWR_0_GND", "move",
                            (0.0, 93.98 - GND_AT[1]))


def test_refusals_never_touch_the_file(tmp_path):
    sch = tmp_path / BIAS.name
    sch.write_text(_relabel_power(BIAS.read_text(), "#PWR"))
    before = sch.read_bytes()
    r = E.move_symbol(str(sch), "#PWR", 0, 2.54)
    assert not r["ok"] and "names 4 power symbols" in r["error"]
    assert sch.read_bytes() == before


# --- the oracle and the MCP seam (kicad-cli / server; CI) -----------------------

def _partition(sch: Path, work: Path) -> set[frozenset]:
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.schematic import parse_kicad_netlist_xml
    xml = work / f"{sch.stem}.net.xml"
    res = KiCadCli().export_netlist(sch, xml)
    assert res.ok, res.stderr
    nl = parse_kicad_netlist_xml(xml)
    return {frozenset((n["ref"], n["pin"]) for n in net["nodes"]) for net in nl["nets"]}


@needs_cli
def test_power_glyph_edits_keep_the_kicad_netlist(tmp_path):
    for f in BIAS.parent.glob(BIAS.stem + ".kicad_*"):
        shutil.copy(f, tmp_path / f.name)
    sch = tmp_path / BIAS.name
    original = tmp_path / "original"
    original.mkdir()
    shutil.copy(sch, original / sch.name)
    for op, ref, kw in (("move", "#PWR_0_GND", {"dx_mm": 2.54, "dy_mm": 5.08}),
                        ("rotate", "#PWR_VCC", {"degrees": 90}),
                        ("move", "#PWR_1_VCC@129.54,91.44", {"dx_mm": 0, "dy_mm": -5.08})):
        r = getattr(E, f"{op}_symbol")(str(sch), ref, **kw)
        assert r["ok"], (op, ref, r.get("error"))
        assert r["netlist"]["equivalent"], r["netlist"]
        assert r["power_symbol"] is not None
        assert r["erc_delta"]["errors_after"] <= r["erc_delta"]["errors_before"], r["erc_delta"]
    assert _partition(sch, tmp_path) == _partition(original / sch.name, original)


def test_the_tool_descriptions_say_power_symbols_are_accepted():
    import kicad_mcp.server as S
    tools = {t.name: t for t in asyncio.run(S.mcp.list_tools())}
    desc = tools["move_symbol"].description or ""
    head = desc[:2000]                    # what the client reliably delivers
    assert "Power symbols" in head and "#PWR_<net>" in head and "@<x>,<y>" in head
    for name in ("rotate_symbol", "mirror_symbol"):
        assert "power" in (tools[name].description or "")


@needs_cli
def test_move_a_power_symbol_through_the_mcp_server(tmp_path):
    import kicad_mcp.server as S
    for f in BIAS.parent.glob(BIAS.stem + ".kicad_*"):
        shutil.copy(f, tmp_path / f.name)
    sch = tmp_path / BIAS.name
    res = asyncio.run(S.mcp._tool_manager.call_tool(
        "move_symbol", {"sch_path": str(sch), "ref": "#PWR_GND", "dx_mm": 2.54,
                        "dy_mm": 5.08}))
    if not isinstance(res, dict):                     # content-block form
        res = json.loads(res[0].text)
    assert res["ok"], res.get("error")
    assert res["power_symbol"]["reference"] == "#PWR_0_GND"
    assert res["netlist"]["equivalent"]
    assert _close(xy_of(_glyph(sch.read_text(), "#PWR_0_GND")), (137.16, 129.54))
