from __future__ import annotations

import copy
import json
import re
from typing import Any, Dict, List, Optional

from datamesh.domain.w3c import W3C_STANDARD_NAMESPACES, normalize_w3c_frontmatter, split_concept_document

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]

DCAT_CONTEXT: Dict[str, Any] = {"@version": 1.1, **W3C_STANDARD_NAMESPACES}
SUPPORTED_TRANSLATION_FORMATS = ("okf", "dcat", "ckan", "ckan-action", "datapackage", "stac", "schema-org")

_FORMAT_ALIASES: Dict[str, str] = {
    "okf": "okf",
    "okf-markdown": "okf",
    "md": "okf",
    "markdown": "okf",
    "dcat": "dcat",
    "w3c": "dcat",
    "w3c-jsonld": "dcat",
    "jsonld": "dcat",
    "ckan": "ckan",
    "ckan-action": "ckan-action",
    "ckan-v3": "ckan-action",
    "ckan-api": "ckan-action",
    "datapackage": "datapackage",
    "frictionless": "datapackage",
    "stac": "stac",
    "schema-org": "schema-org",
    "schema.org": "schema-org",
    "schema": "schema-org",
}

_KNOWN_OKF_MANIFEST_KEYS = {
    "type",
    "title",
    "description",
    "resource",
    "license",
    "tags",
    "dimensions",
    "skos",
    "exact_match",
    "close_match",
    "broader",
    "nature",
    "status",
    "supersedes",
    "superseded_by",
    "stale_after",
    "sources",
    "relations",
    "generated",
    "verified",
    "freshness",
    "contracts",
    "policy",
    "policies",
    "semantic_fields",
    "spatial",
    "temporal",
    "quality",
    "lineage",
    "emitter",
    "attester",
    "signatures",
    "_extras",
    "resources",
}


def _slugify(text: str) -> str:
    return re.sub(r"[^a-zA-Z0-9]+", "-", (text or "").strip().lower()).strip("-")


def _first_non_empty(*vals: Any) -> str:
    for v in vals:
        if isinstance(v, str) and v.strip():
            return v.strip()
    return ""


def _ensure_extras_ns(manifest: Dict[str, Any], namespace: str) -> Dict[str, Any]:
    extras = manifest.setdefault("_extras", {})
    ns = namespace.strip().lower()
    if ns not in extras or not isinstance(extras[ns], dict):
        extras[ns] = {}
    return extras[ns]


def detect_manifest_format(raw_text: str) -> str:
    """Infer standard manifest format from raw JSON/YAML/Markdown content.

    Args:
        raw_text: Raw manifest text.

    Returns:
        Canonical format identifier (``okf``, ``dcat``, ``ckan``, ``datapackage``,
        ``stac``, or ``schema-org``).

    References:
        OKF/ODKF v0.3 §16.2.6, §16.4.
    """
    trimmed = (raw_text or "").strip()
    if trimmed.startswith("---"):
        return "okf"
    try:
        raw = json.loads(trimmed)
    except Exception:
        return "okf"
    if isinstance(raw, dict):
        if "stac_version" in raw:
            return "stac"
        ctx = raw.get("@context")
        if isinstance(ctx, dict):
            return "dcat"
        if isinstance(ctx, str):
            if "schema.org" in ctx:
                return "schema-org"
            return "dcat"
        t = raw.get("@type")
        if isinstance(t, str):
            if t.lower() == "dataset":
                return "schema-org"
            return "dcat"
        if "extras" in raw or "notes" in raw:
            return "ckan"
        if "resources" in raw:
            return "datapackage"
    return "okf"


def _parse_okf_markdown(raw_text: str, fallback_id: str) -> Dict[str, Any]:
    fm_text, body, has_fm = split_concept_document(raw_text)
    if not has_fm:
        raise ValueError("document lacks valid OKF YAML frontmatter delimiters '---'")

    if yaml is not None:
        raw_map = yaml.safe_load(fm_text) or {}
    else:
        raw_map = json.loads(fm_text) if fm_text.strip() else {}
    if not isinstance(raw_map, dict):
        raise ValueError("OKF frontmatter must be a mapping")

    norm = normalize_w3c_frontmatter(raw_map)
    resources = list(norm.pop("resources", []) or [])

    custom_fields: Dict[str, Any] = {}
    manifest: Dict[str, Any] = {}
    for k, v in norm.items():
        if k == "custom_fields" and isinstance(v, dict):
            custom_fields.update(v)
        elif k in _KNOWN_OKF_MANIFEST_KEYS:
            manifest[k] = v
        else:
            custom_fields[k] = v
    if custom_fields:
        manifest["custom_fields"] = custom_fields

    if not manifest.get("title") and fallback_id:
        manifest["title"] = fallback_id
    ds_id = fallback_id or _slugify(str(manifest.get("title") or ""))

    return {
        "id": ds_id,
        "manifest": manifest,
        "description": str(manifest.get("description") or ""),
        "resources": resources,
        "raw_content": body.strip(),
    }


