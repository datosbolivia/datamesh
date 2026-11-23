from __future__ import annotations

import os
from pathlib import Path
import re
from typing import Any, Dict, Optional, Tuple, Union

# Sovereign, offline-safe W3C JSON-LD @context URN for OKF/ODKF v0.3 (SPEC §14.2, §16.4).
OKF_IMPLICIT_CONTEXT: str = "urn:okf:ns:v0.3"
OKF_LOCAL_CONTEXT_PATH: str = "/.well-known/okf-context.jsonld"

# Canonical W3C and allied vocabularies mapped by the implicit OKF v0.3 @context.
W3C_STANDARD_NAMESPACES: Dict[str, str] = {
    "@vocab": "urn:okf:ns:v0.3#",
    "okf": "urn:okf:ns:v0.3#",
    "dcat": "http://www.w3.org/ns/dcat#",
    "dcterms": "http://purl.org/dc/terms/",
    "dct": "http://purl.org/dc/terms/",
    "prov": "http://www.w3.org/ns/prov#",
    "skos": "http://www.w3.org/2004/02/skos/core#",
    "odrl": "http://www.w3.org/ns/odrl/2/",
    "dpv": "https://w3id.org/dpv#",
    "dqv": "http://www.w3.org/ns/dqv#",
    "qudt": "http://qudt.org/schema/qudt/",
    "owl": "http://www.w3.org/2002/07/owl#",
    "schema": "https://schema.org/",
    "spdx": "http://spdx.org/rdf/terms#",
}

W3C_KEY_TO_OKF_KEY: Dict[str, str] = {
    "@type": "type",
    "@id": "resource",
    "dcterms:title": "title",
    "dct:title": "title",
    "http://purl.org/dc/terms/title": "title",
    "https://schema.org/name": "title",
    "schema:name": "title",
    "dcterms:description": "description",
    "dct:description": "description",
    "http://purl.org/dc/terms/description": "description",
    "https://schema.org/description": "description",
    "schema:description": "description",
    "dcterms:license": "license",
    "dct:license": "license",
    "http://purl.org/dc/terms/license": "license",
    "schema:license": "license",
    "dcterms:publisher": "publisher",
    "dct:publisher": "publisher",
    "dcat:keyword": "tags",
    "schema:keywords": "tags",
    "dcat:theme": "skos",
    "dcat:conformsTo": "contracts",
    "dcterms:conformsTo": "contracts",
    "dct:conformsTo": "contracts",
    "prov:wasDerivedFrom": "sources",
    "http://www.w3.org/ns/prov#wasDerivedFrom": "sources",
    "prov:qualifiedGeneration": "generated",
    "prov:wasGeneratedBy": "generated",
    "prov:wasAttributedTo": "verified",
    "odrl:hasPolicy": "policy",
    "http://www.w3.org/ns/odrl/2/hasPolicy": "policy",
    "dqv:hasQualityMeasurement": "quality",
    "okf:staleAfter": "stale_after",
    "okf:nature": "nature",
    "skos:exactMatch": "exact_match",
    "skos:closeMatch": "close_match",
    "skos:broader": "broader",
    "dcterms:spatial": "spatial",
    "dct:spatial": "spatial",
    "dcterms:temporal": "temporal",
    "dct:temporal": "temporal",
}

_IRI_TYPE_TO_CURIE: Dict[str, str] = {
    "http://www.w3.org/ns/dcat#Dataset": "dcat:Dataset",
    "http://www.w3.org/ns/dcat#DataService": "dcat:DataService",
    "http://www.w3.org/ns/dcat#Catalog": "dcat:Catalog",
    "http://www.w3.org/ns/dcat#CatalogRecord": "dcat:CatalogRecord",
    "http://www.w3.org/2004/02/skos/core#Concept": "skos:Concept",
}

_URI_SCHEME_RE = re.compile(r"^([a-zA-Z][a-zA-Z0-9+\-.]*):")


