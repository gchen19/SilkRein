"""SR-2799 — ``render_sheets.py --project`` must render a FLAT-ONLY golden directory.

The judge-schematic per-PR recipe renders both arms with
``render_sheets.py $W/png/base --project $W/base``. A PR that moved only flat
goldens (``<fixture>.canon.sch``, no ``<fixture>__<sheet>.canon.sch``) left a
directory that ``is_golden_dir`` did not recognise, so it fell through to
``render_project`` and exited with ``expected one .kicad_pro, found 0`` —
no PNG, no judging.

The routing tests fake ``render_one`` (no kicad-cli); one test renders a real
flat golden end to end and is skipped when kicad-cli is absent.
"""
from __future__ import annotations

import importlib.util
import shutil
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SCRIPT = REPO / "experiments/authoring_ab_1792/harness/render_sheets.py"
FLAT_GOLDEN = REPO / "kicad_mcp/tests/goldens/sch_gd_emit/wheatstone_bridge.canon.sch"


@pytest.fixture(scope="module")
def rs():
    spec = importlib.util.spec_from_file_location("render_sheets_2799", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def flat_dir(tmp_path):
    """A tiny flat-only golden dir: two plain goldens, no ``__`` member, no .kicad_pro."""
    d = tmp_path / "base"
    d.mkdir()
    (d / "alpha.canon.sch").write_text("(kicad_sch)\n")
    (d / "beta.canon.sch").write_text("(kicad_sch)\n")
    (d / "alpha.combo.json").write_text("{}\n")   # a non-sheet sidecar is ignored
    return d


def _fake_render_one(calls):
    def fake(src, out_png, min_px, max_dpi):
        calls.append(Path(src).name)
        Path(out_png).write_bytes(b"png")
        return 300, (1400, 900)
    return fake


def test_flat_only_dir_is_a_golden_dir(rs, flat_dir):
    assert rs.is_golden_dir(flat_dir)
    assert [f.name for f in rs.flat_goldens(flat_dir)] == ["alpha.canon.sch", "beta.canon.sch"]


def test_non_golden_dirs_are_still_projects(rs, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    assert not rs.is_golden_dir(empty)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "p.kicad_pro").write_text("{}")
    (proj / "x.canon.sch").write_text("(kicad_sch)\n")
    assert not rs.is_golden_dir(proj), "a .kicad_pro makes it a project, goldens or not"
    plain = tmp_path / "plain"
    plain.mkdir()
    (plain / "p.kicad_sch").write_text("(kicad_sch)\n")
    assert not rs.is_golden_dir(plain), "a bare .kicad_sch is not a golden"


def test_project_flag_renders_flat_only_dir_and_says_so(rs, flat_dir, tmp_path, monkeypatch,
                                                        capsys):
    calls = []
    monkeypatch.setattr(rs, "render_one", _fake_render_one(calls))
    out = tmp_path / "png"
    rs.main([str(out), "--project", str(flat_dir)])
    assert calls == ["alpha.canon.sch", "beta.canon.sch"]
    assert sorted(p.name for p in out.iterdir()) == ["alpha.png", "beta.png"]
    text = capsys.readouterr().out
    assert "golden dir (no .kicad_pro) - 2 flat sheet(s), 0 hierarchical set(s)" in text
    assert "2 renders from 1 input(s)" in text


def test_mixed_dir_still_pairs_per_sub_sheet(rs, flat_dir, tmp_path, monkeypatch, capsys):
    (flat_dir / "gamma__root.canon.sch").write_text("(kicad_sch)\n")
    (flat_dir / "gamma__pwr.canon.sch").write_text("(kicad_sch)\n")
    calls = []
    monkeypatch.setattr(rs, "render_one", _fake_render_one(calls))
    out = tmp_path / "png"
    rs.main([str(out), "--project", str(flat_dir)])
    assert sorted(p.name for p in out.iterdir()) == ["alpha.png", "beta.png", "gamma__pwr.png"]
    assert "gamma__root.canon.sch" not in calls
    assert "2 flat sheet(s), 1 hierarchical set(s) with 1 sub-sheet(s)" in capsys.readouterr().out


def test_empty_dir_error_names_both_readings(rs, tmp_path):
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(SystemExit, match=r"no \.canon\.sch golden"):
        rs.main([str(tmp_path / "png"), "--project", str(empty)])


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
def test_flat_only_dir_renders_for_real(rs, tmp_path):
    base = tmp_path / "base"
    base.mkdir()
    shutil.copy(FLAT_GOLDEN, base)
    out = tmp_path / "png"
    rs.main([str(out), "--project", str(base)])
    png = out / "wheatstone_bridge.png"
    assert png.exists() and png.stat().st_size > 10_000
