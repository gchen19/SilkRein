"""SR-2549 — the first BGA board fixtures build, and every ball carries its net.

Three specs under ``tests/datasets/bga_2549/`` (written by
``experiments/bga_baseline_2549/make_specs.py``), each a stock KiCad symbol on
the stock ``Package_BGA:`` footprint that symbol names:

* ``bga100_stm32f103``        LFBGA-100, 0.8 mm, 4 layers
* ``bga216_stm32f429_sdram``  TFBGA-216, 0.8 mm, 38-signal SDRAM bus, 6 layers
* ``ufbga81_stm32u073_hdi``   UFBGA-81, 0.5 mm, ``jlcpcb_hdi_6layer``

What is held here is the part of the acceptance that does not need a router:
the stock-library BGA id path resolves through a real build, the spec's nets
land on the BGA's pads (every one, and no other pad gets a net), and the full
build is ERC-clean with the netlist partition intact.

The board half is a board-only build (about a second per fixture) and runs in
the default suite. The schematic half is a full sch_gd build. Measured on the
bench day (a loaded box): 12 minutes wall for the 32-part fixture; the TFBGA-216
one was refused after 104 minutes (SR-2570, xfail here); the UFBGA-81 one was
stopped unfinished after 3 h 25 min — it was under the 30-part selector gate
and swept like a small sheet at ~190 s a candidate. Since SR-2573 the gate also
counts connected pins, so it is one unselected pass: 293 s wall, ERC-clean.
That is too much for the ``slow`` tier, whose lanes would pick it up on their
own, so it is opt-in: ``BGA_2549_FULL_BUILD=1``.
No routing here: the routed baseline is a bench record
(``design/router_bench/2026-11-09-2549-bga-baseline.md``), not a test.
"""
from __future__ import annotations

import itertools
import json
import os
import re
from collections import Counter
from pathlib import Path

import pytest

from kicad_mcp import sexpr
from kicad_mcp.authoring import project_builder as pb
from kicad_mcp.authoring import symbol_lib
from kicad_mcp.cli import KiCadCli, find_kicad_cli

_FX = Path(__file__).resolve().parent / "datasets" / "bga_2549"

# fixture -> (BGA footprint, balls, lattice pitch mm, layers, fab profile)
FIXTURES = {
    "bga100_stm32f103": (
        "Package_BGA:LFBGA-100_10x10mm_Layout10x10_P0.8mm", 100, 0.8, 4, "jlcpcb_4layer"),
    "bga216_stm32f429_sdram": (
        "Package_BGA:TFBGA-216_13x13mm_Layout15x15_P0.8mm", 216, 0.8, 6, "jlcpcb_6layer"),
    "ufbga81_stm32u073_hdi": (
        "Package_BGA:ST_UFBGA-81_5x5mm_Layout9x9_P0.5mm", 81, 0.5, 6, "jlcpcb_hdi_6layer"),
}


def _stock_libraries() -> bool:
    """The KiCad stock symbol AND footprint libraries both resolve."""
    from kicad_mcp.authoring.library_footprint import resolve_library_footprint_path
    try:
        symbol_lib.extract_symbol_block("MCU_ST_STM32F1:STM32F103VBHx")
    except Exception:
        return False
    return all(resolve_library_footprint_path(fp)[0] is not None
               for fp, *_ in FIXTURES.values())


def _cli() -> bool:
    try:
        find_kicad_cli()
    except FileNotFoundError:
        return False
    return True


pytestmark = pytest.mark.skipif(not _stock_libraries(),
                                reason="KiCad stock symbol / footprint libraries not installed")
_needs_cli = pytest.mark.skipif(not _cli(), reason="kicad-cli not installed")


def _spec(name: str) -> dict:
    return json.loads((_FX / f"{name}.spec.json").read_text())


def _kids(node, head):
    return [c for c in node if isinstance(c, list) and c and str(c[0]) == head]


