"""SR-3259 — ``route_through_waypoints`` returned ``ok: true`` on a board it had
made worse, and re-laid nets nobody named.

Reproduced from the paid ``rf_layout_rules`` run (2026-12-05) by replaying its
two calls on copies of its boards: ``delete_tracks nets=[SWDIO, SWDCLK]`` was
honest (unconnected 1 -> 3, exactly the two ripped nets, in its ``drc_delta``);
``route_through_waypoints`` then autorouted the WHOLE board and

* merged RF_FEED's and RF_ANT's segments and laid a half-finished RESET_N track
  ending in a dangling via — three nets it was not asked to route;
* ran a dead-end stub to each waypoint and reported both ``steered: true``;
* walled a GND stitching via off its pour;
* answered ``ok: true, unconnected: 3`` — the same count as its input, with
  SWDIO and SWDCLK closed and GND opened twice, and no "before" beside it.

The tests below hold each of those on a two-resistor board. The orchestrated
ones swap Freerouting for a scripted router (so they run in the default tier and
the misbehaviour is exact); KiCad's DRC is real. The ``freerouting`` tests at
the end run the real router.
"""
from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from silkrein.route.autorouter import orchestrator, waypoint_scope
from silkrein.route.autorouter.waypoint_steer import Waypoint, route_through_waypoints

from kicad_mcp.authoring import build_project
from kicad_mcp.autorouter import FreeroutingJarBackend

_AT = re.compile(r"\(at (-?[\d.]+) (-?[\d.]+)(?: (-?[\d.]+))?\)")
_POS = {"R1": (150.0, 120.0), "R2": (174.0, 120.0)}
SIG1, SIG2 = (149.47, 120.0), (173.47, 120.0)        # R1.1, R2.1
GND1, GND2 = (150.53, 120.0), (174.53, 120.0)        # R1.2, R2.2
WP = (162.0, 113.0)
_NET_ID = {"SIG": 1, "GND": 2}

_SPEC = {
    "board": {"layers": 2, "fab_profile": "jlcpcb_2layer"},
    "parts": [{"ref": "R1", "value": "0", "footprint": "0402"},
              {"ref": "R2", "value": "0", "footprint": "0402"}],
    "nets": [{"name": "SIG", "nodes": [["R1", "1"], ["R2", "1"]]},
             {"name": "GND", "nodes": [["R1", "2"], ["R2", "2"]]}],
}

#: GND routed below the parts, with a collinear pair on y=123 — the shape the
#: run's router merged into one segment on RF_FEED.
_GND_ROUTE = [(GND1, (150.53, 123.0)), ((150.53, 123.0), (162.0, 123.0)),
              ((162.0, 123.0), (174.53, 123.0)), ((174.53, 123.0), GND2)]
_SIG_THROUGH = [(SIG1, (149.47, 113.0)), ((149.47, 113.0), WP),
                (WP, (173.47, 113.0)), ((173.47, 113.0), SIG2)]
_SIG_PAST = [(SIG1, (149.47, 116.0)), ((149.47, 116.0), (162.0, 116.0)),
             ((162.0, 116.0), (173.47, 116.0)), ((173.47, 116.0), SIG2)]
_SIG_STUB = [((162.0, 116.0), (162.0, 114.5)), ((162.0, 114.5), WP)]

_uid = iter(range(1, 10_000))


def _seg(net: str, a, b, layer: str = "F.Cu") -> str:
    return (f'\t(segment\n\t\t(start {a[0]} {a[1]})\n\t\t(end {b[0]} {b[1]})\n'
            f'\t\t(width 0.25)\n\t\t(layer "{layer}")\n\t\t(net {_NET_ID[net]})\n'
            f'\t\t(uuid "c0000000-0000-4000-8000-{next(_uid):012d}")\n\t)\n')


def _via(net: str, at) -> str:
    return (f'\t(via\n\t\t(at {at[0]} {at[1]})\n\t\t(size 0.6)\n\t\t(drill 0.3)\n'
            f'\t\t(layers "F.Cu" "B.Cu")\n\t\t(net {_NET_ID[net]})\n'
            f'\t\t(uuid "c0000000-0000-4000-8000-{next(_uid):012d}")\n\t)\n')


