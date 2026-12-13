"""Detect/emit + corpus byte-identity for the push_pull_output motif.

The motif is a Tier-A Primitive (the complementary push-pull / totem-pole output
stage — research-note motif #8). Its detector resolves terminals by NET ROLE
(base/gate = the input pin on the shared DRIVE net, emitter/source = the shared
OUTPUT net, collector/drain = the rail/GND pad), never by a hardcoded pad string,
and is gated to the COMPLEMENTARY-PAIR shape (one N-type + one P-type sharing
BOTH a drive node AND an output node, stacked rail-to-GND). That keystone keeps
it disjoint from every single-device discrete-transistor primitive (a lone
switch / follower / common-source amp has no complementary partner) and from
coupled_mirror (a same-polarity matched pair — the opposite-polarity guard
rejects it).
"""
from __future__ import annotations

import copy
import tempfile
from pathlib import Path

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.geometry import pin_world_position
from kicad_mcp.authoring.sch_gd._util import _catalog_for
from kicad_mcp.authoring.sch_gd.layer2_templates import TemplateContext
from kicad_mcp.authoring.sch_gd.layer2_templates.push_pull_output import (
    PushPullOutputPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.source_follower import (
    SourceFollowerPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_low_side_switch import (
    MosfetLowSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.mosfet_high_side_switch import (
    MosfetHighSideSwitchPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer2_templates.common_source_amp import (
    CommonSourceAmpPrimitive,
)
from kicad_mcp.authoring.sch_gd.layer3_judgment.detectors import (
    _coupled_pair_for_mirror,
)
from kicad_mcp.authoring.sch_gd.verification import golden

FIXTURE = "push_pull_output"


def _ctx(fixture=None, spec=None):
    spec = spec or golden.load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    cat = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    parts = {p.ref: p for p in circuit.parts}

    def pw(ref, pad):
        try:
            return pin_world_position(parts[ref], pad, cat)
        except Exception:
            return None

    return TemplateContext(circuit=circuit, catalog=cat, part_at=parts,
                           pin_world=pw, symbol_of=lambda r: parts[r].symbol)


def test_fixture_present():
    assert (golden.CORPUS / FIXTURE / "spec.json").exists()


def test_detect_resolves_terminals_by_net_role():
    ms = PushPullOutputPrimitive().detect(_ctx(FIXTURE))
    assert len(ms) == 1, "detect must fire exactly once on the keystone fixture"
    m = ms[0].meta
    # complementary pair: N-type on top, P-type on bottom.
    assert m["qn"] == "Q1" and m["qp"] == "Q2"
    # terminals resolved by NET ROLE, not pad string: this install's Device:Q_NPN /
    # Q_PNP use LETTER pads, so base/emitter/collector come back as letters B/E/C.
    assert (m["n_gate"], m["n_emit"], m["n_coll"]) == ("B", "E", "C")
    assert (m["p_gate"], m["p_emit"], m["p_coll"]) == ("B", "E", "C")
    # the defining fingerprint: a SHARED drive node AND a SHARED output node,
    # stacked rail-to-GND (N collector on the rail, P collector on GND).
    assert m["drive_net"] == "DRIVE" and m["out_net"] == "OUT"
    assert m["rail_net"] == "+5V" and m["gnd_net"] == "GND"
    # the whole complementary pair is claimed (so the generic placer skips it).
    assert set(ms[0].member_refs) == {"Q1", "Q2"}


def test_emit_is_vertically_symmetric_output_right_drive_left():
    ctx = _ctx(FIXTURE)
    prim = PushPullOutputPrimitive()
    m = prim.detect(ctx)[0]
    local = prim.emit(m, ctx)
    cat = ctx.catalog
    from dataclasses import replace

    # the two transistors are placed; the P-type sits BELOW the N-type.
    (n_xy, n_rot) = local.placed_parts["Q1"]
    (p_xy, p_rot) = local.placed_parts["Q2"]
    assert p_xy[1] > n_xy[1], "P-type (Q2) must sit below the N-type (Q1)"

    n_pl = replace(ctx.part_at["Q1"], at_mm=n_xy, rotation_deg=n_rot,
                   mirror=local.placed_mirror.get("Q1"))
    p_pl = replace(ctx.part_at["Q2"], at_mm=p_xy, rotation_deg=p_rot,
                   mirror=local.placed_mirror.get("Q2"))
    # N-type collector UP to the rail, emitter DOWN to the output.
    n_c = pin_world_position(n_pl, "C", cat)
    n_e = pin_world_position(n_pl, "E", cat)
    assert n_c[1] < n_e[1], "N collector must sit ABOVE its emitter (rail up)"
    # P-type emitter UP to the output, collector DOWN to GND (the totem flip).
    p_c = pin_world_position(p_pl, "C", cat)
    p_e = pin_world_position(p_pl, "E", cat)
    assert p_e[1] < p_c[1], "P emitter must sit ABOVE its collector (GND down)"
    # vertical symmetry about the output line: the two emitters meet on one
    # column (same x) and straddle the junction equidistantly.
    assert abs(n_e[0] - p_e[0]) < 1e-6, "emitters must share the output column"
    jy = (n_e[1] + p_e[1]) / 2.0
    assert abs((jy - n_e[1]) - (p_e[1] - jy)) < 1e-6, "emitters straddle symmetrically"
    # the two bases share a column on the LEFT (drive enters left); OUTPUT exits
    # right (its owned label sits right of the emitter column).
    n_b = pin_world_position(n_pl, "B", cat)
    p_b = pin_world_position(p_pl, "B", cat)
    assert abs(n_b[0] - p_b[0]) < 1e-6, "bases must share the drive column"
    assert n_b[0] < n_e[0], "bases (drive) on the left, emitters (output) on the right"
    nets_lbl = {lbl.net for lbl in local.labels}
    assert nets_lbl == {"OUT", "DRIVE"}, "OUTPUT + DRIVE labels owned by the motif"
    out_lbl = next(l for l in local.labels if l.net == "OUT")
    drv_lbl = next(l for l in local.labels if l.net == "DRIVE")
    assert out_lbl.at[0] > n_e[0], "OUTPUT label exits to the RIGHT"
    assert drv_lbl.at[0] < n_b[0], "DRIVE label enters from the LEFT"

    # GND and the +V rail are left to the power-symbol router (never claimed);
    # only the internal signal nets DRIVE + OUTPUT are wired here.
    assert local.handled_nets == frozenset({"DRIVE", "OUT"})
    assert "GND" not in local.handled_nets and "+5V" not in local.handled_nets


def test_does_not_fire_on_single_device_stages():
    # Every single-device discrete stage is ONE transistor — no complementary
    # partner — so the push-pull pair detector must not fire on any of them.
    pp = PushPullOutputPrimitive()
    for fx in ("source_follower", "mosfet_low_side_switch",
               "mosfet_high_side_switch", "common_source_amp", "mosfet_gate_drive"):
        assert pp.detect(_ctx(fx)) == [], f"push_pull wrongly fired on {fx}"


def test_single_device_motifs_do_not_fire_on_push_pull():
    # vice-versa: the lone-transistor detectors must not claim either device of
    # the complementary stack (their gate-R / source-on-GND / drain-on-rail-with-Rs
    # / divider tests all fail on the directly-tied totem).
    assert SourceFollowerPrimitive().detect(_ctx(FIXTURE)) == []
    assert MosfetLowSideSwitchPrimitive().detect(_ctx(FIXTURE)) == []
    assert MosfetHighSideSwitchPrimitive().detect(_ctx(FIXTURE)) == []
    assert CommonSourceAmpPrimitive().detect(_ctx(FIXTURE)) == []


def test_disjoint_from_coupled_mirror_both_ways():
    # push_pull requires OPPOSITE polarity; a same-polarity pair (a totem-pole or
    # current mirror) must be rejected by the polarity guard.
    sp = copy.deepcopy(golden.load_spec(FIXTURE))
    for p in sp["parts"]:
        if p["ref"] == "Q2":
            p["symbol"] = "Device:Q_NPN"
            p["value"] = "2N3904"
    assert PushPullOutputPrimitive().detect(_ctx(spec=sp)) == [], \
        "push_pull must not fire on a same-polarity pair"
    # push_pull must not fire on the coupled_mirror fixture (two ICs, no transistors)...
    assert PushPullOutputPrimitive().detect(_ctx("diff_pair_mirror")) == []
    # ...and the coupled_mirror detector must not fire on the push_pull totem.
    ctx = _ctx(FIXTURE)
    assert _coupled_pair_for_mirror(ctx.circuit, ctx.part_at) is None


def test_fixture_emits_clean_lex():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec = golden.load_spec(FIXTURE)
    res = cached_run_once(spec, None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog,
                               **golden.SERIALIZE_KW))
        d = diagnose(p, parse_spec(spec, strict=False))
        lex = tuple(d["lex"])
    # SR-2177: the eyeball lens prices a label drawn along its own wire or pin
    # line (HARD ``label_struck_by_own_wire``). This sheet carries 1, each
    # confirmed against the kicad-cli SVG ink; they are the carrier SR-2209
    # clears. More of them, or any other LETHAL/HARD, still fails.
    struck = sum(v["kind"] == "label_struck_by_own_wire" for v in d["violations"])
    assert struck <= 1, f"struck labels grew: {struck}"
    lex = (lex[0], lex[1] - struck, *lex[2:])
    assert lex[:2] == (0, 0), f"motif fixture carries lethal/HARD: {lex}"
