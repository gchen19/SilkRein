"""A build whose spec has an error does not end with exit code 0 (#854), and a rule of
``command/tool_rules.py`` reads a field its tool really returns.

The rule for ``build_project`` named ``spec_check.counts.error``. Every word of it is written
somewhere in the packages, which is all the older test asks, and no result has it: the count
is ``spec_check.counts.by_severity.error``. Here each path is looked up in real results: the
recorded ones of the tool replay (#903) and one build made here.

What this cannot see: a tool with a rule that is in neither (80 of them on 2026-12-29), and
a path in :data:`NOT_IN_THE_RECORD`, whose field is there only for some inputs. A new tool or
condition of those kinds is checked by reading its code.
"""
from __future__ import annotations

import json
import shutil

import pytest

import kicad_mcp  # noqa: F401
from tests._spec_faults_854 import FAULTS, put, sensor
from tests.test_command_line_875 import silkrein
from tests.test_command_line_tool_rules_875 import _paths
from tests.util import tool_replay

pytestmark = pytest.mark.skipif(shutil.which("kicad-cli") is None, reason="needs kicad-cli")

_OPEN_PIN = FAULTS["structure.supply_pin_unwired"][0]


@pytest.mark.parametrize(("spec", "flags", "code", "said"), [
    (sensor(), (), 0, "DONE"),
    (sensor(put("R1", value="banana")), (), 0, "DONE"),
    (FAULTS["netplan.rail_without_source"][0], (), 1, "FINDINGS: spec check"),
    (_OPEN_PIN, ("--no-strict_supply_pins",), 1, "FINDINGS: spec check"),
    (_OPEN_PIN, ("--no-strict_net_merge",), 2, "supply_pin_unwired"),
    (_OPEN_PIN, (), 2, "supply_pin_unwired"),
], ids=["clean", "warnings only", "error", "refusal off", "another refusal off", "refused"])
def test_the_exit_code_of_a_build(tmp_path, spec, flags, code, said):
    (tmp_path / "spec.json").write_text(json.dumps(spec))
    out = silkrein("build_project", f"@{tmp_path / 'spec.json'}", tmp_path / "out", *flags)
    first = out.stdout.splitlines()[0]
    assert out.returncode == code and said in first, out.stdout[:600] + out.stderr[-600:]


# --- the rules against real results ---------------------------------------------------------

#: ``(tool, path)`` -> when the result has the field. Each was found in the code that writes it.
NOT_IN_THE_RECORD = {
    ("audit_assembly_marks", "findings[].status"): "a mark was found wrong",
    ("copper_balance_report", "fills.reason"): "the zones were not refilled",
    ("dft_coverage", "warnings[].rule"): "a net of must_cover is not on the board",
    ("check_pin_voltage_tolerance_tool", "datasheet_pins"): "pin_limits_dir is given",
    ("check_pin_voltage_tolerance_tool", "datasheet_warnings"): "pin_limits_dir is given",
    ("check_voltage_mismatch_tool", "datasheet_pins"): "pin_limits_dir is given",
    ("check_voltage_mismatch_tool", "datasheet_warnings"): "pin_limits_dir is given",
    ("design_review", "rail_voltages.unmatched"): "rail_voltages are given",
    ("synthesize_filter", "opamp_check.unknown_keys"): "an active filter with an op-amp",
    ("build_project", "antenna.rules_ok"): "the spec has an antenna",
    ("build_project", "placement.pcb_pose_overridden"): "the placer did not keep a pose",
    ("build_project", "fiducials.pattern.shape"): "fiducials are placed",
    ("build_project", "draw.entries[].decision"): "the spec has a draw block",
    ("build_project", "spec_check.waivers"): "a part says why it is in no net (#1301)",
}


@pytest.fixture(scope="module")
def real(tmp_path_factory) -> dict[str, set[str]]:
    """``{tool: the field paths of its real results}``."""
    from kicad_mcp.server import build_project
    fields: dict[str, set[str]] = {}
    for board, calls in tool_replay.CALLS.items():
        recorded = json.loads(tool_replay.golden(board).read_text(encoding="utf-8"))
        for call, tool, _args in calls:
            if recorded[call]["outcome"] == "ok":
                fields.setdefault(tool, set()).update(recorded[call]["fields"])
    built = build_project(FAULTS["netplan.rail_without_source"][0],
                          str(tmp_path_factory.mktemp("b")), project_name="p")
    fields["build_project"] = set(tool_replay.digest(built)["fields"])
    return fields


def _absent(real) -> set[tuple[str, str]]:
    return {(tool, path) for tool, path in _paths()
            if tool in real and path and f".{path}" not in real[tool]}


def test_a_rule_reads_a_field_of_a_real_result(real):
    assert _absent(real) - set(NOT_IN_THE_RECORD) == set()


def test_no_excuse_is_kept_that_is_not_needed(real):
    assert set(NOT_IN_THE_RECORD) <= _absent(real)


def test_it_would_have_caught_the_field_no_result_has(real):
    assert ".spec_check.counts.error" not in real["build_project"]
    assert ".spec_check.counts.by_severity.error" in real["build_project"]
