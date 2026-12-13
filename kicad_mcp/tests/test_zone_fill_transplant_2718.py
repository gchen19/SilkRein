"""SR-2718 — a refill-and-save keeps the stored fill of every zone it did not change.

KiCad 10's filler is bistable (SR-2698), so a refill that moved no copper still
rewrote the GND / +VSYS / +BATT F.Cu fills of solar_charger. The callers that
refill and save (router graders, the plane tools, the KRT arm, the cooperative
finish) now go through :mod:`kicad_mcp.zone_fill_transplant`: a zone the refill
only jittered keeps the baseline's fill — but only when nothing near its fill
changed, its definition and the rules are the same, and no neighbour next to it
took KiCad's fill. Then DRC on the saved board must match DRC on KiCad's own fill.
"""
from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from kicad_mcp.zone_fill_transplant import (
    kept_fill_violations,
    refill_then_drc,
    transplant_unchanged_fills,
)

HERE = Path(__file__).parent
TWO_STATES = HERE / "datasets" / "zone_fill_jitter_2698" / "batt_fcu_two_states.json"
SOLAR = HERE.parent.parent / "solar_charger"
BATT = "b968fb39-2eb4-4517-95e9-62d3124c973c"
OTHER = "0000aaaa-0000-0000-0000-000000000001"

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")


def _states() -> tuple[np.ndarray, np.ndarray]:
    d = json.loads(TWO_STATES.read_text())
    return np.array(d["state_a"], dtype=float), np.array(d["state_b"], dtype=float)


def _zone(uuid: str, net: str, fill: np.ndarray, *, clearance: float = 0.16,
          layer: str = "F.Cu") -> str:
    # The outline is the zone's own (fixed); the fill is what a refill computed.
    x0, y0 = np.floor(fill.min(axis=0)) - 1
    x1, y1 = np.ceil(fill.max(axis=0)) + 1
    pts = " ".join(f"(xy {x:.6f} {y:.6f})" for x, y in fill)
    return (f'\t(zone\n\t\t(net "{net}")\n\t\t(layer "{layer}")\n\t\t(uuid "{uuid}")\n'
            f"\t\t(connect_pads\n\t\t\t(clearance {clearance})\n\t\t)\n"
            f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1})"
            f" (xy {x0} {y1})\n\t\t\t)\n\t\t)\n"
            f'\t\t(filled_polygon\n\t\t\t(layer "{layer}")\n\t\t\t(pts\n\t\t\t\t{pts}\n'
            "\t\t\t)\n\t\t)\n\t)\n")


def _segment(x0, y0, x1, y1, *, layer="F.Cu", net='"X"') -> str:
    return (f"\t(segment\n\t\t(start {x0} {y0})\n\t\t(end {x1} {y1})\n\t\t(width 0.2)\n"
            f'\t\t(layer "{layer}")\n\t\t(net {net})\n\t\t(uuid "seg-{x0}-{y0}-{layer}")\n\t)\n')


def _via(x, y) -> str:
    return (f'\t(via\n\t\t(at {x} {y})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(net "X")\n\t\t(uuid "via-{x}-{y}")\n\t)\n')


def _board(*items: str, nets: str = "") -> str:
    return "(kicad_pcb\n\t(version 20241229)\n" + nets + "".join(items) + ")\n"


def _pair(tmp_path: Path, base_items, saved_items) -> tuple[Path, Path]:
    """``base.kicad_pcb`` (state_a fill) and ``saved.kicad_pcb`` (state_b: the
    refill's jitter), each with their own extra items."""
    a, b = _states()
    base, saved = tmp_path / "base.kicad_pcb", tmp_path / "saved.kicad_pcb"
    base.write_text(_board(_zone(BATT, "+BATT", a), *base_items))
    saved.write_text(_board(_zone(BATT, "+BATT", b), *saved_items))
    return base, saved


def _fill_text(board: Path, uuid: str = BATT) -> str:
    text = board.read_text()
    at = text.index(f'(uuid "{uuid}")')
    block = text[text.rfind("\t(zone\n", 0, at):text.index("\n\t)\n", at)]
    return block[block.index("\t\t(filled_polygon"):]


def _vertex(i: int = 0) -> tuple[float, float]:
    a, _ = _states()
    return float(a[i, 0]), float(a[i, 1])


# --- the decision ---------------------------------------------------------------------

