from __future__ import annotations

import os
import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence

from datamesh.domain.w3c import split_concept_document

try:
    import yaml
except ImportError:
    yaml = None  # type: ignore[assignment]


class L3IndexingProhibitedError(ValueError):
    """Raised fail-closed when attempting to index RFC-0002 L3 clean-room data."""


_VALID_LAYERS = {"L0", "L1", "L2", "L3"}
_DEFAULT_QUERY_BY = ("title", "content", "tags", "skos_concepts", "domain")


@dataclass(frozen=True)
class SearchDocument:
    """Canonical OKF document indexed into any SearchPort backend (Typesense, FTS5, InMem)."""

    id: str
    doc_kind: str = "document"
    title: str = ""
    content: str = ""
    uri: str = ""
    domain: str = ""
    nature: str = ""
    access_layer: str = "L0"
    tags: tuple[str, ...] = ()
    skos_concepts: tuple[str, ...] = ()
    references: tuple[str, ...] = ()
    published_at: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "doc_kind": self.doc_kind,
            "title": self.title,
            "content": self.content,
            "uri": self.uri,
            "domain": self.domain,
            "nature": self.nature,
            "access_layer": self.access_layer,
            "tags": list(self.tags),
            "skos_concepts": list(self.skos_concepts),
            "references": list(self.references),
            "published_at": self.published_at,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "SearchDocument":
        return cls(
            id=str(data.get("id") or ""),
            doc_kind=str(data.get("doc_kind") or "document"),
            title=str(data.get("title") or ""),
            content=str(data.get("content") or ""),
            uri=str(data.get("uri") or ""),
            domain=str(data.get("domain") or ""),
            nature=str(data.get("nature") or ""),
            access_layer=str(data.get("access_layer") or "L0"),
            tags=tuple(str(t) for t in (data.get("tags") or ())),
            skos_concepts=tuple(str(s) for s in (data.get("skos_concepts") or ())),
            references=tuple(str(r) for r in (data.get("references") or ())),
            published_at=str(data.get("published_at") or ""),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass(frozen=True)
class SearchQuery:
    """Typed query against SearchPort with fail-closed RFC-0002 layer scoping."""

    query: str = "*"
    query_by: tuple[str, ...] = _DEFAULT_QUERY_BY
    doc_kinds: tuple[str, ...] = ()
    domains: tuple[str, ...] = ()
    natures: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    allowed_layers: tuple[str, ...] = ("L0",)
    facet_by: tuple[str, ...] = ()
    limit: int = 20
    offset: int = 0
    typo_tolerance: bool = True

    def normalized(self) -> "SearchQuery":
        clean_layers = tuple(
            l.strip().upper()
            for l in (self.allowed_layers or ("L0",))
            if str(l).strip() and str(l).strip().upper() != "L3"
        ) or ("L0",)
        qb = tuple(self.query_by) if self.query_by else _DEFAULT_QUERY_BY
        lim = 20 if self.limit <= 0 else min(self.limit, 200)
        off = max(0, int(self.offset))
        return SearchQuery(
            query=self.query if self.query is not None else "*",
            query_by=qb,
            doc_kinds=tuple(self.doc_kinds or ()),
            domains=tuple(self.domains or ()),
            natures=tuple(self.natures or ()),
            tags=tuple(self.tags or ()),
            allowed_layers=clean_layers,
            facet_by=tuple(self.facet_by or ()),
            limit=lim,
            offset=off,
            typo_tolerance=bool(self.typo_tolerance),
        )


@dataclass(frozen=True)
class SearchHit:
    document: SearchDocument
    score: float
    highlights: Dict[str, str] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "document": self.document.to_dict(),
            "score": self.score,
            "highlights": dict(self.highlights),
        }


@dataclass(frozen=True)
class SearchResult:
    query: str
    engine: str
    total: int
    hits: tuple[SearchHit, ...] = ()
    facets: Dict[str, Dict[str, int]] = field(default_factory=dict)
    took_ms: int = 0

    def to_dict(self) -> Dict[str, Any]:
        return {
            "query": self.query,
            "engine": self.engine,
            "total": self.total,
            "hits": [h.to_dict() for h in self.hits],
            "facets": {k: dict(v) for k, v in self.facets.items()},
            "took_ms": self.took_ms,
        }


def normalize_search_text(text: str) -> str:
    """Fold diacritics and lowercase text for Spanish/Latin accent-insensitive matching."""
    if not text:
        return ""
    decomposed = unicodedata.normalize("NFD", str(text).lower().strip())
    return "".join(ch for ch in decomposed if unicodedata.category(ch) != "Mn")


def edit_distance_levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        curr = [i]
        for j, cb in enumerate(b, start=1):
            cost = 0 if ca == cb else 1
            curr.append(min(prev[j] + 1, curr[j - 1] + 1, prev[j - 1] + cost))
        prev = curr
    return prev[-1]


def levenshtein_le1(a: str, b: str) -> bool:
    if abs(len(a) - len(b)) > 1:
        return False
    return edit_distance_levenshtein(a, b) <= 1


