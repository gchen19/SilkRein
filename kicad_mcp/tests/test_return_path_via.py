"""Phase 16 Thread C, slice 5 — return-path stitch via (targeted flavour).

Tests :func:`authoring.return_path.add_return_path_vias`, the post-route transform
the C5 grader points at: it pairs a GND stitch via to each high-speed *signal*
via so the return current can hop reference planes at a layer transition.

Fixtures mirror ``test_reference_plane_continuity.py``'s minimal board syntax (the
shape this repo's parsers accept): a net table, a signal trace + via, a GND pour,
and optional GND vias.
"""
from __future__ import annotations

import math
from pathlib import Path

from kicad_mcp.analysis.pdn import analyze_reference_plane_continuity
from kicad_mcp.authoring.return_path import add_return_path_vias

# 4-layer-ish table → copper order F.Cu, In1.Cu, In2.Cu, B.Cu.
_LAYERS = ('\t(layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" power) '
           '(31 "B.Cu" signal) (44 "Edge.Cuts" user))')


def _via(x, y, net, *, uid, layers=("F.Cu", "B.Cu")):
    return (f'\t(via (at {x} {y}) (size 0.6) (drill 0.3) '
            f'(layers "{layers[0]}" "{layers[1]}") (net {net}) '
            f'(uuid "00000000-0000-0000-0000-{uid:012d}"))')