def _to_okf_markdown(dp: Dict[str, Any]) -> str:
    mf = copy.deepcopy(dp.get("manifest") or {})
    if not mf.get("description") and dp.get("description"):
        mf["description"] = dp["description"]

    custom_fields = mf.pop("custom_fields", None)
    ordered_fm: Dict[str, Any] = {}
    for k, v in mf.items():
        if v is not None and v != [] and v != {}:
            ordered_fm[k] = v
    if dp.get("resources"):
        ordered_fm["resources"] = dp["resources"]
    if isinstance(custom_fields, dict):
        for k, v in custom_fields.items():
            if k not in ordered_fm:
                ordered_fm[k] = v

    if yaml is not None:
        fm_yaml = yaml.safe_dump(ordered_fm, sort_keys=False, allow_unicode=True).strip()
    else:
        fm_yaml = json.dumps(ordered_fm, indent=2, ensure_ascii=False)

    body = str(dp.get("raw_content") or "").strip()
    if not body:
        heading = _first_non_empty(mf.get("title"), dp.get("id"), "Dataset")
        desc = _first_non_empty(dp.get("description"), mf.get("description"))
        body = f"# {heading}\n\n{desc}".strip() if desc else f"# {heading}"

    return f"---\n{fm_yaml}\n---\n\n{body}\n"


def _restore_okf_envelope(mf: Dict[str, Any], env: Dict[str, Any], default_ns: str) -> None:
    envelope_known = {
        "dimensions",
        "skos",
        "exact_match",
        "close_match",
        "broader",
        "spatial",
        "temporal",
        "status",
        "stale_after",
        "nature",
        "generated",
        "verified",
        "policy",
        "policies",
        "signatures",
        "emitter",
        "sources",
        "contracts",
        "semantic_fields",
        "quality",
        "okf_custom_fields",
        "_extras",
    }
    for key in (
        "dimensions",
        "skos",
        "exact_match",
        "close_match",
        "broader",
        "spatial",
        "temporal",
        "status",
        "stale_after",
        "nature",
        "generated",
        "verified",
        "policy",
        "policies",
        "signatures",
        "sources",
        "contracts",
        "semantic_fields",
        "quality",
    ):
        if key in env and env[key] is not None:
            mf[key] = copy.deepcopy(env[key])
    if isinstance(env.get("okf_custom_fields"), dict):
        mf.setdefault("custom_fields", {}).update(copy.deepcopy(env["okf_custom_fields"]))
    if isinstance(env.get("_extras"), dict):
        for ns, kv in env["_extras"].items():
            if isinstance(kv, dict) and kv:
                _ensure_extras_ns(mf, str(ns)).update(copy.deepcopy(kv))
    for k, v in env.items():
        if k not in envelope_known:
            _ensure_extras_ns(mf, default_ns)[k] = copy.deepcopy(v)


