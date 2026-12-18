"""#84 (SR-3402) — fab warns when the plot-time refill moves copper a fresh antenna
verdict graded.

The verdict sidecar is keyed on the SHA-256 of the UNREFILLED board, so a refill that
moves copper near the antenna leaves the verdict reading fresh while the gerbers ship
copper the solve never saw. ``_check_zone_refill`` now reads the sidecar by schema
(fab may not import em) and measures the copper the refill moved inside each fresh
antenna's solve region.

No solver: the boards come from ``emit_ifa_board`` (writer only), the sidecar is
faked with the keys ``antenna_gate.write_verdict_sidecar`` writes, and the copper is
plotted by kicad-cli — once refilled (as ``export_fab_package`` plots it) and once
stored (``refill_delta``).
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.openems.ifa_geometry import emit_ifa_board
from tests.test_openems_3396_counterpoise_inset import SEED_PRO, _result

pytest.importorskip("gerbonara")
pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                                reason="kicad-cli not installed")

F0 = 2.45e9
#: A GND pour on F.Cu whose STORED fill is 1 mm larger on every side than its
#: outline — a stale fill, which the refill pulls back to the outline.
_STALE_ZONE = """\t(zone (net 2) (net_name "GND") (layer "F.Cu")
\t\t(uuid "0d5e4f3a-8400-4000-8000-000000000084")
\t\t(hatch edge 0.5)
\t\t(connect_pads (clearance 0.5))
\t\t(min_thickness 0.25)
\t\t(filled_areas_thickness no)
\t\t(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5) (island_removal_mode 1))
\t\t(polygon (pts (xy {a} {b}) (xy {c} {b}) (xy {c} {d}) (xy {a} {d})))
\t\t(filled_polygon (layer "F.Cu") (pts (xy {A} {B}) (xy {C} {B}) (xy {C} {D}) (xy {A} {D}))))
"""


def _emit(tmp_path: Path, name: str, **layout_kw) -> Path:
    pcb = tmp_path / f"{name}.kicad_pcb"
    emit_ifa_board(_result(**layout_kw), pcb)
    shutil.copy(SEED_PRO, pcb.with_suffix(".kicad_pro"))
    return pcb


def _add_stale_pour(pcb: Path, x0: float, board_l: float) -> None:
    """Widen the outline to ``board_l`` and add a stale F.Cu pour at x0..x0+18."""
    text = pcb.read_text()
    text = re.sub(r"\(start 0 0\) \(end 40\.0 0\)", f"(start 0 0) (end {board_l} 0)", text)
    text = re.sub(r"\(start 40\.0 0\) \(end 40\.0 ([\d.]+)\)",
                  rf"(start {board_l} 0) (end {board_l} \1)", text)
    text = re.sub(r"\(start 40\.0 ([\d.]+)\) \(end 0 ", rf"(start {board_l} \1) (end 0 ", text)
    a, b, c, d = x0 + 1, 3.0, x0 + 17, 11.0
    zone = _STALE_ZONE.format(a=a, b=b, c=c, d=d, A=a - 1, B=b - 1, C=c + 1, D=d + 1)
    i = text.index("\t(zone ")
    pcb.write_text(text[:i] + zone + text[i:])


def _sidecar(pcb: Path, *, stale: bool = False) -> None:
    """The keys of ``write_verdict_sidecar`` this check reads; the radiator box and
    port are the emitted board's own (``ifa_geometry``'s AE1 footprint)."""
    from silkroute.core.fab_artifact import sha256_file

    rec = {"antenna_ref": "AE1", "pcb_sha256": "0" * 64 if stale else sha256_file(pcb),
           "f0_hz": F0, "stage": "verdict", "passed": True,
           "subject": {"antenna_ref": "AE1", "found": True,
                       "radiator_bbox": [1.0, 30.0, 20.465, 35.3]},
           "port": {"at": [6.0161, 15.0], "width_mm": 1.4528, "axis": "x"},
           "recipe": {"air_margin_mm": 30.0}}
    pcb.with_name(pcb.stem + ".antenna_verdict.json").write_text(
        json.dumps({"schema": 1, "antennas": {"AE1": rec}}))


def _check(pcb: Path, tmp_path: Path) -> SimpleNamespace:
    from silkroute.core.cli import KiCadCli
    from silkroute.fab import manufacturing

    cli = KiCadCli()
    gerbers = tmp_path / f"{pcb.stem}_gerbers"
    assert cli.export_gerbers(pcb, gerbers, check_zones=True).ok
    pkg = SimpleNamespace(warnings=[], zone_refill=None)
    manufacturing._check_zone_refill(pkg, cli, pcb, gerbers, True)
    assert pkg.zone_refill["checked"] is True, pkg.zone_refill
    return pkg


def _antenna_warnings(pkg) -> list[str]:
    return [w for w in pkg.warnings if "antenna AE1" in w]


def test_a_stale_fill_inside_the_antenna_region_is_warned(tmp_path):
    pcb = _emit(tmp_path, "inside")
    _add_stale_pour(pcb, 20.0, 40.0)         # 20..38 x 2..12: beside the feed
    _sidecar(pcb)
    pkg = _check(pcb, tmp_path)
    assert pkg.zone_refill["changed_layers"] == ["L1,Top"]
    (w,) = _antenna_warnings(pkg)
    assert "antenna AE1" in w and "F.Cu" in w and "STORED, unrefilled copper" in w
    (row,) = pkg.zone_refill["antennas"]["findings"]
    assert row["layer"] == "F.Cu" and row["antenna"] == "AE1"
    # Stored 18 x 10 = 180 mm², refilled the 16 x 8 outline (corners rounded by
    # min_thickness / 2): 52 mm² removed, nothing added.
    assert row["removed_mm2"] == pytest.approx(52.0, abs=1.0)
    assert row["added_mm2"] == pytest.approx(0.0, abs=0.1)
    assert f"{row['moved_mm2']:.2f} mm²" in w
    # The generic SR-2309 warning still stands beside it.
    assert any("changed the copper stored" in x for x in pkg.warnings)


def test_the_same_change_outside_the_region_is_not_an_antenna_warning(tmp_path):
    pcb = _emit(tmp_path, "outside")
    _add_stale_pour(pcb, 120.0, 160.0)       # 120..138: past λ0/2π = 19.5 mm
    _sidecar(pcb)
    pkg = _check(pcb, tmp_path)
    assert pkg.zone_refill["changed_layers"] == ["L1,Top"]
    assert _antenna_warnings(pkg) == []
    ant = pkg.zone_refill["antennas"]
    assert ant["findings"] == [] and "AE1" in ant["regions"]
    region = ant["regions"]["AE1"]["bbox_mm"]
    assert region[2] < 120.0 < 138.0
    moved = pkg.zone_refill["layers"]["L1,Top"]["regions"]["AE1"]
    assert moved["moved_mm2"] == 0.0
    assert any("changed the copper stored" in x for x in pkg.warnings)


def test_a_stale_sidecar_gives_no_fresh_verdict_warning(tmp_path):
    pcb = _emit(tmp_path, "stale")
    _add_stale_pour(pcb, 20.0, 40.0)
    _sidecar(pcb, stale=True)
    pkg = _check(pcb, tmp_path)
    assert pkg.zone_refill["changed_layers"] == ["L1,Top"]
    assert _antenna_warnings(pkg) == []
    ant = pkg.zone_refill["antennas"]
    assert ant["regions"] == {} and ant["findings"] == []
    assert ant["skipped"] == [{"ref": "AE1", "reason": "stale: SHA-256 is not this board's"}]
    assert "regions" not in pkg.zone_refill["layers"]["L1,Top"]


def test_a_freshly_emitted_ifa_board_is_not_warned(tmp_path):
    """SR-3396: the writer stores the inset fill KiCad's refill produces."""
    pcb = _emit(tmp_path, "fresh")
    _sidecar(pcb)
    pkg = _check(pcb, tmp_path)
    assert pkg.zone_refill["changed"] is False
    assert pkg.warnings == []
    assert pkg.zone_refill["antennas"]["findings"] == []
    assert "AE1" in pkg.zone_refill["antennas"]["regions"]


def test_the_pre_3396_counterpoise_is_the_motivating_case(tmp_path):
    """The emission SR-3396 fixed: the counterpoise stored to the board edge, the
    refill pulls it back 0.5 mm on three sides — 49.5 mm² of B.Cu, all of it
    within the antenna's reach on a 40 x 36 mm board."""
    pcb = _emit(tmp_path, "legacy", edge_clearance_mm=0.0)
    _sidecar(pcb)
    pkg = _check(pcb, tmp_path)
    (row,) = pkg.zone_refill["antennas"]["findings"]
    assert row["layer"] == "B.Cu"
    assert row["removed_mm2"] == pytest.approx(49.5, abs=0.5)
    (w,) = _antenna_warnings(pkg)
    assert "B.Cu" in w


def test_no_sidecar_leaves_the_record_as_it_was(tmp_path):
    pcb = _emit(tmp_path, "plain")
    _add_stale_pour(pcb, 20.0, 40.0)
    pkg = _check(pcb, tmp_path)
    assert "antennas" not in pkg.zone_refill
    assert "regions" not in pkg.zone_refill["layers"]["L1,Top"]
    assert _antenna_warnings(pkg) == []
