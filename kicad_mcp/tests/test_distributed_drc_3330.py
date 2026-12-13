"""SR-3330 — a board ``emit_microstrip_board`` writes passes KiCad's DRC.

Every emitted board used to fail ``kicad-cli pcb drc`` on its ground:

* the B.Cu pour's outline and stored fill were the board rectangle itself,
  flush with ``Edge.Cuts`` — a ``copper_edge_clearance`` error on every board,
  and a refill pulled the pour back, so the file was not the copper a fab
  would make;
* the zone carried no fill settings, so KiCad 10 read the stored fill as a
  legacy stroked one ("Legacy zone fill strategy is not supported anymore")
  and grew it by half the zone's minimum width — an inset pour would still
  have read 0.125 mm closer to the edge than the file put it;
* every strip of the bandpass was on the one net ``SIG`` although the filter
  is n + 2 separate pieces of copper: n + 1 unconnected items, each of which a
  router would close by shorting the filter.

Held here, with REAL DRC (``run_drc`` under the generic fab profile's project,
as stored and after a refill) on every kind of element:

* zero errors and zero unconnected items; the one thing KiCad still says is
  the ``isolated_copper`` warning (the board has no pad or via for the pour);
* the outline is ``EDGE_CLEARANCE_MM`` outside the pour and starts at the
  origin — the pour, the strips and the ports keep their places relative to
  each other, so the openEMS rigs' copper is the copper they had, and nothing
  is at a negative coordinate for a page plot to clip — and a refill moves
  the pour by nothing but the rounding of its four corners;
* the bandpass's pieces are separate nets, each one connected piece of copper.

The bandpass rows were not all green before SR-3343. With its pieces on their
own nets KiCad measured the SR-3157 fixture's feed corner 0.1452 mm from the
first resonator on a 0.15 mm floor (2 ``clearance`` errors), and at 20 %
bandwidth the plan's pieces touched — which KiCad does not report at all
(SR-3375). Each width step was drawn AT the junction of two sections, so the
wider strip's corner reached half the step towards the piece that ends or
begins there. The step is now set back from the junction by the gap beside
it: the rows are plain passing rows, and the plan's own rectangles are held
to the solved gaps (``test_no_two_pieces_are_closer_than_a_solved_gap``)
because DRC cannot see two netted polygons that abut.
"""
from __future__ import annotations

import itertools
import math
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from kicad_mcp.authoring import distributed_elements as de
from kicad_mcp.authoring.distributed_elements import (
    EDGE_CLEARANCE_MM,
    emit_microstrip_board,
    synthesize_distributed_element,
)
from kicad_mcp.drc import run_drc
from kicad_mcp.project_file import ensure_project_file
from tests.test_distributed_flat_ends_3315 import REQUESTS as FLAT_END_REQUESTS

needs_cli = pytest.mark.skipif(shutil.which("kicad-cli") is None,
                               reason="kicad-cli not on PATH")

REQUESTS = {
    **FLAT_END_REQUESTS,
    # the other stub of the match (its via is not drawn). On 0.2 mm of
    # prepreg: the 1.53 mm board refuses a shorted stub at 2.4 GHz (SR-3159)
    "single_stub_short": {**FLAT_END_REQUESTS["single_stub"], "stub": "short",
                          "stackup": {"height_mm": 0.2, "eps_r": 4.4,
                                      "copper_mm": 0.035}},
    # a bandpass with wide gaps (0.765 mm at its ends)
    "bandpass_5pct": {**FLAT_END_REQUESTS["bandpass"], "fractional_bw": 0.05},
    # the other requests SR-3343 measured, drawn on one centreline:
    # 20 % — the feed and resonator 1 TOUCHED, as did the stepped halves
    "bandpass_20pct": {**FLAT_END_REQUESTS["bandpass"], "fractional_bw": 0.20},
    # 1 GHz order-2 Butterworth — 0.072 mm and 0.115 mm
    "bandpass_1ghz": {**FLAT_END_REQUESTS["bandpass"], "frequency_hz": 1.0e9,
                      "order": 2, "family": "butterworth"},
    # 5.8 GHz order 5 on 0.508 mm of 3.48 — 0.050 mm and 0.066 mm, and three
    # different section widths
    "bandpass_5g8": {**FLAT_END_REQUESTS["bandpass"], "frequency_hz": 5.8e9,
                     "order": 5,
                     "stackup": {"height_mm": 0.508, "eps_r": 3.48,
                                 "copper_mm": 0.035}},
}
BANDPASSES = sorted(n for n, r in REQUESTS.items()
                    if r["kind"] == "edge_coupled_bandpass")
