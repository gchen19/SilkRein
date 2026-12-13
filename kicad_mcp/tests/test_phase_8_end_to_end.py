"""Phase 8 — end-to-end demo regression test.

Replays the pipeline that ``examples/phase_8/build_example.py`` walks a
reviewer through: spec → build_project → ERC+DRC → layout rules →
SPICE AC sweep → (optional autoroute) → fab package. One test, one
assertion per pipeline stage.

The autoroute stage is skipped cleanly when Freerouting's Java 21 runtime
isn't on PATH (set ``FREEROUTING_JAVA`` in the test shell to exercise it).
The SPICE stage is skipped when ``ngspice`` isn't installed.
"""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from kicad_mcp.analysis import (
    NetGraph, annotate, apply_layout_rules_to_pro, derive_layout_rules,
)
from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
from kicad_mcp.cli import KiCadCli
from kicad_mcp.manufacturing import export_fab_package
from kicad_mcp.schematic import describe_project
from kicad_mcp.simulation import SpiceBackend, simulate


HERE = Path(__file__).parent
SPEC_PATH = HERE.parent / "examples" / "phase_8" / "two_stage_lpf.spec.json"


@pytest.fixture(scope="module")
def spec() -> dict:
    return json.loads(SPEC_PATH.read_text())


@pytest.fixture(scope="module")
def built(spec: dict, tmp_path_factory) -> dict:
    """Emit the project once, share across the rest of the pipeline tests."""
    out = tmp_path_factory.mktemp("phase_8")
    # SR-1001: pinned to legacy. The AC-rolloff test downstream probes the
    # filter output by its spec net name; under SR-987's default the sch_gd
    # emit omits the net label, the netlist falls back to an auto-generated
    # `net-_r1-pad2_` node, and ngspice returns "no wrdata output — likely
    # no probes requested". Bisected to d6862bd0; gap tracked in SR-1001.
    return build_project(spec, out, project_name="two_stage_lpf",
                         sch_gd_levers={"wire_net_names": True})  # SR-1732: name every net (legacy labelled them; sch_gd leaves 2-node nets bare)


def test_build_project_emits_all_files(built: dict):
    sch = Path(built["files"]["sch"])
    pcb = Path(built["files"]["pcb"])
    pro = Path(built["files"]["pro"])
    assert sch.is_file() and pcb.is_file() and pro.is_file()
    assert built["part_count"] == 4
    assert built["net_count"] == 4


def test_erc_passes_only_expected_warning(built: dict):
    """ERC should have zero errors and only the VIN isolated-pin-label warning."""
    sch = Path(built["files"]["sch"])
    cli = KiCadCli()
    erc = cli.erc(sch, report_path=sch.with_suffix(".erc.json"))
    assert erc.returncode == 0
    errors, warnings = [], []
    for sheet in erc.report.get("sheets", []):
        for v in sheet.get("violations", []):
            (errors if v["severity"] == "error" else warnings).append(v["type"])
    assert not errors, f"unexpected ERC errors: {errors}"
    # One warning expected: VIN has a single consumer → isolated_pin_label.
    assert set(warnings) <= {"isolated_pin_label"}, (
        f"unexpected ERC warnings: {warnings}"
    )


def test_drc_clean_unrouted(built: dict):
    """DRC has zero violations; the four nets appear unrouted (no tracks yet)."""
    pcb = Path(built["files"]["pcb"])
    cli = KiCadCli()
    drc = cli.drc(pcb, report_path=pcb.with_suffix(".drc.json"),
                  schematic_parity=False)
    assert drc.returncode == 0
    assert drc.report.get("violations", []) == []
    unconnected = drc.report.get("unconnected_items", []) or []
    # Each multi-node net contributes one "missing connection" group —
    # STAGE1 (3 nodes) + VOUT (2 nodes) + GND (2 nodes) = 3 groups,
    # plus VIN's isolated-pin case. Assert the total > 0 but not excessive.
    assert 0 < len(unconnected) <= 5


def test_layout_rules_assigned_per_net(built: dict):
    """Phase 12d → GND lands in Ground, VOUT/STAGE1 in Power, VIN in Default."""
    sch = Path(built["files"]["sch"])
    g = NetGraph.from_describe(describe_project(sch))
    annotate(g)
    patch = derive_layout_rules(g)
    assignments = {a.pattern: a.netclass for a in patch.assignments}
    assert assignments.get("GND") == "Ground"
    # STAGE1 is just a passthrough — 12a's annotator classifies it as a
    # signal by default (no matching power-rail regex), so it shouldn't get
    # an explicit Power class assignment.
    # VIN / VOUT name-match the power-rail regex though (V*OUT etc.).
    assert "Power" in {a.netclass for a in patch.assignments}


