"""Performance baseline — detect silent slowdowns across the tool surface.

PHASES.md transverse-concerns section asks for a per-tool latency baseline
against solar_charger after Phase 3. This test runs each covered tool once,
compares its wall time against ``tests/data/perf_baseline.json``, and fails
if any tool exceeds ``max(floor_seconds, multiplier × baseline)``. Defaults
give generous headroom so CI noise doesn't turn the test red spuriously.

Regenerate the baseline when the slope is intentional::

    UPDATE_PERF_BASELINE=1 pytest tests/test_perf_baseline.py

That rewrites the JSON + emits ``design/perf_baseline.md`` from the observed
timings. Commit both.

Covered tools (all offline — no IPC / ngspice / Freerouting dependency):
  - ``verify`` (kicad-cli ERC + DRC)
  - ``describe_project`` (netlist XML parse)
  - ``NetGraph.from_describe + annotate`` (Phase 12a pipeline)
  - ``build_power_tree`` (Phase 13a)
  - ``build_enable_tree`` (Phase 13a)
  - ``check_voltage_mismatch`` (Phase 13b)
  - ``check_floating_control_pins`` (Phase 13b)
  - ``enhanced_erc_report`` — aggregates all Phase 12a / 13 checks
  - ``derive_layout_rules`` (Phase 12d)
  - ``diff_boards`` (Phase 3, offline S-expr)

Heavy / external tools (``export_fab_package``, ``autoroute``, ``simulate``)
are deliberately excluded — their latencies swing with external binaries and
they already have their own regression tests.
"""
from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Callable

import pytest


REPO = Path(__file__).resolve().parents[2]
PROJECT = REPO / "solar_charger" / "solar_charger.kicad_pro"
BASELINE_PATH = Path(__file__).parent / "data" / "perf_baseline.json"
REPORT_PATH = REPO / "design" / "perf_baseline.md"

FLOOR_SECONDS = 2.0   # absolute grace period below which we don't care
MULTIPLIER = 3.0      # allow 3× baseline before flagging
# A shared CI runner times this beside other tests' builds, so the same code
# reads 0.5-2.2 s there. KICAD_MCP_PERF_SLACK widens floor and multiplier
# alike for such a runner (hosted ci.yml sets 2); unset means 1, unchanged.
PERF_SLACK_ENV = "KICAD_MCP_PERF_SLACK"


def _measure(name: str, fn: Callable[[], object]) -> tuple[str, float, object]:
    """Run ``fn``, return ``(name, elapsed_s, result)``."""
    t0 = time.perf_counter()
    result = fn()
    return name, time.perf_counter() - t0, result


# Tool registry. Each entry builds a callable that runs against solar_charger.
# Kept as functions (not values) so import is cheap and we don't eagerly
# invoke anything at module import time.


def _register() -> list[tuple[str, Callable[[], object]]]:
    from kicad_mcp.analysis import (
        NetGraph, annotate, build_power_tree, build_enable_tree,
        check_floating_control_pins, check_voltage_mismatch,
        derive_layout_rules,
    )
    from kicad_mcp.cli import KiCadCli
    from kicad_mcp.queries import diff_boards
    from kicad_mcp.schematic import describe_project

    pcb = REPO / "solar_charger" / "solar_charger.kicad_pcb"
    sch = REPO / "solar_charger" / "solar_charger.kicad_sch"
    cli = KiCadCli()

    def _verify():
        return {"erc": cli.erc(sch).to_dict(), "drc": cli.drc(pcb).to_dict()}

    def _build_graph():
        # Used as a fixture by the per-pass tools — time it separately so
        # their baselines don't double-count the parse.
        g = NetGraph.from_describe(describe_project(PROJECT))
        annotate(g)
        return g

    # Cache the annotated graph so downstream tool measurements don't re-pay
    # the describe_project + annotate cost. Each reported latency then reflects
    # just the tool's own work.
    state: dict = {}

    def _graph():
        if "g" not in state:
            state["g"] = _build_graph()
        return state["g"]

    def _enhanced_erc():
        """Aggregates Phase 12a + 13 checks — useful top-level latency."""
        g = _graph()
        pt = build_power_tree(g)
        et = build_enable_tree(g, causality=pt["causality"])
        fl = check_floating_control_pins(g, enable_tree_result=et)
        vm = check_voltage_mismatch(g)
        return {"power": pt, "enable": et, "floating": fl, "voltage": vm}

    return [
        ("verify",                    _verify),
        ("describe_project",          lambda: describe_project(PROJECT)),
        ("netgraph_annotate",         _build_graph),
        ("build_power_tree",          lambda: build_power_tree(_graph())),
        ("build_enable_tree",
         lambda: build_enable_tree(_graph(), causality=build_power_tree(_graph())["causality"])),
        ("check_voltage_mismatch",    lambda: check_voltage_mismatch(_graph())),
        ("check_floating_control_pins",
         lambda: check_floating_control_pins(_graph())),
        ("enhanced_erc_report",       _enhanced_erc),
        ("derive_layout_rules",       lambda: derive_layout_rules(_graph())),
        ("diff_boards",
         lambda: diff_boards(str(pcb), str(pcb))),  # self-diff → empty result, times the parse
    ]


