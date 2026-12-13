"""SR-3112 — ``build_project`` says when the default 2 layers were not a choice.

``board.layers`` defaults to 2. A spec that leaves it out and carries a part or
a net 2 layers cannot serve was built on 2 layers without a word about the
layer count. This names the part or net, and the smallest layer count of the
same fab that does serve it:

* a **part** — an area array the built board's own escape report
  (``result["bga_escape"]``) calls ``blocked`` or short of signal layers, that
  the same report calls escapable on a board of more layers
  (:mod:`.stackup_recommend`'s check, run only for such a part);
* a **net** — an impedance target on a copper layer a 2-layer board does not
  have.

It reads the result and the spec. Nothing emitted changes, a spec that sets
``layers`` is never warned, and a part no layer count serves is left to the
escape report's own warning: that is a rules problem, not a layer count.
"""
from __future__ import annotations

from dataclasses import replace

PREFIX = "layers: "
_ADVICE = "set board.layers (and the fab_profile for it); recommend_stackup ranks the choices"


def _candidates(board) -> list[tuple[str, int]]:
    """``(fab profile, layers)`` above 2 the board's fab offers, fewest first."""
    from silkroute.authoring.authoring.stackup_recommend import _pool
    from silkroute.core.authoring.board_spec_fabs import _DEFAULT_PROFILE_KEY, FAB_PROFILES
    key = (board.fab_profile if board is not None else None) or _DEFAULT_PROFILE_KEY
    pairs = {(prof, entry.layers) for prof, entry in _pool(key)[0] if entry.layers > 2}
    if not pairs:
        pairs = {(key, n) for n in FAB_PROFILES[key].supported_layers if n > 2}
    return sorted(pairs, key=lambda p: (p[1], p[0]))


def _escape_on(circuit, profile: str, layers: int) -> dict[str, dict]:
    """``{ref: escape row}`` of the circuit on a board of ``layers`` at ``profile``."""
    from silkroute.core.authoring.board_spec_parse import parse_board_spec
    from silkroute.layout.authoring.pcb.bga_escape import spec_bga_escape, summarize
    from silkroute.layout.authoring.pcb.placement_context import _board_entry, _net_classes
    if circuit.board is not None:
        board = replace(circuit.board, layers=layers, fab_profile=profile, stackup=None,
                        fab_stackup=None, target_thickness_mm=None)
    else:
        board = parse_board_spec({"layers": layers, "fab_profile": profile},
                                 validate_fab=False)
    trial = replace(circuit, board=board)
    classes = _net_classes(trial)[0]
    entry = _board_entry(trial, pour_power_planes=True, generate_stitching=False)
    report = spec_bga_escape(trial, classes, entry)
    return {} if report is None else {p["ref"]: p for p in summarize(report)["parts"]}


def _served(row: dict | None) -> bool:
    return bool(row) and row["verdict"] != "blocked" and row["layers"]["fits"] is True


def _unserved_parts(pcb_result: dict, circuit) -> list[dict]:
    escape = pcb_result.get("bga_escape") or {}
    short = [p for p in escape.get("parts") or [] if not _served(p)]
    if not short:
        return []
    out = []
    try:
        trials = [(prof, n, _escape_on(circuit, prof, n))
                  for prof, n in _candidates(circuit.board)]
    except Exception:     # a what-if that cannot run adds no warning
        return []
    for p in short:
        hit = next(((prof, n, rows[p["ref"]]) for prof, n, rows in trials
                    if _served(rows.get(p["ref"]))), None)
        if hit is None:
            continue
        prof, n, row = hit
        lay = p["layers"]
        why = (f"{len(p['blocked'])} ball(s) have no via that fits" if p["verdict"] == "blocked"
               else lay.get("reason") or (f"it needs {lay['signal_layers_needed']} signal "
                                          f"layer(s) of {lay['signal_layers_available']}"))
        out.append({
            "kind": "part", "ref": p["ref"], "footprint": p["footprint"], "at": p.get("at"),
            "pitch_mm": p["pitch_mm"], "reason": why,
            "served_by": {"layers": n, "fab_profile": prof, "verdict": row["verdict"],
                          "signal_layers_needed": row["layers"]["signal_layers_needed"],
                          "signal_layers_available": row["layers"]["signal_layers_available"]}})
    return out


def _unserved_nets(board) -> list[dict]:
    if board is None or not board.impedance_targets:
        return []
    from silkroute.core.authoring.board_spec_stackup import copper_layer_names
    have = copper_layer_names(2)
    out = []
    for t in board.impedance_targets:
        layer = str(t.get("layer") or "F.Cu")
        if layer in have:
            continue
        need = next((n for n in (4, 6, 8) if layer in copper_layer_names(n)), None)
        out.append({"kind": "net", "net": str(t.get("net") or t.get("name") or "?"),
                    "layer": layer,
                    "reason": (f"its impedance target is on {layer}; a 2-layer board has "
                               f"{' and '.join(have)}"),
                    "served_by": {"layers": need} if need else None})
    return out


def _message(item: dict) -> str:
    if item["kind"] == "part":
        at = item["at"]
        where = f" at ({at[0]:g}, {at[1]:g})" if at else ""
        s = item["served_by"]
        return (f"{PREFIX}board.layers is not set, so this board is the default 2 layers, "
                f"which cannot serve {item['ref']} ({item['footprint']}, "
                f"{item['pitch_mm']:g} mm pitch{where}): {item['reason']}. On {s['layers']} "
                f"layers ({s['fab_profile']}) it escapes ({s['verdict']}, "
                f"{s['signal_layers_needed']} signal layer(s) of "
                f"{s['signal_layers_available']}); {_ADVICE}")
    need = item["served_by"]
    tail = f" {need['layers']} layers have it;" if need else ""
    return (f"{PREFIX}board.layers is not set, so this board is the default 2 layers, which "
            f"cannot serve net {item['net']}: {item['reason']}.{tail} {_ADVICE}")


def note_unset_layers(pcb_result: dict, circuit) -> None:
    """Add ``pcb_result["layer_count"]`` and one located warning per unserved
    part / net — only for a spec that left ``board.layers`` out."""
    board = getattr(circuit, "board", None)
    if board is not None and (getattr(board, "layers_declared", True) or board.layers != 2):
        return
    items = _unserved_parts(pcb_result, circuit) + _unserved_nets(board)
    if not items:
        return
    pcb_result["layer_count"] = {"layers": 2, "declared": False, "unserved": items}
    pcb_result["warnings"] = [*(pcb_result.get("warnings") or []),
                              *(_message(i) for i in items)]
