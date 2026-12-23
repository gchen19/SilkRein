"""#658 — the ``pcbench-4l`` corpus and the BGA boards of ``router_bench``.

No network, no KiCad, no router: the committed manifest is what the written rule
picks from the committed facts, its boards are found by their bench names, and a
converted board's zones get ids KiCad's filler can order.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "scripts"))

import router_bench  # noqa: E402
import router_bench_corpus as corpus  # noqa: E402

RECORD = HERE.parents[1] / "design/router_bench/2026-12-23-658-four-layer-corpus"
ML = corpus.CORPORA[corpus.FOUR_LAYER]
NIL = "00000000-0000-0000-0000-000000000000"


@pytest.fixture(scope="module")
def manifest() -> dict:
    return corpus.load_manifest(ML.manifest)


@pytest.fixture(scope="module")
def picker():
    spec = importlib.util.spec_from_file_location("select_boards_658", RECORD / "select_boards.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture(scope="module")
def facts() -> list[dict]:
    return [json.loads(ln) for ln in (RECORD / "facts.jsonl").read_text().splitlines()]


def test_the_manifest_is_what_the_rule_picks(manifest, picker, facts):
    picked, _ = picker.select(facts)
    assert [(b["id"], b["tier"], b["sha256"]) for b in manifest["boards"]] == [
        (p["pcbench"], p["tier"], p["sha256"]) for p in picked]
    assert manifest["pcbench_commit"] == corpus.PCBENCH_COMMIT


def test_every_board_shows_what_d3_cannot(manifest, facts):
    fact = {f["pcbench"]: f for f in facts}
    assert [b["tier"] for b in manifest["boards"]] == ["A"] * 5 + ["B"] * 5 + ["C"] * 5
    for b in manifest["boards"]:
        f = fact[b["pcbench"]]
        assert b["layers"] >= 4 and f["inner_pours"] > 0 and b["min_pitch_mm"] <= 0.65
        assert f["human_unconnected"] == 0


def test_no_board_content_is_committed():
    """Boards keep their upstream licenses, so only facts about them may be here."""
    for path in (ML.manifest, *RECORD.glob("*")):
        if path.is_file():
            assert path.suffix != ".kicad_pcb"
            assert "(kicad_pcb" not in path.read_text(), path.name


def test_bench_names_and_entries_go_by_prefix(manifest):
    names = corpus.bench_names(ML)
    assert len(names) == 15 and all(n.startswith("ml:") for n in names)
    assert corpus.corpus_of(names[0]) is ML
    assert corpus.corpus_of("d3:0001_x").name == corpus.CORPUS
    assert corpus.corpus_of("solar_charger") is None
    assert corpus.board_entry(manifest, names[3]) == manifest["boards"][3]
    assert corpus.bench_names(ML, "c") == names[10:]
    with pytest.raises(ValueError, match="unknown subset"):
        corpus.bench_names(ML, "pr50")          # a D3 subset
    with pytest.raises(KeyError):
        corpus.resolve_board("solar_charger")


def test_the_two_corpora_do_not_share_a_cache(tmp_path):
    dirs = {corpus.converted_dir("x", tmp_path, c) for c in corpus.CORPORA.values()}
    assert len(dirs) == len(corpus.CORPORA)


def _zone(uid: str, net: str) -> str:
    return (f'\t(zone\n\t\t(net 1)\n\t\t(net_name "{net}")\n\t\t(layer "F.Cu")\n'
            f'\t\t(uuid "{uid}")\n\t\t(hatch edge 0.5)\n\t)\n')


def test_zones_without_an_id_get_one_each():
    kept = "11111111-2222-3333-4444-555555555555"
    fp = f'\t(footprint "a:b"\n\t\t(uuid "{NIL}")\n\t)\n'
    text = "(kicad_pcb\n" + fp + _zone(NIL, "A") + _zone(kept, "B") + _zone(NIL, "C") + ")\n"
    got = corpus.unique_zone_ids(text, "seed")
    ids = re.findall(r'\(uuid "([^"]+)"\)', got)
    assert ids[0] == NIL and ids[2] == kept      # a footprint and a real id are left alone
    assert len(set(ids)) == 4
    assert got == corpus.unique_zone_ids(text, "seed")      # the same board every time
    assert re.sub(r'\(uuid "[^"]+"\)', "", got) == re.sub(r'\(uuid "[^"]+"\)', "", text)


def test_the_bga_fixtures_are_boards_by_name():
    assert set(router_bench.SPEC_BOARDS) == {
        "bga100_stm32f103", "bga216_stm32f429_sdram", "ufbga81_stm32u073_hdi"}
    assert all(p.is_file() for p in router_bench.SPEC_BOARDS.values())


def test_the_tool_arm_calls_the_mcp_tool(tmp_path, monkeypatch):
    """What an agent gets. ``verify`` stays at the tool's default: its repairs run only
    with it on. A board the tool wrote is graded even when the tool says not ok."""
    from silkrein.server.tools import routing
    seen = {}

    def fake(pcb_path, **kw):
        seen.update(kw, pcb_path=pcb_path)
        Path(kw["out_pcb"]).write_text("(kicad_pcb)")
        return {"ok": False, "reason": "added a violation",
                "plane_layers": {"signal_segments_on_plane_layers": 4}}

    monkeypatch.setattr(routing, "autoroute", fake)
    arms = router_bench.engine_table(argparse.Namespace(timeout=77.0, fr_jar=None, krt_dir=None))
    pre, routed = tmp_path / "pre.kicad_pcb", tmp_path / "r.kicad_pcb"
    row = arms["tool:trouting"](pre, routed, {"route_nets": None})
    assert (row["ok"], row["tool_ok"], row["reason"]) == (True, False, "added a violation")
    assert row["signal_segments_on_plane_layers"] == 4
    assert re.match(r"tool trouting: trouting \S+", row["engine_version"])
    assert seen == {"pcb_path": str(pre), "out_pcb": str(routed), "engine": "trouting",
                    "timeout_s": 77.0, "route_nets": None, "placement_preflight": "warn"}


def test_a_refused_call_does_not_return_an_older_board(tmp_path, monkeypatch):
    from silkrein.server.tools import routing
    monkeypatch.setattr(routing, "autoroute",
                        lambda pcb_path, **kw: {"ok": False, "stage": "unavailable"})
    routed = tmp_path / "r.kicad_pcb"
    routed.write_text("(kicad_pcb from an earlier run)")
    row = router_bench.route_tool(tmp_path / "pre.kicad_pcb", routed, {"route_nets": None},
                                  1.0, engine="krt")
    assert not row["ok"] and not routed.exists()


@pytest.mark.parametrize(("engine", "routers"), [
    ("freerouting", ("freerouting", "krt")), ("krt", ("krt",)), ("krt_guarded", ("krt",)),
    ("krt_then_fr", ("krt", "freerouting")), ("trouting_then_krt", ("trouting", "krt")),
    ("trouting", ("trouting",)), ("best", ("freerouting", "krt", "trouting"))])
def test_a_tool_row_names_the_routers_it_ran(engine, routers):
    assert router_bench.tool_routers(engine) == routers


def test_the_failure_census_reads_the_filled_baseline(tmp_path):
    import route_failure_census
    (tmp_path / "pre.drc.json").touch()
    assert route_failure_census.pre_report(tmp_path).name == "pre.drc.json"
    (tmp_path / "pre.filled.drc.json").touch()
    assert route_failure_census.pre_report(tmp_path).name == "pre.filled.drc.json"


def test_every_engine_the_tool_takes_is_an_arm():
    from silkrein.route.autorouter.engines import known_engines
    arms = router_bench.engine_table(argparse.Namespace(timeout=1.0, fr_jar=None, krt_dir=None))
    assert {f"tool:{e}" for e in known_engines()} <= set(arms)
    from silkrein.route.autorouter.base import get_backend
    assert all(r == "krt" or get_backend(r) for e in known_engines()
               for r in router_bench.tool_routers(e))


def test_an_engine_name_nobody_knows_is_refused_before_a_build(tmp_path, capsys):
    assert router_bench.main(["run", "solar_charger", "--engines", "tool:nope", "--out",
                              str(tmp_path / "r.jsonl"), "--work", str(tmp_path / "w")]) == 2
    assert "tool:nope" in capsys.readouterr().err


@pytest.mark.parametrize(("arm", "uses"), [
    ("fr", True), ("fr_jar", True), ("krt_then_fr", True), ("tool:freerouting", True),
    ("tool:best", True), ("tool:trouting_then_fr", True), ("gridless_then_fr", True),
    ("krt_pin", False), ("tool:krt", False), ("ext:trouting", False),
    ("tool:trouting_then_krt", False)])
def test_the_one_freerouting_at_a_time_rule_knows_every_arm(arm, uses):
    assert router_bench.runs_freerouting(arm) is uses


def test_an_error_the_routing_cured_does_not_hide_one_it_made():
    base = {"drc_errors": 4, "drc_kinds": {"starved_thermal": 4}}
    routed = {"drc_errors": 3, "drc_kinds": {"starved_thermal": 1, "clearance": 2}}
    assert router_bench.net_new_errors(routed, base) == 2
    assert router_bench.net_new_errors({"drc_errors": 5}, {"drc_errors": 4}) == 1   # old rows


def test_a_board_without_a_human_routing_is_in_no_reference_count():
    base = {"unconnected": 9, "drc_errors": 0}
    rows = [{"board": "ml:a", "event": "built", "tier": "A", "baseline": base,
             "reference": {"unconnected": 0, "drc_errors": 0}},
            {"board": "bga100", "event": "built", "tier": "bga", "baseline": base}]
    rows += [{"board": b, "engine": "krt", "rep": 0, "ok": True, "unconnected": 0,
              "net_new_errors": 0} for b in ("ml:a", "bga100")]
    table = {ln.split("|")[1].strip(): ln.rsplit("|", 2)[1].strip()
             for ln in router_bench.clean_pass_table(rows) if ln.startswith("| ")}
    assert table == {"tier": "reference", "A": "1 (100%)", "bga": "-", "all": "1 (100%)"}