def validate_search_document(doc: SearchDocument | Dict[str, Any]) -> SearchDocument:
    """Normalize and validate a SearchDocument, failing closed on access_layer=L3."""
    sd = doc if isinstance(doc, SearchDocument) else SearchDocument.from_dict(doc)
    doc_id = sd.id.strip()
    if not doc_id:
        raise ValueError("SearchDocument.id cannot be empty")
    layer = (sd.access_layer or "L0").strip().upper()
    if layer not in _VALID_LAYERS:
        raise ValueError(f"Unknown access_layer '{sd.access_layer}' on document '{doc_id}'")
    if layer == "L3":
        raise L3IndexingProhibitedError(
            f"L3_INDEXING_PROHIBITED: document '{doc_id}' declares access_layer=L3 "
            "and cannot be indexed into shared search engines."
        )
    doc_kind = (sd.doc_kind or "document").strip().lower() or "document"
    return SearchDocument(
        id=doc_id,
        doc_kind=doc_kind,
        title=sd.title,
        content=sd.content,
        uri=sd.uri,
        domain=sd.domain,
        nature=sd.nature,
        access_layer=layer,
        tags=tuple(sd.tags),
        skos_concepts=tuple(sd.skos_concepts),
        references=tuple(sd.references),
        published_at=sd.published_at,
        metadata=dict(sd.metadata),
    )


def _infer_doc_kind(manifest: Dict[str, Any]) -> str:
    t = str(manifest.get("type") or "").strip().lower()
    n = str(manifest.get("nature") or "").strip().lower()
    if "service" in t or n == "service_api":
        return "service"
    if "concept" in t:
        return "concept"
    if t in ("law", "regulation", "decree", "legislation"):
        return "law"
    if t in ("news", "article"):
        return "news"
    if t == "dataset" or "dataset" in t or n == "tabular":
        return "dataset"
    for c in (manifest.get("contracts") or ()):
        if isinstance(c, dict) and str(c.get("type") or "").lower() in ("okf-cli", "owl-cli", "cli_tool"):
            return "cli_tool"
    if n == "document":
        return "document"
    return t or "document"


def extract_documents_from_bundle(bundle_dir: str | Path) -> List[SearchDocument]:
    """Walk an OKF bundle directory and extract indexable SearchDocuments (skipping L3)."""
    root = Path(bundle_dir).resolve()
    docs: List[SearchDocument] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
        for fname in sorted(filenames):
            if not fname.lower().endswith(".md"):
                continue
            fpath = Path(dirpath) / fname
            rel = fpath.relative_to(root).as_posix()
            if fname.lower() in ("readme.md", "log.md") and rel != "index.md":
                continue
            try:
                raw = fpath.read_text(encoding="utf-8")
            except OSError:
                continue
            fm_text, body, has_fm = split_concept_document(raw)
            fm: Dict[str, Any] = {}
            if has_fm and yaml is not None and fm_text.strip():
                try:
                    loaded = yaml.safe_load(fm_text)
                    if isinstance(loaded, dict):
                        fm = loaded
                except Exception:
                    fm = {}
            layer = str(fm.get("access_layer") or "L0").strip().upper()
            if layer == "L3":
                continue
            title = str(fm.get("title") or fname[:-3])
            desc = str(fm.get("description") or "")
            content = (desc + "\n" + body).strip()
            tags_raw = fm.get("tags") or ()
            tags = tuple(str(x) for x in tags_raw) if isinstance(tags_raw, (list, tuple)) else ()
            skos: List[str] = []
            for key in ("skos", "exact_match"):
                vals = fm.get(key)
                if isinstance(vals, (list, tuple)):
                    skos.extend(str(v) for v in vals)
            refs: List[str] = []
            for src in (fm.get("sources") or ()):
                if isinstance(src, str) and src.strip():
                    refs.append(src.strip())
                elif isinstance(src, dict) and src.get("uri"):
                    refs.append(str(src["uri"]))
            pub_at = str(fm.get("published_at") or fm.get("date") or "")
            if not pub_at and isinstance(fm.get("temporal"), dict):
                pub_at = str(fm["temporal"].get("start") or "")
            doc = SearchDocument(
                id=str(fm.get("id") or rel),
                doc_kind=_infer_doc_kind(fm),
                title=title,
                content=content,
                uri=str(fm.get("resource") or rel),
                domain=str(fm.get("domain") or ""),
                nature=str(fm.get("nature") or ""),
                access_layer=layer if layer in _VALID_LAYERS else "L0",
                tags=tags,
                skos_concepts=tuple(skos),
                references=tuple(refs),
                published_at=pub_at,
            )
            docs.append(validate_search_document(doc))
    return docs


def extract_documents_from_catalog(catalog: Dict[str, Any]) -> List[SearchDocument]:
    """Convert a discovered catalog dictionary into SearchDocuments."""
    entries = catalog.get("entries") or () if isinstance(catalog, dict) else ()
    docs: List[SearchDocument] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        doc_id = str(entry.get("uri") or entry.get("resolved_url") or normalize_search_text(str(entry.get("title") or ""))).strip()
        if not doc_id:
            continue
        layer = str(entry.get("access_layer") or "L0").strip().upper()
        if layer == "L3":
            continue
        tags = tuple(str(r) for r in (entry.get("resources") or ()))
        docs.append(
            validate_search_document(
                SearchDocument(
                    id=doc_id,
                    doc_kind="dataset",
                    title=str(entry.get("title") or ""),
                    content=str(entry.get("description") or ""),
                    uri=str(entry.get("resolved_url") or entry.get("uri") or ""),
                    domain=str(entry.get("domain") or ""),
                    access_layer=layer,
                    tags=tags,
                )
            )
        )
    return docs