def _from_datapackage_like(raw_text: str, source_ns: str) -> Dict[str, Any]:
    raw_map = yaml.safe_load(raw_text) if yaml is not None else json.loads(raw_text)
    if not isinstance(raw_map, dict):
        raise ValueError(f"expected object for {source_ns} manifest")

    known = {
        "name",
        "id",
        "title",
        "notes",
        "description",
        "license",
        "license_id",
        "version",
        "keywords",
        "tags",
        "resources",
        "extras",
        "custom",
    }

    ds_id = _first_non_empty(raw_map.get("name"), raw_map.get("id"))
    title = _first_non_empty(raw_map.get("title"), ds_id)
    desc = _first_non_empty(raw_map.get("description"), raw_map.get("notes"))
    lic = _first_non_empty(raw_map.get("license"), raw_map.get("license_id"))
    version = _first_non_empty(raw_map.get("version"))

    tags: List[str] = []
    if isinstance(raw_map.get("keywords"), list):
        tags = [str(x).strip() for x in raw_map["keywords"] if str(x).strip()]
    elif isinstance(raw_map.get("tags"), list):
        for t in raw_map["tags"]:
            if isinstance(t, str) and t.strip():
                tags.append(t.strip())
            elif isinstance(t, dict) and t.get("name"):
                tags.append(str(t["name"]).strip())

    mf: Dict[str, Any] = {
        "type": "dcat:Dataset",
        "nature": "tabular",
        "title": title,
    }
    if desc:
        mf["description"] = desc
    if lic:
        mf["license"] = lic
    if tags:
        mf["tags"] = tags
    if version:
        mf["lineage"] = {"version": version}

    for env_key in ("extras", "custom"):
        env_val = raw_map.get(env_key)
        if isinstance(env_val, dict):
            _restore_okf_envelope(mf, env_val, source_ns)
        elif isinstance(env_val, list):
            ckan_env: Dict[str, Any] = {}
            raw_ckan_extras: Dict[str, Any] = {}
            for item in env_val:
                if not isinstance(item, dict):
                    continue
                k = str(item.get("key") or "").strip()
                if not k:
                    continue
                raw_v = item.get("value")
                dec_v = raw_v
                if isinstance(raw_v, str):
                    tr = raw_v.strip()
                    if (tr.startswith("{") and tr.endswith("}")) or (tr.startswith("[") and tr.endswith("]")) or tr in ("true", "false"):
                        try:
                            dec_v = json.loads(tr)
                        except Exception:
                            dec_v = raw_v
                if k.startswith("okf:"):
                    sub = k[len("okf:") :]
                    if sub == "extras":
                        ckan_env["_extras"] = dec_v
                    elif sub == "custom_fields":
                        ckan_env["okf_custom_fields"] = dec_v
                    else:
                        ckan_env[sub] = dec_v
                elif k == "x-policy":
                    ckan_env["policy"] = dec_v
                else:
                    raw_ckan_extras[k] = raw_v
            if ckan_env:
                _restore_okf_envelope(mf, ckan_env, source_ns)
            if raw_ckan_extras:
                _ensure_extras_ns(mf, source_ns)["ckan_extras"] = raw_ckan_extras

    for k, v in raw_map.items():
        if k not in known:
            _ensure_extras_ns(mf, source_ns)[k] = copy.deepcopy(v)
    if "notes" in raw_map and raw_map.get("description") is None:
        _ensure_extras_ns(mf, source_ns)["notes"] = raw_map["notes"]

    resources: List[Dict[str, Any]] = []
    for idx, rm in enumerate(raw_map.get("resources") or []):
        if not isinstance(rm, dict):
            continue
        res_entry: Dict[str, Any] = {
            "name": _first_non_empty(rm.get("name"), f"resource_{idx}"),
            "path": _first_non_empty(rm.get("path"), rm.get("url")),
            "format": _first_non_empty(rm.get("format")).lower(),
        }
        if rm.get("description"):
            res_entry["description"] = str(rm["description"])
        if rm.get("hash") or rm.get("sha256"):
            res_entry["hash_sha256"] = str(rm.get("hash") or rm.get("sha256"))
        if rm.get("bytes") is not None:
            res_entry["bytes_count"] = int(rm["bytes"])
        resources.append(res_entry)

    return {
        "id": ds_id or _slugify(title),
        "manifest": mf,
        "description": desc,
        "resources": resources,
    }


def _to_datapackage_like(dp: Dict[str, Any], target_ns: str) -> str:
    mf = dp.get("manifest") or {}
    title = str(mf.get("title") or "").strip()
    name = _slugify(title)
    if dp.get("id") and (not title or mf.get("_extras")):
        name = str(dp["id"]).strip()
    ns_extras = (mf.get("_extras") or {}).get(target_ns)
    if isinstance(ns_extras, dict) and isinstance(ns_extras.get("name"), str) and ns_extras["name"].strip():
        name = ns_extras["name"].strip()

    resources: List[Dict[str, Any]] = []
    for r in dp.get("resources") or []:
        if not isinstance(r, dict):
            continue
        res_obj: Dict[str, Any] = {"name": r.get("name", "")}
        if r.get("path"):
            res_obj["path"] = r["path"]
        if r.get("format"):
            res_obj["format"] = str(r["format"]).lower()
        if r.get("description"):
            res_obj["description"] = r["description"]
        if r.get("bytes_count"):
            res_obj["bytes"] = r["bytes_count"]
        if r.get("hash_sha256"):
            res_obj["hash"] = r["hash_sha256"]
        resources.append(res_obj)

    envelope: Dict[str, Any] = {}
    for key in (
        "dimensions",
        "skos",
        "exact_match",
        "close_match",
        "broader",
        "spatial",
        "temporal",
        "status",
        "stale_after",
        "nature",
        "generated",
        "verified",
        "policy",
        "policies",
        "signatures",
        "sources",
        "contracts",
        "semantic_fields",
        "quality",
    ):
        if mf.get(key):
            envelope[key] = copy.deepcopy(mf[key])
    if mf.get("custom_fields"):
        envelope["okf_custom_fields"] = copy.deepcopy(mf["custom_fields"])

    other_extras = {
        ns: copy.deepcopy(kv)
        for ns, kv in (mf.get("_extras") or {}).items()
        if ns != target_ns and isinstance(kv, dict) and kv
    }
    if other_extras:
        envelope["_extras"] = other_extras

    out: Dict[str, Any] = {"name": name, "resources": resources}
    if title:
        out["title"] = title
    desc = _first_non_empty(dp.get("description"), mf.get("description"))
    if desc:
        out["description"] = desc
    if mf.get("license"):
        out["license"] = mf["license"]
    lin = mf.get("lineage") or {}
    if isinstance(lin, dict) and lin.get("version"):
        out["version"] = lin["version"]
    if mf.get("tags"):
        out["keywords"] = list(mf["tags"])

    if isinstance(ns_extras, dict):
        for k, v in ns_extras.items():
            out[k] = copy.deepcopy(v)

    out["extras" if target_ns == "ckan" else "custom"] = envelope
    return json.dumps(out, indent=2, ensure_ascii=False)


