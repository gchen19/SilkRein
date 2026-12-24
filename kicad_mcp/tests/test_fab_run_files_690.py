"""#690 — a fab export records and zips only the files it wrote.

Re-exporting into a folder that already held files hashed the stale gerbers and
drills into the new manifest, zipped everything in the folder, and read an old
``drc.json`` back as the verdict of a DRC that never ran.
"""
from __future__ import annotations

import json
import shutil
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.fab import fab_run_files as frf

from kicad_mcp.cli import CliResult, KiCadCli
from kicad_mcp.manufacturing import export_fab_package

LPF = (Path(__file__).resolve().parents[1]
       / "examples/phase_8/two_stage_lpf.kicad_pcb")

STALE = {"gerbers/oldrev-In1_Cu.g2", "drill/oldrev-NPTH.drl",
         "panel/gerbers/oldrev-panel-F_Cu.gtl", "bom.digikey.csv", "oldrev.zip"}


def _result(ok: bool = True) -> CliResult:
    return CliResult(returncode=0 if ok else 1, stdout="", stderr="", command=[])


# --- the helpers, no kicad-cli ----------------------------------------------


def test_export_dir_returns_only_what_the_run_wrote(tmp_path):
    final = tmp_path / "gerbers"
    final.mkdir()
    (final / "old.gbr").write_text("old")
    (final / "same.gbr").write_text("old")
    seen: list[str] = []

    def export(folder: Path) -> CliResult:
        (folder / "same.gbr").write_text("new")
        (folder / "new.gbr").write_text("new")
        return _result()

    res, files = frf.export_dir(final, export,
                                inspect=lambda d: seen.extend(p.name for p in d.iterdir()))
    assert files == res.artifacts == [final / "new.gbr", final / "same.gbr"]
    assert sorted(seen) == ["new.gbr", "same.gbr"]      # not old.gbr
    assert (final / "same.gbr").read_text() == "new"
    assert (final / "old.gbr").read_text() == "old"     # kept
    assert sorted(p.name for p in final.iterdir()) == ["new.gbr", "old.gbr", "same.gbr"]


def test_a_failed_export_dir_moves_nothing(tmp_path):
    final = tmp_path / "drill"
    final.mkdir()
    (final / "a.drl").write_text("old")

    def export(folder: Path) -> CliResult:
        (folder / "a.drl").write_text("half")
        return _result(ok=False)

    res, files = frf.export_dir(final, export, inspect=lambda d: pytest.fail("inspected"))
    assert not res.ok and files == []
    assert [(p.name, p.read_text()) for p in final.iterdir()] == [("a.drl", "old")]


def test_export_file_does_not_see_or_claim_an_earlier_file(tmp_path):
    final = tmp_path / "drc.json"
    final.write_text("old")
    assert frf.export_file(final, lambda p: p.exists()) == (False, False)
    assert final.read_text() == "old"
    assert frf.export_file(final, lambda p: p.write_text("new")) == (3, True)
    assert final.read_text() == "new"


def test_warning_puts_plots_first_and_caps_the_names(tmp_path):
    (tmp_path / "gerbers").mkdir()
    (tmp_path / "gerbers" / "z.gbr").write_text("")
    (tmp_path / "notes").mkdir()
    (tmp_path / "notes" / "inner.txt").write_text("")
    for i in range(30):
        (tmp_path / f"a{i:02d}.txt").write_text("")
    pkg = SimpleNamespace(files=[], out_dir=tmp_path, warnings=[], unlisted_files=None,
                          manifest_path=tmp_path / "manifest.json")
    frf.note_unlisted(pkg, None)
    assert len(pkg.unlisted_files) == 32
    assert "notes/" in pkg.unlisted_files and "notes/inner.txt" not in pkg.unlisted_files
    [warning] = pkg.warnings
    assert "export: gerbers/z.gbr, a00.txt" in warning
    assert "(+12 in unlisted_files)" in warning


# --- the real export ---------------------------------------------------------


@pytest.fixture
def project(tmp_path):
    try:
        KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    for suffix in (".kicad_pro", ".kicad_sch", ".kicad_pcb"):
        shutil.copy(LPF.with_suffix(suffix), tmp_path)
    return tmp_path / "two_stage_lpf.kicad_pro"


def _export(project: Path, **kw):
    return export_fab_package(project, project.parent / "fab", include_3d=False,
                              bom_variants=["raw"], **kw)


def test_reexport_records_and_zips_only_its_own_files(project):
    first = _export(project, zip_bundle=True)
    assert first.ok and first.unlisted_files is None
    assert "unlisted_files" not in first.to_dict()
    out = first.out_dir
    for rel in STALE:
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(f"stale {rel}")

    pkg = _export(project, zip_bundle=True)
    assert pkg.ok, pkg.errors
    # The same bundle as into an empty folder: nothing stale, nothing lost.
    assert [f.path for f in pkg.files] == [f.path for f in first.files]

    manifest = json.loads(pkg.manifest_path.read_text())
    listed = {f["path"] for f in manifest["files"]}
    assert not listed & STALE
    with zipfile.ZipFile(pkg.zip_path) as zf:
        names = zf.namelist()
    # manifest.json cannot hash itself, nor the README written after it.
    assert sorted(names) == sorted(listed | {"manifest.json", "README.md"})

    assert set(pkg.unlisted_files) == set(manifest["unlisted_files"]) == STALE
    [warning] = [w for w in pkg.warnings if "not from this export" in w]
    assert all(rel in warning for rel in STALE)
    assert warning in manifest["warnings"]
    for rel in STALE:
        assert (out / rel).read_text() == f"stale {rel}"


def test_clean_reexport_is_silent_and_an_old_zip_is_named(project):
    _export(project, zip_bundle=True)
    assert _export(project, zip_bundle=True).unlisted_files is None
    assert _export(project).unlisted_files == ["two_stage_lpf.zip"]


def test_a_drc_that_did_not_run_does_not_take_the_old_verdict(project, monkeypatch):
    first = _export(project)
    assert first.drc["checked"]
    real = KiCadCli._run

    def run(self, *args):
        if args[:2] == ("pcb", "drc"):
            args = (*args[:2], str(project.parent / "gone.kicad_pcb"), *args[3:])
        return real(self, *args)

    monkeypatch.setattr(KiCadCli, "_run", run)
    pkg = _export(project)
    assert pkg.drc["checked"] is False and pkg.drc["verdict"] == "unchecked"
    assert "report" not in pkg.drc
    assert pkg.file_by_category("drc") == []
    assert pkg.unlisted_files == ["drc.json"]


def test_panel_folders_record_only_this_run(project):
    panel = {"rows": 1, "cols": 2, "rail_mm": 5}
    out = _export(project, panel=panel).out_dir
    stale = {"panel/gerbers/oldrev-F_Cu.gtl", "panel/drill/oldrev.drl"}
    for rel in stale:
        (out / rel).write_text("stale")
    pkg = _export(project, panel=panel)
    assert pkg.file_by_category("panel_gerbers") and pkg.file_by_category("panel_drill")
    assert not {f.path for f in pkg.files} & stale
    assert set(pkg.unlisted_files) == stale