KINDS = {"quarter_wave_transformer", "open_stub_notch", "single_stub_match",
         "edge_coupled_bandpass"}
#: What KiCad says of a clean board: the pour has no pad or via on its net.
EXPECTED_WARNINGS = {"isolated_copper"}


def _emit(name: str, tmp_path: Path) -> tuple[dict, dict, Path]:
    result = synthesize_distributed_element(REQUESTS[name])
    assert result["ok"], result
    out = tmp_path / f"{name}.kicad_pcb"
    info = emit_microstrip_board(result, out)
    made = ensure_project_file(out, fab_profile=REQUESTS[name].get("fab_profile"))
    assert made["ok"] and made["source"] == "fab_profile", made
    return result, info, out


def _drc(pcb: Path, *, refill: bool) -> tuple[list, list, list, str]:
    """``(errors, warnings, unconnected, stderr)`` of real DRC on ``pcb``
    under the project beside it."""
    res = run_drc(pcb, schematic_parity=False, refill_zones=refill,
                  report_path=pcb.with_suffix(f".drc{int(refill)}.json"))
    assert res.report is not None, res.stderr
    assert res.design_rules["builtin_rules"] is False
    errors = [v for v in res.report["violations"] if v["severity"] == "error"]
    warnings = [v for v in res.report["violations"] if v["severity"] != "error"]
    return errors, warnings, res.report["unconnected_items"], res.stderr


def test_every_kind_is_covered():
    assert {r["kind"] for r in REQUESTS.values()} == KINDS


# --- KiCad's DRC ---------------------------------------------------------------

@needs_cli
@pytest.mark.parametrize("refill", [False, True], ids=["stored", "refilled"])
@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_emitted_board_passes_kicad_drc(name, refill, tmp_path: Path):
    """No error and no unconnected item, on the fill the file stores and on
    the one KiCad computes — and KiCad reads the stored fill as a fill."""
    _result, _info, out = _emit(name, tmp_path)
    errors, warnings, unconnected, stderr = _drc(out, refill=refill)
    assert [(v["type"], v["description"]) for v in errors] == []
    assert unconnected == []
    assert {v["type"] for v in warnings} <= EXPECTED_WARNINGS
    assert "Legacy zone fill" not in stderr


# --- piece-to-piece spacing (SR-3343) ------------------------------------------------

def _pieces(result: dict) -> list[str]:
    return list(dict.fromkeys(t["net"] for t in result["geometry"]["traces"]))


def _expected_set_back(traces: list[dict], gaps: list[float]) -> dict:
    """``{(role_a, role_b): shift}`` for each two strips of one piece that
    meet end to end, by the rule of SR-3343, worked out here from the roles: a
    strip that widens does so one gap PAST the end of the section before it
    (that section's upper strip ends there); one that narrows does so one gap
    BEFORE the start of its own section (whose lower strip begins there)."""
    def section(t):
        return int(t["role"].split("_")[1]) - 1     # strip_<n>_upper -> n - 1

    out = {}
    for a, b in itertools.pairwise(traces):
        if a["net"] != b["net"]:
            continue
        if b["width"] > a["width"]:
            shift = 0.0 if a["role"] == "feed_in" else gaps[section(a)]
        elif b["width"] < a["width"]:
            shift = 0.0 if b["role"] == "feed_out" else -gaps[section(b)]
        else:
            shift = 0.0
        out[(a["role"], b["role"])] = shift
    return out


