"""Scaffold the Phase 11 power-component corpus + fetch datasheets.

Creates ``tests/datasets/phase_11/<tier>/<slug>/`` with a ``meta.json`` per
part and a top-level ``corpus.json`` index (mirrors the phase_10b layout),
then attempts to fetch each datasheet PDF via the existing
``kicad_mcp.datasheets`` resolver/fetcher.

Idempotent: existing PDFs are kept; meta.json is only (re)written when
``--rewrite-meta`` is passed. Run from the repo's kicad_mcp/ dir:

    .venv/bin/python scripts/scaffold_phase11_corpus.py [--rewrite-meta] [--no-fetch]

Parts the resolver can't reach (AMS / Microchip / Aerosemi) report ok=False
and are listed in MANUAL_DROPS.md for hand-download.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from kicad_mcp.datasheets import fetch_datasheet

CORPUS_ROOT = Path(__file__).resolve().parent.parent / "tests" / "datasets" / "phase_11"

# Each entry: the full meta.json payload + tier-dir + slug. Pin counts and
# package families are best-known starting values — they get verified during
# ground-truth labeling (M1), not load-bearing for the fetch.
PARTS = [
    # ---- Tier A — canonical / clean ----
    dict(tier_dir="tier_a_canonical", slug="ams1117_33_sot223",
         part_number="AMS1117-3.3", manufacturer="Advanced Monolithic Systems (AMS)",
         package_family="SOT-223", pin_count=3, topology="ldo_fixed",
         edge_case_tags=["fixed_output", "minimal_bom"],
         ultralibrarian_available=False,
         datasheet_url_hint="http://www.advanced-monolithic.com/pdf/ds1117.pdf",
         notes="Simplest possible app circuit: IN + 2 caps + OUT. Off-brand "
               "jellybean — no resolver; URL from vendor site (manual hint)."),
    dict(tier_dir="tier_a_canonical", slug="tlv70033_sot23",
         part_number="TLV70033", manufacturer="Texas Instruments",
         package_family="SOT-23-5", pin_count=5, topology="ldo_fixed",
         edge_case_tags=["fixed_output", "enable_pin"],
         ultralibrarian_available=False,
         # TI files the whole TLV700 series under the family doc tlv700.pdf;
         # tlv70033.pdf does not exist, so seed the hint.
         datasheet_url_hint="https://www.ti.com/lit/ds/symlink/tlv700.pdf",
         notes="Modern tiny fixed LDO; EN pin to tie. Datasheet is the TLV700 "
               "family doc — needs application_hint for the 3.3 V variant."),
    dict(tier_dir="tier_a_canonical", slug="mcp73831_sot23",
         part_number="MCP73831", manufacturer="Microchip",
         package_family="SOT-23-5", pin_count=5, topology="charger_linear",
         edge_case_tags=["prog_resistor", "status_led"],
         ultralibrarian_available=False,
         datasheet_url_hint="https://ww1.microchip.com/downloads/en/DeviceDoc/MCP73831-Family-Data-Sheet-DS20001984H.pdf",
         notes="Ubiquitous 1-cell LiPo charger; PROG resistor sets I_chg, "
               "STAT->LED net. Microchip doc-ID URL (manual hint)."),
    dict(tier_dir="tier_a_canonical", slug="mt3608_sot23",
         part_number="MT3608", manufacturer="Aerosemi",
         package_family="SOT-23-6", pin_count=6, topology="boost",
         edge_case_tags=["feedback_divider", "adjustable_output"],
         ultralibrarian_available=False,
         datasheet_url_hint="https://www.olimex.com/Products/Breadboarding/BB-PWR-3608/resources/MT3608.pdf",
         notes="Hobby-ubiquitous boost; feedback divider sets Vout, inductor "
               "+ Schottky. Off-brand — URL via Olimex mirror (manual hint)."),

    # ---- Tier B — mainstream switchers ----
    dict(tier_dir="tier_b_switchers", slug="tps54331_soic8",
         part_number="TPS54331", manufacturer="Texas Instruments",
         package_family="SOIC-8", pin_count=8, topology="buck_nonsync",
         edge_case_tags=["external_comp", "boot_cap", "feedback_divider",
                         "soft_start_cap"],
         ultralibrarian_available=False,
         notes="Value-rich: external R-C-C comp, BOOT cap, SS cap, EN divider, "
               "FB divider. Primary stress test for recommended_values."),
    dict(tier_dir="tier_b_switchers", slug="lmr33630_hsoic8",
         part_number="LMR33630", manufacturer="Texas Instruments",
         package_family="HSOIC-8", pin_count=8, topology="buck_sync",
         edge_case_tags=["multi_variant", "boot_cap"],
         ultralibrarian_available=False,
         notes="Modern synchronous buck; fewer externals; fixed + adjustable "
               "variants in one doc -> variant hint."),
    dict(tier_dir="tier_b_switchers", slug="tps61235p_qfn",
         part_number="TPS61235P", manufacturer="Texas Instruments",
         package_family="QFN-12", pin_count=12, topology="boost",
         edge_case_tags=["parallel_caps", "exit_criterion"],
         ultralibrarian_available=False,
         notes="EXIT-CRITERION part (PHASES.md). Parallel input/output caps."),
    dict(tier_dir="tier_b_switchers", slug="tps63020_qfn",
         part_number="TPS63020", manufacturer="Texas Instruments",
         package_family="QFN-10", pin_count=10, topology="buck_boost",
         edge_case_tags=["buck_boost", "mode_pins"],
         ultralibrarian_available=False,
         notes="Canonical buck-boost; power-save mode pins."),
    dict(tier_dir="tier_b_switchers", slug="lm317_to220",
         part_number="LM317", manufacturer="Texas Instruments",
         package_family="TO-220", pin_count=3, topology="ldo_adjustable",
         edge_case_tags=["adjustable_divider", "through_hole",
                         "optional_protection_diodes"],
         ultralibrarian_available=False,
         notes="Classic THT adjustable; R1/R2 divider sets Vout; optional "
               "protection diodes. Tests name->number + adjustable divider."),

    # ---- Tier C — harder ----
    dict(tier_dir="tier_c_hard", slug="lm2662_soic8",
         part_number="LM2662", manufacturer="Texas Instruments",
         package_family="SOIC-8", pin_count=8, topology="charge_pump",
         edge_case_tags=["charge_pump", "no_inductor", "flying_cap"],
         ultralibrarian_available=False,
         notes="No inductor -> guards against topology hallucination; flying "
               "cap + reservoir cap."),
    dict(tier_dir="tier_c_hard", slug="bq24074_vqfn16",
         part_number="BQ24074", manufacturer="Texas Instruments",
         package_family="VQFN-16", pin_count=16, topology="charger_powerpath",
         edge_case_tags=["power_path", "multi_status", "set_resistors"],
         ultralibrarian_available=False,
         notes="Denser than MCP73831: ISET/ILIM/TMR resistors, power-path, "
               "multiple status pins."),
    dict(tier_dir="tier_c_hard", slug="tps62840_sot563",
         part_number="TPS62840", manufacturer="Texas Instruments",
         package_family="SOT-563", pin_count=6, topology="buck_sync",
         edge_case_tags=["ultra_low_iq", "mode_pins"],
         ultralibrarian_available=False,
         notes="Tiny ultra-low-Iq buck; MODE/EN pins; fixed + adjustable."),
    dict(tier_dir="tier_c_hard", slug="tps61088_qfn20",
         part_number="TPS61088", manufacturer="Texas Instruments",
         package_family="QFN-20", pin_count=20, topology="boost",
         edge_case_tags=["parallel_caps", "external_comp", "current_sense"],
         ultralibrarian_available=False,
         notes="High-power boost; many parallel caps, compensation network, "
               "current sense."),
    dict(tier_dir="tier_c_hard", slug="tps65263_qfn32",
         part_number="TPS65263", manufacturer="Texas Instruments",
         package_family="QFN-32", pin_count=32, topology="pmic_triple_buck",
         edge_case_tags=["multi_rail", "multi_figure", "disambiguation_required"],
         ultralibrarian_available=False,
         notes="Triple-buck PMIC; MULTIPLE typical-app circuits in one "
               "datasheet -> requires application_hint disambiguator."),
]

META_DEFAULTS = dict(year=None, source_citations=[], datasheet_url_hint=None)


def write_meta(part: dict, rewrite: bool) -> Path:
    part_dir = CORPUS_ROOT / part["tier_dir"] / part["slug"]
    part_dir.mkdir(parents=True, exist_ok=True)
    meta_path = part_dir / "meta.json"
    if meta_path.is_file() and not rewrite:
        return part_dir
    meta = dict(META_DEFAULTS)
    for k in ("part_number", "manufacturer", "package_family", "pin_count",
              "topology", "edge_case_tags", "ultralibrarian_available", "notes"):
        meta[k] = part[k]
    meta["tier"] = part["tier_dir"].split("_", 2)[-1]  # canonical / switchers / hard
    if "datasheet_url_hint" in part:
        meta["datasheet_url_hint"] = part["datasheet_url_hint"]
    meta_path.write_text(json.dumps(meta, indent=2) + "\n")
    return part_dir


def write_corpus_index() -> None:
    index = {"phase": "11", "description": "datasheet typical-app circuit "
             "-> schematic template; power-component corpus", "parts": []}
    for part in PARTS:
        index["parts"].append(dict(
            slug=part["slug"],
            path=f"{part['tier_dir']}/{part['slug']}",
            part_number=part["part_number"],
            manufacturer=part["manufacturer"],
            package_family=part["package_family"],
            pin_count=part["pin_count"],
            topology=part["topology"],
            tier=part["tier_dir"].split("_", 2)[-1],
            edge_case_tags=part["edge_case_tags"],
        ))
    (CORPUS_ROOT / "corpus.json").write_text(json.dumps(index, indent=2) + "\n")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--rewrite-meta", action="store_true")
    ap.add_argument("--no-fetch", action="store_true")
    ap.add_argument("--overwrite", action="store_true")
    args = ap.parse_args()

    CORPUS_ROOT.mkdir(parents=True, exist_ok=True)
    write_corpus_index()

    rows = []
    for part in PARTS:
        part_dir = write_meta(part, args.rewrite_meta)
        pdf_path = part_dir / "datasheet.pdf"
        if args.no_fetch:
            status = "skip-fetch"
            detail = ""
        elif pdf_path.is_file() and not args.overwrite:
            status = "exists"
            detail = f"{pdf_path.stat().st_size} B"
        else:
            res = fetch_datasheet(
                part["part_number"], part["manufacturer"], pdf_path,
                url_hint=part.get("datasheet_url_hint"),
                overwrite=args.overwrite,
            )
            status = "OK" if res.ok else "FAIL"
            detail = (f"{res.bytes_written} B  {res.url}" if res.ok
                      else f"{res.error}")
        rows.append((status, part["slug"], detail))

    print(f"\nPhase 11 corpus @ {CORPUS_ROOT}")
    print(f"{'status':10} {'slug':22} detail")
    print("-" * 90)
    ok = fail = 0
    for status, slug, detail in rows:
        print(f"{status:10} {slug:22} {detail[:60]}")
        if status == "OK" or status == "exists":
            ok += 1
        elif status == "FAIL":
            fail += 1
    print("-" * 90)
    print(f"fetched/present: {ok}   failed: {fail}   total: {len(PARTS)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
