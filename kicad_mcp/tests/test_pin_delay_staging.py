"""Pin Delay staged onto KiCad pads for KRT time matching."""
from __future__ import annotations

import shutil
from pathlib import Path

from silkrein.route.autorouter import length_match as lm
from silkrein.route.autorouter.pin_delay import board_net_names, stage_pin_delay, validate_pin_delay


def _board(path: Path) -> Path:
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "test")\n'
        '  (layers (0 "F.Cu" signal) (2 "B.Cu" signal))\n'
        '  (net 0 "") (net 1 "D_P") (net 2 "D_N")\n'
        '  (footprint "t:P" (layer "F.Cu") (at 10 10)\n'
        '    (pad "1" smd rect (at 0 0) (size 0.5 0.5) (layers "F.Cu") (net 1 "D_P"))\n'
        '    (pad "2" smd rect (at 2 0) (size 0.5 0.5) (layers "F.Cu") (net 2)))\n'
        ')\n', encoding="utf-8")
    return path


def test_stage_pin_delay_adds_die_delay_to_the_named_nets_pads(tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb")
    before = pcb.read_text(encoding="utf-8")
    out = tmp_path / "staged.kicad_pcb"
    changed, warnings = stage_pin_delay(pcb, {"/D_P": 25.0}, out)
    assert changed is True and warnings == []
    text = out.read_text(encoding="utf-8")
    assert '(die_delay 25)' in text
    assert text.count('(die_delay') == 1
    assert pcb.read_text(encoding="utf-8") == before
    # KRT and KiCad sum die_delay over every pad of a net: two pads get half each
    two = _board(tmp_path / "two.kicad_pcb")
    two.write_text(two.read_text(encoding="utf-8").replace(
        '(net 1 "D_P"))',
        '(net 1 "D_P"))\n    (pad "3" smd rect (at 4 0) (size 0.5 0.5) '
        '(layers "F.Cu") (net 1 "D_P"))'), encoding="utf-8")
    stage_pin_delay(two, {"D_P": 25.0}, out)
    assert out.read_text(encoding="utf-8").count('(die_delay 12.5)') == 2
    # pad 2 only carries (net 2), resolved through the top-level net table
    changed, warnings = stage_pin_delay(pcb, {"D_N": 12.5}, out)
    assert changed and warnings == []
    assert '(die_delay 12.5)' in out.read_text(encoding="utf-8")


def test_stage_pin_delay_kicad10_name_only_pads(tmp_path):
    """KiCad 10 writes ``(net "VCC")`` on pads with no net-id table entry."""
    pcb = tmp_path / "k10.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
        '  (footprint "t:C" (layer "F.Cu") (at 10 10)\n'
        '    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net "VCC"))\n'
        '    (pad "2" smd rect (at 2 0) (size 0.9 1) (layers "F.Cu") (net "VCC")))\n'
        ')\n', encoding="utf-8")
    out = tmp_path / "staged.kicad_pcb"
    changed, warnings = stage_pin_delay(pcb, {"VCC": 30.0}, out)
    assert changed is True and warnings == []
    assert out.read_text(encoding="utf-8").count("(die_delay 15)") == 2


def test_stage_pin_delay_kicad10_hierarchical_name(tmp_path):
    """KiCad 10 pads can carry a leading ``/`` absent from any net declaration."""
    pcb = tmp_path / "k10_slash.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20260206) (generator "pcbnew")\n'
        '  (footprint "t:P" (layer "F.Cu") (at 10 10)\n'
        '    (pad "1" smd rect (at 0 0) (size 0.9 1) (layers "F.Cu") (net "/D_P"))\n'
        '    (pad "2" smd rect (at 2 0) (size 0.9 1) (layers "F.Cu") (net "/D_N")))\n'
        ')\n', encoding="utf-8")
    assert "/D_P" in board_net_names(pcb)
    out = tmp_path / "staged.kicad_pcb"
    changed, warnings = stage_pin_delay(pcb, {"D_P": 25.0}, out)
    assert changed is True and warnings == []
    assert '(die_delay 25)' in out.read_text(encoding="utf-8")


