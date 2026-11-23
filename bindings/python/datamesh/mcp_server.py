from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional

import datamesh as dm
from datamesh.adapters.engine.sql_utils import read_expression
from datamesh.domain.w3c import is_path_within_root
from datamesh.net import is_forbidden_local_ref, validate_proxy_url
from datamesh.usecases.resolve_dataproduct import _hydrate_external_cli_contract, strip_ojs_blocks

try:
    import yaml
except ImportError:
    yaml = None

SERVER_NAME = "datamesh-mcp-server"
SERVER_VERSION = "0.4.1"

TOOLS = [
    {
        "name": "datamesh_discover_catalogs",
        "description": "Discovers and lists sovereign open data products across configured federated catalogs or a specified llms.txt URL.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "catalog_url": {
                    "type": "string",
                    "description": "Optional catalog URL. If omitted, discovers across all configured sovereign catalogs."
                }
            }
        }
    },
    {
        "name": "datamesh_search_catalog",
        "description": "Searches data products across sovereign catalogs by keyword (accent-insensitive, multi-token) matching title, description, domain, URI, or resources.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "keyword": {
                    "type": "string",
                    "description": "Search keyword (e.g. 'elecciones', 'creditos', 'aire')."
                },
                "catalog_url": {
                    "type": "string",
                    "description": "Optional catalog URL to scope search to."
                }
            },
            "required": ["keyword"]
        }
    },
    {
        "name": "datamesh_resolve_context",
        "description": "Synthesizes a 4-part Semantic Context Map in Markdown for a domain query or concept: (1) SKOS/OWL Concepts, (2) Static Datasets & SQL Triads, (3) OpenAPI Services & OWL-CLI Tools, and (4) Cross-Dataset Semantic Join suggestions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Concept, entity, or analytical topic to resolve across the Knowledge Graph (e.g. 'municipio', 'reservas', 'creditos', 'calidad del aire')."
                },
                "catalog_url": {
                    "type": "string",
                    "description": "Optional catalog URL to scope discovery."
                }
            },
            "required": ["query"]
        }
    },
    {
        "name": "datamesh_get_dataproduct",
        "description": "Resolves an OKF v0.3 Data Product manifest and synthesized Markdown contract table (columns, types, SKOS concepts, OpenAPI endpoints, OWL-CLI tools, and SQL triads) from a node URI, URL, or slug.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {
                    "type": "string",
                    "description": "Data product node URI, slug (e.g. 'bcb-semanal'), or HTTP URL."
                },
                "include_code_blocks": {
                    "type": "boolean",
                    "description": "Optional: set to true to keep raw Observable JS (```ojs) blocks in description (default: false)."
                }
            },
            "required": ["uri"]
        }
    },
    {
        "name": "datamesh_query_resource",
        "description": "Queries a tabular CSV/TSV data product resource with column equality filters and row limits.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "resource_uri": {
                    "type": "string",
                    "description": "Direct HTTP URL or local file path to the tabular CSV/TSV file."
                },
                "filters": {
                    "type": "object",
                    "description": "Key-value map of column names and filter values (e.g. {'departamento': 'La Paz'}).",
                    "additionalProperties": {"type": "string"}
                },
                "limit": {
                    "type": "integer",
                    "description": "Maximum number of rows to return."
                }
            },
            "required": ["resource_uri"]
        }
    },
    {
        "name": "datamesh_sql_query",
        "description": "Executes full ANSI/DuckDB SQL queries with canonical triad table names 'catalogo:dataset:resource' (e.g. SELECT departamento, SUM(votos_validos) as total FROM \"bolivia:elecciones:votos\" GROUP BY departamento). Seamlessly unifies heterogeneous formats (Parquet, CSV, TSV, JSON) in memory.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql_query": {
                    "type": "string",
                    "description": "Full ANSI SQL query referencing tables as 'catalogo:dataset:resource'."
                },
                "sql": {
                    "type": "string",
                    "description": "Alternative alias for sql_query."
                }
            },
            "required": ["sql_query"]
        }
    },
    {
        "name": "query_sql",
        "description": "Alias for datamesh_sql_query. Executes DuckDB SQL queries over datasets.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "sql": {
                    "type": "string",
                    "description": "Full ANSI SQL query referencing dataset tables."
                },
                "sql_query": {
                    "type": "string",
                    "description": "Full ANSI SQL query."
                }
            },
            "required": ["sql"]
        }
    },
    {
        "name": "read_resource",
        "description": "Fetches a remote or cached dataset resource bypassing browser CORS restrictions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {
                    "type": "string",
                    "description": "Resource URI or HTTP URL."
                }
            },
            "required": ["uri"]
        }
    },
    {
        "name": "datamesh_discover_endpoint",
        "description": "Discovers catalog capabilities and authentication requirements via /.well-known/okf.json (or legacy /.well-known/datamesh.json) and active probing (CKAN and OKF/llms.txt).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "Target catalog URL or domain (e.g. 'https://datos.gob.bo' or 'https://datosbolivia.github.io')."
                }
            },
            "required": ["url"]
        }
    },
    {
        "name": "datamesh_get_lineage",
        "description": "Inspects dataset provenance, upstream dependencies, and downstream derived datasets in the lineage DAG graph.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "dataset_id": {
                    "type": "string",
                    "description": "Dataset identifier, triad, or file path to inspect (optional; if omitted, returns the whole catalog DAG)."
                },
                "catalog_url": {
                    "type": "string",
                    "description": "Optional catalog URL to scope lineage discovery."
                }
            }
        }
    },
    {
        "name": "datamesh_handshake",
        "description": "Performs identity handshake using OpenSSH GitHub DID (did:github:<user>) or Ed25519 digital signature, returning effective policy permissions and constraints (aggregate-only, hidden columns, hashed columns, row filters).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "did": {
                    "type": "string",
                    "description": "DID identity URI (e.g. 'did:github:username')."
                },
                "public_key": {
                    "type": "string",
                    "description": "OpenSSH public key string (e.g. 'ssh-ed25519 AAAAC3... user@host') or 64-char hex key."
                },
                "challenge": {
                    "type": "string",
                    "description": "Challenge string signed by the private key."
                },
                "signature": {
                    "type": "string",
                    "description": "Ed25519 digital signature of challenge in hex format."
                },
                "dataset_policy": {
                    "type": "string",
                    "description": "Optional policy name (e.g. 'zero_microdata') or JSON GranularPolicy to evaluate."
                }
            }
        }
    },
    {
        "name": "datamesh_read_concept_body",
        "description": "Reads the Markdown body, synthesized contract table, and operational documentation of an OKF concept or dataset node (excluding frontmatter and OJS code blocks by default).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "uri": {
                    "type": "string",
                    "description": "Concept/dataset slug (e.g. 'bcb-semanal'), relative path ('air_quality/concepts/air_quality_index.md'), or URL to resolve."
                },
                "include_code_blocks": {
                    "type": "boolean",
                    "description": "Optional: set to true to include raw ```ojs visualization blocks (default: false)."
                }
            },
            "required": ["uri"]
        }
    },
    {
        "name": "datamesh_get_knowledge_graph",
        "description": "Extracts the Unified Semantic Knowledge Graph v2 (nodes: dataset, resource, service, cli_tool, concept; edges: HAS_RESOURCE, MEASURES_CONCEPT, ACCEPTS_CONCEPT, RETURNS_CONCEPT, DERIVED_FROM, SKOS_MATCH) across a sovereign catalog or local workspace.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "catalog_url": {
                    "type": "string",
                    "description": "Optional catalog URL or local bundle directory. If omitted, traverses the configured catalogs and local workspace bundles."
                }
            }
        }
    },
    {
        "name": "okf_translate_manifest",
        "description": "Bijectively translates a dataset manifest between OKF W3C JSON-LD + _extras and DCAT, CKAN, DataPackage, STAC, or Schema.org formats.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "content": {
                    "type": "string",
                    "description": "Raw UTF-8 manifest content in YAML, Markdown frontmatter, or JSON format."
                },
                "target_format": {
                    "type": "string",
                    "description": "Target format: okf, dcat, ckan, datapackage, stac, schema-org."
                },
                "source_format": {
                    "type": "string",
                    "description": "Optional source format or auto (default: auto)."
                }
            },
            "required": ["content", "target_format"]
        }
    },
    {
        "name": "okf_execute_contract",
        "description": "Executes a governed multimodal contract (okf-cli, owl-cli, openapi, http, sparql) associated with a sovereign dataset under W3C ODRL 2.2 / DPV policy.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {
                    "type": "string",
                    "description": "Sovereign dataset triad (org:domain:slug) or http(s) bundle URL hosting the contract."
                },
                "contract_name": {
                    "type": "string",
                    "description": "Optional contract name; defaults to the first declared contract."
                },
                "params": {
                    "type": "object",
                    "description": "Optional key-value input parameters passed to the contract."
                }
            },
            "required": ["target"]
        }
    }
]

