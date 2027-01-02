"""#1266: every reader of ``netclass_patterns`` matches a net name as KiCad does.

The readers used ``fnmatch`` or the literal name. Each row of ``ROWS`` is a pattern on which
that differs from kicad-cli 10.0.9 (``test_kicad_says_the_same`` asks it): a regular expression,
a bus, an unbracketed ``|``, ``[!...]``, and a net name that is a pattern for another net.
"""
from __future__ import annotations

import json
import shutil
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path
from types import SimpleNamespace

import pytest
from silkrein.authoring.authoring.return_path_sites import read_site_rules
from silkrein.core.authoring.diff_pair_coupling import nets_by_pair_class
from silkrein.core.netclass_patterns import holds, holds_net
from silkrein.em.openems.export_geometry import _net_classes
from silkrein.em.openems.export_stages import _ClearanceResolver
from silkrein.fab.authoring.impedance_coupon import declared_impedance_classes
from silkrein.fab.copper_thieving_board import sensitive_net_map
from silkrein.layout.authoring.pcb import placement_context
from silkrein.layout.authoring.pcb.clearance_rules import from_project
from silkrein.layout.authoring.pcb.placement_board import read_placed_board

# pattern, the nets it holds, nets it does not hold
ROWS = [
    ("SW_.*", ["SW_A"], ["SWA"]),
    ("(DP|DM)", ["DP", "DM"], ["DPX"]),
    ("D[0..7]", ["D0", "D3", "D7"], ["D8"]),
    ("[!n]RST", ["nRST"], ["xRST"]),
    ("VBUS|HV", ["VBUS", "HV", "VBUS_SENSE"], ["MAIN_HV"]),
    ("|Q", ["W", "Q"], []),
    ("VBAT+", ["VBAT+", "VBAT"], ["VBATX"]),
    # the two readings agree on these, and must go on doing so
    ("SWDIO", ["SWDIO"], ["swdio", "SWDIO2"]),
    ("USB_*", ["USB_DP"], ["usb_dp", "/USB_DP"]),
    ("A{slash}B", ["A{slash}B"], ["A/B"]),
]
rows = pytest.mark.parametrize(("pattern", "held", "free"), ROWS, ids=[r[0] for r in ROWS])


def _class(name: str, clearance: float, **more) -> dict:
    return {"name": name, "clearance": clearance, "track_width": 0.2, "via_diameter": 0.6,
            "via_drill": 0.3, "priority": 2147483647 if name == "Default" else 1, **more}


def _board(tmp_path: Path, pattern: str, nets: list[str], layer: str = "F.Cu") -> Path:
    """A track and a pad per net; ``pattern`` in the class ``RF_Mine``."""
    table = "".join(f'(net {k} "{n}")' for k, n in enumerate(nets, 1))
    tracks = "".join(
        f'(segment (start 10 {10 + 3 * k}) (end 30 {10 + 3 * k}) (width 0.2) (layer "{layer}") '
        f"(net {k}))" for k in range(1, len(nets) + 1))
    pads = "".join(f'(pad "{k}" smd rect (at 0 {3 * k}) (size 1 1) (layers "F.Cu") (net {k} "{n}"))'
                   for k, n in enumerate(nets, 1))
    pcb = tmp_path / "b.kicad_pcb"
    pcb.write_text(
        '(kicad_pcb (version 20241229) (generator "t") (general (thickness 1.6)) (paper "A4") '
        '(layers (0 "F.Cu" signal) (2 "B.Cu" signal) (25 "Edge.Cuts" user)) (setup) (net 0 "")'
        f'{table}(footprint "t:t" (layer "F.Cu") (at 10 10) (property "Reference" "J1" (at 0 0)'
        f' (layer "F.Fab")){pads}){tracks})')
    pcb.with_suffix(".kicad_pro").write_text(json.dumps({
        "meta": {"filename": "b.kicad_pro", "version": 3},
        "net_settings": {
            "meta": {"version": 4},
            "classes": [_class("Default", 0.2),
                        _class("RF_Mine", 0.7, diff_pair_width=0.2, diff_pair_gap=0.2)],
            "netclass_patterns": [{"pattern": pattern, "netclass": "RF_Mine"}]}}))
    return pcb


def _clearance_rules(pcb, nets):
    rules = from_project(pcb.with_suffix(".kicad_pro"))
    return {n for n in nets if rules.for_net(n) == 0.7}


def _placed_board(pcb, nets):
    board = read_placed_board(pcb)
    return {n for n in nets if board.net_class(n)["clearance"] == 0.7}


def _power_nets(pcb, _nets):
    pro = pcb.with_suffix(".kicad_pro")
    pro.write_text(pro.read_text().replace("RF_Mine", "Power"))
    return read_placed_board(pcb).power_nets()


