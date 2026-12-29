"""SR-3112 — who chose the stackup, carried by the build and into the fab bundle.

``build_project`` resolved a stackup and said which one (``result["pcb"]
["stackup"]``, SR-2553), but not who chose it, and the fab bundle could only
read the layers. Three things happen here, all after the board is written and
none of them changing a byte of it:

* :func:`decide` — ``caller`` (the spec lists the layers, names a
  ``fab_stackup``, or sets a knob that selects or re-derives one),
  ``recommended`` (``board.stackup_source: "recommended"``, which
  ``recommend_stackup``'s ``spec_patch`` sets) or ``default``.
* :func:`stackup_text_variables` — the record ``export_fab_package`` reads
  (:mod:`kicad_mcp.fab_stackup`), written into the project file ONLY when the
  source is not ``default``: a spec that chooses nothing builds the project
  file it always built.
* :func:`note_stackup_decision` — ``decision_source`` / ``decision_basis`` and,
  when the project declares a controlled-impedance class, ``impedance_table``
  on the build's ``stackup`` block (the same rows the fab bundle carries), plus
  the unset-``layers`` warning (:mod:`.layer_count_note`).
"""
from __future__ import annotations

from pathlib import Path


def decide(board) -> dict:
    """``{"source", "basis", "entry"}`` for a parsed ``BoardSpec``; ``entry`` is
    the published stackup emitted as published, else ``None``."""
    from silkrein.core.authoring.board_spec_fabs import get_fab_profile
    from silkrein.core.authoring.board_spec_rules import stackup_provenance
    from silkrein.core.authoring.impedance_width import back_solves_heights
    prov = stackup_provenance(board)
    solves = back_solves_heights(board)
    moved = "controlled_impedance" in (prov.get("modified_by") or ())
    # a board whose targets are all pairs keeps its published layers (#704), and
    # keeps the record it always wrote: "caller", with no entry name
    entry = prov["entry"] if prov.get("published_stackup") and not solves else None
    if getattr(board, "stackup_source", None) == "recommended":
        source, basis = "recommended", (
            f"board.stackup_source says recommend_stackup chose board.fab_stackup "
            f"{board.fab_stackup}")
    elif board.stackup:
        source, basis = "caller", "board.stackup lists the layers"
    elif board.fab_stackup is not None:
        source, basis = "caller", f"board.fab_stackup names {board.fab_stackup}"
    elif prov.get("catalog_selection") is not None or prov.get("modified_by") or solves:
        knobs = [k for k in ("target_thickness_mm", "copper_weight_oz",
                             "inner_copper_weight_oz") if getattr(board, k) is not None]
        if solves:
            knobs.append("controlled_impedance (heights back-solved)" if moved else
                         "controlled_impedance (layers unchanged)")
        source, basis = "caller", f"the spec sets {', '.join(knobs)}"
    else:
        profile = get_fab_profile(board.fab_profile)
        what = prov["entry"] or "the generic table"
        source, basis = "default", (
            f"the spec names no stackup: {what} is {profile.key}'s default for "
            f"{board.layers} layers"
            + ("" if getattr(board, "layers_declared", True)
               else ", and board.layers is not set either"))
    return {"source": source, "basis": basis, "entry": entry}


def stackup_text_variables(board) -> dict | None:
    """The project ``text_variables`` that record a non-default decision."""
    if board is None:
        return None
    from silkrein.fab.fab_stackup import NAME_VAR, SOURCE_VAR
    got = decide(board)
    if got["source"] == "default":
        return None
    out = {SOURCE_VAR: got["source"]}
    if got["entry"]:
        out[NAME_VAR] = got["entry"]
    return out


def project_text_variables(circuit) -> dict:
    """Every record the project file carries: the stackup decision, what the nets declare
    (#702) and whether the antenna's tolerance corners are required (#968). ``{}`` for a
    spec that makes none."""
    from silkrein.core.authoring import antenna_corners
    from silkrein.core.authoring.net_constraints import constraint_text_variables
    return {**(stackup_text_variables(circuit.board) or {}), **constraint_text_variables(circuit),
            **antenna_corners.text_variables(circuit.board)}


def board_impedance_table(pcb_path: Path | str) -> list[dict]:
    """The fab bundle's impedance table for an emitted board (same function)."""
    from silkrein.fab.fab_stackup import impedance_table, stackup_record
    return impedance_table(stackup_record(pcb_path))


def note_stackup_decision(pcb_result: dict, pcb_path: Path | str, circuit) -> None:
    """Attach the decision, the impedance table and the unset-``layers`` warning
    to ``build_pcb``'s result in place. A note that cannot be built is said in
    ``warnings``, never raised: it must not sink an emit."""
    from silkrein.authoring.authoring.layer_count_note import note_unset_layers
    board = getattr(circuit, "board", None)
    block = pcb_result.get("stackup")
    if board is not None and isinstance(block, dict):
        got = decide(board)
        block["decision_source"], block["decision_basis"] = got["source"], got["basis"]
        if board.controlled_impedance and board.impedance_targets:
            try:
                table = board_impedance_table(pcb_path)
            except Exception as exc:
                from silkrein.core.unrun_check import mark
                from silkrein.fab.fab_stackup import STACKUP_UNREADABLE
                pcb_result["warnings"] = [*(pcb_result.get("warnings") or []), (
                    f"stackup: the impedance table could not be built "
                    f"({type(exc).__name__}: {exc})"),
                    *mark({}, exc, expected=STACKUP_UNREADABLE, what="stackup impedance table")]
            else:
                if table:
                    block["impedance_table"] = table
    note_unset_layers(pcb_result, circuit)
    note_fab_profile_name(pcb_result, board)


def note_fab_profile_name(pcb_result: dict, board) -> None:
    """Say which profile a fab's name in ``board.fab_profile`` resolved to (#499)."""
    requested = getattr(board, "fab_profile_requested", None)
    if board is None or not requested or requested == board.fab_profile:
        return
    from silkrein.core.authoring.fab_profile_name import FabProfileName
    note = FabProfileName(board.fab_profile, requested, board.layers).note()
    pcb_result["fab_profile_resolved"] = note
    pcb_result["warnings"] = [*(pcb_result.get("warnings") or []),
                              note["message"]]
