"""Phase 5 fabrication-package tests.

Two tiers of coverage:

1. **Lightweight** — emit from a Phase 4b-2 example (voltage_divider). Small
   board, fast, doesn't need KiCad GUI or a live IPC. Verifies the orchestrator
   wires every CLI primitive together and the manifest's integrity contract.

2. **Heavy / real-world** — emit from solar_charger. 115 parts, 4 copper
   layers, exercises the zip bundler, 3D export, multi-BOM variants, and
   the gerber-count sanity check. Skipped if solar_charger's pcb file
   isn't on disk.

Solar_charger lives in the repo but may be absent in CI. The smaller
voltage_divider example is committed under ``kicad_mcp/examples/phase_4b_2/``
so it's always available.
"""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
from pathlib import Path

import pytest
from silkrein.fab.drill_census import excellon_plating, pcb_hole_census

from kicad_mcp.manufacturing import (
    FabPackage, bom_variants_supported, export_fab_package,
)


# --- paths ------------------------------------------------------------------

REPO_ROOT = Path(__file__).resolve().parent.parent
DIVIDER_PROJECT = REPO_ROOT / "examples" / "phase_4b_2" / "voltage_divider.kicad_pro"
SOLAR_CHARGER = Path(__file__).resolve().parents[2] / "solar_charger"


def _require_file(p: Path) -> None:
    if not p.is_file():
        pytest.skip(f"test fixture missing: {p}")


def _assert_manifest_matches_disk(pkg: FabPackage) -> None:
    """Every entry's hash and size, recomputed from the file it names."""
    manifest = json.loads(Path(pkg.manifest_path).read_text())
    assert manifest["files"], "the manifest lists nothing"
    for f in manifest["files"]:
        data = (pkg.out_dir / f["path"]).read_bytes()
        assert f["sha256"] == hashlib.sha256(data).hexdigest(), f["path"]
        assert f["size_bytes"] == len(data), f["path"]


# --- lightweight: Phase 4b voltage divider ---------------------------------


@pytest.fixture(scope="module")
def divider_bundle(tmp_path_factory) -> FabPackage:
    """Export once per module; individual tests assert against the same bundle."""
    _require_file(DIVIDER_PROJECT)
    out = tmp_path_factory.mktemp("divider_fab")
    return export_fab_package(
        DIVIDER_PROJECT,
        out,
        name="voltage_divider",
        bom_variants=["raw"],     # small board, skip vendor variants
        include_3d=False,         # 3D on an empty-outline board can fail
    )


def test_divider_package_ok(divider_bundle: FabPackage):
    # A board with no Edge.Cuts outline may report errors on some exports,
    # but the orchestrator should at least get through gerbers + BOM + POS.
    # We verify categories separately rather than demanding pkg.ok across
    # the board.
    assert divider_bundle.files, "no files emitted at all"


def test_divider_manifest_shape(divider_bundle: FabPackage):
    manifest = json.loads(Path(divider_bundle.manifest_path).read_text())
    for key in ("project_name", "generated_at", "kicad_version", "source", "files"):
        assert key in manifest, f"manifest missing {key}"
    _assert_manifest_matches_disk(divider_bundle)
    for f in manifest["files"]:
        assert f["category"] in {"gerbers", "drill", "pos", "bom", "pdf", "3d", "drc",
                                 "stackup", "meta"}


def test_divider_bom_emitted(divider_bundle: FabPackage):
    boms = divider_bundle.file_by_category("bom")
    assert any(f.path == "bom.csv" for f in boms), f"no bom.csv in {[f.path for f in boms]}"
    bom_path = divider_bundle.out_dir / "bom.csv"
    content = bom_path.read_text()
    # Divider has 2 resistors → BOM has the header + at least 1 data row
    assert len(content.splitlines()) >= 2
    assert "R1" in content or "R2" in content


# --- heavy: solar_charger ---------------------------------------------------


