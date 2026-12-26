"""Phase 4a: JSON circuit spec → .kicad_pcb pipeline tests.

Validates:
  * describe_circuit surfaces floating and conflicting pads cleanly.
  * build_pcb emits deterministic, DRC-runnable files.
  * Emitted files parse with sexpdata (structural sanity).
  * kicad-cli pcb drc accepts the file and produces exactly the expected
    unconnected-net report.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.authoring import build_pcb, describe_circuit, parse_spec
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG, STATIC_FOOTPRINT_FAMILIES,
)
from kicad_mcp import sexpr
from kicad_mcp.cli import KiCadCli


@pytest.fixture(scope="module")
def cli() -> KiCadCli:
    return KiCadCli()


VOLTAGE_DIVIDER = {
    "parts": [
        {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
        {"ref": "R2", "value": "10k", "footprint": "0603", "at_mm": [100, 52]},
    ],
    "nets": [
        {"name": "VIN",  "nodes": [["R1", "1"]]},
        {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND",  "nodes": [["R2", "2"]]},
    ],
}


# --- spec validation ---

def test_parse_spec_voltage_divider():
    circuit = parse_spec(VOLTAGE_DIVIDER)
    assert len(circuit.parts) == 2
    assert len(circuit.nets) == 3
    assert circuit.parts[0].ref == "R1"
    assert circuit.nets[1].nodes == [("R1", "2"), ("R2", "1")]


def test_parse_spec_rejects_duplicate_ref():
    bad = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R1", "value": "2k", "footprint": "0603"},
        ],
        "nets": [],
    }
    with pytest.raises(ValueError, match="duplicate reference"):
        parse_spec(bad)


def test_parse_spec_rejects_unknown_footprint():
    bad = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0303"}],
        "nets": [],
    }
    with pytest.raises(ValueError, match="not in catalog"):
        parse_spec(bad)


def test_parse_spec_rejects_unknown_ref_in_net():
    bad = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "X", "nodes": [["R42", "1"]]}],
    }
    with pytest.raises(ValueError, match="unknown part"):
        parse_spec(bad)


def test_parse_spec_rejects_pad_on_two_nets():
    """SR-582: one physical pad on two different nets is a short — refuse at
    parse time, naming the offending pad and both competing nets."""
    bad = {
        "parts": [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
            {"ref": "R2", "value": "1k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"], ["R2", "1"]]},
            {"name": "B", "nodes": [["R1", "1"], ["R2", "2"]]},  # R1.1 again
        ],
    }
    with pytest.raises(ValueError, match=r"R1\.1.*'A'.*'B'"):
        parse_spec(bad)
    # The check is a spec-integrity check, not a footprint check — it must
    # fire in the strict=False (sch round-trip / sch_gd) frame too.
    with pytest.raises(ValueError, match=r"R1\.1"):
        parse_spec(bad, strict=False)
    # Advisory opt-out (describe_circuit's frame) still parses.
    circuit = parse_spec(bad, allow_pad_conflicts=True)
    assert len(circuit.nets) == 2


def test_parse_spec_tolerates_repeated_node_within_one_net():
    """A pad listed twice in the SAME net is redundant, not a short."""
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"], ["R1", "1"]]}],
    }
    circuit = parse_spec(spec)
    assert circuit.nets[0].name == "A"


def test_describe_circuit_catches_floating_pad():
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": "A", "nodes": [["R1", "1"]]}],  # R1.2 unconnected
    }
    desc = describe_circuit(spec)
    assert desc["ok"]
    assert {"ref": "R1", "pad": "2"} in desc["floating_pads"]


def test_describe_circuit_catches_conflict():
    spec = {
        "parts": [{"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [
            {"name": "A", "nodes": [["R1", "1"]]},
            {"name": "B", "nodes": [["R1", "1"]]},  # same pad on two nets
        ],
    }
    desc = describe_circuit(spec)
    assert len(desc["conflicting_pads"]) == 1
    assert desc["conflicting_pads"][0]["nets"] == ["A", "B"]


# --- build_pcb ---


def test_build_pcb_writes_file(tmp_path: Path):
    out = tmp_path / "div.kicad_pcb"
    res = build_pcb(VOLTAGE_DIVIDER, out)
    assert res["ok"]
    assert res["part_count"] == 2 and res["net_count"] == 3
    assert out.exists() and out.stat().st_size > 500


def test_build_pcb_is_deterministic(tmp_path: Path):
    """Same spec → byte-identical output. Critical for diff_boards."""
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    build_pcb(VOLTAGE_DIVIDER, a)
    build_pcb(VOLTAGE_DIVIDER, b)
    assert a.read_bytes() == b.read_bytes()


def test_build_pcb_output_parses_as_sexpr(tmp_path: Path):
    out = tmp_path / "div.kicad_pcb"
    build_pcb(VOLTAGE_DIVIDER, out)
    root = sexpr.load(out)
    assert sexpr.tag_of(root) == "kicad_pcb"
    footprints = sexpr.find_all(root, "footprint")
    assert len(footprints) == 2
    nets = sexpr.find_all(root, "net")
    # net 0 (unnamed) + 3 named = 4 entries
    # but find_all recurses into footprints where pad.net references also
    # appear — filter to top-level net table entries (children of kicad_pcb)
    top_nets = [n for n in root if isinstance(n, list) and sexpr.tag_of(n) == "net"]
    assert len(top_nets) == 4


def test_build_pcb_emits_edge_cuts_by_default(tmp_path: Path):
    """Spec-emitted PCBs get a bounding-box Edge.Cuts rect by default."""
    out = tmp_path / "div.kicad_pcb"
    res = build_pcb(VOLTAGE_DIVIDER, out)
    assert "outline_bbox_mm" in res, res
    bbox = res["outline_bbox_mm"]
    # Divider spec puts R1 at (100,50) and R2 at (100,52). With 5mm margin
    # and ~0.8mm pad extent the outline is comfortably larger than the parts.
    assert bbox["min_x"] < 100 and bbox["max_x"] > 100
    assert bbox["min_y"] < 50 and bbox["max_y"] > 52
    text = out.read_text()
    assert '(layer "Edge.Cuts")' in text
    # Exactly one gr_rect emitted (the bounding box).
    assert text.count("(gr_rect") == 1


def test_build_pcb_outline_suppresses_invalid_outline_warning(cli: KiCadCli, tmp_path: Path):
    """DRC no longer flags invalid_outline on spec-emitted PCBs."""
    out = tmp_path / "div.kicad_pcb"
    build_pcb(VOLTAGE_DIVIDER, out)
    res = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    violations = res.report.get("violations", []) or []
    types = {v["type"] for v in violations}
    assert "invalid_outline" not in types, (
        f"invalid_outline still present; violation types: {sorted(types)}"
    )


def test_build_pcb_outline_enables_step_export(cli: KiCadCli, tmp_path: Path):
    """STEP export now succeeds on spec-emitted boards (Phase 5 integration)."""
    pcb = tmp_path / "div.kicad_pcb"
    build_pcb(VOLTAGE_DIVIDER, pcb)
    step = tmp_path / "div.step"
    r = cli.export_pcb_3d(pcb, step, fmt="step")
    assert r.ok, r.stderr
    assert step.exists() and step.stat().st_size > 1000


def test_build_pcb_outline_margin_configurable(tmp_path: Path):
    """outline_margin_mm widens or tightens the enclosing rect predictably."""
    a = tmp_path / "a.kicad_pcb"
    b = tmp_path / "b.kicad_pcb"
    ra = build_pcb(VOLTAGE_DIVIDER, a, outline_margin_mm=1.0)
    rb = build_pcb(VOLTAGE_DIVIDER, b, outline_margin_mm=10.0)
    aw = ra["outline_bbox_mm"]["max_x"] - ra["outline_bbox_mm"]["min_x"]
    bw = rb["outline_bbox_mm"]["max_x"] - rb["outline_bbox_mm"]["min_x"]
    # 10mm margin adds 18mm vs a 1mm margin (9mm per side × 2).
    assert bw - aw == pytest.approx(18.0, abs=0.01)


def test_build_pcb_opt_out_of_outline(tmp_path: Path):
    """emit_outline=False skips Edge.Cuts (for composition into a larger board)."""
    out = tmp_path / "div.kicad_pcb"
    res = build_pcb(VOLTAGE_DIVIDER, out, emit_outline=False)
    assert "outline_bbox_mm" not in res
    assert '(layer "Edge.Cuts")' not in out.read_text()


def test_build_pcb_drc_matches_spec(cli: KiCadCli, tmp_path: Path):
    """DRC on the emitted PCB reports exactly the unconnected nets we expect.

    Voltage divider has 3 nets: VIN (1 pad), VOUT (2 pads, not routed), GND (1 pad).
    DRC should flag exactly one unconnected_items entry — the VOUT pair.
    """
    out = tmp_path / "div.kicad_pcb"
    build_pcb(VOLTAGE_DIVIDER, out)
    res = cli.drc(out, report_path=tmp_path / "r.json", schematic_parity=False)
    assert res.returncode == 0, res.stderr
    report = res.report
    assert report is not None

    unconn = report.get("unconnected_items", [])
    # Exactly one unconnected group: VOUT's two pads.
    assert len(unconn) == 1
    nodes = [sub["description"] for sub in unconn[0].get("items", [])]
    assert any("VOUT" in n for n in nodes)
    assert any("R1" in n for n in nodes) and any("R2" in n for n in nodes)

    # Single-pad nets (VIN, GND) don't create unconnected_items, but their
    # pads will flag `unconnected_single_pad_net` violations. The invalid
    # outline + unregistered-library warnings are expected too.
    print(f"violations: {[v['type'] for v in report.get('violations', [])]}")


# --- Phase 4b-1: schematic + project bundle ---


def test_symbol_extractor_renames_to_lib_id():
    from kicad_mcp.authoring.symbol_lib import extract_symbol_block
    block = extract_symbol_block("Device:R")
    first_line = block.splitlines()[0]
    assert '(symbol "Device:R"' in first_line
    # Must include pin definitions for the real R symbol.
    assert "(pin passive line" in block
    # Must be large enough to be a real symbol (not just a stub).
    assert len(block) > 500


def test_build_project_emits_three_files(tmp_path: Path):
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    assert res["ok"]
    for key in ("pro", "sch", "pcb"):
        assert Path(res["files"][key]).exists()
    # sheet_uuid must be valid UUID-looking
    assert len(res["sheet_uuid"]) == 36 and res["sheet_uuid"].count("-") == 4


def test_build_project_erc_passes(cli: KiCadCli, tmp_path: Path):
    """ERC on the emitted schematic runs cleanly with only cosmetic warnings."""
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    sch = Path(res["files"]["sch"])
    erc = cli.erc(sch, report_path=tmp_path / "erc.json")
    assert erc.returncode == 0, erc.stderr
    # Collect all violations across sheets
    violations = []
    for sheet in erc.report.get("sheets", []):
        violations.extend(sheet.get("violations", []))
    errors = [v for v in violations if v["severity"] == "error"]
    warnings = [v for v in violations if v["severity"] == "warning"]
    assert not errors, f"ERC errors: {[v['type'] for v in errors]}"
    # Expected warnings: isolated_pin_label for VIN and GND (single-pad nets)
    assert all(v["type"] == "isolated_pin_label" for v in warnings), \
        f"Unexpected warnings: {[v['type'] for v in warnings]}"
    print(f"ERC: {len(warnings)} isolated_pin_label warnings (VIN + GND)")


def test_build_project_drc_still_passes(cli: KiCadCli, tmp_path: Path):
    """PCB side of the bundle still runs DRC and flags the expected VOUT."""
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider",
                        sheet_layout="search")
    pcb = Path(res["files"]["pcb"])
    drc = cli.drc(pcb, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert drc.returncode == 0
    unconn = drc.report.get("unconnected_items", [])
    assert len(unconn) == 1
    nodes = [sub["description"] for sub in unconn[0].get("items", [])]
    assert any("VOUT" in n for n in nodes)


def test_build_project_drc_has_zero_violations(cli: KiCadCli, tmp_path: Path):
    """build_project's emitted .kicad_pro suppresses cosmetic DRC rules
    (lib_footprint_issues, silk_over_copper) so the violations list is empty
    for a clean spec. Only ``unconnected_items`` should remain.
    """
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    drc = cli.drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    violations = drc.report.get("violations", []) or []
    types = sorted({v["type"] for v in violations})
    assert not violations, (
        f"expected zero DRC violations via build_project (rule_severities "
        f"should suppress cosmetic rules); got types={types}"
    )


def test_footprint_rotation_carried_by_outer_at_not_pad_local(tmp_path: Path):
    """KiCad expects pad-local coords to stay unrotated; the footprint's outer
    ``(at x y rot)`` applies the rotation to all pads at load time. Regression
    guard against anyone "fixing" the emitter to pre-rotate pad coords — that
    would double-rotate everything KiCad renders.
    """
    import re
    def _emit(rot: float) -> str:
        out = tmp_path / f"r{int(rot)}.kicad_pcb"
        spec = {
            "parts": [{"ref": "U1", "value": "IC", "footprint": "SOIC-8",
                       "at_mm": [100.0, 100.0], "rotation_deg": rot}],
            "nets": [{"name": f"N{i}", "nodes": [["U1", str(i)]]}
                     for i in range(1, 9)],
        }
        build_pcb(spec, out)
        return out.read_text()

    def _pad_locals(text: str) -> list[tuple[str, str, str]]:
        return re.findall(
            r'\(pad "(\d+)" smd roundrect\s*\n\s*\(at\s+([\d.\-]+)\s+([\d.\-]+)',
            text,
        )

    def _footprint_rot(text: str) -> str:
        m = re.search(
            r'\(footprint "[^"]+"\s*\n[^\n]*\n[^\n]*\n\s*\(at\s+[\d.\-]+\s+[\d.\-]+(?:\s+([\d.\-]+))?\)',
            text,
        )
        return (m.group(1) if m and m.group(1) else "0")

    t0, t90 = _emit(0), _emit(90)
    # Footprint-level rotation differs.
    assert _footprint_rot(t0) == "0"
    assert _footprint_rot(t90) == "90"
    # Pad-local coords are byte-identical — KiCad transforms at load time.
    assert _pad_locals(t0) == _pad_locals(t90), (
        "pad-local coords diverged between rotations; the emitter should NOT "
        "pre-rotate pad offsets (KiCad does it via the outer (at … rot) tuple)"
    )


def test_build_pro_emits_rule_severities(tmp_path: Path):
    """.kicad_pro carries rule_severities overrides KiCad honors during DRC."""
    import json
    from kicad_mcp.authoring import build_pro
    out = tmp_path / "p.kicad_pro"
    build_pro(out, sheet_uuid="00000000-0000-0000-0000-000000000000")
    doc = json.loads(out.read_text())
    sevs = doc["board"]["design_settings"]["rule_severities"]
    assert sevs.get("lib_footprint_issues") == "ignore"
    assert sevs.get("silk_over_copper") == "ignore"


def test_build_project_is_deterministic(tmp_path: Path):
    """Same spec → byte-identical sch + pro + pcb output."""
    from kicad_mcp.authoring import build_project
    a = tmp_path / "a"
    b = tmp_path / "b"
    build_project(VOLTAGE_DIVIDER, a, project_name="divider")
    build_project(VOLTAGE_DIVIDER, b, project_name="divider")
    for fname in ("divider.kicad_sch", "divider.kicad_pcb", "divider.kicad_pro"):
        assert (a / fname).read_bytes() == (b / fname).read_bytes(), \
            f"{fname} not deterministic"


# --- Phase 4b-2: legible layout (power symbols, drawn wires, placement) ---


def test_sch_generic_pin_resolver():
    """parse_pins_from_symbol_block returns data for R, C, GND, VCC."""
    from kicad_mcp.authoring.symbol_lib import (
        extract_symbol_block, parse_pins_from_symbol_block,
    )
    for lib_id, expected_n in [
        ("Device:R", 2),
        ("Device:C", 2),
        ("power:GND", 1),
        ("power:VCC", 1),
        ("power:PWR_FLAG", 1),
    ]:
        block = extract_symbol_block(lib_id)
        pins = parse_pins_from_symbol_block(block)
        assert len(pins) == expected_n, f"{lib_id}: expected {expected_n} pins, got {len(pins)}"
        for p in pins:
            assert "number" in p and "at" in p


def test_parse_pins_single_line_vendor_format():
    """``parse_pins_from_symbol_block`` handles single-line pin definitions —
    the UltraLibrarian / vendor layout where ``(at …)`` follows the pin style on
    the SAME line — not just KiCad's stock multi-line layout. (The real
    TPS61235PRWLR symbol is exported this way; without this the catalog resolves
    zero pins.)"""
    from kicad_mcp.authoring.symbol_lib import parse_pins_from_symbol_block
    block = (
        '(symbol "X:X"\n'
        '  (symbol "X_0_1"\n'
        '    (pin power_in line (at 20.32 -12.7 180) (length 5.08)\n'
        '      (name "PGND" (effects (font (size 1.27 1.27))))\n'
        '      (number "1" (effects (font (size 1.27 1.27))))\n'
        '    )\n'
        '    (pin power_in line (at -20.32 12.7 0) (length 5.08)\n'
        '      (name "VIN" (effects (font (size 1.27 1.27))))\n'
        '      (number "3" (effects (font (size 1.27 1.27))))\n'
        '    )\n'
        '  )\n'
        ')\n'
    )
    pins = parse_pins_from_symbol_block(block)
    assert {p["number"] for p in pins} == {"1", "3"}
    by_num = {p["number"]: p for p in pins}
    assert by_num["1"]["name"] == "PGND" and by_num["1"]["at"] == (20.32, -12.7, 180.0)
    assert by_num["3"]["name"] == "VIN"


def test_sch_power_symbol_emission(tmp_path: Path):
    """GND nets get a power:GND symbol + PWR_FLAG; file contains both."""
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    sch_text = Path(res["files"]["sch"]).read_text()
    assert '(lib_id "power:GND")' in sch_text
    assert '(lib_id "power:PWR_FLAG")' in sch_text
    # Library blocks for both should be inlined too
    assert '(symbol "power:GND"' in sch_text
    assert '(symbol "power:PWR_FLAG"' in sch_text


def test_sch_multi_endpoint_falls_back_to_labels(cli: KiCadCli, tmp_path: Path):
    """A 3-way parallel resistor net uses labels (>2 endpoints), ERC passes."""
    from kicad_mcp.authoring import build_project
    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603"},
            {"ref": "R2", "value": "10k", "footprint": "0603"},
            {"ref": "R3", "value": "10k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"], ["R3", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="parallel",
                        sheet_layout="search")     # #366: the rule layout wires this net
    sch_text = Path(res["files"]["sch"]).read_text()
    # 3-pad VOUT → per-pin stubs + 3 labels, ONE of them global since SR-1797 (so KiCad
    # names the net ``VOUT`` like the board does, not ``/VOUT``).
    assert sch_text.count('(label "VOUT"') == 2
    assert sch_text.count('(global_label "VOUT"') == 1
    # ERC still passes
    erc = cli.erc(Path(res["files"]["sch"]), report_path=tmp_path / "erc.json")
    assert erc.returncode == 0
    violations = [v for s in erc.report.get("sheets", []) for v in s.get("violations", [])]
    errors = [v for v in violations if v["severity"] == "error"]
    assert not errors, f"unexpected ERC errors: {[v['type'] for v in errors]}"


def test_sch_gnd_value_text_is_hidden(tmp_path: Path):
    """GND power symbols should emit Value text as ``(hide yes)``.

    The GND triangle is visually unambiguous; labeling it "GND" crowds
    adjacent component designators. Regression guard for the render
    polish where GND text was overlapping cap references on phase_8.
    """
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    sch_text = Path(res["files"]["sch"]).read_text()
    # Find every power:GND instance and assert its Value property hides.
    # The instance block is `(symbol\n(lib_id "power:GND") ... (property "Value" "GND" ...`.
    import re
    gnd_blocks = re.findall(
        r'\(symbol\s*\n\s*\(lib_id "power:GND"\)(?:.(?!\(symbol))*?\(property "Value" "GND".*?\)\s*\n\s*\)',
        sch_text, re.DOTALL,
    )
    assert gnd_blocks, "no power:GND instance found in emitted sch"
    for block in gnd_blocks:
        assert "(hide yes)" in block, (
            "power:GND instance Value should be hidden, got: "
            + block[block.find('Value "GND"'):block.find('Value "GND"') + 200]
        )


def test_sch_gnd_symbol_sits_outside_cap_body(cli: KiCadCli, tmp_path: Path):
    """GND power symbol must land outside the cap body bbox.

    With cap at rot=180 the GND pad is on the TOP of the body, which the
    old naive +Y power-symbol offset placed INSIDE the body (triangle
    overlapping the plates). The L-detour router should route around the
    body and place the symbol below it — this test checks the resulting
    symbol position clears the full body+pin Y extent on at least the
    outward-destination side.
    """
    from kicad_mcp.authoring import build_project
    spec = {
        "parts": [{"ref": "C1", "value": "10n", "footprint": "0603"},
                  {"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [
            {"name": "VIN", "nodes": [["R1", "1"]]},
            {"name": "OUT", "nodes": [["R1", "2"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["C1", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="lp",
                        sheet_layout="search")     # #366: the router of the search engine
    sch_text = Path(res["files"]["sch"]).read_text()

    import re
    # C1 instance center
    c1_match = re.search(
        r'\(lib_id "Device:C"\)\s*\n\s*\(at [\d.]+ ([\d.]+) \d+\)[\s\S]*?"Reference" "C1"',
        sch_text,
    )
    assert c1_match, "C1 symbol not found in sch"
    c1_center_y = float(c1_match.group(1))
    # Cap body+pin extent ≈ ±3.81 mm around center. GND instance must sit at
    # least 1 grid square past that envelope.
    gnd_match = re.search(
        r'\(symbol\s*\n\s*\(lib_id "power:GND"\)\s*\n\s*\(at [\d.]+ ([\d.]+)',
        sch_text,
    )
    assert gnd_match, "power:GND instance not found"
    gnd_y = float(gnd_match.group(1))
    # GND should be BELOW cap envelope (larger Y in KiCad Y-down coords).
    min_clearance = 3.81 + 1.27  # pin extent + wire grid
    assert gnd_y > c1_center_y + min_clearance, (
        f"GND at y={gnd_y} too close to C1 center y={c1_center_y} "
        f"(expected > {c1_center_y + min_clearance})"
    )


def test_sch_reference_and_value_clear_body(tmp_path: Path):
    """Reference and Value property anchors sit clear of the body with enough
    vertical separation to render as two distinct captions.

    Stacked same-side layout: both offsets on the body's right edge with
    ≥ PROP_CLEARANCE past the edge and ≥ PROP_SEPARATION between the anchor
    Ys (which at 5.08 mm comfortably distinguishes two 1.27-mm-tall texts
    at screen-fit render DPI). These are the emitter's own offsets, before the
    caption pass moves the texts (``test_caption_place.py``).
    """
    from kicad_mcp.authoring import build_project
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="d", place_captions=False,
                        sheet_layout="search")
    sch_text = Path(res["files"]["sch"]).read_text()

    import re
    r1_m = re.search(
        r'\(lib_id "Device:R"\)\s*\n\s*\(at ([\d.]+) ([\d.]+) \d+\)'
        r'[\s\S]*?\(property "Reference" "R1"\s*\n\s*\(at ([\d.]+) ([\d.]+)'
        r'[\s\S]*?\(property "Value" "10k"\s*\n\s*\(at ([\d.]+) ([\d.]+)',
        sch_text,
    )
    assert r1_m, "R1 block not parsed"
    cx = float(r1_m.group(1))
    ref_x, ref_y = float(r1_m.group(3)), float(r1_m.group(4))
    val_x, val_y = float(r1_m.group(5)), float(r1_m.group(6))

    # Device:R body half-width 1.016 + PROP_CLEARANCE 3.0 = ~4mm right of center.
    assert ref_x - cx > 1.016 + 2.5, f"Reference X offset {ref_x - cx} too tight"
    assert val_x - cx > 1.016 + 2.5, f"Value X offset {val_x - cx} too tight"
    # Ref and Value separated enough that text boxes don't touch.
    assert abs(ref_y - val_y) >= 4.5, (
        f"Reference Y {ref_y} and Value Y {val_y} separation < 4.5 mm"
    )


def test_render_schematic_produces_png(cli: KiCadCli, tmp_path: Path):
    """Full pipeline: build → render → PNG exists and has sensible dims."""
    import shutil
    if shutil.which("pdftoppm") is None:
        pytest.skip("pdftoppm not available (install poppler)")
    from kicad_mcp.authoring import build_project
    from kicad_mcp.rendering import render_schematic
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    png_out = tmp_path / "divider.png"
    r = render_schematic(res["files"]["sch"], png_out, dpi=100)
    assert r["ok"], r.get("reason")
    assert png_out.exists() and png_out.stat().st_size > 1000
    assert r["width_px"] and r["width_px"] > 500


def test_sch_force_directed_pulls_shared_net_together(tmp_path: Path):
    """Two parts sharing a non-power net should land closer than MIN_SYMBOL_SPACING*2."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.sch.constants import MIN_SYMBOL_SPACING
    import re
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    sch_text = Path(res["files"]["sch"]).read_text()
    # Grab the two Device:R instance positions
    pattern = re.compile(
        r'\(symbol\s*\n\s*\(lib_id "Device:R"\)\s*\n\s*\(at ([\d.\-]+) ([\d.\-]+)',
    )
    positions = [(float(m.group(1)), float(m.group(2))) for m in pattern.finditer(sch_text)]
    assert len(positions) == 2
    import math
    dx = positions[0][0] - positions[1][0]
    dy = positions[0][1] - positions[1][1]
    dist = math.sqrt(dx * dx + dy * dy)
    # Shared VOUT net should pull them into the cluster — expect within 2×
    # the minimum spacing bound.
    assert dist < MIN_SYMBOL_SPACING * 2.0, (
        f"force-directed placement didn't cluster shared-net parts: dist={dist:.2f}mm"
    )


