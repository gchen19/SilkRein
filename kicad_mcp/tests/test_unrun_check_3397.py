"""SR-3397 — two checks that could fail to run and still read as a clean result.

1. ``ground_truth_runner.grade_board``: a handler that RAISES is ``ERROR``, not
   ``SKIP`` (the "board has nothing to grade here" verdict), and a gate row in
   ``ERROR`` blocks via :func:`gate_failures`.
2. ``gerber_inspect.inspect_gerbers``: a layer gerbonara loaded but could not
   walk, or a drill file whose ``hit_count()`` failed, makes the inspection
   ``ok: False`` and lists it in ``uninspected``; a copper layer that could not
   be walked is still counted; ``quote_spec_from_pcb`` does not price a short
   drill total.
"""
from __future__ import annotations

from collections import namedtuple
from types import SimpleNamespace

import pytest
from silkroute.layout.authoring.recipes import ground_truth_runner as gtr

_DEFECT = TypeError("unsupported operand type(s) for +: 'int' and 'NoneType'")
_DATA_ERRORS = {"drill": ValueError("bad excellon"), "layer": ValueError("bad aperture")}


def _boom(*_a, **_k):
    raise _DEFECT


_PCB = '(kicad_pcb (version 20241229) (layers (0 "F.Cu" signal) (31 "B.Cu" signal)))'


def test_handler_defect_is_error_not_skip(monkeypatch):
    monkeypatch.setitem(gtr._BOARD_HANDLERS, "layer_count", _boom)
    rubric = {"checks": [{"id": "layer_count", "gate": True, "threshold": 2},
                         {"id": "under_ic_via_field", "gate": True}]}
    rows = {r["id"]: r for r in gtr.grade_board(rubric, _PCB)}

    bad = rows["layer_count"]
    assert bad["status"] == gtr.ERROR != gtr.SKIP
    assert bad["detail"].startswith("handler error: TypeError(")
    # A genuine "nothing to grade" stays SKIP — the two are now distinguishable.
    assert rows["under_ic_via_field"]["status"] == gtr.SKIP
    assert [r["id"] for r in gtr.gate_failures(list(rows.values()))] == ["layer_count"]


def test_gate_failures_counts_fail_and_error_on_gates_only():
    rows = [{"id": "a", "gate": True, "status": gtr.FAIL},
            {"id": "b", "gate": True, "status": gtr.ERROR},
            {"id": "c", "gate": False, "status": gtr.ERROR},
            {"id": "d", "gate": True, "status": gtr.SKIP},
            {"id": "e", "gate": True, "status": gtr.PASS}]
    assert [r["id"] for r in gtr.gate_failures(rows)] == ["a", "b"]


# --- gerber inspection --------------------------------------------------------


_Tool = namedtuple("_Tool", "diameter plated")


def _drill(name, hits, fail=False):
    def hit_count():
        if fail:
            raise _DATA_ERRORS["drill"]
        return {_Tool(0.3, True): hits}
    return SimpleNamespace(hit_count=hit_count, original_path=f"/x/{name}",
                           bounding_box=lambda: None)


@pytest.fixture
def inspect(monkeypatch, tmp_path):
    from silkroute.fab import gerber_inspect as gi

    monkeypatch.setattr(gi, "gerbonara_available", lambda: True)

    def run(layer_fails: set, drills):
        stack = SimpleNamespace(
            graphic_layers={("top", "copper"): object(), ("bottom", "copper"): object(),
                            ("top", "silk"): object()},
            outline=None, board_bounds=lambda: None, drill_layers=drills)
        monkeypatch.setattr(gi, "_open_stack", lambda _d: stack)

        def layer_info(name, side, use, gfile, path):
            if name in layer_fails:
                raise _DATA_ERRORS["layer"]
            return {"name": name, "side": side, "use": use}
        monkeypatch.setattr(gi, "_layer_info", layer_info)
        return gi.inspect_gerbers(tmp_path)
    return run


def test_clean_inspection_is_unchanged(inspect):
    res = inspect(set(), [_drill("a.drl", 7), _drill("b.drl", 3)])
    assert res.ok and res.uninspected == [] and res.errors == []
    assert res.copper_layer_count == 2
    assert res.drill_summary["total_hits"] == 10
    assert "incomplete" not in res.drill_summary
    assert res.to_dict()["uninspected"] == []


def test_failed_copper_layer_is_counted_and_not_ok(inspect):
    res = inspect({"B.Cu"}, [_drill("a.drl", 7)])
    assert not res.ok
    assert res.copper_layer_count == 2          # the layer exists; it is counted
    assert [li["name"] for li in res.layers] == ["F.Cu", "F.SilkS"]
    assert res.uninspected == [{"kind": "layer", "name": "B.Cu", "use": "copper"}]
    assert "B.Cu" in res.errors[0]
    assert any(w.startswith("layer B.Cu: inspect failed") for w in res.warnings)
    assert res.to_dict()["ok"] is False


def test_failed_drill_file_marks_total_incomplete(inspect):
    res = inspect(set(), [_drill("a.drl", 7), _drill("b.drl", 3, fail=True)])
    assert not res.ok
    assert res.drill_summary["total_hits"] == 7
    assert res.drill_summary["incomplete"] is True
    assert res.uninspected == [{"kind": "drill", "name": "b.drl", "use": "drill"}]
    assert "SHORT" in res.errors[-1] and "b.drl" in res.errors[-1]


def test_quote_does_not_price_a_short_drill_total(monkeypatch, tmp_path):
    from silkroute.fab import gerber_inspect, quoting

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
                   '  (gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts")))\n')

    def quote(insp):
        monkeypatch.setattr(gerber_inspect, "inspect_gerbers", lambda _d: insp)
        return quoting.quote_spec_from_pcb(pcb, 5, gerber_dir=tmp_path)

    def insp(incomplete):
        ds = {"files": 1, "total_hits": 999, "distinct_sizes": 1, "by_size": {"0.3mm": 999}}
        if incomplete:
            ds["incomplete"] = True
        return gerber_inspect.GerberInspection(
            gerber_dir=str(tmp_path), board_outline=None, copper_layer_count=2,
            layers=[], drills=[], drill_summary=ds,
            errors=["1 drill file(s) could not be counted: b.drl — SHORT"] if incomplete else [])

    assert quote(insp(False)).drill_hits == 999
    spec = quote(insp(True))
    assert spec.drill_hits != 999
    assert any(w.startswith("gerber drill stats incomplete") and "b.drl" in w
               for w in spec.warnings)