def _steps_at_the_junctions(traces: list[dict]) -> list[dict]:
    """The plan as it was drawn before SR-3343: every width step put back at
    the x where its two sections meet (the open end beside it)."""
    out = [{**t, "start": list(t["start"]), "end": list(t["end"])} for t in traces]
    for n, (a, b) in enumerate(itertools.pairwise(out)):
        if a["net"] != b["net"]:
            continue
        x = out[n + 2]["start"][0] if n + 2 < len(out) else out[n - 1]["end"][0]
        a["end"][0] = b["start"][0] = x
    return out


def test_the_bandpass_requests_cover_the_cases_of_3343():
    assert BANDPASSES == ["bandpass", "bandpass_1ghz", "bandpass_20pct",
                          "bandpass_5g8", "bandpass_5pct"]
    widths = {n: len({s["width_mm"] for s in
                      synthesize_distributed_element(REQUESTS[n])["sections"]})
              for n in BANDPASSES}
    assert widths == {"bandpass": 2, "bandpass_1ghz": 2, "bandpass_20pct": 2,
                      "bandpass_5g8": 3, "bandpass_5pct": 2}


@pytest.mark.parametrize("name", BANDPASSES)
def test_no_two_pieces_are_closer_than_a_solved_gap(name):
    """Measured on the plan's rectangles: two pieces that share a coupled
    section are that section's ``gap_mm`` apart — not less at the corner
    where a wider strip begins — every other pair is further, and the
    tightest spacing on the board is the tightest gap, which the synthesis
    held to the clearance floor."""
    result = synthesize_distributed_element(REQUESTS[name])
    assert result["ok"], result
    traces = result["geometry"]["traces"]
    gaps = [s["gap_mm"] for s in result["sections"]]
    pieces = _pieces(result)
    assert len(pieces) == len(gaps) + 1
    spacing = de._piece_spacing(traces)
    assert len(spacing) == len(pieces) * (len(pieces) - 1) // 2
    for k, gap in enumerate(gaps):
        assert spacing[(pieces[k], pieces[k + 1])] == pytest.approx(gap, rel=1e-12)
    for (a, b), d in spacing.items():
        if pieces.index(b) - pieces.index(a) > 1:
            assert d > max(gaps)
    assert min(spacing.values()) == pytest.approx(min(gaps), rel=1e-12)
    assert result["geometry"]["min_piece_spacing_mm"] == pytest.approx(
        min(gaps), rel=1e-12)
    assert min(gaps) >= result["floors"]["min_clearance_mm"]
    assert de._spacing_refusal(result["geometry"], result["sections"],
                               result["floors"]) is None


