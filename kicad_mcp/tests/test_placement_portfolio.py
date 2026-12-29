"""SR-1453 — the placement portfolio's pure pieces: board reading, the pose
hash, the move families, determinism by seed, legality against the input's
own baseline, the grade floor, and farthest-point pruning. DRC, the grader
and the router are faked; the live measurement is the issue's record.
"""
from __future__ import annotations

import random
from pathlib import Path

from kicad_mcp.authoring.pcb import placement_portfolio as pp


def _fp(ref: str, fp: str, x: float, y: float, pads: int, rot: float | None = None) -> str:
    at = f"(at {x} {y}{' ' + str(rot) if rot is not None else ''})"
    pad_lines = "".join(f'\n\t\t(pad "{i + 1}" smd rect\n\t\t\t(at 0 0)\n\t\t)'
                        for i in range(pads))
    return (f'\t(footprint "{fp}"\n\t\t(layer "F.Cu")\n\t\t{at}\n'
            f'\t\t(property "Reference" "{ref}"\n\t\t\t(at 0 0)\n\t\t)'
            f'{pad_lines}\n\t)\n')


def _text() -> str:
    edge = ('\t(gr_rect\n\t\t(start 140 95)\n\t\t(end 160 115)\n\t\t(layer "Edge.Cuts")\n\t)\n')
    return ("(kicad_pcb\n" + edge
            + _fp("U1", "lib:QFN24", 150, 105, 24, 0)
            + _fp("C1", "lib:C_0402", 153, 106, 2, 90)
            + _fp("C2", "lib:C_0402", 153, 108, 2, 90)
            + _fp("R1", "lib:R_0603", 147, 106, 2)
            + ")\n")


def test_read_footprints_and_pose_hash_are_stable():
    fps = pp.read_footprints(_text())
    assert fps["U1"]["pads"] == 24 and fps["C1"] == {"footprint": "lib:C_0402", "x": 153.0,
                                                    "y": 106.0, "rot": 90.0, "pads": 2}
    assert pp.pose_hash(fps) == pp.pose_hash(pp.read_footprints(_text()))
    moved = dict(fps)
    moved["R1"] = {**fps["R1"], "x": 147.1}
    assert pp.pose_hash(moved) != pp.pose_hash(fps)
    assert pp.pose_distance(fps, moved) == 0.1
    turned = dict(fps)
    turned["C1"] = {**fps["C1"], "rot": 180.0}
    assert pp.pose_distance(fps, turned) == 1.0                 # 90° counts one millimetre


def test_movable_excludes_ics_and_named_locks():
    fps = pp.read_footprints(_text())
    movable, locked = pp.movable_refs(fps, lock_min_pads=12, lock_refs=["R1"])
    assert movable == ["C1", "C2"] and locked == ["R1", "U1"]


def test_moves_are_reproducible_by_seed_and_stay_inside_the_outline():
    fps = pp.read_footprints(_text())
    movable = ["C1", "C2", "R1"]
    outline = (140.0, 95.0, 160.0, 115.0)
    a = [pp.propose(fps, movable, random.Random(7), jitter_cap_mm=1.0, grid=0.1, outline=outline)
         for _ in range(1)]
    b = [pp.propose(fps, movable, random.Random(7), jitter_cap_mm=1.0, grid=0.1, outline=outline)
         for _ in range(1)]
    assert a == b
    rng = random.Random(3)
    tags = set()
    for _ in range(60):
        tag, moves = pp.propose(fps, movable, rng, jitter_cap_mm=30.0, grid=0.1, outline=outline)
        tags.add(tag.split(":")[0])
        for r, m in moves.items():
            assert 140.0 <= m["x"] <= 160.0 and 95.0 <= m["y"] <= 115.0
            assert r in movable
        if tag.startswith("swap"):
            a_, b_ = tag[5:].split(",")
            assert fps[a_]["footprint"] == fps[b_]["footprint"]      # same-footprint only
            assert moves[a_]["x"] == fps[b_]["x"] and moves[b_]["x"] == fps[a_]["x"]
        if tag.startswith("rotate"):
            (r, m), = moves.items()
            assert fps[r]["pads"] == 2 and (m["x"], m["y"]) == (fps[r]["x"], fps[r]["y"])
    assert tags == {"jitter", "rotate", "swap"}


