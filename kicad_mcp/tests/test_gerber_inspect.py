"""Gerber inspection — the read side of the fab pipeline (SR-88).

Two tiers, mirroring ``test_manufacturing``:

1. **Committed-fixture** — ``solar_charger/Gerber/`` is checked in (flat folder,
   gerbers + drill together), so ``inspect_gerbers`` / ``render_gerbers`` /
   ``diff_gerbers_vs_pcb`` can run with no kicad-cli export. Skipped if the
   fixture (or gerbonara) is absent.

2. **Round-trip export** — export a fresh bundle from a small committed example
   via ``export_fab_package`` (needs kicad-cli), then inspect the **split**
   ``gerbers/`` + ``drill/`` layout and verify the ``manifest.json`` SHA-256
   cross-check. Skipped if kicad-cli or the example is missing.
"""
from __future__ import annotations

import shutil
from pathlib import Path

import pytest

gerbonara = pytest.importorskip("gerbonara", reason="needs the 'gerber' extra")

from kicad_mcp import gerber_inspect as gi  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
SOLAR = Path(__file__).resolve().parents[2] / "solar_charger"
SOLAR_GERBER = SOLAR / "Gerber"
SOLAR_PCB = SOLAR / "solar_charger.kicad_pcb"
# solar_charger's PTH drill file as exported before one via moved (#393).
STALE_PTH = (Path(__file__).resolve().parent / "fixtures" / "solar_charger_stale_drill_393"
             / "solar_charger-PTH.drl")
RC_PROJECT = REPO_ROOT / "examples" / "phase_4b_2" / "rc_filter.kicad_pro"
RC_PCB = REPO_ROOT / "examples" / "phase_4b_2" / "rc_filter.kicad_pcb"


def _require(p: Path) -> None:
    if not p.exists():
        pytest.skip(f"fixture missing: {p}")


# --- tier 1: committed solar_charger gerbers -------------------------------- #


def test_inspect_solar_gerbers_summary():
    _require(SOLAR_GERBER)
    res = gi.inspect_gerbers(SOLAR_GERBER)
    d = res.to_dict()
    assert d["ok"], d["errors"]
    # 4-layer board: F.Cu, In1.Cu, In2.Cu, B.Cu
    assert d["copper_layer_count"] == 4
    copper = {li["name"] for li in d["layers"] if li["use"] == "copper"}
    assert {"F.Cu", "In1.Cu", "In2.Cu", "B.Cu"} <= copper

    # Board outline is a real, plausible extent.
    bb = d["board_outline"]
    assert bb is not None
    w, h = bb["size_mm"]
    assert w > 1 and h > 1

    # Each copper layer carries objects + an approximate area.
    for li in d["layers"]:
        if li["use"] == "copper":
            assert li["copper_area_mm2_approx"] > 0
            assert li["object_counts"]["flash"] > 0
            assert li["aperture_count"] >= 1
            # aperture histogram is well-formed
            assert all({"shape", "params", "count"} <= set(a) for a in li["apertures"])

    # Drill histogram is populated and internally consistent.
    ds = d["drill_summary"]
    assert ds["total_hits"] > 0
    assert ds["total_hits"] == sum(ds["by_size"].values())
    assert ds["distinct_sizes"] == len(ds["by_size"])


def test_inspect_nonexistent_dir_errors():
    res = gi.inspect_gerbers(REPO_ROOT / "does" / "not" / "exist")
    assert not res.ok
    assert res.errors


def test_diff_solar_gerbers_vs_pcb():
    _require(SOLAR_GERBER)
    _require(SOLAR_PCB)
    diff = gi.diff_gerbers_vs_pcb(SOLAR_GERBER, SOLAR_PCB)
    d = diff.to_dict()
    names = {c["name"] for c in d["checks"]}
    assert {"copper_layer_set", "board_outline_size", "drill_count_consistent"} <= names
    # The committed bundle is exported from the committed board (#393): every
    # check passes and every hole has its hit.
    assert d["ok"], [c for c in d["checks"] if not c["ok"]] + d["warnings"]
    detail = next(c for c in d["checks"] if c["name"] == "drill_positions")["detail"]
    assert (detail["matched"], detail["board_holes"]) == (301, 301)