def split_concept_document(raw_content: str) -> Tuple[str, str, bool]:
    """Split a UTF-8 Markdown document into YAML frontmatter text and exact raw body.

    Only a ``---`` delimiter on line 1 opens frontmatter so horizontal rules in the
    Markdown body cannot corrupt frontmatter parsing or RFC 8785 signature digests.

    Args:
        raw_content: Full UTF-8 text of an OKF Markdown concept document.

    Returns:
        Tuple of ``(frontmatter_text, raw_body, has_frontmatter)``.

    References:
        OKF v0.3 PE1 (§4, §7).
    """
    if not raw_content:
        return "", "", False

    first_nl = raw_content.find("\n")
    if first_nl == -1:
        return "", raw_content, False

    first_line = raw_content[:first_nl].rstrip("\r \t")
    if first_line != "---":
        return "", raw_content, False

    cursor = first_nl + 1
    total_len = len(raw_content)
    while cursor <= total_len:
        next_nl = raw_content.find("\n", cursor)
        if next_nl == -1:
            line = raw_content[cursor:]
            line_end = cursor
            body_start = total_len
        else:
            line = raw_content[cursor:next_nl]
            line_end = cursor
            body_start = next_nl + 1

        if line.rstrip("\r \t") == "---":
            fm = raw_content[first_nl + 1 : line_end]
            if fm.endswith("\r\n"):
                fm = fm[:-2]
            elif fm.endswith("\n") or fm.endswith("\r"):
                fm = fm[:-1]
            return fm, raw_content[body_start:], True

        if next_nl == -1:
            break
        cursor = body_start

    return "", raw_content, False


def normalize_semantic_field_dict(raw_field: Dict[str, Any]) -> Dict[str, Any]:
    """Normalize one semantic_fields entry supporting concept_id, rdf_type, and concept_ref.

    Args:
        raw_field: Raw semantic field dictionary from frontmatter or DataPackage.

    Returns:
        Copied dictionary with synchronized ``concept_id``, ``concept_ref`` (read alias),
        and ``rdf_type``.

    References:
        OKF/ODKF v0.3 §14.2 (W3C YAML-LD semantic_fields).
    """
    out = dict(raw_field)
    cid = out.get("concept_id") or out.get("concept_ref") or out.get("concept")
    if cid:
        cid_str = str(cid).strip()
        out.setdefault("concept_id", cid_str)
        out.setdefault("concept_ref", cid_str)
    rtype = out.get("rdf_type") or out.get("rdfType")
    if rtype:
        out["rdf_type"] = str(rtype).strip()
    return out