# --- Phase 4b-4: edit-preserving regeneration ---


def _move_part_in_sch(sch_path: Path, ref: str, dx_mm: float, dy_mm: float) -> tuple[float, float]:
    """Simulate a human drag-editing ``ref``'s position by ``(dx, dy)``.

    Works line-by-line: find the ``(property "Reference" "<ref>"`` line, walk
    backwards to the nearest ``(at …)`` inside the same ``(symbol …)`` block,
    and rewrite that line in place. Returns the new (x, y). Avoids a full
    sexpdata round-trip, which reformats every node.
    """
    import re
    lines = sch_path.read_text().splitlines(keepends=False)
    ref_needle = f'(property "Reference" "{ref}"'
    ref_line_idx: int | None = None
    for i, line in enumerate(lines):
        if ref_needle in line:
            ref_line_idx = i
            break
    assert ref_line_idx is not None, f"reference {ref!r} not found in {sch_path}"

    at_pat = re.compile(r'^(\s*)\(at\s+([\d.\-]+)\s+([\d.\-]+)\s+([\d.\-]+)\)\s*$')
    for j in range(ref_line_idx - 1, -1, -1):
        prior = lines[j]
        if prior.lstrip().startswith("(symbol"):
            raise AssertionError(
                f"walked past (symbol before finding (at for {ref}"
            )
        m = at_pat.match(prior)
        if m is not None:
            indent, old_x, old_y, rot = m.group(1), float(m.group(2)), float(m.group(3)), m.group(4)
            new_x, new_y = old_x + dx_mm, old_y + dy_mm
            lines[j] = f"{indent}(at {new_x:.4f} {new_y:.4f} {rot})"
            sch_path.write_text("\n".join(lines) + "\n")
            return (new_x, new_y)
    raise AssertionError(f"no (at ...) line preceded reference {ref}")


