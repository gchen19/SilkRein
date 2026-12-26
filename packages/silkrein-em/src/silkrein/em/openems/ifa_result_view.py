"""Issue SR-2442 — what ``openems_synthesize_ifa`` hands the agent, and where
the gate finds the port when the agent lost it.

Round 3 A (SR-2416) read 100 % of 2.400–2.4835 GHz at −14.68 dB worst on the
tuner's polish, and the gate refused the same board at −9.94 dB — on a port
the agent GUESSED 5 mm up the feed line. It guessed because the MCP result
had grown to 58 KB pretty-printed (the sidecar 36.7 KB on 11-06 against
24.1 KB on 10-26), the client persisted it to a file the agent's reader
refused (29 k tokens against a 25 k ceiling), and the board carries no port
of its own. Two seams, both here:

* :func:`compact_ifa_result` — the DEFAULT view of a tune result over MCP:
  everything the next call needs (``board.port``, ``best_pick``,
  ``coverage``, ``match``, ``best.control.checks``, the chosen
  ``lumped_match`` network, ``solver_time``) and nothing it does not
  (``band_trace`` — 11.6 KB of swept points on the A record — the far-field
  cuts, per-solve resonance ``candidates``, every arm/tap/height step).
  The full record is written to disk FIRST and named FIRST
  (``full_record``), so the compact result is a view of a file that exists,
  never the only copy. Bar: ≤ :data:`COMPACT_BYTES_BAR` pretty-printed for a
  7-solve, 2-candidate run (the A record is 60 KB full, ~15 KB compact).
* :func:`port_from_board` — the port the synthesizer solved at, read off the
  emitted board (``Antenna_Port_*`` properties on ``AE1``, written since
  SR-2442) or, for a board emitted before that, off the ``.ifa_result.json``
  beside it when its SHA-256 still matches the board. ``antenna_gate`` uses
  it when ``port`` is not given and records ``port_source``; an explicit
  port further than one feed width from the board's is a warning carrying
  ``port_offset_mm``, so a guessed port is visible in the verdict record.
"""
from __future__ import annotations

import datetime as _dt
import hashlib as _hashlib
import json as _json
import math
import re
from pathlib import Path

__all__ = [
    "COMPACT_BYTES_BAR",
    "DETAIL_LEVELS",
    "PORT_PROPERTY_KEYS",
    "compact_ifa_result",
    "finish_ifa_result",
    "port_from_board",
    "port_offset_mm",
    "port_properties",
]

#: What ``detail=`` may be on the MCP synthesizer.
DETAIL_LEVELS = ("compact", "full")
#: The compact view's size bar, bytes of ``json.dumps(indent=2)``: the client
#: that persisted the 58 KB A result refused to read it back at ~29 k tokens
#: against a 25 k ceiling; 20 KB is under half of that.
COMPACT_BYTES_BAR = 20_000

#: Footprint properties the emitter writes on the radiator footprint so the
#: board carries the port it was solved at (the SR-2195 convention, extended).
PORT_PROPERTY_KEYS = ("Antenna_Port_At_mm", "Antenna_Port_Width_mm",
                      "Antenna_Port_Axis", "Antenna_Port_Z0_Ohm")

# Per-solve blocks the compact view leaves to the record.
_DROP_FROM_SOLVE = ("e_plane", "h_plane", "layout")
_DROP_FROM_RESONANCE = ("band_trace", "candidates", "crossings")
_DROP_FROM_LOSS_MODEL = ("tan_delta_profile", "conductor_caveat", "copper_sheets",
                         "copper_engine_fallback", "copper_requested")
#: ``tail_slope_db`` / ``ended_at_peak`` / ``last_timestep`` are what the
#: run-health rule (``run_health.engine_misses``, #257) reads beyond the verdict:
#: without them a compact solve cannot be re-graded for a risen tail.
_KEEP_IN_ENGINE_HEALTH = ("parsed", "verdict", "healthy", "aborted",
                          "reached_end_criteria", "excitation_covered",
                          "dropped_primitives", "dropped_mask", "timesteps_used_frac",
                          "engine_s", "engine_cells", "tail_slope_db",
                          "ended_at_peak", "last_timestep")
