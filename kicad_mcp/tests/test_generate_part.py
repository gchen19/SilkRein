"""Tests for kicad_mcp.extraction.generate_part — the three-tier orchestrator.

Tier 1 (checkpoint hit) and Tier 2 (local PDF) are exercised end-to-end
against the committed corpus. Tier 3 (fetch + extract) is mocked — the
test suite must never hit the network or burn API tokens, and the real
fetch path is already covered by tests/test_datasheets.py.
"""
from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import patch

import pytest

from kicad_mcp.extraction import (
    FootprintExtraction, GeneratePartResult, Pad, Pin, generate_part,
    infer_manufacturer,
)
from kicad_mcp.extraction.models import BodyDimensions

from ._no_network import lcsc_has_no_match


@pytest.fixture(autouse=True)
def _offline():
    with lcsc_has_no_match():
        yield


_BANKING_FIXTURES = Path(__file__).parent / "datasets" / "symbol_banking"


# --- prefix → manufacturer inference ---------------------------------------


@pytest.mark.parametrize(
    "part,expected",
    [
        ("LM358", "Texas Instruments"),
        ("SN7400", "Texas Instruments"),
        ("TPS61235", "Texas Instruments"),
        ("STM32F407VET6", "STMicroelectronics"),
        ("MMBT3904", "ON Semi"),
        ("2N3904", "ON Semi"),
        ("NCP1117", "ON Semi"),
        ("MIMXRT1062DVL6A", "NXP"),
        ("XC7A35T-1CPG236I", "Xilinx"),
        ("BAT54", "Diodes Inc"),
        ("1N4148", "Diodes Inc"),
        ("MAX38641", "Analog Devices"),
        ("ATMEGA328P", "Microchip"),
        # --- wireless / radio silicon ---
        ("NRF52840", "Nordic Semiconductor"),
        ("nRF9160", "Nordic Semiconductor"),
        ("NPM1300", "Nordic Semiconductor"),
        ("EFR32MG24B220F1536IM48", "Silicon Labs"),
        ("EFM32GG990F1024", "Silicon Labs"),
        ("CP2102N-A02-GQFN28", "Silicon Labs"),
        ("SI7021-A20", "Silicon Labs"),
        ("ESP32-C6", "Espressif"),
        ("ESP8266EX", "Espressif"),
        ("SARA-R510M8S", "u-blox"),
        ("NINA-B306", "u-blox"),
        ("ZED-F9P", "u-blox"),
        ("NEO-M8N", "u-blox"),
        ("APOLLO4", "Ambiq"),
        ("AMA3B1KK-KBR", "Ambiq"),
        ("QCC5124", "Qualcomm"),
        ("CSR8675", "Qualcomm"),
        ("SX1262", "Semtech"),
        ("LR1110", "Semtech"),
        # STM32 wireless still routes through the ST "STM" prefix.
        ("STM32WB55CGU6", "STMicroelectronics"),
        # Collision guard: "MAX" stays Maxim/ADI (u-blox MAX GNSS omitted).
        ("MAX32660", "Analog Devices"),
        ("", None),
        ("ZZZZ-NOTAREAL-PART", None),
    ],
)
def test_infer_manufacturer(part, expected):
    assert infer_manufacturer(part) == expected


def test_infer_manufacturer_longer_prefix_wins():
    """MMBT should win over MC (both prefix entries route to ON Semi here,
    but the principle holds: longer specific prefixes mask shorter generic
    ones in the sort-by-length ordering)."""
    assert infer_manufacturer("MMBT3904") == "ON Semi"
    # Verify a longer-specific-prefix case where order genuinely matters.
    # ATMEGA is longer than AT — both map to Microchip but the longer one
    # is what should be matched.
    assert infer_manufacturer("ATMEGA328P") == "Microchip"


# --- tier 1: checkpoint hit ------------------------------------------------