@pytest.fixture(scope="module")
def solar_bundle(tmp_path_factory) -> FabPackage:
    if not (SOLAR_CHARGER / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger repo copy not present")
    out = tmp_path_factory.mktemp("solar_fab")
    return export_fab_package(
        SOLAR_CHARGER,
        out,
        name="solar_charger",
        bom_variants=["raw", "jlcpcb", "lcsc"],
        include_3d=True,
        zip_bundle=True,
    )


def test_solar_bundle_clean(solar_bundle: FabPackage):
    assert solar_bundle.ok, f"errors: {solar_bundle.errors}"


def test_solar_bundle_covers_every_category(solar_bundle: FabPackage):
    cats = {f.category for f in solar_bundle.files}
    expected = {"gerbers", "drill", "pos", "bom", "pdf", "3d", "meta"}
    assert expected.issubset(cats), f"missing categories: {expected - cats}"


# What a fab needs of a 4-layer board, and the function KiCad states in each file.
SOLAR_GERBERS = {
    "F_Cu.gtl": "Copper,L1,Top", "In1_Cu.g1": "Copper,L2,Inr",
    "In2_Cu.g2": "Copper,L3,Inr", "B_Cu.gbl": "Copper,L4,Bot",
    "F_Mask.gts": "Soldermask,Top", "B_Mask.gbs": "Soldermask,Bot",
    "F_Paste.gtp": "Paste,Top", "B_Paste.gbp": "Paste,Bot",
    "F_Silkscreen.gto": "Legend,Top", "B_Silkscreen.gbo": "Legend,Bot",
    "Edge_Cuts.gm1": "Profile,NP",
}


def test_solar_bundle_has_every_fab_layer_and_no_other(solar_bundle: FabPackage):
    """Both inner layers, mask, paste, silkscreen and the outline, each with
    something drawn on it — and no courtyard, fab or margin plot (#708)."""
    gerbers = {Path(f.path).name: solar_bundle.out_dir / f.path
               for f in solar_bundle.file_by_category("gerbers")}
    assert set(gerbers) == {f"solar_charger-{n}" for n in (*SOLAR_GERBERS, "job.gbrjob")}
    for name, function in SOLAR_GERBERS.items():
        text = gerbers[f"solar_charger-{name}"].read_text()
        assert f"%TF.FileFunction,{function}*%" in text, name
        assert re.search(r"D0[13]\*", text), f"nothing is drawn in {name}"


def test_solar_bundle_ships_drill_report_and_map(solar_bundle: FabPackage):
    """Fab bundle must carry the plaintext drill report + PDF drill map
    alongside the raw Excellon files — the report is what a CM checks to
    audit hit counts per tool diameter."""
    drill_files = solar_bundle.file_by_category("drill")
    names = {Path(f.path).name for f in drill_files}
    census = pcb_hole_census(SOLAR_CHARGER / "solar_charger.kicad_pcb")
    assert census["plated"] > 200 and census["nonplated"] == 4
    hits = {n: {k: v for k, v in excellon_plating(solar_bundle.out_dir / "drill" / n).items()
                if k != "file"} for n in names if n.endswith(".drl")}
    assert hits == {
        "solar_charger-PTH.drl": {"plated_hits": census["plated"], "nonplated_hits": 0,
                                  "unknown_plating_hits": 0},
        "solar_charger-NPTH.drl": {"plated_hits": 0, "nonplated_hits": census["nonplated"],
                                   "unknown_plating_hits": 0},
    }
    assert any(".rpt" in n or "report" in n.lower() for n in names), (
        f"no plaintext drill report in drill/ {names}"
    )
    assert any(n.endswith(".pdf") for n in names), (
        f"no PDF drill map in drill/ {names}"
    )


def test_solar_bundle_three_boms(solar_bundle: FabPackage):
    bom_paths = {f.path for f in solar_bundle.file_by_category("bom")}
    assert bom_paths == {"bom.csv", "bom.jlcpcb.csv", "bom.lcsc.csv"}, \
        f"unexpected BOM files: {bom_paths}"


def test_solar_jlcpcb_bom_has_vendor_columns(solar_bundle: FabPackage):
    """JLCPCB variant renames Reference→Designator and Value→Comment."""
    content = (solar_bundle.out_dir / "bom.jlcpcb.csv").read_text()
    header = content.splitlines()[0]
    assert "Designator" in header, f"JLCPCB BOM missing Designator column: {header}"
    assert "Comment" in header, f"JLCPCB BOM missing Comment column: {header}"
    assert "LCSC Part #" in header, f"JLCPCB BOM missing LCSC column: {header}"


def test_solar_lcsc_bom_has_manufacturer_column(solar_bundle: FabPackage):
    content = (solar_bundle.out_dir / "bom.lcsc.csv").read_text()
    header = content.splitlines()[0]
    assert "Manufacturer" in header, f"LCSC BOM missing Manufacturer column: {header}"
    assert "Mfr Part Number" in header or "MPN" in header, \
        f"LCSC BOM missing Mfr Part Number column: {header}"


def test_solar_bundle_has_step_model(solar_bundle: FabPackage):
    three_d = solar_bundle.file_by_category("3d")
    assert len(three_d) == 1
    assert three_d[0].path == "board.step"
    # STEP files have a stable magic; just confirm non-trivial size.
    step_path = solar_bundle.out_dir / "board.step"
    assert step_path.stat().st_size > 1000


def test_solar_bundle_zip_exists_and_contains_everything(solar_bundle: FabPackage):
    assert solar_bundle.zip_path is not None
    zp = Path(solar_bundle.zip_path)
    assert zp.is_file()
    with zipfile.ZipFile(zp) as zf:
        zip_names = set(zf.namelist())
    # Every manifest-listed file should be in the zip (minus the zip itself).
    for f in solar_bundle.files:
        assert f.path in zip_names, f"{f.path} missing from zip"


def test_solar_manifest_hashes_match_the_files(solar_bundle: FabPackage):
    _assert_manifest_matches_disk(solar_bundle)


def test_solar_bundle_ships_readme(solar_bundle: FabPackage):
    """Every fab bundle gets a human-readable README.md alongside manifest.json."""
    readme = Path(solar_bundle.manifest_path).parent / "README.md"
    assert readme.is_file(), "export_fab_package should emit README.md"
    text = readme.read_text()
    # Basic structural assertions — headings for the project + key sections.
    assert text.startswith("# "), "README.md should start with an H1"
    assert "## Contents" in text
    assert "## Source files" in text
    # Every category the bundle carries should appear as its own section.
    categories = {f.category for f in solar_bundle.files}
    for cat in categories:
        assert f"`{cat}`" in text, f"category {cat} missing from README"
    # README itself shows up in the manifest under the `meta` category so
    # reruns can SHA-diff it like any other artifact.
    meta_paths = {f.path for f in solar_bundle.files if f.category == "meta"}
    assert "README.md" in meta_paths


def _split_fill_regions(text: str) -> tuple[str, int]:
    """Split a gerber into (everything outside ``G36…G37`` region blocks, block count).

    ``G36*``/``G37*`` delimit a *filled region* — in a KiCad copper gerber that is
    exactly the poured-zone outline that ``kicad-cli --check-zones`` recomputes at
    plot time (see :issue:`873`). Apertures, flashes, tracks, pads and every X2
    attribute live outside the blocks; the vertex list inside them is the only
    thing the refill can move.
    """
    kept: list[str] = []
    blocks = 0
    inside = False
    for line in text.splitlines():
        if line.startswith("G36"):
            inside = True
            blocks += 1
        if not inside:
            kept.append(line)
        if line.startswith("G37"):
            inside = False
    return "\n".join(kept), blocks


def test_solar_rerun_gerber_content_stable_modulo_timestamps(tmp_path_factory):
    """Phase 5 exit criterion: rerun should yield only per-run variance —
    timestamps, plus the poured-zone vertex lists KiCad's filler recomputes.

    KiCad embeds two timestamp lines per gerber (``%TF.CreationDate`` and a
    ``G04 Created by … date …`` comment). Strip those and every gerber's content
    outside its filled-region blocks must match byte-for-byte across runs.

    SR-873 — the region blocks themselves are NOT stable, and the cause is upstream
    of this package. ``KiCadCli.export_gerbers`` passes ``--check-zones``, which
    refills the pours at plot time so a board whose zones were never materialised
    in an editor still ships copper; KiCad's filler is not bit-reproducible, so
    two back-to-back exports of the same unchanged board disagree on the pour
    outline. Measured on solar_charger (KiCad 10, this box):

      * 7/20 export pairs differ, always and only in ``F_Cu.gtl``;
      * every differing line falls INSIDE a ``G36…G37`` block (624 lines in the
        sampled pair, 0 outside) — sub-nm vertex jitter plus a different number
        of vertices per pour;
      * 0/5 pairs differ when ``--check-zones`` is dropped, i.e. when the stored
        fill is plotted instead of a fresh one.

    So the honest invariant is: everything the exporter itself produces is
    reproducible, and the pours keep their block STRUCTURE (a lost or gained pour
    still fails) even though their vertices are the filler's to choose. This test
    was quarantined in ``FLAKY_DESELECT`` for that drift; it is back in the gate
    with the region blocks normalised out by structure rather than muted.
    """
    if not (SOLAR_CHARGER / "solar_charger.kicad_pcb").is_file():
        pytest.skip("solar_charger not available")
    out1 = tmp_path_factory.mktemp("solar_a")
    out2 = tmp_path_factory.mktemp("solar_b")
    export_fab_package(SOLAR_CHARGER, out1, name="a",
                       include_3d=False, bom_variants=["raw"])
    export_fab_package(SOLAR_CHARGER, out2, name="b",
                       include_3d=False, bom_variants=["raw"])

    def _strip_timestamps(text: str) -> str:
        return "\n".join(
            line for line in text.splitlines()
            if "CreationDate" not in line and "Created by KiCad" not in line
        )

    gerbers_a = sorted((out1 / "gerbers").iterdir())
    gerbers_b = sorted((out2 / "gerbers").iterdir())
    assert {p.name for p in gerbers_a} == {p.name for p in gerbers_b}

    mismatched: list[str] = []
    region_drift: list[str] = []
    total_regions = 0
    for a in gerbers_a:
        b = out2 / "gerbers" / a.name
        body_a, n_a = _split_fill_regions(_strip_timestamps(a.read_text()))
        body_b, n_b = _split_fill_regions(_strip_timestamps(b.read_text()))
        total_regions += n_a
        if body_a != body_b:
            mismatched.append(a.name)
        if n_a != n_b:
            region_drift.append(f"{a.name}: {n_a} vs {n_b} filled regions")
    assert not mismatched, (
        f"gerber content drifted beyond timestamps + pour vertices in "
        f"{len(mismatched)} files: {mismatched[:5]}"
    )
    assert not region_drift, (
        f"poured-zone COUNT is not stable across reruns: {region_drift[:5]}"
    )
    # Guard against the normalisation going vacuous: solar_charger is a
    # plane-backed 4-layer board, so it must actually carry filled regions. If a
    # future change stops emitting pours, the split above would trivially pass on
    # every file and this test would stop measuring anything.
    assert total_regions > 0, (
        "no G36/G37 filled regions in any solar_charger gerber — the pour "
        "normalisation is measuring nothing")


# --- BOM variant registry ---------------------------------------------------


def test_bom_variants_supported_lists_every_variant():
    variants = bom_variants_supported()
    assert set(variants) == {"raw", "jlcpcb", "lcsc",
                             "digikey", "mouser", "pcbway", "generic"}  # #470


def test_fab_package_unknown_variant_warns_not_errors(tmp_path):
    _require_file(DIVIDER_PROJECT)
    pkg = export_fab_package(
        DIVIDER_PROJECT, tmp_path,
        bom_variants=["raw", "nonesuch"],
        include_3d=False,
    )
    assert any("nonesuch" in w for w in pkg.warnings), pkg.warnings
    # raw still emitted despite the warning.
    assert any(f.path == "bom.csv" for f in pkg.file_by_category("bom"))


# --- JLC assembly-catalog BOM enrichment (issue SR-85) ---------------------------------
#
# Unit-level: exercises the CSV rewrite + summary directly on a synthetic
# bom.jlcpcb.csv with a stubbed catalog lookup — no kicad-cli, no network.

import csv as _csv

from kicad_mcp.manufacturing import (
    _apply_jlc_bom_enrichment, _enrich_jlcpcb_bom,
)


def _jlc_result(code, lib="basic", preferred=False, stock=1000, moq=20):
    return {"ok": True, "code": code, "found": True, "source": "live",
            "part": {"lcsc": code, "library_type": lib, "preferred": preferred,
                     "assembly_stock": stock, "assembly_moq": moq,
                     "price_tiers": []}}


class _StubJlcLookup:
    def __init__(self, mapping):
        self._mapping = mapping
        self.calls = []

    def __call__(self, code):
        self.calls.append(code)
        entry = self._mapping.get(code)
        if isinstance(entry, Exception):
            raise entry
        if entry is None:
            return {"ok": True, "code": code, "found": False, "part": None,
                    "source": "live", "note": "not in catalog"}
        return entry


def _write_jlcpcb_bom(path: Path, rows):
    with path.open("w", newline="") as fh:
        w = _csv.writer(fh)
        w.writerow(["Designator", "Comment", "Footprint", "LCSC Part #"])
        w.writerows(rows)


def test_enrich_jlcpcb_bom_appends_columns_and_summary(tmp_path):
    bom = tmp_path / "bom.jlcpcb.csv"
    _write_jlcpcb_bom(bom, [
        ["R1,R2", "10k", "R_0603", "C25804"],
        ["U1", "LM358", "SOIC-8", "C7950"],
        ["C1", "100n", "C_0603", "C1525"],   # repeats a code? no — unique
        ["TP1", "TestPoint", "TP", ""],       # no LCSC code
        ["D1", "LED", "LED_0603", "C99"],     # not in catalog
    ])
    lookup = _StubJlcLookup({
        "C25804": _jlc_result("C25804", lib="basic", stock=730540),
        "C7950": _jlc_result("C7950", lib="extended", stock=0, moq=5),
        "C1525": _jlc_result("C1525", lib="basic", preferred=True),
    })
    out = _enrich_jlcpcb_bom(bom, lookup)

    rows = list(_csv.reader(bom.open()))
    header = rows[0]
    assert header == ["Designator", "Comment", "Footprint", "LCSC Part #",
                      "JLC Library Type", "JLC Preferred",
                      "JLC Assembly Stock", "JLC Assembly MOQ"]
    by_designator = {r[0]: r for r in rows[1:]}
    assert by_designator["R1,R2"][4:] == ["basic", "", "730540", "20"]
    assert by_designator["U1"][4:] == ["extended", "", "0", "5"]
    assert by_designator["C1"][4:] == ["basic", "yes", "1000", "20"]
    assert by_designator["TP1"][4:] == ["no LCSC code", "", "", ""]
    assert by_designator["D1"][4:] == ["not in catalog", "", "", ""]

    s = out["summary"]
    assert s["basic"] == 2 and s["extended"] == 1
    assert s["not_in_catalog"] == 1
    assert s["rows_total"] == 5 and s["rows_without_code"] == 1
    assert s["extended_feeder_fee_usd"] == 3.0
    assert s["out_of_assembly_stock"] == ["C7950"]
    # deduplicated lookups: one call per unique code
    assert sorted(lookup.calls) == ["C1525", "C25804", "C7950", "C99"]


def test_enrich_jlcpcb_bom_lookup_crash_is_per_row(tmp_path):
    bom = tmp_path / "bom.jlcpcb.csv"
    _write_jlcpcb_bom(bom, [["R1", "10k", "R_0603", "C25804"]])
    out = _enrich_jlcpcb_bom(
        bom, _StubJlcLookup({"C25804": RuntimeError("offline")}))
    rows = list(_csv.reader(bom.open()))
    assert rows[1][4:] == ["lookup failed", "", "", ""]
    assert out["summary"]["lookup_errors"] == 1
    assert "offline" in out["parts"]["C25804"]["error"]


def test_enrich_jlcpcb_bom_wrong_csv_raises(tmp_path):
    bom = tmp_path / "bom.csv"
    bom.write_text("Refs,Value,Footprint\nR1,10k,R_0603\n")
    with pytest.raises(ValueError, match="LCSC Part #"):
        _enrich_jlcpcb_bom(bom, _StubJlcLookup({}))


def test_apply_jlc_bom_enrichment_degrades_to_warning(tmp_path):
    """A raw BOM (wrong columns) must warn + ship un-enriched, not error."""
    pkg = FabPackage(project_name="p", out_dir=tmp_path,
                     manifest_path=tmp_path / "manifest.json")
    bom = tmp_path / "bom.jlcpcb.csv"
    original = "Refs,Value\nR1,10k\n"
    bom.write_text(original)
    _apply_jlc_bom_enrichment(pkg, bom, _StubJlcLookup({}))
    assert pkg.jlc_catalog is None
    assert pkg.errors == []
    (warning,) = pkg.warnings
    assert "jlc_catalog enrichment skipped" in warning
    assert bom.read_text() == original  # file untouched


def test_apply_jlc_bom_enrichment_all_offline_warns(tmp_path):
    pkg = FabPackage(project_name="p", out_dir=tmp_path,
                     manifest_path=tmp_path / "manifest.json")
    bom = tmp_path / "bom.jlcpcb.csv"
    _write_jlcpcb_bom(bom, [["R1", "10k", "R_0603", "C25804"]])
    _apply_jlc_bom_enrichment(
        pkg, bom, _StubJlcLookup({"C25804": RuntimeError("offline")}))
    assert pkg.jlc_catalog is not None
    assert any("every catalog lookup failed" in w for w in pkg.warnings)


def test_fab_package_to_dict_carries_jlc_catalog(tmp_path):
    pkg = FabPackage(project_name="p", out_dir=tmp_path,
                     manifest_path=tmp_path / "manifest.json")
    assert "jlc_catalog" not in pkg.to_dict()  # absent unless enriched
    pkg.jlc_catalog = {"summary": {"basic": 1}, "parts": {}}
    assert pkg.to_dict()["jlc_catalog"]["summary"]["basic"] == 1


def test_export_fab_package_jlc_without_jlcpcb_variant_warns(tmp_path):
    _require_file(DIVIDER_PROJECT)
    pkg = export_fab_package(
        DIVIDER_PROJECT, tmp_path, bom_variants=["raw"],
        include_3d=False, jlc_catalog=True,
        jlc_lookup=_StubJlcLookup({}),
    )
    assert any("no effect without the 'jlcpcb' BOM variant" in w
               for w in pkg.warnings)
    assert pkg.jlc_catalog is None


def test_export_fab_package_jlcpcb_variant_enriched_end_to_end(tmp_path):
    """Full orchestrator path: kicad-cli emits bom.jlcpcb.csv, then the
    stubbed catalog enriches it and the manifest records the summary +
    the sha256 of the FINAL (enriched) file."""
    _require_file(DIVIDER_PROJECT)
    pkg = export_fab_package(
        DIVIDER_PROJECT, tmp_path, bom_variants=["jlcpcb"],
        include_3d=False, jlc_catalog=True,
        jlc_lookup=_StubJlcLookup({}),  # every code → not found (offline-safe)
    )
    bom = tmp_path / "bom.jlcpcb.csv"
    header = bom.read_text().splitlines()[0]
    assert "JLC Library Type" in header and "JLC Assembly Stock" in header
    assert pkg.jlc_catalog is not None
    assert "summary" in pkg.jlc_catalog
    # manifest carries the block and the recorded sha256 matches the
    # enriched file on disk (enrichment ran BEFORE recording)
    manifest = json.loads(pkg.manifest_path.read_text())
    assert manifest["jlc_catalog"] == pkg.jlc_catalog
    import hashlib
    entry = next(f for f in pkg.files if f.path == "bom.jlcpcb.csv")
    assert entry.sha256 == hashlib.sha256(bom.read_bytes()).hexdigest()
