"""Phase 17 D4 — stamp fixed hot-loop wiring onto a ``.kicad_pcb``.

Freerouting consumes ``(type fix)`` DSN wiring as *existing copper* and routes
the rest around it, but its SES output does **not** echo the fixed wiring
(verified: the fixed net drops out of the session). So to land the recommended
hot loop on the **final** board, the same :class:`~.dsn_si.FixedWire` /
:class:`~.dsn_si.FixedVia` geometry is stamped onto the ``.kicad_pcb`` as
**locked** tracks / vias. The orchestrator does both: inject into the DSN (so the
router avoids the loop) + stamp onto the routed board (so the loop is there).

Coordinates here are plain board mm (the same frame as the pads the geometry was
read from) — **no** y-negation (that is the DSN frame's convention only).
"""
from __future__ import annotations

import contextlib
import contextvars
import logging
import uuid as _uuid
from pathlib import Path
from typing import Any

from silkrein.core.analysis.pdn_parse import _loads_board_text, _net_ref_tokens, _quote_net
from silkrein.core.authoring.board_record import write_text

logger = logging.getLogger(__name__)

_NS = _uuid.UUID("7f6e5d4c-3b2a-1908-0716-253443525170")  # stable D4 namespace

# SR-2066: where :func:`stamp_fixed_wiring_file` files the copper it could not stamp
# while a :func:`collect_skipped_nets` block is open (``None`` ⇒ nobody is asking).
_SKIP_SINK: contextvars.ContextVar = contextvars.ContextVar(
    "fixed_wiring_skip_sink", default=None)


@contextlib.contextmanager
def collect_skipped_nets():
    """Collect what every :func:`stamp_fixed_wiring_file` call inside the block
    did NOT stamp because the board carries no such net (SR-2066).

    Yields a list that fills with ``{"pcb", "net", "wires", "vias"}`` records —
    one per call and skipped net. ``pcb`` is the file stamped, so a caller whose
    generators also stamp throwaway DRC-probe copies can keep the records of the
    board it ships (:func:`skipped_on`). For the many call sites that have no
    result of their own to report through (the build's recipe stamps)."""
    sink: list = []
    token = _SKIP_SINK.set(sink)
    try:
        yield sink
    finally:
        _SKIP_SINK.reset(token)


def skipped_on(records, pcb_path) -> list:
    """``records`` of :func:`collect_skipped_nets` for ONE board, merged per net:
    ``[{"net", "wires", "vias"}, …]`` in first-skipped order."""
    want = str(Path(pcb_path))
    return _merge_skipped(r for r in records if r.get("pcb") == want)


def _merge_skipped(records) -> list:
    out: dict = {}
    for r in records:
        e = out.setdefault(r["net"], {"net": r["net"], "wires": 0, "vias": 0})
        e["wires"] += r["wires"]
        e["vias"] += r["vias"]
    return list(out.values())


def skipped_warning(skipped, what: str = "fixed wiring") -> str | None:
    """One line naming the copper that was asked for and not stamped, or ``None``."""
    if not skipped:
        return None
    parts = ", ".join(
        f"{'<no net>' if e['net'] is None else e['net']} "
        f"({e['wires']} wire(s), {e['vias']} via(s))" for e in skipped)
    return (f"{what} NOT stamped — the board carries no such net: {parts}. "
            "That copper is absent from the board")


def _det_uuid(seed: str) -> str:
    return str(_uuid.uuid5(_NS, seed))


def _net_tokens(pcb_text: str) -> dict[str, str]:
    """``net name → (net …) payload`` for every net the board carries, in the
    board's own dialect — the id where a ``(net N "name")`` table declares it,
    the quoted name on a table-less KiCad 10 / post-SES board. One reader for
    both (:func:`pdn_parse._net_ref_tokens`, SR-1905) instead of a table regex
    plus a literal ``(net "name")`` text probe."""
    return _net_ref_tokens(_loads_board_text(pcb_text))


def _g(obj: Any, attr: str, default=None):
    return obj.get(attr, default) if isinstance(obj, dict) else getattr(obj, attr, default)


def _segment(x1, y1, x2, y2, width, layer, net_tok) -> str:
    u = _det_uuid(f"seg/{net_tok}/{x1:.4f}/{y1:.4f}/{x2:.4f}/{y2:.4f}/{layer}")
    return (
        f"\t(segment\n"
        f"\t\t(start {x1:.4f} {y1:.4f})\n"
        f"\t\t(end {x2:.4f} {y2:.4f})\n"
        f"\t\t(width {width:g})\n"
        f'\t\t(layer "{layer}")\n'
        f"\t\t(locked yes)\n"
        f"\t\t(net {net_tok})\n"
        f'\t\t(uuid "{u}")\n'
        f"\t)"
    )


