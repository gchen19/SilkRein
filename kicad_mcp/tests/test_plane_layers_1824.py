"""SR-1824 — signal routing stays off the board's plane layers.

``daq_node`` (4 layers, GND zone on In1.Cu, +3V3 zone on In2.Cu) came back from
``autoroute`` with 108 signal segments on the two plane layers and a GND plane
that refilled to 82 unconnected: the board's layer table says ``signal`` for a
poured inner layer, pcbnew exports ``(type signal)``, and both routers treated
the planes as two more routing layers.

Route-free: the rule (:func:`plane_layers.detect_plane_layers`), the DSN each
Freerouting run is handed, the flags each KRT run is handed, and the report
every arm carries — reached through ``orchestrator.autoroute``, the KRT
backend's command line, ``route_with_engine`` and the MCP tool. The DSN export
runs for real (pcbnew) on a 3-part board grown to 4 layers.
"""
from __future__ import annotations

import inspect
import re
import shutil
from pathlib import Path
from types import SimpleNamespace

import pytest

from kicad_mcp.autorouter import dsn as dsn_mod
from kicad_mcp.autorouter import engines, orchestrator, routability_backend
from kicad_mcp.autorouter import plane_layers as pl
from kicad_mcp.autorouter.base import AutorouterResult
from kicad_mcp.autorouter.krt_run import KrtRun
from kicad_mcp.autorouter.routability import KiCadRoutingToolsBackend

BOARD = Path(__file__).resolve().parents[1] / "examples/phase_4a/voltage_divider.kicad_pcb"
OUTLINE = (80.0, 30.0, 120.0, 70.0)          # 40 x 40 mm around the three parts


def _zone(net_id: int, net: str, layer: str, box=OUTLINE, extra: str = "") -> str:
    x0, y0, x1, y1 = box
    return (f'\t(zone\n\t\t(net {net_id})\n\t\t(net_name "{net}")\n\t\t(layer "{layer}")\n'
            f'\t\t(uuid "00000000-0000-4000-8000-{abs(hash((net, layer, box))) % 10**12:012d}")\n'
            f'\t\t(hatch edge 0.5)\n{extra}\t\t(connect_pads yes (clearance 0.15))\n'
            f'\t\t(min_thickness 0.25)\n\t\t(fill yes)\n\t\t(polygon\n\t\t\t(pts\n'
            f'\t\t\t\t(xy {x0} {y0}) (xy {x1} {y0}) (xy {x1} {y1}) (xy {x0} {y1})\n'
            f'\t\t\t)\n\t\t)\n\t)\n')


def _four_layer(dst: Path, *, zones: str, inner_type: str = "signal") -> Path:
    """The 3-part example grown to 4 copper layers, with an outline and ``zones``."""
    text = BOARD.read_text()
    text = text.replace(
        '\t\t(0 "F.Cu" signal)\n\t\t(2 "B.Cu" signal)\n',
        f'\t\t(0 "F.Cu" signal)\n\t\t(4 "In1.Cu" {inner_type})\n'
        f'\t\t(6 "In2.Cu" {inner_type})\n\t\t(2 "B.Cu" signal)\n')
    x0, y0, x1, y1 = OUTLINE
    outline = (f'\t(gr_rect\n\t\t(start {x0} {y0})\n\t\t(end {x1} {y1})\n'
               f'\t\t(stroke (width 0.1) (type default))\n\t\t(fill no)\n'
               f'\t\t(layer "Edge.Cuts")\n'
               f'\t\t(uuid "00000000-0000-4000-8000-0000000000ec")\n\t)\n')
    end = text.rstrip().rfind(")")
    dst.write_text(text[:end] + outline + zones + ")\n")
    return dst


PLANES = _zone(3, "GND", "In1.Cu") + _zone(1, "VIN", "In2.Cu")


# --------------------------------------------------------------------------
# the rule
# --------------------------------------------------------------------------

def test_inner_layers_under_full_board_zones_are_plane_layers(tmp_path):
    info = pl.detect_plane_layers(_four_layer(tmp_path / "b.kicad_pcb", zones=PLANES))
    assert info["layers"] == ["In1.Cu", "In2.Cu"]
    assert info["copper_layers"] == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    assert info["detail"]["In1.Cu"] == {"reason": "zone_coverage", "nets": ["GND"],
                                        "coverage": 1.0}
    assert info["detail"]["In2.Cu"]["nets"] == ["VIN"]
    assert "50%" in info["rule"]


