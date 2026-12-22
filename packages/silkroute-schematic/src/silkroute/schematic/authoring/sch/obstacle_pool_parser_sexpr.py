"""Small readers over emitted s-expression nodes: atoms, justification, ``at`` coordinates, mirror
and uuid.

Split out of :mod:`obstacle_pool_parser` (SR-1945); re-exported there.
"""
from __future__ import annotations

from typing import Optional

from silkroute.core.sexpr import tag_of

# ----------------------------------------------------------------
# Per-form handlers
# ----------------------------------------------------------------


def _find_atom(node: list, head: str) -> Optional[list]:
    for child in node[1:]:
        if isinstance(child, list) and tag_of(child) == head:
            return child
    return None


def _atom_value(node: list, head: str, idx: int = 1) -> Optional:
    sub = _find_atom(node, head)
    if sub is None or len(sub) <= idx:
        return None
    return sub[idx]


def _text_justify(
    effects: Optional[list], *, default_h: str = "left", default_v: str = "center",
) -> tuple[str, str, bool]:
    """Parse ``(effects … (justify <tokens…>))`` → ``(h, v, mirror)``.

    KiCad's ``justify`` clause carries up to one horizontal token
    (``left``/``right``), one vertical token (``top``/``bottom``), and an
    optional ``mirror`` flag (set on text attached to a mirrored symbol —
    it flips the reading direction). Absent a horizontal token KiCad
    centers; absent a vertical token it centers. We return ``default_h`` /
    ``default_v`` so each caller keeps its own historical default (property
    text was treated center-vertically; free text baselines at bottom).
    The s-expr parser yields ``sexpdata.Symbol`` atoms for tokens, so each
    is stringified before matching.
    """
    h = default_h
    v = default_v
    mirror = False
    if effects is None:
        return h, v, mirror
    jn = _find_atom(effects, "justify")
    if jn is None:
        return h, v, mirror
    saw_h = False
    for tok in jn[1:]:
        s = tok.value() if hasattr(tok, "value") else str(tok)
        if s in ("left", "right"):
            h = s
            saw_h = True
        elif s in ("top", "bottom", "center"):
            v = s
        elif s == "mirror":
            mirror = True
    # A justify clause with only a vertical token (rare) means horizontal
    # center; surface that rather than the caller's left default.
    if jn is not None and not saw_h:
        # Only override to center when a justify clause exists but names no
        # horizontal token AND the clause names *something* (vertical
        # or mirror) — an empty justify keeps the default.
        if len(jn) > 1:
            h = "center"
    return h, v, mirror


def _xy(at_node: list) -> tuple[float, float]:
    return (float(at_node[1]), float(at_node[2]))


def _xyr(at_node: list) -> tuple[float, float, int]:
    rot = int(float(at_node[3])) if len(at_node) > 3 else 0
    return (float(at_node[1]), float(at_node[2]), rot)


def _symbol_mirror(node: list) -> Optional[str]:
    """Read a placed symbol's ``(mirror x|y)`` flag → ``"x"`` / ``"y"`` / ``None``.

    KiCad writes ``(mirror x)`` or ``(mirror y)`` on a placed ``(symbol …)`` when
    the instance is reflected (a dual op-amp's shared V± supply unit is emitted
    x-mirrored, for example). The token is a Symbol atom, so normalise to ``str``.
    ``None`` means no reflection — the common single-orientation case, and
    byte-identical with the pre-fix pool.
    """
    mir = _find_atom(node, "mirror")
    if mir is None or len(mir) < 2:
        return None
    tok = mir[1]
    s = tok.value() if hasattr(tok, "value") else str(tok)
    return s if s in ("x", "y") else None


#: What ``sch_gd.verification.canonical`` writes in place of every uuid.
_CANONICAL_UUID = "<UUID>"


def _uuid_or(idx_seed: str, node: list) -> str:
    """The node's uuid, or ``idx_seed`` when it has none.

    #531: a canonical golden's ``<UUID>`` placeholder is no identity. The pool keys
    obstacles by uuid and skips a repeat, so taking it as one left a single symbol
    and a single wire of the whole sheet to score, and every pair finding vanished
    without a word. Such a node is numbered by its place in the file, without a
    ``/``: that separates an owner from its parts in a pool uuid."""
    sub = _find_atom(node, "uuid")
    if sub is None or len(sub) < 2:
        return idx_seed
    if str(sub[1]) == _CANONICAL_UUID:
        return idx_seed.replace("/", "-")
    return str(sub[1])
