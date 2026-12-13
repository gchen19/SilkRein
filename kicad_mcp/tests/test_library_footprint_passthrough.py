"""SR-320 milestone 2: KiCad library-footprint pass-through in the PCB emitter.

A ``PartSpec.footprint`` of the form ``Lib:Footprint`` resolves the real
``.kicad_mod`` from KiCad's shipped ``*.pretty`` dirs and is emitted
verbatim-equivalent: the lib-qualified name, real pad names, through-hole
drills, silk/courtyard/fab graphics, and the ``(model …)`` 3D reference are all
preserved. Nets bind by pad NAME.

Skips cleanly when the referenced KiCad footprints aren't installed.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb
from kicad_mcp.authoring import library_footprint as lf
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli


DIP8 = "Package_DIP:DIP-8_W7.62mm"
HDR4 = "Connector_PinHeader_2.54mm:PinHeader_1x04_P2.54mm_Vertical"
MSOP8 = "Package_SO:MSOP-8_3x3mm_P0.65mm"


def _installed(fp_id: str) -> bool:
    path, _ = lf.resolve_library_footprint_path(fp_id)
    return path is not None


requires_dip8 = pytest.mark.skipif(not _installed(DIP8), reason="KiCad Package_DIP not installed")
requires_hdr4 = pytest.mark.skipif(not _installed(HDR4), reason="KiCad PinHeader lib not installed")
requires_msop8 = pytest.mark.skipif(not _installed(MSOP8), reason="KiCad Package_SO not installed")


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


@pytest.fixture(autouse=True)
def _restore_catalog():
    """Drop library entries this test registered so the module-global
    FOOTPRINT_CATALOG stays pristine for order-independent runs."""
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    before = set(FOOTPRINT_CATALOG)
    yield
    for k in list(FOOTPRINT_CATALOG):
        if k not in before:
            del FOOTPRINT_CATALOG[k]


def test_is_library_footprint_id():
    assert lf.is_library_footprint_id("Package_SO:MSOP-8_3x3mm_P0.65mm")
    assert not lf.is_library_footprint_id("0603")
    assert not lf.is_library_footprint_id("SOIC-8")


def test_non_strict_tolerates_unresolvable_library_id():
    """A schematic round-trip (strict=False) may reference external library
    footprints not installed here; parse_spec must NOT raise (sch emission needs
    no land geometry). Regression guard for the solar_charger rebuild path."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    spec = {
        "parts": [{"ref": "U1", "value": "x", "symbol": "Device:R",
                   "footprint": "No_Such_Lib:Nonexistent_XYZ"}],
        "nets": [{"name": "N", "nodes": [["U1", "1"]]}],
    }
    # strict=False: tolerated (no raise); strict=True: raises FootprintResolutionError.
    circuit = parse_spec(spec, strict=False)
    assert circuit.parts[0].footprint == "No_Such_Lib:Nonexistent_XYZ"
    with pytest.raises(lf.FootprintResolutionError):
        parse_spec(spec, strict=True)


@requires_hdr4
def test_parse_spec_registers_library_id_on_demand():
    """Issue SR-416 repro (b): a full ``Lib:Footprint`` id parses strict with NO
    manual ``register_library_footprint()`` call — parse_spec resolves and
    registers it on the catalog miss (build_project runs in the MCP server
    process, so pre-registration is impossible there). The key is evicted
    first and the original entry restored after, so the result is the same
    whatever earlier tests registered (SR-409 order-independence)."""
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG, parse_spec
    saved = FOOTPRINT_CATALOG.pop(HDR4, None)
    try:
        assert HDR4 not in FOOTPRINT_CATALOG
        circuit = parse_spec({
            "parts": [{"ref": "J1", "value": "conn", "footprint": HDR4}],
            "nets": [{"name": "N", "nodes": [["J1", "1"]]}],
        }, strict=True)
        assert circuit.parts[0].footprint == HDR4
        entry = FOOTPRINT_CATALOG[HDR4]
        assert entry["library_fp_id"] == HDR4
        assert len(entry["pads"]) == 4
    finally:
        FOOTPRINT_CATALOG.pop(HDR4, None)
        if saved is not None:
            FOOTPRINT_CATALOG[HDR4] = saved


def test_resolution_miss_raises_clear_error():
    with pytest.raises(lf.FootprintResolutionError) as ei:
        lf.register_library_footprint("No_Such_Lib:Nonexistent_Footprint_XYZ")
    msg = str(ei.value)
    assert "could not resolve" in msg
    assert "No_Such_Lib:Nonexistent_Footprint_XYZ" in msg
    # The tried paths are surfaced (or the "no roots" note).
    assert "Tried" in msg