def test_an_outer_layer_flood_is_never_a_plane_layer(tmp_path):
    """A GND pour on the back of a 2-layer board is poured AROUND the routing;
    taking B.Cu away would leave one routing layer."""
    b = tmp_path / "two.kicad_pcb"
    text = BOARD.read_text()
    end = text.rstrip().rfind(")")
    b.write_text(text[:end] + _zone(3, "GND", "B.Cu") + ")\n")
    assert pl.detect_plane_layers(b)["layers"] == []
    four = _four_layer(tmp_path / "four.kicad_pcb", zones=_zone(3, "GND", "B.Cu"))
    assert pl.detect_plane_layers(four)["layers"] == []


def test_a_small_inner_island_leaves_the_layer_routable(tmp_path):
    island = _zone(2, "VOUT", "In1.Cu", box=(95.0, 45.0, 105.0, 55.0))     # 100 of 1600 mm2
    info = pl.detect_plane_layers(_four_layer(tmp_path / "b.kicad_pcb", zones=island))
    assert info["layers"] == []


def test_split_planes_on_one_layer_count_together(tmp_path):
    halves = (_zone(1, "VIN", "In2.Cu", box=(80.0, 30.0, 100.0, 70.0))
              + _zone(2, "VOUT", "In2.Cu", box=(100.0, 30.0, 110.0, 70.0)))
    info = pl.detect_plane_layers(_four_layer(tmp_path / "b.kicad_pcb", zones=halves))
    assert info["layers"] == ["In2.Cu"]
    assert info["detail"]["In2.Cu"] == {"reason": "zone_coverage", "nets": ["VIN", "VOUT"],
                                        "coverage": 0.75}


def test_a_keepout_rule_area_is_not_a_plane(tmp_path):
    keepout = (_zone(0, "", "In1.Cu")
               + _zone(3, "GND", "In2.Cu", extra="\t\t(keepout (tracks not_allowed))\n"))
    info = pl.detect_plane_layers(_four_layer(tmp_path / "b.kicad_pcb", zones=keepout))
    assert info["layers"] == []


def test_a_layer_the_board_declares_power_is_a_plane_without_any_zone(tmp_path):
    info = pl.detect_plane_layers(
        _four_layer(tmp_path / "b.kicad_pcb", zones="", inner_type="power"))
    assert info["layers"] == ["In1.Cu", "In2.Cu"]
    assert info["detail"]["In1.Cu"]["reason"] == "declared_power"


def test_a_two_layer_board_and_a_missing_board_have_no_plane_layers(tmp_path):
    assert pl.detect_plane_layers(BOARD)["layers"] == []
    assert pl.detect_plane_layers(tmp_path / "nope.kicad_pcb")["layers"] == []


# --------------------------------------------------------------------------
# what each router is handed
# --------------------------------------------------------------------------

DSN = """(pcb x
  (structure
    (layer F.Cu
      (type signal)
      (property
        (index 0)
      )
    )
    (layer In1.Cu
      (type signal)
    )
    (layer In2.Cu
      (type signal)
    )
    (layer B.Cu
      (type signal)
    )
    (plane GND (polygon In1.Cu 0  0 0  1 0  1 1  0 0))
  )
  (network
    (class sig A B
      (circuit
        (use_via v)
      )
    )
  )
)
"""


def _layer_types(dsn_text: str) -> dict[str, str]:
    import re
    return dict(re.findall(r'\(layer\s+"?([\w.]+)"?\s*\(type\s+(\w+)\)', dsn_text))


def test_restrict_dsn_leaves_the_plane_layers_out_of_every_class(tmp_path):
    """SR-1906: the restriction is a per-class ``use_layer``; the layer itself
    stays ``signal`` (``(type power)`` made the plane unreachable)."""
    p = tmp_path / "b.dsn"
    p.write_text(DSN)
    rep = pl.restrict_dsn_plane_layers(p, ["In1.Cu"])
    assert rep["changed"] is True and rep["layers"] == ["In1.Cu"]
    assert rep["plane_nets"] == {"In1.Cu": ["GND"]}
    assert rep["classes"] == {"sig": ["F.Cu", "In2.Cu", "B.Cu"]}
    text = p.read_text()
    assert set(_layer_types(text).values()) == {"signal"} and "(plane GND" in text
    assert "(use_layer F.Cu In2.Cu B.Cu)" in text


