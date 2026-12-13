"""Phase 0 (G) negative controls — proof the gates can fail.

A safety net that cannot go red is worthless. This consolidates the (G) controls
from both 0b (golden/canonical layer) and 0c (netlist-equivalence layer):

  GOLDEN / CANONICAL layer (mutate emitted .kicad_sch text):
    drop_wire / double_wire / move_wire  -> golden MUST go RED
    reorder_wires / reverse_wire_dir     -> golden MUST stay GREEN (benign
                                            emission-order / direction invariance
                                            the canonicalizer absorbs)

  NETLIST-EQUIVALENCE layer (mutate the partition / geometry):
    drop_net / swap_pins                 -> compare MUST go RED
    double_wire (netlist no-op)          -> compare MUST stay GREEN
    dropped geometry wire (end-to-end)   -> compare MUST go RED (both tiers)

The RED controls prove the gate FIRES on a real break; the GREEN controls prove
it does NOT fire on a benign invariance (no spurious re-baselines that could mask
a real break).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.serialize import serialize
from kicad_mcp.authoring.sch_gd.verification import netlist as N
from kicad_mcp.authoring.sch_gd.verification.canonical import (
    canonicalize, _split_top_level_blocks)

_FX = Path(__file__).resolve().parent / "datasets" / "hand_authored_references"
_OUT = Path(__file__).resolve().parent / "_work_negctl"


def _spec(name):
    return json.loads((_FX / name / "spec.json").read_text())


def _emit_text(fx: str, combo: dict) -> str:
    res = _run_once(_spec(fx), **combo)
    return serialize(res.geometry, res.parts, res.catalog,
                     center_on_page=True, relocate_crossing_stubs=True)


# ===========================================================================
# (G) GOLDEN / CANONICAL layer — mutate emitted .kicad_sch text
# ===========================================================================

_WIRE_BLOCK_RE = re.compile(r"\t\(wire\n(?:.*\n)*?\t\)\n", re.MULTILINE)


def _drop_wire(text: str) -> str:
    """Remove the first (wire ...) block — a dropped connection."""
    return _WIRE_BLOCK_RE.sub(
        lambda m, c=[0]: "" if not c[0] and not c.__setitem__(0, 1) else m.group(0),
        text, count=1)


def _double_wire_text(text: str) -> str:
    """Duplicate the first (wire ...) block — a doubled segment."""
    m = _WIRE_BLOCK_RE.search(text)
    if not m:
        return text
    return text[:m.end()] + m.group(0) + text[m.end():]


def _move_wire(text: str) -> str:
    """Shift one endpoint of the first wire by 2.54 mm — changed geometry."""
    def _shift(m: re.Match) -> str:
        x = float(m.group(2)) + 2.54
        return f"{m.group(1)}(xy {x:.4f} {m.group(3)})"
    m = _WIRE_BLOCK_RE.search(text)
    if not m:
        return text
    block = m.group(0)
    moved = re.sub(r"(\(pts\s+)\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)",
                   _shift, block, count=1)
    return text[:m.start()] + moved + text[m.end():]


def _reorder_wires(text: str) -> str:
    """Rotate the order of all (wire ...) blocks (no block changed) — a BENIGN
    emission-order permutation the canonicalizer must absorb."""
    trailing_nl = text.endswith("\n")
    lines = text.split("\n")
    if trailing_nl and lines and lines[-1] == "":
        lines = lines[:-1]
    blocks = _split_top_level_blocks(lines)
    wire_idx = [i for i, (k, _) in enumerate(blocks) if k == "wire"]
    if len(wire_idx) < 2:
        return text
    wires = [blocks[i] for i in wire_idx]
    rotated = wires[1:] + wires[:1]   # pure rotation — no block content changed
    for slot, blk in zip(wire_idx, rotated):
        blocks[slot] = blk
    out_lines: list[str] = []
    for _, blk in blocks:
        out_lines.extend(blk)
    result = "\n".join(out_lines)
    if trailing_nl:
        result += "\n"
    return result


def _reverse_wire_dir(text: str) -> str:
    """Swap the two endpoints of the first wire (A->B => B->A) — BENIGN; the same
    wire. The canonicalizer's (pts ...) direction-normalization absorbs it."""
    def _swap(m: re.Match) -> str:
        return (f"{m.group(1)}(xy {m.group(4)} {m.group(5)}) "
                f"(xy {m.group(2)} {m.group(3)}){m.group(6)}")
    pts = re.compile(
        r"(\(pts\s+)\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)\s+"
        r"\(xy\s+(-?\d+\.?\d*)\s+(-?\d+\.?\d*)\)(\))")
    m = _WIRE_BLOCK_RE.search(text)
    if not m:
        return text
    block = pts.sub(_swap, m.group(0), count=1)
    return text[:m.start()] + block + text[m.end():]


