"""SR-229 — ``build_project`` places multi-unit symbol instances.

Closes the loop PR SR-226 had to hand-assemble: generated multi-unit symbol
(+ footprint) → spec with ONE entry PER UNIT sharing a ref →
``build_project`` → ``kicad-cli sch erc`` zero errors, with exactly ONE
footprint per ref on the PCB and every unit's pins mapped to that
footprint's pads.

Spec model (aligned with the greenfield motif-library convention —
``PartSpec.unit``, shared ref, ``emit_part_symbol`` carrying ``(unit N)``):

  - a part entry may declare ``unit``; N entries sharing a ref, each with a
    distinct explicit unit, place the N units of one physical part;
  - ``parse_spec`` accepts duplicate refs IFF every entry of the group
    declares a distinct explicit unit and the group agrees on
    footprint/value/symbol; anything else stays a loud ``ValueError``;
  - ``build_sch`` keys placement state by a per-instance alias
    (``<ref>#u<unit>``) and restores the real shared Reference at emission;
  - ``build_pcb`` collapses the group to ONE footprint (lowest-unit entry
    is the deterministic source of truth).

The ERC gate here mirrors ``test_symbol_erc_roundtrip_multiunit.py`` (the
PR SR-226 hand-assembled version) but drives the real ``build_project`` path.
"""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import (
    FOOTPRINT_CATALOG,
    PartSpec,
    build_pcb,
    footprint_parts,
    multi_unit_refs,
    parse_spec,
)
from kicad_mcp.authoring.sch_writer import build_sch
from kicad_mcp.cli import KiCadCli
from kicad_mcp.extraction import FootprintExtraction, Pad, Pin
from kicad_mcp.extraction.symbol_build import build_symbol_from_extraction
from kicad_mcp.symbols import PinSpec, classify_banks
from kicad_mcp.symbols.generators import _extract_symbol_blocks

need_kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH",
)

_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"
# The three PR SR-226 multi-unit goldens.
_MU_FIXTURES = ("mcu100_lqfp.json", "bga84_ioflat.json", "soc65_nc_ep.json")
_ALLOWED_WARNING_TYPES = {"isolated_pin_label"}
#: The notes a sheet must carry (#743), and no others: the fixtures do not say what these
#: pins are for.
_PIN_NOTES: dict[str, list[str]] = {
    "mcu100_lqfp.json": ["CHECK U1 pin 97 (VREF+): purpose not known, wiring not checked"],
    "soc65_nc_ep.json": ["CHECK U1 pin 56 (VREF+): purpose not known, wiring not checked"],
}


# --- parse_spec: ref+unit spec model ----------------------------------------


def _mu_spec_parts(**overrides):
    base = [
        {"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": 1},
        {"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": 2},
    ]
    for k, v in overrides.items():
        base[1][k] = v
    return base


def test_parse_spec_accepts_distinct_units_sharing_ref():
    c = parse_spec({"parts": _mu_spec_parts(), "nets": []})
    assert [(p.ref, p.unit) for p in c.parts] == [("U1", 1), ("U1", 2)]
    assert multi_unit_refs(c.parts) == {"U1"}


def test_parse_spec_rejects_dup_ref_without_units():
    bad = {"parts": [
        {"ref": "U1", "value": "X", "footprint": "SOIC-8"},
        {"ref": "U1", "value": "X", "footprint": "SOIC-8"},
    ], "nets": []}
    with pytest.raises(ValueError, match="duplicate reference"):
        parse_spec(bad)


def test_parse_spec_rejects_dup_ref_with_partial_units():
    """One entry with a unit + one without = a genuine duplicate mistake."""
    bad = {"parts": [
        {"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": 1},
        {"ref": "U1", "value": "X", "footprint": "SOIC-8"},
    ], "nets": []}
    with pytest.raises(ValueError, match="duplicate reference"):
        parse_spec(bad)


def test_parse_spec_rejects_same_unit_twice():
    with pytest.raises(ValueError, match="unit 1 declared twice"):
        parse_spec({"parts": _mu_spec_parts(unit=1), "nets": []})


@pytest.mark.parametrize("field,val", [
    ("footprint", "SOIC-14"),
    ("value", "Y"),
    ("symbol", "Device:R"),
])
def test_parse_spec_rejects_contradictory_group_fields(field, val):
    with pytest.raises(ValueError, match=f"contradictory {field}"):
        parse_spec({"parts": _mu_spec_parts(**{field: val}), "nets": []})


