"""Schematic-to-board parity for the eval grader (SR-3256).

``grade.py`` graded the schematic (ERC, legibility, intent) and the board (DRC,
constraints, SI) and never asked whether they are the SAME circuit. An agent
that edits one file after ``build_project`` — renames a net in the schematic,
re-nets a pad while repairing a route, deletes a footprint to clear a DRC
error — delivers two files that each pass on their own.

This layer is the comparison ``build_project`` reports as ``netlist_partition``
(SR-1868 / SR-1974), run on the DELIVERED pair instead of on a spec: KiCad's own
netlist of the schematic against the net on every pad of the board. Nothing
here is a new comparison — the pieces are

* ``netlist_partition.compare_partition`` — ``merged`` (one board net holds
  pins of two schematic nets: a short the schematic does not have) and
  ``split`` (a schematic net is two board nets: an open);
* ``netlist_partition.compare_net_names`` — ``renamed`` (a pad carries another
  name than its pin's schematic net; ``kicad-cli pcb drc --schematic-parity``
  calls each one ``net_conflict``);
* ``board_schematic_sync.check_refusals`` — a schematic part with no footprint,
  a footprint with no schematic part, a reference on two symbols.

What is counted and is NOT a finding, because it changes no connection:

* a one-pin schematic net (``unconnected-(U1-PA0-Pad6)``) whose pad carries no
  net, or a net no other pad shares — ``single_pin_unnamed``;
* a footprint the schematic does not have whose pads carry no net (a mounting
  hole, a fiducial, a logo) — ``board_only_footprints``.

A pin on a multi-pin schematic net whose footprint has no pad of that number IS
a finding (``pins_without_pad``): the board cannot make that connection.

A footprint whose NAME is not the one its symbol's Footprint field names is a
finding too (``footprint_mismatch``, SR-3271): every net can agree while a 0805
sits on 0603 pads, or a diode's land pattern carries a capacitor. The same name
from another library (``kicad_mcp:C_0603`` against ``Capacitor_SMD:C_0603``) is
counted under ``footprint_library_differs`` and is not a finding; a symbol with
no Footprint field is counted under ``footprint_unnamed_in_schematic``.
"""
from __future__ import annotations

from pathlib import Path

#: How many items of one finding kind the scorecard lists.
_SAMPLE = 12


def _board_nets(board_pads: dict) -> dict[str, frozenset]:
    """``read_board_pad_nets``'s shape as ``{net name: pins}`` — the shape
    ``compare_partition`` takes for the emitted side. A netless pad is its own
    one-pin group, so it can never look like a connection."""
    nets: dict[str, set] = {}
    for pin, names in board_pads.items():
        for name in names:
            nets.setdefault(name or f"<no net {pin[0]}.{pin[1]}>", set()).add(pin)
    return {name: frozenset(pins) for name, pins in nets.items()}


def _one_sided_parts(netlist: dict, pcb_text: str, board_pads: dict,
                     out: dict) -> tuple[list, list, list, list]:
    """``(missing, extra, netted_extra, duplicates)`` — schematic parts with no
    footprint, footprints with no schematic part, the ones of those whose pads
    carry a net, and references on two symbols. ``check_refusals`` raises on
    the first refusal it meets; the rest is then read off the same tables. A
    refusal of another kind (``sheet_mismatch``) is recorded on ``out``."""
    from silkrein.layout.authoring.pcb import board_schematic_sync as bss

    missing: list[str] = []
    duplicates: list[str] = []
    try:
        bss.check_refusals(pcb_text, netlist)
        # not the sync's own list: that one takes the file's word for ``board_only`` (#1163)
        extra = sorted({fp["ref"] for fp in bss._footprints(pcb_text)} - set(netlist["comps"]))
    except bss.SyncRefused as e:
        if e.kind == "missing_footprint":
            missing = list(e.refs)
        elif e.kind == "duplicate_reference":
            duplicates = list(e.refs)
        else:
            out[e.kind] = {"refs": list(e.refs)[:_SAMPLE], "reason": str(e)}
        on_board = {ref for ref, _pad in board_pads}
        extra = sorted(on_board - set(netlist["comps"]))
        missing = missing or sorted(
            {r for r, _p in netlist["identity"]["pin_nets"]} - on_board)
    netted_extra = sorted(
        {ref for (ref, _pad), names in board_pads.items()
         if ref in set(extra) and any(names)})
    return missing, extra, netted_extra, duplicates


def _footprint_name(lib_id: str) -> str:
    """``Library:Name`` -> ``Name``; a bare name stays as it is."""
    return lib_id.rsplit(":", 1)[-1].strip()


def _footprint_mismatches(netlist: dict, pcb_text: str,
                          ) -> tuple[list[dict], list[dict], int]:
    """``(wrong, other_library, unnamed)`` (SR-3271): a footprint whose name is not
    the one the schematic symbol's Footprint field names, one that differs only
    in the library nickname, and how many board parts had no Footprint field to
    compare with.

    Only a different footprint NAME is a finding: ``C_0603`` against ``C_0805``
    is another land pattern, while ``kicad_mcp:C_0603`` against
    ``Capacitor_SMD:C_0603`` is one pattern found in another library (a
    generated part, a project-local copy) and is only counted.
    """
    from silkrein.layout.authoring.pcb import board_schematic_sync as bss

    comps = netlist["comps"]
    wrong, other_library, unnamed = [], [], 0
    for fp in bss._footprints(pcb_text):
        comp = comps.get(fp["ref"])
        if comp is None:
            continue
        want = comp.get("footprint") or ""
        if not want:
            unnamed += 1
            continue
        if want == fp["name"]:
            continue
        row = {"ref": fp["ref"], "schematic": want, "board": fp["name"]}
        if _footprint_name(want) == _footprint_name(fp["name"]):
            other_library.append(row)
        else:
            wrong.append(row)
    return wrong, other_library, unnamed