@pytest.fixture(scope="module")
def measurements() -> dict[str, float]:
    """Run the full tool set once; return ``{name: seconds}``."""
    out: dict[str, float] = {}
    for name, fn in _register():
        _, elapsed, _ = _measure(name, fn)
        out[name] = elapsed
    return out


def _load_baseline() -> dict:
    if not BASELINE_PATH.exists():
        return {"generated_at": None, "tools": {}}
    return json.loads(BASELINE_PATH.read_text())


def _update_baseline(measurements: dict[str, float]) -> None:
    BASELINE_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "project": "solar_charger",
        "floor_seconds": FLOOR_SECONDS,
        "multiplier": MULTIPLIER,
        "tools": {k: round(v, 4) for k, v in sorted(measurements.items())},
    }
    BASELINE_PATH.write_text(json.dumps(payload, indent=2) + "\n")

    # Human-readable markdown report alongside.
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    lines = [
        "# kicad_mcp performance baseline",
        "",
        f"Project: `solar_charger` ({len(measurements)} tools timed).",
        f"Generated: {payload['generated_at']}.",
        "",
        f"Budget formula: `max({FLOOR_SECONDS} s, {MULTIPLIER} × baseline)`.",
        "Regenerate with `UPDATE_PERF_BASELINE=1 pytest tests/test_perf_baseline.py`.",
        "",
        "| Tool | Baseline (s) | Budget (s) | Notes |",
        "|------|-------------:|-----------:|-------|",
    ]
    for name, seconds in sorted(measurements.items()):
        budget = max(FLOOR_SECONDS, MULTIPLIER * seconds)
        lines.append(
            f"| `{name}` | {seconds:.3f} | {budget:.3f} | |"
        )
    REPORT_PATH.write_text("\n".join(lines) + "\n")


_UPDATE = os.environ.get("UPDATE_PERF_BASELINE") == "1"


def test_perf_baseline_covers_all_tools(measurements: dict[str, float]):
    """Sanity: every tool in the registry produced a positive measurement."""
    assert measurements, "no tools measured"
    for name, t in measurements.items():
        assert t >= 0.0, f"{name}: negative elapsed {t}"


def test_perf_baseline_matches(measurements: dict[str, float]):
    """Compare each tool's current runtime against the pinned budget."""
    if _UPDATE:
        _update_baseline(measurements)
        pytest.skip("UPDATE_PERF_BASELINE=1 — baseline regenerated; not comparing")

    baseline = _load_baseline()
    if not baseline.get("tools"):
        pytest.skip(
            "no baseline recorded yet — run with UPDATE_PERF_BASELINE=1 to pin one"
        )
    tools = baseline["tools"]
    slack = float(os.environ.get(PERF_SLACK_ENV) or 1.0)
    floor = baseline.get("floor_seconds", FLOOR_SECONDS) * slack
    mult = baseline.get("multiplier", MULTIPLIER) * slack

    regressions: list[str] = []
    for name, elapsed in measurements.items():
        base = tools.get(name)
        if base is None:
            continue  # new tool — will be picked up on next update
        budget = max(floor, mult * base)
        if elapsed > budget:
            regressions.append(
                f"{name}: {elapsed:.3f} s > budget {budget:.3f} s "
                f"(baseline {base:.3f} s × {mult}, floor {floor} s)"
            )
    assert not regressions, (
        "perf regressions detected:\n  " + "\n  ".join(regressions)
        + "\nIf the slowdown is intentional, regenerate: "
        "UPDATE_PERF_BASELINE=1 pytest tests/test_perf_baseline.py"
    )
