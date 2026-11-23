from __future__ import annotations

import re
import threading
import time
from typing import Dict, List, Sequence

from datamesh.domain.search import (
    SearchDocument,
    SearchHit,
    SearchQuery,
    SearchResult,
    levenshtein_le1,
    normalize_search_text,
    validate_search_document,
)
from datamesh.ports.search import SearchPort

_TOKEN_SPLIT_RE = re.compile(r"[^a-z0-9]+")


def _score_token(tok: str, text: str, weight: float, typo_tolerance: bool) -> float:
    norm = normalize_search_text(text)
    if not norm:
        return 0.0
    if tok in norm:
        return weight
    if not typo_tolerance or len(tok) < 4:
        return 0.0
    for word in _TOKEN_SPLIT_RE.split(norm):
        if len(word) >= 4 and levenshtein_le1(tok, word):
            return weight * 0.6
    return 0.0


def _snippet(text: str, tokens: Sequence[str]) -> str:
    clean = (text or "").strip()
    if len(clean) <= 180:
        return clean
    norm = normalize_search_text(clean)
    for tok in tokens:
        idx = norm.find(tok)
        if idx > 0:
            start = max(0, idx - 40)
            return clean[start : start + 180]
    return clean[:180]


def _accumulate_facets(facets: Dict[str, Dict[str, int]], facet_by: Sequence[str], doc: SearchDocument) -> None:
    for f in facet_by:
        key = f.strip().lower()
        bucket = facets.setdefault(key, {})
        if key == "doc_kind" and doc.doc_kind:
            bucket[doc.doc_kind] = bucket.get(doc.doc_kind, 0) + 1
        elif key == "domain" and doc.domain:
            bucket[doc.domain] = bucket.get(doc.domain, 0) + 1
        elif key == "nature" and doc.nature:
            bucket[doc.nature] = bucket.get(doc.nature, 0) + 1
        elif key == "access_layer" and doc.access_layer:
            bucket[doc.access_layer] = bucket.get(doc.access_layer, 0) + 1
        elif key == "tags":
            for t in doc.tags:
                if t:
                    bucket[t] = bucket.get(t, 0) + 1
        elif key == "skos_concepts":
            for s in doc.skos_concepts:
                if s:
                    bucket[s] = bucket.get(s, 0) + 1


class InMemSearchAdapter(SearchPort):
    """Thread-safe pure-Python SearchPort adapter with diacritic folding, Levenshtein<=1 typos, and facets."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._docs: Dict[str, SearchDocument] = {}

    @property
    def name(self) -> str:
        return "inmem"

    def health(self) -> bool:
        return True

    def index(self, docs: Sequence[SearchDocument | dict]) -> int:
        validated = [validate_search_document(d) for d in docs]
        with self._lock:
            for d in validated:
                self._docs[d.id] = d
        return len(validated)

    def delete(self, ids: Sequence[str]) -> None:
        with self._lock:
            for doc_id in ids:
                self._docs.pop(str(doc_id).strip(), None)

    def search(self, query: SearchQuery | str) -> SearchResult:
        t0 = time.monotonic()
        q = (SearchQuery(query=query) if isinstance(query, str) else query).normalized()
        q_str = q.query.strip()
        match_all = q_str == "" or q_str == "*"
        tokens = [
            tok for tok in _TOKEN_SPLIT_RE.split(normalize_search_text(q_str)) if tok
        ] if not match_all else []
        fields = {f.strip().lower() for f in q.query_by}

        allowed_layers = {normalize_search_text(x) for x in q.allowed_layers}
        doc_kinds = {normalize_search_text(x) for x in q.doc_kinds}
        domains = {normalize_search_text(x) for x in q.domains}
        natures = {normalize_search_text(x) for x in q.natures}
        filter_tags = {normalize_search_text(x) for x in q.tags}

        with self._lock:
            snapshot = list(self._docs.values())

        hits: List[SearchHit] = []
        facets: Dict[str, Dict[str, int]] = {}
        for doc in snapshot:
            if normalize_search_text(doc.access_layer) not in allowed_layers:
                continue
            if doc_kinds and normalize_search_text(doc.doc_kind) not in doc_kinds:
                continue
            if domains and normalize_search_text(doc.domain) not in domains:
                continue
            if natures and normalize_search_text(doc.nature) not in natures:
                continue
            if filter_tags:
                doc_tag_set = {normalize_search_text(t) for t in doc.tags}
                if not (doc_tag_set & filter_tags):
                    continue

            score = 1.0
            if not match_all:
                score = 0.0
                tags_text = " ".join(doc.tags)
                skos_text = " ".join(doc.skos_concepts)
                refs_text = " ".join(doc.references)
                all_matched = True
                for tok in tokens:
                    tok_score = 0.0
                    if "title" in fields:
                        tok_score += _score_token(tok, doc.title, 3.0, q.typo_tolerance)
                    if "tags" in fields:
                        tok_score += _score_token(tok, tags_text, 2.0, q.typo_tolerance)
                    if "skos_concepts" in fields:
                        tok_score += _score_token(tok, skos_text, 2.0, q.typo_tolerance)
                    if "domain" in fields:
                        tok_score += _score_token(tok, doc.domain, 1.5, q.typo_tolerance)
                    if "content" in fields:
                        tok_score += _score_token(tok, doc.content, 1.0, q.typo_tolerance)
                    if "references" in fields:
                        tok_score += _score_token(tok, refs_text, 1.0, q.typo_tolerance)
                    if tok_score <= 0.0:
                        all_matched = False
                        break
                    score += tok_score
                if not all_matched:
                    continue

            if q.facet_by:
                _accumulate_facets(facets, q.facet_by, doc)

            hl: Dict[str, str] = {}
            if doc.title:
                hl["title"] = doc.title
            if doc.content:
                hl["content"] = _snippet(doc.content, tokens)
            hits.append(SearchHit(document=doc, score=score, highlights=hl))

        hits.sort(key=lambda h: (-h.score, h.document.id))
        total = len(hits)
        paged = tuple(hits[q.offset : q.offset + q.limit])
        took_ms = int((time.monotonic() - t0) * 1000)
        return SearchResult(
            query=q.query,
            engine=self.name,
            total=total,
            hits=paged,
            facets=facets,
            took_ms=took_ms,
        )
