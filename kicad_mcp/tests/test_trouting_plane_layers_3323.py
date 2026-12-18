"""SR-3323 — Trouting is told the board's plane layers, and ``best`` vetoes an arm
that splits a plane.

Trouting's ``--plane-cost`` prices ITS plane layers unless they are named: one
per poured net, the lowest layer within 10 % of the net's biggest pour. On
solar_charger that is ``B.Cu`` (GND pours every layer), so ~950 mm of signal
went into In1/In2 and the bottom layer was the one priced. The adapter names
``detect_plane_layers``'s layers with ``--plane-layers`` (Trouting 0.5.1,
SR-147; until then a shim patched ``Board.find_planes``).

Hermetic; the real runs are ``design/router_bench/2026-12-07-3323-*.md`` and the
SR-147 re-bench.
"""
from __future__ import annotations

from pathlib import Path

import pytest
from silkroute.route.autorouter import engines, external

BOARD_4L = """(kicad_pcb
\t(version 20241229)
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(4 "In1.Cu" power)
\t\t(6 "In2.Cu" signal)
\t\t(2 "B.Cu" signal)
\t)
\t(net 0 "")
\t(net 1 "GND")
)
"""
BOARD_2L = BOARD_4L.replace('\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" signal)\n', "")


# ------------------------------------------------------------- the adapter

def test_trouting_argv_names_the_board_s_plane_layers(tmp_path):
    """Trouting itself takes the layers (``--plane-layers``), next to the price."""
    spec = external.external_spec("trouting")
    assert spec.argv[:2] == ("{python}", "{exe}")
    assert spec.argv[spec.argv.index("--plane-cost") + 1] == "1000"
    assert spec.argv[spec.argv.index("--plane-layers") + 1] == "{plane_layers}"
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD_4L)
    assert spec.prepare(pcb, tmp_path, {}) == {"plane_layers": "In1.Cu"}
    assert spec.prepare(pcb, tmp_path, {"allow_plane_layer_routing": True})["plane_layers"] == ""
    pcb.write_text(BOARD_2L)
    assert spec.prepare(pcb, tmp_path, {})["plane_layers"] == ""


def test_the_shim_is_gone():
    """SR-147: Trouting 0.5.1 names the layers itself; nothing patches it now."""
    here = Path(external.__file__).parent
    assert not (here / "trouting_planes_shim.py").exists()
    assert not hasattr(external, "TROUTING_SHIM")
    assert external.PINNED_TROUTING_COMMIT.startswith("f9c630f")


def test_a_priced_route_says_so_in_the_plane_report(tmp_path):
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(BOARD_4L)
    priced = external._plane_report(pcb, pcb, {}, priced=True)
    assert "priced" in priced["unrestricted_reason"]
    assert "not steered" in external._plane_report(pcb, pcb, {})["unrestricted_reason"]


# ------------------------------------------------------------------- best

def _arm(unc, errs, vias, *, plane_sig=0, allow=False):
    return {"ok": True, "unconnected_after": unc, "vias": vias, "track_mm": 10.0,
            "drc_errors_by_type": {"clearance": errs} if errs else {},
            "plane_layers": {"signal_segments_on_plane_layers": plane_sig,
                             "allow_plane_layer_routing": allow}}


def test_best_vetoes_an_arm_that_splits_a_plane():
    """The SR-3297 solar_charger shape: Trouting 0u/0e with 413 signal segments
    in the planes must not beat a clean board, however many vias that has."""
    winner, census = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=413),
        "freerouting": _arm(0, 0, 900)})
    assert winner == "freerouting"
    assert census["trouting"]["plane_veto"] is True
    assert census["freerouting"]["plane_veto"] is False


def test_vetoed_arms_still_compete_on_the_m5_key():
    """Every arm vetoed (plane cut or DRC errors): the M5 order decides, as
    SR-1721 does when every arm has errors."""
    winner, _ = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=5),
        "krt": _arm(14, 81, 316),
        "freerouting": _arm(121, 16, 1)})
    assert winner == "trouting"


def test_opting_in_to_plane_routing_lifts_the_veto():
    winner, census = engines.select_best({
        "trouting": _arm(0, 0, 300, plane_sig=413, allow=True),
        "freerouting": _arm(0, 0, 900, allow=True)})
    assert winner == "trouting" and census["trouting"]["plane_veto"] is False


@pytest.mark.parametrize("plane_layers", [None, {}, {"signal_segments_on_plane_layers": None}])
def test_no_plane_report_is_no_veto(plane_layers):
    res = _arm(0, 0, 1)
    res["plane_layers"] = plane_layers
    assert engines.plane_veto(res) is False
    assert engines.selection_key((0, 0, 1, 1.0), res) == engines.fab_key((0, 0, 1, 1.0))
