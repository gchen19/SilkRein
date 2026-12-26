"""Autorouter backend protocol + capability registry.

SilkRein orchestrates routers as interchangeable plugins. The standardized
wire format is the **`.kicad_pcb`** (the substrate every backend already reads
and writes) — ``route_pcb(pcb_in, pcb_out, …)`` is the one method the
orchestration layer calls. Each backend owns its internal format:

* Freerouting works in Specctra **DSN/SES** — the ``.kicad_pcb ↔ DSN ↔ SES``
  round-trip is its private business (it also exposes a lower-level
  :class:`DsnRouterBackend.route` that :func:`orchestrator.autoroute` drives).
* KiCadRoutingTools works on **`.kicad_pcb` natively** — no round-trip.

``capabilities()`` lets the orchestrator dispatch work to the right backend
(full-board route → Freerouting; per-net / finish-pass / diagnose → KRT)
instead of hard-coding one router.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional, Protocol, runtime_checkable

from silkrein.core.unrun_check import TOOL_FAILURES, unrun


@dataclass(frozen=True)
class BackendCapabilities:
    """What a backend can do, so the orchestrator can route work to it.

    ``native_format`` is informational (``"dsn"`` | ``"kicad_pcb"``); the rest
    are feature flags the dispatcher keys on.
    """
    native_format: str
    full_board: bool = False        # can route a whole unrouted board
    per_net: bool = False           # can route a named subset of nets
    guide_corridor: bool = False    # honours a user-drawn guide polyline
    diff_pair: bool = False          # dedicated differential-pair routing
    plane_stitch: bool = False       # plane via stitching / island repair
    teardrops: bool = False          # native pad-teardrop generation post-route
    bus_routing: bool = False        # auto-detects bus groups and routes them together
    ac_couple_match: bool = False    # end-to-end match of AC-coupled (XNet) pairs
    orphan_stub_prune: bool = False  # removes dangling stub segments post-route
    diagnose: bool = False           # explains WHY a net can't route
    respects_locked: bool = False    # treats locked copper as immovable obstacle

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class AutorouterResult:
    ok: bool
    backend: str
    ses_path: Optional[Path] = None    # DSN backends: the raw SES they produced
    pcb_out: Optional[Path] = None     # standardized: the routed .kicad_pcb
    log: str = ""
    stats: dict[str, Any] = field(default_factory=dict)
    reason: Optional[str] = None       # populated when ok=False

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "backend": self.backend,
            "ses_path": str(self.ses_path) if self.ses_path else None,
            "pcb_out": str(self.pcb_out) if self.pcb_out else None,
            "log": self.log,
            "stats": self.stats,
            "reason": self.reason,
        }


@runtime_checkable
class AutorouterBackend(Protocol):
    """The standardized router plugin: pcb in / pcb out, plus capabilities.

    Any router SilkRein orchestrates implements this. ``route_pcb`` is the
    uniform entry the orchestration layer calls regardless of the backend's
    internal format.
    """

    name: str
    version: str

    def available(self) -> tuple[bool, str]:
        """``(available, reason)``. Called before routing; ``reason`` explains
        what's missing when False (e.g. "Java runtime not found …")."""
        ...

    def capabilities(self) -> BackendCapabilities:
        """Declare what this backend can do (drives orchestrator dispatch)."""
        ...

    def route_pcb(
        self,
        pcb_in: Path,
        pcb_out: Path,
        *,
        nets: Optional[list[str]] = None,
        locked_nets: Optional[list[str]] = None,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Route ``pcb_in`` into ``pcb_out`` (a ``.kicad_pcb``).

        ``nets`` — route only this subset (backends without ``per_net`` route
        the whole board and note the ignored arg). ``locked_nets`` — existing
        nets whose copper must be treated as immovable (the cooperative
        finish-pass contract; backends without ``respects_locked`` note it).
        ``options`` — backend-specific knobs (grid, clearance, guide corridor…).
        """
        ...


@runtime_checkable
class DsnRouterBackend(AutorouterBackend, Protocol):
    """A backend that ALSO exposes a low-level Specctra DSN→SES entry.

    Freerouting (and other Specctra routers) implement this; the
    ``.kicad_pcb↔DSN↔SES`` round-trip lives in :func:`orchestrator.autoroute`,
    which targets this protocol. Native-pcb backends (KRT) do NOT implement it.
    """

    def route(
        self,
        dsn_path: Path,
        out_dir: Path,
        options: Optional[dict] = None,
        timeout_s: float = 600.0,
    ) -> AutorouterResult:
        """Run the router on a DSN; ``out_dir`` is a caller-owned working dir."""
        ...


# --- backend registry -------------------------------------------------------
#
# Populated by the package __init__ (which imports the concrete backends) so
# base.py stays import-cycle-free. SilkRein selects a router by name + the
# capabilities it needs.

_REGISTRY: dict[str, Callable[..., AutorouterBackend]] = {}


def register_backend(name: str, factory: Callable[..., AutorouterBackend]) -> None:
    _REGISTRY[name] = factory


def get_backend(name: str, **kwargs) -> AutorouterBackend:
    """Instantiate a registered backend by name (kwargs forwarded to it)."""
    if name not in _REGISTRY:
        raise KeyError(
            f"unknown router backend {name!r}; registered: {sorted(_REGISTRY)}")
    return _REGISTRY[name](**kwargs)


def list_backends() -> list[dict]:
    """Every registered backend with availability + capabilities — the menu
    the orchestrator (or an agent) picks from."""
    from ..dials import ENGINE_OF_BACKEND, catalogue_for
    out: list[dict] = []
    for name in sorted(_REGISTRY):
        engine = ENGINE_OF_BACKEND.get(name, name)
        try:
            b = _REGISTRY[name]()
            ok, reason = b.available()
            out.append({
                "name": name,
                "version": getattr(b, "version", "?"),
                "available": ok,
                "reason": reason,
                "capabilities": b.capabilities().to_dict(),
                # #143: the name engine= takes, and what an intent can change on this router
                "engine": engine,
                "dials": catalogue_for(engine),
                # SR-3283: an external router says where it comes from
                **({"router": b.describe()} if hasattr(b, "describe") else {}),
            })
        except Exception as exc:  # a broken factory must not hide the others
            # SR-3354: only a missing dependency or tool is "not installed"
            out.append(unrun(exc, expected=(ImportError, *TOOL_FAILURES), key="available",
                             limit=None, what=f"router backend {name!r}", name=name))
    return out
