"""SR-3323 — Trouting is told the board's plane layers, and ``best`` vetoes an arm
that splits a plane.

Trouting's ``--plane-cost`` prices ITS plane layers unless they are named: one
per poured net, the lowest layer within 10 % of the net's biggest pour. On
solar_charger that is ``B.Cu`` (GND pours every layer), so ~950 mm of signal
went into In1/In2 and the bottom layer was the one priced. The adapter names
``detect_plane_layers``'s layers with ``--plane-layers`` (Trouting 0.5.1,
SR-147; until then a shim patched ``Board.find_planes``).

Hermetic but for ``test_trouting_routes_a_board_with_renamed_planes``, which runs
the real router and skips where it is not installed (hosted CI). The bench runs are
``design/router_bench/2026-12-07-3323-*.md`` and the SR-147 re-bench.
"""
from __future__ import annotations

import argparse
import re
from pathlib import Path

import pytest
from silkroute.route.autorouter import engines, external
from silkroute.route.autorouter.plane_layers import layer_user_names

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
_PAD = """\t(footprint "t:P"
\t\t(layer "F.Cu")
\t\t(at {x} {y})
\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))
\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu") (net 2 "SIG"))
\t)
"""
#: Two pads of one net, both inner layers planes with a user name (#611).
ROUTABLE = """(kicad_pcb
\t(version 20241229)
\t(generator "pcbnew")
\t(general (thickness 1.6))
\t(paper "A4")
\t(layers
\t\t(0 "F.Cu" signal)
\t\t(4 "In1.Cu" power "In1.Cu.GND")
\t\t(6 "In2.Cu" power "In2.Cu.VCC")
\t\t(2 "B.Cu" signal)
\t\t(5 "F.SilkS" user)
\t\t(25 "Edge.Cuts" user)
\t)
\t(net 0 "")
\t(net 1 "GND")
\t(net 2 "SIG")
""" + _PAD.format(x=5, y=5, ref="R1") + _PAD.format(x=15, y=10, ref="R2") + """\t(gr_rect
\t\t(start 0 0) (end 20 15)
\t\t(stroke (width 0.1) (type solid)) (fill no) (layer "Edge.Cuts")
\t)
)
"""
BOARD_2L = BOARD_4L.replace('\t\t(4 "In1.Cu" power)\n\t\t(6 "In2.Cu" signal)\n', "")


# ------------------------------------------------------------- the adapter

def test_trouting_argv_names_the_board_s_plane_layers(tmp_path):
    """Trouting itself takes the layers (``--plane-layers``), next to the price."""
    spec = external.external_spec("trouting")
    assert spec.argv[:2] == ("{python}", "{exe}")
    assert spec.argv[spec.argv.index("--plane-cost") + 1] == "1000"
    assert "--plane-layers={plane_layers}" in spec.argv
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


# ------------------------------------------------- renamed layers (#611)

def _named(in1: str, in2: str | None = None) -> str:
    """BOARD_4L with In1 (and In2, as a second plane) given a user name, as KiCad writes it."""
    text = BOARD_4L.replace('(4 "In1.Cu" power)', f'(4 "In1.Cu" power "{in1}")')
    return text if in2 is None else text.replace(
        '(6 "In2.Cu" signal)', f'(6 "In2.Cu" power "{in2}")')


def _plane_arg(pcb: Path) -> tuple[list[str], dict]:
    """The names Trouting would parse off the adapter's argv, and the prepared values."""
    spec = external.external_spec("trouting")
    values = spec.prepare(pcb, pcb.parent, {})
    tok = next(a for a in spec.argv if "{plane_layers}" in a)
    ap = argparse.ArgumentParser()
    ap.add_argument("--plane-layers")
    text = ap.parse_args(external._fill((tok,), values)).plane_layers
    return [n.strip() for n in text.split(",") if n.strip()], values


@pytest.mark.parametrize(("in1", "in2", "want"), [
    ("In1.Cu.GND", "In2.Cu.VCC", ["In1.Cu.GND", "In2.Cu.VCC"]),
    ("GND", None, ["GND"]),
    ("Masse Ø", "PWR plane", ["Masse Ø", "PWR plane"]),
    ("-5V", None, ["-5V"]),                    # not an option of Trouting's
    (r"a\\b", None, ["a\\b"]),                 # KiCad escapes a backslash in the file
])
def test_a_renamed_plane_layer_is_named_as_trouting_knows_it(tmp_path, in1, in2, want):
    """pcbnew's GetLayerName is the user name when there is one; a canonical name
    made Trouting exit 1 before routing (49 of 123 PCBench boards rename a layer)."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_named(in1, in2))
    names, values = _plane_arg(pcb)
    assert names == want
    assert "plane_layers_not_named" not in values


@pytest.mark.parametrize("name", ["GND, PWR", " GND "])
def test_a_name_the_option_cannot_carry_costs_its_price_not_the_board(tmp_path, name):
    """The option is a comma list whose items Trouting strips. Such a layer goes
    unpriced and the result says so; the rest are still named."""
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(_named(name, "VCC"))
    names, values = _plane_arg(pcb)
    assert names == ["VCC"]
    assert values["plane_layers_not_named"] == ["In1.Cu"]
    rep = external._plane_report(pcb, tmp_path / "none", {}, priced=True, unpriced=["In1.Cu"])
    assert rep["unrestricted_reason"].endswith("cannot be given their names: In1.Cu")


def test_layer_user_names_reads_only_the_renamed_copper_layers():
    text = _named("GND").replace('\t\t(2 "B.Cu" signal)\n',
                                 '\t\t(2 "B.Cu" signal)\n\t\t(5 "F.SilkS" user "F.Silkscreen")\n')
    assert layer_user_names(text) == {"In1.Cu": "GND"}
    assert layer_user_names(BOARD_4L) == {}
    assert layer_user_names("") == {}
    assert layer_user_names(_named("")) == {}          # pcbnew answers In1.Cu
    assert layer_user_names(_named(r"a\nb")) == {"In1.Cu": "a\nb"}


def test_trouting_routes_a_board_with_renamed_planes(tmp_path):
    """The real router, end to end: a board comes back, the planes were named, and
    the file keeps the canonical and the user names."""
    be = external.make_backend(external.external_spec("trouting"))
    ok, why = be.available()
    if not ok:
        pytest.skip(why)
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(ROUTABLE)
    out = tmp_path / "out.kicad_pcb"
    res = be.route_pcb(pcb, out, options={"jobs": 1, "tries": 1}, timeout_s=240)
    assert res.ok, (res.reason, res.log[-800:])
    assert "plane layers: In1.Cu.GND, In2.Cu.VCC" in res.log
    text = out.read_text()
    assert re.search(r'\(4 "In1\.Cu" \w+ "In1\.Cu\.GND"\)', text)
    assert "(segment" in text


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