def test_parse_spec_wants_the_pin_in_a_decouples_targeting_multi_unit():
    """#1176: the pin says which unit is meant, the bare ref does not."""
    cap = {"ref": "C1", "value": "100n", "footprint": "0402"}
    spec = parse_spec({"parts": [*_mu_spec_parts(), {**cap, "decouples": "U1.8"}], "nets": []})
    assert spec.parts[-1].decouples == "U1.8"
    with pytest.raises(ValueError, match="multi-unit part"):
        parse_spec({"parts": [*_mu_spec_parts(), {**cap, "decouples": "U1"}], "nets": []})


def test_footprint_parts_picks_lowest_unit_in_spec_order():
    parts = [
        PartSpec(ref="U1", value="X", footprint="SOIC-8", unit=3),
        PartSpec(ref="R1", value="1k", footprint="0603"),
        PartSpec(ref="U1", value="X", footprint="SOIC-8", unit=1),
    ]
    out = footprint_parts(parts)
    assert [(p.ref, p.unit) for p in out] == [("U1", 1), ("R1", 1)]


# --- build_pcb: ONE footprint per ref ---------------------------------------


def test_build_pcb_emits_one_footprint_for_multi_unit_ref(tmp_path):
    spec = {
        "parts": _mu_spec_parts() + [
            {"ref": "R1", "value": "1k", "footprint": "0603"},
        ],
        "nets": [
            # Pins from BOTH units land on the same footprint's pads.
            {"name": "VCC", "nodes": [["U1", "8"], ["R1", "1"]]},
            {"name": "OUT", "nodes": [["U1", "1"], ["R1", "2"]]},
            {"name": "GND", "nodes": [["U1", "4"]]},
        ],
    }
    out = tmp_path / "mu.kicad_pcb"
    build_pcb(spec, out)
    text = out.read_text()
    assert text.count("(footprint ") == 2  # U1 once + R1 once
    assert text.count('(property "Reference" "U1"') == 1
    # All netted pads of BOTH units are on the single U1 footprint.
    for net in ("VCC", "OUT", "GND"):
        assert f'"{net}"' in text


# --- guards: loud NotImplementedError on the unsupported paths --------------


_DUALGATE_BLOCK = """(symbol "TestLib:DUALGATE"
  (property "Reference" "U" (at 0 0 0))
  (symbol "DUALGATE_1_1"
    (rectangle (start -5.08 -5.08) (end 5.08 5.08))
    (pin input line (at -7.62 2.54 0) (length 2.54)
      (name "A" (effects)) (number "1" (effects)))
    (pin output line (at 7.62 0 180) (length 2.54)
      (name "Y" (effects)) (number "2" (effects))))
  (symbol "DUALGATE_2_1"
    (rectangle (start -5.08 -5.08) (end 5.08 5.08))
    (pin input line (at -7.62 2.54 0) (length 2.54)
      (name "A" (effects)) (number "3" (effects)))
    (pin output line (at 7.62 0 180) (length 2.54)
      (name "Y" (effects)) (number "4" (effects)))))"""


def test_build_sch_sch_gd_engine_builds_per_unit_entries(tmp_path):
    """SR-1038: sch_gd builds the SR-229 per-unit form. The emitted file carries
    the REAL shared Reference on one ``(symbol …)`` block per unit — never a
    ``#u`` placement alias — so KiCad ties the instances into one component."""
    spec = {
        "parts": [
            {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
             "footprint": "SOIC-8", "unit": 1},
            {"ref": "U1", "value": "DG", "symbol": "TestLib:DUALGATE",
             "footprint": "SOIC-8", "unit": 2},
            {"ref": "R1", "value": "10k", "footprint": "0402"},
        ],
        "nets": [
            {"name": "A2B", "nodes": [["U1", "2"], ["U1", "3"]]},
            {"name": "OUT", "nodes": [["U1", "4"], ["R1", "1"]]},
        ],
        "_lib_symbols": {"TestLib:DUALGATE": _DUALGATE_BLOCK},
    }
    out = tmp_path / "x.kicad_sch"
    r = build_sch(spec, out, engine="sch_gd")
    assert r.get("sheet_uuid")
    text = out.read_text()
    assert "#u" not in text, "placement alias leaked into the emitted file"
    assert text.count('(reference "U1")') == 2
    assert "(unit 1)" in text and "(unit 2)" in text


