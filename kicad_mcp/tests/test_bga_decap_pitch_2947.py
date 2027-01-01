"""SR-2947 — back-side decouplers planned so the supply pad lands within one
pitch of its ball's via site.

Before, ``decap_underside.plan_under`` placed the caps one at a time in ref
order at the nearest pose that fit. Alone under the array, every cap on the
TFBGA-216 fixture had a pose with its supply pad within one pitch of its ball's
via site; placed in ref order, 13 of 23 did not get one (and C18 found no room
at all). On the three SR-2549 fixtures the plan put 5 / 10 / 1 supply pads in
pitch. The caps are now planned together (``decap_underside_assign``): 8 / 16 /
3, every cap of fixture b placed, and as many ground pads in reach as before.

Also here: an inferred cap moved off a ball it shares (item 2). The fanout
does not see a cap the placer put in the courtyard margin beyond a pitch of the
ball field (a pitch-first cap on fixtures a and b); widening its search routed b
worse on the default path (6 open vs 3, reproduced), so those are strict xfails
for SR-2949. b's ref-order C31 was not one of them: it sits on the box edge, which
the fanout missed by 6e-15 mm of float rounding (SR-3005, now one shared test).

Board-only builds, a few seconds each.
"""
from __future__ import annotations

import itertools
import json
import random
import shutil
import warnings
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import pytest
from silkrein.core.cli import KiCadCli

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb import decap_infer
from kicad_mcp.authoring.pcb import decap_underside as du
from kicad_mcp.authoring.pcb import decap_underside_assign as da
from kicad_mcp.authoring.pcb.placer_types import BoardPlacerConfig
from kicad_mcp.authoring.pcb.spec_parse import parse_spec

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
# fixture -> (supply pads in pitch, at least; caps placed under U1, at least),
# with ``board.backside_decoupler_plan: "pitch_first"``. origin/main @ f86f71d7
# (and the default "ref_order" plan) gives 5 / 10 / 1 in pitch, 10 / 23 / 6 placed.
# SR-2949: the plan is escape-aware, so a pose that blocks a modelled escape lane
# is no candidate: 8 / 16 / 3 before, 5 / 13 / 1 now (a blocks 0 lanes, not 5;
# b 20, not 29; c keeps the ref-order plan) — test_bga_decap_escape_2949.
IN_PITCH = {"bga100_stm32f103": (5, 10), "bga216_stm32f429_sdram": (13, 24),
            "ufbga81_stm32u073_hdi": (1, 6)}
PITCH = {"bga100_stm32f103": 0.8, "bga216_stm32f429_sdram": 0.8, "ufbga81_stm32u073_hdi": 0.5}


