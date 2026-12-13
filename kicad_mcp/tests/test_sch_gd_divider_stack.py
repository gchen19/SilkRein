"""S2 (SR-182) — ``stack_divider_floaters`` lever: restack a 2-R series divider drawn
as two SEPARATED floaters into a visible wired R-over-R column, killing
``divider_as_floaters``. Detector: ``boundary_score._detect_divider_floaters``; this is
the FIX (default OFF, byte-safe, final-frame gated). See
design/sch_gd_legibility_remaining_slices_2026-07-07.md (S2).

Two tiers:
  * fast unit tests (no subprocess) lock the detection predicate + the geometry
    mechanism (labels dropped, tap wired, resistors stacked);
  * a ``slow`` integration test builds an ERC-clean floater on the real pipeline
    geometry, runs the glue lever, and asserts divider_as_floaters → 0, ERC-clean
    before AND after, the full lex does not rise, and the netlist is preserved.
"""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec, parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd.glue import (
    _find_floater_dividers,
    _restack_divider,
    _run_once,
    _stack_divider_floaters,
)
from kicad_mcp.authoring.sch_gd.ir import Geometry, LabelGlyph, WireSeg


# --- a minimal 2-R floater divider spec (mirrors the detector's _divider_spec) ---

def _divider_spec(*, tap="MID", other_a="VIN", other_b="GND", extra_tap_nodes=()):
    return {
        "parts": [{"ref": "R1", "footprint": "0402"},
                  {"ref": "R2", "footprint": "0402"},
                  {"ref": "U1", "footprint": "SOIC-8"}],
        "nets": [
            {"name": other_a, "nodes": [["R1", "1"], ["U1", "1"]]},
            {"name": tap, "nodes": [["R1", "2"], ["R2", "1"], *extra_tap_nodes]},
            {"name": other_b, "nodes": [["R2", "2"], ["U1", "2"]]},
        ],
    }


def _parts_of(spec):
    return {p["ref"]: PartSpec(ref=p["ref"], value=p.get("value", ""),
                               footprint=p["footprint"])
            for p in spec["parts"]}


def _catalog_for(parts):
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    cat = SymbolCatalog()
    for p in parts.values():
        cat.ensure(_lib_id(p))
    return cat


def _floater_geo(parts, cat, *, tap="MID", n_labels=2):
    """Two vertical R floaters ~28 mm apart, tap realised by ``n_labels`` net labels."""
    from kicad_mcp.authoring.sch_gd._util import _lib_id
    parts["R1"] = PartSpec(ref="R1", value="", footprint="0402", at_mm=(150.0, 100.0))
    parts["R2"] = PartSpec(ref="R2", value="", footprint="0402", at_mm=(150.0, 127.94))
    g = Geometry()
    g.part_poses = {r: (p.at_mm, p.rotation_deg) for r, p in parts.items()}
    labs = [(pin_world_position(parts["R1"], "2", cat), tap),
            (pin_world_position(parts["R2"], "1", cat), tap)]
    for at, net in labs[:n_labels]:
        g.labels.append(LabelGlyph(at=at, net=net))
    # non-tap legs carry their own single labels (VIN / GND) — not the tap.
    g.labels.append(LabelGlyph(at=pin_world_position(parts["R1"], "1", cat), net="VIN"))
    g.labels.append(LabelGlyph(at=pin_world_position(parts["R2"], "2", cat), net="GND"))
    return g


# --- fast: detection predicate ----------------------------------------------

def test_detects_floater_divider():
    spec = _divider_spec(extra_tap_nodes=[["U1", "5"]])
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)
    pairs = _find_floater_dividers(spec, geo, parts, cat)
    assert len(pairs) == 1
    ra, pa, rb, pb, tap, extra = pairs[0]
    assert {ra, rb} == {"R1", "R2"} and tap == "MID"
    assert ("U1", "5") in extra


