"""What a build writes reads rail names by the same rules as the checks (#853).

Until the owner's decision of 2027-01-01 the emitters kept a frozen copy of the older rules, under
which ``3V3_EN`` was a power net, ``VSS`` no ground and ``P3V3`` a signal.

``fixtures/legacy_emit_853/main.json`` is :func:`snapshot`: the net class of each net, the pairs
of a class, the pour nets and the power flow of every spec under ``tests/datasets``, the net
names a rule-drawn sheet writes for the board, and the order of a generated symbol's pins. It was
recorded on main at 6c20cfcc, again with that decision, which moved four specs and no sheet, and
with #1337, after which ``VFB1`` and a ``VCC_SENSE`` net are no supplies (two specs).
Re-record it when the rules of ``rail_names`` or the pairs of #852 move on purpose:
``python -c "import kicad_mcp; from tests.test_legacy_emit_853 import record; record()"`` from
``kicad_mcp/``, and read the diff.
"""
from __future__ import annotations

import json
import re
import warnings
from pathlib import Path

from silkrein.analysis.analysis.annotate import classify_net
from silkrein.core.authoring.diff_pair_coupling import note_pairs
from silkrein.parts.authoring.pcb.spec_parse import parse_spec
from silkrein.parts.symbols.banking import lay_out_banked
from silkrein.parts.symbols.layout import PinSpec

import kicad_mcp  # noqa: F401
from tests.util.product_tree import product_files

HERE = Path(__file__).parent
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


def test_what_a_build_writes_is_what_was_recorded():
    was, now = json.loads(RECORD.read_text()), snapshot()
    assert now["pins"] == was["pins"]
    assert now["sheets"] == was["sheets"]
    for name, spec in was["specs"].items():
        assert now["specs"][name] == spec, name
    judged = [s for s in was["specs"].values() if isinstance(s, dict)]
    assert len(judged) > 100 and len(was["sheets"]) > 25
    # names the two rules read differently, so the record can tell which one was used
    classes = {k: v["classes"] for k, v in was["specs"].items() if isinstance(v, dict)}
    assert classes["hand_authored_references/tps59124/spec.json"]["PGND1"] == "Ground"
    assert classes["body_style_1785/spec.json"]["P1V8"] == "Power"


NAMES = ["GND", "VSS", "0V", "PGND1", "+3V3", "VDD33", "P3V3", "3V3_EN", "VBUS_DET", "VSYNC"]


def _named_circuit():
    return parse_spec({
        "parts": [{"ref": f"R{i}", "value": "1k", "footprint": "0603"} for i in (1, 2)],
        "nets": [{"name": n, "nodes": [["R1", str(i)], ["R2", str(i)]]}
                 for i, n in enumerate(NAMES, 1)]}, strict=False)


def test_each_emitter_reads_a_name_as_the_checks_do():
    from silkrein.analysis.authoring.circuit_to_netgraph import derive_circuit_layout_rules
    from silkrein.layout.authoring.pcb.placer_function_groups import is_rail
    from silkrein.layout.authoring.pcb.power_flow import classify_rail_role
    from silkrein.layout.authoring.pcb.zones import _pour_nets
    circuit = _named_circuit()
    said = {n: classify_net(n) for n in NAMES}
    assert [n for n in NAMES if said[n] == "ground"] == NAMES[:4]
    assert [n for n in NAMES if said[n] == "power"] == NAMES[4:7]
    ground, power = _pour_nets(circuit)
    assert sorted(ground) == sorted(NAMES[:4]) and sorted(power) == sorted(NAMES[4:7])
    classes = {a.pattern: a.netclass for a in derive_circuit_layout_rules(circuit).assignments}
    assert {n: classes.get(n) for n in NAMES} == {
        **dict.fromkeys(NAMES[:4], "Ground"), **dict.fromkeys(NAMES[4:7], "Power"),
        **dict.fromkeys(NAMES[7:], None)}
    assert [n for n in NAMES if is_rail(n)] == NAMES[:7]
    # a signal about a rail is no end of the power flow either
    assert [classify_rail_role(n) for n in ("VBUS", "VBUS_DET", "+3V3", "3V3_EN")] == [
        "source", "other", "sink", "other"]


def test_there_is_one_set_of_rules():
    """No second reading of a rail's name comes back for the files a build writes."""
    frozen = re.compile(r"legacy_emit_(?:annotate|classify_net|rail_voltage)")
    assert [n for n, p in product_files().items() if frozen.search(p.read_text())] == []


def _as_recorded(record: dict) -> str:
    """One line for the classes of a spec and one for the rest, so that a diff can be read."""
    text = json.dumps(record, sort_keys=True, separators=(",", ":"))
    text = re.sub(r',(?="(?:flow|specs)":)', ",\n", text)
    return re.sub(r'(?<=[\]}]),(?="[^"]+":(?:\{"classes"|"not a spec))', ",\n", text)


def record() -> None:
    RECORD.write_text(_as_recorded(snapshot()) + "\n")