#: The per-solve figures an agent compares across the ledger; the rest of
#: each row (candidates, the tracker's state, engine rates) is in the record.
_KEEP_IN_HISTORY_ROW = ("iter", "rig", "knob", "arm_mm", "feed_frac", "height_mm",
                        "f_res_hz", "detuning_pct", "s11_at_f0_db",
                        "r_at_res_ohm", "x_at_res_ohm", "covered_frac", "worst_db",
                        "f_res_from", "passive_ok", "wall_s", "kept")
_DROP_FROM_MATCH_FIGURES = ("window_hz", "window_width_hz")
_DROP_FROM_LUMPED_MATCH = ("caveat",)
_STEP_LISTS = ("arm_steps", "tap_steps", "height_steps")


# --- the compact view ---------------------------------------------------------

def _resonance_view(res: dict, *, top_coverage=None) -> dict:
    out = {k: v for k, v in res.items() if k not in _DROP_FROM_RESONANCE}
    cands = res.get("candidates")
    if isinstance(cands, list):
        out["n_candidates"] = len(cands)
    if "band_trace" in res:
        out["band_trace"] = "in full_record"
    cov = res.get("coverage")
    if isinstance(cov, dict) and isinstance(top_coverage, dict) and all(
            cov.get(k) == top_coverage.get(k) for k in cov):
        out["coverage"] = "= coverage"          # the top-level block is this one
    return out


def _solve_view(solve: dict, *, top_coverage=None) -> dict:
    """One ``simulate_ifa`` result (``best``, ``nearest``, a verified match)
    without its pattern cuts, swept points and emitter layout; the loss and
    engine blocks keep their verdict-level fields."""
    out = {k: v for k, v in solve.items() if k not in _DROP_FROM_SOLVE}
    if isinstance(solve.get("resonance"), dict):
        out["resonance"] = _resonance_view(solve["resonance"],
                                           top_coverage=top_coverage)
    if isinstance(solve.get("loss_model"), dict):
        out["loss_model"] = {k: v for k, v in solve["loss_model"].items()
                             if k not in _DROP_FROM_LOSS_MODEL}
    if isinstance(solve.get("engine_health"), dict):
        out["engine_health"] = {k: v for k, v in solve["engine_health"].items()
                                if k in _KEEP_IN_ENGINE_HEALTH}
    for cut in _DROP_FROM_SOLVE:
        if cut in solve:
            out[cut] = "in full_record"
    return out


def _is_solve(v) -> bool:
    return isinstance(v, dict) and ("resonance" in v or "e_plane" in v)


def _history_view(rows: list) -> list:
    """The ledger's figures; ``sim_path`` only where the directory was kept."""
    out = []
    for row in rows:
        if not isinstance(row, dict):
            out.append(row)
            continue
        view = {k: v for k, v in row.items() if k in _KEEP_IN_HISTORY_ROW}
        if row.get("kept") and row.get("sim_path"):
            view["sim_path"] = row["sim_path"]
        out.append(view)
    return out


def _steps_view(result: dict) -> dict:
    """``{arm: {n, last}, tap: …, height: …}`` — how many steps each knob
    took and the last one's own sentence; the rows are in the record."""
    out: dict = {}
    for key in _STEP_LISTS:
        rows = result.get(key)
        if not isinstance(rows, list):
            continue
        last = rows[-1] if rows and isinstance(rows[-1], dict) else {}
        out[key[: -len("_steps")]] = {
            "n": len(rows),
            "last": last.get("detail"),
            **({"reverted": last["reverted"]} if "reverted" in last else {}),
            **({"post_bar_refused": last["post_bar_refused"]}
               if "post_bar_refused" in last else {}),
        }
    return out


def _candidate_summary(c: dict) -> dict:
    matched = c.get("matched") or {}
    return {
        "elements": [e.get("label") or f"{e.get('kind')} {e.get('value_si')}"
                     for e in (c.get("elements") or [])],
        "orientation": c.get("orientation"),
        "character": c.get("character"),
        "buildable_0402": c.get("buildable_0402", c.get("buildable")),
        "worst_db": matched.get("worst_db"),
        "covered_frac": matched.get("covered_frac"),
    }


def _figures_view(fig) -> dict:
    """``bare`` / ``matched`` without the window the block already names."""
    if not isinstance(fig, dict):
        return fig
    return {k: v for k, v in fig.items() if k not in _DROP_FROM_MATCH_FIGURES}