def _pads_of(pcb: Path, ref: str) -> tuple[str, dict[str, str], list[tuple[float, float]]]:
    """``(footprint id, {pad: net name}, [pad local xy])`` for ``ref`` on the board."""
    for fp in _kids(sexpr.load(pcb), "footprint"):
        props = {str(p[1]): str(p[2]) for p in _kids(fp, "property")}
        if props.get("Reference") != ref:
            continue
        nets, xy = {}, []
        for pad in _kids(fp, "pad"):
            net = _kids(pad, "net")
            nets[str(pad[1])] = str(net[0][-1]) if net and len(net[0]) > 1 else ""
            at = _kids(pad, "at")[0]
            xy.append((float(at[1]), float(at[2])))
        return str(fp[1]), nets, xy
    pytest.fail(f"{ref} is not on {pcb}")


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_the_spec_is_a_stock_symbol_on_the_footprint_that_symbol_names(name):
    footprint, balls, _pitch, layers, profile = FIXTURES[name]
    spec = _spec(name)
    assert spec["board"] == {"layers": layers, "fab_profile": profile}
    u1 = next(p for p in spec["parts"] if p["ref"] == "U1")
    assert u1["footprint"] == footprint
    block = symbol_lib.extract_symbol_block(u1["symbol"])
    assert re.search(r'"Footprint"\s+"([^"]*)"', block).group(1) == footprint
    pins = symbol_lib.parse_pins_from_symbol_block(block)
    assert len({p["number"] for p in pins}) == balls
    # every node of every net names a pin its part's symbol really has
    numbers = {p["ref"]: {q["number"] for q in symbol_lib.parse_pins_from_symbol_block(
        symbol_lib.extract_symbol_block(p["symbol"]))} for p in spec["parts"]}
    for net in spec["nets"]:
        for ref, pin in net["nodes"]:
            assert pin in numbers[ref], (net["name"], ref, pin)


@pytest.mark.parametrize("name", sorted(FIXTURES))
def test_the_board_builds_and_every_ball_carries_its_net(name, tmp_path):
    footprint, balls, pitch, layers, _profile = FIXTURES[name]
    spec = _spec(name)
    res = pb.build_project(spec, tmp_path, project_name=name, schematic=False)
    assert res["ok"], res.get("error")
    # the BGA is not one of the parts the build warns about
    assert not [w for w in res["warnings"] if "pin/pad mismatch on U1" in w]
    pcb = Path(res["files"]["pcb"])
    text = pcb.read_text()
    assert len(set(re.findall(r'\(\d+ "(F|B|In\d+)\.Cu"', text))) == layers

    fp_id, pad_nets, xy = _pads_of(pcb, "U1")
    assert fp_id == footprint
    assert len(pad_nets) == balls
    want = {pin: net["name"] for net in spec["nets"]
            for ref, pin in net["nodes"] if ref == "U1"}
    assert len(want) > balls // 3                       # not a vacuous fixture
    wrong = {pad: (want.get(pad), got) for pad, got in pad_nets.items()
             if (want[pad] != got if pad in want
                 else bool(got) and not got.startswith("unconnected-"))}
    assert not wrong, wrong
    # the footprint is the pitch the fixture is named for
    xs = sorted({round(x, 4) for x, _ in xy})
    assert min(b - a for a, b in itertools.pairwise(xs)) == pytest.approx(pitch, abs=1e-3)
    # nothing stacked: the placer ran, and no two parts share a position
    at = re.findall(r'\(footprint "[^"]+"\s*\(layer "[^"]+"\)\s*(?:\(uuid "[^"]+"\)\s*)?'
                    r'\(at ([-\d.]+ [-\d.]+)', text)
    assert len(at) == len(spec["parts"]) and max(Counter(at).values()) == 1


_FULL = pytest.mark.skipif(
    not os.environ.get("BGA_2549_FULL_BUILD"),
    reason="full sch_gd build of a BGA fixture: 12 minutes to hours each; "
           "set BGA_2549_FULL_BUILD=1 (see the SR-2549 bench record)")


@_FULL
@_needs_cli
@pytest.mark.parametrize("name", [
    "bga100_stm32f103",
    pytest.param("bga216_stm32f429_sdram", marks=pytest.mark.xfail(
        strict=True, raises=ValueError,
        reason="SR-2570: 20 LETHAL wire-on-pin rakes around U1, build refused")),
    "ufbga81_stm32u073_hdi",
])
def test_the_full_build_is_erc_clean_and_the_netlist_is_the_specs(name, tmp_path):
    spec = _spec(name)
    res = pb.build_project(spec, tmp_path, project_name=name, preserve_edits=False)
    assert res["ok"], res.get("error")
    part = res["netlist_partition"]
    assert part["checked"] and part["ok"], part
    assert not part["merged"] and not part["split"] and not part["renamed"], part
    erc = KiCadCli().erc(res["files"]["sch"], report_path=tmp_path / "erc.json").report
    errors = [v for s in erc.get("sheets", []) for v in s.get("violations", [])
              if v["severity"] == "error"]
    assert not errors, Counter(v["type"] for v in errors)
