"""SR-1854 — ``build_sch`` / ``build_project`` report what became of each spec
``draw`` entry.

Every SR-1810 arm-E agent had to infer declines from ``layer2.engaged`` counts or
an internal ``Diagnostics`` probe. The result now carries a ``draw`` block —
per-entry decisions, retractions with their causing entry, and drift measured
on the EMITTED sheet — and an un-honoured or drifted entry lands in
``warnings``. A spec without ``draw`` keeps its result shape exactly.

The drift half is measured on the emitted file on purpose: a post-pose mover
(SR-1853's decap eviction moved 14 posed caps up to 131 mm on rp2040 arm-E Opus,
every one of whose poses recorded ``posed``) is invisible to the pose records.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

_CORPUS = Path(__file__).parent / "datasets" / "draw_corpus"


def _spec(name):
    return json.loads((_CORPUS / name / "spec.json").read_text())


def _run_and_emit(spec, tmp_path):
    from kicad_mcp.authoring.sch_gd.glue import run_on_spec
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file

    res = run_on_spec(spec)
    out = tmp_path / "t.kicad_sch"
    serialize_to_file(res.geometry, res.parts, res.catalog, out, paper="auto",
                      horizontal_fields=True, hide_placeholder_pin_numbers=True)
    return res, out


def test_no_draw_no_block():
    from kicad_mcp.authoring.sch_gd.draw_report import (
        build_draw_report,
        draw_report_warnings,
    )
    spec = _spec("series_only")
    spec.pop("draw")
    assert build_draw_report(spec, None) is None
    assert draw_report_warnings(None) == []


def test_posed_entry_is_reported_and_quiet(tmp_path):
    from kicad_mcp.authoring.sch_gd.draw_report import (
        build_draw_report,
        draw_report_warnings,
    )
    spec = _spec("series_only")
    res, sch = _run_and_emit(spec, tmp_path)
    rep = build_draw_report(spec, res.diag, sch, parts=res.parts)
    (row,) = rep["entries"]
    assert (row["index"], row["verb"], row["ref"], row["decision"]) == (0, "chain", "U1", "posed")
    assert row["placed"] == ["R1"] and row["claimed"] == ["MID"]
    assert rep["drift"] == {}
    assert rep["counts"]["posed"] == 1 and rep["counts"]["declined"] == 0
    assert draw_report_warnings(rep) == []


def test_declined_entry_names_its_reason_in_warnings(tmp_path):
    from kicad_mcp.authoring.sch_gd.draw_report import (
        build_draw_report,
        draw_report_warnings,
    )
    spec = _spec("over_recognizer_declines")
    res, sch = _run_and_emit(spec, tmp_path)
    rep = build_draw_report(spec, res.diag, sch)
    (row,) = rep["entries"]
    assert row["decision"] == "declined" and "override" in row["rationale"]
    (w,) = draw_report_warnings(rep)
    assert "draw[0] declined" in w and "override" in w


def test_retraction_names_its_cause(tmp_path):
    from kicad_mcp.authoring.sch_gd.draw_report import build_draw_report
    spec = _spec("rc_leg_canonical")
    res, sch = _run_and_emit(spec, tmp_path)
    rep = build_draw_report(spec, res.diag, sch)
    rc = [x for x in rep["retracted"] if x["template"] == "rc_lowpass"]
    assert rc and rc[0]["cause"] == 0 and rc[0]["dropped_nets"] == ["MID"], rep["retracted"]
    assert rep["counts"]["retracted"] == len(rep["retracted"])


def test_drift_is_measured_on_the_emitted_sheet(tmp_path):
    """Move the posed part in the emitted FILE: the pose records still say
    ``posed`` at the held spot, so only the emitted-sheet measure can see it."""
    from kicad_mcp.authoring.sch_gd.draw_report import (
        build_draw_report,
        draw_report_warnings,
    )
    spec = _spec("series_only")
    res, sch = _run_and_emit(spec, tmp_path)
    text = sch.read_text()
    m = re.search(r'(\t\(symbol\b(?:(?!\n\t\(symbol\b).)*?\(property "Reference" "R1")',
                  text, re.DOTALL)
    assert m, "R1 symbol block not found"
    block = m.group(1)
    at = re.search(r"^\t\t\(at ([-\d.]+) ([-\d.]+)", block, re.MULTILINE)
    moved = block.replace(at.group(0),
                          f"\t\t(at {float(at.group(1)) + 12.7:.4f} {at.group(2)}", 1)
    sch.write_text(text.replace(block, moved, 1))
    rep = build_draw_report(spec, res.diag, sch, parts=res.parts)
    assert rep["drift"] and abs(rep["drift"]["R1"] - 12.7) < 0.01, rep["drift"]
    assert any("moved after posing" in w and "R1" in w for w in draw_report_warnings(rep))


@pytest.mark.parametrize("name,decision", [("series_only", "posed"),
                                           ("over_recognizer_declines", "declined")])
def test_build_project_carries_the_block(tmp_path, name, decision):
    from kicad_mcp.tools import authoring

    r = authoring.build_project(_spec(name), str(tmp_path), project_name=name)
    assert r["ok"]
    assert r["draw"]["entries"][0]["decision"] == decision
    draw_warnings = [w for w in r["warnings"] if w.startswith("draw:")]
    assert bool(draw_warnings) == (decision != "posed"), r["warnings"]


def test_build_project_without_draw_has_no_block(tmp_path):
    from kicad_mcp.tools import authoring

    spec = _spec("series_only")
    spec.pop("draw")
    r = authoring.build_project(spec, str(tmp_path), project_name="nodraw")
    assert "draw" not in r
    assert not [w for w in r["warnings"] if w.startswith("draw:")]
