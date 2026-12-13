"""SR-2924 — a back-side decoupler under a BGA steers its ground pad toward a
ground via site, without giving up its supply pad's place.

After SR-2710 the pose search took the nearest supply-pad pose that fits, and
the ground pad landed wherever that put it: on the three SR-2549 fixtures 1/9,
6/23 and 0/6 placed caps had a ground via site within one pitch of the ground
pad. Now a pose at most ``_GROUND_SLACK_STEPS`` quarter-pitch steps farther
that brings the ground pad into reach is taken instead, never past
``decoupler_far_mm`` when the nearest pose is within it.

Board-only builds, a few seconds each.
"""
from __future__ import annotations

import json
import statistics
import warnings
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb import decap_underside as du

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
# fixture -> GND pads within one pitch of a GND via site, at least. SR-2710
# shipped 1 / 6 / 0; this change measures 5 / 8 / 1.
GROUND_IN_REACH = {"bga100_stm32f103": 5, "bga216_stm32f429_sdram": 8,
                   "ufbga81_stm32u073_hdi": 1}


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


pytestmark = pytest.mark.skipif(not _stock(), reason="KiCad stock footprints not installed")


def _build(name: str, out: Path) -> dict:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    spec["board"]["backside_decouplers"] = True
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(spec, out, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    return res["placement"]


def _far(placement) -> set[str]:
    far = placement.get("decouplers_far") or []
    return {f["ref"] if isinstance(f, dict) else str(f) for f in far}


@pytest.mark.parametrize("name", sorted(GROUND_IN_REACH))
def test_ground_pads_reach_a_ground_via_site(name, tmp_path):
    placed = _build(name, tmp_path)["decouplers_under"]["placed_refs"]
    near = sorted(r for r, row in placed.items() if row["vias"]["ground"].get("within_pitch"))
    assert len(near) >= GROUND_IN_REACH[name], (near, {
        r: row["vias"]["ground"].get("pad_to_via_mm") for r, row in placed.items()})


@pytest.mark.parametrize("name", sorted(GROUND_IN_REACH))
def test_the_supply_pad_keeps_its_place(name, tmp_path, monkeypatch):
    """Against the same build with no ground preference: on the caps placed
    under U1 both ways, the supply pad's mean distance to its ball grows by at
    most 0.2 mm, no cap gives up more than the slack, and no cap that was
    within ``decoupler_far_mm`` goes past it."""
    after = _build(name, tmp_path / "after")
    monkeypatch.setattr(du, "_GROUND_SLACK_STEPS", 0, raising=False)
    monkeypatch.setattr(du, "_ground_in_reach", lambda pose: False, raising=False)
    before = _build(name, tmp_path / "before")
    a = after["decouplers_under"]["placed_refs"]
    b = before["decouplers_under"]["placed_refs"]
    both = sorted(set(a) & set(b))
    assert len(both) >= 5, (sorted(a), sorted(b))
    dist = {r: (b[r]["supply_pad_to_ball_mm"], a[r]["supply_pad_to_ball_mm"]) for r in both}
    mean_b = statistics.mean(d[0] for d in dist.values())
    mean_a = statistics.mean(d[1] for d in dist.values())
    assert mean_a <= mean_b + 0.2, dist
    bound = after.get("decoupler_far_bound_mm", 3.0)
    for ref, (db, da) in dist.items():
        if db <= bound:
            assert da <= bound + 1e-6, (ref, db, da)
    assert _far(after) <= _far(before), (_far(after), _far(before))


def test_the_pose_rule(tmp_path, monkeypatch):
    """Every pose ``_fit_one`` picks is the nearest that fits, or one within
    the slack (and the far bound) that brings the ground pad into reach, and
    then the nearest such."""
    seen = []
    fit = du._fit_one

    def spy(cap, ic, ball, pitch, net_of, field, taken, gap, vs=None, far_mm=3.0, keep=None):
        got = fit(cap, ic, ball, pitch, net_of, field, taken, gap, vs, far_mm, keep=keep)
        if got is not None and vs:
            # SR-2986: the ref-order placer passes ``keep`` (poses the fanout sees)
            every = [p for p, _r in du._poses(cap, ic, ball, pitch, net_of, field, taken,
                                               gap, vs) if keep is None or keep(p)]
            seen.append((cap.ref, got[0], every, pitch, far_mm))
        return got

    monkeypatch.setattr(du, "_fit_one", spy)
    _build("bga100_stm32f103", tmp_path)
    assert seen
    traded = 0
    for ref, pose, every, pitch, far_mm in seen:
        first = every[0]
        if pose == first:
            continue
        traded += 1
        assert du._ground_in_reach(pose), ref
        assert not du._ground_in_reach(first), ref
        slack = du._GROUND_SLACK_STEPS * pitch / du._STEPS_PER_PITCH
        assert pose.ball_dist_mm <= first.ball_dist_mm + slack + 1e-6, ref
        if first.ball_dist_mm <= far_mm:
            assert pose.ball_dist_mm <= far_mm + 1e-6, ref
        reach = [p for p in every if du._ground_in_reach(p)]
        assert pose == reach[0], ref
    assert traded, "no cap traded its pose for a ground site: the fixture moved"