def test_apply_moves_changes_only_the_part_it_moves():
    text = _text()
    out = pp.apply_moves(text, {"C1": {"x": 154.2, "y": 106.0, "rot": 180.0}})
    fps = pp.read_footprints(out)
    assert (fps["C1"]["x"], fps["C1"]["rot"]) == (154.2, 180.0)
    assert fps["C2"] == pp.read_footprints(text)["C2"]
    # C1 went from 90 to 180: its two pads and its text turn by 90, where they are (#1028)
    pad1 = '(pad "1" smd rect\n\t\t\t(at 0 0'
    assert out.count(pad1) == text.count(pad1)
    assert out.count("(at 0 0 90)") == 3 and "(at 0 0 90)" not in text


def test_legality_is_measured_against_the_inputs_own_errors(monkeypatch):
    baseline = {"solder_mask_bridge": 2, "shorting_items": 1}
    monkeypatch.setattr(pp, "_drc_kinds",
                        lambda cli, pcb, rules: {"solder_mask_bridge": 2, "shorting_items": 1})
    ok, info = pp.legality(None, Path("c.kicad_pcb"), Path("i.kicad_pcb"), baseline)
    assert ok and info["added"] == {}                    # inherited errors are not the move's
    monkeypatch.setattr(pp, "_drc_kinds",
                        lambda cli, pcb, rules: {"shorting_items": 1, "courtyards_overlap": 1})
    ok, info = pp.legality(None, Path("c.kicad_pcb"), Path("i.kicad_pcb"), baseline)
    assert not ok and info["added"] == {"courtyards_overlap": 1}


def test_farthest_point_keeps_the_input_and_spreads_the_slate():
    fps0 = pp.read_footprints(_text())
    def shifted(dx):
        f = {r: dict(v) for r, v in fps0.items()}
        f["R1"]["x"] += dx
        return f
    cands = [pp.Candidate(idx=i, tag=str(i), pcb="", pose_hash=str(i)) for i in range(5)]
    fps_of = {0: fps0, 1: shifted(0.1), 2: shifted(0.2), 3: shifted(5.0), 4: shifted(2.5)}
    chosen = pp._farthest_point(cands, fps_of, 3)
    assert [c.idx for c in chosen] == [0, 3, 4]                     # input, then the far ones


def test_build_portfolio_end_to_end_with_faked_gates(tmp_path, monkeypatch):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_text())
    pcb.with_suffix(".kicad_pro").write_text("{}")
    monkeypatch.setattr(pp, "_drc_kinds", lambda cli, p, rules: {})
    grades = {}

    def fake_grade(p, spec, recipe):
        # the input grades 1.0; a candidate that moved R1 left of 146 loses 0.1
        fps = pp.read_footprints(Path(p).read_text())
        g = 1.0 if fps["R1"]["x"] >= 146.0 else 0.9
        grades[Path(p).name] = g
        return g
    monkeypatch.setattr(pp, "grade", fake_grade)
    monkeypatch.setattr(pp, "KiCadCli", object)
    res = pp.build_portfolio(pcb, {}, "r", k=4, seed=1, oversample=4, jitter_cap_mm=2.0,
                             probe=False, work_dir=tmp_path / "w")
    assert res.ok and res.candidates[0].tag == "input" and res.slate[0] == 0
    assert res.unique_poses >= 2 and len(res.slate) <= 4
    assert res.locked == ["U1"] and res.movable == ["C1", "C2", "R1"]
    for c in res.candidates:
        if c.dropped and c.dropped.startswith("grade"):
            assert c.placement_mean is not None and c.placement_mean < 1.0 - 0.02
        if c.idx in res.slate:
            assert c.legal and c.placement_mean >= 0.98
    assert (tmp_path / "w" / "portfolio.json").exists()
    again = pp.build_portfolio(pcb, {}, "r", k=4, seed=1, oversample=4, jitter_cap_mm=2.0,
                               probe=False, work_dir=tmp_path / "w2")
    assert [c.pose_hash for c in again.candidates] == [c.pose_hash for c in res.candidates]