def test_build_project_hierarchical_rejects_multi_unit(tmp_path):
    """SR-2433: the refusal is per REF — units of one part spread across sheets —
    and names the ref and the sheets. (It used to refuse any hierarchy that
    held a multi-unit part at all, SR-229 v1.)"""
    parts = _mu_spec_parts()
    parts[0]["sheet"] = "a"
    parts[1]["sheet"] = "b"
    with pytest.raises(NotImplementedError, match="multi-unit") as exc:
        build_project({"parts": parts, "nets": []}, tmp_path,
                      project_name="mu")
    assert "U1 spans ['a', 'b']" in str(exc.value)
    assert not list(tmp_path.glob("mu.*")), "refused before any file was written"


def test_build_project_board_only_split_units_warn_instead(tmp_path):
    """(c) SR-1889: a board-only build writes no hierarchy, so the split-units
    refusal is a warning there, never a raise."""
    parts = _mu_spec_parts()
    parts[0]["sheet"] = "a"
    parts[1]["sheet"] = "b"
    r = build_project({"parts": parts, "nets": []}, tmp_path,
                      project_name="mu", schematic=False)
    assert r["ok"] is True
    (w,) = [w for w in r["warnings"] if "U1 spans ['a', 'b']" in w]
    assert w.startswith("schematic=False:") and "multi-sheet" in w
    assert (tmp_path / "mu.kicad_pcb").exists()


# --- SR-2433: a multi-unit ref is ONE atom of the sheet plan --------------------

_MCP6004 = {"value": "MCP6004", "symbol": "Amplifier_Operational:MCP6004",
            "footprint": "Package_SO:SOIC-14_3.9x8.7mm_P1.27mm"}
_ATTINY = {"ref": "U2", "value": "ATtiny85", "symbol": "MCU_Microchip_ATtiny:ATtiny85-20S",
           "footprint": "Package_SO:SOIC-8_3.9x4.9mm_P1.27mm"}


def _stock_libs_present() -> bool:
    from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
    try:
        SymbolCatalog().ensure(_MCP6004["symbol"])
        SymbolCatalog().ensure(_ATTINY["symbol"])
    except Exception:
        return False
    return True


need_stock_libs = pytest.mark.skipif(
    not _stock_libs_present(), reason="KiCad stock symbol libraries not installed")


def _afe_mcu_spec() -> dict:
    """A quad op-amp (four buffers + its supply unit) with its passives on ``afe``
    and an MCU reading the four outputs on ``mcu``. Unit 5 declares NO sheet — it
    inherits its siblings' (SR-2433 rule 1)."""
    def r(n):
        return {"ref": f"R{n}", "value": "10k", "symbol": "Device:R",
                "footprint": "Resistor_SMD:R_0603_1608Metric", "sheet": "afe"}
    parts = [{"ref": "U1", **_MCP6004, "unit": u, "sheet": "afe"} for u in (1, 2, 3, 4)]
    parts.append({"ref": "U1", **_MCP6004, "unit": 5})
    parts += [r(n) for n in range(1, 9)]
    parts.append({"ref": "C1", "value": "100nF", "symbol": "Device:C",
                  "footprint": "Capacitor_SMD:C_0603_1608Metric", "sheet": "afe"})
    parts.append({**_ATTINY, "sheet": "mcu"})
    parts.append({"ref": "C2", "value": "100nF", "symbol": "Device:C",
                  "footprint": "Capacitor_SMD:C_0603_1608Metric", "sheet": "mcu"})
    nets = [
        {"name": "+3V3", "nodes": [["U1", "4"], ["C1", "1"], ["U2", "8"], ["C2", "1"]]},
        {"name": "GND", "nodes": [["U1", "11"], ["C1", "2"], ["R2", "2"], ["R4", "2"],
                                  ["R6", "2"], ["R8", "2"], ["U2", "4"], ["C2", "2"]]},
    ]
    # per channel: IN -> +in, FB divider on -in, OUT crosses to the MCU
    for ch, (inp, neg, out, rin, rfb, mcu_pin) in enumerate(
            [("3", "2", "1", "R1", "R2", "5"), ("5", "6", "7", "R3", "R4", "6"),
             ("10", "9", "8", "R5", "R6", "7"), ("12", "13", "14", "R7", "R8", "2")], 1):
        nets += [{"name": f"IN{ch}", "nodes": [["U1", inp], [rin, "1"]]},
                 {"name": f"FB{ch}", "nodes": [["U1", neg], [rin, "2"], [rfb, "1"]]},
                 {"name": f"OUT{ch}", "nodes": [["U1", out], ["U2", mcu_pin]]}]
    return {"parts": parts, "nets": nets}


