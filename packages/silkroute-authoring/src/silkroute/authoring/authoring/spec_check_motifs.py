"""#366 — the motif forecast of :func:`~.spec_check.check_spec`.

Which Layer-2 recognizers would anchor on a spec, read off the netlist and the
symbol catalog alone, before any part is placed. It runs the REAL recognizers
(``layer2_templates.iter_primitives()``, each one's own ``detect``) on the circuit
sch_gd's prepare stage would build, so the forecast cannot drift from the build;
nothing here re-implements a recognizer.

A recognizer that reads placement is not guessed at. Each ``detect`` first runs on
parts wrapped so that a read of ``at_mm`` / ``rotation_deg`` / ``mirror`` or a
pin-position lookup is recorded. One that reads none of them answered from the
netlist: its matches are the forecast. One that does is run again on the real
parts at two different placements (as posed in the spec, and every part moved
apart); when both runs return the same matches the answer did not depend on where
the parts were and it is kept (``geometry: "read, stable"``), otherwise it is listed
under ``not_forecast`` with the reason. A recognizer that raises is listed there too.

Opt-in recognizers (a ``TemplateContext`` flag the default build leaves off — the
lever selector may turn one on) are run once more with their flag on; what they
would match then is ``lever_gated``, kept apart from the forecast proper.

Each sheet of a multi-sheet spec is forecast on its own slice, as the build runs
Layer-2 once per sub-sheet.
"""
from __future__ import annotations

import contextlib
import dataclasses
import io
import warnings

_GEOMETRY_FIELDS = frozenset({"at_mm", "rotation_deg", "mirror", "sch_rotation_deg"})

#: ``TemplateContext`` flag -> the ``_RunOptions`` field the pipeline sets it from
#: (``glue_stages_place._stage_layer2_templates``).
_CTX_FLAG_FROM_OPTS = {
    "align_decap_pins": "align_decaps",
    "use_bypass_rail": "use_bypass_rail",
    "bypass_rail_all_edges": "bypass_rail_all_edges",
    "bypass_bank_multi_pin": "bypass_bank_multi_pin",
    "use_bootstrap_cap": "bootstrap_cap",
    "use_fb_divider": "fb_divider",
    "use_compensation_network": "compensation_network",
    "use_multi_channel_repeat": "multi_channel_repeat",
    "use_timer_555": "timer_555",
    "use_quad_ic_carrier": "quad_ic_carrier",
}


class _Watched:
    """A read-only stand-in for a ``PartSpec`` that records geometry reads."""

    __slots__ = ("_log", "_part")

    def __init__(self, part, log: set) -> None:
        object.__setattr__(self, "_part", part)
        object.__setattr__(self, "_log", log)

    def __getattr__(self, name):
        if name in _GEOMETRY_FIELDS:
            self._log.add(name)
        return getattr(self._part, name)


def _real_ref(ref: str) -> str:
    """``U1#u2`` (a per-unit placement alias, SR-1038) -> ``U1``."""
    return str(ref).split("#", 1)[0]


def _signature(matches) -> list[dict]:
    """The matches as plain, sorted data: template, anchor and members."""
    rows = {
        (m.primitive_name, _real_ref(m.anchor.ref), str(getattr(m.anchor, "pin", "") or ""),
         tuple(sorted({_real_ref(r) for r in m.member_refs})))
        for m in matches or ()
    }
    return [{"template": t, "anchor_ref": a, "anchor_pad": pad, "member_refs": list(members)}
            for t, a, pad, members in sorted(rows)]


def _prepare(spec: dict):
    """``(circuit, catalog, parts, draw)`` exactly as sch_gd's prepare stage makes
    them (canonical order, multi-unit aliases, extra units) — without the stage's
    run counters, so a check never shows up as a pipeline run."""
    from silkroute.parts.authoring.pcb.spec_parse import parse_spec
    from silkroute.schematic.authoring.sch.multi_unit_instances import (
        _expand_multi_unit_instances,
    )
    from silkroute.schematic.authoring.sch_gd import pin_pose
    from silkroute.schematic.authoring.sch_gd._util import _assign_extra_units, _catalog_for
    from silkroute.schematic.authoring.sch_gd.diagnostics import Diagnostics
    from silkroute.schematic.authoring.sch_gd.glue_options import _RunOptions
    from silkroute.schematic.authoring.sch_gd.glue_stages_frame import _maybe_synth_ic_symbols
    from silkroute.schematic.authoring.sch_gd.spec_canon import canonicalize_spec_order

    opts = _RunOptions()
    spec = canonicalize_spec_order(spec)
    spec = pin_pose.inject(spec, opts.pin_pose)
    spec = _maybe_synth_ic_symbols(spec, opts.synth_ic_symbols, Diagnostics())
    circuit = parse_spec(spec, strict=False, allow_pad_conflicts=True)
    catalog = _catalog_for(circuit, spec.get("_lib_symbols", {}))
    circuit, _alias = _expand_multi_unit_instances(circuit, catalog)
    parts = {p.ref: p for p in circuit.parts}
    _assign_extra_units(parts, circuit, catalog)
    draw = tuple(spec.get("draw") or ()) if isinstance(spec.get("draw"), list) else ()
    return circuit, catalog, parts, draw, opts


def _context(circuit, catalog, part_at: dict, parts: dict, draw, flags: dict, log=None):
    from silkroute.schematic.authoring.sch.geometry import pin_world_position
    from silkroute.schematic.authoring.sch_gd.layer2_templates import TemplateContext

    def pin_world(ref: str, pad: str):
        if log is not None:
            log.add("pin_world")
        part = parts.get(ref)
        if part is None:
            return None
        try:
            return pin_world_position(part, pad, catalog)
        except Exception:
            return None

    return TemplateContext(
        circuit=circuit, catalog=catalog, part_at=part_at, pin_world=pin_world,
        symbol_of=lambda r: parts[r].symbol if r in parts else None,
        user_poses=draw, **flags)