def _to_ckan_action_json(dp: Dict[str, Any]) -> str:
    mf = dp.get("manifest") or {}
    title = str(mf.get("title") or "").strip()
    name = _slugify(title)
    if dp.get("id") and (not title or mf.get("_extras")):
        name = str(dp["id"]).strip()
    ckan_ns = (mf.get("_extras") or {}).get("ckan") or {}
    if isinstance(ckan_ns, dict) and isinstance(ckan_ns.get("name"), str) and ckan_ns["name"].strip():
        name = ckan_ns["name"].strip()

    resources: List[Dict[str, Any]] = []
    for r in dp.get("resources") or []:
        if not isinstance(r, dict):
            continue
        res_obj: Dict[str, Any] = {
            "name": r.get("name", ""),
            "url": r.get("path", ""),
            "format": str(r.get("format") or "").upper(),
        }
        if r.get("description"):
            res_obj["description"] = r["description"]
        if r.get("bytes_count"):
            res_obj["size"] = r["bytes_count"]
        if r.get("hash_sha256"):
            res_obj["hash"] = r["hash_sha256"]
        resources.append(res_obj)

    def _encode_val(v: Any) -> str:
        return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, separators=(",", ":"))

    extras_kv: Dict[str, str] = {}
    for key in (
        "nature", "status", "stale_after", "policy", "policies",
        "signatures", "dimensions", "skos", "spatial", "temporal", "contracts",
    ):
        if mf.get(key) is not None and mf.get(key) != [] and mf.get(key) != "":
            extras_kv[f"okf:{key}"] = _encode_val(mf[key])
    if mf.get("custom_fields"):
        extras_kv["okf:custom_fields"] = _encode_val(mf["custom_fields"])
    other_extras = {
        ns: copy.deepcopy(kv)
        for ns, kv in (mf.get("_extras") or {}).items()
        if ns != "ckan" and isinstance(kv, dict) and kv
    }
    if other_extras:
        extras_kv["okf:extras"] = _encode_val(other_extras)

    out: Dict[str, Any] = {"name": name, "resources": resources}
    if title:
        out["title"] = title
    desc = _first_non_empty(dp.get("description"), mf.get("description"))
    if desc:
        out["notes"] = desc
    if mf.get("license"):
        out["license_id"] = mf["license"]
    lin = mf.get("lineage") or {}
    if isinstance(lin, dict) and lin.get("version"):
        out["version"] = lin["version"]
    if mf.get("tags"):
        out["tags"] = [{"name": str(t)} for t in mf["tags"] if str(t).strip()]

    root_reserved = {"name", "title", "notes", "license_id", "version", "tags", "resources", "extras"}
    if isinstance(ckan_ns, dict):
        if isinstance(ckan_ns.get("ckan_extras"), dict):
            for k, v in ckan_ns["ckan_extras"].items():
                extras_kv.setdefault(str(k), _encode_val(v))
        for k, v in ckan_ns.items():
            if k in ("ckan_extras", "ckan_extras_list") or k in root_reserved:
                continue
            out[k] = copy.deepcopy(v)

    if extras_kv:
        out["extras"] = [{"key": k, "value": extras_kv[k]} for k in sorted(extras_kv.keys())]
    return json.dumps(out, indent=2, ensure_ascii=False)


