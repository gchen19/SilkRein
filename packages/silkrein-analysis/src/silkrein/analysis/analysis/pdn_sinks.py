"""Rail-sink auto-discovery for the DC PDN analyzer (SR-653).

``analyze_pdn`` / ``analyze_all_power_rails`` are defined on *explicit* sink
identities — ``{ref, pad, current_a}``. That is the right primitive when the
caller knows the board, and it stays untouched. It is unusable when the caller
does **not** know the board: an eval rubric grading a design the *agent* laid
out cannot name pads, because the refdes and pad numbers were chosen at
emission time. Any hard-coded sink list is then either wrong or vacuous.

This module closes that gap. Give it a **net pattern** and a **current**, and it
returns a ready-to-analyze ``PDNLoad`` dict per matching rail, plus the full
per-pad classification that produced it.

What counts as a load pad
-------------------------

This is the load-bearing definition, so it is stated here rather than buried in
the code, and it is reported back on every call as ``rails[i]["pads"]`` — a row
per pad on the rail with its ``role`` and the ``reason`` for that role.

``strategy="consumers"`` (default) — **a load pad is a pad whose schematic pin
is annotated as a power input.** Concretely: 12a's :func:`annotate` tagged the
pin ``power_in`` (see :data:`LOAD_PIN_FUNCTIONS`). This is the same signal
``build_power_tree`` already counts as a rail's ``consumer_count``, so
discovery agrees with the power tree by construction. Everything else on the
rail is excluded, and the exclusions are the interesting part:

* **Capacitors are not DC loads.** A decoupling or bulk cap sits on the rail
  and carries no steady-state current, so treating it as a sink would both
  invent a load and dilute the stated total. The ``power_in`` whitelist drops
  them because a capacitor pin is ``passive``, never ``power_in``.
* **Series pass elements are not loads.** An inductor, ferrite, or fuse in the
  rail's own supply path carries the *full* rail current through both pads;
  calling one pad a sink double-counts the current it is delivering.
* **``power_out`` pins are sources, not loads** — the regulator output that
  produces the rail, or a load switch's output pin.
* **Sense / feedback / pull resistors** draw microamps through a
  high-impedance divider. They are DC loads in the strictest sense and
  arithmetically noise; including them would hand a real load's share of the
  current to a 10 kΩ resistor.
* **Test points, fiducials, and mounting pads** are not loads.
* The rail's own **source pad** is never a sink.

The schematic is the same-stem ``.kicad_sch`` beside the board's project; for
the ``<stem>.routed.kicad_pcb`` that ``autoroute`` writes it is the origin's
``<stem>.kicad_sch`` (``core.schematic.origin_schematic``), reported as
``schematic``. When the board has no schematic to annotate — a bare ``.kicad_pcb``
handed to the analyzer — the fallback is a refdes-prefix rule
(:data:`LOAD_REF_PREFIXES`: ICs and connectors/headers, which is where power
actually leaves a rail). It is strictly weaker than the pin annotation, so it
is reported as ``discovery_method: "refdes_prefix"`` and warned about rather
than silently substituted.

``strategy="worst_case_pad"`` — **the electrically most distant pad on the rail
is treated as the single sink.** This is not a consumer inventory and does not
pretend to be one; it answers a different, narrower question: *if the whole
stated rail current were drawn at the remotest point of this copper, would the
drop stay inside budget?* Its value is that it cannot be vacuous — every
routed rail has a farthest pad — which makes it the right mode for grading a
board whose loads are off-board (a regulator board whose 5 V goes out through a
terminal, or out through nothing at all). "Most distant" is measured in
**resistance**, not millimetres: discovery runs one zero-current probe solve
over every candidate pad and takes the highest source→pad resistance, so the
answer is the analyzer's own number rather than a geometric guess.

Current distribution
--------------------

* ``per_load_current_a`` — every discovered load draws this. No arithmetic.
* ``total_current_a`` — the stated total is split across the discovered loads.
  ``distribution="per_component"`` (default) splits **per component**, then
  divides a component's share equally across *its* pads on the rail. This is
  the physical model: a QFN with five VDD pads does not draw five times what a
  single-VDD part draws — it draws its share, spread over its five pads.
  ``distribution="per_pad"`` splits equally over pads instead, which
  over-weights multi-pad parts and exists only for callers who want it.
* ``current_hints`` — ``{pattern: current_a}``, matched against each load
  component's **refdes and value** (so ``{"U1": 1.2}`` and
  ``{"(?i)stm32": 1.2}`` both work). A hinted component takes its hint
  outright; ``total_current_a``, if also given, distributes only the
  **remainder** across the unhinted loads. Hints summing past the total is an
  error, not a clamp.

Loud failure
------------

The failure mode this module exists to avoid is a silent pass, so every way of
finding nothing is an error carrying the board's actual net list:

* the pattern matches no net on the board,
* a matched rail yields **zero** load pads,
* a load ends up with no current stated (no hint, no total, no per-load).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

# Pin functions (12a ``annotate``) that make a pad a DC load. ``power_in`` is
# the only one: it is what ``build_power_tree`` counts as a consumer.
LOAD_PIN_FUNCTIONS: tuple[str, ...] = ("power_in",)

# Refdes prefixes treated as consumers when no schematic annotation exists.
# ICs/modules and connectors/headers — the two places DC power actually leaves
# a rail. Deliberately NOT R/C/L/FB (bypass, series pass, high-Z sense), not
# D/Q (protection and series switches far more often than loads), not TP/FID/H.
LOAD_REF_PREFIXES: tuple[str, ...] = ("U", "J", "P", "M", "K")

# Refdes prefixes that can originate a rail, for the PCB-only source fallback.
# Ordered: a regulator/IC output beats a connector beats a battery.
SOURCE_REF_PREFIXES: tuple[str, ...] = ("U", "J", "P", "BT")

_TOL_A = 1e-9


@dataclass(frozen=True)
class _PadRow:
    ref: str
    pad: str
    role: str          # source | load | excluded
    reason: str
    pin_function: str | None = None

    def to_dict(self) -> dict:
        out = {"ref": self.ref, "pad": self.pad, "role": self.role,
               "reason": self.reason}
        if self.pin_function is not None:
            out["pin_function"] = self.pin_function
        return out


def _refdes_prefix(ref: str) -> str:
    """``"U12"`` → ``"U"``; ``"TP3"`` → ``"TP"``."""
    m = re.match(r"^([A-Za-z_]+)", ref)
    return m.group(1) if m else ref


def _ref_sort_key(ref: str) -> tuple[str, int, str]:
    """Natural refdes order so ``U2`` sorts before ``U10``."""
    m = re.match(r"^([A-Za-z_]+)(\d+)", ref)
    if m:
        return (m.group(1), int(m.group(2)), "")
    return (_refdes_prefix(ref), 0, ref)


def _footprint_values(doc: list) -> dict[str, str]:
    """``{refdes: value}`` from the PCB's footprint properties.

    Used only by ``current_hints``, which matches on refdes *or* value so a
    caller can say "the STM32 draws 120 mA" without knowing it became ``U3``.
    """
    from silkrein.core import sexpr
    out: dict[str, str] = {}
    for fp in sexpr.find_all(doc, "footprint"):
        ref = value = None
        for prop in sexpr.find_all(fp, "property"):
            if len(prop) < 3:
                continue
            if str(prop[1]) == "Reference":
                ref = str(prop[2])
            elif str(prop[1]) == "Value":
                value = str(prop[2])
        if ref:
            out[ref] = value or ""
    return out


def _net_graph(pcb_path: Path):
    """Annotated 12a NetGraph for the board's sibling project, or ``None``.

    ``None`` is the honest answer for a bare ``.kicad_pcb`` with no project /
    schematic beside it — the caller degrades to the refdes rule and says so.
    """
    from .pdn import _project_companion_path
    pro = _project_companion_path(Path(pcb_path))
    if pro is None:
        return None
    try:
        from silkrein.core.schematic import describe_project

        from .annotate import annotate
        from .graph import NetGraph
        graph = NetGraph.from_describe(describe_project(pro))
        annotate(graph)
    except Exception:
        return None
    else:
        return graph


def _compile_or_literal(pattern: str) -> tuple[re.Pattern, str | None]:
    """``pattern`` as a regex, or — when it is not one — as the literal text.

    Returns ``(compiled, regex_error)``; ``regex_error`` is None for a valid
    regex. ``+3V3`` is the commonest rail name there is and not a regex
    ("nothing to repeat"), so a string that does not compile is read as the
    text the caller typed (``re.escape``) rather than raised (#160).
    """
    try:
        return re.compile(pattern), None
    except re.error as exc:
        return re.compile(re.escape(pattern)), str(exc)


PATTERN_MODES = ("regex", "exact_name", "literal")


def _resolve_net_pattern(
    pattern: str, names: list[str], mode: str | None = None,
) -> tuple[list[str], str, str | None]:
    """Caller pattern → ``(net names, mode, regex_error)``.

    ``mode`` is the reading the caller asked for, or None to pick one. The
    returned mode says how the pattern was read:

    * ``"exact_name"`` — the string IS a net name on the board; that net
      alone is returned. With no ``mode`` given **this reading wins**: a
      caller who types ``VOUT`` on a board with ``VOUT`` and ``VOUT_FB``
      named a net, and gets ``VOUT`` — not both. It is also what makes
      ``+3V3`` (not a regex: "nothing to repeat") and ``/power/+3V3`` (a
      regex meaning "one or more slashes") usable as typed.
    * ``"regex"`` — ``re.search``, exactly as
      ``evals/grade.py::_resolve_nets`` does (author flags like ``(?i)``
      apply). With no ``mode`` given it is the reading of any string that is
      not a whole net name and compiles. Asked for explicitly, ``VOUT``
      matches ``VOUT`` *and* ``VOUT_FB``, and a string that does not compile
      matches nothing (no fallback to literal).
    * ``"literal"`` — the escaped text is searched for, so ``+3V3`` finds
      ``/power/+3V3``. With no ``mode`` given it is the reading of a string
      that is neither a whole net name nor a regex.

    ``regex_error`` is the ``re.error`` text when the pattern did not compile
    and that mattered (auto mode fell through to ``literal``, or ``regex``
    was asked for), else None. An empty list with a ``regex_error`` is the
    "neither a pattern nor a net" case the caller reports.
    """
    if mode == "exact_name" or (mode is None and pattern in names):
        return [pattern] if pattern in names else [], "exact_name", None
    if mode == "literal":
        return [n for n in names if pattern in n], "literal", None
    rx, regex_error = _compile_or_literal(pattern)
    if regex_error is None:
        return [n for n in names if rx.search(n)], "regex", None
    if mode == "regex":
        return [], "regex", regex_error
    return [n for n in names if rx.search(n)], "literal", regex_error


def _power_tree_gap(pcb_path: Path) -> str:
    """Why the power tree could not source a rail of this board — naming the
    file that is actually missing, not every file that might be (#161)."""
    from silkrein.core.schematic import origin_schematic, schematic_candidates

    from .pdn import _project_companion_path
    pro = _project_companion_path(pcb_path)
    if pro is None:
        return (f"no {pcb_path.with_suffix('.kicad_pro').name} beside the "
                f"board, so there is no project to read a schematic through")
    sch = origin_schematic(pro)
    if sch is None:
        names = " or ".join(c.name for c in schematic_candidates(pro))
        return (f"{pro.name} is there but its schematic is not (looked for "
                f"{names} beside it)")
    return (f"the netlist of {sch.name} could not be read, or it puts no "
            f"regulator output / connector / battery pad on the rail")


def _schematic_used(pcb_path: Path) -> str | None:
    """The schematic discovery annotates the board from, or ``None``."""
    from silkrein.core.schematic import origin_schematic

    from .pdn import _project_companion_path
    pro = _project_companion_path(pcb_path)
    sch = origin_schematic(pro) if pro is not None else None
    return str(sch) if sch is not None else None


def _resolve_nets(pattern: str, names: list[str]) -> list[str]:
    """Rubric/caller pattern → actual net names, ``re.search`` semantics.

    A string that is a net's own name resolves to that net alone (``VOUT``
    is not also ``VOUT_FB``; ``+3V3`` does not raise). Anything else that is
    a valid regex resolves as ``evals/grade.py::_resolve_nets`` does
    (author-supplied inline flags like ``(?i)`` apply), so a pattern that
    works for the ampacity assertions works here — see
    ``_resolve_net_pattern`` for the three reading modes and their order.
    """
    return _resolve_net_pattern(pattern, names)[0]


def _rail_source(
    pcb_path: Path, net: str, pads_on_rail: list[tuple[str, str]],
    explicit: dict | None, graph,
) -> tuple[tuple[str, str] | None, str, list[str]]:
    """Pick the rail's source pad. Returns ``(pad_or_None, method, warnings)``.

    Ladder: caller's explicit ``{ref, pad}`` → 12a power-tree resolution (the
    real path: regulator output pin, then connector, then battery) → a
    PCB-only refdes-prefix guess. The last rung exists because a board with no
    schematic beside it has no power tree at all, and refusing to analyze it
    would make discovery strictly less capable than the thing it feeds.
    """
    warnings: list[str] = []
    if explicit and explicit.get("ref"):
        return ((str(explicit["ref"]), str(explicit.get("pad", ""))),
                "explicit", warnings)

    from .pdn import _auto_resolve_source, _project_companion_path
    pro = _project_companion_path(Path(pcb_path))
    if pro is not None:
        try:
            resolved = _auto_resolve_source(pro, net)
        except Exception:
            resolved = None
        if resolved is not None:
            return (resolved, "power_tree", warnings)

    by_ref = {}
    for ref, pad in pads_on_rail:
        by_ref.setdefault(ref, []).append(pad)
    for prefix in SOURCE_REF_PREFIXES:
        cands = [r for r in by_ref if _refdes_prefix(r) == prefix]
        if cands:
            ref = min(cands, key=_ref_sort_key)
            pad = min(by_ref[ref])
            warnings.append(
                f"source for {net!r} guessed from the PCB alone as {ref}.{pad} "
                f"(refdes prefix {prefix!r}) — 12a's power tree could not "
                f"resolve it: {_power_tree_gap(Path(pcb_path))}. "
                f"Pass source={{ref, pad}} to pin it down."
            )
            return ((ref, pad), "refdes_prefix", warnings)
    return (None, "unresolved", warnings)


def _classify(
    net: str, pads_on_rail: list[tuple[str, str]],
    source: tuple[str, str] | None, graph,
    load_pin_functions: tuple[str, ...], load_ref_prefixes: tuple[str, ...],
    include_refs: tuple[str, ...], exclude_refs: tuple[str, ...],
) -> tuple[list[_PadRow], str]:
    """Every pad on the rail → a ``_PadRow``. Returns ``(rows, method)``.

    ``method`` is ``"power_in_pins"`` when the schematic annotation carried the
    decision and ``"refdes_prefix"`` when it had to fall back, so the caller
    can see which rule actually ran.
    """
    include = set(include_refs)
    exclude = set(exclude_refs)
    have_graph = graph is not None and bool(graph.pin_tags)

    def annotated(ref: str, pad: str) -> str | None:
        return graph.pin_function(ref, pad) if graph is not None else None

    # Does the annotation see any consumer at all on this rail? If the board
    # has no pin names (a common footprint-only PCB), every pad reads as "not a
    # consumer" and the whitelist would report an empty rail — which is a
    # *measurement* failure, not a design failure. Detect that up front.
    method = "power_in_pins"
    if have_graph:
        if not any(annotated(r, p) in load_pin_functions
                   for r, p in pads_on_rail
                   if (r, p) != source and r not in exclude):
            method = "refdes_prefix"
    else:
        method = "refdes_prefix"

    rows: list[_PadRow] = []
    for ref, pad in sorted(pads_on_rail, key=lambda rp: (_ref_sort_key(rp[0]),
                                                         rp[1])):
        fn = annotated(ref, pad)
        if source is not None and (ref, pad) == source:
            rows.append(_PadRow(ref, pad, "source", "rail source pad", fn))
            continue
        if ref in exclude:
            rows.append(_PadRow(ref, pad, "excluded",
                                "ref in exclude_refs", fn))
            continue
        if ref in include:
            rows.append(_PadRow(ref, pad, "load",
                                "ref in include_refs", fn))
            continue
        if method == "power_in_pins":
            if fn in load_pin_functions:
                rows.append(_PadRow(ref, pad, "load",
                                    f"pin annotated {fn!r}", fn))
            else:
                rows.append(_PadRow(
                    ref, pad, "excluded",
                    f"pin function {fn!r} is not a power input "
                    f"(not in {list(load_pin_functions)}) — bypass cap, "
                    f"series pass element, sense/pull resistor, regulator "
                    f"output, or test point", fn))
            continue
        # refdes fallback
        if _refdes_prefix(ref) in load_ref_prefixes:
            rows.append(_PadRow(ref, pad, "load",
                                f"refdes prefix {_refdes_prefix(ref)!r} in "
                                f"{list(load_ref_prefixes)} (no usable pin "
                                f"annotation on this rail)", fn))
        else:
            rows.append(_PadRow(
                ref, pad, "excluded",
                f"refdes prefix {_refdes_prefix(ref)!r} not in "
                f"{list(load_ref_prefixes)}", fn))
    return rows, method


def _assign_currents(
    loads: list[tuple[str, list[str]]], values: dict[str, str],
    *, total_current_a: float | None, per_load_current_a: float | None,
    current_hints: dict | None, distribution: str,
) -> tuple[dict[str, float], list[str], str | None]:
    """Component-level current assignment. Returns ``(by_ref, warnings, err)``.

    ``loads`` is ``[(ref, [pads on the rail])]``. See the module docstring for
    the model; the arithmetic lives here so it is unit-testable without a board.
    """
    warnings: list[str] = []
    hinted: dict[str, float] = {}
    if current_hints:
        for pattern, amps in current_hints.items():
            rx, _not_a_regex = _compile_or_literal(pattern)
            for ref, _pads in loads:
                if ref in hinted:
                    continue
                if rx.search(ref) or rx.search(values.get(ref, "")):
                    hinted[ref] = float(amps)

    unhinted = [ref for ref, _ in loads if ref not in hinted]
    by_ref: dict[str, float] = dict(hinted)

    if per_load_current_a is not None:
        for ref in unhinted:
            by_ref[ref] = float(per_load_current_a)
        return by_ref, warnings, None

    if total_current_a is not None:
        remainder = float(total_current_a) - sum(hinted.values())
        if remainder < -_TOL_A:
            return {}, warnings, (
                f"current_hints sum to {sum(hinted.values()):g} A, which "
                f"exceeds total_current_a={total_current_a:g} A — the stated "
                f"total cannot cover the stated per-component draws"
            )
        if unhinted:
            if distribution == "per_pad":
                pad_count = sum(len(p) for r, p in loads if r in unhinted)
                per_pad = remainder / pad_count if pad_count else 0.0
                for ref, pads in loads:
                    if ref in unhinted:
                        by_ref[ref] = per_pad * len(pads)
            else:
                share = remainder / len(unhinted)
                for ref in unhinted:
                    by_ref[ref] = share
        elif remainder > _TOL_A:
            warnings.append(
                f"every discovered load is covered by current_hints, so "
                f"{remainder:g} A of the stated total_current_a="
                f"{total_current_a:g} A is unassigned and NOT analyzed"
            )
        return by_ref, warnings, None

    if unhinted:
        return {}, warnings, (
            f"no current stated for discovered load(s) "
            f"{sorted(unhinted, key=_ref_sort_key)} — pass total_current_a, "
            f"per_load_current_a, or a current_hints entry that matches them"
        )
    return by_ref, warnings, None


def _worst_case_candidates(
    rows: list[_PadRow], source: tuple[str, str] | None,
) -> list[tuple[str, str]]:
    """Pads eligible to be the rail's remotest point.

    Everything on the rail except the source *component* — a second pad of the
    source part is the same electrical node as the source for this purpose, and
    picking it would report ~0 Ω and quietly turn the check into a no-op.
    """
    src_ref = source[0] if source else None
    return [(r.ref, r.pad) for r in rows if r.ref != src_ref]


def _probe_resistances(
    pcb_path, net: str, source: tuple[str, str],
    candidates: list[tuple[str, str]], rail_voltage_v: float | None, kwargs: dict,
) -> dict[tuple[str, str], float]:
    """source→pad resistance for every candidate, from the analyzer itself.

    One zero-current ``analyze_pdn`` solve: current does not enter the
    resistance, so the probe costs a graph build and reports the analyzer's own
    ``resistance_mohm`` rather than a geometric proxy for it.
    """
    from .pdn import analyze_pdn
    from .pdn_types import PDNLoad, PDNSink
    # Built, not parsed: a caller's load may not draw 0 A (#845), a probe does.
    rep = analyze_pdn(
        pcb_path,
        PDNLoad(net=net, source_ref=source[0], source_pad=source[1],
                sinks=[PDNSink(r, p, 0.0) for r, p in candidates],
                rail_voltage_v=rail_voltage_v),
        **kwargs,
    )
    if not rep.get("ok"):
        return {}
    return {(p["sink"]["ref"], p["sink"]["pad"]): p["resistance_mohm"]
            for p in rep.get("paths", []) if p.get("reachable")}


def _worst_case_rail(
    pcb_path: Path, net: str, rows: list[_PadRow], src: tuple[str, str],
    values: dict[str, str], voltage: float | None, amps: float | None,
    probe_kwargs: dict,
) -> tuple[dict, str | None]:
    """``worst_case_pad``: one sink at the highest-resistance pad on the rail.

    Returns ``(patch, error)``; ``patch`` is merged into the rail entry.
    """
    candidates = _worst_case_candidates(rows, src)
    if not candidates:
        return {}, (f"net {net!r} has no pad other than the source component "
                    f"{src[0]} — no remote point to measure the drop at")
    if amps is None:
        return {}, (f"strategy 'worst_case_pad' needs the rail current — pass "
                    f"total_current_a (or per_load_current_a) for {net!r}")
    res = _probe_resistances(pcb_path, net, src, candidates, voltage,
                             probe_kwargs)
    if not res:
        return {}, (f"net {net!r}: no pad other than {src[0]} is reachable "
                    f"from the source through copper — the rail is unrouted, "
                    f"or the pour does not bridge it")
    # Deterministic argmax: highest resistance, refdes order breaks ties.
    far = max(sorted(res, key=lambda rp: (_ref_sort_key(rp[0]), rp[1])),
              key=lambda rp: res[rp])
    return {
        "discovery_method": "worst_case_pad",
        "worst_case_pad": {"ref": far[0], "pad": far[1],
                           "resistance_mohm": res[far],
                           "candidates_probed": len(res)},
        "sinks": [{"ref": far[0], "pad": far[1], "current_a": float(amps)}],
        "total_current_a": float(amps),
        "load_components": [{"ref": far[0], "value": values.get(far[0], ""),
                             "pads": [far[1]], "current_a": float(amps)}],
        "warnings": [(
            f"worst_case_pad is a WORST-CASE PROBE, not a consumer inventory: "
            f"the full {amps:g} A is injected at {far[0]}.{far[1]}, the "
            f"highest-resistance pad on the rail ({res[far]:.3f} mOhm of "
            f"{len(res)} probed)")],
    }, None


def _consumer_rail(
    net: str, rows: list[_PadRow], method: str, values: dict[str, str],
    n_pads: int, load_pin_functions: tuple[str, ...],
    load_ref_prefixes: tuple[str, ...], *, total_current_a: float | None,
    per_load_current_a: float | None, current_hints: dict | None,
    distribution: str,
) -> tuple[dict, str | None]:
    """``consumers``: one sink per load pad, the stated current split across.

    Returns ``(patch, error)``; ``patch`` is merged into the rail entry.
    """
    loads: list[tuple[str, list[str]]] = []
    for r in rows:
        if r.role != "load":
            continue
        if loads and loads[-1][0] == r.ref:
            loads[-1][1].append(r.pad)
        else:
            loads.append((r.ref, [r.pad]))
    patch: dict = {"discovery_method": method, "warnings": []}
    if not loads:
        return patch, (
            f"net {net!r} has {n_pads} pad(s) but none of them is a load: no "
            f"pad is annotated {list(load_pin_functions)} and no refdes "
            f"matches {list(load_ref_prefixes)}. A PDN report with no sinks "
            f"would pass without measuring anything, so this is an error. "
            f"Pads: {[f'{r.ref}.{r.pad} ({r.reason})' for r in rows]}"
        )
    by_ref, warns, err = _assign_currents(
        loads, values, total_current_a=total_current_a,
        per_load_current_a=per_load_current_a,
        current_hints=current_hints, distribution=distribution)
    patch["warnings"].extend(warns)
    if err:
        return patch, f"net {net!r}: {err}"
    if method == "refdes_prefix":
        patch["warnings"].append(
            f"no pad on {net!r} carries a {list(load_pin_functions)} pin "
            f"annotation, so loads were identified by refdes prefix "
            f"{list(load_ref_prefixes)} — a weaker rule. Check rails[].pads "
            f"before trusting the split."
        )
    sinks: list[dict] = []
    comps: list[dict] = []
    for ref, pads in loads:
        amps = by_ref[ref]
        per_pad = amps / len(pads)
        comps.append({"ref": ref, "value": values.get(ref, ""),
                      "pads": list(pads), "current_a": amps})
        sinks.extend({"ref": ref, "pad": p, "current_a": per_pad}
                     for p in pads)
    patch["sinks"] = sinks
    patch["load_components"] = comps
    patch["total_current_a"] = sum(s["current_a"] for s in sinks)
    return patch, None


def _discover_one_rail(
    pcb_path: Path, net: str, pads_on_rail: list[tuple[str, str]],
    values: dict[str, str], graph, *, strategy: str, source: dict | None,
    voltage: float | None, max_drop_pct: float, total_current_a: float | None,
    per_load_current_a: float | None, current_hints: dict | None,
    distribution: str, load_pin_functions: tuple[str, ...],
    load_ref_prefixes: tuple[str, ...], include_refs: tuple[str, ...],
    exclude_refs: tuple[str, ...], probe_kwargs: dict,
) -> dict:
    """One rail's discovery result. ``error`` set ⇒ nothing was measurable."""
    rail: dict = {"net": net, "rail_voltage_v": voltage,
                  "max_drop_pct": float(max_drop_pct), "warnings": []}
    if not pads_on_rail:
        rail["error"] = (f"net {net!r} has no pads on it in {pcb_path.name} — "
                         f"nothing to source from and nothing to sink into")
        return rail

    src, src_method, src_warnings = _rail_source(
        pcb_path, net, pads_on_rail, source, graph)
    rail["warnings"].extend(src_warnings)
    if src is None:
        rail["error"] = (
            f"could not resolve a source pad for {net!r}: no regulator output "
            f"/ connector / battery pad from 12a's power tree, and no pad on "
            f"the rail with a source-like refdes prefix "
            f"{list(SOURCE_REF_PREFIXES)}. Pads on the rail: "
            f"{[f'{r}.{p}' for r, p in pads_on_rail]}")
        return rail
    rail["source"] = {"ref": src[0], "pad": src[1], "method": src_method}

    rows, method = _classify(
        net, pads_on_rail, src, graph, load_pin_functions, load_ref_prefixes,
        include_refs, exclude_refs)
    rail["pads"] = [r.to_dict() for r in rows]

    if strategy == "worst_case_pad":
        amps = (total_current_a if total_current_a is not None
                else per_load_current_a)
        patch, err = _worst_case_rail(pcb_path, net, rows, src, values,
                                      voltage, amps, probe_kwargs)
    else:
        patch, err = _consumer_rail(
            net, rows, method, values, len(pads_on_rail), load_pin_functions,
            load_ref_prefixes, total_current_a=total_current_a,
            per_load_current_a=per_load_current_a,
            current_hints=current_hints, distribution=distribution)
    rail["warnings"].extend(patch.pop("warnings", []))
    rail.update(patch)
    if err:
        rail["error"] = err
        return rail

    rail["load"] = {
        "net": net,
        "source": {"ref": src[0], "pad": src[1]},
        # a part whose share is 0 A (the hints covered the total) is no load
        "sinks": [s for s in rail["sinks"] if s["current_a"] > 0],
        **({} if voltage is None else {"rail_voltage_v": voltage}),
        "max_drop_pct": float(max_drop_pct),
    }
    return rail


def discover_rail_sinks(
    pcb_path: Path | str,
    net_pattern: str,
    *,
    total_current_a: float | None = None,
    per_load_current_a: float | None = None,
    current_hints: dict[str, float] | None = None,
    strategy: str = "consumers",
    distribution: str = "per_component",
    load_pin_functions: tuple[str, ...] = LOAD_PIN_FUNCTIONS,
    load_ref_prefixes: tuple[str, ...] = LOAD_REF_PREFIXES,
    include_refs: tuple[str, ...] = (),
    exclude_refs: tuple[str, ...] = (),
    source: dict | None = None,
    rail_voltage_v: float | None = None,
    rail_voltages: dict[str, float] | None = None,
    max_drop_pct: float = 5.0,
    probe_kwargs: dict | None = None,
    pattern_mode: str | None = None,
) -> dict:
    """Turn ``(net pattern, current)`` into ready-to-analyze ``PDNLoad`` dicts.

    ``pattern_mode`` picks how ``net_pattern`` is read: ``"regex"``
    (``re.search``), ``"exact_name"`` or ``"literal"`` (substring). Left
    unset, **a string that is a net's own name is that net alone** — ``VOUT``
    on a board with ``VOUT`` and ``VOUT_FB`` is ``VOUT`` — and only otherwise
    is it read as a regex, then as literal text if it does not compile (#160).
    Pass ``pattern_mode="regex"`` to get every net the name matches.

    See the module docstring for the load-pad definition, the two strategies,
    and the current-distribution model — all three are decisions, not
    implementation details, and they are reported back on every call.

    Returns::

      {
        "ok": bool,
        "net_pattern": str, "strategy": str, "distribution": str,
        "matched_nets": [...],
        "pattern_mode": "regex" | "exact_name" | "literal",   # as read, #160
        "board_nets": [...],            # always, so a no-match error is usable
        "schematic": str | None,        # the sheet the pins were read from;
                                        # a routed board's is its origin's (#161)
        "rails": [{
           "net": str, "rail_voltage_v": float | None, "max_drop_pct": float,
           "rail_voltage_source": "stated" | "name" | "unknown",
           "source": {"ref", "pad", "method"} | None,
           "discovery_method": "power_in_pins" | "refdes_prefix"
                               | "worst_case_pad",
           "sinks": [{"ref", "pad", "current_a"}],
           "total_current_a": float,
           "load_components": [{"ref", "value", "pads", "current_a"}],
           "pads": [{"ref", "pad", "role", "reason", "pin_function"}],
           "load": {...},               # pass straight to analyze_pdn
           "warnings": [...],
        }],
        "errors": [...], "error": <first error> | None,
      }

    ``ok`` is False if *any* matched rail failed to produce sinks — nothing
    here ever degrades to an empty sink list, because an empty sink list is a
    PDN report that passes without measuring anything.
    """
    from silkrein.core import sexpr

    from .pdn import _parse_pcb
    from .pdn_inputs import STATED, check_rail_voltages, rail_voltage, voltages_by_net
    from .pdn_types import rail_volts

    pcb_path = Path(pcb_path)
    out: dict = {
        "ok": True, "net_pattern": net_pattern, "strategy": strategy,
        "distribution": distribution, "matched_nets": [], "board_nets": [],
        "rails": [], "errors": [], "error": None,
        "schematic": _schematic_used(pcb_path),
    }
    if strategy not in ("consumers", "worst_case_pad"):
        out["ok"] = False
        out["errors"].append(
            f"unknown strategy {strategy!r} — expected 'consumers' or "
            f"'worst_case_pad'")
        out["error"] = out["errors"][0]
        return out

    if pattern_mode is not None and pattern_mode not in PATTERN_MODES:
        out["ok"] = False
        out["errors"].append(
            f"unknown pattern_mode {pattern_mode!r} — expected one of "
            f"{list(PATTERN_MODES)}, or leave it out (a net's own name wins, "
            f"then regex, then literal text)")
        out["error"] = out["errors"][0]
        return out

    parsed = _parse_pcb(pcb_path)
    board_nets = sorted(parsed["net_names"].values())
    id_of = {name: nid for nid, name in parsed["net_names"].items()}
    matched, mode, regex_error = _resolve_net_pattern(
        net_pattern, board_nets, pattern_mode)
    out["matched_nets"] = matched
    out["pattern_mode"] = mode
    out["board_nets"] = board_nets
    if not matched:
        out["ok"] = False
        not_regex = ""
        if regex_error and mode == "regex":
            not_regex = (
                f" It is not a valid regular expression ({regex_error}) and "
                f"pattern_mode='regex' was asked for.")
        elif regex_error:
            not_regex = (
                f" It is not a valid regular expression either "
                f"({regex_error}), so it was searched for as literal text.")
        out["errors"].append(
            f"net pattern {net_pattern!r} (read as {mode}) matched none of the "
            f"{len(board_nets)} nets on {pcb_path.name} — a rail that is not "
            f"on the board cannot be analyzed, and reporting it as within "
            f"budget would be a vacuous pass.{not_regex} "
            f"Board nets: {board_nets}"
        )
        out["error"] = out["errors"][0]
        return out

    values = _footprint_values(sexpr.load(pcb_path))
    graph = _net_graph(pcb_path)
    given, _unmatched = voltages_by_net(check_rail_voltages(rail_voltages), board_nets)
    probe_kwargs = probe_kwargs or {}

    for net in matched:
        nid = id_of[net]
        pads_on_rail = sorted(
            ((ref, num) for (ref, num), pad in parsed["pads"].items()
             if pad.net_id == nid),
            key=lambda rp: (_ref_sort_key(rp[0]), rp[1]),
        )
        voltage, voltage_source = (
            rail_voltage(pcb_path, net, given, board_nets) if rail_voltage_v is None
            else (rail_volts(rail_voltage_v, "rail_voltage_v"), STATED))
        rail = _discover_one_rail(
            pcb_path, net, pads_on_rail, values, graph, strategy=strategy,
            source=source, voltage=voltage, max_drop_pct=max_drop_pct,
            total_current_a=total_current_a,
            per_load_current_a=per_load_current_a,
            current_hints=current_hints, distribution=distribution,
            load_pin_functions=tuple(load_pin_functions),
            load_ref_prefixes=tuple(load_ref_prefixes),
            include_refs=tuple(include_refs),
            exclude_refs=tuple(exclude_refs), probe_kwargs=probe_kwargs)
        rail["rail_voltage_source"] = voltage_source
        out["rails"].append(rail)
        if rail.get("error"):
            out["errors"].append(rail["error"])
            out["ok"] = False

    if out["errors"]:
        out["error"] = out["errors"][0]
    return out
