"""#191 — the PWR_FLAGs Layer-2 motifs drop, reconciled across the whole sheet.

Each op-amp motif (``opamp_buffer``, ``opamp_sallen_key``, …) is written for one
stage on its own: it drops a ``power:PWR_FLAG`` on its V+ (and a dedicated V−)
rail, and one on its signal input, which it takes to be an external input with
no on-sheet driver. Each motif sees only its own match, so on a sheet with two
recognized op-amps those flags are wrong in two ways that KiCad's ERC reports as
``pin_to_pin`` ERRORS:

* two stages on one rail flag it twice, and two ``power_out`` pins on one net is
  an error (a synthesized order-4 Sallen-Key: two flags on VCC, two on VEE);
* stage 2's input is stage 1's output, so its "external input" flag sits on a net
  an op-amp ``output`` pin already drives (``ST1``).

Neither showed up while the filter synthesizer drew its op-amps as
``Conn_01x08`` connectors, because no op-amp motif could recognize them.

This runs once on the motifs' combined power symbols, before Layer 1 sees them:

* a flag goes when the net has an on-sheet driver, a part pin whose type is
  ``output`` or ``power_out``. A flag is ERC's stand-in for a driver, so the net
  needs none;
* of the flags left on one net, the first (motif order) is kept.

Glyphs that are not PWR_FLAGs are untouched. A sheet with neither defect gets its
list back unchanged, so its output is byte-identical.
"""
from __future__ import annotations

from collections.abc import Callable, Iterable

PWR_FLAG = "power:PWR_FLAG"

#: Pin types that drive a net, so a PWR_FLAG on it is a second driver.
DRIVER_PIN_TYPES = frozenset({"output", "power_out"})


def driven_nets(nets: Iterable, pin_type: Callable[[str, str], str | None]) -> set[str]:
    """Names of the nets on which some part pin is an ``output`` / ``power_out``.

    ``nets`` holds objects with ``name`` and ``nodes`` (``(ref, pad)`` pairs);
    ``pin_type(ref, pad)`` returns KiCad's electrical type, or None when unknown
    (an unknown pin never counts as a driver)."""
    out: set[str] = set()
    for net in nets:
        for ref, pad in net.nodes:
            try:
                typ = pin_type(ref, str(pad))
            except Exception:
                typ = None
            if typ in DRIVER_PIN_TYPES:
                out.add(net.name)
                break
    return out


def reconcile_motif_flags(power_symbols: list, driven: set[str]) -> tuple[list, list[dict]]:
    """``(kept, dropped)``: the motifs' power symbols with the bad flags removed.

    ``dropped`` names each removed flag's net and why (``"driven_net"`` or
    ``"duplicate"``), for the build's diagnostics."""
    kept: list = []
    dropped: list[dict] = []
    flagged: set[str] = set()
    for ps in power_symbols:
        if getattr(ps, "lib", None) != PWR_FLAG:
            kept.append(ps)
            continue
        if ps.net in driven:
            dropped.append({"net": ps.net, "reason": "driven_net"})
            continue
        if ps.net in flagged:
            dropped.append({"net": ps.net, "reason": "duplicate"})
            continue
        flagged.add(ps.net)
        kept.append(ps)
    return kept, dropped


def circuit_pin_type(circuit, catalog, lib_id_of: Callable) -> Callable[[str, str], str | None]:
    """``pin_type(ref, pad)`` over ``circuit``'s parts, via the symbol catalog."""
    parts = {p.ref: p for p in circuit.parts}

    def pin_type(ref: str, pad: str) -> str | None:
        part = parts.get(ref)
        if part is None:
            return None
        return catalog.pin_type(lib_id_of(part), pad)

    return pin_type