@pytest.mark.parametrize("name", BANDPASSES)
def test_a_width_step_is_set_back_from_the_junction_by_the_gap(name):
    """Every strip is on the centreline, at the width and gap, the synthesis
    solved; a section still runs its ``length_mm`` between its two OPEN ends
    (the lower strip's start, the upper strip's end); and where a piece
    carries on into a strip of another width, the step is one gap away from
    the x where the neighbouring piece ends or begins."""
    result = synthesize_distributed_element(REQUESTS[name])
    traces = result["geometry"]["traces"]
    gaps = [s["gap_mm"] for s in result["sections"]]
    by_role = {t["role"]: t for t in traces}
    feed = by_role["feed_in"]
    assert feed["start"] == [5.0, 0.0]
    x = 5.0 + round(0.6 * _feed_quarter(result), 3)
    y = 0.0
    junctions = []                                  # nominal x of each junction
    for i, sec in enumerate(result["sections"], start=1):
        up, low = by_role[f"strip_{i}_upper"], by_role[f"strip_{i}_lower"]
        junctions.append(x)
        assert up["width"] == low["width"] == sec["width_mm"]
        assert up["start"][1] == up["end"][1] == y  # the piece's one centreline
        assert y - low["start"][1] - sec["width_mm"] == pytest.approx(
            sec["gap_mm"], rel=1e-9)
        assert low["start"][0] == pytest.approx(x, abs=1e-9)        # open end
        x = round(x + sec["length_mm"], 4)
        assert up["end"][0] == pytest.approx(x, abs=1e-9)           # open end
        y = low["start"][1]
    junctions.append(x)
    assert by_role["feed_out"]["start"][1] == y
    assert by_role["feed_out"]["end"][0] == pytest.approx(
        x + round(0.6 * _feed_quarter(result), 3), abs=1e-4)

    want = _expected_set_back(traces, gaps)
    assert len(want) == len(gaps) + 1
    steps = 0
    for ((ra, rb), shift), nominal in zip(want.items(), junctions, strict=True):
        a, b = by_role[ra], by_role[rb]
        assert a["end"] == b["start"]               # still end to end
        assert a["end"][0] - nominal == pytest.approx(shift, abs=1e-9)
        steps += shift != 0.0
    assert steps >= 4                               # both feeds, two resonators


def _feed_quarter(result: dict) -> float:
    """The feed's quarter wave, as the synthesis sizes it (its drawn length
    is 0.6 of this)."""
    return de._line(result["z0_ohm"], result["frequency_hz"], result["stackup"],
                    result["floors"])["quarter_wave_mm"]


def test_the_set_back_copper_is_four_slivers_on_the_fixture():
    """What SR-3343 moved on the SR-3157 fixture: at each of its four width steps
    a ``|dw| / 2`` x 0.444 mm rectangle of copper on each side of the
    narrower strip is gone — 2 x (0.29875 + 0.2505) x 2 x 0.444 = 0.975 mm2 of
    the plan's 390 mm2 — and nothing is added."""
    result = synthesize_distributed_element(REQUESTS["bandpass"])
    new = result["geometry"]["traces"]
    old = _steps_at_the_junctions(new)

    def area(traces):
        return sum((r[2] - r[0]) * (r[3] - r[1])
                   for r in map(de._strip_rect, traces))

    removed = area(old) - area(new)
    assert removed == pytest.approx(
        2 * 0.444 * ((2.8345 - 2.237) + (2.738 - 2.237)), rel=1e-9)
    assert removed == pytest.approx(0.975468, abs=1e-9)
    # 389.993802 until SR-3160 lengthened the two feeds by 0.04 mm each
    assert area(new) == pytest.approx(390.202852, abs=1e-6)
    for t_new, t_old in zip(new, old, strict=True):
        a, b = de._strip_rect(t_new), de._strip_rect(t_old)
        assert (a[1], a[3]) == (b[1], b[3])         # no strip moved sideways
    assert result["geometry"]["board_w_mm"] == 25.174
    assert [p["at"] for p in result["geometry"]["ports"]] == [
        [5.0, 0.0], [92.5004, -14.174]]       # 92.424 until SR-3160 (the feeds)


