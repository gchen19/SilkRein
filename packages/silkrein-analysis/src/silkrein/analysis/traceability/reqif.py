"""ReqIF 1.2 export of a requirements trace (SR-2591).

ReqIF (OMG Requirements Interchange Format, ``formal/2016-07-01``; the XML
namespace is still the 2011 one) is what DOORS, Polarion, Jama and codebeamer
import. This writes one ``.reqif`` document from the JSON trace:

* two ``SPEC-OBJECT-TYPE`` s — *Requirement* and *Verification check* — whose
  attributes are plain strings plus three enumerations (verification method,
  verification status, outcome). ``ReqIF.ForeignID`` / ``ReqIF.Text`` /
  ``ReqIF.Name`` follow the ReqIF Implementation Guide's attribute names so an
  importer maps them without configuration;
* one ``SPEC-RELATION`` of type *verifies* per (check, requirement) link, the
  check as source and the requirement as target;
* two ``SPECIFICATION`` s: the requirements as a hierarchy (``parent`` becomes
  nesting) and the checks as a flat list.

The export is one-way. :func:`parse_reqif` reads back exactly the subset this
module writes — it exists so the output can be round-tripped in a test, not as
a ReqIF importer. Stdlib XML only.
"""
from __future__ import annotations

import hashlib
import json
import xml.etree.ElementTree as ET

from silkrein.analysis.traceability.model import METHODS
from silkrein.analysis.traceability.xml_text import XML_ILLEGAL

NS = "http://www.omg.org/spec/ReqIF/20110401/reqif.xsd"
STATUSES = ("verified", "failed", "stale", "inconclusive", "unverified", "retired")
OUTCOMES = ("pass", "fail", "inconclusive")

# (attribute key, LONG-NAME, enumeration or None)
REQ_ATTRS = (
    ("id", "ReqIF.ForeignID", None),
    ("text", "ReqIF.Text", None),
    ("rationale", "Rationale", None),
    ("source", "Source", None),
    ("kind", "Kind", None),
    ("parameters", "Parameters", None),
    ("revision", "Revision", None),
    ("verification_method", "VerificationMethod", "method"),
    ("status", "VerificationStatus", "status"),
)
CHECK_ATTRS = (
    ("id", "ReqIF.ForeignID", None),
    ("tool", "ReqIF.Name", None),
    ("parameters", "Parameters", None),
    ("verdict_field", "VerdictField", None),
    ("verdict_value", "VerdictValue", None),
    ("pass_when", "PassWhen", None),
    ("outcome", "Outcome", "outcome"),
    ("evidence_state", "EvidenceState", None),
    ("evidence_problems", "EvidenceProblems", None),
    ("key_numbers", "KeyNumbers", None),
    ("artifacts", "Artifacts", None),
    ("result_sha256", "ResultSHA256", None),
    ("tool_version", "ToolVersion", None),
    ("recorded_at", "RecordedAt", None),
    ("note", "Note", None),
)
_ENUMS = {"method": METHODS, "status": STATUSES, "outcome": OUTCOMES}
_ENUM_NAMES = {"method": "Verification method", "status": "Verification status",
               "outcome": "Check outcome"}


def _clean(value) -> str:
    return XML_ILLEGAL.sub("", str(value))


def _json(obj) -> str:
    return json.dumps(obj, sort_keys=True, ensure_ascii=False)


def _sub(parent: ET.Element, tag: str, text: str | None = None, **attrs) -> ET.Element:
    el = ET.SubElement(parent, tag, {k.replace("_", "-"): _clean(v) for k, v in attrs.items()})
    if text is not None:
        el.text = _clean(text)
    return el


def _attr_id(owner: str, key: str) -> str:
    return f"ad-{owner}-{key.replace('_', '-')}"


def _spec_type(parent: ET.Element, ident: str, name: str, owner: str, attrs, stamp: str):
    st = _sub(parent, "SPEC-OBJECT-TYPE", IDENTIFIER=ident, LAST_CHANGE=stamp, LONG_NAME=name)
    box = _sub(st, "SPEC-ATTRIBUTES")
    for key, long_name, enum in attrs:
        if enum:
            ad = _sub(box, "ATTRIBUTE-DEFINITION-ENUMERATION", IDENTIFIER=_attr_id(owner, key),
                      LAST_CHANGE=stamp, LONG_NAME=long_name, MULTI_VALUED="false")
            _sub(_sub(ad, "TYPE"), "DATATYPE-DEFINITION-ENUMERATION-REF", f"dt-{enum}")
        else:
            ad = _sub(box, "ATTRIBUTE-DEFINITION-STRING", IDENTIFIER=_attr_id(owner, key),
                      LAST_CHANGE=stamp, LONG_NAME=long_name)
            _sub(_sub(ad, "TYPE"), "DATATYPE-DEFINITION-STRING-REF", "dt-string")


