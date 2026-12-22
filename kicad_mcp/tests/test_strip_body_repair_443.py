"""#443 — a two-pin part standing in an IC's pin-name strip is moved out of it whole,
on the ship frame (``sch_gd.strip_body_repair``, the ``strip_body_repair`` rung).

* the rung is a ship rung only, and a sheet with nothing in a strip is byte-identical;
* on the corpus it takes the part out of the strip it stood in (opamp_inverter's Cvn,
  current_source's Rload, source_follower's Rg) with no tier of either lens rising and
  the netlist kicad-cli reads unchanged;
* the move itself: a wire run along the move stretches with its pin, a wire that turns
  away keeps its place and gains one segment from where the pin stood, a segment that
  would run down the part's own pins is refused, and an undo restores every item.
"""
from __future__ import annotations

import copy
import itertools
import json
import re
import uuid as _uuid

import pytest
from silkroute.schematic.authoring.sch_gd import strip_body_repair as sbr
from silkroute.schematic.authoring.sch_gd.pin_label_strip import text_intrusions

from kicad_mcp.authoring.sch_gd.verification import golden

KIND = "pin_label_strip_intrusion"


def _recorded(fixture: str) -> dict:
    return json.loads(golden._combo_path(fixture).read_text())["combo"]


def _numbered(text: str) -> str:
    n = itertools.count(1)
    return re.sub(r"<UUID>", lambda _m: str(_uuid.UUID(int=next(n))), text)


def _both(fixture, monkeypatch):
    """``(plain, repaired)`` shipped texts of ``fixture`` under its recorded combo."""
    spec, combo = golden.load_spec(fixture), _recorded(fixture)
    repaired = golden.emit_shipped(spec, combo)
    monkeypatch.setitem(golden.SHIP_RUNGS, "strip_body_repair", False)
    plain = golden.emit_shipped(spec, combo)
    monkeypatch.setitem(golden.SHIP_RUNGS, "strip_body_repair", True)
    return spec, plain, repaired


def _lex(text, spec, lens, tmp_path, name):
    from silkroute.schematic.schematic_inspect import score_schematic_report
    p = tmp_path / f"{name}.kicad_sch"
    p.write_text(_numbered(text) if "<UUID>" in text else text)
    rep = score_schematic_report(str(p), spec=spec, lens=lens, resolve_item_names=False,
                                 composition=False)
    return [sum(1 for v in rep["violations"][t] if v["kind"] != KIND)
            for t in ("lethal", "hard", "soft", "cosmetic")]


def test_the_repair_is_a_ship_rung_only():
    assert golden.SHIP_RUNGS["strip_body_repair"] is True
    assert "strip_body_repair" not in golden.SERIALIZE_KW


def test_a_sheet_with_nothing_in_a_strip_is_byte_identical(monkeypatch):
    _spec, plain, repaired = _both("rc_lowpass", monkeypatch)
    assert text_intrusions(plain) == []
    assert repaired == plain


@pytest.mark.parametrize(("fixture", "ref"), [
    ("opamp_inverter", "Cvn"), ("current_source", "Rload"), ("source_follower", "Rg"),
])
def test_the_part_leaves_the_strip_and_no_tier_rises(fixture, ref, tmp_path, monkeypatch):
    spec, plain, repaired = _both(fixture, monkeypatch)
    before, after = text_intrusions(plain), text_intrusions(repaired)
    assert ("body", ref) in {(h["kind"], h["of"]) for h in before}
    assert ref not in {h["of"] for h in after}
    assert len(after) < len(before)
    for lens in ("production", "eyeball"):
        lp = _lex(plain, spec, lens, tmp_path, f"plain_{lens}")
        lr = _lex(repaired, spec, lens, tmp_path, f"fixed_{lens}")
        assert all(a <= b for a, b in zip(lr, lp, strict=True)), (lens, lp, lr)


