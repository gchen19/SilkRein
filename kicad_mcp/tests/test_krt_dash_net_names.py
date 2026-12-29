"""#1036 — a net name that starts with a dash reaches every KRT script.

argparse takes ``-SOLAR`` for an option, so ``--nets -SOLAR`` ended each KRT script
with status 2 and nothing was routed. ``silkrein.route.autorouter.krt_net_args`` has
the spelling each script takes. The scripts read the string in different ways, so
the live tests below run each one: ``route.py`` (also for ``diagnose_routability``),
``route_diff.py``, ``route_planes.py``, ``repair_planes.py``, and SilkRein's own
``silkrein.route.autorouter.krt_tools.qfp_dogbone_fanout`` and
``silkrein.route.autorouter.krt_tools.prune_orphan_stubs``.
"""
from __future__ import annotations

import re

import pytest
from silkrein.route.autorouter import krt_net_args as na
from silkrein.route.autorouter.fanout_prepass import (
    _net_id_to_name,
    _parse_vias,
    generate_fanout,
)
from silkrein.route.autorouter.routability import (
    KiCadRoutingToolsBackend,
    diagnose_routability,
)

from tests.conftest import require_krt

PLAIN = ["GND", "+3V3", "/sheet/-X", "D[3]", "!GND", "*", "Net-(J8-Pad5)", "unconnected-(U1-Pad2)"]


# --- the spellings -----------------------------------------------------------

def test_a_name_without_a_leading_dash_is_passed_as_it_is():
    assert na.names(PLAIN) == PLAIN
    assert na.patterns(PLAIN) == PLAIN
    assert na.exact_flag("--nets", PLAIN) == ["--nets", *PLAIN]


def test_a_leading_dash_is_kept_from_argparse():
    assert na.names(["A", "-SOLAR", "-D[0]"]) == ["A", " -SOLAR", " -D[0]"]
    assert na.patterns(["A", "-SOLAR", "-12V*"]) == ["A", "[-]SOLAR", "[-]12V*"]
    assert na.exact_flag("--nets", ["-SOLAR"]) == ["--nets=-SOLAR"]


def test_an_exact_option_refuses_a_dashed_name_among_others():
    with pytest.raises(ValueError, match="-SOLAR"):
        na.exact_flag("--nets", ["GND", "-SOLAR"])


# --- real KRT ----------------------------------------------------------------

def _pad(ref: str, x: float, y: float, net: int, name: str) -> str:
    return (f'\t(footprint "T:P" (layer "F.Cu") (uuid "{ref}") (at {x} {y})\n'
            f'\t\t(property "Reference" "{ref}" (at 0 0 0) (layer "F.SilkS"))\n'
            f'\t\t(pad "1" smd rect (at 0 0) (size 1 1) (layers "F.Cu" "F.Mask")'
            f' (net {net} "{name}") (uuid "{ref}p")))\n')


def _board(path, names, extra=""):
    """One two-pad net per name, each on its own row."""
    nets = "".join(f'\t(net {i} "{n}")\n' for i, n in enumerate(["", *names]))
    pads = "".join(_pad(f"L{i}", 5, 4 * i, i, n) + _pad(f"R{i}", 25, 4 * i, i, n)
                   for i, n in enumerate(names, 1))
    path.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6))\n'
        '\t(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user))\n'
        + nets + pads + extra
        + '\t(gr_rect (start 0 0) (end 30 30) (stroke (width 0.05) (type solid))'
          ' (layer "Edge.Cuts") (uuid "edge"))\n)\n')
    return path


@pytest.fixture
def krt() -> KiCadRoutingToolsBackend:
    require_krt()
    return KiCadRoutingToolsBackend()


def _why(res) -> str:
    return f"{res.reason}\n{res.log}"


@pytest.mark.krt
def test_route_pcb_routes_a_net_named_with_a_dash(krt, tmp_path):
    """``-D[0]`` also has a bracket: it is that net, not the pattern for ``-D0``."""
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG", "-D[0]", "-D0", "OTHER"])
    res = krt.route_pcb(pcb, tmp_path / "out.kicad_pcb", nets=["-SOLAR", "SIG", "-D[0]"],
                        timeout_s=120)
    assert res.ok, _why(res)
    assert sorted(res.stats["routed_single"]) == ["-D[0]", "-SOLAR", "SIG"]


