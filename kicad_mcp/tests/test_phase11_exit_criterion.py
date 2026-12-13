"""Phase 11 M5 — exit criterion: circuit -> spec -> build -> ERC/DRC clean.

PHASES.md: "For a small regulator (e.g. TPS61235), datasheet extraction
produces a circuit whose netlist ... passes ERC and DRC with no manual edits
beyond user-supplied input/output connection points." We use the hand-labeled
ground_truth.json as the stand-in for a perfect 11a extraction (the live API
run validates the extractor separately), resolve it through circuit_to_spec
(11b), build a project, and assert ZERO ERC errors + ZERO DRC rule-violations.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project, circuit_to_spec

CORPUS = Path(__file__).parent / "datasets" / "phase_11"

# The full corpus now builds DRC-clean: the footprint catalog covers every
# package family in the corpus (SOIC/QFN + SOT-23/SOT-223/TO-220/SON/DFN/
# SOIC-EP added in the M5 footprint-coverage pass).
ALL_PARTS = [
    "ams1117_33_sot223", "tlv70033_sot23", "mcp73831_sot23", "mt3608_sot23",
    "tps54331_soic8", "lmr33630_hsoic8", "tps61235p_qfn", "tps63020_qfn",
    "lm317_to220", "lm2662_soic8", "bq24074_vqfn16", "tps62840_sot563",
    "tps61088_qfn20", "tps65263_qfn32",
]

kicad_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _find(slug: str) -> Path:
    for d in CORPUS.glob("*/" + slug):
        if (d / "ground_truth.json").is_file():
            return d
    raise AssertionError(f"{slug} not found in corpus")


def _spec_for(slug: str) -> dict:
    part_dir = _find(slug)
    gt = json.loads((part_dir / "ground_truth.json").read_text())
    meta = json.loads((part_dir / "meta.json").read_text())
    primary = gt["primary_part"]
    spec, report = circuit_to_spec(
        gt, {primary: gt["primary_part_pinmap"]},
        packages={primary: gt.get("package")},
        pin_counts={primary: meta.get("pin_count")},
    )
    assert report.ok, f"{slug}: unresolved pins {report.unresolved}"
    return spec


# --- PCB grid placement (unit, no kicad-cli) -------------------------------


def test_circuit_to_spec_assigns_distinct_pcb_positions():
    """Every part gets a distinct at_mm so PCB footprints don't stack (the
    overlap that produced pad-short DRC violations before M5)."""
    spec = _spec_for("tps65263_qfn32")  # 31 parts — the densest
    positions = [tuple(p["at_mm"]) for p in spec["parts"]]
    assert len(positions) == len(set(positions)), "duplicate PCB positions"


# --- exit criterion (kicad-cli) --------------------------------------------


@kicad_cli
@pytest.mark.slow   # SR-1732: minutes on sch_gd; the per-PR board half is the corpus DRC test
def test_tps61235p_exit_criterion(tmp_path: Path):
    """The named exit-criterion part: ERC + DRC clean end-to-end."""
    from kicad_mcp.cli import KiCadCli
    spec = _spec_for("tps61235p_qfn")
    # SR-999: pinned to legacy. Measured on 81b5027b, legacy is ERC-clean on
    # tps61235p_qfn (0 violations) while sch_gd emits a `pin_not_connected`
    # ERROR — an electrically incomplete schematic, a REAL sch_gd defect
    # tracked in SR-999 for the SR-710 owners, not a stale expectation.
    res = build_project(spec, tmp_path, project_name="tps61235p", strict_footprints=True)
    cli = KiCadCli()

    erc = cli.erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0, erc.stderr
    errors = [v for s in erc.report.get("sheets", [])
              for v in s.get("violations", []) if v.get("severity") == "error"]
    assert not errors, f"ERC errors: {[v['type'] for v in errors]}"

    drc = cli.drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                  schematic_parity=False)
    assert drc.returncode == 0
    violations = drc.report.get("violations", []) or []
    assert not violations, (
        f"DRC violations: {sorted({v['type'] for v in violations})} "
        f"(unconnected_items on the unrouted board are expected and separate)"
    )


# SR-1732: these two were one test on the LEGACY writer, pinned there for speed. On sch_gd a
# schematic build of this corpus is minutes per part (tps54331_soic8 took 1 h 43 min under
# load), so the halves are split by what they verify: the BOARD's DRC needs no schematic and
# stays per-PR (schematic=False, SR-1728 — the board is engine-independent); the schematic's
# ERC runs on sch_gd in the nightly `slow` lane.

@kicad_cli
@pytest.mark.parametrize("slug", ALL_PARTS)
def test_full_corpus_boards_are_drc_clean(slug: str, tmp_path: Path):
    """Every corpus part's board builds with 0 DRC violations."""
    from kicad_mcp.cli import KiCadCli
    res = build_project(_spec_for(slug), tmp_path, project_name=slug,
                        strict_footprints=True, schematic=False)
    drc = KiCadCli().drc(res["files"]["pcb"], report_path=tmp_path / "drc.json",
                         schematic_parity=False)
    assert drc.returncode == 0
    violations = drc.report.get("violations", []) or []
    assert not violations, f"{slug} DRC violations: {sorted({v['type'] for v in violations})}"


@kicad_cli
@pytest.mark.slow
@pytest.mark.parametrize("slug", ALL_PARTS)
def test_full_corpus_schematics_are_erc_clean(slug: str, tmp_path: Path):
    """Every corpus part's schematic (sch_gd) emits with 0 ERC errors."""
    from kicad_mcp.cli import KiCadCli
    res = build_project(_spec_for(slug), tmp_path, project_name=slug, strict_footprints=True)
    erc = KiCadCli().erc(res["files"]["sch"], report_path=tmp_path / "erc.json")
    assert erc.returncode == 0, erc.stderr
    errors = [v for s in erc.report.get("sheets", [])
              for v in s.get("violations", []) if v.get("severity") == "error"]
    assert not errors, f"{slug} ERC errors: {[v['type'] for v in errors]}"
