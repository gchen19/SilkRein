"""SR-2542 — the planted-defect set for the PCB judge is what its manifest says it is.

Each variant must differ from its clean base board in the planted defect and in nothing else,
or a judge's "the defect side is worse" could be a reaction to something nobody recorded. The
variants are rebuilt here from the committed base boards and the committed manifest (pure text
ops, no KiCad) and diffed node by node against the base; the manifest's DRC ground truth is
re-measured with kicad-cli where it is installed.
"""

import hashlib
import importlib.util
import json
import re
import shutil
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
EXP = REPO / "experiments/judge_planted_defects_2542"


def _load(name):
    sys.path.insert(0, str(EXP))
    spec = importlib.util.spec_from_file_location(name, EXP / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


P = _load("pcbtext")
X = _load("planted")
MAN = json.loads((EXP / "manifest.json").read_text())
CASES = [(b, v["id"]) for b, d in sorted(MAN["boards"].items()) for v in d["variants"]]
_BASE = {}


def base(board):
    if board not in _BASE:
        text = (REPO / MAN["boards"][board]["source"]).read_text()
        _BASE[board] = (text, P.load(text))
    return _BASE[board]


def variant(board, vid):
    return next(v for v in MAN["boards"][board]["variants"] if v["id"] == vid)


def _net(node):
    m = re.search(r'\n\t\t\(net "([^"]*)"\)', node)
    return m.group(1) if m else None


def _tag(node):
    return re.match(r"\((\w+)", node).group(1)


# --------------------------------------------------------------------------- the text model
def test_rotation_matches_kicad():
    # KiCad: y down, a positive angle turns counter-clockwise on screen, so +x goes to -y.
    assert P.rot(1, 0, 90) == pytest.approx((0, -1))
    assert P.rot(0, 1, 90) == pytest.approx((1, 0))
    assert P.rot(1, 2, 180) == pytest.approx((-1, -2))


def test_clearance_geometry():
    assert P.seg_seg((0, 0), (2, 0), (1, -1), (1, 1)) == 0.0  # crossing
    assert P.seg_seg((0, 0), (2, 0), (0, 1), (2, 1)) == pytest.approx(1.0)
    sq = P.Shape("A", ("F.Cu",), (0, 0), (0, 0), 0.0, ((-1, -1), (1, -1), (1, 1), (-1, 1)))
    assert sq.dist((2, 0), (3, 0), 0.25) == pytest.approx(0.75)
    assert sq.dist((0, 0), (0.5, 0), 0.1) < 0  # inside the pad
    assert not sq.on("B.Cu") and sq.on("F.Cu")


@pytest.mark.parametrize("board", sorted(MAN["boards"]))
def test_base_is_read_whole_and_no_op_is_identity(board):
    text, b = base(board)
    assert hashlib.sha256(text.encode()).hexdigest() == MAN["boards"][board]["sha256"]
    assert P.apply_ops(b, [], "x") == text
    assert b.copper == MAN["boards"][board]["copper_layers"]
    # the pad transform is right when tracks end on pads: most routed pads have a
    # track end or a via on their centre
    ends = {(s.net, round(e[0], 3), round(e[1], 3)) for s in b.segs for e in (s.a, s.b)}
    ends |= {(v.net, round(v.at[0], 3), round(v.at[1], 3)) for v in b.vias}
    pads = [
        (p.net, *(round(x, 3) for x in f.pad_xy(p)))
        for f in b.fps
        for p in f.pads
        if p.net and p.copper
    ]
    assert sum(p in ends for p in pads) / len(pads) > 0.9


def test_numeric_net_format_is_refused():
    text, _ = base("afe4ch")
    old = text.replace('(net "GND")', "(net 3)", 1)
    with pytest.raises(ValueError, match="numeric-net"):
        P.load(old)


def test_bases_are_fab_clean_in_the_manifest():
    assert set(MAN["boards"]) == set(X.BASES)
    for b, d in MAN["boards"].items():
        assert (d["drc"]["drc_errors"], d["drc"]["unconnected"]) == (0, 0), b
        assert d["source"] == X.BASES[b]
    assert len(MAN["boards"]["daq_node"]["copper_layers"]) == 4


# ------------------------------------------------------------ one defect, nothing else
def _check_open_net(b, v, t, d, out, removed, added, changed):
    assert not added and not changed
    want = [x for x in b.segs + b.vias if x.net == t["net"]]
    assert sorted(x.uuid for x in removed) == sorted(x.uuid for x in want)
    assert len(want) == t["segments_deleted"] + t["vias_deleted"] > 0


def _check_decap_far(b, v, t, d, out, removed, added, changed):
    defect = v["defect"]
    f = b.fp(t["part"])
    assert not removed and list(changed) == [f]
    before, after = changed[f]
    assert (
        len(before) == len(after) == 1
        and before[0].startswith("(at ")
        and after[0].startswith("(at ")
    )
    nets = {p.net for p in f.pads if p.net}
    assert all(_tag(n) in ("segment", "via") and _net(n) in nets for n in added)
    assert sum(_tag(n) == "via" for n in added) == t.get("vias_added", 0)
    if defect == "decap_far_open":
        assert not added
    moved = next(g for g in P.load(out).fps if g.ref == f.ref)
    assert moved.rot == f.rot and moved.at != f.at
    if defect in ("decap_far", "decap_far_open"):
        ic = b.fp(t["ic"])
        pin = ic.pad_xy(next(p for p in ic.pads if p.name == t["supply_pin"]))
        assert X._d(moved.at, pin) == pytest.approx(t["distance_mm_after"], abs=0.02)
        assert X._d(f.at, pin) == pytest.approx(t["distance_mm_before"], abs=0.02)
        assert t["distance_mm_after"] == pytest.approx(
            float(v["magnitude"].removesuffix("mm")), abs=0.05
        )
    if defect == "connector_inboard":
        x0, y0, x1, y1 = b.outline
        gap = min(
            min(q[0] - x0, x1 - q[0], q[1] - y0, y1 - q[1])
            for q in (moved.pad_xy(p) for p in moved.pads)
        )
        assert (
            gap == pytest.approx(t["edge_gap_mm_after"], abs=0.02)
            and gap >= 6.0 > t["edge_gap_mm_before"]
        )


def _check_gnd_pour_removed(b, v, t, d, out, removed, added, changed):
    assert not added and not changed
    assert (
        all(isinstance(x, P.Zone) and "GND" in x.net for x in removed)
        and len(removed) == t["zones_deleted"]
    )
    assert not [z for z in P.load(out).zones if z.net and "GND" in z.net]


def _check_gnd_cut_usb(b, v, t, d, out, removed, added, changed):
    assert not removed and not changed and len(added) == 1
    z = [z for z in P.load(out).zones if z.keepout]
    assert len(z) == 1 and z[0].layers == (t["cut_layer"],) and z[0].net is None
    assert "(copperpour not_allowed)" in added[0] and "(tracks allowed)" in added[0]


def _check_power_narrowed(b, v, t, d, out, removed, added, changed):
    assert not removed and not added and len(changed) == t["segments"]
    for s, (before, after) in changed.items():
        assert isinstance(s, P.Seg) and s.net in t["nets"] and s.w in t["width_mm_before"]
        assert len(before) == len(after) == 1 and before[0].startswith("(width ")
        assert after[0] == f"(width {P.fmt(t['width_mm_after'])})"


def _check_ortho_jogs(b, v, t, d, out, removed, added, changed):
    assert (
        not changed and len(removed) == t["segments_converted"] and len(added) == 2 * len(removed)
    )
    assert all(isinstance(s, P.Seg) and s.diagonal and s.net in t["nets"] for s in removed)
    new = [s for s in P.load(out).segs if s.uuid in d["added"]]
    assert len(new) == len(added) and not any(s.diagonal for s in new)
    assert sum(s.length for s in removed) == pytest.approx(t["diagonal_mm_converted"], abs=0.02)
    ends = lambda segs: sorted((s.net, s.layer, s.w, *e) for s in segs for e in (s.a, s.b))  # noqa: E731
    odd = lambda segs: sorted(k for k in set(ends(segs)) if ends(segs).count(k) % 2)  # noqa: E731
    assert odd(new) == odd(removed), (
        "an orthogonal jog does not join the ends of the diagonal it replaced"
    )


def _check_extra_vias(b, v, t, d, out, removed, added, changed):
    defect = v["defect"]
    assert not changed and all(isinstance(s, P.Seg) and s.net in t["nets"] for s in removed)
    assert all(_net(n) in t["nets"] for n in added)
    assert sum(_tag(n) == "via" for n in added) == t["vias_added"]
    new = [s for s in P.load(out).segs if s.uuid in d["added"]]
    assert sum(s.length for s in new) == pytest.approx(sum(s.length for s in removed), abs=0.01)
    if defect == "signal_on_plane":
        on_plane = [s for s in new if s.layer == t["plane_layer"]]
        assert len(on_plane) == len(removed) == len(t["nets"])
        assert sum(s.length for s in on_plane) == pytest.approx(t["track_mm_on_plane"], abs=0.02)
        assert not [s for s in b.segs if s.layer == t["plane_layer"]], (
            "the base already had tracks on the plane"
        )
    else:
        assert int(v["magnitude"]) == t["vias_added"]
        assert {s.layer for s in new} <= {b.copper[0], b.copper[-1]}


CHECKS = {
    "open_net": _check_open_net,
    "decap_far": _check_decap_far,
    "decap_far_open": _check_decap_far,
    "xtal_far": _check_decap_far,
    "connector_inboard": _check_decap_far,
    "gnd_pour_removed": _check_gnd_pour_removed,
    "gnd_cut_usb": _check_gnd_cut_usb,
    "power_narrowed": _check_power_narrowed,
    "ortho_jogs": _check_ortho_jogs,
    "extra_vias": _check_extra_vias,
    "signal_on_plane": _check_extra_vias,
}


@pytest.mark.parametrize("board,vid", CASES)
def test_variant_is_reproducible_and_differs_only_in_its_defect(board, vid):
    text, b = base(board)
    v = variant(board, vid)
    out = X.variant_text(MAN, board, vid)
    assert hashlib.sha256(out.encode()).hexdigest() == v["sha256"], (
        "generator no longer reproduces the manifest"
    )
    P.load(out)  # still a board
    d = P.node_diff(text, out)
    by = {x.uuid: x for x in b.segs + b.vias + b.fps + b.zones}
    removed = [by[u] for u in d["removed"]]
    added = list(d["added"].values())
    changed = {by[u]: lines for u, lines in d["changed"].items()}
    assert len(removed) == len(d["removed"]) and len(changed) == len(d["changed"]), (
        "an unmodelled node was touched"
    )
    assert v["defect"] in CHECKS, f"no diff contract for defect class {v['defect']!r}"
    CHECKS[v["defect"]](b, v, v["truth"], d, out, removed, added, changed)


def test_every_class_is_planted_or_explained():
    for b, d in MAN["boards"].items():
        got = {(v["defect"], v["magnitude"]) for v in d["variants"]}
        skipped = {(s["defect"], s["magnitude"]) for s in d["skipped"]}
        assert got | skipped == {(x, m) for x, m, _ in X.DEFECTS}, b
        assert not got & skipped
        for v in d["variants"]:
            assert v["priority"] in (1, 2, 3) and v["criterion"] == X.CRITERION[v["defect"]]
            assert v["connectivity_confound"] == bool(
                v["drc"]["drc_errors"] + v["drc"]["unconnected"]
            )
    daq = {v["defect"] for v in MAN["boards"]["daq_node"]["variants"]}
    assert "signal_on_plane" in daq, (
        "the 4-layer plane defect is part of the set even though today's stimulus hides it"
    )


def test_subset_selects_variants_of_the_manifest():
    import argparse

    sub = json.loads((EXP / "subset_stack.json").read_text())
    a = argparse.Namespace(subset=str(EXP / "subset_stack.json"), boards=list(X.BASES))
    jobs = X._jobs(a, MAN)
    assert jobs == [
        (b, v) for b in X.BASES if b in sub for v in ["clean", *_in_manifest_order(b, sub[b])]
    ]
    a.subset = None
    assert len(X._jobs(a, MAN)) == len(CASES) + len(X.BASES)


def _in_manifest_order(board, ids):
    return [v["id"] for v in MAN["boards"][board]["variants"] if v["id"] in ids]


# ------------------------------------------------------------ ground truth re-measured
@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not installed")
@pytest.mark.parametrize(
    "board,vid",
    [
        ("afe4ch", "clean"),
        ("afe4ch", "open_net__short"),
        ("rp2040_min", "power_narrowed__one_net"),
        ("daq_node", "signal_on_plane__4_tracks"),
    ],
)
def test_manifest_drc_matches_a_remeasure(board, vid, tmp_path):
    d = MAN["boards"][board]
    want = d["drc"] if vid == "clean" else variant(board, vid)["drc"]
    pro = (REPO / d["source"]).with_suffix(".kicad_pro")
    got = X.measure(X.variant_text(MAN, board, vid), board, pro, tmp_path)
    assert (got["drc_errors"], got["unconnected"]) == (want["drc_errors"], want["unconnected"])


# --------------------------------------------------------------------------- the report
def test_report_table_counts_clean_tie_defect():
    res = {
        "rows": [
            {
                "board": "b",
                "pair": "p1",
                "id": "open_net__long",
                "defect": "open_net",
                "magnitude": "long",
                "priority": 1,
                "drc_errors": 0,
                "unconnected": 2,
                "panel": "clean",
                "per_judge": {"j1": "clean", "j2": "TIE", "j3": "clean"},
                "ballots": {"j1": "CC", "j2": "CD", "j3": "CC"},
                "ballots_naming_defect": 4,
                "ballots_total": 6,
                "categories": {"detected": 4, "clean_other_reason": 1, "defect_other_reason": 1},
            },
            {
                "board": "b",
                "pair": "p2",
                "id": "open_net__short",
                "defect": "open_net",
                "magnitude": "short",
                "priority": 1,
                "drc_errors": 0,
                "unconnected": 1,
                "panel": "TIE",
                "per_judge": {"j1": "TIE", "j2": "TIE", "j3": "defect"},
                "ballots": {"j1": "TT", "j2": "CD", "j3": "DD"},
                "ballots_naming_defect": 0,
                "ballots_total": 6,
                "categories": {
                    "clean_other_reason": 1,
                    "seen_not_penalised": 2,
                    "defect_other_reason": 3,
                },
            },
        ],
        "controls": [
            {
                "board": "b",
                "pair": "p3",
                "fixture": "x",
                "side": "clean",
                "panel": "TIE",
                "per_judge": {"j1": "TIE", "j2": "LEFT", "j3": "TIE"},
                "per_judge_ballots": {"j1": "TT", "j2": "LL", "j3": "TR"},
            }
        ],
    }
    md = X.render_md(res, MAN)
    assert "| open_net | 1 | 2 | 1 | 1 | 0 | 6 | 2 | 4 | 4/12 | 2 | 2 | 0 |" in md
    assert (
        "controls: 1 pixel-identical pairs; panel false preferences 0; "
        "per judge (both orders agreeing on a side) j1 0, j2 1, j3 0" in md
    )
    assert "single ballots off TIE 3 of 6" in md


def test_keyword_rule_reads_a_reason():
    assert X.names_defect("decap_far", "RIGHT moves decoupling cap C10 far from the ADS1115")
    assert not X.names_defect("decap_far", "Both layouts are identical in placement and routing")
    assert X.names_defect("extra_vias", "a chain of a dozen unnecessary vias")
    assert X.names_defect("connector_inboard", "LEFT has J1 pulled in from the board edge")
    assert not X.names_defect("power_narrowed", "RIGHT adds an extra via")


@pytest.mark.parametrize(
    "run,pairs,controls,per_pair",
    [
        ("panel3_old", 47, 12, 6),
        ("stack_v1", 13, 8, 6),
        # SR-2559: the two denser layouts on the 4-layer subset, and Opus alone with --tiles
        ("stack_v2a", 9, 4, 6),
        ("stack_v2b", 9, 4, 6),
        ("stack_v1_tiles_opus", 6, 0, 2),
    ],
)
def test_committed_ballots_reproduce_the_committed_table(
    run, pairs, controls, per_pair, tmp_path, capsys
):
    """Every judged run's ballots are in git; the RESULTS tables are what they tabulate to."""
    out = tmp_path / "detection.json"
    d = EXP / "judging" / run
    rc = X.main(["report", "--out", str(tmp_path), "--ballots", str(d), "--json", str(out)])
    capsys.readouterr()
    got, want = json.loads(out.read_text()), json.loads((d / "detection.json").read_text())
    assert got == want
    assert rc == (1 if [c for c in got["controls"] if c["panel"] != "TIE"] else 0)
    assert len(got["rows"]) == pairs and len(got["controls"]) == controls
    assert all(r["ballots_total"] == per_pair for r in got["rows"])
    kinds = {
        k
        for f in d.glob("*/*/batch1/api_run.json")
        for r in json.loads(f.read_text())["runs"]
        for k in r.get("stimulus_kind", {}).values()
    }
    want_kind = {"stack_v2a": "pcb_stack_v2a", "stack_v2b": "pcb_stack_v2b"}.get(
        run, "pcb_stack_v1"
    )
    assert kinds <= {want_kind}, "ballots of two stimulus kinds in one run directory"


def test_the_2559_subset_runs_judged_the_same_pairs_on_the_same_sides():
    """v1, v2a and v2b are compared pair by pair: one sealed key, three layouts."""
    keys = [
        json.loads((EXP / "judging" / run / "daq_node" / "key.json").read_text())
        for run in ("stack_v1", "stack_v2a", "stack_v2b")
    ]
    assert keys[0] == keys[1] == keys[2]
    tiles = json.loads((EXP / "judging/stack_v1_tiles_opus/daq_node/key.json").read_text())
    assert all(keys[0][p] == k and not k["control"] for p, k in tiles.items()) and len(tiles) == 6


def test_the_2803_tiles_run_tabulates_to_its_table_and_holds_its_rule(tmp_path, capsys):
    """SR-2803: the 13 stack-judged pairs under --tiles, controls included. The committed ballots
    tabulate to the committed table, on the v1 run's sealed sides, and the four pre-registered
    conditions read off them as RESULTS_TILES_CONTROLS_2803.md says they do."""
    d = EXP / "judging" / "stack_v1_tiles"
    out = tmp_path / "detection.json"
    rc = X.main(["report", "--out", str(tmp_path), "--ballots", str(d), "--json", str(out)])
    capsys.readouterr()
    got = json.loads(out.read_text())
    assert got == json.loads((d / "detection.json").read_text())
    for board in ("daq_node", "rp2040_min"):
        key = json.loads((d / board / "key.json").read_text())
        assert key == json.loads((EXP / "judging/stack_v1" / board / "key.json").read_text())
    runs = [r for f in d.glob("*/*/batch1/api_run.json") for r in json.loads(f.read_text())["runs"]]
    assert all(r["tiles"] and r["stimulus_kind"] == {"pcb": "pcb_stack_v1"} for r in runs)
    # the 12 Opus ballots of SR-2559 were reused, not re-bought
    for run, judge in (("std", "j1"), ("mir", "j1_mirrored")):
        old = json.loads(
            (EXP / f"judging/stack_v1_tiles_opus/daq_node/{run}/batch1/{judge}.json").read_text()
        )
        new = json.loads((d / f"daq_node/{run}/batch1/{judge}.json").read_text())
        assert len(old) == 6 and all(new[p] == v for p, v in old.items())

    daq = [r for r in got["rows"] if r["board"] == "daq_node"]
    rp = [r for r in got["rows"] if r["board"] == "rp2040_min"]
    assert len(daq) == 9 and all(r["ballots_total"] == 6 for r in daq)
    assert len(rp) == 4 and all(r["ballots_total"] == 4 for r in rp)  # Opus + Sonnet only
    inner = {"gnd_pour_removed", "gnd_cut_usb", "signal_on_plane"}
    # condition 1: controls
    assert rc == 0 and len(got["controls"]) == 8
    assert all(set(b) <= {"T"} for c in got["controls"] for b in c["per_judge_ballots"].values())
    # condition 2: no panel verdict prefers a defect
    assert all(r["panel"] != "defect" for r in got["rows"])
    # conditions 3 and 4: the inner-layer guard and the outer-layer count on the 4-layer board
    assert sum(r["ballots_naming_defect"] for r in daq if r["defect"] in inner) == 18
    assert sum(r["ballots_naming_defect"] for r in daq if r["defect"] not in inner) == 24
    assert sum(r["panel"] == "clean" for r in daq if r["defect"] not in inner) == 3


def test_compare_runs_prints_both_runs_per_judge(capsys):
    spec = importlib.util.spec_from_file_location("compare_runs", EXP / "compare_runs.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    assert mod.main([str(EXP / "judging/stack_v1"), str(EXP / "judging/stack_v1_tiles")]) == 0
    text = capsys.readouterr().out
    assert "| stack_v1 | daq_node, outer layer | 4/12 / 1/12 / 2/12 | 7/36 | 0 / 6 / 0 |" in text
    assert (
        "| stack_v1_tiles | daq_node, outer layer | 10/12 / 7/12 / 7/12 | 24/36 | 3 / 3 / 0 |"
        in text
    )
    assert (
        "| stack_v1_tiles | daq_node, inner layer | 6/6 / 6/6 / 6/6 | 18/18 | 3 / 0 / 0 |" in text
    )
    assert "| stack_v1_tiles | rp2040_min, outer layer | 6/8 / 5/8 / - | 11/16 |" in text


# ------------------------------------------------------------ SR-3031: the other 34 pairs
@pytest.mark.parametrize(
    "run,boards,pairs,controls,tiles",
    [
        ("stack_v1_rest", ("afe4ch", "rp2040_min"), 26, 4, False),
        ("stack_v1_tiles_rest", ("daq_node",), 8, 2, True),
    ],
)
def test_the_3031_runs_judge_the_rest_of_the_set(
    run, boards, pairs, controls, tiles, tmp_path, capsys
):
    """SR-3031: every variant the 13-pair subset left out, two-layer boards on the plain stack and
    daq_node under --tiles. The committed ballots tabulate to the committed table, each run is
    one stimulus, and no panel verdict or control prefers a side it should not."""
    rest = json.loads((EXP / "subset_rest_3031.json").read_text())
    held = json.loads((EXP / "subset_stack.json").read_text())
    for b, d in MAN["boards"].items():
        assert sorted(rest[b] + held.get(b, [])) == sorted(v["id"] for v in d["variants"])
    d = EXP / "judging" / run
    out = tmp_path / "detection.json"
    rc = X.main(["report", "--out", str(tmp_path), "--ballots", str(d), "--json", str(out)])
    capsys.readouterr()
    got = json.loads(out.read_text())
    assert got == json.loads((d / "detection.json").read_text())
    assert rc == 0 and len(got["rows"]) == pairs and len(got["controls"]) == controls
    assert {r["board"] for r in got["rows"]} == set(boards)
    for b in boards:
        assert sorted(r["id"] for r in got["rows"] if r["board"] == b) == sorted(rest[b])
    # three judges in both orders on every planted pair: the scope cut reached no planted pair
    assert all(r["ballots_total"] == 6 for r in got["rows"])
    assert all(r["panel"] != "defect" for r in got["rows"])
    assert all(c["panel"] == "TIE" for c in got["controls"])
    assert not any(v != "TIE" for c in got["controls"] for v in c["per_judge"].values())
    runs = [r for f in d.glob("*/*/batch1/api_run.json") for r in json.loads(f.read_text())["runs"]]
    assert runs and all(r["tiles"] is tiles for r in runs)
    assert all(
        r["stimulus_kind"] == {"pcb": "pcb_stack_v1"} and r["effort"] == "high" for r in runs
    )
    spent = sum(
        b["usd"]
        for f in d.glob("*/*/batch1/api_run.json")
        for b in json.loads(f.read_text())["ballots"]
    )
    assert spent == pytest.approx(
        {"stack_v1_rest": 4.6511, "stack_v1_tiles_rest": 4.4133}[run], abs=5e-4
    )


def test_table_3031_covers_all_47_pairs_in_separate_columns(capsys):
    """Every pair has a verdict on the stimulus recommended for its layer count (plain stack on
    2 layers, tiles on 4); the columns are separate and the guard reading is the committed one."""
    mod = _load("table_3031")
    rows, _ = mod.load()
    assert len(rows["old 3-panel"]) == 47
    assert len(rows["v1 stack"]) == 39 and len(rows["stack + tiles"]) == 21
    for b, vid in rows["old 3-panel"]:
        assert (b, vid) in rows[mod.GUARD_COL[mod.LAYERS[b]]], (
            f"{b}/{vid} has no guard-stimulus verdict"
        )
    text = mod.render()
    assert text == (EXP / "judging/table_3031.md").read_text()
    old_2l, stack_2l = (
        "| 30 | 16 / 14 / 0 | 23 / 7 / 0 | 116/180 ",
        "| 30 | 16 / 14 / 0 | 23 / 7 / 0 | 113/180 |",
    )
    assert f"| ALL |  | 2 {old_2l}{stack_2l}" in text
    assert "| 17 | 11 / 6 / 0 | 16 / 1 / 0 | 79/102 |" in text
    assert "UNSAFE" not in text
    assert text.count("**caught**") == 7 and text.count("**partly**") == 4
    # a pair without the three-judge panel is never counted as a panel verdict
    assert (
        "| open_net | long | 1 | rp2040_min (2L) | tie Ctt 4/6 | tie Ctt 4/6 | no panel CC- 4/4 |"
        in text
    )


def test_buy_3031_never_lets_a_run_exceed_what_is_left(tmp_path, monkeypatch):
    """The cap is enforced by --max-usd = what is left (halved for two orders), rounded down."""
    mod = _load("buy_3031")
    out = tmp_path
    batch = out / "pairs" / "afe4ch" / "batch1"
    batch.mkdir(parents=True)
    (batch / "manifest.json").write_text(json.dumps({"b1_pair_01": "pcb", "b1_pair_02": "pcb"}))
    for n in ("b1_pair_01.png", "b1_pair_01_m.png", "b1_pair_02.png", "b1_pair_02_m.png"):
        (batch / n).write_bytes(b"")
    run_dir = out / "judging" / "afe4ch" / "std" / "batch1"
    run_dir.mkdir(parents=True)
    (run_dir / "api_run.json").write_text(json.dumps({"ballots": [{"usd": 9.0}, {"usd": 0.173}]}))
    calls = []

    class P:
        def __init__(self, cmd):
            calls.append(cmd)

        def wait(self):
            return 0

    monkeypatch.setattr(mod.subprocess, "Popen", P)
    assert mod.main([str(out), "afe4ch", "both", "fable", "--pairs", "b1_pair_02"]) == 0
    assert [c[c.index("--max-usd") + 1] for c in calls] == [
        "0.16",
        "0.16",
    ]  # (9.50 - 9.173) / 2, floored
    assert [c[c.index("--judges") + 1] for c in calls] == [
        "j3=claude-fable-5-1",
        "j3_mirrored=claude-fable-5-1",
    ]
    slice_manifest = json.loads((Path(calls[0][2]) / "manifest.json").read_text())
    assert slice_manifest == {"b1_pair_02": "pcb"}
    (run_dir / "api_state.json").write_text("{}")  # a submitted batch whose cost is not known yet
    with pytest.raises(SystemExit):
        mod.main([str(out), "afe4ch", "std", "fable"])
