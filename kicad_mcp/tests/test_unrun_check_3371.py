"""SR-3371 — the broad handlers the SR-3354 census found, read one by one.

Of the 48 candidates, 14 guard a step that is a *check* (or an availability
probe) whose failure was reported in the same words whether a tool was missing
or the check itself was broken. Same contract as ``test_unrun_check_3354.py``:
an injected ``TypeError`` comes back with ``check_error`` (where the site has a
record) and the "defect in the check" sentence (where it has a list), while the
failure the site EXPECTS keeps exactly the report it had.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import kicad_mcp  # noqa: F401  (puts packages/*/src on sys.path, SR-3087)
from tests.test_unrun_check_3328 import KEY, _boom, _detached, _marked, _no_cli, _plain, _raiser
from tests.test_unrun_check_3354 import DEFECT, _err, _loud

# --- layout: the ground-truth connectivity DRC ---------------------------------------


def test_ground_truth_connectivity_site(monkeypatch, tmp_path):
    from silkroute.core import cli
    from silkroute.layout.authoring.recipes import ground_truth_runner as gtr

    monkeypatch.setattr(gtr.shutil, "which", lambda _n: "/usr/bin/kicad-cli")

    def run(exc_fn):
        monkeypatch.setattr(cli, "KiCadCli", lambda: SimpleNamespace(drc=exc_fn))
        return gtr.h_connectivity({"id": "connectivity"}, None, tmp_path / "b.kicad_pcb")

    status, measured, detail = run(_raiser(_detached()))
    assert (status, measured) == (gtr.SKIP, None)
    assert detail == "kicad-cli drc failed: no .kicad_pro beside it"

    status, measured, detail = run(_boom)
    assert status == gtr.SKIP
    _err(measured)
    assert detail.startswith("kicad-cli drc failed: unsupported operand")
    assert "ground-truth connectivity DRC: the check itself FAILED" in detail


# --- fab: gerber inspection --------------------------------------------------------


def test_gerber_inspect_layer_and_drill_sites(monkeypatch, tmp_path):
    from silkroute.fab import gerber_inspect as gi

    monkeypatch.setattr(gi, "gerbonara_available", lambda: True)

    def inspect(exc_fn):
        stack = SimpleNamespace(graphic_layers={("top", "copper"): SimpleNamespace()},
                                outline=None, board_bounds=lambda: None,
                                drill_layers=[SimpleNamespace(hit_count=exc_fn)])
        monkeypatch.setattr(gi, "_open_stack", lambda _d: stack)
        monkeypatch.setattr(gi, "_layer_info", exc_fn)
        return gi.inspect_gerbers(tmp_path)

    # Since SR-3397 a layer or drill file that failed inspection makes the
    # result not ok; the copper layer still exists, so it is still counted.
    res = inspect(_raiser(ValueError("bad aperture")))
    assert not res.ok and res.layers == [] and res.copper_layer_count == 1
    assert [w.split(":")[0] for w in res.warnings] == ["layer F.Cu", "drill file"]
    assert not _loud(res.warnings)

    res = inspect(_boom)
    assert not res.ok and res.layers == []
    assert len(res.warnings) == 4
    assert [w.split(":")[0] for w in _loud(res.warnings)] == [
        "gerber layer F.Cu inspection", "gerber drill hit count"]


def test_quote_drill_stats_site(monkeypatch, tmp_path):
    from silkroute.fab import gerber_inspect, quoting

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text('(kicad_pcb (layers (0 "F.Cu" signal) (31 "B.Cu" signal))\n'
                   '  (gr_rect (start 0 0) (end 20 10) (layer "Edge.Cuts")))\n')

    def quote(exc_fn):
        monkeypatch.setattr(gerber_inspect, "inspect_gerbers", exc_fn)
        spec = quoting.quote_spec_from_pcb(pcb, 5, gerber_dir=tmp_path)
        return [w for w in spec.warnings if "drill stats" in w or DEFECT in w]

    warns = quote(_raiser(ImportError("No module named 'gerbonara'")))
    assert len(warns) == 1 and warns[0].startswith("gerber drill stats unavailable")
    warns = quote(_boom)
    assert len(warns) == 2 and warns[0].startswith("gerber drill stats unavailable")
    assert warns[1].startswith("gerber drill stats for the quote: the check itself FAILED")


def test_fab_package_jlc_enrichment_site(monkeypatch, tmp_path):
    from silkroute.fab import manufacturing

    bom = tmp_path / "bom.jlcpcb.csv"
    bom.write_text("Refs,Value\nR1,10k\n")

    def enrich(exc_fn):
        pkg = SimpleNamespace(warnings=[], jlc_catalog=None)
        monkeypatch.setattr(manufacturing, "_enrich_jlcpcb_bom", exc_fn)
        manufacturing._apply_jlc_bom_enrichment(pkg, bom, lambda _c: {})
        assert pkg.jlc_catalog is None
        return pkg.warnings

    for exc in (OSError("no snapshot"), ValueError("empty BOM CSV"), RuntimeError("bad code")):
        warns = enrich(_raiser(exc))
        assert len(warns) == 1 and "jlc_catalog enrichment skipped" in warns[0]
    warns = enrich(_boom)
    assert len(warns) == 2 and "jlc_catalog enrichment skipped" in warns[0]
    assert warns[1].startswith("jlc_catalog enrichment: the check itself FAILED")


def test_fab_package_sourcing_probe_site(monkeypatch):
    from silkroute.fab import manufacturing
    from silkroute.parts.footprints import availability

    monkeypatch.setattr(availability, "no_sourcing_backend_warning", lambda: None)
    assert manufacturing._sourcing_backend_warnings() == []
    monkeypatch.setattr(availability, "no_sourcing_backend_warning", lambda: "no backend")
    assert manufacturing._sourcing_backend_warnings() == ["no backend"]

    monkeypatch.setattr(availability, "no_sourcing_backend_warning",
                        _raiser(ImportError("nope")))
    assert manufacturing._sourcing_backend_warnings() == [
        "sourcing-backend availability probe failed: nope"]
    monkeypatch.setattr(availability, "no_sourcing_backend_warning", _boom)
    warns = manufacturing._sourcing_backend_warnings()
    assert len(warns) == 2 and warns[0].startswith("sourcing-backend availability probe failed")
    assert warns[1].startswith("sourcing-backend probe: the check itself FAILED")


def test_spacing_evidence_version_probe_site(monkeypatch, tmp_path):
    from silkroute.fab.authoring import spacing_evidence as se

    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text("(kicad_pcb)\n")
    monkeypatch.setattr(se, "_iso_netclasses", lambda _p: {"ISO_HV"})
    monkeypatch.setattr(se, "_run_report_mode", lambda *_a: ({}, {}, True, []))

    def warns(exc_fn):
        ev = se.build_spacing_evidence(pcb, cli=SimpleNamespace(version=exc_fn))
        assert ev.kicad_version == ""
        return [w for w in ev.warnings if "version" in w]

    got = warns(_raiser(_no_cli()))
    assert got == ["could not read the kicad-cli version: kicad-cli not found"]
    got = warns(_boom)
    assert len(got) == 2 and got[1].startswith("kicad-cli version probe: the check itself")


# --- core: the fiducial scan -------------------------------------------------------


def test_fiducial_scan_site(monkeypatch, tmp_path):
    from silkroute.core import sexpr
    from silkroute.core.authoring.board_spec import get_fab_profile
    from silkroute.core.authoring.board_spec_validate import scan_fiducials

    profile = get_fab_profile("jlcpcb_2layer")
    pcb = tmp_path / "b.kicad_pcb"
    for exc in (FileNotFoundError("b.kicad_pcb"), ValueError("unbalanced / empty s-expr")):
        monkeypatch.setattr(sexpr, "load", _raiser(exc))
        (finding,) = scan_fiducials(pcb, profile)
        assert finding["severity"] == "warning" and KEY not in finding
        assert finding["message"].startswith(f"could not parse {pcb} for fiducials")

    monkeypatch.setattr(sexpr, "load", _boom)
    first, second = scan_fiducials(pcb, profile)
    assert first["message"].startswith(f"could not parse {pcb} for fiducials")
    _err(first)
    assert second["severity"] == "warning"
    assert second["message"].startswith("fiducial scan: the check itself FAILED")


# --- schematic: the scorecard's serialized score --------------------------------------


def test_scorecard_serialize_and_score_site(monkeypatch):
    from silkroute.schematic.authoring.sch_gd import scorecard

    res = SimpleNamespace(geometry=None, parts=None, catalog=None)
    monkeypatch.setattr(scorecard, "serialize_to_file", _raiser(PermissionError("tmp")))
    score, note = scorecard._serialize_and_score(res, circuit=None)
    assert score is None and note == "serialize/score failed: PermissionError: tmp"

    monkeypatch.setattr(scorecard, "serialize_to_file", _boom)
    score, note = scorecard._serialize_and_score(res, circuit=None)
    assert score is None and note.startswith("serialize/score failed: _Boom: ")
    assert "scorecard serialize/score: the check itself FAILED" in note


# --- parts: footprint checks -------------------------------------------------------------


def test_connector_footprint_check_sites(monkeypatch, tmp_path):
    from silkroute.parts.connectors import build

    def gen(sub):
        res = build.generate_connector("JST_PH", pincount=4, out_dir=tmp_path / sub)
        assert res.ok
        return [w for w in res.warnings if "failed" in w or DEFECT in w]

    monkeypatch.setattr(build, "check_kicad_mod", _raiser(ValueError("not a footprint")))
    monkeypatch.setattr(build, "run_drc", _raiser(ValueError("footprint has no pads")))
    warns = gen("a")
    assert len(warns) == 2 and not _loud(warns)

    monkeypatch.setattr(build, "check_kicad_mod", _boom)
    monkeypatch.setattr(build, "run_drc", _boom)
    warns = gen("b")
    assert len(warns) == 4
    assert [w.split(":")[0] for w in _loud(warns)] == [
        "connector pad-overlap validator", "connector footprint DRC"]


def test_fetched_footprint_validator_site(monkeypatch, tmp_path):
    from silkroute.parts import footprints
    from silkroute.parts.extraction import generate_part_sources as gps

    mod = tmp_path / "x.kicad_mod"
    mod.write_text("(footprint x)\n")
    monkeypatch.setattr(footprints, "validate_footprint", _boom)
    res = SimpleNamespace(warnings=[])
    gps._validate_fetched_footprint(res, SimpleNamespace(kicad_mod_path=mod))
    assert len(res.warnings) == 2
    assert res.warnings[0].startswith("validator failed unexpectedly: ")
    assert res.warnings[1].startswith("fetched-footprint validator: the check itself FAILED")


# --- parts: the availability menus ---------------------------------------------------------


def test_sourcing_availability_site(monkeypatch):
    from silkroute.parts.footprints import availability, registry

    names = list(availability.SOURCING_BACKEND_NAMES[:3])
    assert len(names) == 3
    backends = {names[0]: _raiser(ImportError("No module named 'nope'")), names[1]: _boom,
                names[2]: lambda: (True, "ready")}
    monkeypatch.setattr(registry, "registered_backends", lambda: names)
    monkeypatch.setattr(registry, "get_backend",
                        lambda name: SimpleNamespace(available=backends[name]))
    report = availability.sourcing_availability()
    rows = {r["name"]: r for r in report["backends"]}
    assert report["any_available"] is True
    assert rows[names[2]] == {"name": names[2], "available": True, "detail": "ready"}
    why = "backend construction failed: No module named 'nope'"
    assert rows[names[0]] == {"name": names[0], "available": False, "detail": why,
                              "reason": why}
    _marked(rows[names[1]], "available")
    assert rows[names[1]]["detail"].startswith("backend construction failed: ")


def test_supply_backend_menu_site(monkeypatch):
    from silkroute.parts.footprints import supply

    caps = SimpleNamespace(to_dict=lambda: {"parametric": False})
    good = SimpleNamespace(available=lambda: (True, "ready"), capabilities=lambda: caps)
    makers = {"absent": _raiser(FileNotFoundError("tool")), "broken": _boom,
              "fine": lambda: good}
    monkeypatch.setattr(supply, "registered_supply_backends", lambda: list(makers))
    monkeypatch.setattr(supply, "get_supply_backend", lambda name, _bf: makers[name]())
    rows = {r["name"]: r for r in supply.list_supply_backends()["backends"]}
    assert rows["fine"] == {"name": "fine", "available": True, "detail": "ready",
                            "capabilities": {"parametric": False}}
    _plain(rows["absent"], "available")
    assert rows["absent"]["detail"] == rows["absent"]["reason"] == (
        "backend construction failed: tool")
    assert rows["absent"]["capabilities"] == {}
    _marked(rows["broken"], "available")
    assert rows["broken"]["capabilities"] == {}


@pytest.mark.parametrize("module", [
    "silkroute.fab.gerber_inspect", "silkroute.fab.quoting", "silkroute.fab.manufacturing",
    "silkroute.parts.connectors.build", "silkroute.parts.extraction.generate_part_sources",
    "silkroute.parts.footprints.availability", "silkroute.parts.footprints.supply",
    "silkroute.layout.authoring.recipes.ground_truth_runner",
    "silkroute.schematic.authoring.sch_gd.scorecard",
])
def test_converted_modules_import(module):
    __import__(module)