def _to_dcat_json(dp: Dict[str, Any]) -> str:
    mf = dp.get("manifest") or {}
    dcat_type = str(mf.get("type") or "").strip()
    if not dcat_type or dcat_type.lower() == "dataset":
        dcat_type = "dcat:Dataset"
    elif dcat_type.lower() == "service":
        dcat_type = "dcat:DataService"

    desc = _first_non_empty(dp.get("description"), mf.get("description"))
    keywords = list(mf.get("tags") or []) or list(mf.get("dimensions") or [])
    theme = list(mf.get("skos") or []) or list(mf.get("dimensions") or [])

    out: Dict[str, Any] = {
        "@context": copy.deepcopy(DCAT_CONTEXT),
        "@type": dcat_type,
    }
    id_val = _first_non_empty(mf.get("resource"), dp.get("id"))
    if id_val:
        out["@id"] = id_val
    if mf.get("title"):
        out["dct:title"] = mf["title"]
    if desc:
        out["dct:description"] = desc
    if mf.get("license"):
        out["dct:license"] = mf["license"]
    lin = mf.get("lineage") or {}
    if isinstance(lin, dict) and lin.get("version"):
        out["owl:versionInfo"] = lin["version"]
    if keywords:
        out["dcat:keyword"] = keywords
    if theme:
        out["dcat:theme"] = theme

    field_map = {
        "exact_match": "skos:exactMatch",
        "close_match": "skos:closeMatch",
        "broader": "skos:broader",
        "contracts": "dct:conformsTo",
        "sources": "prov:wasDerivedFrom",
        "generated": "prov:qualifiedGeneration",
        "verified": "prov:wasAttributedTo",
        "policy": "odrl:hasPolicy",
        "policies": "okf:policies",
        "nature": "okf:nature",
        "status": "okf:status",
        "stale_after": "okf:staleAfter",
        "dimensions": "okf:dimensions",
        "semantic_fields": "okf:semanticFields",
        "spatial": "dct:spatial",
        "temporal": "dct:temporal",
        "quality": "dqv:hasQualityMeasurement",
        "signatures": "okf:signatures",
        "_extras": "_extras",
        "custom_fields": "okf:customFields",
    }
    for src_k, tgt_k in field_map.items():
        if mf.get(src_k):
            out[tgt_k] = copy.deepcopy(mf[src_k])
    if isinstance(lin, dict) and lin.get("transformations"):
        out["prov:wasGeneratedBy"] = copy.deepcopy(lin["transformations"])

    dists: List[Dict[str, Any]] = []
    for r in dp.get("resources") or []:
        if not isinstance(r, dict):
            continue
        dist: Dict[str, Any] = {"@type": "dcat:Distribution"}
        if r.get("name"):
            dist["dcterms:title"] = r["name"]
        if r.get("description"):
            dist["dcterms:description"] = r["description"]
        if r.get("format"):
            dist["dct:format"] = str(r["format"]).lower()
        if r.get("path"):
            dist["dcat:accessURL"] = r["path"]
        if r.get("bytes_count"):
            dist["dcat:byteSize"] = r["bytes_count"]
        if r.get("hash_sha256"):
            dist["spdx:checksum"] = r["hash_sha256"]
        dists.append(dist)
    if dists:
        out["dcat:distribution"] = dists

    return json.dumps(out, indent=2, ensure_ascii=False)


