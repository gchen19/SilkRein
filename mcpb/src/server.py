"""Start the SilkRein server inside a desktop app (#950).

The bundle has no SilkRein code: ``pyproject.toml`` beside this folder pins the PyPI
release. This script turns the settings of the install dialog into the server's own
variables, then does what the ``silkrein`` command does.

Standard library only until the server is imported, and nothing on stdout: that is the
protocol channel.
"""
from __future__ import annotations

import os
import re
import sys
from collections.abc import MutableMapping
from pathlib import Path

PLACEHOLDER = re.compile(r"\$\{[^}]*\}")
SWITCH = "SILKREIN_MCPB_TOOLS_"
PROFILE = "KICAD_MCP_TOOL_PROFILE"
#: The switches of the dialog in its order, and whether each is on when the host says
#: nothing. ``manifest.json`` has the same defaults; a test compares the two.
TOOL_SETS = {"design": True, "review": True, "authoring": False, "layout": False,
             "sourcing": False, "fab": False, "analysis": False, "rf": False,
             "antenna": False}
#: Where package managers put programs. An app started from the Dock does not have them
#: on its PATH, and then finds no Java, ngspice or poppler that is installed.
PROGRAM_DIRS = ("/opt/homebrew/bin", "/usr/local/bin", "/opt/local/bin")


def drop_unset(env: MutableMapping[str, str], names: list[str]) -> list[str]:
    """Remove the settings the user left empty; the names removed.

    A host fills ``${user_config.x}`` in only when x has a value, and may leave the text
    itself otherwise. Taken as a value it would be a KiCad path that does not exist, and
    that beats the search for KiCad."""
    unset = [n for n in names if n in env
             and (not env[n].strip() or PLACEHOLDER.search(env[n]))]
    for name in unset:
        del env[name]
    return unset


def choose_tools(env: MutableMapping[str, str]) -> str:
    """The switches as one profile list. All off means the smallest useful set, since an
    empty list would mean every tool."""
    chosen = []
    for name, default in TOOL_SETS.items():
        said = env.pop(SWITCH + name.upper(), "").strip().lower()
        if default if not said else said in ("true", "1", "yes", "on"):
            chosen.append(name)
    env[PROFILE] = ",".join(chosen) or "design"
    return env[PROFILE]


def add_program_dirs(env: MutableMapping[str, str], dirs=PROGRAM_DIRS) -> None:
    """Add the usual program folders behind what PATH has, where they exist."""
    have = [p for p in env.get("PATH", "").split(os.pathsep) if p]
    env["PATH"] = os.pathsep.join([*have, *(d for d in dirs
                                            if d not in have and Path(d).is_dir())])


def leave_own_folder(own: Path = Path(__file__).resolve().parents[1]) -> None:
    """Work from the user's home folder, not from the extension's.

    ``uv run --directory`` starts this script in the unpacked bundle. A relative path from
    the agent would land there, where nobody looks and an update deletes it. A host that
    starts the script itself does so in ``/`` or a program folder: the same."""
    here = Path.cwd()
    if here.is_relative_to(own) or here == Path(here.anchor) or not os.access(here, os.W_OK):
        os.chdir(Path.home())


def main() -> None:
    settings = [n for n in os.environ if n.startswith(SWITCH)]
    drop_unset(os.environ, [*settings, "KICAD_BIN", "KICAD_MCP_WORKSPACE_ROOT",
                            "DIGIKEY_CLIENT_ID", "DIGIKEY_CLIENT_SECRET", "MOUSER_API_KEY"])
    tools = choose_tools(os.environ)
    add_program_dirs(os.environ)
    leave_own_folder()
    print(f"silkrein extension: tool sets {tools}; working folder {Path.cwd()}", file=sys.stderr)
    # Imported here: the server reads its variables at import.
    from silkrein.server.server import main as serve
    sys.argv[1:] = []
    serve()


if __name__ == "__main__":
    main()
