from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Sequence

from datamesh.domain.search import SearchDocument, SearchQuery, SearchResult


class SearchPort(ABC):
    """Abstract hexagonal port for pluggable search engines (Typesense, SQLite FTS5, InMem)."""

    @property
    @abstractmethod
    def name(self) -> str:
        """Engine identifier (e.g. 'typesense', 'sqlite-fts5', 'inmem')."""
        ...

    @abstractmethod
    def index(self, docs: Sequence[SearchDocument | dict]) -> int:
        """Upsert documents; MUST fail closed with L3IndexingProhibitedError on L3 data."""
        ...

    @abstractmethod
    def search(self, query: SearchQuery | str) -> SearchResult:
        """Execute search scoped by SearchQuery.allowed_layers (defaults to ('L0',))."""
        ...

    @abstractmethod
    def delete(self, ids: Sequence[str]) -> None:
        """Remove documents by canonical ID."""
        ...

    @abstractmethod
    def health(self) -> bool:
        """Verify search backend readiness."""
        ...
