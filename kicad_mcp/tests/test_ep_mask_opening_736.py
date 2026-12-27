"""#736: the size of an exposed pad is its copper; a smaller solder mask opening is a
second value, from the reply to the footprint file."""
from __future__ import annotations

import pytest

pytest.importorskip("pypdf")

from silkrein.parts.extraction.explicit_land import turn_extraction
from silkrein.parts.extraction.extractor import SYSTEM_PROMPT
from silkrein.parts.extraction.generate import build_footprint_from_extraction
from silkrein.parts.extraction.land_pattern_check import CHECK_SYSTEM_PROMPT, _apply
from silkrein.parts.extraction.pad_frame import normalize_extraction
from silkrein.parts.extraction.wire import (
    WireExposedPad,
    WireGeometry,
    WireLandPatternCheck,
    WirePad,
    geometry_fields,
)
from silkrein.parts.footprints import qfn, run_drc, save_to_pretty, soic
from silkrein.parts.footprints.parse import parse_kicad_mod
from silkrein.parts.footprints.validate import validate_footprint

from tests._live_parts import truth_extraction

#: copper, mask opening as the datasheets print them, in the frame of the truth files
MASK_DEFINED = {
    "DRV8825PWPR": ((3.4, 9.7), (2.94, 5.62)),
    "LMR33630ADDAR": ((2.95, 4.9), (2.71, 3.4)),
    "TPS54331DDAR": ((4.89, 2.94), (3.0, 2.13)),
}


def _ep(opening, *, number="9", x=0.0):
    return WireExposedPad(x=x, y=0, w=2.95, h=4.9, mask_opening=opening, number=number,
                          connects_to="GND", thermal_vias="not_stated")


def _read(*pads):
    fields, notes = geometry_fields(
        WireGeometry(dimensions=[], pads=[], exposed_pad=list(pads), ball_grid=[]))
    return fields["exposed_pad"], notes


# --- the reply ------------------------------------------------------------------------


@pytest.mark.parametrize(("opening", "kept", "noted"), [
    ([], None, False),
    ([2.71, 3.4], [2.71, 3.4], False),
    ([2.95, 3.4], [2.95, 3.4], False),          # smaller on one side only
    ([2.95, 4.9], None, False),                 # one size, given twice
    ([3.09, 5.04], None, False),                # around the copper: an ordinary pad
    ([3.4, 2.71], None, True),                  # sides exchanged
    ([2.71], None, True),
    ([0, 3.4], None, True),
])
def test_the_opening_of_a_reply(opening, kept, noted):
    ep, notes = _read(_ep(opening))
    assert ep.size_mm == [2.95, 4.9]
    assert ep.mask_opening_mm == kept
    assert bool([n for n in notes if "mask opening" in n]) is noted


def test_a_further_exposed_pad_says_that_its_opening_was_not_drawn():
    _, notes = _read(_ep([2.71, 3.4]), _ep([2.0, 3.0], number="10", x=5))
    (said,) = [n for n in notes if "mask opening" in n]
    assert said.startswith("exposed pad 10:")
    assert "2 x 3 mm" in said


def test_both_prompts_say_that_the_size_is_the_copper():
    for prompt in (SYSTEM_PROMPT, CHECK_SYSTEM_PROMPT):
        assert "copper" in prompt.lower()
        assert "mask_opening" in prompt
        assert "solder mask defined" in prompt


def _check(opening, size=(2.95, 4.9), first=(2.71, 3.4)):
    """The result of a check pass that answers ``opening`` for the LMR33630's pad."""
    original = truth_extraction("LMR33630ADDAR")
    original.exposed_pad.mask_opening_mm = list(first) if first else None
    reply = _ep(opening).model_copy(update={"w": size[0], "h": size[1]})
    lands = [WirePad(number=p.number, x=p.position_mm[0], y=p.position_mm[1], w=p.size_mm[0],
                     h=p.size_mm[1], shape=p.shape, drill=[]) for p in original.pads]
    return _apply(original, WireLandPatternCheck(corrected=WireGeometry(
        dimensions=[], pads=lands, exposed_pad=[reply], ball_grid=[]), changes=[], notes=""), {})


@pytest.mark.parametrize(("size", "opening", "kept"), [
    ((2.95, 4.9), [2.6, 3.3], [2.6, 3.3]),      # corrected
    ((2.95, 4.9), [], None),                    # there is none (#789)
    ((2.95, 4.9), [2.95, 4.9], None),           # the same, given as a size
    ((2.4, 3.1), [], None),
])
def test_the_opening_after_a_check(size, opening, kept):
    r = _check(opening, size)
    assert r.ok
    ep = r.extraction.exposed_pad
    assert (tuple(ep.size_mm), ep.mask_opening_mm) == (size, kept)
    (change,) = [c for c in r.changed_fields if "mask_opening" in c["field"]]
    assert (change["before"], change["after"]) == ([2.71, 3.4], kept)
    assert r.review_reasons == []