def _append(text: str, blocks: str) -> str:
    cut = text.rstrip().rfind(")")
    return text[:cut] + blocks + text[cut:]


def _board(tmp_path: Path, *, gnd_routed: bool) -> Path:
    # No default ground pour (#163): the neighbour here is GND drawn as four
    # tracks. With a GND plane under them Freerouting also drops vias to it,
    # which the scope removes and reports — true, and not this fixture (#398).
    res = build_project(_SPEC, tmp_path / "p", project_name="wp", place_board=True,
                        generate_pours=False, sheet_layout="search")  # #366: the spec's net names
    pcb = Path(res["files"]["pcb"])
    text = pcb.read_text()
    out = [text[: text.index("(footprint ")]]
    for chunk in text.split("(footprint ")[1:]:
        fp = "(footprint " + chunk
        m = re.search(r'\(property "Reference" "([^"]+)"', fp)
        if m and m.group(1) in _POS:
            a = _AT.search(fp)
            x, y = _POS[m.group(1)]
            fp = fp[:a.start()] + f"(at {x} {y} 0)" + fp[a.end():]
        out.append(fp)
    text = "".join(out)
    text = re.sub(r"\(start [\d.]+ [\d.]+\)", "(start 135.0 105.0)", text, count=1)
    text = re.sub(r"\(end [\d.]+ [\d.]+\)", "(end 189.0 135.0)", text, count=1)
    if gnd_routed:
        text = _append(text, "".join(_seg("GND", a, b) for a, b in _GND_ROUTE))
    pcb.write_text(text)
    return pcb


class _Scripted:
    """Stands in for ``autoroute``: copies the board it is handed and applies
    ``edit(text) -> text``. ``seen`` keeps what the router was given."""
    version = "2.5.0"

    def __init__(self, edit):
        self.edit, self.seen = edit, None

    def __call__(self, pcb, backend, options=None, out_pcb=None, **_kw):
        self.seen = Path(pcb).read_text()
        Path(out_pcb).write_text(self.edit(self.seen))
        return {"ok": True}


def _route(monkeypatch, pcb: Path, edit, **kw) -> tuple[dict, _Scripted]:
    router = _Scripted(edit)
    monkeypatch.setattr(orchestrator, "autoroute", router)
    out = route_through_waypoints(pcb, router, [Waypoint("SIG", *WP)], **kw)
    return out, router


def _lay(*routes):
    def edit(text: str) -> str:
        return _append(text, "".join(_seg(net, a, b) for net, segs in routes
                                     for a, b in segs))
    return edit


# --- pure: the run's own numbers ----------------------------------------------

def _unc(*items: str) -> dict:
    return {"items": [{"description": d} for d in items]}


#: The replayed run's DRC, reduced to what the verdict reads: the ripped board
#: handed to the tool, and the board it returned.
_RUN_BEFORE = {"violations": [], "unconnected_items": [
    _unc("Track [RESET_N] on F.Cu, length 10.2813 mm", "Pad 12 [RESET_N] of U1 on F.Cu"),
    _unc("Pad 3 [SWDCLK] of J1 on F.Cu", "Pad 39 [SWDCLK] of U1 on F.Cu"),
    _unc("Pad 2 [SWDIO] of J1 on F.Cu", "Pad 40 [SWDIO] of U1 on F.Cu")]}
_RUN_AFTER = {
    "violations": [
        {"type": t, "severity": "warning",
         "items": [{"description": d, "pos": {"x": x, "y": y}}]}
        for t, d, x, y in (
            ("via_dangling", "Via [GND] on F.Cu - B.Cu", 32.5, 12.0),
            ("via_dangling", "Via [RESET_N] on F.Cu - B.Cu", 23.7031, 20.5112),
            ("track_dangling", "Track [SWDCLK] on B.Cu, length 0.6553 mm", 35.9366, 11.9366),
            ("track_dangling", "Track [SWDIO] on B.Cu, length 0.6145 mm", 35.2, 12.0))],
    "unconnected_items": [
        _unc("Via [GND] on F.Cu - B.Cu", "Zone [GND] on F.Cu, priority 0"),
        _unc("Zone [GND] on F.Cu, priority 0", "Via [GND] on F.Cu - B.Cu"),
        _unc("Track [RESET_N] on F.Cu, length 10.2813 mm", "Pad 12 [RESET_N] of U1 on F.Cu")]}


