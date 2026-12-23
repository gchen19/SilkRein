"""build_sch(engine='sch_gd') — kickoff #1 first slice (wire sch_gd into the
production authoring path).

Locks the emitter path:
  - byte-identical to run_on_spec + serialize_to_file for the emitter contract (the
    sch_gd pipeline IS the source of truth — build_sch just wires it in);
  - the full build_sch return contract is produced;
  - the unsupported cases are rejected loudly on the EXPLICIT path (CircuitSpec
    input, stock_library_root) and resolved to legacy on the "auto" default
    (SR-710) rather than silently emitting wrong output;
  - the ERC ground-truth gate (no_connect_connected / endpoint_off_grid == 0) holds
    on the emitted artifact;
  - SR-710: the DEFAULT engine is "auto" → sch_gd for dict-spec single-unit
    designs, legacy for CircuitSpec/multi-unit inputs; explicit ``engine=``
    callers are byte-identical to before and legacy stays selectable.

The wiring is locked by STRUCTURAL equivalence to run_on_spec + serialize_to_file
(same part instances, same net count, same symbol/wire/label population). The
historical note "byte-stability is an open prerequisite before sch_gd can be the
default" is RESOLVED: Phase 0a + SR-624 made the emit byte-stable and
tests/test_sch_gd_determinism.py gates it with PYTHONHASHSEED=random subprocess
pairs; the flip's remaining evidence lives on epic SR-710 (train, netlist both
frames + large tier, solar_charger, the 99/1 lex table, render sample).
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.sch_gd.glue import parse_spec

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_ALL = ["opamp_inverter", "crystal_load_caps", "signal_bus_crossing",
        "mcu_quad_decoupling"]


def _spec(name: str) -> dict:
    return json.loads((_FX / name / "spec.json").read_text())


@pytest.mark.parametrize("name", _ALL)
def test_build_sch_sch_gd_places_every_part(name, tmp_path):
    """Every spec part lands exactly once as a symbol instance, the sheet carries a
    lib_symbols block + the shared sheet_uuid, and power rails get power glyphs — i.e.
    the emitted artifact is a complete sch_gd sheet, not a partial one. (Asserted
    against the deterministic CIRCUIT, not a second run_on_spec call, which would
    re-introduce the routing nondeterminism documented above.)"""
    spec = _spec(name)
    out = tmp_path / f"{name}.kicad_sch"
    r = build_sch(spec, out, engine="sch_gd")
    txt = out.read_text()
    circuit = parse_spec(spec, strict=False)

    assert "(lib_symbols" in txt and r["sheet_uuid"] in txt
    for ref_name in sorted(p.ref for p in circuit.parts):
        assert txt.count(f'(reference "{ref_name}")') == 1, ref_name
    # at least one power glyph when the spec has a power rail (GND/VCC/…)
    from kicad_mcp.authoring.sch.power_symbols import power_symbol_for
    if any(power_symbol_for(n.name) for n in circuit.nets):
        assert "(lib_id \"power:" in txt or "lib_id \"power:" in txt


def test_build_sch_sch_gd_contract(tmp_path):
    """The full build_sch return contract is produced; the lock is written; the
    sheet_uuid is embedded in the file."""
    spec = _spec("opamp_inverter")
    out = tmp_path / "opamp.kicad_sch"
    r = build_sch(spec, out, engine="sch_gd")
    assert r["ok"] is True
    assert r["engine"] == "sch_gd"
    assert r["path"] == str(out)
    circuit = parse_spec(spec, strict=False)
    assert r["part_count"] == len(circuit.parts)
    assert r["net_count"] == len(circuit.nets)
    assert r["placed_refs"] == sorted(p.ref for p in circuit.parts)
    assert r["preserved_refs"] == []          # this slice re-places (no pin honouring)
    assert r["bytes"] == out.stat().st_size
    assert Path(r["lock_path"]).exists()
    assert r["sheet_uuid"] in out.read_text()


def test_build_sch_sch_gd_rejects_circuitspec(tmp_path):
    """A CircuitSpec carries no _lib_symbols to forward to run_on_spec → rejected."""
    circuit = parse_spec(_spec("opamp_inverter"), strict=False)
    with pytest.raises(ValueError, match="dict spec"):
        build_sch(circuit, tmp_path / "x.kicad_sch", engine="sch_gd")


def test_build_sch_sch_gd_rejects_stock_library_root(tmp_path):
    """stock_library_root is unsupported by the preloaded-only sch_gd catalog."""
    with pytest.raises(ValueError, match="stock_library_root"):
        build_sch(_spec("opamp_inverter"), tmp_path / "x.kicad_sch",
                  engine="sch_gd", stock_library_root="/tmp/whatever")


def test_build_sch_unknown_engine_raises(tmp_path):
    with pytest.raises(ValueError, match="unknown engine"):
        build_sch(_spec("opamp_inverter"), tmp_path / "x.kicad_sch", engine="bogus")


def test_build_sch_default_is_sch_gd_for_dict_specs(tmp_path):
    """SR-710: the default engine is 'auto', which resolves to sch_gd for a
    dict-spec single-unit design — the flip the epic's six criteria gate."""
    spec = _spec("opamp_inverter")
    (tmp_path / "a").mkdir()
    (tmp_path / "b").mkdir()
    out = tmp_path / "a" / "opamp.kicad_sch"
    r = build_sch(spec, out)
    assert r["ok"] is True
    assert r["engine"] == "sch_gd"
    assert out.exists() and out.stat().st_size > 0
    # byte-identity with the explicit-engine call (auto is resolution, not a
    # third pipeline). Same stem — the sheet UUID derives from it.
    out2 = tmp_path / "b" / "opamp.kicad_sch"
    build_sch(_spec("opamp_inverter"), out2, engine="sch_gd")
    assert out.read_text() == out2.read_text()