def test_a_jitter_zone_with_nothing_changed_keeps_the_baseline_fill(tmp_path):
    base, saved = _pair(tmp_path, [], [])
    tr = transplant_unchanged_fills(saved, base)
    assert tr["checked"] and tr["kept"] == [BATT], tr
    assert _fill_text(saved) == _fill_text(base)
    assert tr["fill_lines_restored"] > 0


def test_a_track_added_near_the_fill_takes_kicads_fill(tmp_path):
    """The issue's warning: the fills differ only by jitter, but the copper beside
    them moved — tolerance alone does not prove the old fill clears it."""
    x, y = _vertex()
    base, saved = _pair(tmp_path, [], [_segment(x + 0.3, y, x + 0.3, y + 1)])
    before = saved.read_text()
    tr = transplant_unchanged_fills(saved, base)
    assert tr["kept"] == [] and BATT in tr["kicad_fill"], tr
    assert saved.read_text() == before          # KiCad's fill, untouched


def test_a_track_moved_a_hair_near_the_fill_takes_kicads_fill(tmp_path):
    x, y = _vertex()
    base, saved = _pair(tmp_path, [_segment(x + 0.3, y, x + 0.3, y + 1)],
                        [_segment(x + 0.35, y, x + 0.35, y + 1)])
    assert transplant_unchanged_fills(saved, base)["kept"] == []


def test_a_via_near_the_fill_counts_on_every_layer(tmp_path):
    x, y = _vertex()
    base, saved = _pair(tmp_path, [], [_via(x + 0.4, y)])
    assert transplant_unchanged_fills(saved, base)["kept"] == []


def test_a_change_far_from_the_fill_keeps_it(tmp_path):
    base, saved = _pair(tmp_path, [], [_segment(180, 40, 185, 40)])
    assert transplant_unchanged_fills(saved, base)["kept"] == [BATT]


def test_a_track_near_the_fill_on_another_layer_keeps_it(tmp_path):
    x, y = _vertex()
    base, saved = _pair(tmp_path, [], [_segment(x + 0.3, y, x + 0.3, y + 1, layer="B.Cu")])
    assert transplant_unchanged_fills(saved, base)["kept"] == [BATT]


def test_the_kicad_9_to_10_respelling_is_not_a_change(tmp_path):
    """Net numbers → names, uuids, number formatting: a resave, not an edit."""
    x, y = _vertex()
    nets = '\t(net 0 "")\n\t(net 7 "X")\n'
    a, b = _states()
    base, saved = tmp_path / "base.kicad_pcb", tmp_path / "saved.kicad_pcb"
    base.write_text(_board(_zone(BATT, "+BATT", a),
                           _segment(f"{x + 0.3:.6f}", y, x + 0.3, y + 1, net="7"), nets=nets))
    saved.write_text(_board(_zone(BATT, "+BATT", b), _segment(x + 0.3, y, x + 0.3, y + 1)))
    assert transplant_unchanged_fills(saved, base)["kept"] == [BATT]


def test_a_changed_zone_definition_or_rules_take_kicads_fill(tmp_path):
    a, b = _states()
    base, saved = tmp_path / "base.kicad_pcb", tmp_path / "saved.kicad_pcb"
    base.write_text(_board(_zone(BATT, "+BATT", a)))
    saved.write_text(_board(_zone(BATT, "+BATT", b, clearance=0.2)))
    tr = transplant_unchanged_fills(saved, base)
    assert tr["kept"] == [] and tr["kicad_fill"][BATT] == "zone definition differs"

    saved.write_text(_board(_zone(BATT, "+BATT", b)))
    rules = tmp_path / "rules"
    rules.mkdir()
    (rules / "r.kicad_pro").write_text(json.dumps(
        {"net_settings": {"classes": [{"name": "Default", "clearance": 0.3}]}}))
    tr = transplant_unchanged_fills(saved, base, rules_from=rules / "r.kicad_pcb")
    assert tr["kept"] == [] and tr["kicad_fill"][BATT] == "design rules differ"


