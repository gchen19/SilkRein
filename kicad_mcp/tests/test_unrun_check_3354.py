"""SR-3354 — the un-run checks SR-3328 left: two ``available: False`` probes, and the
broad handlers that report an un-run check in a shape of their own.

Same contract as ``test_unrun_check_3328.py``: an injected ``TypeError`` comes
back with ``check_error`` (on the record where the site has one) and the
"defect in the check" sentence (where the site has a list), while the failure
the site EXPECTS keeps exactly the report it had.
"""
from __future__ import annotations

import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path, SR-3087)
from tests.test_unrun_check_3328 import (
    KEY,
    LEDGER,
    _boom,
    _detached,
    _marked,
    _no_cli,
    _plain,
    _raiser,
)

DEFECT = "defect in the check"


def _loud(msgs: list[str]) -> list[str]:
    return [m for m in msgs if DEFECT in m]


def _err(rec: dict) -> dict:
    """``rec``'s marker, checked: for a site with no ``reason`` / un-run key."""
    err = rec.get(KEY)
    assert isinstance(err, dict), f"no {KEY!r} on {rec}"
    assert err["type"] == "_Boom" and "_boom, test_unrun_check_3328.py:" in err["raised_at"]
    return err


# --- the helper --------------------------------------------------------------

def test_mark_keeps_the_sites_own_shape():
    from silkroute.core.unrun_check import mark

    rec = {"error": "FileNotFoundError: nope"}
    assert mark(rec, FileNotFoundError("nope"), expected=(OSError,), what="x") == []
    assert rec == {"error": "FileNotFoundError: nope"}

    try:
        _boom()
    except TypeError as exc:
        msgs = mark(rec, exc, expected=(OSError,), what="drc")
    assert set(rec) == {"error", KEY}
    _err(rec)
    assert len(msgs) == 1 and msgs[0].startswith("drc: the check itself FAILED")


def test_the_ledger_is_empty():
    assert set() == LEDGER


# --- A: the availability probes ---------------------------------------------------

def test_routability_axis_import_site(monkeypatch, tmp_path):
    from silkroute.layout.authoring.recipes import grader

    name = "silkroute.route.autorouter.routability"
    monkeypatch.setitem(sys.modules, name, None)          # "not installed"
    axis = grader._grade_routability_axis(tmp_path / "b.kicad_pcb")
    assert axis.available is False and axis.reason.startswith("import: ")
    assert axis.check_error is None and KEY not in axis.summary()

    class Broken:
        def __getattr__(self, _name):
            _boom()

    monkeypatch.setitem(sys.modules, name, Broken())
    axis = grader._grade_routability_axis(tmp_path / "b.kicad_pcb")
    assert axis.available is False and axis.reason.startswith("import: ")
    _err({KEY: axis.check_error})
    assert axis.summary()[KEY] == axis.check_error
    assert axis.summary()["n_placement_bound"] == 0 and axis.summary()["pads_total"] is None


def test_router_backend_menu_site(monkeypatch):
    from silkroute.route.autorouter import base

    monkeypatch.setattr(base, "_REGISTRY", {
        "absent": _raiser(ImportError("No module named 'nope'")),
        "no_tool": _raiser(FileNotFoundError("java")),
        "broken": _boom})
    rows = {r["name"]: r for r in base.list_backends()}
    assert list(rows) == ["absent", "broken", "no_tool"]
    _plain(rows["absent"], "available")
    assert rows["absent"]["reason"] == "ImportError: No module named 'nope'"
    _plain(rows["no_tool"], "available")
    _marked(rows["broken"], "available")


# --- B: DRC-backed reports -----------------------------------------------------------