def _via(x, y, size, drill, layers, net_tok, micro=False) -> str:
    u = _det_uuid(f"via/{net_tok}/{x:.4f}/{y:.4f}")
    # A laser microvia spans a single adjacent layer pair (e.g. F.Cu↔In1.Cu) — the
    # only manufacturable form for a sub-mechanical-drill (0.15 mm) via-in-pad
    # escape. KiCad serializes the type as a BARE token right after ``(via`` —
    # ``(via micro …)`` (cf. PCB_VIA::Format; ``blind`` for blind/buried, nothing
    # for a through-via) — NOT a ``(type …)`` sub-expr. KiCad then DRC-checks it
    # against min_microvia_diameter/drill instead of the through-hole minimum.
    head = "\t(via micro\n" if micro else "\t(via\n"
    return (
        f"{head}"
        f"\t\t(at {x:.4f} {y:.4f})\n"
        f"\t\t(size {size:g})\n"
        f"\t\t(drill {drill:g})\n"
        f'\t\t(layers "{layers[0]}" "{layers[1]}")\n'
        f"\t\t(locked yes)\n"
        f"\t\t(net {net_tok})\n"
        f'\t\t(uuid "{u}")\n'
        f"\t)"
    )


def _net_token(name: "str | None", name_to_id: dict) -> "str | None":
    """The ``(net …)`` payload for copper on net ``name`` — the numeric id when
    the board carries the classic ``(net N "name")`` table, else the name-only
    ``"name"`` form pcbnew writes after an SES import.

    ⚠ The numeric-only lookup was a **silent no-op on every routed board**: the
    ``import_ses`` worker re-saves the file with name-form net references and NO
    numeric table, so ``stamp_fixed=True`` stamped nothing post-import and every
    strategic via (thermal field / return vias / wide-net vias) was missing from
    every routed capstone — the bulk of the "Freerouting refusal set" (the GND
    class) was this bug, not the router. Found 2026-06-10; see
    design/phase17_freerouting_closure_plan_2026-06-10.md.
    """
    if name is None:
        return None
    if name in name_to_id:
        return str(name_to_id[name])
    return f'"{name}"'


def stamp_fixed_wiring(
    pcb_text: str,
    wires: "list",
    vias: "list",
    *,
    via_size_mm: float = 0.6,
    via_drill_mm: float = 0.3,
    via_layers: tuple[str, str] = ("F.Cu", "B.Cu"),
    via_micro: bool = False,
    skipped: list | None = None,
) -> str:
    """Return ``pcb_text`` with ``wires`` / ``vias`` appended as locked copper.

    A multi-vertex wire becomes one ``(segment …)`` per leg. A net the board
    does not carry is skipped (can't assign copper to an unknown net) — and
    REPORTED (SR-2066): the skip is logged, and a caller that passes a list as
    ``skipped`` gets one ``{"net", "wires", "vias"}`` record appended per
    skipped net (``net`` is ``None`` for copper that named no net). The return
    value is unchanged, so no existing caller sees a difference.
    Empty inputs ⇒ the text is returned unchanged (default-off byte-identical).
    """
    wires = list(wires or [])
    vias = list(vias or [])
    if not wires and not vias:
        return pcb_text
    tokens = _net_tokens(pcb_text)
    missed: list = []

    def _tok(name):
        # Only stamp onto a net the board actually carries (don't invent
        # copper on an unknown net) — ``tokens`` has no entry for one.
        return None if name is None else tokens.get(name)

    blocks: list[str] = []
    for w in wires:
        net_tok = _tok(_g(w, "net"))
        if net_tok is None:
            missed.append({"net": _g(w, "net"), "wires": 1, "vias": 0})
            continue
        pts = _g(w, "points") or []
        layer = _g(w, "layer", "F.Cu")
        width = float(_g(w, "width_mm", 0.25))
        for (x1, y1), (x2, y2) in zip(pts, pts[1:]):
            blocks.append(_segment(x1, y1, x2, y2, width, layer, net_tok))
    for v in vias:
        net_tok = _tok(_g(v, "net"))
        if net_tok is None:
            missed.append({"net": _g(v, "net"), "wires": 0, "vias": 1})
            continue
        x, y = _g(v, "at_mm")
        blocks.append(_via(x, y, via_size_mm, via_drill_mm, via_layers, net_tok,
                           micro=via_micro))
    if missed:
        missed = _merge_skipped(missed)
        logger.warning(skipped_warning(missed))
        if skipped is not None:
            skipped.extend(missed)
    if not blocks:
        return pcb_text
    body = "\n".join(blocks) + "\n"
    # Insert before the final top-level ')'.
    idx = pcb_text.rstrip().rfind(")")
    return pcb_text[:idx] + body + pcb_text[idx:]