def _lumped_match_view(block: dict) -> dict:
    out = {k: v for k, v in block.items() if k not in _DROP_FROM_LUMPED_MATCH}
    for fig in ("bare", "matched"):
        if fig in out:
            out[fig] = _figures_view(out[fig])
    cands = block.get("candidates")
    if isinstance(cands, list):
        out["candidates"] = [_candidate_summary(c) for c in cands
                             if isinstance(c, dict)]
        out["n_candidates"] = len(cands)
    if _is_solve(block.get("verified")):
        out["verified"] = _solve_view(block["verified"])
    return out


def compact_ifa_result(result: dict, *, full_record: str | None) -> dict:
    """The agent-sized view of a ``tune_ifa`` result (SR-2442).

    Keeps every top-level field and every per-solve figure a decision is
    made on; replaces the bulk — swept points, pattern cuts, per-solve
    resonance candidates, the step ledgers, the L-match candidates' element
    detail — with counts, the last step's sentence, or the string
    ``"in full_record"``. ``full_record`` (the path of the whole result on
    disk, or ``None`` when nothing could be written) is the FIRST key.
    """
    out: dict = {"full_record": full_record, "detail": "compact"}
    steps = _steps_view(result)
    for k, v in result.items():
        if k in _STEP_LISTS:
            continue
        if k == "history" and isinstance(v, list):
            out[k] = _history_view(v)
        elif k == "sim_dirs" and isinstance(v, dict) and isinstance(v.get("removed"), list):
            # The removed directories are gone; their count is the fact.
            out[k] = {**{kk: vv for kk, vv in v.items() if kk != "removed"},
                      "n_removed": len(v["removed"])}
        elif k == "lumped_match" and isinstance(v, dict):
            out[k] = _lumped_match_view(v)
        elif _is_solve(v):
            out[k] = _solve_view(v, top_coverage=result.get("coverage"))
        else:
            out[k] = v
    if steps:
        out["steps"] = steps
    if full_record is None:
        out.setdefault("warnings", [])
        out["warnings"] = [*out["warnings"], (
            "detail='compact' with no out_pcb and no sim_dir: the full record "
            "(sweeps, pattern cuts, step ledgers) was not written anywhere — "
            "pass out_pcb or sim_dir, or detail='full'")]
    return out


def _write_record(result: dict, path: Path, pcb: Path | None) -> Path:
    """The whole result as the SR-2199 sidecar document, at ``path``."""
    sha = (_hashlib.sha256(pcb.read_bytes()).hexdigest()
           if pcb is not None and pcb.exists() else None)
    from .ifa_geometry import IFA_RESULT_SCHEMA
    doc = {"schema": IFA_RESULT_SCHEMA, "pcb": str(pcb) if pcb else None,
           "pcb_sha256": sha,
           "recorded_at": _dt.datetime.now(_dt.timezone.utc).isoformat(),
           "result": result}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(_json.dumps(doc, indent=1, default=str))
    return path


def finish_ifa_result(result: dict, *, detail: str, out_pcb: str | None,
                      sim_dir: str | None) -> dict:
    """Write the full record, then return the view ``detail`` asks for.

    With ``out_pcb`` the record is ``<stem>.ifa_result.json`` beside the
    board (SR-2199, ``result_file``); without one but with ``sim_dir`` it is
    ``<sim_dir>/ifa_result.json``; with neither nothing is written and the
    compact view says so. The record is always the FULL result — the
    compact view is derived from it, never the other way round.
    """
    from .ifa_geometry import ifa_result_path_for
    record: str | None = None
    if out_pcb:
        try:
            record = str(_write_record(result, ifa_result_path_for(out_pcb),
                                       Path(out_pcb)))
            result["result_file"] = record
        except OSError as exc:
            result["result_file"] = {"error": str(exc)}
    elif sim_dir:
        try:
            record = str(_write_record(result, Path(sim_dir) / "ifa_result.json",
                                       None))
        except OSError as exc:
            result.setdefault("warnings", []).append(
                f"full record not written under sim_dir: {exc}")
    if detail == "full":
        return {"full_record": record, "detail": "full", **result}
    return compact_ifa_result(result, full_record=record)


# --- the port on the board ------------------------------------------------------

