"""Save generated Footprints into a .pretty library directory."""
from __future__ import annotations

import re
import shutil
import tempfile
from collections.abc import Iterable
from pathlib import Path

from KicadModTree import Footprint, KicadFileHandler, Pad
from KicadModTree.util.kicad_util import SexprSerializer

_EXPONENT_PAD = re.compile(r"\(pad (\d+[Ee]\d+) ")


def save_to_pretty(fp: Footprint, pretty_dir: Path | str, filename: str | None = None) -> Path:
    """Write ``fp`` as ``{pretty_dir}/{filename or fp.name}.kicad_mod``.

    A ``.pretty`` directory is just a folder that KiCad treats as a footprint
    library. Can be registered in fp-lib-table or used ad-hoc.
    """
    pretty = Path(pretty_dir)
    pretty.mkdir(parents=True, exist_ok=True)

    base = filename or getattr(fp, "name", None) or _infer_name(fp)
    if not base.endswith(".kicad_mod"):
        base += ".kicad_mod"
    out = pretty / base
    _FileHandler(fp).writeFile(str(out))
    return out


class _FileHandler(KicadFileHandler):
    """KicadModTree's writer plus what it has no field for: a pad with a
    ``kicad_property`` attribute gets ``(property <value>)`` (SR-3051), and a
    footprint's ``kicad_zones`` are written as they are (keep-out areas, #573)."""

    def serialize(self, **kwargs):
        # Unquoted, a staggered grid's ball "1E10" reads back as a number.
        return _EXPONENT_PAD.sub(r'(pad "\1" ', super().serialize(**kwargs))

    def _serializeTree(self):  # noqa: N802  KicadModTree's name
        out = super()._serializeTree()
        for zone in getattr(self.kicad_mod, "kicad_zones", ()):
            out += [zone, SexprSerializer.NEW_LINE]
        return out

    def _serialize_Pad(self, node):  # KicadModTree dispatches on this name
        out = super()._serialize_Pad(node)
        prop = getattr(node, "kicad_property", None)
        if prop:
            out.append(["property", prop])
        return out


def _infer_name(fp: Footprint) -> str:
    # KicadModTree's Footprint stores the name on construction; access via attribute
    # lookups that vary across versions.
    for attr in ("name", "_name"):
        val = getattr(fp, attr, None)
        if val:
            return str(val)
    raise ValueError("Footprint has no discoverable name; pass filename explicitly.")


def mount_from_pads(pads: Iterable[tuple[str, str]]) -> str | None:
    """``"smd"`` / ``"through_hole"`` as ``(number, type)`` pads justify it, else ``None``.

    ``type`` is KiCad's word (``smd``, ``thru_hole``; any other has no vote).
    Counted per distinct numbered pad, where a number with any SMD copper is
    SMD: a QFN's thermal vias share the exposed pad's number, and a USB-C
    receptacle's plated shell legs are one number beside 16 soldered signals.
    Majority wins, a tie is through-hole (it cannot be reflowed alone). NPTH and
    unnumbered mechanical pads have no vote unless nothing else is soldered.

    Of the stock footprints that mix both pad types the rule reproduces the
    ``attr`` of 629 of 633 (KiCad 10.0.0; 632 of 636 in 10.0.4), "any plated
    hole" 39 (SR-3035, SR-3047). Wrong: the Amphenol 12401548E4-2A USB-C (2 files,
    its second signal row is plated), and SOT-227 and the Raspberry Pi Pico,
    which are through-hole though every number has SMD copper too.
    """
    soldered = [(n, t) for n, t in pads if t in (Pad.TYPE_SMT, Pad.TYPE_THT)]
    voters = [(n, t) for n, t in soldered if n] or soldered
    if not voters:
        return None
    smd = {n for n, t in voters if t == Pad.TYPE_SMT}
    drilled = {n for n, _t in voters} - smd
    return "smd" if len(smd) > len(drilled) else "through_hole"