@pytest.mark.parametrize("fixture", ["opamp_inverter", "current_source"])
def test_kicad_reads_the_same_netlist(fixture, tmp_path, monkeypatch):
    from silkroute.schematic.authoring.sch_gd.verification.netlist import (
        _run_cli_netlist,
        compare,
        parse_kicad_netlist,
        spec_netlist,
    )
    spec, plain, repaired = _both(fixture, monkeypatch)
    assert repaired != plain
    p = tmp_path / f"{fixture}.kicad_sch"
    p.write_text(repaired)
    net_text, log, rc = _run_cli_netlist(p)
    assert rc == 0, log
    ok, diff = compare(parse_kicad_netlist(net_text), spec_netlist(spec))
    assert ok, diff


# --- the move ----------------------------------------------------------------------


def _sheet(fixture):
    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    res = cached_run_once(golden.load_spec(fixture), _recorded(fixture))
    parts = dict(res.parts)
    return sbr._Sheet(parts, res.catalog, res.geometry, {}), res


def _state(sheet):
    g = sheet.geometry
    return (sorted((w.a, w.b) for w in g.wires), sorted(lab.at for lab in g.labels),
            sorted((ps.at, ps.sym_at, tuple(ps.stub)) for ps in g.power_symbols),
            {r: p.at_mm for r, p in sheet.parts.items()}, copy.deepcopy(sheet.pins))


def _wired(sheet, q):
    return [w for w in sheet.geometry.wires if sbr._near(w.a, q) or sbr._near(w.b, q)]


@pytest.mark.parametrize(("ref", "d", "n_bridges"), [
    ("Rf", (2.54, 0.0), 0),     # its wires run along the move: they stretch
    ("Rin", (0.0, 2.54), 2),    # its wires turn away: each pin gains a joining segment
])
def test_a_move_stretches_or_bridges_and_undoes(ref, d, n_bridges):
    sheet, _res = _sheet("opamp_inverter")
    assert sheet.movable(ref)
    s0 = _state(sheet)
    old_pins = list(sheet.pins[ref])
    n0 = len(sheet.geometry.wires)
    undo = sheet.translate(ref, *d)
    assert undo is not None
    assert sheet.parts[ref].at_mm == pytest.approx(
        (s0[3][ref][0] + d[0], s0[3][ref][1] + d[1]))
    bridges = [u[1] for u in undo if u[0] == "bridge"]
    assert len(bridges) == n_bridges
    assert len(sheet.geometry.wires) == n0 + n_bridges
    for new in sheet.pins[ref]:
        assert _wired(sheet, new)                        # still wired where it stands
    for w in bridges:                                    # from the old place, along the move
        assert any(sbr._near(w.a, q) for q in old_pins)
        assert any(sbr._near(w.b, q) for q in sheet.pins[ref])
        assert abs(w.a[0] - w.b[0]) < 1e-9 or abs(w.a[1] - w.b[1]) < 1e-9
    sheet.revert(undo)
    assert _state(sheet) == s0


def test_a_joining_segment_down_its_own_pins_is_refused():
    sheet, _res = _sheet("opamp_inverter")
    s0 = _state(sheet)
    assert sheet.translate("Rf", 0.0, 2.54) is None      # Rf stands vertical
    assert _state(sheet) == s0


def test_three_pin_parts_and_stacked_pins_are_not_movable():
    sheet, _res = _sheet("opamp_inverter")
    assert not sheet.movable("U1")
    r = next(r for r in sheet.order if len(sheet.pins[r]) == 2)
    other = next(x for x in sheet.order if x != r)
    sheet.pins[other] = [*sheet.pins[other], sheet.pins[r][0]]   # a foreign pin on r's
    assert not sheet.movable(r)


# --- what holds a part, and the public writer's lock ---------------------------------


def _serialize_ship(res, **kw):
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    frame: dict = {}
    text = serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW,
                     **golden.SHIP_RUNGS, omit_invented_titles=True, frame_out=frame,
                     driven_power_nets=getattr(res, "driven_power_nets", frozenset()), **kw)
    return text, frame["strip_moves"]


