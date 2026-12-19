"""#248 — the IPC ``drc_delta`` is graded after a refill and matches violations by item.

The board in KiCad's memory is stood in for by :class:`FileBoard`, whose
``get_as_string`` returns a board text the test edits; the DRC is the real
kicad-cli on a copy. The same claims against a live PCB editor are in
``test_solar_charger.py`` under ``_require_ipc``.
"""
from __future__ import annotations

import shutil
from types import SimpleNamespace

import pytest
from silkroute.core import ipc
from silkroute.core.cli import KiCadCli
from silkroute.core.drc_delta import match_violations, violation_key

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _v(uuids, x=1.0, desc="Clearance violation (clearance 0.2 mm; actual 0.1 mm)",
       type_="clearance", severity="error", text="Pad 1 [{n}] of R1"):
    return {"type": type_, "severity": severity, "description": desc,
            "items": [{"uuid": u, "description": text.format(n=u), "pos": {"x": x + k, "y": 2.0}}
                      for k, u in enumerate(uuids)]}


def _rep(*violations, opens=(), **kw):
    return {"violations": list(violations), "unconnected_items": list(opens), **kw}


def test_key_ignores_position_item_order_and_measured_value():
    a = _v(["p", "q"], x=1.0)
    b = _v(["q", "p"], x=1.1, desc="Clearance violation (clearance 0.2 mm; actual 0.05 mm)")
    assert violation_key(a) == violation_key(b)
    assert violation_key(a) != violation_key(_v(["p", "r"]))
    assert violation_key(a) != violation_key(_v(["p", "q"], type_="shorting_items"))
    assert violation_key(a) != violation_key(_v(["p", "q"], severity="warning"))


def test_reports_that_differ_only_in_pos_are_moved_not_added():
    before, after = _rep(_v(["p", "q"], x=1.0)), _rep(_v(["p", "q"], x=1.1))
    delta = ipc._drc_delta(before, after)
    assert delta["totals"] == {"before": 1, "after": 1, "added": 0, "removed": 0,
                               "moved": 1, "net": 0}
    kind = delta["by_kind"]["violations"]
    assert kind["added"] == kind["removed"] == [] and kind["unchanged_count"] == 0
    assert kind["moved"] == [{"before": before["violations"][0],
                              "after": after["violations"][0], "changed": ["items"]}]


def test_a_worse_measured_value_is_visible():
    worse = _v(["p", "q"], desc="Clearance violation (clearance 0.2 mm; actual 0.01 mm)")
    (m,) = match_violations([_v(["p", "q"])], [worse]).moved
    assert m["changed"] == ["description"] and "0.01" in m["after"]["description"]


def test_a_second_violation_of_one_item_pair_is_added():
    """Same items, two places: a set of keys would swallow the new one."""
    m = match_violations([_v(["p", "q"], x=1.0)], [_v(["p", "q"], x=5.0), _v(["p", "q"], x=1.0)])
    assert m.unchanged == 1 and m.moved == [] and m.removed == []
    assert [v["items"][0]["pos"]["x"] for v in m.added] == [5.0]


def test_items_without_a_stored_uuid_still_match():
    """KiCad numbers such items afresh on every load."""
    a, b = _v(["p", "q"], text="Track [N]"), _v(["r", "s"], text="Track [N]")
    assert match_violations([a], [b]).unchanged == 1


def test_an_open_redrawn_on_its_net_is_moved_and_one_more_is_added():
    def op(*uuids):
        return _v(uuids, desc="Missing connection between items", type_="unconnected_items",
                  text="Pad 1 [GND] of C1 on F.Cu")
    old, redrawn = op("a", "b"), op("a", "c")
    redrawn["items"][1]["pos"]["x"] = 9.0
    kind = ipc._drc_delta(_rep(opens=[old]), _rep(opens=[redrawn]))["by_kind"]["unconnected_items"]
    assert kind["added_count"] == kind["removed_count"] == 0
    assert kind["moved"][0]["changed"] == ["endpoints"]
    extra = op("d", "e")
    extra["items"][0]["pos"]["x"] = 20.0
    delta = ipc._drc_delta(_rep(opens=[old]), _rep(opens=[redrawn, extra]))
    kind = delta["by_kind"]["unconnected_items"]
    assert (kind["added_count"], kind["moved_count"]) == (1, 1)
    # nothing of the kind for real violations: other items are another violation
    assert len(match_violations([old], [redrawn]).added) == 1


def test_refilled_is_true_only_when_every_side_was():
    on, off = _rep(zones_refilled=True), _rep(zones_refilled=False)
    assert ipc._drc_delta(on, on)["refilled"] is True
    assert ipc._drc_delta({}, on)["refilled"] is True      # a batch with no before-DRC
    assert ipc._drc_delta(off, on)["refilled"] is False
    assert ipc._drc_delta(off, off)["refilled"] is False


def test_copper_thieving_follows():
    from silkroute.fab.copper_thieving import drc_delta

    d = drc_delta(_rep(_v(["p", "q"], x=1.0)), _rep(_v(["p", "q"], x=1.1)), set())
    assert d["clean"] and d["violations"]["new_count"] == 0
    assert d["violations"]["moved_count"] == 1 and d["violations"]["removed_count"] == 0


# --- the real kicad-cli on a board text ---