def _spec_object(parent: ET.Element, ident: str, name: str, type_ref: str, owner: str,
                 attrs, values: dict, stamp: str) -> None:
    so = _sub(parent, "SPEC-OBJECT", IDENTIFIER=ident, LAST_CHANGE=stamp, LONG_NAME=name)
    box = _sub(so, "VALUES")
    for key, _long_name, enum in attrs:
        value = values.get(key)
        if value in (None, ""):
            continue
        if enum:
            av = _sub(box, "ATTRIBUTE-VALUE-ENUMERATION")
            _sub(_sub(av, "DEFINITION"), "ATTRIBUTE-DEFINITION-ENUMERATION-REF",
                 _attr_id(owner, key))
            _sub(_sub(av, "VALUES"), "ENUM-VALUE-REF", f"ev-{enum}-{value}")
        else:
            av = _sub(box, "ATTRIBUTE-VALUE-STRING", THE_VALUE=value)
            _sub(_sub(av, "DEFINITION"), "ATTRIBUTE-DEFINITION-STRING-REF",
                 _attr_id(owner, key))
    _sub(_sub(so, "TYPE"), "SPEC-OBJECT-TYPE-REF", type_ref)


def check_values(check: dict, state: dict) -> dict:
    """The flat string attributes of one check (shared with the parser test)."""
    ev = check["evidence"]
    verdict = ev["verdict"]
    version = ev["tool_version"]
    problems = []
    for p in state["problems"]:
        if p["reason"] == "design_changed":
            problems.append(f"{p['design_file']}: design {p['change']}")
            continue
        subject = p.get("artifact") or f"requirement {p.get('requirement')}"
        problems.append(f"{subject}: {p['reason']}")
    evidence_state = state["state"] if state["current"] else "superseded"
    return {
        "id": check["id"], "tool": check["tool"],
        "parameters": _json(check["parameters"]),
        "verdict_field": verdict["field"], "verdict_value": _json(verdict["value"]),
        "pass_when": _json(verdict["pass_when"]) if "pass_when" in verdict else "",
        "outcome": verdict["outcome"], "evidence_state": evidence_state,
        "evidence_problems": "\n".join(problems),
        "key_numbers": _json(ev["key_numbers"]) if ev["key_numbers"] else "",
        "artifacts": "\n".join(f"{a['path']} sha256:{a['sha256']}" for a in ev["artifacts"]),
        "result_sha256": ev["result_sha256"],
        "tool_version": " ".join(f"{k}={version[k]}" for k in
                                 ("package", "version", "git_sha", "kicad_cli")
                                 if version.get(k)),
        "recorded_at": ev["recorded_at"], "note": check.get("note", ""),
    }


def _header(root: ET.Element, trace: dict, stamp: str) -> None:
    digest = hashlib.sha256(f"{trace['title']}|{trace['created_at']}".encode(
        errors="surrogatepass")).hexdigest()[:16]
    header = _sub(_sub(root, "THE-HEADER"), "REQ-IF-HEADER", IDENTIFIER=f"trace-{digest}")
    _sub(header, "COMMENT", "Exported from a kicad_mcp requirements trace "
         f"({trace['schema']} {trace['schema_version']}); the JSON trace is the source of truth.")
    _sub(header, "CREATION-TIME", stamp)
    _sub(header, "REQ-IF-TOOL-ID", "kicad_mcp")
    _sub(header, "REQ-IF-VERSION", "1.0")
    _sub(header, "SOURCE-TOOL-ID", "kicad_mcp")
    _sub(header, "TITLE", trace["title"])


def _datatypes_and_types(content: ET.Element, stamp: str) -> None:
    datatypes = _sub(content, "DATATYPES")
    _sub(datatypes, "DATATYPE-DEFINITION-STRING", IDENTIFIER="dt-string", LAST_CHANGE=stamp,
         LONG_NAME="String", MAX_LENGTH="1000000")
    for enum, members in _ENUMS.items():
        dt = _sub(datatypes, "DATATYPE-DEFINITION-ENUMERATION", IDENTIFIER=f"dt-{enum}",
                  LAST_CHANGE=stamp, LONG_NAME=_ENUM_NAMES[enum])
        box = _sub(dt, "SPECIFIED-VALUES")
        for key, member in enumerate(members):
            ev = _sub(box, "ENUM-VALUE", IDENTIFIER=f"ev-{enum}-{member}", LAST_CHANGE=stamp,
                      LONG_NAME=member)
            _sub(_sub(ev, "PROPERTIES"), "EMBEDDED-VALUE", KEY=str(key), OTHER_CONTENT=member)
    types = _sub(content, "SPEC-TYPES")
    _spec_type(types, "st-requirement", "Requirement", "req", REQ_ATTRS, stamp)
    _spec_type(types, "st-check", "Verification check", "chk", CHECK_ATTRS, stamp)
    _sub(types, "SPEC-RELATION-TYPE", IDENTIFIER="rt-verifies", LAST_CHANGE=stamp,
         LONG_NAME="verifies")
    _sub(types, "SPECIFICATION-TYPE", IDENTIFIER="spt-list", LAST_CHANGE=stamp,
         LONG_NAME="Trace section")