def test_generate_part_tier1_lm358_checkpoint_hit(tmp_path: Path):
    """LM358 has a committed checkpoint — zero token cost, both files emitted."""
    out_dir = tmp_path / "out"
    result = generate_part(
        "LM358", out_dir=out_dir, allow_fetch=False,
    )
    assert isinstance(result, GeneratePartResult)
    assert result.ok is True, result.error
    assert result.source == "checkpoint"
    assert result.checkpoint_path and result.checkpoint_path.is_file()
    assert result.kicad_mod_path and result.kicad_mod_path.is_file()
    assert result.kicad_sym_path and result.kicad_sym_path.is_file()
    assert result.family_canonical == "SOIC-8"
    assert result.family_matched == "SOIC"
    assert result.ref_prefix == "U"
    assert result.pin_count == 8
    # Zero token spend — checkpoint hit, no API call.
    assert result.input_tokens == 0
    assert result.output_tokens == 0
    assert result.estimated_cost_usd == 0.0


def test_generate_part_tier1_to_dict_roundtrip(tmp_path: Path):
    """to_dict() output is JSON-serializable and lossless for the consumer."""
    result = generate_part("LM358", out_dir=tmp_path, allow_fetch=False)
    d = result.to_dict()
    # JSON-serializable.
    text = json.dumps(d)
    parsed = json.loads(text)
    assert parsed["ok"] is True
    assert parsed["source"] == "checkpoint"
    assert parsed["pin_count"] == 8
    assert parsed["tokens"]["input"] == 0


def test_generate_part_emits_footprint_lib_linkage(tmp_path: Path):
    """The .kicad_sym should reference the .kicad_mod via the lib namespace,
    so KiCad's footprint-to-symbol binding resolves out of the box."""
    out_dir = tmp_path / "lm358"
    result = generate_part(
        "LM358", out_dir=out_dir, allow_fetch=False,
        footprint_lib_namespace="my_test_lib",
    )
    assert result.ok
    sym_text = result.kicad_sym_path.read_text()
    # The Footprint property should carry "my_test_lib:LM358_SOIC-8"
    assert 'my_test_lib:LM358' in sym_text or 'my_test_lib:' in sym_text


def test_generate_part_emits_modern_footprint_format(tmp_path: Path):
    """SR-564: the emitted ``.kicad_mod`` must be a ``(footprint …)`` block.

    Some sources write the KiCad-5 ``(module …)`` form, which
    ``authoring/library_footprint.build_catalog_entry`` refuses — so a
    "successfully generated" part was unusable by ``build_project``
    (FootprintResolutionError). SR-494 fixed this for the LCSC backend only;
    the extraction generator now runs the same ``kicad-cli fp upgrade`` on
    its freshly written ``.pretty`` (all tiers — this exercises the
    zero-cost checkpoint tier).
    """
    result = generate_part("LM358", out_dir=tmp_path / "out", allow_fetch=False)
    assert result.ok, result.error
    text = result.kicad_mod_path.read_text()
    head = text.lstrip().split("(", 2)[1].split()[0]
    assert head == "footprint", (
        f"emitted .kicad_mod head token is {head!r} (legacy KiCad-5 form?) — "
        f"build_project's build_catalog_entry refuses anything but a "
        f"'(footprint …)' block. Warnings: {result.warnings}"
    )
    # And the authoring layer's actual gatekeeper accepts it — this is the
    # exact call that raised FootprintResolutionError before the fix.
    from kicad_mcp.authoring.library_footprint import build_catalog_entry
    entry = build_catalog_entry(
        f"{result.kicad_mod_path.stem}:{result.kicad_mod_path.stem}",
        result.kicad_mod_path,
    )
    assert entry.get("pads"), f"catalog entry has no pads: {entry.keys()}"


# --- SR-87: role-banking report surfaced through generate_part --------------