#: U1's SIG pad to U2's, across the GND pour (the filled board is KiCad-saved: nets by name).
_TRACK = ('(segment (start 6.05 10) (end 15 10) (width 0.25) (layer "F.Cu") (net "SIG") '
          '(uuid "00000000-0000-4000-8000-0000000000aa"))')


def _board(fp_x: float = 5.0, zone: bool = True) -> str:
    """30 x 20 mm, a GND pour on F.Cu, U1 whose two pads are 0.05 mm
    apart, and U2 whose one pad is on U1's SIG net (an open until routed)."""
    pads = "".join(
        f'(pad "{n}" smd rect (at {x} 0) (size 1 1) (layers "F.Cu") (net {n} "{net}") '
        f'(uuid "00000000-0000-4000-8000-00000000001{n}"))'
        for n, x, net in ((1, 0, "GND"), (2, 1.05, "SIG")))
    pour = ('(zone (net 1) (net_name "GND") (layer "F.Cu") '
            '(uuid "00000000-0000-4000-8000-000000000020") (hatch edge 0.5) '
            '(connect_pads yes (clearance 0.2)) (min_thickness 0.25) '
            '(fill yes (thermal_gap 0.5) (thermal_bridge_width 0.5)) '
            '(polygon (pts (xy 1 1) (xy 29 1) (xy 29 19) (xy 1 19))))') if zone else ""
    return f'''(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4")
 (layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))
 (setup (pad_to_mask_clearance 0))
 (net 0 "") (net 1 "GND") (net 2 "SIG")
 (footprint "t:U" (layer "F.Cu") (uuid "00000000-0000-4000-8000-000000000001") (at {fp_x} 10)
  (attr smd) {pads})
 (footprint "t:V" (layer "F.Cu") (uuid "00000000-0000-4000-8000-000000000002") (at 15 10)
  (attr smd) (pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "SIG")
   (uuid "00000000-0000-4000-8000-000000000021")))
 (gr_rect (start 0 0) (end 30 20) (stroke (width 0.1) (type solid)) (fill no)
  (layer "Edge.Cuts") (uuid "00000000-0000-4000-8000-000000000030"))
 {pour}
)
'''


class FileBoard:
    """The calls ``_run_with_drc`` makes on a kipy board, over a board text."""

    def __init__(self, text, project_dir, name="b"):
        self.text = text
        self.document = SimpleNamespace(project=SimpleNamespace(path=str(project_dir), name=name))

    def get_as_string(self):
        return self.text

    def begin_commit(self):
        return object()

    def push_commit(self, *_a):
        pass


@pytest.fixture
def filled(tmp_path):
    """``_board`` with its pour filled, beside a project."""
    from silkroute.core.drc import run_refill_zones

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_board())
    pcb.with_suffix(".kicad_pro").write_text("{}")
    res = run_refill_zones(pcb, cli=KiCadCli())
    assert res.ok, res.stderr
    text = pcb.read_text()
    assert "(filled_polygon" in text
    return FileBoard(text, tmp_path)


def _mutate(board, new_text):
    def apply(_commit):
        board.text = new_text
        return {}
    return ipc._run_with_drc(board, KiCadCli(), "t", apply, run_drc=True)


def _insert(text, node):
    return text.rstrip()[:-1] + node + "\n)\n"


@needs_kicad
def test_a_track_through_a_foreign_pour_adds_nothing(filled, tmp_path):
    with_track = _insert(filled.text, _TRACK)
    # the claim the fix rests on: against the stored fill the track IS an error
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(with_track)
    stale = KiCadCli().drc(pcb, report_path=tmp_path / "stale.json", schematic_parity=False)
    assert any("Track [SIG]" in i["description"] and v["severity"] == "error"
               for v in stale.report["violations"] for i in v["items"]
               if v["type"] in ("clearance", "shorting_items"))

    res = _mutate(filled, with_track)
    delta = res["drc_delta"]
    assert delta["refilled"] is True
    assert delta["totals"]["added"] == 0, delta["by_kind"]
    assert delta["by_kind"]["unconnected_items"]["removed_count"] == 1   # the open it closes
    assert res["drc_after"]["zones_refilled"] is True


@needs_kicad
def test_moving_a_part_reports_its_own_violation_as_moved(filled):
    moved = filled.text.replace("(at 5 10)", "(at 5.1 10)")
    assert moved != filled.text
    delta = _mutate(filled, moved)["drc_delta"]
    kind = delta["by_kind"]["violations"]
    assert "clearance" in {m["after"]["type"] for m in kind["moved"]}
    assert delta["totals"]["added"] == delta["totals"]["removed"] == 0, kind


@needs_kicad
@pytest.mark.parametrize("zone", [False, True])
def test_a_board_with_no_filled_zone_is_not_refilled(tmp_path, monkeypatch, zone):
    (tmp_path / "b.kicad_pro").write_text("{}")
    seen = []
    real = KiCadCli.drc
    monkeypatch.setattr(KiCadCli, "drc",
                        lambda self, *a, **k: seen.append(k["refill_zones"]) or real(self, *a, **k))
    board = FileBoard(_board(zone=zone), tmp_path)      # a zone with no stored fill
    delta = _mutate(board, board.text)["drc_delta"]
    assert seen == [False, False] and delta["refilled"] is False
    assert delta["totals"]["added"] == delta["totals"]["moved"] == 0
