"""i2c_pullup_pair motif (SR-391) — the equal-valued SDA/SCL pull-up pair.

SR-391 calls this "mostly an arbitration problem, not a drawing problem":
two resistors to a rail are also SPI idle pulls, GPIO pulls, a strap pair
(SR-387) and CAN bias. The discriminators, all REQUIRED (issue spec):

* both nets terminate on the SAME anchor's SR-385 ``i2c``-role pins (SDA +
  SCL by pin name — the DON'T-FIRE contract; net names alone are the
  deliberately-declined weaker signal, see below);
* one 2-pin pull-up R per net, both to the SAME rail;
* EQUAL values (compared through ``parse_quantity`` so ``4k7`` == ``4.7k``;
  unparseable values must match as strings).

REACHABILITY, not adjacency (SR-391's scoping constraint): pull-ups often
live at the peripheral, so the bus nets may carry any number of OTHER
IC/connector pins — per-net strictness is {anchor i2c pin, exactly one
pull-up R, 0..N other non-passive pins}. A second R, a cap, or any 2-pin
passive on the bus declines (a series/filter element changes the network).

NET-NAME FALLBACK DECLINED, deliberately: ``i2c_bidir_ports`` (bare
``Conn_01x05``, no pin names, SDA/SCL as net names only) stays exactly
where it is today — owned by the ``pullup_column`` LEVER (rank 11), whose
recorded combo already pins its fan. Its selector is knowingly held red
pending a fidelity pass (ci_deselect STATIC list), so its emission must
not move. The SR-104 precedent (comparator_open_drain_pullup shipped as a
recognizer with the lever untouched) is followed here for the same
reason; ``detectors._open_drain_pullup``'s docstring punts exactly this
question to SR-391, and this module is the answer: role-anchored pairs get
a Primitive, nameless fans keep the lever.

Emission — MEASURED-DECLINED; this ships RECOGNIZER-ONLY (the SR-386-v3 /
SR-104 precedent). The candidate pose (position-only side-by-side pair, the
decoupler pattern — deliberately no wires/labels/handled nets so the
Scope-D port tier keeps the bus nets) was A/B-measured and LOSES both
places it fires:

    bq25622_charger (live carrier, recorded combo): (0,0,10,14) -> (3,1,11,15)
    i2c_pullup_pair (own fixture):                  (0,0,8,3)   -> (0,0,9,7)

Overriding two Rs inside an already-solved dense layout perturbs the
whole downstream solve — the exact cascade class the bootstrap_cap (forced-only since SR-2842) /
fb_divider / compensation_network levers document, and why those are
selector-gated levers rather than default-on poses. ``emit`` therefore
returns an empty ``LocalLayout``: detection meta (the pair, the rail, the
per-lane pull-ups) is the product — the strap-conflict-lint family and a
future selector-gated pose lever consume it. ``i2c_bidir_ports`` measured
byte-identical with the recognizer registered ((0,0,5,7) both ways).
"""
from __future__ import annotations

from typing import Optional

from ..ir import LocalLayout, PinRef
from .por_rc import _C_SYMS, _OTHER_PASSIVE_SYMS, _R_SYMS, _SW_SYMS, _is_rail
from .primitive import Match, Primitive, TemplateContext, register


#: units a resistor value may carry and still be read as ohms ("" = none).
_OHM_UNITS = frozenset({"", "r", "ohm", "ohms"})


def _norm_value(value: Optional[str]):
    """Comparable resistor value: ohms as :func:`kicad_mcp.component_values.parse`
    reads them — the repo's one value reader (SR-2615, SR-2635), so ``M`` is mega
    and ``m`` is milli (``1m`` != ``1M``), and RKM infix folds (``4k7`` ==
    ``4.7k`` == ``4700``; ``100R``; ``2M2``). A value that reader cannot read,
    or that carries a non-ohm unit, falls back to the upper-cased string: two
    unparseable values must still be EQUAL strings to pair."""
    from silkroute.core.component_values import parse

    text = (value or "").strip()
    got = parse(text)
    if got is not None and got.unit in _OHM_UNITS:
        return ("ohm", round(got.value, 9))
    return ("s", text.replace("Ω", "").upper())


