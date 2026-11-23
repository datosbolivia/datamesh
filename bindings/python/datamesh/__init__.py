from __future__ import annotations

import unicodedata
from typing import Any, Dict, List, Optional, Sequence, Union
from pathlib import Path
from datamesh.core import DataMeshRuntime

__version__ = "0.3.0"

_runtime = DataMeshRuntime()


def _normalize_search_text(text: str) -> str:
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", str(text).lower())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def discover(catalog_url: Optional[str] = None) -> Dict[str, Any]:
    """Discover federated sovereign catalogs (default: all configured or llms.txt)."""
    return _runtime.discover(catalog_url)


def search(keyword: str, catalog_url: Optional[str] = None) -> List[Dict[str, Any]]:
    """Search catalog entries across sovereign catalogs by keyword (accent-insensitive, multi-token)."""
    cat = discover(catalog_url)
    entries = cat.get("entries", [])
    tokens = _normalize_search_text(keyword).split()
    if not tokens:
        return entries

    matched: List[Dict[str, Any]] = []
    for e in entries:
        haystack = _normalize_search_text(
            " ".join(
                [
                    str(e.get("title", "")),
                    str(e.get("description", "")),
                    str(e.get("domain", "")),
                    str(e.get("uri", "")),
                    str(e.get("resolved_url", "")),
                    str(e.get("triad", "")),
                    " ".join(str(r) for r in (e.get("resources") or [])),
                ]
            )
        )
        if all(tok in haystack for tok in tokens):
            matched.append(e)
    return matched


def get_search_adapter() -> SearchPort:
    """Return the active SearchPort adapter (Typesense or SQLite FTS5)."""
    return _runtime.get_search_adapter()


def set_search_adapter(adapter: SearchPort) -> None:
    """Configure a custom SearchPort backend (e.g. TypesenseSearchAdapter, InMemSearchAdapter)."""
    _runtime.set_search_adapter(adapter)


def index_documents(docs: Sequence[Union[SearchDocument, Dict[str, Any]]]) -> int:
    """Index canonical SearchDocuments (KG nodes, laws, news) into the active SearchPort."""
    return _runtime.index_documents(docs)


def index_bundle(bundle_dir: Union[str, Path]) -> int:
    """Extract and index all non-L3 documents from an OKF bundle directory."""
    return _runtime.index_bundle(bundle_dir)


def search_knowledge(
    query: Union[SearchQuery, str],
    *,
    doc_kinds: Optional[Sequence[str]] = None,
    domains: Optional[Sequence[str]] = None,
    natures: Optional[Sequence[str]] = None,
    tags: Optional[Sequence[str]] = None,
    allowed_layers: Optional[Sequence[str]] = None,
    facet_by: Optional[Sequence[str]] = None,
    limit: int = 20,
    offset: int = 0,
    typo_tolerance: bool = True,
) -> SearchResult:
    """Full-text & Knowledge Graph search across KG nodes, laws, and news via SearchPort."""
    return _runtime.search_knowledge(
        query,
        doc_kinds=doc_kinds,
        domains=domains,
        natures=natures,
        tags=tags,
        allowed_layers=allowed_layers,
        facet_by=facet_by,
        limit=limit,
        offset=offset,
        typo_tolerance=typo_tolerance,
    )

def get(uri_or_url: str) -> Dict[str, Any]:
    """Resolve and validate OKF v0.2 Data Product manifest and description."""
    return _runtime.resolve(uri_or_url)

def query(
    resource_uri: str,
    filters: Optional[Dict[str, str]] = None,
    limit: Optional[int] = None,
    insecure: bool = False,
) -> Dict[str, Any]:
    """Execute simple tabular query with optional filters and limits."""
    if insecure:
        import os
        os.environ["DATAMESH_INSECURE_TLS"] = "1"
    return _runtime.query(resource_uri, filters=filters, limit=limit)

