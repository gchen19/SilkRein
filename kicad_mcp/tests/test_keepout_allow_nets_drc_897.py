"""#897 — a ``board.keepouts`` area with ``allow_nets`` builds DRC-clean for the nets it
lets in, stays an error for the others, and is still shut for every router.

KiCad 10.0.4 on holds a zone's own flags against every net, and no rule lifts them off a
track. So the zone stands open on disk, its ``.kicad_dru`` rule alone bars the others, and
each thing that lays copper is given the zone shut (``silkrein.core.keepout_zone_flags``).
"""
from __future__ import annotations

import copy
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from silkrein.analysis.analysis.layout_rules import board_keepout_dru_rules
from silkrein.authoring.authoring.project_builder import build_project
from silkrein.authoring.authoring.return_path_sites import SiteChecker
from silkrein.core import keepout_zone_flags as kz
from silkrein.core.analysis.pdn_parse import _parse_pcb
from silkrein.layout.authoring.pcb import route_feedback_accept as accept
from silkrein.route.autorouter import (
    dsn,
    external,
    fanout_prepass,
    fanout_stage,
    hybrid,
    routability_backend,
    routability_diagnose,
)

from .test_keepout_allow_nets_dsn import _spec

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="no kicad-cli")
OPEN, SHUT = "(tracks allowed)", "(tracks not_allowed)"


def _area(name="ANTENNA", nets=("RF_ANT",), **flags) -> dict:
    return {"name": name, "allow_nets": list(nets), "tracks": "not_allowed",
            "vias": "not_allowed", "copperpour": "not_allowed", **flags}


def _zone(name="ANTENNA", tracks="not_allowed", uuid="u1") -> str:
    esc = name.replace("\\", "\\\\").replace('"', '\\"')
    return (f'\t(zone\n\t\t(net 0)\n\t\t(net_name "")\n\t\t(layers "F.Cu" "B.Cu")\n'
            f'\t\t(uuid "{uuid}")\n\t\t(name "{esc}")\n\t\t(hatch edge 0.5)\n'
            f"\t\t(keepout\n\t\t\t(tracks {tracks})\n\t\t\t(vias {tracks})\n"
            f"\t\t\t(pads allowed)\n\t\t\t(copperpour not_allowed)\n"
            f"\t\t\t(footprints allowed)\n\t\t)\n"
            f"\t\t(polygon (pts (xy 0 0) (xy 9 0) (xy 9 9) (xy 0 9)))\n\t)\n")


def _board(folder: Path, *zones: str, areas=None, name="b") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    pcb = folder / f"{name}.kicad_pcb"
    pcb.write_text("(kicad_pcb\n\t(version 20241229)\n\t(layers\n\t\t(0 \"F.Cu\" signal)\n"
                   "\t\t(2 \"B.Cu\" signal)\n\t)\n\t(net 0 \"\")\n" + "".join(zones) + ")\n")
    pcb.with_suffix(".kicad_pro").write_text("{}")
    pcb.with_suffix(".kicad_dru").write_text(
        "(version 1)\n" + "\n".join(board_keepout_dru_rules(areas or [_area()])) + "\n")
    return pcb


@pytest.fixture
def opened(tmp_path) -> Path:
    """A board whose one area stands open, as a build leaves it."""
    return _board(tmp_path / "in", _zone(tracks="allowed"))


# --- the build and KiCad's DRC ----------------------------------------------

@pytest.fixture(scope="module")
def built(tmp_path_factory) -> tuple[Path, dict]:
    out = tmp_path_factory.mktemp("ko897")
    return out / "b.kicad_pcb", build_project(_spec(), out, project_name="b", schematic=False)


def _not_allowed(pcb: Path, into: Path, *copper: str) -> list[str]:
    """The ``items_not_allowed`` errors of ``pcb`` with ``copper`` drawn on it, refilled."""
    from silkrein.core.cli import KiCadCli
    text = pcb.read_text()
    ids = {n: i for i, n in re.findall(r'\(net (\d+) "([^"]+)"\)', text)}
    lines = [re.sub(r"\(net ([^()\s]+)\)", lambda m: f"(net {ids[m[1]]})", c) for c in copper]
    into.mkdir()
    drawn = into / pcb.name
    drawn.write_text(text.rstrip()[:-1] + "".join(lines) + ")\n")
    for ext in (".kicad_pro", ".kicad_dru"):
        shutil.copy(pcb.with_suffix(ext), drawn.with_suffix(ext))
    cli = KiCadCli()
    cli.refill_zones(drawn, rules_from=drawn)
    rep = cli.drc(drawn, report_path=into / "drc.json", schematic_parity=False,
                  rules_from=drawn).report
    return [i["description"] for v in rep["violations"]
            if v["type"] == "items_not_allowed" and v["severity"] == "error" for i in v["items"]]