GUARDRAILS_INSTRUCTIONS = (
    "DataMesh Sovereign Agent Guardrails:\n"
    "1. STRICT GROUNDEDNESS: You must answer questions using exclusively the data returned by datamesh tools. "
    "Never invent, guess, or extrapolate figures, dates, column names, or table rows.\n"
    "2. MANDATORY CITATION: Always cite the canonical triad 'catalogo:dataset:resource' (e.g. 'air_quality:Compilación de datos de calidad del aire de Bolivia').\n"
    "3. NULL TRANSPARENCY: If a query returns 0 rows or null values, explicitly tell the user that no matching records exist. Do NOT generate mock or speculative answers.\n"
    "4. SCHEMA VERIFICATION: Before complex SQL, verify column names using datamesh_get_dataproduct or LIMIT 1 queries.\n"
    "5. FACT VS HYPOTHESIS: Clearly separate verified database rows from external hypotheses or interpretations."
)

PROMPTS = [
    {
        "name": "grounded_sql_analysis",
        "description": "Formulates and executes a verified, non-hallucinated SQL analysis against sovereign datasets with strict provenance citations.",
        "arguments": [
            {
                "name": "user_question",
                "description": "Natural language analytical question about sovereign datasets.",
                "required": True
            }
        ]
    },
    {
        "name": "dataset_provenance_audit",
        "description": "Inspects dataset schemas, contracts, dimensions, and null ratios ensuring complete factual grounding.",
        "arguments": [
            {
                "name": "dataset_uri",
                "description": "Dataset node URI or table triad to audit.",
                "required": True
            }
        ]
    }
]


def _extract_slug_from_uri(uri: str, fallback: str = "") -> str:
    clean = (uri or "").strip().rstrip("/")
    if clean.endswith("/index.md"):
        clean = clean[:-9]
    if "/" in clean:
        slug = clean.rsplit("/", 1)[-1]
        if slug:
            return slug.removesuffix(".md")
    return clean.removesuffix(".md") or re.sub(r"[^a-z0-9_\-]+", "_", fallback.lower()).strip("_")