def test_the_serializer_reports_each_move_and_never_moves_a_held_part():
    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    spec, combo = golden.load_spec("opamp_inverter"), _recorded("opamp_inverter")
    def shipped():
        return golden.shipped_build(spec, cached_run_once(spec, combo), combo)
    text, moves = _serialize_ship(shipped())
    assert set(moves) == {"Cvn"} and moves["Cvn"][0] < 0          # out of U1's left strip
    held, held_moves = _serialize_ship(shipped(), strip_hold={"Cvn"})
    assert ("body", "Cvn") not in {(h["kind"], h["of"]) for h in text_intrusions(text)}
    assert held_moves == {}
    assert ("body", "Cvn") in {(h["kind"], h["of"]) for h in text_intrusions(held)}


def test_an_sch_at_mm_pin_holds_its_part():
    import dataclasses

    from silkroute.schematic.authoring.sch_gd.verification.emit_cache import cached_run_once
    spec, combo = golden.load_spec("opamp_inverter"), _recorded("opamp_inverter")
    res = golden.shipped_build(spec, cached_run_once(spec, combo), combo)
    res.parts["Cvn"] = dataclasses.replace(res.parts["Cvn"],
                                           sch_at_mm=tuple(res.parts["Cvn"].at_mm))
    _text, moves = _serialize_ship(res)
    assert "Cvn" not in moves


def test_a_stretch_to_a_point_is_refused():
    sheet, _res = _sheet("opamp_inverter")
    ref = "Rf"
    q = sheet.pins[ref][0]
    w = _wired(sheet, q)[0]
    far = w.b if sbr._near(w.a, q) else w.a
    s0 = _state(sheet)
    assert sheet.translate(ref, far[0] - q[0], far[1] - q[1]) is None
    assert _state(sheet) == s0


def _build_twice(tmp_path, move=None):
    from kicad_mcp.authoring import build_project
    from tests.test_rebuild_spec_pose_3278 import _move_in_file
    spec, combo = golden.load_spec("opamp_inverter"), _recorded("opamp_inverter")
    first = build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                          sch_gd_levers=combo)
    sch = tmp_path / "p.kicad_sch"
    shipped = sch.read_text()
    if move:
        _move_in_file(sch, *move)
    second = build_project(copy.deepcopy(spec), tmp_path, project_name="p",
                           sch_gd_levers=combo)
    return first, second, shipped, sch.read_text()


def test_the_lock_keeps_the_solved_pose_and_a_rebuild_ships_the_same_sheet(tmp_path):
    from tests.test_rebuild_spec_pose_3278 import _positions
    _first, second, shipped, again = _build_twice(tmp_path)
    lock = json.loads((tmp_path / "p.kicad_mcp.lock.json").read_text())["parts"]["Cvn"]
    # the lock re-poses Cvn where the build solves it; its hash is where it shipped
    x, y = lock["at_mm"]
    assert lock["last_emitted_hash"] != f"{x:.4f}/{y:.4f}/{lock['rotation_deg']:.1f}"
    assert second["preserved_refs"] == []
    assert again == shipped
    assert _positions(tmp_path / "p.kicad_sch")["Cvn"]


def test_a_hand_moved_part_is_never_moved_by_the_repair(tmp_path):
    from tests.test_rebuild_spec_pose_3278 import _positions
    _first, second, _shipped, _again = _build_twice(tmp_path, ("Cvn", 0.0, -2.54))
    assert second["preserved_refs"] == ["Cvn"]
    sch = tmp_path / "p.kicad_sch"
    before = _positions(sch)["Cvn"]
    third = __import__("kicad_mcp.authoring", fromlist=["build_project"]).build_project(
        golden.load_spec("opamp_inverter"), tmp_path, project_name="p",
        sch_gd_levers=_recorded("opamp_inverter"))
    assert third["preserved_refs"] == ["Cvn"]
    assert _positions(sch)["Cvn"] == before
