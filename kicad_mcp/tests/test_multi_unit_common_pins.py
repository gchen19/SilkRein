"""SR-1042 — unit-0 COMMON pins are bonded on EVERY placed unit, not just one.

A multi-unit symbol may declare pins outside any gate unit (unit 0) — a quad
buffer's VCC/GND on pins 14/7. KiCad DRAWS such a pin on every placed unit, so
a sheet that labels only one rendering leaves the others floating: each becomes
its own ``unconnected-(U2D-VCC-Pad14)`` net and KiCad reports
``different_unit_net``. Partition equivalence is blind to it (those auto-nets
carry one node, so they never form a >=2-node partition), which is why the
pic_programmer demo read 34/34 netlist-correct while carrying 6 ERC errors on
BOTH engines.

Two contracts are locked here, and the SPLIT between them is the fix:

* ``_expand_multi_unit_instances`` keeps binding a unit-0 pin to the LOWEST
  placed alias. Its output feeds the PLACER, and a unit-0 pin is one physical
  pin drawn N times — telling the spring model that VCC pulls on all four gate
  bodies re-arranged the sheet and FUSED three nets (measured: legacy
  pic_programmer 34/34 → 31/34 partitions, 1 extra).
* ``bond_common_pin_renderings`` fans it out to every alias, and each engine
  calls it AFTER placement, before any wire/label decision.

The end-to-end ERC number is gated by ``test_demo_regen_canary.py`` (the
``erc_error_count`` baseline cell).
"""
from __future__ import annotations

from typing import ClassVar

import pytest

from kicad_mcp.authoring.pcb_writer import parse_spec
from kicad_mcp.authoring.sch.multi_unit_instances import (
    _expand_multi_unit_instances,
    bond_common_pin_renderings,
)


class _Catalog:
    """Minimal stand-in: both functions consult only ``pin_unit``.

    Pins 1/2 belong to unit 1, 3/4 to unit 2, and 14/7 are unit-0 commons.
    """

    _UNITS: ClassVar[dict[str, int]] = {
        "1": 1, "2": 1, "3": 2, "4": 2, "14": 0, "7": 0}

    def pin_unit(self, lib_id: str, pad: str) -> int:
        return self._UNITS[pad]


def _spec(units=(1, 2)):
    return {
        "parts": [
            {"ref": "U1", "value": "74LS125", "footprint": "SOIC-8",
             "symbol": "test:QUAD", "unit": u} for u in units
        ] + [{"ref": "R1", "value": "10k", "footprint": "R_0603_1608Metric"}],
        "nets": [
            {"name": "VCC", "nodes": [["U1", "14"], ["R1", "1"]]},
            {"name": "GND", "nodes": [["U1", "7"]]},
            {"name": "SIG", "nodes": [["U1", "1"], ["U1", "3"], ["R1", "2"]]},
        ],
    }


def _nodes(circuit, name):
    return next(n.nodes for n in circuit.nets if n.name == name)


def _expanded(units=(1, 2)):
    return _expand_multi_unit_instances(parse_spec(_spec(units), strict=False),
                                        _Catalog())


# --- the placement-facing contract: unchanged, lowest-unit binding -----------


def test_expansion_still_binds_a_common_pin_to_the_lowest_alias():
    """The placer's view. Fanning out HERE re-arranges the sheet and merges
    nets — SR-1042 measured 34/34 → 31/34 partitions on legacy pic_programmer."""
    circuit, alias_to_real = _expanded()
    assert alias_to_real == {"U1#u1": "U1", "U1#u2": "U1"}
    assert _nodes(circuit, "VCC") == [("U1#u1", "14"), ("R1", "1")]
    assert _nodes(circuit, "GND") == [("U1#u1", "7")]
    # A real-unit pin goes to ITS unit's alias, common or not.
    assert _nodes(circuit, "SIG") == [("U1#u1", "1"), ("U1#u2", "3"),
                                      ("R1", "2")]


# --- the emission-facing contract: one node per rendering -------------------


def test_bond_fans_a_common_pin_to_every_placed_alias():
    circuit, alias_to_real = _expanded()
    bonded = bond_common_pin_renderings(circuit, _Catalog(), alias_to_real)
    assert _nodes(bonded, "VCC") == [("U1#u1", "14"), ("U1#u2", "14"),
                                     ("R1", "1")]
    assert _nodes(bonded, "GND") == [("U1#u1", "7"), ("U1#u2", "7")]
    # Real-unit pins are untouched — only unit-0 commons are drawn N times.
    assert _nodes(bonded, "SIG") == _nodes(circuit, "SIG")