def build_knowledge_graph_v2(catalog_url: Optional[str] = None) -> Dict[str, Any]:
    """Builds the Unified Semantic Knowledge Graph v2 across catalog entries and local bundles."""
    try:
        catalog = dm.discover(catalog_url)
    except Exception:
        catalog = {"entries": []}
    nodes_by_id: Dict[str, Dict[str, Any]] = {}
    dataset_node_id_by_slug: Dict[str, str] = {}
    edges: List[Dict[str, Any]] = []
    seen_edges: set[tuple[str, str, str]] = set()
    link_pattern = re.compile(r"\[([^\]]+)\]\(([^)\s]+)\)")

    def _add_node(node_id: str, title: str, node_type: str, **extra: Any) -> None:
        if not node_id:
            return
        if node_id not in nodes_by_id:
            node = {"id": node_id, "title": title or node_id, "type": node_type}
            node.update({k: v for k, v in extra.items() if v is not None and v != ""})
            nodes_by_id[node_id] = node
        else:
            for k, v in extra.items():
                if v and not nodes_by_id[node_id].get(k):
                    nodes_by_id[node_id][k] = v

    def _add_edge(source: str, target: str, edge_type: str, label: str = "") -> None:
        if not source or not target:
            return
        key = (source, target, edge_type)
        if key not in seen_edges:
            seen_edges.add(key)
            edge: Dict[str, Any] = {"source": source, "target": target, "type": edge_type, "relation": edge_type}
            if label:
                edge["label"] = label
            edges.append(edge)

    candidate_bundle_dirs: List[Path] = []
    seen_bundle_dirs: set[Path] = set()

    def _register_bundle_dir(p: Path) -> None:
        try:
            resolved = p.resolve()
        except Exception:
            resolved = p
        if resolved not in seen_bundle_dirs and p.is_dir() and (p / "index.md").exists():
            seen_bundle_dirs.add(resolved)
            candidate_bundle_dirs.append(p)

    entries = catalog.get("entries", [])
    for entry in entries:
        node_id = entry.get("resolved_url") or entry.get("uri") or entry.get("title", "")
        title = entry.get("title", "")
        raw_desc = entry.get("description", "")
        domain_name = entry.get("domain", "")
        slug = _extract_slug_from_uri(entry.get("uri") or node_id, title)

        if slug and slug not in dataset_node_id_by_slug:
            dataset_node_id_by_slug[slug] = node_id

        _add_node(
            node_id,
            title=title,
            node_type="dataset",
            slug=slug,
            domain=domain_name,
            description=raw_desc,
            catalog_source=entry.get("catalog_source", ""),
        )

        # Check if resolved_url points to a local bundle on disk
        for cand_str in (entry.get("resolved_url"), entry.get("uri")):
            if not cand_str or str(cand_str).startswith(("http://", "https://")):
                continue
            local_s = str(cand_str).removeprefix("file://")
            p_cand = Path(local_s)
            if p_cand.exists():
                if p_cand.is_file() and p_cand.name == "index.md":
                    _register_bundle_dir(p_cand.parent)
                elif p_cand.is_dir():
                    _register_bundle_dir(p_cand)

        # Register declared resources in llms.txt entry
        for res_name in entry.get("resources") or []:
            triad = f"{slug}:{res_name}"
            _add_node(triad, title=res_name, node_type="resource", triad=triad, dataset=slug)
            _add_edge(node_id, triad, "HAS_RESOURCE", label="has_resource")

        # Extract markdown links from description
        for match in link_pattern.finditer(raw_desc):
            anchor_text, target = match.groups()
            target_type = "concept" if ("concept" in target or "wikidata.org" in target or target.startswith("wd:")) else "entity"
            _add_node(target, title=anchor_text, node_type=target_type)
            _add_edge(node_id, target, "MEASURES_CONCEPT" if target_type == "concept" else "REFERENCES", label=anchor_text)

    # Discover local roots from CWD and from catalog_url / source_url if local
    local_roots = [Path("knowledge/nodes"), Path("bundles"), Path("examples/bundles")]
    for cat_src in (catalog_url, catalog.get("source_url")):
        if cat_src and not str(cat_src).startswith(("http://", "https://")):
            clean_src = Path(str(cat_src).removeprefix("file://"))
            if clean_src.exists():
                base_p = clean_src.parent if clean_src.is_file() else clean_src
                _register_bundle_dir(base_p)
                local_roots.extend([base_p, base_p / "bundles", base_p / "nodes", base_p / "knowledge" / "nodes"])

    for root in local_roots:
        if not root.exists() or not root.is_dir():
            continue
        _register_bundle_dir(root)
        try:
            for child in sorted(root.iterdir()):
                if child.is_dir():
                    _register_bundle_dir(child)
        except Exception:
            pass

    for child in candidate_bundle_dirs:
        try:
            dp = dm.get(str(child))
        except Exception:
            continue
        if not isinstance(dp, dict):
            continue
        manifest = dp.get("manifest") or {}
        slug = child.name
        ds_id = dataset_node_id_by_slug.get(slug) or dp.get("id") or str(child)
        dataset_node_id_by_slug[slug] = ds_id
        ds_type = str(manifest.get("type") or "dataset").lower()
        _add_node(ds_id, title=manifest.get("title") or slug, node_type=ds_type, slug=slug)

        # Lineage edges
        lineage_spec = manifest.get("lineage") or {}
        sources_list = lineage_spec.get("sources") or manifest.get("sources") or []
        for src in sources_list:
            src_id = src.get("id") if isinstance(src, dict) else str(src)
            if src_id:
                _add_edge(ds_id, src_id, "DERIVED_FROM", label="derived_from")

        # Resources & semantic columns
        for res in dp.get("resources") or []:
            if not isinstance(res, dict):
                continue
            r_name = str(res.get("name") or "resource")
            triad = f"{slug}:{r_name}"
            _add_node(triad, title=r_name, node_type="resource", triad=triad, format=res.get("format", ""), dataset=slug)
            _add_edge(ds_id, triad, "HAS_RESOURCE", label="has_resource")
            for f in res.get("fields") or []:
                if isinstance(f, dict):
                    c_ref = str(
                        f.get("concept_id")
                        or f.get("concept")
                        or f.get("rdf_type")
                        or f.get("rdfType")
                        or f.get("concept_ref")
                        or ""
                    ).strip()
                    if c_ref:
                        _add_node(c_ref, title=f.get("title") or f.get("name") or c_ref, node_type="concept")
                        _add_edge(triad, c_ref, "MEASURES_CONCEPT", label=str(f.get("name", "")))

        # Contracts: OpenAPI services & OWL-CLI tools
        for c in manifest.get("contracts") or []:
            if not isinstance(c, dict):
                continue
            c_copy = dict(c)
            c_type = str(c_copy.get("type") or "").lower()
            ref_p = str(c_copy.get("path") or c_copy.get("ref") or "").strip()
            if (c_type in ("owl-cli", "okf-cli") or "owl-cli" in ref_p.lower() or "okf-cli" in ref_p.lower()) and ref_p and not c_copy.get("binary"):
                ext_file = (child / ref_p).resolve()
                if is_path_within_root(child, ext_file) and ext_file.exists():
                    try:
                        _hydrate_external_cli_contract(c_copy, ext_file.read_text(encoding="utf-8"))
                    except Exception:
                        pass

            if c_type in ("owl-cli", "okf-cli") or c_copy.get("binary"):
                cmd = f"{c_copy.get('binary', '')} {c_copy.get('subcommand', '')}".strip() or "cli-tool"
                cli_id = f"cli:{slug}:{cmd}"
                _add_node(cli_id, title=cmd, node_type="cli_tool", binary=c_copy.get("binary", ""), slug=slug)
                _add_edge(ds_id, cli_id, "PROVIDES_TOOL", label=c_type or "owl-cli")
                for inp in c_copy.get("inputs") or c_copy.get("arguments") or []:
                    if isinstance(inp, dict) and inp.get("concept"):
                        c_ref = str(inp["concept"]).strip()
                        _add_node(c_ref, title=c_ref, node_type="concept")
                        _add_edge(cli_id, c_ref, "ACCEPTS_CONCEPT", label=str(inp.get("flag") or inp.get("name", "")))
                outputs = c_copy.get("outputs") or c_copy.get("output")
                if isinstance(outputs, dict) and outputs.get("concept"):
                    c_ref = str(outputs["concept"]).strip()
                    _add_node(c_ref, title=c_ref, node_type="concept")
                    _add_edge(cli_id, c_ref, "RETURNS_CONCEPT", label=str(outputs.get("format", "stdout")))
            elif c_type == "openapi" or "openapi." in ref_p.lower() or "swagger." in ref_p.lower():
                svc_id = f"service:{slug}:{ref_p or 'openapi'}"
                svc_title = f"OpenAPI Service ({slug})"
                oa_doc = None
                if ref_p and yaml is not None:
                    oa_file = (child / ref_p).resolve()
                    if is_path_within_root(child, oa_file) and oa_file.exists():
                        try:
                            oa_doc = yaml.safe_load(oa_file.read_text(encoding="utf-8"))
                        except Exception:
                            oa_doc = None
                if isinstance(oa_doc, dict):
                    info_title = str((oa_doc.get("info") or {}).get("title") or "").strip()
                    if info_title:
                        svc_title = info_title
                _add_node(svc_id, title=svc_title, node_type="service", slug=slug)
                _add_edge(ds_id, svc_id, "PROVIDES_SERVICE", label="openapi")

                if isinstance(oa_doc, dict):
                    for path_str, methods in (oa_doc.get("paths") or {}).items():
                        if not isinstance(methods, dict):
                            continue
                        for method_name, op in methods.items():
                            if not isinstance(op, dict):
                                continue
                            for param in op.get("parameters") or []:
                                if not isinstance(param, dict):
                                    continue
                                p_schema = param.get("schema") or {}
                                p_concept = str(param.get("x-okf-concept") or p_schema.get("x-okf-concept") or "").strip()
                                if p_concept:
                                    _add_node(p_concept, title=p_concept, node_type="concept")
                                    _add_edge(svc_id, p_concept, "ACCEPTS_CONCEPT", label=str(param.get("name") or path_str))
                            for status_code, resp in (op.get("responses") or {}).items():
                                if not isinstance(resp, dict):
                                    continue
                                r_concept = str(resp.get("x-okf-concept") or "").strip()
                                if r_concept:
                                    _add_node(r_concept, title=r_concept, node_type="concept")
                                    _add_edge(svc_id, r_concept, "RETURNS_CONCEPT", label=f"HTTP {status_code}")
                                for media in (resp.get("content") or {}).values():
                                    if not isinstance(media, dict):
                                        continue
                                    m_schema = media.get("schema") or {}
                                    for sc_cand in (
                                        m_schema.get("x-okf-concept"),
                                        (m_schema.get("items") or {}).get("x-okf-concept"),
                                    ):
                                        if sc_cand:
                                            sc_str = str(sc_cand).strip()
                                            _add_node(sc_str, title=sc_str, node_type="concept")
                                            _add_edge(svc_id, sc_str, "RETURNS_CONCEPT", label=f"HTTP {status_code}")
                                    props = m_schema.get("properties") or (m_schema.get("items") or {}).get("properties") or {}
                                    for prop_name, prop_obj in props.items():
                                        if isinstance(prop_obj, dict) and prop_obj.get("x-okf-concept"):
                                            pc_str = str(prop_obj["x-okf-concept"]).strip()
                                            _add_node(pc_str, title=pc_str, node_type="concept")
                                            _add_edge(svc_id, pc_str, "RETURNS_CONCEPT", label=str(prop_name))

        # SKOS / OWL concept anchors on the node itself
        for skos_uri in (manifest.get("skos") or []) + (manifest.get("exact_match") or []):
            if skos_uri:
                _add_node(str(skos_uri), title=str(skos_uri), node_type="concept")
                _add_edge(ds_id, str(skos_uri), "SKOS_MATCH", label="skos:exactMatch")

    nodes_list = list(nodes_by_id.values())
    return {
        "catalog_title": catalog.get("title", "Federated Catalog"),
        "nodes": nodes_list,
        "edges": edges,
        "total_nodes": len(nodes_list),
        "total_edges": len(edges),
    }


