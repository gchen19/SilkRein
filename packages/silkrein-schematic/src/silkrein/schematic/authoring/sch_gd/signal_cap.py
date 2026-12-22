"""Which ground-referenced caps are on a signal path, not on a supply.

``decoupler_snap._looks_like_decoupler`` takes ANY 2-pin cap with a pin on
GND, so the ``decoupler`` motif used to claim an RC low-pass's shunt cap (R1
from VIN to IN_FILT, C2 from IN_FILT to GND, IN_FILT on an op-amp's +IN) and
pose it at the op-amp's input pin as if it bypassed a supply. The motif audit
already names that slip (``decoupler_on_signal_cap``, an error when the cap's
node reaches another passive); :func:`signal_path_caps` is a narrower form of
that test, run BEFORE the motif poses, so the motif declines the cap instead.

The test, per un-roled cap the heuristic would take:

* its non-ground net is **not a supply**: no rail name (``power_symbol_for``,
  the audit's supply-name pattern), no op-amp V± pin, and no ``power_in`` /
  ``power_out`` pin on it (an auto-named net feeding a chip's VDD pin is a
  supply whatever it is called), and
* that net **reaches another 2-pin passive** — a filter node. A cap whose node
  reaches only IC / connector pins (a 555's CV, a reference's NR pin) is
  pin-local; the decoupler pose suits it, so it is left alone, as the audit
  leaves it at a warning, and
* that net **feeds an op-amp input**: a pin named ``+`` / ``-`` and typed
  ``input`` (an op-amp's or a comparator's ±IN, the motif audit's roles).
  Topology alone is not enough: a vendor-extracted board's symbols type every
  IC pin ``passive``, so a buck's ``PVIN1`` / ``VOUT1`` (a cap bank, an
  inductor, a feedback divider) read as filter nodes, and a charger's
  ``+BATT`` carries a regulator ``IN`` pin its symbol types ``input``. An RC on
  an enable or reset pin is a signal cap too, but it is left as it was: its
  pose is the reset / POR motifs' business, and the corpus goldens carry it.

A cap the spec gives ``role: "decoupling"`` is never declined: the caller said.
"""
from __future__ import annotations

_SUPPLY_PIN_TYPES = frozenset({"power_in", "power_out"})
_SIGNAL_INPUTS = frozenset({"in+", "in-"})


def signal_path_caps(circuit, catalog, candidates) -> frozenset[str]:
    """The refs among ``candidates`` (caps the decoupler heuristic took) whose
    non-ground net is a signal-path node rather than a supply."""
    cands = [str(r) for r in candidates]
    if not cands:
        return frozenset()
    # Late import: motif_audit imports the layer2 templates' helpers.
    from ._util import _is_ground, _lib_id
    from .motif_audit import _Netlist, _pin_role

    nl = _Netlist(circuit, catalog)

    def pin_kinds(net: str) -> set:
        """The net's pin electrical types, plus each op-amp pin's role."""
        kinds = set()
        for ref, pad in nl.nodes.get(net, ()):
            part = nl.parts.get(ref)
            if part is None:
                continue
            lib = _lib_id(part)
            try:
                kinds.add(catalog.pin_type(lib, pad))
            except Exception:
                continue
            kinds.add(_pin_role(catalog, lib, pad))
        return kinds

    out = set()
    for ref in cands:
        nets = {n for (r, _p), n in nl.net_of.items() if r == ref}
        sig = [n for n in nets if not _is_ground(n)]
        if len(sig) != 1:
            continue
        net = sig[0]
        if nl.is_rail(net):
            continue
        others = {r for r, _p in nl.nodes.get(net, ()) if r != ref}
        if not others & set(nl.passive):
            continue                      # pin-local (a 555's CV)
        kinds = pin_kinds(net)
        if kinds & _SUPPLY_PIN_TYPES:
            continue                      # feeds a power pin: a supply
        if kinds & _SIGNAL_INPUTS:
            out.add(ref)
    return frozenset(out)


def net_has_sheet_driver(nodes, part_at: dict, catalog, skip=()) -> bool:
    """True when a pin of ``nodes`` other than ``skip`` drives the net for ERC
    (a passive, an output, a power_out ...), i.e. the net does not need a
    PWR_FLAG to stand in for an off-sheet driver.

    An op-amp motif flags its +IN net because an interface input has no driver
    on the sheet. An RC filter's node does have one — the filter's own R — and
    a flag there is a power glyph on a signal net."""
    from ..sch.pwr_flag_completeness import net_signal_drive_counts
    from ._util import _lib_id

    skip = {(str(r), str(p)) for r, p in skip}

    def pin_type_of(ref: str, pad: str):
        part = part_at.get(ref)
        if part is None:
            return None
        try:
            return catalog.pin_type(_lib_id(part), pad)
        except Exception:
            return None

    rest = [(str(r), str(p)) for r, p in nodes if (str(r), str(p)) not in skip]
    return net_signal_drive_counts(rest, pin_type_of)[1] > 0
