"""Write ``(model …)`` blocks into ``.kicad_mod`` files.

KiCad's footprint format puts 3D-model references near the end of the
outer ``(footprint …)`` S-expression. We append one ``(model …)`` block
per attached STEP, supporting three path styles:

- ``"kiprjmod"`` — ``${KIPRJMOD}/<rel>`` (relative to the project containing
  the footprint). Default for per-slug bundles.
- ``"kicad_3dmodel_dir"`` — ``${KICAD_3DMODEL_DIR}/<lib>/<file>.step``.
  Default for shared-library installs.
- ``"absolute"`` — literal absolute path. Debug / ad-hoc only.

Existing blocks pointing at the same target are replaced in-place
(idempotent regeneration); other blocks are preserved untouched so
hand-attached supplementary models survive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkroute.core import sexpr

PATH_STYLE_KIPRJMOD = "kiprjmod"
PATH_STYLE_KICAD_3D = "kicad_3dmodel_dir"
PATH_STYLE_ABSOLUTE = "absolute"
_PATH_STYLES = frozenset({PATH_STYLE_KIPRJMOD, PATH_STYLE_KICAD_3D, PATH_STYLE_ABSOLUTE})


@dataclass(frozen=True)
class AttachResult:
    ok: bool
    kicad_mod_path: Path
    model_ref: str               # the path string that ended up in the (model …)
    replaced_existing: bool      # True if we overwrote a prior block at the same target
    warnings: tuple[str, ...] = ()
    error: Optional[str] = None


# --- main entry point -----------------------------------------------------


def attach_model(
    kicad_mod_path: Path | str,
    model_path: Path | str,
    *,
    offset_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    rotate_xyz: tuple[float, float, float] = (0.0, 0.0, 0.0),
    scale_xyz: tuple[float, float, float] = (1.0, 1.0, 1.0),
    path_style: str = PATH_STYLE_KIPRJMOD,
    library_subdir: Optional[str] = None,
    project_root: Optional[Path | str] = None,
) -> AttachResult:
    """Append (or replace) a ``(model …)`` block referencing ``model_path``.

    ``library_subdir`` is the directory name shown after ``${KICAD_3DMODEL_DIR}/``
    when ``path_style="kicad_3dmodel_dir"`` — typically the ``.3dshapes`` dir
    that holds the STEP file. Ignored for other path styles.

    ``project_root`` is the directory the footprint considers "project"
    when computing a ``${KIPRJMOD}`` relative path. Defaults to the
    footprint's parent directory — fine for per-slug layouts where the
    ``.kicad_mod`` and the ``.step`` live in the same folder.
    """
    if path_style not in _PATH_STYLES:
        return AttachResult(
            ok=False,
            kicad_mod_path=Path(kicad_mod_path),
            model_ref="",
            replaced_existing=False,
            error=f"unknown path_style: {path_style!r}",
        )

    mod = Path(kicad_mod_path)
    model = Path(model_path)
    if not mod.is_file():
        return AttachResult(
            ok=False, kicad_mod_path=mod, model_ref="", replaced_existing=False,
            error=f"footprint not found: {mod}",
        )

    model_ref = _render_path(
        model=model,
        style=path_style,
        library_subdir=library_subdir,
        project_root=Path(project_root) if project_root else mod.parent,
    )

    text = mod.read_text()
    indent_unit, base_indent = _detect_indent_style(text)
    new_block = _format_model_block(
        model_ref=model_ref,
        offset_xyz=offset_xyz,
        rotate_xyz=rotate_xyz,
        scale_xyz=scale_xyz,
        indent_unit=indent_unit,
        base_indent=base_indent,
    )

    stripped, replaced = _strip_existing_block(text, model_ref)
    updated = _insert_before_outer_close(stripped, new_block)
    mod.write_text(updated)

    return AttachResult(
        ok=True,
        kicad_mod_path=mod,
        model_ref=model_ref,
        replaced_existing=replaced,
    )


# --- path rendering -------------------------------------------------------


def _render_path(
    *,
    model: Path,
    style: str,
    library_subdir: Optional[str],
    project_root: Path,
) -> str:
    if style == PATH_STYLE_ABSOLUTE:
        return str(model.resolve())

    if style == PATH_STYLE_KIPRJMOD:
        try:
            rel = model.resolve().relative_to(project_root.resolve())
        except ValueError:
            # Model lives outside the project tree — fall back to absolute.
            # Caller should usually copy/symlink first; we don't second-guess.
            return str(model.resolve())
        return f"${{KIPRJMOD}}/{rel.as_posix()}"

    # PATH_STYLE_KICAD_3D
    subdir = library_subdir or model.parent.name
    return f"${{KICAD_3DMODEL_DIR}}/{subdir}/{model.name}"


# --- indent detection -----------------------------------------------------


def _detect_indent_style(text: str) -> tuple[str, str]:
    """Return ``(indent_unit, base_indent)``.

    The ``.kicad_mod`` files we see in the wild use either:
    - **tab** indentation (UL bundles): outer items at one tab, nested at two
    - **2-space** indentation (KicadModTree emitter): outer at 2 spaces

    Returns the per-level unit and the leading indent of top-level items
    inside ``(footprint …)``. Defaults to 2-space if we can't tell.
    """
    # Find the first line that looks like a top-level item: a `(` preceded
    # by some leading whitespace, sitting between the (footprint header
    # and the closing `)`. The `(pad ...)` / `(fp_line ...)` lines are
    # near-universal so use them as the canary.
    for line in text.splitlines():
        stripped = line.lstrip()
        if stripped.startswith(("(pad ", "(fp_line ", "(fp_text ", "(attr ", "(layer ")):
            indent = line[: len(line) - len(stripped)]
            if not indent:
                continue
            # Single tab? Use tabs throughout.
            if indent.startswith("\t"):
                return "\t", "\t"
            # Spaces — count and use that as the unit.
            return indent, indent
    return "  ", "  "


# --- model block formatter -----------------------------------------------


def _xyz(triple: tuple[float, float, float]) -> str:
    """Format an xyz triple — integers stay integer, floats keep up to 6 sig figs."""

    def one(n: float) -> str:
        if n == int(n):
            return str(int(n))
        s = f"{n:.6f}".rstrip("0").rstrip(".")
        return s or "0"

    return f"{one(triple[0])} {one(triple[1])} {one(triple[2])}"


def _format_model_block(
    *,
    model_ref: str,
    offset_xyz: tuple[float, float, float],
    rotate_xyz: tuple[float, float, float],
    scale_xyz: tuple[float, float, float],
    indent_unit: str,
    base_indent: str,
) -> str:
    """Render the ``(model …)`` block.

    Matches the UL convention — multi-line, nested xyz on its own line.
    Always emit offset → scale → rotate in that order; that's the order
    KiCad's own writer uses on save.
    """
    i1 = base_indent
    i2 = base_indent + indent_unit
    i3 = base_indent + indent_unit + indent_unit
    return (
        f'{i1}(model "{sexpr.escape(model_ref)}"\n'
        f"{i2}(offset\n{i3}(xyz {_xyz(offset_xyz)})\n{i2})\n"
        f"{i2}(scale\n{i3}(xyz {_xyz(scale_xyz)})\n{i2})\n"
        f"{i2}(rotate\n{i3}(xyz {_xyz(rotate_xyz)})\n{i2})\n"
        f"{i1})"
    )


# --- existing-block surgery ----------------------------------------------


_MODEL_HEADER_RE = re.compile(r'^\s*\(model\s+"([^"]+)"', re.M)


def _strip_existing_block(text: str, model_ref: str) -> tuple[str, bool]:
    """Remove any existing ``(model "<model_ref>" …)`` blocks via paren-depth
    walk. Other models are kept intact.

    Returns ``(updated_text, replaced)`` where ``replaced`` is True iff at
    least one block was removed.
    """
    replaced = False
    while True:
        m = None
        for match in _MODEL_HEADER_RE.finditer(text):
            if match.group(1) == model_ref:
                m = match
                break
        if m is None:
            return text, replaced

        # Walk forward to find the matching close paren.
        start = m.start()
        depth = 0
        i = start
        end = None
        while i < len(text):
            c = text[i]
            if c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
            i += 1
        if end is None:
            # Malformed file — give up rather than corrupt it further.
            return text, replaced

        # Eat any trailing newline so we don't leave a blank line.
        trailing = end
        while trailing < len(text) and text[trailing] in (" ", "\t"):
            trailing += 1
        if trailing < len(text) and text[trailing] == "\n":
            trailing += 1

        text = text[:start] + text[trailing:]
        replaced = True


# --- insertion before outer close ----------------------------------------


def _insert_before_outer_close(text: str, block: str) -> str:
    """Insert ``block`` immediately before the outer ``(footprint …)``'s
    closing ``)``. We don't need a full paren walk — the outer close is
    always the LAST ``)`` in the file, with at most trailing whitespace
    after it. Anything more elaborate (e.g. comments after) we conservatively
    fall back to appending the block + a final newline."""
    rstripped = text.rstrip()
    if rstripped.endswith(")"):
        head = rstripped[:-1].rstrip("\n")
        return f"{head}\n{block}\n)\n"
    # Unexpected file shape — append and hope.
    return text.rstrip() + "\n" + block + "\n"


__all__ = [
    "AttachResult",
    "PATH_STYLE_ABSOLUTE",
    "PATH_STYLE_KICAD_3D",
    "PATH_STYLE_KIPRJMOD",
    "attach_model",
]
