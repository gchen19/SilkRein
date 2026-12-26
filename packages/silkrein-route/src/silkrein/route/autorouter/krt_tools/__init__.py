"""SilkRein's own board tools that run on KiCadRoutingTools' engine (#908).

They used to live in SilkRein's fork of KiCadRoutingTools (KRT). KRT changes
quickly, so they live here now and the fork no longer has to carry them:

* ``stitch_planes.py`` ties stranded pads of an existing pour to it with vias,
  and ``plane_escape.py`` does the same for fine-pitch pads;
* ``prune_orphan_stubs.py`` removes dead-end tracks (``orphan_model.py`` counts
  them);
* ``qfp_dogbone_fanout.py`` gives fine-pitch pads an escape stub and a via.

Each is a script. SilkRein starts it with KRT's Python and names the KRT tree in
the environment (:func:`tool_env`), because the tools need KRT's libraries. Only
``krt_adapter.py`` imports KRT; ``copper_geometry.py`` holds the plain geometry.
None of the scripts is ever imported by SilkRein itself.
"""
from __future__ import annotations

from pathlib import Path

#: Names the KRT tree to the scripts. The same variable picks the tree for
#: SilkRein, so a tool started by hand uses the tree the server would.
TREE_ENV = "KICAD_ROUTING_TOOLS_DIR"

#: The scripts with a command line.
TOOLS = ("stitch_planes.py", "plane_escape.py", "prune_orphan_stubs.py",
         "qfp_dogbone_fanout.py")


def tool_path(name: str) -> Path | None:
    """The path of SilkRein's own tool ``name``, or ``None`` when it has none."""
    return Path(__file__).resolve().parent / name if name in TOOLS else None


def tool_env(krt_dir: Path | str) -> dict[str, str]:
    """The environment variables a tool needs to find KRT in ``krt_dir``.

    Absolute, because the tools are started from another directory."""
    return {TREE_ENV: str(Path(krt_dir).resolve())}