def test_lock_file_written_on_first_build(tmp_path: Path):
    """First build creates the sidecar .kicad_mcp.lock.json with every part."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.lockfile import load_lock
    res = build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    lock_p = Path(res["files"]["lock"])
    assert lock_p.exists(), f"lock not emitted: {lock_p}"
    lock = load_lock(lock_p)
    assert set(lock.parts) == {"R1", "R2"}
    # On first build everything is placed, nothing preserved.
    assert res["preserved_refs"] == []
    assert sorted(res["placed_refs"]) == ["R1", "R2"]


def test_lock_incremental_power_drop_does_not_bond_nets(tmp_path: Path):
    """SR-581: the 3-part divider emitted GND and VOUT bonded on one wire.

    Mechanism (confirmed): the incremental lock placement stacks R3 one
    pin-row above R2, so R3.2's outward cell IS R2.1's pin tip. The power
    L-detour's escape leg unconditionally routed ``pin -> pin + 1 grid`` —
    exactly the blocked cell — landing a wire vertex on the foreign pin and
    letting KiCad bond the two nets (``multiple_net_names``). The detour now
    validates every leg with the SR-542 ``_foreign_pin_on_segment`` guard and
    re-routes (longer escape, then H-leg-first via the crossing-aware
    ``_pick_detour_x`` column) when the legacy shape would bond.

    This is what blocks SR-543's ``strict_net_merge`` becoming the default.

    ``strict_net_merge=False``: this pins the SR-581 GND/VOUT shape through the
    geometric scan, as it always did. The same emit has a DIFFERENT short that
    scan cannot see and the SR-1868 partition gate refuses — SR-1877, pinned below.
    """
    res = _incremental_divider(tmp_path)
    merge = res.get("lethal_net_merge") or {}
    assert merge.get("total", 0) == 0, (
        f"incremental divider bonded nets: {merge}"
    )


def _incremental_divider(tmp_path: Path) -> dict:
    from kicad_mcp.authoring import build_project
    build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    extended = {
        "parts": VOLTAGE_DIVIDER["parts"] + [
            {"ref": "R3", "value": "5k", "footprint": "0603"},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["R2", "1"], ["R3", "1"]]},
            {"name": "GND",  "nodes": [["R2", "2"], ["R3", "2"]]},
        ],
    }
    return build_project(extended, tmp_path, project_name="divider",
                         strict_net_merge=False)


def test_lock_incremental_divider_ships_the_netlist_its_spec_declares(tmp_path: Path):
    """SR-1868 found this with the first run of its partition gate: the build this
    file has always called clean is shorted. Strict, so the fix deletes the mark."""
    part = _incremental_divider(tmp_path)["netlist_partition"]
    assert part["checked"] and part["ok"], part


def test_lock_removed_part_drops_from_lock(tmp_path: Path):
    """Spec drops a part → next lock no longer mentions it."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.lockfile import load_lock
    build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    shrunk = {
        "parts": [VOLTAGE_DIVIDER["parts"][0]],  # just R1
        "nets":  [{"name": "VIN", "nodes": [["R1", "1"]]}],
    }
    res = build_project(shrunk, tmp_path, project_name="divider")
    lock = load_lock(res["files"]["lock"])
    assert set(lock.parts) == {"R1"}


