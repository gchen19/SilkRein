"""MCP tools — OPTIONAL reliability outputs (SR-2592).

``estimate_reliability`` (parts-count failure rate / MTBF) and
``fmea_skeleton`` (a worksheet to fill in). Opt-in: nothing else in the server
calls them and neither is a gate. Importing this module REGISTERS the tools on
the shared ``mcp`` instance.
"""
from __future__ import annotations

from silkrein.server.mcp_app import NetGraph, annotate, describe_project, mcp


def _graph(project_path, spec):
    """``(graph, source)`` or ``(None, error dict)`` — exactly one input."""
    if (project_path is None) == (spec is None):
        return None, {"ok": False, "verdict": "error",
                      "error": "pass exactly one of project_path or spec"}
    if spec is not None:
        from silkrein.authoring.authoring.connector_graph import graph_from_spec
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
    """Estimate a parts-count failure rate / MTBF: a rough ranking aid, never a gate.

    Read-only. Pass ONE of ``project_path`` (``.kicad_pro`` / ``.kicad_sch``) or ``spec``. Method:
    MIL-HDBK-217F Notice 2 Appendix A, ``lambda = sum(lambda_g * pi_Q)``; each part's ``source``
    cites its page and row.

    Read ``verdict`` first: ``complete`` | ``incomplete`` | ``no_rated_parts``. ``incomplete``: the
    parts in ``unrated`` are left out, so lambda is a LOWER bound and MTBF an UPPER one.

    * ``part_categories={"U1": "ic_mos_microprocessor_32bit"}`` (or a ``Reliability_Category``
      property); see ``categories``. **Every IC is ``unrated`` until you declare it.**
    * ``environment``: ``GB`` | ``GF`` | ``GM`` (ground benign / fixed / mobile); others refuse.
    * ``quality``: ``commercial`` (default, the lowest rung) | ``mil_spec``;
      ``quality_by_family={"resistor": "m"}`` sets one family (``quality.levels``).
    * ``lambda_overrides={"U1": {"fit": 12, "source": "vendor report"}}``: the maker's rate, used as
      it is; ``source`` is mandatory.

    ``assumed: true``: the row was a default (an SMD capacitor taken as ceramic). DNP parts and test
    points are in ``excluded``. ``not_modelled``: no electrical or thermal stress, board, solder
    joints, redundancy or wear-out.

    ``out_dir``: writes ``reliability_estimate.json`` + ``.csv`` (SHA-256 in ``artifacts``).

    Returns ``{ok, verdict, summary, lambda_fpmh, lambda_fit, mtbf_hours, top_contributors,
    by_category, parts, unrated, excluded, ...}``.
    """
    from silkrein.analysis.analysis.reliability import (
        RELIABILITY_CSV_COLUMNS,
        reliability_csv_rows,
        write_artifacts,
    )
    from silkrein.analysis.analysis.reliability import estimate_reliability as _estimate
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


# Decisions behind it: SR-2592
@mcp.tool()
def fmea_skeleton(
    project_path: str | None = None,
    spec: dict | None = None,
    part_categories: dict | None = None,
    out_dir: str | None = None,
) -> dict:
    """Emit an FMEA worksheet SKELETON (OPTIONAL). Not an assessment, no gate.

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
    from silkrein.analysis.analysis.fmea import FMEA_CSV_COLUMNS, build_fmea_skeleton
    from silkrein.analysis.analysis.reliability import write_artifacts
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