def test_restrict_dsn_with_no_plane_layer_does_not_touch_the_file(tmp_path):
    p = tmp_path / "b.dsn"
    p.write_text(DSN)
    before = p.stat().st_mtime_ns
    rep = pl.restrict_dsn_plane_layers(p, [])
    assert rep["changed"] is False and rep["layers"] == [] and rep["classes"] == {}
    assert p.read_text() == DSN and p.stat().st_mtime_ns == before


def test_krt_flags_forbid_exactly_the_plane_layers():
    info = {"layers": ["In1.Cu", "In2.Cu"],
            "copper_layers": ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]}
    assert pl.krt_layer_flags(info) == ["--layers", "F.Cu", "In1.Cu", "In2.Cu", "B.Cu",
                                        "--layer-costs", "1.0", "-1", "-1", "1.0"]
    assert pl.krt_layer_flags({"layers": [], "copper_layers": ["F.Cu", "B.Cu"]}) == []


# --------------------------------------------------------------------------
# the Freerouting arm: orchestrator.autoroute
# --------------------------------------------------------------------------

class CapturingBackend:
    """Routes nothing; keeps the text of every DSN it is handed."""
    name = "stub"

    def __init__(self):
        self.dsns: list[str] = []

    def available(self):
        return True, None

    def route(self, dsn_path, out_dir, options=None, timeout_s=600.0):
        self.dsns.append(Path(dsn_path).read_text())
        ses = Path(out_dir) / (Path(dsn_path).stem + ".ses")
        ses.write_text("(session stub)\n")
        return AutorouterResult(ok=True, backend=self.name, ses_path=ses, log="", stats={})


@pytest.fixture
def no_ses_import(monkeypatch):
    monkeypatch.setattr(dsn_mod, "import_ses", lambda pcb_in, ses, pcb_out=None: {"ok": True})


def _class_layers(dsn_text: str) -> dict[str, list[str]]:
    """``{class: use_layer list}`` (``None`` for a class with no use_layer)."""
    out = {}
    for block in pl._blocks(dsn_text, "class"):
        name = block.split()[1].strip('"')
        m = re.search(r"\(use_layer ([^)]*)\)", block)
        out[name] = m.group(1).split() if m else None
    return out


def test_freerouting_is_kept_off_the_plane_layers_class_by_class(tmp_path, no_ses_import):
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    backend = CapturingBackend()
    r = orchestrator.autoroute(board, backend, verify=False)
    assert r["ok"] is True
    dsn = backend.dsns[0]
    assert set(_layer_types(dsn).values()) == {"signal"}        # SR-1906: never power
    per_class = _class_layers(dsn)
    assert per_class, "the exported DSN has no class to restrict"
    nets = {name: pl._blocks(dsn, "class")[i].split("(")[1].split()[2:]
            for i, name in enumerate(per_class)}
    for name, layers in per_class.items():
        if "GND" in nets[name]:
            assert layers == ["F.Cu", "In1.Cu", "B.Cu"], (name, layers)   # own plane only
        elif "VIN" in nets[name]:
            assert layers == ["F.Cu", "In2.Cu", "B.Cu"], (name, layers)
        else:
            assert layers == ["F.Cu", "B.Cu"], (name, layers)
    assert any("GND" in n for n in nets.values()) and any("VIN" in n for n in nets.values())
    rep = r["plane_layers"]
    assert rep["layers"] == ["In1.Cu", "In2.Cu"] and rep["restricted"] is True
    assert rep["allow_plane_layer_routing"] is False
    assert rep["segments_added"] == {"In1.Cu": 0, "In2.Cu": 0}
    assert rep["signal_segments_on_plane_layers"] == 0
    assert rep["detail"]["In1.Cu"]["nets"] == ["GND"]


def test_the_opt_in_hands_freerouting_the_dsn_as_pcbnew_wrote_it(tmp_path, no_ses_import):
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    backend = CapturingBackend()
    r = orchestrator.autoroute(board, backend, verify=False, allow_plane_layer_routing=True)
    assert "use_layer" not in backend.dsns[0]
    assert set(_layer_types(backend.dsns[0]).values()) == {"signal"}
    assert r["plane_layers"]["restricted"] is False
    assert r["plane_layers"]["layers"] == ["In1.Cu", "In2.Cu"]      # still reported