def stamp_fixed_wiring_file(pcb_path: "str | Path", wires, vias, *,
                            skipped: list | None = None, **kw) -> bool:
    """Stamp fixed wiring onto a ``.kicad_pcb`` on disk. Returns ``changed``.

    ``skipped`` as in :func:`stamp_fixed_wiring` (SR-2066); the same records also
    reach an open :func:`collect_skipped_nets` block, tagged with this file."""
    p = Path(pcb_path)
    original = p.read_text()
    missed: list = []
    out = stamp_fixed_wiring(original, wires, vias, skipped=missed, **kw)
    if missed:
        if skipped is not None:
            skipped.extend(missed)
        sink = _SKIP_SINK.get()
        if sink is not None:
            sink.extend({"pcb": str(p), **e} for e in missed)
    if out != original:
        write_text(p, out)
        return True
    return False


def _zone_block(net_tok, net_name, layer, outline, *, island_removal_mode,
                pad_clearance_mm, min_thickness_mm, priority) -> str:
    """One ``(zone …)`` block in the board's own dialect. ``net_tok`` follows
    :func:`_net_token`: a numeric id gets the classic ``(net N)`` +
    ``(net_name "X")`` pair; the name-form token (post-SES boards have no
    numeric net table) is written as ``(net "X")`` alone — both measured to
    refill/DRC correctly (2026-06-12)."""
    xy = " ".join(f"(xy {x:.4f} {y:.4f})" for x, y in outline)
    u = _det_uuid(f"zone/{net_name}/{layer}/{xy}")
    if net_tok.startswith('"'):
        net_lines = f"\t\t(net {net_tok})\n"
    else:
        net_lines = f"\t\t(net {net_tok})\n\t\t(net_name \"{net_name}\")\n"
    prio = f"\t\t(priority {priority})\n" if priority else ""
    return (
        f"\t(zone\n"
        f"{net_lines}"
        f'\t\t(layer "{layer}")\n'
        f'\t\t(uuid "{u}")\n'
        f"\t\t(hatch edge 0.5)\n"
        f"{prio}"
        f"\t\t(connect_pads yes\n\t\t\t(clearance {pad_clearance_mm:g})\n\t\t)\n"
        f"\t\t(min_thickness {min_thickness_mm:g})\n"
        f"\t\t(fill yes\n"
        f"\t\t\t(thermal_gap 0.5)\n"
        f"\t\t\t(thermal_bridge_width 0.5)\n"
        f"\t\t\t(island_removal_mode {island_removal_mode})\n"
        f"\t\t)\n"
        f"\t\t(polygon\n\t\t\t(pts\n\t\t\t\t{xy}\n\t\t\t)\n\t\t)\n"
        f"\t)"
    )


def stamp_zone_pours(pcb_text: str, pours) -> str:
    """Append copper-pour zones to a board — the POST-ROUTE pour path.

    Measured 2026-06-12 (phase 17 s14-s15, rounds 7-11): KiCad fill is
    subtractive (it voids around existing copper with clearance), so a pour
    stamped AFTER routing is DRC-safe by construction and Freerouting never
    saw it as an obstacle — both DSN zone pathologies (whole-outline
    obstacle walls, island fragments confusing the router) are bypassed.
    This is the classic "pour ground last" workflow. The caller must
    ``refill_zones`` afterwards — an unfilled zone is copper-invisible to
    DRC and the graders.

    ``pours``: dicts (or attribute objects) with ``net``, ``layer``,
    ``outline`` (≥3 ``(x, y)`` points), optional ``island_removal_mode``
    (default 0 = auto-drop isolated fill islands instead of minting
    unconnected items — right for floods; use 1 for an island whose
    fragmentation you want DRC to REPORT), ``pad_clearance_mm`` (0.15),
    ``min_thickness_mm`` (0.25), ``priority``.
    """
    tokens = _net_tokens(pcb_text)
    blocks = []
    for p in pours:
        net = _g(p, "net")
        outline = list(_g(p, "outline") or [])
        if net is None or len(outline) < 3:
            raise ValueError(f"zone pour needs net + >=3 outline points: {p}")
        # A pour may be the first copper on its net: fall back to the name form.
        tok = tokens.get(net) or _quote_net(net)
        blocks.append(_zone_block(
            tok, net, _g(p, "layer", "F.Cu"), outline,
            island_removal_mode=_g(p, "island_removal_mode", 0),
            pad_clearance_mm=_g(p, "pad_clearance_mm", 0.15),
            min_thickness_mm=_g(p, "min_thickness_mm", 0.25),
            priority=_g(p, "priority")))
    if not blocks:
        return pcb_text
    idx = pcb_text.rstrip().rfind(")")
    return pcb_text[:idx] + "\n".join(blocks) + "\n" + pcb_text[idx:]


def stamp_zone_pours_file(pcb_path: "str | Path", pours) -> bool:
    """Stamp post-route pours onto a ``.kicad_pcb`` on disk. Returns
    ``changed``. Refill afterwards (``KiCadCli().refill_zones``)."""
    p = Path(pcb_path)
    original = p.read_text()
    out = stamp_zone_pours(original, pours)
    if out != original:
        write_text(p, out)
        return True
    return False