def _specifications(content: ET.Element, trace: dict, stamp: str) -> None:
    """Requirements as a hierarchy (``parent`` becomes nesting), checks flat."""
    specs = _sub(content, "SPECIFICATIONS")
    by_parent: dict[str | None, list[dict]] = {}
    for req in trace["requirements"]:
        by_parent.setdefault(req.get("parent"), []).append(req)

    def nest(box: ET.Element, parent: str | None) -> None:
        for req in by_parent.get(parent, []):
            node = _sub(box, "SPEC-HIERARCHY", IDENTIFIER=f"sh-req-{req['id']}",
                        LAST_CHANGE=req.get("updated_at", stamp))
            if by_parent.get(req["id"]):
                nest(_sub(node, "CHILDREN"), req["id"])
            _sub(_sub(node, "OBJECT"), "SPEC-OBJECT-REF", f"req-{req['id']}")

    spec = _sub(specs, "SPECIFICATION", IDENTIFIER="spec-requirements", LAST_CHANGE=stamp,
                LONG_NAME=f"{trace['title']} — requirements")
    if trace["requirements"]:
        nest(_sub(spec, "CHILDREN"), None)
    _sub(_sub(spec, "TYPE"), "SPECIFICATION-TYPE-REF", "spt-list")
    spec = _sub(specs, "SPECIFICATION", IDENTIFIER="spec-checks", LAST_CHANGE=stamp,
                LONG_NAME=f"{trace['title']} — verification checks")
    if trace["checks"]:
        box = _sub(spec, "CHILDREN")
        for check in trace["checks"]:
            node = _sub(box, "SPEC-HIERARCHY", IDENTIFIER=f"sh-chk-{check['id']}",
                        LAST_CHANGE=check["evidence"]["recorded_at"])
            _sub(_sub(node, "OBJECT"), "SPEC-OBJECT-REF", f"chk-{check['id']}")
    _sub(_sub(spec, "TYPE"), "SPECIFICATION-TYPE-REF", "spt-list")


def to_reqif(trace: dict, evaluation: dict) -> str:
    """The trace as a ReqIF 1.2 document (a ``str`` with an XML declaration).
    Deterministic for a given trace and evaluation: no wall-clock time, no
    random identifiers."""
    stamp = trace["updated_at"]
    status = {r["id"]: r["status"] for r in evaluation["requirements"]}
    states = evaluation["check_states"]

    root = ET.Element("REQ-IF", {"xmlns": NS})
    _header(root, trace, stamp)
    content = _sub(_sub(root, "CORE-CONTENT"), "REQ-IF-CONTENT")
    _datatypes_and_types(content, stamp)

    objects = _sub(content, "SPEC-OBJECTS")
    for req in trace["requirements"]:
        values = {**req, "revision": str(req["revision"]), "status": status[req["id"]],
                  "parameters": _json(req["parameters"]) if req.get("parameters") else ""}
        _spec_object(objects, f"req-{req['id']}", req["id"], "st-requirement", "req",
                     REQ_ATTRS, values, req.get("updated_at", stamp))
    for check in trace["checks"]:
        _spec_object(objects, f"chk-{check['id']}", f"{check['id']} {check['tool']}",
                     "st-check", "chk", CHECK_ATTRS,
                     check_values(check, states[check["id"]]),
                     check["evidence"]["recorded_at"])

    relations = _sub(content, "SPEC-RELATIONS")
    for check in trace["checks"]:
        for rid in check["requirement_ids"]:
            rel = _sub(relations, "SPEC-RELATION", IDENTIFIER=f"rel-{check['id']}--{rid}",
                       LAST_CHANGE=check["evidence"]["recorded_at"],
                       LONG_NAME=f"{check['id']} verifies {rid}")
            _sub(_sub(rel, "SOURCE"), "SPEC-OBJECT-REF", f"chk-{check['id']}")
            _sub(_sub(rel, "TARGET"), "SPEC-OBJECT-REF", f"req-{rid}")
            _sub(_sub(rel, "TYPE"), "SPEC-RELATION-TYPE-REF", "rt-verifies")

    _specifications(content, trace, stamp)
    ET.indent(root, space="  ")
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            + ET.tostring(root, encoding="unicode") + "\n")