def port_properties(port: dict) -> list[tuple[str, str]]:
    """``(name, value)`` pairs the emitter writes on the radiator footprint."""
    x, y = port["at"]
    return [
        ("Antenna_Port_At_mm", f"{float(x):g} {float(y):g}"),
        ("Antenna_Port_Width_mm", f"{float(port['width_mm']):g}"),
        ("Antenna_Port_Axis", str(port.get("axis", "x"))),
        ("Antenna_Port_Z0_Ohm", f"{float(port.get('z0', 50.0)):g}"),
    ]


_NUM = r"[-+]?[0-9]*\.?[0-9]+(?:[eE][-+]?[0-9]+)?"


def _parse_port_props(props: dict) -> dict | None:
    at = str(props.get("Antenna_Port_At_mm") or "").strip()
    m = re.findall(_NUM, at)
    if len(m) != 2:
        return None
    width = re.search(_NUM, str(props.get("Antenna_Port_Width_mm") or ""))
    axis = str(props.get("Antenna_Port_Axis") or "x").strip().lower()
    if width is None or axis not in ("x", "y"):
        return None
    port = {"at": [float(m[0]), float(m[1])], "width_mm": float(width.group(0)),
            "axis": axis}
    z0 = re.search(_NUM, str(props.get("Antenna_Port_Z0_Ohm") or ""))
    if z0 is not None and abs(float(z0.group(0)) - 50.0) > 1e-9:
        port["z0"] = float(z0.group(0))
    return port


def _port_from_sidecar(pcb: Path, antenna_ref: str) -> dict | None:
    from .ifa_geometry import ifa_result_path_for
    side = ifa_result_path_for(pcb)
    if not side.is_file():
        return None
    try:
        doc = _json.loads(side.read_text())
    except (OSError, ValueError):
        return None
    board = ((doc.get("result") or {}).get("board") or {}) if isinstance(doc, dict) else {}
    port = board.get("port") if isinstance(board, dict) else None
    if not isinstance(port, dict) or "at" not in port:
        return None
    if board.get("antenna_ref") not in (None, antenna_ref):
        return None
    sha = _hashlib.sha256(pcb.read_bytes()).hexdigest()
    if doc.get("pcb_sha256") != sha:
        return {"port": None, "source": None, "sidecar": str(side),
                "note": (f"{side.name} records a port but its pcb_sha256 is "
                         f"not this board's — the board was edited since the "
                         f"synthesizer wrote it, so its port is not trusted")}
    return {"port": dict(port), "source": "sidecar", "sidecar": str(side)}


def port_from_board(pcb_path: Path | str, antenna_ref: str) -> dict | None:
    """The one-port feed site the board carries for ``antenna_ref``.

    Returns ``{"port": {at, width_mm, axis[, z0]}, "source": "board"}`` from
    the ``Antenna_Port_*`` footprint properties (boards emitted since
    SR-2442), or ``{at, gap_mm, width_mm, direction}`` from
    ``Antenna_GapPort_*`` (a feed across a gap, no ground under it, #612), else
    ``{…, "source": "sidecar", "sidecar": path}`` from the
    ``.ifa_result.json`` beside the board when its SHA-256 still matches,
    else a dict with ``port: None`` and a ``note`` when a stale sidecar was
    found, else ``None``.
    """
    pcb = Path(pcb_path)
    try:
        from silkrein.analysis.analysis.antenna_substrate import footprint_declarations
        decl = footprint_declarations(pcb)
    except Exception:  # a board the parser refuses carries no port
        decl = {}
    props = (decl.get(antenna_ref) or {}).get("properties") or {}
    port = _parse_port_props(props)
    if port is not None:
        return {"port": port, "source": "board"}
    if "Antenna_GapPort_At_mm" in props:       # a dipole, monopole or slot: across a gap
        from .planar_antenna import gap_port_from_board
        gap = gap_port_from_board(pcb, antenna_ref)
        if gap is not None:
            return {"port": gap, "source": "board"}
    return _port_from_sidecar(pcb, antenna_ref)


def port_offset_mm(port: dict, reference: dict) -> float:
    ax, ay = (float(v) for v in port["at"])
    bx, by = (float(v) for v in reference["at"])
    return round(math.hypot(ax - bx, ay - by), 4)