def _write_mcu_checkpoint(corpus_root: Path) -> str:
    """Seed a tier-1 checkpoint from the mcu48_qfn banking fixture so
    generate_part resolves it with zero network/API cost. Pads are
    synthesized as a square QFN ring (1:1 with pin numbers) and the extra
    QFN geometry fields the footprint dispatcher needs are filled in."""
    data = json.loads((_BANKING_FIXTURES / "mcu48_qfn.json").read_text())
    pins = [Pin(**p) for p in data["pins"]]
    per = 12
    # Pin 49 is the exposed pad: in the middle, not on top of pin 37.
    pads = [Pad(number=pins[48].number, position_mm=[0.0, 0.0],
                size_mm=[4.0, 4.0], shape="rect")]
    for i, p in enumerate(pins[:48]):
        side, k = i // per, i % per
        off = (k - (per - 1) / 2) * 0.5
        # 3.4 mm out: at 3.0 the rows' last pads overlapped in the corners.
        # Counter-clockwise from the top of the left side, as a QFN is numbered.
        pos = {0: [-3.4, off], 1: [off, 3.4], 2: [3.4, -off]}.get(side, [-off, -3.4])
        pads.append(Pad(number=p.number, position_mm=pos,
                        size_mm=[0.3, 0.3], shape="rect"))
    ext = FootprintExtraction(
        part_number=data["part_number"],
        package_family=data["package_family"],
        pin_count=data["pin_count"],
        pads=pads, pins=pins,
        pitch_mm=0.5, body_mm=BodyDimensions(length=7.0, width=7.0),
    )
    ck_dir = corpus_root / "extraction_checkpoints"
    ck_dir.mkdir(parents=True, exist_ok=True)
    (ck_dir / "mcu48demo.extraction.json").write_text(
        json.dumps({"ok": True, "extraction": ext.model_dump()}))
    return data["part_number"]


def test_generate_part_surfaces_banking_report(tmp_path: Path):
    """A mid-size MCU checkpoint auto-banks; the classification report — with
    per-bank side assignments — rides out on GeneratePartResult.banks and its
    JSON-serializable to_dict()."""
    corpus = tmp_path / "corpus"
    part = _write_mcu_checkpoint(corpus)
    result = generate_part(
        part, out_dir=tmp_path / "out", corpus_root=corpus,
        allow_fetch=False, allow_extract=False, allow_kicad_lib=False,
        attach_3d=False,
    )
    assert result.ok, result.error
    assert result.source == "checkpoint"
    assert result.banks is not None
    # Side assignments: power rails top, ground bottom, control on the left.
    side_of = {b["bank"]: b["side"] for b in result.banks["banks"]}
    assert side_of["power"] == "T"
    assert side_of["ground"] == "B"
    assert side_of["control"] == "L"
    # Port groups split across the L/R columns, none silently dropped.
    assert set(result.banks["port_groups"]) == {"PA", "PB", "PC"}
    assert result.banks["other_pins"] == []
    assert result.banks["counts"]["power"] == 5
    assert result.banks["counts"]["ground"] == 5
    # to_dict() carries banks and stays JSON round-trippable.
    d = result.to_dict()
    assert json.loads(json.dumps(d))["banks"] == result.banks


def test_generate_part_returns_the_datasheet_names_of_renamed_pins(tmp_path: Path):
    """An op-amp's IN1- is drawn as "-"; the caller wires by the datasheet's name (#758)."""
    result = generate_part("LM358", out_dir=tmp_path, allow_fetch=False)
    want = {"1": "OUT1", "2": "IN1-", "3": "IN1+", "5": "IN2+", "6": "IN2-", "7": "OUT2"}
    assert want.items() <= result.pin_renames.items()
    assert json.loads(json.dumps(result.to_dict()))["pin_renames"] == result.pin_renames


def test_generate_part_banking_off_suppresses_report(tmp_path: Path):
    """banking='off' forces the legacy alternate-L/R layout: no banks report,
    even for a mid-size part that would otherwise auto-bank."""
    corpus = tmp_path / "corpus"
    part = _write_mcu_checkpoint(corpus)
    result = generate_part(
        part, out_dir=tmp_path / "out", corpus_root=corpus,
        allow_fetch=False, allow_extract=False, allow_kicad_lib=False,
        attach_3d=False, banking="off",
    )
    assert result.ok, result.error
    assert result.banks is None
    assert result.to_dict()["banks"] is None


# --- refusal paths (no checkpoint, no PDF, fetch/extract disabled) --------