@dataclass
class _NegControl:
    name: str
    expect_fail: bool       # should the golden go RED on this mutation?
    mutate: callable


_GOLDEN_CONTROLS = [
    _NegControl("drop_wire", True, _drop_wire),
    _NegControl("double_wire", True, _double_wire_text),
    _NegControl("move_wire", True, _move_wire),
    _NegControl("reorder_wires", False, _reorder_wires),       # benign: must PASS
    _NegControl("reverse_wire_dir", False, _reverse_wire_dir),  # benign: must PASS
]


# dual_ic_star_ground has many wires (drop/move targets); same_net_doubled_wire
# is the deliberately-colliding-segment decoy the canonical sort must keep stable.
_GOLDEN_FIXTURES = {
    "dual_ic_star_ground": {"decap_anchor": True, "align_decaps": True},
    "same_net_doubled_wire": {},
}


@pytest.mark.parametrize("fx", sorted(_GOLDEN_FIXTURES))
def test_golden_negative_controls(fx):
    """Each mutation drives the canonical golden comparison the right way."""
    text = _emit_text(fx, _GOLDEN_FIXTURES[fx])
    golden_canon = canonicalize(text)
    for c in _GOLDEN_CONTROLS:
        mutated = c.mutate(text)
        red = canonicalize(mutated) != golden_canon
        assert red == c.expect_fail, (
            f"{fx}/{c.name}: golden_red={red} expected "
            f"{'RED' if c.expect_fail else 'GREEN'}")


# ===========================================================================
# (G) NETLIST-EQUIVALENCE layer — mutate the partition / geometry
# ===========================================================================

@pytest.fixture(scope="module")
def clean_opamp_netlist():
    spec = _spec("opamp_inverter")
    run = _run_once(spec)                          # default combo is clean
    spec_nl = N.spec_netlist(spec)
    ip = N.emitted_netlist_inprocess(run, spec)
    nl, _ = N.emitted_netlist_kicadcli(run, _OUT, "opamp_negctl", with_pro=True)
    assert N.compare(ip, spec_nl)[0] and N.compare(nl, spec_nl)[0], (
        "baseline must be clean to run netlist negative controls")
    return spec_nl, ip, nl


def test_netlist_drop_net_goes_red(clean_opamp_netlist):
    """Delete the largest multi-pin net -> its pins vanish -> RED (both tiers)."""
    spec_nl, ip, nl = clean_opamp_netlist
    for base in (ip, nl):
        target = max(base, key=lambda k: len(base[k]))
        mutated = {k: v for k, v in base.items() if k != target}
        assert N.compare(mutated, spec_nl)[0] is False


def test_netlist_swap_pins_goes_red(clean_opamp_netlist):
    """Move one pin from net X into net Y -> two groups change -> RED (both tiers)."""
    spec_nl, ip, nl = clean_opamp_netlist
    for base in (ip, nl):
        multis = [k for k in base if len(base[k]) >= 2]
        a, b = multis[0], multis[1]
        pin = sorted(base[a])[0]
        m = {k: frozenset(v) for k, v in base.items()}
        m[a] = m[a] - {pin}
        m[b] = m[b] | {pin}
        assert N.compare(m, spec_nl)[0] is False


def test_netlist_double_wire_stays_green(clean_opamp_netlist):
    """Doubling a same-net segment changes no membership -> must stay GREEN."""
    spec_nl, ip, nl = clean_opamp_netlist
    for base in (ip, nl):
        m = {k: frozenset(v) for k, v in base.items()}
        assert N.compare(m, spec_nl)[0] is True


def test_netlist_dropped_geometry_wire_goes_red():
    """End-to-end: delete one NINV wire so a pin floats -> both tiers re-extract RED."""
    spec = _spec("opamp_inverter")
    spec_nl = N.spec_netlist(spec)
    run2 = _run_once(spec)
    idx = next(i for i, w in enumerate(run2.geometry.wires) if w.net == "NINV")
    del run2.geometry.wires[idx]
    ip = N.emitted_netlist_inprocess(run2, spec)
    nl, _ = N.emitted_netlist_kicadcli(run2, _OUT, "opamp_negctl_dropwire", with_pro=True)
    assert N.compare(ip, spec_nl)[0] is False
    assert N.compare(nl, spec_nl)[0] is False