def test_lock_noop_rebuild_is_sch_identical(tmp_path: Path):
    """Re-running build_project without edits produces the same .kicad_sch."""
    from kicad_mcp.authoring import build_project
    build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    first_sch = (tmp_path / "divider.kicad_sch").read_bytes()
    build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    second_sch = (tmp_path / "divider.kicad_sch").read_bytes()
    assert first_sch == second_sch


def test_lock_can_be_bypassed(tmp_path: Path):
    """preserve_edits=False ignores the existing sch. It creates no lock, but
    refreshes one an earlier build left so it describes the new sheet (SR-3357)."""
    from kicad_mcp.authoring import build_project
    from kicad_mcp.authoring.lockfile import extract_part_positions
    build_project(VOLTAGE_DIVIDER, tmp_path, project_name="divider")
    sch = tmp_path / "divider.kicad_sch"
    _move_part_in_sch(sch, "R1", dx_mm=15.0, dy_mm=5.0)
    moved = extract_part_positions(sch)["R1"]

    res = build_project(
        VOLTAGE_DIVIDER, tmp_path,
        project_name="divider", preserve_edits=False,
    )
    after = extract_part_positions(sch)["R1"]
    # With preservation off, the placer's position wins.
    assert after[0] != moved[0]
    assert res["preserved_refs"] == []
    # The earlier build's lock is rewritten to the sheet just emitted (SR-3357):
    # left as it was, the next default build reads every part as a hand edit.
    from kicad_mcp.authoring.lockfile import load_lock, position_hash
    assert res["files"]["lock"] == str(tmp_path / "divider.kicad_mcp.lock.json")
    entry = load_lock(res["files"]["lock"]).parts["R1"]
    assert entry.last_emitted_hash == position_hash(entry.at_mm, entry.rotation_deg)
    assert entry.at_mm != moved[0]