def _from_dcat_json(raw_text: str) -> Dict[str, Any]:
    raw = json.loads(raw_text)
    if not isinstance(raw, dict):
        raise ValueError("DCAT JSON-LD must be an object")

    known_dcat = {
        "@context",
        "@type",
        "@id",
        "dct:title",
        "dcterms:title",
        "dct:description",
        "dcterms:description",
        "dct:license",
        "dcterms:license",
        "dct:issued",
        "dct:modified",
        "owl:versionInfo",
        "dcat:keyword",
        "dcat:theme",
        "skos:exactMatch",
        "skos:closeMatch",
        "skos:broader",
        "dct:conformsTo",
        "dcterms:conformsTo",
        "dcat:conformsTo",
        "prov:wasDerivedFrom",
        "prov:qualifiedGeneration",
        "prov:wasAttributedTo",
        "odrl:hasPolicy",
        "okf:policies",
        "okf:nature",
        "okf:status",
        "okf:staleAfter",
        "okf:dimensions",
        "okf:semanticFields",
        "dct:spatial",
        "dct:temporal",
        "dqv:hasQualityMeasurement",
        "prov:wasGeneratedBy",
        "prov:wasGeneratedByActivity",
        "okf:signatures",
        "dcat:distribution",
        "_extras",
        "okf:customFields",
    }

    title = _first_non_empty(raw.get("dct:title"), raw.get("dcterms:title"), raw.get("title"), raw.get("@id"))
    desc = _first_non_empty(raw.get("dct:description"), raw.get("dcterms:description"), raw.get("description"))
    lic = _first_non_empty(raw.get("dct:license"), raw.get("dcterms:license"), raw.get("license"))
    typ = _first_non_empty(raw.get("@type"), "dcat:Dataset")

    mf: Dict[str, Any] = {"type": typ, "title": title}
    if desc:
        mf["description"] = desc
    if raw.get("@id"):
        mf["resource"] = raw["@id"]
    if lic:
        mf["license"] = lic

    reverse_map = {
        "dcat:keyword": "tags",
        "dcat:theme": "skos",
        "skos:exactMatch": "exact_match",
        "skos:closeMatch": "close_match",
        "skos:broader": "broader",
        "dct:conformsTo": "contracts",
        "prov:wasDerivedFrom": "sources",
        "prov:qualifiedGeneration": "generated",
        "prov:wasAttributedTo": "verified",
        "odrl:hasPolicy": "policy",
        "okf:policies": "policies",
        "okf:nature": "nature",
        "okf:status": "status",
        "okf:staleAfter": "stale_after",
        "okf:dimensions": "dimensions",
        "okf:semanticFields": "semantic_fields",
        "dct:spatial": "spatial",
        "dct:temporal": "temporal",
        "dqv:hasQualityMeasurement": "quality",
        "okf:signatures": "signatures",
        "_extras": "_extras",
        "okf:customFields": "custom_fields",
    }
    for src_k, tgt_k in reverse_map.items():
        if raw.get(src_k) is not None:
            mf[tgt_k] = copy.deepcopy(raw[src_k])
    if "contracts" not in mf:
        for legacy_k in ("dcterms:conformsTo", "dcat:conformsTo"):
            if raw.get(legacy_k) is not None:
                mf["contracts"] = copy.deepcopy(raw[legacy_k])
                break

    lineage: Dict[str, Any] = {}
    if raw.get("owl:versionInfo"):
        lineage["version"] = raw["owl:versionInfo"]
    if raw.get("prov:wasGeneratedBy"):
        lineage["transformations"] = copy.deepcopy(raw["prov:wasGeneratedBy"])
    elif raw.get("prov:wasGeneratedByActivity"):
        lineage["transformations"] = copy.deepcopy(raw["prov:wasGeneratedByActivity"])
    if raw.get("dct:modified"):
        lineage["updated_at"] = raw["dct:modified"]
    if lineage:
        mf["lineage"] = lineage

    for k, v in raw.items():
        if k not in known_dcat:
            _ensure_extras_ns(mf, "dcat")[k] = copy.deepcopy(v)

    resources: List[Dict[str, Any]] = []
    for idx, dist in enumerate(raw.get("dcat:distribution") or []):
        if not isinstance(dist, dict):
            continue
        r_obj: Dict[str, Any] = {
            "name": _first_non_empty(dist.get("dcterms:title"), dist.get("dct:title"), f"dist_{idx}"),
            "path": _first_non_empty(dist.get("dcat:accessURL")),
            "format": _first_non_empty(dist.get("dct:format")),
        }
        if dist.get("dcterms:description"):
            r_obj["description"] = dist["dcterms:description"]
        if dist.get("dcat:byteSize"):
            r_obj["bytes_count"] = dist["dcat:byteSize"]
        if dist.get("spdx:checksum"):
            r_obj["hash_sha256"] = dist["spdx:checksum"]
        resources.append(r_obj)

    return {
        "id": _slugify(_first_non_empty(raw.get("@id"), title)),
        "manifest": mf,
        "description": desc,
        "resources": resources,
    }


def _from_stac_json(raw_text: str) -> Dict[str, Any]:
    raw = json.loads(raw_text)
    if not isinstance(raw, dict):
        raise ValueError("STAC JSON must be an object")
    props = raw.get("properties") if isinstance(raw.get("properties"), dict) else {}
    ds_id = _first_non_empty(raw.get("id"))
    title = _first_non_empty(raw.get("title"), props.get("title"), ds_id)
    desc = _first_non_empty(raw.get("description"), props.get("description"))
    lic = _first_non_empty(raw.get("license"), props.get("license"))

    mf: Dict[str, Any] = {"type": "dcat:Dataset", "nature": "geospatial", "title": title}
    if desc:
        mf["description"] = desc
    if lic:
        mf["license"] = lic
    if isinstance(raw.get("bbox"), list) and len(raw["bbox"]) >= 4:
        mf["spatial"] = {"bbox": [float(x) for x in raw["bbox"]]}
    dt = _first_non_empty(props.get("datetime"), props.get("start_datetime"))
    if dt:
        mf["temporal"] = {"start": dt, "end": _first_non_empty(props.get("end_datetime"), dt)}

    stac_props = {
        k: copy.deepcopy(v)
        for k, v in props.items()
        if k not in ("title", "description", "license", "datetime", "start_datetime", "end_datetime")
    }
    if stac_props:
        _ensure_extras_ns(mf, "stac")["properties"] = stac_props

    for k, v in raw.items():
        if k not in ("id", "title", "description", "license", "bbox", "properties", "assets"):
            _ensure_extras_ns(mf, "stac")[k] = copy.deepcopy(v)

    resources: List[Dict[str, Any]] = []
    if isinstance(raw.get("assets"), dict):
        for asset_key, val in raw["assets"].items():
            if not isinstance(val, dict):
                continue
            r_obj: Dict[str, Any] = {
                "name": str(asset_key),
                "path": _first_non_empty(val.get("href")),
                "format": _first_non_empty(val.get("type")),
            }
            if val.get("title") or val.get("description"):
                r_obj["description"] = _first_non_empty(val.get("title"), val.get("description"))
            resources.append(r_obj)

    return {
        "id": ds_id or _slugify(title),
        "manifest": mf,
        "description": desc,
        "resources": resources,
    }