def test_a_board_with_no_plane_layer_gets_the_same_dsn_either_way(tmp_path, no_ses_import):
    board = tmp_path / "vd.kicad_pcb"
    shutil.copy(BOARD, board)
    a, b = CapturingBackend(), CapturingBackend()
    ra = orchestrator.autoroute(board, a, verify=False)
    orchestrator.autoroute(board, b, verify=False, allow_plane_layer_routing=True)
    def body(d):                        # line 1 names the temp path
        return d.split("\n", 1)[1]
    assert body(a.dsns[0]) == body(b.dsns[0])
    assert ra["plane_layers"]["layers"] == [] and ra["plane_layers"]["restricted"] is False


def test_tracks_added_on_a_plane_layer_are_counted_and_warned(tmp_path, monkeypatch):
    """The opt-in route that DOES use a plane layer: the report counts the
    tracks and the result warns — the board the issue shipped silently."""
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    seg = ('\t(segment\n\t\t(start 90 40)\n\t\t(end 95 40)\n\t\t(width 0.2)\n'
           '\t\t(layer "In1.Cu")\n\t\t(net 2)\n'
           '\t\t(uuid "00000000-0000-4000-8000-0000000005e6")\n\t)\n')

    def fake_import(pcb_in, ses, pcb_out=None):
        text = Path(pcb_in).read_text()
        end = text.rstrip().rfind(")")
        # two DIFFERENT tracks: one laid twice is one track since SR-2105
        seg2 = seg.replace("(start 90 40)\n\t\t(end 95 40)", "(start 95 40)\n\t\t(end 100 40)"
                           ).replace("05e6", "05e7")
        Path(pcb_out or pcb_in).write_text(text[:end] + seg + seg2 + ")\n")
        return {"ok": True}

    monkeypatch.setattr(dsn_mod, "import_ses", fake_import)
    r = orchestrator.autoroute(board, CapturingBackend(), verify=False,
                               allow_plane_layer_routing=True)
    assert r["plane_layers"]["segments_added"] == {"In1.Cu": 2, "In2.Cu": 0}
    assert r["plane_layers"]["signal_segments_by_plane_layer"] == {"In1.Cu": 2, "In2.Cu": 0}
    assert r["plane_layers"]["signal_segments_on_plane_layers"] == 2
    assert any("plane layer" in w and "SR-1824" not in w for w in r["warnings"])


def test_a_stub_on_the_planes_own_net_is_not_a_signal_track(tmp_path):
    """KRT taps a plane with a via and a 0.01 mm same-net stub on the plane
    layer (daq_node: 25 GND stubs on In1, 16 +3V3 on In2, 0.9 mm in all). That
    copper merges into the fill; only a FOREIGN net on a plane layer cuts it."""
    board = _four_layer(tmp_path / "in.kicad_pcb", zones=PLANES)
    seg = ('\t(segment\n\t\t(start 90 40)\n\t\t(end 90.01 40)\n\t\t(width 0.4)\n'
           '\t\t(layer "{layer}")\n\t\t(net {net})\n\t)\n')
    out = tmp_path / "out.kicad_pcb"
    text = board.read_text()
    end = text.rstrip().rfind(")")
    out.write_text(text[:end]
                   + seg.format(layer="In1.Cu", net='"GND"')       # name-only (KRT / SES)
                   + seg.format(layer="In1.Cu", net='3 "GND"')     # id + name
                   + seg.format(layer="In1.Cu", net="3")           # id-only -> net table
                   + seg.format(layer="In2.Cu", net='2 "VOUT"')    # a signal on the VIN plane
                   + ")\n")
    rep = pl.plane_layer_report(pl.detect_plane_layers(board), board, out, allow_routing=False)
    assert rep["segments_added"] == {"In1.Cu": 3, "In2.Cu": 1}
    assert rep["plane_net_segments"] == {"In1.Cu": 3, "In2.Cu": 0}
    assert rep["signal_segments_by_plane_layer"] == {"In1.Cu": 0, "In2.Cu": 1}
    assert rep["signal_segments_on_plane_layers"] == 1
    assert "In2.Cu" in pl.plane_layer_warning(rep) and "In1.Cu" not in pl.plane_layer_warning(rep)


