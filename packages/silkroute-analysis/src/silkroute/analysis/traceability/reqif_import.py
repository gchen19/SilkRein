"""SR-2644 — read requirements out of a ReqIF document into a trace.

SR-2591 wrote ReqIF and read back only its own subset, to test the writer.
This reads the requirements of any ReqIF 1.x document whose spec objects
carry the ReqIF Implementation Guide's attribute names — what DOORS,
Polarion, codebeamer and StrictDoc write, and what :mod:`.reqif` writes:

==========================  ====================================================
LONG-NAME                   trace field
==========================  ====================================================
``ReqIF.ForeignID``         ``id`` (the SPEC-OBJECT IDENTIFIER when absent)
``ReqIF.Text``              ``text`` (XHTML is flattened to its text)
``VerificationMethod``      ``verification_method``
``Rationale`` / ``Source``  same; ``Kind``, ``Parameters`` (JSON) as SR-2591 wrote
==========================  ====================================================

``parent`` is the nearest requirement above it in a SPECIFICATION's
hierarchy. A spec object with no ``ReqIF.Text`` (a heading, or SR-2591's
*Verification check* objects) is not a requirement. Values of any datatype
are read (STRING, XHTML, INTEGER, REAL, BOOLEAN, DATE, ENUMERATION).

What it will not do: invent a verification method (a requirement without
one is refused unless the caller names a default), keep an id the trace
schema does not allow (one that does not start with a letter gets
``<prefix>-``), or read checks as evidence — a check in the file is an
exported RECORD; its verdict is not re-proved by being imported, so checks
come back in ``checks`` / ``verifies`` for comparison only.
"""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET

from silkroute.analysis.traceability.model import METHODS, TraceError

__all__ = ["import_reqif", "read_reqif_file"]


def read_reqif_file(path) -> str:
    """The XML of a ``.reqif``, or of the one ``.reqif`` inside a ``.reqifz``."""
    import zipfile
    from pathlib import Path
    p = Path(path)
    if zipfile.is_zipfile(p):
        with zipfile.ZipFile(p) as zf:
            members = [n for n in zf.namelist() if n.lower().endswith(".reqif")]
            if len(members) != 1:
                msg = f"{p.name}: a .reqifz must hold exactly one .reqif, has {members}"
                raise TraceError(msg)
            return zf.read(members[0]).decode("utf-8")
    return p.read_text(encoding="utf-8")

_ID_OK = re.compile(r"[A-Za-z][A-Za-z0-9_.-]{0,63}")
_FIELDS = {"ReqIF.ForeignID": "id", "ReqIF.Text": "text", "Rationale": "rationale",
           "Source": "source", "Kind": "kind", "Parameters": "parameters",
           "VerificationMethod": "verification_method", "Revision": "revision",
           "VerificationStatus": "status"}
_VALUE_TAGS = ("STRING", "XHTML", "INTEGER", "REAL", "BOOLEAN", "DATE", "ENUMERATION")


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _child(el, name: str):
    return next((c for c in el if _local(c.tag) == name), None) if el is not None else None


def _children(el, name: str | None = None) -> list:
    if el is None:
        return []
    return [c for c in el if name is None or _local(c.tag) == name]


def _definitions(content) -> tuple[dict[str, str], dict[str, str], dict[str, str]]:
    """``(attribute-definition id -> LONG-NAME, enum-value id -> its name,
    spec-object-type id -> LONG-NAME)``."""
    attr, enum, types = {}, {}, {}
    for el in content.iter():
        tag = _local(el.tag)
        if tag.startswith("ATTRIBUTE-DEFINITION-") and not tag.endswith("-REF"):
            attr[el.get("IDENTIFIER")] = el.get("LONG-NAME") or el.get("IDENTIFIER")
        elif tag == "ENUM-VALUE":
            emb = _child(_child(el, "PROPERTIES"), "EMBEDDED-VALUE")
            enum[el.get("IDENTIFIER")] = ((emb.get("OTHER-CONTENT") if emb is not None
                                           else None) or el.get("LONG-NAME") or "")
        elif tag == "SPEC-OBJECT-TYPE":
            types[el.get("IDENTIFIER")] = el.get("LONG-NAME") or ""
    return attr, enum, types


def _value(av, enum: dict[str, str]) -> str:
    kind = _local(av.tag).removeprefix("ATTRIBUTE-VALUE-")
    if kind == "ENUMERATION":
        refs = _children(_child(av, "VALUES"), "ENUM-VALUE-REF")
        return ", ".join(enum.get(r.text, r.text or "") for r in refs)
    if kind == "XHTML":
        holder = _child(av, "THE-VALUE")
        text = " ".join("".join(holder.itertext()).split()) if holder is not None else ""
        return text
    return av.get("THE-VALUE") or ""


def _objects(content, attr: dict, enum: dict, types: dict) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for so in _children(_child(content, "SPEC-OBJECTS"), "SPEC-OBJECT"):
        values: dict[str, str] = {}
        for av in _children(_child(so, "VALUES")):
            if _local(av.tag).removeprefix("ATTRIBUTE-VALUE-") not in _VALUE_TAGS:
                continue
            ref = _child(av, "DEFINITION")
            ref = ref[0].text if ref is not None and len(ref) else None
            if ref is not None:
                values[attr.get(ref, ref)] = _value(av, enum)
        type_ref = _child(_child(so, "TYPE"), "SPEC-OBJECT-TYPE-REF")
        out[so.get("IDENTIFIER")] = {
            "values": values, "type": types.get(type_ref.text if type_ref is not None else "",
                                                "")}
    return out