def build_semantic_context_map(query: str, catalog_url: Optional[str] = None) -> Dict[str, Any]:
    """Builds a 4-part Semantic Context Map in Markdown for a query across datasets, concepts, services, and CLIs."""
    matches = list(dm.search(query, catalog_url=catalog_url))
    kg = build_knowledge_graph_v2(catalog_url=catalog_url)
    q_norm = dm._normalize_search_text(query)
    q_tokens = q_norm.split()

    def _matches_tokens(text: str) -> bool:
        if not q_tokens:
            return True
        norm = dm._normalize_search_text(text)
        return all(t in norm for t in q_tokens)

    all_nodes: List[Dict[str, Any]] = kg.get("nodes", [])
    all_edges: List[Dict[str, Any]] = kg.get("edges", [])
    node_map: Dict[str, Dict[str, Any]] = {n["id"]: n for n in all_nodes if n.get("id")}

    # 1. Initial lexical matches across graph nodes
    matched_ds_ids: set[str] = set()
    matched_slugs: set[str] = set()
    for m in matches:
        uri = m.get("resolved_url") or m.get("uri") or ""
        slug = _extract_slug_from_uri(uri, m.get("title", ""))
        if uri:
            matched_ds_ids.add(uri)
        if slug:
            matched_slugs.add(slug)

    for n in all_nodes:
        nid = n.get("id", "")
        ntype = n.get("type", "")
        nslug = n.get("slug", "")
        if ntype == "dataset" and (nid in matched_ds_ids or (nslug and nslug in matched_slugs) or _matches_tokens(f"{nid} {n.get('title', '')} {n.get('description', '')}")):
            matched_ds_ids.add(nid)
            if nslug:
                matched_slugs.add(nslug)

    matched_concept_ids: set[str] = {
        n["id"] for n in all_nodes
        if n.get("type") == "concept" and _matches_tokens(f"{n.get('id', '')} {n.get('title', '')}")
    }
    matched_service_ids: set[str] = {
        n["id"] for n in all_nodes
        if n.get("type") == "service" and (_matches_tokens(f"{n.get('id', '')} {n.get('title', '')}") or (n.get("slug") in matched_slugs and bool(n.get("slug"))))
    }
    matched_cli_ids: set[str] = {
        n["id"] for n in all_nodes
        if n.get("type") == "cli_tool" and (_matches_tokens(f"{n.get('id', '')} {n.get('title', '')}") or (n.get("slug") in matched_slugs and bool(n.get("slug"))))
    }

    # 2. Graph edge propagation (2 hops: Dataset <-> Resource/Service/CLI <-> Concept)
    matched_resource_ids: set[str] = set()
    for e in all_edges:
        src, tgt, etype = e.get("source", ""), e.get("target", ""), e.get("type", "")
        if etype == "HAS_RESOURCE" and src in matched_ds_ids:
            matched_resource_ids.add(tgt)
        elif etype == "PROVIDES_SERVICE":
            if src in matched_ds_ids:
                matched_service_ids.add(tgt)
            elif tgt in matched_service_ids:
                matched_ds_ids.add(src)
        elif etype == "PROVIDES_TOOL":
            if src in matched_ds_ids:
                matched_cli_ids.add(tgt)
            elif tgt in matched_cli_ids:
                matched_ds_ids.add(src)

    for e in all_edges:
        src, tgt, etype = e.get("source", ""), e.get("target", ""), e.get("type", "")
        if etype in ("MEASURES_CONCEPT", "SKOS_MATCH") and (src in matched_ds_ids or src in matched_resource_ids):
            matched_concept_ids.add(tgt)
        elif etype in ("ACCEPTS_CONCEPT", "RETURNS_CONCEPT"):
            if src in matched_service_ids or src in matched_cli_ids:
                matched_concept_ids.add(tgt)
            if tgt in matched_concept_ids:
                src_node = node_map.get(src) or {}
                if src_node.get("type") == "service":
                    matched_service_ids.add(src)
                elif src_node.get("type") == "cli_tool":
                    matched_cli_ids.add(src)

    # Propagate back from newly discovered services/CLIs/concepts to parent datasets
    for e in all_edges:
        src, tgt, etype = e.get("source", ""), e.get("target", ""), e.get("type", "")
        if etype == "PROVIDES_SERVICE" and tgt in matched_service_ids:
            matched_ds_ids.add(src)
        elif etype == "PROVIDES_TOOL" and tgt in matched_cli_ids:
            matched_ds_ids.add(src)
        elif etype in ("MEASURES_CONCEPT", "SKOS_MATCH") and tgt in matched_concept_ids:
            src_node = node_map.get(src) or {}
            if src_node.get("type") == "dataset":
                matched_ds_ids.add(src)
            elif src_node.get("type") == "resource" and src_node.get("dataset"):
                matched_slugs.add(src_node["dataset"])

    concept_nodes = [node_map[cid] for cid in matched_concept_ids if cid in node_map and node_map[cid].get("type") == "concept"]
    service_nodes = [node_map[sid] for sid in matched_service_ids if sid in node_map and node_map[sid].get("type") == "service"]
    cli_nodes = [node_map[tid] for tid in matched_cli_ids if tid in node_map and node_map[tid].get("type") == "cli_tool"]

    md_lines = [f"# Mapa de Contexto Semántico: `{query}`", ""]

    # 1. ¿Qué significa? (Conceptos SKOS / OWL)
    md_lines.append("## 1. ¿Qué significa? (Conceptos Semánticos SKOS / OWL)")
    if concept_nodes:
        for cn in concept_nodes[:10]:
            md_lines.append(f"- **`{cn.get('title')}`** (`{cn.get('id')}`)")
    else:
        md_lines.append(f"- Búsqueda léxica/semántica directa sobre el término `{query}`.")
    md_lines.append("")

    # 2. ¿Dónde están los datos estáticos? (Datasets y Tríadas SQL)
    md_lines.append("## 2. ¿Dónde están los datos estáticos? (Datasets y Tríadas SQL)")
    triads_found: List[str] = []
    if matches:
        md_lines.append("| Dataset / Nodo | Dominio | Recursos / Tríadas SQL | Consulta Inicial |")
        md_lines.append("| :--- | :--- | :--- | :--- |")
        for m in matches[:15]:
            title = m.get("title", "")
            uri = m.get("uri") or m.get("resolved_url", "")
            slug = _extract_slug_from_uri(uri, title)
            dom = m.get("domain") or "General"
            recs = m.get("resources") or []
            if recs:
                triad_list = [f"`{slug}:{r}`" for r in recs]
                first_triad = f"{slug}:{recs[0]}"
                triads_found.append(first_triad)
                q_sql = f'`SELECT * FROM "{first_triad}" LIMIT 10`'
                md_lines.append(f"| **{title}** (`{slug}`) | {dom} | {', '.join(triad_list)} | {q_sql} |")
            else:
                md_lines.append(f"| **{title}** (`{slug}`) | {dom} | *(Inspeccionar con `datamesh_get_dataproduct(uri=\"{slug}\")`)* | — |")
    else:
        md_lines.append("- No se encontraron datasets estáticos que coincidan con la consulta.")
    md_lines.append("")

    # 3. ¿Qué Servicios Remotos (OpenAPI) o CLIs Locales (OWL-CLI) operan sobre este concepto?
    md_lines.append("## 3. Servicios Remotos (`OpenAPI`) y Herramientas CLI (`owl-cli`)")
    if service_nodes or cli_nodes:
        for sn in service_nodes:
            md_lines.append(f"- **Servicio OpenAPI**: `{sn.get('title')}` (`{sn.get('id')}`)")
        for cn in cli_nodes:
            md_lines.append(f"- **Herramienta CLI (`owl-cli`)**: `{cn.get('title')}` (`{cn.get('id')}`)")
    else:
        md_lines.append("- Ningún servicio OpenAPI o binario CLI registrado directamente bajo este término en el catálogo activo.")
    md_lines.append("")

    # 4. ¿Cómo cruzar tablas heterogéneas? (Joins Semánticos SQL)
    md_lines.append("## 4. Sugerencia de Cruce Semántico (Cross-Dataset SQL Join)")
    if len(triads_found) >= 2:
        t_a, t_b = triads_found[0], triads_found[1]
        md_lines.append(
            f"Puedes cruzar las tríadas descubiertas en DuckDB usando dimensiones compartidas o `dm.generate_cross_dataset_join_sql(...)`:\n"
            f"```sql\n"
            f"SELECT a.*, b.*\n"
            f'FROM "{t_a}" AS a\n'
            f'JOIN "{t_b}" AS b\n'
            f"  ON a.departamento = b.departamento\n"
            f"LIMIT 20;\n"
            f"```"
        )
    else:
        md_lines.append("- Inspecciona el esquema detallado de cualquier nodo con `datamesh_get_dataproduct` para ver sus columnas y enlaces SKOS.")

    return {
        "query": query,
        "total_datasets": len(matches),
        "datasets": matches,
        "concepts": concept_nodes,
        "services": service_nodes,
        "cli_tools": cli_nodes,
        "context_markdown": "\n".join(md_lines),
    }