def _erc_errors(sch: Path, out: Path) -> list[tuple]:
    r = KiCadCli().erc(sch, out / "erc.json")
    return [(v.get("type"), v.get("description"))
            for sheet in (r.report or {}).get("sheets", [])
            for v in sheet.get("violations", []) if v.get("severity") == "error"]


@need_kicad_cli
@need_stock_libs
def test_build_project_multi_unit_on_one_sheet_builds_the_hierarchy(tmp_path):
    """(a) SR-2433: every unit of U1 on ``afe`` (unit 5 by inheritance), the MCU on
    ``mcu`` → two sub-sheets, ERC 0 errors, netlist partition exact — the build
    the SR-229 v1 gate refused for the quad op-amp alone."""
    result = build_project(_afe_mcu_spec(), tmp_path, project_name="mu")
    assert result["ok"] is True
    subs = {s["name"]: s for s in result["files"]["sub_sheets"]}
    assert sorted(subs) == ["afe", "mcu"]
    afe = Path(subs["afe"]["path"]).read_text()
    mcu = Path(subs["mcu"]["path"]).read_text()
    # all five units of U1 drawn on the afe sheet, none on the mcu sheet
    assert afe.count('(property "Reference" "U1"') == 5
    for u in (1, 2, 3, 4, 5):
        assert f"\t\t(unit {u})\n" in afe
    assert '(property "Reference" "U1"' not in mcu
    assert '(property "Reference" "U2"' in mcu
    assert "#u" not in afe
    np_ = result["netlist_partition"]
    assert np_["checked"] is True and np_["ok"] is True, np_
    assert np_["merged"] == [] and np_["split"] == [] and np_.get("renamed", []) == []
    assert _erc_errors(Path(result["files"]["sch"]), tmp_path) == []
    # the board still carries ONE footprint for the ref
    pcb = Path(result["files"]["pcb"]).read_text()
    assert pcb.count('(property "Reference" "U1"') == 1
    # the OUTn nets cross sheets; the supply rails are power symbols, flagged once
    assert "OUT1" in result["files"].get("cross_sheet_nets", {}) or \
        afe.count('(global_label "OUT1"') == 1


@need_stock_libs
def test_build_project_multi_unit_units_spanning_sheets_is_refused_by_name(tmp_path):
    """(b) SR-2433: units 1-2 on ``afe``, 3-5 on ``mcu`` → refused, naming U1 and both
    sheets, before any file is written."""
    spec = _afe_mcu_spec()
    for p in spec["parts"]:
        if p["ref"] == "U1" and p.get("unit", 1) >= 3:
            p["sheet"] = "mcu"
    with pytest.raises(NotImplementedError, match="multi-sheet") as exc:
        build_project(spec, tmp_path, project_name="mu")
    assert "U1 spans ['afe', 'mcu']" in str(exc.value)
    assert not list(tmp_path.glob("mu.*"))


def test_unify_multi_unit_sheets_inherits_and_reports_conflicts():
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.multi_unit_sheets import (
        multi_unit_sheet_conflicts,
        unify_multi_unit_sheets,
    )
    # one declared sheet → the sheet-less unit inherits; subsystem unified too
    c = parse_spec({"parts": [
        {"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": 1, "sheet": "afe",
         "subsystem": "amp"},
        {"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": 2},
        {"ref": "R1", "value": "1k", "footprint": "0402"},
    ], "nets": []})
    assert multi_unit_sheet_conflicts(c.parts) == {}
    u = unify_multi_unit_sheets(c)
    assert [(p.ref, p.unit, p.sheet, p.subsystem) for p in u.parts] == [
        ("U1", 1, "afe", "amp"), ("U1", 2, "afe", "amp"), ("R1", 1, None, None)]
    # nothing to do → the same object (byte-identical flat builds)
    assert unify_multi_unit_sheets(u) is u
    flat = parse_spec({"parts": _mu_spec_parts(), "nets": []})
    assert unify_multi_unit_sheets(flat) is flat
    # two declared sheets → a conflict, left exactly as written
    parts = _mu_spec_parts()
    parts[0]["sheet"], parts[1]["sheet"] = "b", "a"
    k = parse_spec({"parts": parts, "nets": []})
    assert multi_unit_sheet_conflicts(k.parts) == {"U1": ["a", "b"]}
    assert [p.sheet for p in unify_multi_unit_sheets(k).parts] == ["b", "a"]