@requires_dip8
def test_dip8_thru_hole_verbatim(tmp_path: Path):
    spec = {
        "parts": [{"ref": "U1", "value": "NE555P", "footprint": DIP8, "at_mm": [100, 60]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"]]},
        ],
    }
    out = tmp_path / "dip.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()
    # Lib-qualified footprint name emitted verbatim.
    assert f'(footprint "{DIP8}"' in text
    # Real through-hole lands with drills.
    assert "thru_hole" in text
    assert text.count("(drill") >= 8
    # 3D model ref carried through.
    assert "(model" in text
    # Reference designator was rewritten to the part ref.
    assert '"U1"' in text
    # Structurally valid.
    assert sexpr.load(out)[0].value() == "kicad_pcb"


@requires_dip8
def test_net_binds_by_pad_name(tmp_path: Path):
    spec = {
        "parts": [{"ref": "U1", "value": "NE555P", "footprint": DIP8, "at_mm": [100, 60]}],
        "nets": [
            {"name": "GND", "nodes": [["U1", "1"]]},
            {"name": "VCC", "nodes": [["U1", "8"]]},
            {"name": "OUT", "nodes": [["U1", "3"]]},
        ],
    }
    out = tmp_path / "dip.kicad_pcb"
    build_pcb(spec, out)
    root = sexpr.load(out)
    fp = sexpr.find_all(root, "footprint")[0]
    pad_by_name = {p[1]: p for p in sexpr.find_all(fp, "pad")}
    # Pad "1" carries GND, pad "8" VCC, pad "3" OUT — bound by NAME.
    def net_of(pad):
        n = sexpr.first(pad, "net")
        return n[2] if n is not None and len(n) >= 3 else None
    assert net_of(pad_by_name["1"]) == "GND"
    assert net_of(pad_by_name["8"]) == "VCC"
    assert net_of(pad_by_name["3"]) == "OUT"
    # An unconnected pad (e.g. "2") gets no net node → net 0.
    assert sexpr.first(pad_by_name["2"], "net") is None


@requires_hdr4
def test_pin_header_pitch_preserved(tmp_path: Path):
    """A 2.54 mm THT header emits real 2.54 mm-pitch through-hole pads (not an
    SOT-23 SMD stand-in) — the core SR-315 complaint."""
    spec = {
        "parts": [{"ref": "J1", "value": "Conn_01x04", "footprint": HDR4, "at_mm": [100, 60]}],
        "nets": [{"name": f"P{i}", "nodes": [["J1", str(i)]]} for i in range(1, 5)],
    }
    out = tmp_path / "hdr.kicad_pcb"
    build_pcb(spec, out)
    root = sexpr.load(out)
    fp = sexpr.find_all(root, "footprint")[0]
    pads = sexpr.find_all(fp, "pad")
    assert len(pads) == 4
    # Every pad is thru_hole with a drill.
    for p in pads:
        assert p[2].value() == "thru_hole"
        assert sexpr.first(p, "drill") is not None
    # Pitch: pad y-coordinates 2.54 mm apart.
    ys = sorted(sexpr.first(p, "at")[2] for p in pads)
    deltas = [round(ys[i + 1] - ys[i], 3) for i in range(len(ys) - 1)]
    assert all(d == 2.54 for d in deltas), deltas


@requires_dip8
def test_library_and_catalog_parts_coexist(cli: KiCadCli, tmp_path: Path):
    """A board mixing a library DIP-8 with a catalog 0603 builds + DRCs clean of
    actionable errors."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "NE555P", "footprint": DIP8, "at_mm": [100, 60]},
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [115, 60]},
        ],
        "nets": [
            {"name": "OUT", "nodes": [["U1", "3"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "1"], ["R1", "2"]]},
        ],
    }
    out = tmp_path / "mixed.kicad_pcb"
    build_pcb(spec, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    types = {v["type"] for v in (res.report.get("violations", []) or [])}
    _COSMETIC = {"lib_footprint_issues", "silk_over_copper"}
    assert not (types - _COSMETIC), f"actionable DRC violations: {sorted(types - _COSMETIC)}"


# --- SR-491 back-side emission ------------------------------------------------

R0402 = "Resistor_SMD:R_0402_1005Metric"
requires_r0402 = pytest.mark.skipif(
    not _installed(R0402), reason="KiCad Resistor_SMD lib not installed")

_FRONT_ONLY = {"F.Cu", "F.Mask", "F.Paste", "F.SilkS", "F.CrtYd", "F.Fab", "F.Adhes"}


def _fp_block(pcb_text: str, ref: str) -> list:
    """The parsed ``(footprint …)`` node whose Reference property is ``ref``."""
    root = sexpr.loads(pcb_text)
    for node in sexpr.find_all(root, "footprint"):
        for prop in sexpr.find_all(node, "property"):
            if len(prop) >= 3 and prop[1] == "Reference" and prop[2] == ref:
                return node
    raise AssertionError(f"no footprint with Reference {ref!r}")


def _layer_atoms(node: list) -> set[str]:
    """Every layer name mentioned anywhere under ``node``."""
    out: set[str] = set()
    for tag in ("layer", "layers"):
        for lyr in sexpr.find_all(node, tag):
            out.update(a for a in lyr[1:] if isinstance(a, str))
    return out


@requires_r0402
def test_back_side_library_footprint_lands_on_back_layers(tmp_path: Path):
    """SR-491 — a library footprint on ``B.Cu`` must carry its copper/mask/paste and
    graphics on the BACK layers, exactly like the catalog path already does.

    Before the fix the footprint said ``(layer "B.Cu")`` while every pad kept
    ``"F.Cu" "F.Mask" "F.Paste"``, so DRC saw a back part's copper on the front —
    silently shorting whatever sat above it on a two-sided board.
    """
    spec = {
        "parts": [
            # same footprint, same position, opposite sides
            {"ref": "R1", "value": "10k", "footprint": R0402, "at_mm": [100, 60]},
            {"ref": "R2", "value": "10k", "footprint": R0402, "at_mm": [100, 60],
             "layer": "B.Cu"},
            # catalog control: its back-side behaviour is the reference
            {"ref": "R3", "value": "10k", "footprint": "0402", "at_mm": [115, 60],
             "layer": "B.Cu"},
        ],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"], ["R2", "1"], ["R3", "1"]]},
            {"name": "B", "nodes": [["R1", "2"], ["R2", "2"], ["R3", "2"]]},
        ],
    }
    out = tmp_path / "back.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()

    front = _fp_block(text, "R1")
    back = _fp_block(text, "R2")
    catalog_back = _fp_block(text, "R3")

    # the front part is untouched
    assert sexpr.first(front, "layer")[1] == "F.Cu"
    front_pads = sexpr.find_all(front, "pad")
    assert front_pads
    for pad in front_pads:
        assert set(sexpr.first(pad, "layers")[1:]) == {"F.Cu", "F.Mask", "F.Paste"}

    # the back part carries BACK copper, and no front-only layer survives anywhere
    assert sexpr.first(back, "layer")[1] == "B.Cu"
    back_pads = sexpr.find_all(back, "pad")
    assert len(back_pads) == len(front_pads)
    for pad in back_pads:
        assert set(sexpr.first(pad, "layers")[1:]) == {"B.Cu", "B.Mask", "B.Paste"}
    leaked = _layer_atoms(back) & _FRONT_ONLY
    assert not leaked, f"front-only layers leaked onto a B.Cu part: {sorted(leaked)}"

    # ... and it agrees with the catalog path's pad layers
    for pad in sexpr.find_all(catalog_back, "pad"):
        assert set(sexpr.first(pad, "layers")[1:]) == {"B.Cu", "B.Mask", "B.Paste"}


@requires_r0402
def test_back_side_library_footprint_text_is_mirrored(tmp_path: Path):
    """SR-491 — back-layer text needs ``(justify mirror)``; KiCad reads it through
    the board and DRC otherwise raises ``nonmirrored_text_on_back_layer``."""
    spec = {
        "parts": [{"ref": "R1", "value": "10k", "footprint": R0402,
                   "at_mm": [100, 60], "layer": "B.Cu"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"]]},
                 {"name": "B", "nodes": [["R1", "2"]]}],
    }
    out = tmp_path / "text.kicad_pcb"
    build_pcb(spec, out)
    node = _fp_block(out.read_text(), "R1")

    checked = 0
    for tag in ("property", "fp_text"):
        for txt in sexpr.find_all(node, tag):
            layer = sexpr.first(txt, "layer")
            effects = sexpr.first(txt, "effects")
            if layer is None or effects is None:
                continue
            if not (isinstance(layer[1], str) and layer[1].startswith("B.")):
                continue
            justify = sexpr.first(effects, "justify")
            assert justify is not None, f"{tag} on {layer[1]} has no (justify …)"
            atoms = {sexpr._sym(a) or a for a in justify[1:]}
            assert "mirror" in atoms, f"{tag} on {layer[1]} not mirrored: {justify}"
            checked += 1
    assert checked, "no back-layer text found to check"


@requires_r0402
def test_back_side_library_footprint_no_false_short(cli: KiCadCli, tmp_path: Path):
    """SR-491 — two DIFFERENT-net library parts stacked on opposite sides must not
    report ``shorting_items``. This is the shape that made a back-mounted coin-cell
    holder short every top-side net."""
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": R0402, "at_mm": [100, 60]},
            {"ref": "R2", "value": "10k", "footprint": R0402, "at_mm": [100, 60],
             "layer": "B.Cu"},
        ],
        # deliberately DISJOINT nets, so any front/back copper collision shorts
        "nets": [
            {"name": "FRONT_A", "nodes": [["R1", "1"]]},
            {"name": "FRONT_B", "nodes": [["R1", "2"]]},
            {"name": "BACK_A", "nodes": [["R2", "1"]]},
            {"name": "BACK_B", "nodes": [["R2", "2"]]},
        ],
    }
    out = tmp_path / "noshort.kicad_pcb"
    build_pcb(spec, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    shorts = [v for v in (res.report.get("violations", []) or [])
              if v["type"] in ("shorting_items", "solder_mask_bridge")]
    assert not shorts, "\n".join(v.get("description", "") for v in shorts)