def test_a_neighbour_that_moved_next_to_it_drags_it_along(tmp_path):
    a, b = _states()
    x0, y0 = a.min(axis=0)
    near = np.array([(x0 - 3, y0), (x0 - 0.6, y0), (x0 - 0.6, y0 + 4), (x0 - 3, y0 + 4)])
    far = near + np.array([-40.0, 0.0])
    for nb, kept in ((near, []), (far, [BATT])):
        base, saved = tmp_path / "base.kicad_pcb", tmp_path / "saved.kicad_pcb"
        base.write_text(_board(_zone(BATT, "+BATT", a), _zone(OTHER, "GND", nb)))
        moved = nb + np.array([0.0, 1.0])               # a real change of the neighbour
        saved.write_text(_board(_zone(BATT, "+BATT", b), _zone(OTHER, "GND", moved)))
        tr = transplant_unchanged_fills(saved, base)
        assert OTHER in tr["changed"] and tr["kept"] == kept, tr


def test_an_unreadable_baseline_leaves_kicads_fill(tmp_path):
    _, saved = _pair(tmp_path, [], [])
    before = saved.read_text()
    tr = transplant_unchanged_fills(saved, tmp_path / "missing.kicad_pcb")
    assert tr["checked"] is False and saved.read_text() == before


# --- the DRC backstop ----------------------------------------------------------------

def _v(kind, *uuids):
    return {"type": kind, "items": [{"uuid": u} for u in uuids]}


def test_kept_fill_violations_flags_clearance_always_and_others_when_new():
    tr = {"kept": [BATT]}
    old_thermal = _v("starved_thermal", BATT, "pad1")
    before = {"violations": [old_thermal, _v("clearance", BATT, "t1")]}
    assert kept_fill_violations(tr, before, {"violations": [old_thermal]}) == []
    assert kept_fill_violations(tr, before, {"violations": [_v("clearance", BATT, "t1")]}) == [BATT]
    assert kept_fill_violations(
        tr, before, {"violations": [_v("starved_thermal", BATT, "pad2")]}) == [BATT]
    assert kept_fill_violations(tr, before, {"violations": [_v("clearance", "x", "y")]}) == []


def test_a_flagged_restore_is_refilled_with_kicads_fill(tmp_path):
    base, saved = _pair(tmp_path, [], [])
    kicad_text = saved.read_text()
    calls = []

    def refill_zones(board, rules_from=None):
        calls.append("refill")
        Path(board).write_text(kicad_text)
        return SimpleNamespace(ok=True, renetted_vias=[])

    reports = iter([{"violations": [_v("clearance", BATT, "t1")]}, {"violations": []}])
    cli = SimpleNamespace(refill_zones=refill_zones)
    _, tr, after = refill_then_drc(cli, saved, baseline=base, rules_from=None,
                                   drc=lambda: SimpleNamespace(report=next(reports)),
                                   before_report={"violations": []})
    assert calls == ["refill", "refill"]
    assert tr["reverted"] == [BATT] and tr["kept"] == []
    assert saved.read_text() == kicad_text and after.report == {"violations": []}


# --- the callers ---------------------------------------------------------------------

class _FakeCli:
    """Refill = KiCad's jittered fill (state_b); DRC = clean."""

    def __init__(self, kicad_text: str):
        self.kicad_text, self.refills = kicad_text, []

    def refill_zones(self, board, rules_from=None):
        self.refills.append((Path(board), rules_from))
        Path(board).write_text(self.kicad_text)
        return SimpleNamespace(ok=True, renetted_vias=[])

    def drc(self, board, report_path=None, schematic_parity=False, rules_from=None, **_):
        return SimpleNamespace(report={"violations": [], "unconnected_items": []})


def test_the_router_and_plane_grader_ships_the_baseline_fill(tmp_path):
    """``drc_before_after`` — the after-DRC of autoroute's DSN path, the plane tools
    (repair_planes / route_planes / stitch_planes) and ``grade_routed``'s sibling."""
    from kicad_mcp.autorouter._verify import drc_before_after

    base, saved = _pair(tmp_path, [], [])
    kicad = saved.read_text()
    routed = tmp_path / "routed.kicad_pcb"
    shutil.copy(base, routed)                         # the router left the fill alone
    cli = _FakeCli(kicad)
    out = drc_before_after(base, routed, cli, tmp_path)
    assert cli.refills and out["zone_fill_transplant"]["kept"] == [BATT], out
    assert _fill_text(routed) == _fill_text(base)