# --------------------------------------------------------------------------
# the KRT arms: the backend's command line
# --------------------------------------------------------------------------

@pytest.fixture
def krt_cmd(monkeypatch):
    """A KRT backend whose ``route.py`` is never run; ``cmds`` gets each argv."""
    cmds: list[list[str]] = []
    krt = KiCadRoutingToolsBackend()
    monkeypatch.setattr(krt, "available", lambda: (True, None))
    monkeypatch.setattr(krt, "script", lambda name: Path("/krt") / name)
    monkeypatch.setattr(krt, "_script_speaks", lambda script, token: True)

    def fake_run(cmd, timeout_s, pcb_out, rules_from=None, env_extra=None):
        cmds.append([str(c) for c in cmd])
        krt.pth_layers_normalized = 0
        return KrtRun(returncode=0, stdout="", stderr="", seconds=0.0)

    # SR-2186: route_pcb runs route.py through the streamed runner
    monkeypatch.setattr(krt, "_run_krt_streamed", fake_run)
    monkeypatch.setattr(routability_backend, "_has_zones", lambda p: False)
    monkeypatch.setattr(routability_backend, "hole_clearance_risk", lambda out, src: None)
    return krt, cmds


def _flag_values(cmd: list[str], flag: str) -> list[str]:
    i = cmd.index(flag) + 1
    j = next((k for k in range(i, len(cmd)) if cmd[k].startswith("--")), len(cmd))
    return cmd[i:j]


def test_krt_is_forbidden_from_the_plane_layers(tmp_path, krt_cmd):
    krt, cmds = krt_cmd
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    res = krt.route_pcb(board, tmp_path / "out.kicad_pcb")
    assert _flag_values(cmds[0], "--layers") == ["F.Cu", "In1.Cu", "In2.Cu", "B.Cu"]
    # ``-1`` is KRT's FORBIDDEN cost; it is a value here, not a flag
    i = cmds[0].index("--layer-costs")
    assert cmds[0][i + 1:i + 5] == ["1.0", "-1", "-1", "1.0"]
    rep = res.stats["plane_layers"]
    assert rep["layers"] == ["In1.Cu", "In2.Cu"] and rep["restricted"] is True
    assert rep["segments_added"] == {"In1.Cu": 0, "In2.Cu": 0}


def test_krt_opt_in_and_plane_less_boards_get_no_layer_flags(tmp_path, krt_cmd):
    krt, cmds = krt_cmd
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    res = krt.route_pcb(board, tmp_path / "o1.kicad_pcb",
                        options={"allow_plane_layer_routing": True})
    assert "--layer-costs" not in cmds[0] and "--layers" not in cmds[0]
    assert res.stats["plane_layers"]["restricted"] is False
    two = tmp_path / "two.kicad_pcb"
    shutil.copy(BOARD, two)
    res2 = krt.route_pcb(two, tmp_path / "o2.kicad_pcb")
    assert "--layer-costs" not in cmds[1]
    assert res2.stats["plane_layers"]["layers"] == []


def test_a_krt_without_layer_costs_says_it_could_not_restrict(tmp_path, krt_cmd, monkeypatch):
    krt, cmds = krt_cmd
    monkeypatch.setattr(krt, "_script_speaks",
                        lambda script, token: token != "--layer-costs")
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    res = krt.route_pcb(board, tmp_path / "out.kicad_pcb")
    assert "--layer-costs" not in cmds[0]
    rep = res.stats["plane_layers"]
    assert rep["restricted"] is False and "--layer-costs" in rep["unrestricted_reason"]


