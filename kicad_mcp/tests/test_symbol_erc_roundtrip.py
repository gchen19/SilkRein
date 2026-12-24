"""ERC round-trip gate for generated symbols (SR-87 session 3).

Closes the authoring loop on symbol construction: golden pinout fixture →
:func:`build_symbol_from_extraction` (banked layout) → minimal one-part spec
→ :func:`build_project` → ``kicad-cli sch erc`` + pin/pad coverage
cross-check against the emitted PCB.

Three golden fixtures (tests/datasets/symbol_banking/):

  - ``mcu48_qfn.json``    — big MCU-ish part: 48 pins + thermal EP,
    three IO ports, grouped supply rails, control/debug bank.
  - ``pmic20_nc_ep.json`` — NC pins + thermal EP + power_out rails +
    a non-empty "other" bank.
  - ``adc28_mixed.json``  — mid-size mixed analog/digital converter.

Acceptance per fixture: ZERO ERC errors (``isolated_pin_label`` warnings
on external interface pins, per CLAUDE.md, and the notes in ``_PIN_NOTES`` are
the only allowed warnings),
every footprint pad mapped by a symbol pin, and bank assignment stable
across runs.

The mandatory EYEBALL gate (render_schematic + look) is run out-of-band —
see kicad_mcp/renders/schematic/<date>/symbol-pin-banking/ — because pin
orientation conventions are the LIMITATIONS.md blind spot ERC can't see.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.cli import KiCadCli
from kicad_mcp.extraction import FootprintExtraction, Pad, Pin
from kicad_mcp.extraction.symbol_build import (
    SymbolBuildResult, build_symbol_from_extraction,
)
from kicad_mcp.symbols import PinSpec, classify_banks
from kicad_mcp.symbols.generators import _extract_symbol_blocks

need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH",
)

_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"

# Per-fixture wiring beyond the automatic VCC/GND rails: (net_name,
# [U1 pin numbers]) pairs, each fed by its own capacitor so the net has ≥2
# nodes. pmic20's VOUT pins are ``power_out`` — they get their OWN net (a
# power_out pin on the PWR_FLAG'd VCC net would trip KiCad's
# power_out × power_out pin_to_pin error).
_FIXTURE_EXTRA_NETS: dict[str, list[tuple[str, list[str]]]] = {
    "mcu48_qfn.json": [],
    "pmic20_nc_ep.json": [("VOUT", ["13", "14"])],
    "adc28_mixed.json": [],
}
_ALLOWED_WARNING_TYPES = {"isolated_pin_label"}
#: The notes a sheet must carry (#743), and no others: the fixtures leave these pins open,
#: or do not say what they are for.
_PIN_NOTES: dict[str, list[str]] = {
    "mcu48_qfn.json": [],
    "pmic20_nc_ep.json": [
        "CHECK U1 pin 18 (BST): not connected",
        "CHECK U1 pin 5 (SS): not connected",
        "CHECK U1 pin 7 (COMP): not connected",
    ],
    "adc28_mixed.json": ["CHECK U1 pin 23 (PDWN): purpose not known, wiring not checked"],
}


def load_fixture(name: str) -> tuple[FootprintExtraction, dict]:
    data = json.loads((_FIXTURES / name).read_text())
    pins = [Pin(**p) for p in data["pins"]]
    ext = FootprintExtraction(
        part_number=data["part_number"],
        package_family=data["package_family"],
        pin_count=data["pin_count"],
        pads=[
            Pad(number=p.number, position_mm=[0.0, 0.0],
                size_mm=[0.5, 0.5], shape="rect")
            for p in pins
        ],
        pins=pins,
    )
    return ext, data


def build_symbol_lib(
    ext: FootprintExtraction, out_dir: Path, fp_key: str,
) -> tuple[str, str, SymbolBuildResult]:
    """Generated .kicad_sym → (lib_id, lib-qualified symbol block, result)."""
    res = build_symbol_from_extraction(
        ext, out_dir / "sym.kicad_sym",
        footprint_lib_name=f"kicad_mcp:{fp_key}",
    )
    assert res.ok, res.error
    blocks = _extract_symbol_blocks((out_dir / "sym.kicad_sym").read_text())
    assert len(blocks) == 1
    (name, block), = blocks.items()
    # Embedded lib_symbols entries need the library-qualified name (the
    # repo-known fatal naming rule — bare names silently break pin binding).
    lib_id = f"{name}:{name}"
    block = block.replace(f'(symbol "{name}"', f'(symbol "{lib_id}"', 1)
    return lib_id, block, res


def minimal_spec(
    ext: FootprintExtraction, fx_name: str, fp_key: str, lib_id: str,
) -> dict:
    """One-part spec: the generated symbol + one decoupling cap per net.

    Supply pins (bank=power, power_in) wire to VCC; ground-bank pins
    (incl. EP) to GND — both names KiCad power symbols + PWR_FLAG resolve
    from, so ``power_pin_not_driven`` stays quiet. Everything unwired gets
    an automatic no-connect marker from the schematic writer.
    """
    banked = classify_banks(
        [PinSpec(p.number, p.name or p.number, p.function) for p in ext.pins])
    vcc = [bp.spec.number for bp in banked
           if bp.bank == "power" and bp.electrical_type == "power_in"]
    gnd = [bp.spec.number for bp in banked if bp.bank == "ground"]
    assert vcc and gnd, "fixtures must have both supply and ground pins"

    parts = [
        {"ref": "U1", "value": ext.part_number, "footprint": fp_key,
         "symbol": lib_id},
        {"ref": "C1", "value": "100nF", "footprint": "0402"},
    ]
    nets = [
        {"name": "VCC", "nodes": [["U1", n] for n in vcc] + [["C1", "1"]]},
        {"name": "GND", "nodes": [["U1", n] for n in gnd] + [["C1", "2"]]},
    ]
    for i, (net_name, pin_nums) in enumerate(_FIXTURE_EXTRA_NETS[fx_name]):
        cap_ref = f"C{i + 2}"
        parts.append({"ref": cap_ref, "value": "10uF", "footprint": "0805"})
        nets.append({"name": net_name,
                     "nodes": [["U1", n] for n in pin_nums] + [[cap_ref, "1"]]})
        nets[1]["nodes"].append([cap_ref, "2"])   # cap return to GND
    return {"parts": parts, "nets": nets}


@pytest.fixture(scope="module", params=sorted(_FIXTURE_EXTRA_NETS))
def roundtrip(request, tmp_path_factory):
    """Build the full project once per fixture; individual tests assert on
    different facets of the same artifact."""
    fx_name = request.param
    ext, data = load_fixture(fx_name)
    fp_key = data["footprint_catalog_key"]
    td = tmp_path_factory.mktemp(f"rt_{Path(fx_name).stem}")
    lib_id, block, sym_res = build_symbol_lib(ext, td, fp_key)
    spec = minimal_spec(ext, fx_name, fp_key, lib_id)
    out = build_project(
        spec, td / "proj", project_name="rt",
        extra_lib_symbols={lib_id: block},
    )
    return {
        "fixture": fx_name, "ext": ext, "sym_res": sym_res,
        "files": out["files"], "tmp": td,
    }


def test_symbol_builds_with_banks(roundtrip):
    res: SymbolBuildResult = roundtrip["sym_res"]
    assert res.banks is not None, "fixtures are all above the auto threshold"
    total_banked = sum(res.banks["counts"].values())
    assert total_banked == len(roundtrip["ext"].pins), "every pin banked"
    if roundtrip["fixture"] == "pmic20_nc_ep.json":
        # Drawn by role since #574: SW, FB and VOUT are known, not "other".
        assert res.banks["other_pins"] == []
        assert res.banks["counts"]["fb"] >= 1
        assert res.banks["counts"]["nc"] == 4
    else:
        assert res.banks["other_pins"] == [] or \
            roundtrip["fixture"] == "adc28_mixed.json"


@need_kicad_cli
def test_erc_zero_errors(roundtrip):
    """The gate: kicad-cli sch erc on the emitted project — zero errors,
    warnings restricted to the CLAUDE.md-expected kinds."""
    td = roundtrip["tmp"]
    cli = KiCadCli()
    r = cli.erc(Path(roundtrip["files"]["sch"]), td / "erc.json")
    report = r.report or {}
    errors, bad_warnings, notes = [], [], []
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            if v.get("severity") == "error":
                errors.append((v.get("type"), v.get("description")))
            elif v.get("type") == "generic-warning":
                notes.append(v.get("description"))
            elif v.get("type") not in _ALLOWED_WARNING_TYPES:
                bad_warnings.append((v.get("type"), v.get("description")))
    assert errors == [], f"{roundtrip['fixture']}: ERC errors: {errors}"
    assert bad_warnings == [], (
        f"{roundtrip['fixture']}: unexpected ERC warnings: {bad_warnings}"
    )
    assert sorted(notes) == _PIN_NOTES[roundtrip["fixture"]]


def _u1_pcb_pads(pcb_text: str) -> set[str]:
    """Pad numbers of U1's footprint block in the emitted .kicad_pcb."""
    blocks = pcb_text.split("(footprint ")
    for block in blocks[1:]:
        if '(property "Reference" "U1"' in block:
            return set(re.findall(r'\(pad\s+"([^"]+)"', block))
    raise AssertionError("U1 footprint not found in PCB")