def test_same_count_different_nets_is_a_regression():
    """The run: 3 unconnected before, 3 after — SWDIO and SWDCLK closed, GND
    opened twice. A count delta of 0 hid it; the per-net delta names GND."""
    reg = waypoint_scope.route_regressions(_RUN_BEFORE, _RUN_AFTER)
    assert (reg["unconnected_before"], reg["unconnected_after"]) == (3, 3)
    assert reg["unconnected_added_by_net"] == {"GND": 2}
    assert [d["net"] for d in reg["dangling_added"]] == ["GND", "RESET_N", "SWDCLK", "SWDIO"]
    assert reg["regressed"]
    assert sum("REGRESSION" in w for w in reg["warnings"]) == 2
    assert "GND" in reg["warnings"][0]


def test_a_clean_route_is_not_a_regression():
    """Closing nets and adding nothing is not flagged, and dangling copper the
    input already had is not blamed on the route."""
    after = {"violations": _RUN_AFTER["violations"][:1],
             "unconnected_items": _RUN_BEFORE["unconnected_items"][:1]}
    before = {**_RUN_BEFORE, "violations": _RUN_AFTER["violations"][:1]}
    reg = waypoint_scope.route_regressions(before, after)
    assert not reg["regressed"] and not reg["warnings"]
    assert reg["dangling_added"] == [] and reg["unconnected_added_by_net"] == {}


def test_census_ignores_a_resave_but_sees_a_merge():
    """pcbnew re-saves ``7.7000`` as ``7.7`` and re-uuids — not a change. Two
    collinear segments merged into one is."""
    a = _via("GND", ("25.3300", "7.7000")) + "".join(_seg("GND", p, q) for p, q in _GND_ROUTE)
    resaved = (_via("GND", (25.33, 7.7))
               + "".join(_seg("GND", q, p) for p, q in reversed(_GND_ROUTE)))
    wrap = "(kicad_pcb\n\t(net 1 \"SIG\")\n\t(net 2 \"GND\")\n{}\n)"
    assert waypoint_scope.other_nets_delta(wrap.format(a), wrap.format(resaved), {"SIG"}) == {}
    merged = (_via("GND", (25.33, 7.7)) + _seg("GND", *_GND_ROUTE[0])
              + _seg("GND", _GND_ROUTE[1][0], _GND_ROUTE[2][1]) + _seg("GND", *_GND_ROUTE[3]))
    assert waypoint_scope.other_nets_delta(wrap.format(a), wrap.format(merged), {"SIG"}) == {
        "GND": {"removed": 2, "added": 1}}
    # ...and the named net's copper is never part of the census.
    assert waypoint_scope.other_nets_delta(wrap.format(a), wrap.format(merged), {"GND"}) == {}


# --- orchestrated, scripted router, real DRC ----------------------------------

def test_other_nets_are_locked_for_the_route_and_come_back_unlocked(tmp_path, monkeypatch):
    """The router is handed every other net's copper locked (so it routes
    around it); the output carries the lock state the input had."""
    pcb = _board(tmp_path, gnd_routed=True)
    out, router = _route(monkeypatch, pcb, _lay(("SIG", _SIG_THROUGH)))
    assert router.seen.count("(locked yes)") == len(_GND_ROUTE)
    assert out["ok"] and out["routed_nets"] == ["SIG"]
    assert "(locked yes)" not in Path(out["pcb_out"]).read_text()
    assert out["other_nets_touched"] == {}
    assert out["waypoints"][0]["steered"] and not out["waypoints"][0]["spur"]
    assert out["drc_clean"] and not out["regressed"], out["warnings"]
    assert out["drc_delta"]["by_kind"]["unconnected_items"] == {
        "before_count": 1, "after_count": 0, "net": -1}
    assert (out["unconnected_before"], out["unconnected_after"]) == (1, 0)


