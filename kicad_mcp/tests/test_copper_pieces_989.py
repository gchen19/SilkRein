"""#989 — ``describe_net`` says how many pieces of copper a net is in, as KiCad counts them.

A wrong "one piece" reads as a finished net, so every number here is held against KiCad's
own ``unconnected_items``: on a board with a rule of its connectivity on each net, and on
real boards as they are and with tracks and vias taken away.

KiCad's demo boards are used where they are installed (Debian's ``kicad-demos``) or where
``$KICAD_DEMOS_DIR`` says; the largest committed boards always are.
"""
from __future__ import annotations

import os
import random
import re
import shutil
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.core import file_queries, ipc, net_copper, queries, sexpr
from silkrein.core.cli import KiCadCli

from tests._stock_extraction import STOCK
from tests.util import copper_cases_989 as cases

REPO = Path(__file__).resolve().parents[2]
SOLAR = REPO / "solar_charger" / "solar_charger.kicad_pcb"
DEMOS = Path(os.environ.get("KICAD_DEMOS_DIR", STOCK.parent / "demos"))
COMMITTED = [
    SOLAR,
    REPO / "logo/v6/silkrein-v6.kicad_pcb",
    REPO / "experiments/asset_tag_ble_2026-07-25/boards/tag_pcb_antenna/tag_pcb_antenna.kicad_pcb",
    REPO / "evals/fixtures/planted_defects/buck_5v_2a/project/buck_5v.kicad_pcb",
    REPO / "evals/fixtures/fab_release_seed/project/ne555_pwm.kicad_pcb",
    REPO / "evals/fixtures/planted_defects/mcu_blink_swd/project/mcu_blink.kicad_pcb",
]
#: Above this a demo board takes minutes (two do); ``KICAD_DEMOS_ALL=1`` runs them too.
BIG = 10_000_000
#: KiCad stops its list of one kind of violation here, and says nothing of the rest.
REPORT_LIMIT = 499
AT_MOST = 200

needs_kicad = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")


def _demo_boards() -> list[Path]:
    boards = sorted(DEMOS.rglob("*.kicad_pcb")) if DEMOS.is_dir() else []
    return [b for b in boards if b.stat().st_size < BIG or os.environ.get("KICAD_DEMOS_ALL")]


def _load(pcb: Path) -> net_copper.NetCopper:
    return net_copper.NetCopper(file_queries._BoardFile(pcb))


def _nets_by_id(board) -> dict[str, str]:
    out = {}
    for node in board.root:
        inside = node if sexpr.tag_of(node) == "footprint" else [node]
        out.update({file_queries._id(n): board.net_of(n) for n in inside
                    if isinstance(n, list) and sexpr.first(n, "uuid")})
    return out


def _kicads_pieces(pcb: Path, board) -> dict[str, int]:
    """Net -> pieces, by KiCad's DRC of ``pcb`` with the fills it has stored."""
    report = KiCadCli().drc(pcb, report_path=pcb.with_suffix(".drc.json"),
                            schematic_parity=False).report
    missing = report["unconnected_items"]
    assert len(missing) < REPORT_LIMIT, "KiCad's list is cut off: remove fewer tracks"
    net_of, count = _nets_by_id(board), Counter()
    for entry in missing:
        nets = {net_of.get(i["uuid"], "") for i in entry["items"]} - {""}
        if not nets:                    # KiCad gives an item with a repeated id a new one
            nets = {re.search(r"\[(.*)\]", entry["items"][0]["description"])[1]}
        assert len(nets) == 1, entry
        count[nets.pop()] += 1
    return {net: n + 1 for net, n in count.items()}


def _compare(pcb: Path) -> tuple[int, dict, dict]:
    """``(nets that agree, those that do not, those not decided)``."""
    copper = _load(pcb)
    kicad = _kicads_pieces(pcb, copper.board)
    nets = sorted({it.net for it in copper.items} - {""})
    ours = {net: copper.pieces(net) for net in nets}
    assert kicad.keys() <= ours.keys()
    undecided = {n: r["not_decided"] for n, r in ours.items() if r["count"] is None}
    # A net that is one pour and nothing else has no piece KiCad asks to connect.
    wrong = {n: (r["count"], kicad.get(n, 1)) for n, r in ours.items()
             if n not in undecided and max(r["count"], 1) != kicad.get(n, 1)}
    return len(nets) - len(wrong) - len(undecided), wrong, undecided


def _without_some_tracks(text: str, share: float) -> str:
    """The board with ``share`` of its tracks and vias gone, never more than ``AT_MOST``."""
    found, depth, start = [], 0, 0
    for m in re.finditer(r'"(?:[^"\\]|\\.)*"|[()]', text):
        if m[0] == "(":
            depth += 1
            start = m.start() if depth == 2 else start
        elif m[0] == ")":
            depth -= 1
            if depth == 1 and re.match(r"\((segment|arc|via)\b", text[start:start + 9]):
                found.append((start, m.end()))
    gone = random.Random(989).sample(found, min(AT_MOST, round(share * len(found))))
    for a, b in sorted(gone, reverse=True):
        text = text[:a] + text[b:]
    return text


# --- each rule --------------------------------------------------------------------------


@pytest.fixture(scope="module")
def sheet(tmp_path_factory) -> net_copper.NetCopper:
    return _load(cases.write(tmp_path_factory.mktemp("cases") / "cases.kicad_pcb"))


@pytest.mark.parametrize("name", cases.CASES)
def test_the_pieces_of_one_net(sheet, name):
    got = sheet.pieces(name)
    want = cases.CASES[name][1]
    assert got["count"] == want, got
    assert bool(got["not_decided"]) == (want is None)
    assert len(got["pieces"]) == (want or 0)