def test_one_tap_label_not_flagged():
    """A wired stack carries 0-1 tap labels — the fix's own output must not re-flag."""
    spec = _divider_spec()
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=1)
    assert _find_floater_dividers(spec, geo, parts, cat) == []


def test_rail_net_excluded():
    """A tap net with > _DIVIDER_MAX_NET_NODES members is a rail, not a divider tap."""
    spec = _divider_spec(tap="VCC",
                         extra_tap_nodes=[["U1", "5"], ["U1", "6"], ["U1", "7"]])
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2, tap="VCC")
    assert _find_floater_dividers(spec, geo, parts, cat) == []


def test_parallel_resistors_not_flagged():
    """Two R whose OTHER pins land on the SAME net are parallel, not a series divider."""
    spec = {
        "parts": [{"ref": "R1", "footprint": "0402"},
                  {"ref": "R2", "footprint": "0402"},
                  {"ref": "U1", "footprint": "SOIC-8"}],
        "nets": [
            {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"], ["U1", "5"]]},
            {"name": "RAILX", "nodes": [["R1", "1"], ["R2", "2"], ["U1", "6"]]},
        ],
    }
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)
    assert _find_floater_dividers(spec, geo, parts, cat) == []


# --- fast: the restack mechanism (geometry-only, no serialize) ---------------

def test_restack_wires_tap_and_drops_labels():
    spec = _divider_spec()
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)
    assert sum(1 for l in geo.labels if l.net == "MID") == 2
    assert not [w for w in geo.wires if w.net == "MID"]

    (ra, pa, rb, pb, tap, extra) = _find_floater_dividers(spec, geo, parts, cat)[0]
    _restack_divider(geo, parts, cat, ra, pa, rb, pb, tap, extra, gap=2.54)

    # every tap label dropped; a tap WIRE now joins the two tap pins.
    assert not [l for l in geo.labels if l.net == "MID"]
    mid_wires = [w for w in geo.wires if w.net == "MID"]
    assert len(mid_wires) == 1
    ta = pin_world_position(parts[ra], pa, cat)
    tb = pin_world_position(parts[rb], pb, cat)
    ends = {tuple(round(v, 2) for v in mid_wires[0].a),
            tuple(round(v, 2) for v in mid_wires[0].b)}
    assert tuple(round(v, 2) for v in ta) in ends
    assert tuple(round(v, 2) for v in tb) in ends
    # rb pulled adjacent to ra's tap pin (short connecting wire = a real stack).
    span = abs(ta[0] - tb[0]) + abs(ta[1] - tb[1])
    assert span <= 4.0, f"tap wire not short ({span:.2f} mm) — not stacked"
    # non-tap legs keep their own single labels.
    assert {l.net for l in geo.labels} == {"VIN", "GND"}


# --- fast: the SR-103-twin net-guard on the re-pose drag ------------------------

def test_remap_kidnaps_foreign_label_unguarded():
    """Bug repro (SR-103-twin): with no net-guard, re-posing rb drags a FOREIGN net's
    label off rb's OLD pad tip onto rb's NEW tip. This is the exact mechanism that
    shorted V5IN<->GND in SR-103 (a proximity-only drag), reproduced at rb's boundary."""
    from kicad_mcp.authoring.sch_gd.glue import _pt_near, _remap_part_rigid
    spec = _divider_spec()
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)  # MID@R1.2,R2.1 ; VIN@R1.1 ; GND@R2.2
    # dense placement transiently stacks a FOREIGN pin (net not on R2) exactly on
    # R2's pad-2 tip — plant its label there.
    r2_tip2 = pin_world_position(parts["R2"], "2", cat)
    geo.labels.append(LabelGlyph(at=r2_tip2, net="V5IN"))

    new_at = (parts["R2"].at_mm[0], parts["R2"].at_mm[1] + 5.08)
    _remap_part_rigid(geo, parts, "R2", new_at, 0.0, cat)  # own_nets=None → unguarded

    foreign = next(l for l in geo.labels if l.net == "V5IN")
    assert not _pt_near(foreign.at, r2_tip2), (
        "unguarded drag should KIDNAP the foreign label off its pin (bug repro)")


