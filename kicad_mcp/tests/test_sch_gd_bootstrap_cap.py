"""Detect/emit + no-false-trigger + forced-pose ledger for bootstrap_cap (SR-404).

The bootstrap_cap Primitive recognizes a buck regulator's high-side gate-drive
boot capacitor — a cap spanning a ``BST``/``BOOT``-named net and the switch node
— and poses it tight against the BST pin. These tests assert it (1) fires on
every corpus instance with the measured multiplicity, (2) claims only the boot
net (never the switch node, never GND), (3) does NOT false-trigger anywhere else
in the corpus, and (4) is reached by the forced lever and by nothing else.

It was a selector-gated lever (rank 15) until SR-2842 retired it from the registry:
it repositions a part inside an already-solved layout, and no fold ever accepted
it. LEDGER below is what the FORCED pose measures.

Two things this motif is deliberately built around, both measured (see the
module docstring of ``layer2_templates/bootstrap_cap.py``):

* every switching-regulator fixture has ``_lib_symbols == {}``, so parts have
  ``symbol is None`` and the ``Device:C`` allow-list idiom cannot classify them —
  hence the ref-prefix + net-degree fallback, asserted here;
* ``mcu_quad_decoupling`` carries a ``BOOT0`` net that is an MCU boot-STRAP
  (a resistor to a rail), which a naive ``BOOT|BST`` regex fires on. It is the
  headline negative case.
"""
from __future__ import annotations

import json
import math
import re

import pytest

from kicad_mcp.authoring.sch_gd.verification import golden
from tests import _lever_ledger as L
from tests._tps56a37_assets import tps56a37_symbol  # noqa: F401  (autouse)

# Every corpus instance, measured: 16 matches across 10 fixtures.
EXPECTED: dict[str, list[tuple[str, str, str]]] = {
    "lmr33630":  [("BOOT", "SW", "C3")],
    "lt8640":    [("BST", "SW", "C4")],
    "lt8640s":   [("BST", "SW", "C5")],
    "tps61088":  [("BOOT", "SW", "C4")],
    "tps546c23": [("BOOT", "SW", "C5")],
    # TPS546C25 names its switch node PHASE — a naive `PH` stem misses it.
    "tps546c25": [("BOOT", "PHASE", "C12")],
    "tps56a37":  [("BOOT", "SW", "C5")],
    "tps59124":  [("VBST1", "LL1", "C5"), ("VBST2", "LL2", "C6")],
    "tps65263":  [("BST1", "LX1", "C8"), ("BST2", "LX2", "C9"),
                  ("BST3", "LX3", "C10")],
    "adp5052":   [("BST1", "SW1", "C3"), ("BST2", "SW2", "C7"),
                  ("BST3", "SW3", "C10"), ("BST4", "SW4", "C13")],
}

# Carrier fixtures cheap enough to emit + score for the handled_nets contract.
LEX_FIXTURES = ["lmr33630", "lt8640", "tps61088"]


def _prim():
    from kicad_mcp.authoring.sch_gd.layer2_templates.bootstrap_cap import (
        BootstrapCapPrimitive)
    return BootstrapCapPrimitive()


def _spec_ctx(fixture: str):
    """A spec-only TemplateContext. The recognizer reads connectivity + symbols
    only, so it needs no placement — this keeps the detect tests in the fast
    tier instead of cold-building every buck fixture."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext

    spec = golden.load_spec(fixture)
    circuit = parse_spec(spec, strict=False)
    parts = {p.ref: p for p in circuit.parts}
    return TemplateContext(
        circuit=circuit, catalog=None, part_at=parts,
        pin_world=lambda r, p: None,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_bootstrap_cap=True,      # opt-in / selector-gated (see module docstring)
    )


def _placed_ctx(fixture: str):
    """Post-placement ctx (mirrors glue.py) — needed by the emit tests."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    from kicad_mcp.authoring.sch_gd.verification.emit_cache import cached_run_once
    from kicad_mcp.authoring.sch_gd.layer2_templates.primitive import TemplateContext
    from kicad_mcp.authoring.sch.geometry import pin_world_position

    spec = golden.load_spec(fixture)
    res = cached_run_once(spec, None)
    parts, catalog = res.parts, res.catalog

    def pin_world(ref, pad):
        p = parts.get(ref)
        if p is None:
            return None
        try:
            return pin_world_position(p, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=parse_spec(spec, strict=False), catalog=catalog, part_at=parts,
        pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        use_bootstrap_cap=True,
    )


