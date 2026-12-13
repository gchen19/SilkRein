"""Detect/emit + clean-lex + disjointness for the generalized ferrite_bead_pi
(C–L–C pi) motif.

The ferrite_bead_pi Primitive recognizes a pi filter (shunt-series-shunt: a
series element on the rail with a shunt ``Device:C`` to GND on EACH side) and
draws it idiomatically. Its series-element set was relaxed (§6) to accept a
**plain inductor** (``Device:L``/``Device:L_Small``) in addition to a ferrite
bead, so a plain-L C–L–C pi is now recognized with the SAME canonical geometry.

These tests assert it (1) NOW fires on the plain-L ``pi_filter`` fixture,
(2) STILL fires on the bead ``ferrite_bead_pi`` fixture, (3) does NOT
false-trigger on ``lc_output_filter`` (one shunt cap = LC, not pi) or
``t_filter`` (series-shunt-series = the DUAL), and (4) the neighbouring
recognizers (``lc_output_filter`` / ``t_filter``) stay silent on ``pi_filter``.
The one-cap(LC) vs two-cap(pi) disjointness is the guard-(c) contract; the
corpus-wide byte-identity no-op guard lives in test_golden_harness.py.
"""
from __future__ import annotations

import tempfile
from pathlib import Path

from kicad_mcp.authoring.sch_gd.verification import golden


def _ctx_for(fixture: str):
    """Build a post-placement TemplateContext for ``fixture`` (mirrors glue.py's
    ctx construction, using the final placed parts + catalog)."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts = res.parts
    catalog = res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False),
        catalog=catalog,
        part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
    )


def test_fixture_present():
    assert (golden.CORPUS / "pi_filter" / "spec.json").exists()


def test_detect_fires_on_plain_L_pi():
    """The relaxed recognizer fires on a plain-``Device:L`` C–L–C pi and picks
    the series inductor + BOTH shunt caps, claiming the two rail nodes (never GND)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive,
    )

    matches = FerriteBeadPiPrimitive().detect(_ctx_for("pi_filter"))
    assert len(matches) == 1, f"expected one pi match, got {len(matches)}"
    m = matches[0]
    assert set(m.member_refs) == {"L1", "Cin", "Cout"}
    assert m.meta["fb_ref"] == "L1"
    assert m.meta["in_net"] == "RF_IN"
    assert m.meta["out_net"] == "RF_OUT"
    assert m.meta["gnd_net"] == "GND"
    assert m.meta["consumer_ref"] == "U1"


def test_detect_still_fires_on_bead_pi():
    """Relaxing the series set must not lose the original bead recognition."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive,
    )

    matches = FerriteBeadPiPrimitive().detect(_ctx_for("ferrite_bead_pi"))
    assert len(matches) == 1
    assert set(matches[0].member_refs) == {"FB1", "C1", "C2"}


def test_pi_emit_claims_internal_signal_nodes_never_gnd():
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive,
    )

    prim = FerriteBeadPiPrimitive()
    ctx = _ctx_for("pi_filter")
    (match,) = prim.detect(ctx)
    local = prim.emit(match, ctx)
    assert local.handled_nets == frozenset({"RF_IN", "RF_OUT"})
    assert "GND" not in local.handled_nets
    assert set(local.placed_parts) == {"L1", "Cin", "Cout"}
    assert all(w.net in {"RF_IN", "RF_OUT"} for w in local.wires)


def test_pi_fixture_is_clean():
    from kicad_mcp.authoring.sch_gd.verification.corpus_render import diagnose
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.serialize import serialize

    spec = golden.load_spec("pi_filter")
    res = cached_run_once(spec, None)
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "c.kicad_sch"
        p.write_text(serialize(res.geometry, res.parts, res.catalog, **golden.SERIALIZE_KW))
        lex = tuple(diagnose(p, parse_spec(spec, strict=False))["lex"])
    assert lex[:2] == (0, 0), f"pi_filter fixture carries lethal/HARD: {lex}"


def test_pi_no_false_trigger_on_one_cap_LC_or_T():
    """The two shunt caps (one each side) are the pi signature. An LC output
    filter (ONE shunt cap) and a T (series-shunt-series, one MID shunt) must NOT
    read as a pi — even now that a plain ``Device:L`` is an accepted series kind."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.ferrite_bead_pi import (
        FerriteBeadPiPrimitive,
    )

    prim = FerriteBeadPiPrimitive()
    assert prim.detect(_ctx_for("lc_output_filter")) == [], \
        "pi false-triggered on the one-cap LC output filter"
    assert prim.detect(_ctx_for("t_filter")) == [], \
        "pi false-triggered on the T filter"


def test_neighbours_do_not_steal_the_pi():
    """Disjointness in the OTHER direction: neither the LC output filter nor the
    T recognizer may claim the plain-L pi (two shunt caps, one each side)."""
    from kicad_mcp.authoring.sch_gd.layer2_templates.lc_output_filter import (
        LcOutputFilterPrimitive,
    )
    from kicad_mcp.authoring.sch_gd.layer2_templates.t_filter import TFilterPrimitive

    assert LcOutputFilterPrimitive().detect(_ctx_for("pi_filter")) == [], \
        "lc_output_filter stole the pi's match"
    assert TFilterPrimitive().detect(_ctx_for("pi_filter")) == [], \
        "t_filter stole the pi's match"