def test_stage_pin_delay_replaces_existing_and_reports_unknown_or_bad(tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb")
    old = '(net 1 "D_P"))'
    new = '(net 1 "D_P") (die_delay 5))\n'
    pcb.write_text(pcb.read_text(encoding="utf-8").replace(old, new),
                   encoding="utf-8")
    out = tmp_path / "staged.kicad_pcb"
    changed, warnings = stage_pin_delay(
        pcb, {"D_P": 30.0, "NOPE": 10.0, "D_N": -1.0, "D_N2": float("nan")}, out)
    assert changed is True
    text = out.read_text(encoding="utf-8")
    assert '(die_delay 30)' in text and '(die_delay 5)' not in text
    assert any("NOPE" in w for w in warnings)
    assert any("non-negative finite" in w for w in warnings)
    clean, bad = validate_pin_delay({"D_P": True, "D_N": "5"})
    assert clean == {} and len(bad) == 2


def test_route_length_matched_stages_pin_delay_and_grades_with_it(
        tmp_path, monkeypatch):
    pcb = _board(tmp_path / "in.kicad_pcb")
    seen: dict = {}

    class _Res:
        ok = True
        reason = ""

        def __init__(self):
            self.stats = {}

        def to_dict(self):
            return {"ok": True}

    class _Backend:
        name = "fake_krt"

        def available(self):
            return True, ""

        def route_pcb(self, path, out, *, nets=None, options=None, timeout_s=600):
            seen["in_text"] = Path(path).read_text(encoding="utf-8")
            shutil.copy2(path, out)
            return _Res()

    monkeypatch.setattr(lm, "analyze_length_match",
                        lambda _pcb, _groups, **kw: seen.setdefault("grade", kw)
                        or {"all_matched": True, "groups": []})
    got = lm.route_length_matched(
        pcb, length_match_groups=[["D_P", "D_N"]], time_matching=True,
        pin_delay_ps={"D_P": 25.0, "NOPE": 5.0}, backend=_Backend(),
        verify=False, amplitude_fallback=False)
    assert got["ok"] is True
    assert '(die_delay 25)' in seen["in_text"]
    assert seen["grade"]["pin_delay_ps"] == {"D_P": 25.0}
    assert got["pin_delay_ps"] == {"D_P": 25.0}
    assert any("NOPE" in w for w in got["pin_delay_warnings"])
    assert any("NOPE" in w for w in got["warnings"])
    assert '(die_delay' not in pcb.read_text(encoding="utf-8")
    # staged die_delay is restored on the shipped board
    assert '(die_delay' not in Path(got["pcb_out"]).read_text(encoding="utf-8")


def test_route_length_matched_copies_design_rules_and_warns_when_ignored(
        tmp_path, monkeypatch):
    pcb = _board(tmp_path / "in.kicad_pcb")
    (tmp_path / "in.kicad_pro").write_text('{"net_settings": {"classes": []}}\n',
                                           encoding="utf-8")
    (tmp_path / "in.kicad_dru").write_text('(version 1)\n', encoding="utf-8")
    seen: dict = {}

    class _Res:
        ok = True
        reason = ""

        def __init__(self):
            self.stats: dict = {}

        def to_dict(self):
            return {"ok": True}

    class _Backend:
        name = "fake_krt"

        def available(self):
            return True, ""

        def route_pcb(self, path, out, *, nets=None, options=None, timeout_s=600):
            staged = Path(path)
            seen["sidecars"] = (
                staged.with_suffix(".kicad_pro").exists(),
                staged.with_suffix(".kicad_dru").exists())
            shutil.copy2(path, out)
            return _Res()

    monkeypatch.setattr(lm, "analyze_length_match",
                        lambda _pcb, _groups, **kw: {"all_matched": True, "groups": []})
    got = lm.route_length_matched(
        pcb, length_match_groups=[["D_P", "D_N"]], time_matching=True,
        pin_delay_ps={"D_P": 25.0}, backend=_Backend(),
        verify=False, amplitude_fallback=False)
    assert got["ok"] is True
    assert seen["sidecars"] == (True, True)
    no_match = lm.route_length_matched(
        pcb, length_match_groups=[["D_P", "D_N"]], time_matching=False,
        pin_delay_ps={"D_P": 25.0}, backend=_Backend(),
        verify=False, amplitude_fallback=False)
    assert no_match["pin_delay_ps"] == {}
    assert any("pin_delay_ps" in w for w in no_match["warnings"])
