"""#576: the bench builds the footprint and compares its copper with the ground truth."""
from __future__ import annotations

import copy
from types import SimpleNamespace

import pytest
from silkroute.parts.extraction import built_check, report
from silkroute.parts.extraction.built_check import check_built_footprint, compare_footprint
from silkroute.parts.extraction.extractor import ExtractionResult
from silkroute.parts.extraction.models import FootprintExtraction
from silkroute.parts.footprints.parse import Footprint, Pad

from tests.test_score_strict_576 import _groundtruth


def _pad(number, x, y, w, h, *, rotation=0.0, drill=None, layers=("F.Cu", "F.Paste")):
    return Pad(number=number, pad_type="thru_hole" if drill else "smd", shape="rect",
               position_mm=(x, y), rotation_deg=rotation, size_mm=(w, h), drill_mm=drill,
               layers=list(layers), uuid=None)


def _footprint(gt, turn=lambda x, y: (x, y), swap=False):
    pads = []
    for p in gt["pads"]:
        w, h = p["size_mm"][::-1] if swap else p["size_mm"]
        pads.append(_pad(p["number"], *turn(*p["position_mm"]), w, h, drill=p["drill_mm"]))
    if ep := gt["exposed_pad"]:
        w, h = ep["size_mm"][::-1] if swap else ep["size_mm"]
        x, y = turn(*ep["position_mm"])
        pads += [_pad("9", x, y, w, h), _pad("9", x + 0.5, y, 0.5, 0.5, drill=0.2),
                 _pad("", x, y, 1, 1, layers=("F.Paste",))]
    return Footprint(name="x", layer="F.Cu", attr="smd", pads=pads)


@pytest.fixture
def gt():
    return _groundtruth()


@pytest.mark.parametrize(("turn", "swap"), [
    (lambda x, y: (x, y), False), (lambda x, y: (-x, -y), False),
    (lambda x, y: (y, -x), True), (lambda x, y: (-y, x), True),
    (lambda x, y: (x + 10, y - 3), False)])
def test_any_quarter_turn_and_origin_matches(gt, turn, swap):
    matches, _rotation, problems = compare_footprint(_footprint(gt, turn, swap), gt)
    assert matches, problems


@pytest.mark.parametrize("mirror", [lambda x, y: (-x, y), lambda x, y: (x, -y)])
def test_mirror_image_never_matches(gt, mirror):
    matches, _rotation, problems = compare_footprint(_footprint(gt, mirror), gt)
    assert matches is False
    assert "out of place" in problems[0]


def test_problems_name_the_pad(gt):
    fp = _footprint(gt)
    fp.pads[0].size_mm = (1.0, 0.6)
    fp.pads.append(_pad("12", 5, 5, 1, 1))
    del fp.pads[2]
    _matches, rotation, problems = compare_footprint(fp, gt)
    assert rotation == 0
    assert any("pad 3 is missing" in p for p in problems)
    assert any("pad 1 is 1 x 0.6 mm, not 1.55 x 0.6" in p for p in problems)
    assert any("pad 12 is not in the ground truth" in p for p in problems)


def test_missing_exposed_pad_is_found(gt):
    fp = _footprint({**gt, "exposed_pad": None})
    assert compare_footprint(fp, gt)[2] == ["pad exposed pad is missing"]


def test_rotated_pad_is_compared_by_its_real_extent(gt):
    fp = _footprint(gt)
    fp.pads[0].size_mm, fp.pads[0].rotation_deg = (0.6, 1.55), 90.0
    assert compare_footprint(fp, gt)[0]


def test_ball_grid_ground_truth_has_nothing_to_compare(gt):
    assert compare_footprint(_footprint(gt), {**gt, "pads": []}) == (None, None, [])


def test_real_build_of_a_soic8_matches():
    gt = {**_groundtruth(), "exposed_pad": None}
    check = check_built_footprint(FootprintExtraction.model_validate(gt), gt)
    assert check.built, check.error
    assert check.matches, check.problems


def test_family_that_cannot_be_built_is_reported():
    gt = {**_groundtruth(), "package_family": "NOT-A-PACKAGE", "pads": [], "exposed_pad": None}
    check = check_built_footprint(FootprintExtraction.model_validate(gt), gt)
    assert not check.built
    assert check.error


# --- the report ------------------------------------------------------------------------


def _part(gt, family="SOIC-8"):
    return SimpleNamespace(slug="X", tier="t", part_number="X", package_family=family,
                           pin_count=8, load_groundtruth=lambda: gt)


def _report(gt, ex, **kwargs):
    result = ExtractionResult(ok=True, pdf_path="x.pdf",
                              extraction=FootprintExtraction.model_validate(ex), **kwargs)
    return report._build_part_report(_part(gt), result)


def test_wrong_copper_from_a_right_extraction_fails_the_part(gt, monkeypatch):
    monkeypatch.setattr(report, "check_built_footprint", lambda *_a: built_check.BuiltCheck(
        built=True, matches=False, rotation_deg=0, problems=["pad 9 is missing"]))
    part = _report(gt, gt)
    assert part.score_passed
    assert part.status == "FAIL"
    bench = report.BenchmarkResult("", "", 0, "m", "c", part_reports=[part])
    assert bench.pass_rate == 0
    text = report.render_markdown(bench)
    assert "| differs |" in text
    assert "pad 9 is missing" in text


def test_review_reasons_reach_the_report():
    gt = {**_groundtruth(), "exposed_pad": None}
    ex = {**copy.deepcopy(gt), "package_family": "SSOP-8"}
    part = _report(gt, ex, review_reasons=["page unknown"], pages_sent=[1, 2])
    assert part.review_reasons[0] == "page unknown"
    assert "wrong package" in part.review_reasons[1]
    assert part.pages_sent == [1, 2]
    text = report.render_markdown(report.BenchmarkResult("", "", 0, "m", "c", part_reports=[part]))
    assert "## To review" in text
