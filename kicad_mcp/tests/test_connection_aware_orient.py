"""Connection-aware orientation chooser (EXPERIMENTAL ``connection_aware_orient``).

Two layers:

1. Unit tests for the PURE chooser (``layer1_geometry.orient``): a Device:C is
   rotated so its supply pad's outward vector points back toward the consumer's
   bypassed pin (the chip→cap axis reversed), GND pad away.
2. Pipeline tests: the lever is DEFAULT-OFF and byte-identical when off, and when
   on it never regresses lethal/HARD (the emit-and-score gate) — verified on the
   payoff fixtures four_sided_chip + opamp_inverter.
"""
from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from kicad_mcp.authoring.pcb_writer import PartSpec, parse_spec
from kicad_mcp.authoring.sch.geometry import pin_outward_unit
from kicad_mcp.authoring.sch.symbol_catalog import SymbolCatalog
from kicad_mcp.authoring.sch_gd import serialize as ser
from kicad_mcp.authoring.sch_gd.glue import _run_once
from kicad_mcp.authoring.sch_gd.layer1_geometry import orient as o
from kicad_mcp.authoring.sch_gd.verification.golden import list_fixtures
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)
from tests._tps61235_assets import tps61235_symbol  # noqa: F401  (autouse)

_FIX = Path(__file__).parent / "datasets" / "hand_authored_references"
# SR-801: go through the shared enumerator so the LARGE fixtures stay out.
_ALL = list_fixtures()


def _cat():
    c = SymbolCatalog()
    c.ensure("Device:C")
    return c


def _cap(rot=0.0):
    return PartSpec(ref="C1", value="100nF", footprint="0402",
                    symbol="Device:C", at_mm=(0.0, 0.0), rotation_deg=rot)


# ---------------------------------------------------------------------------
# Unit tests: pure chooser
# ---------------------------------------------------------------------------

@pytest.mark.parametrize("want,expect_rot", [
    ((0.0, -1.0), 0.0),    # pad1 outward UP    → rot 0
    ((-1.0, 0.0), 90.0),   # pad1 outward LEFT  → rot 90
    ((0.0, 1.0), 180.0),   # pad1 outward DOWN  → rot 180
    ((1.0, 0.0), 270.0),   # pad1 outward RIGHT → rot 270
])
def test_rotation_points_pad_outward(want, expect_rot):
    cat = _cat()
    rot = o.rotation_pointing_pad_outward(_cap(), "Device:C", "1", want, cat)
    assert rot == expect_rot
    # and verify the claim: at that rotation, pad1's outward IS ``want``.
    ox, oy = pin_outward_unit(replace(_cap(), rotation_deg=rot), "1", cat)
    assert (round(ox), round(oy)) == (round(want[0]), round(want[1]))


@pytest.mark.parametrize("axis,expect_rot", [
    # axis = chip→cap. supply pad must face -axis (back toward the chip pin).
    ((1.0, 0.0), 90.0),    # cap right of chip → supply faces LEFT → rot 90
    ((-1.0, 0.0), 270.0),  # cap left of chip  → supply faces RIGHT → rot 270
    ((0.0, 1.0), 0.0),     # cap below chip    → supply faces UP   → rot 0
    # SR-2326: cap above chip → supply facing DOWN would put GND on top → the
    # cap stands rail-up instead (rot 0).
    ((0.0, -1.0), 0.0),
])
def test_decap_supply_faces_consumer(axis, expect_rot):
    cat = _cat()
    parts = {"C1": _cap()}
    rot = o.choose_decap_rotation(
        "C1", parts, cat, outward_axis=axis, supply_pad="1")
    assert rot == expect_rot


def test_chooser_is_pure_no_mutation():
    """``choose_orientations`` proposes; it must NOT mutate the parts dict."""
    spec = json.loads((_FIX / "four_sided_chip" / "spec.json").read_text())
    res = _run_once(spec)
    parts = res.parts
    before = {r: (p.at_mm, p.rotation_deg) for r, p in parts.items()}
    from kicad_mcp.authoring.sch_gd.glue import (
        _decoupler_outward_axes, _cap_supply_pads)
    from kicad_mcp.authoring.sch.placement.decoupler_snap import _looks_like_decoupler
    circuit = parse_spec(spec, strict=False)
    cap_refs = [r for r, p in parts.items()
                if _looks_like_decoupler(r, circuit.nets)]
    ax = _decoupler_outward_axes(parts, cap_refs, circuit, res.catalog)
    sup = _cap_supply_pads(parts, ax, circuit)
    prop = o.choose_orientations(parts, res.catalog, circuit,
                                 cap_outward=ax, cap_supply_pad=sup)
    assert prop  # four_sided proposes a non-empty re-orientation
    after = {r: (p.at_mm, p.rotation_deg) for r, p in parts.items()}
    assert before == after


