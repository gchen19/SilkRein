"""#391 — the necktie slot's tie channel (``pcb/necktie_channel.py``).

The tie track is on the pour's own net and layer, so the power half's pour has to
be kept off it, or the halves meet wherever the tie leaves the power copper. These
pin the geometry: the channel, the refusals, and the detour round a pad.
"""
from __future__ import annotations

from silkroute.layout.authoring.pcb.necktie_channel import carve_tie_channel, tie_path_candidates

_POWER = [(0.0, 0.0), (10.0, 0.0), (10.0, 6.0), (0.0, 6.0)]   # iso half at x > 11.5
_STAR = (4.5, 1.3, 5.5, 2.7)                                # star pad box, centre (5, 2)
_PATH = [(5.0, 2.0), (5.0, 5.5), (11.6, 5.5)]               # down, then east into iso


def _inside(p, poly) -> bool:
    x, y = p
    hit = False
    for (x1, y1), (x2, y2) in zip(poly, poly[1:] + poly[:1], strict=True):
        if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
            hit = not hit
    return hit


def test_channel_keeps_the_pour_off_the_tie_but_not_off_the_star():
    out, why = carve_tie_channel(_POWER, _PATH, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=_STAR, pad_rects={"C1.2": (1.0, 1.0, 2.0, 2.0)})
    assert why is None and out is not None
    assert _inside((5.0, 2.0), out), "the star pad stays on the pour"
    assert _inside((1.5, 1.5), out), "so does every other pad"
    for p in [(5.0, 3.0), (5.0, 4.5), (5.4, 4.0), (7.0, 5.5), (9.9, 5.3)]:
        assert not _inside(p, out), p
    # the strip below the run (0.05 mm) is cut away with the channel, not left as a sliver
    assert not _inside((8.0, 5.97), out)


def test_channel_refuses_a_tie_over_a_pad_of_the_same_net():
    out, why = carve_tie_channel(_POWER, _PATH, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=_STAR, pad_rects={"C3.2": (4.6, 3.5, 5.4, 4.3)})
    assert out is None and "C3.2" in why and "same net" in why


def test_channel_refuses_a_tie_within_clearance_of_another_net():
    out, why = carve_tie_channel(_POWER, _PATH, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=_STAR, pad_rects={},
                                 foreign_rects={"C1.1": (5.35, 3.0, 6.0, 3.6)})
    assert out is None and "C1.1" in why


def test_channel_refuses_a_star_pad_off_the_power_half():
    out, why = carve_tie_channel(_POWER, _PATH, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=(12.0, 1.0, 13.0, 2.0), pad_rects={})
    assert out is None and "power half" in why


def test_channel_refuses_a_cut_that_fences_pads_off_the_star():
    # a tie that leaves the plane and comes back in cuts a strip off it, pad and all
    pad = {"C1.2": (1.0, 5.6, 2.0, 5.9)}
    path = [(5.0, 2.0), (5.0, 4.0), (-1.0, 4.0), (-1.0, 5.0), (11.6, 5.0)]
    out, why = carve_tie_channel(_POWER, path, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=_STAR, pad_rects=pad)
    assert out is None and "cut pads" in why
    # the same strip with no pad in it is only dropped
    out, why = carve_tie_channel(_POWER, path, track_width_mm=0.5, clearance_mm=0.2,
                                 star_rect=_STAR, pad_rects={})
    assert why is None and not _inside((1.5, 5.75), out)


def test_path_candidates_start_with_the_historical_tie():
    main, iso = (0.0, 0.0, 10.0, 6.0), (11.5, 0.0, 20.0, 6.0)
    paths = tie_path_candidates((5.0, 2.0), "x", main, iso, 1.5, [], 0.45)
    hist = [p for i, p in enumerate(paths[0]) if i == 0 or p != paths[0][i - 1]]
    assert hist == [(5.0, 2.0), (5.0, 5.5), (11.55, 5.5)]


def test_path_candidates_go_round_a_pad_in_the_historical_column():
    """The TPS61235 case: the output caps stand in a column under the star pad, so
    the historical tie runs over C3.2. A later candidate clears it."""
    main, iso = (0.0, 0.0, 10.0, 6.0), (11.5, 0.0, 20.0, 6.0)
    c3 = (4.6, 3.5, 5.4, 4.3)
    paths = tie_path_candidates((5.0, 2.0), "x", main, iso, 1.5, [_STAR, c3], 0.45)
    clear = [p for p in paths
             if carve_tie_channel(_POWER, p, track_width_mm=0.5, clearance_mm=0.2,
                                  star_rect=_STAR, pad_rects={"C3.2": c3})[0] is not None]
    assert paths[0] not in clear and clear, "historical tie crosses C3.2; another clears it"