def _track(net, x0, y0, x1, y1) -> str:
    return (f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.25) (layer "F.Cu") '
            f"(net {net}))\n")


def _via(net, x, y) -> str:
    return f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net {net}))\n'


FEED = (_track("RF_ANT", 9.52, 8, 9.52, 16), _via("RF_ANT", 9.52, 11))


@needs_cli
@pytest.mark.parametrize("extra, reported", [
    ((), None),
    ((_track("GND", 3, 3, 3, 16),), "Track [GND]"),
    ((_track("GND", 3, 13.1, 8, 13.1),), "Track [GND]"),         # its edge only
    ((_track("+3V3", 15, 11, 15, 16),), "Track [+3V3]"),
    ((_via("GND", 5, 5),), "Via [GND]"),
])
def test_only_the_allowed_net_may_be_in_the_area(built, tmp_path, extra, reported):
    found = _not_allowed(built[0], tmp_path / "d", *FEED, *extra)
    if reported is None:
        assert found == []
    else:
        assert len(found) == 1 and found[0].startswith(reported)


def test_the_build_opens_the_flags_its_rule_covers_and_says_so(built):
    pcb, res = built
    text = pcb.read_text()
    assert OPEN in text and "(vias allowed)" in text and "(copperpour not_allowed)" in text
    (area,) = res["board_keepout_areas"]
    assert area["zone_open_for"] == ["tracks", "vias"]
    assert area["tracks"] == "not_allowed"                       # what the spec asked for
    assert any("keep that file beside the board" in w for w in res["warnings"])


def test_a_keepout_that_lets_no_net_in_is_left_as_it_is(tmp_path):
    spec = copy.deepcopy(_spec())
    del spec["board"]["keepouts"][0]["allow_nets"]
    res = build_project(spec, tmp_path, project_name="b", schematic=False)
    assert SHUT in (tmp_path / "b.kicad_pcb").read_text()
    assert "zone_open_for" not in res["board_keepout_areas"][0]
    assert not any("the zone itself now allows" in w for w in res["warnings"])


# --- which areas may stand open ---------------------------------------------

@pytest.mark.parametrize("name, nets", [
    ("A", ["RF"]), ("b", ["RF"]), ('a"b', ["RF"]), ("${X}", ["RF"]), ("ANT*", ["RF"]),
    ("ANT", ["RF*"]), ("ANT", ["it's"])])
def test_an_area_whose_rule_may_not_fire_stays_shut(tmp_path, name, nets):
    """``insideArea('A')`` is the item under test: KiCad never applies that rule, so an
    open zone would let every net in without an error."""
    pcb = _board(tmp_path, _zone(name), areas=[_area(name, nets)])
    before = pcb.read_bytes()
    assert kz.open_areas(pcb) == ([], [name])
    assert pcb.read_bytes() == before


def test_a_rule_that_is_absent_or_commented_out_opens_nothing(tmp_path):
    pcb = _board(tmp_path, _zone())
    dru = pcb.with_suffix(".kicad_dru")
    dru.write_text("".join("# " + ln for ln in dru.read_text().splitlines(keepends=True)))
    assert kz.open_areas(pcb) == ([], [])
    dru.unlink()
    assert kz.open_areas(pcb) == ([], [])
    assert SHUT in pcb.read_text()


def test_only_the_named_zone_and_only_the_barred_flags_are_opened(tmp_path):
    pcb = _board(tmp_path, _zone(), _zone("OTHER", uuid="u2"),
                 areas=[_area(vias="allowed"), _area("OTHER", nets=())])
    opened, left = kz.open_areas(pcb)
    assert left == [] and opened == [{"name": "ANTENNA", "uuid": "u1", "flags": ["tracks"]}]
    text = pcb.read_text()
    assert (text.count(OPEN), text.count(SHUT)) == (1, 1)


def test_shut_then_reopen_gives_the_same_bytes_back(opened):
    before = opened.read_bytes()
    with kz.shut_during(opened):
        assert SHUT in opened.read_text() and OPEN not in opened.read_text()
    assert opened.read_bytes() == before


def test_an_area_the_user_shut_is_not_opened_by_a_route(tmp_path):
    pcb = _board(tmp_path, _zone())
    with kz.shut_during(pcb):
        pass
    assert SHUT in pcb.read_text()


# --- what each router is given ----------------------------------------------

def test_freerouting_and_topola_get_a_dsn_of_the_shut_zone(opened, tmp_path, monkeypatch):
    given = {}

    def worker(args, *_a, **_k):
        given["board"] = Path(args[1]).read_text()
        given["pro"] = Path(args[1]).with_suffix(".kicad_pro").is_file()
        return {"ok": True}
    monkeypatch.setattr(dsn, "_run_worker", worker)
    dsn.export_dsn(opened, tmp_path / "x.dsn")
    assert SHUT in given["board"] and given["pro"]
    assert OPEN in opened.read_text()


