"""Degraded (no-gerbonara) gerber inspection/diff — graceful fallback (SR-317).

The three gerber-consuming tools used to hard-raise ``RuntimeError`` when the
optional ``gerber`` extra was missing, so a freshly exported fab bundle could
not be verified at all in a default install. Now:

* ``inspect_gerbers`` / ``diff_gerbers_vs_pcb`` degrade to a stdlib text parse
  of RS-274X ``%TF.FileFunction`` headers + Excellon bodies and return a
  partial result with ``degraded=True`` + an explicit warning,
* ``render_gerbers`` still raises (rasterizing genuinely needs gerbonara) but
  with a clearer hint,
* ``export_fab_package`` warns up front when the bundle it just wrote can only
  be degraded-verified.

Gerbonara absence is simulated by monkeypatching
``gerber_inspect.gerbonara_available`` — the single choke point — so these
tests exercise the degraded path even on machines that *do* have the extra.

Fixtures: a tiny synthetic bundle written inline (always runs) plus the
committed ``solar_charger/Gerber`` folder (skipped when absent).
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp import gerber_inspect as gi

REPO_ROOT = Path(__file__).resolve().parent.parent
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"
SOLAR_GERBER = SOLAR / "Gerber"
SOLAR_PCB = SOLAR / "solar_charger.kicad_pcb"
STALE_PTH = (Path(__file__).resolve().parent / "fixtures" / "solar_charger_stale_drill_393"
             / "solar_charger-PTH.drl")


@pytest.fixture(autouse=True)
def _no_gerbonara(monkeypatch):
    """Force the degraded path regardless of what this env has installed."""
    monkeypatch.setattr(gi, "gerbonara_available", lambda: False)


# --------------------------------------------------------------------------- #
# Synthetic minimal bundle (2-layer, 100x50 mm outline, 3 plated hits)
# --------------------------------------------------------------------------- #

_GERBER_HEADER = (
    "%TF.GenerationSoftware,KiCad,Pcbnew,9.0.2*%\n"
    "%TF.FileFunction,{function}*%\n"
    "%TF.FilePolarity,Positive*%\n"
    "%FSLAX46Y46*%\n"
    "%MOMM*%\n"
    "G01*\n"
)

# 100 x 50 mm rectangle drawn on the profile layer (FSLAX46 → 1e6 units/mm).
_EDGE_BODY = (
    "%ADD10C,0.100000*%\n"
    "D10*\n"
    "X0Y0D02*\n"
    "X100000000Y0D01*\n"
    "X100000000Y-50000000D01*\n"
    "X0Y-50000000D01*\n"
    "X0Y0D01*\n"
    "M02*\n"
)

_DRILL_FILE = (
    "M48\n"
    "; #@! TF.FileFunction,Plated,1,2,PTH\n"
    "FMAT,2\n"
    "METRIC\n"
    "T1C0.300\n"
    "%\n"
    "G90\n"
    "G05\n"
    "T1\n"
    "X10.0Y-10.0\n"
    "X50.0Y-25.0\n"
    "X90.0Y-40.0\n"
    "M30\n"
)

_MIN_PCB = """(kicad_pcb (version 20241229) (generator "test")
  (layers
    (0 "F.Cu" signal)
    (2 "B.Cu" signal)
    (25 "Edge.Cuts" user)
  )
  (gr_rect (start 0 0) (end 100 50)
    (stroke (width 0.1) (type solid)) (layer "Edge.Cuts"))
  (via (at 10 10) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 0))
  (via (at 50 25) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 0))
  (via (at 90 40) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 0))
)
"""
# One via per drill hit: since #253 the drill check wants the hits to EQUAL
# the board's holes (this board carried 1 via against 3 hits and passed only
# because the old check accepted any hit).


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture()
def bundle(tmp_path) -> Path:
    d = tmp_path / "fab"
    d.mkdir()
    (d / "proj-F_Cu.gtl").write_text(
        _GERBER_HEADER.format(function="Copper,L1,Top") + "M02*\n"
    )
    (d / "proj-B_Cu.gbl").write_text(
        _GERBER_HEADER.format(function="Copper,L2,Bot") + "M02*\n"
    )
    (d / "proj-Edge_Cuts.gm1").write_text(
        _GERBER_HEADER.format(function="Profile,NP") + _EDGE_BODY
    )
    (d / "proj-PTH.drl").write_text(_DRILL_FILE)
    manifest = {
        "files": [
            {"path": p.name, "category": cat, "sha256": _sha256(p)}
            for p, cat in [
                (d / "proj-F_Cu.gtl", "gerbers"),
                (d / "proj-B_Cu.gbl", "gerbers"),
                (d / "proj-Edge_Cuts.gm1", "gerbers"),
                (d / "proj-PTH.drl", "drill"),
            ]
        ]
    }
    (d / "manifest.json").write_text(json.dumps(manifest))
    return d


@pytest.fixture()
def pcb(tmp_path) -> Path:
    p = tmp_path / "proj.kicad_pcb"
    p.write_text(_MIN_PCB)
    return p


# --------------------------------------------------------------------------- #
# inspect_gerbers — degraded
# --------------------------------------------------------------------------- #


def test_degraded_inspect_synthetic(bundle):
    res = gi.inspect_gerbers(bundle)
    d = res.to_dict()
    assert d["ok"], d["errors"]
    assert d["degraded"] is True
    assert d["copper_layer_count"] == 2
    names = {li["name"] for li in d["layers"]}
    assert {"F.Cu", "B.Cu", "Edge.Cuts"} <= names
    # outline extent from the coordinate scan
    assert d["board_outline"] is not None
    assert d["board_outline"]["size_mm"] == [100.0, 50.0]
    # drill histogram from the Excellon text parse
    ds = d["drill_summary"]
    assert ds["total_hits"] == 3
    assert ds["by_size"] == {"0.3mm": 3}
    assert d["drills"][0]["plated_hits"] == 3
    assert d["drills"][0]["nonplated_hits"] == 0
    # the degraded warning names what was skipped
    joined = " ".join(d["warnings"])
    assert "degraded" in joined
    assert "aperture" in joined
    assert "pip install gerbonara" in joined
    # deep-parse fields are explicitly absent, not fabricated
    for li in d["layers"]:
        assert li["object_counts"] is None
        assert li["apertures"] is None


def test_degraded_inspect_nonexistent_dir_errors(tmp_path):
    res = gi.inspect_gerbers(tmp_path / "nope")
    assert not res.ok
    assert res.degraded
    assert res.errors


def test_degraded_inspect_empty_dir_errors(tmp_path):
    res = gi.inspect_gerbers(tmp_path)
    assert not res.ok
    assert res.degraded
    assert any("no gerber/drill files" in e for e in res.errors)


# --------------------------------------------------------------------------- #
# diff_gerbers_vs_pcb — degraded
# --------------------------------------------------------------------------- #


def test_degraded_diff_runs_every_check(bundle, pcb):
    diff = gi.diff_gerbers_vs_pcb(bundle, pcb, manifest=bundle / "manifest.json")
    d = diff.to_dict()
    assert d["degraded"] is True
    names = {c["name"] for c in d["checks"]}
    assert names == {
        "copper_layer_set",
        "board_outline_size",
        "drill_count_consistent",
        "drill_positions",
        "manifest_sha256",
        "layer_content",
    }
    # The copper files of this bundle draw nothing and the board has three vias, so
    # what they draw is the one failed check (#858); the header-only ones all pass.
    assert [c["name"] for c in d["checks"] if not c["ok"]] == ["layer_content"], d["warnings"]
    assert any("degraded" in w for w in d["warnings"])


def test_degraded_diff_flags_layer_mismatch(bundle, pcb):
    # Board claims 4 copper layers; the bundle only carries 2.
    txt = pcb.read_text().replace(
        '(2 "B.Cu" signal)',
        '(1 "In1.Cu" signal)\n    (2 "In2.Cu" signal)\n    (3 "B.Cu" signal)',
    )
    pcb.write_text(txt)
    diff = gi.diff_gerbers_vs_pcb(bundle, pcb)
    d = diff.to_dict()
    layer = next(c for c in d["checks"] if c["name"] == "copper_layer_set")
    assert not layer["ok"]
    assert not d["ok"]


def test_degraded_diff_manifest_detects_tamper(bundle, pcb):
    victim = bundle / "proj-F_Cu.gtl"
    victim.write_text(victim.read_text() + "G04 tampered*\n")
    diff = gi.diff_gerbers_vs_pcb(bundle, pcb, manifest=bundle / "manifest.json")
    man = next(c for c in diff.to_dict()["checks"] if c["name"] == "manifest_sha256")
    assert not man["ok"]
    assert "proj-F_Cu.gtl" in man["detail"]["mismatched"]


# --------------------------------------------------------------------------- #
# render_gerbers — still raises, but with the clearer hint
# --------------------------------------------------------------------------- #


def test_render_raises_with_clear_hint(bundle):
    with pytest.raises(RuntimeError) as ei:
        gi.render_gerbers(bundle)
    msg = str(ei.value)
    assert "pip install gerbonara" in msg
    assert "no degraded fallback" in msg
    assert "inspect_gerbers" in msg  # points at the tools that still work


# --------------------------------------------------------------------------- #
# export_fab_package — heads-up warning
# --------------------------------------------------------------------------- #


def test_export_fab_package_warns_without_gerbonara(monkeypatch, tmp_path):
    from kicad_mcp import manufacturing
    from kicad_mcp.cli import KiCadCli

    project = REPO_ROOT / "examples" / "phase_4b_2" / "rc_filter.kicad_pro"
    if not project.exists():
        pytest.skip(f"fixture missing: {project}")
    try:
        cli = KiCadCli()
    except Exception as exc:
        pytest.skip(f"kicad-cli unavailable: {exc}")
    pkg = manufacturing.export_fab_package(
        str(project), str(tmp_path / "fab"), bom_variants=["raw"],
        include_3d=False, cli=cli,
    )
    assert any("gerbonara" in w and "degraded" in w for w in pkg.warnings)
    assert any("pip install gerbonara" in w for w in pkg.warnings)


# --------------------------------------------------------------------------- #
# solar_charger committed fixture (4-layer real bundle)
# --------------------------------------------------------------------------- #


def _require(p: Path) -> None:
    if not p.exists():
        pytest.skip(f"fixture missing: {p}")


def test_degraded_inspect_solar_gerbers():
    _require(SOLAR_GERBER)
    res = gi.inspect_gerbers(SOLAR_GERBER)
    d = res.to_dict()
    assert d["ok"], d["errors"]
    assert d["degraded"] is True
    assert d["copper_layer_count"] == 4
    copper = {li["name"] for li in d["layers"] if li["use"] == "copper"}
    assert {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"} <= copper
    # outline is the known 70 x 28 mm board
    bb = d["board_outline"]
    assert bb is not None
    w, h = bb["size_mm"]
    assert abs(w - 70.0) < 0.5 and abs(h - 28.0) < 0.5
    # both drill files parsed, hits present and internally consistent
    ds = d["drill_summary"]
    assert ds["files"] == 2
    assert ds["total_hits"] > 0
    assert ds["total_hits"] == sum(ds["by_size"].values())


def test_degraded_diff_solar_gerbers_vs_pcb():
    _require(SOLAR_GERBER)
    _require(SOLAR_PCB)
    diff = gi.diff_gerbers_vs_pcb(SOLAR_GERBER, SOLAR_PCB)
    d = diff.to_dict()
    assert d["degraded"] is True
    names = {c["name"] for c in d["checks"]}
    assert {"copper_layer_set", "board_outline_size", "drill_count_consistent"} <= names
    # The committed bundle is exported from the committed board (#393).
    assert [c for c in d["checks"] if not c["ok"]] == [], d["warnings"]
    pos = next(c for c in d["checks"] if c["name"] == "drill_positions")
    assert pos["detail"]["matched"] == 301


def test_degraded_diff_finds_a_stale_drill_file(tmp_path):
    # The PTH drill file of the bundle before one via moved (#282, #393).
    _require(SOLAR_GERBER)
    _require(SOLAR_PCB)
    d = tmp_path / "Gerber"
    shutil.copytree(SOLAR_GERBER, d)
    shutil.copy(STALE_PTH, d / STALE_PTH.name)
    res = gi.diff_gerbers_vs_pcb(d, SOLAR_PCB).to_dict()
    assert res["degraded"] is True
    failed = [c for c in res["checks"] if not c["ok"]]
    assert [c["name"] for c in failed] == ["drill_positions"], failed + res["warnings"]
    assert failed[0]["detail"]["matched"] == 300