# --- Phase 4a catalog extension: SOIC + TSSOP + QFN ------------------------


def test_catalog_includes_soic_tssop_qfn():
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    for fam in ("SOIC-8", "SOIC-14", "SOIC-16",
                "TSSOP-20", "TSSOP-28",
                "QFN-16", "QFN-20", "QFN-32", "QFN-48"):
        assert fam in FOOTPRINT_CATALOG, f"missing catalog entry: {fam}"


def test_soic8_has_8_pads_with_correct_pin_1_position():
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    pads = FOOTPRINT_CATALOG["SOIC-8"]["pads"]
    assert len(pads) == 8
    # Pin 1 is upper-left: negative x (left column), most-negative y (top).
    pad1 = next(p for p in pads if p[0] == "1")
    x, y = pad1[1]
    assert x < 0, f"pin 1 should be on left column, got x={x}"
    assert y < 0, f"pin 1 should be at top, got y={y}"
    # Pin 5 is lower-right corner (CCW numbering: pin 5 = first of right column).
    pad5 = next(p for p in pads if p[0] == "5")
    x5, y5 = pad5[1]
    assert x5 > 0 and y5 > 0, f"pin 5 should be lower-right, got ({x5},{y5})"


def test_qfn32_has_33_pads_with_exposed_pad_at_origin():
    from kicad_mcp.authoring.pcb_writer import FOOTPRINT_CATALOG
    pads = FOOTPRINT_CATALOG["QFN-32"]["pads"]
    assert len(pads) == 33   # 32 signal + 1 EP
    ep = next(p for p in pads if p[0] == "33")
    assert ep[1] == (0.0, 0.0), f"EP should be at origin, got {ep[1]}"
    # EP is a large square; signal pads are much smaller.
    assert ep[2][0] > 1.5 and ep[2][1] > 1.5


