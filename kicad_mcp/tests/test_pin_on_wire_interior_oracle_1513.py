"""SR-1513 — kicad-cli truth table for a PIN sitting on a foreign wire's INTERIOR.

SR-790 widened C1's anchor attachment (``multi=True``) so an anchor bonds to EVERY
segment it lies on, and applied it to LABELS *and* POWER SYMBOLS. Its evidence
was a label: solar_charger's ``+3V0_Display`` global label, interior to
``Net-(C30-Pad2)``'s wire, which kicad-cli genuinely fuses. A power symbol's
anchor is a PIN, not a label, and that row was never measured — the docstring in
``_c1_colors`` says so, and ``test_perpendicular_T_without_junction_does_not_fuse``
carries a matching ⚠ note asking for exactly this measurement.

Measured here against kicad-cli 10.0.0 on hand-built minimal sheets, so the
oracle is KiCad's connectivity and not our emitter:

    label on a wire's interior ......................... FUSES   (SR-790's row)
    pin at a wire's ENDPOINT ........................... FUSES
    power-symbol pin on a wire's INTERIOR (bare) ....... does NOT
    power-symbol pin on interior + perpendicular stub .. does NOT
    power-symbol pin on interior, collinear partial .... does NOT  (SR-1513)
    part pin on a wire's INTERIOR ...................... does NOT

KiCad is explicit about the last one: it names the net ``unconnected-(R2-Pad1)``.
A pin needs endpoint coincidence (or a junction); lying on the wire's body is not
a connection. That is the same rule the codebase already calls
``wire_through_foreign_pin`` — it *looks* connected and is not.

The two FUSES rows are the controls. Without them a green run here would prove
only that the harness never detects anything.
"""
from __future__ import annotations

import shutil
import subprocess
import uuid as _uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, PowerSym, WireSeg
from kicad_mcp.authoring.sch_gd.layer1_geometry.net_fuse import predicted_fused_groups

pytestmark = pytest.mark.skipif(
    shutil.which("kicad-cli") is None, reason="kicad-cli not on PATH")

_TPL = Path(__file__).resolve().parents[1] / "examples/phase_4b_2/voltage_divider.kicad_sch"

# Foreign wire A, and a point strictly inside it.
_A0, _A1 = (100.0, 100.0), (106.19, 100.0)
_INTERIOR = (103.0, 100.0)
_IDENT = lambda v: v  # noqa: E731 — these fixtures are already grid-free

_ERR_UNBALANCED = "unbalanced lib_symbols in the template"
_ERR_NO_NET = "{name}: R1.1 appears on no net"


def _lib_symbols() -> str:
    """The template's ``lib_symbols`` block, extracted by paren balance.

    A non-greedy regex stops at the first nested ``)`` and yields a truncated
    block that kicad-cli rejects with a bare "Failed to load schematic".
    """
    text = _TPL.read_text()
    start = text.index("(lib_symbols")
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return "\t" + text[start:i + 1] + "\n"
    raise AssertionError(_ERR_UNBALANCED)


def _u(seed: str) -> str:
    return str(_uuid.uuid5(_uuid.NAMESPACE_DNS, seed))


def _wire(a, b, seed) -> str:
    return (f"\t(wire\n\t\t(pts (xy {a[0]:.4f} {a[1]:.4f}) (xy {b[0]:.4f} {b[1]:.4f}))\n"
            f"\t\t(stroke (width 0) (type default))\n\t\t(uuid \"{_u(seed)}\")\n\t)\n")


def _label(at, text, seed) -> str:
    return (f"\t(label \"{text}\"\n\t\t(at {at[0]:.4f} {at[1]:.4f} 0)\n"
            f"\t\t(effects (font (size 1.27 1.27)) (justify left))\n"
            f"\t\t(uuid \"{_u(seed)}\")\n\t)\n")