# Tracks negotiated host capability 'okf.context_isolation' per MCP session (RFC-0002 §6).
_MCP_SESSIONS: Dict[str, Dict[str, Any]] = {
    "default": {"context_isolation": False},
}


def close_mcp_session(session_id: str) -> bool:
    """Deletes an MCP Streamable HTTP session state."""
    if not session_id or session_id == "default":
        return False
    return _MCP_SESSIONS.pop(session_id, None) is not None


def handle_jsonrpc(request: Dict[str, Any], session_id: Optional[str] = None) -> Optional[Dict[str, Any]]:
    method = request.get("method")
    # JSON-RPC 2.0 strict conformance: Notifications (missing "id", id is None, or notifications/*)
    # MUST NEVER receive a response object.
    if (
        "id" not in request
        or request.get("id") is None
        or (isinstance(method, str) and method.startswith("notifications/"))
        or method == "initialized"
    ):
        return None

    sess_key = str(session_id or "default")
    sess_state = _MCP_SESSIONS.setdefault(sess_key, {"context_isolation": False})

    msg_id = request.get("id")
    params = request.get("params") or {}

    if method == "initialize":
        client_caps = params.get("capabilities") or {}
        exp_caps = client_caps.get("experimental") or {}
        sess_state["context_isolation"] = bool(
            exp_caps.get("okf.context_isolation")
            or (client_caps.get("okf") or {}).get("context_isolation")
        )
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2025-03-26",
                "capabilities": {
                    "tools": {},
                    "prompts": {},
                    "experimental": {
                        "okf": {
                            "rfc_support": ["RFC-0002"],
                            "context_isolation_required_layers": ["L3"],
                            "supports_elicitation": True,
                            "host_context_isolation_negotiated": sess_state["context_isolation"],
                        }
                    },
                },
                "serverInfo": {
                    "name": SERVER_NAME,
                    "version": SERVER_VERSION,
                    "instructions": GUARDRAILS_INSTRUCTIONS
                }
            }
        }

    if method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    if method == "prompts/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "prompts": PROMPTS
            }
        }

    if method == "prompts/get":
        prompt_name = params.get("name")
        args = params.get("arguments", {})
        if prompt_name == "grounded_sql_analysis":
            q = args.get("user_question", "")
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "description": "Strictly grounded SQL query workflow",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": (
                                    f"Analyze the following question: '{q}'.\n"
                                    "STRICT GUARDRAILS:\n"
                                    "1. First call datamesh_search_catalog or datamesh_get_dataproduct to confirm table and column names.\n"
                                    "2. Run datamesh_sql_query with precise SQL.\n"
                                    "3. Base your final response ONLY on the rows returned. Cite the dataset triad. Never hallucinate numbers."
                                )
                            }
                        }
                    ]
                }
            }
        elif prompt_name == "dataset_provenance_audit":
            ds = args.get("dataset_uri", "")
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "description": "Audit dataset conformance and structure",
                    "messages": [
                        {
                            "role": "user",
                            "content": {
                                "type": "text",
                                "text": f"Audit dataset '{ds}' using datamesh_get_dataproduct and datamesh_sql_query. Verify dimensions, column types, row counts, and null presence without assumptions."
                            }
                        }
                    ]
                }
            }
        else:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Prompt not found: {prompt_name}"}
            }

    if method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "tools": TOOLS
            }
        }

    if method == "tools/call":
        tool_name = params.get("name")
        args = params.get("arguments") or {}
        req_meta = params.get("_meta") or {}

        # RFC-0002 §6: External LLM Context Isolation enforcement for L3 payloads
        req_layer = str(args.get("access_layer") or req_meta.get("access_layer") or "").strip().upper()
        if req_layer == "L3":
            host_isolated = bool(
                sess_state.get("context_isolation")
                or req_meta.get("okf_context_isolation")
            )
            if not host_isolated:
                return make_tool_error(
                    msg_id,
                    "CONTEXT_ISOLATION_REQUIRED: L3 responses require host capability 'okf.context_isolation' negotiated during initialize.",
                )

        try:
            if tool_name == "datamesh_discover_catalogs":
                catalog_url = args.get("catalog_url")
                data = dm.discover(catalog_url)
                return make_tool_result(msg_id, data)

            elif tool_name == "datamesh_search_catalog":
                keyword = args.get("keyword", "")
                catalog_url = args.get("catalog_url")
                data = dm.search(keyword, catalog_url)
                return make_tool_result(msg_id, data)

            elif tool_name == "datamesh_resolve_context":
                query = args.get("query") or args.get("keyword") or ""
                catalog_url = args.get("catalog_url")
                data = build_semantic_context_map(query, catalog_url=catalog_url)
                return make_tool_result(msg_id, data)

            elif tool_name == "datamesh_get_dataproduct":
                uri = args.get("uri", "")
                include_code_blocks = bool(args.get("include_code_blocks", False))
                data = dict(dm.get(uri))
                # Remove duplicate raw_content to save agent context window tokens
                data.pop("raw_content", None)
                manifest = data.get("manifest") or {}
                if not data.get("title") and manifest.get("title"):
                    data["title"] = manifest["title"]
                if not include_code_blocks and data.get("description"):
                    data["description"] = strip_ojs_blocks(str(data["description"]))
                return make_tool_result(msg_id, data)

            elif tool_name == "datamesh_query_resource":
                resource_uri = args.get("resource_uri", "")
                if is_forbidden_local_ref(resource_uri):
                    return make_tool_error(
                        msg_id,
                        "Local filesystem paths are not allowed; provide an http(s) URL or a catalog triad.",
                    )
                if resource_uri.startswith(("http://", "https://")):
                    try:
                        validate_proxy_url(resource_uri)
                    except (ValueError, PermissionError) as guard_err:
                        return make_tool_error(msg_id, str(guard_err))
                filters = args.get("filters")
                limit = args.get("limit")
                try:
                    data = dm.query(resource_uri, filters=filters, limit=limit)
                    return make_tool_result(msg_id, data)
                except Exception as q_err:
                    return make_tool_error(msg_id, str(q_err))

            elif tool_name in ("datamesh_sql_query", "query_sql"):
                sql_query = args.get("sql_query") or args.get("sql") or ""
                conformant_req = req_meta.get("okf_conformant_request") or {}
                eff_layer = req_layer or str(conformant_req.get("access_layer") or "L0").strip().upper()
                try:
                    if eff_layer == "L1":
                        return make_tool_error(msg_id, "L1_RAW_SQL_PROHIBITED: Free-text SQL is prohibited on L1")
                    if eff_layer in ("L2", "L3") and not conformant_req.get("grant_id"):
                        from datamesh.domain.layers import build_policy_consent_challenge
                        ch = build_policy_consent_challenge(str(args.get("resource_uri") or ""), eff_layer)
                        err_resp = make_tool_error(msg_id, "POLICY_CONSENT_REQUIRED")
                        err_resp["result"]["_meta"] = {"okf_policy_challenge": ch}
                        return err_resp
                    data = dm.sql(sql_query)
                    out = make_tool_result(msg_id, data)
                    if eff_layer in ("L2", "L3") and conformant_req.get("grant_id"):
                        out["result"]["_meta"] = {"okf_conformant_grant_id": conformant_req.get("grant_id")}
                    return out
                except Exception as sql_err:
                    return make_tool_error(msg_id, str(sql_err))

            elif tool_name in ("read_resource", "datamesh_read_resource"):
                resource_uri = args.get("resource_uri") or args.get("uri") or ""
                limit = args.get("limit")

                if is_forbidden_local_ref(resource_uri):
                    return make_tool_error(
                        msg_id,
                        "Local filesystem paths are not allowed; provide an http(s) URL or a catalog triad.",
                    )
                if resource_uri.startswith(("http://", "https://")):
                    try:
                        validate_proxy_url(resource_uri)
                    except (ValueError, PermissionError) as guard_err:
                        return make_tool_error(msg_id, str(guard_err))

                try:
                    resolved = dm.resolve_resource(resource_uri)
                    if resolved and resolved.local_path and os.path.exists(resolved.local_path):
                        import duckdb
                        local_p = str(resolved.local_path)
                        fmt = (resolved.format or "").lower()

                        if local_p.lower().endswith(".zip") or fmt == "zip":
                            from datamesh.adapters.storage.zip_extractor import extract_zip_tabular_resource
                            target_hint = None
                            if resolved.descriptor:
                                target_hint = resolved.descriptor.resource or resolved.descriptor.raw_reference
                            if not target_hint:
                                target_hint = os.path.basename(resource_uri)
                            extracted_p, z_fmt = extract_zip_tabular_resource(
                                local_p,
                                target_hint=target_hint,
                                preview_limit=int(limit) if limit else 50,
                            )
                            if extracted_p:
                                local_p = extracted_p
                                if z_fmt:
                                    fmt = z_fmt

                        _ = fmt
                        read_clause = read_expression(local_p)

                        limit_clause = f" LIMIT {int(limit)}" if limit else ""
                        conn = duckdb.connect(database=":memory:")
                        try:
                            df = conn.execute(f"SELECT * FROM {read_clause}{limit_clause}").fetchdf()
                        finally:
                            conn.close()
                        cols = list(df.columns)
                        rows = df.astype(str).values.tolist()
                        return make_tool_result(msg_id, {
                            "columns": cols,
                            "rows": rows,
                            "row_count": len(rows),
                            "format": fmt or "tabular",
                        })
                except Exception as res_err:
                    sys.stderr.write(f"[mcp read_resource] Resolver conversion failed: {res_err}\n")

                res = dm.query(resource_uri, limit=limit)
                return make_tool_result(msg_id, res)

            elif tool_name == "datamesh_discover_endpoint":
                url = args.get("url", "")
                disc = dm.discover_endpoint(url)
                if not disc:
                    return make_tool_error(msg_id, f"Could not discover endpoint at {url}")
                return make_tool_result(msg_id, {
                    "schema_version": disc.schema_version,
                    "catalog": {
                        "name": disc.catalog.name,
                        "title": disc.catalog.title,
                        "type": disc.catalog.catalog_type,
                        "catalog_url": disc.catalog.catalog_url,
                        "api_endpoint": disc.catalog.api_endpoint,
                    },
                    "auth": {
                        "type": disc.auth.auth_type,
                        "required": disc.auth.required,
                    },
                    "capabilities": disc.capabilities,
                })

            elif tool_name == "datamesh_harvest_ckan":
                return make_tool_result(msg_id, {
                    "status": "decoupled_service",
                    "message": (
                        "CKAN harvesting is decoupled from core standards into an external service connector. "
                        "Execute 'connectors/ckan/read_ckan.py' from the open-knowledge-format repository "
                        "via 'okf run connectors/ckan/read_ckan.py' or query the CKAN service catalog node directly."
                    ),
                })

            elif tool_name == "datamesh_get_lineage":
                dataset_id = args.get("dataset_id")
                catalog_url = args.get("catalog_url")
                if dataset_id:
                    res = dm.get_lineage(dataset_id, catalog_url=catalog_url)
                    return make_tool_result(msg_id, res)
                else:
                    g = dm.lineage(catalog_url=catalog_url)
                    return make_tool_result(msg_id, g.to_dict())

            elif tool_name == "datamesh_read_concept_body":
                uri = args.get("uri", "")
                include_code_blocks = bool(args.get("include_code_blocks", False))
                data = dm.get(uri)
                if not data:
                    return make_tool_error(msg_id, f"Concept '{uri}' not found.")
                manifest = data.get("manifest") or {}
                title = data.get("title") or manifest.get("title") or ""
                if include_code_blocks and data.get("raw_content"):
                    raw_c = str(data.get("raw_content", ""))
                    parts = raw_c.split("---", 2)
                    body = parts[2].strip() if len(parts) >= 3 else raw_c.strip()
                    desc = str(data.get("description") or "")
                    if "## Contrato de Datos y Esquema Semántico" in desc and "## Contrato de Datos y Esquema Semántico" not in body:
                        synth_part = desc.split("## Contrato de Datos y Esquema Semántico", 1)[1]
                        body = f"{body}\n\n## Contrato de Datos y Esquema Semántico{synth_part}".strip()
                else:
                    body = str(data.get("description") or data.get("raw_content") or "")
                    if body.startswith("---"):
                        parts = body.split("---", 2)
                        if len(parts) >= 3:
                            body = parts[2].strip()
                    body = strip_ojs_blocks(body)
                return make_tool_result(msg_id, {
                    "uri": data.get("id") or uri,
                    "title": title,
                    "markdown_body": body,
                })

            elif tool_name == "datamesh_get_knowledge_graph":
                catalog_url = args.get("catalog_url")
                kg_data = build_knowledge_graph_v2(catalog_url=catalog_url)
                return make_tool_result(msg_id, kg_data)

            elif tool_name == "datamesh_handshake":
                from datamesh.server import process_handshake
                data = process_handshake(args)
                return make_tool_result(msg_id, data)

            elif tool_name == "okf_translate_manifest":
                content = str(args.get("content") or "")
                if not content.strip():
                    return make_tool_error(msg_id, "Missing required 'content' argument.")
                if "\n" not in content and is_forbidden_local_ref(content):
                    return make_tool_error(
                        msg_id,
                        "Local filesystem paths are not allowed; provide raw manifest content.",
                    )
                to_fmt = str(args.get("target_format") or args.get("to") or "dcat")
                from_fmt = str(args.get("source_format") or args.get("from_format") or "auto")
                translated = dm.translate(content, to=to_fmt, from_format=from_fmt)
                return make_tool_result(msg_id, {
                    "source_format": from_fmt,
                    "target_format": to_fmt,
                    "output": translated,
                })

            elif tool_name == "okf_execute_contract":
                target = str(args.get("target") or "")
                if not target.strip():
                    return make_tool_error(msg_id, "Missing required 'target' argument.")
                if is_forbidden_local_ref(target):
                    return make_tool_error(
                        msg_id,
                        "Local filesystem paths are not allowed; provide an http(s) URL or a catalog triad.",
                    )
                if target.startswith(("http://", "https://")):
                    try:
                        validate_proxy_url(target)
                    except (ValueError, PermissionError) as guard_err:
                        return make_tool_error(msg_id, str(guard_err))
                contract_name = str(args.get("contract_name") or "")
                raw_params = args.get("params")
                safe_params = (
                    {str(k): str(v) for k, v in raw_params.items()}
                    if isinstance(raw_params, dict)
                    else None
                )
                result = dm.exec_contract(target, contract_name=contract_name, params=safe_params)
                return make_tool_result(msg_id, result)

            else:
                return {
                    "jsonrpc": "2.0",
                    "id": msg_id,
                    "error": {
                        "code": -32601,
                        "message": f"Method or tool not found: {tool_name}"
                    }
                }
        except Exception as e:
            return make_tool_error(msg_id, str(e))

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {
            "code": -32601,
            "message": f"Method not supported: {method}"
        }
    }


def make_tool_result(msg_id: Any, data: Any) -> Dict[str, Any]:
    text_content = json.dumps(data, indent=2, ensure_ascii=False, default=str)
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": text_content
                }
            ],
            "isError": False
        }
    }


def make_tool_error(msg_id: Any, error_msg: str) -> Dict[str, Any]:
    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "result": {
            "content": [
                {
                    "type": "text",
                    "text": f"Error executing tool: {error_msg}"
                }
            ],
            "isError": True
        }
    }


def run_mcp_server():
    """Runs the MCP server over standard input/output."""
    sys.stderr.write(f"[{SERVER_NAME}] Server started (stdio mode)\n")
    sys.stderr.flush()

    for line in sys.stdin:
        line_str = line.strip()
        if not line_str:
            continue
        try:
            req = json.loads(line_str)
            if not isinstance(req, dict):
                continue
            resp = handle_jsonrpc(req)
            if resp is not None and resp.get("id") is not None:
                sys.stdout.write(json.dumps(resp, default=str) + "\n")
                sys.stdout.flush()
        except Exception as e:
            sys.stderr.write(f"[{SERVER_NAME}] Ignoring malformed JSON-RPC line: {e}\n")
            sys.stderr.flush()