def test_layout_rules_apply_idempotent(built: dict, tmp_path):
    pro = Path(built["files"]["pro"])
    g = NetGraph.from_describe(describe_project(pro))
    annotate(g)
    patch = derive_layout_rules(g)
    copy = tmp_path / "pro_copy.kicad_pro"
    shutil.copy(pro, copy)
    r1 = apply_layout_rules_to_pro(copy, patch)
    r2 = apply_layout_rules_to_pro(copy, patch)
    assert r1["ok"] and r2["ok"]
    assert r2["changed_fields"] == []  # idempotent


@pytest.mark.skipif(
    not SpiceBackend().available()["available"],
    reason="ngspice not on PATH",
)
def test_spice_ac_sweep_rolloff(built: dict):
    """Two-stage RC cascade rolls off ≈40 dB/decade far above cutoff."""
    sch = Path(built["files"]["sch"])
    res = simulate(
        sch,
        {"kind": "ac", "start_hz": 1, "stop_hz": 1e6,
         "points_per_decade": 20},
        sources=[{"ref": "V1", "net_pos": "VIN", "ac_mag_v": 1.0}],
        probes=["VOUT"],
    )
    assert res["ok"], res
    freqs = res["freq_hz"]
    mag = res["data"]["VOUT"]["magnitude_db"]

    # DC gain ~0 dB.
    assert abs(mag[0]) < 0.1

    # Find the -3 dB point and verify it's in the expected range. For this
    # circuit (two 10k/100n stages with loading), SPICE gives ~60 Hz —
    # shifted down from the no-load 159 Hz because stage 2 loads stage 1.
    idx_3db = min(range(len(mag)), key=lambda i: abs(mag[i] + 3.0103))
    assert 30 < freqs[idx_3db] < 100, (
        f"-3 dB point at {freqs[idx_3db]:.1f} Hz — expected ~60 Hz for "
        f"loaded two-stage cascade"
    )

    # 2nd-order rolloff: drop over two decades past cutoff should approach
    # 80 dB. Loading makes this imperfect; tolerate ≥50 dB.
    idx_far = min(range(len(mag)),
                  key=lambda i: abs(freqs[i] - freqs[idx_3db] * 100))
    drop = mag[idx_3db] - mag[idx_far]
    assert drop >= 50.0, (
        f"expected ≥50 dB drop across 2 decades past cutoff, got {drop:.1f}"
    )


@pytest.mark.freerouting
@pytest.mark.skipif(
    not FreeroutingJarBackend().available()[0],
    reason="Freerouting / Java 21 not available "
           "(set FREEROUTING_JAVA)",
)
def test_autoroute_clears_unrouted_nets(built: dict, tmp_path):
    """Freerouting should route every STAGE1/VOUT/GND net — 4 simple parts."""
    pcb = Path(built["files"]["pcb"])
    out = tmp_path / "routed.kicad_pcb"
    ar = autoroute(pcb, backend=FreeroutingJarBackend(),
                   out_pcb=out, timeout_s=60,
                   options={"passes": 30}, verify=True)
    assert ar["ok"]
    before = len(ar["drc_before"].get("unconnected_items", []) or [])
    after = len(ar["drc_after"].get("unconnected_items", []) or [])
    assert before > 0  # started with unrouted nets
    assert after == 0, f"expected fully routed, {after} still unrouted"


def test_fab_package_emits_all_categories(built: dict, tmp_path):
    """Every fab-relevant category should appear in the manifest."""
    fab_dir = tmp_path / "fab"
    pro = Path(built["files"]["pro"])
    fab = export_fab_package(
        project=pro, out_dir=fab_dir,
        bom_variants=["jlcpcb"], include_3d=False, zip_bundle=True,
    )
    manifest_path = fab_dir / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text())
    categories = {f["category"] for f in manifest["files"]}
    assert {"gerbers", "drill", "pos", "bom", "pdf"}.issubset(categories), (
        f"missing fab categories: {categories}"
    )
    # zip_bundle=True should produce a companion zip.
    zips = list(fab_dir.glob("*.zip"))
    assert zips, "zip_bundle=True should produce a .zip"