@needs_kicad
def test_each_rule_is_kicads(sheet):
    kicad = _kicads_pieces(sheet.board.path, sheet.board)
    assert {n: want for n, (_items, want) in cases.CASES.items() if want is not None} == {
        n: kicad.get(n, 1) for n, (_items, want) in cases.CASES.items() if want is not None}


@pytest.mark.parametrize(("name", "said"), [
    ("zone with no fill", "has no stored fill on F.Cu"),
    ("zone with no fill beside a whole track", "has no stored fill on F.Cu"),
    ("zone filled by KiCad 6", "in the form of KiCad 6"),
    ("stale: another net's track through the fill", "stored fill is stale: a track on net other"),
    ("stale: another net's pad in the fill", "stored fill is stale: a pad on net other"),
    ("stale: another net's zone across the fill", "stored fill is stale: a fill on net other"),
    ("stale: the outline was drawn smaller", "stale fill, copper outside its outline"),
    ("another net's track joins two pads", "a track on net other touches its pad"),
    ("drawing on no net may join", "copper on no net (a drawing)"),
    ("track to a pad, edge to edge", "too close to tell"),
])
def test_not_decided_says_why(sheet, name, said):
    got = sheet.pieces(name)
    assert got["count"] is None and got["pieces"] == [] and said in got["not_decided"]


def test_a_piece_names_its_pads(sheet):
    got = sheet.pieces("zone joins two tracks")
    assert got["pieces"] == [{"pads": [], "pad_count": 0, "tracks": 2, "vias": 0, "fills": 1}]
    got = sheet.pieces("track through a zone, no end in it")
    assert [p["pads"] for p in got["pieces"]][1] == [f"{cases.STRANGER}.1"]
    alone = sheet.pieces("zone island on nothing is not counted")
    assert (alone["count"], alone["fills_alone"]) == (1, 1)


def test_the_lists_are_cut_and_say_so(tmp_path, monkeypatch):
    pads = "".join(cases.pad(k * 0.9, 0, 0.5, 0.5, number=str(k)) for k in range(30))
    monkeypatch.setattr(cases, "CASES", {
        "apart": (cases.part(pads), 30),
        "whole": (cases.part(pads) + cases.track(0, 0, 26.1, 0), 1)})
    copper = _load(cases.write(tmp_path / "b.kicad_pcb"))
    apart, whole = copper.pieces("apart"), copper.pieces("whole")
    assert (apart["count"], len(apart["pieces"]), apart["pieces_not_listed"]) == (30, 20, 10)
    (piece,) = whole["pieces"]
    assert (piece["pad_count"], len(piece["pads"])) == (30, net_copper.MAX_PADS)


# --- real boards --------------------------------------------------------------------------


@needs_kicad
@pytest.mark.parametrize("share", [0.0, 0.03, 0.15])
@pytest.mark.parametrize("board", [*COMMITTED, *_demo_boards()], ids=lambda b: b.stem)
def test_the_count_is_kicads_on_a_real_board(tmp_path, board, share, record_property):
    text = board.read_bytes().decode()
    cut = _without_some_tracks(text, share)
    if share == 0.15:
        assert cut != text or "(segment" not in text
    pcb = tmp_path / "board.kicad_pcb"
    pcb.write_text(cut)
    pcb.with_suffix(".kicad_pro").write_text("{}")
    agree, wrong, undecided = _compare(pcb)
    record_property("agree / wrong / not decided", (agree, len(wrong), len(undecided)))
    print(f"{board.stem} -{share:.0%}: {agree} agree, {len(wrong)} wrong, {undecided}")
    assert wrong == {}
    assert len(undecided) <= max(6, agree // 10), undecided       # an answer, not a shrug


# --- the answer of describe_net --------------------------------------------------------------


def test_a_missing_track_shows_and_a_whole_net_is_one_piece(tmp_path):
    whole = queries.describe_net("GND", pcb_path=SOLAR)["copper_pieces"]
    assert (whole["count"], whole["not_decided"]) == (1, None)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_without_some_tracks(SOLAR.read_text(), 0.5))
    cut = queries.describe_net("VBUS", pcb_path=pcb)["copper_pieces"]
    assert cut["count"] > 1 and sum(p["pad_count"] for p in cut["pieces"]) == len(
        queries.describe_net("VBUS", pcb_path=SOLAR)["pads"])


def test_the_live_board_gives_the_files_answer(sheet, monkeypatch):
    """KiCad gives the text of the board it has open; the rest is one function. A stand-in
    for KiCad: no board is open here."""
    path = sheet.board.path
    for name in ("zone in two islands does not", "zone with no fill"):
        net = SimpleNamespace(name=name)
        live = SimpleNamespace(get_nets=lambda net=net: [net], get_footprints=list,
                               get_items_by_net=lambda _n: [], get_as_string=path.read_text)
        monkeypatch.setattr(ipc, "_connect_board", lambda live=live: (live, None))
        from_kicad = queries.describe_net(name)
        from_file = queries.describe_net(name, pcb_path=path)
        assert (from_kicad["source"], from_file["source"]) == ("live", "file")
        assert from_kicad["copper_pieces"] == from_file["copper_pieces"]


@pytest.mark.parametrize("text", ["(kicad_pcb (version 5))", "", "(kicad_pcb (via (at 1"])
def test_a_live_board_that_cannot_be_read_is_not_decided(monkeypatch, text):
    live = SimpleNamespace(get_nets=lambda: [SimpleNamespace(name="A")], get_footprints=list,
                           get_items_by_net=lambda _n: [], get_as_string=lambda: text)
    monkeypatch.setattr(ipc, "_connect_board", lambda: (live, None))
    got = queries.describe_net("A")
    assert got["ok"] and got["copper_pieces"]["count"] is None
    assert got["copper_pieces"]["not_decided"]
