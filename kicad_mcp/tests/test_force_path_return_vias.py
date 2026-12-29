"""Phase 17 T3 — the force path ships: the datasheet hot loop as pre-route copper.

The D4 ``(type fix)`` force path could pin a DRC-clean F.Cu hot-loop trace but
**over-constrained Freerouting** (no room for pin entry) and couldn't re-stamp
after SES import — so the forced route never shipped. T3 realizes the loop as
*pre-route copper* instead: ``build_project(return_vias=True)`` drops a per-cap
GND return via at each ``gnd_stitch`` companion's ground pad (the datasheet's
"via the cap ground straight down to the plane"), and ``wide_net_vias=True``
bridges the inner-layer wide-net islands — no fixed F.Cu tracks. That copper
leaves F.Cu clear for the autorouter and survives the route (SES import keeps the
board's vias), so the forced loop both routes DRC-clean **and** beats the free
route on loop inductance.

Critically, ``return_vias`` realizes ``gnd_stitch`` as per-cap vias *instead of*
the board-wide GND stitch grid — whose vias collide with the switch pad on a
routed board (the sole DRC blocker). Graded on the **real TPS61235PRWLR part**
(real symbol + RWL0009A footprint — see ``test_sw_inner_layer``).
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import _parse_pcb
from kicad_mcp.authoring import build_project
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.recipes import (
    bind_recipe, compare_grades, grade_recipe_compliance, library_recipe,
)
from kicad_mcp.cli import KiCadCli

# Reuse the real TPS61235PRWLR part (real symbol + RWL0009A footprint) from T2.
from .test_sw_inner_layer import LIB_SYMBOLS, _register, _spec
from tests.conftest import seeded_footprints


@pytest.fixture(scope="module", autouse=True)
def _catalog_teardown():
    """Restore the RWL0009A catalog entry ``_register()`` seeds once this
    module is done, so it cannot leak into later tests in the same worker
    (#445: it moved the switcher keep-out corpus hash)."""
    with seeded_footprints("RWL0009A"):
        yield


#: SR-1323 — the upper bound on the forced hot loop, in nH. Measured 3.7065 and
#: stable to 4 dp across every tree in the SR-1323 bisect (both sides of SR-1230);
#: 4.0 leaves ~8 % for legitimate placement drift. Absolute on purpose: see the
#: comment in ``test_one_call_force_loop_is_drc_clean_and_beats_baseline``.
#:
#: SR-1343 — the ROUTED gate uses the same bound, because the routed recipe arm
#: measures the SAME 3.7065 nH (Freerouting, 8 passes). The forced loop is made
#: by the stamped return vias; the router does not move it. One number, both
#: gates — and if they ever diverge, that divergence is itself the finding.
_MAX_FORCED_LOOP_NH = 4.0


def _gnd_via_count(pcb_path: Path) -> int:
    pcb = _parse_pcb(pcb_path)
    gid = {n: i for i, n in pcb["net_names"].items()}.get("GND")
    return sum(1 for v in pcb["vias"] if v.net_id == gid)


def _build(tmp_path, **kw):
    _register()
    res = build_project(_spec(), tmp_path, project_name="tps",
                        place_board=True, layout_recipes=["tps61235"],
                        extra_lib_symbols=LIB_SYMBOLS, schematic=False, **kw)
    return Path(res["files"]["pcb"]), res


def _bound():
    _register()
    return bind_recipe(parse_spec(_spec(), strict=True), library_recipe("tps61235"))[0]


# --- return_vias realizes gnd_stitch as per-cap vias, not the board-wide grid --


def test_return_vias_replace_board_wide_grid(tmp_path):
    """``return_vias=True`` → a handful of per-cap return vias (one per gnd_stitch
    companion); the default keeps the board-wide stitch grid (many more vias)."""
    rv, res = _build(tmp_path / "rv", return_vias=True, wide_net_vias=True)
    grid, _ = _build(tmp_path / "grid", return_vias=False, wide_net_vias=True)
    n_rv = _gnd_via_count(rv)
    assert res["layout_recipes"]["return_vias_stamped"] == n_rv
    assert 0 < n_rv <= 6                       # per-cap returns (4 on this fixture)
    # RE-RATCHETED 2026-06-10 (default-suite triage): bisected to 5bb56e0
    # (phase17 s11 B2 — edge-ring packer honours side_hint). The new
    # placement leaves fewer DRC-clean spots for the board-wide stitch
    # grid (measured 13 vs the era's 16+, against n_rv=4). The intent —
    # the grid is MUCH denser than per-cap returns — holds at 2×.
    assert _gnd_via_count(grid) >= 2 * n_rv    # board-wide grid much denser (13 vs 4 measured)


def test_one_call_force_loop_is_drc_clean_and_beats_baseline(tmp_path):
    """The emitted (pre-route) force-path board is DRC-clean and its modeled
    hot-loop inductance beats the unconstrained build — no routing needed."""
    cli = KiCadCli()
    rv, _ = _build(tmp_path / "rv", return_vias=True, wide_net_vias=True)
    # baseline = no recipe at all (the unconstrained build the recipe must beat)
    base = Path(build_project(_spec(), tmp_path / "free", project_name="tps",
                              place_board=True, extra_lib_symbols=LIB_SYMBOLS,
                              schematic=False)["files"]["pcb"])

    rep = cli.drc(rv, report_path=tmp_path / "rv.drc.json", schematic_parity=False)
    errs = [v for v in rep.report["violations"] if v.get("severity") == "error"]
    assert errs == [], errs

    bound = _bound()
    circ = parse_spec(_spec(), strict=True)
    cmp = compare_grades(grade_recipe_compliance(rv, bound, circ),
                         grade_recipe_compliance(base, bound, circ))
    assert cmp.beats_baseline, cmp.to_dict()
    # SR-1323 — gate the ABSOLUTE loop, not the gap to a moving control.
    #
    # This line used to read `inductance_reduction_pct > 40.0`, and it went red
    # when SR-1230 (`50120170`, "an un-annotated spec snaps its bypass caps
    # instead of packing a grid") made the BASELINE better. Measured on both
    # sides of that commit, the recipe arm never moved:
    #
    #     50120170^   recipe 3.7065 nH   baseline 15.0031 nH   -> 75.3 %
    #     main        recipe 3.7065 nH   baseline  5.5237 nH   -> 32.9 %
    #
    # A "beat the default by X %" gate measures the GAP, and the gap is meant
    # to close every time the default placer improves — so it fails on good
    # news, and each failure reads as a regression in the force path, which is
    # the opposite of what happened. Re-recording 40.0 -> 30.0 would buy one
    # commit of quiet before the next placement win re-broke it.
    #
    # The relative claim this test exists for is not lost: `beats_baseline`
    # above already requires `recipe < baseline` on the same quantity
    # (grader.py `ind_improved`). What is added here is the absolute number the
    # forced loop achieves, which is control-independent — a real force-path
    # regression moves it toward the ~5.5 nH free build immediately, while a
    # better default placer cannot move it at all. 3.7065 nH measured, stable
    # to 4 dp across every tree checked in the SR-1323 bisect; 4.0 is ~8 % of
    # headroom for legitimate placement drift.
    #
    # And `beats_baseline` is NOT a durable substitute, which was measured the
    # hard way: `test_recipe_grader.py::test_anti_goodhart_recipe_beats_baseline`
    # asserts only `inductance_improved` (i.e. `recipe < baseline`, no
    # magnitude at all) and SR-1230 flipped it too — passing at `50120170^`,
    # failing on main at recipe 7.0906 nH vs baseline 5.0708. A big enough
    # control improvement crosses ZERO, not just 40 %. So every relative gate
    # rots eventually; only the absolute one cannot.
    assert cmp.hot_loop_inductance_nh[0] <= _MAX_FORCED_LOOP_NH, cmp.to_dict()


def test_the_absolute_loop_gate_covers_what_beats_baseline_cannot():
    """SR-1323 — the absolute bound is not shadowed by ``beats_baseline``.

    Both assertions in the test above guard the same quantity, so it is fair to
    ask whether the second one ever fires. It does, and this pins the regime it
    owns: a force path that has DEGRADED but still nominally beats a mediocre
    control. ``beats_baseline`` only asks ``recipe < baseline``, so at
    4.5 nH against the 5.5237 nH free build it is happy — while the loop is
    now 21 % worse than the 3.7065 nH this recipe actually achieves.

    Discovered by sabotage: disabling ``return_vias``/``wide_net_vias`` on the
    recipe arm degrades it to 7.747 nH, which ``beats_baseline`` catches first
    (``inductance_improved=False``) — so that experiment proves the TEST works
    but says nothing about the new line. This one isolates it.

    Fast (no build): the grade objects are synthetic, the comparison is real.
    """
    from kicad_mcp.authoring.recipes.grader import RecipeGrade

    def _grade(nh: float) -> RecipeGrade:
        return RecipeGrade(ic_ref="U1", ic_value="TPS61235PRWLR",
                           hot_loop_inductance_nh=nh, pours_present=1, pours_total=1)

    # A degraded force path that still beats the control on the relative check.
    cmp = compare_grades(_grade(4.5), _grade(5.5237))
    assert cmp.beats_baseline, "the relative gate waves this through — that is the point"
    assert cmp.inductance_reduction_pct > 0
    assert not (cmp.hot_loop_inductance_nh[0] <= _MAX_FORCED_LOOP_NH), (
        "the absolute gate must REJECT a 4.5 nH loop that beats_baseline accepts")

    # And the shipped value clears it, with the headroom the comment claims.
    ok = compare_grades(_grade(3.7065), _grade(5.5237))
    assert ok.beats_baseline and ok.hot_loop_inductance_nh[0] <= _MAX_FORCED_LOOP_NH


def test_default_off_byte_identical(tmp_path):
    """No ``return_vias`` ⇒ identical bytes across builds, and the with-flag build
    differs (return vias present, board-wide grid gone)."""
    a, _ = _build(tmp_path / "a", wide_net_vias=True)
    b, _ = _build(tmp_path / "b", wide_net_vias=True)
    assert a.read_text() == b.read_text()
    rv, _ = _build(tmp_path / "rv", wide_net_vias=True, return_vias=True)
    assert rv.read_text() != a.read_text()


def test_mcp_tool_forwards_force_path_flags(monkeypatch):
    """The MCP build_project tool surfaces + forwards wide_net_vias + return_vias."""
    import inspect
    from kicad_mcp import server
    params = inspect.signature(server.build_project).parameters
    assert params["wide_net_vias"].default is False
    # SR-1902: three-state. ``None`` = automatic (return vias only where the
    # recipe's stitch grid has a single GND pour to work with).
    assert params["return_vias"].default is None
    captured = {}
    monkeypatch.setattr("kicad_mcp.tools.authoring._build_project",
                        lambda *a, **k: captured.update(k) or {"ok": True})
    server.build_project({"parts": [], "nets": []}, "out",
                         wide_net_vias=True, return_vias=True)
    assert captured["wide_net_vias"] is True and captured["return_vias"] is True


# --- the T3 oracle: forced loop routes DRC-clean AND beats the free route ------


@pytest.mark.freerouting
def test_forced_loop_ships_and_beats_free_route(tmp_path):
    """End-to-end: build the force-path board (pours + wide vias + return vias),
    route it + an unconstrained baseline live, and assert the forced loop (1) is
    on the final routed board, (2) beats the free route on hot-loop inductance,
    and (3) never *worsens* whole-board routability — the E1/T3 oracle the
    ``(type fix)`` path couldn't meet (it over-constrained FR / couldn't re-stamp).

    ⚠ The loop win is **deterministic** — ``grade_recipe_compliance`` reads it off
    the placement + the stamped return vias, not Freerouting's tracks.

    C3 (session 5): the whole routed board is now **reproducibly DRC error-clean**.
    The earlier "stochastic sub-µm clearance tail" (a track reported at 0.1989 vs
    0.200 mm) was not a router-quality issue — it was ``autoroute`` not shipping the
    ``.kicad_pro`` next to ``out_pcb``, so the caller's DRC read KiCad's 0.2 mm
    default instead of the board's real 0.15 mm rule (which the RWL0009A's 0.16 mm
    pad gaps need). With the project file shipped, three independent stochastic
    routes all DRC-clean. So (3) now asserts the recipe route is **error-clean**."""
    from kicad_mcp.autorouter.freerouting import FreeroutingJarBackend
    from kicad_mcp.autorouter.orchestrator import autoroute

    be = FreeroutingJarBackend()
    ok, why = be.available()
    if not ok:
        pytest.skip(f"Freerouting not available: {why}")

    cli = KiCadCli()
    bound = _bound()
    circ = parse_spec(_spec(), strict=True)

    rv, _ = _build(tmp_path / "rv", return_vias=True, wide_net_vias=True)
    free = Path(build_project(_spec(), tmp_path / "free", project_name="tps",
                              place_board=True, extra_lib_symbols=LIB_SYMBOLS,
                              schematic=False)["files"]["pcb"])
    n_pre = _gnd_via_count(rv)                  # return vias on the pre-route board

    r_routed = tmp_path / "rv.routed.kicad_pcb"
    f_routed = tmp_path / "free.routed.kicad_pcb"
    rr = autoroute(rv, be, options={"passes": 8}, out_pcb=r_routed, timeout_s=420)
    fr = autoroute(free, be, options={"passes": 8}, out_pcb=f_routed, timeout_s=420)
    assert rr.get("ok") and fr.get("ok")

    def _errs(p):
        rep = cli.drc(p, report_path=p.with_suffix(".drc.json"), schematic_parity=False)
        return [v for v in rep.report["violations"] if v.get("severity") == "error"]

    # (1) the forced loop survived the route (pre-route vias are a floor)
    assert _gnd_via_count(r_routed) >= n_pre
    # (2) routed hot-loop inductance beats the free route (the deterministic win)
    cmp = compare_grades(grade_recipe_compliance(r_routed, bound, circ),
                         grade_recipe_compliance(f_routed, bound, circ))
    assert cmp.beats_baseline, cmp.to_dict()
    # SR-1343 — the ROUTED twin of the gate SR-1323 fixed at line 93, in this same
    # file and on the same `> 40.0`. It is the more dangerous of the pair: it
    # carries `@pytest.mark.freerouting`, so it is deselected by default and
    # nothing reports it until someone runs `pytest -m freerouting`. A latent
    # red that fails on GOOD news is the worst combination — by the time it is
    # seen, the commit that "broke" it is long merged and reads as a force-path
    # regression rather than a placement win.
    #
    # Measured here, routed, both arms (Freerouting, 8 passes, RWL0009A):
    #
    #     recipe   3.7065 nH        baseline 13.7040 nH      -> 73.0 %
    #
    # ⚠ The recipe arm is 3.7065 nH ROUTED — the same value to four decimals
    # that SR-1323 recorded PRE-route. The forced loop is established by the
    # stamped return vias, and routing does not move it. That is why one bound
    # serves both gates, and it is also the evidence that the number is a
    # property of the recipe rather than of any particular route.
    #
    # The baseline, by contrast, is wherever the default placer happens to be:
    # 13.7040 nH routed here against 5.5237 nH pre-route in SR-1323's measurement
    # of the same build. Gating on the gap between a fixed number and a moving
    # one is what makes these 15 assertions (SR-1343) fail on improvements.
    #
    # `beats_baseline` above keeps the relative anti-Goodhart claim; the
    # magnitude is now absolute and control-independent. The percentage is
    # reported, not asserted, so a reader still sees it on failure.
    assert cmp.hot_loop_inductance_nh[0] <= _MAX_FORCED_LOOP_NH, (
        f"routed forced loop {cmp.hot_loop_inductance_nh[0]:.4f} nH exceeds "
        f"{_MAX_FORCED_LOOP_NH} nH (baseline {cmp.hot_loop_inductance_nh[1]:.4f}, "
        f"reduction {cmp.inductance_reduction_pct} %) — " + str(cmp.to_dict()))
    # (3) the recipe route is DRC error-clean (C3). autoroute must ship the
    #     project file alongside the routed board so DRC reads the board's real
    #     0.15mm clearance (the RWL0009A pads need it), not KiCad's 0.2mm default.
    assert r_routed.with_suffix(".kicad_pro").exists(), (
        "autoroute must ship the .kicad_pro next to out_pcb so DRC reads the "
        "board's real design rules")
    r_errs = _errs(r_routed)
    assert r_errs == [], r_errs
    # …and still no worse than the unconstrained free route.
    assert len(r_errs) <= len(_errs(f_routed))


def test_the_routed_gate_is_absolute_too():
    """SR-1343 — the ROUTED gate must not go back to gating on the percentage.

    Its twin at line 93 was fixed by SR-1323; this one is the `@freerouting`
    sibling in the same file, deselected by default, so a regression here is
    invisible until someone runs the marker. Two things are pinned, both
    cheaply and without a route:

    * the source no longer contains a magnitude gate on the reduction
      percentage — only SR-1323's and SR-1343's explanatory comments mention it;
    * the absolute bound genuinely rejects a loop that `beats_baseline` waves
      through at the ROUTED baseline (13.7040 nH), which is a far weaker
      control than the pre-route 5.5237 nH the SR-1323 twin faces. The weaker
      the control, the more a relative gate lets past — which is exactly why
      this gate needed the absolute bound more, not less.
    """
    import inspect
    import re

    from kicad_mcp.authoring.recipes.grader import RecipeGrade

    # Only the two BUILD gates are in scope. `> 0` elsewhere is a DIRECTION
    # claim (equivalent to `improved`) and does not rot when the control moves;
    # this test's own synthetic fixture below deliberately clears the old 40 %
    # bar and must not trip the guard either.
    for fn in (test_one_call_force_loop_is_drc_clean_and_beats_baseline,
               test_forced_loop_ships_and_beats_free_route):
        body = inspect.getsource(fn)
        live = [ln for ln in body.splitlines()
                if ln.lstrip().startswith("assert") and "reduction_pct" in ln]
        bad = [ln for ln in live
               if re.search(r"reduction_pct\s*[<>]=?\s*(?!0\b)\d", ln)]
        assert not bad, (
            f"{fn.__name__} gates on the reduction PERCENTAGE again — that is "
            f"the gap to a moving control (SR-1343): {bad}")

    def _grade(nh: float) -> RecipeGrade:
        return RecipeGrade(ic_ref="U1", ic_value="TPS61235PRWLR",
                           hot_loop_inductance_nh=nh, pours_present=1, pours_total=1)

    # 6.0 nH against the ROUTED baseline is a 56 % "win" — it would have sailed
    # past `> 40.0` — while being a 62 % REGRESSION against the 3.7065 nH the
    # force path actually achieves.
    cmp = compare_grades(_grade(6.0), _grade(13.7040))
    assert cmp.beats_baseline
    assert cmp.inductance_reduction_pct > 40.0, "fixture must clear the OLD gate"
    assert not (cmp.hot_loop_inductance_nh[0] <= _MAX_FORCED_LOOP_NH), (
        "the absolute gate must reject a 6.0 nH forced loop that the old "
        "percentage gate accepted against the routed baseline")