def test_delete_tracks_verify_site(monkeypatch, tmp_path):
    from silkroute.route.autorouter import _verify, tools

    monkeypatch.setattr(tools, "KiCadCli", lambda: None)
    monkeypatch.setattr(_verify, "drc_before_after", _raiser(_detached()))
    result: dict = {"ok": True}
    tools._verify_delete(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb", result)
    assert KEY not in result and "drc_delta" not in result
    assert len(result["warnings"]) == 1
    assert result["warnings"][0].startswith("verify skipped — DRC could not run (")

    monkeypatch.setattr(_verify, "drc_before_after", _boom)
    result = {"ok": True}
    tools._verify_delete(tmp_path / "a.kicad_pcb", tmp_path / "b.kicad_pcb", result)
    _err(result)
    assert "drc_delta" not in result
    assert len(result["warnings"]) == 2 and len(_loud(result["warnings"])) == 1


def _batch(ipc, tmp_path, drc_before):
    work = tmp_path / "batch"
    work.mkdir(exist_ok=True)
    board = SimpleNamespace(push_commit=lambda *_a: None)
    return ipc._BatchState(board=board, commit=None, cli=None, workdir=work,
                           label="t", drc_before=drc_before)


def test_ipc_end_batch_site(monkeypatch, tmp_path):
    from silkroute.core import ipc

    before = {"violations": [{"type": "clearance", "description": "d"}],
              "unconnected_items": []}
    monkeypatch.setattr(ipc, "_active_batch", None)

    # a DRC that runs: the delta it always was
    monkeypatch.setattr(ipc, "_active_batch", _batch(ipc, tmp_path, before))
    monkeypatch.setattr(ipc, "_snapshot_and_drc", lambda *_a: {"violations": [],
                                                              "unconnected_items": []})
    res = ipc.end_batch()
    assert res["drc_delta"]["totals"] == {"before": 1, "after": 0, "added": 0,
                                          "removed": 1, "moved": 0, "net": -1}
    assert "warnings" not in res

    # one that could not run: no report, and NOT "every violation removed"
    monkeypatch.setattr(ipc, "_active_batch", _batch(ipc, tmp_path, before))
    monkeypatch.setattr(ipc, "_snapshot_and_drc", _raiser(_detached()))
    res = ipc.end_batch()
    assert res["ok"] and res["drc_after"] == {
        "error": "DetachedBoardError: no .kicad_pro beside it"}
    _plain(res["drc_delta"])
    assert "totals" not in res["drc_delta"] and "warnings" not in res

    # one that is broken
    monkeypatch.setattr(ipc, "_active_batch", _batch(ipc, tmp_path, before))
    monkeypatch.setattr(ipc, "_snapshot_and_drc", _boom)
    res = ipc.end_batch()
    _err(res["drc_after"])
    _marked(res["drc_delta"])
    assert "totals" not in res["drc_delta"]
    assert len(res["warnings"]) == 1 and DEFECT in res["warnings"][0]
    assert ipc._active_batch is None


def test_ipc_delta_refuses_an_error_snapshot():
    from silkroute.core import ipc

    report = {"violations": [{"type": "clearance"}], "unconnected_items": []}
    assert ipc._delta_or_unrun(report, report) == ipc._drc_delta(report, report)
    assert ipc._delta_or_unrun(None, report) == ipc._drc_delta({}, report)
    for before, after, side in ((report, {"error": "no report", "returncode": 3}, "after"),
                                ({"error": "no report"}, report, "before")):
        rec = ipc._delta_or_unrun(before, after)
        _plain(rec)
        assert rec["reason"] == f"the {side} DRC did not run: no report"


def test_spacing_evidence_report_mode_site(monkeypatch, tmp_path):
    from silkroute.fab.authoring import spacing_evidence as se

    monkeypatch.setattr(se, "creepage_capability", lambda *_a: True)
    monkeypatch.setattr(se, "probe_dru", lambda *_a, **_k: ("", {}))

    def run():
        return se._run_report_mode(None, tmp_path / "b.kicad_pcb", tmp_path / "b.kicad_pro",
                                   [object()], 2.0)

    monkeypatch.setattr(se, "_measure", _raiser(_no_cli()))
    measured, _probes, _cap, problems = run()
    assert measured == {}
    assert problems == ["report-mode DRC failed: KiCadCliNotFoundError: kicad-cli not found"]

    monkeypatch.setattr(se, "_measure", _boom)
    measured, _probes, _cap, problems = run()
    assert measured == {} and len(problems) == 2
    assert problems[0].startswith("report-mode DRC failed: _Boom: ")
    assert problems[1].startswith("report-mode DRC: the check itself FAILED")


def test_fab_package_evidence_sites(monkeypatch, tmp_path):
    from silkroute.fab import manufacturing
    from silkroute.fab.authoring import spacing_evidence as se

    pcb = tmp_path / "b.kicad_pcb"
    pkg = SimpleNamespace(errors=[], warnings=[])
    monkeypatch.setattr(se, "build_spacing_evidence", _raiser(FileNotFoundError("b.kicad_pcb")))
    manufacturing._export_spacing_evidence(pkg, None, pcb, tmp_path)
    manufacturing._export_antenna_evidence(pkg, pcb, tmp_path, antennas=[{"ref": "AE1"}],
                                           checker=_raiser(FileNotFoundError("verdict")))
    assert [e.split(":")[0] for e in pkg.errors] == ["safety_spacing_evidence", "antenna_gate"]
    assert not _loud(pkg.errors)

    pkg = SimpleNamespace(errors=[], warnings=[])
    monkeypatch.setattr(se, "build_spacing_evidence", _boom)
    manufacturing._export_spacing_evidence(pkg, None, pcb, tmp_path)
    manufacturing._export_antenna_evidence(pkg, pcb, tmp_path, antennas=[{"ref": "AE1"}],
                                           checker=_boom)
    assert [e.split(":")[0] for e in pkg.errors] == [
        "safety_spacing_evidence", "safety_spacing_evidence", "antenna_gate", "antenna_gate"]
    assert [e.split(":")[0] for e in _loud(pkg.errors)] == [
        "safety_spacing_evidence", "antenna_gate"]
    assert not (tmp_path / "antenna_gate.json").exists()


def test_impedance_coupon_refill_site(monkeypatch, tmp_path):
    from silkroute.core import drc
    from silkroute.fab.authoring import impedance_coupon as ic

    from tests.test_impedance_coupon_2631 import _source

    monkeypatch.setattr(ic, "_drc", lambda *_a: {"checked": False, "reason": "stubbed"})
    classes = [{"name": "RF50", "z0_ohm": 50, "layer": "F.Cu"}]

    def emit(sub):
        return ic.emit_impedance_coupons(_source(tmp_path / sub),
                                         tmp_path / sub / "out" / "coupon.kicad_pcb",
                                         classes=classes, cli=object())

    (tmp_path / "a").mkdir()
    monkeypatch.setattr(drc, "run_refill_zones", _raiser(_detached()))
    res = emit("a")
    assert [w for w in res["warnings"] if "could not be filled" in w]
    assert not _loud(res["warnings"])

    (tmp_path / "b").mkdir()
    monkeypatch.setattr(drc, "run_refill_zones", _boom)
    res = emit("b")
    assert [w for w in res["warnings"] if "could not be filled" in w]
    (loud,) = _loud(res["warnings"])
    assert loud.startswith("impedance coupon plane refill: the check itself FAILED")
    assert [w for w in res["warnings"] if "NOT filled" in w]


def test_fab_stackup_sites(monkeypatch, tmp_path):
    from silkroute.core.authoring.fab_stackup_catalog import CatalogError
    from silkroute.fab import fab_stackup as fs
    from silkroute.fab.authoring import impedance_coupon as ic

    pcb = tmp_path / "b.kicad_pcb"

    def add(exc_fn):
        pkg = SimpleNamespace(warnings=[], stackup=None)
        monkeypatch.setattr(fs, "stackup_record", exc_fn)
        assert fs.add_to_package(pkg, pcb, tmp_path, fab_profile="jlcpcb",
                                 project_name="b") is None
        return pkg

    for exc in (FileNotFoundError("b.kicad_pcb"), CatalogError("jlcpcb", "not a list")):
        pkg = add(_raiser(exc))
        assert pkg.stackup["status"] == "error" and KEY not in pkg.stackup
        assert len(pkg.warnings) == 1
    pkg = add(_boom)
    assert pkg.stackup["status"] == "error" and pkg.stackup["determined"] is False
    _err(pkg.stackup)
    assert len(pkg.warnings) == 2 and pkg.warnings[1].startswith("stackup: the check itself")
    assert fs.readme_lines(pkg.stackup)[2].startswith("**NOT DETERMINED**")

    # the controlled-impedance classes of the record
    monkeypatch.setattr(fs, "layer_geometry", lambda *_a: None)
    monkeypatch.setattr(ic, "declared_impedance_classes", _raiser(PermissionError("b.kicad_pro")))
    notes = fs._impedance(pcb, [], [])["notes"]
    assert [n for n in notes if "classes could not be read" in n] and not _loud(notes)
    monkeypatch.setattr(ic, "declared_impedance_classes", _boom)
    notes = fs._impedance(pcb, [], [])["notes"]
    assert [n for n in notes if "classes could not be read" in n]
    assert len(_loud(notes)) == 1


def test_fab_drawings_site(monkeypatch, tmp_path):
    from silkroute.fab import fab_drawings as fd

    def add(exc_fn):
        pkg = SimpleNamespace(errors=[], warnings=[], drawings=None)
        monkeypatch.setattr(fd, "fab_drawing", exc_fn)
        fd.add_to_package(pkg, None, tmp_path / "b.kicad_pcb", None, tmp_path, ["fab"], name="b")
        assert pkg.drawings is None
        return pkg.errors

    errors = add(_raiser(_no_cli()))
    assert len(errors) == 1 and errors[0].startswith("fab_drawing: could not be produced")
    errors = add(_boom)
    assert len(errors) == 2 and errors[1].startswith("fab_drawing: the check itself FAILED")


def test_generated_footprint_check_sites(monkeypatch, tmp_path):
    from silkroute.parts import footprints
    from silkroute.parts.extraction import generate

    from tests.test_sod_generator import _bna_extraction

    def build(sub):
        res = generate.build_footprint_from_extraction(
            _bna_extraction(), tmp_path / sub / "x.pretty" / "x.kicad_mod")
        assert res.ok
        return res.warnings

    monkeypatch.setattr(footprints, "check_kicad_mod", _raiser(ValueError("not a footprint")))
    monkeypatch.setattr(footprints, "run_drc", _raiser(ValueError("footprint has no pads")))
    warns = build("a")
    assert len(warns) == 2 and not _loud(warns)

    monkeypatch.setattr(footprints, "check_kicad_mod", _boom)
    monkeypatch.setattr(footprints, "run_drc", _boom)
    warns = build("b")
    assert [w.split(":")[0] for w in _loud(warns)] == [
        "pad-overlap validator", "generated-footprint DRC"]
    assert len(warns) == 4


# --- B: schematic / authoring ------------------------------------------------------------

def test_describe_schematic_region_site(monkeypatch, tmp_path):
    from silkroute.schematic import schematic_inspect as si

    sch = tmp_path / "s.kicad_sch"
    sch.write_text("(kicad_sch)\n")
    monkeypatch.setattr(si, "build_pool_from_sch",
                        lambda *_a, **_k: SimpleNamespace(iter_obstacles=list))
    monkeypatch.setattr(si, "_score_schematic", _raiser(PermissionError("s.kicad_sch")))
    out = si.describe_schematic_region(str(sch), 0, 0, 10, 10)
    assert out["ok"] and out["violations_error"].startswith("PermissionError")
    assert KEY not in out and "violations" not in out

    monkeypatch.setattr(si, "_score_schematic", _boom)
    out = si.describe_schematic_region(str(sch), 0, 0, 10, 10)
    assert out["violations_error"].startswith("_Boom") and "violations" not in out
    _err(out)


def test_authored_split_probe_site(monkeypatch):
    from silkroute.authoring.authoring import authored_split_gate as asg

    monkeypatch.setattr(asg, "with_sheets_whole", lambda circuit, *_a: circuit)
    info = {"applied": True, "split_report": {"mcu": ["mcu_1", "mcu_2"]}, "warnings": []}

    def gate(emit):
        return asg.gate_authored_splits("circuit", info, {"U1": "mcu"}, mode=True,
                                        emit_whole=emit)[1]

    got = gate(_raiser(_no_cli()))
    assert got["density"]["error"].startswith("KiCadCliNotFoundError")
    assert KEY not in got["density"] and len(got["warnings"]) == 1

    got = gate(_boom)
    assert got["density"]["error"].startswith("_Boom")
    _err(got["density"])
    assert len(got["warnings"]) == 2
    assert got["warnings"][1].startswith("auto-split density probe: the check itself FAILED")
    assert info["warnings"] == []


def test_stackup_decision_impedance_table_site(monkeypatch, tmp_path):
    from silkroute.authoring.authoring import layer_count_note
    from silkroute.authoring.authoring import stackup_decision as sd

    monkeypatch.setattr(layer_count_note, "note_unset_layers", lambda *_a: None)
    monkeypatch.setattr(sd, "decide", lambda _b: {"source": "spec", "basis": "x"})
    circuit = SimpleNamespace(board=SimpleNamespace(controlled_impedance=True,
                                                    impedance_targets=[{"net": "RF"}]))

    def note(exc_fn):
        monkeypatch.setattr(sd, "board_impedance_table", exc_fn)
        res: dict = {"stackup": {}, "warnings": ["w0"]}
        sd.note_stackup_decision(res, tmp_path / "b.kicad_pcb", circuit)
        assert "impedance_table" not in res["stackup"]
        return res["warnings"]

    warns = note(_raiser(FileNotFoundError("b.kicad_pcb")))
    assert len(warns) == 2 and "impedance table could not be built" in warns[1]
    warns = note(_boom)
    assert len(warns) == 3 and "impedance table could not be built" in warns[1]
    assert warns[2].startswith("stackup impedance table: the check itself FAILED")


# --- B: layout ---------------------------------------------------------------------------

def test_stacked_placer_site():
    from silkroute.layout.authoring.pcb import stacked_guard as sg

    def place(fn):
        info: dict = {"stacked_refs": ["R1", "R2"]}
        warns: list[str] = []
        report, circuit, placed = sg.place_stacked(fn, info, circuit="c", warnings_out=warns,
                                                   extra_constraints=None)
        assert (report, circuit, placed) == ({"auto_placed": info}, "c", False)
        assert info["residual_stacked_refs"] == ["R1", "R2"]
        return info, warns

    info, warns = place(_raiser(ValueError("no legal position for R1")))
    assert info["placer_error"] == "ValueError: no legal position for R1"
    assert KEY not in info and len(warns) == 1 and "FAILED" in warns[0]

    info, warns = place(_boom)
    assert info["placer_error"].startswith("_Boom")
    _err(info)
    assert len(warns) == 2 and warns[1].startswith("board placer: the check itself FAILED")


def test_check_placement_spec_site(monkeypatch):
    from silkroute.layout.authoring import pcb_writer
    from silkroute.layout.authoring.pcb import placement_check as pc

    board = SimpleNamespace(outline=(0.0, 0.0, 10.0, 10.0), outline_polygon=None, parts={})
    out = pc._outline(board, {"neither": "parts nor nets"})     # parse_spec's own ValueError
    assert out["checked"] is True and out["note"].startswith("spec not used (ValueError")
    assert KEY not in out

    monkeypatch.setattr(pcb_writer, "parse_spec", _boom)
    out = pc._outline(board, {"parts": []})
    assert out["checked"] is True and out["note"].startswith("spec not used (_Boom")
    _err(out)


# --- B: the kicad-cli shim KRT grades through ---------------------------------------------

def test_drc_shim_sites(monkeypatch, tmp_path, capsys):
    from silkroute.core import drc_canon_shim as shim
    from silkroute.core import npth_layers

    monkeypatch.setattr(npth_layers, "normalize", _raiser(FileNotFoundError("b.kicad_pcb")))
    assert shim._normalize_npth(tmp_path / "b.kicad_pcb") == []
    err = capsys.readouterr().err
    assert "legacy NPTH pads left as written (FileNotFoundError" in err and DEFECT not in err

    monkeypatch.setattr(npth_layers, "normalize", _boom)
    assert shim._normalize_npth(tmp_path / "b.kicad_pcb") == []
    err = capsys.readouterr().err
    assert "legacy NPTH pads left as written (_Boom" in err
    assert "kicad_mcp drc shim: drc shim NPTH normalisation: the check itself FAILED" in err

    # main(): a report KiCad wrote stands when the anchor rewrite is broken — and says so
    board, report = tmp_path / "b.kicad_pcb", tmp_path / "out.json"
    board.write_text("(kicad_pcb)\n")

    def fake_cli(_args, **_k):
        report.write_text('{"violations": []}')
        return 0

    monkeypatch.setenv(shim.REAL_ENV, "/nonexistent/kicad-cli")
    monkeypatch.setattr(shim.subprocess, "call", fake_cli)
    monkeypatch.setattr(shim, "_stage", lambda _b, _t: Path(board))
    argv = ["pcb", "drc", "--format", "json", "--output", str(report), str(board)]
    assert shim._parse(argv) is not None, "the fake argv must take the rewrite path"

    monkeypatch.setattr(shim, "_rewrite", _raiser(ValueError("truncated report")))
    assert shim.main(argv) == 0
    err = capsys.readouterr().err
    assert "anchors left as kicad-cli wrote them (ValueError" in err and DEFECT not in err

    monkeypatch.setattr(shim, "_rewrite", _boom)
    assert shim.main(argv) == 0
    err = capsys.readouterr().err
    assert "anchors left as kicad-cli wrote them (_Boom" in err
    assert "drc shim anchor canonicalisation: the check itself FAILED" in err
    assert report.read_text() == '{"violations": []}'


@pytest.mark.parametrize("module", [
    "silkroute.core.ipc", "silkroute.core.drc_canon_shim",
    "silkroute.route.autorouter.base", "silkroute.route.autorouter.tools",
    "silkroute.layout.authoring.recipes.grader",
])
def test_converted_modules_import(module):
    __import__(module)


# --- found by the SR-3354 census, not in the issue's tables --------------------------------

def test_footprint_backend_menu_site(monkeypatch):
    from silkroute.parts.footprints import registry
    from silkroute.server.tools import footprints as tool

    fn = getattr(tool.list_footprint_backends, "fn", tool.list_footprint_backends)
    monkeypatch.setattr(tool, "_registered_backends", lambda: ["absent", "broken", "fine"])
    backends = {"absent": _raiser(ImportError("No module named 'nope'")), "broken": _boom,
                "fine": lambda: (True, "ready")}
    monkeypatch.setattr(registry, "get_backend",
                        lambda name: SimpleNamespace(available=backends[name]))
    rows = {r["name"]: r for r in fn()["backends"]}
    assert rows["fine"] == {"name": "fine", "available": True, "detail": "ready"}
    why = "backend construction failed: No module named 'nope'"
    assert rows["absent"] == {"name": "absent", "available": False, "detail": why,
                              "reason": why}
    assert rows["broken"]["available"] is False
    assert rows["broken"]["detail"].startswith("backend construction failed: ")
    _err(rows["broken"])


def test_build_warning_probe_sites(monkeypatch):
    from silkroute.authoring.authoring import build_warnings as bw
    from silkroute.parts.authoring import symbol_resolver
    from silkroute.parts.footprints import availability

    circuit = SimpleNamespace(parts=[SimpleNamespace(ref="R1", footprint="R_0603",
                                                     symbol="Device:R", properties={})])
    monkeypatch.setattr(availability, "sourcing_availability", _raiser(ImportError("nope")))
    monkeypatch.setattr(symbol_resolver, "check_pin_pad_agreement",
                        _raiser(FileNotFoundError("Device.kicad_sym")))
    for probe in (bw._backend_availability_warnings, bw._pin_pad_agreement_warnings):
        warns = probe(circuit)
        assert len(warns) == 1 and "probe failed" in warns[0]

    monkeypatch.setattr(availability, "sourcing_availability", _boom)
    monkeypatch.setattr(symbol_resolver, "check_pin_pad_agreement", _boom)
    for probe, what in ((bw._backend_availability_warnings, "sourcing-backend probe"),
                        (bw._pin_pad_agreement_warnings, "pin/pad agreement probe")):
        warns = probe(circuit)
        assert len(warns) == 2 and "probe failed" in warns[0]
        assert warns[1].startswith(f"{what}: the check itself FAILED")