def test_proposal_only_includes_changed_refs():
    """A proposal entry's rotation must DIFFER from the cap's current one."""
    spec = json.loads((_FIX / "four_sided_chip" / "spec.json").read_text())
    res = _run_once(spec)
    from kicad_mcp.authoring.sch_gd.glue import (
        _decoupler_outward_axes, _cap_supply_pads)
    from kicad_mcp.authoring.sch.placement.decoupler_snap import _looks_like_decoupler
    circuit = parse_spec(spec, strict=False)
    cap_refs = [r for r, p in res.parts.items()
                if _looks_like_decoupler(r, circuit.nets)]
    ax = _decoupler_outward_axes(res.parts, cap_refs, circuit, res.catalog)
    sup = _cap_supply_pads(res.parts, ax, circuit)
    prop = o.choose_orientations(res.parts, res.catalog, circuit,
                                 cap_outward=ax, cap_supply_pad=sup)
    for ref, rot in prop.items():
        assert abs((rot % 360) - (res.parts[ref].rotation_deg % 360)) > 0.5


# ---------------------------------------------------------------------------
# Pipeline: default-off byte-identity
# ---------------------------------------------------------------------------

def _emit(spec, **kw):
    res = _run_once(spec, **kw)
    return ser.serialize(res.geometry, res.parts, res.catalog, center_on_page=True)


@pytest.mark.parametrize("name", _ALL)
def test_lever_off_is_byte_identical(name):
    """``connection_aware_orient=False`` adds nothing: the dispatch guard is False
    and no override is applied, so the lever-off emit equals the bare emit.

    Several routing-heavy fixtures (opamp_inverter, signal_chain_3block, bq...) are
    pre-existing run-to-run byte-NONDETERMINISTIC (router/crossing-resolver set
    ordering; see project memory + ``test_pipeline_is_deterministic_across_hash_
    seeds`` which compares hash-SETS on them). So we first probe whether the BARE
    path is byte-reproducible on this run: if it is, demand byte-identity vs the
    lever-off emit; if the bare path itself drifts, fall back to the stable
    production LEX TUPLE (which the gate reads) — either way the lever-off path
    must be behaviourally indistinguishable from bare."""
    spec = json.loads((_FIX / name / "spec.json").read_text())
    bare1 = _emit(spec)
    bare2 = _emit(spec)
    off = _emit(spec, connection_aware_orient=False)
    if bare1 == bare2 and off == bare1:
        return                  # bare is reproducible here → byte-identity held
    # Either the bare path drifts byte-for-byte on its own (bare1 != bare2), or
    # it drifted BETWEEN bare2 and the off emit — the two-emit reproducibility
    # probe is racy against the known router/crossing-resolver set-ordering
    # drift (signal_chain_3block flipped one wire endpoint mid-sequence under
    # the full suite, 2026-06-10 triage, while passing 3/3 in isolation).
    # Fall back to the stable production LEX TUPLE either way — the lever-off
    # path must stay behaviourally indistinguishable from bare.
    assert _serial_lex(spec) == _serial_lex(spec, connection_aware_orient=False)


# ---------------------------------------------------------------------------
# Pipeline: lever-on never regresses lethal/HARD (the emit-and-score gate)
# ---------------------------------------------------------------------------

def _serial_lex(spec, **kw):
    import tempfile
    from kicad_mcp.authoring.sch.boundary_score import score_schematic
    res = _run_once(spec, **kw)
    circuit = parse_spec(spec, strict=False)
    with tempfile.NamedTemporaryFile("w", suffix=".kicad_sch", delete=False) as f:
        out = Path(f.name)
    ser.serialize_to_file(res.geometry, res.parts, res.catalog, out)
    try:
        sc = score_schematic(out, spec=circuit, detect_net_merge=True,
                             detect_wire_over_pin_stub=True)
        return sc.lex_tuple()
    finally:
        out.unlink()


@pytest.mark.parametrize("name", [
    "four_sided_chip", "opamp_inverter",
    # mcu_quad UN-QUARANTINED 2026-06-12: the 2026-06-10 triage quarantine
    # (orient HARD 0->2 under the truthful wire-body measure, deferred as
    # "lane-arbiter-grade work") cleared when the slice-5 label-slide stub fix
    # landed (a slid label's stub may no longer cross a placed power glyph —
    # the same geometry the orient combo tripped). xpassed in the 2026-06-12
    # gate; the ratchet locks it green.
    "mcu_quad_decoupling",
    "bq25622_charger"])
