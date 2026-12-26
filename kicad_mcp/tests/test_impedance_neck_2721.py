"""SR-2721 — Freerouting necks an impedance-class track below its ``.kicad_dru``
width, and autoroute's verdict must say so.

Two defects, measured on the SR-2641 board (``jlcpcb_4layer`` +
``controlled_impedance``, RF_FEED 50 ohm at 0.35 mm, USB_D+/- in
``DiffPair_USB`` at 0.266 mm), routed by Freerouting 2.5.0:

* **The gate.** The after-DRC graded the routed copy with only its
  ``.kicad_pro`` beside it, so the ``z50_RF_FEED`` / ``zdiff90_DiffPair_USB``
  width rules were never read: 6 ``track_width`` errors, ``drc_delta`` 0. The
  routed board also shipped without its ``.kicad_dru``.
* **The router.** FR's fanout micro-neckdown takes the class width to 3/4
  (0.266 -> 0.1994, 0.35 -> 0.2624 mm), above the board's 0.127 mm minimum, so
  the SR-2332 neck repair never looked at it.

Freerouting 2.6.0 (#510) no longer necks in its fanout stage when automatic
neck-down is off, so on 2.6+ the live test asserts the raw route holds every
class width; the repair is still covered by the unit tests on planted segments.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter.neck_repair import (
    dru_floors_track_width,
    repair_sub_min_tracks,
    rule_width_targets,
)

_HEAD = '(kicad_pcb\n\t(version 20241229)\n'
_DRU = ('(version 1)\n(rule "zdiff90_DiffPair_USB"\n'
        '\t(condition "A.NetClass == \'DiffPair_USB\'")\n'
        '\t(constraint track_width (min 0.266mm) (opt 0.266mm) (max 0.266mm)))\n')


def _seg(uid, x0, w, net='"USB_D+"', locked=False):
    lk = "\t\t(locked yes)\n" if locked else ""
    return (f'\t(segment\n\t\t(start {x0} 10)\n\t\t(end {x0 + 1} 10)\n\t\t(width {w})\n'
            f'\t\t(layer "F.Cu")\n{lk}\t\t(net {net})\n\t\t(uuid "{uid}")\n\t)\n')


def _board(*segs):
    return _HEAD + "".join(segs) + ")\n"


def _tw(uid, min_mm, actual):
    return {"type": "track_width", "severity": "error",
            "description": (f"Track width (board setup constraints min width "
                            f"{min_mm:.4f} mm; actual {actual:.4f} mm)"),
            "items": [{"uuid": uid}]}


def test_rule_width_targets_reads_the_min_off_kicads_own_report():
    routed = _board(_seg("a1", 0, 0.1994), _seg("a2", 2, 0.266),
                    _seg("bf", 4, 0.2624, net='"RF_FEED"'),
                    _seg("cc", 6, 0.1994, locked=True))
    report = {"violations": [_tw("a1", 0.266, 0.1994), _tw("bf", 0.35, 0.2624),
                             _tw("cc", 0.266, 0.1994),
                             {"type": "clearance", "severity": "error",
                              "description": "min width 9 mm", "items": [{"uuid": "a2"}]}]}
    got = {t["uuid"]: t["target"] for t in rule_width_targets(report, routed, _HEAD + ")\n")}
    assert got == {"a1": 0.266, "bf": 0.35}          # locked + non-track_width skipped


def test_repair_widens_each_track_to_its_own_rule_width(tmp_path):
    pin, routed = tmp_path / "in.kicad_pcb", tmp_path / "out.kicad_pcb"
    pin.write_text(_HEAD + ")\n")
    routed.write_text(_board(_seg("a1", 0, 0.1994), _seg("bf", 2, 0.2624, net='"RF_FEED"')))
    mins = {"a1": 0.266, "bf": 0.35}

    def grade(board):
        hits = re.finditer(r'\(width ([\d.]+)\).*?\(uuid "(\w+)"\)', board.read_text(),
                           re.DOTALL)
        return {"violations": [_tw(m[2], mins[m[2]], float(m[1])) for m in hits
                               if float(m[1]) < mins[m[2]] - 1e-4]}

    # rule widths sit ABOVE the board minimum, so the SR-2332 floor alone finds nothing
    assert repair_sub_min_tracks(pin, routed, 0.127, grade, tmp_path)["found"] == 0
    info = repair_sub_min_tracks(pin, routed, 0.127, grade, tmp_path, rule_widths=True)
    assert info["adopted"] and info["widened"] == 2 and info["rule_width_found"] == 2
    assert grade(routed) == {"violations": []}
    assert routed.read_text() == _board(_seg("a1", 0, 0.266),
                                        _seg("bf", 2, 0.35, net='"RF_FEED"'))
    json.dumps(info)


def test_dru_floors_track_width(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    assert not dru_floors_track_width(pcb)
    pcb.with_suffix(".kicad_dru").write_text("(version 1)\n")
    assert not dru_floors_track_width(pcb)
    pcb.with_suffix(".kicad_dru").write_text(_DRU)
    assert dru_floors_track_width(pcb)


def test_neck_stage_runs_on_a_dru_width_rule_without_a_board_minimum(tmp_path, monkeypatch):
    from kicad_mcp.autorouter import neck_repair as nr
    from kicad_mcp.autorouter.orchestrator import _AutoroutePass
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_HEAD + ")\n")
    pcb.with_suffix(".kicad_dru").write_text(_DRU)
    seen = []
    monkeypatch.setattr(nr, "repair_sub_min_tracks",
                        lambda *a, **k: seen.append((a, k)) or {"found": 1})
    p = SimpleNamespace(options={}, pcb=pcb, cli=None, workdir=tmp_path,
                        pcb_out_tmp=pcb, neck_repair_info=None,
                        backend=SimpleNamespace(name="freerouting-jar", version="2.5.0"))
    _AutoroutePass.neck_repair(p)
    ((args, kw),) = seen
    assert args[2] == 0.0 and kw == {"rule_widths": True}


def test_after_drc_reads_the_input_boards_dru(tmp_path):
    """The verdict DRC is handed the INPUT board as its rules source, so the
    ``.kicad_dru`` beside it is staged in — the same rules the before-DRC read."""
    from kicad_mcp.autorouter.orchestrator import _AutoroutePass
    pcb, routed = tmp_path / "b.kicad_pcb", tmp_path / "w" / "b.routed.kicad_pcb"
    routed.parent.mkdir()
    for f in (pcb, routed):
        f.write_text(_HEAD + ")\n")
    calls = []

    def drc(board, report_path=None, schematic_parity=False, rules_from=None):
        calls.append((Path(board), Path(rules_from)))
        return SimpleNamespace(report={"violations": [], "unconnected_items": []})

    p = SimpleNamespace(pcb=pcb, verify=True, cli=SimpleNamespace(drc=drc),
                        workdir=routed.parent, pcb_out_tmp=routed,
                        cooperative_summary=None, result={})
    _AutoroutePass.verify_drc(p)
    assert calls == [(pcb, pcb), (routed, pcb)]


def test_ship_carries_the_dru(tmp_path):
    from kicad_mcp.autorouter.orchestrator import _AutoroutePass
    pcb = tmp_path / "b.kicad_pcb"
    tmp = tmp_path / "w" / "b.routed.kicad_pcb"
    final = tmp_path / "out" / "b.routed.kicad_pcb"
    tmp.parent.mkdir()
    for f in (pcb, tmp):
        f.write_text(_HEAD + ")\n")
    pcb.with_suffix(".kicad_pro").write_text("{}")
    pcb.with_suffix(".kicad_dru").write_text(_DRU)
    p = SimpleNamespace(pcb=pcb, pcb_out_final=final, pcb_out_tmp=tmp,
                        result={"backend_result": {}})
    _AutoroutePass.ship(p)
    assert Path(p.result["dru_out"]).read_text() == _DRU
    assert p.result["dru_out"] == str(final.with_suffix(".kicad_dru"))


# --------------------------------------------------------------------------
# the measured board, Freerouting in the loop
# --------------------------------------------------------------------------

def _spec() -> dict:
    return {
        "parts": [
            {"ref": "U1", "value": "MCU", "footprint": "SOIC-8", "at_mm": [100, 50]},
            {"ref": "J1", "value": "USB", "footprint": "SOIC-8", "at_mm": [120, 50]},
            {"ref": "J2", "value": "ANT", "footprint": "SOIC-8", "at_mm": [110, 65]}],
        "nets": [
            {"name": "RF_FEED", "nodes": [["U1", "1"], ["J2", "1"]]},
            {"name": "GND", "nodes": [["U1", "2"], ["J1", "2"], ["J2", "2"]]},
            {"name": "USB_D+", "nodes": [["U1", "3"], ["J1", "3"]]},
            {"name": "USB_D-", "nodes": [["U1", "4"], ["J1", "4"]]}],
        "board": {"layers": 4, "fab_profile": "jlcpcb_4layer", "controlled_impedance": True,
                  "impedance_solve": "height",      # the default before #831: 0.35 mm is kept
                  "impedance_targets": [
                      {"net": "RF_FEED", "z0": 50, "width_mm": 0.35, "layer": "F.Cu"}]}}


def _kicad_track_width_errors(cli, routed: Path, tmp: Path) -> int:
    """KiCad's own count, on the SHIPPED bundle (no staging): the oracle."""
    rep = cli.drc(routed, report_path=tmp / "oracle.json", schematic_parity=False).report
    return sum(v["type"] == "track_width" for v in rep.get("violations") or [])