def test_bond_covers_every_placed_unit_of_a_wider_group():
    circuit, alias_to_real = _expanded(units=(1, 2, 3, 4))
    bonded = bond_common_pin_renderings(circuit, _Catalog(), alias_to_real)
    assert _nodes(bonded, "VCC") == [
        ("U1#u1", "14"), ("U1#u2", "14"), ("U1#u3", "14"), ("U1#u4", "14"),
        ("R1", "1"),
    ]


def test_bond_does_not_duplicate_an_already_listed_rendering():
    """A spec that lists the same common pin twice must not multiply it."""
    spec = _spec()
    spec["nets"][0]["nodes"] = [["U1", "14"], ["U1", "14"], ["R1", "1"]]
    circuit, alias_to_real = _expand_multi_unit_instances(
        parse_spec(spec, strict=False), _Catalog())
    bonded = bond_common_pin_renderings(circuit, _Catalog(), alias_to_real)
    assert _nodes(bonded, "VCC") == [("U1#u1", "14"), ("U1#u2", "14"),
                                     ("R1", "1")]


# --- the corpus no-op contract ----------------------------------------------


def test_bond_is_identity_without_a_multi_unit_group():
    """~100 corpus fixtures have no SR-229 group; they must come back as the
    SAME object so every emission below stays byte-identical."""
    circuit = parse_spec({"parts": [
        {"ref": "R1", "value": "10k", "footprint": "R_0603_1608Metric"},
        {"ref": "R2", "value": "10k", "footprint": "R_0603_1608Metric"},
    ], "nets": [{"name": "N", "nodes": [["R1", "1"], ["R2", "2"]]}]},
        strict=False)
    assert bond_common_pin_renderings(circuit, _Catalog(), {}) is circuit


def test_bond_is_identity_when_the_symbol_has_no_common_pins():
    """ecc83's control case: its shared pins are REAL unit-3 pins, so the pass
    finds nothing to fan and returns the circuit untouched."""

    class _NoCommons(_Catalog):
        _UNITS: ClassVar[dict[str, int]] = {
            "1": 1, "2": 1, "3": 2, "4": 2, "14": 1, "7": 2}

    circuit, alias_to_real = _expand_multi_unit_instances(
        parse_spec(_spec(), strict=False), _NoCommons())
    assert bond_common_pin_renderings(
        circuit, _NoCommons(), alias_to_real) is circuit


@pytest.mark.parametrize("engine", ["sch_gd"])   # legacy removed, SR-1732
def test_both_engines_run_the_bonding_pass(engine):
    """The defect was ENGINE-AGNOSTIC (both share the expansion), so both
    call sites must exist — a silent drop of either re-opens SR-1042."""
    import inspect

    if engine == "legacy":
        from kicad_mcp.authoring.sch import legacy_emit as mod
        src = inspect.getsource(mod.build_sch)
        assert "bond_common_pin_renderings(" in src, (
            f"{engine}: the SR-1042 common-pin bonding pass is gone")
        return
    # SR-1669: _run_once is a driver over ``_stage_*`` functions in glue_stages_* siblings, so
    # the call site lives in a stage. Find it, and prove the driver still REACHES it through
    # its stage calls — reading _run_once's own source alone would miss the call, and reading
    # only the stage would miss a dropped stage call.
    import ast
    import importlib
    import pkgutil

    from kicad_mcp.authoring.sch_gd import __path__ as pkg_path
    from kicad_mcp.authoring.sch_gd import glue
    mods = [glue] + [importlib.import_module(f"kicad_mcp.authoring.sch_gd.{m.name}")
                     for m in pkgutil.iter_modules(pkg_path) if m.name.startswith("glue_stages_")]
    calls: dict[str, set[str]] = {}
    for stage_mod in mods:
        for node in ast.parse(inspect.getsource(stage_mod)).body:
            if isinstance(node, ast.FunctionDef):
                calls[node.name] = {c.func.id for c in ast.walk(node) if isinstance(c, ast.Call)
                                    and isinstance(c.func, ast.Name)}
    reached, todo = set(), ["_run_once"]
    while todo:
        name = todo.pop()
        if name in reached or name not in calls:
            continue
        reached.add(name)
        todo += [c for c in calls[name] if c.startswith("_stage_")]
    callers = {n for n in reached if "bond_common_pin_renderings" in calls[n]}
    assert callers, f"{engine}: the SR-1042 common-pin bonding pass is gone"