def _spread(parts: dict) -> dict:
    """Every part moved to its own grid cell, far from the spec's poses."""
    return {ref: dataclasses.replace(p, at_mm=(400.0 + 61.0 * (i % 9), 300.0 + 47.0 * (i // 9)))
            for i, (ref, p) in enumerate(sorted(parts.items()))}


def _detect(prim, ctx):
    """``(matches, error)`` for one recognizer; ``matches is None`` when it is not
    implemented or raised."""
    try:
        with warnings.catch_warnings(), contextlib.redirect_stderr(io.StringIO()):
            warnings.simplefilter("ignore")
            return prim.detect(ctx), None
    except NotImplementedError:
        return None, "not_implemented"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {str(exc)[:160]}"


def _forecast_one(prim, prep, flags: dict) -> dict:
    """One recognizer on one prepared sheet: ``{status, matches, geometry, reason}``."""
    circuit, catalog, parts, draw, _opts = prep
    log: set = set()
    watched = {r: _Watched(p, log) for r, p in parts.items()}
    matches, err = _detect(prim, _context(circuit, catalog, watched, parts, draw, flags, log))
    if err == "not_implemented":
        return {"status": "not_implemented"}
    if err is None and not log:
        return {"status": "forecast", "geometry": "not_read", "matches": _signature(matches)}
    # It read placement (or could not run on the watched parts): run it on the real
    # parts at two placements and keep the answer only if it does not move.
    first, err1 = _detect(prim, _context(circuit, catalog, dict(parts), parts, draw, flags))
    spread = _spread(parts)
    second, err2 = _detect(prim, _context(circuit, catalog, spread, spread, draw, flags))
    if err1 or err2:
        return {"status": "not_forecast", "reason": f"detect raised: {err1 or err2}"}
    a, b = _signature(first), _signature(second)
    if a != b:
        return {"status": "not_forecast",
                "reason": "matches depend on placement (two placements disagree)",
                "geometry_read": sorted(log)}
    return {"status": "forecast", "geometry": "read, stable", "geometry_read": sorted(log),
            "matches": a}


def _default_flags(opts) -> dict:
    return {flag: bool(getattr(opts, field)) for flag, field in _CTX_FLAG_FROM_OPTS.items()}


def forecast_sheet(spec: dict) -> dict:
    """The forecast for one sheet's spec slice (or a flat spec)."""
    from silkroute.schematic.authoring.sch_gd.layer2_templates import iter_primitives

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")      # check_spec's own parse has said them
            prep = _prepare(spec)
    except Exception as exc:
        why = f"the sheet could not be prepared for Layer-2: {type(exc).__name__}: {str(exc)[:160]}"
        return {"matches": [], "templates_anchored": [], "forecast": [],
                "not_forecast": [{"template": p.name, "reason": why} for p in iter_primitives()],
                "lever_gated": [], "unclaimed_refs": [], "error": why}
    flags = _default_flags(prep[4])
    matches: list[dict] = []
    forecast: list[str] = []
    not_forecast: list[dict] = []
    for prim in iter_primitives():
        row = _forecast_one(prim, prep, flags)
        if row["status"] == "forecast":
            forecast.append(prim.name)
            matches.extend({**m, "geometry": row["geometry"]} for m in row["matches"])
        elif row["status"] == "not_forecast":
            not_forecast.append({"template": prim.name, "reason": row["reason"]})
    lever_gated = _lever_gated(prep, flags, {(m["template"], m["anchor_ref"]) for m in matches})
    real_refs = {_real_ref(r) for r in prep[2]}
    taken = {r for m in matches for r in (m["anchor_ref"], *m["member_refs"])}
    return {
        "matches": matches,
        "templates_anchored": sorted({m["template"] for m in matches}),
        "forecast": forecast,
        "not_forecast": not_forecast,
        "lever_gated": lever_gated,
        "unclaimed_refs": sorted(real_refs - taken),
    }


def _lever_gated(prep, flags: dict, seen: set) -> list[dict]:
    """Matches that appear only when one default-off ``TemplateContext`` flag is on."""
    from silkroute.schematic.authoring.sch_gd.layer2_templates import iter_primitives

    out: list[dict] = []
    for flag in sorted(f for f, on in flags.items() if not on):
        lit = {**flags, flag: True}
        for prim in iter_primitives():
            row = _forecast_one(prim, prep, lit)
            out.extend({**m, "flag": flag} for m in row.get("matches", ())
                       if (m["template"], m["anchor_ref"]) not in seen)
    uniq = {(r["flag"], r["template"], r["anchor_ref"], tuple(r["member_refs"])): r for r in out}
    return [uniq[k] for k in sorted(uniq)]


def forecast_motifs(spec: dict, part_sheet: dict | None) -> dict:
    """``{sheet: forecast}`` — one entry per sheet the build would draw.

    ``part_sheet`` is the planned ``{ref: sheet}`` of a multi-sheet build, ``None``
    for a flat one (whose single entry is keyed ``"<root>"``)."""
    if not part_sheet:
        return {"<root>": forecast_sheet(spec)}
    from silkroute.schematic.authoring.sch.hierarchy import _subset_spec_dict_for_sheet

    out = {}
    for sheet in sorted({s for s in part_sheet.values() if s is not None}):
        sub = _subset_spec_dict_for_sheet(spec, sheet, part_sheet)
        out[sheet] = forecast_sheet(sub)
    return out