@pytest.mark.parametrize("fx", sorted(EXPECTED))
def test_detect_fires_on_every_corpus_instance(fx):
    """Exact multiplicity + (boot_net, sw_net, cap_ref) per instance."""
    got = sorted((m.meta["boot_net"], m.meta["sw_net"], m.meta["c_ref"])
                 for m in _prim().detect(_spec_ctx(fx)))
    assert got == sorted(EXPECTED[fx]), f"{fx}: boot-cap instances drifted"


def test_regulator_fixtures_really_have_no_symbols():
    """Guards the premise of the ref-prefix fallback. If the corpus ever grows
    real `_lib_symbols` for the buck fixtures, the allow-list branch takes over
    and this motif must be re-measured rather than silently changing class."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circuit = parse_spec(golden.load_spec("lmr33630"), strict=False)
    assert all(p.symbol is None for p in circuit.parts), (
        "lmr33630 grew lib symbols — re-check bootstrap_cap's classifier")


def test_no_false_trigger_anywhere_in_the_corpus():
    """The strongest available FP bar: every non-carrier fixture must be silent."""
    prim = _prim()
    offenders: dict[str, list] = {}
    for d in sorted(golden.CORPUS.iterdir()):
        if not d.is_dir() or not (d / "spec.json").exists() or d.name in EXPECTED:
            continue
        ms = prim.detect(_spec_ctx(d.name))
        if ms:
            offenders[d.name] = [m.meta["boot_net"] for m in ms]
    assert offenders == {}, f"bootstrap_cap false-triggered: {offenders}"


def test_boot_strap_net_is_not_a_boot_cap():
    """`mcu_quad_decoupling` has a BOOT0 net whose second member is a resistor to
    a rail — an MCU boot-STRAP, not a gate-drive boot cap. The naive BOOT|BST
    regex fires on it; requiring a spanning CAP onto a switch node rejects it."""
    from kicad_mcp.authoring.pcb_writer import parse_spec
    circuit = parse_spec(golden.load_spec("mcu_quad_decoupling"), strict=False)
    boot = [n for n in circuit.nets if n.name.upper().startswith("BOOT")]
    assert boot, "fixture no longer carries the BOOT0 near-miss net"
    assert _prim().detect(_spec_ctx("mcu_quad_decoupling")) == []


@pytest.mark.parametrize("fx", LEX_FIXTURES)
def test_emit_claims_only_the_boot_net_never_sw_or_gnd(fx):
    """The `handled_nets` contract. The switch node also carries the output
    inductor (Layer-1 routes it) and GND belongs to the power-symbol router —
    claiming either regresses ERC `power_pin_not_driven`."""
    prim, ctx = _prim(), _placed_ctx(fx)
    matches = prim.detect(ctx)
    assert matches
    for m in matches:
        local = prim.emit(m, ctx)
        assert local.handled_nets == frozenset({m.meta["boot_net"]}), (
            f"{fx}: claimed {set(local.handled_nets)}")
        assert m.meta["sw_net"] not in local.handled_nets
        assert "GND" not in local.handled_nets
        assert set(local.placed_parts) == {m.meta["c_ref"]}
        assert {w.net for w in local.wires} == {m.meta["boot_net"]}


# --- retired from the registry (SR-2842, owner's decision 2026-11-30) -------------
#
# No fold accepted the lever on any of its 10 carriers and no recorded combo
# carried it. Nothing automatic offers it now; the template and the forced path
# stay so it is easy to restore. To restore it, put the Lever, its trigger and
# its improvement (registry_levers.py), the `_has_bootstrap_cap` probe
# (detectors.py) and the verdict / fold rows of this file back from the commit
# that removed them, and re-measure: the rows were last read against the registry
# at main@faa6e8e03.

def test_no_automatic_path_offers_the_lever():
    """The registry's folds, its base sweep, the size-gated pass and the recorded
    combos: everything a selection can build a candidate from."""
    from kicad_mcp.authoring.sch_gd import registry, selection

    assert "bootstrap_cap" not in {lv.name for lv in registry.LEVERS}
    assert not any("bootstrap_cap" in c for c in selection._AUTO_LEVER_CANDIDATES)
    assert "bootstrap_cap" not in selection.ABOVE_GATE_LEVERS
    combos = sorted(golden.GOLDEN_DIR.glob("*.combo.json"))
    assert {f"{fx}.combo.json" for fx in EXPECTED} <= {p.name for p in combos}
    assert [p.name for p in combos
            if "bootstrap_cap" in json.loads(p.read_text())["combo"]] == []


@pytest.mark.slow
def test_a_real_selection_never_poses_the_cap(monkeypatch):
    """tps56a37 end to end (folds, floor rescue, SR-2035, legibility rescue, ship
    guard): the fixture whose folds built the pose on three seeds before SR-2842.
    Read at the recognizer, which every build runs, so a path that offered the
    lever under any name or from any list would show here."""
    from kicad_mcp.authoring.sch_gd import registry
    from kicad_mcp.authoring.sch_gd.layer2_templates.bootstrap_cap import (
        BootstrapCapPrimitive)

    registry._BUILD_CACHE.clear()          # a cached candidate is not re-built
    registry._REGISTRY_COMBO_CACHE.clear()
    asked: list[bool] = []
    real = BootstrapCapPrimitive.detect

    def recording(self, ctx):
        asked.append(bool(ctx.use_bootstrap_cap))
        return real(self, ctx)

    monkeypatch.setattr(BootstrapCapPrimitive, "detect", recording)
    combo = golden.select_combo("tps56a37")
    assert len(asked) > 10, "the selection built nothing — the recorder is dead"
    assert not any(asked)
    assert combo == L.shipped_combo("tps56a37")


def test_the_forced_lever_still_poses_the_cap(tmp_path):
    """The path the template is kept for: `sch_gd_levers={"bootstrap_cap": True}`
    pulls the boot cap in against the regulator, on the sheet that ships."""
    from kicad_mcp.authoring import build_project

    spec = golden.load_spec("lmr33630")
    ((_boot, _sw, cap),) = EXPECTED["lmr33630"]

    def offset(forced: bool):
        name = f"forced_{forced}".lower()
        res = build_project(spec, tmp_path, project_name=name, auto_split=False,
                            strict_footprints=False,
                            sch_gd_levers={"bootstrap_cap": forced})
        assert res["ok"]
        assert res["lever_selection"]["combo"] == {"bootstrap_cap": forced}
        text = (tmp_path / f"{name}.kicad_sch").read_text()
        at = {}
        for m in re.finditer(r'\(symbol\s*\(lib_id "[^"]*"\)\s*\(at (\S+) (\S+) ', text):
            ref = re.search(r'"Reference" "([^"]+)"', text[m.start():]).group(1)
            at[ref] = (float(m.group(1)), float(m.group(2)))
        return math.dist(at[cap], at["U1"])

    assert offset(True) < offset(False)      # 12.5 mm against 24.3 mm when written


# The forced lever's ledger: what the pose does to each carrier, in two lenses
# (`tests/_lever_ledger.py` defines them), (lethal, HARD) `{}` -> `{bootstrap_cap}`:
#
#   selector   `selection._build_candidate(...)[3]`, the frame the registry judged
#              the lever in. A pair only: the registry has no lever to judge it.
#   eyeball    `corpus_render.diagnose` on the `golden.SERIALIZE_KW` emit, every
#              eyeball reporter ON.
#
# The pose REPOSITIONS a part inside an already-solved layout, so its effect is
# global rather than local (on lt8640 it moves defects at GND glyphs and U1.12's
# pin stub, nowhere near the cap). A red row means a scorer, a reporter or an emit
# actor moved what the FORCED build looks like; nothing ships it. Read both arms
# per kind before re-recording. SR-2842 carried the numbers over unchanged from the
# rows SR-2873 recorded at main 9090066f (per-kind reads in `git log -p`), except
# lmr33630 eyeball {bootstrap_cap} (0,7) -> (1,8): already red on main, bisected to
# 19c84f0b (SR-2845, the refine keeps a decoupler's body out of a glyph's stub tier).
# The pose now leaves a GND glyph on a cap body (`power_glyph_on_body`, LETHAL), and
# adds a `wire_through_own_power_body` and a `label_over_annotation` HARD for one
# fewer `label_struck_by_own_wire`.
LEDGER = {
    #             selector {} -> {lever}  eyeball {} -> {lever}
    # SR-3383 (`wire_through_lead`, a wire across a small part's lead, priced
    # HARD) moved nine eyeball rows, every one by that kind alone and none in
    # the selector frame (the lens prices it; the selector's ruler does not).
    # HARD added, {} / {bootstrap_cap}: adp5052 0/2, lmr33630 2/2, lt8640 1/2,
    # lt8640s 1/1, tps546c23 0/2, tps546c25 3/3, tps56a37 0/1, tps59124 0/1,
    # tps65263 0/1.
    # #662: #559's reporters moved adp5052 and tps59124 in the eyeball lens; the
    # emitted sheets are the same, UUIDs aside. HARD added, {} / {bootstrap_cap}:
    # adp5052 1 `lead_through_label` / 3 `label_inside_body` (three grazes, now that
    # label text has the width KiCad draws); tps59124 2/3 `lead_through_label`.
    # #914 (a label laid level reads to its free side): adp5052's selector `on`
    # (0,7) -> (0,6), one `label_over_annotation`: `VOUT5` off a resistor's value.
    "adp5052":   (((0, 0), (0, 6)), ((0, 14), (0, 20))),
    "lmr33630":  (((0, 4), (0, 0)), ((0, 8),  (1, 10))),
    "lt8640":    (((0, 2), (0, 1)), ((0, 12), (1, 12))),
    "lt8640s":   (((0, 0), (0, 3)), ((0, 10), (0, 11))),
    # #129 (`annotation_over_annotation` SOFT -> HARD in every lens) moved three
    # eyeball rows by that kind alone, none in the selector frame. HARD added,
    # {} / {bootstrap_cap}: tps546c23 2/2, tps546c25 1/1, tps59124 1/1.
    "tps546c23": (((0, 0), (0, 3)), ((1, 21), (1, 21))),
    "tps546c25": (((1, 2), (1, 2)), ((1, 23), (2, 24))),
    # SR-3535 (``same_ink.COUNT_ON_DRAWN_LINE`` on): tps56a37's forced pose drops
    # its `inter_net_wire_crossing`, selector `on` (1,1) -> (0,1). tps59124's
    # eyeball `on` (0,23) -> (0,25): two more `label_on_connector_strip` and two
    # more `label_struck_by_own_wire`, its `split_wire_crossing` and
    # `wire_detour` gone.
    # #942: re-measured on the symbol this repository makes; was (3,2) -> (0,1) and
    # (0,5) -> (1,6) on the vendor one. See the fb_divider ledger's row for why.
    # #914: eyeball (3,5) -> (3,4) and (3,6) -> (3,5), one `label_struck_by_own_wire` fewer.
    "tps56a37":  (((2, 0), (2, 0)), ((3, 4),  (3, 5))),
    "tps59124":  (((0, 0), (0, 2)), ((0, 22), (0, 30))),
    "tps61088":  (((0, 1), (0, 4)), ((0, 11), (0, 15))),
    "tps65263":  (((0, 1), (1, 1)), ((0, 26), (0, 26))),
}

# SR-2841 — lt8640: the eyeball lens is not the sheet that ships. Its
# `power_glyph_on_label` is on the raw `_run_once` emit the eyeball lens reads, but
# SR-2209's ship-step label flip turns the struck label away and the glyph is no
# longer on it. (lethal, HARD) of the sheets `{}` and a forced `{bootstrap_cap}`
# SHIP, as (selector ruler, ink lens), each (off, on): the pose ships LETHAL-free.
# SR-3383: ink lens (0,5) -> (0,6) and (0,2) -> (0,4), `wire_through_lead` 1 and 2.
SHIPPED = {
    "lt8640": (((0, 3), (0, 0)), ((0, 6), (0, 4))),
}


def test_ledger_covers_every_carrier():
    assert sorted(LEDGER) == sorted(EXPECTED)


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(LEDGER))
def test_forced_pose_in_the_selector_frame(fx):
    got = L.selector_lex(fx, "bootstrap_cap")
    assert got == LEDGER[fx][0], (
        f"{fx}: selector frame now reads {got}, recorded {LEDGER[fx][0]} — the "
        "forced build moved; read both arms per kind before re-recording")


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(LEDGER))
def test_forced_pose_in_the_eyeball_lens(fx):
    got = L.eyeball_lens(fx, "bootstrap_cap")
    assert got == LEDGER[fx][1], (
        f"{fx}: eyeball lens now reads {got}, recorded {LEDGER[fx][1]} — a "
        "reporter or a late emit actor moved; name the kind and re-record")


@pytest.mark.slow
@pytest.mark.parametrize("fx", sorted(SHIPPED))
def test_the_eyeball_lethal_is_not_on_the_shipped_sheet(fx):
    """SR-2841: the LETHAL the eyeball lens charges the forced pose is cleared by
    the ship step."""
    assert LEDGER[fx][1][1][0] > 0
    got = L.shipped_lens(fx, "bootstrap_cap")
    assert got == SHIPPED[fx]
    for off, on in got:
        assert on[0] == 0 and on < off