def test_lever_on_does_not_regress_lethal_hard(name):
    spec = json.loads((_FIX / name / "spec.json").read_text())
    off = _serial_lex(spec)
    on = _serial_lex(spec, connection_aware_orient=True)
    # lethal/HARD must never rise (the gate's hard floor).
    assert (on[0], on[1]) <= (off[0], off[1]), f"{name}: {off} -> {on}"


def test_opamp_lethal_rakes_stay_cleared():
    """opamp_inverter: the baseline's wire-over-pin-stub LETHAL rakes (3) were
    historically cleared only by the connection-aware re-orient (this test's
    original form asserted baseline>0 / lever-on==0). The 2026-06-12 label-
    slide stub fix (a stub may not cross a placed power glyph, wire_label.py)
    cleared the BASELINE too — so this is now a zero-ratchet on both paths:
    neither the default emit nor the lever-on emit may ship a lethal again."""
    spec = json.loads((_FIX / "opamp_inverter" / "spec.json").read_text())
    off = _serial_lex(spec)
    on = _serial_lex(spec, connection_aware_orient=True)
    assert off[0] == 0     # baseline rake-free since the stub fix (ratchet)
    assert on[0] == 0      # the lever holds it


def _collinear_diff_net(spec, **kw):
    """Different-net collinear-overlap count for an emit (over geometry.wires —
    the same surface the orient gate's _orient_metrics scores)."""
    from kicad_mcp.authoring.sch_gd.layer1_geometry.wire_hygiene import (
        collinear_wire_overlap_different_net as cdn)
    res = _run_once(spec, **kw)
    return cdn([(w.a, w.b, w.net) for w in res.geometry.wires])


def test_signal_bus_lever_on_clears_collinear_short():
    """signal_bus_crossing (Phase B Finding A): each decap routes its VCC and GND
    escapes up the SAME column (opposite-rail wires drawn on top of each other =
    a legibility short the serial lex tuple is blind to). The connection-aware
    re-orient flips Cmcu/Cdac to 270 (supply pad faces the consumer pin), un-
    stacking the escapes onto separate axes. The gate now SCORES different-net
    collinear overlap (a reduction is a correctness win), so it accepts the flip:
    diff-net collinear overlap 2 -> 0, lethal/HARD held."""
    spec = json.loads((_FIX / "signal_bus_crossing" / "spec.json").read_text())
    off_cdn = _collinear_diff_net(spec)
    on_cdn = _collinear_diff_net(spec, connection_aware_orient=True)
    assert off_cdn == 2     # baseline stacks both decaps' VCC/GND escapes
    assert on_cdn == 0      # the lever un-stacks them
    # and lethal/HARD must not regress to buy that win.
    off, on = _serial_lex(spec), _serial_lex(spec, connection_aware_orient=True)
    assert (on[0], on[1]) <= (off[0], off[1]), f"{off} -> {on}"


# ---------------------------------------------------------------------------
# SR-1062 — the gate's greedy-drop loop must not rebuild a subset it already has
# ---------------------------------------------------------------------------

def _gate_build_trace(spec, monkeypatch):
    """Every ``_run_once`` build the gate performs, as its ``_orient_overrides``
    signature. The outermost (dispatching) call is dropped — it builds nothing,
    it hands off to ``_gate_connection_aware_orient``."""
    from kicad_mcp.authoring.sch_gd import glue

    orig = glue._run_once
    seen: list = []

    def counted(spec_, **kw):
        ov = kw.get("_orient_overrides")
        seen.append(tuple(sorted(ov.items())) if ov else ())
        return orig(spec_, **kw)

    monkeypatch.setattr(glue, "_run_once", counted)
    glue._run_once(spec, connection_aware_orient=True)
    return seen[1:]


@pytest.mark.parametrize("name", ["dual_ic_star_ground", "opamp_sallen_key"])
def test_orient_gate_never_rebuilds_a_subset(name, monkeypatch):
    """SR-1062: the O(k²) greedy-drop loop used to pay for three provably
    redundant builds — iteration 1 rebuilt the ``full`` proposal it had just
    scored, every iteration rebuilt the winning trial of the previous one, and
    the last iteration's empty-subset trial rebuilt the baseline. All three are
    now carried forward as ``(build, metric)``.

    The invariant that encodes the saving, and that cannot silently regress: no
    ``_orient_overrides`` subset is ever built twice inside one gate run. The
    trials within one iteration are distinct by construction (each drops a
    different ref) and successive iterations have different subset SIZES, so
    zero repeats is exactly "the three redundancies are gone".

    ``dual_ic_star_ground`` exercises ALL THREE (its proposal is rejected, one
    cap is dropped, the surviving subset is carried into iteration 2, and that
    iteration's only trial is the empty subset = the baseline: 7 → 4 gate
    builds); ``opamp_sallen_key`` exercises the ``full`` carry (6 → 4)."""
    spec = json.loads((_FIX / name / "spec.json").read_text())
    builds = _gate_build_trace(spec, monkeypatch)
    dupes = [sig for sig in set(builds) if builds.count(sig) > 1]
    assert not dupes, (
        f"{name}: the orient gate rebuilt {len(dupes)} subset(s) it had already "
        f"scored ({dupes}) — the SR-1062 carry-forward regressed. "
        f"Full build trace: {builds}")