def test_copper_laid_for_an_unnamed_net_is_removed(tmp_path, monkeypatch):
    """The run's RESET_N: the router starts a net nobody named and leaves it
    half done with a dangling via. That copper does not ship; the net is
    reported as left open, and the result is not a regression — the board is
    no worse than its input on that net."""
    pcb = _board(tmp_path, gnd_routed=False)

    def edit(text):
        return _append(_lay(("SIG", _SIG_THROUGH), ("GND", _GND_ROUTE[:1]))(text),
                       _via("GND", (150.53, 123.0)))
    out, _ = _route(monkeypatch, pcb, edit)
    assert out["other_nets_copper_dropped"] == {"GND": 2}
    assert out["other_nets_touched"] == {}
    assert out["unconnected_after_by_net"] == {"GND": 1}
    assert out["dangling_added"] == [] and not out["regressed"], out["warnings"]
    assert not out["drc_clean"] and out["not_clean_reasons"] == ["1 unconnected item(s)"]
    assert any("already unconnected" in w and "GND" in w for w in out["warnings"])


def test_route_other_nets_keeps_what_the_router_laid(tmp_path, monkeypatch):
    pcb = _board(tmp_path, gnd_routed=False)
    out, _ = _route(monkeypatch, pcb, _lay(("SIG", _SIG_THROUGH), ("GND", _GND_ROUTE)),
                    route_other_nets=True)
    assert out["other_nets_copper_dropped"] == {}
    assert out["other_nets_touched"] == {"GND": {"removed": 0, "added": 4}}
    assert out["drc_clean"] and not out["regressed"], out["warnings"]


def test_a_changed_foreign_net_is_reported(tmp_path, monkeypatch):
    """The run's RF_FEED: existing segments of a net nobody named come back
    merged. A router that ignores the lock cannot do that quietly."""
    pcb = _board(tmp_path, gnd_routed=True)

    def edit(text):
        for a, b in _GND_ROUTE[1:3]:
            i = text.index(f"(start {a[0]} {a[1]})\n\t\t(end {b[0]} {b[1]})")
            s = text.rfind("\t(segment", 0, i)
            text = text[:s] + text[text.index("\n\t)\n", i) + 4:]
        return _lay(("SIG", _SIG_THROUGH),
                    ("GND", [(_GND_ROUTE[1][0], _GND_ROUTE[2][1])]))(text)
    out, _ = _route(monkeypatch, pcb, edit)
    assert out["other_nets_touched"] == {"GND": {"removed": 2, "added": 0}}
    assert out["regressed"]
    assert any(w.startswith("REGRESSION: copper of net(s) outside") for w in out["warnings"])
    assert out["unconnected_added_by_net"] == {"GND": 1}


def test_a_stub_to_the_waypoint_is_not_a_steer(tmp_path, monkeypatch):
    """The run's SWDIO / SWDCLK: the net is routed past the waypoint and a
    dead-end stub runs to it. That read ``steered: true, nearest_mm: 0.0`` and
    shipped as ``track_dangling``. Now: a spur, not steered, removed."""
    pcb = _board(tmp_path, gnd_routed=True)
    out, _ = _route(monkeypatch, pcb, _lay(("SIG", _SIG_PAST + _SIG_STUB)))
    wp = out["waypoints"][0]
    assert wp["spur"] and not wp["steered"]
    assert wp["spur_segments_removed"] == len(_SIG_STUB)
    assert wp["nearest_mm"] == pytest.approx(3.0)
    assert out["dangling_added"] == [] and out["drc_clean"], out["warnings"]
    assert any("NOT steered" in w for w in out["warnings"])
    text = Path(out["pcb_out"]).read_text()
    assert waypoint_scope.waypoint_degree(text, "SIG", 162.0, 116.0)["ends"] == 2