def test_place_best_adopts_a_candidate_only_on_a_strictly_better_key(tmp_path, monkeypatch):
    from kicad_mcp.authoring.recipes import place_best as pb

    src = tmp_path / "seed.kicad_pcb"
    src.write_text("(kicad_pcb seed)")
    src.with_suffix(".kicad_pro").write_text("{}")
    best = pb.BestPlacement(pcb=src, seed=0, score=None, placement_mean=0.96, all_seed_means=[])

    def fake_portfolio(pcb, spec, recipe, **kw):
        assert kw["lock_refs"] == ["U1"]                        # the recipe's IC is locked
        c0 = pp.Candidate(idx=0, tag="input", pcb=str(pcb), pose_hash="a",
                          m5_key=[0, 4, 13, 44.06])
        win = tmp_path / "cand_01.kicad_pcb"
        win.write_text("(kicad_pcb cand1)")
        c1 = pp.Candidate(idx=1, tag="jitter:1", pcb=str(win), pose_hash="b",
                          m5_key=fake_portfolio.key, placement_mean=0.9644, moves={"C1": {}})
        wins = fake_portfolio.key < c0.m5_key
        return pp.PortfolioResult(ok=True, candidates=[c0, c1], unique_poses=2,
                                  slate=[1, 0] if wins else [0, 1], router_separated=2,
                                  best=1 if wins else 0)

    monkeypatch.setattr("kicad_mcp.authoring.pcb.placement_portfolio.build_portfolio",
                        fake_portfolio)

    class _B:
        ic_ref = "U1"

    fake_portfolio.key = [0, 1, 8, 49.83]                       # tps61235's measured win
    pb._apply_portfolio(best, {}, ["tps61235"], [_B()], out_dir=tmp_path, project_name="p",
                        k=8, seed=0)
    assert best.portfolio["adopted"] and best.portfolio["candidate"]["idx"] == 1
    assert best.pcb == tmp_path / "p_portfolio.kicad_pcb"
    assert best.pcb.read_text() == "(kicad_pcb cand1)"
    assert best.placement_mean == 0.9644

    best2 = pb.BestPlacement(pcb=src, seed=0, score=None, placement_mean=0.96, all_seed_means=[])
    fake_portfolio.key = [0, 4, 13, 44.06]                      # a tie is not a win
    pb._apply_portfolio(best2, {}, ["tps61235"], _B(), out_dir=tmp_path, project_name="q",
                        k=8, seed=0)
    assert best2.portfolio["adopted"] is False and best2.pcb == src
    assert best2.portfolio["unique_poses"] == 2 and best2.portfolio["router_separated"] == 2


def test_portfolio_ranks_an_error_free_candidate_above_one_with_errors(tmp_path, monkeypatch):
    """SR-1721: ``_rank`` orders the slate by the fab key, not the bare M5 key. A KRT
    probe's errors are mostly unmodelled hole_clearance grazes (SR-1455, SR-1720); the
    old order preferred 1 open net + 12 grazes over 3 open nets on a clean board."""
    keys = {0: [1, 12, 10, 40.0], 1: [3, 0, 12, 44.0], 2: [2, 1, 9, 30.0]}
    slate = [pp.Candidate(idx=i, tag=f"c{i}", pcb=str(tmp_path / f"c{i}.kicad_pcb"),
                          pose_hash=str(i)) for i in keys]
    monkeypatch.setattr(pp, "probe_route",
                        lambda krt, cli, pcb, base, **kw: {"m5_key": keys[int(pcb.stem[1:])]})

    class _Krt:
        def available(self):
            return True, ""
    res = pp.PortfolioResult(ok=True)
    pp._rank(res, slate, tmp_path / "in.kicad_pcb", _Krt(), None, None, 1.0)
    assert res.best == 1
    assert res.slate == [1, 0, 2]              # clean first; the two vetoed keep M5 order