@pytest.mark.krt
def test_route_pcb_gives_a_dashed_power_net_its_width(krt, tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"])
    out = tmp_path / "out.kicad_pcb"
    res = krt.route_pcb(pcb, out, nets=["-SOLAR"], timeout_s=120, options={
        "power_nets": ["-SOLAR"], "power_net_widths": [0.7]})
    assert res.ok, _why(res)
    assert re.search(r"\(width 0\.70*\)", out.read_text())


@pytest.mark.krt
def test_diagnose_routability_probes_a_dashed_net(krt, tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"])
    got = diagnose_routability(pcb, route_nets=["-SOLAR"], timeout_s=120)
    assert got["ok"], got
    assert got["census"]["complete"] and got["census"]["nets_expected"] == 1, got["census"]


@pytest.mark.krt
def test_route_diff_pairs_routes_a_dashed_pair(krt, tmp_path, monkeypatch):
    said, run = [], krt._run_krt

    def keep(*args, **kw):          # the result carries only the end of the log
        proc = run(*args, **kw)
        said.append(proc.stdout)
        return proc

    monkeypatch.setattr(krt, "_run_krt", keep)
    pcb = _board(tmp_path / "in.kicad_pcb", ["-CK_P", "-CK_N"])
    res = krt.route_diff_pairs(pcb, tmp_path / "out.kicad_pcb", nets=["-CK_P", "-CK_N"],
                               options={"polarity_swap_nets": ["-CK*"]}, timeout_s=120)
    assert res.ok, _why(res)
    assert res.stats["routed_diff_pairs"] == ["-CK"]
    assert "Polarity swaps allowed for 1/1" in said[0]


@pytest.mark.krt
def test_planes_are_poured_and_repaired_on_a_dashed_net(krt, tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"])
    poured = tmp_path / "poured.kicad_pcb"
    res = krt.route_planes(pcb, poured, nets=["-SOLAR"], plane_layers=["B.Cu"], timeout_s=120)
    assert res.ok, _why(res)
    assert re.search(r'\(zone\b[^z]*?"-SOLAR"', poured.read_text())
    res = krt.repair_planes(poured, tmp_path / "fixed.kicad_pcb", nets=["-SOLAR"], timeout_s=120)
    assert res.ok, _why(res)
    # KRT ends with status 1 when no pour has the name, so the line above is a match.
    assert not krt.repair_planes(poured, tmp_path / "no.kicad_pcb", nets=["-NONE"],
                                 timeout_s=120).ok


@pytest.mark.krt
def test_route_planes_takes_a_dashed_net_for_its_return_vias(krt, tmp_path):
    via = ('\t(via (at 15 20) (size 0.6) (drill 0.3) (layers "F.Cu" "B.Cu") (net 2)'
           ' (uuid "deadbeef-0000-4000-8000-000000000002"))\n')
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"], via)
    out = tmp_path / "out.kicad_pcb"
    # KRT places a return via only on a net poured on two layers.
    res = krt.route_planes(pcb, out, nets=["-SOLAR", "-SOLAR"], plane_layers=["F.Cu", "B.Cu"],
                           timeout_s=120, options={"add_gnd_vias": True,
                                                   "gnd_via_net": "-SOLAR"})
    assert res.ok, _why(res)
    text = out.read_text()
    vias = _parse_vias(text, _net_id_to_name(text)).values()
    assert "-SOLAR" in {v["net"] for v in vias}      # placed beside the SIG via


@pytest.mark.krt
def test_repair_planes_says_why_it_cannot_take_a_dashed_net_among_others(krt, tmp_path):
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"])
    out = tmp_path / "out.kicad_pcb"
    res = krt.repair_planes(pcb, out, nets=["SIG", "-SOLAR"])
    assert not res.ok and "'-SOLAR'" in res.reason
    assert not out.exists()


@pytest.mark.krt
def test_prune_takes_a_dashed_net(krt, tmp_path):
    stub = ('\t(segment (start 1 28) (end 3 28) (width 0.2) (layer "F.Cu") (net 1)'
            ' (uuid "deadbeef-0000-4000-8000-000000000001"))\n')
    pcb = _board(tmp_path / "in.kicad_pcb", ["-SOLAR", "SIG"], stub)
    res = krt.prune_orphan_stubs(pcb, tmp_path / "out.kicad_pcb", net="-SOLAR")
    assert res.ok, _why(res)
    assert res.stats["removable_stubs"] == 1


def _fine_pitch(path, names):
    """A row of 0.5 mm pitch pads on ``U1``, one net each."""
    pads = "".join(
        f'\t\t(pad "{i}" smd rect (at {0.5 * i} 0) (size 0.25 1.2) (layers "F.Cu" "F.Mask")'
        f' (net {i} "{n}") (uuid "u{i}"))\n' for i, n in enumerate(names, 1))
    body = ('\t(footprint "T:QFP" (layer "F.Cu") (uuid "U1") (at 12 15)\n'
            '\t\t(property "Reference" "U1" (at 0 0 0) (layer "F.SilkS"))\n' + pads + "\t)\n")
    return _board(path, names, body)


@pytest.mark.krt
def test_the_dogbone_fanout_takes_and_leaves_out_dashed_nets(krt, tmp_path):
    pcb = _fine_pitch(tmp_path / "in.kicad_pcb", ["-SOLAR", "-12V", "SIG"])

    def fanned(**kw) -> set[str]:
        res = generate_fanout(pcb, components=["U1"], via_size=0.4, via_drill=0.2,
                                 stub_width=0.15, clearance=0.1, **kw)
        assert res.ok, res
        return {w.net for w in res.fixed_wires}

    assert fanned(nets=["-SOLAR"], exclude_nets=()) == {"-SOLAR"}
    assert "-12V" not in fanned(exclude_nets=("-12V",))