def _board(
    path: Path, *,
    sig_vias=((15, 10),),          # signal vias (net 1)
    gnd_vias=(),                    # pre-existing GND vias (net 2)
    gnd_zones=(("In1.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),
               ("In2.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)])),
    with_gnd_net=True,
) -> Path:
    """Routed board: a SIG trace + ``sig_vias`` on net 1, GND pour(s), optional
    pre-existing GND vias on net 2."""
    nets = ['\t(net 0 "")', '\t(net 1 "HS_SIG")']
    if with_gnd_net:
        nets.append('\t(net 2 "GND")')
    zones = "\n".join(
        f'\t(zone (net 2) (net_name "GND") (layers "{ly}") '
        f'(uuid "00000000-0000-0000-0000-{1000 + i:012d}") '
        f'(polygon (pts {" ".join(f"(xy {x} {y})" for x, y in poly)})))'
        for i, (ly, poly) in enumerate(gnd_zones)) if with_gnd_net else ""
    sig_via_s = "\n".join(
        _via(x, y, 1, uid=100 + i) for i, (x, y) in enumerate(sig_vias))
    gnd_via_s = "\n".join(
        _via(x, y, 2, uid=200 + i) for i, (x, y) in enumerate(gnd_vias))
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        f"{_LAYERS}\n"
        + "\n".join(nets) + "\n"
        + '\t(segment (start 5 10) (end 25 10) (width 0.2) (layer "F.Cu") '
          '(net 1) (uuid "00000000-0000-0000-0000-0000000000a1"))\n'
        + (sig_via_s + "\n" if sig_via_s else "")
        + (gnd_via_s + "\n" if gnd_via_s else "")
        + (zones + "\n" if zones else "")
        + '\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid)) '
          '(layer "Edge.Cuts"))\n)\n')
    return path


def _count_vias_on_net(pcb: Path, net_id: int) -> int:
    """Re-parse the board and count vias on ``net_id`` (round-trip check)."""
    from kicad_mcp import sexpr
    doc = sexpr.load(pcb)
    n = 0
    for via in sexpr.find_all(doc, "via"):
        nref = sexpr.first(via, "net")
        if nref is not None and len(nref) >= 2 and int(nref[1]) == net_id:
            n += 1
    return n


def _via_positions(pcb: Path, net_id: int):
    from kicad_mcp import sexpr
    doc = sexpr.load(pcb)
    out = []
    for via in sexpr.find_all(doc, "via"):
        nref = sexpr.first(via, "net")
        at = sexpr.first(via, "at")
        if nref is not None and at is not None and int(nref[1]) == net_id:
            out.append((float(at[1]), float(at[2])))
    return out


# --- core behaviour --------------------------------------------------------


def test_signal_via_with_no_nearby_gnd_gets_one_via(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb", sig_vias=((15, 10),))
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"], radius_mm=0.5)
    assert res["ok"]
    assert res["signal_vias"] == 1
    assert res["added"] == 1
    assert res["skipped_existing"] == 0
    assert res["reference_net_id"] == 2
    # Exactly one GND via on the GND net, between the legal pitch of two
    # 0.6 mm vias at 0.2 mm clearance (0.8 mm) and the 2·radius_mm search edge.
    # #243: the old fixed +x site at 0.5 mm overlapped the signal via's copper.
    gnd_pts = _via_positions(out, 2)
    assert len(gnd_pts) == 1
    gx, gy = gnd_pts[0]
    assert 0.8 < math.hypot(gx - 15, gy - 10) <= 1.0 + 1e-6
    # +x runs along the signal's own F.Cu trace, so the companion is not there.
    assert abs(gy - 10) > 0.5
    assert res["skipped"] == []


def test_signal_via_with_existing_gnd_via_adds_none(tmp_path):
    # A GND via already sits 0.4mm away (< existing_ok_mm=0.6) → idempotent-ish.
    inp = _board(tmp_path / "in.kicad_pcb",
                 sig_vias=((15, 10),), gnd_vias=((15.4, 10),))
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"],
                               radius_mm=0.5, existing_ok_mm=0.6)
    assert res["added"] == 0
    assert res["skipped_existing"] == 1
    # Still exactly the one pre-existing GND via — none added.
    assert _count_vias_on_net(out, 2) == 1


def test_running_twice_is_idempotent(tmp_path):
    # First pass adds; a second pass over the output adds nothing (the GND via it
    # just placed now covers the signal via).
    inp = _board(tmp_path / "in.kicad_pcb", sig_vias=((15, 10),))
    mid = tmp_path / "mid.kicad_pcb"
    out = tmp_path / "out.kicad_pcb"
    r1 = add_return_path_vias(inp, mid, ["HS_SIG"], radius_mm=0.5, existing_ok_mm=0.6)
    assert r1["added"] == 1
    r2 = add_return_path_vias(mid, out, ["HS_SIG"], radius_mm=0.5, existing_ok_mm=0.6)
    assert r2["added"] == 0
    assert r2["skipped_existing"] == 1


def test_output_still_parses_and_gnd_via_count_increased(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb", sig_vias=((15, 10), (20, 10)))
    out = tmp_path / "out.kicad_pcb"
    before = _count_vias_on_net(inp, 2)
    res = add_return_path_vias(inp, out, ["HS_SIG"], radius_mm=0.5)
    assert res["added"] == 2
    after = _count_vias_on_net(out, 2)
    assert after == before + 2
    # Round-trips through the C5 grader without error (board still valid).
    grade = analyze_reference_plane_continuity(out, ["HS_SIG"])
    assert grade["ok"]


def test_no_gnd_net_is_graceful_noop(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb",
                 sig_vias=((15, 10),), with_gnd_net=False)
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"])
    assert res["ok"]
    assert res["added"] == 0
    assert res["reference_net_id"] is None
    assert res["warnings"]  # carries a clear warning
    # Output written and unchanged from input (no crash, valid board copy).
    assert out.read_text() == inp.read_text()


def test_determinism_same_input_same_output(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb", sig_vias=((15, 10), (20, 12)))
    out_a = tmp_path / "a.kicad_pcb"
    out_b = tmp_path / "b.kicad_pcb"
    add_return_path_vias(inp, out_a, ["HS_SIG"], radius_mm=0.5)
    add_return_path_vias(inp, out_b, ["HS_SIG"], radius_mm=0.5)
    assert out_a.read_text() == out_b.read_text()


def test_only_signal_net_vias_are_matched(tmp_path):
    # A via on an unrelated net (here reuse the GND net as a stand-in for "not a
    # signal net") must not trigger a stitch for itself.
    inp = _board(tmp_path / "in.kicad_pcb", sig_vias=((15, 10),),
                 gnd_vias=((30, 5),))  # GND via far from the signal via
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["HS_SIG"], radius_mm=0.5, existing_ok_mm=0.6)
    # The far GND via does not cover the signal via → one stitch added.
    assert res["signal_vias"] == 1
    assert res["added"] == 1
    # GND vias now: original far one + the new stitch.
    assert _count_vias_on_net(out, 2) == 2


def test_missing_signal_net_warns(tmp_path):
    inp = _board(tmp_path / "in.kicad_pcb")
    out = tmp_path / "out.kicad_pcb"
    res = add_return_path_vias(inp, out, ["NOT_A_NET"])
    assert res["added"] == 0
    assert any("NOT_A_NET" in w for w in res["warnings"])


def test_reexported_from_authoring_package():
    from kicad_mcp.authoring import add_return_path_vias as exported
    assert exported is add_return_path_vias