def test_build_pcb_emits_multi_pin_ic(cli: KiCadCli, tmp_path: Path):
    """SOIC-8 + QFN-32 + 0603 in one spec → build_pcb + DRC clean."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "LM358", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "U2", "value": "MCU",   "footprint": "QFN-32", "at_mm": [120, 50]},
            {"ref": "R1", "value": "10k",   "footprint": "0603",   "at_mm": [108, 55]},
        ],
        "nets": [
            # Generic power + ground nets. Pin numbers chosen to be plausible.
            {"name": "VCC", "nodes": [["U1", "8"], ["U2", "8"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["U2", "16"], ["U2", "33"], ["R1", "2"]]},
        ],
    }
    out = tmp_path / "ic.kicad_pcb"
    res = build_pcb(spec, out)
    assert res["part_count"] == 3
    # DRC runs and emits a meaningful report.
    drc = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert drc.returncode == 0
    types = {v["type"] for v in drc.report.get("violations", [])}
    # Known-acceptable residuals only: no footprint library + silk/ref text
    # overlaps pads in the minimal emitter. Neither blocks fab.
    unexpected = types - {"lib_footprint_issues", "silk_over_copper",
                          "duplicate_footprints", "invalid_outline"}
    assert not unexpected, f"unexpected DRC types for multi-pin spec: {sorted(unexpected)}"


def test_qfn32_ep_bonded_to_gnd_drc_connected(cli: KiCadCli, tmp_path: Path):
    """Exposed pad (pad 33 on QFN-32) routes through the net system normally."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "QFN", "footprint": "QFN-32"},
            {"ref": "R1", "value": "0", "footprint": "0603", "at_mm": [105, 50]},
        ],
        "nets": [
            # EP on GND — the standard QFN pattern.
            {"name": "GND", "nodes": [["U1", "33"], ["R1", "2"]]},
        ],
    }
    out = tmp_path / "qfn.kicad_pcb"
    build_pcb(spec, out)
    drc = cli.drc(out, report_path=tmp_path / "drc.json", schematic_parity=False)
    assert drc.returncode == 0
    # GND should show up as unrouted (no track) — confirming EP pad made it
    # into the net table.
    unconn = drc.report.get("unconnected_items", []) or []
    descriptions = [
        item.get("description", "")
        for group in unconn for item in group.get("items", [])
    ]
    assert any("GND" in d for d in descriptions), (
        f"EP pad didn't land on GND net — unconnected descriptions: {descriptions}"
    )


