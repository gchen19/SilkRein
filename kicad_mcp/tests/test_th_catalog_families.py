"""SR-315 milestone 4: through-hole catalog families as aliases.

The TH families (DIP-N, PinHeader_1xN/2xN, ScrewTerminal_1xN, Potentiometer_3386,
axial R / radial C) are implemented as ALIASES that map a friendly parametric
key to a real KiCad ``Lib:Footprint`` id, resolved through the milestone-2
pass-through — no hand-rolled geometry. A spec can reference e.g. ``DIP-8`` or
``PinHeader_1x04`` directly and get correct drilled lands.

Skips cleanly when the referenced KiCad libraries aren't installed.
"""
from __future__ import annotations

import contextlib
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb, build_project
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(autouse=True)
def _restore_catalog():
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


def _installed(alias: str) -> bool:
    lib_id = lf.resolve_th_alias(alias)
    if lib_id is None:
        return False
    return lf.resolve_library_footprint_path(lib_id)[0] is not None


# --- alias resolution (pure, no KiCad needed) ------------------------------


@pytest.mark.parametrize("alias,expected", [
    ("DIP-8", "Package_DIP:DIP-8_W7.62mm"),
    ("DIP-14", "Package_DIP:DIP-14_W7.62mm"),
    ("PinHeader_1x04", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"),
    ("PinHeader_1x4", "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"),
    ("PinHeader_2x05", "Connector_PinHeader_2.54mm:PinHeader_2x05_P2.54mm_Vertical"),
    ("ScrewTerminal_1x02",
     "TerminalBlock_Phoenix:TerminalBlock_Phoenix_MKDS-1,5-2-5.08_1x02_P5.08mm_Horizontal"),
    ("Potentiometer_3386", "Potentiometer_THT:Potentiometer_Bourns_3386P_Vertical"),
    ("R_Axial_THT", "Resistor_THT:R_Axial_DIN0207_L6.3mm_D2.5mm_P7.62mm_Horizontal"),
    ("C_Radial_THT", "Capacitor_THT:CP_Radial_D5.0mm_P2.50mm"),
    ("C_Disc_THT", "Capacitor_THT:C_Disc_D5.0mm_W2.5mm_P5.00mm"),
])
def test_alias_resolution(alias, expected):
    assert lf.resolve_th_alias(alias) == expected
    assert lf.is_th_catalog_alias(alias)


def test_non_alias_returns_none():
    assert lf.resolve_th_alias("0603") is None
    assert lf.resolve_th_alias("SOIC-8") is None
    assert not lf.is_th_catalog_alias("QFN-32")


# --- alias emission (needs KiCad libraries) --------------------------------


@pytest.mark.skipif(not _installed("DIP-8"), reason="Package_DIP not installed")
def test_dip8_alias_emits_real_footprint(tmp_path: Path):
    spec = {
        "parts": [{"ref": "U1", "value": "NE555P", "footprint": "DIP-8", "at_mm": [100, 60]}],
        "nets": [{"name": "GND", "nodes": [["U1", "1"]]},
                 {"name": "VCC", "nodes": [["U1", "8"]]}],
    }
    out = tmp_path / "dip.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()
    # The emitted footprint carries the REAL lib-qualified name, not "DIP-8".
    assert '(footprint "Package_DIP:DIP-8_W7.62mm"' in text
    assert "thru_hole" in text
    assert text.count("(drill") >= 8


@pytest.mark.skipif(not _installed("PinHeader_1x04"), reason="PinHeader lib not installed")
def test_pinheader_alias_pitch(tmp_path: Path):
    spec = {
        "parts": [{"ref": "J1", "value": "Conn", "footprint": "PinHeader_1x04", "at_mm": [100, 60]}],
        "nets": [{"name": f"P{i}", "nodes": [["J1", str(i)]]} for i in range(1, 5)],
    }
    out = tmp_path / "hdr.kicad_pcb"
    build_pcb(spec, out)
    root = sexpr.load(out)
    fp = sexpr.find_all(root, "footprint")[0]
    pads = sexpr.find_all(fp, "pad")
    assert len(pads) == 4
    for p in pads:
        assert p[2].value() == "thru_hole"
    ys = sorted(sexpr.first(p, "at")[2] for p in pads)
    assert all(round(ys[i + 1] - ys[i], 3) == 2.54 for i in range(3))


@pytest.mark.skipif(not _installed("Potentiometer_3386"), reason="Potentiometer_THT not installed")
def test_potentiometer_3lead(tmp_path: Path):
    spec = {
        "parts": [{"ref": "RV1", "value": "100k", "footprint": "Potentiometer_3386", "at_mm": [100, 60]}],
        "nets": [{"name": "A", "nodes": [["RV1", "1"]]},
                 {"name": "W", "nodes": [["RV1", "2"]]},
                 {"name": "B", "nodes": [["RV1", "3"]]}],
    }
    out = tmp_path / "pot.kicad_pcb"
    build_pcb(spec, out)
    root = sexpr.load(out)
    fp = sexpr.find_all(root, "footprint")[0]
    pads = sexpr.find_all(fp, "pad")
    # 3 numbered wiper/end pads, all through-hole.
    assert len([p for p in pads if p[1] in ("1", "2", "3")]) == 3


def test_unknown_alias_raises(tmp_path: Path):
    """A friendly-looking but non-installed size raises FootprintResolutionError
    (milestone 5 — no silent substitution). DIP-9999 has no KiCad footprint."""
    spec = {
        "parts": [{"ref": "U1", "value": "x", "footprint": "DIP-9999", "at_mm": [100, 60]}],
        "nets": [{"name": "N", "nodes": [["U1", "1"]]}],
    }
    with pytest.raises(lf.FootprintResolutionError):
        build_pcb(spec, tmp_path / "bad.kicad_pcb")


# --- SR-416: on-demand registration from the MCP surface ---------------------
#
# ``parse_spec`` / ``build_project`` must resolve + register a TH alias (or a
# ``Lib:Footprint`` id) on a catalog miss WITHOUT any prior in-process
# ``register_th_alias()`` / ``register_library_footprint()`` call —
# ``build_project`` runs inside the MCP server process, where an agent has no
# way to pre-register. Each test below first EVICTS the key under test and
# restores the original entry afterwards, so the guarantee is exercised
# regardless of what earlier tests registered and test execution order can
# never change results (the SR-409 order-dependence constraint on the
# process-global ``FOOTPRINT_CATALOG``).


@contextlib.contextmanager
def _evicted(*keys: str):
    """Pop ``keys`` from FOOTPRINT_CATALOG; on exit drop anything the test
    (re-)registered under them and restore the original entries verbatim."""
    saved = {k: FOOTPRINT_CATALOG.pop(k) for k in keys if k in FOOTPRINT_CATALOG}
    try:
        yield
    finally:
        for k in keys:
            FOOTPRINT_CATALOG.pop(k, None)
        FOOTPRINT_CATALOG.update(saved)


@pytest.mark.skipif(not _installed("PinHeader_1x3"), reason="PinHeader lib not installed")
def test_parse_spec_registers_th_alias_on_demand():
    """Issue SR-416 repro (a): a bare TH alias in a spec parses strict with NO
    manual pre-registration — parse_spec registers it on the catalog miss."""
    with _evicted("PinHeader_1x3"):
        assert "PinHeader_1x3" not in FOOTPRINT_CATALOG
        circuit = parse_spec({
            "parts": [{"ref": "J1", "value": "conn", "footprint": "PinHeader_1x3"}],
            "nets": [{"name": "N", "nodes": [["J1", "1"]]}],
        }, strict=True)
        assert circuit.parts[0].footprint == "PinHeader_1x3"
        # Registered under the friendly key, resolved to the real lib id
        # (content-keyed: the entry is rebuilt from the installed .kicad_mod,
        # so re-registration is deterministic).
        assert FOOTPRINT_CATALOG["PinHeader_1x3"]["library_fp_id"] == (
            "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical")


def test_parse_spec_unknown_footprint_still_raises_helpfully():
    """Issue SR-416 repro (c): a genuinely-unknown name (not a catalog key, not a
    TH alias, not a ``Lib:Footprint`` id) still raises the helpful ValueError
    carrying the known-catalog listing — on-demand registration must not
    swallow or garble the miss."""
    with pytest.raises(ValueError) as ei:
        parse_spec({
            "parts": [{"ref": "U1", "value": "x",
                       "footprint": "TotallyBogusFootprint"}],
            "nets": [],
        }, strict=True)
    msg = str(ei.value)
    assert "not in catalog" in msg
    assert "Catalog keys" in msg
    assert "'0603'" in msg  # the known-catalog list is actually spelled out
    # The failed lookup must not pollute the process-global catalog.
    assert "TotallyBogusFootprint" not in FOOTPRINT_CATALOG


@pytest.mark.skipif(not _installed("PinHeader_1x3"), reason="PinHeader lib not installed")
@pytest.mark.parametrize("engine", ["sch_gd"])   # legacy removed, SR-1732
def test_build_project_th_no_preregistration(tmp_path: Path, engine: str):
    """Issue SR-416 end-to-end: build_project (the MCP surface) with a bare TH
    alias AND a full ``Lib:Footprint`` id, no pre-registration — the exact call
    shape from the issue, including ``engine="sch_gd"``. The emitted board
    carries real drilled through-hole lands under the lib-qualified names."""
    lib_id = "Connector_PinHeader_2.54mm:PinHeader_1x03_P2.54mm_Vertical"
    with _evicted("PinHeader_1x3", lib_id):
        spec = {
            "name": "th_mcp",
            "parts": [
                {"ref": "J1", "value": "conn", "footprint": "PinHeader_1x3",
                 "symbol": "Connector_Generic:Conn_01x03"},
                {"ref": "J2", "value": "conn", "footprint": lib_id,
                 "symbol": "Connector_Generic:Conn_01x03"},
            ],
            "nets": [
                {"name": "GND", "nodes": [["J1", "1"], ["J2", "1"]]},
                {"name": "VCC", "nodes": [["J1", "2"], ["J2", "2"]]},
                {"name": "SIG", "nodes": [["J1", "3"], ["J2", "3"]]},
            ],
        }
        out = tmp_path / engine
        build_project(spec, out, project_name="th_mcp", engine=engine)
        text = (out / "th_mcp.kicad_pcb").read_text()
        # Both parts emit the REAL lib-qualified footprint (alias resolved).
        assert text.count(f'(footprint "{lib_id}"') == 2
        assert text.count("thru_hole") >= 6
        assert text.count("(drill") >= 6


@pytest.mark.skipif(
    not (_installed("DIP-8") and _installed("PinHeader_1x04")
         and _installed("R_Axial_THT") and _installed("C_Radial_THT")),
    reason="KiCad TH libraries not fully installed",
)
def test_mixed_th_families_board_drc(cli: KiCadCli, tmp_path: Path):
    """A board mixing DIP-8, a header, an axial resistor and a radial cap (all
    via aliases) builds + DRCs clean of actionable errors."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "NE555P", "footprint": "DIP-8", "at_mm": [100, 60]},
            {"ref": "J1", "value": "Out", "footprint": "PinHeader_1x04", "at_mm": [120, 60]},
            {"ref": "R1", "value": "10k", "footprint": "R_Axial_THT", "at_mm": [100, 75]},
            {"ref": "C1", "value": "10uF", "footprint": "C_Radial_THT", "at_mm": [112, 75]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "8"], ["J1", "1"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["J1", "4"], ["C1", "2"], ["R1", "2"]]},
            {"name": "OUT", "nodes": [["U1", "3"], ["J1", "2"], ["R1", "1"]]},
        ],
    }
    out = tmp_path / "mixed.kicad_pcb"
    build_pcb(spec, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    _COSMETIC = {"lib_footprint_issues", "silk_over_copper"}
    assert not (types - _COSMETIC), f"actionable DRC: {sorted(types - _COSMETIC)}"