def _stock() -> bool:
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    return resolve_library_footprint_path(
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm")[0] is not None


def _spec(name: str, plan: str | None = "pitch_first") -> dict:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    spec["board"]["backside_decouplers"] = True
    if plan is not None:
        spec["board"]["backside_decoupler_plan"] = plan
    return spec


def _build(name: str, out: Path, plan: str | None = "pitch_first", **kw) -> dict:
    """With the placer's own pairing: the schematic's (#1305) takes the bulk capacitors of +3V3 to
    the regulator, and the plan under test is about what stands under the array."""
    with warnings.catch_warnings(), mock.patch.object(pb, "paired", lambda s, _libs: (s, [])):
        warnings.simplefilter("ignore")
        res = pb.build_project(_spec(name, plan), out, project_name=name, schematic=False, **kw)
    assert res["ok"], res.get("error")
    return res


def _ctx(name: str):
    cfg = BoardPlacerConfig(backside_decouplers=True)
    circuit, inferred = du._with_inferred(parse_spec(_spec(name)), cfg, None)
    wanted = du.wanted_caps(circuit, cfg, None)
    by_ref = {p.ref: p for p in circuit.parts}
    net_of = {(str(r), str(pd)): n.name for n in circuit.nets for r, pd in n.nodes}
    ctx = da._Ctx(by_ref, net_of, du._via_sites(circuit, wanted, by_ref), wanted, 0.05, 3.0,
                  list(circuit.nets))
    ctx.ball_of = {r: by_ref[r].decouples.partition(".")[2] for r in wanted}
    return ctx, inferred, circuit


needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")
stock = pytest.mark.skipif(not _stock(), reason="KiCad stock footprints not installed")


@stock
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_more_supply_pads_land_within_a_pitch_of_their_via(name, tmp_path):
    under = _build(name, tmp_path)["placement"]["decouplers_under"]
    placed = under["placed_refs"]
    near = sorted(r for r, row in placed.items() if row["vias"]["supply"].get("within_pitch"))
    want_near, want_placed = IN_PITCH[name]
    assert len(near) >= want_near, (near, {
        r: row["vias"]["supply"].get("pad_to_via_mm") for r, row in placed.items()})
    assert len(placed) >= want_placed, under["unfit"]


@stock
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_the_plan_is_never_worse_than_ref_order(name):
    """The plan kept is at least the ref-order greedy plan on (placed, escape
    lanes blocked (SR-2949), supply in pitch, ground in reach)."""
    ctx, inferred, circuit = _ctx(name)
    ctx.ball_of.update(da.respread(ctx, set(inferred)))
    legacy = da._with_lanes(ctx, da._greedy(ctx, sorted(ctx.wanted, key=du._natural), {}))
    got = da.plan(circuit, ctx.wanted, gap_mm=0.05, far_mm=3.0, movable=set(inferred))
    assert got.merit()[:4] >= legacy.merit()[:4], (got.merit(), legacy.merit())


@needs_kicad
@stock
def test_the_plan_and_the_pairs_of_the_sheet_make_a_clean_board(tmp_path):
    """As a user builds it, the pairing of the schematic included (#1345). That one has C20 for
    the 3.3 V regulator (#1305); every other capacitor of the array still fits under it."""
    name = "bga216_stm32f429_sdram"
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        res = pb.build_project(_spec(name), tmp_path, project_name=name, schematic=False)
    assert res["decoupling"]["C20"] == {"decouples": "U2.2", "from": "schematic"}
    under = res["placement"]["decouplers_under"]
    assert sorted(under["placed_refs"], key=du._natural) == [
        *(f"C{n}" for n in range(1, 20)), "C28", "C29", "C30", "C31"]
    assert not under["unfit"]
    near = [r for r in under["placed_refs"].values() if r["vias"]["supply"].get("within_pitch")]
    assert len(near) >= IN_PITCH[name][0]
    drc = KiCadCli().drc(res["files"]["pcb"], report_path=tmp_path / "drc.json")
    assert [v for v in drc.report["violations"] if v["severity"] == "error"] == []


def _toy(n_caps: int, rng: random.Random) -> dict:
    """Random unit squares on a small grid as each cap's candidates."""
    cands = {}
    for k in range(n_caps):
        rows = []
        for _ in range(rng.randint(1, 4)):
            x, y = rng.randint(0, 5) * 0.6, rng.randint(0, 5) * 0.6
            pose = SimpleNamespace(ball_dist_mm=round(rng.random(), 3),
                                   vias={"ground": {"within_pitch": rng.random() < 0.5}})
            rows.append((pose, (x, y, x + 1.0, y + 1.0)))
        cands[f"C{k + 1}"] = rows
    return cands


def _brute(cands: dict, gap: float) -> tuple[int, int]:
    best = (0, 0)
    refs = list(cands)
    for pick in itertools.product(*[[None, *range(len(cands[r]))] for r in refs]):
        chosen = [cands[r][i] for r, i in zip(refs, pick, strict=True) if i is not None]
        if any(da._hits(a[1], b[1], gap) for a, b in itertools.combinations(chosen, 2)):
            continue
        best = max(best, (len(chosen), sum(du._ground_in_reach(h[0]) for h in chosen)))
    return best


@pytest.mark.parametrize("seed", range(12))
def test_the_search_finds_the_most_caps_in_pitch(seed):
    """On small random instances the search's plan is the brute-force optimum
    (most caps, then most ground pads in reach), and no two chosen poses clash."""
    rng = random.Random(seed)
    cands = _toy(5, rng)
    got = da._Search(cands, 0.05, budget=10 ** 6).run()
    assert all(not da._hits(a[1], b[1], 0.05)
               for a, b in itertools.combinations(got.values(), 2))
    score = (len(got), sum(du._ground_in_reach(h[0]) for h in got.values()))
    assert score == _brute(cands, 0.05), (seed, score)


def test_a_search_cut_short_still_returns_a_plan():
    cands = _toy(8, random.Random(7))
    got = da._Search(cands, 0.05, budget=1).run()
    assert got, "the first descent is a complete plan"
    assert all(not da._hits(a[1], b[1], 0.05)
               for a, b in itertools.combinations(got.values(), 2))


@stock
def test_an_inferred_cap_leaves_a_ball_it_shares(tmp_path):
    """Fixture a: C11 is inferred onto F4, which C2 declares, and has no pose in
    pitch there. It is moved to another +3V3 load ball; the move is reported,
    the inferred map says where it went, and no declared cap moves."""
    pl = _build("bga100_stm32f103", tmp_path)["placement"]
    under = pl["decouplers_under"]
    moved = under.get("moved_ball") or {}
    assert moved.get("C11", {}).get("from") == "U1.F4", moved
    declared = {p["ref"] for p in _spec("bga100_stm32f103")["parts"] if p.get("decouples")}
    assert not set(moved) & declared, moved
    for ref, m in moved.items():
        assert pl["decouples_inferred"][ref] == m["to"]
        assert under["placed_refs"][ref]["ball"] == m["to"].split(".")[1]
    # Every +3V3 ball of U1 already has a declared cap: the sharing is named.
    assert any("C11" in refs for refs in (under.get("shared_balls") or {}).values())


@stock
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_a_moved_cap_goes_to_a_supply_ball_not_a_strap(name, tmp_path):
    """b's +3V3 net also carries PDR_ON (E5, an input strapped high): a moved
    cap goes only to a ``power_in`` load ball of the rail."""
    spec = _spec(name)
    symbol = {p["ref"]: p.get("symbol", "") for p in spec["parts"]}
    under = _build(name, tmp_path)["placement"]["decouplers_under"]
    for ref, m in (under.get("moved_ball") or {}).items():
        ic, _, ball = m["to"].partition(".")
        assert decap_infer._pin_info(symbol[ic], ball)[0] == "power_in", (ref, m)


# SR-2949: caps the placer puts beyond a pitch of the ball field (in the
# courtyard margin) that the fanout's box does not reach. Widening the box
# routed b 6 open vs 3 on the default path (two runs), so it waits.
# The escape-aware plan prefers a pose the fanout sees, but a clear lane
# first; on a and b a cap that keeps a lane clear sits 0.4 mm (half a pitch)
# past the box. c keeps the ref-order plan, which the fanout sees whole.
# SR-3005: b's ref-order C31 was listed here as in the margin; it is ON the box
# edge, and the fanout (no tolerance) missed what the placer (1e-6) accepted.
# Both now share ``bga_escape.in_cap_box``, so the ref-order plan is seen whole.
_PAST = "is in the courtyard margin, 0.4 mm past the box"
_FANOUT_MISSES = {
    ("bga100_stm32f103", "pitch_first"): f"SR-2949: C9 {_PAST}",
    ("bga216_stm32f429_sdram", "pitch_first"): f"SR-2949: C31 {_PAST}",
}


@stock
@pytest.mark.parametrize("plan", ["ref_order", "pitch_first"])
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_the_fanout_finds_every_placed_cap(name, plan, tmp_path, request):
    """``fanout_caps.backside_caps`` looks only within a pitch of the ball
    field; the pitch-first fill may use the whole courtyard. Widening the
    search cost b 3 routed nets on the default path, so it waits on SR-2949. The
    ref-order plan is seen whole on every fixture (SR-3005: b's C31 on the edge)."""
    if (name, plan) in _FANOUT_MISSES:
        request.applymarker(pytest.mark.xfail(strict=True, reason=_FANOUT_MISSES[(name, plan)]))
    from kicad_mcp.authoring.pcb.bga_escape import via_site_checker
    from kicad_mcp.authoring.pcb.placement_board import read_placed_board
    from kicad_mcp.autorouter import fanout_caps
    res = _build(name, tmp_path, plan=plan, generate_pours=True, pour_power_planes=True,
                 pour_thermal=False)
    placed = res["placement"]["decouplers_under"]["placed_refs"]
    board = read_placed_board(res["files"]["pcb"])
    _check, arrays = via_site_checker(res["files"]["pcb"], board=board)
    found = [c.ref for c in fanout_caps.backside_caps(board, arrays["U1"], PITCH[name])]
    assert sorted(found) == sorted(placed), (found, sorted(placed))


@stock
@pytest.mark.parametrize("name", sorted(IN_PITCH))
def test_the_default_plan_is_ref_order_as_before(name, tmp_path):
    """Without ``backside_decoupler_plan`` the caps are planned as on main: the
    pitch-first plan routed worse on b and c (bench record), so it is opt-in."""
    pl = _build(name, tmp_path / "default", plan=None)["placement"]["decouplers_under"]
    ref = _build(name, tmp_path / "ref", plan="ref_order")["placement"]["decouplers_under"]
    assert pl["plan"] == "ref_order" and "moved_ball" not in pl
    assert pl["placed_refs"] == ref["placed_refs"]
    near = sum(r["vias"]["supply"].get("within_pitch") for r in pl["placed_refs"].values())
    # SR-2986: c's sites are judged at the via-only 0.20 mm rule its .kicad_dru
    # carries, which frees room by a lattice step for C1-C4: 2 in pitch (was 1)
    assert near == {"bga100_stm32f103": 5, "bga216_stm32f429_sdram": 10,
                    "ufbga81_stm32u073_hdi": 2}[name]


def test_an_unknown_plan_is_refused():
    from kicad_mcp.authoring.board_spec_parse import _decoupler_plan
    assert _decoupler_plan(None) == "ref_order"
    with pytest.raises(ValueError, match="backside_decoupler_plan"):
        _decoupler_plan("nearest")