def normalize_w3c_frontmatter(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Map explicit W3C YAML-LD CURIEs/IRIs and v0.2 aliases to canonical OKF v0.3 keys.

    Preserves ``_extras.<namespace>`` and all unknown producer root keys losslessly.

    Args:
        raw: Parsed YAML frontmatter mapping, or ``None``.

    Returns:
        Normalized frontmatter dictionary ready for domain models or translation.

    References:
        OKF/ODKF v0.3 §4.1, §14.2, §16.4 (implicit @context v0.3.jsonld).
    """
    if not raw or not isinstance(raw, dict):
        return {}

    out: Dict[str, Any] = {}
    for k, v in raw.items():
        key_str = str(k)
        if key_str == "@context":
            continue
        mapped = W3C_KEY_TO_OKF_KEY.get(key_str.strip())
        if mapped and mapped not in raw:
            out[mapped] = v
            continue
        out[key_str] = v

    if isinstance(out.get("type"), str):
        t_trim = out["type"].strip()
        if t_trim in _IRI_TYPE_TO_CURIE:
            out["type"] = _IRI_TYPE_TO_CURIE[t_trim]

    # Deprecated v0.2 alias: freshness.expires -> stale_after
    if "stale_after" not in out and isinstance(out.get("freshness"), dict):
        expires = out["freshness"].get("expires")
        if expires is not None and str(expires).strip():
            out["stale_after"] = expires

    # Deprecated v0.2 alias: lineage.sources / lineage.source -> sources
    if "sources" not in out and isinstance(out.get("lineage"), dict):
        lin = out["lineage"]
        if lin.get("sources") is not None:
            out["sources"] = lin["sources"]
        elif lin.get("source") is not None:
            out["sources"] = lin["source"]

    # Normalize semantic_fields entries (concept_id / rdf_type + concept_ref read alias)
    if isinstance(out.get("semantic_fields"), list):
        out["semantic_fields"] = [
            normalize_semantic_field_dict(sf) if isinstance(sf, dict) else sf
            for sf in out["semantic_fields"]
        ]

    return out


def validate_remote_url_scheme(raw_ref: str, allow_sovereign_triad: bool = False) -> Tuple[bool, Optional[str]]:
    """Enforce OE6 URL scheme guard permitting only http(s) remote references.

    Args:
        raw_ref: Candidate path, URL, or triad reference.
        allow_sovereign_triad: When True, permits ``okf://``, ``odkf://``, and
            ``datamesh://`` sovereign URI schemes alongside ``http(s)://``.

    Returns:
        Tuple ``(has_explicit_scheme, error_message)`` where ``error_message`` is
        ``None`` if allowed.

    References:
        OKF/ODKF v0.3 §14.5 OE6.
    """
    trimmed = (raw_ref or "").strip()
    if not trimmed:
        return False, None

    match = _URI_SCHEME_RE.match(trimmed)
    if not match:
        return False, None

    scheme = match.group(1).lower()
    if "://" not in trimmed and scheme not in ("javascript", "data", "mailto", "file", "gopher", "ftp"):
        return False, None

    if scheme in ("http", "https"):
        return True, None
    if scheme in ("okf", "odkf", "datamesh"):
        if allow_sovereign_triad:
            return True, None
        return True, f"scheme '{scheme}://' is not permitted in direct HTTP reference '{trimmed}'"

    return True, f"disallowed URI scheme '{scheme}:' in '{trimmed}' (only http:// and https:// are permitted)"


def resolve_bundle_root(start_path: Union[str, Path]) -> Path:
    """Walk upward from start_path to locate the enclosing OKF bundle root.

    Searches up to 6 parent levels for ``index.md``, ``okf.yaml``, or ``.git``.

    Args:
        start_path: Concept file or directory inside a bundle.

    Returns:
        Absolute Path to the enclosing bundle root directory.

    References:
        OKF/ODKF v0.3 §14.5 OE7.
    """
    abs_path = Path(start_path).expanduser().resolve()
    directory = abs_path if abs_path.is_dir() else abs_path.parent

    curr = directory
    git_fallback: Optional[Path] = None
    for _ in range(6):
        if (curr / "index.md").exists() or (curr / "okf.yaml").exists():
            return curr
        if git_fallback is None and (curr / ".git").exists():
            git_fallback = curr
        parent = curr.parent
        if parent == curr:
            break
        curr = parent

    return git_fallback or directory


def is_path_within_root(root_dir: Union[str, Path], target_path: Union[str, Path]) -> bool:
    """Verify target_path stays lexically and through symlinks inside root_dir.

    Args:
        root_dir: Bundle root boundary directory.
        target_path: Candidate resolved file or binary path.

    Returns:
        True only when ``target_path`` resolves inside ``root_dir``.

    References:
        OKF/ODKF v0.3 §14.5 OE7 (Path Containment).
    """
    try:
        abs_root = os.path.abspath(os.fspath(root_dir))
        abs_target = os.path.abspath(os.fspath(target_path))
        rel = os.path.relpath(abs_target, abs_root)
        if rel == ".." or rel.startswith(f"..{os.sep}") or os.path.isabs(rel):
            return False

        real_root = os.path.realpath(abs_root)
        real_target = os.path.realpath(abs_target)
        real_rel = os.path.relpath(real_target, real_root)
        if real_rel == ".." or real_rel.startswith(f"..{os.sep}") or os.path.isabs(real_rel):
            return False
        return True
    except (OSError, ValueError):
        return False
