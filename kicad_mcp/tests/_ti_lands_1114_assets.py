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
    found = re.search(r'^\t\t\(uuid "[^"]+"\)\n\t\t\(at [^)]+\)\n', block, re.MULTILINE)
    if not found:
        raise AssetError("U1", "no uuid and position line")
    return found


def restamp(asset: Asset, board: Path, mod: Path) -> str:
    """The text of ``board`` with U1 drawn from ``mod``.

    The build reads the footprint from a library, not from the catalog under its bare name:
    the catalog keeps copper only, and would lose the mask margins and paste windows."""
    from kicad_mcp.authoring import build_pcb

    text = board.read_text(encoding="utf-8")
    start, end = footprint_block(text)
    spec = json.loads((REFS / asset.design / "spec.json").read_text(encoding="utf-8"))
    ic, = (part for part in spec["parts"] if part["ref"] == "U1")
    ic["footprint"] = f"{LIBRARY}:{asset.footprint}"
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
    new = new.replace(_identity(new).group(), _identity(text[start:end]).group(), 1)
    return text[:start] + new + text[end:]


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