def _to_stac_json(dp: Dict[str, Any]) -> str:
    mf = dp.get("manifest") or {}
    out: Dict[str, Any] = {
        "stac_version": "1.0.0",
        "type": "Feature",
        "id": _first_non_empty(dp.get("id"), _slugify(str(mf.get("title") or ""))),
    }
    props: Dict[str, Any] = {"title": mf.get("title", "")}
    desc = _first_non_empty(dp.get("description"), mf.get("description"))
    if desc:
        props["description"] = desc
    if mf.get("license"):
        props["license"] = mf["license"]
    temporal = mf.get("temporal") or {}
    props["datetime"] = temporal.get("start") if isinstance(temporal, dict) and temporal.get("start") else None

    spatial = mf.get("spatial") or {}
    if isinstance(spatial, dict) and isinstance(spatial.get("bbox"), list) and len(spatial["bbox"]) >= 4:
        out["bbox"] = spatial["bbox"]

    stac_ns = (mf.get("_extras") or {}).get("stac")
    if isinstance(stac_ns, dict):
        for k, v in stac_ns.items():
            if k == "properties" and isinstance(v, dict):
                props.update(copy.deepcopy(v))
            else:
                out[k] = copy.deepcopy(v)

    other_extras = {
        ns: copy.deepcopy(kv)
        for ns, kv in (mf.get("_extras") or {}).items()
        if ns != "stac" and isinstance(kv, dict) and kv
    }
    if other_extras:
        out["_extras"] = other_extras
    out["properties"] = props

    assets: Dict[str, Any] = {}
    for r in dp.get("resources") or []:
        if not isinstance(r, dict):
            continue
        asset: Dict[str, Any] = {"href": r.get("path", "")}
        if r.get("format"):
            asset["type"] = r["format"]
        if r.get("description"):
            asset["description"] = r["description"]
        assets[str(r.get("name") or "asset")] = asset
    out["assets"] = assets
    return json.dumps(out, indent=2, ensure_ascii=False)


def _from_schema_org_json(raw_text: str) -> Dict[str, Any]:
    raw = json.loads(raw_text)
    if not isinstance(raw, dict):
        raise ValueError("Schema.org JSON-LD must be an object")
    title = _first_non_empty(raw.get("name"), raw.get("headline"), raw.get("@id"))
    desc = _first_non_empty(raw.get("description"))
    lic = _first_non_empty(raw.get("license"))
    mf: Dict[str, Any] = {"type": "dcat:Dataset", "title": title}
    if desc:
        mf["description"] = desc
    if raw.get("@id") or raw.get("url"):
        mf["resource"] = _first_non_empty(raw.get("@id"), raw.get("url"))
    if lic:
        mf["license"] = lic
    if isinstance(raw.get("keywords"), list):
        mf["tags"] = [str(k) for k in raw["keywords"] if str(k).strip()]
    elif isinstance(raw.get("keywords"), str) and raw["keywords"].strip():
        mf["tags"] = [p.strip() for p in raw["keywords"].split(",") if p.strip()]

    known = {"@context", "@type", "@id", "url", "name", "headline", "description", "license", "keywords", "distribution", "_extras"}
    for k, v in raw.items():
        if k not in known:
            _ensure_extras_ns(mf, "schema_org")[k] = copy.deepcopy(v)
    if isinstance(raw.get("_extras"), dict):
        for ns, kv in raw["_extras"].items():
            if isinstance(kv, dict) and kv:
                _ensure_extras_ns(mf, str(ns)).update(copy.deepcopy(kv))

    resources: List[Dict[str, Any]] = []
    for idx, dm_obj in enumerate(raw.get("distribution") or []):
        if not isinstance(dm_obj, dict):
            continue
        resources.append({
            "name": _first_non_empty(dm_obj.get("name"), f"dist_{idx}"),
            "path": _first_non_empty(dm_obj.get("contentUrl"), dm_obj.get("url")),
            "format": _first_non_empty(dm_obj.get("encodingFormat")),
            "description": _first_non_empty(dm_obj.get("description")),
        })

    return {
        "id": _slugify(_first_non_empty(raw.get("@id"), title)),
        "manifest": mf,
        "description": desc,
        "resources": resources,
    }


