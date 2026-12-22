"""#531 — two GND symbols drawn through each other are reported, as a SOFT pileup.

A re-picked lt3045 sheet drew R2's GND (pointing down) and C1's GND (pointing left)
through each other: one unreadable star. ``diagnose`` named neither, for two reasons:

* the sheet was scored in canonical form, where every uuid reads ``<UUID>``. The
  pool keys by uuid and skipped every repeat, so one glyph was left to compare;
* with real uuids the pair was only COSMETIC ``same_net_power_symbol_overlap``:
  0.225 of the triangle is shared, just under the pileup rule's 0.25 floor.
"""
from __future__ import annotations

import pytest

from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose

_PILEUP = ("soft", "power_glyph_pileup")
_DOUBLED = ("cosmetic", "same_net_power_symbol_overlap")

#: The two poses on the lt3045 sheet: (lib name, x, y, rotation).
STAR = [("GND", 137.16, 64.77, 0), ("GND", 138.43, 67.31, 270)]


def _sheet(tmp_path, glyphs, *, canonical: bool = False):
    """A sheet of nothing but ``glyphs``, every one on net GND."""
    symbols = "\n".join(
        f'(symbol (lib_id "power:{lib}") (at {x} {y} {rot}) (unit 1) '
        f'(uuid "{"<UUID>" if canonical else f"00000000-0000-4000-8000-{i:012d}"}") '
        f'(property "Reference" "#PWR{i}" (at {x} {y} 0) (effects (hide yes))) '
        f'(property "Value" "GND" (at {x} {y} 0) (effects (hide yes))))'
        for i, (lib, x, y, rot) in enumerate(glyphs, 1))
    out = tmp_path / "sheet.kicad_sch"
    out.write_text('(kicad_sch (version 20250114) (generator "test") (paper "A4") '
                   f"(lib_symbols)\n{symbols}\n)")
    return out


def _findings(sheet) -> list[tuple[str, str]]:
    return [(v["tier"], v["kind"]) for v in diagnose(sheet, None)["violations"]]


@pytest.mark.parametrize("canonical", [False, True])
def test_the_star_is_one_soft_pileup(tmp_path, canonical):
    assert _findings(_sheet(tmp_path, STAR, canonical=canonical)) == [_PILEUP]


@pytest.mark.parametrize("second", [
    pytest.param(("GND", 101.27, 100.0, 0), id="side-by-side-one-grid-step"),
    pytest.param(("GND", 100.0, 102.54, 180), id="base-to-base"),
])
def test_the_other_grid_poses_whose_triangles_cross(tmp_path, second):
    assert _findings(_sheet(tmp_path, [("GND", 100.0, 100.0, 0), second])) == [_PILEUP]


@pytest.mark.parametrize("glyphs,expected", [
    pytest.param([("GND", 100.0, 100.0, 270), ("GND", 100.0, 102.54, 270)], None,
                 id="pin-pitch-column-kissing-at-a-corner"),
    pytest.param([("GND", 100.0, 100.0, 0), ("GND", 105.08, 100.0, 0)], None,
                 id="near-each-other"),
    pytest.param([("GND", 100.0, 100.0, 0), ("PWR_FLAG", 100.0, 100.0, 180)], _DOUBLED,
                 id="driver-flag-on-its-own-gnd"),
    pytest.param([("GND", 100.0, 100.0, 0), ("GND", 100.0, 100.0, 0)], _DOUBLED,
                 id="identical-glyphs-on-one-anchor"),
])
@pytest.mark.parametrize("canonical", [False, True])
def test_harmless_neighbours_are_not_a_pileup(tmp_path, glyphs, expected, canonical):
    found = _findings(_sheet(tmp_path, glyphs, canonical=canonical))
    assert _PILEUP not in found
    assert (expected in found) if expected else (_DOUBLED not in found)


def test_a_committed_golden_scores_the_same_with_and_without_its_placeholders(tmp_path):
    """``<UUID>`` used to hide findings: lt3045's golden read clean of most of them."""
    import itertools
    import re

    from kicad_mcp.authoring.sch_gd.verification import golden
    text = golden._canon_path("lt3045").read_text()
    n = itertools.count(1)
    canon, numbered = tmp_path / "canon.kicad_sch", tmp_path / "numbered.kicad_sch"
    canon.write_text(text)
    numbered.write_text(re.sub(
        "<UUID>", lambda _m: f"00000000-0000-4000-8000-{next(n):012d}", text))
    a, b = diagnose(canon, None), diagnose(numbered, None)

    def key(d):
        return sorted((v["tier"], v["kind"], str(v["location"])) for v in d["violations"])
    assert a["lex"] == b["lex"]
    assert key(a) == key(b) != []