def test_with_the_steps_at_the_junctions_the_fixture_was_under_the_floor():
    """The copper before SR-3343, rebuilt from today's plan: the feed's corner
    0.14525 mm from resonator 1 on a 0.15 mm floor (KiCad read 0.1452 mm,
    2 ``clearance`` errors) and the stepped halves 0.1935 mm from the strip
    before them, beside a 0.444 mm gap. The spacing check refuses that plan."""
    result = synthesize_distributed_element(REQUESTS["bandpass"])
    old = _steps_at_the_junctions(result["geometry"]["traces"])
    spacing = de._piece_spacing(old)
    assert spacing[("SIG_IN", "RES1")] == pytest.approx(0.14525, rel=1e-12)
    assert spacing[("RES3", "SIG_OUT")] == pytest.approx(0.14525, rel=1e-12)
    assert spacing[("RES1", "RES2")] == pytest.approx(1.668, rel=1e-12)
    floor = result["floors"]["min_clearance_mm"]
    assert floor == 0.15
    assert sorted(k for k, v in spacing.items() if v < floor) == [
        ("RES3", "SIG_OUT"), ("SIG_IN", "RES1")]
    refusal = de._spacing_refusal({"traces": old}, result["sections"],
                                  result["floors"])
    assert refusal["ok"] is False and refusal["geometry"] is None
    assert refusal["error"] == "below_clearance_floor"
    assert set(refusal["piece_spacing_mm"]) == {"SIG_IN/RES1", "RES3/SIG_OUT"}
    for d in refusal["piece_spacing_mm"].values():
        assert d == pytest.approx(0.14525, rel=1e-9)
    assert "SIG_IN and RES1 are 0.145" in refusal["reason"]


def test_a_plan_whose_pieces_touch_is_refused_not_drawn(monkeypatch, tmp_path):
    """At 20 % bandwidth the plan with its steps at the junctions touched
    (four contacts: each feed on its end resonator, each stepped half on the
    strip before it) and the result said ``ok: True``. Such a plan — here put
    back by hand — is a refusal with no geometry, and the emitter will not
    write it."""
    drawn = de._coupled_geometry

    def stepped_at_the_junctions(sections, feed):
        geo = drawn(sections, feed)
        return {**geo, "traces": _steps_at_the_junctions(geo["traces"])}

    monkeypatch.setattr(de, "_coupled_geometry", stepped_at_the_junctions)
    result = synthesize_distributed_element(REQUESTS["bandpass_20pct"])
    assert result["ok"] is False and result["feasible"] is False
    assert result["error"] == "below_clearance_floor"
    assert result["geometry"] is None and result["verification"] is None
    assert result["piece_spacing_mm"] == {"SIG_IN/RES1": 0.0,
                                          "RES3/SIG_OUT": 0.0}
    assert "SIG_IN and RES1 touch" in result["reason"]
    with pytest.raises(ValueError, match="no geometry"):
        emit_microstrip_board(result, tmp_path / "shorted.kicad_pcb")


# --- the ground pour -----------------------------------------------------------

_PTS = r"\(pts((?:\s*\(xy [-\d.]+ [-\d.]+\))+)\s*\)"


def _zone_polygons(text: str) -> tuple[list, list]:
    """``(outline, fill)`` point lists of the board's one zone."""
    zone = text[text.index("(zone"):]

    def pts(tag: str) -> list:
        (body,) = re.findall(r"\(" + tag + r"\s*(?:\(layer \"B\.Cu\"\)\s*)?" + _PTS,
                             zone)
        return [(float(x), float(y))
                for x, y in re.findall(r"\(xy ([-\d.]+) ([-\d.]+)\)", body)]

    return pts("polygon"), pts("filled_polygon")


def _area(pts: list) -> float:
    return 0.5 * abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2)
                         in zip(pts, pts[1:] + pts[:1], strict=True)))


_EDGE = (r'\(gr_line \(start ([-\d.]+) ([-\d.]+)\) \(end ([-\d.]+) ([-\d.]+)\)'
         r'[^\n]*\(layer "Edge\.Cuts"\)')