def test_remap_net_guard_keeps_foreign_label():
    """The fix: passing rb's OWN nets leaves a foreign-net label on its own pin while
    still dragging rb's own-net label onto the new tip."""
    from kicad_mcp.authoring.sch_gd.glue import _pt_near, _remap_part_rigid
    spec = _divider_spec()
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)
    r2_tip2 = pin_world_position(parts["R2"], "2", cat)
    r2_tip1_old = pin_world_position(parts["R2"], "1", cat)  # R2's OWN MID label
    geo.labels.append(LabelGlyph(at=r2_tip2, net="V5IN"))

    new_at = (parts["R2"].at_mm[0], parts["R2"].at_mm[1] + 5.08)
    _remap_part_rigid(geo, parts, "R2", new_at, 0.0, cat, own_nets={"MID", "GND"})

    foreign = next(l for l in geo.labels if l.net == "V5IN")
    assert _pt_near(foreign.at, r2_tip2), (
        "net-guard must leave the FOREIGN label behind on its own pin")
    # R2's own MID label (was at old pad-1 tip) followed the re-pose onto the new tip.
    r2_tip1_new = pin_world_position(parts["R2"], "1", cat)
    assert not _pt_near(r2_tip1_new, r2_tip1_old), "sanity: R2 actually moved"
    own_moved = [l for l in geo.labels
                 if l.net == "MID" and _pt_near(l.at, r2_tip1_new)]
    assert own_moved, "net-guard must still drag R2's OWN-net label onto its new tip"


def test_restack_divider_forwards_own_nets_guard():
    """``_restack_divider`` forwards ``own_nets`` to the re-pose so the production
    restack can't kidnap a foreign label stacked on rb's old tip."""
    from kicad_mcp.authoring.sch_gd.glue import _pt_near
    spec = _divider_spec()
    parts = _parts_of(spec)
    cat = _catalog_for(parts)
    geo = _floater_geo(parts, cat, n_labels=2)
    (ra, pa, rb, pb, tap, extra) = _find_floater_dividers(spec, geo, parts, cat)[0]
    rb_tip_other = pin_world_position(parts[rb], "2" if pb == "1" else "1", cat)
    geo.labels.append(LabelGlyph(at=rb_tip_other, net="V5IN"))

    _restack_divider(geo, parts, cat, ra, pa, rb, pb, tap, extra, gap=2.54,
                     own_nets={"MID", "GND"})

    foreign = next(l for l in geo.labels if l.net == "V5IN")
    assert _pt_near(foreign.at, rb_tip_other), (
        "forwarded net-guard must keep the foreign label on its own pin")


# --- integration: ERC + final-frame drop on real pipeline geometry -----------

def _erc_errors(sch: Path) -> int:
    kc = shutil.which("kicad-cli") or os.path.expanduser("~/.local/bin/kicad-cli")
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "erc.json"
        subprocess.run([kc, "sch", "erc", "--exit-code-violations", "--format",
                        "json", "-o", str(out), str(sch)],
                       capture_output=True, text=True)
        j = json.loads(out.read_text())
        return sum(1 for s in j.get("sheets", []) for v in s.get("violations", [])
                   if v.get("severity") == "error")


# A minimal buildable divider circuit: input header J1 + a 2-R series divider.
_TOY = {
    "board": {"layers": 2},
    "parts": [
        {"ref": "J1", "value": "IN", "footprint": "SOT-23-5"},
        {"ref": "R1", "value": "100k", "footprint": "0402"},
        {"ref": "R2", "value": "10k", "footprint": "0402"},
    ],
    "nets": [
        {"name": "VIN", "nodes": [["J1", "1"], ["R1", "1"]]},
        {"name": "MID", "nodes": [["R1", "2"], ["R2", "1"]]},
        {"name": "GND", "nodes": [["J1", "5"], ["R2", "2"]]},
    ],
}