def _site_rules(pcb, nets):
    rules = read_site_rules(pcb)
    return {n for n in nets if rules.net_clearance(n) == 0.7}


def _pair_class(pcb, nets):
    return set(nets_by_pair_class(pcb, nets).get("RF_Mine", {}).get("nets", ()))


def _thieving(pcb, nets):
    return {n for n, why in sensitive_net_map(pcb, set(nets), [], []).items() if "class" in why}


def _openems(pcb, nets):
    resolve = _ClearanceResolver(dict(enumerate(nets)), _net_classes(pcb), 0.2)
    return {n for k, n in enumerate(nets) if resolve(k) == 0.7}


def _coupon(pcb, _nets):
    (cls,) = declared_impedance_classes(pcb)["classes"]
    return set(cls.nets_on_board)


READERS = [_clearance_rules, _placed_board, _power_nets, _site_rules, _pair_class, _thieving,
           _openems, _coupon]


@rows
@pytest.mark.parametrize("reader", READERS, ids=lambda f: f.__name__.strip("_"))
def test_a_reader_holds_the_nets_kicad_holds(reader, pattern, held, free, tmp_path):
    nets = held + free
    assert reader(_board(tmp_path, pattern, nets), nets) == set(held)


@rows
def test_the_matcher_holds_them(pattern, held, free):
    assert [n for n in held + free if holds_net(pattern, n)] == held
    assert holds(pattern, set(free)) is False


def test_the_rows_tell_the_two_readings_apart():
    differ = [p for p, held, free in ROWS
              if [n for n in held + free if n == p or fnmatchcase(n, p)] != held]
    assert differ == [row[0] for row in ROWS[:7]]


def test_a_pattern_that_is_not_read_holds_no_net():
    assert holds("SW[[:alpha:]]", {"SWA"}) is None
    assert not holds_net("SW[[:alpha:]]", "SWA")


@pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")
@rows
def test_kicad_says_the_same(pattern, held, free, tmp_path):
    pcb = _board(tmp_path, pattern, held + free)
    pcb.with_suffix(".kicad_dru").write_text(
        "(version 1)\n(rule m (condition \"A.hasNetclass('RF_Mine')\")"
        " (constraint track_width (min 5mm)))\n")
    out = tmp_path / "drc.json"
    subprocess.run(["kicad-cli", "pcb", "drc", "--format", "json", "-o", str(out), str(pcb)],
                   capture_output=True, check=False)
    said = [item["pos"]["y"] for v in json.loads(out.read_text())["violations"]
            if v["type"] == "track_width" for item in v["items"]]
    # by the track's place: KiCad prints {slash} as /
    assert {(held + free)[round((y - 10) / 3) - 1] for y in said} == set(held)


def test_a_coupon_class_is_on_the_layer_its_nets_are_routed_on(tmp_path):
    """With the pattern taken for a net name the layer was ASSUMED F.Cu."""
    pcb = _board(tmp_path, "USB_D*", ["USB_DP", "USB_DM", "X"], layer="B.Cu")
    (cls,) = declared_impedance_classes(pcb)["classes"]
    assert (cls.layer, cls.nets_on_board) == ("B.Cu", ["USB_DM", "USB_DP"])
    assert not any("ASSUMED" in note for note in cls.notes)


def test_a_coupon_class_names_no_net_the_board_lacks(tmp_path):
    (cls,) = declared_impedance_classes(_board(tmp_path, "GONE", ["X"]))["classes"]
    assert cls.nets_on_board == []


def test_the_placement_context_lists_the_nets_a_net_name_holds(monkeypatch):
    """The build writes net names as patterns, ``VBAT+`` so that it does not hold ``VBAT``
    (#1309). A net of two classes is in the one with the lower priority number."""
    from silkrein.layout.authoring import net_settings
    classes = [_class("Default", 0.2), _class("Slow", 0.2, priority=9), _class("Fast", 0.3)]
    rows = [("VBAT", "Slow"), ("VBAT+", "Fast"), ("SIG", "Slow"), ("TWO", "Slow"), ("T*", "Fast")]
    circuit = SimpleNamespace(nets=[SimpleNamespace(name=n) for n in ("TWO", "VBAT", "VBAT+")])
    monkeypatch.setattr(net_settings, "_board_net_settings", lambda *_a, **_k: {
        "classes": classes,
        "netclass_patterns": [{"pattern": p, "netclass": c} for p, c in rows]})
    got, _clamps, _source = placement_context._net_classes(circuit)
    assert got["Fast"]["nets"] == ["VBAT+", "TWO"]
    assert got["Slow"]["nets"] == ["VBAT"]