def test_partitioner_moves_a_multi_unit_ref_as_one_atom():
    """SR-2433 ask 2: a flat spec with subsystems auto-partitions with the quad
    op-amp whole on one sheet — and the units stay units (the partitioner used
    to rebuild PartSpec by hand and dropped ``unit``)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.multi_unit_sheets import unify_multi_unit_sheets
    from kicad_mcp.authoring.sch.partition import partition_subsystems_to_sheets
    parts = [{"ref": "U1", "value": "X", "footprint": "SOIC-8", "unit": u,
              "subsystem": "amp" if u == 1 else None} for u in (1, 2, 3)]
    parts += [{"ref": f"R{n}", "value": "1k", "footprint": "0402", "subsystem": "amp"}
              for n in range(1, 4)]
    parts += [{"ref": f"C{n}", "value": "1n", "footprint": "0402", "subsystem": "mcu"}
              for n in range(1, 4)]
    c = unify_multi_unit_sheets(parse_spec({"parts": parts, "nets": []}))
    out = partition_subsystems_to_sheets(c, force_own_sheet={"amp", "mcu"})
    by_ref = {}
    for p in out.parts:
        by_ref.setdefault(p.ref, []).append((p.unit, p.sheet))
    assert by_ref["U1"] == [(1, "amp"), (2, "amp"), (3, "amp")]
    assert {s for _, s in by_ref["C1"]} == {"mcu"}


def test_build_multi_sheet_project_refuses_split_units_for_direct_callers(tmp_path):
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch.hierarchy import build_multi_sheet_project
    parts = _mu_spec_parts()
    parts[0]["sheet"], parts[1]["sheet"] = "a", "b"
    spec = {"parts": parts, "nets": []}
    with pytest.raises(ValueError, match=r"U1 spans \['a', 'b'\]"):
        build_multi_sheet_project(parse_spec(spec), tmp_path, project_name="mu",
                                  spec_dict=spec)


# --- the SR-226 goldens: generated symbol → spec → build_project → ERC --------


def _load_fixture(name: str) -> FootprintExtraction:
    data = json.loads((_FIXTURES / name).read_text())
    pins = [Pin(**p) for p in data["pins"]]
    return FootprintExtraction(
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


def _build_multiunit_lib(ext: FootprintExtraction, out_dir: Path):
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


def _synth_catalog_pads(numbers: list[str]):
    """Plain SMD pad grid carrying the extraction's pad numbers (incl. BGA
    alphanumerics). Geometry is arbitrary — the assertions are netlist-level
    (pad↔net mapping), not DRC-level."""
    n = len(numbers)
    cols = math.ceil(math.sqrt(n))
    return [
        (num, (c * 2.0 - cols, r * 2.0 - cols), (1.0, 1.0))
        for i, num in enumerate(numbers)
        for r, c in (divmod(i, cols),)
    ]


@pytest.fixture(scope="module", params=_MU_FIXTURES)
def built(request, tmp_path_factory):
    """Generated multi-unit symbol + synthetic footprint → one-entry-per-unit
    spec → build_project."""
    fx_name = request.param
    ext = _load_fixture(fx_name)
    td = tmp_path_factory.mktemp(f"bp_mu_{Path(fx_name).stem}")
    lib_id, block, res = _build_multiunit_lib(ext, td)
    assert res.unit_count > 1, "fixtures must trigger the multi-unit split"

    fp_key = f"TEST-MU-{Path(fx_name).stem}"
    FOOTPRINT_CATALOG[fp_key] = {
        "pads": _synth_catalog_pads([p.number for p in ext.pads]),
        "attr": "smd",
        "namespace": f"kicad_mcp:{fp_key}",
    }
    request.addfinalizer(lambda: FOOTPRINT_CATALOG.pop(fp_key, None))

    pin_specs = [
        PinSpec(p.number, p.name or p.number, p.function or "unclassified")
        for p in ext.pins
    ]
    bank_of = {bp.spec.number: bp.bank for bp in classify_banks(pin_specs)}
    vcc = sorted(n for n, b in bank_of.items() if b == "power")
    gnd = sorted(n for n, b in bank_of.items() if b == "ground")
    assert vcc and gnd

    spec = {
        "parts": [
            {"ref": "U1", "value": ext.part_number, "footprint": fp_key,
             "symbol": lib_id, "unit": u}
            for u in range(1, res.unit_count + 1)
        ],
        "nets": [
            {"name": "VCC", "nodes": [["U1", n] for n in vcc]},
            {"name": "GND", "nodes": [["U1", n] for n in gnd]},
        ],
        "_lib_symbols": {lib_id: block},
    }
    out = td / "proj"
    result = build_project(spec, out, project_name="mu")
    return {
        "fixture": fx_name, "ext": ext, "res": res, "lib_id": lib_id,
        "spec": spec, "out": out, "result": result,
        "vcc": vcc, "gnd": gnd, "tmp": td,
    }


def test_build_project_places_every_unit(built):
    sch_text = Path(built["result"]["files"]["sch"]).read_text()
    lib_id = built["lib_id"]
    # One placed (symbol …) per unit, all sharing Reference U1.
    assert sch_text.count(f'(lib_id "{lib_id}")') == built["res"].unit_count
    assert sch_text.count('(property "Reference" "U1"') == built["res"].unit_count
    for u in range(1, built["res"].unit_count + 1):
        assert f"\t\t(unit {u})\n" in sch_text
    # lib_symbols carries the definition ONCE.
    assert sch_text.count(f'(symbol "{lib_id}"') == 1


def test_build_project_one_footprint_per_ref(built):
    pcb_text = Path(built["result"]["files"]["pcb"]).read_text()
    assert pcb_text.count("(footprint ") == 1
    assert pcb_text.count('(property "Reference" "U1"') == 1
    # Every extraction pad appears exactly once on that footprint …
    for p in built["ext"].pads:
        assert pcb_text.count(f'(pad "{p.number}" ') == 1
    # … and the netted pins of ALL units map onto its pads.
    import re
    pad_nets: dict[str, str] = {}
    for m in re.finditer(
        r'\(pad "([^"]+)" [^\n]*\n(?:[^\n]*\n)*?\s*\(net \d+ "([^"]*)"\)',
        pcb_text,
    ):
        pad_nets[m.group(1)] = m.group(2)
    for n in built["vcc"]:
        assert pad_nets.get(n) == "VCC", f"pad {n} not on VCC"
    for n in built["gnd"]:
        assert pad_nets.get(n) == "GND", f"pad {n} not on GND"


def test_build_project_multiunit_deterministic(built, tmp_path_factory):
    """Same spec, fresh dir → byte-identical .kicad_sch (deterministic
    UUIDs; the alias model must not introduce ordering nondeterminism)."""
    td = tmp_path_factory.mktemp(f"det_{Path(built['fixture']).stem}")
    r2 = build_project(built["spec"], td / "proj", project_name="mu")
    a = Path(built["result"]["files"]["sch"]).read_text()
    b = Path(r2["files"]["sch"]).read_text()
    assert a == b


@need_kicad_cli
def test_build_project_multiunit_erc_zero_errors(built):
    """The gate: kicad-cli sch erc on the build_project output — zero
    errors, warnings restricted to the CLAUDE.md-expected kinds."""
    out = built["out"]
    cli = KiCadCli()
    r = cli.erc(Path(built["result"]["files"]["sch"]), out / "erc.json")
    errors, bad_warnings, notes = [], [], []
    for sheet in (r.report or {}).get("sheets", []):
        for v in sheet.get("violations", []):
            if v.get("severity") == "error":
                errors.append((v.get("type"), v.get("description")))
            elif v.get("type") == "generic-warning":
                notes.append(v.get("description"))
            elif v.get("type") not in _ALLOWED_WARNING_TYPES:
                bad_warnings.append((v.get("type"), v.get("description")))
    assert errors == [], f"{built['fixture']}: ERC errors: {errors}"
    assert bad_warnings == [], (
        f"{built['fixture']}: unexpected ERC warnings: {bad_warnings}"
    )
    assert sorted(notes) == _PIN_NOTES.get(built["fixture"], [])
