"""Write ``(model …)`` blocks into ``.kicad_mod`` files.

KiCad's footprint format puts 3D-model references near the end of the
outer ``(footprint …)`` S-expression. We append one ``(model …)`` block
per attached STEP, supporting three path styles:

- ``"kiprjmod"`` — ``${KIPRJMOD}/<rel>`` (relative to the project containing
  the footprint). Default for per-slug bundles. ``<rel>`` needs the project
  directory: the caller gives it, or :func:`infer_project_root` finds it.
- ``"kicad_3dmodel_dir"`` — ``${KICAD10_3DMODEL_DIR}/<lib>/<file>.step``.
  Default for shared-library installs. KiCad looks in its own model tree, so a
  file that is not there gets a warning.
- ``"absolute"`` — literal absolute path. Debug / ad-hoc only.

A model outside the project cannot be named relative to it. One in KiCad's own
model tree is then written with KiCad's variable; any other gets its absolute
path. An absolute path opens on this machine only and discloses its directories
to whoever gets the library, so every one written is named in ``warnings``.

Existing blocks pointing at the same target, under any name of KiCad's model
variable, are replaced in-place
(idempotent regeneration); other blocks are preserved untouched so
hand-attached supplementary models survive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from silkrein.core import sexpr
from silkrein.core.kicad_install import (
    MODEL_DIR_VAR,
    MODEL_DIR_VAR_RE,
    detect_kicad_3dmodel_dir,
)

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
    project_root: Path | None = None   # what ${KIPRJMOD} was taken to be
    project_root_from: str | None = None   # "given" | "kicad_pro" | "guessed"


# --- project directory ----------------------------------------------------


def _holds_a_project(directory: Path) -> bool:
    try:
        return any(directory.glob("*.kicad_pro"))
    except OSError:                       # a directory above that may not be read
        return False


def infer_project_root(kicad_mod_path: Path | str) -> tuple[Path, str]:
    """``(directory, how)`` for the project a footprint file belongs to.

    ``"kicad_pro"``: the nearest directory above it that holds a
    ``.kicad_pro``. ``"guessed"``: there is none, so the directory holding the
    ``.pretty`` library, or the footprint's own when it is in no library.
    """
    here = Path(kicad_mod_path).resolve().parent
    for directory in (here, *here.parents):
        if _holds_a_project(directory):
            return directory, "kicad_pro"
    return (here.parent if here.suffix == ".pretty" else here), "guessed"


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

    ``library_subdir`` is the directory name shown after ``${KICAD10_3DMODEL_DIR}/``
    when ``path_style="kicad_3dmodel_dir"`` — typically the ``.3dshapes`` dir
    that holds the STEP file. Ignored for other path styles.

    ``project_root`` is the directory ``${KIPRJMOD}`` stands for. Defaults to
    :func:`infer_project_root`; the result says which was used and how it was
    found.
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

    if project_root is not None:
        root, root_from = Path(project_root), "given"
        if not root.is_dir():
            return AttachResult(
                ok=False, kicad_mod_path=mod, model_ref="", replaced_existing=False,
                error=f"project directory not found: {root}",
            )
    else:
        root, root_from = infer_project_root(mod)

    model_ref, warnings = _render_path(
        model=model,
        style=path_style,
        library_subdir=library_subdir,
        project_root=root,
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

    stripped, replaced = text, False
    # The same file may have been attached earlier by its absolute path, or
    # under another name of KiCad's model variable.
    for ref in (model_ref, str(model.resolve()), *_other_spellings(text, model_ref)):
        stripped, also = _strip_existing_block(stripped, ref)
        replaced = replaced or also
    updated = _insert_before_outer_close(stripped, new_block)
    mod.write_text(updated)

    return AttachResult(
        ok=True,
        kicad_mod_path=mod,
        model_ref=model_ref,
        replaced_existing=replaced,
        warnings=warnings,
        project_root=root,
        project_root_from=root_from,
    )


# --- path rendering -------------------------------------------------------


def _absolute_path_warning(ref: str, why: str) -> str:
    return (f"wrote an absolute path of this machine into the footprint "
            f"({why}): {ref} — it opens nowhere else and discloses this "
            "machine's directories")


def _outside_project(model: Path, project_root: Path) -> tuple[str, str]:
    """``(reference, warning)`` for a model ``${KIPRJMOD}`` cannot name."""
    where = f"the model is outside the project directory {project_root}"
    stock = detect_kicad_3dmodel_dir()
    if stock is not None and model.is_relative_to(stock.resolve()):
        rel = model.relative_to(stock.resolve()).as_posix()
        ref = f"${{{MODEL_DIR_VAR}}}/{rel}"
        return ref, f"{where}, in KiCad's own model tree: wrote {ref}"
    ref = str(model)
    return ref, _absolute_path_warning(
        ref, f"{where}; copy it into the project, or give the project directory")


def _render_path(
    *,
    model: Path,
    style: str,
    library_subdir: Optional[str],
    project_root: Path,
) -> tuple[str, tuple[str, ...]]:
    """``(reference, warnings)``."""
    if style == PATH_STYLE_ABSOLUTE:
        ref = str(model.resolve())
        return ref, (_absolute_path_warning(ref, "path_style is 'absolute'"),)

    if style == PATH_STYLE_KIPRJMOD:
        try:
            rel = model.resolve().relative_to(project_root.resolve())
        except ValueError:
            ref, warning = _outside_project(model.resolve(), project_root)
            return ref, (warning,)
        return f"${{KIPRJMOD}}/{rel.as_posix()}", ()

    # PATH_STYLE_KICAD_3D
    subdir = library_subdir or model.parent.name
    ref = f"${{{MODEL_DIR_VAR}}}/{subdir}/{model.name}"
    tree = detect_kicad_3dmodel_dir()
    if tree is not None and (tree / subdir / model.name).is_file():
        return ref, ()
    warning = (f"KiCad looks for {ref} in its own model tree, and the file is "
               f"not there: put {subdir}/{model.name} in that tree, or set "
               f"{MODEL_DIR_VAR} to the directory that holds {subdir}, else the "
               "part renders and exports with no model")
    return ref, (warning,)


# --- indent detection -----------------------------------------------------


def _detect_indent_style(text: str) -> tuple[str, str]:
    """Return ``(indent_unit, base_indent)``.

    The ``.kicad_mod`` files we see in the wild use either:
    - **tab** indentation (UL bundles): outer items at one tab, nested at two
    - **2-space** indentation (older generators): outer at 2 spaces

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


def _other_spellings(text: str, model_ref: str) -> list[str]:
    """The references in ``text`` that name ``model_ref``'s file in KiCad's
    model tree through another of that tree's variable names."""
    wanted = MODEL_DIR_VAR_RE.match(model_ref)
    if wanted is None:
        return []
    found = {m.group(1) for m in _MODEL_HEADER_RE.finditer(text)}
    return [ref for ref in sorted(found - {model_ref})
            if (m := MODEL_DIR_VAR_RE.match(ref)) and m.group(2) == wanted.group(2)]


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
    "infer_project_root",
]
