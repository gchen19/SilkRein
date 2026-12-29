"""#174 — the circuit a review scores: the drawing, checked against KiCad's netlist.

:func:`~silkrein.schematic.authoring.sch_extractor.extract_multi_sheet_spec`
rebuilds connectivity from wire geometry. It round-trips the sheets this project
emits, and only it reads what the drawing alone says (positions, ``purpose``,
``driver`` / ``consumers`` …). On a human-drawn project it can read a different
circuit from the one drawn (buses, nested or repeated sheets, sheet pins).

So the drawing is read first and compared with ``kicad-cli``'s netlist:

* the same nets and no part missing: the drawing's spec is used as it is;
* otherwise parts and nets are KiCad's, and the drawing's intent fields are put
  back on the parts and nets they belong to;
* no netlist (kicad-cli absent or failing, or it lists no parts): the drawing's
  spec, marked unchecked.

``spec["_meta"]`` says which: ``nets_from``, ``netlist_checked``, ``netlist_note``.
"""
from __future__ import annotations

from collections.abc import Iterable
from pathlib import Path
from typing import Any

from silkrein.core.authoring.netlist_partition import export_netlist
from silkrein.schematic.authoring.sch_extractor import extract_multi_sheet_spec
from silkrein.schematic.authoring.sch_to_spec import (
    netlist_check,
    pin_number_warnings,
    sheet_files,
    spec_from_netlist,
)

#: What only the drawing says and the rubric reads.
PART_INTENT = ("subsystem", "role", "purpose", "placement_hint", "criticality",
               "decouples", "at_mm")
NET_INTENT = ("net_style", "direction", "purpose", "driver", "consumers", "length_class")
#: The net fields that are a claim somebody wrote: losing one is reported.
NET_CLAIMS = ("purpose", "driver", "consumers", "length_class")
_SAMPLE = 6


def _pins(net: dict[str, Any]) -> frozenset[tuple[str, str]]:
    return frozenset((str(r), str(p)) for r, p in net["nodes"])


def _names(names: Iterable[str]) -> str:
    ordered = sorted(names)
    more = f" and {len(ordered) - _SAMPLE} more" if len(ordered) > _SAMPLE else ""
    return ", ".join(ordered[:_SAMPLE]) + more


def _carry_part_intent(drawing: dict[str, Any], spec: dict[str, Any]) -> None:
    """Copy :data:`PART_INTENT` by reference. A field two drawn symbols of one
    reference disagree on (the positions of two units) is left out."""
    drawn: dict[str, list[dict[str, Any]]] = {}
    for p in drawing["parts"]:
        drawn.setdefault(p["ref"], []).append(p)
    for part in spec["parts"]:
        for key in PART_INTENT:
            values = [p[key] for p in drawn.get(part["ref"], ()) if p.get(key)]
            if values and all(v == values[0] for v in values):
                part[key] = values[0]


def _home_net(net: dict[str, Any], nets: list[dict[str, Any]],
              by_pins: dict[frozenset, dict[str, Any]]) -> dict[str, Any] | None:
    """The one of KiCad's ``nets`` the drawn ``net`` is, or ``None``.

    The one with the same pins, else the only one of that name on any sheet
    (``SDA`` for ``mcu/SDA``). A name two of KiCad's nets have is no match: which of
    them a claim is about is not known. Nor is a namesake that shares no pin: KiCad
    named the drawn net after another of its labels, and that one is a different net.
    """
    pins = _pins(net)
    if pins in by_pins:
        return by_pins[pins]
    name = net["name"].replace("{slash}", "/")      # the file's spelling of a "/" in a label
    named = [n for n in nets if n["name"] == name or n["name"].endswith(f"/{name}")]
    return named[0] if len(named) == 1 and pins & _pins(named[0]) else None


def _carry_net_intent(drawing: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    """Copy :data:`NET_INTENT` onto KiCad's nets (:func:`_home_net`); return the
    drawn nets whose claims found no net."""
    by_pins = {_pins(n): n for n in spec["nets"]}
    lost = []
    for net in drawing["nets"]:
        home = _home_net(net, spec["nets"], by_pins)
        if home is None:
            if any(net.get(k) for k in NET_CLAIMS):
                lost.append(net["name"])
            continue
        for key in NET_INTENT:
            if net.get(key):
                home.setdefault(key, net[key])
    return lost


def _stamp(spec: dict[str, Any], *, nets_from: str, checked: bool,
           notes: list[str]) -> dict[str, Any]:
    spec.setdefault("_meta", {}).update(
        nets_from=nets_from, netlist_checked=checked, netlist_note="; ".join(notes) or None)
    return spec


def read_circuit(sch_path: Path | str) -> dict[str, Any]:
    """The spec a review of ``sch_path`` (a root ``.kicad_sch``) scores."""
    path = Path(sch_path)
    drawing = extract_multi_sheet_spec(path)
    try:
        nl = export_netlist(path)
    except RuntimeError as e:
        return _stamp(drawing, nets_from="drawing", checked=False, notes=[
            f"the nets were read from the drawing and NOT compared with KiCad's netlist ({e})"])

    check = netlist_check(drawing, nl)
    nets, parts = check["nets"], check["parts"]
    if parts["spec"] and not parts["kicad"]:
        return _stamp(drawing, nets_from="drawing", checked=False, notes=[
            ("the nets were read from the drawing and NOT compared with KiCad's netlist "
            f"(it lists no parts; the drawing has {parts['spec']})")])

    notes = pin_number_warnings(nets["ambiguous"])
    # kicad-cli exports the rest of the project without a word about these.
    gone = {f for f in sheet_files(path).values() if not (path.parent / f).is_file()}
    if gone:
        notes.append(f"{len(gone)} sheet file(s) are not on disk, so their parts and nets "
                     f"were NOT reviewed: {_names(gone)}")
    # Not ``check["exact"]``: the drawing lists a multi-unit part once per unit,
    # which fails the parts test on a sheet whose circuit was read right.
    if nets["identical"] == nets["kicad"] == nets["spec"] and not parts["missing_in_spec"]:
        return _stamp(drawing, nets_from="drawing", checked=True, notes=notes)

    spec = spec_from_netlist(path, nl)
    _carry_part_intent(drawing, spec)
    lost = _carry_net_intent(drawing, spec)
    notes.insert(0, (
        f"parts and nets are KiCad's netlist: the drawing read gave {nets['identical']} of its "
        f"{nets['kicad']} nets, {nets['spec'] - nets['identical']} net(s) KiCad does not have, "
        f"and missed {parts['missing_in_spec']} part(s)"
        + (", whose purpose and other intent fields were not read"
           if parts["missing_in_spec"] else "")))
    if lost:
        notes.append(f"driver / consumers / purpose / length_class of {len(lost)} drawn net(s) "
                     f"match no net of KiCad's and were NOT reviewed: {_names(lost)}")
    return _stamp(spec, nets_from="kicad", checked=True, notes=notes)
