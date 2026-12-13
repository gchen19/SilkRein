"""Run Trouting with SilkRoute's plane layers (SR-3323).

Trouting's ``--plane-cost C`` prices a track on a *plane layer* at ``C``
against 1 elsewhere, but its plane layers are its own guess
(``trouting/board.py::Board.find_planes`` at f8c9a95): every net whose pour
covers 25 % of the board gets ONE layer, the lowest of those within 10 % of its
biggest pour. On solar_charger GND pours 82-95 % of every layer, so its plane is
``B.Cu``. ``In1.Cu`` (GND, 95 %) and ``In2.Cu`` (declared ``power``) are not
plane layers to Trouting at all, and ``--plane-cost 1000`` priced the bottom
routing layer instead: 374-413 signal segments, ~950 mm, went into the two
inner planes. Trouting has no option to name the planes.

This launcher replaces that guess with :func:`.plane_layers.detect_plane_layers`'s
rule, the one Freerouting and KRT are restricted by:

    trouting-python trouting_planes_shim.py TROUTING_PY --silkroute-plane-layers \\
        In1.Cu,In2.Cu  <trouting args…>

It wraps ``Board.find_planes``: Trouting's planes (which net taps which pour)
stay as they are, and only ``plane_layers`` — read by nothing but the router's
per-layer cost (``router.py``: ``plane_layer_cost if l in b.plane_layers``) —
becomes the named layers. An empty list prices no layer. The patch is applied
before Trouting's ``main`` runs, so a forked worker inherits it; a spawned one
(macOS, Windows) re-imports this file as ``__mp_main__``, which re-applies it
from :data:`ENV`. When Trouting no longer has the hook, the run
stops with exit 3 rather than route with a cost it was not asked for.

Standalone: it runs under KiCad's Python, with no SilkRoute import.
"""
from __future__ import annotations

import os
import sys

FLAG = "--silkroute-plane-layers"
ENV = "SILKROUTE_TROUTING_PLANE_LAYERS"
TAG = "silkroute-planes:"


def split_argv(argv: list[str]) -> tuple[list[str], str | None]:
    """``(argv without FLAG and its value, the value or None)``."""
    if FLAG not in argv:
        return list(argv), None
    i = argv.index(FLAG)
    if i + 1 >= len(argv):
        sys.exit(f"{FLAG} needs a value (comma-separated layer names, may be empty)")
    return argv[:i] + argv[i + 2:], argv[i + 1]


def patch(names: list[str]) -> bool:
    """Make ``Board.plane_layers`` the layers in ``names``; ``False`` when the
    installed Trouting has no ``Board.find_planes`` to wrap."""
    try:
        from trouting.board import Board
    except ImportError:
        return False
    orig = getattr(Board, "find_planes", None)
    if orig is None:
        return False
    if getattr(orig, "_silkroute_planes", None) is not None:
        return True

    def find_planes(self):
        orig(self)
        theirs = sorted(self.layers[layer] for layer in getattr(self, "plane_layers", ()))
        self.plane_layers = {self.li[n] for n in names if n in self.li}
        if not os.environ.get(ENV + "_SAID"):
            os.environ[ENV + "_SAID"] = "1"
            print(f"{TAG} plane layers {sorted(names)} (trouting's own: {theirs})", flush=True)

    find_planes._silkroute_planes = names
    Board.find_planes = find_planes
    return True


def _layers(value: str) -> list[str]:
    return [n.strip() for n in value.split(",") if n.strip()]


def _apply_from_env() -> None:
    """For a spawned worker: the parent put the layer list in :data:`ENV`."""
    if (value := os.environ.get(ENV)) is not None:
        patch(_layers(value))


def main(argv: list[str]) -> None:
    if not argv:
        sys.exit(f"usage: trouting_planes_shim.py TROUTING_PY [{FLAG} L1,L2] ARGS…")
    script, rest = argv[0], argv[1:]
    rest, value = split_argv(rest)
    sys.path.insert(0, os.path.dirname(os.path.realpath(script)))
    if value is not None:
        os.environ[ENV] = value
        if not patch(_layers(value)):
            print(f"{TAG} this Trouting has no Board.find_planes to steer; "
                  "refusing to route with its own plane layers", flush=True)
            sys.exit(3)
    sys.argv = [script, *rest]
    # what trouting.py does, but with this file staying ``__main__``: a spawned
    # worker re-imports ``__main__``, and that has to be the file that patches
    from trouting.cli import main as trouting_main
    trouting_main(rest)


if __name__ == "__main__":
    main(sys.argv[1:])
else:                                  # imported as a spawned worker's __mp_main__
    _apply_from_env()
