"""``autoroute(engine=<any registered router>)`` (SR-3283).

The engine switch (:func:`~.engines.route_with_engine`) owns the built-in
arms — Freerouting, the KRT family, ``best``. Any other name that is a
registered backend (:mod:`.base` registry: the :mod:`.external` built-ins and
``$SILKROUTE_ROUTERS``) is routed here: the backend's ``route_pcb``, then the
same grade the KRT arm gets (:func:`~.engines.grade_routed` — DRC in place,
refill first when the board has a pour). So an external router can be a
``best`` arm and is judged by the same key as the others.
"""
from __future__ import annotations

import tempfile
import time
from pathlib import Path
from typing import Any

from silkroute.core.cli import KiCadCli

from .base import _REGISTRY, get_backend

#: registry names that are NOT engines in their own right: the switch reaches
#: them through its built-in arms ("freerouting", "krt").
_BUILTIN_BACKENDS = frozenset({"freerouting", "kicad-routing-tools"})


def registered_engines() -> tuple[str, ...]:
    """Registered backends that ``engine=`` accepts beyond the built-in arms."""
    return tuple(sorted(n for n in _REGISTRY if n not in _BUILTIN_BACKENDS))


def route_external(
    pcb: Path,
    engine: str,
    *,
    out_pcb: Path,
    route_nets: list[str] | None,
    timeout_s: float,
    verify: bool,
    cli: KiCadCli,
    allow_plane_layer_routing: bool = False,
    options: dict | None = None,
) -> dict:
    """Route ``pcb`` with the registered backend ``engine`` into ``out_pcb``
    and grade it like the KRT arm. An unavailable backend returns ``ok:
    False, stage: "unavailable"`` with its reason (a ``best`` census row)."""
    from .engines import _copy_sidecars, _warn_plane_tracks, grade_routed
    backend = get_backend(engine)
    ok, reason = backend.available()
    base: dict[str, Any] = {"engine": engine, "backend": backend.name,
                            "backend_version": getattr(backend, "version", None),
                            "pcb_in": str(pcb), "pcb_out": str(out_pcb)}
    if not ok:
        return {**base, "ok": False, "stage": "unavailable", "reason": reason}
    opts = dict(options or {})
    if allow_plane_layer_routing:
        opts["allow_plane_layer_routing"] = True
    out_pcb.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    br = backend.route_pcb(pcb, out_pcb, nets=route_nets, options=opts, timeout_s=timeout_s)
    stats = br.stats or {}
    result: dict[str, Any] = {
        **base, "ok": bool(br.ok), "backend_result": br.to_dict(),
        "route_secs": round(time.time() - t0, 1), "budget_s": timeout_s,
        "timed_out": bool(stats.get("timed_out")),
        "plane_layers": stats.get("plane_layers"),
    }
    if describe := getattr(backend, "describe", None):
        result["router"] = describe()
    if not br.ok or not out_pcb.exists():
        result["ok"] = False
        result["reason"] = br.reason or "the router wrote no board"
        result["stage"] = "timed_out" if result["timed_out"] else "route_failed"
        return result
    _copy_sidecars(pcb, out_pcb)
    if verify:
        with tempfile.TemporaryDirectory(prefix=f"kicad_mcp_{engine}_grade_") as td:
            result.update(grade_routed(pcb, out_pcb, cli, workdir=Path(td)))
    _warn_plane_tracks(result)
    return result