def test_the_exported_dsn_still_holds_the_keepout(built, tmp_path):
    """KiCad's own exporter: with the zone open the DSN has no keep-out at all."""
    res = dsn.export_dsn(built[0], tmp_path / "x.dsn")
    if not res.get("ok"):
        pytest.skip(f"no pcbnew here: {res.get('error')}")
    text = (tmp_path / "x.dsn").read_text()
    for layer in ("F.Cu", "B.Cu"):
        assert f'(keepout "" (polygon {layer} 0  0 0  18600 0' in text


@pytest.mark.parametrize("dru_beside_out", [True, False])
def test_krt_edits_a_shut_board_and_hands_back_an_open_one(opened, tmp_path, monkeypatch,
                                                           dru_beside_out):
    out, given = tmp_path / "out.kicad_pcb", []
    shutil.copy(opened, out)
    if dru_beside_out:
        shutil.copy(opened.with_suffix(".kicad_dru"), out.with_suffix(".kicad_dru"))

    def run(cmd, **_kw):
        given.append(out.read_text())
        return subprocess.CompletedProcess(cmd, 0, "", "")
    monkeypatch.setattr(routability_backend.subprocess, "run", run)
    monkeypatch.setattr(routability_backend._krt_run, "run_streamed", run)
    krt = routability_backend.KiCadRoutingToolsBackend.__new__(
        routability_backend.KiCadRoutingToolsBackend)
    krt.dir = tmp_path
    krt._run_krt(["true"], 5, out, rules_from=opened)
    krt._run_krt_streamed(["true"], 5, out, rules_from=opened)
    assert len(given) == 2 and all(SHUT in g and OPEN not in g for g in given)
    assert OPEN in out.read_text() and SHUT not in out.read_text()


def test_every_krt_script_run_names_the_board_its_rules_come_from():
    src = Path(routability_backend.__file__).read_text()
    calls = re.findall(r"self\._run_krt(?:_streamed)?\((?!self)([^)]*)", src)
    assert len(calls) == 5 and all("rules_from=pcb_in" in c for c in calls)


def test_an_external_router_is_given_the_zone_shut(opened, tmp_path, monkeypatch):
    seen = tmp_path / "seen.kicad_pcb"
    script = tmp_path / "router.py"
    script.write_text("import shutil, sys\nshutil.copy(sys.argv[1], sys.argv[2])\n"
                      f"shutil.copy(sys.argv[1], {str(seen)!r})\n")
    monkeypatch.setenv("FAKE_ROUTER_BIN", str(script))
    spec = external.RouterSpec(name="fake", kind="kicad_pcb", exe_env="FAKE_ROUTER_BIN",
                               argv=(sys.executable, "{exe}", "{input}", "{output}"))
    out = tmp_path / "out.kicad_pcb"
    assert external.make_backend(spec).route_pcb(opened, out, timeout_s=60).ok
    assert SHUT in seen.read_text() and OPEN not in seen.read_text()
    assert OPEN in out.read_text()


def test_the_second_stage_of_a_pipeline_gets_a_reused_board_shut(opened, tmp_path, monkeypatch):
    """A stage-A board taken over from ``best`` is copied without its rules files."""
    first = tmp_path / "arm.kicad_pcb"
    shutil.copy(opened, first)
    given = []

    def second(_name, a_out, out_pcb, _work, **_kw):
        given.append(a_out.read_text())
        shutil.copy(a_out, out_pcb)
        return {"ok": True}
    monkeypatch.setattr(hybrid, "_refusal", lambda *_a: None)
    monkeypatch.setattr(hybrid, "_unavailable", lambda *_a: None)
    monkeypatch.setattr(hybrid, "_run_second", second)
    monkeypatch.setattr(hybrid, "_grade_final", lambda result, *_a, **_k: result)
    out = tmp_path / "out.kicad_pcb"
    report = {"unconnected_items": [{"items": [{"description": "Pad 1 [X] of U1"}]}],
              "violations": []}
    res = hybrid.route_hybrid(
        opened, "trouting_then_krt", out_pcb=out, fr_route=None, cli=object(), timeout_s=600,
        first_result={"ok": True, "pcb_out": str(first), "drc_after": report,
                      "drc_before": {"violations": []}})
    assert res["ok"], res
    assert len(given) == 1 and SHUT in given[0] and OPEN not in given[0]
    assert OPEN in out.read_text()