def _sym(lib_id, ref, value, at, rot, seed) -> str:
    return (f"\t(symbol\n\t\t(lib_id \"{lib_id}\")\n"
            f"\t\t(at {at[0]:.4f} {at[1]:.4f} {rot})\n"
            f"\t\t(unit 1)\n\t\t(exclude_from_sim no)\n\t\t(in_bom yes)\n"
            f"\t\t(on_board yes)\n\t\t(dnp no)\n\t\t(uuid \"{_u(seed)}\")\n"
            f"\t\t(property \"Reference\" \"{ref}\"\n"
            f"\t\t\t(at {at[0]:.4f} {at[1] - 5.08:.4f} 0)\n"
            f"\t\t\t(effects (font (size 1.27 1.27)))\n\t\t)\n"
            f"\t\t(property \"Value\" \"{value}\"\n"
            f"\t\t\t(at {at[0]:.4f} {at[1] + 5.08:.4f} 0)\n"
            f"\t\t\t(effects (font (size 1.27 1.27)))\n\t\t)\n"
            f"\t\t(instances\n\t\t\t(project \"p\"\n"
            f"\t\t\t\t(path \"/{_u('sheet')}\"\n"
            f"\t\t\t\t\t(reference \"{ref}\") (unit 1)\n\t\t\t\t)\n\t\t\t)\n\t\t)\n\t)\n")


def _gnd(at, seed) -> str:
    # power:GND's pin is at (0,0) in symbol coords, so the instance (at) IS the pin.
    return _sym("power:GND", "#PWR01", "GND", at, 0, seed)


# name -> the extra items placed against wire A
_CASES: dict[str, list] = {
    "disjoint":           [("gnd", (100.0, 120.0))],
    "label_interior":     [("label", _INTERIOR)],
    "endpoint":           [("gnd", _A0)],
    "interior_bare":      [("gnd", _INTERIOR)],
    "interior_perp_stub": [("gnd", _INTERIOR), ("wire", (_INTERIOR, (103.0, 95.0)))],
    "collinear_partial":  [("gnd", _INTERIOR), ("wire", (_INTERIOR, (109.0, 100.0)))],
    "part_pin_interior":  [("res2", (103.0, 103.81))],
}

# kicad-cli 10.0.0's verdict: does R1.1's net stop being NETA?
_ORACLE = {
    "disjoint":           False,
    "label_interior":     True,    # control — SR-790's measured row
    "endpoint":           True,    # control — a pin AT an endpoint does bond
    "interior_bare":      False,
    "interior_perp_stub": False,
    "collinear_partial":  False,   # the SR-1513 geometry
    "part_pin_interior":  False,
}


def _sheet(name: str) -> str:
    body = (_wire(_A0, _A1, name + "wA")
            + _wire((113.81, 100.0), (120.0, 100.0), name + "wB")
            + _label((120.0, 100.0), "OUT", name + "lo")
            + _label(_A0, "NETA", name + "la")
            + _sym("Device:R", "R1", "10k", (110.0, 100.0), 90, name + "r1"))
    for kind, arg in _CASES[name]:
        if kind == "gnd":
            body += _gnd(arg, name + "g")
        elif kind == "label":
            body += _label(arg, "GND", name + "l")
        elif kind == "wire":
            body += _wire(arg[0], arg[1], name + "w")
        elif kind == "res2":
            body += _sym("Device:R", "R2", "1k", arg, 0, name + "r2")
    return ("(kicad_sch\n\t(version 20250114)\n\t(generator \"kicad_mcp\")\n"
            "\t(generator_version \"0.1\")\n"
            f"\t(uuid \"{_u('sheet')}\")\n\t(paper \"A4\")\n"
            + _lib_symbols() + body
            + "\t(sheet_instances\n\t\t(path \"/\" (page \"1\"))\n\t)\n)\n")


