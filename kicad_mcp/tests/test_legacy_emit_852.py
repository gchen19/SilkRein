"""What a build writes has not moved with the new name rules of the checks (#852, #853).

``fixtures/legacy_emit_852/main.json`` is :func:`snapshot`, recorded on main at a749cbc6,
before the two issues: the net class of each net, the pairs of a class and the pour nets of
every spec under ``tests/datasets``, the net names a rule-drawn sheet writes for the board,
and the pin pairs of a generated symbol. It moves only when the owner decides that the
emitters follow the checks (``silkrein.core.legacy_emit``).
"""
from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

import pytest
from silkrein.core.authoring.diff_pair_coupling import note_pairs
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.symbols.banking import diff_pair_key

import kicad_mcp  # noqa: F401
from tests.util.product_tree import product_files

HERE = Path(__file__).parent
PACKAGES = HERE.parents[1] / "packages"
RECORD = HERE / "fixtures" / "legacy_emit_852" / "main.json"

PINS = ["RXD_P", "RXD_N", "D+", "D-", "VREF+", "VREF-", "EN_N", "DP", "DM", "DN", "TXP", "TXN",
        "CANH", "CANL", "A", "B", "RS485_A", "VIN", "PA0/USB_DP", "CLK_POS"]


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
    out: dict = {"specs": {}, "pins": {p: diff_pair_key(p) for p in PINS}, "sheets": {}}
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
    assert was["sheets"]["can_transceiver"] == []
    assert "USB_DN" not in was["specs"]["bbox/pin_text_all_pin_types.spec.json"]["classes"]


#: Files of the emit side that may ask a check, and what for.
_JUDGES = {"route/autorouter/pair_notice.py"}      # reports how a pair came out of a route


@pytest.mark.parametrize("package", ["layout", "authoring", "schematic", "parts", "route"])
def test_an_emitter_does_not_read_names_by_the_rules_of_the_checks(package):
    """``annotate``, ``classify_net`` and the pair recogniser have a frozen twin for
    everything that writes; a new import of the live one here moves emitted files."""
    live = re.compile(
        r"^\s*(?:from [\w.]*analysis\.(?:annotate|rail_names|net_kinds|diff_pairs) import"
        r"(?! legacy_emit_)"
        r"|from [\w.]*(?:length_match|diff_pair_coupling) import"
        r"[^#]*?\b(?:find_diff_pairs|(?<!legacy_emit_)class_pairs)\b)", re.MULTILINE)
    root = PACKAGES / f"silkrein-{package}" / "src" / "silkrein"
    found = {p.relative_to(root).as_posix(): m.group().strip()
             for p in sorted(product_files().values())
             if root in p.parents and (m := live.search(p.read_text()))}
    assert {k: v for k, v in found.items() if k not in _JUDGES} == {}