def test_the_krt_grader_ships_the_baseline_fill(tmp_path):
    from kicad_mcp.autorouter.engines import grade_routed

    base, saved = _pair(tmp_path, [], [])
    routed = tmp_path / "routed.kicad_pcb"
    shutil.copy(base, routed)
    out = grade_routed(base, routed, _FakeCli(saved.read_text()), workdir=tmp_path)
    assert out["zone_fill_transplant"]["kept"] == [BATT]
    assert _fill_text(routed) == _fill_text(base)


# --- the testbed: diff size and DRC parity --------------------------------------------

def _fill_lines(p: Path) -> list[str]:
    out, inside = [], False
    for ln in p.read_text().splitlines():
        if ln.startswith("\t\t(filled_polygon"):
            inside = True
        elif ln.startswith(("\t\t(", "\t)")):
            inside = False
        if inside:
            out.append(ln)
    return out


def _fill_lines_changed(a: Path, b: Path) -> int:
    import difflib
    return sum(1 for ln in difflib.unified_diff(_fill_lines(a), _fill_lines(b), lineterm="", n=0)
               if ln[:1] in "+-" and not ln.startswith(("+++", "---")))


def _drc_keys(cli, board: Path, tmp: Path):
    from collections import Counter
    r = cli.drc(board, report_path=tmp / f"{board.stem}.drc.json", schematic_parity=False,
                rules_from=board)
    assert r.report is not None, (r.stderr or "")[-400:]
    rows = r.report.get("violations", []) + r.report.get("unconnected_items", [])
    return Counter((v["type"], tuple(sorted(i.get("uuid", "") for i in v["items"])))
                   for v in rows)


def _testbed(tmp_path: Path, edit=None) -> tuple[Path, Path, Path]:
    """``base`` (the testbed refilled twice by this build — a fixed point, SR-2698's
    note on the first save), ``kicad`` (refilled again) and ``kept`` (refilled
    again, then the transplant); the edit, if any, on the last two. Copies only."""
    from kicad_mcp.drc import run_refill_zones

    d = tmp_path / "base"
    d.mkdir()
    for name in ("solar_charger.kicad_pcb", "solar_charger.kicad_pro"):
        shutil.copyfile(SOLAR / name, d / name)
    base = d / "solar_charger.kicad_pcb"
    for _ in range(2):
        assert run_refill_zones(base, rules_from=base).ok
    paths = [base]
    for name in ("kicad", "kept"):
        (tmp_path / name).mkdir()
        p = tmp_path / name / "solar_charger.kicad_pcb"
        shutil.copyfile(d / "solar_charger.kicad_pro", p.with_suffix(".kicad_pro"))
        p.write_text(base.read_text() if edit is None else edit(base.read_text()))
        paths.append(p)
    return tuple(paths)


@needs_cli
@pytest.mark.parametrize("edit", ["none", "delete_b_cu_track"])
def test_the_testbed_saves_only_moved_fills_and_drc_matches_kicads(tmp_path, edit):
    """No-op refill-and-save of solar_charger: zero fill lines change (KiCad's own
    save rewrites hundreds). One real change — a B.Cu track inside the B.Cu GND
    pour deleted — takes KiCad's fill for that pour even when it moves by less
    than the jitter tolerance, and the saved board's DRC equals DRC of KiCad's
    own refill either way."""
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.zone_fill_transplant import refill_keeping_fills

    def cut(text: str) -> str:
        seg = re.search(r'\t\(segment\n(?:\t\t.*\n)*?\t\t\(uuid "62a45e5e-c102-42d9-9596-'
                        r'ddd21903774a"\)\n\t\)\n', text)
        assert seg, "testbed track 62a45e5e not found"
        return text[:seg.start()] + text[seg.end():]

    base, kicad, kept = _testbed(tmp_path, None if edit == "none" else cut)
    cli = KiCadCli()
    assert cli.refill_zones(kicad, rules_from=kicad).ok
    res, tr = refill_keeping_fills(cli, kept, baseline=base, rules_from=kept)
    assert res.ok and tr and tr["checked"], tr
    if edit == "none":
        assert not tr["changed"] and not tr["kicad_fill"], tr
        assert _fill_lines_changed(base, kept) == 0
    else:
        assert "869d419c-10bc-401a-8d90-01d52861a016" not in tr["kept"], tr   # GND B.Cu
        assert _fill_lines_changed(base, kept) <= _fill_lines_changed(base, kicad)
    assert _drc_keys(cli, kept, tmp_path) == _drc_keys(cli, kicad, tmp_path)