def attr_from_pads(pads: Iterable[tuple[str, str]]) -> str | None:
    """:func:`mount_from_pads` for a vendor's file, whose own mark can stand.

    No opinion on a footprint the rule calls SMD although every SMD number is
    drilled too: vias in every land and a solder-it-either-way module look the
    same (in stock KiCad only SOT-227 and the Raspberry Pi Pico, both
    through-hole). Not in the shared rule because a generated footprint has no
    mark to fall back on: unstated, ``fp upgrade`` would make it ``through_hole``.
    """
    pads = list(pads)
    mount = mount_from_pads(pads)
    voters = [p for p in pads if p[0]] or pads
    smd = {n for n, kind in voters if kind == Pad.TYPE_SMT}
    drilled = {n for n, kind in voters if kind == Pad.TYPE_THT}
    return None if mount == "smd" and smd <= drilled else mount


def mount_type(fp: Footprint) -> str | None:
    """:func:`mount_from_pads` of a KicadModTree footprint's own pads."""
    return mount_from_pads(
        (str(n.number), n.type) for n in fp.serialize() if isinstance(n, Pad))


def with_mount_attr(fp: Footprint) -> Footprint:
    """Set ``fp``'s ``(attr …)`` from its pads unless the caller already did.

    A footprint that states no ``attr`` comes out of ``kicad-cli fp upgrade`` as
    ``through_hole``, and an SMD part so marked has no row in ``pcb export pos
    --smd-only`` (SR-3035). Every generator ends with this; returns ``fp``.
    """
    if not fp.attribute:
        mount = mount_type(fp)
        if mount:
            fp.setAttribute(mount)
    return fp


def upgrade_saved_footprint(mod_path: Path | str) -> str | None:
    """Rewrite one legacy ``(module …)`` ``.kicad_mod`` as ``(footprint …)``.

    KicadModTree writes the KiCad-5 ``(module …)`` form, which the authoring
    layer refuses (``FootprintResolutionError``); ``kicad-cli fp upgrade`` is
    the authoritative converter (the form differs by more than its head token).
    It runs on a private copy, because it rewrites a whole directory and the
    target ``.pretty`` may hold footprints this call did not make.

    Best-effort: returns a warning when the file is still legacy (no kicad-cli,
    or the upgrade refused it), else ``None``. Never raises — a missing
    kicad-cli must not sink geometry that is correct.
    """
    mod_path = Path(mod_path)
    try:
        if not mod_path.read_text(encoding="utf-8").lstrip().startswith("(module"):
            return None
    except (OSError, UnicodeDecodeError):
        return None
    try:
        from silkroute.core.cli import KiCadCli
        cli = KiCadCli()
        with tempfile.TemporaryDirectory(prefix="fp_upgrade_") as tmp:
            stage = Path(tmp) / "stage.pretty"
            stage.mkdir()
            staged = stage / mod_path.name
            shutil.copyfile(mod_path, staged)
            res = cli.upgrade_footprint_library(stage)
            upgraded = staged.read_text(encoding="utf-8")
        if upgraded.lstrip().startswith("(footprint"):
            mod_path.write_text(upgraded, encoding="utf-8")
            return None
    except Exception as exc:  # best-effort, see docstring
        return (
            f"footprint: {mod_path.name} is in the legacy '(module …)' "
            f"format and could not be upgraded ({exc}); run 'kicad-cli "
            f"fp upgrade {mod_path.parent}' — build_project needs '(footprint …)'"
        )
    return (
        f"footprint: {mod_path.name} is still in the legacy "
        f"'(module …)' format after 'kicad-cli fp upgrade' "
        f"(rc={res.returncode}); build_project will refuse it"
    )


def save_current_format(
    fp: Footprint, pretty_dir: Path | str, filename: str | None = None,
) -> tuple[Path, list[str]]:
    """:func:`save_to_pretty`, then :func:`upgrade_saved_footprint`.

    ``(path, warnings)`` — what a tool that hands the file to ``build_pcb``
    should call (SR-3035).
    """
    out = save_to_pretty(with_mount_attr(fp), pretty_dir, filename)
    note = upgrade_saved_footprint(out)
    return out, [note] if note else []