def sql(
    query_str: str,
    table_mapping: Optional[Dict[str, str]] = None,
    engine: Optional[str] = None,
    insecure: bool = False,
) -> Dict[str, Any]:
    """
    Execute full ANSI SQL with canonical triad table names 'catalogo:dataset:resource'.
    Normalizes heterogeneous formats (CSV, TSV, Parquet, JSON) into high-performance execution.
    Optionally select query engine ('duckdb', 'inmem', 'go').
    Pass insecure=True to bypass TLS certificate verification (e.g. self-signed state endpoints).
    """
    if insecure:
        import os
        os.environ["DATAMESH_INSECURE_TLS"] = "1"
    return _runtime.sql(query_str, table_mapping=table_mapping, engine=engine)

def resolve_resource(resource_uri: str, insecure: bool = False):
    """Resolve a resource reference to its local/cached descriptor (triad, URL or path)."""
    if insecure:
        import os
        os.environ["DATAMESH_INSECURE_TLS"] = "1"
    return _runtime.resolver_usecase.resolve(resource_uri)

def get_engine(name: Optional[str] = None):
    """Return a configured query engine by name ('duckdb', 'inmem', 'go')."""
    return _runtime.get_engine(name)

def validate(target: str) -> Dict[str, Any]:
    """Validate OKF/ODKF concept document, bundle directory, or canonical triad."""
    return _runtime.validate(target)