def to_reqifz(trace: dict, evaluation: dict, member: str = "trace.reqif") -> bytes:
    """SR-2644 — the same document as a ``.reqifz``: a ZIP holding the one
    ``.reqif`` (ReqIF Implementation Guide's exchange container). Fixed
    timestamp, so the bytes are as deterministic as :func:`to_reqif`."""
    import io
    import zipfile
    buf = io.BytesIO()
    info = zipfile.ZipInfo(member, date_time=(1980, 1, 1, 0, 0, 0))
    info.compress_type = zipfile.ZIP_DEFLATED
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(info, to_reqif(trace, evaluation).encode("utf-8"))
    return buf.getvalue()


# --- reading our own output back --------------------------------------------

def _kids(el) -> list:
    return [] if el is None else list(el)


def parse_reqif(text: str) -> dict:
    """Read a document :func:`to_reqif` wrote: ``{title, requirements, checks,
    verifies, hierarchy}``. Attribute values come back keyed by the trace's own
    names (``id``, ``text``, ``verification_method`` …); ``hierarchy`` maps a
    requirement id to its parent's id (``None`` at the top)."""
    def q(tag: str) -> str:
        return f"{{{NS}}}{tag}"

    root = ET.fromstring(text)
    if root.tag != q("REQ-IF"):
        msg = f"not a ReqIF document: root is {root.tag}"
        raise ValueError(msg)
    content = root.find(f"{q('CORE-CONTENT')}/{q('REQ-IF-CONTENT')}")
    if content is None:
        msg = "ReqIF document has no REQ-IF-CONTENT"
        raise ValueError(msg)

    enum_value = {ev.get("IDENTIFIER"): ev.find(f"{q('PROPERTIES')}/{q('EMBEDDED-VALUE')}")
                  .get("OTHER-CONTENT") for ev in content.iter(q("ENUM-VALUE"))}
    attr_key: dict[str, str] = {}
    for owner, attrs in (("req", REQ_ATTRS), ("chk", CHECK_ATTRS)):
        for key, _name, _enum in attrs:
            attr_key[_attr_id(owner, key)] = key

    objects: dict[str, dict] = {}
    kinds: dict[str, str] = {}
    for so in _kids(content.find(q("SPEC-OBJECTS"))):
        ident = so.get("IDENTIFIER")
        values: dict[str, str] = {}
        for av in _kids(so.find(q("VALUES"))):
            ref = av.find(q("DEFINITION"))[0].text
            if av.tag == q("ATTRIBUTE-VALUE-STRING"):
                values[attr_key[ref]] = av.get("THE-VALUE")
            else:
                chosen = av.find(f"{q('VALUES')}/{q('ENUM-VALUE-REF')}").text
                values[attr_key[ref]] = enum_value[chosen]
        objects[ident] = values
        kinds[ident] = so.find(f"{q('TYPE')}/{q('SPEC-OBJECT-TYPE-REF')}").text

    verifies = []
    for rel in _kids(content.find(q("SPEC-RELATIONS"))):
        source = rel.find(f"{q('SOURCE')}/{q('SPEC-OBJECT-REF')}").text
        target = rel.find(f"{q('TARGET')}/{q('SPEC-OBJECT-REF')}").text
        verifies.append((objects[source]["id"], objects[target]["id"]))

    hierarchy: dict[str, str | None] = {}

    def walk(box, parent: str | None) -> None:
        for node in _kids(box):
            ref = node.find(f"{q('OBJECT')}/{q('SPEC-OBJECT-REF')}").text
            if kinds[ref] != "st-requirement":
                continue
            rid = objects[ref]["id"]
            hierarchy[rid] = parent
            walk(node.find(q("CHILDREN")), rid)

    for spec in _kids(content.find(q("SPECIFICATIONS"))):
        walk(spec.find(q("CHILDREN")), None)

    title = root.find(f"{q('THE-HEADER')}/{q('REQ-IF-HEADER')}/{q('TITLE')}")
    return {
        "title": title.text if title is not None else None,
        "requirements": [v for k, v in objects.items() if kinds[k] == "st-requirement"],
        "checks": [v for k, v in objects.items() if kinds[k] == "st-check"],
        "verifies": verifies,
        "hierarchy": hierarchy,
    }