@pytest.mark.parametrize(("size", "first", "kept", "says"), [
    ((2.95, 4.9), (2.71, 3.4), [2.71, 3.4], "2.71 x 3.4 mm of the first reading was kept"),
    ((2.4, 3.1), (2.71, 3.4), None, "2.71 x 3.4 mm of the first reading does not fit it either"),
    ((2.95, 4.9), None, None, None),            # nothing to keep
])
def test_an_unusable_opening_from_a_check_says_what_became_of_the_first(size, first, kept, says):
    r = _check([3.4, 2.71], size, first)
    assert r.extraction.exposed_pad.mask_opening_mm == kept
    dropped, *more = r.review_reasons
    assert "3.4 x 2.71 mm" in dropped
    assert len(more) == (says is not None)
    assert all(says in m for m in more)


# --- the passes that turn the pad -----------------------------------------------------


@pytest.mark.parametrize(("degrees", "opening"), [
    (0, [3.0, 2.13]), (90, [2.13, 3.0]), (180, [3.0, 2.13]), (270, [2.13, 3.0])])
def test_the_opening_turns_with_its_pad(degrees, opening):
    e = turn_extraction(truth_extraction("TPS54331DDAR"), degrees)
    assert e.exposed_pad.mask_opening_mm == opening


def test_the_kicad_frame_turns_the_opening_too():
    e = normalize_extraction(truth_extraction("TPS54331DDAR"))      # rows drawn on +/-Y
    assert e.exposed_pad.size_mm == [2.94, 4.89]
    assert e.exposed_pad.mask_opening_mm == [2.13, 3.0]


# --- the footprint --------------------------------------------------------------------


def _layers(path):
    pads = parse_kicad_mod(path).pads
    return ([p for p in pads if p.pad_type == "smd" and "F.Cu" in p.layers],
            [p for p in pads if p.layers == ["F.Mask"]],
            [p for p in pads if p.layers == ["F.Paste"]])


def _inside(p, size, tol=1e-6):
    return all(abs(at) + s / 2 <= side / 2 + tol
               for at, s, side in zip(p.position_mm, p.size_mm, size, strict=True))


def _build(kind, tmp_path, **more):
    common = {"name": "x", "pitch_mm": 0.65, "pad_width_mm": 0.4, "ep_size_mm": 3.4,
              "ep_size_y_mm": 5.0, "ep_number": "EP", **more}
    fp = (soic(pincount=16, pad_length_mm=1.5, pad_span_mm=5.8, body_length_mm=4.4,
               body_width_mm=5.0, **common) if kind == "soic" else
          qfn(pincount=32, pad_length_mm=0.8, pad_span_mm=7.8, body_size_mm=8.0, **common))
    return save_to_pretty(fp, tmp_path, "x")


@pytest.mark.parametrize("vias", [False, True])
@pytest.mark.parametrize("kind", ["soic", "qfn"])
def test_mask_paste_and_vias_stay_inside_the_opening(tmp_path, kind, vias):
    path = _build(kind, tmp_path, ep_mask_mm=(2.46, 2.31), thermal_vias=vias)
    copper, mask, paste = _layers(path)
    (ep,) = [p for p in copper if p.number == "EP"]
    assert (ep.size_mm, ep.layers) == ((3.4, 5.0), ["F.Cu"])
    assert [(p.number, p.size_mm) for p in mask] == [("", (2.46, 2.31))]
    assert paste
    assert all(_inside(p, (2.46, 2.31)) for p in paste)
    pads = parse_kicad_mod(path).pads
    holes = [p for p in pads if p.drill_mm]
    assert bool(holes) is vias
    assert all(_inside(p, (2.46, 2.31)) for p in holes)
    assert [p.size_mm for p in pads if p.layers == ["B.Cu"]] == [(3.4, 5.0)] * vias


@pytest.mark.parametrize("kind", ["soic", "qfn"])
def test_a_pad_with_one_size_is_drawn_as_before(tmp_path, kind):
    copper, mask, _ = _layers(_build(kind, tmp_path))
    assert not mask
    (ep,) = [p for p in copper if p.number == "EP"]
    assert set(ep.layers) == {"F.Cu", "F.Mask"}


@pytest.mark.parametrize("part", sorted(MASK_DEFINED))
def test_a_right_reading_gives_the_printed_copper_and_opening(tmp_path, part):
    size, opening = MASK_DEFINED[part]
    e = truth_extraction(part)
    assert (tuple(e.exposed_pad.size_mm), tuple(e.exposed_pad.mask_opening_mm)) == (size, opening)
    path = build_footprint_from_extraction(e, tmp_path / "x.kicad_mod", run_kicad_drc=False).path
    copper, mask, paste = _layers(path)
    ep = max(copper, key=lambda p: p.size_mm[0] * p.size_mm[1])
    (hole,) = mask
    built = (ep.size_mm, hole.size_mm)
    assert built in ((size, opening), (size[::-1], opening[::-1]))
    assert ep.layers == ["F.Cu"]
    assert all(_inside(p, hole.size_mm) for p in paste)
    assert not [i for i in validate_footprint(path).issues if "overlap" in i.kind]
    from silkrein.core.cli import find_kicad_cli
    try:
        find_kicad_cli()
    except FileNotFoundError:
        pytest.skip("kicad-cli not installed")
    drc = run_drc(path)
    assert not drc.error
    assert drc.hard_violations() == []