def _net_of_r1_pin1(tmp_path: Path, name: str) -> str:
    sch = tmp_path / f"{name}.kicad_sch"
    sch.write_text(_sheet(name))
    xml = tmp_path / f"{name}.xml"
    res = subprocess.run(
        ["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
         "-o", str(xml), str(sch)],
        capture_output=True, text=True, check=False)
    assert xml.exists(), f"netlist export failed rc={res.returncode}: {res.stderr or res.stdout}"
    root = ET.parse(xml).getroot()
    for net in root.iter("net"):
        if any(n.get("ref") == "R1" and n.get("pin") == "1" for n in net.iter("node")):
            return net.get("name") or ""
    raise AssertionError(_ERR_NO_NET.format(name=name))


@pytest.mark.parametrize("case", sorted(_CASES))
def test_kicad_cli_truth_table(tmp_path, case):
    """kicad-cli is the oracle: a PIN bonds at an endpoint, never on the interior."""
    net = _net_of_r1_pin1(tmp_path, case)
    fused = net.strip("/") != "NETA"
    assert fused is _ORACLE[case], (
        f"{case}: kicad-cli put R1.1 on {net!r} (fused={fused}), expected fused={_ORACLE[case]}")


def test_part_pin_on_interior_is_reported_unconnected(tmp_path):
    """The crispest form of the rule — KiCad names the net for us."""
    sch = tmp_path / "p.kicad_sch"
    sch.write_text(_sheet("part_pin_interior"))
    xml = tmp_path / "p.xml"
    subprocess.run(["kicad-cli", "sch", "export", "netlist", "--format", "kicadxml",
                    "-o", str(xml), str(sch)], capture_output=True, text=True, check=False)
    names = {n.get("name") for n in ET.parse(xml).getroot().iter("net")}
    assert any((n or "").startswith("unconnected-(R2-Pad") for n in names), names


# --- the model, on the same geometry ----------------------------------------

def _model_fuses(geometry) -> bool:
    groups = predicted_fused_groups(
        geometry, pin_net={("R1", "1"): "NETA"}, pin_tips={("R1", "1"): _A1},
        snap=_IDENT)
    return bool(groups)


def test_model_agrees_on_the_two_rows_that_fuse():
    """Controls: the model is right where SR-790 measured it."""
    assert _model_fuses(Geometry(
        wires=[WireSeg(_A0, _A1, "NETA")],
        labels=[LabelGlyph(at=_INTERIOR, net="GND", rotation=0.0)])), "label interior"
    assert _model_fuses(Geometry(
        wires=[WireSeg(_A0, _A1, "NETA")],
        power_symbols=[PowerSym(at=_A0, net="GND")])), "pin at endpoint"


@pytest.mark.parametrize("extra_wire", [
    None,                                        # bare
    (_INTERIOR, (103.0, 95.0)),                  # its own perpendicular stub
    (_INTERIOR, (109.0, 100.0)),                 # collinear PARTIAL overlap (SR-1513)
])
def test_power_symbol_pin_on_interior_must_not_fuse(extra_wire):
    wires = [WireSeg(_A0, _A1, "NETA")]
    if extra_wire is not None:
        wires.append(WireSeg(extra_wire[0], extra_wire[1], "GND"))
    assert not _model_fuses(Geometry(
        wires=wires, power_symbols=[PowerSym(at=_INTERIOR, net="GND")]))


def test_part_pin_on_interior_must_not_fuse():
    """Wider than the issue reported: ``multi=False`` still bonds on the INTERIOR.

    ``test_perpendicular_T_without_junction_does_not_fuse`` cannot see this — its
    colouring pin sits at its own wire's free end, so ``if pt in parent`` returns
    that component before the segment scan runs. Put the pin somewhere it is not
    already a node and the same false positive appears for part pins.
    """
    g = Geometry(wires=[WireSeg((0.0, 0.0), (10.0, 0.0), "A"),
                        WireSeg((5.0, -4.0), (5.0, -1.0), "B")])
    groups = predicted_fused_groups(
        g, pin_net={("P", "1"): "A", ("Q", "1"): "B"},
        pin_tips={("P", "1"): (0.0, 0.0), ("Q", "1"): (5.0, 0.0)}, snap=_IDENT)
    assert groups == []