def _emit_floater_geometry():
    """Build the toy on the real pipeline (ERC-clean, correct power/flags), then
    deterministically arrange the divider as two grid-aligned floaters ~28 mm apart
    (tap = 2 net labels). The placer wires short 2-node taps directly, so we inject
    the floater condition the detector fires on — a faithful, deterministic fixture."""
    res = _run_once(copy.deepcopy(_TOY), use_plan=False)
    geo, parts, cat = res.geometry, res.parts, res.catalog
    from kicad_mcp.authoring.sch_gd.glue import _remap_part_rigid
    geo.wires[:] = [w for w in geo.wires if w.net != "MID"]
    r1 = parts["R1"].at_mm
    _remap_part_rigid(geo, parts, "R2", (r1[0], r1[1] + 27.94), 0.0, cat)  # 22 * 1.27
    geo.labels.append(LabelGlyph(at=pin_world_position(parts["R1"], "2", cat), net="MID"))
    geo.labels.append(LabelGlyph(at=pin_world_position(parts["R2"], "1", cat), net="MID"))
    return res, geo, parts, cat


def _measure(geo, parts, cat, res, circuit):
    from kicad_mcp.authoring.sch_gd.serialize import serialize_to_file
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "s.kicad_sch"
        serialize_to_file(geo, parts, cat, out, paper="A4",
                          driven_power_nets=res.driven_power_nets)
        d = diagnose(out, circuit)
        erc = _erc_errors(out)
    counts = {}
    for v in d["violations"]:
        counts[v["kind"]] = counts.get(v["kind"], 0) + 1
    return counts.get("divider_as_floaters", 0), tuple(d["lex"]), erc


@pytest.mark.slow
def test_lever_stacks_floater_divider_erc_clean():
    res, geo, parts, cat = _emit_floater_geometry()
    circuit = parse_spec(_TOY, strict=False)

    pre_div, pre_lex, pre_erc = _measure(geo, parts, cat, res, circuit)
    assert pre_div == 1, "fixture did not present a floater divider"
    assert pre_erc == 0, "fixture (pre-lever) is not ERC-clean"

    n = _stack_divider_floaters(geo, _TOY, parts, cat, circuit, res.driven_power_nets)
    assert n == 1, "lever did not stack the divider"

    post_div, post_lex, post_erc = _measure(geo, parts, cat, res, circuit)
    assert post_div == 0, "divider_as_floaters not eliminated"
    assert post_erc == 0, "lever introduced ERC errors"
    # the full boundary lex must not rise (no new higher-tier legibility defect).
    assert post_lex <= pre_lex, f"full lex rose {pre_lex} -> {post_lex}"

    # netlist preserved (the wired stack carries the tap the labels used to name).
    from kicad_mcp.authoring.sch_gd.verification import netlist as NL

    class _Shim:
        def __init__(self, g, p, c):
            self.geometry, self.parts, self.catalog = g, p, c

    ok, why = NL.compare(
        NL.emitted_netlist_inprocess(_Shim(geo, parts, cat), _TOY),
        NL.spec_netlist(_TOY))
    assert ok, f"netlist changed: {why}"


@pytest.mark.slow
def test_default_off_is_byte_identical():
    """The lever param defaults OFF and is a genuine last actor; a bare build and a
    ``stack_divider_floaters=True`` build of a spec WITHOUT a floater divider (the
    placer wires this toy's short tap) emit byte-identical schematics — the byte-safe
    opt-in contract that keeps the committed goldens unperturbed."""
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    from kicad_mcp.authoring.sch_gd.verification import golden as G

    r_off = _run_once(copy.deepcopy(_TOY))
    r_on = _run_once(copy.deepcopy(_TOY), stack_divider_floaters=True)
    s_off = serialize(r_off.geometry, r_off.parts, r_off.catalog, **G.SERIALIZE_KW)
    s_on = serialize(r_on.geometry, r_on.parts, r_on.catalog, **G.SERIALIZE_KW)
    assert s_off == s_on, "lever perturbed a no-floater build (not byte-safe)"