def test_the_cooperative_finish_inherits_the_restriction(tmp_path, monkeypatch, no_ses_import):
    """``autoroute(cooperative=True)`` hands the KRT finish the same flag it
    routed Freerouting under — off by default, on with the opt-in."""
    from kicad_mcp.autorouter import cooperative as coop_mod
    seen: list[dict] = []

    def fake_finish(routed, **kw):
        seen.append(kw.get("krt_options") or {})
        return {"stage": "all_placement_bound", "finished": False}

    class Cli:
        def drc(self, board, **kw):
            return SimpleNamespace(report={"violations": [], "unconnected_items": [{"n": 1}]})

        def refill_zones(self, board, **kw):
            pass

    monkeypatch.setattr(coop_mod, "krt_finish_residual", fake_finish)
    monkeypatch.setattr(orchestrator, "KiCadCli", Cli)
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    orchestrator.autoroute(board, CapturingBackend(), verify=False, cooperative=True)
    orchestrator.autoroute(board, CapturingBackend(), verify=False, cooperative=True,
                           allow_plane_layer_routing=True)
    assert [bool(o.get("allow_plane_layer_routing")) for o in seen] == [False, True]


# --------------------------------------------------------------------------
# every arm of the switch, and the MCP seam
# --------------------------------------------------------------------------

def test_route_with_engine_passes_the_opt_in_to_the_krt_arms(tmp_path, monkeypatch):
    seen: dict[str, dict] = {}

    def fake_krt(pcb, *, out_pcb, krt_options=None, **kw):
        seen["krt"] = krt_options or {}
        return {"ok": False, "reason": "stub"}

    def fake_krt_then_fr(pcb, *, out_pcb, krt_options=None, **kw):
        seen["krt_then_fr"] = krt_options or {}
        return {"ok": False, "reason": "stub"}

    monkeypatch.setattr(engines, "route_krt", fake_krt)
    monkeypatch.setattr(engines, "route_krt_then_fr", fake_krt_then_fr)
    monkeypatch.setattr(engines, "KiCadCli", object)
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    fr = lambda pcb_in, out, timeout_s=None: {"ok": False, "reason": "stub"}   # noqa: E731
    for allow in (False, True):
        engines.route_with_engine(board, "best", out_pcb=tmp_path / "o.kicad_pcb",
                                  fr_route=fr, allow_plane_layer_routing=allow)
        assert bool(seen["krt"].get("allow_plane_layer_routing")) is allow
        assert bool(seen["krt_then_fr"].get("allow_plane_layer_routing")) is allow


def test_the_best_census_reports_plane_layer_tracks_per_arm():
    res = {"ok": True, "unconnected_after": 0, "drc_errors_by_type": {}, "vias": 1,
           "track_mm": 1.0, "plane_layers": {"signal_segments_on_plane_layers": 0}}
    _, census = engines.select_best({"freerouting": res})
    assert census["freerouting"]["signal_segments_on_plane_layers"] == 0


def test_the_mcp_tools_forward_the_flag_to_every_arm(tmp_path, monkeypatch):
    from kicad_mcp.tools import routing as tool
    assert inspect.signature(tool.autoroute).parameters[
        "allow_plane_layer_routing"].default is False
    assert inspect.signature(tool.cooperative_route).parameters[
        "allow_plane_layer_routing"].default is False
    board = _four_layer(tmp_path / "b.kicad_pcb", zones=PLANES)
    board.with_suffix(".kicad_pro").write_text("{}\n")  # SR-2386: the tool refuses a bare board
    fr_seen: list[bool] = []
    eng_seen: list[bool] = []

    def fake_autoroute(pcb, backend, **kw):
        fr_seen.append(kw["allow_plane_layer_routing"])
        return {"ok": True}

    def fake_engine(pcb, engine, *, fr_route, allow_plane_layer_routing=False, **kw):
        eng_seen.append(allow_plane_layer_routing)
        return fr_route(pcb, kw["out_pcb"], 1.0)

    monkeypatch.setattr(tool, "_autoroute", fake_autoroute)
    monkeypatch.setattr(engines, "route_with_engine", fake_engine)
    tool.autoroute(str(board), cooperative=False)
    tool.autoroute(str(board), cooperative=False, allow_plane_layer_routing=True)
    tool.autoroute(str(board), cooperative=False, engine="best",
                   allow_plane_layer_routing=True)
    assert fr_seen == [False, True, True] and eng_seen == [True]

    coop_seen: list[tuple] = []
    monkeypatch.setattr(tool, "_cooperative_route",
                        lambda pcb, **kw: coop_seen.append((kw["fr_options"], kw["krt_options"])))
    tool.cooperative_route(str(board))
    tool.cooperative_route(str(board), allow_plane_layer_routing=True)
    assert coop_seen == [(None, None), ({"allow_plane_layer_routing": True},) * 2]
