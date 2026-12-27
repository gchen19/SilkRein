"""What a build writes has not moved with the new rail names of the checks (#853).

``fixtures/legacy_emit_853/main.json`` is :func:`snapshot`, recorded on main at 6c20cfcc, which
has the pair recogniser of #852 and not #853: the net class of each net, the pairs of a class,
the pour nets and the power flow of every spec under ``tests/datasets``, the net names a
rule-drawn sheet writes for the board, and the order of a generated symbol's pins. It moves
when #852's names do, and when the owner decides that the emitters follow the checks
(``silkrein.core.legacy_emit``).
"""
from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

import pytest
from silkrein.analysis.analysis.annotate import classify_net
from silkrein.core.authoring.diff_pair_coupling import note_pairs
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.symbols.banking import lay_out_banked
from silkrein.parts.symbols.layout import PinSpec

import kicad_mcp  # noqa: F401
from tests.util.product_tree import product_files

HERE = Path(__file__).parent
PACKAGES = HERE.parents[1] / "packages"
RECORD = HERE / "fixtures" / "legacy_emit_853" / "main.json"

PINS = ["RXD_P", "RXD_N", "D+", "D-", "VREF+", "VREF-", "EN_N", "DP", "DM", "DN", "TXP", "TXN",
        "CANH", "CANL", "A", "B", "RS485_A", "VIN", "PA0/USB_DP", "CLK_POS"]


def _drawn_pins() -> str:
    pins = [PinSpec(number=str(i), name=name, function="") for i, name in enumerate(PINS, 1)]
    return repr(lay_out_banked(pins)[0])


def _specs():
    for path in sorted((HERE / "datasets").rglob("*.json")):
        try:
            doc = json.loads(path.read_text())
        except ValueError:
            continue
        found = {"": doc, **(doc if isinstance(doc, dict) else {})}
        for key, spec in found.items():
            if isinstance(spec, dict) and {"nets", "parts"} <= spec.keys():
                yield f"{path.relative_to(HERE / 'datasets').as_posix()}#{key}".rstrip("#"), spec


def _of_spec(spec: dict) -> dict | str:
    try:
        return _emitted(spec)
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        return f"not a spec: {type(exc).__name__}"


def _emitted(spec: dict) -> dict:
    from silkrein.analysis.authoring.circuit_to_netgraph import derive_circuit_layout_rules
    from silkrein.layout.authoring.pcb.power_flow import power_flow
    from silkrein.layout.authoring.pcb.zones import _pour_nets
    circuit = parse_spec(spec, strict=False)
    record = {"netclass": "X"}
    note_pairs(record, [n.name for n in circuit.nets], None)
    return {"classes": {a.pattern: a.netclass
                        for a in derive_circuit_layout_rules(circuit).assignments},
            "pairs": record["pairs"], "pours": [list(p) for p in _pour_nets(circuit)],
            "flow": [list(power_flow(circuit).source_rails), list(power_flow(circuit).sink_rails)]}


def snapshot() -> dict:
    out: dict = {"specs": {}, "pins": _drawn_pins(), "sheets": {}}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        out["specs"] = {name: _of_spec(spec) for name, spec in _specs()}
    from silkrein.schematic.authoring.rule_layout.board_names import board_nets
    from silkrein.schematic.authoring.rule_layout.model import Model
    from silkrein.schematic.authoring.rule_layout.reading import Reading

    from tests._circuits_366 import CIRCUITS, circuit
    for name in CIRCUITS:
        spec = circuit(name)
        out["sheets"][name] = sorted(board_nets(Model(spec, Reading(spec))))
    return json.loads(json.dumps(out))


def test_what_a_build_writes_is_what_main_wrote():
    was, now = json.loads(RECORD.read_text()), snapshot()
    assert now["pins"] == was["pins"]
    assert now["sheets"] == was["sheets"]
    for name, spec in was["specs"].items():
        assert now["specs"][name] == spec, name
    judged = [s for s in was["specs"].values() if isinstance(s, dict)]
    assert len(judged) > 100 and len(was["sheets"]) > 25
    # the record holds names the checks read otherwise, so it can tell the two rules apart
    assert "PGND1" not in was["specs"]["hand_authored_references/tps59124/spec.json"]["classes"]
    assert classify_net("PGND1") == "ground"


@pytest.mark.parametrize("package", ["layout", "authoring", "schematic", "parts", "route"])
def test_an_emitter_does_not_read_names_by_the_rules_of_the_checks(package):
    """``annotate`` and ``classify_net`` have a frozen twin for everything that writes; a new
    import of the live one here moves emitted files."""
    live = re.compile(r"^\s*from [\w.]*analysis\.(?:annotate|rail_names|net_kinds) import"
                      r"(?! legacy_emit_)", re.MULTILINE)
    root = PACKAGES / f"silkrein-{package}" / "src" / "silkrein"
    found = {p.relative_to(root).as_posix(): m.group().strip()
             for p in sorted(product_files().values())
             if root in p.parents and (m := live.search(p.read_text()))}
    assert found == {}
