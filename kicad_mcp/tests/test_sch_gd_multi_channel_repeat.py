"""Recognizer + congruence + selector-gate for multi_channel_repeat (SR-402).

The motif recognizes a multi-channel PMIC (>=3 role stems shared across >=2
channel indices) and takes ownership of the per-channel FB dividers that
``fb_divider`` declines, posing them sequentially against one shared occupancy
pool. Detection is exact on the corpus; the pose is selector-gated so it is
byte-identical when not selected.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden
from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch_gd.layer2_templates.multi_channel_repeat import (
    has_multi_channel_pmic, congruent_channels, MultiChannelRepeatPrimitive)
from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext


# Multi-channel PMICs the recognizer must fire on, with their congruent channels.
MULTI = {
    "adp5052": [1, 2, 3, 4],      # 5th channel is an LDO — not congruent, dropped
    "tps65263": [1, 2, 3],
    "tps59124": [1, 2],
    "ltm4644": [1, 2, 3, 4],
}

# Must NOT be recognized as multi-channel: single-channel parts + the
# mode-select-strap decoy (tps546c25 shares only MSEL1/MSEL2 — 1 stem).
SINGLE = ("tps546c25", "tps546c23", "tps61088", "lmr33630", "lt8640",
          "lt8640s", "tps7h4012", "lt3045", "regulator_with_fb_and_indicator")


def _circuit(fx):
    return parse_spec(golden.load_spec(fx), strict=False)


@pytest.mark.parametrize("fx", sorted(MULTI))
def test_recognizes_multi_channel(fx):
    assert has_multi_channel_pmic(_circuit(fx)), f"{fx}: should recognize PMIC"


@pytest.mark.parametrize("fx", SINGLE)
def test_rejects_single_channel_and_decoys(fx):
    assert not has_multi_channel_pmic(_circuit(fx)), (
        f"{fx}: must NOT be recognized (>=3 shared stems threshold is the FP story)")


@pytest.mark.parametrize("fx", sorted(MULTI))
def test_congruent_channels_match_expected(fx):
    got = congruent_channels(_circuit(fx))
    assert got["channels"] == MULTI[fx], f"{fx}: channels {got['channels']}"
    # Congruence contract: every returned channel carries the same core role
    # multiset (that IS what makes it a repeat), so the core is non-empty.
    assert got["core"], f"{fx}: empty congruence core"


def test_congruence_core_is_the_divider_plus_power_path():
    """tps65263's congruent core is exactly one buck channel: L, output cap, BST
    cap, SS cap, COMP R+C, and the FB divider (R_top on FB/VOUT, R_bot on FB/GND)."""
    core = congruent_channels(_circuit("tps65263"))["core"]
    # the two divider legs are the headline — R on (FB,VOUT) and R on (FB,GND)
    assert ("R", ("FB", "VOUT")) in core
    assert ("R", ("FB", "GND")) in core
    # one inductor SW->VOUT and one output cap
    assert ("L", ("LX", "VOUT")) in core
    assert ("C", ("GND", "VOUT")) in core


def _ctx(fx, **flags):
    circuit = _circuit(fx)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        **flags,
    )


def test_detect_is_selector_gated_off_by_default():
    # No use_multi_channel_repeat flag → detect returns [] (byte-identical path).
    assert MultiChannelRepeatPrimitive().detect(_ctx("tps65263")) == []


def test_detect_fires_when_enabled_and_owns_every_channel_divider():
    ms = MultiChannelRepeatPrimitive().detect(
        _ctx("tps65263", use_multi_channel_repeat=True))
    assert len(ms) == 1, "one Match for the whole PMIC (shared occupancy pool)"
    divs = ms[0].meta["dividers"]
    # tps65263 has three FB dividers, one per channel.
    assert len(divs) == 3
    assert {str(d["channel"]) for d in divs} == {"1", "2", "3"}


def test_detect_does_not_fire_on_single_channel():
    assert MultiChannelRepeatPrimitive().detect(
        _ctx("lmr33630", use_multi_channel_repeat=True)) == []


def _emit_text(fx, **combo):
    from kicad_mcp.authoring.sch_gd.glue import _run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize
    res = _run_once(golden.load_spec(fx), **combo)
    return serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW)


# ---------------------------------------------------------------------------
# The congruent channel-block pose (the glue-level region mutator)
# ---------------------------------------------------------------------------

def _posed_parts(fx):
    """Run the mutator standalone against the default placement."""
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.multi_channel_repeat import (
        _apply_multi_channel_repeat, _channel_part_sigs)
    spec = golden.load_spec(fx)
    circuit = parse_spec(spec, strict=False)
    res = cached_run_once(spec, None)
    parts = dict(res.parts)
    moved = _apply_multi_channel_repeat(parts, circuit, res.catalog)
    return parts, moved, _channel_part_sigs(circuit)


@pytest.mark.slow
def test_block_pose_relocates_every_congruent_core_part():
    # tps65263: 3 congruent channels x 8 core parts. The mutator either poses a
    # channel completely or not at all — and on the cleanest carrier it must
    # pose all three (that is the fixture this pose was built against).
    parts, moved, chan_sigs = _posed_parts("tps65263")
    assert len(moved) == 24, f"expected all 24 core parts moved, got {len(moved)}"
    for ci in (1, 2, 3):
        assert any(r in moved for r in chan_sigs[ci]), f"ch{ci} not posed"


@pytest.mark.slow
def test_block_pose_draws_divider_as_column():
    # The FB divider is drawn as a COLUMN: R_top directly above R_bot in the
    # same lane on the fb_divider pitch. That geometry (plus the wired tap) is
    # what clears divider_as_floaters — pin it so a packing regression that
    # scatters the pair across lanes fails loudly.
    parts, moved, chan_sigs = _posed_parts("tps65263")
    cong = congruent_channels(_circuit("tps65263"))
    for ci in cong["channels"]:
        legs = [r for r, s in chan_sigs[ci].items()
                if s[0] == "R" and "GND" in s[1]
                and any(t.upper().startswith("FB") for t in s[1])]
        tops = [r for r, s in chan_sigs[ci].items()
                if s[0] == "R" and "GND" not in s[1]
                and any(t.upper().startswith("FB") for t in s[1])]
        assert len(legs) == 1 and len(tops) == 1, f"ch{ci}: divider pair not found"
        (bx, by), (tx, ty) = parts[legs[0]].at_mm, parts[tops[0]].at_mm
        assert abs(bx - tx) < 1e-6, f"ch{ci}: divider split across lanes"
        assert abs((by - ty) - 15.24) < 1e-6, f"ch{ci}: column pitch {by - ty}"


@pytest.mark.slow
def test_block_pose_declines_cleanly_on_single_channel():
    # No multi-channel PMIC -> empty set, parts untouched.
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.multi_channel_repeat import (
        _apply_multi_channel_repeat)
    spec = golden.load_spec("lmr33630")
    circuit = parse_spec(spec, strict=False)
    res = cached_run_once(spec, None)
    parts = dict(res.parts)
    before = {r: p.at_mm for r, p in parts.items()}
    assert _apply_multi_channel_repeat(parts, circuit, res.catalog) == set()
    assert {r: p.at_mm for r, p in parts.items()} == before


@pytest.mark.slow
@pytest.mark.parametrize("fx", SINGLE)
def test_lever_byte_identical_on_non_pmic(fx):
    """The recognizer must not fire on single-channel parts, so the lever is a
    strict no-op there — byte-identical emit with the flag on vs off."""
    assert _emit_text(fx, multi_channel_repeat=True) == _emit_text(fx), (
        f"{fx}: multi_channel_repeat changed a non-PMIC emit")