def test_build_pcb_all_passive_families(cli: KiCadCli, tmp_path: Path):
    """One resistor of each manufacturable passive size, single net connects
    all pin-1s.

    01005 is excluded from the DRC-clean board: its 0.10 mm inter-pad gap is
    below every current fab profile's clearance floor (JLCPCB 0.127 mm), so a
    board using it cannot be DRC-clean without a pad-to-pad exception. That is
    the density/fab trade-off, not a footprint defect (issue SR-352); 01005
    emission is covered by ``test_fine_pitch_passive_families_present``. The
    board carries a package-appropriate 0.127 mm clearance so 0201 (0.18 mm
    gap) clears.
    """
    # STATIC_FOOTPRINT_FAMILIES, not the live catalog: register_footprint()
    # mutates FOOTPRINT_CATALOG process-globally, so under -n 8 --dist=loadfile
    # a worker that already ran a library-passthrough / 11d fixture would grow
    # this board by however many footprints that test resolved.
    families = [f for f in sorted(STATIC_FOOTPRINT_FAMILIES) if f != "01005"]
    # Lay the parts out edge to edge by their own courtyards (SR-2715): a fixed
    # 3 mm pitch put the 8.8 mm SOT-223 and 10.5 mm TO-220 courtyards (KiCad's
    # real lands since SR-2715) on their neighbours, and two COMMON pads that
    # touch merge a ratsnest group, which is not what this counts.
    from kicad_mcp.authoring.pcb.footprint_geom import emitted_courtyard_local
    from kicad_mcp.authoring.pcb.spec_model import PartSpec
    parts, x = [], 100.0
    for i, fam in enumerate(families):
        x0, _y0, x1, _y1 = emitted_courtyard_local(
            PartSpec(ref="R", footprint=fam, value="1k"))
        x -= x0
        parts.append({"ref": f"R{i+1}", "value": "1k", "footprint": fam,
                      "at_mm": [round(x, 3), 50]})
        x += x1 + 0.5
    nets = [
        {"name": "COMMON", "nodes": [[p["ref"], "1"] for p in parts]},
    ]
    spec = {
        "parts": parts,
        "nets": nets,
        "board": {"fab_profile": "jlcpcb_2layer",
                  "design_rules": {"min_clearance_mm": 0.127,
                                   "default_clearance_mm": 0.127}},
    }
    out = tmp_path / "passives.kicad_pcb"
    build_pcb(spec, out)

    res = cli.drc(out, report_path=tmp_path / "r.json", schematic_parity=False)
    assert res.returncode == 0
    unconn = res.report.get("unconnected_items", [])
    # N pads on one net → (N-1) missing-connection groups until routed (MST-ish
    # edges in ratsnest). Every group should reference COMMON.
    assert len(unconn) == len(families) - 1
    for group in unconn:
        for item in group.get("items", []):
            assert "COMMON" in item["description"]
    print(f"{len(families)} families, unconn groups: {len(unconn)}")


def test_fine_pitch_passive_families_present():
    """01005 + 0201 are buildable catalog entries (issue SR-352)."""
    for fam in ("01005", "0201"):
        assert fam in FOOTPRINT_CATALOG, f"missing fine-pitch passive: {fam}"
        assert len(FOOTPRINT_CATALOG[fam]["pads"]) == 2


def test_supported_passive_packages_menu():
    """The capability helper reports the passive menu smallest-first with the
    pad-gap requirement a board's clearance rule must honor (issue SR-352)."""
    from kicad_mcp.authoring.pcb_writer import (
        supported_passive_packages, _PASSIVE_FAMILIES,
    )
    menu = supported_passive_packages()
    # one entry per emitter family
    assert {e["key"] for e in menu} == set(_PASSIVE_FAMILIES)
    # ascending physical size
    areas = [e["area_mm2"] for e in menu if e["area_mm2"] is not None]
    assert areas == sorted(areas)
    by_key = {e["key"]: e for e in menu}
    # min_pad_gap_mm == pitch - pad_w, and the fine families sit under the
    # KiCad default 0.2 mm clearance (that is the fab trade-off we surface).
    for key, (pw, _ph, pitch) in _PASSIVE_FAMILIES.items():
        assert by_key[key]["min_pad_gap_mm"] == round(pitch - pw, 4)
    # 01005 sits below every fab clearance floor (JLC 0.127); 0201 clears JLC
    # but not the generic 0.15; 0402+ clear the KiCad default 0.2.
    assert by_key["01005"]["min_pad_gap_mm"] < 0.127
    assert 0.127 <= by_key["0201"]["min_pad_gap_mm"] < 0.2
    assert by_key["0402"]["min_pad_gap_mm"] >= 0.2


# --- DEFAULT_SYMBOL_FOR_FOOTPRINT coverage (multi-pin ICs) ------------------


def test_default_symbol_covers_every_multipin_family():
    """Every non-passive family this module SHIPS must resolve to a stock KiCad
    symbol.

    Scoped to STATIC_FOOTPRINT_FAMILIES rather than the live catalog: a
    runtime-registered footprint (11d vendor resolution, or a SR-320 library
    pass-through like ``Inductor_SMD:L_0603_1608Metric``) arrives with the
    caller's own symbol and has no business in DEFAULT_SYMBOL_FOR_FOOTPRINT.
    Iterating the live dict made this test pass or fail on worker ordering.
    """
    from kicad_mcp.authoring.pcb_writer import (
        DEFAULT_SYMBOL_FOR_FOOTPRINT, _PASSIVE_FAMILIES,
    )
    multi_pin_keys = [k for k in STATIC_FOOTPRINT_FAMILIES
                      if k not in set(_PASSIVE_FAMILIES)]
    for key in multi_pin_keys:
        assert key in DEFAULT_SYMBOL_FOR_FOOTPRINT, (
            f"{key} has no default symbol — build_project will require explicit "
            f"symbol= until one is added to DEFAULT_SYMBOL_FOR_FOOTPRINT"
        )


def test_default_symbol_pin_count_matches_footprint_pad_count():
    """Default Conn_01xN symbol pin count must match (or exceed, for EP) pad count."""
    from kicad_mcp.authoring.pcb_writer import DEFAULT_SYMBOL_FOR_FOOTPRINT
    from kicad_mcp.authoring.symbol_lib import (
        extract_symbol_block, parse_pins_from_symbol_block,
    )
    for fam in ("SOIC-8", "SOIC-14", "SOIC-16",
                "TSSOP-20", "TSSOP-28",
                "QFN-16", "QFN-20", "QFN-32", "QFN-48"):
        pad_count = len(FOOTPRINT_CATALOG[fam]["pads"])
        lib_id = DEFAULT_SYMBOL_FOR_FOOTPRINT[fam]
        block = extract_symbol_block(lib_id)
        pins = parse_pins_from_symbol_block(block)
        assert len(pins) == pad_count, (
            f"{fam} has {pad_count} pads but {lib_id} has {len(pins)} pins — "
            f"pad N would have no corresponding schematic pin"
        )