@pytest.mark.parametrize("name", sorted(REQUESTS))
def test_the_outline_is_drawn_outside_the_pour(name, tmp_path: Path):
    """The pour (outline and stored fill) is the plan's extent; ``Edge.Cuts``
    is the edge clearance outside it on every side and starts at the origin,
    so no coordinate in the file is negative; and the zone says its fill is a
    fill."""
    result, info, out = _emit(name, tmp_path)
    c = EDGE_CLEARANCE_MM
    assert c == 0.5                                # KiCad's default edge rule
    pl, pw = result["geometry"]["board_l_mm"], result["geometry"]["board_w_mm"]
    bl, bw = info["board_l_mm"], info["board_w_mm"]
    assert (bl, bw) == pytest.approx((pl + 2 * c, pw + 2 * c), abs=1e-6)
    text = out.read_text()
    outline, fill = _zone_polygons(text)
    # flattened: pytest >= 9 refuses approx() on a list of tuples
    assert len(outline) == 4
    assert [v for pt in outline for v in pt] == pytest.approx(
        [c, c, pl + c, c, pl + c, pw + c, c, pw + c], abs=1e-6)
    assert fill == outline
    assert info["ground_pour"] == {
        "edge_clearance_mm": c,
        "rect_mm": pytest.approx([c, c, pl + c, pw + c], abs=1e-6)}
    edges = [tuple(map(float, m)) for m in re.findall(_EDGE, text)]
    assert len(edges) == 4
    xs = {v for e in edges for v in (e[0], e[2])}
    ys = {v for e in edges for v in (e[1], e[3])}
    assert sorted(xs) == pytest.approx([0.0, bl], abs=1e-6)
    assert sorted(ys) == pytest.approx([0.0, bw], abs=1e-6)
    assert not re.search(r"\(xy -|\((?:start|end) -|\(at -| -\d", text)
    # plan -> board is one offset, for the ports as for the copper
    x0, y0 = info["plan_offset_mm"]
    assert x0 == c
    assert y0 == pytest.approx(result["geometry"]["centre_y_frac"] * pw + c, abs=1e-4)
    assert [p["at"] for p in info["ports"]] == [
        [round(p["at"][0] + x0, 4), round(p["at"][1] + y0, 4)]
        for p in result["geometry"]["ports"]]
    assert "(filled_areas_thickness no)" in text
    assert "(fill yes" in text[text.index("(zone"):]
    # the readers still see the pour, with its fill
    from kicad_mcp.analysis.pdn import _parse_pcb
    pcb = _parse_pcb(out)
    (zone,) = pcb["zones"]
    assert pcb["net_names"][zone.net_id] == "GND"
    assert zone.outline == outline and zone.fills == {"B.Cu": [fill]}


@needs_cli
@pytest.mark.parametrize("name", ["bandpass", "stub_notch"])
def test_a_refill_only_rounds_the_pours_corners(name, tmp_path: Path):
    """Refill and save with kicad-cli: the pour KiCad computes is the stored
    rectangle to within a micron along its sides, less the rounding of its
    four corners (radius ``min_thickness / 2`` = 0.125 mm). On the board as it
    was emitted before (outline flush on the pour), the refill moved every
    side of the pour by 0.5 mm."""
    _result, _info, out = _emit(name, tmp_path)
    _outline, stored = _zone_polygons(out.read_text())
    res = subprocess.run(["kicad-cli", "pcb", "drc", "--refill-zones",
                          "--save-board", "--format", "json", "-o",
                          str(tmp_path / "refill.json"), str(out)],
                         capture_output=True, text=True, check=False)
    assert "Saved board" in res.stdout, res.stderr
    _outline, refilled = _zone_polygons(out.read_text())
    assert len(refilled) > 4                       # KiCad really refilled it
    xs, ys = [p[0] for p in stored], [p[1] for p in stored]
    for x, y in refilled:                          # never outside the stored
        assert min(xs) - 1e-6 <= x <= max(xs) + 1e-6
        assert min(ys) - 1e-6 <= y <= max(ys) + 1e-6
    tol = 0.001
    assert min(p[0] for p in refilled) == pytest.approx(min(xs), abs=tol)
    assert max(p[0] for p in refilled) == pytest.approx(max(xs), abs=tol)
    assert min(p[1] for p in refilled) == pytest.approx(min(ys), abs=tol)
    assert max(p[1] for p in refilled) == pytest.approx(max(ys), abs=tol)
    corners = 4.0 * (1.0 - math.pi / 4.0) * 0.125 ** 2      # 0.0134 mm2
    perimeter = 2.0 * (max(xs) - min(xs) + max(ys) - min(ys))
    lost = _area(stored) - _area(refilled)
    assert 0.0 < lost <= 2.0 * corners + tol * perimeter


