"""The TPS546C25 and TPS61088 reference designs' footprints and U1 on their boards (#1114).

``tps546c25/footprints/WQFN-FCRLF-33.kicad_mod`` and ``tps61088/footprints/RHL0020A.kicad_mod``
under ``datasets/hand_authored_references`` are written here, by our own writer, from the
lands made from TI's drawings (``silkrein.parts.footprints.land_patterns_ti``, where each
dimension is named with its page). The files they replaced did not agree with TI.

Both designs carry two unrouted scaffold boards, ``good_placement`` and
``good_placement_wip``, with that footprint as U1. :func:`restamp` takes U1 as ``build_pcb``
emits it from ``spec.json`` and puts it in the committed board in U1's place, at U1's
position and under its own uuid. The outline, the rules, the nets and every other part stay
as they are: a whole rebuild would redraw all of them with today's emitter.

Regenerate the committed files, from ``kicad_mcp/``, with::

    PYTHONPATH=$PWD .venv/bin/python -m tests._ti_lands_1114_assets
"""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from unittest import mock

import kicad_mcp  # noqa: F401  (puts packages/ on sys.path before silkrein imports)

REFS = Path(__file__).parent / "datasets" / "hand_authored_references"
STEMS = ("good_placement", "good_placement_wip")
#: The library :func:`restamp` builds from; its name is not left on the board.
LIBRARY = "TiLands"


@dataclass(frozen=True)
class Asset:
    design: str          # directory under REFS
    footprint: str       # the footprint's name, and its file's stem
    builder: str         # in silkrein.parts.footprints

    @property
    def file(self) -> Path:
        return REFS / self.design / "footprints" / f"{self.footprint}.kicad_mod"

    @property
    def boards(self) -> list[Path]:
        return [REFS / self.design / f"{stem}.kicad_pcb" for stem in STEMS]


ASSETS = (Asset("tps546c25", "WQFN-FCRLF-33", "wqfn_fcrlf33"),
          Asset("tps61088", "RHL0020A", "vqfn_rhl0020a"))


class AssetError(RuntimeError):
    """A committed file is not shaped as this script expects."""


def generate_footprint(asset: Asset, out_dir: Path) -> Path:
    """Write the asset's ``.kicad_mod`` under ``out_dir`` and return its path."""
    from silkrein.parts import footprints
    from silkrein.parts.footprints.library import save_current_format

    build: Callable = getattr(footprints, asset.builder)
    path, notes = save_current_format(build(name=asset.footprint), Path(out_dir), asset.footprint)
    if notes:
        raise AssetError(asset.footprint, notes)
    return path


def footprint_block(text: str, ref: str = "U1") -> tuple[int, int]:
    """Where the board's footprint ``ref`` starts and ends in ``text``."""
    for m in re.finditer(r"^\t\(footprint .*?^\t\)\n", text, re.MULTILINE | re.DOTALL):
        if f'(property "Reference" "{ref}"' in m.group():
            return m.span()
    raise AssetError(ref, "not on the board")


def _identity(block: str) -> re.Match:
    """The uuid and position lines that make a block this part on this board."""
    found = re.search(r'^\t\t\(uuid "[^"]+"\)\n\t\t\(at (?P<at>[^)]+)\)\n', block, re.MULTILINE)
    if not found:
        raise AssetError("U1", "no uuid and position line")
    return found


