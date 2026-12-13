"""MCP tools — OPTIONAL reliability outputs (SR-2592).

``estimate_reliability`` (parts-count failure rate / MTBF) and
``fmea_skeleton`` (a worksheet to fill in). Opt-in: nothing else in the server
calls them and neither is a gate. Importing this module REGISTERS the tools on
the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkroute.server.mcp_app import NetGraph, annotate, describe_project, mcp


def _graph(project_path, spec):
    """``(graph, source)`` or ``(None, error dict)`` — exactly one input."""
    if (project_path is None) == (spec is None):
        return None, {"ok": False, "verdict": "error",
                      "error": "pass exactly one of project_path or spec"}
    if spec is not None:
        from silkroute.authoring.authoring.connector_graph import graph_from_spec
        return graph_from_spec(spec), "spec"
    return NetGraph.from_describe(describe_project(project_path)), "project"


@mcp.tool()
def estimate_reliability(
    project_path: str | None = None,
    spec: dict | None = None,
    environment: str = "GB",
    quality: str = "commercial",
    quality_by_family: dict | None = None,
    part_categories: dict | None = None,
    lambda_overrides: dict | None = None,
    out_dir: str | None = None,
    top_n: int = 10,
) -> dict:
    """SR-2592 — OPTIONAL parts-count failure rate / MTBF. Never a gate.

    Read-only. Pass ONE of ``project_path`` (``.kicad_pro`` / ``.kicad_sch``)
    or ``spec``. Method: MIL-HDBK-217F Notice 2 Appendix A,
    ``lambda = sum(lambda_g * pi_Q)``; ``standard`` in the result names the
    document and each part's ``source`` cites its page and row. A bid-stage
    ballpark: use it to rank contributors.

    * ``environment`` — ``GB`` | ``GF`` | ``GM`` (ground benign / fixed /
      mobile). The other handbook environments are not vendored and refuse.
    * ``quality`` — ``commercial`` (default: the handbook's lowest rung per
      family) | ``mil_spec``; ``quality_by_family={"resistor": "m"}`` sets
      one family (levels in ``quality.levels``).
    * ``part_categories={"U1": "ic_mos_microprocessor_32bit"}`` — declares a
      row (see ``categories``). **Every IC is ``unrated`` until
      declared**: its row is chosen by gate / transistor count, which no
      netlist carries. A ``Reliability_Category`` part property does the same.
    * ``lambda_overrides={"U1": {"fit": 12, "source": "vendor report"}}`` —
      a manufacturer rate beats the handbook; ``source`` is mandatory, no
      quality factor is applied, the row says ``source_kind: "override"``.

    Read ``verdict`` first: ``complete`` | ``incomplete`` | ``no_rated_parts``.
    ``incomplete`` names every part in ``unrated`` with the reason, and the
    totals are then a LOWER bound on lambda / UPPER bound on MTBF
    (``mtbf_is_upper_bound``). ``assumed: true`` on a part marks a row chosen
    by a stated default (an SMD capacitor taken as ceramic chip). DNP parts
    and test points are in ``excluded``.

    ``not_modelled`` is part of the answer: no electrical or thermal stress
    (``check_derating_tool`` ratios are NOT applied), no board or solder
    joints, no redundancy, no wear-out.

    ``out_dir`` writes ``reliability_estimate.json`` + ``.csv`` and returns
    their SHA-256 in ``artifacts``.

    Returns ``{ok, verdict, summary, lambda_fpmh, lambda_fit, mtbf_hours,
    top_contributors, by_category, parts, unrated, excluded, ...}``.
    """
    from silkroute.analysis.analysis.reliability import (
        RELIABILITY_CSV_COLUMNS,
        reliability_csv_rows,
        write_artifacts,
    )
    from silkroute.analysis.analysis.reliability import estimate_reliability as _estimate
    g, source = _graph(project_path, spec)
    if g is None:
        return source
    try:
        out = _estimate(g, environment=environment, quality=quality,
                        quality_by_family=quality_by_family,
                        part_categories=part_categories,
                        lambda_overrides=lambda_overrides, top_n=top_n)
    except ValueError as exc:
        return {"ok": False, "verdict": "error", "error": str(exc)}
    out = {"source": source, **out}
    if out_dir:
        out["artifacts"] = write_artifacts(
            out_dir, "reliability_estimate", out, reliability_csv_rows(out),
            RELIABILITY_CSV_COLUMNS)
    return out


@mcp.tool()
def fmea_skeleton(
    project_path: str | None = None,
    spec: dict | None = None,
    part_categories: dict | None = None,
    out_dir: str | None = None,
) -> dict:
    """SR-2592 — OPTIONAL FMEA worksheet SKELETON. Not an assessment, no gate.

    Read-only. Pass ONE of ``project_path`` or ``spec``. One row per
    populated part x generic failure mode for its class (``failure_modes``:
    resistor open / short / drift, capacitor short / open / drift, IC loss of
    function / output stuck high / low / supply short / parametric drift, …).
    ``row_count`` is exactly the sum of each part's mode count. DNP parts and
    test points are in ``excluded``.

    **What is filled in**: ``local_effect``, only where it follows
    mechanically from the netlist (``effect_basis: "netlist"``), with
    ``rails_affected`` / ``enables_affected``:

    * a short across rail and ground — the rail collapses; its source and its
      loads are named (the decoupling-capacitor case);
    * an open decoupling capacitor — which rail loses it, how many remain;
    * an open pull resistor — which enable / reset pin floats;
    * a series part — which nets are joined or separated;
    * an IC — the rails it supplies and the enables it drives are lost;
      a supply short collapses its input rails.

    Everything else has an empty ``local_effect`` and ``effect_basis:
    "not_derived"`` (a drifting resistor, a stuck MCU output): the effect
    depends on what the circuit is for.

    **What is deliberately blank** (``blank_columns``): next-level effect,
    end effect, severity, occurrence, detection, detection method,
    compensating provision, notes. There is no RPN. The modes are generic —
    no failure-mode ratios are applied.

    ``part_categories`` (same map as ``estimate_reliability``) only settles a
    part's class where the netlist does not. ``out_dir`` writes
    ``fmea_skeleton.json`` + ``.csv`` (one line per row, blank columns
    included) and returns their SHA-256 in ``artifacts``.

    Returns ``{ok, verdict: "skeleton", assessment: false, summary,
    row_count, part_count, effect_coverage, rows, parts, excluded, ...}``.
    """
    from silkroute.analysis.analysis.fmea import FMEA_CSV_COLUMNS, build_fmea_skeleton
    from silkroute.analysis.analysis.reliability import write_artifacts
    g, source = _graph(project_path, spec)
    if g is None:
        return source
    annotate(g)
    try:
        out = build_fmea_skeleton(g, part_categories=part_categories)
    except ValueError as exc:
        return {"ok": False, "verdict": "error", "error": str(exc)}
    out = {"source": source, **out}
    if out_dir:
        out["artifacts"] = write_artifacts(
            out_dir, "fmea_skeleton", out, out["rows"], FMEA_CSV_COLUMNS)
    return out