def publish(
    dataset_path: str,
    targets: Optional[List[str]] = None,
    options: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Publish an ODKF dataset bundle to target platforms (local, portal, kaggle)."""
    return _runtime.publish(dataset_path, targets=targets, options=options)

def align_semantics(datapackage_or_schema: Dict[str, Any]) -> List[Dict[str, Any]]:
    """Extract semantic field mappings from a DataPackage or schema."""
    return _runtime.align_semantics(datapackage_or_schema)

def resolve_concept_correspondences(
    source_mapping: Dict[str, Any],
    target_mapping: Dict[str, Any],
    concept_catalog: Optional[Dict[str, Any]] = None,
) -> List[Dict[str, Any]]:
    """Resolve ValueLabel -> Concept -> SKOS correspondences between two datasets."""
    return _runtime.resolve_concept_correspondences(source_mapping, target_mapping, concept_catalog)

def generate_cross_dataset_join_sql(
    source_mapping: Dict[str, Any],
    source_alias: str,
    target_mapping: Dict[str, Any],
    target_alias: str,
    concept_catalog: Optional[Dict[str, Any]] = None,
    allow_close_match: bool = False,
) -> str:
    """Generate deterministic ANSI SQL join expression via ValueLabel -> Concept -> SKOS correspondence."""
    return _runtime.generate_cross_dataset_join_sql(
        source_mapping, source_alias, target_mapping, target_alias, concept_catalog, allow_close_match=allow_close_match
    )

def diff_bundles(old_path: Union[str, Path], new_path: Union[str, Path]) -> Dict[str, Any]:
    """Compute SemVer 2.0.0 structural/semantic bundle diff."""
    return _runtime.diff_bundles(old_path, new_path)

def attest_computation(
    concept_path: Union[str, Path],
    actual_sql: str = "",
    actual_result: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Verify an Attested Computation receipt and return AttestationVerdict."""
    return _runtime.attest_computation(concept_path, actual_sql, actual_result)

def discover_endpoint(target_url: str) -> Optional[WellKnownDiscovery]:
    """Discover catalog metadata, capabilities, and auth specifications via /.well-known/okf.json or /.well-known/datamesh.json."""
    return _runtime.discover_endpoint(target_url)

def translate(
    content_or_path: Union[str, Path],
    to: str = "dcat",
    from_format: str = "auto",
    via: Optional[str] = None,
) -> str:
    """Bijectively translate a manifest between OKF W3C + _extras and DCAT, CKAN, DataPackage, STAC, or Schema.org."""
    return _runtime.translate(content_or_path, to=to, from_format=from_format, via=via)

def exec_contract(
    target: str,
    contract_name: str = "",
    params: Optional[Dict[str, str]] = None,
) -> Dict[str, Any]:
    """Execute a governed multimodal contract (okf-cli/owl-cli/openapi/http/sparql) under W3C ODRL 2.2 / DPV policy."""
    return _runtime.exec_contract(target, contract_name=contract_name, params=params)

def harvest_ckan(
    ckan_url: str,
    query: str = "",
    limit: int = 100,
    offset: int = 0,
    token: Optional[str] = None,
    client_id: Optional[str] = None,
    client_secret: Optional[str] = None,
    scope: Optional[str] = None,
    output_dir: Optional[str | Path] = None,
    probe_datastore_schema: bool = True,
    package_id: Optional[str] = None,
) -> CKANHarvestResult:
    """Harvest datasets from a CKAN catalog and reconstruct OKF v0.2 knowledge packages."""
    return _runtime.harvest_ckan(
        ckan_url=ckan_url,
        query=query,
        limit=limit,
        offset=offset,
        token=token,
        client_id=client_id,
        client_secret=client_secret,
        scope=scope,
        output_dir=output_dir,
        probe_datastore_schema=probe_datastore_schema,
        package_id=package_id,
    )

def create_datapackage(
    name: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
    resources: Optional[List[Dict[str, Any]]] = None,
    files: Optional[List[str | Path]] = None,
    output_file: Optional[str | Path] = None,
    metadata: Optional[Dict[str, Any]] = None,
    sources: Optional[List[Union[str, Dict[str, Any]]]] = None,
    transformations: Optional[List[Dict[str, Any]]] = None,
    lineage: Optional[Dict[str, Any]] = None,
) -> DataPackageBuildResult:
    """Create an OKF v0.2 datapackage.yaml manifest from described files or schemas."""
    return _runtime.create_datapackage(
        name=name,
        title=title,
        description=description,
        resources=resources,
        files=files,
        output_file=output_file,
        metadata=metadata,
        sources=sources,
        transformations=transformations,
        lineage=lineage,
    )

def lineage(
    target: Optional[str] = None,
    search_dirs: Optional[List[Union[str, Path]]] = None,
    catalog_url: Optional[str] = None,
) -> LineageGraph:
    """Build or query the DAG lineage graph of sovereign datasets and their derivations."""
    return _runtime.lineage(target=target, search_dirs=search_dirs, catalog_url=catalog_url)

def get_lineage(
    dataset_id_or_path: str,
    search_dirs: Optional[List[Union[str, Path]]] = None,
    catalog_url: Optional[str] = None,
) -> Dict[str, Any]:
    """Get detailed upstream and downstream provenance for a specific dataset."""
    return _runtime.get_lineage(dataset_id_or_path=dataset_id_or_path, search_dirs=search_dirs, catalog_url=catalog_url)

# Aliases with _ prefix directly exposing core functionality
_discover = discover
_search = search
_get = get
_query = query
_sql = sql
_validate = validate
_publish = publish
_lineage = lineage
_get_lineage = get_lineage



def link_concept(
    datapackage_path_or_dict: Union[str, Path, Dict[str, Any]],
    resource_name: Union[str, int],
    column_name: str,
    concept_ref: Optional[str] = None,
    value_mappings: Optional[Dict[str, Union[str, Dict[str, str]]]] = None,
    save_to_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Link a column and/or its categorical values in a DataPackage to knowledge concepts."""
    return _runtime.link_concept(
        datapackage_path_or_dict=datapackage_path_or_dict,
        resource_name=resource_name,
        column_name=column_name,
        concept_ref=concept_ref,
        value_mappings=value_mappings,
        save_to_path=save_to_path,
    )

def explain_categories(
    datapackage_path_or_dict: Union[str, Path, Dict[str, Any]],
    output_concepts_dir: Union[str, Path],
) -> List[KnowledgeConceptDoc]:
    """Generate OKF v0.2 SKOS concept markdown files (concepts/*.md) for categorical fields."""
    return _runtime.explain_categories(
        datapackage_path_or_dict=datapackage_path_or_dict,
        output_concepts_dir=output_concepts_dir,
    )

storage = _runtime.storage
s3 = _runtime.s3
config = _runtime.config_adapter

from datamesh.aliases import to_df, datasets_a_df, organizaciones_a_df, recursos_a_df
from datamesh.adapters.storage.s3_storage import S3StorageAdapter
from datamesh.adapters.resolvers.s3 import S3Adapter
from datamesh.adapters.publishers.ckan_publisher import CKANPublisherAdapter

from datamesh.domain.models import (
    StorageConfig,
    ResourceDescriptor,
    ResolvedResource,
    CacheEntryMetadata,
    SpatialCoverage,
    TemporalCoverage,
    QualityProfile,
    ValueLabelConceptEntry,
    ConceptNodeSKOS,
    ConceptCorrespondence,
    AttestationVerdict,
    PolicySpec,
    SemanticFieldMapping,
    PublicationTargetResult,
    WellKnownDiscovery,
    CatalogMetadata,
    AuthConfiguration,
    KeycloakAuth,
    APIKeyAuth,
    CKANPackage,
    CKANResource,
    CKANHarvestResult,
    LineageSource,
    LineageTransformation,
    LineageInfo,
    LineageNode,
    LineageEdge,
    LineageGraph,
    CatalogPatternRule,
)
from datamesh.domain.errors import (
    DataMeshError,
    AuthenticationRequiredError,
    InvalidContentTypeError,
    CatalogConnectionError,
)
from datamesh.domain.search import (
    L3IndexingProhibitedError,
    SearchDocument,
    SearchHit,
    SearchQuery,
    SearchResult,
)
from datamesh.ports.storage import StoragePort
from datamesh.ports.resolver import ResourceAdapterPort, ConfigPort
from datamesh.ports.engine import QueryEnginePort
from datamesh.ports.publisher import PublisherPort
from datamesh.ports.search import SearchPort
from datamesh.ports.harvester import AuthProviderPort, WellKnownResolverPort, CKANClientPort
from datamesh.adapters.search import (
    InMemSearchAdapter,
    SQLiteFTS5SearchAdapter,
    TypesenseSearchAdapter,
)
from datamesh.adapters.storage.local_storage import LocalStorageManager
from datamesh.adapters.config.file_config import FileConfigAdapter
from datamesh.adapters.resolvers.local_file import LocalFileAdapter
from datamesh.adapters.resolvers.github import GitHubAdapter
from datamesh.adapters.resolvers.kaggle import KaggleAdapter
from datamesh.adapters.resolvers.http import HttpAdapter
from datamesh.adapters.auth import NoAuthAdapter, APIKeyAuthAdapter, BearerTokenAuthAdapter, KeycloakAuthAdapter
from datamesh.adapters.catalog.well_known import WellKnownResolverAdapter
from datamesh.adapters.catalog.ckan_client import CKANClientAdapter
from datamesh.adapters.engine.duckdb_engine import DuckDBQueryEngine
from datamesh.adapters.engine.inmem_engine import InMemTabularQueryEngine
from datamesh.adapters.engine.go_engine import GoCoreQueryEngine
from datamesh.usecases.resolve_resource import ResolveAndCacheResourceUseCase
from datamesh.usecases.discover_well_known import DiscoverWellKnownUseCase
from datamesh.usecases.harvest_ckan import HarvestCKANUseCase
from datamesh.usecases.dataset_lineage import DatasetLineageUseCase
from datamesh.usecases.search_knowledge import SearchKnowledgeUseCase
from datamesh.server import run_server
from datamesh.track import (
    track_lineage,
    track_execution,
    run_script,
    get_lineage_store,
    step,
    log_input,
    log_output,
    log_quality,
    log_metric,
    log_note,
)
from datamesh.usecases.run_notebook import run_notebook
from datamesh.ports.lineage_store import LineageStorePort
from datamesh.adapters.storage.sqlite_lineage import SQLiteLineageStore

run = run_script

__all__ = [
    "__version__",
    "discover",
    "discover_endpoint",
    "search",
    "get",
    "query",
    "sql",
    "resolve_resource",
    "get_engine",
    "validate",
    "publish",
    "align_semantics",
    "resolve_concept_correspondences",
    "generate_cross_dataset_join_sql",
    "diff_bundles",
    "attest_computation",
    "harvest_ckan",
    "translate",
    "exec_contract",
    "lineage",
    "get_lineage",
    "create_datapackage",
    "link_concept",
    "explain_categories",
    "storage",
    "s3",
    "config",
    "to_df",
    "datasets_a_df",
    "organizaciones_a_df",
    "recursos_a_df",
    "run_server",
    "track_lineage",
    "track_execution",
    "run_script",
    "run_notebook",
    "run",
    "step",
    "log_input",
    "log_output",
    "log_quality",
    "log_metric",
    "log_note",
    "get_lineage_store",
    "LineageStorePort",
    "SQLiteLineageStore",
    "DataMeshRuntime",
    "StorageConfig",
    "ResourceDescriptor",
    "ResolvedResource",
    "CacheEntryMetadata",
    "SpatialCoverage",
    "TemporalCoverage",
    "QualityProfile",
    "ValueLabelConceptEntry",
    "ConceptNodeSKOS",
    "ConceptCorrespondence",
    "AttestationVerdict",
    "PolicySpec",
    "SemanticFieldMapping",
    "PublicationTargetResult",
    "WellKnownDiscovery",
    "CatalogMetadata",
    "AuthConfiguration",
    "KeycloakAuth",
    "APIKeyAuth",
    "CKANPackage",
    "CKANResource",
    "CKANHarvestResult",
    "LineageSource",
    "LineageTransformation",
    "LineageInfo",
    "LineageNode",
    "LineageEdge",
    "LineageGraph",
    "StoragePort",
    "ResourceAdapterPort",
    "ConfigPort",
    "QueryEnginePort",
    "PublisherPort",
    "SearchPort",
    "AuthProviderPort",
    "WellKnownResolverPort",
    "CKANClientPort",
    "SearchDocument",
    "SearchQuery",
    "SearchHit",
    "SearchResult",
    "L3IndexingProhibitedError",
    "search_knowledge",
    "index_documents",
    "index_bundle",
    "get_search_adapter",
    "set_search_adapter",
    "InMemSearchAdapter",
    "SQLiteFTS5SearchAdapter",
    "TypesenseSearchAdapter",
    "SearchKnowledgeUseCase",
    "LocalStorageManager",
    "S3StorageAdapter",
    "FileConfigAdapter",
    "LocalFileAdapter",
    "S3Adapter",
    "GitHubAdapter",
    "KaggleAdapter",
    "HttpAdapter",
    "CKANPublisherAdapter",
    "NoAuthAdapter",
    "APIKeyAuthAdapter",
    "BearerTokenAuthAdapter",
    "KeycloakAuthAdapter",
    "WellKnownResolverAdapter",
    "CKANClientAdapter",
    "DuckDBQueryEngine",
    "InMemTabularQueryEngine",
    "GoCoreQueryEngine",
    "ResolveAndCacheResourceUseCase",
    "DiscoverWellKnownUseCase",
    "HarvestCKANUseCase",
    "DatasetLineageUseCase",
    "CatalogPatternRule",
    "DataMeshError",
    "AuthenticationRequiredError",
    "InvalidContentTypeError",
    "CatalogConnectionError",
]

