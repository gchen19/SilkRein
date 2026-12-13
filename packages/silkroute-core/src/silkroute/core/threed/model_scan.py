"""Refuse a board whose ``(model …)`` paths leave the workspace (SR-2699).

SR-2655 keeps the server's own reads of a 3D model inside the workspace or
KiCad's 3D model directory (:func:`kicad_mcp.lib_id_policy.model_path_refusal`).
But kicad-cli resolves a board's ``(model "…")`` paths itself when it exports
STEP / GLB / STL / VRML, and the output embeds the geometry of whatever file
the path names — ``(model "/etc/x.step")`` or
``(model "${KICAD10_3DMODEL_DIR}/../../../x.step")`` in a board inside the root
would copy that file into the export. The argument table cannot see a path in
board content, so every kicad-cli call that loads 3D models scans the board
first with :func:`refuse_escaping_models`.

Under ``KICAD_MCP_WORKSPACE_ROOT`` (and only then; unset is unchanged), a
model path is refused when it

* expands (``${KIPRJMOD}``, ``${KICAD*3DMODEL_DIR}``, any set env var, as
  :func:`kicad_mcp.kicad_install.expand_model_path` does) to a file outside
  the workspace and KiCad's 3D model directory — whether or not it exists; or
* keeps a variable this server cannot resolve, other than a 3D-model-dir
  variable whose remainder is a plain relative path (kicad-cli resolves that
  from its own install, and no ``..`` can climb out of it).

Embedded models (``kicad-embed://``) live inside the board and are allowed.
"""
from __future__ import annotations

import re
from pathlib import Path, PurePosixPath

from .. import sexpr
from ..kicad_install import expand_model_path
from ..lib_id_policy import LibIdRefused, model_path_refusal
from ..workspace import ENV_VAR, workspace_root

__all__ = ["ModelPathRefused", "board_model_refusals", "refuse_escaping_models"]

_EMBED_PREFIX = "kicad-embed://"
_MODEL_DIR_VAR_RE = re.compile(r"^\$\{(KISYS3DMOD|KICAD[0-9]*_3DMODEL_DIR)\}[/\\]?(.*)$")


class ModelPathRefused(LibIdRefused):
    """A board names a 3D model outside the workspace (``error_type: input``)."""


def _unresolved_refusal(path_raw: str) -> str | None:
    m = _MODEL_DIR_VAR_RE.match(path_raw)
    if m:
        rest = PurePosixPath(m.group(2).replace("\\", "/"))
        if not rest.is_absolute() and ".." not in rest.parts and "${" not in m.group(2):
            return None
    return (f"model path {path_raw!r} names a path variable this server "
            f"cannot resolve — not exported because {ENV_VAR} is set")


def _path_refusal(path_raw: str, pcb_dir: Path) -> str | None:
    if not path_raw or path_raw.startswith(_EMBED_PREFIX):
        return None
    p = expand_model_path(path_raw, pcb_dir=pcb_dir)
    if p is None:
        return _unresolved_refusal(path_raw)
    return model_path_refusal(path_raw, p)


def _fp_reference(fp_node: list) -> str:
    for prop in sexpr.find_all(fp_node, "property"):
        if len(prop) >= 3 and str(prop[1]) == "Reference":
            return str(prop[2])
    # Old-format fallback: (fp_text reference "R1" …)
    for t in sexpr.find_all(fp_node, "fp_text"):
        if len(t) >= 3 and str(t[1]) == "reference":
            return str(t[2])
    return "?"


def _board_model_paths(pcb: Path) -> list[tuple[str, str]]:
    """``[(ref, model path)]`` for every ``(model …)`` of every placed
    footprint in ``pcb``: the footprints and model paths
    :func:`kicad_mcp.threed.heights.iter_pcb_footprints` reads, without the
    pad and courtyard geometry this scan has no use for (SR-3087)."""
    doc = sexpr.load(pcb)
    out: list[tuple[str, str]] = []
    for fp in sexpr.find_all(doc, "footprint"):
        if len(fp) < 2 or not isinstance(fp[1], str):
            continue
        at = sexpr.first(fp, "at")
        if at is None or len(at) < 3:
            continue
        ref = _fp_reference(fp)
        out.extend((ref, str(m[1])) for m in sexpr.find_all(fp, "model") if len(m) > 1)
    return out


def board_model_refusals(pcb: Path | str) -> list[dict]:
    """``[{"ref", "path", "reason"}]`` for every ``(model …)`` in ``pcb`` that
    may not be loaded under the workspace root; ``[]`` with no root set."""
    if workspace_root() is None:
        return []
    pcb = Path(pcb)
    if not pcb.is_file():
        return []          # nothing to load; kicad-cli reports the missing board
    try:
        records = _board_model_paths(pcb)
    except Exception as e:  # unscannable under a root ⇒ not provably safe
        msg = (f"{pcb}: could not scan the board's 3D model paths ({e}) — "
               f"not exported because {ENV_VAR} is set")
        raise ModelPathRefused(msg) from None
    out = []
    for ref, path_raw in records:
        reason = _path_refusal(path_raw, pcb.parent)
        if reason:
            out.append({"ref": ref, "path": path_raw, "reason": reason})
    return out


def refuse_escaping_models(pcb: Path | str) -> None:
    """Raise :class:`ModelPathRefused` naming each footprint ref + model path
    that would be loaded from outside the workspace. No-op with no root."""
    bad = board_model_refusals(pcb)
    if bad:
        lines = "; ".join(f"footprint {b['ref']}: {b['reason']}" for b in bad)
        msg = f"{pcb}: {len(bad)} 3D model path(s) refused — {lines}"
        raise ModelPathRefused(msg)
