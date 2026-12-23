"""Waypoint-testpad routing steerability (Phase 19, kickoff Track A2).

FR ignores guidance copper but routes to PADS, so a removable pad on a net forces
FR to route THROUGH a waypoint (freerouting SKILL.md, measured 2026-06-14). These
tests pin the productized loop: the injected testpad is a complete, DSN-exportable
footprint; add/remove round-trips; and (with Freerouting) the route steers through
the waypoint and survives testpad removal 0-unconnected / 0-DRC.
"""
from __future__ import annotations

import re
from pathlib import Path

import pytest

from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import FreeroutingJarBackend
from kicad_mcp.autorouter.waypoint_steer import (
    Waypoint, add_waypoint_testpads, remove_waypoint_testpads,
    nearest_approach, route_through_waypoints)

_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")
R1, R2, WP = (150.0, 120.0), (174.0, 120.0), (162.0, 113.0)

_SPEC = {
    "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
    "parts": [{"ref": "R1", "value": "0", "footprint": "0402"},
              {"ref": "R2", "value": "0", "footprint": "0402"}],
    "nets": [{"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}


def _reposition(text: str) -> str:
    pos = {"R1": R1, "R2": R2}
    out = [text[: text.index("(footprint ")]]
    for seg in text.split("(footprint ")[1:]:
        seg = "(footprint " + seg
        m = re.search(r'\(property "Reference" "([^"]+)"', seg)
        if m and m.group(1) in pos:
            a = _AT.search(seg)
            x, y = pos[m.group(1)]
            seg = seg[:a.start()] + f"(at {x} {y} 0)" + seg[a.end():]
        out.append(seg)
    t = "".join(out)
    t = re.sub(r"\(start [\d.]+ [\d.]+\)", "(start 135.0 105.0)", t, count=1)
    return re.sub(r"\(end [\d.]+ [\d.]+\)", "(end 189.0 135.0)", t, count=1)


def _sig_board(tmp_path: Path) -> Path:
    res = build_project(_SPEC, tmp_path / "p", project_name="wp", place_board=True,
                        sheet_layout="search")   # #366: the spec's net names
    pcb = Path(res["files"]["pcb"])
    pcb.write_text(_reposition(pcb.read_text()))
    return pcb


# --- unit (no Freerouting) ---------------------------------------------------

def test_add_emits_complete_testpad(tmp_path):
    """The injected testpad is a COMPLETE footprint (Reference + Value + pad on
    the right net id) — a partial one silently breaks the DSN export."""
    pcb = _sig_board(tmp_path)
    text, added, skipped = add_waypoint_testpads(
        pcb.read_text(), [Waypoint("SIG", *WP)])
    assert added == ["TP_WP_0"] and not skipped
    block = text.split('(footprint "kicad_mcp:TP_WAYPOINT"')[1].split("(footprint ")[0]
    assert '(property "Reference" "TP_WP_0"' in block
    assert '(property "Value"' in block and "(embedded_fonts no)" in block
    # the pad carries SIG's actual net id from the board table
    sig_id = re.search(r'\(net (\d+) "SIG"\)', pcb.read_text()).group(1)
    assert f'(net {sig_id} "SIG")' in block


def test_unknown_net_is_skipped(tmp_path):
    pcb = _sig_board(tmp_path)
    _t, added, skipped = add_waypoint_testpads(
        pcb.read_text(), [Waypoint("NOPE", *WP)])
    assert added == [] and skipped and skipped[0][0] == "NOPE"


def test_add_remove_roundtrip(tmp_path):
    """Removal deletes every TP_WP_* footprint and leaves the real parts intact."""
    pcb = _sig_board(tmp_path)
    orig = pcb.read_text()
    withpads, added, _ = add_waypoint_testpads(orig, [Waypoint("SIG", *WP)])
    assert "TP_WAYPOINT" in withpads
    cleaned = remove_waypoint_testpads(withpads)
    assert "TP_WAYPOINT" not in cleaned and "TP_WP_" not in cleaned
    assert cleaned.count("(footprint ") == orig.count("(footprint ")


def test_nearest_approach_reads_name_form_segments():
    """Routed boards carry name-form nets — nearest_approach must read (net "SIG")."""
    txt = ('(kicad_pcb (segment (start 160.0 113.0) (end 164.0 113.0) '
           '(width 0.2) (layer "F.Cu") (net "SIG")\n\t)\n)')
    assert nearest_approach(txt, "SIG", 162.0, 113.0) == pytest.approx(0.0, abs=1e-6)
    assert nearest_approach(txt, "GND", 162.0, 113.0) == float("inf")


def test_injected_board_exports_dsn(tmp_path):
    """The testpad-injected board passes the bundled-pcbnew DSN export (the exact
    failure mode of a hand-written partial footprint)."""
    from kicad_mcp.autorouter import dsn as _dsn
    try:
        _dsn.find_kicad_python()
    except Exception as exc:                       # noqa: BLE001
        pytest.skip(f"DSN export unavailable: {exc}")
    pcb = _sig_board(tmp_path)
    text, added, _ = add_waypoint_testpads(pcb.read_text(), [Waypoint("SIG", *WP)])
    withpads = tmp_path / "withpads.kicad_pcb"
    withpads.write_text(text)
    for ext in (".kicad_pro", ".kicad_dru"):
        s = pcb.with_suffix(ext)
        if s.exists():
            (withpads.with_suffix(ext)).write_text(s.read_text())
    res = _dsn.export_dsn(withpads, tmp_path / "out.dsn")
    assert res.get("ok"), res
    assert (tmp_path / "out.dsn").exists()


# --- end-to-end (Freerouting) ------------------------------------------------

@pytest.mark.freerouting
def test_steer_through_waypoint_e2e(tmp_path):
    """The product loop: a waypoint testpad steers SIG through the point and the
    steered copper survives removal, 0 unconnected / 0 DRC."""
    ok, reason = FreeroutingJarBackend().available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")
    pcb = _sig_board(tmp_path)
    # SR-3259: only the waypoint nets are routed by default; this board's GND is
    # open too, so the whole-board steer is asked for.
    out = route_through_waypoints(pcb, FreeroutingJarBackend(),
                                  [Waypoint("SIG", *WP)], passes=25, timeout_s=300,
                                  route_other_nets=True)
    assert out["ok"], out
    assert out["waypoints"][0]["steered"], out["waypoints"]
    assert out["unconnected"] == 0 and out["drc_errors"] == 0, out
    assert out["drc_clean"] and not out["regressed"], out["warnings"]