def test_build_project_soic8_without_explicit_symbol(cli: KiCadCli, tmp_path: Path):
    """SOIC-8 spec with no `symbol=` field → build_project + ERC clean.

    The default Connector_Generic:Conn_01x08 fallback supplies the schematic
    body and its 8 passive pins, so the agent can emit a board from footprint
    data alone. Ships the full spec → pro/sch/pcb → ERC + DRC loop.
    """
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "U1", "value": "LM358", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [106, 50]},
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [110, 50]},
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "8"], ["C1", "1"]]},
            {"name": "GND", "nodes": [["U1", "4"], ["C1", "2"], ["R1", "2"]]},
            {"name": "VOUT", "nodes": [["U1", "1"], ["R1", "1"]]},
        ],
    }
    # The rule layout draws a real LM358, and KiCad warns of its open second amplifier.
    res = build_project(spec, tmp_path, project_name="soic_demo", sheet_layout="search")
    assert res["part_count"] == 3

    erc = cli.erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0
    sheets = erc.report.get("sheets", [])
    errors = []
    warnings = []
    for sheet in sheets:
        for v in sheet.get("violations", []):
            sev = v.get("severity")
            (errors if sev == "error" else warnings).append(v.get("type"))
    assert not errors, f"ERC should be error-free, got: {errors}"
    # Only `isolated_pin_label` on single-consumer nets is expected.
    unexpected_warns = set(warnings) - {"isolated_pin_label"}
    assert not unexpected_warns, (
        f"unexpected ERC warnings for multi-pin schematic: {sorted(unexpected_warns)}"
    )

    # DRC on the companion PCB should still be clean — the rule_severities
    # overrides in the .kicad_pro suppress cosmetic warnings.
    drc = cli.drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert drc.returncode == 0
    assert drc.report.get("violations", []) == [], (
        f"expected zero DRC violations on multi-pin build_project output, got: "
        f"{drc.report.get('violations')}"
    )


def test_build_project_qfn32_uses_ep_pin(cli: KiCadCli, tmp_path: Path):
    """QFN-32's exposed pad (pad 33) hooks up in the default Conn_01x33 symbol."""
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "QFN-32", "at_mm": [100, 50]},
            {"ref": "C1", "value": "10u", "footprint": "0603", "at_mm": [108, 50]},
        ],
        "nets": [
            {"name": "VDD", "nodes": [["U1", "1"], ["C1", "1"]]},
            # EP bonded to GND via pad 33.
            {"name": "GND", "nodes": [["U1", "16"], ["U1", "33"], ["C1", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="qfn_demo")

    erc = cli.erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0
    errors = [
        v for sheet in erc.report.get("sheets", [])
        for v in sheet.get("violations", [])
        if v.get("severity") == "error"
    ]
    assert not errors, f"ERC errors on QFN-32 default-symbol build: {errors}"


# --- Symbol-by-ref-prefix defaults (R/C/L/D) --------------------------------


def test_default_symbol_for_passives_by_ref_prefix():
    """Two-pin passives pick Device:R/C/L/D based on the ref's leading letter."""
    from kicad_mcp.authoring.pcb_writer import default_symbol_for

    assert default_symbol_for("R1", "0603") == "Device:R"
    assert default_symbol_for("R42", "1206") == "Device:R"
    assert default_symbol_for("C1", "0603") == "Device:C"
    assert default_symbol_for("C99", "0805") == "Device:C"
    assert default_symbol_for("L1", "0603") == "Device:L"
    assert default_symbol_for("D1", "0603") == "Device:D"
    # Unknown prefix falls back to Device:R.
    assert default_symbol_for("X1", "0603") == "Device:R"
    assert default_symbol_for("", "0603") == "Device:R"


def test_default_symbol_for_multipin_ignores_ref_prefix():
    """Multi-pin IC footprint → explicit map wins regardless of ref prefix."""
    from kicad_mcp.authoring.pcb_writer import default_symbol_for

    # U, J, even weird prefixes all land on the same generic connector.
    assert default_symbol_for("U1", "SOIC-8") == "Connector_Generic:Conn_01x08"
    assert default_symbol_for("J1", "SOIC-8") == "Connector_Generic:Conn_01x08"
    assert default_symbol_for("Q1", "QFN-32") == "Connector_Generic:Conn_01x33"


def test_default_rotation_is_zero():
    """Every symbol defaults to 0°.

    The KiCad stock library draws pin 1 at the top (library Y-up), which the
    sch renderer's Y-flip maps to screen-top. So rot=0 puts pad 1 on top and
    pad 2 on bottom — the conventional voltage-divider / LPF orientation.
    Regression guard against reintroducing the 180° default, which inverted
    pad 1/2 and forced L-detours around component bodies.
    """
    from kicad_mcp.authoring.pcb_writer import default_rotation_for_footprint

    assert default_rotation_for_footprint("R1", "0603") == 0.0
    assert default_rotation_for_footprint("C1", "0603") == 0.0
    assert default_rotation_for_footprint("L1", "0603") == 0.0
    assert default_rotation_for_footprint("D1", "0603") == 0.0
    assert default_rotation_for_footprint("U1", "SOIC-8") == 0.0


def test_build_project_cap_defaults_to_device_c(cli: KiCadCli, tmp_path: Path):
    """A C-prefixed part on 0603 renders as Device:C, not Device:R.

    Before this fix Phase 8's schematic render had C1 drawn as a resistor
    body because DEFAULT_SYMBOL_FOR_FOOTPRINT['0603'] was hardcoded to
    Device:R. The fix routes passives through ``default_symbol_for`` which
    keys off the ref prefix.
    """
    from kicad_mcp.authoring import build_project

    spec = {
        "parts": [
            {"ref": "R1", "value": "10k", "footprint": "0603", "at_mm": [100, 50]},
            {"ref": "C1", "value": "100n", "footprint": "0603", "at_mm": [110, 50]},
        ],
        "nets": [
            {"name": "VIN",  "nodes": [["R1", "1"]]},
            {"name": "VOUT", "nodes": [["R1", "2"], ["C1", "1"]]},
            {"name": "GND",  "nodes": [["C1", "2"]]},
        ],
    }
    res = build_project(spec, tmp_path, project_name="rc")
    sch_text = Path(res["files"]["sch"]).read_text()
    # For each instance, the (lib_id "X") line appears a few lines above the
    # (property "Reference" "REF" ...) line. Walk backwards to find it.
    lines = sch_text.splitlines()
    c1_line = next(
        i for i, ln in enumerate(lines)
        if '(property "Reference" "C1"' in ln
    )
    lib_id_line = next(
        ln for ln in reversed(lines[:c1_line])
        if "(lib_id " in ln
    )
    assert '"Device:C"' in lib_id_line, (
        f"C1 has wrong lib_id: {lib_id_line.strip()!r}"
    )

    # ERC should still pass cleanly (modulo expected isolated_pin_label).
    erc = cli.erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0
    errors = [
        v for sheet in erc.report.get("sheets", [])
        for v in sheet.get("violations", [])
        if v.get("severity") == "error"
    ]
    assert not errors, f"unexpected ERC errors: {errors}"