def test_every_pad_mapped(roundtrip):
    """Pin/pad coverage cross-check against the emitted BOARD: the symbol's
    pin numbers must exactly cover the footprint's pad numbers, or KiCad's
    net binding silently breaks."""
    pcb_text = Path(roundtrip["files"]["pcb"]).read_text()
    pad_numbers = _u1_pcb_pads(pcb_text)
    pin_numbers = {p.number for p in roundtrip["ext"].pins}
    assert pin_numbers == pad_numbers, (
        f"{roundtrip['fixture']}: symbol pins != PCB pads; "
        f"missing={sorted(pad_numbers - pin_numbers)} "
        f"extra={sorted(pin_numbers - pad_numbers)}"
    )


def test_bank_assignment_stable_across_runs(roundtrip, tmp_path):
    """Determinism acceptance: a fresh build of the same fixture yields a
    byte-identical library + identical bank report."""
    ext, data = load_fixture(roundtrip["fixture"])
    res2 = build_symbol_from_extraction(
        ext, tmp_path / "again.kicad_sym",
        footprint_lib_name=f"kicad_mcp:{data['footprint_catalog_key']}",
    )
    assert res2.ok
    first: SymbolBuildResult = roundtrip["sym_res"]
    assert res2.kicad_sym_bytes == first.kicad_sym_bytes
    assert res2.banks == first.banks
