"""Phase 17 wide-traces — un-defer the recipe ``wide_nets`` (the datasheet
"wide SW / VOUT trace") into real routed copper.

D3 captured ``wide_nets`` but deferred them ("needs a per-net width override").
This realizes them: each ``wide_net`` → a dedicated ``Wide_<NET>`` class at the
requested (or defaulted) width in the emitted ``.kicad_pro``; Freerouting honours
net-class width (verified), so the routed SW/VOUT land wide. Demonstrated on the
TPS61235 boost (real RWL0009A footprint): VOUT 0.2→0.6 mm, with a lower DC
resistance from the IC to its output capacitors than the narrow build.
"""
from __future__ import annotations

import json
import shutil
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, pcb_writer
from kicad_mcp.authoring.footprint_resolver import footprint_to_catalog_entry
from kicad_mcp.authoring.recipes import compile_recipes, library_recipe
from kicad_mcp.authoring.recipes.schema import WideNet
from kicad_mcp.footprints.parse import parse_kicad_mod
from tests.conftest import seeded_footprints

_DATASET = Path(__file__).parent / "datasets" / "phase17_tps61235"
_FOOTPRINT = _DATASET / "footprints.pretty" / "RWL0009A.kicad_mod"

_SPEC = {
    "board": {"layers": 4, "fab_profile": "jlcpcb_4layer"},
    "parts": [
        {"ref": "U1", "value": "TPS61235P", "footprint": "RWL0009A"},
        {"ref": "L1", "value": "2.2uH", "footprint": "1206"},
        {"ref": "C1", "value": "10uF", "footprint": "0603"},
        {"ref": "C2", "value": "22uF", "footprint": "0805"},
        {"ref": "C3", "value": "22uF", "footprint": "0805"},
        {"ref": "C4", "value": "22uF", "footprint": "0805"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "C5", "value": "100pF", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["U1", "3"], ["U1", "7"], ["C1", "1"], ["L1", "1"]]},
        {"name": "SW", "nodes": [["U1", "2"], ["L1", "2"]]},
        {"name": "VOUT", "nodes": [["U1", "9"], ["U1", "6"],
                                   ["C2", "1"], ["C3", "1"], ["C4", "1"]]},
        {"name": "CC", "nodes": [["U1", "4"], ["R1", "1"], ["C5", "1"]]},
        {"name": "GND", "nodes": [["U1", "1"], ["U1", "5"], ["C1", "2"], ["C2", "2"],
                                  ["C3", "2"], ["C4", "2"], ["R1", "2"], ["C5", "2"]]},
    ],
}


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """SR-960: restore FOOTPRINT_CATALOG/DEFAULT_SYMBOL_FOR_FOOTPRINT["RWL0009A"]
    once this module's tests are done — ``_register()`` below has no teardown
    of its own."""
    with seeded_footprints("RWL0009A"):
        yield


def _register():
    if "RWL0009A" in pcb_writer.FOOTPRINT_CATALOG:
        return
    entry, warns = footprint_to_catalog_entry(parse_kicad_mod(_FOOTPRINT))
    assert not warns, warns
    pcb_writer.FOOTPRINT_CATALOG["RWL0009A"] = entry
    pcb_writer.DEFAULT_SYMBOL_FOR_FOOTPRINT.setdefault(
        "RWL0009A", "Connector_Generic:Conn_01x09")


def _classes(pro_path):
    ns = json.loads(Path(pro_path).read_text())["net_settings"]
    cls = {c["name"]: c["track_width"] for c in ns["classes"]}
    pat = {p["pattern"]: p["netclass"] for p in ns["netclass_patterns"]}
    return cls, pat


# --- schema + compiler -----------------------------------------------------


def test_widenet_schema_parses_width_mm():
    w = WideNet.from_dict({"net_role": "SW", "width_mm": 0.45, "min_vias": 2})
    assert w.width_mm == 0.45 and w.min_vias == 2
    assert WideNet.from_dict({"net_role": "VOUT"}).width_mm is None


def test_compiler_resolves_recipe_widths():
    _register()
    comp = compile_recipes(pcb_writer.parse_spec(_SPEC, strict=True), ["tps61235"])
    assert comp.width_overrides == {"SW": 0.4, "VOUT": 0.6}


# --- emitted .kicad_pro net classes ----------------------------------------


def test_recipe_emits_wide_net_classes(tmp_path):
    _register()
    res = build_project(_SPEC, tmp_path / "wide", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"],
                        schematic=False)   # board only: it keeps the spec's net names
    cls, pat = _classes(res["files"]["pro"])
    assert cls.get("Wide_SW") == 0.4 and cls.get("Wide_VOUT") == 0.6
    # the wide pattern replaces the net's prior class assignment (one match each)
    assert pat["SW"] == "Wide_SW" and pat["VOUT"] == "Wide_VOUT"
    assert "VOUT" not in {k: v for k, v in pat.items() if v == "Power"}