def test_orient_gate_build_count_is_the_carry_forward_shape():
    """The count itself, as a ratchet on the fixture whose drop loop runs twice.

    ``dual_ic_star_ground``'s proposal is 2 caps, rejected, and the loop runs
    to exhaustion. Pre-SR-1062 that cost ``2 + k + k(k+1)/2`` = 7 builds
    (baseline, full, then per iteration one subset re-score plus one trial per
    remaining ref); carrying the builds forward makes it ``1 + k(k+1)/2`` = 4.
    A regression in any of the three carries shows up here as a bigger
    number."""
    spec = json.loads((_FIX / "dual_ic_star_ground" / "spec.json").read_text())
    from kicad_mcp.authoring.sch_gd import build_memo, glue

    # SR-1062: a COLD count — an earlier plain build of this spec in the same
    # process would serve the baseline from build_memo and make it 3.
    build_memo.clear()
    orig = glue._run_once
    n = {"c": 0}

    def counted(spec_, **kw):
        n["c"] += 1
        return orig(spec_, **kw)

    glue._run_once = counted
    try:
        glue._run_once(spec, connection_aware_orient=True)
    finally:
        glue._run_once = orig
    builds = n["c"] - 1          # the outer dispatching call builds nothing
    assert builds == 4, f"expected 4 gate builds (was 7 pre-SR-1062), got {builds}"


# ---------------------------------------------------------------------------
# SR-2291 — the drop is ranked ONCE, then walked: one build per drop
# ---------------------------------------------------------------------------

def test_orient_gate_ranks_once_then_drops_in_order(monkeypatch):
    """SR-2291: a k-cap proposal that needs two drops costs ``2 + k + 1`` builds,
    not the re-ranking loop's ``2 + k + (k-1)``.

    A synthetic gate with every heavy collaborator stubbed. The metric is lethal
    count = 2 + the sum of each re-oriented cap's weight; area grows with the
    subset, so a subset only passes on a STRICT lethal win. C1 helps (-3), C2
    and C3 hurt (+2 each), C4 hurts a little (+1). Full = 4 (rejected). The
    single removals rank C2, C3 (tie, proposal order), then C4; C1's removal
    makes things worse and is never dropped. Dropping C2 gives 2 (= base, more
    area → rejected); dropping C3 as well gives 0 → accepted. The old loop
    picked the same subset but paid 3 more builds re-ranking {C1, C3, C4}."""
    from types import SimpleNamespace

    from kicad_mcp.authoring.sch_gd import glue
    from kicad_mcp.authoring.sch_gd.layer1_geometry import orient

    weight = {"C1": -3, "C2": 2, "C3": 2, "C4": 1}
    parts = {r: SimpleNamespace(role="decoupling") for r in weight}
    built: list = []

    def fake_run_once(spec_, **kw):
        ov = dict(kw.get("_orient_overrides") or {})
        built.append(tuple(sorted(ov)))
        return SimpleNamespace(parts=parts, catalog=None,
                               coupled_decaps=frozenset(), ov=ov)

    def fake_metrics(res, circuit):
        lethal = 2 + sum(weight[r] for r in res.ov)
        return ((lethal, 0, 0, 0), 0, 0, float(len(res.ov)), 0)

    monkeypatch.setattr(glue, "parse_spec",
                        lambda spec, strict=False: SimpleNamespace(nets={}))
    monkeypatch.setattr(glue, "_run_once", fake_run_once)
    monkeypatch.setattr(glue, "_orient_metrics", fake_metrics)
    monkeypatch.setattr(glue, "_decoupler_outward_axes", lambda *a: {})
    monkeypatch.setattr(glue, "_cap_supply_pads", lambda *a: {})
    monkeypatch.setattr(orient, "choose_orientations",
                        lambda *a, **k: dict.fromkeys(weight, 90))

    res = glue._gate_connection_aware_orient({}, {}, diag=None)

    assert sorted(res.ov) == ["C1", "C4"]
    assert built == [
        (),                                   # base
        ("C1", "C2", "C3", "C4"),             # full
        ("C2", "C3", "C4"), ("C1", "C3", "C4"),
        ("C1", "C2", "C4"), ("C1", "C2", "C3"),   # one ranking pass
        ("C1", "C4"),                         # the second drop: one build
    ], built
