"""Part-number -> manufacturer inference, the token-cost estimate, and ``GeneratePartResult``.

Split out of :mod:`generate_part` (SR-1788); re-exported there.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from silkrein.parts.extraction.bench_cost import usage_usd
from silkrein.parts.extraction.model_config import DEFAULT_EXTRACTION_MODEL

# Part-number prefix → manufacturer string for the datasheet resolver.
# Order matters: longer / more-specific prefixes are checked first inside
# :func:`infer_manufacturer`.  These don't have to be exhaustive — wrong
# guesses surface as fetch failures the agent can retry with an explicit
# manufacturer override, not as silent mismatches.
PREFIX_MANUFACTURERS: list[tuple[str, str]] = [
    # Texas Instruments — most prolific by part-number prefix variety.
    ("LM", "Texas Instruments"),
    ("SN", "Texas Instruments"),
    ("TPS", "Texas Instruments"),
    ("TLV", "Texas Instruments"),
    ("UCC", "Texas Instruments"),
    ("OPA", "Texas Instruments"),
    ("INA", "Texas Instruments"),
    ("ADS", "Texas Instruments"),
    ("DAC", "Texas Instruments"),
    ("CD4", "Texas Instruments"),
    ("CD7", "Texas Instruments"),
    ("TL", "Texas Instruments"),
    ("MSP", "Texas Instruments"),
    # ST Microelectronics.
    ("STM", "STMicroelectronics"),
    ("STSPIN", "STMicroelectronics"),
    ("L78", "STMicroelectronics"),
    ("L79", "STMicroelectronics"),
    ("M27", "STMicroelectronics"),
    # NOTE: LM3xxx parts exist at both TI and ST. TI dominates the LM-series
    # by volume (LM317 / LM386 / LM358 / LM741…), so we route all "LM" → TI
    # and require callers to pass manufacturer="STMicroelectronics" for the
    # rare ST variants. Don't add an "LM3" prefix here — it would be longer
    # than "LM" and hijack TI parts under length-descending matching.
    # ON Semi (formerly Motorola).
    ("MMBT", "ON Semi"),
    ("MMBF", "ON Semi"),
    ("MMSZ", "ON Semi"),
    ("NCP", "ON Semi"),
    ("MC", "ON Semi"),
    ("2N", "ON Semi"),
    # NXP / Freescale.
    ("MIMX", "NXP"),
    ("LPC", "NXP"),
    ("MK", "NXP"),
    ("S9KEAZ", "NXP"),
    # Xilinx / AMD.
    ("XC7", "Xilinx"),
    ("XC6", "Xilinx"),
    ("XC3", "Xilinx"),
    ("XCV", "Xilinx"),
    ("XCS", "Xilinx"),
    # Diodes Inc.
    ("BAT", "Diodes Inc"),
    ("BAS", "Diodes Inc"),
    ("BAV", "Diodes Inc"),
    ("SS1", "Diodes Inc"),  # 1A Schottky family
    ("SS2", "Diodes Inc"),
    ("1N", "Diodes Inc"),   # generic 1Nxxx — Diodes covers most modern variants
    # Analog Devices (incl Linear Tech).
    ("AD", "Analog Devices"),
    ("LTC", "Analog Devices"),
    ("MAX", "Analog Devices"),  # Maxim was absorbed
    ("LT", "Analog Devices"),
    # Microchip.
    ("ATMEGA", "Microchip"),
    ("ATTINY", "Microchip"),
    ("PIC", "Microchip"),
    ("AT", "Microchip"),
    # Infineon (mostly unresolvable due to revision suffixes; here for completeness).
    ("IRF", "Infineon"),
    ("BSC", "Infineon"),
    ("IPP", "Infineon"),
    # --- wireless / radio silicon (BLE / Wi-Fi / cellular / LoRa / GNSS) ---
    # STM32WB/WL/WBA need no entry — the "STM" prefix already routes them to ST.
    # Nordic Semiconductor — nRF5x/nRF9x SoCs + nPM PMICs.
    ("NRF", "Nordic Semiconductor"),
    ("NPM", "Nordic Semiconductor"),
    # Silicon Labs — EFR32 wireless SoCs, EFM32/EFM8 MCUs, Si-series radios/
    # clocks/sensors/isolators, CP210x USB-UART bridges, xGM pre-cert modules.
    ("EFR32", "Silicon Labs"),
    ("EFM32", "Silicon Labs"),
    ("EFM8", "Silicon Labs"),
    ("EFP", "Silicon Labs"),
    ("SI4", "Silicon Labs"),
    ("SI5", "Silicon Labs"),
    ("SI7", "Silicon Labs"),
    ("SI8", "Silicon Labs"),
    ("CP21", "Silicon Labs"),
    ("BGM", "Silicon Labs"),
    ("MGM", "Silicon Labs"),
    ("ZGM", "Silicon Labs"),
    ("BGX", "Silicon Labs"),
    # Espressif — ESP32*/ESP8266*/ESP-C/S/H SoCs + WROOM/WROVER modules.
    ("ESP", "Espressif"),
    # u-blox — cellular (SARA/LARA/LENA), short-range (NINA/ANNA/ODIN),
    # GNSS (ZED/NEO/LEA). NOTE: "MAX" (GNSS) is intentionally omitted — it
    # collides with Maxim/ADI; "SAM" too — it collides with Microchip SAM MCUs.
    ("SARA", "u-blox"),
    ("LARA", "u-blox"),
    ("LENA", "u-blox"),
    ("NINA", "u-blox"),
    ("ANNA", "u-blox"),
    ("ODIN", "u-blox"),
    ("ZED", "u-blox"),
    ("NEO", "u-blox"),
    ("LEA", "u-blox"),
    # Ambiq — Apollo ultra-low-power MCUs (orderable code "AMA…").
    ("APOLLO", "Ambiq"),
    ("AMA", "Ambiq"),
    # Qualcomm — QCA (Wi-Fi/BT), QCC/CSR (Bluetooth audio), QCN.
    ("QCA", "Qualcomm"),
    ("QCC", "Qualcomm"),
    ("QCN", "Qualcomm"),
    ("CSR", "Qualcomm"),
    # Semtech — LoRa transceivers (SX126x/127x/128x) + LoRa Edge (LR11xx).
    ("SX12", "Semtech"),
    ("SX13", "Semtech"),
    ("LR11", "Semtech"),
]


def infer_manufacturer(part_number: str) -> Optional[str]:
    """Guess the manufacturer from the part-number's leading letters.

    Returns ``None`` when no prefix matches — caller should require an
    explicit ``manufacturer`` argument in that case rather than picking
    a default.

    Heuristic order matters: longer prefixes (``MMBT`` > ``MM`` > ``M``)
    should be checked first, which the :data:`PREFIX_MANUFACTURERS` table
    enforces by sort order. Wrong guesses fail loudly when the fetcher
    can't resolve a URL — they don't produce a silently-wrong PDF.
    """
    if not part_number:
        return None
    pn = part_number.upper().strip()
    # Sort prefixes by length descending so MMBT beats MM beats M.
    for prefix, mfg in sorted(PREFIX_MANUFACTURERS, key=lambda p: -len(p[0])):
        if pn.startswith(prefix):
            return mfg
    return None


def _slugify_part_number(part_number: str) -> str:
    """``"STM32F407VET6"`` → ``"STM32F407VET6"``; ``"LM358 (SOIC)"`` →
    ``"LM358_SOIC"``. Used to name output directories and look up
    checkpoint files."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", part_number.strip()).strip("_") or "part"