# --- the nets -------------------------------------------------------------------

def test_single_piece_kinds_keep_one_signal_net(tmp_path: Path):
    for name in ("transformer", "stub_notch", "single_stub"):
        result, info, out = _emit(name, tmp_path)
        assert {t["net"] for t in result["geometry"]["traces"]} == {"SIG"}
        assert info["nets"] == {"SIG": 1, "GND": 2}
        assert '(net 1 "SIG")' in out.read_text()


@pytest.mark.parametrize("name", ["bandpass", "bandpass_5pct"])
def test_each_piece_of_the_bandpass_is_its_own_net(name, tmp_path: Path):
    """The input feed with the strip it runs into, each resonator (the lower
    strip of one section with the upper strip of the next), and the output:
    n + 2 nets for n resonators, each ONE connected piece of copper."""
    result, info, out = _emit(name, tmp_path)
    by_net: dict = {}
    for t in result["geometry"]["traces"]:
        by_net.setdefault(t["net"], []).append(t["role"])
    assert by_net == {
        "SIG_IN": ["feed_in", "strip_1_upper"],
        "RES1": ["strip_1_lower", "strip_2_upper"],
        "RES2": ["strip_2_lower", "strip_3_upper"],
        "RES3": ["strip_3_lower", "strip_4_upper"],
        "SIG_OUT": ["strip_4_lower", "feed_out"],
    }
    assert info["nets"] == {"SIG_IN": 1, "RES1": 2, "RES2": 3, "RES3": 4,
                            "SIG_OUT": 5, "GND": 6}
    text = out.read_text()
    for net, number in info["nets"].items():
        assert f'(net {number} "{net}")' in text
    assert '(zone (net 6) (net_name "GND")' in text
    # the two strips of a net touch end to end; strips of two nets never do
    rect = {t["role"]: de._strip_rect(t) for t in result["geometry"]["traces"]}
    for first, second in by_net.values():
        a, b = rect[first], rect[second]
        assert a[2] == b[0] and a[1] < b[3] and b[1] < a[3]
    assert min(de._piece_spacing(result["geometry"]["traces"]).values()) > 0.1


def test_a_plan_trace_on_gnd_shares_the_pours_net(tmp_path: Path):
    """The emitter's net table: the plan's nets in the order it first names
    them, then GND — also when a trace is on GND itself."""
    traces = [{"start": [5.0, 0.0], "end": [15.0, 0.0], "width": 1.0,
               "net": "A", "role": "a"},
              {"start": [5.0, 3.0], "end": [15.0, 3.0], "width": 1.0,
               "net": "GND", "role": "guard"},
              {"start": [5.0, 6.0], "end": [15.0, 6.0], "width": 1.0,
               "net": "B", "role": "b"}]
    assert de._net_table(traces) == {"A": 1, "B": 2, "GND": 3}
    result = {"geometry": {"board_l_mm": 20.0, "board_w_mm": 16.0,
                           "centre_y_frac": 0.3, "traces": traces, "ports": []},
              "stackup": {"height_mm": 1.53, "eps_r": 4.5, "copper_mm": 0.035,
                          "loss_tangent": None, "material": None}}
    info = emit_microstrip_board(result, tmp_path / "three.kicad_pcb")
    assert info["nets"] == {"A": 1, "B": 2, "GND": 3}
    text = (tmp_path / "three.kicad_pcb").read_text()
    assert text.count('(layer "F.Cu") (net 3)') == 3      # segment + 2 ends

