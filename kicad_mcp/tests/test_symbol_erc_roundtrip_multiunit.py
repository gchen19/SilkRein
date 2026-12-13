"""ERC round-trip gate for banked MULTI-UNIT symbols (SR-87 session 2).

Generated multi-unit symbol → hand-assembled test sheet (one placed
instance per unit, sharing one reference) → ``kicad-cli sch erc`` zero
errors + full pin/pad coverage cross-check + determinism.

Why hand-assembled instead of ``build_project``: the authoring spec path
cannot place multi-unit instances yet — ``parse_spec`` rejects duplicate
references (pcb_writer.py, ``seen_refs``) and the schematic writer keys
placement/net state by ref, but a multi-unit part needs one PartSpec per
placed unit ALL sharing the same ref. The consumption primitives below
(``emit_part_symbol`` honouring ``PartSpec.unit`` + ``SymbolCatalog``
``preloaded``) are the same ones the writer uses, so the ERC gate
exercises the real emission path; only the sheet scaffolding is local.

Sheet construction per fixture:
  - every supply-bank pin gets a ``power:VCC`` symbol on its tip (all
    rails merge onto one VCC net — fine for the gate, the single-unit
    round-trip does the same), grounds get ``power:GND``;
  - one ``power:PWR_FLAG`` on the VCC net and one on GND so KiCad's
    ``power_pin_not_driven`` sees a driver — the ERC trap the power
    unit's ``power_in`` typing exists for;
  - every other pin gets a ``(no_connect)`` marker.

The mandatory EYEBALL gate (render_schematic + look) runs out-of-band —
see kicad_mcp/renders/schematic/<date>/multi-unit-banking/ — because pin
orientation is the LIMITATIONS.md blind spot ERC can't see.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec
from kicad_mcp.authoring.project_writer import build_pro
from kicad_mcp.authoring.sch.emit import emit_no_connect, emit_part_symbol
from kicad_mcp.authoring.sch.constants import KICAD_SCH_FORMAT_VERSION
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.power_symbols import emit_power_symbol
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch.uuids import deterministic_uuid
from kicad_mcp.authoring.symbol_lib import SymbolNotFound
from kicad_mcp.cli import KiCadCli
from kicad_mcp.extraction import FootprintExtraction, Pad, Pin
from kicad_mcp.extraction.symbol_build import (
    SymbolBuildResult, build_symbol_from_extraction,
)
from kicad_mcp.symbols import PinSpec, classify_banks, lay_out_banked_units
from kicad_mcp.symbols.generators import _extract_symbol_blocks

need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH",
)

_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"
_MU_FIXTURES = ("mcu100_lqfp.json", "bga84_ioflat.json", "soc65_nc_ep.json")
_ALLOWED_WARNING_TYPES = {"isolated_pin_label"}

_SHEET_UUID = "11111111-2222-3333-4444-555555555555"
GRID = 2.54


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


def _snap(v: float) -> float:
    return round(v / GRID) * GRID


def assemble_multiunit_sheet(
    ext: FootprintExtraction, lib_id: str, block: str, unit_count: int,
) -> str:
    """One placed instance per unit (shared ref U1), power symbols +
    PWR_FLAGs on the power unit's pins, no_connect markers everywhere else.
    Deterministic: seeded UUIDs, sorted emission order."""
    catalog = SymbolCatalog(preloaded={lib_id: block})
    catalog.ensure(lib_id)
    for pw in ("power:VCC", "power:GND", "power:PWR_FLAG"):
        try:
            catalog.ensure(pw)
        except SymbolNotFound:
            pytest.skip(f"KiCad stock power library ({pw}) not installed")

    pin_specs = [
        PinSpec(p.number, p.name or p.number, p.function or "unclassified")
        for p in ext.pins
    ]
    layouts, _report = lay_out_banked_units(pin_specs)
    assert len(layouts) == unit_count
    bank_of = {bp.spec.number: bp.bank for bp in classify_banks(pin_specs)}

    # Place units left-to-right, spaced by their body extents.
    parts: list[PartSpec] = []
    overrides: list[tuple] = []
    x_edge = 40.0
    for u, layout in enumerate(layouts, start=1):
        cx = _snap(x_edge + layout.body_half_width + 20.0)
        cy = _snap(150.0)
        parts.append(PartSpec(
            ref="U1", value=ext.part_number, footprint="none",
            symbol=lib_id, unit=u, at_mm=(cx, cy),
        ))
        # Explicit per-unit Reference/Value anchors: the default
        # property_offsets uses the WHOLE-symbol bbox (not unit-aware), which
        # drops the text onto the pin field for tall units. Stack both above
        # the unit, clear of top pins + their power symbols.
        has_top = any(lp.side == "T" for lp in layout.pins)
        top_y = cy - layout.body_half_height - (
            (2.54 + 6 * GRID) if has_top else 2 * GRID)
        left_x = cx - layout.body_half_width
        overrides.append((
            (left_x, top_y - GRID, "left"),      # Reference
            (left_x, top_y, "left"),             # Value
        ))
        x_edge = cx + layout.body_half_width + 20.0

    symbols: list[str] = []
    power_syms: list[str] = []
    no_connects: list[str] = []
    first_flag_pos: dict[str, tuple[float, float]] = {}
    for part, prop_override in zip(parts, overrides):
        symbols.append(emit_part_symbol(
            part, _SHEET_UUID, catalog, prop_overrides=prop_override))
        for num in catalog.pin_numbers(lib_id, part.unit):
            pos = pin_world_position(part, num, catalog)
            bank = bank_of[num]
            if bank == "power":
                power_syms.append(emit_power_symbol(
                    "power:VCC", "VCC", pos, 0,
                    deterministic_uuid(f"pwrsym/{num}"), _SHEET_UUID,
                    seed=f"V{num}", outward=(0.0, -1.0),
                ))
                first_flag_pos.setdefault("VCC", pos)
            elif bank == "ground":
                power_syms.append(emit_power_symbol(
                    "power:GND", "GND", pos, 0,
                    deterministic_uuid(f"gndsym/{num}"), _SHEET_UUID,
                    seed=f"G{num}", outward=(0.0, 1.0),
                ))
                first_flag_pos.setdefault("GND", pos)
            else:
                no_connects.append(emit_no_connect(
                    pos, deterministic_uuid(f"nc/{num}")))
    # One driver flag per rail net, co-located with the first pin of the
    # rail (coincident pin tips connect).
    for net in sorted(first_flag_pos):
        power_syms.append(emit_power_symbol(
            "power:PWR_FLAG", net, first_flag_pos[net], 0,
            deterministic_uuid(f"flag/{net}"), _SHEET_UUID,
            seed=f"F{net}", outward=(0.0, -1.0),
        ))

    lines: list[str] = []
    lines.append("(kicad_sch")
    lines.append(f"\t(version {KICAD_SCH_FORMAT_VERSION})")
    lines.append('\t(generator "kicad_mcp")')
    lines.append('\t(generator_version "0.2")')
    lines.append(f'\t(uuid "{_SHEET_UUID}")')
    lines.append('\t(paper "A2")')
    lines.append("\t(lib_symbols")
    lines.extend(catalog.all_blocks())
    lines.append("\t)")
    lines.extend(no_connects)
    lines.extend(power_syms)
    lines.extend(symbols)
    lines.append("\t(sheet_instances")
    lines.append('\t\t(path "/"')
    lines.append('\t\t\t(page "1")')
    lines.append("\t\t)")
    lines.append("\t)")
    lines.append("\t(embedded_fonts no)")
    lines.append(")")
    return "\n".join(lines) + "\n"


def build_multiunit_lib(
    ext: FootprintExtraction, out_dir: Path,
) -> tuple[str, str, SymbolBuildResult]:
    res = build_symbol_from_extraction(ext, out_dir / "sym.kicad_sym")
    assert res.ok, res.error
    blocks = _extract_symbol_blocks((out_dir / "sym.kicad_sym").read_text())
    assert len(blocks) == 1
    (name, block), = blocks.items()
    # Embedded lib_symbols entries need the library-qualified name (the
    # repo-known fatal naming rule — bare names silently break pin binding).
    lib_id = f"{name}:{name}"
    block = block.replace(f'(symbol "{name}"', f'(symbol "{lib_id}"', 1)
    return lib_id, block, res


@pytest.fixture(scope="module", params=_MU_FIXTURES)
def roundtrip(request, tmp_path_factory):
    fx_name = request.param
    ext, _data = load_fixture(fx_name)
    td = tmp_path_factory.mktemp(f"mu_{Path(fx_name).stem}")
    lib_id, block, res = build_multiunit_lib(ext, td)
    assert res.unit_count > 1, "fixtures must trigger the multi-unit split"
    sheet = assemble_multiunit_sheet(ext, lib_id, block, res.unit_count)
    sch = td / "mu_rt.kicad_sch"
    sch.write_text(sheet)
    # Companion project file: carries the repo-standard ``lib_symbol_issues``
    # ERC suppression (the schematic inlines its lib_symbols verbatim; the
    # sym-lib-table is a lookup index we don't ship — see project_writer's
    # Phase 4d-trace-tighten-8 rationale).
    build_pro(td / "mu_rt.kicad_pro", sheet_uuid=_SHEET_UUID)
    return {
        "fixture": fx_name, "ext": ext, "res": res,
        "lib_id": lib_id, "block": block, "sch": sch, "tmp": td,
    }


def test_multiunit_plan_shape(roundtrip):
    res: SymbolBuildResult = roundtrip["res"]
    units = res.banks["units"]
    assert [u["unit"] for u in units] == list(range(1, res.unit_count + 1))
    assert units[-1]["role"] == "power"
    expectations = {
        "mcu100_lqfp.json": ["misc", "io", "io", "power"],
        "bga84_ioflat.json": ["misc", "io", "io", "power"],
        "soc65_nc_ep.json": ["misc", "io", "power"],
    }
    assert [u["role"] for u in units] == expectations[roundtrip["fixture"]]


def test_every_pin_in_exactly_one_unit(roundtrip):
    """Pin/pad coverage cross-check: the union of per-unit pins equals the
    extraction's pad numbers — KiCad's footprint binding needs every pad
    reachable from exactly one placed unit."""
    catalog = SymbolCatalog(
        preloaded={roundtrip["lib_id"]: roundtrip["block"]})
    res: SymbolBuildResult = roundtrip["res"]
    seen: list[str] = []
    for u in range(1, res.unit_count + 1):
        seen.extend(catalog.pin_numbers(roundtrip["lib_id"], u))
    pad_numbers = {p.number for p in roundtrip["ext"].pads}
    assert len(seen) == len(set(seen)), "a pin appears in two units"
    assert set(seen) == pad_numbers, (
        f"{roundtrip['fixture']}: units don't cover pads; "
        f"missing={sorted(pad_numbers - set(seen))[:5]} "
        f"extra={sorted(set(seen) - pad_numbers)[:5]}"
    )


@need_kicad_cli
def test_erc_zero_errors(roundtrip):
    """The gate: kicad-cli sch erc on the assembled multi-unit sheet — zero
    errors, warnings restricted to the CLAUDE.md-expected kinds."""
    td = roundtrip["tmp"]
    cli = KiCadCli()
    r = cli.erc(roundtrip["sch"], td / "erc.json")
    report = r.report or {}
    errors, bad_warnings = [], []
    for sheet in report.get("sheets", []):
        for v in sheet.get("violations", []):
            if v.get("severity") == "error":
                errors.append((v.get("type"), v.get("description")))
            elif v.get("type") not in _ALLOWED_WARNING_TYPES:
                bad_warnings.append((v.get("type"), v.get("description")))
    assert errors == [], f"{roundtrip['fixture']}: ERC errors: {errors}"
    assert bad_warnings == [], (
        f"{roundtrip['fixture']}: unexpected ERC warnings: {bad_warnings}"
    )


def test_sheet_assembly_deterministic(roundtrip):
    ext, _ = load_fixture(roundtrip["fixture"])
    res: SymbolBuildResult = roundtrip["res"]
    sheet2 = assemble_multiunit_sheet(
        ext, roundtrip["lib_id"], roundtrip["block"], res.unit_count)
    assert sheet2 == roundtrip["sch"].read_text()