# --- token cost estimation -------------------------------------------------


def _estimate_cost_usd(
    *, input_tokens: int, output_tokens: int,
    cache_read_tokens: int, cache_creation_tokens: int,
    model: str = DEFAULT_EXTRACTION_MODEL,
) -> float:
    """What the passes cost at the list price of ``model``, by the bench's price
    table. An estimate: the bill is the authority."""
    return usage_usd(
        model, input_tokens=input_tokens, output_tokens=output_tokens,
        cache_read_tokens=cache_read_tokens, cache_creation_tokens=cache_creation_tokens)


# --- result type -----------------------------------------------------------


@dataclass
class GeneratePartResult:
    """Outcome of :func:`generate_part` — what the agent gets back."""

    ok: bool
    part_number: str
    source: str = ""  # "checkpoint" | "local_pdf" | "fetched_pdf"
    kicad_mod_path: Optional[Path] = None
    kicad_sym_path: Optional[Path] = None
    kicad_3d_path: Optional[Path] = None
    kicad_3d_source: Optional[str] = None   # "kicad_bundled" | "ul_on_disk" | "ul_inline" | "user"
    pdf_path: Optional[Path] = None
    checkpoint_path: Optional[Path] = None
    family_canonical: Optional[str] = None
    family_matched: Optional[str] = None
    ref_prefix: Optional[str] = None
    pin_count: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0
    estimated_cost_usd: float = 0.0
    wall_seconds: float = 0.0
    warnings: list[str] = field(default_factory=list)
    error: Optional[str] = None
    # Datasheet-fidelity verdict for extraction-built footprints (issue SR-86):
    #   {"status": "diffed", "fidelity": "exact|close|mismatch",
    #    "reference_source": ..., "reference_path": ..., "checks": [...]}
    #   {"status": "no_reference", "detail": ...}   — nothing to diff against;
    #     hook for the later confidence/abstain session.
    #   {"status": "reference_is_source", ...}       — the emitted footprint IS
    #     vendor CAD (kicad_builtin / LCSC / UL / DigiKey tiers).
    #   {"status": "error", ...}                     — diff itself failed.
    fidelity: Optional[dict] = None
    # Role-banking report (SR-87) copied from SymbolBuildResult.banks. None when
    # the legacy alternate-L/R layout ran (small parts / multi-unit path /
    # banking="off") or when no symbol was built; otherwise the
    # BankingReport.to_dict() payload — ordered ``banks`` with per-bank side
    # assignments, ``port_groups``, ``other_pins`` (rule misses), ``counts``.
    banks: Optional[dict] = None
    # number -> the datasheet's name, for the pins drawn under another one: an
    # op-amp's IN1- is drawn as "-" (SymbolBuildResult.pin_renames).
    pin_renames: dict[str, str] = field(default_factory=dict)
    # Structured manufacturability/fidelity verdict for the emitted footprint
    # (issue SR-86). Aggregates the graphics-aware validator (pad overlaps,
    # missing courtyard, silk-over-pad, missing copper) and kicad-cli DRC
    # hard violations into one typed block:
    #   {"ok": bool, "checks": [{"check", "severity", "ok", "source",
    #    "detail", "pad_a"?, "pad_b"?}, ...]}
    # ``ok`` is True iff no failing check was found. This is in ADDITION to
    # the flattened human-readable lines in ``warnings``.
    compliance: Optional[dict] = None
    # Issue #463: set when the datasheet printed no land pattern and the lands
    # were calculated from its package drawing per IPC-7351 — density level,
    # every input, each fillet achieved (``land_pattern_calc`` report).
    land_pattern: dict | None = None
    # #575: was this part confirmed against anything? One answer for a caller who
    # would otherwise have to combine ok, fidelity and compliance:
    #   {"status": "confirmed" | "unconfirmed" | "contradicted",
    #    "reasons": [str], "reference": {...} | None}
    # ``contradicted`` also sets ok=False; ``unconfirmed`` does not, it says a
    # person has to compare the part with the datasheet.
    verification: dict | None = None
    # The footprint's copy in the shared library (``library_dir``), when it was put there.
    library_mod_path: Path | None = None

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "part_number": self.part_number,
            "source": self.source,
            "kicad_mod_path": str(self.kicad_mod_path) if self.kicad_mod_path else None,
            "kicad_sym_path": str(self.kicad_sym_path) if self.kicad_sym_path else None,
            "kicad_3d_path": str(self.kicad_3d_path) if self.kicad_3d_path else None,
            "kicad_3d_source": self.kicad_3d_source,
            "pdf_path": str(self.pdf_path) if self.pdf_path else None,
            "checkpoint_path": str(self.checkpoint_path) if self.checkpoint_path else None,
            "family_canonical": self.family_canonical,
            "family_matched": self.family_matched,
            "ref_prefix": self.ref_prefix,
            "pin_count": self.pin_count,
            "tokens": {
                "input": self.input_tokens,
                "output": self.output_tokens,
                "cache_read": self.cache_read_tokens,
                "cache_creation": self.cache_creation_tokens,
            },
            "estimated_cost_usd": round(self.estimated_cost_usd, 4),
            "wall_seconds": round(self.wall_seconds, 2),
            "warnings": list(self.warnings),
            "error": self.error,
            "fidelity": self.fidelity,
            "banks": self.banks,
            "pin_renames": dict(self.pin_renames),
            "compliance": self.compliance,
            "land_pattern": self.land_pattern,
            "verification": self.verification,
        }