@pytest.mark.freerouting
def test_impedance_neck_is_reported_then_repaired(tmp_path):
    if shutil.which("kicad-cli") is None:
        pytest.skip("kicad-cli not on PATH")
    from kicad_mcp.authoring import build_project
    from kicad_mcp.autorouter import FreeroutingJarBackend, autoroute
    from kicad_mcp.autorouter.freerouting import _jar_version_tuple
    from kicad_mcp.cli import KiCadCli
    backend = FreeroutingJarBackend()
    ok, why = backend.available()
    if not ok:
        pytest.skip(why)
    if _jar_version_tuple(backend.version) < (2, 3):
        pytest.skip("the fanout neck is a 2.3+ behaviour")
    assert build_project(_spec(), str(tmp_path), project_name="b", schematic=False)["ok"]
    pcb, cli = tmp_path / "b.kicad_pcb", KiCadCli()

    # the gate: with the repair off the necks are on the verdict, not hidden
    raw = autoroute(pcb, backend, options={"neck_repair": False}, timeout_s=300.0,
                    out_pcb=tmp_path / "raw.kicad_pcb")
    n_raw = _kicad_track_width_errors(cli, tmp_path / "raw.kicad_pcb", tmp_path)
    assert raw["drc_errors_by_type"].get("track_width", 0) == n_raw
    if _jar_version_tuple(backend.version) < (2, 6):
        assert raw["drc_clean"] is False and n_raw > 0
    else:
        # #510: 2.6.0's fanout stage no longer necks a class below its width
        # with automatic neck-down off (upstream b51633f0), so there is
        # nothing to repair; a jar that necks again fails here.
        assert n_raw == 0, n_raw
    assert Path(raw["dru_out"]).is_file()

    # the router: the shipped route holds every class width
    fixed = autoroute(pcb, backend, timeout_s=300.0, out_pcb=tmp_path / "fixed.kicad_pcb")
    assert fixed["ok"]
    assert _kicad_track_width_errors(cli, tmp_path / "fixed.kicad_pcb", tmp_path) == 0
    assert fixed["drc_errors_by_type"].get("track_width", 0) == 0
    if n_raw:
        assert fixed["neck_repair"]["rule_width_found"] == n_raw
    else:   # 2.6+: nothing to repair, so the repair does not run (#510)
        assert (fixed.get("neck_repair") or {}).get("rule_width_found", 0) == 0
