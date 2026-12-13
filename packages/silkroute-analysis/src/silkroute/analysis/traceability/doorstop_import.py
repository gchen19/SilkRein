"""SR-2674 — read requirements out of a Doorstop tree into a trace.

`Doorstop <https://doorstop.readthedocs.io>`_ keeps requirements as files in
git: one directory per *document* (its ``.doorstop.yml`` names a ``prefix``
and, below the root document, the ``parent`` document), one YAML file per
*item* (``SYS001.yml``). This reads such a tree as it is on disk — Doorstop
itself is not needed — with these rules:

=========================  ====================================================
item field                 trace field
=========================  ====================================================
file stem (``uid:`` wins)  ``id`` (one the schema forbids gets ``<prefix>-``)
``text``                   ``text`` (stripped; Markdown kept as written)
``links``                  ``parent`` = the FIRST linked item; any further
                           links are reported in ``extra_links`` (a trace
                           requirement has one parent)
``active: false``          imported, then retired (ids are never deleted)
``normative: false``       not a requirement (a heading / note): ``skipped``
empty ``text``             not a requirement: ``skipped``
``verification_method``,   same — Doorstop's *extended attributes* (keys
``rationale``, ``source``, of the item file). A document's ``attributes:
``kind``, ``parameters``   defaults:`` is NOT applied: Doorstop itself uses it
                           only to fill items it creates, not on read
=========================  ====================================================

Doorstop stores ``links`` sorted by uid, so "first" is the lowest uid.
``level`` orders items inside a document (documents come parents first);
``derived`` (an item that needs no parent) and ``header`` are not trace fields
and are dropped. A requirement with no verification method is refused unless
the caller names a default, as for ReqIF. Only ``itemformat: yaml`` documents
are read; a Markdown-format document is refused by name.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from silkroute.analysis.traceability.model import METHODS, TraceError

__all__ = ["DOCUMENT_FILE", "import_doorstop", "read_doorstop_tree"]

DOCUMENT_FILE = ".doorstop.yml"
_ID_OK = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_EXTENDED = ("verification_method", "rationale", "source", "kind", "parameters")


def _yaml_load(path: Path):
    try:
        import yaml
    except ImportError as exc:      # pragma: no cover - declared in pyproject (SR-2735)
        msg = "reading a Doorstop tree needs PyYAML (pip install pyyaml)"
        raise TraceError(msg) from exc
    try:
        return yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        msg = f"{path}: not YAML: {exc}"
        raise TraceError(msg) from exc


def _level_key(level) -> tuple:
    try:
        return tuple(int(p) for p in str(level).split("."))
    except ValueError:
        return (10**9,)


def _item_files(doc_dir: Path) -> list[Path]:
    """Item files of one document: its directory and sub-directories that are
    not themselves documents (Doorstop's own rule), hidden ones skipped."""
    out = []
    for here, dirs, files in os.walk(doc_dir):
        here_p = Path(here)
        dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                         and not (here_p / d / DOCUMENT_FILE).is_file())
        out += [here_p / f for f in sorted(files)
                if f.endswith(".yml") and not f.startswith(".")]
    return out


def read_doorstop_tree(root: Path | str) -> list[dict]:
    """Every document under ``root``, parents first:
    ``[{prefix, parent, path, items: [{uid, path, …item fields}]}]``."""
    root = Path(root)
    if not root.is_dir():
        msg = f"{root}: not a directory"
        raise TraceError(msg)
    docs = []
    for here, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        if DOCUMENT_FILE not in files:
            continue
        doc_dir = Path(here)
        config = _yaml_load(doc_dir / DOCUMENT_FILE) or {}
        settings = config.get("settings") or {}
        if not settings.get("prefix"):
            msg = f"{doc_dir / DOCUMENT_FILE}: no settings.prefix"
            raise TraceError(msg)
        fmt = settings.get("itemformat", "yaml")
        if fmt != "yaml":
            msg = (f"Doorstop document {settings['prefix']} ({doc_dir}) stores items as "
                   f"{fmt!r}; only itemformat: yaml is read")
            raise TraceError(msg)
        items = []
        for f in _item_files(doc_dir):
            data = _yaml_load(f)
            if not isinstance(data, dict):
                msg = f"{f}: a Doorstop item must be a mapping"
                raise TraceError(msg)
            items.append({**data, "uid": str(data.get("uid") or f.stem),
                          "path": str(f)})
        items.sort(key=lambda i: (_level_key(i.get("level", 1)), i["uid"]))
        docs.append({"prefix": str(settings["prefix"]), "parent": settings.get("parent"),
                     "path": str(doc_dir), "items": items})
    if not docs:
        msg = f"{root}: no Doorstop document ({DOCUMENT_FILE}) found"
        raise TraceError(msg)
    by_prefix = {d["prefix"]: d for d in docs}
    ordered: list[dict] = []

    def place(doc: dict, trail: tuple) -> None:
        if doc in ordered:
            return
        if doc["prefix"] in trail:
            msg = f"Doorstop documents form a cycle: {' -> '.join((*trail, doc['prefix']))}"
            raise TraceError(msg)
        parent = by_prefix.get(doc["parent"]) if doc["parent"] else None
        if parent is not None:
            place(parent, (*trail, doc["prefix"]))
        ordered.append(doc)

    for doc in docs:
        place(doc, ())
    return ordered


