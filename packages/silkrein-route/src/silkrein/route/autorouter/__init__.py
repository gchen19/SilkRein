from .base import (
    AutorouterBackend,
    AutorouterResult,
    BackendCapabilities,
    DsnRouterBackend,
    get_backend,
    list_backends,
    register_backend,
)
from .cooperative import cooperative_route, krt_finish_residual, poured_plane_nets
from .diff_pair import route_diff_pairs
from .external import register_external_routers
from .freerouting import FreeroutingJarBackend
from .length_match import route_length_matched
from .orchestrator import autoroute
from .planes import repair_planes, route_planes, stitch_planes
from .routability import KiCadRoutingToolsBackend, diagnose_routability
from .teardrops import add_teardrops
from .tools import (
    UnroutedNet,
    delete_tracks,
    list_unrouted_nets,
    strip_tracks_and_vias,
)

# Register the concrete backends so the orchestration layer can select a router
# by name + needed capabilities. Done here (not in base.py) to keep base
# import-cycle-free.
register_backend("freerouting", FreeroutingJarBackend)
register_backend("kicad-routing-tools", KiCadRoutingToolsBackend)
# SR-3283: external routers by declaration — Topola, GridLess, Trouting and any
# router named in $SILKREIN_ROUTERS. Each is a valid ``engine=`` / ``best`` arm.
register_external_routers()

__all__ = [
    "AutorouterBackend",
    "AutorouterResult",
    "BackendCapabilities",
    "DsnRouterBackend",
    "FreeroutingJarBackend",
    "KiCadRoutingToolsBackend",
    "UnroutedNet",
    "add_teardrops",
    "autoroute",
    "cooperative_route",
    "krt_finish_residual",
    "poured_plane_nets",
    "diagnose_routability",
    "repair_planes",
    "route_diff_pairs",
    "route_length_matched",
    "route_planes",
    "stitch_planes",
    "get_backend",
    "list_backends",
    "register_backend",
    "strip_tracks_and_vias",
    "delete_tracks",
    "list_unrouted_nets",
]