class I2cPullupPairPrimitive:
    """Equal-valued SDA/SCL pull-up pair on i2c-role nets (paired pose)."""

    name = "i2c_pullup_pair"

    def detect(self, ctx: TemplateContext) -> list[Match]:
        from silkroute.core.authoring.sch.pin_roles import (
            normalize_pin_segments, pin_roles as pin_roles_of)
        from ...sch.power_symbols import power_symbol_for

        circuit = ctx.circuit
        nets = list(getattr(circuit, "nets", []) or [])
        parts_by_ref = {p.ref: p for p in getattr(circuit, "parts", [])}
        if not nets or not parts_by_ref:
            return []

        sym_of = {r: (ctx.symbol_of(r) or "") for r in parts_by_ref}
        net_nodes: dict[str, list[tuple[str, str]]] = {}
        pin_count: dict[str, int] = {}
        for net in nets:
            net_nodes[net.name] = list(net.nodes)
            for ref, _pad in net.nodes:
                pin_count[ref] = pin_count.get(ref, 0) + 1

        def kind(ref: str) -> Optional[str]:
            s = sym_of.get(ref, "")
            if s in _R_SYMS:
                return "R"
            if s in _C_SYMS:
                return "C"
            if s in _OTHER_PASSIVE_SYMS:
                return "L"
            if s in _SW_SYMS:
                return "SW"
            return None

        def nets_of(ref: str) -> list[str]:
            return [n for n, nodes in net_nodes.items()
                    if any(r == ref for r, _ in nodes)]

        out: list[Match] = []
        claimed: set[str] = set()
        for aref in sorted(parts_by_ref):
            sym = sym_of.get(aref, "")
            if not sym or kind(aref) is not None:
                continue
            try:
                pads = ctx.catalog.pin_numbers(sym)
            except Exception:
                continue

            # The anchor's SDA and SCL pins, by name segment within the
            # i2c role (the role alone can't split the pair).
            sda_pad = scl_pad = None
            for pad in pads:
                if "i2c" not in pin_roles_of(ctx.catalog, sym, pad):
                    continue
                try:
                    segs = normalize_pin_segments(ctx.catalog.pin_name(sym, pad))
                except Exception:
                    continue
                if "SDA" in segs and sda_pad is None:
                    sda_pad = pad
                elif "SCL" in segs and scl_pad is None:
                    scl_pad = pad
            if sda_pad is None or scl_pad is None:
                continue

            # Per-net: {anchor pin, exactly one 2-pin pull-up R to a rail,
            # 0..N other non-passive pins} — reachability, not adjacency.
            def lane(pad: str) -> Optional[dict]:
                bnet = next((n for n, nodes in net_nodes.items()
                             if any(r == aref and p == pad for r, p in nodes)),
                            None)
                if bnet is None or power_symbol_for(bnet):
                    return None
                rref = None
                for mref, mpad in net_nodes[bnet]:
                    if mref == aref:
                        if mpad != pad:
                            return None
                        continue
                    k = kind(mref)
                    if k == "R" and pin_count.get(mref, 0) == 2:
                        if rref is not None:
                            return None      # second R: divider/series net
                        rnets = nets_of(mref)
                        far = next((n for n in rnets if n != bnet), None)
                        if len(rnets) != 2 or far is None \
                                or not _is_rail(far, power_symbol_for):
                            return None      # R not a clean pull to a rail
                        rref = mref
                        rail = far
                        r_bus_pad = mpad
                    elif k is not None:
                        return None          # cap/series passive/switch
                if rref is None or rref in claimed:
                    return None
                return {"net": bnet, "r_ref": rref, "rail": rail,
                        "r_bus_pad": r_bus_pad,
                        "r_rail_pad": next(p for r, p in net_nodes[rail]
                                           if r == rref)}

            sda = lane(sda_pad)
            scl = lane(scl_pad)
            if sda is None or scl is None or sda["r_ref"] == scl["r_ref"]:
                continue
            if sda["rail"] != scl["rail"]:
                continue                     # split rails: not the pair
            v_sda = _norm_value(getattr(parts_by_ref[sda["r_ref"]], "value", None))
            v_scl = _norm_value(getattr(parts_by_ref[scl["r_ref"]], "value", None))
            if v_sda != v_scl:
                continue                     # value equality is REQUIRED

            claimed.update({sda["r_ref"], scl["r_ref"]})
            out.append(Match(
                primitive_name=self.name,
                anchor=PinRef(aref, sda_pad),
                member_refs=(sda["r_ref"], scl["r_ref"]),
                meta={
                    "anchor_ref": aref, "sda_pad": sda_pad, "scl_pad": scl_pad,
                    "sda": sda, "scl": scl, "rail": sda["rail"],
                },
            ))
        return out

    def emit(self, match: Match, ctx: TemplateContext) -> LocalLayout:
        # MEASURED-DECLINED pose — recognizer-only, see the module
        # docstring for the A/B numbers. Returning an empty LocalLayout
        # keeps the emission byte-identical to pre-SR-391 everywhere while
        # the detection meta ships (apply_templates still records the
        # match in the engaged report).
        return LocalLayout()


_i2c_pullup_pair: Primitive = register(I2cPullupPairPrimitive())