def _to_schema_org_json(dp: Dict[str, Any]) -> str:
    mf = dp.get("manifest") or {}
    out: Dict[str, Any] = {
        "@context": "https://schema.org/",
        "@type": "Dataset",
        "name": mf.get("title", ""),
    }
    id_val = _first_non_empty(mf.get("resource"), dp.get("id"))
    if id_val:
        out["@id"] = id_val
    desc = _first_non_empty(dp.get("description"), mf.get("description"))
    if desc:
        out["description"] = desc
    if mf.get("license"):
        out["license"] = mf["license"]
    if mf.get("tags"):
        out["keywords"] = list(mf["tags"])

    schema_ns = (mf.get("_extras") or {}).get("schema_org")
    if isinstance(schema_ns, dict):
        for k, v in schema_ns.items():
            out[k] = copy.deepcopy(v)
    other_extras = {
        ns: copy.deepcopy(kv)
        for ns, kv in (mf.get("_extras") or {}).items()
        if ns != "schema_org" and isinstance(kv, dict) and kv
    }
    if other_extras:
        out["_extras"] = other_extras

    if dp.get("resources"):
        dists: List[Dict[str, Any]] = []
        for r in dp["resources"]:
            if not isinstance(r, dict):
                continue
            d: Dict[str, Any] = {
                "@type": "DataDownload",
                "name": r.get("name", ""),
                "contentUrl": r.get("path", ""),
            }
            if r.get("format"):
                d["encodingFormat"] = r["format"]
            dists.append(d)
        out["distribution"] = dists
    return json.dumps(out, indent=2, ensure_ascii=False)


def import_manifest(raw_text: str, source_format: str = "auto", fallback_id: str = "dataset") -> Dict[str, Any]:
    """Parse an external or OKF manifest into a canonical DataProduct dictionary.

    Args:
        raw_text: Raw manifest content.
        source_format: Input standard (``auto``, ``okf``, ``dcat``, ``ckan``,
            ``datapackage``, ``stac``, ``schema-org``).
        fallback_id: Default dataset slug when not present in content.

    Returns:
        Canonical DataProduct dict preserving ``_extras.<ns>`` and ``custom_fields``.

    Raises:
        ValueError: When ``source_format`` is unsupported or input cannot be parsed.

    References:
        OKF/ODKF v0.3 §16.2.6, §16.4 (FormatTranslatorPort).
    """
    src = (source_format or "auto").strip().lower()
    if src == "auto":
        src = detect_manifest_format(raw_text)
    norm_src = _FORMAT_ALIASES.get(src)
    if norm_src is None:
        raise ValueError(f"unsupported source format '{source_format}'")

    if norm_src == "okf":
        return _parse_okf_markdown(raw_text, fallback_id)
    if norm_src == "dcat":
        return _from_dcat_json(raw_text)
    if norm_src == "ckan" or norm_src == "ckan-action":
        return _from_datapackage_like(raw_text, "ckan")
    if norm_src == "datapackage":
        return _from_datapackage_like(raw_text, "frictionless")
    if norm_src == "stac":
        return _from_stac_json(raw_text)
    if norm_src == "schema-org":
        return _from_schema_org_json(raw_text)
    raise ValueError(f"unsupported source format '{source_format}'")


def export_manifest(dp: Dict[str, Any], target_format: str = "dcat") -> str:
    """Serialize a canonical DataProduct dictionary into a target metadata standard.

    Args:
        dp: Canonical DataProduct dictionary.
        target_format: Output format (``okf``, ``dcat``, ``ckan``, ``ckan-action``,
            ``datapackage``, ``stac``, ``schema-org``).

    Returns:
        Formatted JSON or OKF Markdown string preserving ``_extras.<ns>`` and custom keys.

    Raises:
        ValueError: When ``target_format`` is unsupported.

    References:
        OKF/ODKF v0.3 §16.2.6, §16.4 (Bijective W3C + _extras translation).
    """
    tgt = (target_format or "dcat").strip().lower()
    norm_tgt = _FORMAT_ALIASES.get(tgt)
    if norm_tgt is None:
        raise ValueError(f"unsupported target format '{target_format}'")

    if norm_tgt == "okf":
        return _to_okf_markdown(dp)
    if norm_tgt == "dcat":
        return _to_dcat_json(dp)
    if norm_tgt == "ckan":
        return _to_datapackage_like(dp, "ckan")
    if norm_tgt == "ckan-action":
        return _to_ckan_action_json(dp)
    if norm_tgt == "datapackage":
        return _to_datapackage_like(dp, "frictionless")
    if norm_tgt == "stac":
        return _to_stac_json(dp)
    if norm_tgt == "schema-org":
        return _to_schema_org_json(dp)
    raise ValueError(f"unsupported target format '{target_format}'")


def translate_manifest_pure(
    raw_text: str,
    source_format: str = "auto",
    target_format: str = "dcat",
    fallback_id: str = "dataset",
) -> str:
    """Translate raw manifest text losslessly across standards using pure Python.

    Args:
        raw_text: Input manifest text.
        source_format: Source standard or ``auto``.
        target_format: Target standard.
        fallback_id: Fallback dataset slug if omitted by source.

    Returns:
        Serialized manifest string in ``target_format``.

    References:
        OKF/ODKF v0.3 §16.2.6, §16.4.
    """
    dp = import_manifest(raw_text, source_format=source_format, fallback_id=fallback_id)
    return export_manifest(dp, target_format=target_format)