def _links(item: dict) -> list[str]:
    out = []
    for link in item.get("links") or []:
        if isinstance(link, dict):
            out += [str(k) for k in link]
        elif link is not None:
            out.append(str(link))
    return out


def _safe_id(uid: str, prefix: str) -> str:
    if _ID_OK.fullmatch(uid):
        return uid
    return f"{prefix}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', uid)}"[:64]


def import_doorstop(root: Path | str, *, id_prefix: str = "REQ",
                    default_method: str | None = None) -> dict:
    """``{requirements, retired, skipped, extra_links, documents}`` from a
    Doorstop tree. ``requirements`` are ``trace_requirements`` input rows."""
    if default_method is not None and default_method not in METHODS:
        msg = f"default verification method {default_method!r} is not one of {list(METHODS)}"
        raise TraceError(msg)
    docs = read_doorstop_tree(root)
    reqs, retired, skipped, extra, problems = [], [], [], [], []
    rid_of = {i["uid"]: _safe_id(i["uid"], id_prefix) for d in docs for i in d["items"]}
    for doc in docs:
        for item in doc["items"]:
            uid, rid = item["uid"], rid_of[item["uid"]]
            text = str(item.get("text") or "").strip()
            if item.get("normative") is False:
                skipped.append({"uid": uid, "reason": "normative: false (heading or note)"})
                continue
            if not text:
                skipped.append({"uid": uid, "reason": "no text"})
                continue
            req: dict = {"id": rid, "text": text}
            for key in ("rationale", "source", "kind"):
                if item.get(key) not in (None, ""):
                    req[key] = str(item[key]).strip()
            params = item.get("parameters")
            if params not in (None, "", {}):
                req["parameters"] = params if isinstance(params, dict) else {"doorstop": params}
            links = _links(item)
            if links:
                req["parent"] = rid_of.get(links[0], _safe_id(links[0], id_prefix))
                if len(links) > 1:
                    extra.append({"id": rid, "parent": req["parent"],
                                  "not_kept": [rid_of.get(x, x) for x in links[1:]]})
            method = item.get("verification_method")
            if method not in METHODS:
                if default_method is None:
                    problems.append(f"{uid}: verification method {method!r}" if method
                                    else f"{uid}: no verification method")
                method = default_method
            req["verification_method"] = method
            reqs.append(req)
            if item.get("active") is False:
                retired.append(rid)
    known = {r["id"] for r in reqs}
    problems += [f"{r['id']}: links to {r['parent']}, which is not a requirement in "
                 "this tree" for r in reqs if r.get("parent") and r["parent"] not in known]
    dupes = sorted({r["id"] for r in reqs if [x["id"] for x in reqs].count(r["id"]) > 1})
    if dupes:
        problems.append(f"requirement id(s) {dupes} appear more than once")
    if problems:
        msg = ("Doorstop requirements cannot be imported as they are: " + "; ".join(problems)
               + ("" if default_method else
                  " (pass a default verification method for requirements without one)"))
        raise TraceError(msg)
    return {"requirements": reqs, "retired": retired, "skipped": skipped,
            "extra_links": extra,
            "documents": [{"prefix": d["prefix"], "parent": d["parent"],
                           "items": len(d["items"])} for d in docs]}