def pads(text: str) -> list[tuple]:
    """U1's pads on a board, sorted: number, kind, shape, position and angle, size, layers,
    mask margin, drawn outline and net name. It is what the land is, and it reads the same
    after KiCad has saved the board, which rewrites the block's text."""
    from silkrein.core import sexpr
    from silkrein.core.pad_rect import parse_at

    def numbers(node: list) -> tuple[float, ...]:
        return tuple(round(float(v), 6) for v in node[1:])

    start, end = footprint_block(text)
    out = []
    for pad in sexpr.find_all(sexpr.loads(text[start:end]), "pad"):
        x, y, angle = parse_at(pad)
        margin, net = sexpr.first(pad, "solder_mask_margin"), sexpr.first(pad, "net")
        drawn = sexpr.first(pad, "primitives") or []
        outline = [numbers(xy) for poly in sexpr.find_all(drawn, "gr_poly")
                   for xy in sexpr.first(poly, "pts")[1:]]
        out.append((str(pad[1]), str(pad[2]), str(pad[3]),
                    (round(x, 6), round(y, 6), round(angle % 360, 6)),
                    numbers(sexpr.first(pad, "size")),
                    tuple(sorted(map(str, sexpr.first(pad, "layers")[1:]))),
                    numbers(margin) if margin else (), tuple(outline),
                    str(net[-1]) if net else ""))
    return sorted(out)


def _with_nets_of(new: str, old: str) -> str:
    """``new`` with each net written as ``old`` writes it: KiCad 10 saves ``(net "GND")``
    where our emitter writes ``(net 12 "GND")``, and numbers belong to one board."""
    net = re.compile(r'\(net (?:\d+ )?("[^"]*")\)')
    written = {m.group(1): m.group() for m in net.finditer(old)}
    missing = {m.group(1) for m in net.finditer(new)} - written.keys()
    if missing:
        raise AssetError("U1", f"nets not on the board's U1: {sorted(missing)}")
    return net.sub(lambda m: written[m.group(1)], new)


def restamp(asset: Asset, board: Path, mod: Path) -> str:
    """The text of ``board`` with U1 drawn from ``mod``, where U1 is now and turned as it is.

    U1 is built at that rotation, because a board file's pad angles include the footprint's.
    The build reads the footprint from a library, not from the catalog under its bare name:
    the catalog keeps copper only, and would lose the mask margins and paste windows."""
    from kicad_mcp.authoring import build_pcb

    text = board.read_text(encoding="utf-8")
    start, end = footprint_block(text)
    old = text[start:end]
    if '\n\t\t(layer "F.Cu")\n' not in old:
        raise AssetError("U1", "not on the front of the board")
    x, y, *angle = map(float, _identity(old).group("at").split())
    spec = json.loads((REFS / asset.design / "spec.json").read_text(encoding="utf-8"))
    ic, = (part for part in spec["parts"] if part["ref"] == "U1")
    ic["footprint"] = f"{LIBRARY}:{asset.footprint}"
    ic["pcb_at_mm"], ic["pcb_rotation_deg"] = [x, y], angle[0] if angle else 0.0
    with tempfile.TemporaryDirectory(prefix="restamp_") as tmp:
        library = Path(tmp) / "libs" / f"{LIBRARY}.pretty"
        library.mkdir(parents=True)
        shutil.copyfile(mod, library / f"{asset.footprint}.kicad_mod")
        built = Path(tmp) / board.name
        with mock.patch.dict(os.environ, KICAD_FOOTPRINT_DIR=str(library.parent)):
            build_pcb(spec, built, place_board=False, center_on_page=False)
        fresh = built.read_text(encoding="utf-8")
    a, b = footprint_block(fresh)
    new = fresh[a:b].replace(f'(footprint "{LIBRARY}:', '(footprint "', 1)
    new = new.replace(_identity(new).group(), _identity(old).group(), 1)
    return text[:start] + _with_nets_of(new, old) + text[end:]


def main() -> None:
    """Regenerate the committed files in place."""
    for asset in ASSETS:
        with tempfile.TemporaryDirectory(prefix="ti_lands_1114_") as tmp:
            shutil.copyfile(generate_footprint(asset, Path(tmp)), asset.file)
        print(asset.file)
        for board in asset.boards:
            board.write_text(restamp(asset, board, asset.file), encoding="utf-8")
            print(board)


if __name__ == "__main__":
    main()
