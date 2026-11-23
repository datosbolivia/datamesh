from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional, Sequence

from datamesh.domain.search import (
    SearchDocument,
    SearchQuery,
    SearchResult,
    extract_documents_from_bundle,
    extract_documents_from_catalog,
)
from datamesh.ports.search import SearchPort


class SearchKnowledgeUseCase:
    """Orchestrates Knowledge Graph and textual corpus indexing/search via SearchPort."""

    def __init__(self, adapter: SearchPort) -> None:
        self._adapter = adapter

    @property
    def adapter(self) -> SearchPort:
        return self._adapter

    def set_adapter(self, adapter: SearchPort) -> None:
        self._adapter = adapter

    def index_documents(self, docs: Sequence[SearchDocument | dict]) -> int:
        return self._adapter.index(docs)

    def index_bundle(self, bundle_dir: str | Path) -> int:
        docs = extract_documents_from_bundle(bundle_dir)
        if not docs:
            return 0
        return self._adapter.index(docs)

    def index_catalog(self, catalog: Dict[str, Any]) -> int:
        docs = extract_documents_from_catalog(catalog)
        if not docs:
            return 0
        return self._adapter.index(docs)

    def search(
        self,
        query: SearchQuery | str,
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
        if isinstance(query, SearchQuery):
            sq = query
        else:
            sq = SearchQuery(
                query=str(query or "*"),
                doc_kinds=tuple(doc_kinds or ()),
                domains=tuple(domains or ()),
                natures=tuple(natures or ()),
                tags=tuple(tags or ()),
                allowed_layers=tuple(allowed_layers or ("L0",)),
                facet_by=tuple(facet_by or ()),
                limit=limit,
                offset=offset,
                typo_tolerance=typo_tolerance,
            )
        return self._adapter.search(sq)

    def delete(self, ids: Sequence[str]) -> None:
        self._adapter.delete(ids)

    def health(self) -> bool:
        return self._adapter.health()
