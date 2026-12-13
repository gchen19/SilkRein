"""Export a copy of a board with its workspace-escaping ``(model …)`` nodes
stripped, instead of refusing it (SR-2740, the opt-in follow-up to SR-2699).

:func:`kicad_mcp.threed.model_scan.refuse_escaping_models` refuses a 3D export
whose board names a model outside ``KICAD_MCP_WORKSPACE_ROOT``. With
``on_escaping_models="strip"`` the export runs on a temp copy instead:

* every ``(model …)`` node the scan refuses is removed from the copy, and each
  one is reported as ``{"ref", "path", "reason"}``;
* the copy lives in a fresh temp directory, so the user's board is never
  written. Kept models whose path depends on the board's directory
  (``${KIPRJMOD}/…`` or a relative path) are rewritten to the absolute path
  they named, which the scan already proved is inside the workspace or KiCad's
  3D model directory;
* the copy is scanned again before kicad-cli sees it, and any disagreement
  between the scan and the strip refuses (fail closed).

Without a workspace root nothing is refused, so nothing is stripped and the
original board is exported as before.
"""
from __future__ import annotations

import contextlib
import shutil
import tempfile
from collections.abc import Iterator
from pathlib import Path

from .. import sexpr
from .model_scan import ModelPathRefused, board_model_refusals

__all__ = ["ON_ESCAPING_MODELS", "board_copy_for_3d", "strip_model_nodes"]

ON_ESCAPING_MODELS = ("refuse", "strip")
_MODEL_OPEN = "(model"


def _string_end(text: str, i: int) -> int:
    """Index just past the double-quoted string starting at ``text[i]``."""
    i += 1
    while i < len(text) and text[i] != '"':
        i += 2 if text[i] == "\\" else 1
    return i + 1


def _node_end(text: str, start: int) -> int:
    """Index just past the balanced S-expression opening at ``text[start]``."""
    depth, i = 0, start
    while i < len(text):
        c = text[i]
        if c == '"':
            i = _string_end(text, i)
            continue
        depth += (c == "(") - (c == ")")
        i += 1
        if depth == 0:
            return i
    msg = "unbalanced (model …) node"
    raise ValueError(msg)


def _model_spans(text: str) -> Iterator[tuple[int, int]]:
    """``(start, end)`` of every ``(model …)`` node, skipping string bodies."""
    i = 0
    while i < len(text):
        c = text[i]
        if c == '"':
            i = _string_end(text, i)
        elif text.startswith(_MODEL_OPEN, i) and text[i + 6:i + 7] in (" ", "\t", "\r", "\n"):
            end = _node_end(text, i)
            yield i, end
            i = end
        else:
            i += 1


_quote = sexpr.quote            # the shared KiCad string writer (SR-3518)


def _pinned_node(node_text: str, path_raw: str, pcb_dir: Path) -> str:
    """``node_text`` with a board-relative model path made absolute."""
    board_relative = not (path_raw.startswith(("${", "kicad-embed://"))
                          or Path(path_raw).is_absolute())
    if not path_raw or not ("${KIPRJMOD}" in path_raw or board_relative):
        return node_text
    from ..kicad_install import expand_model_path
    p = expand_model_path(path_raw, pcb_dir=pcb_dir)
    if p is None:
        return node_text
    head = node_text[len(_MODEL_OPEN):]
    lead = len(head) - len(head.lstrip())
    body = head[lead:]
    if not body.startswith('"'):        # an unquoted path token
        tok_end = len(body.split(None, 1)[0].rstrip(")"))
    else:
        tok_end = _string_end(body, 0)
    return _MODEL_OPEN + head[:lead] + _quote(str(p)) + body[tok_end:]


def strip_model_nodes(text: str, paths: set[str], pcb_dir: Path) -> tuple[str, int]:
    """``text`` with every ``(model …)`` whose path is in ``paths`` removed
    (with its leading indentation) and board-relative kept paths pinned;
    returns ``(new_text, removed_count)``."""
    out, last, removed = [], 0, 0
    for start, end in _model_spans(text):
        node = sexpr.loads(text[start:end])
        path_raw = str(node[1]) if len(node) > 1 else ""
        last_next = end
        if path_raw in paths:
            cut = start
            while cut > last and text[cut - 1] in " \t":
                cut -= 1
            if cut > last and text[cut - 1] == "\n" and text[end:end + 1] == "\n":
                last_next = end + 1      # drop the now-empty line
            out.append(text[last:cut])
            removed += 1
        else:
            out.append(text[last:start])
            out.append(_pinned_node(text[start:end], path_raw, pcb_dir))
        last = last_next
    out.append(text[last:])
    return "".join(out), removed


def _write_stripped_copy(pcb: Path, bad: list[dict], tmp: Path) -> Path:
    text = pcb.read_text()
    new_text, removed = strip_model_nodes(text, {b["path"] for b in bad}, pcb.parent)
    if removed < len(bad):
        msg = (f"{pcb}: the scan refused {len(bad)} 3D model path(s) but only "
               f"{removed} (model …) node(s) could be stripped — not exported")
        raise ModelPathRefused(msg)
    copy = tmp / pcb.name
    copy.write_text(new_text)
    pro = pcb.with_suffix(".kicad_pro")
    if pro.is_file():
        shutil.copy2(pro, tmp / pro.name)
    left = board_model_refusals(copy)
    if left:
        msg = (f"{pcb}: {len(left)} 3D model path(s) still refused after "
               f"stripping — not exported")
        raise ModelPathRefused(msg)
    return copy


@contextlib.contextmanager
def board_copy_for_3d(pcb: Path | str, on_escaping_models: str = "refuse"
                      ) -> Iterator[tuple[Path, list[dict] | None]]:
    """Yield ``(board_to_export, stripped)`` for a kicad-cli 3D export.

    ``"refuse"`` (the default) raises :class:`ModelPathRefused` as SR-2699 does
    and yields ``(pcb, None)`` when nothing escapes. ``"strip"`` yields a temp
    copy with the escaping models removed and ``stripped`` listing each one
    (``[]`` and the original board when nothing escapes); the temp directory
    is deleted when the block exits.
    """
    from .model_scan import refuse_escaping_models

    if on_escaping_models not in ON_ESCAPING_MODELS:
        msg = (f"on_escaping_models must be one of {ON_ESCAPING_MODELS}, "
               f"not {on_escaping_models!r}")
        raise ValueError(msg)
    pcb = Path(pcb)
    if on_escaping_models == "refuse":
        refuse_escaping_models(pcb)
        yield pcb, None
        return
    bad = board_model_refusals(pcb)
    if not bad:
        yield pcb, []
        return
    with tempfile.TemporaryDirectory(prefix="kicad_mcp_strip3d_") as tmp:
        yield _write_stripped_copy(pcb, bad, Path(tmp)), bad