def test_generate_part_refuses_when_fetch_and_extract_both_disabled(tmp_path: Path):
    """No checkpoint hit + both fetch + extract disabled → structured refusal."""
    result = generate_part(
        "MYSTERY_CHIP_THAT_DOES_NOT_EXIST",
        out_dir=tmp_path,
        allow_fetch=False, allow_extract=False,
    )
    assert result.ok is False
    assert result.kicad_mod_path is None
    assert result.kicad_sym_path is None
    assert "allow_fetch=False" in (result.error or "") or "allow_extract=False" in (result.error or "")


def test_generate_part_refuses_no_manufacturer_for_unknown_prefix(tmp_path: Path):
    """When prefix doesn't map to a known manufacturer AND user doesn't pass
    one explicitly, fetch tier refuses cleanly rather than guessing wildly."""
    result = generate_part(
        "ZZWEIRD123",  # no known prefix
        out_dir=tmp_path,
        allow_fetch=True, allow_extract=True,
    )
    assert result.ok is False
    assert "manufacturer" in (result.error or "").lower()


# --- tier 3: fetch path (mocked — never hits network) ---------------------


def test_generate_part_tier3_fetch_path_calls_resolver(tmp_path: Path):
    """When neither tier 1 nor 2 hits, the fetcher is invoked with the
    correct (part_number, manufacturer) pair derived from prefix inference.
    We mock the fetcher itself so no network IO happens."""
    out_dir = tmp_path / "lm317_fresh"
    # LM317 isn't in the corpus and isn't checkpointed.
    # Mock the datasheets.fetch_datasheet call to return failure cleanly.
    with patch("kicad_mcp.extraction.generate_part.datasheets.fetch_datasheet") as mock_fetch:
        from kicad_mcp.datasheets import FetchResult
        mock_fetch.return_value = FetchResult(
            ok=False, url="https://fake/lm317.pdf",
            error="mocked: no real fetch in test suite",
        )
        result = generate_part(
            "LM317",
            out_dir=out_dir,
            corpus_root=tmp_path / "empty_corpus",  # ensure no tier 1/2 hit
            allow_fetch=True,
            allow_extract=True,
            # Disable tier-4 to keep the assertion below focused on tier 3.
            # Without this the LCSC backend would (correctly) succeed on
            # LM317 and the test's "result.ok is False" assertion would
            # become wrong-for-the-right-reason.
            allow_lcsc_fallback=False,
            # KiCad stock libs carry LM317 complete (tier 1.5); disable so the
            # cascade reaches the tier-3 fetch this test exercises.
            allow_kicad_lib=False,
        )
    # Fetch was invoked with the inferred manufacturer.
    assert mock_fetch.called
    call_kwargs = mock_fetch.call_args
    # Inspect either positional or kwargs.
    args, kwargs = call_kwargs.args, call_kwargs.kwargs
    invoked_part, invoked_mfg = args[0], args[1]
    assert invoked_part == "LM317"
    assert invoked_mfg == "Texas Instruments"  # inferred from "LM" prefix
    # Result should propagate the mocked fetch failure as a structured error.
    assert result.ok is False
    assert "fetch failed" in (result.error or "").lower() or "mocked" in (result.error or "").lower()


def test_generate_part_explicit_manufacturer_overrides_inference(tmp_path: Path):
    """When manufacturer is passed explicitly, it must be used verbatim —
    not auto-replaced by prefix inference."""
    out_dir = tmp_path / "explicit"
    with patch("kicad_mcp.extraction.generate_part.datasheets.fetch_datasheet") as mock_fetch:
        from kicad_mcp.datasheets import FetchResult
        mock_fetch.return_value = FetchResult(
            ok=False, url="", error="mocked",
        )
        generate_part(
            "MMBT3904",
            manufacturer="ROHM Semiconductor",  # not the auto-inferred ON Semi
            out_dir=out_dir,
            corpus_root=tmp_path / "empty",
            # Same as above: focus the assertion on tier-3 behavior; tier-4
            # would (correctly) find MMBT3904 on LCSC, and KiCad stock libs
            # (tier 1.5) carry it complete — disable both.
            allow_lcsc_fallback=False,
            allow_kicad_lib=False,
        )
    assert mock_fetch.call_args.args[1] == "ROHM Semiconductor"