def test_build_sch_refuses_a_circuitspec(tmp_path):
    """SR-1768: build_sch's own "auto" resolver used to fall back to the legacy writer for a
    CircuitSpec; that writer is gone (SR-1732), so it refuses and says why."""
    out = tmp_path / "opamp.kicad_sch"
    with pytest.raises(ValueError, match="requires the JSON dict spec"):
        build_sch(parse_spec(_spec("opamp_inverter"), strict=False), out)
    assert not out.exists()


def test_build_sch_legacy_engine_is_gone(tmp_path):
    """SR-1732: engine='legacy' raises with the replacement instead of emitting."""
    out = tmp_path / "opamp_legacy.kicad_sch"
    with pytest.raises(ValueError, match="removed"):
        build_sch(_spec("opamp_inverter"), out, engine="legacy")
    assert not out.exists()


# ---------------------------------------------------------------------------
# build_project(engine="sch_gd") — slice 2 (the main MCP authoring tool)
# ---------------------------------------------------------------------------

def test_build_project_sch_gd_emits_linked_bundle(tmp_path):
    """The single-sheet path emits a .pro + .kicad_sch + .pcb + lock bundle with the
    schematic produced by the sch_gd pipeline; the .pro and .sch share the sheet UUID;
    the post-emit lethal scans run on the sch_gd output (and are clean on opamp)."""
    spec = _spec("opamp_inverter")
    r = build_project(spec, tmp_path, project_name="opamp", engine="sch_gd")
    assert r["ok"] is True
    files = r["files"]
    sch_txt = Path(files["sch"]).read_text()
    pro_txt = Path(files["pro"]).read_text()
    assert r["sheet_uuid"] in sch_txt and r["sheet_uuid"] in pro_txt   # pro<->sch linked
    assert Path(files["pcb"]).exists() and Path(files["lock"]).exists()
    assert r["preserved_refs"] == []
    assert sorted(r["placed_refs"]) == sorted(p.ref for p in parse_spec(spec, strict=False).parts)
    # post-emit scans present + clean (sch_gd output is lethal-free on opamp)
    assert r["lethal_wire_on_pin"] == []
    assert r["lethal_visual_short"]["total"] == 0
    assert r["lethal_wire_on_body"]["total"] == 0


def test_build_project_default_is_sch_gd(tmp_path):
    """SR-710: build_project's default engine is 'auto' → sch_gd for a dict spec whose sheet
    is searched (#366 draws a small one by rule);
    the result reports the resolved engine and the emitted sheet is
    byte-identical to the explicit engine='sch_gd' call."""
    r = build_project(_spec("opamp_inverter"), tmp_path / "d",
                      project_name="opamp", sheet_layout="search")
    assert r["ok"] is True
    assert r["engine"] == "sch_gd"
    r2 = build_project(_spec("opamp_inverter"), tmp_path / "e",
                       project_name="opamp", engine="sch_gd")
    assert (Path(r["files"]["sch"]).read_text()
            == Path(r2["files"]["sch"]).read_text())


def test_build_project_sch_gd_rejects_circuitspec(tmp_path):
    circuit = parse_spec(_spec("opamp_inverter"), strict=False)
    with pytest.raises(ValueError, match="dict spec"):
        build_project(circuit, tmp_path, project_name="x", engine="sch_gd")


def test_build_project_unknown_engine_raises(tmp_path):
    with pytest.raises(ValueError, match="unknown engine"):
        build_project(_spec("opamp_inverter"), tmp_path, project_name="x", engine="bogus")


_HIER_SPEC = {
    "parts": [
        {"ref": "U1", "value": "A", "symbol": "Connector_Generic:Conn_01x02",
         "footprint": "SOIC-8", "sheet": "a"},
        {"ref": "U2", "value": "B", "symbol": "Connector_Generic:Conn_01x02",
         "footprint": "SOIC-8", "sheet": "b"},
    ],
    "nets": [
        {"name": "SIG", "nodes": [["U1", "1"], ["U2", "1"]]},
        {"name": "GND", "nodes": [["U1", "2"], ["U2", "2"]]},
    ],
}


def test_build_project_sch_gd_hierarchical_emits_every_sheet(tmp_path):
    """SR-706: a multi-sheet design now EMITS under sch_gd (it used to raise).

    Routed through ``build_multi_sheet_project`` one sub-sheet at a time, so the
    root sheet / port / flag-election machinery is the legacy one and only the
    sub-sheet emitter changes.
    """
    res = build_project(_HIER_SPEC, tmp_path, project_name="x", engine="sch_gd")
    assert res["ok"]
    names = {p.name for p in tmp_path.glob("*.kicad_sch")}
    assert names == {"x.kicad_sch", "a.kicad_sch", "b.kicad_sch"}, names


@pytest.mark.parametrize("name", _ALL)
def test_build_sch_sch_gd_erc_gated_kinds_zero(name, tmp_path):
    """KiCad ground-truth: the emitted artifact carries no no_connect_connected /
    endpoint_off_grid ERC violation (mirrors test_corpus_erc, now via build_sch)."""
    import shutil
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not available")
    from kicad_mcp.cli import KiCadCli
    spec = _spec(name)
    out = tmp_path / f"{name}.kicad_sch"
    build_sch(spec, out, engine="sch_gd")
    rep = KiCadCli().erc(out, tmp_path / f"{name}.erc.json").report or {}
    kinds = [v.get("type") for sh in rep.get("sheets", []) for v in sh.get("violations", [])]
    gated = {k: kinds.count(k) for k in ("no_connect_connected", "endpoint_off_grid") if k in kinds}
    assert not gated, f"{name}: gated ERC violations {gated} (all: {sorted(set(kinds))})"