def test_new_dangling_copper_is_a_regression(tmp_path, monkeypatch):
    """A route that leaves a dangling via on the net it WAS asked to route is
    ``regressed`` with the item named — and still ``ok``, as on autoroute."""
    pcb = _board(tmp_path, gnd_routed=True)

    def edit(text):
        return _append(_lay(("SIG", _SIG_THROUGH))(text), _via("SIG", (165.0, 110.0)))
    out, _ = _route(monkeypatch, pcb, edit)
    assert out["ok"] and out["regressed"] and not out["drc_clean"]
    assert {d["type"] for d in out["dangling_added"]} >= {"via_dangling"}
    assert all(d["net"] == "SIG" for d in out["dangling_added"])
    assert any(w.startswith("REGRESSION: the route added") for w in out["warnings"])


def test_out_pcb_may_be_the_input(tmp_path, monkeypatch):
    """``out_pcb == pcb_path`` raised ``shutil.SameFileError`` copying the
    project file onto itself (usb_hs_si run, 2026-12-04). In place, the delta
    is still against the board as it was."""
    pcb = _board(tmp_path, gnd_routed=True)
    pro = pcb.with_suffix(".kicad_pro").read_bytes()
    out, _ = _route(monkeypatch, pcb, _lay(("SIG", _SIG_THROUGH)), out_pcb=pcb)
    assert out["ok"] and out["pcb_out"] == str(pcb.resolve())
    assert (out["unconnected_before"], out["unconnected_after"]) == (1, 0)
    assert out["drc_clean"], out["warnings"]
    assert pcb.with_suffix(".kicad_pro").read_bytes() == pro


def test_mcp_tool_refuses_a_board_without_its_project(tmp_path):
    """SR-2410 at this tool's seam: no ``.kicad_pro`` is a refusal in the tool's
    result (before any routing), not a raised exception."""
    from kicad_mcp.tools import routing
    pcb = _board(tmp_path, gnd_routed=True)
    lone = tmp_path / "lone" / "wp.kicad_pcb"
    lone.parent.mkdir()
    shutil.copy(pcb, lone)
    out = routing.route_through_waypoints(
        str(lone), [{"net": "SIG", "x": WP[0], "y": WP[1]}])
    assert out["ok"] is False and out["error"] == "detached_board"
    assert out["drc_clean"] is False


# --- end to end (Freerouting) --------------------------------------------------

def _fr():
    backend = FreeroutingJarBackend()
    ok, reason = backend.available()
    if not ok:
        pytest.skip(f"Freerouting unavailable: {reason}")
    return backend


@pytest.mark.freerouting
def test_e2e_routed_neighbour_is_untouched(tmp_path):
    """Real Freerouting: SIG is steered through the waypoint and GND's four
    segments — collinear pair included — come back exactly as they were."""
    pcb = _board(tmp_path, gnd_routed=True)
    before = waypoint_scope.foreign_census(pcb.read_text(), {"SIG"})
    out = route_through_waypoints(pcb, _fr(), [Waypoint("SIG", *WP)],
                                  passes=25, timeout_s=300)
    assert out["ok"], out
    assert out["other_nets_touched"] == {} and out["other_nets_copper_dropped"] == {}
    assert waypoint_scope.foreign_census(Path(out["pcb_out"]).read_text(), {"SIG"}) == before
    assert out["waypoints"][0]["steered"], out["waypoints"]
    assert out["drc_clean"] and not out["regressed"], out["warnings"]
    assert "(locked yes)" not in Path(out["pcb_out"]).read_text()


@pytest.mark.freerouting
def test_e2e_open_neighbour_stays_open_unless_asked(tmp_path):
    """Real Freerouting: an open net nobody named is left open by default and
    routed with ``route_other_nets=True``."""
    pcb = _board(tmp_path, gnd_routed=False)
    out = route_through_waypoints(pcb, _fr(), [Waypoint("SIG", *WP)],
                                  passes=25, timeout_s=300)
    assert out["ok"], out
    assert out["other_nets_touched"] == {}
    assert out["unconnected_after_by_net"] == {"GND": 1}
    assert not out["regressed"], out["warnings"]
    both = route_through_waypoints(pcb, _fr(), [Waypoint("SIG", *WP)], passes=25,
                                   timeout_s=300, route_other_nets=True,
                                   out_pcb=tmp_path / "both.kicad_pcb")
    assert both["ok"] and both["unconnected_after"] == 0, both
    assert both["other_nets_touched"]["GND"]["removed"] == 0
