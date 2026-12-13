"""SR-516 — the reference-plane slot-crossing detector.

The missing middle between the SR-91 field oracle and
``add_return_path_vias``: foreign copper routed ON a signal's reference layer
carves a clearance slot through the return pour where it crosses under the
trace (the SR-477 defect — solar_charger MCU_LPUART_TX's +14 % τ excess was +5V
on In2.Cu directly under it, invisible to every shipped check). Geometry-only
detector: synthetic fixtures pin the predicate; the solar_charger test pins
the real-board finding that motivated the issue.
"""
from __future__ import annotations

from pathlib import Path

import pytest

from kicad_mcp.analysis.pdn import find_reference_plane_crossings

REPO = Path(__file__).resolve().parents[2]
SOLAR_PCB = REPO / "solar_charger" / "solar_charger.kicad_pcb"

_LAYERS = ('\t(layers (0 "F.Cu" signal) (4 "In1.Cu" power) (6 "In2.Cu" power) '
           '(31 "B.Cu" signal) (44 "Edge.Cuts" user))')


def _board(path: Path, *, sig=((5, 10), (25, 10)), sig_layer="F.Cu",
           offenders=(), zone_clearance=None,
           gnd_zones=(("In1.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),)) -> Path:
    """Board with a SIG trace, GND pours, and offender tracks.

    ``offenders`` = ``(net_name, layer, width, (x0, y0), (x1, y1))`` tuples;
    offender nets are auto-registered after GND."""
    (x0, y0), (x1, y1) = sig
    clr = f" (connect_pads (clearance {zone_clearance}))" if zone_clearance else ""
    zones = "\n".join(
        f'\t(zone (net 2) (net_name "GND") (layers "{ly}") '
        f'(uuid "00000000-0000-0000-0000-{i:012d}"){clr} '
        f'(polygon (pts {" ".join(f"(xy {x} {y})" for x, y in poly)})))'
        for i, (ly, poly) in enumerate(gnd_zones))
    onets: dict[str, int] = {"HS_SIG": 1, "GND": 2}      # pre-seeded board nets
    olines = []
    for k, (net, ly, w, (ox0, oy0), (ox1, oy1)) in enumerate(offenders):
        nid = onets.setdefault(net, 1 + max(onets.values()))
        olines.append(
            f'\t(segment (start {ox0} {oy0}) (end {ox1} {oy1}) (width {w}) '
            f'(layer "{ly}") (net {nid}) '
            f'(uuid "00000000-0000-0000-0000-0000000000b{k}"))')
    ntable = "".join(f'\t(net {nid} "{net}")\n' for net, nid in onets.items()
                     if nid > 2)
    path.write_text(
        "(kicad_pcb\n\t(version 20241229)\n\t(generator \"t\")\n"
        "\t(general (thickness 1.6))\n\t(paper \"A4\")\n"
        f"{_LAYERS}\n"
        "\t(net 0 \"\")\n\t(net 1 \"HS_SIG\")\n\t(net 2 \"GND\")\n"
        f"{ntable}"
        f'\t(segment (start {x0} {y0}) (end {x1} {y1}) (width 0.2) '
        f'(layer "{sig_layer}") (net 1) (uuid "00000000-0000-0000-0000-0000000000a1"))\n'
        + ("".join(line + "\n" for line in olines))
        + f"{zones}\n"
        "\t(gr_rect (start 0 0) (end 40 20) (stroke (width 0.1) (type solid))"
        " (layer \"Edge.Cuts\"))\n)\n")
    return path


def test_foreign_track_crossing_flagged(tmp_path):
    """A +5V track on the In1.Cu reference crossing under the F.Cu trace is a
    slot crossing: right point, right offender, slot = width + 2·clearance,
    detour = crossing → nearest end of the offender run."""
    pcb = _board(tmp_path / "b.kicad_pcb",
                 offenders=(("+5V", "In1.Cu", 0.3, (15, 4), (15, 16)),))
    res = find_reference_plane_crossings(pcb, ["HS_SIG"])
    assert res["ok"] and len(res["crossings"]) == 1
    c = res["crossings"][0]
    assert c["net"] == "HS_SIG" and c["offender_net"] == "+5V"
    assert c["ref_layer"] == "In1.Cu" and c["layer"] == "F.Cu"
    assert c["at"] == [15.0, 10.0]
    assert c["slot_width_mm"] == pytest.approx(0.3 + 2 * 0.5)   # default carve
    assert c["detour_mm"] == pytest.approx(6.0)                 # to (15, 4)/(15, 16)
    assert c["est_delay_ps"] and c["severity"] == "high"


def test_zone_clearance_drives_slot_width(tmp_path):
    """The pour's own clearance is the carve half-width when it is declared."""
    pcb = _board(tmp_path / "b.kicad_pcb", zone_clearance=0.25,
                 offenders=(("+5V", "In1.Cu", 0.2, (15, 4), (15, 16)),))
    res = find_reference_plane_crossings(pcb, ["HS_SIG"])
    assert res["crossings"][0]["slot_width_mm"] == pytest.approx(0.2 + 2 * 0.25)


def test_no_crossing_cases(tmp_path):
    """Negative controls: same-net offender (the layer-change case the fixer
    owns), a reference-net track (no carve — it merges with the pour), an
    offender OFF the pour, a parallel under-run, and a crossing on a
    NON-adjacent layer are all silent."""
    # same net as the signal
    pcb = _board(tmp_path / "a.kicad_pcb",
                 offenders=(("HS_SIG", "In1.Cu", 0.2, (15, 4), (15, 16)),))
    assert find_reference_plane_crossings(pcb, ["HS_SIG"])["crossings"] == []
    # GND itself routed on the reference layer
    pcb = _board(tmp_path / "b.kicad_pcb",
                 offenders=(("GND", "In1.Cu", 0.2, (15, 4), (15, 16)),))
    assert find_reference_plane_crossings(pcb, ["HS_SIG"])["crossings"] == []
    # crossing outside the pour outline (pour ends at x=12)
    pcb = _board(tmp_path / "c.kicad_pcb",
                 gnd_zones=(("In1.Cu", [(2, 2), (12, 2), (12, 18), (2, 18)]),),
                 offenders=(("+5V", "In1.Cu", 0.2, (15, 4), (15, 16)),))
    assert find_reference_plane_crossings(pcb, ["HS_SIG"])["crossings"] == []
    # parallel under-run (collinear, never transversal)
    pcb = _board(tmp_path / "d.kicad_pcb",
                 offenders=(("+5V", "In1.Cu", 0.2, (6, 10), (24, 10)),))
    assert find_reference_plane_crossings(pcb, ["HS_SIG"])["crossings"] == []
    # offender two layers down (In2.Cu is not adjacent to F.Cu)
    pcb = _board(tmp_path / "e.kicad_pcb",
                 gnd_zones=(("In1.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)]),
                            ("In2.Cu", [(2, 2), (38, 2), (38, 18), (2, 18)])),
                 offenders=(("+5V", "In2.Cu", 0.2, (15, 4), (15, 16)),))
    assert find_reference_plane_crossings(pcb, ["HS_SIG"])["crossings"] == []


def test_loop_offender_has_unbounded_detour(tmp_path):
    """An offender run with no free end (a ring) leaves the return no short way
    around: detour None, severity high — the measured worst case (SR-477 H pt 3)."""
    ring = (("+5V", "In1.Cu", 0.2, (13, 6), (17, 6)),
            ("+5V", "In1.Cu", 0.2, (17, 6), (17, 14)),
            ("+5V", "In1.Cu", 0.2, (17, 14), (13, 14)),
            ("+5V", "In1.Cu", 0.2, (13, 14), (13, 6)))
    pcb = _board(tmp_path / "b.kicad_pcb", offenders=ring)
    res = find_reference_plane_crossings(pcb, ["HS_SIG"])
    assert res["crossings"], "ring crossings expected"
    c = res["crossings"][0]
    assert c["detour_mm"] is None and c["est_delay_ps"] is None
    assert c["severity"] == "high"


def test_detour_walks_the_connected_run(tmp_path):
    """Detour follows the offender's CONNECTED run, not just the crossed
    segment — an L-shaped run's nearest end is around the corner."""
    pcb = _board(tmp_path / "b.kicad_pcb",
                 offenders=(("+5V", "In1.Cu", 0.2, (15, 8), (15, 16)),
                            ("+5V", "In1.Cu", 0.2, (15, 8), (11, 8)),))
    res = find_reference_plane_crossings(pcb, ["HS_SIG"])
    c = res["crossings"][0]
    assert c["at"] == [15.0, 10.0]
    # up: 6 mm to (15,16); down-then-left: 2 + 4 = 6 mm to (11,8) — tie at 6.
    assert c["detour_mm"] == pytest.approx(6.0)


def test_default_scan_and_scoping(tmp_path):
    """Default scan covers every non-reference net; unknown names warn."""
    pcb = _board(tmp_path / "b.kicad_pcb",
                 offenders=(("+5V", "In1.Cu", 0.3, (15, 4), (15, 16)),))
    res = find_reference_plane_crossings(pcb)
    assert [c["net"] for c in res["crossings"]] == ["HS_SIG"]
    res2 = find_reference_plane_crossings(pcb, ["NOPE"])
    assert res2["crossings"] == [] and res2["warnings"]


@pytest.mark.skipif(not SOLAR_PCB.exists(), reason="solar_charger PCB missing")
def test_solar_charger_lpuart_reference_is_clean_after_559():
    """SR-559 regression pin — the defect this detector was built to find is GONE.

    Until SR-559 this asserted the *presence* of the SR-477 ground truth:
    MCU_LPUART_TX (B.Cu) crossed a +5V trace routed on its In2.Cu reference at
    x≈143.2, and MCU_LPUART_RX crossed the same run 0.4 mm away at y=107.35.
    That +5V run was a leaf stub to a DNP breakout header (J8) that happened to
    cross the whole MCU signal field on the reference plane; SR-559 moved it onto
    B.Cu around the board edge, so both corridors are now clean.

    Keep this asserting *emptiness* — a re-crossing here is the return-path
    regression SR-477 spent a multi-phase FDTD investigation measuring.

    SR-2618 swapped the pair at U1 (TX now on pad 22, RX on pad 21). RX then
    had to run inside U1's pad ring and crossed the +3V0 run on In2.Cu once,
    at (141.7, 106.1). SR-2751 took that run off the plane: R37 moved below TX,
    RX leaves pad 21 to the south, and the +3V0 feed to pad 24 / C37 now runs
    on B.Cu to R10.1. Both nets are clean again."""
    for net in ("MCU_LPUART_TX", "MCU_LPUART_RX"):
        res = find_reference_plane_crossings(SOLAR_PCB, [net])
        assert res["ok"], res
        assert res["crossings"] == [], (net, res["crossings"])


@pytest.mark.skipif(not SOLAR_PCB.exists(), reason="solar_charger PCB missing")
def test_solar_charger_real_board_positive():
    """The detector must still FIND a real slot on real geometry.

    SR-559 healed the LPUART corridor, so the assertion above is now an
    emptiness check — which a detector that silently returned ``[]`` would also
    pass. This keeps a real-board positive: TPS25810_FAULT_N runs on B.Cu over
    the In2.Cu pour, and a +3V0 track routed on that pour slots it at
    (128.45, 102.2) — the same defect class SR-477 measured, still shipped."""
    res = find_reference_plane_crossings(SOLAR_PCB, ["TPS25810_FAULT_N"])
    assert res["ok"], res
    hits = [c for c in res["crossings"]
            if c["ref_layer"] == "In2.Cu" and c["layer"] == "B.Cu"
            and c["offender_net"] == "+3V0"]
    assert hits, res["crossings"]
    c = hits[0]
    assert c["at"] == pytest.approx([128.45, 102.2], abs=0.1)
    assert c["severity"] == "high"
