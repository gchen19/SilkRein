"""SR-2955 — ``report_bga_escape``'s signal-layers estimate, and its null on UFBGA-81.

The estimate counted the tracks per layer that pass each ring of through vias.
On the 0.5 mm UFBGA-81 fixture ring 3 is the 3x3 ring round the centre ball:
all eight sites carry a via-in-pad (four GND, four signals) and 0 tracks fit
between two vias a pitch apart (pitch - via = 0.2 mm against track + 2 x
clearance = 0.3). A through via stands on every layer, so the centre signal
(E5, PC8) is shut in on all of them and no layer count lets it out. The
estimate used to say only ``null`` / ``fits: None``. It now says
``estimate: "walled"``, ``fits: False``, names the ring and the trapped ball,
estimates the rest, and the report warns.

The comparison with routed boards is
``design/router_bench/2026-11-26-2955-bga-layers-estimate.md``: the fixtures'
estimates are pinned here so that a change to them has to re-open that record.
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring.pcb.bga_escape import _layers_estimate, report_bga_escape, summarize

from .test_bga_escape_2550 import _stock

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"
_fixtures = pytest.mark.skipif(not _stock(),
                               reason="KiCad stock libraries / kicad-cli not installed")
# what the SR-2549 bench builds (GND on In1, +3V3 on In2)
_BENCH_KW = {"generate_pours": True, "pour_power_planes": True, "pour_thermal": False}


# --- 1. the arithmetic, on a synthetic lattice ----------------------------------

def _nom(m: int, *, track=0.1, clearance=0.1, via=0.3) -> dict:
    return {"rules": {"track": track, "clearance": clearance, "via": via},
            "channel": {"tracks": 0}, "tracks_between_vias": m}


def _rows(n: int, plane: set[tuple[int, int]] = frozenset()) -> list[dict]:
    """An n x n field, every ball netted; ring 0 leaves on the top layer, every
    deeper ball takes a via in its pad."""
    rows = []
    for i in range(n):
        for j in range(n):
            ring = min(i, j, n - 1 - i, n - 1 - j)
            rows.append({"pad": f"{chr(65 + i)}{j + 1}", "net": f"N{i}_{j}", "ring": ring,
                         "plane_net": (i, j) in plane,
                         "method": "top_layer" if ring == 0 else "via_in_pad"})
    return rows


def test_a_full_ring_of_vias_with_no_track_between_them_is_a_wall():
    lay = _layers_estimate(_rows(5), _nom(0), 0.5, (5, 5), ["F.Cu", "In1.Cu", "B.Cu"],
                           ["In1.Cu"], "F.Cu")
    assert lay["estimate"] == "walled" and lay["fits"] is False
    assert lay["signal_layers_needed"] is None
    w = lay["walled"]
    assert (w["ring"], w["sites"], w["vias"], w["trapped"]) == (1, 8, 8, ["C3"])
    assert w["binding"] == {"rule": "track_width + 2 x clearance between two vias a pitch apart",
                            "need_mm": 0.3, "pitch_minus_via_mm": 0.2}
    # ring 0 passes the eight ring-1 signals on one via layer: 1 + 1
    assert lay["signal_layers_needed_for_the_rest"] == 2
    assert "ring 1" in lay["reason"] and "C3" in lay["reason"]
    assert "any number of layers" in lay["reason"]


def test_the_outermost_wall_shuts_in_everything_inside_it():
    lay = _layers_estimate(_rows(7), _nom(0), 0.5, (7, 7), ["F.Cu", "In1.Cu", "B.Cu"],
                           [], "F.Cu")
    assert lay["walled"]["ring"] == 1
    assert len(lay["walled"]["trapped"]) == 9          # ring 2 (8) and the centre
    assert lay["signal_layers_needed_for_the_rest"] == 2


def test_one_track_between_two_vias_opens_the_wall():
    lay = _layers_estimate(_rows(5), _nom(1), 0.5, (5, 5), ["F.Cu", "In1.Cu", "B.Cu"],
                           ["In1.Cu"], "F.Cu")
    assert lay["estimate"] == "formed" and "walled" not in lay and "reason" not in lay
    assert lay["signal_layers_needed"] == 2 and lay["fits"] is True


def test_a_free_site_in_the_ring_opens_the_wall():
    rows = [r for r in _rows(5) if r["pad"] != "B2"]   # depopulated corner of ring 1
    lay = _layers_estimate(rows, _nom(0), 0.5, (5, 5), ["F.Cu", "B.Cu"], [], "F.Cu")
    assert lay["estimate"] == "formed" and lay["signal_layers_needed"] == 2
    (c1,) = [c for c in lay["cuts"] if c["ring"] == 1]
    assert (c1["vias"], c1["capacity_per_layer"]) == (7, 2)


def test_a_plane_ball_inside_the_wall_is_not_trapped():
    lay = _layers_estimate(_rows(5, plane={(2, 2)}), _nom(0), 0.5, (5, 5),
                           ["F.Cu", "In1.Cu", "B.Cu"], ["In1.Cu"], "F.Cu")
    # nothing behind ring 1 needs to leave: no wall, no cut there
    assert lay["estimate"] == "formed" and lay["signal_layers_needed"] == 2
    assert all(c["ring"] == 0 for c in lay["cuts"])


def test_a_walled_estimate_counts_its_plane_vias():
    lay = _layers_estimate(_rows(5, plane={(1, 1), (1, 3), (3, 1), (3, 3)}), _nom(0), 0.5,
                           (5, 5), ["F.Cu", "In1.Cu", "B.Cu"], ["In1.Cu"], "F.Cu")
    assert (lay["walled"]["vias"], lay["walled"]["plane_vias"]) == (8, 4)


# --- 2. the SR-2549 fixtures, as the bench builds them ----------------------------

def _bench_board(name: str, tmp: Path) -> tuple[dict, Path]:
    spec = json.loads((_FX / f"{name}.spec.json").read_text())
    res = pb.build_project(spec, tmp, project_name=name, schematic=False, **_BENCH_KW)
    assert res["ok"], res.get("error")
    return spec, Path(res["files"]["pcb"])


@_fixtures
@pytest.mark.parametrize("name, needed, available, fits", [
    ("bga100_stm32f103", 2, 2, True),
    ("bga216_stm32f429_sdram", 2, 4, True),
])
def test_the_estimate_on_the_0p8mm_fixtures(name, needed, available, fits, tmp_path):
    spec, pcb = _bench_board(name, tmp_path)
    (u1,) = report_bga_escape(pcb, spec=spec)["parts"]
    lay = u1["layers"]
    assert lay["estimate"] == "formed"
    assert (lay["signal_layers_needed"], lay["signal_layers_available"], lay["fits"]) == (
        needed, available, fits)
    assert lay["plane_layers"] == ["In1.Cu", "In2.Cu"]


@_fixtures
def test_ufbga81_is_walled_at_ring_3_and_the_report_says_so(tmp_path):
    spec, pcb = _bench_board("ufbga81_stm32u073_hdi", tmp_path)
    rep = report_bga_escape(pcb, spec=spec)
    (u1,) = rep["parts"]
    lay = u1["layers"]
    assert lay["estimate"] == "walled" and lay["fits"] is False
    assert lay["signal_layers_needed"] is None
    assert lay["signal_layers_needed_for_the_rest"] == 2
    assert lay["signal_layers_available"] == 4
    w = lay["walled"]
    assert (w["ring"], w["sites"], w["vias"], w["plane_vias"]) == (3, 8, 8, 4)
    assert (w["trapped"], w["trapped_nets"]) == (["E5"], ["PC8"])
    (warn,) = [x for x in rep["warnings"] if x["method"] == "layers"]
    assert warn["pads"] == ["E5"] and "any number of layers" in warn["message"]
    assert "U1 (0.5 mm pitch" in warn["message"]
    s = summarize(rep)["parts"][0]["layers"]
    assert s["estimate"] == "walled" and s["signal_layers_needed_for_the_rest"] == 2
    json.dumps(rep)


@_fixtures
def test_kicad_drc_agrees_the_wall_has_no_gap_on_an_inner_layer(tmp_path):
    """The oracle for the wall: stamp the nine via-in-pads (ring 3 and E5) at the
    class's via, then run one PC8 track on In3.Cu out through the widest gap the
    ring has (between two adjacent vias, a pitch apart). The vias alone are
    clean; the track is not, and KiCad's measured gap is the wall's arithmetic
    (half a pitch - via/2 - track/2 = 0.05 mm against 0.10)."""
    from kicad_mcp.cli import KiCadCli

    from .test_bga_escape_2550 import _errors

    spec, pcb = _bench_board("ufbga81_stm32u073_hdi", tmp_path)
    (u1,) = report_bga_escape(pcb, spec=spec)["parts"]
    rows = {r["pad"]: r for r in u1["rows"]}
    rs = u1["nominal"]["Default"]["rules"]
    ring3 = [r for r in rows.values() if r["ring"] == 3]
    assert len(ring3) == 8 and rows["E5"]["net"] == "PC8"

    def via(r):
        x, y = r["at"]
        return (f'\t(via (at {x:.6f} {y:.6f}) (size {rs["via"]}) (drill {rs["drill"]}) '
                f'(layers "F.Cu" "B.Cu") (net "{r["net"]}"))\n')

    (cx, cy), (ax, ay), (bx, by) = rows["E5"]["at"], rows["D4"]["at"], rows["D5"]["at"]
    gx, gy = (ax + bx) / 2, (ay + by) / 2              # the gap between D4 and D5
    ox, oy = gx + 6 * (gx - cx), gy + 6 * (gy - cy)    # on out, past the field
    track = "".join(
        f'\t(segment (start {p[0]:.6f} {p[1]:.6f}) (end {q[0]:.6f} {q[1]:.6f}) '
        f'(width {rs["track"]}) (layer "In3.Cu") (net "PC8"))\n'
        for p, q in (((cx, cy), (gx, gy)), ((gx, gy), (ox, oy))))
    text = pcb.read_text()
    body = text[:text.rstrip().rfind(")")] + "".join(via(r) for r in [*ring3, rows["E5"]])
    cli = KiCadCli()

    pcb.write_text(body + ")\n")
    vias_only = cli.drc(pcb, report_path=tmp_path / "vias.json", schematic_parity=False).report
    assert not _errors(vias_only, "Via ["), _errors(vias_only, "Via [")

    pcb.write_text(body + track + ")\n")
    drc = cli.drc(pcb, report_path=tmp_path / "track.json", schematic_parity=False).report
    on_track = _errors(drc, "Track [PC8]")
    # KiCad names the copper rule (the worse one) for each via the track passes
    # KiCad's item order within a violation is not stable (CI lists the track first)
    def via_of(e):
        return next((i for i in e["items"] if i.startswith("Via [")), None)

    copper = [e for e in on_track if e["type"] == "clearance"]
    by_via = {via_of(e) for e in copper}
    assert {f"Via [{rows['D4']['net']}] on F.Cu - B.Cu",
            f"Via [{rows['D5']['net']}] on F.Cu - B.Cu"} <= by_via, on_track
    assert all(e["actual"] < rs["clearance"] for e in copper), on_track
    # run_drc passes --all-track-errors (SR-3423), so every segment x via pair is named
    # (both segments against both vias, where a bare kicad-cli left the outer segment
    # at its first via) and each pair's hole_clearance rides along with its copper one
    assert {e["type"] for e in on_track} == {"clearance", "hole_clearance"}, on_track
    assert ({tuple(sorted(e["items"])) for e in on_track if e["type"] == "hole_clearance"}
            == {tuple(sorted(e["items"])) for e in copper}), on_track
    # where the two segments meet in the gap, half a pitch from each via centre: the
    # segment that only reaches the gap is that far from the via it does not pass
    d4 = [e["actual"] for e in copper
          if (via_of(e) or "").startswith(f"Via [{rows['D4']['net']}]")]
    assert len(d4) == 2, on_track
    assert max(d4) == pytest.approx(0.25 - rs["via"] / 2 - rs["track"] / 2, abs=2e-3)