def test_diff_a_stale_drill_file_names_the_via_that_moved(tmp_path):
    """The drill file of an older export, one via move behind the board (#393).

    ``solar_charger/Gerber`` was such a bundle until it was exported again; its
    PTH drill file is kept as a fixture so the position check still meets the
    mismatch it found (#282): every count agrees, one hole moved.
    """
    _require(SOLAR_GERBER)
    _require(SOLAR_PCB)
    d = tmp_path / "Gerber"
    shutil.copytree(SOLAR_GERBER, d)
    shutil.copy(STALE_PTH, d / STALE_PTH.name)
    diff = gi.diff_gerbers_vs_pcb(d, SOLAR_PCB).to_dict()
    failed = [c for c in diff["checks"] if not c["ok"]]
    assert [c["name"] for c in failed] == ["drill_positions"], failed + diff["warnings"]
    detail = failed[0]["detail"]
    assert (detail["matched"], detail["board_holes"]) == (300, 301)
    assert [h["at_mm"] for h in detail["holes_without_hit"]] == [[143.95, 110.0]]
    assert [h["at_mm"] for h in detail["hits_without_hole"]] == [[142.6, 106.2]]


def test_diff_wrong_pcb_path_errors():
    _require(SOLAR_GERBER)
    diff = gi.diff_gerbers_vs_pcb(SOLAR_GERBER, REPO_ROOT / "nope.kicad_pcb")
    assert not diff.ok
    assert diff.errors


def test_render_solar_gerbers(tmp_path):
    pytest.importorskip("matplotlib", reason="needs matplotlib (dev extra)")
    _require(SOLAR_GERBER)
    res = gi.render_gerbers(SOLAR_GERBER, label="pytest_gerber", dpi=80, root=tmp_path)
    d = res.to_dict()
    assert d["ok"], d["errors"]
    # composite + per-copper-layer PNGs exist and are non-empty
    assert Path(d["composite"]).is_file()
    assert Path(d["composite"]).stat().st_size > 0
    assert "F.Cu" in d["layers"]
    for png in d["layers"].values():
        assert Path(png).is_file()
    assert Path(d["index"]).is_file()
    # honors the render-outputs convention: renders/gerber/<date>/<label>/
    assert Path(d["out_dir"]).parent.parent.name == "gerber"


# --- tier 2: round-trip export then inspect the split layout ---------------- #


@pytest.fixture(scope="module")
def rc_bundle(tmp_path_factory):
    _require(RC_PROJECT)
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    from kicad_mcp import manufacturing

    out = tmp_path_factory.mktemp("rc_fab")
    pkg = manufacturing.export_fab_package(str(RC_PROJECT), str(out), bom_variants=["raw"])
    if not pkg.ok or not (out / "gerbers").is_dir():
        pytest.skip(f"fab export unavailable: {pkg.errors}")
    return out


def test_inspect_split_layout_finds_drill(rc_bundle):
    # Pointing at gerbers/ must still pick up the sibling drill/ folder.
    res = gi.inspect_gerbers(rc_bundle / "gerbers")
    assert res.ok, res.errors
    assert res.copper_layer_count == 2
    # Both drill files located via the sibling; this board has no holes, and a file
    # with no hits is still one that was read (#708).
    assert {d["file"]: d["hits"] for d in res.drills} == {
        "rc_filter-PTH.drl": 0, "rc_filter-NPTH.drl": 0}


def test_inspect_bundle_root(rc_bundle):
    # Pointing at the bundle root resolves the same gerbers + drill set.
    res = gi.inspect_gerbers(rc_bundle)
    assert res.ok, res.errors
    assert res.copper_layer_count == 2


def test_diff_manifest_cross_check(rc_bundle):
    diff = gi.diff_gerbers_vs_pcb(
        rc_bundle / "gerbers", RC_PCB, manifest=rc_bundle / "manifest.json"
    )
    d = diff.to_dict()
    man = next(c for c in d["checks"] if c["name"] == "manifest_sha256")
    assert man["ok"], man["detail"]
    assert man["detail"]["checked"] >= 1
    assert not man["detail"]["mismatched"]
    assert not man["detail"]["missing"]


def test_diff_manifest_detects_tamper(rc_bundle, tmp_path):
    # Corrupt one gerber in a copy and confirm the SHA-256 check flags it.
    corrupt = tmp_path / "corrupt"
    shutil.copytree(rc_bundle, corrupt)
    victim = next((corrupt / "gerbers").glob("*-F_Cu.gtl"))
    victim.write_bytes(victim.read_bytes() + b"\nG04 tampered*\n")
    diff = gi.diff_gerbers_vs_pcb(
        corrupt / "gerbers", RC_PCB, manifest=corrupt / "manifest.json"
    )
    man = next(c for c in diff.to_dict()["checks"] if c["name"] == "manifest_sha256")
    assert not man["ok"]
    assert any("F_Cu" in m for m in man["detail"]["mismatched"])