def _parents(content, is_req) -> dict[str, str | None]:
    """spec-object id -> the spec-object id of the nearest requirement above it."""
    out: dict[str, str | None] = {}

    def walk(box, parent: str | None) -> None:
        for node in _children(box, "SPEC-HIERARCHY"):
            ref = _child(_child(node, "OBJECT"), "SPEC-OBJECT-REF")
            ident = ref.text if ref is not None else None
            here = parent
            if ident is not None and is_req(ident):
                out.setdefault(ident, parent)
                here = ident
            walk(_child(node, "CHILDREN"), here)

    for spec in _children(_child(content, "SPECIFICATIONS"), "SPECIFICATION"):
        walk(_child(spec, "CHILDREN"), None)
    return out


def _requirement(ident: str, values: dict, prefix: str, default_method: str | None,
                 problems: list[str]) -> dict:
    fields = {_FIELDS[k]: v for k, v in values.items() if k in _FIELDS and v != ""}
    rid = fields.get("id") or ident
    if not _ID_OK.fullmatch(rid):
        rid = f"{prefix}-{re.sub(r'[^A-Za-z0-9_.-]+', '_', rid)}"[:64]
    req = {"id": rid, "text": fields["text"]}
    for key in ("rationale", "source", "kind"):
        if key in fields:
            req[key] = fields[key]
    if "parameters" in fields:
        try:
            req["parameters"] = json.loads(fields["parameters"])
        except ValueError:
            req["parameters"] = {"reqif": fields["parameters"]}
    method = fields.get("verification_method")
    if method not in METHODS:
        if default_method is None:
            problems.append(f"{rid}: verification method "
                            f"{method!r}" if method else f"{rid}: no verification method")
        method = default_method
    req["verification_method"] = method
    return req


def import_reqif(text: str, *, id_prefix: str = "REQ",
                 default_method: str | None = None) -> dict:
    """``{title, requirements, retired, checks, verifies, revisions}`` from
    a ReqIF document. ``requirements`` are ``trace_requirements`` input
    rows (whole requirements, ``parent`` set); ``retired`` the ids a SR-2591
    export marked retired; ``verifies`` (check id, requirement id) pairs of a
    ``verifies`` relation; ``revisions`` the revision each requirement had in
    the file (the importing trace numbers its own)."""
    if default_method is not None and default_method not in METHODS:
        msg = f"default verification method {default_method!r} is not one of {list(METHODS)}"
        raise TraceError(msg)
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        msg = f"not XML: {exc}"
        raise TraceError(msg) from exc
    content = _child(_child(root, "CORE-CONTENT"), "REQ-IF-CONTENT")
    if _local(root.tag) != "REQ-IF" or content is None:
        msg = "not a ReqIF document (no REQ-IF / CORE-CONTENT / REQ-IF-CONTENT)"
        raise TraceError(msg)
    attr, enum, types = _definitions(content)
    objects = _objects(content, attr, enum, types)

    def is_req(ident: str) -> bool:
        return bool((objects.get(ident) or {}).get("values", {}).get("ReqIF.Text"))

    parents = _parents(content, is_req)
    problems: list[str] = []
    rid_of: dict[str, str] = {}
    reqs: list[dict] = []
    retired, revisions = [], {}
    for ident, obj in objects.items():
        if not is_req(ident):
            continue
        req = _requirement(ident, obj["values"], id_prefix, default_method, problems)
        rid_of[ident] = req["id"]
        reqs.append(req)
        if obj["values"].get("VerificationStatus") == "retired":
            retired.append(req["id"])
        if obj["values"].get("Revision", "").isdigit():
            revisions[req["id"]] = int(obj["values"]["Revision"])
    for ident, req in zip([i for i in objects if is_req(i)], reqs, strict=True):
        parent = parents.get(ident)
        if parent is not None:
            req["parent"] = rid_of[parent]
    dupes = sorted({r["id"] for r in reqs if [x["id"] for x in reqs].count(r["id"]) > 1})
    if dupes:
        problems.append(f"requirement id(s) {dupes} appear more than once")
    if problems:
        msg = ("ReqIF requirements cannot be imported as they are: " + "; ".join(problems)
               + ("" if default_method else
                  " (pass a default verification method for requirements without one)"))
        raise TraceError(msg)

    title = _child(_child(_child(root, "THE-HEADER"), "REQ-IF-HEADER"), "TITLE")
    return {"title": title.text if title is not None else None, "requirements": reqs,
            "retired": retired, "checks": _checks(objects),
            "verifies": _verifies(content, objects, rid_of), "revisions": revisions}


def _checks(objects: dict[str, dict]) -> list[dict]:
    """SR-2591's *Verification check* objects, for comparison (not evidence)."""
    out = []
    for ident, obj in objects.items():
        if obj["type"] != "Verification check":
            continue
        v = obj["values"]
        out.append({"id": v.get("ReqIF.ForeignID", ident), "tool": v.get("ReqIF.Name"),
                    "parameters": json.loads(v["Parameters"]) if v.get("Parameters") else {},
                    "verdict_field": v.get("VerdictField"),
                    "verdict_value": (json.loads(v["VerdictValue"])
                                      if v.get("VerdictValue") else None),
                    "outcome": v.get("Outcome")})
    return out


def _verifies(content, objects: dict[str, dict], rid_of: dict[str, str]) -> list[tuple]:
    out = []
    for rel in _children(_child(content, "SPEC-RELATIONS"), "SPEC-RELATION"):
        src = _child(_child(rel, "SOURCE"), "SPEC-OBJECT-REF")
        dst = _child(_child(rel, "TARGET"), "SPEC-OBJECT-REF")
        if src is None or dst is None or dst.text not in rid_of:
            continue
        values = (objects.get(src.text) or {}).get("values", {})
        out.append((values.get("ReqIF.ForeignID", src.text), rid_of[dst.text]))
    return out