def test_fanout_then_krt_routes_the_zone_shut(opened, tmp_path, monkeypatch):
    from silkrein.route.autorouter import routability
    given = []

    class Krt:
        def __init__(self, **_kw):
            pass

        def route_pcb(self, pcb_in, pcb_out, **_kw):
            given.append(Path(pcb_in).read_text())
            shutil.copy(pcb_in, pcb_out)
            return external.AutorouterResult(ok=True, backend="fake")
    monkeypatch.setattr(routability, "KiCadRoutingToolsBackend", Krt)
    monkeypatch.setattr(fanout_prepass, "generate_fanout",
                        lambda *_a, **_k: fanout_prepass.FanoutResult(ok=False, reason="none"))
    out = tmp_path / "out.kicad_pcb"
    fanout_prepass.fanout_then_krt(opened, out)
    assert SHUT in given[0] and OPEN not in given[0]
    assert OPEN in out.read_text()


def test_the_routability_probe_asks_about_the_shut_board(opened, monkeypatch):
    given = []

    class Krt:
        python, dir = "python", Path()

        def script(self, name):
            return name

        def _escalation_flags(self, _o):
            return []

        def _plane_layer_flags(self, _p, _o):
            return {}, []

    def run(cmd, **_kw):
        given.append(Path(cmd[2]).read_text())
        raise subprocess.TimeoutExpired(cmd, 1)
    monkeypatch.setattr(routability_diagnose.subprocess, "run", run)
    routability_diagnose._probe_once(
        opened, Krt(), route_nets=None, grid_step=None, clearance=None, track_width=None,
        max_ripup=1, timeout_s=1, keep_log=None, ordering=None, allow_plane_layer_routing=False)
    assert SHUT in given[0]
    assert OPEN in opened.read_text()


def test_every_ball_grid_is_fanned_out_with_the_zone_shut(opened, monkeypatch):
    """The board of the second part is written anew with the first one's copper on it."""
    given = []

    class Fan:
        def __init__(self, *_a):
            pass

        def fan(self, base, _part, _arr, work, *_a):
            given.append(work.read_text())
            return {**base, "ok": True}, ([], []), []
    monkeypatch.setattr(fanout_stage, "_KrtFan", Fan)
    monkeypatch.setattr(fanout_stage, "_find_krt_dir", lambda: Path("krt"))
    monkeypatch.setattr(fanout_stage, "_resolve_script", lambda *_a: Path("bga_fanout.py"))
    monkeypatch.setattr(fanout_stage, "_find_krt_python", lambda *_a: Path("python"))
    monkeypatch.setattr(fanout_stage, "_no_escape_layers", lambda *_a: [])
    monkeypatch.setattr(fanout_stage, "_plane_plan", lambda *_a: {})
    parts = [{"ref": r, "footprint": "BGA", "pitch_mm": 0.8, "pad_mm": 0.4, "by_method": {}}
             for r in ("U1", "U2")]
    fanout_stage._fan_area_arrays(
        opened, {"board": {"copper_layers": ["F.Cu", "B.Cu"]}, "parts": parts}, None,
        {"U1": {}, "U2": {}}, None, refs={"U1", "U2"}, consent=False, fab_profile=None,
        method="auto", timeout_s=1, warnings=[])
    assert len(given) == 2
    assert all(SHUT in text and OPEN not in text for text in given)
    assert OPEN in opened.read_text()


def test_the_placement_loop_is_graded_as_the_original_stands(opened, tmp_path):
    routed, graded = tmp_path / "loop.kicad_pcb", []
    shutil.copy(opened, routed)
    kz.shut_areas(routed, opened)

    class Cli:
        def refill_zones(self, *_a, **_k):
            pass

        def drc(self, pcb, **_kw):
            graded.append(Path(pcb).read_text())
            raise RuntimeError("seen")
    with pytest.raises(RuntimeError, match="seen"):
        accept.census(routed, opened, cli=Cli())
    assert OPEN in graded[0]


# --- our own readers of a saved board ---------------------------------------

def test_our_readers_still_keep_vias_and_tracks_out(built):
    (area,) = _parse_pcb(built[0])["keepouts"]
    assert area.blocks_vias and area.blocks_tracks and area.blocks_copperpour
    site = SiteChecker(built[0], "GND", via_size_mm=0.6, via_drill_mm=0.3)
    assert [k.name for k in site.keepouts] == ["ANTENNA"]


def test_a_name_kicad_writes_with_an_escape_is_still_shut(tmp_path):
    """Such an area is never opened by a build, but one that is open is shut for a router."""
    pcb = _board(tmp_path, _zone('R"F', tracks="allowed"), areas=[_area("R\"F")])
    pcb.with_suffix(".kicad_dru").write_text(
        "(rule \"ko_R_F\"\n\t(condition \"A.insideArea('R\"F') && A.NetName != 'RF'\")\n"
        "\t(constraint disallow track via))\n")
    assert [s["name"] for s in kz.shut_areas(pcb)] == ['R"F']