def test_default_wide_width_when_unspecified(tmp_path):
    """A wide_net without an explicit width gets the wide default (2× the fab
    default track = 0.4 mm here), never below the fab floor."""
    _register()
    rec = replace(library_recipe("tps61235"),
                  wide_nets=[WideNet(net_role="SW")])   # no width_mm
    res = build_project(_SPEC, tmp_path / "def", project_name="tps61235",
                        place_board=True, layout_recipes=[rec], schematic=False)
    cls, _ = _classes(res["files"]["pro"])
    assert cls.get("Wide_SW") == pytest.approx(0.4)     # 2 × 0.2 default track


def test_no_recipe_no_wide_classes(tmp_path):
    """Default-off: without layout_recipes the project has no Wide_* classes."""
    _register()
    res = build_project(_SPEC, tmp_path / "plain", project_name="tps61235",
                        place_board=True, schematic=False)
    cls, _ = _classes(res["files"]["pro"])
    assert not any(n.startswith("Wide_") for n in cls)


# --- #617: a stamped escape never shorts the board --------------------------


def _segments(pcb, net):
    from kicad_mcp.analysis.pdn import _parse_pcb
    board = _parse_pcb(pcb)
    nid = {v: k for k, v in board["net_names"].items()}.get(net)
    return [t for t in board["tracks"] if t.net_id == nid]


def _drc_errors(pcb, tmp_path):
    from kicad_mcp.cli import KiCadCli
    rep = KiCadCli().drc(pcb, report_path=tmp_path / f"{pcb.stem}.drc.json",
                         schematic_parity=False).report
    return [(v["type"], [i["description"] for i in v["items"]])
            for v in rep["violations"] if v["severity"] == "error"]


def test_the_emitted_board_has_no_error_from_a_stamped_escape(tmp_path):
    """No router: the escapes are ``(type fix)``, so what is stamped is shipped.

    SW's only straight way to L1 crosses U1's VOUT pad. It was stamped there, a
    short on the board before any router ran; it is refused now, and VOUT's run
    moves off the SW bar it was 0.04 mm from."""
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    _register()
    res = build_project(_SPEC, tmp_path / "b", project_name="tps61235",
                        place_board=True, layout_recipes=["tps61235"],
                        wide_net_escapes=True, schematic=False)
    pcb = Path(res["files"]["pcb"])
    rep = res["layout_recipes"]
    assert rep["wide_net_escapes_stamped"] == 1
    assert rep["wide_net_escapes_refused"] == [
        {"net": "SW", "blocked_by": "U1 pad 9 [VOUT]"}]
    assert _segments(pcb, "SW") == []
    assert {t.width_mm for t in _segments(pcb, "VOUT")} == {0.6}
    assert _drc_errors(pcb, tmp_path) == []


# --- end-to-end: routed traces are wider + lower-resistance -----------------


@pytest.mark.freerouting
def test_wide_traces_route_wider_and_lower_resistance(tmp_path):
    """The router's own VOUT copper is wide, and the rail's resistance drops.

    No VOUT or SW pour here: with them the pours carry both nets and Freerouting
    draws neither. Until #617 this test read the stamped escapes alone, and SW's
    was the one through U1's VOUT pad."""
    from kicad_mcp.analysis.pdn import analyze_pdn
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute

    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")
    _register()

    recipe = library_recipe("tps61235")
    wide = replace(recipe, pours=[p for p in recipe.pours if p.net_role == "PGND"],
                   wide_nets=[replace(w, inner_layer=False, min_vias=0)
                              for w in recipe.wide_nets])
    # "narrow" = the same recipe with the wide nets kept at the 0.2 mm default
    narrow = replace(wide, wide_nets=[replace(w, width_mm=0.2)
                                      for w in wide.wide_nets])

    def route(tag, recipe):
        b = build_project(_SPEC, tmp_path / tag, project_name="tps61235",
                          place_board=True, layout_recipes=[recipe],
                          wide_net_escapes=True, schematic=False)
        src = Path(b["files"]["pcb"])
        out = tmp_path / tag / "routed.kicad_pcb"
        shutil.copy(src.with_suffix(".kicad_pro"), out.with_suffix(".kicad_pro"))
        r = autoroute(src, be, options={"passes": 10}, out_pcb=out, timeout_s=400)
        assert r.get("ok"), r
        assert _drc_errors(out, tmp_path / tag) == []
        ends = {(t.start, t.end) for t in _segments(src, "VOUT")}
        drawn = [t for t in _segments(out, "VOUT")
                 if (t.start, t.end) not in ends and (t.end, t.start) not in ends]
        return out, drawn

    def milliohms(pcb, sink):
        res = analyze_pdn(pcb, {"net": "VOUT", "source": {"ref": "U1", "pad": "9"},
                                "sinks": [{"ref": sink, "pad": "1", "current_a": 1.0}]})
        return res["worst"]["voltage_drop_mv"]     # at 1 A, mV are milliohms

    (wide_pcb, wide_vout), (narrow_pcb, narrow_vout) = (
        route("wide", wide), route("narrow", narrow))
    assert max(t.width_mm for t in wide_vout) == pytest.approx(0.6)
    assert max(t.width_mm for t in narrow_vout) == pytest.approx(0.2)
    for cap in ("C3", "C4"):
        got = milliohms(wide_pcb, cap), milliohms(narrow_pcb, cap)
        print(cap, got)
        assert got[0] < got[1], (cap, got)