def compare_parity(netlist: dict, pcb_text: str) -> dict:
    """The pure comparison. ``netlist`` is ``board_schematic_sync.read_netlist``'s
    dict for the schematic; ``pcb_text`` the delivered ``.kicad_pcb``."""
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkrein.core.authoring.netlist_partition import (
        compare_net_names, compare_partition,
    )
    from silkrein.layout.authoring.pcb.schematic_parity_sync import (
        read_board_pad_nets,
    )

    pin_nets = netlist["identity"]["pin_nets"]
    single = netlist["identity"]["single_pin_nets"]
    board_pads = read_board_pad_nets(pcb_text)
    board_nets = _board_nets(board_pads)
    out: dict = {"pass": False, "checked": True}

    missing, extra, netted_extra, duplicates = _one_sided_parts(
        netlist, pcb_text, board_pads, out)
    out["missing_footprints"] = missing[:_SAMPLE]
    out["extra_footprints"] = netted_extra[:_SAMPLE]
    out["board_only_footprints"] = len(set(extra) - set(netted_extra))
    out["duplicate_references"] = duplicates[:_SAMPLE]

    # --- merged / split --------------------------------------------------------
    sch_nets: dict[str, list] = {}
    for pin, name in pin_nets.items():
        sch_nets.setdefault(name, []).append(pin)
    part = compare_partition(sorted(sch_nets.items()), board_nets)
    out["merged"] = part["merged"][:_SAMPLE]
    out["split"] = part["split"][:_SAMPLE]

    # --- renamed ---------------------------------------------------------------
    names = compare_net_names(pin_nets, board_pads)
    renamed, single_unnamed = [], 0
    for group in names["renamed"]:
        pins = [p for p, n in pin_nets.items()
                if n == group["schematic_net"] and p in board_pads
                and group["board_net"] in board_pads[p]]
        harmless = (len(pins) == 1 and pins[0] in single
                    and len(board_nets.get(group["board_net"], pins)) <= 1)
        if harmless:
            single_unnamed += 1
        else:
            renamed.append(group)
    out["renamed"] = renamed[:_SAMPLE]
    out["single_pin_unnamed"] = single_unnamed
    out["pins_compared"] = names["pins_compared"]

    # --- a connected pin the footprint has no pad for --------------------------
    missing_set = set(missing)
    no_pad = sorted(f"{r}.{p}" for (r, p) in pin_nets
                    if (r, p) not in board_pads and (r, p) not in single
                    and r not in missing_set)
    out["pins_without_pad"] = no_pad[:_SAMPLE]

    wrong, other_library, unnamed = _footprint_mismatches(netlist, pcb_text)
    out["footprint_mismatch"] = wrong[:_SAMPLE]
    out["footprint_library_differs"] = other_library[:_SAMPLE]
    out["footprint_unnamed_in_schematic"] = unnamed

    counts = {"merged": len(part["merged"]), "split": len(part["split"]),
              "renamed": len(renamed), "missing_footprints": len(missing),
              "extra_footprints": len(netted_extra),
              "duplicate_references": len(duplicates),
              "pins_without_pad": len(no_pad),
              "footprint_mismatch": len(wrong)}
    out["counts"] = counts
    out["pass"] = not any(counts.values()) and not any(
        k in out for k in ("sheet_mismatch",))
    return out


def grade_parity(sch: Path, pcb: Path, rubric: dict | None = None) -> dict:
    """The ``parity`` layer: the delivered schematic's netlist against the
    delivered board's pad nets. ``rubric`` may relax one finding kind by name
    (``{"allow": ["extra_footprints"]}``) for a scenario whose brief makes it
    legitimate; with nothing allowed every kind fails the layer.

    An oracle that could not run is a FAIL with ``checked: False`` — never a
    pass: this layer exists because "nothing complained" was the old verdict.
    """
    import kicad_mcp  # noqa: F401 — puts packages/*/src on sys.path (SR-3087)
    from silkrein.core.authoring.netlist_partition import export_netlist
    from silkrein.layout.authoring.pcb.board_schematic_sync import read_netlist

    try:
        netlist = read_netlist(export_netlist(sch))
    except RuntimeError as e:
        return {"pass": False, "checked": False, "error": str(e)}
    try:
        out = compare_parity(netlist, Path(pcb).read_bytes().decode("utf-8"))
    except ValueError as e:      # an unbalanced board s-expression
        return {"pass": False, "checked": False, "error": str(e)}
    allow = set((rubric or {}).get("allow") or [])
    if allow:
        out["allowed"] = sorted(allow)
        out["pass"] = not any(n for kind, n in out["counts"].items()
                              if kind not in allow) and "sheet_mismatch" not in out
    return out
