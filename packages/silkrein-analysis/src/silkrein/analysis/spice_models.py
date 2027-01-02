"""Vendor SPICE model resolution + ngspice compat probe (issue SR-97, session 1).

The generic model cards in :mod:`kicad_mcp.simulation` (``models=["opamp"]``,
``"diode"``, …) answer "does this topology work" — they say nothing about a
*real* part's GBW, slew, offset, or noise. This module closes that gap by
resolving a part's vendor SPICE ``.lib``/``.subckt`` into ``simulate()``
without hand-authored ``.include`` lines:

    simulate(cir, {"kind": "ac", ...}, models=[{
        "mpn": "OPA340",
        "lib_path": "/path/opa340.lib",     # or "url": "https://..."
        "subckt": "OPA340",                 # optional when the lib has one
        "ref": "U1",                        # the part to wire: its line is replaced
        # "add": True,                      # no such part yet: append one
        # "fidelity": "vendor",             # who made the model, see below
        "nodes": {"IN+": "VINP", "IN-": "FB", "VCC": "VCC",
                  "VEE": "0", "OUT": "VOUT"},
    }])

**Resolution order** (per entry): a user-supplied ``lib_path`` (first-class,
always works offline) → an explicit ``url`` → a best-effort vendor-URL leg
scanning ``resolve_supply``'s offer metadata for a model-looking URL (the MCP
server installs that lookup with :func:`use_supply_lookup`). Fetched
models are cached on disk keyed by MPN (``~/.local/share/kicad_mcp/
spice_models/<MPN>/`` — same tier as the footprint/3dmodel caches) with a
``provenance.json`` sidecar recording source, origin, SHA-256, and probe
outcomes. Each content has a folder of its own there, so a second revision
never replaces the file an earlier run's deck includes.

**Fidelity.** ``"fidelity"`` on an entry says what the model is: ``vendor``,
``from_datasheet`` or ``generic``, the words of ``spice_compare_candidates``. It is
the caller's word. A local file without it is reported as ``user_supplied``: nothing
here can tell who wrote it (#1005). A model fetched from a url or a supplier's link
is ``vendor`` only when the host is a known vendor's (:data:`VENDOR_HOSTS`), else
``unverified`` (#1294); the entry's own word goes before both.

**The compat probe.** Many vendor "SPICE" models are PSpice-flavored
(``VSWITCH`` models, PSpice ``TABLE``/``VALUE`` behavioral forms) or outright
encrypted, and won't run in stock ngspice. Before a model is ever spliced
into a real run, :func:`probe_model_compat` dry-runs the subckt in a trivial
harness (every port terminated 100k to ground, ``.op``) — first plain, then
under ngspice's compat modes (``ngbehavior=psa`` and friends, set via
``ngspice -D ngbehavior=…`` so it lands *before* deck parse). The first mode
that parses + runs clean is recorded and applied to the real simulation.
Encrypted or unparseable models fail honestly with the ngspice diagnostic in
the structured error — a broken model never produces silent nonsense.

**Pin-order mapping.** Subckt port order is vendor-specific and getting it
wrong is silent nonsense downstream, so the mapping is declared and
validated: a ``nodes`` dict maps *subckt port names* (validated against the
parsed ``.subckt`` header, error-loud on unknown/missing ports) to circuit
nets and the ``X`` line is emitted in the subckt's own port order. A bare
list is accepted for pre-ordered nodes but is arity-checked and the parsed
port order is echoed back in the result so the caller can verify.

Per-vendor quirk knowledge (probe order, URL hints, notes) lives in the
:data:`VENDOR_QUIRKS` table — data that can grow, not scattered conditionals.

Licensing: vendor model files are cached in the user's home dir only; they
must never be committed to the repo (most carry redistribution restrictions).
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import zipfile
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from urllib.parse import urlsplit, urlunsplit
from urllib.request import Request, urlopen

from silkrein.analysis.spice_deck_edit import (
    find_device,
    instance_refs,
    model_slot,
    refuse,
    same_part,
    x_tokens,
)
from silkrein.analysis.spice_deck_guard import SpiceDeckRefused

__all__ = [
    "DEFAULT_MODEL_CACHE",
    "VENDOR_QUIRKS",
    "DEFAULT_COMPAT_MODES",
    "list_subckts",
    "detect_encryption",
    "identify_vendor",
    "fetch_vendor_model",
    "probe_model_compat",
    "resolve_vendor_model",
    "build_fidelity_summary",
]


# --- cache location (mirrors the footprint/3dmodel tier: ~/.local/share) ----

DEFAULT_MODEL_CACHE = Path("~/.local/share/kicad_mcp/spice_models").expanduser()

PROVENANCE_SCHEMA = "kicad_mcp.spice_model_provenance.v1"

# Extensions we treat as SPICE model files, in preference order when picking
# a member out of a vendor .zip.
_MODEL_EXTENSIONS = (".lib", ".cir", ".sub", ".mod", ".sp", ".net", ".txt")


# --- per-vendor quirk table (data, not conditionals) -------------------------

# Compat-mode probe order when the vendor is unknown. "" = stock ngspice
# (no ngbehavior override); "psa" = PSpice compat; "ltpsa" = LTspice+PSpice.
# ngspice-42 supports all three (`set ngbehavior=…` per its manual §16.14).
DEFAULT_COMPAT_MODES: tuple[str, ...] = ("", "psa", "ltpsa")

# Each row: how to recognize the vendor (``match_urls``: the URL's host is this
# domain or under it; ``match_manufacturers``: a substring of the name; both
# lowercase) and the probe order that historically works for their models. Grow
# this table as vendors surface quirks; do NOT grow conditionals in the probe.
VENDOR_QUIRKS: tuple[dict, ...] = (
    {
        "vendor": "ti",
        "match_urls": ("ti.com",),
        "match_manufacturers": ("texas instruments",),
        "compat_modes": ("psa", "", "ltpsa"),
        "notes": "TI ships PSpice-flavored models (VSWITCH cards, PSpice "
                 "behavioral forms); psa first. Downloads are usually .zip.",
    },
    {
        "vendor": "adi",
        "match_urls": ("analog.com", "linear.com"),
        "match_manufacturers": ("analog devices", "linear technology"),
        "compat_modes": ("", "ltpsa", "psa"),
        "notes": "ADI .cir models are mostly ngspice-clean; LTspice-isms "
                 "appear in ex-LTC parts, so ltpsa second.",
    },
    {
        "vendor": "onsemi",
        "match_urls": ("onsemi.com",),
        "match_manufacturers": ("onsemi", "on semiconductor"),
        "compat_modes": ("psa", "", "ltpsa"),
        "notes": "PSpice-first house style.",
    },
    {
        "vendor": "st",
        "match_urls": ("st.com",),
        "match_manufacturers": ("stmicroelectronics",),
        "compat_modes": ("psa", "", "ltpsa"),
        "notes": "ST models are typically PSpice exports.",
    },
    {
        "vendor": "infineon",
        "match_urls": ("infineon.com",),
        "match_manufacturers": ("infineon",),
        "compat_modes": ("psa", "", "ltpsa"),
        "notes": "PSpice + occasionally encrypted power models — expect the "
                 "encryption detector to fire on HV parts.",
    },
)

#: The sites of part makers: a model fetched from one is the vendor's (#1294). The hosts of
#: the quirk table, and makers whose models need no quirk row. No distributor and no model
#: collection belongs here: they host what others wrote.
VENDOR_HOSTS: frozenset[str] = frozenset({
    *(host for row in VENDOR_QUIRKS for host in row["match_urls"]),
    "allegromicro.com", "aosmd.com", "coilcraft.com", "diodes.com", "epc-co.com",
    "littelfuse.com", "maximintegrated.com", "microchip.com", "monolithicpower.com",
    "murata.com", "nexperia.com", "nxp.com", "power.com", "renesas.com", "richtek.com",
    "rohm.com", "semtech.com", "silabs.com", "skyworksinc.com", "tdk.com", "vishay.com",
    "we-online.com", "wolfspeed.com",
})
#: First labels of a vendor's forum hosts (``e2e.ti.com``), where anyone attaches files.
_FORUM_LABELS = frozenset({"e2e", "e2echina", "ez", "ezchina", "community", "forum", "forums"})

# Markers that identify an encrypted / protected model before we waste a
# probe on it. (marker substring, human-readable reason).
ENCRYPTION_MARKERS: tuple[tuple[str, str], ...] = (
    ("$CDNENCSTART", "Cadence/PSpice encrypted model ($CDNENCSTART block)"),
    ("$CDNENCFINISH", "Cadence/PSpice encrypted model ($CDNENCFINISH block)"),
    (".PROT", "HSPICE-protected model (.prot/.protect block)"),
    ("ENCRYPTED LIBRARY", "vendor-declared encrypted library"),
)


def _url_host(url: str | None) -> str:
    """The lowercase host of ``url``; ``""`` for a file path or a malformed URL."""
    try:
        return urlsplit(url or "").hostname or ""
    except ValueError:
        return ""


def _under(host: str, domains: Iterable[str]) -> bool:
    """Is ``host`` one of ``domains`` or under one?"""
    return any(host == d or host.endswith(f".{d}") for d in domains)


def _from_a_vendor(url: str | None) -> bool:
    """Is ``url`` on the site of a known vendor, and not in its forum (#1294)?"""
    host = _url_host(url)
    return (str(url).lower().startswith(("https://", "http://"))
            and _under(host, VENDOR_HOSTS)
            and host.split(".", 1)[0] not in _FORUM_LABELS)


def identify_vendor(*, url: Optional[str] = None,
                    manufacturer: Optional[str] = None) -> Optional[dict]:
    """Match a quirk-table row by the URL's host or the manufacturer name."""
    host = _url_host(url)
    m = (manufacturer or "").lower()
    for row in VENDOR_QUIRKS:
        if _under(host, row["match_urls"]):
            return row
        if m and any(frag in m for frag in row["match_manufacturers"]):
            return row
    return None


# --- model-file parsing -------------------------------------------------------


def detect_encryption(text: str) -> Optional[str]:
    """Return a human-readable reason if the model text looks encrypted.

    Checks the marker table plus a binary-content sniff (encrypted LTspice /
    HSPICE freelib files are 8-bit gibberish that never survives a clean
    text decode).
    """
    upper = text.upper()
    for marker, reason in ENCRYPTION_MARKERS:
        if marker in upper:
            return reason
    # Binary sniff: a real SPICE deck is overwhelmingly printable ASCII.
    sample = text[:4096]
    if sample:
        unprintable = sum(
            1 for ch in sample if ord(ch) < 9 or (13 < ord(ch) < 32) or ord(ch) > 126
        )
        if unprintable / len(sample) > 0.10:
            return "binary content — likely an encrypted or non-text model file"
    return None


def _joined_lines(text: str) -> list[str]:
    """SPICE physical→logical lines: a leading ``+`` continues the previous."""
    out: list[str] = []
    for raw in text.splitlines():
        stripped = raw.strip()
        if stripped.startswith("+") and out:
            out[-1] += " " + stripped[1:].strip()
        else:
            out.append(stripped)
    return out


def list_subckts(text: str) -> list[dict]:
    """Parse top-level ``.subckt`` definitions → ``[{"name", "ports"}]``.

    Handles ``+`` continuation lines and stops the port list at a
    ``params:`` marker or the first ``k=v`` token. Nested subckts (defined
    inside another ``.subckt`` body) are internal implementation details of
    the vendor model and are excluded — only top-level names are
    instantiable by the caller.
    """
    subckts: list[dict] = []
    depth = 0
    for line in _joined_lines(text):
        low = line.lower()
        if low.startswith(".subckt"):
            if depth == 0:
                tokens = line.split()
                if len(tokens) >= 2:
                    ports: list[str] = []
                    for tok in tokens[2:]:
                        if tok.lower().rstrip(":") == "params" or "=" in tok:
                            break
                        ports.append(tok)
                    subckts.append({"name": tokens[1], "ports": ports})
            depth += 1
        elif low.startswith(".ends"):
            depth = max(0, depth - 1)
    return subckts


def _pick_subckt(subckts: list[dict], wanted: Optional[str],
                 context: str) -> dict:
    """Select the target subckt, error-loud on missing/ambiguous names."""
    names = [s["name"] for s in subckts]
    if not subckts:
        raise ValueError(f"no .subckt definitions found in {context}")
    if wanted is None:
        if len(subckts) == 1:
            return subckts[0]
        raise ValueError(
            f"{context} defines {len(subckts)} subckts {names}; "
            f"pass 'subckt' to pick one"
        )
    for s in subckts:
        if s["name"].lower() == wanted.lower():
            return s
    raise ValueError(
        f"subckt {wanted!r} not found in {context}; available: {names}"
    )


# --- fetch + cache ------------------------------------------------------------


def _safe_stem(part_number: str) -> str:
    """Filename-safe MPN stem (mirrors ``footprints.registry._safe_stem``)."""
    return re.sub(r"[^A-Za-z0-9_-]+", "_", part_number).strip("_") or "part"


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _http_get_bytes(url: str, timeout_s: int = 60) -> bytes:
    req = Request(url, headers={
        "User-Agent": "kicad_mcp/0.1 (SPICE model fetch)",
        "Accept": "*/*",
    })
    with urlopen(req, timeout=timeout_s) as resp:
        return resp.read()


def public_url(url: str) -> str:
    """``url`` without what may be a secret: user and password, query, fragment (#596)."""
    try:
        at = urlsplit(url)
    except ValueError:
        return "a malformed URL"
    return urlunsplit((at.scheme, at.netloc.rpartition("@")[2], at.path, "", ""))


def _fetch_error(url: str, exc: Exception) -> str:
    said, shown = str(exc), public_url(url)
    if shown != url:                    # an exception may quote any part of the address
        said = "its text is left out, since the address has a query or a password"
    return f"fetch failed for {shown}: {type(exc).__name__}: {said}"


def _same_url(url: str | None, prov: dict) -> bool:
    """Is a kept copy from ``url``? Without a url, any copy will do."""
    if url is None or "url_sha256" not in prov:
        return url in (None, prov.get("origin"))
    return _sha256_bytes(url.encode()) == prov["url_sha256"]


def _extract_model_payload(data: bytes, origin: str) -> tuple[bytes, str]:
    """``(model_bytes, filename)`` from a raw download.

    Vendor model links frequently deliver a ``.zip`` (TI especially).
    Unzip in memory and pick the member most likely to be the model: prefer
    extension order in :data:`_MODEL_EXTENSIONS`, require a ``.subckt`` or
    ``.model`` inside for ambiguous extensions like ``.txt``.
    """
    # not the query: a signed link has its key there, and decks name the file
    name = urlsplit(origin).path.rstrip("/").rsplit("/", 1)[-1] or "model.lib"
    if not data.startswith(b"PK\x03\x04"):
        return data, name
    with zipfile.ZipFile(io.BytesIO(data)) as zf:
        members = [m for m in zf.namelist() if not m.endswith("/")]
        candidates: list[tuple[int, str]] = []
        for m in members:
            suffix = Path(m).suffix.lower()
            if suffix in _MODEL_EXTENSIONS:
                candidates.append((_MODEL_EXTENSIONS.index(suffix), m))
        for _, member in sorted(candidates):
            payload = zf.read(member)
            text = payload.decode("utf-8", errors="replace").lower()
            if ".subckt" in text or ".model" in text:
                return payload, Path(member).name
        raise ValueError(
            f"archive from {public_url(origin)} contains no recognizable SPICE model "
            f"(members: {members[:20]})"
        )


def _looks_like_model_url(value: str) -> bool:
    low = value.lower()
    if not low.startswith(("http://", "https://")):
        return False
    path = low.split("?", 1)[0]
    if path.endswith((".lib", ".cir", ".sub", ".mod")):
        return True
    return path.endswith(".zip") and ("spice" in path or "pspice" in path)


def _iter_offer_strings(offer: dict):
    for key in ("product_url", "datasheet_url"):
        if isinstance(offer.get(key), str):
            yield offer[key]
    for val in (offer.get("parameters") or {}).values():
        if isinstance(val, str):
            yield val


# The supply lookup this module's vendor-URL leg calls: a
# ``resolve_supply``-shaped callable, ``(mpn, manufacturer=None) -> dict`` with
# an ``offers`` list. Distributor lookups live in the parts package, which
# analysis may not import (SR-3092), so the MCP server installs
# ``kicad_mcp.footprints.supply.resolve_supply`` here at start-up with
# :func:`use_supply_lookup`. Until one is installed the leg finds nothing and
# the fetch fails honestly, asking for ``lib_path`` or ``url``.
_SUPPLY: dict[str, Callable[..., dict] | None] = {"lookup": None}


def use_supply_lookup(lookup: Callable[..., dict] | None) -> None:
    """Install (or, with ``None``, remove) the supply lookup behind the
    vendor-URL leg of :func:`fetch_vendor_model`."""
    _SUPPLY["lookup"] = lookup


def _model_url_from_supply(mpn: str,
                           manufacturer: Optional[str] = None,
                           ) -> Optional[tuple[str, str]]:
    """Best-effort vendor-URL leg via ``resolve_supply`` (issue SR-85).

    Scans the normalized offers' metadata (product/datasheet URLs +
    parametrics) for anything that *looks like* a SPICE model link. This leg
    is guarded end-to-end and never required — most distributor payloads
    don't carry model URLs, and the honest failure tells the caller to pass
    ``lib_path``/``url``. It uses the lookup installed with
    :func:`use_supply_lookup`, and finds nothing when none is.
    """
    lookup = _SUPPLY["lookup"]
    if lookup is None:
        return None
    try:
        res = lookup(mpn, manufacturer=manufacturer)
        for offer in res.get("offers", []):
            for val in _iter_offer_strings(offer):
                if _looks_like_model_url(val):
                    return val, f"discovered in {offer.get('source')} metadata"
    except Exception:  # noqa: BLE001 — best-effort leg, never required
        return None
    return None


def _load_provenance(path: Path) -> Optional[dict]:
    try:
        payload = json.loads(path.read_text())
    except (OSError, json.JSONDecodeError):
        return None
    return payload if payload.get("schema") == PROVENANCE_SCHEMA else None


def fetch_vendor_model(
    mpn: str,
    *,
    lib_path: Optional[str | Path] = None,
    url: Optional[str] = None,
    manufacturer: Optional[str] = None,
    cache_dir: Optional[Path | str] = None,
    refresh: bool = False,
    timestamp: Optional[str] = None,
    supply_resolver: Callable[..., Optional[tuple[str, str]]] = _model_url_from_supply,
    http_get: Callable[[str], bytes] = _http_get_bytes,
) -> dict:
    """Fetch/cache a part's SPICE model keyed by MPN.

    Source precedence: ``lib_path`` (user-supplied file — first-class,
    offline) → ``url`` (explicit) → the ``resolve_supply`` metadata leg
    (best-effort, guarded). A cache hit short-circuits all three unless
    ``refresh=True``.

    Returns ``{"ok", "mpn", "path", "source", "origin", "sha256",
    "provenance_path", "cached"}`` or ``{"ok": False, "error", ...}`` for
    fetch failures. A missing explicit ``lib_path`` raises ``ValueError``
    (caller mistake, error-loud); network legs degrade to structured errors.

    Provenance timestamps follow the registry's no-live-clock contract:
    ``timestamp`` is caller-supplied or stays ``None``.
    """
    cache = Path(cache_dir) if cache_dir else DEFAULT_MODEL_CACHE
    entry_dir = cache / _safe_stem(mpn)
    prov_path = entry_dir / "provenance.json"
    if lib_path is not None and not Path(lib_path).is_file():
        # before the cache: another file may have been kept for this part number (#596)
        raise ValueError(f"lib_path {lib_path} does not exist")

    if not refresh:
        prov = _load_provenance(prov_path)
        if prov and prov.get("file"):
            cached_file = entry_dir / prov["file"]
            # A user-supplied file always wins over a stale cache copy:
            # only serve the hit when the on-disk source still matches, or the
            # url is the one the copy came from.
            source_changed = (
                _sha256_bytes(Path(lib_path).read_bytes()) != prov.get("sha256")
                if lib_path is not None else not _same_url(url, prov)
            )
            if cached_file.is_file() and not source_changed:
                return {
                    "ok": True,
                    "mpn": mpn,
                    "path": str(cached_file),
                    "source": prov.get("source"),
                    "origin": prov.get("origin"),
                    "sha256": prov.get("sha256"),
                    "provenance_path": str(prov_path),
                    "cached": True,
                }

    # --- resolve the source ---
    if lib_path is not None:
        src = Path(lib_path)
        data = src.read_bytes()
        source, origin, filename = "file", str(src), src.name
        resolved_url: Optional[str] = None
    else:
        resolved_url = url
        source, note = "url", None
        if resolved_url is None:
            found = supply_resolver(mpn, manufacturer=manufacturer)
            if found is None:
                return {
                    "ok": False,
                    "mpn": mpn,
                    "error": (
                        f"no SPICE model source for {mpn!r}: no lib_path/url "
                        f"given and the supply-metadata leg found no model "
                        f"link. Download the vendor model manually and pass "
                        f"lib_path=, or pass url=."
                    ),
                }
            resolved_url, note = found
            source = "supply"
        try:
            raw = http_get(resolved_url)
            data, filename = _extract_model_payload(raw, resolved_url)
        except Exception as exc:  # noqa: BLE001 — network legs degrade honestly
            return {
                "ok": False,
                "mpn": mpn,
                "error": _fetch_error(resolved_url, exc),
                "origin": public_url(resolved_url),
            }
        origin = public_url(resolved_url)
        if note is not None:
            origin = f"{origin} ({note})"

    # One folder per content: a deck that ran with revision A of a model keeps
    # including A after revision B is cached under the same MPN (#586).
    sha = _sha256_bytes(data)
    safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", filename) or "model.lib"
    dest = entry_dir / sha[:16] / safe_name
    dest.parent.mkdir(parents=True, exist_ok=True)
    if not (dest.is_file() and dest.read_bytes() == data):
        dest.write_bytes(data)

    # Preserve prior probe records when the file content didn't change.
    prior = _load_provenance(prov_path) or {}
    probes = prior.get("probes", {}) if prior.get("sha256") == sha else {}

    prov_payload = {
        "schema": PROVENANCE_SCHEMA,
        "mpn": mpn,
        "manufacturer": manufacturer,
        "source": source,
        "origin": origin,
        **({"url_sha256": _sha256_bytes(resolved_url.encode())} if resolved_url else {}),
        "file": f"{dest.parent.name}/{safe_name}",
        "sha256": sha,
        "fetched_at": timestamp,
        "probes": probes,
    }
    prov_path.write_text(json.dumps(prov_payload, indent=2, sort_keys=True))
    return {
        "ok": True,
        "mpn": mpn,
        "path": str(dest),
        "source": source,
        "origin": origin,
        "sha256": sha,
        "provenance_path": str(prov_path),
        "cached": False,
    }


# --- the compat probe ---------------------------------------------------------


def _probe_harness(lib_path: Path, subckt: str, ports: list[str]) -> str:
    """Trivial dry-run netlist: instantiate the subckt with every port
    terminated 100k to ground and run ``.op``.

    The probe's job is *compatibility* — does ngspice parse and run the
    model at all — not electrical plausibility. All-grounded terminations
    converge trivially for the behavioral macro-models vendors ship; parse
    errors (the PSpice/encryption failure class this exists to catch)
    surface during deck parse regardless of bias.
    """
    nodes = [f"p{i + 1}" for i in range(len(ports))]
    lines = [
        f"* kicad_mcp SPICE model compat probe: {subckt}",
        f".include {lib_path}",
        f"X1 {' '.join(nodes)} {subckt}",
    ]
    lines += [f"Rterm{i + 1} {n} 0 100k" for i, n in enumerate(nodes)]
    lines += [".control", "op", "quit", ".endc", ".end"]
    return "\n".join(lines) + "\n"


def probe_model_compat(
    lib_path: Path | str,
    subckt: str,
    *,
    ports: Optional[list[str]] = None,
    modes: Optional[tuple[str, ...]] = None,
    backend: Any = None,
    work_dir: Optional[Path | str] = None,
    timeout_s: int = 30,
) -> dict:
    """Dry-run ``subckt`` from ``lib_path`` under each compat mode in order.

    ``modes`` entries are ``ngbehavior`` values; ``""`` means stock ngspice.
    Non-plain modes are applied via ``ngspice -D ngbehavior=<mode>`` so the
    setting lands before deck parse (a ``.control``-block ``set`` would be
    too late). Returns::

        {"ok": True, "mode": "psa", "modes_tried": [
            {"mode": "", "ok": False, "errors": [...]},
            {"mode": "psa", "ok": True, "errors": []}], ...}

    or ``{"ok": False, "modes_tried": [...], "diagnostic": [...]}`` with the
    ngspice error lines from the last attempt — the honest-failure surface.
    """
    import tempfile

    from silkrein.analysis.simulation import SpiceBackend, _scan_log_errors

    backend = backend or SpiceBackend()
    avail = backend.available()
    if not avail.get("available"):
        return {"ok": False, "modes_tried": [],
                "diagnostic": [avail.get("reason", "ngspice unavailable")]}

    lib_path = Path(lib_path)
    if ports is None:
        found = _pick_subckt(list_subckts(lib_path.read_text(errors="replace")),
                             subckt, str(lib_path))
        ports = found["ports"]
    modes = tuple(modes) if modes is not None else DEFAULT_COMPAT_MODES

    # SR-867 audit — OWNED: ``own_tmp`` gates the ``finally: rmtree`` below, so a
    # caller-supplied ``work_dir`` keeps its probe netlists and ours does not.
    own_tmp = work_dir is None
    work = Path(tempfile.mkdtemp(prefix="kicad_mcp_probe_")) if own_tmp else Path(work_dir)
    work.mkdir(parents=True, exist_ok=True)
    harness = _probe_harness(lib_path, subckt, ports)

    tried: list[dict] = []
    last_errors: list[str] = []
    try:
        for mode in modes:
            tag = mode or "plain"
            cir = work / f"probe_{tag}.cir"
            cir.write_text(harness)
            extra = ("-D", f"ngbehavior={mode}") if mode else ()
            try:
                run = backend.run(cir, timeout_s=timeout_s, extra_args=extra)
            except SpiceDeckRefused:
                raise               # SR-2654: the model reaches outside the root
            except Exception as exc:  # noqa: BLE001 — a crashed probe is a diagnostic
                tried.append({"mode": mode, "ok": False,
                              "errors": [f"{type(exc).__name__}: {exc}"]})
                last_errors = tried[-1]["errors"]
                continue
            # Scan BOTH streams: ngspice puts parse errors ("Error: no such
            # function 'if'" for PSpice-isms) on stderr, not stdout.
            errors = _scan_log_errors(run["stdout"] + "\n" + run["stderr"])
            if run["returncode"] != 0 and not errors:
                errors = [f"ngspice exited {run['returncode']}",
                          *run["stderr"].strip().splitlines()[-3:]]
            ok = run["returncode"] == 0 and not errors
            tried.append({"mode": mode, "ok": ok, "errors": errors})
            if ok:
                return {"ok": True, "mode": mode, "modes_tried": tried,
                        "ngspice_version": avail.get("version")}
            last_errors = errors
    finally:
        if own_tmp:
            shutil.rmtree(work, ignore_errors=True)

    return {
        "ok": False,
        "modes_tried": tried,
        "diagnostic": last_errors or ["probe produced no diagnostic"],
        "ngspice_version": avail.get("version"),
    }


def _cached_probe(prov_path: Path, key: str) -> Optional[dict]:
    prov = _load_provenance(prov_path)
    if prov:
        return (prov.get("probes") or {}).get(key)
    return None


def name_only_subckts(models: list) -> list:
    """``models`` with ``subckt`` filled in on each vendor entry that leaves it
    out because its library has only one, so a sweep can tell whose it is. An
    entry whose library cannot be read is left for the run to report."""
    out = []
    for entry in models:
        if isinstance(entry, dict) and not entry.get("subckt"):
            _validate_entry(entry)
            got = fetch_vendor_model(
                entry["mpn"], refresh=bool(entry.get("refresh")),
                **{k: entry.get(k) for k in ("lib_path", "url", "manufacturer")})
            found = (list_subckts(Path(got["path"]).read_text(errors="replace"))
                     if got["ok"] else [])
            if len(found) == 1:
                entry = {**entry, "subckt": found[0]["name"]}
        out.append(entry)
    return out


def _record_probe(prov_path: Path, key: str, probe: dict) -> None:
    prov = _load_provenance(prov_path)
    if prov is None:
        return
    prov.setdefault("probes", {})[key] = probe
    prov_path.write_text(json.dumps(prov, indent=2, sort_keys=True))


# --- full per-entry resolution --------------------------------------------------

_ALLOWED_ENTRY_KEYS = {
    "mpn", "lib_path", "url", "manufacturer", "subckt", "ref", "nodes",
    "fallback", "refresh", "compat_modes", "add", "fidelity",
}

#: What an entry may say its model is; the vocabulary of ``spice_compare``.
_DECLARED_FIDELITY = ("vendor", "from_datasheet", "generic")
#: A local file of which the entry does not say who made it (#1005).
USER_SUPPLIED = "user_supplied"
#: A fetched file whose host is no known vendor's (#1294).
UNVERIFIED = "unverified"


def _entry_fidelity(entry: dict, source: str | None = None, origin: str | None = None) -> str:
    """What the model of ``entry`` is: the entry's own word, else ``user_supplied`` for a
    local file, else by the host of its address: ``vendor`` or ``unverified``. ``source``
    and ``origin``: where a kept copy, or one from a supplier's link, came from."""
    if entry.get("fidelity") is not None:
        return entry["fidelity"]
    local = entry.get("lib_path") is not None or source == "file"
    if local:
        return USER_SUPPLIED
    return "vendor" if _from_a_vendor(entry.get("url") or origin) else UNVERIFIED


def _validate_entry(entry: dict) -> None:
    unknown = set(entry) - _ALLOWED_ENTRY_KEYS
    if unknown:
        raise ValueError(
            f"unknown vendor-model entry keys {sorted(unknown)}; "
            f"allowed: {sorted(_ALLOWED_ENTRY_KEYS)}"
        )
    if not entry.get("mpn"):
        raise ValueError("vendor-model entry requires 'mpn'")
    if entry.get("nodes") is not None and not entry.get("ref"):
        raise ValueError("vendor-model entry with 'nodes' requires 'ref'")
    if entry.get("add") and entry.get("nodes") is None:
        refuse("vendor-model entry with 'add' requires 'ref' and 'nodes'")
    said = entry.get("fidelity")
    if said is not None and said not in _DECLARED_FIDELITY:
        refuse(f"fidelity {said!r:.60} is not one of {', '.join(_DECLARED_FIDELITY)}")
    fb = entry.get("fallback")
    if fb is not None:
        if not isinstance(fb, dict) or not fb.get("model"):
            raise ValueError(
                "fallback must be {'model': <generic subckt model>, "
                "'nodes': <port mapping>}"
            )
        if not entry.get("ref"):
            raise ValueError("fallback rewiring requires 'ref' on the entry")
        if fb.get("nodes") is None:
            raise ValueError(
                "fallback requires its own 'nodes' mapping — generic port "
                "names differ from the vendor subckt's"
            )


def _resolve_generic_fallback(fallback: dict) -> dict:
    """Resolve a generic-subckt fallback: include line + parsed port list."""
    from silkrein.analysis.simulation import (
        _KICAD_SUBCKT_MODELS,
        find_kicad_spice_library,
        resolve_models,
    )

    model = fallback["model"]
    if model not in _KICAD_SUBCKT_MODELS:
        raise ValueError(
            f"fallback model {model!r} is not a generic subckt model; "
            f"available: {sorted(_KICAD_SUBCKT_MODELS)}"
        )
    include_lines = resolve_models([model])  # raises if the .sp is missing
    subckt_name = _KICAD_SUBCKT_MODELS[model]
    sp = find_kicad_spice_library()
    found = _pick_subckt(list_subckts(sp.read_text(errors="replace")),
                         subckt_name, str(sp))
    return {
        "include_line": include_lines[0],
        "subckt": subckt_name,
        "ports": found["ports"],
        "nodes": fallback["nodes"],
    }


def resolve_vendor_model(
    entry: dict,
    *,
    cache_dir: Optional[Path | str] = None,
    backend: Any = None,
    work_dir: Optional[Path | str] = None,
) -> dict:
    """Full pipeline for one ``models=[{...}]`` vendor entry.

    fetch/cache → encryption check → subckt/port parse → compat probe
    (cached per ``sha:subckt:ngspice-version``) → optional generic fallback.

    Returns a dict with ``ok``, ``fidelity`` (``"vendor"`` | ``"from_datasheet"`` |
    ``"generic"`` | ``"user_supplied"`` | ``"unverified"`` | ``"generic_fallback"``),
    the *active* ``subckt``/``ports``/``nodes``
    (post-fallback if one fired), ``include_line``, ``compat_mode``,
    ``probe``, ``mpn``, ``ref``, and — on honest failure — ``error`` +
    ``diagnostic``. Declaration mistakes (unknown keys, bad port mapping,
    missing subckt name) raise ``ValueError``; model-quality failures
    (fetch/encryption/probe) return ``ok=False`` or fall back when the entry
    declares one.
    """
    _validate_entry(entry)
    mpn = entry["mpn"]
    fallback_spec = entry.get("fallback")
    source = origin = None              # known once the model is fetched

    # Resolve (and validate) the fallback up front, so a typoed fallback is a
    # loud ValueError now — not a surprise after a probe failure.
    fallback = _resolve_generic_fallback(fallback_spec) if fallback_spec else None

    def _fail(reason: str, *, probe: Optional[dict] = None,
              diagnostic: Optional[list] = None) -> dict:
        if fallback is not None:
            return {
                "ok": True,
                "fidelity": "generic_fallback",
                "mpn": mpn,
                "ref": entry.get("ref"),
                "subckt": fallback["subckt"],
                "ports": fallback["ports"],
                "nodes": fallback["nodes"],
                "include_line": fallback["include_line"],
                "compat_mode": "",
                "fallback_reason": reason,
                "probe": probe,
                "diagnostic": diagnostic or [],
            }
        return {
            "ok": False,
            "fidelity": _entry_fidelity(entry, source, origin),
            "mpn": mpn,
            "ref": entry.get("ref"),
            "error": reason,
            "probe": probe,
            "diagnostic": diagnostic or [],
        }

    fetched = fetch_vendor_model(
        mpn,
        lib_path=entry.get("lib_path"),
        url=entry.get("url"),
        manufacturer=entry.get("manufacturer"),
        cache_dir=cache_dir,
        refresh=bool(entry.get("refresh")),
    )
    origin = fetched.get("origin")
    if not fetched["ok"]:
        return _fail(fetched["error"])
    source = fetched["source"]

    lib = Path(fetched["path"])
    text = lib.read_text(errors="replace")

    encrypted = detect_encryption(text)
    if encrypted is not None:
        return _fail(
            f"vendor model for {mpn!r} is unusable: {encrypted}. "
            f"ngspice cannot run encrypted models — source a plain-text "
            f"SPICE/PSpice model instead ({fetched['origin']})."
        )

    found = _pick_subckt(list_subckts(text), entry.get("subckt"),
                         f"{lib} (model for {mpn!r})")
    subckt, ports = found["name"], found["ports"]

    # Quirk-table probe order (entry override > vendor match > default).
    if entry.get("compat_modes") is not None:
        modes = tuple(entry["compat_modes"])
    else:
        quirk = identify_vendor(url=fetched.get("origin"),
                                manufacturer=entry.get("manufacturer"))
        modes = tuple(quirk["compat_modes"]) if quirk else DEFAULT_COMPAT_MODES

    # Probe, with the outcome cached in the provenance sidecar.
    from silkrein.analysis.simulation import SpiceBackend

    backend = backend or SpiceBackend()
    version = backend.available().get("version", "unknown")
    probe_key = f"{subckt}@{fetched['sha256'][:16]}@ngspice-{version}@{','.join(modes)}"
    prov_path = Path(fetched["provenance_path"])
    probe = None if entry.get("refresh") else _cached_probe(prov_path, probe_key)
    probe_cached = probe is not None
    if probe is None:
        probe = probe_model_compat(
            lib, subckt, ports=ports, modes=modes,
            backend=backend, work_dir=work_dir,
        )
        _record_probe(prov_path, probe_key, probe)
    probe = {**probe, "cached": probe_cached}

    if not probe["ok"]:
        return _fail(
            f"vendor model {subckt!r} for {mpn!r} failed the ngspice compat "
            f"probe under all modes {list(modes)} — see diagnostic",
            probe=probe,
            diagnostic=probe.get("diagnostic", []),
        )

    return {
        "ok": True,
        "fidelity": _entry_fidelity(entry, source, origin),
        "mpn": mpn,
        "ref": entry.get("ref"),
        "subckt": subckt,
        "ports": ports,
        "nodes": entry.get("nodes"),
        "include_line": f".include {lib}",
        "compat_mode": probe["mode"],
        "source": fetched["source"],
        "origin": fetched["origin"],
        "sha256": fetched["sha256"],
        "probe": probe,
    }


# --- netlist wiring helpers (used by simulation.simulate) ----------------------


def ordered_instance_nodes(nodes: dict | list, ports: list[str],
                           *, context: str) -> list[str]:
    """Validate a declared port mapping and return nodes in subckt port order.

    A dict maps *subckt port names* → circuit nets: every key must name a
    real port and every port must be mapped (case-insensitive), error-loud
    on both — this is the declared/validated form. A list is taken as
    already port-ordered and only arity-checked; the caller owns the order
    (the resolved port list is echoed in results so it can be verified).
    """
    if isinstance(nodes, dict):
        by_port = {p.lower(): p for p in ports}
        mapped: dict[str, str] = {}
        unknown: list[str] = []
        for key, net in nodes.items():
            port = by_port.get(str(key).lower())
            if port is None:
                unknown.append(str(key))
            else:
                mapped[port] = str(net)
        missing = [p for p in ports if p not in mapped]
        if unknown or missing:
            raise ValueError(
                f"{context}: bad port mapping — unknown ports {unknown}, "
                f"unmapped ports {missing}; subckt ports are {ports}"
            )
        return [mapped[p] for p in ports]
    node_list = [str(n) for n in nodes]
    if len(node_list) != len(ports):
        raise ValueError(
            f"{context}: {len(node_list)} nodes given but subckt has "
            f"{len(ports)} ports {ports}"
        )
    return node_list


def instance_line(ref: str, nodes: list[str], subckt: str) -> str:
    """``X<ref> <nodes…> <subckt>`` — ref may be given with or without X."""
    xref = ref if ref.upper().startswith("X") else f"X{ref}"
    return f"{xref} {' '.join(nodes)} {subckt}"


def splice_instance(netlist_body: str, ref: str, line: str, *,
                    add: bool = False) -> str:
    """Put ``line`` in place of the netlist's line for ``ref``.

    ``U1`` finds ``XU1``, or the line called ``U1`` itself: KiCad writes a part
    that has no model as ``U1 __U1``. Raises ``ValueError`` when there is no such
    line: appending the candidate would leave it in parallel with the part it
    was meant to replace (#586). ``add=True`` says the netlist has no such part
    and one is to be appended; it raises when there is one."""
    lines = netlist_body.splitlines()
    xref = ref if ref.upper().startswith("X") else f"X{ref}"
    at = find_device(lines, [xref, ref], top_only=True)
    if at is None and not add:
        refuse(
            f"ref {ref!r} matches no part in the netlist (subcircuit instances "
            f"there: {', '.join(instance_refs(lines)) or 'none'}). Name the part this model "
            f"replaces, or pass 'add': true in the models entry to add a new "
            f"instance beside the existing parts"
        )
    if at is not None and add:
        refuse(
            f"'add' is set but the netlist already has {lines[at].split()[0]}; "
            f"drop 'add' to replace it, or give the new instance another ref"
        )
    if at is None:
        lines.append(line)
    else:
        end = at + 1
        while end < len(lines) and lines[end].lstrip().startswith("+"):
            end += 1                # the old line's continuation goes with it
        lines[at:end] = [line]
    return "\n".join(lines) + "\n"


def validate_existing_instances(netlist_body: str, subckt: str,
                                ports: list[str], *, mpn: str,
                                ref: str | None = None) -> list[str]:
    """For entries without ``nodes``: the netlist itself must already
    instantiate the subckt, with matching arity, on ``ref`` when the entry
    names one. Returns the matching refs;
    raises error-loud otherwise (a resolved-but-unused model, or an X line
    whose node count disagrees with the vendor port list, is exactly the
    silent-nonsense case this exists to prevent).
    """
    refs: list[str] = []
    for line in _joined_lines(netlist_body)[1:]:       # after the title
        tokens = x_tokens(line)
        slot = model_slot(tokens) if line[:1].upper() == "X" else None
        if slot is not None and tokens[slot].lower() == subckt.lower():
            n_nodes = slot - 1
            if n_nodes != len(ports):
                raise ValueError(
                    f"{tokens[0]} instantiates {subckt} with {n_nodes} nodes "
                    f"but the vendor subckt has {len(ports)} ports {ports} "
                    f"(model for {mpn!r}) — fix the X line or pass "
                    f"ref+nodes to have it emitted from the mapping"
                )
            refs.append(tokens[0])
    if not refs:
        raise ValueError(
            f"vendor model {subckt!r} for {mpn!r} resolved but nothing in "
            f"the netlist instantiates it — pass ref+nodes in the model "
            f"entry, or add an X line referencing {subckt}"
        )
    if ref and not any(same_part(ref, r) for r in refs):
        refuse(
            f"the models entry for {mpn!r} names ref {ref!r}, but {subckt} is "
            f"instantiated by {', '.join(refs)}; correct the ref or drop it"
        )
    return refs


# --- provenance summary (the model_fidelity result block) -----------------------


def build_fidelity_summary(generic_models: list[str],
                           vendor_results: list[dict]) -> dict:
    """The ``model_fidelity`` block every ``simulate()`` result carries.

    ``overall`` is the one fidelity that every model of the run has (``vendor``,
    ``from_datasheet``, ``generic``, ``user_supplied`` or ``unverified``), else ``"mixed"``; so
    it is ``"vendor"`` only when every model is known to be one. A generic model and a
    fallback count as ``"generic"``, and so does a run in which no model survived.
    Mirrors the generated-vs-vendor provenance pattern of the footprint registry.
    """
    devices = []
    fallbacks = []
    kinds = {"generic"} if generic_models else set()
    for r in vendor_results:
        fell_back = r.get("fidelity") == "generic_fallback"
        fidelity = "generic" if fell_back else r.get("fidelity") or USER_SUPPLIED
        if r.get("ok"):
            kinds.add(fidelity)
        dev = {
            "ref": r.get("ref"),
            "mpn": r.get("mpn"),
            "fidelity": fidelity,
            "subckt": r.get("subckt"),
        }
        if r.get("ok") and not fell_back:
            dev.update({
                "compat_mode": r.get("compat_mode", ""),
                "source": r.get("source"),
                "sha256": r.get("sha256"),
            })
        if fell_back:
            fb = {
                "ref": r.get("ref"),
                "mpn": r.get("mpn"),
                "fell_back_to": r.get("subckt"),
                "reason": r.get("fallback_reason"),
            }
            if r.get("probe") is not None:
                fb["probe"] = r["probe"]
            fallbacks.append(fb)
        devices.append(dev)

    overall = "mixed" if len(kinds) > 1 else next(iter(kinds), "generic")
    summary: dict = {"overall": overall, "devices": devices}
    if generic_models:
        summary["generic_models"] = sorted(set(generic_models))
    if fallbacks:
        summary["fallbacks"] = fallbacks
    return summary
