"""SR-3051 — the generated USB-C receptacles have their cited parts' lands.

``usb_c_receptacle_usb2_16p`` cited the GCT USB4105 and drew something else:
CC1 on SBU2, D+ on D-, D- on D+, SBU1 on CC2 (one land each), VBUS 0.8 mm in,
the pegs 0.725 mm forward. Nothing said so, because both pad checks excused ANY
two pads at one place. Three guards:

* the pads are the drawing's (a table here) and the stock footprint's;
* a board with a real USB-C netlist has no short and no mask bridge;
* the pad checks accept coincident pads only on one signal or opposite copper.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import warnings
from pathlib import Path

import pytest
from kicad_mcp.authoring import library_footprint
from kicad_mcp.authoring.pcb_writer import build_pcb
from kicad_mcp.connectors import generators as C
from kicad_mcp.footprints import drc_runner, find_pad_overlaps, run_drc, save_to_pretty
from kicad_mcp.footprints.parse import parse_kicad_mod
from kicad_mcp.footprints.shared_pads import USB_C_POWER, pad_signals
from silkroute.parts.footprints.writer import Pad

from kicad_mcp import sexpr

needs_cli = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not installed")

STOCK_16P = "USB_C_Receptacle_GCT_USB4105-xx-A_16P_TopMnt_Horizontal"
STOCK_24P = "USB_C_Receptacle_JAE_DX07S024WJ1R350"
GENERATED = {
    "16P": (C.usb_c_receptacle_usb2_16p, STOCK_16P),
    "24P": (C.usb_c_receptacle_usb3_24p, STOCK_24P),
}

# https://gct.co/files/drawings/usb4105.pdf, "Recommended PCB Layout".
# Origin: centre of the 8.94 x 7.35 component outline, front edge at +y.
_FRONT_LEG_Y = round(7.35 / 2 - 2.60, 3)
_LAND_Y = round(_FRONT_LEG_Y - 4.18 - 1.15 / 2, 3)
DRAWING_SIGNAL_X = {  # 8 lands, 0.30 wide, 0.50 pitch, 3.50 span
    n: -3.50 / 2 + 0.50 * i
    for i, n in enumerate(("B8", "A5", "B7", "A6", "A7", "B6", "A8", "B5"))}
DRAWING_POWER_X = {  # 4 lands, 0.60 wide, 6.40 and 4.80 spans
    "A1": -3.20, "B12": -3.20, "A4": -2.40, "B9": -2.40,
    "B4": 2.40, "A9": 2.40, "B1": 3.20, "A12": 3.20}
SIGNAL_PAIRS_THAT_SHARED_A_LAND = [
    ("A5", "B8"), ("A6", "B7"), ("A7", "B6"), ("A8", "B5")]


def _save(build, tmp_path: Path) -> Path:
    return save_to_pretty(build(name="u"), tmp_path / "u.pretty", "u")


def _pads(mod: Path) -> set[tuple]:
    """Everything a pad says about copper and holes, shape aside (stock rounds
    the corners of its SMD lands)."""
    out = set()
    for node in sexpr.load(mod):
        if not isinstance(node, list) or sexpr.tag_of(node) != "pad":
            continue

        def vals(tag, node=node):
            got = sexpr.first(node, tag)
            return tuple(str(v) if not isinstance(v, (int, float)) else float(v)
                         for v in got[1:]) if got else ()
        at = vals("at")
        out.add((str(node[1]), str(node[2]), at[:2],
                 at[2] % 180 if len(at) > 2 else 0.0, vals("size"), vals("drill"),
                 frozenset(vals("layers")), vals("property")))
    return out


def _stock(name: str) -> Path:
    for root in library_footprint.footprint_search_roots():
        path = Path(root) / "Connector_USB.pretty" / f"{name}.kicad_mod"
        if path.is_file():
            return path
    pytest.skip("stock Connector_USB library not installed")


def test_16p_lands_are_the_drawings(tmp_path):
    by_num = {p.number: p for p in parse_kicad_mod(
        _save(C.usb_c_receptacle_usb2_16p, tmp_path)).pads if p.pad_type == "smd"}
    assert set(by_num) == set(DRAWING_SIGNAL_X) | set(DRAWING_POWER_X)
    for table, width in ((DRAWING_SIGNAL_X, 0.30), (DRAWING_POWER_X, 0.60)):
        for number, x in table.items():
            pad = by_num[number]
            assert pad.position_mm == pytest.approx((x, _LAND_Y)), number
            assert pad.size_mm == pytest.approx((width, 1.15)), number


def test_16p_legs_and_pegs_are_the_drawings(tmp_path):
    pads = parse_kicad_mod(_save(C.usb_c_receptacle_usb2_16p, tmp_path)).pads
    legs = sorted((*p.position_mm, *p.size_mm) for p in pads if p.number == "SH")
    rear_y = _FRONT_LEG_Y - 4.18
    assert legs == [pytest.approx(v) for v in (
        (-4.32, rear_y, 1.0, 2.1), (-4.32, _FRONT_LEG_Y, 1.0, 1.8),
        (4.32, rear_y, 1.0, 2.1), (4.32, _FRONT_LEG_Y, 1.0, 1.8))]
    pegs = sorted((*p.position_mm, p.drill_mm) for p in pads
                  if p.pad_type == "np_thru_hole")
    peg_y = _FRONT_LEG_Y - 3.68
    assert pegs == [pytest.approx(v) for v in (
        (-2.89, peg_y, 0.65), (2.89, peg_y, 0.65))]


def test_16p_only_the_four_power_pairs_share_a_land(tmp_path):
    pads = [p for p in parse_kicad_mod(
        _save(C.usb_c_receptacle_usb2_16p, tmp_path)).pads if p.pad_type == "smd"]
    shared = {frozenset((a.number, b.number)) for i, a in enumerate(pads)
              for b in pads[i + 1:] if a.position_mm == b.position_mm}
    assert shared == {frozenset(p) for p in (
        ("A1", "B12"), ("A4", "B9"), ("A9", "B4"), ("A12", "B1"))}


@pytest.mark.parametrize("which", sorted(GENERATED))
def test_every_pad_matches_the_stock_footprint(which, tmp_path):
    build, stock = GENERATED[which]
    assert _pads(_save(build, tmp_path)) == _pads(_stock(stock))


def _usb_net(number: str) -> str:
    return USB_C_POWER.get(number) or ("SHIELD" if number == "SH" else f"S_{number}")


@needs_cli
@pytest.mark.parametrize("which", sorted(GENERATED))
def test_a_board_with_real_usb_nets_has_no_short(which, tmp_path, monkeypatch):
    # The generated file is legacy until SR-3035; upgrade it so it can be built.
    mod = _save(GENERATED[which][0], tmp_path)
    subprocess.run(["kicad-cli", "fp", "upgrade", str(mod.parent)], check=True,
                   capture_output=True, stdin=subprocess.DEVNULL)
    monkeypatch.setenv("KICAD_FOOTPRINT_DIR", str(tmp_path))
    nets: dict[str, list] = {}
    for number in sorted({p.number for p in parse_kicad_mod(mod).pads if p.number}):
        nets.setdefault(_usb_net(number), []).append(["U1", number])
    nets["GND"].append(["R1", "1"])
    nets["VBUS"].append(["R1", "2"])
    pcb = tmp_path / "b.kicad_pcb"
    build_pcb({"parts": [
        {"ref": "U1", "value": "v", "footprint": "u:u",
         "symbol": "Connector_Generic:Conn_01x02"},
        {"ref": "R1", "value": "1k", "footprint": "0603"}],
        "nets": [{"name": n, "nodes": v} for n, v in nets.items()]}, pcb)
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "--severity-all",
                    "-o", str(out), str(pcb)], check=True, capture_output=True,
                   stdin=subprocess.DEVNULL)
    kinds = [v["type"] for v in json.loads(out.read_text())["violations"]]
    # The 24P's slotted peg is under the 0.5 mm board-edge rule, as stock's is.
    assert set(kinds) <= ({"copper_edge_clearance"} if which == "24P" else set()), kinds


# --- the checks that said nothing --------------------------------------------


def _broken_16p(**kw):
    """The SR-3051 land: each signal pair back on one shared place."""
    fp = C.usb_c_receptacle_usb2_16p(**kw)
    pads = {n.number: n for n in fp.of(Pad) if n.number}
    for a, b in SIGNAL_PAIRS_THAT_SHARED_A_LAND:
        pads[b].at = pads[b].at._replace(x=pads[a].at.x)
    return fp


def test_pad_overlap_check_reports_a_shared_signal_land(tmp_path):
    found = {frozenset((o.pad_a, o.pad_b))
             for o in find_pad_overlaps(parse_kicad_mod(_save(_broken_16p, tmp_path)))}
    assert {frozenset(p) for p in SIGNAL_PAIRS_THAT_SHARED_A_LAND} <= found
    assert frozenset(("A1", "B12")) not in found


@needs_cli
def test_footprint_drc_reports_a_shared_signal_land(tmp_path):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        bad = run_drc(_save(_broken_16p, tmp_path))
    assert "shorting_items" in {v.kind for v in bad.hard_violations()}


def test_a_slot_reaches_the_footprint_drc_as_a_slot(tmp_path):
    mod = _save(C.usb_c_receptacle_usb3_24p, tmp_path)
    text, _ = drc_runner._build_synthetic_pcb(mod)
    assert "(drill oval 0.85 0.6)" in text


def _two_pads(a: str, b: str, layers_a: str, layers_b: str, tmp_path: Path):
    mod = tmp_path / "t.kicad_mod"
    mod.write_text(
        '(footprint "t" (layer "F.Cu")\n'
        + "".join(f'(pad "{n}" smd rect (at 0 0) (size 1 1) (layers {lay}))\n'
                  for n, lay in ((a, layers_a), (b, layers_b))) + ")\n")
    return parse_kicad_mod(mod)


@pytest.mark.parametrize(("a", "b", "layers_a", "layers_b", "short"), [
    ("1", "2", '"F.Cu"', '"F.Cu"', True),
    ("A1", "B12", '"F.Cu"', '"F.Cu"', True),      # not a USB-C: the map is absent
    ("1", "2", '"F.Cu"', '"B.Cu"', False),        # card edge, front and back
    ("1", "2", '"F.Cu"', '"*.Cu"', True),
    ("1", "1", '"F.Cu"', '"F.Cu"', False),        # one number, one net
])
def test_coincident_pads(a, b, layers_a, layers_b, short, tmp_path):
    fp = _two_pads(a, b, layers_a, layers_b, tmp_path)
    assert pad_signals(fp) == {}
    assert bool(find_pad_overlaps(fp)) is short


def test_the_power_map_agrees_with_the_24p_signal_table():
    signals = C.usb_c_24p_pin_signals()
    assert {n for n, s in signals.items() if s in ("GND", "VBUS")} == set(USB_C_POWER)
    assert all(signals[n] == s for n, s in USB_C_POWER.items())
